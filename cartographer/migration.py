"""Upgrading history files of older format versions to the current one.

Intent (prompt, 2026-12-21): "make sure to automatically migrate older versions
of jsonl files seamlessly and keep a file version of course."
Version 5 (prompt, 2026-12-21): "remove the 'as the history says there' option
it is confusing. now this needs a migration that goes through old files history
and selects the appropriate flag, and the migration needs also remove the events
that say when left sample. we just want to use the flag on approach stopped."

So an older file is replayed by its own rules to find out whether each approach
was on the sample. That becomes the on_sample of its approach_stop. The on_sample
events go, and with them the deletes and edits that refer to them; an event that
was inserted right after one now follows the event before. Seqs are kept, so
they skip the numbers taken out. Before the file is replaced, the result is
checked, and the original is kept next to it as <name>.v4-backup.

Works on the JSON objects, so it does not depend on today's event classes.
Versions 6 and 7 only added image and arrow.

Version 8 (prompt, 2026-12-22): "inject the default calibration upon migration
at the beginning of history somewhere where it makes sense", and pictures and
arrows go "relative to the last tip position". A calibration is inserted right
after the first session start, with its step lengths; also after any later
session start that changed them, since a session start no longer counts once
there is a calibration. Pictures and arrows get their offset from where the tip
was at their place in the timeline. Both are checked: every position stays.
"""

import json
import math
import shutil

from history import FORMAT_VERSION, HistoryError, event_from_dict, now, read_header, write_whole
from timeline import State, apply, arrange, replay

PLACED = ("image", "arrow")  # types placed relative to the tip since version 8


def arranged(events):
    """The timeline of versions 1 to 4: inserts, deletes and edits applied."""
    timeline = []

    def index(seq):
        for i, event in enumerate(timeline):
            if event["seq"] == seq:
                return i
        raise HistoryError(f"seq {seq} is referred to, but not in the timeline")

    for event in events:
        if event["type"] == "delete":
            del timeline[index(event["target_seq"])]
        elif event["type"] == "edit":
            i = index(event["target_seq"])
            timeline[i] = {**timeline[i], **event["changes"]}
        elif event.get("after_seq") is not None:
            timeline.insert(index(event["after_seq"]) + 1, event)
        else:
            timeline.append(event)
    return timeline


def approach_flags(timeline):
    """Whether each approach was on the sample, as versions 1 to 4 replayed it:
    the sample flag where it was made, which an on_sample event changes for the
    current position, the approaches made there and everything later; or, since
    version 4, set for the approach alone.

    Returns {seq of an approach_stop: on_sample}, and the seqs of approach_stops
    that ended no approach (version 5 would take them for approaches)."""
    on_sample = True  # a history starts on the sample
    here = None  # seq of the event that brought the tip to the current position
    approaches = []  # [seq of approach_start, on_sample, set alone, seq of approach_stop]
    stray = []
    for event in timeline:
        kind = event["type"]
        if kind == "session_start" and here is None:
            here = event["seq"]
        elif kind == "move" and not event["direction"].startswith("z"):
            here = event["seq"]
        elif kind == "approach_start":
            alone = event.get("on_sample") is not None
            approaches.append([event["seq"], event["on_sample"] if alone else on_sample, alone, None])
        elif kind == "approach_stop":
            if approaches and approaches[-1][3] is None:
                approaches[-1][3] = event["seq"]
            else:
                stray.append(event["seq"])
        elif kind == "on_sample":
            on_sample = event["on_sample"]
            if here is not None:
                for approach in approaches:
                    if approach[0] > here and not approach[2]:
                        approach[1] = on_sample
    return {stop: flag for _, flag, _, stop in approaches if stop is not None}, stray


def migrate(events):
    """The events of a version 5 file, from those of an older one. Also returns
    the seqs taken out."""
    flags, stray = approach_flags(arranged(events))
    by_seq = {event["seq"]: event for event in events}
    removed = {event["seq"] for event in events if event["type"] == "on_sample"} | set(stray)
    # deletes and edits of what goes; edits of approach_start set its flag, now on the stop
    removed |= {event["seq"] for event in events if event["type"] in ("delete", "edit") and (
        event["target_seq"] in removed or by_seq[event["target_seq"]]["type"] == "approach_start")}

    # An event inserted right after one that goes now follows the nearest event
    # before it in the timeline as it was then: rebuild that timeline step by step.
    anchors = {}
    order = []
    for event in events:
        if event["type"] == "delete":
            order.remove(event["target_seq"])
        elif event["type"] == "edit":
            continue
        elif event.get("after_seq") is not None:
            index = order.index(event["after_seq"])
            if event["after_seq"] in removed:
                anchors[event["seq"]] = next(seq for seq in reversed(order[:index + 1]) if seq not in removed)
            order.insert(index + 1, event["seq"])
        else:
            order.append(event["seq"])

    migrated = []
    for event in events:
        if event["seq"] in removed:
            continue
        event = dict(event)
        if event["type"] == "approach_start":
            event.pop("on_sample", None)
        elif event["type"] == "approach_stop":
            event["on_sample"] = flags[event["seq"]]
        if event["seq"] in anchors:
            event["after_seq"] = anchors[event["seq"]]
        migrated.append(event)

    kept = [seq for seq in order if seq not in removed]
    if [event["seq"] for event in arranged(migrated)] != kept:
        raise HistoryError("the order of the timeline would change")
    return migrated, removed


def tips_and_places(timeline):
    """Where the tip is after each event of a timeline of event dicts, and where
    each picture or arrow is on the map (version 7: x_nm, y_nm), by seq."""
    state, tips, places = State(), {}, {}
    for event in timeline:
        if event["type"] in PLACED:  # they do not move the tip; the classes of today would not read them
            places[event["seq"]] = (event["x_nm"], event["y_nm"])
            tips[event["seq"]] = state.xy_nm
        else:
            apply(state, event_from_dict(event))
            tips[event["seq"]] = state.xy_nm
    return tips, places


def place_relative(events, next_seq):
    """Version 8 events from those of version 5 to 7: calibrations put in after
    session starts, pictures and arrows placed relative to the tip. Returns the
    events and the seqs of the calibrations put in."""
    timeline = arranged(events)
    tips, _ = tips_and_places(timeline)

    def tip_before(seq):  # where the tip was when it came: the event before it in the timeline
        seqs = [event["seq"] for event in timeline]
        index = seqs.index(seq) if seq in seqs else 0
        return tips[seqs[index - 1]] if index else (0.0, 0.0)

    converted = []
    for event in events:
        event = dict(event)
        if event["type"] in PLACED:
            tip = tip_before(event["seq"])
            event["dx_nm"], event["dy_nm"] = event.pop("x_nm") - tip[0], event.pop("y_nm") - tip[1]
            event = {key: event[key] for key in ["seq", "time", "type", "after_seq", "name", "image", "image_format",
                                                  "layer", "dx_nm", "dy_nm"] if key in event} | event
        elif event["type"] == "edit" and {"x_nm", "y_nm"} & set(event["changes"]):
            tip = tip_before(event["target_seq"])
            changes = dict(event["changes"])
            for axis, index in (("x", 0), ("y", 1)):
                if f"{axis}_nm" in changes:
                    changes[f"d{axis}_nm"] = changes.pop(f"{axis}_nm") - tip[index]
            event["changes"] = changes
        converted.append(event)

    injected, step_nm = [], None
    for event in timeline:
        if event["type"] == "session_start" and event["step_nm"] != step_nm:
            step_nm = event["step_nm"]
            converted.append({"seq": next_seq, "time": now(), "type": "calibration",
                              "after_seq": event["seq"], "step_nm": dict(step_nm)})
            injected.append(next_seq)
            next_seq += 1
    return converted, injected


def check_places(old_events, new_events):
    """Every event leaves the tip where it did, and every picture and arrow is
    where it was."""
    old_tips, old_places = tips_and_places(arranged(old_events))
    state = State()
    for event in arrange([event_from_dict(event) for event in new_events]):
        apply(state, event)
        if event.seq in old_tips and not all(map(math.isclose, state.xy_nm, old_tips[event.seq])):
            raise HistoryError(f"seq {event.seq} would leave the tip elsewhere")
    for placed in state.images + state.arrows:
        old = old_places.get(placed.seq)
        if old is None or not (math.isclose(placed.x_nm, old[0], abs_tol=1e-6)
                               and math.isclose(placed.y_nm, old[1], abs_tol=1e-6)):
            raise HistoryError(f"seq {placed.seq} would move on the map")


def upgrade(path):
    """Bring an older history file to the current version, in place. Returns
    the backup of the original, or None if nothing but the header changed."""
    header, lines = read_header(path)
    version = header["version"]
    if version == FORMAT_VERSION:
        return None
    try:
        events = [json.loads(line) for line in lines[1:] if line.strip()]
        migrated, removed = migrate(events) if version < 5 else (events, set())
        injected = []
        if version < 8:
            taken = [event["seq"] for event in events] + list(removed)
            taken += [seq for note in header.get("upgrades", []) for seq in note.get("removed", [])]
            before = migrated
            migrated, injected = place_relative(migrated, max(taken, default=-1) + 1)
            check_places(before, migrated)
        state = replay(arrange([event_from_dict(event) for event in migrated]))
        if version < 5:
            flags, _ = approach_flags(arranged(events))
            found = {approach.stop_seq: approach.on_sample for approach in state.approaches if approach.done}
            if found != flags:
                raise HistoryError("approaches would change whether they found the sample")
    except (HistoryError, KeyError, StopIteration, TypeError, ValueError) as error:
        raise HistoryError(f"{path}: cannot upgrade it from version {version}: {error}") from error

    backup = None
    if migrated != events:
        backup = path.with_name(f"{path.name}.v{version}-backup")
        copy = 2
        while backup.exists():
            backup, copy = path.with_name(f"{path.name}.v{version}-backup{copy}"), copy + 1
        shutil.copy2(path, backup)
    note = {"from": version, "to": FORMAT_VERSION, "time": now()}
    if removed:
        note["removed"] = sorted(removed)
    if injected:
        note["calibrations_added"] = injected
    if backup:
        note["backup"] = backup.name
    header["version"] = FORMAT_VERSION
    header.setdefault("upgrades", []).append(note)
    write_whole(path, header, [json.dumps(event, ensure_ascii=False) for event in migrated])
    return backup
