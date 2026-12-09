---
name: kraftvakt-testing
description: How Kraftvakt is tested - the test layout, the scenario language for the regulation engine, conventions for black box tests with the Home Assistant test harness,
  the checks every commit must pass and how its message is written, how to test by hand against a local Home Assistant with the Kraftvakt simulator, and updating the dependencies.
  Use when writing or changing tests, before committing, when testing the panel or the regulation by hand, or when updating dependencies.
---

# Testing Kraftvakt

## Strategy

- Black box tests with the HA test harness are the main tool. They find more faults than unit tests.
- Complex logic (`regulation/`, `measurement.py`, the configuration) is also proven by itself with unit tests. Error handling that is hard to reach from the outside is unit tested.
- Aim for coverage, not every permutation. Every line of Kraftvakt, the simulator and the diagnostics tools should be covered, except defensive code that cannot be reached.
  Check the coverage report for new uncovered lines before committing.
- The panel's logic is unit tested with vitest, one test file per module. Keep logic in modules outside the Lit elements, so it runs without a browser and can be tested.
  Code that needs a browser engine, such as the elements, pages, dialogs and the DOM, is not tested automatically: test it by hand in a browser against a local Home Assistant
  instead of building a browser test setup. `npm run coverage` shows what the tests reach; aim for every line of the modules outside the elements.
  vitest is a build tool of the panel, so it gets its newest release, not the version of the Home Assistant frontend.
- Where the panel mirrors the backend, its tests read fixtures made from the backend, so both sides are tested against the same values.
  `tests/unit/test_panel_fixtures.py` fails when the backend no longer matches them: write them again with `.venv/bin/python -m tests.unit.test_panel_fixtures`
  and format them with `npm run format` in `frontend/`, since the panel's format check covers them, then run the panel's tests.
- Each charger profile has its own test file in `tests/charger_profiles/profiles/`, with the device and entities as its integration registers them,
  the fields the profile fills, and a save of a charger made from them, which the backend must accept.
  The file records how we read the integration, from its source, so a change in the shared code that breaks a profile is found.
  What every profile shares, such as a missing or disabled entity, is tested in `tests/charger_profiles/` itself,
  as is that every module in `profiles/` is listed in `PROFILES` and has its test file, and that no two profiles fit the same device.

## Checks before every commit

`uv run scripts/build.py`, with Node active (`fish -c 'nvm use; uv run scripts/build.py'`), runs them all and is the one list of them:
it installs the dependencies with `uv pip install` and `npm ci`, runs pytest with 100 % coverage of Kraftvakt, the simulator and the diagnostics tools,
ruff check and format, mypy, and the panel's format check, typecheck, tests and build, and stops at the first failure.
It refuses to run when the active Node is not the one in `.nvmrc`, since a script cannot activate nvm.
The bundle must be unchanged after the build, or be committed with the source; the script tells when it changed.
`scripts/release.py` runs the same build, and `scripts/update_dependencies.py` offers to run it when it is done.
Setup: `uv venv --python 3.14`.

## Commit messages

The subject of every commit is a line in the release notes, see the `kraftvakt-release` skill,
so it tells a user of the integration what changes for them, in plain words and with the terms of the panel and the README:
«Show the waiting time of each EV charger on the status page», not «Refactor the status snapshot».
A fix says what the user saw go wrong, or what now works.
A change users do not notice, such as tests, tools or documentation for developers, says what it is for, such as «Test the safe state after a restart».
One commit holds one change, so its subject tells it in one line; the body tells developers how and why.

## Updating dependencies

`uv run scripts/update_dependencies.py`, with Node active, updates every pin: the Python development dependencies, `pyproject.toml`'s Python, `.nvmrc`,
the panel's packages and lock file, and the GitHub actions. Most versions follow one chain from the newest `pytest-homeassistant-custom-component`, so the test harness,
Home Assistant, its frontend, ruff, Node, Lit and TypeScript always fit together; the rest get their newest release.
Two of them are changed only when the owner answers yes, since they change the tools on the machine:
- the Python used for development, offered as the newest minor version the Home Assistant release supports (its PyPI classifiers).
  Yes changes it in every file that names it (`DEVELOPMENT_PYTHON` in the script) and makes `.venv` again with `uv venv --clear`.
  `requires-python` is Home Assistant's lowest Python and follows it without asking.
- Node, offered as the version in the Home Assistant frontend's `.nvmrc`. Node follows Home Assistant, not the newest Node LTS release;
  the script only tells when a newer LTS major version exists.
It then asks whether to build; when Node changed, the build stops until the new Node is activated with `nvm install`, and is run again. Commit the dependency changes on their own.
A new Home Assistant version also needs the panel tested by hand, see the `kraftvakt-panel` skill.

## Layout

- `tests/unit/`: unit tests. `tests/unit/regulation/` has the scenario tests for the engine, one file per area of the regulation.
- `frontend/test/`: the panel's tests. `builders.ts` builds complete configurations and the parts of Home Assistant the panel reads,
  and `fixtures/` holds the fixtures from the backend.
- `tests/charger_profiles/`: the charger profiles, with `conftest.py` registering a device as an integration does, and one test file per profile in `profiles/`.
- `tests/`: black box tests, one file per area. `tests/config_examples.py` has a full configuration that uses every feature.
- `tests/simulator/` and `tests/unit/simulator/`: the simulator, see the `kraftvakt-simulator` skill.
  `tests/simulator/test_use_cases.py` has the use cases of Kraftvakt in a simulated house, the closest the tests come to a real house.
  `pyproject.toml` puts `simulator` on pytest's `pythonpath`, so both integrations load in every test.
- `tests/diagnostics/` and `tests/unit/diagnostics/`: the diagnostics tools, tested on a diagnostics file downloaded in the test harness, see the `kraftvakt-diagnostics` skill.

## Scenario language

The engine's unit tests use a small scenario language in `tests/unit/regulation/` (`scenario.py` and `configs.py`):
a `Scenario` runs decisions one interval apart with a given regulation average and other inputs, and the returned commands are compared with helpers named after the commands.
Configurations are built with helpers for appliances, chargers and priority entries.
Read those two files before writing an engine test, and extend them rather than building engine inputs by hand.

## Black box conventions

- Tests with the recorder go in their own file, which overrides the autouse `auto_enable_custom_integrations` to request `recorder_mock` first:
  the recorder must start before `hass`. Record states at past times with `freezer.move_to()` and `async_wait_recording_done()`.
- Store the configuration in `hass_storage` before setup.
- Use `light.*` entities for appliances: mocking `switch.turn_on` would replace Kraftvakt's own switch service.
  For the same reason, mock `input_number.set_value`, not `number.set_value`: Kraftvakt has a number entity.
- Move time with `freezer.tick()` and `async_fire_time_changed`. Commands run in a background task: use `hass.async_block_till_done(wait_background_tasks=True)`.
  A test with a service that blocks on purpose must not wait for it.
- The windows close by Kraftvakt's own clock in step with the updates of the power sensor, so a test reports the sensor, also an unchanged value,
  each time it moves time on, as a HAN reader does, and reports before it fires the time changed, so the update closes the window it ends.
  Time that passes without reports closes the windows by the clock. The update interval is learned from at least four updates,
  so the first windows close by the clock alone, or at an update at the moment they have lasted their length.
  Move time without reports in steps shorter than the window: a clock close or a timeout noticed a whole window or more late skips windows,
  as after a paused event loop, with no decisions for them.
- The status subscription and `kraftvakt/power_sensor/analysis` run as tasks the harness waits for, so a test that sends reports while a command waits
  lets tasks run with `asyncio.sleep(0)` instead of `async_block_till_done`.
  A test that runs past the command repeat interval also gets the repeated commands.
- The test `hass` is running, so the regulation starts at setup.
  To test the start when HA has started, set `hass.set_state(CoreState.starting)` before setup and fire `EVENT_HOMEASSISTANT_STARTED` afterwards.
- With a status subscription, use one WebSocket client for the subscription and another for commands; events can come before a command's result.
- The heartbeat of the WebSocket closes a client's connection when time moves on by a minute twice, so a test that moves time on more than once with a client open
  uses a power sensor that reports every 10 seconds.

## Manual test against a local Home Assistant

How the simulated devices behave, and which of their entities Kraftvakt uses, is in the `kraftvakt-simulator` skill and `SIMULATOR.md`.

1. Make a config folder outside the repository (the scratchpad) with a real `custom_components/` folder holding two symlinks, one to Kraftvakt and one to the simulator.
   Never print or store a password in the repository.
2. `configuration.yaml`: `trusted_networks` for `127.0.0.1/32` and `::1/128` with `allow_bypass_login` (block style; flow style does not work), plus `type: homeassistant`;
   `frontend:`, `config:`, `history:`; a logger with debug for Kraftvakt. No helpers or template sensors are needed: the simulator gives the power sensor, appliances and chargers.
3. Start with `.venv/bin/hass -c <folder>` in the background (port 8123; check first that it is free). On another port, set `http:
   server_port` and confirm it within five minutes of the start with the WebSocket command `http/config/promote`, or Home Assistant reverts to 8123 and restarts.
   Let it install its missing modules (do not use `--skip-pip`). Onboard over REST (`/api/onboarding/users` with a random password, `/auth/token`, then the remaining steps).
   Keep the token in a file with mode 600 in the scratchpad, never in the output.
   After onboarding, `/api/onboarding` gives 404; wait for the log line that Home Assistant is initialized instead.
4. Add the simulator devices with `/api/config/config_entries/flow` (handler `kraftvakt_simulator`, then the menu step of the device kind and its form), typically a HAN,
   two heating devices with short periods and a charger, and add Kraftvakt the same way. The entity ids follow the device names and the language chosen at onboarding.
5. Save a Kraftvakt configuration against those entities with `kraftvakt/config/save` over the WebSocket (or `hass.callWS` from the panel) and start it with
   `kraftvakt/regulation/set_running`. A short regulation window and waiting time make it fast.
6. Drive the scenario with the simulator: change the background power, connect the car and let it be fully charged, and record the states regularly (or read the history API).
   Open the panel to watch the status page; trusted networks logs in. Disabling the HAN's config entry (`config_entries/disable`) leaves its sensor unavailable and silent,
   which simulates a lost sensor; a state posted to it does not last, since the HAN reports every 10 seconds.
7. Stop Home Assistant and delete the folder afterwards.
