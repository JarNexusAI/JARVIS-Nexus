"""Explicit reply-only bubble and independent non-activating background mascot.

No speech, vision/capture, global input, persistent user data, or chat mutation.
The host owns reply eligibility and exact cancellation/response-generation guard.
"""
from __future__ import annotations

import time
import re
import unicodedata
import sys
from PySide6.QtCore import QObject, QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QRegion
from PySide6.QtWidgets import QLabel
from shiboken6 import isValid

from . import task_cancel, background_activity, media_fullscreen
from .chat_recent import _ApprovedResponse, _safe_shape
from .privacy_metadata import is_private_response
from .qt_glass_orb import GlassOrb

SIZE = 64
MARGIN = 8
MAX_PREVIEW = 240
MAX_EXTERNAL_PREVIEW = 800
VISIBLE_MS = 8500
MAX_EXTERNAL_MS = 30000
_FLAGS = (Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
          Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
_STATES = {
    "idle": ("Готов", "#65d9a2"),
    "listening": ("Слушает", "#62aeff"),
    "thinking": ("Выполняет", "#ad99ff"),
    "speaking": ("Говорит", "#62aeff"),
    "disabled": ("Микрофон выкл.", "#a1a1aa"),
}


def eligible(value, external=False):
    # Only direct host delivery. External text must additionally bear the
    # *existing* approved bounded reply marker, not merely lack a private flag.
    if type(value) not in (str, _ApprovedResponse) or is_private_response(value):
        return False
    if not value or len(value) > 32768:
        return False
    if external and (type(value) is not _ApprovedResponse or not _safe_shape(value)):
        return False
    return True


# No raw desktop disclosure merely because an output is str-compatible.
# The host must first attest an exact ordinary final reply; this secondary
# content filter conservatively hides credential/PII-like strings, paths,
# links, private metadata and accidentally returned reasoning delimiters.
_EXTERNAL_SENSITIVE = re.compile(
    r"(?:https?://|www\.|[A-Za-z]:[\\/]|\\\\[^\s]|"
    r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d)|"
    r"\b(?:sk-|ghp_|github_pat_|xox[baprs]-)[A-Za-z0-9_-]{8,}|"
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}|"
    r"<\s*/?\s*(?:think|analysis|reasoning)\b)", re.I)


def ordinary_external_eligible(value):
    if not eligible(value) or _EXTERNAL_SENSITIVE.search(value):
        return False
    try:
        from .action_center import history_command_text
        from .privacy_metadata import private_response_command, PRIVATE_RESULT_METADATA
        if value == PRIVATE_RESULT_METADATA:
            return False
        # Reuse the app's existing sensitive-input classifier as a secondary
        # restrictive output gate; failure is never permission to disclose.
        return not history_command_text(value)[1] and not private_response_command(value)
    except Exception:
        return False


def preview_text(value, limit=MAX_PREVIEW):
    # The full unmodified text is already in chat. Bound work and remove
    # directional/format and control characters before drawing the preview.
    limit=max(1,min(MAX_EXTERNAL_PREVIEW,limit))
    chunk = value[:limit + 1]
    clean = " ".join("".join(c if c.isprintable() and unicodedata.category(c) not in ("Cf", "Cs") else " "
                             for c in chunk).split())
    if len(value) > limit or len(clean) > limit:
        clean = clean[:limit].rstrip() + "…"
    return clean


def wrapped_preview(text, metrics, width, max_lines=3):
    """Three measured plain-text lines with a final elision, including long tokens."""
    if width <= 0 or not text:
        return ""
    lines = []
    remaining = text
    for _ in range(max_lines):
        if not remaining:
            break
        if metrics.horizontalAdvance(remaining) <= width:
            lines.append(remaining)
            remaining = ""
            break
        if len(lines) == max_lines - 1:
            lines.append(metrics.elidedText(remaining, Qt.ElideRight, width))
            remaining = ""
            break
        end = len(remaining)
        while end > 0 and metrics.horizontalAdvance(remaining[:end]) > width:
            end -= 1
        if not end:
            return ""
        split = remaining.rfind(" ", 0, end + 1)
        if split > 0:
            end = split
        lines.append(remaining[:end].rstrip())
        remaining = remaining[end:].lstrip()
    return "\n".join(lines)


def orb_geometry(area):
    if area is None or not area.isValid() or area.width() < SIZE + 2*MARGIN or area.height() < SIZE + 2*MARGIN:
        return None
    result = QRect(area.left() + (area.width()-SIZE)//2, area.top()+MARGIN, SIZE, SIZE)
    return result if area.contains(result) else None


def bubble_geometry(area, orb, width, height, *, external):
    """Never overlap orb or leave available bounds; no forced minimum on tiny screens."""
    if not area.isValid() or not orb.isValid() or width < 120 or height < 25:
        return None
    gap = 10
    choices = [
        QRect(orb.right()+1+gap, orb.center().y()-height//2, width, height),
        QRect(orb.left()-gap-width, orb.center().y()-height//2, width, height),
    ]
    if external:
        # Always below if the monitor cannot fit a side bubble.
        choices.insert(0, QRect(orb.center().x()-width//2, orb.bottom()+1+gap, width, height))
    else:
        choices.append(QRect(orb.center().x()-width//2, orb.bottom()+1+gap, width, height))
    return next((rect for rect in choices if area.contains(rect) and not rect.intersects(orb)), None)


def plaque_layout(area, orb, text, metrics, *, reply=False):
    """One centered external surface, bounded by current available screen."""
    if area is None or not area.isValid() or not area.contains(orb) or not text:
        return None
    pad_x,pad_y,gap=24,14,6
    line=max(1,metrics.lineSpacing())
    top=orb.bottom()+1+gap
    available_height=area.bottom()+1-MARGIN-top
    if reply:
        available_height=min(available_height,int(area.height()*.40))
    max_lines=min(12 if reply else 2,(available_height-pad_y)//line)
    if max_lines<1:return None
    width=min(480 if reply else 240,area.width()-2*MARGIN,
              max(80,metrics.horizontalAdvance(text)+pad_x))
    if width<80:return None
    shown=wrapped_preview(text,metrics,width-pad_x,max_lines=max_lines)
    if not shown:return None
    height=pad_y+line*len(shown.splitlines())
    rect=QRect(orb.center().x()-width//2,top,width,height)
    if not area.contains(rect) or rect.intersects(orb):return None
    return shown,rect


class BackgroundPlaque(QLabel):
    """Single actual standalone transparent, non-interactive status/reply label."""
    def __init__(self):
        super().__init__(None,_FLAGS | Qt.WindowTransparentForInput)
        self.setTextFormat(Qt.PlainText)
        self.setAlignment(Qt.AlignCenter)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_QuitOnClose,False)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.setWordWrap(False)
        self._fill=QColor("#272730")
        self._ink=QColor("#fafafa")
        self.appearance("b_dark",reply=False)

    def appearance(self,theme,*,reply):
        self._fill,self._ink=(QColor("#f5f5fa"),QColor("#15151a")) if theme=="b_light" else (QColor("#272730"),QColor("#fafafa"))
        font=QFont("Segoe UI",10 if reply else 9)
        if self.font()!=font:self.setFont(font)
        self.update()

    def paintEvent(self,event):
        painter=QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setRenderHint(QPainter.TextAntialiasing)
            # Explicitly clear the backing store on every resize/repaint so
            # old squared pixels cannot remain at rounded transparent corners.
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.fillRect(self.rect(),Qt.transparent)
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            rect=QRectF(self.rect()).adjusted(.5,.5,-.5,-.5)
            painter.setPen(Qt.NoPen)
            painter.setBrush(self._fill)
            radius=min(14.,rect.height()/2.)
            painter.drawRoundedRect(rect,radius,radius)
            painter.setPen(self._ink)
            painter.setFont(self.font())
            painter.drawText(self.rect().adjusted(12,7,-12,-7),Qt.AlignCenter,self.text())
        finally:painter.end()


class BackgroundOrb(GlassOrb):
    def __init__(self):
        # No parent window: Qt Tool surfaces with a hidden main owner may
        # disappear with it on some Windows configurations.
        super().__init__(None)
        self.phase = "idle"
        self.setWindowFlags(_FLAGS)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMinimumSize(0,0)
        self.setFixedSize(SIZE,SIZE)
        self.setMask(QRegion(QRect(0,0,SIZE,SIZE),QRegion.Ellipse))
        self.set_animation_quality("off")
        self.setContextMenuPolicy(Qt.CustomContextMenu)

    def set_phase(self, state, reduced):
        state = state if state in _STATES else "idle"
        if state != self.phase:
            self.phase = state
            self.update()
        self.set_state(state)
        # Static when idle/disabled or movement disabled. At most 20 fps
        # (existing low renderer setting) during a real active phase.
        self.set_animation_quality("low" if state in ("listening","thinking","speaking") and not reduced else "off")
        caption = "JARVIS: " + _STATES[state][0] + ". Нажатие — открыть, правая кнопка — стоп."
        if self.toolTip() != caption:
            self.setToolTip(caption)
            self.setAccessibleName(caption)

    def paintEvent(self,event):
        super().paintEvent(event)
        painter=QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor(_STATES[self.phase][1]),2.0,Qt.SolidLine,Qt.RoundCap))
            painter.setBrush(Qt.NoBrush)
            painter.drawArc(QRectF(self.rect()).adjusted(3.,3.,-3.,-3.),205*16,130*16)
        finally:
            painter.end()


class ReplyFeedback(QObject):
    def __init__(self, ui):
        super().__init__(ui.window)
        self.ui = ui
        self.orb = None
        self.inner = None
        self.outer = None
        self.activity = None
        self._activity_key = None
        self._activity_owner = None
        self._activity_generation = None
        self._activity_stopped = False
        self._shown = None
        self._next_tick = 0.0
        self._media_hidden=False
        self._media_fullscreen=False
        self._media_next_sample=0.0
        self._media_grace_until=0.0
        self._closed = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.clear)
        ui.app.aboutToQuit.connect(self.close)

    def _label(self, external):
        key = "outer" if external else "inner"
        widget = getattr(self,key)
        if widget is not None and isValid(widget):
            return widget
        if external:
            widget=BackgroundPlaque()
            self.outer=self.activity=widget
            return widget
        widget = QLabel(self.ui.window)
        widget.setTextFormat(Qt.PlainText)
        widget.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        widget.setAttribute(Qt.WA_TransparentForMouseEvents)
        widget.setAttribute(Qt.WA_ShowWithoutActivating)
        widget.setAttribute(Qt.WA_QuitOnClose,False)
        widget.setFocusPolicy(Qt.NoFocus)
        widget.setWordWrap(False)
        widget.setMargin(10)
        widget.setFont(QFont("Segoe UI",10))
        setattr(self,key,widget)
        return widget

    def _hide_activity(self):
        self._activity_key=None
        # The very same surface may now represent a validated final answer.
        # Status updates must not hide it or clear its text.
        if self._shown is not None and self._shown[4]:return
        if self.activity is not None and isValid(self.activity) and self.activity.isVisible():
            self.activity.hide()
            self.activity.clear()

    def _activity_phase(self,state):
        u=self.ui
        native=background_activity.native_snapshot()
        if native is not None:
            return native[0],("native",native[1]),native[2]
        generation=task_cancel.generation()
        dialog=getattr(u,"local_dialog",None)
        model=background_activity.model_phase(dialog)
        if model is not None:
            token,phase=model
            return generation,("dialog",token),phase
        if state=="listening" and u._command_capture_active(state):
            return generation,("listen",getattr(u,"listen_until",0),getattr(dialog,"follow",0)),"listen"
        if state=="speaking":
            from . import voice
            if getattr(voice,"is_playing",lambda:False)() is True:
                return generation,("speech",getattr(dialog,"token",None)),"speak"
        return None

    def _sync_activity(self,area,orb,state):
        try:observed=self._activity_phase(state)
        except Exception:observed=None
        if observed is None:
            self._hide_activity()
            self._activity_owner=None
            self._activity_generation=None
            self._activity_stopped=False
            return
        generation,owner,phase=observed
        if self._activity_stopped:
            if owner[0]=="native" and generation!=self._activity_generation:
                self._activity_stopped=False
            else:
                self._hide_activity();return
        if owner!=self._activity_owner:
            self._activity_owner=owner
            self._activity_generation=generation
        if (generation!=self._activity_generation or not task_cancel.current(generation)
                or self._shown is not None and self._shown[4]):
            self._hide_activity();return
        text=background_activity.label(phase)
        if not text or area is None or not area.contains(orb):
            self._hide_activity();return
        key=(phase,generation,self.ui.preview_theme,area,orb)
        if self._activity_key==key and self.activity is not None and self.activity.isVisible():return
        label=self._label(True)
        label.appearance(self.ui.preview_theme,reply=False)
        layout=plaque_layout(area,orb,text,QFontMetrics(label.font()))
        if layout is None:self._hide_activity();return
        shown,rect=layout
        if not task_cancel.current(generation):self._hide_activity();return
        label.setText(shown)
        label.setGeometry(rect)
        if not task_cancel.current(generation):self._hide_activity();return
        self._activity_key=key
        if not label.isVisible():label.show()

    def _background_allowed(self):
        u=self.ui
        return (not self._closed and not getattr(u,"_shutting_down",False)
                and isValid(u.window) and (not u.window.isVisible() or u.window.isMinimized())
                and getattr(u,"_onboarding_widget",None) is None
                and not getattr(getattr(u,"_mini_mode",None),"active",False)
                and not getattr(getattr(u,"_vision_mode",None),"active",False))

    def _main_allowed(self):
        u=self.ui
        return (not self._closed and not getattr(u,"_shutting_down",False)
                and isValid(u.window) and u.window.isVisible() and not u.window.isMinimized()
                and u.page=="home" and getattr(u,"_onboarding_widget",None) is None
                and not getattr(getattr(u,"_vision_mode",None),"active",False)
                and not (getattr(u,"_history_compact",False) and getattr(u,"_history_compact_open",False))
                and isValid(u.glass_orb) and u.glass_orb.isVisible())

    def _area(self):
        screen=self.ui.window.screen()
        return screen.availableGeometry() if screen is not None else None

    def _visual_state(self):
        u=self.ui
        state=u._orb_visual_state()
        if state=="listening" and not u._command_capture_active(state):
            state="disabled" if u.off else "idle"
        return state

    def _media_hold(self,state):
        # Only an admitted listening window, actual command/model/audio work,
        # existing exact pending confirmation, or rendered final reply.
        u=self.ui
        if state in ("listening","thinking","speaking") or getattr(u,"busy",False):return True
        if self._shown is not None and self._shown[4]:return True
        dialog=getattr(u,"local_dialog",None)
        if getattr(dialog,"pending",None) or getattr(dialog,"running",False) or getattr(dialog,"speaking",False):return True
        commands=sys.modules.get(__package__+".commands")
        if commands is not None and getattr(commands,"pending",None) is not None:return True
        if getattr(u,"_private_text_dialog",None) is not None:return True
        try:return u.app.activeModalWidget() is not None
        except Exception:return False

    def _media_should_hide(self,state,*,force_reply=False):
        now=time.monotonic()
        if force_reply or self._media_hold(state):
            self._media_grace_until=now+.65
            self._media_hidden=False
            return False
        if now<self._media_grace_until:
            self._media_hidden=False
            return False
        if now>=self._media_next_sample:
            self._media_next_sample=now+1.0
            try:
                u=self.ui
                self._media_fullscreen=media_fullscreen.foreground(int(u.window.winId()),u.app.platformName()) is True
            except Exception:self._media_fullscreen=False
        self._media_hidden=self._media_fullscreen
        return self._media_hidden

    def _conceal_background(self):
        self._hide_activity()
        if self.orb is not None and isValid(self.orb):
            self.orb.set_animation_quality("off")
            self.orb.hide()

    def _sync_background(self,*,sync_activity=True,force_reply=False):
        allowed=self._background_allowed()
        rect=orb_geometry(self._area()) if allowed else None
        if rect is None:
            self._media_hidden=False
            self._media_fullscreen=False
            self._media_next_sample=0.0
            self._conceal_background()
            return False
        state=self._visual_state()
        if self._media_should_hide(state,force_reply=force_reply):
            self._conceal_background()
            return False
        if self.orb is None:
            self.orb=BackgroundOrb()
            self.orb.clicked.connect(self._restore)
            self.orb.customContextMenuRequested.connect(self._stop)
        if self.orb.geometry()!=rect:
            if self._shown is not None and self._shown[4]:self.clear()
            self.orb.setGeometry(rect)
        u=self.ui
        self.orb.set_theme(u.preview_theme);getattr(self.orb,"set_mascot",lambda _:None)(getattr(u,"mascot_id","sphere"))
        reduced=bool(getattr(u,"_interaction_reduced_motion",False)) or getattr(u,"_render_quality","auto")=="off"
        self.orb.set_phase(state,reduced)
        if not self.orb.isVisible():
            self.orb.show()  # WA_ShowWithoutActivating, WindowDoesNotAcceptFocus
        visible=bool(self.orb.isVisible())
        if visible:
            if sync_activity:self._sync_activity(self._area(),rect,state)
        else:self._hide_activity()
        return visible

    def _restore(self,*_):
        self.clear();self._hide_activity()
        if not self._closed:self.ui.show_full()

    def _stop(self,*_):
        self.clear();self._hide_activity()
        if not self._closed:self.ui.stop_home()

    def _current(self, guard, generation):
        try:
            return (type(generation) is int and task_cancel.current(generation)
                    and callable(guard) and guard() is True)
        except Exception:
            return False

    def _last_reply(self, text):
        rows=getattr(self.ui,"chat_log",())
        return bool(rows and rows[-1][0]=="jarvis" and isinstance(rows[-1][1],str)
                    and not is_private_response(rows[-1][1]) and rows[-1][1]==text)

    def show_reply(self,text,*,guard,generation,external=False,external_notice=False,
                   ordinary_external=False,background_only=False):
        """GUI-thread only. Caller must provide final ordinary reply and live guard."""
        if self._closed or not self._current(guard,generation) or not eligible(text):
            return False
        if not self._last_reply(text):
            return False
        hidden=not self.ui.window.isVisible() or self.ui.window.isMinimized()
        if background_only is True and not hidden:
            return False
        if hidden:
            # Exact ordinary final replies are admitted only by existing host
            # privacy/provenance gates. Uncertain or protected content stays
            # in chat (a fixed notice carries no original answer).
            if getattr(self.ui,"_private_text_dialog",None) is not None:
                return False
            exact_external=(external is True and eligible(text,True)) or (
                ordinary_external is True and external_notice is True
                and ordinary_external_eligible(text))
            # Geometry/visibility preflight only: the producing native
            # scope may already have ended before the queued answer arrives.
            # Do not hide a still-visible status plaque before growing it.
            if not (exact_external or external_notice is True) or not self._sync_background(sync_activity=False,force_reply=True):
                return False
        elif not self._main_allowed():
            return False
        if hidden:
            # Atomic status -> answer transition on the same real widget.
            # Do not hide/show a live status plaque merely to replace text.
            self.timer.stop()
            self._shown=None
            self._activity_key=None
            if self.inner is not None and isValid(self.inner):
                self.inner.hide();self.inner.clear()
        else:self.clear()
        short=("Ответ готов. Откройте чат." if hidden and not exact_external else preview_text(text,MAX_EXTERNAL_PREVIEW if hidden else MAX_PREVIEW))
        if not short:self.clear();return False
        label=self._label(hidden)
        if hidden:
            area=self._area()
            orb=self.orb.geometry()
        else:
            window=self.ui.window
            point=self.ui.glass_orb.mapTo(window,QPoint(0,0))
            orb=QRect(point,self.ui.glass_orb.size())
            area=window.rect().adjusted(8,8,-8,-8)
        if area is None or not area.isValid() or not area.contains(orb):
            self.clear();return False
        if hidden:
            label.appearance(self.ui.preview_theme,reply=True)
            layout=plaque_layout(area,orb,short,QFontMetrics(label.font()),reply=True)
            if layout is None:self.clear();return False
            shown,geometry=layout
        else:
            width=min(280,max(120,area.width()-20))
            metrics=QFontMetrics(label.font())
            width=min(width,max(135,metrics.horizontalAdvance(short)+22))
            shown=wrapped_preview(short,metrics,width-22)
            if not shown:return False
            height=20 + metrics.lineSpacing()*len(shown.splitlines())
            geometry=bubble_geometry(area,orb,width,height,external=False)
            if geometry is None:
                width=min(width,180)
                shown=wrapped_preview(short,metrics,width-22)
                height=20+metrics.lineSpacing()*len(shown.splitlines())
                geometry=bubble_geometry(area,orb,width,height,external=False)
            if geometry is None or not shown:return False
            light=self.ui.preview_theme=="b_light"
            bg,ink,edge=("#f5f5fa","#15151a","#bcbcc5") if light else ("#272730","#fafafa","#525264")
            label.setStyleSheet("QLabel{background:"+bg+";color:"+ink+";border:1px solid "+edge+";border-radius:14px;}")
        if not self._current(guard,generation) or not self._last_reply(text):
            self.clear();return False
        label.setText(shown)
        label.setGeometry(geometry)
        if not self._current(guard,generation) or not self._last_reply(text):
            self.clear();return False
        self._shown=(label,text,guard,generation,hidden,orb)
        if not label.isVisible():label.show()
        if not hidden:label.raise_()
        if not self._current(guard,generation) or not self._last_reply(text):
            self.clear()
            return False
        # Longer admitted text remains readable instead of vanishing at 8.5 s.
        # The complete answer is still in chat; layout remains screen-bounded.
        duration=VISIBLE_MS if not hidden else min(MAX_EXTERNAL_MS,max(VISIBLE_MS,len(short)*45))
        self.timer.start(duration)
        return True

    def clear_reply_for_delivery(self):
        # Native say("jarvis",...) clears a previous answer, not a current live
        # work caption. Preserve only the latter, so ordinary uncached results
        # can grow the already-visible plaque in place on the next host callback.
        if self._shown is None and self._activity_key is not None:
            self.timer.stop()
            if self.inner is not None and isValid(self.inner):
                self.inner.hide();self.inner.clear()
            return
        self.clear()

    def clear(self):
        self.timer.stop()
        self._shown=None
        self._activity_key=None
        for label in (self.inner,self.outer):
            if label is not None and isValid(label):
                label.hide()
                label.clear()

    def visibility_changed(self):
        # The explicit mini controller hides its main window just before
        # exposing itself; let that synchronous transition settle.
        self.clear();self._hide_activity()
        self._next_tick=0.0
        if not self._background_allowed() and self.orb is not None and isValid(self.orb):
            self.orb.set_animation_quality("off")
            self.orb.hide()
        QTimer.singleShot(0,self.tick)

    def tick(self):
        """Uses existing UI meter loop; no new permanent polling/idle animation."""
        if self._closed:return
        if self._activity_generation is not None and not task_cancel.current(self._activity_generation):
            self._activity_stopped=True
            self._hide_activity()
        if self._shown is not None:
            label,text,guard,generation,hidden,anchor=self._shown
            # Cheap STOP/generation fence at existing meter cadence (33 ms);
            # full guard+placement check at bounded 200ms cadence only.
            if not task_cancel.current(generation) or not isValid(label) or not label.isVisible():
                self.clear()
        now=time.monotonic()
        # While a media-hidden orb is waiting, the already existing 33 ms
        # meter can reveal an admitted wake/command without waiting 200 ms.
        # No additional timer, input hook, screen capture or media polling.
        if self._media_hidden and self._background_allowed() and self._media_hold(self._visual_state()):
            self._next_tick=0.0
        if now<self._next_tick:return
        self._next_tick=now+.20
        background=self._sync_background()
        if self._shown is not None:
            label,text,guard,generation,hidden,anchor=self._shown
            if (not self._current(guard,generation) or not self._last_reply(text)
                    or (hidden and (not background or getattr(self.ui,"_private_text_dialog",None) is not None
                                    or self._area() is None or not self._area().contains(label.geometry())))
                    or (not hidden and not self._main_allowed())):
                self.clear()
            elif not hidden:
                orb=self.ui.glass_orb
                point=orb.mapTo(self.ui.window,QPoint(0,0))
                if QRect(point,orb.size())!=anchor:self.clear()

    def close(self):
        if self._closed:return
        self._closed=True
        self.clear();self._hide_activity()
        for widget in (self.orb,self.outer):
            if widget is not None and isValid(widget):
                if widget is self.orb:widget.set_animation_quality("off")
                widget.hide()
                widget.deleteLater()
        self.orb=self.outer=self.activity=None
