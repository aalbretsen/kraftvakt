"""Actions that turn appliances and chargers on and off."""

from __future__ import annotations

import asyncio
import copy
import logging
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from homeassistant.const import STATE_OFF
from homeassistant.core import Context, HomeAssistant, split_entity_id, valid_entity_id
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.script import Script, async_validate_actions_config
from homeassistant.helpers.template import Template, is_template_string

from .conditions import item_variables
from .config_model import (
    APPLIANCE_ACTION_KINDS,
    CHARGER_ACTION_KINDS,
    ActionConfig,
    ActionKind,
    ActionMode,
    Appliance,
    Charger,
    Issue,
    KraftvaktConfig,
)
from .const import DOMAIN
from .domain_actions import (
    domain_action_issues,
    domain_action_state,
    domain_action_steps,
    domain_actions_for,
    has_temperature_sources,
    resolved_domain_action,
)
from .entity import item_name
from .regulation.model import (
    ActivateCharger,
    Command,
    DeactivateCharger,
    SetChargingCurrent,
    TurnOffAppliance,
    TurnOnAppliance,
    command_dict,
    without_superseded,
)

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DefaultAction:
    """The action used for the entity domains that have an obvious one."""

    domains: tuple[str, ...]
    service: str
    data: Mapping[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "domains": list(self.domains),
            "service": self.service,
            "data": dict(self.data),
        }


_ON_OFF_DOMAINS: Final = (
    "switch",
    "input_boolean",
    "light",
    "fan",
    "climate",
    "water_heater",
)

DEFAULT_ACTIONS: Final[Mapping[ActionKind, DefaultAction]] = {
    ActionKind.TURN_ON: DefaultAction(_ON_OFF_DOMAINS, "turn_on"),
    ActionKind.TURN_OFF: DefaultAction(_ON_OFF_DOMAINS, "turn_off"),
    ActionKind.SET_CURRENT: DefaultAction(("number", "input_number"), "set_value", {"value": "{{ current }}"}),
}


def action_leaves_state(action: ActionConfig | None, kind: ActionKind, state: str) -> bool | None:
    """Return whether the action leaves its entity in the state, None when that cannot be told.

    A default action turns the entity off or on, whatever state on is, and a
    domain action that sets the state, as the HVAC mode of a thermostat, leaves
    that state. What a custom action does is not known.
    """
    if action is None or action.mode is ActionMode.CUSTOM:
        return None
    if action.mode is ActionMode.DEFAULT:
        return (state == STATE_OFF) == (kind is ActionKind.TURN_OFF)
    expected = domain_action_state(action)
    return None if expected is None else state == expected


def default_action_steps(kind: ActionKind, entity_id: str) -> list[dict[str, Any]]:
    """Return the script steps of the default action for the entity.

    Raises ValueError when the domain of the entity has no default action.
    """
    domain = split_entity_id(entity_id)[0]
    default = DEFAULT_ACTIONS[kind]
    if domain not in default.domains:
        raise ValueError(f"{domain} has no default action to {kind}")
    step: dict[str, Any] = {
        "action": f"{domain}.{default.service}",
        "target": {"entity_id": entity_id},
    }
    if default.data:
        step["data"] = dict(default.data)
    return [step]


def action_issues(hass: HomeAssistant, config: KraftvaktConfig) -> list[Issue]:
    """Return the actions that cannot run for the entity of their item.

    A default action must exist for the domain of the entity, and a domain
    action must belong to it, with values the entity supports.
    """
    issues = []
    for section, item in config.items():
        entity_id = item.entity_id if isinstance(item, Appliance) else None
        for action_field in item.action_fields():
            action, field_name = action_field.action, action_field.field
            if action is None:
                continue
            if code := _unavailable_default(entity_id, action, action_field.kind):
                issues.append(Issue(code, section, item.id, field_name))
            if action.mode is ActionMode.DOMAIN and entity_id is not None:
                issues += [
                    Issue(code, section, item.id, _join(field_name, parameter))
                    for parameter, code in domain_action_issues(
                        action_field.kind,
                        entity_id,
                        action,
                        hass.states.get(entity_id),
                    )
                ]
    return [
        *issues,
        *(Issue("unsupported_entity_domain", "chargers", charger.id, "on_off_entity") for charger in config.chargers if not _has_on_off_actions(charger)),
        *(Issue("current_off_unsupported", "chargers", charger.id, "set_current") for charger in config.chargers if not _may_set_0_a(hass, charger)),
    ]


def _has_on_off_actions(charger: Charger) -> bool:
    entity_id = charger.controlled_entity
    return entity_id is None or not valid_entity_id(entity_id) or split_entity_id(entity_id)[0] in _ON_OFF_DOMAINS


def _may_set_0_a(hass: HomeAssistant, charger: Charger) -> bool:
    """Return whether a charger switched by its current may be stopped with 0 A, as far as the lowest value of its current entity tells.

    A custom action, or an entity without a known lowest value, is trusted.
    """
    if not charger.switched_by_current or charger.set_current is None:
        return True
    entity_id = charger.set_current.entity_id
    if charger.set_current.mode is not ActionMode.ENTITY or entity_id is None:
        return True
    state = hass.states.get(entity_id)
    lowest = None if state is None else state.attributes.get("min")
    return not isinstance(lowest, int | float) or lowest <= 0


def default_actions_by_field() -> dict[str, dict[str, dict[str, Any]]]:
    """Return the default action of each action field, by section."""
    return {
        section: {field_name: DEFAULT_ACTIONS[kind].to_dict() for field_name, kind in fields.items()}
        for section, fields in (("appliances", APPLIANCE_ACTION_KINDS), ("chargers", CHARGER_ACTION_KINDS))
    }


def domain_actions_by_field() -> dict[str, dict[str, dict[str, Any]]]:
    """Return the domain actions each action field of an appliance may be; a charger has no entity of its own for them."""
    return {"appliances": {field_name: domain_actions_for(kind) for field_name, kind in APPLIANCE_ACTION_KINDS.items()}}


def set_current_variables(charger: Charger, current: int) -> dict[str, int]:
    """Return the variables of the set-current action, with the current between the minimum and maximum, or 0 A to switch off a charger switched by its current."""
    switched_off = charger.switched_by_current and current == 0
    return {
        "current": 0 if switched_off else min(max(current, charger.min_current_a), charger.max_current_a),
        "min_current": charger.min_current_a,
        "max_current": charger.max_current_a,
    }


class ActionRunner:
    """Carries out the commands from the regulation engine, one at a time.

    A failed action, also one stopped by the action timeout, is logged and not
    retried, and the rest of the commands still run. Commands that wait for
    an earlier action are merged with newer ones, so a slow action is not
    followed by a burst of outdated commands.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        config: KraftvaktConfig,
        lock: asyncio.Lock | None = None,
        on_failure: Callable[[str, str], None] | None = None,
    ) -> None:
        """Create the runner for the appliances and chargers in the configuration.

        Runners that share `lock` run their commands one at a time, so a runner
        for a new configuration waits for the commands of the previous one.
        `on_failure` gets the action and the error of each failed action.
        """
        self._hass = hass
        self._on_failure = on_failure
        self._appliances = {appliance.id: appliance for appliance in config.appliances}
        self._chargers = {charger.id: charger for charger in config.chargers}
        self._lock = lock or asyncio.Lock()
        self._timeout_s = config.general.action_timeout_s
        self._scripts: dict[tuple[str, ActionKind], Script] = {}
        self._queued: list[Command] = []
        self._queued_done: asyncio.Future[None] | None = None

    @property
    def queued_commands(self) -> int:
        """Return how many commands wait for an action that runs."""
        return len(self._queued)

    def diagnostics(self) -> dict[str, Any]:
        """Return the commands that wait for an action that runs, and the actions made into scripts so far."""
        return {
            "action_timeout_s": self._timeout_s,
            "waiting_for_lock": self._queued_done is not None,
            "queued_commands": [command_dict(command) for command in self._queued],
            "scripts": [{"owner": owner, "kind": kind} for owner, kind in self._scripts],
        }

    async def async_execute(self, commands: Sequence[Command]) -> None:
        """Run the actions for the commands, in order, after any earlier ones."""
        self._queued = without_superseded([*self._queued, *commands]) if self._queued else list(commands)
        if self._queued_done is not None:
            await asyncio.shield(self._queued_done)
            return
        done = self._queued_done = asyncio.get_running_loop().create_future()
        try:
            async with self._lock:
                self._queued_done = None
                queued, self._queued = self._queued, []
                for command in queued:
                    await self._async_execute_command(command)
        finally:
            if self._queued_done is done:
                self._queued_done = None
            done.set_result(None)

    async def _async_execute_command(self, command: Command) -> None:
        match command:
            case TurnOnAppliance(appliance_id, variant_id):
                await self._async_run_appliance(appliance_id, variant_id, "turn_on", ActionKind.TURN_ON)
            case TurnOffAppliance(appliance_id, variant_id):
                await self._async_run_appliance(appliance_id, variant_id, "turn_off", ActionKind.TURN_OFF)
            case ActivateCharger(charger_id):
                charger = self._chargers[charger_id]
                await self._async_run(charger, charger.action(ActionKind.TURN_ON), ActionKind.TURN_ON)
            case DeactivateCharger(charger_id):
                charger = self._chargers[charger_id]
                await self._async_run(charger, charger.action(ActionKind.TURN_OFF), ActionKind.TURN_OFF)
            case SetChargingCurrent(charger_id, current):
                charger = self._chargers[charger_id]
                await self._async_run(
                    charger,
                    charger.action(ActionKind.SET_CURRENT),
                    ActionKind.SET_CURRENT,
                    set_current_variables(charger, current),
                )

    async def _async_run_appliance(self, appliance_id: str, variant_id: str | None, name: str, kind: ActionKind) -> None:
        appliance = self._appliances[appliance_id]
        variant = appliance.overriding_variant(variant_id, name)
        await self._async_run(
            appliance,
            appliance.action(variant_id, name),
            kind,
            owner=appliance.id if variant is None else variant.id,
        )

    async def _async_run(
        self,
        item: Appliance | Charger,
        action: ActionConfig | None,
        kind: ActionKind,
        variables: Mapping[str, Any] | None = None,
        owner: str | None = None,
    ) -> None:
        """`owner` is the variant that overrides the action, or else the item."""
        try:
            script = await self._async_script(item, action, kind, owner or item.id)
            async with asyncio.timeout(self._timeout_s):
                await script.async_run(
                    {
                        **item_variables(self._hass, item),
                        **(variables or {}),
                    },
                    Context(),
                )
        except TimeoutError:
            self._failed(kind, item, f"no answer within {self._timeout_s} s")
        except Exception as err:  # The regulation goes on regardless.
            self._failed(kind, item, str(err))

    def _failed(self, kind: ActionKind, item: Appliance | Charger, error: str) -> None:
        action = f"{kind} {_target(self._hass, item)}"
        _LOGGER.error("Could not %s: %s", action, error)
        if self._on_failure is not None:
            self._on_failure(action, error)

    async def _async_script(
        self,
        item: Appliance | Charger,
        action: ActionConfig | None,
        kind: ActionKind,
        owner: str,
    ) -> Script:
        if action is None:
            raise ValueError("the action is not configured")
        key = (owner, kind)
        if key in self._scripts:
            return self._scripts[key]
        entity_id = item.entity_id if isinstance(item, Appliance) else None
        if entity_id is not None and action.mode is ActionMode.DOMAIN and has_temperature_sources(action):
            # A temperature source is read each time the action runs, so its script is not kept.
            return await self._async_new_script(item, _action_steps(entity_id, resolved_domain_action(self._hass, entity_id, action), kind), kind)
        script = self._scripts[key] = await self._async_new_script(item, _action_steps(entity_id, action, kind), kind)
        return script

    async def _async_new_script(self, item: Appliance | Charger, steps: list[dict[str, Any]], kind: ActionKind) -> Script:
        sequence = await async_validate_actions_config(self._hass, cv.SCRIPT_SCHEMA(steps))
        return Script(
            self._hass,
            sequence,
            f"{kind} {_target(self._hass, item)}",
            DOMAIN,
            logger=_LOGGER,
            log_exceptions=False,
        )


def action_entities(hass: HomeAssistant, item: Appliance | Charger) -> Iterator[tuple[str, str]]:
    """Return each entity the actions of the item set, with its field: the entity of a default, entity or domain action, and those a custom action names outside templates."""
    entity_id = item.entity_id if isinstance(item, Appliance) else None
    for action_field in item.action_fields():
        action = action_field.action
        if action is None or action.is_missing:
            continue
        targets: Iterable[object]
        match action.mode:
            case ActionMode.CUSTOM:
                targets = Script(hass, cv.SCRIPT_SCHEMA(list(action.steps)), action_field.field, DOMAIN).referenced_entities
            case ActionMode.ENTITY:
                targets = {action.entity_id}
            case _:
                targets = {entity_id}
        # A target given as a template is in the referenced entities as the template.
        for target in sorted(target for target in targets if isinstance(target, str) and valid_entity_id(target)):
            yield action_field.field, target


def action_read_entities(hass: HomeAssistant, item: Appliance | Charger) -> Iterator[tuple[str, str]]:
    """Return each entity the actions of the item read, with its field: the source of a temperature, and those a template reads when rendered now."""
    variables = item_variables(hass, item)
    for action_field in item.action_fields():
        action = action_field.action
        if action is None or action.is_missing:
            continue
        sources = {value["value"] for value in action.data.values() if isinstance(value, Mapping) and isinstance(value.get("value"), str) and value["value"]}
        rendered = {entity_id for text in _template_strings([action.data, action.steps]) for entity_id in Template(text, hass).async_render_to_info(variables).entities}
        for entity_id in sorted(sources | rendered):
            yield action_field.field, entity_id


def _template_strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        if is_template_string(value):
            yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _template_strings(item)
    elif isinstance(value, Sequence):
        for item in value:
            yield from _template_strings(item)


def _join(field_name: str, parameter: str | None) -> str:
    return field_name if parameter is None else f"{field_name}.{parameter}"


def _action_steps(entity_id: str | None, action: ActionConfig, kind: ActionKind) -> list[dict[str, Any]]:
    """`entity_id` is the appliance's, which the default and domain actions are for."""
    match action.mode:
        case ActionMode.ENTITY if action.entity_id is not None:
            return default_action_steps(kind, action.entity_id)
        case ActionMode.ENTITY:
            raise ValueError("the entity of the action is not chosen")
        case ActionMode.DEFAULT | ActionMode.DOMAIN if entity_id is None:
            raise ValueError("the entity is not chosen")
        case ActionMode.DEFAULT if entity_id is not None:
            return default_action_steps(kind, entity_id)
        case ActionMode.DOMAIN if entity_id is not None:
            return domain_action_steps(kind, entity_id, action)
    return copy.deepcopy(list(action.steps))


def _target(hass: HomeAssistant, item: Appliance | Charger) -> str:
    """Return what the log and the diagnostics call the item: an appliance's entity, a charger's name."""
    if isinstance(item, Appliance) and item.entity_id is not None:
        return item.entity_id
    return item_name(hass, item)


def _unavailable_default(entity_id: str | None, action: ActionConfig, kind: ActionKind) -> str | None:
    match action.mode:
        case ActionMode.DEFAULT if entity_id is not None:
            code, target = "default_action_unavailable", entity_id
        case ActionMode.ENTITY if action.entity_id is not None:
            code, target = "unsupported_entity_domain", action.entity_id
        case _:
            return None
    domain = split_entity_id(target)[0] if "." in target else None
    return None if domain in DEFAULT_ACTIONS[kind].domains else code
