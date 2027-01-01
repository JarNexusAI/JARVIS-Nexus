from PySide6.QtCore import Qt,QObject,QEvent,QRectF,QTimer
from shiboken6 import isValid
from PySide6.QtGui import QPainterPath,QRegion
from PySide6.QtWidgets import QApplication,QPushButton,QSizeGrip,QAbstractButton

def task_identity():
    if QApplication.platformName() == "windows":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Jarvis.Nexus.Desktop")

class Chrome(QObject):
    def __init__(self,ui,nav):
        super().__init__(ui.window)
        self.ui=ui
        self.win=ui.window
        self.win.setWindowFlag(Qt.WindowType.FramelessWindowHint,True)
        self.win.setAttribute(Qt.WA_TranslucentBackground)
        self.grip=QSizeGrip(self.win)
        self.grip.setStyleSheet("background:transparent;border:none;")
        self.buttons=[]
        for glyph,title,action in [('−','Свернуть',self.win.showMinimized),('□','Развернуть',self.toggle),('×','Закрыть',self.win.close)]:
            b=QPushButton(glyph)
            b.setAccessibleName(title)
            b.setToolTip(title)
            b.clicked.connect(action)
            b.setFixedSize(30,30)
            hover='#c74658' if glyph=='×' else 'rgba(125,151,220,95)'
            b.setStyleSheet('QPushButton{background:transparent;border:none;padding:0;min-height:28px;min-width:28px;font:18px "Segoe UI";border-radius:9px;} QPushButton:hover{background:'+hover+';} QPushButton:focus{border:1px solid #829cf5;}')
            nav.addWidget(b)
            self.buttons.append(b)
        QApplication.instance().installEventFilter(self)

    def install_icons(self):
        import ctypes,os
        from ctypes import wintypes as wt
        user=ctypes.WinDLL("user32")
        load=user.LoadImageW
        load.restype=wt.HANDLE
        load.argtypes=[wt.HINSTANCE,wt.LPCWSTR,wt.UINT,ctypes.c_int,ctypes.c_int,wt.UINT]
        send=user.SendMessageW
        send.argtypes=[wt.HWND,wt.UINT,wt.WPARAM,wt.LPARAM]
        send.restype=ctypes.c_ssize_t
        if not hasattr(self,"icons"):
            path=os.path.join(os.environ.get("JARVIS_RESOURCE_DIR",""),"jarvis.ico")
            self.icons=[load(None,path,1,size,size,0x10) for size in (16,32)]
        for index,icon in enumerate(self.icons):
            if icon:send(int(self.win.winId()),0x80,index,icon)

    def toggle(self):
        if self.win.isMaximized():self.win.showNormal()
        else:self.win.showMaximized()

    def eventFilter(self,obj,e):
        kind=e.type()
        if obj is self.win and kind in (QEvent.Resize,QEvent.WindowStateChange,QEvent.Show):
            if kind==QEvent.Show and QApplication.platformName()=="windows":
                self.install_icons()
            full=self.win.isMaximized()
            self.buttons[1].setText('❐' if full else '□')
            caption='Восстановить' if full else 'Развернуть'
            self.buttons[1].setToolTip(caption)
            self.buttons[1].setAccessibleName(caption)
            self.grip.setVisible(not full)
            self.grip.resize(13,13)
            self.grip.move(self.win.width()-14,self.win.height()-14)
            self.grip.raise_()
            if full or (self.win.width()>=800 and self.win.height()>=450):self.win.clearMask()
            else:
                path=QPainterPath()
                path.addRoundedRect(QRectF(self.win.rect()),28,28)
                self.win.setMask(QRegion(path.toFillPolygon().toPolygon()))
        if kind==QEvent.MouseButtonRelease and isinstance(obj,QAbstractButton) and obj.window() is self.win:
            # Clearing focus synchronously cancels QAbstractButton's pending click.
            # Let the release dispatch and clicked/toggled handlers finish first.
            def clear_mouse_focus(target=obj):
                if isValid(target) and target.hasFocus() and not target.testAttribute(Qt.WA_KeyboardFocusChange):
                    target.clearFocus()
            QTimer.singleShot(0, clear_mouse_focus)
        if kind==QEvent.FocusIn and isinstance(obj,QAbstractButton) and obj.window() is self.win:
            obj.setAttribute(Qt.WA_KeyboardFocusChange,e.reason() in (Qt.TabFocusReason,Qt.BacktabFocusReason,Qt.ShortcutFocusReason))
        if kind in (QEvent.MouseButtonPress,QEvent.MouseButtonDblClick) and e.button()==Qt.LeftButton:
            if obj in (self.ui.sidebar,self.ui.brand_icon,self.ui.brand_name,getattr(self.ui,"home_header",None)):
                if kind==QEvent.MouseButtonDblClick:self.toggle()
                elif self.win.windowHandle():self.win.windowHandle().startSystemMove()
                return True
        return False
