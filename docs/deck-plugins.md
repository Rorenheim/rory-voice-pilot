# Deck plugins and Rory

Rory talks to Steam, Gamescope, Discord, and the desktop.
These Decky plugins are common on Steam Deck and similar PCs. Some have a
voice path now. The rest stay in their own panels.

## Implemented now

- ProtonDB / “will this run”: web lookup for the named or running game.
- HowLongToBeat / “how long is this game”: web lookup.
- Per-app volume if PipeWire exposes a matching sink; otherwise system volume.
- Steam Input, HDR, GPU power limit (read, or changed after a yes; only when LACT is active), screenshot,
  Discord mute/deafen/leave, and the running game.

## Suggested later, not by voice this round

- CSS Loader: theme switching is easy to get wrong by voice. Use the CSS Loader panel.
- LSFG / Framegen: no stable command to switch it; use the plugin.
- Animation Changer: keep boot/suspend animations in the plugin UI.
- vibrantDeck: saturation is a live display tweak; leave it on the plugin slider.
- Storage Cleaner: cleanup deletes files. Do not run it from a spoken command.
- PowerTools, Bluetooth, PlayTime, MoonDeck, HLTB for Deck: useful, but they
  need their own confirmed controls before Rory should drive them.

## Blocked

Quit-to-desktop from the click agent, uninstall, and power-off stay blocked.
