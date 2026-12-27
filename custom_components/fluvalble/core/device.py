"""A single Fluval BLE connected LED device."""

from collections.abc import AsyncIterator, Awaitable, Callable
import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
from functools import wraps
import logging
from math import isfinite
from time import monotonic
from typing import Any, Concatenate, ParamSpec, TYPE_CHECKING, TypeVar, TypedDict, cast

from bleak import AdvertisementData, BLEDevice, BleakError, BleakScanner
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.util import dt as dt_util

from . import (
    CONF_LAMP_PROFILE,
    CONF_RESTORE_PREVIOUS_MODE,
    DEFAULT_LAMP_PROFILE,
    DEFAULT_RESTORE_PREVIOUS_MODE,
    LAMP_PROFILE_AQUASKY,
    LAMP_PROFILE_AQUASKY3,
    LAMP_PROFILE_AUTO,
    LAMP_PROFILE_MARINE,
    LAMP_PROFILE_PLANT,
    LAMP_PROFILE_PLANT_PRO,
)
from .client import Client, STATE_NOTIFY_TIMEOUT
from .color import channel_percentages_to_rgb, rgb_to_channel_percentages
from .discovery import (
    CONF_MODEL,
    CONF_PRODUCT_ID,
    advertised_product_id,
    detect_model,
)
from .effects import (
    effect_id,
    effect_list as classic_effect_list,
    effect_name,
    four_effect_id,
    four_effect_list,
    four_effect_name,
)
from . import protocol
from .products import (
    firmware_from_manufacturer_data,
    product_from_id,
)
from .scheduled_state import interpolate_levels, weather_may_be_active
from .schedule_colours import editor_schedule

if TYPE_CHECKING:
    from .mqtt_client import MqttClient

_LOGGER = logging.getLogger(__name__)

# An idle GATT disconnect is expected. Treat the fixture as reachable while
# recent advertisement, connection, or successful command activity exists.
REACHABLE_SECONDS = 300

NUMBERS = ["channel_1", "channel_2", "channel_3", "channel_4", "channel_5"]
# FluvalConnect exposes Manual, Auto, and Professional as one operating-mode
# control for every supported light family. Schedule editors configure those
# modes; they are not a second fixture mode selector.
SELECTS = ["mode"]
SENSORS = ["rssi", "last_seen", "active_connection_source"]
AQUASKY_NUMBERS = ["channel_1", "channel_2", "channel_3", "channel_4"]
AQUASKY_NEUTRAL_RGB_TOLERANCE = 8
CHANNEL_NAMES_AQUASKY = {
    "channel_1": "Red",
    "channel_2": "Green",
    "channel_3": "Blue",
    "channel_4": "White",
    "channel_5": "Violet",
}
CHANNEL_NAMES_PLANT = {
    "channel_1": "Pink",
    "channel_2": "Blue",
    "channel_3": "Cold White",
    "channel_4": "Pure White",
    "channel_5": "Warm White",
}
CHANNEL_NAMES_MARINE = {
    "channel_1": "Pink",
    "channel_2": "Cyan",
    "channel_3": "Blue",
    "channel_4": "Purple",
    "channel_5": "Cold White",
}
CHANNEL_NAMES_PLANT_PRO = {
    # Kept as a compatibility profile name. FluvalConnect assigns Plant PRO
    # and Plant 4.0 the same APK light type and five-channel order.
    "channel_1": "Pink",
    "channel_2": "Blue",
    "channel_3": "Cold White",
    "channel_4": "Pure White",
    "channel_5": "Warm White",
}
# Back-compat alias used by tests / schedule helpers
CHANNEL_NAMES = CHANNEL_NAMES_AQUASKY
MODES = ["manual", "automatic", "professional"]
MODE_TO_CODE = {mode: index for index, mode in enumerate(MODES)}
DIAGNOSTIC_UPDATE_INTERVAL = 5
BLE_LOOKUP_TIMEOUT = 10
BLE_LOOKUP_RETRIES = 3
PREVIEW_STEP_SECONDS = 2
TRANSITION_STEP_SECONDS = 30
PREVIOUS_MODE_RESTORE_DELAY = 3
BACKGROUND_REFRESH_TIMEOUT = 10
BACKGROUND_REFRESH_HANDOFF_TIMEOUT = STATE_NOTIFY_TIMEOUT
DAY_MINUTES = 24 * 60
# FluvalConnect's preview: position = int(tick * 3.33), one tick per 100 ms.
PREVIEW_MINUTES_PER_SECOND = 33.3
PREVIEW_TICK_SECONDS = 0.1
LOST_TRACK = "Home Assistant lost track of the light before the command was sent. Try again"

_P = ParamSpec("_P")
_R = TypeVar("_R")


def serialized_device_command(
    method: Callable[Concatenate["Device", _P], Awaitable[_R]],
) -> Callable[Concatenate["Device", _P], Awaitable[_R]]:
    """Run one complete device command without interleaving another."""

    @wraps(method)
    async def wrapped(self: "Device", *args: _P.args, **kwargs: _P.kwargs) -> _R:
        async with self.command_transaction():
            return await method(self, *args, **kwargs)

    return cast(Callable[Concatenate["Device", _P], Awaitable[_R]], wrapped)


class Attribute(TypedDict, total=False):
    """Attributes used by entities like binary_sensor and number."""

    options: list[str]
    default: str | int | bool

    min: int
    max: int
    step: int
    value: Any

    is_on: bool
    extra: dict[str, Any]
    device_class: str
    native_unit_of_measurement: str | None


class Device:
    """Fluval BLE LED device class."""

    def __init__(
        self,
        name: str,
        device: BLEDevice | None = None,
        advertisement: AdvertisementData | None = None,
        advertisement_source: str | None = None,
        hass: HomeAssistant | None = None,
        config_data: dict[str, Any] | None = None,
        ping_interval: int = 10,
        active_time: int = 120,
    ) -> None:
        """Initialize the device."""
        config_data = config_data or {}
        self.hass = hass
        self.name = name or (device.name if device else None) or "Fluval"
        configured_product_id = config_data.get(CONF_PRODUCT_ID)
        self.product_id = (
            configured_product_id
            if isinstance(configured_product_id, int) and not isinstance(configured_product_id, bool)
            else None
        )
        if self.product_id is None and advertisement is not None:
            self.product_id = advertised_product_id(advertisement)
        product = product_from_id(self.product_id)
        self.model = (
            (product.model if product is not None else None)
            or config_data.get(CONF_MODEL)
            or detect_model((device.name if device else None) or name, advertisement)
        )
        self.lamp_profile = config_data.get(CONF_LAMP_PROFILE, DEFAULT_LAMP_PROFILE)
        self._channel_count_hint: int | None = None
        self._schedule_revisions = {"native_auto_schedule": 0, "native_pro_schedule": 0, "native_effect_schedule": 0}
        self.address = (config_data.get("mac") or (device.address if device else "")).upper()
        self.client: "Client | MqttClient | None" = None
        self._ping_interval = ping_interval
        self._active_time = active_time
        self.connected = False
        self.entry_id: str | None = None
        self.conn_info: dict[str, Any] = {
            "mac": self.address,
            "model": self.model,
            "product_id": self.product_id,
            "service_uuids": config_data.get("service_uuids", []),
            "service_data": config_data.get("service_data", {}),
        }
        self.facebd = self._uses_facebd_protocol(
            self.name,
            self.conn_info["service_uuids"],
            self.conn_info["service_data"],
            config_data.get("manufacturer_data", {}),
        )
        self.updates_connect: list[Callable[[], None]] = []
        self.updates_component: list[Callable[[], None]] = []
        self._last_diagnostic_update = 0.0
        self.values: dict[str, Any] = {}
        for channel in NUMBERS:
            self.values[channel] = 0
        self.values["mode"] = "manual"
        self.values["led_on_off"] = False
        self.values["effect"] = None
        self._effect_readback_revision = 0
        self._send_mark: dict[str, int] | None = None
        self._level_mark: dict[str, int] = {}  # the light's report counts when the last level packet left
        self.connection_losses = 0
        self._whole_manual_reports = 0
        # The last timed-effect record a FACEBD light reported, empty windows included.
        self.effect_record = b""
        # Raw stored payload, validated lazily because the channel count of an
        # unidentified fixture can change after the first readback.
        self._stored_manual_settings: Any = None
        # A bank confirmed and persisted this session wins over the stored one.
        self._session_manual_settings: dict[str, int] | None = None
        self._session_manual_identity: tuple[Any, ...] | None = None
        self._manual_settings_save: Callable[[dict[str, int]], Awaitable[None]] | None = None
        # P1-P4 banks for current lights, keyed by slot number as a string.
        self._manual_presets: dict[str, Any] = {}
        self._manual_presets_save: Callable[[dict[str, Any]], Awaitable[None]] | None = None
        # Set only when the latest Restore was refused for not being in Manual,
        # so the button shows that message instead of a stale BLE client error.
        self.restore_refusal_message: str | None = None
        self.firmware_version: str | None = None
        self.diagnostics: dict[str, Any] = {
            "status": "not_run",
            "configured_mac": self.address,
        }
        self._clock_synced = False
        # Immutable readback projections, separate from editable schedule and
        # manual channel caches used by commands.
        self._reported_schedule_points: dict[str, tuple[tuple[int, tuple[int, ...]], ...]] = {}
        self._classic_reported_mode: str | None = None
        # The raw schedule fields a current light reported last.
        self._schedule_fields: dict[int, Any] = {}
        self._scheduled_power_off = False
        self._control_readback_revision = {key: 0 for key in ("mode", "led_on_off", *NUMBERS)}
        self._clock_sync_started = False
        self._clock_sync_offset: timedelta | None = None
        self._clock_sent_offset: timedelta | None = None
        self._clock_resync_task: asyncio.Task[None] | None = None
        self._clock_sent_offset: timedelta | None = None
        # The app answers the light's offset key with the timezone: seen on this connection, or still to come.
        self._offset_reported = False
        self._offset_awaited = False
        self._clock_sync_lock = asyncio.Lock()
        self._command_transaction_lock = asyncio.Lock()
        self._queued_transactions = 0
        self._command_transaction_owner: asyncio.Task[Any] | None = None
        self._command_transaction_depth = 0
        self._command_generation = 0
        self._background_refresh_task: asyncio.Task[bool | None] | None = None
        self._background_refresh_warm = False
        self._last_mode_report: float | None = None
        self._transition_tasks: set[asyncio.Task[Any]] = set()
        # Preserve the exact colour HA requested while the decoded physical
        # channels still match it.  Plant RGB conversion is intentionally
        # lossy, so reconstructing RGB from those five channels would otherwise
        # make the colour picker jump after every status update.
        self._commanded_rgb: tuple[int, int, int] | None = None
        self._commanded_brightness: int | None = None
        self._commanded_channels: dict[str, int] | None = None
        self._commanded_at: float | None = None
        self._effect_restore_channels: dict[str, int] | None = None
        # Classic lamps are zeroed to clear weather on Off; this is the mix owed to the next On.
        self.effect_off_mix: dict[str, int] | None = None
        self._restore_previous_mode = bool(config_data.get(CONF_RESTORE_PREVIOUS_MODE, DEFAULT_RESTORE_PREVIOUS_MODE))
        self._channel_restore_mode: str | None = None
        self._channel_restore_task: asyncio.Task[None] | None = None
        self._preview_task: asyncio.Task[None] | None = None
        # The light did not take the last stop; the next command sends it again.
        self._preview_stop_owed = False
        self._reachability_unsub: Callable[[], None] | None = None
        self._advertisement_time: float | None = None

        if device and advertisement:
            self.update_ble(device, advertisement, advertisement_source)

    @property
    def mac(self) -> str:
        """Expose the MAC address of the device."""
        return self.address

    @property
    def model_name(self) -> str:
        """Expose a model name for Home Assistant device info."""
        return self.model

    @property
    def controls_available(self) -> bool:
        """Return true when HA has enough BLE info to attempt commands."""
        return bool(self.client or self.conn_info.get("last_seen"))

    @contextlib.asynccontextmanager
    async def command_transaction(
        self, *, supersede_transition: bool = True, stop_preview: bool | None = None
    ) -> AsyncIterator[None]:
        """Serialize a complete command while allowing nested device helpers.

        A command that supersedes transitions also stops a running preview first;
        reads and background work pass stop_preview=False.
        """
        task = asyncio.current_task()
        if task is not None and self._command_transaction_owner is task:
            self._command_transaction_depth += 1
            try:
                yield
            finally:
                self._command_transaction_depth -= 1
            return

        self._queued_transactions += 1
        try:
            background = self._background_refresh_task
            if background is not None and background is not task and not background.done():
                # Let an in-progress warm read finish briefly and hand over
                # its link. This grace applies only when controls arrive; it
                # must not shorten ordinary background/proxy read timeouts.
                if self._background_refresh_warm and not background.cancelling():
                    await asyncio.wait({background}, timeout=BACKGROUND_REFRESH_HANDOFF_TIMEOUT)
                if not background.done() and not background.cancelling():
                    background.cancel()
                try:
                    await asyncio.shield(background)
                except asyncio.CancelledError:
                    if task is not None and task.cancelling():
                        raise
                except Exception as err:
                    _LOGGER.debug("Background refresh cleanup failed: %s", type(err).__name__)
            await self._command_transaction_lock.acquire()
        except asyncio.CancelledError:
            if self._queued_transactions == 1 and not self._command_transaction_lock.locked():
                # Cancellation won the handoff. The previous owner left the
                # BLE link open for this operation, so it is ours to release.
                async with self._command_transaction_lock:
                    await self._disconnect_after_use()
            raise
        finally:
            self._queued_transactions -= 1
        self._command_transaction_owner = task
        self._command_transaction_depth = 1
        if supersede_transition:
            self._command_generation += 1
        try:
            if supersede_transition if stop_preview is None else stop_preview:
                await self._async_end_preview()
            yield
        finally:
            try:
                if not self._queued_transactions and task is not self._background_refresh_task:
                    await self._disconnect_after_use()
            finally:
                self._command_transaction_depth = 0
                self._command_transaction_owner = None
                self._command_transaction_lock.release()

    async def _disconnect_after_use(self) -> None:
        """Release an on-demand BLE link while holding the transaction lock."""
        if self._active_time < 0 and not self.preview_running and isinstance(self.client, Client):
            await self.client.disconnect()

    @property
    def preview_running(self) -> bool:
        """Return true while the lamp is being shown its programmed day."""
        return self._preview_task is not None

    async def async_start_preview(self, expected_mode: str | None = None) -> None:
        """Show the programmed day in about 43 s; raise ValueError when refused.

        The light only plays the schedule of its current mode; expected_mode refuses any other.
        """
        # A refused preview leaves a running transition or preview alone.
        async with self.command_transaction(supersede_transition=False):
            if not await self._async_prepare_command(refresh_state=True) or self.client is None:
                raise ValueError(self.command_error_message())
            mode = self.values.get("mode")
            if mode not in ("automatic", "professional"):
                raise ValueError("Select Automatic or Professional mode on the light before previewing")
            if expected_mode not in (None, mode):
                raise ValueError(
                    f"Select {expected_mode.capitalize()} mode on the light before previewing this schedule"
                )
            current = self._uses_wifi_protocol() or self._uses_spp_protocol()
            curve = () if current else await self._async_read_preview_curve(mode)
            # A stop the light did not take is sent again by the next command; the new start replaces that preview.
            await self.async_supersede()
            self.cancel_channel_mode_restore()
            if current:
                # A refused or cancelled start may still have reached the light.
                self._preview_stop_owed = True
                self._preview_stop_owed = not await self._async_send_preview(self._preview_packet(0), mode)
                if self._preview_stop_owed:
                    raise ValueError(self.command_error_message())
            self._preview_task = asyncio.create_task(self._async_run_preview(curve, mode))

    async def async_stop_preview(self, *, always: bool = False) -> bool:
        """Stop a running preview; false if the lamp did not take the stop.

        always sends the stop even when none is due: over local MQTT nothing tells that one got lost.
        """
        async with self.command_transaction(supersede_transition=False, stop_preview=False):
            self._preview_stop_owed |= always
            return await self._async_end_preview()

    async def _async_read_preview_curve(self, mode: str) -> tuple[tuple[int, tuple[int, ...]], ...]:
        """Classic lamps only take levels, so read their schedule first."""
        key = "native_auto_schedule" if mode == "automatic" else "native_pro_schedule"
        if await self.async_refresh_state(schedule=key) and self.values.get("mode") == mode:
            schedule = editor_schedule(self.values.get(key))
            points = self._classic_auto_schedule_points(schedule) if mode == "automatic" else schedule or []
            curve = tuple((p["minute"], tuple(p[channel] for channel in self.numbers())) for p in points)
            if interpolate_levels(curve, 0) is not None:
                return curve
        raise ValueError("The light does not report a schedule to preview")

    def _preview_packet(self, value: int) -> bytes:
        """Position/stop for current controllers; classic has only a stop frame."""
        if self._uses_wifi_protocol():
            return protocol.cbor_map({119: value})
        if self._uses_spp_protocol():
            return protocol.spp_command({51: value})
        return protocol.old_packet(bytes((0x68, protocol.OLD_AUTO_PREVIEW_STOP)))

    async def _async_send_preview(self, packet: bytes, mode: str | None = None) -> bool:
        """Send one preview packet; with mode, only while the light is still in it."""
        # Unpaced and unverified; not a user command, so no write diagnostics.
        still_valid = None if mode is None else lambda: self._state_current() and self.values.get("mode") == mode
        return self.client is not None and bool(
            await self.client.send_now(packet, verify=False, pace=False, still_valid=still_valid)
        )

    async def _async_run_preview(self, curve, mode: str) -> None:
        """Stream classic levels, or wait while a current lamp runs the day itself."""
        task = asyncio.current_task()
        loop = asyncio.get_running_loop()
        started = loop.time()
        try:
            # Position comes from elapsed time, so a slow link skips frames.
            while (minute := int((loop.time() - started) * PREVIEW_MINUTES_PER_SECOND)) < DAY_MINUTES - 1:
                if levels := interpolate_levels(curve, minute):
                    frame = bytearray((0x68, protocol.OLD_AUTO_PREVIEW))
                    for level in levels:
                        frame.extend(level.to_bytes(2, "big"))
                    async with self.command_transaction(supersede_transition=False):
                        if not await self._async_send_preview(protocol.old_packet(frame), mode):
                            await self._async_send_preview_stop(DAY_MINUTES - 1)
                            return
                elif isinstance(self.client, Client):
                    self.client.ping()
                await asyncio.sleep(PREVIEW_TICK_SECONDS)
            async with self.command_transaction(supersede_transition=False):
                self._preview_task = None
                await self._async_send_preview_stop(DAY_MINUTES)
        finally:
            if self._preview_task is task:
                self._preview_task = None
                async with self.command_transaction(supersede_transition=False):
                    pass  # releases an on-demand link after a failed frame

    async def async_supersede(self) -> bool:
        """End a running transition and preview, inside a transaction; false if the lamp did not take the stop."""
        self._command_generation += 1
        return await self._async_end_preview()

    async def _async_end_preview(self) -> bool:
        """Cancel the preview and tell the lamp, inside an active transaction."""
        task = self._preview_task
        if task is asyncio.current_task() or (task is None and not self._preview_stop_owed):
            return True
        self._preview_stop_owed = True
        self._drop_preview()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        # Sends the stop that is due, once the connection tells which protocol the light speaks.
        return await self._async_prepare_command() and not self._preview_stop_owed

    async def _async_send_preview_stop(self, position: int) -> bool:
        self._preview_stop_owed = not await self._async_send_preview(self._preview_packet(position))
        return not self._preview_stop_owed

    def _drop_preview(self) -> None:
        """End the preview task without sending anything."""
        task = self._preview_task
        if task is not None and task is not asyncio.current_task():
            self._preview_task = None
            task.cancel()

    def touch_seen(self, *, rssi: int | None = None, notify: bool = True) -> None:
        """Record successful advertisement, connection, or command activity."""
        self.conn_info["last_seen"] = datetime.now(UTC)
        if rssi is not None:
            self.conn_info["rssi"] = rssi
            self.conn_info["rssi_updated_at"] = self.conn_info["last_seen"]
        if notify:
            for handler in self.updates_connect:
                handler()
        if not self.connected:
            self._schedule_reachability_refresh()

    def cancel_reachability_refresh(self) -> None:
        """Cancel the pending reachability expiry callback."""
        if self._reachability_unsub is not None:
            self._reachability_unsub()
            self._reachability_unsub = None

    def cancel_channel_mode_restore(self, *, clear_saved_mode: bool = True) -> None:
        """Cancel a delayed mode restoration after manual channel control."""
        task = self._channel_restore_task
        self._channel_restore_task = None
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
        if clear_saved_mode:
            self._channel_restore_mode = None

    async def async_cancel_channel_mode_restore(self) -> None:
        """Cancel and finish pending background tasks during unload."""
        self._drop_preview()
        if self._clock_resync_task is not None:
            self._clock_resync_task.cancel()
            await asyncio.gather(self._clock_resync_task, return_exceptions=True)
        task = self._channel_restore_task
        self.cancel_channel_mode_restore()
        if task is not None and task is not asyncio.current_task():
            await asyncio.gather(task, return_exceptions=True)

    def _schedule_channel_mode_restore(self) -> None:
        """Restore the pre-adjustment fixture mode after a short quiet period."""
        if not self._restore_previous_mode or self._channel_restore_mode is None:
            return
        self.cancel_channel_mode_restore(clear_saved_mode=False)
        self._channel_restore_task = asyncio.create_task(self._async_restore_channel_mode())

    async def _async_restore_channel_mode(self) -> None:
        """Wait for quiet, then restore the mode displaced by channel control."""
        try:
            await asyncio.sleep(PREVIOUS_MODE_RESTORE_DELAY)
            if any(self._channel_values()) or self.values.get("mode") != "manual":
                self._channel_restore_mode = None
                return
            restore_mode = self._channel_restore_mode
            self._channel_restore_task = None
            self._channel_restore_mode = None
            if restore_mode is not None and not await self.async_select_option("mode", restore_mode):
                _LOGGER.warning(
                    "Could not restore Fluval mode %s after channel controls reached zero",
                    restore_mode,
                )
            else:
                for handler in self.updates_component:
                    handler()
        except asyncio.CancelledError:
            return
        finally:
            if self._channel_restore_task is asyncio.current_task():
                self._channel_restore_task = None

    @callback
    def _on_reachability_expired(self, _now: datetime) -> None:
        """Refresh entities when the recent-activity window expires."""
        self._reachability_unsub = None
        if self._bluetooth_presence():
            self._refresh_advertisement_time()
            self._schedule_reachability_refresh()
        for handler in self.updates_connect:
            handler()

    def _bluetooth_presence(self) -> bool | None:
        """Use HA's connectable advertisement history when available."""
        present = getattr(bluetooth, "async_address_present", None)
        if self.hass is None or present is None:
            return None
        return bool(present(self.hass, self.address, connectable=True))

    def _refresh_advertisement_time(self) -> bool:
        """Copy the latest real advertisement time, not the time of this check."""
        last_info = getattr(bluetooth, "async_last_service_info", None)
        if self.hass is None or last_info is None:
            return False
        info = last_info(self.hass, self.address, connectable=True)
        return self._record_advertisement_time(getattr(info, "time", None))

    def _record_advertisement_time(self, timestamp: object) -> bool:
        """Convert the Bluetooth manager's monotonic sample to wall time."""
        if not isinstance(timestamp, (int, float)) or not isfinite(timestamp) or timestamp < 0:
            return False
        if self._advertisement_time is None or timestamp > self._advertisement_time:
            age = max(0.0, monotonic() - timestamp)
            self.conn_info["advertisement_updated_at"] = datetime.now(UTC) - timedelta(seconds=age)
            self._advertisement_time = timestamp
        return True

    @callback
    def bluetooth_unavailable(self, info: object) -> None:
        """Refresh entities as soon as HA drops the connectable address."""
        if self._bluetooth_presence() is False:
            self._record_advertisement_time(getattr(info, "time", None))
            self.cancel_reachability_refresh()
            for handler in self.updates_connect:
                handler()

    def _schedule_reachability_refresh(self) -> None:
        """Schedule a one-shot refresh at the recent-activity expiry."""
        if self.hass is None:
            return

        presence = self._bluetooth_presence()
        if presence is not None:
            if not presence or self._reachability_unsub is not None:
                return
            self._reachability_unsub = async_track_point_in_time(
                self.hass, self._on_reachability_expired, datetime.now(UTC) + timedelta(seconds=REACHABLE_SECONDS)
            )
            return
        if self.connected:
            return
        self.cancel_reachability_refresh()
        last_seen = self.conn_info.get("last_seen")
        if not isinstance(last_seen, datetime):
            return
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=UTC)

        expiry = last_seen + timedelta(seconds=REACHABLE_SECONDS)
        if expiry <= datetime.now(UTC):
            self._on_reachability_expired(datetime.now(UTC))
            return
        self._reachability_unsub = async_track_point_in_time(
            self.hass,
            self._on_reachability_expired,
            expiry,
        )

    def update_ble(
        self,
        device: BLEDevice,
        advertisement: AdvertisementData,
        source: str | None = None,
    ) -> None:
        """Update BLE metadata."""
        self.address = device.address
        self.conn_info["mac"] = device.address
        advertisement_source = source or self._source_from_device(device)
        active_source = self.conn_info.get("active_connection_source_address")
        # The RSSI entity describes the route controlling the fixture while a
        # GATT session is active. An advertisement heard by another scanner is
        # still retained in downloadable diagnostics, but must not replace the
        # active route's signal sample.
        route_rssi = advertisement.rssi if not self.connected or advertisement_source == active_source else None
        self.touch_seen(rssi=route_rssi, notify=False)
        if not self._refresh_advertisement_time() and self._advertisement_time is None:
            self.conn_info["advertisement_updated_at"] = self.conn_info.get("last_seen")
        self._record_advertisement_source(advertisement_source, advertisement.rssi)
        if self.connected:
            self._schedule_reachability_refresh()
        self.conn_info["service_uuids"] = list(advertisement.service_uuids)
        self.conn_info["service_data"] = {key: bytes(value).hex() for key, value in advertisement.service_data.items()}
        product_id = advertised_product_id(advertisement)
        if product_id is not None:
            self.product_id = product_id
            self.conn_info["product_id"] = product_id
            self.diagnostics["product_id"] = product_id
            product = product_from_id(product_id)
            if product is not None and product.model is not None:
                self.model = product.model
                self.conn_info["model"] = self.model
        # Only classic lights advertise firmware; current ones report it in readback.
        if (firmware := firmware_from_manufacturer_data(advertisement.manufacturer_data)) is not None:
            if self._store_firmware_version(firmware):
                for handler in self.updates_component:
                    handler()
        self.facebd = self._uses_facebd_protocol(
            device.name,
            advertisement.service_uuids,
            advertisement.service_data,
            advertisement.manufacturer_data,
        )

        if self.client is None:
            self.client = self._new_client(device)
        else:
            if self.conn_info.get("transport") != "local_mqtt":
                cast(Client, self.client).device = device

        self._notify_diagnostics_throttled()
        for handler in self.updates_component:
            handler()

    @staticmethod
    def _source_from_device(device: BLEDevice) -> str | None:
        """Return the HA scanner source embedded in a connectable BLEDevice."""
        details = device.details if isinstance(device.details, dict) else {}
        source = details.get("source")
        return str(source) if source else None

    def _source_metadata(self, source: str | None) -> dict[str, str | None]:
        """Resolve an HA scanner source to a stable name and scanner type."""
        source_name = None
        source_type = None
        if self.hass is not None and source:
            get_scanner = getattr(bluetooth, "async_scanner_by_source", None)
            scanner = get_scanner(self.hass, source) if get_scanner else None
            if scanner is not None:
                source_name = getattr(scanner, "name", None)
                details = getattr(scanner, "details", None)
                scanner_type = getattr(details, "scanner_type", None)
                source_type = getattr(scanner_type, "value", None) or (
                    str(scanner_type) if scanner_type is not None else None
                )
        # Scanner names commonly append the source address in parentheses.
        # Addresses belong in downloadable diagnostics, not entity state.
        address_suffix = f" ({source})" if source else ""
        if source_name and address_suffix and source_name.endswith(address_suffix):
            source_name = source_name[: -len(address_suffix)]
        if source_name == source:
            source_name = None
        return {
            "source": source,
            "source_name": source_name,
            "source_type": source_type,
        }

    def _record_advertisement_source(self, source: str | None, rssi: int | None) -> None:
        """Record the latest advertisement separately from route diagnostics."""
        metadata = self._source_metadata(source)
        self.conn_info.update(
            {
                "advertisement_source": metadata["source_name"],
                "advertisement_source_address": metadata["source"],
                "advertisement_source_type": metadata["source_type"],
                "advertisement_rssi": rssi,
            }
        )

    def _record_active_connection_source(
        self,
        device: BLEDevice,
        connected_source: str | None = None,
    ) -> None:
        """Snapshot the selected HA route after GATT setup succeeds."""
        source = connected_source or self._source_from_device(device)
        metadata = self._source_metadata(source)
        self.conn_info.update(
            {
                "active_connection_source": metadata["source_name"],
                "active_connection_source_address": metadata["source"],
                "active_connection_source_type": metadata["source_type"],
                "active_connection_connected_at": datetime.now(UTC),
            }
        )
        route_rssi = self._scanner_rssi(source)
        if route_rssi is None:
            # A stale value from another scanner is worse than no value.
            self.conn_info.pop("rssi", None)
            self.conn_info.pop("rssi_updated_at", None)
        else:
            # Scanner lookup returns a cached advertisement, not a new radio
            # measurement. Its receive time is not supplied by this API.
            self.conn_info["rssi"] = route_rssi
            self.conn_info["rssi_updated_at"] = None

    def _scanner_rssi(self, source: str | None) -> int | None:
        """Return the latest connectable advertisement RSSI for one scanner."""
        if self.hass is None or not source:
            return None
        scanner_devices = bluetooth.async_scanner_devices_by_address(
            self.hass,
            self.address,
            connectable=True,
        )
        for scanner_device in scanner_devices:
            if str(scanner_device.scanner.source) == source:
                return scanner_device.advertisement.rssi
        return None

    def set_connected(self, connected: bool):
        """Set active GATT status while tracking fixture reachability."""
        self.connected = connected
        if connected:
            self.touch_seen(notify=False)
            if self._bluetooth_presence() is None:
                self.cancel_reachability_refresh()
            else:
                self._schedule_reachability_refresh()
        else:
            self.connection_losses += 1
            # Allow clock sync again on the next successful connect (#8).
            self._clock_synced = False
            self._clock_sync_started = False
            self._offset_reported = self._offset_awaited = False
            self._schedule_reachability_refresh()

        for handler in self.updates_connect:
            handler()
        for handler in self.updates_component:
            handler()

    def is_reachable(self) -> bool:
        """Return whether the fixture has a live session or recent activity."""
        if self.connected:
            return True
        if (presence := self._bluetooth_presence()) is not None:
            return presence
        last_seen = self.conn_info.get("last_seen")
        if not isinstance(last_seen, datetime):
            return False
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=UTC)
        return (datetime.now(UTC) - last_seen).total_seconds() <= REACHABLE_SECONDS

    def command_error_message(self) -> str:
        """Return the most useful available BLE command error."""
        if self.client is not None and self.client.last_error:
            return self.client.last_error
        return self.diagnostics.get("last_error") or "Fluval BLE command failed"

    def _notify_diagnostics_throttled(self):
        """Notify diagnostic entities at most once per interval."""
        now = monotonic()
        if now - self._last_diagnostic_update < DIAGNOSTIC_UPDATE_INTERVAL:
            return

        self._last_diagnostic_update = now
        for handler in self.updates_connect:
            handler()

    def _record_native_schedule_readback(
        self,
        *,
        protocol_name: str,
        auto: dict[str, Any] | None = None,
        professional: list[dict[str, Any]] | None = None,
    ) -> bool:
        """Store protocol-neutral fixture schedule readback."""
        if auto is None and professional is None:
            return False
        if auto is not None:
            self._schedule_revisions["native_auto_schedule"] += 1
            self.values["native_auto_schedule"] = auto
            self.diagnostics["native_auto_schedule"] = auto
        if professional is not None:
            self._schedule_revisions["native_pro_schedule"] += 1
            self.values["native_pro_schedule"] = professional
            self.diagnostics["native_pro_schedule"] = professional
        if protocol_name == "classic":
            for mode, schedule in (("automatic", auto), ("professional", professional)):
                if schedule is None:
                    continue
                points: list[dict[str, Any]] = (
                    self._classic_auto_schedule_points(schedule) if mode == "automatic" else professional or []
                )
                try:
                    self._reported_schedule_points[mode] = tuple(
                        (int(point["minute"]), tuple(int(point[channel]) for channel in self.numbers()))
                        for point in points
                    )
                except (KeyError, TypeError, ValueError):
                    self._reported_schedule_points.pop(mode, None)
        self.diagnostics.update(
            {
                "native_schedule_protocol": protocol_name,
                "native_schedule_readback_at": datetime.now(UTC).isoformat(),
            }
        )
        return True

    def _merge_schedule_fields(
        self, data: dict[int, Any], key: str, fields: tuple[int, ...], decode: Callable[..., Any]
    ) -> bool:
        """Apply a report of some fields of a known schedule; its other fields are older, so it is not a fresh one."""
        reported = {field: data[field] for field in fields if field in data}
        self._schedule_fields.update(reported)
        if not reported or not self._schedule_revisions[key]:
            return False
        # None when the fields do not fit together: the schedule is unknown until the rest arrives.
        schedule = decode(self._schedule_fields, channel_count=self._resolved_channel_count())
        if schedule == self.values.get(key):
            return False
        self.values[key] = self.diagnostics[key] = schedule
        return True

    def uses_classic_scheduled_state(self) -> bool:
        """Whether the active classic mode omits live channel/power readback."""
        return (
            self.diagnostics.get("native_schedule_protocol") == "classic"
            and not self._uses_wifi_protocol()
            and not self._uses_spp_protocol()
            and self.values.get("mode") in ("automatic", "professional")
        )

    def manual_channels_are_stored(self) -> bool:
        """Whether current-controller channels describe a separate Manual bank."""
        return self.values.get("mode") in ("automatic", "professional") and (
            self._uses_wifi_protocol() or self._uses_spp_protocol()
        )

    def expected_scheduled_on(self, now: datetime | None = None) -> bool | None:
        """Project stored fixture output without mutating command state.

        Use the same host-local wall time as old_clock_packet. A normal idle
        disconnect does not erase the last clock synchronization or schedule.
        This is explicitly assumed state, not physical illumination telemetry.
        """
        if not self.uses_classic_scheduled_state():
            return None
        if self._scheduled_power_off:
            return False
        if not self.diagnostics.get("clock_synced_at"):
            return None
        moment = now or self._local_now()
        # Static ramps do not describe the instantaneous weather animation.
        effect_schedule = self.values.get("native_effect_schedule", [])
        if isinstance(effect_schedule, list) and weather_may_be_active(effect_schedule, moment):
            return None
        levels = interpolate_levels(
            self._reported_schedule_points.get(str(self.values.get("mode")), ()),
            moment.hour * 60 + moment.minute,
        )
        return any(levels) if levels is not None else None

    async def _async_read_schedule_projection(self, native_protocol: str) -> None:
        """Refresh classic readback after a write, never from the display timer.

        Submission and readback are distinct: a failed read must not restore
        the previous schedule or turn a successful write into a failed write.
        The command has already established a connection; no extra mode switch
        or clock synchronization is needed here.
        """
        if native_protocol != "classic":
            return
        if self.client is not None:
            try:
                if not await self.client.request_state():
                    _LOGGER.debug("Classic command sent; output projection awaits fresh readback")
            except (TimeoutError, BleakError):
                _LOGGER.debug("Unable to refresh classic schedule after command", exc_info=True)
        for handler in self.updates_component:
            handler()

    def _record_native_effect_schedule_readback(
        self,
        *,
        protocol_name: str,
        windows: list[dict[str, Any]] | None,
    ) -> bool:
        """Store protocol-neutral fixture-owned timed-effect readback."""
        if windows is None:
            return False
        normalized = [
            {
                **window,
                "effect": self._native_effect_name(window["effect_id"]),
            }
            for window in windows
        ]
        self._schedule_revisions["native_effect_schedule"] += 1
        self.values["native_effect_schedule"] = normalized
        self.diagnostics["native_effect_schedule"] = normalized
        if protocol_name == "spp" and self.uses_plant_spectrum():
            # Backward-compatible diagnostics key from the original
            # Plant-PRO-only implementation. Reef fixtures use only the
            # protocol-neutral key above.
            self.diagnostics["plant_pro_effect_schedule"] = normalized
        self.diagnostics.update(
            {
                "native_schedule_protocol": protocol_name,
                "native_schedule_readback_at": datetime.now(UTC).isoformat(),
            }
        )
        return True

    def _forget_effect_schedule(self) -> bool:
        """The light reported timed effects that cannot be read, so what was read before no longer holds."""
        if self.values.get("native_effect_schedule") is None:
            return False
        self.values["native_effect_schedule"] = None
        return True

    def numbers(self) -> list[str]:
        """List of numbers provided by the device."""
        if self._resolved_channel_count() == 4:
            return list(AQUASKY_NUMBERS)
        return list(NUMBERS)

    def _resolved_channel_count(self) -> int:
        """Return the APK channel count, with fallbacks for unidentified fixtures."""
        if (product := product_from_id(self.product_id)) is not None:
            return product.channel_count
        profile = (self.lamp_profile or LAMP_PROFILE_AUTO).lower()
        if profile == LAMP_PROFILE_AQUASKY:
            return 4
        if profile == LAMP_PROFILE_AQUASKY3:
            return 4
        if profile in (LAMP_PROFILE_PLANT, LAMP_PROFILE_PLANT_PRO, LAMP_PROFILE_MARINE):
            return 5
        if self._channel_count_hint in (4, 5):
            return self._channel_count_hint
        if self._uses_spp_protocol():
            # FluvalConnect's current FFF0/SPP command schema always carries
            # five emitters for both Plant and Reef products. This is live
            # protocol evidence, not a product inference from the name.
            return 5
        # Keep the historical five-channel superset until an APK product ID,
        # explicit profile, or decoded controller response resolves the real
        # count. Do not infer a layout from a user-editable Bluetooth name.
        return 5

    def _channel_labels(self) -> dict[str, str]:
        """Return channel labels for the active lamp profile."""
        if (product := product_from_id(self.product_id)) is not None:
            if product.spectrum == "plant":
                return CHANNEL_NAMES_PLANT
            if product.spectrum == "rgbw":
                return CHANNEL_NAMES_AQUASKY
            if product.spectrum == "marine":
                return CHANNEL_NAMES_MARINE

        profile = (self.lamp_profile or LAMP_PROFILE_AUTO).lower()
        if profile == LAMP_PROFILE_PLANT_PRO:
            return CHANNEL_NAMES_PLANT_PRO
        if profile == LAMP_PROFILE_PLANT:
            return CHANNEL_NAMES_PLANT
        if profile == LAMP_PROFILE_MARINE:
            return CHANNEL_NAMES_MARINE
        if profile in (LAMP_PROFILE_AQUASKY, LAMP_PROFILE_AQUASKY3):
            return CHANNEL_NAMES_AQUASKY
        # Unknown automatic fixtures retain generic Channel N labels until
        # product identity or an explicit profile supplies APK channel names.
        return {}

    def spectrum_profile(self) -> str | None:
        """Return the APK spectrum asset family for this exact fixture."""
        if (product := product_from_id(self.product_id)) is not None:
            return product.spectrum_profile

        # Explicit profile choices are the only safe fallback when no APK
        # product ID was decoded. Auto detection must not invent a generation.
        profile = (self.lamp_profile or LAMP_PROFILE_AUTO).lower()
        selected = {
            LAMP_PROFILE_AQUASKY: "aquasky_legacy",
            LAMP_PROFILE_AQUASKY3: "aquasky_current",
            LAMP_PROFILE_PLANT: "plant_legacy",
            LAMP_PROFILE_PLANT_PRO: "plant_current",
            LAMP_PROFILE_MARINE: "reef_legacy",
        }.get(profile)
        if selected is not None:
            return selected

        # A family or generation in a Bluetooth name is not sufficient to
        # choose between the APK's old and current measured spectrum assets.
        # Keep automatic selection product-ID based; users can still select an
        # explicit fixture profile when an advertisement has no decodable ID.
        return None

    def uses_plant_spectrum(self) -> bool:
        """Return whether the fixture uses the five-channel Plant spectrum."""
        return self._channel_labels() in (
            CHANNEL_NAMES_PLANT,
            CHANNEL_NAMES_PLANT_PRO,
        )

    def uses_marine_spectrum(self) -> bool:
        """Return whether the fixture uses the five-channel Reef spectrum."""
        if (product := product_from_id(self.product_id)) is not None:
            return product.spectrum == "marine"
        return self._channel_labels() == CHANNEL_NAMES_MARINE

    def light_mode(self) -> str:
        """Return the native Home Assistant colour mode for this fixture."""
        if self.spectrum_profile() is None:
            return "brightness"
        if self.uses_plant_spectrum() or self.uses_marine_spectrum():
            return "rgb"
        return "rgb_white"

    def master_brightness(self) -> int:
        """Overall brightness as the brightest supported channel."""
        chans = self.numbers()
        return max((self.values.get(ch, 0) for ch in chans), default=0)

    def light_brightness_255(self) -> int:
        """Return the current light brightness on Home Assistant's 0-255 scale."""
        if self._commanded_state_matches() and self._commanded_brightness is not None:
            return self._commanded_brightness
        return round(self.master_brightness() / 100 * 255)

    def light_rgb_255(self) -> tuple[int, int, int]:
        """Return a five-channel APK spectrum as an sRGB colour."""
        if self._commanded_state_matches() and self._commanded_rgb is not None:
            return self._commanded_rgb

        profile = self.spectrum_profile()
        if profile is None:
            return (0, 0, 0)
        return channel_percentages_to_rgb(
            profile,
            tuple(int(self.values.get(channel, 0)) for channel in self.numbers()),
        )

    def aquasky_white_mode(self) -> bool:
        """Return whether an AquaSky is using only its independent white channel."""
        return (
            all(int(self.values.get(channel, 0)) == 0 for channel in AQUASKY_NUMBERS[:3])
            and int(self.values.get("channel_4", 0)) > 0
        )

    def aquasky_rgb_255(self) -> tuple[int, int, int]:
        """Return AquaSky's APK channel state as one Home Assistant RGB colour."""
        if self._commanded_state_matches() and self._commanded_rgb is not None:
            return self._commanded_rgb
        profile = self.spectrum_profile()
        if profile is None:
            return (0, 0, 0)
        percentages = tuple(int(self.values.get(channel, 0)) for channel in AQUASKY_NUMBERS)
        # FluvalConnect names channel 4 Pure White. Report that native mode as
        # neutral RGB so Home Assistant's single colour picker shows white.
        if percentages[3] > 0 and not any(percentages[:3]):
            return (255, 255, 255)
        return channel_percentages_to_rgb(
            profile,
            percentages,
        )

    def channels_from_aquasky_rgb(
        self,
        rgb: tuple[int, int, int],
        brightness: int,
    ) -> dict[str, int]:
        """Translate HA RGB to AquaSky's APK-defined RGBW emitters."""
        # Home Assistant's colour wheel expresses neutral white as equal RGB.
        # Use Fluval's much brighter dedicated Pure White emitter for that
        # achromatic request. Chromatic requests fit only R/G/B so pastel
        # colours cannot be washed out by the physical white bank.
        # HA's frontend can quantize a neutral picker selection a few counts
        # away from exact equality (for example 255/255/250). Treat that tiny
        # chroma as neutral without collapsing genuinely pastel colours.
        if max(rgb) > 0 and max(rgb) - min(rgb) <= AQUASKY_NEUTRAL_RGB_TOLERANCE:
            return self.channels_from_aquasky_white(brightness)
        profile = self.spectrum_profile()
        if profile is None:
            return {channel: 0 for channel in AQUASKY_NUMBERS}
        levels = rgb_to_channel_percentages(profile, rgb, brightness, channel_count=3)
        return {
            **dict(zip(AQUASKY_NUMBERS[:3], levels, strict=True)),
            "channel_4": 0,
        }

    def channels_from_aquasky_white(self, brightness: int) -> dict[str, int]:
        """Map neutral HA RGB to only the AquaSky Pure White channel."""
        return {
            "channel_1": 0,
            "channel_2": 0,
            "channel_3": 0,
            "channel_4": self._ha_component_to_percent(255, brightness),
        }

    @staticmethod
    def _ha_component_to_percent(component: int, brightness: int) -> int:
        """Scale one HA colour component and brightness to a channel percent."""
        component = max(0, min(255, int(component)))
        brightness = max(0, min(255, int(brightness)))
        return max(0, min(100, round(component / 255 * brightness / 255 * 100)))

    def channels_from_rgb(
        self,
        rgb: tuple[int, int, int],
        brightness: int,
    ) -> dict[str, int]:
        """Fit HA RGB to the APK-measured five-channel spectrum."""
        profile = self.spectrum_profile()
        if profile is None:
            return {channel: 0 for channel in self.numbers()}
        levels = rgb_to_channel_percentages(profile, rgb, brightness)
        return dict(zip(self.numbers(), levels, strict=True))

    def remember_commanded_light(
        self,
        channels: dict[str, int],
        *,
        rgb: tuple[int, int, int] | None = None,
        brightness: int,
    ) -> None:
        """Remember the exact HA colour while device channels still match it."""
        self._commanded_channels = {channel: max(0, min(100, int(channels[channel]))) for channel in self.numbers()}
        self._commanded_at = monotonic()
        self._commanded_brightness = max(1, min(255, int(brightness)))
        self._commanded_rgb = (
            (
                max(0, min(255, int(rgb[0]))),
                max(0, min(255, int(rgb[1]))),
                max(0, min(255, int(rgb[2]))),
            )
            if rgb is not None
            else None
        )

    def clear_commanded_light(self) -> None:
        """Forget a cached HA colour after a non-light channel change."""
        self._commanded_rgb = None
        self._commanded_brightness = None
        self._commanded_channels = None
        self._commanded_at = None

    def _commanded_state_matches(self) -> bool:
        """Return whether a locally commanded colour is still authoritative."""
        if self._commanded_channels is None:
            return False
        if all(int(self.values.get(channel, -1)) == value for channel, value in self._commanded_channels.items()):
            return True
        # Classic controllers can emit one pre-command status notification
        # immediately after accepting 6804.  Keep only a short grace period;
        # later device changes must replace the cached HA colour.
        return self._commanded_at is not None and monotonic() - self._commanded_at < 2.0

    @serialized_device_command
    async def async_apply_light_channels(self, values: dict[str, int]) -> bool:
        """Apply colour channels and ensure the physical fixture is powered on."""
        if not await self.async_set_channels(values):
            return False
        self.clear_commanded_light()
        # Channel application owns power sequencing, not delayed cached state.
        return True

    def supports_classic_effects(self) -> bool:
        """Return whether available BLE evidence identifies a classic controller."""
        product = product_from_id(self.product_id)
        if product is not None:
            if product.native_effect_count != 11:
                return False
        else:
            profile = (self.lamp_profile or LAMP_PROFILE_AUTO).lower()
            if profile not in (LAMP_PROFILE_AQUASKY, LAMP_PROFILE_AQUASKY3):
                return False
        if self.client is not None and self.client.command_write_uuid:
            return str(self.client.command_write_uuid).lower().startswith("00001001")

        service_uuids = [str(uuid).lower() for uuid in self.conn_info.get("service_uuids", [])]
        return any(uuid.startswith(("00001000", "00001002")) for uuid in service_uuids) and not any(
            uuid.startswith(("facebd", "0000fff0")) for uuid in service_uuids
        )

    def effect_list(self) -> list[str]:
        """Return the APK-defined effect catalogue for this product."""
        product = product_from_id(self.product_id)
        if product is not None:
            if product.native_effect_count == 4:
                return four_effect_list()
            if product.native_effect_count == 11:
                return classic_effect_list()
            return []
        if self.supports_plant_pro_effects():
            return four_effect_list()
        return classic_effect_list() if self.supports_classic_effects() or self.supports_facebd_effects() else []

    def effect_window_limit(self) -> int:
        """Return how many timed effects this light stores (FluvalConnect AutoFragment 377-389)."""
        if not self.effect_list():
            return 0
        return 7 if self._uses_wifi_protocol() and int(self.firmware_version or 0) > 6 else 1

    def supports_facebd_effects(self) -> bool:
        """Return whether BLE evidence identifies an effect-capable FACEBD controller."""
        if not self._uses_wifi_protocol():
            return False
        product = product_from_id(self.product_id)
        if product is not None:
            return product.native_effect_count in (4, 11)
        return self.lamp_profile == LAMP_PROFILE_AQUASKY3

    def supports_plant_pro_effects(self) -> bool:
        """Return whether available evidence identifies a four-effect controller."""
        product = product_from_id(self.product_id)
        if product is not None:
            return product.native_effect_count == 4
        return self.lamp_profile == LAMP_PROFILE_PLANT_PRO

    def uses_four_effect_catalogue(self) -> bool:
        """Return whether the APK assigns this product the four-effect catalogue."""
        return self.supports_plant_pro_effects()

    def _native_effect_id(self, effect: str) -> int | None:
        """Resolve an effect name using this product's APK catalogue."""
        return four_effect_id(effect) if self.uses_four_effect_catalogue() else effect_id(effect)

    def _native_effect_name(self, effect_code: int) -> str | None:
        """Resolve a wire effect ID using this product's APK catalogue."""
        return four_effect_name(effect_code) if self.uses_four_effect_catalogue() else effect_name(effect_code)

    def _store_native_effect_code(self, effect_code: int) -> bool:
        """Store only the APK's explicit off sentinel or a catalogued effect."""
        if effect_code == 0:
            self._effect_readback_revision += 1
            self.values["effect"] = None
            return True
        effect = self._native_effect_name(effect_code)
        if effect is None:
            return False
        self._effect_readback_revision += 1
        self.values["effect"] = effect
        return True

    def _channel_snapshot(self) -> dict[str, int]:
        """Return the current supported static channel values."""
        return {channel: int(self.values.get(channel, 0)) for channel in self.numbers()}

    def _channels_after_effect(self) -> dict[str, int]:
        """Return the last known static channel mix for leaving an effect."""
        targets = self._effect_restore_channels or self.effect_off_mix or self._channel_snapshot()
        # The APK never invents a full-brightness neutral channel when no
        # static state exists. Preserve an exact known snapshot, or write the
        # exact all-zero manual state and let the normal power path switch off.
        return dict(targets)

    def _clear_effect_state(self) -> None:
        """Clear controller-effect state after a successful static command."""
        self.values["effect"] = None
        self._effect_restore_channels = None

    @serialized_device_command
    async def async_set_effect(self, effect: str) -> bool:
        """Start one APK-native effect on a supported Fluval controller."""
        if not await self._async_prepare_command():
            _LOGGER.warning("Cannot set Fluval effect before BLE device is available")
            return False

        spp = self._uses_spp_protocol()
        facebd = self._uses_wifi_protocol()
        effect_code = self._native_effect_id(effect)
        if effect_code is None:
            return False
        if facebd and not self.supports_facebd_effects():
            _LOGGER.warning("FACEBD weather effects require an AquaSky controller identity")
            return False
        if not spp and not facebd and not self.supports_classic_effects():
            _LOGGER.warning(
                "Classic weather effects are not valid for Fluval transport %s",
                self.client.command_write_uuid if self.client else None,
            )
            return False

        classic = not spp and not facebd
        packets: list[tuple[str, bytes]] = []
        # A classic light reports the user's mix in Manual mode only, so its last answer must be from there.
        if self.values.get("mode") != "manual" or (classic and self._classic_reported_mode not in (None, "manual")):
            packets.append(
                (
                    "mode",
                    protocol.spp_mode_packet(MODE_TO_CODE["manual"])
                    if spp
                    else protocol.wifi_mode_packet(MODE_TO_CODE["manual"])
                    if facebd
                    else protocol.old_mode_packet(MODE_TO_CODE["manual"]),
                )
            )
        packets.append(
            (
                "power",
                protocol.spp_switch_packet(True)
                if spp
                else protocol.wifi_switch_packet(True)
                if facebd
                else protocol.old_switch_packet(True),
            )
        )
        product = product_from_id(self.product_id)
        packets.append(
            (
                "effect",
                protocol.spp_effect_packet(
                    effect_code,
                    maximum_effect_id=product.native_effect_count if product is not None else 4,
                )
                if spp
                else protocol.wifi_effect_packet(effect_code)
                if facebd
                else protocol.old_weather_effect_packet(effect_code),
            )
        )

        restore = None

        def take_mix() -> bool:
            # The light may report another mix until the packet leaves. Once an effect runs, decoding remembers the mix.
            nonlocal restore
            restore = None
            if not self.values.get("effect"):
                mix = self._channel_snapshot()
                if not any(mix.values()):
                    mix = self.effect_off_mix or mix
                restore = mix if any(mix.values()) else None
            return self.values.get("mode") == "manual"

        for kind, packet in packets:
            if kind == "power" and self.values.get("led_on_off"):
                continue
            revisions = self._mark_send()
            if not await self._async_send_packet(packet, still_valid=take_mix if kind == "effect" else None):
                self._keep_effect_mix(restore)
                return False
            # Each command commits independently; later failure cannot undo it.
            if kind == "mode":
                if classic and not self._fresh_manual_bank(revisions):
                    # The mode stays as it was, so another attempt reads again.
                    if not await self.async_refresh_state(manual=True):
                        # The light took the Manual packet; its schedule no longer runs.
                        if self._control_readback_revision["mode"] == revisions["mode"]:
                            self.values["mode"] = "manual"
                        self._set_diagnostic_error(
                            "manual_channels_unavailable", "Unable to read current Manual channels"
                        )
                        return False
                if self._control_readback_revision["mode"] == revisions["mode"]:
                    self.values["mode"] = "manual"
                elif self.values.get("mode") != "manual":
                    self._set_diagnostic_error(
                        "manual_mode_unconfirmed", "Fixture readback did not confirm Manual mode"
                    )
                    return False
            elif kind == "power":
                if self._control_readback_revision["led_on_off"] == revisions["led_on_off"]:
                    self.values["led_on_off"] = True
                elif not self.values.get("led_on_off"):
                    self._set_diagnostic_error("power_unconfirmed", "Fixture readback did not confirm power On")
                    return False

        unreported = self._effect_readback_revision == revisions["effect"]
        if unreported:
            self.values["effect"] = effect
        self._keep_effect_mix(restore)
        if not unreported and self.values.get("effect") != effect:
            self._set_diagnostic_error("effect_unconfirmed", "Fixture readback did not confirm the requested effect")
            return False
        self.clear_commanded_light()
        for handler in self.updates_component:
            handler()
        return True

    def _keep_effect_mix(self, mix: dict[str, int] | None) -> None:
        """Remember the user's mix while an effect runs over it."""
        if mix and self.values.get("effect"):
            self._effect_restore_channels = mix
            if self.supports_classic_effects():
                # Off clears a classic light's own bank, so this one outlives Off and a restart.
                self.effect_off_mix = mix

    @serialized_device_command
    async def async_stop_effect(self) -> bool:
        """Stop a native effect by returning to the last known static state."""
        if not self.values.get("effect"):
            return True
        return await self.async_set_channels(self._channels_after_effect(), force=True)

    @serialized_device_command
    async def async_set_master_brightness(
        self, level: int, *, default_channels: Callable[[], dict[str, int]] | None = None
    ) -> bool:
        """Scale all supported channels to level, preserving ratios."""
        level = min(100, max(0, round(level / 10) if level > 100 else int(level)))
        return await self._async_set_channels_now({}, brightness=level, default_channels=default_channels)

    def entity_name(self, attr: str) -> str:
        """Return a user-facing entity suffix for this device attribute."""
        labels = self._channel_labels()
        if attr in labels:
            return labels[attr]
        return attr.replace("_", " ").title()

    def selects(self) -> list[str]:
        """List of select boxes provided by the device."""
        return list(SELECTS)

    def sensors(self) -> list[str]:
        """List of diagnostics sensors provided by the device."""
        return list(SENSORS)

    def supports_facebd_dst_control(self) -> bool:
        """Return whether this fixture uses FluvalConnect's FACEBD DST setting."""
        return self._uses_wifi_protocol()

    def attribute(self, attr: str) -> Attribute:
        """Provide attributes to the entities like switches, numbers etc."""
        if attr == "connection":
            extra = dict(self.conn_info)
            extra["gatt_connected"] = self.connected
            return Attribute(is_on=self.is_reachable(), extra=extra)
        if attr.startswith("channel_"):
            return Attribute(min=0, max=100, step=1, value=self.values[attr])
        if attr == "mode":
            return Attribute(options=MODES, default=self.values[attr])
        if attr == "led_on_off":
            return Attribute(is_on=self.values[attr])
        if attr == "daylight_saving_time":
            value = self.values.get(attr)
            return Attribute(is_on=value) if isinstance(value, bool) else Attribute()
        if attr == "rssi":
            return Attribute(
                value=self.conn_info.get("rssi"),
                native_unit_of_measurement="dBm",
                extra={
                    "last_updated": self.conn_info.get("rssi_updated_at"),
                },
            )
        if attr == "active_connection_source":
            return Attribute(
                value=self.conn_info.get("active_connection_source") if self.connected else None,
                extra={
                    "source_type": self.conn_info.get("active_connection_source_type"),
                    "connected_at": self.conn_info.get("active_connection_connected_at"),
                    "gatt_connected": self.connected,
                },
            )
        if attr == "last_seen":
            key = "advertisement_updated_at" if self.hass is not None else "last_seen"
            return Attribute(value=self.conn_info.get(key))
        return Attribute()

    def register_update(self, attr: str, handler: Callable):
        """Register handlers for updates."""
        if attr in ("connection", "rssi", "last_seen", "active_connection_source"):
            self.updates_connect.append(handler)
        else:
            self.updates_component.append(handler)

    def deregister_update(self, attr: str, handler: Callable):
        """Remove a previously registered update handler."""
        target = (
            self.updates_connect
            if attr in ("connection", "rssi", "last_seen", "active_connection_source")
            else self.updates_component
        )
        with contextlib.suppress(ValueError):
            target.remove(handler)

    @serialized_device_command
    async def async_set_value(self, attr: str, value: int) -> bool:
        """Set values received by entities such as numbers and switches."""
        if attr.startswith("channel_"):
            return await self.async_set_channels(
                {attr: int(value)},
                restore_mode_on_zero=True,
            )

        _LOGGER.debug("Value %s changed to %s", attr, value)
        return False

    async def async_set_channels(
        self,
        values: dict[str, int],
        *,
        transition: int = 0,
        step_seconds: int = TRANSITION_STEP_SECONDS,
        force: bool = False,
        restore_mode_on_zero: bool = False,
    ) -> bool:
        """Keep background reads out of an entire ramp, including its sleeps."""
        task = asyncio.current_task()
        if transition > 0 and task is not None:
            self._transition_tasks.add(task)
        try:
            return await self._async_set_channels(
                values,
                transition=transition,
                step_seconds=step_seconds,
                force=force,
                restore_mode_on_zero=restore_mode_on_zero,
            )
        finally:
            if task is not None:
                self._transition_tasks.discard(task)

    async def _async_set_channels(
        self,
        values: dict[str, int],
        *,
        transition: int = 0,
        step_seconds: int = TRANSITION_STEP_SECONDS,
        force: bool = False,
        restore_mode_on_zero: bool = False,
    ) -> bool:
        """Set multiple channel values, optionally ramping over time."""
        if not self._valid_channel_request(values):
            return False
        if transition <= 0:
            async with self.command_transaction():
                return await self._async_set_channels_now(
                    values,
                    force=force,
                    restore_mode_on_zero=restore_mode_on_zero,
                )

        async with self.command_transaction():
            generation = self._command_generation
            # Connect first so a reconnect readback replaces any idle cache
            # before the ramp start is taken.
            if not await self._async_prepare_command():
                _LOGGER.warning("Cannot start Fluval channel transition before BLE device is available")
                return False
            if not self._valid_channel_request(values):
                return False
            # Ramp only the requested channels. Untouched channels are merged
            # from live state by each frame, never replayed from this snapshot.
            channels = [channel for channel in self.numbers() if channel in values]
            if not channels:
                return await self._async_set_channels_now(
                    values,
                    force=force,
                    restore_mode_on_zero=restore_mode_on_zero,
                )
            targets = {channel: max(0, min(100, int(values[channel]))) for channel in channels}
            start_values = {channel: int(self.values[channel]) for channel in channels}

        steps = max(1, -(-transition // max(1, step_seconds)))
        started = monotonic()
        for step in range(1, steps + 1):
            deadline = started + transition * step / steps
            await asyncio.sleep(max(0, deadline - monotonic()))
            async with self.command_transaction(supersede_transition=False):
                if generation != self._command_generation:
                    self.diagnostics["status"] = "transition_interrupted"
                    self._notify_diagnostics_throttled()
                    return True
                ratio = step / steps
                step_values = {
                    channel: round(start_values[channel] + ((targets[channel] - start_values[channel]) * ratio))
                    for channel in channels
                }
                if not await self._async_set_channels_now(
                    step_values,
                    force=force,
                    restore_mode_on_zero=restore_mode_on_zero,
                    remember_manual=step == steps,
                    allow_noop=step != steps,
                ):
                    return False
        return True

    async def _async_set_channels_now(
        self,
        values: dict[str, int],
        *,
        force: bool = False,
        restore_mode_on_zero: bool = False,
        remember_manual: bool = True,
        expected_manual_identity=None,
        require_manual_mode: bool = False,
        allow_noop: bool = True,
        brightness: int | None = None,
        default_channels: Callable[[], dict[str, int]] | None = None,
        confirm_manual: bool = False,
    ) -> bool:
        """Apply one channel frame inside an active command transaction; confirm_manual fails it without a matching readback."""
        if brightness is None and not self._valid_channel_request(values):
            return False
        self.cancel_channel_mode_restore(clear_saved_mode=not restore_mode_on_zero)
        readback_revisions = dict(self._control_readback_revision)
        ready = (
            await self._async_prepare_command(refresh_state=True)
            if brightness is not None
            else await self._async_prepare_command()
        )
        if not ready:
            _LOGGER.warning("Cannot set Fluval channels before BLE device is available")
            return False
        channels = self.numbers()
        if brightness is None and not self._valid_channel_request(values):
            return False
        # After a dropped report the cached levels may be behind the light: nothing is filled in or left out by them.
        stale = self._state_stale()
        if stale and (brightness is not None or set(values) != set(channels)):
            self._set_diagnostic_error("write_failed", LOST_TRACK)
            return False
        effect_active = bool(self.values.get("effect"))
        force = force or effect_active or stale
        targets = {channel: max(0, min(100, int(values.get(channel, self.values[channel])))) for channel in channels}
        if not targets:
            return False

        if (
            not force
            and allow_noop
            and brightness is None
            and self.values.get("mode") == "manual"
            and bool(any(targets.values())) == bool(self.values.get("led_on_off"))
            and all(int(self.values.get(channel, -1)) == value for channel, value in targets.items())
        ):
            _LOGGER.debug("Skipping Fluval channel write because targets are unchanged: %s", targets)
            if self.effect_off_mix:
                self.effect_off_mix = None  # an explicit all-zero request must not be undone by the next On
                for handler in self.updates_component:
                    handler()
            return True

        if expected_manual_identity is not None and self._manual_identity() != expected_manual_identity:
            self._set_diagnostic_error(
                "manual_settings_mismatch", "Saved Manual settings do not match this fixture profile"
            )
            return False
        # Reconnecting can refresh the mode, so re-check before any write.
        if require_manual_mode and not self._manual_mode_for_restore():
            return False

        old_values = dict(self.values)
        needs_manual_bank = brightness is not None

        if self.values.get("mode") != "manual":
            needs_manual_bank = needs_manual_bank or set(values) != set(self.numbers())
            previous_mode = cast(Any, self.values.get("mode"))
            if (
                restore_mode_on_zero
                and self._restore_previous_mode
                and isinstance(previous_mode, str)
                and previous_mode in {"automatic", "professional"}
            ):
                self._channel_restore_mode = previous_mode
            build_mode = (
                protocol.wifi_mode_packet
                if self._uses_wifi_protocol()
                else protocol.spp_mode_packet
                if self._uses_spp_protocol()
                else protocol.old_mode_packet
            )
            readback_revisions = self._mark_send()
            if not await self._async_send_packet(build_mode(MODE_TO_CODE["manual"])):
                return False
            if self._control_readback_revision["mode"] == readback_revisions["mode"]:
                self.values["mode"] = "manual"
            elif self.values.get("mode") != "manual":
                self._set_diagnostic_error("manual_mode_unconfirmed", "Fixture readback did not confirm Manual mode")
                return False

        old_values = dict(self.values)

        # Reconnection and mode writes can refresh untouched channels. Merge
        # the explicit request into that current state, never the idle cache.
        channels = self.numbers()
        if needs_manual_bank and not self._fresh_manual_bank(readback_revisions):
            if not await self.async_refresh_state(manual=True):
                self._set_diagnostic_error("manual_channels_unavailable", "Unable to read current Manual channels")
                return False
            channels = self.numbers()
        if brightness is None:
            if not self._valid_channel_request(values):
                return False
        else:
            channels = self.numbers()
            source = self.values
            if self.effect_off_mix and not any(self._channel_values()):
                source = self.effect_off_mix
            peak = max(int(source[channel]) for channel in channels)
            values = (
                {channel: min(100, max(0, round(int(source[channel]) * brightness / peak))) for channel in channels}
                if peak
                else default_channels()
                if default_channels is not None
                else dict.fromkeys(channels, brightness)
            )
            if not self._valid_channel_request(values):
                return False
        # A requested Manual read can refresh untouched emitters too. Failure
        # rollback must preserve that bank, not the pre-read scheduled cache.
        old_values = dict(self.values)
        targets = {channel: max(0, min(100, int(values.get(channel, self.values[channel])))) for channel in channels}
        changed_channels = [channel for channel, value in targets.items() if int(old_values.get(channel, -1)) != value]
        # Levels cached before a dropped report cannot say which channels differ.
        narrow = len(changed_channels) == 1 and not force and not self._state_stale()
        single_channel = changed_channels[0] if narrow else None
        for channel, value in targets.items():
            self.values[channel] = value
        ok = await self._async_send_channel_state(
            old_values,
            force_power=force,
            single_channel=single_channel,
            whole=set(values) == set(channels),
        )
        if ok:
            mark = self._level_mark
            if self._effect_reported_since(mark):
                # The same old answer can still name the effect these levels ended.
                with contextlib.suppress(TimeoutError, BleakError):
                    await self.async_refresh_state(manual=True, effect=True)
            confirmed = True
            if confirm_manual:
                try:
                    confirmed = await self._async_confirm_manual(targets, mark)
                except (TimeoutError, BleakError):
                    confirmed = False
            elif remember_manual and self._manual_settings_save is not None:
                await self._async_remember_manual(targets, mark)
            # Confirmation already owns recovery of a stale level report.
            # Do not spend another read timeout on the same command.
            if not (
                confirm_manual or (remember_manual and self._manual_settings_save is not None and any(targets.values()))
            ):
                await self._async_reread_levels(targets)
            # An effect the light reports after the levels left did not stop; its mix is still owed.
            ok = not self._effect_reported_since(mark)
            # Physical channel values are authoritative. Forget any cached RGB
            # request and refresh both exact sliders and the light's best-fit
            # display state without writing that approximation back.
            self.clear_commanded_light()
            if not ok:
                self._set_diagnostic_error("effect_still_active", "The light still reports an effect")
            elif effect_active:
                self._clear_effect_state()
            # The mix is owed until the light is lit with it; an explicit all-zero request must not be undone by the next On.
            if not any(targets.values()) or (
                ok and self._on_in_manual_without_effect() and any(self._channel_values())
            ):
                self.effect_off_mix = None
            if ok and not confirmed:
                self._set_diagnostic_error(
                    "manual_restore_unconfirmed", "Manual settings write was not confirmed by readback"
                )
                ok = False
            for handler in self.updates_component:
                handler()
            if ok and restore_mode_on_zero and not any(targets.values()):
                self._schedule_channel_mode_restore()
        return ok

    def _valid_channel_request(self, values: dict[str, int]) -> bool:
        if not values or set(values) - set(self.numbers()):
            self._set_diagnostic_error(
                "invalid_channels", "Requested channels do not match this fixture's physical layout"
            )
            return False
        return True

    def _fresh_manual_bank(self, revisions: dict[str, int]) -> bool:
        return self.values.get("mode") == "manual" and all(
            self._control_readback_revision[key] > revisions.get(key, 0) for key in ("mode", *self.numbers())
        )

    def _effect_reported_since(self, revisions: dict[str, int]) -> bool:
        return bool(self.values.get("effect")) and self._effect_readback_revision > revisions.get("effect", 0)

    def _manual_identity(self) -> tuple[Any, ...]:
        return (self.mac.upper(), self.product_id, self.spectrum_profile(), tuple(self.numbers()))

    def configure_manual_settings(self, saved, persist, persist_presets=None) -> None:
        """Attach HA storage without connecting, writing or changing current values."""
        self._manual_settings_save = persist
        self._manual_presets_save = persist_presets
        self._stored_manual_settings = saved
        presets = saved.get("presets") if isinstance(saved, dict) else None
        self._manual_presets = dict(presets) if isinstance(presets, dict) else {}
        if isinstance(saved, dict) and (mix := self._valid_bank(saved.get("effect_mix"))):
            self.effect_off_mix = mix

    def stored_bank(self, levels: dict[str, int]) -> dict[str, Any]:
        """Return levels in the form _valid_bank reads back."""
        return {
            "mac": self.mac.upper(),
            "product_id": self.product_id,
            "spectrum_profile": self.spectrum_profile(),
            "levels": [levels[channel] for channel in self.numbers()],
        }

    def _current_manual_bank(self) -> tuple[dict[str, int], tuple[Any, ...]] | None:
        """Return the saved bank and identity only if it fits the fixture as identified now."""
        identity = self._manual_identity()
        if self._session_manual_settings is not None:
            if self._session_manual_identity != identity:
                return None
            return dict(self._session_manual_settings), identity
        levels = self._valid_bank(self._stored_manual_settings)
        return None if levels is None else (levels, identity)

    def _valid_bank(self, saved: object) -> dict[str, int] | None:
        """Return one stored bank only if it fits the fixture as identified now."""
        if not isinstance(saved, dict) or saved.get("product_id") != self.product_id:
            return None
        if str(saved.get("mac")).upper() != self.mac.upper():  # Bluetooth adapters differ in letter case
            return None
        if saved.get("spectrum_profile") != self.spectrum_profile():
            return None
        channels = self.numbers()
        levels = saved.get("levels")
        if not isinstance(levels, list) or len(levels) != len(channels):
            return None
        if any(type(value) is not int or not 0 <= value <= 100 for value in levels):
            return None
        return dict(zip(channels, levels, strict=True))

    @property
    def _last_manual_settings(self) -> dict[str, int] | None:
        bank = self._current_manual_bank()
        return None if bank is None else bank[0]

    def _manual_mode_for_restore(self) -> bool:
        if self.values.get("mode") == "manual":
            return True
        self.restore_refusal_message = "Switch the fixture to Manual mode before restoring saved Manual settings"
        self._set_diagnostic_error("manual_restore_requires_manual_mode", self.restore_refusal_message)
        return False

    def has_last_manual_settings(self) -> bool:
        return self._current_manual_bank() is not None

    async def _async_confirm_manual(self, expected, revisions) -> bool:
        """Require one reply with Manual mode and every level, and no effect reported since the level packet left.

        Parts of several reports do not add up to one state. Without one whole report since the packet
        left, on the connection it left on, the light is read again.
        """
        if self._effect_reported_since(revisions):
            return False
        if (
            revisions.get("losses") != self.connection_losses
            or self._whole_manual_reports == revisions.get("whole")
            or self.values.get("mode") != "manual"
            # First-generation lights can answer a level packet with their state from before it.
            or any(self.values.get(channel) != value for channel, value in expected.items())
        ) and not await self.async_refresh_state(manual=True):
            return False
        return (
            self.values.get("mode") == "manual"
            and not self._effect_reported_since(revisions)
            and all(self.values.get(channel) == value for channel, value in expected.items())
        )

    async def _async_reread_levels(self, sent, always: bool = False) -> None:
        """Read again when the levels held are not the ones sent.

        First-generation lights can answer a level packet with their state from before it.
        """
        if always or any(self.values.get(channel) != value for channel, value in sent.items()):
            read = False
            with contextlib.suppress(TimeoutError, BleakError):
                read = await self.async_refresh_state(manual=True)
            if not read:
                # Unanswered: what was sent is the best that is known.
                self.values.update(sent)

    async def _async_remember_manual(self, expected, revisions) -> None:
        """Retain only a fully confirmed user-commanded bank."""
        persist = self._manual_settings_save
        if persist is None:
            return
        if not any(expected.values()):
            # All-off is not a useful bank to restore; keep the previous one.
            self.diagnostics["last_manual_settings_status"] = "skipped_all_off"
            return
        try:
            confirmed = await self._async_confirm_manual(expected, revisions)
        except (TimeoutError, BleakError):
            confirmed = False
        if not confirmed:
            self.diagnostics["last_manual_settings_status"] = "unconfirmed"
            return
        snapshot = dict(expected)
        self._session_manual_settings = snapshot
        self._session_manual_identity = self._manual_identity()
        # persist only schedules a debounced Store write, so disk errors are
        # logged by HA later and cannot fail this command.
        await persist(dict(snapshot))
        self.diagnostics["last_manual_settings_status"] = "saved"

    @serialized_device_command
    async def async_restore_last_manual_settings(self) -> bool:
        """Explicitly replay the saved full bank using existing native commands."""
        self.restore_refusal_message = None
        bank = self._current_manual_bank()
        if bank is None:
            self._set_diagnostic_error("manual_settings_unavailable", "No confirmed Manual settings have been saved")
            return False
        snapshot, identity = bank
        # Restore never changes mode: switching to Manual would stop the
        # fixture's schedule, so the user must choose Manual first.
        if not await self._async_prepare_command(refresh_state=True):
            return False
        if not self._manual_mode_for_restore():
            return False
        if not await self._async_set_channels_now(
            snapshot,
            force=True,
            remember_manual=False,
            expected_manual_identity=identity,
            require_manual_mode=True,
            confirm_manual=True,
        ):
            return False
        return True

    async def _async_send_channel_state(
        self,
        old_values: dict[str, Any],
        *,
        force_power: bool = False,
        single_channel: str | None = None,
        whole: bool = False,
    ) -> bool:
        """Send the current channel values to the controller."""
        channel_index = self.numbers().index(single_channel) if single_channel is not None else None
        # Build from a snapshot: power writes can deliver older channel state.
        channel_values = self._channel_values()
        revisions = dict(self._control_readback_revision)

        def restore_channels() -> None:
            for channel in self.numbers():
                if self._control_readback_revision[channel] == revisions[channel]:
                    self.values[channel] = old_values[channel]

        async def power(value: bool) -> bool:
            builder = (
                protocol.wifi_switch_packet
                if self._uses_wifi_protocol()
                else protocol.spp_switch_packet
                if self._uses_spp_protocol()
                else protocol.old_switch_packet
            )
            sent = self._mark_send()
            ok = await self._async_send_packet(builder(value))
            if ok and self._control_readback_revision["led_on_off"] == sent["led_on_off"]:
                self.values["led_on_off"] = value
            return ok

        any_channel_on = any(channel_values)
        if self._uses_wifi_protocol():
            if any_channel_on and (force_power or not self.values["led_on_off"]):
                if not await power(True):
                    restore_channels()
                    return False
                # The On packet can drop a report; a request for every channel is then sent whole.
                if whole and self._state_stale():
                    channel_index = None
            packet = (
                protocol.wifi_single_zone_packet(channel_index, channel_values[channel_index])
                if channel_index is not None and single_channel is not None
                else protocol.wifi_all_zone_packet(channel_values)
            )
            written = self._mark_send()
            ok = await self._async_send_packet(packet)
            channels_written = ok
            if ok and not any_channel_on and (force_power or self.values["led_on_off"]):
                ok = await power(False)
        elif self._uses_spp_protocol():
            if any_channel_on and (force_power or not self.values["led_on_off"]):
                if not await power(True):
                    restore_channels()
                    return False
                # The On packet can drop a report; a request for every channel is then sent whole.
                if whole and self._state_stale():
                    channel_index = None
            packet = (
                protocol.spp_single_zone_packet(channel_index, channel_values[channel_index])
                if channel_index is not None and single_channel is not None
                else protocol.spp_all_zone_packet(channel_values)
            )
            written = self._mark_send()
            ok = await self._async_send_packet(packet)
            channels_written = ok
            if ok and not any_channel_on and (force_power or self.values["led_on_off"]):
                ok = await power(False)
        else:
            # The classic hardware capture showed that staging channels while
            # off did not survive the next On. Establish power first.
            if any_channel_on and (force_power or not self.values["led_on_off"]):
                if not await power(True):
                    restore_channels()
                    return False
                # This packet carries every level; the On packet can drop a report, and the rest came from the cache.
                if not whole and self._state_stale():
                    restore_channels()
                    self._set_diagnostic_error("write_failed", LOST_TRACK)
                    return False
            written = self._mark_send()
            ok = await self._async_send_packet(protocol.old_all_zone_packet(channel_values))
            channels_written = ok
            if ok and not any_channel_on and self.values["led_on_off"]:
                ok = await power(False)

        if channels_written:
            # Only a report after the packet left confirms it.
            self._level_mark = written
            # A report from before the packet left put the levels from before it back in the cache.
            # Only current lights are sent one channel alone.
            one = channel_index if self._uses_wifi_protocol() or self._uses_spp_protocol() else None
            for index, channel in enumerate(self.numbers()):
                if one in (None, index) and self._control_readback_revision[channel] == written[channel]:
                    self.values[channel] = channel_values[index]
        if not ok:
            # A power/mode command may already have succeeded. Never roll
            # those fields back because a later channel write failed.
            if not channels_written:
                restore_channels()
            for handler in self.updates_component:
                handler()
        return ok

    def _classic_auto_schedule_points(self, schedule: object) -> list[dict[str, Any]]:
        """Expand classic Auto readback into the APK's daily channel points."""
        if not isinstance(schedule, dict):
            return []
        sunrise = self._native_schedule_minute(schedule.get("sunrise"))
        sunset = self._native_schedule_minute(schedule.get("sunset"))
        sleep = self._native_schedule_minute(schedule.get("sleep"))
        day_levels = schedule.get("day_levels")
        night_levels = schedule.get("night_levels")
        if sunrise is None or sunset is None or not isinstance(day_levels, list) or not isinstance(night_levels, list):
            return []

        channel_count = len(self.numbers())
        if len(day_levels) < channel_count or len(night_levels) < channel_count:
            return []
        day = [max(0, min(100, int(value))) for value in day_levels[:channel_count]]
        night = [max(0, min(100, int(value))) for value in night_levels[:channel_count]]
        off = [0] * channel_count
        sunrise_ramp = max(0, min(240, int(schedule["sunrise"].get("ramp", 0))))
        sunset_ramp = max(0, min(240, int(schedule["sunset"].get("ramp", 0))))

        def point(point_minute: int, levels: list[int]) -> dict[str, Any]:
            return {
                "minute": point_minute % DAY_MINUTES,
                **{channel: levels[index] if index < len(levels) else 0 for index, channel in enumerate(NUMBERS)},
            }

        points = [
            point(sunrise, off if sleep is not None else night),
            point(sunrise + sunrise_ramp, day),
            point(sunset - sunset_ramp, day),
            point(sunset, night),
        ]
        if sleep is not None:
            # FluvalConnect uses two points at the sleep minute: retain night
            # until that minute, then switch off for the overnight segment.
            points.extend((point(sleep, night), point(sleep, off)))
        return points

    @staticmethod
    def _native_schedule_minute(value: object) -> int | None:
        """Read one protocol-neutral fixture time object."""
        if not isinstance(value, dict):
            return None
        hour = value.get("hour")
        minute = value.get("minute")
        if not isinstance(hour, int) or not isinstance(minute, int) or not 0 <= hour <= 23 or not 0 <= minute <= 59:
            return None
        return hour * 60 + minute

    @serialized_device_command
    async def async_try_classic_power_on(self) -> bool | None:
        """Try state-independent power on a known classic fixture."""
        product = product_from_id(self.product_id)
        if product is None or not product.manual_preset_count or not isinstance(self.client, Client):
            return None
        if not self._classic_power_state_known():
            return None
        if not await self._async_prepare_command(classic_power_only=True):
            return False
        if self._uses_wifi_protocol() or self._uses_spp_protocol():
            return None
        # A notification during connection setup may have changed the bank.
        if not self._classic_power_state_known():
            return None
        self.cancel_channel_mode_restore()
        return await self._async_set_switch_prepared("led_on_off", True)

    def _classic_power_state_known(self) -> bool:
        """Only bypass readback when power alone can resume known output."""
        if not self._control_readback_revision["mode"]:
            return False
        mode = self.values.get("mode")
        if mode in ("automatic", "professional"):
            return True
        return (
            mode == "manual"
            and all(self._control_readback_revision[channel] for channel in self.numbers())
            and self.master_brightness() > 0
        )

    @serialized_device_command
    async def async_set_switch(self, attr: str, value: bool) -> bool:
        """Set switch values and send the updated state to the light."""
        self.cancel_channel_mode_restore()
        _LOGGER.debug("Switch %s changed to %s", attr, value)
        if not await self._async_prepare_command():
            _LOGGER.warning("Cannot set Fluval switch before BLE device is available")
            return False

        return await self._async_set_switch_prepared(attr, value)

    async def _async_set_switch_prepared(self, attr: str, value: bool) -> bool:
        effect_cleared = True
        zeroed = False
        if (
            attr == "led_on_off"
            and not value
            and self.values.get("led_on_off")
            and self.values.get("effect")
            and self.values.get("mode") == "manual"
            and self.supports_classic_effects()
        ):
            # The APK exits weather through manual channels. Hardware product
            # 328 confirmed zero-then-Off clears weather retained by bare Off.
            # Still attempt Off if the preceding channel write fails.
            revisions = self._mark_send()
            effect_cleared = await self._async_send_packet(protocol.old_all_zone_packet([0] * len(self.numbers())))
            zeroed = effect_cleared
            if effect_cleared:
                for channel in self.numbers():
                    if self._control_readback_revision[channel] == revisions[channel]:
                        self.values[channel] = 0
        # Only a report after the switch command says what it did.
        sent = self._mark_send()
        if self._uses_wifi_protocol():
            ok = await self._async_send_packet(protocol.wifi_switch_packet(value))
        elif self._uses_spp_protocol():
            ok = await self._async_send_packet(protocol.spp_switch_packet(value))
        else:
            ok = await self._async_send_packet(protocol.old_switch_packet(value))

        if not ok:
            # Reconnect/verification may have supplied newer fixture state.
            # No optimistic mutation was made, so there is nothing to undo.
            return False
        if self._control_readback_revision.get(attr, 0) == sent.get(attr, 0):
            self.values[attr] = value
        if zeroed:
            await self._async_reread_levels(dict.fromkeys(self.numbers(), 0))
        if attr == "led_on_off" and not self.values[attr] and self.values.get("effect"):
            self._clear_effect_state()
        if attr == "led_on_off" and self.uses_classic_scheduled_state():
            # Retain a successful explicit power command in presentation; a
            # timer must not undo the user's off indication with the curve.
            self._scheduled_power_off = not value
        # A nonzero bank means something else set the lamp since; that wins.
        if attr == "led_on_off" and value and self.effect_off_mix and self._awaits_effect_off_mix():
            ok = await self._async_restore_effect_off_mix()
        for handler in self.updates_component:
            handler()
        return ok and effect_cleared

    def _on_in_manual_without_effect(self) -> bool:
        return bool(
            self.values.get("led_on_off") and self.values.get("mode") == "manual" and not self.values.get("effect")
        )

    def _awaits_effect_off_mix(self) -> bool:
        """The light is on in Manual mode, dark, and runs no effect: the remembered mix can be written."""
        return self._on_in_manual_without_effect() and not any(self._channel_values())

    async def _async_restore_effect_off_mix(self) -> bool:
        """Write the pre-effect mix after power On; staging it while off does not survive."""
        mix = self.effect_off_mix or {}
        revisions = self._mark_send()
        if not await self._async_send_packet(
            protocol.old_all_zone_packet([mix[c] for c in self.numbers()]), still_valid=self._awaits_effect_off_mix
        ):
            # The light reported something else meanwhile; that wins, and the mix waits for the next On.
            return not self._awaits_effect_off_mix()
        for channel in self.numbers():
            if self._control_readback_revision[channel] == revisions[channel]:
                self.values[channel] = mix[channel]
        # Its answer to this packet can come late and be the dark state from before it.
        await self._async_reread_levels(mix, always=True)
        # A light that reports itself dark, off or running an effect gets the mix at the next On.
        if self._on_in_manual_without_effect() and any(self._channel_values()):
            self.effect_off_mix = None
        return True

    @serialized_device_command
    async def async_set_daylight_saving_time(self, enabled: bool) -> bool:
        """Set the fixture-owned FACEBD daylight-saving flag."""
        if not await self._async_prepare_command():
            _LOGGER.warning("Cannot set Fluval daylight-saving time before BLE is available")
            return False
        if not self._uses_wifi_protocol():
            self._set_diagnostic_error(
                "unsupported_daylight_saving_time",
                "Daylight-saving control is supported only by FACEBD fixtures",
            )
            return False

        sent = self._mark_send()
        if not await self._async_send_packet(protocol.wifi_dst_packet(enabled)):
            return False

        if self._control_readback_revision.get("daylight_saving_time", 0) == sent.get("daylight_saving_time", 0):
            self.values["daylight_saving_time"] = enabled
        self.diagnostics["daylight_saving_time"] = self.values.get("daylight_saving_time")
        for handler in self.updates_component:
            handler()
        return True

    def _manual_preset_values(self, slot: int) -> list[int] | None:
        """Return one complete preset: HA storage for current lights, else fixture readback."""
        if self.supports_stored_manual_presets():
            bank = self._valid_bank(self._manual_presets.get(str(slot)))
            return None if bank is None else list(bank.values())
        presets = self.values.get("native_manual_presets")
        channel_count = self._resolved_channel_count()
        if (
            not isinstance(presets, list)
            or len(presets) != 4
            or not isinstance(presets[slot - 1], list)
            or len(presets[slot - 1]) != channel_count
        ):
            return None
        return [int(value) for value in presets[slot - 1]]

    def supports_manual_presets(self) -> bool:
        """Return whether APK product and live transport evidence support lamp-resident P1-P4."""
        product = product_from_id(self.product_id)
        if product is not None and product.manual_preset_count != 4:
            return False
        command_uuid = getattr(self.client, "command_write_uuid", None)
        if isinstance(command_uuid, str):
            return command_uuid.lower().startswith("00001001")
        if product is not None:
            return product.manual_preset_count == 4

        service_uuids = [str(uuid).lower() for uuid in self.conn_info.get("service_uuids", [])]
        return any(uuid.startswith(("00001000", "00001002")) for uuid in service_uuids) and not any(
            uuid.startswith(("facebd", "0000fff0")) for uuid in service_uuids
        )

    def supports_stored_manual_presets(self) -> bool:
        """Current lights have no lamp-resident P1-P4; the APK keeps them on the phone."""
        if self.supports_manual_presets():
            return False
        product = product_from_id(self.product_id)
        return (
            (product is not None and product.manual_preset_count == 0)
            or self._uses_wifi_protocol()
            or self._uses_spp_protocol()
        )

    def manual_preset_available(self, slot: int) -> bool:
        """Return whether one preset is complete and usable."""
        return 1 <= slot <= 4 and self._manual_preset_values(slot) is not None

    @serialized_device_command
    async def async_recall_manual_preset(self, slot: int) -> bool:
        """Apply one P1-P4 preset as FluvalConnect does."""
        if isinstance(slot, bool) or not isinstance(slot, int) or not 1 <= slot <= 4:
            self._set_diagnostic_error("invalid_manual_preset", "Manual preset slot must be between 1 and 4")
            return False
        if not await self._async_prepare_command():
            return False
        stored = self.supports_stored_manual_presets()
        if not stored and not self.supports_manual_presets():
            self._set_diagnostic_error("unsupported_manual_preset", "This fixture does not support manual presets")
            return False

        preset = self._manual_preset_values(slot)
        if preset is None and stored:
            self._set_diagnostic_error(
                "manual_preset_unavailable",
                f"P{slot} has not been saved yet; set the channels in Manual mode and save it first",
            )
            return False
        if preset is None:
            await self.async_refresh_state()
            preset = self._manual_preset_values(slot)
        if preset is None:
            self._set_diagnostic_error(
                "manual_preset_unavailable",
                "Manual preset readback is unavailable; put the fixture in Manual mode and retry",
            )
            return False
        if not self.values.get("led_on_off"):
            self._set_diagnostic_error(
                "manual_preset_requires_light_on",
                "Turn on the fixture before recalling a manual preset",
            )
            return False

        targets = {channel: int(preset[index]) for index, channel in enumerate(self.numbers())}
        if not await self.async_set_channels(targets, force=True):
            return False
        self.diagnostics.update(
            {
                "status": "manual_preset_recalled",
                "manual_preset_slot": slot,
                "last_error": None,
            }
        )
        return True

    @serialized_device_command
    async def async_save_manual_preset(self, slot: int) -> bool:
        """Save the current channel state in slot P1-P4."""
        if isinstance(slot, bool) or not isinstance(slot, int) or not 1 <= slot <= 4:
            self._set_diagnostic_error("invalid_manual_preset", "Manual preset slot must be between 1 and 4")
            return False
        if not await self._async_prepare_command():
            return False
        stored = self.supports_stored_manual_presets()
        if not stored and not self.supports_manual_presets():
            self._set_diagnostic_error("unsupported_manual_preset", "This fixture does not support manual presets")
            return False
        if self._state_stale():
            self._set_diagnostic_error("write_failed", LOST_TRACK)
            return False
        if self.values.get("mode") != "manual":
            self._set_diagnostic_error(
                "manual_preset_requires_manual_mode",
                "Select Manual mode before saving a preset",
            )
            return False
        if stored:
            return await self._async_store_manual_preset(slot)
        if not await self._async_send_packet(protocol.old_save_manual_preset_packet(slot - 1)):
            return False

        presets = self.values.get("native_manual_presets")
        channel_count = self._resolved_channel_count()
        if (
            isinstance(presets, list)
            and len(presets) == 4
            and all(isinstance(preset, list) and len(preset) == channel_count for preset in presets)
        ):
            updated_presets = [list(preset) for preset in presets]
            updated_presets[slot - 1] = self._channel_values()
            self.values["native_manual_presets"] = updated_presets
            self.diagnostics["native_manual_presets"] = updated_presets
        self.diagnostics.update(
            {
                "status": "manual_preset_saved",
                "manual_preset_slot": slot,
                "last_error": None,
            }
        )
        return True

    async def _async_store_manual_preset(self, slot: int) -> bool:
        """Keep a current light's P1-P4 bank in HA storage, from a fresh Manual report."""
        if self._manual_presets_save is None:
            self._set_diagnostic_error(
                "manual_presets_unreadable", "The saved presets could not be read. Restart Home Assistant and try again"
            )
            return False
        fresh = await self.async_refresh_state(manual=True, effect=bool(self.effect_list()))
        # During an effect the channel values are not the user's mix, and the
        # pre-effect mix is unknown after a restart, so refuse rather than guess.
        if self.values.get("effect"):
            self._set_diagnostic_error(
                "manual_preset_effect_running", "Stop the running effect before saving a manual preset"
            )
            return False
        if not fresh:
            self._set_diagnostic_error("manual_channels_unavailable", "Unable to read current Manual channels")
            return False
        self._manual_presets[str(slot)] = self.stored_bank(self._channel_snapshot())
        await self._manual_presets_save(dict(self._manual_presets))
        self.diagnostics.update({"status": "manual_preset_saved", "manual_preset_slot": slot, "last_error": None})
        for handler in self.updates_component:
            handler()
        return True

    @serialized_device_command
    async def async_identify(self) -> bool:
        """Ask the fixture to identify itself using FluvalConnect's Find command."""
        if not await self._async_prepare_command():
            _LOGGER.warning("Cannot identify Fluval light before BLE device is available")
            return False

        if self._uses_wifi_protocol():
            packet = protocol.wifi_find_packet()
        elif self._uses_spp_protocol():
            packet = protocol.spp_find_packet()
        else:
            packet = protocol.old_find_packet()
        return await self._async_send_packet(packet)

    @serialized_device_command
    async def async_select_option(self, attr: str, option: str) -> bool:
        """Set select values and send the updated state to the light."""
        if attr != "mode" or option not in MODES:
            return False

        self.cancel_channel_mode_restore()
        _LOGGER.debug("Mode changed to %s", option)
        if not await self._async_prepare_command():
            _LOGGER.warning("Cannot set Fluval mode before BLE device is available")
            return False

        previous_mode = self.values.get(attr)
        sent = self._mark_send()
        if self._uses_wifi_protocol():
            ok = await self._async_send_packet(protocol.wifi_mode_packet(MODE_TO_CODE[option]))
        elif self._uses_spp_protocol():
            ok = await self._async_send_packet(protocol.spp_mode_packet(MODE_TO_CODE[option]))
        else:
            ok = await self._async_send_packet(protocol.old_mode_packet(MODE_TO_CODE[option]))

        if ok:
            # Preserve readback received during reconnect or verification;
            # only commit our requested mode once the write succeeds.
            if self._control_readback_revision[attr] == sent[attr]:
                self.values[attr] = option
            self._scheduled_power_off = False
            if not self._uses_wifi_protocol() and not self._uses_spp_protocol():
                # Read the selected mode's complete packet, including weather
                # windows. Never reuse an inactive mode's older forecast.
                self._reported_schedule_points.clear()
                self.values["native_effect_schedule"] = None
                self.diagnostics["native_schedule_protocol"] = "classic"
                await self._async_read_schedule_projection("classic")
                if (
                    previous_mode != option
                    and self.values.get(attr) == previous_mode
                    and self._control_readback_revision[attr] > sent[attr]
                ):
                    # A real first-generation light (307) took no notice of about one packet in
                    # eight and reported its old mode: send the packet once more.
                    sent = self._mark_send()
                    ok = await self._async_send_packet(protocol.old_mode_packet(MODE_TO_CODE[option]))
                    if ok:
                        if self._control_readback_revision[attr] == sent[attr]:
                            self.values[attr] = option
                        self._reported_schedule_points.clear()
                        self.values["native_effect_schedule"] = None
                        await self._async_read_schedule_projection("classic")
                if self.values.get(attr) != option:
                    ok = False
                if not ok:
                    self._set_diagnostic_error("mode_unconfirmed", "The fixture did not confirm the selected mode")
            else:
                for handler in self.updates_component:
                    handler()
        if not ok:
            for handler in self.updates_component:
                handler()
        return ok

    async def _async_on_client_ready(self) -> None:
        """Send the APK's clock command before the initial parameter read."""
        async with self._clock_sync_lock:
            if self._clock_synced or self._clock_sync_started:
                return
            self._clock_sync_started = await self._async_send_clock_command()
            if not self._clock_sync_started:
                _LOGGER.warning("Fluval clock sync failed after connect for %s", self.address)

    async def _async_on_client_state_ready(self, state: dict[int, object]) -> None:
        """Finish APK initialization after the initial parameter read."""
        async with self._clock_sync_lock:
            if self._clock_synced or not self._clock_sync_started:
                return
            if not await self._async_finish_clock_sync(state):
                _LOGGER.warning("Fluval timezone sync failed after connect for %s", self.address)

    @serialized_device_command
    async def async_sync_clock(self, *, force: bool = False) -> bool:
        """Run the APK's clock, state-read, and timezone initialization sequence."""
        if self._clock_synced and not force:
            return True
        return await self._async_sync_clock_now(force=force)

    def _clock_resync_due(self) -> bool:
        """The lamp keeps local time, so a summer/winter change makes it wrong."""
        return self._clock_synced and self._clock_sync_offset not in (None, self._local_now().utcoffset())

    def _schedule_clock_resync(self, *, offset_reported: bool = False) -> None:
        """Called from periodic paths of a live link; never opens a connection."""
        task = self._clock_resync_task
        if self.connected and (offset_reported or self._clock_resync_due()) and (task is None or task.done()):
            self._clock_resync_task = asyncio.create_task(self._async_resync_clock())

    async def _async_resync_clock(self) -> None:
        # A background sync must not interrupt a running channel transition.
        async with self.command_transaction(supersede_transition=False):
            if self.connected and self._clock_resync_due():
                await self._async_sync_clock_now(force=True)
            elif self.connected and self._offset_awaited:
                await self._async_send_offset()

    async def _async_sync_clock_now(self, *, force: bool) -> bool:
        """Sync inside an active command transaction."""
        # Session initialization invokes the clock callbacks, which acquire
        # _clock_sync_lock themselves. Never await it while holding that lock.
        if self.client is None and not await self._async_ensure_client():
            return False
        if self.client is None or not await self.client.ensure_connected():
            self._set_diagnostic_error(
                "clock_sync_failed",
                (self.client.last_error if self.client else None) or "Unable to connect for clock sync",
            )
            return False

        async with self._clock_sync_lock:
            if self._clock_synced and not force:
                return True

            self._clock_sync_started = await self._async_send_clock_command()
            if not self._clock_sync_started:
                self._set_diagnostic_error("clock_sync_failed", "Unable to sync lamp clock")
                return False

            try:
                # A failed MQTT read ends that connection; the next one syncs again.
                if self.conn_info.get("transport") == "local_mqtt":
                    if not await self.client.request_state():
                        return False
                else:
                    await self.client.request_state()
            except (TimeoutError, BleakError) as err:
                _LOGGER.debug("Unable to read Fluval state during clock sync", exc_info=err)

            # A lost connection clears the mark: the time went to a connection that is gone.
            return self._clock_sync_started and await self._async_finish_clock_sync(self.client.observed_state)

    async def _async_send_clock_command(self) -> bool:
        """Send only the fixture clock command used before the APK state read."""
        now = self._local_now()
        self._clock_sent_offset = now.utcoffset()
        if self._uses_wifi_protocol():
            packet = protocol.wifi_clock_packet(now)
        elif self._uses_spp_protocol():
            # FluvalConnect treats current Plant and Reef fixtures as mesh
            # lights and writes the raw clock frame to their FFF2 endpoint.
            packet = protocol.mesh_clock_packet(now)
        else:
            packet = protocol.old_clock_packet(now)
        return await self._async_send_packet(packet, verify=False)

    async def _async_send_offset(self) -> bool:
        self._offset_awaited = not await self._async_send_packet(
            protocol.wifi_timezone_packet(self._local_now()), verify=False
        )
        if self._offset_awaited:
            self._set_diagnostic_error("clock_sync_failed", "Unable to sync lamp timezone")
        return not self._offset_awaited

    async def _async_finish_clock_sync(self, state: dict[int, object]) -> bool:
        """Apply the APK's FACEBD timezone follow-up and record completion."""
        losses = self.connection_losses
        if self._uses_wifi_protocol():
            # A split reply can bring the offset key later; _decode_wifi_update then sends the timezone.
            self._offset_awaited = not self._offset_reported and protocol.WIFI_TZ_OFFSET_KEY not in state
            if not self._offset_awaited and not await self._async_send_offset():
                return False

        if losses != self.connection_losses:
            # The connection the time went to was lost meanwhile; the next one gets the clock again.
            return False
        self._clock_synced = True
        self._clock_sync_started = False
        # Retain the offset actually sent. The local offset can change while
        # the BLE operation awaits completion at a daylight-saving boundary.
        self._clock_sync_offset = self._clock_sent_offset
        self.diagnostics.update(
            {
                "status": "clock_synced",
                "clock_synced_at": datetime.now(UTC).isoformat(),
                "last_error": None,
            }
        )
        for handler in self.updates_connect:
            handler()
        return True

    def _uses_spp_protocol(self) -> bool:
        """Return true for the live current-generation FFF0/SPP profile."""
        if self.client is None:
            return False
        if getattr(self.client, "spp_transport", None) is True:
            return True
        return getattr(self.client, "plant_pro_spp", False) is True

    def _uses_wifi_protocol(self) -> bool:
        """Prefer the live GATT profile over advertisement heuristics."""
        if self.client is not None and getattr(self.client, "command_write_uuid", None):
            if self._uses_spp_protocol():
                self.facebd = False
                return False
            if getattr(self.client, "wifi_facebd", False):
                self.facebd = True
                return True
            write_uuid = str(self.client.command_write_uuid).lower()
            if write_uuid.startswith("facebd"):
                self.facebd = True
                return True
            if write_uuid.startswith(("00001001", "0000fff2")):
                self.facebd = False
                return False

        return self.facebd

    async def _async_prepare_command(self, *, refresh_state: bool = False, classic_power_only: bool = False) -> bool:
        """Resolve the BLE device and connect far enough to know the protocol."""
        if not await self._async_ensure_client() or self.client is None:
            self._set_diagnostic_error("device_not_found", "BLE device is not available")
            return False
        client = self.client
        mode_revision = self._control_readback_revision["mode"]

        def mark() -> None:
            nonlocal mode_revision
            mode_revision = self._control_readback_revision["mode"]

        ok = (
            await client.ensure_connected(classic_power_only=True)
            if classic_power_only and self._active_time >= 0 and isinstance(client, Client)
            else await client.ensure_connected()
        )
        if not ok:
            self._set_diagnostic_error(
                "connect_failed",
                client.last_error or "Unable to connect to BLE device",
            )
        if ok and refresh_state and self._control_readback_revision["mode"] == mode_revision:
            try:
                ok = bool(
                    await client.request_state(
                        state_validator=lambda _state: self._control_readback_revision["mode"] > mode_revision,
                        before_read=mark,
                    )
                )
            except (TimeoutError, BleakError):
                ok = False
            if not ok:
                self._set_diagnostic_error("state_read_failed", "Unable to read current fixture mode")
        if ok and self._preview_stop_owed and not await self._async_send_preview_stop(DAY_MINUTES - 1):
            _LOGGER.warning("%s did not take the preview stop; the next command sends it again", self.name)
        return ok

    def _state_current(self) -> bool:
        """False when a check of what the light reported does not hold: not read on this connection, or a report dropped."""
        return bool(getattr(self.client, "state_current", True))

    def _state_stale(self) -> bool:
        """A report was dropped and no read brought the whole state since: the cache may be behind the light."""
        return getattr(self.client, "state_stale", False) is True

    def _report_counts(self) -> dict[str, int]:
        return {
            **self._control_readback_revision,
            "effect": self._effect_readback_revision,
            "losses": self.connection_losses,
            "whole": self._whole_manual_reports,
        }

    def _mark_send(self) -> dict[str, int]:
        """Count the light's reports so far, for the packet sent next.

        The counts are brought up to date when that packet leaves: a report that came while it
        waited for its turn does not say what the packet did.
        """
        self._send_mark = self._report_counts()
        return self._send_mark

    async def _async_send_packet(
        self, packet: bytes, *, verify: bool = True, still_valid: Callable[[], bool] | None = None
    ) -> bool:
        """Send one already-built command packet, unless still_valid says no right before it leaves."""
        mark, self._send_mark = self._send_mark, None
        if not await self._async_ensure_client() or self.client is None:
            _LOGGER.warning("Cannot send Fluval state before BLE device is available")
            return False
        client = self.client
        lost = False

        def leaving() -> bool:
            nonlocal lost
            if mark is not None:
                mark.update(self._report_counts())
            if still_valid is None:
                return True
            lost = not self._state_current()
            return not lost and still_valid()

        _LOGGER.debug(
            "Sending Fluval packet via %s (facebd=%s raw=%s): %s",
            client.command_write_uuid,
            self.facebd,
            client.raw_facebd,
            packet.hex(),
        )
        expected_state = self._expected_state_for_packet(packet)
        if not await client.send_now(packet, expected_state=expected_state, verify=verify, still_valid=leaving):
            if lost:
                client.last_error = LOST_TRACK
            self._set_diagnostic_error(
                "write_failed",
                client.last_error or "BLE write failed",
            )
            return False

        self.diagnostics.update(
            {
                "status": ("last_write_verified" if client.last_write_verified else "last_write_unverified"),
                "last_write_at": datetime.now(UTC).isoformat(),
                "last_write_packet": packet.hex(),
                "last_write_targets": list(client.last_write_targets),
                "last_write_verified": client.last_write_verified,
                "connection_profile": client.profile,
                "command_write_uuid": client.command_write_uuid,
                "last_expected_state": dict(client.last_expected_state),
                "last_confirmed_state": dict(client.last_confirmed_state),
                "last_verification_mismatches": dict(client.last_verification_mismatches),
                "last_error": None,
            }
        )

        self.touch_seen(notify=False)
        for handler in self.updates_component:
            handler()
        for handler in self.updates_connect:
            handler()
        return True

    def _expected_state_for_packet(self, packet: bytes) -> dict[int, Any] | None:
        """Return exact supported FACEBD values expected after a command."""
        if self.client is None or not self.client.raw_facebd:
            return None
        try:
            decoded = protocol.decode_cbor_update(packet)
        except ValueError:
            return None
        if not decoded:
            return None
        if self._uses_spp_protocol():
            supported_keys = {
                protocol.SPP_MODE_KEY,
                protocol.SPP_SWITCH_KEY,
                *(protocol.SPP_CHANNEL_KEYS[index] for index, _channel in enumerate(self.numbers())),
                protocol.SPP_AUTO_SUNRISE_KEY,
                protocol.SPP_AUTO_SUNSET_KEY,
                protocol.SPP_AUTO_SLEEP_KEY,
                protocol.SPP_AUTO_DAY_LEVELS_KEY,
                protocol.SPP_AUTO_NIGHT_LEVELS_KEY,
                protocol.SPP_PRO_SCHEDULE_KEY,
                protocol.SPP_EFFECT_KEY,
                protocol.SPP_EFFECT_SCHEDULE_KEY,
            }
        else:
            supported_keys = {
                protocol.WIFI_MODE_KEY,
                protocol.WIFI_SWITCH_KEY,
                protocol.WIFI_DST_KEY,
                *(protocol.WIFI_CHANNEL_KEYS[index] for index, _channel in enumerate(self.numbers())),
                protocol.WIFI_MANUAL_KEY,
                protocol.WIFI_AUTO_SUNRISE_KEY,
                protocol.WIFI_AUTO_SUNSET_KEY,
                protocol.WIFI_AUTO_SLEEP_KEY,
                protocol.WIFI_AUTO_DAY_LEVELS_KEY,
                protocol.WIFI_AUTO_NIGHT_LEVELS_KEY,
                protocol.WIFI_PRO_COUNT_KEY,
                protocol.WIFI_PRO_TIMES_KEY,
                protocol.WIFI_PRO_LEVELS_KEY,
                protocol.WIFI_SCHEDULED_EFFECT_KEY,
            }
        expected = {key: value for key, value in decoded.items() if key in supported_keys}
        return expected or None

    async def async_refresh_state(
        self,
        *,
        schedule: str | None = None,
        modes: tuple[str, ...] = (),
        manual: bool = False,
        effect: bool = False,
    ) -> bool:
        """Resolve the controller and request its current state.

        With modes, a light in any other mode answers without its schedule. manual waits for
        the mode and every channel, effect also for the effect status.
        """
        # Reading must not stop a preview.
        async with self.command_transaction(supersede_transition=False, stop_preview=False):
            return await self._async_refresh_state(schedule, modes, manual, effect)

    async def async_background_refresh_loop(self, interval: int) -> None:
        """Poll independently of keep-alive, with jitter and failure backoff."""
        delay = interval + sum(map(ord, self.address)) % 10
        while True:
            await asyncio.sleep(delay)
            result = await self.async_background_refresh(max_age=interval)
            delay = min(max(interval, delay * 2), max(interval, 900)) if result is False else interval

    async def async_background_refresh(self, *, max_age: float = 60) -> bool | None:
        """Try one low-priority read; None means no radio work was attempted."""
        if (
            self.conn_info.get("transport") == "local_mqtt"
            or self.client is None
            or self._command_transaction_lock.locked()
            or self._queued_transactions
            or self._transition_tasks
            or self.preview_running
            or self._preview_stop_owed
            or self._background_refresh_task is not None
            or (not self.connected and self._bluetooth_presence() is False)
            or (self._last_mode_report is not None and monotonic() - self._last_mode_report < max_age)
        ):
            return None
        # Do not compete with startup or an existing reconnect attempt.
        startup = getattr(self.client, "connect_task", None)
        if startup is not None and not startup.done():
            return None
        for name in ("_command_lock", "_initialization_lock", "_connection_lock"):
            lock = getattr(self.client, name, None)
            if lock is not None and lock.locked():
                return None
        self._background_refresh_warm = self.connected
        task = asyncio.create_task(self._async_background_refresh())
        self._background_refresh_task = task
        try:
            return await task
        except asyncio.CancelledError:
            caller = asyncio.current_task()
            if caller is not None and caller.cancelling():
                raise
            return None  # A foreground command preempted this read.
        except Exception as err:
            _LOGGER.debug("Background Fluval refresh cleanup failed: %s", type(err).__name__)
            return False
        finally:
            if self._background_refresh_task is task:
                self._background_refresh_task = None
                self._background_refresh_warm = False

    async def _async_background_refresh(self) -> bool | None:
        """Use existing native reads without changing mode, power or channels."""
        # Foreground work can arrive after the poll task is created but before
        # it runs. Yield without making it wait for a read that hasn't started.
        if (
            self._queued_transactions
            or self._command_transaction_lock.locked()
            or self._transition_tasks
            or self.preview_running
            or self._preview_stop_owed
        ):
            return None
        async with self.command_transaction(supersede_transition=False, stop_preview=False):
            client = self.client
            if client is None:
                return False
            was_connected = self.connected
            self._background_refresh_warm = was_connected
            complete = False
            try:
                self.diagnostics["mode_refresh_attempted_at"] = datetime.now(UTC).isoformat()
                revision = self._control_readback_revision["mode"]
                async with asyncio.timeout(BACKGROUND_REFRESH_TIMEOUT):
                    if not await client.ensure_connected():
                        return False
                    # Reconnection already reads state. Do not immediately
                    # repeat that read or add work to the foreground path.
                    if self._control_readback_revision["mode"] == revision:

                        def mark() -> None:
                            nonlocal revision
                            revision = self._control_readback_revision["mode"]

                        await client.request_state(
                            state_validator=lambda _state: self._control_readback_revision["mode"] > revision,
                            before_read=mark,
                        )
                    complete = self._control_readback_revision["mode"] > revision
                return complete
            except asyncio.CancelledError:
                raise
            except Exception as err:
                _LOGGER.debug("Background Fluval refresh failed: %s", type(err).__name__)
                return False
            finally:
                self.diagnostics["mode_refresh_status"] = "updated" if complete else "not_updated"
                # A successful read may hand the link directly to queued work.
                # Persistent policy also retains newly established sessions;
                # idle policy retains only a previously warm session. After-use
                # and polling-only idle sessions are otherwise released.
                keep_link = complete and (
                    self._queued_transactions > 0 or self._active_time == 0 or (was_connected and self._active_time > 0)
                )
                if not keep_link:
                    cleanup = asyncio.create_task(client.disconnect())
                    cancelled = False
                    while not cleanup.done():
                        try:
                            await asyncio.shield(cleanup)
                        except asyncio.CancelledError:
                            # More than one caller can cancel during unload or
                            # command handoff. Never release the transaction
                            # while the protected disconnect is still running.
                            cancelled = True
                    cleanup.result()
                    if cancelled:
                        raise asyncio.CancelledError

    def _record_mode_report(self) -> None:
        """Timestamp an actual mode report, never a command or advertisement."""
        self._last_mode_report = monotonic()
        self.diagnostics["mode_reported_at"] = datetime.now(UTC).isoformat()

    async def _async_refresh_state(
        self, schedule: str | None, modes: tuple[str, ...], manual: bool, effect: bool
    ) -> bool:
        if not await self._async_ensure_client() or self.client is None:
            return False
        client = self.client

        if not await client.ensure_connected():
            return False

        schedule_revisions, revisions, effect_revision = {}, {}, 0

        def mark() -> None:
            nonlocal schedule_revisions, revisions, effect_revision
            schedule_revisions = dict(self._schedule_revisions)
            revisions = dict(self._control_readback_revision)
            effect_revision = self._effect_readback_revision

        mark()
        try:
            if manual:

                def manual_read(_state: dict[int, object]) -> bool:
                    return self._fresh_manual_bank(revisions) and (
                        not effect or self._effect_readback_revision > effect_revision
                    )

                return bool(await client.request_state(state_validator=manual_read, before_read=mark))
            if schedule:

                def schedule_read(state: dict[int, object]) -> bool:
                    # Callers decide on the mode, so it must be as fresh as the schedule.
                    if self._control_readback_revision["mode"] <= revisions["mode"]:
                        return False
                    if modes and self.values.get("mode") not in modes:
                        return True
                    target: str | None = schedule
                    if schedule == "active":
                        target = {
                            "automatic": "native_auto_schedule",
                            "professional": "native_pro_schedule",
                        }.get(str(self.values.get("mode")))
                    if target is None:
                        return self.values.get("mode") == "manual"
                    if self._schedule_revisions.get(target, 0) > schedule_revisions.get(target, 0):
                        return True
                    if not client.raw_facebd:
                        return False
                    spp = client.spp_transport
                    count = self._resolved_channel_count()
                    if target == "native_auto_schedule":
                        decode = protocol.decode_spp_auto_schedule if spp else protocol.decode_wifi_auto_schedule
                        auto, professional = decode(state, channel_count=count), None
                    elif target == "native_pro_schedule":
                        decode_pro = protocol.decode_spp_pro_schedule if spp else protocol.decode_wifi_pro_schedule
                        auto, professional = None, decode_pro(state, channel_count=count)
                    else:
                        return False
                    if not self._record_native_schedule_readback(
                        protocol_name="spp" if spp else "facebd", auto=auto, professional=professional
                    ):
                        return False
                    for handler in self.updates_component:
                        handler()
                    return True

                return bool(await client.request_state(state_validator=schedule_read, before_read=mark))
            return bool(await client.request_state())
        except (TimeoutError, BleakError) as err:
            _LOGGER.debug("Unable to refresh Fluval state", exc_info=err)
            return False

    async def async_collect_diagnostics(self) -> dict[str, Any]:
        """Collect a practical snapshot without changing the BLE session."""
        now = datetime.now(UTC)
        report: dict[str, Any] = {
            "status": "ok",
            "checked_at": now.isoformat(),
            "configured_mac": self.address,
            "name": self.name,
            "model": self.model_name,
            "product_id": self.product_id,
            "lamp_profile": self.lamp_profile,
            "spectrum_profile": self.spectrum_profile(),
            "channel_count": self._resolved_channel_count(),
            "facebd": self.facebd,
            "connected": self.connected,
            "controls_available": self.controls_available,
            "connection_options": {
                "ping_interval": self._ping_interval,
                "active_time": self._active_time,
            },
            "values": dict(self.values),
            "connection_info": dict(self.conn_info),
            "last_diagnostics": dict(self.diagnostics),
            "active_connection": {
                "source": self.conn_info.get("active_connection_source_address"),
                "source_name": self.conn_info.get("active_connection_source"),
                "source_type": self.conn_info.get("active_connection_source_type"),
                "connected_at": self.conn_info.get("active_connection_connected_at"),
                "gatt_connected": self.connected,
                "rssi": self.conn_info.get("rssi"),
                "rssi_updated_at": self.conn_info.get("rssi_updated_at"),
            },
            "latest_advertisement": {
                "source": self.conn_info.get("advertisement_source_address"),
                "source_name": self.conn_info.get("advertisement_source"),
                "source_type": self.conn_info.get("advertisement_source_type"),
                "rssi": self.conn_info.get("advertisement_rssi"),
                "received_at": self.conn_info.get("advertisement_updated_at"),
            },
        }
        if (product := product_from_id(self.product_id)) is not None:
            report["product_capabilities"] = {
                "channel_family": product.spectrum,
                "neutral_channel": product.neutral_channel,
                "native_effect_count": product.native_effect_count,
                "manual_preset_count": product.manual_preset_count,
            }

        if self.client is not None:
            report["gatt"] = {
                "profile": self.client.profile,
                "wifi_facebd": self.client.wifi_facebd,
                "spp_transport": getattr(
                    self.client,
                    "spp_transport",
                    getattr(self.client, "plant_pro_spp", False),
                ),
                "plant_pro_spp": getattr(self.client, "plant_pro_spp", False),
                "raw_facebd": self.client.raw_facebd,
                "command_write_uuid": self.client.command_write_uuid,
                "notify_uuids": list(self.client.notify_uuids),
                "last_error": self.client.last_error,
                "last_write_targets": list(self.client.last_write_targets),
                "last_write_verified": self.client.last_write_verified,
            }

        if self.hass is not None:
            service_info = bluetooth.async_last_service_info(self.hass, self.address, connectable=True)
            if service_info is None:
                service_info = bluetooth.async_last_service_info(self.hass, self.address)
            report["ha_ble_cache"] = service_info is not None
            if service_info is not None:
                report["advertisement_name"] = service_info.device.name
                report["advertisement_rssi"] = service_info.advertisement.rssi
                report["advertisement_service_uuids"] = list(service_info.advertisement.service_uuids)
                report["service_data"] = dict(service_info.advertisement.service_data)
                report["manufacturer_data"] = dict(service_info.advertisement.manufacturer_data)

        return report

    def _channel_values(self) -> list[int]:
        """Return supported channel values in Fluval app order."""
        return [self.values[channel] for channel in self.numbers()]

    def _new_client(self, device: BLEDevice) -> Client:
        """Create a client that refreshes HA's preferred BLE route on reconnect."""
        return Client(
            device,
            self.set_connected,
            self.decode_update_packet,
            ping_interval=self._ping_interval,
            active_time=self._active_time,
            device_provider=self._connectable_ble_device,
            connection_ready_callback=self._record_active_connection_source,
            ready_callback=self._async_on_client_ready,
            state_ready_callback=self._async_on_client_state_ready,
            state_validator=self._initial_state_complete,
            heartbeat_callback=self._schedule_clock_resync,
        )

    def _local_now(self) -> datetime:
        """HA configuration owns the fixture clock, not the container timezone."""
        return dt_util.now() if self.hass is not None else datetime.now().astimezone()

    def _initial_state_complete(self, state: dict[int, object]) -> bool:
        """Require fresh mode and, in Manual, the complete physical bank."""
        spp = self._uses_spp_protocol()
        mode = state.get(protocol.SPP_MODE_KEY if spp else protocol.WIFI_MODE_KEY)
        if type(mode) is not int or mode not in (0, 1, 2):
            return False
        if mode != 0:
            return True
        power = state.get(protocol.SPP_SWITCH_KEY if spp else protocol.WIFI_SWITCH_KEY)
        keys = protocol.SPP_CHANNEL_KEYS if spp else protocol.WIFI_CHANNEL_KEYS
        return isinstance(power, bool) and all(
            type(value := state.get(key)) is int and isinstance(value, int) and 0 <= value <= 100
            for key in keys[: len(self.numbers())]
        )

    async def _async_ensure_client(self) -> bool:
        """Create or refresh a client using HA's best connectable BLE route."""
        if not self.address:
            return False

        device = await self._async_find_device()

        if device is None:
            return self.client is not None

        self._update_from_ble_device(device)
        if self.client is None:
            self.client = self._new_client(device)
        else:
            if self.conn_info.get("transport") != "local_mqtt":
                cast(Client, self.client).device = device
        return True

    async def _async_find_device(self) -> BLEDevice | None:
        """Find the configured device through HA, including ESPHome proxies."""
        if self.hass is not None:
            return self._connectable_ble_device()

        for attempt in range(1, BLE_LOOKUP_RETRIES + 1):
            try:
                device = await BleakScanner.find_device_by_address(self.address, timeout=BLE_LOOKUP_TIMEOUT)
            except (TimeoutError, BleakError) as err:
                _LOGGER.debug(
                    "Unable to resolve Fluval device by address, attempt %s",
                    attempt,
                    exc_info=err,
                )
                await asyncio.sleep(attempt)
                continue
            if device is not None:
                return device

        return None

    def _connectable_ble_device(self) -> BLEDevice | None:
        """Ask HA for the best local adapter or ESPHome proxy route."""
        if self.hass is not None:
            device = bluetooth.async_ble_device_from_address(
                self.hass,
                self.address,
                connectable=True,
            )
            if device is not None:
                return device
            service_info = bluetooth.async_last_service_info(
                self.hass,
                self.address,
                connectable=True,
            )
            if service_info is not None:
                return service_info.device
        return getattr(self.client, "device", None)

    def _set_diagnostic_error(self, status: str, message: str) -> None:
        """Store command failures for downloadable diagnostics."""
        self.diagnostics.update(
            {
                "status": status,
                "last_error": message,
                "last_error_at": datetime.now(UTC).isoformat(),
                "configured_mac": self.address,
                "known_connection_info": dict(self.conn_info),
            }
        )
        for handler in self.updates_connect:
            handler()

    def _update_from_ble_device(self, device: BLEDevice) -> None:
        """Populate metadata from a directly resolved BLEDevice."""
        self.address = device.address
        self.conn_info["mac"] = device.address
        details = device.details if isinstance(device.details, dict) else {}
        props = details.get("props", {})
        self.touch_seen(rssi=props.get("RSSI"), notify=False)

        service_uuids = list(props.get("UUIDs", self.conn_info.get("service_uuids", [])))
        self.conn_info["service_uuids"] = service_uuids
        self.facebd = self._uses_facebd_protocol(
            device.name,
            service_uuids,
            props.get("ServiceData", {}),
            props.get("ManufacturerData", {}),
        )
        self._notify_diagnostics_throttled()

    def _uses_facebd_protocol(
        self,
        name: str | None,
        service_uuids: list[str],
        service_data: dict,
        manufacturer_data: dict,
    ) -> bool:
        """Return true only when advertisements expose the FACEBD protocol.

        Fluval manufacturer data is shared by classic and FACEBD controllers,
        so it is vendor evidence for discovery but never protocol evidence.
        """
        if any(uuid.lower().startswith("facebd") for uuid in service_uuids):
            return True

        if any(str(uuid).lower().startswith("facebd") for uuid in service_data):
            return True

        return False

    def decode_update_packet(self, data: bytes | bytearray) -> bool:
        """Apply one report from the light; one that brings Manual mode and every level is counted as a whole bank."""
        before = dict(self._control_readback_revision)
        updated = self._decode_update_packet(data)
        if self.values.get("mode") == "manual" and all(
            self._control_readback_revision[key] > before[key] for key in ("mode", *self.numbers())
        ):
            self._whole_manual_reports += 1
        return updated

    def _decode_update_packet(self, data: bytes | bytearray) -> bool:
        """Decode the received Fluval packet and sort into values."""
        if data and data[0] == protocol.SPP_STATUS_HEADER:
            try:
                cbor = protocol.decode_cbor_update(data)
            except ValueError as err:
                _LOGGER.debug("Ignoring unsupported FFF0/SPP CBOR packet", exc_info=err)
                return False
            if cbor is not None:
                return self._decode_spp_update(cbor)
            return False

        is_cbor_map = bool(data and data[0] >> 5 == 5)
        if is_cbor_map:
            try:
                cbor = protocol.decode_cbor_map(data)
            except ValueError as err:
                _LOGGER.debug("Ignoring unsupported Fluval CBOR packet", exc_info=err)
                return False

            if cbor is not None:
                return self._decode_wifi_update(cbor)
            return False

        channel_count = self._resolved_channel_count()
        decoded = protocol.decode_old_state_packet(data, channel_count=channel_count)
        if decoded is None:
            _LOGGER.debug("Ignoring invalid classic Fluval state packet: %s", data.hex())
            return False

        mode = int(decoded["mode"])
        body = decoded["body"]
        static_mix = None
        if self.values.get("mode") != MODES[mode]:
            self._scheduled_power_off = False
        elif MODES[mode] == "manual" and not self.values.get("effect") and any(self._channel_values()):
            static_mix = self._channel_snapshot()
        self.values["mode"] = self._classic_reported_mode = MODES[mode]
        self._control_readback_revision["mode"] += 1
        self._record_mode_report()
        self.diagnostics["native_schedule_protocol"] = "classic"
        # A classic packet describes just one mode. Keep its schedule and
        # effect windows together; inactive-mode forecasts are not reusable.
        self._reported_schedule_points.clear()
        self.values["native_effect_schedule"] = None

        if self.values["mode"] == "manual":
            self.values["led_on_off"] = bool(decoded["power"])
            self._control_readback_revision["led_on_off"] += 1
            if self.supports_classic_effects():
                self._store_native_effect_code(int(decoded["effect_id"]))
            presets = [list(preset) for preset in decoded["presets"]]
            self.values["native_manual_presets"] = presets
            self.diagnostics.update(
                {
                    "native_manual_presets": presets,
                    "native_manual_presets_readback_at": datetime.now(UTC).isoformat(),
                }
            )
            # Wire scale is 0-1000 (percent * 10); HA entities use 0-100.
            channels = decoded["channels"]
            self._channel_count_hint = channel_count
            for index, raw in enumerate(channels):
                self._control_readback_revision[f"channel_{index + 1}"] += 1
                self.values[f"channel_{index + 1}"] = max(0, min(100, round(raw / 10)))
            for index in range(len(channels), 5):
                self.values[f"channel_{index + 1}"] = 0
            # A lit mix without an effect is newer than any mix remembered for one.
            if not decoded["effect_id"] and decoded["power"] and any(channels):
                self._effect_restore_channels = self.effect_off_mix = None
            elif not self.effect_off_mix:
                self._keep_effect_mix(static_mix)  # an effect started in the app
        elif self.values["mode"] == "automatic":
            auto_schedule = protocol.decode_old_auto_schedule(body, channel_count=channel_count)
            if auto_schedule is None:
                # Stored on the light but not readable here: what was read before no longer holds.
                self.values["native_auto_schedule"] = self.diagnostics["native_auto_schedule"] = None
            self._record_native_schedule_readback(protocol_name="classic", auto=auto_schedule)
            self._record_native_effect_schedule_readback(
                protocol_name="classic",
                windows=protocol.decode_old_effect_schedule(body, channel_count=channel_count),
            )
        elif self.values["mode"] == "professional":
            pro_schedule = protocol.decode_old_pro_schedule(body, channel_count=channel_count)
            if pro_schedule is None:
                self.values["native_pro_schedule"] = self.diagnostics["native_pro_schedule"] = None
            self._record_native_schedule_readback(protocol_name="classic", professional=pro_schedule)
            self._record_native_effect_schedule_readback(
                protocol_name="classic",
                windows=protocol.decode_old_effect_schedule(body, channel_count=channel_count),
            )

        _LOGGER.debug(
            "led: %s mode: %s channels: %s / %s / %s / %s / %s",
            self.values["led_on_off"],
            self.values["mode"],
            self.values["channel_1"],
            self.values["channel_2"],
            self.values["channel_3"],
            self.values["channel_4"],
            self.values["channel_5"],
        )

        for handler in self.updates_component:
            handler()
        return True

    def _decode_wifi_update(self, data: dict[int, Any]) -> bool:
        """Decode a FACEBD WiFi-over-BLE CBOR state update."""
        updated = False
        if protocol.WIFI_FIRMWARE_VERSION_KEY in data:
            updated = self._store_firmware_version(data[protocol.WIFI_FIRMWARE_VERSION_KEY]) or updated

        if protocol.WIFI_TZ_OFFSET_KEY in data:
            self._offset_reported = True
            if self._offset_awaited:
                self._schedule_clock_resync(offset_reported=True)

        if protocol.WIFI_MODE_KEY in data:
            mode = data[protocol.WIFI_MODE_KEY]
            if not isinstance(mode, bool) and isinstance(mode, int) and 0 <= mode < len(MODES):
                self.values["mode"] = MODES[mode]
                self._control_readback_revision["mode"] += 1
                self._record_mode_report()
                updated = True

        if protocol.WIFI_SWITCH_KEY in data and isinstance(data[protocol.WIFI_SWITCH_KEY], bool):
            self.values["led_on_off"] = data[protocol.WIFI_SWITCH_KEY]
            self._control_readback_revision["led_on_off"] += 1
            updated = True

        if protocol.WIFI_DST_KEY in data and isinstance(data[protocol.WIFI_DST_KEY], bool):
            self._control_readback_revision["daylight_saving_time"] = (
                self._control_readback_revision.get("daylight_saving_time", 0) + 1
            )
            self.values["daylight_saving_time"] = data[protocol.WIFI_DST_KEY]
            self.diagnostics["daylight_saving_time"] = data[protocol.WIFI_DST_KEY]
            updated = True

        if (
            self.supports_facebd_effects()
            and protocol.WIFI_MANUAL_KEY in data
            and isinstance(data[protocol.WIFI_MANUAL_KEY], int)
            and not isinstance(data[protocol.WIFI_MANUAL_KEY], bool)
        ):
            effect_code = data[protocol.WIFI_MANUAL_KEY]
            updated = self._store_native_effect_code(effect_code) or updated

        present = 0
        for channel, key in zip(NUMBERS, protocol.WIFI_CHANNEL_KEYS, strict=False):
            value = data.get(key)
            if not isinstance(value, bool) and isinstance(value, int) and 0 <= value <= 100:
                self.values[channel] = value
                self._control_readback_revision[channel] += 1
                present += 1
                updated = True
        fifth_channel = data.get(protocol.WIFI_CHANNEL_KEYS[4])
        if not isinstance(fifth_channel, bool) and isinstance(fifth_channel, int) and 0 <= fifth_channel <= 100:
            self._channel_count_hint = 5
        elif present >= 4 and self._channel_count_hint is None:
            self._channel_count_hint = 4

        unambiguous_facebd_schedule_keys = (
            protocol.WIFI_AUTO_SUNSET_KEY,
            protocol.WIFI_AUTO_SLEEP_KEY,
            protocol.WIFI_AUTO_DAY_LEVELS_KEY,
            protocol.WIFI_AUTO_NIGHT_LEVELS_KEY,
            protocol.WIFI_PRO_COUNT_KEY,
            protocol.WIFI_PRO_TIMES_KEY,
            protocol.WIFI_PRO_LEVELS_KEY,
            protocol.WIFI_SCHEDULED_EFFECT_KEY,
        )
        has_auto_sunrise = isinstance(data.get(protocol.WIFI_AUTO_SUNRISE_KEY), list)
        if has_auto_sunrise or any(key in data for key in unambiguous_facebd_schedule_keys):
            channel_count = self._resolved_channel_count()
            auto_schedule = protocol.decode_wifi_auto_schedule(data, channel_count=channel_count)
            pro_schedule = protocol.decode_wifi_pro_schedule(data, channel_count=channel_count)
            updated = (
                self._record_native_schedule_readback(
                    protocol_name="facebd",
                    auto=auto_schedule,
                    professional=pro_schedule,
                )
                or updated
            )
            for name, fields, decode in (
                ("native_auto_schedule", protocol.WIFI_AUTO_KEYS, protocol.decode_wifi_auto_schedule),
                ("native_pro_schedule", protocol.WIFI_PRO_KEYS, protocol.decode_wifi_pro_schedule),
            ):
                updated = self._merge_schedule_fields(data, name, fields, decode) or updated
            if isinstance(record := data.get(protocol.WIFI_SCHEDULED_EFFECT_KEY), bytes):
                self.effect_record = record
            effect_schedule = protocol.decode_wifi_effect_schedule(data)
            if effect_schedule is None and protocol.WIFI_SCHEDULED_EFFECT_KEY in data:
                updated = self._forget_effect_schedule() or updated
            updated = (
                self._record_native_effect_schedule_readback(protocol_name="facebd", windows=effect_schedule) or updated
            )

        if updated:
            for handler in self.updates_component:
                handler()
        return updated

    def _decode_spp_update(self, data: dict[int, Any]) -> bool:
        """Decode a current Plant/Reef FFF0/SPP D2 status map."""
        updated = False
        if protocol.SPP_FIRMWARE_VERSION_KEY in data:
            updated = self._store_firmware_version(data[protocol.SPP_FIRMWARE_VERSION_KEY]) or updated

        if protocol.SPP_MODE_KEY in data:
            mode = data[protocol.SPP_MODE_KEY]
            if not isinstance(mode, bool) and isinstance(mode, int) and 0 <= mode < len(MODES):
                self.values["mode"] = MODES[mode]
                self._control_readback_revision["mode"] += 1
                self._record_mode_report()
                updated = True

        if protocol.SPP_SWITCH_KEY in data and isinstance(data[protocol.SPP_SWITCH_KEY], bool):
            self.values["led_on_off"] = data[protocol.SPP_SWITCH_KEY]
            self._control_readback_revision["led_on_off"] += 1
            updated = True

        present = 0
        for channel, key in zip(NUMBERS, protocol.SPP_CHANNEL_KEYS, strict=False):
            value = data.get(key)
            if not isinstance(value, bool) and isinstance(value, int) and 0 <= value <= 100:
                self.values[channel] = value
                self._control_readback_revision[channel] += 1
                present += 1
                updated = True
        if present >= 5:
            self._channel_count_hint = 5
        elif (
            present == 4
            and self._channel_count_hint is None
            and protocol.SPP_MODE_KEY in data
            and protocol.SPP_SWITCH_KEY in data
        ):
            self._channel_count_hint = 4

        if (
            protocol.SPP_EFFECT_KEY in data
            and isinstance(data[protocol.SPP_EFFECT_KEY], int)
            and not isinstance(data[protocol.SPP_EFFECT_KEY], bool)
        ):
            effect_code = data[protocol.SPP_EFFECT_KEY]
            updated = self._store_native_effect_code(effect_code) or updated

        channel_count = self._resolved_channel_count()
        auto_schedule = protocol.decode_spp_auto_schedule(data, channel_count=channel_count)
        pro_schedule = protocol.decode_spp_pro_schedule(data, channel_count=channel_count)
        if self._record_native_schedule_readback(
            protocol_name="spp",
            auto=auto_schedule,
            professional=pro_schedule,
        ):
            updated = True
        for name, fields, decode in (
            ("native_auto_schedule", protocol.SPP_AUTO_KEYS, protocol.decode_spp_auto_schedule),
            ("native_pro_schedule", (protocol.SPP_PRO_SCHEDULE_KEY,), protocol.decode_spp_pro_schedule),
        ):
            updated = self._merge_schedule_fields(data, name, fields, decode) or updated
        if auto_schedule is not None and self.uses_plant_spectrum():
            self.diagnostics["plant_pro_auto_schedule"] = auto_schedule
        if pro_schedule is not None and self.uses_plant_spectrum():
            self.diagnostics["plant_pro_pro_schedule"] = pro_schedule

        product = product_from_id(self.product_id)
        effect_schedule = protocol.decode_spp_effect_schedule(
            data,
            maximum_effect_id=product.native_effect_count if product is not None else 4,
        )
        if effect_schedule is None and protocol.SPP_EFFECT_SCHEDULE_KEY in data:
            updated = self._forget_effect_schedule() or updated
        if self._record_native_effect_schedule_readback(
            protocol_name="spp",
            windows=effect_schedule,
        ):
            updated = True

        if updated:
            for handler in self.updates_component:
                handler()
        return updated

    def _decode_plant_pro_update(self, data: dict[int, Any]) -> bool:
        """Compatibility wrapper for the formerly Plant-specific decoder."""
        return self._decode_spp_update(data)

    def _store_firmware_version(self, value: Any) -> bool:
        """Store a locally reported fixture firmware version."""
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return False

        firmware_version = str(value)
        changed = firmware_version != self.firmware_version
        self.firmware_version = firmware_version
        self.diagnostics["firmware_version"] = firmware_version
        return changed
