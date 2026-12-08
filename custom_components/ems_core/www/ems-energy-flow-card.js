// EMS Stromfluss-Karte für Home Assistant (ausgeliefert von der Integration EMS Core).
// Zeigt dasselbe wie das EMS-Web: "Jetzt" (PV/Netz/Haus/Akku live) und den
// Energiefluss (Sankey) für Tag/Monat/Jahr. Nur lesend.
//
// Daten über die Websocket-Befehle der Integration (flow_card.py):
//   ems_core/subscribe_energy_flow  -> Live-Leistungen, alle 30 s gepusht
//   ems_core/energy_summary         -> Bilanz aus GET /api/v1/energy/summary
// Fehlende Messwerte stehen als "–" da, nie als 0.
//
// Konfiguration (alles optional):
//   type: custom:ems-energy-flow-card
//   title: Stromfluss
//   entry_id: <Config-Entry, nur bei mehreren EMS>
//   show_live: true
//   show_balance: true
//   period: day | month | year
//
// Layout: Die Karte füllt die Breite, die ihr das Dashboard gibt (Abschnitte:
// standardmäßig volle Abschnittsbreite; Panel-Ansicht: ganzer Bildschirm).
// Ab ca. 760 px Kartenbreite stehen "Jetzt" und Bilanz nebeneinander,
// schmaler (Handy) untereinander.

const CARD_VERSION = "0.8.1";
const NOISE_W = 30; // darunter gilt ein Fluss als "steht" (wie FLOW_NOISE_W im EMS-Web)
const HIGH_IMPORT_W = 4000;
const STALE_AFTER_S = 120;
const SVG_NS = "http://www.w3.org/2000/svg";

const COLORS = {
  pv: "#25b366", grid: "#6b7886", battery: "#3f95ec", export: "#c2911a", home: "#c3ccd6",
  loadpoint: "#a07af0", heatpump: "#e5684b", water_heater: "#e06c9f", warn: "#ef5350",
};
const SOURCE_LABELS = { pv: "PV", grid: "Netzbezug", battery: "Akku" };
const TARGET_LABELS = {
  home: "Haus", heatpump: "Heizung", water_heater: "Warmwasser", loadpoint: "Laden",
  battery: "Akku laden", grid: "Einspeisung",
};
const TARGET_COLORS = {
  home: COLORS.home, heatpump: COLORS.heatpump, water_heater: COLORS.water_heater,
  loadpoint: COLORS.loadpoint, battery: COLORS.battery, grid: COLORS.export,
};
const SOURCES = ["pv", "battery", "grid"];
const CONSUMPTION_TARGETS = ["home", "heatpump", "water_heater", "loadpoint"];
const PERIODS = [["day", "Tag"], ["month", "Monat"], ["year", "Jahr"]];

// --- Formatierung ------------------------------------------------------------

const nf = (d) => new Intl.NumberFormat("de-DE", { minimumFractionDigits: d, maximumFractionDigits: d });
const isNum = (v) => typeof v === "number" && !Number.isNaN(v);

function fmtPower(v) {
  if (!isNum(v)) return "–";
  const a = Math.abs(v);
  if (a < 1000) return `${nf(0).format(v)} W`;
  return `${nf(a < 10000 ? 2 : 1).format(v / 1000)} kW`;
}
function fmtKwh(v) {
  if (!isNum(v)) return "–";
  const a = Math.abs(v);
  if (a >= 1000) return `${nf(2).format(v / 1000)} MWh`;
  return `${nf(a >= 100 ? 0 : 1).format(v)} kWh`;
}
const fmtPct = (v) => (isNum(v) ? `${nf(0).format(v)} %` : "–");
const fmtEur = (v) => (isNum(v) ? `${nf(2).format(v)} €` : "–");
const fmtCt = (v) => (isNum(v) ? `${nf(1).format(v)} ct/kWh` : "–");
function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}
function isoDate(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
function parseIsoDate(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

// --- Logik (gleiche Regeln wie app.js describeEnergyState im EMS-Web) ---------

function gridNet(p) {
  if (!isNum(p.grid_import_w) && !isNum(p.grid_export_w)) return null;
  return (p.grid_import_w || 0) - (p.grid_export_w || 0);
}

function describe(p) {
  const pv = p.pv_production_w, grid = gridNet(p), bat = p.battery_power_w, house = p.house_consumption_w;
  if (!isNum(pv) && grid === null && !isNum(house) && !isNum(bat)) {
    return { kind: "neutral", title: "Noch keine Live-Werte", text: "Im EMS liefert kein Gerät mit Rolle PV, Netz oder Haus gerade Werte." };
  }
  let kind = "neutral", title;
  if (grid !== null && grid < -NOISE_W) {
    kind = "good"; title = `Überschuss: ${fmtPower(-grid)} gehen ins Netz`;
  } else if (grid !== null && grid > NOISE_W) {
    if (isNum(pv) && pv > NOISE_W && house) {
      const share = Math.max(0, Math.min(100, Math.round((1 - grid / house) * 100)));
      title = `${share} % des Verbrauchs aus eigener Energie, ${fmtPower(grid)} aus dem Netz`;
    } else {
      title = `Das Haus bezieht ${fmtPower(grid)} aus dem Netz`;
    }
    kind = grid > HIGH_IMPORT_W ? "warn" : "neutral";
  } else if (grid === null) {
    title = "Netz: kein Messwert";
  } else {
    kind = "good"; title = "Das Haus versorgt sich gerade selbst";
  }
  const parts = [];
  if (isNum(pv)) parts.push(pv > NOISE_W ? `PV erzeugt ${fmtPower(pv)}` : "PV liefert gerade nichts");
  if (isNum(bat) && bat > NOISE_W) parts.push(`Akku lädt mit ${fmtPower(bat)}`);
  else if (isNum(bat) && bat < -NOISE_W) parts.push(`Akku entlädt mit ${fmtPower(-bat)}`);
  if (isNum(p.battery_soc_percent)) parts.push(`Akkustand ${Math.round(p.battery_soc_percent)} %`);
  if (isNum(house)) parts.push(`Verbrauch ${fmtPower(house)}`);
  return { kind, title, text: parts.join(" · ") };
}

// Wie vollständig der Zeitraum aufgezeichnet ist (15-min-Werte), null = vollständig/unbekannt
function coverage(s, now = new Date()) {
  if (!s.start || !s.end || !isNum(s.bucket_count)) return null;
  const start = new Date(s.start), end = new Date(s.end);
  const until = now < end ? now : end;
  if (!(until > start)) return null;
  const expected = Math.ceil((until - start) / 900000);
  if (expected <= 0 || s.bucket_count >= expected) return null;
  return { pct: Math.min(99, Math.round((s.bucket_count / expected) * 100)), missingH: (expected - s.bucket_count) / 4 };
}

// Endverbraucher (summary.breakdown) nur, wenn wenigstens ein Gerät zugeordnet ist
function usableBreakdown(bd) {
  const ok = bd && Object.values(bd).some((list) => (list || []).some((e) => e.id !== "unassigned" && isNum(e.kwh) && e.kwh > 0));
  return ok ? bd : null;
}

function sankeyLayout(flowsIn, H, { pad = 10, gap = 14, labelH = 34, breakdown = null } = {}) {
  const flows = (flowsIn || []).filter((f) => isNum(f.kwh) && f.kwh > 0);
  const total = flows.reduce((a, f) => a + f.kwh, 0);
  if (total <= 0) return null;
  const sources = [...SOURCES, ...new Set(flows.map((f) => f.source))]
    .filter((s, i, arr) => arr.indexOf(s) === i && flows.some((f) => f.source === s));
  const known = [...CONSUMPTION_TARGETS, "battery", "grid"];
  const extra = [...new Set(flows.map((f) => f.target))].filter((t) => !known.includes(t));
  const targets = [...CONSUMPTION_TARGETS, ...extra, "battery", "grid"].filter((t) => flows.some((f) => f.target === t));
  const sum = (pred) => flows.filter(pred).reduce((a, f) => a + f.kwh, 0);
  const left = sources.map((k) => ({ key: k, value: sum((f) => f.source === k) }));
  const right = targets.map((k) => ({ key: k, value: sum((f) => f.target === k) }));
  // Dritte Spalte: Geräte je aufgeteilter Senke, andere Senken laufen durch
  const bd = usableBreakdown(breakdown);
  const devices = [];
  if (bd) {
    for (const r of right) {
      const parts = (bd[r.key] || []).filter((e) => isNum(e.kwh) && e.kwh > 0);
      if (parts.length) {
        r.split = true;
        for (const e of parts) devices.push({ key: `${r.key}:${e.id}`, parent: r.key, value: e.kwh, label: e.name || e.id, unassigned: e.id === "unassigned" });
      } else devices.push({ key: r.key, parent: r.key, value: r.value, label: TARGET_LABELS[r.key] || r.key, pass: true });
    }
  }
  // Jeder Knoten belegt mindestens eine Labelhöhe, das Rechteck sitzt mittig darin.
  // Sonst rutschen die Beschriftungen kleiner Knoten auf ihre Nachbarn.
  const minSlot = Math.max(0, labelH - gap), avail = H - 2 * pad;
  const columns = [left, right, devices].filter((c) => c.length);
  const maxNodes = Math.max(...columns.map((c) => c.length));
  const scaleTotal = Math.max(...columns.map((c) => c.reduce((a, n) => a + n.value, 0)));
  let scale = Math.max(0, (avail - gap * (maxNodes - 1)) / scaleTotal);
  for (let iter = 0; iter < 10; iter++) {
    let next = scale;
    for (const nodes of columns) {
      const big = nodes.filter((n) => n.value * scale >= minSlot);
      const bigSum = big.reduce((a, n) => a + n.value, 0);
      if (bigSum <= 0) continue;
      next = Math.min(next, Math.max(0, (avail - gap * (nodes.length - 1) - minSlot * (nodes.length - big.length)) / bigSum));
    }
    if (next >= scale - 1e-9) break;
    scale = next;
  }
  const place = (nodes) => {
    const slot = (n) => Math.max(n.value * scale, 2, minSlot);
    const used = nodes.reduce((a, n) => a + slot(n), 0) + gap * Math.max(nodes.length - 1, 0);
    let y = pad + Math.max(0, (avail - used) / 2);
    for (const n of nodes) {
      const s = slot(n);
      n.h = Math.max(n.value * scale, 2);
      n.y = y + (s - n.h) / 2;
      n.cursor = n.y;
      y += s + gap;
    }
  };
  place(left); place(right); place(devices);
  const L = Object.fromEntries(left.map((n) => [n.key, n])), R = Object.fromEntries(right.map((n) => [n.key, n]));
  const links = [];
  for (const s of sources) for (const t of targets) {
    const f = flows.find((x) => x.source === s && x.target === t);
    if (!f) continue;
    const h = Math.max(f.kwh * scale, 1);
    links.push({ source: s, target: t, kwh: f.kwh, y0: L[s].cursor, y1: R[t].cursor, h });
    L[s].cursor += h; R[t].cursor += h;
  }
  const centers = (nodes) => {
    const cy = nodes.map((n) => Math.min(Math.max(n.y + n.h / 2, 14), H - 22));
    for (let i = 1; i < cy.length; i++) cy[i] = Math.max(cy[i], cy[i - 1] + labelH);
    if (cy.length) cy[cy.length - 1] = Math.min(cy[cy.length - 1], H - 22);
    for (let i = cy.length - 2; i >= 0; i--) cy[i] = Math.min(cy[i], cy[i + 1] - labelH);
    nodes.forEach((n, i) => { n.cy = cy[i]; });
  };
  centers(left); centers(right); centers(devices);
  const R2 = Object.fromEntries(right.map((n) => [n.key, { ...n, out: n.y }]));
  const deviceLinks = devices.map((d) => {
    const h = Math.max(d.value * scale, 1), p = R2[d.parent];
    const link = { parent: d.parent, device: d.key, kwh: d.value, y0: p.out, y1: d.y, h, pass: !!d.pass, unassigned: !!d.unassigned, label: d.label };
    p.out += h;
    return link;
  });
  return { left, right, links, total, devices, deviceLinks };
}

function shiftDate(iso, period, delta) {
  const d = parseIsoDate(iso);
  if (period === "day") d.setDate(d.getDate() + delta);
  else if (period === "month") { d.setDate(1); d.setMonth(d.getMonth() + delta); }
  else { d.setDate(1); d.setFullYear(d.getFullYear() + delta); }
  return isoDate(d);
}

function periodTitle(iso, period) {
  const d = parseIsoDate(iso), today = isoDate(new Date());
  if (period === "day") {
    if (iso === today) return "Heute";
    if (iso === shiftDate(today, "day", -1)) return "Gestern";
    return d.toLocaleDateString("de-DE", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
  }
  if (period === "month") return d.toLocaleDateString("de-DE", { month: "long", year: "numeric" });
  return String(d.getFullYear());
}

const periodKey = (iso, period) => (period === "day" ? iso : period === "month" ? iso.slice(0, 7) : iso.slice(0, 4));

// --- Karte -------------------------------------------------------------------

class EmsEnergyFlowCard extends HTMLElement {
  static getStubConfig() {
    return { title: "Stromfluss" };
  }

  static getConfigElement() {
    return document.createElement("ems-energy-flow-card-editor");
  }

  setConfig(config) {
    this._config = { show_live: true, show_balance: true, period: "day", ...(config || {}) };
    if (!PERIODS.some(([p]) => p === this._config.period)) throw new Error("period: day, month oder year");
    this._period = this._config.period;
    this._date = isoDate(new Date());
    this._built = false;
    this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first || !this._unsub) this._connect();
  }

  getCardSize() {
    return (this._config?.show_live ? 6 : 0) + (this._config?.show_balance ? 7 : 0) || 3;
  }

  getGridOptions() {
    // Abschnitte-Ansicht: "Karte in voller Breite". Mit 12 bliebe die Karte bei
    // einem breiteren Abschnitt (Breite 2, 3, …) nur so breit wie ein Abschnitt.
    return { columns: "full", min_columns: 6 };
  }

  connectedCallback() {
    this._attached = true;
    this._connect();
    this._timer = setInterval(() => this._tick(), 15000);
    if (!this._ro && window.ResizeObserver) {
      this._ro = new ResizeObserver(() => this._renderBalance());
      this._ro.observe(this);
    }
  }

  disconnectedCallback() {
    this._attached = false;
    clearInterval(this._timer);
    this._disconnect();
  }

  // --- Daten ---

  async _connect() {
    if (!this._attached || !this._hass || !this._config || this._connecting) return;
    // nach einem Fehler nicht bei jedem hass-Update neu versuchen
    if (this._liveFailAt && Date.now() - this._liveFailAt < 30000) return;
    this._connecting = true;
    try {
      if (this._config.show_live && !this._unsub) {
        const msg = { type: "ems_core/subscribe_energy_flow" };
        if (this._config.entry_id) msg.entry_id = this._config.entry_id;
        this._unsub = await this._hass.connection.subscribeMessage((ev) => {
          this._live = ev; this._liveAt = Date.now(); this._liveError = null; this._liveFailAt = null; this._renderLive();
        }, msg);
      }
    } catch (err) {
      this._liveError = err.message || String(err.code || err);
      this._liveFailAt = Date.now();
      this._renderLive();
    } finally {
      this._connecting = false;
    }
    if (this._config.show_balance && !this._summaryAt && !this._loadingSummary) this._loadSummary();
  }

  _disconnect() {
    if (this._unsub) {
      const u = this._unsub; this._unsub = null;
      Promise.resolve(u).then((fn) => typeof fn === "function" && fn()).catch(() => {});
    }
  }

  _tick() {
    // Keine Nachricht seit 2 min (z. B. Integration neu geladen): neu abonnieren
    if (this._unsub && this._liveAt && Date.now() - this._liveAt > 120000) { this._disconnect(); this._connect(); }
    this._renderAge();
    if (!this._unsub && this._config.show_live) this._connect();
    // Laufender Zeitraum: Bilanz alle 5 min nachladen
    if (this._summaryAt && Date.now() - this._summaryAt > 300000 && periodKey(this._date, this._period) === periodKey(isoDate(new Date()), this._period)) {
      this._loadSummary();
    }
  }

  async _loadSummary() {
    if (!this._hass) return;
    const key = `${this._period}|${this._date}`;
    this._loadingSummary = key;
    const msg = { type: "ems_core/energy_summary", period: this._period, date: this._date };
    if (this._config.entry_id) msg.entry_id = this._config.entry_id;
    try {
      const s = await this._hass.callWS(msg);
      if (this._loadingSummary !== key) return; // inzwischen anderer Zeitraum gewählt
      this._summary = { key, data: s }; this._summaryError = null;
    } catch (err) {
      if (this._loadingSummary !== key) return;
      this._summaryError = err.message || String(err.code || err);
    }
    this._summaryAt = Date.now();
    this._loadingSummary = null;
    this._renderBalance();
  }

  _setPeriod(period, date) {
    this._period = period;
    this._date = date;
    this._summary = this._summary && this._summary.key === `${period}|${date}` ? this._summary : null;
    this._renderBalance();
    this._loadSummary();
  }

  // --- Darstellung ---

  _render() {
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    const c = this._config;
    this.shadowRoot.innerHTML = `
      <style>${STYLE}</style>
      <ha-card>
        <div class="head"><span class="title">${esc(c.title || "Stromfluss")}</span><span class="age" id="age"></span></div>
        <div class="cols">
        ${c.show_live ? `<div class="section" id="live">
          <div class="banner neutral" id="banner"><b id="b-title">Live-Werte werden geladen …</b><span id="b-text"></span></div>
          ${LIVE_SVG}
          <div class="note" id="live-note"></div>
        </div>` : ""}
        ${c.show_balance ? `<div class="section" id="balance">
          <div class="tabs">${PERIODS.map(([p, l]) => `<button data-p="${p}">${l}</button>`).join("")}</div>
          <div class="nav"><button id="prev" aria-label="Zurück">‹</button><span id="ptitle"></span><button id="next" aria-label="Weiter">›</button></div>
          <div id="bal-body"></div>
        </div>` : ""}
        </div>
      </ha-card>`;
    const root = this.shadowRoot;
    root.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => this._setPeriod(b.dataset.p, isoDate(new Date()))));
    root.getElementById("prev")?.addEventListener("click", () => this._setPeriod(this._period, shiftDate(this._date, this._period, -1)));
    root.getElementById("next")?.addEventListener("click", () => this._setPeriod(this._period, shiftDate(this._date, this._period, 1)));
    this._built = true;
    this._renderLive();
    this._renderBalance();
  }

  _renderAge() {
    const el = this.shadowRoot?.getElementById("age");
    if (!el || !this._config.show_live) return;
    const ev = this._live;
    let text = "", stale = false;
    if (this._liveError) { text = `Fehler: ${this._liveError}`; stale = true; }
    else if (ev && !ev.available) { text = "EMS nicht erreichbar"; stale = true; }
    else if (ev && ev.updated_at) {
      const age = Math.max(0, Math.round((Date.now() - new Date(ev.updated_at)) / 1000));
      const t = new Date(ev.updated_at).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
      stale = age > STALE_AFTER_S || ev.stale;
      text = ev.stale && ev.stale_sources?.length ? `Stand ${t} · veraltet: ${ev.stale_sources.join(", ")}` : `Stand ${t}`;
    }
    el.textContent = text;
    el.classList.toggle("stale", stale);
    this.shadowRoot.getElementById("live")?.classList.toggle("dim", stale);
  }

  _renderLive() {
    const root = this.shadowRoot;
    if (!root || !this._built || !this._config.show_live) return;
    this._renderAge();
    const ev = this._live;
    if (!ev) {
      if (this._liveError) {
        root.getElementById("b-title").textContent = "Keine Verbindung zur Integration";
        root.getElementById("b-text").textContent = this._liveError;
      }
      return;
    }
    const p = ev.power || {};
    const s = describe(p);
    const banner = root.getElementById("banner");
    banner.className = `banner ${s.kind}`;
    root.getElementById("b-title").textContent = ev.available ? s.title : "EMS nicht erreichbar – letzte bekannte Werte";
    root.getElementById("b-text").textContent = s.text;

    const on = (v) => isNum(v) && v > NOISE_W;
    const grid = gridNet(p), bat = p.battery_power_w;
    const show = (id, v) => root.getElementById(id).classList.toggle("hidden", !v);
    show("l-pv", on(p.pv_production_w));
    show("l-imp", grid !== null && grid > NOISE_W);
    show("l-exp", grid !== null && grid < -NOISE_W);
    show("l-chg", on(bat));
    show("l-dis", isNum(bat) && bat < -NOISE_W);
    const set = (id, t) => { root.getElementById(id).textContent = t; };
    set("v-pv", fmtPower(p.pv_production_w));
    set("v-grid", grid === null ? "–" : fmtPower(Math.abs(grid)));
    set("lbl-grid", grid !== null && grid < -NOISE_W ? "Einspeisung" : "Netz");
    set("v-home", fmtPower(p.house_consumption_w));
    set("v-bat", isNum(bat) ? fmtPower(Math.abs(bat)) : "–");
    set("s-home", isNum(p.consumer_w) && p.consumer_w > 0 ? `davon Verbraucher ${fmtPower(p.consumer_w)}` : "");
    set("s-bat", isNum(p.battery_soc_percent) ? `${Math.round(p.battery_soc_percent)} % geladen` : "");

    // Fehlende Messwerte offen nennen statt still 0 anzuzeigen
    const missing = [];
    if (!isNum(p.pv_production_w)) missing.push("PV");
    if (grid === null) missing.push("Netz");
    if (!isNum(p.house_consumption_w)) missing.push("Haus");
    if (!isNum(bat) && !isNum(p.battery_soc_percent)) missing.push("Akku");
    set("live-note", missing.length ? `Kein Messwert: ${missing.join(", ")}` : "");
  }

  _renderBalance() {
    const root = this.shadowRoot;
    if (!root || !this._built || !this._config.show_balance) return;
    root.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.p === this._period));
    root.getElementById("ptitle").textContent = periodTitle(this._date, this._period);
    const today = isoDate(new Date());
    root.getElementById("next").disabled = periodKey(shiftDate(this._date, this._period, 1), this._period) > periodKey(today, this._period);
    const body = root.getElementById("bal-body");
    const cur = this._summary && this._summary.key === `${this._period}|${this._date}` ? this._summary.data : null;
    if (!cur) {
      body.innerHTML = `<div class="muted">${this._summaryError ? `Bilanz nicht abrufbar: ${esc(this._summaryError)}` : "Lade …"}</div>`;
      return;
    }
    if (!cur.has_data) {
      body.innerHTML = `<div class="muted">Für diesen Zeitraum gibt es keine Aufzeichnung.</div>`;
      return;
    }
    const t = cur.totals || {}, k = cur.kpi || {};
    const cov = coverage(cur);
    const cons = t.consumption || 0;
    const from = (src) => (cur.flows || []).filter((f) => f.source === src && CONSUMPTION_TARGETS.includes(f.target)).reduce((a, f) => a + f.kwh, 0);
    const shares = SOURCES.map((s) => [s, from(s)]).filter(([, v]) => v > 0)
      .map(([s, v]) => `<span><i style="background:${COLORS[s]}"></i>${SOURCE_LABELS[s]} ${fmtPct((v / cons) * 100)}</span>`).join("");
    const kv = [
      ["Autarkie", fmtPct(k.autarky_pct), isNum(k.autarky_pct)],
      ["Eigenverbrauch PV", fmtPct(k.self_consumption_pct), isNum(k.self_consumption_pct)],
      ["Netzkosten", fmtEur(k.grid_cost_eur), isNum(k.grid_cost_eur)],
      ["Ø Bezugspreis", fmtCt(k.avg_import_price_ct_kwh), isNum(k.avg_import_price_ct_kwh)],
      ["Ersparnis", fmtEur(k.savings_eur), isNum(k.savings_eur)],
    ].filter((r) => r[2]);
    body.innerHTML = `
      ${cov ? `<div class="warnbox">Unvollständig: ${cov.pct} % des Zeitraums aufgezeichnet, ${cov.missingH < 48 ? `${nf(1).format(cov.missingH)} h` : `${nf(0).format(cov.missingH / 24)} Tage`} fehlen. Die Werte gelten nur für die aufgezeichnete Zeit.</div>` : ""}
      <div class="tiles">
        <div><span style="--c:${COLORS.pv}">PV-Ertrag</span><b>${fmtKwh(t.pv)}</b></div>
        <div><span style="--c:${COLORS.home}">Verbrauch</span><b>${fmtKwh(t.consumption)}</b></div>
        <div><span style="--c:${COLORS.grid}">Netzbezug</span><b>${fmtKwh(t.grid_import)}</b></div>
        <div><span style="--c:${COLORS.export}">Einspeisung</span><b>${fmtKwh(t.grid_export)}</b></div>
      </div>
      <div class="sub">Energiefluss <span class="muted" id="moved"></span></div>
      <svg id="sankey" class="sankey" role="img" aria-label="Energiefluss von Quellen zu Verbrauchern"></svg>
      ${cons > 0 && shares ? `<div class="shares">Verbrauch gedeckt aus ${shares}</div>` : ""}
      ${kv.length ? `<dl>${kv.map(([a, b]) => `<dt>${a}</dt><dd>${b}</dd>`).join("")}</dl>` : ""}`;
    this._drawSankey(body.querySelector("#sankey"), cur, body.querySelector("#moved"));
  }

  _drawSankey(svg, data, caption) {
    const W = Math.max(280, Math.round(svg.parentElement.clientWidth || 400)), NODE_W = 10;
    const bd = usableBreakdown(data.breakdown);
    // Geräte-Spalte: je Zeile Platz für Name + Wert plus etwas Höhe für die großen Bänder
    const rows = bd ? Object.values(bd).reduce((a, l) => a + l.length, 0) + 3 : 0;
    const H = Math.max(240, rows * 52 + 20);
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.style.height = `${H}px`;
    const lay = sankeyLayout(data.flows, H, { breakdown: bd });
    if (!lay) {
      const t = el("text", { x: W / 2, y: H / 2, "text-anchor": "middle", class: "nv" }, svg);
      t.textContent = "Keine Energieflüsse im Zeitraum";
      return;
    }
    caption.textContent = `${fmtKwh(lay.total)} bewegt`;
    const three = lay.devices.length > 0, narrow = W < 420;
    // Mit Endverbrauchern: links nur Quellen (kurz), rechts Gerätenamen (länger)
    const sideL = three ? (narrow ? 72 : 96) : (narrow ? 84 : 112);
    const sideR = three ? (narrow ? 96 : 140) : sideL;
    const xL = sideL, xR = W - sideR - NODE_W;
    const xM = three ? Math.round(xL + (xR - xL) * 0.3) : xR;
    const fit = (text, px) => {
      const max = Math.max(4, Math.floor(px / 7.2));
      return text.length > max ? `${text.slice(0, max - 1)}…` : text;
    };
    const band = (x0, x1, y0, y1, h) => {
      const xm = (x0 + x1) / 2;
      return `M${x0},${y0} C${xm},${y0} ${xm},${y1} ${x1},${y1} L${x1},${y1 + h} C${xm},${y1 + h} ${xm},${y0 + h} ${x0},${y0 + h} Z`;
    };
    for (const l of lay.links) {
      const x0 = xL + NODE_W, x1 = xM, xm = (x0 + x1) / 2;
      const d = `M${x0},${l.y0} C${xm},${l.y0} ${xm},${l.y1} ${x1},${l.y1} L${x1},${l.y1 + l.h} C${xm},${l.y1 + l.h} ${xm},${l.y0 + l.h} ${x0},${l.y0 + l.h} Z`;
      const path = el("path", { d, fill: COLORS[l.source] || "#888", opacity: 0.42 }, svg);
      const tt = el("title", {}, path);
      tt.textContent = `${SOURCE_LABELS[l.source] || l.source} → ${TARGET_LABELS[l.target] || l.target}: ${fmtKwh(l.kwh)}`;
    }
    const grey = "var(--disabled-text-color, #9e9e9e)";
    for (const l of lay.deviceLinks) {
      const color = l.unassigned ? grey : (TARGET_COLORS[l.parent] || COLORS.home);
      const path = el("path", { d: band(xM + NODE_W, xR, l.y0, l.y1, l.h), fill: color, opacity: l.pass ? 0.18 : 0.32 }, svg);
      if (!l.pass) el("title", {}, path).textContent = `${TARGET_LABELS[l.parent] || l.parent} → ${l.label}: ${fmtKwh(l.kwh)}`;
    }
    const node = (n, x, color, label, left, { cy = n.cy, cls = "", maxPx = null } = {}) => {
      el("rect", { x, y: n.y, width: NODE_W, height: n.h, rx: 2, fill: color }, svg);
      if (cy === null) return;
      const tx = left ? x - 6 : x + NODE_W + 6, anchor = left ? "end" : "start";
      const t = el("text", { x: tx, y: cy - 2, "text-anchor": anchor, class: `nl ${cls}` }, svg);
      t.textContent = maxPx ? fit(label, maxPx) : label;
      if (t.textContent !== label) el("title", {}, t).textContent = label;
      el("text", { x: tx, y: cy + 14, "text-anchor": anchor, class: `nv ${cls}` }, svg).textContent = fmtKwh(n.value);
    };
    lay.left.forEach((n) => node(n, xL, COLORS[n.key] || "#888", SOURCE_LABELS[n.key] || n.key, true));
    if (!three) {
      lay.right.forEach((n) => node(n, xR, TARGET_COLORS[n.key] || COLORS.home, TARGET_LABELS[n.key] || n.key, false, { maxPx: sideR - 8 }));
      return;
    }
    // Mitte: nur aufgeteilte Senken beschriften (mit Kontur über den Bändern), durchlaufende stehen rechts
    lay.right.forEach((n) => node(n, xM, TARGET_COLORS[n.key] || COLORS.home, TARGET_LABELS[n.key] || n.key, false,
      { cy: n.split ? n.y + n.h / 2 : null, cls: "halo", maxPx: xR - xM - NODE_W - 12 }));
    lay.devices.forEach((d) => node(d, xR, d.unassigned ? grey : (TARGET_COLORS[d.parent] || COLORS.home), d.label, false,
      { cls: d.unassigned ? "unassigned" : "", maxPx: sideR - 8 }));
  }
}

function el(tag, attrs, parent) {
  const e = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}

// Gleiche Geometrie wie #flow-diagram im EMS-Web (480×280)
const LIVE_SVG = `
<svg class="flow" viewBox="0 0 480 280" role="img" aria-label="Energiefluss jetzt">
  <defs>${["pv", "grid", "export", "battery"].map((k) => `<marker id="a-${k}" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="${COLORS[k]}"/></marker>`).join("")}</defs>
  <line id="l-pv" class="fl hidden" stroke="${COLORS.pv}" x1="240" y1="98" x2="240" y2="150" marker-end="url(#a-pv)"/>
  <line id="l-imp" class="fl hidden" stroke="${COLORS.grid}" x1="118" y1="200" x2="186" y2="200" marker-end="url(#a-grid)"/>
  <line id="l-exp" class="fl hidden" stroke="${COLORS.export}" x1="186" y1="200" x2="118" y2="200" marker-end="url(#a-export)"/>
  <line id="l-chg" class="fl hidden" stroke="${COLORS.battery}" x1="294" y1="200" x2="362" y2="200" marker-end="url(#a-battery)"/>
  <line id="l-dis" class="fl hidden" stroke="${COLORS.battery}" x1="362" y1="200" x2="294" y2="200" marker-end="url(#a-battery)"/>
  <g class="node"><circle cx="240" cy="52" r="44" stroke="${COLORS.pv}"/><text x="240" y="46" class="lbl">PV</text><text x="240" y="67" class="val" id="v-pv">–</text></g>
  <g class="node"><circle cx="72" cy="200" r="44" stroke="${COLORS.grid}"/><text x="72" y="194" class="lbl" id="lbl-grid">Netz</text><text x="72" y="215" class="val" id="v-grid">–</text></g>
  <g class="node"><circle cx="240" cy="200" r="52" stroke="${COLORS.home}"/><text x="240" y="192" class="lbl">Haus</text><text x="240" y="214" class="val" id="v-home">–</text><text x="240" y="272" class="sub2" id="s-home"></text></g>
  <g class="node"><circle cx="408" cy="200" r="44" stroke="${COLORS.battery}"/><text x="408" y="194" class="lbl">Akku</text><text x="408" y="215" class="val" id="v-bat">–</text><text x="408" y="262" class="sub2" id="s-bat"></text></g>
</svg>`;

const STYLE = `
  :host { display: block; height: 100%; }
  ha-card { display: block; height: 100%; box-sizing: border-box; padding: 16px; container-type: inline-size; }
  .head { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; margin-bottom: 8px; }
  .title { font-size: 1.2em; font-weight: 500; }
  .age, .muted, .note { color: var(--secondary-text-color); font-size: 0.85em; }
  .age.stale { color: var(--warning-color, #f5923e); }
  .section + .section { border-top: 1px solid var(--divider-color); margin-top: 12px; padding-top: 12px; }
  .banner { display: flex; flex-direction: column; gap: 2px; padding: 8px 10px; border-radius: 8px; background: var(--secondary-background-color); border-left: 4px solid var(--divider-color); }
  .banner.good { border-left-color: var(--success-color, #25b366); }
  .banner.warn { border-left-color: var(--warning-color, #f5923e); }
  .banner span { color: var(--secondary-text-color); font-size: 0.85em; }
  .flow { width: 100%; height: auto; max-height: 340px; display: block; margin: 4px auto 0; }
  .dim .flow { opacity: 0.45; }
  .dim .fl { animation: none; }
  .node circle { fill: var(--card-background-color, #fff); stroke-width: 3; }
  .node text { text-anchor: middle; fill: var(--primary-text-color); }
  .lbl { font-size: 12px; fill: var(--secondary-text-color) !important; }
  .val { font-size: 15px; font-weight: 600; }
  .sub2 { font-size: 11px; fill: var(--secondary-text-color) !important; }
  .fl { stroke-width: 4; stroke-dasharray: 8 7; animation: run 0.9s linear infinite; }
  .hidden { display: none; }
  @keyframes run { to { stroke-dashoffset: -15; } }
  @media (prefers-reduced-motion: reduce) { .fl { animation: none; stroke-dasharray: none; } }
  .tabs { display: flex; gap: 4px; }
  .tabs button, .nav button { font: inherit; color: var(--primary-text-color); background: none; border: 1px solid var(--divider-color); border-radius: 16px; padding: 4px 12px; cursor: pointer; }
  .tabs button { flex: 1; }
  .tabs button.active { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
  .nav { display: flex; align-items: center; justify-content: space-between; margin: 8px 0; }
  .nav button { border: none; font-size: 1.4em; padding: 0 10px; }
  .nav button:disabled { opacity: 0.3; cursor: default; }
  .tiles { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  .tiles div { background: var(--secondary-background-color); border-radius: 8px; padding: 8px 10px; display: flex; flex-direction: column; }
  .tiles span { font-size: 0.8em; color: var(--secondary-text-color); }
  .tiles span::before { content: ""; display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: var(--c); margin-right: 6px; }
  .tiles b { font-size: 1.25em; font-weight: 600; }
  .sub { margin-top: 12px; font-weight: 500; }
  .sankey { width: 100%; display: block; }
  .sankey .nl { font-size: 12px; fill: var(--secondary-text-color); }
  .sankey .nv { font-size: 13px; font-weight: 600; fill: var(--primary-text-color); }
  .sankey .halo { paint-order: stroke; stroke: var(--card-background-color, #fff); stroke-width: 3px; stroke-linejoin: round; }
  .sankey .unassigned { font-style: italic; fill: var(--secondary-text-color); }
  .shares { font-size: 0.9em; display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; }
  .shares i { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 4px; }
  dl { display: grid; grid-template-columns: 1fr auto; gap: 2px 12px; margin: 8px 0 0; font-size: 0.9em; }
  dt { color: var(--secondary-text-color); }
  dd { margin: 0; text-align: right; font-weight: 500; }
  .warnbox { background: rgba(245, 146, 62, 0.15); border-radius: 8px; padding: 6px 10px; font-size: 0.85em; margin-bottom: 8px; }
  /* Breit (PC, Panel-Ansicht): Jetzt links, Bilanz rechts; schmal (Handy): untereinander */
  @container (min-width: 560px) {
    .tiles { grid-template-columns: repeat(4, 1fr); }
  }
  @container (min-width: 760px) {
    .cols { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 3fr); gap: 24px; align-items: start; }
    .section + .section { border-top: none; margin-top: 0; padding-top: 0; border-left: 1px solid var(--divider-color); padding-left: 24px; }
    #live { position: sticky; top: 0; }
    .tiles { grid-template-columns: 1fr 1fr; }
  }
  @container (min-width: 1100px) {
    .tiles { grid-template-columns: repeat(4, 1fr); }
  }
`;

// --- Visueller Editor --------------------------------------------------------

const EDITOR_SCHEMA = [
  { name: "title", selector: { text: {} } },
  {
    type: "grid", name: "", schema: [
      { name: "show_live", selector: { boolean: {} } },
      { name: "show_balance", selector: { boolean: {} } },
    ],
  },
  {
    name: "period",
    selector: { select: { mode: "dropdown", options: PERIODS.map(([value, label]) => ({ value, label })) } },
  },
  { name: "entry_id", selector: { config_entry: { integration: "ems_core" } } },
];
const EDITOR_LABELS = {
  title: "Titel",
  show_live: "Jetzt (live) anzeigen",
  show_balance: "Bilanz (Tag/Monat/Jahr) anzeigen",
  period: "Zeitraum beim Öffnen",
  entry_id: "EMS-Instanz (nur bei mehreren)",
};
const EDITOR_DEFAULTS = { show_live: true, show_balance: true, period: "day" };

// ha-form ist im Karten-Editor nicht immer schon geladen: über eine eingebaute
// Karte nachladen (übliches Vorgehen für Karten ohne eigenes Build).
async function ensureHaForm() {
  if (customElements.get("ha-form")) return;
  try {
    const helpers = await window.loadCardHelpers?.();
    const card = helpers && (await helpers.createCardElement({ type: "entities", entities: [] }));
    await card?.constructor?.getConfigElement?.();
  } catch (_) { /* dann eben auf whenDefined warten */ }
  await customElements.whenDefined("ha-form");
}

// Werte, die dem Standard entsprechen, nicht ins YAML schreiben
function cleanConfig(base, value, defaults) {
  const out = { ...base, ...value };
  for (const [k, v] of Object.entries(out)) {
    if (v === "" || v === undefined || v === null || (k in defaults && defaults[k] === v)) delete out[k];
  }
  return out;
}

class EmsEnergyFlowCardEditor extends HTMLElement {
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
        this._config = cleanConfig({ type: this._config.type }, ev.detail.value, EDITOR_DEFAULTS);
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: this._config }, bubbles: true, composed: true }));
      });
      this.appendChild(this._form);
    }
    this._form.hass = this._hass;
    this._form.schema = EDITOR_SCHEMA;
    this._form.data = { ...EDITOR_DEFAULTS, ...this._config };
  }
}

if (!customElements.get("ems-energy-flow-card-editor")) customElements.define("ems-energy-flow-card-editor", EmsEnergyFlowCardEditor);
if (!customElements.get("ems-energy-flow-card")) {
  customElements.define("ems-energy-flow-card", EmsEnergyFlowCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "ems-energy-flow-card",
    name: "EMS Stromfluss",
    description: "Energiefluss jetzt und Bilanz (Sankey) für Tag/Monat/Jahr aus dem EMS",
    preview: false,
    documentationURL: "https://github.com/JanFirlus/ha-ems-core#stromfluss-karte",
  });
  console.info(`%c EMS-STROMFLUSS-KARTE %c ${CARD_VERSION} `, "background:#123E40;color:#E6B95C", "");
}

// Für Tests in Node (kein Einfluss im Browser)
if (typeof module !== "undefined") module.exports = { describe, coverage, sankeyLayout, usableBreakdown, shiftDate, periodKey, gridNet };
