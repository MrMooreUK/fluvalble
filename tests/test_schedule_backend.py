"""Tests for light actions and fixture-owned schedule readback."""

import asyncio
import inspect
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import pytest
import voluptuous as vol
from custom_components.fluvalble import (
    DOMAIN,
    FluvalRuntimeData,
    SERVICE_RECALL_MANUAL_PRESET,
    SERVICE_SAVE_MANUAL_PRESET,
    SERVICE_SET_CHANNELS,
    _register_services,
    _validate_manual_preset_slot,
    _native_schedule_readback,
    _normalize_effect_schedule,
    _async_schedule_payload,
)
from custom_components.fluvalble.core import protocol
from custom_components.fluvalble.core.device import Device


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

    assert source.count("integration: fluvalble") == 5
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


def test_only_everyday_control_services_are_registered():
    hass = _FakeHass(_make_device())
    _register_services(hass)
    assert {name for domain, name in hass.services.handlers if domain == DOMAIN} == {
        "set_channels",
        "recall_manual_preset",
        "save_manual_preset",
        "preview_native_schedule",
        "stop_preview",
    }


def test_readback_payload_does_not_load_or_write_local_schedules():
    device = _make_device()
    device.async_refresh_state = AsyncMock(return_value=True)
    hass = _FakeHass(device)
    payload = asyncio.run(_async_schedule_payload(hass, "entry_1"))
    assert set(payload) == {"entry_id", "fixture", "refresh_ok", "colour_editor"}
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

    async def request_state(self, *, state_validator=None):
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

    async def send_now(self, data, *, expected_state=None, verify=True, pace=True):
        assert not verify and not pace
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
def test_preview_is_stopped_before_any_other_command_and_ends_with_the_link(transport):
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
        task = device._preview_task
        device.set_connected(False)
        count = len(sent)
        await asyncio.sleep(0.25)
        assert not device.preview_running and task.done() and len(sent) == count

    asyncio.run(run())


def test_preview_refuses_manual_mode_without_sending():
    async def run():
        device = _preview_device("spp")
        device.values["mode"] = "manual"
        with pytest.raises(ValueError, match="Automatic or Professional"):
            await device.async_start_preview()
        assert not device.client.sent and not device.preview_running

    asyncio.run(run())
