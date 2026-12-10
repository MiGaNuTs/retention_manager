/* Retention Manager - panneau lateral (web component sans dependance) */
const MODES = [["1d", "1 jour"], ["nd", "N jours"], ["keep", "Max recorder"]];
const PAGE = 200;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

class RetentionPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._data = null;
    this._rules = {};      // modifications en attente : entity_id -> mode | null
    this._settings = {};   // reglages modifies
    this._f = { q: "", domain: "", cls: "", mode: "" };
    this._sort = "todo";
    this._limit = PAGE;
    this._msg = "";
    this._busy = false;
    this._del = new Set();     // entites vivantes cochees pour suppression des LTS
    this._delOrph = new Set(); // statistiques orphelines cochees
    this._yaml = "";
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._load();
  }
  set narrow(v) { this._narrow = v; }
  set panel(v) { this._panel = v; }

  async _load() {
    try {
      this._data = await this._hass.callWS({ type: "retention_manager/get" });
      this._settings = { ...this._data.settings };
      this._rules = {};
      this._msg = "";
    } catch (e) {
      this._msg = "Erreur de chargement : " + (e.message || JSON.stringify(e));
    }
    this._render();
  }

  // ---------- donnees derivees
  _mode(e) { return e.entity_id in this._rules ? this._rules[e.entity_id] : e.mode; }
  _effective(e) { return this._mode(e) || this._settings.default_mode; }
  _group(e) { return e.device_id || "~" + e.entity_id.split(".")[1].split("_")[0]; }
  _gname(e) { return (e.device || e.entity_id.split(".")[1].split("_")[0]).toLowerCase(); }
  _filtered() {
    const f = this._f, q = f.q.trim().toLowerCase();
    const rows = this._data.entities.filter((e) => {
      if (q && !(e.entity_id.includes(q) || String(e.name).toLowerCase().includes(q))) return false;
      if (f.domain && e.domain !== f.domain) return false;
      if (f.cls === "lts" && !e.state_class) return false;
      if (f.cls === "measurement" && e.state_class !== "measurement") return false;
      if (f.cls === "total" && !String(e.state_class || "").startsWith("total")) return false;
      if (f.cls === "none" && e.state_class) return false;
      if (f.mode === "new") return e.is_new;
      if (f.mode === "unclassified") return !this._mode(e);
      if (f.mode && f.mode !== "new" && this._effective(e) !== f.mode) return false;
      return true;
    });
    if (this._sort === "todo") rows.sort((a, b) => (a.mode ? 1 : 0) - (b.mode ? 1 : 0) || this._gname(a).localeCompare(this._gname(b)) || this._group(a).localeCompare(this._group(b)) || a.entity_id.localeCompare(b.entity_id));
    else if (this._sort === "device") rows.sort((a, b) => this._gname(a).localeCompare(this._gname(b)) || this._group(a).localeCompare(this._group(b)) || a.entity_id.localeCompare(b.entity_id));
    return rows;
  }
  _dirty() { return Object.keys(this._rules).length > 0 || JSON.stringify(this._settings) !== JSON.stringify(this._data?.settings); }

  // ---------- actions
  async _save(ack = false) {
    this._busy = true; this._msg = "Enregistrement..."; this._render();
    try {
      this._data = await this._hass.callWS({ type: "retention_manager/save", rules: this._rules, settings: this._settings, ack_new: ack });
      this._settings = { ...this._data.settings }; this._rules = {}; this._msg = "Enregistré.";
    } catch (e) { this._msg = "Erreur : " + (e.message || JSON.stringify(e)); }
    this._busy = false; this._render();
  }
  async _run(dry) {
    if (this._dirty()) await this._save(false);
    if (!dry && !confirm("Lancer la purge maintenant ? Les états plus anciens que le délai choisi seront supprimés.")) return;
    this._busy = true; this._msg = dry ? "Simulation en cours..." : "Purge en cours..."; this._render();
    try {
      const r = await this._hass.callWS({ type: "retention_manager/run", dry_run: dry });
      this._data.last_run = r; this._msg = dry ? "Simulation terminée (rien supprimé)." : "Purge lancée.";
    } catch (e) { this._msg = "Erreur : " + (e.message || JSON.stringify(e)); }
    this._busy = false; this._render();
  }
  async _refresh() {
    const d = await this._hass.callWS({ type: "retention_manager/get" });
    this._data = d;
  }
  async _deleteStats(ids, purgeStates, label) {
    if (!ids.length) return;
    const extra = purgeStates ? "\nLeurs états enregistrés seront aussi supprimés." : "";
    if (!confirm(`Supprimer définitivement les statistiques long terme de ${ids.length} ${label} ?${extra}\n\nCette action est irréversible.`)) return;
    this._busy = true; this._msg = "Suppression en cours..."; this._render();
    try {
      const r = await this._hass.callWS({ type: "retention_manager/delete_stats", statistic_ids: ids, purge_states: purgeStates });
      ids.forEach((i) => { this._del.delete(i); this._delOrph.delete(i); });
      await this._refresh();
      this._msg = `${r.deleted} statistique(s) supprimée(s).`;
    } catch (e) { this._msg = "Erreur : " + (e.message || JSON.stringify(e)); }
    this._busy = false; this._render();
  }
  _makeYaml() {
    const ids = [...this._del].sort();
    this._yaml = "recorder:\n  exclude:\n    entities:\n" + ids.map((i) => "      - " + i).join("\n");
    this._render();
  }
  _setMode(ids, mode) { ids.forEach((id) => { this._rules[id] = mode; }); this._render(); }

  // ---------- rendu
  _render() {
    const r = this.shadowRoot;
    if (!this._data) { r.innerHTML = this._style() + `<div class="wrap"><p>${esc(this._msg || "Chargement...")}</p></div>`; return; }
    const d = this._data, s = this._settings;
    const list = this._filtered();
    const shown = list.slice(0, this._limit);
    const domains = [...new Set(d.entities.map((e) => e.domain))].sort();
    const nNew = d.entities.filter((e) => e.is_new).length;
    const nLts = d.entities.filter((e) => e.state_class).length;
    const nKeep = d.entities.filter((e) => this._effective(e) === "keep").length;
    const keepDays = d.recorder_keep_days;
    const warn = keepDays != null && keepDays < 365 && nKeep > 0
      ? `<div class="warn">« Max recorder » = la durée de conservation du recorder, actuellement <b>${keepDays} jours</b> (<code>purge_keep_days</code>). Pour garder plus longtemps ces entités, augmente-la, par exemple <code>purge_keep_days: 3650</code> dans <code>recorder:</code> : ce composant purge alors à 1 jour ou N jours celles que tu as choisies.</div>` : "";
    const lr = d.last_run;
    const rep = lr ? `<div class="card"><b>Dernier passage</b> ${esc(lr.time)} (${lr.dry_run ? "simulation" : "purge"}) : ${lr.groups.map((g) => `${g.entities} entités à ${g.keep_days} j${g.rows != null ? " = " + g.rows + " lignes" : ""}`).join(" ; ") || "rien à purger"}${lr.new_entities ? ` &middot; ${lr.new_entities} nouvelles` : ""}${lr.top && lr.top.length ? `<div class="top">${lr.top.slice(0, 5).map((t) => `${esc(t.entity_id)} <i>${t.rows}</i>`).join(" &middot; ")}</div>` : ""}</div>` : "";
    r.innerHTML = this._style() + `
<div class="wrap">
  <header><h1>Rétention des données</h1><div class="sub">${d.entities.length} entités enregistrées &middot; <b>${nLts}</b> avec LTS &middot; ${d.entities.length - nLts} simples capteurs / états &middot; ${nKeep} en « max recorder »</div></header>
  ${warn}
  ${nNew ? `<div class="info">${nNew} nouvelle(s) entité(s) non encore vues. <button data-act="filter-new">Les afficher</button> <button data-act="ack">Marquer comme vues</button></div>` : ""}
  <div class="card settings">
    <label>N jours (pour « N jours »)<input type="number" min="1" data-set="n_days" value="${esc(s.n_days)}"></label>
    <label>Heure de la purge<input type="time" data-set="run_time" value="${esc(s.run_time)}"></label>
    <label>Entités non classées<select data-set="default_mode">${MODES.map(([v, l]) => `<option value="${v}" ${s.default_mode === v ? "selected" : ""}>${l}</option>`).join("")}</select></label>
    <label class="chk"><input type="checkbox" data-set="auto_purge" ${s.auto_purge ? "checked" : ""}> Purge automatique active</label>
    <div class="btns">
      <button data-act="dry" ${this._busy ? "disabled" : ""}>Simulation</button>
      <button data-act="run" class="danger" ${this._busy ? "disabled" : ""}>Purger maintenant</button>
      <button data-act="save" class="primary" ${this._busy || !this._dirty() ? "disabled" : ""}>Enregistrer${this._dirty() ? " *" : ""}</button>
    </div>
  </div>
  ${rep}
  <div class="msg">${esc(this._msg)}</div>
  <div class="card filters">
    <input type="search" placeholder="Rechercher (nom ou entity_id)..." data-f="q" value="${esc(this._f.q)}">
    <select data-f="domain"><option value="">Tous domaines</option>${domains.map((x) => `<option ${this._f.domain === x ? "selected" : ""}>${x}</option>`).join("")}</select>
    <select data-f="cls"><option value="">LTS : tous</option>
      <option value="lts" ${this._f.cls === "lts" ? "selected" : ""}>Avec LTS (statistiques)</option>
      <option value="measurement" ${this._f.cls === "measurement" ? "selected" : ""}>&nbsp;&nbsp;measurement</option>
      <option value="total" ${this._f.cls === "total" ? "selected" : ""}>&nbsp;&nbsp;total / total_increasing</option>
      <option value="none" ${this._f.cls === "none" ? "selected" : ""}>Sans LTS (simples capteurs)</option></select>
    <select data-f="mode"><option value="">Tous modes</option>
      <option value="new" ${this._f.mode === "new" ? "selected" : ""}>Nouvelles</option>
      <option value="unclassified" ${this._f.mode === "unclassified" ? "selected" : ""}>Non classées</option>
      ${MODES.map(([v, l]) => `<option value="${v}" ${this._f.mode === v ? "selected" : ""}>${l}</option>`).join("")}</select>
    <select data-sort><option value="todo" ${this._sort === "todo" ? "selected" : ""}>Tri : non configurés d'abord</option><option value="device" ${this._sort === "device" ? "selected" : ""}>Tri : appareil</option><option value="id" ${this._sort === "id" ? "selected" : ""}>Tri : entity_id</option></select>
    <span class="bulk"><b>${list.length}</b> résultats : tout mettre à
      ${MODES.map(([v, l]) => `<button data-bulk="${v}">${l}</button>`).join("")}</span>
  </div>
  ${this._delBar(list)}
  ${this._orphans(d)}
  <table><thead><tr><th>Entité</th><th>Unité</th><th>LTS</th><th>Valeur</th><th class="c">1 jour</th><th class="c">${esc(s.n_days)} jours</th><th class="c">Max recorder</th><th class="c del">Suppr. LTS</th></tr></thead>
  <tbody>${(() => { let g = null, alt = false; shown.forEach((e) => { const k = this._group(e); if (k !== g) { alt = !alt; g = k; } e._alt = alt; }); return ""; })()}${shown.map((e) => {
    const m = this._mode(e), eff = this._effective(e), ch = e.entity_id in this._rules;
    return `<tr class="${ch ? "chg" : ""} ${e.state_class ? "has-lts" : ""} ${this._sort !== "id" && e._alt ? "alt" : ""}"><td><div class="nm">${esc(e.name)}${e.is_new ? ' <span class="tag">nouveau</span>' : ""}${!m ? ' <span class="tag def">défaut</span>' : ""}</div><div class="id">${esc(e.entity_id)}${e.device ? ` &middot; <span class="dev">${esc(e.device)}</span>` : ""}</div></td>
      <td>${esc(e.unit || "")}</td><td>${e.state_class ? `<span class="lts" title="Statistiques long terme (${esc(e.state_class)}) : conservées même après la purge des états">LTS</span> <span class="cl">${esc(e.state_class)}</span>` : '<span class="nolts" title="Pas de statistiques long terme : seul l\'historique des états existe">—</span>'}</td><td class="val">${esc(String(e.state).slice(0, 14))}</td>
      ${MODES.map(([v]) => `<td class="c"><input type="radio" name="r_${esc(e.entity_id)}" data-id="${esc(e.entity_id)}" data-mode="${v}" ${eff === v ? "checked" : ""}></td>`).join("")}
      <td class="c del">${e.state_class ? `<input type="checkbox" data-del="${esc(e.entity_id)}" ${this._del.has(e.entity_id) ? "checked" : ""} title="Cocher pour supprimer les statistiques LTS de cette entité">` : ""}</td></tr>`;
  }).join("")}</tbody></table>
  ${list.length > shown.length ? `<div class="more"><button data-act="more">Afficher ${Math.min(PAGE, list.length - shown.length)} de plus (${list.length - shown.length} restantes)</button></div>` : ""}
</div>`;
    this._bind();
  }

  _delBar(list) {
    const n = this._del.size, ltsF = list.filter((e) => e.state_class).length;
    return `<div class="card delbar"><b>Ménage des statistiques LTS</b> &middot;
      <button data-act="del-check">Cocher les ${ltsF} LTS du filtre</button>
      <button data-act="del-none" ${n ? "" : "disabled"}>Tout décocher</button>
      <span class="grow"></span> <b>${n}</b> cochée(s)
      <button data-act="del-gen" ${n ? "" : "disabled"}>Générer le recorder.exclude</button>
      <button class="danger" data-act="del-go" ${n && !this._busy ? "" : "disabled"}>Supprimer leurs statistiques</button>
      ${this._yaml ? `<div class="yaml"><pre>${esc(this._yaml)}</pre><button data-act="yaml-copy">Copier</button><div class="hint">À coller dans <code>configuration.yaml</code> (le recorder ne les enregistrera plus du tout) puis redémarrer. Sans ça, un capteur encore actif <b>recrée</b> ses statistiques.</div></div>` : ""}
    </div>`;
  }
  _orphans(d) {
    const o = d.orphans || [];
    if (!o.length) return `<div class="card"><b>Statistiques orphelines</b> : aucune.</div>`;
    const n = this._delOrph.size;
    return `<details class="card orph" ${o.length ? "open" : ""}><summary><b>Statistiques orphelines</b> : ${o.length} entité(s) qui n'existent plus</summary>
      <div class="hint">Ce sont les anciens noms (entités renommées ou supprimées). Leur historique ne sert plus à rien <b>sauf</b> si tu veux comparer avec l'ancienne période : vérifie avant de supprimer.</div>
      <div class="orbar"><button data-act="orph-all">Tout cocher</button> <button data-act="orph-none" ${n ? "" : "disabled"}>Tout décocher</button>
        <span class="grow"></span><b>${n}</b> cochée(s)
        <button class="danger" data-act="orph-go" ${n && !this._busy ? "" : "disabled"}>Supprimer (statistiques + états)</button></div>
      <div class="orlist">${o.map((x) => `<label class="or"><input type="checkbox" data-orph="${esc(x.statistic_id)}" ${this._delOrph.has(x.statistic_id) ? "checked" : ""}> <span class="idm">${esc(x.statistic_id)}</span> <span class="cl">${esc(x.unit || "")} ${x.has_sum ? "(compteur)" : x.has_mean ? "(mesure)" : ""}${x.in_registry ? " &middot; dans le registre (désactivée ?)" : ""}</span></label>`).join("")}</div>
    </details>`;
  }

  _bind() {
    const r = this.shadowRoot;
    r.querySelectorAll("[data-set]").forEach((el) => el.addEventListener("change", () => {
      const k = el.dataset.set;
      this._settings[k] = el.type === "checkbox" ? el.checked : el.type === "number" ? Number(el.value) : el.value;
      this._render();
    }));
    r.querySelectorAll("[data-f]").forEach((el) => {
      const ev = el.tagName === "INPUT" ? "input" : "change";
      el.addEventListener(ev, () => {
        this._f[el.dataset.f] = el.value; this._limit = PAGE;
        const pos = el.selectionStart; this._render();
        if (el.dataset.f === "q") { const n = r.querySelector('[data-f="q"]'); n.focus(); try { n.setSelectionRange(pos, pos); } catch (_) {} }
      });
    });
    r.querySelectorAll("[data-id]").forEach((el) => el.addEventListener("change", () => { this._rules[el.dataset.id] = el.dataset.mode; this._render(); }));
    r.querySelectorAll("[data-bulk]").forEach((el) => el.addEventListener("click", () => this._setMode(this._filtered().map((e) => e.entity_id), el.dataset.bulk)));
    r.querySelectorAll("[data-sort]").forEach((el) => el.addEventListener("change", () => { this._sort = el.value; this._limit = PAGE; this._render(); }));
    r.querySelectorAll("[data-del]").forEach((el) => el.addEventListener("change", () => { el.checked ? this._del.add(el.dataset.del) : this._del.delete(el.dataset.del); this._yaml = ""; this._render(); }));
    r.querySelectorAll("[data-orph]").forEach((el) => el.addEventListener("change", () => { el.checked ? this._delOrph.add(el.dataset.orph) : this._delOrph.delete(el.dataset.orph); this._render(); }));
    r.querySelectorAll("[data-act]").forEach((el) => el.addEventListener("click", () => {
      const a = el.dataset.act;
      if (a === "save") this._save(false);
      else if (a === "dry") this._run(true);
      else if (a === "run") this._run(false);
      else if (a === "more") { this._limit += PAGE; this._render(); }
      else if (a === "ack") this._save(true);
      else if (a === "del-check") { this._filtered().filter((e) => e.state_class).forEach((e) => this._del.add(e.entity_id)); this._yaml = ""; this._render(); }
      else if (a === "del-none") { this._del.clear(); this._yaml = ""; this._render(); }
      else if (a === "del-gen") this._makeYaml();
      else if (a === "del-go") this._deleteStats([...this._del], false, "entité(s) encore actives (leurs statistiques repartiront si elles restent enregistrées)");
      else if (a === "orph-all") { (this._data.orphans || []).forEach((x) => this._delOrph.add(x.statistic_id)); this._render(); }
      else if (a === "orph-none") { this._delOrph.clear(); this._render(); }
      else if (a === "orph-go") this._deleteStats([...this._delOrph], true, "entité(s) orpheline(s)");
      else if (a === "yaml-copy") { navigator.clipboard?.writeText(this._yaml); this._msg = "Copié."; this._render(); }
      else if (a === "filter-new") { this._f.mode = "new"; this._limit = PAGE; this._render(); }
    }));
  }

  _style() {
    return `<style>
:host{display:block;background:var(--primary-background-color,#fafafa);color:var(--primary-text-color,#212121);min-height:100vh;font-family:var(--paper-font-body1_-_font-family,Roboto,sans-serif)}
.wrap{max-width:1100px;margin:0 auto;padding:16px}
h1{font-size:22px;font-weight:500;margin:4px 0}.sub{color:var(--secondary-text-color,#727272);margin-bottom:12px}
.card{background:var(--card-background-color,#fff);border-radius:12px;padding:12px 16px;margin:10px 0;box-shadow:var(--ha-card-box-shadow,0 1px 3px rgba(0,0,0,.15))}
.settings,.filters{display:flex;flex-wrap:wrap;gap:12px 20px;align-items:flex-end}
label{display:flex;flex-direction:column;font-size:12px;color:var(--secondary-text-color,#727272);gap:4px}label.chk{flex-direction:row;align-items:center;font-size:14px;color:inherit}
input,select{font:inherit;padding:6px 8px;border:1px solid var(--divider-color,#ccc);border-radius:8px;background:var(--card-background-color,#fff);color:inherit}
input[type=search]{min-width:260px}input[type=radio],input[type=checkbox]{padding:0;width:18px;height:18px;accent-color:var(--primary-color,#03a9f4)}
button{font:inherit;padding:7px 14px;border-radius:8px;border:1px solid var(--divider-color,#ccc);background:var(--card-background-color,#fff);color:inherit;cursor:pointer}
button.primary{background:var(--primary-color,#03a9f4);color:#fff;border-color:transparent}button.danger{border-color:var(--error-color,#db4437);color:var(--error-color,#db4437)}
button:disabled{opacity:.45;cursor:default}.btns{display:flex;gap:8px;margin-left:auto}
.warn{background:#fff4e5;color:#7a4b00;border-radius:10px;padding:10px 14px;margin:10px 0}.info{background:#e8f4fd;color:#0b4a73;border-radius:10px;padding:10px 14px;margin:10px 0}
.warn code{background:rgba(0,0,0,.07);padding:1px 4px;border-radius:4px}.info button{margin-left:6px;padding:3px 10px}
.msg{min-height:20px;color:var(--secondary-text-color,#727272);font-size:13px}.top{font-size:12px;color:var(--secondary-text-color,#727272);margin-top:4px}
.bulk{margin-left:auto;display:flex;align-items:center;gap:6px;font-size:14px}.bulk button{padding:4px 10px}
table{width:100%;border-collapse:collapse;background:var(--card-background-color,#fff);border-radius:12px;overflow:hidden;box-shadow:var(--ha-card-box-shadow,0 1px 3px rgba(0,0,0,.15))}
th{position:sticky;top:0;background:var(--card-background-color,#fff);text-align:left;font-size:12px;color:var(--secondary-text-color,#727272);padding:8px;border-bottom:1px solid var(--divider-color,#ddd)}
td{padding:5px 8px;border-bottom:1px solid var(--divider-color,#eee);font-size:13px}td.c,th.c{text-align:center;width:70px}
.nm{font-weight:500}.id{font-size:11px;color:var(--secondary-text-color,#727272);font-family:monospace}.val{color:var(--secondary-text-color,#727272);font-size:12px;white-space:nowrap}
tr.chg{background:rgba(3,169,244,.08)}.tag{font-size:10px;background:#ffb300;color:#000;border-radius:6px;padding:1px 6px;margin-left:4px}.tag.def{background:var(--divider-color,#ddd);color:var(--secondary-text-color,#555)}
.more{text-align:center;margin:12px}
.delbar{display:flex;flex-wrap:wrap;gap:8px 10px;align-items:center}.delbar button,.orbar button{padding:4px 10px}.grow{flex:1}
.yaml{flex-basis:100%}.yaml pre{background:rgba(0,0,0,.06);border-radius:8px;padding:8px 12px;overflow:auto;max-height:200px;font-size:12px}
.hint{font-size:12px;color:var(--secondary-text-color,#727272);margin:6px 0}.orph summary{cursor:pointer}.orbar{display:flex;gap:8px;align-items:center;margin:8px 0}
.orlist{max-height:240px;overflow:auto;columns:2;column-gap:20px}.or{display:block;font-size:12px;padding:2px 0;flex-direction:row}.idm{font-family:monospace;color:var(--primary-text-color,#222)}
tr.alt td{background:rgba(3,169,244,.07)}tr.alt.chg td{background:rgba(3,169,244,.16)}.dev{color:var(--primary-color,#03a9f4)}
th.del,td.del{background:rgba(219,68,55,.05)}
.lts{font-size:10px;font-weight:700;letter-spacing:.4px;background:#1e88e5;color:#fff;border-radius:6px;padding:2px 7px}.cl{font-size:11px;color:var(--secondary-text-color,#727272)}
.nolts{color:var(--secondary-text-color,#999);padding-left:8px}tr.has-lts td:first-child{box-shadow:inset 3px 0 0 #1e88e5}
</style>`;
  }
}
customElements.define("retention-panel", RetentionPanel);
