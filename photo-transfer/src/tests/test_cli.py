"""Command-line behavior and startup failures, without running network listeners."""
from contextlib import ExitStack
from pathlib import Path
import errno
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import launch
from resources import HERE
from transfer import Albums


class CommandTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tool = self.root / '工具 目录'
        self.tool.mkdir()
        for name in ('receive.py', 'start.sh'):
            shutil.copy2(HERE / name, self.tool / name)

    def run_cli(self, *args, shell=False, status=0):
        cmd = [self.tool / "start.sh"] if shell else [sys.executable, "-S", self.tool / "receive.py"]
        result = subprocess.run([*cmd, *args], cwd=self.root, text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, status, result.stderr)
        return result.stdout + result.stderr

    def test_help_without_site_packages(self):
        self.assertIn("D:/", self.run_cli("--help"))
        self.assertIn("--mode bridge", self.run_cli("--help", shell=True))
        self.assertFalse((self.tool / ".venv").exists())

    def test_diagnostics_no_secrets_or_writes(self):
        with patch.dict(os.environ, PATH="/usr/bin:/bin"):
            for shell in (True, False):
                result = self.run_cli("--diagnose", "--mode", "local", "--code", "005501",
                                      "--dir", "我的 相册", shell=shell)
                self.assertIn(str(self.root / "我的 相册"), result)
                self.assertNotIn("005501", result)
                self.assertNotIn("/#", result)
                self.assertFalse((self.root / "我的 相册").exists())
                self.assertFalse((self.tool / ".venv").exists())

    def test_reject_bad_flags(self):
        for args in [("--ip","bad"),("--ip","192.168.1.1","--mode","local"),
                     ("--port","8765"),("--desk-port","0"),("--code","abc123")]:
            with self.subTest(args=args):
                self.run_cli(*args,status=2)

    def test_windows_drive_conversion(self):
        with patch.object(launch, "IS_WSL", True), patch.object(launch, "run_info", return_value="/mnt/d/我的 照片") as info:
            for val in ("D:/我的 照片", r"D:\我的 照片"):
                self.assertEqual(launch.photo_folder(val),Path("/mnt/d/我的 照片"))
                info.assert_called_with(["wslpath","-u",val])
            info.return_value = ""
            with self.assertRaisesRegex(ValueError, "无法访问"):
                launch.photo_folder("Z:/photos")

    def test_bad_path(self):
        for val in ("", "D:photos", r"\\host\share", self.tool / "receive.py"):
            with self.subTest(path=val), self.assertRaises(ValueError):
                launch.photo_folder(val)

    def test_conflicting_port_reports_flag(self):
        with patch.object(launch,"Listener",side_effect=OSError(errno.EADDRINUSE,"occupied")):
            with ExitStack() as stack, self.assertRaisesRegex(RuntimeError, "8765.*--desk-port"):
                launch.listen(stack, None, "127.0.0.1", 8765, "--desk-port", desktop=True)

    def test_preserve_broken_index(self):
        index = Albums(self.root / "相册").index
        for raw in (b"{", b"{}", b"[null]", b'[{"id":777}]'):
            index.write_bytes(raw)
            with self.assertRaisesRegex(ValueError,"照片索引异常"):
                Albums(self.root / "相册")
            self.assertEqual(index.read_bytes(),raw)

    def test_browser_error_is_nonfatal(self):
        with patch.object(launch,"IS_WSL",False), patch("webbrowser.open_new_tab",side_effect=OSError):
            self.assertFalse(launch.open_console("http://127.0.0.1:8765/"))
