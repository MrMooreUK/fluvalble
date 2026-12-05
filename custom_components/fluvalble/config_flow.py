"""Config flow for Fluval Aquarium LED integration."""

from __future__ import annotations

from ipaddress import IPv4Address
import logging
import re
from typing import Any, TYPE_CHECKING

import voluptuous as vol

from homeassistant.components import bluetooth
from homeassistant import config_entries

try:
    from homeassistant.config_entries import ConfigFlowResult
except ImportError:  # Home Assistant before 2024.4
    from homeassistant.data_entry_flow import FlowResult as ConfigFlowResult

if TYPE_CHECKING:
    from homeassistant.config_entries import OptionsFlow as OptionsFlowBase
else:
    try:
        from homeassistant.config_entries import OptionsFlowWithReload as OptionsFlowBase
    except ImportError:  # Home Assistant before 2025.8
        from homeassistant.config_entries import OptionsFlow as OptionsFlowBase
from homeassistant.const import CONF_MAC
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import format_mac

from .core import (
    CONFIG_ENTRY_VERSION,
    CONF_ACTIVE_TIME,
    CONF_CONNECTION_MODE,
    CONNECTION_AFTER_USE,
    CONNECTION_IDLE,
    CONNECTION_PERSISTENT,
    CONF_LAMP_PROFILE,
    CONF_PING_INTERVAL,
    CONF_RESTORE_PREVIOUS_MODE,
    DEFAULT_ACTIVE_TIME,
    DEFAULT_LAMP_PROFILE,
    DEFAULT_PING_INTERVAL,
    DEFAULT_RESTORE_PREVIOUS_MODE,
    DOMAIN,
    LAMP_PROFILE_AQUASKY,
    LAMP_PROFILE_AQUASKY3,
    LAMP_PROFILE_AUTO,
    LAMP_PROFILE_MARINE,
    LAMP_PROFILE_PLANT,
    LAMP_PROFILE_PLANT_PRO,
)
from .core.discovery import discovery_metadata, is_likely_fluval
from .core.products import product_from_id

_LOGGER = logging.getLogger(__name__)

# Bluetooth address filter expects uppercase with colons (e.g. AA:BB:CC:DD:EE:FF)
MAC_REGEX = re.compile(
    r"^([0-9A-Fa-f]{2}):([0-9A-Fa-f]{2}):([0-9A-Fa-f]{2}):([0-9A-Fa-f]{2}):([0-9A-Fa-f]{2}):([0-9A-Fa-f]{2})$"
)

MANUAL_ENTRY = "__manual__"
MQTT_ENTRY = "__local_mqtt__"
_INTERNAL_BROKER_HOSTS = frozenset({"core-mosquitto", "localhost", "127.0.0.1", "::1"})


def _mqtt_entry(hass: HomeAssistant) -> config_entries.ConfigEntry | None:
    return next((entry for entry in hass.config_entries.async_entries("mqtt") if not entry.disabled_by), None)


def _mqtt_configured(hass: HomeAssistant) -> bool:
    return _mqtt_entry(hass) is not None


def validate_active_time(value: Any) -> int:
    """Accept a bounded idle window so the app can reconnect."""
    try:
        active_time = int(value)
    except (TypeError, ValueError) as err:
        raise vol.Invalid("Active connection window must be an integer") from err

    if 30 <= active_time <= 600:
        return active_time
    raise vol.Invalid("Active connection window must be between 30 and 600 seconds")


OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_LAMP_PROFILE, default=DEFAULT_LAMP_PROFILE): vol.In(
            {
                LAMP_PROFILE_AUTO: "Auto-detect (APK product ID first)",
                LAMP_PROFILE_PLANT: "Plant 5-channel (Pink–Warm White)",
                LAMP_PROFILE_PLANT_PRO: "Current Plant 5-channel (Pink–Warm White)",
                LAMP_PROFILE_MARINE: "Marine/Reef 5-channel spectrum",
                LAMP_PROFILE_AQUASKY: "AquaSky 2.0 (4-channel RGBW)",
                LAMP_PROFILE_AQUASKY3: "AquaSky 3.0 / FACEBD (4-channel RGBW)",
            }
        ),
        vol.Optional(CONF_PING_INTERVAL, default=DEFAULT_PING_INTERVAL): vol.All(
            int,
            vol.Range(min=5, max=60),
        ),
        vol.Optional(CONF_CONNECTION_MODE, default=CONNECTION_IDLE): vol.In(
            {
                CONNECTION_IDLE: "Disconnect when idle",
                CONNECTION_AFTER_USE: "Disconnect after use",
                CONNECTION_PERSISTENT: "Keep connected",
            }
        ),
        vol.Optional(
            CONF_RESTORE_PREVIOUS_MODE,
            default=DEFAULT_RESTORE_PREVIOUS_MODE,
        ): bool,
    }
)


def normalize_mac(mac: str) -> str:
    """Normalize MAC to uppercase colon-separated for HA Bluetooth API.

    HA's habluetooth stack stores addresses in uppercase (e.g. AA:BB:CC:DD:EE:FF).
    The address filter in async_register_callback must match that format exactly.
    """
    mac = mac.strip().upper().replace("-", ":").replace(" ", "")
    if len(mac) == 12 and mac.isalnum():
        return ":".join(mac[i : i + 2] for i in range(0, 12, 2))
    if MAC_REGEX.match(mac):
        return mac.upper()
    return mac


def _format_bluetooth_mac(mac: str) -> str:
    """Normalize MAC with HA's helper, falling back to local normalization."""
    try:
        return format_mac(mac)
    except (TypeError, ValueError):
        return normalize_mac(mac)


def unique_id_from_mac(mac: str) -> str:
    """Stable config-entry unique_id for a MAC (always lowercase via format_mac).

    Discovery uses format_mac (lowercase). Manual setup used to store uppercase
    unique_ids, so HA treated the same lamp as a new discovery prompt.
    """
    return _format_bluetooth_mac(mac).lower()


def _is_likely_fluval(info: bluetooth.BluetoothServiceInfoBleak) -> bool:
    """True only for Fluval LED advertisements (strict — avoids discovery spam)."""
    try:
        adv = info.advertisement if info else None
        name = (adv.local_name if adv else None) or getattr(info, "name", None) or ""
        return is_likely_fluval(name, adv)
    except Exception:  # noqa: BLE001
        return False


def _device_display_name(
    service_info: bluetooth.BluetoothServiceInfoBleak | None,
    *,
    is_fluval: bool = False,
) -> str:
    """Build a clear display name so Fluval lights are easy to find in the list."""
    if service_info is None:
        return "Unknown device"
    try:
        adv = service_info.advertisement
        name = ((adv.local_name if adv else None) or getattr(service_info, "name", None) or "").strip()
        address = getattr(service_info, "address", "") or ""
    except Exception:  # noqa: BLE001
        return "Unknown device"
    if not name or name.lower() == "unknown":
        name = "Fluval LED" if is_fluval else "Unknown device"
    return f"{name} ({address})"


async def _get_discovered_devices(
    hass: HomeAssistant,
) -> list[bluetooth.BluetoothServiceInfoBleak]:
    """Return advertisements with an APK-supported Fluval light product ID."""
    try:
        get_discovered = getattr(bluetooth, "async_discovered_service_info", None)
        if not get_discovered:
            return []
        all_devices = get_discovered(hass, connectable=True)
    except Exception:  # noqa: BLE001
        return []
    # The manifest's names and service UUIDs only wake the config flow. Apply
    # the APK's product-ID gate before showing any device to the user.
    return [info for info in all_devices if _is_likely_fluval(info)]


async def validate_input(hass: HomeAssistant, data: dict[str, Any], ble_name: str = "") -> dict[str, Any]:
    """Validate the user input and return cleaned config data."""
    mac = normalize_mac(data[CONF_MAC])
    if not MAC_REGEX.match(mac):
        raise InvalidFormat
    title = ble_name.strip() or f"Fluval {mac}"
    config_data = {CONF_MAC: mac}

    service_info = bluetooth.async_last_service_info(hass, mac, connectable=True)
    if service_info is None:
        service_info = bluetooth.async_last_service_info(hass, mac)
    if service_info is not None:
        title = ble_name.strip() or service_info.name or title
        config_data.update(
            discovery_metadata(
                service_info.name or ble_name,
                service_info.advertisement,
            )
        )

    return {"title": title, "data": config_data}


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):  # type: ignore[call-arg]
    """Handle a config flow for Fluval Aquarium LED."""

    VERSION = CONFIG_ENTRY_VERSION

    def __init__(self) -> None:
        super().__init__()
        self._discovered_devices: list[bluetooth.BluetoothServiceInfoBleak] = []
        self._bluetooth_discovery_info: bluetooth.BluetoothServiceInfoBleak | None = None

    # ------------------------------------------------------------------
    # Bluetooth auto-discovery (triggered by manifest.json bluetooth key)
    # ------------------------------------------------------------------

    def _mac_already_configured(self, mac: str) -> bool:
        """True if any entry already owns this MAC (case-insensitive)."""
        target = unique_id_from_mac(mac)
        for entry in self._async_current_entries():
            for candidate in (entry.unique_id, entry.data.get(CONF_MAC)):
                if candidate and unique_id_from_mac(str(candidate)) == target:
                    return True
        return False

    async def async_step_bluetooth(self, discovery_info: bluetooth.BluetoothServiceInfoBleak) -> ConfigFlowResult:
        """Handle Bluetooth auto-discovery when a Fluval light is seen."""
        mac = unique_id_from_mac(discovery_info.address)
        await self.async_set_unique_id(mac)
        self._abort_if_unique_id_configured()
        # Legacy entries stored uppercase unique_ids; still treat as configured.
        if self._mac_already_configured(mac):
            return self.async_abort(reason="already_configured")

        # Secondary filter after manifest matchers. The APK accepts lights by
        # product ID, not by a brand-looking name or a shared service UUID.
        adv = discovery_info.advertisement
        local_name = (adv.local_name if adv else None) or discovery_info.name
        if not is_likely_fluval(local_name, adv):
            return self.async_abort(reason="not_fluval")

        self._bluetooth_discovery_info = discovery_info
        name = _device_display_name(discovery_info, is_fluval=True)
        self.context["title_placeholders"] = {"name": name}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Confirm adding a device found via Bluetooth auto-discovery."""
        errors: dict[str, str] = {}
        if user_input is not None and self._bluetooth_discovery_info is not None:
            discovery = self._bluetooth_discovery_info
            mac = _format_bluetooth_mac(discovery.address)
            ble_name = (
                (discovery.advertisement.local_name if discovery.advertisement else None)
                or getattr(discovery, "name", None)
                or ""
            )
            try:
                info = await validate_input(self.hass, {CONF_MAC: mac}, ble_name=ble_name)
            except InvalidFormat:
                errors["base"] = "invalid_format"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected exception during Bluetooth confirm")
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(title=info["title"], data=info["data"])

        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={
                "name": self.context.get("title_placeholders", {}).get("name", "Fluval LED"),
            },
            errors=errors,
        )

    # ------------------------------------------------------------------
    # Manual config flow (initiated by user from Integrations page)
    # ------------------------------------------------------------------

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle the initial step: pick from discovered devices or enter MAC manually."""
        configured = {entry.data.get(CONF_MAC) for entry in self._async_current_entries() if entry.data.get(CONF_MAC)}
        configured_normalized = {normalize_mac(m) for m in configured if m}

        errors: dict[str, str] = {}
        if user_input is not None:
            selected = user_input.get(CONF_MAC)
            if selected == MANUAL_ENTRY:
                return await self.async_step_manual()
            if selected == MQTT_ENTRY and _mqtt_configured(self.hass):
                return await self.async_step_local_mqtt()
            if not isinstance(selected, str):
                errors["base"] = "invalid_format"
                selected = ""
            mac = normalize_mac(selected)
            if MAC_REGEX.match(mac):
                await self.async_set_unique_id(unique_id_from_mac(mac))
                self._abort_if_unique_id_configured()
                if self._mac_already_configured(mac):
                    return self.async_abort(reason="already_configured")
                try:
                    info = await validate_input(self.hass, {CONF_MAC: mac})
                except InvalidFormat:
                    errors["base"] = "invalid_format"
                except Exception:  # pylint: disable=broad-except
                    _LOGGER.exception("Unexpected exception")
                    errors["base"] = "unknown"
                else:
                    return self.async_create_entry(title=info["title"], data=info["data"])

        self._discovered_devices = await _get_discovered_devices(self.hass)
        options = self._device_options(configured_normalized)
        if len(options) <= 1:
            return await self.async_step_manual()
        schema = vol.Schema({vol.Required(CONF_MAC): vol.In(options)})
        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
            description_placeholders={"count": str(len([o for o in options if o not in (MANUAL_ENTRY, MQTT_ENTRY)]))},
        )

    def _device_options(self, configured_normalized: set[str]) -> dict[str, str]:
        """Build dropdown options: value -> label. Exclude already configured."""
        options: dict[str, str] = {}
        for info in self._discovered_devices:
            mac = normalize_mac(info.address)
            if mac in configured_normalized:
                continue
            options[mac] = _device_display_name(info, is_fluval=True)
        options[MANUAL_ENTRY] = "My device isn't in the list — enter MAC address manually"
        if _mqtt_configured(self.hass):
            options[MQTT_ENTRY] = "AquaSky 3 — native local Wi-Fi (experimental)"
        return options

    async def async_step_local_mqtt(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Add product 532 already provisioned to HA's local MQTT broker."""
        from homeassistant.components import mqtt

        errors = {}
        if user_input is not None:
            mac = normalize_mac(user_input.get("wifi_mac", ""))
            ble_mac = normalize_mac(user_input.get(CONF_MAC, ""))
            if not MAC_REGEX.fullmatch(mac) or not MAC_REGEX.fullmatch(ble_mac):
                errors["base"] = "invalid_format"
            elif not await mqtt.async_wait_for_mqtt_client(self.hass):
                errors["base"] = "mqtt_required"
            else:
                await self.async_set_unique_id(unique_id_from_mac(ble_mac))
                self._abort_if_unique_id_configured()
                if self._mac_already_configured(ble_mac):
                    return self.async_abort(reason="already_configured")
                return self.async_create_entry(
                    title=user_input.get("name") or "AquaSky 3",
                    data={
                        "transport": "local_mqtt",
                        "wifi_mac": mac,
                        CONF_MAC: ble_mac,
                        "product_id": 532,
                    },
                )
        return self.async_show_form(
            step_id="local_mqtt",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required("wifi_mac"): str,
                    vol.Required(CONF_MAC): str,
                    vol.Optional("name", default="AquaSky 3"): str,
                }
            ),
        )

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle manual MAC address entry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            mac = normalize_mac(user_input[CONF_MAC])
            if not MAC_REGEX.match(mac):
                errors["base"] = "invalid_format"
            else:
                await self.async_set_unique_id(unique_id_from_mac(mac))
                self._abort_if_unique_id_configured()
                if self._mac_already_configured(mac):
                    return self.async_abort(reason="already_configured")
                try:
                    info = await validate_input(self.hass, {**user_input, CONF_MAC: mac})
                except InvalidFormat:
                    errors["base"] = "invalid_format"
                except Exception:  # pylint: disable=broad-except
                    _LOGGER.exception("Unexpected exception")
                    errors["base"] = "unknown"
                else:
                    return self.async_create_entry(title=info["title"], data=info["data"])

        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema({vol.Required(CONF_MAC): str}),
            errors=errors,
            description_placeholders={"mac_example": "AA:BB:CC:DD:EE:FF"},
        )

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return the options flow handler."""
        if hasattr(config_entries, "OptionsFlowWithReload"):
            return OptionsFlowHandler()
        return OptionsFlowHandler(config_entry)


class OptionsFlowHandler(OptionsFlowBase):
    """Handle options and let Home Assistant reload the config entry once."""

    def __init__(self, legacy_config_entry: config_entries.ConfigEntry | None = None) -> None:
        super().__init__()
        self._legacy_config_entry = legacy_config_entry

    def _config_entry(self) -> config_entries.ConfigEntry:
        """Return the entry on both legacy and current options-flow APIs."""
        if self._legacy_config_entry is not None:
            return self._legacy_config_entry
        return self.config_entry

    async def _async_save_connection_mode(
        self, user_input: dict[str, Any], *, explicit_ble: bool = False
    ) -> ConfigFlowResult:
        """Save the selected policy; only idle mode needs a duration form."""
        options = {**self._config_entry().options, **user_input}
        if explicit_ble:
            options["transport"] = "bluetooth"
        elif "transport" not in self._config_entry().options:
            options.pop("transport", None)
        else:
            options["transport"] = self._config_entry().options["transport"]
        if options[CONF_CONNECTION_MODE] != CONNECTION_IDLE:
            return self.async_create_entry(title="", data=options)
        self._idle_options = options
        return await self.async_step_idle_window()

    def _show_ble_options(
        self, step_id: str, suggestions: dict[str, Any], errors: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """Display the detected model; allow a profile override only as a fallback."""
        product_id = self._config_entry().data.get("product_id")
        product = product_from_id(product_id)
        schema = OPTIONS_SCHEMA
        model = "Not identified"
        if product is not None:
            model = product.model or f"Fluval (product ID {product_id})"
            schema = vol.Schema({key: val for key, val in schema.schema.items() if key != CONF_LAMP_PROFILE})
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, suggestions),
            description_placeholders={"detected_model": model},
            errors=errors or {},
        )

    async def async_step_idle_window(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set the timeout for the idle policy."""
        errors = {}
        if user_input is not None:
            try:
                duration = validate_active_time(user_input[CONF_ACTIVE_TIME])
            except vol.Invalid:
                errors[CONF_ACTIVE_TIME] = "invalid_active_time"
            else:
                return self.async_create_entry(title="", data={**self._idle_options, CONF_ACTIVE_TIME: duration})
        duration = self._idle_options.get(CONF_ACTIVE_TIME, DEFAULT_ACTIVE_TIME)
        schema = vol.Schema(
            {
                vol.Required(CONF_ACTIVE_TIME, default=duration or DEFAULT_ACTIVE_TIME): vol.All(
                    int, vol.Range(min=30, max=600)
                )
            }
        )
        return self.async_show_form(step_id="idle_window", data_schema=schema, errors=errors)

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show and handle the options form."""
        entry = self._config_entry()
        if entry.data.get("product_id") == 532 and _mqtt_configured(self.hass):
            return await self.async_step_connection(user_input)
        if user_input is not None:
            if CONF_CONNECTION_MODE in user_input:
                return await self._async_save_connection_mode(user_input)
            try:
                validate_active_time(user_input[CONF_ACTIVE_TIME])
            except vol.Invalid:
                return self._show_ble_options("init", user_input, {CONF_ACTIVE_TIME: "invalid_active_time"})
            options = {**entry.options, **{key: value for key, value in user_input.items() if key != "transport"}}
            return self.async_create_entry(title="", data=options)

        return self._show_ble_options("init", entry.options)

    async def async_step_connection(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Select transport without replacing the config entry or entity IDs."""
        entry = self._config_entry()
        if user_input is not None:
            if user_input["transport"] == "local_mqtt":
                return await self.async_step_mqtt_options()
            if user_input["transport"] == "provision_wifi":
                return await self.async_step_provision_wifi()
            if user_input["transport"] == "bluetooth":
                return await self.async_step_bluetooth_options()
        return self.async_show_form(
            step_id="connection",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "transport", default=entry.options.get("transport", entry.data.get("transport", "bluetooth"))
                    ): vol.In(
                        {
                            "bluetooth": "Bluetooth",
                            "local_mqtt": "Local Wi-Fi (MQTT, experimental)",
                            "provision_wifi": "Set up Local Wi-Fi over Bluetooth",
                        }
                    ),
                }
            ),
        )

    async def async_step_provision_wifi(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Provision explicitly; never persist submitted passwords."""
        from homeassistant.components import mqtt
        from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
        from homeassistant.util import dt as dt_util

        from . import entry_runtime_data
        from .core.mqtt_provisioning import broker_frame, InvalidProvisioningField, wifi_frame
        from .wifi_setup import provision

        entry = self._config_entry()
        mqtt_entry = _mqtt_entry(self.hass)
        broker_data = mqtt_entry.data if mqtt_entry is not None else {}
        broker_host = broker_data.get("broker", "")
        internal_broker = broker_host.casefold() in _INTERNAL_BROKER_HOSTS
        if internal_broker:
            from homeassistant.components import network

            # The fixture cannot resolve HA-internal names or use IPv6 literals
            # in its colon-delimited provisioning format.
            broker_host = ""
            try:
                address = IPv4Address(await network.async_get_source_ip(self.hass))
            except (HomeAssistantError, ValueError, OSError):
                pass
            else:
                if not (address.is_loopback or address.is_unspecified or address.is_link_local):
                    broker_host = str(address)
        errors = {}
        if user_input is not None:
            runtime = entry_runtime_data(self.hass, entry)
            device = runtime.device if runtime else None
            if not user_input.get("confirm"):
                errors["base"] = "wifi_confirmation_required"
            elif device is None or entry.options.get("transport", entry.data.get("transport")) == "local_mqtt":
                errors["base"] = "wifi_bluetooth_required"
            elif mqtt_entry is None or not await mqtt.async_wait_for_mqtt_client(self.hass):
                errors["base"] = "mqtt_required"
            elif (
                (broker_host or internal_broker)
                and user_input["broker_host"].strip().casefold() != broker_host.casefold()
                and not user_input.get("confirm_broker_host")
            ):
                errors["base"] = "wifi_broker_host_mismatch"
            else:
                try:
                    offset = dt_util.now().utcoffset()
                    wifi = wifi_frame(
                        user_input["ssid"],
                        user_input["wifi_password"],
                        int(offset.total_seconds() // 60) if offset else 0,
                    )
                    broker = broker_frame(
                        user_input["broker_host"].strip(),
                        user_input["broker_port"],
                        "fluval-" + normalize_mac(entry.data[CONF_MAC]).replace(":", "").lower(),
                        user_input["broker_user"],
                        user_input["broker_password"],
                    )
                    mac = await provision(self.hass, device, wifi, broker)
                except InvalidProvisioningField:
                    errors["base"] = "wifi_invalid_characters"
                except Exception as err:
                    # Never echo submitted credentials or transport exception detail.
                    _LOGGER.warning("Local Wi-Fi provisioning failed: %s", type(err).__name__)
                    errors["base"] = "wifi_setup_failed"
                else:
                    return self.async_create_entry(
                        title="", data={**entry.options, "wifi_mac": mac, "transport": "local_mqtt"}
                    )

        password = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
        return self.async_show_form(
            step_id="provision_wifi",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required("ssid"): str,
                    vol.Optional("wifi_password", default=""): password,
                    vol.Required("broker_host", default=user_input["broker_host"] if user_input else broker_host): str,
                    vol.Required("broker_port", default=1883): vol.All(int, vol.Range(min=1, max=65535)),
                    vol.Optional("broker_user", default=""): str,
                    vol.Optional("broker_password", default=""): password,
                    vol.Optional("confirm_broker_host", default=False): bool,
                    vol.Required("confirm", default=False): bool,
                }
            ),
        )

    async def async_step_mqtt_options(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        from homeassistant.components import mqtt

        entry = self._config_entry()
        schema = vol.Schema(
            {
                vol.Required("wifi_mac", default=entry.options.get("wifi_mac", entry.data.get("wifi_mac", ""))): str,
                vol.Optional(
                    CONF_RESTORE_PREVIOUS_MODE, default=entry.options.get(CONF_RESTORE_PREVIOUS_MODE, False)
                ): bool,
            }
        )
        errors = {}
        if user_input is not None:
            wifi_mac = normalize_mac(user_input.get("wifi_mac", ""))
            if not MAC_REGEX.fullmatch(wifi_mac):
                errors["base"] = "invalid_format"
            elif not await mqtt.async_wait_for_mqtt_client(self.hass):
                errors["base"] = "mqtt_required"
            else:
                return self.async_create_entry(
                    title="", data={**entry.options, **user_input, "wifi_mac": wifi_mac, "transport": "local_mqtt"}
                )
        return self.async_show_form(step_id="mqtt_options", data_schema=schema, errors=errors)

    async def async_step_bluetooth_options(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            if CONF_CONNECTION_MODE in user_input:
                return await self._async_save_connection_mode(user_input, explicit_ble=True)
            try:
                validate_active_time(user_input[CONF_ACTIVE_TIME])
            except vol.Invalid:
                errors[CONF_ACTIVE_TIME] = "invalid_active_time"
            else:
                return self.async_create_entry(
                    title="", data={**self._config_entry().options, **user_input, "transport": "bluetooth"}
                )
        return self._show_ble_options("bluetooth_options", user_input or self._config_entry().options, errors)


class InvalidFormat(HomeAssistantError):
    """Error to indicate the MAC address format is invalid."""
