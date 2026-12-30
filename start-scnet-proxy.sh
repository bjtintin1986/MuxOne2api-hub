#!/usr/bin/env sh
cd "$(dirname "$0")"
if [ -f scnet-proxy.pid ] && kill -0 "$(cat scnet-proxy.pid)" 2>/dev/null; then
  echo "SCNet2API Hub already running: http://127.0.0.1:8791/v1"
  exit 0
fi
python3 scnet_proxy.py >> scnet-proxy.log 2>&1 &
echo $! > scnet-proxy.pid
echo "SCNet2API Hub started: http://127.0.0.1:8791/v1"
