"""FluvalConnect's ready-made schedules and the ones a user saved by name."""

import asyncio
from copy import deepcopy
import logging

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

_LOGGER = logging.getLogger(__name__)

_LIBRARY = "schedule_library"

# Per fixture family: the day colours by name, and the night colour they share.
_FACTORY = {
    "reef": (
        {
            "Sunny Reef": (100, 100, 100, 100, 100),
            "Coral Boost": (100, 100, 100, 100, 6),
            "Deep Sea Glow": (0, 0, 100, 100, 0),
        },
        (0, 0, 5, 0, 0),
    ),
    "plant": (
        {
            "Intense Sun": (80, 0, 37, 100, 100),
            "Warm Glow": (100, 0, 0, 42, 100),
            "Cool Shade": (0, 100, 100, 63, 0),
        },
        (0, 5, 0, 0, 0),
    ),
    "aquasky": (
        {
            "Planted Tank": (100, 100, 71, 100),
            "Deep Lake": (0, 0, 100, 45),
            "Blackwater": (100, 0, 0, 5),
        },
        (0, 0, 5, 0),
    ),
}
# Professional timepoints: minute and percentage of the day colour, None for the night colour.
_FACTORY_POINTS = (
    (480, 0),
    (540, 80),
    (720, 80),
    (740, 50),
    (820, 50),
    (840, 100),
    (1020, 100),
    (1080, None),
    (1170, None),
    (1200, 0),
)


def factory_schedules(spectrum_profile):
    """Return the app's three schedules per kind for this fixture family."""
    days, night = _FACTORY.get((spectrum_profile or "").split("_")[0], ({}, ()))

    def point(minute, share, day):
        # The app rounds up.
        levels = night if share is None else [-(-level * share // 100) for level in day]
        return {"minute": minute, **{f"channel_{index}": level for index, level in enumerate(levels, 1)}}

    return {
        "auto": {
            name: {
                "sunrise": {"hour": 8, "minute": 0, "ramp": 60},
                "sunset": {"hour": 18, "minute": 0, "ramp": 60},
                "sleep": {"hour": 20, "minute": 0},
                "day_levels": list(day),
                "night_levels": list(night),
            }
            for name, day in days.items()
        },
        "professional": {
            name: [point(minute, share, day) for minute, share in _FACTORY_POINTS] for name, day in days.items()
        },
    }


async def async_load_library(hass, domain_data):
    store = Store(hass, 1, "fluvalble.schedules")
    try:
        domain_data[_LIBRARY] = store, asyncio.Lock(), await store.async_load() or {}
    except (OSError, HomeAssistantError):  # Store wraps a disk error in the second one
        # Without the file's content, saving would overwrite it: leave the library out.
        _LOGGER.warning("Unable to load saved Fluval schedules", exc_info=True)


def _product_key(device):
    """Lights of one product share schedules, as in the app."""
    return f"{device.product_id}-{len(device.numbers())}"


def schedule_library(domain_data, device):
    """Return the ready-made and saved schedules the card can load for this light."""
    *_, saved = domain_data.get(_LIBRARY, ({},))
    return {
        "factory": factory_schedules(device.spectrum_profile() if device else None),
        "saved": {"auto": {}, "professional": {}, **(saved.get(_product_key(device), {}) if device else {})},
    }


async def async_store_schedule(domain_data, device, kind, name, value):
    """Save a validated schedule by name, or delete it when value is None."""
    if _LIBRARY not in domain_data:
        raise ValueError("Saved schedules could not be loaded. Restart Home Assistant and try again")
    if not (name := name.strip()) or len(name) > 60:
        raise ValueError("Give the schedule a name of at most 60 characters")
    store, lock, _ = domain_data[_LIBRARY]
    async with lock:
        saved = deepcopy(domain_data[_LIBRARY][2])
        schedules = saved.setdefault(_product_key(device), {}).setdefault(kind, {})
        if value is None:
            schedules.pop(name, None)
        else:
            schedules[name] = value
        await store.async_save(saved)
        domain_data[_LIBRARY] = store, lock, saved  # a failed save leaves the library as it was
    return schedule_library(domain_data, device)
