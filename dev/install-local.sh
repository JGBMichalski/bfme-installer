#!/usr/bin/env bash
# Builds the Flatpak from this checkout and installs it beside a release install, under another app ID
# (com.jgbmichalski.BfmeInstallerDev). Its data (~/.var/app/<id>) is separate, and its menu entries say "(Dev)".
#
# If the release install has data (the programs and games), it offers to copy it to the dev install, so they need not be
# installed again. Data already in the dev install is only replaced if you say so.
#
# Usage: dev/install-local.sh [--run] [--copy-data | --keep-data]
#   --run         start the app when the build is installed
#   --copy-data   copy the release install's data without asking, replacing the dev install's
#   --keep-data   do not copy it, and do not ask
# Remove it again with dev/uninstall-local.sh.

set -euo pipefail

readonly OLD="com.jgbmichalski.BfmeInstaller"
readonly NEW="com.jgbmichalski.BfmeInstallerDev"
readonly WORK="${TMPDIR:-/tmp}/bfme-dev"
readonly OLD_DATA="$HOME/.var/app/$OLD/data/bfme-installer"
readonly NEW_DATA="$HOME/.var/app/$NEW/data/bfme-installer"

run=0
data_choice=ask
for arg in "$@"; do
  case "$arg" in
    --run) run=1 ;;
    --copy-data) data_choice=copy ;;
    --keep-data) data_choice=keep ;;
    *) echo "ERROR: unknown option $arg" >&2; exit 1 ;;
  esac
done

has_content() { [ -d "$1" ] && [ -n "$(ls -A "$1" 2>/dev/null)" ]; }

# yes_no QUESTION DEFAULT(y|n): false without a terminal, so nothing is copied or replaced unasked.
yes_no() {
  [ -t 0 ] || return 1
  local hint="[y/N]" reply
  [ "$2" = y ] && hint="[Y/n]"
  read -r -p "$1 $hint " reply
  reply="${reply:-$2}"
  [[ "$reply" =~ ^[Yy] ]]
}

copy_data() {
  has_content "$OLD_DATA" || return 0
  [ "$data_choice" != keep ] || return 0

  if has_content "$NEW_DATA"; then
    if [ "$data_choice" = copy ] || yes_no "The dev install already has data. Replace it with a copy of the release install's?" n; then
      flatpak kill "$NEW" 2>/dev/null || true
      rm -rf "${NEW_DATA:?}"
    else
      echo "Kept the dev install's data."
      return 0
    fi
  elif [ "$data_choice" != copy ] && ! yes_no "The release install has data (programs and games). Copy it to the dev install?" y; then
    return 0
  fi

  echo "Copying $OLD_DATA (this can take a while)."
  mkdir -p "$NEW_DATA"
  cp -a "$OLD_DATA/." "$NEW_DATA/"
}

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
command -v flatpak-builder >/dev/null 2>&1 || { echo "ERROR: flatpak-builder is not installed." >&2; exit 1; }

rm -rf "$WORK/src" "$WORK/build"
mkdir -p "$WORK/src"
cp -r "$root/flatpak" "$root/bfme_wizard" "$root/CHANGELOG.md" "$WORK/src/"
find "$WORK/src" -name __pycache__ -prune -exec rm -rf {} +
cd "$WORK/src/flatpak"

for f in "$OLD"*; do mv "$f" "${f/$OLD/$NEW}"; done
sed -i -e "s/$OLD/$NEW/g" -e 's/^Name=BFME \(.*\)/Name=BFME \1 (Dev)/' \
  -e 's/@BFME_VERSION@/3.1.0/' -e "s/@BFME_DATE@/$(date +%F)/" "$NEW"*.yml ./*.desktop ./*.xml

flatpak-builder --user --install --force-clean --install-deps-from=flathub \
  --state-dir="$WORK/state" "$WORK/build" "$NEW.yml"

copy_data

echo
echo "Installed $NEW (version dev). Start it with: flatpak run $NEW"
[ "$run" = 0 ] || exec flatpak run "$NEW"
