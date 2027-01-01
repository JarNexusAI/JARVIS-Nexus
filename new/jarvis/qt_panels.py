"""Qt panels using the existing local settings, diagnostic and activity backends."""
from __future__ import annotations
import os,threading
from shiboken6 import isValid
from PySide6.QtCore import Qt, QTimer, QRectF
from PySide6.QtGui import QTextOption,QTextCursor,QTextCharFormat,QFont,QColor,QPainter,QPen,QBrush
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QComboBox,QCheckBox,
    QTextEdit,QTableWidget,QTableWidgetItem,QMessageBox,QGridLayout,QSizePolicy,QHeaderView,QStyledItemDelegate,QStyleOptionViewItem,QStyle,QApplication)
from . import voice,browser,action_center,activity_stats,diagnostics,workflows
from .onboarding import ACTIVITY_OPTIONS,selected_activities
from .endpoint_mode import ENV_KEY,resolve_phrase_end_mode,bundled_endpoint_config
from . import qt_colors

class ResponsiveGrid(QWidget):
    """Reflow existing widgets in-place without recreating them or their signals."""

    def __init__(self, min_item_width=220, max_columns=2, parent=None):
        super().__init__(parent)
        self.setObjectName("profileField")
        self.min_item_width=min_item_width
        self.max_columns=max_columns
        self._widgets=[]
        self.columns=0
        self.grid=QGridLayout(self)
        self.grid.setContentsMargins(0,0,0,0)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(10)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)

    def append(self, widget):
        self._widgets.append(widget)
        self._reflow(force=True)

    def _reflow(self, force=False):
        width=max(1,self.contentsRect().width())
        gap=self.grid.horizontalSpacing()
        cols=max(1,min(self.max_columns,(width+gap)//(self.min_item_width+gap)))
        if not force and cols==self.columns:
            return
        for widget in self._widgets:
            self.grid.removeWidget(widget)
        for i in range(self.max_columns):
            self.grid.setColumnStretch(i,1 if i<cols else 0)
        for index,widget in enumerate(self._widgets):
            self.grid.addWidget(widget,index//cols,index%cols)
        self.columns=cols
        self.updateGeometry()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._reflow()

    def minimumSizeHint(self):
        # Never force the outer responsive page to stay at the previous grid width.
        result=super().minimumSizeHint()
        result.setWidth(0)
        return result


class CompactReportGrid(ResponsiveGrid):
    """Natural-width report capsules with the same responsive grid contract."""
    def append(self,widget):
        widget.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed)
        widget.setMinimumHeight(44)
        super().append(widget)

    def _reflow(self,force=False):
        previous=self.columns
        super()._reflow(force)
        if force or previous!=self.columns:
            for i in range(self.max_columns):self.grid.setColumnStretch(i,0)
            # Spare space follows the actions; never stretches their hit boxes
            # to fill half a desktop. Narrow pages still reflow as before.
            self.grid.setColumnStretch(self.max_columns,1)


def _fit_combo(combo):
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(8)
    combo.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
    return combo


def _section(title, caption=None, badge=None):
    """Use a shared glass surface, not a per-page hard-coded stylesheet."""
    card=QWidget();card.setObjectName("card")
    card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
    card.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
    contents=QVBoxLayout(card);contents.setContentsMargins(14,14,14,14);contents.setSpacing(10)
    heading=QLabel(title);heading.setObjectName("sectionTitle");heading.setWordWrap(True)
    header=QHBoxLayout();header.setSpacing(8);header.addWidget(heading,1)
    if badge:
        chip=QLabel(badge);chip.setObjectName("statusPill");chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(chip,0,Qt.AlignmentFlag.AlignTop)
    contents.addLayout(header)
    if caption:
        description=QLabel(caption);description.setObjectName("sectionCaption");description.setWordWrap(True)
        contents.addWidget(description)
    return card,contents


def _field(grid, label, control):
    field=QWidget();field.setObjectName("profileField")
    layout=QVBoxLayout(field)
    layout.setContentsMargins(0,0,0,0)
    layout.setSpacing(5)
    label.setWordWrap(True);label.setObjectName("fieldCaption")
    layout.addWidget(label)
    _fit_combo(control);control.setAccessibleName(label.text());control.setToolTip(label.text())
    layout.addWidget(control)
    grid.append(field)
    return control


def _report_text(text):
    text.setReadOnly(True);text.setObjectName("reportText");text.setTabChangesFocus(True)
    text.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
    text.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    text.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    text.setMinimumWidth(0)
    text.setMinimumHeight(150)
    text.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
    return text



def _compact_action_row(layout,widgets):
    # Use natural-width capsules on spacious cards; existing child component
    # responsive direction changes and confirmation/state wiring remain intact.
    for i,widget in enumerate(widgets):
        layout.setStretch(i,0)
        widget.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed)
        widget.setMinimumHeight(44)
    layout.addStretch(1)


class SettingsExtras(QWidget):
    def __init__(self,ui):
        super().__init__();self.setObjectName("settingsRoot");self.ui=ui;self.scanning=False;self.loaded=False;self.data_loaded=False
        box=QVBoxLayout(self);box.setContentsMargins(0,0,0,0);box.setSpacing(8)
        card,controls=_section("\u041e\u0444\u043e\u0440\u043c\u043b\u0435\u043d\u0438\u0435",
            "\u0422\u0435\u043c\u0430 \u0438 \u043f\u0435\u0440\u0441\u043e\u043d\u0430\u0436. \u0418\u0437\u043c\u0435\u043d\u0435\u043d\u0438\u044f \u043f\u0440\u0438\u043c\u0435\u043d\u044f\u044e\u0442\u0441\u044f \u0441\u0440\u0430\u0437\u0443.")
        self.appearance_card=card;box.addWidget(card)
        from .qt_reference_info import ReferenceToolbar,ThemeTile,LiveSignal,decorate,add_header
        decorate(card,panel=True);add_header(controls,"moon")
        previews=ResponsiveGrid(150,3);previews.grid.setHorizontalSpacing(9);previews.grid.setVerticalSpacing(7)
        controls.addWidget(previews)
        self.theme_tiles=[]
        from .appearance_choices import THEME_CHOICES,MASCOT_CHOICES
        for key,title in THEME_CHOICES:
            tile=ThemeTile(key,title,lambda:ui.preview_theme,ui.set_theme)
            tile.setProperty("appearancePreview","theme")
            self.theme_tiles.append(tile);previews.append(tile)
        controls.addWidget(QLabel("\u041f\u0435\u0440\u0441\u043e\u043d\u0430\u0436"))
        from .qt_mascot_picker import MascotPreview,MascotTile
        self.mascot_preview=MascotPreview(ui);controls.addWidget(self.mascot_preview)
        mascots=ResponsiveGrid(100,6);mascots.grid.setHorizontalSpacing(7);mascots.grid.setVerticalSpacing(7)
        self.mascot_tiles=[]
        for key,title in MASCOT_CHOICES:
            tile=MascotTile(key,title,ui);tile.setProperty("appearancePreview","mascot")
            self.mascot_tiles.append(tile);mascots.append(tile)
        controls.addWidget(mascots)
        # Wake word belongs beside the character. The same callback owns
        # validation/persistence and recognition-session invalidation.
        actions=getattr(ui,"act",None) or {}
        if callable(actions.get("on_assistant_name")):
            from .qt_assistant_name import NameEditor
            self.assistant_editor=NameEditor(actions["on_assistant_name"],ui.refresh_assistant_name)
            controls.addWidget(self.assistant_editor)
        from jarvis.qt_ambient_dashboard import make_option
        self.ambient_sheen=make_option(getattr(ui,"_ambient_sheen_enabled",False),getattr(ui,"set_ambient_sheen",None))
        controls.addWidget(self.ambient_sheen)
        # Optional Qt-only controls. A missing read callback cannot imply
        # readiness or allow a write; no OS access is performed by this view.
        read=actions.get("on_quiet_state")
        self.quiet_mode=None
        if callable(read):
            from .qt_quiet_mode import QuietModePanel
            self.quiet_mode=QuietModePanel(read_state=read,
                disable_exact=actions.get("on_quiet_disable"),
                restore_exact=actions.get("on_quiet_restore"))
            _compact_action_row(self.quiet_mode.controls,(self.quiet_mode.duration,
                self.quiet_mode.disable_button,self.quiet_mode.restore_button))
            self.quiet_mode_card=self.quiet_mode
        else:
            self.quiet_mode_card,_=_section("\u0422\u0438\u0445\u0438\u0439 \u0440\u0435\u0436\u0438\u043c Windows",
                "\u0423\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0435 \u0443\u0432\u0435\u0434\u043e\u043c\u043b\u0435\u043d\u0438\u044f\u043c\u0438 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u043e.")
        self.system_cards=[self.quiet_mode_card]
        from .qt_desktop_fixture_panel import DesktopFixturePanel
        self.desktop_fixture_panel=DesktopFixturePanel()
        decorate(self.desktop_fixture_panel,panel=True)
        self.system_cards.append(self.desktop_fixture_panel)
        if getattr(ui,"local_dialog",None):
            from .qt_qwen import QwenPanel
            self.qwen_card=QwenPanel(ui.local_dialog)
            decorate(self.qwen_card,panel=True)
            self.system_cards.insert(0,self.qwen_card)
        for system_card in self.system_cards:
            box.addWidget(system_card)
        card,controls=_section("\u0413\u043e\u043b\u043e\u0441 \u0438 \u0443\u0441\u0442\u0440\u043e\u0439\u0441\u0442\u0432\u0430",
            "\u041f\u0430\u0443\u0437\u0430 \u043f\u043e\u0441\u043b\u0435 \u0444\u0440\u0430\u0437\u044b, \u0440\u0430\u0441\u043f\u043e\u0437\u043d\u0430\u0432\u0430\u043d\u0438\u0435 \u0438 \u0430\u0443\u0434\u0438\u043e\u0432\u044b\u0445\u043e\u0434.")
        self.voice_card=card;box.addWidget(card);decorate(card,spot=True)
        add_header(controls,"volume")
        self.signal_view=LiveSignal(ui);controls.addWidget(self.signal_view)
        from .qt_silero import SileroPanel
        self.silero_panel=SileroPanel();controls.addWidget(self.silero_panel)
        self.device_grid=ResponsiveGrid(260,2);controls.addWidget(self.device_grid)
        label=QLabel("Задержка завершения фразы");self.mode=QComboBox()
        self.mode.addItem("Адаптивная · быстрый отклик","adaptive")
        self.mode.addItem("Адаптивная · баланс","adaptive_safe")
        self.mode.addItem("Фиксированная пауза","fixed")
        self.endpoint_config=bundled_endpoint_config()
        effective_mode=resolve_phrase_end_mode(self.endpoint_config,voice.opt,os.environ)
        self._mode_saved=effective_mode
        self.mode.setCurrentIndex(self.mode.findData(effective_mode));_field(self.device_grid,label,self.mode)
        self.mode_override=ENV_KEY in os.environ
        self.mode.setEnabled(not self.mode_override)
        self.mode.setToolTip("Режим задан при запуске и переопределяет настройки." if self.mode_override
                             else "Быстрый режим: 0,81–1,8 с. Баланс: 1,2–2,1 с с запасом после пауз внутри речи. "
                                  "Оба учитывают заданный предел; фиксированная использует заданную паузу. "
                                  "Баланс не определяет смысл фразы и не гарантирует отсутствие обрывов.")
        self.mode.currentIndexChanged.connect(self.change_mode)
        label=QLabel("\u041d\u0430\u0433\u0440\u0443\u0437\u043a\u0430 \u0440\u0430\u0441\u043f\u043e\u0437\u043d\u0430\u0432\u0430\u043d\u0438\u044f");self.thread_mode=QComboBox()
        for mode,title in ((None,"\u041f\u043e \u043a\u043e\u043d\u0444\u0438\u0433\u0443\u0440\u0430\u0446\u0438\u0438 (2 \u043f\u043e\u0442\u043e\u043a\u0430)"),("1","\u042d\u043a\u043e\u043d\u043e\u043c\u0438\u0447\u043d\u044b\u0439 (1)"),("2","\u0411\u044b\u0441\u0442\u0440\u044b\u0439 (2)"),("auto","\u0410\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0447\u0435\u0441\u043a\u0438")):
            self.thread_mode.addItem(title,mode)
        saved=voice.opt("tinyasr_thread_mode",None)
        self._thread_saved=str(saved) if not isinstance(saved,bool) and str(saved) in ("1","2","auto") else None
        self.thread_mode.setCurrentIndex(max(0,self.thread_mode.findData(self._thread_saved)))
        self.thread_mode.setToolTip("\u0418\u0437\u043c\u0435\u043d\u0435\u043d\u0438\u0435 \u043f\u043e\u0442\u043e\u043a\u043e\u0432 \u0432\u0441\u0442\u0443\u043f\u0438\u0442 \u0432 \u0441\u0438\u043b\u0443 \u043f\u043e\u0441\u043b\u0435 \u043f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u043a\u0430 JARVIS. 2 \u043f\u043e\u0442\u043e\u043a\u0430 \u043f\u043e\u043a\u0430\u0437\u0430\u043b\u0438 \u043b\u0443\u0447\u0448\u0443\u044e \u043c\u0435\u0434\u0438\u0430\u043d\u0443 \u043d\u0430 \u0442\u0435\u0441\u0442\u043e\u0432\u044b\u0445 \u0444\u0440\u0430\u0437\u0430\u0445.")
        _field(self.device_grid,label,self.thread_mode);self.thread_mode.currentIndexChanged.connect(self.change_threads)
        label=QLabel("Браузер");self.browsers=QComboBox();self.browser_grid=ResponsiveGrid(320,1);label.setText("Браузер");_field(self.browser_grid,label,self.browsers)
        label=QLabel("Аудиовыход");self.outputs=QComboBox();_field(self.device_grid,label,self.outputs)
        from . import chat_client
        label=QLabel("\u041a\u043b\u0438\u0435\u043d\u0442 \u0441\u0432\u044f\u0437\u0438");self.communication_client=QComboBox()
        self.communication_client.addItem("Discord","discord");self.communication_client.addItem("RustCord","rustcord")
        self._communication_saved=chat_client.preferred()
        self.communication_client.setCurrentIndex(self.communication_client.findData(self._communication_saved))
        self.communication_client.setToolTip("Discord / RustCord: \u0432\u044b\u0431\u043e\u0440 \u043a\u043b\u0438\u0435\u043d\u0442\u0430 \u0434\u043b\u044f \u0433\u043e\u043b\u043e\u0441\u043e\u0432\u044b\u0445 \u043a\u043e\u043c\u0430\u043d\u0434. RustCord: \u043d\u0435\u043a\u043e\u0442\u043e\u0440\u044b\u0435 \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u044f \u0442\u0440\u0435\u0431\u0443\u044e\u0442 \u0440\u0443\u0447\u043d\u043e\u0433\u043e \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u044f.")
        _field(self.device_grid,label,self.communication_client);self.communication_client.currentIndexChanged.connect(self.change_communication_client)
        self.browsers.currentIndexChanged.connect(lambda _:self.device_changed("browser",self.browsers))
        self.outputs.currentIndexChanged.connect(lambda _:self.device_changed("output",self.outputs))
        scan=QPushButton("Обновить список устройств");scan.setObjectName("pill");scan.clicked.connect(self.scan);self.scan_button=scan
        controls.addWidget(scan,0,Qt.AlignmentFlag.AlignLeft)
        if getattr(ui,"window_guide",None):
            ui.window_guide.add_settings(controls)
        self.browsers.setEnabled(False);self.outputs.setEnabled(False);self._device_saved={}
        from .qt_browser_extension import BrowserExtensionPanel
        self.extension_card=QWidget();self.extension_card.setObjectName("card")
        self.extension_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True);decorate(self.extension_card,panel=True)
        extension_layout=QVBoxLayout(self.extension_card);extension_layout.setContentsMargins(14,10,14,14);extension_layout.setSpacing(6)
        browser_title=QLabel("Браузер обычного режима");browser_title.setObjectName("sectionTitle")
        browser_heading=QHBoxLayout();browser_heading.setSpacing(7)
        from .qt_reference_info import Glyph
        browser_heading.addWidget(Glyph("window"));browser_heading.addWidget(browser_title,1);extension_layout.addLayout(browser_heading)
        browser_row=QHBoxLayout();browser_row.setSpacing(8);browser_row.addWidget(self.browser_grid,1)
        self.browser_scan_button=QPushButton("Обновить список");self.browser_scan_button.setObjectName("pill")
        self.browser_scan_button.setMinimumHeight(44);self.browser_scan_button.clicked.connect(self.scan)
        browser_row.addWidget(self.browser_scan_button,0,Qt.AlignmentFlag.AlignBottom);extension_layout.addLayout(browser_row)
        self.browser_extension=BrowserExtensionPanel()
        self.browser_extension.connect_button.setObjectName("pill")
        self.browser_extension.install_button.setProperty("referencePrimary",True)
        decorate(self.browser_extension.install_button,"plus")
        decorate(self.browser_extension.connect_button,"bolt")
        decorate(self.browser_extension.help_button,"help")
        decorate(self.browser_scan_button,"replay")
        add_header(self.browser_extension.layout(),"panel");extension_layout.addWidget(self.browser_extension)
        box.addWidget(self.extension_card)
        if self.mode_override:
            note=QLabel("Пауза задана параметром запуска. Обычный запуск снова использует настройки.")
            note.setObjectName("sectionCaption");note.setWordWrap(True);controls.addWidget(note)
        card,activity=_section("Деятельность","Выберите направления, которые вам интересны.","ПРОФИЛЬ")
        self.activity_card=card;box.addWidget(card);self.activity_grid=ResponsiveGrid(175,3);self.activity_grid.grid.setHorizontalSpacing(9);self.activity_grid.grid.setVerticalSpacing(9);activity.addWidget(self.activity_grid);self.activities={}
        decorate(card,panel=True);add_header(activity,"sliders")
        header=activity.itemAt(0).layout()
        if header:
            for index in range(header.count()):
                item=header.itemAt(index).widget()
                if item and item.objectName()=="statusPill":item.hide()
        selected=selected_activities(ui.profile)
        marks=("play","terminal","folder","window","volume","clock")
        for no,(key,title,description) in enumerate(ACTIVITY_OPTIONS):
            c=QCheckBox(title);c.setObjectName("activityPill");c.setMinimumHeight(45)
            decorate(c,marks[no],tile=True)
            c.setToolTip(description);c.setChecked(key in selected);self.activity_grid.append(c);self.activities[key]=c
        save=QPushButton("Сохранить деятельность");save.setObjectName("accent");save.setProperty("referencePrimary",True);decorate(save,"save");save.clicked.connect(self.save_profile);activity.addWidget(save,0,Qt.AlignmentFlag.AlignLeft)
        activity.insertStretch(activity.count()-1,1)
        activity.insertStretch(1,1)
        self._activity_layout=activity
        self.message=QLabel("");self.message.setObjectName("sectionCaption");self.message.setWordWrap(True);box.addWidget(self.message)
    def install_navigation(self,profile_card,page_layout):
        """One set of actual settings controls, revealed by compact semantic tabs."""
        if hasattr(self,"settings_tabs"):return
        from PySide6.QtWidgets import QButtonGroup
        title=QLabel("Настройки");title.setObjectName("sectionTitle")
        title.setStyleSheet('font-size:15px;font-weight:600;')
        page_layout.insertWidget(0,title)
        from .qt_reference_info import ReferenceToolbar,ReferenceSurface,decorate,add_header
        nav=ReferenceToolbar();row=nav.tabs
        self._profile_card=profile_card;decorate(profile_card,spot=True);add_header(profile_card.layout(),"person")
        # Retain every existing widget and callback, but place profile and
        # selected Settings content inside one constructor-style workspace.
        self._reference_surface=ReferenceSurface()
        surface_layout=QVBoxLayout(self._reference_surface);surface_layout.setContentsMargins(1,1,1,1);surface_layout.setSpacing(0)
        page_layout.removeWidget(profile_card);page_layout.removeWidget(self)
        surface_layout.addWidget(profile_card,0);surface_layout.addWidget(self,1)
        self.layout().setSpacing(0)
        self._reference_surface.divide(self,peer=profile_card)
        profile_buttons=profile_card.findChildren(QPushButton)
        for button,key in zip(profile_buttons,("save","wave")):decorate(button,key)
        decorate(self.scan_button,"replay")
        groups=(("Профиль",(profile_card,self.activity_card)),
                ("Оформление",(self.appearance_card,)),
                ("Голос",(self.voice_card,)),
                ("Браузер",(self.extension_card,)),
                ("Система",tuple(self.system_cards)))
        group=QButtonGroup(nav);group.setExclusive(True);self.settings_tabs=[]
        marks=("person","moon","volume","window","sliders")
        for index,(caption,_) in enumerate(groups):
            button=QPushButton(caption);button.setObjectName("pill");button.setProperty("segment",True)
            button.setCheckable(True);button.setAccessibleName(caption);button.setMinimumWidth(0);button.setMinimumHeight(36)
            button.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
            button.setStyleSheet('font-size:12px;');decorate(button,marks[index])
            group.addButton(button,index);row.addWidget(button,1);self.settings_tabs.append(button)
        page_layout.insertWidget(1,nav,0)
        page_layout.insertWidget(2,self._reference_surface,1)
        actions={2:self.scan_button,3:self.browser_scan_button}
        decorate(self.quiet_mode_card,panel=True)
        if self.quiet_mode is not None:
            actions[4]=self.quiet_mode.refresh_button
            add_header(self.quiet_mode.layout(),"moon");decorate(actions[4],"replay")
        for button in actions.values():nav.action_row.addWidget(button)
        self.settings_nav=nav
        def select(index):
            if not 0<=index<len(groups):return
            self.settings_tab=index
            for k,button in actions.items():button.setVisible(k==index)
            nav.actions.setVisible(index in actions);nav.sync_direction()
            for i,(_,widgets) in enumerate(groups):
                for widget in widgets:widget.setVisible(i==index)
                button=self.settings_tabs[i];button.setChecked(i==index)
                button.setObjectName("accent" if i==index else "pill")
                button.style().unpolish(button);button.style().polish(button)
            self.layout().invalidate();self.updateGeometry();page_layout.invalidate();page_layout.activate()
            parent=self.parentWidget()
            if parent:parent.updateGeometry();parent.update()
            self._adapt_reference_compact()
            # Keep each section entrance at its top, never scroll another page.
            ui=self.ui
            if getattr(ui,"page",None)=="settings":
                current=ui.stack.currentWidget()
                if hasattr(current,"verticalScrollBar"):current.verticalScrollBar().setValue(0)
        group.idClicked.connect(select);self.ui.select_settings=select;select(0)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._adapt_reference_compact()

    def _adapt_reference_compact(self):
        if not hasattr(self,"_activity_layout"):return
        compact=self.ui.window.height()<=560
        from .qt_reference_info import compact_control
        from PySide6.QtWidgets import QLineEdit
        widgets=[]
        for host in (self,getattr(self,"_profile_card",None),getattr(self,"settings_nav",None)):
            if host:
                for cls in (QPushButton,QComboBox,QLineEdit):widgets.extend(host.findChildren(cls))
        for widget in dict.fromkeys(widgets):
            # Character cards have their own image-height requirements.
            if widget not in self.mascot_tiles:compact_control(widget,compact)
        for tile in self.mascot_tiles:tile.setFixedHeight(72 if compact else 84)
        nav=getattr(self,"settings_nav",None)
        if nav:
            nav.row.setContentsMargins(5,4,5,4) if compact else nav.row.setContentsMargins(8,6,8,6)
            nav.tabs.setContentsMargins(0,0,0,0)
            self.scan_button.setAccessibleName("Обновить список устройств")
            self.scan_button.setToolTip("Обновить список устройств")
            self.scan_button.setText("Обновить" if compact else "Обновить список устройств")
            nav.sync_direction()
        self.signal_view.setMinimumHeight(40 if compact else 56)
        for host in (self,getattr(self,"_profile_card",None)):
            if not host:continue
            for label in host.findChildren(QLabel):
                role=label.objectName()
                if role not in ("sectionTitle","sectionCaption","secondary","fieldCaption"):continue
                base=getattr(label,"_reference_original_style",None)
                if base is None:base=label.styleSheet();label._reference_original_style=base
                desired=base+("QLabel{font-size:%dpx;}"%(14 if role=="sectionTitle" else 12) if compact else "")
                if label.styleSheet()!=desired:label.setStyleSheet(desired)
        if hasattr(self,"extension_card"):
            self.extension_card.layout().setContentsMargins(10,6,10,6) if compact else self.extension_card.layout().setContentsMargins(14,10,14,14)
            self.browser_extension.layout().setContentsMargins(0,4,0,0) if compact else self.browser_extension.layout().setContentsMargins(0,8,0,0)
            self.browser_extension.layout().setSpacing(3 if compact else 7)
            # Consent remains fully present; the compact label uses the same
            # secondary-size lettering as the constructor inspector.
            consent=self.browser_extension.install_consent
            consent.setStyleSheet("font-size:11px;" if compact else "")
        parent=self.parentWidget()
        if parent and parent.layout():parent.layout().setSpacing(0)
        if hasattr(self,"_profile_card"):
            layout=self._profile_card.layout()
            layout.setContentsMargins(10,6,10,7) if compact else layout.setContentsMargins(12,10,12,10)
            layout.setSpacing(6 if compact else 8)
        height=35 if compact else 48
        if hasattr(self,"_profile_card"):self._profile_card.setMinimumHeight(90 if compact else 116)
        self.activity_card.setMinimumHeight(max(182,min(205,round(self.ui.window.height()*.42))) if compact else max(210,min(304,round(self.ui.window.height()*.41))))
        self._activity_layout.setSpacing(6 if compact else 10)
        for choice in self.activities.values():
            choice.setMinimumHeight(height);choice.setProperty("referenceCompact",compact)
            choice._reference_decoration.refresh()
        for tile in self.theme_tiles:tile.setFixedHeight(66 if compact else 88)

    def refresh_theme_tiles(self):
        for tile in self.theme_tiles:tile.update()

    def refresh_mascots(self):
        self.mascot_preview.update()
        for tile in self.mascot_tiles:tile.refresh()

    def showEvent(self,event):
        super().showEvent(event)
        # The Settings page is lazy; this status-only request occurs after
        # the user opens it, never from startup or a hidden/fallback view.
        if self.isVisible() and self.quiet_mode is not None:
            self.quiet_mode.refresh()

    def change_communication_client(self,_):
        from . import chat_client
        client=chat_client.normalize(self.communication_client.currentData())
        try:voice.setopt(chat_client.PREFERENCE,client)
        except (OSError,ValueError,RuntimeError):
            self.communication_client.blockSignals(True);self.communication_client.setCurrentIndex(self.communication_client.findData(self._communication_saved));self.communication_client.blockSignals(False)
            self.message.setText("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u043a\u043b\u0438\u0435\u043d\u0442.");return
        self._communication_saved=client
        self.message.setText("\u041a\u043b\u0438\u0435\u043d\u0442 \u0441\u0432\u044f\u0437\u0438: "+chat_client.CLIENTS[client][0])
    def change_threads(self,_):
        mode=self.thread_mode.currentData()
        try:voice.setopt("tinyasr_thread_mode",mode)
        except (OSError,ValueError,RuntimeError):
            self.thread_mode.blockSignals(True);self.thread_mode.setCurrentIndex(max(0,self.thread_mode.findData(self._thread_saved)));self.thread_mode.blockSignals(False)
            self.message.setText("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u043d\u0430\u0433\u0440\u0443\u0437\u043a\u0443; \u0441\u0442\u0430\u0440\u043e\u0435 \u0437\u043d\u0430\u0447\u0435\u043d\u0438\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u043e.");return
        self._thread_saved=mode
        self.message.setText("\u0420\u0435\u0436\u0438\u043c \u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d. \u041f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u0442\u0438\u0442\u0435 JARVIS \u0434\u043b\u044f \u043f\u0440\u0438\u043c\u0435\u043d\u0435\u043d\u0438\u044f.")
    def change_mode(self,_):
        if self.mode_override:return
        mode=self.mode.currentData()
        try:voice.setopt("phrase_end_mode",mode)
        except (OSError,ValueError,RuntimeError):
            self.mode.blockSignals(True);self.mode.setCurrentIndex(self.mode.findData(self._mode_saved));self.mode.blockSignals(False)
            self.message.setText("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u0440\u0435\u0436\u0438\u043c.");return
        self._mode_saved=mode
        self.message.setText("\u0420\u0435\u0436\u0438\u043c \u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d. \u041f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u0442\u0438\u0442\u0435 JARVIS \u0434\u043b\u044f \u043f\u0440\u0438\u043c\u0435\u043d\u0435\u043d\u0438\u044f.")
    def device_changed(self,key,combo):
        if not self.data_loaded or combo.currentIndex()<0:return
        selected=combo.currentData()
        try:voice.setopt(key,selected)
        except (OSError,ValueError,RuntimeError):
            saved=self._device_saved[key] if key in self._device_saved else voice.opt(key)
            idx=combo.findData(saved)
            combo.blockSignals(True);combo.setCurrentIndex(idx);combo.blockSignals(False)
            self.message.setText("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u0443\u0441\u0442\u0440\u043e\u0439\u0441\u0442\u0432\u043e.");return
        self._device_saved[key]=selected
        self.message.setText("\u041d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0430 \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u0430.")
    def save_profile(self):
        selected=[k for k,w in self.activities.items() if w.isChecked()]
        if not selected:self.message.setText("\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0445\u043e\u0442\u044f \u0431\u044b \u043e\u0434\u043d\u0443 \u0434\u0435\u044f\u0442\u0435\u043b\u044c\u043d\u043e\u0441\u0442\u044c.");return
        p={"activities":selected,"activity":selected[0]};callback=self.ui.act.get("on_profile")
        try:
            if callback and callback(p) is False:raise ValueError("Profile not saved")
        except (OSError,ValueError,RuntimeError):
            self.message.setText("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u043f\u0440\u043e\u0444\u0438\u043b\u044c.");return
        self.ui.profile.update(p)
        self.message.setText("\u041f\u0440\u043e\u0444\u0438\u043b\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d.")
    def scan_once(self):
        if not self.loaded:self.scan()
    def scan(self):
        if self.scanning:return
        self.scanning=True;self.scan_button.setEnabled(False);self.browser_scan_button.setEnabled(False);self.browsers.setEnabled(False);self.outputs.setEnabled(False);self.message.setText("Проверяю устройства…")
        def work():
            errors=[];b=[];a=[]
            try:b=browser.available_browsers()
            except Exception as e:errors.append(str(e))
            try:a=voice.outputs()
            except Exception as e:errors.append(str(e))
            def done():
                self.data_loaded=False
                self.browsers.clear();self.outputs.clear()
                for name in b:self.browsers.addItem(str(name),name)
                self.outputs.addItem("По умолчанию",None)
                for name in a:self.outputs.addItem(str(name),name)
                i=self.browsers.findData(voice.opt("browser","Google Chrome"))
                if i>=0:self.browsers.setCurrentIndex(i)
                i=self.outputs.findData(voice.opt("output"))
                if i>=0:self.outputs.setCurrentIndex(i)
                self._device_saved={"browser":self.browsers.currentData(),"output":self.outputs.currentData()}
                self.data_loaded=True;self.scanning=False;self.loaded=True
                self.scan_button.setEnabled(True);self.browser_scan_button.setEnabled(True);self.browsers.setEnabled(self.browsers.count()>0);self.outputs.setEnabled(self.outputs.count()>0)
                self.message.setText("Список обновлён." if not errors else "Некоторые устройства не удалось прочитать.")
            self.ui.post(done)
        threading.Thread(target=work,daemon=True).start()

_STATUS_LABELS={"failed":("Ошибка","red"),"succeeded":("Готово","green"),
                "running":("В работе","accent"),"awaiting_confirmation":("Подтверждение","accent"),
                "interrupted":("\u041f\u0440\u0435\u0440\u0432\u0430\u043d\u043e","red"),"cancelled":("Отменено","muted"),"pending":("Ожидает","muted")}


def _palette_role(option,name,fallback):
    # AST-only isolated panel tests intentionally omit relative imports.
    roles=globals().get("qt_colors")
    if roles is not None:
        try:return QColor(roles.glass_role(name))
        except (AttributeError,KeyError):pass
    return option.palette.color(fallback)


class StatusPillDelegate(QStyledItemDelegate):
    """Paint a small status capsule without adding a QWidget per event."""
    def paint(self,painter,option,index):
        raw=str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        label,role=_STATUS_LABELS.get(raw,(raw,"muted"))
        if not label:return super().paint(painter,option,index)
        base=QStyleOptionViewItem(option);self.initStyleOption(base,index)
        base.text=""
        app_style=base.widget.style() if base.widget is not None else QApplication.style()
        app_style.drawControl(QStyle.ControlElement.CE_ItemViewItem,base,painter,base.widget)
        from PySide6.QtGui import QPalette
        bg=_palette_role(base,"raised_bottom",QPalette.ColorRole.Base)
        ink=_palette_role(base,"ink",QPalette.ColorRole.Text)
        tint=_palette_role(base,role,QPalette.ColorRole.Highlight)
        edge=_palette_role(base,"highlight",QPalette.ColorRole.Mid)
        r=QRectF(base.rect.adjusted(6,4,-6,-4));height=min(30.,r.height())
        if height<8 or r.width()<24:return
        width=min(r.width(),max(42.,base.fontMetrics.horizontalAdvance(label)+28.))
        pill=QRectF(r.x()+(r.width()-width)/2,r.y()+(r.height()-height)/2,width,height)
        painter.save();painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
        painter.setPen(QPen(edge,1));painter.setBrush(QBrush(bg));painter.drawRoundedRect(pill,height/2,height/2)
        painter.setPen(Qt.PenStyle.NoPen);painter.setBrush(QBrush(tint))
        painter.drawEllipse(QRectF(pill.x()+8,pill.center().y()-3,6,6))
        painter.setPen(ink)
        text_rect=pill.adjusted(19,0,-7,0)
        text=base.fontMetrics.elidedText(label,Qt.TextElideMode.ElideRight,max(1,int(text_rect.width())))
        painter.drawText(text_rect,int(Qt.AlignmentFlag.AlignVCenter)|int(Qt.AlignmentFlag.AlignLeft),text)
        painter.restore()


class EventPanel(QWidget):
    def __init__(self,ui,*,clear_callback=None,list_snapshot=None,submit=None):
        super().__init__();self.ui=ui;box=QVBoxLayout(self);box.setContentsMargins(0,0,0,0);box.setSpacing(8)
        self._list_snapshot=list_snapshot or getattr(action_center,"list_events_for_ui",None)
        self._clear_callback=clear_callback or getattr(action_center,"clear_completed_exact",None)
        self._submit=submit or (lambda job:threading.Thread(target=job,daemon=True).start())
        self._clear_token=None;self._clear_rows=[];self._clearing=False;self._clear_notice=""
        card,contents=_section("История действий","Фильтры, результаты и повтор команды.","ЖУРНАЛ")
        box.addWidget(card,1);self.toolbar=CompactReportGrid(170,5);contents.addWidget(self.toolbar)
        self.filter=QComboBox()
        for label,key in (("Все",None),("Ошибки","failed"),("Успешные","succeeded"),("Выполняются","running"),("Ожидают подтверждения","awaiting_confirmation")):self.filter.addItem(label,key)
        self.filter.addItem("\u041e\u0448\u0438\u0431\u043a\u0438 \u0438 \u043f\u0440\u0435\u0440\u0432\u0430\u043d\u043d\u044b\u0435","errors")
        self.filter.setAccessibleName("\u0424\u0438\u043b\u044c\u0442\u0440 \u0436\u0443\u0440\u043d\u0430\u043b\u0430");self.filter.setMinimumWidth(180)
        self.toolbar.append(_fit_combo(self.filter));self.filter.currentIndexChanged.connect(lambda _:self.refresh())
        refresh=QPushButton("Обновить");refresh.clicked.connect(lambda:self.refresh());self.toolbar.append(refresh)
        retry=QPushButton("Повторить выбранную");retry.clicked.connect(self.replay);self.toolbar.append(retry);self.retry_button=retry;retry.setEnabled(False)
        stop=QPushButton("Стоп");stop.clicked.connect(lambda:ui.act.get("on_stop",lambda:None)());self.toolbar.append(stop)
        self.clear_button=QPushButton("\u041e\u0447\u0438\u0441\u0442\u0438\u0442\u044c \u0437\u0430\u0432\u0435\u0440\u0448\u0451\u043d\u043d\u044b\u0435")
        self.clear_button.setObjectName("pill");self.clear_button.setMinimumHeight(44)
        self.clear_button.setAccessibleName(self.clear_button.text());self.clear_button.clicked.connect(self.clear_completed)
        self.clear_button.setEnabled(False)
        if callable(self._list_snapshot) and callable(self._clear_callback):self.toolbar.append(self.clear_button)
        else:self.clear_button.hide();self.clear_button.setParent(self)
        self.state_label=QLabel("\u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0436\u0443\u0440\u043d\u0430\u043b")
        self.state_label.setObjectName("sectionCaption");self.state_label.setWordWrap(True);contents.addWidget(self.state_label)
        self.table=QTableWidget(0,3);self.table.setObjectName("eventTable");self.table.setHorizontalHeaderLabels(["Команда","Статус","Результат"])
        self.table.setAccessibleName("Журнал действий")
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers);self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows);contents.addWidget(self.table,1)
        self.table.setAlternatingRowColors(True);self.table.setShowGrid(False)
        self.table.setItemDelegateForColumn(1,StatusPillDelegate(self.table))
        self.table.setWordWrap(True)
        self.table.setMinimumWidth(0)
        self.table.setMinimumHeight(160)
        self.table.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        h=self.table.horizontalHeader()
        h.setMinimumSectionSize(82);h.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter)
        h.setSectionResizeMode(0,QHeaderView.ResizeMode.Interactive)
        h.setSectionResizeMode(1,QHeaderView.ResizeMode.Interactive)
        h.setSectionResizeMode(2,QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0,210)
        self.table.setColumnWidth(1,130)
        self.table.verticalHeader().setMinimumSectionSize(32)
        self.table.verticalHeader().setVisible(False)
        self._resize_timer=QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(80)
        self._resize_timer.timeout.connect(self._fit_rows)
        self.table.horizontalHeader().sectionResized.connect(lambda *_:self._resize_timer.start())
        self.events=[];self._refresh_serial=0;self._loading=False
        self.selection_detail=QLabel("");self.selection_detail.setObjectName("sectionCaption")
        self.selection_detail.setTextFormat(Qt.TextFormat.PlainText);self.selection_detail.setWordWrap(True)
        self.selection_detail.hide();contents.addWidget(self.selection_detail)
        self.table.itemSelectionChanged.connect(self._sync_selection)

    def _sync_selection(self):
        row=self.table.currentRow()
        usable=(not self._loading and not self._clearing and 0<=row<len(self.events))
        self.clear_button.setEnabled(bool(not self._loading and not self._clearing and self._clear_token
            and self._clear_rows and callable(self._clear_callback)))
        self.clear_button.setToolTip("\u0422\u043e\u043b\u044c\u043a\u043e \u0437\u0430\u0432\u0435\u0440\u0448\u0451\u043d\u043d\u044b\u0435 \u0437\u0430\u043f\u0438\u0441\u0438 \u0442\u0435\u043a\u0443\u0449\u0435\u0433\u043e \u0441\u043f\u0438\u0441\u043a\u0430."
            if self._clear_token else "\u041d\u0435\u0442 \u0442\u043e\u0447\u043d\u043e\u0433\u043e \u0441\u043d\u0438\u043c\u043a\u0430 \u0434\u043b\u044f \u0431\u0435\u0437\u043e\u043f\u0430\u0441\u043d\u043e\u0439 \u043e\u0447\u0438\u0441\u0442\u043a\u0438. \u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0441\u043f\u0438\u0441\u043e\u043a.")
        display=getattr(action_center,"journal_display_row",lambda event:event)
        item=display(self.events[row]) if usable else None
        self.retry_button.setEnabled(usable and bool(item.get("id")) and not item.get("redacted"))
        if not usable:
            self.selection_detail.hide();return
        detail=str(item.get("summary") or item.get("command") or "")
        self.selection_detail.setToolTip(detail)
        self.selection_detail.setText(detail if len(detail)<=240 else detail[:237]+"...")
        self.selection_detail.setVisible(bool(detail))

    def _fit_rows(self):
        if self.table.rowCount():
            self.table.resizeRowsToContents()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        usable=max(300,self.table.viewport().width())
        command_width=max(105,min(260,int(usable*.32)))
        status_width=max(92,min(145,int(usable*.22)))
        # The delegate needs 12px cell inset + 26px pill text inset;
        # keep full known status labels whenever both other columns still fit.
        needed=max(self.table.fontMetrics().horizontalAdvance(label)
                   for label,_ in _STATUS_LABELS.values())+40
        available=max(0,usable-command_width-self.table.horizontalHeader().minimumSectionSize())
        self.table.setColumnWidth(0,command_width)
        self.table.setColumnWidth(1,max(status_width,min(needed,available)))
        self._resize_timer.start()
    def refresh(self,filter=None):
        if self._clearing:return
        if filter is not None:
            value={"all":None}.get(filter,filter)
            i=self.filter.findData(value)
            if i>=0:
                self.filter.blockSignals(True);self.filter.setCurrentIndex(i);self.filter.blockSignals(False)
        selected=self.filter.currentData()
        self._refresh_serial+=1;serial=self._refresh_serial
        self._loading=True;self.retry_button.setEnabled(False);self.selection_detail.hide()
        self._clear_token=None;self._clear_rows=[];self.clear_button.setEnabled(False)
        self.table.setEnabled(False)
        self.state_label.setText("\u0417\u0430\u0433\u0440\u0443\u0437\u043a\u0430 \u0436\u0443\u0440\u043d\u0430\u043b\u0430...")
        def load():
            try:
                snapshot=self._list_snapshot(limit=150,status=selected) if callable(self._list_snapshot) else None
                if isinstance(snapshot,dict):
                    events=snapshot.get("events");token=snapshot.get("clear_token");targets=snapshot.get("clear_rows")
                else:
                    events=action_center.list_events(limit=150,status=None if selected=="errors" else selected)
                    if selected=="errors":
                        events=[event for event in events if event.get("status") in ("failed","interrupted")]
                    token=None;targets=None
                if not isinstance(events,list) or any(not isinstance(event,dict) for event in events):
                    raise ValueError("Invalid event list")
                error=False
            except Exception:
                events=[];token=None;targets=None;error=True
            def done():
                if serial!=self._refresh_serial or self.filter.currentData()!=selected:return
                self.show_events(events,token,targets)
                notice=self._clear_notice;self._clear_notice=""
                if error:self.state_label.setText("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0437\u0430\u0433\u0440\u0443\u0437\u0438\u0442\u044c \u0436\u0443\u0440\u043d\u0430\u043b. \u041f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u0435 \u043e\u0431\u043d\u043e\u0432\u043b\u0435\u043d\u0438\u0435.")
                if notice:self.state_label.setText(notice+" "+self.state_label.text())
            self.ui.post(done)
        try:self._submit(load)
        except Exception:
            self.show_events([]);self.state_label.setText("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0437\u0430\u0433\u0440\u0443\u0437\u0438\u0442\u044c \u0436\u0443\u0440\u043d\u0430\u043b.")

    def show_events(self,events,clear_token=None,clear_rows=None):
        previous=self.table.currentRow()
        selected_id=self.events[previous].get("id") if 0<=previous<len(self.events) else None
        self._loading=False;self.table.setEnabled(not self._clearing)
        visible_finished=[dict(row) for row in events if isinstance(row,dict)
            and row.get("status") in ("succeeded","failed","cancelled","interrupted")]
        if (isinstance(clear_token,str) and len(clear_token)==64 and isinstance(clear_rows,list)
                and clear_rows==visible_finished and visible_finished
                and all(isinstance(row.get("id"),str) for row in visible_finished)
                and len({row["id"] for row in visible_finished})==len(visible_finished)):
            self._clear_token=clear_token;self._clear_rows=visible_finished
        else:self._clear_token=None;self._clear_rows=[]
        self.events=list(events);self.table.clearSelection();self.table.setCurrentCell(-1,-1)
        self.table.setRowCount(len(self.events))
        events=self.events
        display=getattr(action_center,"journal_display_row",lambda event:event)
        for i,raw in enumerate(events):
            e=display(raw)
            for j,key in enumerate(("command","status","summary")):
                value=str(e.get(key,""))
                item=QTableWidgetItem(value)
                item.setToolTip(value)
                if key=="status":
                    label=_STATUS_LABELS.get(value,(value,"muted"))[0]
                    item.setToolTip(label if label==value else label+" · "+value)
                    item.setData(Qt.ItemDataRole.AccessibleTextRole,label)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(i,j,item)
        if selected_id is not None:
            restored=next((i for i,e in enumerate(events) if e.get("id")==selected_id),-1)
            if restored>=0:self.table.setCurrentCell(restored,0)
        self._resize_timer.start()
        if events:
            self.state_label.setText("\u041f\u043e\u043a\u0430\u0437\u0430\u043d\u043e: "+str(len(events)))
        elif self.filter.currentData() is None:
            self.state_label.setText("\u041f\u043e\u043a\u0430 \u043d\u0435\u0442 \u0437\u0430\u043f\u0438\u0441\u0430\u043d\u043d\u044b\u0445 \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0439.")
        else:
            self.state_label.setText("\u041d\u0435\u0442 \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0439 \u043f\u043e \u044d\u0442\u043e\u043c\u0443 \u0444\u0438\u043b\u044c\u0442\u0440\u0443.")
        self._sync_selection()
    def clear_completed(self):
        if (self._loading or self._clearing or not callable(self._clear_callback)
                or not self._clear_token or not self._clear_rows):return
        visible=[dict(row) for row in self.events if row.get("status") in ("succeeded","failed","cancelled","interrupted")]
        if visible!=self._clear_rows:return
        expected=[dict(row) for row in self._clear_rows];token=self._clear_token;serial=self._refresh_serial
        answer=QMessageBox.question(self,"\u041e\u0447\u0438\u0441\u0442\u0438\u0442\u044c \u0437\u0430\u0432\u0435\u0440\u0448\u0451\u043d\u043d\u044b\u0435 \u0437\u0430\u043f\u0438\u0441\u0438?",
            f"\u0423\u0434\u0430\u043b\u0438\u0442\u044c {len(expected)} \u0437\u0430\u0432\u0435\u0440\u0448\u0451\u043d\u043d\u044b\u0445 \u0437\u0430\u043f\u0438\u0441\u0435\u0439 \u0438\u0437 \u0442\u0435\u043a\u0443\u0449\u0435\u0433\u043e \u0441\u043f\u0438\u0441\u043a\u0430 (\u0432\u043a\u043b\u044e\u0447\u0430\u044f \u0441\u0442\u0440\u043e\u043a\u0438 \u043d\u0438\u0436\u0435 \u044d\u043a\u0440\u0430\u043d\u0430)?\n\u0421\u043a\u0440\u044b\u0442\u044b\u0435 \u0437\u0430\u043f\u0438\u0441\u0438 \u0438 \u043d\u0435\u0437\u0430\u0432\u0435\u0440\u0448\u0451\u043d\u043d\u044b\u0435 \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u044f \u043e\u0441\u0442\u0430\u043d\u0443\u0442\u0441\u044f.",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
        if answer!=QMessageBox.StandardButton.Yes:return
        if serial!=self._refresh_serial or token!=self._clear_token or self._loading or self._clearing:return
        self._clearing=True;self._clear_token=None;self._clear_rows=[]
        self.filter.setEnabled(False);self.table.setEnabled(False);self._sync_selection()
        self.state_label.setText("\u041f\u0440\u043e\u0432\u0435\u0440\u044f\u044e \u0442\u043e\u0447\u043d\u044b\u0435 \u0437\u0430\u043f\u0438\u0441\u0438...")
        callback=self._clear_callback
        def done(removed):
            self._clearing=False;self.filter.setEnabled(True);self.table.setEnabled(True);self._sync_selection()
            if type(removed) is int and removed==len(expected):
                self._clear_notice=f"\u0423\u0434\u0430\u043b\u0435\u043d\u043e: {removed}."
                self.refresh()
            else:
                self.state_label.setText("\u041e\u0447\u0438\u0441\u0442\u043a\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430. \u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0436\u0443\u0440\u043d\u0430\u043b.")
        def work():
            try:removed=callback(expected,token)
            except Exception:removed=None
            self.ui.post(lambda:done(removed))
        try:self._submit(work)
        except Exception:done(None)

    def replay(self):
        i=self.table.currentRow()
        if self._loading or self._clearing or not 0<=i<len(self.events):return
        command=action_center.command_for_replay(self.events[i]["id"])
        if not command:
            QMessageBox.information(self,"JARVIS","Повтор этой команды недоступен.");return
        if QMessageBox.question(self,"Повторить команду",command)==QMessageBox.StandardButton.Yes:self.ui.act["on_command"](command)

class ReportPanel(QWidget):
    def __init__(self,ui,kind):
        super().__init__();self.setObjectName("chatCanvas");self.ui=ui;self.kind=kind;self.running=False;box=QVBoxLayout(self);box.setContentsMargins(0,0,0,0);box.setSpacing(8)
        self._report_serial=0;self._report_valid=False;self._report_days=None
        self.activity_privacy=None;self.activity_privacy_card=None
        if kind=="stats":
            actions=getattr(ui,"act",None) or {}
            read=actions.get("on_activity_status")
            if callable(read):
                from .qt_activity_privacy import ActivityPrivacyPanel
                self.activity_privacy=ActivityPrivacyPanel(status_callback=read,
                    set_enabled_callback=actions.get("on_activity_set_enabled"))
                _compact_action_row(self.activity_privacy.actions,(self.activity_privacy.toggle_button,
                    self.activity_privacy.refresh_button))
                self.activity_privacy_card=self.activity_privacy
            else:
                self.activity_privacy_card,_=_section("\u041a\u043e\u043d\u0444\u0438\u0434\u0435\u043d\u0446\u0438\u0430\u043b\u044c\u043d\u043e\u0441\u0442\u044c",
                    "\u0423\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0435 \u043b\u043e\u043a\u0430\u043b\u044c\u043d\u044b\u043c \u0441\u0431\u043e\u0440\u043e\u043c \u0430\u043a\u0442\u0438\u0432\u043d\u043e\u0441\u0442\u0438 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u043e.")
            box.addWidget(self.activity_privacy_card)
        card,contents=_section("Диагностика" if kind=="diagnostics" else "Статистика",
            "Состояние компонентов и задержки." if kind=="diagnostics" else "Активность и итоги за период.",
            "СОСТОЯНИЕ" if kind=="diagnostics" else "ОТЧЁТ")
        self.report_card=card
        box.addWidget(card,1);self.toolbar=CompactReportGrid(145 if kind=="diagnostics" else 175,2 if kind=="diagnostics" else 3);contents.addWidget(self.toolbar)
        self.days=QComboBox()
        self.days.setAccessibleName("Период отчёта")
        if kind=="stats":
            self.days.addItem("Сегодня",1);self.days.addItem("Неделя",7);self.toolbar.append(_fit_combo(self.days))
        refresh=QPushButton("Обновить отчёт");refresh.clicked.connect(self.refresh);self.toolbar.append(refresh);self.refresh_button=refresh
        copy_button=QPushButton("Копировать");copy_button.setObjectName("pill");copy_button.clicked.connect(self.copy_report);self.toolbar.append(copy_button);self.copy_button=copy_button;copy_button.setEnabled(False)
        self.state_label=QLabel("\u041e\u0442\u0447\u0451\u0442 \u0435\u0449\u0451 \u043d\u0435 \u043f\u043e\u043b\u0443\u0447\u0435\u043d.")
        self.state_label.setObjectName("sectionCaption");self.state_label.setWordWrap(True);contents.addWidget(self.state_label)
        self.text=_report_text(QTextEdit());self.text.setPlaceholderText("Нажмите «Обновить отчёт», чтобы получить актуальные данные.");contents.addWidget(self.text,1)
        self.text.setAccessibleName("Отчёт диагностики" if kind=="diagnostics" else "Отчёт статистики")
        if kind=="diagnostics":
            self.toolbar.setMaximumWidth(440)
            for button in (self.refresh_button,self.copy_button):
                button.setStyleSheet('font-size:13px;')
                button.setMinimumHeight(44);button.setAccessibleName(button.text())
            self.refresh_button.setObjectName("accent")
            self.state_label.setContentsMargins(0,2,0,2)
            self.text.setStyleSheet('font-size:13px;')
        if kind=="stats":self.days.currentIndexChanged.connect(self._period_changed)
    def _render_report(self,report):
        """Style only known plain-text heading blocks; preserve exact copy text."""
        self.text.setPlainText(report)
        style=QTextCharFormat();style.setFontWeight(QFont.Weight.DemiBold)
        block=self.text.document().begin()
        while block.isValid():
            line=block.text()
            section=(self.kind=="diagnostics" and 8<=len(line)<=120 and line.startswith("=== ") and line.endswith(" ==="))
            summary=(self.kind=="stats" and block.blockNumber()==0 and line.startswith("Активность приложений "))
            if section or summary:
                cursor=QTextCursor(block)
                cursor.setPosition(block.position())
                cursor.setPosition(block.position()+block.length()-1,QTextCursor.MoveMode.KeepAnchor)
                cursor.mergeCharFormat(style)
            block=block.next()
        self.text.moveCursor(QTextCursor.MoveOperation.Start)

    def insert_stats_summary(self,widget):
        if self.kind!="stats" or widget is None:return
        layout=self.layout()
        layout.insertWidget(layout.indexOf(self.report_card),widget)

    def _period_changed(self,*_):
        # A week selector must never label/copy a previous daily report.
        self._report_valid=False;self._report_days=None
        self.copy_button.setEnabled(False);self.text.clear()
        self.state_label.setText("Период изменён. Обновите отчёт.")

    def copy_report(self):
        if (self.running or not self._report_valid
                or (self.kind=="stats" and self._report_days!=self.days.currentData())):return False
        try:self.ui.app.clipboard().setText(self.text.toPlainText())
        except Exception:
            self.state_label.setText("Не удалось скопировать отчёт.");return False
        self.state_label.setText("Отчёт скопирован.");return True

    def refresh(self):
        if self.running:return
        self.running=True;self._report_serial+=1;serial=self._report_serial
        self._report_valid=False;self._report_days=None
        self.refresh_button.setEnabled(False);self.copy_button.setEnabled(False);self.days.setEnabled(False)
        self.state_label.setText("Получаю отчёт; показан предыдущий отчёт."
            if self.text.toPlainText().strip() else "Получаю отчёт...")
        days=self.days.currentData() if self.kind=="stats" else 1
        def finish(ident,report,error):
            if not isValid(self) or ident!=self._report_serial:return
            self.running=False;self.refresh_button.setEnabled(True);self.days.setEnabled(True)
            if self.kind=="stats" and days!=self.days.currentData():
                self._period_changed();return
            # No str(None), arbitrary object repr, or raw exception/path as a report.
            if error or (report is not None and not isinstance(report,str)):
                self.text.clear();self.state_label.setText("Не удалось получить отчёт.");return
            if not report or not report.strip():
                self.text.clear();self.state_label.setText("Нет данных за выбранный период.");return
            self._render_report(report)
            self._report_valid=True;self._report_days=days;self.copy_button.setEnabled(True)
            self.state_label.setText("Отчёт получен. Обновляется вручную.")
        def work():
            if serial!=self._report_serial:return
            try:
                # center_report already includes recognition_report and its
                # independent per-section error fallback.
                report=diagnostics.center_report() if self.kind=="diagnostics" else activity_stats.report(int(days))
                error=False
            except Exception:report=None;error=True
            try:self.ui.post(lambda:finish(serial,report,error))
            except RuntimeError:pass # enclosing Qt dispatcher may be destroyed
        try:threading.Thread(target=work,daemon=True).start()
        except Exception:
            # Ignore any late result if submission was uncertain.
            self._report_serial+=1;finish(self._report_serial,None,True)

class AboutPanel(QWidget):
    """Quick native guide; the complete searchable reference remains optional."""
    def __init__(self,ui):
        super().__init__();self.setObjectName("chatCanvas");self.ui=ui
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QGridLayout,QPushButton,QSizePolicy
        from .qt_catalog import CatalogPanel,_card,_label
        box=QVBoxLayout(self);box.setContentsMargins(0,0,0,0);box.setSpacing(8)
        # Local page styling: same native typography and compact segmented
        # capsules as the workflow inspector, shared glass theme tokens.
        def heading(text,role="sectionTitle"):
            label=_label(text,role)
            label.setStyleSheet("font-size:13px;font-weight:600;")
            return label
        self.page_title=heading("Сведения о JARVIS");self.page_title.setStyleSheet("font-size:15px;font-weight:600;")
        box.addWidget(self.page_title)
        from .qt_reference_info import ReferenceToolbar,ReferenceSurface,Glyph,decorate,add_header
        version=str(getattr(ui,"_app_version","") or "").strip()
        self.tabs=ReferenceToolbar();tab_row=self.tabs.tabs
        self.summary_button=QPushButton("Основное");self.summary_button.setObjectName("accent")
        self.catalog_button=QPushButton("Справочник команд");self.catalog_button.setObjectName("pill")
        for button,key in ((self.summary_button,"help"),(self.catalog_button,"folder")):
            button.setCheckable(True);button.setMinimumHeight(36);button.setProperty("segment",True)
            button.setAccessibleName(button.text())
            button.setStyleSheet("font-size:12px;");decorate(button,key)
            button.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
            tab_row.addWidget(button)
        self.summary_button.setChecked(True);self.summary_button.clicked.connect(lambda *_:(self.summary_button.setChecked(True),self.catalog_button.setChecked(False)))
        box.addWidget(self.tabs,0)
        self.version_tag=_label("v"+version if version else "Версия неизвестна","statusPill")
        self.version_tag.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed)
        self.tabs.action_row.addWidget(self.version_tag)
        self._reference_surface=ReferenceSurface()
        surface_layout=QVBoxLayout(self._reference_surface);surface_layout.setContentsMargins(1,1,1,1);surface_layout.setSpacing(0)
        box.addWidget(self._reference_surface,1)
        intro,info=_card("");info.takeAt(0).widget().deleteLater()
        decorate(intro,spot=True)
        info.setContentsMargins(14,9,14,9);info.setSpacing(7)
        identity=QHBoxLayout();identity.setSpacing(12)
        from .qt_icons import _pixmap
        logo=QLabel();logo.setPixmap(_pixmap("brand","petal",50,2.));logo.setFixedSize(54,54);logo.setScaledContents(True);self.brand_mark=logo;logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setAccessibleName("Jar");identity.addWidget(logo)
        titles=QVBoxLayout();titles.setSpacing(2);titles.addWidget(heading("Jar"))
        titles.addWidget(_label("Голосовой помощник для Windows: программы, браузер, мультимедиа и локальные задачи."))
        titles.addWidget(_label("Назовите ассистента или введите команду. Доступность зависит от открытых приложений и разрешений; иногда требуется подтверждение.","secondary"))
        titles.addWidget(_label("«Перейди в мини режим» · «Покажи полное окно»","secondary"))
        identity.addLayout(titles,1);info.addLayout(identity)
        self.intro=intro;self.intro_layout=info;surface_layout.addWidget(intro,0)

        self.summary=QWidget();self.summary.setObjectName("chatCanvas")
        self.summary.setMinimumWidth(0)
        self.summary_grid=QGridLayout(self.summary)
        self.summary_grid.setContentsMargins(0,0,0,0)
        self.summary_grid.setHorizontalSpacing(0);self.summary_grid.setVerticalSpacing(0)
        groups=(
            ("Компьютер и окна",("Открой Steam","Покажи рабочий стол","Проведи диагностику компьютера"),None),
            ("Звук и YouTube",("Поставь громкость на 30","Включи обучающее видео на ютубе","Пауза","На весь экран"),None),
            ("Браузер и Discord",("Загугли <запрос>","Скопируй ссылку","Выключи микрофон"),"Команды Discord зависят от открытого приложения и канала."),
            ("Сверхъестественное",("Следующая серия Сверхъестественное","Продолжи серию Сверхъестественное"),"Добавьте «в уже открытом браузере», чтобы не запускать новый. Для управления нужна вкладка серии."),
            ("Напоминания и будильники",("Поставь напоминание выпить воды через 10 минут","Напомни","Поставь будильник на 07:30","Отмени будильник на 07:30"),"Время можно назвать до или после текста. Jar уточнит недостающие данные."),
            ("Свои команды и правила",("Что умеешь","Пошути про работу"),"Конструктор: блоки, фраза запуска, сохранение. Правила: условия и действия."),
        )
        self.summary_cards=[]
        marks=("window","volume","panel","play","clock","workflow")
        for no,(title,examples,note) in enumerate(groups):
            card,content=_card("")
            content.takeAt(0).widget().deleteLater()
            content.setContentsMargins(15,12,15,12);content.setSpacing(7)
            top=QHBoxLayout();top.setSpacing(7)
            top.addWidget(Glyph(marks[no],15),0,Qt.AlignmentFlag.AlignTop);top.addWidget(heading(title),1)
            content.addLayout(top)
            phrases=_label("\n".join("«"+example+"»" for example in examples),"sectionCaption")
            phrases.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse|Qt.TextInteractionFlag.TextSelectableByKeyboard)
            phrases.setStyleSheet("font-size:12px;")
            content.addWidget(phrases)
            if note:content.addWidget(_label(note,"secondary"))
            content.addStretch(1);decorate(card,panel=True);self.summary_cards.append(card)
        self._summary_columns=0
        surface_layout.addWidget(self.summary,1)
        self._reference_surface.divide(self.summary,peer=self.intro);self._reference_surface.grid=self.summary_grid
        self._reflow_summary(self.width())
        # Keep the detailed reference accessible, but do not advertise a removed statistics page.
        library=(item for item in workflows.LIBRARY_BY_ID.values() if item.get("id")!="activity_stats")
        self.catalog=CatalogPanel(library,copy_callback=self.copy_command,insert_callback=self.insert_command)
        self.catalog.insert_button.setProperty("referencePrimary",True)
        decorate(self.catalog.copy_button,"copy");decorate(self.catalog.insert_button,"plus")
        controls,results,details=self.catalog._card_layouts
        search_card=controls.parentWidget();search_card.setObjectName("referenceSearch")
        search_card.setStyleSheet("QWidget#referenceSearch{background:transparent;border:none;}")
        # Toolbar labels the catalog; command detail retains the real safety hint.
        for index in (0,1):
            item=controls.itemAt(index);label=item.widget() if item else None
            if isinstance(label,QLabel):label.hide()
        add_header(results,"folder");decorate(results.parentWidget(),panel=True);add_header(details,"terminal")
        decorate(details.parentWidget(),spot=True);decorate(self.catalog.list,catalog_list=True)
        self.catalog.layout().setSpacing(0);self.catalog.columns.setSpacing(0)
        self._reference_surface.divide(results.parentWidget(),peer=search_card)
        self._reference_surface.divide(details.parentWidget(),peer=results.parentWidget())
        surface_layout.addWidget(self.catalog,1)
        self.catalog.hide()
        self.catalog_button.toggled.connect(self._toggle_catalog)

    def minimumSizeHint(self):
        hint=super().minimumSizeHint();hint.setWidth(0);return hint

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if not hasattr(self,"summary_cards"):return
        self._reflow_summary(event.size().width())
        from .qt_reference_info import compact_control
        from PySide6.QtWidgets import QLineEdit
        compact=self.ui.window.height()<=560
        self.brand_mark.setFixedSize(42,42) if compact else self.brand_mark.setFixedSize(54,54)
        self.intro_layout.setContentsMargins(10,5,10,5) if compact else self.intro_layout.setContentsMargins(14,9,14,9)
        for card in self.summary_cards:
            card.layout().setContentsMargins(10,6,10,6) if compact else card.layout().setContentsMargins(12,10,12,10)
            card.layout().setSpacing(4 if compact else 7)
            for label in card.findChildren(QLabel):
                if label.objectName()=="sectionTitle":
                    desired="font-size:13px;font-weight:600;" if compact else "font-size:15px;font-weight:600;"
                    if label.styleSheet()!=desired:label.setStyleSheet(desired)
                elif label.objectName()=="secondary":
                    desired="font-size:11px;" if compact else ""
                    if label.styleSheet()!=desired:label.setStyleSheet(desired)
        for label in self.intro.findChildren(QLabel):
            if label.objectName()=="secondary":
                desired="font-size:11px;" if compact else ""
                if label.styleSheet()!=desired:label.setStyleSheet(desired)
        for cls in (QPushButton,QComboBox,QLineEdit):
            for widget in self.findChildren(cls):compact_control(widget,compact)
        self._adapt_catalog_detail_typography(compact)

    def _adapt_catalog_detail_typography(self,compact):
        if not hasattr(self,"catalog"):return
        # The full-window title role is too large for a narrow detail column.
        # Restore the existing local style on a larger window, including theme
        # inheritance; no text, model, selection or command callbacks change.
        styles=((self.catalog.detail_title,"font-size:14px;font-weight:600;"),
                (self.catalog.detail_command,"font-size:16px;font-weight:600;"),
                (self.catalog.detail_description,"font-size:12px;"),
                (self.catalog.detail_note,"font-size:12px;"))
        for label,style in styles:
            original=getattr(label,"_compact_catalog_original",None)
            if original is None:
                original=label.styleSheet();label._compact_catalog_original=original
            desired=original+style if compact else original
            if label.styleSheet()!=desired:label.setStyleSheet(desired)

    def _reflow_summary(self,width):
        columns=3 if width>=700 else 2 if width>=520 else 1
        if columns==self._summary_columns:return
        for card in self.summary_cards:self.summary_grid.removeWidget(card)
        for column in range(3):self.summary_grid.setColumnStretch(column,1 if column<columns else 0)
        for row in range(len(self.summary_cards)):self.summary_grid.setRowStretch(row,1 if row<(len(self.summary_cards)+columns-1)//columns else 0)
        for i,card in enumerate(self.summary_cards):self.summary_grid.addWidget(card,i//columns,i%columns)
        self._summary_columns=columns
        self._reference_surface.update();self.updateGeometry()

    def _toggle_catalog(self,show):
        self.version_tag.setVisible(not show);self.tabs.actions.setVisible(not show)
        self.intro.setVisible(not show)
        self.summary.setVisible(not show)
        self.catalog.setVisible(show)
        self._adapt_catalog_detail_typography(self.ui.window.height()<=560)
        self.summary_button.setChecked(not show)
        for button,selected in ((self.summary_button,not show),(self.catalog_button,show)):
            button.setObjectName("accent" if selected else "pill")
            button.style().unpolish(button);button.style().polish(button)
        self._reference_surface.update();self.updateGeometry()

    def copy_command(self,text):
        self.ui.app.clipboard().setText(text)
        return True

    def insert_command(self,text):
        # Only an explicit catalog click reaches this method. Never call send()
        # or on_command here; the user must separately submit the edited phrase.
        current=self.ui.command_input.text()
        if current.strip() and current!=text:
            if QMessageBox.question(self,"Заменить черновик?",
                    "В строке команд уже есть текст. Заменить его выбранной фразой?",
                    QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:
                return False
        self.ui.go_page("home")
        self.ui.command_input.setText(text)
        self.ui.command_input.setFocus()
        from .command_catalog import first_placeholder
        position,length=first_placeholder(text)
        if position>=0:self.ui.command_input.setSelection(position,length)
        return True

