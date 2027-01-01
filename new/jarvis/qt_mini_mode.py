"""Lazy, compact companion window. No application or microphone ownership."""
import os
from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget
from shiboken6 import isValid

from .qt_glass_orb import GlassOrb

_STATUS = {
    "idle": ("\u0413\u043e\u0442\u043e\u0432", "#65d9a2"),
    "listening": ("\u0421\u043b\u0443\u0448\u0430\u0435\u0442", "#62aeff"),
    "thinking": ("\u0412\u044b\u043f\u043e\u043b\u043d\u044f\u0435\u0442", "#ad99ff"),
    "speaking": ("\u0413\u043e\u0432\u043e\u0440\u0438\u0442", "#62aeff"),
    "disabled": ("\u041d\u0430 \u0441\u0432\u044f\u0437\u0438", "#a1a1aa"),
    "muted": ("\u041d\u0430 \u0441\u0432\u044f\u0437\u0438", "#a1a1aa"),
}
_RESTORE = "\u0414\u0432\u043e\u0439\u043d\u043e\u0435 \u043d\u0430\u0436\u0430\u0442\u0438\u0435: \u043e\u0442\u043a\u0440\u044b\u0442\u044c JARVIS"


def mini_geometry(area):
    """Clamp to actual available work area, including negative monitor origins."""
    margin=min(12,max(0,area.width()//12),max(0,area.height()//12))
    width=min(180,max(1,area.width()-2*margin))
    height=min(222,max(1,area.height()-2*margin))
    return QRect(area.right()-margin-width+1,area.bottom()-margin-height+1,width,height)


def keep_topmost(window):
    """Assert the mini window's own Windows topmost z-order, without activation."""
    if QApplication.platformName()!="windows" or not isValid(window):return False
    try:
        import ctypes
        from .win32 import configure_user32
        hwnd=int(window.winId())
        if not hwnd:return False
        # HWND_TOPMOST, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_SHOWWINDOW.
        return bool(configure_user32().SetWindowPos(ctypes.c_void_p(hwnd),ctypes.c_void_p(-1),0,0,0,0,0x0053))
    except (OSError,RuntimeError,ValueError,AttributeError,TypeError):
        return False


class MiniWindow(QWidget):
    def __init__(self, restore):
        super().__init__(None,Qt.WindowType.Tool|Qt.WindowType.FramelessWindowHint|Qt.WindowType.WindowStaysOnTopHint)
        self.restore=restore
        self.setWindowTitle("JARVIS")
        self.setAccessibleName("JARVIS")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.disposing=False

    def closeEvent(self,event):
        if self.disposing:
            event.accept()
        else:
            event.ignore()
            self.restore()

    def mouseDoubleClickEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton:
            event.accept()
            self.restore()
        else:super().mouseDoubleClickEvent(event)


class MiniMode(QObject):
    """A single transient orb and state sampler while the full window is hidden."""
    def __init__(self,ui,*,work_area=None,orb_factory=GlassOrb):
        super().__init__(ui.window)
        self.ui=ui
        self.work_area=work_area or (lambda:ui.window.screen().availableGeometry())
        self.orb_factory=orb_factory
        self.window=None
        self.orb=None
        self.status=None
        self._key=None
        self._area=None
        self.timer=QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.refresh)

    @property
    def active(self):
        return self.window is not None and isValid(self.window) and self.window.isVisible()

    def open(self):
        if self.active:return
        if self.window is not None:self.dismiss()
        area=self.work_area()
        if not area.isValid():return
        win=MiniWindow(self.ui.show_full)
        win.setGeometry(mini_geometry(area))
        body=QWidget(win);body.setObjectName("miniBody")
        outer=QVBoxLayout(win);outer.setContentsMargins(0,0,0,0);outer.addWidget(body)
        layout=QVBoxLayout(body);layout.setContentsMargins(8,8,8,8);layout.setSpacing(2)
        orb=self.orb_factory(body)
        orb.setMinimumSize(0,0);orb.setAccessibleName("\u041e\u0442\u043a\u0440\u044b\u0442\u044c JARVIS")
        orb.setToolTip(_RESTORE)
        name=QLabel("Jar",body);name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name.setObjectName("miniName");name.setToolTip(_RESTORE)
        status=QPushButton(body);status.setObjectName("miniStatus")
        status.setMinimumHeight(38);status.setMaximumHeight(50)
        status.clicked.connect(self._toggle)
        layout.addWidget(orb,1);layout.addWidget(name);layout.addWidget(status)
        for obj in (body,orb,name):obj.installEventFilter(self)
        self.window,self.orb,self.status=win,orb,status
        self.body=body;self.name=name;self._key=None
        self._apply_theme()
        # Hiding the full owner synchronously stops its visual animation;
        # the new orb is only shown after the original is hidden.
        self.ui.window.hide()
        self.ui._sync_render_timer()
        win.show()
        win.setGeometry(mini_geometry(area))
        self._area=QRect(area)
        # Qt already marks the Tool window always-on-top; Windows also receives
        # a non-activating topmost request after its native handle is created.
        keep_topmost(win)
        self.refresh()
        self.timer.start()

    def _apply_theme(self):
        theme=self.ui.preview_theme
        light=theme=="b_light"
        bg="#e9e9f1" if light else "#171723"
        ink="#181921" if light else "#f5f5fa"
        edge="#cbcadb" if light else "#38384d"
        chip="#d9dae6" if light else "#252637"
        self.body.setStyleSheet(
            "QWidget#miniBody{background:"+bg+";border:1px solid "+edge+";border-radius:22px;}"
            "QLabel#miniName{font:700 19px 'Segoe UI';color:"+ink+";background:transparent;border:none;}"
            "QPushButton#miniStatus{background:"+chip+";color:"+ink+";border:0;border-radius:13px;padding:3px;font:12px 'Segoe UI';}"
            "QPushButton#miniStatus:focus{border:1px solid #78a8ff;}"
        )
        self.orb.set_theme(theme)
        getattr(self.orb,"set_mascot",lambda _:None)(getattr(self.ui,"mascot_id","sphere"))
        self._key=None
        self._theme=theme

    def refresh(self):
        if not self.active:
            self.timer.stop()
            return
        ui=self.ui
        # Reuse the existing bounded 100ms sampler. Reposition only when
        # the monitor's available work area really changes; never activate.
        area=self.work_area()
        if area.isValid() and area!=self._area:
            self.window.setGeometry(mini_geometry(area))
            self._area=QRect(area)
        if ui.preview_theme!=self._theme:self._apply_theme()
        quality="off" if getattr(ui,"_interaction_reduced_motion",False) else "low"
        if os.environ.get("JARVIS_QT_NO_RENDER")=="1":quality="off"
        self.orb.set_animation_quality(quality)
        state=ui._orb_visual_state()
        off=bool(ui.off)
        getattr(self.orb,"set_mascot",lambda _:None)(getattr(ui,"mascot_id","sphere"))
        self.orb.set_state(state)
        # Same host-owned command deadline as the full window; no mic polling.
        capture=getattr(ui,"_command_capture_active",lambda _:False)(state)
        self.orb.set_command_capture(capture)
        # The full renderer is stopped while hidden. Retain its session-local
        # activity clock rather than starting an independent idle countdown.
        policy=getattr(ui,"_mascot_idle",None)
        calendar=getattr(ui,"_mascot_calendar",None)
        if policy is not None and calendar is not None:
            self.orb.set_mascot_context(calendar.active(),policy.observe(state))
        self.orb.set_audio_level(max(ui.bands,default=0.0) if not off and state=="listening" else 0.0)
        key=(state,off)
        if self._key!=key:
            caption,tint=_STATUS.get(state,_STATUS["idle"])
            mic="\u041c\u0438\u043a\u0440\u043e\u0444\u043e\u043d "+("\u0432\u044b\u043a\u043b." if off else "\u0432\u043a\u043b.")
            action=("\u0412\u043a\u043b\u044e\u0447\u0438\u0442\u044c" if off else "\u0412\u044b\u043a\u043b\u044e\u0447\u0438\u0442\u044c")+" \u043c\u0438\u043a\u0440\u043e\u0444\u043e\u043d"
            self.status.setText("\u25cf "+caption+"\n"+mic)
            self.status.setToolTip(action);self.status.setAccessibleName(caption+". "+mic+". "+action)
            if self._theme=="b_light":tint={"idle":"#186344","listening":"#174f88","thinking":"#574298","speaking":"#174f88"}.get(state,"#52525b")
            self.status.setStyleSheet("QPushButton{color:"+tint+";} QPushButton:focus{border:1px solid #78a8ff;}")
            self._key=key

    def _toggle(self):
        if not self.active:return
        self.ui.toggle_off()
        self.refresh()

    def eventFilter(self,obj,event):
        if self.active:
            kind=event.type()
            if kind==QEvent.Type.MouseButtonDblClick and event.button()==Qt.MouseButton.LeftButton:
                self.ui.show_full()
                return True
            if obj is self.orb and kind==QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Space,Qt.Key.Key_Return,Qt.Key.Key_Enter):
                if not event.isAutoRepeat():self.ui.show_full()
                return True
        return False

    def dismiss(self):
        """Stop and release the transient renderer; never switch main tabs."""
        self.timer.stop()
        win=self.window
        self.window=self.orb=self.status=None
        self.body=self.name=None
        self._key=None
        self._area=None
        if win is not None and isValid(win):
            win.disposing=True
            win.hide()
            win.close()
            win.deleteLater()