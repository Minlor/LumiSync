"""Local discovery and control of WiZ Connected lights."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import time
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any, TypeVar

from pywizlight import PilotBuilder, discovery, wizlight
from pywizlight.exceptions import WizLightNotKnownBulb

from ..accounts.secrets import vault
from ..device import DeviceLike, as_device
from ..utils.colors import kelvin_to_rgb
from . import led_color
from .base import RGB, DeviceCapabilities, TransportAdapter

_PROBE_TIMEOUT = 3.0
_CONTROL_TIMEOUT = 1.5
_DISCOVERY_TIMEOUT = 5.5
_DISCOVERY_WORKERS = 8
_STREAM_TIMEOUT = 0.5  # Finish before pywizlight retries the old colour at 0.75 s.
_STREAM_REFRESH = 3.0  # Reapply static scenes after a lost connection or outside change.
_STREAM_RATES = {"2hz": 2.0, "4hz": 4.0}
_DEFAULT_RATE = "2hz"
_T = TypeVar("_T")
_CHECK_CONNECTION = "Check the IP address, WiZ local network access and integration key."


class WizError(RuntimeError):
    """Safe to show in the UI. Vendor errors can contain arbitrary reply data."""


def validate_ip(ip: str) -> str:
    try:
        address = ipaddress.IPv4Address(ip.strip())
    except (AttributeError, ValueError):
        raise WizError("Enter a valid WiZ IPv4 address.") from None
    if address.is_multicast or address.is_reserved or address.packed[0] == 0:
        raise WizError("Enter the IPv4 address of one WiZ light.")
    return str(address)


def validate_key(signing_key: str) -> str:
    """The udp_signing_key from the WiZ app's local integration export."""
    key = signing_key.strip()
    if not re.fullmatch(r"[0-9a-fA-F]{32}", key):
        raise WizError("The WiZ integration key must contain 32 hexadecimal characters.")
    return key


def _reference(device: DeviceLike) -> str:
    identity = device.get("mac", "")
    if identity != device.get("device_id") or not re.fullmatch(r"wiz:[0-9a-f]{12}", str(identity)):
        raise WizError("Missing WiZ light identity. Add the light again.")
    return f"wiz-local/{identity[4:]}"


def store_key(device: MutableMapping[str, Any], signing_key: str) -> bool:
    """Return False if the system vault could keep the key only for this session."""
    reference = _reference(device)
    key = validate_key(signing_key)
    try:
        saved = vault.put_or_keep(reference, {"signing_key": key})
    except Exception:
        raise WizError("Could not save the WiZ integration key.") from None
    device["wiz_key_ref"] = reference
    return saved


def forget_key(device: DeviceLike) -> None:
    reference = device.get("wiz_key_ref")
    if reference and reference == _reference(device):
        try:
            vault.delete(reference)
        except Exception:
            raise WizError("Could not remove the WiZ key from the system credential store.") from None


def _saved_key(device: DeviceLike) -> str | None:
    reference = device.get("wiz_key_ref")
    if not reference:
        return None
    if reference == _reference(device):
        try:
            return validate_key(vault.get(reference)["signing_key"])
        except Exception:
            pass
    raise WizError("WiZ key unavailable. Add the light again with its integration key.")


async def _request(ip: str, key: str | None, timeout: float, operation: Callable[[wizlight], Awaitable[_T]]) -> _T:
    """Bound the entire exchange, including retries, and close before the worker returns."""
    address = validate_ip(ip)

    try:
        bulb = wizlight(address, signing_key=key)
        try:
            async with asyncio.timeout(timeout):
                return await operation(bulb)
        finally:
            await bulb.async_close()

    except WizError:
        raise
    except TimeoutError:
        raise WizError(f"WiZ light did not respond. {_CHECK_CONNECTION}") from None
    except WizLightNotKnownBulb:
        raise WizError("Could not identify a supported WiZ light at this address.") from None
    except Exception:
        raise WizError(f"WiZ request failed. {_CHECK_CONNECTION}") from None


def _identity(mac: str) -> str:
    if not isinstance(mac, str) or not re.fullmatch(r"[0-9a-fA-F]{2}([:-]?)(?:[0-9a-fA-F]{2}\1){4}[0-9a-fA-F]{2}", mac):
        raise WizError("The WiZ light did not report a valid MAC address.")
    digits = mac.lower().replace(":", "").replace("-", "")
    if digits in ("0" * 12, "f" * 12):
        raise WizError("The WiZ light did not report a valid MAC address.")
    return f"wiz:{digits}"


async def _pilot(bulb: wizlight) -> tuple[str, dict[str, Any]]:
    # updateState() would also fetch the full model configuration on every poll.
    reply = await bulb.send({"method": "getPilot", "params": {}})
    state = reply.get("result")
    if not isinstance(state, dict) or not isinstance(state.get("state"), bool):
        raise WizError("Could not read the WiZ light's power state.")
    identity = _identity(state.get("mac") or await bulb.getMac() or "")
    return identity, state


async def _probe(bulb: wizlight) -> dict[str, Any]:
    model = await bulb.get_bulbtype()
    identity, state = await _pilot(bulb)
    if bulb.mac and identity != _identity(bulb.mac):
        raise WizError("WiZ identity changed during setup. Check the IP address and try again.")
    level = state.get("dimming")
    if not model.features.brightness or model.features.fan or type(level) is not int or not 0 <= level <= 100:
        raise WizError("Only dimmable WiZ lights are supported.")
    limits = model.kelvin_range
    white = bool(model.features.color_tmp and limits and 1000 <= limits.min < limits.max <= 10000)
    return {
        "transport": "wiz", "type": "wiz", "device_kind": "light_bulb",
        "ip": bulb.ip, "mac": identity, "device_id": identity,
        "model": model.name or f"WiZ {model.bulb_type.value}",
        "wiz_rgb": model.features.color, "wiz_white": white,
        "color_temp_min": limits.min if white and limits else 0,
        "color_temp_max": limits.max if white and limits else 0,
        "wiz_min_dimming": max(1, min(100, await bulb.get_min_dimming())),
    }


def probe_light(ip: str, *, signing_key: str | None = None) -> dict[str, Any]:
    """Read a bulb's identity and controls without changing its output or storing a key."""
    key = validate_key(signing_key) if signing_key else None
    return asyncio.run(_request(ip, key, _PROBE_TIMEOUT, _probe))


async def _discover() -> list[dict[str, Any]]:
    deadline = asyncio.get_running_loop().time() + _DISCOVERY_TIMEOUT
    async with asyncio.timeout_at(deadline):
        replies = await discovery.find_wizlights(wait_time=2.1)

    # Ignore ambiguous addresses. Two different lights may claim the same IP
    # while a lease changes. Never use the broadcast alone as proof of identity.
    claims: dict[str, str | None] = {}
    for reply in replies:
        try:
            ip = validate_ip(reply.ip_address)
            identity = _identity(reply.mac_address)
        except WizError:
            continue
        if claims.setdefault(ip, identity) != identity:
            claims[ip] = None
    candidates = iter(claims.items())
    found: dict[str, dict[str, Any]] = {}

    async def check_replies() -> None:
        # The iterator belongs to this event loop. Only create a fixed number
        # of tasks, even if many devices answer the broadcast.
        for ip, identity in candidates:
            if identity is None or identity in found:
                continue
            try:
                light = await _request(ip, None, _CONTROL_TIMEOUT, _probe)
            except WizError:
                continue
            if light["mac"] == identity and light["ip"] == ip:
                found.setdefault(identity, light)

    try:
        async with asyncio.timeout_at(deadline), asyncio.TaskGroup() as workers:
            for _ in range(min(_DISCOVERY_WORKERS, len(claims))):
                workers.create_task(check_replies())
    except TimeoutError:
        pass  # Keep verified bulbs when slower responders run out of time.
    return list(found.values())


def discover_lights() -> list[dict[str, Any]]:
    """Run a broadcast search, then verify only responding lights without credentials."""
    try:
        return asyncio.run(_discover())
    except Exception:
        raise WizError("WiZ discovery failed. Check network access or add the light by IP address.") from None


def _sync_enabled(device: DeviceLike) -> bool:
    return device.get("wiz_rgb") is True and device.get(led_color.SYNC_ENABLED_FIELD) is True


def _rate_key(device: DeviceLike) -> str:
    key = led_color.descriptor_field(device, led_color.SYNC_INTERVAL_FIELD)
    return key if key in _STREAM_RATES else _DEFAULT_RATE


def lighting_options(device: DeviceLike) -> led_color.LightingOptions | None:
    """Only RGB models offer one-colour sync, and each bulb needs its own opt-in."""
    if device.get("wiz_rgb") is not True:
        return None
    return led_color.LightingOptions(
        title="WiZ lighting", noun="light", color_correction=False,
        sync=led_color.SyncOptions(
            enabled=_sync_enabled(device),
            interval=_rate_key(device),
            default_interval=_DEFAULT_RATE,
            choices=tuple(
                led_color.SyncChoice(key, f"Up to {rate:g} per second")
                for key, rate in _STREAM_RATES.items()
            ),
            description="Experimental. One colour over Wi-Fi.",
            confirm_title="Allow experimental WiZ sync?",
            confirm_text=(
                "The light will follow one colour from Monitor or Music over your home Wi-Fi. "
                "Start with two updates per second. Some lights may lag or skip changes.\n\n"
                "Black turns the light off. Stopping sync leaves it in its last state."
            ),
        ),
    )


class WizLightAdapter(TransportAdapter):
    def __init__(self, device: DeviceLike) -> None:
        super().__init__(device)
        self._streaming = False
        self._stream_key: str | None = None
        self._last_frame: RGB | None = None
        self._last_sent_at = 0.0

    @property
    def capabilities(self) -> DeviceCapabilities:
        device = as_device(self.device)
        white = device.get("wiz_white") is True and 1000 <= device.color_temp_min < device.color_temp_max <= 10000
        return DeviceCapabilities(
            transport="lan", segment_count=1, supports_streaming=_sync_enabled(device), supports_segments=False,
            max_update_hz=_STREAM_RATES[_rate_key(device)],
            supports_color=device.get("wiz_rgb") is True, supports_white=white,
            color_temp_min=device.color_temp_min if white else 0,
            color_temp_max=device.color_temp_max if white else 0,
        )

    def _exchange(self, command: PilotBuilder | None = None, *, stream: bool = False) -> dict[str, Any]:
        async def execute(bulb: wizlight) -> dict[str, Any]:
            # A DHCP lease may now belong to a different bulb. Never change its output.
            identity, state = await _pilot(bulb)
            if identity != self.device.get("mac"):
                raise WizError("Another WiZ light has this IP address. Add the intended light again.")
            if command is not None:
                # turn_on/turn_off discard the reply, including a negative acknowledgement.
                reply = await bulb.send(command.set_pilot_message())
                if reply.get("result", {}).get("success") is not True:
                    raise WizError("WiZ command was not confirmed. Check the integration key.")
            return state

        key = self._stream_key if stream else _saved_key(self.device)
        timeout = _STREAM_TIMEOUT if stream else _CONTROL_TIMEOUT
        return asyncio.run(_request(self.device.get("ip", ""), key, timeout, execute))

    def query_status(self) -> dict[str, Any]:
        state = self._exchange()
        status: dict[str, Any] = {"online": True, "power_on": state["state"]}
        level = state.get("dimming")
        if type(level) is int:
            status["brightness"] = max(0, min(100, level))
        cap = self.capabilities
        temp = state.get("temp")
        if cap.supports_white and type(temp) is int and cap.color_temp_min <= temp <= cap.color_temp_max:
            status.update(color_temp=temp, color=kelvin_to_rgb(temp))
        elif cap.supports_color:
            rgb = tuple(state.get(channel) for channel in "rgb")
            if all(type(channel) is int and 0 <= channel <= 255 for channel in rgb):
                status.update(color=rgb, color_temp=0)
        return status

    def set_power(self, on: bool) -> None:
        self._exchange(PilotBuilder(state=on))

    def _brightness(self, percent: int) -> int:
        """PilotBuilder accepts 0–255, while a bulb advertises a minimum percentage."""
        minimum = self.device.get("wiz_min_dimming", 1)
        level = min(100, max(1, minimum if type(minimum) is int else 1, int(percent)))
        return round(level * 255 / 100)

    def set_brightness(self, percent: int) -> None:
        self._exchange(PilotBuilder(brightness=self._brightness(percent), state=True))

    def set_color(self, r: int, g: int, b: int) -> None:
        if not self.capabilities.supports_color:
            raise WizError("This WiZ light does not support RGB colour.")
        red, green, blue = (min(255, max(0, int(channel))) for channel in (r, g, b))
        # The library's rgb conversion maps black and white to the same white
        # output. Pass all channels explicitly so getPilot returns our RGB.
        self._exchange(PilotBuilder(rgbww=(red, green, blue, 0, 0), state=True))

    def set_color_temperature(self, kelvin: int) -> None:
        cap = self.capabilities
        if not cap.supports_white:
            raise WizError("This WiZ light does not support tunable white.")
        temp = max(cap.color_temp_min, min(cap.color_temp_max, int(kelvin)))
        self._exchange(PilotBuilder(colortemp=temp, state=True))

    def begin_stream(self) -> None:
        self.end_stream()
        if not _sync_enabled(self.device):
            raise WizError("WiZ sync requires an RGB light with Monitor and Music sync enabled.")
        self._stream_key = _saved_key(self.device)
        self._streaming = True

    def set_segments(self, colors: list[RGB]) -> None:
        """Write one colour on the existing per-device, rate-limited sender."""
        if not self._streaming or not _sync_enabled(self.device):
            self.end_stream()
            raise WizError("WiZ sync is not active for this light.")
        if not colors:
            return
        frame = led_color.average_color(colors)
        if frame == self._last_frame and time.monotonic() - self._last_sent_at < _STREAM_REFRESH:
            return
        peak = max(frame)
        if peak:
            # The session has already dimmed the frame for this device. Split
            # intensity from hue so a previous manual brightness cannot scale it twice.
            red, green, blue = (round(value * 255 / peak) for value in frame)
            command = PilotBuilder(
                state=True, rgbww=(red, green, blue, 0, 0),
                brightness=self._brightness(round(peak * 100 / 255)),
            )
        else:
            command = PilotBuilder(state=False)
        # Even a lost acknowledgement could mean the bulb changed colour.
        self._last_frame = None
        self._exchange(command, stream=True)
        self._last_frame = frame
        self._last_sent_at = time.monotonic()

    def end_stream(self) -> None:
        self._streaming = False
        self._stream_key = None
        self._last_frame = None

    def close(self) -> None:
        self.end_stream()
