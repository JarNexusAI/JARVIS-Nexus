"""Native Qt minimal live core, with legacy exact PNG renderer retained.

Black-screen (dark/blue) and white-multiply (light) equivalents are converted
once into alpha layers, so the QWidget can blend into arbitrary parent glass
surfaces without an opaque image rectangle. No per-frame decoding or image
processing. Animation rotates a feathered cached interior independently of the exact rim.
A small cached caustic texture adds flowing light without processing pixels per frame.
"""
from collections import deque
from math import hypot, sin, cos, tau, ceil, isfinite
import os
from pathlib import Path
from time import perf_counter

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPalette, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QAbstractButton, QSizePolicy
from shiboken6 import isValid

_ASSET = Path(__file__).resolve().parent.parent / "assets" / "jarvis-reference-orb.png"
from .qt_render_policy import ORB_INTERVALS as _QUALITY
_ACTIVE = {"listening", "thinking", "speaking", "active", "busy"}
_LIGHT = {"light", "b_light", "white", "ice", "glass_light", "glass-light"}
_BLUE = {"blue", "nexus", "glass_blue", "glass-blue", "b_blue"}
# Idle is slow and graceful; listening responds to energy, speaking flows
# more strongly, and busy/thinking is a measured independent rotation.
# Keep the exact stationary rim at the full asset resolution. Only the
# feathered moving interior is bounded above normal desktop/DPI sizes.
_MAX_INTERIOR_PIXELS = 1152
_MOTION = {
    "idle": (9., 9.0, .36),
    "listening": (16., 4.0, .57),
    "active": (18., 3.5, .62),
    "speaking": (25., 3.0, .84),
    "thinking": (13., 5.0, .62),
    "busy": (19., 4.5, .68),
}


def _motion_layers(pixmap):
    """Feather the interior, preserving the original rim and source asset.

    Alpha of the stationary layer is solved for normal source-over composition,
    so the original reference is recovered at a zero rotation. Both returned
    pixmaps are precomputed on asset-size/theme changes, not each frame.
    """
    import numpy as np
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    h, w = image.height(), image.width()
    stride = image.bytesPerLine()
    pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(h, stride)[:, :w * 4].reshape(h, w, 4).astype(np.float32)
    # ARGB32 premultiplied, native Windows little-endian BGRA.
    yy, xx = np.ogrid[:h, :w]
    radial = np.hypot((xx-(w-1)/2)/(.418*w), (yy-(h-1)/2)/(.418*h))
    t = np.clip((.94-radial)/.26, 0, 1)
    m = (t*t*(3-2*t))[..., None].astype(np.float32)
    a = pixels[..., 3:4]/255.
    denom = 1-a*m
    rim_scale = np.divide(1-m, denom, out=np.zeros_like(denom), where=denom>1e-6)
    def make(scale, cap=None):
        result = np.rint(np.clip(pixels*scale,0,255)).astype(np.uint8)
        qi = QImage(result.tobytes(), w,h,w*4,QImage.Format.Format_ARGB32_Premultiplied)
        if cap and max(w,h)>cap:
            return QPixmap.fromImage(qi.scaled(cap,cap,Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))
        return QPixmap.fromImage(qi.copy())
    return make(rim_scale), make(m,_MAX_INTERIOR_PIXELS)


def _caustic_pixmap(tint, accent):
    """A small cached curved highlight, fully transparent before the rim."""
    import numpy as np
    n=256
    y,x=np.mgrid[-1:1:complex(0,n),-1:1:complex(0,n)]
    radius=np.hypot(x,y)
    fade=np.clip((.78-radius)/.24,0,1)
    fade*=fade*(3-2*fade)
    q=x-.2*np.sin(4*y)-.45*y+.06
    first=np.exp(-(q/.12)**2-((y+.10)/.72)**2)*fade
    second=np.exp(-((q+.27)/.17)**2-((y-.10)/.62)**2)*fade
    a=24*first+15*second
    color1=QColor(tint);color2=QColor(accent)
    c1=np.array([color1.red(),color1.green(),color1.blue()])
    c2=np.array([color2.red(),color2.green(),color2.blue()])
    weights=(24*first)[...,None]
    other=(15*second)[...,None]
    rgb=np.divide(c1*weights+c2*other,a[...,None],out=np.zeros((n,n,3)),where=a[...,None]>0)
    pixels=np.rint(np.concatenate((rgb,a[...,None]),axis=-1)).astype(np.uint8)
    image=QImage(pixels.tobytes(),n,n,n*4,QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(image.copy())



def _rgba_layer(image, light):
    """Represent screen/multiply on dark/light backgrounds using normal alpha.

    For dark, black is alpha zero and original emission is preserved over black.
    For light, the inverse/hue-180 effect is calculated as a complementary ink
    layer; white is alpha zero and original contrast is preserved over white.
    Normal premultiplied alpha composition avoids background-dependent Qt
    Screen/Multiply behavior across native backing stores.
    """
    import numpy as np

    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    h, w = image.height(), image.width()
    pixels = np.frombuffer(image.bits(), dtype=np.uint8).reshape(h, image.bytesPerLine())
    rgb = pixels[:, :w * 4].reshape(h, w, 4)[:, :, :3].astype(np.float32) / 255
    # Remove near-black compression/noise so the entire surrounding area is clear.
    rgb = np.clip((rgb - .018) / .982, 0, 1)
    if light:
        # CSS invert(1) hue-rotate(180deg), expressed as ink on white.
        luma = np.sum(rgb * np.array([.213, .715, .072], dtype=np.float32), axis=2, keepdims=True)
        ink = np.clip(2 * luma - rgb, 0, 1)
        alpha = ink.max(axis=2, keepdims=True)
        colors = 1 - np.divide(ink, alpha, out=np.zeros_like(ink), where=alpha > 0)
    else:
        alpha = rgb.max(axis=2, keepdims=True)
        colors = np.divide(rgb, alpha, out=np.zeros_like(rgb), where=alpha > 0)
    rgba = np.rint(np.concatenate((colors, alpha), axis=2) * 255).astype(np.uint8)
    result = QImage(rgba.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888)
    return result.copy().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


class LegacyGlassOrb(QAbstractButton):
    """Responsive and keyboard-accessible central orb. Click toggling is external.

    API: inherited clicked(bool), set_state(str), set_audio_level(float 0..1),
    set_theme(str), set_animation_quality(str). sync(active,bands), cost are
    convenient compatibility hooks for UI animation telemetry.
    """
    _layers = {}
    _source_loaded = False
    _source_image = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Голосовой помощник JARVIS")
        self.setAccessibleDescription("Нажмите, чтобы вызвать голосового помощника")
        self.setToolTip("Вызвать JARVIS")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(120, 120)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAutoFillBackground(False)
        self._theme = "dark"
        self._legacy_light = False
        self._glow_tint = "#7468df"
        self._focus_tint = "#6bbce9"
        self._no_render = os.environ.get("JARVIS_QT_NO_RENDER") == "1"
        self._observed_window = None
        self._state = "idle"
        self._quality = "auto"
        self._audio = 0.0
        self._smooth_audio = 0.0
        self._phase = 0.0
        self._motion_phase = 0.0
        self._motion_angle = 0.0
        self._motion_sheen = 0.0
        self._motion_key = None
        self._motion_pixmaps = None
        self._caustic_key = None
        self._caustic = None
        self._last_tick = perf_counter()
        self._cached_key = None
        self._pixmap = None
        self.cost = deque(maxlen=480)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._timer.setInterval(_QUALITY[self._quality])

    def sizeHint(self):
        return QSize(330, 330)

    def minimumSizeHint(self):
        return QSize(120, 120)

    def set_theme(self, value):
        value = str(value).strip().lower()
        key = "light" if value in _LIGHT else ("blue" if value in _BLUE else "dark")
        glow = "#b6a0f4" if key == "light" else ("#378ef4" if key == "blue" else "#7468df")
        focus = "#436aaf" if key == "light" else "#6bbce9"
        try:
            from . import qt_colors
            if value not in _LIGHT | _BLUE | {"dark", "b_dark", "glass_dark", "glass-dark"}:
                key = "light" if qt_colors.glass_role("light") else "dark"
            glow = qt_colors.glass_role("shine")
            focus = qt_colors.glass_role("focus")
        except (ImportError, KeyError, AttributeError, TypeError):
            if value not in _LIGHT | _BLUE | {"dark", "b_dark", "glass_dark", "glass-dark"}:
                background = self.palette().color(QPalette.ColorRole.Window)
                key = "light" if background.lightnessF() > .62 else "dark"
                glow = "#b6a0f4" if key == "light" else "#7468df"
                focus = "#436aaf" if key == "light" else "#6bbce9"
        # Modern named light accents now use dark glass, while the legacy
        # standalone explicit light/white aliases keep their original alpha
        # composition. PETAL still uses its light body family independently.
        legacy_light = key == "light"
        if value in {"b_light", "ice"}:
            try:legacy_light = bool(qt_colors.glass_role("light"))
            except (NameError, AttributeError, KeyError, TypeError):pass
        if (self._theme, self._glow_tint, self._focus_tint, self._legacy_light) != (key, glow, focus, legacy_light):
            if self._legacy_light != legacy_light:
                self._cached_key = None
            self._theme, self._glow_tint, self._focus_tint, self._legacy_light = key, glow, focus, legacy_light
            self.update()

    def set_state(self, value):
        value = str(value or "idle").strip().lower()
        if value not in _ACTIVE | {"idle", "disabled", "muted"}:
            value = "idle"
        if value != self._state:
            self._state = value
            self._sync_timer()
            self.update()
        elif not self._timer.isActive() and not self._no_render and self._quality != "off":
            self._sync_timer()

    def set_audio_level(self, value):
        try:
            value = float(value)
            if not 0 <= value <= 1:
                value = min(1, max(0, value)) if value == value else 0
        except (TypeError, ValueError):
            value = 0
        self._audio = value
        if self._quality == "off":
            self._smooth_audio = value

    def set_animation_quality(self, value):
        quality = str(value).strip().lower()
        if quality not in _QUALITY:
            quality = "auto"
        if self._quality != quality:
            self._quality = quality
            self._sync_timer()
            self.update()

    def sync(self, active, bands=()):
        """Compatibility with prior painted orb update loop; no duplicate timer."""
        was_active = self._state in _ACTIVE
        if active and not was_active:
            self.set_state("active")
        elif not active and was_active:
            self.set_state("idle")
        try:
            values = [float(x) for x in bands]
            self.set_audio_level((sum(x*x for x in values) / len(values)) ** .5 if values else 0)
        except (TypeError, ValueError, OverflowError):
            self.set_audio_level(0)
        return was_active != bool(active)

    def _sync_timer(self):
        interval = _QUALITY[self._quality]
        visible = self.isVisible() and not self.window().isMinimized()
        if self._no_render or not interval or not visible or not self.isEnabled() or self._state in {"disabled", "muted"}:
            self._timer.stop()
            if self._no_render or not interval or not self.isEnabled() or self._state in {"disabled","muted"}:
                self._motion_angle=0.
                self._motion_sheen=0.
            if self._no_render or not interval:
                # Explicit static/reduced mode has no use for animated textures.
                # Keep the pristine original pixmap for immediate static paint.
                self._motion_key=None
                self._motion_pixmaps=None
                self._caustic_key=None
                self._caustic=None
            return
        if self._timer.interval() != interval:
            self._timer.setInterval(interval)
        if not self._timer.isActive():
            self._last_tick = perf_counter()
            self._timer.start()

    def showEvent(self, event):
        super().showEvent(event)
        window = self.window()
        observed=getattr(self,"_observed_window",None)
        if window is not observed and isValid(window):
            if observed is not None and isValid(observed):
                observed.removeEventFilter(self)
            self._observed_window = window
            window.installEventFilter(self)
        if hasattr(self,"_timer") and isValid(self._timer):
            self._sync_timer()

    def hideEvent(self, event):
        timer=getattr(self,"_timer",None)
        if timer is not None and isValid(timer):timer.stop()
        super().hideEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        # Window state changes can arrive for a child in a native backing store.
        if hasattr(self, "_timer"):
            self._sync_timer()

    def eventFilter(self, watched, event):
        if not isValid(self):return False
        timer=getattr(self,"_timer",None)
        if watched is getattr(self,"_observed_window",None) and timer is not None and isValid(timer) and event.type() in {QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.WindowStateChange}:
            if event.type() == QEvent.Type.Hide:
                timer.stop()
            else:
                self._sync_timer()
        return super().eventFilter(watched, event)

    def _tick(self):
        if self._no_render or self._quality == 'off' or not self.isVisible() or not self.isEnabled() or self.window().isMinimized() or self._state in {'disabled','muted'}:
            self._timer.stop()
            return
        now = perf_counter()
        dt = min(.1, max(0, now - self._last_tick))
        self._last_tick = now
        active = self._state in _ACTIVE
        self._phase = (self._phase + dt * tau / (2.2 if active else 6.0)) % tau
        target = self._audio if active else 0
        self._smooth_audio += (target - self._smooth_audio) * min(1, dt * 10)
        amplitude, period, sheen = _MOTION.get(self._state, _MOTION["idle"])
        # Time-continuous, angle/amplitude eased when state changes: no visual
        # snap and no extra animation timer. Low quality reduces excursion.
        low = .65 if self._quality == "low" else 1.
        self._motion_phase = (self._motion_phase + dt*tau/period) % tau
        angle = low*(amplitude+8*self._smooth_audio)*sin(self._motion_phase)
        self._motion_angle += (angle-self._motion_angle)*min(1,dt*5)
        target_sheen=low*min(1,sheen+.21*self._smooth_audio)
        self._motion_sheen += (target_sheen-self._motion_sheen)*min(1,dt*5)
        self.update()

    @classmethod
    def _layer(cls, light):
        if light in cls._layers:
            return cls._layers[light]
        if not cls._source_loaded:
            cls._source_loaded = True
            image = QImage(str(_ASSET))
            if not image.isNull():
                cls._source_image = image.scaled(1024, 1024, Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation)
        if cls._source_image is None:
            cls._layers[light] = None
        else:
            try:
                cls._layers[light] = _rgba_layer(cls._source_image, light)
            except (ImportError, ValueError, RuntimeError, TypeError):
                cls._layers[light] = None
        return cls._layers[light]

    def _asset_pixmap(self, logical_size):
        # Cache once per logical widget size + DPR + light variant. Pulse is a
        # transform of the cached high-resolution image, not a new resize.
        dpr = min(3., max(1., self.devicePixelRatioF()))
        pixels = min(1536, max(64, int(logical_size * dpr * 1.12 + .5)))
        key = (self._legacy_light, pixels)
        if key != self._cached_key:
            # Drop stale animated layers before allocating a new size/variant,
            # not after the expensive split (avoid double-sized transient cache).
            self._motion_key=None
            self._motion_pixmaps=None
            layer = self._layer(key[0])
            self._pixmap = None if layer is None else QPixmap.fromImage(layer.scaled(
                pixels, pixels, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
            self._cached_key = key
        return self._pixmap

    def _interior_pixmaps(self, pixmap):
        if self._motion_key != self._cached_key:
            try:
                self._motion_pixmaps = _motion_layers(pixmap)
            except (ImportError, ValueError, RuntimeError, TypeError, MemoryError):
                self._motion_pixmaps = None
            self._motion_key = self._cached_key
        return self._motion_pixmaps

    def _paint_interior(self, painter, pixmap, rect, center, radius):
        pair=self._interior_pixmaps(pixmap)
        if pair is None:
            painter.drawPixmap(rect,pixmap,QRectF(pixmap.rect()))
            return
        rim,inner=pair
        painter.drawPixmap(rect,rim,QRectF(rim.rect()))
        painter.save()
        painter.translate(center)
        painter.rotate(self._motion_angle)
        local=QRectF(-rect.width()/2,-rect.height()/2,rect.width(),rect.height())
        painter.drawPixmap(local,inner,QRectF(inner.rect()))
        painter.restore()
        # This is a premasked texture, not a new blur or pixel filter.
        # Its radius is well inside the existing glass boundary.
        key=(self._glow_tint,self._focus_tint)
        if self._caustic_key != key:
            try:
                self._caustic = _caustic_pixmap(*key)
            except (ImportError,ValueError,RuntimeError,TypeError,MemoryError):
                self._caustic=None
            self._caustic_key=key
        if self._caustic is not None and self._motion_sheen>.01:
            painter.save()
            painter.translate(center)
            painter.rotate(-28 + 18*sin(self._motion_phase) - .4*self._motion_angle)
            painter.setOpacity(self._motion_sheen*(.75+.25*cos(self._motion_phase)))
            bounds=QRectF(-radius,-radius,2*radius,2*radius)
            painter.drawPixmap(bounds,self._caustic,QRectF(self._caustic.rect()))
            painter.restore()

    def _fallback(self, painter, center, radius, active):
        # Native, graceful fallback if an asset is unavailable, never an empty UI.
        body = QRadialGradient(center - QPointF(radius*.24, radius*.3), radius*1.55)
        if self._legacy_light:
            body.setColorAt(0, QColor(255, 255, 255, 190))
            body.setColorAt(.65, QColor(122, 178, 220, 85))
            body.setColorAt(1, QColor(71, 94, 179, 155))
        else:
            body.setColorAt(0, QColor(120, 205, 254, 130))
            body.setColorAt(.55, QColor(30, 40, 88, 120))
            body.setColorAt(1, QColor(52, 28, 125, 170))
        painter.setBrush(body)
        painter.setPen(QPen(QColor(145, 214, 254, 170), 1.5))
        painter.drawEllipse(center, radius, radius)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for i, tone in enumerate((QColor(117, 218, 255, 180), QColor(192, 151, 255, 150))):
            painter.save()
            painter.translate(center)
            painter.rotate(-33 + i * 70)
            painter.setPen(QPen(tone, 1.8 if active else 1.2))
            painter.drawEllipse(QRectF(-radius*.9, -radius*.32, radius*1.8, radius*.64))
            painter.restore()

    def paintEvent(self, event):
        start = perf_counter()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        size = min(self.width(), self.height())
        center = QPointF(self.width()/2, self.height()/2)
        active = self._state in _ACTIVE
        enabled = self.isEnabled() and self._state not in {"disabled", "muted"}
        motion_enabled = enabled and not self._no_render and self._quality != "off"
        breathe = (sin(self._phase) + 1) / 2 if motion_enabled else 0
        pulse = .014 + (.026 if active else .012) * breathe
        pulse += .027 * self._smooth_audio if active and motion_enabled else 0
        if self.isDown():
            pulse -= .025
        # The exact image already includes ~8% transparent border; scaling above
        # widget size here still leaves space around the visible glass sphere.
        draw_size = size * (.99 + pulse)
        radius = draw_size * .418
        rect = QRectF(center.x() - draw_size/2, center.y() - draw_size/2, draw_size, draw_size)
        glow_alpha = 26 if self._legacy_light else 33
        if motion_enabled:
            glow_alpha += int(22*breathe + 29*self._smooth_audio if active else 9*breathe)
        if enabled:
            glow = QRadialGradient(center, radius * 1.23)
            tint = QColor(self._glow_tint)
            tint.setAlpha(0);glow.setColorAt(0, tint)
            tint.setAlpha(max(0, glow_alpha//2));glow.setColorAt(.68, tint)
            tint.setAlpha(glow_alpha);glow.setColorAt(.85, tint)
            tint.setAlpha(0);glow.setColorAt(1, tint)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            p.drawEllipse(center, radius * 1.23, radius * 1.23)
        pix = self._asset_pixmap(size)
        p.setOpacity(1.0 if enabled else .42)
        if pix is None or pix.isNull():
            self._fallback(p, center, radius, active)
        elif motion_enabled:
            self._paint_interior(p,pix,rect,center,radius)
        else:
            # Reduced/off/no-render keeps the exact reference, no extra layers.
            p.drawPixmap(rect, pix, QRectF(pix.rect()))
        p.setOpacity(1)
        if self.hasFocus() and self.testAttribute(Qt.WidgetAttribute.WA_KeyboardFocusChange):
            # A small keyboard-only underline preserves accessibility without a circular ring.
            p.setPen(QPen(QColor(self._focus_tint), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            y=min(self.height()-3.0,center.y()+radius*1.09)
            p.drawLine(QPointF(center.x()-radius*.21,y),QPointF(center.x()+radius*.21,y))
        p.end()
        self.cost.append((perf_counter() - start) * 1000)

    def hitButton(self, pos):
        # Keep the actual orb clickable rather than invisible corner space.
        radius = min(self.width(), self.height()) * .46
        return hypot(pos.x()-self.width()/2, pos.y()-self.height()/2) <= radius


def _persona_aura(pixels,glow,focus):
    """One bounded static local light volume; no capture, blur or timer."""
    n=max(64,min(512,int(pixels)))
    image=QImage(n,n,QImage.Format.Format_ARGB32_Premultiplied);image.fill(Qt.GlobalColor.transparent)
    center=QPointF(n*.5,n*.5);radius=n*.5
    radial=QRadialGradient(center,radius,QPointF(n*.46,n*.43))
    # An opaque body covers the central volume. Light escapes around the
    # glass silhouette, then dissipates before the hit-circle boundary.
    # Its peak alpha stays below the existing body-silhouette threshold,
    # so breathing/deformation and click bounds remain independently clear.
    for stop,value,alpha in ((0.,focus,30),(.40,glow,30),(.66,focus,30),(.82,focus,30),(.90,glow,20),(.96,glow,5),(1.,glow,0)):
        ink=QColor(value).lighter(155);ink.setAlpha(alpha);radial.setColorAt(stop,ink)
    p=QPainter(image)
    try:p.fillRect(image.rect(),radial)
    finally:p.end()
    return image


# One extra local raster only, at most 2 MiB. It stores the exact static
# aura at the settled widget size/DPR, not any animated body or backdrop.
_MAX_AURA_RASTER_BYTES=2*1024*1024


def _aura_raster(w,h,dpr,diameter,source,enabled):
    if not isfinite(dpr) or not 1<=dpr<=4:return None
    pw,ph=ceil(w*dpr),ceil(h*dpr)
    if pw<=0 or ph<=0 or pw*ph*4>_MAX_AURA_RASTER_BYTES:return None
    image=QImage(pw,ph,QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull() or image.sizeInBytes()>_MAX_AURA_RASTER_BYTES:return None
    image.setDevicePixelRatio(dpr);image.fill(Qt.GlobalColor.transparent)
    p=QPainter(image)
    if not p.isActive():return None
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing,True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,True)
        p.setOpacity(1. if enabled else .30)
        p.drawImage(QRectF((w-diameter)/2,(h-diameter)/2,diameter,diameter),source,QRectF(source.rect()))
    finally:p.end()
    return image


def _exact_aura_transform(painter,dpr):
    # Subpixel/affine transforms can resample the cached raster differently.
    # Only reuse for a normal widget pixel grid; all other paints keep the
    # previously established direct source-image path.
    if not painter.worldTransform().isIdentity() or painter.compositionMode()!=QPainter.CompositionMode.CompositionMode_SourceOver:return False
    t=painter.deviceTransform()
    if not t.isAffine():return False
    return (abs(t.m11()-dpr)<1e-6 and abs(t.m22()-dpr)<1e-6
            and abs(t.m12())<1e-6 and abs(t.m21())<1e-6
            and abs(t.dx()-round(t.dx()))<1e-6 and abs(t.dy()-round(t.dy()))<1e-6)


class GlassOrb(LegacyGlassOrb):
    """Default JARVIS character: layered gradient core with expressive eyes.

    Keep the existing state/timer/input owner exactly, and retain the older
    reference PNG renderer under LegacyGlassOrb for rollback and legacy tests.
    The default paint never loads or decodes that asset.
    """
    def __init__(self,parent=None):
        from .qt_minimal_core import CharacterCoreRenderer,CharacterMotion
        super().__init__(parent)
        self._core_renderer=CharacterCoreRenderer()
        self._character_motion=CharacterMotion()
        self._mascot_winter=False;self._mascot_asleep=False
        self._command_capture=False
        self._mascot="sphere"
        self._aura=None;self._aura_key=None;self._aura_preparations=0
        self._aura_raster=None;self._aura_raster_key=None;self._aura_raster_attempted=False
        self._aura_raster_preparations=0

    def set_mascot(self,value):
        from .appearance_choices import normalize_mascot
        value=normalize_mascot(value)
        if value!=self._mascot:
            self._mascot=value
            self._core_renderer.clear()
            self.update()

    def set_mascot_context(self,winter:bool,idle_seconds:float):
        """Cached host-provided visual context only; no independent timer."""
        from .qt_minimal_core import mascot_should_sleep
        self._mascot_winter=bool(winter);self._mascot_asleep=mascot_should_sleep(idle_seconds)

    @property
    def mascot_gesture(self):return self._character_motion.gesture

    def set_state(self,value):
        super().set_state(value)
        if self._state!="idle":self._mascot_asleep=False
        if self._state!="listening":self._command_capture=False

    def set_command_capture(self,active):
        """Host-owned admitted command cue; never inferred from mic amplitude."""
        self._command_capture=active is True and self._state=="listening"

    def _sync_timer(self):
        super()._sync_timer()
        motion=getattr(self,"_character_motion",None)
        if motion is not None and not self._timer.isActive():motion.reset()

    def _clear_aura_raster(self):
        self._aura_raster=None;self._aura_raster_key=None;self._aura_raster_attempted=False

    def set_theme(self,value):
        before=(self._theme,self._glow_tint,self._focus_tint)
        super().set_theme(value)
        if hasattr(self,"_aura_raster") and before!=(self._theme,self._glow_tint,self._focus_tint):
            self._clear_aura_raster()

    def resizeEvent(self,event):
        if hasattr(self,"_aura_raster") and event.oldSize()!=event.size():self._clear_aura_raster()
        super().resizeEvent(event)

    def changeEvent(self,event):
        if hasattr(self,"_aura_raster") and event.type()==getattr(QEvent.Type,"DevicePixelRatioChange",None):
            self._clear_aura_raster()
        super().changeEvent(event)

    def hideEvent(self,event):
        motion=getattr(self,"_character_motion",None)
        if motion is not None:motion.reset()
        if hasattr(self,"_aura_raster"):self._clear_aura_raster()
        super().hideEvent(event)

    def _tick(self):
        previous=self._last_tick
        super()._tick()
        dt=min(.1,max(0.,self._last_tick-previous))
        if (self._no_render or self._quality=="off" or not self.isVisible() or self.window().isMinimized()
                or not self.isEnabled() or self._state in {"disabled","muted"}):
            self._character_motion.reset()
        elif dt>0:
            self._character_motion.advance(self._state,dt,self._motion_phase,self._smooth_audio,self._quality,
                winter=self._mascot_winter,asleep=self._mascot_asleep,command_capture=self._command_capture)

    def _draw_persona_aura(self,painter,enabled):
        w,h=self.width(),self.height();dpr=self.devicePixelRatioF()
        size=max(1.,min(w,h));diameter=.912*size
        pixels=max(64,min(512,round(diameter*max(1.,dpr))))
        pixels=min(512,((pixels+63)//64)*64)
        key=(pixels,self._glow_tint,self._focus_tint)
        if key!=self._aura_key or self._aura is None:
            self._clear_aura_raster()
            self._aura=_persona_aura(pixels,self._glow_tint,self._focus_tint);self._aura_key=key;self._aura_preparations+=1
        raster_key=(w,h,dpr,enabled,key)
        if raster_key!=self._aura_raster_key:
            # Avoid allocating a new exact raster on every interactive resize:
            # the first paint of any new geometry remains the original path.
            self._clear_aura_raster();self._aura_raster_key=raster_key
        elif _exact_aura_transform(painter,dpr):
            if not self._aura_raster_attempted:
                self._aura_raster_attempted=True
                try:self._aura_raster=_aura_raster(w,h,dpr,diameter,self._aura,enabled)
                except (MemoryError,RuntimeError,ValueError,OverflowError):self._aura_raster=None
                if self._aura_raster is not None:self._aura_raster_preparations+=1
            if self._aura_raster is not None:
                painter.save()
                try:
                    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,True)
                    painter.setOpacity(1.)
                    painter.drawImage(QPointF(0,0),self._aura_raster)
                finally:painter.restore()
                return
        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,True)
            painter.setOpacity(1. if enabled else .30)
            painter.drawImage(QRectF((self.width()-diameter)/2,(self.height()-diameter)/2,diameter,diameter),self._aura,QRectF(self._aura.rect()))
        finally:painter.restore()

    def paintEvent(self,event):
        start=perf_counter()
        painter=QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
            enabled=self.isEnabled() and self._state not in {"disabled","muted"}
            motion_enabled=enabled and not self._no_render and self._quality!="off"
            if self._mascot=="sphere":self._draw_persona_aura(painter,enabled)
            radius=self._core_renderer.draw(painter,self.width(),self.height(),self.devicePixelRatioF(),
                self._theme,self._glow_tint,self._focus_tint,self._state,self._motion_phase,
                self._smooth_audio,enabled,motion_enabled,self._quality,self.isDown(),self._character_motion.pose,self._mascot)
            if self.hasFocus() and self.testAttribute(Qt.WidgetAttribute.WA_KeyboardFocusChange):
                # Keyboard focus remains visible, but never as a ring around the mascot.
                painter.setPen(QPen(QColor(self._focus_tint),1.8,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
                x=self.width()/2;y=min(self.height()-3.0,self.height()/2+radius*1.12)
                painter.drawLine(QPointF(x-radius*.21,y),QPointF(x+radius*.21,y))
        finally:
            painter.end()
        self.cost.append((perf_counter()-start)*1000)
