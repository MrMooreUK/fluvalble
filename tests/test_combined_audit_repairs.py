"""Regressions for all nine combined-review findings and their boundaries."""

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.fluvalble import FluvalRuntimeData
from custom_components.fluvalble.core import protocol
from custom_components.fluvalble.core.products import PRODUCTS
from custom_components.fluvalble.core.schedule_colours import professional_batch_packet, replace_professional_batch
from tests.test_last_manual_settings import make_device, report
from tests.test_device import _old_manual_status
from tests.test_client import _make_client

ROUTES = [("classic", 328), ("facebd", 532), ("spp", 545)]


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [OSError("unreadable"), HomeAssistantError("unreadable")])
async def test_unreadable_manual_storage_does_not_allow_overwrite(error):
    from custom_components.fluvalble import manual_settings

    store = SimpleNamespace(async_load=AsyncMock(side_effect=error))
    with patch.object(manual_settings, "_store", return_value=store):
        attach = await manual_settings.async_manual_settings_storage(None, None)
    d = make_device(328, "classic")
    attach(d)
    assert d._manual_settings_save is None


def _classic_power_fixture(product):
    from custom_components.fluvalble.core.client import LEGACY_COMMAND_WRITE_UUIDS
    from custom_components.fluvalble.light import FluvalLight

    device = make_device(product, "classic")
    device._async_prepare_command = type(device)._async_prepare_command.__get__(device)
    device._async_ensure_client = AsyncMock(return_value=True)
    device.values.update(mode="manual", led_on_off=False)
    client = _make_client()
    device.client = client
    client.client = SimpleNamespace(is_connected=True)
    client.command_write_uuid = LEGACY_COMMAND_WRITE_UUIDS[0]
    client.init_write_uuid = client.command_write_uuid
    client.ready_callback = device._async_on_client_ready
    client.state_ready_callback = device._async_on_client_state_ready
    client.update_callback = device.decode_update_packet
    client.ping = MagicMock()
    client._wait_for_command_gap = AsyncMock()
    client._write_packet = AsyncMock()
    client.request_state = AsyncMock(return_value=False)
    return device, client, FluvalLight(device, "light")


@pytest.mark.asyncio
@pytest.mark.parametrize("product", [pid for pid, profile in PRODUCTS.items() if profile.manual_preset_count])
@pytest.mark.parametrize("mode", ["manual", "automatic", "professional"])
async def test_plain_classic_power_on_with_known_output_does_not_need_initial_state(product, mode):
    from homeassistant.exceptions import HomeAssistantError

    device, client, light = _classic_power_fixture(product)
    if mode == "manual":
        assert client._dispatch_update(_old_manual_status([200] * len(device.numbers()), flags=0))
    else:
        device.values["mode"] = mode
        device._control_readback_revision["mode"] += 1

    await light.async_turn_on()

    assert [call.args[1][:2] for call in client._write_packet.await_args_list] == [b"\x68\x0e", b"\x68\x03"]
    assert device.values["led_on_off"]
    client.request_state.assert_not_awaited()
    assert not client._session_initialized
    # Explicit colour still requires a valid bank on the same link.
    with pytest.raises(HomeAssistantError, match="Initial fixture state was not received"):
        await light.async_turn_on(rgb_color=(0, 255, 0))
    assert client.request_state.await_count == 2
    assert client._write_packet.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("initial", ["unknown", "zero", "became_zero", "unconfirmed_schedule"])
async def test_plain_classic_power_on_keeps_default_colour_for_zero_readback(initial):
    device, client, light = _classic_power_fixture(328)
    zero = _old_manual_status([0] * len(device.numbers()), flags=0)
    if initial == "zero":
        assert client._dispatch_update(zero)
    elif initial == "became_zero":
        assert client._dispatch_update(_old_manual_status([200] * len(device.numbers()), flags=0))
        original_ready = client.ready_callback

        async def ready():
            await original_ready()
            assert client._dispatch_update(zero)

        client.ready_callback = ready
    elif initial == "unconfirmed_schedule":
        device.values["mode"] = "automatic"

    async def read(**_):
        # The initial read must happen before any power or channel write.
        assert [call.args[1][:2] for call in client._write_packet.await_args_list] == [b"\x68\x0e"]
        return client._dispatch_update(zero)

    client.request_state = AsyncMock(side_effect=read)
    await light.async_turn_on()

    client.request_state.assert_awaited_once()
    assert b"\x68\x04" in [call.args[1][:2] for call in client._write_packet.await_args_list]
    assert device.values["led_on_off"]
    assert any(device.values[channel] for channel in device.numbers())


@pytest.mark.asyncio
@pytest.mark.parametrize("during_write", [False, True])
async def test_late_classic_background_read_cannot_undo_power_on(during_write):
    device, client, light = _classic_power_fixture(328)
    device.register_update("light", light.internal_update)
    off = _old_manual_status([200] * 4, flags=0)
    assert client._dispatch_update(off)
    assert await client._initialize_session(client.client, background=True)
    power_revision = device._control_readback_revision["led_on_off"]

    async def write(_, packet):
        if during_write and packet == protocol.old_switch_packet(True):
            client._dispatch_update(off)

    client._write_packet.side_effect = write
    await light.async_turn_on()
    if not during_write:
        # A damaged frame does not consume the outstanding read.
        assert not client._dispatch_update(off[:-1])
        client._dispatch_update(off)
    assert device.values["led_on_off"] is True
    assert light._attr_is_on is True
    assert device._control_readback_revision["led_on_off"] == power_revision

    # Read the fixture again, this time after the command. The same wire
    # bytes must update power when they are no longer the pre-write reply.
    async def fresh_read(_, packet):
        assert packet == protocol.old_read_params_packet()
        assert client._dispatch_update(off)

    client._write_packet.side_effect = fresh_read
    client.request_state = type(client).request_state.__get__(client)
    assert await client.request_state()
    assert device.values["led_on_off"] is False
    assert light._attr_is_on is False
    assert device._control_readback_revision["led_on_off"] == power_revision + 1


@pytest.mark.asyncio
async def test_fresh_classic_read_waits_until_superseded_snapshot_is_drained():
    device, client, light = _classic_power_fixture(328)
    off = _old_manual_status([200] * 4, flags=0)
    assert client._dispatch_update(off)
    assert await client._initialize_session(client.client, background=True)
    await light.async_turn_on()
    client.request_state = type(client).request_state.__get__(client)
    prior_writes = client._write_packet.await_count
    client._write_packet.side_effect = lambda *_: client._dispatch_update(off)
    read = asyncio.create_task(client.request_state())
    try:
        await asyncio.sleep(0)
        assert client._write_packet.await_count == prior_writes
        assert not client._dispatch_update(off)
        assert device.values["led_on_off"] is True
        assert await asyncio.wait_for(read, 1)
        assert device.values["led_on_off"] is False
    finally:
        if not read.done():
            read.cancel()
            await asyncio.gather(read, return_exceptions=True)


@pytest.mark.asyncio
async def test_missing_superseded_classic_reply_retires_link_before_fresh_read():
    _, client, light = _classic_power_fixture(328)
    assert client._dispatch_update(_old_manual_status([200] * 4, flags=0))
    assert await client._initialize_session(client.client, background=True)
    await light.async_turn_on()
    disconnect = client.client.disconnect = AsyncMock()
    client.request_state = type(client).request_state.__get__(client)
    prior_writes = client._write_packet.await_count
    with patch("custom_components.fluvalble.core.client.STATE_NOTIFY_TIMEOUT", 0.01):
        assert not await client.request_state()
    assert client._write_packet.await_count == prior_writes
    assert client.client is None
    disconnect.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("transport,product", [("classic", 328), ("spp", 545)])
async def test_a_report_from_before_the_read_does_not_answer_it(transport, product):
    device, client, _ = _classic_power_fixture(product)
    if transport == "spp":
        device._uses_spp_protocol = lambda: True
        client.raw_facebd = client.spp_transport = True
        client.command_write_uuid = "0000fff2-0000-1000-8000-00805f9b34fb"
    client.request_state = type(client).request_state.__get__(client)
    client.ensure_connected = AsyncMock(return_value=True)
    device.async_refresh_state = type(device).async_refresh_state.__get__(device)
    count = len(device.numbers())
    if transport == "classic":
        auto = bytes((6, 0, 6, 30)) + bytes(count) + bytes((20, 0, 20, 30)) + bytes(count + 3 + 6)
        automatic = protocol.old_packet(bytes((0x68, 5, 1)) + auto)
    else:
        fields = {
            1: 1,
            8: bytes((6, 0, 30)),
            9: bytes((20, 30, 30)),
            10: b"\xff\xff",
            11: bytes(count),
            12: bytes(count),
        }
        automatic = b"\xd2" + protocol.cbor_map(fields)

    async def read_schedule():
        return await device.async_refresh_state(schedule="native_auto_schedule", modes=("automatic",))

    client._wait_for_command_gap = AsyncMock(side_effect=lambda: client._dispatch_update(automatic))
    with patch("custom_components.fluvalble.core.client.STATE_NOTIFY_TIMEOUT", 0.01):
        assert not await read_schedule()
        assert not await device._async_prepare_command(refresh_state=True)
    client._wait_for_command_gap = AsyncMock()
    client._write_packet.side_effect = lambda *_: client._dispatch_update(automatic)
    assert await read_schedule()
    assert await device._async_prepare_command(refresh_state=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("transport,product", [("classic", 328), ("spp", 545)])
@pytest.mark.parametrize("early", ["its first part", "all of it, during the wake read"])
async def test_a_report_begun_before_the_query_does_not_answer_it(transport, product, early):
    from custom_components.fluvalble.core import encryption

    device, client, _ = _classic_power_fixture(product)
    if transport == "spp":
        device._uses_spp_protocol = lambda: True
        client.raw_facebd = client.spp_transport = True
        client.command_write_uuid = "0000fff2-0000-1000-8000-00805f9b34fb"
    client.request_state = type(client).request_state.__get__(client)
    client.ensure_connected = AsyncMock(return_value=True)
    client.wake_read_uuid = "wake"
    client.client.read_gatt_char = AsyncMock()
    device.async_refresh_state = type(device).async_refresh_state.__get__(device)
    count = len(device.numbers())
    if transport == "classic":
        auto = bytes((6, 0, 6, 30)) + bytes(count) + bytes((20, 0, 20, 30)) + bytes(count + 3 + 6)
        parts = encryption.encode_message_chunks(protocol.old_packet(bytes((0x68, 5, 1)) + auto), key=0xA7)
    else:
        fields = {
            1: 1,
            8: bytes((6, 0, 30)),
            9: bytes((20, 30, 30)),
            10: b"\xff\xff",
            11: bytes(count),
            12: bytes(count),
        }
        packet = b"\xd2" + protocol.cbor_map(fields)
        parts = (packet[:20], packet[20:])
    assert len(parts) > 1

    def notify(*chunks):
        for chunk in chunks:
            client.notify_callback(None, bytearray(chunk))

    async def read_schedule():
        with patch("custom_components.fluvalble.core.client.STATE_NOTIFY_TIMEOUT", 0.01):
            return await device.async_refresh_state(schedule="native_auto_schedule", modes=("automatic",))

    if early == "its first part":
        notify(parts[0])
        client._write_packet.side_effect = lambda *_: notify(*parts[1:])
    else:
        client.client.read_gatt_char.side_effect = lambda _uuid: notify(*parts)
    assert not await read_schedule()
    # The report is applied all the same; it only is not the answer.
    assert device.values["mode"] == "automatic" and device.values["native_auto_schedule"]
    assert client._read_restart is None
    client.client.read_gatt_char.side_effect = None
    client._write_packet.side_effect = lambda *_: notify(*parts)
    assert await read_schedule()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "command", ["start the effect", "clear the effect", "set the mode", "set the levels", "set one level"]
)
async def test_a_report_from_while_a_packet_waited_does_not_say_what_the_packet_did(command):
    from tests.test_entities import _classic_manual_state

    levels = [20, 40, 60, 80]
    device, client, light = _classic_power_fixture(328)
    client._session_initialized = True
    running = command == "clear the effect"
    assert client._dispatch_update(_classic_manual_state(9 if running else 0, levels))
    if running:
        device.effect_off_mix = dict(zip(device.numbers(), levels))
    sent = []
    client._write_packet.side_effect = lambda _uuid, packet: sent.append(packet.hex())

    def old_report_once():
        client._wait_for_command_gap.side_effect = None
        # A first-generation light is always sent every level, so none of an older report's levels stand.
        old = [21, 41, 61, 81] if command == "set one level" else levels
        assert client._dispatch_update(_classic_manual_state(9 if running else 0, old))

    client._wait_for_command_gap.side_effect = old_report_once
    if command == "start the effect":
        assert await device.async_set_effect("Full moon")
        assert device.values["effect"] == "Full moon"
        assert device.effect_off_mix == dict(zip(device.numbers(), levels))
    elif command == "clear the effect":
        await light.async_turn_off()
        assert device._channel_values() == [0, 0, 0, 0]
        await light.async_turn_on()
        assert sent[-1] == protocol.old_all_zone_packet(levels).hex()
    elif command == "set the mode":
        assert await device.async_select_option("mode", "automatic")
        assert device.values["mode"] == "automatic"
    elif command == "set the levels":
        assert await device.async_set_channels(dict.fromkeys(device.numbers(), 50))
        assert device._channel_values() == [50, 50, 50, 50]
    else:
        assert await device.async_set_channels({"channel_1": 50})
        assert sent[-1] == protocol.old_all_zone_packet([50, 40, 60, 80]).hex()
        assert device._channel_values() == [50, 40, 60, 80]


@pytest.mark.asyncio
async def test_a_reply_cut_short_does_not_swallow_the_next_reply():
    device, client, _ = _classic_power_fixture(545)
    device._uses_spp_protocol = lambda: True
    client.raw_facebd = client.spp_transport = True
    client.command_write_uuid = "0000fff2-0000-1000-8000-00805f9b34fb"
    client.request_state = type(client).request_state.__get__(client)
    client.ensure_connected = AsyncMock(return_value=True)
    device.async_refresh_state = type(device).async_refresh_state.__get__(device)
    count = len(device.numbers())
    fields = {1: 1, 8: bytes((6, 0, 30)), 9: bytes((20, 30, 30)), 10: b"\xff\xff", 11: bytes(count), 12: bytes(count)}
    packet = b"\xd2" + protocol.cbor_map(fields)
    replies = [(packet[:20],), (packet[:20], packet[20:])]

    def reply(*_):
        for chunk in replies.pop(0):
            client.notify_callback(None, bytearray(chunk))

    client._write_packet.side_effect = reply
    with patch("custom_components.fluvalble.core.client.STATE_NOTIFY_TIMEOUT", 0.01):
        assert not await device.async_refresh_state(schedule="native_auto_schedule")
        assert not client.raw_receive_buffer
        assert await device.async_refresh_state(schedule="native_auto_schedule")


@pytest.mark.asyncio
@pytest.mark.parametrize("ended", ["dropped", "closed", "replaced", "closed without notice"])
async def test_a_read_fails_when_its_connection_ended(ended):
    from custom_components.fluvalble.core import client as client_module
    from tests.test_client import _FakeGattClient, _plant_pro_characteristics

    client = _make_client()
    client.ping = MagicMock()
    client.update_callback = MagicMock(return_value=True)
    status = client.status_callback = MagicMock()
    old = client.client = _FakeGattClient(_plant_pro_characteristics())
    new = _FakeGattClient(_plant_pro_characteristics())
    new.start_notify = AsyncMock()
    await client._resolve_characteristics()
    reply = bytearray(b"\xd2" + protocol.cbor_map({1: 1}))

    async def answer_then_end(*_args, **_kwargs):
        client.notify_callback(None, reply)
        if ended == "dropped":
            old.is_connected = False
            client._on_disconnected(old)
        elif ended == "closed":
            await client._safe_disconnect()
        else:
            old.is_connected = False  # and nothing has said so yet
            if ended == "replaced":
                await client._ensure_client()

    old.write_gatt_char = answer_then_end
    new.on_write = lambda *_: client.notify_callback(None, reply)
    with patch.object(client_module, "establish_connection", AsyncMock(return_value=new)):
        assert not await client.request_state()
        if ended == "closed without notice":
            client._session_initialized = True
            assert not client.state_current  # whatever was read on it, the connection is closed
        # The same answer on a connection that stays up is taken.
        assert await client.request_state()
    assert client.update_callback.call_count == 2
    # Whoever read the light on the old connection is told it is gone, also when no callback said so.
    assert [call.args for call in status.call_args_list] == [(False,), (True,)]


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["start the effect", "restore the mix", "show the preview"])
async def test_a_check_of_what_the_light_reported_is_not_made_on_a_new_connection(command):
    from homeassistant.exceptions import HomeAssistantError

    from tests.test_entities import _classic_manual_state

    levels = [20, 40, 60, 80]
    device, client, light = _classic_power_fixture(328)
    client._session_initialized = True
    assert client._dispatch_update(_classic_manual_state(0, levels))
    mix = dict(zip(device.numbers(), levels))
    if command == "restore the mix":
        assert await device.async_set_effect("Full moon")
        await light.async_turn_off()
    sent = []
    client._write_packet.side_effect = lambda _uuid, packet: sent.append(packet.hex())

    def reconnected():
        # A connection made for the packet that waits: nothing was read on it.
        if command != "restore the mix" or sent:
            client._session_initialized = False

    client._wait_for_command_gap.side_effect = reconnected
    if command == "start the effect":
        assert not await device.async_set_effect("Full moon")
        assert not sent and not device.values["effect"] and not device.effect_off_mix
        assert "lost track of the light" in device.command_error_message()
    elif command == "restore the mix":
        with pytest.raises(HomeAssistantError, match="lost track of the light"):
            await light.async_turn_on()
        assert sent == [protocol.old_switch_packet(True).hex()] and device.effect_off_mix == mix
    else:
        device.values["mode"] = "automatic"
        frame = protocol.old_packet(b"\x68\x0c")
        assert await device._async_send_preview(frame, "automatic")
        client._session_initialized = False
        assert not await device._async_send_preview(frame, "automatic")
        assert await device._async_send_preview(frame)  # the stop is always sent
        assert len(sent) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["save", "restore"])
async def test_a_level_write_the_light_ignored_is_not_taken_as_confirmed(command):
    from tests.test_last_manual_settings import saved

    device, client, _ = _classic_power_fixture(328)
    client._session_initialized = True
    device.async_refresh_state = type(device).async_refresh_state.__get__(device)
    persist = AsyncMock()
    device.configure_manual_settings(saved(device, [70, 60, 50, 40]), persist)

    def report(**_):
        # The light keeps reporting what it shows, also while each packet waits, and takes no packet.
        assert client._dispatch_update(_old_manual_status([100, 200, 300, 400]))
        return True

    report()
    client.request_state.side_effect = report
    client._wait_for_command_gap.side_effect = report
    if command == "save":
        assert await device.async_set_channels(dict.fromkeys(device.numbers(), 50))
        assert device.diagnostics["last_manual_settings_status"] == "unconfirmed"
    else:
        assert not await device.async_restore_last_manual_settings()
        assert device.diagnostics["status"] == "manual_restore_unconfirmed"
    persist.assert_not_awaited()
    assert list(device._last_manual_settings.values()) == [70, 60, 50, 40]
    assert device._channel_values() == [10, 20, 30, 40]


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["start the effect", "clear the effect"])
async def test_a_report_begun_before_a_packet_left_does_not_say_what_the_packet_did(command):
    from custom_components.fluvalble.core import encryption
    from tests.test_entities import _classic_manual_state

    levels = [20, 40, 60, 80]
    device, client, light = _classic_power_fixture(328)
    client._session_initialized = True
    assert client._dispatch_update(_classic_manual_state(0, levels))
    # The light's report from before the packet, in the two notifications it comes in.
    first, last = encryption.encode_message_chunks(
        _classic_manual_state(9 if command == "clear the effect" else 0, levels)
    )
    sent = []
    split = False
    shows = _classic_manual_state(9, levels)

    def gap():
        if split and not sent:
            client.notify_callback(None, first)

    def write(_uuid, packet):
        sent.append(packet.hex())
        if split and len(sent) == 1:
            client.notify_callback(None, last)

    def read(*_args, **_kwargs):
        # What the dropped report said beyond the packet is lost, so the next command reads the light.
        assert client._dispatch_update(shows)
        return True

    client._wait_for_command_gap.side_effect = gap
    client._write_packet.side_effect = write
    client.request_state.side_effect = read
    client._classic_primed = True
    split = command == "start the effect"
    assert await device.async_set_effect("Full moon")
    assert device.values["effect"] == "Full moon"
    assert client.state_current is not split
    sent.clear()
    split = command == "clear the effect"
    await light.async_turn_off()
    assert device._channel_values() == [0, 0, 0, 0]
    assert client.state_current is not split
    shows = _classic_manual_state(0, [0] * 4, power=False)
    await light.async_turn_on()
    assert sent[-1] == protocol.old_all_zone_packet(levels).hex()
    assert client.state_current


@pytest.mark.asyncio
async def test_an_effect_is_not_started_after_a_report_was_dropped():
    from custom_components.fluvalble.core import encryption
    from tests.test_entities import _classic_manual_state

    device, client, _ = _classic_power_fixture(328)
    client._session_initialized = True
    assert client._dispatch_update(_classic_manual_state(0, [20, 40, 60, 80], power=False))
    # The light went to Automatic; its report comes in two notifications, around the power packet.
    auto = bytes((6, 0, 6, 30)) + bytes(4) + bytes((20, 0, 20, 30)) + bytes(4 + 3 + 6)
    first, last = encryption.encode_message_chunks(protocol.old_packet(bytes((0x68, 5, 1)) + auto), key=0xA7)
    sent = []

    def gap():
        if not sent:
            client.notify_callback(None, first)

    def write(_uuid, packet):
        sent.append(packet.hex())
        if len(sent) == 1:
            client.notify_callback(None, last)

    client._wait_for_command_gap.side_effect = gap
    client._write_packet.side_effect = write
    assert not await device.async_set_effect("Full moon")
    assert sent == [protocol.old_switch_packet(True).hex()]
    assert "lost track of the light" in device.command_error_message()


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["the mode", "the schedule"])
async def test_a_schedule_is_not_written_after_a_report_was_dropped(changed):
    from custom_components.fluvalble.core import client as client_module
    from custom_components.fluvalble.core.device import Device
    from custom_components.fluvalble.core.schedule_colours import editor_schedule
    from custom_components.fluvalble.schedule_editor import async_save_schedule
    from tests.test_client import _FakeGattClient, _plant_pro_characteristics

    device = Device("test", config_data={"mac": "AA:BB:CC:DD:EE:FF", "product_id": 545})
    client = device.client = _make_client()
    client.ping = MagicMock()
    device._async_ensure_client = AsyncMock(return_value=True)
    client.update_callback = device.decode_update_packet
    client.status_callback = device.set_connected
    client.state_validator = device._initial_state_complete
    gatt = client.client = _FakeGattClient(_plant_pro_characteristics())
    await client._resolve_characteristics()
    client._session_initialized = True
    device.set_connected(True)
    fields = {1: 1, 2: True, 3: 1, 4: 2, 5: 3, 6: 4, 7: 5, 8: bytes((6, 0, 30)), 9: bytes((20, 30, 30))}
    fields.update({10: b"\xff\xff", 11: bytes(5), 12: bytes(5)})
    baseline = editor_schedule(protocol.decode_spp_auto_schedule(fields))
    written = []

    def notify(data):
        for start in range(0, len(data), 20):
            client.notify_callback(None, bytearray(data[start : start + 20]))

    def report():
        return b"\xd2" + protocol.cbor_map(fields)

    def change():
        fields.update({1: 0} if changed == "the mode" else {11: bytes([79] * 5)})
        notify(report()[:20])

    def on_write(_uuid, data, _response):
        if data == protocol.SPP_READ_PARAMS_PACKET:
            notify(report())
            if device.preview_running:
                asyncio.get_running_loop().call_soon(change)
            return
        command = protocol.decode_cbor_update(data)
        if command == {51: 1439}:
            notify(report()[20:])  # the rest of the report comes as the preview stop leaves
        elif 11 in command:
            written.append(command)

    gatt.on_write = on_write
    with patch.object(client_module, "POST_WRITE_STATE_DELAY", 0.01):
        await device.async_start_preview()
        await asyncio.sleep(0)
        with pytest.raises(ValueError, match="lost track of the light"):
            await async_save_schedule(device, "auto", dict(baseline, day_levels=[80] * 5), baseline=baseline)
        if device.preview_running:
            await device.async_stop_preview()
    assert not written and not client.state_current


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reported",
    ["in parts", "whole", "whole, then the connection was lost", "whole, then an effect", "whole, with old levels"],
)
async def test_levels_are_confirmed_by_one_whole_report_or_a_new_read(reported):
    device = make_device(545, "spp")
    mark = device._report_counts()

    def part(fields):
        assert device.decode_update_packet(b"\xd2" + protocol.cbor_map(fields))

    if reported == "in parts":
        part({1: 0, 3: 50, 4: 50, 5: 50, 6: 50})
        part({7: 50, 14: 0})
    elif "old" in reported:
        part({1: 0, 3: 10, 4: 10, 5: 10, 6: 10, 7: 10, 14: 0})
    else:
        part({1: 0, 3: 50, 4: 50, 5: 50, 6: 50, 7: 50, 14: 0})
    if "lost" in reported:
        device.set_connected(False)
    if "effect" in reported:
        part({14: 1})
    device.async_refresh_state = AsyncMock(return_value=False)
    assert await device._async_confirm_manual(dict.fromkeys(device.numbers(), 50), mark) is (reported == "whole")
    if reported in ("in parts", "whole, then the connection was lost", "whole, with old levels"):
        # Parts do not add up to one state, and neither does a report from a connection that is gone.
        # A light can also answer the level packet with its state from before it.
        device.async_refresh_state.assert_awaited_once_with(manual=True)
    else:
        device.async_refresh_state.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["classic", "spp"])
async def test_a_report_begun_before_a_command_is_dropped_and_a_later_one_applied(transport):
    from custom_components.fluvalble.core import encryption

    _, client, _ = _classic_power_fixture(328 if transport == "classic" else 545)
    client.update_callback = MagicMock(return_value=True)
    client._session_initialized = True
    if transport == "classic":
        chunks = encryption.encode_message_chunks(_old_manual_status([200] * 4))
        client._classic_read_sent = client._classic_read_pending = True
        client._classic_read_drained.clear()
    else:
        client.raw_facebd = client.spp_transport = True
        packet = b"\xd2" + protocol.cbor_map({1: 0, 11: bytes(20), 12: bytes(20)})
        chunks = [bytearray(packet[:20]), bytearray(packet[20:])]
    assert len(chunks) == 2
    client.notify_callback(None, chunks[0])
    assert await client.send_now(b"\x68\x03\x00\x6b", verify=False)  # Off: an On already retires a pending read
    client.notify_callback(None, chunks[1])
    client.update_callback.assert_not_called()
    assert not client.receive_buffer and not client.raw_receive_buffer
    # What the light reported there is not known, so nothing may go by the state read before.
    assert not client.state_current
    if transport == "classic":
        # The read that report answered is over.
        assert not client._classic_read_pending and client._classic_read_drained.is_set()
    for chunk in chunks:
        client.notify_callback(None, chunk)
    client.update_callback.assert_called_once()
    # A first-generation report after a read is the whole state; a current light is read again.
    assert client.state_current is (transport == "classic")


@pytest.mark.asyncio
@pytest.mark.parametrize("reported", ["off after On", "off while the mix waited", "an effect while the mix waited"])
async def test_the_mix_is_kept_until_the_light_is_on_without_an_effect(reported):
    from tests.test_entities import _classic_manual_state

    levels = [20, 40, 60, 80]
    device, client, light = _classic_power_fixture(328)
    client._session_initialized = True
    assert client._dispatch_update(_classic_manual_state(0, levels))
    assert await device.async_set_effect("Full moon")
    await light.async_turn_off()
    mix = dict(zip(device.numbers(), levels))
    assert device.effect_off_mix == mix
    effect = "effect" in reported
    dark = _classic_manual_state(9 if effect else 0, [0] * 4, power=effect)
    sent = []

    def write(_uuid, packet):
        sent.append(packet.hex())
        if reported == "off after On":
            assert client._dispatch_update(dark)

    def gap():
        if reported != "off after On" and sent:
            assert client._dispatch_update(dark)

    client._write_packet.side_effect = write
    client._wait_for_command_gap.side_effect = gap
    await light.async_turn_on()
    assert sent == [protocol.old_switch_packet(True).hex()]
    assert device.effect_off_mix == mix and device._channel_values() == [0, 0, 0, 0]
    assert device.values["led_on_off"] is effect
    if not effect:
        # The next On that the light takes brings the mix back.
        client._write_packet.side_effect = lambda _uuid, packet: sent.append(packet.hex())
        client._wait_for_command_gap.side_effect = None
        await light.async_turn_on()
        assert sent[-1] == protocol.old_all_zone_packet(levels).hex()
        assert device.effect_off_mix is None and device._channel_values() == levels


@pytest.mark.asyncio
@pytest.mark.parametrize("effect", [9, 0])
async def test_the_mix_is_kept_when_the_light_reports_an_effect_or_off_while_it_is_written(effect):
    from tests.test_entities import _classic_manual_state

    levels = [20, 40, 60, 80]
    device, client, light = _classic_power_fixture(328)
    client._session_initialized = True
    assert client._dispatch_update(_classic_manual_state(0, levels))
    assert await device.async_set_effect("Full moon")
    await light.async_turn_off()
    sent = []

    def write(_uuid, packet):
        sent.append(packet.hex())
        if len(sent) == 2:  # the mix: the light shows an effect, or itself off, at these levels instead
            assert client._dispatch_update(_classic_manual_state(effect, levels, power=bool(effect)))

    client._write_packet.side_effect = write
    await light.async_turn_on()
    assert sent == [protocol.old_switch_packet(True).hex(), protocol.old_all_zone_packet(levels).hex()]
    assert device.values["effect"] == ("Full moon" if effect else None)
    assert device.effect_off_mix == dict(zip(device.numbers(), levels))


@pytest.mark.asyncio
@pytest.mark.parametrize("read", [[20, 40, 60, 80], [0, 0, 0, 0]])
async def test_an_effect_the_light_still_reports_after_a_stop_is_not_hidden(read):
    from tests.test_entities import _classic_manual_state

    levels = [20, 40, 60, 80]
    device, client, light = _classic_power_fixture(328)
    client._session_initialized = True
    device.async_refresh_state = type(device).async_refresh_state.__get__(device)
    client.request_state = type(client).request_state.__get__(client)
    persist = AsyncMock()
    device.configure_manual_settings(device.stored_bank(dict.fromkeys(device.numbers(), 70)), persist)
    assert client._dispatch_update(_classic_manual_state(0, levels))
    assert await device.async_set_effect("Full moon")
    assert client._dispatch_update(_classic_manual_state(9, [0] * 4))
    sent = []

    def write(_uuid, packet):
        sent.append(packet.hex())
        if packet == protocol.old_read_params_packet():
            assert client._dispatch_update(_classic_manual_state(9, read))

    client._write_packet.side_effect = write
    assert not await device.async_stop_effect()
    assert device.values["effect"] == "Full moon"
    assert device.effect_off_mix == dict(zip(device.numbers(), levels))
    assert list(device._last_manual_settings.values()) == [70] * 4
    persist.assert_not_awaited()
    sent.clear()
    await light.async_turn_off()
    assert sent[0] == protocol.old_all_zone_packet([0] * 4).hex()  # Off still ends the effect first


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["stop", "restore"])
@pytest.mark.parametrize("read", ["dark", "off", "effect"])
async def test_the_mix_is_owed_until_the_light_is_lit_with_it(command, read):
    from tests.test_entities import _classic_manual_state

    levels = [20, 40, 60, 80]
    device, client, light = _classic_power_fixture(328)
    client._session_initialized = True
    device.async_refresh_state = type(device).async_refresh_state.__get__(device)
    client.request_state = type(client).request_state.__get__(client)
    device.configure_manual_settings(device.stored_bank(dict.fromkeys(device.numbers(), 70)), AsyncMock())
    assert client._dispatch_update(_classic_manual_state(0, levels))
    assert await device.async_set_effect("Full moon")
    assert client._dispatch_update(_classic_manual_state(9, [0] * 4))
    wrote = []
    reply = {
        "dark": _classic_manual_state(0, [0] * 4),
        "off": _classic_manual_state(0, levels, power=False),
        "effect": _classic_manual_state(9, [0] * 4),
    }[read]

    def write(_uuid, packet):
        wrote.append(packet)
        if packet == protocol.old_read_params_packet():
            # Before the levels are written the effect runs; after, the light says what this case is about.
            assert client._dispatch_update(reply if len(wrote) > 1 else _classic_manual_state(9, [0] * 4))

    client._write_packet.side_effect = write
    if command == "stop":
        assert await device.async_stop_effect() is (read != "effect")
    else:
        assert not await device.async_restore_last_manual_settings()
        assert protocol.old_all_zone_packet([70] * 4) in wrote
    # Not the levels that were just refused, and not nothing: the mix from before the effect.
    assert device.effect_off_mix == dict(zip(device.numbers(), levels))


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["all levels", "one level", "brightness", "save P2"])
async def test_levels_cached_before_a_dropped_report_are_not_used_to_fill_in_or_skip(command):
    device = make_device(545, "spp")
    device.client = SimpleNamespace(state_stale=True, last_error=None)
    report(device, "spp", [90] * 5)
    device._async_send_packet = AsyncMock(return_value=True)
    if command == "all levels":
        # The cache says nothing would change; the light may hold other levels, so all five are sent.
        assert await device.async_set_channels(dict.fromkeys(device.numbers(), 90))
        assert protocol.spp_all_zone_packet([90] * 5) in [
            call.args[0] for call in device._async_send_packet.await_args_list
        ]
        return
    if command == "one level":
        assert not await device.async_set_channels({"channel_1": 30})
    elif command == "brightness":
        assert not await device.async_set_master_brightness(50)
    else:
        assert not await device.async_save_manual_preset(2)
    device._async_send_packet.assert_not_awaited()
    assert "lost track" in device.diagnostics["last_error"]


@pytest.mark.asyncio
@pytest.mark.parametrize("before", ["automatic", "off"])
async def test_a_report_dropped_by_the_mode_or_on_packet_does_not_narrow_a_request_for_every_level(before):
    device = make_device(545, "spp")
    device.client = SimpleNamespace(state_stale=False, last_error=None)
    report(device, "spp", [10] * 5)
    if before == "automatic":
        device.values["mode"] = "automatic"
    else:
        device.values["led_on_off"] = False
    sent = []

    async def send(packet, **_):
        sent.append(packet)
        device.client.state_stale = True  # the light's report straddled this packet
        return True

    device._async_send_packet = send
    device._async_remember_manual = AsyncMock()
    asked = dict(zip(device.numbers(), [30, 10, 10, 10, 10]))
    assert await device.async_set_channels(asked)
    # The cache says only one level differs; the light may hold others, so all five are sent.
    assert sent[1:] == [protocol.spp_all_zone_packet([30, 10, 10, 10, 10])]


@pytest.mark.asyncio
async def test_a_first_generation_request_for_one_level_is_refused_when_its_on_packet_dropped_a_report():
    device = make_device(328, "classic")
    device.client = SimpleNamespace(state_stale=False, last_error=None, command_write_uuid=None)
    report(device, "classic", [10] * 4)
    device.values["led_on_off"] = False
    sent = []

    async def send(packet, **_):
        sent.append(packet)
        device.client.state_stale = True  # the light's report straddled this packet
        return True

    device._async_send_packet = send
    # The packet carries every level, and three of them would come from before the dropped report.
    assert not await device.async_set_channels({"channel_1": 30})
    assert sent == [protocol.old_switch_packet(True)]
    assert "lost track" in device.diagnostics["last_error"]


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["all levels to zero", "levels during an effect", "Off during an effect, then On"])
async def test_a_level_packet_answered_with_the_state_from_before_it_is_read_again(command):
    from tests.test_entities import _classic_manual_state

    device, client, _ = _classic_power_fixture(328)
    client._session_initialized = True
    device.async_refresh_state = type(device).async_refresh_state.__get__(device)
    client.request_state = type(client).request_state.__get__(client)
    # Stopping an effect writes the levels the light already holds, so only the effect differs.
    before = [70 if command == "levels during an effect" else 50] * 4
    light = {"effect": 9 if "effect" in command else 0, "levels": before, "power": True}

    def tell():
        assert client._dispatch_update(_classic_manual_state(light["effect"], light["levels"], power=light["power"]))

    def write(_uuid, packet):
        if packet == protocol.old_read_params_packet():
            tell()
        elif packet[:2] == b"\x68\x04":
            tell()  # the state from before this packet
            light.update(effect=0, levels=[int.from_bytes(packet[i : i + 2], "big") // 10 for i in (2, 4, 6, 8)])
        elif packet in (protocol.old_switch_packet(True), protocol.old_switch_packet(False)):
            light["power"] = packet == protocol.old_switch_packet(True)

    client._write_packet.side_effect = write
    tell()
    if command == "all levels to zero":
        assert await device.async_set_channels(dict.fromkeys(device.numbers(), 0))
        assert device._channel_values() == [0] * 4
        return
    if command == "levels during an effect":
        # The old answer still names the effect these levels ended.
        assert await device.async_set_channels(dict.fromkeys(device.numbers(), 70))
        assert device._channel_values() == [70] * 4 and not device.values["effect"]
        return
    device.effect_off_mix = dict.fromkeys(device.numbers(), 40)
    assert await device.async_set_switch("led_on_off", False)
    assert device._channel_values() == [0] * 4
    assert await device.async_set_switch("led_on_off", True)
    assert light == {"effect": 0, "levels": [40] * 4, "power": True}
    assert device._channel_values() == [40] * 4 and device.effect_off_mix is None


@pytest.mark.asyncio
async def test_an_effect_refused_for_an_unanswered_read_still_shows_the_manual_mode_the_light_took():
    device, client, _ = _classic_power_fixture(328)
    client._session_initialized = True
    device.values.update(mode="automatic", led_on_off=True)
    device.async_refresh_state = AsyncMock(return_value=False)
    assert not await device.async_set_effect("Full moon")
    assert device.diagnostics["status"] == "manual_channels_unavailable"
    # The schedule no longer runs on the light; Home Assistant must not go on showing Automatic.
    assert device.values["mode"] == "manual"


@pytest.mark.asyncio
async def test_levels_sent_are_kept_when_the_read_after_an_old_answer_is_not_answered():
    device = make_device(328, "classic")
    report(device, "classic", [10] * 4)
    device.async_refresh_state = AsyncMock(return_value=False)
    await device._async_reread_levels(dict.fromkeys(device.numbers(), 70))
    assert device._channel_values() == [70] * 4


def _spp_link(levels):
    """A 545 on a fake link, its fields, and a second link for a reconnect."""
    from custom_components.fluvalble.core.device import Device
    from tests.test_client import _FakeGattClient, _plant_pro_characteristics

    device = Device("test", config_data={"mac": "AA:BB:CC:DD:EE:FF", "product_id": 545})
    client = device.client = _make_client()
    client.ping = MagicMock()
    device._async_ensure_client = AsyncMock(return_value=True)
    client.update_callback = device.decode_update_packet
    client.status_callback = device.set_connected
    client.state_validator = device._initial_state_complete
    old = client.client = _FakeGattClient(_plant_pro_characteristics())
    new = _FakeGattClient(_plant_pro_characteristics())
    new.start_notify = AsyncMock()
    fields = {1: 0, 2: True, **dict(zip((3, 4, 5, 6, 7), levels)), 14: 0}

    def notify(reply, size=10**6):
        data = b"\xd2" + protocol.cbor_map(reply)
        for start in range(0, len(data), size):
            client.notify_callback(None, bytearray(data[start : start + size]))

    return device, client, old, new, fields, notify


def _spp_timing(new):
    from custom_components.fluvalble.core import client as client_module

    return (
        patch.object(client_module, "establish_connection", AsyncMock(return_value=new)),
        patch.object(client_module, "INITIAL_STATE_TIMEOUT", 0.04),
        patch.object(client_module, "STATE_NOTIFY_TIMEOUT", 0.04),
        patch.object(client_module, "POST_WRITE_STATE_DELAY", 0.01),
    )


@pytest.mark.asyncio
async def test_plain_off_is_sent_after_a_dropped_report_when_the_read_stays_incomplete():
    device, client, old, new, fields, notify = _spp_link([20, 40, 50, 60, 80])
    fields.update({2: False, 11: bytes(5)})
    await client._resolve_characteristics()
    device.set_connected(True)
    sets = []

    def write(_uuid, data, _response):
        if data == protocol.SPP_READ_PARAMS_PACKET:
            notify({1: 0, 2: True} if fields[2] else fields, 20)
            return
        change = protocol.decode_cbor_update(data)
        sets.append(change)
        if change == {2: True}:
            client.notify_callback(None, bytearray(early[20:]))  # the rest of a report begun before On: dropped
        fields.update(change)
        notify(fields, 20)

    old.on_write = write
    a, b, c, d = _spp_timing(new)
    with a, b, c, d:
        assert await client.ensure_connected()
        early = b"\xd2" + protocol.cbor_map(fields)
        client.notify_callback(None, bytearray(early[:20]))
        assert await device.async_set_switch("led_on_off", True)
        assert not client.state_current
        assert await device.async_set_switch("led_on_off", False)
    assert sets == [{2: True}, {2: False}] and old.is_connected and client.client is old
    assert not client.state_current  # a command that checks what the light reported still waits for a full read


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["save", "restore"])
@pytest.mark.parametrize("closed", ["during the write", "silently, at the read"])
async def test_levels_are_not_confirmed_by_reports_from_around_a_lost_connection(command, closed):
    device, client, old, new, fields, notify = _spp_link([10] * 5)
    await client._resolve_characteristics()
    client._session_initialized = True
    device.set_connected(True)
    notify(fields)
    persist = AsyncMock()
    kept = 50 if command == "restore" else 80
    device.configure_manual_settings(device.stored_bank(dict.fromkeys(device.numbers(), kept)), persist)
    asked = {i: 50 for i in (3, 4, 5, 6, 7)}

    def write(_uuid, data, _response):
        if data == protocol.SPP_READ_PARAMS_PACKET:
            if client.client is old and closed.startswith("silently") and wrote:
                notify({**fields, **asked})  # the light never held these levels after this
                old.is_connected = False
            elif client.client is old:
                notify(fields)
            elif not client.state_current:
                notify({**fields, 1: 1, **asked})  # set-up on the new link: Automatic, at the asked levels
            else:
                notify({1: 0, 2: True})
                asyncio.get_running_loop().call_later(0.005, notify, {i: fields[i] for i in (3, 4, 5, 6, 7, 14)})
            return
        if protocol.decode_cbor_update(data) == {2: True}:
            notify(fields)
            return
        wrote.append(data)  # the level write, which the light ignores
        if closed == "during the write":
            old.is_connected = False
            client._on_disconnected(old)

    wrote: list[bytes] = []
    old.on_write = new.on_write = write
    a, b, c, d = _spp_timing(new)
    with a, b, c, d:
        if command == "restore":
            assert not await device.async_restore_last_manual_settings()
        else:
            assert await device.async_set_channels(dict.fromkeys(device.numbers(), 50))
        await asyncio.sleep(0.01)
    assert wrote and device.connection_losses == 1
    assert list(device._last_manual_settings.values()) == [kept] * 5
    persist.assert_not_awaited()


@pytest.mark.asyncio
async def test_set_up_fails_when_its_connection_was_replaced_before_it_ended():
    from custom_components.fluvalble.core import client as client_module
    from custom_components.fluvalble.core.device import Device
    from tests.test_client import _facebd_characteristics, _FakeGattClient

    device = Device("test", config_data={"mac": "AA:BB:CC:DD:EE:FF", "product_id": 532})
    client = device.client = _make_client()
    client.ping = MagicMock()
    client.update_callback = device.decode_update_packet
    client.status_callback = device.set_connected
    client.state_validator = device._initial_state_complete
    client.ready_callback = device._async_on_client_ready
    client.state_ready_callback = device._async_on_client_state_ready
    old = client.client = _FakeGattClient(_facebd_characteristics(), protocol.cbor_map({101: 120, 103: 1, 104: True}))
    new = _FakeGattClient(_facebd_characteristics(), protocol.cbor_map({101: 120, 103: 0, 104: True}))
    new.start_notify = AsyncMock()
    await client._resolve_characteristics()
    device.set_connected(True)

    def find():
        if client.client is old and device._offset_reported:
            old.is_connected = False  # lost before the timezone is written; the light is in Manual by now
        return None

    device._async_find_device = AsyncMock(side_effect=find)
    with patch.object(client_module, "establish_connection", AsyncMock(return_value=new)):
        with pytest.raises(ValueError):
            await device.async_start_preview("automatic")
    assert not client.state_current and not device.preview_running
    assert not device._clock_synced  # the time went to the connection that is gone; the next set-up sends it again


def test_classic_receive_buffer_discards_orphans_and_resets_on_disconnect():
    from custom_components.fluvalble.core.client import MAX_CLASSIC_RECEIVE_BUFFER
    from custom_components.fluvalble.core.encryption import encrypt

    client = _make_client()
    report = MagicMock(return_value=True)
    client.update_callback = report
    client.notify_callback(None, encrypt(b"\x01" * 15))
    assert not client.receive_buffer
    client.notify_callback(None, encrypt(b"\x68\x05\x01"))
    for _ in range(MAX_CLASSIC_RECEIVE_BUFFER // 15 + 1):
        client.notify_callback(None, encrypt(b"\x01" * 15))
    assert not client.receive_buffer
    client.notify_callback(None, encrypt(b"\x68\x05\x01"))
    assert client.receive_buffer
    client.client = object()
    client._on_disconnected(client.client)
    assert not client.receive_buffer
    report.assert_not_called()


def test_diagnostics_hide_addresses_embedded_in_freeform_errors():
    from custom_components.fluvalble.diagnostics import REDACTED, _redact_diagnostics

    report = _redact_diagnostics(
        {
            "gatt": {"last_error": "Failed to connect to AA:BB:CC:DD:EE:FF"},
            "last_diagnostics": {"last_error": "Proxy AA:BB:CC:DD:EE:FF unavailable", "last_status": "connect_failed"},
        }
    )
    assert report["gatt"]["last_error"] == REDACTED
    assert report["last_diagnostics"] == {"last_error": REDACTED, "last_status": "connect_failed"}


@pytest.mark.parametrize(
    ("schedule", "left", "right"),
    [
        (
            "native_auto_schedule",
            {114: [360, 420], 115: [1020, 1080], 116: 65535},
            {117: bytes([20] * 4), 118: bytes(4)},
        ),
        ("native_pro_schedule", {120: 4, 121: [360, 720, 1080, 1200]}, {122: bytes([20] * 16)}),
    ],
)
@pytest.mark.parametrize("active", [False, True])
def test_facebd_schedule_read_combines_only_maps_from_same_request(schedule, left, right, active):
    async def run():
        device = make_device(532, "facebd")
        device.async_refresh_state = type(device).async_refresh_state.__get__(device)
        device._async_ensure_client = AsyncMock(return_value=True)
        client = _make_client()
        device.client = client
        client.raw_facebd = True
        client.update_callback = device.decode_update_packet
        client.notify_uuid = "notify"
        client.state_read_uuids = ["first", "second"]
        client.ensure_connected = AsyncMock(return_value=True)
        mode = 1 if schedule == "native_auto_schedule" else 2
        head = {103: mode, **left}
        responses = AsyncMock(side_effect=[protocol.cbor_map(fields) for fields in (head, {}, {}, right, head, right)])
        client._ensure_client = AsyncMock(return_value=SimpleNamespace(read_gatt_char=responses, is_connected=True))
        with patch("custom_components.fluvalble.core.client.STATE_NOTIFY_TIMEOUT", 0.01):
            target = "active" if active else schedule
            assert not await device.async_refresh_state(schedule=target)
            assert not await device.async_refresh_state(schedule=target)
            assert device._schedule_revisions[schedule] == 0
            assert await device.async_refresh_state(schedule=target)
        assert device._schedule_revisions[schedule] == 1
        assert device.values[schedule]

    asyncio.run(run())


def test_facebd_split_notifications_wake_waiting_schedule_read():
    async def run():
        device = make_device(532, "facebd")
        device.async_refresh_state = type(device).async_refresh_state.__get__(device)
        device._async_ensure_client = AsyncMock(return_value=True)
        client = _make_client()
        device.client = client
        client.raw_facebd = True
        client.update_callback = device.decode_update_packet
        client.notify_uuid = "notify"
        client.ensure_connected = AsyncMock(return_value=True)
        # The GATT read itself contributes no decoded state.
        gatt = SimpleNamespace(read_gatt_char=AsyncMock(return_value=b"\x00"), is_connected=True)
        client._ensure_client = AsyncMock(return_value=gatt)
        waiting = asyncio.Queue()

        def signal_wait(event):
            original_wait = event.wait

            async def wait():
                waiting.put_nowait(None)
                return await original_wait()

            event.wait = wait

        signal_wait(client._state_fragment_event)
        signal_wait(client._state_update_event)
        with patch("custom_components.fluvalble.core.client.STATE_NOTIFY_TIMEOUT", 1):
            read = asyncio.create_task(device.async_refresh_state(schedule="native_auto_schedule"))
            try:
                await asyncio.wait_for(waiting.get(), 1)
                assert client._dispatch_update(
                    protocol.cbor_map({103: 1, 114: [360, 420], 115: [1020, 1080], 116: 65535})
                )
                await asyncio.wait_for(waiting.get(), 1)
                assert not read.done()
                assert device._schedule_revisions["native_auto_schedule"] == 0
                # This half is not a valid schedule on its own and only
                # signals the fragment event, not the accepted-state event.
                assert not client._dispatch_update(protocol.cbor_map({117: bytes([20] * 4), 118: bytes(4)}))
                assert await read, "The final notification must wake the waiting schedule read"
                assert device.values["native_auto_schedule"]["day_levels"] == [20] * 4
                assert device._schedule_revisions["native_auto_schedule"] == 1
            finally:
                if not read.done():
                    read.cancel()
                    await asyncio.gather(read, return_exceptions=True)

    asyncio.run(run())


@pytest.mark.parametrize("transport,product", ROUTES)
def test_startup_accepts_reply_after_normal_verification_deadline(transport, product):
    async def run():
        d = make_device(product, transport)
        c = _make_client()
        c.raw_facebd = transport != "classic"
        c.spp_transport = transport == "spp"
        c.init_write_uuid = "init" if transport == "classic" else None
        c.wake_read_uuid = None
        c.notify_uuid = "notify"
        c.state_read_uuids = ["state"]
        c.client = SimpleNamespace(is_connected=True)
        c._ensure_client = AsyncMock(return_value=c.client)
        c._wait_for_command_gap = AsyncMock()
        c.update_callback = d.decode_update_packet
        c.state_validator = d._initial_state_complete
        c.state_ready_callback = AsyncMock()
        tasks = []

        async def later():
            await asyncio.sleep(0.8)
            if transport == "classic":
                payload = _old_manual_status([10] * 4)
            else:
                keys = protocol.SPP_CHANNEL_KEYS if transport == "spp" else protocol.WIFI_CHANNEL_KEYS
                payload = protocol.cbor_map(
                    {
                        1 if transport == "spp" else 103: 0,
                        2 if transport == "spp" else 104: True,
                        **dict(zip(keys, [10] * len(d.numbers()))),
                    }
                )
            if transport == "spp":
                payload = bytes([protocol.SPP_STATUS_HEADER]) + payload
            c._dispatch_update(payload)

        async def trigger(*args):
            tasks.append(asyncio.create_task(later()))
            return b"\x00"

        c._write_packet = AsyncMock(side_effect=trigger)
        c.client.read_gatt_char = AsyncMock(side_effect=trigger)
        assert await c._initialize_session(c.client)
        await asyncio.gather(*tasks)
        assert c._session_initialized
        c.state_ready_callback.assert_awaited_once()

    asyncio.run(run())


@pytest.mark.parametrize("first", [False, "exception"])
def test_startup_retries_one_failed_read_with_its_own_budget(first):
    from bleak import BleakError

    async def run():
        c = _make_client()
        c.client = SimpleNamespace(is_connected=True)
        c.wake_read_uuid = None
        c.ready_callback = AsyncMock()
        c.state_ready_callback = AsyncMock()
        c.request_state = AsyncMock(side_effect=[BleakError("busy") if first == "exception" else False, True])
        assert await c._initialize_session(c.client)
        assert c.request_state.await_count == 2
        assert all(call.kwargs["timeout"] == 5.0 for call in c.request_state.await_args_list)
        c.ready_callback.assert_awaited_once()
        c.state_ready_callback.assert_awaited_once()

    asyncio.run(run())


def test_failed_initialization_stops_after_two_reads_and_discards_session():
    async def run():
        c = _make_client()
        c.client = SimpleNamespace(is_connected=True)
        c.wake_read_uuid = None
        c._ensure_client = AsyncMock(return_value=c.client)
        c.request_state = AsyncMock(return_value=False)
        c._safe_disconnect = AsyncMock()
        assert not await c.ensure_connected()
        assert c.request_state.await_count == 2
        c._safe_disconnect.assert_awaited_once()
        assert not c._session_initialized

    asyncio.run(run())


@pytest.mark.parametrize("order", ["channels_first", "mode_first"])
def test_unknown_facebd_four_channels_arrive_separately_from_mode_and_power(order):
    d = make_device(None, "facebd")
    c = _make_client()
    c.raw_facebd = True
    c.update_callback = d.decode_update_packet
    channels = dict(zip(protocol.WIFI_CHANNEL_KEYS, [10, 20, 30, 40]))
    pieces = [channels, {103: 0}, {104: True}]
    if order == "mode_first":
        pieces = [{103: 0}, {104: True}, channels]
    for index, fields in enumerate(pieces):
        c._dispatch_update(protocol.cbor_map(fields))
        assert d._initial_state_complete(c.observed_state) is (index == 2)
    assert len(d.numbers()) == 4
    # A later fifth emitter upgrades the provisional layout; a partial four
    # emitter report must never shrink an established five-channel fixture.
    d._decode_wifi_update({protocol.WIFI_CHANNEL_KEYS[4]: 50})
    d._decode_wifi_update(channels)
    assert len(d.numbers()) == 5


@pytest.mark.parametrize("channels_first", [False, True])
def test_facebd_initialization_collects_split_state_characteristics(channels_first):
    """Exercise the complete client gate, not only its completion predicate."""

    async def run():
        d = make_device(None, "facebd")
        c = _make_client()
        c.raw_facebd = True
        c.spp_transport = False
        c.wake_read_uuid = None
        c.notify_uuid = "notify"
        mode_uuid, channels_uuid = "mode-state", "channel-state"
        c.state_read_uuids = [channels_uuid, mode_uuid] if channels_first else [mode_uuid, channels_uuid]
        mode = protocol.cbor_map({protocol.WIFI_MODE_KEY: 0, protocol.WIFI_SWITCH_KEY: True})
        channels = protocol.cbor_map(dict(zip(protocol.WIFI_CHANNEL_KEYS, [10, 20, 30, 40])))
        payloads = {mode_uuid: mode, channels_uuid: channels}

        async def read(uuid):
            # Yield as a GATT read does; initialization cannot finish after
            # receiving just the first half of the required settings.
            await asyncio.sleep(0)
            assert not c._session_initialized
            c.state_ready_callback.assert_not_awaited()
            return payloads[uuid]

        c.client = SimpleNamespace(is_connected=True, read_gatt_char=AsyncMock(side_effect=read))
        c._ensure_client = AsyncMock(return_value=c.client)
        c.update_callback = d.decode_update_packet
        c.state_validator = d._initial_state_complete
        c.state_ready_callback = AsyncMock()
        c.request_state = AsyncMock(wraps=c.request_state)
        assert await c._initialize_session(c.client)
        assert c._session_initialized
        assert len(d.numbers()) == 4
        assert [d.values[key] for key in d.numbers()] == [10, 20, 30, 40]
        assert d.values["mode"] == "manual"
        assert d.values["led_on_off"] is True
        assert [call.args[0] for call in c.client.read_gatt_char.await_args_list] == c.state_read_uuids
        c.request_state.assert_awaited_once()
        c.state_ready_callback.assert_awaited_once_with(
            {
                protocol.WIFI_MODE_KEY: 0,
                protocol.WIFI_SWITCH_KEY: True,
                **dict(zip(protocol.WIFI_CHANNEL_KEYS, [10, 20, 30, 40])),
            }
        )

    asyncio.run(run())


def test_provisional_channel_hint_preserves_existing_registry_rows_and_entities():
    from custom_components.fluvalble.number import setup_channel_entities

    async def run():
        d = make_device(None, "facebd")
        d._channel_count_hint = 5
        runtime = FluvalRuntimeData(device=d)
        registry = SimpleNamespace(
            async_get_entity_id=MagicMock(return_value="number.custom_fifth"), async_remove=MagicMock()
        )
        added = []
        with (
            patch("custom_components.fluvalble.number.require_entry_runtime_data", return_value=runtime),
            patch.dict(
                sys.modules, {"homeassistant.helpers.entity_registry": SimpleNamespace(async_get=lambda _: registry)}
            ),
        ):
            setup_channel_entities(
                SimpleNamespace(async_create_task=asyncio.create_task),
                SimpleNamespace(async_on_unload=MagicMock()),
                d,
                added.extend,
            )
            assert len(added) == 5
            d._channel_count_hint = 4
            for handler in list(d.updates_component):
                handler()
            assert not runtime.background_tasks
            added[-1].internal_update()
            assert added[-1]._attr_available is False
            registry.async_remove.assert_not_called()
            d._channel_count_hint = 5
            for handler in list(d.updates_component):
                handler()
            assert len(added) == 5

    asyncio.run(run())


@pytest.mark.parametrize("transport,product", ROUTES)
def test_failed_partial_write_preserves_post_mode_manual_readback(transport, product):
    async def run():
        d = make_device(product, transport)
        d.values.update(mode="automatic", channel_1=100, channel_2=10)
        levels = [10, 100] + [0] * (len(d.numbers()) - 2)

        async def read(**kwargs):
            report(d, transport, levels)
            return True

        d.async_refresh_state = AsyncMock(side_effect=read)

        async def send(packet):
            return packet == mode_packet(transport)

        d._async_send_packet = AsyncMock(side_effect=send)
        assert not await d.async_set_channels({"channel_1": 40})
        assert [d.values[key] for key in d.numbers()] == levels

    asyncio.run(run())


def mode_packet(transport):
    return {"classic": protocol.old_mode_packet, "facebd": protocol.wifi_mode_packet, "spp": protocol.spp_mode_packet}[
        transport
    ](0)


def bank_packet(transport, levels):
    return {
        "classic": protocol.old_all_zone_packet,
        "facebd": protocol.wifi_all_zone_packet,
        "spp": protocol.spp_all_zone_packet,
    }[transport](levels)


@pytest.mark.parametrize("transport,product", ROUTES)
def test_effect_confirmation_uses_each_commands_own_revision(transport, product):
    async def run():
        d = make_device(product, transport)
        d.values.update(mode="automatic", led_on_off=False)
        if transport == "classic":
            d.conn_info["service_uuids"] = ["00001000-0000-1000-8000-00805f9b34fb"]

        async def send(packet, **_):
            if packet == mode_packet(transport):
                if transport == "classic":
                    d.decode_update_packet(_old_manual_status([0] * 4, flags=0))
                elif transport == "facebd":
                    d._decode_wifi_update({103: 0, 104: False})
                else:
                    d._decode_spp_update({1: 0, 2: False})
            return True

        d._async_send_packet = AsyncMock(side_effect=send)
        assert await d.async_set_effect("Lightning")
        assert d._async_send_packet.await_count == 3
        assert d.values["led_on_off"] is True
        assert d.values["effect"] == "Lightning"

    asyncio.run(run())


def test_four_channel_width_resolves_during_manual_mode_and_is_saved():
    async def run():
        d = make_device(None, "facebd")
        persist = AsyncMock()
        d.configure_manual_settings(None, persist)

        async def send(packet):
            report(d, "facebd", [0] * 4 if packet == mode_packet("facebd") else [50, 20, 0, 0])
            return True

        d._async_send_packet = AsyncMock(side_effect=send)
        assert await d.async_set_channels({"channel_1": 50, "channel_2": 20})
        persist.assert_awaited_once_with(dict(zip(d.numbers(), [50, 20, 0, 0])))
        assert d.has_last_manual_settings()

    asyncio.run(run())


@pytest.mark.parametrize("transport,product", ROUTES)
@pytest.mark.parametrize("mode_response_has_bank", [False, True])
def test_brightness_uses_manual_bank_after_switching_modes(transport, product, mode_response_has_bank):
    async def run():
        d = make_device(product, transport)
        d.values.update(mode="automatic", channel_1=100, channel_2=10)
        levels = [10, 100] + [0] * (len(d.numbers()) - 2)

        async def read(**kwargs):
            report(d, transport, levels)
            return True

        d.async_refresh_state = AsyncMock(side_effect=read)

        async def send(packet):
            if packet == mode_packet(transport):
                if mode_response_has_bank:
                    report(d, transport, levels)
                elif transport == "classic":
                    pass
                elif transport == "facebd":
                    d._decode_wifi_update({103: 0})
                else:
                    d._decode_spp_update({1: 0})
            return True

        d._async_send_packet = AsyncMock(side_effect=send)
        assert await d.async_set_master_brightness(50)
        assert d._async_send_packet.await_args.args[0] == bank_packet(transport, [5, 50] + [0] * (len(d.numbers()) - 2))
        assert d.async_refresh_state.await_count == (0 if mode_response_has_bank else 1)

    asyncio.run(run())


@pytest.mark.parametrize("transport,product", ROUTES)
def test_missing_manual_bank_blocks_relative_brightness_write(transport, product):
    async def run():
        d = make_device(product, transport)
        d._async_send_packet = AsyncMock(return_value=True)
        assert not await d.async_set_master_brightness(50)
        d._async_send_packet.assert_awaited_once_with(mode_packet(transport))
        assert d.diagnostics["status"] == "manual_channels_unavailable"

    asyncio.run(run())


@pytest.mark.parametrize("product", sorted(PRODUCTS))
@pytest.mark.parametrize("transition", [0, 10])
def test_invalid_channels_never_change_a_fixture(product, transition):
    async def run():
        transport = "facebd" if PRODUCTS[product].channel_count == 4 else "spp"
        d = make_device(product, transport)
        before = dict(d.values)
        d._async_send_packet = AsyncMock()
        invalid = f"channel_{len(d.numbers()) + 1}"
        for values in ({invalid: 50}, {"channel_1": 50, invalid: 50}, {}):
            assert not await d.async_set_channels(values, transition=transition)
        assert d.values == before
        d._async_send_packet.assert_not_awaited()
        d._async_prepare_command.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("transport,product", ROUTES)
def test_final_rounded_fade_plateau_is_confirmed_and_saved(transport, product):
    async def run():
        d = make_device(product, transport)
        d.values.update(mode="manual", led_on_off=False)
        persist = AsyncMock()
        d.configure_manual_settings(None, persist)

        async def send(packet):
            if transport == "classic":
                if packet[1] == 4:
                    report(d, transport, [1] + [0] * 3)
            else:
                fields = protocol.decode_cbor_update(packet)
                if (110 if transport == "facebd" else 3) in fields:
                    report(d, transport, [1] + [0] * (len(d.numbers()) - 1))
            return True

        d._async_send_packet = AsyncMock(side_effect=send)
        with patch("custom_components.fluvalble.core.device.asyncio.sleep", new=AsyncMock()):
            assert await d.async_set_channels({"channel_1": 1}, transition=10, step_seconds=2)
        persist.assert_awaited_once_with(dict(zip(d.numbers(), [1] + [0] * (len(d.numbers()) - 1))))

    asyncio.run(run())


async def setup_editor_for_test(runtime, run):
    from custom_components.fluvalble.schedule_editor import async_setup_editor

    entry = SimpleNamespace(domain="fluvalble")
    hass = SimpleNamespace(
        data={"fluvalble": {}},
        http=SimpleNamespace(register_static_path=MagicMock()),
        config_entries=SimpleNamespace(async_get_entry=lambda _: entry),
    )
    connection = SimpleNamespace(user=SimpleNamespace(is_admin=True), send_result=MagicMock(), send_error=MagicMock())
    with (
        patch.dict(sys.modules, {"homeassistant.components.frontend": SimpleNamespace(add_extra_js_url=MagicMock())}),
        patch("custom_components.fluvalble.schedule_editor.vol.Any", lambda *args: object, create=True),
        patch("custom_components.fluvalble.schedule_editor.websocket_api.async_register_command") as register,
        patch("custom_components.fluvalble.entry_runtime_data", side_effect=lambda *args: runtime[0]),
    ):
        await async_setup_editor(hass)
        await run(register.call_args_list[1].args[1], hass, connection)
    return connection


@pytest.mark.parametrize("missing", ["target", "levels", "both"])
def test_incomplete_schedule_edit_is_rejected_before_any_device_read(missing):
    async def run():
        d = make_device()
        message = {
            "id": 1,
            "entry_id": "fixture",
            "schedule": "auto",
            "baseline": {},
            "target": "day",
            "levels": [50] * 5,
        }
        for field in ["target", "levels"] if missing == "both" else [missing]:
            del message[field]

        async def call(save, hass, connection):
            await save(hass, connection, message)

        connection = await setup_editor_for_test([FluvalRuntimeData(device=d)], call)
        connection.send_error.assert_called_once_with(
            1, "invalid_format", "Provide a schedule target and channel levels"
        )
        d.async_refresh_state.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("state", ["absent", "unloading", "replaced_while_waiting"])
def test_schedule_save_handles_unloaded_or_replaced_runtime(state):
    async def run():
        d = make_device()
        runtime = [None if state == "absent" else FluvalRuntimeData(device=d)]
        if state == "unloading":
            runtime[0].unloading = True

        @asynccontextmanager
        async def transaction():
            runtime[0] = FluvalRuntimeData(device=d)
            yield

        if state == "replaced_while_waiting":
            d.command_transaction = transaction
        d._async_send_packet = AsyncMock()

        async def call(save, hass, connection):
            await save(
                hass,
                connection,
                {
                    "id": 1,
                    "entry_id": "fixture",
                    "schedule": "auto",
                    "target": "day",
                    "levels": [50] * 5,
                    "baseline": {},
                },
            )

        connection = await setup_editor_for_test(runtime, call)
        connection.send_error.assert_called_once()
        d._async_send_packet.assert_not_awaited()

    asyncio.run(run())


def pro_points(count=5):
    return [{"minute": minute, **{f"channel_{i}": 50 for i in range(1, count + 1)}} for minute in (60, 480, 900, 1200)]


@pytest.mark.parametrize(
    "transport,count", [("classic", 4), ("classic", 5), ("facebd", 4), ("facebd", 5), ("spp", 4), ("spp", 5)]
)
@pytest.mark.parametrize("reverse", [False, True])
def test_professional_timing_batch_is_one_verified_native_write(transport, count, reverse):
    async def run():
        d = make_device(532 if count == 4 else 545, transport)
        d.values["mode"] = "professional"
        original = pro_points(count)
        changes = [
            {"target": 1, "levels": [60] * count, "times": 1150},
            {"target": 2, "levels": [70] * count, "times": 1100},
        ]
        if reverse:
            changes.reverse()
        expected = replace_professional_batch(original, channel_count=count, changes=changes)
        wire = professional_batch_packet(original, transport=transport, channel_count=count, changes=changes)
        d.values["native_pro_schedule"] = deepcopy(original)

        async def read(**kwargs):
            if d._async_send_packet.await_count:
                if transport == "classic":
                    raw = protocol.old_packet(bytes([0x68, 5, 2]) + wire[2:-1])
                else:
                    fields = protocol.decode_cbor_update(wire)
                    fields[103 if transport == "facebd" else 1] = 2
                    raw = (b"" if transport == "facebd" else b"\xd2") + protocol.cbor_map(fields)
                assert d.decode_update_packet(raw)
            return True

        d.async_refresh_state = AsyncMock(side_effect=read)
        d._async_send_packet = AsyncMock(return_value=True)

        async def call(save, hass, connection):
            await save(
                hass,
                connection,
                {"id": 1, "entry_id": "fixture", "schedule": "professional", "baseline": original, "changes": changes},
            )

        with patch("custom_components.fluvalble.schedule_editor.asyncio.sleep", new=AsyncMock()):
            connection = await setup_editor_for_test([FluvalRuntimeData(device=d)], call)
        connection.send_result.assert_called_once_with(1, {"schedule": expected})
        assert [call.args for call in d._async_send_packet.await_args_list] == [(wire,)]
        assert [point["minute"] for point in expected] == [60, 1100, 1150, 1200]
        assert [point["channel_1"] for point in expected] == [50, 70, 60, 50]
        assert [point["minute"] for point in original] == [60, 480, 900, 1200]

    asyncio.run(run())


@pytest.mark.parametrize(
    "changes",
    [
        [],
        [{"target": 1, "levels": [50] * 5, "times": 60}],
        [{"target": 1, "levels": [50] * 5}, {"target": 1, "levels": [50] * 5}],
        [{"target": True, "levels": [50] * 5}],
        [{"target": 9, "levels": [50] * 5}],
        [{"target": 1, "levels": [True] * 5}],
        [{"target": 1, "levels": [50] * 4}],
        [{"target": 1, "levels": [50] * 5, "times": 1440}],
        [{"target": 1, "levels": [50] * 5, "extra": 1}],
    ],
)
def test_invalid_professional_batches_do_not_mutate_original(changes):
    original = pro_points()
    before = deepcopy(original)
    with pytest.raises(ValueError):
        replace_professional_batch(original, channel_count=5, changes=changes)
    assert original == before


def test_dst_switch_appears_once_after_late_transport_resolution_and_unsubscribes():
    from custom_components.fluvalble.switch import setup_switch_entities

    d = make_device(532, "classic")
    d._uses_wifi_protocol = type(d)._uses_wifi_protocol.__get__(d)
    runtime = FluvalRuntimeData(device=d)
    entry = SimpleNamespace(async_on_unload=MagicMock())
    added = []
    with patch("custom_components.fluvalble.switch.require_entry_runtime_data", return_value=runtime):
        setup_switch_entities(None, entry, d, added.extend)
        assert not added
        d.client = SimpleNamespace(
            command_write_uuid="facebd01-7261-6262-6974-696f74626c65", wifi_facebd=True, spp_transport=False
        )
        for _ in range(2):
            d._decode_wifi_update({99: True, 103: 0, 104: True, 110: 0, 111: 0, 112: 0, 113: 0})
        assert len(added) == 1
        assert added[0]._attr_is_on is True
        assert added[0]._attr_available
        runtime.unload_callbacks[0]()
        assert not d.updates_component


_UNIDENTIFIED = {"service_uuids": ["0000fff0-0000-1000-8000-00805f9b34fb"], "service_data": {}, "rssi": -60}
_PRODUCT_545 = {65535: bytes(8) + bytes.fromhex("0221")}


@pytest.mark.asyncio
async def test_preset_scenes_appear_once_after_late_identification_and_unsubscribe():
    from custom_components.fluvalble import scene
    from custom_components.fluvalble.core.device import Device

    ble = SimpleNamespace(name="Fluval Mesh_ABCD", address="AA:BB:CC:DD:EE:FF", details={})
    advert = SimpleNamespace(**_UNIDENTIFIED, manufacturer_data={})
    d = Device("Offline test", config_data={"mac": ble.address})
    d.client = SimpleNamespace(command_write_uuid=None, device=ble, spp_transport=False)
    d.update_ble(ble, advert)
    runtime = FluvalRuntimeData(device=d)
    entry = SimpleNamespace(async_on_unload=MagicMock())
    added = []
    with patch("custom_components.fluvalble.scene.require_entry_runtime_data", return_value=runtime):
        await scene.async_setup_entry(None, entry, added.extend)
        assert not added
        advert.manufacturer_data = _PRODUCT_545
        for _ in range(2):
            d.update_ble(ble, advert)
        assert [entity.attr for entity in added] == [f"manual_preset_{slot}" for slot in range(1, 5)]
        runtime.unload_callbacks[0]()
        assert not d.updates_component


@pytest.mark.asyncio
async def test_preset_scenes_appear_for_a_light_first_heard_and_identified_after_setup(monkeypatch):
    import custom_components.fluvalble as integration
    from custom_components.fluvalble import manual_settings, scene

    address = "AA:BB:CC:DD:EE:FF"
    entry = SimpleNamespace(
        entry_id="late",
        title="Tank",
        unique_id=address,
        data={"mac": address},
        options={},
        runtime_data=None,
        async_on_unload=MagicMock(),
    )
    added = []

    async def forward(entry, _platforms):
        await scene.async_setup_entry(hass, entry, added.extend)

    hass = SimpleNamespace(
        data={},
        config_entries=SimpleNamespace(async_forward_entry_setups=forward),
        async_create_background_task=lambda coroutine, name: asyncio.create_task(coroutine),
    )
    for helper in (
        "_migrate_legacy_registry_entries",
        "_sync_connection_diagnostic_registry_entries",
        "_cleanup_duplicate_devices",
        "_stop_preview_with_home_assistant",
        "_sync_product_identity",
        "_sync_firmware_version_to_device_registry",
        "_register_legacy_options_reload",
    ):
        monkeypatch.setattr(integration, helper, MagicMock())
    monkeypatch.setattr(manual_settings, "async_manual_settings_storage", AsyncMock(return_value=MagicMock()))
    listen = MagicMock(return_value=lambda: None)
    monkeypatch.setattr(integration.bluetooth, "async_register_callback", listen)

    assert await integration.async_setup_entry(hass, entry)
    integration._stop_preview_with_home_assistant.assert_called_once()
    heard = listen.call_args.args[1]
    ble = SimpleNamespace(name="Fluval Mesh_ABCD", address=address, details={})
    info = SimpleNamespace(
        device=ble, advertisement=SimpleNamespace(**_UNIDENTIFIED, manufacturer_data={}), source=None
    )
    heard(info, None)
    assert entry.runtime_data.device is not None and not added
    info.advertisement.manufacturer_data = _PRODUCT_545
    heard(info, None)
    assert [entity.attr for entity in added] == [f"manual_preset_{slot}" for slot in range(1, 5)]
    # Discovery must not register another poller when product identity arrives.
    runtime = entry.runtime_data
    assert len(runtime.background_tasks) == 1
    runtime.unloading = True
    pending = [*runtime.background_tasks, runtime.device.client.connect_task]
    for task in pending:
        if task is not None:
            task.cancel()
    await asyncio.gather(*(task for task in pending if task is not None), return_exceptions=True)
    await runtime.device.client.stop()
    assert not runtime.background_tasks


def test_product_281_uses_active_apk_reef_labels_and_spectrum():
    d = make_device(281, "classic")
    assert [d.entity_name(c) for c in d.numbers()] == ["Pink", "Cyan", "Blue", "Purple", "Cold White"]
    assert d.spectrum_profile() == "reef_current"


@pytest.mark.asyncio
async def test_classic_mode_retry_failure_is_reported():
    d = make_device(307, "classic")
    d.values["mode"] = "manual"

    async def read(*args, **kwargs):
        report(d, "classic", [20] * 5, mode=0)
        return True

    d._async_read_schedule_projection = read
    d._async_send_packet = AsyncMock(side_effect=[True, False])
    assert not await d.async_select_option("mode", "automatic")


@pytest.mark.asyncio
@pytest.mark.parametrize("reported_modes,expected,sends", [([0, 1], True, 2), ([0, 0], False, 2), ([2], False, 1)])
async def test_classic_mode_retry_is_bounded_and_does_not_replace_a_new_mode(reported_modes, expected, sends):
    d = make_device(307, "classic")
    d.values["mode"] = "manual"
    modes = iter(reported_modes)

    async def read(*args, **kwargs):
        # The transport decoder's mode callback; schedule shapes are covered
        # independently by the protocol tests.
        d.values["mode"] = ("manual", "automatic", "professional")[next(modes)]
        d._control_readback_revision["mode"] += 1

    d._async_read_schedule_projection = read
    d._async_send_packet = AsyncMock(return_value=True)
    assert await d.async_select_option("mode", "automatic") is expected
    assert d._async_send_packet.await_count == sends


@pytest.mark.asyncio
async def test_state_refresh_does_not_supersede_a_transition():
    d = make_device(328, "classic")
    # Exercise the real public wrapper, without connecting to hardware.
    d.async_refresh_state = type(d).async_refresh_state.__get__(d)
    d._async_refresh_state = AsyncMock(return_value=True)
    generation = d._command_generation
    assert await d.async_refresh_state()
    assert d._command_generation == generation


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "transport,product",
    [("classic" if p.manual_preset_count else "facebd" if pid == 532 else "spp", pid) for pid, p in PRODUCTS.items()],
)
async def test_unanswered_level_confirmation_reads_at_most_once(transport, product):
    d = make_device(product, transport)
    report(d, transport, [20] * len(d.numbers()))
    d.configure_manual_settings(None, AsyncMock())

    async def send(packet):
        report(d, transport, [20] * len(d.numbers()))
        return True

    d._async_send_packet = AsyncMock(side_effect=send)
    d.async_refresh_state = AsyncMock(return_value=False)
    await d.async_set_channels(dict.fromkeys(d.numbers(), 60), force=True)
    assert d.async_refresh_state.await_count <= 1
