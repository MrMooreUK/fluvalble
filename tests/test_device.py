"""Tests for Fluval device schedule and channel behavior."""

import asyncio
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from custom_components.fluvalble.core import (
    LAMP_PROFILE_AQUASKY,
    LAMP_PROFILE_AQUASKY3,
    LAMP_PROFILE_MARINE,
    LAMP_PROFILE_PLANT,
    LAMP_PROFILE_PLANT_PRO,
)
from custom_components.fluvalble.core import protocol
from custom_components.fluvalble.core.client import Client
from custom_components.fluvalble.core.device import (
    AQUASKY_NUMBERS,
    CHANNEL_NAMES_AQUASKY,
    CHANNEL_NAMES_MARINE,
    CHANNEL_NAMES_PLANT,
    CHANNEL_NAMES_PLANT_PRO,
    Device,
    NUMBERS,
    REACHABLE_SECONDS,
)
from custom_components.fluvalble.core.effects import PLANT_PRO_EFFECTS, WEATHER_EFFECTS
from custom_components.fluvalble.core.products import PRODUCTS


SPP_PRODUCT_IDS = {385, 386, 545, 546, 547, 548, 563, 564}
FACEBD_PRODUCT_IDS = {532}


@pytest.mark.asyncio
async def test_after_use_disconnects_once_after_nested_and_queued_operations():
    device = Device("Fluval", active_time=-1)
    device.client = MagicMock(spec=Client)
    device.client.disconnect = AsyncMock()
    completed = []

    async def later():
        async with device.command_transaction():
            device.client.disconnect.assert_not_awaited()
            completed.append("readback")

    async with device.command_transaction():
        async with device.command_transaction():
            completed.append("write")
        task = asyncio.create_task(later())
        await asyncio.sleep(0)
        device.client.disconnect.assert_not_awaited()
    await task

    assert completed == ["write", "readback"]
    device.client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_after_use_releases_link_if_queued_operation_is_cancelled_at_handoff():
    device = Device("Fluval", active_time=-1)
    device.client = MagicMock(spec=Client)
    device.client.disconnect = AsyncMock()

    async def queued():
        async with device.command_transaction():
            pytest.fail("Cancelled operation must not run")

    async with device.command_transaction():
        task = asyncio.create_task(queued())
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    device.client.disconnect.assert_awaited_once()


def _make_device(name="AquaSky3.0_Test", model="AquaSky Bluetooth LED", manual_readback=False, **config):
    device = Device(
        name,
        config_data={
            "mac": "AA:BB:CC:DD:EE:FF",
            "model": model,
            **config,
        },
    )
    if manual_readback:

        async def refresh(**kwargs):
            if device.client is not None and not hasattr(device.client, "command_write_uuid"):
                device.client.command_write_uuid = "00001001-0000-1000-8000-00805f9b34fb"
            return device.decode_update_packet(
                _old_manual_status(
                    [int(device.values[c]) * 10 for c in device.numbers()], flags=int(device.values["led_on_off"])
                )
            )

        device.async_refresh_state = AsyncMock(side_effect=refresh)
    return device


def _apk_controller_client(product_id):
    """Return the controller route selected for this product by FluvalConnect."""
    if product_id in SPP_PRODUCT_IDS:
        return SimpleNamespace(
            command_write_uuid="0000fff2-0000-1000-8000-00805f9b34fb",
            spp_transport=True,
            plant_pro_spp=False,
            wifi_facebd=False,
        )
    if product_id in FACEBD_PRODUCT_IDS:
        return SimpleNamespace(
            command_write_uuid="facebd02-7261-6262-6974-696f74626c65",
            spp_transport=False,
            plant_pro_spp=False,
            wifi_facebd=True,
        )
    return SimpleNamespace(
        command_write_uuid="00001001-0000-1000-8000-00805f9b34fb",
        spp_transport=False,
        plant_pro_spp=False,
        wifi_facebd=False,
    )


def _old_manual_status(channels, *, flags=1, effect_id=0, presets=None):
    body = bytearray((0, flags, effect_id))
    for value in channels:
        body.extend((value & 0xFF, value >> 8))
    if presets is None:
        body.extend(bytes(len(channels) * 4))
    else:
        if len(presets) != 4 or any(len(preset) != len(channels) for preset in presets):
            raise ValueError("Classic fixtures require four presets matching the channel count")
        for preset in presets:
            body.extend(preset)
    return protocol.old_packet(protocol.OLD_READ_PARAMS + body)


def test_every_apk_product_exposes_one_fixture_mode_select():
    for product_id in PRODUCTS:
        assert _make_device(product_id=product_id).selects() == ["mode"]


def test_every_apk_product_drives_all_fixture_capabilities():
    channel_names = {
        "plant": CHANNEL_NAMES_PLANT,
        "marine": CHANNEL_NAMES_MARINE,
        "rgbw": CHANNEL_NAMES_AQUASKY,
    }

    for product_id, product in PRODUCTS.items():
        device = _make_device(
            name="Misleading Marine Plant AquaSky name",
            model="Misleading Bluetooth model",
            product_id=product_id,
            lamp_profile=LAMP_PROFILE_MARINE,
        )

        assert len(device.numbers()) == product.channel_count
        assert device.spectrum_profile() == product.spectrum_profile
        expected_channel_names = channel_names[product.spectrum]
        assert [device.entity_name(channel) for channel in device.numbers()] == [
            expected_channel_names[channel] for channel in device.numbers()
        ]
        assert device.light_mode() == ("rgb_white" if product.spectrum == "rgbw" else "rgb")
        assert device.supports_manual_presets() is (product.manual_preset_count == 4)

        device.values.update({channel: 0 for channel in device.numbers()})
        fallback = device._channels_after_effect()
        assert fallback == {channel: 0 for channel in device.numbers()}

        if product.spectrum == "rgbw":
            chromatic = device.channels_from_aquasky_rgb((255, 0, 255), 255)
            neutral = device.channels_from_aquasky_rgb((255, 255, 255), 255)
            assert len(chromatic) == product.channel_count
            assert chromatic["channel_4"] == 0
            assert neutral == {
                "channel_1": 0,
                "channel_2": 0,
                "channel_3": 0,
                "channel_4": 100,
            }
        else:
            assert len(device.channels_from_rgb((255, 0, 255), 255)) == product.channel_count

        if product.native_effect_count == 11:
            assert device.effect_list() == ["off", *WEATHER_EFFECTS]
        elif product.native_effect_count == 4:
            assert device.effect_list() == ["off", *PLANT_PRO_EFFECTS]
        else:
            assert device.effect_list() == []


def test_product_281_follows_the_active_apk_manual_screen():
    """ManFragment uses LightDeviceUtils, not the inactive legacy DeviceUtil table."""
    device = _make_device(product_id=281)

    assert [device.entity_name(channel) for channel in device.numbers()] == [
        "Pink",
        "Cyan",
        "Blue",
        "Purple",
        "Cold White",
    ]
    # ManFragment still selects 540_reef.txt through the APK's default type 1.
    assert device.spectrum_profile() == "reef_current"
    assert device.light_mode() == "rgb"


@pytest.mark.parametrize("product_id", PRODUCTS)
def test_every_apk_product_uses_exact_channel_width_on_its_controller_family(product_id):
    asyncio.run(_async_test_product_channel_width_on_controller_family(product_id))


async def _async_test_product_channel_width_on_controller_family(product_id):
    """Exercise all APK products through their app-selected controller path."""
    device = _make_device(product_id=product_id)
    device.client = _apk_controller_client(product_id)
    if product_id in SPP_PRODUCT_IDS:
        packet_builder = protocol.spp_all_zone_packet
    elif product_id in FACEBD_PRODUCT_IDS:
        packet_builder = protocol.wifi_all_zone_packet
    else:
        packet_builder = protocol.old_all_zone_packet

    device.values.update({"mode": "manual", "led_on_off": True})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)
    targets = {channel: (index + 1) * 10 for index, channel in enumerate(device.numbers())}

    assert await device.async_set_channels(targets)
    device._async_send_packet.assert_awaited_once_with(packet_builder(list(targets.values())))


@pytest.mark.parametrize("product_id", PRODUCTS)
def test_every_apk_product_decodes_exact_channel_width_from_its_controller_family(product_id):
    product = PRODUCTS[product_id]
    device = _make_device(product_id=product_id)
    device.client = _apk_controller_client(product_id)
    levels = [(index + 1) * 10 for index in range(product.channel_count)]

    if product_id in SPP_PRODUCT_IDS:
        packet = bytes((protocol.SPP_STATUS_HEADER,)) + protocol.cbor_map(
            {key: value for key, value in zip(protocol.SPP_CHANNEL_KEYS, levels, strict=False)}
        )
    elif product_id in FACEBD_PRODUCT_IDS:
        packet = protocol.cbor_map({key: value for key, value in zip(protocol.WIFI_CHANNEL_KEYS, levels, strict=False)})
    else:
        packet = _old_manual_status([value * 10 for value in levels])

    assert device.decode_update_packet(packet)
    assert [device.values[channel] for channel in device.numbers()] == levels


@pytest.mark.parametrize("product_id", PRODUCTS)
def test_every_apk_product_enforces_its_effect_catalogue_on_its_controller_family(product_id):
    asyncio.run(_async_test_product_effect_catalogue(product_id))


async def _async_test_product_effect_catalogue(product_id):
    product = PRODUCTS[product_id]
    device = _make_device(product_id=product_id)
    device.client = _apk_controller_client(product_id)
    device.values.update({"mode": "manual", "led_on_off": True})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    if product.native_effect_count == 4:
        effect, effect_id = "Crescent moon", 4
    elif product.native_effect_count == 11:
        effect, effect_id = "Crescent moon", 11
    else:
        assert not await device.async_set_effect("Lightning")
        device._async_send_packet.assert_not_awaited()
        return

    assert await device.async_set_effect(effect)
    if product_id in SPP_PRODUCT_IDS:
        expected = protocol.spp_effect_packet(
            effect_id,
            maximum_effect_id=product.native_effect_count,
        )
    elif product_id in FACEBD_PRODUCT_IDS:
        expected = protocol.wifi_effect_packet(effect_id)
    else:
        expected = protocol.old_weather_effect_packet(effect_id)
    assert [call.args for call in device._async_send_packet.await_args_list] == [(expected,)]


def test_diagnostics_report_resolved_apk_product_capabilities():
    device = _make_device(product_id=547, lamp_profile=LAMP_PROFILE_PLANT)

    report = asyncio.run(device.async_collect_diagnostics())

    assert report["product_id"] == 547
    assert report["spectrum_profile"] == "reef_current"
    assert report["product_capabilities"] == {
        "channel_family": "marine",
        "neutral_channel": 5,
        "native_effect_count": 4,
        "manual_preset_count": 0,
    }


def test_apk_product_identity_drives_auto_model_and_channel_count():
    aquasky = _make_device(
        name="Generic Light",
        model="Bluetooth LED",
        product_id=328,
    )
    plant = _make_device(
        name="Generic Light",
        model="Bluetooth LED",
        product_id=305,
    )

    assert aquasky.model_name == "Aquasky 750mm"
    assert aquasky.numbers() == AQUASKY_NUMBERS
    assert plant.model_name == "Fresh & Plant 500mm"
    assert plant.numbers() == NUMBERS
    assert plant.entity_name("channel_1") == "Pink"


def test_apk_product_identity_overrides_conflicting_manual_profile():
    aquasky = _make_device(product_id=328, lamp_profile=LAMP_PROFILE_PLANT)
    plant = _make_device(product_id=305, lamp_profile=LAMP_PROFILE_AQUASKY)

    assert aquasky.numbers() == AQUASKY_NUMBERS
    assert aquasky.entity_name("channel_1") == "Red"
    assert plant.numbers() == NUMBERS
    assert plant.entity_name("channel_1") == "Pink"


def test_apk_product_identity_drives_spectrum_profile():
    assert _make_device(product_id=532).spectrum_profile() == "aquasky_current"
    assert _make_device(product_id=328).spectrum_profile() == "aquasky_legacy"
    assert _make_device(product_id=386).spectrum_profile() == "plant_current"
    assert _make_device(product_id=305).spectrum_profile() == "plant_legacy"
    assert _make_device(product_id=546).spectrum_profile() == "reef_current"
    assert _make_device(product_id=289).spectrum_profile() == "reef_legacy"


def test_only_explicit_profile_selects_spectrum_without_product_id():
    assert _make_device(lamp_profile=LAMP_PROFILE_AQUASKY3).spectrum_profile() == "aquasky_current"
    assert _make_device(lamp_profile=LAMP_PROFILE_PLANT).spectrum_profile() == "plant_legacy"
    assert _make_device(lamp_profile=LAMP_PROFILE_MARINE).spectrum_profile() == "reef_legacy"
    assert _make_device().spectrum_profile() is None
    assert _make_device(name="Generic", model="Bluetooth LED").spectrum_profile() is None


def test_connection_attribute_uses_recent_activity_or_live_gatt():
    device = _make_device()
    device.connected = False
    device.conn_info["last_seen"] = datetime.now(UTC)

    assert device.is_reachable() is True
    assert device.attribute("connection")["is_on"] is True
    assert device.attribute("connection")["extra"]["gatt_connected"] is False

    device.conn_info["last_seen"] = datetime.now(UTC) - timedelta(seconds=REACHABLE_SECONDS + 1)
    assert device.is_reachable() is False
    assert device.attribute("connection")["is_on"] is False

    device.connected = True
    assert device.is_reachable() is True
    assert device.attribute("connection")["extra"]["gatt_connected"] is True


def test_command_error_message_prefers_client_then_diagnostics_then_default():
    device = _make_device()

    assert device.command_error_message() == "Fluval BLE command failed"

    device.diagnostics["last_error"] = "diagnostic write failure"
    assert device.command_error_message() == "diagnostic write failure"

    device.client = SimpleNamespace(last_error="live client failure")
    assert device.command_error_message() == "live client failure"


def test_reachability_expiry_notifies_connection_entities():
    device = _make_device()
    handler = MagicMock()
    device.register_update("connection", handler)
    device.conn_info["last_seen"] = datetime.now(UTC) - timedelta(seconds=REACHABLE_SECONDS + 1)

    device._on_reachability_expired(datetime.now(UTC))

    handler.assert_called_once()
    assert device.attribute("connection")["is_on"] is False


def test_cancel_reachability_refresh_releases_timer():
    device = _make_device()
    cancel = MagicMock()
    device._reachability_unsub = cancel

    device.cancel_reachability_refresh()

    cancel.assert_called_once()
    assert device._reachability_unsub is None


def test_bluetooth_presence_tracks_unchanged_advertisements_loss_and_recovery(monkeypatch):
    import custom_components.fluvalble.core.device as device_module

    wall_start = datetime(2026, 11, 22, 13, tzinfo=UTC)
    elapsed = 0
    present = True
    sample = SimpleNamespace(time=1000.0)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return wall_start + timedelta(seconds=elapsed)

    monkeypatch.setattr(device_module, "datetime", Clock)
    monkeypatch.setattr(device_module, "monotonic", lambda: 1000 + elapsed)
    monkeypatch.setattr(
        device_module.bluetooth, "async_address_present", lambda *args, **kwargs: present, raising=False
    )
    monkeypatch.setattr(device_module.bluetooth, "async_last_service_info", lambda *args, **kwargs: sample)
    cancel = MagicMock()
    timer = MagicMock(return_value=cancel)
    monkeypatch.setattr(device_module, "async_track_point_in_time", timer)
    device = _make_device()
    device.hass = MagicMock()
    device.client = SimpleNamespace()
    handler = MagicMock()
    device.register_update("last_seen", handler)
    ble = SimpleNamespace(address=device.address, name="AquaSky", details={})
    advertisement = SimpleNamespace(rssi=-70, service_uuids=[], service_data={}, manufacturer_data={})
    device.update_ble(ble, advertisement)
    assert device.attribute("last_seen")["value"] == wall_start

    # HA hears this identical advertisement without invoking update_ble().
    elapsed = REACHABLE_SECONDS + 1
    sample.time = 1000 + elapsed - 9
    assert device.is_reachable()
    device._on_reachability_expired(Clock.now(UTC))
    assert device.attribute("last_seen")["value"] == wall_start + timedelta(seconds=elapsed - 9)
    assert device._reachability_unsub is cancel
    handler.assert_called()
    previous = device.attribute("last_seen")["value"]
    elapsed += REACHABLE_SECONDS
    device._on_reachability_expired(Clock.now(UTC))
    assert device.attribute("last_seen")["value"] == previous

    present = False
    sample.time += 5
    device.bluetooth_unavailable(sample)
    assert not device.is_reachable()
    assert device.attribute("last_seen")["value"] == previous + timedelta(seconds=5)
    assert device._reachability_unsub is None
    cancel.assert_called_once()
    device.touch_seen()
    assert not device.is_reachable()
    assert device.attribute("last_seen")["value"] == previous + timedelta(seconds=5)

    present = True
    sample.time = 1000 + elapsed - 1
    device.update_ble(ble, advertisement)
    assert device.is_reachable()
    assert device.attribute("last_seen")["value"] == wall_start + timedelta(seconds=elapsed - 1)
    assert device._reachability_unsub is cancel


def test_activity_updates_last_seen_and_schedules_expiry(monkeypatch):
    import custom_components.fluvalble.core.device as device_module

    device = _make_device()
    device.hass = MagicMock()
    cancel = MagicMock()
    track = MagicMock(return_value=cancel)
    monkeypatch.setattr(device_module, "async_track_point_in_time", track)

    device.touch_seen(rssi=-64)

    assert device.conn_info["rssi"] == -64
    assert device.conn_info["rssi_updated_at"] == device.conn_info["last_seen"]
    track.assert_called_once()
    assert device._reachability_unsub is cancel


def test_advertisement_route_cannot_overwrite_active_connection_route(monkeypatch):
    import custom_components.fluvalble.core.device as device_module

    device = _make_device()
    device.hass = MagicMock()
    scanners = {
        "C4:D8:D5:96:91:DA": SimpleNamespace(
            name="krisroom (C4:D8:D5:96:91:DA)",
            details=SimpleNamespace(scanner_type=SimpleNamespace(value="remote")),
        ),
        "00:1A:7D:DA:71:13": SimpleNamespace(
            name="CSR8510 USB adapter (00:1A:7D:DA:71:13)",
            details=SimpleNamespace(scanner_type=SimpleNamespace(value="usb")),
        ),
    }
    monkeypatch.setattr(
        device_module.bluetooth,
        "async_scanner_by_source",
        lambda _hass, source: scanners.get(source),
    )
    scanner_devices = [
        SimpleNamespace(
            scanner=SimpleNamespace(source="C4:D8:D5:96:91:DA"),
            advertisement=SimpleNamespace(rssi=-48),
        ),
        SimpleNamespace(
            scanner=SimpleNamespace(source="00:1A:7D:DA:71:13"),
            advertisement=SimpleNamespace(rssi=-88),
        ),
    ]
    monkeypatch.setattr(
        device_module.bluetooth,
        "async_scanner_devices_by_address",
        lambda _hass, _address, connectable: scanner_devices if connectable else [],
    )

    connected_device = SimpleNamespace(
        address=device.address,
        name="AquaSky",
        details={"source": "C4:D8:D5:96:91:DA"},
    )
    device._record_active_connection_source(
        connected_device,
        "C4:D8:D5:96:91:DA",
    )
    device.set_connected(True)

    advertisement_device = SimpleNamespace(
        address=device.address,
        name="AquaSky",
        details={"source": "00:1A:7D:DA:71:13"},
    )
    advertisement = SimpleNamespace(
        rssi=-88,
        service_uuids=[],
        service_data={},
        manufacturer_data={},
    )
    device.client = SimpleNamespace(device=connected_device)
    device.update_ble(
        advertisement_device,
        advertisement,
        "00:1A:7D:DA:71:13",
    )

    assert device.attribute("active_connection_source")["value"] == "krisroom"
    assert device.conn_info["active_connection_source_address"] == "C4:D8:D5:96:91:DA"
    assert device.conn_info["rssi"] == -48
    assert device.attribute("rssi")["value"] == -48
    assert device.attribute("rssi")["extra"]["last_updated"] == device.conn_info["rssi_updated_at"]
    # Connecting does not make a cached advertisement a fresh measurement.
    assert device.conn_info["rssi_updated_at"] is None
    assert device.conn_info["advertisement_source"] == "CSR8510 USB adapter"
    assert device.conn_info["advertisement_source_address"] == "00:1A:7D:DA:71:13"
    assert device.conn_info["advertisement_rssi"] == -88
    assert device.conn_info["rssi"] == -48

    device.set_connected(False)
    assert device.attribute("active_connection_source")["value"] is None
    assert device.attribute("rssi")["value"] == -48


def test_connection_route_without_rssi_does_not_reuse_another_scanner(monkeypatch):
    import custom_components.fluvalble.core.device as device_module

    device = Device(
        "AquaSky3.0_Test",
        config_data={"mac": "AA:BB:CC:DD:EE:FF"},
    )
    device.hass = MagicMock()
    device.conn_info["rssi"] = -82
    device.conn_info["rssi_updated_at"] = datetime.now(UTC)
    monkeypatch.setattr(
        device_module.bluetooth,
        "async_scanner_devices_by_address",
        lambda _hass, _address, connectable: [],
    )

    connected_device = SimpleNamespace(
        address=device.address,
        details={"source": "C4:D8:D5:96:91:DA"},
    )
    device._record_active_connection_source(connected_device)

    assert "rssi" not in device.conn_info
    assert "rssi_updated_at" not in device.conn_info
    assert device.attribute("rssi")["value"] is None


def test_source_name_does_not_fall_back_to_bluetooth_address(monkeypatch):
    import custom_components.fluvalble.core.device as device_module

    device = _make_device()
    device.hass = MagicMock()
    source = "AA:BB:CC:DD:EE:FF"
    for scanner in (None, SimpleNamespace(name=source), SimpleNamespace(name=None)):
        monkeypatch.setattr(device_module.bluetooth, "async_scanner_by_source", lambda *_args: scanner)
        metadata = device._source_metadata(source)
        assert metadata["source_name"] is None
        assert metadata["source"] == source


def test_expected_disconnect_remains_reachable_after_successful_connect():
    device = _make_device()

    device.set_connected(True)
    connected_at = device.conn_info["last_seen"]
    device.set_connected(False)

    assert connected_at <= device.conn_info["last_seen"]
    assert device.is_reachable() is True


def _facebd_client():
    return SimpleNamespace(
        raw_facebd=True,
        command_write_uuid="facebd03-7261-6262-6974-696f74626c65",
    )


def test_initial_values_include_all_channels():
    device = _make_device()

    assert device.connected is False
    for channel in NUMBERS:
        assert device.values[channel] == 0
    assert device.values["mode"] == "manual"
    assert device.values["led_on_off"] is False
    assert device.values["effect"] is None


def test_classic_effects_require_positive_transport_evidence():
    unknown = _make_device()
    classic = _make_device(
        name="Unknown",
        model="Unknown Bluetooth LED",
        service_uuids=["00001002-0000-1000-8000-00805f9b34fb"],
    )
    facebd = _make_device(
        service_uuids=["facebd00-0000-1000-8000-00805f9b34fb"],
        lamp_profile=LAMP_PROFILE_AQUASKY3,
    )

    assert unknown.effect_list() == []
    assert classic.effect_list() == []
    assert facebd.effect_list() == ["off", *WEATHER_EFFECTS]


def test_unidentified_spp_transport_does_not_invent_four_effect_support():
    device = _make_device(name="Unknown", model="Unknown Bluetooth LED")
    device.client = SimpleNamespace(plant_pro_spp=True)

    assert device.effect_list() == []


def test_non_aquasky_facebd_identity_does_not_expose_weather_effects():
    device = _make_device(
        name="Unknown_FACEBD",
        model="Unknown Bluetooth LED",
        service_uuids=["facebd00-0000-1000-8000-00805f9b34fb"],
    )

    assert device.effect_list() == []


def test_explicit_plant_pro_profile_exposes_only_plant_pro_effects():
    device = _make_device(
        name="Unknown",
        model="Unknown Bluetooth LED",
        lamp_profile=LAMP_PROFILE_PLANT_PRO,
    )

    assert device.effect_list() == ["off", *PLANT_PRO_EFFECTS]


def test_bluetooth_names_do_not_assign_fixture_capabilities():
    fixtures = (
        _make_device(name="AquaSky 3.0", model="AquaSky Bluetooth LED"),
        _make_device(name="PlantPro_AABBCC", model="Fluval Plant PRO LED"),
        _make_device(name="Reef 4.0", model="Fluval Reef 4.0 LED"),
    )

    for device in fixtures:
        assert device.effect_list() == []
        assert device.light_mode() == "brightness"
        assert device.numbers() == NUMBERS
        assert [device.entity_name(channel) for channel in NUMBERS] == [
            "Channel 1",
            "Channel 2",
            "Channel 3",
            "Channel 4",
            "Channel 5",
        ]


def test_product_id_drives_apk_effect_catalogue():
    no_effects = _make_device(product_id=305, service_uuids=["00001002-0000-1000-8000-00805f9b34fb"])
    aquasky = _make_device(product_id=328)
    plant_4 = _make_device(product_id=545)
    reef_4 = _make_device(product_id=546)
    roma_shaker = _make_device(product_id=564)

    assert no_effects.effect_list() == []
    assert aquasky.effect_list() == ["off", *WEATHER_EFFECTS]
    assert plant_4.effect_list() == ["off", *PLANT_PRO_EFFECTS]
    assert reef_4.effect_list() == ["off", *PLANT_PRO_EFFECTS]
    assert roma_shaker.effect_list() == ["off", *WEATHER_EFFECTS]


def test_native_weather_effect_uses_apk_packet():
    asyncio.run(_async_test_native_weather_effect_uses_apk_packet())


async def _async_test_native_weather_effect_uses_apk_packet():
    device = _make_device(
        name="AquaSky2.0_Test",
        model="AquaSky 2.0 Bluetooth LED",
        product_id=328,
    )
    device.client = SimpleNamespace(command_write_uuid="00001001-0000-1000-8000-00805f9b34fb")
    device.values.update(
        {
            "channel_1": 10,
            "channel_2": 20,
            "channel_3": 30,
            "channel_4": 40,
            "mode": "automatic",
            "led_on_off": False,
        }
    )
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(
        side_effect=lambda packet, *, still_valid=None: still_valid is None or still_valid()
    )
    device.async_refresh_state = AsyncMock(return_value=True)

    assert await device.async_set_effect("Lightning")

    assert [call.args[0] for call in device._async_send_packet.await_args_list] == [
        protocol.old_mode_packet(0),
        protocol.old_switch_packet(True),
        protocol.old_weather_effect_packet(2),
    ]
    assert device.values["effect"] == "Lightning"
    assert device.values["led_on_off"] is True
    assert device.values["mode"] == "manual"
    assert device._effect_restore_channels == {
        "channel_1": 10,
        "channel_2": 20,
        "channel_3": 30,
        "channel_4": 40,
    }


def test_complete_device_commands_cannot_interleave_packets():
    asyncio.run(_async_test_complete_device_commands_cannot_interleave_packets())


async def _async_test_complete_device_commands_cannot_interleave_packets():
    device = _make_device(
        name="AquaSky2.0_Test",
        model="AquaSky 2.0 Bluetooth LED",
        product_id=328,
    )
    device.client = SimpleNamespace(command_write_uuid="00001001-0000-1000-8000-00805f9b34fb")
    device.values.update({"mode": "automatic", "led_on_off": False})
    device._async_prepare_command = AsyncMock(return_value=True)
    device.async_refresh_state = AsyncMock(return_value=True)
    first_packet_started = asyncio.Event()
    release_first_packet = asyncio.Event()
    packets = []

    async def send_packet(packet, **_):
        packets.append(packet)
        if len(packets) == 1:
            first_packet_started.set()
            await release_first_packet.wait()
        return True

    device._async_send_packet = AsyncMock(side_effect=send_packet)

    effect_task = asyncio.create_task(device.async_set_effect("Lightning"))
    await first_packet_started.wait()
    power_task = asyncio.create_task(device.async_set_switch("led_on_off", False))
    await asyncio.sleep(0)

    assert packets == [protocol.old_mode_packet(0)]
    assert not power_task.done()

    release_first_packet.set()
    assert await effect_task
    assert await power_task
    assert packets == [
        protocol.old_mode_packet(0),
        protocol.old_switch_packet(True),
        protocol.old_weather_effect_packet(2),
        protocol.old_all_zone_packet([0, 0, 0, 0]),
        protocol.old_switch_packet(False),
    ]


def test_device_command_transaction_is_reentrant_for_nested_helpers():
    asyncio.run(_async_test_device_command_transaction_is_reentrant_for_nested_helpers())


async def _async_test_device_command_transaction_is_reentrant_for_nested_helpers():
    device = _make_device(
        name="AquaSky2.0_Test",
        model="AquaSky 2.0 Bluetooth LED",
        product_id=328,
    )
    device.client = SimpleNamespace(command_write_uuid="00001001-0000-1000-8000-00805f9b34fb")
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    async def nested_command():
        async with device.command_transaction():
            return await device.async_apply_light_channels(
                {
                    "channel_1": 10,
                    "channel_2": 20,
                    "channel_3": 30,
                    "channel_4": 40,
                }
            )

    assert await asyncio.wait_for(nested_command(), timeout=1)
    assert device._command_transaction_depth == 0
    assert device._command_transaction_owner is None
    assert not device._command_transaction_lock.locked()


def test_cancelled_command_releases_device_transaction():
    asyncio.run(_async_test_cancelled_command_releases_device_transaction())


async def _async_test_cancelled_command_releases_device_transaction():
    device = _make_device()
    transaction_started = asyncio.Event()

    async def hold_transaction():
        async with device.command_transaction():
            transaction_started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(hold_transaction())
    await transaction_started.wait()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

    async with asyncio.timeout(1):
        async with device.command_transaction():
            pass

    assert device._command_transaction_owner is None
    assert not device._command_transaction_lock.locked()


def test_new_command_supersedes_long_channel_transition_between_frames():
    asyncio.run(_async_test_new_command_supersedes_long_channel_transition_between_frames())


async def _async_test_new_command_supersedes_long_channel_transition_between_frames():
    device = _make_device()
    device._async_set_channels_now = AsyncMock(return_value=True)
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)
    transition_sleeping = asyncio.Event()
    release_transition = asyncio.Event()

    async def transition_sleep(_delay):
        transition_sleeping.set()
        await release_transition.wait()

    with patch("custom_components.fluvalble.core.device.asyncio.sleep", side_effect=transition_sleep):
        transition_task = asyncio.create_task(
            device.async_set_channels(
                {"channel_1": 100},
                transition=60,
                step_seconds=30,
            )
        )
        await transition_sleeping.wait()

        assert await device.async_set_switch("led_on_off", False)
        release_transition.set()
        assert await transition_task

    device._async_set_channels_now.assert_not_awaited()
    device._async_send_packet.assert_awaited_once_with(protocol.old_switch_packet(False))
    assert device.diagnostics["status"] == "transition_interrupted"


def test_plant_pro_native_effect_uses_key_14_packet():
    asyncio.run(_async_test_plant_pro_native_effect_uses_key_14_packet())


async def _async_test_plant_pro_native_effect_uses_key_14_packet():
    device = _make_device(name="PlantPro_AABBCC", model="Plant Pro 4.0 Bluetooth LED", product_id=545)
    device.client = SimpleNamespace(
        plant_pro_spp=True,
        command_write_uuid="0000fff2-0000-1000-8000-00805f9b34fb",
    )
    device.values.update({"mode": "automatic", "led_on_off": False})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_effect("Sun and lightning")
    assert [call.args[0] for call in device._async_send_packet.await_args_list] == [
        protocol.spp_mode_packet(0),
        protocol.spp_switch_packet(True),
        protocol.spp_effect_packet(2),
    ]
    assert device.values["effect"] == "Sun and lightning"


def test_facebd_native_effect_uses_apk_key_109_packet():
    asyncio.run(_async_test_facebd_native_effect_uses_apk_key_109_packet())


async def _async_test_facebd_native_effect_uses_apk_key_109_packet():
    device = _make_device(name="AquaSky3.0_Test", model="AquaSky 3.0 Bluetooth LED", product_id=532)
    device.client = SimpleNamespace(
        command_write_uuid="facebd01-0000-1000-8000-00805f9b34fb",
        plant_pro_spp=False,
        wifi_facebd=True,
    )
    device.values.update(
        {
            "channel_1": 10,
            "channel_2": 20,
            "channel_3": 30,
            "channel_4": 40,
            "mode": "automatic",
            "led_on_off": False,
        }
    )
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_effect("Lightning")
    assert [call.args[0] for call in device._async_send_packet.await_args_list] == [
        protocol.wifi_mode_packet(0),
        protocol.wifi_switch_packet(True),
        protocol.wifi_effect_packet(2),
    ]
    assert device.values["effect"] == "Lightning"
    assert device.values["led_on_off"] is True
    assert device.values["mode"] == "manual"


def test_four_effect_facebd_product_uses_apk_mesh_effect_id():
    asyncio.run(_async_test_four_effect_facebd_product_uses_apk_mesh_effect_id())


async def _async_test_four_effect_facebd_product_uses_apk_mesh_effect_id():
    device = _make_device(product_id=546)
    device.client = SimpleNamespace(
        command_write_uuid="facebd01-0000-1000-8000-00805f9b34fb",
        plant_pro_spp=False,
        wifi_facebd=True,
    )
    device.values.update({"mode": "manual", "led_on_off": True})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_effect("Lightning")
    assert [call.args for call in device._async_send_packet.await_args_list] == [(protocol.wifi_effect_packet(1),)]


def test_four_effect_facebd_status_uses_apk_mesh_effect_name():
    device = _make_device(product_id=546)
    device.facebd = True

    assert device._decode_wifi_update({protocol.WIFI_MANUAL_KEY: 4})
    assert device.values["effect"] == "Crescent moon"


def test_facebd_status_decodes_effect_and_static_mode():
    device = _make_device(name="AquaSky3.0_Test", model="AquaSky 3.0 Bluetooth LED", product_id=532)
    device.facebd = True

    assert device._decode_wifi_update({protocol.WIFI_MANUAL_KEY: 4})
    assert device.values["effect"] == "Colour cycle"

    assert device._decode_wifi_update({protocol.WIFI_MANUAL_KEY: 0})
    assert device.values["effect"] is None


def test_non_aquasky_facebd_status_does_not_claim_effect():
    device = _make_device(name="Unknown_FACEBD", model="Unknown Bluetooth LED")
    device.facebd = True

    assert not device._decode_wifi_update({protocol.WIFI_MANUAL_KEY: 4})
    assert device.values["effect"] is None


def test_stopping_effect_forces_static_channel_restore():
    asyncio.run(_async_test_stopping_effect_forces_static_channel_restore())


async def _async_test_stopping_effect_forces_static_channel_restore():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    restore = {
        "channel_1": 10,
        "channel_2": 20,
        "channel_3": 30,
        "channel_4": 40,
    }
    device.values.update(restore)
    device.values["effect"] = "Lightning"
    device._effect_restore_channels = dict(restore)
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_channel_state = AsyncMock(return_value=True)

    assert await device.async_stop_effect()

    device._async_send_channel_state.assert_awaited_once()
    assert device._async_send_channel_state.await_args.kwargs["force_power"] is True
    assert device.values["effect"] is None


def test_stopping_effect_without_static_state_writes_zero_channels_and_powers_off():
    asyncio.run(_async_test_stopping_effect_without_static_state())


async def _async_test_stopping_effect_without_static_state():
    device = _make_device(name="AquaSky3.0_Test", model="AquaSky 3.0 Bluetooth LED", product_id=532)
    device.client = SimpleNamespace(
        command_write_uuid="facebd01-0000-1000-8000-00805f9b34fb",
        plant_pro_spp=False,
        wifi_facebd=True,
    )
    device.values.update({"mode": "manual", "led_on_off": True, "effect": "Lightning"})
    device.values.update({channel: 0 for channel in device.numbers()})
    device._effect_restore_channels = None
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_stop_effect()

    assert [call.args[0] for call in device._async_send_packet.await_args_list] == [
        protocol.wifi_all_zone_packet([0, 0, 0, 0]),
        protocol.wifi_switch_packet(False),
    ]
    assert device.values["effect"] is None
    assert device.values["led_on_off"] is False


def test_effect_active_off_without_classic_transport_sends_only_switch_packet():
    asyncio.run(_async_test_effect_active_off_sends_only_switch_packet())


async def _async_test_effect_active_off_sends_only_switch_packet():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    device.values["led_on_off"] = True
    device.values["effect"] = "Lightning"
    device._effect_restore_channels = device._channel_snapshot()
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_switch("led_on_off", False)

    device._async_send_packet.assert_awaited_once_with(protocol.old_switch_packet(False))
    assert device.values["led_on_off"] is False
    assert device.values["effect"] is None


def test_facebd_effect_active_off_sends_only_switch_packet():
    asyncio.run(_async_test_facebd_effect_active_off_sends_only_switch_packet())


@pytest.mark.parametrize("zero_ok", [True, False])
def test_classic_effect_off_clears_channels_and_always_attempts_off(zero_ok):
    async def run():
        device = _make_device(product_id=328)
        device.client = SimpleNamespace(command_write_uuid="00001001-0000-1000-8000-00805f9b34fb")
        device.values.update(mode="manual", led_on_off=True, effect="Full moon")
        device._async_prepare_command = AsyncMock(return_value=True)
        device._async_send_packet = AsyncMock(side_effect=[zero_ok, True])
        assert await device.async_set_switch("led_on_off", False) is zero_ok
        assert [call.args[0] for call in device._async_send_packet.await_args_list] == [
            protocol.old_all_zone_packet([0, 0, 0, 0]),
            protocol.old_switch_packet(False),
        ]
        assert device.values["led_on_off"] is False

    asyncio.run(run())


@pytest.mark.parametrize("unchanged", [True, False])
@pytest.mark.parametrize("family", ["classic", "facebd", "spp"])
def test_colour_write_survives_delayed_off_and_channel_notifications(unchanged, family):
    async def run():
        device = _make_device(product_id={"classic": 328, "facebd": 532, "spp": 385}[family])
        device.client = SimpleNamespace(
            command_write_uuid={"classic": "00001001", "facebd": "facebd01", "spp": "0000fff1"}[family],
            wifi_facebd=family == "facebd",
            plant_pro_spp=family == "spp",
        )
        device.values.update(mode="manual", led_on_off=False)
        targets = {channel: 1 if index == 0 else 0 for index, channel in enumerate(device.numbers())}
        device.values.update(targets if unchanged else dict.fromkeys(targets, 0))
        device._async_prepare_command = AsyncMock(return_value=True)
        packets = []

        async def send(packet):
            packets.append(packet)
            device.values.update(dict.fromkeys(targets, 0))
            device.values["led_on_off"] = False
            return True

        device._async_send_packet = AsyncMock(side_effect=send)
        assert await device.async_apply_light_channels(targets)
        prefix = {"classic": "old", "facebd": "wifi", "spp": "spp"}[family]
        power = getattr(protocol, f"{prefix}_switch_packet")(True)
        if family != "classic" and not unchanged:
            channels = getattr(protocol, f"{prefix}_single_zone_packet")(0, 1)
        else:
            channels = getattr(protocol, f"{prefix}_all_zone_packet")(list(targets.values()))
        assert packets == [power, channels]

    asyncio.run(run())


@pytest.mark.parametrize(
    ("product_id", "prefix"),
    [(328, "old"), (532, "wifi"), (385, "spp")],
)
def test_channel_power_uses_the_same_frozen_snapshot_as_channel_packet(product_id, prefix):
    async def run():
        device = _make_device(product_id=product_id)
        device.client = _apk_controller_client(product_id)
        snapshot = [1, *([0] * (len(device.numbers()) - 1))]
        device.values.update(dict(zip(device.numbers(), snapshot, strict=True), led_on_off=True))
        device._channel_values = MagicMock(side_effect=[snapshot, [0] * len(snapshot)])
        device._async_send_packet = AsyncMock(return_value=True)

        assert await device._async_send_channel_state(dict(device.values), force_power=True)

        power = getattr(protocol, f"{prefix}_switch_packet")(True)
        channels = getattr(protocol, f"{prefix}_all_zone_packet")(snapshot)
        assert [call.args[0] for call in device._async_send_packet.await_args_list] == [power, channels]
        device._channel_values.assert_called_once_with()

    asyncio.run(run())


def test_classic_effect_already_off_does_not_power_on_to_clear_weather():
    async def run():
        device = _make_device(product_id=328)
        device.client = SimpleNamespace(command_write_uuid="00001001-0000-1000-8000-00805f9b34fb")
        device.values.update(mode="manual", led_on_off=False, effect="Full moon")
        device._async_prepare_command = AsyncMock(return_value=True)
        device._async_send_packet = AsyncMock(return_value=True)
        assert await device.async_set_switch("led_on_off", False)
        device._async_send_packet.assert_awaited_once_with(protocol.old_switch_packet(False))

    asyncio.run(run())


async def _async_test_facebd_effect_active_off_sends_only_switch_packet():
    device = _make_device(name="AquaSky3.0_Test", model="AquaSky 3.0 Bluetooth LED", product_id=532)
    device.client = SimpleNamespace(
        command_write_uuid="facebd01-0000-1000-8000-00805f9b34fb",
        plant_pro_spp=False,
        wifi_facebd=True,
    )
    device.values["led_on_off"] = True
    device.values["effect"] = "Lightning"
    device._effect_restore_channels = device._channel_snapshot()
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_switch("led_on_off", False)

    device._async_send_packet.assert_awaited_once_with(protocol.wifi_switch_packet(False))
    assert device.values["led_on_off"] is False
    assert device.values["effect"] is None


def test_aquasky_2_exposes_four_color_channels():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)

    assert device.numbers() == AQUASKY_NUMBERS


def test_aquasky_3_product_exposes_four_rgbw_channels():
    device = _make_device(
        name="AquaSky3.0_2F3176",
        model="AquaSky 3.0 Bluetooth LED",
        product_id=532,
    )

    assert device.numbers() == AQUASKY_NUMBERS


def test_aquasky_3_profile_exposes_four_rgbw_channels():
    device = _make_device(lamp_profile=LAMP_PROFILE_AQUASKY3)

    assert device.numbers() == AQUASKY_NUMBERS


def test_plant_profile_exposes_five_channels_with_plant_labels():
    device = _make_device(
        name="Fish Tank",
        model="Unknown Bluetooth LED",
        lamp_profile=LAMP_PROFILE_PLANT,
    )

    assert device.numbers() == NUMBERS
    assert device.entity_name("channel_1") == CHANNEL_NAMES_PLANT["channel_1"]
    assert device.entity_name("channel_5") == CHANNEL_NAMES_PLANT["channel_5"]


def test_plant_name_exposes_five_channels():
    device = _make_device(name="Plant 3.0_AABB", model="Plant 3.0 Bluetooth LED", product_id=305)

    assert device.numbers() == NUMBERS
    assert device.entity_name("channel_3") == "Cold White"


def test_plant_pro_exposes_apk_five_channel_plant_spectrum():
    device = _make_device(
        name="PlantPro_AABBCC",
        model="Fluval Plant PRO LED",
        product_id=386,
    )

    assert device.numbers() == NUMBERS
    assert device.light_mode() == "rgb"
    assert device.entity_name("channel_1") == CHANNEL_NAMES_PLANT_PRO["channel_1"]
    assert device.entity_name("channel_5") == CHANNEL_NAMES_PLANT_PRO["channel_5"]


def test_current_plant_products_keep_separate_models_with_same_apk_channel_order():
    products = {
        386: "Fluval Plant PRO LED",
        545: "Fluval Plant 4.0 LED",
        548: "Fluval Plant Nano 4.0 LED",
        563: "Fluval Siena 2.0",
    }

    for product_id, model in products.items():
        device = _make_device(product_id=product_id)
        assert device.model_name == model
        assert [device.entity_name(channel) for channel in NUMBERS] == [
            "Pink",
            "Blue",
            "Cold White",
            "Pure White",
            "Warm White",
        ]


def test_apk_marine_products_use_five_channel_rgb_translation():
    classic_marine = _make_device(product_id=289)
    reef_4 = _make_device(product_id=546)

    for device in (classic_marine, reef_4):
        assert device.numbers() == NUMBERS
        assert device.light_mode() == "rgb"
        assert [device.entity_name(channel) for channel in NUMBERS] == [
            "Pink",
            "Cyan",
            "Blue",
            "Purple",
            "Cold White",
        ]


def test_marine_profile_override_uses_marine_channel_layout():
    device = _make_device(
        name="Fish Tank",
        model="Unknown Bluetooth LED",
        lamp_profile=LAMP_PROFILE_MARINE,
    )

    assert device.numbers() == NUMBERS
    assert device.light_mode() == "rgb"
    assert device.entity_name("channel_1") == CHANNEL_NAMES_MARINE["channel_1"]
    assert device.entity_name("channel_5") == CHANNEL_NAMES_MARINE["channel_5"]


def test_marine_name_without_product_identity_uses_generic_layout():
    device = _make_device(
        name="Marine Nano",
        model="Unknown Bluetooth LED",
    )

    assert device.numbers() == NUMBERS
    assert device.light_mode() == "brightness"
    assert device.entity_name("channel_2") == "Channel 2"
    assert device.entity_name("channel_4") == "Channel 4"


def test_marine_rgb_maps_to_apk_channel_semantics():
    device = _make_device(product_id=546)

    # Reef has no red emitter.  The APK spectrum fit uses Pink plus a small
    # Cold White contribution for the nearest in-gamut magenta.
    assert device.channels_from_rgb((255, 0, 255), 255) == {
        "channel_1": 100,
        "channel_2": 0,
        "channel_3": 0,
        "channel_4": 0,
        "channel_5": 10,
    }
    assert device.channels_from_rgb((0, 0, 255), 255) == {
        "channel_1": 0,
        "channel_2": 100,
        "channel_3": 98,
        "channel_4": 0,
        "channel_5": 6,
    }
    assert device.channels_from_rgb((255, 255, 255), 255) == {
        "channel_1": 0,
        "channel_2": 0,
        "channel_3": 0,
        "channel_4": 0,
        "channel_5": 100,
    }


def test_marine_state_mix_uses_all_five_channels():
    device = _make_device(product_id=546)
    device.values.update({channel: 0 for channel in NUMBERS})
    device.values["channel_2"] = 100

    assert device.light_rgb_255() == (0, 71, 255)

    device.values["channel_2"] = 0
    device.values["channel_5"] = 100
    red, green, blue = device.light_rgb_255()
    assert (red, green, blue) == (191, 206, 255)


@pytest.mark.parametrize("product_id", [546, 547])
def test_current_reef_effect_stop_does_not_invent_a_static_channel(product_id):
    device = _make_device(product_id=product_id)
    device.values.update({channel: 0 for channel in NUMBERS})
    device._effect_restore_channels = None

    assert device._channels_after_effect() == {
        "channel_1": 0,
        "channel_2": 0,
        "channel_3": 0,
        "channel_4": 0,
        "channel_5": 0,
    }


@pytest.mark.parametrize("product_id", [386, 545, 548, 563])
def test_current_plant_effect_stop_does_not_invent_a_static_channel(product_id):
    device = _make_device(product_id=product_id)
    device.values.update({channel: 0 for channel in NUMBERS})
    device._effect_restore_channels = None

    assert device.numbers() == NUMBERS
    assert device.entity_name("channel_4") == "Pure White"
    assert device.effect_list() == ["off", *PLANT_PRO_EFFECTS]
    assert device._channels_after_effect() == {
        "channel_1": 0,
        "channel_2": 0,
        "channel_3": 0,
        "channel_4": 0,
        "channel_5": 0,
    }


@pytest.mark.parametrize("product_id", [546, 547])
def test_current_reef_spp_status_uses_product_neutral_diagnostics(product_id):
    device = _make_device(product_id=product_id)
    status = bytes((protocol.SPP_STATUS_HEADER,)) + protocol.cbor_map(
        {
            protocol.SPP_SWITCH_KEY: True,
            protocol.SPP_MODE_KEY: 0,
            protocol.SPP_CHANNEL_KEYS[0]: 10,
            protocol.SPP_CHANNEL_KEYS[1]: 20,
            protocol.SPP_CHANNEL_KEYS[2]: 30,
            protocol.SPP_CHANNEL_KEYS[3]: 40,
            protocol.SPP_CHANNEL_KEYS[4]: 50,
            protocol.SPP_EFFECT_KEY: 3,
            protocol.SPP_AUTO_SUNRISE_KEY: bytes((8, 0, 60)),
            protocol.SPP_AUTO_SUNSET_KEY: bytes((20, 0, 60)),
            protocol.SPP_AUTO_SLEEP_KEY: bytes((23, 0)),
            protocol.SPP_AUTO_DAY_LEVELS_KEY: bytes((10, 20, 30, 40, 50)),
            protocol.SPP_AUTO_NIGHT_LEVELS_KEY: bytes((0, 0, 5, 0, 0)),
        }
    )

    assert device.decode_update_packet(status)
    assert device.values["effect"] == "Partly cloudy"
    assert [device.values[channel] for channel in NUMBERS] == [10, 20, 30, 40, 50]
    assert device.values["native_auto_schedule"]["day_levels"] == [10, 20, 30, 40, 50]
    assert device.diagnostics["native_schedule_protocol"] == "spp"
    assert "plant_pro_auto_schedule" not in device.diagnostics
    assert "plant_pro_pro_schedule" not in device.diagnostics
    assert "plant_pro_effect_schedule" not in device.diagnostics


@pytest.mark.parametrize("product_id", [546, 547])
def test_current_reef_commands_use_shared_spp_transport(product_id):
    asyncio.run(_async_test_current_reef_commands_use_shared_spp_transport(product_id))


async def _async_test_current_reef_commands_use_shared_spp_transport(product_id):
    device = _make_device(product_id=product_id)
    device.client = SimpleNamespace(
        spp_transport=True,
        plant_pro_spp=False,
        command_write_uuid="0000fff2-0000-1000-8000-00805f9b34fb",
        wifi_facebd=False,
    )
    device.values.update({"mode": "automatic", "led_on_off": False})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_effect("Lightning")
    assert [call.args[0] for call in device._async_send_packet.await_args_list] == [
        protocol.spp_mode_packet(0),
        protocol.spp_switch_packet(True),
        protocol.spp_effect_packet(1),
    ]

    device._async_send_packet.reset_mock()
    device.values["effect"] = None
    assert await device.async_set_channels({"channel_5": 75})
    device._async_send_packet.assert_awaited_once_with(protocol.spp_single_zone_packet(4, 75))


def test_aquasky_uses_one_rgb_mode_with_native_white_translation():
    device = _make_device(
        name="AquaSky2.0_Test",
        model="AquaSky 2.0 Bluetooth LED",
        product_id=328,
    )

    assert device.light_mode() == "rgb_white"
    assert device.channels_from_aquasky_rgb((0, 255, 128), 128) == {
        "channel_1": 33,
        "channel_2": 50,
        "channel_3": 10,
        "channel_4": 0,
    }
    assert device.channels_from_aquasky_white(128) == {
        "channel_1": 0,
        "channel_2": 0,
        "channel_3": 0,
        "channel_4": 50,
    }
    assert device.channels_from_aquasky_rgb((255, 255, 255), 128) == {
        "channel_1": 0,
        "channel_2": 0,
        "channel_3": 0,
        "channel_4": 50,
    }
    assert device.channels_from_aquasky_rgb((255, 255, 250), 128) == {
        "channel_1": 0,
        "channel_2": 0,
        "channel_3": 0,
        "channel_4": 50,
    }
    device.values.update({"channel_1": 0, "channel_2": 0, "channel_3": 0, "channel_4": 50})
    assert device.aquasky_rgb_255() == (255, 255, 255)


def test_product_328_mauve_uses_apk_spectrum_calibration():
    device = _make_device(product_id=328)

    assert device.spectrum_profile() == "aquasky_legacy"
    assert device.channels_from_aquasky_rgb((215, 150, 255), 255) == {
        "channel_1": 94,
        "channel_2": 34,
        "channel_3": 100,
        "channel_4": 0,
    }


def test_plant_uses_apk_spectrum_instead_of_named_colour_guesses():
    device = _make_device(
        name="Plant 3.0_AABB",
        model="Plant 3.0 Bluetooth LED",
        product_id=305,
    )

    assert device.light_mode() == "rgb"
    assert device.channels_from_rgb((255, 0, 255), 255) == {
        "channel_1": 100,
        "channel_2": 0,
        "channel_3": 0,
        "channel_4": 0,
        "channel_5": 3,
    }


def test_light_colour_cache_is_used_only_while_physical_channels_match():
    device = _make_device(
        name="AquaSky2.0_Test",
        model="AquaSky 2.0 Bluetooth LED",
        product_id=328,
    )
    channels = {"channel_1": 0, "channel_2": 50, "channel_3": 0, "channel_4": 0}
    device.values.update(channels)
    with patch("custom_components.fluvalble.core.device.monotonic", return_value=10.0):
        device.remember_commanded_light(channels, rgb=(0, 255, 0), brightness=128)

    assert device.aquasky_rgb_255() == (0, 255, 0)
    assert device.light_brightness_255() == 128

    device.values["channel_1"] = 50
    with patch("custom_components.fluvalble.core.device.monotonic", return_value=11.0):
        assert device.aquasky_rgb_255() == (0, 255, 0)

    # A later physical/app/schedule change supersedes the command cache.
    with patch("custom_components.fluvalble.core.device.monotonic", return_value=13.0):
        assert device.aquasky_rgb_255() == (162, 255, 33)


def test_apply_light_channels_does_not_repeat_power_after_channel_write():
    asyncio.run(_async_test_apply_light_channels_turns_on_after_channel_write())


async def _async_test_apply_light_channels_turns_on_after_channel_write():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    device.async_set_channels = AsyncMock(return_value=True)
    device.async_set_switch = AsyncMock(return_value=True)

    values = {"channel_1": 10, "channel_2": 20, "channel_3": 30, "channel_4": 40}
    assert await device.async_apply_light_channels(values)

    device.async_set_channels.assert_awaited_once_with(values)
    device.async_set_switch.assert_not_awaited()


def test_master_brightness_writes_every_scaled_channel():
    asyncio.run(_async_test_master_brightness_writes_every_scaled_channel())


async def _async_test_master_brightness_writes_every_scaled_channel():
    from tests.test_last_manual_settings import report

    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    device._async_prepare_command = AsyncMock(return_value=True)
    device.values.update(
        {
            "channel_1": 20,
            "channel_2": 40,
            "channel_3": 60,
            "channel_4": 80,
        }
    )

    async def prepare(**kwargs):
        report(device, "classic", [20, 40, 60, 80])
        return True

    device._async_prepare_command = AsyncMock(side_effect=prepare)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_master_brightness(50)

    device._async_send_packet.assert_awaited_once_with(protocol.old_all_zone_packet([12, 25, 38, 50]))


def test_clock_sync_flag_resets_on_disconnect():
    device = _make_device(name="Plant 3.0", model="Plant 3.0 Bluetooth LED")
    device._clock_synced = True
    device.set_connected(False)
    assert device._clock_synced is False


def test_old_status_packet_scales_to_percent():
    device = _make_device(name="Plant 3.0", model="Plant 3.0 Bluetooth LED")
    # Manual mode, on, five channels at 10/20/30/40/50% => wire 100/200/...
    packet = _old_manual_status([100, 200, 300, 400, 500])

    assert device.decode_update_packet(packet)

    assert device.values["channel_1"] == 10
    assert device.values["channel_2"] == 20
    assert device.values["channel_5"] == 50
    assert device._channel_count_hint == 5


def test_old_status_packet_retains_apk_manual_presets():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    presets = [
        [10, 20, 30, 40],
        [11, 21, 31, 41],
        [12, 22, 32, 42],
        [13, 23, 33, 43],
    ]

    assert device.decode_update_packet(_old_manual_status([1000, 750, 500, 250], presets=presets))

    assert device.values["native_manual_presets"] == presets
    assert device.diagnostics["native_manual_presets"] == presets
    assert "native_manual_presets_readback_at" in device.diagnostics


def test_old_status_packet_decodes_four_channels_power_flag_and_effect():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    device.client = SimpleNamespace(command_write_uuid="00001001-0000-1000-8000-00805f9b34fb")

    assert device.decode_update_packet(_old_manual_status([1000, 750, 500, 250], flags=0x03, effect_id=2))

    assert device.values["led_on_off"] is True
    assert device.values["effect"] == "Lightning"
    assert [device.values[f"channel_{index}"] for index in range(1, 6)] == [100, 75, 50, 25, 0]
    assert device._channel_count_hint == 4


def test_old_status_power_uses_only_apk_flag_bit_zero():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)

    assert device.decode_update_packet(_old_manual_status([0, 0, 0, 0], flags=0x02))

    assert device.values["led_on_off"] is False


def test_old_status_rejects_wrong_command_bad_checksum_and_bad_length_without_mutation():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    device.values.update({"mode": "professional", "led_on_off": True, "channel_1": 42})
    handler = MagicMock()
    device.updates_component.append(handler)
    valid = _old_manual_status([100, 200, 300, 400])
    wrong_command = protocol.old_packet(bytes((0x68, 0x18)) + valid[2:-1])
    bad_checksum = valid[:-1] + bytes((valid[-1] ^ 0xFF,))
    bad_length = protocol.old_packet(protocol.OLD_READ_PARAMS + valid[2:-2])

    assert not device.decode_update_packet(wrong_command)
    assert not device.decode_update_packet(bad_checksum)
    assert not device.decode_update_packet(bad_length)
    assert device.values["mode"] == "professional"
    assert device.values["led_on_off"] is True
    assert device.values["channel_1"] == 42
    handler.assert_not_called()


def test_old_schedule_status_does_not_invent_power_state():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    device.values["led_on_off"] = True
    auto_body = bytes((1,)) + bytes(16)

    assert device.decode_update_packet(protocol.old_packet(protocol.OLD_READ_PARAMS + auto_body))
    assert device.values["mode"] == "automatic"
    assert device.values["led_on_off"] is True

    device.values["led_on_off"] = False
    pro_body = bytes((2, 4)) + bytes(24)

    assert device.decode_update_packet(protocol.old_packet(protocol.OLD_READ_PARAMS + pro_body))
    assert device.values["mode"] == "professional"
    assert device.values["led_on_off"] is False


def test_plant_pro_status_packet_updates_power_mode_and_all_channels():
    device = _make_device(
        name="PlantPro_AABBCC",
        model="Plant Pro 4.0 Bluetooth LED",
    )
    status = bytes.fromhex("d2 a8 00 0e 01 00 02 f5 03 18 64 04 14 05 18 1e 06 18 28 07 18 32")

    assert device.decode_update_packet(status)
    assert device.firmware_version == "14"
    assert device.diagnostics["firmware_version"] == "14"
    assert device.values["mode"] == "manual"
    assert device.values["led_on_off"] is True
    assert device.values["channel_1"] == 100
    assert device.values["channel_2"] == 20
    assert device.values["channel_5"] == 50
    assert device._channel_count_hint == 5


def test_facebd_status_records_locally_reported_firmware_version():
    device = _make_device(name="AquaSky3.0_Test", model="AquaSky 3.0 Bluetooth LED", product_id=532)

    assert device._decode_wifi_update({protocol.WIFI_FIRMWARE_VERSION_KEY: 27})
    assert device.firmware_version == "27"
    assert device.diagnostics["firmware_version"] == "27"


def test_firmware_version_rejects_non_integer_values():
    device = _make_device(name="AquaSky3.0_Test", model="AquaSky 3.0 Bluetooth LED", product_id=532)

    assert not device._decode_wifi_update({protocol.WIFI_FIRMWARE_VERSION_KEY: True})
    assert not device._decode_plant_pro_update({protocol.SPP_FIRMWARE_VERSION_KEY: "14"})
    assert device.firmware_version is None
    assert "firmware_version" not in device.diagnostics


def test_facebd_state_rejects_wrong_apk_scalar_types():
    device = _make_device(name="AquaSky3.0_Test", model="AquaSky 3.0 Bluetooth LED", product_id=532)
    device.client = _facebd_client()

    assert not device._decode_wifi_update({protocol.WIFI_MODE_KEY: True})
    assert not device._decode_wifi_update({protocol.WIFI_SWITCH_KEY: 1})
    assert not device._decode_wifi_update({protocol.WIFI_MANUAL_KEY: True})
    assert not device._decode_wifi_update({protocol.WIFI_CHANNEL_KEYS[0]: True})


@pytest.mark.parametrize("value", [-1, 101])
def test_facebd_state_rejects_out_of_range_channel_levels(value):
    device = _make_device(name="AquaSky3.0_Test", model="AquaSky 3.0 Bluetooth LED", product_id=532)

    assert not device._decode_wifi_update({protocol.WIFI_CHANNEL_KEYS[0]: value})
    assert device.values["channel_1"] == 0


def test_spp_state_rejects_wrong_apk_scalar_types():
    device = _make_device(name="PlantPro_Test", model="Plant Pro 4.0 Bluetooth LED", product_id=545)

    assert not device._decode_spp_update({protocol.SPP_MODE_KEY: True})
    assert not device._decode_spp_update({protocol.SPP_SWITCH_KEY: 1})
    assert not device._decode_spp_update({protocol.SPP_EFFECT_KEY: True})
    assert not device._decode_spp_update({protocol.SPP_CHANNEL_KEYS[0]: True})


def test_current_state_rejects_unknown_effect_ids_instead_of_reporting_off():
    facebd = _make_device(name="AquaSky3.0_Test", model="AquaSky 3.0 Bluetooth LED", product_id=532)
    facebd.client = _facebd_client()
    facebd.values["effect"] = "Lightning"
    spp = _make_device(name="PlantPro_Test", model="Plant Pro 4.0 Bluetooth LED", product_id=545)
    spp.values["effect"] = "Moon"

    assert not facebd._decode_wifi_update({protocol.WIFI_MANUAL_KEY: 12})
    assert not spp._decode_spp_update({protocol.SPP_EFFECT_KEY: 5})
    assert facebd.values["effect"] == "Lightning"
    assert spp.values["effect"] == "Moon"

    assert facebd._decode_wifi_update({protocol.WIFI_MANUAL_KEY: 0})
    assert spp._decode_spp_update({protocol.SPP_EFFECT_KEY: 0})
    assert facebd.values["effect"] is None
    assert spp.values["effect"] is None


@pytest.mark.parametrize("value", [-1, 101])
def test_spp_state_rejects_out_of_range_channel_levels(value):
    device = _make_device(name="PlantPro_Test", model="Plant Pro 4.0 Bluetooth LED", product_id=545)

    assert not device._decode_spp_update({protocol.SPP_CHANNEL_KEYS[0]: value})
    assert device.values["channel_1"] == 0


def test_facebd_dst_readback_is_recorded_as_fixture_state():
    device = _make_device(name="AquaSky3.0_Test", model="AquaSky 3.0 Bluetooth LED", product_id=532)

    assert device._decode_wifi_update({protocol.WIFI_DST_KEY: True})
    assert device.values["daylight_saving_time"] is True
    assert device.attribute("daylight_saving_time")["is_on"] is True
    assert device.diagnostics["daylight_saving_time"] is True


def test_facebd_dst_control_uses_apk_key_99_packet():
    asyncio.run(_async_test_facebd_dst_control_uses_apk_key_99_packet())


async def _async_test_facebd_dst_control_uses_apk_key_99_packet():
    device = _make_device(name="AquaSky3.0_Test", model="AquaSky 3.0 Bluetooth LED", product_id=532)
    device.client = _facebd_client()
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_daylight_saving_time(True)
    device._async_send_packet.assert_awaited_once_with(protocol.wifi_dst_packet(True))
    assert device.values["daylight_saving_time"] is True
    assert device.diagnostics["daylight_saving_time"] is True
    assert device._expected_state_for_packet(protocol.wifi_dst_packet(True)) == {
        protocol.WIFI_DST_KEY: True,
    }


def test_classic_dst_control_is_rejected_without_a_write():
    asyncio.run(_async_test_classic_dst_control_is_rejected_without_a_write())


async def _async_test_classic_dst_control_is_rejected_without_a_write():
    device = _make_device(service_uuids=["00001002-0000-1000-8000-00805f9b34fb"])
    device.client = SimpleNamespace(
        command_write_uuid="00001001-0000-1000-8000-00805f9b34fb",
        plant_pro_spp=False,
        wifi_facebd=False,
    )
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert not await device.async_set_daylight_saving_time(True)
    device._async_send_packet.assert_not_awaited()
    assert device.diagnostics["status"] == "unsupported_daylight_saving_time"


def test_plant_pro_switch_mode_and_channels_use_spp_packets():
    asyncio.run(_async_test_plant_pro_commands_use_spp_packets())


async def _async_test_plant_pro_commands_use_spp_packets():
    device = _make_device(
        name="PlantPro_AABBCC",
        model="Plant Pro 4.0 Bluetooth LED",
    )
    device.client = SimpleNamespace(
        plant_pro_spp=True,
        command_write_uuid="0000fff2-0000-1000-8000-00805f9b34fb",
        raw_facebd=True,
        wifi_facebd=False,
    )
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_switch("led_on_off", True)
    device._async_send_packet.assert_awaited_once_with(protocol.spp_switch_packet(True))

    device._async_send_packet.reset_mock()
    assert await device.async_select_option("mode", "professional")
    device._async_send_packet.assert_awaited_once_with(protocol.spp_mode_packet(2))

    device.values["mode"] = "manual"
    device.values["led_on_off"] = True
    device._async_send_packet.reset_mock()
    assert await device.async_set_channels({"channel_1": 75})
    device._async_send_packet.assert_awaited_once_with(protocol.spp_single_zone_packet(0, 75))


def test_facebd_single_channel_change_uses_apk_single_zone_packet():
    asyncio.run(_async_test_facebd_single_channel_change_uses_apk_single_zone_packet())


async def _async_test_facebd_single_channel_change_uses_apk_single_zone_packet():
    device = _make_device(product_id=546)
    device.client = _facebd_client()
    device.values.update({"mode": "manual", "led_on_off": True})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_channels({"channel_5": 75})
    device._async_send_packet.assert_awaited_once_with(protocol.wifi_single_zone_packet(4, 75))


def test_exact_channel_change_replaces_cached_light_approximation_and_refreshes_entities():
    asyncio.run(_async_test_exact_channel_change_replaces_cached_light_approximation_and_refreshes_entities())


async def _async_test_exact_channel_change_replaces_cached_light_approximation_and_refreshes_entities():
    device = _make_device(product_id=532)
    device.client = _facebd_client()
    device.values.update({"mode": "manual", "led_on_off": True})
    device.remember_commanded_light(
        {"channel_1": 10, "channel_2": 20, "channel_3": 30, "channel_4": 40},
        rgb=(255, 0, 0),
        brightness=255,
    )
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)
    update_handler = MagicMock()
    device.updates_component.append(update_handler)

    assert await device.async_set_channels({"channel_2": 37})

    device._async_send_packet.assert_awaited_once_with(protocol.wifi_single_zone_packet(1, 37))
    assert device._commanded_channels is None
    assert device._commanded_rgb is None
    assert device._commanded_brightness is None
    update_handler.assert_called_once_with()


def test_spp_multi_channel_change_keeps_all_zone_packet():
    asyncio.run(_async_test_spp_multi_channel_change_keeps_all_zone_packet())


async def _async_test_spp_multi_channel_change_keeps_all_zone_packet():
    device = _make_device(name="PlantPro_AABBCC", model="Plant Pro 4.0 Bluetooth LED", product_id=545)
    device.client = SimpleNamespace(plant_pro_spp=True, wifi_facebd=False)
    device.values.update({"mode": "manual", "led_on_off": True})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_channels({"channel_1": 75, "channel_2": 25})
    device._async_send_packet.assert_awaited_once_with(protocol.spp_all_zone_packet([75, 25, 0, 0, 0]))


def test_classic_single_channel_change_keeps_apk_all_zone_packet():
    asyncio.run(_async_test_classic_single_channel_change_keeps_apk_all_zone_packet())


async def _async_test_classic_single_channel_change_keeps_apk_all_zone_packet():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    device.client = SimpleNamespace(plant_pro_spp=False, wifi_facebd=False)
    device.values.update({"mode": "manual", "led_on_off": True})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_channels({"channel_1": 75})
    device._async_send_packet.assert_awaited_once_with(protocol.old_all_zone_packet([75, 0, 0, 0]))


def test_classic_power_on_precedes_apk_all_zone_packet():
    asyncio.run(_async_test_classic_power_on_precedes_apk_all_zone_packet())


async def _async_test_classic_power_on_precedes_apk_all_zone_packet():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    device.client = SimpleNamespace(plant_pro_spp=False, wifi_facebd=False)
    device.values.update({"mode": "manual", "led_on_off": False})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_channels({"channel_1": 75})
    assert device._async_send_packet.await_args_list == [
        call(protocol.old_switch_packet(True)),
        call(protocol.old_all_zone_packet([75, 0, 0, 0])),
    ]


def test_classic_zero_channels_switches_fixture_off():
    asyncio.run(_async_test_classic_zero_channels_switches_fixture_off())


async def _async_test_classic_zero_channels_switches_fixture_off():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    device.client = SimpleNamespace(plant_pro_spp=False, wifi_facebd=False)
    device.values.update(
        {
            "mode": "manual",
            "led_on_off": True,
            "channel_1": 25,
            "channel_2": 0,
            "channel_3": 0,
            "channel_4": 0,
        }
    )
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_channels({"channel_1": 0})
    assert device._async_send_packet.await_args_list == [
        call(protocol.old_all_zone_packet([0, 0, 0, 0])),
        call(protocol.old_switch_packet(False)),
    ]
    assert device.values["led_on_off"] is False


def test_zero_channels_restore_previous_mode_after_quiet_period():
    asyncio.run(_async_test_zero_channels_restore_previous_mode_after_quiet_period())


async def _async_test_zero_channels_restore_previous_mode_after_quiet_period():
    device = _make_device(
        manual_readback=True,
        name="AquaSky2.0_Test",
        model="AquaSky 2.0 Bluetooth LED",
        product_id=328,
        restore_previous_mode=True,
    )
    device.client = SimpleNamespace(plant_pro_spp=False, wifi_facebd=False)
    device.values.update(
        {
            "mode": "automatic",
            "led_on_off": True,
            "channel_1": 25,
            "channel_2": 0,
            "channel_3": 0,
            "channel_4": 0,
        }
    )
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_value("channel_1", 30)
    assert device.values["mode"] == "manual"
    assert device._channel_restore_mode == "automatic"

    with patch("custom_components.fluvalble.core.device.PREVIOUS_MODE_RESTORE_DELAY", 0):
        assert await device.async_set_value("channel_1", 0)
        restore_task = device._channel_restore_task
        assert restore_task is not None
        await restore_task

    assert device.values["led_on_off"] is False
    assert device.values["mode"] == "automatic"
    assert device._channel_restore_mode is None
    assert device._async_send_packet.await_args_list == [
        call(protocol.old_mode_packet(0)),
        call(protocol.old_all_zone_packet([30, 0, 0, 0])),
        call(protocol.old_all_zone_packet([0, 0, 0, 0])),
        call(protocol.old_switch_packet(False)),
        call(protocol.old_mode_packet(1)),
    ]


def test_zero_channels_do_not_restore_mode_when_option_is_disabled():
    asyncio.run(_async_test_zero_channels_do_not_restore_mode_when_option_is_disabled())


async def _async_test_zero_channels_do_not_restore_mode_when_option_is_disabled():
    device = _make_device(name="AquaSky2.0_Test", product_id=328, manual_readback=True)
    device.client = SimpleNamespace(plant_pro_spp=False, wifi_facebd=False)
    device.values.update({"mode": "automatic", "led_on_off": True, "channel_1": 25})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_value("channel_1", 0)

    assert device.values["mode"] == "manual"
    assert device._channel_restore_mode is None
    assert device._channel_restore_task is None


def test_non_slider_channel_write_does_not_capture_or_schedule_mode_restore():
    asyncio.run(_async_test_non_slider_channel_write_does_not_capture_or_schedule_mode_restore())


async def _async_test_non_slider_channel_write_does_not_capture_or_schedule_mode_restore():
    device = _make_device(name="AquaSky2.0_Test", product_id=328, restore_previous_mode=True, manual_readback=True)
    device.client = SimpleNamespace(plant_pro_spp=False, wifi_facebd=False)
    device.values.update({"mode": "automatic", "led_on_off": True, "channel_1": 25})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_channels({"channel_1": 0})

    assert device.values["mode"] == "manual"
    assert device._channel_restore_mode is None
    assert device._channel_restore_task is None


def test_non_slider_channel_write_cancels_pending_restore_session():
    asyncio.run(_async_test_non_slider_channel_write_cancels_pending_restore_session())


async def _async_test_non_slider_channel_write_cancels_pending_restore_session():
    device = _make_device(name="AquaSky2.0_Test", product_id=328, restore_previous_mode=True, manual_readback=True)
    device.client = SimpleNamespace(plant_pro_spp=False, wifi_facebd=False)
    device.values.update({"mode": "automatic", "led_on_off": True, "channel_1": 25})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_value("channel_1", 0)
    restore_task = device._channel_restore_task
    assert restore_task is not None
    assert await device.async_set_channels({"channel_1": 40})
    await asyncio.sleep(0)

    assert restore_task.done()
    assert device._channel_restore_task is None
    assert device._channel_restore_mode is None


def test_new_channel_action_cancels_pending_mode_restore():
    asyncio.run(_async_test_new_channel_action_cancels_pending_mode_restore())


async def _async_test_new_channel_action_cancels_pending_mode_restore():
    device = _make_device(name="AquaSky2.0_Test", product_id=328, restore_previous_mode=True, manual_readback=True)
    device.client = SimpleNamespace(plant_pro_spp=False, wifi_facebd=False)
    device.values.update({"mode": "automatic", "led_on_off": True, "channel_1": 25})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_value("channel_1", 0)
    restore_task = device._channel_restore_task
    assert restore_task is not None
    assert await device.async_set_value("channel_1", 40)
    await asyncio.sleep(0)

    assert restore_task.done()
    assert device._channel_restore_task is None
    assert device._channel_restore_mode == "automatic"
    assert device.values["mode"] == "manual"


def test_explicit_mode_action_cancels_pending_restore_and_saved_mode():
    asyncio.run(_async_test_explicit_mode_action_cancels_pending_restore_and_saved_mode())


async def _async_test_explicit_mode_action_cancels_pending_restore_and_saved_mode():
    device = _make_device(name="AquaSky2.0_Test", product_id=328, restore_previous_mode=True, manual_readback=True)
    device.client = SimpleNamespace(plant_pro_spp=False, wifi_facebd=False)
    device.values.update({"mode": "professional", "led_on_off": True, "channel_1": 25})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_value("channel_1", 0)
    restore_task = device._channel_restore_task
    assert restore_task is not None
    assert await device.async_select_option("mode", "automatic")
    await asyncio.sleep(0)

    assert restore_task.done()
    assert device._channel_restore_task is None
    assert device._channel_restore_mode is None
    assert device.values["mode"] == "automatic"


def test_explicit_power_action_cancels_pending_restore_and_saved_mode():
    asyncio.run(_async_test_explicit_power_action_cancels_pending_restore_and_saved_mode())


async def _async_test_explicit_power_action_cancels_pending_restore_and_saved_mode():
    device = _make_device(name="AquaSky2.0_Test", product_id=328, restore_previous_mode=True, manual_readback=True)
    device.client = SimpleNamespace(plant_pro_spp=False, wifi_facebd=False)
    device.values.update({"mode": "automatic", "led_on_off": True, "channel_1": 25})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_value("channel_1", 0)
    restore_task = device._channel_restore_task
    assert restore_task is not None
    assert await device.async_set_switch("led_on_off", True)
    await asyncio.sleep(0)

    assert restore_task.done()
    assert device._channel_restore_task is None
    assert device._channel_restore_mode is None
    assert device.values["mode"] == "manual"


def test_unload_cleanup_cancels_pending_mode_restore():
    asyncio.run(_async_test_unload_cleanup_cancels_pending_mode_restore())


async def _async_test_unload_cleanup_cancels_pending_mode_restore():
    device = _make_device(name="AquaSky2.0_Test", product_id=328, restore_previous_mode=True)
    device._channel_restore_mode = "automatic"
    device._schedule_channel_mode_restore()
    restore_task = device._channel_restore_task
    assert restore_task is not None

    await device.async_cancel_channel_mode_restore()

    assert restore_task.done()
    assert device._channel_restore_task is None
    assert device._channel_restore_mode is None


def test_classic_manual_preset_actions_use_apk_packets():
    asyncio.run(_async_test_classic_manual_preset_actions_use_apk_packets())


async def _async_test_classic_manual_preset_actions_use_apk_packets():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    device.client = SimpleNamespace(plant_pro_spp=False, wifi_facebd=False)
    device.values.update(
        {
            "mode": "manual",
            "led_on_off": True,
            "channel_1": 12,
            "channel_2": 22,
            "channel_3": 32,
            "channel_4": 42,
            "native_manual_presets": [
                [10, 20, 30, 40],
                [11, 21, 31, 41],
                [12, 22, 32, 42],
                [13, 23, 33, 43],
            ],
        }
    )
    device._async_prepare_command = AsyncMock(return_value=True)
    device.async_set_channels = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_recall_manual_preset(2)
    device.async_set_channels.assert_awaited_once_with(
        {"channel_1": 11, "channel_2": 21, "channel_3": 31, "channel_4": 41},
        force=True,
    )

    assert await device.async_save_manual_preset(4)
    device._async_send_packet.assert_awaited_once_with(protocol.old_save_manual_preset_packet(3))
    assert device.values["native_manual_presets"][3] == [12, 22, 32, 42]
    assert device.diagnostics["manual_preset_slot"] == 4


def test_classic_manual_preset_actions_reject_unavailable_or_unsupported_state():
    asyncio.run(_async_test_classic_manual_preset_actions_reject_unavailable_or_unsupported_state())


async def _async_test_classic_manual_preset_actions_reject_unavailable_or_unsupported_state():
    classic = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    classic.client = SimpleNamespace(plant_pro_spp=False, wifi_facebd=False)
    classic._async_prepare_command = AsyncMock(return_value=True)
    classic.async_refresh_state = AsyncMock(return_value=True)
    classic.async_set_channels = AsyncMock(return_value=True)

    assert not await classic.async_recall_manual_preset(1)
    assert classic.diagnostics["status"] == "manual_preset_unavailable"
    classic.async_set_channels.assert_not_awaited()

    classic.values["native_manual_presets"] = [[10, 20, 30, 40]] * 4
    classic.values["led_on_off"] = False
    assert not await classic.async_recall_manual_preset(1)
    assert classic.diagnostics["status"] == "manual_preset_requires_light_on"

    classic.values["mode"] = "automatic"
    classic._async_send_packet = AsyncMock(return_value=True)
    assert not await classic.async_save_manual_preset(1)
    assert classic.diagnostics["status"] == "manual_preset_requires_manual_mode"
    classic._async_send_packet.assert_not_awaited()

    unknown = _make_device(name="Unknown_Test")
    unknown._async_prepare_command = AsyncMock(return_value=True)
    unknown._async_send_packet = AsyncMock(return_value=True)

    assert not await unknown.async_save_manual_preset(1)
    assert unknown.diagnostics["status"] == "unsupported_manual_preset"
    unknown._async_send_packet.assert_not_awaited()


def test_effect_restore_keeps_complete_channel_packet():
    asyncio.run(_async_test_effect_restore_keeps_complete_channel_packet())


async def _async_test_effect_restore_keeps_complete_channel_packet():
    device = _make_device(product_id=546)
    device.client = _facebd_client()
    device.values.update({"mode": "manual", "led_on_off": True, "effect": "Lightning"})
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_set_channels({"channel_1": 75})
    assert [call.args[0] for call in device._async_send_packet.await_args_list] == [
        protocol.wifi_switch_packet(True),
        protocol.wifi_all_zone_packet([75, 0, 0, 0, 0]),
    ]


async def _assert_identify_packet(device, expected_packet):
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_identify()
    device._async_send_packet.assert_awaited_once_with(expected_packet)


def test_identify_uses_transport_specific_apk_command():
    async def run_test():
        classic = _make_device()
        classic.client = SimpleNamespace(plant_pro_spp=False, wifi_facebd=False)
        await _assert_identify_packet(classic, protocol.old_find_packet())

        facebd = _make_device(name="AquaSky3.0_Test")
        facebd.client = SimpleNamespace(
            command_write_uuid="facebd02-7261-6262-6974-696f74626c65",
            plant_pro_spp=False,
            wifi_facebd=True,
        )
        await _assert_identify_packet(facebd, protocol.wifi_find_packet())

        plant_pro = _make_device(name="PlantPro_AABBCC", model="Plant Pro 4.0 Bluetooth LED", product_id=545)
        plant_pro.client = SimpleNamespace(plant_pro_spp=True, wifi_facebd=False)
        await _assert_identify_packet(plant_pro, protocol.spp_find_packet())

    asyncio.run(run_test())


def test_plant_pro_expected_state_uses_spp_keys():
    device = _make_device(
        name="PlantPro_AABBCC",
        model="Plant Pro 4.0 Bluetooth LED",
    )
    device.client = MagicMock(raw_facebd=True, plant_pro_spp=True)
    packet = protocol.spp_all_zone_packet([10, 20, 30, 40, 50])

    assert device._expected_state_for_packet(packet) == {
        protocol.SPP_CHANNEL_KEYS[0]: 10,
        protocol.SPP_CHANNEL_KEYS[1]: 20,
        protocol.SPP_CHANNEL_KEYS[2]: 30,
        protocol.SPP_CHANNEL_KEYS[3]: 40,
        protocol.SPP_CHANNEL_KEYS[4]: 50,
        protocol.SPP_EFFECT_KEY: 0,
    }


def test_plant_pro_clock_action_sends_apk_mesh_clock_packet():
    asyncio.run(_async_test_plant_pro_clock_action_sends_apk_mesh_clock_packet())


def test_facebd_clock_action_follows_apk_clock_read_timezone_order():
    asyncio.run(_async_test_facebd_clock_action_follows_apk_clock_read_timezone_order())


def test_facebd_clock_action_requires_timezone_readback_key():
    asyncio.run(_async_test_facebd_clock_action_requires_timezone_readback_key())


def test_facebd_clock_action_reports_timezone_write_failure():
    asyncio.run(_async_test_facebd_clock_action_reports_timezone_write_failure())


async def _async_test_plant_pro_clock_action_sends_apk_mesh_clock_packet():
    device = _make_device(
        name="PlantPro_AABBCC",
        model="Plant Pro 4.0 Bluetooth LED",
        service_uuids=["0000fff0-0000-1000-8000-00805f9b34fb"],
    )
    device.client = SimpleNamespace(
        plant_pro_spp=True,
        command_write_uuid="0000fff2-0000-1000-8000-00805f9b34fb",
        ensure_connected=AsyncMock(return_value=True),
        request_state=AsyncMock(return_value=True),
        observed_state={},
    )
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_sync_clock(force=True)
    device._async_send_packet.assert_awaited_once()
    packet = device._async_send_packet.await_args.args[0]
    assert device._async_send_packet.await_args.kwargs == {"verify": False}
    assert packet[0] == protocol.MESH_OPCODE_CLOCK
    assert len(packet) == 8
    device.client.request_state.assert_awaited_once_with()
    assert device.diagnostics["status"] == "clock_synced"


async def _async_test_facebd_clock_action_follows_apk_clock_read_timezone_order():
    device = _make_device(
        name="AquaSky3_AABBCC",
        model="AquaSky 3.0 Bluetooth LED",
        service_uuids=["facebd00-7261-6262-6974-696f74626c65"],
    )
    events = []

    async def read_state():
        events.append("state")
        return True

    async def send_packet(packet, *, verify=True):
        decoded = protocol.decode_cbor_map(packet)
        if protocol.WIFI_CLOCK_MS_KEY in decoded:
            events.append("clock")
        elif protocol.WIFI_TZ_OFFSET_KEY in decoded:
            events.append("timezone")
        else:
            raise AssertionError(f"Unexpected clock-sync packet: {packet.hex()}")
        assert verify is False
        return True

    device.client = SimpleNamespace(
        plant_pro_spp=False,
        wifi_facebd=True,
        command_write_uuid="facebd01-7261-6262-6974-696f74626c65",
        ensure_connected=AsyncMock(return_value=True),
        request_state=AsyncMock(side_effect=read_state),
        observed_state={protocol.WIFI_TZ_OFFSET_KEY: 0},
    )
    device._async_send_packet = AsyncMock(side_effect=send_packet)

    assert await device.async_sync_clock(force=True)

    assert events == ["clock", "state", "timezone"]
    assert device.diagnostics["status"] == "clock_synced"


async def _async_test_facebd_clock_action_requires_timezone_readback_key():
    device = _make_device(
        name="AquaSky3_AABBCC",
        model="AquaSky 3.0 Bluetooth LED",
        service_uuids=["facebd00-7261-6262-6974-696f74626c65"],
    )
    device.client = SimpleNamespace(
        plant_pro_spp=False,
        wifi_facebd=True,
        command_write_uuid="facebd01-7261-6262-6974-696f74626c65",
        ensure_connected=AsyncMock(return_value=True),
        request_state=AsyncMock(return_value=True),
        observed_state={protocol.WIFI_FIRMWARE_VERSION_KEY: 1},
    )
    device._async_send_packet = AsyncMock(return_value=True)

    assert await device.async_sync_clock(force=True)

    device._async_send_packet.assert_awaited_once()
    packet = device._async_send_packet.await_args.args[0]
    assert protocol.WIFI_CLOCK_MS_KEY in protocol.decode_cbor_map(packet)


async def _async_test_facebd_clock_action_reports_timezone_write_failure():
    device = _make_device(
        name="AquaSky3_AABBCC",
        model="AquaSky 3.0 Bluetooth LED",
        service_uuids=["facebd00-7261-6262-6974-696f74626c65"],
    )
    device.client = SimpleNamespace(
        plant_pro_spp=False,
        wifi_facebd=True,
        command_write_uuid="facebd01-7261-6262-6974-696f74626c65",
        ensure_connected=AsyncMock(return_value=True),
        request_state=AsyncMock(return_value=True),
        observed_state={protocol.WIFI_TZ_OFFSET_KEY: 0},
    )
    device._async_send_packet = AsyncMock(side_effect=[True, False])

    assert not await device.async_sync_clock(force=True)

    assert device.diagnostics["status"] == "clock_sync_failed"
    assert device.diagnostics["last_error"] == "Unable to sync lamp timezone"


def test_set_channels_skips_unchanged_targets_after_ble_connect():
    asyncio.run(_async_test_set_channels_skips_unchanged_targets_after_ble_connect())


async def _async_test_set_channels_skips_unchanged_targets_after_ble_connect():
    device = _make_device()
    device.values["led_on_off"] = True
    device.values.update(
        {
            "channel_1": 10,
            "channel_2": 20,
            "channel_3": 30,
            "channel_4": 40,
        }
    )
    device._async_prepare_command = AsyncMock()

    assert await device.async_set_channels(
        {
            "channel_1": 10,
            "channel_2": 20,
            "channel_3": 30,
            "channel_4": 40,
        }
    )
    device._async_prepare_command.assert_awaited_once()


def test_set_channels_switches_to_manual_before_write():
    asyncio.run(_async_test_set_channels_switches_to_manual_before_write())


async def _async_test_set_channels_switches_to_manual_before_write():
    device = _make_device(manual_readback=True)
    device.values["mode"] = "automatic"
    device._async_prepare_command = AsyncMock(return_value=True)
    device._async_send_packet = AsyncMock(return_value=True)
    device._async_send_channel_state = AsyncMock(return_value=True)

    assert await device.async_set_channels({"channel_1": 25})

    assert device.values["mode"] == "manual"
    device._async_send_packet.assert_called_once()
    device._async_send_channel_state.assert_called_once()


def test_home_assistant_selects_connectable_esphome_route(monkeypatch):
    asyncio.run(_async_test_home_assistant_selects_connectable_esphome_route(monkeypatch))


async def _async_test_home_assistant_selects_connectable_esphome_route(
    monkeypatch,
):
    from homeassistant.components import bluetooth

    proxy = SimpleNamespace(
        address="AA:BB:CC:DD:EE:FF",
        name="AquaSky3.0_Test",
        details={"source": "fluvalble-proxy"},
    )
    monkeypatch.setattr(
        bluetooth,
        "async_ble_device_from_address",
        MagicMock(return_value=proxy),
    )
    device = Device(
        "AquaSky3.0_Test",
        hass=MagicMock(),
        config_data={
            "mac": proxy.address,
            "model": "AquaSky Bluetooth LED",
        },
    )

    assert device._connectable_ble_device() is proxy
    assert await device._async_find_device() is proxy
    bluetooth.async_ble_device_from_address.assert_called_with(
        device.hass,
        proxy.address,
        connectable=True,
    )


def test_aquasky_facebd_packet_excludes_violet_channel():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED", product_id=328)
    device.values.update(
        {
            "channel_1": 10,
            "channel_2": 20,
            "channel_3": 30,
            "channel_4": 40,
            "channel_5": 50,
        }
    )
    device.client = MagicMock(raw_facebd=True)

    packet = protocol.wifi_all_zone_packet(device._channel_values())
    expected = device._expected_state_for_packet(packet)

    assert device._channel_values() == [10, 20, 30, 40]
    assert expected == {
        protocol.WIFI_MANUAL_KEY: 0,
        protocol.WIFI_CHANNEL_KEYS[0]: 10,
        protocol.WIFI_CHANNEL_KEYS[1]: 20,
        protocol.WIFI_CHANNEL_KEYS[2]: 30,
        protocol.WIFI_CHANNEL_KEYS[3]: 40,
    }
    assert protocol.WIFI_AUTO_SUNRISE_KEY not in expected


def test_five_channel_facebd_packet_preserves_cold_white_channel():
    device = _make_device(product_id=546)
    device.values.update(
        {
            "channel_1": 10,
            "channel_2": 20,
            "channel_3": 30,
            "channel_4": 40,
            "channel_5": 50,
        }
    )
    device.client = _facebd_client()

    packet = protocol.wifi_all_zone_packet(device._channel_values())

    assert device._expected_state_for_packet(packet) == {
        protocol.WIFI_MANUAL_KEY: 0,
        protocol.WIFI_CHANNEL_KEYS[0]: 10,
        protocol.WIFI_CHANNEL_KEYS[1]: 20,
        protocol.WIFI_CHANNEL_KEYS[2]: 30,
        protocol.WIFI_CHANNEL_KEYS[3]: 40,
        protocol.WIFI_CHANNEL_KEYS[4]: 50,
    }


def test_five_channel_facebd_readback_decodes_key_114_as_cold_white():
    device = _make_device(product_id=546)
    device.client = _facebd_client()

    assert device._decode_wifi_update(
        {
            protocol.WIFI_CHANNEL_KEYS[0]: 10,
            protocol.WIFI_CHANNEL_KEYS[1]: 20,
            protocol.WIFI_CHANNEL_KEYS[2]: 30,
            protocol.WIFI_CHANNEL_KEYS[3]: 40,
            protocol.WIFI_CHANNEL_KEYS[4]: 50,
        }
    )

    assert [device.values[channel] for channel in NUMBERS] == [10, 20, 30, 40, 50]
    assert device._channel_count_hint == 5
    assert "native_schedule_readback_at" not in device.diagnostics


def test_partial_facebd_readback_does_not_downgrade_channel_count_hint():
    device = _make_device(product_id=546)
    device.client = _facebd_client()
    device._channel_count_hint = 5

    assert device._decode_wifi_update({protocol.WIFI_CHANNEL_KEYS[0]: 25})

    assert device._channel_count_hint == 5


def test_facebd_service_uuid_selects_facebd_protocol():
    device = _make_device()

    assert (
        device._uses_facebd_protocol(
            "AquaSky3.0_Test",
            ["facebd00-7261-6262-6974-696f74626c65"],
            {},
            {},
        )
        is True
    )


def test_classic_manufacturer_data_is_not_facebd_protocol_evidence():
    device = _make_device(
        name="AquaSky2.0_Test",
        model="AquaSky 2.0 Bluetooth LED",
        lamp_profile=LAMP_PROFILE_AQUASKY,
        service_uuids=["00001000-0000-1000-8000-00805f9b34fb"],
        manufacturer_data={"12592": "3438303130330000000000000000000000000000"},
    )

    assert device.facebd is False
    assert device.numbers() == AQUASKY_NUMBERS


def test_unusual_532_advert_identifies_an_entry_without_a_stored_product_id():
    advertisement = SimpleNamespace(
        rssi=-60,
        service_uuids=["facebd00-7261-6262-6974-696f74626c65"],
        service_data={},
        manufacturer_data={0x1234: b"\x00\x02\x14"},
    )
    device = Device("Light", advertisement=advertisement)
    assert device.product_id == 532

    device.product_id = None
    device.client = SimpleNamespace(command_write_uuid=None, device=None)
    device.update_ble(SimpleNamespace(address="AA:BB:CC:DD:EE:FF", name="Light", details={}), advertisement)
    assert device.product_id == 532


def test_classic_advertisement_fills_firmware_version():
    device = _make_device(name="AquaSky2.0_Test", model="AquaSky 2.0 Bluetooth LED")
    device.client = SimpleNamespace(command_write_uuid=None, device=None)
    updates = []
    device.register_update("firmware_version", lambda: updates.append(device.firmware_version))

    def advertise(key, payload):
        advertisement = SimpleNamespace(manufacturer_data={key: payload}, rssi=-60, service_uuids=[], service_data={})
        device.update_ble(SimpleNamespace(address=device.mac, name=device.name, details={}), advertisement)

    # Not digits, too short, and a current light (532, ASCII "0214"): all stay empty.
    advertise(0x3130, b"48\x00\x01\x02\x03")
    advertise(0x3130, b"4801")
    advertise(0x3230, b"140103")
    assert device.firmware_version is None

    advertise(0x3130, bytes.fromhex("3438303130330000"))
    assert device.product_id == 328
    assert device.firmware_version == "103"
    assert updates[-1] == "103"


@pytest.mark.parametrize("connected", [True, False])
def test_ble_heartbeat_resyncs_clock_only_after_offset_change_on_a_live_link(connected):
    async def run():
        device = _make_device(name="AquaSky2.0_Test", product_id=328)
        hours = 2
        device._local_now = lambda: datetime(2026, 6, 1, 12, tzinfo=timezone(timedelta(hours=hours)))
        device.client = SimpleNamespace(
            command_write_uuid="00001001",
            ensure_connected=AsyncMock(return_value=True),
            request_state=AsyncMock(return_value=True),
            disconnect=AsyncMock(),
            observed_state={},
        )
        device._async_send_packet = AsyncMock(return_value=True)
        assert await device.async_sync_clock()
        device._async_send_packet.reset_mock()
        device.client.ensure_connected.reset_mock()
        device.connected = connected

        device._schedule_clock_resync()
        assert device._clock_resync_task is None
        hours = 1
        device._schedule_clock_resync()

        if not connected:
            assert device._clock_resync_task is None
            device.client.ensure_connected.assert_not_awaited()
            return
        await device._clock_resync_task
        device._async_send_packet.assert_awaited_once_with(protocol.old_clock_packet(device._local_now()), verify=False)

    asyncio.run(run())


def test_ble_ping_loop_calls_the_heartbeat():
    async def run():
        device = _make_device(name="AquaSky2.0_Test", product_id=328)
        client = device._new_client(SimpleNamespace(address=device.mac, name="x", details={}))
        assert client.heartbeat_callback == device._schedule_clock_resync
        if client.connect_task:
            client.connect_task.cancel()
        calls = []
        client.heartbeat_callback = lambda: (calls.append(1), setattr(client, "_stopping", True))
        client._ensure_client = AsyncMock(return_value=None)
        client._initialize_session = AsyncMock(return_value=True)
        client._ping_interval = 0
        client.ping_time = float("inf")
        client.wake_read_uuid = None
        await asyncio.wait_for(client._ping_loop(), 1)
        assert calls == [1]

    asyncio.run(run())


@pytest.mark.parametrize("product_id", [328, 545, 532])
def test_a_clock_change_during_the_sync_is_sent_afterwards(product_id):
    async def run():
        device = _make_device(product_id=product_id)
        hours = 2
        device._local_now = lambda: datetime(2026, 3, 29, 3, tzinfo=timezone(timedelta(hours=hours)))

        async def read():
            nonlocal hours
            hours = 3
            return True

        device.client = SimpleNamespace(
            command_write_uuid="facebd02" if product_id == 532 else "00001001",
            spp_transport=product_id == 545,
            ensure_connected=AsyncMock(return_value=True),
            request_state=read,
            observed_state={protocol.WIFI_TZ_OFFSET_KEY: 120},
        )
        device._async_send_packet = AsyncMock(return_value=True)
        assert await device.async_sync_clock()
        assert device._clock_resync_due()
        assert await device.async_sync_clock(force=True)
        assert not device._clock_resync_due()

    asyncio.run(run())
