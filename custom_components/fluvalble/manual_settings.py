"""Persist the confirmed HA Manual bank and current-light P1-P4 banks per config entry."""

import logging

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

_LOGGER = logging.getLogger(__name__)

SAVE_DELAY = 5

# One Store per entry, so removal cancels any pending delayed save on the same
# instance instead of letting it recreate the file afterwards.
_STORES: dict[str, Store] = {}


def _store(hass, entry) -> Store:
    store = _STORES.get(entry.entry_id)
    if store is None:
        store = _STORES[entry.entry_id] = Store(hass, 1, f"fluvalble.{entry.entry_id}.manual_settings")
    return store


async def async_manual_settings_storage(hass, entry):
    """Load storage once and return an attach callback for immediate/deferred discovery."""
    store = _store(hass, entry)
    try:
        saved = await store.async_load()
    except (OSError, HomeAssistantError):
        _LOGGER.warning("Unable to load Fluval Manual settings; nothing is saved until the next start", exc_info=True)
        # Saving now would replace the banks that could not be read.
        return lambda device: device.configure_manual_settings(None, None)

    def attach(device):
        # One document for both kinds of bank, so neither save drops the other.
        data = dict(saved) if isinstance(saved, dict) else {}

        async def persist(levels):
            data.update(
                mac=device.mac,
                product_id=device.product_id,
                spectrum_profile=device.spectrum_profile(),
                levels=[levels[channel] for channel in device.numbers()],
            )
            # Debounced: rapid confirmed changes produce one disk write.
            store.async_delay_save(lambda: data, SAVE_DELAY)

        async def persist_presets(presets):
            data["presets"] = presets
            store.async_delay_save(lambda: data, SAVE_DELAY)

        device.configure_manual_settings(saved, persist, persist_presets)

    return attach


async def async_remove_manual_settings(hass, entry):
    """Remove only this entry's saved bank when the integration entry is deleted."""
    store = _STORES.pop(entry.entry_id, None) or Store(hass, 1, f"fluvalble.{entry.entry_id}.manual_settings")
    await store.async_remove()
