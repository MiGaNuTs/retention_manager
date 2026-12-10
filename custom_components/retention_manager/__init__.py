"""Retention Manager : retention par entite avec un panneau dans la barre laterale."""
from __future__ import annotations

from pathlib import Path

import voluptuous as vol

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall

from .const import DOMAIN, MODES, PANEL_URL, STATIC_URL
from .manager import RetentionManager

PLATFORMS: list = []


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    websocket_api.async_register_command(hass, ws_get)
    websocket_api.async_register_command(hass, ws_save)
    websocket_api.async_register_command(hass, ws_run)
    websocket_api.async_register_command(hass, ws_delete_stats)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    manager = RetentionManager(hass)
    await manager.async_load()
    hass.data[DOMAIN] = manager

    await hass.http.async_register_static_paths(
        [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), False)]
    )
    await panel_custom.async_register_panel(
        hass,
        webcomponent_name="retention-panel",
        frontend_url_path=PANEL_URL,
        module_url=f"{STATIC_URL}/panel.js?v=0.1.2",
        sidebar_title="Rétention",
        sidebar_icon="mdi:database-clock",
        require_admin=True,
        config={},
    )

    async def _service_run(call: ServiceCall) -> None:
        await manager.async_run(dry_run=call.data.get("dry_run", True), notify=True)

    hass.services.async_register(
        DOMAIN, "run", _service_run, schema=vol.Schema({vol.Optional("dry_run", default=True): bool})
    )
    manager.schedule()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    manager: RetentionManager | None = hass.data.pop(DOMAIN, None)
    if manager:
        manager.unschedule()
    frontend.async_remove_panel(hass, PANEL_URL)
    hass.services.async_remove(DOMAIN, "run")
    return True


def _manager(hass: HomeAssistant) -> RetentionManager | None:
    return hass.data.get(DOMAIN)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/get"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_get(hass, connection, msg):
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "Retention Manager n'est pas charge")
        return
    connection.send_result(msg["id"], await manager.async_payload())


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/save",
        vol.Optional("rules"): {str: vol.Any(None, vol.In(MODES))},
        vol.Optional("settings"): dict,
        vol.Optional("ack_new", default=False): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save(hass, connection, msg):
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "Retention Manager n'est pas charge")
        return
    await manager.async_update(msg.get("rules"), msg.get("settings"), msg["ack_new"])
    connection.send_result(msg["id"], await manager.async_payload())


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/run", vol.Optional("dry_run", default=True): bool}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_run(hass, connection, msg):
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "Retention Manager n'est pas charge")
        return
    report = await manager.async_run(dry_run=msg["dry_run"], notify=False)
    connection.send_result(msg["id"], report)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/delete_stats",
        vol.Required("statistic_ids"): [str],
        vol.Optional("purge_states", default=False): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete_stats(hass, connection, msg):
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "Retention Manager n'est pas charge")
        return
    result = await manager.async_delete_stats(msg["statistic_ids"], msg["purge_states"])
    connection.send_result(msg["id"], result)
