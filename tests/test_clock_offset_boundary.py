"""Clock completion must not hide a daylight-saving change during the send."""

from datetime import datetime, timedelta, timezone

import pytest

from custom_components.fluvalble.core import protocol
from tests.test_last_manual_settings import make_device


@pytest.mark.asyncio
@pytest.mark.parametrize("transport,product", [("classic", 328), ("facebd", 532), ("spp", 545)])
@pytest.mark.parametrize("old_offset,new_offset", [(-5, -4), (-4, -5)])
async def test_clock_records_sent_offset_when_dst_changes_during_send(transport, product, old_offset, new_offset):
    device = make_device(product, transport)
    device.connected = True
    before = datetime(2026, 3, 8, 1, 59, 59, tzinfo=timezone(timedelta(hours=old_offset)))
    after = datetime(2026, 3, 8, 3, 0, 1, tzinfo=timezone(timedelta(hours=new_offset)))
    moment = before
    device._local_now = lambda: moment
    packets = []

    async def send(packet, **kwargs):
        nonlocal moment
        packets.append(packet)
        moment = after
        return True

    device._async_send_packet = send
    assert await device._async_send_clock_command()
    assert await device._async_finish_clock_sync({})
    builder = {
        "classic": protocol.old_clock_packet,
        "facebd": protocol.wifi_clock_packet,
        "spp": protocol.mesh_clock_packet,
    }[transport]
    assert packets[0] == builder(before)
    assert device._clock_sync_offset == before.utcoffset()
    assert device._clock_resync_due()
    # A subsequent sync uses the new local offset and resolves the mismatch.
    assert await device._async_send_clock_command()
    assert await device._async_finish_clock_sync({})
    assert device._clock_sync_offset == after.utcoffset()
    assert not device._clock_resync_due()
