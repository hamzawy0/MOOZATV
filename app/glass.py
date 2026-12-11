"""
Windows DWM AeroGlass / Acrylic / Mica effects for MOOZATV.
Supports switching between Aero Acrylic Blur, Soft Mica, and Cinema Solid modes.
"""
import sys
import ctypes
from ctypes import c_int, c_uint, c_void_p, byref, sizeof, Structure


class _MARGINS(Structure):
    _fields_ = [
        ("cxLeftWidth", c_int),
        ("cxRightWidth", c_int),
        ("cyTopHeight", c_int),
        ("cyBottomHeight", c_int),
    ]


class _ACCENT_POLICY(Structure):
    _fields_ = [
        ("AccentState", c_int),
        ("AccentFlags", c_int),
        ("GradientColor", c_uint),
        ("AnimationId", c_int),
    ]


class _WINCOMPATTRDATA(Structure):
    _fields_ = [
        ("Attribute", c_int),
        ("Data", c_void_p),
        ("SizeOfData", c_int),
    ]


def _apply_win10_acrylic(hwnd: int, enable: bool = True) -> bool:
    """Fallback Win10/11 SetWindowCompositionAttribute Aero Acrylic blur."""
    try:
        user32 = ctypes.windll.user32
        fn = getattr(user32, "SetWindowCompositionAttribute", None)
        if not fn:
            return False
        policy = _ACCENT_POLICY()
        policy.AccentState = 4 if enable else 0  # ACCENT_ENABLE_ACRYLICBLURBEHIND
        policy.AccentFlags = 2
        policy.GradientColor = 0xCC1E1A18  # AABBGGRR translucent Morph charcoal tint
        data = _WINCOMPATTRDATA()
        data.Attribute = 19  # WCA_ACCENT_POLICY
        data.Data = ctypes.cast(byref(policy), c_void_p)
        data.SizeOfData = sizeof(policy)
        return bool(fn(hwnd, byref(data)))
    except Exception:
        return False


def enable_window_effects(hwnd: int, mode: str = "acrylic") -> bool:
    """Apply dark-mode AeroGlass Acrylic / Mica / Solid backdrop to *hwnd*."""
    if sys.platform != "win32":
        return False

    try:
        dwm = ctypes.windll.dwmapi

        # 1. Immersive dark mode (DWMWA = 20)
        dark = c_int(1)
        dwm.DwmSetWindowAttribute(hwnd, 20, byref(dark), sizeof(dark))

        # 2. Rounded window corners on Win 11 (DWMWA_WINDOW_CORNER_PREFERENCE = 33)
        corner = c_int(2)  # DWMWCP_ROUND
        dwm.DwmSetWindowAttribute(hwnd, 33, byref(corner), sizeof(corner))

        if mode == "solid":
            backdrop = c_int(1)  # DWMSBT_NONE
            dwm.DwmSetWindowAttribute(hwnd, 38, byref(backdrop), sizeof(backdrop))
            _apply_win10_acrylic(hwnd, enable=False)
            return True

        # Extend glass frame into client area so translucent QSS blends smoothly
        margins = _MARGINS(-1, -1, -1, -1)
        dwm.DwmExtendFrameIntoClientArea(hwnd, byref(margins))

        # 3. Prefer Aero Acrylic (3) when mode=='acrylic', or Mica Alt (4) when mode=='mica'
        primary_bd = 3 if mode == "acrylic" else 4
        fallback_bd = 4 if mode == "acrylic" else 2
        backdrop = c_int(primary_bd)
        ok = dwm.DwmSetWindowAttribute(hwnd, 38, byref(backdrop), sizeof(backdrop))
        if ok != 0:
            backdrop = c_int(fallback_bd)
            ok = dwm.DwmSetWindowAttribute(hwnd, 38, byref(backdrop), sizeof(backdrop))
        if ok != 0:
            _apply_win10_acrylic(hwnd, enable=True)

        return True
    except Exception:
        return False


def set_border_color(hwnd: int, r: int, g: int, b: int):
    """Set custom window border colour (Windows 11 only)."""
    if sys.platform != "win32":
        return
    try:
        color = c_int(r | (g << 8) | (b << 16))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 34, byref(color), sizeof(color)  # DWMWA_BORDER_COLOR
        )
    except Exception:
        pass


def set_caption_color(hwnd: int, r: int, g: int, b: int):
    """Set custom title-bar / caption colour (Windows 11 only)."""
    if sys.platform != "win32":
        return
    try:
        color = c_int(r | (g << 8) | (b << 16))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 35, byref(color), sizeof(color)  # DWMWA_CAPTION_COLOR
        )
    except Exception:
        pass
