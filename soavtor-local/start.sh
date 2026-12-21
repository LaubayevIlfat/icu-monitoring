#!/bin/sh
cd "$(dirname "$0")"
( sleep 2; (xdg-open http://127.0.0.1:8767 || open http://127.0.0.1:8767) >/dev/null 2>&1 ) &
python3 server.py
