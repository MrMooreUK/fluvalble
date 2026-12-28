"""Preview and read-generation safety when feature and refresh branches meet."""

import asyncio

import pytest

from tests.test_background_refresh import fixture


@pytest.mark.asyncio
@pytest.mark.parametrize("pending_stop", [False, True])
async def test_refresh_leaves_preview_and_pending_stop_alone(pending_stop):
    device = fixture(connected=True)
    task = asyncio.create_task(asyncio.Event().wait())
    if pending_stop:
        device._preview_stop_owed = True
    else:
        device._preview_task = task
    try:
        assert await device.async_background_refresh() is None
        device.client.ensure_connected.assert_not_awaited()
        device.client.request_state.assert_not_awaited()
        assert not task.cancelled()
        assert device._preview_stop_owed is pending_stop
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_preview_started_before_poll_worker_runs_prevents_the_read():
    device = fixture(connected=True)
    poll = asyncio.create_task(device.async_background_refresh())
    await asyncio.sleep(0)
    preview = asyncio.create_task(asyncio.Event().wait())
    device._preview_task = preview
    try:
        assert await poll is None
        device.client.ensure_connected.assert_not_awaited()
    finally:
        preview.cancel()
        await asyncio.gather(preview, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("fresh_mode", [False, True])
async def test_poll_requires_mode_after_the_actual_query_and_any_read_restart(fresh_mode):
    device = fixture(connected=True)

    async def read(*, state_validator, before_read):
        before_read()
        # An old split frame completes and is applied before the transport
        # restarts the read's boundary. It must not satisfy the new query.
        device._decode_wifi_update({103: 0})
        before_read()
        device._decode_wifi_update({110: 50})
        assert not state_validator({110: 50})
        if fresh_mode:
            device._decode_wifi_update({103: 2})
        return state_validator({103: 2} if fresh_mode else {110: 50})

    device.client.request_state.side_effect = read
    assert await device.async_background_refresh() is fresh_mode
    assert device.values["mode"] == ("professional" if fresh_mode else "manual")
    assert device.client.disconnect.await_count == (0 if fresh_mode else 1)
