"""Responsive native chat bubbles. Plain text, selectable, and cached widgets."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QSize, QEvent
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QScrollArea, QWidget, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QSizePolicy, QPushButton
from shiboken6 import isValid
from .qt_icons import vector_icon


class CopyLatestButton(QPushButton):
    """The existing explicit copy action, small glyph on a full 44px target."""
    def __init__(self):
        super().__init__();self._copied=False
        self.setObjectName("chatCopy");self.setFixedSize(44,44)
        self.setAccessibleName("Копировать последний ответ Jar")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus);self.refresh_icon()
    def refresh_icon(self):
        self.setIcon(vector_icon("check" if self._copied else "copy","copy",20));self.setIconSize(QSize(20,20))
        self.setAccessibleDescription("Скопировано" if self._copied else "Копирует полный последний ответ только по нажатию")
        self.setToolTip(("Скопировано. " if self._copied else "")+self.accessibleName()+" (Ctrl+Shift+C)")
    def setText(self,text):
        # QtUI's established feedback timer calls setText; keep the button
        # icon-only instead of displaying/clipping a long confirmation label.
        self._copied=str(text)=="Скопировано";super().setText("");self.refresh_icon()

class RoundedChat(QScrollArea):
    def __init__(self, parent=None, *, display_limit=30, compact=False, assistant_name="JARVIS", continuous=False, transcript=False):
        super().__init__(parent)
        self._display_limit=max(1,min(30,int(display_limit)));self._compact=bool(compact);self._assistant_name=str(assistant_name);self._continuous=bool(continuous);self._transcript=bool(transcript);self._copy_button=None
        self.setObjectName("chatScroll")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.canvas=QWidget()
        self.canvas.setObjectName("chatCanvas")
        self.canvas.setMinimumWidth(0)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.layout_rows=QVBoxLayout(self.canvas)
        self.layout_rows.setContentsMargins(2,4 if self._compact else 8,2,4 if self._compact else 8)
        self.layout_rows.setSpacing(7 if self._transcript else 5 if self._continuous else 4 if self._compact else 12)
        self.layout_rows.addStretch(1)
        self.empty_card=QWidget();self.empty_card.setObjectName("chatEmptyCard")
        empty_layout=QVBoxLayout(self.empty_card);empty_layout.setContentsMargins(12,16,12,16);empty_layout.setSpacing(10)
        mark=QLabel("\u25c8");mark.setObjectName("chatEmptyTitle");mark.setAlignment(Qt.AlignmentFlag.AlignCenter);mark.setStyleSheet("font-size:30px;")
        empty_layout.addWidget(mark)
        heading=QLabel("\u0412\u0430\u0448 \u0434\u0438\u0430\u043b\u043e\u0433");heading.setObjectName("chatEmptyTitle");heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(heading)
        if self._compact:
            mark.hide();heading.hide();empty_layout.setContentsMargins(8,4,8,4);empty_layout.setSpacing(3)
        self.empty=QLabel("");self.empty.setObjectName("chatEmptyHint")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter);self.empty.setWordWrap(True)
        empty_layout.addWidget(self.empty)
        self.keys=QLabel("\u0418\u0441\u0442\u043e\u0440\u0438\u044f: \u0432\u0432\u0435\u0440\u0445/\u0432\u043d\u0438\u0437  \u00b7  Enter: \u043e\u0442\u043f\u0440\u0430\u0432\u0438\u0442\u044c")
        self.keys.setObjectName("chatEmptyHint")
        self.keys.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.keys)
        self.layout_rows.addWidget(self.empty_card)
        self.layout_rows.addStretch(1)
        self._messages=[]
        self._rows=[]
        self._width_cache={}
        self._scroll_scheduled=False
        self.setWidget(self.canvas)
        self.verticalScrollBar().setSingleStep(36)

    def set_assistant_name(self, display):
        if display == self._assistant_name:
            return
        self._assistant_name = display
        for (author, text), (_, _, body, name) in zip(self._messages, self._rows):
            if author != "user":
                name.setText(display)
                body.setAccessibleName(display + ": " + text)
        if self._copy_button is not None:
            self._copy_button.setAccessibleName("Копировать последний ответ — " + display)
            self._copy_button.refresh_icon()

    def setPlaceholderText(self, text):
        self.empty.setText(str(text))

    def toPlainText(self):
        return "\n\n".join(("Вы" if author=="user" else self._assistant_name)+": "+text for author,text in self._messages)

    def bind_latest_copy(self,button):
        if not self._transcript:return
        button.setAccessibleName("Копировать последний ответ — " + self._assistant_name)
        button.refresh_icon()
        self._copy_button=button;self._sync_latest_copy()
    def _detach_copy(self):
        button=self._copy_button
        if button is None or not isValid(button):return
        parent=button.parentWidget()
        if parent is not None and parent is not self.canvas and parent.layout() is not None:parent.layout().removeWidget(button)
        button.hide();button.setParent(self.canvas)
    def _sync_latest_copy(self):
        button=self._copy_button
        if button is None or not isValid(button):return
        target=next((row[1] for (author,_),row in reversed(list(zip(self._messages,self._rows))) if author!="user"),None)
        if target is not None and button.parentWidget() is target:return
        had_focus=button.hasFocus()
        self._detach_copy()
        if target is not None:
            button.setText("Копировать") # a new latest answer has not been copied
            target.layout().insertWidget(2,button,0,Qt.AlignmentFlag.AlignTop);button.show()
            if had_focus:button.setFocus(Qt.FocusReason.OtherFocusReason)
    def _append_transcript(self,author,text):
        user=author=="user"
        row=QWidget(self.canvas);row.setObjectName("chatRow");row.setMinimumWidth(0);row.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        outer=QHBoxLayout(row);outer.setContentsMargins(0,0,0,0);outer.setSpacing(0)
        turn=QFrame(row);turn.setObjectName("transcriptTurn");turn.setProperty("speaker","user" if user else "jar");turn.setMinimumWidth(0);turn.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        outer.addWidget(turn,0,Qt.AlignmentFlag.AlignRight if user else Qt.AlignmentFlag.AlignLeft);box=QHBoxLayout(turn);box.setContentsMargins(15,4,15,4);box.setSpacing(10)
        name=QLabel("Вы" if user else self._assistant_name,turn);name.setObjectName("transcriptNameUser" if user else "transcriptNameAssistant");name.setTextFormat(Qt.TextFormat.PlainText);name.setFixedWidth(54);name.setContentsMargins(0,5,0,5)
        body=QLabel(text,turn);body.setObjectName("transcriptText");body.setTextFormat(Qt.TextFormat.PlainText);body.setWordWrap(True);body.setContentsMargins(0,5,0,5)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse|Qt.TextInteractionFlag.TextSelectableByKeyboard);body.setSizePolicy(QSizePolicy.Policy.Fixed,QSizePolicy.Policy.Preferred);body.setMinimumWidth(0);body.setAccessibleName(("Вы: " if user else self._assistant_name+": ")+text)
        name.hide();box.addWidget(name,0,Qt.AlignmentFlag.AlignTop);box.addWidget(body,0,Qt.AlignmentFlag.AlignTop);box.addStretch(1)
        self.layout_rows.insertWidget(self.layout_rows.count()-1,row);self._rows.append((row,turn,body,name))

    def _append(self, author, text):
        if self._transcript:return self._append_transcript(author,text)
        is_user=author=="user"
        row=QWidget(self.canvas);row.setObjectName("chatRow")
        row.setMinimumWidth(0);row.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        horizontal=QHBoxLayout(row);horizontal.setContentsMargins(0,0,0,0);horizontal.setSpacing(0)
        bubble=QFrame(row)
        bubble.setObjectName("bubbleUser" if is_user else "bubbleAssistant")
        bubble.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        bubble.setSizePolicy(QSizePolicy.Policy.Fixed,QSizePolicy.Policy.Preferred)
        if self._continuous and not is_user:
            bubble.setStyleSheet("QFrame#bubbleAssistant{background:transparent;border:none;border-radius:0px;}")
        elif self._continuous:
            bubble.setStyleSheet("QFrame#bubbleUser{border-radius:18px;border-bottom-right-radius:7px;}")
        elif self._compact:
            # Qt cannot draw a 22px-radius corner on a 30px-high compact row.
            # Only geometry is overridden; global theme ink/fill/border stay.
            bubble.setStyleSheet("QFrame#bubbleUser{border-radius:11px;border-bottom-right-radius:5px;}QFrame#bubbleAssistant{border-radius:11px;border-bottom-left-radius:5px;}")
        box=QHBoxLayout(bubble) if self._compact and not self._continuous else QVBoxLayout(bubble)
        box.setContentsMargins(12,4,12,4) if self._compact else box.setContentsMargins(13,9,13,10)
        box.setSpacing(8 if self._compact else 3)
        name=QLabel("Вы" if is_user else self._assistant_name,bubble)
        name.setObjectName("bubbleNameUser" if is_user else "bubbleNameAssistant")
        name.setTextFormat(Qt.TextFormat.PlainText)
        body=QLabel(text,bubble);body.setObjectName("bubbleText")
        body.setTextFormat(Qt.TextFormat.PlainText);body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse|Qt.TextInteractionFlag.TextSelectableByKeyboard)
        body.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        body.setMinimumWidth(0);body.setAccessibleName(("Вы: " if is_user else self._assistant_name+": ")+text)
        if is_user:
            horizontal.addStretch(1);horizontal.addWidget(bubble,0,Qt.AlignmentFlag.AlignRight)
        else:
            horizontal.addWidget(bubble,0,Qt.AlignmentFlag.AlignLeft);horizontal.addStretch(1)
        if self._continuous:
            box.setContentsMargins(12,3,12,3);box.setSpacing(1)
            name.setStyleSheet("font-size:12px;font-weight:600;");body.setStyleSheet("font-size:15px;")
            box.addWidget(name);box.addWidget(body)
        elif self._compact:
            name.setStyleSheet("font-size:12px;font-weight:600;");body.setStyleSheet("font-size:13px;")
            name.hide();box.addWidget(name,0,Qt.AlignmentFlag.AlignTop);box.addWidget(body,1)
        else:box.addWidget(name);box.addWidget(body)
        # Keep a leading stretch so short conversations sit near the command dock.
        self.layout_rows.insertWidget(self.layout_rows.count()-1,row)
        self._rows.append((row,bubble,body,name))

    def _remove_first(self):
        row,turn,body,_=self._rows.pop(0)
        self._width_cache.pop(body,None)
        if self._copy_button is not None and isValid(self._copy_button) and self._copy_button.parentWidget() is turn:self._detach_copy()
        self.layout_rows.removeWidget(row);row.hide();row.deleteLater()

    def set_messages(self, log):
        new=[(str(author),str(text)) for author,text in log][-self._display_limit:]
        old=self._messages
        if new!=old:
            # A typical new message only creates one new bubble, not 30.
            if len(new)==len(old)+1 and new[:-1]==old:
                self._append(*new[-1])
            elif old and len(new)==len(old)==self._display_limit and new[:-1]==old[1:]:
                self._remove_first();self._append(*new[-1])
            elif len(new)==len(old)==len(self._rows) and all(a==b for (a,_),(b,_) in zip(new,old)):
                # Same-position replacements (plan progress, final RAG answer)
                # only update the changed QLabel. Retain all row widgets,
                # theme styling, latest-copy attachment and accessible names.
                for i,((author,text),(_,prior)) in enumerate(zip(new,old)):
                    if text==prior:continue
                    body=self._rows[i][2]
                    body.setText(text)
                    body.setAccessibleName(("Вы: " if author=="user" else self._assistant_name+": ")+text)
            else:
                while self._rows:self._remove_first()
                for author,text in new:self._append(author,text)
            self._messages=new
            self.empty_card.setVisible(not new)
            # With messages present, the final stretch is not needed.
            self.layout_rows.setStretch(0,1 if self._transcript else 0 if self._continuous and new else 1)
            self.layout_rows.setStretch(self.layout_rows.count()-1,1 if self._continuous else 0 if new else 1)
        if self._transcript:self._sync_latest_copy()
        self._reflow()
        self._schedule_scroll()

    def _schedule_scroll(self):
        # One queued scroll per event-loop turn, even if reflow/resize and
        # several message updates requested it before Qt can paint.
        if self._scroll_scheduled:return
        self._scroll_scheduled=True
        def apply():
            if not isValid(self):return
            self._scroll_scheduled=False
            self.scroll_to_bottom()
        QTimer.singleShot(0,apply)

    def _reflow(self):
        if not isValid(self) or not hasattr(self,"_rows"):return
        room=max(80,self.viewport().width()-4)
        self.keys.setVisible(not self._compact and room>350 and self.viewport().height()>220)
        self.canvas.setMaximumWidth(max(1,self.viewport().width()))
        available=max(82,min(820 if self._continuous else 690 if self._compact else 620,int(room*(.91 if self._continuous else .96 if self._compact else (.90 if room<390 else .82)))))
        dpi=(self.devicePixelRatioF(),self.logicalDpiX(),self.logicalDpiY())
        for row,bubble,body,name in self._rows:
            body_font=body.font();text=body.text()
            if self._transcript:
                copied=self._copy_button is not None and isValid(self._copy_button) and self._copy_button.parentWidget() is bubble
                limit=max(22,min(480,room-40-(54 if copied else 0)))
                key=(text,body_font,limit,dpi)
                prior=self._width_cache.get(body)
                if prior is not None and prior[0]==key:width=prior[1]
                else:
                    metrics=QFontMetrics(body_font);longest=0
                    for line in text.splitlines():
                        longest=max(longest,metrics.horizontalAdvance(line[:400]))
                        if longest+5>=limit:break
                    width=min(limit,max(22,longest+5));self._width_cache[body]=(key,width)
                body.setFixedWidth(width);bubble.updateGeometry()
                continue
            # Same exact formula and early saturation as before. Only reuse
            # the result for this live row when content/font/DPI/limit match.
            name_font=name.font();name_text=name.text()
            key=(text,body_font,name_text,name_font,available,dpi)
            prior=self._width_cache.get(body)
            if prior is not None and prior[0]==key:width=prior[1]
            else:
                width=available
                if available>106:
                    metrics=QFontMetrics(body_font);name_width=QFontMetrics(name_font).horizontalAdvance(name_text)
                    longest=0
                    for line in text.splitlines():
                        longest=max(longest,metrics.horizontalAdvance(line[:400]))
                        if longest+52+(name_width if self._compact else 0)>=available:break
                    else:
                        width=min(available,max(136,longest+name_width+44)) if self._compact else min(available,max(106,longest+52,name_width+38))
                self._width_cache[body]=(key,width)
            bubble.setFixedWidth(width);bubble.updateGeometry()
        self.canvas.updateGeometry()
        if self._continuous:
            # Grow naturally with short recent turns so the outer Home scroll
            # handles compact screens. Bound unusually long replies rather
            # than forcing an unbounded layout; inner scroll is fallback only.
            self.layout_rows.invalidate();self.layout_rows.activate()
            hint=max(self.layout_rows.sizeHint().height(),self.layout_rows.totalHeightForWidth(max(1,self.viewport().width())))
            target=max(112,min(560,hint+2))
            if self.minimumHeight()!=target:self.setMinimumHeight(target)

    def changeEvent(self,event):
        super().changeEvent(event)
        if not hasattr(self,"_width_cache"):return
        if event.type() in (QEvent.Type.FontChange,QEvent.Type.ApplicationFontChange,QEvent.Type.StyleChange):
            self._width_cache.clear()

    def resizeEvent(self,event):
        bar=self.verticalScrollBar()
        following=bar.value()>=max(0,bar.maximum()-2)
        super().resizeEvent(event)
        self._reflow()
        if following:self._schedule_scroll()

    def scroll_to_bottom(self):
        if not isValid(self):return
        bar=self.verticalScrollBar();bar.setValue(bar.maximum())
