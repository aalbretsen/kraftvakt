"""Runs Kraftvakt inside Home Assistant."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, CoreState, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from .actions import ActionRunner
from .config_model import Charger, Issue, KraftvaktConfig
from .config_validation import missing_items
from .decision_clock import DecisionClock, first_decision_from
from .decision_input import chargers_without_car, excluded_appliances, excluded_chargers, read_decision_input
from .decision_log import DecisionLog
from .entity import item_name
from .json_values import plain
from .measurement import MissedWindows, WindowAverages
from .power_measurement import PowerMeasurement, WindowCloses, WindowListener
from .regulation.charging import ChargerStatus
from .regulation.engine import RegulationEngine
from .regulation.model import Command, DecisionInput, PowerToFree, RepeatsDue, SetChargingCurrent, Waiting, command_dict
from .regulation.penalty import PenaltyState
from .repairs import (
    async_check_entities,
    async_clear_not_started,
    async_report_not_started,
)
from .report_analysis import ReportAnalysis
from .settings import Settings
from .start_state import PreviousRegulation, read_start_state, released_items

_LOGGER = logging.getLogger(__name__)

type KraftvaktConfigEntry = ConfigEntry[KraftvaktRuntime]
type StatusListener = Callable[[], None]


class ConfigIncompleteError(HomeAssistantError):
    """Raised when the regulation is started before the configuration is complete."""

    def __init__(self, missing: Sequence[Issue]) -> None:
        super().__init__("The configuration is not complete: " + ", ".join(issue.code for issue in missing))
        self.missing = list(missing)


class KraftvaktRuntime:
    """Runs the regulation on the windows of the power measurement.

    The windows follow the updates of the power sensor, also while the
    regulation is stopped. The decision clock tells at which window close a
    decision is made.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        settings: Settings,
        action_lock: asyncio.Lock | None = None,
    ) -> None:
        """Create the runtime for the stored settings.

        Runtimes that share `action_lock` carry out their actions one at a
        time, so a new runtime after a reload waits for the actions of the old.
        """
        self._hass = hass
        self._settings = settings
        config = settings.config
        self._missing = missing_items(settings.saved_config)
        self._config_version = 0
        self._engine = RegulationEngine(config)
        self._action_lock = action_lock or asyncio.Lock()
        self._actions = self._action_runner(config)
        self._decision_log = DecisionLog()
        self._failed_actions: deque[dict[str, Any]] = deque(maxlen=20)
        self._measurement = PowerMeasurement(hass, lambda: self.config.general, self._notify_status)
        self._decisions = DecisionClock()
        self._status_listeners: list[StatusListener] = []
        self._cancel_start_when_started: CALLBACK_TYPE | None = None

    @property
    def latest_averages(self) -> WindowAverages | None:
        return self._measurement.latest_averages

    @property
    def power_measurements(self) -> list[tuple[datetime, float]]:
        return self._measurement.measurements

    @property
    def power_sensor_valid(self) -> bool:
        return self._measurement.sensor_valid

    @property
    def power_sensor_silent(self) -> bool:
        return self._measurement.sensor_silent

    @property
    def followed_power_sensor(self) -> str | None:
        return self._measurement.followed_sensor

    @property
    def last_power_update_at(self) -> datetime | None:
        return self._measurement.last_update_at

    def power_report_analysis(self) -> ReportAnalysis:
        return self._measurement.report_analysis()

    def window_closes(self) -> WindowCloses:
        return self._measurement.window_closes()

    @property
    def last_missed_windows(self) -> MissedWindows | None:
        return self._measurement.last_missed_windows

    @property
    def queued_commands(self) -> int:
        return self._actions.queued_commands

    @property
    def started_at(self) -> datetime | None:
        return self._engine.started_at

    def repeats_due_at(self) -> RepeatsDue:
        return self._engine.repeats_due_at(excluded_appliances(self._settings), excluded_chargers(self._settings), chargers_without_car(self._hass, self._settings))

    @property
    def config(self) -> KraftvaktConfig:
        return self._settings.config

    @property
    def missing(self) -> list[Issue]:
        """Return what is missing in the saved configuration, which the next start uses."""
        return list(self._missing)

    @property
    def restart_required(self) -> bool:
        """Return whether a saved configuration waits for the regulation to start again."""
        return self._settings.restart_required

    @property
    def running(self) -> bool:
        return self._engine.running

    @property
    def safe_state(self) -> bool:
        return self._engine.safe_state

    @property
    def penalty(self) -> PenaltyState:
        return self._engine.penalty

    @property
    def config_version(self) -> int:
        """Return a number that changes each time the stored configuration changes."""
        return self._config_version

    @property
    def steps_on(self) -> int:
        return self._engine.steps_on

    @property
    def appliances_on(self) -> frozenset[str]:
        return self._engine.appliances_on

    @property
    def excluded_appliances(self) -> frozenset[str]:
        return self._engine.excluded_appliances

    @property
    def current_variants(self) -> Mapping[str, str | None]:
        return self._engine.current_variants

    @property
    def waiting(self) -> Waiting | None:
        return self._engine.waiting

    @property
    def power_to_free(self) -> PowerToFree | None:
        return self._engine.power_to_free

    @property
    def next_decision_at(self) -> datetime | None:
        """Return when the next decision is expected, when the power sensor reports at its interval, or None while stopped."""
        started_at = self._engine.started_at
        if started_at is None:
            return None
        return self._decisions.next_decision_at(started_at, self._measurement.window_start, self._measurement.window_end, self._measurement.window_length)

    @property
    def window_length(self) -> timedelta:
        return self._measurement.window_length

    @property
    def waiting_ends_at(self) -> datetime | None:
        """Return the first decision at or after the end of the waiting time, if any."""
        waiting = self._engine.waiting
        next_decision_at = self.next_decision_at
        if waiting is None or next_decision_at is None:
            return None
        return first_decision_from(waiting.until, next_decision_at, self.window_length)

    @property
    def curve_waiting_time(self) -> timedelta | None:
        averages = self._measurement.latest_averages
        if averages is None or averages.regulation_average_w is None:
            return None
        return self._engine.curve_waiting_time(averages.regulation_average_w)

    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def recent_decisions(self) -> list[dict[str, Any]]:
        """Return the decisions of the hour before the last one, oldest first, for the diagnostics."""
        return self._decision_log.records

    @property
    def commands_before_decisions(self) -> dict[str, Any] | None:
        """Return the commands that set the appliances and chargers before the decisions kept, for the diagnostics."""
        return self._decision_log.commands_before

    @property
    def failed_actions(self) -> list[dict[str, Any]]:
        """Return the last failed actions, oldest first, for the diagnostics."""
        return list(self._failed_actions)

    @property
    def chargers(self) -> Mapping[str, ChargerStatus]:
        return self._engine.chargers

    @property
    def charging_priorities(self) -> Mapping[str, list[str]]:
        return self._engine.charging_priorities

    @property
    def one_at_a_time(self) -> Mapping[str, bool]:
        return self._engine.one_at_a_time

    def diagnostics(self) -> dict[str, Any]:
        """Return what the runtime and each of its parts hold in memory, one section per part."""
        return {
            "runtime": {
                "waiting_for_home_assistant_start": self._cancel_start_when_started is not None,
                "actions_running": self._action_lock.locked(),
            },
            "engine": self._engine.diagnostics(),
            "measurement": self._measurement.diagnostics(),
            "decision_clock": self._decisions.diagnostics(),
            "action_runner": self._actions.diagnostics(),
            "settings": self._settings.diagnostics(),
        }

    @callback
    def async_start(self) -> None:
        """Start measuring, and start the regulation if it can.

        While Home Assistant starts, the regulation waits until it has started, so
        that the integrations of the appliances are loaded before they are turned
        off.
        """
        self._measurement.async_add_window_listener(self._async_window_closed)
        self._measurement.async_start()
        if self._hass.state is CoreState.running:
            self._start_regulation_if_complete(self._measurement.started_at)
        else:
            self._cancel_start_when_started = async_at_started(self._hass, self._async_home_assistant_started)

    @callback
    def _async_home_assistant_started(self, _hass: HomeAssistant) -> None:
        self._cancel_start_when_started = None
        self._start_regulation_if_complete(dt_util.utcnow())

    def _start_regulation_if_complete(self, now: datetime) -> None:
        if self._missing:
            async_report_not_started(self._hass)
        else:
            self._start_regulation(now)

    def _forget_start_when_started(self) -> None:
        if self._cancel_start_when_started:
            self._cancel_start_when_started()
            self._cancel_start_when_started = None

    @callback
    def async_shutdown(self) -> None:
        self._forget_start_when_started()
        self._measurement.async_shutdown()

    @callback
    def async_start_regulation(self) -> None:
        """Start the regulation with the saved configuration, if it does not run.

        Raises ConfigIncompleteError if the configuration is not complete.
        """
        if not self._engine.running:
            self.async_restart_regulation()

    @callback
    def async_restart_regulation(self) -> None:
        """Start the regulation with the saved configuration, keeping the appliances and chargers as they are.

        A restart while the regulation runs keeps them as the regulation had set
        them, and sends the appliances and chargers that leave it the commands of
        a stop. Raises ConfigIncompleteError if the configuration is not complete.
        """
        if self._missing:
            raise ConfigIncompleteError(self._missing)
        self._forget_start_when_started()
        previous = PreviousRegulation(self.config, self._engine.appliances_on, self._engine.current_variants) if self._engine.running else None
        if previous is not None:
            self._execute(self._engine.release(*released_items(previous.config, self._settings.saved_config)))
        self._use_saved_config()
        self._start_regulation(dt_util.utcnow(), previous)

    @callback
    def async_stop_regulation(self) -> None:
        self._forget_start_when_started()
        if not self._engine.running:
            return
        self._decisions.restart()
        self._execute(self._engine.stop(excluded_appliances(self._settings)))
        self._use_saved_config()
        self._notify_status()

    async def async_save_config(self, config: KraftvaktConfig) -> None:
        """Save a configuration, used at once while the regulation is stopped, and from the next start while it runs."""
        await self._settings.async_save_config(config)
        if not self._engine.running:
            self._use_saved_config()
        self._config_version += 1
        self._missing = missing_items(config)
        self._notify_status()

    async def async_set_power_limit(self, power_limit_w: int) -> None:
        """Save a new power limit, used from the next decision also while running."""
        if power_limit_w == self.config.general.power_limit_w:
            return
        await self._async_change_config(lambda config: replace(config, general=replace(config.general, power_limit_w=power_limit_w)))

    async def async_set_charge_until_disconnected(self, charger_id: str, charge_until_disconnected: bool) -> None:
        """Save whether the charger may charge until the car is disconnected after its window.

        It can be changed while the regulation runs, and applies from the next
        decision without a restart.
        """
        charger = _charger(self.config, charger_id)
        if charger is None or charger.charge_until_disconnected == charge_until_disconnected:
            return

        def change(config: KraftvaktConfig) -> KraftvaktConfig:
            charger = _charger(config, charger_id)
            return config if charger is None else config.with_charger(replace(charger, charge_until_disconnected=charge_until_disconnected))

        await self._async_change_config(change)

    async def _async_change_config(self, change: Callable[[KraftvaktConfig], KraftvaktConfig]) -> None:
        """Save a change made by an entity, in the active and the saved configuration, used from the next decision."""
        await self._settings.async_change_config(change)
        self._config_version += 1
        self._engine.use_power_limit(self.config.general.power_limit_w)
        self._notify_status()

    @callback
    def async_add_window_listener(self, listener: WindowListener) -> CALLBACK_TYPE:
        return self._measurement.async_add_window_listener(listener)

    @callback
    def async_add_status_listener(self, listener: StatusListener) -> CALLBACK_TYPE:
        """Call `listener` each time the status of the regulation may have changed."""
        self._status_listeners.append(listener)
        return lambda: self._status_listeners.remove(listener)

    def _start_regulation(self, now: datetime, previous: PreviousRegulation | None = None) -> None:
        async_clear_not_started(self._hass)
        async_check_entities(self._hass, self.config)
        self._decisions.restart()
        found = read_start_state(self._hass, self._settings, previous)
        commands = self._engine.start(now, excluded_appliances(self._settings), found)
        self._decision_log.start(now, commands)
        self._execute(commands)
        self._notify_status()

    @callback
    def _async_window_closed(self, averages: WindowAverages) -> None:
        if self._engine.running:
            self._decisions.add(averages)
            if self._decisions.is_due(self._engine.started_at):
                self._decide(averages)
            self._repeat_commands(averages.end)
        self._notify_status()

    def _decide(self, averages: WindowAverages) -> None:
        decision = read_decision_input(
            self._hass,
            self._settings,
            averages,
            self._decisions.take_windows(),
            self._measurement.sensor_lost,
        )
        result = self._engine.decide(decision)
        for charger_id in result.overrides.ended:
            self._settings.async_reset_window_override(charger_id)
        self._settings.async_arm_overrides(result.overrides.armed)
        self._settings.async_update_charged_in_window(result.charged_in_window.added, result.charged_in_window.removed)
        self._record_decision(decision, result.commands)
        self._execute(result.commands)

    def _record_decision(self, decision: DecisionInput, commands: list[Command]) -> None:
        penalty = self._engine.penalty
        record = plain(
            {
                "time": decision.now,
                "regulation_average_w": _rounded(decision.regulation_average_w),
                "tariff_average_w": _rounded(decision.tariff_average_w),
                "power_sensor_valid": decision.power_sensor_valid,
                "safe_state": self._engine.safe_state,
                "penalty_active": penalty.active,
                "overconsumption_wh": round(penalty.overconsumption_wh, 1),
                "waiting": self._engine.waiting,
                "commands": [command_dict(command) for command in commands],
            }
        )
        self._decision_log.add(decision.now, commands, record)
        _LOGGER.debug("Decision: %s", record)

    def _use_saved_config(self) -> None:
        """Make the saved configuration active, with a new engine and action runner; the averages go on."""
        general = self.config.general
        self._settings.async_use_saved_config()
        config = self.config
        self._engine = RegulationEngine(config)
        self._actions = self._action_runner(config)
        if config.general != general:
            self._measurement.async_settings_changed()

    def _action_runner(self, config: KraftvaktConfig) -> ActionRunner:
        return ActionRunner(self._hass, config, self._action_lock, self._action_failed)

    def _action_failed(self, action: str, error: str) -> None:
        """Remember the failure for the diagnostics, and look for removed entities."""
        self._failed_actions.append(plain({"time": dt_util.utcnow(), "action": action, "error": error}))
        async_check_entities(self._hass, self.config)

    def _repeat_commands(self, now: datetime) -> None:
        commands = self._engine.repeat_commands(now, excluded_appliances(self._settings), excluded_chargers(self._settings), chargers_without_car(self._hass, self._settings))
        if commands:
            _LOGGER.debug(
                "Commands repeated at %s: %s",
                dt_util.as_local(now).isoformat(timespec="seconds"),
                commands,
            )
            self._warn_chargers_still_charging(commands)
            self._execute(commands)

    def _warn_chargers_still_charging(self, commands: list[Command]) -> None:
        repeated = {command.charger_id for command in commands if isinstance(command, SetChargingCurrent)}
        chargers = {charger.id: charger for charger in self.config.chargers}
        for charger_id, repeats in self._engine.chargers_still_charging.items():
            if charger_id in repeated:
                _LOGGER.warning("%s still charges after it was deactivated: the deactivation is sent again, repeat %d", item_name(self._hass, chargers[charger_id]), repeats)

    def _execute(self, commands: Sequence[Command]) -> None:
        if commands:
            self._hass.async_create_background_task(self._actions.async_execute(commands), "kraftvakt actions")

    def _notify_status(self) -> None:
        for listener in list(self._status_listeners):
            listener()


def _charger(config: KraftvaktConfig, charger_id: str) -> Charger | None:
    return next((charger for charger in config.chargers if charger.id == charger_id), None)


def _rounded(power_w: float | None) -> int | None:
    return None if power_w is None else round(power_w)
