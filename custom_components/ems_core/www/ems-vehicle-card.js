// EMS Fahrzeugkarte für Home Assistant (ausgeliefert von der Integration EMS Core).
// Je Fahrzeug: Ladestand mit Ziel, Reichweite, was gerade passiert, Ladeempfehlung,
// Angaben zum Auto (Ladestand-Quelle, km-Stand, Verbrauch, reicht bis), Ladeplan
// als Zeitstrahl (geplante Ladefenster, spätester Ladebeginn, fertig bis, Preis im
// Hintergrund), nächste Abfahrt und laufender Ladevorgang. Nur lesend.
//
// Daten über den Websocket-Befehl der Integration (vehicle_card.py):
//   ems_core/subscribe_vehicles -> alle Fahrzeuge, alle 30 s gepusht
// Fehlende Werte stehen als "–" da oder werden weggelassen, nie als 0.
//
// Konfiguration (alles optional):
//   type: custom:ems-vehicle-card
//   title: Fahrzeuge
//   vehicle: Elroq            # Name oder ID, auch als Liste; ohne = alle
//   entry_id: <Config-Entry, nur bei mehreren EMS>
//   show_plan: true
//   show_advice: true         # Ladeempfehlung und Angaben (Verbrauch, km-Stand …)
//   show_price: true          # Strompreis im Zeitstrahl
//   hide_disabled: true       # im EMS deaktivierte Fahrzeuge ausblenden
//
// Layout: füllt die Breite, die das Dashboard gibt. Breit (PC) stehen mehrere
// Fahrzeuge nebeneinander, schmal (Handy) untereinander.

const CARD_VERSION = "0.11.0";
const STALE_AFTER_S = 120;
const H = 3600000;

const COLORS = {
  charge: "#a07af0", soc: "#25b366", socLow: "#ef5350", socMid: "#c2911a",
  target: "var(--primary-text-color)", start: "#3f95ec", ready: "#25b366",
};
const PLAN_SOURCES = { departure: "Abfahrt", cheap: "Günstig laden", octopus: "Stromanbieter" };
const VIA = { octopus: "Stromanbieter lädt", tariff: "günstige Stunden", ems: "EMS lädt" };
const SOC_SOURCES = { api: "aus dem Auto", ha: "aus Home Assistant", octopus: "vom Stromanbieter" };
const CONSUMPTION_SOURCES = { measured: "gemessen", trip: "laut Bordcomputer", car: "laut Auto", assumed: "angenommen" };
// Empfehlungen, die auf der Karte nichts Neues sagen (Ladestand "–" steht schon da)
const HIDDEN_RECS = new Set(["no_soc"]);
const TZ = "Europe/Berlin";

// --- Formatierung ------------------------------------------------------------

const nf = (d) => new Intl.NumberFormat("de-DE", { minimumFractionDigits: d, maximumFractionDigits: d });
const isNum = (v) => typeof v === "number" && !Number.isNaN(v);
function fmtPower(v) {
  if (!isNum(v)) return "–";
  const a = Math.abs(v);
  if (a < 1000) return `${nf(0).format(v)} W`;
  return `${nf(a < 10000 ? 2 : 1).format(v / 1000)} kW`;
}
const fmtKwh = (v) => (isNum(v) ? `${nf(Math.abs(v) >= 100 ? 0 : 1).format(v)} kWh` : "–");
const fmtPct = (v) => (isNum(v) ? `${nf(0).format(v)} %` : "–");
const fmtKm = (v) => (isNum(v) ? `${nf(0).format(v)} km` : "–");
function fmtMoney(v, cur) {
  if (!isNum(v)) return "–";
  return cur && cur !== "EUR" ? `${nf(2).format(v)} ${cur}` : `${nf(2).format(v)} €`;
}
function fmtDuration(min) {
  if (!isNum(min)) return "–";
  if (min < 60) return `${Math.round(min)} min`;
  const h = Math.floor(min / 60), m = Math.round(min % 60);
  return m ? `${h} h ${m} min` : `${h} h`;
}
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}
const toDate = (iso) => (iso ? new Date(iso) : null);
const valid = (d) => d instanceof Date && !Number.isNaN(d.getTime());

// "07:00", "morgen 07:00", "Do 07:00"
/** Auf 15 min abgerundet (spätester Ladebeginn: die krumme Minute sagt niemandem etwas). */
function quarterDown(iso) {
  const d = toDate(iso);
  if (!valid(d)) return iso;
  d.setMinutes(d.getMinutes() - (d.getMinutes() % 15), 0, 0);
  return d.toISOString();
}

function fmtWhen(iso, now = new Date()) {
  const d = toDate(iso);
  if (!valid(d)) return "–";
  const t = d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(d) - day(now)) / 86400000);
  if (diff === 0) return t;
  if (diff === 1) return `morgen ${t}`;
  if (diff === -1) return `gestern ${t}`;
  return `${d.toLocaleDateString("de-DE", { weekday: "short" })} ${t}`;
}

// "2026-12-20" -> "heute", "morgen", "Freitag" (Tage in Berliner Zeit wie im EMS)
function dayLabel(isoDate, now = new Date()) {
  if (!isoDate) return null;
  const today = now.toLocaleDateString("sv-SE", { timeZone: TZ });
  const d = new Date(`${isoDate}T12:00:00Z`);
  if (!valid(d)) return null;
  const diff = Math.round((d - new Date(`${today}T12:00:00Z`)) / 86400000);
  if (diff === 0) return "heute";
  if (diff === 1) return "morgen";
  if (diff > 1 && diff < 7) return d.toLocaleDateString("de-DE", { weekday: "long", timeZone: "UTC" });
  return d.toLocaleDateString("de-DE", { weekday: "short", day: "numeric", month: "numeric", timeZone: "UTC" });
}

// --- Logik -------------------------------------------------------------------

// Reichweite: vom Auto/HA, sonst die Schätzung des EMS (Ladestand × Akku ÷ Verbrauch)
function rangeInfo(v) {
  if (isNum(v.range_km)) return { km: v.range_km, estimated: false };
  if (isNum(v.range_estimate_km)) return { km: v.range_estimate_km, estimated: true };
  return null;
}

// Angaben zum Auto, nur was das EMS kennt. Ein angenommener Verbrauch (kein
// Messwert, keine Angabe vom Auto) ist keine Angabe und bleibt weg, ebenso was
// nur daraus gerechnet ist.
function infoRows(v, now = new Date()) {
  const rows = [];
  const add = (label, value, title) => rows.push({ label, value, title: title || "" });
  if (isNum(v.soc_percent) && SOC_SOURCES[v.soc_source]) {
    let src = SOC_SOURCES[v.soc_source];
    if (v.soc_source === "api" && v.api_provider) src += ` (${v.api_provider})`;
    const at = v.soc_source === "api" ? toDate(v.car_data_at) : null;
    add("Ladestand", valid(at) ? `${src} · ${fmtWhen(v.car_data_at, now)}` : src,
      valid(at) ? "Quelle des Ladestands, Zeit des letzten Datenstands im Auto" : "Quelle des Ladestands");
  }
  if (isNum(v.odometer_km)) add("Kilometerstand", fmtKm(v.odometer_km));
  const measured = isNum(v.consumption_kwh_100km) && v.consumption_source && v.consumption_source !== "assumed";
  if (measured) {
    add("Verbrauch", `${nf(1).format(v.consumption_kwh_100km)} kWh/100 km · ${nf(1).format(isNum(v.km_per_kwh) ? v.km_per_kwh : 100 / v.consumption_kwh_100km)} km/kWh (${CONSUMPTION_SOURCES[v.consumption_source] || v.consumption_source})`);
    if (isNum(v.range_full_km)) add("Voll geladen", `ca. ${fmtKm(v.range_full_km)}`, "Reichweite bei 100 % mit diesem Verbrauch");
  }
  if (isNum(v.daily_km)) {
    let lasts;
    if (v.lasts_until) lasts = v.lasts_days === 0 ? "nicht mehr ganz durch den Tag" : `bis ${dayLabel(v.lasts_until, now)}`;
    else lasts = "über 14 Tage";
    add("Reicht", `${lasts} (Ø ${fmtKm(v.daily_km)}/Tag)`, "bei üblichem Fahren, gelernt aus den letzten Wochen");
  }
  return rows;
}

// Top-Empfehlung des EMS (wie im Tab Laden), null wenn keine
function recommendation(v) {
  const r = v.recommendation;
  if (!r || !r.title || HIDDEN_RECS.has(r.kind)) return null;
  return { level: ["good", "warn", "info"].includes(r.level) ? r.level : "info", title: r.title, text: r.text || "" };
}

// Welches Ziel zeigt die Karte? Ladeplan vor nächster Abfahrt vor Ladelimit im Auto
function socTarget(v) {
  const plan = v.plan || {};
  if (isNum(plan.target_soc)) return { soc: plan.target_soc, label: "Ziel" };
  if (v.next_departure && isNum(v.next_departure.target_soc)) return { soc: v.next_departure.target_soc, label: "Abfahrt" };
  if (isNum(v.car_target_soc)) return { soc: v.car_target_soc, label: "Limit" };
  return null;
}

function socColor(soc) {
  if (!isNum(soc)) return "var(--disabled-text-color, #9aa4ad)";
  if (soc < 20) return COLORS.socLow;
  if (soc < 40) return COLORS.socMid;
  return COLORS.soc;
}

// Kurzer Satz: was passiert gerade mit dem Auto
function headline(v) {
  if (v.connected) {
    const where = v.charge_point_name ? ` an ${v.charge_point_name}` : "";
    if (v.paused) return { kind: "warn", text: `Pausiert${where}` };
    if (v.state === "charging" || (isNum(v.power_w) && v.power_w > 50)) {
      return { kind: "charge", text: `Lädt${where}${isNum(v.power_w) ? ` mit ${fmtPower(v.power_w)}` : ""}` };
    }
    return { kind: "neutral", text: `${v.state_label || "Angesteckt"}${where}` };
  }
  if (v.car_plug_connected) return { kind: "neutral", text: `Angesteckt (nicht an einer EMS-Wallbox)${v.car_charging_state ? ` · ${v.car_charging_state}` : ""}` };
  return { kind: "idle", text: "Nicht angesteckt" };
}

// Zeitraum des Zeitstrahls: jetzt bis kurz nach "fertig bis" (mind. 6 h, höchstens 48 h, sonst 24 h)
function timelineRange(plan, now = new Date()) {
  const t0 = now.getTime();
  let end = null;
  const take = (iso) => { const d = toDate(iso); if (valid(d) && d.getTime() > t0) end = Math.max(end ?? 0, d.getTime()); };
  if (plan) {
    take(plan.ready_by);
    take(plan.latest_start);
    (plan.windows || []).forEach((w) => take(w.end));
  }
  if (end === null) end = t0 + 24 * H;
  else end = end + Math.max(0.5 * H, (end - t0) * 0.06);
  end = Math.min(Math.max(end, t0 + 6 * H), t0 + 48 * H);
  return { start: t0, end };
}

// Prozent-Position im Zeitstrahl, null = außerhalb
function pos(range, iso) {
  const d = toDate(iso);
  if (!valid(d)) return null;
  const p = ((d.getTime() - range.start) / (range.end - range.start)) * 100;
  return p < 0 || p > 100 ? null : p;
}

// Ladefenster auf den Zeitstrahl geschnitten (Prozent), vergangene fallen weg
function windowBars(range, windows) {
  const out = [];
  for (const w of windows || []) {
    const a = toDate(w.start), b = toDate(w.end);
    if (!valid(a) || !valid(b)) continue;
    const s = Math.max(a.getTime(), range.start), e = Math.min(b.getTime(), range.end);
    if (e <= s) continue;
    const span = range.end - range.start;
    out.push({ left: ((s - range.start) / span) * 100, width: ((e - s) / span) * 100, start: w.start, end: w.end });
  }
  return out;
}

// Preis-Hintergrund: Slots im Zeitraum, Deckkraft nach relativem Preis
function priceBars(range, slots) {
  const vals = (slots || []).map((s) => s.price_ct_kwh).filter(isNum);
  if (!vals.length) return [];
  const min = Math.min(...vals), max = Math.max(...vals);
  const bars = [];
  for (const s of slots || []) {
    const [b] = windowBars(range, [s]);
    if (!b || !isNum(s.price_ct_kwh)) continue;
    const rel = max > min ? (s.price_ct_kwh - min) / (max - min) : 0.5;
    bars.push({ ...b, rel, price: s.price_ct_kwh });
  }
  return bars;
}

function ticks(range) {
  const span = range.end - range.start;
  const step = span <= 8 * H ? 2 * H : span <= 16 * H ? 3 * H : span <= 30 * H ? 6 * H : 12 * H;
  const out = [];
  const first = new Date(range.start);
  first.setMinutes(0, 0, 0);
  let t = first.getTime() + H;
  while (t < range.end) {
    const d = new Date(t);
    if (d.getHours() % (step / H) === 0) {
      const p = ((t - range.start) / span) * 100;
      if (p > 4 && p < 96) out.push({ p, label: d.getHours() === 0 ? d.toLocaleDateString("de-DE", { weekday: "short" }) : `${d.getHours()}` });
    }
    t += H;
  }
  return out;
}

function pickVehicles(all, cfg) {
  let list = (all || []).filter((v) => !(cfg.hide_disabled !== false && v.enabled === false));
  if (cfg.vehicle) {
    const want = (Array.isArray(cfg.vehicle) ? cfg.vehicle : [cfg.vehicle]).map((x) => String(x).toLowerCase());
    list = list.filter((v) => want.includes(String(v.id).toLowerCase()) || want.includes(String(v.name || "").toLowerCase()));
    list.sort((a, b) => Math.min(...[a.id, a.name].map((x) => want.indexOf(String(x).toLowerCase())).filter((i) => i >= 0)) -
      Math.min(...[b.id, b.name].map((x) => want.indexOf(String(x).toLowerCase())).filter((i) => i >= 0)));
  }
  return list;
}

// --- Karte -------------------------------------------------------------------

const BaseElement = typeof HTMLElement !== "undefined" ? HTMLElement : class {};

class EmsVehicleCard extends BaseElement {
  static getStubConfig() {
    return { title: "Fahrzeuge" };
  }

  static getConfigElement() {
    return document.createElement("ems-vehicle-card-editor");
  }

  setConfig(config) {
    this._config = { show_plan: true, show_price: true, show_advice: true, hide_disabled: true, ...(config || {}) };
    this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first || !this._unsub) this._connect();
  }

  getCardSize() {
    const n = this._data ? pickVehicles(this._data.vehicles, this._config).length || 1 : 1;
    return 1 + n * ((this._config?.show_plan ? 5 : 3) + (this._config?.show_advice !== false ? 2 : 0));
  }

  getGridOptions() {
    // Abschnitte-Ansicht: "Karte in voller Breite", wächst mit breiten Abschnitten mit
    return { columns: "full", min_columns: 6 };
  }

  connectedCallback() {
    this._attached = true;
    this._connect();
    this._timer = setInterval(() => this._tick(), 30000);
  }

  disconnectedCallback() {
    this._attached = false;
    clearInterval(this._timer);
    this._disconnect();
  }

  async _connect() {
    if (!this._attached || !this._hass || !this._config || this._connecting || this._unsub) return;
    if (this._failAt && Date.now() - this._failAt < 30000) return;
    this._connecting = true;
    try {
      const msg = { type: "ems_core/subscribe_vehicles" };
      if (this._config.entry_id) msg.entry_id = this._config.entry_id;
      this._unsub = await this._hass.connection.subscribeMessage((ev) => {
        this._data = ev; this._at = Date.now(); this._error = null; this._failAt = null; this._render();
      }, msg);
    } catch (err) {
      this._error = err.code === "unknown_command"
        ? "Integration zu alt oder Home Assistant noch nicht neu gestartet"
        : err.message || String(err.code || err);
      this._failAt = Date.now();
      this._render();
    } finally {
      this._connecting = false;
    }
  }

  _disconnect() {
    if (this._unsub) {
      const u = this._unsub; this._unsub = null;
      Promise.resolve(u).then((fn) => typeof fn === "function" && fn()).catch(() => {});
    }
  }

  _tick() {
    if (this._unsub && this._at && Date.now() - this._at > 120000) { this._disconnect(); this._connect(); }
    if (!this._unsub) this._connect();
    this._render(); // Zeitstrahl wandert mit "jetzt"
  }

  _render() {
    if (!this._config) return;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    const c = this._config, d = this._data;
    const now = new Date();
    let body;
    if (this._error && !d) {
      body = `<div class="msg">Keine Verbindung zur Integration: ${esc(this._error)}</div>`;
    } else if (!d) {
      body = `<div class="msg">Fahrzeuge werden geladen …</div>`;
    } else {
      const list = pickVehicles(d.vehicles, c);
      if (!list.length) {
        body = `<div class="msg">${c.vehicle ? `Fahrzeug „${esc([].concat(c.vehicle).join(", "))}“ gibt es im EMS nicht.` : "Im EMS ist kein Fahrzeug angelegt."}</div>`;
      } else {
        body = `<div class="list">${list.map((v) => this._vehicle(v, d, now)).join("")}</div>`;
        if (c.show_plan && !d.plan_supported) {
          body += `<div class="note">Ladeplan: dafür das EMS (ems-stack) aktualisieren.</div>`;
        }
      }
    }
    let age = "", stale = false;
    if (d && !d.available) { age = "EMS nicht erreichbar"; stale = true; }
    else if (d && d.updated_at) {
      const a = Math.round((Date.now() - new Date(d.updated_at)) / 1000);
      age = `Stand ${new Date(d.updated_at).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })}`;
      stale = a > STALE_AFTER_S;
    }
    const title = c.title ?? (d && pickVehicles(d.vehicles, c).length === 1 ? "" : "Fahrzeuge");
    this.shadowRoot.innerHTML = `
      <style>${STYLE}</style>
      <ha-card>
        ${title || age ? `<div class="head"><span class="title">${esc(title)}</span><span class="age${stale ? " stale" : ""}">${esc(age)}</span></div>` : ""}
        <div class="body${stale ? " dim" : ""}">${body}</div>
      </ha-card>`;
  }

  _vehicle(v, d, now) {
    const c = this._config;
    const soc = v.soc_percent, target = socTarget(v), hl = headline(v);
    const facts = [];
    const rng = rangeInfo(v);
    if (rng) facts.push(rng.estimated
      ? `<span title="Reichweite geschätzt aus Ladestand, Akku und Verbrauch">ca. ${fmtKm(rng.km)}</span>`
      : `<span title="Reichweite laut Auto">${fmtKm(rng.km)}</span>`);
    if (v.connected && isNum(v.car_remaining_minutes) && v.car_remaining_minutes > 0) facts.push(`<span title="Restladezeit laut Auto">voll in ${fmtDuration(v.car_remaining_minutes)}</span>`);
    if (v.mode_label && v.connected) facts.push(`<span title="Lademodus">${esc(v.mode_label)}</span>`);
    const socTitle = isNum(soc) ? `Ladestand ${SOC_SOURCES[v.soc_source] || ""}` : "Ladestand unbekannt";
    // Erklärung des Ladepunkts nur ohne Plan (sonst steht dasselbe im Ladeplan)
    const detail = v.connected && !v.plan && v.explanation && v.explanation !== hl.text ? v.explanation : null;
    const session = v.session && isNum(v.session.energy_kwh)
      ? `<div class="row"><span>Dieser Ladevorgang</span><b>${fmtKwh(v.session.energy_kwh)}${isNum(v.session.cost_eur) ? ` · ${fmtMoney(v.session.cost_eur, d.currency)}` : ""}${isNum(v.session.pv_kwh) && v.session.energy_kwh > 0 ? ` · ${nf(0).format((v.session.pv_kwh / v.session.energy_kwh) * 100)} % PV` : ""}</b></div>`
      : "";
    const dep = v.next_departure && v.next_departure.at
      ? `<div class="row"><span>Nächste Abfahrt</span><b>${fmtWhen(v.next_departure.at, now)}${isNum(v.next_departure.target_soc) ? ` · ${fmtPct(v.next_departure.target_soc)}` : ""}</b></div>`
      : "";
    const warn = v.car_error ? `<div class="warnbox">${esc(v.car_error)}</div>` : "";
    const rec = c.show_advice !== false ? recommendation(v) : null;
    const recBox = rec
      ? `<div class="rec ${rec.level}"><ha-icon icon="${rec.level === "warn" ? "mdi:alert-circle-outline" : rec.level === "good" ? "mdi:check-circle-outline" : "mdi:information-outline"}"></ha-icon><div><b>${esc(rec.title)}</b>${rec.text ? `<span>${esc(rec.text)}</span>` : ""}</div></div>`
      : "";
    const rows = c.show_advice !== false ? infoRows(v, now) : [];
    const info = rows.length
      ? `<div class="info">${rows.map((r) => `<div class="kv"${r.title ? ` title="${esc(r.title)}"` : ""}><span>${esc(r.label)}</span><b>${esc(r.value)}</b></div>`).join("")}</div>`
      : "";
    return `
      <div class="veh">
        <div class="top">
          <ha-icon icon="${v.connected ? "mdi:car-electric" : "mdi:car-side"}" class="${hl.kind}"></ha-icon>
          <div class="name"><b>${esc(v.name || v.id)}</b><span class="hl ${hl.kind}">${esc(hl.text)}</span></div>
          <div class="soc" title="${esc(socTitle)}" style="color:${socColor(soc)}">${fmtPct(soc)}</div>
        </div>
        <div class="bar" role="img" aria-label="Ladestand ${fmtPct(soc)}${target ? `, ${target.label} ${fmtPct(target.soc)}` : ""}">
          <div class="fill" style="width:${isNum(soc) ? Math.max(0, Math.min(100, soc)) : 0}%;background:${socColor(soc)}"></div>
          ${target ? `<div class="tgt" style="left:${Math.max(0, Math.min(100, target.soc))}%" title="${esc(target.label)} ${fmtPct(target.soc)}"></div>` : ""}
        </div>
        <div class="sub">
          <span>${facts.join(" · ")}</span>
          ${target ? `<span class="muted">${esc(target.label)} ${fmtPct(target.soc)}</span>` : ""}
        </div>
        ${detail ? `<div class="detail">${esc(detail)}</div>` : ""}
        ${warn}
        ${recBox}
        ${info}
        ${c.show_plan && d.plan_supported ? this._plan(v, d, now) : ""}
        ${dep}${session}
      </div>`;
  }

  _plan(v, d, now) {
    const plan = v.plan;
    if (!plan) {
      if (!v.connected) return "";
      return `<div class="plan"><div class="row"><span>Ladeplan</span><b class="muted">${v.connected ? "keiner – lädt nach Lademodus" : ""}</b></div></div>`;
    }
    const range = timelineRange(plan, now);
    const bars = windowBars(range, plan.windows);
    const prices = this._config.show_price && d.price ? priceBars(range, d.price.slots) : [];
    const ls = plan.phase !== "charge" ? pos(range, plan.latest_start) : null;
    const rb = pos(range, plan.ready_by);
    const parts = [];
    if (plan.phase_label) parts.push(plan.phase_label);
    if (isNum(plan.target_soc) && plan.ready_by) parts.push(`${fmtPct(plan.target_soc)} bis ${fmtWhen(plan.ready_by, now)}`);
    else if (plan.ready_by) parts.push(`fertig bis ${fmtWhen(plan.ready_by, now)}`);
    const facts = [];
    if (plan.via && VIA[plan.via] && plan.source !== "octopus") facts.push(VIA[plan.via]);
    if (isNum(plan.need_kwh) && plan.need_kwh > 0) facts.push(`Bedarf ${fmtKwh(plan.need_kwh)}`);
    else if (isNum(plan.planned_kwh) && plan.planned_kwh > 0) facts.push(`geplant ${fmtKwh(plan.planned_kwh)}`);
    if (isNum(plan.duration_min) && plan.duration_min > 0) facts.push(`Dauer ca. ${fmtDuration(plan.duration_min)}`);
    if (plan.latest_start && plan.phase === "hold") facts.push(`spätester Ladebeginn ca. ${fmtWhen(quarterDown(plan.latest_start), now)}`);
    const windowsText = bars.length
      ? `Ladefenster: ${(plan.windows || []).filter((w) => new Date(w.end) > now).slice(0, 4).map((w) => `${fmtWhen(w.start, now)}–${new Date(w.end).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })}`).join(", ")}`
      : "";
    return `
      <div class="plan">
        <div class="row"><span>Ladeplan · ${esc(PLAN_SOURCES[plan.source] || "Plan")}</span><b class="${plan.charge_now ? "charge" : ""}">${esc(parts.join(", ") || "–")}</b></div>
        <div class="tl" role="img" aria-label="${esc(windowsText || "Ladeplan")}">
          ${prices.map((p) => `<div class="price" style="left:${p.left}%;width:${p.width}%;opacity:${(0.08 + p.rel * 0.32).toFixed(2)}" title="${nf(1).format(p.price)} ct/kWh"></div>`).join("")}
          ${bars.map((b) => `<div class="win" style="left:${b.left}%;width:${Math.max(b.width, 0.6)}%" title="lädt ${fmtWhen(b.start, now)}–${fmtWhen(b.end, now)}"></div>`).join("")}
          ${ls !== null ? `<div class="mark start" style="left:${ls}%" title="spätester Ladebeginn ${fmtWhen(plan.latest_start, now)}"></div>` : ""}
          ${rb !== null ? `<div class="mark ready" style="left:${rb}%" title="fertig bis ${fmtWhen(plan.ready_by, now)}"></div>` : ""}
          <div class="now" title="jetzt"></div>
        </div>
        <div class="ticks">${ticks(range).map((t) => `<span style="left:${t.p}%">${esc(t.label)}</span>`).join("")}</div>
        ${facts.length ? `<div class="facts">${esc(facts.join(" · "))}</div>` : ""}
        ${windowsText ? `<div class="facts">${esc(windowsText)}</div>` : ""}
        ${plan.reason ? `<div class="reason">${esc(plan.reason)}</div>` : ""}
      </div>`;
  }
}

const STYLE = `
  :host { display: block; height: 100%; }
  ha-card { display: block; height: 100%; box-sizing: border-box; padding: 12px 16px 14px; container-type: inline-size; }
  .head { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; margin-bottom: 6px; }
  .title { font-size: 1.15em; font-weight: 500; }
  .age { font-size: 0.8em; color: var(--secondary-text-color); }
  .age.stale { color: var(--warning-color, #f5923e); }
  .dim { opacity: 0.6; }
  .msg { padding: 8px 0; color: var(--secondary-text-color); }
  .note { font-size: 0.8em; color: var(--secondary-text-color); margin-top: 6px; }
  .veh + .veh { border-top: 1px solid var(--divider-color, rgba(127,127,127,0.25)); margin-top: 12px; padding-top: 12px; }
  .top { display: flex; align-items: center; gap: 12px; }
  .top ha-icon { --mdc-icon-size: 32px; color: var(--secondary-text-color); }
  .top ha-icon.charge { color: ${COLORS.charge}; }
  .name { flex: 1; display: flex; flex-direction: column; min-width: 0; }
  .name b { font-size: 1.05em; font-weight: 500; }
  .hl { font-size: 0.85em; color: var(--secondary-text-color); }
  .hl.charge { color: ${COLORS.charge}; font-weight: 500; }
  .hl.warn { color: var(--warning-color, #f5923e); }
  .soc { font-size: 1.7em; font-weight: 600; white-space: nowrap; }
  .bar { position: relative; height: 10px; border-radius: 5px; background: var(--secondary-background-color, rgba(127,127,127,0.15)); margin: 8px 0 4px; overflow: visible; }
  .bar .fill { position: absolute; left: 0; top: 0; bottom: 0; border-radius: 5px; transition: width 0.6s; }
  .bar .tgt { position: absolute; top: -3px; bottom: -3px; width: 2px; margin-left: -1px; background: ${COLORS.target}; border-radius: 1px; }
  .sub { display: flex; justify-content: space-between; gap: 8px; font-size: 0.85em; }
  .muted { color: var(--secondary-text-color); font-weight: normal; }
  .detail { font-size: 0.85em; color: var(--secondary-text-color); margin-top: 4px; }
  .row { display: flex; justify-content: space-between; gap: 12px; font-size: 0.9em; margin-top: 6px; }
  .row span { color: var(--secondary-text-color); }
  .row b { font-weight: 500; text-align: right; }
  .row b.charge { color: ${COLORS.charge}; }
  .plan { margin-top: 4px; }
  .tl { position: relative; height: 18px; margin-top: 6px; border-radius: 4px; background: var(--secondary-background-color, rgba(127,127,127,0.12)); overflow: hidden; }
  .tl .price { position: absolute; top: 0; bottom: 0; background: var(--warning-color, #f5923e); }
  .tl .win { position: absolute; top: 3px; bottom: 3px; background: ${COLORS.charge}; border-radius: 3px; }
  .tl .mark { position: absolute; top: 0; bottom: 0; width: 0; }
  .tl .mark.start { border-left: 2px dashed ${COLORS.start}; }
  .tl .mark.ready { border-left: 3px solid ${COLORS.ready}; }
  .tl .now { position: absolute; left: 0; top: 0; bottom: 0; width: 2px; background: var(--primary-text-color); opacity: 0.6; }
  .ticks { position: relative; height: 14px; font-size: 0.7em; color: var(--secondary-text-color); }
  .ticks span { position: absolute; transform: translateX(-50%); top: 1px; }
  .facts { font-size: 0.8em; color: var(--secondary-text-color); margin-top: 2px; }
  .reason { font-size: 0.8em; margin-top: 2px; }
  .rec { display: flex; gap: 8px; align-items: flex-start; border-radius: 8px; padding: 6px 10px; margin-top: 8px; font-size: 0.85em; background: var(--secondary-background-color, rgba(127,127,127,0.12)); }
  .rec ha-icon { --mdc-icon-size: 20px; color: var(--secondary-text-color); flex: none; margin-top: 1px; }
  .rec div { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
  .rec b { font-weight: 500; }
  .rec span { color: var(--secondary-text-color); }
  .rec.good { background: rgba(37, 179, 102, 0.13); }
  .rec.good ha-icon { color: ${COLORS.soc}; }
  .rec.warn { background: rgba(245, 146, 62, 0.16); }
  .rec.warn ha-icon { color: var(--warning-color, #f5923e); }
  .info { display: flex; flex-direction: column; gap: 2px; margin-top: 6px; }
  .kv { display: flex; justify-content: space-between; gap: 12px; font-size: 0.85em; }
  .kv span { color: var(--secondary-text-color); white-space: nowrap; }
  .kv b { font-weight: 500; text-align: right; }
  .warnbox { background: rgba(245, 146, 62, 0.15); border-radius: 8px; padding: 4px 10px; font-size: 0.8em; margin-top: 6px; }
  /* Breit: Fahrzeuge nebeneinander (je mind. 340 px), schmal untereinander */
  @container (min-width: 720px) {
    .list { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 16px 28px; }
    .veh + .veh { border-top: none; margin-top: 0; padding-top: 0; }
  }
`;

// --- Visueller Editor --------------------------------------------------------

const EDITOR_SCHEMA = [
  { name: "title", selector: { text: {} } },
  { name: "vehicle", selector: { text: {} } },
  {
    type: "grid", name: "", schema: [
      { name: "show_plan", selector: { boolean: {} } },
      { name: "show_price", selector: { boolean: {} } },
      { name: "show_advice", selector: { boolean: {} } },
      { name: "hide_disabled", selector: { boolean: {} } },
    ],
  },
  { name: "entry_id", selector: { config_entry: { integration: "ems_core" } } },
];
const EDITOR_LABELS = {
  title: "Titel",
  vehicle: "Fahrzeug (Name oder ID, mehrere mit Komma; leer = alle)",
  show_plan: "Ladeplan anzeigen",
  show_price: "Strompreis im Zeitstrahl",
  show_advice: "Ladeempfehlung und Angaben (Verbrauch, km-Stand …)",
  hide_disabled: "Deaktivierte Fahrzeuge ausblenden",
  entry_id: "EMS-Instanz (nur bei mehreren)",
};
const EDITOR_DEFAULTS = { show_plan: true, show_price: true, show_advice: true, hide_disabled: true };

async function ensureHaForm() {
  if (customElements.get("ha-form")) return;
  try {
    const helpers = await window.loadCardHelpers?.();
    const card = helpers && (await helpers.createCardElement({ type: "entities", entities: [] }));
    await card?.constructor?.getConfigElement?.();
  } catch (_) { /* dann eben auf whenDefined warten */ }
  await customElements.whenDefined("ha-form");
}

// Formular <-> YAML: "Elroq, ID.3" <-> [Elroq, ID.3]; Standardwerte nicht ins YAML
function vehicleToText(v) {
  return Array.isArray(v) ? v.join(", ") : v ?? "";
}
function vehicleFromText(t) {
  const list = String(t ?? "").split(",").map((x) => x.trim()).filter(Boolean);
  return list.length > 1 ? list : list[0];
}
function editorConfig(type, value) {
  const out = { type, ...value, vehicle: vehicleFromText(value.vehicle) };
  for (const [k, v] of Object.entries(out)) {
    if (v === "" || v === undefined || v === null || (k in EDITOR_DEFAULTS && EDITOR_DEFAULTS[k] === v)) delete out[k];
  }
  return out;
}

class EmsVehicleCardEditor extends BaseElement {
  setConfig(config) {
    this._config = { ...(config || {}) };
    this._update();
  }

  set hass(hass) {
    this._hass = hass;
    if (this._form) this._form.hass = hass;
  }

  connectedCallback() {
    ensureHaForm().then(() => this._update());
  }

  _update() {
    if (!this._config || !customElements.get("ha-form")) return;
    if (!this._form) {
      this._form = document.createElement("ha-form");
      this._form.computeLabel = (s) => EDITOR_LABELS[s.name] ?? s.name;
      this._form.addEventListener("value-changed", (ev) => {
        ev.stopPropagation();
        this._vehicleText = ev.detail.value.vehicle ?? "";
        this._config = editorConfig(this._config.type, ev.detail.value);
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: this._config }, bubbles: true, composed: true }));
      });
      this.appendChild(this._form);
    }
    this._form.hass = this._hass;
    this._form.schema = EDITOR_SCHEMA;
    // Eingabetext behalten, solange er dasselbe bedeutet (sonst verschwände ein frisch getipptes Komma)
    const same = this._vehicleText !== undefined &&
      JSON.stringify(vehicleFromText(this._vehicleText)) === JSON.stringify(this._config.vehicle);
    this._form.data = { ...EDITOR_DEFAULTS, ...this._config, vehicle: same ? this._vehicleText : vehicleToText(this._config.vehicle) };
  }
}

if (typeof customElements !== "undefined" && !customElements.get("ems-vehicle-card-editor")) {
  customElements.define("ems-vehicle-card-editor", EmsVehicleCardEditor);
}
if (typeof customElements !== "undefined" && !customElements.get("ems-vehicle-card")) {
  customElements.define("ems-vehicle-card", EmsVehicleCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "ems-vehicle-card",
    name: "EMS Fahrzeuge",
    description: "Ladestand, Reichweite, Ladeempfehlung, Ladeplan und nächste Abfahrt je Fahrzeug aus dem EMS",
    preview: false,
    documentationURL: "https://github.com/JanFirlus/ha-ems-core#fahrzeugkarte",
  });
  console.info(`%c EMS-FAHRZEUGKARTE %c ${CARD_VERSION} `, "background:#123E40;color:#E6B95C", "");
}

// Für Tests in Node (kein Einfluss im Browser)
if (typeof module !== "undefined") module.exports = { rangeInfo, infoRows, recommendation, dayLabel, editorConfig, vehicleToText, socTarget, headline, timelineRange, windowBars, priceBars, pickVehicles, fmtWhen, pos, ticks };
