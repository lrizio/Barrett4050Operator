"""widgets.py - the analog S meter and the on-screen tuning knob (same look as the BarrettDisplay panel)."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient)
from PySide6.QtWidgets import QSizePolicy, QWidget

INK = QColor("#1a1a1a")
RED = QColor("#d01818")
S9_FRAC = 0.55                                   # position of S9 along the scale (0 = S0, 1 = S9 + 60 dB)
SPAN = 40.0                                      # the scale covers +/- this many degrees either side of vertical


def meter_fraction(dbm: float) -> float:
    """0 .. 0.62 = S0 .. S9 (6 dB per S unit, S9 = -73 dBm); 0.62 .. 1 = S9 .. S9 + 60 dB."""
    if dbm <= -73:
        return max(0.0, 9.0 + (dbm + 73) / 6.0) / 9.0 * S9_FRAC
    return S9_FRAC + (1 - S9_FRAC) * min((dbm + 73) / 60.0, 1.0)


class SMeterWidget(QWidget):
    """Wide, short analog meter: white face, black scale up to S9, red above, needle that eases to each reading."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._target = 0.0
        self._now = 0.0
        self._text = ""
        self.setFixedSize(270, 112)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._ease)

    def set_dbm(self, dbm: float | None, text: str = "") -> None:
        if dbm is None:
            return
        self._target = meter_fraction(dbm)
        self._text = text
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def _ease(self) -> None:
        d = self._target - self._now
        if abs(d) < 0.002:
            self._now = self._target
            self._timer.stop()
        else:
            self._now += d * 0.35
        self.update()

    # ---- painting --------------------------------------------------------------------------------------
    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        W, H = float(self.width()), float(self.height())
        face = QRectF(1, 1, W - 2, H - 2)
        grad = QLinearGradient(0, 0, 0, H)
        grad.setColorAt(0.0, QColor("#fbfbf7"))
        grad.setColorAt(1.0, QColor("#e6e6de"))
        p.setPen(QPen(QColor("#6b7380"), 2))
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(face, 8, 8)
        clip = QPainterPath()
        clip.addRoundedRect(face.adjusted(1, 1, -1, -1), 7, 7)
        p.setClipPath(clip)

        Rr = W * 0.58
        cx, cy = W * 0.5, H * 0.36 + Rr

        def pt(f: float, rad: float) -> QPointF:
            th = math.radians(-SPAN + 2 * SPAN * f)
            return QPointF(cx + rad * math.sin(th), cy - rad * math.cos(th))

        def arc(f0: float, f1: float, color: QColor, width: float):
            th0, th1 = -SPAN + 2 * SPAN * f0, -SPAN + 2 * SPAN * f1
            pen = QPen(color, width)
            pen.setCapStyle(Qt.FlatCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawArc(QRectF(cx - Rr, cy - Rr, 2 * Rr, 2 * Rr), int((90 - th1) * 16), int((th1 - th0) * 16))

        arc(0.0, S9_FRAC, INK, 3.2)
        arc(S9_FRAC, 1.0, RED, 7.5)

        f9 = S9_FRAC
        ticks = [(n / 9 * f9, str(n) if n in (1, 3, 5, 7) else None, n in (1, 3, 5, 7)) for n in range(1, 9)]
        ticks += [(f9, "9", True)]
        for db in (10, 20, 30, 40, 50, 60):
            ticks.append((f9 + (1 - f9) * db / 60, f"+{db}" if db in (20, 40, 60) else None, db in (20, 40, 60)))
        small = QFont("Segoe UI", 8)
        small.setBold(True)
        p.setFont(small)
        for f, txt, major in ticks:
            col = RED if f >= f9 - 0.001 else INK
            p.setPen(QPen(col, 1.6))
            p.drawLine(pt(f, Rr), pt(f, Rr + (10 if major else 6)))
            if txt:
                c = pt(f, Rr + 20)
                p.drawText(QRectF(c.x() - 22, c.y() - 10, 44, 20), Qt.AlignCenter, txt)
        c = pt(-0.07, Rr + 18)
        p.setPen(INK)
        p.drawText(QRectF(c.x() - 14, c.y() - 10, 28, 20), Qt.AlignCenter, "S")

        npen = QPen(QColor("#101010"), 3.0)
        npen.setCapStyle(Qt.RoundCap)
        p.setPen(npen)
        p.drawLine(pt(self._now, Rr * 0.55), pt(self._now, Rr * 1.03))

        if self._text:
            t = QFont("Consolas", 10)
            t.setBold(True)
            p.setFont(t)
            p.setPen(INK)
            p.drawText(QRectF(0, H - 24, W, 20), Qt.AlignCenter, self._text)
        p.end()


class TuneKnob(QWidget):
    """Black knurled knob with a chrome ring. Drag it round (or use the mouse wheel): emits stepped(+1/-1) per detent."""
    stepped = Signal(int)
    DETENT = 0.21                                 # radians per step (about 12 degrees)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ang = 0.0
        self._last = 0.0
        self._acc = 0.0
        self._down = False
        self._label = ""
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFixedSize(230, 230)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("Drag round to tune (or use the mouse wheel); each click moves one step")

    def set_label(self, text: str) -> None:
        self._label = text
        self.update()

    # ---- interaction -----------------------------------------------------------------------------------
    def _angle_at(self, pos) -> float | None:
        dx, dy = pos.x() - self.width() / 2, pos.y() - self.height() / 2
        if math.hypot(dx, dy) < self.width() * 0.12:
            return None
        return math.atan2(dy, dx)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            a = self._angle_at(ev.position())
            if a is not None:
                self._last, self._acc, self._down = a, 0.0, True
                self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, ev):
        if not self._down:
            return
        a = self._angle_at(ev.position())
        if a is None:
            return
        d = a - self._last
        if d > math.pi:
            d -= 2 * math.pi
        elif d < -math.pi:
            d += 2 * math.pi
        self._last = a
        self._ang += d
        self._acc += d
        while abs(self._acc) >= self.DETENT:
            direction = 1 if self._acc > 0 else -1
            self._acc -= direction * self.DETENT
            self.stepped.emit(direction)
        self.update()

    def mouseReleaseEvent(self, _ev):
        self._down = False
        self.setCursor(Qt.OpenHandCursor)

    def wheelEvent(self, ev):
        n = int(ev.angleDelta().y() / 120)
        if n:
            self._ang += n * self.DETENT
            self.stepped.emit(1 if n > 0 else -1)
            self.update()
        ev.accept()

    # ---- painting --------------------------------------------------------------------------------------
    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = min(self.width(), self.height())
        R = s / 2 - 4
        c = QPointF(self.width() / 2, self.height() / 2)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 90))                                           # drop shadow
        p.drawEllipse(QPointF(c.x(), c.y() + 4), R, R)
        body = QRadialGradient(QPointF(c.x() - R * 0.3, c.y() - R * 0.35), R * 1.4)
        body.setColorAt(0.0, QColor("#2a2c33"))
        body.setColorAt(1.0, QColor("#0e0f12"))
        p.setBrush(QBrush(body))
        p.drawEllipse(c, R, R)
        p.setPen(QPen(QColor("#3a3c44"), 1.6))                                    # knurl: ticks that turn with the knob
        for k in range(60):
            th = self._ang + k * (2 * math.pi / 60)
            p.drawLine(QPointF(c.x() + math.sin(th) * R * 0.88, c.y() - math.cos(th) * R * 0.88),
                       QPointF(c.x() + math.sin(th) * (R - 1.5), c.y() - math.cos(th) * (R - 1.5)))
        p.setPen(QPen(QColor(255, 255, 255, 55), 2))                              # light on the upper-left grip edge
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(c.x() - R + 3, c.y() - R + 3, 2 * R - 6, 2 * R - 6), 110 * 16, 90 * 16)
        r2 = R * 0.80
        ring = QLinearGradient(c.x() - r2, c.y() - r2, c.x() + r2, c.y() + r2)    # chrome ring
        ring.setColorAt(0.0, QColor("#f4f6f8"))
        ring.setColorAt(0.5, QColor("#9aa2ad"))
        ring.setColorAt(1.0, QColor("#e2e6ea"))
        p.setPen(QPen(QBrush(ring), 4.0))
        top = QRadialGradient(QPointF(c.x() - r2 * 0.3, c.y() - r2 * 0.4), r2 * 1.3)
        top.setColorAt(0.0, QColor("#33353c"))
        top.setColorAt(1.0, QColor("#1c1d22"))
        p.setBrush(QBrush(top))
        p.drawEllipse(c, r2, r2)
        p.setPen(Qt.NoPen)                                                        # position mark
        p.setBrush(QColor("#e6eaf0"))
        p.drawEllipse(QPointF(c.x() + math.sin(self._ang) * R * 0.6, c.y() - math.cos(self._ang) * R * 0.6), 5.0, 5.0)
        if self._label:
            f = QFont("Segoe UI", 13)
            p.setFont(f)
            p.setPen(QColor("#8a94a6"))
            p.drawText(QRectF(c.x() - 50, c.y() - 14, 100, 28), Qt.AlignCenter, self._label)
        p.end()
