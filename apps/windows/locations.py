"""Coordinate handling and local selection state for the Windows desktop UI."""
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import random
from tempfile import NamedTemporaryFile


SYSTEMS = {"gcj02": "GCJ-02（国内地图）", "wgs84": "WGS84（GPS）"}
RANGES = (50, 100, 150, 200)
FAVORITE_LIMIT = 5


def parse_coordinate(latitude, longitude):
    try:
        latitude, longitude = float(latitude), float(longitude)
    except (TypeError, ValueError, OverflowError):
        return None
    if -90 <= latitude <= 90 and -180 <= longitude <= 180:
        return latitude, longitude
    return None


def gcj02_offset(latitude, longitude):
    # Same forward equations as Coordinate.swift (see THIRD_PARTY_NOTICES.md).
    x, y = longitude - 105, latitude - 35
    pi = math.pi
    sin = math.sin
    wave = (20 * sin(6 * x * pi) + 20 * sin(2 * x * pi)) * 2 / 3
    lat = -100 + 2*x + 3*y + 0.2*y*y + 0.1*x*y + 0.2*math.sqrt(abs(x)) + wave
    lat += (20*sin(y*pi) + 40*sin(y*pi/3)) * 2/3
    lat += (160*sin(y*pi/12) + 320*sin(y*pi/30)) * 2/3
    lon = 300 + x + 2*y + 0.1*x*x + 0.1*x*y + 0.1*math.sqrt(abs(x)) + wave
    lon += (20*sin(x*pi) + 40*sin(x*pi/3)) * 2/3
    lon += (150*sin(x*pi/12) + 300*sin(x*pi/30)) * 2/3
    axis, eccentricity = 6378245.0, 0.00669342162296594323
    radians = math.radians(latitude)
    magic = 1 - eccentricity * sin(radians)**2
    root = math.sqrt(magic)
    return (lat * 180 / (axis * (1-eccentricity) / (magic*root) * pi),
            lon * 180 / (axis / root * math.cos(radians) * pi))


def to_wgs84(point, system):
    latitude, longitude = point
    if system == "wgs84" or not (3.86 <= latitude <= 53.55 and 73.66 <= longitude <= 135.05):
        return point
    estimate_lat, estimate_lon = point
    for _ in range(10):
        delta_lat, delta_lon = gcj02_offset(estimate_lat, estimate_lon)
        next_lat, next_lon = latitude - delta_lat, longitude - delta_lon
        if max(abs(next_lat - estimate_lat), abs(next_lon - estimate_lon)) < 1e-10:
            return next_lat, next_lon
        estimate_lat, estimate_lon = next_lat, next_lon
    return estimate_lat, estimate_lon


def random_offset(point, side):
    half = side / 2
    east, north = random.uniform(-half, half), random.uniform(-half, half)
    angle = math.hypot(east, north) / 6_371_008.8
    bearing = math.atan2(east, north)
    latitude, longitude = map(math.radians, point)
    sin_latitude = (math.sin(latitude) * math.cos(angle)
                    + math.cos(latitude) * math.sin(angle) * math.cos(bearing))
    target_latitude = math.asin(max(-1, min(1, sin_latitude)))
    target_longitude = longitude + math.atan2(
        math.sin(bearing) * math.sin(angle) * math.cos(latitude),
        math.cos(angle) - math.sin(latitude) * math.sin(target_latitude),
    )
    return math.degrees(target_latitude), (math.degrees(target_longitude) + 180) % 360 - 180


@dataclass(frozen=True)
class Location:
    name: str
    latitude: float
    longitude: float
    system: str
    manual: bool = False

    @property
    def wgs84(self):
        return to_wgs84((self.latitude, self.longitude), self.system)

    @classmethod
    def load(cls, value):
        if not isinstance(value, dict) or value.get("system") not in SYSTEMS:
            return None
        point = parse_coordinate(value.get("latitude"), value.get("longitude"))
        name = value.get("name")
        if point and isinstance(name, str) and name.strip():
            return cls(name, *point, value["system"], value.get("manual") is True)
        return None

    def matches(self, other):
        return all(abs(a - b) < 1e-7 for a, b in zip(self.wgs84, other.wgs84))


class Preferences:
    def __init__(self, path):
        self.path = Path(path)
        self.error = ""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Expected a settings object")
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError):
            data = {}
            self.error = "无法读取设置，已使用默认设置。"

        self.appearance = data.get("appearance", "system")
        self.language = "en" if data.get("language") == "en" else "zh-Hans"
        self.system = "wgs84" if data.get("system") == "wgs84" else "gcj02"
        self.random_enabled = data.get("random_enabled") is True
        self.random_range = data.get("random_range", 50)
        if self.random_range not in RANGES:
            self.random_range = 50
        self.last_selection = Location.load(data.get("last_selection"))
        favorites = data.get("favorites")
        self.favorites = [] if not isinstance(favorites, list) else [
            location for value in favorites[:FAVORITE_LIMIT] if (location := Location.load(value))
        ]

    def save(self):
        data = {
            "appearance": self.appearance,
            "language": self.language,
            "system": self.system,
            "random_enabled": self.random_enabled,
            "random_range": self.random_range,
            "last_selection": asdict(self.last_selection) if self.last_selection else None,
            "favorites": [asdict(location) for location in self.favorites],
        }
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(data, stream, ensure_ascii=False, indent=2)
            temporary.replace(self.path)
            self.error = ""
        except (OSError, ValueError):
            self.error = "无法保存设置，请检查本地存储权限。"
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
