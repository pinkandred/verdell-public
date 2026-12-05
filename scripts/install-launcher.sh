#!/usr/bin/env bash
# Install a user-local "Verdell Next" desktop entry. Does not touch the old Verdell launcher.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
OLD_LAUNCHER="$APP_DIR/verdell.desktop"

mkdir -p "$BIN_DIR" "$APP_DIR" "$ICON_DIR"
ln -sfn "$ROOT/scripts/verdell-next" "$BIN_DIR/verdell-next"
install -m 644 "$ROOT/ui/public/brand-icon.svg" "$ICON_DIR/verdell-next.svg"

# Absolute Exec so a graphical session does not depend on interactive PATH.
sed "s|^Exec=verdell-next$|Exec=$BIN_DIR/verdell-next|; s|^TryExec=verdell-next$|TryExec=$BIN_DIR/verdell-next|" \
  "$ROOT/desktop/verdell-next.desktop" > "$APP_DIR/verdell-next.desktop"

if command -v update-desktop-database >/dev/null; then
  update-desktop-database "$APP_DIR"
fi
if command -v gtk-update-icon-cache >/dev/null && [ -d "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" ]; then
  gtk-update-icon-cache -f "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" >/dev/null 2>&1 || true
fi

if [ -f "$OLD_LAUNCHER" ]; then
  echo "left existing launcher untouched: $OLD_LAUNCHER"
fi
echo "installed $APP_DIR/verdell-next.desktop"
echo "icon $ICON_DIR/verdell-next.svg"
echo "command $BIN_DIR/verdell-next"
