"""A small 3D view: the tip above the plane of the sample explored so far.

Intent (prompt, 2026-12-21): "develop a 3d viewer that is left to the history
panel. it should be small [...] it should be viewed from top right front corner
and show the tip as well as the plane of the so far explored sample. go as you
think it is nice and useful".

The plane is the least-squares fit through the approaches on the sample
(timeline.surface_fit), drawn over the explored area. z is stretched so that
the relief shows; the stretch is written in the corner. Drawn with QPainter in
an orthographic projection, so the STM computer needs no OpenGL.
Drag to turn, wheel to stretch z, double-click to go back to the start view.
"""

import math
from dataclasses import dataclass, field

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, QSizeF, Qt
from PyQt5.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QPolygonF, QTransform
from PyQt5.QtWidgets import QWidget

from shapes import blob, length_text, tip_path, translucent
from timeline import label_lookup, surface_fit

START_VIEW_deg = (45.0, 28.0)  # azimuth (from the front toward the right), elevation
ELEVATION_LIMITS_deg = (5.0, 89.0)
MIN_SPAN_nm = 2000  # never zoom in closer than this, as on the map
Z_SHARE = 0.5  # z is stretched to fill this share of the x/y extent
Z_STRETCH_LIMITS = (1e-3, 1e4)
MARGIN_px = 22
TIP_SCALE = 0.6


def nice_step(span):
    """A 1-2-5 step that cuts span into about six pieces."""
    step = 10 ** math.floor(math.log10(span / 6))
    for factor in (5, 2):
        if step * factor <= span / 6:
            return step * factor
    return step


def tilt_text(surface):
    if surface is None:
        return "surface unknown: approach on the sample"
    if not surface.tilt_known:
        return f"tilt: needs 3 approaches, not in a line ({surface.napproaches} so far)"
    slope = math.hypot(surface.slope_x, surface.slope_y)
    uphill = [f"{axis}{'+' if component > 0 else '−'}"
              for axis, component in (("x", surface.slope_x), ("y", surface.slope_y))
              if abs(component) >= 0.38 * slope]  # within 22.5° of the axis
    return f"tilt {math.degrees(math.atan(slope)):.2f}°, rising toward {' '.join(uphill)}"


@dataclass
class Scene:
    """What to draw, in nm. Points are (x, y, z)."""
    patch: list = field(default_factory=list)  # polygons on the plane: the explored area
    surface_known: bool = False
    grid: list = field(default_factory=list)  # (start, end) on the plane
    grid_step_nm: float = 0.0
    path: list = field(default_factory=list)  # (start, end, color)
    marks: list = field(default_factory=list)  # (point, color)
    approaches: list = field(default_factory=list)  # (point, foot on the plane, color, filled)
    tips: list = field(default_factory=list)  # (apex, color)
    gap: tuple = None  # (apex, foot, text)
    info: str = ""
    center: np.ndarray = None
    z_scale: float = 1.0
    points: np.ndarray = None  # everything, for fitting the view


class View3D(QWidget):
    def __init__(self, config):
        super().__init__()
        self.colors = config["colors"]
        self.margin_nm = config["map"]["cloud_radius_nm"]
        self.azimuth_deg, self.elevation_deg = START_VIEW_deg
        self.z_stretch = 1.0  # from the wheel, on top of the automatic stretch
        self.scene = None
        self.drag = None  # (mouse position, azimuth, elevation) at the press
        self.setMinimumSize(160, 140)
        self.setToolTip("3D view from the front right, above.\n"
                        "Drag to turn, wheel to stretch z, double-click for the start view.\n"
                        "Black dots: approaches, with a line to the fitted plane.\n"
                        "The dotted line under the tip is its estimated height above the surface.")

    # --- what to draw --------------------------------------------------------

    def show_state(self, state, now=None):
        """Draw a state; looking back, `now` is the live state, its tip drawn faint."""
        scene = Scene()
        surface = surface_fit(state.approaches)
        scene.surface_known = surface is not None
        flight_nm = state.z_nm  # without a surface, everything is drawn at the tip's height

        def height_nm(x_nm, y_nm):
            return surface.z_nm(x_nm, y_nm) if surface else flight_nm

        def lift(x_nm, y_nm):
            return (x_nm, y_nm, height_nm(x_nm, y_nm))

        explored_nm = [(v.x_nm, v.y_nm) for v in state.visits if v.on_sample]
        explored_nm += [(a.x_nm, a.y_nm) for a in state.approaches if a.done and a.on_sample]
        if not explored_nm:
            explored_nm = [(v.x_nm, v.y_nm) for v in state.visits] or [state.xy_nm]
        # a margin of half the map's cloud: enough to see the plane around a single spot
        outline = blob(explored_nm, 0.5 * self.margin_nm)
        for polygon in outline.toFillPolygons():
            scene.patch.append([lift(p.x(), p.y()) for p in polygon])

        bounds = outline.boundingRect()
        scene.grid_step_nm = step_nm = nice_step(max(bounds.width(), bounds.height()))
        for axis in ("x", "y"):
            low, high = (bounds.left(), bounds.right()) if axis == "x" else (bounds.top(), bounds.bottom())
            for value in np.arange(math.ceil(low / step_nm) * step_nm, high, step_nm):
                if axis == "x":
                    scene.grid.append((lift(value, bounds.top()), lift(value, bounds.bottom())))
                else:
                    scene.grid.append((lift(bounds.left(), value), lift(bounds.right(), value)))

        for start, end in zip(state.visits, state.visits[1:]):
            color = self.colors["on_sample" if end.on_sample else "off_sample"]
            scene.path.append((lift(start.x_nm, start.y_nm), lift(end.x_nm, end.y_nm), color))

        label = label_lookup(state)
        for mark in state.marks:
            color = label(mark.tags[0]).color if mark.tags else self.colors["other"]
            scene.marks.append((lift(mark.x_nm, mark.y_nm), color))

        for approach in state.approaches:
            if not approach.done or approach.z_nm is None:
                continue
            point = (approach.x_nm, approach.y_nm, approach.z_nm)
            color = self.colors["approach_done" if approach.on_sample else "off_sample"]
            scene.approaches.append((point, lift(approach.x_nm, approach.y_nm), color, not approach.z_assumed))

        if now is not None:
            scene.tips.append(((now.x_nm, now.y_nm, now.z_nm), translucent(self.colors["tip"], 90)))
        apex = (state.x_nm, state.y_nm, state.z_nm)
        scene.tips.append((apex, QColor(self.colors["tip"])))
        if surface and state.on_sample:
            foot = lift(state.x_nm, state.y_nm)
            scene.gap = (apex, foot, length_text(apex[2] - foot[2]))

        scene.info = tilt_text(surface)
        points = [p for polygon in scene.patch for p in polygon]
        points += [p for line in scene.path for p in line[:2]]
        points += [a[0] for a in scene.approaches] + [a[1] for a in scene.approaches]
        points += [tip[0] for tip in scene.tips]
        if scene.gap:
            points.append(scene.gap[1])
        scene.points = np.array(points, dtype=float)
        low, high = scene.points.min(axis=0), scene.points.max(axis=0)
        scene.center = (low + high) / 2
        span_xy_nm = max(high[0] - low[0], high[1] - low[1], MIN_SPAN_nm)
        span_z_nm = high[2] - low[2]
        scene.z_scale = Z_SHARE * span_xy_nm / span_z_nm if span_z_nm > 0 else 1.0
        scene.z_scale = min(max(scene.z_scale, Z_STRETCH_LIMITS[0]), Z_STRETCH_LIMITS[1])
        self.scene = scene
        self.update()

    # --- drawing -------------------------------------------------------------

    def axes(self):
        """Screen directions (right, up) of the world axes for the current view."""
        azimuth, elevation = math.radians(self.azimuth_deg), math.radians(self.elevation_deg)
        right = np.array([math.cos(azimuth), math.sin(azimuth), 0.0])
        up = np.array([-math.sin(azimuth) * math.sin(elevation),
                       math.cos(azimuth) * math.sin(elevation), math.cos(elevation)])
        return right, up

    def projector(self):
        """A function from points in nm to QPointFs, fitting the scene into the widget."""
        scene = self.scene
        right, up = self.axes()
        stretch = np.array([1.0, 1.0, scene.z_scale * self.z_stretch])

        def flat(points):
            shifted = (np.asarray(points, dtype=float).reshape(-1, 3) - scene.center) * stretch
            return np.column_stack([shifted @ right, -(shifted @ up)])

        everything = flat(scene.points)
        low, high = everything.min(axis=0), everything.max(axis=0)
        size = np.maximum(high - low, 1e-9)
        # room at the top for the text and for a tip drawn at the highest point
        top_px = 2 * self.fontMetrics().lineSpacing() + 12 + TIP_SCALE * tip_path().boundingRect().height()
        width_px, height_px = self.width() - 2 * MARGIN_px, self.height() - top_px - MARGIN_px
        px_per_unit = min(width_px / size[0], height_px / size[1])
        offset = np.array([MARGIN_px + width_px / 2, top_px + height_px / 2]) - px_per_unit * (low + high) / 2

        def project(points):
            return [QPointF(*p) for p in flat(points) * px_per_unit + offset]
        return project

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), Qt.white)
        if self.scene is None:
            return
        scene, project = self.scene, self.projector()
        sample_color = self.colors["sample_cloud"]

        patch = QPainterPath()
        for polygon in scene.patch:
            part = QPainterPath()
            part.addPolygon(QPolygonF(project(polygon)))
            patch = patch.united(part)
        if scene.surface_known:
            painter.setPen(QPen(translucent(sample_color, 160), 1.2))
            painter.setBrush(QBrush(translucent(sample_color, 45)))
        else:
            painter.setPen(QPen(QColor(self.colors["off_sample"]), 1.2, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
        painter.drawPath(patch)

        painter.save()
        painter.setClipPath(patch)
        painter.setPen(QPen(translucent(sample_color if scene.surface_known else self.colors["off_sample"], 70), 1))
        for start, end in scene.grid:
            painter.drawLine(*project([start, end]))
        painter.restore()

        for start, end, color in scene.path:
            painter.setPen(QPen(QColor(color), 1.6, Qt.DashLine))
            painter.drawLine(*project([start, end]))

        painter.setPen(Qt.NoPen)
        for point, color in scene.marks:
            painter.setBrush(QBrush(translucent(color, 200)))
            painter.drawEllipse(project([point])[0], 3.5, 3.5)

        for point, foot, color, filled in scene.approaches:
            screen_point, screen_foot = project([point, foot])
            painter.setPen(QPen(QColor("#9aa0a6"), 1))
            painter.drawLine(screen_point, screen_foot)  # how far it lies off the plane
            painter.setPen(QPen(QColor(color), 1.5) if not filled else QPen(Qt.white, 1))
            painter.setBrush(QBrush(QColor(color)) if filled else Qt.NoBrush)
            painter.drawEllipse(screen_point, 4.5, 4.5)

        if scene.gap:
            apex, foot, text = scene.gap
            screen_apex, screen_foot = project([apex, foot])
            painter.setPen(QPen(QColor(self.colors["tip"]), 1.2, Qt.DotLine))
            painter.drawLine(screen_apex, screen_foot)
            painter.setPen(QPen(QColor(self.colors["tip"]), 1.5))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(screen_foot, 5, 2.5)  # the tip's shadow on the plane
            middle = (screen_apex + screen_foot) / 2
            painter.drawText(QRectF(middle.x() + 12, middle.y() - 12, 160, 24),
                             Qt.AlignLeft | Qt.AlignVCenter, text)

        for apex, color in scene.tips:
            painter.setPen(QPen(Qt.white, 1))
            painter.setBrush(QBrush(color))
            screen_apex = project([apex])[0]
            painter.drawPath(QTransform().translate(screen_apex.x(), screen_apex.y())
                             .scale(TIP_SCALE, TIP_SCALE).map(tip_path()))

        self.draw_axes(painter)
        stretch = scene.z_scale * self.z_stretch
        grid = f"grid {length_text(scene.grid_step_nm)}" if scene.grid else ""
        painter.setPen(QColor("#444444"))
        painter.drawText(QRectF(8, 4, self.width() - 16, 2 * self.fontMetrics().lineSpacing() + 4),
                         Qt.AlignLeft, f"z ×{stretch:.2g}   {grid}\n{scene.info}")

    def draw_axes(self, painter):
        """x, y, z arrows in the bottom left corner, turning with the view."""
        right, up = self.axes()
        origin = QPointF(34, self.height() - 34)
        font = painter.font()
        font.setPointSizeF(font.pointSizeF() * 0.85)
        painter.setFont(font)
        for name, unit, color in (("x", (1, 0, 0), "#d62728"), ("y", (0, 1, 0), "#2ca02c"),
                                  ("z", (0, 0, 1), "#1f6fb4")):
            direction = QPointF(np.dot(unit, right), -np.dot(unit, up))
            painter.setPen(QPen(QColor(color), 1.8))
            painter.drawLine(origin, origin + direction * 20)
            painter.drawText(QRectF(origin + direction * 29 - QPointF(8, 9), QSizeF(16, 18)), Qt.AlignCenter, name)

    # --- mouse ---------------------------------------------------------------

    def mousePressEvent(self, event):
        self.drag = (event.pos(), self.azimuth_deg, self.elevation_deg)

    def mouseMoveEvent(self, event):
        if self.drag is None:
            return
        start, azimuth_deg, elevation_deg = self.drag
        delta = event.pos() - start
        self.azimuth_deg = azimuth_deg - 0.5 * delta.x()
        self.elevation_deg = min(max(elevation_deg + 0.4 * delta.y(), ELEVATION_LIMITS_deg[0]),
                                 ELEVATION_LIMITS_deg[1])
        self.update()

    def mouseReleaseEvent(self, _):
        self.drag = None

    def mouseDoubleClickEvent(self, _):
        self.azimuth_deg, self.elevation_deg = START_VIEW_deg
        self.z_stretch = 1.0
        self.update()

    def wheelEvent(self, event):
        self.z_stretch = min(max(self.z_stretch * 1.2 ** (event.angleDelta().y() / 120), 1e-2), 1e2)
        self.update()
