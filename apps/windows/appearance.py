"""Appearance helpers for the Windows desktop window and its Tk controls."""
import ctypes
from ctypes import wintypes
import sys
from threading import get_native_id
import tkinter as tk


class GuiThreadInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("active", wintypes.HWND), ("focus", wintypes.HWND),
                ("capture", wintypes.HWND), ("menu_owner", wintypes.HWND),
                ("move_size", wintypes.HWND), ("caret", wintypes.HWND),
                ("caret_rect", wintypes.RECT)]


if sys.platform == "win32":
    get_gui_thread_info = ctypes.windll.user32.GetGUIThreadInfo
    get_gui_thread_info.argtypes = (wintypes.DWORD, ctypes.POINTER(GuiThreadInfo))
    get_gui_thread_info.restype = wintypes.BOOL


def window_in_move_loop():
    if sys.platform != "win32":
        return False
    info = GuiThreadInfo(size=ctypes.sizeof(GuiThreadInfo))
    return bool(get_gui_thread_info(get_native_id(), ctypes.byref(info)) and info.flags & 0x0002)


def set_title_bar(window, dark):
    if sys.platform != "win32":
        return

    user32 = ctypes.windll.user32
    get_ancestor = user32.GetAncestor
    get_ancestor.argtypes = (wintypes.HWND, wintypes.UINT)
    get_ancestor.restype = wintypes.HWND
    hwnd = get_ancestor(window.winfo_id(), 2)  # GA_ROOT: the native Tk window frame.
    if not hwnd:
        return

    dwm = ctypes.windll.dwmapi
    set_attribute = dwm.DwmSetWindowAttribute
    set_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, wintypes.LPCVOID, wintypes.DWORD)
    immersive_dark = wintypes.BOOL(dark)
    # Windows 10 builds used 19 before the immersive dark mode attribute moved to 20.
    if set_attribute(hwnd, 20, ctypes.byref(immersive_dark), ctypes.sizeof(immersive_dark)) != 0:
        set_attribute(hwnd, 19, ctypes.byref(immersive_dark), ctypes.sizeof(immersive_dark))

    set_window_pos = user32.SetWindowPos
    set_window_pos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, wintypes.UINT)
    frame_changed = 0x0002 | 0x0004 | 0x0010 | 0x0020  # No move, z-order change, or activation.
    if sys.getwindowsversion().build >= 22000:
        # Explicit caption colors also apply when the system is set to Light.
        for attribute, color in ((35, 0x282624), (36, 0xF6F5F3)):
            value = wintypes.DWORD(color if dark else 0xFFFFFFFF)
            set_attribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
        set_window_pos(hwnd, None, 0, 0, 0, 0, frame_changed | 0x0001)
    else:
        # Windows 10 may cache the old caption until the native window is resized.
        # Repaint by changing and restoring its width without hiding the window.
        get_window_rect = user32.GetWindowRect
        get_window_rect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        rect = wintypes.RECT()
        if get_window_rect(hwnd, ctypes.byref(rect)):
            width, height = rect.right - rect.left, rect.bottom - rect.top
            flags = frame_changed | 0x0100  # SWP_NOCOPYBITS
            set_window_pos(hwnd, None, 0, 0, width + 1, height, flags)
            set_window_pos(hwnd, None, 0, 0, width, height, flags)


class OffsetCheckmark:
    def __init__(self, root, style):
        self.images = [tk.PhotoImage(master=root, width=15, height=15) for _ in range(4)]
        empty, checked, disabled, disabled_checked = self.images
        style.element_create(
            "OffsetCheck.indicator", "image", empty,
            ("disabled", "selected", disabled_checked), ("disabled", disabled), ("selected", checked),
            padding=(0, 0, 5, 0), sticky="w",
        )
        style.layout("Offset.TCheckbutton", [
            ("Checkbutton.padding", {"sticky": "nswe", "children": [
                ("OffsetCheck.indicator", {"side": "left", "sticky": "w"}),
                ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
                    ("Checkbutton.label", {"sticky": "nswe"}),
                ]}),
            ]}),
        ])

    def repaint(self, panel, field, border, accent, foreground):
        for image, fill, outline, mark in zip(
            self.images, (field, accent, panel, border), (border, accent, border, border),
            (None, "#ffffff", None, foreground),
        ):
            image.put(outline, to=(0, 0, 15, 15))
            image.put(fill, to=(1, 1, 14, 14))
            for x, y in ((0, 0), (0, 1), (1, 0), (14, 0), (14, 1), (13, 0),
                         (0, 14), (0, 13), (1, 14), (14, 14), (14, 13), (13, 14)):
                image.transparency_set(x, y, True)
            if mark:
                for x, y in ((3, 7), (4, 8), (5, 9), (6, 8), (7, 7), (8, 6), (9, 5), (10, 4), (11, 3)):
                    image.put(mark, to=(x, y, x + 1, y + 2))
