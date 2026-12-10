# Retention Manager

A Home Assistant custom component that lets you choose **how long the recorder keeps each entity's states**, from a sidebar panel, and helps you clean up **long-term statistics (LTS)** you no longer need.

![Retention panel](docs/screenshot.png)

## Why

The recorder has a single global `purge_keep_days`. Retention Manager adds per-entity rules on top of it:

| Rule | Meaning |
|---|---|
| **1 day** | states older than 1 day are purged every night |
| **N days** | states older than N days are purged (N is a single global setting) |
| **Recorder max** | never purged by this component; follows the recorder's `purge_keep_days` |

## Features

- Sidebar panel **Retention** with one row per recorded entity and a radio button per rule
- Filters: search, domain, LTS / no LTS, rule, new entities, unclassified; bulk "set filtered results to…"
- Rows are **grouped by device** with an alternating background; default sort puts **not yet configured** entities first (configured ones sink to the end, so each triage session resumes where you left off); sort by device or `entity_id` also available
- Clear **LTS** badge on entities that have long-term statistics (`state_class`)
- Daily purge at a time you choose, **disabled by default** (a dry run is done instead)
- **Dry run**: counts the rows that would be deleted, with the heaviest entities
- New entities are detected on every run and reported in a persistent notification
- **LTS cleanup**: tick entities to delete their statistics, and generate the matching `recorder: exclude:` YAML so they do not come back
- **Orphaned statistics**: lists statistics of entities that no longer exist (renamed or removed) and deletes them (statistics and remaining states)
- Service `retention_manager.run` (`dry_run: true|false`) for automations

## Installation

### Via HACS

1. In HACS, go to **Integrations → Custom repositories**
2. Add this repository URL, category: **Integration**
3. Install **Retention Manager**
4. Restart Home Assistant

### Manual

1. Copy `custom_components/retention_manager/` into your HA `/config/custom_components/` directory
2. Restart Home Assistant

## Setup

1. Go to **Settings → Devices & Services → Add Integration → Retention Manager**
2. Set a long recorder retention in `configuration.yaml`, then restart:

   ```yaml
   recorder:
     purge_keep_days: 3650
   ```

   Without this, the recorder purges everything after its default 10 days and **Recorder max** keeps only 10 days. The panel warns you while it is below one year.
3. Open **Retention** in the sidebar, classify your entities, and save
4. Run a **Simulation**, then enable **Automatic purge** when the numbers look right

## Notes

- 1 day / N days only purge **states** (through `recorder.purge_entities`). Long-term statistics are kept unless you delete them explicitly (LTS column or orphans).
- A live entity that keeps its `state_class` **recreates** its statistics. Use the generated `recorder: exclude:` or remove its `state_class` to stop that.
- Only `domain.object` identifiers are accepted for deletion; external statistics (e.g. `opower:consumption`) are never touched.
- Only entities already recorded appear (those in `recorder: exclude:` are ignored).
- The panel is admin-only.

## Requirements

- Home Assistant 2024.7 or newer

## Development

```bash
pip install -r requirements_test.txt
pytest
```

The tests run against a real Home Assistant instance with an in-memory SQLite recorder.

## License

MIT
