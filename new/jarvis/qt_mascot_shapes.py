"""Original shaderless silhouettes painted into CharacterCoreRenderer's bounded cache."""
from PySide6.QtCore import QPointF,QRectF,Qt
from PySide6.QtGui import QColor,QImage,QLinearGradient,QRadialGradient,QPainter,QBrush,QPainterPath,QPen
from .appearance_choices import normalize_mascot

# Each shape lives inside the neutral disc envelope; all use common animated eyes.
# White cloud is intentionally theme-independent like the selected reference.
_PALETTES={
    "cloud":("#ffffff","#f3f5ff","#c5cce7"),
    "hexagon":("#a8f9ff","#46bde1","#377cbf"),
    "triangle":("#fff2a1","#f4cb42","#d29628"),
    "frog":("#d9ff92","#94d94b","#53a73b"),
    "heart":("#f6a9ff","#d85bdb","#9835b9"),
}

def _path(kind):
    p=QPainterPath()
    if kind=="cloud":
        # Fused asymmetrical lobes, gently rounded shoulders and small lower lobes.
        p.moveTo(-.94,-.12)
        p.cubicTo(-1.02,-.47,-.82,-.69,-.60,-.70)
        p.cubicTo(-.52,-1.02,-.13,-1.08,.10,-.82)
        p.cubicTo(.39,-.98,.76,-.78,.75,-.47)
        p.cubicTo(1.03,-.34,1.05,.04,.87,.26)
        p.cubicTo(.91,.58,.57,.82,.32,.72)
        p.cubicTo(.09,1.01,-.29,.93,-.46,.73)
        p.cubicTo(-.77,.84,-.99,.59,-.88,.33)
        p.cubicTo(-1.10,.26,-1.03,-.01,-.94,-.12)
    elif kind=="hexagon":
        p.moveTo(-.31,-.92);p.quadTo(-.46,-.92,-.55,-.79)
        p.lineTo(-.94,-.14);p.quadTo(-1.01,0,-.94,.14)
        p.lineTo(-.55,.79);p.quadTo(-.46,.92,-.31,.92)
        p.lineTo(.31,.92);p.quadTo(.46,.92,.55,.79)
        p.lineTo(.94,.14);p.quadTo(1.01,0,.94,-.14)
        p.lineTo(.55,-.79);p.quadTo(.46,-.92,.31,-.92)
        p.lineTo(-.31,-.92)
    elif kind=="triangle":
        p.moveTo(-.13,-.86);p.quadTo(0,-1.04,.13,-.86)
        p.lineTo(.91,.55);p.quadTo(1.02,.79,.76,.83)
        p.lineTo(-.76,.83);p.quadTo(-1.02,.79,-.91,.55)
        p.lineTo(-.13,-.86)
    elif kind=="frog":
        p.moveTo(-.89,.07);p.cubicTo(-.93,-.19,-.66,-.47,-.59,-.49)
        p.cubicTo(-.67,-.92,-.18,-1.05,-.07,-.61)
        p.quadTo(0,-.66,.07,-.61)
        p.cubicTo(.18,-1.05,.67,-.92,.59,-.49)
        p.cubicTo(.66,-.47,.93,-.19,.89,.07)
        p.cubicTo(1,.47,.67,.84,0,.84)
        p.cubicTo(-.67,.84,-1,.47,-.89,.07)
    elif kind=="heart":
        p.moveTo(0,-.51);p.cubicTo(-.34,-1.04,-.97,-.78,-.97,-.26)
        p.cubicTo(-.97,.19,-.49,.79,0,.95)
        p.cubicTo(.49,.79,.97,.19,.97,-.26)
        p.cubicTo(.97,-.78,.34,-1.04,0,-.51)
    else:p.addEllipse(QRectF(-1,-1,2,2))
    p.closeSubpath();return p

def eye_layout(kind):
    # Center, nominal half-spacing; expression and gaze transformed by renderer.
    return {"cloud":(-.105,.20),"triangle":(.12,.20),"frog":(-.45,.40),
            "heart":(-.06,.20),"hexagon":(.015,.20)}.get(kind,(.015,.20))

def make_shape_image(kind,pixels):
    kind=normalize_mascot(kind)
    if kind not in _PALETTES:raise ValueError("alternate mascot")
    n=max(64,min(768,int(pixels)))
    image=QImage(n,n,QImage.Format.Format_ARGB32_Premultiplied);image.fill(Qt.GlobalColor.transparent)
    p=QPainter(image)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing,True)
        p.translate(n/2,n/2);radius=(n-4)/(2*1.24);p.scale(radius,radius)
        shape=_path(kind);top,mid,end=_PALETTES[kind]
        # Cached silhouette-specific halo: soft low-alpha contours, no blur
        # filters or work during animation. Bounds stay inside existing 1.24
        # image envelope, and the untouched body/eyes remain in front.
        tint=QColor("#dce4ff" if kind=="cloud" else top)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for width,alpha in ((.30,4),(.25,5),(.20,7),(.15,10),(.10,13),(.055,18)):
            tone=QColor(tint);tone.setAlpha(alpha)
            pen=QPen(tone,width,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen);p.drawPath(shape)
        # Echoes are the same silhouette at small opposing offsets. Their
        # transparent fills create a glass silhouette rather than a ring.
        p.setPen(Qt.PenStyle.NoPen)
        for dx,dy,scale,alpha in ((-.080,-.075,1.06,49),(.062,.071,1.07,32)):
            p.save()
            try:
                p.translate(dx,dy);p.scale(scale,scale)
                tone=QColor(tint);tone.setAlpha(alpha)
                p.setBrush(tone);p.drawPath(shape)
            finally:p.restore()
        grad=QLinearGradient(-.60,-1.,.72,.98)
        grad.setColorAt(0,QColor(top));grad.setColorAt(.49,QColor(mid));grad.setColorAt(1,QColor(end))
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QBrush(grad));p.drawPath(shape)
        # Soft inner sheen, no outline/texture/extra animation.
        shine=QRadialGradient(QPointF(-.38,-.53),1.32)
        for x,a in ((0,148 if kind=="cloud" else 98),(.4,70),(.76,12),(1,0)):
            color=QColor("#ffffff");color.setAlpha(a);shine.setColorAt(x,color)
        p.setBrush(QBrush(shine));p.drawPath(shape)
    finally:p.end()
    return image
