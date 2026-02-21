"""Storage manager for Plant Monitor integration."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    DEFAULT_MAX_EVENTS,
    DOMAIN,
    EVENT_CUSTOM,
    EVENT_FERTILIZED,
    EVENT_PRUNED,
    EVENT_WATERED,
    STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)


def _empty_data() -> dict[str, Any]:
    """Return a fresh empty data structure."""
    return {
        "events": [],
        "last_claude_response": None,
        "last_claude_error": None,
        "custom_overrides": {
            "watering_interval_days": None,
            "pruning_interval_days": None,
        },
        "notification_timestamps": {},
    }


class PlantStorageManager:
    """Manages persistent storage for a single plant config entry."""

    def __init__(self, hass: HomeAssistant, config_entry_id: str) -> None:
        """Initialize the storage manager."""
        self._hass = hass
        self._store = Store[dict[str, Any]](
            hass,
            STORAGE_VERSION,
            f"{DOMAIN}_{config_entry_id}",
        )
        self._data: dict[str, Any] = _empty_data()

    @property
    def data(self) -> dict[str, Any]:
        """Return the current data."""
        return self._data

    async def load(self) -> None:
        """Load data from storage."""
        stored = await self._store.async_load()
        if stored is not None:
            self._data = {**_empty_data(), **stored}
        else:
            self._data = _empty_data()
        _LOGGER.debug("Loaded plant storage: %d events", len(self._data["events"]))

    async def save(self) -> None:
        """Save data to storage."""
        await self._store.async_save(self._data)

    async def log_event(
        self,
        event_type: str,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """Log a care event and persist.

        Args:
            event_type: One of watered, pruned, fertilized, custom.
            notes: Optional user notes.

        Returns:
            The event dict that was logged.
        """
        event = {
            "timestamp": dt_util.utcnow().isoformat(),
            "type": event_type,
            "notes": notes or "",
        }
        self._data["events"].append(event)

        # Cap event log
        if len(self._data["events"]) > DEFAULT_MAX_EVENTS:
            self._data["events"] = self._data["events"][-DEFAULT_MAX_EVENTS:]

        await self.save()
        _LOGGER.debug("Logged %s event for plant", event_type)
        return event

    async def get_last_event(self, event_type: str) -> dict[str, Any] | None:
        """Get the most recent event of a given type.

        Args:
            event_type: The event type to search for.

        Returns:
            The event dict or None if no matching event found.
        """
        for event in reversed(self._data["events"]):
            if event["type"] == event_type:
                return event
        return None

    def get_last_event_timestamp(self, event_type: str) -> datetime | None:
        """Get the timestamp of the most recent event of a given type.

        Returns a timezone-aware datetime or None.
        """
        for event in reversed(self._data["events"]):
            if event["type"] == event_type:
                return dt_util.parse_datetime(event["timestamp"])
        return None

    def get_recent_events(self, count: int = 5) -> list[dict[str, Any]]:
        """Return the N most recent events."""
        return list(reversed(self._data["events"][-count:]))

    async def set_claude_response(self, response: str) -> None:
        """Store the last Claude response."""
        self._data["last_claude_response"] = response
        await self.save()

    async def set_claude_error(self, error: str) -> None:
        """Store the last Claude error."""
        self._data["last_claude_error"] = error
        await self.save()

    def get_claude_response(self) -> str | None:
        """Get the last stored Claude response."""
        return self._data.get("last_claude_response")

    def get_claude_error(self) -> str | None:
        """Get the last stored Claude error."""
        return self._data.get("last_claude_error")

    async def set_notification_timestamp(self, key: str) -> None:
        """Record that a notification was sent for the given key."""
        self._data.setdefault("notification_timestamps", {})[key] = (
            dt_util.utcnow().isoformat()
        )
        await self.save()

    def get_notification_timestamp(self, key: str) -> datetime | None:
        """Get the last notification timestamp for a key."""
        ts = self._data.get("notification_timestamps", {}).get(key)
        if ts:
            return dt_util.parse_datetime(ts)
        return None

    async def remove(self) -> None:
        """Remove the storage file."""
        await self._store.async_remove()
