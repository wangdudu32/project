"""Regression tests for wrong episodes, previews, and actual HLS-to-MP4 output."""
import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

import imageio_ffmpeg

import txvideo as tx


class MemoryWeb:
    def __init__(self, text):
        self.content = text

    def text(self, url, referer=None):
        return self.content, url


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.target = tx.Episode("https://v.qq.com/x/page/test.html", "test", "一念永恒", 4, 9, 1257.83)
        self.source = tx.Source("test", "一念永恒", "https://example.com", "", "https://example.com/index.m3u8")

    def test_correct_season_and_episode(self):
        self.assertEqual(tx.parse_episode_title("一念永恒第四季_09"), ("一念永恒", 4, 9))
        self.assertEqual(tx.parse_episode_title("一念永恒第4季 第09集：标题"), ("一念永恒", 4, 9))
        rows = [
            {"id": 1, "title": "一念永恒", "alias": "A Will Eternal"},
            {"id": 2, "title": "一念永恒第三季"},
            {"id": 3, "title": "\u200b一念永恒完结季\u200b", "alias": "一念永恒 第4季 / 一念永恒 第四季"},
        ]
        self.assertEqual([x["id"] for x in tx.match_catalog(rows, self.target)], [3])

    def test_preview_and_malformed_manifests_rejected(self):
        preview = "#EXTM3U\n#EXTINF:209,\npreview.ts\n#EXT-X-ENDLIST\n"
        with self.assertRaisesRegex(tx.SourceError, "时长不匹配"):
            tx.inspect_playlist(MemoryWeb(preview), self.source, self.target, 1080)
        full = "#EXTM3U\n#EXTINF:1257.88,\nfull.ts\n#EXT-X-ENDLIST\n"
        self.assertEqual(tx.inspect_playlist(MemoryWeb(full), self.source, self.target, 1080)["segments"], 1)
        for bad in [full.replace("#EXT-X-ENDLIST", ""),
                    full.replace("full.ts", ""),
                    full.replace("#EXTM3U", '#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI="key"')]:
            with self.assertRaises(tx.SourceError):
                tx.inspect_playlist(MemoryWeb(bad), self.source, self.target, 1080)

    def test_duration_rejects_invalid_numbers(self):
        for actual, expected in [(float("nan"), 1200), (1200, float("nan")),
                                 (0, 1200), (1200, -1), (209, 1257.83)]:
            with self.assertRaises(tx.SourceError):
                tx.check_duration(actual, expected)


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class DownloadIntegrationTests(unittest.TestCase):
    def test_real_hls_download_remux_and_decode(self):
        with tempfile.TemporaryDirectory(prefix="txvideo-test-") as tmp:
            root = Path(tmp)
            cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error", "-y",
                   "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25",
                   "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                   "-t", "6", "-c:v", "libx264", "-preset", "ultrafast", "-g", "50",
                   "-c:a", "aac", "-hls_time", "2", "-hls_playlist_type", "vod",
                   "-hls_segment_filename", str(root / "seg%03d.ts"), str(root / "index.m3u8")]
            subprocess.run(cmd, check=True, capture_output=True, timeout=30)
            handler = functools.partial(QuietHandler, directory=str(root))
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/index.m3u8"
                source = tx.Source("fixture", "Fixture", url, url, url)
                target = tx.Episode("https://v.qq.com/x/page/test.html", "test", "Fixture", 1, 1, 6)
                manifest = tx.inspect_playlist(tx.Web(), source, target, 1080)
                self.assertEqual(manifest["segments"], 3)
                output = root / "output.mp4"
                with patch.object(tx, "CACHE", root / "cache"):
                    result = tx.download(source, target, manifest, output, 1080)
                self.assertTrue(output.exists())
                self.assertTrue(result["full_decode_passed"])
                self.assertEqual((result["width"], result["height"]), (320, 180))
                self.assertAlmostEqual(result["duration"], 6, delta=0.2)
                self.assertEqual(result["audio_codec"], "aac")
                self.assertFalse(output.with_suffix(".pending.mp4").exists())

                # A 404 for an actual media segment must never publish a final file.
                broken = (root / "index.m3u8").read_text().replace("seg001.ts", "missing.ts")
                (root / "broken.m3u8").write_text(broken)
                broken_url = f"http://127.0.0.1:{server.server_port}/broken.m3u8"
                broken_source = tx.Source("fixture", "Fixture", broken_url, broken_url, broken_url)
                broken_manifest = tx.inspect_playlist(tx.Web(), broken_source, target, 1080)
                with patch.object(tx, "CACHE", root / "broken-cache"):
                    with self.assertRaises(Exception):
                        tx.download(broken_source, target, broken_manifest, root / "broken.mp4", 1080)
                self.assertFalse((root / "broken.mp4").exists())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
