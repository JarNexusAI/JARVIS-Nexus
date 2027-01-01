"""Local-only Jar Nexus first-run guide. Nothing is committed before Finish."""
from __future__ import annotations
import copy,os,time
from PySide6.QtCore import Qt,QTimer,QSize
from PySide6.QtGui import QPainter,QFont
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QBoxLayout,QGridLayout,QLabel,
    QLineEdit,QPushButton,QCheckBox,QComboBox,QProgressBar,QStackedWidget,QScrollArea,QFrame,QSizePolicy)
from . import theme,qt_colors,voice,assistant_name as identity
from .onboarding import (ONBOARDING_VERSION,ONBOARDING_STEPS,ACTIVITY_OPTIONS,
    needs_onboarding,initial_onboarding_step,validate_name,selected_activities,ONBOARDING_RELEASE,valid_onboarding_draft)
from .appearance_choices import THEME_CHOICES,MASCOT_CHOICES,MASCOT_IDS,normalize_theme,normalize_mascot
from .qt_glass_background import GlassBackdrop
from .qt_reference_info import ThemeTile
from .qt_mascot_picker import MascotTile,MascotPreview
from .qt_minimal_core import CharacterCoreRenderer,CharacterPose,winter_character_pose

REFERENCE_THEMES=dict(THEME_CHOICES)
STEP_NAMES=("Знакомство","Конструктор","Помощник на экране","Интересы","Оформление","Готово")
# Pose offsets use the existing production animation timeline, not a new
# gesture engine or input state. Only this bounded, silent tutorial uses them.
DEMO_STAGES=(
    ("Моргание","idle",1.,.50,False),
    ("Подмигивание","idle",2.25,.60,False),
    ("Танец","idle",3.15,1.40,False),
    ("Поворот","idle",5.30,1.75,False),
    ("Поиск взглядом","idle",8.60,2.62,False),
    ("Слушаю","command_listening",0.,1.8,False),
    ("Думаю","thinking",0.,2.8,False),
    ("Отвечаю","speaking",0.,1.8,False),
    ("Сон","sleeping",0.,1.5,False),
    ("Замёрз","idle",16.15,1.3,True),
    ("Стряхиваю снег","idle",31.05,1.3,True),
)
DEMO_SECONDS=sum(x[3] for x in DEMO_STAGES)

def demo_frame(elapsed):
    t=max(0.,float(elapsed))
    for label,state,start,duration,winter in DEMO_STAGES:
        if t<duration:
            phase=t*5.
            return label,state,phase,winter_character_pose(state,start+t,phase,.45,"auto",winter)
        t-=duration
    return "Готов знакомиться","idle",0.,CharacterPose()

def label(text,role="secondary"):
    w=QLabel(text);w.setObjectName(role);w.setWordWrap(True);w.setTextFormat(Qt.TextFormat.PlainText);w.setMinimumWidth(0)
    return w

def card(title="",body=""):
    w=QWidget();w.setObjectName("card");w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
    layout=QVBoxLayout(w);layout.setContentsMargins(14,11,14,11);layout.setSpacing(6)
    if title:layout.addWidget(label(title,"sectionTitle"))
    if body:layout.addWidget(label(body))
    return w,layout

def center(w):
    row=QHBoxLayout();row.setContentsMargins(0,0,0,0);row.addStretch(1);row.addWidget(w,0);row.addStretch(1);return row

class AdaptiveGrid(QWidget):
    def __init__(self,minimum,maximum):
        super().__init__();self.setMinimumWidth(0);self.items=[];self.minimum=minimum;self.maximum=maximum;self.columns=0
        self.grid=QGridLayout(self);self.grid.setContentsMargins(0,0,0,0);self.grid.setSpacing(8)
    def add(self,w):
        self.items.append(w);self.reflow(True)
    def reflow(self,force=False):
        cols=max(1,min(self.maximum,(self.width()+8)//(self.minimum+8)))
        if cols==self.columns and not force:return
        for w in self.items:self.grid.removeWidget(w)
        for col in range(self.maximum):self.grid.setColumnStretch(col,1 if col<cols else 0)
        for i,w in enumerate(self.items):self.grid.addWidget(w,i//cols,i%cols)
        self.columns=cols
    def resizeEvent(self,event):super().resizeEvent(event);self.reflow()
    def minimumSizeHint(self):
        size=super().minimumSizeHint();size.setWidth(0);return size

class DemoOrb(QWidget):
    """One cached native character; at most 20 updates/sec and one short run."""
    def __init__(self,owner,caption,size=168,animate=True,selected=False,reveal=None):
        super().__init__();self.owner=owner;self.caption=caption;self.animate=animate;self.selected=selected;self.reveal=reveal;self.entrance_scale=1.;self._revealed_stage=None;self._motion_check=0.
        self.setFixedSize(size,size);self.renderer=CharacterCoreRenderer();self.started=None
        self.pose=CharacterPose();self.state="idle";self.phase=0.
        self.timer=QTimer(self);self.timer.setInterval(50);self.timer.timeout.connect(self.tick)
        self.setAccessibleName("Визуальная демонстрация персонажа Jar")
    def _stage_reveal(self,stage):
        if stage!=self._revealed_stage:
            self._revealed_stage=stage
            if self.reveal is not None:self.reveal(stage)
    def replay(self):
        self.stop();self.pose=CharacterPose();self.state="idle";self.phase=0.;self.entrance_scale=1.
        try:motion_allowed=voice.opt("reduced_motion",False) is False
        except (OSError,ValueError,RuntimeError):motion_allowed=False
        if self.animate and self.isVisible() and os.environ.get("JARVIS_QT_NO_RENDER")!="1" and motion_allowed:
            self.entrance_scale=.12;self._stage_reveal(0)
            self.caption.setText("Jar появляется…")
            self.started=time.monotonic();self._motion_check=self.started;self.timer.start()
        else:
            self._stage_reveal(2);self.caption.setText("Статичный предпросмотр")
        self.update()
    def stop(self):
        self.timer.stop();self.started=None
    def showEvent(self,event):
        super().showEvent(event)
        if self.animate:self.replay()
    def hideEvent(self,event):
        self.stop();self.entrance_scale=1.;self._stage_reveal(2);super().hideEvent(event)
    def tick(self):
        if not self.isVisible() or self.started is None:
            self.stop();self.entrance_scale=1.;self._stage_reveal(2);return
        now=time.monotonic()
        # A bounded, once-per-second accessibility refresh, not per-frame I/O.
        if now-self._motion_check>=1.:
            self._motion_check=now
            try:motion_allowed=voice.opt("reduced_motion",False) is False
            except (OSError,ValueError,RuntimeError):motion_allowed=False
            if not motion_allowed:
                self.stop();self.entrance_scale=1.;self.pose=CharacterPose();self._stage_reveal(2);self.caption.setText("Статичный предпросмотр");self.update();return
        elapsed=max(0.,now-self.started)
        if elapsed<.75:
            # Smooth appearance, transform a cached texture at its fixed size.
            u=min(1.,elapsed/.75);smooth=u*u*(3.-2.*u)
            self.entrance_scale=.12+.88*smooth;wanted="Jar появляется…"
        else:
            self.entrance_scale=1.
            self._stage_reveal(1 if elapsed<1.15 else 2)
            stage,self.state,self.phase,self.pose=demo_frame(elapsed-.75)
            wanted="Демонстрация · "+stage
        if self.caption.text()!=wanted:self.caption.setText(wanted)
        self.update()
        if elapsed>=DEMO_SECONDS+.75:self.stop();self._stage_reveal(2)
    def paintEvent(self,event):
        p=QPainter(self)
        try:
            theme_id=self.owner.preview_theme
            family="light" if theme_id=="b_light" else "blue" if theme_id=="nexus" else "dark"
            if self.entrance_scale!=1.:
                p.translate(self.width()/2,self.height()/2);p.scale(self.entrance_scale,self.entrance_scale);p.translate(-self.width()/2,-self.height()/2)
            self.renderer.draw(p,self.width(),self.height(),self.devicePixelRatioF(),family,
                qt_colors.glass_role("shine"),qt_colors.glass_role("focus"),self.state,self.phase,.45,True,True,"auto",False,self.pose,mascot=self.owner.mascot_id if self.selected else "sphere")
        finally:p.end()

class OnboardingWizard(GlassBackdrop):
    def __init__(self,name,profile,preview_theme="b_light",on_finish=None,parent=None,on_progress=None):
        super().__init__(parent);self.setObjectName("glassDashboard")
        self.profile=copy.deepcopy(profile) if isinstance(profile,dict) else {}
        self.should_show=needs_onboarding(name,self.profile);self.theme_id=normalize_theme(preview_theme,self.profile.get("theme","classic"))
        self.preview_theme=self.theme_id;self.mascot_id=normalize_mascot(voice.opt("qt_mascot","sphere"))
        self._on_finish=on_finish;self._on_progress=on_progress;self.finished=False;self.finishing=False;self._step=0
        self._start_name=str(name or self.profile.get("user_name") or "");self.activities={};self.theme_tiles={};self.mascot_tiles=[]
        self.setMinimumWidth(0);self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
        outer=QVBoxLayout(self);outer.setContentsMargins(24,16,24,14);outer.setSpacing(10)
        head=QHBoxLayout()
        brand=label("Jar Nexus","brand");brand.setStyleSheet("font-size:20px;font-weight:700;")
        head.addWidget(brand);head.addStretch(1)
        self.step_label=label("","sectionCaption");self.step_label.setWordWrap(False);self.step_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter);head.addWidget(self.step_label)
        outer.addLayout(head)
        self.progress=QProgressBar();self.progress.setRange(0,len(ONBOARDING_STEPS));self.progress.setTextVisible(False);self.progress.setFixedHeight(5)
        r=qt_colors.glass_role
        self.progress.setStyleSheet(f"QProgressBar{{background:{r('track')};border:none;border-radius:2px;}} QProgressBar::chunk{{background:{r('graph_primary')};border-radius:2px;}}")
        self.progress.setAccessibleName("Прогресс настройки");outer.addWidget(self.progress)
        self.stack=QStackedWidget();self.stack.setObjectName("chatCanvas");self.stack.setMinimumWidth(0);outer.addWidget(self.stack,1)
        draft=valid_onboarding_draft(self.profile.get("onboarding_draft")) if self.should_show else None
        if draft:
            self._start_name=draft.get("user_name",self._start_name)
            self.profile["activities"]=draft["activities"]
            self.theme_id=self.preview_theme=normalize_theme(draft.get("theme",self.theme_id))
            self.mascot_id=normalize_mascot(draft.get("mascot",self.mascot_id))
        self._welcome();self._constructor();self._companion();self._activity();self._appearance();self._final()
        if draft:
            try:person=identity.make(draft.get("assistant_name",identity.current.display),draft.get("assistant_alias",identity.current.alias))
            except ValueError:person=identity.current
            self.assistant_input.setCurrentText(person.display);self.alias_input.setText(person.alias)
        self.error=label("","sectionCaption");self.error.setStyleSheet("color:"+qt_colors.glass_role("red")+";");self.error.hide();outer.addWidget(self.error)
        footer=QHBoxLayout();self.back_button=QPushButton("Назад");self.back_button.setObjectName("pill");self.back_button.setMinimumHeight(40)
        self.back_button.clicked.connect(self.back);footer.addWidget(self.back_button);footer.addStretch(1)
        self.next_button=QPushButton("Далее");self.next_button.setObjectName("accent");self.next_button.setMinimumSize(126,40)
        self.next_button.clicked.connect(self.next);footer.addWidget(self.next_button);outer.addLayout(footer)
        start=initial_onboarding_step(self._start_name,self.profile)
        index=ONBOARDING_STEPS.index(start) if start in ONBOARDING_STEPS else 0
        if index>0 and validate_name(self.name_input.text())[1]:index=0
        if index>3 and not self.selected_activity_ids():index=3
        self._show_step(index)
    @property
    def current_step(self):return ONBOARDING_STEPS[self._step]
    def _page(self,title,subtitle):
        scroll=QScrollArea();scroll.setObjectName("glassHomeScroll");scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.viewport().setAutoFillBackground(False);scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body=QWidget();body.setObjectName("chatCanvas");body.setMinimumWidth(0)
        horizontal=QHBoxLayout(body);horizontal.setContentsMargins(0,0,0,0);horizontal.addStretch(1)
        content=QWidget();content.setObjectName("chatCanvas");content.setStyleSheet("QWidget#chatCanvas{background:transparent;}");content.setMinimumWidth(0);content.setMaximumWidth(1050);content.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        horizontal.addWidget(content,10);horizontal.addStretch(1)
        layout=QVBoxLayout(content);layout.setContentsMargins(6,6,6,8);layout.setSpacing(9)
        h=label(title,"heading");h.setStyleSheet("font-size:27px;font-weight:700;");layout.addWidget(h)
        desc=label(subtitle);desc.setStyleSheet("font-size:13px;");layout.addWidget(desc)
        scroll.setWidget(body);self.stack.addWidget(scroll)
        return layout
    def _welcome(self):
        layout=self._page("Давайте познакомимся","Ваш помощник Jar Nexus. Локальная настройка — без аккаунта и пароля.")
        hero,hero_layout=card();hero_layout.setSpacing(2)
        self.greeting=label("Привет! Я Jar","sectionTitle");self.greeting.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.greeting.setTextFormat(Qt.TextFormat.PlainText)
        self.greeting.setStyleSheet("background:"+qt_colors.glass_role("card_top")+";border-radius:18px;padding:8px 18px;font-size:17px;font-weight:600;")
        for w in (self.greeting,):
            policy=w.sizePolicy();policy.setRetainSizeWhenHidden(True);w.setSizePolicy(policy)
        hero_layout.addLayout(center(self.greeting))
        self.demo_caption=label("Визуальная демонстрация","sectionCaption");self.demo_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.demo=DemoOrb(self,self.demo_caption,size=140,reveal=self._welcome_reveal)
        hero_layout.addLayout(center(self.demo));hero_layout.addWidget(self.demo_caption)
        replay=QPushButton("Повторить знакомство");replay.setObjectName("pill");replay.setMaximumWidth(210);replay.clicked.connect(self.demo.replay)
        hero_layout.addLayout(center(replay));layout.addWidget(hero)
        self.capabilities=AdaptiveGrid(200,3)
        for title,body in (("01  Компьютер","Открывает приложения и управляет окнами."),("02  Браузер","Ищет видео, работает с поддерживаемым плеером."),("03  Ваши задачи","Помнит контекст, напоминает и выполняет сценарии.")):
            item,_=card(title,body);self.capabilities.add(item)
        policy=self.capabilities.sizePolicy();policy.setRetainSizeWhenHidden(True);self.capabilities.setSizePolicy(policy)
        layout.addWidget(self.capabilities)
        name,box=card("Как к вам обращаться?")
        self.name_input=QLineEdit(self._start_name);self.name_input.setMaxLength(30);self.name_input.setMinimumHeight(42);self.name_input.setPlaceholderText("Например, Алекс")
        self.name_input.setAccessibleName("Ваше имя");self.name_input.returnPressed.connect(self.next);self.name_input.textChanged.connect(self._greet)
        box.addWidget(self.name_input);layout.addWidget(name);self._greet(self.name_input.text());layout.addStretch(1)
    def _welcome_reveal(self,stage):
        # Only the tutorial decorations are staged; name and navigation remain
        # usable from the first frame. Retained space avoids layout jumps.
        if hasattr(self,"greeting"):self.greeting.setVisible(stage>=1)
        if hasattr(self,"capabilities"):self.capabilities.setVisible(stage>=2)
    def _greet(self,text):
        name,error=validate_name(text)
        self.greeting.setText("Привет, "+name+"! Я Jar" if not error else "Привет! Я Jar")
        if hasattr(self,"error") and not error and self.current_step=="welcome":self._set_error()
    def _constructor(self):
        layout=self._page("Создавайте свои команды","Конструктор — это схема: одна фраза запускает нужную последовательность действий.")
        example,box=card("Попробуйте на безопасном примере")
        top=QHBoxLayout();top.addWidget(label("Фраза запуска","fieldCaption"))
        mock=QLineEdit("Начни работу");mock.setReadOnly(True);top.addWidget(mock,1);box.addLayout(top)
        diagram=QHBoxLayout();diagram.setSpacing(8)
        for title,sub in (("01  Триггер","«Начни работу»"),("02  Действие","Открыть приложение")):
            item,_=card(title,sub);diagram.addWidget(item,1)
            if title.startswith("01"):diagram.addWidget(label("→","sectionTitle"))
        self.demo_arrow=label("→","sectionTitle");diagram.addWidget(self.demo_arrow)
        self.demo_step,_=card("03  Действие","Показать время")
        diagram.addWidget(self.demo_step,1);self.demo_step.hide();self.demo_arrow.hide()
        box.addLayout(diagram)
        controls=QHBoxLayout();self.demo_status=label("2 блока · учебная схема")
        self.demo_add=QPushButton("+ Добавить шаг");self.demo_add.setObjectName("accent");self.demo_add.setMinimumHeight(40)
        self.demo_add.clicked.connect(self._toggle_demo_step)
        controls.addWidget(self.demo_status,1);controls.addWidget(self.demo_add,0);box.addLayout(controls)
        layout.addWidget(example)
        steps=AdaptiveGrid(200,3)
        for n,title,body in (("1","Назовите фразу","Это то, что вы скажете Jar."),("2","Добавьте блоки","Выберите действия и соедините их."),("3","Тест → Сохранить","Проверьте схему и сохраните её.")):
            item,_=card(n+" · "+title,body);steps.add(item)
        layout.addWidget(steps);layout.addWidget(label("Учебные кнопки не выполняют действий на компьютере."));layout.addStretch(1)
    def _toggle_demo_step(self):
        show=self.demo_step.isHidden();self.demo_step.setVisible(show);self.demo_arrow.setVisible(show)
        self.demo_add.setText("Убрать шаг" if show else "+ Добавить шаг")
        self.demo_status.setText("3 блока · шаг добавлен" if show else "2 блока · учебная схема")
    def _companion(self):
        layout=self._page("Не нужно держать окно открытым","Когда приложение скрыто, компактный Jar остаётся рядом с вами у верхнего края экрана.")
        example,box=card("Рабочий экран · учебный макет")
        top=QHBoxLayout();top.addStretch(1)
        cue=label("Слушаю · пример","sectionCaption");orb=DemoOrb(self,cue,size=64,animate=False)
        top.addWidget(orb);top.addStretch(1);box.addLayout(top)
        cue.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addWidget(cue)
        self.demo_reply=label("Сейчас 14:30","sectionTitle")
        self.demo_reply.setStyleSheet("background:"+qt_colors.glass_role("card_top")+";border-radius:16px;padding:12px;")
        self.demo_reply.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addLayout(center(self.demo_reply))
        self.reply_toggle=QPushButton("Скрыть пример ответа");self.reply_toggle.setObjectName("pill");self.reply_toggle.clicked.connect(self._toggle_demo_reply)
        box.addLayout(center(self.reply_toggle));layout.addWidget(example)
        hints=AdaptiveGrid(200,3)
        for n,title,body in (("1","Позовите Jar","Сфера покажет, что он слушает."),("2","Выполните запрос","Статус меняется, ответ появляется в облачке."),("3","Управляйте","«Стоп» прерывает действие. Главное окно можно вернуть.")):
            item,_=card(n+" · "+title,body);hints.add(item)
        layout.addWidget(hints);layout.addWidget(label("Это пример интерфейса, а не активное управление рабочим экраном."));layout.addStretch(1)
    def _toggle_demo_reply(self):
        show=self.demo_reply.isHidden();self.demo_reply.setVisible(show)
        self.reply_toggle.setText("Скрыть пример ответа" if show else "Показать пример ответа")
    def _activity(self):
        layout=self._page("Что важно именно вам?","Отметьте подходящие направления. Любое из них можно изменить в настройках.")
        self.activity_grid=AdaptiveGrid(220,3);selected=selected_activities(self.profile)
        for key,title,desc in ACTIVITY_OPTIONS:
            row,box=card();check=QCheckBox(title);check.setObjectName("activityPill");check.setMinimumHeight(40);check.setChecked(key in selected)
            check.toggled.connect(lambda *_:self._clear_activity_error())
            box.addWidget(check);box.addWidget(label(desc));self.activities[key]=check;self.activity_grid.add(row)
        layout.addWidget(self.activity_grid)
        self.activity_count=label("","sectionCaption");layout.addWidget(self.activity_count);self._clear_activity_error();layout.addStretch(1)
    def _clear_activity_error(self):
        chosen=self.selected_activity_ids()
        if hasattr(self,"activity_count"):self.activity_count.setText(f"Выбрано: {len(chosen)} из {len(ACTIVITY_OPTIONS)}")
        if hasattr(self,"error") and self.current_step=="activity" and chosen:self._set_error()
    def _appearance(self):
        layout=self._page("Сделайте Jar своим","Тема, персонаж и слово вызова на одном экране. Всё применяется только после «Готово».")
        self.theme_grid=AdaptiveGrid(150,3)
        for key,title in THEME_CHOICES:
            tile=ThemeTile(key,title,lambda:self.theme_id,self.choose_theme);tile.setFixedHeight(72);tile.setStyleSheet("min-height:72px;max-height:72px;padding:0;")
            self.theme_grid.add(tile);self.theme_tiles[key]=tile
        layout.addWidget(self.theme_grid)
        layout.addWidget(label("Персонаж","sectionTitle"))
        self.mascot_preview=MascotPreview(self);self.mascot_preview.setFixedHeight(96);layout.addWidget(self.mascot_preview)
        self.mascot_grid=AdaptiveGrid(104,6)
        for key,title in MASCOT_CHOICES:
            tile=MascotTile(key,title,self);tile.setFixedHeight(78);tile.setStyleSheet("min-height:78px;max-height:78px;padding:0;")
            self.mascot_tiles.append(tile);self.mascot_grid.add(tile)
        layout.addWidget(self.mascot_grid)
        name,box=card("Имя обращения")
        row=QHBoxLayout();row.setSpacing(8)
        self.assistant_input=QComboBox();self.assistant_input.setEditable(True);self.assistant_input.setInsertPolicy(QComboBox.InsertPolicy.NoInsert);self.assistant_input.setCompleter(None)
        self.assistant_input.addItems(identity.PRESETS);self.assistant_input.setCurrentText(identity.current.display);self.assistant_input.setAccessibleName("Слово вызова ассистента")
        self.alias_input=QLineEdit(identity.current.alias);self.alias_input.setAccessibleName("Дополнительное произношение");self.alias_input.setPlaceholderText("Произношение (необязательно)")
        for widget in (self.assistant_input,self.alias_input):
            widget.setMinimumWidth(0);widget.setMinimumHeight(39);widget.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed);row.addWidget(widget,1)
        self.assistant_input.currentTextChanged.connect(lambda *_:self.alias_input.clear())
        self.alias_input.textChanged.connect(lambda *_:self._clear_wake_error())
        box.addLayout(row);box.addWidget(label("Например: «Аска» — имя, которым вы вызовете Jar. Надпись Jar в интерфейсе не изменится."))
        layout.addWidget(name);layout.addStretch(1)
    def _clear_wake_error(self):
        if hasattr(self,"error") and self.current_step=="appearance":
            try:identity.make(self.assistant_input.currentText(),self.alias_input.text())
            except ValueError:return
            self._set_error()
    def choose_theme(self,key):
        if key not in REFERENCE_THEMES:return False
        self.theme_id=self.preview_theme=key
        for tile in self.theme_tiles.values():tile.update()
        self.mascot_preview.update()
        for tile in self.mascot_tiles:tile.update()
        return True
    def set_mascot(self,key):
        if key not in MASCOT_IDS:return False
        self.mascot_id=key;self.mascot_preview.update()
        for tile in self.mascot_tiles:tile.refresh()
        return True
    def _final(self):
        layout=self._page("Спасибо, что выбираете Jar Nexus!","Мы рады, что вы здесь.")
        panel,box=card();caption=label("","sectionCaption");orb=DemoOrb(self,caption,size=174,animate=False,selected=True)
        box.addLayout(center(orb))
        self.review_label=label("","sectionTitle");self.review_label.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addWidget(self.review_label)
        quote=label("Это лишь начало нашей истории. Следите за обновлениями.","sectionTitle")
        quote.setAlignment(Qt.AlignmentFlag.AlignCenter);quote.setStyleSheet("font-size:20px;font-weight:600;");box.addWidget(quote)
        box.addWidget(label("Голос можно настроить позже: Настройки → Голос. Текущий вариант озвучки сохраняется."))
        layout.addWidget(panel);layout.addStretch(1)
    def selected_activity_ids(self):return [key for key,button in self.activities.items() if button.isChecked()]
    def _set_error(self,text=""):
        self.error.setText(str(text or ""));self.error.setVisible(bool(text))
    def _show_step(self,index):
        self._step=max(0,min(len(ONBOARDING_STEPS)-1,index));self.stack.setCurrentIndex(self._step)
        self.progress.setValue(self._step+1);self.step_label.setText(f"{self._step+1} / {len(ONBOARDING_STEPS)}  •  {STEP_NAMES[self._step]}")
        self.back_button.setEnabled(self._step>0 and not self.finishing and not self.finished)
        self.next_button.setText("Готово" if self.current_step=="finish" else "Далее");self.next_button.setEnabled(not self.finishing and not self.finished)
        self._set_error()
        if self.current_step=="finish":
            person,_=validate_name(self.name_input.text());mascot=dict(MASCOT_CHOICES)[self.mascot_id]
            self.review_label.setText(f"{person} · {self.assistant_input.currentText()} · {REFERENCE_THEMES[self.theme_id]} · {mascot}")
    def _persist_progress(self):
        # Only a bounded draft, never active user settings or live identity.
        if not callable(self._on_progress):return
        draft={"release":ONBOARDING_RELEASE,"step":self.current_step,"user_name":self.name_input.text(),
            "activities":self.selected_activity_ids(),"theme":self.theme_id,"mascot":self.mascot_id,
            "assistant_name":self.assistant_input.currentText(),"assistant_alias":self.alias_input.text()}
        try:result=self._on_progress(valid_onboarding_draft(draft))
        except (OSError,ValueError,RuntimeError):result=False
        if result is False:self._set_error("Не удалось сохранить черновик. Можно продолжить настройку.")
    def back(self,*_):
        if self.finishing or self.finished or self._step==0:return False
        self._show_step(self._step-1);self._persist_progress();return True
    def next(self,*_):
        if self.finishing or self.finished:return False
        if self.current_step=="welcome":
            name,error=validate_name(self.name_input.text())
            if error:self._set_error(error);return False
            self.name_input.setText(name)
        if self.current_step=="activity" and not self.selected_activity_ids():
            self._set_error("Выберите хотя бы одну деятельность.");return False
        if self.current_step=="appearance":
            try:person=identity.make(self.assistant_input.currentText(),self.alias_input.text())
            except ValueError as e:self._set_error(str(e));return False
            self.assistant_input.setCurrentText(person.display);self.alias_input.setText(person.alias)
        if self.current_step=="finish":return self.finish()
        self._show_step(self._step+1);self._persist_progress();return True
    def finish(self):
        if self.current_step!="finish" or self.finishing or self.finished:return False
        name,error=validate_name(self.name_input.text());chosen=self.selected_activity_ids()
        if error:self._show_step(0);self._set_error(error);return False
        if not chosen:self._show_step(3);self._set_error("Выберите хотя бы одну деятельность.");return False
        if self.theme_id not in REFERENCE_THEMES or self.mascot_id not in MASCOT_IDS:
            self._show_step(4);self._set_error("Выберите тему и персонажа.");return False
        try:person=identity.make(self.assistant_input.currentText(),self.alias_input.text())
        except ValueError as e:self._show_step(4);self._set_error(str(e));return False
        if not callable(self._on_finish):self._set_error("Сохранение недоступно.");return False
        payload={"assistant_name":person.display,"assistant_alias":person.alias,"qt_mascot":self.mascot_id,"user_name":name,
            "activity":chosen[0],"activities":chosen,"theme":theme.resolve(self.profile.get("theme","classic")),
            "voice_profile":"jarvis","onboarding_started":False,"onboarding_step":"","onboarding_complete":True,"onboarding_version":ONBOARDING_VERSION,"onboarding_release":ONBOARDING_RELEASE}
        self.finishing=True;self.back_button.setEnabled(False);self.next_button.setEnabled(False)
        try:result=self._on_finish(copy.deepcopy(payload),self.theme_id)
        except Exception:result=False
        if result is False or isinstance(result,str):
            self.finishing=False;self.back_button.setEnabled(True);self.next_button.setEnabled(True)
            self._set_error(result if isinstance(result,str) and result else "Не удалось сохранить профиль. Повторите.");return False
        self.finishing=False;self.finished=True;self._set_error();return True

def create_onboarding(name,profile,preview_theme="b_light",on_finish=None,parent=None,on_progress=None):
    if not needs_onboarding(name,profile):return None
    return OnboardingWizard(name,profile,preview_theme,on_finish,parent,on_progress)
