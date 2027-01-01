from PySide6.QtCore import Qt,QSize,QEvent
from PySide6.QtGui import QColor,QPainter,QRadialGradient
from PySide6.QtWidgets import QWidget,QHBoxLayout,QPushButton,QLineEdit,QLabel
from .qt_icons import vector_icon

class HomeSurface(QWidget):
    def __init__(self,parent):
        super().__init__(parent)
        self.light=False
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.lower()

    def paintEvent(self,event):
        p=QPainter(self)
        p.fillRect(self.rect(),QColor('#f2f2f7' if self.light else '#000000'))
        for x,y,size,c in ((.60,.22,.39,'#7b5cf0'),(.10,.87,.33,'#0a84ff')):
            g=QRadialGradient(self.width()*x,self.height()*y,self.width()*size)
            color=QColor(c)
            color.setAlpha(47 if self.light else 82)
            g.setColorAt(0,color)
            color.setAlpha(0)
            g.setColorAt(1,color)
            p.fillRect(self.rect(),g)
        p.end()

class HomeDesign:
    def __init__(self,u):
        self.u=u
        self.surface=HomeSurface(u.shell_backdrop)
        self.nav=u.nav_capsule_layout.parentWidget()
        self.wide=None
        self.buttons={}
        self.brand=QLabel('JARVIS    <small>v'+u._app_version+'</small>')
        self.brand.setFixedHeight(38)
        rail=u.history_sidebar_layout
        rail.setSpacing(3)
        rail.insertWidget(0,self.brand)
        for i,(key,button) in enumerate(u.nav_buttons.items()):
            b=QPushButton('  '+button.accessibleName())
            b.setObjectName('railLink')
            b.setIconSize(QSize(18,18))
            b.clicked.connect(lambda checked=False,k=key:u.go_page(k))
            rail.insertWidget(i+1,b)
            self.buttons[key]=b
        self.search=QLineEdit()
        self.search.setPlaceholderText('Поиск в истории')
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(34)
        rail.insertWidget(len(self.buttons)+1,self.search)
        v=u.history_sidebar_view
        self.search.textChanged.connect(self.filter)
        v.model.modelReset.connect(self.filter)
        v.model.rowsInserted.connect(self.filter)
        v.list.doubleClicked.connect(lambda index:u.command_input.setText(v.model.rows[index.row()].command))
        v.findChild(QLabel,'sectionTitle').hide()
        v.caption.hide()
        v.copy_button.hide()
        v.list.setToolTip('Двойной щелчок — вставить команду. Ctrl+C — скопировать.')
        self.flip=QPushButton()
        self.flip.setAccessibleName('Сменить тему')
        self.flip.setToolTip('Сменить тему')
        self.flip.clicked.connect(lambda:u.set_theme('b_dark' if u.preview_theme=='b_light' else 'b_light'))
        u.header_layout.insertWidget(1,self.flip)
        self.ai_button=QPushButton("ИИ ▾")
        self.ai_button.setObjectName("pill")
        self.ai_button.setMinimumHeight(36)
        self.ai_button.setToolTip("Выбрать режим ИИ · Ctrl+J")
        self.ai_button.setAccessibleName("Выбрать режим ИИ")
        self.ai_button.clicked.connect(lambda:u.local_dialog.menu(self.ai_button))
        u.header_layout.insertWidget(1,self.ai_button)
        self.quick=QWidget();self.quick.setObjectName('quickChips')
        box=QHBoxLayout(self.quick)
        box.setContentsMargins(0,2,0,4)
        box.addStretch()
        for text in ('Который час?','Поставь таймер','Покажи погоду'):
            b=QPushButton(text)
            b.clicked.connect(lambda checked=False,t=text:self.run(t))
            box.addWidget(b)
        box.addStretch()
        host=u.home.layout()
        host.insertWidget(host.count()-1,self.quick)
        self.dock=u.composer.parentWidget()
        self.stop=u.command_dock_layout.itemAt(2).widget()
        self.stop.setToolTip('Остановить выполнение')
        self.stop.setAccessibleName('Стоп')
        self.stop.setText('■')
        u.home_header.installEventFilter(u.chrome)
        u.shell_backdrop.installEventFilter(u.chrome)
        u.stack.currentChanged.connect(lambda *_:self.resize(u.window.width(),u.window.height()))
        u.sidebar_profile.layout().insertWidget(0,u.sidebar_profile.invite_button)
        u.command_input.setPlaceholderText('Введите команду или задайте вопрос…')

    def run(self,t):
        u=self.u
        if u.command_input.text().strip():
            u.command_input.setFocus()
            return
        u.command_input.setText(t)
        u.send(command_only=True)

    def filter(self,*_):
        v=self.u.history_sidebar_view
        query=self.search.text().strip().casefold()
        for i,r in enumerate(v.model.rows):
            v.list.setRowHidden(i,query not in r.command.casefold())

    def resize(self,w,h):
        u=self.u
        wide=w>=980 and u.stack.currentWidget() is u.home
        self.surface.resize(w,h)
        self.surface.setVisible(u.stack.currentWidget() is u.home)
        span=min(258,round(w*.215))
        if self.wide!=wide:
            self.wide=wide
            if wide:
                u.home_split.removeWidget(u.history_scroll)
                u.history_scroll.setParent(u.shell_backdrop)
                u.history_scroll.show()
            else:
                u.home_split.insertWidget(0,u.history_scroll)
                u.history_scroll.setVisible(u._history_compact_open if w<980 else u._history_wide_open)
            for b in [self.brand,*self.buttons.values()]:b.setVisible(wide)
            self.nav.setVisible(not wide)
        u.shell_backdrop.layout().setContentsMargins(span+12 if wide else 0,0,0,0)
        if wide:
            u.history_scroll.setFixedWidth(span)
            u.history_scroll.setGeometry(12,12,span,h-24)
            u.history_scroll.raise_()
            u.history_scroll.show()
        for b in self.buttons.values():b.setFixedHeight(max(26,min(36,(h-312)//10)))
        u.brand_icon.setVisible(not wide and w>=390)
        u.brand_name.setVisible(not wide and w>=880)
        u.history_toggle.setVisible(not wide)
        u.header_title.hide()
        u.header_local_hint.setVisible(wide)
        u.off_button.setVisible(not wide)
        u.exit_control.setVisible(not wide)
        self.flip.setVisible(w>=680)
        self.quick.setVisible(w>=550 and h>=535)
        u.header_layout.setContentsMargins(24 if wide else 8,4,12,4)
        if wide:
            u.header_layout.removeWidget(u.header_local_hint)
            u.header_layout.insertWidget(0,u.header_local_hint)
            if not hasattr(self,'spacer'):
                u.header_layout.insertStretch(1,1)
                self.spacer=True
            u.header_layout.removeWidget(self.flip)
            u.header_layout.insertWidget(2,self.flip)
            u.header_layout.insertWidget(2,self.ai_button)
        margin=max(10,(w-(span+12 if wide else 0)-760)//2)
        u.command_dock_layout.setContentsMargins(8,5,8,5)
        u.home.layout().setAlignment(self.dock,Qt.AlignHCenter)
        self.dock.setFixedWidth(max(260,w-(span+12 if wide else 0)-2*margin))
        u.command_input.setPlaceholderText('Команда…' if w<550 else 'Введите команду или задайте вопрос…')
        u.persona_version.setVisible(False)
        u.hero_hint.setText('Нажмите на сферу, чтобы '+('включить' if u.off else 'выключить')+' микрофон')
        u.persona_name.setStyleSheet('font-size:27px;font-weight:700')
        u.home.layout().setContentsMargins(0,12 if h>=700 else 0,0,12 if h>500 else 3)

    def palette(self):
        u=self.u
        light=u.preview_theme=='b_light'
        self.surface.light=light
        self.surface.update()
        ink,dim,edge,glass,chip=('#111113','#5f5f67','#dedee6','rgba(255,255,255,190)','#e5e5ea') if light else ('#ffffff','#a1a1aa','#343438','rgba(34,34,39,195)','#2c2c30')
        self.brand.setStyleSheet(f'font-size:19px;font-weight:700;color:{ink};padding-left:8px')
        u.history_sidebar.setStyleSheet(f'QWidget#conversationSidebar{{background:{glass};border:1px solid transparent;border-radius:26px;}}')
        u.history_scroll.setStyleSheet('QScrollArea{background:transparent;border:none}')
        self.search.setStyleSheet(f'background:{chip};color:{ink};border:none;border-radius:11px;padding:0 10px;font-size:13px;')
        for k,b in self.buttons.items():
            b.setIcon(vector_icon(k,'nav',18))
            bg='#0071e3' if k=='home' else 'transparent'
            fg='white' if k=='home' else ink
            b.setStyleSheet(f'QPushButton{{background:{bg};color:{fg};text-align:left;border:none;border-radius:11px;padding:0 10px;font-size:14px;min-height:0;}} QPushButton:hover{{background:{chip};color:{ink}}}')
        from PySide6.QtGui import QIcon,QPixmap,QPen
        import math
        pix=QPixmap(48,48)
        pix.fill(Qt.transparent)
        paint=QPainter(pix)
        paint.setRenderHint(QPainter.Antialiasing)
        paint.setPen(QPen(QColor(ink),3))
        paint.drawEllipse(15,15,18,18)
        for i in range(8):
            x,y=math.cos(i*math.pi/4),math.sin(i*math.pi/4)
            paint.drawLine(round(24+x*14),round(24+y*14),round(24+x*20),round(24+y*20))
        paint.end()
        self.flip.setIcon(QIcon(pix))
        self.flip.setIconSize(QSize(22,22))
        self.flip.setFixedSize(42,42)
        u.command_input.setStyleSheet(f"color:{ink};placeholder-text-color:{dim};background:transparent;border:none;")
        pill=f'background:{glass};color:{ink};border:1px solid {edge};border-radius:19px;padding:0 14px;font-size:14px;'
        from . import qt_colors
        self.flip.setStyleSheet(qt_colors.flat_button_rims('QPushButton{'+pill+'padding:0;font-size:21px;}'))
        self.quick.setStyleSheet(qt_colors.flat_button_rims('QWidget#quickChips{background:transparent;} QPushButton{'+pill+'min-height:38px;} QPushButton:hover{background:#0071e3;color:white;}'))
        u.header_local_hint.setText('●   Локальный режим')
        u.header_local_hint.setStyleSheet(pill.replace("border:1px solid "+edge+";", "border:1px solid transparent;"))
        u.header_local_hint.setFixedHeight(42)
        u.header_local_hint.setAlignment(Qt.AlignCenter)
        self.dock.setStyleSheet('QWidget#commandDock{background:'+glass+';border-radius:27px;border:1px solid transparent;} QWidget#composerCapsule,QLineEdit#homeCommand{background:transparent;border:none;}')
        self.stop.setFixedSize(40,40)
        self.stop.setStyleSheet(f'background:{chip};color:{dim};border:none;border-radius:20px;padding:0;min-width:40px;min-height:40px;')
        u.sidebar_profile.invite_button.setStyleSheet('color:#0a84ff;background:transparent;border:none;text-align:left;padding:0 10px;')
        u.sidebar_profile.profile_button.setStyleSheet(f'color:{ink};background:transparent;border:none;text-align:left;padding:0 10px;font-weight:600')
        u.hero_hint.setStyleSheet(f'color:{dim};font-size:13px')
        u.chat.setStyleSheet('QFrame#transcriptTurn[speaker="user"]{background:#0071e3;border:none;border-radius:17px;} QFrame#transcriptTurn[speaker="jar"]{background:'+('#fff' if light else '#1c1c1e')+';border:none;border-radius:17px;} QLabel#transcriptText{color:'+ink+';background:transparent;font-size:16px;} QFrame[speaker="user"] QLabel#transcriptText{color:white;}')
