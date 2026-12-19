#!/bin/bash
# Runs ON THE PC: send board/files to the capture box and install them there.
#
# Usage: tools/deploy.sh            (board = rp64, or HOST=<ssh alias>)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
HOST="${HOST:-rp64}"
# shellcheck disable=SC2016  # the command string is expanded on the board
tar -C "$HERE/../board" -cf - files 20_install.sh \
  | ssh -o BatchMode=yes -o ConnectTimeout=10 "$HOST" \
    'set -e; T=$(mktemp -d); tar -C "$T" -xf -; bash "$T/20_install.sh" "$T/files"; rm -rf "$T"'
