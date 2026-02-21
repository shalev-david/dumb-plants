"""Sensor platform for Plant Monitor integration."""

from __future__ import annotations

import json
import logging
import os
from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_ADJUSTED_INTERVAL,
    ATTR_LAST_CLAUDE_ERROR,
    ATTR_LAST_CLAUDE_RESPONSE,
    ATTR_LAST_EVENT_TIMESTAMP,
    ATTR_MODIFIER_SUMMARY,
    CARE_FERTILIZING,
    CARE_PRUNING,
    CARE_WATERING,
    CONF_DISPLAY_LABEL,
    CONF_HEMISPHERE,
    CONF_PLANT_PATH,
    DEFAULT_TOLERANCE_DAYS,
    DOMAIN,
    EVENT_FERTILIZED,
    EVENT_PRUNED,
    EVENT_STATUS_CHANGED,
    EVENT_WATERED,
    STATE_DORMANT,
    STATE_DUE_SOON,
    STATE_OK,
    STATE_OVERDUE,
    STATE_UNKNOWN,
)
from .plant_manager import (
    calculate_status,
    calculate_urgency,
    compute_health_score,
    get_current_season,
)
from .weather_helper import get_rain_reduction_factor

_LOGGER = logging.getLogger(__name__)

UPDATE_INTERVAL = timedelta(minutes=30)

CARE_TYPE_TO_EVENT = {
    CARE_WATERING: EVENT_WATERED,
    CARE_PRUNING: EVENT_PRUNED,
    CARE_FERTILIZING: EVENT_FERTILIZED,
}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Plant Monitor sensors from a config entry."""
    entry_data = hass.data[DOMAIN][config_entry.entry_id]
    plant_data = entry_data["plant_data"]
    storage = entry_data["storage"]
    label = config_entry.data[CONF_DISPLAY_LABEL]
    hemisphere = config_entry.data[CONF_HEMISPHERE]

    # Sanitize label for entity IDs
    slug = label.lower().replace(" ", "_").replace("-", "_")

    entities: list[PlantMonitorSensor] = []

    # Status sensors
    for care_type in (CARE_WATERING, CARE_PRUNING, CARE_FERTILIZING):
        entities.append(
            PlantCareStatusSensor(
                hass=hass,
                config_entry=config_entry,
                plant_data=plant_data,
                storage=storage,
                care_type=care_type,
                label=label,
                slug=slug,
                hemisphere=hemisphere,
            )
        )

    # Days-since sensors
    entities.append(
        PlantDaysSinceSensor(
            config_entry=config_entry,
            storage=storage,
            event_type=EVENT_WATERED,
            label=label,
            slug=slug,
            name_suffix="days_since_watered",
        )
    )
    entities.append(
        PlantDaysSinceSensor(
            config_entry=config_entry,
            storage=storage,
            event_type=EVENT_PRUNED,
            label=label,
            slug=slug,
            name_suffix="days_since_pruned",
        )
    )

    # Next water date sensor
    entities.append(
        PlantNextWaterDateSensor(
            hass=hass,
            config_entry=config_entry,
            plant_data=plant_data,
            storage=storage,
            label=label,
            slug=slug,
            hemisphere=hemisphere,
        )
    )

    # Health score sensor
    entities.append(
        PlantHealthScoreSensor(
            hass=hass,
            config_entry=config_entry,
            plant_data=plant_data,
            storage=storage,
            label=label,
            slug=slug,
            hemisphere=hemisphere,
        )
    )

    async_add_entities(entities, update_before_add=True)

    # Store entity references for service handlers
    entry_data["entities"] = {e.unique_id: e for e in entities}

    # Set up periodic updates
    @callback
    def _async_update_all(_now: Any = None) -> None:
        """Trigger update for all sensors."""
        for entity in entities:
            entity.async_schedule_update_ha_state(force_refresh=True)

    entry_data["update_unsub"] = async_track_time_interval(
        hass, _async_update_all, UPDATE_INTERVAL
    )


class PlantCareStatusSensor(SensorEntity):
    """Sensor for plant care status (watering/pruning/fertilizing)."""

    _attr_has_entity_name = False

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        plant_data: dict[str, Any],
        storage: Any,
        care_type: str,
        label: str,
        slug: str,
        hemisphere: str,
    ) -> None:
        """Initialize the care status sensor."""
        self._hass_ref = hass
        self._config_entry = config_entry
        self._plant_data = plant_data
        self._storage = storage
        self._care_type = care_type
        self._hemisphere = hemisphere
        self._label = label

        self._attr_unique_id = f"{config_entry.entry_id}_{care_type}_status"
        self._attr_name = f"{label} {care_type.replace('_', ' ').title()} Status"
        self.entity_id = f"sensor.{slug}_{care_type.replace('ing', '').rstrip('e')}_status"

        self._adjusted_interval: float = 0.0
        self._modifier_summary: str = ""
        self._last_event_ts: str | None = None
        self._previous_state: str | None = None

    @property
    def native_value(self) -> str:
        """Return the current status."""
        return self._attr_native_value if hasattr(self, "_attr_native_value") else STATE_UNKNOWN

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra state attributes."""
        return {
            ATTR_ADJUSTED_INTERVAL: round(self._adjusted_interval, 1),
            ATTR_MODIFIER_SUMMARY: self._modifier_summary,
            ATTR_LAST_EVENT_TIMESTAMP: self._last_event_ts,
            ATTR_LAST_CLAUDE_RESPONSE: self._storage.get_claude_response(),
        }

    @property
    def icon(self) -> str:
        """Return the icon based on care type and status."""
        icons = {
            CARE_WATERING: "mdi:water",
            CARE_PRUNING: "mdi:content-cut",
            CARE_FERTILIZING: "mdi:flower",
        }
        return icons.get(self._care_type, "mdi:leaf")

    async def async_update(self) -> None:
        """Update the sensor state."""
        season = get_current_season(self._hemisphere)
        care_config = self._plant_data.get("care", {}).get(self._care_type, {})
        intervals = care_config.get("interval_days", {})
        base_interval = intervals.get(season)
        tolerance = care_config.get("tolerance_days", DEFAULT_TOLERANCE_DAYS)

        # Get rain reduction for outdoor watering
        rain_factor = 0.0
        if self._care_type == CARE_WATERING and not self._plant_data.get("indoor", False):
            rain_threshold = care_config.get("rain_threshold_mm", 10)
            rain_factor, rain_summary = await get_rain_reduction_factor(
                self._hass_ref, rain_threshold
            )
        else:
            rain_summary = ""

        event_type = CARE_TYPE_TO_EVENT[self._care_type]
        last_event_dt = self._storage.get_last_event_timestamp(event_type)

        status, adjusted, modifier = calculate_status(
            last_event=last_event_dt,
            base_interval=base_interval,
            tolerance_days=tolerance,
            rain_reduction_factor=rain_factor,
        )

        if rain_summary and rain_factor > 0:
            modifier = f"{modifier}; {rain_summary}"

        self._adjusted_interval = adjusted
        self._modifier_summary = modifier
        self._last_event_ts = last_event_dt.isoformat() if last_event_dt else None

        old_state = self._previous_state
        self._attr_native_value = status

        # Fire status changed event if state changed
        if old_state is not None and old_state != status:
            self._hass_ref.bus.async_fire(
                EVENT_STATUS_CHANGED,
                {
                    "entity_id": self.entity_id,
                    "sensor_type": self._care_type,
                    "old_state": old_state,
                    "new_state": status,
                    "plant_name": self._label,
                },
            )

        self._previous_state = status


class PlantDaysSinceSensor(SensorEntity):
    """Sensor showing days since a care event."""

    _attr_has_entity_name = False
    _attr_native_unit_of_measurement = "days"

    def __init__(
        self,
        config_entry: ConfigEntry,
        storage: Any,
        event_type: str,
        label: str,
        slug: str,
        name_suffix: str,
    ) -> None:
        """Initialize the days-since sensor."""
        self._config_entry = config_entry
        self._storage = storage
        self._event_type = event_type

        self._attr_unique_id = f"{config_entry.entry_id}_{name_suffix}"
        self._attr_name = f"{label} {name_suffix.replace('_', ' ').title()}"
        self.entity_id = f"sensor.{slug}_{name_suffix}"

    @property
    def icon(self) -> str:
        """Return sensor icon."""
        return "mdi:calendar-clock"

    async def async_update(self) -> None:
        """Update days since last event."""
        last_event_dt = self._storage.get_last_event_timestamp(self._event_type)
        if last_event_dt is None:
            self._attr_native_value = None
        else:
            now = dt_util.utcnow()
            self._attr_native_value = (now - last_event_dt).days


class PlantNextWaterDateSensor(SensorEntity):
    """Sensor showing the next expected watering date."""

    _attr_has_entity_name = False

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        plant_data: dict[str, Any],
        storage: Any,
        label: str,
        slug: str,
        hemisphere: str,
    ) -> None:
        """Initialize the next water date sensor."""
        self._hass_ref = hass
        self._config_entry = config_entry
        self._plant_data = plant_data
        self._storage = storage
        self._hemisphere = hemisphere

        self._attr_unique_id = f"{config_entry.entry_id}_next_water_date"
        self._attr_name = f"{label} Next Water Date"
        self.entity_id = f"sensor.{slug}_next_water_date"

    @property
    def icon(self) -> str:
        """Return sensor icon."""
        return "mdi:calendar-arrow-right"

    async def async_update(self) -> None:
        """Calculate the next watering date."""
        season = get_current_season(self._hemisphere)
        care_config = self._plant_data.get("care", {}).get(CARE_WATERING, {})
        intervals = care_config.get("interval_days", {})
        base_interval = intervals.get(season)

        if base_interval is None:
            self._attr_native_value = "dormant"
            return

        rain_factor = 0.0
        if not self._plant_data.get("indoor", False):
            rain_threshold = care_config.get("rain_threshold_mm", 10)
            rain_factor, _ = await get_rain_reduction_factor(
                self._hass_ref, rain_threshold
            )

        adjusted = max(1.0, base_interval * (1.0 - rain_factor))
        last_event_dt = self._storage.get_last_event_timestamp(EVENT_WATERED)

        if last_event_dt is None:
            self._attr_native_value = "unknown"
            return

        next_date = last_event_dt + timedelta(days=adjusted)
        self._attr_native_value = dt_util.as_local(next_date).date().isoformat()


class PlantHealthScoreSensor(SensorEntity):
    """Sensor showing overall plant health score 0-100."""

    _attr_has_entity_name = False

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        plant_data: dict[str, Any],
        storage: Any,
        label: str,
        slug: str,
        hemisphere: str,
    ) -> None:
        """Initialize the health score sensor."""
        self._hass_ref = hass
        self._config_entry = config_entry
        self._plant_data = plant_data
        self._storage = storage
        self._hemisphere = hemisphere

        self._attr_unique_id = f"{config_entry.entry_id}_health_score"
        self._attr_name = f"{label} Health Score"
        self.entity_id = f"sensor.{slug}_health_score"

    @property
    def icon(self) -> str:
        """Return sensor icon based on health."""
        val = self._attr_native_value
        if val is not None and isinstance(val, int):
            if val >= 75:
                return "mdi:heart"
            if val >= 40:
                return "mdi:heart-half-full"
            return "mdi:heart-broken"
        return "mdi:heart-pulse"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return Claude attributes on health sensor too."""
        return {
            ATTR_LAST_CLAUDE_RESPONSE: self._storage.get_claude_response(),
            ATTR_LAST_CLAUDE_ERROR: self._storage.get_claude_error(),
        }

    async def async_update(self) -> None:
        """Compute health score from all care urgencies."""
        season = get_current_season(self._hemisphere)
        care = self._plant_data.get("care", {})
        is_indoor = self._plant_data.get("indoor", False)

        urgencies = {}
        for care_type, event_type in CARE_TYPE_TO_EVENT.items():
            care_config = care.get(care_type, {})
            intervals = care_config.get("interval_days", {})
            base_interval = intervals.get(season)

            rain_factor = 0.0
            if care_type == CARE_WATERING and not is_indoor:
                rain_threshold = care_config.get("rain_threshold_mm", 10)
                rain_factor, _ = await get_rain_reduction_factor(
                    self._hass_ref, rain_threshold
                )

            last_event_dt = self._storage.get_last_event_timestamp(event_type)
            urgencies[care_type] = calculate_urgency(
                last_event_dt, base_interval, rain_factor
            )

        score = compute_health_score(
            water_urgency=urgencies.get(CARE_WATERING, 0.0),
            prune_urgency=urgencies.get(CARE_PRUNING, 0.0),
            fertilize_urgency=urgencies.get(CARE_FERTILIZING, 0.0),
        )
        self._attr_native_value = score
