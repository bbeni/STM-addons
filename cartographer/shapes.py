"""Shapes drawn on the map and in the 3D view, as QPainterPaths, and the
helpers both views share.

Glyphs keep their size on screen: paths in pixels, y pointing down. blob() is in
nm, like the map.
"""

import math

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QPainterPath, QPainterPathStroker, QPolygonF, QTransform


def length_text(length_nm):
    return f"{length_nm / 1000:.3g} µm" if abs(length_nm) >= 1000 else f"{length_nm:.0f} nm"


def translucent(color, alpha):
    qcolor = QColor(color)
    qcolor.setAlpha(alpha)
    return qcolor


def polygon_path(points):
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
    path.closeSubpath()
    return path


def tip_path():
    # an etched STM tip: a wire tapering to its apex, which is at the position (0, 0)
    path = QPainterPath(QPointF(0, 0))
    path.cubicTo(-1, -8, -6, -16, -6, -28)
    path.lineTo(-6, -44)
    path.lineTo(6, -44)
    path.lineTo(6, -28)
    path.cubicTo(6, -16, 1, -8, 0, 0)
    return path


def star_path(radius_px):
    points = []
    for k in range(10):
        r_px = radius_px if k % 2 == 0 else 0.45 * radius_px
        angle = math.pi * k / 5
        points.append((r_px * math.sin(angle), -r_px * math.cos(angle)))
    return polygon_path(points)


def face_path(radius_px, happy):
    """A filled face with eyes and mouth cut out: smiling or frowning."""
    r = radius_px
    face = QPainterPath()
    face.addEllipse(QPointF(0, 0), r, r)
    mouth = QPainterPath()
    if happy:  # the lower part of a circle around the middle of the face
        rect = QRectF(-0.55 * r, -0.5 * r, 1.1 * r, 1.1 * r)
        mouth.arcMoveTo(rect, 205)
        mouth.arcTo(rect, 205, 130)
    else:  # the upper part of a circle below the face
        rect = QRectF(-0.5 * r, 0.3 * r, r, r)
        mouth.arcMoveTo(rect, 35)
        mouth.arcTo(rect, 35, 110)
    stroker = QPainterPathStroker()
    stroker.setWidth(0.16 * r)
    stroker.setCapStyle(Qt.RoundCap)
    cut = stroker.createStroke(mouth)
    for side in (-1, 1):
        cut.addEllipse(QPointF(side * 0.36 * r, -0.3 * r), 0.14 * r, 0.14 * r)
    return face.subtracted(cut)


def arrow_path(angle_deg):
    """An arrow head pointing at angle_deg (clockwise from +x on screen)."""
    head = polygon_path([(10, 0), (-7, -8), (-3, 0), (-7, 8)])
    return QTransform().rotate(angle_deg).map(head)


def arrow_head(angle_deg, scale=1.0):
    """An arrow head with its tip at (0, 0), pointing at angle_deg (clockwise
    from +x on screen)."""
    head = polygon_path([(0, 0), (-17, -8), (-13, 0), (-17, 8)])
    return QTransform().rotate(angle_deg).scale(scale, scale).map(head)


def image_transform(image, width_px, height_px):
    """From the picture's pixels to the map: centred, stretched, turned
    counterclockwise, and upright (pixel rows run down, the map's y up)."""
    return (QTransform().translate(image.x_nm, image.y_nm).rotate(image.rotation_deg)
            .scale(image.width_nm / width_px, -image.height_nm / height_px)
            .translate(-width_px / 2, -height_px / 2))


def ruler_path(length_px=24.0, height_px=9.0):
    """A ruler with tick marks, centred at (0, 0): the symbol of a walker calibration."""
    body = QPainterPath()
    body.addRoundedRect(QRectF(-length_px / 2, -height_px / 2, length_px, height_px), 1.5, 1.5)
    ticks = QPainterPath()
    for k in range(1, 6):
        tick_px = height_px * (0.6 if k == 3 else 0.38)
        ticks.addRect(QRectF(-length_px / 2 + k * length_px / 6 - 0.7, -height_px / 2, 1.4, tick_px))
    return body.subtracted(ticks)


def convex_hull(points):
    points = sorted(set(points))
    if len(points) <= 2:
        return points

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    def half(points):
        hull = []
        for point in points:
            while len(hull) >= 2 and cross(hull[-2], hull[-1], point) <= 0:
                hull.pop()
            hull.append(point)
        return hull[:-1]

    return half(points) + half(points[::-1])


def blob(points_nm, radius_nm, square=False):
    """Everything closer than radius_nm to the convex hull of the points. With
    square, the hull grown by a square of half-width radius_nm: a polygon.

    Intent (2026-12-21): "sample outline like polygon when square is [chosen]".
    """
    if square:
        corners = [(x_nm + dx, y_nm + dy) for x_nm, y_nm in points_nm
                   for dx in (-radius_nm, radius_nm) for dy in (-radius_nm, radius_nm)]
        return polygon_path(convex_hull(corners))
    hull = convex_hull(points_nm)
    shape = QPainterPath()
    for x_nm, y_nm in hull:
        circle = QPainterPath()
        circle.addEllipse(QPointF(x_nm, y_nm), radius_nm, radius_nm)
        shape = shape.united(circle)
    if len(hull) >= 2:
        outline = polygon_path(hull)
        stroker = QPainterPathStroker()
        stroker.setWidth(2 * radius_nm)
        stroker.setJoinStyle(Qt.RoundJoin)
        stroker.setCapStyle(Qt.RoundCap)
        shape = shape.united(stroker.createStroke(outline)).united(outline)
    return shape
