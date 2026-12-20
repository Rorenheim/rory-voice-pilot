# Deck plugins and Voice Pilot

Voice Pilot talks to Steam, Gamescope, Discord, and the local HTPC helpers.
These Deck plugins are common on this machine and on Steam Deck. Some have a
voice path now. The rest stay in their own panels.

## Implemented now

- ProtonDB / “will this run”: web lookup for the named or running game.
- HowLongToBeat / “how long is this game”: web lookup.
- Open the ProtonDB or SteamGridDB page for the current game.
- Per-app volume if PipeWire exposes a matching sink; otherwise system volume.
- LSFG / Framegen: report whether the plugin and Vulkan layer are installed.
  Toggling stays a later screen-agent task because those plugins have no stable CLI.
- Steam Input, HDR, GPU power limit (only when LACT is active), screenshot,
  Discord mute/deafen/leave, pause/resume, and running/FPS overlay status.

## Suggested later, not by voice this round

- CSS Loader: theme switching is easy to get wrong by voice. Use the CSS Loader panel.
- Animation Changer: keep boot/suspend animations in the plugin UI.
- vibrantDeck: saturation is a live display tweak; leave it on the plugin slider.
- Storage Cleaner: cleanup deletes files. Do not run it from a spoken command.
- PowerTools, Bluetooth, PlayTime, MoonDeck, HLTB for Deck: useful, but they
  need their own confirmed controls before Voice Pilot should drive them.

## Blocked

Quit-to-desktop from the click agent, uninstall, and power-off stay blocked.
