"""Layout and visual tokens for the workflows tab in the main Qt shell."""
from PySide6.QtCore import QByteArray, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractScrollArea, QBoxLayout, QButtonGroup, QDialog, QFrame,
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from . import qt_colors


DARK = {
    "text": "#f5f6fa", "muted": "#b0b3c2", "disabled": "#777b89",
    "stroke": "rgba(255,255,255,26)", "rule": "rgba(255,255,255,20)",
    "glass": "rgba(32,32,38,168)", "field": "rgba(255,255,255,11)",
    "hover": "rgba(255,255,255,18)", "active": "rgba(255,255,255,26)",
    "accent": "#9acaff", "primary": "#b7d8ff", "primary_text": "#101f34",
    "canvas": "#151824", "dot": "#39818dbd", "node": "#232735",
    "selected": "#283953", "node_edge": "#515974", "line": "#8294c2",
    "group_fill": "#0e8396cf", "menu": "#242631", "danger": "#ff938b",
}
LIGHT = {
    **DARK, "text": "#171922", "muted": "#4c5266", "disabled": "#6a6e7b",
    "stroke": "rgba(37,43,70,30)", "rule": "rgba(37,43,70,23)",
    "glass": "rgba(255,255,255,175)", "field": "rgba(37,47,76,13)",
    "hover": "rgba(37,47,76,19)", "active": "rgba(37,47,76,28)",
    "accent": "#175fae", "primary": "#175fae", "primary_text": "#ffffff",
    "canvas": "#edf0f8", "dot": "#49607196", "node": "#f8f9fe",
    "selected": "#e3eeff", "node_edge": "#8b95b4", "line": "#546998",
    "group_fill": "#11728ac1", "menu": "#f9fafd", "danger": "#af2f2c",
}
NEXUS = {
    **DARK, "glass": "rgba(21,31,44,201)", "accent": "#93dbef",
    "primary": "#9bdded", "primary_text": "#0d2630", "canvas": "#101d30",
    "dot": "#426f9cbb", "node": "#1c2b3e", "selected": "#203b51",
    "node_edge": "#47657d", "line": "#7daec9", "group_fill": "#0d69a8cb",
    "menu": "#1c2a3a",
}

# Stroke paths are the inline symbols from constructor-v2.html.
ICONS = {
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "minus": '<path d="M5 12h14"/>',
    "save": '<path d="M5 3h12l4 4v14H3V3h2ZM7 3v7h10V3M7 21v-7h10v7"/>',
    "play": '<path d="m8 5 12 7-12 7Z"/>',
    "more": '<path d="M5 12h.01M12 12h.01M19 12h.01" stroke-width="3"/>',
    "undo": '<path d="m9 5-5 5 5 5M4 10h10a5 5 0 0 1 0 10h-2"/>',
    "redo": '<path d="m15 5 5 5-5 5m5-5H10a5 5 0 0 0 0 10h2"/>',
    "fit": '<path d="M9 4H4v5m11-5h5v5m0 6v5h-5m-6 0H4v-5"/><rect x="9" y="9" width="6" height="6" rx="1"/>',
    "panel": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M15 5v14"/>',
    "close": '<path d="m6 6 12 12M18 6 6 18"/>',
    "copy": '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
    "trash": '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 10v6m4-6v6"/>',
    "trigger": '<path d="m13 2-8 12h6l-1 8 9-12h-6Z"/>',
    "window": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/>',
}


def workflow_icon(name, color, disabled, dpr):
    icon = QIcon()
    for mode, ink in ((QIcon.Mode.Normal, color), (QIcon.Mode.Disabled, disabled)):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
               f'fill="none" stroke="{ink}" stroke-width="1.65" stroke-linecap="round" '
               f'stroke-linejoin="round">{ICONS[name]}</svg>')
        side = round(18*dpr)
        pixmap = QPixmap(side, side)
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        QSvgRenderer(QByteArray(svg.encode("ascii"))).render(painter, QRectF(0, 0, 18, 18))
        painter.end()
        icon.addPixmap(pixmap, mode)
    return icon


def panel(name):
    widget = QWidget()
    widget.setObjectName(name)
    widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    return widget


def label(text, name="workflowMuted"):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(name)
    return widget


def neutral():
    return panel("workflowNeutral")


def numbered(count, forms):
    index = 2 if 11 <= count % 100 <= 14 else {1: 0, 2: 1, 3: 1, 4: 1}.get(count % 10, 2)
    return f"{count} {forms[index]}"


def row(widget=None, margins=(0, 0, 0, 0), spacing=6):
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return layout


def column(widget, margins=(0, 0, 0, 0), spacing=6):
    layout = widget.layout() or QVBoxLayout(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return layout


class WorkflowWorkspace(QWidget):
    def __init__(self, page, theme_key, window):
        super().__init__(page)
        self.page = page
        self.theme_key = theme_key
        self.host_window = window
        self.colors = DARK
        self._icons = []
        self._style_key = None
        self._bands = None
        self._compact = False
        self._tab = 0
        self._graph_key = None
        self._guide_dialog = None
        self.node_labels = {"trigger": "Триггер"}
        self._node_icons = {}
        self._node_heading = QFont("Inter")
        self._node_heading.setPixelSize(18)
        self._node_heading.setWeight(QFont.Weight.DemiBold)
        self._node_meta = QFont("Inter")
        self._node_meta.setPixelSize(15)
        self.setObjectName("workflowWorkspace")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.layout_row = row(self, (1, 1, 1, 1), 0)
        outer = page.layout()
        outer.setSpacing(8)
        outer.insertWidget(0, page.document_title)
        page.document_title.setObjectName("workflowTitle")
        page.document_title.setContentsMargins(4, 0, 0, 0)
        page.document_title.setFixedHeight(28)
        outer.removeItem(page._middle)
        outer.addWidget(self, 1)
        self._make_document()
        self._make_graph()
        self._make_inspector()
        self._make_notice()
        self.refresh_style()
        self.reflow(page.width())
        self.sync_graph()
        page._sync_toolbar()

    def _set_icon(self, button, name, description=None, tone="text", size=15):
        if description:
            button.setAccessibleName(description)
            button.setToolTip(description)
            button.setText("")
        button.setIconSize(QSize(size, size))
        self._icons.append((button, name, tone))

    def _make_document(self):
        p = self.page
        document = p.document_card
        document.setObjectName("workflowDocument")
        document_layout = column(document, (8, 7, 8, 7), 5)
        # The standalone editor keeps its toolbar grouping. Only its native
        # controls are moved into the compact toolbar in this shell.
        p.workflow_guide.toggle.hide()
        for item in (document_layout.itemAt(0).layout(), p._top_layout):
            document_layout.removeItem(item)
        for panel_widget in (p._file_group, p._secondary_toolbar):
            panel_widget.hide()
        first = neutral()
        second = neutral()
        self._doc_rows = (row(first), row(second))
        document_layout.insertWidget(0, first)
        document_layout.insertWidget(1, second)
        self._second_row = second
        self.more = QPushButton()
        self.more.setFixedSize(28, 28)
        self._set_icon(self.more, "more", "Ещё")
        self.more.clicked.connect(self._show_menu)
        self._separator = QFrame()
        self._separator.setObjectName("workflowRule")
        self._separator.setFixedSize(1, 16)
        self._document_actions = (p.new_button, p.open_button, p.save_button, self._separator,
                                  p.run_button, p.stop_button, self.more)
        for button in (p.new_button, p.open_button, p.save_button, p.run_button, p.stop_button):
            button.setMinimumWidth(0)
            button.setFixedHeight(28)
            button.setProperty("workflowDocumentAction", True)
        for widget in (p.saved, p.name, p.triggers):
            widget.setFixedHeight(28)
            widget.setMinimumWidth(0)
            widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        for widget in (p.enabled, p.continue_error):
            widget.setFixedHeight(28)
        p.name.setPlaceholderText("Название сценария")
        p.saved.setMaximumWidth(16777215)
        p.save_button.setObjectName("workflowPrimary")
        for button, icon in ((p.new_button, "plus"), (p.save_button, "save"), (p.run_button, "play")):
            self._set_icon(button, icon, tone="primary_text" if button is p.save_button else "text", size=13)
            button.setProperty("workflowDocIcon", True)
        p._meta_layout.setHorizontalSpacing(6)
        p._meta_layout.setVerticalSpacing(4)

    def _make_graph(self):
        p = self.page
        canvas = p.canvas_card
        canvas.setObjectName("workflowGraph")
        canvas.setMinimumWidth(0)
        canvas.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.layout_row.addWidget(canvas, 1)
        layout = column(canvas, (9, 0, 9, 0), 0)
        layout.removeItem(p.graph_header)
        layout.removeItem(p.graph_footer)
        header = neutral()
        header.setObjectName("workflowGraphHeader")
        self._graph_header_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, header)
        self._graph_header_layout.setContentsMargins(4, 0, 1, 0)
        self._graph_header_layout.setSpacing(3)
        title = neutral()
        title_row = row(title)
        p.graph_title.setObjectName("workflowHeading")
        p.graph_summary.setObjectName("workflowMuted")
        p.graph_summary.setWordWrap(False)
        p.graph_summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title_row.addWidget(p.graph_title)
        title_row.addWidget(p.graph_summary, 1)
        self._graph_header_layout.addWidget(title, 1)
        controls = neutral()
        tools = row(controls, spacing=2)
        p.zoom_label.setMinimumWidth(37)
        p.zoom_label.setObjectName("workflowMuted")
        controls_list = (
            (p.undo_button, "undo", "Отменить изменение (Ctrl+Z)"),
            (p.redo_button, "redo", "Вернуть изменение (Ctrl+Y)"),
            (p.zoom_out, "minus", "Уменьшить масштаб (Ctrl+−)"),
            (p.zoom_in, "plus", "Увеличить масштаб (Ctrl++)"),
            (p.fit_button, "fit", "Весь граф (Ctrl+0)"),
            (p.expand_canvas, "panel", "Инспектор"),
        )
        for button, icon, description in controls_list:
            button.setFixedSize(30, 30)
            self._set_icon(button, icon, description)
        for widget in (p.undo_button, p.redo_button, None, p.zoom_out, p.zoom_label,
                       p.zoom_in, p.fit_button, None, p.expand_canvas):
            if widget is None:
                widget = QFrame()
                widget.setObjectName("workflowRule")
                widget.setFixedSize(1, 16)
            tools.addWidget(widget)
        self._graph_header_layout.addWidget(controls, 0, Qt.AlignmentFlag.AlignRight)
        layout.insertWidget(0, header)
        self._graph_header_widget = header
        p.view.setMinimumSize(0, 55)
        p.view.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        p.view.setFrameShape(QFrame.Shape.NoFrame)
        p.view.workspace = self
        p.triggers.textChanged.connect(lambda: p.cards["trigger"].update() if "trigger" in p.cards else None)
        p.link_hint.setObjectName("workflowMuted")
        p.link_hint.setWordWrap(False)
        p.link_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        p.link_cancel.setMinimumWidth(0)
        p.link_cancel.setFixedHeight(26)
        footer = neutral()
        footer.setFixedHeight(34)
        footer_layout = row(footer, (4, 0, 1, 0), 4)
        footer_layout.addWidget(p.link_hint, 1)
        footer_layout.addWidget(p.link_cancel)
        layout.addWidget(footer)

    def _make_inspector(self):
        p = self.page
        p.inspector_scroll.takeWidget()
        original = p.inspector
        original.setParent(p)
        original.hide()
        p.inspector = panel("workflowInspector")
        p.inspector.setAccessibleName("Инспектор")
        self.layout_row.addWidget(p.inspector)
        layout = column(p.inspector, (10, 0, 10, 0), 0)
        heading = neutral()
        heading.setFixedHeight(48)
        header = row(heading, (2, 0, 1, 0))
        header.addWidget(label("Инспектор", "workflowHeading"), 1)
        self._close = QPushButton()
        self._close.setFixedSize(30, 30)
        self._set_icon(self._close, "close", "Закрыть инспектор")
        self._close.clicked.connect(lambda: p.expand_canvas.setChecked(False))
        header.addWidget(self._close)
        esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), p.inspector)
        esc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        esc.activated.connect(self._close_drawer)
        self._inspector_heading = heading
        layout.addWidget(heading)
        add_strip = neutral()
        add = row(add_strip, (0, 0, 0, 9))
        p.library.setMinimumWidth(0)
        p.library.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        p.add_button.setText("Добавить")
        p.add_button.setAccessibleName("Добавить блок")
        p.add_button.setObjectName("workflowFilled")
        add.addWidget(p.library, 1)
        add.addWidget(p.add_button)
        layout.addWidget(add_strip)
        tabs = panel("workflowInspectorTabs")
        tab_row = row(tabs, (3, 3, 3, 3), 2)
        group = QButtonGroup(tabs)
        group.idClicked.connect(self._select_tab)
        p.section_buttons = []
        for index, name in enumerate(("Блок", "Связи", "Группы")):
            button = QPushButton(name)
            button.setObjectName("workflowTab")
            button.setCheckable(True)
            button.setFixedHeight(28)
            group.addButton(button, index)
            tab_row.addWidget(button, 1)
            p.section_buttons.append(button)
        layout.addWidget(tabs)
        p.inspector_scroll.setObjectName("workflowInspectorScroll")
        p.inspector_scroll.setFrameShape(QFrame.Shape.NoFrame)
        p.inspector_scroll.viewport().setObjectName("workflowNeutral")
        p.inspector_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        p.inspector_scroll.setMinimumSize(0, 0)
        p.inspector_scroll.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        body = panel("workflowInspectorBody")
        body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        body_layout = column(body, (2, 10, 2, 10), 0)
        self._panes = [neutral() for _ in p.section_buttons]
        for pane in self._panes:
            body_layout.addWidget(pane)
        body_layout.addStretch(1)
        p.inspector_scroll.setWidget(body)
        layout.addWidget(p.inspector_scroll, 1)
        self._make_block_panel()
        self._make_links_panel()
        self._make_groups_panel()
        self._footer = panel("workflowInspectorFooter")
        footer = row(self._footer, (0, 5, 0, 8), 4)
        p.apply_button.setText("Применить")
        p.apply_button.setAccessibleName("Применить параметры")
        p.apply_button.setObjectName("workflowFilled")
        footer.addWidget(p.apply_button)
        footer.addStretch(1)
        for button, icon, description in ((p.duplicate_button, "copy", "Копировать блок"),
                                           (p.remove_button, "trash", "Удалить выбранный блок")):
            button.setFixedSize(30, 29)
            self._set_icon(button, icon, description, "danger" if icon == "trash" else "text")
            footer.addWidget(button)
        layout.addWidget(self._footer)
        self._select_tab(0)

    def _add_field(self, layout, caption, field):
        title = label(caption)
        title.setBuddy(field)
        field.setMinimumSize(0, 33)
        field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(title)
        layout.addWidget(field)

    def _make_block_panel(self):
        p = self.page
        layout = column(self._panes[0], spacing=6)
        self._add_field(layout, "Выбранный блок", p.node_picker)
        p.selection_caption.hide()
        p.parameter_editor.setObjectName("workflowNeutral")
        p.parameter_editor.advanced.clicked.connect(self._update_parameter_hint)
        self._block_hint = label("")
        self._block_hint.setWordWrap(True)
        layout.addWidget(self._block_hint)
        layout.addWidget(p.parameter_editor)

    def _make_links_panel(self):
        p = self.page
        layout = column(self._panes[1])
        self._add_field(layout, "Выход из блока", p.source)
        self._add_field(layout, "Вход в блок", p.target)
        buttons = neutral()
        actions = row(buttons, spacing=4)
        p.connect_button.setObjectName("workflowFilled")
        p.disconnect_button.setFixedSize(30, 29)
        self._set_icon(p.disconnect_button, "trash", "Удалить выбранную связь", "danger")
        actions.addWidget(p.connect_button)
        actions.addWidget(p.disconnect_button)
        actions.addStretch(1)
        layout.addWidget(buttons)
        layout.addWidget(label("Связи на схеме", "workflowHeading"))
        self._edges = self._list(layout, "Связи на схеме")
        self._edges.itemActivated.connect(self._pick_edge)
        self._edges.itemClicked.connect(self._pick_edge)
        self._empty_edges = label("Связей пока нет.")
        layout.addWidget(self._empty_edges)
        for combo in (p.source, p.target):
            combo.currentIndexChanged.connect(self._sync_endpoints)

    def _make_groups_panel(self):
        p = self.page
        layout = column(self._panes[2])
        self._groups_layout = layout
        self._group_actions_prioritized = False
        layout.addWidget(label("Визуальные группы", "workflowHeading"))
        self._groups = self._list(layout, "Визуальные группы")
        self._groups.itemActivated.connect(self._pick_group)
        self._groups.itemClicked.connect(self._pick_group)
        self._empty_groups = label("На схеме пока нет групп.")
        layout.addWidget(self._empty_groups)
        p.group_button.setObjectName("workflowFilled")
        for button in (p.group_button, p.select_group_button, p.rename_group_button, p.ungroup_button):
            button.setMinimumHeight(30)
            layout.addWidget(button)
        hint = label("Для группировки выберите два свободных блока с Ctrl или Shift.")
        hint.setWordWrap(True)
        self._groups_hint = hint
        layout.addWidget(hint)

    def _reflow_group_actions(self, compact):
        """Keep primary group/ungroup controls above the growing list in a drawer."""
        p = self.page
        layout = self._groups_layout
        for button in (p.group_button, p.ungroup_button):
            layout.removeWidget(button)
        if compact:
            # Same widgets, widths, styles and callbacks. List growth must not
            # push the undo-group action below the visible drawer controls.
            layout.insertWidget(1, p.group_button)
            layout.insertWidget(2, p.ungroup_button)
        else:
            # Restore the approved desktop order, including its original list.
            layout.insertWidget(layout.indexOf(p.select_group_button), p.group_button)
            layout.insertWidget(layout.indexOf(self._groups_hint), p.ungroup_button)

    def _sync_group_action_order(self):
        # The Groups list can grow below a narrow drawer or a short side panel.
        # Use the available workspace height, not the theme or window width.
        prioritized = self._compact or self.height() < 330
        if prioritized != self._group_actions_prioritized:
            self._group_actions_prioritized = prioritized
            self._reflow_group_actions(prioritized)

    @staticmethod
    def _list(layout, name):
        widget = QListWidget()
        widget.setObjectName("workflowList")
        widget.setAccessibleName(name)
        widget.setUniformItemSizes(True)
        widget.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustIgnored)
        widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        widget.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(widget)
        return widget

    def _select_tab(self, index):
        self._tab = index
        self.page.section_buttons[index].setChecked(True)
        for i, pane in enumerate(self._panes):
            pane.setVisible(i == index)
        self.page.inspector_scroll.verticalScrollBar().setValue(0)
        self.page._sync_toolbar()
        if hasattr(self,"_notice_timer") and not self.page.status.isHidden():
            self._place_notice()

    def sync_selection(self, single):
        p = self.page
        ids = p._selected_card_ids()
        if single:
            self._block_hint.hide()
        else:
            text = "Выберите блок на схеме или в списке, чтобы изменить его параметры."
            if len(ids) > 1:
                text = "Выбрано несколько блоков. Их можно объединить во вкладке «Группы»."
            elif "trigger" in ids:
                text = "Фразы запуска редактируются в настройках сценария над схемой."
            self._block_hint.setText(text)
            self._block_hint.show()
        p.parameter_editor.setVisible(single)
        self._update_parameter_hint()
        self._footer.setVisible(self._tab == 0 and single)
        self._sync_endpoints()

    def _update_parameter_hint(self):
        editor = self.page.parameter_editor
        editor.help.setVisible(not editor.raw.isHidden())

    def update_node_labels(self):
        nodes = self.page.draft.model["nodes"]
        totals = {}
        for node in nodes:
            title = node["title"]
            totals[title] = totals.get(title, 0)+1
        seen = {}
        self.node_labels = {"trigger": "Триггер"}
        for node in nodes:
            title = node["title"]
            seen[title] = seen.get(title, 0)+1
            self.node_labels[node["id"]] = f"{title} · {seen[title]}" if totals[title] > 1 else title

    def paint_canvas(self, painter, rect, scale):
        painter.fillRect(rect, QColor(self.colors["canvas"]))
        step = 19/max(.005, scale)
        x0 = int(rect.left()//step)
        y0 = int(rect.top()//step)
        xs = range(x0, int(rect.right()//step)+1)
        ys = range(y0, int(rect.bottom()//step)+1)
        pen = QPen(QColor(self.colors["dot"]), 1.8)
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawPoints([QPointF(x*step, y*step) for x in xs for y in ys])

    def paint_node(self, card, painter):
        c = self.colors
        bounds = card.rect()
        selected = card.isSelected()
        state = getattr(card, "last_state", "")
        tone = {"running": c["accent"], "ok": qt_colors.glass_role("green"), "failed": c["danger"]}.get(state)
        border = QColor(tone or (c["accent"] if selected else c["node_edge"]))
        fill = QColor(c["selected"] if selected else c["node"])
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(border, 1.8))
        painter.setBrush(fill)
        painter.drawRoundedRect(bounds, 16, 16)
        tile = QColor(c["accent"])
        tile.setAlpha(40)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tile)
        center = bounds.center().y()
        painter.drawRoundedRect(QRectF(13, center-17, 34, 34), 10, 10)
        icon = self._node_icons["trigger" if card.node_id == "trigger" else "window"]
        icon.paint(painter, QRectF(19, center-11, 22, 22).toRect())
        painter.setFont(self._node_heading)
        painter.setPen(QColor(c["text"]))
        width = int(bounds.width()-69)
        title = " ".join(self.node_labels.get(card.node_id, card.title).split())
        metrics = painter.fontMetrics()
        lines = [title]
        if metrics.horizontalAdvance(title) > width:
            end = next((i for i in range(min(90, len(title)), 0, -1)
                        if metrics.horizontalAdvance(title[:i]) <= width), 1)
            split = title.rfind(" ", 0, end+1)
            split = split if split > 0 else end
            lines = [title[:split], metrics.elidedText(title[split:].strip(), Qt.TextElideMode.ElideRight, width)]
        align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        for i, line in enumerate(lines):
            painter.drawText(QRectF(57, center-21 if len(lines) == 1 else center-32+20*i, width, 22), align, line)
        status = {"running": "В работе", "ok": "Готово", "failed": "Ошибка"}.get(state)
        kinds = {"command":"Команда", "notify":"Сообщение", "wait":"Пауза", "parallel":"Ветвление",
                 "condition":"Условие", "repeat":"Повтор", "variable":"Переменная"}
        meta = status or (self.page.triggers.text().split(",")[0].strip() if card.node_id == "trigger" else kinds.get(card.kind, ""))
        painter.setFont(self._node_meta)
        painter.setPen(QColor(tone or c["muted"]))
        painter.drawText(QRectF(57, center+6 if len(lines) == 1 else center+12, width, 18), align,
                         painter.fontMetrics().elidedText(meta or "Начало", Qt.TextElideMode.ElideRight, width))
        painter.setBrush(fill)
        painter.setPen(QPen(QColor(c["line"]), 1.6))
        ports = (bounds.right(),) if card.node_id == "trigger" else (bounds.left(), bounds.right())
        for x in ports:
            painter.drawEllipse(QPointF(x, center), 5, 5)
        highlight = bounds.right() if card.node_id == self.page._pending_source else bounds.left()
        if card.node_id == self.page._pending_source or card.node_id in self.page._pending_targets:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(c["accent"]), 2))
            painter.drawEllipse(QPointF(highlight, center), 8, 8)
        painter.restore()

    def clear_edge_path(self, path, source, target, start, end):
        blockers = [card.sceneBoundingRect() for card in self.page.cards.values()
                    if card not in (source, target) and path.intersects(card.sceneBoundingRect())]
        if not blockers:
            return path
        above = min(box.top() for box in blockers)-14
        below = max(box.bottom() for box in blockers)+14
        lane = min((above, below), key=lambda y: abs(y-start.y())+abs(y-end.y()))
        bend = min(45, (end.x()-start.x())*.22)
        routed = QPainterPath(start)
        routed.cubicTo(start.x()+bend, start.y(), start.x()+bend, lane, start.x()+2*bend, lane)
        routed.lineTo(end.x()-2*bend, lane)
        routed.cubicTo(end.x()-bend, lane, end.x()-bend, end.y(), end.x(), end.y())
        return routed

    def sync_graph(self):
        p = self.page
        edges = tuple((e["from"], e["to"], p._node_label(e["from"]), p._node_label(e["to"]))
                      for e in p.draft.model["edges"])
        groups = tuple((g.get("name", "") or "Группа", tuple(g["node_ids"]))
                       for g in p.draft.model.get("groups", []))
        p.graph_summary.setText(
            f"{numbered(len(p.cards), ('блок', 'блока', 'блоков'))} · "
            f"{numbered(len(edges), ('связь', 'связи', 'связей'))}"
        )
        p.graph_summary.setToolTip(p.graph_summary.text())
        if self._graph_key != (edges, groups):
            self._graph_key = (edges, groups)
            for widget, empty, items in (
                (self._edges, self._empty_edges, [(f"{a} → {b}", (s, t)) for s, t, a, b in edges]),
                (self._groups, self._empty_groups, [(f"{n} · {len(ids)}", ids) for n, ids in groups]),
            ):
                widget.clear()
                for title, payload in items:
                    item = QListWidgetItem(title)
                    item.setData(Qt.ItemDataRole.UserRole, payload)
                    item.setToolTip(title)
                    widget.addItem(item)
                widget.setVisible(bool(items))
                empty.setVisible(not items)
            self._fit_lists()
        self._sync_endpoints()

    def _fit_lists(self):
        for widget in (self._edges, self._groups):
            if widget.count():
                widget.setFixedHeight(widget.count()*max(24, widget.sizeHintForRow(0)) + 2)

    def _sync_endpoints(self, *_):
        p = self.page
        source, target = p.source.currentData(), p.target.currentData()
        edges = p.draft.model["edges"]
        linked = any(edge["from"] == source and edge["to"] == target for edge in edges)
        p.connect_button.setEnabled(not p._running() and bool(source and target) and not linked)
        p.disconnect_button.setEnabled(not p._running() and linked)

    def _pick_edge(self, item):
        source, target = item.data(Qt.ItemDataRole.UserRole)
        self.page.source.setCurrentIndex(self.page.source.findData(source))
        self.page.target.setCurrentIndex(self.page.target.findData(target))

    def _pick_group(self, item):
        p = self.page
        if p._running():
            return
        for node_id in item.data(Qt.ItemDataRole.UserRole):
            card = p.cards.get(node_id)
            if card is not None:
                p._pick_node(p.node_picker.findData(node_id))
                if p.selected == node_id:
                    p.select_group()
                break

    def _show_menu(self):
        p = self.page
        menu = QMenu(self.more)
        menu.setObjectName("workflowMenu")
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        for button in (p.resume_button, p.arrange_button, p.delete_button):
            action = menu.addAction(button.text())
            action.setEnabled(button.isEnabled())
            action.triggered.connect(button.click)
        menu.addSeparator()
        menu.addAction("Открыть инструкцию", self._show_guide)
        menu.popup(self.more.mapToGlobal(self.more.rect().bottomLeft()))

    def _show_guide(self):
        p = self.page
        guide = p.workflow_guide
        if self._guide_dialog is None:
            dialog = QDialog(self)
            dialog.setObjectName("workflowGuideDialog")
            dialog.setWindowTitle("Как создать сценарий")
            dialog.resize(495, 400)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(guide)
            column(dialog, (9, 9, 9, 9)).addWidget(scroll)
            guide.next.clicked.connect(lambda: dialog.accept() if guide.body.isHidden() else None)
            dialog.finished.connect(lambda: guide.set_expanded(False))
            self._guide_dialog = dialog
        guide.set_expanded(True)
        self._guide_dialog.open()

    def _make_notice(self):
        notice = self.page.status
        self.page.layout().removeWidget(notice)
        notice.setParent(self)
        notice.setObjectName("workflowNotice")
        notice.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        notice.setTextFormat(Qt.TextFormat.PlainText)
        notice.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        notice.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        notice.clear()
        notice.hide()
        notice.on_message = self._message
        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.timeout.connect(notice.hide)

    def _message(self, text):
        notice = self.page.status
        notice.setVisible(bool(text))
        if text:
            self._place_notice()
            self._notice_timer.start(6200)

    def _place_notice(self):
        notice = self.page.status
        width = min(max(1, self.width()-20), 360)
        left = self.width()-width-10
        if self._group_actions_prioritized and self._tab == 2 and not self.page.inspector.isHidden():
            # Keep the existing notice on the uncovered graph rather than over
            # the primary drawer actions. At extreme narrow sizes retain the
            # old safe fallback instead of introducing an unusably narrow toast.
            drawer_x = self.mapFromGlobal(self.page.inspector.mapToGlobal(self.page.inspector.rect().topLeft())).x()
            if drawer_x >= 200:
                width = min(drawer_x-20, 360)
                left = 10
        height = max(30, notice.heightForWidth(width))
        notice.setGeometry(left, max(1, self.height()-height-40), width, height)
        notice.raise_()

    def reflow(self, width):
        p = self.page
        compact = width < 710
        wrap_document = width < 510
        wrap_metadata = width < 605
        inspector_width = 304 if self.host_window.width() >= 1280 else 274
        bands = (compact, wrap_document, wrap_metadata, inspector_width)
        if bands == self._bands:
            return
        was_compact = self._compact
        self._compact = compact
        self._bands = bands
        for toolbar in self._doc_rows:
            while toolbar.count():
                toolbar.takeAt(0)
            toolbar.setSpacing(4 if wrap_document else 6)
        self._doc_rows[0].addWidget(p.saved, 1)
        for widget in self._document_actions:
            self._doc_rows[int(wrap_document)].addWidget(widget)
            widget.setVisible(not (wrap_document and widget is self._separator))
        self._second_row.setVisible(wrap_document)
        for button, name, tone in self._icons:
            if button.property("workflowDocIcon"):
                button.setIcon(QIcon() if wrap_document else workflow_icon(
                    name, self.colors[tone], self.colors["disabled"], self.devicePixelRatioF()))
        for button in self._document_actions:
            button.setProperty("tight", wrap_document)
            button.style().unpolish(button)
            button.style().polish(button)
        meta = p._meta_layout
        while meta.count():
            meta.takeAt(0)
        for col in range(4):
            meta.setColumnStretch(col, 0)
        meta.addWidget(p.name, 0, 0)
        meta.addWidget(p.triggers, 0, 1)
        meta.addWidget(p.enabled, int(wrap_metadata), 0 if wrap_metadata else 2)
        meta.addWidget(p.continue_error, int(wrap_metadata), 1 if wrap_metadata else 3)
        meta.setColumnStretch(0, 2)
        meta.setColumnStretch(1, 3)
        if compact:
            self.layout_row.removeWidget(p.inspector)
            p.inspector.setProperty("drawer", True)
        else:
            self.layout_row.addWidget(p.inspector)
            p.inspector.setProperty("drawer", False)
            p.inspector.setFixedWidth(inspector_width)
        p.inspector.style().unpolish(p.inspector)
        p.inspector.style().polish(p.inspector)
        if was_compact != compact:
            p.expand_canvas.setChecked(False)
        self.sync_inspector()

    def _close_drawer(self):
        if self._compact:
            self.page.expand_canvas.setChecked(False)
            self.page.expand_canvas.setFocus()

    def sync_inspector(self):
        p = self.page
        expanded = p.expand_canvas.isChecked()
        p.inspector.setVisible(expanded if self._compact else not expanded)
        self._close.setVisible(self._compact)
        name = ("Закрыть инспектор" if expanded else "Открыть инспектор") if self._compact else (
            "Показать инспектор" if expanded else "Расширить схему")
        p.expand_canvas.setToolTip(name)
        p.expand_canvas.setAccessibleName(name)
        self._arrange_workspace()

    def _arrange_workspace(self):
        p = self.page
        self._sync_group_action_order()
        width = self.width()-p.inspector.width() if not self._compact and not p.inspector.isHidden() else self.width()
        two_lines = width < 390
        direction = QBoxLayout.Direction.TopToBottom if two_lines else QBoxLayout.Direction.LeftToRight
        self._graph_header_layout.setDirection(direction)
        self._graph_header_widget.setFixedHeight(60 if two_lines else 48)
        if self._compact and not p.inspector.isHidden():
            # At the minimum window size the shell's navigation leaves too
            # little height for the form inside the graph. Use the editor
            # area while the user actively edits, with the same controls.
            host = p if self.height() < 240 else self
            if p.inspector.parentWidget() is not host:
                p.inspector.setParent(host)
                p.inspector.show()
            width = max(1, min(302, host.width()-12))
            p.inspector.setFixedWidth(width)
            p.inspector.setGeometry(host.width()-width-6, 6, width, max(1, host.height()-12))
            p.inspector.raise_()
        if not p.status.isHidden():
            self._place_notice()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh_style()
        self._arrange_workspace()

    def refresh_style(self):
        p = self.page
        key = self.theme_key()
        window = self.host_window
        scale = min(window.width()/1366, window.height()/768)
        px = max(11, min(15, round(15*scale)))
        dpr = self.devicePixelRatioF()
        style_key = (key, px, dpr)
        if self._style_key == style_key:
            return
        self._style_key = style_key
        self.colors = {"b_dark": DARK, "b_light": LIGHT, "nexus": NEXUS}.get(key, DARK)
        if key not in ("b_dark", "b_light", "nexus"):
            self.colors = {**DARK, **{role: qt_colors.glass_role(source) for role, source in (
                ("text", "ink"), ("muted", "muted"), ("disabled", "disabled"),
                ("accent", "accent"), ("primary", "primary_top"), ("primary_text", "primary_ink"),
                ("canvas", "card_bottom"), ("node", "raised_bottom"), ("menu", "card_top"),
                ("selected", "selected_bottom"), ("node_edge", "edge"), ("line", "graph_primary"),
                ("danger", "red"),
            )}}
        p.setStyleSheet(qt_colors.flat_button_rims(workspace_style(self.colors, px)))
        self._node_icons = {name: workflow_icon(name, self.colors["accent"], self.colors["disabled"], dpr)
                            for name in ("trigger", "window")}
        for button, name, tone in self._icons:
            if not button.property("workflowDocIcon") or not (self._bands and self._bands[1]):
                button.setIcon(workflow_icon(name, self.colors[tone], self.colors["disabled"], dpr))
        self._fit_lists()
        p.view.viewport().update()


def workspace_style(c, px):
    return f"""
        QWidget {{
            font-family: Inter; font-size: {px}px; font-weight: 400;
            color: {c['text']}; outline: 0;
        }}
        QWidget#workflowDocument, QWidget#workflowWorkspace {{
            background: {c['glass']}; border: 1px solid transparent; border-radius: 19px;
        }}
        QWidget#workflowDocument {{ border-radius: 17px; }}
        QWidget#workflowGraph, QWidget#workflowGraphHeader, QWidget#workflowInspectorBody, QWidget#workflowInspectorScroll,
        QWidget#workflowNeutral {{ background: transparent; border: 0; }}
        QDialog#workflowGuideDialog {{ background: {c['menu']}; }}
        QWidget#workflowInspector {{ background: transparent; border-left: 1px solid {c['rule']}; }}
        QWidget#workflowInspector[drawer="true"] {{
            background: {c['menu']}; border: 1px solid transparent; border-radius: 13px;
        }}
        QLabel#workflowTitle {{ font-size: {max(16, px+4)}px; font-weight: 650; }}
        QLabel#workflowHeading {{ font-size: {px+1}px; font-weight: 650; }}
        QLabel#workflowMuted, QLabel#sectionCaption {{ color: {c['muted']}; }}
        QLabel#workflowNotice {{
            background: {c['menu']}; border: 1px solid {c['stroke']}; border-radius: 10px; padding: 6px 9px;
        }}
        QFrame#workflowRule {{ background: {c['stroke']}; border: 0; }}
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{
            min-height: 26px; border: 1px solid {c['stroke']}; border-radius: 9px;
            background: {c['field']}; padding: 0 8px; selection-background-color: {c['selected']};
        }}
        QPlainTextEdit {{ padding: 5px 7px; }}
        QComboBox {{ padding-right: 25px; }}
        QComboBox QAbstractItemView, QMenu#workflowMenu {{
            background: {c['menu']}; border: 1px solid {c['stroke']}; padding: 4px;
            selection-background-color: {c['selected']};
        }}
        QMenu#workflowMenu {{ border-radius: 10px; }}
        QMenu#workflowMenu::item {{ padding: 6px 14px; border-radius: 6px; }}
        QMenu#workflowMenu::item:selected {{ background: {c['active']}; }}
        QMenu#workflowMenu::item:disabled {{ color: {c['disabled']}; }}
        QPushButton {{
            min-height: 26px; border: 1px solid transparent; border-radius: 8px;
            background: transparent; padding: 0 7px;
        }}
        QPushButton[workflowDocumentAction="true"][tight="true"] {{ padding: 0 3px; }}
        QPushButton#workflowFilled, QWidget#workflowInspectorTabs {{
            background: {c['field']}; border: 1px solid {c['stroke']}; border-radius: 9px;
        }}
        QWidget#workflowInspectorTabs {{border-color:transparent;}}
        QPushButton#workflowPrimary {{ background: {c['primary']}; color: {c['primary_text']}; font-weight: 650; }}
        QPushButton:hover:enabled {{ background: {c['hover']}; }}
        QPushButton:pressed:enabled, QPushButton#workflowTab:checked {{ background: {c['active']}; }}
        QPushButton#workflowTab:checked {{ font-weight: 650; }}
        QPushButton#workflowPrimary:hover:enabled, QPushButton#workflowPrimary:pressed:enabled {{
            background: {c['accent']}; color: {c['primary_text']};
        }}
        QPushButton:disabled, QLineEdit:disabled, QComboBox:disabled, QCheckBox:disabled {{
            color: {c['disabled']};
        }}
        QPushButton#workflowPrimary:disabled {{ background: {c['active']}; color: {c['disabled']}; }}
        QPushButton:focus, QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus,
        QGraphicsView#workflowCanvas:focus {{ border: 1px solid {c['accent']}; }}
        QCheckBox {{ spacing: 5px; background: transparent; padding: 0; border: 0; min-height: 0; }}
        QCheckBox::indicator {{ width: 13px; height: 13px; border-radius: 3px; }}
        QCheckBox::indicator:focus {{ border: 1px solid {c['accent']}; }}
        QWidget#workflowInspectorFooter {{ background: transparent; border-top: 1px solid {c['rule']}; }}
        QGraphicsView#workflowCanvas {{
            background: {c['canvas']}; border: 1px solid {c['stroke']}; border-radius: 12px;
        }}
        QGraphicsView#workflowCanvas:!focus {{border-color:transparent;}}
        QListWidget#workflowList {{ background: transparent; border: none; }}
        QListWidget#workflowList::item {{ padding: 5px; border-radius: 6px; }}
        QListWidget#workflowList::item:hover, QListWidget#workflowList::item:selected {{
            background: {c['active']}; color: {c['text']};
        }}
        QScrollBar:vertical, QScrollBar:horizontal {{ background: transparent; border: 0; }}
        QScrollBar:vertical {{ width: 6px; }}
        QScrollBar:horizontal {{ height: 6px; }}
        QScrollBar::handle {{ background: {c['stroke']}; border-radius: 3px; min-height: 16px; min-width: 16px; }}
        QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
            background: transparent; width: 0; height: 0;
        }}
    """
