"""Offline sync guidance and a small, allow-listed report for support threads."""

from __future__ import annotations

import sys
from typing import Any, NamedTuple

from ... import __version__, sku_catalog
from ...drivers.base import DeviceCapabilities
from ...drivers.govee_lan import (
    STREAM_MODE_NAMES,
    STREAM_MODE_PTREAL,
    STREAM_MODE_SINGLE,
    govee_stream_mode,
)
from ...drivers.registry import is_cloud, is_govee_lan


class SyncHelp(NamedTuple):
    steps: tuple[str, ...]
    summary: str


def _account_steps(local_available: bool, tuya: bool, sku: str) -> tuple[str, ...]:
    first = "Account control supports manual changes. Live sync needs a local connection."
    if local_available:
        return first, "Choose Local Wi-Fi in Device details, then open Sync help again."
    if tuya:
        return first, (
            "Connect the light and computer to the same network. Refresh the linked "
            "account with Find devices. Some Tuya lights only support account control."
        )
    return first, (
        "Check for LAN Control in Govee Home. If available, turn it on and use "
        "Find devices on the same network as the light."
    ), (
        "Local sync on the H6054 is unconfirmed. If discovery fails, report whether "
        "LAN Control appears and include the hardware and firmware versions."
        if sku == "H6054" else
        "If LAN Control is missing, changing the port in LumiSync cannot enable it."
    )


def _govee_steps(sku: str, mode: str, cap: DeviceCapabilities) -> tuple[str, ...]:
    if not cap.supports_streaming:
        return (
            "This light does not support the selected stream. Try a manual colour on Devices.",
            "If it responds, try Sync: one colour in Device details and select the light on Monitor.",
        )
    steps = [
        "Stop sync and try a manual colour on Devices. On Monitor, select just this "
        "light and open LED layout to start the colour test."
    ]
    if sku == "H6672" and mode != STREAM_MODE_SINGLE:
        steps.append(
            "LumiSync defaults to 14 zones for the H6672. If part of the strip stays "
            "white, note the number of distinct colours and your current zone setting."
        )
    if mode == STREAM_MODE_SINGLE:
        alternative = "per bulb (experimental)" if sku == "H7020" else "per zone"
        steps.append(
            "One colour lights the whole device uniformly, even during the test. "
            f"For separate colours, stop the test and try Sync: {alternative} in Device details."
        )
    elif mode == STREAM_MODE_PTREAL:
        steps.append(
            "Per bulb is experimental. If the bulbs stay the same colour, stop the "
            "test and try Sync: one colour in Device details to check whole-light sync."
        )
    elif sku == "H7020":
        steps.append(
            "The H7020 ignores per-zone frames. Stop the test and choose Sync: one "
            "colour or try per bulb in Device details."
        )
    else:
        steps.append(
            "If manual colour works but the test stays solid, stop the test and try "
            "Sync: one colour in Device details. For separate colours, try per bulb (experimental)."
        )
    return tuple(steps)


def sync_help(
    device: dict[str, Any], cap: DeviceCapabilities, *, local_available: bool = False
) -> SyncHelp | None:
    """Use the same effective capabilities as the inspector. Never copy raw descriptors."""
    if (not cap.supports_color or cap.is_appliance or cap.is_matrix
            or device.get("device_kind") in ("smart_plug", "light_switch")):
        return None
    transport = str(device.get("transport") or "").lower()
    account = is_cloud(device)
    tuya = transport in ("tuya", "tuya_cloud") or (
        not account and str(device.get("type") or "").lower() in ("tuya", "lsc")
    )
    if not (tuya or account or is_govee_lan(device)):
        return None

    # Tuya stores the user's chosen name in "model". Even Govee model values
    # may be typed by hand or imported, so only report bundled catalogue keys.
    sku = sku_catalog.normalize_sku(device.get("sku") or device.get("model"))
    if tuya or sku not in sku_catalog.BUILTIN:
        sku = ""
    family = "Tuya / LSC" if tuya else f"Govee {sku or 'unknown model'}"
    os_name = {"win32": "Windows", "linux": "Linux", "darwin": "macOS"}.get(sys.platform, "Other")
    lines = [
        f"LumiSync {__version__} · {os_name}",
        f"{family} · {'Account' if account else 'Local Wi-Fi'}",
    ]
    if account:
        lines.append("Manual controls only")
        steps = _account_steps(local_available, tuya, sku)
    else:
        if tuya:
            from ...drivers.tuya_lan import colour_schema

            encoding = "HSV" if colour_schema(device) == "hsv" else "legacy"
            lines.append(f"Colour format: {encoding}")
            steps = (
                "Stop sync. Test colour, then brightness on Devices. If the light does "
                "not respond, check that it is on the same network and run Find devices.",
                "Select only this light on Monitor and open LED layout. Check how many "
                "sections change colour on the strip or wall washer."
                if cap.segment_count > 1 else
                "Start Monitor sync. This light currently receives one colour. "
                "If you expect separate sections, report the result of the manual test.",
            )
        else:
            mode = govee_stream_mode(device)
            lines.append(f"Sync stream: {STREAM_MODE_NAMES.get(mode, 'other')}")
            steps = _govee_steps(sku, mode, cap)
        if cap.supports_streaming:
            lines.append(f"Sync zones: {cap.segment_count}")
    return SyncHelp(steps, "\n".join(lines))
