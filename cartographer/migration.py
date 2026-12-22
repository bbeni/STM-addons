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
Versions 6 and 7 only added image and arrow: from version 5 on, a file is
upgraded by its header alone.
"""

import json
import shutil

from history import FORMAT_VERSION, HistoryError, event_from_dict, now, read_header, write_whole
from timeline import arrange, replay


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
    if backup:
        note["backup"] = backup.name
    header["version"] = FORMAT_VERSION
    header.setdefault("upgrades", []).append(note)
    write_whole(path, header, [json.dumps(event, ensure_ascii=False) for event in migrated])
    return backup
