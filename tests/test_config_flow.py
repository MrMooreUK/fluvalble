"""
Tests for config flow helpers — MAC normalisation, validation, and title generation.

All HA stubs are registered by conftest.py before this module loads.
"""

import asyncio
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol

from homeassistant import config_entries

# conftest.py registers all stubs before collection; just ensure path is set.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from custom_components.fluvalble.config_flow import (
    ConfigFlow,
    OPTIONS_SCHEMA,
    OptionsFlowHandler,
    normalize_mac,
    unique_id_from_mac,
    validate_active_time,
    MAC_REGEX,
)
from custom_components.fluvalble.core import (
    CONF_RESTORE_PREVIOUS_MODE,
    DEFAULT_RESTORE_PREVIOUS_MODE,
)
from custom_components.fluvalble.core.discovery import is_likely_fluval
from custom_components.fluvalble.core.products import PRODUCTS


def test_restore_previous_mode_option_defaults_off():
    assert CONF_RESTORE_PREVIOUS_MODE in OPTIONS_SCHEMA.schema
    assert DEFAULT_RESTORE_PREVIOUS_MODE is False


def test_config_flow_keeps_the_released_version_two_schema():
    """Do not strand entries created by the earlier version-two build."""
    assert ConfigFlow.VERSION == 2


def test_version_one_config_entry_migrates_without_changing_user_data():
    """Upstream version-one entries advance without rewriting their settings."""
    from custom_components.fluvalble import async_migrate_entry

    entry = config_entries.ConfigEntry(
        data={"mac": "AA:BB:CC:DD:EE:FF"},
        options={"lamp_profile": "plant", "active_time": 120},
        version=1,
    )
    hass = MagicMock()

    assert asyncio.run(async_migrate_entry(hass, entry)) is True
    hass.config_entries.async_update_entry.assert_called_once_with(entry, version=2)
    assert entry.data == {"mac": "AA:BB:CC:DD:EE:FF"}
    assert entry.options == {"lamp_profile": "plant", "active_time": 120}


def test_legacy_migration_uses_mutable_entry_version():
    from custom_components.fluvalble import async_migrate_entry

    class LegacyManager:
        def async_update_entry(self, entry, *, data=None, options=None):
            raise AssertionError("No data/options need updating")

    entry = config_entries.ConfigEntry(version=1, data={"mac": "AA:BB:CC:DD:EE:FF"}, options={"active_time": 0})
    hass = MagicMock()
    hass.config_entries = LegacyManager()
    assert asyncio.run(async_migrate_entry(hass, entry))
    assert entry.version == 2
    assert entry.data == {"mac": "AA:BB:CC:DD:EE:FF"}
    assert entry.options == {"active_time": 0}


def test_current_config_entry_version_is_accepted_without_rewrite():
    """A version-two entry is already current and requires no mutation."""
    from custom_components.fluvalble import async_migrate_entry

    entry = config_entries.ConfigEntry(version=2)
    hass = MagicMock()

    assert asyncio.run(async_migrate_entry(hass, entry)) is True
    hass.config_entries.async_update_entry.assert_not_called()


def test_options_flow_uses_home_assistant_reload_helper():
    """Options changes rely on HA's single automatic reload path."""
    assert issubclass(OptionsFlowHandler, config_entries.OptionsFlowWithReload)


def test_options_flow_uses_saved_values_as_suggestions():
    """Stored options are supplied through HA's suggested-value helper."""
    options = {
        "lamp_profile": "plant",
        "ping_interval": 15,
        "active_time": 0,
        "restore_previous_mode": True,
    }
    flow = OptionsFlowHandler()
    flow.config_entry.options = options
    suggested_schema = object()
    flow.add_suggested_values_to_schema = MagicMock(return_value=suggested_schema)
    flow.async_show_form = MagicMock(return_value={"type": "form"})

    result = asyncio.run(flow.async_step_init())

    assert result == {"type": "form"}
    flow.add_suggested_values_to_schema.assert_called_once()
    assert flow.add_suggested_values_to_schema.call_args.args[1] is options
    flow.async_show_form.assert_called_once_with(
        step_id="init",
        data_schema=suggested_schema,
        description_placeholders={"detected_model": "Not identified"},
        errors={},
    )


def test_options_flow_submission_is_owned_by_reload_helper():
    """The handler only creates options; its HA base class owns the reload."""
    flow = OptionsFlowHandler()
    flow.async_create_entry = MagicMock(return_value={"type": "create_entry"})
    submitted = {
        "lamp_profile": "auto",
        "ping_interval": 10,
        "active_time": 120,
        "restore_previous_mode": False,
    }

    result = asyncio.run(flow.async_step_init(submitted))

    assert result == {"type": "create_entry"}
    flow.async_create_entry.assert_called_once_with(title="", data=submitted)


def test_options_flow_rejects_connection_windows_between_one_and_twenty_nine():
    """The serializable numeric schema retains the documented validation gap."""
    flow = OptionsFlowHandler()
    suggested_schema = object()
    flow.add_suggested_values_to_schema = MagicMock(return_value=suggested_schema)
    flow.async_show_form = MagicMock(return_value={"type": "form"})
    submitted = {
        "lamp_profile": "auto",
        "ping_interval": 10,
        "active_time": 1,
        "restore_previous_mode": False,
    }

    result = asyncio.run(flow.async_step_init(submitted))

    assert result == {"type": "form"}
    flow.async_show_form.assert_called_once_with(
        step_id="init",
        data_schema=suggested_schema,
        description_placeholders={"detected_model": "Not identified"},
        errors={"active_time": "invalid_active_time"},
    )


@pytest.mark.parametrize("step", ["init", "bluetooth_options"])
@pytest.mark.parametrize("product_id", [*PRODUCTS, None, 999999])
def test_ble_options_show_identity_without_a_profile_override(step, product_id):
    flow = OptionsFlowHandler(config_entries.ConfigEntry(data={"product_id": product_id}))
    flow.hass = MagicMock()
    flow.async_show_form = MagicMock()
    flow.add_suggested_values_to_schema = MagicMock(side_effect=lambda schema, _: schema)
    with patch("custom_components.fluvalble.config_flow._mqtt_configured", return_value=False):
        asyncio.run(getattr(flow, f"async_step_{step}")())

    form = flow.async_show_form.call_args.kwargs
    assert "connection_mode" in form["data_schema"].schema
    product = PRODUCTS.get(product_id)
    assert "lamp_profile" not in form["data_schema"].schema
    assert form["description_placeholders"] == {
        "detected_model": (product.model or f"Fluval (product ID {product_id})") if product else "Not identified"
    }


@pytest.mark.parametrize("filename", ["strings.json", "translations/en.json"])
def test_ble_options_have_human_readable_labels(filename):
    path = Path(__file__).resolve().parents[1] / "custom_components" / "fluvalble" / filename
    steps = json.loads(path.read_text(encoding="utf-8"))["options"]["step"]
    for step in ("init", "bluetooth_options"):
        assert steps[step]["data"]["connection_mode"] == "Bluetooth connection mode"
        assert "lamp_profile" not in steps[step]["data"]
        assert "{detected_model}" in steps[step]["description"]


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [None, {}, {12592: b"ff"}, {12592: b"48"}])
async def test_manual_ble_setup_requires_catalogued_advertisement(payload):
    flow = ConfigFlow()
    flow.hass = MagicMock()
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    flow._mac_already_configured = MagicMock(return_value=False)
    flow.async_create_entry = MagicMock()
    flow.async_show_form = MagicMock()
    info = None
    if payload is not None:
        info = SimpleNamespace(
            name="Fluval",
            advertisement=SimpleNamespace(service_uuids=[], service_data={}, manufacturer_data=payload),
        )
    with patch("custom_components.fluvalble.config_flow.bluetooth.async_last_service_info", return_value=info):
        await flow.async_step_manual({"mac": "AA:BB:CC:DD:EE:FF"})
    if payload == {12592: b"48"}:
        assert flow.async_create_entry.call_args.kwargs["data"]["product_id"] == 328
    else:
        flow.async_create_entry.assert_not_called()
        assert flow.async_show_form.call_args.kwargs["errors"] == {"base": "unverified_fixture"}


class TestActiveTimeSchema:
    @pytest.mark.parametrize("value", [30, 120, 600])
    def test_accepts_bounded_idle_window(self, value):
        assert validate_active_time(value) == value

    @pytest.mark.parametrize("value", [-1, 0, 1, 29, 601])
    def test_rejects_churn_prone_or_out_of_range_values(self, value):
        with pytest.raises(vol.Invalid):
            validate_active_time(value)


@pytest.mark.parametrize("mode", ["idle", "after_use", "persistent"])
def test_connection_mode_only_asks_for_an_idle_timeout_in_idle_mode(mode):
    flow = OptionsFlowHandler()
    flow.config_entry.options = {"active_time": 180}
    flow.async_show_form = MagicMock(return_value={"type": "form"})
    flow.async_create_entry = MagicMock(return_value={"type": "create_entry"})

    result = asyncio.run(flow.async_step_init({"connection_mode": mode}))

    if mode == "idle":
        assert result == {"type": "form"}
        assert flow.async_show_form.call_args.kwargs["step_id"] == "idle_window"
        flow.async_create_entry.assert_not_called()
        asyncio.run(flow.async_step_idle_window({"active_time": 90}))
    else:
        assert result == {"type": "create_entry"}
        flow.async_show_form.assert_not_called()
    flow.async_create_entry.assert_called_once_with(
        title="", data={"connection_mode": mode, "active_time": 90 if mode == "idle" else 180}
    )


class TestNormalizeMac:
    def test_already_normalized(self):
        assert normalize_mac("AA:BB:CC:DD:EE:FF") == "AA:BB:CC:DD:EE:FF"

    def test_lowercase(self):
        assert normalize_mac("aa:bb:cc:dd:ee:ff") == "AA:BB:CC:DD:EE:FF"

    def test_hyphens(self):
        assert normalize_mac("AA-BB-CC-DD-EE-FF") == "AA:BB:CC:DD:EE:FF"

    def test_no_separator_12_chars(self):
        assert normalize_mac("AABBCCDDEEFF") == "AA:BB:CC:DD:EE:FF"

    def test_spaces_stripped(self):
        assert normalize_mac("  AA:BB:CC:DD:EE:FF  ") == "AA:BB:CC:DD:EE:FF"

    def test_mixed_case_hyphens(self):
        assert normalize_mac("aa-BB-cc-DD-ee-FF") == "AA:BB:CC:DD:EE:FF"


class TestUniqueIdFromMac:
    def test_lowercase_stable(self):
        assert unique_id_from_mac("B8:80:4F:3D:67:C0") == "b8:80:4f:3d:67:c0"

    def test_matches_discovery_style(self):
        assert unique_id_from_mac("b8:80:4f:3d:67:c0") == unique_id_from_mac("B8:80:4F:3D:67:C0")


class TestMacRegex:
    @pytest.mark.parametrize(
        "mac",
        [
            "AA:BB:CC:DD:EE:FF",
            "00:11:22:33:44:55",
            "AB:CD:EF:01:23:45",
        ],
    )
    def test_valid_macs(self, mac):
        assert MAC_REGEX.match(mac)

    @pytest.mark.parametrize(
        "mac",
        [
            "AA:BB:CC:DD:EE",  # too short
            "AA:BB:CC:DD:EE:FF:00",  # too long
            "AABBCCDDEEFF",  # no colons
            "ZZ:BB:CC:DD:EE:FF",  # invalid hex
            "",  # empty
        ],
    )
    def test_invalid_macs(self, mac):
        assert not MAC_REGEX.match(mac)


class TestValidateInput:
    """validate_input is async so we test normalize + regex path inline."""

    def test_invalid_mac_raises_invalid_format(self):
        mac = normalize_mac("not-a-mac")
        assert not MAC_REGEX.match(mac)  # would trigger InvalidFormat in validate_input

    def test_valid_mac_passes(self):
        mac = normalize_mac("AA:BB:CC:DD:EE:FF")
        assert MAC_REGEX.match(mac)

    def test_ble_name_used_as_title(self):
        """Title should be BLE name when provided, else 'Fluval {mac}'."""
        mac = "AA:BB:CC:DD:EE:FF"
        ble_name = "Fluval Plant 3.0"
        title = ble_name.strip() or f"Fluval {mac}"
        assert title == "Fluval Plant 3.0"

    def test_fallback_title_when_no_ble_name(self):
        mac = "AA:BB:CC:DD:EE:FF"
        ble_name = ""
        title = ble_name.strip() or f"Fluval {mac}"
        assert title == "Fluval AA:BB:CC:DD:EE:FF"


_FEEDER = bytes(8) + b"\x01\xdc"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "manufacturer_data,accepted",
    [
        ({65535: bytes(8) + b"\x02\x14"}, True),  # layout of the other current lights
        ({0x1234: bytes(11) + b"\x02\x14"}, True),  # manufacturer block at raw offset 3, any company
        ({65535: _FEEDER}, False),
    ],
)
async def test_532_is_accepted_by_discovery_and_by_typed_address(manufacturer_data, accepted):
    advertisement = SimpleNamespace(
        local_name="",
        service_uuids=["facebd00-0000-1000-8000-00805f9b34fb"],
        service_data={},
        manufacturer_data=manufacturer_data,
    )
    info = SimpleNamespace(name="", address="AA:BB:CC:DD:EE:FF", advertisement=advertisement)
    assert is_likely_fluval("", advertisement) is accepted
    flow = ConfigFlow()
    flow.hass = MagicMock()
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    flow._mac_already_configured = MagicMock(return_value=False)
    flow.async_create_entry = MagicMock()
    flow.async_show_form = MagicMock()
    with patch("custom_components.fluvalble.config_flow.bluetooth.async_last_service_info", return_value=info):
        await flow.async_step_manual({"mac": info.address})
    if accepted:
        assert flow.async_create_entry.call_args.kwargs["data"]["product_id"] == 532
    else:
        flow.async_create_entry.assert_not_called()
