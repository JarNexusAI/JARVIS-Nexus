"""Supported presentation-only choices; no filesystem or profile I/O."""
THEME_CHOICES = (
    ("b_dark", "\u0422\u0451\u043c\u043d\u0430\u044f"),
    ("b_light", "\u0421\u0432\u0435\u0442\u043b\u0430\u044f"),
    ("nexus", "\u041a\u043b\u0430\u0441\u0441\u0438\u0447\u0435\u0441\u043a\u0430\u044f"),
)
THEME_IDS = tuple(key for key, _ in THEME_CHOICES)
MASCOT_CHOICES = (
    ("sphere", "\u0421\u0444\u0435\u0440\u0430"),
    ("cloud", "\u041e\u0431\u043b\u0430\u043a\u043e"),
    ("hexagon", "\u0428\u0435\u0441\u0442\u0438\u0443\u0433\u043e\u043b\u044c\u043d\u0438\u043a"),
    ("triangle", "\u0422\u0440\u0435\u0443\u0433\u043e\u043b\u044c\u043d\u0438\u043a"),
    ("frog", "\u041b\u044f\u0433\u0443\u0448\u043a\u0430"),
    ("heart", "\u0421\u0435\u0440\u0434\u0446\u0435"),
)
MASCOT_IDS = tuple(key for key, _ in MASCOT_CHOICES)
MASCOT_PREFERENCE = "qt_mascot"

def normalize_theme(value, legacy=None):
    # Read old choices without deleting underlying assets or modifying stored data.
    if type(value) is not str:return "b_dark"
    value=value.strip().lower()
    if value=="custom":
        value=legacy.strip().lower() if type(legacy) is str else "classic"
    if value in THEME_IDS:return value
    if value in {"light","white","ice","glass_light","glass-light"}:return "b_light"
    if value in {"classic","classical","graphite","blue","nexus_blue"}:return "nexus"
    return "b_dark"

def normalize_mascot(value):
    return value if type(value) is str and value in MASCOT_IDS else "sphere"
