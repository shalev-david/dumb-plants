"""Plant Monitor integration for Home Assistant.

A sensor/event-log based plant care assistant. All state is derived
from logged user events, time, and weather data from HA.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import timedelta
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .claude_client import (
    PlantMonitorClaudeError,
    ask_about_plant,
    generate_plant_metadata,
)
from .config_flow import _load_plant_json, _validate_plant_schema
from .const import (
    ATTR_LAST_CLAUDE_ERROR,
    ATTR_LAST_CLAUDE_RESPONSE,
    CONF_CLAUDE_API_KEY,
    CONF_CLIMATE,
    CONF_DISPLAY_LABEL,
    CONF_HEMISPHERE,
    CONF_INDOOR_OUTDOOR,
    CONF_NOTIFICATION_COOLDOWN,
    CONF_PLANT_NAME,
    CONF_PLANT_PATH,
    DEFAULT_NOTIFICATION_COOLDOWN,
    DOMAIN,
    EVENT_CLAUDE_RESPONSE,
    EVENT_CUSTOM,
    EVENT_FERTILIZED,
    EVENT_PRUNED,
    EVENT_WATERED,
    STATE_OVERDUE,
)
from .plant_manager import get_current_season
from .storage_manager import PlantStorageManager
from .weather_helper import get_weather_summary

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR]

SERVICE_LOG_WATERED = "log_watered"
SERVICE_LOG_PRUNED = "log_pruned"
SERVICE_LOG_FERTILIZED = "log_fertilized"
SERVICE_LOG_CUSTOM_EVENT = "log_custom_event"
SERVICE_ASK_CLAUDE = "ask_claude"
SERVICE_REGENERATE_METADATA = "regenerate_metadata"

SERVICE_LOG_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_id,
        vol.Optional("notes", default=""): cv.string,
    }
)

SERVICE_LOG_CUSTOM_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_id,
        vol.Required("event_type"): cv.string,
        vol.Optional("notes", default=""): cv.string,
    }
)

SERVICE_ASK_CLAUDE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_id,
        vol.Required("question"): cv.string,
    }
)

SERVICE_REGENERATE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_id,
    }
)


def _find_entry_for_entity(
    hass: HomeAssistant, entity_id: str
) -> tuple[str | None, dict[str, Any] | None]:
    """Find the config entry ID and data dict for a given entity_id.

    Returns (entry_id, entry_data) or (None, None) if not found.
    """
    domain_data = hass.data.get(DOMAIN, {})
    for entry_id, entry_data in domain_data.items():
        entities = entry_data.get("entities", {})
        for uid, entity in entities.items():
            if entity.entity_id == entity_id:
                return entry_id, entry_data
    return None, None


def _get_api_key(hass: HomeAssistant, entry_data: dict[str, Any]) -> str:
    """Resolve the Claude API key from config entry or secrets."""
    config_entry = entry_data.get("config_entry")
    if config_entry:
        key = config_entry.data.get(CONF_CLAUDE_API_KEY, "")
        if key:
            return key
        key = config_entry.options.get(CONF_CLAUDE_API_KEY, "")
        if key:
            return key

    return hass.data.get("secrets", {}).get("claude_api_key", "")


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Plant Monitor from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    plant_path = entry.data[CONF_PLANT_PATH]

    # Load and validate plant metadata
    plant_data, error = _load_plant_json(plant_path)
    if error:
        _LOGGER.error(
            "Failed to load plant metadata for %s: %s. Skipping this plant.",
            entry.data.get(CONF_DISPLAY_LABEL, entry.entry_id),
            error,
        )
        return False

    # Initialize storage
    storage = PlantStorageManager(hass, entry.entry_id)
    await storage.load()

    hass.data[DOMAIN][entry.entry_id] = {
        "plant_data": plant_data,
        "storage": storage,
        "config_entry": entry,
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Register services (only once, on first entry)
    if not hass.services.has_service(DOMAIN, SERVICE_LOG_WATERED):
        _register_services(hass)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Plant Monitor config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if unload_ok:
        entry_data = hass.data[DOMAIN].pop(entry.entry_id, {})

        # Cancel periodic update
        unsub = entry_data.get("update_unsub")
        if unsub:
            unsub()

    return unload_ok


def _register_services(hass: HomeAssistant) -> None:
    """Register all plant_monitor services."""

    async def handle_log_watered(call: ServiceCall) -> None:
        """Handle the log_watered service call."""
        await _handle_log_event(hass, call, EVENT_WATERED)

    async def handle_log_pruned(call: ServiceCall) -> None:
        """Handle the log_pruned service call."""
        await _handle_log_event(hass, call, EVENT_PRUNED)

    async def handle_log_fertilized(call: ServiceCall) -> None:
        """Handle the log_fertilized service call."""
        await _handle_log_event(hass, call, EVENT_FERTILIZED)

    async def handle_log_custom(call: ServiceCall) -> None:
        """Handle the log_custom_event service call."""
        entity_id = call.data[ATTR_ENTITY_ID]
        entry_id, entry_data = _find_entry_for_entity(hass, entity_id)
        if entry_data is None:
            _LOGGER.error("No plant found for entity %s", entity_id)
            return

        storage: PlantStorageManager = entry_data["storage"]
        event_type = call.data["event_type"]
        notes = call.data.get("notes", "")
        await storage.log_event(event_type, notes)

        # Trigger sensor updates
        _trigger_entity_updates(entry_data)

    async def handle_ask_claude(call: ServiceCall) -> None:
        """Handle the ask_claude service call."""
        entity_id = call.data[ATTR_ENTITY_ID]
        question = call.data["question"]

        entry_id, entry_data = _find_entry_for_entity(hass, entity_id)
        if entry_data is None:
            _LOGGER.error("No plant found for entity %s", entity_id)
            return

        api_key = _get_api_key(hass, entry_data)
        if not api_key:
            _LOGGER.error("No Claude API key configured")
            return

        plant_data = entry_data["plant_data"]
        storage: PlantStorageManager = entry_data["storage"]
        config_entry = entry_data["config_entry"]
        hemisphere = config_entry.data.get(CONF_HEMISPHERE, "northern")

        # Build context
        season = get_current_season(hemisphere)
        weather_summary = await get_weather_summary(hass)

        recent_events = storage.get_recent_events(5)
        event_log = "\n".join(
            f"- {e['timestamp']}: {e['type']} - {e.get('notes', '')}"
            for e in recent_events
        ) or "No events logged"

        water_ts = storage.get_last_event_timestamp(EVENT_WATERED)
        prune_ts = storage.get_last_event_timestamp(EVENT_PRUNED)

        now = dt_util.utcnow()
        days_since_watered = (
            (now - water_ts).days if water_ts else "N/A"
        )
        days_since_pruned = (
            (now - prune_ts).days if prune_ts else "N/A"
        )

        # Get current status from entities
        entities = entry_data.get("entities", {})
        water_status = "unknown"
        prune_status = "unknown"
        health_score = "N/A"

        for uid, entity in entities.items():
            if hasattr(entity, "_care_type"):
                if entity._care_type == "watering":
                    water_status = entity.native_value or "unknown"
                elif entity._care_type == "pruning":
                    prune_status = entity.native_value or "unknown"
            if hasattr(entity, "_attr_unique_id") and "health_score" in entity._attr_unique_id:
                health_score = entity.native_value or "N/A"

        context = {
            "common_name": plant_data.get("common_name", "Unknown"),
            "scientific_name": plant_data.get("scientific_name", "Unknown"),
            "season": season,
            "weather_summary": weather_summary,
            "event_log": event_log,
            "water_status": water_status,
            "days_since_watered": days_since_watered,
            "prune_status": prune_status,
            "days_since_pruned": days_since_pruned,
            "health_score": health_score,
        }

        try:
            response = await ask_about_plant(api_key, context, question)

            await storage.set_claude_response(response)

            # Fire event
            hass.bus.async_fire(
                EVENT_CLAUDE_RESPONSE,
                {
                    "entity_id": entity_id,
                    "question": question,
                    "response": response,
                    "plant_name": plant_data.get("common_name", "Unknown"),
                },
            )

            # Create persistent notification
            await hass.services.async_call(
                "persistent_notification",
                "create",
                {
                    "title": f"Plant Monitor - {plant_data.get('common_name', 'Plant')}",
                    "message": f"**Q:** {question}\n\n**A:** {response}",
                    "notification_id": f"plant_monitor_claude_{entry_id}",
                },
            )

            _trigger_entity_updates(entry_data)

        except PlantMonitorClaudeError as exc:
            _LOGGER.error("Claude API error for ask_claude: %s", exc)
            await storage.set_claude_error(str(exc))
            _trigger_entity_updates(entry_data)

    async def handle_regenerate_metadata(call: ServiceCall) -> None:
        """Handle the regenerate_metadata service call."""
        entity_id = call.data[ATTR_ENTITY_ID]

        entry_id, entry_data = _find_entry_for_entity(hass, entity_id)
        if entry_data is None:
            _LOGGER.error("No plant found for entity %s", entity_id)
            return

        api_key = _get_api_key(hass, entry_data)
        if not api_key:
            _LOGGER.error("No Claude API key configured for regeneration")
            return

        config_entry = entry_data["config_entry"]
        plant_name = config_entry.data.get(CONF_PLANT_NAME, "")
        climate = config_entry.data.get(CONF_CLIMATE, "")
        indoor_outdoor = config_entry.data.get(CONF_INDOOR_OUTDOOR, "outdoor")

        try:
            metadata = await generate_plant_metadata(
                api_key=api_key,
                plant_name=plant_name,
                climate=climate,
                indoor_outdoor=indoor_outdoor,
            )

            validation_errors = _validate_plant_schema(metadata)
            if validation_errors:
                _LOGGER.error(
                    "Regenerated metadata failed validation: %s",
                    "; ".join(validation_errors),
                )
                return

            plant_path = config_entry.data.get(CONF_PLANT_PATH)
            if plant_path:
                with open(plant_path, "w", encoding="utf-8") as f:
                    json.dump(metadata, f, indent=2, ensure_ascii=False)
                _LOGGER.info("Regenerated plant metadata: %s", plant_path)

            # Reload the config entry
            await hass.config_entries.async_reload(config_entry.entry_id)

        except PlantMonitorClaudeError as exc:
            _LOGGER.error("Claude API error during regeneration: %s", exc)
            storage: PlantStorageManager = entry_data["storage"]
            await storage.set_claude_error(str(exc))

    hass.services.async_register(
        DOMAIN, SERVICE_LOG_WATERED, handle_log_watered, schema=SERVICE_LOG_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_LOG_PRUNED, handle_log_pruned, schema=SERVICE_LOG_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LOG_FERTILIZED,
        handle_log_fertilized,
        schema=SERVICE_LOG_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LOG_CUSTOM_EVENT,
        handle_log_custom,
        schema=SERVICE_LOG_CUSTOM_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_ASK_CLAUDE, handle_ask_claude, schema=SERVICE_ASK_CLAUDE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_REGENERATE_METADATA,
        handle_regenerate_metadata,
        schema=SERVICE_REGENERATE_SCHEMA,
    )


async def _handle_log_event(
    hass: HomeAssistant, call: ServiceCall, event_type: str
) -> None:
    """Handle a care event log service call."""
    entity_id = call.data[ATTR_ENTITY_ID]
    notes = call.data.get("notes", "")

    entry_id, entry_data = _find_entry_for_entity(hass, entity_id)
    if entry_data is None:
        _LOGGER.error("No plant found for entity %s", entity_id)
        return

    storage: PlantStorageManager = entry_data["storage"]
    await storage.log_event(event_type, notes)
    _LOGGER.info("Logged %s event for %s", event_type, entity_id)

    # Trigger sensor updates
    _trigger_entity_updates(entry_data)


def _trigger_entity_updates(entry_data: dict[str, Any]) -> None:
    """Trigger update for all entities of a plant."""
    entities = entry_data.get("entities", {})
    for uid, entity in entities.items():
        entity.async_schedule_update_ha_state(force_refresh=True)
