"""One quiet, original JARVIS core: clean saturated fill + one soft highlight."""
from __future__ import annotations
import math
from time import monotonic
from PySide6.QtCore import QPointF,QRectF,Qt
from PySide6.QtGui import QColor,QImage,QLinearGradient,QRadialGradient,QPainter,QBrush,QPen

_BODY_RADIUS=.365
_MAX_PIXELS=768

def _mix(a,b,t):
    a,b=QColor(a),QColor(b)
    return QColor.fromRgbF(a.redF()*(1-t)+b.redF()*t,a.greenF()*(1-t)+b.greenF()*t,a.blueF()*(1-t)+b.blueF()*t)

def _colors(theme,glow,focus):
    # Reference themes have intentional visual families. Existing original
    # theme accents remain visible through an accent-mixing fraction.
    if theme=="blue":
        top,mid,base="#79e9fb","#338ef3","#3150cd"
    elif theme=="light":
        top,mid,base="#9dc9fa","#718cf1","#6953c7"
    else:
        top,mid,base="#a5ccff","#7887f6","#6950c8"
    return _mix(top,focus,.16),_mix(mid,glow,.14),_mix(base,glow,.11)

def make_core_image(theme,glow,focus,pixels):
    """One premultiplied circular image, no border, ring, particle, texture."""
    n=max(64,min(_MAX_PIXELS,int(pixels)))
    im=QImage(n,n,QImage.Format.Format_ARGB32_Premultiplied);im.fill(Qt.GlobalColor.transparent)
    p=QPainter(im);p.setRenderHint(QPainter.RenderHint.Antialiasing,True)
    # 2px padding avoids clipped antialiased edge on every DPI.
    rect=QRectF(2,2,n-4,n-4);top,mid,base=_colors(theme,glow,focus)
    fill=QLinearGradient(QPointF(n*.18,n*.04),QPointF(n*.82,n*.96))
    fill.setColorAt(0,top);fill.setColorAt(.49,mid);fill.setColorAt(1,base)
    p.setPen(Qt.PenStyle.NoPen);p.setBrush(QBrush(fill));p.drawEllipse(rect)
    # The sole optical accent is a broad, dim, feathered highlight inside
    # the upper-left portion. No streaks and no outer rim.
    highlight=QRadialGradient(QPointF(n*.32,n*.25),n*.44)
    for position,alpha in ((0,80),(.26,56),(.65,17),(1,0)):
        c=QColor("#ffffff");c.setAlpha(alpha);highlight.setColorAt(position,c)
    p.setBrush(QBrush(highlight));p.drawEllipse(rect);p.end()
    return im

def core_scale(state,phase,audio,motion_enabled,quality,pressed):
    # Slow idle breathing; states communicate through one pulse, not
    # additional symbols or noise. Static disabled/off means exact scale 1.
    if not motion_enabled:scale=1.
    else:
        active=state in ("listening","speaking","thinking","active","busy","responding")
        amount={"idle":.018,"listening":.038,"thinking":.026,"busy":.030,"speaking":.045,"responding":.045,"active":.035}.get(state,.018)
        low=.55 if quality=="low" else 1.
        energy=max(0.,min(1.,audio)) if active and math.isfinite(audio) else 0.
        scale=1+low*(amount*math.sin(phase)+(.030*energy if active else 0))
    return scale*(.973 if pressed else 1.)

class MinimalCoreRenderer:
    """1 bounded static cache; live frames draw one texture only, no timer."""
    def __init__(self):self.key=None;self.image=None;self.preparations=0
    def clear(self):self.key=None;self.image=None
    @property
    def retained_bytes(self):return 0 if self.image is None else self.image.sizeInBytes()
    def draw(self,p,width,height,dpr,theme,glow,focus,state,phase,audio,enabled,motion_enabled,quality,pressed):
        size=max(1.,min(width,height));radius=size*_BODY_RADIUS
        pixels=max(128,min(_MAX_PIXELS,round(radius*2*max(1.,dpr)*1.25)))
        # Quantize cache resolution, not widget geometry; no per-frame key change.
        pixels=min(_MAX_PIXELS,((pixels+63)//64)*64)
        key=(theme,str(glow),str(focus),pixels)
        if key!=self.key or self.image is None:
            self.clear();self.image=make_core_image(theme,glow,focus,pixels);self.key=key;self.preparations+=1
        factor=core_scale(state,phase,audio,motion_enabled and enabled,quality,pressed);d=2*radius*factor
        p.save()
        try:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,True)
            p.setOpacity(1. if enabled else .42)
            p.drawImage(QRectF((width-d)/2,(height-d)/2,d,d),self.image,QRectF(self.image.rect()))
        finally:p.restore()
        return radius*factor


# Character variant: retain original minimalist shaderless body and previous
# renderer for comparison. Three overlapping circular glass depths, two eyes.
from dataclasses import dataclass

_CHAR_RADIUS=.350
_CHAR_EXTENT=1.24
_EYE_INK="#10152e"

def _smooth(t):
    t=max(0.,min(1.,t));return t*t*(3-2*t)

def _gesture(t,start,length):
    if t<start or t>=start+length:return 0.
    return math.sin(math.pi*(t-start)/length)**2

@dataclass(frozen=True)
class CharacterPose:
    sway:float=0.
    bob:float=0.
    roll:float=0.
    yaw:float=0.
    focus_x:float=0.
    focus_y:float=0.
    eye_left:float=1.
    eye_right:float=1.
    face_opacity:float=1.
    stretch_x:float=1.
    stretch_y:float=1.

def _looking_gaze(t):
    """One brief visual glance sequence; not an operation or search status.
    Short eased saccades alternate with perceptible holds and settle neutral.
    """
    points=((0.,0.,0.),(.16,.184,-.060),(.62,.184,-.060),(.79,-.188,.008),
            (1.24,-.188,.008),(1.40,.025,-.155),(1.82,.025,-.155),
            (1.99,.145,.066),(2.37,.145,.066),(2.62,0.,0.))
    if t<=points[0][0] or t>=points[-1][0]:return 0.,0.
    for a,b in zip(points,points[1:]):
        if a[0]<=t<=b[0]:
            f=_smooth((t-a[0])/(b[0]-a[0]))
            return a[1]+(b[1]-a[1])*f,a[2]+(b[2]-a[2])*f
    return 0.,0.

def character_pose(state,t,phase,audio,quality):
    """Deterministic bounded expression target, no timer or audio access."""
    t=max(0.,t);energy=max(0.,min(1.,audio))
    low=quality=="low"
    if state=="idle":
        cycle=t%15.
        blink=max(_gesture(cycle,1.0,.24),_gesture(cycle,7.8,.24))
        wink=_gesture(cycle,2.25,.33)
        if low:return CharacterPose(eye_left=1-.88*blink,eye_right=1-.88*blink)
        dance=0.;sway=bob=roll=0.;sx=sy=1.
        if 3.15<=cycle<4.55:
            progress=(cycle-3.15)/1.4;envelope=math.sin(math.pi*progress)**2
            dance=envelope*math.sin(4*math.pi*progress)
            beat=math.cos(4*math.pi*progress)
            sway=.040*dance;bob=-.020*envelope*(1-beat);roll=7*dance
            # Wide on a landing, tall while lifting. Smooth start/end and
            # center pivot, approximate volume conservation, only in dance.
            elastic=.108*envelope*beat
            sx=1+elastic;sy=1-.82*elastic
        yaw=0.
        if 5.30<=cycle<7.05:
            a=(cycle-5.30)/1.75;yaw=math.tau*_smooth(a)
            roll+=13*math.sin(yaw);bob-=.022*math.sin(math.pi*a)
        face=max(0.,min(1.,math.cos(yaw)*3.5)) if yaw else 1.
        gx,gy=_looking_gaze(cycle-8.60)
        return CharacterPose(sway,bob,roll,yaw,gx,gy,1-.88*max(blink,wink),1-.88*blink,face,sx,sy)
    ramp=_smooth(t/.3);blink=_gesture(t%5.,3.65,.20)
    if state=="command_listening":
        # Only a host-admitted wake/follow-up window enters this pose. PETAL
        # leans attentively forward and makes a soft two-beat nod: the body
        # stretches a little, eyes stay centered and alert, audio adds energy.
        # No new ring, marker, texture, particles, or independent animation.
        if quality=="off":return CharacterPose()
        gain=.48 if low else 1.
        cycle=t%1.8
        beat=max(_gesture(cycle,.06,.43),.57*_gesture(cycle,.52,.38))
        focus=ramp*(1-.16*beat)
        lift=gain*ramp*(.25+.50*energy+.25*beat)
        blink=_gesture(t%5.2,4.05,.16)
        eyes=(1+.24*focus)*(1-.87*blink)
        return CharacterPose(0.,-.032*lift,0.,0.,0.,-.065*focus,
            eyes,eyes,1.,1. if low else 1-.025*lift,1. if low else 1+.041*lift)
    if state=="listening":
        return CharacterPose(0.,-.015*ramp*energy,0.,0.,0.,-.018*ramp,(1+.17*ramp)*(1-.89*blink),(1+.17*ramp)*(1-.89*blink),1.)
    if state in ("thinking","busy"):
        # A quick right/up look, then left and up with small holds. Repeat
        # only after a neutral pause; this is expressive thinking, not browsing.
        gx,gy=_looking_gaze((t%4.8)-.22);gain=.45 if low else 1.
        return CharacterPose(0.,0.,2.5*gx/.184*(.6 if low else 1),0.,gx*gain,gy*gain,.90*(1-.88*blink),.98*(1-.88*blink),1.)
    if state in ("speaking","active","responding"):
        beat=math.sin(phase*2);gain=.55 if low else 1.
        return CharacterPose(.018*gain*ramp*beat,-.026*gain*ramp*(.45+.55*energy)*(.5+.5*beat),3.0*gain*ramp*beat,0.,0.,.006*ramp,
            (.94+.07*beat)*(1-.87*blink),(.94+.07*beat)*(1-.87*blink),1.)
    return CharacterPose()

MASCOT_SLEEP_SECONDS=120.

class MascotIdlePolicy:
    """Session-local inactivity clock; no timer, external access or history.

    Host notes meaningful activity (not incidental pointer movement) and
    observes the truthful assistant state. Active/non-idle states cannot sleep.
    """
    def __init__(self,clock=monotonic):
        self.clock=clock;self.last_activity=None;self.note_activity()
    def _now(self):
        try:
            value=float(self.clock())
            return value if math.isfinite(value) else None
        except (TypeError,ValueError,OverflowError,RuntimeError):return None
    def note_activity(self):self.last_activity=self._now()
    def observe(self,state):
        now=self._now()
        if now is None:self.last_activity=None;return 0.
        if state!="idle" or self.last_activity is None or now<self.last_activity:
            self.last_activity=now;return 0.
        return now-self.last_activity


def mascot_should_sleep(idle_seconds):
    try:value=float(idle_seconds)
    except (TypeError,ValueError,OverflowError):return False
    return math.isfinite(value) and value>=MASCOT_SLEEP_SECONDS


def winter_gesture(t,quality):
    """Occasional bounded winter-only idle gestures; never real cold/distress."""
    if quality in ("low","off"):return None
    cycle=max(0.,t)%45.
    if 16.15<=cycle<17.45:return "shiver"
    if 31.05<=cycle<32.35:return "shake"
    return None


def winter_character_pose(state,t,phase,audio,quality,winter=False):
    """Sleeping and seasonal visual target; neutral behavior otherwise exact."""
    if state=="sleeping":
        # Relax both eyes into calm small horizontal capsules. A gentle
        # 4-second breath has no impact on the truthful microphone cue.
        breath=math.sin(max(0.,t)*math.tau/4.2) if quality not in ("low","off") else 0.
        return CharacterPose(bob=-.008*breath,eye_left=.12,eye_right=.12,stretch_x=1+.008*breath,stretch_y=1-.006*breath)
    gesture=winter_gesture(t,quality) if winter and state=="idle" else None
    if gesture is None:return character_pose(state,t,phase,audio,quality)
    cycle=t%45.;start=16.15 if gesture=="shiver" else 31.05
    u=max(0.,min(1.,(cycle-start)/1.3));envelope=math.sin(math.pi*u)**2
    if gesture=="shiver":
        # Tiny higher frequency wiggle with relaxed attentive eyes.
        tremble=math.sin(8*math.pi*u)*envelope
        return CharacterPose(sway=.023*tremble,bob=-.008*envelope,roll=2.5*tremble,eye_left=1-.12*envelope,eye_right=1-.12*envelope,stretch_x=1+.018*envelope,stretch_y=1-.014*envelope)
    # Three playful side-to-side shake-off beats; keep the circle and eyes
    # inside the same interactive hit geometry, with no extra textures.
    shake=math.sin(6*math.pi*u)*envelope;bounce=math.cos(6*math.pi*u)*envelope
    return CharacterPose(sway=.045*shake,bob=-.018*envelope,roll=8.*shake,eye_left=1-.10*envelope,eye_right=1-.10*envelope,stretch_x=1+.045*bounce,stretch_y=1-.038*bounce)


class CharacterMotion:
    """Driven only by the existing owner tick; smooth target transitions."""
    _RETURN_S=.24
    _EYES_S=.16
    def __init__(self):self.reset()
    def advance(self,state,dt,phase,audio,quality,winter=False,asleep=False,command_capture=False):
        state="command_listening" if state=="listening" and command_capture and quality!="off" else state
        state="sleeping" if state=="idle" and asleep and quality!="off" else state
        prev=self.pose
        if state!=self.state:
            self.state=state;self.elapsed=0.
            # A user can engage PETAL at any frame of its playful idle spin.
            # Return by the shortest angular path instead of teleporting the
            # face from the rear of the disc. Repeated state changes must not
            # restart this already-in-flight return.
            angle=math.atan2(math.sin(prev.yaw),math.cos(prev.yaw))
            if self._return_start is None and abs(angle)>1e-6:
                self._return_start=angle;self._return_elapsed=0.
            self._eye_start=(prev.eye_left,prev.eye_right);self._eye_elapsed=0.
        dt=min(.1,max(0.,dt));self.elapsed+=dt
        target=winter_character_pose(state,self.elapsed,phase,audio,quality,winter);amount=min(1.,dt*14.)
        self.gesture="command_listening" if state=="command_listening" else "sleep" if state=="sleeping" else winter_gesture(self.elapsed,quality) if winter and state=="idle" else None
        # Yaw is already continuous within turn, avoid interpolation across
        # the 2pi-to-zero reset. Its eye projection/opacity has a zero seam.
        names=("sway","bob","roll","stretch_x","stretch_y")
        pairs={name:getattr(prev,name)+(getattr(target,name)-getattr(prev,name))*amount for name in names}
        # Snap subpixel residual deformation to exact neutral. Avoid holding
        # an asymptotic float remainder forever after the dance.
        for name in ("stretch_x","stretch_y"):
            if abs(pairs[name]-getattr(target,name))<1e-6:pairs[name]=getattr(target,name)
        # Eyes can dart faster than the elastic body, but state changes still
        # ease rather than jump; the gaze target already smooths each saccade.
        eye_amount=min(1.,dt*24.)
        for name in ("focus_x","focus_y"):
            pairs[name]=getattr(prev,name)+(getattr(target,name)-getattr(prev,name))*eye_amount
        yaw=target.yaw;face=target.face_opacity
        if self._return_start is not None:
            self._return_elapsed+=dt
            f=_smooth(self._return_elapsed/self._RETURN_S)
            yaw=self._return_start*(1.-f)
            # The eyes remain on the turning front surface. Visibility follows
            # projection continuously, including after an interrupted rear turn.
            face=max(0.,min(1.,math.cos(yaw)*3.5))
            if self._return_elapsed>=self._RETURN_S:
                self._return_start=None;yaw=target.yaw;face=target.face_opacity
        left,right=target.eye_left,target.eye_right
        if self._eye_start is not None:
            self._eye_elapsed+=dt;f=_smooth(self._eye_elapsed/self._EYES_S)
            left=self._eye_start[0]+(left-self._eye_start[0])*f
            right=self._eye_start[1]+(right-self._eye_start[1])*f
            if self._eye_elapsed>=self._EYES_S:self._eye_start=None
        self.pose=CharacterPose(yaw=yaw,eye_left=left,eye_right=right,face_opacity=face,**pairs)
    def reset(self):
        self.state=None;self.elapsed=0.;self.pose=CharacterPose()
        self._return_start=None;self._return_elapsed=0.
        self._eye_start=None;self._eye_elapsed=0.;self.gesture=None

def make_character_image(theme,glow,focus,pixels):
    """One cache: two translucent back petals then the exact minimalist body."""
    n=max(64,min(_MAX_PIXELS,int(pixels)));im=QImage(n,n,QImage.Format.Format_ARGB32_Premultiplied);im.fill(Qt.GlobalColor.transparent)
    p=QPainter(im);p.setRenderHint(QPainter.RenderHint.Antialiasing,True);p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,True)
    radius=(n-4)/(2*_CHAR_EXTENT);center=QPointF(n/2,n/2)
    top,mid,base=_colors(theme,glow,focus)
    p.setPen(Qt.PenStyle.NoPen)
    # Offset left-up and right-down glass petals; they overlap continuously,
    # no orbit, no disconnected dot. Translucent gradient catches light.
    for dx,dy,rr,c1,c2,a1,a2 in ((-.158,-.092,1.01,top,base,78,45),(.155,.085,.98,mid,_mix(focus,base,.4),75,45)):
        cc=QPointF(center.x()+dx*radius,center.y()+dy*radius);r=rr*radius
        gradient=QLinearGradient(QPointF(cc.x()-r*.6,cc.y()-r),QPointF(cc.x()+r*.7,cc.y()+r))
        c=QColor(c1);c.setAlpha(a1 if theme!="light" else a1-12);gradient.setColorAt(0,c)
        c=QColor(c2);c.setAlpha(a2 if theme!="light" else a2-8);gradient.setColorAt(1,c)
        edge=QColor(focus);edge.setAlpha(58 if theme!="light" else 48)
        p.setPen(QPen(edge,max(.65,n*.002)));p.setBrush(QBrush(gradient));p.drawEllipse(cc,r,r)
    # Main disc is rendered by .29 exact gradient/highlight function, then
    # composed once into the bounded texture. Its visible design stays clean.
    body=make_core_image(theme,glow,focus,round(radius*2)+4)
    p.drawImage(QRectF(center.x()-radius,center.y()-radius,2*radius,2*radius),body,QRectF(2,2,body.width()-4,body.height()-4))
    p.end();return im

class CharacterCoreRenderer(MinimalCoreRenderer):
    """One bounded texture cache with the same animated vector eyes for every form."""
    def draw(self,p,width,height,dpr,theme,glow,focus,state,phase,audio,enabled,motion_enabled,quality,pressed,pose=None,mascot="sphere"):
        size=max(1.,min(width,height));radius=size*_CHAR_RADIUS
        extent=radius*_CHAR_EXTENT
        pixels=max(128,min(_MAX_PIXELS,round(extent*2*max(1.,dpr)*1.25)))
        pixels=min(_MAX_PIXELS,((pixels+63)//64)*64)
        from .appearance_choices import normalize_mascot
        from .qt_mascot_shapes import eye_layout,make_shape_image
        mascot=normalize_mascot(mascot)
        key=(theme,str(glow),str(focus),pixels) if mascot=="sphere" else (theme,str(glow),str(focus),pixels,mascot)
        if key!=self.key or self.image is None:
            self.clear()
            self.image=make_character_image(theme,glow,focus,pixels) if mascot=="sphere" else make_shape_image(mascot,pixels)
            self.key=key;self.preparations+=1
        eye_y,eye_spread=eye_layout(mascot)
        motion=motion_enabled and enabled
        if not motion or pose is None:pose=CharacterPose()
        factor=core_scale(state,phase,audio,motion,quality,pressed);r=radius*factor
        sx=max(.88,min(1.12,pose.stretch_x));sy=max(.88,min(1.12,pose.stretch_y))
        # A deformation must not expand the rear petals beyond the unchanged
        # .46*size owner hit circle. Bound the complete transformed exterior,
        # including bob/sway. Non-deformed poses retain exactly the old radius.
        deformed=abs(sx-1)>1e-6 or abs(sy-1)>1e-6
        if deformed:
            bound=1.20*max(sx,sy)+math.hypot(pose.sway,pose.bob)
            r=min(r,size*.453/bound)
        p.save()
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing,True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,True)
            p.setOpacity(1. if enabled else .42)
            p.translate(width/2+pose.sway*r,height/2+pose.bob*r)
            # Large high-DPI affine transforms can dominate the paint budget.
            # Keep elastic geometry and gaze; gradually drop only dance roll
            # above 1000 physical side pixels, no effect on normal/neutral.
            roll=pose.roll
            if deformed:roll*=1-_smooth((size*dpr-1000)/300)
            if abs(roll)>1e-6:p.rotate(roll)
            if deformed:p.scale(sx,sy)
            # All rear and body layers follow the same elastic center pivot.
            # Neutral and y-axis spin retain the physically circular shape.
            d=2*r*_CHAR_EXTENT
            p.drawImage(QRectF(-d/2,-d/2,d,d),self.image,QRectF(self.image.rect()))
            projection=math.cos(pose.yaw);front=pose.face_opacity
            if front>.005:
                p.setPen(Qt.PenStyle.NoPen)
                p.setOpacity((1. if enabled else .42)*front)
                p.setBrush(QColor(_EYE_INK))
                eye_width=.11*r*max(.34,abs(projection))
                shift=.11*r*math.sin(pose.yaw)
                for side,opened in ((-1,pose.eye_left),(1,pose.eye_right)):
                    x=side*eye_spread*r*projection+shift+pose.focus_x*r
                    y=eye_y*r+pose.focus_y*r
                    h=max(.020*r,.20*r*opened)
                    w=eye_width*(1.+.12*(1.-min(1.,opened)))
                    rect=QRectF(x-w/2,y-h/2,w,h)
                    p.setBrush(QColor(_EYE_INK));p.drawRoundedRect(rect,min(w,h)/2,min(w,h)/2)
        finally:p.restore()
        return r*max(sx,sy) if deformed else r
