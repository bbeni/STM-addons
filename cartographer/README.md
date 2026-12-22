# cartographer

Keeps a map of where the STM tip has been on the sample. It records every coarse step, every approach and every remark you make, and draws them on a 2D map.

## Start

```
conda activate stm-addons
python launch.py cartographer               # from the repository root: new sample or open a history
python launch.py cartographer --simulate    # without Nanonis, nothing moves
```

Each sample gets its own history file. You choose where to store it. The suggested name is date, time and sample name, e.g. `20261006_1520_Au_111.jsonl`. Storing and opening start in the newest folder named like `2026-10-03` in `E:/`, or in the current directory if there is none.

On first start, `cartographer/config.toml` is created with default settings. Edit it to set this STM's step lengths for each direction (they become the walker calibration of each new history; a history keeps its own), the folder that holds the dated folders (`data_root`), the default number of steps (20), the default annotation radius (500 nm), the size of the sample area around an approach (500 nm), squares or circles for annotations, and the map colors. Settings missing from an older config file take their default. A value written in an older config file stays, e.g. `radius_nm = 100.0`: delete the line to get the new default.

## For the operator

The map is only correct if cartographer sees every movement.

1. **Move only with the cartographer buttons.** Don't use the motor panel or the auto-approach button in Nanonis. Cartographer can't see those moves, and the map will be wrong from then on.
2. **Stop a move with the cartographer Stop button,** not in Nanonis. **Esc** stops too, even with the controls hidden.
3. **When an approach finishes, enter how many z steps it took, and whether it found the sample or the sample plate.** Nanonis doesn't report the steps. If you don't know them, the surface is assumed to be as high as at the nearest earlier approach. **ignore z** (next to ON / OFF the sample) is ticked at first: then you are not asked at all, every approach counts as "don't know", and as on or off the sample like the approach before. Untick it to be asked. The tick is remembered for the next start, in `cartographer/ui_state.json`. With all heights unknown, the 3D view draws the sample flat, at the tip's height at the approaches.
4. **Whether you are on the sample comes from the approaches.** ON / OFF the sample shows what the last approach found. If it found the plate after all (or the sample), press **Last approach: mark OFF sample** (or ON). The path between an approach on the sample and one off it crosses the edge halfway.
5. **Annotate what you find:** clean, flat, dirty, tip shaped, or a note, along with how far around it applies (radius). **Labels** adds your own labels (name, color, optional emoji) and hides old ones. Hidden labels are no longer offered, but what was annotated with them stays.
6. **If the tip crashed during the last x/y move,** press **Crash**.
7. **To correct an event,** select it in the timeline and press **Edit** (or double-click it). Every parameter can be changed, e.g. the steps of a move or of a stop, a calibration, whether an approach found the sample (click its dot to select it), or a remark. **To remove a wrong remark,** press Delete. **To add a forgotten one,** go to its point in the timeline (arrow keys) and annotate. It is inserted there.
8. **To put in what cartographer did not see,** e.g. an approach or a move made in Nanonis, press **Add**. Choose what (image, arrow, approach stopped, approach steps, move, annotation, crash) and where (after or before the selected event, or at the end), then fill in its values. The window opens a little below the middle of the map, so what you add stays in view. Events added like this can be deleted again. Moves recorded by cartographer can't be deleted, only edited.
9. **To put a picture on the map,** e.g. an STM scan or a photo of the sample, press **Add** and choose *image*, or copy the picture and press **Ctrl+V** (**⌘V** on a Mac) in cartographer. A screenshot, a copied picture file or a dropped file all work. Set its layer (foreground for scans, background for photos), centre, width, height and rotation (also with the dial, whose pointer shows where the top of the picture points); the map shows it as you change them. A new picture is centred on the tip and 100 nm wide in the foreground (200 µm in the background), its height in the picture's proportions. The chain beside width and height keeps the proportions: while it is closed, the height follows the width; open it to set both, and close it again to keep the new proportions. It stays as you left it. Pictures larger than 2048 pixels are scaled down. **Double-click a picture on the map** (the topmost one under the mouse), or use Edit in the timeline, to move, stretch or turn it later, or to replace the picture (it keeps its width).
11. **To calibrate the walker,** tick *calibrations* in the map layers and double-click its symbol at the top right of the map (or Add → *walker calibration*, for a new one from the selected point on). Turn the six knobs, one per direction: a whole turn doubles the step length or halves it, and the box under a knob takes exact numbers. The map follows at once, so you can turn until scan pictures fit together. Every move after a calibration is measured with it, up to the next one; pictures and arrows are placed from the tip, so they follow. Each history starts with one, from the config file (older histories get one from their first session).
10. **To point at something,** press **Add** and choose *arrow*. It points at the middle of the map, upward, black, 8 pixels thick, a sixth of the map wide, without a label; the map shows it as you set where it points, its direction (turn the dial: its pointer points like the arrow), length, color, thickness and label. Double-click its head on the map to change it later.

On the map, the dashed path has an arrow in the middle of each move. Black dots mark finished approaches; an orange ring shows an approach that is running. A faint blue area spreads around the approaches on the sample, a grey one around those on the sample plate, 500 nm around each approach: the 1 µm scan frame. Annotations are squares or circles (switch with **Shapes** in the left panel; with squares, the sample areas are polygons and crashes have square ends) with a symbol per label: a smile (clean, flat), a frown (dirty), a star (tip shaped), the label's emoji, or a dot in its color. A crash is a red star. Zoomed far out, the texts of annotations and crashes get smaller, so they don't pile up.

The window has three parts. The left panel holds the sample and the map layers: drag a layer up or down to draw it above or below the others, and untick it to hide it. The arrow before *background images*, *foreground images*, *sample* and *annotations* opens a slider for how opaque they are; background pictures start at 60 %. Background pictures are at the bottom, scan pictures just above the sample, arrows and calibrations just below the texts. *calibrations* is not ticked at first: ticked, each walker calibration shows as a symbol at the top right of the map and a small ruler where it was made. The map, the 3D view (with the scan pictures lying on the sample; background pictures are left out) and the timeline are in the middle. The controls are on the right. A side panel is open or shut: click the triangle on its divider, drag the divider, or use **View** in the menu bar (Ctrl+1, Ctrl+2). The layer order, the shapes and the panels are remembered for the next start. **Now** in the timeline goes back to the newest event; it is grey when you are already there.

In the timeline, moves in a row in the same direction at the same amplitude and frequency are shown as one line, e.g. `z+ 110 steps [2 moves]`. Open it with the arrow to see each move. The file keeps every move.

The 3D view left of the timeline looks at the tip from the front right, above. The blue plane is fitted through the approaches on the sample and covers the area explored. Each approach is a black dot with a line to the plane, and the dotted line under the tip gives its height above the plane. With three approaches that are not in a line, the tilt of the sample is written at the top. z is stretched so that the relief shows, by the factor shown. Drag to move the view. Shift + drag turns it freely about the point of the sample plane you grabbed (a crosshair marks it). Drag one of the three rings around the x, y, z axes at the bottom left to turn about that axis only. The wheel zooms, and a double-click goes back to the start view. The height above the surface is also shown with the tip position. It is an estimate from coarse steps.

## History file

Everything is stored in one history file (`*.jsonl`). Replaying the file reproduces every earlier state of the map, so you can step back and forth in time and plan the way back to any earlier point.

- The file is UTF-8 text with one JSON object per line. Lines are only ever added, except when an upgrade converts an older file.
- Line 1 is a header holding the format version: `{"format": "cartographer-history", "version": 5, ...}`. Version 2 added `delete` and `after_seq`, version 3 `labels`, version 4 `edit`. Version 5 says whether the sample was found only on `approach_stop`: the `on_sample` events of older versions are gone. Version 6 added `image`, version 7 `arrow`. Version 8 added `calibration`, and places pictures and arrows from the tip (`dx_nm`, `dy_nm`) instead of at `x_nm`, `y_nm`. A file from a newer version is refused.
- An older file is upgraded when it is opened. Whether each approach found the sample is worked out by the rules of its version, and written on its `approach_stop`. The `on_sample` events are taken out, with the deletes and edits that refer to them. An event inserted right after one of them now follows the event before. The result is checked before the file is replaced. For version 8, a calibration is added right after the first session start, with its step lengths, and after any later session start that changed them (a session start no longer counts once there is a calibration). Pictures and arrows get their offset from where the tip was at their place in the timeline; every one is checked to stay where it was. The header lists each upgrade in `upgrades`: `{"from": 4, "to": 8, "time": ..., "removed": [seqs], "calibrations_added": [seqs], "backup": "<name>.jsonl.v4-backup"}`. If events changed, the original is kept next to the file under that backup name.
- Every following line is one event: `seq`, `time` (ISO 8601 date and time with time zone), `type` and its fields. `seq` counts up from 0; after an upgrade that took events out, it skips their numbers, which are never used again.
- Each field name ends in its unit (`radius_nm`, `amplitude_V`). Step counts are plain numbers.
- Annotations name labels by their `id`, which never changes, so renaming or recoloring a label carries over to earlier annotations. The labels at a point of the timeline are those of the last `labels` event before it. A new history writes the defaults right after `sample`. A history without a `labels` event (versions 1 and 2) has the defaults: `clean` `#2ca02c`, `flat` `#17a2b8`, `dirty` `#8c564b`, `tip shaped` `#9467bd`, without emoji.
- The timeline is the events in file order, with three corrections. An event with `after_seq` was added later, by hand, but belongs right after event `after_seq`; `annotate`, `crash`, `move`, `approach_stop`, `approach_steps`, `image`, `arrow` and `calibration` can be added like this. A `delete` removes its target from the timeline; `annotate`, `crash`, `approach_steps`, `image`, `arrow`, `calibration` and anything added by hand can be deleted. An `edit` changes fields of its target, which keeps its place; any event can be edited, but not its `seq`, `time` or `after_seq`. Several edits of one event apply in file order. Deleted and edited lines stay in the file as they were.

| type | fields | meaning |
|---|---|---|
| `sample` | `name`, `description` | which sample; written when the history is created |
| `session_start` | `step_nm` per direction, `simulated` | program started, with the calibration of the config file then (it counts only until the history has a `calibration`); `true` if no hardware was moved |
| `calibration` | `step_nm` per direction | the walker calibration from here on: every step after it is measured with it, up to the next one |
| `move` | `direction` (`x+` … `z-`), `nsteps`, `amplitude_V`, `frequency_Hz` | coarse move along one axis, as commanded |
| `move_stop` | `nsteps_done` | previous move stopped early |
| `approach_start` | | auto approach on |
| `approach_stop` | `on_sample` | auto approach off; whether it found the sample (`false`: the sample plate). The current position and the next ones, until another approach, count as on / off the sample. Without a running approach (added by hand), it is an approach made at the current position. A history starts on the sample. |
| `approach_steps` | `direction`, `nsteps` (`null` = don't know) | z steps of the last approach, entered by hand |
| `labels` | `labels`: list of `id`, `name`, `color`, `emoji` (`""` = none), `hidden` | all labels from now on; new labels are black unless chosen otherwise |
| `annotate` | `tags` (label ids), `radius_nm`, `note` | remark about the current position |
| `crash` | `move_seq`, `radius_nm`, `note` | the tip crashed along the x/y move `move_seq` |
| `image` | `name`, `image` (the picture file in base64), `image_format` (`png` or `jpeg`), `layer` (`foreground` or `background`), `dx_nm`, `dy_nm` (its centre, from where the tip is at this point), `width_nm`, `height_nm`, `rotation_deg` (counterclockwise) | a picture on the map |
| `arrow` | `dx_nm`, `dy_nm` (where it points, from where the tip is at this point), `angle_deg` (direction, counterclockwise from x+: 90 is up), `length_nm`, `color`, `width_px` (thickness on screen), `label` (`""` = none) | an arrow on the map |
| `edit` | `target_seq`, `changes` (field name: new value) | corrects event `target_seq`, e.g. `{"nsteps_done": 30}` or `{"on_sample": false}` |
| `delete` | `target_seq` | removes event `target_seq` from the timeline (a wrong remark) |

Example:

```
{"format": "cartographer-history", "version": 8, "created": "2026-10-05T17:51:02+02:00"}
{"seq": 0, "time": "2026-10-05T17:51:02+02:00", "type": "sample", "name": "Au(111) #42", "description": "sputter/anneal 3 cycles"}
{"seq": 1, "time": "2026-10-05T17:51:02+02:00", "type": "labels", "labels": [{"id": "clean", "name": "clean", "color": "#2ca02c", "emoji": "", "hidden": false}, {"id": "flat", "name": "flat", "color": "#17a2b8", "emoji": "", "hidden": false}, {"id": "dirty", "name": "dirty", "color": "#8c564b", "emoji": "", "hidden": false}, {"id": "tip shaped", "name": "tip shaped", "color": "#9467bd", "emoji": "", "hidden": false}]}
{"seq": 2, "time": "2026-10-05T17:51:02+02:00", "type": "session_start", "step_nm": {"x+": 100.0, "x-": 120.0, "y+": 80.0, "y-": 80.0, "z+": 50.0, "z-": 40.0}, "simulated": false}
{"seq": 3, "time": "2026-10-05T17:51:10+02:00", "type": "approach_start"}
{"seq": 4, "time": "2026-10-05T17:52:30+02:00", "type": "approach_stop", "on_sample": true}
{"seq": 5, "time": "2026-10-05T17:52:41+02:00", "type": "approach_steps", "direction": "z-", "nsteps": 120}
{"seq": 6, "time": "2026-10-05T17:53:02+02:00", "type": "move", "direction": "z+", "nsteps": 50, "amplitude_V": 190.0, "frequency_Hz": 1000.0}
{"seq": 7, "time": "2026-10-05T17:53:05+02:00", "type": "move", "direction": "x+", "nsteps": 10, "amplitude_V": 190.0, "frequency_Hz": 1000.0}
{"seq": 8, "time": "2026-10-05T17:53:09+02:00", "type": "move", "direction": "x-", "nsteps": 10, "amplitude_V": 190.0, "frequency_Hz": 1000.0}
{"seq": 9, "time": "2026-10-05T17:53:09+02:00", "type": "move_stop", "nsteps_done": 5}
{"seq": 10, "time": "2026-10-05T17:53:20+02:00", "type": "approach_start"}
{"seq": 11, "time": "2026-10-05T17:54:31+02:00", "type": "approach_stop", "on_sample": true}
{"seq": 12, "time": "2026-10-05T17:54:40+02:00", "type": "approach_steps", "direction": "z-", "nsteps": null}
{"seq": 13, "time": "2026-10-05T17:54:51+02:00", "type": "crash", "move_seq": 8, "radius_nm": 200.0, "note": "current jumped"}
{"seq": 14, "time": "2026-10-05T17:55:40+02:00", "type": "annotate", "after_seq": 7, "tags": ["clean"], "radius_nm": 500.0, "note": ""}
{"seq": 15, "time": "2026-10-05T17:56:12+02:00", "type": "delete", "target_seq": 13}
{"seq": 16, "time": "2026-10-05T17:57:01+02:00", "type": "edit", "target_seq": 9, "changes": {"nsteps_done": 3}}
{"seq": 17, "time": "2026-10-05T17:57:20+02:00", "type": "edit", "target_seq": 11, "changes": {"on_sample": false}}
{"seq": 18, "time": "2026-10-05T17:58:02+02:00", "type": "approach_stop", "after_seq": 7, "on_sample": true}
{"seq": 19, "time": "2026-10-05T17:58:30+02:00", "type": "calibration", "after_seq": 2, "step_nm": {"x+": 100.0, "x-": 120.0, "y+": 80.0, "y-": 80.0, "z+": 50.0, "z-": 40.0}}
{"seq": 20, "time": "2026-10-05T17:59:10+02:00", "type": "arrow", "dx_nm": 0.0, "dy_nm": 200.0, "angle_deg": 270.0, "length_nm": 300.0, "color": "#000000", "width_px": 8.0, "label": "step edge"}
```

## Development

Run the tests from this folder: `python -m unittest` (in the `stm-addons` conda environment)
