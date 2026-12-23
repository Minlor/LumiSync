"""Exercise macOS display selection and consent without touching a real screen."""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from lumisync.config import options
from lumisync.config.sync_settings import SyncSettings
from lumisync.sync import monitor
from lumisync.sync.session import SyncSession


class MacCaptureTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(options.GENERAL, platform="Darwin", compositor="quartz"))
        self.library = self.enterContext(patch.object(monitor.ctypes, "CDLL"))
        self.preflight = self.library.return_value.CGPreflightScreenCaptureAccess
        self.request = self.library.return_value.CGRequestScreenCaptureAccess
        self.preflight.return_value = True
        self.camera = Mock(monitors=[{"all": True}, {"first": True}, {"second": True}])
        self.camera.grab.return_value = np.array([[[3, 2, 1, 255]]], dtype=np.uint8)
        self.open_camera = Mock(return_value=self.camera)
        self.enterContext(patch.dict(sys.modules, {"mss": SimpleNamespace(mss=self.open_camera)}))

    def test_darwin_ignores_wayland_environment(self):
        with (
            patch.object(options.platform, "system", return_value="Darwin"),
            patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "XDG_SESSION_TYPE": "wayland"}),
        ):
            self.assertEqual(options._detect_compositor(), "quartz")

    def test_readiness_checks_never_open_the_display_or_prompt(self):
        with patch("importlib.util.find_spec", return_value=object()) as probe:
            for _ in range(3):
                self.assertEqual(monitor.capture_supported(), (True, monitor.MACOS_CAPTURE_NOTE))
            probe.assert_called_with("mss")
        with patch("importlib.util.find_spec", return_value=None):
            supported, reason = monitor.capture_supported()
            self.assertFalse(supported)
            self.assertIn("mss", reason)
        self.library.assert_not_called()
        self.open_camera.assert_not_called()

    def test_missing_backend_stops_before_requesting_permission(self):
        with patch.dict(sys.modules, {"mss": None}):
            with self.assertRaisesRegex(monitor.ScreenCaptureDependencyError, "mss"):
                monitor.ScreenGrab()
        self.library.assert_not_called()

    def test_already_allowed_uses_native_bgra_and_the_selected_monitor(self):
        with (
            patch.object(options.GENERAL, "compositor", "wayland"),
            patch.object(monitor.wayland_capture, "availability") as portal,
            patch("importlib.util.find_spec", return_value=object()),
        ):
            self.assertTrue(monitor.capture_supported()[0])
            grab = monitor.ScreenGrab(display_index=1)
            pixels, order = grab.capture_frame()
            self.assertEqual(order, "BGRA")
            self.assertIs(pixels, self.camera.grab.return_value)
            self.camera.grab.assert_called_once_with({"second": True})
            self.assertEqual(grab.capture_array().tolist(), [[[1, 2, 3]]])
            grab.close()
            self.camera.close.assert_called_once_with()
            portal.assert_not_called()
        self.preflight.assert_called_once_with()
        self.request.assert_not_called()

    def test_start_can_grant_permission_and_fall_back_to_the_first_monitor(self):
        self.preflight.return_value = False
        self.request.return_value = True
        grab = monitor.ScreenGrab(display_index=5)
        self.request.assert_called_once_with()
        self.assertIn("first display", grab.fallback_note)
        grab.capture_frame()
        self.camera.grab.assert_called_once_with({"first": True})
        grab.close()

    def test_denial_stops_sync_without_retrying_or_constructing_mss(self):
        self.preflight.return_value = False
        self.request.return_value = False
        errors = []
        session = SyncSession("monitor", [], SyncSettings(), on_error=errors.append)
        with (
            patch.object(session, "_open_devices", return_value=True),
            patch.object(session, "_wait", side_effect=AssertionError("unexpected retry")),
        ):
            session.run()
        self.assertEqual(errors, [monitor.MACOS_PERMISSION_MESSAGE])
        self.request.assert_called_once_with()
        self.open_camera.assert_not_called()

    def test_legacy_systems_without_permission_functions_still_try_mss(self):
        self.library.return_value = SimpleNamespace()
        grab = monitor.ScreenGrab()
        self.open_camera.assert_called_once_with()
        grab.close()
