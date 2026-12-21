# cartographer

Keeps a map of where the STM tip has been on the sample. It records every coarse step, every approach and every remark you make, and draws them on a 2D map.

## Start

```
conda activate stm-addons
python launch.py cartographer               # from the repository root: new sample or open a history
python launch.py cartographer --simulate    # without Nanonis, nothing moves
```

Each sample gets its own history file. You choose where to store it. The suggested name is date, time and sample name, e.g. `20261006_1520_Au_111.jsonl`. Storing and opening start in the newest folder named like `2026-10-03` in `E:/`, or in the current directory if there is none.

On first start, `cartographer/config.toml` is created with default settings. Edit it to set this STM's step lengths for each direction, the folder that holds the dated folders (`data_root`), the default annotation radius (500 nm), the size of the sample cloud, circles or squares for annotations, and the map colors. Settings missing from an older config file take their default. A value written in an older config file stays, e.g. `radius_nm = 100.0`: delete the line to get the new default.

## For the operator

The map is only correct if cartographer sees every movement.

1. **Move only with the cartographer buttons.** Don't use the motor panel or the auto-approach button in Nanonis. Cartographer can't see those moves, and the map will be wrong from then on.
2. **Stop a move with the cartographer Stop button,** not in Nanonis.
3. **When an approach finishes, enter how many z steps it took.** Nanonis doesn't report this number. If you don't know, the surface is assumed to be as high as at the nearest earlier approach. Tick **ignore z** (next to ON / OFF the sample) to not be asked at all: every approach then counts as "don't know". The tick is remembered for the next start, in `cartographer/ui_state.json`.
4. **Right after the move that left the sample or reached it, press the sample button.** The edge is assumed to be halfway along that move.
5. **Annotate what you find:** clean, flat, dirty, tip shaped, or a note, along with how far around it applies (radius). **Labels…** adds your own labels (name, color, optional emoji) and hides old ones. Hidden labels are no longer offered, but what was annotated with them stays.
6. **If the tip crashed during an x/y move,** mark that move as a crash.
7. **To correct an event,** select it in the timeline and press **Edit…** (or double-click it). Every parameter can be changed, e.g. the steps of a move or of a stop, a calibration, or a remark. **To remove a wrong remark,** press Delete. **To add a forgotten one,** go to its point in the timeline (arrow keys) and annotate. It is inserted there. Moves always happen now and can't be deleted.
8. **An approach that landed somewhere else than the sample flag says** (e.g. on the sample plate while you're on the sample): click its dot, then Edit…, and set it on or off the sample. This changes only that approach: the path and everything after stay as they are.

On the map, the dashed path has an arrow in the middle of each move. Black dots mark finished approaches; an orange ring shows an approach that is running. A faint blue area spreads around the approaches on the sample, a grey one around those on the sample plate. Annotations are circles or squares (switch with **Annotations:** above the map; with squares, the sample areas are polygons and crashes have square ends) with a symbol per label: a smile (clean, flat), a frown (dirty), a star (tip shaped), the label's emoji, or a dot in its color. A crash is a red star. Zoomed far out, the texts of annotations and crashes get smaller, so they don't pile up.

In the timeline, moves in a row in the same direction at the same amplitude and frequency are shown as one line, e.g. `z+ 110 steps [2 moves]`. Open it with the arrow to see each move. The file keeps every move.

The 3D view left of the timeline looks at the tip from the front right, above. The blue plane is fitted through the approaches on the sample and covers the area explored. Each approach is a black dot with a line to the plane, and the dotted line under the tip gives its height above the plane. With three approaches that are not in a line, the tilt of the sample is written at the top. z is stretched so that the relief shows, by the factor shown. Drag to move the view. Shift + drag turns it freely about the point of the sample plane you grabbed (a crosshair marks it). Drag one of the three rings around the x, y, z axes at the bottom left to turn about that axis only. The wheel zooms, and a double-click goes back to the start view. The height above the surface is also shown with the tip position. It is an estimate from coarse steps.

## History file

Everything is stored in one history file (`*.jsonl`). Replaying the file reproduces every earlier state of the map, so you can step back and forth in time and plan the way back to any earlier point.

- The file is UTF-8 text with one JSON object per line. Lines are only ever added.
- Line 1 is a header holding the format version: `{"format": "cartographer-history", "version": 3, ...}`. Each version only adds to the one before: version 2 added `delete` and `after_seq`, version 3 added `labels`, version 4 added `edit` and the `on_sample` of `approach_start`. An older file is upgraded when it is opened: only its header line changes, to the current version, and it lists the upgrade in `upgrades` (`{"from": 3, "to": 4, "time": ...}`). The events stay as they are. A file from a newer version is refused.
- Every following line is one event: `seq` (0, 1, 2, ...), `time` (ISO 8601 date and time with time zone), `type` and its fields.
- Each field name ends in its unit (`radius_nm`, `amplitude_V`). Step counts are plain numbers.
- Annotations name labels by their `id`, which never changes, so renaming or recoloring a label carries over to earlier annotations. The labels at a point of the timeline are those of the last `labels` event before it. A new history writes the defaults right after `sample`. A history without a `labels` event (versions 1 and 2) has the defaults: `clean` `#2ca02c`, `flat` `#17a2b8`, `dirty` `#8c564b`, `tip shaped` `#9467bd`, without emoji.
- The timeline is the events in file order, with three corrections. An event with `after_seq` was recorded later but belongs right after event `after_seq`; only `annotate`, `crash` and `on_sample` can be inserted like this. A `delete` removes its target from the timeline; only `annotate`, `crash`, `on_sample` and `approach_steps` can be deleted. An `edit` changes fields of its target, which keeps its place; any event can be edited, but not its `seq`, `time` or `after_seq`. Several edits of one event apply in file order. Deleted and edited lines stay in the file as they were.

| type | fields | meaning |
|---|---|---|
| `sample` | `name`, `description` | which sample; written when the history is created |
| `session_start` | `step_nm` per direction, `simulated` | program started; calibration in use; `true` if no hardware was moved |
| `move` | `direction` (`x+` … `z-`), `nsteps`, `amplitude_V`, `frequency_Hz` | coarse move along one axis, as commanded |
| `move_stop` | `nsteps_done` | previous move stopped early |
| `approach_start` | `on_sample` (optional: `null` = as the history says there) | auto approach on; `true` / `false` puts this approach alone on / off the sample, and later `on_sample` events leave it |
| `approach_stop` | | auto approach off |
| `approach_steps` | `direction`, `nsteps` (`null` = don't know) | z steps of the last approach, entered by hand |
| `labels` | `labels`: list of `id`, `name`, `color`, `emoji` (`""` = none), `hidden` | all labels from now on; new labels are black unless chosen otherwise |
| `annotate` | `tags` (label ids), `radius_nm`, `note` | remark about the current position |
| `crash` | `move_seq`, `radius_nm`, `note` | the tip crashed along the x/y move `move_seq` |
| `on_sample` | `on_sample` | the current position and all later ones are on / off the sample; the edge is assumed halfway along the last move. Approaches made at the current position count as on / off the sample too. A history starts on the sample. |
| `edit` | `target_seq`, `changes` (field name: new value) | corrects event `target_seq`, e.g. `{"nsteps_done": 30}` |
| `delete` | `target_seq` | removes event `target_seq` from the timeline (a wrong remark) |

Example:

```
{"format": "cartographer-history", "version": 4, "created": "2026-10-05T17:51:02+02:00"}
{"seq": 0, "time": "2026-10-05T17:51:02+02:00", "type": "sample", "name": "Au(111) #42", "description": "sputter/anneal 3 cycles"}
{"seq": 1, "time": "2026-10-05T17:51:02+02:00", "type": "labels", "labels": [{"id": "clean", "name": "clean", "color": "#2ca02c", "emoji": "", "hidden": false}, {"id": "flat", "name": "flat", "color": "#17a2b8", "emoji": "", "hidden": false}, {"id": "dirty", "name": "dirty", "color": "#8c564b", "emoji": "", "hidden": false}, {"id": "tip shaped", "name": "tip shaped", "color": "#9467bd", "emoji": "", "hidden": false}]}
{"seq": 2, "time": "2026-10-05T17:51:02+02:00", "type": "session_start", "step_nm": {"x+": 100.0, "x-": 120.0, "y+": 80.0, "y-": 80.0, "z+": 50.0, "z-": 40.0}, "simulated": false}
{"seq": 3, "time": "2026-10-05T17:51:02+02:00", "type": "move", "direction": "x+", "nsteps": 10, "amplitude_V": 190.0, "frequency_Hz": 1000.0}
{"seq": 4, "time": "2026-10-05T17:51:02+02:00", "type": "on_sample", "on_sample": false}
{"seq": 5, "time": "2026-10-05T17:51:02+02:00", "type": "move", "direction": "x-", "nsteps": 10, "amplitude_V": 190.0, "frequency_Hz": 1000.0}
{"seq": 6, "time": "2026-10-05T17:51:02+02:00", "type": "move_stop", "nsteps_done": 5}
{"seq": 7, "time": "2026-10-05T17:51:02+02:00", "type": "approach_start", "on_sample": null}
{"seq": 8, "time": "2026-10-05T17:51:02+02:00", "type": "approach_stop"}
{"seq": 9, "time": "2026-10-05T17:51:02+02:00", "type": "approach_steps", "direction": "z-", "nsteps": null}
{"seq": 10, "time": "2026-10-05T17:51:02+02:00", "type": "crash", "move_seq": 5, "radius_nm": 200.0, "note": "current jumped"}
{"seq": 11, "time": "2026-10-05T17:53:40+02:00", "type": "annotate", "after_seq": 3, "tags": ["clean"], "radius_nm": 500.0, "note": ""}
{"seq": 12, "time": "2026-10-05T17:54:12+02:00", "type": "delete", "target_seq": 10}
{"seq": 13, "time": "2026-10-05T17:55:30+02:00", "type": "labels", "labels": [{"id": "clean", "name": "clean", "color": "#2ca02c", "emoji": "", "hidden": false}, {"id": "flat", "name": "flat", "color": "#17a2b8", "emoji": "", "hidden": true}, {"id": "dirty", "name": "dirty", "color": "#8c564b", "emoji": "", "hidden": false}, {"id": "tip shaped", "name": "tip shaped", "color": "#9467bd", "emoji": "", "hidden": false}, {"id": "step edge", "name": "step edge", "color": "#000000", "emoji": "📐", "hidden": false}]}
{"seq": 14, "time": "2026-10-05T17:56:01+02:00", "type": "edit", "target_seq": 6, "changes": {"nsteps_done": 3}}
{"seq": 15, "time": "2026-10-05T17:56:20+02:00", "type": "edit", "target_seq": 7, "changes": {"on_sample": true}}
```

## Development

Run the tests from this folder: `python -m unittest` (in the `stm-addons` conda environment)
