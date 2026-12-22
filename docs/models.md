# Recommended models

These are the models I use or have tried, on a Ryzen 7 7800X3D with a Radeon RX 7900 series card and 30 GB RAM. Speed and memory headroom will differ on other hardware.

Check each model's license yourself before you use it. The Qwen, Qwen3-VL and Gemma 4 builds I pulled show Apache-2.0 in `ollama show --license`. The Holo build showed no license at all. That can change, so look again.

## Language model (Ollama)

Set in `~/.config/voice-pilot/config.json`.

| Setting | Default | What it does |
|---|---|---|
| `llm_model` | `qwen3.5:4b` | Understands a request, picks tool groups |
| `vision_model` | `qwen3.5:4b` | Looks at screenshots |
| `agent_model` | `qwen3.5:4b` | Plans and runs multi-step requests |
| `agent_model_desktop` | `qwen3.5:9b` | Used instead of `agent_model` on the desktop when no game runs, but only with `bigger_model` switched on. |

**`qwen3.5:4b` is enough.** It's about 3.3 GB on disk and 4.3 GB of VRAM loaded. One model for all three jobs means one load, and that matters when a game wants your VRAM.

**A bigger model is optional and off by default.** Settings, Models, "Bigger model on the desktop" lets `qwen3.5:9b` (or another one you pick) take over while no game runs and it fits in the free video memory. It needs about 7.5 GB and takes about twice as long ([numbers](benchmarks.md)).

You choose, Rory doesn't overwrite it:

```sh
python -m voicepilot.cli models                          # what each role uses
python -m voicepilot.cli models set agent_model NAME     # any model you have in Ollama
python -m voicepilot.cli models recommend                # what I'd use on this PC
```

Other models I have pulled and tried at some point: `qwen3:4b`, `qwen3-vl:8b`, `gemma4:e4b`, `qwen3.8:27b` (the held-out benchmark's case writer and judge), and a Holo 3.1 4B build for screen pointing. I don't have clean numbers for them and won't make any up.

Rules for choosing one:

- It has to support tool calling and structured JSON output in Ollama.
- It has to take images, if it's going to be the vision model.
- Keep one model name across roles when you can. Ollama reloads a model whenever its context size or options change between calls, and Rory already keeps them equal for roles that share a name.
- Thinking models can run on for ages. Rory limits the output length and turns thinking off where it can, but a model that hides its answer in the thinking will still be slow.

## Cloud models

You don't have to run models locally. By default a cloud model does the planning and reads the screenshots, and small text calls stay on the local model. With `scope` set to `all`, it does everything and you don't need Ollama. Cloud is off until you turn it on.

| Provider | How you sign in | Default model | Notes |
|---|---|---|---|
| `anthropic` | Anthropic Console API key | `claude-sonnet-5-6` | Billed per token. Native tool calls and structured JSON. |
| `openai` | OpenAI API key | `gpt-6.3-astra` | Billed per token. Responses API. |
| `codex` | Your ChatGPT plan, through the official [Codex CLI](https://github.com/openai/codex) (`codex login`) | Codex's own default | Uses your plan's limits. Each step starts `codex exec`, which adds a few seconds, so it's the slowest option. |
| `compatible` | A key if the server wants one | none, you name it | Any server with the OpenAI chat format: OpenRouter, LM Studio, vLLM, llama.cpp. Plain `http` is only accepted for your own network. |

There's no "sign in with your Claude subscription" option. Anthropic only allows Claude Free, Pro and Max sign-in for its own apps (claude.ai and Claude Code), so third-party apps like Rory have to use an API key. Using a ChatGPT plan through Codex is covered by OpenAI's terms for Codex, so check them yourself.

**What leaves your PC.** When a cloud provider is on, the request text, the agent's context (memory snippets, what's on screen, tool results) go to that provider. Screenshots go too, unless you turn off `send_screenshots`; then a local vision model reads them. Keys are stored in `~/.config/voice-pilot/cloud.json` with mode 0600. `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` in the environment overrides the saved key.

Setup from a terminal:

```sh
python -m voicepilot.cli cloud key anthropic      # paste the key (not shown); needs: pip install anthropic
python -m voicepilot.cli cloud use anthropic      # optional model: cloud use anthropic claude-opus-5-6
python -m voicepilot.cli cloud test               # one tool turn and one JSON call, with timings
python -m voicepilot.cli cloud status
python -m voicepilot.cli cloud use local          # back to Ollama

npm i -g @openai/codex                            # for a ChatGPT plan
python -m voicepilot.cli cloud login              # prints a link and a code to enter on your phone or PC
python -m voicepilot.cli cloud use codex

python -m voicepilot.cli cloud set base_url https://openrouter.ai/api/v1   # any other server
python -m voicepilot.cli cloud key compatible
python -m voicepilot.cli cloud use compatible MODEL

python -m voicepilot.cli cloud set monthly_limit_usd 5
python -m voicepilot.cli cloud set send_screenshots off
```

You can also do this in the panel, under Settings. Pick a provider, then paste a key or press "Sign in", which shows the link and code.

The `cloud` config block holds the same settings:

| Key | Default | What it does |
|---|---|---|
| `provider` | `""` | `""` (local), `anthropic`, `openai`, `codex` or `compatible` |
| `model` | `""` | Empty means the provider's default. It's cleared when you switch provider. |
| `effort` | `low` | Reasoning effort. `low` keeps voice replies quick. Use `medium` or `high` for harder screens. |
| `fallback_local` | `true` | If a cloud call fails (network, rate limit, rejected key), that turn runs on the local model instead of failing. |
| `scope` | `agent` | `agent`: planning and screenshots. `all`: every model call. |
| `send_screenshots` | `true` | `false`: pictures of your screen never leave the PC. |
| `monthly_limit_usd` | `0` | Stop using the cloud for the rest of the month at this amount. 0 is no limit. |
| `price` | none | `{"input": 0.5, "output": 2}` in US dollars per million tokens, for a model Rory has no price for. |
| `base_url` | `""` | Address of a `compatible` server. |

The amount is Rory's own estimate from the token counts and list prices. Your provider's bill is what counts, so set a limit there too.

If the chosen provider has no key or isn't signed in, Rory quietly uses the local model.

## Speech to text (whisper.cpp)

Config: `stt_quality`, `whisper_model`, `whisper_model_fast`.

| Quality | Model | Size | Speed on CPU | Memory |
|---|---|---|---|---|
| `fast` (default) | `ggml-small.en-q5_1` | 190 MB | about 1 s per command | about 300 MB |
| `accurate` | `ggml-large-v3-turbo-q5_0` | 574 MB | about 3 to 4 s | about 650 MB, 900 MB peak |

With the vocabulary prompt (your game names and apps), `small.en` matched the large model on the recordings I saved. For English only, start with `fast`. Use `accurate` if you have an accent, a noisy room, or game titles Whisper keeps getting wrong.

## Wake word and voice activity

- **Vosk** `vosk-model-small-en-us-0.15` (about 70 MB unpacked). It listens all the time with a small grammar. It doesn't know "Rory" as a spelled-out word in every case, so the grammar includes sound-alikes, and Whisper confirms the phrase afterwards.
- **Silero VAD** `silero_vad.onnx` (about 2 MB). Decides when you've stopped talking.

## Speech out

**Kokoro-82M** (Apache-2.0) with nine American and British voices. Choose one in the panel under Settings, Voice. It runs on the CPU only and needs about 400 MB of RAM while loaded, and up to 700 MB for a moment while it speaks. It loads when Rory starts listening and leaves memory after 3 minutes without speech.

More of Kokoro's English voices work too: put the `.bin` file in `models/kokoro/voices/` and add its name to `VOICES` in `voicepilot/voice/kokoro.py`.

**Piper** with `en_US-lessac-medium` is the fallback, and a choice for PCs with little memory. Without either, Rory stays silent and shows text.

## If you train your own

`voicepilot/train/` has a pipeline to turn Rory's own logs into training data and a LoRA script for a rented GPU. I wrote it but did not run the training step, so treat that part as untested. Keep a tuned model only if it beats the base on the benchmarks.
