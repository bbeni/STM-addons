import json
import tempfile
import tomllib
import unittest
from pathlib import Path

import numpy as np

from config import DEFAULT_CONFIG, load_config
from history import (
    DEFAULT_LABELS, FORMAT_VERSION, Annotate, ApproachStart, ApproachSteps, ApproachStop, Crash,
    Arrow, Delete, Edit, HistoryError, HistoryFile, Image, Label, Labels, Move, MoveStop, Sample,
    SessionStart, default_labels, read_history,
)
from timeline import (
    Approach, Timeline, arrange, bundle_steps, bundles, label_lookup, path_to, replay, surface_fit,
)

STEP_NM = {"x+": 100.0, "x-": 120.0, "y+": 80.0, "y-": 80.0, "z+": 50.0, "z-": 40.0}


def move(direction, nsteps):
    return Move(direction=direction, nsteps=nsteps, amplitude_V=190.0, frequency_Hz=1000.0)


def example_events():
    """A short session: walk off the sample and back on, approach, find dirt, crash."""
    return [
        SessionStart(step_nm=STEP_NM),                      # 0: starts on sample
        move("x+", 10),                                     # 1: x = 1000
        ApproachStop(on_sample=False),                      # 2: an approach here found the plate
        move("y+", 5),                                      # 3: y = 400
        ApproachStart(),                                    # 4
        ApproachStop(on_sample=False),                      # 5
        ApproachSteps(direction="z-", nsteps=100),          # 6: z = -4000
        Annotate(tags=["dirty"], radius_nm=100.0),          # 7
        move("z+", 20),                                     # 8: z = -3000
        move("x-", 10),                                     # 9: x = 1000 - 1200 = -200
        MoveStop(nsteps_done=5),                            # 10: x = 1000 - 600 = 400
        Crash(move_seq=9, radius_nm=200.0, note="current jumped"),  # 11
    ]


class TempDirTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "history.jsonl"

    def tearDown(self):
        self.tmp.cleanup()


class FileFormatTest(TempDirTest):
    def test_round_trip(self):
        history = HistoryFile(self.path)
        for event in example_events():
            history.append(event)
        self.assertEqual(read_history(self.path), history.events)

    def test_header_and_readable_lines(self):
        HistoryFile(self.path).append(move("x+", 10))
        header, line = self.path.read_text().splitlines()
        self.assertEqual(json.loads(header)["version"], FORMAT_VERSION)
        self.assertEqual(list(json.loads(line))[:3], ["seq", "time", "type"])

    def test_reopen_continues_numbering(self):
        HistoryFile(self.path).append(SessionStart(step_nm=STEP_NM))
        event = HistoryFile(self.path).append(move("x+", 1))
        self.assertEqual(event.seq, 1)

    def test_rejects_newer_version(self):
        newer = FORMAT_VERSION + 1
        self.path.write_text(json.dumps({"format": "cartographer-history", "version": newer}) + "\n")
        with self.assertRaisesRegex(HistoryError, f"version {newer}"):
            read_history(self.path)

    def test_reads_version_1(self):
        self.path.write_text(
            json.dumps({"format": "cartographer-history", "version": 1}) + "\n"
            + '{"seq": 0, "time": "2026-10-05T17:51:02+02:00", "type": "sample", "name": "Au(111)", "description": ""}\n')
        self.assertEqual(HistoryFile(self.path).events[0].name, "Au(111)")

    def test_after_seq_written_only_when_set(self):
        history = HistoryFile(self.path)
        history.append(Annotate(tags=["dirty"], radius_nm=1.0))
        history.append(Annotate(tags=["clean"], radius_nm=1.0, after_seq=0))
        _, plain, inserted = self.path.read_text().splitlines()
        self.assertNotIn("after_seq", json.loads(plain))
        self.assertEqual(list(json.loads(inserted))[:4], ["seq", "time", "type", "after_seq"])
        self.assertEqual(read_history(self.path), history.events)

    def test_rejects_invalid_move(self):
        with self.assertRaises(ValueError):
            move("xy", 10)


V2_EVENTS = (
    '{"seq": 0, "time": "2026-10-06T18:12:03+02:00", "type": "sample", "name": "Au(111)", "description": ""}\n'
    '{"seq": 1, "time": "2026-10-06T18:12:10+02:00", "type": "session_start", "step_nm": '
    '{"x+": 1.0, "x-": 1.0, "y+": 1.0, "y-": 1.0, "z+": 1.0, "z-": 1.0}, "simulated": true}\n'
    '{"seq": 2, "time": "2026-10-06T18:13:00+02:00", "type": "annotate", "tags": ["dirty"], '
    '"radius_nm": 100.0, "note": "größer"}\n'
)


class UpgradeTest(TempDirTest):
    """Intent (2026-12-21): "automatically migrate older versions of jsonl files
    seamlessly and keep a file version"."""

    def write(self, version, events=V2_EVENTS):
        header = {"format": "cartographer-history", "version": version, "created": "2026-10-06T18:12:10+02:00"}
        self.path.write_text(json.dumps(header) + "\n" + events, encoding="utf-8")

    def test_opening_upgrades_keeping_every_event(self):
        """The events stay as they were; version 8 adds a calibration after the
        first session start."""
        self.write(2)
        HistoryFile(self.path)
        header, *events = self.path.read_text(encoding="utf-8").splitlines(keepends=True)
        header = json.loads(header)
        self.assertEqual(header["version"], FORMAT_VERSION)
        self.assertEqual(header["created"], "2026-10-06T18:12:10+02:00")
        self.assertEqual([(u["from"], u["to"]) for u in header["upgrades"]], [(2, FORMAT_VERSION)])
        self.assertEqual("".join(events[:-1]), V2_EVENTS)
        calibration = json.loads(events[-1])
        self.assertEqual((calibration["type"], calibration["seq"], calibration["after_seq"]), ("calibration", 3, 1))
        self.assertEqual(calibration["step_nm"]["x+"], 1.0)

    def test_version_3_upgrades(self):
        self.write(3)
        HistoryFile(self.path)
        header = json.loads(self.path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual((header["version"], header["upgrades"][0]["from"]), (FORMAT_VERSION, 3))

    def old_file(self, version, *lines):
        step = '{"x+": 100.0, "x-": 100.0, "y+": 100.0, "y-": 100.0, "z+": 100.0, "z-": 100.0}'
        head = ['{"seq": 0, "time": "t", "type": "sample", "name": "Au(111)", "description": ""}',
                '{"seq": 1, "time": "t", "type": "session_start", "step_nm": %s, "simulated": true}' % step]
        self.write(version, "\n".join(head + list(lines)) + "\n")

    def test_old_approaches_keep_their_sample_flag(self):
        """Intent (2026-12-21): the migration "goes through old files history and
        selects the appropriate flag, and [...] removes the events that say when
        left sample". An approach, "left the sample" pressed after it and deleted
        again, one added later before the next approach, a remark inserted right
        after that one."""
        self.old_file(
            3,
            '{"seq": 2, "time": "t", "type": "move", "direction": "x+", "nsteps": 10, "amplitude_V": 1.0, "frequency_Hz": 1.0}',
            '{"seq": 3, "time": "t", "type": "approach_start"}',
            '{"seq": 4, "time": "t", "type": "approach_stop"}',
            '{"seq": 5, "time": "t", "type": "approach_steps", "direction": "z-", "nsteps": null}',
            '{"seq": 6, "time": "t", "type": "on_sample", "on_sample": false}',
            '{"seq": 7, "time": "t", "type": "move", "direction": "y+", "nsteps": 5, "amplitude_V": 1.0, "frequency_Hz": 1.0}',
            '{"seq": 8, "time": "t", "type": "approach_start"}',
            '{"seq": 9, "time": "t", "type": "approach_stop"}',
            '{"seq": 10, "time": "t", "type": "approach_steps", "direction": "z-", "nsteps": 50}',
            '{"seq": 11, "time": "t", "type": "delete", "target_seq": 6}',
            '{"seq": 12, "time": "t", "type": "on_sample", "after_seq": 7, "on_sample": false}',
            '{"seq": 13, "time": "t", "type": "annotate", "after_seq": 12, "tags": ["dirty"], "radius_nm": 1.0, "note": ""}',
        )
        history = HistoryFile(self.path)
        lines = [json.loads(line) for line in self.path.read_text().splitlines()]
        self.assertEqual(lines[0]["upgrades"][0]["removed"], [6, 11, 12])
        self.assertNotIn("on_sample", [line.get("type") for line in lines])
        self.assertEqual({line["seq"]: line["on_sample"] for line in lines if line.get("type") == "approach_stop"},
                         {4: True, 9: False})
        self.assertEqual([e.seq for e in arrange(history.events)], [0, 1, 14, 2, 3, 4, 5, 7, 13, 8, 9, 10])
        annotation = next(e for e in history.events if e.seq == 13)
        self.assertEqual(annotation.after_seq, 7)  # followed the event before the one taken out

        backup = self.path.with_name(self.path.name + ".v3-backup")
        self.assertEqual(lines[0]["upgrades"][0]["backup"], backup.name)
        self.assertEqual(len(backup.read_text().splitlines()), 15)  # the original, as it was

        state = replay(arrange(history.events))
        self.assertEqual([a.on_sample for a in state.approaches], [True, False])
        history.append(Edit(target_seq=4, changes={"on_sample": False}))  # the first one was on the plate
        self.assertEqual([a.on_sample for a in replay(arrange(read_history(self.path))).approaches], [False, False])

    def test_version_4_approach_set_alone(self):
        """An approach set alone (version 4), also by an edit, keeps that flag."""
        self.old_file(
            4,
            '{"seq": 2, "time": "t", "type": "approach_start", "on_sample": false}',
            '{"seq": 3, "time": "t", "type": "approach_stop"}',
            '{"seq": 4, "time": "t", "type": "move", "direction": "x+", "nsteps": 10, "amplitude_V": 1.0, "frequency_Hz": 1.0}',
            '{"seq": 5, "time": "t", "type": "approach_start", "on_sample": null}',
            '{"seq": 6, "time": "t", "type": "approach_stop"}',
            '{"seq": 7, "time": "t", "type": "on_sample", "on_sample": false}',
            '{"seq": 8, "time": "t", "type": "edit", "target_seq": 5, "changes": {"on_sample": true}}',
        )
        history = HistoryFile(self.path)
        self.assertEqual([(e.seq, e.on_sample) for e in history.events if isinstance(e, ApproachStop)],
                         [(3, False), (6, True)])
        self.assertEqual([e.seq for e in history.events], [0, 1, 2, 3, 4, 5, 6, 9])  # 9: the calibration

    def test_upgrade_without_changes_keeps_no_backup(self):
        self.write(2, '{"seq": 0, "time": "t", "type": "sample", "name": "Au(111)", "description": ""}\n')
        HistoryFile(self.path)
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [self.path])

    def test_reanchors_as_the_timeline_was_then(self):
        """Inserted after an on_sample whose neighbour before it was deleted later."""
        self.old_file(
            3,
            '{"seq": 2, "time": "t", "type": "approach_start"}',
            '{"seq": 3, "time": "t", "type": "approach_stop"}',
            '{"seq": 4, "time": "t", "type": "approach_steps", "direction": "z-", "nsteps": 3}',
            '{"seq": 5, "time": "t", "type": "on_sample", "on_sample": false}',
            '{"seq": 6, "time": "t", "type": "annotate", "after_seq": 5, "tags": [], "radius_nm": 1.0, "note": "a"}',
            '{"seq": 7, "time": "t", "type": "annotate", "after_seq": 4, "tags": [], "radius_nm": 1.0, "note": "b"}',
            '{"seq": 8, "time": "t", "type": "delete", "target_seq": 4}',
        )
        history = HistoryFile(self.path)
        self.assertEqual([e.seq for e in arrange(history.events)], [0, 1, 9, 2, 3, 7, 6])

    def test_seqs_continue_after_a_gap(self):
        self.old_file(3, '{"seq": 2, "time": "t", "type": "on_sample", "on_sample": false}')
        history = HistoryFile(self.path)  # 2 goes, the calibration added is 3
        self.assertEqual(history.append(move("x+", 1)).seq, 4)
        self.assertEqual([e.seq for e in read_history(self.path)], [0, 1, 3, 4])

    def test_version_5_keeps_its_events(self):
        self.old_file(5, '{"seq": 2, "time": "t", "type": "approach_stop", "on_sample": false}')
        before = self.path.read_text().splitlines()
        HistoryFile(self.path)
        after = self.path.read_text().splitlines()
        self.assertEqual(after[1:-1], before[1:])
        note = json.loads(after[0])["upgrades"][0]
        self.assertEqual((note["from"], note["calibrations_added"]), (5, [3]))

    def test_version_7_pictures_and_arrows_go_relative(self):
        """Intent (2026-12-22): pictures and arrows take "a position relative to the
        last tip position so it updates with the calibration". Converted, they stay
        where they were; a second session with another calibration gets its own."""
        from history import Calibration
        image = ('{"seq": 4, "time": "t", "type": "image", "name": "a", "image": "%s", "image_format": "png", '
                 '"layer": "foreground", "x_nm": 1200.0, "y_nm": 50.0, "width_nm": 100.0, "height_nm": 100.0, '
                 '"rotation_deg": 0.0}' % self.picture())
        self.old_file(
            7,
            '{"seq": 2, "time": "t", "type": "move", "direction": "x+", "nsteps": 10, "amplitude_V": 1.0, "frequency_Hz": 1.0}',
            '{"seq": 3, "time": "t", "type": "session_start", "step_nm": {"x+": 50.0, "x-": 50.0, "y+": 50.0, "y-": 50.0, "z+": 50.0, "z-": 50.0}, "simulated": true}',
            image,
            '{"seq": 5, "time": "t", "type": "move", "direction": "x+", "nsteps": 10, "amplitude_V": 1.0, "frequency_Hz": 1.0}',
            '{"seq": 6, "time": "t", "type": "arrow", "after_seq": 2, "x_nm": 900.0, "y_nm": 0.0, "angle_deg": 90.0, '
            '"length_nm": 300.0, "color": "#000000", "width_px": 8.0, "label": ""}',
            '{"seq": 7, "time": "t", "type": "edit", "target_seq": 4, "changes": {"x_nm": 1300.0}}',
        )
        history = HistoryFile(self.path)
        calibrations = [e for e in history.events if isinstance(e, Calibration)]
        self.assertEqual([(c.after_seq, c.step_nm["x+"]) for c in calibrations], [(1, 100.0), (3, 50.0)])
        state = replay(arrange(history.events))
        self.assertEqual(state.xy_nm, (1500.0, 0.0))  # 10 steps of 100 nm, then 10 of 50 nm
        image, = state.images
        arrow, = state.arrows
        self.assertEqual((image.x_nm, image.y_nm, image.dx_nm), (1300.0, 50.0, 300.0))  # edited, from x = 1000
        self.assertEqual((arrow.x_nm, arrow.dx_nm), (900.0, -100.0))

    def picture(self):
        from pictures import from_file
        return from_file(picture_file(self.tmp.name, "p.png", 4, 4))[1]

    def test_upgrade_refused_if_anything_moved(self):
        import migration
        events = [{"seq": 0, "time": "t", "type": "session_start",
                   "step_nm": {d: 1.0 for d in ("x+", "x-", "y+", "y-", "z+", "z-")}, "simulated": True},
                  {"seq": 1, "time": "t", "type": "arrow", "x_nm": 5.0, "y_nm": 0.0, "angle_deg": 90.0,
                   "length_nm": 1.0, "color": "#000000", "width_px": 1.0, "label": ""}]
        moved = [events[0], {**events[1], "x_nm": 6.0}]
        converted, _ = migration.place_relative(moved, 2)
        with self.assertRaisesRegex(HistoryError, "move on the map"):
            migration.check_places(events, converted)

    def test_version_1_upgrades_and_continues(self):
        self.write(1)
        history = HistoryFile(self.path)
        history.append(move("x+", 3))
        self.assertEqual(len(read_history(self.path)), 5)  # with the calibration added
        self.assertEqual(json.loads(self.path.read_text().splitlines()[0])["upgrades"][0]["from"], 1)

    def test_old_files_have_the_default_labels(self):
        self.write(2)
        state = replay(arrange(HistoryFile(self.path).events))
        self.assertEqual(state.labels, list(DEFAULT_LABELS))
        self.assertEqual(label_lookup(state)("dirty").color, "#8c564b")

    def test_reading_alone_changes_nothing(self):
        self.write(2)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(HistoryError, "upgrades it"):
            read_history(self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_current_version_is_not_rewritten(self):
        HistoryFile(self.path).append(move("x+", 3))
        before = self.path.read_bytes()
        HistoryFile(self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_broken_file_is_left_alone(self):
        self.write(2, V2_EVENTS + '{"seq": 3, "type": "teleport"}\n')
        before = self.path.read_bytes()
        with self.assertRaises(HistoryError):
            HistoryFile(self.path)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [self.path])


class ReadmeTest(TempDirTest):
    def test_example_is_a_valid_history(self):
        readme = (Path(__file__).parent / "README.md").read_text(encoding="utf-8")
        example = readme.split("Example:\n\n```\n")[1].split("```")[0]
        self.path.write_text(example, encoding="utf-8")
        self.assertEqual(json.loads(example.splitlines()[0])["version"], FORMAT_VERSION)
        state = replay(arrange(read_history(self.path)))
        self.assertEqual(state.marks[0].tags, ["clean"])
        self.assertEqual([(a.seq, a.on_sample) for a in state.approaches], [(3, True), (18, True), (10, False)])
        self.assertEqual(state.crashes, [])
        arrow, = state.arrows  # 200 nm above where the tip ended: x+ 10 steps, x- 3 steps
        self.assertEqual((arrow.x_nm, arrow.y_nm, arrow.label), (1000.0 - 360.0, 200.0, "step edge"))


class LabelsTest(TempDirTest):
    def test_round_trip(self):
        history = HistoryFile(self.path)
        labels = default_labels() + [Label("step edge", "step edge", emoji="📐")]
        labels[2].hidden = True
        history.append(Labels(labels=labels))
        self.assertEqual(read_history(self.path), history.events)
        self.assertIn('"emoji": "📐"', self.path.read_text(encoding="utf-8"))

    def test_new_label_is_black(self):
        self.assertEqual(Label("x", "x").color, "#000000")

    def test_ids_must_be_unique(self):
        with self.assertRaisesRegex(ValueError, "unique"):
            Labels(labels=[Label("a", "a"), Label("a", "b")])

    def test_unknown_label_field_is_rejected(self):
        self.path.write_text(json.dumps({"format": "cartographer-history", "version": FORMAT_VERSION}) + "\n"
                             + json.dumps({"seq": 0, "time": "t", "type": "labels",
                                           "labels": [{"id": "a", "name": "a", "size": 3}]}) + "\n")
        with self.assertRaisesRegex(HistoryError, ":2:"):
            read_history(self.path)

    def test_looking_back_shows_the_labels_of_then(self):
        renamed = default_labels()
        renamed[2].name = "contaminated"
        events = [Labels(labels=default_labels()), SessionStart(step_nm=STEP_NM),
                  Annotate(tags=["dirty"], radius_nm=1.0), Labels(labels=renamed)]
        for seq, event in enumerate(events):
            event.seq = seq
        timeline = Timeline(events)
        self.assertEqual(label_lookup(timeline.state)("dirty").name, "contaminated")
        timeline.go_to(3)
        self.assertEqual(label_lookup(timeline.state)("dirty").name, "dirty")
        self.assertEqual(timeline.state.marks[0].tags, ["dirty"])

    def test_undefined_tag_still_shows(self):
        label = label_lookup(replay([]))("typo")
        self.assertEqual((label.name, label.color), ("typo", "#000000"))


class BundleTest(unittest.TestCase):
    """Intent (2026-12-21): z+ 100 then z+ 10 at the same voltage and frequency show as z+ 110."""

    def groups(self, events):
        return [list(group) for group in bundles(events)]

    def test_similar_moves_are_bundled(self):
        events = [move("z+", 100), move("z+", 10), ApproachStart()]
        self.assertEqual(self.groups(events), [[0, 1], [2]])
        self.assertEqual(bundle_steps(events[:2]), 110)

    def test_other_voltage_or_direction_is_not_bundled(self):
        louder = move("z+", 10)
        louder.amplitude_V = 250.0
        self.assertEqual(self.groups([move("z+", 100), louder, move("z-", 5)]), [[0], [1], [2]])

    def test_stopped_moves_count_their_steps_done(self):
        events = [move("x+", 100), MoveStop(nsteps_done=40), move("x+", 100), move("y+", 1)]
        self.assertEqual(self.groups(events), [[0, 1, 2], [3]])
        self.assertEqual(bundle_steps(events[:3]), 140)

    def test_single_move_is_not_a_bundle(self):
        self.assertEqual(self.groups([move("x+", 100), MoveStop(nsteps_done=40), Annotate(tags=[], radius_nm=1)]),
                         [[0], [1], [2]])

    def test_a_remark_between_ends_the_bundle(self):
        events = [move("z+", 1), move("z+", 1), Annotate(tags=[], radius_nm=1, note="n"), move("z+", 1)]
        self.assertEqual(self.groups(events), [[0, 1], [2], [3]])


class SurfaceTest(unittest.TestCase):
    def approach(self, x_nm, y_nm, z_nm, **kwargs):
        return Approach(0, x_nm, y_nm, kwargs.pop("on_sample", True), done=True, z_nm=z_nm, **kwargs)

    def test_tilted_plane(self):
        # z = 0.01 x - 0.02 y + 5
        surface = surface_fit([self.approach(x, y, 0.01 * x - 0.02 * y + 5)
                               for x, y in ((0, 0), (1000, 0), (0, 1000), (1000, 1000))])
        self.assertAlmostEqual(surface.slope_x, 0.01)
        self.assertAlmostEqual(surface.slope_y, -0.02)
        self.assertAlmostEqual(surface.z_nm(500, 500), 0.01 * 500 - 0.02 * 500 + 5)
        self.assertTrue(surface.tilt_known)

    def test_one_approach_is_flat(self):
        surface = surface_fit([self.approach(300, 400, -4000)])
        self.assertEqual(surface.z_nm(10**6, -10**6), -4000)
        self.assertFalse(surface.tilt_known)

    def test_approaches_on_a_line_tilt_only_along_it(self):
        surface = surface_fit([self.approach(0, 0, 0), self.approach(1000, 0, 10)])
        self.assertAlmostEqual(surface.slope_x, 0.01)
        self.assertAlmostEqual(surface.slope_y, 0)
        self.assertFalse(surface.tilt_known)

    def test_only_counted_approaches_on_the_sample(self):
        self.assertIsNone(surface_fit([self.approach(0, 0, 5, on_sample=False),
                                       self.approach(0, 0, 5, z_assumed=True),
                                       self.approach(0, 0, None)]))


class EditTest(TempDirTest):
    """Intent (2026-12-21): select an event, press edit, and update all its parameters."""

    def setUp(self):
        super().setUp()
        self.events = example_events()
        for seq, event in enumerate(self.events):
            event.seq = seq

    def add(self, event):
        event.seq = len(self.events)
        self.events.append(event)

    def test_edit_changes_the_event_in_place(self):
        self.add(Edit(target_seq=10, changes={"nsteps_done": 10}))  # the stop was estimated wrong
        timeline = arrange(self.events)
        self.assertEqual([e.seq for e in timeline], list(range(12)))
        self.assertEqual(timeline[10].nsteps_done, 10)
        self.assertEqual(replay(timeline).xy_nm, (1000 - 1200, 400))
        self.assertEqual(self.events[10].nsteps_done, 5)  # what was recorded stays

    def test_edits_apply_in_order(self):
        self.add(Edit(target_seq=1, changes={"nsteps": 20}))
        self.add(Edit(target_seq=1, changes={"direction": "y+"}))
        move = arrange(self.events)[1]
        self.assertEqual((move.direction, move.nsteps), ("y+", 20))

    def test_calibration_can_be_edited(self):
        step_nm = dict(STEP_NM, **{"x+": 50.0})
        self.add(Edit(target_seq=0, changes={"step_nm": step_nm}))
        self.assertEqual(replay(arrange(self.events)).visits[1].x_nm, 500)

    def test_when_and_where_cannot_be_edited(self):
        self.add(Edit(target_seq=7, changes={"seq": 3}))
        with self.assertRaisesRegex(ValueError, "no field"):
            arrange(self.events)

    def test_unknown_field_is_rejected(self):
        self.add(Edit(target_seq=7, changes={"colour": "red"}))
        with self.assertRaisesRegex(ValueError, "no field"):
            arrange(self.events)

    def test_new_values_are_checked(self):
        self.add(Edit(target_seq=1, changes={"direction": "xy"}))
        with self.assertRaises(ValueError):
            arrange(self.events)

    def test_deleted_event_cannot_be_edited(self):
        self.add(Delete(target_seq=7))
        self.add(Edit(target_seq=7, changes={"note": "x"}))
        with self.assertRaisesRegex(ValueError, "not in the timeline"):
            arrange(self.events)

    def test_edited_remark_can_be_deleted(self):
        self.add(Edit(target_seq=7, changes={"radius_nm": 5.0}))
        self.add(Delete(target_seq=7))
        self.assertEqual(replay(arrange(self.events)).marks, [])

    def test_round_trip(self):
        history = HistoryFile(self.path)
        for event in example_events():
            history.append(event)
        history.append(Edit(target_seq=6, changes={"nsteps": None}))
        self.assertEqual(read_history(self.path), history.events)
        self.assertEqual(arrange(read_history(self.path))[6].nsteps, None)

    def test_labels_can_be_edited(self):
        labels = default_labels()
        labels[0].color = "#000000"
        self.events.insert(0, Labels(labels=default_labels(), seq=len(self.events)))
        self.add(Edit(target_seq=self.events[0].seq, changes={"labels": [vars(label) for label in labels]}))
        self.assertEqual(replay(arrange(self.events)).labels[0].color, "#000000")


class ApproachOnSampleTest(unittest.TestCase):
    """Intent (2026-12-21): "we just want to use the flag on approach stopped"."""

    def replay(self, events):
        for seq, event in enumerate(events):
            event.seq = seq
        return replay(arrange(events))

    def test_the_stop_says_where_it_was(self):
        state = self.replay([SessionStart(step_nm=STEP_NM), ApproachStart(), ApproachStop(on_sample=False),
                             move("x+", 10), ApproachStart(), ApproachStop(on_sample=True)])
        self.assertEqual([a.on_sample for a in state.approaches], [False, True])
        self.assertEqual([v.on_sample for v in state.visits], [False, True])  # halfway between: the edge
        self.assertTrue(state.on_sample)

    def test_the_path_follows_the_last_approach(self):
        state = self.replay([SessionStart(step_nm=STEP_NM), move("x+", 10), ApproachStart(),
                             ApproachStop(on_sample=False), move("y+", 5), move("x-", 5)])
        self.assertEqual([v.on_sample for v in state.visits], [True, False, False, False])
        self.assertFalse(state.on_sample)

    def test_the_tip_height_at_a_stop_is_kept(self):
        """The 3D view draws the sample there when no height is known (ignore z)."""
        state = self.replay([SessionStart(step_nm=STEP_NM), move("z+", 3), ApproachStart(), ApproachStop(on_sample=True),
                             ApproachSteps(direction="z-", nsteps=None)])
        approach, = state.approaches
        self.assertEqual((approach.tip_z_nm, approach.z_nm), (150.0, None))

    def test_running_approach_is_as_the_one_before(self):
        events = [SessionStart(step_nm=STEP_NM), ApproachStart(), ApproachStop(on_sample=False), ApproachStart()]
        running = self.replay(events).approaches[-1]
        self.assertFalse(running.done or running.on_sample)

    def test_editing_one_approach_changes_only_it(self):
        events = [SessionStart(step_nm=STEP_NM), ApproachStart(), ApproachStop(on_sample=True),
                  ApproachSteps(direction="z-", nsteps=100), move("x+", 10), ApproachStart(),
                  ApproachStop(on_sample=True)]
        self.assertIsNotNone(surface_fit(self.replay(list(events)).approaches))
        events.append(Edit(target_seq=2, changes={"on_sample": False}))
        state = self.replay(events)
        self.assertEqual([a.on_sample for a in state.approaches], [False, True])
        self.assertIsNone(surface_fit(state.approaches))  # the only counted one is out

    def test_stop_added_by_hand_is_an_approach(self):
        """Intent (2026-12-21): "add event feature to manually modify timeline"."""
        events = [SessionStart(step_nm=STEP_NM), move("x+", 10), move("y+", 5)]
        events.append(ApproachStop(on_sample=False, after_seq=1))
        state = self.replay(events)
        approach, = state.approaches
        self.assertEqual((approach.x_nm, approach.y_nm, approach.done, approach.on_sample), (1000, 0, True, False))
        self.assertEqual([v.on_sample for v in state.visits], [True, False, False])


def picture_file(folder, name, width_px, height_px):
    from PyQt5.QtGui import QColor, QImage
    image = QImage(width_px, height_px, QImage.Format_RGB32)
    image.fill(QColor("#4060a0"))
    path = Path(folder) / name
    image.save(str(path))
    return path


class ImageTest(TempDirTest):
    """Intent (2026-12-22): pictures that can be positioned, stretched and
    rotated, in a foreground or a background layer, kept in the history."""

    def image(self, **changes):
        from pictures import from_file
        name, data, image_format = from_file(picture_file(self.tmp.name, "scan.png", 16, 16))
        values = dict(name=name, image=data, image_format=image_format, layer="foreground",
                      dx_nm=100.0, dy_nm=-50.0, width_nm=100.0, height_nm=100.0, rotation_deg=30.0)
        return Image(**dict(values, **changes))

    def test_round_trip(self):
        history = HistoryFile(self.path)
        history.append(self.image())
        self.assertEqual(read_history(self.path), history.events)

    def test_checked(self):
        for changes in ({"layer": "middle"}, {"image": ""}, {"width_nm": 0.0}):
            with self.assertRaises(ValueError):
                self.image(**changes)

    def test_in_the_state_and_editable(self):
        events = [SessionStart(step_nm=STEP_NM, seq=0), move("x+", 10), self.image(seq=2)]
        events[1].seq = 1
        self.assertEqual(replay(events).images[0].x_nm, 1000.0 + 100.0)  # from the tip
        events.append(Edit(target_seq=2, changes={"dx_nm": 300.0, "rotation_deg": -10.0}, seq=3))
        image, = replay(arrange(events)).images
        self.assertEqual((image.x_nm, image.rotation_deg), (1300.0, -10.0))
        events.append(Delete(target_seq=2, seq=4))
        self.assertEqual(replay(arrange(events)).images, [])

    def test_added_by_hand_in_the_past(self):
        events = [SessionStart(step_nm=STEP_NM, seq=0), move("x+", 10), self.image(after_seq=0, seq=2)]
        events[1].seq = 1
        self.assertEqual([e.seq for e in arrange(events)], [0, 2, 1])

    def test_pictures_kept_or_made_smaller(self):
        from pictures import MAX_SIDE_px, from_file
        self.assertEqual(from_file(picture_file(self.tmp.name, "a.jpg", 20, 10))[2], "jpeg")
        name, data, image_format = from_file(picture_file(self.tmp.name, "wide.png", 3 * MAX_SIDE_px, 10))
        self.assertEqual(image_format, "png")
        import base64
        from PyQt5.QtGui import QImage
        self.assertEqual(QImage.fromData(base64.b64decode(data)).width(), MAX_SIDE_px)
        not_a_picture = Path(self.tmp.name) / "notes.txt"
        not_a_picture.write_text("hello")
        with self.assertRaisesRegex(ValueError, "not a picture"):
            from_file(not_a_picture)


class CalibrationTest(unittest.TestCase):
    """Intent (2026-12-22): "after a calibration every walk distance is known, so
    events after it that involve steps from stepper motors scale accordingly"."""

    def replay(self, *events):
        for seq, event in enumerate(events):
            event.seq = seq
        return replay(arrange(list(events)))

    def test_moves_after_it_use_it(self):
        from history import Calibration
        state = self.replay(SessionStart(step_nm=STEP_NM), move("x+", 10),
                            Calibration(step_nm=dict(STEP_NM, **{"x+": 10.0})), move("x+", 10))
        self.assertEqual(state.x_nm, 1000 + 100)
        self.assertEqual(state.calibrations[0].x_nm, 1000)  # where the tip was

    def test_a_later_session_does_not_undo_it(self):
        from history import Calibration
        state = self.replay(SessionStart(step_nm=STEP_NM), Calibration(step_nm=dict(STEP_NM, **{"x+": 10.0})),
                            SessionStart(step_nm=STEP_NM), move("x+", 10))
        self.assertEqual(state.x_nm, 100)

    def test_pictures_follow_the_tip(self):
        from history import Calibration
        image = ImageTest.image(self_image_test())
        image.dx_nm = 0.0
        events = [SessionStart(step_nm=STEP_NM), Calibration(step_nm=STEP_NM), move("x+", 10), image]
        self.assertEqual(self.replay(*events).images[0].x_nm, 1000)
        events.append(Edit(target_seq=1, changes={"step_nm": dict(STEP_NM, **{"x+": 50.0})}))
        self.assertEqual(self.replay(*events).images[0].x_nm, 500)

    def test_checked(self):
        from history import Calibration
        with self.assertRaises(ValueError):
            Calibration(step_nm={"x+": 1.0})
        with self.assertRaises(ValueError):
            Calibration(step_nm=dict(STEP_NM, **{"z-": 0.0}))


def self_image_test():
    test = ImageTest()
    test.tmp = tempfile.TemporaryDirectory()
    return test


class ArrowTest(TempDirTest):
    """Intent (2026-12-22): "arrow that has angle, length, color, thickness, and a
    label that can be set. default color black, no annotation, pointing towards
    top of screen", in the history like any remark."""

    def test_defaults(self):
        arrow = Arrow(dx_nm=1.0, dy_nm=2.0)
        self.assertEqual((arrow.angle_deg, arrow.color, arrow.label), (90.0, "#000000", ""))

    def test_round_trip_state_edit_delete(self):
        history = HistoryFile(self.path)
        history.append(SessionStart(step_nm=STEP_NM))
        history.append(Arrow(dx_nm=10.0, dy_nm=20.0, length_nm=300.0, color="#d62728", width_px=3.0, label="step edge"))
        self.assertEqual(read_history(self.path), history.events)
        history.append(Edit(target_seq=1, changes={"angle_deg": 45.0}))
        arrow, = replay(arrange(history.events)).arrows
        self.assertEqual((arrow.angle_deg, arrow.label), (45.0, "step edge"))
        history.append(Delete(target_seq=1))
        self.assertEqual(replay(arrange(history.events)).arrows, [])

    def test_checked(self):
        for changes in ({"length_nm": 0.0}, {"width_px": -1.0}):
            with self.assertRaises(ValueError):
                Arrow(dx_nm=0.0, dy_nm=0.0, **changes)

    def test_head_tip_at_the_point(self):
        from shapes import arrow_head
        head = arrow_head(-90.0, 2.0)  # pointing up on screen
        bounds = head.boundingRect()
        self.assertAlmostEqual(bounds.top(), 0.0)  # the tip is the topmost point
        self.assertGreater(bounds.bottom(), 30)

    def test_default_thickness(self):
        self.assertEqual(Arrow(dx_nm=0.0, dy_nm=0.0).width_px, 8.0)

    def test_default_length_is_round(self):
        from app import nice_length
        self.assertEqual([nice_length(v) for v in (0.7, 3.4, 26.0, 999.0, 1500.0)], [0.5, 2, 20, 500, 1000])


class AddListTest(unittest.TestCase):
    def test_image_and_arrow_first_each_with_a_symbol(self):
        from PyQt5.QtWidgets import QApplication
        from app import ADDABLE, event_icon
        app = QApplication.instance() or QApplication([])  # pictures need one
        self.assertEqual(list(ADDABLE)[:2], ["image", "arrow"])
        self.assertTrue(all(not event_icon(kind).isNull() for kind in ADDABLE.values()))
        del app

    def test_background_starts_see_through(self):
        from app import LAYER_OPACITY
        self.assertEqual(LAYER_OPACITY["background images"], 0.6)


class LayerOrderTest(unittest.TestCase):
    def test_new_layers_go_to_their_default_place(self):
        from app import LAYERS, merged_layer_order
        default = list(reversed(LAYERS))  # top first
        saved = ["labels", "path", "sample"]  # an old order: images did not exist, labels moved
        order = merged_layer_order(saved, default)
        self.assertEqual(sorted(order), sorted(default))
        self.assertLess(order.index("sample"), order.index("background images"))
        self.assertEqual(order.index("sample"), order.index("foreground images") + 1)  # right above sample

    def test_remembered_order_is_kept(self):
        from app import LAYERS, merged_layer_order
        default = list(reversed(LAYERS))
        saved = list(LAYERS)  # upside down
        self.assertEqual(merged_layer_order(saved + ["gone"], default), saved)


class ShapesTest(unittest.TestCase):
    def test_square_outline_is_a_polygon_around_the_points(self):
        from shapes import blob
        outline = blob([(0, 0), (1000, 0), (500, 800)], 100, square=True)
        bounds = outline.boundingRect()
        self.assertEqual((bounds.left(), bounds.top(), bounds.right(), bounds.bottom()), (-100, -100, 1100, 900))
        self.assertEqual(outline.elementCount(), 7)  # six corners, closed


class View3DTest(unittest.TestCase):
    """The turning maths of the 3D view (no window needed)."""

    def test_turn_is_a_rotation(self):
        from view3d import turn
        rotation = turn((1, 2, 3), 0.7)
        self.assertTrue(np.allclose(rotation @ rotation.T, np.eye(3)))
        self.assertTrue(np.allclose(turn((0, 0, 1), np.pi / 2) @ (1, 0, 0), (0, 1, 0)))  # right-handed

    def test_ring_tangents_follow_a_positive_turn(self):
        from view3d import ring, turn
        for axis in range(3):
            points, tangents = ring(axis)
            turned = points @ turn(np.eye(3)[axis], 1e-6).T
            self.assertTrue(np.allclose((turned - points) / 1e-6, tangents, atol=1e-5))

    def test_start_view_x_level_y_away(self):
        # Intent (2026-12-21): "x is more in horizontal and y is more to behind"
        from view3d import start_rotation
        rotation = start_rotation()
        x_right, x_up = rotation[0, 0], rotation[1, 0]
        y_up, y_away = rotation[1, 1], -rotation[2, 1]
        self.assertGreater(x_right, 3 * abs(x_up))
        self.assertGreater(y_up, 0)
        self.assertGreater(y_away, 0)
        self.assertTrue(np.allclose(rotation @ rotation.T, np.eye(3)))


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.events = example_events()
        for seq, event in enumerate(self.events):
            event.seq = seq

    def test_final_state(self):
        state = replay(self.events)
        self.assertEqual((state.x_nm, state.y_nm, state.z_nm), (400.0, 400.0, -3000.0))
        self.assertEqual([(v.x_nm, v.y_nm) for v in state.visits],
                         [(0, 0), (1000, 0), (1000, 400), (400, 400)])
        self.assertEqual([v.on_sample for v in state.visits], [True, False, False, False])

    def test_annotation_at_position(self):
        mark, = replay(self.events).marks
        self.assertEqual((mark.x_nm, mark.y_nm, mark.tags), (1000, 400, ["dirty"]))

    def test_crash_uses_stopped_move_line(self):
        crash, = replay(self.events).crashes
        self.assertEqual((crash.start_nm, crash.end_nm), ((1000, 400), (400, 400)))

    def test_crash_must_refer_to_xy_move(self):
        self.events.append(Crash(move_seq=8, radius_nm=1.0, seq=12))  # 8 is a z move
        with self.assertRaisesRegex(ValueError, "no x/y move"):
            replay(self.events)

    def test_step_back_and_forward(self):
        timeline = Timeline(self.events)
        timeline.go_to(2)
        self.assertEqual(timeline.state.xy_nm, (1000, 0))
        self.assertTrue(timeline.state.on_sample)
        timeline.go_to(3)
        self.assertFalse(timeline.state.on_sample)
        timeline.go_to(1)
        self.assertEqual(timeline.state.xy_nm, (0, 0))

    def test_path_back_to_history_point(self):
        timeline = Timeline(self.events)
        now = timeline.state                 # (400, 400)
        timeline.go_to(2)                    # (1000, 0)
        self.assertEqual(path_to(now, timeline.state), [("x+", 6), ("y-", 5)])

    def test_sample_name(self):
        state = replay([Sample(name="Au(111)", description="sputtered 3x", seq=0)])
        self.assertEqual(state.sample_name, "Au(111)")

    def test_unknown_approach_steps_assume_closest_height(self):
        events = [
            SessionStart(step_nm=STEP_NM),
            ApproachStart(), ApproachStop(on_sample=True),
            ApproachSteps(direction="z-", nsteps=100),      # surface at z = -4000
            move("z+", 20),                                 # z = -3000
            move("x+", 10),
            ApproachStart(), ApproachStop(on_sample=True),
            ApproachSteps(direction="z-", nsteps=None),     # don't know
        ]
        for seq, event in enumerate(events):
            event.seq = seq
        state = replay(events)
        self.assertEqual(state.z_nm, -4000)
        self.assertTrue(state.approaches[-1].z_assumed)

    def test_unknown_approach_steps_without_earlier_approach(self):
        events = [SessionStart(step_nm=STEP_NM), ApproachStart(), ApproachStop(on_sample=True),
                  ApproachSteps(direction="z-", nsteps=None)]
        for seq, event in enumerate(events):
            event.seq = seq
        state = replay(events)
        self.assertEqual(state.z_nm, 0)
        self.assertIsNone(state.approaches[-1].z_nm)

    def test_long_path_is_split(self):
        state = replay(self.events[:1])
        target = replay(self.events[:1])
        target.x_nm = 100.0 * (65535 + 10)  # Nanonis takes at most 65535 (uint16) steps per move
        self.assertEqual(path_to(state, target), [("x+", 65535), ("x+", 10)])

    def test_approach_done_and_on_sample(self):
        events = [SessionStart(step_nm=STEP_NM), move("x+", 10), ApproachStart(), ApproachStop(on_sample=False)]
        for seq, event in enumerate(events):
            event.seq = seq
        self.assertFalse(replay(events[:3]).approaches[0].done)
        approach, = replay(events).approaches
        self.assertTrue(approach.done)
        self.assertFalse(approach.on_sample)


class ArrangeTest(unittest.TestCase):
    """Deleting and inserting: the file only grows, the timeline is arranged."""

    def setUp(self):
        self.events = example_events()

    def add(self, event):
        event.seq = len(self.events)
        self.events.append(event)

    def number(self):
        for seq, event in enumerate(self.events):
            event.seq = seq

    def test_plain_history_is_unchanged(self):
        self.number()
        self.assertEqual(arrange(self.events), self.events)

    def test_delete_annotation(self):
        self.number()
        self.add(Delete(target_seq=7))
        timeline = arrange(self.events)
        self.assertNotIn(7, [e.seq for e in timeline])
        self.assertEqual(replay(timeline).marks, [])

    def test_moves_cannot_be_deleted(self):
        self.number()
        self.add(Delete(target_seq=1))
        with self.assertRaisesRegex(ValueError, "cannot be deleted"):
            arrange(self.events)

    def test_insert_annotation_in_the_past(self):
        self.number()
        self.add(Annotate(tags=["clean"], radius_nm=50.0, after_seq=1))  # right after the first move
        timeline = arrange(self.events)
        self.assertEqual([e.seq for e in timeline[:4]], [0, 1, 12, 2])
        clean = [m for m in replay(timeline).marks if m.tags == ["clean"]][0]
        self.assertEqual((clean.x_nm, clean.y_nm), (1000, 0))

    def test_insert_approach_in_the_past(self):
        self.number()
        self.add(ApproachStop(on_sample=True, after_seq=3))  # made in Nanonis, after the y move
        approaches = replay(arrange(self.events)).approaches
        self.assertEqual([(a.x_nm, a.y_nm, a.on_sample) for a in approaches],
                         [(1000, 0, False), (1000, 400, True), (1000, 400, False)])

    def test_moves_added_by_hand(self):
        """A move made outside cartographer is added; added by hand, it can be deleted."""
        self.number()
        self.add(move("x+", 1))
        self.events[-1].after_seq = 1
        self.assertEqual(replay(arrange(self.events)).xy_nm, (500, 400))
        self.add(Delete(target_seq=12))
        self.assertEqual(replay(arrange(self.events)).xy_nm, (400, 400))

    def test_approach_start_cannot_be_inserted(self):
        self.number()
        self.add(ApproachStart(after_seq=1))  # it would leave an approach running
        with self.assertRaisesRegex(ValueError, "cannot be inserted"):
            arrange(self.events)

    def test_insert_after_deleted_event_fails(self):
        self.number()
        self.add(Delete(target_seq=7))
        self.add(Annotate(tags=["flat"], radius_nm=1.0, after_seq=7))
        with self.assertRaisesRegex(ValueError, "not in the timeline"):
            arrange(self.events)


class ConfigTest(TempDirTest):
    def test_missing_keys_take_defaults(self):
        config_path = Path(self.tmp.name) / "config.toml"
        config_path.write_text('[step_nm]\n"x+" = 1.0\n"x-" = 1.0\n"y+" = 1.0\n"y-" = 1.0\n'
                               '"z+" = 1.0\n"z-" = 1.0\n')
        config = load_config(config_path)
        self.assertEqual(config["step_nm"]["z-"], 1.0)
        self.assertEqual(config["colors"], tomllib.loads(DEFAULT_CONFIG)["colors"])
        self.assertEqual(config["approach"]["direction"], "z-")
        self.assertEqual(config["defaults"]["radius_nm"], 500.0)
        self.assertEqual(config["map"]["annotation_shape"], "square")
        self.assertEqual(config["colors"]["approach_done"], "#000000")

    def test_annotation_shape_is_checked(self):
        config_path = Path(self.tmp.name) / "config.toml"
        config_path.write_text('[map]\nannotation_shape = "hexagon"\n')
        with self.assertRaisesRegex(ValueError, "annotation_shape"):
            load_config(config_path)


class UiStateTest(TempDirTest):
    """Intent (2026-12-21): "make ignore z remembered between sessions"."""

    def test_remembered_between_sessions(self):
        from config import load_ui_state, save_ui_state
        path = Path(self.tmp.name) / "ui_state.json"
        self.assertEqual(load_ui_state(path), {})
        save_ui_state({"ignore_z": True}, path)
        self.assertEqual(load_ui_state(path), {"ignore_z": True})

    def test_damaged_file_starts_afresh(self):
        from config import load_ui_state
        path = Path(self.tmp.name) / "ui_state.json"
        path.write_text("{ignore_z: yes")
        self.assertEqual(load_ui_state(path), {})


class StartFolderTest(TempDirTest):
    def test_newest_dated_folder(self):
        from main import start_folder
        root = Path(self.tmp.name)
        for name in ("2026-09-30", "2026-10-03", "2026-10-03 old", "notes"):
            (root / name).mkdir()
        (root / "2026-12-01").write_text("a file, not a folder")
        self.assertEqual(start_folder(root), root / "2026-10-03")

    def test_falls_back_to_current_directory(self):
        from main import start_folder
        self.assertEqual(start_folder(Path(self.tmp.name) / "missing"), Path.cwd())
        self.assertEqual(start_folder(self.tmp.name), Path.cwd())

    def test_default_file_name(self):
        from main import default_file_name
        self.assertEqual(default_file_name("Au(111)", "20261006_1520"), "20261006_1520_Au_111.jsonl")


if __name__ == "__main__":
    unittest.main()
