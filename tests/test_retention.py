"""Tests de Retention Manager avec un vrai HA et un recorder SQLite en memoire."""
from datetime import timedelta

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from homeassistant.components import frontend
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.db_schema import States, StatesMeta
from homeassistant.helpers.recorder import session_scope
import homeassistant.util.dt as dt_util

from custom_components.retention_manager.const import DOMAIN


async def _setup(recorder_mock, hass, enable_custom_integrations):
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return hass.data[DOMAIN]


def _seed(hass):
    """3 capteurs, 3 valeurs chacun ; on vieillit ensuite les 2 premieres de 5 jours."""
    for eid in ("sensor.a", "sensor.b", "sensor.c"):
        for v in ("1", "2", "3"):
            hass.states.async_set(eid, v, {"unit_of_measurement": "W", "state_class": "measurement"})


async def _age(hass, days=5):
    await async_wait_recording_done(hass)
    old = (dt_util.utcnow() - timedelta(days=days)).timestamp()

    def _q():
        with session_scope(hass=hass) as s:
            # pour chaque entite, vieillir toutes les lignes sauf la derniere
            for meta in s.query(StatesMeta).all():
                rows = s.query(States).filter(States.metadata_id == meta.metadata_id).order_by(States.state_id).all()
                for r in rows[:-1]:
                    r.last_updated_ts = old
                    r.last_changed_ts = old

    await get_instance(hass).async_add_executor_job(_q)


def _count(hass, entity_id):
    def _q():
        with session_scope(hass=hass, read_only=True) as s:
            meta = s.query(StatesMeta).filter(StatesMeta.entity_id == entity_id).one_or_none()
            if not meta:
                return 0
            return s.query(States).filter(States.metadata_id == meta.metadata_id).count()

    return get_instance(hass).async_add_executor_job(_q)


async def test_panel_and_payload(recorder_mock, hass, enable_custom_integrations, hass_ws_client):
    _seed(hass)
    await _setup(recorder_mock, hass, enable_custom_integrations)
    assert "retention-manager" in hass.data["frontend_panels"]
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "retention_manager/get"})
    msg = await client.receive_json()
    assert msg["success"]
    ids = {e["entity_id"]: e for e in msg["result"]["entities"]}
    assert {"sensor.a", "sensor.b", "sensor.c"} <= set(ids)
    assert ids["sensor.a"]["is_new"] and ids["sensor.a"]["mode"] is None
    assert msg["result"]["settings"]["default_mode"] == "keep"
    assert msg["result"]["settings"]["auto_purge"] is False


async def test_save_persists_and_validates(recorder_mock, hass, enable_custom_integrations, hass_ws_client):
    _seed(hass)
    mgr = await _setup(recorder_mock, hass, enable_custom_integrations)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "retention_manager/save",
                            "rules": {"sensor.a": "1d", "sensor.b": "nd"},
                            "settings": {"n_days": 3, "run_time": "05:15"}, "ack_new": True})
    msg = await client.receive_json()
    assert msg["success"]
    assert mgr.rules == {"sensor.a": "1d", "sensor.b": "nd"}
    assert mgr.settings["n_days"] == 3 and mgr.settings["run_time"] == "05:15"
    assert "sensor.a" in mgr.known
    # mode invalide refuse
    await client.send_json({"id": 2, "type": "retention_manager/save", "rules": {"sensor.a": "bidon"}})
    assert not (await client.receive_json())["success"]
    # retirer une regle
    await client.send_json({"id": 3, "type": "retention_manager/save", "rules": {"sensor.a": None}})
    assert (await client.receive_json())["success"]
    assert "sensor.a" not in mgr.rules


async def test_dry_run_counts_without_deleting(recorder_mock, hass, enable_custom_integrations):
    _seed(hass)
    mgr = await _setup(recorder_mock, hass, enable_custom_integrations)
    await _age(hass)
    await mgr.async_update(rules={"sensor.a": "1d", "sensor.b": "nd"}, settings={"n_days": 3})
    before = await _count(hass, "sensor.a")
    report = await mgr.async_run(dry_run=True)
    assert report["dry_run"]
    groups = {g["keep_days"]: g for g in report["groups"]}
    assert groups[1]["entities"] == 1 and groups[1]["rows"] == 2   # a : 2 lignes vieilles
    assert groups[3]["entities"] == 1 and groups[3]["rows"] == 2   # b
    assert await _count(hass, "sensor.a") == before                # rien supprime


async def test_real_purge_respects_modes(recorder_mock, hass, enable_custom_integrations):
    _seed(hass)
    mgr = await _setup(recorder_mock, hass, enable_custom_integrations)
    await _age(hass, days=5)
    # a: 1 jour -> purge ; b: 7 jours (N) -> rien (5 j < 7) ; c: jamais
    await mgr.async_update(rules={"sensor.a": "1d", "sensor.b": "nd", "sensor.c": "keep"}, settings={"n_days": 7})
    await mgr.async_run(dry_run=False)
    await async_wait_recording_done(hass)
    assert await _count(hass, "sensor.a") == 1
    assert await _count(hass, "sensor.b") == 3
    assert await _count(hass, "sensor.c") == 3


async def test_unclassified_follow_default_mode(recorder_mock, hass, enable_custom_integrations):
    _seed(hass)
    mgr = await _setup(recorder_mock, hass, enable_custom_integrations)
    await _age(hass)
    await mgr.async_run(dry_run=False)           # default = keep : rien ne bouge
    await async_wait_recording_done(hass)
    assert await _count(hass, "sensor.a") == 3
    await mgr.async_update(settings={"default_mode": "1d"})
    await mgr.async_run(dry_run=False)
    await async_wait_recording_done(hass)
    assert await _count(hass, "sensor.a") == 1


async def test_new_entities_notification(recorder_mock, hass, enable_custom_integrations):
    _seed(hass)
    mgr = await _setup(recorder_mock, hass, enable_custom_integrations)
    await mgr.async_update(ack_new=True)
    hass.states.async_set("sensor.nouveau", "5", {"unit_of_measurement": "W"})
    report = await mgr.async_run(dry_run=True, notify=True)
    assert report["new_entities"] == 1
    notes = hass.data["persistent_notification"]
    assert any("sensor.nouveau" in n["message"] for n in notes.values())
    # deuxieme passage : plus de nouveaute
    report = await mgr.async_run(dry_run=True, notify=True)
    assert report["new_entities"] == 0


async def test_unload(recorder_mock, hass, enable_custom_integrations):
    mgr = await _setup(recorder_mock, hass, enable_custom_integrations)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert "retention-manager" not in hass.data["frontend_panels"]


# ---------------------------------------------------------------- statistiques
def _import_stats(hass, statistic_id):
    from homeassistant.components.recorder.models import StatisticMeanType
    from homeassistant.components.recorder.statistics import async_import_statistics

    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(hours=3)
    meta = {
        "mean_type": StatisticMeanType.ARITHMETIC,
        "has_sum": False,
        "name": None,
        "source": "recorder",
        "statistic_id": statistic_id,
        "unit_class": None,
        "unit_of_measurement": "W",
    }
    data = [{"start": start + timedelta(hours=h), "mean": 1.0, "min": 0.0, "max": 2.0} for h in range(3)]
    async_import_statistics(hass, meta, data)


async def _stat_ids(hass):
    from homeassistant.components.recorder.statistics import async_list_statistic_ids

    return {s["statistic_id"] for s in await async_list_statistic_ids(hass)}


async def test_orphans_listed_and_deleted(recorder_mock, hass, enable_custom_integrations, hass_ws_client):
    _seed(hass)                                  # sensor.a/b/c existent
    mgr = await _setup(recorder_mock, hass, enable_custom_integrations)
    _import_stats(hass, "sensor.a")              # vivant
    _import_stats(hass, "sensor.fantome")        # orphelin
    _import_stats(hass, "sensor.fantome2")       # orphelin
    await async_wait_recording_done(hass)

    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "retention_manager/get"})
    res = (await client.receive_json())["result"]
    orphans = {o["statistic_id"]: o for o in res["orphans"]}
    assert set(orphans) == {"sensor.fantome", "sensor.fantome2"}      # sensor.a n'est pas orphelin
    assert orphans["sensor.fantome"]["has_mean"] and orphans["sensor.fantome"]["unit"] == "W"

    await client.send_json({"id": 2, "type": "retention_manager/delete_stats",
                            "statistic_ids": ["sensor.fantome", "sensor.fantome2"], "purge_states": True})
    msg = await client.receive_json()
    assert msg["success"] and msg["result"]["deleted"] == 2
    await async_wait_recording_done(hass)
    ids = await _stat_ids(hass)
    assert "sensor.fantome" not in ids and "sensor.fantome2" not in ids
    assert "sensor.a" in ids                                          # le vivant reste


async def test_delete_stats_of_live_entity_and_guard(recorder_mock, hass, enable_custom_integrations, hass_ws_client):
    _seed(hass)
    await _setup(recorder_mock, hass, enable_custom_integrations)
    _import_stats(hass, "sensor.a")
    _import_stats(hass, "sensor.b")
    await async_wait_recording_done(hass)
    client = await hass_ws_client(hass)
    # ids invalides ignores (pas de suppression de statistiques externes du type "opower:conso")
    await client.send_json({"id": 1, "type": "retention_manager/delete_stats",
                            "statistic_ids": ["sensor.a", "opower:conso", "pas un id", "../x"]})
    msg = await client.receive_json()
    assert msg["success"] and msg["result"]["deleted"] == 1
    await async_wait_recording_done(hass)
    ids = await _stat_ids(hass)
    assert "sensor.a" not in ids and "sensor.b" in ids


async def test_payload_includes_device(recorder_mock, hass, enable_custom_integrations, hass_ws_client):
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    entry = MockConfigEntry(domain="test", data={})
    entry.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "d1")}, name="Mon Faikin"
    )
    er.async_get(hass).async_get_or_create(
        "sensor", "test", "uid1", suggested_object_id="liquid", device_id=dev.id, config_entry=entry
    )
    hass.states.async_set("sensor.liquid", "37", {"unit_of_measurement": "C", "state_class": "measurement"})
    hass.states.async_set("sensor.sans_appareil", "1")
    await _setup(recorder_mock, hass, enable_custom_integrations)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "retention_manager/get"})
    ents = {e["entity_id"]: e for e in (await client.receive_json())["result"]["entities"]}
    assert ents["sensor.liquid"]["device"] == "Mon Faikin" and ents["sensor.liquid"]["device_id"] == dev.id
    assert ents["sensor.sans_appareil"]["device"] is None and ents["sensor.sans_appareil"]["device_id"] is None
