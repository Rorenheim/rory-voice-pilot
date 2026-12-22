# Third-party software, and thanks

Rory Voice Pilot is mostly other people's work. Thank you to everyone below.

**Only one of these is copied into the repo: Preact, under the MIT license** ([where and why](#copied-into-this-repo)). Everything else you download or install yourself, and it stays under its own license. I list the license I found, and where, so you can check it. Licenses can change and I'm not a lawyer. Read the real license before you rely on it, especially if you want to redistribute a build that includes any of these.

## What I build and own

Everything in `voicepilot/` (except the two Preact files), `decky-plugin/`, `systemd/`, `tests/`, `examples/` and `docs/`:

- Code: Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
- Documentation (README.md and `docs/`): CC BY 4.0. See [LICENSES/CC-BY-4.0.txt](LICENSES/CC-BY-4.0.txt).

`tests/fixtures/steam_settings.json` holds names of Steam's settings pages, so that the tests can check they are found. Those names are Valve's.

The logo, `decky-plugin/assets/logo.png`, was made for this project with Claude (Anthropic), an AI assistant. As far as I hold rights in it, it is under the same Apache License 2.0 as the code. In some countries nobody can hold copyright in a picture made by AI.

## Ideas from other projects

- **NOCA** (NVIDIA), Apache-2.0, <https://github.com/NVIDIA/NOCA>. Three rules follow ideas from its design: "done" needs something that was observed, an action whose outcome is unknown is not repeated, and a click is tied to the screen it was planned on. They are written anew for Rory; no NOCA code is copied.

## Runtime programs and models

| Project | What Rory uses it for | License I found | Link |
|---|---|---|---|
| whisper.cpp (ggml) | Speech to text, built from source into `vendor/` | MIT | <https://github.com/ggml-org/whisper.cpp> |
| OpenAI Whisper models (as ggml files) | `small.en`, `large-v3-turbo` weights | MIT | <https://github.com/openai/whisper> |
| Ollama | Runs the local language models | MIT | <https://github.com/ollama/ollama> |
| Qwen3 / Qwen3.5 / Qwen3-VL (Alibaba Qwen team) | Intent, agent and vision models | Apache-2.0 (from `ollama show --license`) | <https://github.com/QwenLM> |
| Gemma (Google) | Tried as an alternative model | Apache-2.0 for the build I pulled (from `ollama show --license`) | <https://ai.google.dev/gemma> |
| Vosk (Alpha Cephei) and `vosk-model-small-en-us-0.15` | Wake word | Apache-2.0 | <https://alphacephei.com/vosk/> |
| Silero VAD | Finds the end of your sentence | MIT | <https://github.com/snakers4/silero-vad> |
| Kokoro-82M (hexgrad), ONNX version by onnx-community | Speech out and its voices | Apache-2.0 | <https://huggingface.co/hexgrad/Kokoro-82M> |
| Piper (Rhasspy, Open Home Foundation) | Fallback speech out | MIT | <https://github.com/rhasspy/piper> |
| Piper voice `en_US-lessac-medium` | Voice | Check the voice's model card. It's trained on a dataset with its own terms | <https://huggingface.co/rhasspy/piper-voices> |
| espeak-ng (shipped inside Piper's release) | Phonemes for Kokoro and Piper | GPL-3.0 | <https://github.com/espeak-ng/espeak-ng> |
| RapidOCR | OCR on screenshots | Apache-2.0 | <https://github.com/RapidAI/RapidOCR> |
| ONNX Runtime | Runs Silero, Kokoro and OCR | MIT | <https://github.com/microsoft/onnxruntime> |
| kwin-mcp | Controls the KDE desktop | MIT | <https://pypi.org/project/kwin-mcp/> |
| MCP Python SDK | The protocol Rory's Steam and Gamescope servers speak | MIT | <https://github.com/modelcontextprotocol/python-sdk> |
| Anthropic Python SDK (optional) | Claude cloud agent | Apache-2.0 | <https://github.com/anthropics/anthropic-sdk-python> |
| Codex CLI (optional, installed by the user) | ChatGPT-plan cloud agent | Apache-2.0 | <https://github.com/openai/codex> |
| libei (freedesktop) | Mouse and keyboard in Game Mode | MIT | <https://gitlab.freedesktop.org/libinput/libei> |

About espeak-ng: Piper's release bundles it under GPL-3.0. Rory doesn't link to it, it only runs Piper and espeak-ng as separate programs, and this repo doesn't ship it. If you build something that redistributes Piper, you take on its license terms.

## Python packages

| Package | License I found (from the installed package metadata) |
|---|---|
| numpy | BSD-3-Clause, with some 0BSD, MIT, Zlib, CC0 parts |
| evdev | BSD-3-Clause |
| psutil | BSD-3-Clause |
| websockets | BSD-3-Clause |
| Pillow | MIT-CMU (HPND) |
| dbus-python | MIT |
| PyGObject | LGPL-2.1-or-later |
| python-xlib | LGPL-2.1-or-later |
| pycairo | LGPL-2.1 or MPL-1.1 |
| vosk | The package metadata says nothing. The project is Apache-2.0 |
| FastMCP | Apache-2.0 |
| PySide6 (optional, the panel as an app) | LGPL-3.0 |

The LGPL packages are used as installed libraries and are not copied into this repo.

### Copied into this repo

[Preact](https://github.com/preactjs/preact) 10.29.8 and its hooks, MIT ([license](LICENSES/preact-MIT.txt)), in `voicepilot/panel/static/`. Only the source-map comment was removed.

## Platforms and things Rory talks to

- **Steam, Steam Big Picture and Game Mode, Gamescope** (Valve). Rory talks to Steam through its local web interface and to Gamescope through its X11 atoms. It is not made or endorsed by Valve. Gamescope is BSD-2-Clause.
- **Decky Loader** (SteamDeckHomebrew). The plugin is built for it. <https://github.com/SteamDeckHomebrew/decky-loader>, GPL-2.0 for the loader itself.
- **PipeWire**, **BlueZ**, **UPower**, **AT-SPI**, media players through **MPRIS**, **KDE Plasma and KWin**, **Chrome / Chromium DevTools Protocol**, **ProtonDB**, **HowLongToBeat** and the **Steam store search** (read through their public web pages; these are not official interfaces and may change or be closed), **Google Gmail and Calendar** (through the browser). Not affiliated with any of them.

"Steam", "Steam Deck" and "Valve" belong to Valve Corporation. "Qwen" belongs to Alibaba Cloud. "Gemma" and "Google" belong to Google. "Claude" belongs to Anthropic. "ChatGPT", "Codex" and "Skydive" belong to OpenAI. "NVIDIA" belongs to NVIDIA. "Discord", "KDE" and other names belong to their owners. Names are used only to say what Rory works with.

## Benchmarks and comparisons

The comparison with NOCA (NVIDIA, Apache-2.0) and Skydive (OpenAI) is from their public pages and press coverage. Links are in [docs/benchmarks.md](docs/benchmarks.md). I use no code from either project, and neither is connected to Rory.

## Thanks, specifically

- Georgi Gerganov and the ggml contributors, for whisper.cpp. A real-time-capable speech model on a CPU is what makes this possible at all.
- The Ollama maintainers, for making local models something you can just run.
- The Qwen team, for small models that can call tools.
- Alpha Cephei (Vosk), Silero, hexgrad (Kokoro), and the Piper authors, for small voice models that run in the background.
- Valve, for Gamescope and for opening up enough of Steam to build on.
- SteamDeckHomebrew and the Decky Loader contributors.
- The authors of kwin-mcp and the MCP SDK.

If I've missed a project or got a license wrong, please open an issue and I'll fix it.
