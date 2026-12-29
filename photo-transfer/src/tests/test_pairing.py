"""PIN lifetime is controlled by the desktop user, not a timer or page load."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from transfer import Pairing, Problem


class PinTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pin = Path(temp.name) / ".pairing-code"

    def launch(self, code=None):
        pairing = Pairing(code=code)
        pairing.remember(self.pin, override=code is not None)
        return pairing

    def test_pin_survives_restart_not_session(self):
        auth = self.launch()
        code = auth.status()["code"]
        self.assertRegex(code, r"^[0-9]{6}$")
        old_session = auth.pair(code)
        self.assertEqual(self.pin.stat().st_mode & 0o777, 0o600)
        restarted = self.launch()
        self.assertEqual(restarted.status()["code"], code)
        self.assertFalse(restarted.status()["paired"])
        with self.assertRaises(Problem):
            restarted.verify(old_session)
        restarted.pair(code)

    def test_manual_change_persists_even_for_cli_code(self):
        first = self.launch("000012")
        self.assertEqual(self.launch().code, "000012")
        first.rotate()
        self.assertNotEqual(first.code, "000012")
        self.assertEqual(self.launch().code, first.code)
        self.assertEqual(self.launch("098765").code, "098765")
        self.assertEqual(self.launch().code, "098765")

    def test_rotation_failure_preserves_session(self):
        auth = self.launch()
        pin = auth.code
        session = auth.pair(pin)
        with patch("transfer.atomic_write", side_effect=PermissionError), self.assertRaises(Problem):
            auth.rotate()
        auth.verify(session)
        self.assertEqual(self.launch().code, pin)

    def test_corrupt_pin_needs_explicit_choice(self):
        self.pin.write_text("broken")
        with self.assertRaises(ValueError):
            self.launch()
        self.assertEqual(self.pin.read_text(), "broken")
        self.assertEqual(self.launch("111111").code, "111111")

    def test_symlink_not_followed(self):
        other = self.pin.with_name("keep")
        other.write_text("private")
        self.pin.symlink_to(other)
        with self.assertRaises(ValueError):
            self.launch("123456")
        self.assertEqual(other.read_text(), "private")

    def test_pause_does_not_discard_pin(self):
        auth = self.launch("000110")
        token = auth.pair("000110")
        auth.set_paused(True)
        with self.assertRaises(Problem):
            auth.pair("000110")
        auth.set_paused(False)
        with self.assertRaises(Problem):
            auth.verify(token)
        auth.pair("000110")
        self.assertEqual(self.pin.read_text(),"000110")
