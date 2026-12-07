"""Logique de Retention Manager : regles, purge, detection des nouvelles entites."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
import re
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
import homeassistant.util.dt as dt_util

from .const import (
    DEFAULT_SETTINGS,
    DOMAIN,
    MODE_1D,
    MODE_KEEP,
    MODE_ND,
    MODES,
    NOTIFICATION_ID,
    PANEL_URL,
    PURGE_CHUNK,
    STORAGE_KEY,
    STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)
_ENTITY_ID = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")


def _chunks(seq: list[str], size: int):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


class RetentionManager:
    """Gere les regles de retention par entite."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.settings: dict[str, Any] = dict(DEFAULT_SETTINGS)
        self.rules: dict[str, str] = {}
        self.known: set[str] = set()
        self.last_run: dict[str, Any] | None = None
        self._unsub = None

    # ------------------------------------------------------------------ stockage
    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.settings = {**DEFAULT_SETTINGS, **data.get("settings", {})}
        self.rules = {k: v for k, v in data.get("rules", {}).items() if v in MODES}
        self.known = set(data.get("known", []))
        self.last_run = data.get("last_run")

    async def async_save(self) -> None:
        await self._store.async_save(
            {
                "settings": self.settings,
                "rules": self.rules,
                "known": sorted(self.known),
                "last_run": self.last_run,
            }
        )

    # ------------------------------------------------------------------ planification
    @callback
    def schedule(self) -> None:
        """(Re)programme le declenchement quotidien."""
        if self._unsub:
            self._unsub()
            self._unsub = None
        try:
            hh, mm = (int(x) for x in str(self.settings["run_time"]).split(":")[:2])
        except ValueError:
            hh, mm = 4, 30

        async def _daily(_now: datetime) -> None:
            await self.async_run(dry_run=not self.settings["auto_purge"], notify=True)

        self._unsub = async_track_time_change(self.hass, _daily, hour=hh, minute=mm, second=0)

    @callback
    def unschedule(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None

    # ------------------------------------------------------------------ entites
    def _recorded(self):
        """Fonction qui dit si une entite est enregistree par le recorder."""
        try:
            from homeassistant.components.recorder import get_instance

            return get_instance(self.hass).entity_filter or (lambda _e: True)
        except Exception:  # noqa: BLE001
            return lambda _e: True

    def _recorder_keep_days(self) -> int | None:
        try:
            from homeassistant.components.recorder import get_instance

            return get_instance(self.hass).keep_days
        except Exception:  # noqa: BLE001
            return None

    def current_entities(self) -> list[dict[str, Any]]:
        recorded = self._recorded()
        reg = er.async_get(self.hass)
        devreg = dr.async_get(self.hass)
        out = []
        for state in self.hass.states.async_all():
            eid = state.entity_id
            if not recorded(eid):
                continue
            entry = reg.async_get(eid)
            attrs = state.attributes
            device = devreg.async_get(entry.device_id) if entry and entry.device_id else None
            out.append(
                {
                    "device_id": device.id if device else None,
                    "device": (device.name_by_user or device.name) if device else None,
                    "entity_id": eid,
                    "name": attrs.get("friendly_name") or (entry.original_name if entry else None) or eid,
                    "domain": state.domain,
                    "unit": attrs.get("unit_of_measurement"),
                    "state_class": attrs.get("state_class"),
                    "device_class": attrs.get("device_class"),
                    "state": state.state,
                    "mode": self.rules.get(eid),
                    "is_new": eid not in self.known,
                }
            )
        out.sort(key=lambda e: e["entity_id"])
        return out

    def effective_mode(self, entity_id: str) -> str:
        return self.rules.get(entity_id) or self.settings["default_mode"]

    async def async_payload(self) -> dict[str, Any]:
        return {
            "settings": self.settings,
            "entities": self.current_entities(),
            "orphans": await self.async_orphans(),
            "last_run": self.last_run,
            "recorder_keep_days": self._recorder_keep_days(),
        }

    # ------------------------------------------------------------------ statistiques
    async def async_orphans(self) -> list[dict[str, Any]]:
        """Statistiques dont l'entite n'existe plus (ni etat, ni registre)."""
        try:
            from homeassistant.components.recorder.statistics import async_list_statistic_ids

            stats = await async_list_statistic_ids(self.hass)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Liste des statistiques impossible (%s)", err)
            return []
        reg = er.async_get(self.hass)
        out = []
        for st in stats:
            sid = st["statistic_id"]
            if st.get("source") != "recorder" or not _ENTITY_ID.match(sid):
                continue
            if self.hass.states.get(sid) is not None:
                continue
            out.append(
                {
                    "statistic_id": sid,
                    "unit": st.get("display_unit_of_measurement") or st.get("statistics_unit_of_measurement"),
                    "has_mean": bool(st.get("has_mean")),
                    "has_sum": bool(st.get("has_sum")),
                    "in_registry": reg.async_get(sid) is not None,
                }
            )
        out.sort(key=lambda o: o["statistic_id"])
        return out

    async def async_delete_stats(self, statistic_ids: list[str], purge_states: bool = False) -> dict[str, Any]:
        """Supprime les statistiques LTS (et eventuellement les etats) des entites donnees."""
        from homeassistant.components.recorder import get_instance

        ids = sorted({i for i in statistic_ids if _ENTITY_ID.match(i)})
        if not ids:
            return {"deleted": 0, "states_purged": False}
        done = asyncio.Event()
        get_instance(self.hass).async_clear_statistics(
            ids, on_done=lambda: self.hass.loop.call_soon_threadsafe(done.set)
        )
        try:
            await asyncio.wait_for(done.wait(), timeout=120)
        except asyncio.TimeoutError:
            _LOGGER.warning("Suppression des statistiques : delai depasse (en cours cote recorder)")
        if purge_states:
            for chunk in _chunks(ids, PURGE_CHUNK):
                await self.hass.services.async_call(
                    "recorder", "purge_entities", {"entity_id": chunk, "keep_days": 0}, blocking=True
                )
        for sid in ids:
            self.rules.pop(sid, None)
        await self.async_save()
        return {"deleted": len(ids), "states_purged": purge_states}

    # ------------------------------------------------------------------ reglages
    async def async_update(
        self,
        rules: dict[str, str | None] | None = None,
        settings: dict[str, Any] | None = None,
        ack_new: bool = False,
    ) -> None:
        for eid, mode in (rules or {}).items():
            if mode is None:
                self.rules.pop(eid, None)
            elif mode in MODES:
                self.rules[eid] = mode
        if settings:
            for key in DEFAULT_SETTINGS:
                if key in settings:
                    self.settings[key] = settings[key]
            self.settings["n_days"] = max(1, int(self.settings["n_days"]))
            if self.settings["default_mode"] not in MODES:
                self.settings["default_mode"] = MODE_KEEP
        if ack_new:
            self.known |= {e["entity_id"] for e in self.current_entities()}
            persistent_notification.async_dismiss(self.hass, NOTIFICATION_ID)
        await self.async_save()
        self.schedule()

    # ------------------------------------------------------------------ purge
    def _plan(self) -> dict[int, list[str]]:
        """Retourne {keep_days: [entity_id]} pour les entites a purger."""
        n = int(self.settings["n_days"])
        plan: dict[int, list[str]] = {}
        for ent in self.current_entities():
            mode = self.effective_mode(ent["entity_id"])
            if mode == MODE_1D:
                plan.setdefault(1, []).append(ent["entity_id"])
            elif mode == MODE_ND:
                plan.setdefault(n, []).append(ent["entity_id"])
        return plan

    async def _count_rows(self, entity_ids: list[str], keep_days: int) -> dict[str, int]:
        """Compte les etats qui seraient supprimes (simulation)."""
        from homeassistant.components.recorder import get_instance

        cutoff = (dt_util.utcnow() - timedelta(days=keep_days)).timestamp()

        def _query() -> dict[str, int]:
            from sqlalchemy import func, select

            from homeassistant.components.recorder.db_schema import States, StatesMeta
            from homeassistant.helpers.recorder import session_scope

            counts: dict[str, int] = {}
            with session_scope(hass=self.hass, read_only=True) as session:
                for chunk in _chunks(entity_ids, 400):
                    stmt = (
                        select(StatesMeta.entity_id, func.count(States.state_id))
                        .join(States, States.metadata_id == StatesMeta.metadata_id)
                        .where(StatesMeta.entity_id.in_(chunk), States.last_updated_ts < cutoff)
                        .group_by(StatesMeta.entity_id)
                    )
                    for eid, cnt in session.execute(stmt):
                        counts[eid] = cnt
            return counts

        return await get_instance(self.hass).async_add_executor_job(_query)

    async def async_run(self, dry_run: bool = True, notify: bool = False) -> dict[str, Any]:
        """Purge (ou simule) selon les regles, puis detecte les nouvelles entites."""
        current = {e["entity_id"] for e in self.current_entities()}
        new = sorted(current - self.known)

        plan = self._plan()
        report: dict[str, Any] = {
            "time": dt_util.now().isoformat(timespec="seconds"),
            "dry_run": dry_run,
            "groups": [],
            "new_entities": len(new),
            "total_rows": 0,
        }
        top: list[tuple[str, int]] = []
        for keep_days, ids in sorted(plan.items()):
            group = {"keep_days": keep_days, "entities": len(ids), "rows": None}
            if dry_run:
                try:
                    counts = await self._count_rows(ids, keep_days)
                    group["rows"] = sum(counts.values())
                    top += list(counts.items())
                    report["total_rows"] += group["rows"]
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Comptage impossible (%s)", err)
            else:
                for chunk in _chunks(ids, PURGE_CHUNK):
                    await self.hass.services.async_call(
                        "recorder",
                        "purge_entities",
                        {"entity_id": chunk, "keep_days": keep_days},
                        blocking=True,
                    )
            report["groups"].append(group)
        report["top"] = [
            {"entity_id": e, "rows": c} for e, c in sorted(top, key=lambda x: -x[1])[:10]
        ]

        # entites vues : on les memorise (sans effacer les regles)
        if not dry_run or notify:
            self.known |= current
        self.last_run = report
        await self.async_save()

        if notify and new:
            persistent_notification.async_create(
                self.hass,
                f"{len(new)} nouvelle(s) entite(s) detectee(s) : "
                + ", ".join(new[:8])
                + (" ..." if len(new) > 8 else "")
                + f"\n\nClasse-les dans le panneau [Retention](/{PANEL_URL}). "
                f"Tant que tu ne les classes pas, elles suivent la regle par defaut "
                f"({self.settings['default_mode']}).",
                title="Retention Manager",
                notification_id=NOTIFICATION_ID,
            )
        return report
