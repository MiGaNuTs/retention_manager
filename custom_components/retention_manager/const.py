"""Constantes de Retention Manager."""
from __future__ import annotations

DOMAIN = "retention_manager"
STORAGE_KEY = DOMAIN
STORAGE_VERSION = 1

PANEL_URL = "retention-manager"
STATIC_URL = "/retention_manager_static"

# Modes de retention par entite
MODE_1D = "1d"      # purge au-dela de 1 jour
MODE_ND = "nd"      # purge au-dela de N jours (N global)
MODE_KEEP = "keep"  # ne jamais purger
MODES = (MODE_1D, MODE_ND, MODE_KEEP)

DEFAULT_SETTINGS = {
    "n_days": 7,
    "run_time": "04:30",
    "default_mode": MODE_KEEP,   # regle des entites non classees
    "auto_purge": False,         # tant que False : jamais de purge automatique
}

PURGE_CHUNK = 200
NOTIFICATION_ID = "retention_manager_new_entities"
