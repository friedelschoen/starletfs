#!/usr/bin/env bash

trap 'exit 0' INT TERM

while true; do
    echo "[Gecko] Connecting..." >&2
   socat STDIO TCP:127.0.0.1:55021,forever,interval=0.01 
    echo "[Gecko] Disconnected." >&2
    sleep 0.5
done
