from pathlib import Path

BASE = Path(__file__).resolve().parent
HERE = BASE.parent
RELAY = (BASE / "relay.js").read_text(encoding="utf-8")
# Only bundle public assets, even when local files exist alongside them.
WEB_FILES = ("common.js", "desk.html", "desk.js", "phone.html", "phone.js", "style.css")
WEB = {name: (BASE / "web" / name).read_bytes() for name in WEB_FILES}
