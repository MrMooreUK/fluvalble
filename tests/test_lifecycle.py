"""Tests for config-entry lifecycle cleanup."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homeassistant import config_entries

from custom_components.fluvalble import (
    DOMAIN,
    FluvalRuntimeData,
    _store_entry_runtime_data,
    _async_update_listener,
    _register_legacy_options_reload,
    entry_runtime_data,
)
from custom_components.fluvalble import binary_sensor, button, light, number, select, sensor, switch


def test_home_assistant_closing_stops_the_preview():
    async def run():
        from custom_components.fluvalble import _stop_preview_with_home_assistant

        device = SimpleNamespace(async_stop_preview=AsyncMock())
        runtime = FluvalRuntimeData(device=device)
        bus = SimpleNamespace(async_listen_once=MagicMock())
        _stop_preview_with_home_assistant(SimpleNamespace(bus=bus), runtime)
        event, stop = bus.async_listen_once.call_args.args
        assert event == "homeassistant_stop"
        await stop(None)
        device.async_stop_preview.assert_awaited_once()

    asyncio.run(run())


def test_unload_stops_the_preview_and_cleans_runtime():
    async def run():
        from custom_components.fluvalble import async_unload_entry

        device = SimpleNamespace(
            cancel_reachability_refresh=MagicMock(),
            async_stop_preview=AsyncMock(),
            async_cancel_channel_mode_restore=AsyncMock(),
            client=SimpleNamespace(stop=AsyncMock()),
        )
        runtime = FluvalRuntimeData(device=device)
        entry = SimpleNamespace(entry_id="test_entry", runtime_data=runtime)
        hass = SimpleNamespace(
            data={DOMAIN: {"test_entry": runtime}},
            config_entries=SimpleNamespace(async_unload_platforms=AsyncMock(return_value=True)),
        )
        assert await async_unload_entry(hass, entry)
        device.cancel_reachability_refresh.assert_called_once()
        device.async_stop_preview.assert_awaited_once()
        device.async_cancel_channel_mode_restore.assert_awaited_once()
        device.client.stop.assert_awaited_once()
        assert "test_entry" not in hass.data[DOMAIN]

    asyncio.run(run())


def test_global_setup_registers_integration_actions_and_api_once():
    """Home Assistant requires integration-wide actions in async_setup."""
    from custom_components.fluvalble import async_setup

    hass = SimpleNamespace(data={})
    with (
        patch("custom_components.fluvalble._register_services") as register_services,
        patch("custom_components.fluvalble._register_websocket") as register_websocket,
        patch("custom_components.fluvalble.schedule_editor.async_setup_editor", new=AsyncMock()),
    ):
        assert asyncio.run(async_setup(hass, {}))

    assert DOMAIN in hass.data
    register_services.assert_called_once_with(hass)
    register_websocket.assert_called_once_with(hass)


def test_current_options_flow_does_not_register_second_reload_listener():
    """Current HA owns the reload, so setup must not add another path."""
    entry = SimpleNamespace(
        add_update_listener=MagicMock(),
        async_on_unload=MagicMock(),
    )

    _register_legacy_options_reload(entry)

    assert hasattr(config_entries, "OptionsFlowWithReload")
    entry.add_update_listener.assert_not_called()
    entry.async_on_unload.assert_not_called()


def test_runtime_data_falls_back_to_hass_data_on_home_assistant_2024_1():
    """Legacy ConfigEntry objects have no runtime_data slot."""

    class LegacyConfigEntry:
        __slots__ = ("entry_id",)

        def __init__(self):
            self.entry_id = "entry_1"

    entry = LegacyConfigEntry()
    hass = SimpleNamespace(data={DOMAIN: {}})
    runtime = FluvalRuntimeData()

    _store_entry_runtime_data(hass, entry, runtime)

    assert not hasattr(entry, "runtime_data")
    assert entry_runtime_data(hass, entry) is runtime


def test_runtime_data_uses_config_entry_slot_when_available():
    entry = SimpleNamespace(entry_id="entry_1", runtime_data=None)
    hass = SimpleNamespace(data={DOMAIN: {}})
    runtime = FluvalRuntimeData()

    _store_entry_runtime_data(hass, entry, runtime)

    assert entry.runtime_data is runtime
    assert entry_runtime_data(hass, entry) is runtime


def test_all_entity_platforms_support_legacy_runtime_storage():
    asyncio.run(_async_test_all_entity_platforms_support_legacy_runtime_storage())


async def _async_test_all_entity_platforms_support_legacy_runtime_storage():
    entry = SimpleNamespace(entry_id="entry_1")
    runtime = FluvalRuntimeData()
    hass = SimpleNamespace(data={DOMAIN: {entry.entry_id: runtime}})

    for platform_module, platform in (
        (binary_sensor, "binary_sensor"),
        (button, "button"),
        (light, "light"),
        (number, "number"),
        (select, "select"),
        (sensor, "sensor"),
        (switch, "switch"),
    ):
        add_entities = MagicMock()
        await platform_module.async_setup_entry(hass, entry, add_entities)
        add_entities.assert_not_called()
        assert runtime.pending_add_entities[platform] is add_entities


def test_legacy_options_flow_registers_one_reload_listener(monkeypatch):
    """Supported older HA versions retain one listener-based reload path."""
    remove_listener = MagicMock()
    entry = SimpleNamespace(
        options={"active_time": 30},
        add_update_listener=MagicMock(return_value=remove_listener),
        async_on_unload=MagicMock(),
    )
    monkeypatch.delattr(config_entries, "OptionsFlowWithReload")

    _register_legacy_options_reload(entry)

    entry.add_update_listener.assert_called_once()
    entry.async_on_unload.assert_called_once_with(remove_listener)

    listener = entry.add_update_listener.call_args.args[0]
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_reload=AsyncMock()))
    entry.entry_id = "entry_1"
    entry.data = {"model": "Plant 3.0"}
    asyncio.run(listener(hass, entry))
    hass.config_entries.async_reload.assert_not_awaited()
    entry.options = {"active_time": 0}
    asyncio.run(listener(hass, entry))
    asyncio.run(listener(hass, entry))
    hass.config_entries.async_reload.assert_awaited_once_with("entry_1")


def test_legacy_options_listener_reloads_once():
    """The compatibility listener delegates one reload to Home Assistant."""
    asyncio.run(_async_test_legacy_options_listener_reloads_once())


async def _async_test_legacy_options_listener_reloads_once():
    reload_entry = AsyncMock()
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_reload=reload_entry))
    entry = SimpleNamespace(entry_id="entry_1")

    await _async_update_listener(hass, entry)

    reload_entry.assert_awaited_once_with("entry_1")


@pytest.mark.parametrize(
    "options, expected",
    [
        ({}, 120),
        ({"active_time": 0}, 120),
        ({"active_time": 30}, 30),
        ({"connection_mode": "idle", "active_time": 600}, 600),
        ({"connection_mode": "after_use", "active_time": 120}, -1),
        ({"connection_mode": "persistent", "active_time": 120}, 0),
    ],
)
def test_connection_window_requires_explicit_mode_for_new_policies(options, expected):
    from custom_components.fluvalble import _connection_window

    assert _connection_window(SimpleNamespace(options=options)) == expected


def test_setup_does_not_load_retired_cards():
    import inspect
    from custom_components.fluvalble import async_setup_entry

    assert "_register_static_paths" not in inspect.getsource(async_setup_entry)
    assert "_register_services" not in inspect.getsource(async_setup_entry)
    assert "_register_websocket" not in inspect.getsource(async_setup_entry)


def test_integration_declares_config_entry_only_schema():
    """Hassfest requires a CONFIG_SCHEMA when async_setup is implemented."""
    import custom_components.fluvalble as integration

    assert integration.CONFIG_SCHEMA.schema == {integration.DOMAIN: object}
