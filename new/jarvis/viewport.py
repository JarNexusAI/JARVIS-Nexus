"""Helpers for fitting the fixed JARVIS design canvas to a display."""


def fit_viewport(screen_width: int, screen_height: int, design_width: int, design_height: int):
    """Return (scale, image_width, image_height, offset_x, offset_y).

    Fit the complete design canvas inside the display, preserving aspect ratio
    and centering it. Letterboxing is handled by the Tk canvas background.
    """
    values = (screen_width, screen_height, design_width, design_height)
    if any(not isinstance(value, (int, float)) or value <= 0 for value in values):
        raise ValueError("Viewport dimensions must be positive numbers")
    scale = min(screen_width / design_width, screen_height / design_height)
    width = max(1, round(design_width * scale))
    height = max(1, round(design_height * scale))
    offset_x = max(0, (int(screen_width) - width) // 2)
    offset_y = max(0, (int(screen_height) - height) // 2)
    return scale, width, height, offset_x, offset_y
