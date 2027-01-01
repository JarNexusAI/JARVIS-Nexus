"""NEXUS colour roles shared by widgets, Quick and graphics scenes."""
import re
from html import escape
from PySide6.QtGui import QColor, QPalette, QImage, QPainter, QPainterPath, QPen
from PySide6.QtCore import QTemporaryDir, Qt, QPointF, QDir, QRectF
from . import theme

# Three dark reference appearances: deep-blue NEXUS, violet/cyan dark, silver-lavender accent.
# The nine original theme IDs keep their own existing theme.py palettes.
B = {
    "b_dark": ("#080910","#171c31","#252d46","#4f5878","#f3f6ff","#b9c3dd","#a0b2ff","#72dfff","#72e6c4","#ff9dae"),
    "b_light": ("#f2f2f7","#ffffff","#e5e5ea","#8f91a1","#111113","#555563","#0066d8","#006396","#006a50","#ab1832"),
    "nexus": ("#020f34","#0e2455","#193779","#5576ab","#f3f7ff","#bfceee","#6edaff","#8da7ff","#6ce9d1","#ff9cb4"),
}
REFERENCE = {
    "b_dark": {"radial_a":"#39355e","radial_b":"#224059","shine":"#a0b2ff"},
    "b_light": {"radial_a":"#e2dcfc","radial_b":"#d7e9ff","shine":"#ffffff"},
    "nexus": {"radial_a":"#183bac","radial_b":"#006baf","shine":"#6edaff"},
}
# The classic fallback theme inventory remains intact; the modern Qt
# appearance projects its one previously bright palette into dark ice glass.
# No theme key or stored preference is renamed.
DARK_ACCENTS = {
    "ice": ("#07131d","#122335","#20394c","#547a9b","#eff8ff","#b6ccdf","#72c4fc","#7299e1","#6ad9bb","#ffa1b3"),
}
_active_key="nexus"
GROUPS = (
    '081521 0a1724','0b1b2b 0b1521 0e1b29 0e1d2a 102333',
    '142636 142b3c 183348 153042 122b3b 133143 1b4053 204357 224551 234438 4c2d36 28202d',
    '37596d 315363 263e50 2b4558 243a4c 152e42 684954',
    'ecf5fa','9bb2c5 587488 7da3b9 527586 294458',
    '55dbe9 a5faff 5488a1','788efc','66e5bc','f5acb5 d98c97')
mapping = {}
_glass = {}
_chevron_dir = None
_chevron_paths = {}
_premium_cache = {}
_frost_bounds = []

def color(value):
    return mapping.get(value,value)


def _rgb(c):
    q=QColor(c)
    return q.red(),q.green(),q.blue()


def _mix(a,b,t):
    return QColor(*[round(x+(y-x)*t) for x,y in zip(_rgb(a),_rgb(b))]).name()


def _luminance(c):
    def linear(x):
        x=x/255.
        return x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4
    return sum(v*linear(x) for x,v in zip(_rgb(c),(.2126,.7152,.0722)))


def contrast(a,b):
    v=sorted((_luminance(a),_luminance(b)))
    return (v[1]+.05)/(v[0]+.05)


def _readable(candidate,backgrounds,target=4.5):
    if min(contrast(candidate,b) for b in backgrounds)>=target:
        return candidate
    best=max(("#10101a","#ffffff","#000000"),key=lambda c:min(contrast(c,b) for b in backgrounds))
    for step in range(1,21):
        c=_mix(candidate,best,step/20.)
        if min(contrast(c,b) for b in backgrounds)>=target:
            return c
    return best


def _gradient(top,bottom):
    return 'qlineargradient(x1:0,y1:0,x2:0.55,y2:1,stop:0 %s,stop:.22 %s,stop:.60 %s,stop:1 %s)'%(
        top,_mix(top,bottom,.25),_mix(top,bottom,.65),bottom)


def _compute_glass():
    bg=color("#081521");card=color("#0b1b2b");raised=color("#142636")
    edge=color("#37596d");ink=color("#ecf5fa");muted=color("#9bb2c5")
    accent=color("#55dbe9");alt=color("#788efc")
    light=_luminance(bg)>.46
    # Blended colour stops imitate tinted frosted glass; opaque text and
    # static gradients avoid blur/transparency compositor cost.
    card_top=_mix(_mix(card,accent,.075),"#ffffff",.06 if light else .035)
    card_bottom=_mix(card,bg,.22)
    raised_top=_mix(_mix(card,accent,.10),"#ffffff",.10 if light else .055)
    raised_bottom=_mix(card,raised,.43)
    ref=REFERENCE.get(_active_key)
    radial_a=ref["radial_a"] if ref else _mix(bg,accent,.27)
    radial_b=ref["radial_b"] if ref else _mix(bg,alt,.22)
    shine=ref["shine"] if ref else accent
    if ref:
        # Reference glass surfaces feel thicker: atmospheric ambient tint at
        # their top and a soft specular highlight, with a quieter lower edge.
        card_top=_mix(_mix(card,radial_a,.28),"#ffffff",.15 if light else .075)
        card_bottom=_mix(card,bg,.24 if light else .14)
        raised_top=_mix(_mix(card,radial_b,.30),"#ffffff",.14 if light else .105)
        raised_bottom=_mix(card,raised,.52 if light else .40)
    field=_mix(card,bg,.38)
    button_top=_mix(raised_top,accent,.04)
    button_bottom=raised_bottom
    hover_top=_mix(button_top,accent,.12)
    hover_bottom=_mix(button_bottom,accent,.09)
    pressed=_mix(button_bottom,accent,.20)
    selected_top=_mix(card_top,accent,.15)
    selected_bottom=_mix(raised_bottom,accent,.12)
    border=_mix(edge,accent,.12)
    highlight=_mix(border,"#ffffff",.32 if light else .16)
    if ref:
        border=_mix(card, "#ffffff",.60 if light else .22)
        # Milky light glass edge is slightly lavender instead of pure white;
        # dark/blue edge has the reference white 22% treatment.
        if light:border=_mix(edge,"#ffffff",.42)
        highlight=_mix(border,"#ffffff",.50 if light else .35)
    button_border=_readable(border,[button_top,button_bottom],2.2)
    nav_ink=_readable(ink,[selected_top,selected_bottom])
    normal=_readable(ink,[card_top,card_bottom,raised_top,raised_bottom,button_top,button_bottom,hover_top,hover_bottom,pressed,field])
    sub=_readable(muted,[card_top,card_bottom,raised_top,raised_bottom,field])
    disabled=_readable(_mix(sub,card_bottom,.25),[raised_top,raised_bottom],3.)
    accent_ink=_readable(accent,[card_top,card_bottom,raised_top,raised_bottom],4.5)
    primary_top=_mix(accent,"#ffffff",.08 if light else .12)
    primary_bottom=_mix(accent,alt,.12)
    primary_ink=_readable(ink,[primary_top,primary_bottom])
    # If endpoint contrast is difficult (e.g. an accent near mid-grey),
    # nudge both stops away from the chosen foreground rather than silently
    # sacrificing legibility.
    if min(contrast(primary_ink,v) for v in (primary_top,primary_bottom))<4.5:
        goal="#ffffff" if _luminance(primary_ink)<.5 else "#000000"
        for i in range(1,9):
            primary_top=_mix(primary_top,goal,.08)
            primary_bottom=_mix(primary_bottom,goal,.08)
            if min(contrast(primary_ink,v) for v in (primary_top,primary_bottom))>=4.5:break
    user_top=_mix(card_top,accent,.21)
    user_bottom=_mix(raised_bottom,accent,.15)
    assistant_top=_mix(card_top,raised_top,.25)
    assistant_bottom=_mix(card_bottom,raised_bottom,.20)
    user_ink=_readable(ink,[user_top,user_bottom])
    assistant_ink=_readable(ink,[assistant_top,assistant_bottom])
    # Status/error ink must remain readable on interactive gradient states,
    # not only static card backgrounds. Focus outlines use the worst actual
    # enabled control/navigation background, including the selected tint.
    error_surfaces=[card_top,card_bottom,raised_top,raised_bottom,
                    button_top,button_bottom,hover_top,hover_bottom,pressed]
    red=_readable(color("#f5acb5"),error_surfaces)
    for _ in range(3):
        red=_readable(red,error_surfaces+[_mix(card_top,red,.09),_mix(card_bottom,red,.04)])
    focus=_readable(accent,[field,button_top,button_bottom,hover_top,hover_bottom,
                            pressed,selected_top,selected_bottom,
                            card_top,card_bottom,_mix(card_top,red,.09),_mix(card_bottom,red,.04)],3.)
    return dict(bg=bg,card=card,card_top=card_top,card_bottom=card_bottom,
        raised=raised,raised_top=raised_top,raised_bottom=raised_bottom,
        field=field,edge=border,highlight=highlight,button_border=button_border,
        ink=normal,muted=sub,disabled=disabled,accent=accent_ink,focus=focus,
        green=_readable(color("#66e5bc"),[card_top,card_bottom,raised_top,raised_bottom]),
        red=red,
        button_top=button_top,button_bottom=button_bottom,hover_top=hover_top,hover_bottom=hover_bottom,pressed=pressed,
        selected_top=selected_top,selected_bottom=selected_bottom,nav_ink=nav_ink,
        primary_top=primary_top,primary_bottom=primary_bottom,primary_ink=primary_ink,
        user_top=user_top,user_bottom=user_bottom,user_ink=user_ink,
        assistant_top=assistant_top,assistant_bottom=assistant_bottom,assistant_ink=assistant_ink,
        user_label=_readable(accent,[user_top,user_bottom]),
        assistant_label=_readable(accent,[assistant_top,assistant_bottom]),
        graph_primary=_readable(accent,[raised_top,raised_bottom],3.),
        graph_secondary=_readable(alt,[raised_top,raised_bottom],3.),
        graph_success=_readable(color("#66e5bc"),[raised_top,raised_bottom],3.),
        track=_mix(raised_bottom,ink,.12),light=light,radial_a=radial_a,radial_b=radial_b,shine=shine)


def glass_role(name):
    global _glass
    if not _glass:
        _glass=_compute_glass()
    return _glass[name]


def graph_color(value):
    return glass_role({"#55dbe9":"graph_primary","#788efc":"graph_secondary","#66e5bc":"graph_success"}.get(value,"graph_primary"))


def configure(key):
    global mapping,_glass,_active_key
    _active_key=key
    if key in B:
        roles=B[key]
    elif key in DARK_ACCENTS or (key=="custom" and theme.current.get("light",False)):
        roles=DARK_ACCENTS.get(key,DARK_ACCENTS["ice"])
    else:
        c=theme.current
        roles=[theme.hexcolor(x) for x in (c["bg_top"],c["field"],c["surface"][-1],c["edge"],c["ink"],c["muted"],c["accent"],c["accent2"],c["green"],c["red"])]
        for i in (5,6,7,8,9):
            roles[i]=_readable(roles[i],[roles[1]],4.5 if i in (5,8,9) else 3.)
    mapping={"#"+v:r for group,r in zip(GROUPS,roles) for v in group.split()}
    _glass=_compute_glass()
    _premium_cache.clear()
    _frost_bounds.clear()
    _panel_surface_cache.clear()
    _utility_cache.clear()


def _combo_chevron(value,up=False):
    """Cache a tiny repo-independent Qt PNG per palette ink.

    QSS does not decode data-URI images. A lazily-created auto-removing Qt
    temp directory avoids a bundled per-theme asset dependency and generates
    the vector-derived chevron once per colour, never during widget paints.
    """
    global _chevron_dir
    color_key=QColor(value).name()
    key=(color_key,bool(up))
    if key in _chevron_paths:return _chevron_paths[key]
    if _chevron_dir is None:
        _chevron_dir=QTemporaryDir(QDir.tempPath()+"/jarvis-chevron-XXXXXX")
        _chevron_dir.setAutoRemove(True)
    if not _chevron_dir.isValid():
        return ":/qt-project.org/styles/commonstyle/images/"+("up" if up else "down")+"-16.png"
    filename=_chevron_dir.filePath(("up-" if up else "down-")+color_key.lstrip("#")+".png")
    image=QImage(24,16,QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter=QPainter(image);painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen=QPen(QColor(color_key),2.8);pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin);painter.setPen(pen)
    outer,inner=(11.5,5.0) if up else (5.0,11.5)
    path=QPainterPath(QPointF(4.5,outer));path.lineTo(12.0,inner);path.lineTo(19.5,outer)
    painter.drawPath(path);painter.end()
    if not image.save(filename,"PNG"):
        return ":/qt-project.org/styles/commonstyle/images/"+("up" if up else "down")+"-16.png"
    # Qt accepts forward slashes on Windows; quote path for QSS spaces.
    filename=QDir.fromNativeSeparators(filename)
    _chevron_paths[key]=filename
    return filename


def _checkbox_tick(value):
    """Small cached antialiased check glyph, same runtime temp cache as chevrons."""
    global _chevron_dir
    ink=QColor(value).name();key="check-"+ink
    if key in _chevron_paths:return _chevron_paths[key]
    if _chevron_dir is None:
        _chevron_dir=QTemporaryDir(QDir.tempPath()+"/jarvis-chevron-XXXXXX")
        _chevron_dir.setAutoRemove(True)
    if not _chevron_dir.isValid():
        return ":/qt-project.org/styles/commonstyle/images/standardbutton-apply-16.png"
    filename=_chevron_dir.filePath(key.lstrip("#").replace("#","")+".png")
    image=QImage(24,24,QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter=QPainter(image);painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen=QPen(QColor(ink),3.0);pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin);painter.setPen(pen)
    path=QPainterPath(QPointF(5.,12.));path.lineTo(10.,17.);path.lineTo(19.,7.)
    painter.drawPath(path);painter.end()
    if not image.save(filename,"PNG"):
        return ":/qt-project.org/styles/commonstyle/images/standardbutton-apply-16.png"
    filename=QDir.fromNativeSeparators(filename)
    _chevron_paths[key]=filename
    return filename


def _toggle_colors(checked,state):
    """Cool, theme-derived switch tones with non-text contrast headroom."""
    r=glass_role;parents=_frost_parent_extremes()
    track=_mix(r("primary_bottom"),r("card"),.14) if checked else r("field")
    if state=="hover":track=_mix(track,r("shine"),.14)
    elif state=="pressed":track=_mix(track,r("ink"),.12)
    elif state=="disabled":track=_mix(track,r("card"),.48)
    edge=_readable(_mix(r("edge"),r("shine"),.28 if state=="hover" else .10),parents,3.2)
    knob=_readable(r("primary_ink") if checked else r("muted"),[track],3.6)
    if state=="disabled":knob=_readable(r("disabled"),[track],3.2)
    return track,edge,knob


def _toggle_indicator(checked,state):
    """Static vector-derived switch asset; native QCheckBox owns interaction."""
    global _chevron_dir
    track,edge,knob=_toggle_colors(checked,state)
    key=("switch",bool(checked),track,edge,knob)
    if key in _chevron_paths:return _chevron_paths[key]
    if _chevron_dir is None:
        _chevron_dir=QTemporaryDir(QDir.tempPath()+"/jarvis-chevron-XXXXXX")
        _chevron_dir.setAutoRemove(True)
    if not _chevron_dir.isValid():return None
    filename=_chevron_dir.filePath("switch-"+("1" if checked else "0")+"-"+"-".join(c.lstrip("#") for c in (track,edge,knob))+".png")
    image=QImage(88,48,QImage.Format.Format_ARGB32_Premultiplied);image.fill(Qt.GlobalColor.transparent)
    painter=QPainter(image);painter.setRenderHint(QPainter.RenderHint.Antialiasing);painter.scale(2,2)
    painter.setPen(QPen(QColor(edge),1.4));painter.setBrush(QColor(track));painter.drawRoundedRect(QRectF(1,2,42,20),10,10)
    painter.setPen(Qt.PenStyle.NoPen);painter.setBrush(QColor(knob));painter.drawEllipse(QRectF(25 if checked else 3,4,16,16));painter.end()
    if not image.save(filename,"PNG"):return None
    filename=QDir.fromNativeSeparators(filename);_chevron_paths[key]=filename;return filename


def glass_toggle_style():
    """Only true appearance switches; multi-select checkboxes stay unchanged."""
    r=glass_role;focus=_readable(r("focus"),_frost_parent_extremes(),3.2)
    out=f"QCheckBox#glassToggle{{min-height:38px;spacing:10px;padding:2px;border:1px solid transparent;border-radius:12px;}}QCheckBox#glassToggle:focus{{border:1px solid {focus};border-radius:12px;}}"
    assets={(checked,state):_toggle_indicator(checked,state) for checked in (False,True) for state in ("normal","hover","pressed","disabled")}
    # Retain the ordinary checkbox if runtime asset creation cannot succeed.
    if not all(assets.values()):return out
    for (checked,state),path in assets.items():
        suffix=":checked" if checked else ":unchecked"
        if state!="normal":suffix+=":"+state
        out+=f'QCheckBox#glassToggle::indicator{suffix}{{width:44px;height:24px;background:transparent;border:0;border-radius:0;image:url("{path}");}}'
    return out


def _frost_parent_extremes():
    # Bound actual body and nested glass surfaces channel-wise, so every
    # semi-transparent stop preserves foreground contrast even on a wave.
    if _frost_bounds:return tuple(_frost_bounds)
    parents=list(_panel_background_envelope())
    for vessel in premium_panel_palette().values():
        # Each alpha blend lies within the channel extrema of its endpoints;
        # bounding these is conservative and avoids enumerating thousands of
        # composites during the user's theme switch.
        parents.extend(vessel["parent_colors"])
        parents.extend(col for _,col,_ in vessel["stops"])
    rgb=[_rgb(col) for col in parents]
    _frost_bounds.extend("#%02x%02x%02x"%tuple(fn(row[i] for row in rgb) for i in range(3)) for fn in (min,max))
    return tuple(_frost_bounds)


def _frost_opacity(stops,ink,minimum,parents,start=210):
    for alpha in (*range(start,255,9),255):
        values=[_mix(bg,col,alpha/255.) for bg in parents for _,col in stops]
        if min(contrast(ink,col) for col in values)>=minimum:
            return alpha,values
    return 255,[col for _,col in stops]


def _frost_gradient(stops,alpha=255,x2=1,y2=1):
    def shade(col):
        if alpha==255:return col
        rr,gg,bb=_rgb(col);return f"rgba({rr},{gg},{bb},{alpha})"
    return f"qlineargradient(x1:0,y1:0,x2:{x2},y2:{y2},"+",".join(f"stop:{pos:g} {shade(col)}" for pos,col in stops)+")"


def premium_control_palette(variant="liquid"):
    """Static lens/bevel stops, constrained to the actual foreground contrast.

    liquid: Modern Frost, shallow diagonal colour, one quiet edge.
    satin: retained comparison skin (not the default).
    No per-frame objects, blur, animation or raster effect allocation.
    """
    if variant not in ("liquid","satin"):
        raise ValueError("Unknown premium control variant")
    if variant in _premium_cache:return _premium_cache[variant]
    r=glass_role
    light=r("light");white="#ffffff";black="#000000"
    accent=r("shine")
    parents=_frost_parent_extremes() if variant=="liquid" else ()
    def fit(col,ink,minimum,goal):
        # All stops must stay on one luminance side of their foreground;
        # otherwise individually valid endpoints interpolate through the ink.
        lighter=goal==white
        for _ in range(48):
            if contrast(ink,col)>=minimum and ((_luminance(col)>_luminance(ink))==lighter):break
            col=_mix(col,goal,.09)
        return col
    def state(top,bottom,ink,*,strength=1.0,inset=False,minimum=4.5):
        ink=_readable(ink,[top,bottom],minimum)
        goal=white if (_luminance(top)+_luminance(bottom))/2>_luminance(ink) else black
        if contrast(goal,ink)<minimum+.15:ink=_readable(ink,[goal],minimum+.2)
        def lift(col,t):return _mix(col,white,t*strength)
        def tint(col,t):return _mix(col,accent,t*strength)
        def depth(col,t):return _mix(col,black,t*strength)
        if variant=="liquid":
            center=_mix(top,bottom,.52)
            # No horizontal specular stripe, black rim, or convex cylinder.
            leading=depth(center,.045) if inset else lift(center,.075 if light else .065)
            ending=tint(center,.045 if inset else .065)
            raw=[(0,leading),(.53,center),(1,ending)]
        else:
            if inset:
                raw=[(0,depth(top,.16)),(.17,tint(top,.09)),(.56,_mix(top,bottom,.50)),(.84,bottom),(1,lift(bottom,.13))]
            else:
                raw=[(0,lift(top,.27)),(.18,lift(top,.14)),(.43,tint(top,.07)),(.74,_mix(top,bottom,.74)),(1,depth(bottom,.06))]
        stops=tuple((pos,fit(col,ink,minimum+.1,goal)) for pos,col in raw)
        colors=[col for _,col in stops];alpha=255
        if variant=="liquid":
            alpha,blended=_frost_opacity(stops,ink,minimum+.02,parents,219 if inset else 201)
            colors+=blended
            side=_mix(r("edge"),accent,.18)
            rim=_mix(side,accent,.26)
            shadow=_mix(side,_mix(top,bottom,.5),.12)
        else:
            # Original comparison style remains available.
            rim=lift(_mix(top,r("highlight"),.52),.20)
            side=_mix(r("edge"),top,.24)
            shadow=depth(_mix(bottom,r("edge"),.40),.30 if not light else .18)
        focus=_readable(r("focus"),colors,3.)
        if min(contrast(focus,col) for col in colors)<3.:focus=ink
        placeholder=_readable(r("muted"),colors,4.5)
        if min(contrast(placeholder,col) for col in colors)<4.5:placeholder=ink
        return dict(stops=stops,ink=ink,rim=rim,side=side,shadow=shadow,focus=focus,
                    placeholder=placeholder,alpha=alpha)
    normal=r("ink")
    primary=r("primary_ink")
    selected=r("nav_ink")
    result={
        "normal":state(r("button_top"),r("button_bottom"),normal),
        "hover":state(_mix(r("hover_top"),accent,.09),r("hover_bottom"),normal,strength=1.13),
        "pressed":state(r("pressed"),_mix(r("button_bottom"),r("pressed"),.45),normal,inset=True),
        "selected":state(r("selected_top"),_mix(r("selected_bottom"),accent,.12),selected),
        "selected_hover":state(_mix(r("selected_top"),accent,.17),r("selected_bottom"),selected,strength=1.12),
        "nav":state(_mix(r("card_top"),r("button_top"),.30),_mix(r("card_bottom"),r("button_bottom"),.30),normal,strength=.57),
        "primary":state(r("primary_top"),r("primary_bottom"),primary),
        "primary_hover":state(_mix(r("primary_top"),white,.07),_mix(r("primary_bottom"),accent,.09),primary,strength=1.17),
        "primary_pressed":state(_mix(r("primary_top"),r("primary_bottom"),.38),r("primary_bottom"),primary,inset=True),
        "field":state(_mix(r("field"),r("card_bottom"),.20),_mix(r("field"),r("raised_bottom"),.15),normal,inset=True,strength=.75),
        "field_focus":state(_mix(r("field"),accent,.065),_mix(r("field"),r("raised_top"),.08),normal,inset=True),
        "disabled":state(_mix(r("raised_top"),r("card_top"),.55),r("card_bottom"),r("disabled"),strength=.30,minimum=3.),
        "danger":state(r("button_top"),_mix(r("button_bottom"),r("red"),.08),r("red"),strength=.78),
        "danger_hover":state(_mix(r("hover_top"),r("red"),.10),_mix(r("hover_bottom"),r("red"),.08),r("red"),strength=.95),
        "danger_pressed":state(_mix(r("pressed"),r("red"),.12),r("button_bottom"),r("red"),inset=True),
        "muted":state(_mix(r("card_top"),r("red"),.09),_mix(r("card_bottom"),r("red"),.04),r("red"),strength=.65),
        "muted_hover":state(_mix(r("card_top"),r("red"),.15),_mix(r("card_bottom"),r("red"),.08),r("red"),strength=.88),
        "muted_pressed":state(_mix(r("card_top"),r("red"),.12),_mix(r("card_bottom"),r("red"),.08),r("red"),inset=True),
    }
    _premium_cache[variant]=result
    return result


def premium_control_style(variant="liquid"):
    """Style only real Qt controls; preserve existing cards/panels/background."""
    p=premium_control_palette(variant)
    def gradient(state):
        v=p[state]
        return _frost_gradient(v["stops"],v.get("alpha",255),.42 if variant=="liquid" else .72,1)
    def rule(selectors,state,radius=18,focus=False,pressed=False,geometry=""):
        v=p[state]
        if variant=="liquid" and radius==18:radius=20
        parts=f"background:{gradient(state)};color:{v['ink']};border-radius:{radius}px;"
        if focus:
            parts+=f"border:2px solid {v['focus']};"
        elif variant=="liquid":
            parts+=f"border:1px solid {v['side']};border-top-color:{v['rim'] if not pressed else v['side']};border-bottom-color:{v['shadow']};"
        else:
            parts+=f"border:1px solid {v['side']};border-top-color:{v['shadow'] if pressed else v['rim']};border-bottom:2px solid {v['rim'] if pressed else v['shadow']};"
        return selectors+"{"+parts+geometry+"}\n"
    sheet=""
    generic="QPushButton,QToolButton,QComboBox"
    sheet+=rule(generic,"normal",geometry="min-height:30px;padding:6px 11px;")
    sheet+=rule("QComboBox","normal",geometry="min-height:30px;padding:6px 33px 6px 12px;")
    sheet+=rule("QPushButton:hover,QToolButton:hover,QComboBox:hover","hover")
    sheet+=rule("QPushButton:pressed,QToolButton:pressed,QComboBox:on","pressed",pressed=True)
    sheet+=rule("QPushButton:checked,QToolButton:checked","selected")
    sheet+=rule("QPushButton:checked:hover,QToolButton:checked:hover","selected_hover")
    sheet+=rule("QPushButton:focus,QToolButton:focus,QComboBox:focus","normal",focus=True)
    sheet+=rule("QPushButton:checked:focus,QToolButton:checked:focus","selected",focus=True)
    sheet+=rule("QPushButton:hover:focus,QToolButton:hover:focus,QComboBox:hover:focus","hover",focus=True)
    sheet+=rule("QPushButton:pressed:focus,QToolButton:pressed:focus,QComboBox:on:focus","pressed",focus=True)
    sheet+=rule("QPushButton:checked:hover:focus,QToolButton:checked:hover:focus","selected_hover",focus=True)
    sheet+=rule("QPushButton:disabled,QToolButton:disabled,QComboBox:disabled","disabled")
    # Named selectors mirror existing specificity, including all interactive states.
    for role,base,over,down,check,check_hover,radius in (
        ("pill","normal","hover","pressed","selected","selected_hover",18),
        ("statusPill","normal","hover","pressed","selected","selected_hover",18),
        ("accent","primary","primary_hover","primary_pressed","primary","primary_hover",18),
        ("nav","nav","hover","pressed","selected","selected_hover",18),
        ("powerControl","danger","danger_hover","danger_pressed","muted","muted_hover",18),
        ("micControl","normal","hover","pressed","selected","selected_hover",18),
        ("micDock","normal","hover","pressed","selected","selected_hover",20)):
        q="QPushButton#"+role
        geometry="min-height:30px;padding:6px 11px;"
        if role=="nav":geometry="min-height:30px;padding:6px 9px;text-align:center;"
        if role=="micDock":geometry="min-height:34px;padding:4px;"
        if role=="accent":geometry+="font-weight:700;"
        sheet+=rule(q,base,radius,geometry=geometry)
        sheet+=rule(q+":hover",over,radius)
        sheet+=rule(q+":pressed",down,radius,pressed=True)
        sheet+=rule(q+":checked",check,radius)
        sheet+=rule(q+":checked:hover",check_hover,radius)
        sheet+=rule(q+":focus",base,radius,focus=True)
        sheet+=rule(q+":checked:focus",check,radius,focus=True)
        sheet+=rule(q+":hover:focus",over,radius,focus=True)
        sheet+=rule(q+":pressed:focus",down,radius,focus=True)
        sheet+=rule(q+":checked:hover:focus",check_hover,radius,focus=True)
        sheet+=rule(q+":disabled", "disabled",radius)
        sheet+=rule(q+":checked:disabled","disabled",radius)
    q='QPushButton#nav[active="true"]'
    sheet+=rule(q,"selected")
    sheet+=rule(q+":hover","selected_hover")
    sheet+=rule(q+":focus","selected",focus=True)
    sheet+=rule(q+":hover:focus","selected_hover",focus=True)
    sheet+=rule(q+":pressed","pressed",pressed=True);sheet+=rule(q+":pressed:focus","pressed",focus=True)
    sheet+=rule(q+":disabled","disabled")
    # Preserve 44px compact nav/mic and real home input/send geometry.
    q='QPushButton#nav[compact="true"]'
    sheet+=rule(q,"nav",18,geometry="min-height:34px;padding:4px;text-align:center;")
    for suffix,state,focus,pressed in ((":hover","hover",False,False),(":pressed","pressed",False,True),(":checked","selected",False,False),(":checked:hover","selected_hover",False,False),(":focus","nav",True,False),(":checked:focus","selected",True,False),(":hover:focus","hover",True,False),(":pressed:focus","pressed",True,False),(":checked:hover:focus","selected_hover",True,False),(":disabled","disabled",False,False),(":checked:disabled","disabled",False,False),('[active="true"]',"selected",False,False),('[active="true"]:focus',"selected",True,False)):
        sheet+=rule(q+suffix,state,18,focus,pressed)
    q='QPushButton#micDock[muted="true"]'
    sheet+=rule(q,"muted",20);sheet+=rule(q+":hover","muted_hover",20);sheet+=rule(q+":pressed","muted_pressed",20,pressed=True);sheet+=rule(q+":focus","muted",20,focus=True);sheet+=rule(q+":hover:focus","muted_hover",20,focus=True);sheet+=rule(q+":pressed:focus","muted_pressed",20,focus=True);sheet+=rule(q+":disabled","disabled",20)
    q="QWidget#commandDock QPushButton#accent"
    sheet+=rule(q,"primary",20,geometry="min-height:30px;padding:6px 16px;font-weight:700;")
    sheet+=rule(q+":hover","primary_hover",20);sheet+=rule(q+":pressed","primary_pressed",20,pressed=True);sheet+=rule(q+":focus","primary",20,focus=True);sheet+=rule(q+":hover:focus","primary_hover",20,focus=True);sheet+=rule(q+":pressed:focus","primary_pressed",20,focus=True);sheet+=rule(q+":disabled","disabled",20)
    fields=("QLineEdit","QSpinBox","QDoubleSpinBox","QTimeEdit","QDateEdit","QDateTimeEdit")
    sheet+=rule(",".join(fields),"field",18,geometry="min-height:30px;")
    sheet+=rule("QLineEdit","field",18,geometry="min-height:30px;padding:6px 12px;placeholder-text-color:"+p["field"]["placeholder"]+";")
    sheet+=rule(",".join(k+":hover" for k in fields),"field_focus")
    sheet+=rule(",".join(k+":focus" for k in fields),"field_focus",focus=True)
    sheet+=rule(",".join(k+":disabled" for k in fields),"disabled")
    sheet+=rule("QLineEdit#homeCommand","field",20,geometry="min-height:30px;padding:6px 14px;font-size:15px;placeholder-text-color:"+p["field"]["placeholder"]+";")
    sheet+=rule("QLineEdit#homeCommand:focus","field_focus",20,focus=True);sheet+=rule("QLineEdit#homeCommand:disabled","disabled",20)
    # Chevron/check assets use the already-cached native icon pipeline.
    arrow=_combo_chevron(p["normal"]["ink"]);disabled_arrow=_combo_chevron(p["disabled"]["ink"])
    sheet+=f'QComboBox::down-arrow{{image:url("{arrow}");width:12px;height:8px;}}QComboBox::down-arrow:disabled{{image:url("{disabled_arrow}");width:12px;height:8px;}}'
    sheet+='QCheckBox{min-height:38px;padding:2px;border:1px solid transparent;}'
    sheet+=rule("QCheckBox::indicator","field",7,geometry="width:20px;height:20px;")
    sheet+=rule("QCheckBox::indicator:unchecked:hover","field_focus",7,focus=True,geometry="width:20px;height:20px;")
    sheet+=rule("QCheckBox::indicator:checked","primary",7,geometry='width:20px;height:20px;image:url("'+_checkbox_tick(p["primary"]["ink"])+'");')
    sheet+=rule("QCheckBox::indicator:checked:disabled","disabled",7,geometry='width:20px;height:20px;image:url("'+_checkbox_tick(p["disabled"]["ink"])+'");')
    sheet+=rule("QCheckBox::indicator:unchecked:disabled","disabled",7,geometry="width:20px;height:20px;")
    return sheet


_panel_surface_cache={}

def _panel_background_envelope():
    """Conservative palette envelope for Aurora Fold + nested glass surfaces.

    The background has a tonal guard. Retain the saturated directions as
    well as grayscale extremes; nested card/metric parents are also tested.
    """
    r=glass_role
    light=r("light")
    bg=r("bg")
    lower=.795 if light and _luminance(bg)>.82 else (_luminance(bg)+.004 if light else 0.)
    upper=1. if light else {"#080910":.078,"#020f34":.090}.get(bg,.046)
    def bounded(col):
        goal="#ffffff" if light else "#000000"
        for _ in range(48):
            lum=_luminance(col)
            if lower<=lum<=upper:return col
            col=_mix(col,goal,.10)
        return col
    parents=[r(k) for k in ("bg","card_top","card_bottom","raised_top","raised_bottom")]
    parents.extend(bounded(r(k)) for k in ("radial_a","radial_b","shine"))
    parents.extend((bounded("#000000" if light else "#ffffff"),"#ffffff" if light else "#000000"))
    return tuple(dict.fromkeys(parents))


def premium_panel_palette():
    """Static, alpha-composited panel lens surfaces; does not alter controls.

    Guard text on both raw Aurora backgrounds and card/metric nesting. Keep
    content cards calmer than the hero, with a soft lower edge and a narrow
    upper light band. Every color uses the original palette roles.
    """
    r=glass_role
    if _panel_surface_cache:return _panel_surface_cache
    light=r("light")
    glow=r("shine")
    parents=_panel_background_envelope()
    inks=tuple(r(k) for k in ("ink","muted","green","red","accent"))
    goal="#ffffff" if light else "#000000"
    # Precompute channel luminance; avoid a QColor object for every blend.
    linear=tuple(x/255./12.92 if x/255.<=.04045 else ((x/255.+.055)/1.055)**2.4 for x in range(256))
    lum_inks=tuple(_luminance(ink) for ink in inks)
    def restrained(col,alpha,parent_colors):
        # Alpha blend in Qt's 8-bit sRGB buffer; increase opacity only when
        # a tinted backing cannot be made accessible by tone alone.
        rgb_parents=tuple(_rgb(bg) for bg in parent_colors)
        def worst(color,a):
            rgb=_rgb(color);t=a/255.;worst_ratio=100.
            for bg in rgb_parents:
                lum=sum(weight*linear[round(x+(y-x)*t)] for x,y,weight in zip(bg,rgb,(.2126,.7152,.0722)))
                for ink in lum_inks:
                    ratio=(max(lum,ink)+.05)/(min(lum,ink)+.05)
                    if ratio<worst_ratio:worst_ratio=ratio
            return worst_ratio
        for _ in range(32):
            if worst(col,alpha)>=4.58:break
            col=_mix(col,goal,.10)
        while alpha<255 and worst(col,alpha)<4.58:
            alpha=min(255,alpha+12)
        if worst(col,alpha)<4.5:
            # For an unusual legacy accent near the contrast boundary, use
            # the verified base card tone rather than an unreadable lens.
            col=r("card_bottom");alpha=255
        return col,alpha
    def state(kind,top,bottom,opacity,reflection,angle):
        def tint(col,other,p):return _mix(col,other,p)
        # A diagonal light band fades into a restrained mid body rather
        # than the stronger reflective stripe reserved for buttons.
        raw=((0.,tint(top,"#ffffff",.12 if light else .075),opacity),
             (.075,tint(top,"#ffffff",reflection),min(255,opacity+20)),
             (.18,tint(top,r("radial_b"),.08),max(0,opacity-12)),
             (.38,tint(top,bottom,.38),max(0,opacity-26)),
             (.63,tint(bottom,glow,.035),max(0,opacity-18)),
             (.86,tint(bottom,r("radial_a"),.045),min(255,opacity+10)),
             (1.,tint(bottom,"#000000" if not light else r("edge"),.035),min(255,opacity+22)))
        if kind=="hero":
            # The orb receives a broad, transparent colored halo. No new
            # effect layer and no change to the actual sphere animation.
            raw=((0.,tint(top,glow,.21 if light else .28),opacity+32),
                 (.22,tint(top,glow,.13 if light else .20),opacity+14),
                 (.41,tint(top,r("radial_b"),.15),max(0,opacity-4)),
                 (.61,tint(bottom,glow,.055),max(0,opacity-22)),
                 (.80,tint(bottom,r("radial_a"),.035),opacity+20),
                 (1.,bottom,opacity+46))
        parent_colors=parents
        if kind=="metric":
            # Metrics sit on a monitor lens; include the monitor composites
            # as their real backing rather than assuming a flat root.
            monitor=_panel_surface_cache.get("monitor")
            if monitor:
                parent_colors=parents+tuple(_mix(bg,color,a/255.) for bg in parents for _,color,a in monitor["stops"])
        stops=tuple((pos,*restrained(col,a,parent_colors)) for pos,col,a in raw)
        rim=_mix(r("highlight"),"#ffffff",.48 if not light else .54)
        side=_mix(r("edge"),r("muted") if light else r("highlight"),.23 if light else .34)
        shadow=_mix(r("edge"),r("muted") if light else r("card_bottom"),.33 if light else .20)
        return dict(stops=stops,angle=angle,rim=(rim,220 if light else 205),
                    side=(side,209 if light else 201),shadow=(shadow,230 if light else 218),
                    parent_colors=parent_colors,inks=inks)
    card_top=r("card_top");card_bottom=r("card_bottom")
    _panel_surface_cache["card"]=state("card",card_top,card_bottom,174 if light else 181,.14 if light else .09,(.10,0,.74,1))
    _panel_surface_cache["hero"]=state("hero",_mix(card_top,r("radial_a"),.10),card_bottom,135 if light else 142,.10 if light else .07,(.12,0,.84,1))
    _panel_surface_cache["chat"]=state("chat",card_top,card_bottom,190 if light else 197,.11 if light else .065,(.06,0,.62,1))
    _panel_surface_cache["monitor"]=state("monitor",_mix(card_top,r("raised_top"),.12),card_bottom,172 if light else 182,.10 if light else .07,(.10,0,.80,1))
    _panel_surface_cache["metric"]=state("metric",r("raised_top"),r("raised_bottom"),184 if light else 191,.07 if light else .045,(.08,0,.82,1))
    _panel_surface_cache["chrome"]=state("chrome",card_top,card_bottom,185 if light else 192,.08 if light else .045,(0,0,.70,1))
    return _panel_surface_cache


def premium_panel_style():
    """Bounded QSS: translucent vessels only, no focus/input/controls/layout."""
    states=premium_panel_palette()
    def rgba(col,alpha):
        rr,gg,bb=_rgb(col)
        return f"rgba({rr},{gg},{bb},{alpha})"
    def color(pair):return rgba(*pair)
    def gradient(state):
        v=states[state];x1,y1,x2,y2=v["angle"]
        prefix="qradialgradient(cx:.50,cy:.37,radius:.80,fx:.50,fy:.37," if state=="hero" else f"qlineargradient(x1:{x1},y1:{y1},x2:{x2},y2:{y2},"
        return prefix+",".join(f"stop:{pos:g} {rgba(col,a)}" for pos,col,a in v["stops"])+")"
    def vessel(selector,state,radius):
        v=states[state]
        return (f"{selector}{{background:{gradient(state)};border:1px solid transparent;"
                f"border-top-color:transparent;border-bottom-color:transparent;border-radius:{radius}px;}}\n")
    sheet=vessel("QWidget#card","card",24)
    sheet+=vessel("QWidget#heroCard","hero",26)
    sheet+=vessel("QWidget#chatCard,QWidget#localCard","chat",24)
    sheet+=vessel("QWidget#monitor","monitor",24)
    sheet+=vessel("QWidget#metric","metric",18)
    sheet+=vessel("QWidget#monitor QWidget#metric","metric",15)
    # Keep existing borderless top/bottom dock geometry (no padding changes).
    v=states["chrome"]
    sheet+=f"QWidget#sidebar{{background:{gradient('chrome')};border:0;border-bottom:1px solid transparent;border-radius:0;}}\n"
    sheet+=f"QWidget#commandDock{{background:{gradient('chrome')};border:0;border-top:1px solid transparent;border-radius:0;}}\n"
    return sheet


_utility_cache={}

def premium_utility_palette():
    """Quieter recessed glass for text entry, selectors and slim tracks.

    Unlike the raised Liquid Lens buttons these are optical wells, with
    calmer content surfaces and a separate selector affordance.
    """
    if _utility_cache:return _utility_cache
    r=glass_role
    light=r("light");white="#ffffff";black="#000000";shine=r("shine")
    controls=premium_control_palette("liquid")
    parents=_frost_parent_extremes()
    def state(raw,preferred,target=4.5):
        values=[col for _,col in raw]
        ink=_readable(preferred,values,target)
        side=white if sum(_luminance(col) for col in values)/len(values)>_luminance(ink) else black
        if contrast(ink,side)<target+.15:ink=_readable(ink,[side],target+.25)
        stops=[]
        for pos,col in raw:
            for _ in range(40):
                if contrast(ink,col)>=target+.08 and ((_luminance(col)>_luminance(ink))==(side==white)):break
                col=_mix(col,side,.09)
            stops.append((pos,col))
        values=[col for _,col in stops]
        alpha,blended=_frost_opacity(stops,ink,target+.02,parents,220)
        values+=blended
        placeholder=_readable(r("muted"),values,4.5)
        if min(contrast(placeholder,col) for col in values)<4.5:placeholder=ink
        focus=_readable(r("focus"),values,3.)
        if min(contrast(focus,col) for col in values)<3.:focus=ink
        return dict(stops=tuple(stops),ink=ink,placeholder=placeholder,focus=focus,alpha=alpha)
    field=r("field");card=r("card_bottom");raised=r("raised_bottom")
    center=_mix(field,card,.18)
    top=_mix(center,shine,.035)
    foot=_mix(center,raised,.11)
    # A single calm glass plane, no dark inset or separate glossy selector.
    _utility_cache["field"]=state(((0,top),(.52,center),(1,foot)),controls["field"]["ink"])
    _utility_cache["field_hover"]=state(((0,_mix(top,shine,.045)),(.52,_mix(center,shine,.04)),(1,foot)),controls["field"]["ink"])
    _utility_cache["field_focus"]=state(((0,_mix(top,shine,.072)),(.52,_mix(center,shine,.07)),(1,_mix(foot,shine,.045))),controls["field_focus"]["ink"])
    for name,role in (("combo","normal"),("combo_hover","hover"),("combo_open","pressed"),("combo_chip","normal"),("combo_chip_hover","hover")):
        _utility_cache[name]=state(controls[role]["stops"],controls[role]["ink"])
    # Small disabled chevrons need headroom for antialiasing and translucent
    # fill over saturated parents; keep the disabled treatment but protect ink.
    _utility_cache["disabled"]=state(((0,_mix(r("raised_top"),r("card_top"),.60)),(.45,_mix(r("card_top"),card,.50)),(1,card)),controls["disabled"]["ink"],3.45)
    _utility_cache["popup_selected"]=state(((0,_mix(r("selected_top"),white,.08)),(.45,r("selected_top")),(1,r("selected_bottom"))),r("nav_ink"))
    # Track/chunk and scrollbar thumb are non-text; contrast is measured
    # against the track's full gradient, not only the flat base role.
    track=((0,_mix(field,black,.08 if light else .20)),(.28,field),(.70,_mix(field,card,.26)),(1,_mix(field,r("highlight"),.10)))
    track_colors=[col for _,col in track]
    def visible(raw,target=3.15):
        result=[]
        for pos,col in raw:
            col=_readable(col,track_colors,target)
            result.append((pos,col))
        # Same luminance side between stops prevents crossing the track.
        goal=white if sum(_luminance(col) for _,col in result)/len(result)>sum(_luminance(col) for col in track_colors)/len(track_colors) else black
        final=[]
        for pos,col in result:
            for _ in range(40):
                if min(contrast(col,x) for x in track_colors)>=target and all((_luminance(col)>_luminance(x))==(goal==white) for x in track_colors):break
                col=_mix(col,goal,.10)
            final.append((pos,col))
        return tuple(final)
    thumb=_readable(_mix(field,r("muted"),.48),track_colors,3.25)
    _utility_cache["track"]=track
    _utility_cache["thumb"]=visible(((0,_mix(thumb,r("highlight"),.16)),(.42,thumb),(.76,_mix(thumb,field,.05)),(1,_mix(thumb,shine,.12))))
    _utility_cache["thumb_hover"]=visible(((0,_mix(thumb,r("ink"),.13)),(.5,_mix(thumb,r("ink"),.23)),(1,_mix(thumb,shine,.18))))
    _utility_cache["progress"]=visible(((0,_mix(r("graph_primary"),white,.18)),(.25,r("graph_primary")),(.72,_mix(r("graph_primary"),shine,.10)),(1,_mix(r("graph_primary"),r("focus"),.16))))
    return _utility_cache


def premium_utility_style():
    """Bounded final QSS for utility controls; button and panel styles unchanged."""
    p=premium_utility_palette();r=glass_role
    def gradient(name,x2=.08,y2=1):
        value=p[name]
        stops=value["stops"] if isinstance(value,dict) else value
        return _frost_gradient(stops,value.get("alpha",255) if isinstance(value,dict) else 255,x2,y2)
    def well(selector,state,radius=18,focus=False,extra=""):
        v=p[state]
        edge=_mix(r("edge"),r("shine"),.18)
        lip=_mix(edge,r("shine"),.23)
        border=f"border:2px solid {v['focus']};" if focus else f"border:1px solid {edge};border-top-color:{lip};"
        return f"{selector}{{background:{gradient(state,1,1)};color:{v['ink']};{border}border-radius:{20 if radius==18 else radius}px;{extra}}}\n"
    sheet=""
    fields=("QLineEdit","QSpinBox","QDoubleSpinBox","QTimeEdit","QDateEdit","QDateTimeEdit")
    sheet+=well(",".join(fields),"field")
    sheet+=well("QLineEdit","field",extra=f"placeholder-text-color:{p['field']['placeholder']};")
    sheet+=well(",".join(k+":hover" for k in fields),"field_hover")
    sheet+=well(",".join(k+":focus" for k in fields),"field_focus",focus=True)
    sheet+=well(",".join(k+":hover:focus" for k in fields),"field_focus",focus=True)
    sheet+=well(",".join(k+":disabled" for k in fields),"disabled")
    sheet+=well("QLineEdit#homeCommand","field",20,extra=f"placeholder-text-color:{p['field']['placeholder']};")
    sheet+=well("QLineEdit#homeCommand:hover","field_hover",20)
    sheet+=well("QLineEdit#homeCommand:focus,QLineEdit#homeCommand:hover:focus","field_focus",20,focus=True)
    sheet+=well("QLineEdit#homeCommand:disabled","disabled",20)
    # Selection affordance is an integral semi-rounded right lens, not a
    # separate native square button. Existing subcontrol width unchanged.
    sheet+=well("QComboBox","combo")
    sheet+=well("QComboBox:hover","combo_hover")
    sheet+=well("QComboBox:on","combo_open")
    sheet+=well("QComboBox:focus","combo",focus=True)
    sheet+=well("QComboBox:hover:focus","combo_hover",focus=True)
    sheet+=well("QComboBox:on:focus","combo_open",focus=True)
    sheet+=well("QComboBox:disabled","disabled")
    def chip(selector,state):
        return (f"{selector}{{background:transparent;border:0;"
                "border-top-right-radius:14px;border-bottom-right-radius:14px;}\n")
    sheet+=chip("QComboBox::drop-down","combo_chip")
    sheet+=chip("QComboBox::drop-down:hover,QComboBox::drop-down:on","combo_chip_hover")
    sheet+=chip("QComboBox::drop-down:disabled","disabled")
    arrow=_combo_chevron(p["combo"]["ink"]);disabled_arrow=_combo_chevron(p["disabled"]["ink"])
    sheet+=f'QComboBox::down-arrow{{image:url("{arrow}");width:12px;height:8px;}}QComboBox::down-arrow:disabled{{image:url("{disabled_arrow}");width:12px;height:8px;}}'
    # Fusion uses QComboMenuDelegate with CE_MenuItem. A direct selected
    # color fixes the black strip without altering native popup geometry,
    # delegate, menu semantics, or unselected rows.
    selected=p["popup_selected"];selected_color=selected["stops"][1][1]
    sheet+=f"QComboBox::item:selected{{background:{selected_color};color:{selected['ink']};}}\n"
    # A tiny 4px loading rail and ordinary progress controls share a valid
    # 2px radius. No imposed height, fake progress, or animation.
    track=gradient("track")
    sheet+=f"QProgressBar{{background:{track};border:0;border-radius:5px;}}QProgressBar::chunk{{background:{gradient('progress')};border:0;border-radius:5px;}}QProgressBar#microProgress{{border-radius:2px;}}QProgressBar#microProgress::chunk{{border-radius:2px;}}\n"
    # Existing 8px scroll geometry/drag semantics; only its optical skin.
    for orient in ("vertical","horizontal"):
        axis=(1,0) if orient=="vertical" else (0,1)
        g=gradient("track",*axis);thumb=gradient("thumb",*axis);over=gradient("thumb_hover",*axis)
        cross="width" if orient=="vertical" else "height"
        main="height" if orient=="vertical" else "width"
        margin="3px 1px" if orient=="vertical" else "1px 3px"
        specific=f"QScrollBar:{orient},QScrollArea#chatScroll QScrollBar:{orient},QScrollArea#glassHomeScroll QScrollBar:{orient}"
        sheet+=f"{specific}{{background:{g};{cross}:8px;margin:{margin};border:0;border-radius:4px;}}\n"
        handle=f"QScrollBar::handle:{orient},QScrollArea#chatScroll QScrollBar::handle:{orient},QScrollArea#glassHomeScroll QScrollBar::handle:{orient}"
        sheet+=f"{handle}{{background:{thumb};border:0;border-radius:3px;min-{main}:25px;}}\n"
        sheet+=",".join(k+":hover" for k in handle.split(","))+f"{{background:{over};}}\n"
        sheet+=",".join(k+":pressed" for k in handle.split(","))+f"{{background:{over};}}\n"
    return sheet


def modern_chrome_style():
    """Floating nav/search capsule and unobtrusive child controls."""
    r=glass_role;p=premium_control_palette("liquid");u=premium_utility_palette()
    edge=_mix(r("edge"),r("shine"),.28)
    top=_mix(edge,r("shine"),.42);bottom=_mix(edge,r("radial_b"),.22)
    def grad(state):return _frost_gradient(p[state]["stops"],p[state]["alpha"])
    shell=_frost_gradient(((0,_mix(r("card_top"),r("shine"),.045)),(1,r("card_bottom"))),202)
    composer=_frost_gradient(u["field"]["stops"],u["field"]["alpha"])
    # The search capsule's quiet chromatic edge follows the light direction:
    # lavender/cyan at one end, subdued cool blue at the other.
    composer_edge=_frost_gradient(((0,_mix(edge,r("shine"),.63)),(.35,top),(.72,_mix(edge,r("accent"),.28)),(1,_mix(edge,r("accent"),.46))))
    sheet=f"""
    QWidget#sidebar,QWidget#commandDock {{background:transparent;border:0;}}
    QWidget#navCapsule,QWidget#segmentCapsule {{background:{shell};border:1px solid transparent;border-radius:22px;}}
    QWidget#composerCapsule {{background:{composer};border:1px solid transparent;border-radius:22px;}}
    QWidget#navCapsule QPushButton#nav {{background:transparent;color:{p["nav"]["ink"]};border:1px solid transparent;border-radius:20px;}}
    QWidget#composerCapsule QLineEdit#homeCommand {{background:transparent;color:{u["field"]["ink"]};placeholder-text-color:{u["field"]["placeholder"]};border:1px solid transparent;border-radius:20px;padding:6px 14px;font-size:15px;}}
    QWidget#composerCapsule QLineEdit#homeCommand:hover {{background:transparent;border:1px solid {edge};}}
    QWidget#composerCapsule QLineEdit#homeCommand:focus,QWidget#composerCapsule QLineEdit#homeCommand:hover:focus {{background:transparent;padding:5px 13px;border:2px solid {u["field"]["focus"]};}}
    QWidget#composerCapsule QLineEdit#homeCommand:disabled {{background:transparent;color:{u["disabled"]["ink"]};border:1px solid transparent;}}
    """
    nav="QWidget#navCapsule QPushButton#nav"
    segment='QWidget#segmentCapsule QPushButton[segment="true"]'
    send="QWidget#composerCapsule QPushButton#accent"
    def rule(selector,state,focus=False,padding=""):
        v=p[state];border=f"border:2px solid {v['focus']};" if focus else f"border:1px solid {v['side']};"
        return f"{selector}{{background:{grad(state)};color:{v['ink']};{border}border-radius:20px;{padding}}}\n"
    for suffix,state,focused in ((":hover","hover",False),(":pressed","pressed",False),(":checked","selected",False),(":checked:hover","selected_hover",False),(":focus","nav",True),(":hover:focus","hover",True),(":checked:focus","selected",True),(":checked:hover:focus","selected_hover",True),(":pressed:focus","pressed",True),(":disabled","disabled",False),(":checked:disabled","disabled",False),('[active="true"]',"selected",False),('[active="true"]:focus',"selected",True)):
        sheet+=rule(nav+suffix,state,focused,"font-weight:600;" if state in ("selected","selected_hover") else "")
    # Navigation within secondary pages uses the same quiet optical language
    # as the top navigation instead of masquerading as a primary action.
    sheet+=f"{segment}{{background:transparent;color:{p['nav']['ink']};border:1px solid transparent;border-radius:20px;font-weight:500;}}\n"
    for suffix,state,focused in ((":hover","hover",False),(":pressed","pressed",False),(":checked","selected",False),(":checked:hover","selected_hover",False),(":focus","nav",True),(":hover:focus","hover",True),(":checked:focus","selected",True),(":checked:hover:focus","selected_hover",True),(":pressed:focus","pressed",True),(":disabled","disabled",False),(":checked:disabled","disabled",False)):
        sheet+=rule(segment+suffix,state,focused,"font-weight:600;" if suffix.startswith(":checked") else "font-weight:500;")
    for suffix,state,focused in (("","primary",False),(":hover","primary_hover",False),(":pressed","primary_pressed",False),(":focus","primary",True),(":hover:focus","primary_hover",True),(":pressed:focus","primary_pressed",True),(":disabled","disabled",False)):
        sheet+=rule(send+suffix,state,focused,"padding:0;min-height:33px;")
    return sheet


def flat_button_rims(sheet):
    """Suppress ordinary button strokes only while unfocused, without changing box sizes.

    Keep every fill, radius, border width, focus rule and every non-button
    selector intact. Append equally scoped, more-specific nonfocus rules;
    Qt's :!focus prevents any suppression of keyboard focus indication.
    Never touch button subcontrols, check boxes, fields, panel strokes or RGB.
    """
    selectors=[]
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", sheet):
        scope,body=match.groups()
        if not re.search(r"(?:^|;)\s*border(?:-(?:top|right|bottom|left)(?:-color|-style|-width)?|-color|-style|-width)?\s*:",body):
            continue
        for value in scope.split(','):
            value=value.strip()
            if not value or '::' in value:continue
            last=value.split()[-1]
            if not re.fullmatch(r"(?:QPushButton|QToolButton|QAbstractButton)(?:(?:#[\w-]+)|(?:\[[^\]]+\])|(?::!?[\w-]+))*",last):continue
            if re.search(r":focus\b",last):continue
            selector=value if ':!focus' in last else value+':!focus'
            if selector not in selectors:selectors.append(selector)
    if not selectors:return sheet
    footer='\n'+',\n'.join(selectors)+'{border-top-color:transparent;border-right-color:transparent;border-bottom-color:transparent;border-left-color:transparent;}\n'
    return sheet if sheet.endswith(footer) else sheet+footer


def style(sheet, *, premium_variant="liquid", premium_panels=True, premium_utilities=True):
    sheet=re.sub(r"#[0-9a-fA-F]{6}\b",lambda m:color(m[0].lower()),sheet)
    r=glass_role
    # Named editors need a focus rim distinguishable from their existing frame.
    named_focus=_readable(r("focus"),[r(role) for role in ("edge","field","card","raised_bottom")],3.)
    card=_gradient(r("card_top"),r("card_bottom"))
    raised=_gradient(r("raised_top"),r("raised_bottom"))
    button=_gradient(r("button_top"),r("button_bottom"))
    hover=_gradient(r("hover_top"),r("hover_bottom"))
    selected=_gradient(r("selected_top"),r("selected_bottom"))
    primary=_gradient(r("primary_top"),r("primary_bottom"))
    primary_hover=_gradient(_mix(r("primary_top"),r("primary_bottom"),.12),r("primary_bottom"))
    user=_gradient(r("user_top"),r("user_bottom"))
    assistant=_gradient(r("assistant_top"),r("assistant_bottom"))
    arrow=_combo_chevron(r("ink"))
    arrow_disabled=_combo_chevron(r("disabled"))
    up_arrow=_combo_chevron(r("ink"),up=True)
    up_disabled=_combo_chevron(r("disabled"),up=True)
    tick=_checkbox_tick(r("primary_ink"))
    tick_disabled=_checkbox_tick(r("disabled"))
    scroll_track=r("card_bottom")
    scroll_thumb=_readable(_mix(scroll_track,r("muted"),.34),[scroll_track],3.)
    scroll_hover=_readable(r("muted"),[scroll_track],3.)
    # Appended after upstream styles so both custom theme and existing
    # NEXUS-specific selectors use the same role-derived glass finish.
    sheet+=f"""
    QMainWindow,QWidget {{color:{r("ink")};}}
    QWidget#card,QWidget#monitor,QWidget#chatCard,QWidget#localCard,QWidget#commandDock {{
        background:{card};border:1px solid transparent;border-radius:24px;
    }}
    QWidget#heroCard {{background:qlineargradient(x1:0,y1:0,x2:.65,y2:1,stop:0 {_mix(r("card_top"),r("radial_a"),.12)},stop:.38 {r("card_top")},stop:1 {r("card_bottom")});border:1px solid transparent;border-radius:26px;}}
    QLabel#heroTitle {{color:{r("ink")};font-size:22px;font-weight:600;}}
    QLabel#heroHint {{color:{r("muted")};font-size:12px;}}
    QWidget#glassOrb {{background:transparent;border:none;}}
    QWidget#micDock,QWidget#pill,QWidget#statusPill {{background:{raised};border:1px solid transparent;border-radius:16px;}}
    QLabel#pill,QLabel#statusPill {{background:{raised};border:1px solid {r("edge")};border-radius:10px;color:{r("ink")};padding:4px 10px;}}
    QPushButton#pill,QPushButton#statusPill {{background:{button};border:1px solid {r("edge")};border-radius:16px;color:{r("ink")};}}
    QPushButton#pill:focus,QPushButton#statusPill:focus {{border:2px solid {r("focus")};border-radius:16px;}}
    QWidget#metric {{background:{raised};border:1px solid transparent;border-radius:18px;}}
    QWidget#settingsRoot,QWidget#profileField {{background:transparent;border:none;}}
    QStackedWidget,QStackedWidget > QWidget,CustomCommandPage,AliasPanel,WorkflowPage,QWidget#workflowPage {{background:transparent;border:none;}}
    QWidget#sidebar {{background:{card};border:1px solid transparent;border-radius:22px;}}
    QWidget#glassDashboard {{background:qradialgradient(cx:.26,cy:.12,radius:1.12,fx:.26,fy:.12,stop:0 {r("radial_a")},stop:.45 {_mix(r("bg"),r("radial_b"),.48)},stop:1 {r("bg")});border:none;}}
    QWidget#glassDashboard[sharedBackdrop="true"] {{background:transparent;border:none;}}
    QScrollArea#glassHomeScroll,QScrollArea#glassHomeScroll QWidget#qt_scrollarea_viewport,QScrollArea#glassPageScroll,QScrollArea#glassPageScroll QWidget#qt_scrollarea_viewport {{background:transparent;border:none;}}
    QLabel {{background:transparent;}}
    QLabel#title,QLabel#heading,QLabel#panelTitle,QLabel#sectionTitle,QLabel#status,QLabel#brand,QLabel#metricValue,QLabel#metricName {{color:{r("ink")};}}
    QLabel#sectionTitle {{color:{r("ink")};font-size:17px;font-weight:700;}}
    QLabel#secondary,QLabel#muted,QLabel#technical,QLabel#micro,QLabel#sectionCaption,QLabel#fieldCaption,QLabel#chatEmpty {{color:{r("muted")};}}
    QLabel#signal,QLabel#online {{color:{r("green")};}}
    QLabel#signal[cueState="idle"],QLabel#signal[cueState="disabled"] {{color:{r("muted")};}}
    QLabel#signal[cueState="thinking"],QLabel#signal[cueState="speaking"] {{color:{r("accent")};}}
    QPushButton,QComboBox {{background:{button};color:{r("ink")};border:1px solid {r("button_border")};border-top-color:{r("highlight")};border-radius:16px;}}
    QPushButton:hover,QComboBox:hover {{background:{hover};border:1px solid {r("focus")};border-radius:16px;}}
    QPushButton:pressed,QComboBox:on {{background:{r("pressed")};border:1px solid {r("focus")};border-radius:16px;}}
    QPushButton:disabled,QComboBox:disabled {{background:{raised};color:{r("disabled")};border:1px solid {r("edge")};border-radius:16px;}}
    QPushButton:focus,QComboBox:focus,QLineEdit:focus,QTextEdit:focus,QPlainTextEdit:focus,QAbstractItemView:focus {{border:2px solid {r("focus")};border-radius:16px;}}
    QPushButton#nav {{background:transparent;color:{r("muted")};border:1px solid transparent;padding:6px 9px;text-align:center;border-radius:16px;}}
    QPushButton#nav:hover {{background:{hover};color:{r("ink")};border:1px solid {r("edge")};border-radius:16px;}}
    QPushButton#nav:checked,QPushButton#nav[active="true"] {{background:{selected};color:{r("nav_ink")};border:1px solid {r("focus")};border-radius:16px;}}
    QPushButton#nav:focus,QPushButton#nav:checked:focus {{border:2px solid {r("focus")};border-radius:16px;}}
    QPushButton#nav[compact="true"] {{padding:4px;text-align:center;border-radius:14px;}}
    QPushButton#nav[compact="true"]:focus,QPushButton#nav[compact="true"]:checked:focus {{border:2px solid {r("focus")};border-radius:14px;}}
    QPushButton#accent {{background:{primary};color:{r("primary_ink")};border:1px solid {r("focus")};border-radius:16px;font-weight:700;}}
    QPushButton#accent:hover {{background:{primary_hover};color:{r("primary_ink")};border:1px solid {r("highlight")};border-radius:16px;}}
    QPushButton#accent:pressed {{background:{r("primary_bottom")};color:{r("primary_ink")};border:1px solid {r("focus")};border-radius:16px;}}
    QPushButton#accent:focus {{border:2px solid {r("primary_ink")};border-radius:16px;}}
    QPushButton#accent:disabled {{background:{raised};color:{r("disabled")};border:1px solid {r("edge")};border-radius:16px;}}
    QPushButton#powerControl {{background:{button};color:{r("red")};border:1px solid {r("edge")};border-radius:16px;}}
    QPushButton#micControl {{background:{button};color:{r("ink")};border:1px solid {r("edge")};border-radius:16px;}}
    QPushButton#powerControl:hover,QPushButton#micControl:hover {{background:{hover};border:1px solid {r("focus")};border-radius:16px;}}
    QPushButton#powerControl:focus,QPushButton#micControl:focus {{border:2px solid {r("focus")};border-radius:16px;}}
    QPushButton#powerControl:disabled,QPushButton#micControl:disabled {{background:{raised};color:{r("disabled")};border:1px solid {r("edge")};border-radius:16px;}}
    QLineEdit,QTextEdit,QPlainTextEdit,QGraphicsView#workflowCanvas,QPlainTextEdit#workflowParams,QTextEdit#reportText {{
        background:{r("field")};color:{r("ink")};border:1px solid {r("edge")};border-radius:16px;
        selection-background-color:{r("primary_bottom")};selection-color:{r("primary_ink")};
    }}
    QPlainTextEdit#workflowParams:focus,QPlainTextEdit#reportText:focus,QTextEdit#reportText:focus {{border:2px solid {named_focus};border-radius:16px;}}
    QGraphicsView#workflowCanvas {{background:{raised};border:1px solid {r("edge")};border-top-color:{r("highlight")};border-radius:16px;padding:7px;outline:0;}}
    QGraphicsView#workflowCanvas:focus {{border:2px solid {r("focus")};border-radius:16px;padding:6px;}}
    QGraphicsView#workflowCanvas QWidget#qt_scrollarea_viewport {{background:transparent;}}
    QLineEdit,QTextEdit,QPlainTextEdit {{placeholder-text-color:{r("muted")};}}
    QLineEdit:disabled,QTextEdit:disabled,QPlainTextEdit:disabled {{color:{r("disabled")};background:{raised};border:1px solid {r("edge")};border-radius:16px;}}
    QSpinBox,QDoubleSpinBox,QTimeEdit,QDateEdit,QDateTimeEdit {{background:{r("field")};color:{r("ink")};border:1px solid {r("edge")};border-radius:16px;padding:8px 32px 8px 10px;selection-background-color:{r("primary_bottom")};selection-color:{r("primary_ink")};}}
    QSpinBox:focus,QDoubleSpinBox:focus,QTimeEdit:focus,QDateEdit:focus,QDateTimeEdit:focus {{border:2px solid {r("focus")};}}
    QAbstractSpinBox:disabled {{background:{raised};color:{r("disabled")};}}
    QAbstractSpinBox::up-button,QAbstractSpinBox::down-button {{subcontrol-origin:border;width:28px;height:18px;border:0;background:transparent;}}
    QAbstractSpinBox::up-button {{subcontrol-position:top right;border-top-right-radius:14px;}}
    QAbstractSpinBox::down-button {{subcontrol-position:bottom right;border-bottom-right-radius:14px;}}
    QAbstractSpinBox::up-button:hover,QAbstractSpinBox::down-button:hover {{background:{hover};}}
    QAbstractSpinBox::up-arrow {{image:url("{up_arrow}");width:11px;height:7px;}}
    QAbstractSpinBox::down-arrow {{image:url("{arrow}");width:11px;height:7px;}}
    QAbstractSpinBox::up-arrow:disabled,QAbstractSpinBox::up-arrow:off {{image:url("{up_disabled}");}}
    QAbstractSpinBox::down-arrow:disabled,QAbstractSpinBox::down-arrow:off {{image:url("{arrow_disabled}");}}
    QComboBox {{padding:8px 34px 8px 10px;}}
    QComboBox::drop-down {{subcontrol-origin:padding;subcontrol-position:top right;width:30px;border:0;background:transparent;}}
    QComboBox::drop-down:hover,QComboBox::drop-down:on,QComboBox::drop-down:disabled {{border:0;background:transparent;}}
    QComboBox::down-arrow {{image:url("{arrow}");width:12px;height:8px;}}
    QComboBox::down-arrow:disabled {{image:url("{arrow_disabled}");width:12px;height:8px;}}
    QComboBox QAbstractItemView {{background:{raised};color:{r("ink")};border:1px solid {r("edge")};border-radius:12px;padding:4px;outline:0;selection-background-color:{r("primary_bottom")};selection-color:{r("primary_ink")};}}
    QComboBox QAbstractItemView::item {{padding:6px 9px;border:1px solid transparent;border-radius:8px;min-height:22px;}}
    QComboBox QAbstractItemView::item:hover,QComboBox QAbstractItemView::item:selected {{background:{selected};color:{r("nav_ink")};border:1px solid {r("focus")};border-radius:8px;}}
    QToolTip,QMenu {{background:{r("card")};color:{r("ink")};border:1px solid {r("edge")};border-radius:8px;}}
    QAbstractItemView,QListWidget,QListView,QTreeWidget,QTreeView,QListWidget#workflowParams {{background:{raised};alternate-background-color:{r("card_bottom")};color:{r("ink")};border:1px solid {r("edge")};border-radius:14px;outline:0;selection-background-color:{r("primary_bottom")};selection-color:{r("primary_ink")};}}
    QListWidget,QListView,QTreeWidget,QTreeView {{padding:5px;}}
    QListWidget:focus,QListView:focus,QTreeWidget:focus,QTreeView:focus,QListWidget#workflowParams:focus {{border:2px solid {r("focus")};border-radius:14px;}}
    QListWidget::item,QListView::item,QTreeWidget::item,QTreeView::item {{padding:7px 9px;border:1px solid transparent;border-radius:9px;min-height:20px;}}
    QListWidget::item:hover,QListView::item:hover,QTreeWidget::item:hover,QTreeView::item:hover {{background:{hover};color:{r("ink")};border:1px solid {r("edge")};}}
    QListWidget::item:selected,QListView::item:selected,QTreeWidget::item:selected,QTreeView::item:selected {{background:{selected};color:{r("nav_ink")};border:1px solid {r("focus")};border-radius:9px;}}
    QListWidget::item:selected:focus,QListView::item:selected:focus,QTreeWidget::item:selected:focus,QTreeView::item:selected:focus {{border:2px solid {r("focus")};border-radius:9px;}}
    QTableWidget,QTableWidget#eventTable,QTableView {{background:{r("card")};alternate-background-color:{r("raised_bottom")};color:{r("ink")};gridline-color:{r("edge")};border:1px solid {r("edge")};border-radius:22px;}}
    QTableWidget#eventTable:focus {{border:2px solid {named_focus};border-radius:22px;}}
    QHeaderView::section {{background:{raised};color:{r("ink")};border:0;border-bottom:1px solid {r("edge")};padding:7px;}}
    QTableWidget#eventTable QHeaderView {{background:transparent;border:0;}}
    QTableWidget#eventTable QHeaderView::section {{background:transparent;color:{r("muted")};border:0;border-bottom:1px solid {r("edge")};padding:7px;font-weight:600;}}
    QTableWidget::item:selected,QTableView::item:selected {{background:{r("primary_bottom")};color:{r("primary_ink")};}}
    QLabel:disabled {{color:{r("disabled")};}}
    QCheckBox {{background:transparent;color:{r("ink")};spacing:7px;border:1px solid transparent;border-radius:7px;padding:2px;}}
    QCheckBox:focus {{background:transparent;border:1px solid {r("focus")};border-radius:7px;}}
    QCheckBox::indicator {{width:17px;height:17px;background:{r("field")};border:1px solid {r("button_border")};border-radius:5px;}}
    QCheckBox::indicator:unchecked:hover {{border:1px solid {r("focus")};}}
    QCheckBox::indicator:checked {{background:{r("primary_bottom")};border:1px solid {r("focus")};border-radius:5px;image:url("{tick}");}}
    QCheckBox::indicator:unchecked:disabled {{background:{r("raised_bottom")};border:1px solid {r("edge")};}}
    QCheckBox::indicator:checked:disabled {{background:{r("raised_bottom")};border:1px solid {r("edge")};border-radius:5px;image:url("{tick_disabled}");}}
    QCheckBox:disabled {{color:{r("disabled")};}}
    QProgressBar {{background:{r("track")};color:{r("ink")};border:0;border-radius:5px;}}
    QProgressBar::chunk {{background:{r("graph_primary")};border-radius:5px;}}
    QScrollBar:vertical {{background:{scroll_track};width:8px;margin:3px 1px;border:0;border-radius:4px;}}
    QScrollBar:horizontal {{background:{scroll_track};height:8px;margin:1px 3px;border:0;border-radius:4px;}}
    QScrollBar::handle:vertical {{background:{scroll_thumb};border-radius:3px;min-height:25px;}}
    QScrollBar::handle:horizontal {{background:{scroll_thumb};border-radius:3px;min-width:25px;}}
    QScrollBar::handle:vertical:hover,QScrollBar::handle:horizontal:hover {{background:{scroll_hover};}}
    QScrollBar::handle:vertical:pressed,QScrollBar::handle:horizontal:pressed {{background:{r("focus")};}}
    QAbstractScrollArea::corner {{background:transparent;border:0;}}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;border:0;background:transparent;}}
    QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal {{width:0;border:0;background:transparent;}}
    QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical,QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal {{background:transparent;border:0;}}
    QListWidget:!focus,QTreeWidget:!focus,QTableWidget:!focus,QTableWidget#eventTable:!focus,QListWidget#workflowParams:!focus {{border-color:transparent;}}
    QLabel#chatEmptyTitle {{color:{r("ink")};font-size:19px;font-weight:600;background:transparent;}}
    QLabel#chatEmptyHint {{color:{r("muted")};font-size:13px;background:transparent;}}
    QWidget#chatEmptyCard {{background:transparent;border:none;}}
    QPushButton#micDock {{background:{button};color:{r("ink")};border:1px solid {r("button_border")};border-top-color:{r("highlight")};border-radius:20px;padding:4px;}}
    QPushButton#micDock:hover {{background:{hover};border:1px solid {r("focus")};border-radius:20px;}}
    QPushButton#micDock:pressed {{background:{r("pressed")};border:1px solid {r("focus")};border-radius:20px;}}
    QPushButton#micDock:focus {{border:2px solid {r("focus")};border-radius:20px;}}
    QPushButton#micDock[muted="true"] {{background:{_gradient(_mix(r("card_top"),r("red"),.09),_mix(r("card_bottom"),r("red"),.04))};color:{r("red")};border:1px solid {_mix(r("edge"),r("red"),.30)};border-radius:20px;}}
    QPushButton#micDock[muted="true"]:focus {{border:2px solid {r("focus")};border-radius:20px;}}
    QWidget#micDock[muted="true"] {{background:{_gradient(_mix(r("card_top"),r("red"),.09),_mix(r("card_bottom"),r("red"),.04))};border:1px solid transparent;border-radius:20px;}}
    QScrollArea#chatScroll,QWidget#chatCanvas,QWidget#chatRow,QScrollArea#chatScroll QWidget#qt_scrollarea_viewport {{background:transparent;border:none;}}
    QTextEdit#chat {{background:transparent;border:none;font-size:15px;}}
    QWidget#bubbleUser {{background:{user};border:1px solid transparent;border-radius:22px;}}
    QWidget#bubbleAssistant {{background:{assistant};border:1px solid transparent;border-radius:22px;}}
    QWidget#bubbleUser QLabel#bubbleText {{background:transparent;color:{r("user_ink")};}}
    QWidget#bubbleAssistant QLabel#bubbleText {{background:transparent;color:{r("assistant_ink")};}}
    QLabel#bubbleNameUser {{background:transparent;color:{r("user_label")};font-weight:700;}}
    QLabel#bubbleNameAssistant {{background:transparent;color:{r("assistant_label")};font-weight:700;}}
    QLabel#bubbleText {{font-size:15px;}}
    QWidget#bubbleUser {{border-bottom-right-radius:7px;}}
    QWidget#bubbleAssistant {{border-bottom-left-radius:7px;}}
    QWidget#chatEmptyCard QLabel#chatEmptyTitle {{color:{r("ink")};}}
    QLineEdit#homeCommand {{font-size:15px;padding:6px 14px;border-radius:20px;}}
    QLineEdit#homeCommand:focus {{border:2px solid {r("focus")};}}
    QWidget#commandDock QPushButton#accent {{border-radius:20px;padding:6px 16px;}}
    QWidget#commandDock QPushButton#accent:focus {{border:2px solid {r("focus")};}}
    QWidget#monitor QWidget#metric {{border-radius:15px;}}
    QWidget#heroCard QLabel#heroHint {{font-size:13px;}}
    QWidget#sidebar {{border-radius:0px;border:0px;border-bottom:1px solid transparent;}}
    QWidget#commandDock {{border-radius:0px;border:0px;border-top:1px solid transparent;}}
    """
    conversation=f"""
    QWidget#conversationCanvas,QWidget#conversationHero,QWidget#conversationChat,QWidget#conversationHeader,QWidget#conversationHistory,QWidget#conversationProfile {{background:transparent;border:none;}}
    QScrollArea#conversationHistoryScroll,QScrollArea#conversationHistoryScroll QWidget#qt_scrollarea_viewport,QScrollArea#conversationSidebarScroll,QScrollArea#conversationSidebarScroll QWidget#qt_scrollarea_viewport {{background:transparent;border:none;}}
    QWidget#conversationSidebar {{background:{_frost_gradient(((0,r("card_top")),(1,r("card_bottom"))),150)};border:none;border-right:1px solid transparent;border-radius:0px;}}
    QListView#requestHistoryList,QListView#requestHistoryList QWidget#qt_scrollarea_viewport {{background:transparent;border:none;}}
    QListView#requestHistoryList:focus {{border:1px solid {r("focus")};}}
    QWidget#conversationHero QLabel#heroHint {{font-size:13px;}}
    QFrame#transcriptTurn[speaker="user"] {{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 rgba(139,125,242,48),stop:1 rgba(135,130,234,16));border:1px solid transparent;border-left:3px solid #9989ed;border-radius:11px;}}
    QFrame#transcriptTurn[speaker="jar"] {{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 rgba(63,179,203,40),stop:1 rgba(77,166,209,14));border:1px solid transparent;border-left:3px solid #46bdcf;border-radius:11px;}}
    QLabel#transcriptText {{background:transparent;color:{r("ink")};font-size:16px;}}
    QLabel#transcriptNameUser {{background:transparent;color:{r("user_label")};font-size:15px;font-weight:700;}}
    QLabel#transcriptNameAssistant {{background:transparent;color:{_mix(r("assistant_label"),r("ink"),.20)};font-size:15px;font-weight:700;}}
    QPushButton#chatCopy {{background:transparent;border:1px solid transparent;border-radius:16px;padding:0;min-width:42px;min-height:42px;}}
    QPushButton#chatCopy:hover {{background:{_mix(r("card_top"),r("card_bottom"),.5)};border:1px solid {r("edge")};}}
    QPushButton#chatCopy:pressed {{background:{r("pressed")};border:1px solid {r("focus")};}}
    QPushButton#chatCopy:focus {{border:1px solid {r("focus")};background:{r("card_top")};}}
    """
    return flat_button_rims(sheet+(premium_panel_style() if premium_panels else "")+premium_control_style(premium_variant)+(premium_utility_style() if premium_utilities else "")+(modern_chrome_style() if premium_variant=="liquid" else "")+glass_toggle_style()+conversation)


def chat_html(log):
    out=[]
    for author,text in log:
        user=author=='user'
        align='right' if user else 'left'
        name='Вы' if user else 'JARVIS'
        bg=glass_role('user_bottom' if user else 'assistant_bottom')
        fg=glass_role('user_ink' if user else 'assistant_ink')
        label=glass_role('user_label' if user else 'assistant_label')
        msg=escape(text).replace('\n','<br>')
        # Keep short messages compact and let longer replies wrap on resize.
        width=min(88, max(35, 27+len(text)))
        gap=f'<td width="{100-width}%"></td>'
        cell=f'<td width="{width}%" bgcolor="{bg}" align="{align}" style="color:{fg}"><b style="color:{label}">{name}</b><br>{msg}</td>'
        row=gap+cell if user else cell+gap
        out.append(f'<table width="100%" cellspacing="6" cellpadding="10"><tr>{row}</tr></table>')
    return ''.join(out)

def refresh(ui):
    r=glass_role
    palette=ui.window.palette()
    for role,value in [
        ("Base","field"),("Text","ink"),("Window","bg"),("WindowText","ink"),
        ("PlaceholderText","muted"),("Highlight","primary_bottom"),("HighlightedText","primary_ink"),
        ("AlternateBase","raised_bottom"),("Button","button_bottom"),("ButtonText","ink"),
        ("ToolTipBase","card"),("ToolTipText","ink"),("Link","accent")]:
        palette.setColor(getattr(QPalette.ColorRole,role),QColor(r(value)))
    for role in ("Text","WindowText","ButtonText","PlaceholderText"):
        palette.setColor(QPalette.ColorGroup.Disabled,getattr(QPalette.ColorRole,role),QColor(r("disabled")))
    ui.window.setPalette(palette)
    # Match the compact ribbon to its lower-hero gradient position. This
    # removes the separate opaque rectangle without an expensive blur.
    ribbon_bg=_mix(r("card_top"),r("card_bottom"),.75)
    if ui.quick:ui.quick.setColor(QColor(ribbon_bg))
    if ui.orb:
        ui.orb.ribbon=(ribbon_bg,r("graph_primary"),r("graph_secondary"))
        ui.orb.update()
    glass_orb=getattr(ui,"glass_orb",None)
    if glass_orb is not None and hasattr(glass_orb,"set_theme"):
        glass_orb.set_theme(ui.preview_theme)
    for name in ("dashboard","glass_dashboard"):
        background=getattr(ui,name,None)
        if background is not None and hasattr(background,"invalidate_glass"):
            background.invalidate_glass()
    if hasattr(ui.chat,"set_messages"):
        ui.chat.set_messages(ui.chat_log)
    elif ui.chat_log:
        ui.chat.setHtml(chat_html(ui.chat_log))
    if ui.workflow_page:ui.workflow_page.recolor()
