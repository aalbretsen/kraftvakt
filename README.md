<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="custom_components/kraftvakt/brand/dark_logo@2x.png">
    <img src="custom_components/kraftvakt/brand/logo@2x.png" alt="Kraftvakt" height="128">
  </picture>
</p>

# Kraftvakt: prioritized power management for Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)
[![Validate](https://github.com/aalbretsen/kraftvakt/actions/workflows/validate.yml/badge.svg)](https://github.com/aalbretsen/kraftvakt/actions/workflows/validate.yml)
[![CI](https://github.com/aalbretsen/kraftvakt/actions/workflows/ci.yml/badge.svg)](https://github.com/aalbretsen/kraftvakt/actions/workflows/ci.yml)

Kraftvakt decides which power-hungry appliances may use power, in priority order, for example a water heater, heating cables and EV chargers.
It is made for the Norwegian electricity market and keeps the average consumption over the last hour just below a chosen power limit,
so you avoid a more expensive step in the capacity part of the grid tariff. Everything is set up in a panel in the sidebar. Kraftvakt runs entirely locally, without cloud services.

> **Status:** Currently in beta with preview releases for testing

## Requirements

- Home Assistant 2026.10 or newer
- A sensor from another integration that measures the total power of the house, typically from the HAN port of the electricity meter, with the device class power.
  It may report W or kW. A sensor without a unit is read as W. It reports best at a fixed interval, as a HAN reader on a wire does every 2 to 10 seconds.

## Installation

### HACS (recommended)

1. Open HACS → ⋮ → **Custom repositories**.
2. Add `https://github.com/aalbretsen/kraftvakt` with the type **Integration**.
3. Install **Kraftvakt** and restart Home Assistant.

### Manual

Copy `custom_components/kraftvakt` to `config/custom_components/` in Home Assistant and restart.

## Setup

1. Go to **Settings → Devices & services → Add integration**, search for **Kraftvakt** and finish the setup. It has no settings.
2. Open **Kraftvakt** in the sidebar, or press the cogwheel of the integration, and set the power sensor, the power limit, the appliances and any EV chargers.
   Under the power sensor, the panel tells how it reports, and the power sensor timeout is set from it.
3. Press **Save**, go to **Status** and press **Start regulation**.

## How it works

- You set a **power limit**, the step of the capacity tariff you want to stay below, for example 10,000 W.
  Kraftvakt keeps the average consumption over the last hour, the **tariff average**, below it.
- You sort the appliances and EV chargers in a **priority list**. When power is free, the next one in the list is turned on:
  at once when Kraftvakt knows what it uses, there is room for it, and it was not just turned off, and otherwise after a short waiting time.
  Above the power limit, the lowest one that is on is turned off.
- An **EV charger** gets one ampere at a time, when the power one more ampere uses is free, and only while a car is connected.
- An **essential appliance**, such as a freezer, is always kept on.
- If the power sensor stops giving values, everything but the essential appliances is turned off until it is back.

The helper texts in the panel tell what each setting does.

## Good to know

- Do not turn regulated appliances on or off outside Kraftvakt: it disturbs the regulation, and Kraftvakt sets them back.
  Turn on **‹appliance› excluded from regulation** to control one yourself. It is turned off then, and again at every start and stop of the regulation.
- You can change the configuration while the regulation runs. Press **Restart regulation** in the panel for the changes to take effect.
- Kraftvakt never hands an appliance back. When it is excluded, or the regulation is stopped, it stays as Kraftvakt last set it, often off.
  Turn the water heater on again yourself, or it stays cold. At the restart, one removed from the configuration is turned off, or on if it was essential.
- Prefer devices with local control for appliances that use a lot of power. A device controlled through a cloud service may react late, or not at all while the service is down.
- A HAN reader on a radio network, such as Zigbee, often reports only when the power changes. Kraftvakt handles it,
  but the regulation is steadier when the maximum report interval of the reader is set to 10 seconds or less.

## For advanced users

### The regulation in detail

- **Regulation average:** the average over the regulation window, 10 to 60 seconds, 20 seconds by default. It drives the decisions.
  A meter that reports more often than every 10 seconds may do well with 10 seconds.
  With one that reports every 10 seconds, consider 30 seconds if a cloud-controlled EV charger gets commands too often as consumption varies.
  Kraftvakt keeps the windows by its own clock, in step with the power sensor: a window ends at the report expected when it has lasted its length,
  so a decision comes right after a measurement, and with a HAN reader that reports every 10 seconds, a window of 10 seconds is the newest measurement.
  When that report does not come, the window closes by the clock a moment later.
  An extra report just after a window starts, such as the hourly report of a Kamstrup meter, does not close it.
- **Update interval:** the shortest interval the reports of the power sensor repeat at, learned from the reports of the last hour.
  A report covers the time since the one before, at most one update interval back; before that, the value before it holds,
  so a reader that reports only when the power changes is counted right.
- **Tariff average:** sliding over the last hour. Every clock hour the grid company measures is one of the sliding hours,
  so keeping it below the power limit keeps every clock hour below it, and overconsumption is found early in the hour.
- **Decisions:** each time a regulation window closes, at most one appliance is turned on or off. Above the power limit, the lowest-priority appliance that is on is turned off,
  or as many amperes of an EV charger as the power above the limit needs, at once. Appliances lower in the list give way when one higher up needs the room.
  The order is fixed: an appliance is never turned on before every appliance above it is on.
- **Power reserve:** the free power a step needs before it is turned on. An appliance with a **fixed load** has its power as reserve.
  The first ampere of an EV charger needs its power at minimum current, and each ampere after it what the car used per ampere at the last decision,
  its charging power divided by its current. A step that was just turned on keeps its power reserve until the regulation average shows it.
- **Waiting time:** for an appliance without a fixed load, since Kraftvakt does not know what it uses. None while plenty of power is free,
  and close to the power limit up to the waiting time at the power limit, 300 seconds by default.
  An appliance that is turned on again and again waits longer each time, up to the longest waiting time,
  and as the first time again when it has stayed on or off for longer than that.
  An appliance with a fixed load, and an EV charger, are turned on at once the first time, but wait when they are turned on again,
  so they are not switched on and off again and again. Their waiting time counts their own power reserve,
  so one turned off just above the power limit waits close to the whole waiting time.
  An EV charger counts as turned on again when it is activated after it was deactivated, whatever was switched meanwhile,
  unless it stayed activated or deactivated for longer than the longest waiting time, or its car was disconnected.
  An EV charger waits twice as long by default, set with **Waiting time for EV chargers**.
  An appliance waits no time either while an appliance below it is on, or a car below it charges, as when a variant moves it up:
  nothing below it can be turned on while it waits, so it is turned on at once, and those below give way if the power limit is exceeded.
  An EV charger activated again waits also then, so a short fault does not switch it off and on again at once.
- **Damping of current changes:** an ampere an EV charger loses above the power limit, or to make room for something higher up,
  comes back only when the damping time, 300 seconds by default, has passed since it was taken back.
  It keeps consumption that changes for short moments from moving the charger up and down between the same two amperes.
  An EV charger that loses its last ampere waits its waiting time instead before it is activated again.
  Meanwhile, nothing below the EV charger is turned on, and the status page shows the countdown instead of the power to free.
- **Start delay:** after an EV charger is activated, nothing below it is turned on until its start delay has passed,
  and the other EV chargers of its group get no more current, since the car takes a while to start using power.
  It gets more current itself when the car uses almost all of its power at minimum current, unless another EV charger of its group is next in turn:
  the currents of the group are shared further only when what the car uses is known.
  The status page shows the EV charger as **Starting** until the car uses power, and the countdown while the start delay holds back the next step,
  or its own next ampere.
- **Variants:** an appliance can have variants with another place in the priority list, for example a higher priority in the morning, and their own actions to turn it on or off.
  An appliance that is on stays on at its new place when the nearest appliance or EV charger above it that takes part is on, and gets the turn-on action of the new variant.
  Otherwise it is turned off, and comes on again in its turn.
- **Essential appliance:** kept on also in the safe state and while the regulation is stopped, and turned off only during a penalty. It is at the top of the list, without variants.
- **Excluded appliance:** turned off, also at every start and stop, and gets no other commands until it is included again.
- **Penalty:** a safety valve that should never be needed. If the tariff average goes above the power limit plus the penalty threshold,
  everything is kept off until the overconsumption since the tariff average went above the power limit is paid back.
- **Safe state:** while the power sensor gives no valid value, everything but the essential appliances is kept off. A single missing value is tolerated,
  and a sensor that has not reported for the power sensor timeout has no valid value.
- **Silence close to the timeout:** a power sensor that has been silent for at least half the power sensor timeout in the last hour
  is reported under **Settings → Repairs**. A reader that reports only when the power changes can be silent for minutes,
  and silent longer than the timeout, it puts the regulation in the safe state. Set the maximum report interval of the reader lower, or raise the timeout.
- **Command repeat:** an appliance or EV charger that has had no command for 30 minutes gets the last one again, in case it has changed state by itself.
  An EV charger that still charges after it was deactivated gets the deactivation again after its start delay, at least a minute, up to four times,
  with a warning in the log.
- **Failed action:** an action that fails, or does not finish within the action timeout, is logged, and the regulation goes on as if it worked.
  The command repeat sends it again later.

Kraftvakt does not know what an appliance uses, and reads whether it is on only when the regulation starts. It assumes each appliance is as Kraftvakt last set it.
EV chargers are the exception: Kraftvakt reads whether a car is connected and whether it charges.

### Starting and stopping

The regulation starts by itself when Home Assistant or the integration starts, once Home Assistant has finished starting, provided the configuration is complete.
What is missing is listed on the status page, and under **Settings → Repairs** when Home Assistant starts.
If the stored configuration (`.storage/kraftvakt.config`) cannot be read, Kraftvakt does not start, the integration shows an error, and the file is left unchanged.

A start keeps the appliances as it finds them. An appliance is read from its entity where its actions tell what on looks like:
a switch, light or fan that is on, a thermostat or water heater that is not off, or a thermostat in the HVAC mode its turn-on action sets.
Any other, such as one with custom actions or a thermostat controlled by its temperature, is on when an appliance below it is on, and else as the one above it.
An EV charger whose car charges keeps charging at its minimum current, and the others are deactivated. The essential appliances are turned on, and the excluded ones off.
After a penalty or the safe state, the regulation starts with everything off, and turns them on one by one in priority order.

The **Regulation** switch, and the button on the status page, stop and start the regulation. A stop turns everything off except the essential appliances.
The switch has no stored state, so the regulation runs again after a restart of Home Assistant.
While the regulation runs, the status page also has **Restart regulation**, which starts it again at once.

A configuration saved while the regulation is stopped takes effect at once. One saved while it runs takes effect when you press **Restart regulation** in the panel.
A restart keeps the appliances on or off as the regulation had set them, turns off removed appliances and EV chargers, but turns on a removed essential appliance,
and sets an EV charger that charges to its minimum current. An appliance that moved in the priority list is handled as when a variant moves it.

### Cloud-controlled devices

A command to a device controlled through a cloud service may be delayed, or lost while the service is down.
Kraftvakt logs the failure, goes on as if the command worked, and sends it again with the command repeat,
so an appliance may stay on longer than the regulation wants and the power limit may be exceeded.
An action that does not finish is stopped by the action timeout, and the commands that waited for it are merged,
so only the newest command for each appliance and EV charger is sent.
Mark an EV charger controlled through a cloud service as a **Cloud-controlled EV charger**, and give it a start delay that covers how long the car takes to start charging.

An entity of an appliance, EV charger or EV charger group that no longer exists in Home Assistant is reported under **Settings → Repairs**,
except one named only in a template or an action.
An entity that is only unavailable, for example while its cloud service is down, is not.

### EV charging

EV chargers are put in groups, for example one for the garage and one for the cabin. A group has its own place in the priority list and its own settings.
A group with one EV charger is shown as that EV charger on the status page, and the settings for how the cars share the power apply, and can be changed, only with more than one.
An EV charger is a device in Home Assistant, and its entities belong to that device;
a value from another device, such as whether the car is connected from the car's own integration, is given as a template.
When Kraftvakt has a charger profile for the device, choosing it fills in the fields. A profile uses only enabled entities.

An EV charger charges only when Kraftvakt has activated it, so a car that is connected does not start charging by itself.
Kraftvakt activates and deactivates it in one of three ways: by turning on and off a switch that allows charging, by custom actions,
or by the charging current, where 0 A stops charging.

- An EV charger without a car is not activated, and does not stand in the way of the others.
- An EV charger with a car is activated when its **power at minimum current** is free, and keeps the minimum current until the car uses at least half of it.
  Set the power at minimum current to what the car uses at the minimum current, since the regulation relies on it.
- Kraftvakt never guesses that a car is done. A full car stays activated at the minimum current, so it may use power again whenever there is room,
  for example to heat in the morning.
- A car that charges gets one more ampere when the power it uses per ampere is free.
- A car that suddenly uses more than the regulation counted on is cut back at once: above the power limit,
  as many amperes are taken as the power above the limit needs, by what the car uses per ampere.

**Car connected**, the optional **car charging** and the fault flag are each a boolean entity, the states of an entity, or a template.
An unavailable entity or a template that fails counts as false.

The settings of the group decide how its cars share the power:

| | Dynamic charging order off | Dynamic charging order on |
|---|---|---|
| **One EV charger at a time** | While no car charges, every car waits at the minimum current. The first in the charging priority that uses power charges, and the ones below it wait as **Queued**. A car higher up that uses power takes over. | While no car charges, every car waits at the minimum current. The first that uses power charges until it stops, and the others wait as **Queued**. |
| **Several at once** | The EV chargers share the power, one ampere each in turn in the charging priority. A car connected higher up gets room first. | The EV chargers that are activated share the power. A car connected later waits as **Queued** until its power at minimum current is free, if need be after the others are set to their minimum current. An EV charger that was deactivated waits its waiting time first, and the others get no more current meanwhile. |

With dynamic charging order, an EV charger that stops charging, for whatever reason, goes to the back of the queue.
One whose car is disconnected is deactivated, so a car connected again waits for its turn.

**Restrict to one EV charger at a time** applies never, which is the default, always, or while an expression is true:
a binary sensor or switch, or a template that gets the power limit in W as `power_limit`.
An EV charger needs about 5,000 W, so with a power limit of 10,000 W one car at a time is full sooner, and with 15,000 W two cars can charge at once.
The expression is read at each decision, so the EV chargers share the power anew as soon as the power limit is changed.

- **Charging window:** the EV charger charges only within this time each day, in the time zone of Home Assistant.
  With **Charge until the car is disconnected**, a car that has used power within the charging window may go on charging after it,
  when there is room, until it is disconnected. Kraftvakt forgets that the car has used power at a restart of Home Assistant.
- **‹charger› override charging window** lets the EV charger charge outside the charging window. It only allows charging: it does not move the EV charger ahead of the others.
- **Start delay:** how long the car may take to start charging after the EV charger is activated. Nothing below the EV charger is turned on meanwhile.
  The charger profile fills it in when the device is chosen. A new EV charger gets 180 seconds, which is kept when the device has no profile.
- **Cloud-controlled EV charger:** gets no repeated commands while no car is connected.
- **Deactivate on fault:** while a fault flag shows a fault, the EV charger is deactivated, and the others in its group may charge.
  An unavailable entity is no fault, so a cloud service that is down does not stop the charging.
- An EV charger that can only take a current is turned on and off by **the charging current**: it is stopped with 0 A, so its current entity must take 0 A.

### The panel

The panel has the status page, four configuration pages: **General**, **Appliances**, **EV charging** and **Advanced**, and the **Diagnostics** page.
Only administrators have access.
Changes are collected in a draft and stored with **Save**. While the regulation runs, they take effect when it is restarted.

Actions adapt to the domain of the entity, and every action can also be **Custom actions**, made with the action editor of Home Assistant,
and every value from a template is a **Custom template**.
A thermostat starts with the action that sets its HVAC mode, since most thermostats are better controlled that way.
Its target temperature may be a fixed value, a template, or read from a sensor, a number helper or another thermostat,
for example a helper with the temperature you want. It is read when the action runs, so a new value reaches the thermostat at the next command or command repeat.

The status page shows the consumption and the averages against the power limit, the next decision, the safe state and the penalty,
and the appliances and EV chargers as they stand, in priority order,
with the waiting time or the power that must be freed before the next one is turned on. Hover over a label for its explanation, and press a row or a tile to open its entity.

### Entities

All entities belong to the service device **Kraftvakt**, whose page shows them under **Controls**, **Sensors**, **Configuration** and **Diagnostic**.

| Entity | Description |
|---|---|
| **Regulation** | |
| `switch.kraftvakt_regulation` (Regulation) | On while the regulation runs. Turn off to stop the regulation, and on to start it again. |
| `binary_sensor.kraftvakt_regulation_safe_state` (Regulation safe state) | On while the regulation is in safe state. Can trigger an automation that notifies you. |
| `sensor.kraftvakt_regulation_steps_on` (Regulation steps on) | Diagnostic. The number of steps that are on: each appliance that is not essential is one step, and each ampere of an EV charger, from the minimum current up, is one step. |
| **Power** | |
| `number.kraftvakt_power_limit` (Power limit) | The power limit in W, the same as in the panel. Can also be set while the regulation runs. |
| `sensor.kraftvakt_power_regulation_average` (Power regulation average) | The regulation average in W. |
| `sensor.kraftvakt_power_tariff_average` (Power tariff average) | The tariff average in W. |
| `sensor.kraftvakt_power_free` (Power free) | The power limit minus the regulation average, in W. Negative above the power limit. |
| **Waiting time** | |
| `sensor.kraftvakt_waiting_time_remaining` (Waiting time remaining) | Diagnostic. Seconds until the decision where the waiting appliance is turned on, or an EV charger gets its next ampere or is activated again, or the start delay of an EV charger ends, 0 when nothing waits. |
| `sensor.kraftvakt_waiting_time_next_turn_on` (Waiting time next turn-on (calculated)) | Diagnostic, disabled by default. The waiting time in seconds an appliance without a fixed load gets from the last regulation average and the waiting time curve, without the growth on repeated turn-on, the power reserves kept free, or the longer waiting time for EV chargers. |
| **Penalty** | |
| `binary_sensor.kraftvakt_penalty_active` (Penalty active) | On during a penalty period. |
| `sensor.kraftvakt_penalty_overconsumption` (Penalty overconsumption) | The overconsumption in Wh at the last decision: the net energy above the power limit since the tariff average went above it. 0 when there is none. |
| **Appliance** | |
| `switch.kraftvakt_appliance_<appliance>_excluded` (‹appliance› excluded from regulation) | Configuration. One per appliance. Turn on to take the appliance out of the regulation, so it is never turned on and gets no repeated commands. |
| **EV charger** | |
| `switch.kraftvakt_charger_<charger>_excluded` (‹charger› excluded from regulation) | Configuration. One per EV charger. Turn on to take the EV charger out of the regulation, so the car never charges and the EV charger gets no repeated commands. |
| `switch.kraftvakt_charger_<charger>_window_override` (‹charger› override charging window) | Configuration. One per EV charger. Turn on to let the EV charger charge outside the charging window. Turns itself off as chosen in **End the override**. |
| `switch.kraftvakt_charger_<charger>_charge_until_disconnected` (‹charger› charge until car disconnected) | Configuration. One per EV charger. The same setting as **Charge until the car is disconnected** in the panel. Can be changed while the regulation runs. |
| `binary_sensor.kraftvakt_charger_<charger>_allowed_to_charge` (‹charger› allowed to charge) | Diagnostic. One per EV charger. On while the EV charger may charge: it is not excluded, has no fault, and is inside its charging window, has the override on, or has charge until the car is disconnected on and its car has used power within the window and is not disconnected. |
| `sensor.kraftvakt_charger_<charger>_state` (‹charger› state) | Diagnostic. One per EV charger. The state of the EV charger as on the status page, such as charging, queued or car disconnected, and stopped while the regulation is stopped. The attributes `icon`, `color` and `badge_color` follow the state, for templates in a dashboard: `color` for the icon, and `badge_color` for a circle behind the icon in white, darker for the grey and amber states. The colours are colour names of Home Assistant. |

The sensors are updated every time a regulation window closes. The sensors that depend on the averages are unavailable until the first regulation window has closed,
and after two regulation windows in a row closed without a valid value from the power sensor.

When Kraftvakt starts, the hour before is read from the history of the power sensor in the recorder, so the tariff average is right also just after a restart.
When Home Assistant has been paused, for example on a host that sleeps, the regulation windows it missed are skipped, with a warning in the log.

The power limit, the switches and **charge until car disconnected** can be changed while the regulation runs, and apply from the next decision without a restart.
Their state is stored at once and kept over a restart. The entities of an EV charger are kept when it is moved to another group.

The entity IDs are the same in every language. The names follow the language of Home Assistant:
‹appliance› is the name of the entity of the appliance, and ‹charger› the name of the device of the EV charger.
The entity ID keeps the name from when the appliance or EV charger was added.

### Diagnostics

**Download diagnostics** on the integration's page gives the saved configuration, and the one in use while it waits for a restart,
the status, everything Kraftvakt holds in memory, the decisions and the last failed actions,
the device of each EV charger with its entities and their values, and the history of the last 24 hours from the recorder, for a bug report.
What it holds in memory includes the measurements of the power sensor over the last hour, and the decisions of the hour before the last decision,
with the commands of the last start and of the decisions before those.
The history holds the states of the entities the regulation reads and sets: the power sensor, the entities of the conditions and actions,
the entities the actions read, such as the source of a temperature, and Kraftvakt's own entities,
except the averages, power free and the calculated waiting time, which change at every regulation window.
An entity in a template counts when the template reads it at the download, and the entities Kraftvakt sets come with their attributes.

The **Diagnostics** page in the panel shows the same as it happens: whether the power sensor and the actions are healthy, how the power sensor has reported over the last hour,
when the regulation started,
when each command is repeated, the consumption over the last hour with the averages and what each appliance and EV charger was set to, and the commands and failed actions.
What an appliance or EV charger was set to before the last start is not known, since the commands of a stop are not kept,
so just after a start the hour is mostly not known, and after an hour of regulation all of it is known.

### Template and action examples

Templates use the template language of Home Assistant (Jinja2), and actions are the same as in automations and scripts.
In the action editor you can switch to YAML from the ⋮ menu and paste the examples.
Every template and action of an appliance gets the variables `entity_id` (the entity of the appliance) and `entity` (its state object,
for example `entity.state` and `entity.attributes`), so the templates keep working when the entity is replaced.
Those of an EV charger get `device_id`, the device of the EV charger, and the expression of an EV charger group gets `power_limit`, the power limit in W.
The action for the charging current also gets `current`, `min_current` and `max_current`. `current` is always between the minimum and maximum charging current,
except 0 for an EV charger whose charging is turned on and off by the charging current.

A template is true only when it gives the boolean value true. Anything else, including an error in the template, counts as false. An entity is true only when it is `on`.

**Variant «Morning»** that gives the water heater a higher priority between 05 and 08:

```jinja
{{ 5 <= now().hour < 8 }}
```

**Variant «Cold»** for a heat pump when it is below 18 degrees indoors:

```jinja
{{ entity.attributes.current_temperature | float(99) < 18 }}
```

**Car connected** from the status sensor of the charger, the same as the states of the entity with `disconnected` as the state for disconnected:

```jinja
{{ states('sensor.garage_charger_status') in ['connected', 'charging', 'awaiting_start'] }}
```

**Charging power** from a sensor in kW whose unit is not set, in W:

```jinja
{{ states('sensor.garage_charger_power_kw') | float * 1000 }}
```

**Car charging** from a sensor with the charging current the charger reports:

```jinja
{{ states('sensor.garage_charger_current') | float(0) > 1 }}
```

When the sensor is unavailable, `float(0)` gives 0 and the template gives false, so the EV charger counts as not charging,
and as stopped for **End the override**. Leave out the default, `| float`, to let an unavailable sensor give no value instead:
the EV charger still counts as not charging, but the override does not end.

**Fault flag** from the status sensor of the charger:

```jinja
{{ is_state('sensor.garage_charger_status', 'error') }}
```

**Restrict to one EV charger at a time** while the power limit is below 15,000 W:

```jinja
{{ power_limit < 15000 }}
```

**State of an EV charger** in a dashboard, as the label in the language of Home Assistant, the icon, its colour and the colour of a badge behind it:

```jinja
{{ state_translated('sensor.kraftvakt_charger_garage_state') }}
{{ state_attr('sensor.kraftvakt_charger_garage_state', 'icon') }}
{{ state_attr('sensor.kraftvakt_charger_garage_state', 'color') }}
{{ state_attr('sensor.kraftvakt_charger_garage_state', 'badge_color') }}
```

**Turn on** an appliance by setting a temperature instead of turning it on:

```yaml
- action: climate.set_temperature
  target:
    entity_id: "{{ entity_id }}"
  data:
    temperature: 22
```

**Turn off** the same appliance by setting it to frost protection:

```yaml
- action: climate.set_temperature
  target:
    entity_id: "{{ entity_id }}"
  data:
    temperature: 8
```

**Set charging current** with a service from the charger's integration that takes the current per phase.
`my_charger.set_current` is an example; use the service and fields of your charger's integration:

```yaml
- action: my_charger.set_current
  data:
    device_id: "{{ device_id }}"
    phase1: "{{ current }}"
    phase2: "{{ current }}"
    phase3: "{{ current }}"
```

## Development

Requires Python in the version in `pyproject.toml`, the same as the Home Assistant version in `requirements_dev.txt` requires, and [uv](https://docs.astral.sh/uv/).
The development dependencies are in `requirements_dev.txt`. Make the virtual environment once:

```bash
uv venv --python 3.14
nvm use
```

Build all with Node active, see [Panel](#panel):

```bash
uv run scripts/build.py
```

The script installs the development dependencies of the integration and the panel, runs the tests with the coverage required, ruff and mypy,
and checks the format of, type checks, tests and builds the panel. It stops at the first step that fails, and tells when the panel bundle has changed and must be committed.
Every commit passes it.

The code is in `custom_components/kraftvakt/`. The regulation is plain Python without Home Assistant in `regulation/`, and `runtime.py` connects it to Home Assistant.
The charger profiles are in `charger_profiles/`, one module per profile in `charger_profiles/profiles/`.
The tests are in `tests/`, with unit tests in `tests/unit/`, and the panel's tests in `frontend/test/`. The simulator is in `simulator/`, see [SIMULATOR.md](SIMULATOR.md).
The tools that read a file from **Download diagnostics**, for example to draft a charger profile from it or to count how often each appliance and EV charger was switched,
are in `diagnostics/`, see [DIAGNOSTICS.md](DIAGNOSTICS.md).

### Panel

The panel is written in Lit and TypeScript in `frontend/` and built with Node.js, in the version in `.nvmrc`, the same as the Home Assistant frontend uses.
Install and activate it with [nvm](https://github.com/nvm-sh/nvm) or [nvm.fish](https://github.com/jorgebucaran/nvm.fish):

```bash
nvm install
```

```bash
nvm use
```

The built bundle, `custom_components/kraftvakt/frontend/kraftvakt-panel.js`, is committed, because HACS installs straight from the repository.
Build it again after every change in `frontend/`, and commit the source and the bundle together. CI fails if the committed bundle does not match the source.
`scripts/build.py` builds it with everything else; to work on the panel alone:

```bash
cd frontend
npm ci
npm run format:check
npm run typecheck
npm test
npm run build
```

`npm run format` formats the panel with Prettier, and `npm run watch` builds again on every change.
The bundle is loaded with the version from `manifest.json` in the URL, so the browser may use an old bundle after a new build.
Reload the page without cache then. The texts of the panel are in `frontend/src/translations/` (English and Norwegian) and follow the language of the user in Home Assistant.

### Dependencies

Every dependency is pinned, and most follow Home Assistant: `pytest-homeassistant-custom-component` decides the version of Home Assistant and pytest,
Home Assistant decides the frontend, ruff, mypy and Python, and the Home Assistant frontend decides Node, Lit, TypeScript and `@mdi/js`.
The other build tools of the panel and the GitHub actions get their newest release. Update them all with Node active:

```bash
uv run scripts/update_dependencies.py
```

The script asks before it changes the Python used for development or Node, and updates the rest without asking.
Python is offered in the newest version Home Assistant supports; accepting it changes the version in every file that names it and makes `.venv` again.
Node is offered in the version the Home Assistant frontend uses, and the script tells when a newer Node LTS release exists.
At the end, the script prints what changed, and asks whether to build all with `scripts/build.py`.
When Node has changed, the build stops: activate the new Node, and build again:

```bash
nvm install
```

```bash
uv run scripts/build.py
```

### Releasing

Versions follow [SemVer](https://semver.org/). A release is made from an up-to-date `main` with a clean working tree and Node active:

```bash
uv run scripts/release.py 0.2.0
```

The script builds all with `scripts/build.py`, sets the version in `manifest.json`, `pyproject.toml` and the panel's `package.json` and lock file, commits, tags `v0.2.0`,
and asks before it pushes `main` and the tag. The tag starts the release workflow, which checks the versions and creates a draft release on GitHub.
Write the release notes there and publish it; HACS offers only published releases.
A version with a pre-release part, like `0.2.0-beta.1`, becomes a GitHub pre-release, which HACS offers only to users who turn on pre-releases for Kraftvakt.

### Local Home Assistant

Run a local Home Assistant against the repository. `config/custom_components/` is a plain folder with one link to Kraftvakt and one to the simulator:

```bash
mkdir -p config/custom_components
ln -s ../../custom_components/kraftvakt config/custom_components/kraftvakt
ln -s ../../simulator/custom_components/kraftvakt_simulator config/custom_components/kraftvakt_simulator
uv run hass -c config
```

The simulator, for testing without a HAN port and real appliances, is described in [SIMULATOR.md](SIMULATOR.md).

From the same machine you log in without a password at http://127.0.0.1:8123 (`trusted_networks` for `127.0.0.1` and `::1` in `config/configuration.yaml`).
Other machines require a password.

### WebSocket API

The panel talks to the integration over its own WebSocket commands. All of them require an administrator.

| Command | Does |
|---|---|
| `kraftvakt/capabilities` | Gives the standard actions per field, the limits and the defaults. |
| `kraftvakt/charger_profile/get` | Gives the charger profile of a device, if Kraftvakt has one, and the fields of an EV charger it fills. |
| `kraftvakt/config/get` | Gives the saved configuration, the names of the entities and what is missing. |
| `kraftvakt/power_sensor/analysis` | Gives how a sensor reports and the power sensor timeout suggested for it: from the reports of the last hour of the power sensor Kraftvakt follows, else from its history or by listening to it for up to 30 seconds. |
| `kraftvakt/config/save` | Stores the whole configuration, which takes effect at once while the regulation is stopped, and at the next start while it runs. An invalid configuration is not stored, and the response gives the errors per field. |
| `kraftvakt/regulation/set_running` | Starts or stops the regulation, as the **Regulation** switch. |
| `kraftvakt/regulation/restart` | Starts the regulation with the saved configuration, also while it runs. |
| `kraftvakt/status/subscribe` | Sends the status at once and then for every regulation window, every decision, and on start, stop and save, and when missed regulation windows are skipped. |
| `kraftvakt/diagnostics/subscribe` | Sends what the diagnostics page shows at the same times as the status, with the measurements and decisions in full at first and then only the new ones. |

### Logo and icon

The sources are in `assets/brand/`. The PNG files in `custom_components/kraftvakt/brand/` (loaded directly by Home Assistant from 2026.3) are built with:

```bash
uv run --with cairosvg --with pillow scripts/build_brand.py
```

## License

[MIT](LICENSE)
