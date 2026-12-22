"""Per-STM configuration of the cartographer.

Intent (prompt, 2026-10-05): "there should be a config file, that is specific to
the STM, steps number and voltage matter for the physical length travelled. this
config rarely changes. it should spawn it right next to the script if it does
not exist. with sensible defaults. piezo walker can also differ in x+ x- y+ y-
z+ z-, so calibrate individually."
Follow-up (2026-10-06): defaults from the real STM (1 step z+ = 44 nm; 100 steps
z+ are undone by about 44 steps z-; x and y like z+); map colors and the folder
with the dated measurement folders are set here too. Keys missing from an older
config file take their default.
Follow-up (2026-12-21): "the default radius of annotation should be 500 nm";
"when approach finished mark that with a black dot"; circle or square
annotations. The colors of labels moved into the history.
Follow-up (2026-12-22): "make square default instead of circle, make 20 steps
default in walker mode. make the sample region when approached be 500 nm radius
(1 um square). [...] (the scan frame is 1 um)."
Follow-up: "make ignore z remembered between sessions". Choices made in the
window are kept in ui_state.json next to the config: the program writes it, the
user does not need to.
"""

import json
import tomllib
from pathlib import Path

from history import DIRECTIONS

CONFIG_PATH = Path(__file__).parent / "config.toml"
UI_STATE_PATH = Path(__file__).parent / "ui_state.json"
ANNOTATION_SHAPES = ("square", "circle")

DEFAULT_CONFIG = """\
# cartographer configuration for this STM.
# Created automatically with defaults. Edit it to match your microscope.

# Distance the tip travels per coarse step, in nm, for each direction.
# Calibrate each one: walk a known number of steps, measure the distance
# travelled (e.g. on a known feature or edge) and divide.
# Step length depends on the drive voltage: calibrate at the voltage you use.
[step_nm]
"x+" = 44.0
"x-" = 44.0
"y+" = 44.0
"y-" = 44.0
"z+" = 44.0
"z-" = 100.0  # rough: 100 steps z+ need about 44 steps z- back

[approach]
direction = "z-"  # direction the auto approach moves the tip

[nanonis]
host = "localhost"
port = 6501

[defaults]
nsteps = 20
radius_nm = 500.0  # effect size of annotations and crashes on the map

[files]
# New and opened histories start in the newest folder of data_root named like
# 2026-10-03 (year-month-day). Without one, they start in the current directory.
data_root = "E:/"

[map]
cloud_radius_nm = 500.0  # how far around an approach the sample (or plate) is shown: half the 1 um scan frame
annotation_shape = "square"  # or "circle"; can also be switched in the window

# Colors: names like "gray" or hex codes like "#1f6fb4".
[colors]
sample_cloud = "#1f6fb4"  # around approaches on the sample
plate_cloud = "#9aa0a6"   # around approaches off the sample, on the sample plate
on_sample = "#1f6fb4"     # path on the sample
off_sample = "#9aa0a6"    # path off the sample
tip = "#d62728"
approach = "#e67e00"      # an approach that is running
approach_done = "#000000" # where an approach finished
crash = "#d62728"
plan = "#555555"          # the way back
other = "#7f7f7f"         # notes without a label
# The colors of the labels (clean, dirty, ...) are set in the window and kept in the history.
"""


def load_config(path=CONFIG_PATH):
    path = Path(path)
    if not path.exists():
        path.write_text(DEFAULT_CONFIG, encoding="utf-8")
    config = merged(tomllib.loads(DEFAULT_CONFIG), tomllib.loads(path.read_text(encoding="utf-8")))

    step_nm = config["step_nm"]
    missing = [d for d in DIRECTIONS if d not in step_nm]
    if missing:
        raise ValueError(f"{path}: [step_nm] is missing {missing}")
    if any(step_nm[d] <= 0 for d in DIRECTIONS):
        raise ValueError(f"{path}: step lengths must be positive")
    if config["approach"]["direction"] not in DIRECTIONS:
        raise ValueError(f"{path}: [approach] direction must be one of {DIRECTIONS}")
    if config["map"]["annotation_shape"] not in ANNOTATION_SHAPES:
        raise ValueError(f"{path}: [map] annotation_shape must be one of {ANNOTATION_SHAPES}")
    return config


def merged(defaults, config):
    """config, with what it leaves out taken from defaults (section by section)."""
    result = dict(defaults)
    for key, value in config.items():
        if isinstance(value, dict) and isinstance(defaults.get(key), dict):
            value = merged(defaults[key], value)
        result[key] = value
    return result


def load_ui_state(path=UI_STATE_PATH):
    """Choices made in the window last time, e.g. {"ignore_z": true}; {} if none."""
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # not there yet, or damaged: start afresh
        return {}
    return state if isinstance(state, dict) else {}


def save_ui_state(state, path=UI_STATE_PATH):
    """Keep the choices for the next session. Failing to is no reason to stop."""
    try:
        Path(path).write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    except OSError as error:
        print(f"could not remember the window choices in {path}: {error}")
