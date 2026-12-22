# What Rory can do in Game Mode, and how it is tested

Made by `python3 -m voicepilot.bench.coverage`. Simulated tests are requests in `voicepilot/bench/sim_gamemode.py`. The live test is `voicepilot/bench/live_gamemode.py`, started by hand on a TV.

| Area | What | Tool | Done means | Simulated requests |
|---|---|---|---|---|
| Settings page | System | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Internet | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Internet > Other network... | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Internet > HTTP Proxy | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Storage | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Bluetooth | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Display | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Display > Adjust Display Colors | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Power | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Audio | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Controller | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Controller > Steam Controller | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Controller > Show Advanced Settings | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Keyboard | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Keyboard > Select Available Keyboards | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Customization | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Accessibility | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Notifications | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Friends & Chat | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Friends & Chat > Chat Filtering | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Downloads | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Cloud | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | In Game | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Compatibility | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Remote Play | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Game Recording | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Home | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Library | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings page | Store | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Store > Mature Content | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Store > Exclude from My Store | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Store > Discovery Queue Content | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Store > New On Steam Queue Content | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Store > Platform Preference | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Store > Steam Deck Feedback | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Settings submenu | Store > Live Broadcasts | steam_page, steam_setting, steam_setting_value | Steam shows that page; the control has the new value | 1 |
| Steam | home | steam_page | Steam's page, menu or list is read back | 1 |
| Steam | game page | steam_page | Steam's page, menu or list is read back | 4 |
| Steam | library view | steam_library_view | Steam's page, menu or list is read back | 2 |
| Steam | collections | steam_collection | Steam's page, menu or list is read back | 4 |
| Steam | search | steam_search | Steam's page, menu or list is read back | 2 |
| Steam | wishlist | steam_page | Steam's page, menu or list is read back | 1 |
| Steam | downloads | steam_download | Steam's page, menu or list is read back | 1 |
| Steam | friends | steam_friends | Steam's page, menu or list is read back | 1 |
| Steam | media | steam_page | Steam's page, menu or list is read back | 1 |
| Steam | notifications | steam_notifications | Steam's page, menu or list is read back | 2 |
| Steam | quick access | steam_side_menu | Steam's page, menu or list is read back | 3 |
| Steam | steam menu | steam_side_menu | Steam's page, menu or list is read back | 1 |
| Steam | power | power | Steam's page, menu or list is read back | 1 |
| Steam | client | steam_client | Steam's page, menu or list is read back | 1 |
| Steam | state | steam_state | Steam's page, menu or list is read back | 1 |
| Gamescope | fps limit | display_tune | the value is read back | 3 |
| Gamescope | vrr | display_tune | the value is read back | 2 |
| Gamescope | night mode | display_tune | the value is read back | 2 |
| Gamescope | brightness | display_tune | the value is read back | 1 |
| Gamescope | low latency | display_tune | the value is read back | 2 |
| Gamescope | tearing | display_tune | the value is read back | 2 |
| Gamescope | scaling | display_tune | the value is read back | 3 |
| Gamescope | sharpness | display_tune | the value is read back | 1 |
| Gamescope | vibrance | display_tune | the value is read back | 2 |
| Gamescope | underscan | display_tune | the value is read back | 2 |
| Gamescope | fake hdr | display_tune | the value is read back | 2 |
| Gamescope | sdr brightness | display_tune | the value is read back | 1 |
| Gamescope | blur | display_tune | the value is read back | 2 |
| Gamescope | reshade | display_tune | the value is read back | 2 |
| Gamescope | composite | display_tune | the value is read back | 2 |
| Gamescope | overlay | display_tune | the value is read back | 2 |
| Gamescope | hdr | display_set, display_tune | the value is read back | 2 |
| Gamescope | refresh rate | display_set | the value is read back | 1 |
| Gamescope | resolution of the game | display_set | the value is read back | 1 |
| Gamescope | switch between running apps | window_focus | the app in front is read back | 1 |
| Gamescope | gamescope's own options | display_option | gamescope can't tell them back: unverified | 1 |
| Gamescope | which options there are | display_option | asked from gamescope | 1 |
| Gamescope | tell: app | display_state (app) | asked from gamescope | 1 |
| Gamescope | tell: effects | display_state (effects) | asked from gamescope | 1 |
| Gamescope | tell: fps | display_state (performance) | asked from gamescope | 1 |
| Gamescope | tell: hdr | display_state (hdr) | asked from gamescope | 1 |
| Gamescope | tell: hz | display_state (picture) | asked from gamescope | 1 |
| Gamescope | tell: limit | display_state (picture) | asked from gamescope | 1 |
| Gamescope | tell: modes | display_state (modes) | asked from gamescope | 1 |
| Gamescope | tell: peak | display_state (hdr) | asked from gamescope | 1 |
| Gamescope | tell: vrr | display_state (picture) | asked from gamescope | 1 |

Left out on purpose: Security (account security is left to you); Family (family settings are left to you); purchases, account and passwords, and playing a game for you.

