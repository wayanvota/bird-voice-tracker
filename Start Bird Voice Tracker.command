#!/bin/zsh
cd "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
  echo "Setting up Bird Voice Tracker..."
  if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.12 .venv || exit 1
    uv pip install --python .venv/bin/python -r requirements.txt || exit 1
  else
    echo "Install uv or create a Python 3.12 environment using the README instructions."
    read -k 1
    exit 1
  fi
fi
if .venv/bin/python -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8765/api/state",timeout=1)' >/dev/null 2>&1; then
  open 'http://127.0.0.1:8765'
  exit 0
fi
(.venv/bin/python -c 'import time,urllib.request,webbrowser
for i in range(60):
 try:
  urllib.request.urlopen("http://127.0.0.1:8765/api/state",timeout=1)
  webbrowser.open("http://127.0.0.1:8765");break
 except Exception: time.sleep(0.5)') &
echo 'Bird Voice Tracker: http://127.0.0.1:8765'
echo 'Keep this window open. Press Control-C to stop the app.'
exec .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8765
