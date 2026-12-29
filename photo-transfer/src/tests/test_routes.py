"""Model WSL selection and fallback without touching the running photo receiver."""
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import launch


class WSLRoutes(unittest.TestCase):
    def exercise(self, mode="auto", failure=None, mirrored=True, same_address=True):
        win = launch.candidates([{"address":"192.168.1.2/24","wifi":True}])
        linux = win if same_address else launch.candidates([{"address":"172.27.1.3/20"}])
        listeners = []
        def listen(address, app, **kw):
            listeners.append(address)
            return SimpleNamespace(app=app, address=address)
        with TemporaryDirectory() as folder:
            args = ["receive.py","--no-open","--mode",mode,"--dir",folder]
            mask = os.umask(0o077)
            self.addCleanup(os.umask,mask)
            with patch.object(launch, "IS_WSL",True),patch.object(launch,"HERE",Path(folder)), \
                patch.object(launch,"run_info",return_value="mirrored" if mirrored else "nat"), \
                patch.object(launch,"linux_addresses",return_value=linux), \
                patch.object(launch,"windows_addresses",return_value=win), \
                patch.object(launch,"Listener",side_effect=listen),patch.object(launch,"serve"), \
                patch.object(launch,"bridge",side_effect=failure) as bridge, \
                patch.object(launch.time,"sleep",side_effect=KeyboardInterrupt), \
                patch.object(launch.sys,"argv",args),patch.object(launch.sys,"stdout",StringIO()):
                with self.assertRaises(KeyboardInterrupt):
                    launch.main()
                return listeners, bridge.call_count

    def test_windows_relay_in_mirrored_mode(self):
        self.assertEqual(self.exercise(),([("127.0.0.1",8765), ("127.0.0.1",18766)],1))

    def test_explicit_direct(self):
        self.assertEqual(self.exercise("direct"),([("127.0.0.1",8765), ("192.168.1.2",8766)],0))

    def test_auto_fallback_on_exact_mirror(self):
        listeners,num=self.exercise(failure=RuntimeError("unavailable"))
        self.assertEqual(listeners[-1],("192.168.1.2",8766))
        self.assertEqual(num,1)

    def test_no_fallback_wrong_address_nat_or_forced_bridge(self):
        for case in ({"same_address":False},{"mirrored":False},{"mode":"bridge"}):
            with self.subTest(case=case), self.assertRaisesRegex(RuntimeError,"unavailable"):
                self.exercise(failure=RuntimeError("unavailable"),**case)
