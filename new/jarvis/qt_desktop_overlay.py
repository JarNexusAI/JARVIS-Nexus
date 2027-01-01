"""Transient, click-through desktop cue. All calls run on the Qt GUI thread.

The controller supplies a current, independently verified rectangle, not a
window title, arbitrary UI text, model output or a screen capture. No input
hooks, global screen scans or permanent polling belong to this view.
"""
from __future__ import annotations

from math import ceil, floor, isfinite
from PySide6.QtCore import QEvent, QObject, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QWidget
from .qt_glass_orb import GlassOrb

_STATES = {
    "listening": ("Слушаю", "listening", "#73d7ff"),
    "thinking": ("Думаю", "thinking", "#beb4ff"),
    "executing": ("Выполняю", "busy", "#7fdfcb"),
    "permission": ("Жду разрешения", "thinking", "#ffd598"),
    "paused": ("Пауза", "idle", "#f6c47e"),
}
_FLAGS = (Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
          Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
_WIDTH, _HEIGHT, _STOP, _GAP = 176, 48, 64, 14


def _logical(rect, screen, scale):
    """Windows QScreen origins stay in desktop coordinates. Round outwards."""
    if not isfinite(scale) or not 0.5 <= scale <= 8:
        return None
    x, y, w, h = rect
    ox, oy = screen.x(), screen.y()
    left, top = floor((x - ox) / scale), floor((y - oy) / scale)
    box = QRect(ox + left, oy + top, ceil((x + w - ox) / scale) - left,
                ceil((y + h - oy) / scale) - top)
    return box if screen.contains(box) else None


def _place(target, area):
    """Return a whole badge + STOP footprint or decline, never cover target."""
    width = _WIDTH + 4 + _STOP
    area = area.adjusted(3, 3, -3, -3)
    if area.width() < width or area.height() < _HEIGHT:
        return None
    x = min(max(target.center().x() - width // 2, area.left()), area.right() - width + 1)
    y = min(max(target.center().y() - _HEIGHT // 2, area.top()), area.bottom() - _HEIGHT + 1)
    for left, top, arrow in (
        (target.right() + 1 + _GAP, y, "←"),
        (target.left() - width - _GAP, y, "→"),
        (x, target.bottom() + 1 + _GAP, "↑"),
        (x, target.top() - _HEIGHT - _GAP, "↓"),
    ):
        box = QRect(left, top, width, _HEIGHT)
        if area.contains(box):
            return box, arrow
    return None


def _configure(widget, interactive=False):
    widget.setAttribute(Qt.WA_ShowWithoutActivating)
    widget.setAttribute(Qt.WA_QuitOnClose, False)
    widget.setFocusPolicy(Qt.NoFocus)
    if not interactive:
        widget.setAttribute(Qt.WA_TranslucentBackground)
        widget.setAttribute(Qt.WA_TransparentForMouseEvents)
        widget.setAutoFillBackground(False)


class _Badge(QWidget):
    def __init__(self, parent):
        super().__init__(parent, _FLAGS | Qt.WindowTransparentForInput)
        _configure(self)
        self.state = "paused"
        self.arrow = ""
        self.orb = GlassOrb(self)
        self.orb.setFixedSize(46, 46)
        self.orb.move(1, 1)
        self.orb.setFocusPolicy(Qt.NoFocus)
        self.orb.setToolTip("")
        self.orb.setAccessibleDescription("")
        self.orb.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.orb.set_animation_quality("medium")  # existing 25 ms timer, no new render loop

    def refresh(self, state, arrow):
        if (self.state, self.arrow) != (state, arrow) or not self.isVisible():
            self.state, self.arrow = state, arrow
            label, motion, _ = _STATES[state]
            self.setAccessibleName(label)
            self.orb.set_state(motion)
            self.update()

    def paintEvent(self, event):
        label, _, color = _STATES[self.state]
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor("#484966"), 1))
            painter.setBrush(QColor(17, 19, 35, 240))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 16, 16)
            font = QFont("Segoe UI")
            font.setPixelSize(12)
            font.setWeight(QFont.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor(color))
            painter.drawText(QRect(46, 2, 125, 44), Qt.AlignVCenter | Qt.AlignLeft,
                             (self.arrow + " " if self.arrow else "") + label)
        finally:
            painter.end()


class _Outline(QWidget):
    def __init__(self, parent):
        super().__init__(parent, _FLAGS | Qt.WindowTransparentForInput)
        _configure(self)

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor("#7ebdff"), 2))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -2), 5, 5)
        finally:
            painter.end()


class DesktopOverlay(QObject):
    """One controller-owned overlay. Heartbeats reuse the panel's status events."""

    def __init__(self, parent, *, on_stop):
        super().__init__(parent)
        if not callable(on_stop):
            raise TypeError("on_stop")
        self._owner = parent
        self._on_stop = on_stop
        self._generation = -1
        self._closed = -1
        self.badge = _Badge(parent)
        self.outline = _Outline(parent)
        self.stop = QPushButton("СТОП", parent)
        self.stop.setWindowFlags(_FLAGS)
        _configure(self.stop, interactive=True)
        self.stop.setAccessibleName("Остановить управление JARVIS")
        self.stop.setAutoDefault(False)
        self.stop.setStyleSheet(
            "QPushButton{background:#512133;color:#fff1f5;border:1px solid #eb899b;"
            "border-radius:10px;font:600 12px 'Segoe UI';}"
            "QPushButton:hover{background:#7a2940;}QPushButton:pressed{background:#9d2843;}")
        self.stop.pressed.connect(self._stop)
        self._lease = QTimer(self)
        self._lease.setSingleShot(True)
        self._lease.setInterval(2000)
        self._lease.timeout.connect(self.dismiss)
        parent.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self._owner and event.type() in (QEvent.Hide, QEvent.Close):
            self.dismiss()
        return False

    def _stop(self):
        if self.stop.isVisible() and self._generation > self._closed:
            self.dismiss()
            self._on_stop()

    def dismiss(self, generation=None):
        if generation is None:
            generation = self._generation
        if type(generation) is not int or generation < self._generation:
            return
        self._closed = max(self._closed, generation)
        self._lease.stop()
        for widget in (self.stop, self.outline, self.badge):
            if not widget.isHidden():
                widget.hide()

    def _layout(self, target, physical):
        if target is None:
            # Status only. No inferred target or highlight from pointer location.
            owner = self._owner.window()
            screen = owner.screen()
            if not screen:
                return None
            area = screen.availableGeometry()
            corner = owner.frameGeometry().intersected(area).topRight()
            placement = _place(QRect(corner.x() - 8, corner.y() + 32, 1, 1), area)
            return (placement[0], "", None) if placement else None
        if isinstance(target, QRect):
            target = target.getRect()
        if (type(target) not in (tuple, list) or len(target) != 4
                or not all(type(n) is int and abs(n) <= 1_000_000 for n in target)
                or min(target[2:]) <= 0):
            return None
        matches = []
        for screen in QGuiApplication.screens():
            box = _logical(target, screen.geometry(), screen.devicePixelRatio() if physical else 1.)
            if box is not None:
                matches.append((screen.availableGeometry(), box))
        if len(matches) != 1:
            return None
        area, box = matches[0]
        placement = _place(box, area)
        if not placement or not area.contains(box):
            return None
        edge = box.adjusted(-5, -5, 5, 5)
        # Bound the backing store. Oversized targets get only a nearby cue.
        outline = edge if area.contains(edge) and edge.width() <= 768 and edge.height() <= 512 else None
        return (*placement, outline)

    @staticmethod
    def _show(widget, box):
        if widget.geometry() != box:
            widget.setGeometry(box)
        if not widget.isVisible():
            widget.show()

    def present(self, generation, state, target=None, *, hint=False, physical=False):
        if type(generation) is not int or generation <= self._closed or generation < self._generation:
            return False
        self._generation = generation
        if (not self._owner.isVisible() or self._owner.window().isMinimized()
                or type(state) is not str or state not in _STATES or type(physical) is not bool):
            self.dismiss()
            return False
        layout = self._layout(target, physical)
        if not layout:
            self.dismiss()
            return False
        area, arrow, outline = layout
        self.badge.refresh(state, arrow if hint is True else "")
        if outline is not None:
            self._show(self.outline, outline)
        elif not self.outline.isHidden():
            self.outline.hide()
        self._show(self.badge, QRect(area.x(), area.y(), _WIDTH, _HEIGHT))
        self._show(self.stop, QRect(area.x() + _WIDTH + 4, area.y() + 5, _STOP, _HEIGHT - 10))
        self._lease.start()
        return True

