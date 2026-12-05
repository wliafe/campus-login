#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP_NAME="CampusLogin"
DEST_APP="/Applications/$APP_NAME.app"
STAGE_APP="/Applications/.$APP_NAME.app.staging.$$"

"$ROOT_DIR/scripts/build.sh"

if pgrep -x "$APP_NAME" >/dev/null 2>&1; then
  echo "Stopping existing $APP_NAME..."
  pkill -x "$APP_NAME" || true
  for _ in $(seq 1 20); do
    if ! pgrep -x "$APP_NAME" >/dev/null 2>&1; then
      break
    fi
    sleep 0.25
  done
fi

rm -rf "$STAGE_APP"
ditto "$ROOT_DIR/build/$APP_NAME.app" "$STAGE_APP"
rm -rf "$DEST_APP"
mv "$STAGE_APP" "$DEST_APP"
codesign --force --deep --sign - "$DEST_APP"
codesign --verify --deep --strict "$DEST_APP"
touch "$DEST_APP"

echo "Installed and verified $DEST_APP"
