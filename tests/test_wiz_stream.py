"""Opt-in WiZ sync over the real client, pointed at an isolated UDP bulb."""

import asyncio
import threading
import unittest
from functools import partial
from unittest.mock import patch

from pywizlight import wizlight

from lumisync.config.sync_settings import SyncSettings
from lumisync.device import as_device
from lumisync.drivers import led_color, registry, wiz_lan
from lumisync.sync import session
from tests.test_device_sync_brightness import MusicCapture, StillGrab, VolumeProbe
from tests.test_wiz_lan import IP, KEY, _Bulb

ENABLED = led_color.SYNC_ENABLED_FIELD
INTERVAL = led_color.SYNC_INTERVAL_FIELD


class WizSyncOptionsTests(unittest.TestCase):
    def test_rgb_must_be_opted_in_and_only_advertises_one_colour(self):
        for selector in ({"type": "wiz"}, {"transport": "wiz"}):
            light = {**selector, "wiz_rgb": True}
            options = registry.lighting_options(light)
            assert options and options.sync
            self.assertFalse(options.color_correction)
            self.assertFalse(options.sync.enabled)
            self.assertEqual(options.sync.default_interval, "2hz")
            self.assertEqual([item.key for item in options.sync.choices], ["2hz", "4hz"])
            self.assertIn("experimental", options.sync.confirm_title.lower())
            self.assertTrue(options.sync.confirm_text)
            for key, expected in (("2hz", 2), ("4hz", 4), ("invalid", 2)):
                typed = as_device({**light, ENABLED: True, INTERVAL: key})
                cap = registry.capabilities_for_device(typed)
                self.assertTrue(cap.supports_streaming)
                self.assertFalse(cap.supports_segments)
                self.assertEqual(cap.segment_count, 1)
                self.assertEqual(cap.max_update_hz, expected)
                options = registry.lighting_options(typed)
                assert options and options.sync
                self.assertTrue(options.sync.enabled)
                self.assertEqual(options.sync.interval, f"{expected}hz")

    def test_manual_and_non_rgb_lights_refuse_streaming_without_io(self):
        with patch.object(wiz_lan, "vault") as vault, patch.object(wiz_lan, "wizlight") as client:
            for props in ({"wiz_rgb": False, ENABLED: True}, {"wiz_rgb": True}, {"wiz_rgb": True, ENABLED: "true"}):
                light = {"transport": "wiz", **props}
                if not props["wiz_rgb"]:
                    self.assertIsNone(registry.lighting_options(light))
                adapter = registry.create_adapter(light)
                self.assertFalse(adapter.capabilities.supports_streaming)
                with self.assertRaises(wiz_lan.WizError):
                    adapter.begin_stream()
                with self.assertRaises(wiz_lan.WizError):
                    adapter.set_segments([(255, 0, 0)])
            client.assert_not_called()
            vault.get.assert_not_called()


class WizStreamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        loop = asyncio.get_running_loop()
        transport, self.bulb = await loop.create_datagram_endpoint(_Bulb, local_addr=(IP, 0))
        self.addCleanup(transport.close)
        port = transport.get_extra_info("sockname")[1]
        self.enterContext(patch.object(wiz_lan, "wizlight", partial(wizlight, port=port)))
        self.vault = self.enterContext(patch.object(wiz_lan, "vault"))
        self.device = await asyncio.to_thread(wiz_lan.probe_light, IP)
        self.device[ENABLED] = True
        self.adapter = wiz_lan.WizLightAdapter(self.device)
        self.addCleanup(self.adapter.close)
        self.bulb.signed.clear()

    async def send(self, *colors):
        await asyncio.to_thread(self.adapter.set_segments, list(colors))

    async def test_running_sessions_send_live_changes_and_release_the_bulb(self):
        for mode in ("monitor", "music"):
            with self.subTest(mode=mode):
                self.bulb.writes.clear()
                stop = threading.Event()
                grab = StillGrab()
                grab.frame[:] = (255, 0, 0)
                audio = MusicCapture(stop, reads=1000)
                settings = SyncSettings(
                    music_palette="solid", music_solid_color=(255, 0, 0), music_reaction="pulse",
                    music_auto_gain=False, music_smoothing=1.0, smoothing=1.0, saturation=1.0,
                    monitor_brightness=1.0, music_brightness=1.0,
                )
                settings.set_device_level(self.device["mac"], 0.5)
                errors = []
                sync = session.SyncSession(mode, [self.device], settings, stop_event=stop, on_error=errors.append)

                async def wait_for_colour(channel):
                    async with asyncio.timeout(4):
                        while not any(write.get(channel) == 255 for write in self.bulb.writes):
                            if errors or task.done():
                                self.fail(f"Unexpected end of sync: {errors}")
                            await asyncio.sleep(0.01)

                with (
                    patch.object(session.monitor, "ScreenGrab", return_value=grab),
                    patch.object(session, "_audio_capture", return_value=audio),
                    patch.object(session, "_audio_output_id", return_value=None),
                    patch.object(session.system_volume, "MasterVolumeProbe", VolumeProbe),
                ):
                    task = asyncio.create_task(asyncio.to_thread(sync.run))
                    try:
                        await wait_for_colour("r")
                        grab.frame = grab.frame.copy()
                        grab.frame[:] = (0, 0, 255)
                        settings.apply_tuning({"music_solid_color": (0, 0, 255)})
                        await wait_for_colour("b")
                    finally:
                        stop.set()
                        await asyncio.wait_for(task, timeout=3)
                self.assertFalse(errors)
                self.assertFalse(sync.senders)
                self.assertTrue(self.bulb.writes[-1]["state"])
                self.assertLessEqual(self.bulb.writes[-1]["dimming"], 50)
                if mode == "music":
                    # A slow bulb's sender must not throttle audio analysis.
                    self.assertGreater(1000 - audio.reads, 3)

    async def test_colour_intensity_and_power_are_one_confirmed_write(self):
        self.adapter.begin_stream()
        await self.send()
        self.assertEqual(self.bulb.signed, [])
        await self.send((128, 64, 0))
        self.assertEqual(self.bulb.writes, [
            {"state": True, "dimming": 50, "r": 255, "g": 128, "b": 0, "w": 0, "c": 0},
        ])
        await self.send((0, 0, 1))
        self.assertEqual(self.bulb.writes[-1]["dimming"], 7)
        self.assertEqual(self.bulb.writes[-1]["b"], 255)
        await self.send((0, 0, 0))
        self.assertEqual(self.bulb.writes[-1], {"state": False})
        await self.send((255, 0, 0), (0, 255, 0))
        self.assertEqual(self.bulb.writes[-1], {
            "state": True, "dimming": 50, "r": 255, "g": 255, "b": 0, "w": 0, "c": 0,
        })
        self.assertEqual(len(self.bulb.writes), 4)
        self.assertFalse(any(self.bulb.signed))

    async def test_coalesces_only_confirmed_frames_and_refreshes_static_output(self):
        self.adapter.begin_stream()
        with patch.object(wiz_lan, "time") as clock:
            clock.monotonic.return_value = 1.0
            await self.send((0, 255, 0))
            await self.send((0, 255, 0))
            self.assertEqual(len(self.bulb.writes), 1)
            clock.monotonic.return_value = 6.0
            await self.send((0, 255, 0))
            self.assertEqual(len(self.bulb.writes), 2)
            self.bulb.ack = {"success": False}
            with self.assertRaisesRegex(wiz_lan.WizError, "not confirmed"):
                await self.send((255, 0, 0))
            self.bulb.ack = {"success": True}
            await self.send((255, 0, 0))
            self.assertEqual(len(self.bulb.writes), 4)

    async def test_lost_ack_does_not_retry_stale_colour_or_suppress_recovery(self):
        self.adapter.begin_stream()
        await self.send((255, 0, 0))
        self.bulb.drop_ack = True
        with self.assertRaisesRegex(wiz_lan.WizError, "did not respond"):
            await asyncio.wait_for(self.send((0, 0, 255)), timeout=2.0)
        self.bulb.drop_ack = False
        self.assertEqual(len(self.bulb.writes), 2)
        await self.send((255, 0, 0))
        self.assertEqual(len(self.bulb.writes), 3)
        self.assertEqual(self.bulb.state["r"], 255)

    async def test_verified_controls_read_key_once_and_stop_without_writing(self):
        wiz_lan.store_key(self.device, KEY)
        self.vault.get.return_value = {"signing_key": KEY}
        self.adapter.begin_stream()
        self.assertEqual(self.bulb.signed, [])
        await self.send((255, 0, 0))
        await self.send((0, 0, 255))
        self.assertTrue(all(self.bulb.signed))
        self.vault.get.assert_called_once()
        self.adapter.end_stream()
        self.assertIsNone(self.adapter._stream_key)
        with self.assertRaises(wiz_lan.WizError):
            await self.send((0, 0, 0))
        self.adapter.begin_stream()
        self.assertEqual(self.vault.get.call_count, 2)
        self.adapter.close()
        self.assertIsNone(self.adapter._stream_key)
        self.assertEqual(len(self.bulb.writes), 2)

    async def test_reassigned_ip_or_opt_out_prevents_next_write(self):
        self.adapter.begin_stream()
        self.bulb.state["mac"] = "112233445566"
        with self.assertRaisesRegex(wiz_lan.WizError, "Another WiZ"):
            await self.send((255, 0, 0))
        self.device[ENABLED] = False
        with self.assertRaisesRegex(wiz_lan.WizError, "not active"):
            await self.send((0, 0, 255))
        self.assertEqual(self.bulb.writes, [])
