"""Темы оформления. Каждая задаёт готовую палитру: кадр не перекрашивается постобработкой."""
from __future__ import annotations


def mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def _dark(name, bg, glow, surface, edge, accent, accent2, ink=(246, 246, 250), muted=(178, 170, 180)):
    """Тёмная тема из нескольких опорных цветов."""
    black = (0, 0, 0)
    return dict(
        name=name, light=False, classic=False,
        bg_top=mix(bg, black, .25), bg_bottom=bg, glow_bg=mix(glow, black, .28), bokeh=mix(glow, accent, .2),
        surface=(mix(surface, accent, .16), surface), edge=edge,
        ink=ink, ink2=mix(ink, muted, .35), muted=muted, accent=accent, accent2=accent2,
        green=(52, 220, 150), red=(255, 110, 120), warn=(255, 190, 70), idle=mix(muted, accent, .3),
        field=mix(bg, black, .1), sel=(mix(surface, accent2, .65), mix(surface, accent2, .3)),
        bubble=(mix(surface, accent2, .55), mix(surface, accent2, .3)),
        reply=(mix(surface, accent, .2), surface), primary=(accent, accent2),
        track=mix(surface, accent, .2), sphere=(mix(accent, (255, 255, 255), .35), accent, mix(bg, accent, .3)),
        ring=(accent, mix(accent2, bg, .35), mix(accent, (255, 255, 255), .25)),
        eq=(mix(accent, (255, 255, 255), .55), accent2),
    )


def _calm_dark(name, bg, glow, surface, edge, accent, accent2, *,
               muted, green=(126, 166, 139), red=(190, 126, 130), warn=(194, 158, 108)):
    """Приглушённая тёмная палитра без неоновых акцентов и резких статусных цветов."""
    palette = _dark(name, bg, glow, surface, edge, accent, accent2,
                    ink=(239, 237, 232), muted=muted)
    # Status accents and decorative highlights are toned down separately. This
    # helper is intentionally used only by Amber, Amethyst and Ruby; the other
    # palettes remain byte-for-byte identical to their previous definitions.
    palette.update(
        green=green,
        red=red,
        warn=warn,
        idle=mix(muted, accent, .18),
        sphere=(mix(accent, (255, 255, 255), .18), accent2, mix(bg, accent, .22)),
        ring=(accent, mix(accent2, bg, .42), mix(accent, (255, 255, 255), .12)),
        eq=(mix(accent, (255, 255, 255), .28), accent2),
    )
    return palette


ICE = dict(
    name="Лёд", light=True, classic=False,
    bg_top=(190, 216, 244), bg_bottom=(208, 229, 250), glow_bg=(34, 30, 12), bokeh=(40, 30, 10),
    surface=((238, 246, 255), (216, 233, 251)), edge=(128, 176, 232),
    ink=(14, 36, 76), ink2=(32, 58, 100), muted=(70, 98, 140), accent=(14, 122, 232), accent2=(20, 96, 204),
    green=(10, 150, 100), red=(204, 52, 70), warn=(176, 112, 0), idle=(74, 108, 160),
    field=(198, 221, 247), sel=((160, 208, 252), (134, 190, 248)),
    bubble=((150, 204, 252), (122, 184, 246)), reply=((226, 239, 254), (208, 228, 251)),
    primary=((46, 160, 255), (10, 108, 224)), track=(178, 204, 236),
    sphere=((24, 108, 214), (60, 84, 190), (150, 188, 232)),
    ring=((14, 122, 232), (110, 156, 216), (40, 150, 240)),
    eq=((30, 140, 244), (20, 86, 190)),
)

CLASSIC = dict(
    name="Сапфир", light=False, classic=True,
    bg_top=(3, 9, 22), bg_bottom=(4, 14, 34), glow_bg=(10, 46, 100), bokeh=(14, 52, 108),
    surface=((52, 86, 140), (20, 38, 72)), edge=(120, 175, 255),
    ink=(245, 248, 255), ink2=(200, 212, 235), muted=(150, 168, 200), accent=(86, 170, 255), accent2=(45, 135, 240),
    green=(52, 220, 150), red=(255, 110, 120), warn=(255, 190, 70), idle=(110, 140, 190),
    field=(16, 31, 58), sel=((58, 110, 185), (22, 58, 112)),
    bubble=((48, 122, 220), (30, 88, 175)), reply=((46, 66, 104), (30, 46, 78)),
    primary=((60, 150, 250), (30, 100, 215)), track=(38, 60, 98),
    sphere=((90, 245, 255), (255, 130, 230), (55, 40, 130)),
    ring=((255, 130, 230), (90, 95, 199), (95, 216, 255)),
    eq=((150, 235, 255), (70, 140, 255)),
)

THEMES = {
    "ice": ICE,
    # The three accent themes were softened: lower saturation, warmer neutral
    # surfaces and gentler status/sphere highlights reduce visual fatigue.
    "amber": _calm_dark("Янтарь", (31, 29, 25), (55, 46, 34), (47, 43, 36), (133, 115, 86),
                        (190, 155, 105), (151, 119, 78), muted=(183, 174, 157)),
    "violet": _calm_dark("Аметист", (27, 26, 34), (48, 43, 62), (43, 40, 53), (121, 112, 143),
                         (161, 148, 190), (126, 112, 157), muted=(178, 171, 192)),
    "ruby": _calm_dark("Рубин", (32, 26, 29), (58, 42, 47), (48, 40, 43), (139, 105, 114),
                       (190, 139, 149), (151, 101, 112), muted=(184, 169, 174)),
    "graphite": _dark("Графит", (10, 11, 14), (24, 27, 34), (26, 29, 36), (132, 142, 160), (170, 180, 198), (92, 101, 118)),
    "classic": CLASSIC,
    # Genre-inspired palettes use original JARVIS textures, not game artwork.
    "minecraft": _calm_dark("Майнкрафт", (20, 31, 24), (35, 57, 37), (43, 58, 44), (105, 137, 95),
                            (135, 181, 91), (150, 116, 78), muted=(178, 191, 166),
                            green=(133, 178, 111), red=(179, 112, 99), warn=(196, 159, 99)),
    "terraria": _calm_dark("Террария", (17, 26, 40), (36, 53, 67), (38, 51, 62), (102, 139, 149),
                           (112, 190, 171), (211, 165, 103), muted=(174, 191, 197),
                           green=(124, 177, 139), red=(184, 119, 130), warn=(204, 169, 108)),
    "cyberpunk": _calm_dark("Киберпанк", (11, 14, 27), (32, 29, 57), (37, 35, 58), (105, 111, 151),
                            (81, 197, 211), (190, 103, 176), muted=(177, 174, 199),
                            green=(123, 183, 157), red=(196, 111, 143), warn=(213, 168, 102)),
}

# Extra descriptive metadata is intentionally kept outside the palette dict so
# all six established palettes remain byte-for-byte unchanged.
THEME_TAGLINES = {
    "ice": "ХОЛОДНОЕ СТЕКЛО",
    "graphite": "МИНИМАЛИЗМ",
    "classic": "КЛАССИЧЕСКИЙ JARVIS",
    "amber": "ТЁПЛАЯ БРОНЗА",
    "violet": "МЯГКАЯ ЛАВАНДА",
    "ruby": "ВИННЫЙ ОТТЕНОК",
    "minecraft": "VOXEL / БЛОЧНЫЙ МИР",
    "terraria": "PIXEL / ФЭНТЕЗИ",
    "cyberpunk": "NEON / НОЧНОЙ ГОРОД",
}

THEME_BACKDROP_STYLES = {
    "minecraft": "voxel",
    "terraria": "fantasy_pixel",
    "cyberpunk": "neon_grid",
}
THEME_UI_STYLES = {
    # Full interface treatments: inventory-like bevelled panels and game HUD
    # controls. The textures are drawn from original primitives, not copied art.
    "minecraft": "voxel_inventory",
    "terraria": "fantasy_inventory",
}
for _key, _style in THEME_BACKDROP_STYLES.items():
    THEMES[_key]["backdrop_style"] = _style
for _key, _style in THEME_UI_STYLES.items():
    THEMES[_key]["ui_style"] = _style

# Preserve the original six-theme order and append the new genre themes.
THEME_ORDER = ("ice", "graphite", "classic", "amber", "violet", "ruby",
               "minecraft", "terraria", "cyberpunk")

# «Тёмная» и «светлая» из голосовых команд и старых настроек.
ALIASES = {"dark": "classic", "light": "ice"}
current = dict(CLASSIC)


def resolve(key):
    key = ALIASES.get(key, key)
    return key if key in THEMES else "classic"


def use(key):
    key = resolve(key)
    current.clear()
    current.update(THEMES[key])
    return key


def hexcolor(rgb):
    return "#%02x%02x%02x" % tuple(rgb[:3])


# Цвета «классического» макета -> роль в выбранной теме.
_TEXT = {(245, 248, 255): "ink", (255, 255, 255): "ink", (215, 225, 245): "ink2", (205, 216, 238): "ink2",
         (200, 212, 235): "ink2", (190, 205, 232): "ink2", (150, 168, 200): "muted", (86, 170, 255): "accent",
         (45, 135, 240): "accent2", (52, 220, 150): "green", (255, 110, 120): "red", (255, 190, 70): "warn",
         (110, 140, 190): "idle"}
_SURFACE = {(52, 86, 140): "surface", (16, 31, 58): "field", (58, 110, 185): "sel", (48, 122, 220): "bubble",
            (46, 66, 104): "reply", (60, 150, 250): "primary", (75, 160, 250): "primary"}


def tint(color):
    """Цвет текста, значка или точки в текущей теме."""
    role = _TEXT.get(tuple(color[:3]))
    return current[role] if role else tuple(color[:3])


def surface(top, bottom):
    """Заливка блока в текущей теме."""
    role = _SURFACE.get(tuple(top[:3]))
    if role == "field":
        return current["field"], current["field"]
    if role:
        return current[role]
    return tint(top), tint(bottom)
