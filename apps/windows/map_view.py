"""Slippy-map view and place search for the Windows desktop layout."""
from collections import OrderedDict
from email.utils import parsedate_to_datetime
from functools import lru_cache
import json
import math
import os
from queue import Empty, Queue
import re
import sqlite3
from threading import Thread
from time import monotonic, time
import tkinter as tk
from tkinter import ttk
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import webbrowser

from .appearance import window_in_move_loop
from .locations import parse_coordinate


TILE_SIZE = 256
MAX_LATITUDE = 85.05112878
USER_AGENT = "VirtualLocation-Windows/0.1 (+https://github.com/forgeyao/virtual-location)"
TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
SEARCH_URL = "https://photon.komoot.io/api/"


def project(latitude, longitude, zoom):
    world = TILE_SIZE << zoom
    latitude = max(-MAX_LATITUDE, min(MAX_LATITUDE, latitude))
    return ((longitude + 180) / 360 * world,
            (1 - math.asinh(math.tan(math.radians(latitude))) / math.pi) * world / 2)


def unproject(x, y, zoom):
    world = TILE_SIZE << zoom
    y = max(0, min(world, y))
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / world)))), (x / world * 360) % 360 - 180


@lru_cache(maxsize=32)
def search_places(query, language):
    endpoint = os.environ.get("VIRTUAL_LOCATION_SEARCH_URL", SEARCH_URL)
    parameters = {"q": query, "limit": 5}
    if language == "en":
        parameters["lang"] = "en"
    url = endpoint + ("&" if "?" in endpoint else "?") + urlencode(parameters)
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urlopen(request, timeout=8) as response:
        data = json.loads(response.read(512 * 1024))
    places = []
    for feature in data.get("features", []):
        coordinates = feature.get("geometry", {}).get("coordinates", [])
        if len(coordinates) < 2:
            continue
        point = parse_coordinate(coordinates[1], coordinates[0])
        properties = feature.get("properties", {})
        name = properties.get("name") or properties.get("street") or properties.get("city")
        if point and name:
            address = dict.fromkeys(properties.get(key) for key in ("city", "state", "country"))
            description = " · ".join(part for part in address if part and part != name)
            places.append((name, description, point))
    return places[:5]


def cache_expiration(headers):
    age = re.search(r"\bmax-age=(\d+)", headers.get("Cache-Control", ""))
    if age:
        return time() + int(age[1]) - int(headers.get("Age", "0") or 0)
    if expires := headers.get("Expires"):
        try:
            return parsedate_to_datetime(expires).timestamp()
        except (TypeError, ValueError, OverflowError):
            pass
    return time() + 7 * 24 * 3600


def tile_data(database, url):
    record = database.execute("SELECT png, expires, etag, modified FROM tiles WHERE url=?", (url,)).fetchone()
    if record and record[1] > time():
        return record[0]
    headers = {"User-Agent": USER_AGENT, "Accept": "image/png"}
    if record and record[2]:
        headers["If-None-Match"] = record[2]
    if record and record[3]:
        headers["If-Modified-Since"] = record[3]
    try:
        with urlopen(Request(url, headers=headers), timeout=6) as response:
            png = response.read(1024 * 1024)
            if not png.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Expected a PNG map tile")
            metadata = (cache_expiration(response.headers), response.headers.get("ETag"),
                        response.headers.get("Last-Modified"))
    except HTTPError as error:
        if error.code == 304 and record:
            png = record[0]
            metadata = cache_expiration(error.headers), record[2], record[3]
        else:
            raise
    database.execute("INSERT OR REPLACE INTO tiles VALUES (?, ?, ?, ?, ?)", (url, png, *metadata))
    database.commit()
    return png


class MapView(ttk.Frame):
    def __init__(self, master, on_select, cache, *, translate):
        super().__init__(master)
        self.on_select, self.translate = on_select, translate
        self.tile_url = os.environ.get("VIRTUAL_LOCATION_TILE_URL", TILE_URL)
        self.zoom = 14
        self.center = project(31.2304, 121.4737, self.zoom)
        self.selection = None
        self.selection_name = ""
        self.press = None
        self.dragging = False
        self.canvas_size = None
        self.refresh_job = self.receive_job = self.draw_job = None
        self.wanted = set()
        self.pending = set()
        self.failed_until = {}
        self.images = OrderedDict()
        self.jobs, self.results = Queue(), Queue()
        self.closed = False
        self.base, self.foreground = "#e1e9e7", "#25333a"
        self.canvas = tk.Canvas(self, highlightthickness=0, background=self.base)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.canvas_resized)
        self.canvas.bind("<ButtonPress-1>", self.begin_pan)
        self.canvas.bind("<B1-Motion>", self.pan)
        self.canvas.bind("<ButtonRelease-1>", self.end_pan)
        self.canvas.bind("<MouseWheel>", self.scroll)
        self.bind("<Destroy>", self.close, add=True)

        controls = ttk.Frame(self, style="Card.TFrame", padding=3)
        controls.place(relx=1, x=-16, y=16, anchor="ne")
        ttk.Label(controls, text="▲ N", anchor="center", style="Surface.TLabel").pack(fill="x", pady=(2, 4))
        ttk.Button(controls, text="+", width=3, style="SurfaceIcon.TButton", command=lambda: self.change_zoom(1)).pack()
        ttk.Button(controls, text="−", width=3, style="SurfaceIcon.TButton", command=lambda: self.change_zoom(-1)).pack()
        self.attribution = tk.Label(self, text="© OpenStreetMap contributors", cursor="hand2", padx=5)
        self.attribution.place(relx=1, rely=1, x=-4, y=-4, anchor="se")
        self.attribution.bind("<Button-1>", lambda _event: webbrowser.open("https://www.openstreetmap.org/copyright"))

        try:
            cache.mkdir(parents=True, exist_ok=True)
            self.cache = str(cache / "tiles.sqlite3")
        except OSError:
            self.cache = ":memory:"
        self.threads = [Thread(target=self.load_tiles, daemon=True) for _ in range(2)]
        for thread in self.threads:
            thread.start()

    def load_tiles(self):
        try:
            database = sqlite3.connect(self.cache, timeout=5)
            self.create_cache(database)
        except sqlite3.Error:
            database = sqlite3.connect(":memory:")
            self.create_cache(database)
        with database:
            while not self.closed and (key := self.jobs.get()) is not None:
                if key not in self.wanted:
                    self.results.put((key, None, False))
                    continue
                try:
                    url = self.tile_url.format(z=key[0], x=key[1], y=key[2])
                    self.results.put((key, tile_data(database, url), False))
                except (KeyError, OSError, ValueError, sqlite3.Error):
                    self.results.put((key, None, True))
        database.close()

    @staticmethod
    def create_cache(database):
        database.execute("CREATE TABLE IF NOT EXISTS tiles (url TEXT PRIMARY KEY, png BLOB, expires REAL, etag TEXT, modified TEXT)")
        database.execute("DELETE FROM tiles WHERE expires < ?", (time() - 30 * 24 * 3600,))
        database.commit()

    def close(self, event):
        if event.widget is self and not self.closed:
            self.closed = True
            self.wanted = set()
            for job in (self.refresh_job, self.receive_job, self.draw_job):
                if job is not None:
                    self.after_cancel(job)
            for _ in range(2):
                self.jobs.put(None)

    def set_appearance(self, dark, card, text):
        self.base = "#303d3e" if dark else "#e1e9e7"
        self.foreground = text
        self.canvas.configure(background=self.base)
        self.attribution.configure(background=card, foreground=text)
        self.queue_draw()

    def set_selection(self, point, name, *, recenter=False):
        marker_changed = (point, name) != (self.selection, self.selection_name)
        viewport = self.zoom, self.center
        self.selection, self.selection_name = point, name
        if recenter and point is not None:
            self.zoom = max(self.zoom, 16)
            self.center = project(*point, self.zoom)
        if viewport != (self.zoom, self.center):
            self.changed()
        elif marker_changed:
            self.queue_draw()

    def origin(self):
        return self.center[0] - self.canvas.winfo_width() / 2, self.center[1] - self.canvas.winfo_height() / 2

    def begin_pan(self, event):
        self.press = event.x, event.y, self.center
        self.dragging = False

    def pan(self, event):
        if self.press is None:
            return
        x, y, center = self.press
        dx, dy = event.x - x, event.y - y
        if not self.dragging and abs(dx) < 4 and abs(dy) < 4:
            return
        self.dragging = True
        world = TILE_SIZE << self.zoom
        self.center = (center[0] - dx) % world, max(0, min(world, center[1] - dy))
        self.changed()

    def end_pan(self, event):
        if self.press is not None and not self.dragging:
            x, y = self.origin()
            self.on_select(*unproject(x + event.x, y + event.y, self.zoom))
        self.press = None
        self.dragging = False

    def scroll(self, event):
        self.change_zoom(1 if event.delta > 0 else -1, point=(event.x, event.y))

    def change_zoom(self, step, point=None):
        zoom = max(2, min(19, self.zoom + step))
        if zoom == self.zoom:
            return
        half_x, half_y = self.canvas.winfo_width() / 2, self.canvas.winfo_height() / 2
        x, y = point or (half_x, half_y)
        x, y = x - half_x, y - half_y
        scale = 2 ** (zoom - self.zoom)
        world = TILE_SIZE << zoom
        self.center = ((self.center[0] + x) * scale - x) % world, max(0, min(world, (self.center[1] + y) * scale - y))
        self.zoom = zoom
        self.changed()

    def canvas_resized(self, event):
        size = (event.width, event.height)
        if size != self.canvas_size:
            self.canvas_size = size
            self.changed()

    def changed(self):
        self.queue_draw()
        if self.refresh_job is not None:
            self.after_cancel(self.refresh_job)
        self.refresh_job = self.after(140, self.load_visible)

    def queue_draw(self, delay=16):
        if self.draw_job is None:
            self.draw_job = self.after(delay, self.draw)

    def visible_tiles(self):
        x, y = self.origin()
        right, bottom = x + self.canvas.winfo_width(), y + self.canvas.winfo_height()
        count = 1 << self.zoom
        for row in range(max(0, math.floor(y / TILE_SIZE)), min(count, math.ceil(bottom / TILE_SIZE))):
            for column in range(math.floor(x / TILE_SIZE), math.ceil(right / TILE_SIZE)):
                yield (self.zoom, column % count, row), column * TILE_SIZE - x, row * TILE_SIZE - y

    def load_visible(self):
        self.refresh_job = None
        if window_in_move_loop():
            self.refresh_job = self.after(100, self.load_visible)
            return
        tiles = [key for key, _, _ in self.visible_tiles()]
        self.wanted = set(tiles)
        now = monotonic()
        for key in tiles:
            if key not in self.images and key not in self.pending and now >= self.failed_until.get(key, 0):
                self.pending.add(key)
                self.jobs.put(key)
        if self.pending and self.receive_job is None:
            self.receive_job = self.after(40, self.receive_tiles)

    def receive_tiles(self):
        self.receive_job = None
        if window_in_move_loop():
            self.receive_job = self.after(100, self.receive_tiles)
            return
        changed = False
        # Decode a small batch so cached tiles cannot monopolize the Tk event loop.
        for _ in range(4):
            try:
                key, png, failed = self.results.get_nowait()
            except Empty:
                break
            self.pending.discard(key)
            if png is not None:
                try:
                    self.images[key] = tk.PhotoImage(master=self, data=png, format="png")
                    self.images.move_to_end(key)
                    if len(self.images) > 96:
                        self.images.popitem(last=False)
                    changed = True
                except tk.TclError:
                    failed = True
            if failed:
                self.failed_until[key] = monotonic() + 30
                changed = True
        if changed:
            self.queue_draw()
        if self.pending:
            delay = 80 if self.results.empty() else 16
            self.receive_job = self.after(delay, self.receive_tiles)

    def draw(self):
        self.draw_job = None
        if window_in_move_loop():
            self.queue_draw(delay=80)
            return
        canvas = self.canvas
        width, height = canvas.winfo_width(), canvas.winfo_height()
        canvas.delete("all")
        tiles = list(self.visible_tiles())
        for key, x, y in tiles:
            if key in self.images:
                canvas.create_image(x, y, image=self.images[key], anchor="nw")
                self.images.move_to_end(key)
        if tiles and not any(key in self.images for key, _, _ in tiles):
            label = "地图数据暂不可用" if all(key in self.failed_until for key, _, _ in tiles) else "正在加载地图…"
            canvas.create_text(width / 2, 92, text=self.translate(label), fill=self.foreground)
        if self.selection is not None:
            x, y = project(*self.selection, self.zoom)
            world = TILE_SIZE << self.zoom
            offset = (x - self.center[0] + world / 2) % world - world / 2
            x, y = width / 2 + offset, y - self.origin()[1]
            canvas.create_polygon(x - 9, y - 17, x + 9, y - 17, x, y, fill="#0d8279")
            canvas.create_oval(x - 12, y - 33, x + 12, y - 9, fill="#0d8279", outline="white", width=1)
            canvas.create_oval(x - 3, y - 24, x + 3, y - 18, fill="white", outline="")
            canvas.create_text(x, y - 41, text=self.selection_name, fill="#153531", font=("Segoe UI", 10, "bold"))
        latitude = unproject(*self.center, self.zoom)[0]
        metres_per_pixel = 40_075_016.686 * math.cos(math.radians(latitude)) / (TILE_SIZE << self.zoom)
        scale = 10 ** math.floor(math.log10(metres_per_pixel * 85))
        scale = max(scale * n for n in (1, 2, 5) if scale * n <= metres_per_pixel * 85)
        y = height - 17
        canvas.create_line(15, y, 15 + scale / metres_per_pixel, y, width=2, fill=self.foreground)
        canvas.create_text(15, y - 5, anchor="sw", fill=self.foreground,
                           text=f"{scale/1000:g} km" if scale >= 1000 else f"{scale:g} m")
