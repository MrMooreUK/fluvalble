"""Schedule colour edits preserve hardware timing and use native writes."""

from copy import deepcopy
from contextlib import asynccontextmanager
import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.fluvalble.core.schedule_colours import colour_packet, replace_schedule_colours, editor_schedule
from custom_components.fluvalble.core import protocol
from custom_components.fluvalble.core.products import PRODUCTS


@pytest.mark.parametrize(
    "block,tail",
    [(b"", b""), (bytes((0, 23, 15)), bytes((0, 23, 15))), (bytes((0, 0xFF, 0xFF)), bytes((0, 22, 0)))],
)
def test_classic_shutoff_off_keeps_the_lamps_block(block, tail):
    body = bytes((1, 7, 0, 8, 0, 1, 2, 3, 4, 19, 0, 20, 0, 0, 0, 0, 0)) + block
    raw = protocol.decode_old_auto_schedule(body, channel_count=4)
    assert raw["sleep"] is None
    assert "sleep_off" not in editor_schedule(raw)
    packet = colour_packet(raw, transport="classic", channel_count=4, levels=[5, 2, 3, 4], target="day")
    assert packet[2:-1] == bytes((7, 0, 8, 0, 5, 2, 3, 4, 19, 0, 20, 0, 0, 0, 0, 0)) + tail


def test_issue_133_actual_spp_capture_preserves_auto_and_all_eight_pro_points():
    # Public issue capture: no device identifiers; SPP state in Automatic mode.
    raw = bytes.fromhex(
        "d2 b0 00 0e 01 01 02 f5 03 00 04 18 64 05 00 06 00 07 00 "
        "08 43 0c 1e 1e 09 43 13 1e 1e 0a 42 ff ff "
        "0b 45 32 32 32 32 32 0c 45 00 00 00 00 00 "
        "0d 58 39 08 06 00 00 00 00 00 00 07 00 54 14 49 64 50 "
        "0c 00 54 14 49 64 50 0c 14 32 0c 2c 3c 30 "
        "0d 28 32 0c 2c 3c 30 0e 00 54 14 49 64 50 "
        "11 00 54 14 49 64 50 12 00 00 05 00 00 00 "
        "0e 00 0f 46 7f 0c 00 0e 00 01"
    )
    fields = protocol.decode_cbor_update(raw)
    auto = editor_schedule(protocol.decode_spp_auto_schedule(fields, channel_count=5))
    pro = editor_schedule(protocol.decode_spp_pro_schedule(fields, channel_count=5))
    assert fields[1] == 1
    assert [fields[i] for i in range(3, 8)] == [0, 100, 0, 0, 0]
    assert auto == {
        "sunrise": {"hour": 12, "minute": 30, "ramp": 30},
        "sunset": {"hour": 19, "minute": 30, "ramp": 30},
        "sleep": None,
        "day_levels": [50] * 5,
        "night_levels": [0] * 5,
    }
    assert [p["minute"] for p in pro] == [360, 420, 720, 740, 820, 840, 1020, 1080]
    assert [pro[1][f"channel_{i}"] for i in range(1, 6)] == [84, 20, 73, 100, 80]
    assert [pro[-1][f"channel_{i}"] for i in range(1, 6)] == [0, 5, 0, 0, 0]
    times = {key: deepcopy(auto[key]) for key in ("sunrise", "sunset", "sleep")}
    packet = colour_packet(auto, transport="spp", channel_count=5, levels=[50] * 5, target="day", times=times)
    assert packet == b""
    packet = colour_packet(pro, transport="spp", channel_count=5, levels=[84, 20, 73, 100, 80], target=1)
    assert protocol.decode_cbor_update(packet)[13] == fields[13]


@pytest.mark.parametrize("product_id", sorted(PRODUCTS))
@pytest.mark.parametrize("transport", ["classic", "facebd", "spp"])
def test_all_product_profiles_native_schedules_roundtrip_through_editor(product_id, transport):
    count = PRODUCTS[product_id].channel_count
    canonical_auto = {
        "sunrise": {"hour": 23, "minute": 30, "ramp": 60},
        "sunset": {"hour": 18, "minute": 15, "ramp": 45},
        "sleep": {"hour": 22, "minute": 0},
        "day_levels": list(range(41, 41 + count)),
        "night_levels": list(range(1, 1 + count)),
    }
    canonical_pro = [
        {"minute": minute, **{f"channel_{i}": i * 10 for i in range(1, count + 1)}} for minute in (30, 480, 900, 1380)
    ]

    def decode_auto(packet, baseline=None):
        if transport == "classic":
            return protocol.decode_old_auto_schedule(bytes([1]) + packet[2:-1], channel_count=count)
        fields = protocol.decode_cbor_map(packet) if transport == "facebd" else protocol.decode_cbor_update(packet)
        decode = protocol.decode_wifi_auto_schedule if transport == "facebd" else protocol.decode_spp_auto_schedule
        return decode({**(baseline or {}), **fields}, channel_count=count)

    def decode_pro(packet):
        if transport == "classic":
            return protocol.decode_old_pro_schedule(bytes([2]) + packet[2:-1], channel_count=count)
        fields = protocol.decode_cbor_map(packet) if transport == "facebd" else protocol.decode_cbor_update(packet)
        decode = protocol.decode_wifi_pro_schedule if transport == "facebd" else protocol.decode_spp_pro_schedule
        return decode(fields, channel_count=count)

    times = {key: deepcopy(canonical_auto[key]) for key in ("sunrise", "sunset", "sleep")}
    baseline_fields = {}
    if transport == "facebd":
        baseline_fields = {
            114: [1410, 30],
            115: [1050, 1095],
            116: 1320,
            117: bytes(canonical_auto["day_levels"]),
            118: bytes(canonical_auto["night_levels"]),
        }
        native_auto = protocol.decode_wifi_auto_schedule(baseline_fields, channel_count=count)
    elif transport == "spp":
        baseline_fields = {
            8: bytes([23, 30, 60]),
            9: bytes([18, 15, 45]),
            10: bytes([22, 0]),
            11: bytes(canonical_auto["day_levels"]),
            12: bytes(canonical_auto["night_levels"]),
        }
        native_auto = protocol.decode_spp_auto_schedule(baseline_fields, channel_count=count)
    else:
        native_auto = decode_auto(
            colour_packet(
                canonical_auto,
                transport=transport,
                channel_count=count,
                levels=canonical_auto["day_levels"],
                target="day",
                times=times,
            )
        )
    native_pro = decode_pro(
        colour_packet(
            canonical_pro,
            transport=transport,
            channel_count=count,
            levels=[i * 10 for i in range(1, count + 1)],
            target=1,
        )
    )
    assert editor_schedule(native_auto) == canonical_auto
    assert editor_schedule(native_pro) == canonical_pro
    before = deepcopy((native_auto, native_pro))
    times["sunrise"]["minute"] = 25
    packet = colour_packet(
        native_auto, transport=transport, channel_count=count, levels=[55] * count, target="day", times=times
    )
    expected = replace_schedule_colours(
        native_auto, channel_count=count, levels=[55] * count, target="day", times=times
    )
    if transport != "classic":
        fields = protocol.decode_cbor_update(packet)
        assert set(fields) == ({114, 117} if transport == "facebd" else {8, 11})
    assert editor_schedule(decode_auto(packet, baseline_fields)) == expected
    packet = colour_packet(
        native_pro, transport=transport, channel_count=count, levels=[65] * count, target=1, times=490
    )
    expected = replace_schedule_colours(native_pro, channel_count=count, levels=[65] * count, target=1, times=490)
    assert editor_schedule(decode_pro(packet)) == expected
    assert (native_auto, native_pro) == before


def test_fixture_labels_use_device_names_areas_and_model_not_mac():
    from custom_components.fluvalble.schedule_editor import _fixture_labels
    from custom_components.fluvalble.core.products import product_from_id

    entries = [
        SimpleNamespace(entry_id="a", title="AA:BB:CC:DD:EE:FF", data={"product_id": 328}),
        SimpleNamespace(entry_id="b", title="11:22:33:44:55:66", data={"product_id": 328}),
        SimpleNamespace(entry_id="c", title="77:88:99:AA:BB:CC", data={"product_id": 328}),
    ]
    devices = {
        "a": [SimpleNamespace(name_by_user="Fish tank", name="BLE#0xAABBCCDDEEFF", model="AquaSky", area_id="room")]
    }
    dr = SimpleNamespace(
        async_get=lambda _: None, async_entries_for_config_entry=lambda _, entry: devices.get(entry, [])
    )
    ar = SimpleNamespace(
        async_get=lambda _: SimpleNamespace(async_get_area=lambda _: SimpleNamespace(name="Chris's room"))
    )
    with (
        patch.dict(sys.modules, {"homeassistant.helpers.area_registry": ar}),
        patch("homeassistant.helpers.device_registry.async_get", dr.async_get, create=True),
        patch(
            "homeassistant.helpers.device_registry.async_entries_for_config_entry",
            dr.async_entries_for_config_entry,
            create=True,
        ),
    ):
        labels = _fixture_labels(None, entries)
    assert labels[0] == {"id": "a", "name": "Fish tank · Chris's room"}
    assert labels[1]["name"] == product_from_id(328).model + " (1)"
    assert labels[2]["name"] == product_from_id(328).model + " (2)"


@pytest.mark.parametrize("transport", ["classic", "facebd", "spp"])
@pytest.mark.parametrize("success", [True, False])
def test_classic_commit_settle_precedes_return(transport, success):
    from custom_components.fluvalble.schedule_editor import _write_schedule_packet

    events = []

    async def send(packet, **_):
        events.append("write")
        return success

    async def wait(delay):
        assert delay == 1.5
        events.append("settled")

    device = SimpleNamespace(_async_send_packet=AsyncMock(side_effect=send))
    with patch("custom_components.fluvalble.schedule_editor.asyncio.sleep", side_effect=wait):
        assert asyncio.run(_write_schedule_packet(device, b"packet", transport)) is success
    assert events == (["write", "settled"] if success and transport == "classic" else ["write"])


def test_editor_registers_static_asset_and_commands_once():
    from custom_components.fluvalble.schedule_editor import async_setup_editor

    frontend = SimpleNamespace(add_extra_js_url=MagicMock())
    hass = SimpleNamespace(data={"fluvalble": {}}, http=SimpleNamespace(register_static_path=MagicMock()))
    with (
        patch.dict(sys.modules, {"homeassistant.components.frontend": frontend}),
        patch("custom_components.fluvalble.schedule_editor.vol.Any", lambda *args: object, create=True),
        patch("custom_components.fluvalble.schedule_editor.websocket_api.async_register_command") as register,
    ):
        asyncio.run(async_setup_editor(hass))
        asyncio.run(async_setup_editor(hass))
    hass.http.register_static_path.assert_called_once()
    frontend.add_extra_js_url.assert_called_once()
    assert register.call_count == 4


@pytest.mark.parametrize("count", [4, 5])
@pytest.mark.parametrize("transport", ["classic", "facebd", "spp"])
def test_auto_colour_write_preserves_times(count, transport):
    original = {
        "sunrise": {"hour": 23, "minute": 30, "ramp": 60},
        "sunset": {"hour": 20, "minute": 0, "ramp": 30},
        "sleep": {"hour": 22, "minute": 0},
        "day_levels": [50] * count,
        "night_levels": [5] * count,
    }
    before = deepcopy(original)
    packet = colour_packet(original, transport=transport, channel_count=count, levels=[25] * count, target="day")
    assert original == before
    if transport == "facebd":
        assert protocol.decode_cbor_map(packet) == {117: bytes([25] * count)}
    elif transport == "spp":
        assert protocol.decode_cbor_update(packet) == {11: bytes([25] * count)}
    else:
        assert packet[:6] == bytes([0x68, 7, 23, 30, 0, 30])
        assert packet[6 : 6 + count] == bytes([25] * count)
        assert packet[-4:-1] == bytes([1, 22, 0])


@pytest.mark.parametrize("count", [4, 5])
@pytest.mark.parametrize("transport", ["classic", "facebd", "spp"])
def test_pro_changes_only_selected_point(count, transport):
    original = [{"minute": time, **{f"channel_{i}": 10 for i in range(1, count + 1)}} for time in [60, 480, 900, 1200]]
    before = deepcopy(original)
    edited = replace_schedule_colours(original, channel_count=count, levels=[70] * count, target=2)
    assert original == before
    assert [point["minute"] for point in edited] == [60, 480, 900, 1200]
    assert edited[0] == before[0]
    assert edited[2]["channel_1"] == 70
    assert colour_packet(original, transport=transport, channel_count=count, levels=[70] * count, target=2)


@pytest.mark.parametrize("levels", [[True] * 4, [-1] * 4, [101] * 4, [1] * 5])
def test_invalid_levels_are_rejected(levels):
    with pytest.raises(ValueError):
        replace_schedule_colours({"day_levels": [0] * 4}, channel_count=4, levels=levels, target="day")


def auto_schedule(count=4):
    return {
        "sunrise": {"hour": 8, "minute": 0, "ramp": 30},
        "sunset": {"hour": 20, "minute": 0, "ramp": 30},
        "sleep": {"hour": 22, "minute": 0},
        "day_levels": [50] * count,
        "night_levels": [5] * count,
    }


@pytest.mark.parametrize("transport", ["classic", "facebd", "spp"])
@pytest.mark.parametrize("count", [4, 5])
@pytest.mark.parametrize("sleep_enabled", [True, False])
def test_auto_time_edits_use_native_formats(transport, count, sleep_enabled):
    original = auto_schedule(count)
    original["sleep"] = {"hour": 22, "minute": 0} if sleep_enabled else None
    before = deepcopy(original)
    times = {
        "sunrise": {"hour": 23, "minute": 30, "ramp": 60},
        "sunset": {"hour": 4, "minute": 0, "ramp": 45},
        "sleep": {"hour": 5, "minute": 0} if sleep_enabled else None,
    }
    expected = replace_schedule_colours(original, channel_count=count, levels=[60] * count, target="day", times=times)
    packet = colour_packet(
        original, transport=transport, channel_count=count, levels=[60] * count, target="day", times=times
    )
    assert original == before
    assert expected["night_levels"] == before["night_levels"]
    if transport == "facebd":
        fields = protocol.decode_cbor_map(packet)
        assert fields[114] == [1410, 30]
        assert fields[115] == [195, 240]
        assert set(fields) == ({114, 115, 116, 117} if sleep_enabled else {114, 115, 117})
        assert fields.get(116) == (300 if sleep_enabled else None)
        assert fields[117] == bytes(expected["day_levels"])
    elif transport == "spp":
        fields = protocol.decode_cbor_update(packet)
        assert fields[8] == bytes([23, 30, 60])
        assert fields[9] == bytes([4, 0, 45])
        assert set(fields) == ({8, 9, 10, 11} if sleep_enabled else {8, 9, 11})
        assert fields.get(10) == (bytes([5, 0]) if sleep_enabled else None)
        assert fields[11] == bytes(expected["day_levels"])
    else:
        assert packet[2:6] == bytes([23, 30, 0, 30])
        assert packet[6 + count : 10 + count] == bytes([3, 15, 4, 0])
        assert packet[-4:-1] == bytes([1, 5, 0]) if sleep_enabled else len(packet) == 11 + count * 2


@pytest.mark.parametrize("transport", ["classic", "facebd", "spp"])
@pytest.mark.parametrize("count", [4, 5])
def test_pro_time_changes_preserve_other_points_and_channels(transport, count):
    original = [{"minute": time, **{f"channel_{i}": i for i in range(1, count + 1)}} for time in [60, 480, 900, 1200]]
    before = deepcopy(original)
    packet = colour_packet(
        original, transport=transport, channel_count=count, levels=list(range(1, count + 1)), target=1, times=500
    )
    expected = deepcopy(original)
    expected[1]["minute"] = 500
    if transport == "facebd":
        decoded = protocol.decode_wifi_pro_schedule(protocol.decode_cbor_map(packet), channel_count=count)
    elif transport == "spp":
        decoded = protocol.decode_spp_pro_schedule(protocol.decode_cbor_update(packet), channel_count=count)
        decoded = [
            {
                "minute": int(point["time"][:2]) * 60 + int(point["time"][3:]),
                **{f"channel_{i}": value for i, value in enumerate(point["levels"], 1)},
            }
            for point in decoded
        ]
    else:
        decoded = protocol.decode_old_pro_schedule(bytes([2]) + packet[2:-1], channel_count=count)
    assert decoded == expected
    assert original == before


@pytest.mark.parametrize("times", [-1, 1440, True, 480.5, 60])
def test_pro_rejects_invalid_or_duplicate_time(times):
    points = [{"minute": minute, **{f"channel_{i}": 0 for i in range(1, 5)}} for minute in [60, 480, 900, 1200]]
    with pytest.raises(ValueError):
        colour_packet(points, transport="classic", channel_count=4, levels=[0] * 4, target=1, times=times)


@pytest.mark.parametrize(("transport", "expected"), [("facebd", {114: [495, 525]}), ("spp", {8: bytes([8, 15, 30])})])
def test_auto_timing_only_edit_does_not_write_either_colour_bank(transport, expected):
    original = auto_schedule()
    times = {name: deepcopy(original[name]) for name in ("sunrise", "sunset", "sleep")}
    times["sunrise"]["minute"] = 15
    packet = colour_packet(
        original, transport=transport, channel_count=4, levels=original["day_levels"], target="day", times=times
    )
    assert protocol.decode_cbor_update(packet) == expected


@pytest.mark.parametrize(
    "field,value",
    [
        ("sunrise", {"hour": 24, "minute": 0, "ramp": 30}),
        ("sunrise", {"hour": 8, "minute": 60, "ramp": 30}),
        ("sunrise", {"hour": True, "minute": 0, "ramp": 30}),
        ("sunrise", {"hour": 8, "minute": 0, "ramp": 241}),
        ("sunrise", {"hour": 8, "minute": 0, "ramp": -1}),
        ("sunset", {"hour": 8, "minute": 10, "ramp": 30}),
        ("sleep", {"hour": 12, "minute": 0}),
    ],
)
def test_invalid_auto_times_are_rejected(field, value):
    original = auto_schedule()
    times = {name: deepcopy(original[name]) for name in ("sunrise", "sunset", "sleep")}
    times[field] = value
    with pytest.raises(ValueError):
        colour_packet(original, transport="facebd", channel_count=4, levels=[50] * 4, target="day", times=times)


@pytest.mark.parametrize("confirmed", [True, False])
def test_editor_time_save_requires_exact_hardware_readback(confirmed):
    from custom_components.fluvalble.schedule_editor import async_setup_editor

    original = auto_schedule()
    times = {name: deepcopy(original[name]) for name in ("sunrise", "sunset", "sleep")}
    times["sunrise"]["minute"] = 15
    expected = replace_schedule_colours(original, channel_count=4, levels=[50] * 4, target="day", times=times)

    @asynccontextmanager
    async def transaction(**_):
        yield

    device = SimpleNamespace(
        product_id=None,
        command_transaction=transaction,
        async_supersede=AsyncMock(return_value=True),
        connection_losses=0,
        numbers=lambda: range(4),
        _uses_wifi_protocol=lambda: True,
        _uses_spp_protocol=lambda: False,
        values={"mode": "automatic", "native_auto_schedule": original},
        _async_send_packet=AsyncMock(return_value=True),
    )

    async def refresh(**kwargs):
        if device._async_send_packet.await_count and confirmed:
            device.values["native_auto_schedule"] = expected
        return True

    device.async_refresh_state = refresh
    hass = SimpleNamespace(
        data={"fluvalble": {}},
        http=SimpleNamespace(register_static_path=MagicMock()),
        config_entries=SimpleNamespace(async_get_entry=lambda _: SimpleNamespace(domain="fluvalble")),
    )
    connection = SimpleNamespace(user=SimpleNamespace(is_admin=True), send_result=MagicMock(), send_error=MagicMock())
    with (
        patch.dict(sys.modules, {"homeassistant.components.frontend": SimpleNamespace(add_extra_js_url=MagicMock())}),
        patch("custom_components.fluvalble.schedule_editor.vol.Any", lambda *args: object, create=True),
        patch("custom_components.fluvalble.schedule_editor.websocket_api.async_register_command") as register,
        patch("custom_components.fluvalble.entry_runtime_data", return_value=SimpleNamespace(device=device)),
    ):
        asyncio.run(async_setup_editor(hass))
        save = register.call_args_list[1].args[1]
        asyncio.run(
            save(
                hass,
                connection,
                {
                    "id": 1,
                    "entry_id": "fixture",
                    "schedule": "auto",
                    "target": "day",
                    "levels": [50] * 4,
                    "baseline": deepcopy(original),
                    "times": times,
                },
            )
        )
    device._async_send_packet.assert_awaited_once()
    if confirmed:
        connection.send_result.assert_called_once_with(1, True)
        connection.send_error.assert_not_called()
    else:
        connection.send_error.assert_called_once()
        connection.send_result.assert_not_called()


def _run_save(*, device, entry="valid", schedule="auto", baseline=None, is_admin=True):
    """Register the editor, call the save command once and return the connection mock."""
    from custom_components.fluvalble.schedule_editor import async_setup_editor

    if entry == "valid":
        entry_obj = SimpleNamespace(domain="fluvalble")
    elif entry == "wrong_domain":
        entry_obj = SimpleNamespace(domain="other")
    else:
        entry_obj = None
    hass = SimpleNamespace(
        data={"fluvalble": {}},
        http=SimpleNamespace(register_static_path=MagicMock()),
        config_entries=SimpleNamespace(async_get_entry=lambda _: entry_obj),
    )
    connection = SimpleNamespace(
        user=None if is_admin is None else SimpleNamespace(is_admin=is_admin),
        send_result=MagicMock(),
        send_error=MagicMock(),
    )
    msg = {
        "id": 7,
        "entry_id": "fixture",
        "schedule": schedule,
        "target": "day",
        "levels": [50] * 4,
        "baseline": baseline if baseline is not None else auto_schedule(),
    }
    with (
        patch.dict(sys.modules, {"homeassistant.components.frontend": SimpleNamespace(add_extra_js_url=MagicMock())}),
        patch("custom_components.fluvalble.schedule_editor.vol.Any", lambda *args: object, create=True),
        patch("custom_components.fluvalble.schedule_editor.websocket_api.async_register_command") as register,
        patch("custom_components.fluvalble.entry_runtime_data", return_value=SimpleNamespace(device=device)),
    ):
        asyncio.run(async_setup_editor(hass))
        save = register.call_args_list[1].args[1]
        asyncio.run(save(hass, connection, msg))
    return connection


def _save_device(*, values, refresh_results=(True, True), send_result=True, error_message="Write failed"):
    """Build a fake fixture whose refresh calls return the given results in order."""

    @asynccontextmanager
    async def transaction(**_):
        yield

    results = iter(refresh_results)

    async def refresh(**kwargs):
        return next(results)

    return SimpleNamespace(
        product_id=None,
        command_transaction=transaction,
        async_supersede=AsyncMock(return_value=True),
        connection_losses=0,
        numbers=lambda: range(4),
        _uses_wifi_protocol=lambda: True,
        _uses_spp_protocol=lambda: False,
        values=values,
        async_refresh_state=refresh,
        _async_send_packet=AsyncMock(return_value=send_result),
        command_error_message=lambda: error_message,
    )


@pytest.mark.parametrize(
    ("schedule", "mode"),
    [
        ("auto", "professional"),
        ("auto", "manual"),
        ("auto", None),
        ("professional", "automatic"),
        ("professional", "manual"),
        ("professional", None),
    ],
)
def test_editor_save_rejects_mode_mismatch_without_writing(schedule, mode):
    key = "native_auto_schedule" if schedule == "auto" else "native_pro_schedule"
    device = _save_device(values={"mode": mode, key: auto_schedule()})
    connection = _run_save(device=device, schedule=schedule)
    device._async_send_packet.assert_not_awaited()
    connection.send_result.assert_not_called()
    connection.send_error.assert_called_once_with(
        7,
        "save_failed",
        f"Select {'Automatic' if schedule == 'auto' else 'Professional'} mode on the light first",
    )


@pytest.mark.parametrize(
    ("schedule", "mode", "key"),
    [
        ("auto", "automatic", "native_auto_schedule"),
        ("professional", "professional", "native_pro_schedule"),
    ],
)
@pytest.mark.parametrize("stored", ["changed", None])
def test_editor_save_rejects_stale_baseline_without_writing(schedule, mode, key, stored):
    current = auto_schedule()
    current["sunrise"]["minute"] = 45
    device = _save_device(values={"mode": mode, key: current if stored == "changed" else None})
    connection = _run_save(device=device, schedule=schedule, baseline=auto_schedule())
    device._async_send_packet.assert_not_awaited()
    connection.send_result.assert_not_called()
    connection.send_error.assert_called_once_with(7, "save_failed", "Schedule changed. Reload it before saving")


@pytest.mark.parametrize(
    ("refresh_results", "send_result", "message"),
    [
        ((False,), True, "Unable to read the fixture before saving"),
        ((True,), False, "Write failed"),
        ((True, False), True, "Write sent, but readback failed. Reload to confirm the result"),
    ],
    ids=["pre_write_refresh_fails", "write_fails", "readback_refresh_fails"],
)
def test_editor_save_reports_refresh_write_and_readback_failures(refresh_results, send_result, message):
    original = auto_schedule()
    original["day_levels"] = [20] * 4
    device = _save_device(
        values={"mode": "automatic", "native_auto_schedule": original},
        refresh_results=refresh_results,
        send_result=send_result,
    )
    connection = _run_save(device=device, baseline=deepcopy(original))
    assert device._async_send_packet.await_count == (0 if message.startswith("Unable") else 1)
    connection.send_result.assert_not_called()
    connection.send_error.assert_called_once_with(7, "save_failed", message)


@pytest.mark.parametrize("entry", ["missing", "wrong_domain"])
def test_editor_save_reports_not_found_for_unknown_or_foreign_entry(entry):
    device = _save_device(values={})
    connection = _run_save(device=device, entry=entry)
    connection.send_error.assert_called_once_with(7, "not_found", "Fluval fixture not found")
    connection.send_result.assert_not_called()
    device._async_send_packet.assert_not_awaited()


def test_editor_save_reports_unavailable_when_device_is_none():
    connection = _run_save(device=None)
    connection.send_error.assert_called_once_with(7, "unavailable", "Fixture unavailable")
    connection.send_result.assert_not_called()


@pytest.mark.parametrize("is_admin", [False, None], ids=["non_admin", "no_user"])
def test_editor_save_raises_unauthorized_before_any_fixture_io(is_admin):
    from homeassistant.exceptions import Unauthorized

    original = auto_schedule()
    device = _save_device(values={"mode": "automatic", "native_auto_schedule": original})
    device.async_refresh_state = AsyncMock()
    with pytest.raises(Unauthorized):
        _run_save(device=device, baseline=deepcopy(original), is_admin=is_admin)
    device.async_refresh_state.assert_not_awaited()
    device._async_send_packet.assert_not_awaited()


def test_editor_save_accepts_normalized_baseline_and_verifies_raw_spp_readback():
    native = {
        "sunrise": "08:00",
        "sunrise_ramp": 30,
        "sunset": "20:00",
        "sunset_ramp": 30,
        "sleep": "22:00",
        "day_levels": [50] * 4,
        "night_levels": [5] * 4,
    }
    device = _save_device(values={"mode": "automatic", "native_auto_schedule": deepcopy(native)})
    device._uses_wifi_protocol = lambda: False
    device._uses_spp_protocol = lambda: True
    connection = _run_save(device=device, baseline=editor_schedule(native))
    connection.send_result.assert_called_once_with(7, True)
    connection.send_error.assert_not_called()
    device._async_send_packet.assert_not_awaited()
    assert device.values["native_auto_schedule"] == native
