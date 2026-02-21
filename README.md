# Plant Monitor — Home Assistant Custom Integration

A sensor/event-log based plant care assistant for Home Assistant. No physical sensors required. All state is derived from logged user events, time, and weather data from HA.

## Features

- **Event-based tracking** — Log watering, pruning, fertilizing, and custom care events
- **Smart status sensors** — Automatically calculates ok / due_soon / overdue / dormant states
- **Weather-aware** — Adjusts watering intervals based on rainfall from HA weather entities
- **Season-aware** — Different care intervals per season with hemisphere support
- **Health score** — Composite 0–100 score weighted across all care types
- **Claude AI integration** — Generate plant care profiles and ask questions about your plants
- **Persistent storage** — Event logs and Claude responses survive restarts

## Installation

1. Copy the `custom_components/plant_monitor/` directory into your Home Assistant `custom_components/` folder:

   ```
   config/
   └── custom_components/
       └── plant_monitor/
           ├── __init__.py
           ├── manifest.json
           ├── config_flow.py
           ├── sensor.py
           ├── services.yaml
           ├── const.py
           ├── plant_manager.py
           ├── weather_helper.py
           ├── storage_manager.py
           ├── claude_client.py
           ├── strings.json
           └── plants/
               └── zaatar.json
   ```

2. Restart Home Assistant.

## API Key Setup

To use Claude AI features (plant profile generation and the Ask Claude service), add your Anthropic API key to `secrets.yaml`:

```yaml
# secrets.yaml
claude_api_key: sk-ant-api03-your-key-here
```

Alternatively, you can enter the API key directly during the config flow or in the integration options.

## Adding Plants

### Path A — Import Existing JSON

1. Go to **Settings > Devices & Services > Add Integration > Plant Monitor**
2. Select **Import existing plant JSON**
3. Enter the filename (e.g., `zaatar.json`) — the integration looks in the `plants/` directory by default
4. Set a display name and hemisphere
5. Confirm and the sensors will be created

### Path B — Generate via Claude AI

1. Go to **Settings > Devices & Services > Add Integration > Plant Monitor**
2. Select **Generate via Claude AI**
3. Enter:
   - Plant name (common or scientific, e.g., "Za'atar" or "Origanum syriacum")
   - Climate/location description (e.g., "Mediterranean coast, Israel")
   - Indoor/Outdoor
   - API key (if not in secrets.yaml)
4. Claude generates a complete care profile and saves it as a JSON file
5. Set a display name and hemisphere
6. Confirm

### Custom Plant JSON

You can also manually create plant JSON files. See `plants/zaatar.json` for the full schema. Place them in `custom_components/plant_monitor/plants/` and use Path A to import.

## Entities Created

For each plant (example label: "Zaatar Balcony"):

| Entity ID | Description |
|---|---|
| `sensor.zaatar_balcony_water_status` | ok / due_soon / overdue / dormant / unknown |
| `sensor.zaatar_balcony_prune_status` | ok / due_soon / overdue / dormant / unknown |
| `sensor.zaatar_balcony_fertilize_status` | ok / due_soon / overdue / dormant / unknown |
| `sensor.zaatar_balcony_days_since_watered` | Integer days since last watering |
| `sensor.zaatar_balcony_days_since_pruned` | Integer days since last pruning |
| `sensor.zaatar_balcony_next_water_date` | ISO date of next expected watering |
| `sensor.zaatar_balcony_health_score` | 0-100 composite health score |

### Extra Attributes on Status Sensors

- `adjusted_interval_days` — interval after weather/season modifiers
- `modifier_summary` — human-readable adjustment explanation
- `last_event_timestamp` — ISO timestamp of the most recent event
- `last_claude_response` — text of the most recent Claude answer

## Services

### Log Care Events

```yaml
service: plant_monitor.log_watered
data:
  entity_id: sensor.zaatar_balcony_water_status
  notes: "Used filtered water, soil was dry"
```

Same pattern for `log_pruned`, `log_fertilized`.

### Log Custom Event

```yaml
service: plant_monitor.log_custom_event
data:
  entity_id: sensor.zaatar_balcony_water_status
  event_type: repotted
  notes: "Moved to larger terracotta pot"
```

### Ask Claude

```yaml
service: plant_monitor.ask_claude
data:
  entity_id: sensor.zaatar_balcony_water_status
  question: "Why are the lower leaves turning yellow?"
```

The response appears as a persistent notification and is stored in the `last_claude_response` attribute.

### Regenerate Metadata

```yaml
service: plant_monitor.regenerate_metadata
data:
  entity_id: sensor.zaatar_balcony_water_status
```

Re-generates the plant JSON via Claude and reloads the integration.

## Options

Go to the integration's options to change:

- Display label
- Hemisphere
- Notification cooldown (1-168 hours)
- Claude API key
- Trigger metadata regeneration

## Lovelace Dashboard

Add this as a **Manual Card** (YAML mode) for a full plant dashboard. Replace `zaatar_balcony` with your plant's slug:

```yaml
type: vertical-stack
cards:
  # Header
  - type: markdown
    content: |
      # {{ state_attr('sensor.zaatar_balcony_health_score', 'friendly_name') }}
      **Health Score: {{ states('sensor.zaatar_balcony_health_score') }}/100**

  # Status badges
  - type: horizontal-stack
    cards:
      - type: entity
        entity: sensor.zaatar_balcony_water_status
        name: Water
        icon: mdi:water
      - type: entity
        entity: sensor.zaatar_balcony_prune_status
        name: Prune
        icon: mdi:content-cut
      - type: entity
        entity: sensor.zaatar_balcony_fertilize_status
        name: Fertilize
        icon: mdi:flower

  # Days since & next water
  - type: horizontal-stack
    cards:
      - type: entity
        entity: sensor.zaatar_balcony_days_since_watered
        name: Days Since Watered
        icon: mdi:calendar-clock
      - type: entity
        entity: sensor.zaatar_balcony_days_since_pruned
        name: Days Since Pruned
        icon: mdi:calendar-clock
      - type: entity
        entity: sensor.zaatar_balcony_next_water_date
        name: Next Water
        icon: mdi:calendar-arrow-right

  # Health score gauge
  - type: gauge
    entity: sensor.zaatar_balcony_health_score
    name: Plant Health
    min: 0
    max: 100
    severity:
      green: 75
      yellow: 40
      red: 0

  # Interval details
  - type: markdown
    content: |
      ### Care Details
      **Water interval:** {{ state_attr('sensor.zaatar_balcony_water_status', 'adjusted_interval_days') }} days
      *{{ state_attr('sensor.zaatar_balcony_water_status', 'modifier_summary') }}*

      **Prune interval:** {{ state_attr('sensor.zaatar_balcony_prune_status', 'adjusted_interval_days') }} days
      *{{ state_attr('sensor.zaatar_balcony_prune_status', 'modifier_summary') }}*

      **Fertilize interval:** {{ state_attr('sensor.zaatar_balcony_fertilize_status', 'adjusted_interval_days') }} days

  # Last Claude response
  - type: markdown
    content: |
      ### Last Claude Response
      {{ state_attr('sensor.zaatar_balcony_health_score', 'last_claude_response') or 'No responses yet. Use the Ask Claude service to get plant advice.' }}

  # Quick action buttons
  - type: horizontal-stack
    cards:
      - type: button
        name: Log Watered
        icon: mdi:water-plus
        tap_action:
          action: call-service
          service: plant_monitor.log_watered
          data:
            entity_id: sensor.zaatar_balcony_water_status
      - type: button
        name: Log Pruned
        icon: mdi:content-cut
        tap_action:
          action: call-service
          service: plant_monitor.log_pruned
          data:
            entity_id: sensor.zaatar_balcony_prune_status
      - type: button
        name: Log Fertilized
        icon: mdi:flower
        tap_action:
          action: call-service
          service: plant_monitor.log_fertilized
          data:
            entity_id: sensor.zaatar_balcony_fertilize_status

  # Ask Claude button
  - type: button
    name: Ask Claude About This Plant
    icon: mdi:robot
    tap_action:
      action: call-service
      service: plant_monitor.ask_claude
      data:
        entity_id: sensor.zaatar_balcony_water_status
        question: "How is my plant doing? Any seasonal tips?"
```

## Events

The integration fires these Home Assistant events:

- **`plant_monitor_status_changed`** — When any sensor changes state
  - Payload: `entity_id`, `sensor_type`, `old_state`, `new_state`, `plant_name`
- **`plant_monitor_claude_response`** — When Claude answers a question
  - Payload: `entity_id`, `question`, `response`, `plant_name`

Use these in automations to trigger notifications, TTS announcements, etc.