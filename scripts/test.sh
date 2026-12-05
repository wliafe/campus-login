#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
TMP_BIN="$(mktemp /tmp/campus-login-tests.XXXXXX)"
trap 'rm -f "$TMP_BIN"' EXIT

swiftc \
  -Onone \
  -parse-as-library \
  -framework Foundation \
  -framework Security \
  "$ROOT_DIR/Sources/CampusLogin/Models.swift" \
  "$ROOT_DIR/Sources/CampusLogin/PortalParser.swift" \
  "$ROOT_DIR/Sources/CampusLogin/ConfigStore.swift" \
  "$ROOT_DIR/Sources/CampusLogin/Logger.swift" \
  "$ROOT_DIR/Sources/CampusLogin/KeychainStore.swift" \
  "$ROOT_DIR/Sources/CampusLogin/NetworkClient.swift" \
  "$ROOT_DIR/Sources/CampusLogin/CampusAuthenticator.swift" \
  "$ROOT_DIR/Sources/CampusLogin/LoginCoordinator.swift" \
  "$ROOT_DIR/Sources/CampusLogin/LaunchAgentManager.swift" \
  "$ROOT_DIR/Tests/CampusLoginTests.swift" \
  -o "$TMP_BIN"

"$TMP_BIN"
