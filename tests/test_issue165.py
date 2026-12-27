"""AquaSky identity and Manual-bank presentation regressions for issue 165."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from custom_components.fluvalble.core import protocol
from custom_components.fluvalble.core.device import Device
from custom_components.fluvalble.core.discovery import advertised_product_id, discovery_metadata, is_likely_fluval
from custom_components.fluvalble.core.products import PRODUCTS, product_id_from_manufacturer_data
from custom_components.fluvalble.light import FluvalLight
from custom_components.fluvalble.number import FluvalChannelNumber


def advertisement(firmware=10, product=532, *, facebd=True):
    # Raw manufacturer structure begins with firmware, product MSB, product LSB.
    # HA consumes its first two bytes as the little-endian company identifier.
    data = bytes((firmware,)) + product.to_bytes(2, "big")
    return SimpleNamespace(
        manufacturer_data={int.from_bytes(data[:2], "little"): data[2:]},
        service_uuids=["facebd00-7261-6262-6974-696f74626c65"] if facebd else [],
        service_data={},
        rssi=-60,
    )


@pytest.mark.parametrize("firmware", [1, 10, 11, 255])
def test_wifi_layout_identity_is_shared_by_discovery_and_setup(firmware):
    adv = advertisement(firmware)
    assert advertised_product_id(adv) == 532
    assert is_likely_fluval(None, adv)
    metadata = discovery_metadata(None, adv)
    assert metadata["product_id"] == 532
    assert metadata["model"] == "Fluval Aquasky 3.0 LED"


@pytest.mark.parametrize("product", [476, 0, 65535, 545, 564])
def test_wifi_layout_is_not_a_generic_catalogue_search(product):
    assert advertised_product_id(advertisement(product=product)) is None


def test_short_wifi_identity_requires_its_transport_and_exact_position():
    assert advertised_product_id(advertisement(facebd=False)) is None
    assert product_id_from_manufacturer_data({522: b"\x00\x14"}, facebd=True) is None
    assert product_id_from_manufacturer_data({522: b""}, facebd=True) is None


def test_existing_manual_entry_recovers_identity_from_advertisement():
    device = Device("AquaSky", config_data={"mac": "AA:BB:CC:DD:EE:FF"})
    device.client = SimpleNamespace()
    ble = SimpleNamespace(address=device.address, name="AquaSky", details={})
    device.update_ble(ble, advertisement())
    assert device.product_id == 532
    assert device.model_name == "Fluval Aquasky 3.0 LED"
    assert len(device.numbers()) == 4
    assert device.spectrum_profile() == "aquasky_current"


@pytest.mark.parametrize("product", sorted(PRODUCTS))
@pytest.mark.parametrize("transport", ["facebd", "spp"])
@pytest.mark.parametrize("mode", [0, 1, 2])
def test_current_channel_banks_do_not_masquerade_as_scheduled_output(product, transport, mode):
    device = Device("Fluval", config_data={"mac": "AA:BB:CC:DD:EE:FF", "product_id": product})
    device.connected = True
    device.facebd = transport == "facebd"
    device.client = SimpleNamespace(
        spp_transport=transport == "spp", wifi_facebd=transport == "facebd", command_write_uuid=None
    )
    count = len(device.numbers())
    channels = [0] * count
    channels[2] = 3
    if transport == "facebd":
        decode = device._decode_wifi_update
        mode_key, switch_key, keys = 103, 104, protocol.WIFI_CHANNEL_KEYS
    else:
        decode = device._decode_spp_update
        mode_key, switch_key, keys = 1, 2, protocol.SPP_CHANNEL_KEYS
    # Mode and channel values need not arrive in a single notification.
    assert decode({mode_key: mode, switch_key: True})
    assert decode(dict(zip(keys, channels, strict=False)))
    before = deepcopy(device.values)
    light = FluvalLight(device, "light")
    number = FluvalChannelNumber(device, "channel_3")
    assert number._attr_native_value == 3
    assert device.values == before
    if mode:
        assert light._attr_brightness is None
        assert light._attr_rgb_color is None
        assert light._attr_is_on is True
        assert light._attr_extra_state_attributes["channel_values_source"] == "stored_manual"
        assert number._attr_extra_state_attributes["channel_values_source"] == "stored_manual"
    else:
        assert light._attr_brightness is not None
        assert light._attr_rgb_color is not None


def test_schedule_readback_does_not_invent_group_mode_or_manual_levels():
    device = Device("AquaSky", config_data={"mac": "AA:BB:CC:DD:EE:FF", "product_id": 532})
    device.values.update(mode="manual", channel_3=3, channel_4=82)
    before = deepcopy(device.values)
    device._record_native_schedule_readback(
        protocol_name="facebd",
        professional=[{"minute": 540, "channel_1": 20, "channel_2": 10, "channel_3": 20, "channel_4": 40}],
    )
    for key in ("mode", "channel_1", "channel_2", "channel_3", "channel_4"):
        assert device.values[key] == before[key]


def test_return_to_manual_restores_normal_colour_presentation():
    device = Device("AquaSky", config_data={"mac": "AA:BB:CC:DD:EE:FF", "product_id": 532})
    device.connected = True
    device.facebd = True
    device._decode_wifi_update({103: 2, 104: True, 110: 20, 111: 10, 112: 20, 113: 40})
    light = FluvalLight(device, "light")
    assert light._attr_brightness is None
    device._decode_wifi_update({103: 0})
    light.internal_update()
    assert light._attr_brightness is not None
    assert light._attr_rgb_color is not None
    assert light._attr_extra_state_attributes is None
