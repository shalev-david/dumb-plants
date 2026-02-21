"""Weather helper for Plant Monitor integration.

Reads weather entity data from Home Assistant to adjust care intervals.
"""

from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


async def get_rain_reduction_factor(
    hass: HomeAssistant, rain_threshold_mm: int
) -> tuple[float, str]:
    """Calculate a watering interval reduction factor based on recent rainfall.

    Scans all weather.* entities in the HA state machine.
    Pulls precipitation from state attributes.
    Looks at forecast data for past 3 days if available,
    otherwise uses the current precipitation attribute.

    Args:
        hass: Home Assistant instance.
        rain_threshold_mm: The threshold in mm above which watering should be reduced.

    Returns:
        A tuple of (factor, summary) where factor is 0.0-0.5 (capped)
        and summary is a human-readable explanation.
    """
    weather_entities = [
        state
        for state in hass.states.async_all("weather")
    ]

    if not weather_entities:
        return (0.0, "No weather data available")

    total_rain_mm = 0.0
    source_entity = None

    for entity_state in weather_entities:
        attrs = entity_state.attributes

        # Try to get precipitation from forecast data
        forecast = attrs.get("forecast")
        if forecast and isinstance(forecast, list):
            rain_sum = 0.0
            count = 0
            for entry in forecast[:3]:  # Up to 3 days
                precip = entry.get("precipitation")
                if precip is not None:
                    try:
                        rain_sum += float(precip)
                        count += 1
                    except (ValueError, TypeError):
                        continue
            if count > 0:
                total_rain_mm = max(total_rain_mm, rain_sum)
                source_entity = entity_state.entity_id
                continue

        # Fall back to current precipitation attribute
        precip = attrs.get("precipitation")
        if precip is not None:
            try:
                current_rain = float(precip)
                if current_rain > total_rain_mm:
                    total_rain_mm = current_rain
                    source_entity = entity_state.entity_id
            except (ValueError, TypeError):
                continue

    if total_rain_mm <= 0:
        return (0.0, "No recent rainfall detected")

    # Calculate reduction: proportional to rain vs threshold, capped at 0.5
    if rain_threshold_mm <= 0:
        rain_threshold_mm = 1  # Avoid division by zero

    factor = min(0.5, total_rain_mm / rain_threshold_mm * 0.5)

    summary = (
        f"{total_rain_mm:.1f}mm rain in past 3 days "
        f"(threshold: {rain_threshold_mm}mm)"
    )
    if source_entity:
        summary += f" via {source_entity}"

    _LOGGER.debug(
        "Rain reduction factor: %.2f from %.1fmm rain (threshold %dmm)",
        factor,
        total_rain_mm,
        rain_threshold_mm,
    )

    return (factor, summary)


async def get_weather_summary(hass: HomeAssistant) -> str:
    """Return a short natural language weather summary for use in Claude prompts.

    Args:
        hass: Home Assistant instance.

    Returns:
        A brief weather summary string.
    """
    weather_entities = [
        state
        for state in hass.states.async_all("weather")
    ]

    if not weather_entities:
        return "No weather data available"

    # Use the first available weather entity
    entity = weather_entities[0]
    attrs = entity.attributes
    condition = entity.state

    parts = [f"Condition: {condition}"]

    temp = attrs.get("temperature")
    temp_unit = attrs.get("temperature_unit", "°C")
    if temp is not None:
        parts.append(f"Temperature: {temp}{temp_unit}")

    humidity = attrs.get("humidity")
    if humidity is not None:
        parts.append(f"Humidity: {humidity}%")

    wind_speed = attrs.get("wind_speed")
    wind_unit = attrs.get("wind_speed_unit", "km/h")
    if wind_speed is not None:
        parts.append(f"Wind: {wind_speed} {wind_unit}")

    precip = attrs.get("precipitation")
    precip_unit = attrs.get("precipitation_unit", "mm")
    if precip is not None:
        parts.append(f"Precipitation: {precip} {precip_unit}")

    return ", ".join(parts)
