"""Rebuild the cartographer's state from history events.

Intent (prompt, 2026-10-05): all steps are tracked so we can step forwards and
backwards through the history and see their effects, and compute the path back
to any history point. Annotations and crashes have an effect size (radius) for
display; a crash is tied to the x/y move during which it happened.
Follow-up: we start on the sample; when it is left (or reached), assume the edge
halfway along the last move. If the approach steps are unknown, assume the
surface is at the height of the closest earlier approach.

The state after event i is defined as the replay of events 0..i of the
arranged timeline. Nothing else is stored, so the history file is the single
source of truth.
Follow-up (2026-12-21): labels are part of the state, so looking back shows the
labels of then; the surface is fitted as a plane through the approaches. Edits
change their target in place. Version 5: each finished approach says whether it
found the sample; the path follows the last approach (halfway at an edge).
"""

from dataclasses import dataclass, field, fields, replace

import numpy as np

from history import (
    DELETABLE, INSERTABLE, Annotate, ApproachStart, ApproachSteps, ApproachStop, Crash,
    FIXED_FIELDS, Arrow, Calibration, Delete, Edit, Image, Label, Labels, Move, MoveStop, NSTEPS_MAX, Sample, SessionStart, default_labels,
)

# direction -> (axis, sign)
AXES = {
    "x+": ("x", +1), "x-": ("x", -1),
    "y+": ("y", +1), "y-": ("y", -1),
    "z+": ("z", +1), "z-": ("z", -1),
}


@dataclass
class Visit:
    """Where an x/y move ended. If on_sample differs from the previous visit,
    the sample edge lies halfway in between."""
    seq: int
    x_nm: float
    y_nm: float
    on_sample: bool


@dataclass
class Approach:
    """Where an approach was made, and the z of the surface found there."""
    seq: int
    x_nm: float
    y_nm: float
    on_sample: bool  # while it runs: as the approach before it
    done: bool = False  # the approach has stopped
    stop_seq: int = None  # its approach_stop, which says whether it found the sample
    tip_z_nm: float = None  # where the tip was when it stopped, steps known or not
    z_nm: float = None  # None until the steps are known or assumed
    z_assumed: bool = False  # steps were unknown: z taken from the closest approach


@dataclass
class Mark:
    """An annotation, placed at the position where it was made."""
    seq: int
    x_nm: float
    y_nm: float
    tags: list
    radius_nm: float
    note: str


class Placed:
    """An event where it is on the map: a picture or arrow at its offset from
    the tip, a calibration where the tip was. Its other fields are the event's."""

    def __init__(self, event, x_nm, y_nm):
        self.event, self.x_nm, self.y_nm = event, x_nm, y_nm

    def __getattr__(self, name):  # only called for what Placed itself does not have
        return getattr(self.event, name)

    def __eq__(self, other):
        return isinstance(other, Placed) and (self.event, self.x_nm, self.y_nm) == (other.event, other.x_nm, other.y_nm)


@dataclass
class CrashLine:
    """A crash somewhere along the line of one x/y move."""
    seq: int
    move_seq: int
    start_nm: tuple
    end_nm: tuple
    radius_nm: float
    note: str


@dataclass
class State:
    sample_name: str = ""
    sample_description: str = ""
    x_nm: float = 0.0
    y_nm: float = 0.0
    z_nm: float = 0.0
    step_nm: dict = None  # nm per step: of the last calibration, or of the session before any
    calibrated: bool = False  # a calibration event was replayed: session starts no longer count
    on_sample: bool = True  # a history starts on the sample
    approaching: bool = False
    visits: list = field(default_factory=list)
    approaches: list = field(default_factory=list)
    marks: list = field(default_factory=list)
    crashes: list = field(default_factory=list)
    # (start, end) of every x/y move by seq, so crashes and stops can refer back
    move_lines: dict = field(default_factory=dict)
    last_move: Move = None
    labels: list = field(default_factory=default_labels)
    images: list = field(default_factory=list)  # Placed Image events, in the order they were placed
    arrows: list = field(default_factory=list)  # Placed Arrow events
    calibrations: list = field(default_factory=list)  # Placed Calibration events: where the tip was

    @property
    def xy_nm(self):
        return (self.x_nm, self.y_nm)


def arrange(events):
    """The timeline as shown and replayed, from the events in file order:
    an event with after_seq moves right behind that event, a delete removes
    its target, an edit changes it in place; deletes and edits themselves are
    left out."""
    timeline = []

    def position(seq, event):
        for index, other in enumerate(timeline):
            if other.seq == seq:
                return index
        raise ValueError(f"seq {event.seq}: refers to {seq}, which is not in the timeline")

    for event in events:
        if isinstance(event, Delete):
            index = position(event.target_seq, event)
            if not isinstance(timeline[index], DELETABLE) and timeline[index].after_seq is None:
                raise ValueError(f"seq {event.seq}: a {timeline[index].type} cannot be deleted")
            del timeline[index]
        elif isinstance(event, Edit):
            index = position(event.target_seq, event)
            target = timeline[index]
            allowed = {f.name for f in fields(target)} - set(FIXED_FIELDS)
            if not set(event.changes) <= allowed:
                raise ValueError(f"seq {event.seq}: a {target.type} has no field "
                                 f"{sorted(set(event.changes) - allowed)} to edit")
            timeline[index] = replace(target, **event.changes)  # checks the new values, like a new event
        elif event.after_seq is not None:
            if not isinstance(event, INSERTABLE):
                raise ValueError(f"seq {event.seq}: a {event.type} cannot be inserted earlier")
            timeline.insert(position(event.after_seq, event) + 1, event)
        else:
            timeline.append(event)
    return timeline


def replay(events):
    state = State()
    for event in events:
        apply(state, event)
    return state


def apply(state, event):
    """Advance state by one event (in place)."""
    match event:
        case Sample():
            state.sample_name = event.name
            state.sample_description = event.description

        case SessionStart():
            if not state.calibrated:  # the config's calibration, until the history has its own
                state.step_nm = dict(event.step_nm)
            if not state.visits:
                state.visits.append(Visit(event.seq, state.x_nm, state.y_nm, state.on_sample))

        case Move():
            require_session(state, event)
            start_nm = state.xy_nm
            shift(state, event.direction, event.nsteps)
            state.last_move = event
            if AXES[event.direction][0] != "z":  # z moves don't change the map position
                state.move_lines[event.seq] = (start_nm, state.xy_nm)
                state.visits.append(Visit(event.seq, state.x_nm, state.y_nm, state.on_sample))

        case MoveStop():
            # Undo the steps that were commanded but not done. The visit and
            # line of the move are corrected, not added.
            move = state.last_move
            if move is None:
                raise ValueError(f"seq {event.seq}: move_stop without a preceding move")
            shift(state, move.direction, event.nsteps_done - move.nsteps)
            state.last_move = None  # a move can only be stopped once
            if move.seq in state.move_lines:
                start_nm, _ = state.move_lines[move.seq]
                state.move_lines[move.seq] = (start_nm, state.xy_nm)
                visit = state.visits[-1]
                visit.x_nm, visit.y_nm = state.xy_nm

        case ApproachStart():
            state.approaching = True
            state.approaches.append(Approach(event.seq, state.x_nm, state.y_nm, state.on_sample))

        case ApproachStop():
            state.approaching = False
            if not state.approaches or state.approaches[-1].done:  # added by hand: an approach made here
                state.approaches.append(Approach(event.seq, state.x_nm, state.y_nm, event.on_sample))
            approach = state.approaches[-1]
            approach.done, approach.on_sample, approach.stop_seq = True, event.on_sample, event.seq
            approach.tip_z_nm = state.z_nm
            # it tells whether this is the sample: here and from now on, until the next approach
            state.on_sample = event.on_sample
            if state.visits:
                state.visits[-1].on_sample = event.on_sample

        case ApproachSteps():
            require_session(state, event)
            if not state.approaches:
                raise ValueError(f"seq {event.seq}: approach_steps without an approach")
            approach = state.approaches[-1]
            if event.nsteps is not None:
                shift(state, event.direction, event.nsteps)
                approach.z_nm = state.z_nm
            else:
                closest = closest_known_approach(state.approaches[:-1], approach)
                if closest is not None:
                    state.z_nm = approach.z_nm = closest.z_nm
                    approach.z_assumed = True

        case Annotate():
            state.marks.append(Mark(event.seq, state.x_nm, state.y_nm,
                                    list(event.tags), event.radius_nm, event.note))

        case Crash():
            if event.move_seq not in state.move_lines:
                raise ValueError(f"seq {event.seq}: crash refers to {event.move_seq}, which is no x/y move")
            start_nm, end_nm = state.move_lines[event.move_seq]
            state.crashes.append(CrashLine(event.seq, event.move_seq, start_nm, end_nm,
                                           event.radius_nm, event.note))

        case Labels():
            state.labels = [replace(label) for label in event.labels]

        case Calibration():
            state.step_nm = dict(event.step_nm)
            state.calibrated = True
            state.calibrations.append(Placed(event, state.x_nm, state.y_nm))

        case Image():
            state.images.append(Placed(event, state.x_nm + event.dx_nm, state.y_nm + event.dy_nm))

        case Arrow():
            state.arrows.append(Placed(event, state.x_nm + event.dx_nm, state.y_nm + event.dy_nm))

        case _:
            raise ValueError(f"cannot replay event {event!r}")


def label_lookup(state):
    """Label of each id; a tag nobody defined (hand-edited file) still shows, in black."""
    labels = {label.id: label for label in state.labels}
    return lambda tag: labels.get(tag) or Label(tag, tag)


def closest_known_approach(approaches, here):
    known = [a for a in approaches if a.z_nm is not None]
    if not known:
        return None
    return min(known, key=lambda a: (a.x_nm - here.x_nm) ** 2 + (a.y_nm - here.y_nm) ** 2)


def require_session(state, event):
    if state.step_nm is None:
        raise ValueError(f"seq {event.seq}: {event.type} before any session_start (no calibration)")


def shift(state, direction, nsteps):
    axis, sign = AXES[direction]
    distance_nm = sign * nsteps * state.step_nm[direction]
    setattr(state, f"{axis}_nm", getattr(state, f"{axis}_nm") + distance_nm)


class Timeline:
    """Step through a list of events. index = number of events applied,
    from 0 (nothing happened yet) to len(events) (now)."""

    def __init__(self, events):
        self.events = events
        self.index = len(events)

    @property
    def state(self):
        return replay(self.events[:self.index])

    def go_to(self, index):
        self.index = min(max(0, index), len(self.events))


def path_to(current, target):
    """Moves (direction, nsteps) that bring the tip from the current state's
    x/y position back to the target state's, x first, then y.

    Uses the current calibration. z is left out on purpose: getting close to
    the sample again is the job of the auto approach, not of coarse steps.
    """
    moves = []
    for axis in ("x", "y"):
        delta_nm = getattr(target, f"{axis}_nm") - getattr(current, f"{axis}_nm")
        direction = f"{axis}+" if delta_nm > 0 else f"{axis}-"
        nsteps = round(abs(delta_nm) / current.step_nm[direction])
        while nsteps > 0:  # one Motor_StartMove takes at most NSTEPS_MAX steps
            moves.append((direction, min(nsteps, NSTEPS_MAX)))
            nsteps -= NSTEPS_MAX
    return moves


def bundles(events):
    """Index ranges of the timeline as listed: moves in a row in the same
    direction with the same amplitude and frequency, each maybe stopped early,
    form one bundle; every other event stands alone.

    Intent (prompt, 2026-12-21): "similar steps in (like z+ 100 steps then z+ 10
    steps at the same VOLTAGE and FREQENCY) get bundled visually together (as
    z+ 110) in the history." Display only: the file keeps every move.
    """
    def similar(a, b):
        return (a.direction, a.amplitude_V, a.frequency_Hz) == (b.direction, b.amplitude_V, b.frequency_Hz)

    groups = []
    start = 0
    while start < len(events):
        end = start + 1
        if isinstance(events[start], Move):
            while end < len(events) and (
                    (isinstance(events[end], MoveStop) and isinstance(events[end - 1], Move))
                    or (isinstance(events[end], Move) and similar(events[end], events[start]))):
                end += 1
        nmoves = sum(isinstance(e, Move) for e in events[start:end])
        groups += [range(start, end)] if nmoves > 1 else [range(i, i + 1) for i in range(start, end)]
        start = end
    return groups


def bundle_steps(events):
    """Steps done by a bundle of moves: a stop replaces the commanded steps of its move."""
    nsteps = 0
    for event in events:
        if isinstance(event, Move):
            nsteps += event.nsteps
            last = event
        elif isinstance(event, MoveStop):
            nsteps += event.nsteps_done - last.nsteps
    return nsteps


@dataclass
class Surface:
    """The plane z = slope_x * x + slope_y * y + offset through the approaches
    on the sample. With one approach it is flat, with several on a line it only
    tilts along that line."""
    slope_x: float
    slope_y: float
    offset_nm: float
    napproaches: int
    tilt_known: bool  # the approaches span an area, not just a point or a line

    def z_nm(self, x_nm, y_nm):
        return self.slope_x * x_nm + self.slope_y * y_nm + self.offset_nm


def surface_fit(approaches):
    """Least-squares plane through the finished approaches on the sample whose
    height was counted (not assumed); None without any.

    Intent (2026-12-21): a 3D view that shows "the plane of the so far explored
    sample", and the long-standing wish to map the sample's inclination from z.
    """
    points = np.array([(a.x_nm, a.y_nm, a.z_nm) for a in approaches
                       if a.done and a.on_sample and a.z_nm is not None and not a.z_assumed], dtype=float)
    if len(points) == 0:
        return None
    mean = points.mean(axis=0)
    centred = points - mean
    # lstsq gives the smallest slope that fits: none across a line of approaches
    slopes, _, rank, _ = np.linalg.lstsq(centred[:, :2], centred[:, 2], rcond=None)
    slope_x, slope_y = (float(v) for v in slopes)
    return Surface(slope_x, slope_y, float(mean[2] - slope_x * mean[0] - slope_y * mean[1]),
                   len(points), bool(rank == 2))
