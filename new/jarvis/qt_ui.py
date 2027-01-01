"""Experimental Qt Quick home UI. The stable classic UI is still the default."""
from __future__ import annotations
from . import assistant_name as identity
import math, os, time, json, threading, html
from pathlib import Path
import numpy as np
from shiboken6 import isValid
from PySide6.QtCore import QObject, QTimer, Signal, Slot, Qt, QRectF, QRect, QEvent, QSignalBlocker, QSize
from PySide6.QtGui import QColor, QImage, QFont, QCloseEvent, QPainter, QIcon, QShortcut, QKeySequence
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QLineEdit, QTextEdit, QComboBox, QProgressBar, QStackedWidget, QScrollArea, QBoxLayout, QFrame, QSizePolicy, QSystemTrayIcon, QMenu, QStyle, QGridLayout)
from PySide6.QtQuick import QQuickWindow, QQuickPaintedItem, QSGRendererInterface
from . import theme, voice, qt_colors, action_center
from .qt_graphite import GraphiteOrb, MonitorPanel, GRAPHITE_STYLE
from .qt_chat import RoundedChat,CopyLatestButton
from .qt_history_sidebar import RequestHistorySidebar
from .qt_sidebar_profile import SidebarProfile, create_invite_dialog
from .chat_recent import RecentChat, StartupNotice
from .qt_glass_background import GlassBackdrop
from .qt_ambient_dashboard import AmbientDashboard,read_opt_in,read_reduced_motion,save_option
from .qt_glass_orb import GlassOrb
from .qt_icons import apply_nav_icon,apply_brand_icon,apply_mic_icon,apply_send_icon,apply_system_icon
from .paths import data_path
from .onboarding import needs_onboarding,validate_name,ONBOARDING_VERSION,ONBOARDING_RELEASE

N=2200
I=np.arange(N,dtype=np.float32); Y=1-2*(I+.5)/N; A=I*2.39996; R=np.sqrt(1-Y*Y); X=R*np.cos(A); Z=R*np.sin(A)
SIDE=416

def fit_frame_to_work_area(frame,area):
    """Fit the entire decorated window inside the monitor's usable work area."""
    if area.isEmpty():return QRect(frame)
    w=min(max(1,frame.width()),area.width());h=min(max(1,frame.height()),area.height())
    x=min(max(frame.x(),area.x()),area.x()+area.width()-w)
    y=min(max(frame.y(),area.y()),area.y()+area.height()-h)
    return QRect(x,y,w,h)


def configure_window_icon(app,window):
    """Decode one local icon and share it with this application's own windows."""
    resource=Path(os.environ.get("JARVIS_RESOURCE_DIR",str(Path(__file__).resolve().parents[1])))
    icon=QIcon(str(resource/"jarvis.ico"))
    # QIcon may be non-null before lazy decoding proves an image is usable.
    if icon.isNull() or icon.pixmap(32,32).isNull():
        icon=app.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
    if not icon.isNull() and not icon.pixmap(32,32).isNull():
        app.setWindowIcon(icon)
        window.setWindowIcon(icon)
    return icon


def home_version_label(resource=None):
    """Read the application's own version resource once, never a guessed build."""
    root=Path(resource) if resource is not None else Path(os.environ.get("JARVIS_RESOURCE_DIR",str(Path(__file__).resolve().parents[1])))
    try:
        with (root/"JARVIS_VERSION.txt").open("rb") as fp:value=fp.read(128).decode("utf-8-sig").strip()
        if value and len(value)<=64 and value.isprintable():return value
    except (OSError,UnicodeError):pass
    return ""


class ResponsiveWindow(QMainWindow):
    resized=Signal(int,int)
    visibility_changed=Signal()
    def __init__(self):
        super().__init__()
        self._screen_handle=None;self._observed_screen=None;self._close_handler=None
        self._workarea_timer=QTimer(self);self._workarea_timer.setSingleShot(True);self._workarea_timer.setInterval(170)
        self._workarea_timer.timeout.connect(self.clamp_to_work_area)
        self._corner_hwnd=None
        self._corner_timer=QTimer(self);self._corner_timer.setSingleShot(True)
        self._corner_timer.timeout.connect(self._apply_native_corners)
    @staticmethod
    def _native_corners_supported():
        # The Windows 11 DWM compositor owns the actual outer frame.
        # Passive/offscreen tests and non-Windows platforms never call it.
        if (os.name!="nt" or os.environ.get("JARVIS_QT_NO_RENDER")=="1" or
                QApplication.platformName().lower()!="windows"):return False
        try:
            import sys
            return sys.getwindowsversion().build>=22000
        except (AttributeError,OSError):return False
    @staticmethod
    def _request_native_corners(hwnd):
        """Best-effort native rounded frame preference; no HWND style changes."""
        try:
            import ctypes
            from ctypes import wintypes
            api=ctypes.WinDLL("dwmapi",use_last_error=True).DwmSetWindowAttribute
            api.argtypes=(wintypes.HWND,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD)
            api.restype=ctypes.c_long  # HRESULT on Windows
            preference=ctypes.c_int(2)  # DWMWCP_ROUND
            return api(hwnd,33,ctypes.byref(preference),ctypes.sizeof(preference))==0
        except (AttributeError,OSError,TypeError,ValueError):return False
    def _schedule_native_corners(self):
        if isValid(self) and self._native_corners_supported():self._corner_timer.start(0)
    def _apply_native_corners(self):
        if (not isValid(self) or not self._native_corners_supported() or
                not self.isVisible() or not self.isWindow() or self.isMinimized() or
                self.windowFlags() & Qt.WindowType.FramelessWindowHint or self.windowHandle() is None):
            return
        # A native handle exists after Show. The compositor automatically
        # decides when corners are square (maximized/snapped/unsupported).
        try:hwnd=int(self.winId())
        except (RuntimeError,TypeError,ValueError):return
        if not hwnd or hwnd==self._corner_hwnd:return
        self._corner_hwnd=hwnd
        self._request_native_corners(hwnd)
    def event(self,event):
        result=super().event(event)
        if event.type()==QEvent.Type.WinIdChange and hasattr(self,"_corner_timer"):
            self._corner_hwnd=None
            self._schedule_native_corners()
        return result
    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.resized.emit(event.size().width(),event.size().height())
    def showEvent(self,event):
        super().showEvent(event)
        handle=self.windowHandle()
        if handle and handle is not self._screen_handle:
            self._screen_handle=handle;handle.screenChanged.connect(self._bind_screen);self._bind_screen(handle.screen())
        self._schedule_native_corners()
        self.visibility_changed.emit()
    def closeEvent(self,event):
        if self._close_handler and self._close_handler():
            event.ignore();return
        super().closeEvent(event)
    def hideEvent(self,event):
        super().hideEvent(event);self.visibility_changed.emit()
    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type()==QEvent.Type.WindowStateChange:
            self._schedule_native_corners()
            self.visibility_changed.emit()
    def _bind_screen(self,screen):
        old=self._observed_screen
        if old and isValid(old):
            try:old.availableGeometryChanged.disconnect(self._schedule_clamp)
            except (RuntimeError,TypeError):pass
        self._observed_screen=screen
        if screen and isValid(screen):screen.availableGeometryChanged.connect(self._schedule_clamp)
        self._schedule_clamp()
    def _schedule_clamp(self,*args):
        if isValid(self):self._workarea_timer.start()
    def clamp_to_work_area(self,area=None):
        # Ordinary offscreen layout tests intentionally emulate windows larger
        # than their virtual screen. Explicit area enables deterministic tests.
        if area is None and os.environ.get("JARVIS_QT_NO_RENDER")=="1":return
        if not isValid(self) or self.isMaximized() or self.isMinimized():return
        if area is None:
            handle=self.windowHandle();screen=handle.screen() if handle else None
            if not screen or not isValid(screen):screen=QApplication.primaryScreen()
            if not screen:return
            area=screen.availableGeometry()
        if area.isEmpty():return
        frame=self.frameGeometry();client=self.geometry()
        extra_w=max(0,frame.width()-client.width());extra_h=max(0,frame.height()-client.height())
        self.setMinimumSize(min(640,max(320,area.width()-extra_w)),
                            min(400,max(240,area.height()-extra_h)))
        target=fit_frame_to_work_area(frame,area)
        if target.width()!=frame.width() or target.height()!=frame.height():
            self.resize(max(self.minimumWidth(),target.width()-extra_w),
                        max(self.minimumHeight(),target.height()-extra_h))
        if target.topLeft()!=self.frameGeometry().topLeft():self.move(target.topLeft())

class CurrentPageStack(QStackedWidget):
    """Fit the active pane instead of reserving the tallest hidden tab."""
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        self.currentChanged.connect(lambda _:self.updateGeometry())
    def sizeHint(self):
        child=self.currentWidget()
        return child.sizeHint() if child is not None else QSize(0,0)
    def minimumSizeHint(self):
        child=self.currentWidget()
        return child.minimumSizeHint() if child is not None else QSize(0,0)

class ResponsivePageScroll(QScrollArea):
    """Constrain the content to its viewport so child reflows can shrink as well as grow."""
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True);self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    def fit_width(self):
        if not isValid(self):return
        child=self.widget()
        if child:
            child.setMinimumWidth(0);child.setMaximumWidth(max(1,self.viewport().width()))
    def resizeEvent(self,event):
        super().resizeEvent(event);self.fit_width()
        QTimer.singleShot(0,self.fit_width)
    def showEvent(self,event):
        super().showEvent(event);self.fit_width()

class RootAdapter:
    """Small compatibility surface used by main.py; callbacks execute on Qt's GUI thread."""
    def __init__(self,app,window):
        self.app,self.window=app,window
    def after(self,ms,callback):
        QTimer.singleShot(max(0,int(ms)),callback)
    def winfo_viewable(self):
        return self.window.isVisible()
    def mainloop(self):
        self.app.exec()

class Dispatch(QObject):
    invoke=Signal(object)
    def __init__(self):
        super().__init__()
        self.invoke.connect(self.run,Qt.ConnectionType.QueuedConnection)
    @Slot(object)
    def run(self,fn):
        try:fn()
        except Exception as exc:print("Qt UI callback:",exc)

class Orb(QQuickPaintedItem):
    """Vectorized point sphere, uploaded as one Qt Quick texture."""
    def __init__(self,parent):
        super().__init__(parent)
        self.setOpaquePainting(True);self.pixels=np.zeros((SIDE,SIDE,4),dtype=np.uint8)
        self.start=time.perf_counter();self.active=False;self.bands=[0.0]*24;self.cost=[]
        self.rings=[np.linspace(0,a,n,dtype=np.float32) for a,n in ((math.pi/2,220),(math.pi*130/180,330),(math.pi/6,90))]
        self.tick_angles=np.repeat(np.arange(60,dtype=np.float32)*math.pi/30,9)
        self.tick_rad=np.tile(np.arange(174,183,dtype=np.float32),60)*1.05
    def paint(self,p):
        now=time.perf_counter(); t=now-self.start; w=max(1.,self.width());h=max(1.,self.height())
        p.fillRect(QRectF(0,0,w,h),QColor(*theme.current["bg_top"]))
        k=min(w/560,h/470);p.save();p.translate((w-560*k)/2,(h-470*k)/2);p.scale(k,k)
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor(*theme.current["field"]))
        p.drawRoundedRect(QRectF(4,4,552,462),18,18)
        img=self.pixels;img.fill(0)
        angle=t*(1.0 if self.active else .7);co=math.cos(angle);si=math.sin(angle)
        xx=X*co-Z*si;zz=X*si+Z*co; yy=Y*.92-zz*.39;zz=Y*.39+zz*.92
        radius=121.8*(1+.05*np.sin(yy*9+angle*8)) if self.active else 121.8
        px=(SIDE/2+xx*radius).astype(np.intp);py=(SIDE/2+yy*radius).astype(np.intp)
        l=np.clip((zz+1.3)/2.3,0,1);m=np.clip((xx+yy+1.6)/3.2,0,1)
        colors=np.column_stack((8*(1-l)+(89*(1-m)+120*m)*l,20*(1-l)+(184*(1-m)+125*m)*l,40*(1-l)+255*l,np.full(N,255))).astype(np.uint8)
        for dy in (0,1):
            for dx in (0,1):img[py+dy,px+dx]=colors
        near=zz>.55;img[py[near]+2,px[near]+1]=colors[near];img[py[near]+1,px[near]+2]=colors[near]
        for j,a0 in enumerate(self.rings):
            radius=(136+15*j)*1.05;speed=(40,-25,16)[j]*math.pi/180
            for offset in (0,math.pi):
                a=a0+t*speed+offset;x=(SIDE/2+radius*np.cos(a)).astype(np.intp);y=(SIDE/2+radius*np.sin(a)).astype(np.intp)
                c=((90,182,255,255),(61,121,216,255),(180,212,255,255))[j]
                img[y,x]=c;img[y+1,x]=c
        a=self.tick_angles+t*math.pi/30;x=(SIDE/2+self.tick_rad*np.cos(a)).astype(np.intp);y=(SIDE/2+self.tick_rad*np.sin(a)).astype(np.intp)
        img[y,x]=(61,121,216,255)
        q=QImage(img.data,SIDE,SIDE,SIDE*4,QImage.Format.Format_RGBA8888)
        p.drawImage(280-SIDE//2,217-SIDE//2,q)
        p.setBrush(QColor(*theme.current["accent"]))
        for j in range(42):
            if self.active and self.bands:
                value=float(self.bands[min(len(self.bands)-1,int(j*len(self.bands)/42))])
                bh=2+36*max(0,min(1,value))
            else:bh=2+10*abs(math.sin(t*2+j*.28))
            p.drawRoundedRect(QRectF(46+j*11,440-bh/2,6,bh),2,2)
        p.restore()
        if t>2 and len(self.cost)<10000:self.cost.append((time.perf_counter()-now)*1000)

class QtUI:
    """Core adapter: voice, typed commands, chat, history, microphone, diagnostics.
    Advanced editor and onboarding are retained in the default classic interface.
    """
    def __init__(self,mics,mic,actions,name="",profile=None):
        self.mics=list(mics);self.mic=mic;self.act=actions;self.name=name;self.profile=dict(profile or {})
        self.off=False;self.busy=False;self.listening=False;self.listen_until=0.;self.bands=[0.]*24
        self.text="Загрузка…";self.state="load";self.dirty=False;self.missed_count=0;self.page="home"
        self.history=[];self.history_lock=threading.Lock();self.history_version=0
        self.history_write_lock=threading.Lock();self.history_pending=None;self.history_writer_token=None
        self._recent_chat=RecentChat(data_path("recent_chat.json"),restore=bool(name));self.chat_log=self._recent_chat.snapshot()
        self._typed_history=[];self._typed_cursor=None;self._typed_draft=""
        self.history_file=data_path("history.json")
        try:
            value=json.loads(self.history_file.read_text("utf8"))
            if isinstance(value,list):self.history=value[:200]
        except (OSError,ValueError):pass
        # The Quick ribbon retains the normal D3D11 preference, but explicit
        # Qt backend choices (including software) and no-render are honored.
        # PETAL and glass remain CPU QPainter; this is not a GPU proof.
        from .qt_render_policy import configure_quick_backend
        configure_quick_backend(os.environ,lambda:QQuickWindow.setGraphicsApi(QSGRendererInterface.GraphicsApi.Direct3D11))
        self.app=QApplication.instance() or QApplication([])
        self.app.aboutToQuit.connect(self._recent_chat.close)
        from .qt_chrome import Chrome,task_identity
        task_identity()
        self.dispatch=Dispatch();self.window=ResponsiveWindow();self.root=RootAdapter(self.app,self.window)
        from .task_cancel import install_escape
        self._escape_filter=install_escape(self.app,self.window,self.stop_home)
        self._application_icon=configure_window_icon(self.app,self.window)
        self._tray=None;self._shutting_down=False;self.steam_mode=os.environ.get("JARVIS_STEAM_MODE")=="1"
        self.window._close_handler=self._close_to_tray
        self._app_version=home_version_label()
        self.window.setWindowTitle("JARVIS / NEXUS "+(self._app_version or "· версия неизвестна"))
        self.window.setMinimumSize(640,400)
        screen=self.app.primaryScreen()
        available=screen.availableGeometry() if screen else None
        self.window.resize(min(1120,max(640,int(available.width()*.79))) if available else 1060,
                           min(720,max(400,int(available.height()*.84))) if available else 610)
        if available:self.window.move(available.center()-self.window.rect().center())
        self._layout_mode=None;self.page_layouts={};self.page_contents={};self._page_heading_labels={};self._section_codes=[];self._pre_mini_size=None
        self._pre_mini_geometry=None;self._pre_mini_maximized=False
        self.window.setFont(QFont("Segoe UI",10))
        from .appearance_choices import normalize_theme,normalize_mascot,MASCOT_PREFERENCE
        self.preview_theme=normalize_theme(voice.opt("qt_nexus_theme","b_light"),self.profile.get("theme","classic"))
        self.mascot_id=normalize_mascot(voice.opt(MASCOT_PREFERENCE,"sphere"))

        shell=GlassBackdrop();shell.setObjectName("glassShell");self.shell_backdrop=shell;self.window.setCentralWidget(shell)
        row=QVBoxLayout(shell);row.setContentsMargins(0,0,0,0);row.setSpacing(0)
        sidebar=QWidget();sidebar.setObjectName("sidebar");self.sidebar=sidebar
        row.addWidget(sidebar)
        nav=QHBoxLayout(sidebar);nav.setContentsMargins(20,24,16,20);nav.setSpacing(6);self.nav_layout=nav
        def label(text,role="secondary"):
            w=QLabel(text);w.setObjectName(role);return w
        def section(code,name,sub=None,role="card"):
            box=QWidget();box.setObjectName(role);box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
            layout=QVBoxLayout(box);layout.setContentsMargins(19,14,19,13);layout.setSpacing(6)
            bar=QHBoxLayout();heading=label(name,"panelTitle");heading.setWordWrap(True);bar.addWidget(heading,1)
            technical=label(code,"technical");bar.addWidget(technical);self._section_codes.append(technical)
            layout.addLayout(bar)
            if sub:
                subtitle=label(sub);subtitle.setWordWrap(True);layout.addWidget(subtitle)
            return box,layout
        brand_row=QHBoxLayout();brand_row.setSpacing(9)
        brand_icon=label("","brandMark");self.brand_icon=brand_icon;brand_icon.setAlignment(Qt.AlignmentFlag.AlignCenter);brand_row.addWidget(brand_icon)
        self.brand_name=label("JARVIS","brand")
        brand_row.addWidget(self.brand_name)
        nav.addLayout(brand_row)
        self._nav_flex_index=nav.count();nav.addStretch(1)
        nav_capsule=QWidget();nav_capsule.setObjectName("navCapsule");nav_capsule.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.nav_rows_layout=QVBoxLayout(nav_capsule);self.nav_rows_layout.setContentsMargins(3,3,3,3);self.nav_rows_layout.setSpacing(2)
        self.nav_capsule_layout=QHBoxLayout();self.nav_capsule_layout.setContentsMargins(0,0,0,0);self.nav_capsule_layout.setSpacing(3)
        self.nav_capsule_second_layout=QHBoxLayout();self.nav_capsule_second_layout.setContentsMargins(0,0,0,0);self.nav_capsule_second_layout.setSpacing(3)
        self.nav_rows_layout.addLayout(self.nav_capsule_layout);self.nav_rows_layout.addLayout(self.nav_capsule_second_layout);self._nav_double=False
        self._nav_capsule_index=nav.count();nav.addWidget(nav_capsule,0)
        self.chrome=Chrome(self,nav)
        self.nav_buttons={};self.nav_captions={}
        for k,caption in (("home","⌂   Главная"),("settings","⚙   Настройки"),("actions","◷   Планирование"),("workflows","◇   Сценарии"),("commands","+   \u041a\u043e\u043c\u0430\u043d\u0434\u044b"),("diagnostics","⊕   Диагностика"),("about","?   \u0421\u043f\u0440\u0430\u0432\u043a\u0430")):
            b=QPushButton(caption.split("   ")[-1]);b.setObjectName("nav");b.setCheckable(True);b.setChecked(k=="home");b.setMinimumHeight(46)
            b.setToolTip(caption.split("   ")[-1]);b.setAccessibleName(caption.split("   ")[-1])
            b.clicked.connect(lambda checked=False,page=k:self.go_page(page));self.nav_capsule_layout.addWidget(b);self.nav_buttons[k]=b;self.nav_captions[k]=caption
        self.stack=QStackedWidget();row.addWidget(self.stack,1)
        self.home=QWidget();self.home.setObjectName("conversationCanvas");host=QVBoxLayout(self.home);host.setContentsMargins(0,0,0,0);host.setSpacing(0)
        # One continuous conversation canvas, with an independent history rail.
        # The fixed header and composer stay reachable when either pane scrolls.
        self.home_header=QWidget();self.home_header.setObjectName("conversationHeader");host.addWidget(self.home_header)
        header=QHBoxLayout(self.home_header);header.setContentsMargins(16,4,16,4);header.setSpacing(7);self.header_layout=header
        self.history_toggle=QPushButton("История");self.history_toggle.setObjectName("pill");self.history_toggle.setMinimumSize(44,44);self.history_toggle.setCheckable(True)
        self.history_toggle.setAccessibleName("Показать историю запросов");self.history_toggle.setToolTip(self.history_toggle.accessibleName());self.history_toggle.toggled.connect(self._toggle_history_sidebar);header.addWidget(self.history_toggle)
        self.home_split=QHBoxLayout();self.home_split.setContentsMargins(0,0,0,0);self.home_split.setSpacing(0);host.addLayout(self.home_split,1)
        self.history_scroll=QScrollArea();self.history_scroll.setObjectName("conversationHistoryScroll");self.history_scroll.setWidgetResizable(True);self.history_scroll.setFrameShape(QFrame.Shape.NoFrame);self.history_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);self.history_scroll.viewport().setAutoFillBackground(False)
        self.history_sidebar=QWidget();self.history_sidebar.setObjectName("conversationSidebar");self.history_sidebar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.history_sidebar.setMinimumHeight(340);self.history_sidebar.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Expanding)
        self.history_sidebar_layout=QVBoxLayout(self.history_sidebar);self.history_sidebar_layout.setContentsMargins(15,10,15,12);self.history_sidebar_layout.setSpacing(8)
        self.sidebar_history_area=QWidget();self.sidebar_history_area.setObjectName("conversationHistory");self.sidebar_history_layout=QVBoxLayout(self.sidebar_history_area);self.sidebar_history_layout.setContentsMargins(0,0,0,0);self.sidebar_history_layout.setSpacing(6)
        self.history_sidebar_view=RequestHistorySidebar(copy_callback=lambda text:self.app.clipboard().setText(text));self.sidebar_history_layout.addWidget(self.history_sidebar_view,1)
        self.history_sidebar_layout.addWidget(self.sidebar_history_area,1)
        self.sidebar_profile_area=QWidget();self.sidebar_profile_area.setObjectName("conversationProfile");self.sidebar_profile_layout=QVBoxLayout(self.sidebar_profile_area);self.sidebar_profile_layout.setContentsMargins(0,0,0,0);self.sidebar_profile_layout.setSpacing(5)
        self.sidebar_profile=SidebarProfile(self.sidebar_profile_area,name=self.name,open_profile=self._open_sidebar_profile,invite=self._show_invite_draft);self.sidebar_profile_layout.addWidget(self.sidebar_profile)
        self.history_sidebar_layout.addWidget(self.sidebar_profile_area,0);self.history_scroll.setWidget(self.history_sidebar);self.home_split.addWidget(self.history_scroll,0)
        self._history_wide_open=True;self._history_compact_open=False;self._history_compact=None
        self.home_scroll=QScrollArea();self.home_scroll.setObjectName("glassHomeScroll");self.home_scroll.setWidgetResizable(True);self.home_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.home_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);self.home_scroll.viewport().setAutoFillBackground(False);self.home_split.addWidget(self.home_scroll,1)
        self._ambient_sheen_enabled=read_opt_in(voice.opt)
        self.dashboard=AmbientDashboard();self.dashboard.setObjectName("glassDashboard");self.dashboard.set_shared_backdrop(True);self.dashboard.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Expanding);self.home_scroll.setWidget(self.dashboard)
        home=QVBoxLayout(self.dashboard);home.setContentsMargins(18,8,18,8);home.setSpacing(6);self.home_layout=home
        self.header_title=label("Главная","title")
        header.addWidget(self.header_title,1)
        self.header_local_hint=label("Локальный режим","statusPill")
        header.addWidget(self.header_local_hint)
        control_row=QHBoxLayout()
        header.addLayout(control_row)
        self.off_button=QPushButton("Выключить микрофон");self.off_button.setObjectName("micControl");self.off_button.setMinimumHeight(44)
        self.off_button.clicked.connect(self.toggle_off);control_row.addWidget(self.off_button)
        exit_button=QPushButton("Выход");self.exit_control=exit_button;exit_button.setObjectName("powerControl");exit_button.setMinimumHeight(44)
        exit_button.clicked.connect(self.quit);control_row.addWidget(exit_button)
        # One centered persona and its compact recent conversation, rather
        # than competing left/center/right cards.
        body=QVBoxLayout();home.addLayout(body,1);self.body_layout=body
        rail=QVBoxLayout();self.rail=rail
        assistant=QWidget();assistant.setObjectName("conversationHero");assistant.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,False)
        assistant_layout=QVBoxLayout(assistant);assistant_layout.setContentsMargins(12,8,12,8);assistant_layout.setSpacing(4)
        assistant.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Fixed)
        body.addWidget(assistant,0,Qt.AlignmentFlag.AlignHCenter);self.assistant_card=assistant
        self.glass_orb=GlassOrb();self.glass_orb.set_mascot(self.mascot_id);self.glass_orb.setObjectName("glassOrb")
        self.glass_orb.setAccessibleName("\u0423\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0435 \u043c\u0438\u043a\u0440\u043e\u0444\u043e\u043d\u043e\u043c");self.glass_orb.clicked.connect(self.toggle_off)
        self.glass_orb.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        orb_row=QGridLayout();orb_row.setContentsMargins(0,0,0,0);orb_row.addWidget(self.glass_orb,0,0);assistant_layout.addLayout(orb_row)
        from .qt_minimal_core import MascotIdlePolicy
        from .qt_seasonal_snow import SeasonalSnow,WinterCalendar
        self._mascot_idle=MascotIdlePolicy(clock=time.monotonic)
        self._mascot_calendar=WinterCalendar(clock=time.monotonic)
        self._seasonal_snow=SeasonalSnow(self.glass_orb,clock=time.monotonic)
        self.persona_name=label(identity.HOME_LABEL,"heroTitle");self.persona_name.setStyleSheet("font-size:24px;font-weight:700;");self.persona_name.setAlignment(Qt.AlignmentFlag.AlignCenter);assistant_layout.addWidget(self.persona_name,0,Qt.AlignmentFlag.AlignHCenter)
        version=self._app_version;self.persona_version=label(("v"+version) if version else "Версия неизвестна","secondary");self.persona_version.setAccessibleName(("Версия "+version) if version else "Версия неизвестна");self.persona_version.setStyleSheet("font-size:12px;");orb_row.addWidget(self.persona_version,0,0,Qt.AlignmentFlag.AlignTop|Qt.AlignmentFlag.AlignRight)
        self.recognition_label=label("Ожидает","signal");self.recognition_label.setAlignment(Qt.AlignmentFlag.AlignCenter);assistant_layout.addWidget(self.recognition_label,0,Qt.AlignmentFlag.AlignHCenter)
        self.hero_title=label("\u0427\u0435\u043c \u043c\u043e\u0433\u0443 \u043f\u043e\u043c\u043e\u0447\u044c?","heroTitle");self.hero_title.setAlignment(Qt.AlignmentFlag.AlignCenter);self.hero_title.setWordWrap(True)
        self.hero_caption_layout=QBoxLayout(QBoxLayout.Direction.TopToBottom);self.hero_caption_layout.setContentsMargins(0,0,0,0);self.hero_caption_layout.setSpacing(2);self.hero_caption_layout.addWidget(self.hero_title)
        self.hero_hint=label("\u041d\u0430\u0436\u043c\u0438\u0442\u0435 \u043d\u0430 \u0437\u043d\u0430\u043a, \u0447\u0442\u043e\u0431\u044b \u0432\u043a\u043b\u044e\u0447\u0438\u0442\u044c / \u0432\u044b\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u043c\u0438\u043a\u0440\u043e\u0444\u043e\u043d","heroHint");self.hero_hint.setAlignment(Qt.AlignmentFlag.AlignCenter);self.hero_hint.setWordWrap(True)
        self.hero_hint.setToolTip(self.hero_hint.text());self.hero_hint.setText("Нажмите на знак — переключить микрофон")
        self.hero_caption_layout.addWidget(self.hero_hint);assistant_layout.addLayout(self.hero_caption_layout)
        self.render_timer=QTimer();self.render_timer.setTimerType(Qt.TimerType.PreciseTimer);self.render_timer.setInterval(16)
        self.frame_times=[];self.last_frame=None;self.render_start=0.
        self.orb=None;self.quick=None;self.container=None
        if os.environ.get("JARVIS_QT_NO_RENDER")!="1":
            self.quick=QQuickWindow();self.quick.setColor(QColor("#0b1b2b"))
            self.orb=GraphiteOrb(self.quick.contentItem())
            self.quick.widthChanged.connect(lambda:self.orb.setWidth(self.quick.width()))
            self.quick.heightChanged.connect(lambda:self.orb.setHeight(self.quick.height()))
            self.quick.frameSwapped.connect(self.frame_swapped,Qt.ConnectionType.DirectConnection)
            self.container=QWidget.createWindowContainer(self.quick)
            self.container.setMinimumSize(100,24);self.container.setMaximumHeight(38);assistant_layout.addWidget(self.container)
        self.render_timer.timeout.connect(self.animate)
        self.status_label=label("Загрузка:","status");self.status_label.setWordWrap(True);self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter);self.status_label.setMaximumWidth(300)
        self.hero_caption_layout.insertWidget(0,self.status_label)
        self.hero_title.hide()  # name/state are now the primary visible hierarchy
        self.loading_bar=QProgressBar();self.loading_bar.setObjectName("microProgress");self.loading_bar.setTextVisible(False);self.loading_bar.setFixedHeight(4)
        assistant_layout.addWidget(self.loading_bar)
        self.monitor=MonitorPanel()
        self._monitor_expanded=False
        self.system_toggle=QPushButton("\u0421\u0438\u0441\u0442\u0435\u043c\u0430");self.system_toggle.setObjectName("pill")
        self.system_toggle.setMinimumHeight(44);self.system_toggle.setCheckable(True)
        self.system_toggle.setAccessibleName("\u041f\u043e\u043a\u0430\u0437\u0430\u0442\u0435\u043b\u0438 \u0441\u0438\u0441\u0442\u0435\u043c\u044b")
        self.system_toggle.toggled.connect(self._toggle_compact_monitor)
        self.system_toggle.setMaximumWidth(160);header.insertWidget(2,self.system_toggle);self._monitor_toggle_in_header=True
        rail.addWidget(self.monitor,0,Qt.AlignmentFlag.AlignHCenter)

        monitor_layout=self.monitor.layout()
        monitor_layout.itemAt(0).widget().hide()
        monitor_layout.itemAt(1).layout().itemAt(0).widget().setText("Система")
        monitor_layout.itemAt(2).widget().hide()
        chat_card=QWidget();chat_card.setObjectName("conversationChat");chat_layout=QVBoxLayout(chat_card);chat_layout.setContentsMargins(8,0,8,0);chat_layout.setSpacing(2)
        chat_card.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Expanding)
        body.addWidget(chat_card,1,Qt.AlignmentFlag.AlignHCenter);self.chat_card=chat_card
        body.addLayout(rail,0)
        self._monitor_side=False
        self.copy_latest_button=CopyLatestButton();self.copy_latest_button.clicked.connect(self.copy_latest);self.copy_latest_button.hide()
        self._copy_shortcut=QShortcut(QKeySequence("Ctrl+Shift+C"),self.window);self._copy_shortcut.activated.connect(self.copy_latest)
        self.refresh_assistant_name()
        self.chat=RoundedChat(display_limit=4,compact=True,assistant_name=identity.HOME_LABEL,continuous=True,transcript=True);self.chat.setPlaceholderText("Здесь будут последние четыре сообщения.")
        self.chat.setAccessibleName("Последние четыре сообщения диалога");self.chat.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding);self.chat.setMinimumHeight(176);chat_layout.addWidget(self.chat,1)
        self.chat.bind_latest_copy(self.copy_latest_button);self.chat.set_messages(self.chat_log)
        # A fixed command dock remains reachable even when the dashboard scrolls.
        dock=QWidget();dock.setObjectName("commandDock");dock.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        host.addWidget(dock);command_row=QHBoxLayout(dock);command_row.setContentsMargins(25,8,25,9);command_row.setSpacing(9);self.command_dock_layout=command_row
        self.command_input=QLineEdit();self.command_input.setObjectName("homeCommand");self.command_input.setAccessibleName("Команда");self.command_input.setToolTip("\u0045nter: \u043e\u0442\u043f\u0440\u0430\u0432\u0438\u0442\u044c. \u041a\u043b\u0430\u0432\u0438\u0448\u0438 \u0432\u0432\u0435\u0440\u0445/\u0432\u043d\u0438\u0437: \u0438\u0441\u0442\u043e\u0440\u0438\u044f");self.command_input.setPlaceholderText("Введите команду…");self.command_input.setMinimumHeight(44)
        self._previous_command=QShortcut(QKeySequence("Up"),self.command_input)
        self._next_command=QShortcut(QKeySequence("Down"),self.command_input)
        for shortcut in (self._previous_command,self._next_command):shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        self._previous_command.activated.connect(lambda:self.recall_command(-1))
        self._next_command.activated.connect(lambda:self.recall_command(1))
        self.command_input.textEdited.connect(self._typed_edited)
        self.mic_dock=QPushButton("");self.mic_dock.setObjectName("micDock");self.mic_dock.setFixedSize(44,44)
        self.mic_dock.setAccessibleName(self.glass_orb.accessibleName());self.mic_dock.clicked.connect(self.toggle_off);command_row.addWidget(self.mic_dock)
        self._sync_orb_cue("idle")
        composer=QWidget();self.composer=composer;composer.setObjectName("composerCapsule");composer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        composer_row=QHBoxLayout(composer);composer_row.setContentsMargins(3,3,3,3);composer_row.setSpacing(4)
        composer_row.addWidget(self.command_input,1)
        send=QPushButton("");self.send_button=send;send.setObjectName("accent");send.setFixedSize(44,44)
        send.clicked.connect(self.send);self.command_input.returnPressed.connect(self.send);composer_row.addWidget(send)
        command_row.addWidget(composer,1)
        stop=QPushButton("Стоп");stop.setMinimumHeight(44);stop.clicked.connect(self.stop_home);command_row.addWidget(stop)
        self.stack.addWidget(self.home)
        # Only the home page is constructed at startup. Heavy pages are created
        # on first navigation, preventing hidden widget layout and disk queries
        # from competing with live rendering and speech startup.
        self._pages={0:self.home}
        for n in range(1,8):
            stub=QWidget();self.stack.addWidget(stub);self._pages[n]=stub
        self._ready_pages={0}
        self.settings_extra=self.event_panel=self.workflow_page=self.custom_command_page=None
        self._onboarding_widget=None;self._onboarding_warning=""
        self.history_view=self.history_summary=self.diagnostic_panel=self.stats_panel=None
        self.schedule_panel=None;self.rules_panel=None;self.action_stack=None;self._action_tab=0
        from .qt_home_design import HomeDesign
        self.design=HomeDesign(self)
        from .qt_native_home import NativeHome
        self.native_home=NativeHome(self,orb_row)
        from .qt_window_guide import WindowGuide
        self.window_guide=WindowGuide(self)
        from .qt_assistant import SmartDialog
        self.local_dialog=SmartDialog(self)
        shell.setAttribute(Qt.WA_OpaquePaintEvent,False)
        self.apply_palette()
        self.window.resized.connect(self.adapt_layout)
        self.window.resized.connect(self.native_home.arrange)
        self.window.visibility_changed.connect(self._sync_render_timer)
        self.adapt_layout(self.window.width(),self.window.height())
        from .qt_glass_interaction import GlassInteractionController,reference_page_primary
        self.glass_interactions=GlassInteractionController(self.window,
            quality_getter=lambda:getattr(self,"_render_quality","auto"),
            enabled_getter=lambda:not self._shutting_down and not getattr(self,"_interaction_reduced_motion",True),
            primary_getter=lambda:reference_page_primary(self.stack.currentWidget())
                if self.page in ("settings","actions","commands","diagnostics","about") else None)
        self.native_home.arrange()
        from .qt_reply_feedback import ReplyFeedback
        self._reply_feedback=ReplyFeedback(self)
        self.window.visibility_changed.connect(self._reply_feedback.visibility_changed)
        self.window.resized.connect(lambda *_:self._reply_feedback.clear())
        self.window.show()
        self._install_tray()
        self.render_start=time.perf_counter()
        self._sync_render_timer()
        if needs_onboarding(self.name,self.profile) and os.environ.get("JARVIS_QT_NO_RENDER")!="1" and os.environ.get("JARVIS_QT_SMOKE")!="1":
            QTimer.singleShot(0,self.start_onboarding)
        # Only explicit isolated smoke-harness environment activates timed shutdown.
        seconds=os.environ.get("JARVIS_QT_SMOKE_SECONDS","")
        if seconds.isdigit() and os.environ.get("JARVIS_QT_SMOKE")=="1":
            if int(seconds)>=15:
                if os.environ.get("JARVIS_QT_SMOKE_RESPONSIVE")=="1":QTimer.singleShot(5000,self.smoke_responsive)
                if os.environ.get("JARVIS_QT_SMOKE_WORKAREA")=="1":QTimer.singleShot(5000,self.smoke_workarea)
                if os.environ.get("JARVIS_QT_SMOKE_TYPED")=="1" and os.environ.get("JARVIS_SMOKE_SILENT")=="1":
                    QTimer.singleShot(9000 if os.environ.get("JARVIS_QT_SMOKE_RESPONSIVE")=="1" else 5500,self.smoke_typed_command)
                QTimer.singleShot(3000,lambda:setattr(self,"smoke_active",True))
                QTimer.singleShot((int(seconds)-9)*1000,lambda:setattr(self,"smoke_active",False))
                QTimer.singleShot((int(seconds)-8)*1000,self.smoke_capture)
            if int(seconds)>=12:QTimer.singleShot((int(seconds)-5)*1000,self.smoke_workflow)
            QTimer.singleShot(int(seconds)*1000,self.smoke_finish)
    def adapt_layout(self,width,height):
        if not hasattr(self,"home_layout"):return
        compact=width<1320
        narrow=width<880
        short=height<650
        spacious=height>=850
        micro=width<560
        mode=(compact,micro,narrow,short,spacious)
        history_changed=self._adapt_history_sidebar(width)
        self._adapt_page_headings(width,height)
        self._resize_centered_home(width,height,tight=(narrow or short))
        if mode==self._layout_mode:
            self.design.resize(width,height)
            self._adapt_action_tabs(width)
            if history_changed:self._sync_render_timer()
            return
        self._layout_mode=mode
        tight=narrow or short
        edge=6 if width<390 else (12 if tight else 24)
        gap=8 if tight or compact else 16
        self.nav_layout.setContentsMargins(edge,2 if tight else 3,edge,2 if tight else 3)
        self.nav_layout.setSpacing(4 if compact else 8)
        self.nav_capsule_layout.setSpacing(0 if width<390 else 2 if compact else 4)
        self.nav_capsule_second_layout.setSpacing(0 if width<390 else 2 if compact else 4)
        self._reflow_nav_buttons(micro)
        self.nav_layout.setStretch(self._nav_flex_index,1 if compact else 0);self.nav_layout.setStretch(self._nav_capsule_index,0 if compact else 1)
        # The full action remains in the accessible name and tooltip; a short
        # visible caption fits the smallest clamped work areas.
        mic_caption="Включить микрофон" if self.off else "Выключить микрофон"
        self.off_button.setAccessibleName(mic_caption);self.off_button.setToolTip(mic_caption)
        self.off_button.setText(("Вкл. микрофон" if self.off else "Выкл. микрофон") if micro else mic_caption)
        self.brand_name.setVisible(not narrow)
        self.brand_icon.setVisible(width>=390)
        self.nav_layout.setSpacing(0 if width<390 else (4 if compact else 8))
        for key,button in self.nav_buttons.items():
            title=self.nav_captions[key].split("   ",1)[1]
            apply_nav_icon(button,key,title,compact)
            button.setStyleSheet("")
            button.setSizePolicy(QSizePolicy.Policy.Fixed if compact else QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
            button.setMinimumWidth(44 if compact else 0)
            button.setMaximumWidth(44 if compact else 16777215)
            button.setMinimumHeight(44)
            button.setProperty("compact",compact)
            button.style().unpolish(button);button.style().polish(button)
        self.home_layout.setContentsMargins(12 if tight else 18,4,12 if tight else 18,5)
        self.header_layout.setContentsMargins(8 if micro else edge,3,8 if micro else edge,3)
        self.header_title.setVisible(not micro)
        for layout in (self.home_layout,self.body_layout,self.rail):layout.setSpacing(6 if tight else 8)
        self.hero_title.hide()
        for control in (self.history_toggle,self.system_toggle,self.off_button,self.status_label,self.exit_control):
            control.setFixedHeight(36)
            control.setStyleSheet("border-radius:16px;font-size:12px;")
        self.status_label.setMaximumWidth(100 if micro else (140 if tight else 300))
        self.hero_title.setStyleSheet("font-size:16px;font-weight:600;" if tight or compact else "font-size:19px;font-weight:600;")
        self.persona_name.setStyleSheet("font-size:20px;font-weight:700;" if tight else "font-size:24px;font-weight:700;")
        self.refresh_assistant_name()
        if self.container:
            self.container.setVisible(not short);self.container.setMaximumHeight(28 if not spacious else 38)
        if self._monitor_toggle_in_header==micro:
            if micro:
                self.header_layout.removeWidget(self.system_toggle);self.rail.insertWidget(0,self.system_toggle,0,Qt.AlignmentFlag.AlignHCenter)
            else:
                self.rail.removeWidget(self.system_toggle);self.header_layout.insertWidget(2,self.system_toggle)
            self._monitor_toggle_in_header=not micro
        self.header_local_hint.setVisible(not narrow)
        self.header_title.setStyleSheet("font-size:19px;font-weight:600;" if tight else "font-size:22px;font-weight:600;")
        for widget in self._section_codes:widget.hide()

        self.chat_card.layout().setContentsMargins(5 if tight else 8,0,5 if tight else 8,0);self.chat_card.layout().setSpacing(1)
        self.assistant_card.layout().setContentsMargins(12,2,12,2)
        self.assistant_card.layout().setSpacing(1)
        self.status_label.setStyleSheet("font-size:13px;font-weight:600;" if tight else "font-size:15px;font-weight:600;")
        self.recognition_label.setStyleSheet("font-size:12px;font-weight:600;" if tight else "font-size:14px;font-weight:600;")
        self.system_toggle.setVisible(True)
        self.monitor.setVisible(self._monitor_expanded)
        self.monitor.setMinimumWidth(0);self.monitor.setMaximumHeight(168 if short else 216)
        self.monitor.layout().setContentsMargins(gap,gap,gap,gap);self.monitor.layout().setSpacing(5)
        for metric in (self.monitor.cpu,self.monitor.ram,self.monitor.gpu):
            metric.layout().setContentsMargins(12,3,12,3);metric.setMaximumHeight(48 if short else 54);metric.layout().setSpacing(2)
            metric.percent.setStyleSheet("font-size:14px;font-weight:600;");metric.chart.setMaximumHeight(24)
            metric.detail.setVisible(spacious);metric.chart.setVisible(not short);metric.percent.setFont(QFont("Segoe UI",12,QFont.Weight.DemiBold))
        for layout in self.page_layouts.values():layout.setContentsMargins(edge,6 if tight else 10,edge,gap)
        self._adapt_profile_grid(width)
        self._adapt_action_tabs(width)
        self.design.resize(width,height)
        self.dashboard.updateGeometry()
        self._sync_render_timer()
    def _resize_centered_home(self,width,height,tight):
        # Reserve a little vertical-scrollbar room so centered cards never
        # force horizontal overflow, even in the minimum work-area mode.
        pane_width=width-(self.history_scroll.width() if not self._history_compact and self._history_wide_open else 0)
        available=max(220,pane_width-2*(12 if tight else 18)-12)
        panel_width=min(920,available)
        left=width-pane_width
        inset=max(8,(pane_width-panel_width)//2)
        self.command_dock_layout.setContentsMargins(left+inset,6,inset,8)
        self.assistant_card.setFixedWidth(panel_width);self.chat_card.setFixedWidth(min(716 if getattr(self.chat,"_transcript",False) else 760,panel_width));self.monitor.setFixedWidth(panel_width)
        horizontal=pane_width>=540
        self.hero_caption_layout.setDirection(QBoxLayout.Direction.LeftToRight if horizontal else QBoxLayout.Direction.TopToBottom)
        self.hero_caption_layout.setSpacing(14 if horizontal else 2)
        self.hero_caption_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter if horizontal else Qt.AlignmentFlag(0))
        for label_widget in (self.hero_title,self.hero_hint):
            label_widget.setWordWrap(not horizontal)
            label_widget.setSizePolicy(QSizePolicy.Policy.Maximum if horizontal else QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Maximum)
        orb_height=max(82,min(195,round(height*(.245 if height>=650 else .17))))
        # The real voice ribbon occupies 28px while no-render fixtures omit
        # it. Reserve its space in ordinary 720px desktop work areas without
        # allowing a short fourth recent message to slip below the fold.
        if self.container is not None and 650<=height<850:orb_height=max(82,orb_height-22)
        reduced = height < (540 if width < 440 else 480)
        self.hero_hint.setVisible(not reduced)
        self.persona_name.setVisible(not reduced)
        self.glass_orb.setVisible(not reduced or height >= 430)
        self.persona_version.setVisible(not reduced)
        self.assistant_card.layout().setContentsMargins(12, 0 if reduced else 8, 12, 0 if reduced else 8)
        prompt = "Команда…" if width < 440 else "Введите команду…"
        dialog = getattr(self,"local_dialog",None)
        self.command_input.setPlaceholderText(dialog.placeholder(prompt) if dialog else prompt)
        self.glass_orb.setFixedHeight(orb_height)
        # The continuous chat computes its own minimum from actual rows.
        self.chat._reflow()
        if reduced:
            QTimer.singleShot(0, self._show_recent_reply)

    def _show_recent_reply(self):
        # A queued singleShot can outlive the window during teardown.
        widgets=(getattr(self,"window",None),getattr(self,"home_scroll",None),getattr(self,"chat",None),getattr(self,"dashboard",None))
        if getattr(self,"_shutting_down",False) or any(w is None or not isValid(w) for w in widgets):return
        if self.window.height() < (540 if self.window.width() < 440 else 480) and not self.home_scroll.isHidden() and self.chat_log:
            bottom = self.chat.mapTo(self.dashboard, self.chat.rect().bottomLeft()).y()
            self.home_scroll.ensureVisible(0, bottom, 0, 4)

    def _adapt_history_sidebar(self,width):
        compact=width<980
        changed=compact!=self._history_compact
        self._history_compact=compact
        sidebar_width=width if compact else min(270,max(220,round(width*.205)))
        self.history_scroll.setFixedWidth(sidebar_width)
        expanded=self._history_compact_open if compact else self._history_wide_open
        self.history_scroll.setVisible(expanded)
        self.home_scroll.setVisible(not (compact and expanded))
        self.history_toggle.blockSignals(True);self.history_toggle.setChecked(expanded);self.history_toggle.blockSignals(False)
        self.history_toggle.setText("Диалог" if compact and expanded else "История")
        label="Скрыть историю запросов" if expanded else "Показать историю запросов"
        self.history_toggle.setAccessibleName(label);self.history_toggle.setToolTip(label)
        getattr(self,"_refresh_request_sidebar",lambda:None)()
        return changed

    def _toggle_history_sidebar(self,expanded):
        if self._history_compact:self._history_compact_open=bool(expanded)
        else:self._history_wide_open=bool(expanded)
        self._adapt_history_sidebar(self.window.width())
        self._resize_centered_home(self.window.width(),self.window.height(),self.window.width()<880 or self.window.height()<650)
        self._sync_render_timer()

    def _reflow_nav_buttons(self,double):
        # Very small logical work areas can overlap fixed 44px targets when
        # an eight-icon row is squeezed by Windows high DPI. Keep the same
        # native buttons, parents and signal wiring; fit two four-icon rows.
        if self._nav_double==double:return
        self._nav_double=double
        for i,button in enumerate(self.nav_buttons.values()):
            self.nav_capsule_layout.removeWidget(button);self.nav_capsule_second_layout.removeWidget(button)
            row=self.nav_capsule_second_layout if double and i>=4 else self.nav_capsule_layout
            row.addWidget(button)

    def _adapt_profile_grid(self,width):
        if not hasattr(self,"profile_grid"):return
        cols=2 if width>=760 else 1
        if cols==self._profile_cols:return
        self._profile_cols=cols
        for widget in self.profile_fields:self.profile_grid.removeWidget(widget)
        for i,widget in enumerate(self.profile_fields):self.profile_grid.addWidget(widget,i//cols,i%cols)
        self.profile_grid.setColumnStretch(0,1);self.profile_grid.setColumnStretch(1,1 if cols==2 else 0)
    def _toggle_compact_monitor(self,expanded):
        self._monitor_expanded=bool(expanded)
        apply_system_icon(self.system_toggle,bool(expanded))
        if self.system_toggle.isVisible():
            self.monitor.setVisible(bool(expanded));self.dashboard.updateGeometry()
            if expanded:QTimer.singleShot(0,lambda:self.home_scroll.ensureWidgetVisible(self.monitor))
    def ensure_page(self,index):
        if index==6:index=5 # reserved legacy statistics index; do not create the removed page
        if index in self._ready_pages:return
        from .qt_panels import SettingsExtras,ReportPanel,AboutPanel
        if index==1:
            settings=QWidget();settings.setObjectName("settingsRoot");sl=QVBoxLayout(settings);sl.setContentsMargins(0,0,0,0);sl.setSpacing(12)
            profile_card=QWidget();profile_card.setObjectName("card");profile_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
            profile_layout=QVBoxLayout(profile_card);profile_layout.setContentsMargins(16,14,16,16);profile_layout.setSpacing(10)
            title=QLabel("\u041f\u0440\u043e\u0444\u0438\u043b\u044c");title.setObjectName("sectionTitle");profile_layout.addWidget(title)
            hint=QLabel("\u0418\u043c\u044f, \u043a\u043e\u0442\u043e\u0440\u044b\u043c JARVIS \u043a \u0432\u0430\u043c \u043e\u0431\u0440\u0430\u0449\u0430\u0435\u0442\u0441\u044f, \u0438 \u0432\u0445\u043e\u0434\u043d\u043e\u0435 \u0443\u0441\u0442\u0440\u043e\u0439\u0441\u0442\u0432\u043e.");hint.setObjectName("secondary");hint.setWordWrap(True);profile_layout.addWidget(hint)
            self.profile_grid=QGridLayout();self.profile_grid.setContentsMargins(0,0,0,0);self.profile_grid.setHorizontalSpacing(14);self.profile_grid.setVerticalSpacing(9);profile_layout.addLayout(self.profile_grid)
            def profile_field(caption,field,button):
                wrap=QWidget();wrap.setObjectName("profileField");wrap.setMinimumWidth(0)
                col=QVBoxLayout(wrap);col.setContentsMargins(0,0,0,0);col.setSpacing(5)
                lbl=QLabel(caption);lbl.setObjectName("secondary");col.addWidget(lbl)
                row=QHBoxLayout();row.setSpacing(7);row.addWidget(field,1);row.addWidget(button)
                col.addLayout(row);return wrap
            self.name_input=QLineEdit(self.name);self.name_input.setMinimumHeight(44);self.name_input.setAccessibleName("\u0418\u043c\u044f")
            save=QPushButton("\u0421\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c");save.setObjectName("pill");save.setMinimumHeight(44);save.clicked.connect(self.rename)
            self.mic_box=QComboBox();self.mic_box.setMinimumHeight(44);self.mic_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon);self.mic_box.setMinimumContentsLength(8);self.mic_box.setPlaceholderText("\u041c\u0438\u043a\u0440\u043e\u0444\u043e\u043d\u044b \u043d\u0435 \u043d\u0430\u0439\u0434\u0435\u043d\u044b");self.mic_box.addItems(self.mics);self.mic_box.setCurrentText(str(self.mic or ""));self.mic_box.currentTextChanged.connect(self.change_mic);self.mic_box.setAccessibleName("\u041c\u0438\u043a\u0440\u043e\u0444\u043e\u043d")
            diag=QPushButton("\u041f\u0440\u043e\u0432\u0435\u0440\u0438\u0442\u044c");diag.setObjectName("pill");diag.setMinimumHeight(44);diag.setAccessibleName("\u0414\u0438\u0430\u0433\u043d\u043e\u0441\u0442\u0438\u043a\u0430 \u043c\u0438\u043a\u0440\u043e\u0444\u043e\u043d\u0430");diag.clicked.connect(lambda:self.act.get("on_diag",lambda:None)())
            self.profile_fields=(profile_field("\u0418\u043c\u044f",self.name_input,save),profile_field("\u041c\u0438\u043a\u0440\u043e\u0444\u043e\u043d",self.mic_box,diag))
            self._profile_cols=None;self._adapt_profile_grid(self.window.width());sl.addWidget(profile_card)
            self.settings_extra=SettingsExtras(self);self.settings_extra.onboarding=needs_onboarding(self.name,self.profile);sl.addWidget(self.settings_extra)
            self.settings_extra.install_navigation(profile_card,sl)
            if self.settings_extra.onboarding:
                legacy_hint=QLabel("Завершите настройку: имя, деятельность и тема. Голос JARVIS уже выбран.");sl.addWidget(legacy_hint)
                finish=QPushButton("Завершить регистрацию");finish.clicked.connect(self.complete_onboarding);sl.addWidget(finish);self._legacy_finish_widgets=(legacy_hint,finish)
            sl.addStretch();page=settings
        elif index==2:
            from .qt_schedule import SchedulePanel
            from .qt_event_rules import EventRulesPanel
            page=QWidget();page.setObjectName("chatCanvas");outer=QVBoxLayout(page);outer.setContentsMargins(0,0,0,0);outer.setSpacing(10)
            self.action_tabs_host=QWidget();self.action_tabs_host.setObjectName("segmentCapsule");self.action_tabs_host.setMaximumWidth(440)
            tabs=QHBoxLayout(self.action_tabs_host);tabs.setContentsMargins(3,3,3,3);tabs.setSpacing(3);self.action_tab_layout=tabs
            self.action_tabs=[]
            for tab_index,caption in enumerate(("Напоминания","Правила","Будильники")):
                tab=QPushButton(caption);tab.setAccessibleName(caption);tab.setCheckable(True);tab.setMinimumHeight(44)
                tab.setObjectName("accent" if tab_index==0 else "pill");tab.setProperty("segment",True);tab.setProperty("referenceIcon",("clock","rule","alarm")[tab_index]);tab.setChecked(tab_index==0)
                tab.clicked.connect(lambda _checked=False,k=tab_index:self._switch_action_tab(k));tabs.addWidget(tab,1);self.action_tabs.append(tab)
            self.action_tabs_host.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Fixed)
            self.action_tabs_host.setMinimumHeight(50)
            from .qt_sections import ReferenceToolbar
            self.planning_title=QLabel("\u041f\u043b\u0430\u043d\u0438\u0440\u043e\u0432\u0430\u043d\u0438\u0435");self.planning_title.setObjectName("sectionTitle");self.planning_title.setStyleSheet("font-size:16px;font-weight:700;")
            outer.addWidget(self.planning_title)
            self.planning_actions=QWidget();self.planning_actions.setObjectName("segmentCapsule")
            self.planning_action_layout=QHBoxLayout(self.planning_actions);self.planning_action_layout.setContentsMargins(3,3,3,3);self.planning_action_layout.setSpacing(4)
            self.planning_toolbar_host=ReferenceToolbar(self.action_tabs_host,self.planning_actions)
            self.planning_toolbar=self.planning_toolbar_host.row;outer.addWidget(self.planning_toolbar_host)
            self.action_stack=CurrentPageStack();self.action_stack.setObjectName("chatCanvas");outer.addWidget(self.action_stack,1)
            self.schedule_panel=SchedulePanel(list_reminders=self.act.get("on_list_reminders"),alarm_snapshot=self.act.get("on_alarm_snapshot"),
                cancel_reminder_exact=self.act.get("on_cancel_reminder"),cancel_alarm_pending=self.act.get("on_cancel_alarm"),
                add_reminder_ui=self.act.get("on_add_reminder"),add_alarm_ui=self.act.get("on_add_alarm"))
            # The two planning tabs share one schedule controller, snapshot, and
            # set of actual controls. Move the single view between tab hosts.
            self.reminders_host=QWidget();self.alarms_host=QWidget()
            for host in (self.reminders_host,self.alarms_host):
                host.setObjectName("chatCanvas");host.setMinimumWidth(0)
                host.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Expanding)
                host_layout=QVBoxLayout(host);host_layout.setContentsMargins(0,0,0,0);host_layout.setSpacing(0)
            self.reminders_host.layout().addWidget(self.schedule_panel)
            self.schedule_panel.select_section("reminders")
            self.action_stack.addWidget(self.reminders_host)
            self.rules_panel=EventRulesPanel(list_rules=self.act.get("on_list_rules"),set_enabled_exact=self.act.get("on_set_rule_enabled"),
                delete_exact=self.act.get("on_delete_rule"),add_rule=self.act.get("on_add_rule"))
            self.action_stack.addWidget(self.rules_panel)
            self.action_stack.addWidget(self.alarms_host)
            self.schedule_panel.enable_reference_view();self.rules_panel.enable_reference_view()
            for button in (self.schedule_panel.refresh_button,self.schedule_panel.add_reminder_button,self.schedule_panel.add_alarm_button,
                           self.rules_panel.refresh_button,self.rules_panel.new_button):
                self.planning_action_layout.addWidget(button)
            for button in (self.schedule_panel.add_reminder_button,self.schedule_panel.add_alarm_button,self.rules_panel.new_button):
                button.setProperty("referencePrimary",True);button.setProperty("referenceIcon","plus")
            for button in (self.schedule_panel.refresh_button,self.rules_panel.refresh_button):button.setProperty("referenceIcon","refresh")
            self.planning_toolbar_host.sync_reference_palette(True)
            self._switch_action_tab(0,refresh=False);self._adapt_action_tabs(self.window.width())
        elif index==3:
            from .qt_commands import CustomCommandPage
            self.custom_command_page=CustomCommandPage(self.act.get("on_run"));page=self.custom_command_page
        elif index==7:page=AboutPanel(self)
        elif index==4:
            from .qt_workflow import WorkflowPage
            from .qt_workflow_workspace import WorkflowWorkspace
            self.workflow_page=WorkflowPage(self.act.get("on_workflow_run"),self.act.get("on_stop"));page=self.workflow_page
            page.workspace=WorkflowWorkspace(page,lambda:self.preview_theme,self.window)
            page.redraw()
            page._sync_toolbar()
        elif index==5:
            from .qt_diagnostics import ResourceStatusPanel
            page=QWidget();page.setObjectName("profileField");diagnostics_box=QVBoxLayout(page);diagnostics_box.setContentsMargins(0,0,0,0);diagnostics_box.setSpacing(8)
            self.resource_panel=ResourceStatusPanel(self.act.get("on_resource_snapshot"));diagnostics_box.addWidget(self.resource_panel,0)
            self.diagnostic_panel=ReportPanel(self,"diagnostics");diagnostics_box.addWidget(self.diagnostic_panel,1)
        else:raise ValueError(index)
        headings={
            1:("CONFIG  /  02","Настройки","Настройте профиль, звук, распознавание и интерфейс."),
            2:("EVENTS  /  03","Планирование","Напоминания, правила автоматизации и будильники."),
            3:("COMMANDS / 03","\u041a\u043e\u043c\u0430\u043d\u0434\u044b","\u0421\u0432\u043e\u0438 \u0444\u0440\u0430\u0437\u044b \u0438 \u043f\u043e\u0441\u043b\u0435\u0434\u043e\u0432\u0430\u0442\u0435\u043b\u044c\u043d\u043e\u0441\u0442\u0438 \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0439."),
            7:("GUIDE / 07","\u0421\u043f\u0440\u0430\u0432\u043e\u0447\u043d\u0438\u043a",("JARVIS "+(self._app_version or "· версия неизвестна")+" \u00b7 \u0413\u043e\u0442\u043e\u0432\u044b\u0435 \u0444\u0440\u0430\u0437\u044b \u0438 \u0441\u0446\u0435\u043d\u0430\u0440\u0438\u0438.")),
            4:("AUTOMATION  /  04","Сценарии","Визуальный конструктор автоматизации и связей."),
            5:("DIAGNOSTICS  /  05","Диагностика","Состояние систем и обслуживание."),
            }
        code,title,subtitle=headings[index]
        wrapper=ResponsivePageScroll();wrapper.setObjectName("glassPageScroll");wrapper.viewport().setAutoFillBackground(False)
        content=GlassBackdrop();content.setObjectName("glassDashboard");content.set_shared_backdrop(True);content.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Expanding)
        wrapper.setWidget(content);layout=QVBoxLayout(content)
        compact_content=bool(self._layout_mode and self._layout_mode[2])
        layout.setContentsMargins(13,6,13,10) if compact_content else layout.setContentsMargins(25,10,25,12)
        layout.setSpacing(8);self.page_layouts[index]=layout
        headings_box=QVBoxLayout() if index==2 else layout
        if index==2:
            headings_box.setContentsMargins(0,0,0,0);headings_box.setSpacing(8)
            self.action_heading=QBoxLayout(QBoxLayout.Direction.TopToBottom)
            self.action_heading.setContentsMargins(0,0,0,0);self.action_heading.setSpacing(8)
            self.action_heading.addLayout(headings_box,0)
            layout.addLayout(self.action_heading)
            self.action_heading_labels=[]
        heading_labels=[]
        for text,role in ((code,"technical"),(title,"title"),(subtitle,"secondary")):
            label=QLabel(text);label.setObjectName(role);label.setWordWrap(True);label.setMinimumWidth(0)
            headings_box.addWidget(label);heading_labels.append(label)
            if index in (1,3,4,7):label.hide()
            if index==2:self.action_heading_labels.append(label)
        self._page_heading_labels[index]=heading_labels
        heading_labels[1].setAccessibleDescription(subtitle);heading_labels[1].setToolTip(subtitle)
        self._adapt_page_headings(self.window.width(),self.window.height())
        if index==2:
            self.action_heading_labels[1].setAccessibleDescription(subtitle)
            self._adapt_action_tabs(self.window.width())
        page.setMinimumWidth(0);page.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Expanding)
        layout.addWidget(page,1);self.page_contents[index]=page
        stub=self._pages[index];self.stack.removeWidget(stub);stub.deleteLater();self.stack.insertWidget(index,wrapper)
        self._pages[index]=wrapper;self._ready_pages.add(index)
    def start_onboarding(self):
        """Create local draft wizard only when the current profile needs setup."""
        if self._onboarding_widget is not None:
            self.page="onboarding";self.stack.setCurrentWidget(self._onboarding_widget);return True
        from .qt_onboarding import create_onboarding
        current=self.preview_theme if self.preview_theme!="custom" else theme.resolve(self.profile.get("theme","classic"))
        wizard=create_onboarding(self.name,self.profile,current,self._finish_onboarding,on_progress=self._persist_onboarding_progress)
        if wizard is None:return False
        self._onboarding_widget=wizard;self.stack.addWidget(wizard);self.stack.setCurrentWidget(wizard)
        self.page="onboarding";self.sidebar.hide()
        for button in self.nav_buttons.values():button.setEnabled(False);button.setChecked(False)
        self._sync_render_timer()
        return True
    def _persist_onboarding_progress(self,draft):
        callback=self.act.get("on_profile")
        if not callable(callback) or not isinstance(draft,dict):return False
        try:
            if callback({"onboarding_draft":draft}) is False:return False
        except (OSError,ValueError,RuntimeError):return False
        self.profile["onboarding_draft"]=draft
        return True
    def _finish_onboarding(self,payload,selected_theme):
        name,error=validate_name(payload.get("user_name",""))
        if error or not payload.get("activities"):return error or "\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0434\u0435\u044f\u0442\u0435\u043b\u044c\u043d\u043e\u0441\u0442\u044c."
        profile=dict(payload);profile["user_name"]=name
        from .appearance_choices import MASCOT_IDS
        mascot=profile.pop("qt_mascot",self.mascot_id)
        if mascot not in MASCOT_IDS:
            return "\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u043f\u0435\u0440\u0441\u043e\u043d\u0430\u0436."
        # Profile persistence first. If it fails, the wizard stays open and the
        # local completed state is not changed; cross-file theme writes are separate.
        callback=self.act.get("on_profile")
        try:
            if callback and callback(profile) is False:return "\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u043f\u0440\u043e\u0444\u0438\u043b\u044c."
        except (OSError,ValueError,RuntimeError) as exc:return str(exc)
        self.name=name;self.profile.update(profile);self.profile.pop("onboarding_draft",None)
        self.refresh_assistant_name()
        editor=getattr(self.settings_extra,"assistant_editor",None)
        if editor:editor.fill(identity.current)
        sidebar=getattr(self,"sidebar_profile",None)
        if sidebar is not None:sidebar.set_name(name)
        from .appearance_choices import normalize_theme
        self.preview_theme=normalize_theme(selected_theme,profile.get("theme","classic"))
        self._onboarding_warning=""
        try:
            voice.setopt("qt_nexus_theme",self.preview_theme)
        except (OSError,ValueError,RuntimeError):
            self._onboarding_warning="\u041f\u0440\u043e\u0444\u0438\u043b\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d; \u0442\u0435\u043c\u0443 \u043d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0437\u0430\u043f\u0438\u0441\u0430\u0442\u044c. После перезапуска тема может отличаться."
        if mascot!=self.mascot_id and not self.set_mascot(mascot):
            notice="\u041f\u0440\u043e\u0444\u0438\u043b\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d; \u043f\u0435\u0440\u0441\u043e\u043d\u0430\u0436\u0430 \u043d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c."
            self._onboarding_warning=(self._onboarding_warning+" "+notice).strip()
        self.apply_palette();self._sync_theme_selector(self.preview_theme)
        if self.act.get("on_name"):
            try:self.act["on_name"](name)
            except (OSError,ValueError,RuntimeError):pass # profile already safely committed
        if self._onboarding_widget is not None:QTimer.singleShot(0,self._leave_onboarding)
        else:self._leave_onboarding()
        return True
    def _leave_onboarding(self):
        wizard=self._onboarding_widget
        if wizard is not None:
            self._onboarding_widget=None;self.stack.removeWidget(wizard);wizard.deleteLater()
        self.sidebar.show()
        for button in self.nav_buttons.values():button.setEnabled(True)
        self.go_page("home")
        if self.settings_extra is not None:
            self.settings_extra.onboarding=False
            for widget in getattr(self,"_legacy_finish_widgets",()):widget.hide()
        if self._onboarding_warning:
            self.status_label.setText(self._onboarding_warning)
            getattr(self,"_sync_persona_detail",lambda:None)()
    def complete_onboarding(self):
        # Compatibility path for the old settings-based form (and fallback).
        self.ensure_page(1)
        name,error=validate_name(self.name_input.text())
        selected=[k for k,v in self.settings_extra.activities.items() if v.isChecked()]
        if error or not selected:
            self.settings_extra.message.setText(error or "\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0445\u043e\u0442\u044f \u0431\u044b \u043e\u0434\u043d\u0443 \u0434\u0435\u044f\u0442\u0435\u043b\u044c\u043d\u043e\u0441\u0442\u044c.");return
        selected_theme=self.preview_theme
        profile={"user_name":name,"activity":selected[0],"activities":selected,
                 "theme":self.profile.get("theme","classic") if selected_theme in ("b_light","b_dark","nexus") else selected_theme,
                 "voice_profile":"jarvis","onboarding_started":False,"onboarding_step":"",
                 "onboarding_complete":True,"onboarding_version":ONBOARDING_VERSION,"onboarding_release":ONBOARDING_RELEASE}
        result=self._finish_onboarding(profile,selected_theme)
        if result is not True:self.settings_extra.message.setText(str(result))
    def frame_swapped(self):
        if not isValid(self.window) or self.page!='home' or not self.window.isVisible() or self.window.isMinimized() or getattr(self,'_smoke_resizing',False):
            self.last_frame=None;return
        now=time.perf_counter()
        if self.last_frame is not None and now-self.render_start>2 and now-self.last_frame<.2 and len(self.frame_times)<10000:self.frame_times.append((now-self.last_frame)*1000)
        self.last_frame=now
    def _ribbon_visible(self):
        orb=getattr(self,"orb",None);container=getattr(self,"container",None)
        return bool(orb is not None and container is not None and isValid(orb) and isValid(container) and container.isVisible())
    def _sync_render_timer(self):
        if not hasattr(self,"render_timer") or not isValid(self.render_timer) or not hasattr(self,"glass_orb"):return
        # Qt screen/visibility notifications can arrive during teardown.
        if not isValid(self.window) or not isValid(self.glass_orb):
            self.render_timer.stop()
            return
        from .qt_render_policy import ui_interval
        # Automatic animation replaces the retired manual quality selector.
        # Do not read or rewrite old values (including 'off'): upgrading must
        # safely enable motion by default; keep independent reduced-motion.
        quality="auto"
        from jarvis.qt_ambient_dashboard import read_reduced_motion as _read_reduced_motion
        reduced_motion=_read_reduced_motion(voice.opt)
        self._interaction_reduced_motion=reduced_motion
        self._render_quality=quality
        dashboard=getattr(self,"dashboard",None)
        if dashboard is not None and isValid(dashboard):
            ambient_enabled=getattr(self,"_ambient_sheen_enabled",False)
            dashboard.configure_ambient(ambient_enabled,quality,not ambient_enabled or reduced_motion)
        controller=getattr(self,"glass_interactions",None)
        if controller is not None and isValid(controller):controller.sync()
        self.glass_orb.set_animation_quality("off" if reduced_motion else quality)
        visible=self.page=="home" and self.window.isVisible() and not self.window.isMinimized() and not (getattr(self,"_history_compact",False) and getattr(self,"_history_compact_open",False))
        if getattr(self,"_mascot_idle",None) is not None:
            self._sync_mascot_context(self._orb_visual_state(),visible=visible)
        interval=ui_interval(quality,self._ribbon_visible())
        self.render_timer.setInterval(interval)
        if visible and os.environ.get("JARVIS_QT_NO_RENDER")!="1":
            self.animate()
            # Low-rate state sampling when animation is explicitly off.
            self.render_timer.start()
        else:
            self.render_timer.stop()
            if dashboard is not None and isValid(dashboard):dashboard.tick_ambient(False)
    def _mascot_activity(self):
        # Only deliberate UI input or the user-command chat event calls this.
        # No mouse tracking, profile writes, command text or background polling.
        policy=getattr(self,"_mascot_idle",None)
        if policy is None:return
        policy.note_activity()
        self._sync_mascot_context(self._orb_visual_state())

    def _sync_mascot_context(self,state,*,visible=None):
        policy=getattr(self,"_mascot_idle",None)
        if policy is None:return
        idle_seconds=policy.observe(state)
        winter=self._mascot_calendar.active()
        orb=self.glass_orb
        if isValid(orb):orb.set_mascot_context(winter,idle_seconds)
        snow=getattr(self,"_seasonal_snow",None)
        if snow is None or not isValid(snow):return
        if visible is None:
            visible=(isValid(self.window) and self.page=="home" and
                     self.window.isVisible() and not self.window.isMinimized())
        enabled=bool(winter and visible and not self.off and state!="disabled"
                     and getattr(self,"_render_quality","auto")!="off"
                     and not getattr(self,"_interaction_reduced_motion",False)
                     and os.environ.get("JARVIS_QT_NO_RENDER")!="1"
                     and os.environ.get("JARVIS_QT_SMOKE")!="1")
        snow.sync(enabled,light=bool(qt_colors.glass_role("light")),theme=self.preview_theme)

    def _orb_visual_state(self, active=None):
        # Audio output activity is independent from microphone mute and busy.
        # Missing legacy hook or observer failure is safely treated as silent.
        try:
            playing = bool(getattr(voice, "is_playing", lambda: False)())
        except Exception:
            playing = False
        dialog=getattr(self,"local_dialog",None)
        if playing or getattr(dialog,"speaking",False):
            return "speaking"
        if getattr(dialog,"running",False) or getattr(getattr(dialog,"session",None),"busy",False):
            return "thinking"
        if not self.off and getattr(dialog,"follow",0)>time.monotonic():
            return "listening"
        if active is None:
            active = bool(self.busy or self.listening or time.time() < self.listen_until)
        return "thinking" if self.busy else ("disabled" if self.off else ("listening" if active else "idle"))
    def _command_capture_active(self,state):
        """Only the admitted post-wake/follow-up window, not the wake detector.
        Generic status(active=True), input-meter activity and an idle mic do
        not authorize this visual cue. The real listener owns listen_until;
        the optional local dialogue owns its monotonic follow-up deadline.
        """
        if state!="listening" or self.off or self.busy:return False
        def live(deadline,now):
            try:return type(deadline) in (int,float) and math.isfinite(deadline) and deadline>now
            except (OverflowError,TypeError,ValueError):return False
        return (live(getattr(self,"listen_until",0.),time.time()) or
                live(getattr(getattr(self,"local_dialog",None),"follow",0.),time.monotonic()))
    def refresh_assistant_name(self):
        person = identity.current
        name = person.display
        if getattr(self,"_last_ai_identity",person)!=person and getattr(self,"local_dialog",None):
            self.local_dialog.clear()
        self._last_ai_identity=person
        label = self.persona_name
        label.ensurePolished()
        label.setText(identity.HOME_LABEL)
        label.setToolTip(f"Слово вызова: {name}")
        label.setAccessibleName(identity.HOME_LABEL)
        if hasattr(self, "chat"):
            self.chat.set_assistant_name(identity.HOME_LABEL)
        if self.status_label.text().startswith("Скажите «"):
            self.text = f"Скажите «{name}»"
            self.status_label.setText(self.text)
            self.status_label.setToolTip(self.text)

    def _sync_persona_detail(self):
        # Generic readiness duplicates the line immediately below Jar. Keep
        # all distinct loading, errors and operational messages in view.
        text=self.status_label.text().strip().casefold()
        cue=self.recognition_label.text().strip().casefold()
        self.status_label.setVisible(bool(text and text not in {"готов","ожидает","ожидание",cue}))
    def _sync_orb_cue(self,state):
        # The badge describes JARVIS activity; mic mute is independently shown
        # by the mic icon/action and announced in accessible descriptions.
        mode=getattr(getattr(self,"window_guide",None),"mode","")
        ai = getattr(getattr(self,"local_dialog",None),"badge","")
        heard=False
        if getattr(self,"_voice_onset",None) is not None and self._command_capture_active(state):
            try:
                guard=getattr(self,"_voice_onset_guard",None)
                heard=bool(callable(guard) and guard())
            except Exception:pass
        key=(state,bool(self.off),mode,ai,heard)
        if getattr(self,"_orb_cue_key",None)==key:return
        captions={
            "idle":("Ожидает","JARVIS ожидает"),
            "listening":("Слушает","JARVIS слушает"),
            "thinking":("Выполняет","JARVIS обрабатывает команду"),
            "speaking":("Говорит","JARVIS отвечает"),
            "disabled":("Микрофон выкл.","Голосовой ввод отключён"),
        }
        caption,description=captions.get(state,captions["idle"])
        if heard:caption,description="Слышу","Обнаружена активность звука в разрешённом окне"
        if ai:caption=description=ai
        muted=key[1]
        mic_state="Микрофон выключен" if muted else "Микрофон включён"
        action="Включить микрофон" if muted else "Выключить микрофон"
        label=self.recognition_label
        label.setText(caption + (" · " + mode if mode else ""))
        label.setAccessibleName(description + (" · " + mode if mode else ""))
        label.setAccessibleDescription(mic_state+".")
        if label.property("cueState")!=state:
            label.setProperty("cueState",state)
            label.style().unpolish(label);label.style().polish(label)
        self.glass_orb.setAccessibleDescription(description+". "+mic_state+". Нажмите, чтобы "+action.lower()+".")
        self.glass_orb.setToolTip(action)
        self.mic_dock.setToolTip(action)
        self._orb_cue_key=key
        getattr(self,"_sync_persona_detail",lambda:None)()
    def animate(self):
        if not isValid(self.window) or not isValid(self.glass_orb) or self.page!="home" or not self.window.isVisible() or self.window.isMinimized() or (getattr(self,"_history_compact",False) and getattr(self,"_history_compact_open",False)):return
        active=bool(self.busy or self.listening or time.time()<self.listen_until)
        if getattr(self,"_ambient_sheen_enabled",False) and isValid(self.dashboard):
            self.dashboard.tick_ambient(bool(self.busy or (active and not self.off)))
        if getattr(self,"smoke_active",False):
            active=True;phase=time.perf_counter()*6
            bands=[abs(math.sin(phase+i*.49))*.75 for i in range(24)]
        else:bands=self.bands
        state=self._orb_visual_state(active)
        self.glass_orb.set_state(state);self.glass_orb.set_command_capture(self._command_capture_active(state));self._sync_orb_cue(state)
        if getattr(self,"_mascot_idle",None) is not None:self._sync_mascot_context(state,visible=True)
        self.glass_orb.set_audio_level(max(bands,default=0.0) if active and not self.off and state!="speaking" else 0.0)
        if self._ribbon_visible() and getattr(self,"_render_quality","auto")!="off":
            if self.orb.sync(active,bands) and not active:self.last_frame=None
    def smoke_typed_command(self):
        # Only the explicit silent, isolated harness can invoke this fixed,
        # read-only local clock query. No arbitrary command strings accepted.
        if not (os.environ.get("JARVIS_QT_SMOKE")=="1" and os.environ.get("JARVIS_QT_SMOKE_TYPED")=="1" and os.environ.get("JARVIS_SMOKE_SILENT")=="1"):return
        if getattr(self,"_smoke_resizing",False):QTimer.singleShot(400,self.smoke_typed_command);return
        self._smoke_typed_start=time.perf_counter();self.command_input.setText("который час");self.send()
    def _save_window_snapshot(self,name):
        image=self.window.grab()
        if self.page=="home" and self.quick and self.container and self.container.isVisible():
            orb=self.quick.grabWindow()
            if not orb.isNull():
                painter=QPainter(image)
                vp=self.home_scroll.viewport();clip=vp.rect().translated(vp.mapTo(self.window,vp.rect().topLeft()))
                painter.setClipRect(clip)
                painter.drawImage(self.container.mapTo(self.window,self.container.rect().topLeft()),orb);painter.end()
        image.save(str(data_path(name)))
    def smoke_responsive(self):
        if os.environ.get("JARVIS_QT_SMOKE_RESPONSIVE")!="1" or os.environ.get("JARVIS_QT_SMOKE")!="1":return
        old_size=self.window.size();self.smoke_sizes=[];self._smoke_resizing=True
        def capture(w,h):
            self.window.resize(w,h);self.home_scroll.verticalScrollBar().setValue(0);self.app.processEvents()
            bar=self.home_scroll.verticalScrollBar()
            self._save_window_snapshot(f"nexus_{w}x{h}_top.png")
            if bar.maximum()>0:
                bar.setValue(bar.maximum());self.app.processEvents()
                self._save_window_snapshot(f"nexus_{w}x{h}_bottom.png")
                bar.setValue(0)
            self.smoke_sizes.append({"requested":[w,h],"actual":[self.window.width(),self.window.height()],"mode":self._layout_mode,"scroll_max":bar.maximum()})
        capture(1280,720);capture(900,600);capture(800,480)
        self.window.resize(old_size);self.home_scroll.verticalScrollBar().setValue(0);self.app.processEvents();self._smoke_resizing=False;self.last_frame=None
    def smoke_workarea(self):
        if os.environ.get("JARVIS_QT_SMOKE")!="1" or os.environ.get("JARVIS_QT_SMOKE_WORKAREA")!="1":return
        original=self.window.geometry();self._smoke_resizing=True
        try:
            self.window.resize(1400,820);self.window.move(1050,80);self.app.processEvents()
            area=QRect(0,0,900,600)
            self.window.clamp_to_work_area(area);self.app.processEvents()
            frame=self.window.frameGeometry();dock=self.command_input.mapTo(self.window,self.command_input.rect().topLeft())
            self.smoke_workarea_result={"simulated_work_area":[0,0,900,600],"frame":[frame.x(),frame.y(),frame.width(),frame.height()],
                "frame_inside":area.contains(frame),"command_reachable":dock.y()+self.command_input.height()<=self.window.height()}
            self._save_window_snapshot("nexus_workarea_simulation.png")
        finally:
            self.window.resize(original.size());self.window.move(original.topLeft());self.window.clamp_to_work_area()
            self.app.processEvents();self._smoke_resizing=False;self.last_frame=None
    def smoke_capture(self):
        if self.page!="home":self.go_page("home")
        self._save_window_snapshot("nexus_home.png")
    def smoke_workflow(self):
        # Only the dedicated, isolated smoke harness calls this.
        started=time.perf_counter()
        try:
            self.go_page("workflows");page=self.workflow_page
            for key in ("wait","notify"):
                page.library.setCurrentIndex(page.library.findData(key));page.add()
            a,b=page.draft.model["nodes"][-2:]
            page.draft.connect("trigger",a["id"]);page.draft.connect(a["id"],b["id"]);page.redraw()
            page.cards[a["id"]].setPos(345,200)
            page.view.fit_graph()
            from . import workflows
            workflows.validate_graph(page.draft.model)
            self.smoke_workflow_result={"load_and_edit_ms":(time.perf_counter()-started)*1000,"nodes":len(page.draft.model["nodes"]),"edges":len(page.draft.model["edges"]),"drag_x":a["x"]}
            QTimer.singleShot(200,lambda:self.smoke_page_capture("workflows"))
            QTimer.singleShot(900,lambda:self.smoke_page_capture("settings"))
            QTimer.singleShot(1700,lambda:self.smoke_page_capture("diagnostics"))
        except Exception as e:self.smoke_workflow_result={"error":str(e)}
    def smoke_page_capture(self,page):
        # Invoked only by the explicit isolated smoke harness.
        if os.environ.get("JARVIS_QT_SMOKE")!="1":return
        try:
            self.go_page(page);self.app.processEvents()
            self.window.grab().save(str(data_path("nexus_"+page+".png")))
        except Exception as e:
            self.smoke_workflow_result.setdefault("page_errors",[]).append(page+": "+str(e))
    def smoke_finish(self):
        self.render_timer.stop()
        v=self.frame_times
        from .qt_render_policy import ribbon_frame_stats,nominal_animation_fps
        metrics=ribbon_frame_stats(v)
        metrics["nominal_orb_target_fps"]=nominal_animation_fps(getattr(self,"_render_quality","auto"))
        metrics["workflow"]=getattr(self,"smoke_workflow_result",None)
        metrics["typed_clock"]=getattr(self,"smoke_typed_result",None)
        metrics["responsive_sizes"]=getattr(self,"smoke_sizes",None)
        metrics["workarea_simulated"]=getattr(self,"smoke_workarea_result",None)
        metrics["active_paint_p95_ms"]=float(np.percentile(self.orb.cost,95)) if self.orb and self.orb.cost else None
        metrics["render_policy"]="idle on demand, active limited by configured UI timer"
        metrics["monitor"]={"cpu":self.monitor.cpu.percent.text(),"ram":self.monitor.ram.percent.text(),"gpu":self.monitor.gpu.percent.text()}
        data_path("qt_preview_smoke.json").write_text(json.dumps(metrics),"utf8")
        self.quit()
    def _typed_edited(self,_text):
        self._typed_cursor=None;self._typed_draft=""
        if getattr(self,"_mascot_idle",None) is not None:self._mascot_activity()
    def recall_command(self,offset):
        if not self._typed_history:return
        if self._typed_cursor is None:
            if offset>0:return
            self._typed_draft=self.command_input.text();self._typed_cursor=len(self._typed_history)
        self._typed_cursor=max(0,min(len(self._typed_history),self._typed_cursor+offset))
        if self._typed_cursor==len(self._typed_history):
            self.command_input.setText(self._typed_draft);self._typed_cursor=None
        else:self.command_input.setText(self._typed_history[self._typed_cursor])
        self.command_input.end(False)
    def send(self, checked=False, *, command_only=False):
        original=self.command_input.text()
        text=original.strip()
        if not text or getattr(self,"_typed_submitting",False):return False
        if getattr(self,"_mascot_idle",None) is not None:self._mascot_activity()
        self._typed_submitting=True
        try:
            dialog=getattr(self,"local_dialog",None)
            from . import assistant_preferences as preference_model
            from .assistant_knowledge import chat_query
            raw=identity.current.strip(text)
            # No literal text is accepted in this command. The separate
            # local editor never enters command history, memory or Qwen.
            from . import qt_private_text
            if qt_private_text.is_request(raw):
                qt_private_text.open_dialog(self)
                if self.command_input.text()==original:
                    self._typed_cursor=None;self._typed_draft=""
                    self.command_input.clear()
                return True
            # One explicit local vision mode, isolated from normal commands.
            from . import screen_intelligence
            from .core.mixed_plan_intent import classify as mixed_classify
            if mixed_classify(raw).status!="not_ours" and screen_intelligence.mode_active(self):
                self.say("jarvis","\u0412\u044b\u0439\u0434\u0438\u0442\u0435 \u0438\u0437 \u0440\u0435\u0436\u0438\u043c\u0430 \u044d\u043a\u0440\u0430\u043d\u0430 \u043f\u0435\u0440\u0435\u0434 \u0441\u043e\u0441\u0442\u0430\u0432\u043d\u044b\u043c \u043f\u043b\u0430\u043d\u043e\u043c.")
                return False
            if mixed_classify(raw).status=="not_ours" and screen_intelligence.wants_route(self,raw):
                screen_intelligence.route_request(self,raw)
                if self.command_input.text()==original:
                    self._typed_cursor=None;self._typed_draft=""
                    self.command_input.clear()
                return True
            explicit_preference=preference_model.private_request(raw)
            explicit_knowledge=chat_query(raw) is not None
            semantic_input=bool(dialog is not None and getattr(dialog,"wants_semantic_input",lambda _:False)(text))
            if command_only and dialog is not None and dialog.busy and not (explicit_preference or explicit_knowledge or semantic_input):dialog.cancel()
            admitted = dialog.send(text) if dialog is not None and (not command_only or explicit_preference or explicit_knowledge or semantic_input) else None
            if admitted is False:return False
            if admitted is None:
                _,hidden=action_center.history_command_text(text)
                if self.act["on_command"](text) is False:return False
            else:
                hidden=True
        except Exception:
            self.say("jarvis","Не удалось подтвердить отправку. Проверьте результат перед повтором.")
            return False
        finally:self._typed_submitting=False
        if not hidden and (not self._typed_history or self._typed_history[-1]!=text):
            self._typed_history=(self._typed_history+[text])[-50:]
        if self.command_input.text()==original:
            self._typed_cursor=None;self._typed_draft=""
            self.command_input.clear()
        return True
    def copy_latest(self):
        # Explicit click/shortcut only; copy the complete response, never a cropped label.
        text=next((text for author,text in reversed(self.chat_log) if author!="user"),None)
        if text is None:return False
        try:self.app.clipboard().setText(str(text))
        except RuntimeError:return False
        self.copy_latest_button.setText("\u0421\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u043e")
        QTimer.singleShot(1200,self._reset_copy_label)
        return True
    def _reset_copy_label(self):
        if isValid(self.copy_latest_button):self.copy_latest_button.setText("\u041a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u0442\u044c")
    def stop_home(self):
        feedback=getattr(self,"_reply_feedback",None)
        if feedback is not None:feedback.clear()
        self._voice_onset=None;self._voice_onset_guard=None
        vision=getattr(self,"_vision_mode",None)
        if vision is not None:vision.leave(notify=False)
        if getattr(self,"_mascot_idle",None) is not None:self._mascot_activity()
        callback=self.act.get("on_stop_home")
        if callback:callback()
        elif self.act.get("on_command"):self.act["on_command"]("\u0441\u0442\u043e\u043f")
        elif self.act.get("on_stop"):self.act["on_stop"]()
    def toggle_off(self):
        self._voice_onset=None;self._voice_onset_guard=None
        self.off=not self.off
        self.hero_hint.setText("Нажмите на сферу, чтобы "+("включить" if self.off else "выключить")+" микрофон")
        mic_caption="Включить микрофон" if self.off else "Выключить микрофон"
        self.off_button.setAccessibleName(mic_caption);self.off_button.setToolTip(mic_caption)
        self.off_button.setText(("Вкл. микрофон" if self.off else "Выкл. микрофон") if getattr(self,"_nav_double",False) else mic_caption);self.act["on_off"](self.off)
        self.mic_dock.setProperty("muted",self.off);self.mic_dock.style().unpolish(self.mic_dock);self.mic_dock.style().polish(self.mic_dock)
        apply_mic_icon(self.mic_dock,bool(self.off))
        state=self._orb_visual_state();self.glass_orb.set_state(state);self.glass_orb.set_command_capture(self._command_capture_active(state));self._sync_orb_cue(state)
        if getattr(self,"_mascot_idle",None) is not None:self._mascot_activity()
    def rename(self):
        name,error=validate_name(self.name_input.text())
        if error:
            self.name_input.setToolTip(error);self.name_input.setFocus();return
        callback=self.act.get("on_name")
        try:
            if callback:callback(name)
        except (OSError,ValueError) as exc:
            self.name_input.setToolTip(str(exc));return
        self.name=name;self.profile["user_name"]=name;self.name_input.setText(name);self.name_input.setToolTip("")
        sidebar=getattr(self,"sidebar_profile",None)
        if sidebar is not None:sidebar.set_name(name)
    def _open_sidebar_profile(self):
        self.go_page("settings")
        if self.page=="settings":
            if hasattr(self,"select_settings"):self.select_settings(0)
            self.name_input.setFocus()
    def _show_invite_draft(self):
        # No contact, recipient, external URL or auto-send; clipboard only after click.
        modal=create_invite_dialog(self.window,lambda text:self.app.clipboard().setText(text))
        try:modal.exec()
        finally:modal.deleteLater()
    def change_mic(self,name):
        if not name or name==self.mic:return
        try:
            if self.act["on_mic"](name) is False:
                raise ValueError("Microphone selection not saved")
        except (OSError,ValueError,RuntimeError):
            blocker=QSignalBlocker(self.mic_box)
            self.mic_box.setCurrentIndex(self.mic_box.findText(str(self.mic or "")))
            del blocker
            self._settings_notice("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u043c\u0438\u043a\u0440\u043e\u0444\u043e\u043d. \u0422\u0435\u043a\u0443\u0449\u0438\u0439 \u0432\u044b\u0431\u043e\u0440 \u043d\u0435 \u0438\u0437\u043c\u0435\u043d\u0451\u043d. \u041f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u0435 \u043f\u043e\u043f\u044b\u0442\u043a\u0443.")
            return False
        self.mic=name
        self._voice_onset=None;self._voice_onset_guard=None
        if getattr(self,"_mascot_idle",None) is not None:self._mascot_activity()
        return True
    def post(self,fn):
        # Background device scans can finish while a Qt window is closing.
        # Do not signal an already-destroyed C++ QObject.
        if not isValid(self.dispatch):return
        try:self.dispatch.invoke.emit(fn)
        except RuntimeError:
            if isValid(self.dispatch):raise
    def status(self,text,listening=False,state="ok"):
        def do():
            self.text,self.listening,self.state=str(text),bool(listening),state;self.status_label.setText(self.text)
            visual=self._orb_visual_state();self.glass_orb.set_state(visual);self.glass_orb.set_command_capture(self._command_capture_active(visual));self._sync_orb_cue(visual)
            getattr(self,"_sync_persona_detail",lambda:None)()
            if getattr(self,"_mascot_idle",None) is not None:self._sync_mascot_context(visual)
        self.post(do)
    def mixed_preview_visible(self,row=None):
        """Proof of the currently visible local approval surface or exact row."""
        try:
            w=self.window
            if (self.page!="home" or not w.isVisible() or w.isMinimized() or not w.isActiveWindow()
                    or getattr(self,"_shutting_down",False) or
                    (getattr(self,"_history_compact",False) and getattr(self,"_history_compact_open",False))):
                return False
            row_index=None
            if row is not None:
                if self.chat_log and self.chat_log[-1][0]=="jarvis" and self.chat_log[-1][1] is row:
                    row_index=-1
                elif len(self.chat_log)>=2 and self.chat_log[-2][0]=="jarvis" and self.chat_log[-2][1] is row and self.chat_log[-1][0]=="user":
                    # The native host acknowledges the adjacent typed/spoken
                    # confirmation in chat before worker execution. Permit
                    # only that one exact acceptance row, not another reply.
                    from . import commands
                    if commands.pending_reply_kind(str(self.chat_log[-1][1]))=="accept":row_index=-2
                if row_index is None:return False
            native=getattr(self,"native_home",None)
            if native is not None and native.active:
                if not (native.home and native.isVisibleTo(w) and native.chat.isVisibleTo(w)):
                    return False
                return row is None or native.has_exact_mixed_presentation(row)
            chat=self.chat
            if not (chat.isVisible() and chat.isVisibleTo(w)):return False
            if row is None:return True
            rows=chat._rows
            if not rows:return False
            label=rows[row_index][2]
            return bool(label.isVisibleTo(w) and label.text()==str(row)
                        and not label.rect().isEmpty() and label.visibleRegion().contains(label.rect()))
        except (AttributeError,RuntimeError,TypeError,IndexError):
            return False

    def discard_mixed_preview(self,row,*,notify=False):
        """GUI-thread removal of only this unarmed RAM-only preview row."""
        if self._shutting_down:return
        from .qt_qwen import DialogText
        note=DialogText("\u041f\u043b\u0430\u043d \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d: \u0442\u043e\u0447\u043d\u044b\u0439 \u0442\u0435\u043a\u0441\u0442 \u043d\u0435 \u0432\u0438\u0434\u0435\u043d \u0432 \u0447\u0430\u0442\u0435. \u041e\u0442\u043a\u0440\u043e\u0439\u0442\u0435 \u0433\u043b\u0430\u0432\u043d\u044b\u0439 \u044d\u043a\u0440\u0430\u043d \u0438 \u043f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u0435 \u0438\u043b\u0438 \u0441\u043e\u043a\u0440\u0430\u0442\u0438\u0442\u0435 \u0437\u0430\u043f\u0440\u043e\u0441. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u0437\u0430\u043f\u0443\u0449\u0435\u043d\u043e.")
        changed=False;rows=[]
        for author,text in self.chat_log:
            if author=="jarvis" and text is row:
                changed=True
                if notify:rows.append((author,note))
            else:rows.append((author,text))
        if notify and not changed:rows.append(("jarvis",note));changed=True
        if not changed:return
        self.chat_log=rows[-4:]
        self.chat.set_messages(self.chat_log)
        native=getattr(self,"native_home",None)
        if native is not None and native.active:
            native.last=None
            native.tick()
        self.chat.scroll_to_bottom()

    def say(self,who,text,*,guard=None,on_display=None,mixed_preview=False):
        def do():
            if guard is not None and not guard():
                # The special proof callback removes an unarmed preview even
                # if visibility was lost between dispatch and this GUI turn.
                if mixed_preview and on_display is not None:on_display()
                return
            feedback=getattr(self,"_reply_feedback",None)
            if feedback is not None:
                if who=="jarvis":feedback.clear_reply_for_delivery()
                else:feedback.clear()
            if who=="user" and getattr(self,"_mascot_idle",None) is not None:self._mascot_activity()
            if isinstance(text, StartupNotice) and self.chat_log:return
            if guard is None and not isinstance(text, StartupNotice):self._recent_chat.append(who,text)
            shown = text if getattr(text,"local_qwen",False) else str(text)
            self.chat_log=(self.chat_log+[(who,shown)])[-4:]
            if getattr(self,"_smoke_typed_start",None) is not None and who!="user" and str(text).startswith("Сейчас"):
                self.smoke_typed_result={"submit_to_visible_answer_ms":(time.perf_counter()-self._smoke_typed_start)*1000,"read_only_clock_query":True}
                self._smoke_typed_start=None
            self.chat.set_messages(self.chat_log)
            if mixed_preview:
                native=getattr(self,"native_home",None)
                if native is not None and native.active and native.home:
                    native.tick()
                    native.scroll_end()
                else:self.chat.scroll_to_bottom()
            if on_display is not None:on_display()
            QTimer.singleShot(0, self._show_recent_reply)
            self.chat.scroll_to_bottom()
        self.post(do)
    def show_reply_bubble(self,text,*,guard,generation,external=False,external_notice=False,
                          ordinary_external=False,background_only=False):
        # Acknowledged ordinary final replies only; no automatic bubble from
        # arbitrary say() text, startup/partial/private answers or TTS worker.
        def do():
            feedback=getattr(self,"_reply_feedback",None)
            if feedback is not None:
                feedback.show_reply(text,guard=guard,generation=generation,external=external,
                                    external_notice=external_notice,ordinary_external=ordinary_external,
                                    background_only=background_only)
        self.post(do)
    def reply_feedback_tick(self):
        feedback=getattr(self,"_reply_feedback",None)
        if feedback is not None:feedback.tick()
    def _request_sidebar_needs_refresh(self):
        sidebar=getattr(self,"history_sidebar_view",None)
        if sidebar is None or self.page!="home" or not getattr(self,"_request_sidebar_dirty",True):return False
        if not sidebar.isVisibleTo(self.window):return False
        return (self.window.isVisible() and not self.window.isMinimized()) or not getattr(self,"_request_sidebar_initialized",False)
    def _refresh_request_sidebar(self,snapshot=None):
        if not self._request_sidebar_needs_refresh():return
        from .qt_history import parse_history,HistorySnapshot
        try:
            if snapshot is None:snapshot=parse_history(self.history)
            self.history_sidebar_view.set_snapshot(snapshot,raw_count=len(self.history))
        except Exception:
            # An unavailable projection must never expose unvalidated data or
            # interrupt the existing history persistence callback.
            try:self.history_sidebar_view.set_snapshot(HistorySnapshot((),available=False),raw_count=0)
            except Exception:pass
            return
        self._request_sidebar_dirty=False;self._request_sidebar_initialized=True
    def _request_sidebar_record(self,record):
        was_clean=not getattr(self,"_request_sidebar_dirty",True)
        self._request_sidebar_dirty=True
        if was_clean and self._request_sidebar_needs_refresh():
            try:
                if self.history_sidebar_view.prepend_record(record,len(self.history)):
                    self._request_sidebar_dirty=False
            except Exception:pass
    def refresh_history(self, *, defer_hidden=False):
        # A background completion can avoid rebuilding invisible history
        # widgets, but selection continuity must remain exact. A selected
        # row can disappear and reappear while hidden, so never defer it.
        self._history_refresh_pending = True
        sidebar_refresh=getattr(self,"_refresh_request_sidebar",None)
        if (defer_hidden and self.page not in ("actions", "stats")
                and (self.history_view is None or self.history_view._selected() is None)):
            if sidebar_refresh:sidebar_refresh()
            return
        sidebar_pending=getattr(self,"_request_sidebar_needs_refresh",lambda:False)()
        if sidebar_pending and (self.history_view is not None or self.history_summary is not None):
            # One sanitized snapshot for all ready consumers; no raw sidebar cache.
            from .qt_history import parse_history
            snapshot=parse_history(self.history)
            if self.history_view is not None:self.history_view._set_snapshot(snapshot,self.missed_count)
            if self.history_summary is not None:self.history_summary.set_snapshot(snapshot,self.missed_count)
            sidebar_refresh(snapshot)
        elif self.history_view is not None and self.history_summary is not None:
            # Both render the same current history. Validate/redact it exactly
            # once per refresh; no cross-refresh cache or raw-data shortcut.
            from .qt_history import parse_history
            snapshot=parse_history(self.history)
            self.history_view._set_snapshot(snapshot,self.missed_count)
            self.history_summary.set_snapshot(snapshot,self.missed_count)
        elif self.history_view is not None:self.history_view.set_history(self.history,self.missed_count)
        elif self.history_summary is not None:self.history_summary.set_history(self.history,self.missed_count)
        elif sidebar_pending:sidebar_refresh()
        self._history_refresh_pending = False
    def log(self,command,ok):
        safe,hidden=action_center.history_command_text(command)
        def update():
            record={"t":time.strftime("%H:%M"),"d":time.strftime("%d.%m"),"c":safe,"ok":ok}
            if hidden:record["redacted"]=True
            self.history=([record]+self.history)[:200]
            sidebar_record=getattr(self,"_request_sidebar_record",None)
            if sidebar_record:sidebar_record(record)
            self.refresh_history(defer_hidden=True)
            snapshot=json.dumps(self.history,ensure_ascii=False)
            # Publish only the latest complete snapshot under a short metadata
            # lock. A slow disk write cannot block the next UI history callback.
            with self.history_lock:
                self.history_version+=1
                self.history_pending=snapshot
                if self.history_writer_token is not None:return
                token=object();self.history_writer_token=token
            def diagnostic(stage,exc):
                # Diagnostics never carry history content or block token cleanup.
                try:print(stage,type(exc).__name__)
                except Exception:pass
            def persist():
                pending=None
                pending_version=None
                try:
                    # Writer-only serialization preserves atomic replacement
                    # order, including an uncertain Thread.start failure.
                    with self.history_write_lock:
                        while True:
                            with self.history_lock:
                                if self.history_writer_token is not token:return
                                pending=self.history_pending
                                pending_version=self.history_version
                                self.history_pending=None
                                if pending is None:
                                    self.history_writer_token=None
                                    return
                            try:
                                self.history_file.parent.mkdir(parents=True,exist_ok=True)
                                temp=self.history_file.with_suffix(".tmp");temp.write_text(pending,"utf8");temp.replace(self.history_file)
                            except Exception as exc:
                                diagnostic("Qt history write:",exc)
                                with self.history_lock:
                                    if self.history_writer_token is not token:return
                                    if self.history_pending is None:
                                        # Do not spin on persistent disk errors.
                                        self.history_pending=pending
                                        self.history_writer_token=None
                                        return
                            pending=None
                finally:
                    with self.history_lock:
                        # Restore only the still-latest failed in-flight snapshot.
                        # An old/uncertain worker cannot replace newer pending data
                        # or clear another writer's token.
                        if (pending is not None and self.history_pending is None
                                and self.history_version==pending_version):
                            self.history_pending=pending
                        if self.history_writer_token is token:self.history_writer_token=None
            try:
                threading.Thread(target=persist,daemon=True).start()
            except Exception as exc:
                with self.history_lock:
                    if self.history_writer_token is token:self.history_writer_token=None
                # Keep the latest pending snapshot for the next submission.
                diagnostic("Qt history writer start:",exc)
        self.post(update)
    def missed(self,count):
        def update():
            value=int(count)
            if self.missed_count!=value:
                self.missed_count=value
                self.refresh_history(defer_hidden=True)
        self.post(update)
    def loading(self,stage,part):
        def do():
            self.status_label.setText(str(stage));self.loading_bar.setValue(round(max(0.,min(1.,float(part)))*100))
            getattr(self,"_sync_persona_detail",lambda:None)()
            if float(part)>=1.:self.loading_bar.hide()
        self.post(do)
    def _adapt_page_headings(self,width,height):
        compact=width<880 or height<560
        for index,labels in getattr(self,"_page_heading_labels",{}).items():
            if index in (1,2,3,4,7):continue # child workspaces own their headers
            code,title,subtitle=labels
            code.hide()
            subtitle.setVisible(not compact or index==7) # Help version remains visible
            style="font-size:20px;font-weight:700;" if compact else "font-size:25px;font-weight:700;"
            if title.styleSheet()!=style:title.setStyleSheet(style)

    def _adapt_action_tabs(self,width):
        if not hasattr(self,"action_tabs"):return
        compact=width<880 or self.window.height()<560
        inline=width>=650
        state=(compact,inline,hasattr(self,"action_heading"))
        if state==getattr(self,"_action_header_state",None):return
        self._action_header_state=state
        if hasattr(self,"planning_toolbar_host"):
            self.planning_toolbar_host.updateGeometry()
        if hasattr(self,"action_heading"):
            code,title,subtitle=self.action_heading_labels
            code.hide();title.hide();subtitle.hide() # planning toolbar owns title
            title.setStyleSheet("font-size:18px;font-weight:700;" if compact else "font-size:25px;font-weight:700;")
            role="sectionTitle" if compact else "title"
            if title.objectName()!=role:
                title.setObjectName(role);title.style().unpolish(title);title.style().polish(title)
            self.action_heading.setDirection(QBoxLayout.Direction.LeftToRight if inline else QBoxLayout.Direction.TopToBottom)
            self.action_heading.setStretch(0,0)
        for button in self.action_tabs:
            button.setText(button.accessibleName())
    def _switch_action_tab(self,index,refresh=True):
        if self.action_stack is None:return
        self._action_tab=max(0,min(self.action_stack.count()-1,int(index)))
        if self._action_tab in (0,2):
            host=self.reminders_host if self._action_tab==0 else self.alarms_host
            panel=self.schedule_panel
            if panel.parentWidget() is not host:
                panel.parentWidget().layout().removeWidget(panel);host.layout().addWidget(panel)
            panel.select_section("reminders" if self._action_tab==0 else "alarms")
            panel.show()
        self.action_stack.setCurrentIndex(self._action_tab)
        if hasattr(self,"planning_actions"):
            self.schedule_panel.refresh_button.setVisible(self._action_tab!=1)
            self.schedule_panel.add_reminder_button.setVisible(self._action_tab==0 and callable(self.schedule_panel.add_reminder_ui))
            self.schedule_panel.add_alarm_button.setVisible(self._action_tab==2 and callable(self.schedule_panel.add_alarm_ui))
            self.rules_panel.refresh_button.setVisible(self._action_tab==1)
            self.rules_panel.new_button.setVisible(self._action_tab==1 and callable(self.rules_panel.add_rule))
        for i,button in enumerate(self.action_tabs):
            active=i==self._action_tab;button.setChecked(active);button.setObjectName("accent" if active else "pill")
            button.style().unpolish(button);button.style().polish(button)
        self.action_stack.updateGeometry()
        if refresh:self._refresh_action_tab()
    def _refresh_action_tab(self):
        if self._action_tab==1:self.rules_panel.refresh()
        else:self.schedule_panel.refresh()
    def go_page(self,page,action_filter=None):
        if self._onboarding_widget is not None:return
        # Old deep links never construct hidden event or statistics pages.
        if page=="stats" or (page=="actions" and action_filter=="errors"):
            page="diagnostics";action_filter=None
        index={"home":0,"settings":1,"actions":2,"commands":3,"workflows":4,"diagnostics":5,"about":7}.get(page,7)
        if page!="home" and hasattr(self,"window_guide") and not self.window_guide._clicking:
            self.window_guide.stop()
        self.last_frame=None
        self.ensure_page(index)
        self.page=page;self.stack.setCurrentIndex(index)
        feedback=getattr(self,"_reply_feedback",None)
        if feedback is not None:feedback.clear()
        if page=="home":
            sidebar_refresh=getattr(self,"_refresh_request_sidebar",None)
            if sidebar_refresh:sidebar_refresh()
        for k,b in self.nav_buttons.items():b.setChecked(k==page)
        if page=="actions":
            if action_filter is not None:self._switch_action_tab({"reminders":0,"rules":1,"alarms":2}.get(action_filter,0))
            else:self._refresh_action_tab()
        elif page=="settings":self.settings_extra.scan_once()
        self._sync_render_timer()
    def show_full(self):
        mini=getattr(self,"_mini_mode",None)
        if mini is not None:mini.dismiss()
        # Reopen the current page, not a different dashboard. Hidden/maximized
        # windows retain their state; only an explicit mini session is restored.
        if self._pre_mini_size is not None:
            geometry=self._pre_mini_geometry
            maximized=self._pre_mini_maximized
            self.window.showNormal()
            if geometry is not None and geometry.isValid():
                self.window.setGeometry(geometry)
            else:self.window.resize(self._pre_mini_size)
            self._pre_mini_size=None;self._pre_mini_geometry=None;self._pre_mini_maximized=False
            self.window.clamp_to_work_area()
            if maximized:self.window.showMaximized()
        elif self.window.isMinimized():
            if self.window.isMaximized():self.window.showMaximized()
            else:self.window.showNormal()
            self.window.clamp_to_work_area()
        else:
            self.window.show()
            self.window.clamp_to_work_area()
        # Best-effort Qt activation only from the explicit open/restore action.
        self.window.raise_();self.window.activateWindow()
    def show_fullscreen(self):
        """Explicit full-screen voice request: restore the full view, maximize it."""
        self.show_full()
        if isValid(self.window):self.window.showMaximized()

    def show_mini(self):
        # A separate companion surface keeps the full window's layout, tab and geometry intact.
        if self._shutting_down:return
        from .qt_mini_mode import MiniMode
        controller=getattr(self,"_mini_mode",None)
        if controller is None:self._mini_mode=controller=MiniMode(self)
        controller.open()
    def _install_tray(self):
        # Keep isolated layout/visual tests free from real notification-area effects.
        if self.steam_mode or os.environ.get("JARVIS_QT_NO_RENDER")=="1" or os.environ.get("JARVIS_QT_SMOKE")=="1":return
        try:
            if not QSystemTrayIcon.isSystemTrayAvailable():return
            self._tray=QSystemTrayIcon(self._application_icon,self.window);self._tray.setToolTip("JARVIS")
            menu=QMenu(self.window)
            menu.addAction("\u041e\u0442\u043a\u0440\u044b\u0442\u044c",self.show_full)
            menu.addAction("\u041c\u0438\u043d\u0438-\u043e\u043a\u043d\u043e",self.show_mini)
            menu.addAction("\u0421\u0432\u0435\u0440\u043d\u0443\u0442\u044c",self.to_hud)
            menu.addSeparator();menu.addAction("\u0412\u044b\u0445\u043e\u0434",self.quit)
            self._tray.setContextMenu(menu);self._tray_menu=menu
            self._tray.activated.connect(self._tray_activated);self._tray.show()
        except (OSError,RuntimeError):
            self._tray=None
    def _tray_activated(self,reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,QSystemTrayIcon.ActivationReason.DoubleClick):self.show_full()
    def _can_hide_to_tray(self):
        return bool(not self.steam_mode and self._tray is not None and self._tray.isVisible() and QSystemTrayIcon.isSystemTrayAvailable())
    def _close_to_tray(self):
        if not self._shutting_down and self._can_hide_to_tray():
            self.window.hide();return True
        return False
    def to_hud(self):
        mini=getattr(self,"_mini_mode",None)
        if mini is not None:mini.dismiss()
        if self._can_hide_to_tray():self.window.hide()
        else:self.window.showMinimized()
    def quit(self):
        vision=getattr(self,"_vision_mode",None)
        if vision is not None:vision.leave(notify=False)
        mini=getattr(self,"_mini_mode",None)
        if mini is not None:mini.dismiss()
        self._shutting_down=True
        feedback=getattr(self,"_reply_feedback",None)
        if feedback is not None:feedback.close()
        controller=getattr(self,"glass_interactions",None)
        if controller is not None and isValid(controller):controller.close()
        if self._tray is not None:self._tray.hide()
        self.render_timer.stop()
        self.window.close()
        self.app.quit()
    def apply_palette(self):
        controller=getattr(self,"glass_interactions",None)
        if controller is not None and isValid(controller):controller.stop()
        if self.preview_theme=="custom":
            theme.use(self.profile.get("theme",voice.opt("theme","classic")))
        qt_colors.configure(self.preview_theme)
        self.window.setStyleSheet(qt_colors.style(GRAPHITE_STYLE + """
            QLabel#brand{font-size:26px;font-weight:700;color:#ecf5fa;}
            QLabel#brandMark{font-size:40px;font-weight:600;color:#55dbe9;}
            QLabel#title{font-size:31px;font-weight:700;color:#ecf5fa;}
            QLabel#panelTitle{font-size:19px;font-weight:650;color:#ecf5fa;}
            QLabel#status{font-size:19px;font-weight:650;color:#ecf5fa;}
            QLabel#technical{font-family:Consolas;font-size:11px;color:#7da3b9;}
            QLabel#micro{font-size:12px;color:#9bb2c5;}
            QLabel#signal{font-size:13px;font-weight:600;color:#66e5bc;}
            QWidget#localCard{background:#102333;border:1px solid #315363;border-radius:4px;}
            QWidget#chatCard{background:#0e1b29;border:1px solid #37596d;border-radius:5px;}
            QWidget#commandDock{background:#0e1b29;border-top:1px solid #37596d;}
            QPushButton#nav{font-size:15px;text-align:left;padding:10px 12px;border:1px solid transparent;background:transparent;color:#9bb2c5;}
            QPushButton#nav:checked{background:#142b3c;color:#a5faff;border:1px solid #315363;border-left:3px solid #55dbe9;}
            QPushButton#nav:hover{background:#183348;}
            QPushButton#nav[compact="true"]{text-align:center;padding:4px;font-size:21px;}
            QPushButton#powerControl{color:#f5acb5;border:1px solid #684954;background:#28202d;}
            QPushButton#micControl{border:1px solid #315363;background:#142636;color:#a5faff;}
            QTextEdit#chat{background:#0a1724;border:1px solid #315363;}
            QTableWidget,QPlainTextEdit,QGraphicsView{background:#0a1724;border:1px solid #315363;border-radius:4px;color:#ecf5fa;selection-background-color:#204357;}
            QHeaderView::section{background:#142636;color:#a5faff;padding:7px;border:1px solid #263e50;}
            QScrollArea{border:none;background:transparent;}
            QScrollBar:horizontal{background:#0a1724;height:10px;border:0;}
            QScrollBar::handle:horizontal{background:#315363;min-width:28px;border-radius:3px;}
            QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal{width:0;}
            QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal{background:#0a1724;}
            QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:#0a1724;}
            
            QCheckBox{spacing:8px;color:#ecf5fa;}
            QCheckBox::indicator{width:15px;height:15px;border:1px solid #527586;background:#0b1b2b;border-radius:3px;}
            QCheckBox::indicator:checked{background:#55dbe9;border:1px solid #55dbe9;}
            
            """)+"QPushButton,QToolButton{outline:none;} QPushButton#sidebarProfileSettings{text-align:left;padding:0 10px;border-radius:13px;font-size:13px;font-weight:600;} QPushButton#sidebarInvite{padding:0 8px;border-radius:14px;font-size:12px;} QWidget#composerCapsule{border:2px solid transparent;}")
        qt_colors.refresh(self)
        self.design.palette()
        self.native_home.palette()
        page=getattr(self,"custom_command_page",None)
        if page is not None and isValid(page):
            getattr(page,"_refresh_reference_style",lambda:None)()
        self._refresh_vector_icons()
        controller=getattr(self,"glass_interactions",None)
        if controller is not None and isValid(controller):controller.sync()
        shell=getattr(self,"shell_backdrop",None)
        if shell is not None and isValid(shell):shell.invalidate_glass()
        dashboard=getattr(self,"dashboard",None)
        if dashboard is not None and isValid(dashboard):dashboard.invalidate_glass()
        for wrapper in self._pages.values():
            if isinstance(wrapper,ResponsivePageScroll) and isinstance(wrapper.widget(),GlassBackdrop):wrapper.widget().invalidate_glass()
    def _refresh_vector_icons(self):
        apply_brand_icon(self.brand_icon)
        apply_mic_icon(self.mic_dock,bool(self.off))
        apply_send_icon(self.send_button,icon_only=True)
        getattr(getattr(self,"copy_latest_button",None),"refresh_icon",lambda:None)()
        apply_system_icon(self.system_toggle,bool(getattr(self,"_monitor_expanded",False)))
        for key,button in self.nav_buttons.items():
            apply_nav_icon(button,key,self.nav_captions[key].split("   ",1)[1],bool(button.property("compact")))

    def _sync_theme_selector(self,key):
        panel=self.settings_extra
        if panel is not None:
            panel.refresh_theme_tiles()
            panel.refresh_mascots()
    def _settings_notice(self,message):
        if self.settings_extra is not None:self.settings_extra.message.setText(message)
        else:
            self.status_label.setText(message)
            getattr(self,"_sync_persona_detail",lambda:None)()
    def set_theme(self,name=None):
        from .appearance_choices import THEME_IDS,normalize_theme
        current=normalize_theme(self.preview_theme,self.profile.get("theme","classic"))
        chosen=THEME_IDS[(THEME_IDS.index(current)+1)%len(THEME_IDS)] if name is None else normalize_theme(name)
        try:
            voice.setopt("qt_nexus_theme",chosen)
        except (OSError,ValueError,RuntimeError):
            self._sync_theme_selector(current)
            self._settings_notice("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u0442\u0435\u043c\u0443.")
            return False
        self.preview_theme=chosen
        self.apply_palette();self._sync_theme_selector(chosen)
        return True

    def set_mascot(self,key):
        from .appearance_choices import MASCOT_IDS,MASCOT_PREFERENCE
        if key not in MASCOT_IDS:return False
        try:voice.setopt(MASCOT_PREFERENCE,key)
        except (OSError,ValueError,RuntimeError):
            self._settings_notice("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u043f\u0435\u0440\u0441\u043e\u043d\u0430\u0436\u0430.")
            return False
        self.mascot_id=key
        self.glass_orb.set_mascot(key)
        for name in ("_mini_mode","_vision_mode"):
            mode=getattr(self,name,None);orb=getattr(mode,"orb",None)
            if orb is not None and isValid(orb):orb.set_mascot(key)
        panel=getattr(self,"settings_extra",None)
        if panel is not None:getattr(panel,"refresh_mascots",lambda:None)()
        return True
    def set_ambient_sheen(self,enabled):
        previous=getattr(self,"_ambient_sheen_enabled",False)
        box=getattr(self.settings_extra,"ambient_sheen",None)
        if not save_option(enabled,previous,voice.setopt,box,self._settings_notice):return False
        self._ambient_sheen_enabled=enabled is True
        if isValid(self.dashboard):
            self.dashboard.configure_ambient(self._ambient_sheen_enabled,getattr(self,"_render_quality","auto"),read_reduced_motion(voice.opt))
        return True
    def set_workflow_node_status(self,node_id,status):
        if self.workflow_page:self.workflow_page.set_status(node_id,status)
