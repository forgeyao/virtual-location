"""Windows desktop client, following the macOS location-selection workflow."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic, strftime
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from backend.virtual_location.host import default_state_dir

from .appearance import OffsetCheckmark, set_title_bar, window_in_move_loop
from .controls import ControlTheme
from .dialogs import FavoriteActionsPopup, FavoriteNameDialog
from .locations import FAVORITE_LIMIT, RANGES, SYSTEMS, Location, Preferences, parse_coordinate, random_offset
from .map_view import MapView, search_places
from .worker import Worker


STAGES = {
    "disconnected": "等待 iPhone",
    "discovering": "发现设备",
    "trust_and_developer_mode": "检查信任与开发者模式",
    "checking_image": "检查开发组件",
    "preparing_image": "准备开发组件",
    "mounting_image": "加载开发组件",
    "opening_tunnel": "建立连接",
    "opening_location_service": "连接定位服务",
    "recovering": "清理上次会话",
    "ready": "手机已连接",
    "simulating": "定位修改已发送",
    "stopping": "正在停止",
    "retrying": "连接暂不可用，正在重试",
    "recovery_required": "定位状态待确认",
}
DEVELOPER_STAGES = {"preparing_image", "mounting_image", "recovering"}
APPEARANCES = {"system": "跟随系统", "light": "白色", "dark": "暗黑"}
LANGUAGES = {"zh-Hans": "中文", "en": "English"}


def dark_mode(appearance):
    if appearance != "system":
        return appearance == "dark"
    try:
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as settings:
            return winreg.QueryValueEx(settings, "AppsUseLightTheme")[0] == 0
    except (ImportError, OSError):
        return False


class Window:
    def __init__(self, root, *, preview=False, state_dir=None):
        self.root, self.preview, self.state_dir = root, preview, state_dir
        directory = Path(state_dir) if state_dir is not None else default_state_dir()
        if preview:
            directory /= "preview"
        self.preferences = Preferences(directory / "windows-settings.json")
        self.english = json.loads(Path(__file__).with_name("english.json").read_text(encoding="utf-8"))
        self.labels = []
        self.favorite_rows = []
        self.favorite_menu = None
        self.worker = self.pending = self.session = None
        self.active_device = self.suppressed_device = None
        self.next_attempt = 0
        self.preparation_stage = ""
        self.started = 0
        self.closing = False
        self.appearance_dark = None
        self.shutdown_deadline = None
        self.worker_error = None
        self.location_sent = False
        self.stage = "disconnected"
        self.error = ""
        self.error_code = ""
        self.message = "等待 iPhone 接入，请解锁手机并确认信任此电脑。"
        self.log = []
        self.status = tk.StringVar(root)
        self.elapsed = tk.StringVar(root)
        self.latitude = tk.StringVar(root)
        self.longitude = tk.StringVar(root)
        self.coordinate_message = tk.StringVar(root)
        self.random_message = tk.StringVar(root)
        self.last_random_text = tk.StringVar(root)
        self.query = tk.StringVar(root)
        self.search_message = tk.StringVar(root)
        self.search_message_key = ""
        self.search_output = Queue()
        self.search_generation = 0
        self.searching = False
        self.search_results = []
        self.recent_places = []
        self.selection = self.last_random = self.pending_random = None
        self.assigning_selection = False
        self.settings = None
        self.preference_job = None

        root.minsize(980, 700)
        root.geometry("1120x760")
        root.rowconfigure(0, weight=1)
        root.columnconfigure(2, weight=1)
        self.style = ttk.Style(root)
        self.style.theme_use("clam")
        self.controls = ControlTheme(root, self.style)
        self.offset_checkmark = OffsetCheckmark(root, self.style)
        logo = Path(__file__).resolve().parents[2] / "assets" / "brand" / "logo-preview.png"
        if logo.is_file():
            self.icon = tk.PhotoImage(file=logo)
            root.iconphoto(True, self.icon)

        self.sidebar = ttk.Frame(root, width=320)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)
        self.sidebar.columnconfigure(0, weight=1)
        self.sidebar.rowconfigure(0, weight=1)
        ttk.Separator(root, orient="vertical").grid(row=0, column=1, sticky="ns")
        self.build_sidebar()
        self.map = MapView(root, self.map_selected, directory / "map-cache", translate=self.tr)
        self.map.grid(row=0, column=2, sticky="nsew")
        self.build_search()
        self.latitude.trace_add("write", self.coordinate_changed)
        self.longitude.trace_add("write", self.coordinate_changed)
        self.query.trace_add("write", self.query_changed)
        if self.preferences.last_selection:
            self.select(self.preferences.last_selection, persist=False)
        self.apply_appearance()
        self.render_favorites()
        self.render_results()
        self.refresh_language()
        self.update_controls()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Control-comma>", lambda _event: self.open_settings())
        root.bind("<Map>", self.main_window_mapped, add=True)
        root.after(200, self.check_devices)
        root.after(40, self.poll)

    def tr(self, text):
        return self.english.get(text, text) if self.preferences.language == "en" else text

    def label(self, widget_type, parent, text, **options):
        widget = widget_type(parent, text=self.tr(text), **options)
        self.labels.append((widget, text))
        return widget

    def build_sidebar(self):
        body = ttk.Frame(self.sidebar, padding=(20, 20, 20, 10))
        body.grid(row=0, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        if self.preview:
            self.label(ttk.Label, body, "界面预览 · 不会操作手机", style="Preview.TLabel").grid(
                row=0, column=0, sticky="w", pady=(0, 12))
        heading = ttk.Frame(body)
        heading.grid(row=1, column=0, sticky="ew", pady=(0, 7))
        self.label(ttk.Label, heading, "坐标", style="Heading.TLabel").pack(side="left")
        self.favorite_button = ttk.Button(heading, text="☆", width=3, command=self.toggle_favorite, style="Icon.TButton")
        self.favorite_button.pack(side="right")

        fields = ttk.Frame(body)
        fields.grid(row=2, column=0, sticky="ew")
        fields.columnconfigure(1, weight=1)
        for row, (label, variable) in enumerate((("纬度", self.latitude), ("经度", self.longitude))):
            self.label(ttk.Label, fields, label).grid(row=row, column=0, sticky="w", padx=(0, 9), pady=(0, 8))
            entry = ttk.Entry(fields, textvariable=variable, width=16)
            entry.grid(row=row, column=1, sticky="ew", pady=(0, 8))
            entry.bind("<Return>", lambda _event: self.recenter())
        ttk.Label(body, textvariable=self.coordinate_message, style="Muted.TLabel").grid(
            row=3, column=0, sticky="w", pady=(0, 7))

        self.random_enabled = tk.BooleanVar(self.root, value=self.preferences.random_enabled)
        self.random_range = tk.IntVar(self.root, value=self.preferences.random_range)
        self.random_toggle = self.label(ttk.Checkbutton, body, "随机偏移", variable=self.random_enabled,
                                        command=self.random_changed, style="Offset.TCheckbutton")
        self.random_toggle.grid(row=4, column=0, sticky="w")
        self.random_options = ttk.Frame(body)
        self.random_options.grid(row=5, column=0, sticky="ew", pady=(6, 0))
        self.random_options.columnconfigure(0, weight=1)
        ranges = ttk.Frame(self.random_options, style="Segment.TFrame", padding=2)
        ranges.grid(row=0, column=0, sticky="ew")
        self.range_buttons = []
        for column, value in enumerate(RANGES):
            ranges.columnconfigure(column, weight=1, uniform="offset")
            button = ttk.Radiobutton(ranges, variable=self.random_range, value=value,
                                     command=self.random_changed, style="Toolbutton")
            button.grid(row=0, column=column, sticky="ew")
            self.range_buttons.append((button, value))
        ttk.Label(self.random_options, textvariable=self.random_message, style="Muted.TLabel",
                  wraplength=270).grid(row=1, column=0, sticky="w", pady=(6, 0))

        self.apply_button = self.label(ttk.Button, body, "修改定位", command=self.set_location, style="Apply.TButton")
        self.apply_button.grid(row=6, column=0, sticky="ew", pady=(12, 6))
        self.clear_button = self.label(ttk.Button, body, "还原定位", command=lambda: self.send("clear"),
                                       style="Restore.TButton")
        self.clear_button.grid(row=7, column=0, sticky="ew")
        self.last_random_label = ttk.Label(body, textvariable=self.last_random_text, style="Muted.TLabel")
        self.last_random_label.grid(row=8, column=0, sticky="w", pady=(8, 0))
        self.label(ttk.Label, body, "保持 USB 连接。还原后请在手机地图确认位置。",
                   wraplength=276, style="Muted.TLabel").grid(row=9, column=0, sticky="w", pady=(9, 0))
        ttk.Separator(body).grid(row=10, column=0, sticky="ew", pady=14)

        favorite_heading = ttk.Frame(body)
        favorite_heading.grid(row=11, column=0, sticky="ew", pady=(0, 6))
        self.label(ttk.Label, favorite_heading, "收藏", style="Heading.TLabel").pack(side="left")
        self.favorite_count = ttk.Label(favorite_heading, style="Muted.TLabel")
        self.favorite_count.pack(side="right")
        self.favorites = ttk.Frame(body)
        self.favorites.grid(row=12, column=0, sticky="ew")
        self.favorites.columnconfigure(0, weight=1)
        self.empty_favorites = self.label(ttk.Label, self.favorites, "选好位置后，点击坐标旁的 ☆ 收藏。",
                                          wraplength=270, style="Muted.TLabel")
        self.empty_favorites.grid(row=0, column=0, sticky="w")

        footer = ttk.Frame(self.sidebar, padding=(20, 10, 20, 14))
        footer.grid(row=1, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        self.status_button = ttk.Button(footer, textvariable=self.status, style="Status.TButton",
                                        command=self.show_status_details)
        self.status_button.grid(row=0, column=0, sticky="ew")
        ttk.Button(footer, text="⚙", width=3, style="Icon.TButton", command=self.open_settings).grid(
            row=0, column=1, padx=(8, 0))
        self.progress_row = ttk.Frame(footer)
        self.progress_row.grid(row=1, column=0, columnspan=2, pady=(5, 0), sticky="ew")
        self.progress = ttk.Progressbar(self.progress_row, mode="indeterminate", length=75)
        self.progress.pack(side="left")
        ttk.Label(self.progress_row, textvariable=self.elapsed, style="Muted.TLabel").pack(side="left", padx=8)
        self.label(ttk.Button, self.progress_row, "取消", command=self.cancel).pack(side="right")

    def build_search(self):
        self.recenter_button = self.label(ttk.Button, self.map, "回到选点", command=self.recenter)
        self.recenter_button.place(x=16, y=16)
        self.search_panel = ttk.Frame(self.map, padding=9, style="Card.TFrame")
        self.search_panel.place(relx=0.5, y=16, width=360, anchor="n")
        self.search_panel.columnconfigure(1, weight=1)
        ttk.Button(self.search_panel, text="⌕", width=2, style="SurfaceIcon.TButton", command=self.search).grid(
            row=0, column=0, padx=(0, 5))
        self.search_entry = ttk.Entry(self.search_panel, textvariable=self.query, width=24, style="Search.TEntry")
        self.search_entry.grid(row=0, column=1, sticky="ew")
        self.search_entry.bind("<Return>", self.search)
        self.search_entry.bind("<Escape>", self.clear_search)
        self.search_entry.bind("<FocusIn>", lambda _event: self.update_search_hint())
        self.search_entry.bind("<FocusOut>", lambda _event: self.root.after_idle(self.update_search_hint))
        self.search_hint = self.label(ttk.Label, self.search_panel, "搜索城市、地址或地点", style="Hint.TLabel")
        self.search_hint.bind("<Button-1>", lambda _event: self.search_entry.focus_set())
        self.clear_search_button = ttk.Button(self.search_panel, text="×", width=2, style="SurfaceIcon.TButton",
                                              command=self.clear_search)
        self.clear_search_button.grid(row=0, column=2, padx=(4, 0))
        self.search_feedback = ttk.Label(self.search_panel, textvariable=self.search_message, wraplength=320,
                                         style="Surface.TLabel")
        self.search_feedback.grid(row=1, column=0, columnspan=3, sticky="ew")
        self.results_panel = ttk.Frame(self.search_panel, style="Surface.TFrame")
        self.results_panel.grid(row=2, column=0, columnspan=3, sticky="ew")

    def apply_appearance(self):
        dark = dark_mode(self.preferences.appearance)
        if self.appearance_dark == dark:
            return
        self.appearance_dark = dark
        self.palette = p = self.controls.paint(dark)
        self.root.configure(background=p.panel)
        self.offset_checkmark.repaint(p.panel, p.surface, p.border, p.accent, p.text)
        self.map.set_appearance(dark, p.surface, p.text)
        self.refresh_status()
        if self.root.winfo_ismapped():
            set_title_bar(self.root, dark)
        if self.settings is not None and self.settings.winfo_exists():
            self.diagnostics.configure(background=p.surface, foreground=p.text)
            set_title_bar(self.settings, dark)

    def main_window_mapped(self, event):
        if event.widget is self.root:
            self.root.after_idle(set_title_bar, self.root, self.appearance_dark)

    def refresh_language(self):
        title = self.tr("虚拟定位")
        self.root.title(f"{title} — {self.tr('界面预览')}" if self.preview else title)
        self.labels = [(widget, text) for widget, text in self.labels if widget.winfo_exists()]
        for widget, text in self.labels:
            widget.configure(text=self.tr(text))
        if self.settings is not None and self.settings.winfo_exists():
            self.settings.title(self.tr("设置"))
            if self.diagnostics.winfo_ismapped():
                self.refresh_diagnostics()
        self.search_message.set(self.tr(self.search_message_key))
        self.render_random()
        self.refresh_status()
        self.update_selection()
        self.map.queue_draw()

    def save_preferences(self):
        self.preferences.save()
        if self.preferences.error:
            self.show_error(self.preferences.error)

    def plan_save(self):
        if self.preference_job is not None:
            self.root.after_cancel(self.preference_job)
        self.preference_job = self.root.after(350, self.flush_preferences)

    def flush_preferences(self):
        if self.preference_job is not None:
            self.root.after_cancel(self.preference_job)
            self.preference_job = None
        self.save_preferences()

    def coordinate_changed(self, *_args):
        if self.assigning_selection:
            return
        point = parse_coordinate(self.latitude.get(), self.longitude.get())
        self.selection = Location("经纬度选点", *point, self.preferences.system, manual=True) if point else None
        self.update_selection()
        if self.selection is not None or (not self.latitude.get() and not self.longitude.get()):
            self.preferences.last_selection = self.selection
            self.plan_save()

    def select(self, location, *, recenter=True, persist=True):
        self.assigning_selection = True
        self.latitude.set(f"{location.latitude:.7f}")
        self.longitude.set(f"{location.longitude:.7f}")
        self.assigning_selection = False
        self.selection = location
        self.update_selection(recenter=recenter)
        if persist:
            self.preferences.last_selection = location
            self.flush_preferences()

    def map_selected(self, latitude, longitude):
        self.select(Location("地图选点", latitude, longitude, "wgs84"), recenter=False)

    def update_selection(self, *, recenter=False):
        selection = self.selection
        self.map.set_selection(selection.wgs84 if selection else None, self.tr(selection.name) if selection else "",
                               recenter=recenter)
        self.coordinate_message.set(self.tr(SYSTEMS[selection.system if selection else self.preferences.system]))
        favorite = self.current_favorite()
        self.favorite_button.configure(text="★" if favorite is not None else "☆")
        for location, button in self.favorite_rows:
            button.state(["selected"] if location == favorite else ["!selected"])
        self.update_controls()

    def recenter(self):
        if self.selection is not None:
            self.update_selection(recenter=True)

    def current_favorite(self):
        if self.selection is not None:
            return next((location for location in self.preferences.favorites if location.matches(self.selection)), None)
        return None

    def render_favorites(self):
        if self.favorite_menu is not None:
            self.favorite_menu.dismiss(restore_focus=False)
        for child in self.favorites.winfo_children():
            if child is not self.empty_favorites:
                child.destroy()
        self.favorite_rows.clear()
        locations = self.preferences.favorites
        self.favorite_count.configure(text=f"{len(locations)}/{FAVORITE_LIMIT}")
        if locations:
            self.empty_favorites.grid_remove()
        else:
            self.empty_favorites.grid()
        for row, location in enumerate(locations):
            name = location.name if len(location.name) <= 22 else location.name[:21] + "…"
            button = ttk.Button(self.favorites, text=name, style="Favorite.TButton",
                                command=lambda value=location: self.select(value))
            button.grid(row=row, column=0, sticky="ew", pady=(0, 3))
            self.favorite_rows.append((location, button))
            actions = ttk.Button(self.favorites, text="…", image=self.controls.favorite_menu_icon,
                                 compound="image", style="FavoriteMenu.TButton")
            actions.configure(command=lambda anchor=actions, value=location: self.open_favorite_menu(anchor, value))
            actions.grid(row=row, column=1, padx=(4, 0), pady=(0, 3), sticky="ns")

    def open_favorite_menu(self, anchor, location):
        if self.favorite_menu is not None:
            previous_anchor = self.favorite_menu.anchor
            self.favorite_menu.dismiss(restore_focus=False)
            if previous_anchor is anchor:
                return
        self.favorite_menu = FavoriteActionsPopup(self, anchor, location)
        self.favorite_menu.post()

    def toggle_favorite(self):
        if self.selection is None:
            return
        existing = self.current_favorite()
        if existing is not None:
            self.remove_favorite(existing)
            return
        locations = self.preferences.favorites
        name = self.selection.name
        if name in ("地图选点", "经纬度选点"):
            name = self.tr("位置 %d") % (len(locations) + 1)
        name = FavoriteNameDialog(self, "收藏当前位置", name, "保存收藏").result
        if name is None:
            return
        if len(locations) == FAVORITE_LIMIT and not messagebox.askyesno(
            self.tr("最多收藏 5 个位置"), self.tr("是否覆盖最老的收藏“%@”？").replace("%@", locations[-1].name),
            parent=self.root,
        ):
            return
        locations.insert(0, replace(self.selection, name=name, manual=False))
        del locations[FAVORITE_LIMIT:]
        self.favorites_changed()

    def remove_favorite(self, location):
        self.preferences.favorites.remove(location)
        self.favorites_changed()

    def rename_favorite(self, location):
        name = FavoriteNameDialog(self, "修改收藏名称", location.name, "保存").result
        if name is not None:
            index = self.preferences.favorites.index(location)
            self.preferences.favorites[index] = replace(location, name=name)
            self.favorites_changed()

    def favorites_changed(self):
        self.render_favorites()
        self.update_selection()
        self.flush_preferences()

    def random_changed(self):
        self.preferences.random_enabled = self.random_enabled.get()
        self.preferences.random_range = self.random_range.get()
        self.render_random()
        self.flush_preferences()

    def render_random(self):
        value = self.random_range.get()
        if self.random_enabled.get():
            self.random_options.grid()
            template = "以选点为中心，在 %d × %d 米范围内随机；每次修改定位重新取点。"
            self.random_message.set(self.tr(template) % (value, value))
        else:
            self.random_options.grid_remove()
        for button, size in self.range_buttons:
            button.configure(text=self.tr("%d 米") % size)
        if self.last_random is None:
            self.last_random_label.grid_remove()
        else:
            self.last_random_text.set(f"{self.tr('上次随机发送（WGS84）')}\n{self.last_random[0]:.7f}, {self.last_random[1]:.7f}")
            self.last_random_label.grid()

    def update_search_hint(self):
        if not self.query.get() and self.root.focus_get() is not self.search_entry:
            self.search_hint.place(in_=self.search_entry, x=9, rely=0.5, anchor="w")
        else:
            self.search_hint.place_forget()

    def query_changed(self, *_args):
        self.search_generation += 1
        self.searching = False
        term = self.query.get().strip().casefold()
        candidates = self.recent_places + [(item.name, "", item.wgs84) for item in self.preferences.favorites]
        self.search_results = [place for place in candidates if term and term in place[0].casefold()][:5]
        self.set_search_message("")
        self.render_results()

    def set_search_message(self, text):
        self.search_message_key = text
        self.search_message.set(self.tr(text))

    def clear_search(self, _event=None):
        self.query.set("")

    def search(self, _event=None):
        query = self.query.get().strip()
        if not query or self.searching:
            return
        self.search_generation += 1
        self.searching = True
        self.search_results = []
        self.set_search_message("正在搜索…")
        self.render_results()
        language = self.preferences.language
        generation = self.search_generation

        def run():
            try:
                places = search_places(query, language)
                message = "" if places else "没有找到地点，可以直接输入经纬度。"
            except (OSError, ValueError):
                places, message = [], "搜索暂不可用，仍可输入经纬度选点。"
            self.search_output.put((generation, places, message))

        Thread(target=run, daemon=True).start()

    def render_results(self):
        self.update_search_hint()
        if self.query.get():
            self.clear_search_button.grid()
        else:
            self.clear_search_button.grid_remove()
        for child in self.results_panel.winfo_children():
            child.destroy()
        if self.search_message.get():
            self.search_feedback.grid(pady=(7, 0))
        else:
            self.search_feedback.grid_remove()
        if self.search_results:
            self.results_panel.grid()
        else:
            self.results_panel.grid_remove()
        for name, description, point in self.search_results:
            text = f"{name}\n{description}" if description else name
            ttk.Button(self.results_panel, text=text, style="SearchResult.TButton",
                       command=lambda n=name, p=point: self.select_search(n, p)).pack(fill="x", pady=(4, 0))

    def select_search(self, name, point):
        self.query.set(name)
        self.search_results = []
        self.render_results()
        self.select(Location(name, *point, "wgs84"))

    def open_settings(self):
        if self.favorite_menu is not None:
            self.favorite_menu.dismiss(restore_focus=False)
        if self.settings is not None and self.settings.winfo_exists():
            self.center_settings()
            self.settings.deiconify()
            self.settings.lift()
            return
        self.settings = window = tk.Toplevel(self.root)
        window.withdraw()
        window.transient(self.root)
        window.resizable(False, False)
        window.title(self.tr("设置"))
        content = ttk.Frame(window, padding=24, width=410)
        content.pack(fill="both", expand=True)
        options = (
            ("外观", "appearance", APPEARANCES),
            ("语言", "language", LANGUAGES),
            ("坐标系", "system", SYSTEMS),
        )
        for title, key, choices in options:
            self.label(ttk.Label, content, title, style="Heading.TLabel").pack(anchor="w", pady=(0, 7))
            group = ttk.Frame(content, style="Segment.TFrame", padding=2)
            group.pack(fill="x", pady=(0, 12))
            variable = tk.StringVar(window, value=getattr(self.preferences, key))

            for value, name in choices.items():
                self.label(ttk.Radiobutton, group, name, variable=variable, value=value, style="Toolbutton",
                           command=lambda setting=key, choice=variable: self.apply_setting(setting, choice.get())).pack(
                               side="left", expand=True, fill="x")
        self.label(ttk.Label, content, "用于手工输入经纬度；地图选点、搜索和收藏保留各自的坐标系。",
                   style="Muted.TLabel", wraplength=365).pack(anchor="w", pady=(0, 10))
        self.label(ttk.Label, content, "设置自动保存并立即生效。", style="Muted.TLabel").pack(anchor="w")
        ttk.Separator(content).pack(fill="x", pady=13)
        diagnostics = ttk.Frame(content)
        self.diagnostics = tk.Text(diagnostics, width=44, height=8, wrap="word", state="disabled",
                                   background=self.palette.surface, foreground=self.palette.text,
                                   relief="flat", padx=8, pady=8)
        self.diagnostics.pack(fill="both", expand=True, pady=(6, 8))
        self.label(ttk.Button, diagnostics, "导出诊断", command=self.export_diagnostics).pack(anchor="e")

        def toggle_diagnostics():
            if diagnostics.winfo_manager():
                diagnostics.pack_forget()
            else:
                self.refresh_diagnostics()
                diagnostics.pack(fill="both", expand=True)
            self.center_settings()

        self.label(ttk.Button, content, "连接诊断", command=toggle_diagnostics).pack(anchor="w")
        self.center_settings()
        window.deiconify()
        window.lift()
        window.update_idletasks()
        set_title_bar(window, dark_mode(self.preferences.appearance))

    def apply_setting(self, setting, value):
        if value == getattr(self.preferences, setting):
            if setting == "appearance":
                self.apply_appearance()
            return
        setattr(self.preferences, setting, value)
        if setting == "appearance":
            self.apply_appearance()
        elif setting == "language":
            self.refresh_language()
        elif self.selection and self.selection.manual:
            self.select(replace(self.selection, system=value), recenter=False, persist=False)
            self.preferences.last_selection = self.selection
        else:
            self.update_selection()
        self.plan_save()

    def center_settings(self):
        self.settings.update_idletasks()
        x = self.root.winfo_x() + (self.root.winfo_width() - self.settings.winfo_reqwidth()) // 2
        y = self.root.winfo_y() + (self.root.winfo_height() - self.settings.winfo_reqheight()) // 2
        self.settings.geometry(f"+{x}+{y}")

    def refresh_diagnostics(self):
        self.diagnostics.configure(state="normal")
        self.diagnostics.delete("1.0", "end")
        self.diagnostics.insert("1.0", self.diagnostics_text(10))
        self.diagnostics.configure(state="disabled")

    def diagnostics_text(self, limit=100):
        return "\n".join(f"{stamp}  {self.tr(label)}" for stamp, label in self.log[-limit:]) or self.tr("暂无诊断记录")

    def export_diagnostics(self):
        path = filedialog.asksaveasfilename(parent=self.settings, initialfile=self.tr("虚拟定位诊断.txt"),
                                            defaultextension=".txt", filetypes=[("Text", "*.txt")])
        if path:
            try:
                Path(path).write_text(self.status.get() + "\n" + self.diagnostics_text() + "\n", encoding="utf-8")
            except OSError:
                self.show_error("无法保存诊断文件。")

    def show_status_details(self):
        details = self.tr(self.error or self.message)
        if self.error and self.error_code:
            details += f"\n\n{self.tr('错误代码')} {self.error_code}"
        messagebox.showinfo(self.status.get().removesuffix("  ⓘ"), details, parent=self.root)

    def refresh_status(self):
        label = self.error or STAGES.get(self.stage, "正在处理")
        style = "Error.Status.TButton" if self.error or self.stage == "recovery_required" else {
            "ready": "Connected.Status.TButton",
            "simulating": "Connected.Status.TButton",
            "retrying": "Warning.Status.TButton",
        }.get(self.stage, "Status.TButton")
        status = f"{self.tr(label)}  ⓘ"
        if status != self.status.get():
            self.status.set(status)
        if style != self.status_button.cget("style"):
            self.status_button.configure(style=style)

    def show_error(self, message, *, code=""):
        self.error = message
        self.error_code = code
        self.append_log(message)
        if code:
            self.append_log(f"[{code}]")
        self.refresh_status()

    def append_log(self, message):
        self.log.append((strftime("%H:%M:%S"), message))
        del self.log[:-100]
        if self.settings is not None and self.settings.winfo_exists() and self.diagnostics.winfo_ismapped():
            self.refresh_diagnostics()

    def update_controls(self):
        idle = not self.closing and self.shutdown_deadline is None and (self.pending is None or self.pending[1] == "discover")
        connected = self.session is not None
        self.apply_button.state(["!disabled"] if idle and connected and self.selection else ["disabled"])
        self.clear_button.state(["!disabled"] if idle and connected else ["disabled"])
        self.random_toggle.state(["!disabled"] if idle else ["disabled"])
        for button, _ in self.range_buttons:
            button.state(["!disabled"] if idle else ["disabled"])
        self.favorite_button.state(["!disabled"] if self.selection else ["disabled"])
        self.recenter_button.state(["!disabled"] if self.selection else ["disabled"])
        busy = not self.closing and self.pending is not None and self.pending[1] != "discover"
        if busy and not self.progress_row.winfo_manager():
            self.progress_row.grid()
            self.progress.start(45)
        elif not busy and self.progress_row.winfo_manager():
            self.progress.stop()
            self.progress_row.grid_remove()

    def send(self, command, **values):
        if self.closing or self.shutdown_deadline is not None:
            return False
        try:
            if self.worker is None:
                self.worker = Worker(preview=self.preview, state_dir=self.state_dir)
            request = self.worker.request(command, **values)
        except OSError:
            self.stop_worker("无法向后台发送请求。")
            return False
        timeout = 780 if command == "prepare" else 45
        self.started = monotonic()
        self.pending = request, command, self.started + timeout
        if command != "discover":
            self.error = ""
        self.refresh_status()
        self.update_controls()
        return True

    def check_devices(self):
        if self.closing:
            return
        if window_in_move_loop():
            self.root.after(150, self.check_devices)
            return
        if self.session is None and self.pending is None and monotonic() >= self.next_attempt:
            self.send("discover")
        self.root.after(2000, self.check_devices)

    def cancel(self):
        if self.pending is not None and self.pending[1] != "discover":
            self.suppressed_device = self.active_device
            self.send("cancel")

    def set_location(self):
        if self.selection is None or self.session is None or self.pending is not None:
            return
        point = self.selection.wgs84
        self.pending_random = random_offset(point, self.random_range.get()) if self.random_enabled.get() else None
        self.preferences.last_selection = self.selection
        self.flush_preferences()
        self.location_sent = True
        latitude, longitude = self.pending_random or point
        self.send("setLocation", sessionId=self.session, latitude=latitude, longitude=longitude)

    def poll(self):
        if window_in_move_loop():
            self.root.after(80, self.poll)
            return
        while self.worker is not None:
            try:
                message = self.worker.messages.get_nowait()
            except Empty:
                break
            if isinstance(message, int):
                self.worker.close_input()
                self.worker = self.pending = self.session = self.shutdown_deadline = None
                if self.closing:
                    if message and self.location_sent and not self.preview:
                        self.warn_recovery()
                    self.root.destroy()
                    return
                self.next_attempt = monotonic() + 10
                self.stage = "recovery_required" if self.location_sent else "disconnected"
                self.show_error(self.worker_error or "后台已退出。若此前正在模拟，请在手机确认位置状态。")
                self.worker_error = None
                self.update_controls()
                break
            if self.shutdown_deadline is None:
                self.receive(message)
        self.poll_search()
        now = monotonic()
        if self.shutdown_deadline is not None and now >= self.shutdown_deadline:
            self.worker.process.kill()
            self.shutdown_deadline = float("inf")
        elif self.pending is not None:
            if now >= self.pending[2]:
                self.stop_worker("后台响应超时，请断开后重试。")
            elif self.pending[1] != "discover":
                elapsed = f"{now - self.started:.1f} {'s' if self.preferences.language == 'en' else '秒'}"
                if elapsed != self.elapsed.get():
                    self.elapsed.set(elapsed)
        active = self.pending or self.searching or self.shutdown_deadline is not None
        self.root.after(40 if active else 200, self.poll)

    def poll_search(self):
        while True:
            try:
                generation, results, message = self.search_output.get_nowait()
            except Empty:
                return
            if generation == self.search_generation:
                self.searching = False
                self.search_results = results
                self.recent_places = list(dict.fromkeys(results + self.recent_places))[:20]
                self.set_search_message(message)
                self.render_results()

    def receive(self, message):
        event = message.get("event")
        if event == "connectionLost":
            self.session = None
            self.stage = "recovery_required" if self.location_sent else "disconnected"
            self.show_error("连接已断开，请在手机确认位置状态。", code=message.get("errorCode", ""))
        elif event == "stage" and (stage := message.get("stage")) in STAGES:
            self.stage = stage
            if self.pending and self.pending[1] == "prepare" and stage not in ("disconnected", "recovery_required"):
                self.preparation_stage = stage
            self.append_log(STAGES[stage])
        elif self.pending is not None and message.get("requestId") == self.pending[0]:
            command = self.pending[1]
            self.pending = None
            self.complete(command, message)
        elif message.get("requestId") is None and message.get("ok") is False:
            self.stop_worker(message["message"])
        self.refresh_status()
        self.update_controls()

    def complete(self, command, response):
        if not response["ok"]:
            self.handle_failure(command, response)
            return
        data = response["data"]
        match command:
            case "discover":
                ids = sorted(device["id"] for device in data["devices"])
                if self.suppressed_device not in ids:
                    self.suppressed_device = None
                if not ids:
                    self.active_device = None
                    if self.stage != "recovery_required":
                        self.stage = "disconnected"
                        self.error = ""
                elif ids[0] != self.suppressed_device:
                    self.active_device = ids[0]
                    self.preparation_stage = "discovering"
                    self.message = "正在自动连接 iPhone，请保持手机解锁。"
                    self.send("prepare", deviceId=self.active_device)
            case "prepare":
                self.session = data["sessionId"]
                self.stage = "ready"
                self.location_sent = False
                self.message = "设备已就绪。选择目标位置后，点击修改定位。"
            case "setLocation":
                self.stage = "simulating"
                self.last_random = self.pending_random
                self.render_random()
                self.message = "预览：模拟指令已发送，未操作真实设备。" if self.preview else data["verification"]
            case "clear":
                self.stage = "ready"
                self.location_sent = False
                self.message = "预览：模拟停止请求完成。" if self.preview else data["verification"]
                self.append_log("清除请求已发送，恢复结果待手机确认")
            case "cancel":
                self.session = None
                self.stage = "disconnected"
                self.message = "操作已取消。重新插入 iPhone 后会自动连接。"

    def handle_failure(self, command, response):
        if response["errorCode"] == "SESSION_LIMIT":
            self.stop_worker(response["message"])
            return
        if command in {"discover", "prepare"}:
            self.next_attempt = monotonic() + 10
        if command == "prepare" and response["errorCode"] == "APPLE_SIGNING_CONSENT_REQUIRED":
            if messagebox.askyesno(
                self.tr("Apple 开发镜像签名"),
                self.tr("此 iPhone 需要个性化开发镜像。是否允许本次连接向 Apple 发送设备硬件标识和 nonce 获取签名？"),
                parent=self.root,
            ):
                self.send("prepare", deviceId=self.active_device, allowAppleSigning=True)
                return
            self.suppressed_device = self.active_device
        if command == "prepare" and self.preparation_stage in DEVELOPER_STAGES:
            self.suppressed_device = self.active_device
        if command == "cancel":
            self.session = None
        self.show_error(response["message"], code=response["errorCode"])

    def stop_worker(self, error=None):
        self.pending = None
        if self.worker is not None:
            self.worker_error = error
            self.worker.close_input()
            self.shutdown_deadline = monotonic() + 20
            self.status.set(self.tr("正在关闭后台…"))
        elif error:
            self.show_error(error)
        self.update_controls()

    def warn_recovery(self):
        messagebox.showwarning(self.tr("定位状态待确认"),
                               self.tr("请重新连接 iPhone，发送还原定位并在手机地图上确认。"), parent=self.root)

    def close(self):
        if self.closing:
            return
        self.closing = True
        if self.favorite_menu is not None:
            self.favorite_menu.dismiss(restore_focus=False)
        if self.preference_job is not None:
            self.flush_preferences()
        if self.worker is None:
            if self.location_sent and not self.preview:
                self.warn_recovery()
            self.root.destroy()
        elif self.shutdown_deadline is None:
            self.stop_worker()


def main():
    parser = argparse.ArgumentParser(description="虚拟定位 Windows 桌面客户端")
    parser.add_argument("--preview", action="store_true", help="使用模拟设备预览")
    args = parser.parse_args()
    root = tk.Tk()
    Window(root, preview=args.preview)
    root.mainloop()


if __name__ == "__main__":
    main()
