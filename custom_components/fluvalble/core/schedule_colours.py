"""Edit and encode the schedules a light stores."""

from copy import deepcopy
from typing import Any

from . import protocol


_AUTO_FIELDS = ("sunrise", "sunset", "sleep", "day_levels", "night_levels")
# Wire order of the timed-effect flags: bit 0 is Sunday.
EFFECT_WEEKDAYS = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")


def editor_schedule(schedule: Any) -> Any:
    """Normalize decoded schedules for display, encoding and verification.

    SPP uses HH:MM strings and level arrays; classic/FACEBD use clock
    dictionaries and numbered channels. Keep device-owned readback untouched.
    """
    result = deepcopy(schedule)
    if isinstance(result, dict):
        result.pop("sleep_off", None)  # classic wire detail; shutoff off reads as sleep None
        for name in ("sunrise", "sunset", "sleep"):
            value = result.get(name)
            if isinstance(value, str):
                clock = _text_clock(value)
                if name != "sleep":
                    ramp = result.pop(name + "_ramp", None)
                    if type(ramp) is not int or not 0 <= ramp <= 240:
                        raise ValueError("Sunrise and sunset ramps must be 0 to 240 minutes")
                    clock["ramp"] = ramp
                result[name] = clock
    elif isinstance(result, list):
        for point in result:
            if not isinstance(point, dict):
                raise ValueError("Invalid fixture timepoint")
            if "time" in point:
                point["minute"] = _clock_minute(_text_clock(point.pop("time")))
            if "levels" in point:
                levels = point.pop("levels")
                if not isinstance(levels, list) or len(levels) not in (4, 5):
                    raise ValueError("Invalid fixture timepoint channels")
                point.update({f"channel_{i}": value for i, value in enumerate(levels, 1)})
    return result


def colour_packet(
    schedule: Any, *, transport: str, channel_count: int, levels: list[int], target: str | int, times: Any = None
) -> bytes:
    """Build a native schedule change from complete fixture-owned readback."""
    edited = replace_schedule_colours(schedule, channel_count=channel_count, levels=levels, target=target, times=times)
    if isinstance(edited, dict):
        return _auto_packet(edited, schedule, transport=transport)
    return _professional_packet(edited, transport=transport, channel_count=channel_count)


def whole_schedule(
    kind: str, value: Any, stored: Any, *, transport: str, channel_count: int, edit: bool = False
) -> tuple[Any, bytes]:
    """Validate a complete auto or professional schedule; return it with its packet.

    As in the app, an edit of the stored Auto schedule sends current lights only what differs,
    while replacing it sends every field.
    """
    edited = editor_schedule(value)
    if kind == "auto":
        if not isinstance(edited, dict) or set(edited) != set(_AUTO_FIELDS):
            raise ValueError("Provide sunrise, sunset, sleep, and day and night levels")
        _check_auto_times(edited, (editor_schedule(stored) or {}) if edit else {})
        _check_levels(edited["day_levels"], channel_count)
        _check_levels(edited["night_levels"], channel_count)
        return edited, _auto_packet(edited, stored if edit or transport == "classic" else None, transport=transport)
    maximum = professional_point_limit(transport)
    if not isinstance(edited, list) or not protocol.OLD_MIN_PRO_POINTS <= len(edited) <= maximum:
        raise ValueError(f"A Professional schedule needs {protocol.OLD_MIN_PRO_POINTS} to {maximum} timepoints")
    channels = [f"channel_{index}" for index in range(1, channel_count + 1)]
    for point in edited:
        if set(point) != {"minute", *channels}:
            raise ValueError("Every timepoint needs a time and a level for each of the light's channels")
        if type(point["minute"]) is not int or not 0 <= point["minute"] < 1440:
            raise ValueError("Timepoints must be minutes from 00:00 to 23:59")
        _check_levels([point[channel] for channel in channels], channel_count)
    _sort_professional_points(edited)
    return edited, _professional_packet(edited, transport=transport, channel_count=channel_count)


def effect_schedule(
    value: Any, stored: list[dict[str, Any]], *, transport: str, limit: int, effects: dict[str, int]
) -> tuple[list[dict[str, Any]], bytes]:
    """Validate all timed effects; return them with their packet.

    limit is how many windows the light stores; effects maps the names it knows to wire IDs.
    """
    if not limit or not effects:
        raise ValueError("This light has no timed effects")
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"This light stores at most {limit} timed effect(s)")
    if not value and limit == 1:
        # A single window cannot be deleted, only switched off.
        if not stored:
            return [], b""
        edited = [{**stored[0], "enabled": False}]
    else:
        edited = [_effect_window(window) for window in value]
        days = [day for window in edited for day in window["weekdays"]]
        if len(set(days)) != len(days):
            raise ValueError("Each weekday can be used by one timed effect only")
    blob = bytearray()
    for window in edited:
        if window["effect"] not in effects:
            raise ValueError(f"This light has no effect named {window['effect']}")
        flags = sum(1 << EFFECT_WEEKDAYS.index(day) for day in window["weekdays"]) | window["enabled"] << 7
        start, end = _text_clock(window["start"]), _text_clock(window["end"])
        blob.extend((flags, start["hour"], start["minute"], end["hour"], end["minute"], effects[window["effect"]]))
    records = bytes(blob).ljust(limit * 6, b"\0")
    if transport == "facebd":
        return edited, protocol.cbor_map({protocol.WIFI_SCHEDULED_EFFECT_KEY: records})
    if transport == "spp":
        return edited, protocol.spp_command({protocol.SPP_EFFECT_SCHEDULE_KEY: records})
    return edited, protocol.old_packet(bytes((0x68, protocol.OLD_SCHEDULED_EFFECT)) + records)


def _effect_window(window: Any) -> dict[str, Any]:
    if (
        not isinstance(window, dict)
        or set(window) != {"start", "end", "effect", "weekdays", "enabled"}
        or type(window["enabled"]) is not bool
    ):
        raise ValueError("Every timed effect needs start, end, effect, weekdays and enabled")
    days = window["weekdays"]
    if not isinstance(days, list) or not days or any(day not in EFFECT_WEEKDAYS for day in days):
        raise ValueError("Every timed effect needs at least one weekday, such as monday")
    if not _clock_minute(_text_clock(window["start"])) and not _clock_minute(_text_clock(window["end"])):
        raise ValueError("A timed effect cannot both start and end at 00:00")
    return {**window, "weekdays": [day for day in EFFECT_WEEKDAYS if day in days]}


def professional_point_limit(transport: str | None) -> int:
    return protocol.OLD_MAX_PRO_POINTS if transport == "classic" else protocol.WIFI_MAX_PRO_POINTS


def has_shutoff(schedule: Any, transport: str | None) -> bool:
    """Some classic lights report no night-shutoff block; they cannot store one."""
    return transport != "classic" or (
        isinstance(schedule, dict) and (schedule.get("sleep") is not None or "sleep_off" in schedule)
    )


def _auto_packet(edited, stored, *, transport):
    """Encode a validated Auto schedule. Current lights get only what differs from stored."""
    sunrise, sunset, sleep = edited["sunrise"], edited["sunset"], edited.get("sleep")
    start, end = _clock_minute(sunrise), _clock_minute(sunset)
    times = (start, (start + sunrise["ramp"]) % 1440, (end - sunset["ramp"]) % 1440, end)
    if transport in ("facebd", "spp"):
        if transport == "facebd":
            fields = {
                114: list(times[:2]),
                115: list(times[2:]),
                116: 0xFFFF if sleep is None else _clock_minute(sleep),
                117: bytes(edited["day_levels"]),
                118: bytes(edited["night_levels"]),
            }
            encode = protocol.cbor_map
        else:
            fields = {
                8: bytes((sunrise["hour"], sunrise["minute"], sunrise["ramp"])),
                9: bytes((sunset["hour"], sunset["minute"], sunset["ramp"])),
                10: b"\xff\xff" if sleep is None else bytes((sleep["hour"], sleep["minute"])),
                11: bytes(edited["day_levels"]),
                12: bytes(edited["night_levels"]),
            }
            encode = protocol.spp_command
        original = editor_schedule(stored) or {}
        fields = {
            key: value
            for (key, value), name in zip(fields.items(), _AUTO_FIELDS, strict=True)
            if name not in original or edited.get(name) != original[name]
        }
        return encode(fields) if fields else b""
    payload = bytearray((0x68, 0x07))
    payload.extend((times[0] // 60, times[0] % 60, times[1] // 60, times[1] % 60))
    payload.extend(edited["day_levels"])
    payload.extend((times[2] // 60, times[2] % 60, times[3] // 60, times[3] % 60))
    payload.extend(edited["night_levels"])
    if has_shutoff(stored, transport):
        clock = sleep or stored.get("sleep") or stored["sleep_off"] or {"hour": 22, "minute": 0}
        payload.extend((sleep is not None, clock["hour"], clock["minute"]))
    elif sleep is not None:
        raise ValueError("This light has no night shutoff")
    return protocol.old_packet(bytes(payload))


def _professional_packet(edited, *, transport, channel_count):
    """Encode an already validated final bank using the existing native layout."""
    pro_times = [point["minute"] for point in edited]
    flat = bytes(point[f"channel_{index}"] for point in edited for index in range(1, channel_count + 1))
    if transport == "facebd":
        return protocol.cbor_map({120: len(edited), 121: pro_times, 122: flat})
    blob = bytearray((len(edited),))
    for point in edited:
        minute = point["minute"]
        blob.extend((minute // 60, minute % 60))
        blob.extend(point[f"channel_{index}"] for index in range(1, channel_count + 1))
    if transport == "spp":
        return protocol.spp_command({13: bytes(blob)})
    return protocol.old_packet(bytes((0x68, 0x10)) + blob)


def replace_professional_batch(schedule, *, channel_count: int, changes: list[dict[str, Any]]):
    """Apply existing-point edits together, then validate final chronological order."""
    result = editor_schedule(schedule)
    if not isinstance(result, list) or not isinstance(changes, list) or not changes or len(changes) > len(result):
        raise ValueError("Provide edits to existing Professional timepoints")
    seen = set()
    for change in changes:
        if (
            not isinstance(change, dict)
            or not {"target", "levels"} <= change.keys()
            or change.keys() - {"target", "levels", "times"}
        ):
            raise ValueError("Provide a target and levels for every timepoint edit")
        target = change["target"]
        if type(target) is not int or not 0 <= target < len(result) or target in seen:
            raise ValueError("Select each existing Professional timepoint only once")
        seen.add(target)
        result = replace_schedule_colours(result, channel_count=channel_count, levels=change["levels"], target=target)
        assert isinstance(result, list)
        if "times" in change:
            minute = change["times"]
            if type(minute) is not int or not 0 <= minute < 1440:
                raise ValueError("Timepoints must be minutes from 00:00 to 23:59")
            result[target]["minute"] = minute
    _sort_professional_points(result)
    return result


def professional_batch_packet(schedule, *, transport, channel_count, changes):
    edited = replace_professional_batch(schedule, channel_count=channel_count, changes=changes)
    return _professional_packet(edited, transport=transport, channel_count=channel_count)


def _sort_professional_points(points):
    minutes = [point["minute"] for point in points]
    if len(set(minutes)) != len(minutes):
        raise ValueError("Timepoints must not have duplicate times")
    points.sort(key=lambda point: point["minute"])


def replace_schedule_colours(
    schedule: dict[str, Any] | list[dict[str, Any]],
    *,
    channel_count: int,
    levels: list[int],
    target: str | int,
    times: Any = None,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Copy a complete readback and replace only the selected colour bank.

    Auto targets are day/night; Professional targets are existing point indexes.
    Optional times edit existing hardware fields without inserting timepoints.
    """
    _check_levels(levels, channel_count)
    result = editor_schedule(schedule)
    if isinstance(result, dict):
        if target not in ("day", "night"):
            raise ValueError("Select the day or night bank")
        key = f"{target}_levels"
        if not isinstance(result.get(key), list) or len(result[key]) != channel_count:
            raise ValueError("Complete fixture schedule readback is required")
        result[key] = list(levels)
        if times is not None:
            if not isinstance(times, dict) or set(times) != {"sunrise", "sunset", "sleep"}:
                raise ValueError("Provide sunrise, sunset and sleep timing")
            _check_auto_times(times, result)
            result.update(deepcopy(times))
    elif isinstance(result, list):
        if type(target) is not int or not 0 <= target < len(result):
            raise ValueError("Select an existing Professional timepoint")
        point = result[target]
        if not isinstance(point, dict) or "minute" not in point:
            raise ValueError("Complete fixture schedule readback is required")
        for index, level in enumerate(levels, 1):
            key = f"channel_{index}"
            if key not in point:
                raise ValueError("Complete fixture channel readback is required")
            point[key] = level
        if times is not None:
            if type(times) is not int or not 0 <= times < 1440:
                raise ValueError("Timepoints must be minutes from 00:00 to 23:59")
            point["minute"] = times
            _sort_professional_points(result)
    else:
        raise ValueError("Fixture schedule readback is required")
    return result


def _check_levels(levels: Any, channel_count: int) -> None:
    if channel_count not in (4, 5) or not isinstance(levels, list) or len(levels) != channel_count:
        raise ValueError("Levels must match the fixture's physical channels")
    if any(type(level) is not int or not 0 <= level <= 100 for level in levels):
        raise ValueError("Channel levels must be integers from 0 to 100")


def _check_auto_times(times: dict[str, Any], stored: dict[str, Any]) -> None:
    """FluvalConnect's limits for sunrise, sunset and night shutoff (sleep).

    Times the light already holds may break one; as in the app, only limits of a changed time apply.
    """
    changed = {name for name in ("sunrise", "sunset", "sleep") if name not in stored or times[name] != stored[name]}
    if not changed:
        return
    for name in ("sunrise", "sunset"):
        window = times[name]
        if not isinstance(window, dict) or set(window) != {"hour", "minute", "ramp"}:
            raise ValueError("Provide a complete sunrise/sunset window")
        _clock_minute(window)
        if type(window["ramp"]) is not int or not 0 <= window["ramp"] <= 240:
            raise ValueError("Sunrise and sunset ramps must be 0 to 240 minutes")
    start = _clock_minute(times["sunrise"])
    end = _clock_minute(times["sunset"])
    if changed != {"sleep"} and (end - start) % 1440 <= times["sunrise"]["ramp"] + times["sunset"]["ramp"]:
        raise ValueError("Sunrise and sunset must not touch or overlap")
    if times["sleep"] is None:
        return
    if not isinstance(times["sleep"], dict) or set(times["sleep"]) != {"hour", "minute"}:
        raise ValueError("Provide the hour and minute of the night shutoff")
    sleep, night = (_clock_minute(times["sleep"]) - end) % 1440, (start - end) % 1440
    if sleep > night or (sleep == 0 and changed != {"sunrise"}) or (sleep == night and changed != {"sunset"}):
        raise ValueError("Sleep must be after sunset and before sunrise")


def _text_clock(value: Any) -> dict[str, int]:
    if not isinstance(value, str) or len(value) != 5 or value[2] != ":" or not (value[:2] + value[3:]).isdigit():
        raise ValueError('Times must look like "08:00", in quotes')
    clock = {"hour": int(value[:2]), "minute": int(value[3:])}
    _clock_minute(clock)
    return clock


def _clock_minute(value: Any) -> int:
    """Validate the APK's hour/minute representation before encoding."""
    if (
        not isinstance(value, dict)
        or type(value.get("hour")) is not int
        or type(value.get("minute")) is not int
        or not 0 <= value["hour"] <= 23
        or not 0 <= value["minute"] <= 59
    ):
        raise ValueError("Enter a valid time from 00:00 to 23:59")
    return value["hour"] * 60 + value["minute"]
