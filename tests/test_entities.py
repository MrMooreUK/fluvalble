"""Tests for Home Assistant entity platform glue."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ColorMode,
)
from homeassistant.exceptions import HomeAssistantError

from custom_components.fluvalble import (
    DOMAIN,
    FluvalRuntimeData,
    binary_sensor,
    button,
    diagnostics,
    light,
    number,
    scene,
    select,
    sensor,
    switch,
)
from custom_components.fluvalble.core import protocol
from custom_components.fluvalble.core.device import Device


def _make_device(*, active_time: int = 120):
    now = datetime.now(UTC)
    device = Device(
        "AquaSky3.0_Test",
        config_data={
            "mac": "AA:BB:CC:DD:EE:FF",
            "model": "AquaSky Bluetooth LED",
            "product_id": 532,
        },
        active_time=active_time,
    )
    device.connected = True
    device._async_prepare_command = AsyncMock(return_value=True)
    device.conn_info["rssi"] = -70
    device.conn_info["rssi_updated_at"] = now
    device.conn_info["advertisement_source"] = "Aquarium USB adapter"
    device.conn_info["advertisement_source_address"] = "00:11:22:33:44:55"
    device.conn_info["advertisement_source_type"] = "usb"
    device.conn_info["advertisement_rssi"] = -82
    device.conn_info["advertisement_updated_at"] = now
    device.conn_info["active_connection_source"] = "fish"
    device.conn_info["active_connection_source_address"] = "66:77:88:99:AA:BB"
    device.conn_info["active_connection_source_type"] = "remote"
    device.conn_info["active_connection_connected_at"] = now
    device.conn_info["last_seen"] = now
    device.diagnostics["status"] = "ok"
    device.values.update(
        {
            "channel_1": 10,
            "channel_2": 20,
            "channel_3": 30,
            "channel_4": 40,
            "led_on_off": True,
            "mode": "manual",
        }
    )
    return device


def test_turn_off_only_sends_power_command():
    """Turning off must not introduce an intermediate colour write."""

    async def run():
        device = _make_device()
        device.async_set_switch = AsyncMock(return_value=True)
        device.async_apply_channels = AsyncMock()
        entity = light.FluvalLight(device, "light")
        await entity.async_turn_off()
        device.async_set_switch.assert_awaited_once_with("led_on_off", False)
        device.async_apply_channels.assert_not_awaited()
        assert not device.preview_running

    asyncio.run(run())


def test_create_entities_for_platforms():
    device = _make_device()

    mode_entities = select.create_entities(device)
    assert len(mode_entities) == 1
    assert mode_entities[0].attr == "mode"
    assert len(sensor.create_entities(device)) == 3
    assert len(button.create_entities(device)) == 3
    assert len(binary_sensor.create_entities(device)) == 1
    assert len(light.create_entities(device)) == 1
    assert [entity.attr for entity in scene.create_entities(device)] == [f"manual_preset_{n}" for n in range(1, 5)]
    channel_entities = number.create_entities(device)
    assert [entity._attr_name for entity in channel_entities] == [
        "Red",
        "Green",
        "Blue",
        "White",
    ]
    assert switch.create_entities(device) == []

    device.facebd = True
    assert len(switch.create_entities(device)) == 1


def test_classic_manual_presets_are_device_linked_scenes():
    device = Device(
        "AquaSky2.0_Test",
        config_data={"mac": "AA:BB:CC:DD:EE:FF", "product_id": 328},
    )
    device.connected = True
    device.conn_info["last_seen"] = datetime.now(UTC)
    device.values.update(
        {
            "led_on_off": True,
            "native_manual_presets": [[10, 20, 30, 40]] * 4,
        }
    )

    entities = scene.create_entities(device)

    assert [entity.slot for entity in entities] == [1, 2, 3, 4]
    assert [entity._attr_translation_key for entity in entities] == [
        "manual_preset_1",
        "manual_preset_2",
        "manual_preset_3",
        "manual_preset_4",
    ]
    assert [entity._attr_unique_id for entity in entities] == [
        "AABBCCDDEEFF_manual_preset_1",
        "AABBCCDDEEFF_manual_preset_2",
        "AABBCCDDEEFF_manual_preset_3",
        "AABBCCDDEEFF_manual_preset_4",
    ]
    assert all(entity._attr_device_info["identifiers"] == {(DOMAIN, "AA:BB:CC:DD:EE:FF")} for entity in entities)
    assert all(entity._attr_available for entity in entities)


def test_manual_preset_scene_requires_readback_and_light_on():
    device = Device(
        "AquaSky2.0_Test",
        config_data={"mac": "AA:BB:CC:DD:EE:FF", "product_id": 328},
    )
    device.connected = True
    device.conn_info["last_seen"] = datetime.now(UTC)
    entity = scene.FluvalManualPresetScene(device, 1)

    assert entity._attr_available is False

    device.values["native_manual_presets"] = [[10, 20, 30, 40]] * 4
    entity.internal_update()
    assert entity._attr_available is False

    device.values["led_on_off"] = True
    entity.internal_update()
    assert entity._attr_available is True


def test_manual_preset_scene_recalls_fixture_slot():
    asyncio.run(_async_test_manual_preset_scene_recalls_fixture_slot())


async def _async_test_manual_preset_scene_recalls_fixture_slot():
    device = Device(
        "AquaSky2.0_Test",
        config_data={"mac": "AA:BB:CC:DD:EE:FF", "product_id": 328},
    )
    device.connected = True
    device.values.update(
        {
            "led_on_off": True,
            "native_manual_presets": [[10, 20, 30, 40]] * 4,
        }
    )
    device.async_recall_manual_preset = AsyncMock(return_value=True)
    entity = scene.FluvalManualPresetScene(device, 3)

    await entity.async_activate()

    device.async_recall_manual_preset.assert_awaited_once_with(3)


def test_manual_preset_scene_surfaces_command_failure():
    asyncio.run(_async_test_manual_preset_scene_surfaces_command_failure())


async def _async_test_manual_preset_scene_surfaces_command_failure():
    device = Device(
        "AquaSky2.0_Test",
        config_data={"mac": "AA:BB:CC:DD:EE:FF", "product_id": 328},
    )
    device.connected = True
    device.values.update(
        {
            "led_on_off": True,
            "native_manual_presets": [[10, 20, 30, 40]] * 4,
        }
    )
    device.client = SimpleNamespace(last_error="fixture unavailable")
    device.async_recall_manual_preset = AsyncMock(return_value=False)
    entity = scene.FluvalManualPresetScene(device, 2)

    with pytest.raises(HomeAssistantError, match="fixture unavailable"):
        await entity.async_activate()


@pytest.mark.parametrize(
    ("product_id", "expected_names"),
    [
        (532, ["Red", "Green", "Blue", "White"]),
        (305, ["Pink", "Blue", "Cold White", "Pure White", "Warm White"]),
        (546, ["Pink", "Cyan", "Blue", "Purple", "Cold White"]),
    ],
)
def test_channel_controls_follow_apk_product_layout(product_id, expected_names):
    device = Device(
        "Fluval_Test",
        config_data={"mac": "AA:BB:CC:DD:EE:FF", "product_id": product_id},
    )
    device.connected = True
    device.conn_info["last_seen"] = datetime.now(UTC)

    entities = number.create_entities(device)

    assert [entity._attr_name for entity in entities] == expected_names
    assert all(entity._attr_native_min_value == 0 for entity in entities)
    assert all(entity._attr_native_max_value == 100 for entity in entities)
    assert all(entity._attr_native_step == 1 for entity in entities)
    assert all(entity._attr_native_unit_of_measurement == "%" for entity in entities)
    assert all(entity._attr_available for entity in entities)
    assert all(getattr(entity, "_attr_entity_category", None) is None for entity in entities)
    assert all(getattr(entity, "_attr_entity_registry_enabled_default", True) for entity in entities)


def test_channel_control_writes_exact_emitter_percentage():
    asyncio.run(_async_test_channel_control_writes_exact_emitter_percentage())


async def _async_test_channel_control_writes_exact_emitter_percentage():
    device = _make_device()
    device.async_set_value = AsyncMock(return_value=True)
    entity = number.FluvalChannelNumber(device, "channel_2")

    await entity.async_set_native_value(37)

    device.async_set_value.assert_awaited_once_with("channel_2", 37)


def test_channel_control_refreshes_light_with_new_best_fit_colour():
    asyncio.run(_async_test_channel_control_refreshes_light_with_new_best_fit_colour())


async def _async_test_channel_control_refreshes_light_with_new_best_fit_colour():
    device = _make_device()
    device.values.update(
        {
            "channel_1": 100,
            "channel_2": 0,
            "channel_3": 0,
            "channel_4": 0,
            "mode": "manual",
            "led_on_off": True,
        }
    )
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_channel_state = AsyncMock(return_value=True)
    light_entity = light.FluvalLight(device, "light")
    channel_entity = number.FluvalChannelNumber(device, "channel_2")
    device.updates_component.extend([light_entity.internal_update, channel_entity.internal_update])
    original_rgb = light_entity._attr_rgb_color

    await channel_entity.async_set_native_value(100)

    assert channel_entity._attr_native_value == 100
    assert light_entity._attr_rgb_color == device.aquasky_rgb_255()
    assert light_entity._attr_rgb_color != original_rgb
    device._async_send_channel_state.assert_awaited_once()


def test_channel_control_surfaces_ble_command_failure():
    asyncio.run(_async_test_channel_control_surfaces_ble_command_failure())


async def _async_test_channel_control_surfaces_ble_command_failure():
    device = _make_device()
    device.client = SimpleNamespace(last_error="fixture unavailable", command_write_uuid=None)
    device.async_set_value = AsyncMock(return_value=False)
    entity = number.FluvalChannelNumber(device, "channel_1")

    with pytest.raises(HomeAssistantError, match="fixture unavailable"):
        await entity.async_set_native_value(25)


def test_empty_effect_list_uses_typed_empty_feature_flag():
    """HA 2026.9 requires supported_features to remain an IntFlag value."""
    device = Device(
        "Fluval Plant 3.0",
        config_data={
            "mac": "AA:BB:CC:DD:EE:FF",
            "product_id": 305,
        },
    )

    entity = light.create_entities(device)[0]

    assert entity._attr_supported_color_modes == {ColorMode.RGB}
    assert entity._attr_supported_features == light.LightEntityFeature(0)
    assert isinstance(entity._attr_supported_features, light.LightEntityFeature)


def test_identify_button_routes_to_device_command():
    async def run_test():
        device = _make_device()
        device.async_identify = AsyncMock(return_value=True)
        entity = button.FluvalIdentifyButton(device, "identify")

        await entity.async_press()

        device.async_identify.assert_awaited_once_with()

    asyncio.run(run_test())


def test_daylight_saving_switch_uses_facebd_readback_and_command():
    asyncio.run(_async_test_daylight_saving_switch_uses_facebd_readback_and_command())


async def _async_test_daylight_saving_switch_uses_facebd_readback_and_command():
    device = _make_device()
    device.facebd = True
    device.values["daylight_saving_time"] = False
    device.async_set_daylight_saving_time = AsyncMock(return_value=True)
    entity = switch.FluvalDaylightSavingSwitch(device, "daylight_saving_time")

    entity.internal_update()
    assert entity._attr_available is True
    assert entity._attr_is_on is False

    await entity.async_turn_on()
    device.async_set_daylight_saving_time.assert_awaited_once_with(True)


def test_daylight_saving_switch_waits_for_fixture_readback():
    device = _make_device()
    device.facebd = True
    entity = switch.FluvalDaylightSavingSwitch(device, "daylight_saving_time")

    entity.internal_update()

    assert entity._attr_available is False
    assert entity._attr_is_on is None


def test_select_internal_update_and_select_option():
    asyncio.run(_async_test_select_internal_update_and_select_option())


async def _async_test_select_internal_update_and_select_option():
    device = _make_device()
    entity = select.FluvalSelect(device, "mode")
    device.async_select_option = AsyncMock(return_value=True)

    entity.internal_update()
    await entity.async_select_option("automatic")

    assert "manual" in entity._attr_options
    assert entity._attr_current_option == "automatic"
    device.async_select_option.assert_awaited_once_with("mode", "automatic")


def test_diagnostic_entities_update_from_device_attributes():
    device = _make_device()

    connection = binary_sensor.FluvalSensor(device, "connection")
    rssi = sensor.FluvalSensor(device, "rssi")
    last_seen = sensor.FluvalSensor(device, "last_seen")
    connection_source = sensor.FluvalSensor(device, "active_connection_source")

    assert rssi._attr_entity_registry_enabled_default is True
    assert last_seen._attr_entity_registry_enabled_default is True

    connection.internal_update()
    rssi.internal_update()
    last_seen.internal_update()
    connection_source.internal_update()

    assert connection._attr_is_on is True
    assert rssi._attr_available is True
    assert rssi._attr_native_value == -70
    assert rssi._attr_state_class.value == "measurement"
    assert rssi._attr_extra_state_attributes == {
        "last_updated": device.conn_info["rssi_updated_at"],
    }
    assert last_seen._attr_native_value == device.conn_info["last_seen"]
    assert connection_source._attr_native_value == "fish"
    assert connection_source._attr_icon == "mdi:bluetooth"
    assert "source_address" not in connection_source._attr_extra_state_attributes
    assert connection_source._attr_extra_state_attributes["source_type"] == "remote"
    assert connection_source._attr_extra_state_attributes["gatt_connected"] is True

    device.connected = False
    rssi.internal_update()
    assert rssi._attr_available is True
    assert rssi._attr_native_value == -70


def test_diagnostics_are_enabled_without_persistent_mode():
    device = _make_device()
    rssi = sensor.FluvalSensor(device, "rssi")
    last_seen = sensor.FluvalSensor(device, "last_seen")
    assert rssi._attr_entity_registry_enabled_default is True
    assert last_seen._attr_entity_registry_enabled_default is True
    assert rssi._attr_native_value == -70
    assert last_seen._attr_translation_key == "last_seen"
    assert last_seen._attr_native_value == device.conn_info["last_seen"]
    assert not hasattr(device, "is_persistent_connection")


def test_finite_connection_uses_last_seen():
    device = _make_device(active_time=1)

    last_seen = sensor.FluvalSensor(device, "last_seen")

    assert last_seen._attr_translation_key == "last_seen"
    assert last_seen._attr_native_value == device.conn_info["last_seen"]


def test_downloadable_diagnostics_redact_identifiers_but_keep_protocol_fields():
    report = diagnostics._redact_diagnostics(
        {
            "configured_mac": "AA:BB:CC:DD:EE:FF",
            "name": "PlantPro_AABBCC",
            "connection_info": {
                "mac": "AA:BB:CC:DD:EE:FF",
                "active_connection_source": "Fish room proxy",
                "active_connection_source_address": "11:22:33:44:55:66",
                "advertisement_source": "USB adapter",
                "advertisement_source_address": "66:55:44:33:22:11",
                "service_uuids": ["0000fff0-0000-1000-8000-00805f9b34fb"],
                "manufacturer_data": {"12592": "secret"},
            },
            "channel_count": 4,
        }
    )

    assert report["configured_mac"] == diagnostics.REDACTED
    assert report["name"] == diagnostics.REDACTED
    assert report["connection_info"]["mac"] == diagnostics.REDACTED
    assert report["connection_info"]["active_connection_source"] == diagnostics.REDACTED
    assert report["connection_info"]["active_connection_source_address"] == diagnostics.REDACTED
    assert report["connection_info"]["advertisement_source"] == diagnostics.REDACTED
    assert report["connection_info"]["advertisement_source_address"] == diagnostics.REDACTED
    assert report["connection_info"]["manufacturer_data"] == diagnostics.REDACTED
    assert report["connection_info"]["service_uuids"] == ["0000fff0-0000-1000-8000-00805f9b34fb"]
    assert report["channel_count"] == 4


def test_downloadable_diagnostics_do_not_touch_ble():
    asyncio.run(_async_test_downloadable_diagnostics_do_not_touch_ble())


async def _async_test_downloadable_diagnostics_do_not_touch_ble():
    device = _make_device()
    device.hass = None
    client = MagicMock(
        profile="classic",
        wifi_facebd=False,
        plant_pro_spp=False,
        raw_facebd=False,
        command_write_uuid="00001001-0000-1000-8000-00805f9b34fb",
        notify_uuids=["00001002-0000-1000-8000-00805f9b34fb"],
        last_error=None,
        last_write_targets=[],
        last_write_verified=True,
    )
    client.disconnect = AsyncMock()
    client.request_state = AsyncMock()
    device.client = client
    entry = SimpleNamespace(
        entry_id="private-entry-id",
        title="Kitchen Aquarium",
        unique_id="AA:BB:CC:DD:EE:FF",
        data={"mac": "AA:BB:CC:DD:EE:FF"},
        options={"active_time": 0},
        runtime_data=SimpleNamespace(device=device),
    )

    with patch(
        "custom_components.fluvalble.core.device.BleakScanner.find_device_by_address",
        new=AsyncMock(),
    ) as scanner:
        report = await diagnostics._build_report(entry)

    client.disconnect.assert_not_awaited()
    client.request_state.assert_not_awaited()
    scanner.assert_not_awaited()
    assert report["entry"]["entry_id"] == diagnostics.REDACTED
    assert report["entry"]["title"] == diagnostics.REDACTED
    assert report["entry"]["unique_id"] == diagnostics.REDACTED
    assert report["entry"]["data"]["mac"] == diagnostics.REDACTED
    assert report["model"] == device.model_name
    assert report["channel_count"] == 4
    assert report["active_connection"]["source"] == diagnostics.REDACTED
    assert report["active_connection"]["source_name"] == diagnostics.REDACTED
    assert report["active_connection"]["source_type"] == "remote"
    assert report["latest_advertisement"]["source"] == diagnostics.REDACTED
    assert report["latest_advertisement"]["source_name"] == diagnostics.REDACTED
    assert report["active_connection"]["rssi"] == -70
    assert report["latest_advertisement"]["rssi"] == -82


def test_diagnostics_support_legacy_runtime_storage():
    asyncio.run(_async_test_diagnostics_support_legacy_runtime_storage())


async def _async_test_diagnostics_support_legacy_runtime_storage():
    fluval = SimpleNamespace(async_collect_diagnostics=AsyncMock(return_value={"status": "ok"}))
    entry = SimpleNamespace(
        entry_id="private-entry-id",
        title="Kitchen Aquarium",
        unique_id="AA:BB:CC:DD:EE:FF",
        data={"mac": "AA:BB:CC:DD:EE:FF"},
        options={},
    )
    hass = SimpleNamespace(data={DOMAIN: {entry.entry_id: FluvalRuntimeData(device=fluval)}})

    report = await diagnostics._build_report(entry, hass)

    fluval.async_collect_diagnostics.assert_awaited_once_with()
    assert report["status"] == "ok"


def test_light_internal_update_and_actions():
    asyncio.run(_async_test_light_internal_update_and_actions())


async def _async_test_light_internal_update_and_actions():
    device = _make_device()
    entity = light.FluvalLight(device, "light")
    device.async_apply_light_channels = AsyncMock(return_value=True)
    device.async_set_switch = AsyncMock(return_value=True)
    device.values["led_on_off"] = False

    entity.internal_update()
    await entity.async_turn_on(**{ATTR_BRIGHTNESS: 128, ATTR_RGB_COLOR: (0, 255, 0)})
    await entity.async_turn_off()

    assert entity._attr_is_on is False
    device.async_apply_light_channels.assert_awaited_once_with(
        {
            "channel_1": 31,
            "channel_2": 50,
            "channel_3": 0,
            "channel_4": 0,
        }
    )
    device.async_set_switch.assert_awaited_once_with("led_on_off", False)


def test_aquasky_mauve_does_not_enable_white_channel():
    asyncio.run(_async_test_aquasky_mauve_does_not_enable_white_channel())


async def _async_test_aquasky_mauve_does_not_enable_white_channel():
    device = _make_device()
    entity = light.FluvalLight(device, "light")
    device.async_apply_light_channels = AsyncMock(return_value=True)

    await entity.async_turn_on(**{ATTR_BRIGHTNESS: 255, ATTR_RGB_COLOR: (215, 150, 255)})

    device.async_apply_light_channels.assert_awaited_once_with(
        {
            "channel_1": 90,
            "channel_2": 32,
            "channel_3": 100,
            "channel_4": 0,
        }
    )


def test_aquasky_neutral_rgb_uses_only_white_channel():
    asyncio.run(_async_test_aquasky_neutral_rgb_uses_only_white_channel())


async def _async_test_aquasky_neutral_rgb_uses_only_white_channel():
    device = _make_device()
    entity = light.FluvalLight(device, "light")
    device.async_apply_light_channels = AsyncMock(return_value=True)

    await entity.async_turn_on(**{ATTR_BRIGHTNESS: 128, ATTR_RGB_COLOR: (255, 255, 255)})

    device.async_apply_light_channels.assert_awaited_once_with(
        {
            "channel_1": 0,
            "channel_2": 0,
            "channel_3": 0,
            "channel_4": 50,
        }
    )
    assert device.light_brightness_255() == 128
    assert entity._attr_supported_color_modes == {ColorMode.RGB}
    assert entity._attr_color_mode is ColorMode.RGB
    assert entity._attr_rgb_color == (255, 255, 255)


def test_marine_light_uses_standard_rgb_control_for_all_five_channels():
    asyncio.run(_async_test_marine_light_uses_standard_rgb_control_for_all_five_channels())


async def _async_test_marine_light_uses_standard_rgb_control_for_all_five_channels():
    device = Device(
        "Reef4_Test",
        config_data={
            "mac": "AA:BB:CC:DD:EE:FF",
            "model": "Bluetooth LED",
            "product_id": 546,
        },
    )
    device.connected = True
    device.async_apply_light_channels = AsyncMock(return_value=True)
    device._async_prepare_command = AsyncMock(return_value=True)
    entity = light.FluvalLight(device, "light")

    assert entity._attr_color_mode == ColorMode.RGB
    assert entity._attr_supported_color_modes == {ColorMode.RGB}

    await entity.async_turn_on(**{ATTR_BRIGHTNESS: 255, ATTR_RGB_COLOR: (255, 0, 255)})

    device.async_apply_light_channels.assert_awaited_once_with(
        {
            "channel_1": 100,
            "channel_2": 0,
            "channel_3": 0,
            "channel_4": 0,
            "channel_5": 10,
        }
    )


def test_light_entity_handles_power_only_actions():
    asyncio.run(_async_test_light_entity_handles_power_only_actions())


async def _async_test_light_entity_handles_power_only_actions():
    device = _make_device()
    device.values["led_on_off"] = False
    device.async_set_switch = AsyncMock(return_value=True)
    entity = light.FluvalLight(device, "light")

    await entity.async_turn_on()
    await entity.async_turn_off()

    assert device.async_set_switch.await_args_list[0].args == ("led_on_off", True)
    assert device.async_set_switch.await_args_list[1].args == ("led_on_off", False)


def test_light_entity_surfaces_ble_command_failures():
    asyncio.run(_async_test_light_entity_surfaces_ble_command_failures())


async def _async_test_light_entity_surfaces_ble_command_failures():
    device = _make_device()
    device.client = SimpleNamespace(
        last_error="connect failed: fixture unavailable",
        command_write_uuid=None,
    )
    device.async_set_switch = AsyncMock(return_value=False)
    entity = light.FluvalLight(device, "light")

    with pytest.raises(HomeAssistantError, match="connect failed: fixture unavailable") as raised:
        await entity.async_turn_off()

    assert raised.value.translation_domain == "fluvalble"
    assert raised.value.translation_key == "command_failed"
    assert raised.value.translation_placeholders == {"error": "connect failed: fixture unavailable"}


def test_non_light_entities_surface_ble_command_failures():
    asyncio.run(_async_test_non_light_entities_surface_ble_command_failures())


async def _async_test_non_light_entities_surface_ble_command_failures():
    device = _make_device()
    device.client = SimpleNamespace(
        last_error="write failed: fixture unavailable",
        command_write_uuid=None,
    )
    device.facebd = True
    device.values["daylight_saving_time"] = False
    device.async_select_option = AsyncMock(return_value=False)
    device.async_set_daylight_saving_time = AsyncMock(return_value=False)
    device.async_identify = AsyncMock(return_value=False)
    device.async_sync_clock = AsyncMock(return_value=False)

    actions = (
        select.FluvalSelect(device, "mode").async_select_option("automatic"),
        switch.FluvalDaylightSavingSwitch(
            device,
            "daylight_saving_time",
        ).async_turn_on(),
        button.FluvalIdentifyButton(device, "identify").async_press(),
        button.FluvalSyncClockButton(device, "sync_clock").async_press(),
    )

    for action in actions:
        with pytest.raises(HomeAssistantError, match="write failed: fixture unavailable") as raised:
            await action
        assert raised.value.translation_domain == "fluvalble"
        assert raised.value.translation_key == "command_failed"
        assert raised.value.translation_placeholders == {"error": "write failed: fixture unavailable"}


def test_light_exposes_and_routes_classic_native_effects():
    asyncio.run(_async_test_light_exposes_and_routes_classic_native_effects())


async def _async_test_light_exposes_and_routes_classic_native_effects():
    device = _make_device()
    device.conn_info["service_uuids"] = ["00001002-0000-1000-8000-00805f9b34fb"]
    device.async_set_effect = AsyncMock(return_value=True)
    device.async_stop_effect = AsyncMock(return_value=True)
    entity = light.FluvalLight(device, "light")

    assert entity._attr_effect_list == [
        "off",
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

    await entity.async_turn_on(**{ATTR_EFFECT: "Lightning"})
    device.async_set_effect.assert_awaited_once_with("Lightning")

    await entity.async_turn_on(**{ATTR_EFFECT: "off"})
    device.async_stop_effect.assert_awaited_once()

    device.values["effect"] = "Lightning"
    entity.internal_update()
    assert entity._attr_effect == "Lightning"
    assert entity._attr_color_mode is light.ColorMode.ONOFF
    assert entity._attr_brightness is None
    assert entity._attr_rgb_color is None
    assert entity._attr_rgbw_color is None


def test_light_exposes_facebd_native_effects():
    device = _make_device()
    device.conn_info["service_uuids"] = ["facebd00-0000-1000-8000-00805f9b34fb"]
    device.facebd = True
    entity = light.FluvalLight(device, "light")

    assert entity._attr_effect_list == [
        "off",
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


def test_entity_subscribes_and_unregisters_update_handler_in_ha_lifecycle():
    device = _make_device()
    device.register_update = MagicMock()
    device.deregister_update = MagicMock()
    entity = light.FluvalLight(device, "light")

    async def run_test():
        assert device.register_update.call_count == 0
        await entity.async_added_to_hass()
        device.register_update.assert_called_once_with("light", entity._update_handler)

        await entity.async_will_remove_from_hass()

    asyncio.run(run_test())
    device.deregister_update.assert_called_once_with("light", entity._update_handler)


def test_entity_reload_cycle_leaves_no_stale_update_handlers():
    device = _make_device()

    async def run_test():
        first = light.FluvalLight(device, "light")
        assert first._update_handler not in device.updates_component
        await first.async_added_to_hass()
        assert device.updates_component == [first._update_handler]
        await first.async_will_remove_from_hass()
        assert device.updates_component == []

        second = light.FluvalLight(device, "light")
        await second.async_added_to_hass()
        assert device.updates_component == [second._update_handler]
        await second.async_will_remove_from_hass()
        assert device.updates_component == []

    asyncio.run(run_test())


def test_controls_remain_available_when_recently_seen_but_not_connected():
    device = _make_device()
    device.connected = False
    device.client = None
    device.conn_info["last_seen"] = datetime(2026, 1, 1, tzinfo=UTC)

    select_entity = select.FluvalSelect(device, "mode")
    light_entity = light.FluvalLight(device, "light")

    assert select_entity._attr_available is True
    assert light_entity._attr_available is True


def test_connection_changes_refresh_control_entities():
    device = _make_device()
    device.connected = False
    light.FluvalLight(device, "light")
    handler = MagicMock()
    device.updates_component.append(handler)

    device.set_connected(True)

    handler.assert_called_once()


def test_unique_id_and_identifiers_are_uppercase_for_mixed_case_mac():
    device = _make_device()
    device.address = "aa:bb:cc:dd:ee:ff"
    device.firmware_version = "14"
    entity = light.FluvalLight(device, "light")

    assert entity._attr_unique_id == "AABBCCDDEEFF_light"
    assert entity._attr_device_info["identifiers"] == {("fluvalble", "AA:BB:CC:DD:EE:FF")}
    assert ("bluetooth", "AA:BB:CC:DD:EE:FF") in entity._attr_device_info["connections"]
    assert entity._attr_device_info["sw_version"] == "14"


def test_reported_firmware_updates_standard_device_registry_info():
    import custom_components.fluvalble as integration

    device = _make_device()
    device.firmware_version = "14"
    registry_device = SimpleNamespace(id="device_1", sw_version=None)
    registry = MagicMock()
    registry.async_get_device_by_identifier.return_value = registry_device

    with patch.object(integration.dr, "async_get", return_value=registry, create=True):
        integration._sync_firmware_version_to_device_registry(MagicMock(), SimpleNamespace(entry_id="entry_1"), device)

    registry.async_get_device_by_identifier.assert_called_once_with(("fluvalble", "AA:BB:CC:DD:EE:FF"), "entry_1")
    registry.async_update_device.assert_called_once_with("device_1", sw_version="14")


def test_product_identity_updates_config_entry_and_device_registry():
    import custom_components.fluvalble as integration

    device = _make_device()
    device.product_id = 328
    device.model = "Aquasky 750mm"
    entry = SimpleNamespace(entry_id="entry_1", data={"mac": device.mac})
    hass = MagicMock()
    registry_device = SimpleNamespace(id="device_1", model="AquaSky Bluetooth LED")
    registry = MagicMock()
    registry.async_get_device_by_identifier.return_value = registry_device

    with patch.object(integration.dr, "async_get", return_value=registry, create=True):
        integration._sync_product_identity(hass, entry, device)

    hass.config_entries.async_update_entry.assert_called_once_with(
        entry,
        data={"mac": device.mac, "product_id": 328, "model": "Aquasky 750mm"},
    )
    registry.async_update_device.assert_called_once_with("device_1", model="Aquasky 750mm")


def test_connection_mode_sensor_is_not_created():
    device = _make_device()
    assert "connection_mode" not in device.sensors()
    assert {entity.attr for entity in sensor.create_entities(device)} == {
        "rssi",
        "last_seen",
        "active_connection_source",
    }


def test_registry_lookup_older_ha_is_scoped_to_config_entry():
    import custom_components.fluvalble as integration

    device = _make_device()
    entry = SimpleNamespace(entry_id="entry_1")
    registry = SimpleNamespace()
    own = SimpleNamespace(identifiers={("fluvalble", device.mac.upper())})
    unrelated = SimpleNamespace(identifiers={("fluvalble", "11:22:33:44:55:66")})
    with patch.object(
        integration.dr, "async_entries_for_config_entry", return_value=[unrelated, own], create=True
    ) as lookup:
        assert integration._registry_device_for_entry(registry, entry, device) is own
        lookup.assert_called_once_with(registry, "entry_1")
    with patch.object(integration.dr, "async_entries_for_config_entry", return_value=[unrelated], create=True):
        assert integration._registry_device_for_entry(registry, entry, device) is None


def _classic_after_effect_off():
    """A 328 running an effect over a 20/40/60/80 mix, then turned off; returns sent packets too."""
    device = _make_device()
    device.product_id = 328
    device.client = SimpleNamespace(command_write_uuid="00001001-0000-1000-8000-00805f9b34fb", last_error=None)
    device.values.update(channel_1=20, channel_2=40, channel_3=60, channel_4=80)
    device.async_refresh_state = AsyncMock(return_value=True)
    device._fresh_manual_bank = lambda revisions: True
    device.async_try_classic_power_on = AsyncMock(return_value=None)
    packets = []

    async def send(packet, *, still_valid=None):
        assert still_valid is None or still_valid()
        packets.append(packet)
        return True

    device._async_send_packet = AsyncMock(side_effect=send)
    entity = light.FluvalLight(device, "light")

    async def run():
        assert await device.async_set_effect("Full moon")
        await entity.async_turn_off()
        packets.clear()

    return device, entity, packets, run


def _classic_manual_state(effect_id, levels, *, power=True):
    """One decrypted 4-channel Manual readback."""
    body = bytes([0, power, effect_id])
    body += b"".join((level * 10).to_bytes(2, "little") for level in levels) + bytes(16)
    packet = protocol.OLD_READ_PARAMS + body
    checksum = 0
    for byte in packet:
        checksum ^= byte
    return packet + bytes([checksum])


def test_off_counts_when_the_light_reported_on_while_its_effect_was_cleared():
    async def scenario():
        device, entity, packets, _ = _classic_after_effect_off()
        device.values["led_on_off"] = True
        assert await device.async_set_effect("Full moon")
        packets.clear()

        async def send(packet, **_):
            packets.append(packet)
            if packet == protocol.old_all_zone_packet([0] * 4):
                assert device.decode_update_packet(_classic_manual_state(0, [0] * 4))
            return True

        device._async_send_packet = AsyncMock(side_effect=send)
        await entity.async_turn_off()
        assert packets == [protocol.old_all_zone_packet([0] * 4), protocol.old_switch_packet(False)]
        assert device.values["led_on_off"] is False

    asyncio.run(scenario())


def test_an_effect_does_not_trust_the_mix_from_before_another_mode():
    """Manual was selected again, but the light did not answer from there."""

    async def scenario():
        device, _, _, _ = _classic_after_effect_off()
        del device._fresh_manual_bank
        assert device.decode_update_packet(_classic_manual_state(0, [20, 40, 60, 80]))
        automatic = bytes((0x68, 5, 1, 6, 0, 6, 30)) + bytes(4) + bytes((20, 0, 20, 30)) + bytes(4 + 3 + 6)
        assert device.decode_update_packet(protocol.old_packet(automatic))
        device.values.update(mode="manual", effect=None)
        device.async_refresh_state = AsyncMock(return_value=False)
        assert not await device.async_set_effect("Full moon")
        assert device.diagnostics["status"] == "manual_channels_unavailable"

    asyncio.run(scenario())


def test_mix_set_in_the_app_replaces_the_one_remembered_for_an_effect():
    async def scenario():
        device, entity, packets, _ = _classic_after_effect_off()
        assert await device.async_set_effect("Full moon")
        assert device.decode_update_packet(_classic_manual_state(0, [90, 0, 0, 0]))
        assert device.decode_update_packet(_classic_manual_state(2, [90, 0, 0, 0]))
        await entity.async_turn_off()
        packets.clear()
        await entity.async_turn_on()
        assert packets == [protocol.old_switch_packet(True), protocol.old_all_zone_packet([90, 0, 0, 0])]

    asyncio.run(scenario())


def test_effect_start_remembers_the_mix_its_own_power_readback_reports():
    async def scenario():
        device, _, _, _ = _classic_after_effect_off()

        async def send(packet, *, still_valid=None):
            assert still_valid is None or still_valid()
            if packet == protocol.old_switch_packet(True):
                device.decode_update_packet(_classic_manual_state(0, [90, 0, 0, 0]))
            return True

        device._async_send_packet = AsyncMock(side_effect=send)
        device.values["led_on_off"] = False
        assert await device.async_set_effect("Full moon")
        assert device._effect_restore_channels == {"channel_1": 90, "channel_2": 0, "channel_3": 0, "channel_4": 0}

    asyncio.run(scenario())


def test_effect_start_remembers_the_mix_reported_just_before_it():
    async def scenario():
        device, entity, packets, _ = _classic_after_effect_off()
        send = device._async_send_packet.side_effect
        effect = protocol.old_weather_effect_packet(device._native_effect_id("Full moon"))

        async def overtaken(packet, *, still_valid=None):
            if packet == effect:
                device.decode_update_packet(_classic_manual_state(0, [90, 0, 0, 0]))
                assert await send(packet, still_valid=still_valid)
                return device.decode_update_packet(_classic_manual_state(effect[2], [0] * 4))
            return await send(packet, still_valid=still_valid)

        device._async_send_packet.side_effect = overtaken
        assert await device.async_set_effect("Full moon")
        await entity.async_turn_off()
        packets.clear()
        await entity.async_turn_on()
        assert packets == [protocol.old_switch_packet(True), protocol.old_all_zone_packet([90, 0, 0, 0])]

    asyncio.run(scenario())


def test_an_effect_is_not_sent_to_a_light_that_just_left_manual_mode():
    async def scenario():
        device, _, packets, _ = _classic_after_effect_off()

        async def switched(packet, *, still_valid=None):
            if still_valid is not None:
                device.values["mode"] = "automatic"
                return still_valid()
            return True

        device._async_send_packet.side_effect = switched
        assert not await device.async_set_effect("Full moon")
        assert not device.values.get("effect")

    asyncio.run(scenario())


def test_the_remembered_mix_gives_way_to_one_reported_just_before_it_is_sent():
    async def scenario():
        device, entity, packets, run = _classic_after_effect_off()
        await run()
        send = device._async_send_packet.side_effect

        async def overtaken(packet, *, still_valid=None):
            if still_valid is not None:
                device.decode_update_packet(_classic_manual_state(0, [90, 0, 0, 0]))
                return still_valid()
            return await send(packet)

        device._async_send_packet.side_effect = overtaken
        await entity.async_turn_on()
        assert packets == [protocol.old_switch_packet(True)]
        assert [device.values[c] for c in device.numbers()] == [90, 0, 0, 0]
        assert device.effect_off_mix is None

    asyncio.run(scenario())


def test_effect_started_from_automatic_keeps_the_manual_mix():
    """A classic light reports the Manual channels in Manual mode only, and answers reads, not writes."""

    async def scenario():
        device, entity, packets, _ = _classic_after_effect_off()
        del device._fresh_manual_bank
        device.values.update(mode="automatic", **dict.fromkeys(device.numbers(), 0))

        async def refresh(**_):
            return device.decode_update_packet(_classic_manual_state(0, [20, 40, 60, 80]))

        device.async_refresh_state = AsyncMock(side_effect=refresh)
        assert await device.async_set_effect("Full moon")
        device.async_refresh_state.assert_awaited_once()
        await entity.async_turn_off()
        packets.clear()
        await entity.async_turn_on()
        assert packets == [protocol.old_switch_packet(True), protocol.old_all_zone_packet([20, 40, 60, 80])]

    asyncio.run(scenario())


def test_all_zero_request_after_effect_off_forgets_the_mix():
    async def scenario():
        device, entity, packets, run = _classic_after_effect_off()
        await run()
        assert await device.async_set_channels(dict.fromkeys(device.numbers(), 0))
        packets.clear()
        await entity.async_turn_on()
        assert protocol.old_all_zone_packet([20, 40, 60, 80]) not in packets

    asyncio.run(scenario())


def test_the_mix_survives_an_on_that_the_light_reports_as_dark():
    async def scenario():
        device, entity, packets, run = _classic_after_effect_off()
        await run()
        send = device._async_send_packet.side_effect

        async def dark(packet, **options):
            device.decode_update_packet(_classic_manual_state(0, [0, 0, 0, 0], power=False))
            return await send(packet, **options)

        device._async_send_packet.side_effect = dark
        await entity.async_turn_on()
        device._async_send_packet.side_effect = send
        packets.clear()
        await entity.async_turn_on()
        assert packets == [protocol.old_switch_packet(True), protocol.old_all_zone_packet([20, 40, 60, 80])]
        assert device.effect_off_mix is None

    asyncio.run(scenario())


@pytest.mark.parametrize("path", ["light", "switch", "effect_again", "dark_readback"])
def test_plain_on_after_effect_off_restores_the_users_mix(path):
    async def scenario():
        device, entity, packets, run = _classic_after_effect_off()
        await run()
        if path == "dark_readback":
            assert device.decode_update_packet(_classic_manual_state(0, [0, 0, 0, 0], power=False))
        if path == "effect_again":
            assert await device.async_set_effect("Lightning")
            await entity.async_turn_off()
            packets.clear()
        if path == "switch":
            assert await device.async_set_switch("led_on_off", True)
        else:
            await entity.async_turn_on()
        assert packets == [protocol.old_switch_packet(True), protocol.old_all_zone_packet([20, 40, 60, 80])]
        assert [device.values[c] for c in device.numbers()] == [20, 40, 60, 80]
        assert device.effect_off_mix is None

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("kwargs", "levels"),
    [({ATTR_BRIGHTNESS: 102}, [10, 20, 30, 40]), ({ATTR_RGB_COLOR: (255, 0, 0)}, None)],
)
def test_explicit_colour_or_brightness_wins_after_effect_off(kwargs, levels):
    async def scenario():
        device, entity, packets, run = _classic_after_effect_off()
        await run()
        expected = levels or list(device.channels_from_aquasky_rgb((255, 0, 0), 255).values())
        await entity.async_turn_on(**kwargs)
        assert packets == [protocol.old_switch_packet(True), protocol.old_all_zone_packet(expected)]
        assert device.effect_off_mix is None

    asyncio.run(scenario())
