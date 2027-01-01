"""Native home page. Dimensions are logical pixels in the 1366 x 768 artboard."""
import json,math,time
from pathlib import Path
from . import assistant_name as identity
from PySide6.QtCore import Qt,QRectF,QPointF,QTimer,QSize
from shiboken6 import isValid
from PySide6.QtGui import QPainter,QColor,QPen,QFont,QFontMetrics,QFontDatabase,QPixmap,QImage,QPainterPath
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget,QPushButton,QLineEdit,QLabel,QScrollArea,QVBoxLayout,QSizePolicy,QMenu
from PIL import Image,ImageDraw,ImageFilter

ROOT=Path(__file__).parent
SVG,FLAKES=json.loads((ROOT/'home_vectors.json').read_text())
FLAKES=[tuple(map(float,r)) for r in FLAKES]
BLUE='#0A84FF'
def font(size,weight=400):
    f=QFont('Inter')
    f.setPixelSize(max(1,round(size)))
    f.setWeight(QFont.Weight(weight))
    f.setLetterSpacing(QFont.AbsoluteSpacing,-size*.01)
    return f

def backdrop(light,classic=False):
    factor=2
    size=(683,384)
    base=Image.new('RGB',size,'#F2F2F7' if light else '#020f34' if classic else '#000')
    accents=('#183bac','#006baf') if classic else ('#7b5cf0','#0a84ff')
    for rect,color,blur in [((260,-30,560,230),accents[0],65),((-40,210,190,410),accents[1],60)]:
        mask=Image.new('L',size)
        ImageDraw.Draw(mask).ellipse(rect,fill=56 if light else 87)
        base.paste(color,(0,0,*size),mask.filter(ImageFilter.GaussianBlur(blur)))
    def pix(im):
        data=im.tobytes()
        return QPixmap.fromImage(QImage(data,*size,3*size[0],QImage.Format_RGB888).copy())
    return pix(base),pix(base.filter(ImageFilter.GaussianBlur(20)))

class Control(QPushButton):
    def __init__(self,screen,desc,callback):
        super().__init__(screen)
        self.screen=screen
        self.setAccessibleName(desc)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(lambda _:callback())
        self.setStyleSheet('background:transparent;border:none;padding:0;')
        self.icon_id=None
        self.label=''
        self.color=None
        self.left=False
        self.size_px=15
        self.weight=400
        self.fill=None
        self.icon_size=18
        self.icon_color=None
        self.radius=12
    def paintEvent(self,event):
        s=self.screen
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(s.scale,s.scale)
        w,h=self.width()/s.scale,self.height()/s.scale
        if self.isDown():p.translate(w*.015,h*.015);p.scale(.97,.97)
        if not self.isEnabled():p.setOpacity(.35)
        p.setPen(Qt.NoPen)
        if self.fill or self.underMouse():
            p.setBrush(QColor(self.fill or s.edge))
            p.drawRoundedRect(QRectF(0,0,w,h),self.radius,self.radius)
        if self.hasFocus() and self.testAttribute(Qt.WA_KeyboardFocusChange):
            p.setBrush(Qt.NoBrush);p.setPen(QPen(QColor(BLUE),2))
            p.drawRoundedRect(QRectF(1,1,w-2,h-2),12,12)
        if self.icon_id is not None:
            n=self.icon_size
            x=12 if self.left else (w-n)/2
            s.svg(p,self.icon_id,self.icon_color or s.ink,x,(h-n)/2,n)
        if self is s.system or self is getattr(s,"ai_button",None):
            p.setBrush(QColor(s.ink))
            tri=QPainterPath();tri.moveTo(85,20);tri.lineTo(93,20);tri.lineTo(89,25);tri.closeSubpath();p.drawPath(tri)
        if self.label:
            p.setFont(font(15,self.weight))
            p.setPen(QColor(self.color or s.ink))
            x=42 if self.left else 0
            p.drawText(QRectF(x,0,w-x,h),Qt.AlignVCenter|(Qt.AlignLeft if self.left else Qt.AlignHCenter),self.label)
        p.end()

class NativeHome(QWidget):
    def __init__(self,u,orb_layout):
        super().__init__(u.shell_backdrop)
        self.u=u
        self.orb_layout=orb_layout
        self.active=False
        self._compact_page_styles={}
        self.home=True
        self.scale=1.
        self.hide()
        self.setObjectName('nativeHome')
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAutoFillBackground(False)
        for f in ['4788.ttf','3a23.ttf']:QFontDatabase.addApplicationFont(str(ROOT/f))
        self.icons={}
        self.boxes={}
        self.last=None
        self._chat_presentations=()
        self.light=None
        self.state=None
        self.bgs={}
        self.glass=[]
        self.controls=[]
        self.setMouseTracking(True)
        self.setStyleSheet('QWidget#nativeHome{background:transparent;}')
        def button(desc,cb,box,**props):
            b=Control(self,desc,cb)
            for k,v in props.items():setattr(b,k,v)
            self.boxes[b]=box
            self.controls.append(b)
            return b
        self.nav_controls={}
        entries=(('home','Главная',0),('commands','Команды',1),('workflows','Сценарии',2),
                 ('actions','Планирование',3),('diagnostics','Диагностика',5),('settings','Настройки',6),('about','Справка',7))
        for i,(key,name,icon) in enumerate(entries):
            self.nav_controls[key]=button(name,lambda k=key:u.go_page(k),(25,61+38*i,232,36),label=name,left=True,icon_id=icon,icon_color=BLUE,weight=600 if not i else 400)
        self.invite=button('Пригласить друзей',u._show_invite_draft,(25,650,232,44),label='Пригласить друзей',left=True,icon_id=9,icon_color=BLUE,color=BLUE)
        self.profile=button('Настройки профиля',u._open_sidebar_profile,(25,694,232,45))
        self.window_controls=[]
        for i,(label,cb) in enumerate(zip(('Свернуть','Развернуть','Закрыть'),(u.window.showMinimized,u.chrome.toggle,u.window.close))):
            self.window_controls.append(button(label,cb,(1222+i*44,8,44,32),icon_id=10+i,icon_size=16))
        self.flip=button('Сменить тему',lambda:u.set_theme('b_dark' if self.light else 'b_light'),(1198,52,44,44),icon_id=13,radius=22)
        self.ai_button=button("Выбрать режим ИИ",lambda:u.local_dialog.menu(self.ai_button),
                              (1086,52,104,44),label="ИИ    ",weight=600,radius=22)
        self.ai_button.setToolTip("Выбрать режим ИИ · Ctrl+J")
        self.system=button('Система',self.menu,(1250,52,104,44),label='Система   ',radius=22)
        self.chips=[]
        for t in ('Который час?','Поставь таймер','Покажи погоду'):
            self.chips.append(button(t,lambda v=t:u.design.run(v),(0,632,150,44),label=t,radius=22))
        self.mic=button('Микрофон',u.toggle_off,(449,704,44,44),icon_id=14,icon_size=20,radius=22)
        self.stop=button('Стоп',u.stop_home,(1065,704,76,44),label='Стоп',weight=600)
        self.send=button('Отправить',u.send,(1147,704,44,44),icon_id=15,icon_color='#ffffff',icon_size=22,radius=22,fill='#0071e3')
        self.search=QLineEdit(self)
        self.search.setPlaceholderText('Поиск в истории')
        self.search.textChanged.connect(self.refresh_history)
        self.boxes[self.search]=(25,339,232,34)
        self.history=self.scroll((25,379,232,271))
        self.chat=self.scroll((468,388,700,232))
        self.start=time.monotonic()
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.tick)
        u.stack.currentChanged.connect(lambda *_:self.arrange())
        self.palette()
    def scroll(self,rect):
        v=QScrollArea(self)
        v.setWidgetResizable(True)
        v.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        v.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        v.setStyleSheet('QScrollArea,QWidget{background:transparent;border:none;}')
        self.boxes[v]=rect
        return v
    def svg(self,p,i,c,x,y,n):
        if (i,c) not in self.icons:self.icons[i,c]=QSvgRenderer(SVG[i].replace('currentColor',c).encode())
        self.icons[i,c].render(p,QRectF(x,y,n,n))
    def menu(self):
        m=QMenu(self)
        dialog=getattr(self.u,"local_dialog",None)
        if dialog and dialog.session.enabled:
            m.addAction("К командам · Ctrl+J" if dialog.mode else "Чат с Qwen · Ctrl+J",dialog.toggle)
        m.addAction('Включить микрофон' if self.u.off else 'Выключить микрофон',self.u.toggle_off)
        m.addAction('Диагностика',lambda:self.u.go_page('diagnostics'))
        m.addAction('Мини-режим',self.u.show_mini)
        m.addAction('Выход',self.u.quit)
        m.setAttribute(Qt.WA_DeleteOnClose)
        m.popup(self.system.mapToGlobal(self.system.rect().bottomLeft()))
    def palette(self):
        previous=getattr(self,"scheme",None)
        self.scheme=self.u.preview_theme if self.u.preview_theme in ('b_dark','b_light','nexus') else 'b_dark'
        self.light=self.scheme=='b_light'
        classic=self.scheme=='nexus'
        self.ink,self.dim,self.secondary,self.edge,self.err=('#111113','#5f5f67','#e5e5ea','#12000000','#c4271d') if self.light else ('#f3f7ff','#bfceee','#193779','#1a6edaff','#ff9cb4') if classic else ('#ffffff','#a1a1aa','#2c2c2e','#1affffff','#ff6961')
        if self.scheme not in self.bgs:self.bgs[self.scheme]=backdrop(self.light,classic)
        accent='#6edaff' if classic else BLUE
        for b in self.nav_controls.values():b.icon_color=accent
        self.invite.color=self.invite.icon_color=accent
        self.nav_controls["home"].fill=self.secondary
        self.stop.color=self.err
        self.mic.fill=self.edge
        for b in self.window_controls:b.icon_color=self.dim
        for b in self.controls:b.update()
        self.last=None
        # Called once during construction before QtUI owns this widget.
        # Once attached, a palette transition can enable the sidebar even if
        # the previous scheme or small-window fallback had deactivated it.
        if getattr(self.u,"native_home",None) is self and (self.active or previous!=self.scheme):
            self.arrange()
    def place(self,w,box):
        x,y,a,b=box
        k=self.scale
        if isinstance(w,Control) and w.height()!=round(b*k):
            height=round(b*k)
            w.setStyleSheet(f"background:transparent;border:none;padding:0;min-width:0;min-height:{height}px;max-height:{height}px;")
            w.setFixedHeight(height)
        w.setGeometry(round(self.dx+x*k),round(self.dy+y*k),round(a*k),round(b*k))
    def arrange(self):
        u=self.u
        w,h=u.window.width(),u.window.height()
        active=w>=800 and h>=450 and u.stack.currentWidget() in u._pages.values() and u.preview_theme in ('b_dark','b_light','nexus')
        u.shell_backdrop.setProperty("nativeTransparent",active)
        if active:
            u.design.surface.hide()
            u.sidebar.hide()
        if active!=self.active:
            self._discard_chat_presentations()
            self.active=active
            if active:
                u.command_input.setParent(self)
                u.glass_orb.setParent(self)
                u.sidebar.hide()
                u.stack.hide()
                u.history_scroll.hide()
                self.show()
                self.timer.start(40)
            else:
                self.timer.stop()
                self._glass_paint_key=None
                self._glass_paint_layer=None
                self.hide()
                self._restore_compact_page_styles()
                self.orb_layout.addWidget(u.glass_orb,0,0)
                u.composer.layout().insertWidget(0,u.command_input,1)
                u.command_input.setStyleSheet('')
                u.command_input.setMaximumHeight(16777215)
                u.command_input.setMinimumHeight(44)
                u.command_input.show()
                u.glass_orb.show()
                u.shell_backdrop.layout().addWidget(u.stack,1)
                u.stack.show()
                u.sidebar.setVisible(u.page!='onboarding')
                u.design.resize(w,h)
                u._resize_centered_home(w,h,w<880 or h<650)
        if not active:
            if u.stack.currentWidget() is not u.home:self._discard_chat_presentations()
            return
        u.shell_backdrop.layout().removeWidget(u.stack)
        u.history_scroll.hide()
        self.home=u.stack.currentWidget() is u.home
        if not self.home:self._discard_chat_presentations()
        self.setGeometry(0,0,w,h)
        self.raise_()
        u.chrome.grip.raise_()
        self.scale=k=min(w/1366,h/768)
        self.dx=(w-1366*k)/2
        self.dy=(h-768*k)/2
        self.glass=[(12,12,258,744,28),(294,52,190,44,22),(1198,52,44,44,22),(1250,52,104,44,22),(440,696,760,60,30)]
        button_glass=set(self.glass[2:4])
        self.ai_button.setVisible(self.home)
        if self.home:
            self.glass.append((1086,52,104,44,22))
            button_glass.add(self.glass[-1])
        widths=[QFontMetrics(font(15)).horizontalAdvance(b.label)+38 for b in self.chips]
        x=818-(sum(widths)+16)/2
        for b,width in zip(self.chips,widths):
            self.boxes[b]=(x,632,width,44)
            self.glass.append((x,632,width,44,22))
            button_glass.add(self.glass[-1])
            x+=width+8
        self._button_glass=frozenset(button_glass)
        for obj,box in self.boxes.items():self.place(obj,box)
        u.glass_orb.setFixedHeight(round(154*k))
        self.place(u.glass_orb,(741,128,154,154))
        u.glass_orb.show()
        q=u.command_input
        q.setMinimumHeight(0)
        dialog=getattr(u,"local_dialog",None)
        prompt="Введите команду или задайте вопрос"
        q.setPlaceholderText(dialog.placeholder(prompt) if dialog else prompt)
        self.place(q,(499,704,560,44))
        q.show()
        for obj,sz,bg in ((q,15,'transparent'),(self.search,15,self.edge)):
            height=round((34 if obj is self.search else 44)*k)
            obj.setStyleSheet(f'min-height:{height}px;max-height:{height}px;background:{bg};color:{self.ink};placeholder-text-color:{self.dim};font:{round(sz*k)}px "Inter";border:none;border-radius:{round(12*k)}px;padding:0 {round(10*k)}px;')
        for obj in [*self.chips,self.chat,self.mic,self.stop,self.send,u.command_input,u.glass_orb]:
            obj.setVisible(self.home)
        for k0,b in self.nav_controls.items():
            b.fill=self.secondary if u.page==k0 else None
            b.weight=600 if u.page==k0 else 400
            b.update()
        u.stack.setVisible(not self.home)
        if not self.home:
            self.glass=self.glass[:4]
            left=round(self.dx+282*k)
            top=round(self.dy+103*k)
            u.stack.setGeometry(left,top,w-left-12,h-top-14)
            u.stack.raise_()
            self.compact_page()
        self.last=None
        self.tick()

    def _restore_compact_page_styles(self):
        # The native dark/light overlay owns these local style sheets only
        # while active. Otherwise the fallback must inherit its current palette.
        for wrapper,(sheet,explicit_font,previous_font,transparent) in self._compact_page_styles.items():
            if not isValid(wrapper):continue
            wrapper.setStyleSheet(sheet)
            wrapper.setFont(previous_font if explicit_font else QFont())
            content=wrapper.widget()
            if content is not None:content.setProperty("nativeTransparent",transparent)
        self._compact_page_styles.clear()

    def compact_page(self):
        u=self.u
        idx=u.stack.currentIndex()
        wrapper=u.stack.currentWidget()
        if idx not in u.page_contents:return
        if idx!=4 and wrapper not in self._compact_page_styles:
            self._compact_page_styles[wrapper]=(wrapper.styleSheet(),wrapper.testAttribute(Qt.WidgetAttribute.WA_SetFont),QFont(wrapper.font()),wrapper.widget().property("nativeTransparent"))
        wrapper.widget().setProperty("nativeTransparent",True)
        for label in u._page_heading_labels[idx]:label.hide()
        if idx==4:
            u.page_layouts[idx].setContentsMargins(5,2,6,14)
            return
        u.page_layouts[idx].setContentsMargins(5,2,6,4)
        u.page_layouts[idx].setSpacing(4)
        classic=self.scheme=='nexus'
        bg='rgba(255,255,255,165)' if self.light else 'rgba(14,36,85,172)' if classic else 'rgba(32,32,39,172)'
        field='#eeeeF5' if self.light else '#0e2455' if classic else '#272731'
        px=max(10,round(15*self.scale))
        mascot_height=72 if u.window.height()<=560 else 84
        theme_height=66 if u.window.height()<=560 else 88
        sheet=f"""
        QWidget {{font-family:"Inter";font-size:{px}px;color:{self.ink};outline:0;}}
        QScrollArea#glassPageScroll,QWidget#glassDashboard,QWidget#segmentCapsule {{background:transparent;border:none;}}
        QWidget#card {{background:{bg};border:1px solid transparent;border-radius:18px;}}
        QLabel,QLabel#sectionTitle,QLabel#sectionCaption,QCheckBox,QCheckBox:focus {{font-family:"Inter";font-size:{px}px;color:{self.ink};min-height:0;border:none;outline:none;}}
        QLabel#sectionTitle {{font-weight:600;}}
        QPushButton,QToolButton,QComboBox,QLineEdit,QSpinBox,QDoubleSpinBox {{
          font-family:"Inter";font-size:{px}px;color:{self.ink};background:{field};border:none;outline:none;border-radius:10px;padding:0 8px;min-height:28px;max-height:30px;}}
        QPushButton,QToolButton {{background:transparent;}}
        /* Appearance tiles draw their own visual previews. The generic
           compact button height must never collapse their image area. */
        QPushButton[appearancePreview="mascot"] {{min-height:{mascot_height}px;max-height:{mascot_height}px;padding:0;}}
        QPushButton[appearancePreview="theme"] {{min-height:{theme_height}px;max-height:{theme_height}px;padding:0;}}
        QPushButton:hover,QToolButton:hover,QPushButton:checked,QPushButton#accent {{background:{self.secondary};color:{self.ink};font-weight:600;}}
        QPushButton:pressed {{color:#0a84ff;}}
        QPushButton:focus,QToolButton:focus {{border:1px solid #0a84ff;}}
        QPushButton:disabled {{color:{self.dim};}}
        QCheckBox::indicator {{width:15px;height:15px;}}
        """
        if wrapper.styleSheet()!=sheet:
            wrapper.setStyleSheet(sheet)
            wrapper.setFont(font(px))
        from .qt_sections import setup
        setup(u,idx,u.page_contents[idx])
    def refresh_history(self,*_):
        self.last=None
    def use_history(self,t):
        if not self.home:self.u.go_page("home")
        self.u.command_input.setText(t)
        self.u.command_input.setFocus()
    def tick(self):
        if not self.active or self.u.window.isMinimized() or not self.isVisible():return
        u=self.u
        self.send.setEnabled(bool(u.command_input.text().strip()) and not u.busy)
        guide = getattr(u, "window_guide", None)
        self.stop.setEnabled(bool(u.busy or (guide and guide.active) or getattr(getattr(u,"local_dialog",None),"busy",False)))
        self.mic.icon_color=self.err if u.off else "#6edaff" if self.scheme=="nexus" else BLUE
        self.mic.update()
        rows=u.history_sidebar_view.model.rows
        key=(id(rows),len(rows),rows[0] if rows else None,tuple(u.chat_log[-4:]),u.busy,identity.HOME_LABEL)
        if key!=self.last:
            self.last=key
            self.populate(rows)
        self.update()
    def _discard_chat_presentations(self):
        self._chat_presentations=()
        dialog=getattr(self.u,"local_dialog",None)
        if dialog is not None:dialog.discard_model_delivery()

    def has_chat_presentation(self,row):
        # Only an existing visible native chat host/bubble or the exact
        # long-answer button is a presentation receipt, never a hidden copy.
        if not self.active or not self.home or not self.isVisible() or self.u.window.isMinimized():return False
        host=self.chat.widget()
        # Existing native key retains exact current rows; receipt stores only
        # object ids (not another transcript) and the already-owned widgets.
        if not self.last or not any(msg is row for _,msg in self.last[3]):return False
        for row_id,owner,widget,kind in self._chat_presentations:
            try:
                if (row_id==id(row) and host is owner and isValid(widget) and widget.isVisible()
                        and (kind=="full" or widget.text()==str(row))):return True
            except RuntimeError:pass
        return False

    def has_exact_mixed_presentation(self,row):
        """Full exact label only; a generic full-answer button is not approval."""
        if not self.active or not self.home or not self.isVisible() or self.u.window.isMinimized():return False
        host=self.chat.widget()
        if not self.last or not any(msg is row for _,msg in self.last[3]):return False
        for row_id,owner,widget,kind in self._chat_presentations:
            try:
                if (kind=="label" and row_id==id(row) and host is owner and isValid(widget)
                        and widget.isVisibleTo(self.u.window) and widget.text()==str(row)
                        and not widget.rect().isEmpty() and widget.visibleRegion().contains(widget.rect())):
                    return True
            except (RuntimeError,AttributeError,TypeError):pass
        return False

    def populate(self,rows):
        self._chat_presentations=()
        k=self.scale
        for view in [self.history,self.chat]:
            host=QWidget()
            layout=QVBoxLayout(host)
            layout.setContentsMargins(0,0,0,0)
            layout.setSpacing(0)
            if view is self.history:
                query=self.search.text().casefold()
                for r in rows:
                    if query not in r.command.casefold():continue
                    b=History(self,r)
                    layout.addWidget(b)
                if not layout.count():
                    l=QLabel('Ничего не найдено. Попробуйте другое слово.')
                    l.setWordWrap(True)
                    l.setMargin(0);l.setIndent(0)
                    l.setStyleSheet(f'color:{self.dim};padding:8px;font:{round(14*k)}px Inter')
                    layout.addWidget(l)
                layout.addStretch()
            else:
                layout.addStretch()
                layout.setSpacing(round(8*k))
                remaining=self.chat.viewport().height()-1
                presentations=[]
                for author,text in reversed(self.u.chat_log[-4:]):
                    user=author=='user'
                    bg='#0071e3' if user else ('#ffffff' if self.light else '#1c1c1e')
                    fg='#ffffff' if user else self.ink
                    l=QLabel(str(text))
                    l.setAccessibleName(("Вы" if user else identity.HOME_LABEL)+": "+str(text))
                    l.setTextFormat(Qt.PlainText)
                    l.setTextInteractionFlags(Qt.TextSelectableByMouse)
                    l.setWordWrap(True)
                    l.setMargin(0);l.setIndent(0)
                    l.setStyleSheet(f'background:{bg};color:{fg};border-radius:{round(20*k)}px;font:{round(15*k)}px "Inter";padding:0;')
                    l.setContentsMargins(round(16*k),round(10*k),round(16*k),round(10*k))
                    l.ensurePolished()
                    fm=l.fontMetrics()
                    wide=min(round(520*k),max(fm.horizontalAdvance(t[:500]) for t in str(text).split('\n'))+round(36*k))
                    l.setFixedWidth(wide)
                    l.setWordWrap(wide>=round(520*k))
                    lines=str(text).count(chr(10))+1
                    height=max(round(42*k),round(20*k)+fm.height()*lines)
                    if l.wordWrap():height=max(height,l.heightForWidth(wide))
                    l.setFixedHeight(height)
                    if height>remaining:
                        if layout.count()==1:
                            more=QPushButton("Открыть полный ответ")
                            more.clicked.connect(lambda _,t=str(text):self.full_text(t))
                            layout.addWidget(more)
                            if not user:presentations.append((text,host,more,"full"))
                        break
                    layout.insertWidget(1,l,0,Qt.AlignRight if user else Qt.AlignLeft)
                    if not user:presentations.append((text,host,l,"label"))
                    remaining-=height+layout.spacing()
            view.setWidget(host)
            if view is self.chat and self.home and self.active and self.isVisible() and not self.u.window.isMinimized():
                self._chat_presentations=tuple((id(row),owner,widget,kind) for row,owner,widget,kind in presentations)
                dialog=getattr(self.u,"local_dialog",None)
                if dialog is not None:
                    for row,_,_,_ in presentations:
                        dialog.confirm_model_presentation(row)
        QTimer.singleShot(0,self.scroll_end)
    def full_text(self,text):
        from PySide6.QtWidgets import QDialog,QTextBrowser
        dlg=QDialog(self)
        dlg.setWindowTitle("JARVIS")
        view=QTextBrowser(dlg);view.setPlainText(text)
        QVBoxLayout(dlg).addWidget(view)
        dlg.resize(540,350);dlg.exec()
        dlg.deleteLater()
    def scroll_end(self):
        # The zero-delay scroll is safe even if close deleted its Qt children.
        if not isValid(self):return
        chat=getattr(self,"chat",None)
        if chat is None or not isValid(chat):return
        bar=chat.verticalScrollBar()
        if bar is not None and isValid(bar):bar.setValue(bar.maximum())
    def mousePressEvent(self,e):
        if e.button()==Qt.LeftButton and e.position().y()<self.dy+50*self.scale and self.u.window.windowHandle():self.u.window.windowHandle().startSystemMove()
    def mouseDoubleClickEvent(self,e):
        if e.position().y()<self.dy+50*self.scale:self.u.chrome.toggle()
    def _draw_glass_panels(self,p,blur):
        for x,y,w,h,r in self.glass:
            rect=QRectF(x,y,w,h)
            path=QPainterPath();path.addRoundedRect(rect,r,r)
            p.save()
            p.setPen(Qt.NoPen)
            for i in range(12,0,-1):
                p.setBrush(QColor(0,0,0,2 if self.light else 6))
                p.drawRoundedRect(rect.adjusted(-i,4-i,i,4+i),r+i,r+i)
            p.setClipPath(path)
            p.drawPixmap(QRectF(0,0,1366,768),blur,QRectF(blur.rect()))
            p.fillPath(path,QColor(255,255,255,158) if self.light else QColor(14,36,85,140) if self.scheme=="nexus" else QColor(36,36,40,140))
            # Glass vessels and buttons retain their rounded fill and shadow, without perimeter strokes.
            p.restore()
    def _paint_glass_panels(self,p,blur):
        # One device-sized, premultiplied Qt layer; no resampling after the
        # original artboard transform. A bounded cache avoids excessive
        # allocation on unusual high-DPI/8K work areas. It cannot contain
        # personal text, status, controls, sprite, or animated snow.
        dpr=self.devicePixelRatioF()
        width,height=round(self.width()*dpr),round(self.height()*dpr)
        if width<=0 or height<=0 or width*height>4_194_304:
            self._glass_paint_key=None
            self._glass_paint_layer=None
            self._draw_glass_panels(p,blur)
            return
        key=(width,height,dpr,self.light,self.edge,self.scale,self.dx,self.dy,
             blur.cacheKey(),tuple(self.glass),getattr(self,"_button_glass",frozenset()))
        if getattr(self,'_glass_paint_key',None)!=key:
            self._glass_paint_key=None
            self._glass_paint_layer=None
            layer=QPixmap(width,height)
            if layer.isNull():
                self._draw_glass_panels(p,blur)
                return
            layer.setDevicePixelRatio(dpr)
            layer.fill(Qt.transparent)
            g=QPainter(layer)
            if not g.isActive():
                self._draw_glass_panels(p,blur)
                return
            try:
                g.setRenderHints(QPainter.Antialiasing|QPainter.SmoothPixmapTransform)
                g.translate(self.dx,self.dy)
                g.scale(self.scale,self.scale)
                self._draw_glass_panels(g,blur)
            finally:g.end()
            self._glass_paint_key=key
            self._glass_paint_layer=layer
        p.save()
        p.resetTransform()
        p.drawPixmap(0,0,self._glass_paint_layer)
        p.restore()
    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHints(QPainter.Antialiasing|QPainter.SmoothPixmapTransform)
        base,blur=self.bgs[self.scheme]
        if not self.u.window.isMaximized():
            p.setCompositionMode(QPainter.CompositionMode_Source)
            p.fillRect(self.rect(),Qt.transparent)
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            clip=QPainterPath();clip.addRoundedRect(QRectF(self.rect()),22,22)
            p.setClipPath(clip)
        p.drawPixmap(self.rect(),base)
        p.translate(self.dx,self.dy)
        p.scale(self.scale,self.scale)
        t=0 if getattr(self.u,'_interaction_reduced_motion',False) else time.monotonic()-self.start
        snow=QColor('#5b8fd9' if self.light else '#ffffff')
        for n,x,y,alpha,period,delay in FLAKES:
            f=(t+delay)/period
            f-=int(f)
            snow.setAlphaF(alpha)
            p.setPen(QPen(snow,n*.135,Qt.SolidLine,Qt.RoundCap))
            p.save();p.translate(x+n/2+18*math.sin(math.pi*f),-40+840*f+n/2);p.rotate(240*f)
            for _ in range(3):
                p.drawLine(QPointF(0,-n*.42),QPointF(0,n*.42));p.rotate(60)
            p.restore()
        self._paint_glass_panels(p,blur)
        def text(x,y,w,h,label,size=15,c=None,weight=400,align=Qt.AlignHCenter):
            p.setFont(font(15,weight));p.setPen(QColor(c or self.ink))
            p.drawText(QRectF(x,y,w,h),Qt.AlignVCenter|align,label)
        text(35,29,115,22,'JARVIS',22,weight=700,align=Qt.AlignLeft)
        text(145,29,102,22,'v'+self.u._app_version,11,self.dim,align=Qt.AlignRight)
        text(333,52,145,44,getattr(getattr(self.u,"window_guide",None),"mode","") or 'Локальный режим',align=Qt.AlignLeft)
        p.setBrush(QColor('#1e8e3e' if self.light else '#30d158'));p.setPen(Qt.NoPen);p.drawEllipse(QRectF(317,70,8,8))
        p.setPen(QColor(self.edge));p.drawLine(25,694,257,694)
        name=self.u.sidebar_profile._display_name
        p.setBrush(QColor(self.secondary));p.setPen(Qt.NoPen);p.drawEllipse(QRectF(29,703,36,36))
        text(29,703,36,36,name[:1].upper(),weight=600)
        text(75,703,88,36,QFontMetrics(font(15)).elidedText(name,Qt.ElideRight,88),align=Qt.AlignLeft)
        p.setBrush(QColor(255,190,60,41));p.setPen(QColor(255,190,60,102));p.drawRoundedRect(QRectF(171,708,82,26),12,12)
        text(171,708,82,26,'Premium',12,'#8a5a00' if self.light else '#ffc857',600)
        if not self.home:
            p.end();return
        text(568,294,500,34,QFontMetrics(font(15,700)).elidedText(identity.HOME_LABEL,Qt.ElideRight,494),28,weight=700)
        badge=getattr(getattr(self.u,"local_dialog",None),"badge","")
        status=badge or ('Выполняю…' if self.u.busy else 'Микрофон выключен' if self.u.off else self.u.recognition_label.text())
        text(568,328,500,22,'Жду команду' if status=='Ожидает' else status,17,weight=600)
        text(568,350,500,20,'Нажмите на сферу, чтобы '+('включить' if self.u.off else 'выключить')+' микрофон',13,self.dim)
        p.end()

class History(Control):
    def __init__(self,s,r):
        super().__init__(s,r.command,lambda:s.use_history(r.command))
        self.record=r
        height=round(44*s.scale)
        self.setStyleSheet(f'min-height:{height}px;max-height:{height}px;border:none;padding:0;')
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        self.setToolTip('Вставить запрос')
    def paintEvent(self,event):
        s,r=self.screen,self.record
        p=QPainter(self);p.setRenderHint(QPainter.Antialiasing);p.scale(s.scale,s.scale)
        if self.underMouse():p.fillRect(0,0,232,44,QColor(s.edge))
        p.setPen(Qt.NoPen);p.setBrush(QColor(('#1e8e3e' if s.light else '#30d158') if r.ok else s.err));p.drawEllipse(QRectF(10,18,8,8))
        p.setPen(QColor(s.ink));p.setFont(font(15))
        p.drawText(QRectF(28,4,164,20),Qt.AlignVCenter,QFontMetrics(font(15)).elidedText(r.command,Qt.ElideRight,164))
        p.setFont(font(15));p.setPen(QColor(s.dim))
        p.drawText(QRectF(28,24,164,16),Qt.AlignVCenter,r.time+('' if r.ok else ' · не удалось'))
        s.svg(p,8,s.dim,204,13,18)
        p.end()
