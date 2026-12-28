"""Low-priority polling must not become another foreground latency source."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol

from custom_components.fluvalble.config_flow import validate_state_refresh_interval
from custom_components.fluvalble.core.device import Device
from custom_components.fluvalble.core.products import PRODUCTS
from custom_components.fluvalble.core.client import Client
from custom_components.fluvalble import DOMAIN, FluvalRuntimeData, async_unload_entry, _start_background_refresh


def fixture(*, connected=False, product=532):
    device = Device("Offline test", config_data={"mac": "AA:BB:CC:DD:EE:FF", "product_id": product})
    device.connected = connected
    device._bluetooth_presence = lambda: True

    async def report(**kwargs):
        device._decode_wifi_update({103: 2})
        return True

    device.client = SimpleNamespace(
        ensure_connected=AsyncMock(return_value=True),
        request_state=AsyncMock(side_effect=report),
        disconnect=AsyncMock(),
    )
    return device


@pytest.mark.asyncio
async def test_disconnected_poll_reads_mode_then_releases_session():
    device = fixture()
    generation = device._command_generation
    assert await device.async_background_refresh(max_age=0)
    assert device.values["mode"] == "professional"
    assert device.diagnostics["mode_reported_at"]
    assert device.diagnostics["mode_refresh_status"] == "updated"
    assert device._command_generation == generation
    device.client.request_state.assert_awaited_once()
    device.client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_reconnection_readback_is_not_read_twice():
    device = fixture()

    async def connect():
        device._decode_wifi_update({103: 2})
        return True

    device.client.ensure_connected.side_effect = connect
    assert await device.async_background_refresh()
    device.client.request_state.assert_not_awaited()


@pytest.mark.asyncio
async def test_success_preserves_existing_warm_connection():
    device = fixture(connected=True)
    assert await device.async_background_refresh()
    device.client.disconnect.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason", ["busy", "queued", "transition", "absent", "fresh", "mqtt", "startup", "client_lock"]
)
async def test_poll_skips_without_queueing_or_radio_work(reason):
    device = fixture()
    if reason == "busy":
        await device._command_transaction_lock.acquire()
    elif reason == "queued":
        device._queued_transactions = 1
    elif reason == "transition":
        device._transition_tasks.add(asyncio.current_task())
    elif reason == "absent":
        device._bluetooth_presence = lambda: False
    elif reason == "fresh":
        device._decode_wifi_update({103: 0})
    elif reason == "mqtt":
        device.conn_info["transport"] = "local_mqtt"
    elif reason == "startup":
        device.client.connect_task = asyncio.get_running_loop().create_future()
    elif reason == "client_lock":
        device.client._command_lock = asyncio.Lock()
        await device.client._command_lock.acquire()
    assert await device.async_background_refresh() is None
    device.client.ensure_connected.assert_not_awaited()
    assert device._background_refresh_task is None


@pytest.mark.asyncio
async def test_foreground_waits_only_short_warm_handoff_before_cancellation_cleanup():
    device = fixture(connected=True)
    reading = asyncio.Event()
    retired = asyncio.Event()

    async def read(**kwargs):
        reading.set()
        await asyncio.Event().wait()

    async def disconnect():
        retired.set()

    device.client.request_state.side_effect = read
    device.client.disconnect.side_effect = disconnect
    with patch("custom_components.fluvalble.core.device.BACKGROUND_REFRESH_HANDOFF_TIMEOUT", 0.01):
        poll = asyncio.create_task(device.async_background_refresh())
        await reading.wait()
        async with asyncio.timeout(1):
            async with device.command_transaction():
                assert retired.is_set()
        assert await poll is None
    device.client.disconnect.assert_awaited_once()
    assert device._command_generation == 1


@pytest.mark.asyncio
async def test_cancel_during_cleanup_finishes_disconnect_before_releasing_lock():
    device = fixture()
    cleaning = asyncio.Event()
    release = asyncio.Event()

    async def disconnect():
        cleaning.set()
        await release.wait()

    device.client.disconnect.side_effect = disconnect
    poll = asyncio.create_task(device.async_background_refresh())
    await cleaning.wait()
    poll.cancel()
    await asyncio.sleep(0)
    assert device._command_transaction_lock.locked()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await poll
    assert not device._command_transaction_lock.locked()
    assert device._background_refresh_task is None
    device.client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["connect", "read", "exception", "cleanup"])
async def test_failure_does_not_substitute_manual_or_clear_command_error(failure):
    device = fixture(connected=True)
    device.values["mode"] = "professional"
    device.diagnostics["last_error"] = "Previous foreground error"
    device.client.request_state.side_effect = None
    device.client.request_state.return_value = False
    if failure == "connect":
        device.client.ensure_connected.return_value = False
    elif failure == "exception":
        device.client.request_state.side_effect = RuntimeError("offline test")
    elif failure == "cleanup":
        device.client.disconnect.side_effect = RuntimeError("offline test")
    assert await device.async_background_refresh() is False
    assert device.values["mode"] == "professional"
    assert device.diagnostics["last_error"] == "Previous foreground error"
    assert "mode_reported_at" not in device.diagnostics
    assert device._background_refresh_task is None
    device.client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_background_loop_backs_off_recovers_and_cancels():
    device = fixture()
    device.async_background_refresh = AsyncMock(side_effect=[False, False, True])
    delays = []

    async def sleep(delay):
        delays.append(delay)
        if len(delays) == 4:
            raise asyncio.CancelledError

    with patch("custom_components.fluvalble.core.device.asyncio.sleep", sleep):
        with pytest.raises(asyncio.CancelledError):
            await device.async_background_refresh_loop(60)
    assert 60 <= delays[0] < 70
    assert delays[1] == delays[0] * 2
    assert delays[2] == delays[1] * 2
    assert delays[3] == 60


@pytest.mark.asyncio
async def test_explicit_refresh_preserves_transition_generation():
    device = fixture()
    device._async_refresh_state = AsyncMock(return_value=True)
    before = device._command_generation
    assert await device.async_refresh_state()
    assert device._command_generation == before


@pytest.mark.asyncio
async def test_transition_tracking_covers_sleeps_and_clears_on_cancel():
    device = fixture()
    started = asyncio.Event()

    async def ramp(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    device._async_set_channels = ramp
    transition = asyncio.create_task(device.async_set_channels({"channel_1": 20}, transition=30))
    await started.wait()
    assert await device.async_background_refresh() is None
    transition.cancel()
    with pytest.raises(asyncio.CancelledError):
        await transition
    assert not device._transition_tasks


@pytest.mark.asyncio
async def test_unload_cancels_poll_and_awaits_cleanup():
    device = fixture()
    reading = asyncio.Event()

    async def read(**kwargs):
        reading.set()
        await asyncio.Event().wait()

    device.client.request_state.side_effect = read
    device.client.stop = AsyncMock()
    task = asyncio.create_task(device.async_background_refresh())
    await reading.wait()
    runtime = FluvalRuntimeData(device=device, background_tasks={task})
    entry = SimpleNamespace(entry_id="offline", runtime_data=runtime)
    hass = SimpleNamespace(
        data={DOMAIN: {entry.entry_id: runtime}},
        config_entries=SimpleNamespace(async_unload_platforms=AsyncMock(return_value=True)),
    )
    assert await async_unload_entry(hass, entry)
    assert task.cancelled()
    assert not runtime.background_tasks
    assert device._background_refresh_task is None
    device.client.disconnect.assert_awaited_once()
    device.client.stop.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("product", sorted(PRODUCTS))
async def test_poll_is_independent_of_product_channel_width(product):
    device = fixture(product=product)
    assert await device.async_background_refresh()
    assert device.values["mode"] == "professional"


@pytest.mark.parametrize("value", [0, 30, 60, 3600])
def test_valid_refresh_interval(value):
    assert validate_state_refresh_interval(value) == value


@pytest.mark.parametrize("value", [True, -1, 1, 29, 3601, "60", None])
def test_invalid_refresh_interval(value):
    with pytest.raises(vol.Invalid):
        validate_state_refresh_interval(value)


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_count", [2, 3, 5])
async def test_repeated_cancellation_keeps_cleanup_owned_until_disconnect_finishes(cancel_count):
    device = fixture()
    cleaning = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()

    async def disconnect():
        cleaning.set()
        await release.wait()
        finished.set()

    device.client.disconnect.side_effect = disconnect
    poll = asyncio.create_task(device.async_background_refresh())
    await cleaning.wait()
    for _ in range(cancel_count):
        poll.cancel()
        await asyncio.sleep(0)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    protected = device._command_transaction_lock.locked() and device._background_refresh_task is not None
    release.set()
    await asyncio.gather(poll, return_exceptions=True)
    await asyncio.sleep(0)
    assert protected, "Repeated cancellation must not release the transaction before disconnect finishes"
    assert finished.is_set()
    assert device._background_refresh_task is None
    assert not device._command_transaction_lock.locked()
    device.client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("active_time", [-1, 120, 0])
async def test_foreground_reuses_successfully_drained_warm_poll(active_time):
    device = fixture(connected=True)
    device._active_time = active_time
    reading = asyncio.Event()
    release = asyncio.Event()
    entered = asyncio.Event()

    async def read(**kwargs):
        reading.set()
        await release.wait()
        device._decode_wifi_update({103: 2})
        return True

    device.client.request_state.side_effect = read
    poll = asyncio.create_task(device.async_background_refresh())
    await reading.wait()

    async def foreground():
        async with device.command_transaction():
            device.client.disconnect.assert_not_awaited()
            assert device.connected
            entered.set()

    command = asyncio.create_task(foreground())
    await asyncio.sleep(0)
    # Release the native read normally; cancelling it would force reconnect.
    release.set()
    await asyncio.gather(poll, command)
    assert entered.is_set()
    assert not poll.cancelled()
    device.client.ensure_connected.assert_awaited_once()
    device.client.request_state.assert_awaited_once()


@pytest.mark.asyncio
async def test_successful_cold_poll_keeps_persistent_connection():
    device = fixture()
    device._active_time = 0

    async def connect():
        device.connected = True
        device._decode_wifi_update({103: 2})
        return True

    device.client.ensure_connected.side_effect = connect
    assert await device.async_background_refresh()
    assert device.connected
    device.client.disconnect.assert_not_awaited()
    device.client.request_state.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("active_time", [-1, 120, 0])
async def test_warm_handoff_keeps_actual_client_until_foreground_completes(active_time):
    device = fixture(connected=True)
    device._active_time = active_time
    ble_device = SimpleNamespace(address=device.address, name="Offline", details={})
    client = Client(ble_device, status_callback=device.set_connected, active_time=-1)
    client._active_time = active_time
    underlying = SimpleNamespace(is_connected=True, disconnect=AsyncMock())
    client.client = underlying
    client.ensure_connected = AsyncMock(return_value=True)
    reading = asyncio.Event()
    release = asyncio.Event()

    async def read(**kwargs):
        reading.set()
        await release.wait()
        device._decode_wifi_update({103: 2})
        return True

    client.request_state = AsyncMock(side_effect=read)
    device.client = client
    poll = asyncio.create_task(device.async_background_refresh())
    await reading.wait()

    async def foreground():
        async with device.command_transaction():
            assert client.client is underlying
            underlying.disconnect.assert_not_awaited()

    command = asyncio.create_task(foreground())
    await asyncio.sleep(0)
    release.set()
    assert await poll
    await command
    client.ensure_connected.assert_awaited_once()
    client.request_state.assert_awaited_once()
    assert underlying.disconnect.await_count == (1 if active_time < 0 else 0)


@pytest.mark.asyncio
async def test_warm_poll_yields_to_command_queued_before_it_starts():
    device = fixture(connected=True)
    poll = asyncio.create_task(device.async_background_refresh())
    # Let the wrapper queue its worker, but run the control before that worker.
    await asyncio.sleep(0)
    async with device.command_transaction():
        device.client.ensure_connected.assert_not_awaited()
    assert await poll is None


@pytest.mark.asyncio
async def test_standalone_after_use_poll_releases_a_previously_warm_link():
    device = fixture(connected=True)
    device._active_time = -1
    assert await device.async_background_refresh()
    device.client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_handoff_grace_does_not_shorten_uncontended_warm_proxy_read():
    device = fixture(connected=True)
    reading = asyncio.Event()
    release = asyncio.Event()

    async def read(**kwargs):
        reading.set()
        await release.wait()
        device._decode_wifi_update({103: 2})
        return True

    device.client.request_state.side_effect = read
    with patch("custom_components.fluvalble.core.device.BACKGROUND_REFRESH_HANDOFF_TIMEOUT", 0.001):
        poll = asyncio.create_task(device.async_background_refresh())
        await reading.wait()
        await asyncio.sleep(0.01)
        assert not poll.done()
        release.set()
        assert await poll
    device.client.disconnect.assert_not_awaited()


@pytest.mark.asyncio
async def test_poll_timeout_is_bounded_and_retires_the_read():
    device = fixture()

    async def no_reply(**kwargs):
        await asyncio.Event().wait()

    device.client.request_state.side_effect = no_reply
    with patch("custom_components.fluvalble.core.device.BACKGROUND_REFRESH_TIMEOUT", 0.01):
        assert await device.async_background_refresh() is False
    device.client.disconnect.assert_awaited_once()
    assert not device._command_transaction_lock.locked()


@pytest.mark.asyncio
async def test_connected_fixture_can_refresh_without_advertising():
    device = fixture(connected=True)
    device._bluetooth_presence = lambda: False
    assert await device.async_background_refresh()
    device.client.disconnect.assert_not_awaited()


@pytest.mark.asyncio
async def test_foreground_preempts_connection_attempt():
    device = fixture()
    connecting = asyncio.Event()

    async def connect():
        connecting.set()
        await asyncio.Event().wait()

    device.client.ensure_connected.side_effect = connect
    poll = asyncio.create_task(device.async_background_refresh())
    await connecting.wait()
    async with asyncio.timeout(1):
        async with device.command_transaction():
            device.client.disconnect.assert_awaited_once()
    assert await poll is None
    device.client.request_state.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("modern", [True, False])
async def test_poller_lifecycle_registration_and_duplicate_guard(modern):
    device = fixture()
    calls = []

    def background(coroutine, name):
        calls.append(name)
        return asyncio.create_task(coroutine)

    hass = SimpleNamespace(async_create_task=asyncio.create_task)
    if modern:
        hass.async_create_background_task = background
    entry = SimpleNamespace(entry_id="offline", options={})
    runtime = FluvalRuntimeData(device=device)
    _start_background_refresh(hass, entry, runtime)
    first = runtime.state_refresh_task
    assert first in runtime.background_tasks
    _start_background_refresh(hass, entry, runtime)
    assert runtime.state_refresh_task is first
    assert len(runtime.background_tasks) == 1
    assert bool(calls) is modern
    first.cancel()
    await asyncio.gather(first, return_exceptions=True)
    await asyncio.sleep(0)
    assert not runtime.background_tasks


@pytest.mark.asyncio
@pytest.mark.parametrize("interval", [0, 1, -1, 3601, "60", True])
async def test_disabled_or_invalid_polling_starts_no_background_task(interval):
    device = fixture()
    hass = SimpleNamespace(async_create_task=AsyncMock())
    runtime = FluvalRuntimeData(device=device)
    _start_background_refresh(hass, SimpleNamespace(options={"state_refresh_interval": interval}), runtime)
    assert not runtime.background_tasks
    hass.async_create_task.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("active_time", [-1, 120, 0])
async def test_preemption_uses_real_client_disconnect_for_each_connection_policy(active_time):
    device = fixture()
    device._active_time = active_time
    ble_device = SimpleNamespace(address=device.address, name="Offline", details={})
    client = Client(ble_device, status_callback=device.set_connected, active_time=-1)
    client._active_time = active_time
    underlying = SimpleNamespace(is_connected=True, disconnect=AsyncMock())
    client.client = underlying
    client.ensure_connected = AsyncMock(return_value=True)
    entered = asyncio.Event()

    async def read(**kwargs):
        entered.set()
        await asyncio.Event().wait()

    client.request_state = AsyncMock(side_effect=read)
    device.client = client
    poll = asyncio.create_task(device.async_background_refresh())
    await entered.wait()
    async with asyncio.timeout(1):
        async with device.command_transaction():
            assert client.client is None
            assert not client._stopping
            underlying.disconnect.assert_awaited_once()
    assert await poll is None
    assert not device._command_transaction_lock.locked()
