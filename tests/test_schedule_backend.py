"""Tests for light actions and fixture-owned schedule readback."""

import asyncio
import inspect
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import voluptuous as vol
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from custom_components.fluvalble import (
    DOMAIN,
    FluvalRuntimeData,
    SERVICE_RECALL_MANUAL_PRESET,
    SERVICE_SAVE_MANUAL_PRESET,
    SERVICE_SET_CHANNELS,
    _register_services,
    async_unload_entry,
    _validate_manual_preset_slot,
    _native_schedule_readback,
    _normalize_effect_schedule,
    _async_schedule_payload,
)
from custom_components.fluvalble.core import protocol
from custom_components.fluvalble.core.device import Device
from custom_components.fluvalble.core.schedule_colours import (
    EFFECT_WEEKDAYS,
    editor_schedule,
    replace_schedule_colours,
    whole_schedule,
)
from custom_components.fluvalble.schedule_editor import async_save_schedule
from custom_components.fluvalble.schedule_library import factory_schedules


class _FakeHass:
    def __init__(self, device=None):
        runtime = FluvalRuntimeData(device=device)
        self.data = {DOMAIN: {"entry_1": runtime}}
        self.services = _FakeServices()


class _FakeServices:
    def __init__(self):
        self.handlers = {}
        self.schemas = {}

    def async_register(self, domain, service, handler, schema=None):
        self.handlers[(domain, service)] = handler
        self.schemas[(domain, service)] = schema


def _make_device(*, product_id=None):
    config_data = {
        "mac": "AA:BB:CC:DD:EE:FF",
        "model": "AquaSky Bluetooth LED",
    }
    if product_id is not None:
        config_data["product_id"] = product_id
    device = Device(
        "AquaSky3.0_Test",
        config_data=config_data,
    )
    device.connected = True
    return device


@pytest.mark.parametrize("slot", [1, 2, 3, 4])
def test_manual_preset_slot_validator_accepts_p1_through_p4(slot):
    assert _validate_manual_preset_slot(slot) == slot


@pytest.mark.parametrize("slot", [0, 5, True, "1"])
def test_manual_preset_slot_validator_rejects_other_values(slot):
    with pytest.raises(vol.Invalid, match="integer from 1 to 4"):
        _validate_manual_preset_slot(slot)


def test_manual_preset_services_dispatch_to_selected_device():
    asyncio.run(_async_test_manual_preset_services_dispatch_to_selected_device())


def test_set_channels_service_reports_ble_write_failure():
    asyncio.run(_async_test_set_channels_service_reports_ble_write_failure())


async def _async_test_set_channels_service_reports_ble_write_failure():
    from homeassistant.exceptions import HomeAssistantError

    device = _make_device()
    device.async_set_channels = AsyncMock(return_value=False)
    device.diagnostics["last_error"] = "BLE write failed"
    hass = _FakeHass(device)
    _register_services(hass)

    with pytest.raises(HomeAssistantError, match="BLE write failed") as raised:
        await hass.services.handlers[(DOMAIN, SERVICE_SET_CHANNELS)](
            SimpleNamespace(
                data={
                    "entry_id": "entry_1",
                    "channel_1": 50,
                    "transition": 0,
                    "step_seconds": 0.1,
                }
            )
        )

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "command_failed"
    assert raised.value.translation_placeholders == {"error": "BLE write failed"}
    device.async_set_channels.assert_awaited_once_with(
        {"channel_1": 50},
        transition=0,
        step_seconds=0.1,
    )


def test_set_channels_retains_hidden_positional_aliases_for_saved_automations():
    async def run():
        device = _make_device()
        device.async_set_channels = AsyncMock(return_value=True)
        hass = _FakeHass(device)
        _register_services(hass)

        await hass.services.handlers[(DOMAIN, SERVICE_SET_CHANNELS)](
            SimpleNamespace(
                data={
                    "entry_id": "entry_1",
                    "red": 10,
                    "green": 20,
                    "blue": 30,
                    "white": 40,
                    "transition": 0,
                    "step_seconds": 30,
                }
            )
        )

        device.async_set_channels.assert_awaited_once_with(
            {"channel_1": 10, "channel_2": 20, "channel_3": 30, "channel_4": 40},
            transition=0,
            step_seconds=30,
        )

    asyncio.run(run())


async def _async_test_manual_preset_services_dispatch_to_selected_device():
    from homeassistant.exceptions import HomeAssistantError

    device = _make_device()
    device.async_recall_manual_preset = AsyncMock(return_value=True)
    device.async_save_manual_preset = AsyncMock(return_value=True)
    hass = _FakeHass(device)
    _register_services(hass)

    await hass.services.handlers[(DOMAIN, SERVICE_RECALL_MANUAL_PRESET)](
        SimpleNamespace(data={"entry_id": "entry_1", "slot": 2})
    )
    await hass.services.handlers[(DOMAIN, SERVICE_SAVE_MANUAL_PRESET)](
        SimpleNamespace(data={"mac": "aa:bb:cc:dd:ee:ff", "slot": 3})
    )

    device.async_recall_manual_preset.assert_awaited_once_with(2)
    device.async_save_manual_preset.assert_awaited_once_with(3)

    device.async_recall_manual_preset.return_value = False
    device.diagnostics["last_error"] = "preset readback unavailable"
    with pytest.raises(HomeAssistantError, match="preset readback unavailable"):
        await hass.services.handlers[(DOMAIN, SERVICE_RECALL_MANUAL_PRESET)](
            SimpleNamespace(data={"entry_id": "entry_1", "slot": 1})
        )


def test_service_without_target_keeps_single_fixture_compatibility():
    asyncio.run(_async_test_service_without_target_keeps_single_fixture_compatibility())


async def _async_test_service_without_target_keeps_single_fixture_compatibility():
    device = _make_device()
    device.async_recall_manual_preset = AsyncMock(return_value=True)
    hass = _FakeHass(device)
    _register_services(hass)

    await hass.services.handlers[(DOMAIN, SERVICE_RECALL_MANUAL_PRESET)](SimpleNamespace(data={"slot": 4}))

    device.async_recall_manual_preset.assert_awaited_once_with(4)


def test_services_accept_home_assistant_device_targets():
    asyncio.run(_async_test_services_accept_home_assistant_device_targets())


async def _async_test_services_accept_home_assistant_device_targets():
    from unittest.mock import patch

    first = _make_device()
    second = Device(
        "Plant4.0_Test",
        config_data={"mac": "11:22:33:44:55:66", "model": "Fluval Plant 4.0 LED", "product_id": 545},
    )
    second.connected = True
    first.async_recall_manual_preset = AsyncMock(return_value=True)
    second.async_recall_manual_preset = AsyncMock(return_value=True)
    hass = _FakeHass(first)
    hass.data[DOMAIN]["entry_2"] = FluvalRuntimeData(device=second)
    registry = SimpleNamespace(
        async_get=lambda device_id: SimpleNamespace(config_entries={"entry_2"}) if device_id == "device_2" else None
    )

    with patch("custom_components.fluvalble.dr.async_get", return_value=registry, create=True):
        _register_services(hass)
        await hass.services.handlers[(DOMAIN, SERVICE_RECALL_MANUAL_PRESET)](
            SimpleNamespace(data={"device_id": "device_2", "slot": 2})
        )

    first.async_recall_manual_preset.assert_not_awaited()
    second.async_recall_manual_preset.assert_awaited_once_with(2)
    schema = hass.services.schemas[(DOMAIN, SERVICE_RECALL_MANUAL_PRESET)].schema
    assert {"device_id", "entry_id", "mac"}.issubset(schema)


def test_service_without_target_rejects_ambiguous_fixtures():
    asyncio.run(_async_test_service_without_target_rejects_ambiguous_fixtures())


async def _async_test_service_without_target_rejects_ambiguous_fixtures():
    from homeassistant.exceptions import ServiceValidationError

    first = _make_device()
    second = Device(
        "Plant4.0_Test",
        config_data={"mac": "11:22:33:44:55:66", "model": "Fluval Plant 4.0 LED", "product_id": 545},
    )
    second.connected = True
    hass = _FakeHass(first)
    hass.data[DOMAIN]["entry_2"] = FluvalRuntimeData(device=second)
    _register_services(hass)

    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.handlers[(DOMAIN, SERVICE_RECALL_MANUAL_PRESET)](SimpleNamespace(data={"slot": 1}))

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "select_one_light"
    assert raised.value.translation_placeholders is None


@pytest.mark.parametrize(
    ("registry_entry", "translation_key"),
    [
        (None, "selected_device_missing"),
        (SimpleNamespace(config_entries=set()), "device_not_managed"),
    ],
)
def test_service_device_target_errors_are_translated_validation_errors(registry_entry, translation_key):
    asyncio.run(_async_test_service_device_target_error(registry_entry, translation_key))


async def _async_test_service_device_target_error(registry_entry, translation_key):
    from unittest.mock import patch

    from homeassistant.exceptions import ServiceValidationError

    device = _make_device()
    hass = _FakeHass(device)
    registry = SimpleNamespace(async_get=lambda _device_id: registry_entry)

    with patch("custom_components.fluvalble.dr.async_get", return_value=registry, create=True):
        _register_services(hass)
        with pytest.raises(ServiceValidationError) as raised:
            await hass.services.handlers[(DOMAIN, SERVICE_RECALL_MANUAL_PRESET)](
                SimpleNamespace(data={"device_id": "missing-device", "slot": 1})
            )

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == translation_key


def test_set_channels_requires_a_channel_as_translated_validation_error():
    asyncio.run(_async_test_set_channels_requires_a_channel())


async def _async_test_set_channels_requires_a_channel():
    from homeassistant.exceptions import ServiceValidationError

    hass = _FakeHass(_make_device())
    _register_services(hass)

    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.handlers[(DOMAIN, SERVICE_SET_CHANNELS)](
            SimpleNamespace(
                data={
                    "entry_id": "entry_1",
                    "transition": 0,
                    "step_seconds": 0.1,
                }
            )
        )

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "channels_required"


def test_unloaded_light_is_a_translated_operational_error():
    asyncio.run(_async_test_unloaded_light_is_a_translated_operational_error())


async def _async_test_unloaded_light_is_a_translated_operational_error():
    from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

    hass = _FakeHass()
    _register_services(hass)

    with pytest.raises(HomeAssistantError) as raised:
        await hass.services.handlers[(DOMAIN, SERVICE_RECALL_MANUAL_PRESET)](
            SimpleNamespace(data={"entry_id": "entry_1", "slot": 1})
        )

    assert not isinstance(raised.value, ServiceValidationError)
    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "light_unavailable"


def test_service_descriptions_use_device_picker_and_fixture_language():
    source = (Path(__file__).parents[1] / "custom_components" / "fluvalble" / "services.yaml").read_text()

    assert source.count("integration: fluvalble") == 8
    assert "entry_id:" not in source
    assert "MAC address" not in source
    assert "channel_1:" in source
    assert "channel_5:" in source
    assert "    red:" not in source
    assert "    green:" not in source
    for internal_label in ("classic/OLD", "FACEBD", "FFF0", "SPP", "MESH", "product ID"):
        assert internal_label not in source


def test_effect_schedule_normalizes_submitted_and_fixture_shapes():
    submitted = _normalize_effect_schedule(
        [
            {
                "start_hour": 12,
                "start_minute": 5,
                "end_hour": 12,
                "end_minute": 15,
                "effect_id": 2,
                "weekdays": [False, True, False, True, False, False, False],
                "enabled": True,
            }
        ]
    )

    assert submitted == [
        {
            "start": "12:05",
            "end": "12:15",
            "effect": "Lightning",
            "weekdays": ["monday", "wednesday"],
            "enabled": True,
        }
    ]
    assert _normalize_effect_schedule([]) == []
    assert _normalize_effect_schedule([{"start": "12:00"}]) is None


def test_integration_has_no_recurring_ha_schedule_executor():
    import custom_components.fluvalble as integration

    source = inspect.getsource(integration)
    assert "async_track_time_interval" not in source
    assert "_async_run_auto_schedule" not in source


def test_fixture_schedule_readback_normalizes_protocol_shapes():
    device = _make_device()
    device.product_id = 532
    device.values.update(
        {
            "mode": "professional",
            "native_auto_schedule": {
                "sunrise": {"hour": 8, "minute": 0, "ramp": 60},
                "sunset": {"hour": 20, "minute": 30, "ramp": 45},
                "sleep": {"hour": 23, "minute": 15},
                "day_levels": [80, 70, 60, 50],
                "night_levels": [0, 5, 0, 0],
            },
            "native_pro_schedule": [
                {"time": "08:00", "levels": [10, 20, 30, 40, 50]},
                {"minute": 750, "channel_1": 1, "channel_2": 2, "channel_3": 3, "channel_4": 4},
            ],
            "native_effect_schedule": [
                {
                    "start": "12:00",
                    "end": "12:10",
                    "effect": "Lightning",
                    "weekdays": [False, True, False, True, False, False, False],
                    "enabled": True,
                }
            ],
        }
    )
    device.conn_info["service_uuids"] = ["facebd00-0000-1000-8000-00805f9b34fb"]
    device.facebd = True
    device.diagnostics.update(
        {
            "native_schedule_protocol": "facebd",
            "native_schedule_readback_at": "2026-08-31T18:00:00+00:00",
        }
    )

    readback = _native_schedule_readback(device)

    assert readback["available"] is True
    assert readback["protocol"] == "facebd"
    assert readback["spectrum_profile"] == "aquasky_current"
    assert readback["auto"] == {
        "sunrise": "08:00",
        "sunrise_ramp": 60,
        "sunset": "20:30",
        "sunset_ramp": 45,
        "sleep": "23:15",
        "day_levels": [80, 70, 60, 50],
        "night_levels": [0, 5, 0, 0],
    }
    assert readback["professional"] == [
        {
            "time": "08:00",
            "channel_1": 10,
            "channel_2": 20,
            "channel_3": 30,
            "channel_4": 40,
            "channel_5": 50,
        },
        {
            "time": "12:30",
            "channel_1": 1,
            "channel_2": 2,
            "channel_3": 3,
            "channel_4": 4,
            "channel_5": 0,
        },
    ]
    assert readback["effects"] == [
        {
            "start": "12:00",
            "end": "12:10",
            "effect": "Lightning",
            "weekdays": ["monday", "wednesday"],
            "enabled": True,
        }
    ]
    assert readback["channels"] == ["Red", "Green", "Blue", "White"]
    assert readback["effect_options"] == [
        "Thunderstorm",
        "Lightning",
        "Sun and lightning",
        "Colour cycle",
        "Mostly sunny",
        "Partly sunny",
        "Partly cloudy",
        "Mostly cloudy",
        "Full moon",
        "Half moon",
        "Crescent moon",
    ]
    assert readback["effect_readback_complete"] is True


def test_current_reef_spp_effect_readback_is_complete():
    device = _make_device(product_id=546)
    device.values["native_effect_schedule"] = [
        {
            "start": "12:00",
            "end": "12:10",
            "effect": "Lightning",
            "weekdays": [True, False, False, False, False, False, False],
            "enabled": True,
        }
    ]
    device.diagnostics["native_schedule_protocol"] = "spp"

    readback = _native_schedule_readback(device)

    assert readback["protocol"] == "spp"
    assert readback["effect_readback_complete"] is True


def test_only_the_documented_actions_are_registered():
    hass = _FakeHass(_make_device())
    _register_services(hass)
    assert {name for domain, name in hass.services.handlers if domain == DOMAIN} == {
        "set_channels",
        "recall_manual_preset",
        "save_manual_preset",
        "preview_native_schedule",
        "stop_preview",
        "set_native_auto_schedule",
        "set_native_pro_schedule",
        "set_native_effect_schedule",
    }


def test_readback_payload_does_not_load_or_write_local_schedules():
    device = _make_device()
    device.async_refresh_state = AsyncMock(return_value=True)
    hass = _FakeHass(device)
    payload = asyncio.run(_async_schedule_payload(hass, "entry_1"))
    assert set(payload) == {"entry_id", "fixture", "refresh_ok", "colour_editor", "library"}
    device.async_refresh_state.assert_not_awaited()
    payload = asyncio.run(_async_schedule_payload(hass, "entry_1", refresh=True))
    device.async_refresh_state.assert_awaited_once_with(schedule="active")
    assert payload["refresh_ok"] is True


def test_explicit_schedule_refresh_times_out_and_keeps_cached_readback():
    async def run():
        device = _make_device()

        async def hang(*, schedule):
            assert schedule == "active"
            await asyncio.Event().wait()

        device.async_refresh_state = hang
        hass = _FakeHass(device)
        cached = await _async_schedule_payload(hass, "entry_1")
        timeout = asyncio.timeout
        with patch(
            "custom_components.fluvalble.asyncio.timeout", side_effect=lambda seconds: timeout(0.01)
        ) as deadline:
            payload = await _async_schedule_payload(hass, "entry_1", refresh=True)
        deadline.assert_called_once_with(30)
        assert payload["refresh_ok"] is False
        assert payload["colour_editor"] == cached["colour_editor"]

    asyncio.run(run())


def test_spp_editor_payload_normalizes_times_without_altering_readback():
    from copy import deepcopy

    device = _make_device()
    auto = {
        "sunrise": "07:15",
        "sunrise_ramp": 30,
        "sunset": "20:45",
        "sunset_ramp": 60,
        "sleep": "22:30",
        "day_levels": [50] * 4,
        "night_levels": [5] * 4,
    }
    pro = [{"time": "08:15", "levels": [10, 20, 30, 40]}]
    device.values.update(native_auto_schedule=auto, native_pro_schedule=pro)
    before = deepcopy(device.values)
    device.async_refresh_state = AsyncMock(return_value=True)
    payload = asyncio.run(_async_schedule_payload(_FakeHass(device), "entry_1"))
    edited = payload["colour_editor"]
    assert edited["auto"]["sunrise"] == {"hour": 7, "minute": 15, "ramp": 30}
    assert edited["auto"]["sunset"] == {"hour": 20, "minute": 45, "ramp": 60}
    assert edited["auto"]["sleep"] == {"hour": 22, "minute": 30}
    assert edited["professional"] == [
        {"minute": 495, "channel_1": 10, "channel_2": 20, "channel_3": 30, "channel_4": 40}
    ]
    assert device.values == before
    device.async_refresh_state.assert_not_awaited()


class _PreviewLamp:
    """Fake fixture link: answers reads and keeps every frame it is sent."""

    raw_facebd = spp_transport = False
    last_error = None

    def __init__(self, device):
        self.device = device
        self.sent = []

    async def ensure_connected(self, **_):
        return True

    async def request_state(self, *, state_validator=None, before_read=None):
        self.device._control_readback_revision["mode"] += 1
        self.device._record_native_schedule_readback(
            protocol_name="classic",
            auto={
                "sunrise": {"hour": 0, "minute": 0, "ramp": 100},
                "sunset": {"hour": 20, "minute": 0, "ramp": 60},
                "sleep": None,
                "day_levels": [100] * len(self.device.numbers()),
                "night_levels": [0] * len(self.device.numbers()),
            },
            professional=None,
        )
        return True

    async def send_now(self, data, *, expected_state=None, verify=True, pace=True, still_valid=None):
        assert not verify and not pace
        if still_valid is not None and not still_valid():
            return False
        self.sent.append(bytes(data))
        return True


def _preview_device(transport):
    if transport == "mqtt":
        from custom_components.fluvalble.core.mqtt_device import MqttDevice

        device = MqttDevice("Fluval", hass=None, config_data={"mac": "AA:BB:CC:DD:EE:FF", "wifi_mac": "AABBCCDDEEFF"})
        device.connected = True
    else:
        device = _make_device(product_id={"facebd": 532, "spp": 545, "classic4": 328, "classic5": 305}[transport])
        device._uses_wifi_protocol = lambda: transport == "facebd"
        device._uses_spp_protocol = lambda: transport == "spp"
    device.client = _PreviewLamp(device)
    device._async_ensure_client = AsyncMock(return_value=True)
    device.values["mode"] = "automatic"
    return device


_PREVIEW_FRAMES = {
    "facebd": (protocol.cbor_map({119: 0}), protocol.cbor_map({119: 1439}), protocol.cbor_map({119: 1440})),
    "mqtt": (protocol.cbor_map({119: 0}), protocol.cbor_map({119: 1439}), protocol.cbor_map({119: 1440})),
    "spp": (protocol.spp_command({51: 0}), protocol.spp_command({51: 1439}), protocol.spp_command({51: 1440})),
}
_CLASSIC_STOP = protocol.old_packet(b"\x68\x0c")


@pytest.mark.parametrize("transport", ["facebd", "mqtt", "spp", "classic4", "classic5"])
def test_preview_starts_stops_and_leaves_the_mode_alone(transport):
    async def run():
        device = _preview_device(transport)
        sent = device.client.sent
        await device.async_start_preview()
        await asyncio.sleep(0.25)
        assert device.preview_running
        # Reading state must not stop it.
        assert await device.async_refresh_state()
        assert device.preview_running
        assert await device.async_stop_preview()
        assert not device.preview_running
        assert device.values["mode"] == "automatic"
        if transport in _PREVIEW_FRAMES:
            assert sent == list(_PREVIEW_FRAMES[transport][:2])
        else:
            count = len(device.numbers())
            frames = sent[:-1]
            assert sent[-1] == _CLASSIC_STOP
            assert len(frames) >= 2
            assert all(frame[:2] == b"\x68\x0b" and len(frame) == 3 + 2 * count for frame in frames)
            # 00:00 is the night level; the ramp then rises in tenths of a percent.
            levels = [int.from_bytes(frame[2:4], "big") for frame in frames]
            assert levels[0] == 0
            assert levels == sorted(levels) and 0 < levels[-1] <= 1000

    asyncio.run(run())


def test_a_running_preview_keeps_the_bluetooth_link_open_and_alive():
    async def run():
        from custom_components.fluvalble.core.client import Client

        class Lamp(_PreviewLamp, Client):
            ping = MagicMock()
            disconnect = AsyncMock()

        device = _preview_device("spp")
        device.client = Lamp(device)
        device._active_time = -1  # disconnect after use
        await device.async_start_preview()
        await asyncio.sleep(0.25)
        assert device.preview_running
        # A current light plays the preview itself and stops it when the link closes.
        Lamp.ping.assert_called()
        Lamp.disconnect.assert_not_awaited()
        assert await device.async_stop_preview()
        await device._disconnect_after_use()
        Lamp.disconnect.assert_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("transport", ["facebd", "spp", "classic4"])
def test_preview_ends_by_itself_with_the_natural_end_value(transport):
    async def run():
        device = _preview_device(transport)
        with patch("custom_components.fluvalble.core.device.PREVIEW_MINUTES_PER_SECOND", 14400):
            await device.async_start_preview()
            await asyncio.sleep(0.4)
        assert not device.preview_running
        expected = _PREVIEW_FRAMES[transport][2] if transport in _PREVIEW_FRAMES else _CLASSIC_STOP
        assert device.client.sent[-1] == expected

    asyncio.run(run())


@pytest.mark.parametrize("transport", ["facebd", "mqtt", "classic5"])
def test_preview_is_stopped_before_any_other_command_and_outlives_a_lost_link(transport):
    async def run():
        device = _preview_device(transport)
        sent = device.client.sent
        stop = _PREVIEW_FRAMES[transport][1] if transport in _PREVIEW_FRAMES else _CLASSIC_STOP
        await device.async_start_preview()
        await asyncio.sleep(0.05)
        async with device.command_transaction():
            sent.append(b"command")
        await asyncio.sleep(0.15)
        assert sent[-2:] == [stop, b"command"]

        await device.async_start_preview()
        await asyncio.sleep(0.05)
        device.set_connected(False)
        # The light may still be playing: only a stop it took ends that.
        send, device.client.send_now = device.client.send_now, AsyncMock(return_value=False)
        assert not await device.async_stop_preview()
        device.client.send_now = send
        sent.clear()
        async with device.command_transaction():
            sent.append(b"command")
        assert await device.async_stop_preview()
        assert sent == [stop, b"command"] and not device.preview_running

    asyncio.run(run())


def test_preview_refuses_manual_mode_without_sending():
    async def run():
        device = _preview_device("spp")
        device.values["mode"] = "manual"
        # A pending return to Automatic must survive the refusal.
        device._channel_restore_mode = "automatic"
        device._channel_restore_task = pending = asyncio.create_task(asyncio.sleep(60))
        with pytest.raises(ValueError, match="Automatic or Professional"):
            await device.async_start_preview()
        assert not device.client.sent and not device.preview_running
        assert device._channel_restore_mode == "automatic" and not pending.cancelling()

    asyncio.run(run())


def _unload(device):
    entry = SimpleNamespace(entry_id="entry_1", runtime_data=FluvalRuntimeData(device=device))
    device.client.stop = AsyncMock()
    hass = SimpleNamespace(
        data={DOMAIN: {"entry_1": entry.runtime_data}},
        config_entries=SimpleNamespace(async_unload_platforms=AsyncMock(return_value=True)),
    )
    return async_unload_entry(hass, entry)


@pytest.mark.parametrize("transport", ["facebd", "classic4"])
def test_unload_stops_a_preview_that_is_still_starting(transport):
    async def run():
        device = _preview_device(transport)

        async def slow_connect():
            await asyncio.sleep(0.05)
            return True

        device._async_ensure_client = slow_connect
        start = asyncio.create_task(device.async_start_preview())
        await asyncio.sleep(0)
        assert await _unload(device)
        await start
        assert not device.preview_running
        assert device.client.sent[-1] == (
            _PREVIEW_FRAMES[transport][1] if transport in _PREVIEW_FRAMES else _CLASSIC_STOP
        )

    asyncio.run(run())


def test_unload_does_not_wait_for_a_stuck_command():
    async def run():
        device = _preview_device("facebd")
        await device.async_start_preview()
        preview = device._preview_task
        timeout = asyncio.timeout
        async with device.command_transaction():
            with patch("custom_components.fluvalble.asyncio.timeout", lambda _: timeout(0.01)):
                assert await asyncio.create_task(_unload(device))
        device.client.stop.assert_awaited_once()
        await asyncio.gather(preview, return_exceptions=True)
        assert preview.cancelled() and not device.preview_running

    asyncio.run(run())


class _StoringLamp(_PreviewLamp):
    """Fake fixture that keeps what it is sent and reports it back in real protocol bytes."""

    last_write_verified = False
    last_write_targets = ()
    profile = "fake"
    last_expected_state = last_confirmed_state = last_verification_mismatches = {}

    def __init__(self, device, transport, *, mode=1, firmware=10):
        super().__init__(device)
        self.count = len(device.numbers())
        self.classic = transport.startswith("classic")
        self.raw_facebd = not self.classic
        self.spp_transport = transport == "spp"
        self.command_write_uuid = "00001001-0000-1000-8000-00805f9b34fb" if self.classic else None
        self.mode = mode
        self.deaf = False
        self.effect = bytes(6)
        # A factory schedule: night shutoff off, all channels dark.
        dark = bytes(self.count)
        self.auto = bytes((6, 0, 6, 30)) + dark + bytes((20, 0, 20, 30)) + dark + bytes((0, 22, 0))
        self.pro = bytes((4,)) + b"".join(bytes((hour, 0)) + dark for hour in (6, 10, 18, 22))
        self.state = (
            {
                2: mode,
                protocol.SPP_FIRMWARE_VERSION_KEY: firmware,
                8: bytes((6, 0, 30)),
                9: bytes((20, 30, 30)),
                10: b"\xff\xff",
                11: dark,
                12: dark,
                13: self.pro,
                15: self.effect,
            }
            if self.spp_transport
            else {
                103: mode,
                protocol.WIFI_FIRMWARE_VERSION_KEY: firmware,
                114: [360, 390],
                115: [1200, 1230],
                116: 0xFFFF,
                117: dark,
                118: dark,
                120: 4,
                121: [360, 600, 1080, 1320],
                122: dark * 4,
                123: bytes(42),
            }
        )
        if self.spp_transport:
            self.state[protocol.SPP_MODE_KEY] = mode

    async def send_now(self, data, *, expected_state=None, verify=True, pace=True, still_valid=None):
        if still_valid is not None and not still_valid():
            return False
        self.sent.append(bytes(data))
        if self.deaf:
            return True
        if not self.classic:
            self.state.update(protocol.decode_cbor_update(data))
        elif data[1] in (0x07, 0x10, 0x11):
            setattr(self, {0x07: "auto", 0x10: "pro", 0x11: "effect"}[data[1]], bytes(data[2:-1]))
        return True

    async def request_state(self, *, state_validator=None, before_read=None):
        if self.classic:
            manual = bytes((1, 0)) + bytes(6 * self.count)
            body = {0: manual, 1: self.auto + self.effect, 2: self.pro + self.effect}[self.mode]
            packet = protocol.old_packet(bytes((0x68, 0x05, self.mode)) + body)
        else:
            packet = (b"\xd2" if self.spp_transport else b"") + protocol.cbor_map(self.state)
        assert self.device.decode_update_packet(packet)
        return state_validator is None or state_validator(dict(self.state))


_LAMPS = ["classic4", "classic5", "facebd", "mqtt", "spp"]


def _storing_device(transport, **lamp):
    device = _preview_device(transport)
    device.client = _StoringLamp(device, transport, **lamp)
    return device


async def _act(device, action, user=None, **data):
    """Run a registered action, optionally as a signed-in user."""
    hass = _FakeHass(device)
    hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=user))
    _register_services(hass)
    context = SimpleNamespace(user_id="user" if user else None)
    with patch("custom_components.fluvalble.schedule_editor.asyncio.sleep", AsyncMock()):
        await hass.services.handlers[(DOMAIN, action)](SimpleNamespace(data=data, context=context))


def _levels(device, value):
    return {channel: value for channel in device.numbers()}


def _auto(device, **changes):
    return {
        "sunrise": "07:00",
        "sunrise_ramp": 60,
        "sunset": "20:00",
        "sunset_ramp": 60,
        "day": _levels(device, 80),
        "night": _levels(device, 5),
        **changes,
    }


def _points(device, *times):
    return [{"time": time, **_levels(device, 10 + index)} for index, time in enumerate(times)]


@pytest.mark.parametrize("transport", _LAMPS)
def test_auto_schedule_action_writes_the_whole_schedule(transport):
    async def run():
        device = _storing_device(transport)
        lamp = device.client
        day, night = bytes([80] * lamp.count), bytes([5] * lamp.count)

        def stored():
            return _native_schedule_readback(device)["auto"]

        await _act(device, "set_native_auto_schedule", schedule=_auto(device))
        assert stored() == {
            "sunrise": "07:00",
            "sunrise_ramp": 60,
            "sunset": "20:00",
            "sunset_ramp": 60,
            "sleep": None,
            "day_levels": list(day),
            "night_levels": list(night),
        }
        await _act(device, "set_native_auto_schedule", schedule=_auto(device, sleep="23:00"))
        assert stored()["sleep"] == "23:00"
        await _act(device, "set_native_auto_schedule", schedule=_auto(device))
        assert stored()["sleep"] is None

        classic = bytes((0x68, 0x07, 7, 0, 8, 0)) + day + bytes((19, 0, 20, 0)) + night
        expected = {
            "classic": [protocol.old_packet(classic + block) for block in (b"\0\x16\0", b"\1\x17\0", b"\0\x17\0")],
            # Every field each time, as when the app applies a stored schedule.
            "facebd": [
                protocol.cbor_map({114: [420, 480], 115: [1140, 1200], 116: sleep, 117: day, 118: night})
                for sleep in (0xFFFF, 1380, 0xFFFF)
            ],
            "spp": [
                protocol.spp_command({8: b"\7\0\x3c", 9: b"\x14\0\x3c", 10: sleep, 11: day, 12: night})
                for sleep in (b"\xff\xff", b"\x17\0", b"\xff\xff")
            ],
        }
        expected["mqtt"] = expected["facebd"]
        assert lamp.sent == expected[transport.rstrip("45")]
        assert device.values["mode"] == "automatic"

    asyncio.run(run())


@pytest.mark.parametrize("transport", _LAMPS)
def test_professional_schedule_action_adds_and_deletes_points(transport):
    async def run():
        device = _storing_device(transport, mode=2)
        lamp = device.client

        def times():
            return [point["time"] for point in _native_schedule_readback(device)["professional"]]

        six = _points(device, "22:00", "06:00", "08:00", "12:00", "18:00", "20:00")
        await _act(device, "set_native_pro_schedule", points=six)
        assert times() == ["06:00", "08:00", "12:00", "18:00", "20:00", "22:00"]
        assert _native_schedule_readback(device)["professional"][-1]["channel_1"] == 10
        await _act(device, "set_native_pro_schedule", points=[*six, *_points(device, "23:59")])
        assert times()[-1] == "23:59"
        await _act(device, "set_native_pro_schedule", points=six[:4])
        assert times() == ["06:00", "08:00", "12:00", "22:00"]

        limit = 10 if lamp.classic else 12
        most = [f"{hour:02d}:00" for hour in range(limit)]
        await _act(device, "set_native_pro_schedule", points=_points(device, *most))
        assert times() == most
        count = len(lamp.sent)
        for refused, message in (
            (_points(device, *most, "23:00"), f"4 to {limit} timepoints"),
            (six[:3], f"4 to {limit} timepoints"),
            ([*six[:4], six[0]], "duplicate"),
            ([*six[:4], {"time": "09:00", "channel_1": 1}], "each of the light's channels"),
            ([*six[:4], {**_levels(device, 101), "time": "09:00"}], "0 to 100"),
            ([*six[:4], {**_levels(device, 1), "time": "9:00"}], "in quotes"),
        ):
            with pytest.raises(HomeAssistantError, match=message):
                await _act(device, "set_native_pro_schedule", points=refused)
        assert len(lamp.sent) == count

    asyncio.run(run())


_THUNDER = {"start": "20:00", "end": "20:30", "effect": "Sun and lightning", "weekdays": ["wednesday", "monday"]}


@pytest.mark.parametrize(
    "transport,firmware,limit",
    [("classic4", 0, 1), ("facebd", 6, 1), ("facebd", 7, 7), ("mqtt", 10, 7), ("spp", 10, 1)],
)
def test_effect_schedule_action_sets_switches_off_and_deletes(transport, firmware, limit):
    async def run():
        device = _storing_device(transport, firmware=firmware)
        lamp = device.client
        effect = 2 if transport == "spp" else 3

        def frame(*records):
            blob = b"".join(records).ljust(limit * 6, b"\0")
            if lamp.classic:
                return protocol.old_packet(b"\x68\x11" + blob)
            return protocol.spp_command({15: blob}) if transport == "spp" else protocol.cbor_map({123: blob})

        # Nothing is stored yet: a single window has nothing to switch off.
        await _act(device, "set_native_effect_schedule", windows=[])
        assert lamp.sent == ([] if limit == 1 else [frame()])
        lamp.sent.clear()

        await _act(device, "set_native_effect_schedule", windows=[_THUNDER])
        assert lamp.sent == [frame(bytes((0x8A, 20, 0, 20, 30, effect)))]
        stored = {**_THUNDER, "weekdays": ["monday", "wednesday"], "enabled": True}
        assert _native_schedule_readback(device)["effects"] == [stored]
        assert _native_schedule_readback(device)["effect_windows"] == limit

        weekend = {**_THUNDER, "end": "01:00", "weekdays": ["saturday", "sunday"], "enabled": False}
        if limit == 7:
            await _act(device, "set_native_effect_schedule", windows=[_THUNDER, weekend])
            assert lamp.sent[-1] == frame(bytes((0x8A, 20, 0, 20, 30, effect)), bytes((0x41, 20, 0, 1, 0, effect)))
        else:
            with pytest.raises(HomeAssistantError, match="at most 1 timed effect"):
                await _act(device, "set_native_effect_schedule", windows=[_THUNDER, weekend])

        await _act(device, "set_native_effect_schedule", windows=[])
        if limit == 7:
            assert lamp.sent[-1] == frame()
            assert _native_schedule_readback(device)["effects"] == []
        else:
            assert lamp.sent[-1] == frame(bytes((0x0A, 20, 0, 20, 30, effect)))
            assert _native_schedule_readback(device)["effects"] == [{**stored, "enabled": False}]
            # An effect the light should not have cannot be written back.
            with patch.object(device, "effect_list", return_value=["Lunar"]):
                with pytest.raises(HomeAssistantError, match="no effect named Sun and lightning"):
                    await _act(device, "set_native_effect_schedule", windows=[])
        assert device.values["mode"] == "automatic"

    asyncio.run(run())


@pytest.mark.parametrize(
    "transport,windows,message",
    [
        ("facebd", [{**_THUNDER, "start": "00:00", "end": "00:00"}], "both start and end"),
        ("facebd", [{**_THUNDER, "weekdays": []}], "at least one weekday"),
        ("facebd", [{**_THUNDER, "weekdays": ["Mon"]}], "at least one weekday"),
        ("facebd", [_THUNDER, {**_THUNDER, "weekdays": ["monday"], "enabled": False}], "one timed effect only"),
        ("facebd", [{**_THUNDER, "weekdays": [day]} for day in EFFECT_WEEKDAYS] + [_THUNDER], "at most 7"),
        ("facebd", [{**_THUNDER, "effect": "Rain"}], "no effect named Rain"),
        ("facebd", [{**_THUNDER, "effect": "off"}], "no effect named off"),
        ("facebd", [{**_THUNDER, "start": "24:00"}], "time"),
        ("facebd", [{**_THUNDER, "start": "\u0662\u0660:00"}], "Times must look like"),
        ("spp", [{**_THUNDER, "effect": "Thunderstorm"}], "no effect named Thunderstorm"),
        ("classic5", [_THUNDER], "no timed effects"),
    ],
)
def test_effect_schedule_action_refuses_before_sending(transport, windows, message):
    async def run():
        device = _storing_device(transport)
        with pytest.raises(HomeAssistantError, match=message):
            await _act(device, "set_native_effect_schedule", windows=windows)
        assert not device.client.sent

    asyncio.run(run())


@pytest.mark.parametrize(
    "changes,message",
    [
        ({"sunrise": "19:00"}, "touch or overlap"),
        ({"sunrise": "18:00"}, "touch or overlap"),
        ({"sunrise": "20:00"}, "touch or overlap"),
        ({"sunrise_ramp": 241}, "0 to 240 minutes"),
        ({"sleep": "20:00"}, "after sunset and before sunrise"),
        ({"sleep": "19:30"}, "after sunset and before sunrise"),
        ({"sleep": "07:00"}, "after sunset and before sunrise"),
        ({"sleep": "07:30"}, "after sunset and before sunrise"),
        ({"sleep": "12:00"}, "after sunset and before sunrise"),
        ({"day": {f"channel_{index}": 101 for index in range(1, 5)}}, "0 to 100"),
        ({"night": {f"channel_{index}": 1 for index in range(1, 6)}}, "physical channels"),
        ({"night": {f"channel_{index}": 1 for index in (1, 2, 3, 5)}}, "0 to 100"),
    ],
)
def test_auto_schedule_action_refuses_before_sending(changes, message):
    async def run():
        device = _storing_device("classic4")
        with pytest.raises(HomeAssistantError, match=message):
            await _act(device, "set_native_auto_schedule", schedule=_auto(device, **changes))
        assert not device.client.sent

    asyncio.run(run())


@pytest.mark.parametrize("transport", ["classic4", "facebd", "spp"])
@pytest.mark.parametrize(
    "action,field,mode,message",
    [
        ("set_native_auto_schedule", "schedule", 0, "Select Automatic mode"),
        ("set_native_auto_schedule", "schedule", 2, "Select Automatic mode"),
        ("set_native_pro_schedule", "points", 1, "Select Professional mode"),
        ("set_native_effect_schedule", "windows", 0, "Select Automatic or Professional mode"),
    ],
)
def test_schedule_actions_name_the_mode_to_select(transport, action, field, mode, message):
    async def run():
        device = _storing_device(transport, mode=mode)
        value = {
            "schedule": _auto(device),
            "points": _points(device, "06:00", "08:00", "12:00", "18:00"),
            "windows": [_THUNDER],
        }[field]
        with pytest.raises(HomeAssistantError, match=message):
            await _act(device, action, **{field: value})
        assert not device.client.sent

    asyncio.run(run())


def test_classic_light_without_night_shutoff_refuses_only_switching_it_on():
    async def run():
        device = _storing_device("classic4")
        lamp = device.client
        lamp.auto = lamp.auto[:-3]
        with pytest.raises(HomeAssistantError, match="no night shutoff"):
            await _act(device, "set_native_auto_schedule", schedule=_auto(device, sleep="23:00"))
        assert not lamp.sent
        await _act(device, "set_native_auto_schedule", schedule=_auto(device))
        assert len(lamp.sent[0]) == 2 + 16 + 1
        assert _native_schedule_readback(device)["night_shutoff"] is False

    asyncio.run(run())


def test_schedule_actions_need_an_administrator_and_a_confirmed_write():
    async def run():
        device = _storing_device("facebd")
        lamp = device.client
        with pytest.raises(Unauthorized):
            await _act(device, "set_native_effect_schedule", user=SimpleNamespace(is_admin=False), windows=[_THUNDER])
        assert not lamp.sent
        await _act(device, "set_native_effect_schedule", user=SimpleNamespace(is_admin=True), windows=[_THUNDER])
        assert len(lamp.sent) == 1
        lamp.deaf = True
        with pytest.raises(HomeAssistantError, match="did not confirm"):
            await _act(device, "set_native_effect_schedule", windows=[])

    asyncio.run(run())


@pytest.mark.parametrize("transport", ["classic4", "facebd"])
def test_schedule_action_stops_a_running_preview_first(transport):
    async def run():
        device = _storing_device(transport)
        await device.async_start_preview()
        await _act(device, "set_native_auto_schedule", schedule=_auto(device))
        assert not device.preview_running
        stop = _PREVIEW_FRAMES[transport][1] if transport in _PREVIEW_FRAMES else _CLASSIC_STOP
        assert device.client.sent[-2] == stop

    asyncio.run(run())


def _card(device, *, command=2, is_admin=True, library=None, **msg):
    """Send one of the card's write commands (2 save_schedule, 3 store_schedule); return the connection mock."""
    from custom_components.fluvalble.schedule_editor import async_setup_editor

    hass = _FakeHass(device)
    hass.http = SimpleNamespace(register_static_path=MagicMock())
    hass.config_entries = SimpleNamespace(async_get_entry=lambda _: SimpleNamespace(domain=DOMAIN, entry_id="entry_1"))
    connection = SimpleNamespace(
        user=SimpleNamespace(is_admin=is_admin), send_result=MagicMock(), send_error=MagicMock()
    )
    editor = "custom_components.fluvalble.schedule_editor"

    async def run():
        await async_setup_editor(hass)
        if library is not None:  # one file for all lights, kept between calls
            library.setdefault("schedule_library", hass.data[DOMAIN]["schedule_library"])
            hass.data[DOMAIN].update(library)
        try:
            await register.call_args_list[command].args[1](hass, connection, {"id": 7, "entry_id": "entry_1", **msg})
        finally:
            if library is not None:
                library["schedule_library"] = hass.data[DOMAIN]["schedule_library"]

    with (
        patch.dict(sys.modules, {"homeassistant.components.frontend": SimpleNamespace(add_extra_js_url=MagicMock())}),
        patch(f"{editor}.vol.Any", lambda *args: object, create=True),
        patch(f"{editor}.asyncio.sleep", AsyncMock()),
        patch(f"{editor}.websocket_api.async_register_command") as register,
        patch("custom_components.fluvalble.entry_runtime_data", return_value=hass.data[DOMAIN]["entry_1"]),
    ):
        asyncio.run(run())
    return connection


@pytest.mark.parametrize("transport", ["classic4", "facebd", "spp"])
def test_card_saves_whole_schedules_against_what_it_read(transport):
    device = _storing_device(transport)
    asyncio.run(device.async_refresh_state(schedule="active"))
    payload = asyncio.run(_async_schedule_payload(_FakeHass(device), "entry_1"))
    old = payload["colour_editor"]["auto"]
    new = {**old, "sleep": {"hour": 23, "minute": 15}, "day_levels": [70] * device.client.count}

    connection = _card(device, schedule="auto", value=new, baseline=old)
    connection.send_result.assert_called_once_with(7, {"schedule": new})
    count = len(device.client.sent)

    connection = _card(device, schedule="auto", value=old, baseline=old)
    connection.send_error.assert_called_once_with(7, "save_failed", "Schedule changed. Reload it before saving")
    connection = _card(device, schedule="auto", value=[], baseline=new)
    assert connection.send_error.call_args.args[1] == "save_failed"
    with pytest.raises(Unauthorized):
        _card(device, is_admin=False, schedule="auto", value=old, baseline=new)
    assert len(device.client.sent) == count

    window = {**_THUNDER, "weekdays": ["monday"], "enabled": True}
    connection = _card(device, schedule="effects", value=[window], baseline=payload["fixture"]["effects"])
    connection.send_result.assert_called_once_with(7, {"schedule": [window]})


def test_readback_tells_the_card_what_the_light_can_store():
    keys = ("effect_windows", "professional_points", "night_shutoff")

    async def run(transport):
        device = _storing_device(transport)
        await device.async_refresh_state(schedule="active")
        readback = _native_schedule_readback(device)
        return [readback[key] for key in keys]

    assert asyncio.run(run("classic5")) == [0, [4, 10], True]
    assert asyncio.run(run("mqtt")) == [7, [4, 12], True]
    assert asyncio.run(run("spp")) == [1, [4, 12], True]
    empty = _native_schedule_readback(None)
    assert [empty[key] for key in keys] == [0, None, False]


@pytest.mark.parametrize("transport", _LAMPS)
def test_get_schedule_names_the_entities_of_the_manual_controls(transport):
    """The ids are looked up by the unique ids the platforms really register."""
    from custom_components.fluvalble import light, number, scene, select

    device = _storing_device(transport)
    platforms = {"light": light, "number": number, "scene": scene, "select": select}
    ids = {
        (platform, DOMAIN, entity._attr_unique_id): f"{platform}.renamed_{entity.attr}"
        for platform, module in platforms.items()
        for entity in module.create_entities(device)
    }
    registry = SimpleNamespace(
        async_get_entity_id=lambda *key: ids.get(key),
        async_get=lambda entity_id: SimpleNamespace(device_id="device of " + entity_id),
    )
    with patch.dict(
        sys.modules, {"homeassistant.helpers.entity_registry": SimpleNamespace(async_get=lambda _: registry)}
    ):
        payload = asyncio.run(_async_schedule_payload(_FakeHass(device), "entry_1"))
        missing = asyncio.run(_async_schedule_payload(_FakeHass(), "entry_1"))

    assert payload["fixture"]["entities"] == {
        "device_id": "device of light.renamed_light",
        "light": "light.renamed_light",
        "mode": "select.renamed_mode",
        "channels": [f"number.renamed_{channel}" for channel in device.numbers()],
        "presets": [f"scene.renamed_manual_preset_{slot}" for slot in range(1, 5)],
    }
    assert missing["fixture"]["entities"] == {
        "device_id": None,
        "light": None,
        "mode": None,
        "channels": [],
        "presets": [None] * 4,
    }


def test_effect_window_without_weekdays_stays_readable():
    windows = protocol.decode_wifi_effect_schedule({123: bytes((0x80, 20, 0, 20, 30, 3)).ljust(42, b"\0")})
    assert _normalize_effect_schedule(windows)[0]["weekdays"] == []


def _app_points(*rows):
    minutes = (480, 540, 720, 740, 820, 840, 1020, 1080, 1170, 1200)
    return [
        {"minute": minute, **{f"channel_{index}": level for index, level in enumerate(row, 1)}}
        for minute, row in zip(minutes, rows, strict=True)
    ]


def test_factory_schedules_match_the_app():
    """Checks built-in preset schedules for fixture compatibility."""
    reef, plant, aquasky = (factory_schedules(name) for name in ("reef_legacy", "plant_current", "aquasky_current"))
    assert [list(family["auto"]) for family in (reef, plant, aquasky)] == [
        ["Sunny Reef", "Coral Boost", "Deep Sea Glow"],
        ["Intense Sun", "Warm Glow", "Cool Shade"],
        ["Planted Tank", "Deep Lake", "Blackwater"],
    ]
    assert plant["auto"]["Warm Glow"] == {
        "sunrise": {"hour": 8, "minute": 0, "ramp": 60},
        "sunset": {"hour": 18, "minute": 0, "ramp": 60},
        "sleep": {"hour": 20, "minute": 0},
        "day_levels": [100, 0, 0, 42, 100],
        "night_levels": [0, 5, 0, 0, 0],
    }

    def points(dark, high, half, full, night):
        return _app_points(dark, high, high, half, half, full, full, night, night, dark)

    dark, night = (0,) * 5, (0, 0, 5, 0, 0)
    assert reef["professional"] == {
        "Sunny Reef": points(dark, (80,) * 5, (50,) * 5, (100,) * 5, night),
        "Coral Boost": points(dark, (80, 80, 80, 80, 5), (50, 50, 50, 50, 3), (100, 100, 100, 100, 6), night),
        "Deep Sea Glow": points(dark, (0, 0, 80, 80, 0), (0, 0, 50, 50, 0), (0, 0, 100, 100, 0), night),
    }
    night = (0, 5, 0, 0, 0)
    assert plant["professional"] == {
        "Intense Sun": points(dark, (64, 0, 30, 80, 80), (40, 0, 19, 50, 50), (80, 0, 37, 100, 100), night),
        "Warm Glow": points(dark, (80, 0, 0, 34, 80), (50, 0, 0, 21, 50), (100, 0, 0, 42, 100), night),
        "Cool Shade": points(dark, (0, 80, 80, 51, 0), (0, 50, 50, 32, 0), (0, 100, 100, 63, 0), night),
    }
    dark, night = (0,) * 4, (0, 0, 5, 0)
    assert aquasky["professional"] == {
        "Planted Tank": points(dark, (80, 80, 57, 80), (50, 50, 36, 50), (100, 100, 71, 100), night),
        "Deep Lake": points(dark, (0, 0, 80, 36), (0, 0, 50, 23), (0, 0, 100, 45), night),
        "Blackwater": points(dark, (80, 0, 0, 4), (50, 0, 0, 3), (100, 0, 0, 5), night),
    }
    assert factory_schedules(None) == {"auto": {}, "professional": {}}


@pytest.mark.parametrize("transport", _LAMPS)
def test_factory_schedules_can_be_stored_on_every_light(transport):
    for kind, mode in (("auto", 1), ("professional", 2)):
        device = _storing_device(transport, mode=mode)
        asyncio.run(device.async_refresh_state(schedule="active"))
        for value in factory_schedules(device.spectrum_profile())[kind].values():
            payload = asyncio.run(_async_schedule_payload(_FakeHass(device), "entry_1"))
            connection = _card(device, schedule=kind, value=value, baseline=payload["colour_editor"][kind])
            connection.send_result.assert_called_once_with(7, {"schedule": value})


def test_named_schedules_are_kept_per_product_without_using_the_light():
    device = _storing_device("facebd")
    asyncio.run(device.async_refresh_state(schedule="active"))
    schedule = factory_schedules("aquasky_current")["auto"]["Deep Lake"]
    kept = {}

    def store(name, value, device=device, kind="auto", **options):
        connection = _card(device, command=3, library=kept, schedule=kind, name=name, value=value, **options)
        if connection.send_error.called:
            return connection.send_error.call_args.args[2]
        return connection.send_result.call_args.args[1]["library"]["saved"]

    assert store(" Evening ", schedule) == {"auto": {"Evening": schedule}, "professional": {}}
    assert "at most 60 characters" in store("  ", schedule)
    assert "0 to 100" in store("Bad", {**schedule, "day_levels": [101, 0, 0, 0]})
    assert "touch or overlap" in store("Bad", {**schedule, "sunset": {"hour": 9, "minute": 0, "ramp": 60}})
    assert "4 to 12 timepoints" in store("Bad", [], kind="professional")
    with pytest.raises(Unauthorized):
        store("Evening", None, is_admin=False)

    # Another light of the same product sees it; another product does not.
    store_file, _, saved = kept["schedule_library"]
    assert store_file.data == saved == {"532-4": {"auto": {"Evening": schedule}}}
    hass = _FakeHass(_storing_device("mqtt"))
    hass.data[DOMAIN].update(kept)
    payload = asyncio.run(_async_schedule_payload(hass, "entry_1"))
    assert payload["library"]["saved"]["auto"] == {"Evening": schedule}
    other = _storing_device("classic5")
    assert store("Reef", None, device=other) == {"auto": {}, "professional": {}}

    assert store("Evening", None) == {"auto": {}, "professional": {}}
    assert not device.client.sent

    # A light that has not been read yet: its night shutoff is unknown, not missing.
    late = {**schedule, "sleep": {"hour": 23, "minute": 0}}
    assert store("Late", late, device=_storing_device("classic4"))["auto"] == {"Late": late}


@pytest.mark.parametrize("error", [OSError, HomeAssistantError])
def test_unreadable_library_is_not_overwritten(error):
    device = _storing_device("facebd")
    with patch("homeassistant.helpers.storage.Store.async_load", AsyncMock(side_effect=error)):
        connection = _card(device, command=3, schedule="auto", name="Evening", value=None)
    assert "could not be loaded" in connection.send_error.call_args.args[2]


def test_a_failed_library_save_changes_nothing_and_saves_do_not_mix():
    from custom_components.fluvalble.schedule_library import async_load_library, async_store_schedule, schedule_library

    async def run():
        device, data = _storing_device("facebd"), {}
        await async_load_library(None, data)
        store = data["schedule_library"][0]
        schedule = factory_schedules("aquasky_current")["auto"]["Deep Lake"]
        names = lambda: list(schedule_library(data, device)["saved"]["auto"])  # noqa: E731
        await async_store_schedule(data, device, "auto", "Tank", schedule)

        written, release, save = [], asyncio.Event(), store.async_save

        async def slow(value):
            await release.wait()
            written.append(list(value["532-4"]["auto"]))
            await save(value)

        with patch.object(store, "async_save", AsyncMock(side_effect=FileExistsError)):
            with pytest.raises(OSError):
                await async_store_schedule(data, device, "auto", "Tank", None)
        assert names() == ["Tank"]
        with patch.object(store, "async_save", slow):
            both = asyncio.gather(
                *(async_store_schedule(data, device, "auto", name, schedule) for name in ("Work", "Home"))
            )
            await asyncio.sleep(0)
            assert names() == ["Tank"]
            release.set()
            await both
        assert written == [["Tank", "Work"], ["Tank", "Work", "Home"]]
        assert names() == ["Tank", "Work", "Home"]

    asyncio.run(run())


def test_classic_manual_mode_does_not_report_an_empty_effect_list():
    """A classic light does not send its timed effect in manual mode, so it is unknown, not gone."""
    device = _storing_device("classic4", mode=0)
    asyncio.run(device.async_refresh_state(schedule="active"))
    payload = asyncio.run(_async_schedule_payload(_FakeHass(device), "entry_1"))
    assert device.values["mode"] == "manual"
    assert payload["colour_editor"]["effects"] is None


def test_unchanged_invalid_times_do_not_block_a_colour_change():
    """A light may already hold times FluvalConnect would refuse."""

    async def run():
        device = _storing_device("facebd")
        device.client.state[115] = [390, 420]
        await device.async_refresh_state(schedule="active")
        stored = editor_schedule(device.values["native_auto_schedule"])
        lamp = device.client
        with patch("custom_components.fluvalble.schedule_editor.asyncio.sleep", AsyncMock()):
            await async_save_schedule(device, "auto", {**stored, "day_levels": [1, 2, 3, 4]}, baseline=stored)
            assert lamp.sent == [protocol.cbor_map({117: bytes((1, 2, 3, 4))})]
            with pytest.raises(ValueError, match="touch or overlap"):
                await async_save_schedule(device, "auto", {**stored, "sleep": {"hour": 23, "minute": 0}})

    asyncio.run(run())


@pytest.mark.parametrize("transport", _LAMPS)
def test_replacing_the_schedule_checks_times_the_light_already_holds(transport):
    async def run():
        device = _storing_device(transport)
        lamp, dark = device.client, bytes(len(device.numbers()))
        lamp.auto = bytes((7, 0, 8, 0)) + dark + bytes((7, 30, 8, 30)) + dark + bytes((0, 22, 0))
        lamp.state.update(
            {8: bytes((7, 0, 60)), 9: bytes((8, 30, 60))} if transport == "spp" else {114: [420, 480], 115: [450, 510]}
        )
        await device.async_refresh_state(schedule="active")
        with pytest.raises(HomeAssistantError, match="touch or overlap"):
            await _act(device, "set_native_auto_schedule", schedule=_auto(device, sunset="08:30"))
        assert not lamp.sent
        stored = editor_schedule(device.values["native_auto_schedule"])
        assert stored["sunrise"] == {"hour": 7, "minute": 0, "ramp": 60}
        assert stored["sunset"] == {"hour": 8, "minute": 30, "ramp": 60}

    asyncio.run(run())


@pytest.mark.parametrize("transport", ["facebd", "mqtt", "spp"])
def test_a_manual_reply_without_schedules_names_the_mode_to_select(transport):
    async def run():
        device = _storing_device(transport, mode=0)
        for key in (8, 9, 10, 11, 12, 13, 15) if transport == "spp" else (114, 115, 116, 117, 118, 120, 121, 122, 123):
            del device.client.state[key]
        for action, data, mode in (
            ("set_native_auto_schedule", {"schedule": _auto(device)}, "Automatic"),
            (
                "set_native_pro_schedule",
                {"points": _points(device, "06:00", "08:00", "12:00", "18:00")},
                "Professional",
            ),
            ("set_native_effect_schedule", {"windows": [_THUNDER]}, "Automatic or Professional"),
        ):
            with pytest.raises(HomeAssistantError, match=f"Select {mode} mode"):
                await _act(device, action, **data)
        assert not device.client.sent

    asyncio.run(run())


@pytest.mark.parametrize("transport", ["facebd", "mqtt", "spp"])
def test_schedule_is_not_written_on_a_mode_that_was_not_just_read(transport):
    """The light was switched to Manual elsewhere and its reply misses the mode."""

    async def run():
        device = _storing_device(transport)
        await device.async_refresh_state(schedule="active")
        del device.client.state[protocol.SPP_MODE_KEY if transport == "spp" else protocol.WIFI_MODE_KEY]
        for action, data in (
            ("set_native_effect_schedule", {"windows": [_THUNDER]}),
            ("set_native_auto_schedule", {"schedule": _auto(device)}),
        ):
            with pytest.raises(HomeAssistantError, match="Unable to read the fixture"):
                await _act(device, action, **data)
        assert not device.client.sent

    asyncio.run(run())


@pytest.mark.parametrize("transport", ["facebd", "mqtt"])
@pytest.mark.parametrize("firmware", [None, 6])
@pytest.mark.parametrize("slot", [1, 6])
def test_effects_are_refused_when_the_number_of_windows_is_unclear(transport, firmware, slot):
    async def run():
        device = _storing_device(transport, firmware=firmware)
        if firmware is None:
            del device.client.state[protocol.WIFI_FIRMWARE_VERSION_KEY]
        record = bytearray(42)
        record[slot * 6 : slot * 6 + 6] = bytes((0x84, 10, 0, 11, 0, 3))
        device.client.state[123] = bytes(record)
        with pytest.raises(HomeAssistantError, match="how many timed effects"):
            await _act(device, "set_native_effect_schedule", windows=[])
        assert not device.client.sent

    asyncio.run(run())


@pytest.mark.parametrize("transport", _LAMPS)
def test_a_refused_schedule_leaves_the_preview_running(transport):
    async def run():
        device = _storing_device(transport)
        await device.async_start_preview("automatic")
        generation = device._command_generation
        await asyncio.sleep(0)
        device.client.sent.clear()
        for action, data in (
            ("set_native_effect_schedule", {"windows": [{**_THUNDER, "effect": "Bad"}]}),
            ("set_native_auto_schedule", {"schedule": _auto(device, sunrise="19:00")}),
            ("set_native_pro_schedule", {"points": _points(device, "06:00", "08:00", "12:00", "18:00")}),
        ):
            with pytest.raises(HomeAssistantError):
                await _act(device, action, **data)
        assert device.preview_running and not device.client.sent and device._command_generation == generation
        await device.async_stop_preview()

    asyncio.run(run())


@pytest.mark.parametrize("transport", _LAMPS)
def test_a_refused_preview_leaves_the_preview_running(transport):
    async def run():
        device = _storing_device(transport)
        await device.async_start_preview("automatic")
        generation = device._command_generation
        await asyncio.sleep(0)
        device.client.sent.clear()
        with pytest.raises(ValueError, match="Select Professional mode"):
            await device.async_start_preview("professional")
        assert device.preview_running and not device.client.sent and device._command_generation == generation
        # One that is accepted takes the light over.
        await device.async_start_preview("automatic")
        assert device.preview_running and device._command_generation == generation + 1
        stop = _PREVIEW_FRAMES[transport][1] if transport in _PREVIEW_FRAMES else _CLASSIC_STOP
        assert device.client.sent[0] == stop
        await device.async_stop_preview()

    asyncio.run(run())


@pytest.mark.parametrize("what", ["refused preview", "read"])
def test_a_refused_preview_or_a_read_does_not_interrupt_a_transition(what):
    async def run():
        device = _storing_device("facebd", mode=0)
        device.client.state.update({104: True, 109: 0, 110: 20, 111: 20, 112: 20, 113: 20})
        await device.async_refresh_state()
        go, waiting = asyncio.Event(), asyncio.Event()

        async def hold(_seconds):
            waiting.set()
            await go.wait()

        with patch("custom_components.fluvalble.core.device.asyncio.sleep", hold):
            ramp = asyncio.create_task(device.async_set_channels({"channel_1": 75}, transition=120))
            await waiting.wait()
            if what == "read":
                assert await device.async_refresh_state()
            else:
                with pytest.raises(ValueError, match="Automatic or Professional"):
                    await device.async_start_preview()
            go.set()
            assert await ramp
        assert device.values["channel_1"] == 75 and device.diagnostics["status"] != "transition_interrupted"

    asyncio.run(run())


@pytest.mark.parametrize("transport", ["facebd", "classic4"])
def test_a_preview_stop_the_light_refused_is_sent_again(transport):
    async def run():
        device = _storing_device(transport)
        await device.async_start_preview()
        send, device.client.send_now = device.client.send_now, AsyncMock(return_value=False)
        assert not await device.async_stop_preview()
        with pytest.raises(HomeAssistantError, match="did not stop its preview"):
            await _act(device, "set_native_auto_schedule", schedule=_auto(device))
        device.client.send_now = send
        device.client.sent.clear()
        stop = _PREVIEW_FRAMES[transport][1] if transport in _PREVIEW_FRAMES else _CLASSIC_STOP
        assert await device.async_stop_preview()
        assert await device.async_stop_preview()
        assert device.client.sent == [stop]

    asyncio.run(run())


@pytest.mark.parametrize("transport", ["facebd", "mqtt", "spp", "classic4"])
def test_the_stop_action_sends_the_stop_every_time(transport):
    """A stop can get lost over local MQTT without a trace."""

    async def run():
        device = _storing_device(transport)
        await device.async_start_preview()
        await _act(device, "stop_preview")
        device.client.sent.clear()
        await _act(device, "stop_preview")
        stop = _PREVIEW_FRAMES[transport][1] if transport in _PREVIEW_FRAMES else _CLASSIC_STOP
        assert device.client.sent == [stop]
        # Unloading and shutting down leave an idle light alone.
        assert await device.async_stop_preview()
        assert device.client.sent == [stop]

    asyncio.run(run())


@pytest.mark.parametrize("selector", ["device_id", "entry_id", "mac"])
def test_schedule_actions_refuse_an_empty_light_instead_of_using_the_only_one(selector):
    from homeassistant.exceptions import ServiceValidationError

    async def run():
        device = _storing_device("facebd")
        for action, data in (
            ("set_native_auto_schedule", {"schedule": _auto(device)}),
            ("set_native_pro_schedule", {"points": _points(device, "06:00", "08:00", "12:00", "18:00")}),
            ("set_native_effect_schedule", {"windows": []}),
        ):
            with pytest.raises(ServiceValidationError):
                await _act(device, action, **{selector: ""}, **data)
        assert not device.client.sent

    asyncio.run(run())


def test_classic_preview_does_not_play_a_schedule_of_the_mode_before():
    async def run():
        device = _storing_device("classic4")
        read = device.client.request_state

        async def switched_to_manual(**options):
            result = await read(**options)
            device.client.mode = 0
            return result

        device.client.request_state = switched_to_manual
        with pytest.raises(ValueError, match="does not report a schedule"):
            await device.async_start_preview()
        assert not device.client.sent and not device.preview_running

    asyncio.run(run())


@pytest.mark.parametrize("transport", _LAMPS)
def test_a_preview_does_not_play_on_a_light_that_just_changed_mode(transport):
    async def run():
        device = _preview_device(transport)
        lamp, send = device.client, device.client.send_now

        classic = transport.startswith("classic")

        async def switched(data, **options):
            if len(lamp.sent) == (2 if classic else 0):
                device.values["mode"] = "manual"
            return await send(data, **options)

        lamp.send_now = switched
        if classic:
            await device.async_start_preview()
            await device._preview_task
            assert [frame[1] for frame in lamp.sent] == [0x0B, 0x0B, 0x0C]
            assert not device.preview_running
        else:
            with pytest.raises(ValueError):
                await device.async_start_preview()
            assert not lamp.sent and not device.preview_running

    asyncio.run(run())


def test_preview_of_another_modes_schedule_is_refused():
    async def run():
        device = _storing_device("facebd", mode=1)
        with pytest.raises(HomeAssistantError, match="Select Professional mode"):
            await _act(device, "preview_native_schedule", mode="professional")
        assert not device.client.sent and not device.preview_running
        await _act(device, "preview_native_schedule", mode="automatic")
        assert device.preview_running
        await _act(device, "stop_preview")

    asyncio.run(run())


def test_schedule_action_is_refused_when_the_light_unloads_meanwhile():
    async def run():
        device = _storing_device("facebd")
        hass = _FakeHass(device)
        _register_services(hass)
        action = hass.services.handlers[(DOMAIN, "set_native_auto_schedule")]
        call = SimpleNamespace(data={"schedule": _auto(device)}, context=SimpleNamespace(user_id=None))
        async with device.command_transaction():
            waiting = asyncio.create_task(action(call))
            await asyncio.sleep(0)
            hass.data[DOMAIN]["entry_1"].unloading = True
        with pytest.raises(HomeAssistantError):
            await waiting
        assert not device.client.sent

    asyncio.run(run())


@pytest.mark.parametrize("transport", _LAMPS)
def test_a_mode_change_reported_while_the_preview_stops_is_refused(transport):
    async def run():
        device = _storing_device(transport)
        await device.async_start_preview()
        lamp, send = device.client, device.client.send_now
        stop = _PREVIEW_FRAMES[transport][1] if transport in _PREVIEW_FRAMES else _CLASSIC_STOP

        async def switched_to_manual(data, **options):
            await send(data, **options)
            if data == stop:
                lamp.mode = lamp.state[protocol.SPP_MODE_KEY if transport == "spp" else protocol.WIFI_MODE_KEY] = 0
                await lamp.request_state()
            return True

        lamp.send_now = switched_to_manual
        with pytest.raises(HomeAssistantError, match="Select Automatic mode"):
            await _act(device, "set_native_auto_schedule", schedule=_auto(device))
        assert lamp.sent[-1] == stop

    asyncio.run(run())


@pytest.mark.parametrize("change, message", [("mode", "Select Automatic mode"), ("schedule", "Schedule changed")])
@pytest.mark.parametrize("transport", _LAMPS)
def test_a_change_reported_just_before_the_write_stops_it(transport, change, message):
    """A notification can still arrive while the packet waits for its turn."""

    async def run():
        device = _storing_device(transport)
        await device.async_refresh_state(schedule="active")
        baseline = editor_schedule(device.values["native_auto_schedule"])
        lamp, send = device.client, device.client.send_now

        async def notified(data, **options):
            if change == "mode":
                device.values["mode"] = "manual"
            else:
                device.values["native_auto_schedule"] = {**baseline, "day_levels": [79] * lamp.count}
            return await send(data, **options)

        lamp.send_now = notified
        with pytest.raises(ValueError, match=message):
            await async_save_schedule(device, "auto", {**baseline, "day_levels": [80] * lamp.count}, baseline=baseline)
        assert not lamp.sent

    asyncio.run(run())


def _notify(lamp, *fields):
    """The light reports only these fields of its state."""
    packet = protocol.cbor_map({field: lamp.state[field] for field in fields})
    lamp.device.decode_update_packet((b"\xd2" if lamp.spp_transport else b"") + packet)


@pytest.mark.parametrize("when", ["before the write", "after the readback"])
@pytest.mark.parametrize("transport", ["facebd", "mqtt", "spp"])
def test_a_change_of_only_the_day_colours_counts(transport, when):
    async def run():
        device = _storing_device(transport)
        await device.async_refresh_state(schedule="active")
        baseline = editor_schedule(device.values["native_auto_schedule"])
        lamp, send, read = device.client, device.client.send_now, device.client.request_state
        day = protocol.SPP_AUTO_DAY_LEVELS_KEY if transport == "spp" else protocol.WIFI_AUTO_DAY_LEVELS_KEY

        def change():
            lamp.state[day] = bytes([79] * lamp.count)
            _notify(lamp, day)

        async def notified(data, **options):
            if when == "before the write":
                change()
            return await send(data, **options)

        async def overtaken(*, state_validator=None, before_read=None):
            await read()
            if lamp.sent:
                change()
            return state_validator is None or state_validator(dict(lamp.state))

        lamp.send_now, lamp.request_state = notified, overtaken
        with pytest.raises(ValueError, match="Schedule changed" if when == "before the write" else "did not confirm"):
            await async_save_schedule(device, "auto", {**baseline, "day_levels": [80] * lamp.count}, baseline=baseline)
        assert len(lamp.sent) == (when == "after the readback")
        assert device.values["native_auto_schedule"]["day_levels"] == [79] * lamp.count

    asyncio.run(run())


@pytest.mark.parametrize("save", ["card", "action"])
@pytest.mark.parametrize("transport", ["classic4", "facebd", "mqtt", "spp"])
def test_timed_effects_that_turned_unreadable_are_not_replaced(transport, save):
    async def run():
        device = _storing_device(transport)
        lamp, send = device.client, device.client.send_now
        await device.async_refresh_state(schedule="native_effect_schedule")
        baseline = _normalize_effect_schedule(device.values["native_effect_schedule"])
        assert baseline == []

        async def overtaken(data, **options):
            unknown = bytes((0x82, 21, 0, 21, 30, 99))  # an effect no light has
            if lamp.classic:
                lamp.effect = unknown
                await lamp.request_state()
            else:
                key = 15 if transport == "spp" else 123
                lamp.state[key] = unknown
                _notify(lamp, key)
            return await send(data, **options)

        lamp.send_now = overtaken
        window = {**_THUNDER, "enabled": True}
        with pytest.raises((ValueError, HomeAssistantError), match="cannot be read"):
            if save == "card":
                await async_save_schedule(device, "effects", [window], baseline=baseline)
            else:
                await _act(device, "set_native_effect_schedule", windows=[window])
        assert not lamp.sent and device.values["native_effect_schedule"] is None

    asyncio.run(run())


@pytest.mark.parametrize("save", ["card", "action"])
@pytest.mark.parametrize("kind", ["auto", "professional"])
@pytest.mark.parametrize("transport", ["classic4", "classic5"])
def test_a_classic_schedule_that_turned_unreadable_is_not_replaced(transport, kind, save):
    async def run():
        device = _storing_device(transport, mode=2 if kind == "professional" else 1)
        lamp, send = device.client, device.client.send_now
        key = "native_pro_schedule" if kind == "professional" else "native_auto_schedule"
        await device.async_refresh_state(schedule=key)
        baseline = editor_schedule(device.values[key])

        async def overtaken(data, **options):
            # Three points, or a sunrise that ends after five hours: the light holds them, they are not read here.
            if kind == "professional":
                lamp.pro = bytes((3,)) + lamp.pro[1 : 1 + 3 * (lamp.count + 2)]
            else:
                lamp.auto = bytes((6, 0, 11, 0)) + lamp.auto[4:]
            await lamp.request_state()
            return await send(data, **options)

        lamp.send_now = overtaken
        with pytest.raises((ValueError, HomeAssistantError), match="Schedule changed|cannot be read"):
            if save == "action" and kind == "auto":
                await _act(device, "set_native_auto_schedule", schedule=_auto(device))
            elif save == "action":
                await _act(
                    device, "set_native_pro_schedule", points=_points(device, "06:00", "10:00", "18:00", "22:00")
                )
            elif kind == "auto":
                await async_save_schedule(device, kind, dict(baseline, day_levels=[77] * lamp.count), baseline=baseline)
            else:
                await async_save_schedule(
                    device, kind, [{**point, "channel_1": 77} for point in baseline], baseline=baseline
                )
        assert not lamp.sent and device.values[key] is None

    asyncio.run(run())


@pytest.mark.parametrize("save", ["card", "action"])
@pytest.mark.parametrize("transport", _LAMPS)
def test_a_schedule_read_before_the_connection_was_lost_is_not_written(transport, save):
    async def run():
        device = _storing_device(transport)
        lamp, send = device.client, device.client.send_now
        await device.async_refresh_state(schedule="native_auto_schedule")
        baseline = editor_schedule(device.values["native_auto_schedule"])

        async def reconnected(data, **options):
            # The connection dropped after the read and is back for the write.
            device.set_connected(False)
            device.set_connected(True)
            return await send(data, **options)

        lamp.send_now = reconnected
        with pytest.raises((ValueError, HomeAssistantError), match="connection to the light was lost"):
            if save == "action":
                await _act(device, "set_native_auto_schedule", schedule=_auto(device))
            else:
                await async_save_schedule(
                    device, "auto", dict(baseline, day_levels=[77] * lamp.count), baseline=baseline
                )
        assert not lamp.sent
        # Read again on the connection that is there now, it is saved.
        lamp.send_now = send
        await _act(device, "set_native_auto_schedule", schedule=_auto(device))
        assert lamp.sent

    asyncio.run(run())


def test_a_schedule_reported_in_parts_is_unknown_until_the_parts_fit():
    device = _storing_device("facebd")
    lamp = device.client
    # Parts of a schedule that was never complete say nothing.
    _notify(lamp, *protocol.WIFI_AUTO_KEYS[:4])
    assert device.values.get("native_auto_schedule") is None
    asyncio.run(device.async_refresh_state())
    revisions = dict(device._schedule_revisions)
    lamp.state.update({120: 5, 121: [360, 600, 720, 1080, 1320], 122: bytes([7] * 20)})
    _notify(lamp, 120)
    assert device.values["native_pro_schedule"] is None
    _notify(lamp, 121, 122)
    assert [point["minute"] for point in device.values["native_pro_schedule"]] == lamp.state[121]
    # Only a complete report counts as a fresh schedule.
    assert device._schedule_revisions == revisions


@pytest.mark.parametrize("transport", ["facebd", "mqtt", "spp"])
def test_a_preview_whose_start_was_cancelled_is_still_stopped(transport):
    async def run():
        device = _preview_device(transport)
        lamp, send, started = device.client, device.client.send_now, asyncio.Event()

        async def stuck(data, **options):
            await send(data, **options)
            started.set()
            await asyncio.Event().wait()

        lamp.send_now = stuck
        start = asyncio.create_task(device.async_start_preview())
        await started.wait()
        start.cancel()
        await asyncio.gather(start, return_exceptions=True)
        lamp.send_now = send
        assert await device.async_stop_preview()
        assert lamp.sent == list(_PREVIEW_FRAMES[transport][:2])

    asyncio.run(run())


@pytest.mark.parametrize("reachable", [True, False])
def test_stop_as_the_first_command_waits_until_the_protocol_is_known(reachable):
    async def run():
        device = _preview_device("spp")
        known = False

        async def connect(**_):
            nonlocal known
            known = reachable
            return reachable

        device._uses_spp_protocol = lambda: known
        device.client.ensure_connected = connect
        if reachable:
            await _act(device, "stop_preview")
        else:
            with pytest.raises(HomeAssistantError):
                await _act(device, "stop_preview")
        assert device.client.sent == ([_PREVIEW_FRAMES["spp"][1]] if reachable else [])
        assert device._preview_stop_owed is not reachable

    asyncio.run(run())


@pytest.mark.parametrize("schedule", ["auto", "professional"])
def test_card_adds_a_timed_effect_to_a_classic_light_that_reports_none(schedule):
    """As in FluvalConnect: a schedule without the six effect bytes means none is stored."""
    device = _storing_device("classic4", mode=1 if schedule == "auto" else 2)
    device.client.effect = b""
    asyncio.run(device.async_refresh_state(schedule="active"))
    payload = asyncio.run(_async_schedule_payload(_FakeHass(device), "entry_1"))
    assert payload["colour_editor"]["effects"] == []
    window = {**_THUNDER, "weekdays": ["monday"], "enabled": True}
    connection = _card(device, schedule="effects", value=[window], baseline=[])
    connection.send_result.assert_called_once_with(7, {"schedule": [window]})


@pytest.mark.parametrize("transport", ["facebd", "spp", "classic4"])
def test_a_command_sends_a_missed_preview_stop_again_once_connected(transport, caplog):
    async def run():
        device = _storing_device(transport)
        lamp, send = device.client, device.client.send_now
        stop = _PREVIEW_FRAMES[transport][1] if transport in _PREVIEW_FRAMES else _CLASSIC_STOP
        for missed in (1, 2):
            lamp.mode = lamp.state[protocol.SPP_MODE_KEY if transport == "spp" else protocol.WIFI_MODE_KEY] = 1
            await device.async_start_preview()
            stops = []

            async def lossy(data, **options):
                if data == stop:
                    stops.append(data)
                    if len(stops) <= missed:
                        return False
                return await send(data, **options)

            lamp.send_now = lossy
            # The command itself still goes through: a light must always be able to go dark.
            assert await device.async_select_option("mode", "manual")
            assert len(stops) == 2
            assert device._preview_stop_owed is (missed == 2)
            assert "did not take the preview stop" in caplog.text

    asyncio.run(run())


@pytest.mark.parametrize(
    "transport,kind,change,message",
    [
        ("mqtt", "auto", {"day_levels": [101] * 4}, "0 to 100"),
        ("spp", "auto", {"sunset": {"hour": 8, "minute": 0, "ramp": 60}}, "touch or overlap"),
        ("mqtt", "auto", {"sleep": {"hour": 23, "minute": 0, "ramp": 15}}, "hour and minute"),
        ("classic5", "professional", 11, "4 to 10 timepoints"),
        ("facebd", "professional", 13, "4 to 12 timepoints"),
        ("spp", "effects", [_THUNDER, {**_THUNDER, "weekdays": ["friday"]}], "at most 1 timed"),
        ("mqtt", "effects", [{**_THUNDER, "enabled": True, "effect": "Disco"}], "no effect named Disco"),
        ("classic5", "effects", [_THUNDER], "no timed effects"),
    ],
)
def test_bad_input_is_refused_without_connecting(transport, kind, change, message):
    """Connecting already sets the light's clock."""
    device = _storing_device(transport)
    device._async_ensure_client = AsyncMock(return_value=False)
    old = factory_schedules(device.spectrum_profile())["auto"].popitem()[1]
    point = {f"channel_{index}": 1 for index in range(1, device.client.count + 1)}
    value = {**old, **change} if kind == "auto" else change
    if kind == "professional":
        value = [{"minute": minute, **point} for minute in range(change)]
    with pytest.raises(ValueError, match=message):
        asyncio.run(async_save_schedule(device, kind, value))
    connection = _card(device, schedule=kind, value=value, baseline=old if kind == "auto" else [])
    assert re.search(message, connection.send_error.call_args.args[2])
    if kind == "auto":
        edit = {"target": "day", "levels": value["day_levels"]}
        times = {name: value[name] for name in ("sunrise", "sunset", "sleep")}
        connection = _card(device, command=1, schedule=kind, baseline=old, times=times, **edit)
        assert re.search(message, connection.send_error.call_args.args[2])
    device._async_ensure_client.assert_not_awaited()


def test_classic_effect_slot_that_cannot_be_read_is_not_overwritten():
    async def run():
        device = _storing_device("classic4")
        device.client.effect = bytes((0x8A, 20, 0, 20, 30, 99))
        with pytest.raises(HomeAssistantError, match="Unable to read"):
            await _act(device, "set_native_effect_schedule", windows=[_THUNDER])
        assert not device.client.sent

    asyncio.run(run())


def test_classic_save_is_not_confirmed_by_a_reply_without_the_schedule():
    async def run():
        device = _storing_device("classic4")
        lamp, send, before = device.client, device.client.send_now, device.client.auto

        async def lost(data, **options):
            await send(data, **options)
            await lamp.request_state()
            lamp.auto, lamp.mode = before, 0
            return True

        lamp.send_now = lost
        with pytest.raises(HomeAssistantError, match="readback failed"):
            await _act(device, "set_native_auto_schedule", schedule=_auto(device))
        assert len(lamp.sent) == 1

    asyncio.run(run())


@pytest.mark.parametrize("stop_fails", [False, True])
def test_a_failed_classic_preview_frame_ends_the_preview_on_the_light(stop_fails):
    async def run():
        device = _storing_device("classic4")
        lamp, send = device.client, device.client.send_now

        async def lossy(data, **options):
            await send(data, **options)
            return len(lamp.sent) == 1 or (len(lamp.sent) > 2 and not stop_fails)

        lamp.send_now = lossy
        with patch("custom_components.fluvalble.core.device.PREVIEW_TICK_SECONDS", 0):
            await device.async_start_preview()
            await device._preview_task
        assert [frame[1] for frame in lamp.sent] == [0x0B, 0x0B, 0x0C]
        assert not device.preview_running and device._preview_stop_owed is stop_fails

    asyncio.run(run())


@pytest.mark.parametrize("seen", [False, True])
@pytest.mark.parametrize("transport", ["facebd", "mqtt", "spp"])
def test_reload_of_the_effects_tab_waits_for_the_effects(transport, seen):
    async def run():
        device = _storing_device(transport)
        if seen:
            await device.async_refresh_state(schedule="active")
            assert device.values["native_effect_schedule"] == []
        lamp, request = device.client, device.client.request_state
        key = protocol.SPP_EFFECT_SCHEDULE_KEY if transport == "spp" else protocol.WIFI_SCHEDULED_EFFECT_KEY
        lamp.state[key] = bytes((0x8A, 20, 0, 20, 30, 3))

        async def piecemeal(*, state_validator, before_read):
            """Everything but the effects arrives first."""
            before_read()
            effects = lamp.state.pop(key)
            first = await request(state_validator=state_validator)
            lamp.state[key] = effects
            return first or await request(state_validator=state_validator)

        lamp.request_state = piecemeal
        payload = await _async_schedule_payload(_FakeHass(device), "entry_1", refresh=True, schedule="effects")
        assert payload["refresh_ok"] is True
        assert [window["start"] for window in payload["colour_editor"]["effects"]] == ["20:00"]

        # Once reported, a reload without them failed; a light that never reports them still shows the rest.
        del lamp.state[key]
        lamp.request_state = request
        for last, ok in ((device.values["native_effect_schedule"], False), (None, True)):
            device.values["native_effect_schedule"] = last
            payload = await _async_schedule_payload(_FakeHass(device), "entry_1", refresh=True, schedule="effects")
            assert payload["refresh_ok"] is ok

    asyncio.run(run())


def test_unused_effect_windows_do_not_fail_the_readback():
    window, other = bytes((0x8A, 20, 0, 20, 30, 3)), bytes((0x81, 9, 0, 10, 0, 1))
    for key in (protocol.WIFI_SCHEDULED_EFFECT_KEY, protocol.SPP_EFFECT_SCHEDULE_KEY):
        assert not protocol.state_mismatches({key: window.ljust(42, b"\0")}, {key: window})
        assert not protocol.state_mismatches({key: window}, {key: window.ljust(42, b"\0")})
        assert protocol.state_mismatches({key: window + other}, {key: window})
        assert protocol.state_mismatches({key: bytes(42)}, {key: window})
        assert protocol.state_mismatches({}, {key: bytes(6)})
        assert protocol.state_mismatches({key: b""}, {key: bytes(6)})
        assert protocol.state_mismatches({key: window + b"\0"}, {key: window})
    assert protocol.decode_wifi_effect_schedule({123: b""}) is None
    assert protocol.decode_spp_effect_schedule({15: b""}) is None
    assert protocol.state_mismatches({117: bytes(4)}, {117: bytes(5)})


@pytest.mark.parametrize(
    "stored,change,message",
    [
        # Sunrise 07:00-08:00, sunset 19:00-20:00.
        ({"sleep": "20:00"}, {"sunrise": ("07:30", 60)}, None),
        ({"sleep": "20:00"}, {"sunset": ("20:00", 30)}, "after sunset"),
        ({"sleep": "20:00"}, {"sleep": "07:00"}, "after sunset"),
        ({"sleep": "07:00"}, {"sunset": ("20:30", 60)}, None),
        ({"sleep": "07:00"}, {"sunrise": ("07:00", 90)}, "after sunset"),
        ({"sleep": "07:00"}, {"sunrise": ("06:30", 60)}, "after sunset"),
        ({"sleep": "22:00"}, {"sunset": ("22:30", 60)}, "after sunset"),
        ({"sleep": "22:00", "sunset": ("08:00", 60)}, {"sleep": None}, None),
        ({"sleep": "22:00", "sunset": ("08:00", 60)}, {"sleep": "23:00"}, None),
        ({"sleep": "22:00", "sunset": ("08:00", 60)}, {"sunset": ("08:00", 90)}, "touch or overlap"),
    ],
)
def test_card_edits_are_held_to_the_limits_of_the_changed_time(stored, change, message):
    """Card edits stay within the limits enforced by fixture firmware."""

    def clock(value):
        return value and {"hour": int(value[:2]), "minute": int(value[3:])}

    def times(changes):
        return {
            name: {**clock(value[0]), "ramp": value[1]} if isinstance(value, tuple) else clock(value)
            for name, value in changes.items()
        }

    old = {**times({"sunrise": ("07:00", 60), "sunset": ("20:00", 60), **stored})}
    old.update(day_levels=[1] * 4, night_levels=[0] * 4)
    new = {**old, **times(change)}
    options = {"channel_count": 4, "levels": [1] * 4, "target": "day"}
    changed = {name: new[name] for name in ("sunrise", "sunset", "sleep")}
    saves = (
        lambda: whole_schedule("auto", new, old, transport="facebd", channel_count=4, edit=True)[0],
        lambda: replace_schedule_colours(old, times=changed, **options),
    )
    for save in saves:
        if message:
            with pytest.raises(ValueError, match=message):
                save()
        else:
            assert save() == new


@pytest.mark.parametrize(
    "transport,ignored,sends",
    [("classic5", 1, 2), ("classic5", 4, 5), ("classic5", 5, 5), ("classic5", 0, 1), ("facebd", 1, 1)],
)
def test_a_schedule_a_first_generation_light_took_no_notice_of_is_sent_again(transport, ignored, sends):
    """A real 307 light dropped schedule packets without a word, at times twice in a row."""

    async def run():
        device = _storing_device(transport)
        lamp, send = device.client, device.client.send_now

        async def lossy(data, **options):
            lamp.deaf = len(lamp.sent) < ignored
            return await send(data, **options)

        lamp.send_now = lossy
        if sends > ignored:
            await _act(device, "set_native_auto_schedule", schedule=_auto(device))
            assert _native_schedule_readback(device)["auto"]["sunrise"] == "07:00"
        else:
            with pytest.raises(HomeAssistantError, match="did not confirm"):
                await _act(device, "set_native_auto_schedule", schedule=_auto(device))
        assert len(lamp.sent) == sends and len(set(lamp.sent)) == 1

    asyncio.run(run())


def test_a_mode_a_first_generation_light_took_no_notice_of_is_sent_once_more():
    async def run():
        device = _storing_device("classic5")
        lamp, send = device.client, device.client.send_now

        async def lossy(data, **options):
            ok = await send(data, **options)
            if data[1] == 0x02 and len(lamp.sent) > 1:
                lamp.mode = data[2]
            return ok

        lamp.send_now = lossy
        assert await device.async_select_option("mode", "professional")
        assert device.values["mode"] == "professional" and len(lamp.sent) == 2 and len(set(lamp.sent)) == 1

    asyncio.run(run())


def test_a_mode_sent_once_more_is_shown_when_the_read_after_it_is_not_answered():
    async def run():
        device = _storing_device("classic5")
        lamp, send, read = device.client, device.client.send_now, device.client.request_state

        async def lossy(data, **options):
            ok = await send(data, **options)
            if data[1] == 0x02 and len(lamp.sent) > 1:
                lamp.mode = data[2]
                lamp.request_state = AsyncMock(return_value=False)
            return ok

        lamp.send_now = lossy
        assert await device.async_select_option("mode", "professional")
        assert device.values["mode"] == "professional" and len(lamp.sent) == 2
        lamp.request_state = read

    asyncio.run(run())


@pytest.mark.parametrize("case", ["another schedule stored", "link lost"])
def test_a_schedule_is_not_sent_once_more_when_the_light_did_not_simply_ignore_it(case):
    async def run():
        device = _storing_device("classic5")
        lamp, send = device.client, device.client.send_now

        async def odd(data, **options):
            lamp.deaf = True
            ok = await send(data, **options)
            if case == "link lost":
                device.connection_losses += 1
            else:
                lamp.auto = bytes((5,)) + lamp.auto[1:]
            return ok

        lamp.send_now = odd
        with pytest.raises(HomeAssistantError):
            await _act(device, "set_native_auto_schedule", schedule=_auto(device))
        assert len(lamp.sent) == 1

    asyncio.run(run())
