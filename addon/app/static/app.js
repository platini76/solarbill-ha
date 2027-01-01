(() => {
  "use strict";

  function loadPref(key, fallback) {
    try {
      const v = localStorage.getItem(key);
      return v !== null && v !== "" ? v : fallback;
    } catch (_) {
      return fallback;
    }
  }
  function savePref(key, val) {
    try {
      if (val === null || val === undefined || val === "") localStorage.removeItem(key);
      else localStorage.setItem(key, String(val));
    } catch (_) {}
  }

  const state = {
    data: null,
    tab: "overview",
    heroRange: loadPref("solarbill_hero_range", "all"), // "all" | "12m" | "YYYY"
    yearFilter: loadPref("solarbill_year_filter", "pv"),
    benefitsRange: loadPref("solarbill_benefits_range", "12m"), // "12m" | "all" | "YYYY"
    haMode: loadPref("solarbill_ha_mode", "matched"), // "matched" (giorni distributore) | "full" (mese intero HA)
    drillMonth: loadPref("solarbill_drill_month", ""),
    uploadKind: "auto",
    uploadResults: [],
    panelSearch: "",
    lastSyncAt: 0,
    haEntities: null,
    haEntitiesError: null,
    haEntitiesLoading: false,
    supportInfo: null,
    projectStats: null,
    projectStatsLoading: false,
  };

  const MONTH_NAMES = [
    "", "Gen", "Feb", "Mar", "Apr", "Mag", "Giu",
    "Lug", "Ago", "Set", "Ott", "Nov", "Dic",
  ];

  const HA_SLOTS = [
    { group: "Contatore / Meter principale", key: "shelly_prelievo", label: "Energia prelevata (kWh)", filter: "energy" },
    { group: "Contatore / Meter principale", key: "shelly_immissione", label: "Energia immessa (kWh)", filter: "energy" },
    { group: "Contatore / Meter principale", key: "shelly_cost_eur", label: "Stima costo prelievo (€, opz.)", filter: "monetary" },
    { group: "Contatore / Meter principale", key: "shelly_comp_eur", label: "Stima compenso immissione (€, opz.)", filter: "monetary" },
    { group: "Inverter & Batteria (opzionali)", key: "tesla_solar", label: "Produzione solare (kWh)", filter: "energy" },
    { group: "Inverter & Batteria (opzionali)", key: "tesla_prelievo", label: "Prelievo rete inverter (kWh)", filter: "energy" },
    { group: "Inverter & Batteria (opzionali)", key: "tesla_immissione", label: "Immissione rete inverter (kWh)", filter: "energy" },
    { group: "Inverter & Batteria (opzionali)", key: "tesla_home", label: "Consumo casa (kWh)", filter: "energy" },
    { group: "Inverter & Batteria (opzionali)", key: "tesla_batt_in", label: "Batteria caricata (kWh)", filter: "energy" },
    { group: "Inverter & Batteria (opzionali)", key: "tesla_batt_out", label: "Batteria scaricata (kWh)", filter: "energy" },
    { group: "Prezzo energia (opzionale)", key: "ha_pun_eur_kwh", label: "PUN orario / acquisto (€/kWh o €/MWh)", filter: "price" },
    { group: "Prezzo energia (opzionale)", key: "ha_pzo_eur_kwh", label: "Prezzo Zonale GSE / vendita (€/kWh o €/MWh)", filter: "price" },
  ];

  function getLabels() {
    const cfg = state.data?.config || {};
    return {
      forn: String(cfg.fornitore_nome || "Fornitore").trim() || "Fornitore",
      dist: String(cfg.distributore_nome || "Distributore").trim() || "Distributore",
      meter: String(cfg.meter_nome || "Meter").trim() || "Meter",
      inv: String(cfg.inverter_nome || "Inverter").trim() || "Inverter",
      bonus: String(cfg.bonus_label || "Bonus / Contributo").trim() || "Bonus / Contributo",
    };
  }

  function fmtNum(v, dec = 2) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    return Number(v).toLocaleString("it-IT", {
      minimumFractionDigits: dec,
      maximumFractionDigits: dec,
    });
  }
  function fmtEur(v, dec = 2) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    return Number(v).toLocaleString("it-IT", {
      style: "currency",
      currency: "EUR",
      minimumFractionDigits: dec,
      maximumFractionDigits: dec,
    });
  }
  function fmtSigned(v, dec = 2, suffix = "") {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    const sign = n > 0 ? "+" : "";
    return `${sign}${fmtNum(n, dec)}${suffix}`;
  }
  function fmtMonth(ym) {
    if (!ym || ym.length < 7) return ym || "";
    const y = ym.slice(0, 4);
    const m = parseInt(ym.slice(5, 7), 10);
    return `${MONTH_NAMES[m] || m} ${y}`;
  }
  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function showToast(msg, kind = "ok") {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.className = `toast ${kind}`;
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.add("hidden"), 3500);
  }

  async function apiGet(path) {
    const resp = await fetch(path, { cache: "no-store" });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}: ${await resp.text()}`);
    return resp.json();
  }
  async function apiPostJson(path, body) {
    const resp = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    return data;
  }

  async function loadHaEntities(force = false) {
    if (state.haEntitiesLoading) return;
    if (state.haEntities !== null && !force) return;
    state.haEntitiesLoading = true;
    state.haEntitiesError = null;
    if (state.tab === "plant") render();
    try {
      const res = await apiGet("./api/ha/entities");
      if (res.ok) {
        state.haEntities = res.entities || [];
      } else {
        state.haEntities = [];
        state.haEntitiesError = res.error || "Impossibile leggere i sensori da Home Assistant";
      }
    } catch (err) {
      state.haEntities = [];
      state.haEntitiesError = err.message;
    } finally {
      state.haEntitiesLoading = false;
      if (state.tab === "plant") render();
    }
  }

  async function loadData(opts = {}) {
    const qs = new URLSearchParams();
    if (opts.month) qs.set("month", opts.month);
    if (opts.refresh) qs.set("refresh", "1");
    const url = `./api/data${qs.toString() ? `?${qs.toString()}` : ""}`;
    try {
      state.data = await apiGet(url);
      state.lastSyncAt = Date.now();
      if (state.data.months?.length) {
        const hasDrill = state.drillMonth && state.data.months.some((m) => m.month === state.drillMonth);
        if (!hasDrill) state.drillMonth = state.data.months[state.data.months.length - 1].month;
      }
      updateHeader();
      render();
      if (state.data?.config?.mostra_stats_maintainer && state.projectStats === null && !state.projectStatsLoading) {
        loadProjectStats(false);
      }
    } catch (err) {
      if (opts.silent) {
        const badge = document.getElementById("ha-badge");
        if (badge) {
          badge.className = "badge badge-warn";
          badge.textContent = "HA offline";
          badge.title = err.message || "Connessione Home Assistant non disponibile";
        }
        return;
      }
      document.getElementById("content").innerHTML = `
        <div class="card">
          <h3 class="kpi-red">Errore caricamento dati</h3>
          <p>${esc(err.message)}</p>
        </div>`;
      showToast(`Errore: ${err.message}`, "err");
    }
  }

  async function loadProjectStats(force = false) {
    if (!state.data?.config?.mostra_stats_maintainer) {
      state.projectStats = null;
      return;
    }
    state.projectStatsLoading = true;
    try {
      const url = `./api/project-stats${force ? "?refresh=1" : ""}`;
      state.projectStats = await apiGet(url);
    } catch (err) {
      state.projectStats = { enabled: true, error: err.message };
    } finally {
      state.projectStatsLoading = false;
      render();
    }
  }

  function updateHeader() {
    const cfg = state.data?.config || {};
    const { dist } = getLabels();
    const parts = [];
    const loc = (cfg.indirizzo || cfg.nome_impianto || "").trim();
    if (loc) parts.push(loc);
    if (cfg.pod) parts.push(String(cfg.pod).trim());
    const tech = [];
    if (Number(cfg.potenza_kwp || 0) > 0) tech.push(`${fmtNum(cfg.potenza_kwp, 2)} kWp`);
    const invTxt = (cfg.modello_inverter || "").trim();
    const batKwh = Number(cfg.batteria_kwh || 0);
    if (invTxt) tech.push(invTxt);
    else if (batKwh > 0) tech.push(`Accumulo ${fmtNum(batKwh, 1)} kWh`);
    if (tech.length) parts.push(tech.join(" + "));
    document.getElementById("header-subtitle").textContent =
      parts.length ? parts.join(" · ") : "Bilancio fotovoltaico · Configura l'impianto in Impostazioni";

    const tabDiff = document.getElementById("tab-diff-btn");
    if (tabDiff) tabDiff.textContent = `Scostamenti ${dist} vs HA`;

    const badge = document.getElementById("ha-badge");
    const hs = state.data?.ha_status || {};
    if (!hs.configured || hs.ok) {
      badge.className = "badge badge-ok hidden";
      badge.title = hs.fetched_at ? `Aggiornato: ${hs.fetched_at}` : "";
    } else {
      badge.className = "badge badge-warn";
      badge.textContent = "HA offline";
      badge.title = hs.error || "Connessione Home Assistant non disponibile";
    }

    const btnCerFooter = document.getElementById("btn-cer-carbonzero");
    if (btnCerFooter) {
      const alreadyCer = !!(state.data?.summary?.cer_carbonzero?.already_in_cer);
      btnCerFooter.classList.toggle("hidden", alreadyCer);
    }
  }

  function render() {
    if (!state.data) return;
    document.querySelectorAll(".tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === state.tab);
    });
    const el = document.getElementById("content");
    if (state.tab === "overview") el.innerHTML = renderOverview();
    else if (state.tab === "monthly") el.innerHTML = renderMonthly();
    else if (state.tab === "diff") el.innerHTML = renderDiff();
    else if (state.tab === "upload") el.innerHTML = renderUpload();
    else if (state.tab === "plant") el.innerHTML = renderPlant();
    bindDynamicEvents();
  }

  // ---------------- SVG CHARTS ----------------
  function buildPaybackSvg(cashflow, paybackNettoAnni = null, elapsedYears = null) {
    if (!cashflow || !cashflow.length) return "<p class='dim'>Dati insufficienti</p>";
    const W = 700, H = 260, padL = 62, padR = 20, padT = 22, padB = 34;
    const vals = cashflow.flatMap((c) => [c.cumulato_lordo, c.cumulato_netto, 0]);
    const minV = Math.min(...vals);
    const maxV = Math.max(...vals);
    const range = Math.max(1000, maxV - minV);
    const x = (i) => padL + (i / (cashflow.length - 1)) * (W - padL - padR);
    const y = (v) => padT + ((maxV - v) / range) * (H - padT - padB);

    const zeroY = y(0);
    const pathL = cashflow.map((c, i) => `${i === 0 ? "M" : "L"}${x(i).toFixed(1)},${y(c.cumulato_lordo).toFixed(1)}`).join(" ");
    const pathN = cashflow.map((c, i) => `${i === 0 ? "M" : "L"}${x(i).toFixed(1)},${y(c.cumulato_netto).toFixed(1)}`).join(" ");

    const hasElapsed = elapsedYears !== null && elapsedYears > 0 && elapsedYears < cashflow.length - 1;
    let realBand = "";
    if (hasElapsed) {
      const ex = x(elapsedYears);
      const todayLblX = (paybackNettoAnni !== null && Math.abs(ex - x(paybackNettoAnni)) < 46)
        ? Math.max(padL + 16, ex - 18)
        : ex;
      realBand = `
        <rect x="${padL}" y="${padT}" width="${(ex - padL).toFixed(1)}" height="${(H - padT - padB).toFixed(1)}" fill="var(--primary)" fill-opacity="0.07" />
        <line x1="${ex.toFixed(1)}" y1="${padT}" x2="${ex.toFixed(1)}" y2="${H - padB}" stroke="var(--primary)" stroke-dasharray="4,3" stroke-opacity="0.65" />
        <text x="${todayLblX.toFixed(1)}" y="${(H - padB - 6).toFixed(1)}" text-anchor="middle" font-size="10" font-weight="700" fill="var(--primary)">Oggi</text>`;
    }

    let beMarker = "";
    if (paybackNettoAnni !== null && paybackNettoAnni >= 0 && paybackNettoAnni <= cashflow.length - 1) {
      const bx = x(paybackNettoAnni);
      beMarker = `
        <line x1="${bx.toFixed(1)}" y1="${padT}" x2="${bx.toFixed(1)}" y2="${zeroY.toFixed(1)}" stroke="var(--green)" stroke-dasharray="3,3" stroke-opacity="0.7" />
        <circle cx="${bx.toFixed(1)}" cy="${zeroY.toFixed(1)}" r="5" fill="var(--amber)" stroke="var(--surface)" stroke-width="1.8" />
        <text x="${bx.toFixed(1)}" y="${(padT + 10).toFixed(1)}" text-anchor="middle" font-size="10.5" font-weight="700" fill="var(--amber)">Pareggio ${fmtNum(paybackNettoAnni, 1)}a</text>`;
    }

    const ticks = 5;
    let grid = "";
    for (let t = 0; t <= ticks; t++) {
      const v = minV + (t / ticks) * range;
      const ty = y(v).toFixed(1);
      grid += `<line x1="${padL}" y1="${ty}" x2="${W - padR}" y2="${ty}" stroke="var(--border)" stroke-dasharray="3,3" />`;
      grid += `<text x="${padL - 8}" y="${Number(ty) + 4}" text-anchor="end" font-size="10.5" fill="var(--muted)">${Math.round(v / 1000)}k€</text>`;
    }
    let xLabels = "";
    cashflow.forEach((c, i) => {
      if (i % 2 === 0 || i === cashflow.length - 1) {
        xLabels += `<text x="${x(i).toFixed(1)}" y="${H - 12}" text-anchor="middle" font-size="10.5" fill="var(--muted)">${i === 0 ? "0" : `${i}a`}</text>`;
      }
    });
    return `
      <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block">
        ${realBand}
        ${grid}
        <line x1="${padL}" y1="${zeroY.toFixed(1)}" x2="${W - padR}" y2="${zeroY.toFixed(1)}" stroke="var(--amber)" stroke-width="1.5" stroke-opacity="0.85" />
        <path d="${pathL}" fill="none" stroke="var(--primary)" stroke-width="2.3" />
        <path d="${pathN}" fill="none" stroke="var(--green)" stroke-width="2.8" />
        ${beMarker}
        ${cashflow.map((c, i) => `<circle cx="${x(i).toFixed(1)}" cy="${y(c.cumulato_netto).toFixed(1)}" r="2.8" fill="var(--green)"><title>Anno ${i}${c.is_real ? " (storico reale)" : " (proiezione)"}: Netto ${fmtEur(c.cumulato_netto, 0)} | Lordo ${fmtEur(c.cumulato_lordo, 0)}</title></circle>`).join("")}
        ${xLabels}
      </svg>
      <div class="chart-legend">
        <span class="legend-item"><span class="swatch" style="background:var(--green)"></span>Saldo cumulato con detrazione fiscale</span>
        <span class="legend-item"><span class="swatch" style="background:var(--primary)"></span>Saldo cumulato senza detrazione</span>
        <span class="legend-item"><span class="swatch" style="background:var(--amber)"></span>Pareggio (0 €)</span>
        ${hasElapsed ? `<span class="legend-item"><span class="swatch" style="background:var(--primary);opacity:0.28"></span>Storico reale | Proiezione futura</span>` : ""}
      </div>`;
  }

  function buildBenefitsBarSvg(rows) {
    if (!rows.length) return "<p class='dim'>Nessun mese attivo</p>";
    const { forn } = getLabels();
    const W = 700, H = 260, padL = 52, padR = 16, padT = 18, padB = 38;
    const maxV = Math.max(50, ...rows.map((m) => Math.max(
      (m.risparmio_autoconsumo_eur || 0) + (m.gse_rid_eur || 0),
      (m.unoenergy_energia_eur ?? m.unoenergy_eur) || 0
    )));
    const y = (v) => padT + ((maxV - v) / maxV) * (H - padT - padB);
    const slotW = (W - padL - padR) / rows.length;
    const barW = Math.min(22, Math.max(8, slotW * 0.34));

    let grid = "";
    for (let t = 0; t <= 4; t++) {
      const v = (t / 4) * maxV;
      const ty = y(v).toFixed(1);
      grid += `<line x1="${padL}" y1="${ty}" x2="${W - padR}" y2="${ty}" stroke="var(--border)" stroke-dasharray="3,3" />`;
      grid += `<text x="${padL - 6}" y="${Number(ty) + 4}" text-anchor="end" font-size="10.5" fill="var(--muted)">${Math.round(v)}€</text>`;
    }

    const yearsSet = new Set(rows.map((r) => r.month.slice(0, 4)));
    let bars = "";
    rows.forEach((m, i) => {
      const cx = padL + i * slotW + slotW / 2;
      const ac = m.risparmio_autoconsumo_eur || 0;
      const gse = m.gse_rid_eur || 0;
      const bill = (m.unoenergy_energia_eur ?? m.unoenergy_eur) || 0;

      const yAcTop = y(ac);
      const yGseTop = y(ac + gse);
      bars += `<rect x="${(cx - barW - 1).toFixed(1)}" y="${yAcTop.toFixed(1)}" width="${barW.toFixed(1)}" height="${(y(0) - yAcTop).toFixed(1)}" fill="var(--green)" rx="2"><title>${fmtMonth(m.month)} — Autoconsumo: ${fmtEur(ac)}</title></rect>`;
      bars += `<rect x="${(cx - barW - 1).toFixed(1)}" y="${yGseTop.toFixed(1)}" width="${barW.toFixed(1)}" height="${(yAcTop - yGseTop).toFixed(1)}" fill="${m.gse_rid_estimated ? "var(--amber)" : "var(--purple)"}" rx="2"><title>${fmtMonth(m.month)} — GSE RID${m.gse_rid_estimated ? " (stima)" : ""}: ${fmtEur(gse)}</title></rect>`;
      if (bill > 0) {
        const yB = y(bill);
        bars += `<rect x="${(cx + 1).toFixed(1)}" y="${yB.toFixed(1)}" width="${barW.toFixed(1)}" height="${(y(0) - yB).toFixed(1)}" fill="var(--red)" rx="2"><title>${fmtMonth(m.month)} — Bolletta ${esc(forn)} (netto RAI): ${fmtEur(bill)}</title></rect>`;
      }
      const mShort = MONTH_NAMES[parseInt(m.month.slice(5, 7), 10)];
      const xLbl = yearsSet.size > 1 ? `${mShort} ${m.month.slice(2, 4)}` : mShort;
      if (rows.length <= 14 || i % 2 === 0 || i === rows.length - 1) {
        bars += `<text x="${cx.toFixed(1)}" y="${H - 14}" text-anchor="middle" font-size="10" fill="var(--muted)">${xLbl}</text>`;
      }
    });

    return `
      <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block">
        ${grid}
        ${bars}
      </svg>
      <div class="chart-legend">
        <span class="legend-item"><span class="swatch" style="background:var(--green)"></span>Risparmio autoconsumo</span>
        <span class="legend-item"><span class="swatch" style="background:var(--purple)"></span>GSE RID (confermato)</span>
        <span class="legend-item"><span class="swatch" style="background:var(--amber)"></span>GSE RID (stimato)</span>
        <span class="legend-item"><span class="swatch" style="background:var(--red)"></span>Bolletta ${esc(forn)}</span>
      </div>`;
  }

  function buildGroupedBarSvg(rows, seriesDefs, unit = "kWh") {
    if (!rows.length) return "<p class='dim'>Nessun dato</p>";
    const W = 720, H = 260, padL = 54, padR = 14, padT = 18, padB = 38;
    const maxV = Math.max(10, ...rows.flatMap((r) => seriesDefs.map((s) => Number(r[s.key] || 0))));
    const y = (v) => padT + ((maxV - v) / maxV) * (H - padT - padB);
    const slotW = (W - padL - padR) / rows.length;
    const bw = Math.min(18, Math.max(5, (slotW * 0.78) / seriesDefs.length));

    let grid = "";
    for (let t = 0; t <= 4; t++) {
      const v = (t / 4) * maxV;
      const ty = y(v).toFixed(1);
      grid += `<line x1="${padL}" y1="${ty}" x2="${W - padR}" y2="${ty}" stroke="var(--border)" stroke-dasharray="3,3" />`;
      grid += `<text x="${padL - 6}" y="${Number(ty) + 4}" text-anchor="end" font-size="10.5" fill="var(--muted)">${Math.round(v)}</text>`;
    }

    const yearsSet = new Set(rows.map((r) => r.month.slice(0, 4)));
    let bars = "";
    rows.forEach((r, i) => {
      const startX = padL + i * slotW + (slotW - bw * seriesDefs.length) / 2;
      seriesDefs.forEach((s, j) => {
        const val = Number(r[s.key] || 0);
        if (val <= 0) return;
        const top = y(val);
        bars += `<rect x="${(startX + j * bw).toFixed(1)}" y="${top.toFixed(1)}" width="${(bw - 1).toFixed(1)}" height="${(y(0) - top).toFixed(1)}" fill="${s.color}" rx="1.5"><title>${fmtMonth(r.month)} — ${esc(s.label)}: ${fmtNum(val, 2)} ${unit}</title></rect>`;
      });
      const mShort = MONTH_NAMES[parseInt(r.month.slice(5, 7), 10)];
      const lbl = yearsSet.size > 1 ? `${mShort}${r.month.slice(2, 4)}` : mShort;
      if (rows.length <= 16 || i % 2 === 0) {
        bars += `<text x="${(padL + i * slotW + slotW / 2).toFixed(1)}" y="${H - 14}" text-anchor="middle" font-size="10" fill="var(--muted)">${lbl}</text>`;
      }
    });

    return `
      <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block">${grid}${bars}</svg>
      <div class="chart-legend">${seriesDefs.map((s) => `<span class="legend-item"><span class="swatch" style="background:${s.color}"></span>${esc(s.label)}</span>`).join("")}</div>`;
  }

  // ---------------- TAB 1: OVERVIEW ----------------
  function computeHeroMetrics(range) {
    const s = state.data.summary;
    const cfg = state.data.config || {};
    const { dist } = getLabels();
    const months = state.data.months || [];
    const pvRows = months.filter((m) => m.is_pv_era);
    const genStr = String(state.data.generated_at || "");
    const curYm = genStr.slice(0, 7);
    const curDay = parseInt(genStr.slice(8, 10), 10) || 1;
    const yoy = s.yoy_ytd || {};
    const yoyLine = yoy.available
      ? `<br/>YTD ${yoy.year} vs ${yoy.prev_year} (${yoy.days}gg)${yoy.solar_pct !== null && yoy.solar_pct !== undefined ? ` · solare ${fmtSigned(yoy.solar_pct, 1, "%")}` : (yoy.prelievo_pct !== null && yoy.prelievo_pct !== undefined ? ` · prel. ${fmtSigned(yoy.prelievo_pct, 1, "%")}` : "")}`
      : "";

    if (range === "all") {
      const baseYr = s.baseline_year || null;
      const cmpLbl = s.compare_label || (baseYr ? `vs ${baseYr}` : (s.compare_year ? `(${s.compare_year})` : ""));
      return {
        hasCompare: !!baseYr,
        prelLabel: baseYr ? `Prelievo ${cmpLbl}` : `Prelievo ${dist}${cmpLbl ? ` · ${cmpLbl}` : ""}`,
        prelValue: baseYr ? (s.riduzione_prelievo_pct !== null ? `−${fmtNum(s.riduzione_prelievo_pct, 1)}%` : "—") : `${fmtNum(s.prelievo_compare_asm ?? s.pv_asm_prelievo, 0)} kWh`,
        prelSub: baseYr ? `${fmtNum(s.prelievo_compare_asm ?? s.prelievo_2026_asm, 0)} vs ${fmtNum(s.prelievo_baseline_asm ?? s.prelievo_2025_asm, 0)} kWh${yoyLine}` : `Nessun anno pre-FV caricato${yoyLine}`,
        ssPct: s.pv_autosufficienza_pct,
        ssSub: baseYr ? `Evitati ${fmtNum(s.riduzione_prelievo_kwh, 0)} kWh` : `Autocons. ${fmtNum(s.pv_autoconsumo_kwh, 0)} kWh`,
        solar: s.pv_tesla_solar,
        imm: s.pv_asm_immissione,
        ac: s.pv_autoconsumo_kwh,
        acEur: s.pv_risparmio_ac_eur,
      };
    }

    const rows = range === "12m"
      ? pvRows.filter((m) => !(m.month === curYm && curDay < 5 && (m.tesla_solar || 0) <= 0.01 && (m.beneficio_totale_eur || 0) === 0)).slice(-12)
      : pvRows.filter((m) => m.month.startsWith(`${range}-`));

    const solar = rows.reduce((a, m) => a + (Number(m.tesla_solar) || 0), 0);
    const imm = rows.reduce((a, m) => a + (Number(m.asm_immissione ?? m.shelly_immissione_full) || 0), 0);
    const ac = rows.reduce((a, m) => a + (Number(m.autoconsumo_kwh) || 0), 0);
    const acEur = rows.reduce((a, m) => a + (Number(m.risparmio_autoconsumo_eur) || 0), 0);
    const imp = rows.reduce((a, m) => a + (Number(m.asm_prelievo ?? m.shelly_prelievo_full) || 0), 0);
    const ssPct = (ac + imp) > 0 ? (ac / (ac + imp) * 100) : null;

    const actYr = String(cfg.data_attivazione || "").slice(0, 4);
    const prePvByMonth = {};
    const prePvFallback = {};
    months.forEach((m) => {
      if (m.is_pv_era) return;
      const mp = m.asm_prelievo ?? m.shelly_prelievo_full;
      if (mp === null || mp === undefined) return;
      const calM = parseInt(m.month.slice(5, 7), 10);
      const yr = m.month.slice(0, 4);
      prePvFallback[calM] = { yr, val: Number(mp) };
      if (!actYr || yr < actYr) prePvByMonth[calM] = { yr, val: Number(mp) };
    });
    Object.keys(prePvFallback).forEach((k) => { if (!prePvByMonth[k]) prePvByMonth[k] = prePvFallback[k]; });

    let pvSum = 0, preSum = 0, onlyEarlyCurrent = rows.length > 0;
    const matchedYears = [];
    rows.forEach((m) => {
      if (m.month === curYm && curDay < 15) return;
      onlyEarlyCurrent = false;
      const mp = m.asm_prelievo ?? m.shelly_prelievo_full;
      const calM = parseInt(m.month.slice(5, 7), 10);
      if (mp !== null && mp !== undefined && prePvByMonth[calM]) {
        pvSum += Number(mp);
        preSum += prePvByMonth[calM].val;
        matchedYears.push(prePvByMonth[calM].yr);
      }
    });

    const periodTag = range === "12m" ? "12m" : range;
    if (matchedYears.length > 0 && preSum > 0) {
      const counts = {};
      matchedYears.forEach((y) => { counts[y] = (counts[y] || 0) + 1; });
      const refYear = Object.keys(counts).sort((a, b) => (counts[b] - counts[a]) || b.localeCompare(a))[0];
      const redKwh = preSum - pvSum;
      const redPct = (redKwh / preSum) * 100;
      return {
        hasCompare: true,
        prelLabel: `Prelievo vs pre-FV ${refYear} (${matchedYears.length}m)`,
        prelValue: `−${fmtNum(redPct, 1)}%`,
        prelSub: `${fmtNum(pvSum, 0)} vs ${fmtNum(preSum, 0)} kWh${range === "12m" ? yoyLine : ""}`,
        ssPct,
        ssSub: `Evitati ${fmtNum(redKwh, 0)} kWh`,
        solar, imm, ac, acEur,
      };
    }

    return {
      hasCompare: false,
      prelLabel: `Prelievo ${dist} (${periodTag})`,
      prelValue: `${fmtNum(imp, 0)} kWh`,
      prelSub: onlyEarlyCurrent ? "Mese in corso · confronto a mese completo" : "Nessun mese pre-FV corrispondente",
      ssPct,
      ssSub: `Autocons. ${fmtNum(ac, 0)} kWh`,
      solar, imm, ac, acEur,
    };
  }

  function renderOverview() {
    const s = state.data.summary;
    const pb = s.payback;
    const cfg = state.data.config;
    const { forn, dist, bonus } = getLabels();
    const pvRows = state.data.months.filter((m) => m.is_pv_era);
    const pvYears = [...new Set(pvRows.map((m) => m.month.slice(0, 4)))].sort().reverse();
    const curYm = (state.data.generated_at || "").slice(0, 7);
    const showHeroFilter = pvYears.length > 1 || pvRows.length > 12;
    const effHeroRange = (
      state.heroRange === "all" ||
      state.heroRange === "12m" ||
      pvYears.includes(state.heroRange)
    ) ? state.heroRange : "all";
    const hm = computeHeroMetrics(effHeroRange);
    if (state.benefitsRange !== "12m" && state.benefitsRange !== "all" && !pvYears.includes(state.benefitsRange)) {
      state.benefitsRange = "12m";
    }
    const nonEmptyPvRows = pvRows.filter((m) => !(
      m.month === curYm &&
      (m.beneficio_totale_eur || 0) === 0 &&
      (m.tesla_solar || 0) === 0 &&
      (m.unoenergy_eur || 0) === 0
    ));
    let benRows = pvRows;
    if (state.benefitsRange === "12m") {
      benRows = (nonEmptyPvRows.length ? nonEmptyPvRows : pvRows).slice(-12);
    } else if (state.benefitsRange !== "all") {
      const yRows = pvRows.filter((m) => m.month.startsWith(`${state.benefitsRange}-`));
      benRows = yRows.length ? yRows : (nonEmptyPvRows.length ? nonEmptyPvRows : pvRows).slice(-12);
    }
    const alerts = state.data.missing_alerts || [];
    const pctNet = Math.min(100, Math.max(0, Number(pb.pct_ripagato_netto || 0)));
    const totBenGross = Math.max(0.01, (s.pv_risparmio_ac_eur || 0) + (s.pv_gse_totale_eur || 0));
    const acPct = Math.round(((s.pv_risparmio_ac_eur || 0) / totBenGross) * 100);
    const gsePct = 100 - acPct;
    const cmpYr = s.compare_year || "";
    const baseYr = s.baseline_year || null;
    const regGse = s.regime_gse || cfg.regime_gse || "RID";
    const gseLbl = regGse === "SSP" ? "GSE SSP" : (regGse === "CER" ? "GSE RID + CER" : "GSE RID");
    const batt = s.battery || {};
    const useRealAc = cfg.usa_prezzo_reale_bolletta !== false;
    const useAdaptGse = cfg.usa_stima_gse_adattiva !== false;
    const ph = s.price_hints || {};
    const cer = s.cer_carbonzero || {};
    const cerDismissed = (() => {
      try { return localStorage.getItem("solarbill_cer_banner_dismissed") === "1"; } catch (_) { return false; }
    })();

    const setupHtml = s.needs_setup ? `
      <section class="setup-banner">
        <h2>Benvenuto in SolarBill</h2>
        <p>L'app è pronta e isolata da Home Assistant. Per iniziare, configura i dati del tuo impianto, scegli i tuoi sensori energia e carica i primi file (CSV distributore, bollette PDF o export GSE RID).</p>
        <div class="setup-actions">
          <button class="btn btn-primary" data-goto-tab="plant">Configura Impianto &amp; Sensori</button>
          <button class="btn btn-secondary" data-goto-tab="upload">Carica File</button>
        </div>
      </section>` : "";

    const prelStatHtml = `
            <div class="hero-stat">
              <div class="hero-stat-label">${esc(hm.prelLabel)}</div>
              <div class="hero-stat-value ${hm.hasCompare ? "kpi-green" : ""}">${esc(hm.prelValue)}</div>
              <div class="hero-stat-sub">${hm.prelSub}</div>
            </div>`;

    return `
      ${setupHtml}
      <section class="hero-card">
        <div class="hero-grid">
          <div>
            <div class="hero-eyebrow">Rientro investimento${cfg.data_attivazione ? ` · ${esc(cfg.data_attivazione)}` : ""}</div>
            <div class="hero-headline">
              <div class="hero-big">${pb.payback_netto_anni !== null ? `${fmtNum(pb.payback_netto_anni, 1)} anni` : "—"}</div>
              ${pb.payback_netto_raggiunto ? `<span class="badge badge-ok" title="Il capitale netto risulta già recuperato dallo storico reale">✓ Già ammortizzato</span>` : ""}
              ${pb.sim_futuro_attivo ? `<span class="badge badge-sim" title="Lo storico passato resta bloccato ai prezzi reali: la simulazione si applica solo agli anni futuri residui">Scenario futuro attivo</span>` : ""}
              <div class="hero-subline">${pb.investimento_lordo > 0 ? `di cassa (rate IRPEF ${pb.detrazione_anni}a) · <b>${pb.payback_netto_semplice_anni !== null ? `${fmtNum(pb.payback_netto_semplice_anni, 1)} anni` : "—"}</b> su costo netto · ${pb.payback_lordo_anni !== null ? `${fmtNum(pb.payback_lordo_anni, 1)} anni` : "—"} senza detrazione` : "Inserisci l'investimento lordo nel simulatore in basso"}</div>
            </div>
            <div class="progress-meta">
              <span>Avanzamento recupero netto (${fmtEur(pb.beneficio_cumulato_con_stime, 0)} / ${fmtEur(pb.investimento_netto_fiscale, 0)})</span>
              <b>${fmtNum(pb.pct_ripagato_netto, 1)}%</b>
            </div>
            <div class="progress-track">
              <div class="progress-fill" style="width:${pctNet.toFixed(1)}%"></div>
            </div>
            <div class="formula-chips">
              ${pb.batteria_extra_eur > 0 ? `<span class="f-chip">Fattura FV <b>${fmtEur(pb.investimento_base, 0)}</b></span><span class="f-chip accent-primary">Batteria <b>+${fmtEur(pb.batteria_extra_eur, 0)}</b></span>` : `<span class="f-chip">Fattura <b>${fmtEur(pb.investimento_lordo, 0)}</b></span>`}
              ${pb.bonus_tesla > 0 ? `<span class="f-chip accent-primary">${esc(bonus)} <b>−${fmtEur(pb.bonus_tesla, 0)}</b></span>` : ""}
              <span class="f-chip accent-primary">Detr. ${fmtNum(pb.detrazione_pct, 0)}% <b>−${fmtEur(pb.detrazione_totale, 0)}</b></span>
              <span class="f-chip accent-green">Costo netto <b>${fmtEur(pb.investimento_netto_fiscale, 0)}</b></span>
            </div>
          </div>
          <div class="hero-stats-wrap">
            ${showHeroFilter ? `
            <div class="hero-range-bar">
              <span class="hero-range-label">Periodo</span>
              <div class="hero-range-pills" role="group" aria-label="Filtro periodo riepilogo energia">
                <button type="button" class="hero-pill ${effHeroRange === "all" ? "active" : ""}" data-herorange="all">Tutto</button>
                <button type="button" class="hero-pill ${effHeroRange === "12m" ? "active" : ""}" data-herorange="12m">12m</button>
                ${pvYears.map((y) => `<button type="button" class="hero-pill ${effHeroRange === y ? "active" : ""}" data-herorange="${esc(y)}">${esc(y)}</button>`).join("")}
              </div>
            </div>` : ""}
            <div class="hero-stats-grid">
              ${prelStatHtml}
              <div class="hero-stat">
                <div class="hero-stat-label">Autosufficienza FV</div>
                <div class="hero-stat-value">${hm.ssPct !== null && hm.ssPct !== undefined ? `${fmtNum(hm.ssPct, 1)}%` : "—"}</div>
                <div class="hero-stat-sub">${esc(hm.ssSub)}</div>
              </div>
              <div class="hero-stat">
                <div class="hero-stat-label">Produzione Solare</div>
                <div class="hero-stat-value kpi-amber">${fmtNum(hm.solar, 0)} kWh</div>
                <div class="hero-stat-sub">Immessa ${esc(dist)}: ${fmtNum(hm.imm, 0)} kWh</div>
              </div>
              <div class="hero-stat">
                <div class="hero-stat-label">Autoconsumo</div>
                <div class="hero-stat-value kpi-primary">${fmtNum(hm.ac, 0)} kWh</div>
                <div class="hero-stat-sub">Valore: ${fmtEur(hm.acEur, 0)}</div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <div class="kpi-grid">
        <div class="kpi-card c-green">
          <div class="kpi-label">Beneficio cumulato FV (${s.pv_active_equiv_months > 0 ? `${fmtNum(s.pv_active_equiv_months, 1)} mesi` : `${s.pv_active_months} mesi`})</div>
          <div class="kpi-value kpi-green">${fmtEur(pb.beneficio_cumulato_con_stime, 0)}</div>
          <div class="split-bar" title="${acPct}% risparmio consumi evitati / ${gsePct}% incasso energia venduta (GSE)">
            <div class="split-ac" style="width:${acPct}%"></div>
            <div class="split-gse" style="width:${gsePct}%"></div>
          </div>
          <div class="split-legend">
            <span>${acPct}% risparmio</span>
            <span>${gsePct}% vendita GSE</span>
          </div>
          <div class="kpi-sub">${pb.sim_futuro_attivo ? `Proiezione futura: ${fmtEur(pb.beneficio_annuo_proiettato, 0)}/anno (reale: ${fmtEur(pb.beneficio_annuo_reale_recente, 0)}/anno)` : `Proiezione: ${fmtEur(pb.beneficio_annuo_proiettato, 0)}/anno`}</div>
        </div>
        <div class="kpi-card c-green">
          <div class="kpi-label">Risparmio consumi evitati</div>
          <div class="kpi-value kpi-green">${fmtEur(s.pv_risparmio_ac_eur, 0)}</div>
          <div class="kpi-sub">${useRealAc ? `${fmtNum(s.pv_autoconsumo_kwh, 0)} kWh · Prezzo reale mese/mese (bolletta${ph.ac_spread_eur_kwh != null ? ` + PUN/oneri +€${fmtNum(ph.ac_spread_eur_kwh, 3)}` : ""})` : `${fmtNum(s.pv_autoconsumo_kwh, 0)} kWh × €${fmtNum(cfg.tariffa_autoconsumo_eur_kwh, 2)}`}${(!useRealAc && s.pv_prezzo_marg_medio_kwh) ? `<br/>Media bollette: ~${fmtNum(s.pv_prezzo_marg_medio_kwh, 3)} €/kWh (attiva adattivo sotto)` : ""}</div>
        </div>
        <div class="kpi-card c-purple">
          <div class="kpi-label">Incasso energia venduta (${esc(gseLbl)})</div>
          <div class="kpi-value kpi-purple">${fmtEur(s.pv_gse_totale_eur, 0)}</div>
          <div class="kpi-sub">Conf. ${fmtEur(s.pv_gse_rid_reale_eur, 0)} (−${fmtEur(s.pv_gse_costi_annuali_eur, 2)} fee) · Stima ${fmtEur(s.pv_gse_rid_stime_eur, 0)}${useAdaptGse ? " (adattiva)" : ""}</div>
        </div>
        <div class="kpi-card c-amber">
          <div class="kpi-label">Bollette ${esc(forn)} (era FV · netto RAI)</div>
          <div class="kpi-value">${fmtEur(s.pv_unoenergy_energia_eur, 0)}</div>
          <div class="kpi-sub">Con RAI: ${fmtEur(s.pv_unoenergy_eur, 0)} · Saldo GSE−Energia: ${fmtSigned(s.pv_gse_totale_eur - s.pv_unoenergy_energia_eur, 0, " €")}</div>
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">Curva di rientro (Payback 15 anni)</h3>
              <div class="card-sub">Storico reale fino ad oggi + proiezione sul solo capitale residuo${pb.bonus_tesla > 0 ? ` · ${esc(bonus)}` : ""}</div>
            </div>
          </div>
          <div class="chart-box">${buildPaybackSvg(pb.cashflow_15y, pb.payback_netto_anni, pb.elapsed_years)}</div>
        </div>
        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">Benefici vs Spese mensili (era FV)</h3>
              <div class="card-sub">Autoconsumo risparmiato + GSE RID rispetto alle bollette ${esc(forn)}</div>
            </div>
            ${pvYears.length > 1 || pvRows.length > 12 ? `
            <div class="btn-group">
              <button type="button" data-benrange="12m" class="${state.benefitsRange === "12m" ? "active" : ""}">12 mesi</button>
              ${pvYears.map((y) => `<button type="button" data-benrange="${esc(y)}" class="${state.benefitsRange === y ? "active" : ""}">${esc(y)}</button>`).join("")}
              ${pvRows.length > 12 ? `<button type="button" data-benrange="all" class="${state.benefitsRange === "all" ? "active" : ""}">Tutto</button>` : ""}
            </div>` : ""}
          </div>
          <div class="chart-box">${buildBenefitsBarSvg(benRows)}</div>
        </div>
      </div>

      ${alerts.length ? (() => {
        const groups = [
          { key: "gse", title: "GSE RID", uploadKind: "gse", uploadLabel: "Carica GSE ↗" },
          { key: "unoenergy", title: forn, uploadKind: "unoenergy", uploadLabel: "Carica PDF ↗" },
          { key: "asm", title: dist, uploadKind: "asm", uploadLabel: "Carica CSV ↗" },
        ]
          .map((g) => ({
            ...g,
            items: alerts.filter((a) => (a.source || (a.type.startsWith("asm") ? "asm" : (a.type.startsWith("uno") ? "unoenergy" : "gse"))) === g.key),
          }))
          .filter((g) => g.items.length > 0);
        return `
      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">Dati mancanti rilevati (${alerts.length})</h3>
            <div class="card-sub">Divisi per fonte · clicca una riga per aggiornare il mese oppure usa il pulsante di upload</div>
          </div>
        </div>
        <div class="alerts-groups">
          ${groups.map((g) => `
            <div class="alert-group">
              <div class="alert-group-head">
                <div class="alert-group-title-wrap">
                  <span class="alert-group-title">${esc(g.title)}</span>
                  <span class="badge badge-muted">${g.items.length}</span>
                </div>
                <button class="alert-upload-link" data-goto-upload="${g.uploadKind}">${esc(g.uploadLabel)}</button>
              </div>
              <div class="alert-rows">
                ${g.items.map((a) => `
                  <button class="alert-row ${esc(a.severity)}" data-alert-type="${esc(a.type)}" data-alert-month="${esc(a.month)}" title="${esc(a.message)}">
                    <div class="alert-row-main">
                      <div class="alert-row-top">
                        <span class="alert-row-month">${fmtMonth(a.month)}</span>
                        ${a.status ? `<span class="alert-tag">${esc(a.status)}</span>` : ""}
                      </div>
                      <div class="alert-row-sub">${esc(a.short || a.message)}</div>
                    </div>
                    ${a.meta ? `<span class="alert-row-meta">${esc(a.meta)}</span>` : ""}
                  </button>`).join("")}
              </div>
            </div>`).join("")}
        </div>
      </div>`;
      })() : ""}

      ${batt.has_data ? `
      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">Rendimento &amp; Valore Batteria</h3>
            <div class="card-sub">Calcolato sui flussi reali carica/scarica dell'accumulo (valore netto = scarica × tariffa acquisto − carica × prezzo vendita GSE)</div>
          </div>
          ${batt.efficiency_pct !== null ? `<span class="badge badge-ok">Efficienza ${fmtNum(batt.efficiency_pct, 1)}%</span>` : ""}
        </div>
        <div class="battery-grid">
          <div class="hero-stat">
            <div class="hero-stat-label">Energia scaricata</div>
            <div class="hero-stat-value kpi-green">${fmtNum(batt.batt_out_kwh, 0)} kWh</div>
            <div class="hero-stat-sub">Caricata: ${fmtNum(batt.batt_in_kwh, 0)} kWh</div>
          </div>
          <div class="hero-stat">
            <div class="hero-stat-label">Efficienza round-trip</div>
            <div class="hero-stat-value">${batt.efficiency_pct !== null ? `${fmtNum(batt.efficiency_pct, 1)}%` : "—"}</div>
            <div class="hero-stat-sub">${batt.cicli_equivalenti !== null ? `~${fmtNum(batt.cicli_equivalenti, 1)} cicli equiv.` : "Imposta kWh accumulo"}</div>
          </div>
          <div class="hero-stat">
            <div class="hero-stat-label">Valore netto accumulo</div>
            <div class="hero-stat-value kpi-primary">${fmtEur(batt.gain_cumulato_eur, 0)}</div>
            <div class="hero-stat-sub">Proiezione: ${fmtEur(batt.gain_annuo_proiettato_eur, 0)}/anno</div>
          </div>
          ${batt.costo_batteria_eur > 0 ? `
          <div class="hero-stat">
            <div class="hero-stat-label">Payback solo batteria</div>
            <div class="hero-stat-value kpi-amber">${(batt.payback_cassa_anni ?? batt.payback_netto_semplice_anni) !== null ? `${fmtNum(batt.payback_cassa_anni ?? batt.payback_netto_semplice_anni, 1)} anni` : "—"}</div>
            <div class="hero-stat-sub">${batt.payback_cassa_raggiunto ? "<b>✓ Ammortizzata</b> · " : ""}Cassa IRPEF ${pb.detrazione_anni}a · Netto ${batt.payback_netto_semplice_anni !== null ? `${fmtNum(batt.payback_netto_semplice_anni, 1)}a` : "—"} · Lordo ${batt.payback_lordo_anni !== null ? `${fmtNum(batt.payback_lordo_anni, 1)}a` : "—"} (${batt.costo_batteria_incluso === false ? "aggiunta al totale" : "già nel totale"})</div>
          </div>` : `
          <div class="hero-stat">
            <div class="hero-stat-label">Payback solo batteria</div>
            <div class="hero-stat-value dim">—</div>
            <div class="hero-stat-sub">Inserisci il costo in Impostazioni</div>
          </div>`}
        </div>
      </div>` : ""}

      ${(cer.status === "eligible" && !cerDismissed) ? `
      <div class="cer-promo-card">
        <div class="cer-promo-head">
          <div>
            <span class="badge badge-ok" style="margin-bottom:6px;display:inline-flex">Requisiti produttore soddisfatti</span>
            <h3 class="cer-promo-title">🌱 Il tuo impianto ha i requisiti per aderire a CER Carbon Zero</h3>
          </div>
          <button type="button" class="btn btn-icon cer-dismiss-btn" id="btn-dismiss-cer" title="Nascondi questo avviso">✕</button>
        </div>
        <div class="cer-checks">
          ${(cer.checks || []).map((c) => `
            <span class="cer-check-pill ${c.ok === true ? "ok" : (c.ok === false ? "fail" : "pending")}">
              ${c.ok === true ? "✓" : (c.ok === false ? "✕" : "•")} ${esc(c.label)}
            </span>`).join("")}
          <span class="cer-check-pill area">${cer.priority_area ? "★ Area prioritaria Nord-Ovest" : "Tutta Italia · cabina primaria su richiesta"}</span>
        </div>
        <p class="cer-promo-text">
          ${cer.imm_kwh > 0 ? `Immetti già <b>${fmtNum(cer.imm_kwh, 0)} kWh</b> in rete: ` : ""}puoi sommare l'incentivo CER al tuo Ritiro Dedicato GSE senza cambiare fornitore né investire nulla. <b>Vantaggio SolarBill:</b> aderendo dall'app hai <b>12 mesi di adesione scontati</b> — quota a zero fino al <b>${esc(cer.free_until || "31/12/2027")}</b> (dal 2028 trattenuta solo dagli incentivi maturati).
        </p>
        <div class="cer-promo-actions">
          <a class="btn cer-cta-btn" href="${esc(cer.url || "https://carbonzero.odoo.com/aderire?utm_source=solarbill")}" target="_blank" rel="noopener noreferrer">Aderisci alla CER →</a>
          <span class="cer-promo-note">Soggetto a verifica della cabina primaria tramite codice POD.</span>
        </div>
      </div>` : ""}

      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">Simulatore parametri economici</h3>
            <div class="card-sub">Detrazione ${fmtNum(pb.detrazione_pct, 0)}% sul totale lordo (<b>${fmtEur(pb.detrazione_annua, 0)}/anno</b> × ${pb.detrazione_anni} anni) · Ripagato lordo: <b>${fmtNum(pb.pct_ripagato_lordo, 1)}%</b></div>
          </div>
        </div>
        <form id="config-form">
          <div class="params-bar">
            <label>Investimento lordo (€)
              <input type="number" step="50" id="cfg-inv" value="${cfg.investimento_eur}" />
            </label>
            <label>${esc(bonus)} (€)
              <input type="number" step="50" id="cfg-bonus" value="${cfg.bonus_tesla_eur}" />
            </label>
            <label>Detrazione fiscale (%)
              <input type="number" step="1" id="cfg-det-pct" value="${cfg.detrazione_pct}" />
            </label>
            <label>Anni detrazione
              <input type="number" step="1" id="cfg-det-anni" value="${cfg.detrazione_anni}" />
            </label>
            <label>Costo annuale GSE (€)
              <input type="number" step="0.01" id="cfg-gse-fee" value="${cfg.costo_annuale_gse_eur}" />
            </label>
            <div class="params-submit-cell" style="justify-content:flex-end">
              <button type="submit" class="btn btn-primary">Salva e aggiorna</button>
            </div>
          </div>
          <div class="sim-future-box">
            <div class="sim-future-head">
              <div>
                <div class="sim-future-title">Scenario prezzi futuri (What-If · solo da oggi in avanti)</div>
                <div class="sim-future-note">Lo storico passato è sempre calcolato automaticamente dai prezzi reali di ciascun mese (bollette, GSE e storico HA) e non viene mai riscritto. Compila questi campi solo per simulare prezzi futuri sugli anni residui (vuoto = ritmo reale).</div>
              </div>
              ${pb.sim_futuro_attivo ? `<button type="button" id="btn-reset-sim-future" class="btn btn-secondary btn-sm">Ripristina auto</button>` : ""}
            </div>
            <div class="sim-future-grid">
              <label>Autoconsumo futuro (€/kWh)
                <input type="number" step="0.001" min="0" id="cfg-sim-ac-fut" value="${cfg.sim_ac_futuro_eur_kwh ?? ""}" placeholder="${pb.recent_ac_price_eff != null ? `Auto (~${fmtNum(pb.recent_ac_price_eff, 3)} €/kWh reali)` : "Auto (ritmo reale)"}" />
              </label>
              <label>Vendita GSE futura (€/kWh)
                <input type="number" step="0.001" min="0" id="cfg-sim-gse-fut" value="${cfg.sim_gse_futuro_eur_kwh ?? ""}" placeholder="${pb.recent_gse_price_eff != null ? `Auto (~${fmtNum(pb.recent_gse_price_eff, 3)} €/kWh reali)` : "Auto (ritmo reale)"}" />
              </label>
            </div>
          </div>
          <div class="sim-toggles">
            <label class="checkbox-label">
              <input type="checkbox" id="cfg-cer" ${cfg.includi_cer ? "checked" : ""} />
              <span>Includi incentivi CER</span>
            </label>
          </div>
          <details class="fallback-details">
            <summary>Opzioni avanzate · Prezzi di fallback (usati solo se mancano bollette e sensori HA)</summary>
            <div class="fallback-body">
              <div class="sim-future-grid">
                <label>Fallback autoconsumo (€/kWh)
                  <input type="number" step="0.001" id="cfg-ac" value="${cfg.tariffa_autoconsumo_eur_kwh}" />
                </label>
                <label>Fallback stima GSE (€/kWh)
                  <input type="number" step="0.001" id="cfg-gse-est" value="${cfg.prezzo_gse_stima_eur_kwh}" />
                </label>
              </div>
              <div class="sim-toggles" style="margin-top:0;padding-top:0;border-top:none">
                <label class="checkbox-label">
                  <input type="checkbox" id="cfg-use-real-ac" ${useRealAc ? "checked" : ""} />
                  <span>Autoconsumo adattivo mese/mese (<b>bolletta reale → PUN + oneri → fallback</b>)</span>
                </label>
                <label class="checkbox-label">
                  <input type="checkbox" id="cfg-use-adapt-gse" ${useAdaptGse ? "checked" : ""} />
                  <span>Stima GSE adattiva mese/mese (<b>compenso orario HA → Prezzo Zonale/PUN → ultimo GSE</b>)</span>
                </label>
              </div>
            </div>
          </details>
        </form>
      </div>

      ${cfg.mostra_stats_maintainer ? (() => {
        const ps = state.projectStats || {};
        const updBadge = ps.error
          ? `<span class="badge badge-warn">Errore rete</span>`
          : (ps.update_available
            ? `<span class="badge badge-warn">↑ Disponibile ${esc(ps.latest_tag || ps.latest_version)}</span>`
            : (ps.latest_tag
              ? `<span class="badge badge-ok">✓ Aggiornata (${esc(ps.latest_tag)})</span>`
              : `<span class="badge badge-muted">${state.projectStatsLoading ? "Caricamento…" : "Verifica…"}</span>`));
        return `
      <div class="card maintainer-card">
        <div class="card-header">
          <div>
            <h3 class="card-title">📊 Statistiche Progetto GitHub (Maintainer)</h3>
            <div class="card-sub">Visibile solo perché attivato in Impostazioni · <code>ghcr.io</code> conta insieme nuove installazioni e aggiornamenti (pull)</div>
          </div>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            ${updBadge}
            <button type="button" id="btn-set-dl-baseline" class="btn btn-secondary btn-sm" title="Salva i contatori attuali come zero di partenza per contare solo i nuovi download">Fissa baseline</button>
            ${(ps.baseline_total || 0) > 0 ? `<button type="button" id="btn-reset-dl-baseline" class="btn btn-secondary btn-sm" title="Azzera baseline locale">Reset</button>` : ""}
            <button type="button" id="btn-refresh-proj-stats" class="btn btn-secondary btn-sm">${state.projectStatsLoading ? "Aggiorno…" : "Aggiorna"}</button>
          </div>
        </div>
        <div class="battery-grid">
          <div class="hero-stat">
            ${(ps.baseline_total || 0) > 0 ? `
              <div class="hero-stat-label">Nuovi download (dal ${esc(ps.baseline_at || "baseline")})</div>
              <div class="hero-stat-value kpi-green">+${ps.downloads_net_total != null ? fmtNum(ps.downloads_net_total, 0) : "—"}</div>
              <div class="hero-stat-sub">amd64: +${ps.downloads_net_amd64 != null ? fmtNum(ps.downloads_net_amd64, 0) : "—"} · aarch64: +${ps.downloads_net_aarch64 != null ? fmtNum(ps.downloads_net_aarch64, 0) : "—"} · Tot GHCR: ${ps.downloads_total != null ? fmtNum(ps.downloads_total, 0) : "—"}</div>
            ` : `
              <div class="hero-stat-label">Download &amp; Update (ghcr.io)</div>
              <div class="hero-stat-value kpi-primary">${ps.downloads_total != null ? fmtNum(ps.downloads_total, 0) : "—"}</div>
              <div class="hero-stat-sub">amd64: ${ps.downloads_amd64 != null ? fmtNum(ps.downloads_amd64, 0) : "—"} · aarch64: ${ps.downloads_aarch64 != null ? fmtNum(ps.downloads_aarch64, 0) : "—"}</div>
            `}
          </div>
          <div class="hero-stat">
            <div class="hero-stat-label">Versione installata</div>
            <div class="hero-stat-value">${ps.installed_version ? `v${esc(ps.installed_version)}` : "—"}</div>
            <div class="hero-stat-sub">Ultima GitHub: ${esc(ps.latest_tag || "—")}</div>
          </div>
          <div class="hero-stat">
            <div class="hero-stat-label">Community GitHub</div>
            <div class="hero-stat-value kpi-amber">${ps.stars != null ? `${fmtNum(ps.stars, 0)} ★` : "—"}</div>
            <div class="hero-stat-sub">Fork: ${ps.forks != null ? fmtNum(ps.forks, 0) : "—"} · Issues: ${ps.open_issues != null ? fmtNum(ps.open_issues, 0) : "—"}</div>
          </div>
          <div class="hero-stat">
            <div class="hero-stat-label">Aggiornato alle</div>
            <div class="hero-stat-value">${esc(ps.fetched_at || "—")}</div>
            <div class="hero-stat-sub">Cache 15 min</div>
          </div>
        </div>
        <div class="maintainer-links">
          <a class="btn btn-secondary btn-sm" href="${esc(ps.packages_amd64_url || "https://github.com/platini76/solarbill-ha/pkgs/container/solarbill-amd64")}" target="_blank" rel="noopener noreferrer">Packages amd64 ↗</a>
          <a class="btn btn-secondary btn-sm" href="${esc(ps.packages_aarch64_url || "https://github.com/platini76/solarbill-ha/pkgs/container/solarbill-aarch64")}" target="_blank" rel="noopener noreferrer">Packages aarch64 ↗</a>
          <a class="btn btn-secondary btn-sm" href="${esc(ps.traffic_url || "https://github.com/platini76/solarbill-ha/graphs/traffic")}" target="_blank" rel="noopener noreferrer">Traffic &amp; Clones (14gg) ↗</a>
          <a class="btn btn-secondary btn-sm" href="${esc(ps.releases_url || "https://github.com/platini76/solarbill-ha/releases")}" target="_blank" rel="noopener noreferrer">Releases ↗</a>
        </div>
      </div>`;
      })() : ""}
    `;
  }

  // ---------------- TAB 2: MONTHLY TABLE ----------------
  function renderMonthly() {
    const { forn, dist, meter, inv } = getLabels();
    const availYears = state.data.summary?.available_years || [];
    let rows = state.data.months;
    if (state.yearFilter === "pv") {
      rows = rows.filter((m) => m.is_pv_era);
    } else if (state.yearFilter !== "all") {
      rows = rows.filter((m) => m.month.startsWith(`${state.yearFilter}-`));
    }
    const useFull = state.haMode === "full";

    const sum = (fn) => rows.reduce((acc, m) => acc + (Number(fn(m)) || 0), 0);
    const shP = (m) => useFull ? m.shelly_prelievo_full : m.shelly_prelievo;
    const teP = (m) => useFull ? m.tesla_prelievo_full : m.tesla_prelievo;
    const shI = (m) => useFull ? m.shelly_immissione_full : m.shelly_immissione;
    const teI = (m) => useFull ? m.tesla_immissione_full : m.tesla_immissione;

    return `
      <div class="card">
        <div class="toolbar">
          <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center">
            <div class="btn-group">
              <button data-year="pv" class="${state.yearFilter === "pv" ? "active" : ""}" title="Solo mesi dall'attivazione FV (${esc(state.data.config?.data_attivazione || "")})">Era FV</button>
              ${availYears.map((y) => `<button data-year="${esc(y)}" class="${state.yearFilter === y ? "active" : ""}">${esc(y)}</button>`).join("")}
              <button data-year="all" class="${state.yearFilter === "all" ? "active" : ""}">Tutti</button>
            </div>
            <div class="btn-group">
              <button data-hamode="matched" class="${!useFull ? "active" : ""}" title="Somma HA esattamente sui soli giorni presenti nei CSV ${esc(dist)}">Giorni ${esc(dist)} (equo)</button>
              <button data-hamode="full" class="${useFull ? "active" : ""}" title="Mostra il mese solare intero da Home Assistant">Mese intero HA</button>
            </div>
          </div>
          <div class="card-sub">I valori <span class="est">in arancione corsivo</span> sono stimati (es. pagamenti GSE non ancora inseriti).</div>
        </div>

        <div class="table-wrap">
          <table>
            <thead>
              <tr class="group-row">
                <th class="left"></th>
                <th colspan="2" class="grp-uno">${esc(forn)}</th>
                <th colspan="4" class="grp-prel">Prelievo (kWh)</th>
                <th colspan="2" class="grp-pv">Solare HA</th>
                <th colspan="4" class="grp-imm">Immissione (kWh)</th>
                <th colspan="4" class="grp-gse">GSE / Compenso</th>
                <th colspan="3" class="grp-ben">Bilancio (€)</th>
              </tr>
              <tr>
                <th class="left">Mese</th>
                <th class="grp-uno">Bolletta €</th>
                <th>kWh</th>
                <th class="grp-prel">${esc(dist)}</th>
                <th>${esc(meter)}</th>
                <th>${esc(inv)}</th>
                <th>Δ M</th>
                <th class="grp-pv">Prod.</th>
                <th>Autoc.</th>
                <th class="grp-imm">${esc(dist)}</th>
                <th>${esc(meter)}</th>
                <th>${esc(inv)}</th>
                <th>Δ M</th>
                <th class="grp-gse">Netta</th>
                <th>GSE €</th>
                <th>€/kWh</th>
                <th>HA €</th>
                <th class="grp-ben">Risp. €</th>
                <th>Benef.</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              ${rows.map((m) => {
                const dp = (shP(m) !== null && m.asm_prelievo !== null) ? (shP(m) - m.asm_prelievo) : null;
                const di = (shI(m) !== null && m.asm_immissione !== null) ? (shI(m) - m.asm_immissione) : null;
                const unoNet = m.unoenergy_energia_eur ?? m.unoenergy_eur;
                return `
                  <tr>
                    <td class="left"><b>${fmtMonth(m.month)}</b>${m.is_partial_asm_prel ? ` <span class="badge badge-warn" title="Giorni ${esc(dist)}: ${m.asm_days_prel}/${m.days_in_month}">${m.asm_days_prel}g</span>` : ""}</td>
                    <td class="grp-uno" title="${m.unoenergy_fattura_num ? `Fatt. ${esc(m.unoenergy_fattura_num)}${m.unoenergy_prezzo_marg_kwh ? ` · Marg. ${fmtNum(m.unoenergy_prezzo_marg_kwh, 3)} €/kWh` : ""}` : ""}">${unoNet !== null ? `${fmtEur(unoNet)}${m.unoenergy_bimestrale ? ' <span class="dim" title="Bimestrale">bim</span>' : ""}${m.unoenergy_canone_rai_eur > 0 ? `<div class="dim" style="font-size:10px">con RAI ${fmtEur(m.unoenergy_eur, 0)}</div>` : ""}` : '<span class="dim">—</span>'}</td>
                    <td>${m.unoenergy_kwh !== null ? fmtNum(m.unoenergy_kwh, 0) : '<span class="dim">—</span>'}</td>
                    <td class="grp-prel"><b>${fmtNum(m.asm_prelievo, 1)}</b></td>
                    <td>${fmtNum(shP(m), 1)}</td>
                    <td class="dim">${fmtNum(teP(m), 1)}</td>
                    <td class="${dp !== null ? (Math.abs(dp) > 20 ? "neg" : "dim") : "dim"}">${dp !== null ? fmtSigned(dp, 1) : "—"}</td>
                    <td class="grp-pv">${fmtNum(m.tesla_solar, 0)}</td>
                    <td>${fmtNum(m.autoconsumo_kwh, 0)}</td>
                    <td class="grp-imm"><b>${fmtNum(m.asm_immissione, 1)}</b></td>
                    <td>${fmtNum(shI(m), 1)}</td>
                    <td class="dim">${fmtNum(teI(m), 1)}</td>
                    <td class="${di !== null ? "pos" : "dim"}">${di !== null ? fmtSigned(di, 1) : "—"}</td>
                    <td class="grp-gse" title="${m.gse_picco_kw ? `Picco immesso: ${fmtNum(m.gse_picco_kw, 3)} kW · Acq: ${esc(m.gse_data_acquisizione)}` : ""}">${fmtNum(m.gse_energia_netta, 1)}${(m.gse_stato_misura || "").toLowerCase() === "assente" ? ' <span class="badge badge-warn" style="font-size:9px;padding:1px 5px">Assente</span>' : ""}</td>
                    <td class="${m.gse_rid_estimated ? "est" : ""}" title="${m.gse_rid_estimated ? `Stimato via ${esc(m.gse_est_source || "stima fissa")}: ${m.gse_euro_kwh !== null ? `${fmtNum(m.gse_euro_kwh, 4)} €/kWh` : "—"}` : (m.gse_data_valuta ? `Pag. ${esc(m.gse_data_valuta)} · Doc ${esc(m.gse_numero_documento)} (${esc(m.gse_stato_pagamento)})` : "")}">${m.gse_rid_eur !== null ? fmtEur(m.gse_rid_eur) : "—"}${m.gse_costo_annuale_eur ? `<div class="neg" style="font-size:10px">-${fmtEur(m.gse_costo_annuale_eur)}</div>` : (m.gse_data_valuta ? `<div class="dim" style="font-size:10px">${esc(m.gse_data_valuta)}</div>` : (m.gse_rid_estimated && m.gse_est_source && m.gse_est_source !== "stima fissa" ? `<div class="dim" style="font-size:9.5px">${esc(m.gse_est_source)}</div>` : ""))}</td>
                    <td class="dim">${m.gse_euro_kwh !== null ? fmtNum(m.gse_euro_kwh, 3) : "—"}</td>
                    <td class="dim">${fmtEur(m.ha_comp_eur, 0)}</td>
                    <td class="grp-ben" title="${m.tariffa_ac_eff_eur_kwh ? `${fmtNum(m.autoconsumo_kwh, 0)} kWh × €${fmtNum(m.tariffa_ac_eff_eur_kwh, 4)}/kWh (${esc(m.tariffa_ac_source || "fissa")})` : ""}">${m.risparmio_autoconsumo_eur ? fmtEur(m.risparmio_autoconsumo_eur, 0) : '<span class="dim">—</span>'}${m.tariffa_ac_source && m.tariffa_ac_source !== "fissa" ? `<div class="dim" style="font-size:9.5px">${esc(m.tariffa_ac_source)}</div>` : ""}</td>
                    <td class="${m.beneficio_totale_eur > 0 ? "pos" : "dim"}"><b>${fmtEur(m.beneficio_totale_eur, 0)}</b></td>
                    <td><button class="btn btn-sm" data-edit-month="${m.month}">Modifica</button></td>
                  </tr>`;
              }).join("")}
              <tr class="total-row">
                <td class="left">TOTALE (${rows.length} mesi)</td>
                <td class="grp-uno">${(() => {
                  const totUnoNet = sum((m) => m.unoenergy_energia_eur ?? m.unoenergy_eur);
                  const totUnoRai = sum((m) => m.unoenergy_canone_rai_eur);
                  const totUnoGross = sum((m) => m.unoenergy_eur);
                  return `${fmtEur(totUnoNet, 2)}${totUnoRai > 0 ? `<div class="dim" style="font-size:10px">con RAI ${fmtEur(totUnoGross, 2)}</div>` : ""}`;
                })()}</td>
                <td>${fmtNum(sum((m) => m.unoenergy_kwh), 0)}</td>
                <td class="grp-prel">${fmtNum(sum((m) => m.asm_prelievo), 1)}</td>
                <td>${fmtNum(sum(shP), 1)}</td>
                <td>${fmtNum(sum(teP), 1)}</td>
                <td>${fmtSigned(sum(shP) - sum((m) => m.asm_prelievo), 1)}</td>
                <td class="grp-pv">${fmtNum(sum((m) => m.tesla_solar), 0)}</td>
                <td>${fmtNum(sum((m) => m.autoconsumo_kwh), 0)}</td>
                <td class="grp-imm">${fmtNum(sum((m) => m.asm_immissione), 1)}</td>
                <td>${fmtNum(sum(shI), 1)}</td>
                <td>${fmtNum(sum(teI), 1)}</td>
                <td>${fmtSigned(sum(shI) - sum((m) => m.asm_immissione), 1)}</td>
                <td class="grp-gse">${fmtNum(sum((m) => m.gse_energia_netta), 1)}</td>
                <td>${fmtEur(sum((m) => m.gse_rid_eur), 2)}</td>
                <td>—</td>
                <td>${fmtEur(sum((m) => m.ha_comp_eur), 0)}</td>
                <td class="grp-ben">${fmtEur(sum((m) => m.risparmio_autoconsumo_eur), 0)}</td>
                <td class="pos">${fmtEur(sum((m) => m.beneficio_totale_eur), 0)}</td>
                <td></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>`;
  }

  // ---------------- TAB 3: DIFF & DIAGNOSTICS ----------------
  function renderDiff() {
    const { forn, dist, meter, inv } = getLabels();
    const allMonths = state.data.months;
    const immRows = allMonths.filter((m) => (m.asm_immissione || 0) > 0 || (m.shelly_immissione || 0) > 0);
    const drill = state.data.daily_drill || [];
    const anomPrel = state.data.anomalies?.prelievo || [];
    const anomImm = state.data.anomalies?.immissione || [];
    const diags = state.data.diagnostics || [];
    const nAlerts = diags.filter((d) => d.severity === "alert").length;
    const nWarns = diags.filter((d) => d.severity === "warning").length;
    const nIssues = nAlerts + nWarns;
    const badgeCls = nAlerts > 0 ? "badge-err" : (nWarns > 0 ? "badge-warn" : "badge-ok");
    const badgeTxt = nIssues === 0 ? "Nessuna anomalia" : `${nIssues} avvis${nIssues === 1 ? "o" : "i"} rilevat${nIssues === 1 ? "o" : "i"}`;
    const fasce = state.data.summary?.fasce_arera || {};

    return `
      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">Diagnostica automatica</h3>
            <div class="card-sub">Analisi ricalcolata in tempo reale dai dati ${esc(dist)}, Home Assistant, GSE e bollette ${esc(forn)}</div>
          </div>
          <span class="badge ${badgeCls}">${badgeTxt}</span>
        </div>
        <div class="diag-grid">
          ${diags.length ? diags.map((d) => `
            <div class="diag-item diag-${esc(d.severity)}">
              <div class="diag-head">
                <span class="diag-title">${esc(d.title)}</span>
                <span class="diag-metric">${esc(d.metric)}</span>
              </div>
              <div class="diag-detail">${esc(d.detail)}</div>
            </div>`).join("") : `<div class="dim">Nessun dato sufficiente per eseguire i controlli automatici.</div>`}
        </div>
      </div>

      ${(fasce.has_prel || fasce.has_imm) ? `
      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">Ripartizione fasce ARERA (era FV)</h3>
            <div class="card-sub">Calcolata dai CSV quartorari ${esc(dist)} (festivi e domeniche in F3)</div>
          </div>
        </div>
        ${fasce.has_prel ? `
        <div class="fasce-row">
          <div class="fasce-meta">
            <b>Prelievo</b>
            <span class="dim">F1 ${fmtNum(fasce.prel.f1_pct, 1)}% (${fmtNum(fasce.prel.f1, 0)} kWh) · F2 ${fmtNum(fasce.prel.f2_pct, 1)}% (${fmtNum(fasce.prel.f2, 0)} kWh) · F3 ${fmtNum(fasce.prel.f3_pct, 1)}% (${fmtNum(fasce.prel.f3, 0)} kWh)</span>
          </div>
          <div class="fasce-bar">
            <div class="f-seg-1" style="width:${fasce.prel.f1_pct}%"></div>
            <div class="f-seg-2" style="width:${fasce.prel.f2_pct}%"></div>
            <div class="f-seg-3" style="width:${fasce.prel.f3_pct}%"></div>
          </div>
        </div>` : ""}
        ${fasce.has_imm ? `
        <div class="fasce-row">
          <div class="fasce-meta">
            <b>Immissione</b>
            <span class="dim">F1 ${fmtNum(fasce.imm.f1_pct, 1)}% (${fmtNum(fasce.imm.f1, 0)} kWh) · F2 ${fmtNum(fasce.imm.f2_pct, 1)}% (${fmtNum(fasce.imm.f2, 0)} kWh) · F3 ${fmtNum(fasce.imm.f3_pct, 1)}% (${fmtNum(fasce.imm.f3, 0)} kWh)</span>
          </div>
          <div class="fasce-bar">
            <div class="f-seg-1" style="width:${fasce.imm.f1_pct}%"></div>
            <div class="f-seg-2" style="width:${fasce.imm.f2_pct}%"></div>
            <div class="f-seg-3" style="width:${fasce.imm.f3_pct}%"></div>
          </div>
        </div>` : ""}
        <div class="chart-legend" style="margin-top:6px">
          <span class="legend-item"><span class="swatch" style="background:var(--amber)"></span>F1 (Lun–Ven 8–19)</span>
          <span class="legend-item"><span class="swatch" style="background:var(--primary)"></span>F2 (Lun–Ven 7–8/19–23, Sab 7–23)</span>
          <span class="legend-item"><span class="swatch" style="background:var(--green)"></span>F3 (Notti, Dom, Festivi)</span>
        </div>
        ${fasce.hint ? `<div class="fasce-hint">${esc(fasce.hint)}</div>` : ""}
      </div>` : ""}

      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">Prelievo mensile: ${esc(dist)} vs ${esc(meter)} vs ${esc(inv)}</h3>
              <div class="card-sub">Allineato esattamente ai giorni presenti nei CSV ${esc(dist)}</div>
            </div>
          </div>
          <div class="chart-box">
            ${buildGroupedBarSvg(allMonths, [
              { key: "asm_prelievo", label: dist, color: "var(--amber)" },
              { key: "shelly_prelievo", label: `${meter} HA`, color: "var(--primary)" },
              { key: "tesla_prelievo", label: `${inv} HA`, color: "var(--cyan)" },
            ])}
          </div>
        </div>
        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">Immissione mensile: ${esc(dist)} vs ${esc(meter)} vs ${esc(inv)}</h3>
              <div class="card-sub">Allineato esattamente ai giorni presenti nei CSV ${esc(dist)}</div>
            </div>
          </div>
          <div class="chart-box">
            ${buildGroupedBarSvg(immRows, [
              { key: "asm_immissione", label: dist, color: "var(--amber)" },
              { key: "shelly_immissione", label: `${meter} HA`, color: "var(--green)" },
              { key: "tesla_immissione", label: `${inv} HA`, color: "var(--purple)" },
            ])}
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">Dettaglio giornaliero (Drill-down)</h3>
            <div class="card-sub">Confronto giorno per giorno e ripartizione fasce ARERA F1 / F2 / F3 dai CSV ${esc(dist)}</div>
          </div>
          <select id="drill-month-select" style="width:170px">
            ${allMonths.map((m) => `<option value="${m.month}" ${m.month === state.drillMonth ? "selected" : ""}>${fmtMonth(m.month)}</option>`).join("")}
          </select>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th class="left">Data</th>
                <th>Prel. ${esc(dist)}</th>
                <th>Prel. ${esc(meter)}</th>
                <th>Prel. ${esc(inv)}</th>
                <th>Δ Prel.</th>
                <th>Imm. ${esc(dist)}</th>
                <th>Imm. ${esc(meter)}</th>
                <th>Imm. ${esc(inv)}</th>
                <th>Δ Imm.</th>
                <th>Solare HA</th>
                <th>F1 / F2 / F3</th>
              </tr>
            </thead>
            <tbody>
              ${drill.length ? drill.map((d) => `
                <tr>
                  <td class="left"><b>${d.date}</b></td>
                  <td>${fmtNum(d.asm_prelievo, 3)}</td>
                  <td>${fmtNum(d.shelly_prelievo, 3)}</td>
                  <td class="dim">${fmtNum(d.tesla_prelievo, 3)}</td>
                  <td class="${d.diff_prel !== null && Math.abs(d.diff_prel) > 1.5 ? "neg" : "dim"}">${fmtSigned(d.diff_prel, 3)}</td>
                  <td>${fmtNum(d.asm_immissione, 3)}</td>
                  <td>${fmtNum(d.shelly_immissione, 3)}</td>
                  <td class="dim">${fmtNum(d.tesla_immissione, 3)}</td>
                  <td class="${d.diff_imm !== null ? "pos" : "dim"}">${fmtSigned(d.diff_imm, 3)}</td>
                  <td>${fmtNum(d.tesla_solar, 2)}</td>
                  <td class="dim">${d.f1_prel !== null ? `${fmtNum(d.f1_prel, 2)} / ${fmtNum(d.f2_prel, 2)} / ${fmtNum(d.f3_prel, 2)}` : "—"}</td>
                </tr>`).join("") : `<tr><td colspan="11" class="left dim">Seleziona un mese per caricare il dettaglio giornaliero.</td></tr>`}
            </tbody>
          </table>
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <h3 class="card-title" style="margin-bottom:10px">Top 10 scostamenti giornalieri — Prelievo</h3>
          <div class="table-wrap"><table>
            <thead><tr><th class="left">Data</th><th>${esc(dist)}</th><th>${esc(meter)}</th><th>${esc(inv)}</th><th>Δ ${esc(meter)}−${esc(dist)}</th></tr></thead>
            <tbody>${anomPrel.length ? anomPrel.map((a) => `<tr><td class="left">${a.date}</td><td>${fmtNum(a.asm, 3)}</td><td>${fmtNum(a.shelly, 3)}</td><td class="dim">${fmtNum(a.tesla, 3)}</td><td class="${a.diff < 0 ? "neg" : "pos"}">${fmtSigned(a.diff, 3)}</td></tr>`).join("") : `<tr><td colspan="5" class="left dim">Nessun dato disponibile.</td></tr>`}</tbody>
          </table></div>
        </div>
        <div class="card">
          <h3 class="card-title" style="margin-bottom:10px">Top 10 scostamenti giornalieri — Immissione</h3>
          <div class="table-wrap"><table>
            <thead><tr><th class="left">Data</th><th>${esc(dist)}</th><th>${esc(meter)}</th><th>${esc(inv)}</th><th>Δ ${esc(meter)}−${esc(dist)}</th></tr></thead>
            <tbody>${anomImm.length ? anomImm.map((a) => `<tr><td class="left">${a.date}</td><td>${fmtNum(a.asm, 3)}</td><td>${fmtNum(a.shelly, 3)}</td><td class="dim">${fmtNum(a.tesla, 3)}</td><td class="pos">${fmtSigned(a.diff, 3)}</td></tr>`).join("") : `<tr><td colspan="5" class="left dim">Nessun dato disponibile.</td></tr>`}</tbody>
          </table></div>
        </div>
      </div>`;
  }

  // ---------------- TAB 4: UPLOAD ----------------
  function renderUpload() {
    const { forn, dist } = getLabels();
    const logs = state.data.uploads_log || [];
    return `
      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">Carica nuovi file (aggiornamento senza toccare Home Assistant)</h3>
            <div class="card-sub">Supporta caricamento multiplo di <b>CSV quartorari distributore</b> (${esc(dist.toLowerCase().includes("e-distribuzione") ? dist : `${dist}, e-distribuzione`)} / Portale Consumi ARERA), <b>PDF Bollette</b> (${esc(forn)} o Scontrino dell'Energia ARERA) ed export ufficiali <b>GSE RID</b> (<code>DETTAGLIO_MISURE-*.csv</code>, <code>PAGEXP*.csv</code>, XLSX)</div>
          </div>
          <select id="upload-kind" style="width:200px">
            <option value="auto" ${state.uploadKind === "auto" ? "selected" : ""}>Rilevamento automatico</option>
            <option value="asm" ${state.uploadKind === "asm" ? "selected" : ""}>CSV ${esc(dist)} (quartorari)</option>
            <option value="unoenergy" ${state.uploadKind === "unoenergy" ? "selected" : ""}>PDF Bolletta ${esc(forn)}</option>
            <option value="gse" ${state.uploadKind === "gse" ? "selected" : ""}>CSV / XLSX GSE</option>
          </select>
        </div>

        <div id="dropzone" class="dropzone">
          <div class="dropzone-icon">📤</div>
          <div class="dropzone-title">Trascina qui i file oppure clicca per selezionarli</div>
          <div class="dropzone-sub">I giorni già presenti nei CSV vengono aggiornati in sicurezza senza duplicati. Per i PDF viene controllato il numero fattura e il POD configurato.</div>
          <input type="file" id="file-input" multiple accept=".csv,.pdf,.xlsx,.xls" style="display:none" />
        </div>

        ${state.uploadResults.length ? `
          <div class="upload-results">
            ${state.uploadResults.map((r) => `
              <div class="upload-item ${r.ok ? (r.warnings?.length ? "warn" : "ok") : "err"}">
                <b>${esc(r.filename)}</b> — ${r.ok ? esc(r.summary) : `Errore: ${esc(r.error)}`}
                ${r.warnings?.length ? `<div style="margin-top:4px;color:var(--amber);font-weight:600">⚠ ${esc(r.warnings.join(" · "))}</div>` : ""}
              </div>`).join("")}
          </div>` : ""}
      </div>

      <div class="card">
        <h3 class="card-title" style="margin-bottom:10px">Storico caricamenti e modifiche</h3>
        <div class="table-wrap">
          <table>
            <thead><tr><th class="left">Data/Ora</th><th class="left">File / Azione</th><th class="left">Tipo</th><th class="left">Esito</th></tr></thead>
            <tbody>
              ${logs.length ? logs.map((l) => `
                <tr>
                  <td class="left dim">${esc((l.timestamp || "").replace("T", " ").slice(0, 19))}</td>
                  <td class="left"><b>${esc(l.filename)}</b></td>
                  <td class="left"><span class="badge badge-info">${esc(l.kind)}</span></td>
                  <td class="left">${esc(l.summary)}</td>
                </tr>`).join("") : `<tr><td colspan="4" class="left dim">Nessun caricamento registrato.</td></tr>`}
            </tbody>
          </table>
        </div>
      </div>`;
  }

  // ---------------- TAB 5: SETTINGS & PLANT ----------------
  function renderEntityOptions(currentVal, filterKind) {
    const ents = state.haEntities || [];
    const filtered = ents.filter((e) => {
      if (!filterKind) return true;
      if (filterKind === "monetary") {
        return e.device_class === "monetary" || e.unit === "EUR" || e.unit === "€" || e.entity_id.includes("cost") || e.entity_id.includes("compensation");
      }
      if (filterKind === "price") {
        return e.device_class === "price" || e.entity_id.toLowerCase().includes("pun") || (e.unit || "").toLowerCase().includes("/kwh") || (e.unit || "").toLowerCase().includes("/mwh");
      }
      return e.device_class === "energy" || ["kWh", "Wh", "MWh"].includes(e.unit);
    });
    const list = filtered.length ? filtered : ents;
    let found = false;
    const opts = list.map((e) => {
      const sel = e.entity_id === currentVal;
      if (sel) found = true;
      const unitTxt = e.unit ? ` [${e.unit}]` : "";
      return `<option value="${esc(e.entity_id)}" ${sel ? "selected" : ""}>${esc(e.name)} — ${esc(e.entity_id)}${esc(unitTxt)}</option>`;
    });
    if (currentVal && !found) {
      opts.unshift(`<option value="${esc(currentVal)}" selected>${esc(currentVal)} (salvato)</option>`);
    }
    return `<option value="" ${!currentVal ? "selected" : ""}>— Non configurato —</option>${opts.join("")}`;
  }

  function renderPlant() {
    const cfg = state.data.config || {};
    const haEnt = cfg.ha_entities || {};
    const readings = state.data.meter_readings || [];
    const panels = (cfg.panels || []).filter((p) => {
      if (!state.panelSearch) return true;
      const q = state.panelSearch.toLowerCase();
      return (p.seriale || "").toLowerCase().includes(q) || (p.modello || "").toLowerCase().includes(q) || (p.marca || "").toLowerCase().includes(q);
    });

    const meterSlots = HA_SLOTS.filter((s) => s.group.startsWith("Contatore"));
    const invSlots = HA_SLOTS.filter((s) => s.group.startsWith("Inverter"));
    const priceSlots = HA_SLOTS.filter((s) => s.group.startsWith("Prezzo"));
    const curReg = String(cfg.regime_gse || "RID").toUpperCase();

    return `
      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">Dati impianto &amp; etichette configurabili</h3>
            <div class="card-sub">Personalizza anagrafica, caratteristiche tecniche e nomi visualizzati in tutta l'app</div>
          </div>
        </div>
        <form id="plant-config-form">
          <div class="settings-section-title">Anagrafica impianto</div>
          <div class="settings-grid">
            <label>Nome impianto<input type="text" id="pc-nome" value="${esc(cfg.nome_impianto)}" placeholder="es. Casa Principale" /></label>
            <label>Titolare<input type="text" id="pc-titolare" value="${esc(cfg.titolare)}" placeholder="Opzionale" /></label>
            <label>Indirizzo<input type="text" id="pc-indirizzo" value="${esc(cfg.indirizzo)}" placeholder="Opzionale" /></label>
            <label>POD (protezione anti-errore PDF)<input type="text" id="pc-pod" value="${esc(cfg.pod)}" placeholder="es. IT001E00000000" /></label>
            <label>CENSIMP<input type="text" id="pc-censimp" value="${esc(cfg.censimp)}" placeholder="Opzionale" /></label>
            <label>Contratto GSE<input type="text" id="pc-gse" value="${esc(cfg.contratto_gse)}" placeholder="es. RID0000000" /></label>
            <label>Regime GSE
              <select id="pc-regime">
                <option value="RID" ${curReg === "RID" ? "selected" : ""}>RID — Ritiro Dedicato</option>
                <option value="SSP" ${curReg === "SSP" ? "selected" : ""}>SSP — Scambio Sul Posto</option>
                <option value="CER" ${curReg === "CER" ? "selected" : ""}>RID + CER — Comunità Energetica</option>
              </select>
            </label>
            <label>Data attivazione FV<input type="date" id="pc-act" value="${esc(cfg.data_attivazione)}" /></label>
          </div>

          <div class="settings-section-title">Caratteristiche tecniche</div>
          <div class="settings-grid">
            <label>Potenza moduli (kWp)<input type="number" step="0.01" id="pc-kwp" value="${cfg.potenza_kwp || ""}" placeholder="es. 6.0" /></label>
            <label>Modelli pannelli<input type="text" id="pc-pannelli" value="${esc(cfg.modelli_pannelli)}" placeholder="es. Marca Modello 450W" /></label>
            <label>Potenza inverter (kW)<input type="number" step="0.1" id="pc-inv-kw" value="${cfg.potenza_inverter_kw || ""}" placeholder="es. 6.0" /></label>
            <label>Accumulo (kWh)<input type="number" step="0.1" id="pc-bat-kwh" value="${cfg.batteria_kwh || ""}" placeholder="es. 10.0" /></label>
            <label>Costo batteria (€, opz. ROI)<input type="number" step="50" id="pc-batt-cost" value="${cfg.costo_batteria_eur || ""}" placeholder="es. 4500" /></label>
            <label>Imputazione costo batteria
              <select id="pc-batt-incl">
                <option value="1" ${cfg.costo_batteria_incluso !== false ? "selected" : ""}>Già incluso nell'investimento lordo (chiavi in mano)</option>
                <option value="0" ${cfg.costo_batteria_incluso === false ? "selected" : ""}>Acquisto separato (somma all'investimento lordo)</option>
              </select>
            </label>
            <label>Descrizione inverter / accumulo<input type="text" id="pc-inv-desc" value="${esc(cfg.modello_inverter)}" placeholder="es. Inverter ibrido + batteria" /></label>
          </div>

          <div class="settings-section-title">Etichette personalizzate (UI, diagnostica ed export CSV)</div>
          <div class="settings-grid">
            <label>Nome fornitore luce<input type="text" id="pc-forn" value="${esc(cfg.fornitore_nome || "Fornitore")}" placeholder="es. Enel, Octopus…" /></label>
            <label>Nome distributore<input type="text" id="pc-dist" value="${esc(cfg.distributore_nome || "Distributore")}" placeholder="es. e-distribuzione, Areti…" /></label>
            <label>Nome meter principale<input type="text" id="pc-meter" value="${esc(cfg.meter_nome || "Meter")}" placeholder="es. Meter rete" /></label>
            <label>Nome inverter<input type="text" id="pc-inverter" value="${esc(cfg.inverter_nome || "Inverter")}" placeholder="es. Inverter" /></label>
            <label>Nome contributo / bonus<input type="text" id="pc-bonus-lbl" value="${esc(cfg.bonus_label || "Bonus / Contributo")}" placeholder="es. Bonus / Contributo" /></label>
          </div>

          <div class="form-actions-right">
            <button type="submit" class="btn btn-primary">Salva impostazioni impianto</button>
          </div>
        </form>
      </div>

      ${(() => {
        const cer = state.data.summary?.cer_carbonzero || {};
        const cerDismissed = (() => {
          try { return localStorage.getItem("solarbill_cer_banner_dismissed") === "1"; } catch (_) { return false; }
        })();
        const statusBadge = cer.status === "eligible"
          ? `<span class="badge badge-ok">Idoneo come produttore</span>`
          : (cer.status === "already_cer"
            ? `<span class="badge badge-ok">Già in CER</span>`
            : (cer.status === "not_eligible_producer"
              ? `<span class="badge badge-warn">Non idoneo come produttore</span>`
              : `<span class="badge badge-muted">Dati incompleti</span>`));
        return `
      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">🌱 Verifica requisiti CER Carbon Zero</h3>
            <div class="card-sub">Controllo automatico su regime GSE, data attivazione (&gt; 08/08/2025), detrazione (&lt; 110%) e potenza (≤ 1 MW)</div>
          </div>
          ${statusBadge}
        </div>
        <div class="cer-checks">
          ${(cer.checks || []).map((c) => `
            <span class="cer-check-pill ${c.ok === true ? "ok" : (c.ok === false ? "fail" : "pending")}">
              ${c.ok === true ? "✓" : (c.ok === false ? "✕" : "•")} ${esc(c.label)}
            </span>`).join("")}
          <span class="cer-check-pill area">${esc(cer.area_label || "Tutta Italia · cabina primaria su richiesta")}</span>
        </div>
        ${cer.status === "not_eligible_producer" ? `<p class="cer-promo-text" style="margin-top:10px">Anche se l'impianto non è incentivabile come produttore, puoi comunque aderire come semplice <b>Consumatore</b>.</p>` : ""}
        ${cer.already_in_cer ? "" : `<p class="cer-promo-text" style="margin-top:10px"><b>Vantaggio SolarBill:</b> aderendo dall'app hai 12 mesi di adesione scontati (quota a zero fino al <b>${esc(cer.free_until || "31/12/2027")}</b>).</p>`}
        <div class="cer-promo-actions" style="margin-top:12px">
          ${cer.already_in_cer ? "" : `<a class="btn btn-secondary btn-sm" href="${esc(cer.url || "https://carbonzero.odoo.com/aderire?utm_source=solarbill")}" target="_blank" rel="noopener noreferrer">Aderisci alla CER ↗</a>`}
          ${(cer.status === "eligible" && cerDismissed) ? `<button type="button" class="btn btn-secondary btn-sm" id="btn-restore-cer">Mostra di nuovo in Panoramica</button>` : ""}
        </div>
      </div>`;
      })()}

      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">Sensori Home Assistant (sola lettura)</h3>
            <div class="card-sub">Collega i tuoi sensori energia/costo dal recorder di Home Assistant. I campi di inverter e batteria sono opzionali.</div>
          </div>
          <button type="button" id="btn-reload-entities" class="btn btn-secondary btn-sm">${state.haEntitiesLoading ? "Caricamento…" : "Ricarica elenco sensori"}</button>
        </div>
        ${state.haEntitiesError ? `<div class="info-banner" style="margin-bottom:12px">Impossibile leggere i sensori HA: ${esc(state.haEntitiesError)}</div>` : ""}
        <form id="ha-entities-form">
          <div class="settings-section-title">Contatore / Meter principale</div>
          <div class="entity-grid">
            ${meterSlots.map((slot) => `
              <label>${esc(slot.label)}
                <select data-ha-slot="${slot.key}">
                  ${renderEntityOptions(haEnt[slot.key] || "", slot.filter)}
                </select>
              </label>`).join("")}
          </div>
          <div class="settings-section-title">Inverter &amp; Batteria (opzionali)</div>
          <div class="entity-grid">
            ${invSlots.map((slot) => `
              <label>${esc(slot.label)}
                <select data-ha-slot="${slot.key}">
                  ${renderEntityOptions(haEnt[slot.key] || "", slot.filter)}
                </select>
              </label>`).join("")}
          </div>
          <div class="settings-section-title">Prezzo energia per stima GSE pendenti (opzionale)</div>
          <div class="entity-grid">
            ${priceSlots.map((slot) => `
              <label>${esc(slot.label)}
                <select data-ha-slot="${slot.key}">
                  ${renderEntityOptions(haEnt[slot.key] || "", slot.filter)}
                </select>
              </label>`).join("")}
          </div>
          <div class="form-actions-right">
            <button type="submit" class="btn btn-primary">Salva sensori HA</button>
          </div>
        </form>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">Backup &amp; Ripristino dati</h3>
            <div class="card-sub">Esporta o ripristina l'intero archivio locale di SolarBill (impostazioni, CSV, bollette, GSE, letture e moduli)</div>
          </div>
          <div class="backup-actions">
            <button type="button" id="btn-backup-json" class="btn btn-secondary">Scarica backup JSON</button>
            <button type="button" id="btn-restore-json" class="btn btn-secondary">Ripristina backup JSON</button>
            <input type="file" id="restore-file-input" accept=".json" style="display:none" />
          </div>
        </div>
        <div class="sim-toggles" style="margin-top:14px">
          <label class="checkbox-label">
            <input type="checkbox" id="pc-maintainer-stats" ${cfg.mostra_stats_maintainer ? "checked" : ""} />
            <span>Mostra statistiche download &amp; release GitHub in Panoramica (modalità maintainer)</span>
          </label>
        </div>
      </div>

      <div class="card">
        <h3 class="card-title" style="margin-bottom:10px">Letture fisiche contatore (A1+/A2+/A3+ prelievo · A1−/A2−/A3− immissione)</h3>
        <div class="table-wrap" style="margin-bottom:14px">
          <table>
            <thead>
              <tr><th class="left">Data</th><th>A1+</th><th>A2+</th><th>A3+</th><th>A1−</th><th>A2−</th><th>A3−</th><th class="left">Note</th><th></th></tr>
            </thead>
            <tbody>
              ${readings.length ? readings.map((r) => `
                <tr>
                  <td class="left"><b>${esc(r.date)}</b></td>
                  <td>${fmtNum(r.a1_plus, 0)}</td><td>${fmtNum(r.a2_plus, 0)}</td><td>${fmtNum(r.a3_plus, 0)}</td>
                  <td>${fmtNum(r.a1_minus, 0)}</td><td>${fmtNum(r.a2_minus, 0)}</td><td>${fmtNum(r.a3_minus, 0)}</td>
                  <td class="left dim">${esc(r.note || "")}</td>
                  <td><button class="btn btn-sm btn-danger" data-del-reading="${esc(r.date)}">Elimina</button></td>
                </tr>`).join("") : `<tr><td colspan="9" class="left dim">Nessuna lettura salvata.</td></tr>`}
            </tbody>
          </table>
        </div>
        <form id="reading-form" class="params-bar">
          <label>Data<input type="date" id="rf-date" required /></label>
          <label>A1+<input type="number" step="0.1" id="rf-a1p" /></label>
          <label>A2+<input type="number" step="0.1" id="rf-a2p" /></label>
          <label>A3+<input type="number" step="0.1" id="rf-a3p" /></label>
          <label>A1−<input type="number" step="0.1" id="rf-a1m" /></label>
          <label>A2−<input type="number" step="0.1" id="rf-a2m" /></label>
          <label>A3−<input type="number" step="0.1" id="rf-a3m" /></label>
          <label>Note<input type="text" id="rf-note" placeholder="Opzionale" /></label>
          <button type="submit" class="btn btn-primary">Aggiungi lettura</button>
        </form>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">Moduli installati (${panels.length}/${(cfg.panels || []).length})</h3>
          <input type="text" id="panel-search" placeholder="Cerca seriale…" value="${esc(state.panelSearch)}" style="width:220px" />
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th class="left">#</th><th class="left">Marca</th><th class="left">Modello</th><th class="left">Numero Serie</th><th></th></tr></thead>
            <tbody>
              ${panels.length ? panels.map((p, i) => `<tr><td class="left dim">${i + 1}</td><td class="left">${esc(p.marca)}</td><td class="left">${esc(p.modello)}</td><td class="left"><code>${esc(p.seriale)}</code></td><td><button class="btn btn-sm btn-danger" data-del-panel="${esc(p.seriale)}">Elimina</button></td></tr>`).join("") : `<tr><td colspan="5" class="left dim">Nessun modulo inserito.</td></tr>`}
            </tbody>
          </table>
        </div>
        <form id="panel-add-form" class="panel-add-form">
          <label>Marca<input type="text" id="pf-marca" placeholder="Opzionale" /></label>
          <label>Modello<input type="text" id="pf-modello" placeholder="es. Modello 450W" /></label>
          <label>Numero Serie<input type="text" id="pf-seriale" required placeholder="Obbligatorio" /></label>
          <button type="submit" class="btn btn-primary">Aggiungi modulo</button>
        </form>
      </div>`;
  }

  // ---------------- EVENTS ----------------
  function openMonthModal(ym) {
    const m = state.data.months.find((x) => x.month === ym);
    if (!m) return;
    const { forn, dist } = getLabels();
    document.getElementById("modal-title").textContent = `Modifica dati — ${fmtMonth(ym)}`;
    document.getElementById("modal-fornitore-title").textContent = `Bolletta ${forn}`;
    const gnLbl = document.getElementById("mf-gse-netta");
    if (gnLbl) gnLbl.placeholder = `Vuoto = usa ${dist}`;
    document.getElementById("mf-month").value = ym;
    document.getElementById("mf-uno-eur").value = m.unoenergy_eur ?? "";
    document.getElementById("mf-uno-rai").value = m.unoenergy_canone_rai_eur ?? "";
    document.getElementById("mf-uno-kwh").value = m.unoenergy_kwh ?? "";
    document.getElementById("mf-uno-periodo").value = m.unoenergy_periodo || "";
    document.getElementById("mf-uno-bim").checked = !!m.unoenergy_bimestrale;
    document.getElementById("mf-uno-qf").value = m.unoenergy_quota_fissa_eur ?? "";
    document.getElementById("mf-uno-qc").value = m.unoenergy_quota_consumi_eur ?? "";
    document.getElementById("mf-gse-eur").value = m.gse_rid_raw ?? "";
    document.getElementById("mf-gse-costo").value = m.gse_costo_annuale_eur ?? "";
    document.getElementById("mf-gse-netta").value = "";
    document.getElementById("mf-gse-lorda").value = "";
    document.getElementById("mf-cer-eur").value = m.cer_incentivo_eur ?? "";
    document.getElementById("mf-note").value = m.note || "";
    document.getElementById("month-modal").classList.remove("hidden");
  }

  async function handleFilesUpload(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    const fd = new FormData();
    fd.append("kind", state.uploadKind);
    files.forEach((f) => fd.append("files", f, f.name));
    showToast(`Caricamento di ${files.length} file…`, "ok");
    try {
      const resp = await fetch("./api/upload", { method: "POST", body: fd });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      state.uploadResults = data.reports || [];
      state.data = data.dashboard;
      updateHeader();
      render();
      const okCount = state.uploadResults.filter((r) => r.ok).length;
      showToast(`Importati ${okCount}/${state.uploadResults.length} file`, okCount === state.uploadResults.length ? "ok" : "err");
    } catch (err) {
      showToast(`Errore upload: ${err.message}`, "err");
    }
  }

  function bindDynamicEvents() {
    document.querySelectorAll("[data-goto-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.tab = btn.dataset.gotoTab;
        if (state.tab === "plant" && state.haEntities === null) loadHaEntities();
        render();
      });
    });

    document.querySelectorAll("[data-goto-upload]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.tab = "upload";
        state.uploadKind = btn.dataset.gotoUpload || "auto";
        render();
      });
    });

    document.querySelectorAll("[data-alert-month]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const type = btn.dataset.alertType;
        const ym = btn.dataset.alertMonth;
        if (type.startsWith("asm")) {
          state.tab = "upload";
          state.uploadKind = "asm";
          render();
        } else {
          openMonthModal(ym);
        }
      });
    });

    const cfgForm = document.getElementById("config-form");
    if (cfgForm) {
      cfgForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const simAcRaw = document.getElementById("cfg-sim-ac-fut").value.trim();
          const simGseRaw = document.getElementById("cfg-sim-gse-fut").value.trim();
          const res = await apiPostJson("./api/config", {
            investimento_eur: document.getElementById("cfg-inv").value,
            bonus_tesla_eur: document.getElementById("cfg-bonus").value,
            detrazione_pct: document.getElementById("cfg-det-pct").value,
            detrazione_anni: document.getElementById("cfg-det-anni").value,
            tariffa_autoconsumo_eur_kwh: document.getElementById("cfg-ac").value,
            prezzo_gse_stima_eur_kwh: document.getElementById("cfg-gse-est").value,
            sim_ac_futuro_eur_kwh: simAcRaw === "" ? null : simAcRaw,
            sim_gse_futuro_eur_kwh: simGseRaw === "" ? null : simGseRaw,
            costo_annuale_gse_eur: document.getElementById("cfg-gse-fee").value,
            includi_cer: document.getElementById("cfg-cer").checked,
            usa_prezzo_reale_bolletta: document.getElementById("cfg-use-real-ac").checked,
            usa_stima_gse_adattiva: document.getElementById("cfg-use-adapt-gse").checked,
          });
          state.data = res.dashboard;
          updateHeader();
          render();
          showToast("Parametri salvati — storico reale invariato");
        } catch (err) {
          showToast(`Errore: ${err.message}`, "err");
        }
      });
    }

    const btnResetSimFut = document.getElementById("btn-reset-sim-future");
    if (btnResetSimFut) {
      btnResetSimFut.addEventListener("click", () => {
        const acEl = document.getElementById("cfg-sim-ac-fut");
        const gseEl = document.getElementById("cfg-sim-gse-fut");
        if (acEl) acEl.value = "";
        if (gseEl) gseEl.value = "";
        if (cfgForm) cfgForm.requestSubmit();
      });
    }

    const plantForm = document.getElementById("plant-config-form");
    if (plantForm) {
      plantForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const res = await apiPostJson("./api/config", {
            nome_impianto: document.getElementById("pc-nome").value,
            titolare: document.getElementById("pc-titolare").value,
            indirizzo: document.getElementById("pc-indirizzo").value,
            pod: document.getElementById("pc-pod").value,
            censimp: document.getElementById("pc-censimp").value,
            contratto_gse: document.getElementById("pc-gse").value,
            regime_gse: document.getElementById("pc-regime").value,
            data_attivazione: document.getElementById("pc-act").value,
            potenza_kwp: document.getElementById("pc-kwp").value,
            modelli_pannelli: document.getElementById("pc-pannelli").value,
            potenza_inverter_kw: document.getElementById("pc-inv-kw").value,
            batteria_kwh: document.getElementById("pc-bat-kwh").value,
            costo_batteria_eur: document.getElementById("pc-batt-cost").value,
            costo_batteria_incluso: document.getElementById("pc-batt-incl").value !== "0",
            modello_inverter: document.getElementById("pc-inv-desc").value,
            fornitore_nome: document.getElementById("pc-forn").value,
            distributore_nome: document.getElementById("pc-dist").value,
            meter_nome: document.getElementById("pc-meter").value,
            inverter_nome: document.getElementById("pc-inverter").value,
            bonus_label: document.getElementById("pc-bonus-lbl").value,
          });
          state.data = res.dashboard;
          updateHeader();
          render();
          showToast("Impostazioni impianto salvate");
        } catch (err) {
          showToast(`Errore: ${err.message}`, "err");
        }
      });
    }

    document.querySelectorAll("[data-apply-input]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const el = document.getElementById(btn.dataset.applyInput);
        if (el) {
          el.value = btn.dataset.applyVal;
          el.focus();
          showToast(`Valore ${btn.dataset.applyVal} €/kWh inserito — premi Ricalcola per salvare`);
        }
      });
    });

    const btnRelEnt = document.getElementById("btn-reload-entities");
    if (btnRelEnt) {
      btnRelEnt.addEventListener("click", () => loadHaEntities(true));
    }

    const btnDismissCer = document.getElementById("btn-dismiss-cer");
    if (btnDismissCer) {
      btnDismissCer.addEventListener("click", () => {
        try { localStorage.setItem("solarbill_cer_banner_dismissed", "1"); } catch (_) {}
        render();
      });
    }

    const btnRestoreCer = document.getElementById("btn-restore-cer");
    if (btnRestoreCer) {
      btnRestoreCer.addEventListener("click", () => {
        try { localStorage.removeItem("solarbill_cer_banner_dismissed"); } catch (_) {}
        render();
        showToast("Avviso CER Carbon Zero ripristinato in Panoramica");
      });
    }

    const btnRefreshProj = document.getElementById("btn-refresh-proj-stats");
    if (btnRefreshProj) {
      btnRefreshProj.addEventListener("click", () => loadProjectStats(true));
    }

    const btnSetBase = document.getElementById("btn-set-dl-baseline");
    if (btnSetBase) {
      btnSetBase.addEventListener("click", async () => {
        const ps = state.projectStats || {};
        if (ps.downloads_amd64 == null && ps.downloads_aarch64 == null) {
          showToast("Attendi il caricamento dei contatori prima di fissare la baseline", "err");
          return;
        }
        try {
          const res = await apiPostJson("./api/config", {
            maintainer_dl_baseline_amd64: ps.downloads_amd64 ?? 0,
            maintainer_dl_baseline_aarch64: ps.downloads_aarch64 ?? 0,
            maintainer_dl_baseline_at: new Date().toLocaleDateString("it-IT"),
          });
          state.data = res.dashboard;
          await loadProjectStats(false);
          showToast("Baseline fissata — da ora conti solo i nuovi download!");
        } catch (err) {
          showToast(`Errore: ${err.message}`, "err");
        }
      });
    }

    const btnResetBase = document.getElementById("btn-reset-dl-baseline");
    if (btnResetBase) {
      btnResetBase.addEventListener("click", async () => {
        try {
          const res = await apiPostJson("./api/config", {
            maintainer_dl_baseline_amd64: 0,
            maintainer_dl_baseline_aarch64: 0,
            maintainer_dl_baseline_at: "",
          });
          state.data = res.dashboard;
          await loadProjectStats(false);
          showToast("Baseline azzerata");
        } catch (err) {
          showToast(`Errore: ${err.message}`, "err");
        }
      });
    }

    const cbMaint = document.getElementById("pc-maintainer-stats");
    if (cbMaint) {
      cbMaint.addEventListener("change", async () => {
        try {
          const checked = cbMaint.checked;
          const res = await apiPostJson("./api/config", { mostra_stats_maintainer: checked });
          state.data = res.dashboard;
          if (checked) {
            await loadProjectStats(true);
            showToast("Statistiche Maintainer attivate in Panoramica");
          } else {
            state.projectStats = null;
            render();
            showToast("Statistiche Maintainer nascoste");
          }
        } catch (err) {
          showToast(`Errore: ${err.message}`, "err");
        }
      });
    }

    const btnBak = document.getElementById("btn-backup-json");
    if (btnBak) {
      btnBak.addEventListener("click", async () => {
        try {
          const resp = await fetch("./api/backup");
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
          const disp = resp.headers.get("Content-Disposition") || "";
          const m = disp.match(/filename="([^"]+)"/);
          const blob = await resp.blob();
          const url = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = url;
          a.download = m ? m[1] : "solarbill_backup.json";
          document.body.appendChild(a);
          a.click();
          a.remove();
          URL.revokeObjectURL(url);
          showToast("Backup JSON scaricato");
        } catch (err) {
          showToast(`Errore backup: ${err.message}`, "err");
        }
      });
    }
    const btnRes = document.getElementById("btn-restore-json");
    const fiRes = document.getElementById("restore-file-input");
    if (btnRes && fiRes) {
      btnRes.addEventListener("click", () => fiRes.click());
      fiRes.addEventListener("change", async () => {
        const f = fiRes.files?.[0];
        if (!f) return;
        if (!confirm(`Ripristinare il backup "${f.name}"? I dati attuali di SolarBill verranno sostituiti.`)) {
          fiRes.value = "";
          return;
        }
        try {
          const parsed = JSON.parse(await f.text());
          const res = await apiPostJson("./api/restore", parsed);
          state.data = res.dashboard;
          state.lastSyncAt = Date.now();
          updateHeader();
          render();
          showToast("Backup ripristinato correttamente");
        } catch (err) {
          showToast(`Errore ripristino: ${err.message}`, "err");
        } finally {
          fiRes.value = "";
        }
      });
    }

    const haForm = document.getElementById("ha-entities-form");
    if (haForm) {
      haForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const ha_entities = {};
        haForm.querySelectorAll("[data-ha-slot]").forEach((sel) => {
          ha_entities[sel.dataset.haSlot] = sel.value || "";
        });
        try {
          const res = await apiPostJson("./api/config", { ha_entities });
          state.data = res.dashboard;
          state.lastSyncAt = Date.now();
          updateHeader();
          render();
          showToast("Sensori Home Assistant salvati e sincronizzati");
        } catch (err) {
          showToast(`Errore: ${err.message}`, "err");
        }
      });
    }

    document.querySelectorAll("[data-herorange]").forEach((b) => {
      b.addEventListener("click", () => {
        state.heroRange = b.dataset.herorange;
        savePref("solarbill_hero_range", state.heroRange);
        render();
      });
    });
    document.querySelectorAll("[data-year]").forEach((b) => {
      b.addEventListener("click", () => {
        state.yearFilter = b.dataset.year;
        savePref("solarbill_year_filter", state.yearFilter);
        render();
      });
    });
    document.querySelectorAll("[data-benrange]").forEach((b) => {
      b.addEventListener("click", () => {
        state.benefitsRange = b.dataset.benrange;
        savePref("solarbill_benefits_range", state.benefitsRange);
        render();
      });
    });
    document.querySelectorAll("[data-hamode]").forEach((b) => {
      b.addEventListener("click", () => {
        state.haMode = b.dataset.hamode;
        savePref("solarbill_ha_mode", state.haMode);
        render();
      });
    });
    document.querySelectorAll("[data-edit-month]").forEach((b) => {
      b.addEventListener("click", () => openMonthModal(b.dataset.editMonth));
    });

    const drillSel = document.getElementById("drill-month-select");
    if (drillSel) {
      drillSel.addEventListener("change", () => {
        state.drillMonth = drillSel.value;
        savePref("solarbill_drill_month", state.drillMonth);
        loadData({ month: state.drillMonth });
      });
    }

    const kindSel = document.getElementById("upload-kind");
    if (kindSel) {
      kindSel.addEventListener("change", () => { state.uploadKind = kindSel.value; });
    }
    const dz = document.getElementById("dropzone");
    const fi = document.getElementById("file-input");
    if (dz && fi) {
      dz.addEventListener("click", () => fi.click());
      fi.addEventListener("change", () => handleFilesUpload(fi.files));
      dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
      dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
      dz.addEventListener("drop", (e) => {
        e.preventDefault();
        dz.classList.remove("dragover");
        handleFilesUpload(e.dataTransfer.files);
      });
    }

    const rForm = document.getElementById("reading-form");
    if (rForm) {
      rForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const res = await apiPostJson("./api/reading", {
            date: document.getElementById("rf-date").value,
            a1_plus: document.getElementById("rf-a1p").value,
            a2_plus: document.getElementById("rf-a2p").value,
            a3_plus: document.getElementById("rf-a3p").value,
            a1_minus: document.getElementById("rf-a1m").value,
            a2_minus: document.getElementById("rf-a2m").value,
            a3_minus: document.getElementById("rf-a3m").value,
            note: document.getElementById("rf-note").value,
          });
          state.data = res.dashboard;
          render();
          showToast("Lettura contatore salvata");
        } catch (err) {
          showToast(`Errore: ${err.message}`, "err");
        }
      });
    }

    document.querySelectorAll("[data-del-reading]").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          const resp = await fetch(`./api/reading?date=${encodeURIComponent(b.dataset.delReading)}`, { method: "DELETE" });
          const res = await resp.json();
          if (!resp.ok) throw new Error(res.error || `HTTP ${resp.status}`);
          state.data = res.dashboard;
          render();
          showToast("Lettura eliminata");
        } catch (err) {
          showToast(`Errore: ${err.message}`, "err");
        }
      });
    });

    const pAddForm = document.getElementById("panel-add-form");
    if (pAddForm) {
      pAddForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const res = await apiPostJson("./api/panel", {
            marca: document.getElementById("pf-marca").value,
            modello: document.getElementById("pf-modello").value,
            seriale: document.getElementById("pf-seriale").value,
          });
          state.data = res.dashboard;
          render();
          showToast("Modulo aggiunto");
        } catch (err) {
          showToast(`Errore: ${err.message}`, "err");
        }
      });
    }

    document.querySelectorAll("[data-del-panel]").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          const resp = await fetch(`./api/panel?seriale=${encodeURIComponent(b.dataset.delPanel)}`, { method: "DELETE" });
          const res = await resp.json();
          if (!resp.ok) throw new Error(res.error || `HTTP ${resp.status}`);
          state.data = res.dashboard;
          render();
          showToast("Modulo eliminato");
        } catch (err) {
          showToast(`Errore: ${err.message}`, "err");
        }
      });
    });

    const pSearch = document.getElementById("panel-search");
    if (pSearch) {
      pSearch.addEventListener("input", () => {
        state.panelSearch = pSearch.value;
        const pos = pSearch.selectionStart;
        render();
        const np = document.getElementById("panel-search");
        if (np) { np.focus(); np.setSelectionRange(pos, pos); }
      });
    }
  }

  // Static listeners
  document.querySelectorAll(".tab").forEach((b) => {
    b.addEventListener("click", () => {
      state.tab = b.dataset.tab;
      if (state.tab === "plant" && state.haEntities === null) {
        loadHaEntities();
      }
      if (state.tab === "diff" && !(state.data?.daily_drill?.length) && state.drillMonth) {
        loadData({ month: state.drillMonth });
      } else {
        render();
      }
    });
  });

  document.getElementById("btn-print").addEventListener("click", () => window.print());

  document.getElementById("btn-export").addEventListener("click", async () => {
    try {
      const resp = await fetch("./api/export");
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const disp = resp.headers.get("Content-Disposition") || "";
      const m = disp.match(/filename="([^"]+)"/);
      const fname = m ? m[1] : "solarbill_export.csv";
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = fname;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast("CSV esportato per Numbers / Excel");
    } catch (err) {
      showToast(`Errore export: ${err.message}`, "err");
    }
  });

  document.getElementById("btn-theme").addEventListener("click", () => {
    document.documentElement.classList.toggle("light");
    try {
      localStorage.setItem("fv_theme", document.documentElement.classList.contains("light") ? "light" : "dark");
    } catch (_) {}
  });
  try {
    if (localStorage.getItem("fv_theme") === "light") document.documentElement.classList.add("light");
  } catch (_) {}

  document.querySelectorAll("[data-close-modal]").forEach((el) => {
    el.addEventListener("click", () => document.getElementById("month-modal").classList.add("hidden"));
  });

  document.getElementById("month-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const ym = document.getElementById("mf-month").value;
    const rawEur = document.getElementById("mf-uno-eur").value;
    const rawRai = document.getElementById("mf-uno-rai").value;
    const energiaNet = rawEur !== ""
      ? Math.max(0, Number(rawEur) - Number(rawRai || 0)).toFixed(2)
      : "";
    const updates = {
      unoenergy_eur: rawEur,
      unoenergy_canone_rai_eur: rawRai,
      unoenergy_energia_eur: energiaNet,
      unoenergy_kwh: document.getElementById("mf-uno-kwh").value,
      unoenergy_periodo: document.getElementById("mf-uno-periodo").value,
      unoenergy_bimestrale: document.getElementById("mf-uno-bim").checked,
      unoenergy_quota_fissa_eur: document.getElementById("mf-uno-qf").value,
      unoenergy_quota_consumi_eur: document.getElementById("mf-uno-qc").value,
      gse_rid_eur: document.getElementById("mf-gse-eur").value,
      gse_costo_annuale_eur: document.getElementById("mf-gse-costo").value,
      cer_incentivo_eur: document.getElementById("mf-cer-eur").value,
      note: document.getElementById("mf-note").value,
    };
    const gn = document.getElementById("mf-gse-netta").value;
    const gl = document.getElementById("mf-gse-lorda").value;
    if (gn !== "") updates.gse_energia_netta = gn;
    if (gl !== "") updates.gse_energia_lorda = gl;

    try {
      const res = await apiPostJson("./api/month", { month: ym, updates });
      state.data = res.dashboard;
      document.getElementById("month-modal").classList.add("hidden");
      render();
      showToast(`Salvati dati di ${fmtMonth(ym)}`);
    } catch (err) {
      showToast(`Errore salvataggio: ${err.message}`, "err");
    }
  });

  function canAutoRefresh() {
    if (document.visibilityState !== "visible") return false;
    const modal = document.getElementById("month-modal");
    if (modal && !modal.classList.contains("hidden")) return false;
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return false;
    return true;
  }

  setInterval(() => {
    if (canAutoRefresh()) {
      loadData({ month: state.tab === "diff" ? state.drillMonth : undefined, silent: true });
    }
  }, 5 * 60 * 1000);

  document.addEventListener("visibilitychange", () => {
    if (canAutoRefresh() && Date.now() - state.lastSyncAt >= 65000) {
      loadData({ month: state.tab === "diff" ? state.drillMonth : undefined, silent: true });
    }
  });

  async function loadSupportInfo() {
    try {
      const info = await apiGet("./api/support");
      state.supportInfo = info;
      const ghBtn = document.getElementById("btn-gh-sponsor");
      const bmcBtn = document.getElementById("btn-bmc-support");
      const cntEl = document.getElementById("gh-sponsor-count");
      if (ghBtn && info.github_sponsors_url) ghBtn.href = info.github_sponsors_url;
      if (bmcBtn && info.bmc_url) bmcBtn.href = info.bmc_url;
      if (cntEl) {
        if (info.sponsors_count === null || info.sponsors_count === undefined) {
          cntEl.classList.add("hidden");
        } else {
          cntEl.textContent = String(info.sponsors_count);
          cntEl.classList.remove("hidden");
        }
      }
    } catch (_) {
      // Offline / network unavailable: keep default link buttons cleanly
    }
  }

  function openSponsorsModal() {
    const body = document.getElementById("sponsors-wall-body");
    const info = state.supportInfo || {};
    const list = Array.isArray(info.sponsors) ? info.sponsors : [];
    const ghUrl = info.github_sponsors_url || "https://github.com/sponsors/platini76";
    const bmcUrl = info.bmc_url || "https://buymeacoffee.com/platini76";
    if (list.length) {
      body.innerHTML = `
        <p class="card-sub">Grazie di cuore a chi sostiene lo sviluppo di SolarBill! (Vengono mostrati solo gli sponsor pubblici.)</p>
        <div class="sponsors-list">
          ${list.map((sp) => `
            <a class="sponsor-chip" href="${esc(sp.url || ghUrl)}" target="_blank" rel="noopener noreferrer">
              ${sp.avatar ? `<img class="sponsor-avatar" src="${esc(sp.avatar)}" alt="" />` : ""}
              <span>${esc(sp.name || sp.login || "Sponsor")}</span>
              <span class="sponsor-platform">${esc(sp.platform === "buymeacoffee" ? "BMC" : "GitHub")}</span>
            </a>`).join("")}
        </div>`;
    } else {
      body.innerHTML = `
        <div class="sponsors-empty">
          <p>Al momento non ci sono ancora sponsor pubblici elencati.</p>
          <p>Diventa il primo a sostenere <b>SolarBill</b>!</p>
          <div class="footer-support" style="margin-top:12px">
            <a class="support-btn support-btn-gh" href="${esc(ghUrl)}" target="_blank" rel="noopener noreferrer">GitHub Sponsors</a>
            <a class="support-btn support-btn-bmc" href="${esc(bmcUrl)}" target="_blank" rel="noopener noreferrer">Buy Me a Coffee</a>
          </div>
        </div>`;
    }
    document.getElementById("sponsors-modal").classList.remove("hidden");
  }

  const btnWall = document.getElementById("btn-sponsors-wall");
  if (btnWall) btnWall.addEventListener("click", openSponsorsModal);
  document.querySelectorAll("[data-close-sponsors]").forEach((el) => {
    el.addEventListener("click", () => document.getElementById("sponsors-modal").classList.add("hidden"));
  });

  const initHash = (window.location.hash || "").replace(/^#/, "").trim();
  if (["overview", "monthly", "diff", "upload", "plant"].includes(initHash)) {
    state.tab = initHash;
  }

  loadData().then(() => {
    if (state.tab === "plant" && state.haEntities === null) loadHaEntities();
  });
  loadSupportInfo();
})();
