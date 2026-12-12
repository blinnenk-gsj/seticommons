#!/bin/bash
# Fixed local HTTP probe. Docker supplies a five-second outer timeout.
set -eu
exec 3<>/dev/tcp/127.0.0.1/8000
printf 'GET /healthz HTTP/1.1\r\nHost: 127.0.0.1:8000\r\nConnection: close\r\n\r\n' >&3
IFS=' ' read -r -t 4 protocol status rest <&3
[[ $protocol == HTTP/1.* && $status == 200 ]]
# Drain the small body so the server always sees an orderly disconnect.
while IFS= read -rt 4 line <&3; do :; done
