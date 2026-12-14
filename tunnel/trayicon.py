# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""The tray icon: a shield whose sign and color show the connection state.

Drawn with QPainter on a 24-unit grid, so every size stays sharp and no icon
theme is needed.  Kinds: "on" (filled shield with a check), "wait" (outlined
shield with three dots), "off" (outlined shield with a cross).
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

COLORS = {"on": "#5DCAA5", "wait": "#EF9F27", "off": "#E24B4A"}
SIZES = (16, 22, 24, 32, 48, 64)


def _shield() -> QPainterPath:
    path = QPainterPath(QPointF(12, 2.5))
    path.lineTo(19.5, 5.5)
    path.lineTo(19.5, 11.5)
    path.cubicTo(19.5, 16, 16.3, 19.6, 12, 21.5)
    path.cubicTo(7.7, 19.6, 4.5, 16, 4.5, 11.5)
    path.lineTo(4.5, 5.5)
    path.closeSubpath()
    return path


def _pen(color, width) -> QPen:
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def render(kind: str, size: int) -> QPixmap:
    color = QColor(COLORS.get(kind, COLORS["off"]))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 24, size / 24)
    shield = _shield()
    if kind == "on":
        p.fillPath(shield, color)
        p.setPen(_pen("#ffffff", 2.2))
        check = QPainterPath(QPointF(8.6, 12))
        check.lineTo(11, 14.4)
        check.lineTo(15.4, 9.6)
        p.drawPath(check)
    else:
        p.setPen(_pen(color, 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(shield)
        if kind == "wait":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            for x in (9, 12, 15):
                p.drawEllipse(QRectF(x - 1.3, 12 - 1.3, 2.6, 2.6))
        else:
            p.drawLine(QPointF(9.6, 9.6), QPointF(14.4, 14.4))
            p.drawLine(QPointF(14.4, 9.6), QPointF(9.6, 14.4))
    p.end()
    return pixmap


_cache = {}


def icon(kind: str) -> QIcon:
    """A QIcon with pixmaps for the usual tray sizes."""
    if kind not in _cache:
        result = QIcon()
        for size in SIZES:
            result.addPixmap(render(kind, size))
        _cache[kind] = result
    return _cache[kind]
