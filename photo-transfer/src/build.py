"""Generate a readable, self-contained WSL script with embedded browser assets."""
from resources import BASE, HERE, WEB, RELAY

HEADER = '''#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["Pillow>=10.4"]
# ///
"""WSL2 / Linux. Run: python3 receive.py
Built by src/build.py. Assets and server code below are self-contained.
If copied elsewhere, install Pillow or use uv run --script receive.py.
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

if __name__ == "__main__":
    # Use the local project interpreter if available. Never download at startup.
    bundled = HERE / ".venv"
    py = bundled / "bin/python"
    if os.access(py, os.X_OK) and Path(sys.prefix).resolve() != bundled.resolve():
        os.execv(str(py), [str(py), "-B", "-u", str(Path(__file__).resolve()), *sys.argv[1:]])

'''
def literal(source):
    assert '"""' not in source
    return 'r"""' + source + '"""'

def bundle():
    chunks = [HEADER, "RELAY = " + literal(RELAY), "WEB = {"]
    for name, raw in sorted(WEB.items()):
        chunks.append(f"{name!r}: " + literal(raw.decode("utf-8")) + '.encode("utf-8"),')
    chunks.append("}\n")
    for mod in ("qr", "transfer", "server", "launch"):
        lines = (BASE / (mod + ".py")).read_text().splitlines()
        chunks.append("# ---- " + mod + ".py ----")
        for line in lines:
            if line.startswith(("from resources import ", "from server import ", "from transfer import ", "from qr import ")):
                continue
            chunks.append(line)
    result = "\n".join(chunks) + "\n"
    compile(result, "receive.py", "exec")
    return result

if __name__ == "__main__":
    path = HERE / "receive.py"
    path.write_text(bundle(), encoding="utf-8")
    path.chmod(0o755)
    print("已生成", path)
