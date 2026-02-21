"""Config flow for Plant Monitor integration."""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback

from .claude_client import PlantMonitorClaudeError, generate_plant_metadata
from .const import (
    CONF_CLAUDE_API_KEY,
    CONF_CLIMATE,
    CONF_DISPLAY_LABEL,
    CONF_HEMISPHERE,
    CONF_INDOOR_OUTDOOR,
    CONF_NOTIFICATION_COOLDOWN,
    CONF_PLANT_NAME,
    CONF_PLANT_PATH,
    CONF_SETUP_PATH,
    DEFAULT_NOTIFICATION_COOLDOWN,
    DOMAIN,
    HEMISPHERE_NORTHERN,
    HEMISPHERE_SOUTHERN,
    SCHEMA_VERSION,
    SETUP_PATH_GENERATE,
    SETUP_PATH_IMPORT,
)

_LOGGER = logging.getLogger(__name__)

PLANTS_DIR = os.path.join(os.path.dirname(__file__), "plants")

REQUIRED_SCHEMA_KEYS = {
    "schema_version",
    "plant_id",
    "common_name",
    "scientific_name",
    "care",
}

REQUIRED_CARE_KEYS = {"watering", "pruning", "fertilizing", "sunlight", "temperature"}


def _validate_plant_schema(data: dict[str, Any]) -> list[str]:
    """Validate a plant metadata dict against the expected schema.

    Returns a list of error messages. Empty list means valid.
    """
    errors = []

    for key in REQUIRED_SCHEMA_KEYS:
        if key not in data:
            errors.append(f"Missing required key: {key}")

    care = data.get("care", {})
    if isinstance(care, dict):
        for key in REQUIRED_CARE_KEYS:
            if key not in care:
                errors.append(f"Missing care key: {key}")

        # Validate interval_days structure
        for care_type in ("watering", "pruning", "fertilizing"):
            ct = care.get(care_type, {})
            if isinstance(ct, dict):
                intervals = ct.get("interval_days", {})
                if isinstance(intervals, dict):
                    for season in ("spring", "summer", "autumn", "winter"):
                        if season not in intervals:
                            errors.append(
                                f"Missing season '{season}' in {care_type}.interval_days"
                            )
    else:
        errors.append("'care' must be a dict")

    return errors


def _load_plant_json(file_path: str) -> tuple[dict[str, Any] | None, str | None]:
    """Load and validate a plant JSON file.

    Returns (data, error_message). On success error_message is None.
    """
    if not os.path.isfile(file_path):
        return None, f"File not found: {file_path}"

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as exc:
        return None, f"Invalid JSON: {exc}"

    validation_errors = _validate_plant_schema(data)
    if validation_errors:
        return None, "Schema validation failed: " + "; ".join(validation_errors)

    return data, None


class PlantMonitorConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Plant Monitor."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._plant_data: dict[str, Any] | None = None
        self._plant_path: str | None = None
        self._plant_name: str | None = None
        self._climate: str | None = None
        self._indoor_outdoor: str | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> PlantMonitorOptionsFlow:
        """Return the options flow handler."""
        return PlantMonitorOptionsFlow(config_entry)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step: choose setup path."""
        if user_input is not None:
            setup_path = user_input[CONF_SETUP_PATH]
            if setup_path == SETUP_PATH_IMPORT:
                return await self.async_step_import_json()
            return await self.async_step_generate_input()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SETUP_PATH, default=SETUP_PATH_IMPORT): vol.In(
                        {
                            SETUP_PATH_IMPORT: "Import existing plant JSON",
                            SETUP_PATH_GENERATE: "Generate via Claude AI",
                        }
                    ),
                }
            ),
        )

    async def async_step_import_json(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle importing an existing plant JSON."""
        errors: dict[str, str] = {}

        if user_input is not None:
            file_path = user_input[CONF_PLANT_PATH]

            # Allow relative paths within plants/ directory
            if not os.path.isabs(file_path):
                file_path = os.path.join(PLANTS_DIR, file_path)

            data, error = _load_plant_json(file_path)
            if error:
                errors["base"] = "invalid_json"
                _LOGGER.error("Plant JSON validation failed: %s", error)
            else:
                self._plant_data = data
                self._plant_path = file_path
                return await self.async_step_plant_details()

        # List available JSON files
        available = []
        if os.path.isdir(PLANTS_DIR):
            available = [
                f for f in os.listdir(PLANTS_DIR) if f.endswith(".json")
            ]

        description = ""
        if available:
            description = f"Available files in plants/: {', '.join(available)}"

        return self.async_show_form(
            step_id="import_json",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PLANT_PATH): str,
                }
            ),
            errors=errors,
            description_placeholders={"available_files": description},
        )

    async def async_step_generate_input(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle Claude generation: collect plant info."""
        errors: dict[str, str] = {}

        if user_input is not None:
            self._plant_name = user_input[CONF_PLANT_NAME]
            self._climate = user_input[CONF_CLIMATE]
            self._indoor_outdoor = user_input[CONF_INDOOR_OUTDOOR]

            api_key = user_input.get(CONF_CLAUDE_API_KEY, "")
            if not api_key:
                # Try to get from secrets
                api_key = self.hass.data.get("secrets", {}).get(
                    "claude_api_key", ""
                )

            if not api_key:
                errors["base"] = "no_api_key"
            else:
                # Store the key for later use
                self._api_key = api_key
                return await self.async_step_generate_loading()

        return self.async_show_form(
            step_id="generate_input",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PLANT_NAME): str,
                    vol.Required(CONF_CLIMATE): str,
                    vol.Required(CONF_INDOOR_OUTDOOR, default="outdoor"): vol.In(
                        {"indoor": "Indoor", "outdoor": "Outdoor"}
                    ),
                    vol.Optional(CONF_CLAUDE_API_KEY): str,
                }
            ),
            errors=errors,
        )

    async def async_step_generate_loading(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Generate plant metadata via Claude API."""
        errors: dict[str, str] = {}

        try:
            metadata = await generate_plant_metadata(
                api_key=self._api_key,
                plant_name=self._plant_name,
                climate=self._climate,
                indoor_outdoor=self._indoor_outdoor,
            )

            # Validate the generated metadata
            validation_errors = _validate_plant_schema(metadata)
            if validation_errors:
                _LOGGER.error(
                    "Claude generated invalid metadata: %s",
                    "; ".join(validation_errors),
                )
                errors["base"] = "claude_invalid_response"
                return self.async_show_form(
                    step_id="generate_input",
                    data_schema=vol.Schema(
                        {
                            vol.Required(
                                CONF_PLANT_NAME, default=self._plant_name
                            ): str,
                            vol.Required(CONF_CLIMATE, default=self._climate): str,
                            vol.Required(
                                CONF_INDOOR_OUTDOOR, default=self._indoor_outdoor
                            ): vol.In({"indoor": "Indoor", "outdoor": "Outdoor"}),
                            vol.Optional(CONF_CLAUDE_API_KEY): str,
                        }
                    ),
                    errors=errors,
                )

            # Write the metadata to a file
            plant_id = metadata.get("plant_id", self._plant_name.lower().replace(" ", "_"))
            file_path = os.path.join(PLANTS_DIR, f"{plant_id}.json")
            os.makedirs(PLANTS_DIR, exist_ok=True)

            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(metadata, f, indent=2, ensure_ascii=False)

            _LOGGER.info("Wrote generated plant metadata to %s", file_path)

            self._plant_data = metadata
            self._plant_path = file_path
            return await self.async_step_plant_details()

        except PlantMonitorClaudeError as exc:
            _LOGGER.error("Claude API error during metadata generation: %s", exc)
            errors["base"] = "claude_error"
            return self.async_show_form(
                step_id="generate_input",
                data_schema=vol.Schema(
                    {
                        vol.Required(
                            CONF_PLANT_NAME, default=self._plant_name
                        ): str,
                        vol.Required(CONF_CLIMATE, default=self._climate): str,
                        vol.Required(
                            CONF_INDOOR_OUTDOOR, default=self._indoor_outdoor
                        ): vol.In({"indoor": "Indoor", "outdoor": "Outdoor"}),
                        vol.Optional(CONF_CLAUDE_API_KEY): str,
                    }
                ),
                errors=errors,
                description_placeholders={"error_detail": str(exc)},
            )

    async def async_step_plant_details(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Collect display label and hemisphere."""
        if user_input is not None:
            self._display_label = user_input[CONF_DISPLAY_LABEL]
            self._hemisphere = user_input[CONF_HEMISPHERE]
            return await self.async_step_confirm()

        default_label = self._plant_data.get("common_name", "My Plant")

        return self.async_show_form(
            step_id="plant_details",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_DISPLAY_LABEL, default=default_label): str,
                    vol.Required(
                        CONF_HEMISPHERE, default=HEMISPHERE_NORTHERN
                    ): vol.In(
                        {
                            HEMISPHERE_NORTHERN: "Northern Hemisphere",
                            HEMISPHERE_SOUTHERN: "Southern Hemisphere",
                        }
                    ),
                }
            ),
        )

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show summary and create config entry."""
        if user_input is not None:
            return self.async_create_entry(
                title=self._display_label,
                data={
                    CONF_PLANT_PATH: self._plant_path,
                    CONF_DISPLAY_LABEL: self._display_label,
                    CONF_HEMISPHERE: self._hemisphere,
                    CONF_PLANT_NAME: self._plant_data.get("common_name", ""),
                    CONF_CLIMATE: self._climate or "",
                    CONF_INDOOR_OUTDOOR: self._indoor_outdoor or "",
                    CONF_CLAUDE_API_KEY: getattr(self, "_api_key", ""),
                },
                options={
                    CONF_NOTIFICATION_COOLDOWN: DEFAULT_NOTIFICATION_COOLDOWN,
                },
            )

        care = self._plant_data.get("care", {})
        watering_preview = care.get("watering", {}).get("interval_days", {})
        pruning_preview = care.get("pruning", {}).get("interval_days", {})
        schema_ver = self._plant_data.get("schema_version", "unknown")

        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders={
                "plant_name": self._plant_data.get("common_name", "Unknown"),
                "scientific_name": self._plant_data.get("scientific_name", "Unknown"),
                "watering_intervals": str(watering_preview),
                "pruning_intervals": str(pruning_preview),
                "schema_version": str(schema_ver),
                "label": self._display_label,
            },
        )


class PlantMonitorOptionsFlow(OptionsFlow):
    """Handle options for Plant Monitor."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        """Initialize the options flow."""
        self._config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle options flow."""
        if user_input is not None:
            # Check if user wants to regenerate metadata
            if user_input.get("regenerate_metadata", False):
                return await self.async_step_regenerate_confirm()

            return self.async_create_entry(
                data={
                    CONF_NOTIFICATION_COOLDOWN: user_input.get(
                        CONF_NOTIFICATION_COOLDOWN, DEFAULT_NOTIFICATION_COOLDOWN
                    ),
                    CONF_CLAUDE_API_KEY: user_input.get(CONF_CLAUDE_API_KEY, ""),
                    CONF_DISPLAY_LABEL: user_input.get(
                        CONF_DISPLAY_LABEL, self._config_entry.data.get(CONF_DISPLAY_LABEL, "")
                    ),
                    CONF_HEMISPHERE: user_input.get(
                        CONF_HEMISPHERE, self._config_entry.data.get(CONF_HEMISPHERE, HEMISPHERE_NORTHERN)
                    ),
                },
            )

        current_options = self._config_entry.options
        current_data = self._config_entry.data

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_DISPLAY_LABEL,
                        default=current_data.get(CONF_DISPLAY_LABEL, ""),
                    ): str,
                    vol.Optional(
                        CONF_HEMISPHERE,
                        default=current_data.get(CONF_HEMISPHERE, HEMISPHERE_NORTHERN),
                    ): vol.In(
                        {
                            HEMISPHERE_NORTHERN: "Northern Hemisphere",
                            HEMISPHERE_SOUTHERN: "Southern Hemisphere",
                        }
                    ),
                    vol.Optional(
                        CONF_NOTIFICATION_COOLDOWN,
                        default=current_options.get(
                            CONF_NOTIFICATION_COOLDOWN, DEFAULT_NOTIFICATION_COOLDOWN
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=1, max=168)),
                    vol.Optional(CONF_CLAUDE_API_KEY): str,
                    vol.Optional("regenerate_metadata", default=False): bool,
                }
            ),
        )

    async def async_step_regenerate_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm metadata regeneration."""
        errors: dict[str, str] = {}

        if user_input is not None:
            api_key = (
                self._config_entry.data.get(CONF_CLAUDE_API_KEY)
                or self._config_entry.options.get(CONF_CLAUDE_API_KEY)
                or self.hass.data.get("secrets", {}).get("claude_api_key", "")
            )

            if not api_key:
                errors["base"] = "no_api_key"
            else:
                try:
                    plant_name = self._config_entry.data.get(CONF_PLANT_NAME, "")
                    climate = self._config_entry.data.get(CONF_CLIMATE, "")
                    indoor_outdoor = self._config_entry.data.get(
                        CONF_INDOOR_OUTDOOR, "outdoor"
                    )

                    metadata = await generate_plant_metadata(
                        api_key=api_key,
                        plant_name=plant_name,
                        climate=climate,
                        indoor_outdoor=indoor_outdoor,
                    )

                    validation_errors = _validate_plant_schema(metadata)
                    if validation_errors:
                        errors["base"] = "claude_invalid_response"
                    else:
                        # Write updated metadata
                        plant_path = self._config_entry.data.get(CONF_PLANT_PATH)
                        if plant_path:
                            with open(plant_path, "w", encoding="utf-8") as f:
                                json.dump(metadata, f, indent=2, ensure_ascii=False)
                            _LOGGER.info("Regenerated plant metadata: %s", plant_path)

                        # Reload the config entry
                        await self.hass.config_entries.async_reload(
                            self._config_entry.entry_id
                        )
                        return self.async_create_entry(
                            data=self._config_entry.options
                        )

                except PlantMonitorClaudeError as exc:
                    _LOGGER.error("Claude API error during regeneration: %s", exc)
                    errors["base"] = "claude_error"

        return self.async_show_form(
            step_id="regenerate_confirm",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={
                "plant_name": self._config_entry.data.get(CONF_PLANT_NAME, "Unknown"),
            },
        )
