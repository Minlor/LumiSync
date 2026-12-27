"""Typed sync preferences passed explicitly into the sync engine.

The GUI, command line and sync workers previously shared mutable module-level
``SYNC`` and ``BRIGHTNESS`` namespaces.  Every frame read the globals, so a
value could change (or be reset by a test) halfway through a session.  A
``SyncSettings`` instance is now owned by the controller and passed to the
worker; live edits mutate that one object instead of a process-wide global.
"""

from __future__ import annotations

import json
import math
from copy import copy
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Dict, Mapping

from ..sync import audio
from .options import BRIGHTNESS, SYNC

# QSettings keys for the tunables exposed in the Settings page. Kept here so
# the loader, the controller and the UI share one source of truth.
SYNC_SETTINGS_KEYS = {
    "smoothing": "sync/smoothing",
    "saturation": "sync/saturation",
    "gamma_correct": "sync/gamma_correct",
    "monitor_fps": "sync/monitor_fps",
    "music_gain": "sync/music_gain",
    "music_auto_gain": "sync/music_auto_gain",
    "music_smoothing": "sync/music_smoothing",
    "music_palette": "sync/music_palette",
    "music_solid_color": "sync/music_solid_color",
    "music_custom_colors": "sync/music_custom_colors",
    "music_reaction": "sync/music_reaction",
    "monitor_brightness": "sync/monitor/brightness",
    "monitor_boost": "sync/monitor/boost",
    "music_brightness": "sync/music/brightness",
    "monitor_display": "sync/monitor_display",
    # One JSON object {device key: level}, only lights not at 100%.
    "device_brightness": "sync/device_brightness",
}

# Per-light sync brightness: a level per device key (``groups.device_key``),
# multiplied with the mode's brightness. 100% is the default and not stored.
DEVICE_BRIGHTNESS_MIN = 0.1
DEVICE_BRIGHTNESS_MAX = 1.0
DEVICE_BRIGHTNESS_DEFAULT = 1.0


# Fields resolved at runtime and never written to settings.json or QSettings.
RUNTIME_ONLY_FIELDS = frozenset({"monitor_display_name"})
_MUSIC_COLOR_FIELDS = ("music_solid_color", "music_custom_colors")


def _rgb(value: Any) -> audio.RGB | None:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    if any(type(channel) is not int or not 0 <= channel <= 255 for channel in value):
        return None
    return value[0], value[1], value[2]


def _custom_colors(value: Any, fallback: tuple[audio.RGB, ...]) -> tuple[audio.RGB, ...]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return fallback
    colors = tuple(color for entry in value if (color := _rgb(entry)) is not None)
    return colors if len(colors) == 3 else fallback


def _coerce_float(value: Any, fallback: float, low: float, high: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return fallback
    if not math.isfinite(result):
        return fallback
    return max(low, min(high, result))


def _coerce_int(value: Any, fallback: int, low: int, high: int) -> int:
    return int(_coerce_float(value, float(fallback), float(low), float(high)))


def coerce_device_level(value: Any) -> float:
    """One per-light level, 0.1-1.0; anything unreadable is 100%."""
    try:
        level = float(value)
    except (TypeError, ValueError):
        return DEVICE_BRIGHTNESS_DEFAULT
    if math.isnan(level) or math.isinf(level):
        return DEVICE_BRIGHTNESS_DEFAULT
    return max(DEVICE_BRIGHTNESS_MIN, min(DEVICE_BRIGHTNESS_MAX, level))


def coerce_device_brightness(value: Any) -> Dict[str, float]:
    """Read the per-light levels from a mapping or its JSON text.

    Garbage (unreadable JSON, a non-object, empty keys, non-numeric levels)
    is dropped, which reads as 100% for that light. Levels for lights that
    are not in the inventory right now are kept.
    """
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", "replace")
    if isinstance(value, str):
        try:
            value = json.loads(value) if value.strip() else {}
        except ValueError:
            return {}
    if not isinstance(value, Mapping):
        return {}
    levels: Dict[str, float] = {}
    for key, raw in value.items():
        if not isinstance(key, str) or not key or isinstance(raw, bool):
            continue
        try:
            float(raw)
        except (TypeError, ValueError):
            continue
        level = coerce_device_level(raw)
        if level != DEVICE_BRIGHTNESS_DEFAULT:
            levels[key] = level
    return levels


def _coerce_bool(value: Any, fallback: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return fallback


@dataclass
class SyncSettings:
    """All tuning knobs for one monitor or music sync session."""

    # Monitor sync
    monitor_fps: int = 45
    smoothing: float = 0.55
    gamma_correct: bool = True
    saturation: float = 1.15
    delta_threshold: int = 3
    monitor_brightness: float = 0.75
    monitor_boost: float = 1.0
    monitor_display: int = 0
    # Runtime only, never persisted: the GUI resolves ``monitor_display`` (an
    # index into Qt's screen list) to that screen's name so capture can find
    # the same display on any graphics adapter.
    monitor_display_name: str = field(default="", compare=False)

    # Music sync
    music_fps: int = 60
    music_gain: float = 1.7
    music_auto_gain: bool = True
    music_smoothing: float = 0.6
    music_palette: str = audio.PALETTE_RGB
    music_solid_color: audio.RGB = audio.DEFAULT_SOLID_COLOR
    music_custom_colors: tuple[audio.RGB, ...] = audio.DEFAULT_CUSTOM_COLORS
    music_reaction: str = audio.REACTION_FLOW
    music_brightness: float = 0.85

    # Both modes: per-light level {device key: 0.1-1.0}, multiplied with the
    # mode brightness. Lights not listed are at 100%. Replaced as a whole
    # (never mutated in place) so a running session reads a consistent copy.
    device_brightness: Dict[str, float] = field(default_factory=dict)

    @classmethod
    def from_options(cls) -> "SyncSettings":
        """Build defaults from the historical option namespaces."""
        return cls(
            monitor_fps=int(SYNC.monitor_fps),
            smoothing=float(SYNC.smoothing),
            gamma_correct=bool(SYNC.gamma_correct),
            saturation=float(SYNC.saturation),
            delta_threshold=int(SYNC.delta_threshold),
            monitor_brightness=float(BRIGHTNESS.monitor),
            monitor_boost=float(getattr(SYNC, "monitor_boost", 1.0)),
            music_fps=int(SYNC.music_fps),
            music_gain=float(SYNC.music_gain),
            music_auto_gain=bool(SYNC.music_auto_gain),
            music_smoothing=float(SYNC.music_smoothing),
            music_palette=str(SYNC.music_palette),
            music_reaction=str(SYNC.music_reaction),
            music_brightness=float(BRIGHTNESS.music),
        )

    @classmethod
    def from_mapping(
        cls,
        values: Mapping[str, Any] | None,
        *,
        fallback: "SyncSettings | None" = None,
    ) -> "SyncSettings":
        """Read field names or legacy ``sync/*`` keys, coercing every value."""
        base = fallback or cls()
        values = values or {}

        def value(name: str) -> Any:
            raw = values.get(name, values.get(SYNC_SETTINGS_KEYS.get(name, name)))
            # QSettings uses JSON text so nested colours never need a Qt
            # Python object. The shared settings file holds ordinary arrays.
            if name in _MUSIC_COLOR_FIELDS and isinstance(raw, str):
                try:
                    return json.loads(raw)
                except ValueError:
                    return None
            return raw

        return cls(
            monitor_fps=_coerce_int(value("monitor_fps"), base.monitor_fps, 10, 144),
            smoothing=_coerce_float(value("smoothing"), base.smoothing, 0.05, 1.0),
            gamma_correct=_coerce_bool(value("gamma_correct"), base.gamma_correct),
            saturation=_coerce_float(value("saturation"), base.saturation, 1.0, 2.0),
            delta_threshold=_coerce_int(value("delta_threshold"), base.delta_threshold, 0, 255),
            monitor_brightness=_coerce_float(
                value("monitor_brightness"), base.monitor_brightness, 0.1, 1.0
            ),
            monitor_boost=_coerce_float(
                value("monitor_boost"), base.monitor_boost, 1.0, 1.5
            ),
            monitor_display=max(0, _coerce_int(value("monitor_display"), base.monitor_display, 0, 16)),
            music_fps=_coerce_int(value("music_fps"), base.music_fps, 10, 144),
            music_gain=_coerce_float(value("music_gain"), base.music_gain, 0.5, 4.0),
            music_auto_gain=_coerce_bool(value("music_auto_gain"), base.music_auto_gain),
            music_smoothing=_coerce_float(
                value("music_smoothing"), base.music_smoothing, 0.05, 1.0
            ),
            music_palette=(
                str(value("music_palette"))
                if str(value("music_palette")) in audio.PALETTES
                else base.music_palette
            ),
            music_solid_color=_rgb(value("music_solid_color")) or base.music_solid_color,
            music_custom_colors=_custom_colors(value("music_custom_colors"), base.music_custom_colors),
            music_reaction=(
                str(value("music_reaction"))
                if str(value("music_reaction")) in audio.REACTIONS
                else base.music_reaction
            ),
            music_brightness=_coerce_float(
                value("music_brightness"), base.music_brightness, 0.1, 1.0
            ),
            device_brightness=(
                coerce_device_brightness(value("device_brightness"))
                if value("device_brightness") is not None
                else dict(base.device_brightness)
            ),
        )

    @classmethod
    def from_qsettings(cls, settings) -> "SyncSettings":
        """Load from Qt's ``QSettings`` (values often round-trip as strings)."""
        fallback = cls.from_options()
        values = {
            field_name: settings.value(key, getattr(fallback, field_name))
            for field_name, key in SYNC_SETTINGS_KEYS.items()
            if field_name != "device_brightness"
        }
        # Stored as JSON text; a missing key reads as "no lights adjusted".
        values["device_brightness"] = settings.value(SYNC_SETTINGS_KEYS["device_brightness"], "")
        return cls.from_mapping(values, fallback=fallback)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for name in RUNTIME_ONLY_FIELDS:
            data.pop(name, None)
        return data

    def to_qsettings(self, settings) -> None:
        for name in SYNC_SETTINGS_KEYS:
            if name == "device_brightness":
                settings.setValue(SYNC_SETTINGS_KEYS[name], self.device_brightness_json())
            elif name in _MUSIC_COLOR_FIELDS:
                settings.setValue(SYNC_SETTINGS_KEYS[name], json.dumps(getattr(self, name)))
            else:
                settings.setValue(SYNC_SETTINGS_KEYS[name], getattr(self, name))

    def music_palette_colors(self, palette: str) -> tuple[audio.RGB, ...] | None:
        """An immutable snapshot for every light rendering the same audio frame."""
        if palette == audio.PALETTE_SOLID:
            return (self.music_solid_color,)
        if palette == audio.PALETTE_CUSTOM:
            return self.music_custom_colors
        return None

    def device_brightness_json(self) -> str:
        """The per-light levels as stored in QSettings (non-default entries only)."""
        return json.dumps(coerce_device_brightness(self.device_brightness), sort_keys=True)

    def copy(self) -> "SyncSettings":
        return SyncSettings(**asdict(self))

    def for_frame(self) -> "SyncSettings":
        """Use one set of controls for all lights on this frame.

        Colours are tuples and per-light levels are replaced on edit, so a
        shallow snapshot avoids copying the whole inventory on every tick.
        """
        return copy(self)

    def apply_tuning(self, values: Mapping[str, Any]) -> None:
        """Validate the selected controls, then publish them in one update."""
        validated = self.from_mapping(values, fallback=self)
        changes = {
            key: getattr(validated, key) for key in values
            if key in SYNC_SETTINGS_KEYS and key not in ("monitor_display", "device_brightness")
        }
        vars(self).update(changes)

    def update_from(self, other: "SyncSettings") -> None:
        """Copy values into this instance so running workers see live edits.

        Runtime-only fields belong to whoever resolved them (the GUI's screen
        name); a settings object loaded from disk never carries them.
        """
        for item in fields(self):
            if item.name in RUNTIME_ONLY_FIELDS:
                continue
            value = getattr(other, item.name)
            if item.name == "device_brightness":
                value = dict(value)
            setattr(self, item.name, value)

    def brightness_for(self, mode: str) -> float:
        return self.music_brightness if mode == "music" else self.monitor_brightness

    def set_brightness(self, mode: str, value: float) -> None:
        value = _coerce_float(value, self.brightness_for(mode), 0.1, 1.0)
        if mode == "music":
            self.music_brightness = value
        else:
            self.monitor_brightness = value

    def device_level(self, key: str) -> float:
        """One light's sync brightness level (1.0 unless it was changed)."""
        levels = self.device_brightness
        if not key or not isinstance(levels, Mapping):
            return DEVICE_BRIGHTNESS_DEFAULT
        raw = levels.get(key)
        return DEVICE_BRIGHTNESS_DEFAULT if raw is None else coerce_device_level(raw)

    def set_device_level(self, key: str, value: Any) -> float:
        """Set one light's level and return it as stored (100% removes the entry)."""
        level = coerce_device_level(value)
        levels = dict(self.device_brightness or {})
        if level == DEVICE_BRIGHTNESS_DEFAULT:
            levels.pop(key, None)
        else:
            levels[key] = level
        # A new dict, so a running session never sees it half-written.
        self.device_brightness = levels
        return level

    def frame_brightness(self, mode: str, key: str) -> float:
        """The factor a light's frames are scaled by: mode brightness x its level.

        A light at 100% gets exactly the mode brightness, so its frames are
        the same bytes as without per-light levels.
        """
        level = self.device_level(key)
        base = self.brightness_for(mode)
        return base if level == DEVICE_BRIGHTNESS_DEFAULT else base * level


def sync_settings_from_json(data: Mapping[str, Any] | None) -> SyncSettings:
    return SyncSettings.from_mapping(data)


__all__ = [
    "DEVICE_BRIGHTNESS_DEFAULT",
    "DEVICE_BRIGHTNESS_MAX",
    "DEVICE_BRIGHTNESS_MIN",
    "SyncSettings",
    "SYNC_SETTINGS_KEYS",
    "coerce_device_brightness",
    "coerce_device_level",
    "sync_settings_from_json",
]
