"""Client class connecting the Fluval BLE Entity to a bluetooth connection."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import contextlib
import logging
import time

from bleak import BleakClient, BleakError, BleakGATTCharacteristic, BLEDevice
from bleak_retry_connector import establish_connection

from . import encryption, protocol

_LOGGER = logging.getLogger(__name__)

ACTIVE_TIME = 120
COMMAND_TIME = 15
CONNECT_TIMEOUT = 20
CONNECT_RETRIES = 3
WRITE_RETRIES = 2
WRITE_DELAY = 0.3
# LightDetailActivity routes OLD, WIFI, and MESH commands through the same
# AffairManager queue configured with a 200 ms interval.
COMMAND_GAP = 0.2
POST_WRITE_STATE_DELAY = 0.8
# Measured on a 307 light under Home Assistant without fast connection parameters
# (container without NET_ADMIN): answers took 0.4 to 1.4 s, and 0.75 s lost most reads.
STATE_NOTIFY_TIMEOUT = 2.0
INITIAL_STATE_TIMEOUT = 5.0
# BleKxt configures a 5 ms delay between MTU-sized GATT write packages.
CHUNK_WRITE_GAP = 0.005
MAX_RAW_RECEIVE_BUFFER = 4096
MAX_CLASSIC_RECEIVE_BUFFER = 256

# Hardware capture from AquaSky 3.0 establishes this FACEBD split:
#   facebd01 = raw CBOR command writes
#   facebd02 = state/acknowledgement read + notify
#   facebd80 = provisioning/identity (light commands return "err:arg;;")
#
# facebd02 accepts and echoes writes, but that does not prove the controller
# acted on them, so neither facebd02 nor facebd80 is a command fallback.
# Lowercase UUID strings are required for ESPHome 2026.x / esp-idf 5.x
# Bluetooth proxies, which compare characteristic UUIDs case-sensitively.
FACEBD_COMMAND_WRITE_UUIDS = (
    "facebd01-7261-6262-6974-696f74626c65",
    "facebd01-0000-1000-8000-00805f9b34fb",
)
SPP_COMMAND_WRITE_UUIDS = ("0000fff2-0000-1000-8000-00805f9b34fb",)
LEGACY_COMMAND_WRITE_UUIDS = ("00001001-0000-1000-8000-00805f9b34fb",)
COMMAND_WRITE_UUIDS = FACEBD_COMMAND_WRITE_UUIDS + SPP_COMMAND_WRITE_UUIDS + LEGACY_COMMAND_WRITE_UUIDS
NOTIFY_UUIDS = (
    "facebd02-7261-6262-6974-696f74626c65",
    "facebd02-0000-1000-8000-00805f9b34fb",
    "facebd03-7261-6262-6974-696f74626c65",
    "facebd03-0000-1000-8000-00805f9b34fb",
    "facebd80-7261-6262-6974-696f74626c65",
    "facebd80-0000-1000-8000-00805f9b34fb",
    "00001002-0000-1000-8000-00805f9b34fb",
    "0000fff1-0000-1000-8000-00805f9b34fb",
)
INIT_WRITE_UUIDS = LEGACY_COMMAND_WRITE_UUIDS
WAKE_READ_UUIDS = (
    "facebd02-7261-6262-6974-696f74626c65",
    "facebd02-0000-1000-8000-00805f9b34fb",
    "facebd81-7261-6262-6974-696f74626c65",
    "facebd81-0000-1000-8000-00805f9b34fb",
    "facebd80-7261-6262-6974-696f74626c65",
    "facebd80-0000-1000-8000-00805f9b34fb",
    "00001004-0000-1000-8000-00805f9b34fb",
    "0000fff6-0000-1000-8000-00805f9b34fb",
)
WRITE_PROPERTIES = frozenset({"write", "write-without-response"})

DeviceProvider = Callable[[], BLEDevice | None]
ConnectionReadyCallback = Callable[[BLEDevice, str | None], None]
StateReadyCallback = Callable[[dict[int, object]], Awaitable[None]]


class Client:
    """Basic client handling BLE sending and callbacks."""

    def __init__(
        self,
        device: BLEDevice,
        status_callback: Callable | None = None,
        update_callback: Callable | None = None,
        ping_interval: int = 10,
        active_time: int = ACTIVE_TIME,
        device_provider: DeviceProvider | None = None,
        connection_ready_callback: ConnectionReadyCallback | None = None,
        ready_callback: Callable[[], Awaitable[None]] | None = None,
        state_ready_callback: StateReadyCallback | None = None,
        state_validator: Callable[[dict[int, object]], bool] | None = None,
        heartbeat_callback: Callable[[], None] | None = None,
    ) -> None:
        """Initialize the client."""
        self.device = device
        self.status_callback = status_callback
        self.update_callback = update_callback
        self.device_provider = device_provider
        self.connection_ready_callback = connection_ready_callback
        self.ready_callback = ready_callback
        self.state_ready_callback = state_ready_callback
        self.state_validator = state_validator
        self.heartbeat_callback = heartbeat_callback
        self._ping_interval = ping_interval
        self._active_time = active_time

        self.client: BleakClient | None = None

        self.ping_future: asyncio.Future | None = None
        self.ping_task: asyncio.Task | None = None
        self.ping_time: float = 0.0
        self._stopping = False

        self.send_data: bytearray | None = None
        self.send_time = 0.0
        self.connect_task: asyncio.Task | None = None

        self.receive_buffer = b""
        self.raw_receive_buffer = b""
        self.notify_uuid: str | None = None
        self.notify_uuids: list[str] = []
        self.init_write_uuid: str | None = None
        self.command_write_uuid: str | None = None
        self.command_write_uuids: list[str] = []
        self.wake_read_uuid: str | None = None
        self.state_read_uuids: list[str] = []
        self.raw_facebd = False
        self.wifi_facebd = False
        self.spp_transport = False
        # Compatibility alias retained for callers from the original
        # Plant-PRO-only implementation of the shared FFF0/SPP transport.
        self.profile = "unresolved"
        self._connection_lock = asyncio.Lock()
        self._initialization_lock = asyncio.Lock()
        self._command_lock = asyncio.Lock()
        self._session_initialized = False
        self._classic_primed = False
        self._classic_read_sent = False
        self._classic_read_pending = False
        self._classic_read_superseded = False
        self._classic_read_drained = asyncio.Event()
        self._state_update_event = asyncio.Event()
        self._state_fragment_event = asyncio.Event()
        self._observed_state: dict[int, object] = {}
        # A report whose first notification came before the read was sent does not answer it.
        self._read_restart: Callable[[], None] | None = None
        self._frame_predates_read = False
        self._frame_predates_send = False
        self._sessions_ended = 0
        self._state_stale = False  # a report was dropped since the light's state was read
        self.last_error: str | None = None
        self.last_write_targets: list[str] = []
        self.last_write_verified = False
        self.last_expected_state: dict[int, object] = {}
        self.last_confirmed_state: dict[int, object] = {}
        self.last_verification_mismatches: dict[int, dict[str, object]] = {}
        self.last_command_at = 0.0
        self.connect_task = None if self._active_time < 0 else asyncio.create_task(self._connect())

    @property
    def spp_transport(self) -> bool:
        """Return whether the connected fixture uses the shared FFF0 profile."""
        return self._spp_transport

    @spp_transport.setter
    def spp_transport(self, value: bool) -> None:
        self._spp_transport = bool(value)

    @property
    def plant_pro_spp(self) -> bool:
        """Retain the former Plant-specific name as a synchronized alias."""
        return self._spp_transport

    @plant_pro_spp.setter
    def plant_pro_spp(self, value: bool) -> None:
        self._spp_transport = bool(value)

    def _get_characteristic(self, uuid: str) -> BleakGATTCharacteristic | None:
        """Return a characteristic if present, without raising on missing UUIDs."""
        if self.client is None:
            return None
        target = str(uuid).lower()
        try:
            characteristic = self.client.services.get_characteristic(uuid)
        except BleakError:
            characteristic = None
        if characteristic is not None:
            return characteristic
        # ESPHome 2026.x / esp-idf 5.x compares UUID strings case-sensitively.
        if uuid != target:
            try:
                characteristic = self.client.services.get_characteristic(target)
            except BleakError:
                characteristic = None
            if characteristic is not None:
                return characteristic
        try:
            for service in self.client.services:
                for char in getattr(service, "characteristics", ()):
                    if str(char.uuid).lower() == target:
                        return char
        except (AttributeError, TypeError, BleakError):
            return None
        return None

    def _find_characteristic(
        self,
        candidates: tuple[str, ...],
        *,
        require_write: bool = False,
        require_notify: bool = False,
        required: bool = True,
    ) -> str | None:
        """Return the first candidate matching the requested properties."""
        for uuid in candidates:
            characteristic = self._get_characteristic(uuid)
            if characteristic is None:
                continue

            properties = set(characteristic.properties)
            if require_write and not properties.intersection(WRITE_PROPERTIES):
                continue
            if require_notify and "notify" not in properties and "indicate" not in properties:
                # Some FACEBD WiFi controllers still accept start_notify on facebd80
                # even when the advertised property list is incomplete.
                if not characteristic.uuid.lower().startswith("facebd80"):
                    continue

            return characteristic.uuid

        if required:
            raise BleakError(f"None of the candidate UUIDs are available: {candidates}")
        return None

    def _find_characteristics(
        self,
        candidates: tuple[str, ...],
        *,
        require_write: bool = False,
        require_notify: bool = False,
    ) -> list[str]:
        """Return all candidates matching the requested properties."""
        found: list[str] = []
        for uuid in candidates:
            characteristic = self._get_characteristic(uuid)
            if characteristic is None:
                continue

            properties = set(characteristic.properties)
            if require_write and not properties.intersection(WRITE_PROPERTIES):
                continue
            if require_notify and "notify" not in properties and "indicate" not in properties:
                if not characteristic.uuid.lower().startswith("facebd80"):
                    continue

            if characteristic.uuid not in found:
                found.append(characteristic.uuid)
        return found

    async def _resolve_characteristics(self):
        """Resolve the Fluval characteristic profile exposed by this device."""
        self.command_write_uuids = self._find_characteristics(COMMAND_WRITE_UUIDS, require_write=True)
        if not self.command_write_uuids:
            raise BleakError(f"None of the command UUIDs are available: {COMMAND_WRITE_UUIDS}")
        self.command_write_uuid = self.command_write_uuids[0]
        self.notify_uuids = self._find_characteristics(NOTIFY_UUIDS, require_notify=True)
        if not self.notify_uuids:
            raise BleakError(f"None of the notify UUIDs are available: {NOTIFY_UUIDS}")
        self.notify_uuid = self.notify_uuids[0]
        # Init write is only needed by the older encrypted BLE protocol.
        self.init_write_uuid = self._find_characteristic(INIT_WRITE_UUIDS, require_write=True, required=False)
        self.wake_read_uuid = self._find_characteristic(WAKE_READ_UUIDS, required=False)
        self.state_read_uuids = self._find_characteristics(WAKE_READ_UUIDS)
        write_uuid = self.command_write_uuid.lower()
        self.spp_transport = write_uuid.startswith("0000fff2")
        self.raw_facebd = write_uuid.startswith("facebd") or self.spp_transport
        self.wifi_facebd = write_uuid.startswith("facebd01")
        if self.spp_transport:
            self.profile = "current_spp"
        elif self.wifi_facebd:
            self.profile = "facebd_command"
        else:
            self.profile = "legacy_encrypted"
        _LOGGER.debug(
            "Resolved Fluval GATT profile=%s writes=%s notifies=%s reads=%s init=%s wake=%s raw_facebd=%s",
            self.profile,
            self.command_write_uuids,
            self.notify_uuids,
            self.state_read_uuids,
            self.init_write_uuid,
            self.wake_read_uuid,
            self.raw_facebd,
        )

    def _current_device(self) -> BLEDevice:
        """Refresh the route so HA can select the best adapter or proxy."""
        if self.device_provider is not None:
            try:
                if current := self.device_provider():
                    self.device = current
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Unable to refresh Fluval BLE route", exc_info=err)
        return self.device

    async def _ensure_client(self) -> BleakClient:
        """Connect and subscribe to notifications if needed."""
        async with self._connection_lock:
            if self._stopping:
                raise BleakError("Fluval BLE client is stopping")
            if self.client and self.client.is_connected:
                return self.client

            stale_client = self.client
            self.client = None
            self._sessions_ended += 1
            self._session_initialized = False
            self._classic_primed = False
            self._classic_read_sent = False
            self._classic_read_pending = False
            self._classic_read_superseded = False
            self._classic_read_drained.set()
            self.receive_buffer = b""
            self.raw_receive_buffer = b""
            if stale_client is not None:
                # A connection that ended without its callback is still a loss to whoever read the light on it.
                if self.status_callback:
                    self.status_callback(False)
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(stale_client.disconnect(), timeout=5)

            device = self._current_device()
            try:
                client = await establish_connection(
                    BleakClient,
                    device,
                    device.address,
                    disconnected_callback=self._on_disconnected,
                    max_attempts=CONNECT_RETRIES,
                    timeout=CONNECT_TIMEOUT,
                    ble_device_callback=self._current_device,
                )
            except (TimeoutError, BleakError, EOFError) as err:
                self.last_error = f"connect failed: {type(err).__name__}: {err}"
                raise

            if self._stopping:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(client.disconnect(), timeout=5)
                raise BleakError("Fluval BLE client stopped while connecting")

            self.client = client

            def notify_for_session(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if self.client is client:
                    self.notify_callback(sender, data)

            try:
                await self._resolve_characteristics()
                for uuid in self.notify_uuids:
                    with contextlib.suppress(BleakError):
                        await client.start_notify(uuid, notify_for_session)
            except Exception:
                self.client = None
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(client.disconnect(), timeout=5)
                raise

            if self.connection_ready_callback:
                # HA's client wrapper may select another scanner with an
                # available slot after receiving the requested BLEDevice.
                # Report that confirmed scanner when available and retain the
                # requested device only as a compatibility fallback for other
                # clients. This does not influence HA's route selection.
                connected_scanner = getattr(client, "_connected_scanner", None)
                connected_source = getattr(connected_scanner, "source", None)
                self.connection_ready_callback(
                    device,
                    str(connected_source) if connected_source else None,
                )
            if self.status_callback:
                self.status_callback(True)
            self.last_error = None

            return client

    def _on_disconnected(self, client: BleakClient) -> None:
        """Clear the disconnected session and wake an existing heartbeat."""
        if client is not self.client:
            return

        self.client = None
        self._sessions_ended += 1
        self._session_initialized = False
        self._classic_primed = False
        self._classic_read_sent = False
        self._classic_read_pending = False
        self._classic_read_superseded = False
        self._classic_read_drained.set()
        self.receive_buffer = b""
        self.raw_receive_buffer = b""
        if self.status_callback:
            self.status_callback(False)

        # Wake the heartbeat so it stops using the disconnected client.
        if self.ping_future:
            self.ping_future.cancel()
        if self._active_time == 0:
            self.ping()

    async def ensure_connected(self, *, classic_power_only: bool = False) -> bool:
        """Connect far enough to resolve the live GATT profile."""
        try:
            client = await self._ensure_client()
            ready = (
                await self._initialize_session(client, classic_power_only=True)
                if classic_power_only
                else await self._initialize_session(client)
            )
            if ready:
                if classic_power_only and not self.raw_facebd:
                    # Reserve the existing idle window for the imminent write.
                    self._extend_idle_window()
                return True
            await self._discard_unready_session(client)
            return False
        except (TimeoutError, BleakError) as err:
            _LOGGER.debug("Fluval connect for profile resolution failed", exc_info=err)
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.warning(
                "Unexpected Fluval connect failure during profile resolution",
                exc_info=err,
            )

        if self.client is not None:
            await self._discard_unready_session(self.client)
        if self.status_callback:
            self.status_callback(False)
        return False

    def _extend_idle_window(self) -> None:
        self.ping_time = float("inf") if self._active_time == 0 else time.time() + self._active_time

    def ping(self):
        """Start the ping task to periodically talk to the Fluval."""
        if self._stopping or self._active_time < 0:
            return
        self._extend_idle_window()

        if not self.ping_task:
            self.ping_task = asyncio.create_task(self._ping_loop())

    @property
    def state_current(self) -> bool:
        """Whether the light's state was read on the connection that is open now, and no report was dropped since."""
        return (
            self._session_initialized
            and not self._state_stale
            and self.client is not None
            and bool(self.client.is_connected)
        )

    @property
    def state_stale(self) -> bool:
        """A report was dropped on this connection and no read has brought the whole state since."""
        return self._state_stale

    def _dispatch_update(self, data: bytes, *, stale: bool = False) -> bool:
        """Decode an update and signal waiters only for valid state packets; a stale one is not applied."""
        if (
            not self.raw_facebd
            and self._classic_read_pending
            and data[:2] == protocol.OLD_READ_PARAMS
            and protocol.old_receive_frame_ready(data)
        ):
            self._classic_read_pending = False
            self._classic_read_drained.set()
            if self._classic_read_superseded:
                # Classic replies have no request ID. Retire the one outstanding
                # pre-write snapshot without applying it or satisfying a read
                # waiter. The next complete report is eligible as usual.
                self._classic_read_superseded = False
                return False
        if stale:
            return False
        if self.raw_facebd:
            try:
                decoded = protocol.decode_cbor_update(data)
            except ValueError:
                decoded = None
            if decoded:
                self._observed_state.update(decoded)
                self.last_confirmed_state = dict(self._observed_state)
                self._state_fragment_event.set()
        if not self.update_callback:
            return False
        updated = bool(self.update_callback(bytes(data)))
        if updated:
            if not self.raw_facebd and self._classic_read_sent and data[:2] == protocol.OLD_READ_PARAMS:
                self._session_initialized = True
                self._state_stale = False  # a first-generation report is the whole state
            self._state_update_event.set()
            self._state_fragment_event.set()
        return updated

    def _dispatch_frame(self, data: bytes) -> None:
        """Apply a report put together from notifications; one begun before the running read restarts it.

        One begun before a command left is dropped: it says nothing about the light after that
        command and would put the state from before it back.
        """
        early, self._frame_predates_read = self._frame_predates_read, False
        stale, self._frame_predates_send = self._frame_predates_send, False
        if stale:
            self._dispatch_update(data, stale=True)
            # What it said beyond that command is lost: the state is read again before anything relies on it.
            self._state_stale = True
            return
        self._dispatch_update(data)
        if early and self._read_restart is not None:
            self._read_restart()

    def notify_callback(self, sender: BleakGATTCharacteristic, data: bytearray):
        """Handle packets sent by the Fluval."""
        if self.raw_facebd:
            _LOGGER.debug("Got raw Fluval data: %s", to_hex(data))
            payload = bytes(data)
            if not self.spp_transport:
                self._dispatch_update(payload)
                return

            # FFF0/SPP fixtures report D2 + CBOR maps. Full parameter dumps
            # contain the fixture's Auto, Pro, and timed-effect schedules and
            # can span more than one GATT notification. FluvalConnect decodes
            # the complete CBOR value; do the same instead of discarding each
            # incomplete fragment independently.
            if self.raw_receive_buffer:
                # A complete new D2 frame supersedes an abandoned partial
                # frame. Otherwise append unconditionally: a continuation can
                # legitimately begin with byte 0xD2 inside a CBOR byte string.
                if (
                    payload.startswith(bytes((protocol.SPP_STATUS_HEADER,)))
                    and protocol.decode_cbor_update(payload) is not None
                ):
                    self.raw_receive_buffer = b""
                    self._frame_predates_read = self._frame_predates_send = False
                    self._dispatch_update(payload)
                    return
                self.raw_receive_buffer += payload
            elif payload.startswith(bytes((protocol.SPP_STATUS_HEADER,))):
                self.raw_receive_buffer = payload
                self._frame_predates_read = self._frame_predates_send = False
            else:
                # Retain compatibility with a controller that sends a complete
                # bare CBOR map rather than the documented D2 status frame.
                self._dispatch_update(payload)
                return

            if len(self.raw_receive_buffer) > MAX_RAW_RECEIVE_BUFFER:
                _LOGGER.warning(
                    "Discarding oversized Fluval SPP status frame (%s bytes)",
                    len(self.raw_receive_buffer),
                )
                self.raw_receive_buffer = b""
                return

            if protocol.decode_cbor_update(self.raw_receive_buffer) is None:
                return

            complete = self.raw_receive_buffer
            self.raw_receive_buffer = b""
            self._dispatch_frame(complete)
            return

        decrypted = decrypt(data)
        if not decrypted:
            return
        # FluvalConnect clears the cache when a decoded chunk starts a new
        # 0x68 frame, appends every chunk, and acts only once parsing succeeds.
        if decrypted[0] == 0x68:
            self.receive_buffer = b""
            self._frame_predates_read = self._frame_predates_send = False
        elif not self.receive_buffer:
            return
        self.receive_buffer += decrypted
        if len(self.receive_buffer) > MAX_CLASSIC_RECEIVE_BUFFER:
            self.receive_buffer = b""
            return
        if not protocol.old_receive_frame_ready(self.receive_buffer):
            return
        payload = self.receive_buffer
        self.receive_buffer = b""
        _LOGGER.debug("Got all data: %s ", to_hex(payload))
        self._dispatch_frame(payload)

    async def _connect(self):
        """Connect to the Fluval and subscribe to notifications."""
        connected = False
        try:
            client = await self._ensure_client()
            connected = await self._initialize_session(client, background=True)
            if not connected:
                await self._discard_unready_session(client)
        except (TimeoutError, BleakError) as err:
            _LOGGER.debug("Fluval initial connection failed", exc_info=err)
            if self.status_callback:
                self.status_callback(False)
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.warning("Unexpected Fluval initial connection error", exc_info=err)
            if self.status_callback:
                self.status_callback(False)
        finally:
            if not connected and self.client is not None:
                await self._discard_unready_session(self.client)
            if not self._stopping and (connected or self._active_time == 0):
                self.ping()

    async def _discard_unready_session(self, client: BleakClient) -> None:
        """Release a failed initialization without closing a newer ready session."""
        async with self._initialization_lock:
            if self.client is client and not self._session_initialized:
                await self._safe_disconnect(expected_client=client)

    async def _initialize_session(
        self, client: BleakClient, *, classic_power_only: bool = False, background: bool = False
    ) -> bool:
        """Run the APK initialization once for every physical GATT session."""
        async with self._initialization_lock:
            current_client = self.client
            if current_client is None or client is not current_client:
                return False
            if not current_client.is_connected:
                return False
            resolved = self._session_initialized
            if resolved and not self._state_stale:
                return True

            classic = not self.raw_facebd and self.command_write_uuid in LEGACY_COMMAND_WRITE_UUIDS
            if not resolved and (not classic or not self._classic_primed):
                if self.wake_read_uuid:
                    with contextlib.suppress(BleakError):
                        await current_client.read_gatt_char(self.wake_read_uuid)
                if self.ready_callback:
                    await self.ready_callback()
                current_client = self.client
                if current_client is None or not current_client.is_connected or current_client is not client:
                    return False
                if classic:
                    self._classic_primed = True
                    if self.state_ready_callback:
                        await self.state_ready_callback({})

            if classic and (classic_power_only or background):
                # A plain power packet does not depend on mode or channel state.
                # Preserve classic background discovery without holding up power.
                if background and not self._classic_read_sent and self.init_write_uuid:
                    async with self._command_lock:
                        await self._wait_for_command_gap()
                        self._classic_read_sent = True
                        self._classic_read_pending = True
                        self._classic_read_drained.clear()
                        try:
                            await self._write_packet(self.init_write_uuid, protocol.old_read_params_packet())
                        except BaseException:
                            self._classic_read_sent = False
                            self._classic_read_pending = False
                            self._classic_read_superseded = False
                            self._classic_read_drained.set()
                            raise
                        self.last_command_at = time.time()
                return True

            # Startup can cross a busy BLE proxy. Keep normal verification
            # short, but allow a separate initialization budget and one retry.
            read_ok = False
            for attempt in range(1 if resolved else 2):
                try:
                    read_ok = await self.request_state(
                        timeout=None if resolved else INITIAL_STATE_TIMEOUT,
                        state_validator=self.state_validator if self.raw_facebd else None,
                    )
                except (TimeoutError, BleakError) as err:
                    _LOGGER.debug("Fluval initial state attempt %s failed", attempt + 1, exc_info=err)
                if read_ok or self._stopping:
                    break
                if self.client is None or self.client is not client:
                    break
                if not self.client.is_connected:
                    break
            if resolved:
                # Only the state was out of date. A command that checks nothing goes on a working link without it;
                # one that checks is refused until a read succeeds.
                self._state_stale = not read_ok
                return True
            if not read_ok:
                self.last_error = "Initial fixture state was not received"
                return False

            # A report dropped from here on leaves the state to be read again by the next command.
            self._state_stale = False
            if self.state_ready_callback and not classic:
                await self.state_ready_callback(dict(self._observed_state))
                if self.client is not client or not self.client.is_connected:
                    # The connection was replaced meanwhile; what was read says nothing about the new one.
                    return False

            self._session_initialized = True
            return True

    def send(self, data: bytes):
        """Send a packet to the Fluval."""
        # if send loop active - we change sending data
        self.send_time = time.time() + COMMAND_TIME
        self.send_data = bytearray(data)
        _LOGGER.debug("Queued Fluval packet: %s", to_hex(self.send_data))

        self.ping()

        if self.ping_future:
            self.ping_future.cancel()

    async def _ping_loop(self):
        """Ping the Fluval to keep connection."""
        loop = asyncio.get_event_loop()
        while time.time() < self.ping_time and not self._stopping:
            try:
                # Reconnect only after any command using the old link has
                # finished its failure handling, within the finite idle window.
                async with self._command_lock:
                    client = await self._ensure_client()
                if not await self._initialize_session(client, background=True):
                    await self._discard_unready_session(client)
                    raise BleakError("Fluval BLE session initialization failed")

                # heartbeat loop
                while time.time() < self.ping_time and not self._stopping and client is self.client:
                    if self.heartbeat_callback:
                        self.heartbeat_callback()
                    if self.wake_read_uuid:
                        with contextlib.suppress(BleakError):
                            await client.read_gatt_char(self.wake_read_uuid)
                    if self.send_data:
                        if time.time() < self.send_time:
                            await self._write_packet(self.command_write_uuid, self.send_data)
                        self.send_data = None

                    # asyncio.sleep(10) with cancel
                    self.ping_future = loop.create_future()
                    loop.call_later(self._ping_interval, self.ping_future.cancel)
                    try:
                        await self.ping_future
                    except asyncio.CancelledError:
                        task = asyncio.current_task()
                        if task is not None and task.cancelling():
                            raise

                if self._stopping:
                    break
                if client is not self.client:
                    continue

                # Never let the idle deadline disconnect a command in flight.
                async with self._command_lock:
                    if time.time() < self.ping_time:
                        continue
                    await self._safe_disconnect()
            except TimeoutError:
                pass
            except asyncio.CancelledError:
                raise
            except BleakError as e:
                _LOGGER.debug("ping error", exc_info=e)
            except Exception as e:
                _LOGGER.warning("ping error", exc_info=e)
            if not self._stopping and time.time() < self.ping_time:
                await asyncio.sleep(1)

        self.ping_task = None

    async def _write_packet(self, uuid: str | None, data: bytes | bytearray) -> None:
        """Write a packet using the right wire format for the active profile."""
        if uuid is None:
            raise BleakError("Fluval command characteristic is unavailable")
        client = self.client
        if client is None or not client.is_connected:
            raise BleakError("Fluval BLE client disconnected before write")
        characteristic = self._get_characteristic(uuid)
        # Prefer write-without-response when available — matches ESPHome
        # fluval_ble_led and fixes Aquasky 2.0 lights that ignore response writes (#6).
        properties = set(characteristic.properties) if characteristic is not None else set()
        if "write-without-response" in properties:
            response = False
        elif "write" in properties:
            response = True
        else:
            response = False
        payloads: list[bytes | bytearray]
        if self.raw_facebd:
            # FluvalConnect packages raw FACEBD/SPP writes at MTU - 3. Native
            # Pro schedules can exceed the default 20-byte ATT payload and
            # must be delivered as consecutive chunks for the fixture to
            # reassemble them.
            chunk_size = 20
            characteristic_limit = getattr(characteristic, "max_write_without_response_size", None)
            if isinstance(characteristic_limit, int) and characteristic_limit > 0:
                chunk_size = characteristic_limit
            else:
                mtu_size = getattr(client, "mtu_size", None)
                if isinstance(mtu_size, int) and mtu_size > 3:
                    chunk_size = mtu_size - 3
            payloads = [data[offset : offset + chunk_size] for offset in range(0, len(data), chunk_size)]
        else:
            payloads = list(protocol.encrypted_old_frames(data))

        for index, payload in enumerate(payloads):
            _LOGGER.debug(
                "Writing Fluval packet to %s response=%s chunk=%s/%s raw=%s encrypted=%s",
                uuid,
                response,
                index + 1,
                len(payloads),
                to_hex(data) if index == 0 else "(cont)",
                to_hex(payload),
            )
            await client.write_gatt_char(uuid, data=payload, response=response)
            if index + 1 < len(payloads):
                await asyncio.sleep(CHUNK_WRITE_GAP)

    async def request_state(
        self,
        expected_state: dict[int, object] | None = None,
        *,
        state_validator: Callable[[dict[int, object]], bool] | None = None,
        before_read: Callable[[], None] | None = None,
        timeout: float | None = None,
    ) -> bool:
        """Read current controller state and optionally verify requested values.

        before_read runs right before the query is sent; a report that came or began earlier does not answer it.
        """
        client = await self._ensure_client()
        session = self._sessions_ended
        if not self.raw_facebd and self._classic_read_superseded:
            # Do not overlap a fresh read with an untagged pre-power reply.
            # If it never arrives, retire the session before another read.
            try:
                async with asyncio.timeout(STATE_NOTIFY_TIMEOUT):
                    await self._classic_read_drained.wait()
            except TimeoutError:
                await self._safe_disconnect(expected_client=client)
                return False
            current_client = self.client
            if current_client is None or not current_client.is_connected or current_client is not client:
                return False
        if self.spp_transport or not self.raw_facebd:
            await self._wait_for_command_gap()
        if self.wake_read_uuid:
            with contextlib.suppress(BleakError):
                await client.read_gatt_char(self.wake_read_uuid)

        def start() -> None:
            self._state_update_event.clear()
            self._state_fragment_event.clear()
            self._observed_state = {}
            if before_read is not None:
                before_read()

        start()
        self._read_restart = start
        self._frame_predates_read = bool(self.receive_buffer or self.raw_receive_buffer)
        observed = False
        try:
            if self.spp_transport:
                await self._write_packet(
                    self.command_write_uuid,
                    protocol.SPP_READ_PARAMS_PACKET,
                )
                self.last_command_at = time.time()
            elif self.raw_facebd and self.notify_uuid:
                # Read every available FACEBD state char. Some controllers return
                # only a wake byte on facebd81 and the real CBOR map on facebd80/02.
                for read_uuid in self.state_read_uuids or [self.notify_uuid]:
                    try:
                        data = await client.read_gatt_char(read_uuid)
                    except BleakError as err:
                        _LOGGER.debug("Fluval state read failed from %s", read_uuid, exc_info=err)
                        continue
                    _LOGGER.debug("Read Fluval state from %s: %s", read_uuid, to_hex(data))
                    observed = self._dispatch_update(bytes(data)) or observed
            elif self.init_write_uuid:
                await self._write_packet(self.init_write_uuid, protocol.old_read_params_packet())
                self.last_command_at = time.time()

            event = self._state_fragment_event if state_validator is not None else self._state_update_event

            def complete() -> bool:
                return (
                    (observed or event.is_set())
                    and self._state_matches(expected_state)
                    and (state_validator is None or state_validator(self.observed_state))
                )

            # A valid partial notification is not necessarily the requested state.
            # Keep collecting until all prerequisites match or the deadline expires.
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(STATE_NOTIFY_TIMEOUT if timeout is None else timeout):
                    while not complete():
                        event.clear()
                        await event.wait()
            if not complete() and self.spp_transport:
                # The first part of the next reply cannot be told from more of a reply that was cut short.
                self.raw_receive_buffer = b""
            if not client.is_connected:
                # Closed without its callback: count the loss now, before what it reported is relied on.
                await self._safe_disconnect(expected_client=client)
            # What a connection reported before it was lost does not answer for the light now.
            return complete() and self._sessions_ended == session
        finally:
            if self._read_restart is start:
                self._read_restart = None

    @property
    def observed_state(self) -> dict[int, object]:
        """Return the state collected by the most recent explicit read."""
        return dict(self._observed_state)

    def _state_matches(self, expected_state: dict[int, object] | None) -> bool:
        """Compare requested FACEBD values with state returned by the lamp."""
        self.last_verification_mismatches = protocol.state_mismatches(self._observed_state, expected_state)
        return not self.last_verification_mismatches

    def _command_gap(self) -> float:
        """Return the inter-command delay for the resolved GATT transport."""
        return COMMAND_GAP

    async def _wait_for_command_gap(self) -> None:
        """Honor the APK's per-command pacing from the last completed write."""
        wait_time = self.last_command_at + self._command_gap() - time.time()
        if wait_time > 0:
            await asyncio.sleep(wait_time)

    async def send_now(
        self,
        data: bytes,
        *,
        expected_state: dict[int, object] | None = None,
        verify: bool = True,
        pace: bool = True,
        still_valid: Callable[[], bool] | None = None,
    ) -> bool:
        """Connect and write a packet, unless still_valid says no right before it leaves."""
        async with self._command_lock:
            try:
                self.last_write_targets = []
                self.last_write_verified = False
                self.last_expected_state = dict(expected_state or {})
                self.last_confirmed_state = {}
                self.last_verification_mismatches = {}
                client = await self._ensure_client()
                if self.wake_read_uuid and pace:
                    with contextlib.suppress(BleakError):
                        await client.read_gatt_char(self.wake_read_uuid)

                if pace:  # preview frames go about every 100 ms
                    await self._wait_for_command_gap()

                self._state_update_event.clear()
                self._observed_state = {}
                target_uuid = self.command_write_uuid
                if target_uuid is None:
                    raise BleakError("Fluval command characteristic is unavailable")
                if (
                    target_uuid in LEGACY_COMMAND_WRITE_UUIDS
                    and self._classic_read_pending
                    and data == protocol.old_switch_packet(True)
                ):
                    # Mark before awaiting GATT: the old reply can arrive
                    # while the power write is still being sent.
                    self._classic_read_superseded = True
                wrote_target = False
                for attempt in range(1, WRITE_RETRIES + 1):
                    if still_valid is not None and not still_valid():
                        self.last_error = "The light reported a change before the command was sent"
                        return False
                    if self.receive_buffer or self.raw_receive_buffer:
                        # The report arriving now began before this command.
                        self._frame_predates_send = True
                    try:
                        await self._write_packet(target_uuid, data)
                    except (TimeoutError, BleakError, EOFError) as err:
                        self.last_error = (
                            f"write {self.command_write_uuid} attempt {attempt} failed: {type(err).__name__}: {err}"
                        )
                        _LOGGER.debug(
                            "Fluval BLE write target failed: %s attempt %s",
                            self.command_write_uuid,
                            attempt,
                            exc_info=err,
                        )
                        if attempt < WRITE_RETRIES:
                            await asyncio.sleep(WRITE_DELAY)
                    else:
                        wrote_target = True
                        self.last_write_targets.append(target_uuid)
                        break

                if not wrote_target:
                    raise BleakError("No Fluval BLE write target accepted the command")

                self.last_command_at = time.time()
                if verify and self.raw_facebd and expected_state:
                    with contextlib.suppress(TimeoutError):
                        async with asyncio.timeout(POST_WRITE_STATE_DELAY):
                            while not (self._state_update_event.is_set() and self._state_matches(expected_state)):
                                self._state_update_event.clear()
                                await self._state_update_event.wait()
                            self.last_write_verified = True
                    if not self.last_write_verified:
                        self.last_write_verified = await self.request_state(expected_state)

                _LOGGER.debug(
                    "Fluval write completed on targets=%s verified=%s",
                    self.last_write_targets,
                    self.last_write_verified,
                )

                # Keep the link warm briefly so HA can continue issuing commands
                # without reconnecting for every toggle.
                self.ping()

                self.last_error = None
                return True
            except (TimeoutError, BleakError, EOFError) as err:
                self.last_error = f"{type(err).__name__}: {err}"
                _LOGGER.warning("Fluval BLE write failed", exc_info=err)
            except Exception as err:  # pylint: disable=broad-except
                self.last_error = f"{type(err).__name__}: {err}"
                _LOGGER.warning("Unexpected Fluval BLE write failure", exc_info=err)

            if self.status_callback:
                self.status_callback(False)
            await self._safe_disconnect()
            return False

    async def _safe_disconnect(self, *, expected_client: BleakClient | None = None):
        """Disconnect the underlying BLE client without masking the original error."""
        async with self._connection_lock:
            client = self.client
            if expected_client is not None and client is not expected_client:
                return
            self.client = None
            self._sessions_ended += 1
            self._session_initialized = False
            self._classic_primed = False
            self._classic_read_sent = False
            self._classic_read_pending = False
            self._classic_read_superseded = False
            self._classic_read_drained.set()
            self.receive_buffer = b""
            self.raw_receive_buffer = b""
            if client:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(client.disconnect(), timeout=5)
            if self.status_callback:
                self.status_callback(False)

    async def disconnect(self):
        """Disconnect from the Fluval while keeping this client reusable."""
        await self._async_disconnect(final=False)

    async def _async_disconnect(self, *, final: bool) -> None:
        """Disconnect and optionally prevent this client from being reused."""
        self._stopping = True
        self.ping_time = 0

        if self.ping_future:
            self.ping_future.cancel()

        if self.ping_task:
            self.ping_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, TimeoutError):
                await asyncio.wait_for(self.ping_task, timeout=3)
            self.ping_task = None

        if self.connect_task:
            self.connect_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, TimeoutError):
                await asyncio.wait_for(self.connect_task, timeout=3)
            self.connect_task = None

        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._safe_disconnect(), timeout=6)

        if not final:
            self._stopping = False

    async def stop(self):
        """Permanently stop background work during integration unload."""
        await self._async_disconnect(final=True)


def encrypt(data: bytearray) -> bytearray:
    """Encrypt a packet for sending to Fluval."""
    return protocol.encrypted_old_packet(data)


def decrypt(data: bytearray) -> bytearray:
    """Decrypt a packet that has been received by the Fluval."""
    return bytearray(encryption.decrypt(data))


def to_hex(data: bytes | bytearray) -> str:
    """Print a byte array as hex strings for debugging."""
    return " ".join(format(x, "02x") for x in data)
