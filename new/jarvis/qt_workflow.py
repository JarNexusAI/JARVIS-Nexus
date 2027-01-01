"""Qt visual workflow editor. Uses the existing validated workflow format and runner."""
from __future__ import annotations
import copy,json,time,uuid,math,hashlib
from shiboken6 import isValid
from PySide6.QtCore import Qt,QPoint,QPointF,QRectF,QTimer,QLineF,QEvent,Signal
from PySide6.QtGui import QColor,QBrush,QPen,QPainter,QPainterPath,QFont,QLinearGradient,QFontMetrics
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QComboBox,QLineEdit,
    QPlainTextEdit,QGraphicsScene,QGraphicsView,QGraphicsRectItem,QGraphicsTextItem,QGraphicsPathItem,
    QGraphicsItem,QMessageBox,QInputDialog,QCheckBox,QFrame,QGridLayout,QBoxLayout,QSizePolicy,QAbstractScrollArea,QScrollArea)
from . import workflows
from .qt_workflow_history import GraphHistory

def _compact_node_tags(ids):
    """Stable concise graph-local labels. Never expose raw persisted IDs."""
    buckets={}
    for identifier in ids:
        digest=hashlib.sha256(identifier.encode("utf-8",errors="surrogatepass")).hexdigest()[:6].upper()
        buckets.setdefault(digest,[]).append(identifier)
    tags={}
    for digest,members in buckets.items():
        for i,identifier in enumerate(sorted(members),1):
            tags[identifier]="#"+digest+(f"-{i}" if len(members)>1 else "")
    return tags


class GraphDraft:
    def __init__(self,model=None):self.model=copy.deepcopy(model or workflows.new_workflow())
    def node(self,id):return next((n for n in self.model["nodes"] if n["id"]==id),None)
    def add(self,action_id):
        spec=workflows.LIBRARY_BY_ID[action_id];kind=spec["kind"];idx=len(self.model["nodes"])
        if kind=="command":p={"command":spec.get("command",""),"store_as":""}
        elif kind=="wait":p={"seconds":spec.get("seconds",2.0)}
        elif kind=="notify":p={"message":spec.get("message","Выполнено.")}
        elif kind=="condition":p={"check":spec.get("check","internet"),"value":spec.get("value",""),"then_command":spec.get("then_command","покажи рабочий стол"),"else_command":spec.get("else_command","")}
        elif kind=="repeat":p={"count":spec.get("count",3),"command":spec.get("command","покажи рабочий стол")}
        elif kind=="variable":p={"name":spec.get("name","режим"),"value":spec.get("value","игра")}
        elif kind=="parallel":p={"checks":copy.deepcopy(spec.get("checks",[])),"actions":copy.deepcopy(spec.get("actions",[{"type":"open_program","program":"Steam"},{"type":"open_program","program":"Discord"}]))}
        else:raise ValueError("Unsupported node kind: "+kind)
        node={"id":uuid.uuid4().hex[:12],"kind":kind,"title":spec["title"],"action_id":action_id,"params":p,"x":280+(idx%3)*245,"y":100+(idx//3)*125}
        if len(self.model["nodes"])>=workflows.MAX_NODES:raise ValueError("Лимит блоков")
        self.model["nodes"].append(node);return node
    def _check_connection(self,source,target):
        if source==target or target=="trigger" or (source!="trigger" and not self.node(source)) or not self.node(target):raise ValueError("Некорректное соединение")
        edges=self.model["edges"]
        if len(edges)>=workflows.MAX_EDGES:raise ValueError("Лимит соединений")
        if (source!="trigger" and any(e["from"]==source for e in edges)) or any(e["to"]==target for e in edges):raise ValueError("Сначала удалите существующее соединение")
        nexts={e["from"]:e["to"] for e in edges};visited={source};cur=target
        while cur:
            if cur in visited:raise ValueError("Соединение создаёт цикл")
            visited.add(cur);cur=nexts.get(cur)
    def connect(self,source,target):
        self._check_connection(source,target)
        self.model["edges"].append({"from":source,"to":target})
    def arrange(self):
        """Arrange existing chains in stable rows; detached components below."""
        nodes,edges=self.model["nodes"],self.model["edges"]
        if len(nodes)>workflows.MAX_NODES or len(edges)>workflows.MAX_EDGES:
            raise ValueError("Схема превышает допустимый размер.")
        ids=[]
        for node in nodes:
            identifier=node.get("id")
            if not isinstance(identifier,str) or not identifier or identifier=="trigger" or identifier in ids:
                raise ValueError("Некорректные идентификаторы блоков.")
            ids.append(identifier)
        known=set(ids);incoming=set();nexts={};roots=[]
        for edge in edges:
            if not isinstance(edge,dict) or set(edge)!={"from","to"}:raise ValueError("Некорректная связь.")
            a,b=edge["from"],edge["to"]
            if (not isinstance(a,str) or not isinstance(b,str) or (a!="trigger" and a not in known)
                    or b not in known or a==b or b in incoming or (a!="trigger" and a in nexts)):
                raise ValueError("Некорректные связи схемы.")
            incoming.add(b)
            if a=="trigger":roots.append(b)
            else:nexts[a]=b
        visited=set()
        def chain(start):
            result=[]
            while start is not None:
                if start in visited:raise ValueError("В схеме есть цикл.")
                visited.add(start);result.append(start);start=nexts.get(start)
            return result
        connected=[chain(start) for start in roots]
        detached=[chain(start) for start in ids if start not in visited and start not in incoming]
        if visited!=known:raise ValueError("В схеме есть цикл или недоступная связь.")
        columns=min(8,max(3,math.ceil(math.sqrt(max(1,len(ids)))*1.5)))
        positions={}
        def place(chains,row,packed):
            col=0
            for items in chains:
                if col and (not packed or len(items)>columns or col+len(items)>columns):
                    row+=1;col=0
                for identifier in items:
                    if col>=columns:row+=1;col=0
                    positions[identifier]=(280+245*col,90+125*row);col+=1
                if packed:
                    if col<columns:col+=1
                else:row+=1;col=0
            return row+(1 if col else 0)
        # Typical root chains stay on separate rows; many short roots pack
        # into lanes rather than extending a 100-row canvas.
        end=place(connected,0,packed=len(connected)>8)
        place(detached,max(1,end+1),packed=True)
        changed=any((n["x"],n["y"])!=positions[n["id"]] for n in nodes)
        if changed:
            for n in nodes:n["x"],n["y"]=positions[n["id"]]
        return changed,sum(map(len,detached))

    def duplicate(self,id):
        original=self.node(id)
        if original is None or id=="trigger":raise ValueError("Выберите блок для копирования.")
        if len(self.model["nodes"])>=workflows.MAX_NODES:raise ValueError("Лимит блоков")
        if not isinstance(original.get("params"),dict):raise ValueError("Некорректные параметры блока.")
        used={n["id"] for n in self.model["nodes"]}
        for _ in range(16):
            identity=uuid.uuid4().hex[:12]
            if identity!="trigger" and identity not in used:break
        else:raise ValueError("Не удалось создать уникальный блок.")
        clone=copy.deepcopy(original);clone["id"]=identity
        x,y=original["x"],original["y"]
        occupied=[(20,90)]+[(n["x"],n["y"]) for n in self.model["nodes"]]
        choices=[(x+245,y),(x,y+125),(x-245,y),(x,y-125)]
        choices.extend((280+(i%3)*245,100+(i//3)*125) for i in range(workflows.MAX_NODES+1))
        for nx,ny in choices:
            if (-5000<=nx<=20000 and -5000<=ny<=20000 and
                    all(abs(nx-ox)>=230 or abs(ny-oy)>=100 for ox,oy in occupied)):
                clone["x"],clone["y"]=nx,ny;break
        else:raise ValueError("Нет свободного места для копии.")
        # Copy only the inert node and parameters. The user explicitly links it.
        self.model["nodes"].append(clone);return clone
    def disconnect(self,source,target):
        """Remove only the selected edge, not all roots from the trigger."""
        edges=self.model["edges"]
        updated=[e for e in edges if (e["from"],e["to"])!=(source,target)]
        if len(updated)==len(edges):return False
        self.model["edges"]=updated
        return True
    def remove(self,id):
        if id=="trigger":raise ValueError("Триггер нельзя удалить")
        self.model["nodes"]=[n for n in self.model["nodes"] if n["id"]!=id]
        self.model["edges"]=[e for e in self.model["edges"] if id not in (e["from"],e["to"])]
        for g in self.model.get("groups",[]):g["node_ids"]=[x for x in g["node_ids"] if x!=id]
        self.model["groups"]=[g for g in self.model.get("groups",[]) if len(g["node_ids"])>=2]

class Card(QGraphicsRectItem):
    def __init__(self,page,id,title,kind,x,y,tag=""):
        super().__init__(QRectF(0,0,210,98 if hasattr(page,"workspace") else 74));self.page=page;self.node_id=id
        self.setBrush(QBrush(_tone("#142636" if id!="trigger" else "#0b1b2b")));self.setPen(QPen(_tone("#37596d" if id!="trigger" else "#788efc"),1.4))
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable,True)
        if id!="trigger":
            self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable,True)
            self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges,True)
        self.title=str(title);self.kind=str(kind);self.tag=str(tag)
        label=(self.tag+" · " if self.tag else "")+self.title
        self.setToolTip(label.replace("&","&amp;").replace("<","&lt;"))
        self.setPos(x,y)
    def boundingRect(self):
        # Symmetric room for the port circles; scene center and edge anchors
        # remain identical to the original rectangular node.
        return super().boundingRect().adjusted(-10,-10,10,10)
    def paint(self,painter,option,widget=None):
        if hasattr(self.page,"workspace"):
            self.page.workspace.paint_node(self,painter)
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
        # One static two-stop body and specular stroke per node; no blur,
        # scene item layering, texture capture or per-frame paint animation.
        state=str(getattr(self,"last_state",""))
        selected=self.isSelected()
        tint={"running":"graph_primary","ok":"graph_success","failed":"red"}.get(state)
        top=_glass("raised_top" if self.node_id!="trigger" else "card_top")
        bottom=_glass("raised_bottom" if self.node_id!="trigger" else "card_bottom")
        line=_glass(tint or ("graph_secondary" if self.node_id=="trigger" else "edge"))
        if tint:
            top=_blend(top,line,.07);bottom=_blend(bottom,line,.10)
        body=QLinearGradient(0,0,0,74);body.setColorAt(0,top);body.setColorAt(1,bottom)
        stroke=QLinearGradient(0,0,0,74)
        stroke.setColorAt(0,_glass("focus") if selected else _glass("highlight"))
        stroke.setColorAt(1,_glass("focus") if selected else line)
        painter.setBrush(QBrush(body));painter.setPen(QPen(QBrush(stroke),2.3 if selected else 1.45))
        painter.drawRoundedRect(self.rect(),15,15)
        # Hollow receiver, solid sender. Geometry and model coordinates stay fixed.
        primary=_glass("graph_primary")
        if self.node_id!="trigger":
            painter.setBrush(bottom);painter.setPen(QPen(primary,2))
            painter.drawEllipse(QPointF(0,37),5,5)
        painter.setBrush(primary);painter.setPen(QPen(bottom,1.5))
        painter.drawEllipse(QPointF(210,37),5.5,5.5)
        pending=getattr(self.page,"_pending_source",None)
        candidates=getattr(self.page,"_pending_targets",set())
        if self.node_id==pending or self.node_id in candidates:
            painter.setBrush(Qt.BrushStyle.NoBrush);painter.setPen(QPen(_glass("focus"),2))
            painter.drawEllipse(QPointF(210 if self.node_id==pending else 0,37),8,8)
        kind={"command":"Команда","wait":"Пауза","notify":"Сообщение","condition":"Условие",
              "repeat":"Повтор","variable":"Переменная","parallel":"Параллельно"}.get(self.kind,self.kind)
        member=getattr(self.page,"_group_codes",{}).get(self.node_id)
        if member:kind=member+" · "+kind
        if self.tag:kind=self.tag+" · "+kind
        state_label={"running":"В работе","ok":"Готово","failed":"Ошибка"}.get(state)
        accent=_glass(tint or ("graph_secondary" if self.node_id=="trigger" else "graph_primary"))
        painter.setPen(Qt.PenStyle.NoPen);painter.setBrush(accent)
        painter.drawRoundedRect(QRectF(14,13,5,12),2.5,2.5)
        painter.setFont(QFont("Segoe UI",9,QFont.Weight.DemiBold))
        painter.setPen(_glass("muted"))
        align=Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter
        painter.drawText(QRectF(25,9,105 if state_label else 172,20),align,
                         painter.fontMetrics().elidedText(kind,Qt.TextElideMode.ElideRight,105 if state_label else 172))
        if state_label:
            painter.setPen(accent)
            painter.drawText(QRectF(132,9,65,20),Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter,state_label)
        painter.setFont(QFont("Segoe UI",11,QFont.Weight.DemiBold))
        painter.setPen(_glass("ink"))
        fm=painter.fontMetrics()
        title=" ".join(self.title.split())
        lines=[title]
        if fm.horizontalAdvance(title)>182:
            idx=next((i for i in range(min(90,len(title)),0,-1) if fm.horizontalAdvance(title[:i])<=182),1)
            cut=title.rfind(" ",0,idx+1)
            if cut<1:cut=idx
            lines=[title[:cut],fm.elidedText(title[cut:].strip(),Qt.TextElideMode.ElideRight,182)]
        for i,line_text in enumerate(lines):
            painter.drawText(QRectF(14,(37 if len(lines)==1 else 28)+i*20,182,21),align,line_text)
        painter.restore()
    def mousePressEvent(self,event):
        super().mousePressEvent(event)
        if self.node_id!="trigger" and event.button()==Qt.MouseButton.LeftButton:
            self.page._begin_graph_drag()
    def mouseReleaseEvent(self,event):
        super().mouseReleaseEvent(event)
        if self.node_id!="trigger":self.page._finish_graph_drag()
    def itemChange(self,change,value):
        if change==QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged and getattr(self.page,"cards",{}).get(self.node_id) is self:
            self.page.move_card(self.node_id,self.pos())
        return super().itemChange(change,value)

class GraphView(QGraphicsView):
    DEFAULT_OPEN_FACTOR=.66
    zoomChanged=Signal(int)
    undoRequested=Signal()
    redoRequested=Signal()
    portClicked=Signal(str,str)
    portEscape=Signal()

    def sizeHint(self):
        size=super().sizeHint()
        size.setHeight(getattr(self,"_preferred_height",360))
        return size

    def zoom_by(self,factor):
        current=self.transform().m11()
        target=max(.1,min(2.5,current*factor))
        if current>0:
            if hasattr(self,"workspace"):
                self._fit_on_resize=False
                self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
                self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self.scale(target/current,target/current)
            self.zoomChanged.emit(round(target*100))

    def keyPressEvent(self,event):
        if event.key()==Qt.Key.Key_Escape:
            self._port_press=None;self.portEscape.emit();event.accept();return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if event.key()==Qt.Key.Key_Z:
                (self.redoRequested if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else self.undoRequested).emit()
                event.accept();return
            if event.key()==Qt.Key.Key_Y:
                self.redoRequested.emit();event.accept();return
            if event.key() in (Qt.Key.Key_Plus,Qt.Key.Key_Equal,Qt.Key.Key_Minus,Qt.Key.Key_0):
                if event.key()==Qt.Key.Key_0:self.fit_graph()
                else:self.zoom_by(1/1.15 if event.key()==Qt.Key.Key_Minus else 1.15)
                event.accept()
                return
        super().keyPressEvent(event)

    def __init__(self,scene):
        super().__init__(scene);self._fit_pending=True;self._port_press=None;self._pan_start=None
        self._fit_fraction=self.DEFAULT_OPEN_FACTOR
        self.setMouseTracking(True)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
    def _port_at(self,point):
        """Hit renderer ports in viewport pixels, not tiny scaled model units."""
        if not self.isInteractive() or not self.scene():return None
        scale=max(.1,abs(self.transform().m11()))
        radius=max(7.,min(12.,6.*scale+3.))
        center=self.mapToScene(point)
        room=radius/scale+3
        nearby=self.scene().items(QRectF(center.x()-room,center.y()-room,room*2,room*2))
        hits=[]
        for card in nearby:
            if not isinstance(card,Card) or not card.isVisible():continue
            bounds=card.rect()
            roles=(("out",bounds.right()),) if card.node_id=="trigger" else (("in",bounds.left()),("out",bounds.right()))
            for role,x in roles:
                pos=self.mapFromScene(card.mapToScene(QPointF(x,bounds.center().y())))
                distance=(pos.x()-point.x())**2+(pos.y()-point.y())**2
                if distance<=radius*radius:
                    # A higher node covering this port must not cause a hidden link.
                    visible_at=self.itemAt(pos)
                    if isinstance(visible_at,Card) and visible_at is not card:continue
                    hits.append((distance,card.node_id,role))
        hits.sort()
        if not hits or len(hits)>1 and hits[1][0]-hits[0][0]<=4:return None
        return hits[0][1:]

    def mousePressEvent(self,event):
        if hasattr(self,"workspace") and event.button()==Qt.MouseButton.MiddleButton:
            self._fit_on_resize=False
            self._pan_start=event.position().toPoint()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept();return
        if event.button()==Qt.MouseButton.LeftButton:
            point=event.position().toPoint();hit=self._port_at(point)
            if hit is not None:
                self.setFocus(Qt.FocusReason.MouseFocusReason)
                self._port_press=(hit,point);event.accept();return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self,event):
        if event.button()==Qt.MouseButton.MiddleButton and self._pan_start is not None:
            self._pan_start=None;self.viewport().unsetCursor()
            event.accept();return
        if event.button()==Qt.MouseButton.LeftButton and self._port_press is not None:
            hit,start=self._port_press;self._port_press=None
            point=event.position().toPoint()
            if (point-start).manhattanLength()<=8 and self._port_at(point)==hit:
                self.portClicked.emit(*hit)
            event.accept();return
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self,event):
        if self._pan_start is not None:
            point=event.position().toPoint();movement=point-self._pan_start
            self._pan_start=point
            for bar,delta in ((self.horizontalScrollBar(),movement.x()),(self.verticalScrollBar(),movement.y())):
                bar.setValue(bar.value()-delta)
            event.accept();return
        if self._port_press is not None:
            event.accept();return
        if not event.buttons():
            self.viewport().setCursor(Qt.CursorShape.CrossCursor if self._port_at(event.position().toPoint()) else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self,event):
        self.viewport().unsetCursor()
        super().leaveEvent(event)

    def focusOutEvent(self,event):
        self._port_press=None
        self._pan_start=None
        self.viewport().unsetCursor()
        super().focusOutEvent(event)

    def request_fit(self,*,opening=False):
        # Starting a new or saved draft uses a smaller viewing transform, not
        # smaller node geometry. Keep explicit Fit All behavior unchanged.
        if opening:self._fit_fraction=self.DEFAULT_OPEN_FACTOR
        self._fit_pending=True
        if self.isVisible():QTimer.singleShot(0,self._fit_requested)
    def _fit_requested(self):
        self.fit_graph(automatic=True)
    def showEvent(self,event):
        super().showEvent(event)
        if self._fit_pending:QTimer.singleShot(0,self._fit_requested)
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if getattr(self,"_fit_on_resize",False):self.request_fit()
    def fit_graph(self,*,automatic=False):
        if not isValid(self):return
        modern=hasattr(self,"workspace")
        if modern:
            if not automatic:self._fit_fraction=1.
            self._fit_on_resize=True
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        minimum=44 if modern else 100
        if not self.isVisible() or min(self.viewport().width(),self.viewport().height())<minimum:
            self._fit_pending=True;return
        padding=12 if modern else 40
        bounds=self.scene().itemsBoundingRect().adjusted(-padding,-padding,padding,padding)
        if bounds.isEmpty():return
        self.scene().setSceneRect(QRectF(0,0,1300,900).united(bounds))
        self.resetTransform()
        margin=12 if modern else 36
        scale=min(1.,(self.viewport().width()-margin)/max(1.,bounds.width()),(self.viewport().height()-margin)/max(1.,bounds.height()))
        scale=max(.005,scale)
        if modern:scale*=self._fit_fraction
        self.scale(scale,scale)
        # Leave enough room at the canvas origin to center small drafts.
        visible=self.mapToScene(self.viewport().rect()).boundingRect()
        visible.moveCenter(bounds.center())
        self.scene().setSceneRect(self.sceneRect().united(visible))
        self.centerOn(bounds.center());self._fit_pending=False
        self.zoomChanged.emit(round(scale*100))
    def drawBackground(self,painter,rect):
        if hasattr(self,"workspace"):
            self.workspace.paint_canvas(painter,rect,self.transform().m11())
            return
        # Static soft glass canvas, with only sparse low-contrast alignment
        # dots (not a technical grid). Scene coordinates remain unchanged.
        bounds=self.sceneRect()
        top=_blend(_glass("card_top"),_glass("graph_secondary"),.055)
        bottom=_glass("card_bottom")
        gradient=QLinearGradient(bounds.topLeft(),bounds.bottomRight())
        gradient.setColorAt(0,top);gradient.setColorAt(.55,_glass("raised_bottom"));gradient.setColorAt(1,bottom)
        painter.fillRect(rect,QBrush(gradient))
        scale=max(.1,self.transform().m11())
        step=max(64,math.ceil(40/scale/32)*32)
        x=math.floor(rect.left()/step)*step;y=math.floor(rect.top()/step)*step
        # Bound work even at extreme zoom. Every point is one cosmetic pixel.
        xs=range(x,math.ceil(rect.right())+1,step);ys=range(y,math.ceil(rect.bottom())+1,step)
        if len(xs)*len(ys)<=2000:
            dot=_glass("muted");dot.setAlpha(40)
            pen=QPen(dot,1.25);pen.setCapStyle(Qt.PenCapStyle.RoundCap);pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawPoints([QPointF(xx,yy) for xx in xs for yy in ys])
    def wheelEvent(self,event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and event.angleDelta().y()!=0:
            factor=1.15 if event.angleDelta().y()>0 else 1/1.15
            self.zoom_by(factor)
            event.accept()
        else:super().wheelEvent(event)

def _section_caption(text):
    label=QLabel(text);label.setObjectName("sectionCaption");label.setWordWrap(True)
    return label


def _section_card(title,caption,badge=None):
    card=QWidget();card.setObjectName("card")
    card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
    layout=QVBoxLayout(card);layout.setContentsMargins(12,13,12,13);layout.setSpacing(9)
    heading=QLabel(title);heading.setObjectName("sectionTitle");heading.setWordWrap(True)
    header=QHBoxLayout();header.addWidget(heading,1)
    if badge:
        chip=QLabel(badge);chip.setObjectName("statusPill");chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(chip,0,Qt.AlignmentFlag.AlignTop)
    layout.addLayout(header);layout.addWidget(_section_caption(caption))
    return card,layout


class WorkflowPage(QWidget):
    def __init__(self,on_run=None,on_stop=None):
        super().__init__();self.setObjectName("workflowPage");self.on_run=on_run;self.on_stop=on_stop;self.draft=GraphDraft()
        self.cards={};self.lines=[];self.selected=None;self.dirty=False;self.building=False;self.params_dirty=False
        self.history=GraphHistory(workflows.MAX_NODES,workflows.MAX_EDGES)
        self._params_before=None;self._params_first=False;self._drag_before=None;self._drag_active=False
        self.node_tags={};self._pending_source=None;self._pending_targets=set()
        self._group_frames={};self._group_codes={}
        self._stop_event=None;self.resume_mode=False;self.resume_state=None
        self._launching=False;self._run_started=False;self._run_reported=False;self._run_generation=0
        self._saved_ids=set();self._saved_rows={};self._saved_tokens={};self._origin_token=None
        outer=QVBoxLayout(self);outer.setContentsMargins(0,0,0,0);outer.setSpacing(8)
        tools,tool_layout=_section_card("Конструктор сценариев","Настройте триггеры и соберите цепочку действий.")
        tool_layout.setContentsMargins(12,8,12,8);tool_layout.setSpacing(3)
        outer.addWidget(tools)
        self.document_card=tools
        from .qt_workflow_guide import WorkflowGuide
        self.workflow_guide=WorkflowGuide();outer.addWidget(self.workflow_guide)
        header=tool_layout.itemAt(0).layout();caption=tool_layout.itemAt(1).widget()
        title=header.itemAt(0).widget();title.setAccessibleDescription(caption.text());title.setToolTip(caption.text());caption.hide()
        self.document_title=title
        self.workflow_guide.attach_toggle(header)
        self._top_layout=QVBoxLayout();self._top_layout.setSpacing(3);tool_layout.addLayout(self._top_layout)
        self._toolbar_layout_key=None
        self._meta_layout=QGridLayout();tool_layout.addLayout(self._meta_layout)
        self.saved=QComboBox();self.saved.setPlaceholderText("Сохранённые сценарии");self.saved.setMinimumHeight(44)
        self._toolbar_buttons=[]
        def toolbar(text,fn,role="pill"):
            b=QPushButton(text);b.setObjectName(role);b.clicked.connect(fn)
            b.setMinimumSize(44,44);b.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed)
            self._toolbar_buttons.append(b);return b
        self.open_button=toolbar("\u041e\u0442\u043a\u0440\u044b\u0442\u044c",self.open_saved)
        self.new_button=toolbar("\u041d\u043e\u0432\u044b\u0439",self.new)
        self.save_button=toolbar("\u0421\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c",self.save,"accent")
        self.delete_button=toolbar("\u0423\u0434\u0430\u043b\u0438\u0442\u044c",self.delete_saved)
        self.delete_button.setToolTip("\u0423\u0434\u0430\u043b\u0438\u0442\u044c \u0432\u044b\u0431\u0440\u0430\u043d\u043d\u044b\u0439 \u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d\u043d\u044b\u0439 \u0441\u0446\u0435\u043d\u0430\u0440\u0438\u0439")
        self.run_button=toolbar("\u0422\u0435\u0441\u0442",self.run)
        self.resume_button=toolbar("\u041f\u0440\u043e\u0434\u043e\u043b\u0436\u0438\u0442\u044c",lambda:self.run(resume=True))
        self.stop_button=toolbar("\u0421\u0442\u043e\u043f",self.stop_test)
        self.stop_button.setEnabled(False);self.resume_button.setEnabled(False)
        self.open_button.setEnabled(False);self.delete_button.setEnabled(False)
        self.saved.currentIndexChanged.connect(lambda *_:self._sync_toolbar())
        self.name=QLineEdit();self.triggers=QLineEdit();self.name.setPlaceholderText("Название");self.triggers.setPlaceholderText("Фразы через запятую")
        self.name.setAccessibleName("Название сценария");self.triggers.setAccessibleName("Фразы-триггеры через запятую")
        self.saved.setAccessibleName("Сохранённые сценарии")
        self.enabled=QCheckBox("Включён");self.continue_error=QCheckBox("Продолжать при ошибке")
        for w in (self.name,self.triggers):w.textEdited.connect(self.mark_dirty)
        self.enabled.toggled.connect(self.mark_dirty);self.continue_error.toggled.connect(self.mark_dirty)
        self._middle=QBoxLayout(QBoxLayout.Direction.LeftToRight);self._middle.setSpacing(6);outer.addLayout(self._middle,1)
        self.scene=QGraphicsScene(self);self.scene.setSceneRect(0,0,1300,900);self.scene.setBackgroundBrush(QBrush(_glass("card_bottom")))
        self.scene.selectionChanged.connect(self.select)
        self.view=GraphView(self.scene);self.view.setObjectName("workflowCanvas");self.view.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.group_action=self.view.addAction("Сгруппировать")
        self.ungroup_action=self.view.addAction("Разгруппировать")
        self.select_group_action=self.view.addAction("Выбрать всю группу")
        self.select_group_action.triggered.connect(self.select_group)
        self.rename_group_action=self.view.addAction("Переименовать группу")
        self.rename_group_action.triggered.connect(self.rename_group)

        for action,shortcut,ungroup in ((self.group_action,"Ctrl+G",False),(self.ungroup_action,"Ctrl+Shift+G",True)):
            action.setShortcut(shortcut);action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            action.triggered.connect(lambda checked=False,ungroup=ungroup:self.change_group(ungroup))
        self.view.setMinimumSize(230,125);self.view.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing,True)
        self.view.setAccessibleName("Граф сценария")
        self.view.setToolTip("Ctrl + колесо мыши для масштаба"+" · Ctrl+0 — весь граф")
        canvas=QWidget();canvas.setObjectName("card");canvas.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        canvas.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        self.canvas_card=canvas
        column=QVBoxLayout(canvas);column.setContentsMargins(8,6,8,6);column.setSpacing(3)
        strip=QHBoxLayout();strip.setSpacing(6)
        self.graph_header=strip
        self.graph_summary=QLabel();self.graph_summary.setObjectName("sectionCaption")
        header_text=QVBoxLayout();header_text.setSpacing(3)
        graph_title=QLabel("Схема");graph_title.setObjectName("sectionTitle")
        self.graph_title=graph_title
        header_text.addWidget(graph_title);header_text.addWidget(self.graph_summary)
        strip.addLayout(header_text,1)
        self.zoom_label=QLabel("100%");self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_label.setMinimumWidth(50)
        self.view.zoomChanged.connect(lambda value:self.zoom_label.setText(f"{value}%"))
        def zoom_button(text,hint,factor):
            button=QPushButton(text);button.setObjectName("pill");button.setFixedSize(44,44)
            button.setAccessibleName(hint);button.setToolTip(hint)
            button.clicked.connect(lambda checked=False:self.view.zoom_by(factor))
            return button
        self.zoom_out=zoom_button("−","Уменьшить (Ctrl+−)",1/1.15)
        self.zoom_in=zoom_button("+","Увеличить (Ctrl++)",1.15)
        self.expand_canvas=QPushButton("Расширить")
        self.expand_canvas.setCheckable(True)
        self.expand_canvas.setToolTip("Скрыть инспектор и показать схему на всю ширину")
        self.expand_canvas.toggled.connect(self.toggle_inspector)
        strip.addWidget(self.expand_canvas)
        strip.addWidget(self.zoom_out);strip.addWidget(self.zoom_label);strip.addWidget(self.zoom_in)
        column.addLayout(strip)
        link_row=QHBoxLayout();link_row.setSpacing(8)
        self.link_hint=_section_caption("Связь: щёлкните выход, затем вход.")
        self.link_hint.setWordWrap(True);self.link_hint.setMinimumWidth(0);self.link_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.link_cancel=QPushButton("Отмена связи");self.link_cancel.setObjectName("pill")
        self.link_cancel.setMinimumSize(44,44);self.link_cancel.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed)
        self.link_cancel.setToolTip("Сбросить выбранный выход (Esc на холсте)")
        self.link_cancel.setEnabled(False);self.link_cancel.clicked.connect(lambda:self.cancel_port_link())
        link_row.addWidget(self.link_hint,1);link_row.addWidget(self.link_cancel)
        column.addLayout(link_row);column.addWidget(self.view,1)
        self.view.portClicked.connect(self.port_click);self.view.portEscape.connect(self.cancel_port_link)
        self._middle.addWidget(canvas,3);canvas.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
        self.fit_button=QPushButton("Весь граф");self.fit_button.setObjectName("pill");self.fit_button.setToolTip("Отобразить все блоки в рабочей области");self.fit_button.clicked.connect(self._fit_and_reveal_graph);self.fit_button.setAccessibleDescription("Подогнать масштаб всех блоков и перейти к схеме");self.fit_button.setToolTip(self.fit_button.accessibleDescription())
        self.fit_button.setMinimumSize(44,44);self.fit_button.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed)
        self.graph_footer=link_row
        self._toolbar_buttons.append(self.fit_button)
        self.undo_button=toolbar("Отменить",self.undo_graph)
        self.undo_button.setToolTip("Отменить изменение схемы (Ctrl+Z на холсте)")
        self.redo_button=toolbar("Вернуть",self.redo_graph)
        self.redo_button.setToolTip("Вернуть изменение схемы (Ctrl+Y на холсте)")
        self.view.undoRequested.connect(self.undo_graph);self.view.redoRequested.connect(self.redo_graph)
        self.arrange_button=toolbar("Упорядочить",self.arrange_graph)
        self.arrange_button.setToolTip("Разложить блоки по цепочкам. Связи и параметры не меняются.")
        self._init_toolbar_groups()
        self.inspector,right=_section_card("Инспектор блоков","Добавление, связи и параметры.")
        right.setSpacing(7)
        self.inspector.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        from PySide6.QtWidgets import QScrollArea
        self.inspector_scroll=QScrollArea()
        self.inspector_scroll.setWidgetResizable(True)
        self.inspector_scroll.setWidget(self.inspector)
        self.inspector_scroll.setMinimumWidth(260)
        self._middle.addWidget(self.inspector_scroll,2)
        right.addWidget(_section_caption("Библиотека действий"));self.library=QComboBox()
        for item in workflows.LIBRARY_BY_ID.values():self.library.addItem(item["title"],item["id"])
        right.addWidget(self.library);btn=QPushButton("Добавить блок");self.add_button=btn;btn.setObjectName("accent");btn.clicked.connect(self.add);right.addWidget(btn)
        right.addWidget(_section_caption("Направление связи"));self.source=QComboBox();self.target=QComboBox();self._inspector_pairs=[];self._inspector_wide=None
        def endpoint(combo,label):
            field=QWidget();field.setObjectName("linkField");field.setStyleSheet("QWidget#linkField{background:transparent;}");layout=QVBoxLayout(field);layout.setContentsMargins(0,0,0,0);layout.setSpacing(4)
            caption=_section_caption(label);caption.setBuddy(combo)
            layout.addWidget(caption);layout.addWidget(combo)
            return field
        self._pair(right,endpoint(self.source,"Выход из блока"),endpoint(self.target,"Вход в блок"))
        btn=QPushButton("Соединить");btn.setObjectName("pill");btn.clicked.connect(self.connect_nodes);connect_button=btn
        btn=QPushButton("Удалить выбранную связь");btn.setToolTip("Удаляется только связь между выбранными выходом и входом.");btn.clicked.connect(self.disconnect);self._pair(right,connect_button,btn)
        self.connect_button,self.disconnect_button=connect_button,btn
        self.selection_caption=_section_caption("Параметры блока")
        right.addWidget(self.selection_caption)
        # Same selection as the canvas, not a second draft or action endpoint.
        self.node_picker=QComboBox();self.node_picker.setMinimumHeight(44)
        self.node_picker.setAccessibleName("Выбранный блок")
        self.node_picker.setAccessibleDescription("Выберите блок для редактирования его параметров. Выбор не запускает сценарий.")
        self.node_picker.setToolTip("Выбор блока на схеме без мыши.")
        self.node_picker.activated.connect(self._pick_node)
        right.addWidget(self.node_picker)
        from .qt_workflow_params import ParameterInspector
        self.parameter_editor=ParameterInspector(workflows.validate_graph)
        self.params=self.parameter_editor.raw
        right.addWidget(self.parameter_editor);self.params.textChanged.connect(self.params_changed)
        self.params.setTabChangesFocus(True)
        self.params.setAccessibleName("Параметры выбранного шага (JSON)")
        self.apply_button=QPushButton("Применить параметры");self.apply_button.setObjectName("pill");self.apply_button.clicked.connect(self.apply_params)
        self.remove_button=QPushButton("Удалить выбранный блок");self.remove_button.clicked.connect(self.remove)
        self._pair(right,self.apply_button,self.remove_button)
        self.duplicate_button=QPushButton("Копировать блок");self.duplicate_button.setObjectName("pill")
        self.duplicate_button.setToolTip("Создать копию выбранного блока без связей.")
        self.duplicate_button.clicked.connect(self.duplicate);right.addWidget(self.duplicate_button)
        self.group_button=QPushButton("Сгруппировать");self.ungroup_button=QPushButton("Разгруппировать")
        for button in (self.group_button,self.ungroup_button):
            button.setObjectName("pill");button.setMinimumHeight(44)
        self.group_button.setToolTip("Визуальная группа для двух или более свободных блоков (Ctrl+G на холсте).")
        self.ungroup_button.setToolTip("Убрать рамку выбранной группы (Ctrl+Shift+G на холсте).")
        self.group_button.clicked.connect(lambda:self.change_group(False))
        self.ungroup_button.clicked.connect(lambda:self.change_group(True))
        self._pair(right,self.group_button,self.ungroup_button)
        self.rename_group_button=QPushButton("Переименовать группу");self.rename_group_button.setObjectName("pill")
        self.rename_group_button.setMinimumHeight(44)
        self.rename_group_button.setToolTip("Изменить только название визуальной группы выбранного блока.")
        self.rename_group_button.clicked.connect(self.rename_group)
        self.select_group_button=QPushButton("Выбрать всю группу");self.select_group_button.setObjectName("pill")
        self.select_group_button.setMinimumHeight(44)
        self.select_group_button.setToolTip("Выбрать все блоки визуальной группы для совместного перемещения.")
        self.select_group_button.clicked.connect(self.select_group)
        self._pair(right,self.select_group_button,self.rename_group_button)


        right.addStretch();self.inspector.installEventFilter(self)
        # A long saved workflow/card name must not turn into a window minimum.
        self.node_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.node_picker.setMinimumContentsLength(12);self.node_picker.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        for combo,label in ((self.saved,"Сохранённые сценарии"),(self.library,"Библиотека действий"),
                            (self.source,"Выход блока"),(self.target,"Вход блока")):
            combo.setAccessibleName(label)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
            combo.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        self.status=WorkflowNotice("Qt-конструктор: сохранение использует прежнюю проверку графа.")
        self.status.setObjectName("sectionCaption");self.status.setWordWrap(True);outer.addWidget(self.status)
        self._layout_band=None;self._apply_responsive_layout(self.width())
        self.refresh_saved();self.load_draft(self.draft)

    def toggle_inspector(self,expanded):
        if hasattr(self,"workspace"):
            self.workspace.sync_inspector()
            return
        self.inspector_scroll.setVisible(not expanded)
        self.expand_canvas.setText("Инспектор" if expanded else "Расширить")
        self.view.request_fit()

    def _fit_and_reveal_graph(self):
        # Fit retains its existing semantics. On compact scroll pages, the
        # explicit action also reveals the canvas rather than updating it offscreen.
        self.view.fit_graph()
        parent=self.parentWidget()
        while parent is not None:
            if isinstance(parent,QScrollArea):
                # QScrollArea.ensureWidgetVisible may reveal only the first
                # pixels of a tall graphics view. Align its real top instead.
                top=self.view.mapTo(parent.viewport(),QPoint()).y()
                if top<0 or top+self.view.height()>parent.viewport().height():
                    bar=parent.verticalScrollBar();bar.setValue(bar.value()+top-8)
                break
            parent=parent.parentWidget()
        self.view.setFocus(Qt.FocusReason.OtherFocusReason)

    def _init_toolbar_groups(self):
        self._file_label=_section_caption("Сценарий")
        self._run_label=_section_caption("Проверка")
        self._edit_label=_section_caption("Схема")
        for label in (self._file_label,self._run_label,self._edit_label):
            label.setWordWrap(False);label.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed)
        def group():
            panel=QWidget();panel.setObjectName("profileField");panel.setAutoFillBackground(False)
            box=QVBoxLayout(panel);box.setContentsMargins(0,0,0,0);box.setSpacing(8)
            return panel,box
        self._file_group,self._file_rows=group()
        self._run_group,self._run_rows=group()
        self._edit_group,self._edit_rows=group()
        self._top_layout.addWidget(self._file_group)
        self._secondary_toolbar=QWidget();self._secondary_toolbar.setObjectName("profileField")
        self._secondary_bar=QBoxLayout(QBoxLayout.Direction.LeftToRight,self._secondary_toolbar)
        self._secondary_bar.setContentsMargins(0,0,0,0);self._secondary_bar.setSpacing(16)
        self._secondary_bar.addWidget(self._run_group,0);self._secondary_bar.addWidget(self._edit_group,0)
        self._secondary_bar.addStretch(1);self._top_layout.addWidget(self._secondary_toolbar)
        self._file_actions=(self.open_button,self.new_button,self.save_button,self.delete_button)
        self._run_actions=(self.run_button,self.resume_button,self.stop_button)
        self._edit_actions=(self.fit_button,self.undo_button,self.redo_button,self.arrange_button)

    @staticmethod
    def _natural_width(widget):
        widget.ensurePolished()
        return max(0,widget.minimumWidth(),widget.minimumSizeHint().width(),widget.sizeHint().width())

    def _row_width(self,items):
        return sum(self._natural_width(w) for w in items)+8*max(0,len(items)-1)

    def _pack_toolbar(self,items,width):
        rows=[];current=[]
        for widget in items:
            if current and self._row_width(current+[widget])>width:
                rows.append(current);current=[]
            current.append(widget)
        if current:rows.append(current)
        # Prefer two balanced rows over a lonely final control when possible.
        if len(rows)>1 and len(rows[-1])==1 and len(rows[-2])>=3:
            moved=rows[-2][-1]
            if self._row_width([moved]+rows[-1])<=width:
                rows[-2].pop();rows[-1].insert(0,moved)
        return rows

    def _place_toolbar_rows(self,box,rows):
        while box.count():
            entry=box.takeAt(0);layout=entry.layout()
            if layout is not None:
                while layout.count():layout.takeAt(0)
                layout.deleteLater()
        for row in rows:
            line=QHBoxLayout();line.setContentsMargins(0,0,0,0);line.setSpacing(8)
            for widget in row:line.addWidget(widget,1 if widget is self.saved else 0,Qt.AlignmentFlag.AlignVCenter)
            if self.saved not in row or len(row)>2:line.addStretch(1)
            box.addLayout(line)

    def _reflow_toolbar(self,width):
        if getattr(self,"_compact_controls",False):return
        if not hasattr(self,"_file_group"):return
        available=max(1,width-26)
        file_items=[self._file_label,self.saved,*self._file_actions]
        if self._row_width(file_items)<=available:
            file_rows=[file_items]
        else:
            file_rows=[[self._file_label,self.saved],*self._pack_toolbar(list(self._file_actions),available)]
        # Keep the file picker close to its actions on desktop; full width on
        # a compact dedicated row, rather than an oversized empty stripe.
        limit=460 if len(file_rows)==1 else 16777215
        if self.saved.maximumWidth()!=limit:self.saved.setMaximumWidth(limit)
        run_items=[self._run_label,*self._run_actions]
        edit_items=[self._edit_label,*self._edit_actions]
        together=self._row_width(run_items)+self._row_width(edit_items)+16<=available
        run_rows=[run_items] if together else self._pack_toolbar(run_items,available)
        edit_rows=[edit_items] if together else self._pack_toolbar(edit_items,available)
        key=(together,tuple(tuple(id(w) for w in row) for row in file_rows),
              tuple(tuple(id(w) for w in row) for row in run_rows),
              tuple(tuple(id(w) for w in row) for row in edit_rows))
        if key==self._toolbar_layout_key:return
        self._toolbar_layout_key=key
        for box,rows in ((self._file_rows,file_rows),(self._run_rows,run_rows),(self._edit_rows,edit_rows)):
            self._place_toolbar_rows(box,rows)
        self._secondary_bar.setDirection(QBoxLayout.Direction.LeftToRight if together else QBoxLayout.Direction.TopToBottom)
        self._secondary_bar.setSpacing(16 if together else 8)

    def _pair(self,layout,a,b):
        pair=QBoxLayout(QBoxLayout.Direction.TopToBottom);pair.setSpacing(7)
        for control in (a,b):
            control.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
            pair.addWidget(control,1)
        layout.addLayout(pair);self._inspector_pairs.append(pair)

    def _fit_inspector_pairs(self):
        if not isValid(self) or not hasattr(self,"_inspector_pairs") or not hasattr(self,"params"):return
        if hasattr(self,"workspace"):return
        wide=self.inspector.width()>=290
        if self._inspector_wide==wide:return
        self._inspector_wide=wide
        for pair in self._inspector_pairs:
            pair.setDirection(QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom)
        self.params.setMaximumHeight(148 if wide else 136)
        self.updateGeometry()

    def eventFilter(self,watched,event):
        if watched is getattr(self,"inspector",None) and event.type()==QEvent.Type.Resize:
            QTimer.singleShot(0,self._fit_inspector_pairs)
        return super().eventFilter(watched,event)

    def _apply_responsive_layout(self,width):
        """Reflow existing widgets, never recreate controls or the graph scene."""
        if hasattr(self,"workspace"):
            self.workspace.reflow(width)
            return
        # A resizable scroll child can be held wider than its viewport by
        # the previous toolbar minimum. Use the actual available width to
        # break that feedback loop on desktop -> compact transitions.
        parent=self.parentWidget()
        if (parent is not None and isinstance(parent.parentWidget(),QAbstractScrollArea)
                and parent.parentWidget().viewport() is parent and parent.width()>0):
            width=min(width,parent.width())
        self._reflow_toolbar(width)
        band=2 if width>=720 else 1 if width>=740 else 0
        preferred=max(145,min(430,self.window().height()-410))
        if getattr(self.view,"_preferred_height",360)!=preferred:
            self.view._preferred_height=preferred;self.view.updateGeometry()
        if band==self._layout_band:return
        self._layout_band=band
        meta=self._meta_layout
        while meta.count():meta.takeAt(0)
        for col in range(4):meta.setColumnStretch(col,0)
        self.view.setMinimumHeight(125)
        if band==2:
            meta.addWidget(self.name,0,0);meta.addWidget(self.triggers,0,1)
            meta.addWidget(self.enabled,0,2);meta.addWidget(self.continue_error,0,3)
            meta.setColumnStretch(0,1);meta.setColumnStretch(1,2)
            self._middle.setDirection(QBoxLayout.Direction.LeftToRight)
            self._middle.setStretch(0,3);self._middle.setStretch(1,2)
        else:
            meta.addWidget(self.name,0,0);meta.addWidget(self.triggers,0,1)
            meta.addWidget(self.enabled,1,0);meta.addWidget(self.continue_error,1,1)
            meta.setColumnStretch(0,1);meta.setColumnStretch(1,2)
            self._middle.setDirection(QBoxLayout.Direction.TopToBottom)
            self._middle.setStretch(0,1);self._middle.setStretch(1,0)
        self._middle.invalidate()
        QTimer.singleShot(0,self._fit_inspector_pairs)
        self.updateGeometry()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._apply_responsive_layout(event.size().width())

    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange,QEvent.Type.FontChange) and hasattr(self,"_file_group"):
            QTimer.singleShot(0,lambda:self._apply_responsive_layout(self.width()) if isValid(self) else None)

    @property
    def stop_event(self):
        return self._stop_event

    @stop_event.setter
    def stop_event(self,event):
        # Existing main.run_workflow_test sets this token synchronously and
        # clears it on the UI thread on every completion/busy-rejection path.
        previous=self._stop_event
        self._stop_event=event
        if not isValid(self):return
        if event is not None:
            self._run_started=True
        elif previous is not None:
            self._launching=False
            self.resume_mode=False
            if self._run_reported:
                self.status.setText("\u0422\u0435\u0441\u0442 \u0437\u0430\u0432\u0435\u0440\u0448\u0451\u043d \u0438\u043b\u0438 \u043e\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d. \u0420\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442 \u2014 \u0432 \u0446\u0435\u043d\u0442\u0440\u0435 \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0439.")
            else:
                self.status.setText("\u0417\u0430\u043f\u0443\u0441\u043a \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0434\u0438\u0430\u043b\u043e\u0433.")
        self._sync_toolbar()

    def _running(self):
        return self._launching or self.stop_event is not None

    def _sync_toolbar(self):
        if not hasattr(self,"inspector"):return
        running=self._running()
        self.saved.setEnabled(not running)
        has_saved=bool(self.saved.currentData())
        self.open_button.setEnabled(not running and has_saved)
        self.delete_button.setEnabled(not running and has_saved)
        self.new_button.setEnabled(not running)
        self.save_button.setEnabled(not running)
        self.run_button.setEnabled(not running and self.on_run is not None)
        eligible=(not self.dirty and self.draft.model.get("id") in self._saved_ids
                  and self.resume_state is not None and self.on_run is not None)
        self.resume_button.setEnabled(not running and eligible)
        self.stop_button.setEnabled(self.stop_event is not None and not self.stop_event.is_set())
        for control in (self.name,self.triggers,self.enabled,self.continue_error,self.inspector):
            control.setEnabled(not running)
        self.view.setInteractive(not running)
        if running:self.cancel_port_link(quiet=True)
        self.link_cancel.setEnabled(not running and self._pending_source is not None)
        self.undo_button.setEnabled(not running and bool(self.history.undo_stack or (self.params_dirty and self._params_before)))
        self.redo_button.setEnabled(not running and bool(self.history.redo_stack))
        ids=self._selected_card_ids()
        single=len(ids)==1 and self.selected in ids and self.draft.node(self.selected) is not None
        for button in (self.duplicate_button,self.remove_button,self.apply_button):
            button.setEnabled(not running and single)
        self.parameter_editor.setEnabled(not running and len(ids)<=1)
        if len(ids)>1:
            self.selection_caption.setText(f"Выбрано блоков: {len(ids)}. Для параметров выберите один.")
            self.selection_caption.setToolTip("Группировка не меняет связи или порядок выполнения.")
        else:self._describe_selection(self.draft.node(self.selected) if single else None)
        self._sync_node_picker(ids,running)
        can_group,can_ungroup=self._group_availability(ids)
        self.group_button.setEnabled(can_group);self.ungroup_button.setEnabled(can_ungroup)
        self.group_action.setEnabled(can_group);self.ungroup_action.setEnabled(can_ungroup)
        self.rename_group_action.setEnabled(can_ungroup)
        self.rename_group_button.setEnabled(can_ungroup)
        # Keep the existing compact inspector free of unrelated controls;
        # selecting any member exposes the group-specific operation.
        self.rename_group_button.setVisible(bool(can_ungroup) and (not hasattr(self,"section_buttons") or self.section_buttons[2].isChecked()))
        members=self._group_selection_members(ids) if can_ungroup else set()
        can_select=bool(members and ids!=members)
        self.select_group_action.setEnabled(can_select)
        self.select_group_button.setEnabled(can_select)
        self.select_group_button.setVisible(bool(can_ungroup) and (not hasattr(self,"section_buttons") or self.section_buttons[2].isChecked()))


        self.arrange_button.setEnabled(not running and bool(self.draft.model["nodes"]))
        if hasattr(self,"workspace"):self.workspace.sync_selection(single)

    def _sync_node_picker(self,ids,running):
        picker=self.node_picker
        placeholder="Выберите блок" if len(ids)<2 else f"Выбрано блоков: {len(ids)}"
        picker.setPlaceholderText(placeholder)
        picker.setEnabled(not running and picker.count()>0)
        index=picker.findData(next(iter(ids))) if len(ids)==1 else -1
        if picker.currentIndex()!=index:
            old=picker.blockSignals(True)
            try:picker.setCurrentIndex(index)
            finally:picker.blockSignals(old)

    def _pick_node(self,index):
        if self.building or self._running() or self._drag_active:return
        identifier=self.node_picker.itemData(index)
        card=self.cards.get(identifier)
        if card is None or self.draft.node(identifier) is None:
            self._sync_toolbar();return
        # Select atomically, then use the same commit/validation path as
        # canvas selection. On invalid pending params, select() restores
        # the original card and _sync_toolbar restores picker selection.
        self.building=True
        try:
            self.scene.clearSelection()
            card.setSelected(True)
        finally:self.building=False
        self.select()
        current=self.cards.get(self.selected)
        if current is not None:self.view.ensureVisible(current,32,32)
        self._sync_toolbar()

    def _selected_card_ids(self):
        try:return {item.node_id for item in self.scene.selectedItems() if isinstance(item,Card)}
        except RuntimeError:return set()

    def _group_availability(self,ids):
        if (self._running() or self.building or self._drag_active or self.params_dirty or
                not ids or "trigger" in ids or any(self.draft.node(i) is None for i in ids)):
            return False,False
        groups=self.draft.model.get("groups",[])
        touched=[g for g in groups if ids.intersection(g["node_ids"])]
        return (len(ids)>=2 and not touched and len(groups)<50,
                len(touched)==1 and ids.issubset(touched[0]["node_ids"]))

    def _node_label(self,identifier):
        if hasattr(self,"workspace"):return self.workspace.node_labels.get(identifier,"Триггер")
        if identifier=="trigger":return "Триггер"
        node=self.draft.node(identifier)
        if node is None:return ""
        tag=self.node_tags.get(identifier,"")
        return (tag+" · " if tag else "")+str(node["title"])

    def _paint_link_feedback(self):
        if hasattr(self,"link_cancel") and isValid(self.link_cancel):
            self.link_cancel.setEnabled(self._pending_source is not None and not self._running())
        for card in self.cards.values():
            if isValid(card):card.update()

    def cancel_port_link(self,quiet=False):
        had=self._pending_source is not None
        self._pending_source=None;self._pending_targets=set()
        if hasattr(self,"link_hint") and isValid(self.link_hint):
            self.link_hint.setText("Связь: щёлкните выход, затем вход.")
        if had:
            if not quiet and isValid(self.status):self.status.setText("Выбор связи отменён.")
            self._paint_link_feedback()

    def port_click(self,identifier,role):
        if self._running() or identifier not in self.cards:return
        if role=="out":
            if identifier==self._pending_source:
                self.cancel_port_link();return
            targets=set()
            for node in self.draft.model["nodes"]:
                try:self.draft._check_connection(identifier,node["id"])
                except ValueError:continue
                targets.add(node["id"])
            if not targets:
                self.cancel_port_link(quiet=True)
                self.status.setText("Нет доступного входа. Удалите предыдущую связь или добавьте блок.")
                return
            self._pending_source=identifier;self._pending_targets=targets
            self.source.setCurrentIndex(self.source.findData(identifier))
            label=self._node_label(identifier)
            self.link_hint.setText("Выход: "+(label[:38]+"…" if len(label)>38 else label)+". Выберите вход · Esc — отмена.")
            self._paint_link_feedback()
            self.status.setText("Выбран выход. Щёлкните вход нужного блока.")
        elif role=="in":
            if self._pending_source is None:
                self.status.setText("Сначала выберите выход.");return
            source=self._pending_source
            self.source.setCurrentIndex(self.source.findData(source))
            self.target.setCurrentIndex(self.target.findData(identifier))
            if self._connect_pair(source,identifier):
                self.cancel_port_link(quiet=True)

    def hideEvent(self,event):
        self.cancel_port_link(quiet=True)
        super().hideEvent(event)

    def _capture_graph(self,committed_params=False):
        model=self.draft.model
        selected=self.selected if self.selected in self.cards else None
        node=self.draft.node(selected)
        text=self.params.toPlainText()
        pending=self.params_dirty
        if committed_params:
            try:text=json.dumps(node["params"],ensure_ascii=False,indent=2) if node else ""
            except (ValueError,TypeError,RecursionError):return None
            pending=False
        ids=sorted(card.node_id for card in self.scene.selectedItems() if isinstance(card,Card))
        return self.history.pack(dict(workflow_id=model["id"],nodes=model["nodes"],edges=model["edges"],
            groups=model.get("groups",[]),selected=selected,selected_ids=ids,
            source=self.source.currentData(),target=self.target.currentData(),
            params_text=text,params_dirty=pending,params_first=self._params_first if pending else False))

    def _record_graph_change(self,before):
        if not self.history.record(before,self._capture_graph()):
            self.status.setText("Изменение сохранено в черновике, но слишком велико для истории.")
        self._sync_toolbar()

    def _begin_graph_drag(self):
        if self._running() or self.building or self._drag_active:return
        self._drag_active=True;self._drag_before=self._capture_graph()

    def _finish_graph_drag(self):
        if not self._drag_active:return
        before=self._drag_before;self._drag_active=False;self._drag_before=None
        self._record_graph_change(before)

    def _restore_graph(self,raw):
        state=self.history.unpack(raw,self.draft.model["id"])
        if state is None:
            self.history.clear();self._sync_toolbar()
            self.status.setText("История черновика недоступна.");return False
        for key in ("nodes","edges","groups"):self.draft.model[key]=state[key]
        self.selected=None;self.params_dirty=False;self._params_first=False;self._params_before=None
        self.redraw();self.building=True
        try:
            self.selected=state["selected"]
            for identifier in state["selected_ids"]:
                card=self.cards.get(identifier)
                if card:card.setSelected(True)
            for combo,key in ((self.source,"source"),(self.target,"target")):
                combo.setCurrentIndex(combo.findData(state[key]))
            node=self.draft.node(self.selected)
            self._describe_selection(node)
            show=getattr(self,"_show_selected_params",None)
            if show:show(node)
            self.params.setPlainText(state["params_text"])
            self.params_dirty=state["params_dirty"];self._params_first=state["params_first"]
            if self.params_dirty:self._params_before=self._capture_graph(committed_params=True)
        finally:self.building=False
        # Keep origin/checkpoint ownership untouched; a restored draft still
        # requires explicit Save before it can become a resume candidate.
        self.dirty=True;self._sync_toolbar();return True

    def undo_graph(self):
        if self._running():return
        self.cancel_port_link(quiet=True);self._finish_graph_drag()
        current=self._capture_graph()
        if self.params_dirty and self._params_before is not None and (self._params_first or not self.history.undo_stack):
            state=self.history.undo_pending(self._params_before,current)
        else:state=self.history.undo(current)
        if state is not None and self._restore_graph(state):self.status.setText("Изменение схемы отменено.")
        elif state is None and current is None:self.status.setText("Черновик слишком велик для истории.")

    def redo_graph(self):
        if self._running():return
        self.cancel_port_link(quiet=True);self._finish_graph_drag()
        current=self._capture_graph();state=self.history.redo(current)
        if state is not None and self._restore_graph(state):self.status.setText("Изменение схемы восстановлено.")
        elif state is None and current is None:self.status.setText("Черновик слишком велик для истории.")

    def arrange_graph(self):
        if self._running() or self.building:return
        self.cancel_port_link(quiet=True);self._finish_graph_drag()
        try:
            if any(n["id"] not in self.cards for n in self.draft.model["nodes"]):
                raise ValueError("Схема ещё не готова к упорядочиванию.")
            before=self._capture_graph()
            if before is None:raise ValueError("Черновик слишком велик для безопасной отмены упорядочивания.")
            old_positions={node["id"]:(node["x"],node["y"]) for node in self.draft.model["nodes"]}
            old_first,old_params_before=self._params_first,self._params_before
            changed,detached=self.draft.arrange()
            if changed:
                self.building=True
                try:
                    for node in self.draft.model["nodes"]:
                        self.cards[node["id"]].setPos(node["x"],node["y"])
                finally:self.building=False
                self.draw_edges()
                # A layout change is newer than the untouched pending raw
                # edit. Graph Undo must restore positions first, not the text.
                if self.params_dirty:
                    self._params_first=False
                    self._params_before=self._capture_graph(committed_params=True)
                after=self._capture_graph()
                if after is None:
                    # This explicit operation must remain undoable even at
                    # the history size bound. Restore only positions/order flags.
                    self.building=True
                    try:
                        for node in self.draft.model["nodes"]:
                            node["x"],node["y"]=old_positions[node["id"]]
                            self.cards[node["id"]].setPos(node["x"],node["y"])
                    finally:self.building=False
                    self._params_first,self._params_before=old_first,old_params_before
                    self.draw_edges()
                    raise ValueError("Черновик слишком велик для безопасной отмены упорядочивания.")
                self.history.record(before,after);self.mark_dirty()
            self.view.fit_graph()
            self.status.setText(("Схема упорядочена." if changed else "Схема уже упорядочена.")+
                (f" Несвязанных блоков: {detached}." if detached else ""))
        except ValueError as exc:self.status.setText(str(exc))

    def mark_dirty(self,*args):
        if not self.building:
            self.dirty=True;self._sync_toolbar()

    def refresh_saved(self,preferred_id=None):
        selected=preferred_id or self.saved.currentData()
        try:
            items,tokens=workflows.editor_snapshot()
        except (ValueError,OSError) as exc:
            self.status.setText(str(exc));return False
        self._saved_rows={m["id"]:copy.deepcopy(m) for m in items}
        self._saved_tokens=tokens
        self._saved_ids=set(self._saved_rows)
        self.saved.blockSignals(True)
        try:
            self.saved.clear()
            for m in items:self.saved.addItem(m["name"],m["id"])
            if selected in self._saved_ids:self.saved.setCurrentIndex(self.saved.findData(selected))
            elif self.draft.model.get("id") in self._saved_ids:
                self.saved.setCurrentIndex(self.saved.findData(self.draft.model["id"]))
        finally:
            self.saved.blockSignals(False)
        self._sync_toolbar()
        return True

    def discard_ok(self):
        return not self.dirty or QMessageBox.question(self,"\u041d\u0435\u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d\u043d\u044b\u0439 \u0447\u0435\u0440\u043d\u043e\u0432\u0438\u043a",
            "\u0421\u0431\u0440\u043e\u0441\u0438\u0442\u044c \u043d\u0435\u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d\u043d\u044b\u0435 \u0438\u0437\u043c\u0435\u043d\u0435\u043d\u0438\u044f?",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)==QMessageBox.StandardButton.Yes

    def new(self):
        if not self._running() and self.discard_ok():self.load_draft(GraphDraft())

    def open_saved(self):
        if self._running() or not self.discard_ok():return
        id=self.saved.currentData()
        if not self.refresh_saved(id):return
        m=self._saved_rows.get(id)
        if m:self.load_draft(GraphDraft(m))
        else:
            self.refresh_saved();self.status.setText("\u0421\u043e\u0445\u0440\u0430\u043d\u0451\u043d\u043d\u044b\u0439 \u0441\u0446\u0435\u043d\u0430\u0440\u0438\u0439 \u043d\u0435 \u043d\u0430\u0439\u0434\u0435\u043d.")

    def delete_saved(self):
        if self._running():return
        id=self.saved.currentData()
        if not id:return
        try:
            saved=self._saved_rows.get(id)
            token=self._saved_tokens.get(id)
            if not saved:
                self.refresh_saved();self.status.setText("\u0421\u0446\u0435\u043d\u0430\u0440\u0438\u0439 \u0443\u0436\u0435 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u0435\u043d.");return
            is_current=(self.draft.model.get("id")==id)
            message="\u0423\u0434\u0430\u043b\u0438\u0442\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d\u043d\u044b\u0439 \u0441\u0446\u0435\u043d\u0430\u0440\u0438\u0439 \u00ab"+str(saved.get("name",""))+"\u00bb?"
            if is_current and self.dirty:
                message+="\n\u041d\u0435\u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d\u043d\u044b\u0435 \u0438\u0437\u043c\u0435\u043d\u0435\u043d\u0438\u044f \u0432 \u0442\u0435\u043a\u0443\u0449\u0435\u043c \u0447\u0435\u0440\u043d\u043e\u0432\u0438\u043a\u0435 \u0431\u0443\u0434\u0443\u0442 \u043f\u043e\u0442\u0435\u0440\u044f\u043d\u044b."
            if QMessageBox.question(self,"\u0423\u0434\u0430\u043b\u0435\u043d\u0438\u0435 \u0441\u0446\u0435\u043d\u0430\u0440\u0438\u044f",message,
                    QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
            if not workflows.delete_for_editor(id,expected_token=token):
                self.refresh_saved();self.status.setText("\u0421\u0446\u0435\u043d\u0430\u0440\u0438\u0439 \u043d\u0435 \u043d\u0430\u0439\u0434\u0435\u043d.");return
            # The checkpoint storage is a singleton. An orphaned ID cannot
            # resume; don't clear a potentially unrelated concurrent checkpoint.
            if is_current:self.load_draft(GraphDraft())
            self.refresh_saved()
            self.status.setText("\u0421\u0446\u0435\u043d\u0430\u0440\u0438\u0439 \u0443\u0434\u0430\u043b\u0451\u043d.")
        except (ValueError,OSError) as e:self.status.setText(str(e))

    def load_draft(self,draft):
        self.history.clear();self._params_before=None;self._params_first=False;self._drag_active=False;self._drag_before=None
        self.building=True;self.draft=draft;m=draft.model
        stored=self._saved_rows.get(m.get("id"))
        self._origin_token=(self._saved_tokens.get(m["id"]) if stored==m else
                           "" if stored is not None else None)
        self.name.setText(m["name"]);self.triggers.setText(", ".join(m["triggers"]));self.enabled.setChecked(m["enabled"]);self.continue_error.setChecked(m.get("continue_after_error",False))
        self.selected=None;self._show_selected_params(None);self.params_dirty=False;self.redraw();self.dirty=False;self.building=False;self.view.request_fit(opening=True)
        self.resume_mode=False
        self.resume_state=workflows.load_run_checkpoint(m) if m.get("id") in self._saved_ids else None
        self._sync_toolbar()

    def _describe_selection(self,node):
        self.selection_caption.setTextFormat(Qt.TextFormat.PlainText)
        title=self._node_label(node["id"]) if node else ""
        self.selection_caption.setToolTip(title)
        short=self.selection_caption.fontMetrics().elidedText(title,Qt.TextElideMode.ElideRight,205)
        self.selection_caption.setText("Параметры · "+short if title else "Параметры блока")

    def redraw(self):
        self.cancel_port_link(quiet=True)
        if hasattr(self,"workspace"):self.workspace.update_node_labels()
        self.node_tags=_compact_node_tags([n["id"] for n in self.draft.model["nodes"]])
        self._describe_selection(None)
        self.building=True;self.scene.clear();self.cards={};self.lines=[];self.source.clear();self.target.clear();self.node_picker.clear()
        self.cards["trigger"]=Card(self,"trigger","Триггер","Начало",20,90);self.scene.addItem(self.cards["trigger"]);self.source.addItem("Триггер","trigger")
        for n in self.draft.model["nodes"]:
            card=Card(self,n["id"],n["title"],n["kind"],n["x"],n["y"],self.node_tags[n["id"]]);self.cards[n["id"]]=card;self.scene.addItem(card)
            label=self._node_label(n["id"])
            self.source.addItem(label,n["id"]);self.target.addItem(label,n["id"]);self.node_picker.addItem(label,n["id"])
        self.draw_edges();self.building=False
    def change_group(self,ungroup=False):
        if self._running() or self.building or self._drag_active:return
        if self.params_dirty:
            self.status.setText("Сначала примените или отмените изменения параметров.");return
        ids=self._selected_card_ids()
        can_group,can_ungroup=self._group_availability(ids)
        if not (can_ungroup if ungroup else can_group):
            self.status.setText("Выберите блоки одной группы." if ungroup else
                "Выберите два или более свободных блока, без триггера. Лимит — 50 групп.")
            return
        model=self.draft.model;old=model.get("groups",[])
        touched=[g for g in old if ids.intersection(g["node_ids"])]
        if ungroup:
            updated=[g for g in old if g is not touched[0]]
        else:
            names={g.get("name") for g in old}
            title=next(f"Группа {k}" for k in range(1,52) if f"Группа {k}" not in names)
            used={g.get("id") for g in old}
            for _ in range(16):
                gid=uuid.uuid4().hex
                if gid not in used:break
            else:self.status.setText("Не удалось создать уникальную группу.");return
            updated=old+[dict(id=gid,name=title,color="#3985dc",
                node_ids=[n["id"] for n in model["nodes"] if n["id"] in ids])]
        before=self._capture_graph()
        if before is None:self.status.setText("Недостаточно места в истории для группы.");return
        model["groups"]=updated;after=self._capture_graph()
        if after is None:
            model["groups"]=old;self.status.setText("Недостаточно места в истории для группы.");return
        self.history.record(before,after)
        self.cancel_port_link(quiet=True)
        self._draw_groups();self.mark_dirty()
        if hasattr(self,"workspace"):self.workspace.sync_graph()
        self.status.setText("Группа расформирована." if ungroup else "Визуальная группа создана.")

    def _group_selection_members(self,ids):
        # Called only for an eligible subset. Legacy group IDs can repeat;
        # resolve exact membership instead of matching ID or canvas bounds.
        matches=[g for g in self.draft.model.get("groups",[]) if ids.intersection(g["node_ids"])]
        if len(matches)!=1:return set()
        members=set(matches[0]["node_ids"])
        return members if (len(members)>=2 and "trigger" not in members and
                           ids.issubset(members) and members.issubset(self.cards)) else set()

    def select_group(self):
        ids=self._selected_card_ids()
        if not self._group_availability(ids)[1]:return
        members=self._group_selection_members(ids)
        if not members or ids==members:return
        # Selection alone is never a draft mutation. Keep the active member,
        # suppress per-card selection signals, then sync the same inspector.
        self.building=True
        try:
            for identifier in members-ids:self.cards[identifier].setSelected(True)
        finally:self.building=False
        self.select()
        self._sync_toolbar()
        self.status.setText("Выбрана вся группа. Можно переместить её за любой выбранный блок.")

    def rename_group(self):
        if self._running() or self.building or self._drag_active or self.params_dirty:return
        ids=self._selected_card_ids()
        if not self._group_availability(ids)[1]:return
        model=self.draft.model
        groups=model.get("groups",[])
        # Resolve by membership: valid legacy documents may share group IDs.
        index=next(i for i,g in enumerate(groups) if ids.intersection(g["node_ids"]))
        old_group=groups[index];old_name=old_group.get("name","")
        before=self._capture_graph()
        if before is None:
            self.status.setText("Недостаточно места в истории для группы.");return
        origin=self._origin_token
        dialog=QInputDialog(self)
        dialog.setWindowTitle("Название группы")
        dialog.setLabelText("Название (до 60 символов):")
        dialog.setInputMode(QInputDialog.InputMode.TextInput)
        dialog.setTextValue(old_name)
        dialog.setOkButtonText("Переименовать");dialog.setCancelButtonText("Отмена")
        line=dialog.findChild(QLineEdit)
        if line is not None:line.setMaxLength(60);line.selectAll()
        dialog.setMinimumWidth(280)
        try:
            if not dialog.exec():return
            name=dialog.textValue().strip()
        finally:dialog.deleteLater()
        if not name or len(name)>60:
            self.status.setText("Введите название группы от 1 до 60 символов.");return
        if (self._running() or self.building or self._drag_active or self.params_dirty or
                self._origin_token!=origin or self.draft.model is not model or
                model.get("groups") is not groups or index>=len(groups) or groups[index] is not old_group or
                self._selected_card_ids()!=ids or not self._group_availability(ids)[1] or
                self._capture_graph()!=before):
            self.status.setText("Группа изменилась. Выберите её снова.");return
        if name==old_name:return
        updated=list(groups);updated[index]=dict(old_group,name=name)
        model["groups"]=updated;after=self._capture_graph()
        if after is None:
            model["groups"]=groups;self.status.setText("Недостаточно места в истории для группы.");return
        self.history.record(before,after)
        self._draw_groups();self.mark_dirty()
        if hasattr(self,"workspace"):self.workspace.sync_graph()
        self.status.setText("Название группы изменено.")

    def _draw_groups(self):
        old=self._group_frames;active={};codes={}
        for index,group in enumerate(self.draft.model.get("groups",[]),1):
            members=[self.cards[i] for i in group["node_ids"] if i in self.cards and i!="trigger"]
            if len(members)<2:continue
            code=f"Г{index}";codes.update({card.node_id:code for card in members})
            bounds=members[0].sceneBoundingRect()
            for card in members[1:]:bounds=bounds.united(card.sceneBoundingRect())
            bounds=bounds.adjusted(-8,-27,8,8)
            color=QColor(group.get("color","#3985dc"))
            accent=_glass("graph_secondary")
            if color.isValid() and color.alpha()>=80:accent=_blend(accent,color,.23)
            accent.setAlpha(185)
            gid=group["id"]
            # Older valid Classic documents can contain duplicate group IDs;
            # keep each visual frame distinct without rewriting that metadata.
            key=gid if gid not in active else (gid,index)
            frame=old.get(key)
            if frame is None or not isValid(frame) or frame.scene() is not self.scene:
                frame=QGraphicsPathItem();frame.setZValue(-3)
                frame.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                label=QGraphicsTextItem(frame);frame.caption=label
                label.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                label.document().setDocumentMargin(0)
                font=label.font();font.setPixelSize(13);label.setFont(font)
                self.scene.addItem(frame)
            path=QPainterPath();path.addRoundedRect(bounds,12,12)
            if frame.path()!=path:frame.setPath(path)
            pen=QPen(accent,1.5)
            if frame.pen()!=pen:frame.setPen(pen)
            if hasattr(self,"workspace"):
                frame.setBrush(QBrush(QColor(self.workspace.colors["group_fill"])))
            label=frame.caption;tone=_glass("muted")
            if label.defaultTextColor()!=tone:label.setDefaultTextColor(tone)
            title=" ".join(group.get("name","").split()) or "Группа"
            caption=QFontMetrics(label.font()).elidedText(code+" · "+title,Qt.TextElideMode.ElideRight,int(bounds.width()-24))
            if label.toPlainText()!=caption:label.setPlainText(caption)
            label.setPos(bounds.left()+12,bounds.top()+4)
            active[key]=frame
        for gid,item in old.items():
            if gid not in active and isValid(item) and item.scene() is self.scene:self.scene.removeItem(item)
        if codes!=self._group_codes:
            changed={i for i in set(codes)|set(self._group_codes) if codes.get(i)!=self._group_codes.get(i)}
            self._group_codes=codes
            for i in changed:
                if i in self.cards:self.cards[i].update()
        self._group_frames=active

    def draw_edges(self):
        self._draw_groups()
        for line in self.lines:self.scene.removeItem(line)
        self.lines=[]
        for e in self.draft.model["edges"]:
            a=self.cards.get(e["from"]);b=self.cards.get(e["to"])
            if not a or not b:continue
            p=a.sceneBoundingRect().center()+QPointF(105,0);q=b.sceneBoundingRect().center()-QPointF(105,0)
            # The arrow stops outside the input ring, including on reverse links.
            path=QPainterPath(p)
            end=q-QPointF(7,0)
            gap=end.x()-p.x()
            # A short positive gap is still a forward link. Its control
            # points must stay inside the gap; otherwise adjacent blocks
            # get an unnecessary reverse-lane loop above the cards.
            if gap<=0:
                lane=(p.y()+q.y())/2 if abs(p.y()-q.y())>=112 else min(p.y(),q.y())-64
                path.cubicTo(p.x()+54,p.y(),p.x()+54,lane,p.x(),lane)
                path.lineTo(end.x(),lane)
                path.cubicTo(end.x()-54,lane,end.x()-54,end.y(),end.x(),end.y())
            else:
                reach=gap*.45
                path.cubicTo(p.x()+reach,p.y(),end.x()-reach,end.y(),end.x(),end.y())
                if hasattr(self,"workspace"):
                    path=self.workspace.clear_edge_path(path,a,b,p,end)
            path.moveTo(end-QPointF(9,5));path.lineTo(end);path.lineTo(end-QPointF(9,-5))
            stroke=QColor(self.workspace.colors["line"]) if hasattr(self,"workspace") else _glass("graph_primary")
            line=QGraphicsPathItem(path);line.setPen(QPen(stroke,2));line.setZValue(-1);self.scene.addItem(line);self.lines.append(line)
        self.graph_summary.setText(f"Блоки  {len(self.cards)-1}    ·    Связи  {len(self.lines)}")
        if hasattr(self,"workspace"):self.workspace.sync_graph()
    def move_card(self,id,pos):
        if self.building or self._running():return
        n=self.draft.node(id)
        if n:
            if n["x"]==pos.x() and n["y"]==pos.y():return
            before=None if self._drag_active else self._capture_graph()
            n["x"]=pos.x();n["y"]=pos.y();self.mark_dirty();self.draw_edges()
            if not self._drag_active:self._record_graph_change(before)
    def _show_selected_params(self,node):
        self.parameter_editor.bind(node)

    def params_changed(self):
        if not self.building and not self._running() and self.draft.node(self.selected):
            if not self.params_dirty:
                self._params_before=self._capture_graph(committed_params=True)
            self.history.clear_redo()
            self.params_dirty=True;self._params_first=True;self.mark_dirty()
    def commit_params(self):
        if not self.params_dirty:return
        n=self.draft.node(self.selected)
        if not n:return
        p=self.parameter_editor.values(n['kind'])
        before=self._params_before or self._capture_graph(committed_params=True)
        n["params"]=p;self.params_dirty=False;self._params_first=False;self._params_before=None;self.mark_dirty()
        self._record_graph_change(before)
    def select(self):
        if self.building:return
        try:items=self.scene.selectedItems()
        except RuntimeError:return  # Qt may emit selectionChanged while destroying the scene.
        card=next((x for x in items if isinstance(x,Card)),None)
        ids={x.node_id for x in items if isinstance(x,Card)}
        new=self.selected if self.selected in ids else (card.node_id if card else None)
        if new==self.selected:
            self._sync_toolbar();return
        try:self.commit_params()
        except ValueError as e:
            self.status.setText("Исправьте параметры выбранного блока: "+str(e))
            self.building=True
            self.scene.clearSelection()
            if self.selected in self.cards:self.cards[self.selected].setSelected(True)
            self.building=False;self._sync_toolbar()
            return
        self.selected=new;n=self.draft.node(new)
        self._describe_selection(n)
        self.building=True;self._show_selected_params(n)
        self.params_dirty=False;self._params_first=False;self._params_before=None;self.building=False;self._sync_toolbar()
    def add(self):
        if self._running():return
        try:
            self.commit_params()
            before=self._capture_graph()
            n=self.draft.add(self.library.currentData());self.mark_dirty();self.redraw();self.cards[n["id"]].setSelected(True);self.view.request_fit();self.status.setText("Добавлен блок.")
            self._record_graph_change(before)
        except (KeyError,ValueError) as e:self.status.setText(str(e))
    def duplicate(self):
        if self._running():return
        if len(self._selected_card_ids())>1:
            self.status.setText("Для этой операции выберите один блок.");return
        if self.draft.node(self.selected) is None:return
        try:
            self.commit_params();before=self._capture_graph()
            n=self.draft.duplicate(self.selected);self.mark_dirty();self.redraw()
            self.cards[n["id"]].setSelected(True);self.view.request_fit()
            self.status.setText("Блок скопирован. Соедините копию с нужной цепочкой.")
            self._record_graph_change(before)
        except (ValueError,KeyError) as e:self.status.setText(str(e))
    def connect_nodes(self):
        if self._running():return
        self.cancel_port_link(quiet=True)
        return self._connect_pair(self.source.currentData(),self.target.currentData())

    def _connect_pair(self,source,target):
        if self._running():return False
        try:
            # Check graph first: an invalid direct link never commits pending
            # inspector parameters or creates an undo entry.
            self.draft._check_connection(source,target)
            self.commit_params();before=self._capture_graph()
            self.draft.connect(source,target);self.draw_edges();self.mark_dirty();self.status.setText("Связь создана.")
            self._record_graph_change(before);return True
        except ValueError as e:self.status.setText(str(e));return False
    def disconnect(self):
        if self._running():return
        self.cancel_port_link(quiet=True)
        try:
            self.commit_params();before=self._capture_graph()
            if self.draft.disconnect(self.source.currentData(),self.target.currentData()):
                self.draw_edges();self.mark_dirty();self.status.setText("Связь удалена.")
                self._record_graph_change(before)
            else:self.status.setText("Выбранной связи нет.")
        except ValueError as e:self.status.setText(str(e))
    def apply_params(self):
        if self._running():return
        if len(self._selected_card_ids())>1:
            self.status.setText("Для параметров выберите один блок.");return
        n=self.draft.node(self.selected)
        if not n:return
        try:
            self.commit_params();self.status.setText("Параметры приняты в черновик.")
        except ValueError as e:self.status.setText(str(e))
    def remove(self):
        if self._running():return
        if len(self._selected_card_ids())>1:
            self.status.setText("Для этой операции выберите один блок.");return
        if not self.selected or self.selected=="trigger":return
        before=self._capture_graph()
        self.draft.remove(self.selected);self.selected=None;self.params_dirty=False;self._params_first=False;self._params_before=None;self._show_selected_params(None);self.redraw();self.mark_dirty()
        self._record_graph_change(before)
    def collect(self):
        self.commit_params()
        m=self.draft.model;m["name"]=self.name.text().strip()[:100];m["triggers"]=[p.strip() for p in self.triggers.text().split(",") if p.strip()][:20]
        m["enabled"]=self.enabled.isChecked();m["continue_after_error"]=self.continue_error.isChecked();m["updated_at"]=int(time.time())
        if not m["name"] or not m["triggers"]:raise ValueError("Укажите название и фразы-триггеры")
        workflows.validate_graph(m)
        custom,builtin=workflows.trigger_conflicts(m["triggers"],m["id"])
        if custom:raise ValueError("Конфликт пользовательских фраз: "+", ".join(custom))
        if builtin and QMessageBox.question(self,"Возможный конфликт","Фразы совпадают со встроенными командами. Продолжить?\n"+", ".join(builtin))!=QMessageBox.StandardButton.Yes:
            raise ValueError("Операция отменена")
        return copy.deepcopy(m)
    def save(self):
        if self._running():return
        self.cancel_port_link(quiet=True)
        try:
            saved=workflows.save_for_editor(self.collect(),expected_token=self._origin_token)
            self.refresh_saved(saved["id"]);self.load_draft(GraphDraft(saved))
            self.status.setText("\u0421\u0446\u0435\u043d\u0430\u0440\u0438\u0439 \u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d.")
        except (ValueError,OSError) as e:self.status.setText(str(e))

    def stop_test(self):
        event=self.stop_event
        if event is not None:
            event.set();self._sync_toolbar()
            self.status.setText("\u0417\u0430\u043f\u0440\u043e\u0448\u0435\u043d\u0430 \u043e\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0430 \u044d\u0442\u043e\u0433\u043e \u0442\u0435\u0441\u0442\u0430.")

    def set_resume_state(self,state):
        # Main posts completion checkpoint before clearing the owned token.
        if not isValid(self):return
        self._run_reported=True
        self.resume_state=copy.deepcopy(state) if state else None
        self._sync_toolbar()

    def _on_run_status(self,generation,node_id,state):
        if generation!=self._run_generation or not self._running() or not isValid(self):return
        self._run_reported=True
        self.set_status(node_id,state)
        node=self.draft.node(node_id)
        labels={"running":"\u0412 \u0440\u0430\u0431\u043e\u0442\u0435","ok":"\u0413\u043e\u0442\u043e\u0432\u043e","failed":"\u041e\u0448\u0438\u0431\u043a\u0430"}
        if node:self.status.setText(str(node["title"])+": "+labels.get(str(state),str(state)))

    def run(self,resume=False):
        if self._running():return
        self.cancel_port_link(quiet=True)
        try:
            if not self.on_run:raise ValueError("\u041e\u0431\u0440\u0430\u0431\u043e\u0442\u0447\u0438\u043a \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u0435\u043d.")
            if resume and (self.dirty or self.draft.model.get("id") not in self._saved_ids):
                raise ValueError("\u0421\u043d\u0430\u0447\u0430\u043b\u0430 \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u0435 \u0441\u0446\u0435\u043d\u0430\u0440\u0438\u0439.")
            confirmed_draft=self.draft;confirmed_generation=self._run_generation
            def form_snapshot():
                return (self.name.text(),self.triggers.text(),self.enabled.isChecked(),
                        self.continue_error.isChecked(),self.params_dirty,self.dirty)
            original_metadata=form_snapshot()[:4]
            m=self.collect()
            confirmed_form=form_snapshot()
            if confirmed_form[:4]!=original_metadata:return
            def same_confirmed_editor():
                return (self.draft is confirmed_draft and self._run_generation==confirmed_generation
                        and not self._running() and self.draft.model==m and form_snapshot()==confirmed_form)
            if not same_confirmed_editor():return
            checkpoint=workflows.load_run_checkpoint(m) if resume else None
            if resume and checkpoint and not workflows.resume_checkpoint_matches(m,checkpoint):
                checkpoint=None
            if not same_confirmed_editor():return
            if resume and not checkpoint:
                self.resume_state=None;self._sync_toolbar()
                raise ValueError("\u041d\u0435\u0442 \u043f\u043e\u0434\u0445\u043e\u0434\u044f\u0449\u0435\u0439 \u0442\u043e\u0447\u043a\u0438 \u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0438\u044f.")
            prompt=("\u041f\u0440\u043e\u0434\u043e\u043b\u0436\u0438\u0442\u044c \u0440\u0435\u0430\u043b\u044c\u043d\u044b\u0435 \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u044f \u0441 \u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d\u043d\u043e\u0433\u043e \u0448\u0430\u0433\u0430?"
                    if resume else "\u0412\u044b\u043f\u043e\u043b\u043d\u0438\u0442\u044c \u0440\u0435\u0430\u043b\u044c\u043d\u044b\u0435 \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u044f \u0441\u0446\u0435\u043d\u0430\u0440\u0438\u044f?")
            if QMessageBox.question(self,"\u0422\u0435\u0441\u0442 \u0441\u0446\u0435\u043d\u0430\u0440\u0438\u044f",prompt,
                    QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
            # A nested modal event loop may replace the editor or alter its draft.
            # Do not update the new editor or run the old confirmed graph.
            if not same_confirmed_editor():return
            checkpoint_current=not resume or workflows.resume_checkpoint_matches(m,checkpoint)
            if not same_confirmed_editor():return
            if not checkpoint_current:
                self.resume_state=None;self._sync_toolbar()
                raise ValueError("\u0422\u043e\u0447\u043a\u0430 \u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0438\u044f \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0430\u0441\u044c; \u043e\u0442\u043a\u0440\u043e\u0439\u0442\u0435 \u0441\u0446\u0435\u043d\u0430\u0440\u0438\u0439 \u0441\u043d\u043e\u0432\u0430.")
            self.resume_mode=bool(resume);self.resume_state=copy.deepcopy(checkpoint)
            for key in list(self.cards):self.set_status(key,"")
            if checkpoint:
                for key in checkpoint.get("completed_node_ids",[]):self.set_status(key,"ok")
                if checkpoint.get("failed_node_id"):self.set_status(checkpoint["failed_node_id"],"failed")
            self._run_generation+=1;generation=self._run_generation
            self._run_started=False;self._run_reported=False;self._launching=True;self._sync_toolbar()
            self.on_run(m,lambda nid,state:self._on_run_status(generation,nid,state),self)
            if self.draft is not confirmed_draft or self._run_generation!=generation:return
            self._launching=False
            if self.stop_event is not None:
                self.status.setText("\u0422\u0435\u0441\u0442 \u0432 \u0440\u0430\u0431\u043e\u0442\u0435.")
            elif not self._run_started:
                self.resume_mode=False
                self.resume_state=workflows.load_run_checkpoint(m)
                self.status.setText("\u0417\u0430\u043f\u0443\u0441\u043a \u043d\u0435 \u043d\u0430\u0447\u0430\u0442. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0434\u0438\u0430\u043b\u043e\u0433.")
            self._sync_toolbar()
        except (ValueError,OSError) as e:
            self._launching=False;self.resume_mode=False;self._sync_toolbar();self.status.setText(str(e))

    def set_status(self,node_id,state):
        card=self.cards.get(node_id)
        if card:
            card.last_state=state
            card.setBrush(QBrush(_tone({"running":"#224551","ok":"#234438","failed":"#4c2d36"}.get(str(state),"#0b1b2b" if node_id=="trigger" else "#142636"))))
            card.setPen(QPen(_tone({"running":"#55dbe9","ok":"#66e5bc","failed":"#d98c97"}.get(str(state),"#788efc" if node_id=="trigger" else "#37596d")),1.4));card.update()

    def recolor(self):
        if hasattr(self,"workspace"):self.workspace.refresh_style()
        self.scene.setBackgroundBrush(QBrush(_glass("card_bottom")))
        for key,card in self.cards.items():
            self.set_status(key,getattr(card,"last_state",""))
        self.draw_edges()
        self.scene.update()

class WorkflowNotice(QLabel):
    on_message=None

    def setText(self,text):
        super().setText(text)
        if self.on_message is not None:self.on_message(text)

def _tone(value):
    from .qt_colors import color
    return QColor(color(value))


def _glass(role):
    from .qt_colors import glass_role
    return QColor(glass_role(role))


def _blend(a,b,t):
    return QColor(*(round(x+(y-x)*t) for x,y in zip(a.getRgb()[:3],b.getRgb()[:3])))
