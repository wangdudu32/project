#!/usr/bin/env bash
set -euo pipefail

here="$(cd -- "$(dirname -- "$0")" && pwd)"
py="$here/.venv/bin/python"

# Help and diagnostics must work without downloading anything or creating a venv.
for arg in "$@"; do
  case "$arg" in
    -h|--help|--diagnose)
      if [[ ! -x "$py" ]]; then py=python3; fi
      exec "$py" -B -u "$here/receive.py" "$@"
      ;;
  esac
done

if [[ ! -x "$py" ]]; then
  if [[ -e "$here/.venv" ]]; then
    echo "本地虚拟环境不可用。请先将 .venv 移到其他位置，再重新运行。" >&2
    exit 1
  fi
  if command -v uv >/dev/null; then
    uv venv --python 3.12 --no-project "$here/.venv"
  else
    python3 -m venv "$here/.venv"
  fi
fi

if ! "$py" -B -c 'from PIL import Image, ImageOps' 2>/dev/null; then
  echo "正在为照片接收工具安装 Pillow…"
  if command -v uv >/dev/null; then
    uv pip install --python "$py" -r "$here/requirements.txt"
  else
    "$py" -m pip install -r "$here/requirements.txt"
  fi
fi

exec "$py" -B -u "$here/receive.py" "$@"
