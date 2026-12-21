# What people do in Big Picture

A checklist of common things people do in Steam Big Picture and Game Mode, and whether you can ask Rory for them. I put it together from [Steam's own help page](https://help.steampowered.com/faqs/view/3725-76D3-3F31-FB63), articles about Big Picture, and my own use. It is not a survey.

| What | Ask, for example | Covered |
|---|---|---|
| Start or close a game | "Start Cuphead" | yes |
| Look through the library | "What did I play last?", "Which games have I never played?" | yes |
| Store | "How much is Hades?" | opens the page and says the price; never buys |
| Downloads | "Pause my downloads" | yes |
| Friends | "Who's online?", "Tell Alex I'm running late" | yes, messages and invites ask first |
| Achievements and hours | "How many achievements do I have in Cuphead?" | yes |
| Controller | "Which button opens the menu?", "Turn off the controller", "How much battery does it have?" | yes; changing a layout opens Steam's editor |
| Quick access and Steam menu | "Open the quick access menu" | yes |
| Frame limit, VRR, HDR, FSR, night mode | "Limit the FPS to 60" | yes, in Game Mode |
| TV cuts off the edges | "Set underscan to 10" | yes, in Game Mode |
| Sound to TV or headset | "Play Discord on my headset" | yes |
| Discord voice | "Mute my mic on Discord" | yes |
| Screenshots | "Take a screenshot" | yes; deleting them is up to you |
| Proton version, launch options | "Which Proton version does Hades use?" | yes |
| Disk space, moving games | "Move Hades to the games drive" | yes, asks first |
| Cloud saves | "Is Hades synced?" | yes, replacing a save asks first |
| Start in Big Picture, startup movie | "Start Steam in Big Picture" | through Steam's settings |
| Sleep, restart, shut down | "Put the PC to sleep", "Shut down when the downloads are finished" | asks first, and warns a minute before a timer runs out |
| Performance overlay level | "Show the performance overlay" | yes, in Game Mode; not yet tried on a real TV session |
| Pairing a new Bluetooth device | "Pair the JBL Flip 6" | asks first; devices that need a code are not supported |
| Settings per game | "Always run Hades at 60 fps" | FPS limit, HDR and sound output |
| What to play | "What should I play tonight?" | up to three installed games, with the reason |
| Desktop or Game Mode | "Switch to the desktop" | asks first |
| **Not covered** | | |
| Remote Play: pairing and streaming | | no tool yet |
| Switching Steam accounts, family settings | | on purpose |
| Buying | | on purpose |
| The current FPS as a number | | Gamescope hands it to one program only, once per session, so Rory leaves it alone |

The simulated benchmark has nine of these as tasks (`bp_...` in `voicepilot/bench/sim_tasks.py`).
