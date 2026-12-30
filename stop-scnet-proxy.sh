#!/usr/bin/env sh
cd "$(dirname "$0")"
if [ -f scnet-proxy.pid ]; then
  kill "$(cat scnet-proxy.pid)" 2>/dev/null || true
  rm -f scnet-proxy.pid
fi
echo "SCNet2API Hub stopped."
