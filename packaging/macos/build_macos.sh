#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
VENV_DIR="${ROOT_DIR}/.build_venv_macos"
VERSION="1.0.0"
ARCH="$(uname -m)"
DMG_NAME="BetterClip-${VERSION}-macOS-${ARCH}.dmg"
DMG_PATH="${ROOT_DIR}/dist/${DMG_NAME}"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: macOS .app/.dmg installers must be built on macOS (or via GitHub Actions)." >&2
  exit 1
fi

PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "[1/4] Preparing macOS build virtual environment..."
if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
  "${PYTHON_BIN}" -m venv "${VENV_DIR}"
fi
"${VENV_DIR}/bin/python" -m pip install --upgrade pip
"${VENV_DIR}/bin/python" -m pip install pyinstaller pyobjc-framework-Cocoa pyobjc-framework-Quartz pyobjc-framework-ApplicationServices

echo "[2/4] Generating application icons (.icns)..."
"${VENV_DIR}/bin/python" "${ROOT_DIR}/packaging/generate_assets.py"

echo "[3/4] Building BetterClip.app with PyInstaller..."
cd "${ROOT_DIR}"
"${VENV_DIR}/bin/pyinstaller" --noconfirm --clean "${ROOT_DIR}/packaging/macos/betterclip.spec"

if [[ ! -d "${ROOT_DIR}/dist/BetterClip.app" ]]; then
  echo "ERROR: dist/BetterClip.app was not created." >&2
  exit 1
fi

echo "[4/4] Creating drag-to-Applications installer (${DMG_NAME})..."
STAGING_DIR="$(mktemp -d)"
trap 'rm -rf "${STAGING_DIR}"' EXIT

cp -R "${ROOT_DIR}/dist/BetterClip.app" "${STAGING_DIR}/BetterClip.app"
ln -s /Applications "${STAGING_DIR}/Applications"

rm -f "${DMG_PATH}"
hdiutil create \
  -volname "BetterClip ${VERSION}" \
  -srcfolder "${STAGING_DIR}" \
  -ov \
  -format UDZO \
  "${DMG_PATH}"

echo ""
echo "SUCCESS! macOS installer built at:"
echo "  ${DMG_PATH}"
