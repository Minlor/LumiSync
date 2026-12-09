"""Govee LAN driver — wraps the existing UDP protocol behind TransportAdapter.

This adds no new protocol; it adapts ``lumisync.connection`` (the proven LAN
path) to the shared driver interface so the Govee strip and, later, a BLE
iDotMatrix look identical to the sync engine.
"""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any, Dict, List, Optional

from .. import connection, sku_catalog, utils
from ..device import DeviceLike
from ..sku_catalog import STREAM_MODE_PTREAL, STREAM_MODE_SINGLE, STREAM_MODE_STANDARD
from .base import RGB, DeviceCapabilities, TransportAdapter
from .led_color import average_color

# Older experimental razer frame variants, still honoured when a descriptor
# carries them in ``segment_mode``.
STREAM_MODE_MULTI_PACK = "multi_pack"
STREAM_MODE_GRADIENT = "gradient"

# The streams a user can pick for a light, in menu order.
SELECTABLE_STREAM_MODES = (STREAM_MODE_STANDARD, STREAM_MODE_SINGLE, STREAM_MODE_PTREAL)
STREAM_MODE_NAMES = {
    STREAM_MODE_STANDARD: "per zone",
    STREAM_MODE_SINGLE: "one colour",
    STREAM_MODE_PTREAL: "per bulb",
}
# Streams that do not use razer frames, so razer mode is never switched for them.
_NO_RAZER_MODES = frozenset({STREAM_MODE_SINGLE, STREAM_MODE_PTREAL})
# colorwc and ptReal are ordinary commands, not a stream format built for
# 40 fps; keep them to a rate a light's command handler keeps up with.
_COMMAND_STREAM_HZ = 10.0


def default_stream_mode(device: DeviceLike) -> str:
    """The stream a light gets when it has no ``segment_mode`` of its own."""
    cap = sku_catalog.capabilities_for(device.get("sku") or device.get("model"))
    return (cap.default_stream_mode if cap else "") or STREAM_MODE_STANDARD


def govee_stream_mode(device: DeviceLike) -> str:
    """How screen and music sync frames reach a Govee LAN light.

    The device's own ``segment_mode`` (chosen in its details panel) wins,
    then the SKU's catalog default (the H7020 ignores the razer stream,
    issue #49), then the razer per-zone stream every other Govee light takes.
    """
    explicit = str(device.get("segment_mode") or "").strip().lower()
    return explicit or default_stream_mode(device)


class GoveeLanAdapter(TransportAdapter):
    """Control one Govee device over LAN UDP.

    A socket may be shared across devices (the sync engine already keeps one
    socket for all participants). Pass ``owns_socket=True`` to have the adapter
    create and close its own.
    """

    def __init__(
        self,
        device: DeviceLike,
        server=None,
        *,
        owns_socket: bool = False,
    ) -> None:
        super().__init__(device)
        self._owns_socket = owns_socket or server is None
        self.server: Optional[connection.LanSocket] = (
            server if server is not None else connection.create_lan_socket()
        )
        # The last whole-light colour sent in one-colour mode, and when.
        self._last_single_color: Optional[RGB] = None
        self._last_single_sent_at: Optional[float] = None

    def _socket(self) -> connection.LanSocket:
        if self.server is None:
            raise RuntimeError("This Govee adapter has already been closed.")
        return self.server

    @classmethod
    def capabilities_for(cls, device: DeviceLike) -> DeviceCapabilities:
        """Compute capabilities without opening a socket."""
        sku = device.get("sku") or device.get("model")
        cap = sku_catalog.capabilities_for(sku)
        razer = DeviceCapabilities(
            transport="lan",
            segment_count=connection.get_segment_count(device, default=10),
            supports_power=True,
            supports_brightness=True,
            supports_color=cap.supports_color if cap else True,
            supports_segments=(cap.supports_razer if cap else True),
            supports_streaming=(cap.supports_razer if cap else True),
            supports_white=bool(cap and cap.color_temp_max > 0),
            color_temp_min=cap.color_temp_min if cap else 0,
            color_temp_max=cap.color_temp_max if cap else 0,
        )
        mode = govee_stream_mode(device)
        # The one-colour and ptReal streams use colour commands, not the
        # razer stream, so any colour light can sync through them.
        colour = cap.supports_color if cap else True
        if mode == STREAM_MODE_SINGLE:
            # One zone: the sync session averages the screen to one colour
            # and music sync renders a single zone.
            return replace(
                razer,
                segment_count=1,
                supports_segments=False,
                supports_streaming=colour,
                max_update_hz=_COMMAND_STREAM_HZ,
            )
        if mode == STREAM_MODE_PTREAL:
            return replace(
                razer,
                segment_count=min(razer.segment_count, connection.PTREAL_MAX_ZONES),
                supports_segments=True,
                supports_streaming=colour,
                max_update_hz=_COMMAND_STREAM_HZ,
            )
        return razer

    @property
    def capabilities(self) -> DeviceCapabilities:
        return self.capabilities_for(self.device)

    def set_power(self, on: bool) -> None:
        sku = self.device.get("sku") or self.device.get("model") or ""
        if connection.is_h6080_sku(sku):
            connection.send_h6080_switch(self._socket(), self.device, on)
        else:
            connection.switch(self._socket(), self.device, on)

    def set_brightness(self, percent: int) -> None:
        connection.set_brightness(self._socket(), self.device, int(percent))

    def set_color(self, r: int, g: int, b: int) -> None:
        sku = self.device.get("sku") or self.device.get("model") or ""
        if connection.is_h6080_sku(sku):
            connection.send_h6080_color(
                self._socket(), self.device, int(r), int(g), int(b)
            )
        elif connection.is_0x0b_sku(sku):
            connection.send_0x0b_color(self._socket(), self.device, int(r), int(g), int(b))
        else:
            connection.set_color(self._socket(), self.device, int(r), int(g), int(b))

    # One-colour mode re-sends an unchanged colour this often, so a light that
    # missed a datagram (or was changed by the Govee app) catches up.
    SINGLE_COLOR_REFRESH_S = 2.0

    def set_segments(self, colors: List[RGB]) -> None:
        mode = govee_stream_mode(self.device)
        if mode == STREAM_MODE_SINGLE:
            self._send_single_color(average_color(list(colors)))
            return
        # Every other SKU, H608x included, streams zones through the standard
        # B0 razer frame. (0xB1 is the razer on/off command, not a colour
        # frame: sending zone colours under it left H608x lights unchanged.)
        count = self.capabilities.segment_count
        fitted = utils.fit_colors_to_count(list(colors), count)
        if mode == STREAM_MODE_PTREAL:
            connection.send_ptreal_segments(self._socket(), self.device, fitted)
        elif mode == STREAM_MODE_MULTI_PACK:
            connection.send_segment_frame_multi_pack(self._socket(), self.device, fitted)
        elif mode == STREAM_MODE_GRADIENT:
            connection.send_segment_frame_gradient(self._socket(), self.device, fitted)
        else:
            connection.send_razer_data(
                self._socket(), self.device, utils.convert_colors(fitted)
            )

    def _send_single_color(self, color: RGB) -> None:
        """Show a frame as one colour, through the light's normal colour command.

        A colour command is heavier for the light than a stream frame, so an
        unchanged colour is skipped until :attr:`SINGLE_COLOR_REFRESH_S` has
        passed.
        """
        now = time.monotonic()
        if (
            color == self._last_single_color
            and self._last_single_sent_at is not None
            and now - self._last_single_sent_at < self.SINGLE_COLOR_REFRESH_S
        ):
            return
        self.set_color(*color)
        self._last_single_color = color
        self._last_single_sent_at = now

    def _uses_razer_stream(self) -> bool:
        return govee_stream_mode(self.device) not in _NO_RAZER_MODES

    def set_color_temperature(self, kelvin: int) -> None:
        sku = self.device.get("sku") or self.device.get("model") or ""
        if connection.is_h6080_sku(sku):
            connection.send_h6080_color(
                self._socket(), self.device, 0, 0, 0, kelvin=int(kelvin)
            )
        else:
            connection.set_color_temp(self._socket(), self.device, int(kelvin))

    def set_razer_enabled(self, enabled: bool) -> None:
        """Toggle the device's Razer/segment mode (needed before segment streams)."""
        connection.switch_razer(self._socket(), self.device, enabled)

    # Razer on/off is one unacknowledged UDP datagram. A single lost packet
    # used to leave the strip ignoring every frame of the session, so the
    # switch is repeated a few times, ~50 ms apart.
    RAZER_SWITCH_REPEATS = 3
    RAZER_SWITCH_GAP_S = 0.05

    def _switch_razer_reliably(self, on: bool) -> None:
        for attempt in range(self.RAZER_SWITCH_REPEATS):
            if attempt:
                time.sleep(self.RAZER_SWITCH_GAP_S)
            connection.switch_razer(self._socket(), self.device, on)

    def begin_stream(self) -> None:
        # The first frame of a new stream is always sent.
        self._last_single_color = None
        self._last_single_sent_at = None
        # Segment streams require Razer mode on Govee devices. The one-colour
        # and ptReal streams use plain commands, and a light that ignores
        # razer frames (issue #49) has no razer mode to switch.
        if self._uses_razer_stream():
            self._switch_razer_reliably(True)

    def keep_stream_alive(self) -> None:
        """Re-assert Razer mode during a long stream.

        The device drops out of Razer mode after a reboot, after the Govee
        app takes over, or after a pause longer than its timeout (PC sleep,
        lock screen). The sync session calls this periodically.
        """
        if self._uses_razer_stream():
            connection.switch_razer(self._socket(), self.device, True)

    def end_stream(self) -> None:
        if self._uses_razer_stream():
            self._switch_razer_reliably(False)

    def query_status(self) -> Optional[Dict[str, Any]]:
        return connection.query_status(self._socket(), self.device)

    def close(self) -> None:
        if self._owns_socket and self.server is not None:
            try:
                self.server.close()
            finally:
                self.server = None
