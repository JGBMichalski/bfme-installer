#!/usr/bin/env bash
# Removes the local build from dev/install-local.sh. It asks whether to delete the dev install's data (the programs and
# games) or keep it for the next build. A release install is not touched.
#
# Usage: dev/uninstall-local.sh [--delete-data | --keep-data]
#   --delete-data   delete the data without asking
#   --keep-data     keep the data without asking (also what happens without a terminal)

set -euo pipefail

readonly NEW="com.jgbmichalski.BfmeInstallerDev"

choice=ask
for arg in "$@"; do
  case "$arg" in
    --delete-data) choice=delete ;;
    --keep-data) choice=keep ;;
    *) echo "ERROR: unknown option $arg" >&2; exit 1 ;;
  esac
done

if [ "$choice" = ask ]; then
  choice=keep
  if [ -t 0 ]; then
    read -r -p "Delete the dev install's data (programs and games)? [y/N] " reply
    [[ "${reply:-n}" =~ ^[Yy] ]] && choice=delete
  fi
fi

flatpak kill "$NEW" 2>/dev/null || true

if [ "$choice" = delete ]; then
  flatpak uninstall --user -y --noninteractive --delete-data "$NEW" "$NEW.Debug" 2>/dev/null || echo "Not installed."
  rm -rf "${HOME:?}/.var/app/$NEW"
else
  flatpak uninstall --user -y --noninteractive "$NEW" "$NEW.Debug" 2>/dev/null || echo "Not installed."
fi

rm -rf "${TMPDIR:-/tmp}/bfme-dev"
rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/applications/$NEW".{Launcher,Arena,Aotr}.desktop
echo "Removed $NEW. Its data was $([ "$choice" = delete ] && echo deleted || echo kept)."
