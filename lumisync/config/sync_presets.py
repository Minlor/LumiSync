"""Local, named copies of one sync mode's visual tuning."""

from __future__ import annotations

import json
from typing import Any

from .sync_settings import SyncSettings


# Never include the screen, devices, layout, frame rates or the other mode.
PRESET_FIELDS = {
    "monitor": ("monitor_brightness", "monitor_boost", "smoothing", "saturation", "gamma_correct"),
    "music": (
        "music_brightness", "music_gain", "music_auto_gain", "music_smoothing",
        "music_reaction", "music_palette", "music_solid_color", "music_custom_colors",
    ),
}
MAX_NAME_LENGTH = 48


def _name(value: str) -> str:
    name = value.strip()
    if not name or not name.isprintable():
        raise ValueError("Enter a preset name without line breaks or control characters.")
    if len(name) > MAX_NAME_LENGTH:
        raise ValueError(f"Use at most {MAX_NAME_LENGTH} characters for the preset name.")
    return name


class SyncPresets:
    """One JSON value per mode. User names are data, never settings paths."""

    def __init__(self, settings: Any, mode: str) -> None:
        if mode not in PRESET_FIELDS:
            raise ValueError("Unknown sync mode.")
        self._settings = settings
        self._fields = PRESET_FIELDS[mode]
        self._key = f"sync/presets/{mode}"
        self._items: dict[str, dict[str, Any]] = {}
        try:
            saved = json.loads(settings.value(self._key, "{}"))
        except (TypeError, ValueError, RecursionError):
            return
        if not isinstance(saved, dict):
            return
        for name, data in saved.items():
            if not isinstance(data, dict) or not all(field in data for field in self._fields):
                continue
            try:
                name = self._unique_name(name)
                allowed = {field: data[field] for field in self._fields}
                self._items[name] = self._snapshot(SyncSettings.from_mapping(allowed))
            except (ValueError, OverflowError, RecursionError):
                continue

    def _snapshot(self, live: SyncSettings) -> dict[str, Any]:
        return {field: getattr(live, field) for field in self._fields}

    def _unique_name(self, value: str, *, except_name: str | None = None) -> str:
        name = _name(value)
        if any(key != except_name and key.casefold() == name.casefold() for key in self._items):
            raise ValueError("A preset with that name already exists.")
        return name

    def _write(self) -> None:
        self._settings.setValue(self._key, json.dumps(self._items))

    def names(self) -> list[str]:
        return sorted(self._items, key=str.casefold)

    def values(self, name: str) -> dict[str, Any]:
        if name not in self._items:
            raise ValueError("This preset no longer exists.")
        return self._items[name].copy()

    def matches(self, name: str, live: SyncSettings) -> bool:
        return self._items.get(name) == self._snapshot(live)

    def save(self, name: str, live: SyncSettings, *, replace: bool = False) -> str:
        if replace:
            self.values(name)  # Updating must never silently create a second preset.
        else:
            name = self._unique_name(name)
        self._items[name] = self._snapshot(live)
        self._write()
        return name

    def rename(self, name: str, new_name: str) -> str:
        values = self.values(name)
        new_name = self._unique_name(new_name, except_name=name)
        del self._items[name]
        self._items[new_name] = values
        self._write()
        return new_name

    def delete(self, name: str) -> None:
        self.values(name)
        del self._items[name]
        self._write()
