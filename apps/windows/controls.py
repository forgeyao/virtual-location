"""The Windows app's light and dark component styles for ttk."""
from dataclasses import dataclass
from functools import lru_cache
import math
import struct
import tkinter as tk
import zlib


@dataclass(frozen=True)
class Palette:
    panel: str
    surface: str
    field: str
    track: str
    text: str
    muted: str
    border: str
    accent: str
    accent_hover: str
    accent_press: str
    hover: str
    selected: str
    selected_text: str
    focus: str
    warning: str
    danger: str


LIGHT = Palette(
    panel="#f4f6f7", surface="#ffffff", field="#ffffff", track="#e9eef0",
    text="#202c33", muted="#58686f", border="#d5dfe2", accent="#0c766c",
    accent_hover="#09685f", accent_press="#085950", hover="#e8f1ef", selected="#d7ebe7",
    selected_text="#0b6259", focus="#168a7f", warning="#9a5417", danger="#ac3038",
)
DARK = Palette(
    panel="#242628", surface="#2f3437", field="#303539", track="#30363a",
    text="#edf3f4", muted="#b2bdc2", border="#4b555a", accent="#12796e",
    accent_hover="#0f6c63", accent_press="#0c5d55", hover="#374547", selected="#264b47",
    selected_text="#a9e3d9", focus="#68c8b7", warning="#ffc38d", danger="#ff9c9f",
)


def png_chunk(kind, contents):
    return struct.pack(">I", len(contents)) + kind + contents + struct.pack(">I", zlib.crc32(kind + contents))


@lru_cache(maxsize=128)
def rounded_image(radius, fill, stroke=None):
    """Return a rounded PNG with wide, repeatable regions for ttk."""
    size = radius * 2 + 5
    edge = radius + 1
    fill_color = bytes.fromhex(fill[1:]) if fill else b"\0\0\0"
    stroke_color = bytes.fromhex(stroke[1:]) if stroke else fill_color
    rows = []
    for y_index in range(size):
        row = bytearray()
        for column in range(size):
            x, y = column + 0.5, y_index + 0.5
            distance = math.hypot(max(radius - x, x - size + radius, 0),
                                  max(radius - y, y - size + radius, 0))
            coverage = max(0, min(1, radius + 0.5 - distance)) if fill else 0
            inside = max(0, min(coverage, radius - 0.5 - distance)) if stroke else coverage
            if coverage:
                fraction = inside / coverage
                row.extend(round(outside + (inner - outside) * fraction)
                           for inner, outside in zip(fill_color, stroke_color))
            else:
                row.extend(fill_color)
            row.append(round(coverage * 255))
        center = row[edge * 4:(edge + 1) * 4]
        rows.append(b"\0" + row[:edge * 4] + center * 256 + row[-edge * 4:])
    # ttk tiles these regions instead of stretching them. A wide, tall center
    # keeps the number of Windows bitmap draws low without changing the corners.
    pixels = b"".join(rows[:edge]) + rows[edge] * 64 + b"".join(rows[-edge:])
    header = struct.pack(">IIBBBBB", edge * 2 + 256, edge * 2 + 64, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header)
            + png_chunk(b"IDAT", zlib.compress(pixels)) + png_chunk(b"IEND", b""))


class ControlTheme:
    STATES = ("disabled", "pressed", "selected focus", "selected", "focus", "active")
    RADII = {"button": 8, "primary": 9, "quiet": 7, "entry": 7, "segment": 7, "card": 10, "track": 9}

    def __init__(self, root, style):
        self.style = style
        self.images = {}
        self.favorite_menu_icon = tk.PhotoImage(master=root, width=15, height=15)
        for role, radius in self.RADII.items():
            images = {state: tk.PhotoImage(master=root) for state in ("normal", *self.STATES)}
            self.images[role] = images
            style.element_create(
                self.element(role), "image", images["normal"],
                *((*state.split(), images[state]) for state in self.STATES),
                border=radius + 1, padding=0, sticky="nswe", width=radius * 2 + 5, height=radius * 2 + 5,
            )

        for control, role in (
            ("TButton", "button"), ("Apply.TButton", "primary"), ("Icon.TButton", "quiet"),
            ("SurfaceIcon.TButton", "quiet"), ("Status.TButton", "quiet"),
            ("Favorite.TButton", "quiet"), ("SearchResult.TButton", "quiet"),
            ("FavoriteMenu.TButton", "quiet"), ("MenuItem.TButton", "quiet"),
        ):
            self.layout(control, role, [("Button.padding", {"sticky": "nswe", "children": [
                ("Button.label", {"sticky": "nswe"}),
            ]})])
        self.layout("TEntry", "entry", [("Entry.padding", {"sticky": "nswe", "children": [
            ("Entry.textarea", {"sticky": "nswe"}),
        ]})])
        self.layout("Toolbutton", "segment", [("Toolbutton.padding", {"sticky": "nswe", "children": [
            ("Toolbutton.label", {"sticky": "nswe"}),
        ]})])
        for control, role in (("Card.TFrame", "card"), ("Segment.TFrame", "track")):
            self.layout(control, role, [("Frame.padding", {"sticky": "nswe"})])

    @staticmethod
    def element(role):
        return f"VirtualLocation.{role}"

    def layout(self, control, role, children):
        self.style.layout(control, [(self.element(role), {"sticky": "nswe", "children": children})])

    def paint(self, dark):
        palette = DARK if dark else LIGHT
        p = palette
        transparent = (None, None)
        faces = {
            "button": dict(normal=(p.surface, p.border), active=(p.hover, None), pressed=(p.selected, None),
                           disabled=(p.panel, p.border), focus=(p.surface, p.focus)),
            "primary": dict(normal=(p.accent, None), active=(p.accent_hover, None), pressed=(p.accent_press, None),
                            disabled=(p.track, None), focus=(p.accent, p.focus)),
            "quiet": dict(normal=transparent, active=(p.hover, None), pressed=(p.selected, None),
                          selected=(p.selected, None), focus=(p.hover, p.focus),
                          **{"selected focus": (p.selected, p.focus)}),
            "entry": dict(normal=(p.field, p.border), active=(p.field, p.border), focus=(p.field, p.focus),
                          disabled=(p.track, p.border)),
            "segment": dict(normal=transparent, active=(p.hover, None), pressed=(p.selected, None),
                            selected=(p.selected, None), focus=(p.hover, p.focus),
                            **{"selected focus": (p.selected, p.focus)}),
            "card": dict(normal=(p.surface, p.border)),
            "track": dict(normal=(p.track, None)),
        }
        for role, images in self.images.items():
            for state, image in images.items():
                image.configure(data=rounded_image(self.RADII[role], *faces[role].get(state, faces[role]["normal"])),
                                format="png")
        for x in (2, 7, 12):
            self.favorite_menu_icon.put(p.muted, to=(x - 1, 7, x + 2, 8))
            self.favorite_menu_icon.put(p.muted, to=(x, 6, x + 1, 9))

        style = self.style
        style.configure(".", font=("Segoe UI", 10), background=p.panel, foreground=p.text,
                        bordercolor=p.border, lightcolor=p.border, darkcolor=p.border)
        # The rounded images own the interaction colors. Their transparent corners
        # must keep the surrounding panel or track color in every state.
        style.map(".", background=[])
        style.configure("TEntry", fieldbackground=p.field, foreground=p.text, insertcolor=p.text, padding=(9, 7),
                        selectbackground=p.accent, selectforeground="#ffffff")
        style.configure("Search.TEntry", background=p.surface)
        style.configure("TButton", padding=(11, 8), foreground=p.text)
        style.map("TButton", background=[], foreground=[("disabled", p.muted)])
        location_action_padding = (12, 12)
        style.configure("Apply.TButton", foreground="#ffffff", padding=location_action_padding,
                        font=("Segoe UI", 10, "bold"))
        style.map("Apply.TButton", foreground=[("disabled", p.muted)])
        style.configure("Restore.TButton", padding=location_action_padding)
        style.configure("Dialog.Apply.TButton", padding=(14, 8))
        style.configure("Icon.TButton", padding=(5, 5))
        style.configure("SurfaceIcon.TButton", background=p.surface, padding=(5, 7))
        style.configure("Favorite.TButton", anchor="w", padding=(9, 7))
        style.map("Favorite.TButton", foreground=[("disabled", p.muted), ("selected", p.selected_text)])
        style.configure("SearchResult.TButton", background=p.surface, anchor="w", justify="left", padding=(9, 7))
        style.configure("FavoriteMenu.TButton", anchor="center", padding=(8, 7), shiftrelief=0)
        style.configure("MenuItem.TButton", background=p.surface, anchor="w", padding=(10, 6))
        style.configure("Danger.MenuItem.TButton", foreground=p.danger)
        style.configure("Heading.TLabel", font=("Segoe UI", 12, "bold"))
        style.configure("Muted.TLabel", font=("Segoe UI", 9), foreground=p.muted)
        style.configure("Hint.TLabel", background=p.field, foreground=p.muted)
        style.configure("Preview.TLabel", font=("Segoe UI", 9), foreground=p.warning)
        style.configure("Surface.TLabel", background=p.surface)
        style.configure("Surface.TFrame", background=p.surface)
        style.configure("Status.TButton", anchor="w", padding=(5, 7), foreground=p.text)
        style.configure("Connected.Status.TButton", foreground=p.selected_text)
        style.configure("Warning.Status.TButton", foreground=p.warning)
        style.configure("Error.Status.TButton", foreground=p.danger)
        style.configure("Horizontal.TProgressbar", background=p.accent, troughcolor=p.track,
                        lightcolor=p.accent, darkcolor=p.accent, bordercolor=p.track)
        style.configure("Toolbutton", padding=(5, 6), anchor="center", background=p.track, foreground=p.text)
        style.map("Toolbutton", background=[], foreground=[("disabled", p.muted), ("selected", p.selected_text)])
        style.configure("Offset.TCheckbutton", background=p.panel, foreground=p.text)
        style.map("Offset.TCheckbutton", background=[("active", p.panel)],
                  foreground=[("disabled", p.muted), ("active", p.text)])
        return palette
