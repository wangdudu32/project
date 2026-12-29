"""Run from src/ with ../.venv/bin/python -m unittest discover -s tests. No TCP required."""
import hashlib
from http.client import HTTPResponse
from io import BytesIO
import ipaddress
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import quote

from PIL import Image

import launch
import qr
from server import App, Handler, Listener
from transfer import Albums, MAX_BYTES, Pairing, Problem, prepare


class Wire:
    def __init__(self, data):
        self.buf, self.sent = BytesIO(data), BytesIO()

    def makefile(self, *args):
        return self.buf

    def sendall(self, payload):
        self.sent.write(payload)


def sample():
    img = Image.new("RGB", (1280, 800), (70, 120, 190))
    exif = Image.Exif()
    exif[270] = "PRIVATE"
    exif[274] = 6
    f = BytesIO()
    img.save(f, "JPEG", exif=exif)
    return f.getvalue()


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / "中文 目录" / "new"
        self.app = App(self.folder, "192.168.1.2:8766", "001234")
        self.desk = self.app.auth.desk
        self.key = "abcdefff" * 4

    def req(self, path, token=None, body=None, expected=200, desktop=False, **headers):
        host = "127.0.0.1:8765" if desktop else self.app.mobile_host
        h = {"Host": host}
        if token is not None:
            h["Authorization"] = "Bearer " + token
        method = "GET" if body is None else "POST"
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        if body is not None:
            h["Content-Length"] = str(len(body))
        h.update(headers)
        message = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k,v in h.items()) + "\r\n"
        wire = Wire(message.encode("ascii") + (body or b""))
        server = SimpleNamespace(app=self.app, desktop=desktop, hosts={host})
        Handler(wire, ("127.0.0.1",1234), server)
        resp = HTTPResponse(Wire(wire.sent.getvalue()))
        resp.begin()
        data = resp.read()
        self.assertEqual(resp.status,expected, data[:200])
        self.assertIn("no-store",resp.headers["Cache-Control"])
        return json.loads(data) if resp.headers["Content-Type"].startswith("application/json") else data

    def pair(self):
        return self.req("/api/pair", body={"code":"001234"})["token"]

    def upload(self, token, raw=None, expected=201, **overrides):
        h = {"Content-Type":"image/jpeg","X-Photo-Id":self.key,"X-Note":quote("图 1 <tag>")}
        h.update(overrides)
        return self.req("/api/upload",token,sample() if raw is None else raw,expected,**h)

    def test_all_pages_and_assets(self):
        for desk in [True,False]:
            page = "desk" if desk else "phone"
            page_data = self.req("/", desktop=desk)
            self.assertIn((page+".js").encode(), page_data)
            self.assertNotIn(self.desk.encode(), page_data)
            for path in [page+".js", "common.js","style.css"]:
                self.assertGreater(len(self.req("/"+path,desktop=desk)), 200)
            self.assertEqual(self.req("/health",desktop=desk)["page"],page)

    def test_arrival_status(self):
        self.req("/health")
        self.assertFalse(self.req("/api/state",self.desk,desktop=True)["arrived"])
        self.assertIn(b"phone.js",self.req("/?from=camera"))
        self.assertTrue(self.req("/api/state",self.desk,desktop=True)["arrived"])
        self.req("/api/rotate",self.desk,{},desktop=True)
        self.assertFalse(self.req("/api/state",self.desk,desktop=True)["arrived"])

    def test_state_and_qr_are_private(self):
        self.req("/api/state",expected=401,desktop=True)
        state = self.req("/api/state",self.desk,desktop=True)
        self.assertEqual(state["code"],"001234")
        self.assertEqual(state["url"],"http://192.168.1.2:8766/")
        image = self.req("/api/qr",self.desk,desktop=True)
        self.assertEqual(Image.open(BytesIO(image)).size,(444,444))
        self.req("/api/qr",self.desk,expected=401)

    def test_reuse_pause_resume_and_rotate(self):
        self.req("/api/pair",body={"code":"999999"},expected=403)
        token = self.pair()
        next_session = self.pair()
        self.assertNotEqual(token, next_session)
        self.req("/api/ping",token,expected=401)
        token = next_session
        self.req("/api/ping",token)
        self.req("/api/state",token,expected=404)
        self.req("/api/state",token,expected=401,desktop=True)
        self.req("/api/end",self.desk,{},desktop=True)
        self.req("/api/ping",token,expected=401)
        self.req("/api/pair", body={"code":"001234"}, expected=403)
        self.req("/api/resume",self.desk,{},desktop=True)
        resumed = self.pair()
        self.assertNotEqual(token,resumed)
        self.req("/api/rotate",self.desk,{},desktop=True)
        self.req("/api/ping",resumed,expected=401)
        self.req("/api/pair",body={"code":"001234"},expected=403)
        state = self.req("/api/state",self.desk,desktop=True)
        self.assertNotIn("remaining",state)
        self.assertNotEqual(state["code"],"001234")
        self.req("/api/pair",body={"code":state["code"]})

    def test_photo_lifecycle(self):
        other = self.folder / "index.json"
        other.write_text("keep")
        token = self.pair()
        self.upload(token)
        self.upload(token)  # replay after network timeout
        photos = self.req("/api/state",self.desk,desktop=True)["photos"]
        self.assertEqual(len(photos),1)
        entry = photos[0]
        self.assertEqual(entry["note"],"图 1 <tag>")
        self.assertEqual(Albums(self.folder).snapshot(),photos)
        self.assertEqual(len(list(self.folder.glob("*.jpg"))),1)
        path = self.folder / entry["file"]
        raw = self.req("/api/photo/"+self.key,self.desk,desktop=True)
        self.assertEqual(raw,path.read_bytes())
        self.assertNotIn(b"PRIVATE",raw)
        with Image.open(path) as image:
            self.assertEqual(image.size,(800,1280))
            self.assertEqual(len(image.getexif()),0)
        thumb = self.req("/api/thumb/"+self.key,self.desk,desktop=True)
        self.assertEqual(Image.open(BytesIO(thumb)).size,(300,480))
        self.req("/api/photo/"+self.key,token,expected=404)
        self.req("/api/remove",token,{"ids":[self.key]},expected=404)
        self.req("/api/remove",self.desk,{"ids":["../index.json"]},expected=400,desktop=True)
        self.req("/api/remove",self.desk,{"ids":[self.key]},desktop=True)
        self.assertFalse(path.exists())
        self.assertEqual(other.read_text(),"keep")
        self.assertEqual(Albums(self.folder).snapshot(),[])

    def test_block_unsafe_upload(self):
        self.upload("invalid",expected=401)
        token = self.pair()
        self.upload(token,b"not a photo",415)
        self.upload(token,b"bad",400,**{"X-Photo-Id":"../path"})
        self.upload(token,b"bad",413,**{"Content-Length":MAX_BYTES+1})
        self.upload(token,b"bad",415,**{"Content-Type":"application/javascript"})
        self.upload(token,b"bad",400,**{"X-Note":"X"*181})
        self.assertFalse(self.app.store.snapshot())

    def test_stale_session_while_saving(self):
        token=self.pair()
        def stop(*args):
            self.app.auth.rotate()
            return prepare(*args)
        with patch("server.prepare",stop):
            self.upload(token,expected=401)
        self.assertFalse(self.app.store.snapshot())

    def test_origin_host_and_methods(self):
        self.req("/",expected=403,Host="outside.invalid")
        self.req("/api/pair",body={"code":"001234"},expected=403,Origin="https://outside.invalid")
        self.req("/api/pair",body={},expected=400,**{"Transfer-Encoding":"chunked"})
        self.req("/api/end",self.desk,expected=404,desktop=True)
        self.req("/../../receive.py",self.desk,expected=404,desktop=True)


class LaunchTest(unittest.TestCase):
    def test_auto_network(self):
        win = launch.candidates([{"address":"10.3.2.2/16"},{"address":"192.168.1.2/24","wifi":True},{"address":"8.8.8.8/24"}])
        self.assertEqual(len(win),2)
        self.assertEqual(str(win[0].ip),"192.168.1.2")
        self.assertEqual(launch.network("auto",None,"nat",[],win),("bridge",win[0]))
        self.assertEqual(launch.network("auto",None,"mirrored",win[::-1],win),("bridge",win[0]))
        self.assertEqual(launch.network("auto","10.3.2.2","mirrored",win,win),("bridge",win[1]))
        with self.assertRaises(RuntimeError):
            launch.network("auto",None,"unknown",[],[])

        self.assertEqual(launch.network("auto",None,"mirrored",win,[]),("direct",win[0]))
        self.assertEqual(launch.network("direct",None,"mirrored",win,win),("direct",win[0]))
        self.assertEqual(launch.network("auto",None,"mirrored",win[1:],win),("bridge",win[0]))

    def test_scope(self):
        from threading import Event
        instance = SimpleNamespace(app=SimpleNamespace(wrong_subnet=Event()),networks=[ipaddress.ip_network("192.168.1.0/24")])
        self.assertTrue(Listener.verify_request(instance,None,("192.168.1.65",8800)))
        self.assertFalse(Listener.verify_request(instance,None,("192.168.2.1",1234)))

    def test_time_and_limits(self):
        now = [0]
        pairing=Pairing(lambda:now[0],"000011")
        for _ in range(5):
            with self.assertRaises(Problem):
                pairing.pair("123456")
        with self.assertRaises(Problem) as caught:
            pairing.pair("000011")
        self.assertEqual(caught.exception.status,429)
        now[0]=60
        token=pairing.pair("000011")
        now[0]+=10*365*86400
        self.assertFalse(pairing.status()["online"])
        self.assertTrue(pairing.status()["paired"])
        pairing.verify(token)
        self.assertEqual(pairing.status()["code"],"000011")
        pairing.rotate()
        new_code = pairing.status()["code"]
        now[0]+=10*365*86400
        self.assertEqual(pairing.status()["code"],new_code)
        pairing.pair(new_code)

    def test_qr_against_known_matrix(self):
        # Generated independently with qrcode-terminal's encoder, 3-M, mask 0.
        grid=qr.matrix("http://192.168.1.2:8766/")
        bits=bytes(value for row in grid for value in row)
        self.assertEqual(hashlib.sha256(bits).hexdigest(),"06c13506174404ded8ee5e17595b08d194e8b47130c34d4d7c4e750af79cf12d")

    def test_windows_open_console(self):
        link="http://127.0.0.1:8765/#test"
        with patch("launch.IS_WSL",True), patch("launch.Path.is_file",return_value=True), patch("launch.subprocess.run") as proc:
            self.assertTrue(launch.open_console(link))
            self.assertIn(link,proc.call_args.args[0][-1])


if __name__=="__main__":
    unittest.main()
