#!/bin/bash
set -euo pipefail
release=/opt/bird-voice-tracker/releases/20261124-web-v1
base=/opt/bird-voice-tracker
id birdtracker >/dev/null 2>&1 || useradd --system --home-dir /var/lib/bird-voice-tracker --shell /sbin/nologin birdtracker
install -d -m 755 "$base" "$base/releases" "$release"
install -d -m 700 -o birdtracker -g birdtracker /var/lib/bird-voice-tracker /var/cache/bird-voice-tracker
if [ ! -x "$base/venv/bin/python" ]; then
 python3.12 -m venv "$base/venv" || python3.12 -m venv --without-pip "$base/venv"
fi
if ! "$base/venv/bin/python" -m pip --version >/dev/null 2>&1; then
 curl -fsSL https://bootstrap.pypa.io/get-pip.py -o "$base/get-pip.py"
 "$base/venv/bin/python" "$base/get-pip.py"
fi
"$base/venv/bin/python" -m pip install --only-binary=:all: -r "$release/requirements.txt"
ln -sfn "$release" "$base/current"
chown -R root:root "$base"
chmod -R go-w "$base"
runuser -u birdtracker -- env BIRDNET_APP_DATA=/var/cache/bird-voice-tracker "$base/venv/bin/python" -c 'import birdnet; m=birdnet.load("acoustic","2.4","tf",library="litert"); print("BirdNET model downloaded and ready")'
install -m 644 "$release/deploy/bird-voice-tracker.service" /etc/systemd/system/bird-voice-tracker.service
systemctl daemon-reload
systemctl enable --now bird-voice-tracker
for i in $(seq 1 60); do
 if curl -fsS http://127.0.0.1:8767/api/health; then exit 0; fi
 sleep 2
done
journalctl -u bird-voice-tracker -n 25 --no-pager
exit 1
