# Contributing

Thanks for looking. Small, honest changes are best.

**You may not need a pull request.** Your own tools and services work without changing Rory: see [write a tool](docs/write-a-tool.md) and [connect a service](docs/connect-a-service.md). Send a pull request when it should be there for everybody.

## Before you open a pull request

1. Run the tests: `tests/run.sh`. They need no Steam, model or microphone, and also run on every push.
2. If you changed anything the agent sees (tool descriptions, prompts, the planner, a new built-in tool), run the simulated benchmark's dev set with the same model before and after, and put both numbers in the pull request. See [docs/benchmarks.md](docs/benchmarks.md). Don't fix single sentences: a change should help a kind of request.
3. Don't add model files, binaries or anyone's recordings. Models are downloaded by the user.
4. Don't paste in code you didn't write or don't have the right to license under Apache-2.0.

## What helps most

- Other distros and desktops (GNOME, Hyprland, SteamOS)
- Other languages
- Tests that fail for real reasons
- Benchmark results on other hardware, with the hardware, models and seed written down
- Corrections to [THIRD_PARTY.md](THIRD_PARTY.md) if I got a license wrong

## Style

Plain code, comments that say why. Keep the memory policy in [docs/architecture.md](docs/architecture.md): a change must not make the game stutter.

## Licenses of contributions

By sending a pull request you agree your code is released under the Apache License 2.0 (as in [LICENSE](LICENSE)) and your documentation under CC BY 4.0.

## Security

If you find a way to make Rory do something it shouldn't (skip an approval, spend money, send a message), please report it privately first: see [SECURITY.md](SECURITY.md).
