"""History file of the cartographer: an append-only timeline of events.

Intent (prompt, 2026-10-05): "the focus in this part of the development is the
file format: history based so every state of the cartographer can be reproduced
just with the file." Include a file format version; every step is tracked so the
timeline can be stepped through forwards and backwards.

Format: JSON Lines (one JSON object per line, UTF-8).
  - line 1 is the header:  {"format": "cartographer-history", "version": 1, ...}
  - every further line is one event, numbered by "seq" (0, 1, 2, ...)
Events are only ever appended, never edited, so a crash can lose at most the
line being written, and the file reads like a lab logbook.

Version 2 (prompt, 2026-10-06): "make it that history elements can be deleted
(if wrongly annotated for example). if we go back in history and add a new
annotation, it is inserted at that position." Both are new appended events: a
`delete` names the event it removes, and an event with `after_seq` belongs
right after that event. The file stays a complete logbook; timeline.arrange()
builds the order that is shown and replayed.

Version 3 (prompt, 2026-12-21): "clean, flat, dirty, tip shaped are nice labels
and should be default. [...] customize those [...] a color, a label, emoji.
color is default black. [...] customizing these settings is like a history
element. it is added with the default values at the beginning of creating a new
sample. [...] we can hide old labels, meaning they still exist but don't show up
in the UI. make sure to automatically migrate older versions of jsonl files
seamlessly and keep a file version of course." A `labels` event holds the whole
set of labels from then on; annotations name labels by their id.

Version 4 (prompt, 2026-12-21): "add an edit timeline event [...] if a certain
event is selected in the timeline we can press edit: and all parameters can be
updated." An `edit` names its target and the changed fields; the old values
stay in the file. "the approach event carries the on sample flag [...] the flag
can be removed for certain approach events [...] only locally": approach_start
may set on_sample for this approach alone.

Version 5 (prompt, 2026-12-21): "remove the 'as the history says there' option
it is confusing. now this needs a migration that goes through old files history
and selects the appropriate flag, and the migration needs also remove the events
that say when left sample. we just want to use the flag on approach stopped."
Whether an approach found the sample is on its approach_stop, nowhere else.
"there should also be a add event feature to manually modify timeline": moves,
approaches and their steps can be inserted too. Older files are converted by
migration.py when they are opened.

Version 6 (prompt, 2026-12-22): "adding background pictures that can be
positioned, stretched, rotated (around their center). adding foreground
pictures [...] when you press add there will be an event image". The picture
itself is in the event (base64), so the file alone still holds everything.

Version 7 (prompt, 2026-12-22): "arrow that has angle, length, color, thickness,
and a label that can be set. default color black, no annotation, pointing
towards top of screen."

Version 8 (prompt, 2026-12-22): "add another event called walker calibration
[...] after a calibration every walk distance is known, so events after it that
involve steps from stepper motors scale accordingly." A `calibration` sets the
nm per step from its place in the timeline on; session_start's only counts until
the history has one. "refactor adding image so it takes a position relative to
the last tip position so it updates with the calibration. same for arrow":
image and arrow keep dx_nm, dy_nm from the tip instead of x_nm, y_nm.
"""

import json
import os
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime
from pathlib import Path

FORMAT_NAME = "cartographer-history"
FORMAT_VERSION = 8
# Versions 1 to 4 each only added to the one before (1 lacks delete and
# after_seq, 2 labels, 3 edit and the on_sample of approach_start). Version 5
# moves on_sample onto approach_stop; migration.py converts older files.
# Versions 6 and 7 only add image and arrow. Version 8 adds calibration and
# places pictures and arrows relative to the tip; migration.py converts.
READABLE_VERSIONS = (1, 2, 3, 4, 5, 6, 7, 8)
IMAGE_LAYERS = ("foreground", "background")

DIRECTIONS = ("x+", "x-", "y+", "y-", "z+", "z-")
NSTEPS_MAX = 2**16 - 1  # Nanonis takes the steps of one Motor_StartMove as uint16


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def check_steps(direction, nsteps, nsteps_max=NSTEPS_MAX):
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {DIRECTIONS}, got {direction!r}")
    if nsteps < 0 or (nsteps_max is not None and nsteps > nsteps_max):
        raise ValueError(f"nsteps out of range: {nsteps}")


# --- Event types -------------------------------------------------------------
# Each event is a small dataclass. On disk it becomes
#   {"seq": 7, "time": "...", "type": "<type>", <fields...>}
# Units are part of the field names; nsteps are plain counts.


@dataclass
class Event:
    seq: int = field(default=-1, kw_only=True)  # assigned on append
    time: str = field(default_factory=now, kw_only=True)
    # set: recorded later, but belongs right after event after_seq in the timeline
    after_seq: int | None = field(default=None, kw_only=True)


@dataclass
class Sample(Event):
    """Which sample this history is about. Written when the history is created;
    a later sample event corrects or extends it."""

    type = "sample"
    name: str
    description: str = ""


@dataclass
class SessionStart(Event):
    """The program was started, with the calibration of the config file then.
    It is used only until the history has a calibration event."""

    type = "session_start"
    step_nm: dict  # nm per step for each of DIRECTIONS
    simulated: bool = False  # True: no hardware moved, this session is a test


@dataclass
class Move(Event):
    """A coarse move along exactly one axis, as commanded."""

    type = "move"
    direction: str
    nsteps: int
    amplitude_V: float
    frequency_Hz: float

    def __post_init__(self):
        check_steps(self.direction, self.nsteps)


@dataclass
class MoveStop(Event):
    """The preceding move was stopped early after nsteps_done steps
    (usually estimated from elapsed time x frequency)."""

    type = "move_stop"
    nsteps_done: int


@dataclass
class ApproachStart(Event):
    """The auto approach was switched on."""

    type = "approach_start"


@dataclass
class ApproachStop(Event):
    """The approach is over, and whether it found the sample (or the sample
    plate). It ends the running approach; without one (added by hand), it is an
    approach made at the current position. The current position, and the next
    ones until another approach, count as on (or off) the sample."""

    type = "approach_stop"
    on_sample: bool


@dataclass
class ApproachSteps(Event):
    """Asked for after every approach: how many z steps it took (Nanonis does
    not report it). nsteps is None if the user did not know; the replay then
    assumes the surface is as high as at the nearest earlier approach."""

    type = "approach_steps"
    direction: str
    nsteps: int | None

    def __post_init__(self):
        check_steps(self.direction, self.nsteps or 0, nsteps_max=None)


@dataclass
class Annotate(Event):
    """Remark about the surroundings of the current position, e.g. tags
    ["dirty"], ["clean", "flat"] or ["tip shaped"]."""

    type = "annotate"
    tags: list
    radius_nm: float
    note: str = ""


@dataclass
class Crash(Event):
    """The tip crashed somewhere along an earlier x/y move (referenced by its seq)."""

    type = "crash"
    move_seq: int
    radius_nm: float
    note: str = ""


@dataclass
class Label:
    """A tag for annotations. id never changes, so annotations keep their label
    when its name, color or emoji is edited; hidden labels are not offered for
    new annotations, but stay on the map."""

    id: str
    name: str
    color: str = "#000000"
    emoji: str = ""
    hidden: bool = False


# Histories of versions 1 and 2 have no labels event and are replayed with these:
# changing them changes how old files look.
DEFAULT_LABELS = (
    Label("clean", "clean", "#2ca02c"),
    Label("flat", "flat", "#17a2b8"),
    Label("dirty", "dirty", "#8c564b"),
    Label("tip shaped", "tip shaped", "#9467bd"),
)


def default_labels():
    return [replace(label) for label in DEFAULT_LABELS]


@dataclass
class Labels(Event):
    """The labels from now on, all of them (hidden ones too). Written with the
    defaults when a history is created, and again after each customization."""

    type = "labels"
    labels: list

    def __post_init__(self):
        self.labels = [label if isinstance(label, Label) else Label(**label) for label in self.labels]
        ids = [label.id for label in self.labels]
        if len(set(ids)) != len(ids):
            raise ValueError(f"label ids must be unique: {ids}")
        if not all(label.id and label.name.strip() for label in self.labels):
            raise ValueError("every label needs an id and a name")


@dataclass
class Calibration(Event):
    """How far the walker goes per step in each direction, from here on.

    Intent (2026-12-22): "add another event called walker calibration"."""

    type = "calibration"
    step_nm: dict  # nm per step for each of DIRECTIONS

    def __post_init__(self):
        if sorted(self.step_nm) != sorted(DIRECTIONS) or any(v <= 0 for v in self.step_nm.values()):
            raise ValueError(f"a calibration needs a positive step length for each of {DIRECTIONS}")


@dataclass
class Image(Event):
    """A picture on the map, e.g. an STM scan (foreground) or a photo of the
    sample (background): centred dx_nm, dy_nm from where the tip is at this
    point of the timeline, width_nm by height_nm, turned by rotation_deg
    counterclockwise about its centre. image holds the file's bytes in base64,
    image_format says which (png or jpeg)."""

    type = "image"
    name: str
    image: str
    image_format: str
    layer: str
    dx_nm: float
    dy_nm: float
    width_nm: float
    height_nm: float
    rotation_deg: float = 0.0

    def __post_init__(self):
        if self.layer not in IMAGE_LAYERS:
            raise ValueError(f"layer must be one of {IMAGE_LAYERS}, got {self.layer!r}")
        if not self.image:
            raise ValueError("an image event needs an image")
        if self.width_nm <= 0 or self.height_nm <= 0:
            raise ValueError("width and height must be positive")


@dataclass
class Arrow(Event):
    """An arrow on the map pointing at dx_nm, dy_nm from where the tip is at
    this point of the timeline, from length_nm away, in the direction angle_deg
    (counterclockwise from x+: 90 points up). width_px is its thickness on
    screen; label is written at its tail."""

    type = "arrow"
    dx_nm: float
    dy_nm: float
    angle_deg: float = 90.0
    length_nm: float = 500.0
    color: str = "#000000"
    width_px: float = 8.0
    label: str = ""

    def __post_init__(self):
        if self.length_nm <= 0 or self.width_px <= 0:
            raise ValueError("an arrow needs a positive length and thickness")


@dataclass
class Edit(Event):
    """Changes fields of event target_seq, e.g. a wrongly estimated stop or a
    calibration found to be off: changes maps field names to new values. The
    old values stay in the file."""

    type = "edit"
    target_seq: int
    changes: dict


@dataclass
class Delete(Event):
    """Removes event target_seq from the timeline, e.g. a wrong annotation.
    The deleted line stays in the file."""

    type = "delete"
    target_seq: int


EVENT_TYPES = {cls.type: cls for cls in (
    Sample, SessionStart, Move, MoveStop, ApproachStart, ApproachStop,
    ApproachSteps, Annotate, Crash, Labels, Image, Arrow, Calibration, Edit, Delete,
)}

# Remarks can be deleted. What the motors did cannot, as recorded; but events
# added by hand (they have after_seq) can be deleted again, whatever they are.
DELETABLE = (Annotate, Crash, ApproachSteps, Image, Arrow, Calibration)
# Intent (2026-12-21): "add event feature to manually modify timeline".
INSERTABLE = (Annotate, Crash, Move, ApproachStop, ApproachSteps, Image, Arrow, Calibration)
# Every event of the timeline can be edited, but not when or where it happened.
FIXED_FIELDS = ("seq", "time", "after_seq")


def event_to_dict(event):
    data = asdict(event)
    after_seq = data.pop("after_seq")
    # keep seq, time and type first so lines are easy to scan by eye
    head = {"seq": data.pop("seq"), "time": data.pop("time"), "type": event.type}
    if after_seq is not None:
        head["after_seq"] = after_seq
    return {**head, **data}


def event_from_dict(data):
    data = dict(data)
    cls = EVENT_TYPES.get(data.pop("type", None))
    if cls is None:
        raise ValueError(f"unknown event type in {data}")
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown fields {sorted(unknown)} for event {cls.type}")
    return cls(**data)


# --- File --------------------------------------------------------------------


class HistoryError(Exception):
    pass


def read_header(path):
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    if not lines:
        raise HistoryError(f"{path}: empty file, header missing")
    header = json.loads(lines[0])
    if header.get("format") != FORMAT_NAME:
        raise HistoryError(f"{path}: not a {FORMAT_NAME} file")
    if header.get("version") not in READABLE_VERSIONS:
        raise HistoryError(
            f"{path}: format version {header.get('version')} not supported "
            f"(this program reads up to version {FORMAT_VERSION})")
    return header, lines


def read_history(path):
    """Return the list of events stored in a history file of the current version."""
    header, lines = read_header(path)
    if header["version"] != FORMAT_VERSION:
        raise HistoryError(f"{path}: made with format version {header['version']}; "
                           "opening it in cartographer upgrades it")
    events = []
    for line_number, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        try:
            event = event_from_dict(json.loads(line))
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            raise HistoryError(f"{path}:{line_number}: {error}") from error
        # an upgrade may have taken events out, so seqs can skip numbers
        if events and event.seq <= events[-1].seq:
            raise HistoryError(f"{path}:{line_number}: seq {event.seq} after {events[-1].seq}")
        events.append(event)
    return events


def write_whole(path, header, lines):
    """Replace a history file at once: a crash leaves the old or the new one."""
    temporary = path.with_name(path.name + ".upgrading")
    with temporary.open("w", encoding="utf-8") as file:
        file.write("\n".join([json.dumps(header, ensure_ascii=False)] + lines) + "\n")
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, path)


class HistoryFile:
    """Open (or create) a history file and append events to it. An older file
    is upgraded to the current version when it is opened."""

    def __init__(self, path):
        self.path = Path(path)
        if self.path.exists():
            from migration import upgrade  # it needs the replay, which needs this module
            upgrade(self.path)
            self.events = read_history(self.path)
            # never reuse the seq of an event an upgrade took out: the header names them
            header, _ = read_header(self.path)
            taken = [event.seq for event in self.events]
            taken += [seq for note in header.get("upgrades", []) for seq in note.get("removed", [])]
            self.next_seq = max(taken, default=-1) + 1
        else:
            self.events = []
            self.next_seq = 0
            header = {"format": FORMAT_NAME, "version": FORMAT_VERSION, "created": now()}
            self.path.write_text(json.dumps(header) + "\n", encoding="utf-8")

    def append(self, event):
        event.seq = self.next_seq
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(event_to_dict(event), ensure_ascii=False) + "\n")
            file.flush()
            os.fsync(file.fileno())  # the event is on disk before we carry on
        self.events.append(event)
        self.next_seq += 1
        return event
