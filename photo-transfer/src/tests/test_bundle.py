"""The generated script must still work after the web/ and project sources are removed."""
from pathlib import Path
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import os
import io
import shutil

from build import bundle, HERE, WEB
from test_transfer import HttpTest as _HttpTest

class BundleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        folder = Path(temp.name)
        cls.path = folder/"receive.py"
        cls.path.write_bytes((HERE / "receive.py").read_bytes())
        spec = importlib.util.spec_from_file_location("standalone", cls.path)
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def test_assets_and_help(self):
        self.assertEqual(self.path.read_text(), bundle())
        self.assertEqual(self.module.WEB, WEB)
        result = subprocess.run([sys.executable, str(self.path), "--help"], cwd=self.path.parent, text=True, capture_output=True, check=True)
        self.assertIn("--code",result.stdout)
        self.assertIn("--dir",result.stdout)

    def test_build_excludes_local_web_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            shutil.copytree(HERE / "src", src, ignore=shutil.ignore_patterns("tests", "__pycache__"))
            (src / "web" / ".env").write_text("LOCAL_ONLY_MARKER", encoding="utf-8")
            (src / "web" / "draft.html").write_text("Unpublished draft", encoding="utf-8")
            subprocess.run([sys.executable, str(src / "build.py")], cwd=tmp, check=True, capture_output=True)
            self.assertEqual((Path(tmp) / "receive.py").read_text(encoding="utf-8"), bundle())

    def test_standalone_launch_arguments(self):
        app = self.module
        folder = self.path.parent / "我的 照片"
        args = ["receive.py","--code","071528","--dir",str(folder),"--mode","local"]
        listeners=[]
        class MockListener:
            def __init__(self, address, application, **options):
                listeners.append((address,application,options,application.auth.paused))
        old_umask=os.umask(0o077)
        self.addCleanup(os.umask,old_umask)
        with patch.object(sys,"argv",args),patch.object(app,"Listener",MockListener),patch.object(app,"serve"), \
            patch.object(app,"open_console",return_value=True) as auto,patch.object(app.time,"sleep",side_effect=KeyboardInterrupt), \
            patch.object(app,"run_info",return_value=""),patch.object(sys,"stdout",io.StringIO()):
            with self.assertRaises(KeyboardInterrupt):
                app.main()
        self.assertEqual(len(listeners),2)
        self.assertTrue(all(listener[3] for listener in listeners))
        desktop= listeners[0][1]
        self.assertEqual(auto.call_args.args[0],"http://127.0.0.1:8765/#"+desktop.auth.desk)
        self.assertFalse(desktop.auth.paused)
        self.assertEqual(desktop.auth.code,"071528")
        self.assertEqual((self.path.parent / ".pairing-code").read_text(), "071528")
        self.assertFalse((folder / ".pairing-code").exists())
        self.assertEqual(desktop.store.root,folder)
        self.assertTrue(folder.is_dir())

    def test_bad_code_is_rejected(self):
        result = subprocess.run([sys.executable, str(self.path),"--code","wrong"],cwd=self.path.parent, text=True,capture_output=True)
        self.assertEqual(result.returncode,2)
        self.assertIn("六位数字",result.stderr)

    def test_embedded_http(self):
        app = self.module
        suite=unittest.TestSuite()
        for name in ("test_photo_lifecycle","test_reuse_pause_resume_and_rotate","test_state_and_qr_are_private","test_all_pages_and_assets"):
            suite.addTest(_HttpTest(name))
        with patch("test_transfer.App",app.App), patch("test_transfer.Handler",app.Handler):
            res = unittest.TestResult()
            suite.run(res)
        self.assertTrue(res.wasSuccessful(),res.errors+res.failures)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(BundleTest)
