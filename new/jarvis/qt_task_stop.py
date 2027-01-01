"""One GUI-thread Ctrl+Alt+J owner per UI. No registration on construction."""
from threading import Event
from PySide6.QtCore import QObject,QTimer,Signal,QEvent
from . import task_cancel
from .core.task_steering import TaskControl
from .qt_vision_hotkey import VisionHotkey


def owner(ui):
    current=getattr(ui,"_stop_owner",None)
    if current is None:
        current=Owner(ui)
        ui._stop_owner=current
    return current


class Owner(QObject):
    release=Signal(object)

    def __init__(self,ui,**test_backend):
        super().__init__(ui.window)
        self.ui=ui
        self.generation=0
        self.admission=-1
        self.task=self.vision=None
        self.key=VisionHotkey(self,**test_backend)
        self.timer=QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self.check)
        self.release.connect(self.finish)
        ui.window.installEventFilter(self)
        ui.app.aboutToQuit.connect(self.clear)

    def eventFilter(self,obj,event):
        if obj is self.ui.window and self.task:
            kind=event.type()
            if kind in (QEvent.Close,QEvent.Hide) or (kind==QEvent.WindowStateChange and obj.isMinimized()):
                # Preserve the user's escape path: cancel the exact registered
                # task before an intentional hide/minimize/close removes it.
                self.leave(notify=False)
        return False

    def clear(self):
        self.timer.stop()
        self.task=self.vision=None
        self.generation+=1
        self.admission=-1
        return self.key.unregister()

    @property
    def active(self):
        if not task_cancel.current(self.admission):return False
        if self.vision:
            mode,serial=self.vision
            return mode.active is True and mode.generation==serial and mode.admission==self.admission
        if not self.task:return False
        d,c,t,policy,scopes=self.task
        return (not getattr(self.ui,"_shutting_down",False) and not getattr(self.ui,"off",False)
                and d.running is True
                and d.control is c and d.token is t and c.cancel_event is t and not t.is_set()
                and d.plan_policy==policy and frozenset(d.plan_scopes)==scopes
                and not c.snapshot().terminal)

    def check(self):
        if self.task and not self.active:self.clear()

    def begin(self,d,control,*,approved,admission):
        if not self.key._gui() or approved is not True or d.ui is not self.ui:
            return "inactive"
        if self.vision or getattr(getattr(self.ui,"_vision_mode",None),"active",False):
            return "conflict"
        self.check()
        if self.task:return "conflict"
        if (type(control) is not TaskControl or len(control.snapshot().steps)<2
                or type(admission) is not int or not task_cancel.current(admission)):
            return "inactive"
        self.generation+=1
        self.admission=admission
        self.task=(d,control,d.token,d.plan_policy,frozenset(d.plan_scopes))
        status=self.key.register()
        # A failed global shortcut does not revoke ownership of the running
        # task. Retain its exact token so hiding/minimizing/closing the only
        # visible STOP surface still cancels it. No registration retry.
        if self.active:self.timer.start()
        else:self.clear()
        return status

    def finish(self,control):
        if self.task and self.task[1] is control:self.clear()

    def vision_start(self,mode):
        if mode.ui is not self.ui or mode.active is not True:return "inactive"
        if self.vision and self.vision[0] is not mode:return "conflict"
        self.check()
        if self.task or getattr(getattr(self.ui,"local_dialog",None),"running",False):
            return "conflict"
        if not self.clear():return "cleanup_unconfirmed"
        self.vision=(mode,mode.generation)
        self.admission=mode.admission
        return self.key.register()

    def vision_end(self,mode):
        if self.vision and self.vision[0] is mode:return self.clear()
        return True

    def leave(self,*,notify):
        # VisionHotkey delivers on GUI after validating the non-reused native ticket.
        if self.vision:
            mode=self.vision[0]
            if self.active:mode.leave(notify=notify)
            else:self.clear()
            return
        if not self.task:return
        d,c,t,_,_=self.task
        try:
            with d._state_lock:
                with c._cv:  # existing Condition uses an RLock; serialize with finish_run
                    if not self.active:return
                    view=c.stop()
                d.control=None
                d.running=False
                d.token=Event()
                d._steer_stamp=None
                d.progress=""
                d.follow=d.deadline=0
                d.display(view.summary())
                d.refresh()
        finally:self.finish(c)

