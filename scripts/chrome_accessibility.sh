#!/bin/sh
# Let Chrome tell Rory which text fields a page has (the same feature screen readers use).
#   scripts/chrome_accessibility.sh        turn it on for this user: a copy of the browser's launcher with one more option
#   scripts/chrome_accessibility.sh off    remove that copy again
# Nothing outside your home folder is changed. Restart the browser afterwards.
set -eu
FLAG=--force-renderer-accessibility
MARK="X-Rory-Accessibility=true"
OWN="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
did=0
for id in google-chrome chromium chromium-browser brave-browser microsoft-edge vivaldi-stable; do
  mine="$OWN/$id.desktop"
  if [ "${1:-on}" = off ]; then
    if [ -f "$mine" ] && grep -q "^$MARK" "$mine"; then rm "$mine"; echo "$id: off"; did=1; fi
    continue
  fi
  if [ -f "$mine" ]; then
    if grep -q "^$MARK" "$mine"; then echo "$id: already on"
    else echo "$id: you have your own launcher ($mine), so it is left alone. Add $FLAG to its Exec lines yourself."; fi
    did=1; continue
  fi
  for dir in /usr/share/applications /usr/local/share/applications; do
    [ -f "$dir/$id.desktop" ] || continue
    mkdir -p "$OWN"
    sed -E "s#^(Exec=[^ ]+)#\1 $FLAG#; s#^\[Desktop Entry\]#&\n$MARK#" "$dir/$id.desktop" > "$mine"
    echo "$id: on. Restart the browser."; did=1; break
  done
done
[ "$did" = 1 ] || echo "nothing to change"
