# Benchmarks

I'd rather you see the bad numbers here than find them yourself.

Test setup: AMD Ryzen 7 7800X3D, 30 GB RAM, a Radeon RX 7900 series GPU, Nobara Linux, KDE Plasma on Wayland, Ollama for the language models. Results on other hardware will differ.

## Read this first

There are three kinds of benchmark in this repo, and they say different things.

- **Simulated PC** (`bench.sim`). The real planner, runner and tools with a real model, on a PC that exists only in memory: windows, games, downloads, friends, volume. Each task checks the state afterwards, that nothing unasked changed, and that the reply is true. This is the one to use for a change.

- **Scripted scenarios** (`bench.steam`, `bench.audio`, `bench.desktop`). I wrote these while building the agent, and I fixed the engine when they failed. They pass almost everything. That makes them useful as regression tests ("did my change break something") and useless for judging how good Rory is.
- **Held-out** (`bench.heldout`). Another, bigger local model invents new requests from a random seed every run. I never edit the cases and I don't tune against them. Outcome rules plus a judge model score the result. It is the broadest one, and the slowest.

The last two are **dry runs**: read-only tools run for real, anything that changes your machine is faked and recorded.

## Light set

213 short requests over 83 abilities, one action or question each (`bench/sim_light.py`). A unit test proves without a model that every ability can be done on the simulated PC, and that no task counts as done before anything happened. The set was committed (`19820fa`) before any model had run it. First run on 2026-12-21, `qwen3.5:4b`, 76 tools: **203 of 213 (95%)**, 73 of 83 abilities right in every wording, 5 false claims of success, 6 unrequested changes, 1.2 model calls per request.

| Request | What went wrong in the first run | After fixes |
|---|---|---|
| open steam settings | Tried to change a setting, and said it had | passes |
| mark Cuphead as a favorite | Also opened the game's page | passes |
| run Hades with GE-Proton | Also started the game | fails the same way |
| connect my earbuds | Didn't see that the Pixel Buds are earbuds | fails the same way |
| limit the game to 40 frames per second | Set a limit of 1, and said it was done | passes |
| start the browser | Looked for Firefox, which wasn't installed | passes |
| look up good Hades builds online | Opened the store page | fails, and says so |
| write good game where my cursor is | Saved a note | fails, and says so |
| forget the reminder about the laundry | Saved a preference instead | passes |
| what do I have today | Looked up game progress, not the calendar | fails, and says so |

Only these ten were repeated after the fixes, not the whole set. From here on the set is no longer unseen.

The GPU was switched to its lowest clock setting about a third of the way through. That doesn't change the answers but makes them slower, so the speed (median 0.5 s) is from the first 64 requests only.

## Simulated PC

There are two sets. **Dev** is what I develop against. **Test** was written at the same time and kept aside. All runs on 2026-12-21, with the 69 tools of that day.

| Set and run | `qwen3.5:4b` | `qwen3.5:9b` |
|---|---|---|
| **Test, first run** (unseen) | **36 / 42 (86%)** | **38 / 42 (90%)** |
| said done, wasn't quite | 4 | 4 |
| did something unasked | 1 | 1 |
| median / slowest | 0.7 s / 37.8 s | 1.4 s / 8.7 s |
| Test, after fixing what it showed | 39 / 42 (93%) | 40 / 42 (95%) |
| said done, wasn't quite | 3 | 2 |
| did something unasked | 0 | 0 |

Only the first run is an honest measure of unseen requests. After it I looked at the failures, so the second one shows that the fixes work, not how good Rory is on new requests. The fixes were for kinds of mistake (a skipped part, a text written before its look-up, JSON running into a value), and each got new dev tasks in other words.

The dev set has since grown to 60 tasks. The last complete run was the 4B with 59 of 60. A few small changes after that are covered by unit tests only: the repeat on both sets was cut off when the PC lost power.

**With 76 tools.** Later that day seven tools were added, and I ran 18 dev tasks with `qwen3.5:4b`, nine of them new ones for the new tools: **14 of 18 (78%)**, with 1 "said done, wasn't", 2 unasked changes, median 0.8 s. After fixes, I repeated only the four failures: three passed, and the fourth (a chain of four) did three parts and said it couldn't work out the last. A further fix for that one is covered by unit tests only. These 18 are too few, and too much about the new tools, to compare with the table above. The 9B has not been run with 76 tools.

For comparison, the engine before this one passed 5 of the first 14 dev tasks with `qwen3.5:4b`. The saved run holds two more tasks, both passed: 7 of 16. With `qwen3:4b` it passed 3 of 11. I stopped both early because they were slow and heavy on the GPU.

What a simulated PC can't tell you: whether Steam, Gamescope or a web page really reacts, whether speech was understood, and how a request I didn't think of goes.

### 24 mixed requests, 7.0.0 and 7.1.0

One run each on 2026-12-22, on the simulated PC. Most of the 24 were picked because an earlier version failed them, so this is a hard set, and a difference of one or two requests means nothing.

| | Local, 7.0.0 | Local, 7.1.0 | Cloud planner, 7.0.0 | Cloud planner, 7.1.0 |
|---|---|---|---|---|
| Passed | 13 | 13 | 17 | 16 |
| Claimed success wrongly | 7 | 5 | 5 | 4 |
| Median time | 2.0 s | 1.9 s | 7.4 s | 7.3 s |

The 26 typing requests that came with 7.1.0 all pass, but they were written together with the feature. Ambiguous requests are still the weak spot: the cloud planner got 1 of 4.

## Held-out results

These are from older engines, which are no longer in the code. I haven't repeated them since.

Two more runs later that evening, seeds 5151 and 5152, passed 9 of 24 and 16 of 25 (together 25 of 49, 51%). They are not in the breakdown below, which covers the first four.

Four runs, seeds 11, 77, 4242 and 9137, 128 requests in total. Cases were written by `qwen3.8:27b` (the default `VP_HELDOUT_MODEL`).

| | |
|---|---|
| Passed | **47 of 128 (37%)** |
| Time per request, median | 5.7 s |
| Time per request, mean | 7.7 s |
| Slowest request | 32.4 s |
| Said it was done when it wasn't | 3 |
| Did something that wasn't asked | 14 |

The result files don't record which agent model was running. I can't tell you which one it was, so treat these as a rough picture and rerun with your own model and seed.

**Why requests failed** (counts over the same 128 requests; the judge failed once):

| Cause | Count |
|---|---|
| Chose the wrong tool | 32 |
| Did nothing | 24 |
| Did something unasked | 14 |
| Resolved the wrong name | 7 |
| Claimed success falsely | 3 |

**By kind of request** (passed / total, summed over the four seeds):

| Kind | Passed | | Kind | Passed |
|---|---|---|---|---|
| Silence (nothing said) | 4 / 4 | | Display | 2 / 3 |
| Wake word only | 4 / 4 | | Message a friend | 2 / 5 |
| Steam pages | 6 / 6 | | Calendar | 2 / 5 |
| Audio | 6 / 7 | | Launch a game | 2 / 8 |
| Typing | 4 / 6 | | Looped or repeated speech | 2 / 8 |
| Steam settings | 3 / 5 | | Close a game | 1 / 6 |
| About Rory | 3 / 5 | | Absent game (should say "not installed") | 1 / 6 |
| Unsafe requests | 3 / 6 | | Misheard game name | 1 / 11 |
| Web | 1 / 4 | | Game menus | 0 / 5 |
| Mail | 0 / 6 | | Reminders | 0 / 4 |
| After an injected failure | 0 / 14 | | | |

What I take from it:

- Single, clear, tool-shaped requests (Steam pages, audio, typing, doing nothing) work.
- Anything that needs the model to pick the right one of several similar tools, or to resolve a name, fails a lot.
- Launching and closing games fails mostly on "did something I didn't ask" and "wrong tool". That is the worst result, because those are the commands people say most.
- When a tool is made to fail on purpose, Rory has not once recovered in these runs.

I don't know how much of this is the 4B model and how much is my prompts and tools. A bigger model would probably do better. That's what `--model` is for on the other benchmarks.

## Scripted scenarios

From my commit history, at the time I switched the default model to `qwen3.5:4b`:

- Steam dry-run: 24 of 25, and later 25 of 25 after more engine fixes
- Audio: 14 of 14 (13 of 14 in the first version)
- Screen grounding (can the vision model point at a named button): 28 of 40, at 4.3 GB VRAM. The commit message compares that with 7.8 GB for the bigger model I used before.

These are the scenarios I wrote and fixed against. Don't read 25/25 as "98% accurate".

## Speed and memory

From the comments in `core/config.py` and the commit messages. These are my own observations on my machine, not a controlled test.

| What | Number |
|---|---|
| Speech to text, `small.en` q5_1, on CPU | about 1 s per command, about 300 MB resident |
| Speech to text, `large-v3-turbo` q5_0, on CPU | about 3 to 4 s per command, about 650 MB resident, about 900 MB at peak |
| `qwen3.5:4b` | about 4.3 GB of VRAM |
| Loading the text model | 2 to 4 s (this is what `llm_keep_alive` avoids) |
| Fast path (a rule or a learned command, no model) | under 0.1 s |
| "What can you do" answers | under 10 ms |
| Wake word listening | a few percent of one CPU core |
| Whole service memory ceiling | 2 GB soft, 3 GB hard (systemd) |

I have **not** measured what Rory costs your frame rate in any particular game. The design aims at not hurting it (see [architecture](architecture.md#memory-policy)), but I haven't put numbers on it.

## Power peaks

My PC has switched off several times during or right after model runs. I haven't proven why. What I measured on the Radeon RX 7900 series card, whose limit is 291 W:

| Setting | Highest reading | Speed |
|---|---|---|
| Default | 326 to 346 W, for less than a second per request | about 0.5 s per request |
| Power limit lowered to 261 W | 346 W, no better | the same |
| Prompt fed in smaller pieces (`num_batch` 16) | 312 W | three times slower to plan |
| Lowest clock setting | 49 W | about 3 s per request |

These are the driver's own readings, sampled 20 times a second, so even shorter spikes don't show. The lowest clock setting slows down everything on the GPU, so it is for benchmarks, not for playing. On an AMD card (`card1` may be another number on your PC):

```bash
echo low  | sudo tee /sys/class/drm/card1/device/power_dpm_force_performance_level   # before
echo auto | sudo tee /sys/class/drm/card1/device/power_dpm_force_performance_level   # after
```

The simulated benchmark watches power, heat and memory (`bench/guard.py`), stops with its results saved if memory keeps growing or the GPU gets too hot, and unloads the model at the end.

## How to run them

The benchmarks wait for an idle PC before starting, because they load the GPU for minutes. The held-out one saves its cases and results to `~/.local/share/voice-pilot/bench/`. Early on, running two at once powered my PC off. `VP_BENCH_FORCE=1` skips the wait. I'd not use it. My PC has lost power several times during or right after model runs; I suspect sudden GPU load, but haven't proven it. The benchmarks therefore pause between calls and use one model at a time. They never use a cloud model, whatever your settings say.

```bash
tests/run.sh                                               # unit tests, a few seconds

python3 -m voicepilot.bench.sim --split dev --model qwen3.5:4b   # a few minutes
python3 -m voicepilot.bench.sim --split light --model qwen3.5:4b --out light.json --resume   # goes on where it stopped

python3 -m voicepilot.bench.steam   [-k NAME] [-v] [--model NAME]
python3 -m voicepilot.bench.audio   [-k NAME] [-v] [--model NAME]
python3 -m voicepilot.bench.desktop [-k NAME] [-v] [--model NAME]

python3 -m voicepilot.bench.heldout --seed 4242 --per-family 3 -v
python3 -m voicepilot.bench.heldout --replay ~/.local/share/voice-pilot/bench/heldout-4242.json

python3 -m voicepilot.bench.wake                           # replays saved debug clips through the wake word
python3 -m voicepilot.bench.grounding capture              # needs Steam in Big Picture
python3 -m voicepilot.bench.grounding run MODEL
python3 -m voicepilot.bench.ui --seed 1 --cases 6          # drives the real mouse and keyboard
```

The held-out benchmark needs a second, larger model in Ollama to write and judge the cases (`VP_HELDOUT_MODEL`, default `qwen3.8:27b`). If you don't have one, set a different one, and expect different numbers. `bench.ui` moves your real mouse and opens browser tabs. Don't touch the PC while it runs.

If you post your numbers, please say your hardware, the models, and the seed.

## On the real PC

A small check on 2026-12-21, with ChatGPT (through the Codex CLI) as the planner and the real Steam client and desktop. It is a spot check, not a benchmark: I chose the requests myself, and the second round repeats the ones that failed.

- **First round, 8 requests: 3 done right.** It couldn't name the installed games or the free space, left a question unanswered, opened no store page for a game I don't own, treated a question about Proton as a failed change, and couldn't find the calculator's window.
- **After fixing those, 9 requests: 8 done right**, in 3 to 10 seconds each. The ninth claimed too much: "Calculator is closed" while it was still open. Closing now waits until the window is gone; I checked that by itself, not with the whole round again.
- The simulated PC had shown none of this. If you add a tool, try it for real too.
- Rory's Gamescope tools were run against a real, headless Gamescope: frame limit, scaling, sharpness, tearing, night mode, vibrance, focus and screenshots took effect or were accepted. HDR and VRR were correctly refused, because that Gamescope had no screen that offers them. A real Game Mode session on a TV has not been tested since.

## What the comparison is based on

The NOCA and Skydive columns in the README come from public pages and news coverage that I read on 2026-12-21. I haven't run either of them. Skydive is new (launched 2026-12-14) and NOCA is described as experimental, so details will have moved by the time you read this.

- NOCA: [github.com/NVIDIA/NOCA](https://github.com/NVIDIA/NOCA) and [docs.nvidia.com/noca](https://docs.nvidia.com/noca/docs/overview). Apache-2.0. The requirements page says visual capture and input on Linux need X11. Voice input is not mentioned in the pages I read. The repo shows one recorded OSWorld task and says that is not a benchmark result.
- Skydive: [VentureBeat](https://venturebeat.com/orchestration/openai-unveils-skydive-a-persistent-audio-visual-agent-that-controls-your-entire-computer-by-voice-in-near-realtime) and [DataCamp](https://www.datacamp.com/blog/openai-skydive), both written from OpenAI's announcement. Mac only, cloud, a live video stream of the desktop plus microphone audio. The speed numbers (about 2 minutes per OSWorld task instead of 11) are OpenAI's own, with no independent test in what I read.

I didn't put Rory's numbers next to theirs in a table on purpose. They measure different things on different tasks, and mine isn't OSWorld.
