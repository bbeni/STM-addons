"""A small 3D view: the tip above the plane of the sample explored so far.

Intent (prompt, 2026-12-21): "develop a 3d viewer that is left to the history
panel. it should be small [...] it should be viewed from top right front corner
and show the tip as well as the plane of the so far explored sample. go as you
think it is nice and useful".

The plane is the least-squares fit through the approaches on the sample
(timeline.surface_fit), drawn over the explored area. z is stretched so that
the relief shows; the stretch is written in the corner. Drawn with QPainter in
an orthographic projection, so the STM computer needs no OpenGL.

Follow-up (2026-12-21): "scroll wheel just zooms in and out. sample should be
angled more [so] that x is more horizontal and y is more to behind. when
grabbed the rotation point will be selected where clicked, maybe in the plane
of the sample for now. then moving the mouse moves around that point in a
quaternion like way. let there be three rings around the xyz crosshair that can
be grabbed to rotate only around one axis." The view is a free rotation (a
matrix, kept orthonormal: no angle limits, no gimbal lock) about an anchor
point that stays put on screen. Double-click goes back to the start view.
Follow-up (2026-12-22): "also add the image 3d viewer plane": pictures lie on
the plane, as opaque as their layers on the map. "it says no surface yet:
approach even though it approached more than 3 times already with ignore z
[...] one would expect a sample even if the height is not known": then the
sample is drawn flat, at the tip's height at those approaches.
Follow-up: "shift grab will do rotation as now with the pivot point. when
dragged without shift it should move without rotation."
"""

import math
from dataclasses import dataclass, field

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, QSizeF, Qt
from PyQt5.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QPolygonF, QTransform
from PyQt5.QtWidgets import QWidget

from pictures import pixmap
from shapes import blob, image_transform, length_text, tip_path, translucent
from timeline import Surface, label_lookup, surface_fit

# azimuth from the front toward the right, and elevation: x runs nearly level, y away
START_VIEW_deg = (20.0, 30.0)
MIN_SPAN_nm = 2000  # fitting never zooms in closer than this, as on the map
Z_SHARE = 0.5  # z is stretched to fill this share of the x/y extent
Z_STRETCH_LIMITS = (1e-3, 1e4)
MARGIN_px = 22
TIP_SCALE = 0.6
ZOOM_STEP = 1.2  # per notch of the wheel
GIZMO_px = 34  # radius of the rings around the axes in the corner
RING_REACH_px = 6  # how close to a ring a press grabs it
AXES = (("x", "#d62728"), ("y", "#2ca02c"), ("z", "#1f6fb4"))


def start_rotation():
    """World (z stretched) to view: rows point right, up and toward the viewer."""
    azimuth, elevation = (math.radians(angle) for angle in START_VIEW_deg)
    return np.array([
        [math.cos(azimuth), math.sin(azimuth), 0.0],
        [-math.sin(azimuth) * math.sin(elevation), math.cos(azimuth) * math.sin(elevation), math.cos(elevation)],
        [math.sin(azimuth) * math.cos(elevation), -math.cos(azimuth) * math.cos(elevation), math.sin(elevation)],
    ])


def turn(axis, angle):
    """Rotation by angle (rad) about axis, right-handed (Rodrigues)."""
    axis = np.asarray(axis, dtype=float) / np.linalg.norm(axis)
    cross = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    return np.eye(3) + math.sin(angle) * cross + (1 - math.cos(angle)) * cross @ cross


def ring(axis):
    """Unit circle around a world axis: points and their tangents (the way a
    positive turn about the axis moves them)."""
    angles = np.linspace(0, 2 * math.pi, 73)
    points = np.zeros((len(angles), 3))
    others = [i for i in range(3) if i != axis]
    points[:, others[0]], points[:, others[1]] = np.cos(angles), np.sin(angles)
    return points, np.cross(np.eye(3)[axis], points)


RINGS = [ring(axis) for axis in range(3)]


def nice_step(span):
    """A 1-2-5 step that cuts span into about six pieces."""
    step = 10 ** math.floor(math.log10(span / 6))
    for factor in (5, 2):
        if step * factor <= span / 6:
            return step * factor
    return step


def tilt_text(surface):
    if surface is None:
        return "no surface yet: approach"
    if not surface.tilt_known:
        return f"tilt: 3 approaches needed ({surface.napproaches})"
    slope = math.hypot(surface.slope_x, surface.slope_y)
    uphill = [f"{axis}{'+' if component > 0 else '−'}"
              for axis, component in (("x", surface.slope_x), ("y", surface.slope_y))
              if abs(component) >= 0.38 * slope]  # within 22.5° of the axis
    return f"tilt {math.degrees(math.atan(slope)):.1f}°, up to {' '.join(uphill)}"


@dataclass
class Scene:
    """What to draw, in nm. Points are (x, y, z)."""
    patch: list = field(default_factory=list)  # polygons on the plane: the explored area
    surface_known: bool = False
    surface_guessed: bool = False  # no height known: drawn flat at the tip's height
    images: list = field(default_factory=list)  # Image events, to lie on the plane
    grid: list = field(default_factory=list)  # (start, end) on the plane
    grid_step_nm: float = 0.0
    path: list = field(default_factory=list)  # (start, end, color)
    marks: list = field(default_factory=list)  # (point, color)
    approaches: list = field(default_factory=list)  # (point, foot on the plane, color, filled)
    tips: list = field(default_factory=list)  # (apex, color)
    gap: tuple = None  # (apex, foot, text)
    info: str = ""
    plane: tuple = (0.0, 0.0, 0.0)  # z = slope_x * x + slope_y * y + offset: where a press picks its point
    center: np.ndarray = None
    z_scale: float = 1.0
    points: np.ndarray = None  # everything, for fitting the view


class View3D(QWidget):
    def __init__(self, config):
        super().__init__()
        self.colors = config["colors"]
        self.margin_nm = config["map"]["cloud_radius_nm"]
        self.opacity = {}  # map layer -> 0..1, as set on the map
        self.square = config["map"]["annotation_shape"] == "square"
        self.shown = None  # the arguments of the last show_state, to show again
        self.scene = None
        # The camera: anchor_nm is drawn at anchor_px; turning keeps it there.
        self.rotation = start_rotation()
        self.anchor_nm = np.zeros(3)
        self.anchor_px = np.zeros(2)
        self.px_per_nm = 1.0
        self.z_stretch = 1.0
        self.auto_fit = True  # fit after every change, until the user turns or zooms
        self.drag = None  # ("move",), ("turn",) or ("ring", axis, index of the ring point grabbed)
        self.last_px = None  # mouse position during a drag
        self.hover_ring = None
        self.setMouseTracking(True)  # to light up a ring under the mouse
        self.setMinimumSize(160, 140)
        self.setToolTip("3D view, from the front right above.\n"
                        "Drag: move. Shift + drag: turn about the point grabbed on the sample plane.\n"
                        "Drag a ring at the bottom left: turn about that axis only.\n"
                        "Wheel: zoom. Double-click: start view.\n"
                        "Black dots: approaches, with a line to the fitted plane.\n"
                        "The dotted line under the tip is its estimated height above the surface.")

    # --- what to draw --------------------------------------------------------

    def set_opacity(self, opacity):
        self.opacity = dict(opacity)
        self.update()

    def set_square(self, square):
        """The explored area as a polygon (squares around the points) or rounded."""
        self.square = square
        if self.shown:
            self.show_state(*self.shown)

    def show_state(self, state, now=None):
        """Draw a state; looking back, `now` is the live state, its tip drawn faint."""
        self.shown = (state, now)
        scene = Scene()
        surface = surface_fit(state.approaches)
        on_sample = [a for a in state.approaches if a.done and a.on_sample]
        if surface is None and on_sample:  # heights unknown (ignore z): flat, where the tip was
            surface = Surface(0.0, 0.0, float(np.mean([a.tip_z_nm for a in on_sample])), len(on_sample), False)
            scene.surface_guessed = True
        scene.surface_known = surface is not None
        flight_nm = state.z_nm  # without a surface, everything is drawn at the tip's height
        scene.plane = (surface.slope_x, surface.slope_y, surface.offset_nm) if surface else (0.0, 0.0, flight_nm)

        def height_nm(x_nm, y_nm):
            return surface.z_nm(x_nm, y_nm) if surface else flight_nm

        def lift(x_nm, y_nm):
            return (x_nm, y_nm, height_nm(x_nm, y_nm))

        explored_nm = [(v.x_nm, v.y_nm) for v in state.visits if v.on_sample]
        explored_nm += [(a.x_nm, a.y_nm) for a in state.approaches if a.done and a.on_sample]
        if not explored_nm:
            explored_nm = [(v.x_nm, v.y_nm) for v in state.visits] or [state.xy_nm]
        # the same margin as the sample on the map: half the scan frame around an approach
        outline = blob(explored_nm, self.margin_nm, square=self.square)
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
            if not approach.done:
                continue
            foot = lift(approach.x_nm, approach.y_nm)
            point = (approach.x_nm, approach.y_nm, approach.z_nm) if approach.z_nm is not None else foot
            color = self.colors["approach_done" if approach.on_sample else "off_sample"]
            known = approach.z_nm is not None and not approach.z_assumed
            scene.approaches.append((point, foot, color, known))

        # Intent (2026-12-22): "in the 3d viewer dont show background images for now"
        scene.images = [image for image in state.images if image.layer == "foreground"]

        if now is not None:
            scene.tips.append(((now.x_nm, now.y_nm, now.z_nm), translucent(self.colors["tip"], 90)))
        apex = (state.x_nm, state.y_nm, state.z_nm)
        scene.tips.append((apex, QColor(self.colors["tip"])))
        if surface and state.on_sample and not scene.surface_guessed:
            foot = lift(state.x_nm, state.y_nm)
            scene.gap = (apex, foot, length_text(apex[2] - foot[2]))

        scene.info = "heights unknown: flat" if scene.surface_guessed else tilt_text(surface)
        self.lift = lift
        points = [p for polygon in scene.patch for p in polygon]
        points += [p for line in scene.path for p in line[:2]]
        points += [a[0] for a in scene.approaches] + [a[1] for a in scene.approaches]
        points += [tip[0] for tip in scene.tips]
        for image in scene.images:
            if image.layer == "foreground":  # a photo of the whole sample would always zoom out
                points += self.image_corners(image)
        if scene.gap:
            points.append(scene.gap[1])
        scene.points = np.array(points, dtype=float)
        low, high = scene.points.min(axis=0), scene.points.max(axis=0)
        scene.center = (low + high) / 2
        span_xy_nm = max(high[0] - low[0], high[1] - low[1], MIN_SPAN_nm)
        span_z_nm = high[2] - low[2]
        scene.z_scale = Z_SHARE * span_xy_nm / span_z_nm if span_z_nm > 0 else 1.0
        scene.z_scale = min(max(scene.z_scale, Z_STRETCH_LIMITS[0]), Z_STRETCH_LIMITS[1])
        if self.auto_fit:  # once the user has turned or zoomed, the stretch stays as it was
            self.z_stretch = scene.z_scale
        self.scene = scene
        self.update()

    def image_corners(self, image):
        """The picture's corners on the plane: top left, top right, bottom left."""
        picture = pixmap(image.image)
        transform = image_transform(image, picture.width(), picture.height())
        corners = (QPointF(0, 0), QPointF(picture.width(), 0), QPointF(0, picture.height()))
        return [self.lift(point.x(), point.y()) for point in map(transform.map, corners)]

    def draw_images(self, painter, layer):
        """Pictures of one layer, lying on the plane. Seen without perspective, a
        plane turns a picture by an affine map, set by three corners."""
        for image in self.scene.images:
            if image.layer != layer:
                continue
            picture = pixmap(image.image)
            top_left, top_right, bottom_left = self.project(self.image_corners(image))
            across, down = top_right - top_left, bottom_left - top_left
            painter.save()
            painter.setOpacity(self.opacity.get(f"{layer} images", 1.0))
            painter.setTransform(QTransform(across.x() / picture.width(), across.y() / picture.width(),
                                            down.x() / picture.height(), down.y() / picture.height(),
                                            top_left.x(), top_left.y()))
            painter.drawPixmap(0, 0, picture)
            painter.restore()

    # --- camera --------------------------------------------------------------

    def to_view(self, points):
        """Points in nm to view coordinates (right, up, toward the viewer), around the anchor."""
        stretch = np.array([1.0, 1.0, self.z_stretch])
        return ((np.asarray(points, dtype=float).reshape(-1, 3) - self.anchor_nm) * stretch) @ self.rotation.T

    def to_screen(self, points):
        view = self.to_view(points)
        return self.anchor_px + self.px_per_nm * np.column_stack([view[:, 0], -view[:, 1]])

    def project(self, points):
        return [QPointF(*p) for p in self.to_screen(points)]

    def fit(self):
        """Zoom and centre so that the whole scene fits, below the text."""
        self.anchor_nm = self.scene.center
        view = self.to_view(self.scene.points)
        flat = np.column_stack([view[:, 0], -view[:, 1]])
        low, high = flat.min(axis=0), flat.max(axis=0)
        size = np.maximum(high - low, 1e-9)
        # room at the top for the text and for a tip drawn at the highest point
        top_px = 2 * self.fontMetrics().lineSpacing() + 12 + TIP_SCALE * tip_path().boundingRect().height()
        width_px, height_px = self.width() - 2 * MARGIN_px, self.height() - top_px - MARGIN_px
        self.px_per_nm = min(width_px / size[0], height_px / size[1])
        self.anchor_px = np.array([MARGIN_px + width_px / 2, top_px + height_px / 2]) - self.px_per_nm * (low + high) / 2

    def plane_point(self, position):
        """The point of the sample plane under a screen position, kept within the scene."""
        slope_x, slope_y, offset_nm = self.scene.plane
        stretch = np.array([1.0, 1.0, self.z_stretch])
        across_px = (np.array([position.x(), position.y()]) - self.anchor_px) / self.px_per_nm
        base = self.anchor_nm + self.rotation.T @ np.array([across_px[0], -across_px[1], 0.0]) / stretch
        along = self.rotation.T @ np.array([0.0, 0.0, 1.0]) / stretch  # the line of sight
        above = slope_x * base[0] + slope_y * base[1] + offset_nm - base[2]
        rate = slope_x * along[0] + slope_y * along[1] - along[2]
        point = base - above / rate * along if abs(rate) > 1e-12 else self.scene.center.copy()
        low, high = self.scene.points.min(axis=0), self.scene.points.max(axis=0)
        point[:2] = np.clip(point[:2], low[:2], high[:2])  # looking along the plane, it hits far away
        point[2] = slope_x * point[0] + slope_y * point[1] + offset_nm
        return point

    # --- drawing -------------------------------------------------------------

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), Qt.white)
        if self.scene is None:
            return
        if self.auto_fit and self.drag is None:  # a drag keeps its anchor
            self.fit()
        scene, project = self.scene, self.project
        sample_color = self.colors["sample_cloud"]

        patch = QPainterPath()
        for polygon in scene.patch:
            part = QPainterPath()
            part.addPolygon(QPolygonF(project(polygon)))
            patch = patch.united(part)
        sample_opacity = self.opacity.get("sample", 1.0)
        if scene.surface_known:
            style = Qt.DashLine if scene.surface_guessed else Qt.SolidLine
            painter.setPen(QPen(translucent(sample_color, round(160 * sample_opacity)), 1.2, style))
            painter.setBrush(QBrush(translucent(sample_color, round(70 * sample_opacity))))
        else:
            painter.setPen(QPen(QColor(self.colors["off_sample"]), 1.2, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
        painter.drawPath(patch)
        self.draw_images(painter, "foreground")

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

        if self.drag and self.drag[0] == "turn":  # the point turned about
            center = QPointF(*self.anchor_px)
            painter.setPen(QPen(QColor("#444444"), 1.5))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(center, 4, 4)
            for dx, dy in ((1, 0), (0, 1)):
                painter.drawLine(center - QPointF(9 * dx, 9 * dy), center + QPointF(9 * dx, 9 * dy))

        self.draw_gizmo(painter)
        grid = f"grid {length_text(scene.grid_step_nm)}" if scene.grid else ""
        painter.setPen(QColor("#444444"))
        painter.drawText(QRectF(8, 4, self.width() - 16, 2 * self.fontMetrics().lineSpacing() + 4),
                         Qt.AlignLeft, f"z ×{self.z_stretch:.2g}  {grid}\n{scene.info}")

    def gizmo_center(self):
        return np.array([GIZMO_px + 12, self.height() - GIZMO_px - 12])

    def gizmo_screen(self, points):
        view = np.asarray(points) @ self.rotation.T
        return self.gizmo_center() + GIZMO_px * np.column_stack([view[:, 0], -view[:, 1]])

    def draw_gizmo(self, painter):
        """x, y, z in the bottom left corner, turning with the view, each with a
        ring to turn about it. The far half of a ring is faint."""
        active = self.drag[1] if self.drag and self.drag[0] == "ring" else self.hover_ring
        for axis, (_, color) in enumerate(AXES):
            points, _ = RINGS[axis]
            depth = (points @ self.rotation.T)[:, 2]
            screen = self.gizmo_screen(points)
            width = 3.0 if axis == active else 1.6
            for k in range(len(points) - 1):
                near = depth[k] + depth[k + 1] >= 0
                painter.setPen(QPen(translucent(color, 230 if near else 70), width if near else 1.0))
                painter.drawLine(QPointF(*screen[k]), QPointF(*screen[k + 1]))

        center = QPointF(*self.gizmo_center())
        font = painter.font()
        font.setPointSizeF(font.pointSizeF() * 0.85)
        painter.setFont(font)
        for axis, (name, color) in enumerate(AXES):
            view = self.rotation[:, axis]
            direction = QPointF(view[0], -view[1])
            tip = center + direction * 0.6 * GIZMO_px
            painter.setPen(QPen(QColor(color), 1.8))
            painter.drawLine(center, tip)
            label = QRectF(tip + direction * 9 - QPointF(7, 8), QSizeF(14, 16))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(translucent("#ffffff", 210)))  # readable over the rings
            painter.drawEllipse(label)
            painter.setPen(QColor(color))
            painter.drawText(label, Qt.AlignCenter, name)

    def ring_at(self, position):
        """(axis, index of the nearest ring point) of the ring within reach, or None."""
        best = None
        for axis in range(3):
            distances = np.hypot(*(self.gizmo_screen(RINGS[axis][0]) - [position.x(), position.y()]).T)
            index = int(distances.argmin())
            if distances[index] <= RING_REACH_px and (best is None or distances[index] < best[0]):
                best = (distances[index], axis, index)
        return best[1:] if best else None

    # --- mouse ---------------------------------------------------------------

    def mousePressEvent(self, event):
        if self.scene is None or event.button() != Qt.LeftButton:
            return
        self.last_px = event.pos()
        grabbed = self.ring_at(event.pos())
        if grabbed:
            self.drag = ("ring", *grabbed)
        elif not event.modifiers() & Qt.ShiftModifier:
            self.drag = ("move",)
        else:
            # turn about the point of the plane under the mouse: anchor the camera
            # there, which leaves the picture as it is
            pivot = self.plane_point(event.pos())
            self.anchor_px = self.to_screen([pivot])[0]
            self.anchor_nm = pivot
            self.drag = ("turn",)
        self.setCursor(Qt.ClosedHandCursor)
        self.update()

    def mouseMoveEvent(self, event):
        if self.drag is None:
            hover = self.ring_at(event.pos()) if self.scene else None
            hover = hover[0] if hover else None
            if hover != self.hover_ring:
                self.hover_ring = hover
                self.setCursor(Qt.OpenHandCursor if hover is not None else Qt.ArrowCursor)
                self.update()
            return
        delta = np.array([event.pos().x() - self.last_px.x(), event.pos().y() - self.last_px.y()], dtype=float)
        self.last_px = event.pos()
        if not delta.any():
            return
        self.auto_fit = False
        if self.drag[0] == "move":
            self.anchor_px = self.anchor_px + delta
            self.update()
            return
        if self.drag[0] == "turn":
            # like a ball under the mouse: about the screen axis across the drag;
            # dragging over the whole view turns half a turn
            angle = np.linalg.norm(delta) * math.pi / min(self.width(), self.height())
            self.rotation = turn((delta[1], delta[0], 0.0), angle) @ self.rotation
        else:
            _, axis, index = self.drag
            # how the grabbed ring point moves on screen per radian, so the ring follows the mouse
            view = self.rotation @ RINGS[axis][1][index]
            along = np.array([view[0], -view[1]])
            angle = delta @ along / (GIZMO_px * max(along @ along, 0.1))
            self.rotation = self.rotation @ turn(np.eye(3)[axis], angle)
        u, _, vt = np.linalg.svd(self.rotation)  # keep it a pure rotation despite rounding
        self.rotation = u @ vt
        self.update()

    def mouseReleaseEvent(self, _):
        self.drag = None
        self.setCursor(Qt.ArrowCursor)
        self.update()

    def mouseDoubleClickEvent(self, _):
        self.rotation = start_rotation()
        self.auto_fit = True
        if self.scene is not None:
            self.z_stretch = self.scene.z_scale
        self.update()

    def wheelEvent(self, event):
        """Zoom, keeping the point under the mouse in place."""
        if self.scene is None:
            return
        factor = ZOOM_STEP ** (event.angleDelta().y() / 120)
        mouse = np.array([event.pos().x(), event.pos().y()], dtype=float)
        self.anchor_px = mouse + (self.anchor_px - mouse) * factor
        self.px_per_nm *= factor
        self.auto_fit = False
        self.update()
