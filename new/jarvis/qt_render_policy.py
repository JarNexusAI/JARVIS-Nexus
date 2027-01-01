"""Pure nominal animation cadence and truthful ribbon-only measurement.

Timers are budgets, not actual frame rates. Premium glass auto mode targets
40 updates per second while preserving the explicit high/low/off choices.
"""
from __future__ import annotations
import math
ORB_INTERVALS={"auto":25,"high":16,"medium":25,"low":50,"off":0}
UI_INTERVALS={"auto":25,"high":16,"medium":25,"low":33,"off":200}

def normalize_quality(value):
    name=str(value).strip().lower()
    return name if name in ORB_INTERVALS else "auto"

def orb_interval(quality):
    return ORB_INTERVALS[normalize_quality(quality)]

def ui_interval(quality,ribbon_visible):
    interval=UI_INTERVALS[normalize_quality(quality)]
    return interval if ribbon_visible else max(33,interval)

def nominal_animation_fps(quality):
    interval=orb_interval(quality)
    return round(1000/interval,2) if interval else None

def ribbon_frame_stats(values):
    """Report actual positive finite frame intervals only -- never zero FPS
    when no frame swap has been measured. Not a whole-app GPU metric.
    """
    samples=[]
    for v in values:
        if type(v) not in (int,float) or not math.isfinite(v) or v<=0:continue
        samples.append(float(v))
    if not samples:return dict(frames=0,fps=None,p95_ms=None,frames_over_22_22ms=0,
                               frames_over_25_ms=0,measurement_scope="Qt Quick ribbon frame intervals only")
    samples.sort();n=len(samples);rank=.95*(n-1);lo=int(rank);hi=min(lo+1,n-1)
    p95=samples[lo]+(samples[hi]-samples[lo])*(rank-lo)
    return dict(frames=n,fps=1000/(sum(samples)/n),p95_ms=p95,
                frames_over_22_22ms=sum(v>22.22 for v in samples),
                frames_over_25_ms=sum(v>25.0 for v in samples),
                measurement_scope="Qt Quick ribbon frame intervals only")


# Respect Qt's own process-level backend selectors. This policy applies only
# to the optional Quick ribbon, not the CPU QPainter PETAL/glass surfaces.
_QUICK_BACKEND_OVERRIDES=("QT_QUICK_BACKEND","QSG_RHI_BACKEND","QSG_BACKEND")

def configure_quick_backend(environment,request_default_api):
    """Configure before constructing a Quick window, preserving explicit Qt choices.

    The result is a policy decision, not confirmation of the initialized
    scenegraph backend or hardware acceleration. With no caller override the
    existing production D3D11 preference remains; Qt owns device fallback.
    """
    if environment.get("JARVIS_QT_NO_RENDER")=="1":return "disabled"
    environment.setdefault("QSG_RENDER_LOOP","basic")
    if any(str(environment.get(key,"")).strip() for key in _QUICK_BACKEND_OVERRIDES):
        return "environment"
    try:request_default_api()
    except (RuntimeError,TypeError):
        # A binding/initialization-selection failure must not prevent the
        # CPU UI from being constructed. Qt's actual backend is not yet known.
        return "qt-default-unconfirmed"
    return "d3d11-requested"
