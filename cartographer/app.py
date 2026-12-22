"""The cartographer window: sample, motor controls, annotations, timeline and map.

Intent (prompt, 2026-10-05): x, y, z coarse walking and approach start/stop are
done from this UI, which tracks them. The user sees on a 2D map where what
happened and all visited locations; no grid, just events drawn on a canvas.
The user annotates the surroundings (dirty, clean, flat, tip shaped, on/off
sample, crashes along a move), steps through the history and can walk back to
any earlier point. Instruct the user simply and clearly that only these buttons
may be used, so that all movement is tracked.
Follow-up: zoom to fit by default; dashed path lines (the tip flies over the
sample between points), half blue where the sample edge was crossed; ask for the
approach steps in a popup with "don't know"; spread overlapping labels around
their point; map layers that can be switched on and off; multi-line notes; the
sample as a prominent field; dates in all timestamps.
Follow-up after testing on the STM (2026-10-06): the tip is a tip shape, a crash
a star; a smile for clean or flat, a frown for dirty, a star for tip shaped; an
arrow head on each move shows its direction; dots only where an approach was
done; the length scale is written out; looking back, a straight line joins
then and now; a faint blue cloud around the approaches on the sample, a grey
one around those on the sample plate; history entries can be deleted, and an
annotation made while looking back is inserted at that point.
Follow-up (2026-12-21): similar moves in a row are bundled in the timeline (z+
100 then z+ 10 at the same voltage and frequency show as z+ 110); labels with a
color, a name and an optional emoji are customized in a panel and recorded in
the history, old ones can be hidden; annotations as circles or squares,
switched on the fly; a finished approach is a black dot; a small 3D view left
of the timeline shows the tip above the plane of the explored sample.
Format version 5: whether the sample was found is said when an approach stops,
and can be changed for the last approach with one button; events can be added
to the timeline by hand.
"""

import html
import math
import time
from dataclasses import fields, replace

import pyqtgraph as pg
from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import (
    QBrush, QColor, QFont, QFontDatabase, QFontMetrics, QIcon, QKeySequence, QPixmap, QPainter, QPainterPath, QPainterPathStroker,
    QPen, QPolygonF,
)
from PyQt5.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QSlider,
    QDoubleSpinBox, QFileDialog, QFormLayout, QGraphicsItem, QSplitterHandle,
    QGraphicsPathItem, QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsSimpleTextItem, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QShortcut,
    QDial, QLayout, QSpinBox, QSplitter, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from backend import NanonisError
from config import ANNOTATION_SHAPES, UI_STATE_PATH, load_ui_state, save_ui_state
from history import (
    DELETABLE, DIRECTIONS, FIXED_FIELDS, NSTEPS_MAX, Annotate, ApproachStart, ApproachSteps, ApproachStop,
    Arrow, Calibration, Crash, Delete, Edit, Image, Label, Labels, Move, MoveStop, Sample, SessionStart,
)
from pictures import from_file, from_mime, pixmap
from shapes import arrow_head, arrow_path, blob, image_transform, ruler_path, face_path, length_text, star_path, tip_path, translucent
from timeline import (
    Placed, Timeline, arrange, bundle_steps, bundles, label_lookup, path_to, replay, surface_fit,
)
from view3d import View3D

RULES = """\
<b>The map is only right if cartographer sees every movement.</b>
<ol>
<li>Move and approach <b>only with the buttons in this window</b>. Never with the
Nanonis motor panel or auto approach: those moves are lost and the map is wrong
from then on.</li>
<li>Stop with the <b>STOP</b> button of this window.</li>
<li>When an approach finishes, enter how many z steps it took (not asked with <b>ignore z</b>
ticked: then the steps count as unknown).</li>
<li>When an approach finishes, say whether it found the sample or the sample plate. To correct
the last one, press <b>Last approach: mark OFF sample</b> (or ON).</li>
<li>Annotate what you find (clean, dirty, ...) and how far around it applies.
<b>Labels</b> adds your own labels or hides old ones.</li>
<li>If the tip crashed during the last x/y move, press <b>Crash</b>.</li>
</ol>
Setting amplitude and frequency in Nanonis is fine: they are read before each move.<br><br>
<b>Corrections:</b> select an event in the timeline and press <b>Edit</b> to correct
it (e.g. a wrong step count, or an approach that was on the sample plate), or
<b>Delete</b> to remove a wrong remark. <b>Add</b> puts in what cartographer did not
see, e.g. an approach or a move made in Nanonis.
To add a forgotten remark, select the point in the timeline (arrow keys) and annotate:
it is inserted there. Moves always happen now."""

# The default labels keep the symbols they had before labels could be customized;
# a label with an emoji shows the emoji, any other label a dot in its color.
SYMBOLS = {"clean": "smile", "flat": "smile", "dirty": "frown", "tip shaped": "star"}

TIMELINE_INDEX = Qt.UserRole  # on each row: the timeline index it shows
BUNDLE_KEY = Qt.UserRole + 1  # on each bundle: its first seq, to keep it open on refills

# Map layers, bottom to top by default; the user can reorder them. The tip is
# always drawn on top of them.
# Intent (2026-12-22): background pictures at the bottom, and "a specific fg scan
# images layer that is default above sample but below the path and labels".
LAYERS = ("background images", "sample", "foreground images", "annotations", "crashes", "path",
          "approaches", "plan", "arrows", "calibrations", "labels")
# Intent (2026-12-22): "calibrations are by default hidden. in the map layers not checked."
HIDDEN_AT_FIRST = ("calibrations",)
CALIBRATION_COLOR = "#6a3d9a"
IMAGE_LAYERS = {"foreground": "foreground images", "background": "background images"}
# The layers with an opacity slider, and how opaque they start.
LAYER_OPACITY = {"background images": 0.6, "foreground images": 1.0, "annotations": 1.0, "sample": 1.0}
IMAGE_SIZE_nm = {"foreground": 100.0, "background": 200_000.0}  # a new picture: a scan, a sample photo
TIP_Z = len(LAYERS)

MIN_VIEW_nm = 2000  # fitting never zooms in closer than this
# Intent (2026-12-21): "when scrolling out to certain distance also start shrinking
# all annotation texts otherwise it looks bad". Down to LABEL_MIN_SCALE.
LABEL_SHRINK_nm_per_px = 25
LABEL_MIN_SCALE = 0.4
ZOOM_LIMITS_nm = (1, 1e9)  # smallest and largest visible width, far from float trouble

# A move is assumed finished after nsteps / frequency, plus this margin.
MOVE_MARGIN_s = 0.3

FAILED = object()  # returned by MainWindow.act when a hardware call failed


def timestamp(event):
    return event.time[:19].replace("T", " ")  # 2026-10-05 17:27:16


def first_line(text):
    return text.strip().splitlines()[0] if text.strip() else ""


ARROW_SHAFT_END = 9  # the shaft stops this far (in head units) short of the tip, inside the head


def arrow_head_scale(width_px):
    """How big the head is drawn (1: 17 pixels long) for a line this thick."""
    return 0.5 + 0.15 * width_px


def nice_length(length_nm):
    """The 1, 2 or 5 times a power of ten at or below length_nm."""
    step = 10 ** math.floor(math.log10(length_nm))
    return next(step * factor for factor in (5, 2, 1) if step * factor <= length_nm)


def merged_layer_order(saved, default):
    """A remembered layer order (top first), with layers it does not know yet
    put back below the layer they follow by default."""
    order = [layer for layer in saved if layer in default]
    for i, layer in enumerate(default):
        if layer not in order:
            above = [other for other in default[:i] if other in order]
            order.insert(order.index(above[-1]) + 1 if above else 0, layer)
    return order


def label_text(label):
    return f"{label.emoji} {label.name}".strip()


def describe(event, label=None):
    """One line per event for the timeline list. label: tag id -> Label, to
    show annotations with the current names."""
    match event:
        case Sample():
            return f"sample: {event.name}"
        case SessionStart():
            return "session start" + (" (SIMULATED)" if event.simulated else "")
        case Move():
            return f"{event.direction} {event.nsteps} steps ({event.amplitude_V:g} V, {event.frequency_Hz:g} Hz)"
        case MoveStop():
            return f"stopped after {event.nsteps_done} steps"
        case ApproachStart():
            return "approach started"
        case ApproachStop():
            return f"● approach stopped, {'on' if event.on_sample else 'OFF'} the sample"
        case ApproachSteps():
            steps = "unknown number of" if event.nsteps is None else event.nsteps
            return f"approach took {steps} steps ({event.direction})"
        case Annotate():
            tags = ", ".join(label(tag).name if label else tag for tag in event.tags)
            return f"{tags or 'note'}, r={event.radius_nm:g} nm  {first_line(event.note)}"
        case Crash():
            return f"crash along #{event.move_seq}, r={event.radius_nm:g} nm  {first_line(event.note)}"
        case Labels():
            hidden = [label_text(x) for x in event.labels if x.hidden]
            shown = ", ".join(label_text(x) for x in event.labels if not x.hidden)
            return f"labels: {shown}" + (f"  (hidden: {', '.join(hidden)})" if hidden else "")
        case Arrow():
            text = f" “{event.label}”" if event.label else ""
            return f"arrow{text}: {length_text(event.length_nm)}, pointing {event.angle_deg:g}°"
        case Calibration():
            steps = ", ".join(f"{direction} {event.step_nm[direction]:g}" for direction in DIRECTIONS)
            return f"walker calibration (nm per step): {steps}"
        case Image():
            return (f"image {event.name}: {event.layer}, {length_text(event.width_nm)} × "
                    f"{length_text(event.height_nm)}" + (f", turned {event.rotation_deg:g}°" if event.rotation_deg else ""))
    return event.type


def describe_bundle(events):
    """One line for a bundle of similar moves, e.g. z+ 110 steps."""
    first = events[0]
    nmoves = sum(isinstance(e, Move) for e in events)
    stopped = ", stopped" if any(isinstance(e, MoveStop) for e in events) else ""
    return (f"{first.direction} {bundle_steps(events)} steps ({first.amplitude_V:g} V, "
            f"{first.frequency_Hz:g} Hz)   [{nmoves} moves{stopped}]")


class Glyph(QGraphicsPathItem):
    """A shape of fixed screen size (path in pixels) at a map position in nm."""

    def __init__(self, path, x_nm, y_nm, color, tooltip="", outline="w"):
        super().__init__(path)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self.setPos(x_nm, y_nm)
        self.setBrush(QBrush(QColor(color)))
        self.setPen(pg.mkPen(outline, width=1.2) if outline else QPen(Qt.NoPen))
        if tooltip:
            self.setToolTip(tooltip)


def emoji_glyph(emoji, x_nm, y_nm, offset_px, tooltip):
    """An emoji of fixed screen size, centred offset_px right of a map position.
    Drawn as text: as a path, colored emoji would lose their color."""
    anchor = Glyph(QPainterPath(), x_nm, y_nm, "w", tooltip, outline=None)
    text = QGraphicsSimpleTextItem(emoji, anchor)
    font = QFont()
    font.setPixelSize(22)
    text.setFont(font)
    size = text.boundingRect()
    text.setPos(offset_px - size.width() / 2, -size.height() / 2)
    text.setToolTip(tooltip)
    return anchor


class CalibrationBadge(QWidget):
    """A walker calibration's symbol, fixed at the right of the map; a
    double-click opens it, with its knobs.

    Intent (2026-12-22): "every calibration adds a static symbol to the main panel
    to the right [...] we can double click the symbol on the right to edit it"."""

    def __init__(self, parent, calibration, on_double_click):
        super().__init__(parent)
        self.seq, self.on_double_click = calibration.seq, on_double_click
        self.text = f"#{calibration.seq}" if calibration.seq >= 0 else "new"
        self.resize(78, 30)
        self.setCursor(Qt.PointingHandCursor)
        steps = "\n".join(f"  {direction}: {calibration.step_nm[direction]:g} nm per step" for direction in DIRECTIONS)
        self.setToolTip(f"Walker calibration {self.text}\n{steps}\nDouble-click to change it")

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(CALIBRATION_COLOR), 1.2))
        painter.setBrush(QColor(255, 255, 255, 230))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(CALIBRATION_COLOR))
        painter.drawPath(ruler_path().translated(19, self.height() / 2))
        painter.setPen(QColor(CALIBRATION_COLOR))
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(34, 0, self.width() - 38, self.height()), Qt.AlignVCenter, self.text)

    def mouseDoubleClickEvent(self, _):
        self.on_double_click(self.seq)


class ScaleBar(QWidget):
    """The length scale, written out, in the bottom right corner of the map."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.resize(260, 56)
        self.length_px = 0
        self.text = ""

    def set_scale(self, nm_per_px):
        if not (nm_per_px > 0 and math.isfinite(nm_per_px)):
            return
        # a 1-2-5 length of at most 140 pixels
        target_nm = 140 * nm_per_px
        size_nm = 10 ** math.floor(math.log10(target_nm))
        for factor in (5, 2):
            if size_nm * factor <= target_nm:
                size_nm *= factor
                break
        self.length_px = size_nm / nm_per_px
        self.text = length_text(size_nm)
        self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        right_px, bottom_px = self.width() - 2, self.height() - 4
        left_px = right_px - self.length_px
        painter.fillRect(QRectF(left_px, bottom_px - 6, self.length_px, 6), Qt.black)
        text_px = painter.fontMetrics().horizontalAdvance(self.text)
        x_px = min(left_px + (self.length_px - text_px) / 2, right_px - text_px)
        painter.setPen(Qt.black)
        painter.drawText(QPointF(x_px, bottom_px - 12), self.text)


class MapView(pg.PlotWidget):
    """The canvas: positions in nm, equal aspect, no axes or grid, a scale bar.
    Items are drawn in layers that can be hidden."""

    def __init__(self, config, on_approach_clicked, on_double_clicked):
        super().__init__(background="w")
        self.on_double_clicked = on_double_clicked  # with the seq of a picture or arrow
        self.scene().sigMouseClicked.connect(self.clicked)
        self.colors = config["colors"]
        self.cloud_radius_nm = config["map"]["cloud_radius_nm"]
        self.annotation_shape = config["map"]["annotation_shape"]
        self.on_approach_clicked = on_approach_clicked
        self.drawn = None  # arguments of the last draw, to draw again
        self.setAntialiasing(True)
        self.hideAxis("left")
        self.hideAxis("bottom")
        self.hideButtons()
        self.setAspectLocked(True)
        box = self.getViewBox()
        # Fitting is done here, not by pyqtgraph: its auto range shrinks a single
        # point to a window of 0.01 nm, and zooming further ends in NaN ranges.
        box.disableAutoRange()
        box.setLimits(minXRange=ZOOM_LIMITS_nm[0], maxXRange=ZOOM_LIMITS_nm[1],
                      minYRange=ZOOM_LIMITS_nm[0], maxYRange=ZOOM_LIMITS_nm[1])
        box.sigRangeChangedManually.connect(self.stop_fitting)
        box.sigRangeChanged.connect(self.update_scale_bar)
        box.sigRangeChanged.connect(self.update_label_size)
        self.shrinking_labels = []  # (TextItem, its full-size font)
        self.arrow_shafts = []  # (shaft item, tail, tip, how many pixels short of the tip it ends)
        box.sigRangeChanged.connect(self.fit_shafts)
        self.label_scale = 1.0
        self.auto_fit = True  # fit after every change, until the user zooms or pans
        self.extent = []  # (x_nm, y_nm, radius_nm) that fitting keeps in view
        self.layer_items = {layer: [] for layer in LAYERS}
        self.layer_visible = {layer: True for layer in LAYERS}
        self.layer_order = list(LAYERS)  # bottom to top
        self.layer_opacity = {layer: LAYER_OPACITY.get(layer, 1.0) for layer in LAYERS}
        self.pickable = {}  # seq of a picture or arrow -> the items drawing it
        self.preview = None  # (Image event, seq of the image it stands in for, or None)
        self.preview_items = []
        self.preview_hidden = []  # (item, was visible) of the picture or arrow a preview stands in for
        self.badges = []  # the calibrations' symbols at the right
        self.scale_bar = ScaleBar(self)

    def fit(self):
        """Zoom to show everything, and keep doing so until the user zooms."""
        self.auto_fit = True
        self.fit_view()

    def stop_fitting(self, *_):
        self.auto_fit = False

    def fit_view(self):
        if not self.extent:
            return
        x_min_nm = min(x - r for x, _, r in self.extent)
        x_max_nm = max(x + r for x, _, r in self.extent)
        y_min_nm = min(y - r for _, y, r in self.extent)
        y_max_nm = max(y + r for _, y, r in self.extent)
        x_mid_nm, y_mid_nm = (x_min_nm + x_max_nm) / 2, (y_min_nm + y_max_nm) / 2
        half_x_nm = max(x_max_nm - x_min_nm, MIN_VIEW_nm) / 2
        half_y_nm = max(y_max_nm - y_min_nm, MIN_VIEW_nm) / 2
        self.getViewBox().setRange(xRange=(x_mid_nm - half_x_nm, x_mid_nm + half_x_nm),
                                   yRange=(y_mid_nm - half_y_nm, y_mid_nm + half_y_nm), padding=0.12)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "scale_bar", None) is None:  # called while pyqtgraph sets up
            return
        self.scale_bar.move(self.width() - self.scale_bar.width() - 16,
                            self.height() - self.scale_bar.height() - 12)
        self.place_badges()
        if self.auto_fit:
            self.fit_view()
        self.update_scale_bar()

    def update_scale_bar(self, *_):
        self.scale_bar.set_scale(self.getViewBox().viewPixelSize()[0])

    def update_label_size(self, *_, force=False):
        nm_per_px = self.getViewBox().viewPixelSize()[0]
        if not (nm_per_px > 0 and math.isfinite(nm_per_px)):
            return
        scale = min(max(LABEL_SHRINK_nm_per_px / nm_per_px, LABEL_MIN_SCALE), 1.0)
        if abs(scale - self.label_scale) < 0.02 and not force:
            return
        self.label_scale = scale
        for label, font in self.shrinking_labels:
            small = QFont(font)
            small.setPointSizeF(font.pointSizeF() * scale)
            label.setFont(small)

    def set_layer_visible(self, layer, visible):
        self.layer_visible[layer] = visible
        for item in self.layer_items[layer]:
            item.setVisible(visible)
        if layer == "calibrations":
            for badge in self.badges:
                badge.setVisible(visible)

    def place_badges(self):
        """Down the right of the map, from the top."""
        for k, badge in enumerate(getattr(self, "badges", [])):
            badge.move(self.width() - badge.width() - 12, 12 + k * (badge.height() + 6))

    def draw_calibrations(self, calibrations):
        """Intent (2026-12-22): a calibration's map layer: "if active the symbol is
        shown and a small version of it where the event happened will be
        displayed". The small one sits left of the point, clear of the tip."""
        for badge in self.badges:
            badge.deleteLater()
        self.badges = [CalibrationBadge(self, calibration, self.on_double_clicked) for calibration in calibrations]
        for badge in self.badges:
            badge.setVisible(self.layer_visible["calibrations"])
        self.place_badges()
        for calibration in calibrations:
            glyph = Glyph(ruler_path(18, 7).translated(-24, 0), calibration.x_nm, calibration.y_nm,
                          CALIBRATION_COLOR, f"Walker calibration #{calibration.seq}: double-click to change it")
            self.add("calibrations", glyph)
            if calibration.seq >= 0:
                self.pickable[calibration.seq] = [glyph]

    def set_layer_opacity(self, layer, opacity):
        self.layer_opacity[layer] = opacity
        for item in self.layer_items[layer]:
            item.setOpacity(opacity)

    def set_layer_order(self, bottom_to_top):
        """Intent (2026-12-22): "layers can be reordered with drag and drop"."""
        self.layer_order = list(bottom_to_top)
        for layer, items in self.layer_items.items():
            for item in items:
                item.setZValue(self.layer_order.index(layer))

    def add(self, layer, item):
        """Draw item in a layer; layer None (the tip) is always shown, on top."""
        if layer is None:
            item.setZValue(TIP_Z)
        else:
            item.setZValue(self.layer_order.index(layer))
            item.setVisible(self.layer_visible[layer])
            item.setOpacity(self.layer_opacity[layer])
            self.layer_items[layer].append(item)
        self.addItem(item, ignoreBounds=True)

    def image_item(self, image):
        picture = pixmap(image.image)
        item = QGraphicsPixmapItem(picture)
        item.setShapeMode(QGraphicsPixmapItem.BoundingRectShape)  # see-through parts count as the picture
        item.setTransformationMode(Qt.SmoothTransformation)
        item.setTransform(image_transform(image, picture.width(), picture.height()))
        item.setToolTip(f"{image.name}\n{length_text(image.width_nm)} × {length_text(image.height_nm)}, "
                        f"turned {image.rotation_deg:g}°")
        return item

    def clicked(self, event):
        """Intent (2026-12-22): "when double clicked on the main 2d panel if there is
        a picture under the click (highest layer wins) it opens the edit of that
        image event (also background images)". Arrows too."""
        if not event.double() or event.button() != Qt.LeftButton:
            return
        seq_of = {id(item): seq for seq, items in self.pickable.items() for item in items}
        for item in self.scene().items(event.scenePos()):  # the topmost first
            if id(item) in seq_of and item.isVisible():
                event.accept()
                self.on_double_clicked(seq_of[id(item)])
                return

    def draw_images(self, images):
        for image in images:
            item = self.image_item(image)
            self.add(IMAGE_LAYERS[image.layer], item)
            self.pickable[image.seq] = [item]
            if image.layer == "foreground":  # a photo of the whole sample would always zoom out
                half_nm = math.hypot(image.width_nm, image.height_nm) / 2
                self.extent.append((image.x_nm, image.y_nm, half_nm))

    def arrow_items(self, arrow):
        """The shaft (in nm), the head (of fixed size on screen) and the label
        beyond the tail, all in the arrow's color."""
        color = QColor(arrow.color) if QColor(arrow.color).isValid() else QColor("black")
        angle = math.radians(arrow.angle_deg)
        tail_nm = (arrow.x_nm - arrow.length_nm * math.cos(angle), arrow.y_nm - arrow.length_nm * math.sin(angle))
        line = QPainterPath()
        line.moveTo(*tail_nm)
        line.lineTo(arrow.x_nm, arrow.y_nm)
        shaft = QGraphicsPathItem(line)
        pen = QPen(color, arrow.width_px)
        pen.setCosmetic(True)  # as thick on screen at any zoom
        pen.setCapStyle(Qt.FlatCap)
        shaft.setPen(pen)
        # on screen y points down, so the angle is mirrored; the head grows with the line
        scale = arrow_head_scale(arrow.width_px)
        head = Glyph(arrow_head(-arrow.angle_deg, scale), arrow.x_nm, arrow.y_nm, color, outline=None)
        # Intent (2026-12-22): "it looks wonky for thicker ones as the line sticks out at
        # the tip (fix that)": the shaft stops inside the head, where it is wide enough
        # to cover it. That is pixels from the tip, so it is set again at every zoom.
        self.arrow_shafts.append((shaft, tail_nm, (arrow.x_nm, arrow.y_nm), ARROW_SHAFT_END * scale))
        self.fit_shaft(*self.arrow_shafts[-1])
        items = [shaft, head]
        if arrow.label:
            away = (-math.cos(angle), math.sin(angle))  # from the head to the tail, on screen
            label = pg.TextItem(arrow.label, color=color, anchor=(0.5 - 0.7 * away[0], 0.5 - 0.7 * away[1]))
            font = self.font()
            font.setBold(True)
            label.setFont(font)
            label.setPos(*tail_nm)
            self.shrinking_labels.append((label, font))
            items.append(label)
        for item in items:
            item.setToolTip(arrow.label or "arrow")
        return items, tail_nm

    def fit_shaft(self, shaft, tail_nm, tip_nm, back_px):
        nm_per_px = self.getViewBox().viewPixelSize()[0]
        length_nm = math.dist(tail_nm, tip_nm)
        if not (nm_per_px > 0 and math.isfinite(nm_per_px)) or length_nm == 0:
            return
        keep = max(0.0, 1 - back_px * nm_per_px / length_nm)  # zoomed far out, the head is all there is
        line = QPainterPath()
        line.moveTo(*tail_nm)
        line.lineTo(tail_nm[0] + keep * (tip_nm[0] - tail_nm[0]), tail_nm[1] + keep * (tip_nm[1] - tail_nm[1]))
        shaft.setPath(line)

    def fit_shafts(self, *_):
        for shaft in self.arrow_shafts:
            self.fit_shaft(*shaft)

    def draw_arrows(self, arrows):
        """Intent (2026-12-22): "arrow that has angle, length, color, thickness, and
        a label that can be set"."""
        for arrow in arrows:
            items, tail_nm = self.arrow_items(arrow)
            for item in items:
                self.add("arrows", item)
            self.pickable[arrow.seq] = items
            self.extent += [(arrow.x_nm, arrow.y_nm, 0), (*tail_nm, 0)]

    def preview_event(self, event, replaces=None):
        """Show a picture or arrow being added or edited, in its layer; while it
        stands in for event `replaces`, that one is hidden. None ends it.

        Intent (2026-12-22): "during editing rotation, position, width, height the
        image should already appear in the map (respective layer)"; an arrow "should
        also live update when it is created, so the rotation can be nicely set"."""
        for item in self.preview_items:
            self.removeItem(item)
        self.preview_items = []
        for item, visible in self.preview_hidden:  # what was stood in for shows again, as it was
            item.setVisible(visible)
        self.preview_hidden = []
        self.preview = (event, replaces) if event else None
        if event is None:
            return
        for item in self.pickable.get(replaces, []):
            self.preview_hidden.append((item, item.isVisible()))
            item.setVisible(False)
        if event.type == "image":  # a Placed picture: its own class is underneath
            item = self.image_item(event)
            picture = item.pixmap()
            frame = QGraphicsRectItem(0, 0, picture.width(), picture.height(), item)
            pen = QPen(QColor("#d62728"), 2, Qt.DashLine)
            pen.setCosmetic(True)  # the same on screen however the picture is stretched
            frame.setPen(pen)
            items, layer = [item], IMAGE_LAYERS[event.layer]
        else:
            items, layer = self.arrow_items(event)[0], "arrows"
        for item in items:
            item.setZValue(self.layer_order.index(layer))
            item.setOpacity(self.layer_opacity[layer])
            self.addItem(item, ignoreBounds=True)
        self.preview_items = items

    def set_annotation_shape(self, shape):
        """Intent (2026-12-21): "a dropdown that selects between circle and square
        to visually change the annotations on the fly"."""
        self.annotation_shape = shape
        if self.drawn:
            self.draw(*self.drawn)

    def draw(self, state, now=None, plan=None):
        """Draw a state. When looking at the past, `now` is the live state and
        `plan` the moves back to the past position."""
        self.drawn = (state, now, plan)
        self.label = label_lookup(state)  # the labels of the state drawn, so looking back shows the old ones
        self.clear()
        self.preview_items, self.preview_hidden = [], []  # cleared with the rest; drawn again below
        self.pickable = {}
        self.shrinking_labels = []
        self.arrow_shafts = []
        self.layer_items = {layer: [] for layer in LAYERS}
        self.extent = [(state.x_nm, state.y_nm, 0)]
        self.glyph_slots = {}  # glyphs already placed next to a point
        labels = []  # (x_nm, y_nm, text, color, shrinks when zoomed out), placed together at the end

        self.draw_images(state.images)
        self.draw_arrows(state.arrows)
        self.draw_calibrations(state.calibrations)
        self.draw_clouds(state.approaches)
        for mark in state.marks:
            self.draw_mark(mark)
            names = ", ".join(self.label(tag).name for tag in mark.tags)
            labels.append((mark.x_nm, mark.y_nm, names or first_line(mark.note), self.mark_color(mark.tags), True))
        for crash in state.crashes:
            labels.append((*self.draw_crash(crash), "crash", self.colors["crash"], True))
        self.draw_path(state.visits)
        self.draw_approaches(state.approaches)
        if now is not None:
            labels.append((*self.draw_plan(state, now, plan), False))
            self.draw_tip(now, translucent(self.colors["tip"], 110))
            labels.append((now.x_nm, now.y_nm, "now", translucent(self.colors["tip"], 160), False))
        self.draw_tip(state, QColor(self.colors["tip"]))
        labels.append((state.x_nm, state.y_nm, "tip" if now is None else "then", self.colors["tip"], False))
        self.draw_labels(labels)
        if self.preview:
            self.preview_event(*self.preview)
        if self.auto_fit:
            self.fit_view()
        self.update_label_size(force=True)

    def mark_color(self, tags):
        return self.label(tags[0]).color if tags else self.colors["other"]

    def path_color(self, on_sample):
        return self.colors["on_sample" if on_sample else "off_sample"]

    def draw_clouds(self, approaches):
        # Intent: "display the sample underneath, by generating a faint blue cloud
        # that updates its shape with every approach that is ON SAMPLE. if off
        # sample a faint light greyish tint: we are on the sample plate."
        # Later (2026-12-21): one shade each, not three; a polygon with squares.
        for on_sample, color in ((False, self.colors["plate_cloud"]), (True, self.colors["sample_cloud"])):
            points_nm = [(a.x_nm, a.y_nm) for a in approaches if a.done and a.on_sample == on_sample]
            if not points_nm:
                continue
            cloud = QGraphicsPathItem(blob(points_nm, self.cloud_radius_nm, square=self.annotation_shape == "square"))
            cloud.setPen(QPen(Qt.NoPen))
            cloud.setBrush(QBrush(translucent(color, 70)))
            self.add("sample", cloud)

    def draw_path(self, visits):
        # dashed: between the points the tip flew over the sample, nothing was seen
        for start, end in zip(visits, visits[1:]):
            start_nm, end_nm = (start.x_nm, start.y_nm), (end.x_nm, end.y_nm)
            middle_nm = ((start.x_nm + end.x_nm) / 2, (start.y_nm + end.y_nm) / 2)
            if start.on_sample == end.on_sample:
                self.draw_segment(start_nm, end_nm, end.on_sample)
            else:  # the sample edge was crossed: assume halfway
                self.draw_segment(start_nm, middle_nm, start.on_sample)
                self.draw_segment(middle_nm, end_nm, end.on_sample)
            if start_nm != end_nm:
                # on screen y points down, so the angle of the move is mirrored
                angle_deg = math.degrees(math.atan2(-(end.y_nm - start.y_nm), end.x_nm - start.x_nm))
                self.add("path", Glyph(arrow_path(angle_deg), *middle_nm, self.path_color(end.on_sample),
                                       outline=None))
        self.extent += [(v.x_nm, v.y_nm, 0) for v in visits]

    def draw_segment(self, start_nm, end_nm, on_sample):
        self.add("path", pg.PlotCurveItem([start_nm[0], end_nm[0]], [start_nm[1], end_nm[1]],
                                          pen=pg.mkPen(self.path_color(on_sample), width=2.5, style=Qt.DashLine)))

    def draw_approaches(self, approaches):
        # Intent: "only add a dot (visually on the path) if approach is done";
        # later (2026-12-21): "when approach finished mark that with a black dot".
        # A running approach is a ring around the tip.
        def describe_approach(x, y, data):  # pyqtgraph passes these as keywords
            approach = data
            where = "on the sample" if approach.on_sample else "off the sample"
            if approach.z_nm is None:
                return f"approach #{approach.seq} {where}: height unknown"
            assumed = " (assumed: steps unknown)" if approach.z_assumed else ""
            return (f"approach #{approach.seq} {where}: surface at z = {approach.z_nm:.0f} nm{assumed}"
                    "\nclick to select it in the timeline, then Edit to change it")

        done = [a for a in approaches if a.done]
        if done:
            points = pg.ScatterPlotItem(
                [a.x_nm for a in done], [a.y_nm for a in done], data=done,
                symbol="o", size=13, pen=pg.mkPen("w", width=1.5), brush=pg.mkBrush(self.colors["approach_done"]),
                hoverable=True, tip=describe_approach,
            )
            points.sigClicked.connect(lambda _, clicked, __: self.on_approach_clicked(clicked[0].data().stop_seq))
            self.add("approaches", points)
        self.extent += [(a.x_nm, a.y_nm, 0) for a in done]
        running = [a for a in approaches if not a.done]
        if running:
            self.add("approaches", pg.ScatterPlotItem(
                [a.x_nm for a in running], [a.y_nm for a in running], symbol="o", size=26,
                pen=pg.mkPen(self.colors["approach"], width=3), brush=None))

    def draw_mark(self, mark):
        labels = [self.label(tag) for tag in mark.tags]
        color = self.mark_color(mark.tags)
        tooltip = "\n".join(filter(None, [", ".join(label_text(label) for label in labels), mark.note]))
        r_nm = mark.radius_nm
        area = QPainterPath()
        if self.annotation_shape == "square":
            area.addRect(QRectF(mark.x_nm - r_nm, mark.y_nm - r_nm, 2 * r_nm, 2 * r_nm))
        else:
            area.addEllipse(QPointF(mark.x_nm, mark.y_nm), r_nm, r_nm)
        area_item = QGraphicsPathItem(area)
        area_item.setPen(pg.mkPen(color, width=1.5))
        area_item.setBrush(QBrush(translucent(color, 50)))
        area_item.setToolTip(tooltip)
        self.add("annotations", area_item)
        self.extent.append((mark.x_nm, mark.y_nm, r_nm))

        # Intent: "if flat and or clean annotate a smile. if dirty a frown. if tip shaped a star."
        # One symbol per label: its emoji if it has one.
        dot = QPainterPath()
        dot.addEllipse(QPointF(0, 0), 6, 6)
        symbols = {"smile": face_path(12, happy=True), "frown": face_path(12, happy=False), "star": star_path(13)}
        glyphs = [(label.emoji or symbols.get(SYMBOLS.get(label.id), dot), label.color) for label in labels]
        if not glyphs:  # a note only
            glyphs.append((dot, self.colors["other"]))
        # side by side, right of the point, where the tip and approach dot leave room;
        # marks made at the same point continue the row
        point = (round(mark.x_nm), round(mark.y_nm))
        first = self.glyph_slots.get(point, 0)
        self.glyph_slots[point] = first + len(glyphs)
        for k, (symbol, glyph_color) in enumerate(glyphs, start=first):
            offset_px = 24 + 28 * k
            if isinstance(symbol, str):
                self.add("annotations", emoji_glyph(symbol, mark.x_nm, mark.y_nm, offset_px, tooltip))
            else:
                self.add("annotations", Glyph(symbol.translated(offset_px, 0), mark.x_nm, mark.y_nm,
                                              glyph_color, tooltip))

    def draw_crash(self, crash):
        """A band of width 2 * radius around the line of the move, a star in its
        middle. Returns the middle, for the label."""
        line = QPainterPath()
        line.moveTo(*crash.start_nm)
        line.lineTo(*crash.end_nm)
        stroker = QPainterPathStroker()
        stroker.setWidth(2 * crash.radius_nm)
        stroker.setCapStyle(Qt.SquareCap if self.annotation_shape == "square" else Qt.RoundCap)
        band = QGraphicsPathItem(stroker.createStroke(line))
        band.setPen(QPen(Qt.NoPen))
        band.setBrush(QBrush(translucent(self.colors["crash"], 60)))
        tooltip = f"crash along move #{crash.move_seq}\n{crash.note}".strip()
        band.setToolTip(tooltip)
        self.add("crashes", band)
        middle_nm = ((crash.start_nm[0] + crash.end_nm[0]) / 2, (crash.start_nm[1] + crash.end_nm[1]) / 2)
        # above the line, clear of the arrow head in the middle of the move
        self.add("crashes", Glyph(star_path(14).translated(0, -20), *middle_nm, self.colors["crash"], tooltip))
        self.extent += [(*crash.start_nm, crash.radius_nm), (*crash.end_nm, crash.radius_nm)]
        return middle_nm

    def draw_plan(self, then, now, plan):
        """The planned way back, x first and then y as path_to plans it, and the
        straight line from now to then. Returns the label of the distance."""
        pen = pg.mkPen(self.colors["plan"], width=1.5, style=Qt.DotLine)
        x_nm, y_nm = now.x_nm, now.y_nm
        for direction, nsteps in plan or []:
            sign = 1 if direction.endswith("+") else -1
            distance_nm = sign * nsteps * now.step_nm[direction]
            nx_nm, ny_nm = (x_nm + distance_nm, y_nm) if direction[0] == "x" else (x_nm, y_nm + distance_nm)
            self.add("plan", pg.PlotCurveItem([x_nm, nx_nm], [y_nm, ny_nm], pen=pen))
            x_nm, y_nm = nx_nm, ny_nm

        # Intent: "also draw the line connecting then and now directly"
        self.add("plan", pg.PlotCurveItem([now.x_nm, then.x_nm], [now.y_nm, then.y_nm],
                                          pen=pg.mkPen(self.colors["plan"], width=2, style=Qt.DashLine)))
        self.extent.append((now.x_nm, now.y_nm, 0))
        distance_nm = math.dist(now.xy_nm, then.xy_nm)
        middle_nm = ((now.x_nm + then.x_nm) / 2, (now.y_nm + then.y_nm) / 2)
        return (*middle_nm, length_text(distance_nm) if distance_nm else "", self.colors["plan"])

    def draw_tip(self, state, color):
        self.add(None, Glyph(tip_path(), state.x_nm, state.y_nm, color))

    def draw_labels(self, labels):
        # Labels at the same point are spread evenly around it, starting below.
        at_point = {}
        for x_nm, y_nm, text, color, shrinks in labels:
            if text:
                at_point.setdefault((round(x_nm), round(y_nm)), []).append((x_nm, y_nm, text, color, shrinks))
        font = self.font()
        font.setBold(True)
        for group in at_point.values():
            for k, (x_nm, y_nm, text, color, shrinks) in enumerate(group):
                angle = -math.pi / 2 + 2 * math.pi * k / len(group)
                # the anchor is in units of the label's own size; 0.5 is centred on the point
                anchor = (0.5 - 0.7 * math.cos(angle), 0.5 + 1.3 * math.sin(angle))
                label = pg.TextItem(text, color=color, anchor=anchor)
                label.setFont(font)
                label.setPos(x_nm, y_nm)
                self.add("labels", label)
                if shrinks:
                    self.shrinking_labels.append((label, font))


class SampleDialog(QDialog):
    """Name and description of the sample."""

    def __init__(self, parent=None, name="", description="", title="Sample"):
        super().__init__(parent, windowTitle=title)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Sample name"))
        self.name_edit = QLineEdit(name, placeholderText="e.g. Au(111) #42")
        layout.addWidget(self.name_edit)
        layout.addWidget(QLabel("Description (preparation, ...)"))
        self.description_edit = QPlainTextEdit(description)
        self.description_edit.setFixedHeight(110)
        layout.addWidget(self.description_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
                                   accepted=self.accept, rejected=self.reject)
        layout.addWidget(buttons)
        self.name_edit.textChanged.connect(
            lambda text: buttons.button(QDialogButtonBox.Ok).setEnabled(bool(text.strip())))
        buttons.button(QDialogButtonBox.Ok).setEnabled(bool(name.strip()))
        self.resize(460, self.sizeHint().height())

    def sample(self):
        return Sample(name=self.name_edit.text().strip(),
                      description=self.description_edit.toPlainText().strip())


class ApproachStepsDialog(QDialog):
    """Asked when an approach finished: how many z steps did it take, and did
    it find the sample?"""

    def __init__(self, parent, direction, on_sample):
        super().__init__(parent, windowTitle="Approach finished")
        self.nsteps = None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"The approach finished.<br>How many <b>{direction}</b> steps did it take?"))
        self.spin = QSpinBox(minimum=0, maximum=10**7, suffix=" steps")
        layout.addWidget(self.spin)
        layout.addWidget(QLabel("<small>Don't know: the surface is assumed as high as at the "
                                "nearest earlier approach.</small>", wordWrap=True))
        self.on_sample_box = QCheckBox("It found the sample (not the sample plate)", checked=on_sample)
        layout.addWidget(self.on_sample_box)
        buttons = QDialogButtonBox()
        buttons.addButton("Save", QDialogButtonBox.AcceptRole)
        buttons.addButton("Don't know", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.spin.setFocus()
        self.spin.selectAll()

    def accept(self):
        self.nsteps = self.spin.value()
        super().accept()


# What the edit dialog calls the fields, and the unit shown with them.
FIELD_TEXTS = {
    "direction": "direction", "nsteps": "steps", "amplitude_V": "amplitude", "frequency_Hz": "frequency",
    "nsteps_done": "steps done", "radius_nm": "radius", "note": "note", "tags": "labels",
    "move_seq": "x/y move", "on_sample": "approach found", "step_nm": "nm per step", "simulated": "simulated",
}
def field_editor(event, name, value, labels, xy_moves):
    """A widget for one field of an event, and a function that reads the value
    back. labels and xy_moves: those of the point the event is at."""
    if name == "direction":
        box = QComboBox()
        box.addItems(DIRECTIONS)
        box.setCurrentText(value)
        return box, box.currentText
    if name == "nsteps" and isinstance(event, ApproachSteps):
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        spin = QSpinBox(minimum=0, maximum=10**7, value=value or 0, suffix=" steps")
        unknown = QCheckBox("don't know", checked=value is None)
        unknown.toggled.connect(lambda on: spin.setEnabled(not on))
        spin.setEnabled(value is not None)
        line.addWidget(spin)
        line.addWidget(unknown)
        return row, lambda: None if unknown.isChecked() else spin.value()
    if name in ("nsteps", "nsteps_done"):
        spin = QSpinBox(minimum=0, maximum=NSTEPS_MAX, value=value, suffix=" steps")
        return spin, spin.value
    if name in ("amplitude_V", "frequency_Hz", "radius_nm"):
        unit = name.rsplit("_", 1)[1]
        spin = QDoubleSpinBox(minimum=0, maximum=1e7, decimals=3, value=value, suffix=f" {unit}")
        return spin, spin.value
    if name == "note":
        edit = QPlainTextEdit(value)
        edit.setFixedHeight(80)
        return edit, lambda: edit.toPlainText().strip()
    if name == "tags":
        # the labels of that point, and those it already has even if hidden since
        offered = [label for label in labels if not label.hidden or label.id in value]
        offered += [Label(tag, tag) for tag in value if tag not in {label.id for label in labels}]
        row = QWidget()
        grid = QGridLayout(row)
        grid.setContentsMargins(0, 0, 0, 0)
        boxes = {}
        for k, label in enumerate(offered):
            boxes[label.id] = QCheckBox(label_text(label), checked=label.id in value)
            boxes[label.id].setStyleSheet(f"color:{label.color}")
            grid.addWidget(boxes[label.id], k // 3, k % 3)
        return row, lambda: [tag for tag, box in boxes.items() if box.isChecked()]
    if name == "move_seq":
        box = QComboBox()
        for seq in xy_moves:
            box.addItem(f"#{seq}", seq)
        box.setCurrentIndex(max(box.findData(value), 0))
        return box, box.currentData
    if name == "on_sample":
        box = QComboBox()
        box.addItem("the sample", True)
        box.addItem("the sample plate (off the sample)", False)
        box.setCurrentIndex(0 if value else 1)
        return box, box.currentData
    if name == "step_nm":
        row = QWidget()
        grid = QGridLayout(row)
        grid.setContentsMargins(0, 0, 0, 0)
        spins = {}
        for k, direction in enumerate(DIRECTIONS):
            spins[direction] = QDoubleSpinBox(minimum=0.001, maximum=1e6, decimals=3,
                                              value=value[direction], prefix=f"{direction}: ", suffix=" nm")
            grid.addWidget(spins[direction], k // 2, k % 2)
        return row, lambda: {direction: spin.value() for direction, spin in spins.items()}
    if name == "simulated":
        box = QCheckBox(checked=value)
        return box, box.isChecked
    raise ValueError(f"no editor for {name}")


class ChainButton(QToolButton):
    """Keeps width and height in proportion while pressed: a chain, whole or broken,
    with a bracket to the two fields on its left."""

    def __init__(self, checked):
        super().__init__(checkable=True, checked=checked)
        self.setFixedWidth(24)
        self.setSizePolicy(self.sizePolicy().horizontalPolicy(), self.sizePolicy().Expanding)
        self.setToolTip("Keep the aspect ratio: the height follows the width")
        self.setStyleSheet("QToolButton { border: none; }")

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = QColor("#1f6fb4" if self.isChecked() else "#9aa0a6")
        x, y, h = self.width() / 2, self.height() / 2, self.height()
        painter.setPen(QPen(color, 1.5))
        # the bracket from the middle of the width field to the middle of the height field
        painter.drawLine(QPointF(2, h * 0.25), QPointF(x, h * 0.25))
        painter.drawLine(QPointF(x, h * 0.25), QPointF(x, y - 9))
        painter.drawLine(QPointF(2, h * 0.75), QPointF(x, h * 0.75))
        painter.drawLine(QPointF(x, h * 0.75), QPointF(x, y + 9))
        gap = 0 if self.isChecked() else 3  # a broken chain lets go
        painter.setPen(QPen(color, 2))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(x - 4, y - 10 - gap, 8, 11), 4, 4)
        painter.drawRoundedRect(QRectF(x - 4, y - 1 + gap, 8, 11), 4, 4)


class ImageFields(QWidget):
    """The picture of an image event and where it goes.

    Intent (2026-12-22): choose an image on disk, drop it here, or paste a
    screenshot; "just show a preview of the image [...] small [...] not rotated
    and stretched"; then position, width, height and rotation. Every change is
    passed to on_change, so the map can show the image as it will be.
    Follow-up: "to the right of width and height [...] a link that signifies keep
    aspect (this chain thingy)": locked, the height follows the width in the ratio
    they had; unlocked, the ratio follows both. "when imported, the dimension x is
    set to 100 nm and y is set according to aspect" (the picture's)."""

    PREVIEW_px = 120

    def __init__(self, values, on_change, editing=False, keep_aspect=True, on_keep_aspect=None):
        super().__init__()
        self.values_now = dict(values)  # field name -> value, of an Image event
        self.on_change = on_change
        self.editing = editing  # editing: no paste, and a new picture keeps the width
        self.aspect = values["height_nm"] / values["width_nm"]  # height per width
        self.setAcceptDrops(True)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)

        self.preview = QLabel(alignment=Qt.AlignCenter)
        self.preview.setFixedSize(self.PREVIEW_px, self.PREVIEW_px)
        self.preview.setStyleSheet("border: 1px dashed #9aa0a6; color: #777;")
        self.name_label = QLabel(wordWrap=True)
        sources = QVBoxLayout()
        sources.addWidget(QPushButton("Choose file", clicked=self.choose_file))
        if not editing:
            sources.addWidget(QPushButton("Paste", clicked=self.paste))
        sources.addWidget(QLabel("<small>or drop a picture here</small>"))
        sources.addWidget(self.name_label)
        sources.addStretch()
        row = QHBoxLayout()
        row.addWidget(self.preview)
        row.addLayout(sources, stretch=1)
        grid.addWidget(QLabel("picture"), 0, 0, Qt.AlignTop)
        grid.addLayout(row, 0, 1, 1, 2)

        self.layer_box = QComboBox()
        self.layer_box.addItem("foreground (scan images)", "foreground")
        self.layer_box.addItem("background", "background")
        self.layer_box.setCurrentIndex(self.layer_box.findData(values["layer"]))
        grid.addWidget(QLabel("layer"), 1, 0)
        grid.addWidget(self.layer_box, 1, 1, 1, 2)
        self.spins = {}
        for row_index, (name, text, unit, low) in enumerate(
                (("dx_nm", "x from the tip", "nm", -1e9), ("dy_nm", "y from the tip", "nm", -1e9),
                 ("width_nm", "width", "nm", 0.001), ("height_nm", "height", "nm", 0.001),
                 ("rotation_deg", "rotation", "°", -360)), start=2):
            spin = QDoubleSpinBox(minimum=low, maximum=1e9 if unit == "nm" else 360, decimals=1,
                                  value=values[name], suffix=f" {unit}")
            if name == "rotation_deg":
                spin.setWrapping(True)
                spin.setToolTip("counterclockwise, about the centre")
            grid.addWidget(QLabel(text), row_index, 0)
            grid.addWidget(spin, row_index, 1)
            self.spins[name] = spin
        # Intent (2026-12-22): "the rotating knob is nice also add it to the picture
        # rotation". Its pointer shows where the top of the picture points.
        self.dial = QDial(minimum=0, maximum=359, wrapping=True, notchesVisible=True)
        self.dial.setFixedSize(64, 64)
        self.dial.setToolTip("Turn to rotate the picture: the pointer shows its top")
        self.dial.setValue(self.dial_value(values["rotation_deg"]))
        self.dial.valueChanged.connect(lambda value: self.spins["rotation_deg"].setValue(((180 - value) + 180) % 360 - 180))
        self.spins["rotation_deg"].valueChanged.connect(self.rotation_changed)
        grid.addWidget(self.dial, 7, 1)
        self.chain = ChainButton(keep_aspect)
        grid.addWidget(self.chain, 4, 2, 2, 1)  # beside width and height
        grid.setColumnStretch(1, 1)

        for name in ("dx_nm", "dy_nm", "rotation_deg"):
            self.spins[name].valueChanged.connect(self.changed)
        self.spins["width_nm"].valueChanged.connect(self.width_changed)
        self.spins["height_nm"].valueChanged.connect(self.height_changed)
        self.chain.toggled.connect(self.chain_toggled)
        self.chain.toggled.connect(on_keep_aspect or (lambda on: None))
        self.layer_box.currentIndexChanged.connect(self.layer_changed)
        self.spins["height_nm"].setEnabled(not keep_aspect)
        self.show_picture()

    @staticmethod
    def dial_value(rotation_deg):
        """A dial's 0 is at its bottom and grows clockwise; at rotation 0 the top
        of the picture points up, where the dial's 180 is."""
        return round(180 - rotation_deg) % 360

    def rotation_changed(self, rotation_deg):
        if self.dial.value() != self.dial_value(rotation_deg):
            self.dial.blockSignals(True)
            self.dial.setValue(self.dial_value(rotation_deg))
            self.dial.blockSignals(False)

    def values(self):
        values = dict(self.values_now, layer=self.layer_box.currentData())
        values.update({name: spin.value() for name, spin in self.spins.items()})
        return values

    def has_picture(self):
        return bool(self.values_now["image"])

    def set_size(self, width_nm):
        """Width as given, height from it by the aspect ratio."""
        for name, value in (("width_nm", width_nm), ("height_nm", width_nm * self.aspect)):
            self.spins[name].blockSignals(True)
            self.spins[name].setValue(value)
            self.spins[name].blockSignals(False)

    def width_changed(self):
        if self.chain.isChecked():
            self.set_size(self.spins["width_nm"].value())
        else:
            self.height_changed()
        self.changed()

    def height_changed(self):
        if not self.chain.isChecked():
            self.aspect = self.spins["height_nm"].value() / self.spins["width_nm"].value()
        self.changed()

    def chain_toggled(self, locked):
        self.aspect = self.spins["height_nm"].value() / self.spins["width_nm"].value()
        self.spins["height_nm"].setEnabled(not locked)

    def set_picture(self, picture):
        name, image, image_format = picture
        self.values_now.update(name=name, image=image, image_format=image_format)
        picture_px = pixmap(image)
        self.aspect = picture_px.height() / picture_px.width()
        # a new picture is as wide as the layer's default; a replaced one keeps its width
        width_nm = self.spins["width_nm"].value() if self.editing else IMAGE_SIZE_nm[self.layer_box.currentData()]
        self.set_size(width_nm)
        self.show_picture()
        self.changed()

    def show_picture(self):
        if self.has_picture():
            self.preview.setPixmap(pixmap(self.values_now["image"]).scaled(
                self.PREVIEW_px - 4, self.PREVIEW_px - 4, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.name_label.setText(self.values_now["name"])
        else:
            self.preview.setText("no picture yet")

    def layer_changed(self):
        """A width still at the other layer's default takes this layer's."""
        layer = self.layer_box.currentData()
        other = next(name for name in IMAGE_SIZE_nm if name != layer)
        if math.isclose(self.spins["width_nm"].value(), IMAGE_SIZE_nm[other]):
            self.set_size(IMAGE_SIZE_nm[layer])
        self.changed()

    def changed(self):
        if self.has_picture():
            self.on_change(self.values())

    def choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a picture", "",
                                              "Pictures (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff)")
        if path:
            self.load(lambda: from_file(path))

    def paste(self):
        picture = from_mime(QApplication.clipboard().mimeData())
        if picture is None:
            QMessageBox.information(self, "Paste", "There is no picture on the clipboard.")
        else:
            self.set_picture(picture)

    def load(self, read):
        try:
            self.set_picture(read())
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Picture", str(error))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() or event.mimeData().hasImage():
            event.acceptProposedAction()

    def dropEvent(self, event):
        picture = from_mime(event.mimeData())
        if picture is None:
            QMessageBox.warning(self, "Picture", "That is not a picture.")
        else:
            self.set_picture(picture)


class ArrowFields(QWidget):
    """Where an arrow points, from which direction and how far, its color,
    thickness and label. Every change is passed to on_change, so the map shows
    the arrow as it will be.

    Intent (2026-12-22): "arrow that has angle, length, color, thickness, and a
    label that can be set. default color black, no annotation, pointing towards top
    of screen. it should also live update when it is created, so the rotation can
    be nicely set." The dial turns with the arrow: its pointer points the same way."""

    def __init__(self, values, on_change):
        super().__init__()
        self.on_change = on_change
        self.color = values["color"]
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.spins = {}
        for name, text, unit, low, high in (("dx_nm", "points at x from the tip", "nm", -1e9, 1e9),
                                            ("dy_nm", "points at y from the tip", "nm", -1e9, 1e9),
                                            ("length_nm", "length", "nm", 0.1, 1e9),
                                            ("width_px", "thickness", "px", 0.5, 30)):
            spin = QDoubleSpinBox(minimum=low, maximum=high, decimals=1, value=values[name], suffix=f" {unit}")
            spin.valueChanged.connect(self.changed)
            form.addRow(text, spin)
            self.spins[name] = spin

        self.angle_spin = QDoubleSpinBox(minimum=0, maximum=360, decimals=1, wrapping=True, suffix=" °",
                                         value=values["angle_deg"] % 360)
        self.angle_spin.setToolTip("Direction it points: counterclockwise from x+, 90° is up")
        self.dial = QDial(minimum=0, maximum=359, wrapping=True, notchesVisible=True)
        self.dial.setFixedSize(64, 64)
        self.dial.setToolTip("Turn to point the arrow")
        self.dial.setValue(self.dial_value(self.angle_spin.value()))
        self.dial.valueChanged.connect(lambda value: self.angle_spin.setValue((270 - value) % 360))
        self.angle_spin.valueChanged.connect(self.angle_changed)
        form.insertRow(2, "direction", self.angle_spin)
        form.insertRow(3, "", self.dial)

        self.color_button = QPushButton(clicked=self.pick_color)
        LabelsDialog.show_color(self.color_button, self.color)
        form.addRow("color", self.color_button)
        self.label_edit = QLineEdit(values["label"], placeholderText="none")
        self.label_edit.textChanged.connect(self.changed)
        form.addRow("label", self.label_edit)

    @staticmethod
    def dial_value(angle_deg):
        """A dial's 0 is at its bottom and grows clockwise; the angle starts at x+
        and grows counterclockwise. This way the dial's pointer shows the direction."""
        return round(270 - angle_deg) % 360

    def angle_changed(self, angle_deg):
        if self.dial.value() != self.dial_value(angle_deg):
            self.dial.blockSignals(True)
            self.dial.setValue(self.dial_value(angle_deg))
            self.dial.blockSignals(False)
        self.changed()

    def pick_color(self):
        color = QColorDialog.getColor(QColor(self.color), self, "Arrow color")
        if color.isValid():
            self.color = color.name()
            LabelsDialog.show_color(self.color_button, self.color)
            self.changed()

    def values(self):
        values = {name: spin.value() for name, spin in self.spins.items()}
        return dict(values, angle_deg=self.angle_spin.value(), color=self.color, label=self.label_edit.text().strip())

    def changed(self):
        self.on_change(self.values())


class CalibrationFields(QWidget):
    """The step length of the walker in each direction, each with a knob.

    Intent (2026-12-22): "the calibration when double clicked has turning knobs
    for all 6 calibrations that live update the main panel so pasted images can
    be visually matched". A knob turns without end: a whole turn clockwise
    doubles the step, counterclockwise halves it; the box under it takes exact
    numbers. Every change is passed to on_change."""

    def __init__(self, values, on_change):
        super().__init__()
        self.on_change = on_change
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        self.spins, self.dials, self.last = {}, {}, {}
        for k, direction in enumerate(DIRECTIONS):  # columns x, y, z; rows + and −
            cell = QVBoxLayout()
            cell.addWidget(QLabel(f"<b>{direction}</b>", alignment=Qt.AlignCenter))
            dial = QDial(minimum=0, maximum=359, wrapping=True, notchesVisible=True)
            dial.setFixedSize(56, 56)
            dial.setToolTip(f"Turn to change the step length {direction}: a whole turn doubles or halves it")
            self.last[direction] = dial.value()
            dial.valueChanged.connect(lambda value, direction=direction: self.turned(direction, value))
            spin = QDoubleSpinBox(minimum=0.001, maximum=1e6, decimals=2, value=values["step_nm"][direction],
                                  suffix=" nm")
            spin.setToolTip(f"nm per step {direction}")
            spin.valueChanged.connect(self.changed)
            cell.addWidget(dial, alignment=Qt.AlignCenter)
            cell.addWidget(spin)
            grid.addLayout(cell, k % 2, k // 2)
            self.dials[direction], self.spins[direction] = dial, spin
        grid.addWidget(QLabel("<small>nm per step. A whole turn of a knob doubles the step, or halves it "
                              "the other way; the map follows at once.</small>", wordWrap=True), 2, 0, 1, 3)

    def turned(self, direction, value):
        turn_deg = (value - self.last[direction] + 180) % 360 - 180  # the short way round
        self.last[direction] = value
        self.spins[direction].setValue(self.spins[direction].value() * 2 ** (turn_deg / 360))

    def values(self):
        return {"step_nm": {direction: spin.value() for direction, spin in self.spins.items()}}

    def changed(self):
        self.on_change(self.values())


class EditDialog(QDialog):
    """All parameters of one event of the timeline.

    Intent (2026-12-21): "if a certain event is selected in timeline we can
    press edit: and all parameters can be updated." When and where it happened
    stay."""

    def __init__(self, parent, event, labels, xy_moves, preview=None, image_options=None):
        super().__init__(parent, windowTitle=f"Edit #{event.seq}")
        self.event = event
        self.readers = {}  # field name -> function giving the value in the dialog
        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SetFixedSize)  # as big as the fields shown need
        layout.addWidget(QLabel(f"<b>#{event.seq}</b> {timestamp(event)}: {describe(event)}"))
        names = [f.name for f in fields(event) if f.name not in FIXED_FIELDS]
        if isinstance(event, Image):
            # "the edit event for that should also give the same options to replace
            # image (no copy paste here), change position, rotation, width etc."
            image_fields = ImageFields({name: getattr(event, name) for name in names},
                                       lambda values: preview(Image, values), editing=True, **(image_options or {}))
            self.readers = {name: lambda name=name: image_fields.values()[name] for name in names}
            layout.addWidget(image_fields)
        elif isinstance(event, Arrow):
            arrow_fields = ArrowFields({name: getattr(event, name) for name in names},
                                       lambda values: preview(Arrow, values))
            self.readers = {name: lambda name=name: arrow_fields.values()[name] for name in names}
            layout.addWidget(arrow_fields)
        elif isinstance(event, Calibration):
            calibration_fields = CalibrationFields({"step_nm": event.step_nm},
                                                   lambda values: preview(Calibration, values))
            self.readers = {"step_nm": lambda: calibration_fields.values()["step_nm"]}
            layout.addWidget(calibration_fields)
        else:
            form = QFormLayout()
            for name in names:
                widget, self.readers[name] = field_editor(event, name, getattr(event, name), labels, xy_moves)
                form.addRow(FIELD_TEXTS.get(name, name), widget)
            layout.addLayout(form)
        layout.addWidget(QLabel("<small>The change is recorded in the history; the old values stay in "
                                "the file.</small>", wordWrap=True))
        layout.addWidget(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
                                          accepted=self.accept, rejected=self.reject))

    def changes(self):
        """The fields whose value was changed."""
        changed = {}
        for name, read in self.readers.items():
            old, new = getattr(self.event, name), read()
            if isinstance(old, float) and isinstance(new, float):
                same = math.isclose(old, new, abs_tol=1e-3)
            elif isinstance(old, dict):
                same = all(math.isclose(old[key], new[key], abs_tol=1e-3) for key in old)
            else:
                same = old == new
            if not same:
                changed[name] = new
        return changed


# What can be added by hand, the first one being the default.
# Intent (2026-12-22): "make the image (default) and arrow on top of the dropdown".
ADDABLE = {"image": Image, "arrow": Arrow, "walker calibration": Calibration, "approach stopped": ApproachStop,
           "approach steps": ApproachSteps, "move": Move, "annotation": Annotate, "crash": Crash}


def event_icon(kind):
    """A small picture for each kind of event in the Add list.

    Intent (2026-12-22): "add symbols for each event in the dropdown so it is
    visually appealing"; they are the map's own symbols where it has them."""
    picture = QPixmap(22, 22)
    picture.fill(Qt.transparent)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(11, 11)
    painter.setPen(Qt.NoPen)
    if kind is Image:  # a framed landscape
        painter.setPen(QPen(QColor("#555555"), 1.2))
        painter.setBrush(QColor("#d7e6f5"))
        painter.drawRect(QRectF(-9, -7, 18, 14))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#2ca02c"))
        painter.drawPolygon(QPolygonF([QPointF(-8, 6), QPointF(-2, -2), QPointF(3, 4), QPointF(5, 1), QPointF(8, 6)]))
        painter.setBrush(QColor("#f0b400"))
        painter.drawEllipse(QPointF(4, -3), 2, 2)
    elif kind is Arrow:
        painter.setPen(QPen(Qt.black, 2.5))
        painter.drawLine(QPointF(-7, 7), QPointF(3, -3))
        painter.setPen(Qt.NoPen)
        painter.setBrush(Qt.black)
        painter.drawPath(arrow_head(-45, 0.55).translated(8, -8))
    elif kind is Calibration:  # a ruler
        painter.setBrush(QColor(CALIBRATION_COLOR))
        painter.drawPath(ruler_path(20, 9))
    elif kind is ApproachStop:  # the map's black dot
        painter.setBrush(Qt.black)
        painter.drawEllipse(QPointF(0, 0), 5, 5)
    elif kind is ApproachSteps:  # steps down toward the surface
        painter.setPen(QPen(QColor("#555555"), 2))
        painter.drawLine(QPointF(-8, 8), QPointF(8, 8))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#1f6fb4"))
        for y in (-8, -3):
            painter.drawPolygon(QPolygonF([QPointF(-5, y), QPointF(5, y), QPointF(0, y + 5)]))
    elif kind is Move:  # a cross of arrows
        painter.setBrush(QColor("#1f6fb4"))
        for angle_deg in (0, 90, 180, 270):
            painter.drawPath(arrow_head(angle_deg, 0.4).translated(
                9 * math.cos(math.radians(angle_deg)), 9 * math.sin(math.radians(angle_deg))))
        painter.setPen(QPen(QColor("#1f6fb4"), 1.5))
        painter.drawLine(QPointF(-6, 0), QPointF(6, 0))
        painter.drawLine(QPointF(0, -6), QPointF(0, 6))
    elif kind is Annotate:  # the smile of a clean spot
        painter.setBrush(QColor("#2ca02c"))
        painter.drawPath(face_path(9, happy=True))
    elif kind is Crash:  # the map's red star
        painter.setBrush(QColor("#d62728"))
        painter.drawPath(star_path(10))
    painter.end()
    return QIcon(picture)


class AddEventDialog(QDialog):
    """Intent (2026-12-21): "add event feature to manually modify timeline.
    then default dropdown in the popup: 'after selected', 'approach stopped'.
    depending on what event is selected there is a lower part of the popup that
    changes dynamically based on the variables this event needs."

    places: {"after selected": (after_seq, timeline index), ...}, the possible
    ones. prepare(kind, index): a draft event of that kind with values that fit
    there (for an image, a dict of them), and the labels and x/y moves of that
    point. An image starts with `picture` if given, and is shown on the map
    through preview(values or None) while it is set up."""

    def __init__(self, parent, places, prepare, kind=None, picture=None, preview=None, image_options=None):
        super().__init__(parent, windowTitle="Add an event")
        self.places, self.prepare = places, prepare
        self.image_options = image_options or {}
        self.picture, self.preview_at = picture, preview or (lambda kind, values, before: None)
        self.image_fields = self.arrow_fields = self.calibration_fields = None
        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SetFixedSize)  # as big as the fields shown need
        top = QFormLayout()
        self.place_box = QComboBox()
        self.place_box.addItems(places)
        self.kind_box = QComboBox()
        for name, kind_class in ADDABLE.items():
            self.kind_box.addItem(event_icon(kind_class), name)
        if kind:
            self.kind_box.setCurrentText(kind)
        # Intent (2026-12-22): "add event popup should show the event above the where"
        top.addRow("event", self.kind_box)
        top.addRow("where", self.place_box)
        layout.addLayout(top)
        self.fields_box = QGroupBox()
        self.fields_form = QFormLayout(self.fields_box)
        layout.addWidget(self.fields_box)
        layout.addWidget(QLabel("<small>For what cartographer did not see, e.g. an approach or a move made "
                                "in Nanonis. It is marked as added later; Delete takes it out again.</small>",
                                wordWrap=True))
        layout.addWidget(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
                                          accepted=self.accept, rejected=self.reject))
        self.place_box.currentTextChanged.connect(self.show_fields)
        self.kind_box.currentTextChanged.connect(self.show_fields)
        self.show_fields()

    def show_fields(self):
        """The lower part: the fields of the chosen event, filled to fit the place."""
        if self.image_fields and self.image_fields.has_picture():
            self.picture = tuple(self.image_fields.values()[name] for name in ("name", "image", "image_format"))
        while self.fields_form.rowCount():
            self.fields_form.removeRow(0)
        self.image_fields = self.arrow_fields = self.calibration_fields = None
        self.preview(None, None)
        _, index = self.places[self.place_box.currentText()]
        kind = ADDABLE[self.kind_box.currentText()]
        self.draft, labels, xy_moves = self.prepare(kind, index)
        self.kind = kind
        self.fields_box.setTitle(self.kind_box.currentText())
        self.readers = {}
        if kind is Image:
            self.image_fields = ImageFields(self.draft, lambda values: self.preview(Image, values), **self.image_options)
            self.fields_form.addRow(self.image_fields)
            if self.picture:
                self.image_fields.set_picture(self.picture)
        elif kind is Arrow:
            self.arrow_fields = ArrowFields(self.draft, lambda values: self.preview(Arrow, values))
            self.fields_form.addRow(self.arrow_fields)
            self.arrow_fields.changed()  # it shows on the map at once
        elif kind is Calibration:
            self.calibration_fields = CalibrationFields(self.draft, lambda values: self.preview(Calibration, values))
            self.fields_form.addRow(self.calibration_fields)
        else:
            for name in (f.name for f in fields(self.draft) if f.name not in FIXED_FIELDS):
                widget, self.readers[name] = field_editor(self.draft, name, getattr(self.draft, name), labels, xy_moves)
                self.fields_form.addRow(FIELD_TEXTS.get(name, name), widget)
        self.adjustSize()

    def preview(self, kind, values):
        """Show it on the map where it would go: at the place chosen."""
        self.preview_at(kind, values, self.places[self.place_box.currentText()][1])

    def accept(self):
        if self.image_fields and not self.image_fields.has_picture():
            QMessageBox.information(self, "Add an image", "Choose, drop or paste a picture first.")
            return
        super().accept()

    def done(self, result):
        self.preview(None, None)  # it is drawn for real once it is recorded
        super().done(result)

    def new_event(self):
        after_seq, _ = self.places[self.place_box.currentText()]
        if self.image_fields:
            return Image(**self.image_fields.values(), after_seq=after_seq)
        if self.arrow_fields:
            return Arrow(**self.arrow_fields.values(), after_seq=after_seq)
        if self.calibration_fields:
            return Calibration(**self.calibration_fields.values(), after_seq=after_seq)
        values = {name: read() for name, read in self.readers.items()}
        return type(self.draft)(**values, after_seq=after_seq)


class LayerTree(QTreeWidget):
    """The map layers, top one first, each with a tick to show it; some open
    (with the arrow before their name) to a slider for their opacity.

    Intent (2026-12-22): "layers can be reordered with drag and drop, similar to
    layers in photoshop or gimp". Later: "add some opacity to background and
    foreground image layers. make for background 60% default. also for
    annotations, sample. it should be a slider below that appears with > symbol
    of the respective layer names."

    A layer is moved here, not by Qt, which would drop the sliders of moved rows
    (and could make one layer the child of another); a moved slider is made anew."""

    def __init__(self, top_first, hidden, opacity, on_change):
        super().__init__(headerHidden=True)
        self.opacity = dict(opacity)  # layer -> 0..1, for the layers that have a slider
        self.on_change = on_change
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setToolTip("Drag a layer up or down; the one on top is drawn on top.\n"
                        "The tick shows it; the arrow opens its opacity.")
        for layer in top_first:
            item = QTreeWidgetItem([layer])
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled)
            item.setCheckState(0, Qt.Unchecked if layer in hidden else Qt.Checked)
            if layer in self.opacity:
                QTreeWidgetItem(item).setFlags(Qt.ItemIsEnabled)  # the row of its slider
            self.addTopLevelItem(item)
        self.attach_sliders()
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.itemChanged.connect(lambda *_: self.on_change())

    def attach_sliders(self):
        for row in range(self.topLevelItemCount()):
            item = self.topLevelItem(row)
            if item.childCount():
                self.setItemWidget(item.child(0), 0, self.slider(item.text(0)))

    def slider(self, layer):
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 4, 0)
        slider = QSlider(Qt.Horizontal, minimum=0, maximum=100, value=round(100 * self.opacity[layer]))
        slider.setToolTip(f"Opacity of the {layer}")
        percent = QLabel(f"{slider.value()} %")
        percent.setFixedWidth(QFontMetrics(percent.font()).horizontalAdvance("100 %") + 4)

        def changed(value):
            self.opacity[layer] = value / 100
            percent.setText(f"{value} %")
            self.on_change()

        slider.valueChanged.connect(changed)
        line.addWidget(slider, stretch=1)
        line.addWidget(percent)
        return row

    def dropEvent(self, event):
        source = self.currentItem()
        target = self.itemAt(event.pos())
        if target is not None and target.parent() is not None:  # a slider row: below its layer
            target, below = target.parent(), True
        elif target is None:  # under the last layer
            target, below = self.topLevelItem(self.topLevelItemCount() - 1), True
        else:
            below = event.pos().y() > self.visualItemRect(target).center().y()
        # the move is made here; Qt is told nothing moved, so it removes nothing
        event.setDropAction(Qt.IgnoreAction)
        event.accept()
        if source is None or source.parent() is not None or target is source:
            return
        expanded = source.isExpanded()
        self.takeTopLevelItem(self.indexOfTopLevelItem(source))
        self.insertTopLevelItem(self.indexOfTopLevelItem(target) + below, source)
        source.setExpanded(expanded)
        self.setCurrentItem(source)
        if source.childCount():  # its slider went with the old row; the others stay
            self.setItemWidget(source.child(0), 0, self.slider(source.text(0)))
        self.doItemsLayout()  # the sliders follow their rows at once
        self.on_change()

    def top_first(self):
        return [self.topLevelItem(row).text(0) for row in range(self.topLevelItemCount())]

    def hidden(self):
        return [item.text(0) for item in map(self.topLevelItem, range(self.topLevelItemCount()))
                if item.checkState(0) != Qt.Checked]


class PanelHandle(QSplitterHandle):
    """The divider next to a side panel, with a triangle: a click opens or
    closes the panel; a drag does too, as the panel snaps open or shut."""

    def __init__(self, orientation, splitter):
        super().__init__(orientation, splitter)
        self.pressed_x = None
        self.setToolTip("Click to open or close the panel, or drag it")

    def mousePressEvent(self, event):
        self.pressed_x = event.globalPos().x()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self.pressed_x is not None and abs(event.globalPos().x() - self.pressed_x) < 3:  # a click
            side = self.splitter().side(self)
            self.splitter().set_open(side, not self.splitter().is_open(side))
        self.pressed_x = None

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        side = self.splitter().side(self)
        # it points the way the panel would go: in when open, out when shut
        left = (side == "left") == self.splitter().is_open(side)
        x, y = self.width() / 2, self.height() / 2
        tip, back = (x - 3, x + 3) if left else (x + 3, x - 3)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#777777"))
        painter.drawPolygon(QPolygonF([QPointF(tip, y), QPointF(back, y - 7), QPointF(back, y + 7)]))


class PanelSplitter(QSplitter):
    """Left panel, middle, right panel. A side panel has one width: it is open
    or shut, nothing in between.

    Intent (2026-12-22): "instead of these (x) panels make it like the draggable
    ones before but only close it and open it (either with that triangle thingy
    or dragging it to the right and left will snap into one position)"."""

    def __init__(self, left, middle, right, on_change):
        super().__init__(Qt.Horizontal)
        for widget in (left, middle, right):
            self.addWidget(widget)
        self.setCollapsible(1, False)
        self.setStretchFactor(1, 1)
        self.setHandleWidth(12)
        self.on_change = on_change
        self.was_open = {"left": True, "right": True}
        self.splitterMoved.connect(lambda *_: self.moved())

    def createHandle(self):
        return PanelHandle(self.orientation(), self)

    def side(self, handle):
        return "left" if handle is self.handle(1) else "right"

    def panel_index(self, side):
        return 0 if side == "left" else 2

    def is_open(self, side):
        return self.sizes()[self.panel_index(side)] > 0

    def set_open(self, side, open_):
        sizes = self.sizes()
        index = self.panel_index(side)
        width = self.widget(index).minimumWidth() if open_ else 0
        sizes[1] += sizes[index] - width
        sizes[index] = width
        self.setSizes(sizes)
        self.moved()

    def moved(self):
        for side in ("left", "right"):
            if self.is_open(side) != self.was_open[side]:
                self.was_open[side] = self.is_open(side)
                self.on_change(side, self.was_open[side])
        for i in (1, 2):
            self.handle(i).update()


class LabelsDialog(QDialog):
    """Intent (2026-12-21): "a button that opens a customization panel that
    allows a color, a label, emoji. color is default black. emoji not required.
    [...] we can hide old labels, meaning they still exist but don't show up in
    the UI." Labels are never removed, only hidden, so annotations keep theirs."""

    def __init__(self, parent, labels):
        super().__init__(parent, windowTitle="Labels")
        self.labels = [replace(label) for label in labels]
        self.rows = []  # (label, emoji edit, name edit, hidden box)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "Labels for annotations. A change is recorded in the history: looking back "
            "shows the labels of then.<br><small>Hidden labels are not offered for new "
            "annotations, but stay in the history and on the map.</small>", wordWrap=True))
        self.grid = QGridLayout()
        for column, title in enumerate(("emoji", "name", "color", "hide")):
            self.grid.addWidget(QLabel(f"<b>{title}</b>"), 0, column)
        for label in self.labels:
            self.add_row(label)
        layout.addLayout(self.grid)
        layout.addWidget(QPushButton("Add label", clicked=self.add_label))
        layout.addWidget(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
                                          accepted=self.accept, rejected=self.reject))
        self.resize(520, self.sizeHint().height())

    def add_row(self, label):
        emoji = QLineEdit(label.emoji, placeholderText="none", maxLength=8)
        emoji.setFixedWidth(80)
        emoji.setToolTip("Optional. Type or paste an emoji (Windows: Win + . ; macOS: Ctrl + Cmd + Space).")
        name = QLineEdit(label.name, placeholderText="name")
        color = QPushButton()
        color.clicked.connect(lambda: self.pick_color(label, color))
        self.show_color(color, label.color)
        hidden = QCheckBox(checked=label.hidden)
        row = len(self.rows) + 1
        for column, widget in enumerate((emoji, name, color, hidden)):
            self.grid.addWidget(widget, row, column)
        self.rows.append((label, emoji, name, hidden))
        return name

    def add_label(self):
        label = Label(id="", name="")  # the id is given on OK, from the name
        self.labels.append(label)
        self.add_row(label).setFocus()

    def pick_color(self, label, button):
        color = QColorDialog.getColor(QColor(label.color), self, "Label color")
        if color.isValid():
            label.color = color.name()
            self.show_color(button, label.color)

    @staticmethod
    def show_color(button, color):
        text_color = "white" if QColor(color).lightness() < 140 else "black"
        button.setText(color)
        button.setStyleSheet(f"background:{color}; color:{text_color}; padding:4px 10px;")

    def accept(self):
        for label, emoji, name, hidden in self.rows:
            label.emoji, label.name, label.hidden = emoji.text().strip(), name.text().strip(), hidden.isChecked()
        kept = [label for label in self.labels if label.id or label.name]  # not: added, then left empty
        names = [label.name.casefold() for label in kept]
        if not all(names) or len(set(names)) != len(names):
            QMessageBox.warning(self, "Labels", "Every label needs a name, and the names must differ.")
            return
        self.labels = kept
        ids = {label.id for label in kept}
        for label in kept:
            if not label.id:
                label.id, copy = label.name, 2
                while label.id in ids:  # an old label had this name once
                    label.id, copy = f"{label.name} ({copy})", copy + 1
                ids.add(label.id)
        super().accept()


class MainWindow(QMainWindow):
    def __init__(self, history, config, backend, ui_state_path=UI_STATE_PATH):
        super().__init__()
        self.history = history
        self.config = config
        self.ui_state_path = ui_state_path
        self.ui_state = load_ui_state(ui_state_path)
        self.backend = backend
        self.move = None  # (Move event, start time) while a move runs
        self.queue = []  # moves still to do on the way back
        self.move_timer = QTimer(self, singleShot=True, timeout=self.move_finished)
        self.approach_timer = QTimer(self, interval=500, timeout=self.poll_approach)

        simulated = backend.name == "Simulation"
        # before the timeline is made, so that it starts at now
        history.append(SessionStart(step_nm=dict(config["step_nm"]), simulated=simulated))
        if not any(isinstance(event, Calibration) for event in history.events):
            # a new history is calibrated as the config says, right at its start
            history.append(Calibration(step_nm=dict(config["step_nm"])))
        self.calibration_draft = None  # (Calibration, seq it is an edit of or None, events before it)
        self.redraw_timer = QTimer(self, singleShot=True, interval=30, timeout=self.refresh)
        self.events = arrange(history.events)  # the timeline as shown and replayed
        self.timeline = Timeline(self.events)

        self.map = MapView(config, on_approach_clicked=self.view_seq, on_double_clicked=self.edit_seq)
        self.view3d = View3D(config)
        self.events_tree = QTreeWidget(headerHidden=True, uniformRowHeights=True)
        self.events_tree.currentItemChanged.connect(
            lambda item, _: self.view(item.data(0, TIMELINE_INDEX)) if item is not None else None)
        self.events_tree.itemCollapsed.connect(self.bundle_closed)
        self.events_tree.itemDoubleClicked.connect(  # on a bundle it opens or closes, as usual
            lambda item, _: self.edit_selected() if item.childCount() == 0 else None)
        self.event_items = []  # the row of each event of the timeline
        for keys in (QKeySequence.Delete, QKeySequence(Qt.Key_Backspace)):
            QShortcut(keys, self.events_tree, activated=self.delete_selected, context=Qt.WidgetShortcut)
        # STOP is reachable even with the controls panel hidden
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self.stop)
        # Intent (2026-12-22): "when you paste ctrl-v or apple-v an image with the program
        # in foreground it should launch this add". A text field being typed in keeps
        # its own paste: Qt gives it the keys first.
        QShortcut(QKeySequence.Paste, self, activated=self.paste_image)
        self.tag_boxes = {}  # label id -> check box
        # sizes in units of the font's line height, so they grow with it (e.g. on Windows
        # at 125 or 150 % display scaling) instead of cutting things off
        self.em = self.fontMetrics().height()
        self.offered_labels = None  # the labels the check boxes were made for
        self.build_layout(simulated)
        self.map.scene().sigMouseMoved.connect(self.show_cursor_position)
        self.show_cursor_position(None)
        self.fill_events_list()
        self.refresh()

    # --- layout --------------------------------------------------------------

    def build_layout(self, simulated):
        # Intent: the 3D view "left to the history panel [...] small [...] 1/3 of width"
        bottom = QSplitter(Qt.Horizontal)
        view3d_box = QGroupBox("3D")
        QVBoxLayout(view3d_box).addWidget(self.view3d)
        bottom.addWidget(view3d_box)
        bottom.addWidget(self.timeline_box())
        bottom.setSizes([330, 670])
        bottom.setStretchFactor(0, 1)
        bottom.setStretchFactor(1, 2)
        center = QSplitter(Qt.Vertical)
        center.addWidget(self.map)
        center.addWidget(bottom)
        center.setSizes([630, 310])

        # Intent (2026-12-22): "move the view stuff to a left column [...] move the
        # sample stuff [...] in the top of the new left panel with layers. just make
        # the left panel not too wide." And "make the right panel not stretchy and
        # toggleable": side panels of one width, opened and shut at their dividers
        # or from the View menu.
        left = self.left_panel()
        controls = QWidget()
        column = QVBoxLayout(controls)
        if simulated:
            banner = QLabel("SIMULATION: no hardware moves", wordWrap=True)
            banner.setStyleSheet("background:#ffb000; font-weight:bold; padding:6px;")
            column.addWidget(banner)
        rules = QLabel("Move and approach <b>only with these buttons</b>, never in Nanonis. "
                       "<a href='#'>Why?</a>", wordWrap=True)
        rules.linkActivated.connect(lambda _: QMessageBox.information(self, "How to use cartographer", RULES))
        column.addWidget(rules)
        column.addWidget(self.status_box())
        column.addWidget(self.move_box())
        column.addWidget(self.approach_box())
        column.addWidget(self.annotate_box())
        column.addStretch()
        self.controls = controls
        self.controls_scroll = scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(controls)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.NoFrame)
        self.right_panel = scroll
        self.show_tag_boxes(self.timeline.state.labels)  # sets the width of the controls

        self.panels = PanelSplitter(left, center, scroll, self.panel_toggled)
        self.setCentralWidget(self.panels)
        view = self.menuBar().addMenu("View")
        self.panel_actions = {}
        for side, text, keys in (("left", "Sample and layers", "Ctrl+1"), ("right", "Controls", "Ctrl+2")):
            action = view.addAction(text, lambda side=side: self.panels.set_open(side, not self.panels.is_open(side)),
                                    QKeySequence(keys))
            action.setCheckable(True)
            action.setChecked(True)
            self.panel_actions[side] = action
        view.addSeparator()
        view.addAction("Fit the map", self.map.fit, QKeySequence("Ctrl+0"))
        # Intent (2026-12-23): "make the window bigger on startup anyway": most of the screen
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        width_px, height_px = round(0.92 * screen.width()), round(0.92 * screen.height())
        # (setGeometry, as self.move is the move of the walker)
        self.setGeometry(screen.x() + (screen.width() - width_px) // 2, screen.y() + (screen.height() - height_px) // 2,
                         width_px, height_px)
        self.panels.setSizes([left.minimumWidth(), self.width() - left.minimumWidth() - scroll.minimumWidth(),
                              scroll.minimumWidth()])
        for side in ("left", "right"):
            if not self.ui_state.get(f"{side}_panel", True):
                self.panels.set_open(side, False)

    def panel_toggled(self, side, open_):
        self.panel_actions[side].setChecked(open_)
        self.remember(**{f"{side}_panel": open_})

    def left_panel(self):
        panel = QWidget()
        column = QVBoxLayout(panel)
        column.addWidget(self.sample_box())
        layers_box = QGroupBox("Map layers")
        layers = QVBoxLayout(layers_box)
        default = list(reversed(LAYERS))  # top first, as listed
        top_first = merged_layer_order(self.ui_state.get("layers", default), default)
        # layers this window has not seen before start as they should, e.g. calibrations hidden
        seen = self.ui_state.get("layers", [])
        hidden = self.ui_state.get("hidden_layers", []) + [layer for layer in HIDDEN_AT_FIRST if layer not in seen]
        opacity = dict(LAYER_OPACITY, **self.ui_state.get("layer_opacity", {}))
        self.layer_list = LayerTree(top_first, hidden, opacity, self.layers_changed)
        layers.addWidget(self.layer_list)
        layers.addWidget(QLabel("<small>Drag to reorder; the top one is drawn on top. ▸ opens a layer's "
                                "opacity.</small>", wordWrap=True))
        shape_row = QFormLayout()
        shape = QComboBox()
        shape.addItems(ANNOTATION_SHAPES)
        shape.setCurrentText(self.ui_state.get("annotation_shape", self.map.annotation_shape))
        shape.currentTextChanged.connect(self.set_annotation_shape)
        shape_row.addRow("Shapes", shape)
        layers.addLayout(shape_row)
        layers.addWidget(QPushButton("Fit the map", clicked=self.map.fit))
        column.addWidget(layers_box, stretch=1)  # the list takes the height, so every layer shows
        panel.setFixedWidth(round(11.5 * self.em))
        self.layers_changed(remember=False)
        self.set_annotation_shape(shape.currentText(), remember=False)
        return panel

    def layers_changed(self, remember=True):
        top_first, hidden = self.layer_list.top_first(), self.layer_list.hidden()
        opacity = dict(self.layer_list.opacity)
        self.map.set_layer_order(list(reversed(top_first)))
        for layer in LAYERS:
            self.map.set_layer_visible(layer, layer not in hidden)
            self.map.set_layer_opacity(layer, opacity.get(layer, 1.0))
        self.view3d.set_opacity(opacity)
        if remember:
            self.remember(layers=top_first, hidden_layers=hidden, layer_opacity=opacity)

    def set_annotation_shape(self, shape, remember=True):
        self.map.set_annotation_shape(shape)
        self.view3d.set_square(shape == "square")
        if remember:
            self.remember(annotation_shape=shape)

    def sample_box(self):
        box = QGroupBox("Sample")
        layout = QVBoxLayout(box)
        self.sample_label = QLabel(wordWrap=True)
        layout.addWidget(self.sample_label)
        layout.addWidget(QPushButton("Edit", clicked=self.edit_sample), alignment=Qt.AlignLeft)
        return box

    def status_box(self):
        box = QGroupBox("Tip")
        layout = QVBoxLayout(box)
        self.position_label = QLabel()
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        font.setPointSizeF(self.font().pointSizeF() + 1)
        self.position_label.setFont(font)
        self.on_sample_label = QLabel()
        self.on_sample_label.setToolTip("As the last approach found")
        self.height_label = QLabel()
        self.height_label.setToolTip("Tip height above the plane fitted through the approaches on the "
                                     "sample (see the 3D view). Coarse steps are not precise: an estimate.")
        # Later (2026-12-22): "make ignore z flag default".
        # Intent (2026-12-21): "ignore-z: a tickable flag next to 'ON the sample': it
        # will never ask how many steps it took. it will just be like the Don't
        # know answer from the popup and we can chill."
        self.ignore_z_box = QCheckBox("ignore z", checked=self.ui_state.get("ignore_z", True))
        self.ignore_z_box.setToolTip("Don't ask how many steps an approach took: it is recorded as "
                                     "\"don't know\",\nand the surface is assumed as high as at the "
                                     "nearest earlier approach.\nRemembered for the next start.")
        self.ignore_z_box.toggled.connect(lambda on: self.remember(ignore_z=on))
        sample_row = QHBoxLayout()
        sample_row.addWidget(self.on_sample_label)
        sample_row.addStretch()
        sample_row.addWidget(self.ignore_z_box)
        layout.addWidget(self.position_label)
        layout.addLayout(sample_row)
        layout.addWidget(self.height_label)
        return box

    def move_box(self):
        """Intent (2026-12-22): "make the X+ X- Y+ Y- Z+ Z- buttons nicer with arrows
        (just arrows) and make them non stretchy." Later: "make the steps entry to
        the right of the coarse move buttons and also stop below the steps entry.
        make it a bit thinner"."""
        box = QGroupBox("Coarse move")
        box.setToolTip("One axis at a time")
        layout = QHBoxLayout(box)
        grid = QGridLayout()
        grid.setSpacing(3)
        self.move_buttons = {}
        # Intent (2026-12-23): the buttons "seem longer in height than width, it does not
        # look 4 fold symmetric (cross)". Square, sized by the font (which Windows scales
        # with the display), and the middle of the cross exactly as big as a button.
        side_px = round(1.85 * self.em)
        for direction, arrow, row, col, tip in (
                ("y+", "↑", 0, 1, "y+"), ("x-", "←", 1, 0, "x−"), ("x+", "→", 1, 2, "x+"), ("y-", "↓", 2, 1, "y−"),
                ("z+", "↑", 0, 4, "z+: retract, away from the sample"), ("z-", "↓", 2, 4, "z−: toward the sample")):
            button = QPushButton(arrow, clicked=lambda _, d=direction: self.start_move(d))
            button.setFixedSize(side_px, side_px)
            button.setStyleSheet(f"font-size: {round(0.95 * self.em)}px; padding: 0px;")
            button.setToolTip(tip)
            grid.addWidget(button, row, col)
            self.move_buttons[direction] = button
        for text, col in (("x, y", 1), ("z", 4)):
            middle = QLabel(text, alignment=Qt.AlignCenter)
            middle.setFixedSize(side_px, side_px)
            grid.addWidget(middle, 1, col)
        grid.setColumnMinimumWidth(3, round(0.5 * self.em))
        layout.addLayout(grid)
        column = QVBoxLayout()
        self.nsteps_spin = QSpinBox(minimum=1, maximum=NSTEPS_MAX, value=self.config["defaults"]["nsteps"],
                                    suffix=" steps")
        self.nsteps_spin.setToolTip("Steps of the next move")
        self.nsteps_spin.setMinimumWidth(round(4.5 * self.em))  # room for 4 digits, not for its widest value
        column.addWidget(self.nsteps_spin)
        self.stop_button = QPushButton("STOP", clicked=self.stop)
        self.stop_button.setToolTip("Stops the move, the way back and the approach (Esc)")
        self.stop_button.setStyleSheet("background:#d62728; color:white; font-weight:bold; padding:8px;")
        column.addWidget(self.stop_button)
        column.addStretch()
        layout.addLayout(column, stretch=1)
        return box

    def approach_box(self):
        box = QGroupBox("Auto approach")
        layout = QHBoxLayout(box)
        self.approach_button = QPushButton("Start approach", clicked=self.start_approach)
        self.approach_button.setFixedWidth(round(7.5 * self.em))
        self.approach_button.setMinimumHeight(36)
        layout.addWidget(self.approach_button)
        layout.addStretch()
        return box

    def annotate_box(self):
        self.annotate_group = QGroupBox()
        layout = QVBoxLayout(self.annotate_group)
        self.annotate_hint = QLabel(wordWrap=True)
        layout.addWidget(self.annotate_hint)
        self.on_sample_button = QPushButton(clicked=self.toggle_last_approach)
        self.on_sample_button.setToolTip("The last approach found the sample plate after all, or the sample")
        layout.addWidget(self.on_sample_button)
        self.tags_grid = QGridLayout()  # filled by show_tag_boxes
        layout.addLayout(self.tags_grid)
        self.note_edit = QPlainTextEdit(placeholderText="note (optional, several lines possible)")
        self.note_edit.setFixedHeight(80)
        layout.addWidget(self.note_edit)
        self.radius_spin = QDoubleSpinBox(minimum=1, maximum=1e6, decimals=0, suffix=" nm radius",
                                          value=self.config["defaults"]["radius_nm"])
        radius_row = QHBoxLayout()
        radius_row.addWidget(self.radius_spin, stretch=1)
        labels_button = QPushButton("Labels", clicked=self.edit_labels)
        labels_button.setToolTip("Add labels, change their name, color and emoji, or hide old ones")
        radius_row.addWidget(labels_button)
        layout.addLayout(radius_row)
        buttons = QHBoxLayout()
        buttons.addWidget(QPushButton("Annotate", clicked=self.annotate))
        self.crash_button = QPushButton("Crash", clicked=self.mark_crash)
        self.crash_button.setToolTip("The tip crashed somewhere along the last x/y move")
        self.crash_button.setStyleSheet("color:#d62728;")
        buttons.addWidget(self.crash_button)
        layout.addLayout(buttons)
        return self.annotate_group

    def timeline_box(self):
        box = QGroupBox("Timeline  (arrow keys step; double-click edits)")
        layout = QVBoxLayout(box)
        row = QHBoxLayout()
        for arrow, direction in (("◀", -1), ("▶", +1)):
            button = QPushButton(arrow, clicked=lambda _, d=direction: self.step(d))
            button.setFixedWidth(40)
            row.addWidget(button)
        # Intent (2026-12-22): "instead of [the] looking back at label: make the now
        # button grey out if it is at the most recent event in history"
        self.now_button = QPushButton("Now", clicked=lambda: self.view(len(self.events)))
        self.now_button.setToolTip("Back to the newest event")
        row.addWidget(self.now_button)
        row.addStretch()
        add_button = QPushButton("Add", clicked=self.add_event)
        add_button.setToolTip("Put an event into the timeline by hand, e.g. an approach made in Nanonis")
        row.addWidget(add_button)
        self.edit_button = QPushButton("Edit", clicked=self.edit_selected)
        self.edit_button.setToolTip("Correct the parameters of the selected event")
        row.addWidget(self.edit_button)
        self.delete_button = QPushButton("Delete", clicked=self.delete_selected)
        row.addWidget(self.delete_button)
        self.go_back_button = QPushButton("Walk back", clicked=self.walk_back)
        self.go_back_button.setToolTip("Move the tip back to the point selected in the timeline")
        row.addWidget(self.go_back_button)
        layout.addLayout(row)
        layout.addWidget(self.events_tree)
        return box

    # --- recording -----------------------------------------------------------

    def viewing_past(self):
        return self.timeline.index < len(self.events)

    def record(self, event, here=False):
        """Append an event to the history file. here=False: it happens now, and
        the view returns to now. here=True: it belongs to the point being viewed;
        looking back, it is inserted there and the view stays with it."""
        if here and self.viewing_past():
            event.after_seq = self.events[max(self.timeline.index, 1) - 1].seq
        try:
            replay(arrange(self.history.events + [event]))  # would the history still make sense?
        except ValueError as error:
            QMessageBox.warning(self, "cartographer", f"Not recorded: {error}")
            return None
        self.history.append(event)
        self.events = self.timeline.events = arrange(self.history.events)
        if event.after_seq is None:
            self.timeline.go_to(len(self.events))
        else:
            self.timeline.go_to(1 + next(i for i, e in enumerate(self.events) if e is event))
        self.fill_events_list()
        self.refresh()
        return event

    def live_state(self):
        return replay(self.events)

    def refresh(self):
        live = self.live_state()
        viewed = self.timeline.state
        if self.calibration_draft:  # the map and the tip as the calibration being set would have them
            shown = self.shown_events()
            _, replaces, before = self.calibration_draft
            inserted = replaces is None and before < self.timeline.index
            live, viewed = replay(shown), replay(shown[:self.timeline.index + inserted])

        if self.viewing_past():
            self.map.draw(viewed, now=live, plan=path_to(live, viewed))
            self.view3d.show_state(viewed, now=live)
        else:
            self.map.draw(live)
            self.view3d.show_state(live)

        sample = live.sample_name or "unknown sample"
        self.setWindowTitle(f"cartographer – {sample} – {self.history.path.name} – {self.backend.name}")
        description = html.escape(live.sample_description).replace("\n", "<br>")
        self.sample_label.setText(f"<span style='font-size:16pt; font-weight:bold'>{html.escape(sample)}</span>"
                                  f"<br><small>{description}</small>")
        self.position_label.setText(
            f"x = {live.x_nm:9.0f} nm\ny = {live.y_nm:9.0f} nm\nz = {live.z_nm:9.0f} nm")
        color = self.map.path_color(live.on_sample)
        self.on_sample_label.setText(f"<b style='color:{color}'>{'ON' if live.on_sample else 'OFF'} the sample</b>")
        surface = surface_fit(live.approaches)
        if surface is None or not live.on_sample:  # off the sample the plane means nothing
            self.height_label.setText("above the surface: unknown")
        else:
            height_nm = live.z_nm - surface.z_nm(live.x_nm, live.y_nm)
            self.height_label.setText(f"above the surface ≈ <b>{length_text(height_nm)}</b>")

        # remarks go to the point being viewed
        if self.viewing_past():
            self.annotate_group.setTitle("Annotate (looking back)")
            self.annotate_hint.setText("<b>Looking back:</b> a remark is inserted at the selected point "
                                       "of the timeline. Press <b>Now</b> to annotate the current position.")
        else:
            self.annotate_group.setTitle("Annotate here")
            self.annotate_hint.setText("")
        self.annotate_hint.setVisible(self.viewing_past())
        done = [approach for approach in viewed.approaches if approach.done]
        self.on_sample_button.setEnabled(bool(done))
        self.on_sample_button.setText(
            "No approach yet" if not done else
            f"Last approach: mark {'OFF' if done[-1].on_sample else 'ON'} sample")
        self.crash_button.setEnabled(bool(viewed.move_lines))
        self.show_tag_boxes(viewed.labels)

        busy = self.move is not None or live.approaching
        for button in self.move_buttons.values():
            button.setEnabled(not busy)
        self.approach_button.setEnabled(self.move is None)
        self.approach_button.setText("Stop approach" if live.approaching else "Start approach")
        self.go_back_button.setEnabled(self.viewing_past() and not busy)
        self.now_button.setEnabled(self.viewing_past())
        self.delete_button.setEnabled(self.deletable(self.selected_event()))
        self.edit_button.setEnabled(self.selected_event() is not None)

        self.events_tree.blockSignals(True)
        item = self.item_for(self.timeline.index)
        self.events_tree.setCurrentItem(item)
        self.events_tree.blockSignals(False)
        if item is not None:
            self.events_tree.scrollToItem(item)

    def fill_events_list(self):
        """One row per event; similar moves in a row are bundled under one row,
        closed unless it was open before."""
        tree = self.events_tree
        open_bundles = {tree.topLevelItem(i).data(0, BUNDLE_KEY) for i in range(tree.topLevelItemCount())
                        if tree.topLevelItem(i).isExpanded()}
        label = label_lookup(self.live_state())
        edited = {event.target_seq for event in self.history.events if isinstance(event, Edit)}
        tree.blockSignals(True)
        tree.clear()
        self.event_items = []
        for group in bundles(self.events):
            rows = []
            for index in group:
                event = self.events[index]
                later = "   (added later)" if event.after_seq is not None else ""
                later += "   (edited)" if event.seq in edited else ""
                row = QTreeWidgetItem([f"#{event.seq:<4} {timestamp(event)}   {describe(event, label)}{later}"])
                row.setData(0, TIMELINE_INDEX, index + 1)
                if not self.deletable(event):
                    row.setToolTip(0, "what the motors did cannot be deleted")
                rows.append(row)
            if len(group) == 1:
                tree.addTopLevelItem(rows[0])
            else:
                events = [self.events[index] for index in group]
                seqs = f"#{events[0].seq}–{events[-1].seq}"
                bundle = QTreeWidgetItem([f"{seqs:<5} {timestamp(events[0])}   {describe_bundle(events)}"])
                bundle.setData(0, TIMELINE_INDEX, group[-1] + 1)
                bundle.setData(0, BUNDLE_KEY, events[0].seq)
                bundle.setToolTip(0, "similar moves in a row, shown as one; open it to see each move")
                bundle.addChildren(rows)
                tree.addTopLevelItem(bundle)
                bundle.setExpanded(events[0].seq in open_bundles)
            self.event_items += rows
        tree.blockSignals(False)

    def item_for(self, index):
        """The row showing timeline index: a closed bundle stands for its last
        event; an index inside a bundle opens it."""
        if index == 0:
            return None
        item = self.event_items[index - 1]
        bundle = item.parent()
        if bundle is not None and not bundle.isExpanded():
            if bundle.data(0, TIMELINE_INDEX) == index:
                return bundle
            bundle.setExpanded(True)
        return item

    def bundle_closed(self, bundle):
        if self.events_tree.currentItem() is not None and self.events_tree.currentItem().parent() is bundle:
            self.view(bundle.data(0, TIMELINE_INDEX))

    def step(self, direction):
        """One row back (-1) or on (+1); a closed bundle is one step, like the arrow keys."""
        tree = self.events_tree
        current = tree.currentItem() if self.timeline.index else None
        if current is None:
            target = tree.topLevelItem(0) if direction > 0 else None
        else:
            target = tree.itemBelow(current) if direction > 0 else tree.itemAbove(current)
        if target is not None:
            self.view(target.data(0, TIMELINE_INDEX))
        elif direction < 0:
            self.view(0)

    def show_tag_boxes(self, labels):
        """A check box for each label of the point viewed, hidden labels left out."""
        offered = [label for label in labels if not label.hidden]
        if offered == self.offered_labels:
            return
        checked = {tag for tag, box in self.tag_boxes.items() if box.isChecked()}
        for box in self.tag_boxes.values():
            self.tags_grid.removeWidget(box)
            box.deleteLater()
        self.tag_boxes = {}
        for k, label in enumerate(offered):
            box = QCheckBox(label_text(label), checked=label.id in checked)
            box.setStyleSheet(f"color:{label.color}")
            self.tags_grid.addWidget(box, k // 3, k % 3)
            self.tag_boxes[label.id] = box
        self.offered_labels = offered
        self.fit_controls_width()

    def fit_controls_width(self):
        """The controls panel keeps one width: what the controls need, and some room.

        Intent (2026-12-23): "the right panel on windows machine is cut off to the
        right side. make it somewhat wider." Measured again once the window shows,
        when the fonts and style of this computer have been applied."""
        self.controls.adjustSize()
        # (the least they need: wrapped texts would ask for more than that)
        needed_px = (self.controls.minimumSizeHint().width() + self.controls_scroll.verticalScrollBar().sizeHint().width()
                     + 2 * self.controls_scroll.frameWidth() + round(2 * self.em))
        self.right_panel.setMinimumWidth(max(self.right_panel.minimumWidth(), needed_px))
        self.right_panel.setMaximumWidth(self.right_panel.minimumWidth())

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self.fit_controls_width)

    def selected_event(self):
        """The last event of the point being viewed, or None at the very start."""
        return self.events[self.timeline.index - 1] if self.timeline.index else None

    def view(self, index):
        self.timeline.go_to(index)
        self.refresh()

    def view_seq(self, seq):
        """View the point right after event seq."""
        self.view(1 + next(i for i, e in enumerate(self.events) if e.seq == seq))

    def show_cursor_position(self, scene_position):
        message = f"{self.backend.name}  ·  {self.history.path}"
        if scene_position is not None:
            point = self.map.getViewBox().mapSceneToView(scene_position)
            message += f"  ·  cursor ({point.x():.0f}, {point.y():.0f}) nm"
        self.statusBar().showMessage(message)

    def act(self, action, *args):
        """Run a hardware call. On a Nanonis error, show it and return FAILED."""
        try:
            return action(*args)
        except (NanonisError, OSError) as error:
            QMessageBox.critical(self, "Nanonis", str(error))
            return FAILED

    # --- corrections ---------------------------------------------------------

    def edit_selected(self):
        """Intent (2026-12-21): select an event in the timeline, press edit, and
        update all its parameters. Recorded as an edit; the view stays there."""
        self.edit_event(self.timeline.index)

    def edit_seq(self, seq):
        """Edit event seq (a picture double-clicked on the map), staying at the
        point of the timeline being looked at."""
        stay = self.timeline.index
        self.edit_event(1 + next(i for i, e in enumerate(self.events) if e.seq == seq), stay)

    def edit_event(self, index, stay=None):
        """Edit the event at timeline index (1 is the first); then view index, or
        stay there if given."""
        event = self.events[index - 1] if index else None
        if event is None:
            return
        if isinstance(event, ApproachStart):  # an approach is edited where it stopped
            stop = next((i for i in range(index, len(self.events))
                         if isinstance(self.events[i], (ApproachStop, ApproachStart))), None)
            if stop is None or not isinstance(self.events[stop], ApproachStop):
                QMessageBox.information(self, "Edit", "This approach has not stopped yet.")
                return
            index, event = stop + 1, self.events[stop]
        before = replay(self.events[:index - 1])  # the state the event happened in
        if isinstance(event, Sample):
            dialog = SampleDialog(self, event.name, event.description, title=f"Edit #{event.seq}")
            accepted = dialog.exec() == QDialog.Accepted
            sample = dialog.sample()
            changes = {name: getattr(sample, name) for name in ("name", "description")
                       if getattr(sample, name) != getattr(event, name)}
        elif isinstance(event, Labels):
            dialog = LabelsDialog(self, event.labels)
            accepted = dialog.exec() == QDialog.Accepted
            changes = {"labels": dialog.labels} if dialog.labels != event.labels else {}
        else:
            dialog = EditDialog(self, event, before.labels, sorted(before.move_lines),
                                preview=lambda kind, values: self.preview(kind, values, index - 1, event.seq),
                                image_options=self.image_options())
            self.place_below_middle(dialog)
            accepted = dialog.exec() == QDialog.Accepted
            self.preview(None, None)
            changes = dialog.changes()
        if accepted and changes and self.record(Edit(target_seq=event.seq, changes=changes)) is not None:
            self.view(index if stay is None else stay)

    @staticmethod
    def deletable(event):
        """Remarks, and anything added by hand."""
        return isinstance(event, DELETABLE) or (event is not None and event.after_seq is not None)

    def add_event(self, kind=None, picture=None):
        """Intent (2026-12-21): "add event feature to manually modify timeline"."""
        index = self.timeline.index
        places = {}
        if index >= 1:
            places["after selected"] = (self.events[index - 1].seq, index)
        if index >= 2:
            places["before selected"] = (self.events[index - 2].seq, index - 1)
        places["at the end"] = (self.events[-1].seq, len(self.events))
        dialog = AddEventDialog(self, places, self.prepare_event, kind, picture,
                                preview=self.preview, image_options=self.image_options())
        self.place_below_middle(dialog)
        accepted = dialog.exec() == QDialog.Accepted
        self.preview(None, None)
        if accepted:
            try:
                event = dialog.new_event()
            except (TypeError, ValueError) as error:
                QMessageBox.warning(self, "cartographer", f"Not added: {error}")
                return
            self.record(event)

    def place_below_middle(self, dialog):
        """Intent (2026-12-22): "make the add event popup appear slightly lower so the
        center of the window is not obstructed. not too low though". Its top is a
        little below the middle of the map, where a new picture or arrow appears,
        and it stays on the screen."""
        dialog.layout().activate()
        size = dialog.sizeHint()
        middle = self.map.mapToGlobal(self.map.rect().center())
        x, y = middle.x() - size.width() // 2, middle.y() + 60
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        x = min(max(x, screen.left()), screen.right() - size.width())
        y = min(max(y, screen.top()), screen.bottom() - size.height())
        dialog.move(x, y)

    def image_options(self):
        """The aspect ratio lock of pictures: on by default, remembered."""
        return {"keep_aspect": self.ui_state.get("keep_aspect", True),
                "on_keep_aspect": lambda on: self.remember(keep_aspect=on)}

    def paste_image(self):
        picture = from_mime(QApplication.clipboard().mimeData())
        if picture is None:
            self.statusBar().showMessage("Nothing to paste: copy a picture (or a picture file) first.", 5000)
        else:
            self.add_event(kind="image", picture=picture)

    def preview(self, kind, values, before=None, replaces=None):
        """Show a picture, arrow or calibration being added or edited on the map;
        None ends it. before: how many events of the timeline come before it;
        replaces: the seq of the event it is an edit of."""
        if values is None:
            self.map.preview_event(None)
            if self.calibration_draft:
                self.calibration_draft = None
                self.refresh()
            return
        try:
            event = kind(**values)
        except (TypeError, ValueError):  # e.g. while a size is being typed
            return
        if kind is Calibration:  # everything after it moves: drawn again, a moment later
            self.calibration_draft = (event, replaces, before)
            self.redraw_timer.start()
            return
        tip_nm = replay(self.events[:before]).xy_nm  # pictures and arrows go from where the tip is there
        self.map.preview_event(Placed(event, tip_nm[0] + event.dx_nm, tip_nm[1] + event.dy_nm), replaces)

    def shown_events(self):
        """The timeline as the map shows it: with a calibration being set up."""
        if not self.calibration_draft:
            return self.events
        draft, replaces, before = self.calibration_draft
        events = list(self.events)
        if replaces is None:
            events.insert(before, draft)
        else:
            events[before] = replace(events[before], step_nm=draft.step_nm)
        return events

    def prepare_event(self, kind, index):
        """A draft event to add at timeline index, with values that fit there."""
        state = replay(self.events[:index])
        if kind is Calibration:  # as it is there
            return {"step_nm": dict(state.step_nm or self.config["step_nm"])}, state.labels, []
        if kind is Arrow:  # pointing up at the middle of the map, a sixth of its width long
            (left, right), (bottom, top) = self.map.getViewBox().viewRange()
            return ({"dx_nm": (left + right) / 2 - state.x_nm, "dy_nm": (bottom + top) / 2 - state.y_nm,
                     "angle_deg": 90.0,
                     "length_nm": nice_length((right - left) / 6), "color": "#000000", "width_px": 8.0,
                     "label": ""}, state.labels, [])
        if kind is Image:  # no picture yet, so no event: its values
            layer = "foreground"  # Intent (2026-12-22): "default is foreground in all cases"
            return ({"name": "", "image": "", "image_format": "", "layer": layer, "dx_nm": 0.0,
                     "dy_nm": 0.0, "width_nm": IMAGE_SIZE_nm[layer], "height_nm": IMAGE_SIZE_nm[layer],
                     "rotation_deg": 0.0}, state.labels, [])
        moves = [event for event in self.events[:index] if isinstance(event, Move)]
        if kind is ApproachStop:
            draft = ApproachStop(on_sample=state.on_sample)
        elif kind is ApproachSteps:
            draft = ApproachSteps(direction=self.config["approach"]["direction"], nsteps=None)
        elif kind is Move:
            last = moves[-1] if moves else Move(direction="x+", nsteps=0, amplitude_V=0.0, frequency_Hz=0.0)
            draft = Move(direction=last.direction, nsteps=self.nsteps_spin.value(),
                         amplitude_V=last.amplitude_V, frequency_Hz=last.frequency_Hz)
        elif kind is Annotate:
            draft = Annotate(tags=[], radius_nm=self.radius_spin.value())
        else:
            draft = Crash(move_seq=max(state.move_lines, default=-1), radius_nm=self.radius_spin.value())
        return draft, state.labels, sorted(state.move_lines)

    def delete_selected(self):
        """Intent (2026-10-06): "make it that history elements can be deleted
        (if wrongly annotated for example)". The file keeps the deleted line."""
        event = self.selected_event()
        if event is None:
            return
        if not self.deletable(event):
            QMessageBox.information(self, "Delete", "Only remarks (annotations, crashes, approach steps) and "
                                    "events added by hand can be deleted.\nWhat the motors did stays: "
                                    "use Edit to correct it.")
            return
        answer = QMessageBox.question(self, "Delete", f"Delete #{event.seq}: {describe(event)}?")
        if answer != QMessageBox.Yes:
            return
        index = self.timeline.index
        if self.record(Delete(target_seq=event.seq)) is not None:
            self.view(index - 1)  # the point just before the deleted event

    # --- sample --------------------------------------------------------------

    def edit_labels(self):
        """Edits the labels from now on, also while looking back."""
        live = self.live_state()
        dialog = LabelsDialog(self, live.labels)
        if dialog.exec() == QDialog.Accepted and dialog.labels != live.labels:
            self.record(Labels(labels=dialog.labels))

    def edit_sample(self):
        live = self.live_state()
        dialog = SampleDialog(self, live.sample_name, live.sample_description)
        if dialog.exec() == QDialog.Accepted:
            self.record(dialog.sample())

    # --- moving --------------------------------------------------------------

    def start_move(self, direction, nsteps=None):
        nsteps = nsteps or self.nsteps_spin.value()
        freq_amp = self.act(self.backend.freq_amp)
        if freq_amp is FAILED or self.act(self.backend.start_move, direction, nsteps) is FAILED:
            self.queue.clear()
            return
        frequency_Hz, amplitude_V = freq_amp
        self.move = (Move(direction=direction, nsteps=nsteps, amplitude_V=amplitude_V,
                          frequency_Hz=frequency_Hz), time.monotonic())
        self.record(self.move[0])
        self.move_timer.start(int(1000 * (nsteps / frequency_Hz + MOVE_MARGIN_s)))

    def move_finished(self):
        self.move = None
        self.refresh()
        if self.queue:
            self.start_move(*self.queue.pop(0))

    def stop(self):
        """STOP stops everything: the running move, the way back, the approach."""
        self.queue.clear()
        if self.move is not None:
            self.move_timer.stop()
            self.act(self.backend.stop_move)
            move, start_s = self.move
            self.move = None
            elapsed_s = time.monotonic() - start_s
            self.record(MoveStop(nsteps_done=min(move.nsteps, round(elapsed_s * move.frequency_Hz))))
        if self.live_state().approaching:
            self.stop_approach()

    def walk_back(self):
        live, then = self.live_state(), self.timeline.state
        plan = path_to(live, then)
        if not plan:
            QMessageBox.information(self, "Walk back", "Already there.")
            return
        steps_text = ", then ".join(f"{d.upper()} {n} steps" for d, n in plan)
        answer = QMessageBox.question(
            self, "Walk back",
            f"Walk back to #{self.selected_event().seq}:\n\n{steps_text}\n\nIs the tip retracted?")
        if answer == QMessageBox.Yes:
            self.queue = list(plan)
            self.start_move(*self.queue.pop(0))

    # --- approach ------------------------------------------------------------

    def start_approach(self):
        if self.live_state().approaching:
            self.stop_approach()
            return
        if self.act(self.backend.set_approach, True) is not FAILED:
            self.record(ApproachStart())
            self.approach_timer.start()

    def stop_approach(self):
        self.approach_timer.stop()
        self.act(self.backend.set_approach, False)
        self.approach_finished()

    def poll_approach(self):
        try:
            running = self.backend.approach_running()
        except (NanonisError, OSError):
            return  # try again at the next poll
        if not running:
            self.approach_timer.stop()
            self.approach_finished()

    def remember(self, **choices):
        """Intent (2026-12-21): "make ignore z remembered between sessions"."""
        self.ui_state.update(choices)
        save_ui_state(self.ui_state, self.ui_state_path)

    def approach_finished(self):
        direction = self.config["approach"]["direction"]
        # made now, so it has the time the approach ended; by default as the approach before
        stop = ApproachStop(on_sample=self.live_state().on_sample)
        nsteps = None
        if not self.ignore_z_box.isChecked():
            nsteps, stop.on_sample = self.ask_approach(direction, stop.on_sample)
        self.record(stop)
        self.record(ApproachSteps(direction=direction, nsteps=nsteps))

    def ask_approach(self, direction, on_sample):
        """(number of steps or None for "don't know", found the sample); closing
        the popup counts as "don't know"."""
        dialog = ApproachStepsDialog(self, direction, on_sample)
        dialog.exec()
        return dialog.nsteps, dialog.on_sample_box.isChecked()

    # --- annotations ---------------------------------------------------------
    # Made while looking back, they are inserted at the point being viewed.

    def toggle_last_approach(self):
        """The last approach (before the point looked at) found the sample plate
        after all, or the sample: its approach_stop is edited."""
        done = [approach for approach in self.timeline.state.approaches if approach.done]
        if not done:
            return
        index = self.timeline.index
        if self.record(Edit(target_seq=done[-1].stop_seq, changes={"on_sample": not done[-1].on_sample})):
            self.view(index)

    def annotate(self):
        tags = [tag for tag, checkbox in self.tag_boxes.items() if checkbox.isChecked()]
        note = self.note_edit.toPlainText().strip()
        if not tags and not note:
            QMessageBox.information(self, "Annotate", "Tick a tag or write a note first.")
            return
        if self.record(Annotate(tags=tags, radius_nm=self.radius_spin.value(), note=note), here=True):
            for checkbox in self.tag_boxes.values():
                checkbox.setChecked(False)
            self.note_edit.clear()

    def mark_crash(self):
        viewed = self.timeline.state
        if not viewed.move_lines:
            return
        move_seq = max(viewed.move_lines)  # the last x/y move
        if self.record(Crash(move_seq=move_seq, radius_nm=self.radius_spin.value(),
                             note=self.note_edit.toPlainText().strip()), here=True):
            self.note_edit.clear()

    def closeEvent(self, event):
        # leave nothing running that the history would not know the end of
        self.stop()
        super().closeEvent(event)
