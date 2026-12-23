"""Explicit, verified writing of the schedules a fixture stores."""

from pathlib import Path
import asyncio
import re
from collections import Counter
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.exceptions import HomeAssistantError

from .core.effects import EFFECT_NONE
from .core.schedule_colours import (
    colour_packet,
    replace_schedule_colours,
    editor_schedule,
    effect_schedule,
    professional_batch_packet,
    replace_professional_batch,
    whole_schedule,
)
from .core.products import product_from_id
from .schedule_library import async_load_library, async_store_schedule

# Per schedule: device value, modes it can be written in, and how to say so.
_SCHEDULES = {
    "auto": ("native_auto_schedule", ("automatic",), "Automatic"),
    "professional": ("native_pro_schedule", ("professional",), "Professional"),
    "effects": ("native_effect_schedule", ("automatic", "professional"), "Automatic or Professional"),
}
_ANY_BASELINE: Any = object()


def _fixture_labels(hass, entries):
    """Use HA device names and areas, never raw addresses as the primary label."""
    from homeassistant.helpers import device_registry as dr, area_registry as ar

    registry = dr.async_get(hass)
    areas = ar.async_get(hass)
    result = []
    for entry in entries:
        devices = dr.async_entries_for_config_entry(registry, entry.entry_id)
        device = devices[0] if devices else None
        product = product_from_id(entry.data.get("product_id"))
        candidates = [
            getattr(device, "name_by_user", None),
            entry.title,
            getattr(device, "name", None),
            getattr(device, "model", None),
            product.model if product else None,
        ]
        name = next(
            (
                name.strip()
                for name in candidates
                if isinstance(name, str)
                and name.strip()
                and not re.search(r"(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}|(?:BLE#0x)?[0-9a-f]{12}", name, re.I)
            ),
            "Fluval light",
        )
        area = areas.async_get_area(device.area_id) if device and device.area_id else None
        if area:
            name = f"{name} · {area.name}"
        result.append({"id": entry.entry_id, "name": name})
    totals = Counter(item["name"] for item in result)
    seen = Counter()
    for item in result:
        if totals[item["name"]] > 1:
            seen[item["name"]] += 1
            item["name"] = f"{item['name']} ({seen[item['name']]})"
    return result


async def _write_schedule_packet(device, packet, transport, still_valid=None):
    """Let classic firmware commit schedule memory before another command."""
    if not await device._async_send_packet(packet, still_valid=still_valid):
        return False
    if transport == "classic":
        # Community readback verification on CC2541 / FluvalSmart V2.9.
        # This delay is hardware evidence, not an APK clock-format change.
        await asyncio.sleep(1.5)
    return True


def _transport(device):
    return "facebd" if device._uses_wifi_protocol() else "spp" if device._uses_spp_protocol() else "classic"


async def _async_write_schedule(device, kind, build, *, baseline=_ANY_BASELINE, check=lambda: None):
    """Read, build, send and read back one schedule; return what the light confirmed.

    build(stored, transport, channel_count) returns the expected schedule and its packet, or raises
    ValueError before anything is sent. check raises when the light may no longer be used.
    """
    from . import _normalize_effect_schedule

    key, modes, mode_name = _SCHEDULES[kind]
    normalize = _normalize_effect_schedule if kind == "effects" else editor_schedule
    # A refused schedule leaves a running preview or transition alone.
    async with device.command_transaction(supersede_transition=False):
        check()
        if not await device.async_refresh_state(schedule=key, modes=modes):
            raise ValueError("Unable to read the fixture before saving")
        transport = _transport(device)
        losses = device.connection_losses

        def prepare():
            check()
            if device.connection_losses != losses:
                # What was read before says nothing about the light after the connection came back.
                raise ValueError("The connection to the light was lost. Try again")
            if device.values.get("mode") not in modes:
                raise ValueError(f"Select {mode_name} mode on the light first")
            stored = device.values.get(key)
            changed = baseline is not _ANY_BASELINE and normalize(stored) != baseline
            if stored is None and (kind == "effects" or not changed):
                # Reported since the read above; an action must not replace what cannot be read either.
                what = "timed effects" if kind == "effects" else "a schedule"
                raise ValueError(f"The light reported {what} that cannot be read. Reload before saving")
            if changed:
                raise ValueError("Schedule changed. Reload it before saving")
            return build(stored, transport, len(device.numbers()))

        expected, packet = prepare()
        if packet:
            if not await device.async_supersede():
                raise ValueError("The light did not stop its preview. Try again")
            # The light may have reported another mode or schedule meanwhile.
            expected, packet = prepare()
        refusal = None

        def still_valid():
            # The light may report another mode or schedule until the packet leaves.
            nonlocal refusal
            try:
                if prepare() == (expected, packet):
                    return True
                refusal = ValueError("Schedule changed. Reload it before saving")
            except (ValueError, HomeAssistantError) as err:
                refusal = err
            return False

        before = normalize(device.values.get(key))
        # A real first-generation light (307) took no notice of a packet when its pieces did not
        # reach it close together: about one Auto save in eight and four Professional saves in ten.
        # While the light still reports exactly what it stored before, the same packet is sent again.
        for _attempt in range(5):
            if packet and not await _write_schedule_packet(device, packet, transport, still_valid):
                raise refusal or ValueError(device.command_error_message())
            if packet and not await device.async_refresh_state(schedule=key):
                raise ValueError("Write sent, but readback failed. Reload to confirm the result")
            confirmed = normalize(device.values.get(key))
            if not packet or transport != "classic" or confirmed == expected or confirmed != before:
                break
        if confirmed != expected:
            raise ValueError("Fixture readback did not confirm the saved schedule. Reload before retrying")
        return confirmed


def _refuse_bad_input(device, kind, value, baseline):
    """Refuse what this product never stores before connecting, which already sets the light's clock."""
    product = product_from_id(device.product_id)
    if product is None:
        return
    first_generation = product.manual_preset_count > 0
    if kind == "effects":
        names = [name for name in device.effect_list() if name != EFFECT_NONE]
        # Only AquaSky 3.0 may store seven; its firmware decides (AutoFragment 377-389).
        limit = 7 if device.product_id == 532 else 1
        effect_schedule(value, [], transport="facebd", limit=limit, effects=dict.fromkeys(names, 0))
    else:
        whole_schedule(
            kind,
            value,
            baseline if isinstance(baseline, dict) else None,
            transport="classic" if first_generation and kind == "professional" else "facebd",
            channel_count=product.channel_count,
            edit=baseline is not None,
        )


async def async_save_schedule(device, kind, value, **options):
    """Replace a whole auto or professional schedule, or all timed effects."""
    from . import _normalize_effect_schedule

    _refuse_bad_input(device, kind, value, options.get("baseline"))

    def build(stored, transport, channel_count):
        if kind != "effects":
            return whole_schedule(
                kind,
                value,
                stored,
                transport=transport,
                channel_count=channel_count,
                edit="baseline" in options,
            )
        windows, limit = _normalize_effect_schedule(stored) or [], device.effect_window_limit()
        # The firmware decides how many windows are written; a wrong guess would drop some.
        if transport == "facebd" and (device.firmware_version is None or any(device.effect_record[limit * 6 :])):
            raise ValueError("The light did not report how many timed effects it stores. Reload and try again")
        return effect_schedule(
            value,
            windows,
            transport=transport,
            limit=limit,
            effects={name: device._native_effect_id(name) for name in device.effect_list() if name != EFFECT_NONE},
        )

    return await _async_write_schedule(device, kind, build, **options)


async def async_setup_editor(hass):
    """Register one bundled card and its explicit save endpoints."""
    from . import DOMAIN, entry_runtime_data
    from homeassistant.components import frontend

    if hass.data[DOMAIN].get("colour_editor_registered"):
        return

    url = "/fluvalble/schedule-colours.js"
    path = str(Path(__file__).parent / "www" / "schedule-colours.js")
    if hasattr(hass.http, "async_register_static_paths"):
        from homeassistant.components.http import StaticPathConfig

        await hass.http.async_register_static_paths([StaticPathConfig(url, path, False)])
    else:
        hass.http.register_static_path(url, path, cache_headers=False)
    frontend.add_extra_js_url(hass, url)
    await async_load_library(hass, hass.data[DOMAIN])

    @websocket_api.websocket_command({vol.Required("type"): "fluvalble/colour_editor_devices"})
    @websocket_api.async_response
    async def devices(hass, connection, msg):
        connection.send_result(
            msg["id"],
            _fixture_labels(hass, hass.config_entries.async_entries(DOMAIN)),
        )

    async def write(hass, connection, msg, save, result=lambda schedule: {"schedule": schedule}):
        """Find the loaded light, run save(device, options) on it and answer the card."""
        entry = hass.config_entries.async_get_entry(msg["entry_id"])
        if entry is None or entry.domain != DOMAIN:
            connection.send_error(msg["id"], "not_found", "Fluval fixture not found")
            return
        runtime = entry_runtime_data(hass, entry)
        device = runtime.device if runtime is not None else None
        if device is None or getattr(runtime, "unloading", False):
            connection.send_error(msg["id"], "unavailable", "Fixture unavailable")
            return

        def check():
            if entry_runtime_data(hass, entry) is not runtime or getattr(runtime, "unloading", False):
                raise ValueError("Fixture unavailable")

        try:
            confirmed = await save(device, {"baseline": msg.get("baseline"), "check": check})
            connection.send_result(msg["id"], result(confirmed))
        except (ValueError, KeyError, TypeError) as err:
            connection.send_error(msg["id"], "save_failed", str(err))

    @websocket_api.websocket_command(
        {
            vol.Required("type"): "fluvalble/save_schedule_colours",
            vol.Required("entry_id"): str,
            vol.Required("schedule"): vol.In(["auto", "professional"]),
            vol.Optional("target"): vol.Any(str, int),
            vol.Optional("levels"): [int],
            vol.Optional("changes"): [dict],
            vol.Required("baseline"): vol.Any(dict, list),
            vol.Optional("times"): vol.Any(dict, int),
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def save(hass, connection, msg):
        if "changes" not in msg and ("target" not in msg or "levels" not in msg):
            connection.send_error(msg["id"], "invalid_format", "Provide a schedule target and channel levels")
            return

        def build(stored, transport, channel_count):
            if "changes" in msg:
                if msg["schedule"] != "professional" or any(key in msg for key in ("target", "levels", "times")):
                    raise ValueError("Batch edits apply only to Professional timepoints")
                edit = {"channel_count": channel_count, "changes": msg["changes"]}
                return replace_professional_batch(stored, **edit), professional_batch_packet(
                    stored, transport=transport, **edit
                )
            edit = {
                "channel_count": channel_count,
                "levels": msg["levels"],
                "target": msg["target"],
                "times": msg.get("times"),
            }
            return replace_schedule_colours(stored, **edit), colour_packet(stored, transport=transport, **edit)

        async def save_colours(device, options):
            if (product := product_from_id(device.product_id)) is not None:
                build(msg["baseline"], "facebd", product.channel_count)  # refuses bad input before connecting
            return await _async_write_schedule(device, msg["schedule"], build, **options)

        await write(
            hass,
            connection,
            msg,
            save_colours,
            lambda schedule: {"schedule": schedule} if msg["schedule"] == "professional" else True,
        )

    @websocket_api.websocket_command(
        {
            vol.Required("type"): "fluvalble/save_schedule",
            vol.Required("entry_id"): str,
            vol.Required("schedule"): vol.In(list(_SCHEDULES)),
            vol.Required("value"): vol.Any(dict, list),
            vol.Required("baseline"): vol.Any(dict, list),
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def save_whole(hass, connection, msg):
        await write(
            hass,
            connection,
            msg,
            lambda device, options: async_save_schedule(device, msg["schedule"], msg["value"], **options),
        )

    @websocket_api.websocket_command(
        {
            vol.Required("type"): "fluvalble/store_schedule",
            vol.Required("entry_id"): str,
            vol.Required("schedule"): vol.In(["auto", "professional"]),
            vol.Required("name"): str,
            vol.Required("value"): vol.Any(dict, list, None),
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def store(hass, connection, msg):
        """Keep a schedule in Home Assistant under a name; None deletes it. The light is not used."""

        async def save(device, _options):
            kind, value = msg["schedule"], msg["value"]
            if value is not None:
                # Before the first read it is unknown whether the light has a night shutoff: do not refuse one.
                stored = device.values.get(_SCHEDULES[kind][0]) or {"sleep_off": None}
                value, _ = whole_schedule(
                    kind,
                    value,
                    stored,
                    transport=_transport(device),
                    channel_count=len(device.numbers()),
                    edit=True,
                )
            return await async_store_schedule(hass.data[DOMAIN], device, kind, msg["name"], value)

        await write(hass, connection, msg, save, lambda library: {"library": library})

    websocket_api.async_register_command(hass, devices)
    websocket_api.async_register_command(hass, save)
    websocket_api.async_register_command(hass, save_whole)
    websocket_api.async_register_command(hass, store)
    hass.data[DOMAIN]["colour_editor_registered"] = True
