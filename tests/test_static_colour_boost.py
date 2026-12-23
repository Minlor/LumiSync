"""One-shot RGB boost from the Devices inspector. Preview does no device I/O."""

import unittest

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from lumisync.gui.widgets.device_inspector import DeviceInspector, _ColourBoostDialog
from lumisync.sync.processing import apply_brightness_boost


LIGHT = {"model": "H619B", "mac": "test-strip"}
RGB = (91, 41, 112)


class StaticColourBoostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.inspector = DeviceInspector()
        self.inspector.set_device(0, LIGHT, {"color": RGB, "brightness": 70}, primary=False)
        self.inspector.set_available_size(380, 680)
        self.inspector.resize(380, self.inspector.sizeHint().height())
        self.inspector.show()
        self.picked = []
        self.brightness = []
        self.inspector.color_picked.connect(lambda *args: self.picked.append(args))
        self.inspector.brightness_changed.connect(lambda *args: self.brightness.append(args))

    def tearDown(self):
        self.inspector.close()
        self.inspector.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def open_dialog(self):
        button = self.inspector.boost_color_button
        self.assertTrue(button.isEnabled())
        self.assertTrue(button.isVisible())
        button.click()
        return self.inspector.findChild(_ColourBoostDialog)

    def test_preview_uses_original_colour_and_apply_sends_one_colour_only(self):
        dialog = self.open_dialog()
        self.assertEqual((dialog.slider.minimum(), dialog.slider.maximum()), (100, 150))
        self.assertEqual(dialog.slider.value(), 125)
        dialog.slider.setValue(150)
        dialog.slider.setValue(100)
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertEqual(dialog.after.color(), QColor(*RGB))
        dialog.slider.setValue(125)
        expected = QColor(*apply_brightness_boost([RGB], 1.25)[0])
        self.assertEqual(dialog.after.color(), expected)
        self.assertEqual(self.inspector.current_color(), QColor(*RGB))
        self.assertEqual(self.picked, [])
        dialog.apply_button.click()
        self.assertEqual(self.picked, [(0, expected)])
        self.assertEqual(self.inspector.current_color(), expected)
        self.assertEqual(self.inspector.brightness_slider.value(), 70)
        self.assertEqual(self.brightness, [])

    def test_cancel_is_local(self):
        dialog = self.open_dialog()
        dialog.slider.setValue(145)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel).click()
        self.assertEqual(self.picked, [])
        self.assertEqual(self.inspector.current_color(), QColor(*RGB))

    def test_unknown_white_full_level_and_black_cannot_be_boosted(self):
        for state in ({}, {"color": RGB, "color_temp": 3000}, {"color": (255, 1, 32)},
                      {"color": (0, 0, 0)}, {"color": (254, 3, 1)}):
            with self.subTest(state=state):
                self.inspector.set_device(0, LIGHT, state, primary=False)
                self.assertFalse(self.inspector.boost_color_button.isEnabled())

    def test_only_network_colour_lights_offer_boost(self):
        for device in ({"transport": "ble"}, {"transport": "usb"},
                       {"transport": "tuya", "device_kind": "smart_plug"}):
            self.inspector.set_device(0, device, {"color": RGB}, primary=False)
            self.assertTrue(self.inspector.boost_color_button.isHidden())
        for transport in ("tuya", "govee_account"):
            self.inspector.set_device(0, dict(LIGHT, transport=transport), {"color": RGB}, primary=False)
            self.assertTrue(self.inspector.boost_color_button.isVisible())
            self.assertTrue(self.inspector.boost_color_button.isEnabled())

    def test_replaced_device_at_same_index_is_never_sent_a_colour(self):
        dialog = self.open_dialog()
        self.inspector.set_device(0, dict(LIGHT, mac="different"), {"color": RGB}, primary=False)
        dialog.apply_button.click()
        self.assertEqual(self.picked, [])

    def test_later_state_wins_over_the_preview(self):
        dialog = self.open_dialog()
        self.inspector.set_state({"color": (90, 60, 50)})
        dialog.apply_button.click()
        self.assertEqual(self.picked, [])
        self.assertEqual(self.inspector.current_color(), QColor(90, 60, 50))

    def test_compact_colour_controls_fit_the_narrow_pane(self):
        self.assertEqual(self.inspector.width(), 380)
        button = self.inspector.boost_color_button
        self.assertGreaterEqual(button.width(), button.sizeHint().width())
        self.assertLess(button.geometry().right(), self.inspector.color_button.geometry().left())
