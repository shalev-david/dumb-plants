"""Claude API client for Plant Monitor integration.

All Claude/Anthropic API interaction is encapsulated here.
No other module should call the Anthropic API directly.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
MODEL = "claude-opus-4-6"
MAX_TOKENS = 2000
REQUEST_TIMEOUT = 30

METADATA_GENERATION_PROMPT = """
You are a botanical expert and home gardening specialist. Your task is to generate a structured plant metadata JSON file for use in a Home Assistant plant monitoring integration.

## Output Requirements
- Return ONLY valid JSON, no markdown fences, no explanation, no preamble
- Follow the schema exactly
- All interval values must be evidence-based for the described climate
- If a care action is not applicable in a season, use null
- Be conservative with intervals (err toward more frequent care)

## Schema
{{
  "schema_version": "1.0",
  "plant_id": "<genus_species_lowercase_underscored>",
  "common_name": "<string>",
  "scientific_name": "<string>",
  "climate_zone": ["<one or more of: tropical, subtropical, mediterranean, temperate, arid, continental>"],
  "indoor": <boolean>,
  "care": {{
    "watering": {{
      "interval_days": {{ "spring": <int|null>, "summer": <int|null>, "autumn": <int|null>, "winter": <int|null> }},
      "tolerance_days": <int>,
      "rain_threshold_mm": <int>,
      "notes": "<string>"
    }},
    "pruning": {{
      "interval_days": {{ "spring": <int|null>, "summer": <int|null>, "autumn": <int|null>, "winter": <int|null> }},
      "best_time": "<morning|evening|any>",
      "notes": "<string>"
    }},
    "fertilizing": {{
      "interval_days": {{ "spring": <int|null>, "summer": <int|null>, "autumn": <int|null>, "winter": <int|null> }},
      "type": "<string>",
      "notes": "<string>"
    }},
    "sunlight": {{
      "hours_min": <int>,
      "hours_max": <int>,
      "type": "<full sun|partial shade|full shade>"
    }},
    "temperature": {{
      "min_c": <int>,
      "optimal_min_c": <int>,
      "optimal_max_c": <int>,
      "frost_hardy": <boolean>
    }}
  }},
  "harvest": {{
    "best_time": "<string>",
    "peak_season": ["<spring|summer|autumn|winter>"],
    "notes": "<string>"
  }},
  "uses": {{
    "culinary": ["<string>"],
    "medicinal": ["<string>"],
    "companion_planting": ["<string>"]
  }},
  "tips": ["<string - 3 to 6 practical tips>"],
  "notifications": {{
    "watering_warning_days_before": <int>,
    "pruning_reminder": <boolean>,
    "seasonal_tips": <boolean>
  }}
}}

Plant: {plant_name}
Climate/Location context: {climate}
Growing context: {indoor_outdoor}
"""

ASK_PLANT_PROMPT = """
You are a plant care expert assistant integrated into a smart home system.
The user is asking a question about one of their plants. Answer concisely and practically.

## Plant Profile
Name: {common_name} ({scientific_name})
Current season: {season}
Current weather summary: {weather_summary}

## Recent Care Events (last 5)
{event_log}

## Current Status
- Water status: {water_status} (last watered {days_since_watered} days ago)
- Prune status: {prune_status} (last pruned {days_since_pruned} days ago)
- Health score: {health_score}/100

## User Question
{question}
"""


class PlantMonitorClaudeError(Exception):
    """Error raised when a Claude API call fails."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        """Initialize the error."""
        super().__init__(message)
        self.status_code = status_code


def _masked_key(api_key: str) -> str:
    """Return the last 4 characters of the API key for logging."""
    if len(api_key) > 4:
        return f"...{api_key[-4:]}"
    return "****"


async def _call_claude(
    api_key: str,
    messages: list[dict[str, str]],
    system_prompt: str | None = None,
) -> str:
    """Make a request to the Claude API.

    Args:
        api_key: Anthropic API key.
        messages: List of message dicts with role and content.
        system_prompt: Optional system prompt.

    Returns:
        The text content of Claude's response.

    Raises:
        PlantMonitorClaudeError: On API failure or malformed response.
    """
    headers = {
        "x-api-key": api_key,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }

    payload: dict[str, Any] = {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "messages": messages,
    }
    if system_prompt:
        payload["system"] = system_prompt

    _LOGGER.debug(
        "Claude API request: model=%s, key=%s, messages=%d",
        MODEL,
        _masked_key(api_key),
        len(messages),
    )

    timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                ANTHROPIC_API_URL, headers=headers, json=payload
            ) as resp:
                body = await resp.text()

                if resp.status != 200:
                    _LOGGER.error(
                        "Claude API error: status=%d, key=%s, body=%s",
                        resp.status,
                        _masked_key(api_key),
                        body[:500],
                    )
                    raise PlantMonitorClaudeError(
                        f"Claude API returned HTTP {resp.status}: {body[:300]}",
                        status_code=resp.status,
                    )

                try:
                    data = json.loads(body)
                except json.JSONDecodeError as exc:
                    raise PlantMonitorClaudeError(
                        f"Failed to parse Claude API response as JSON: {exc}",
                        status_code=resp.status,
                    ) from exc

                content_blocks = data.get("content", [])
                if not content_blocks:
                    raise PlantMonitorClaudeError(
                        "Claude API returned empty content",
                        status_code=resp.status,
                    )

                text = content_blocks[0].get("text", "")
                _LOGGER.debug(
                    "Claude API response: key=%s, length=%d chars",
                    _masked_key(api_key),
                    len(text),
                )
                return text

    except aiohttp.ClientError as exc:
        raise PlantMonitorClaudeError(
            f"Network error calling Claude API: {exc}"
        ) from exc


async def generate_plant_metadata(
    api_key: str, plant_name: str, climate: str, indoor_outdoor: str
) -> dict[str, Any]:
    """Call Claude to generate a plant metadata dict.

    Args:
        api_key: Anthropic API key.
        plant_name: Common or scientific plant name.
        climate: Climate/location description.
        indoor_outdoor: 'indoor' or 'outdoor'.

    Returns:
        Parsed JSON dict matching the plant metadata schema.

    Raises:
        PlantMonitorClaudeError: On API failure or JSON parse failure.
    """
    prompt = METADATA_GENERATION_PROMPT.format(
        plant_name=plant_name,
        climate=climate,
        indoor_outdoor=indoor_outdoor,
    )

    text = await _call_claude(
        api_key=api_key,
        messages=[{"role": "user", "content": prompt}],
    )

    # Strip any markdown fencing Claude might add despite instructions
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.split("\n")
        # Remove first and last lines if they are fences
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines)

    try:
        metadata = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise PlantMonitorClaudeError(
            f"Claude returned invalid JSON for plant metadata: {exc}\n"
            f"Raw response (first 500 chars): {text[:500]}"
        ) from exc

    return metadata


async def ask_about_plant(
    api_key: str, context: dict[str, Any], question: str
) -> str:
    """Call Claude with plant context and a free-form question.

    Args:
        api_key: Anthropic API key.
        context: Dict with keys matching ASK_PLANT_PROMPT placeholders.
        question: The user's question.

    Returns:
        The response text from Claude.

    Raises:
        PlantMonitorClaudeError: On failure.
    """
    prompt = ASK_PLANT_PROMPT.format(
        common_name=context.get("common_name", "Unknown"),
        scientific_name=context.get("scientific_name", "Unknown"),
        season=context.get("season", "unknown"),
        weather_summary=context.get("weather_summary", "No weather data"),
        event_log=context.get("event_log", "No events logged"),
        water_status=context.get("water_status", "unknown"),
        days_since_watered=context.get("days_since_watered", "N/A"),
        prune_status=context.get("prune_status", "unknown"),
        days_since_pruned=context.get("days_since_pruned", "N/A"),
        health_score=context.get("health_score", "N/A"),
        question=question,
    )

    return await _call_claude(
        api_key=api_key,
        messages=[{"role": "user", "content": prompt}],
    )
