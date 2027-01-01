"""Pure calculation engine: ASM vs Unoenergy vs GSE vs Home Assistant."""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

ROME_TZ = ZoneInfo("Europe/Rome")

CER_CARBONZERO_URL = "https://carbonzero.odoo.com/aderire?utm_source=solarbill"
CER_CARBONZERO_FOUNDATION_DATE = "2025-08-08"
_CER_NW_REGEX = re.compile(
    r"\b("
    r"piemonte|valle\s+d['’]aosta|liguria|lombardia|"
    r"torino|vercelli|novara|cuneo|asti|alessandria|biella|verbania|"
    r"aosta|genova|imperia|savona|la\s+spezia|spezia|"
    r"milano|bergamo|brescia|como|cremona|lecco|lodi|mantova|monza|pavia|sondrio|varese|"
    r"TO|VC|NO|CN|AT|AL|BI|VB|AO|GE|IM|SP|SV|MI|BG|BS|CO|CR|LC|LO|MN|MB|PV|SO|VA"
    r")\b",
    re.IGNORECASE,
)


def _evaluate_cer_carbonzero(
    cfg: dict[str, Any],
    *,
    regime_gse: str,
    needs_setup: bool,
    imm_kwh: float,
) -> dict[str, Any]:
    already_in_cer = bool(cfg.get("includi_cer", False)) or regime_gse == "CER"
    regime_ok = True if already_in_cer else (regime_gse == "RID")

    act = (cfg.get("data_attivazione") or "").strip()
    if len(act) >= 10:
        data_ok: bool | None = act[:10] > CER_CARBONZERO_FOUNDATION_DATE
    else:
        data_ok = None

    det_pct = float(cfg.get("detrazione_pct") or 0.0)
    superbonus_ok = det_pct < 110.0

    p_max = max(float(cfg.get("potenza_kwp") or 0.0), float(cfg.get("potenza_inverter_kw") or 0.0))
    potenza_ok: bool | None = (p_max <= 1000.0) if p_max > 0 else None

    indirizzo = (cfg.get("indirizzo") or "").strip()
    priority_area = bool(indirizzo and _CER_NW_REGEX.search(indirizzo))
    area_label = (
        "Area prioritaria Nord-Ovest (Piemonte, VdA, Liguria, Lombardia)"
        if priority_area
        else "Tutta Italia · cabina primaria attivabile su richiesta"
    )

    if already_in_cer:
        status = "already_cer"
    elif (regime_ok is False) or (data_ok is False) or (superbonus_ok is False) or (potenza_ok is False):
        status = "not_eligible_producer"
    elif (not needs_setup) and (regime_ok is True) and (data_ok is True) and (superbonus_ok is True):
        status = "eligible"
    else:
        status = "partial"

    checks = [
        {
            "key": "regime",
            "ok": regime_ok,
            "label": (
                "Già in regime CER"
                if already_in_cer
                else (
                    "Regime Ritiro Dedicato (RID)"
                    if regime_ok
                    else "Regime SSP (richiede passaggio a RID)"
                )
            ),
        },
        {
            "key": "data",
            "ok": data_ok,
            "label": (
                "Attivato dopo l'08/08/2025"
                if data_ok is True
                else (
                    "Connesso entro l'08/08/2025 (non incentivabile come produttore)"
                    if data_ok is False
                    else "Data attivazione da inserire (> 08/08/2025)"
                )
            ),
        },
        {
            "key": "superbonus",
            "ok": superbonus_ok,
            "label": (
                "No Superbonus 110%"
                if superbonus_ok
                else "Superbonus 110% (non incentivabile CER)"
            ),
        },
        {
            "key": "potenza",
            "ok": potenza_ok,
            "label": (
                "Potenza ≤ 1 MW"
                if potenza_ok is True
                else (
                    "Potenza > 1 MW (limite GSE)"
                    if potenza_ok is False
                    else "Potenza da inserire (≤ 1 MW)"
                )
            ),
        },
    ]

    return {
        "status": status,
        "eligible_producer": status == "eligible",
        "already_in_cer": already_in_cer,
        "checks": checks,
        "priority_area": priority_area,
        "area_label": area_label,
        "imm_kwh": round(float(imm_kwh or 0.0), 0),
        "free_until": "31/12/2027",
        "url": CER_CARBONZERO_URL,
    }


def _r(val: float | None, ndigits: int = 2) -> float | None:
    if val is None:
        return None
    return round(float(val), ndigits)


def _pct_diff(measured: float | None, ref: float | None) -> float | None:
    if measured is None or ref is None or ref <= 0:
        return None
    return round((measured - ref) / ref * 100.0, 1)


def _days_in_month(ym: str) -> int:
    y, m = int(ym[:4]), int(ym[5:7])
    return calendar.monthrange(y, m)[1]


def _month_range(start_ym: str, end_ym: str) -> list[str]:
    sy, sm = int(start_ym[:4]), int(start_ym[5:7])
    ey, em = int(end_ym[:4]), int(end_ym[5:7])
    out: list[str] = []
    y, m = sy, sm
    while (y, m) <= (ey, em):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


def _fmt_it(val: float, dec: int = 1) -> str:
    return f"{val:.{dec}f}".replace(".", ",")


def _parse_it_date(s: str | None) -> date | None:
    if not s:
        return None
    raw = str(s).strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _add_months(ym: str, delta: int) -> tuple[int, int]:
    y, m = int(ym[:4]), int(ym[5:7])
    total = (y * 12 + (m - 1)) + delta
    return total // 12, (total % 12) + 1


def _learn_gse_schedule(manual_monthly: dict[str, dict[str, Any]]) -> dict[str, int]:
    """Derive actual GSE measure acquisition (M+1) and valuta (M+2) day ranges from stored 2026+ data."""
    acq_days: list[int] = []
    val_days: list[int] = []
    for ym, rec in manual_monthly.items():
        if len(ym) != 7:
            continue
        m1_y, m1_m = _add_months(ym, 1)
        d_acq = _parse_it_date(rec.get("gse_data_acquisizione"))
        if d_acq and (d_acq.year, d_acq.month) == (m1_y, m1_m):
            acq_days.append(d_acq.day)
        m2_y, m2_m = _add_months(ym, 2)
        d_val = _parse_it_date(rec.get("gse_data_valuta"))
        if d_val and (d_val.year, d_val.month) == (m2_y, m2_m):
            val_days.append(d_val.day)
    return {
        "acq_min": min(acq_days) if acq_days else 11,
        "acq_max": max(acq_days) if acq_days else 15,
        "inv_day": 25,
        "val_min": min(val_days) if val_days else 27,
        "val_max": max(val_days) if val_days else 30,
        "samples_acq": len(acq_days),
        "samples_val": len(val_days),
    }


def _gse_expected_dates(ym: str, sched: dict[str, int]) -> dict[str, Any]:
    y1, m1 = _add_months(ym, 1)
    dim1 = calendar.monthrange(y1, m1)[1]
    acq_min = min(sched["acq_min"], dim1)
    acq_max = min(sched["acq_max"], dim1)
    inv_day = min(sched["inv_day"], dim1)

    y2, m2 = _add_months(ym, 2)
    dim2 = calendar.monthrange(y2, m2)[1]
    val_min = min(sched["val_min"], dim2)
    val_max = min(sched["val_max"], dim2)

    return {
        "misura_due": date(y1, m1, acq_max),
        "fattura_due": date(y1, m1, inv_day),
        "valuta_due": date(y2, m2, val_max),
        "acq_range": f"{acq_min}–{acq_max}/{m1:02d}",
        "fattura_lbl": f"~{inv_day}/{m1:02d}",
        "val_range": f"{val_min}–{val_max}/{m2:02d}",
    }


def _parse_optional_nonneg_float(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        if isinstance(raw, str):
            raw = raw.strip().replace(",", ".")
            if raw == "":
                return None
        val = float(raw)
        if val != val:  # NaN
            return None
        return max(0.0, val)
    except (TypeError, ValueError):
        return None


def _build_two_phase_payback(
    *,
    inv_netto_bonus: float,
    inv_netto_fiscale: float,
    detrazione_annua: float,
    detrazione_anni: int,
    realized_segments: list[tuple[float, float]],
    future_annual_benefit: float,
    horizon_years: int = 15,
    max_search_years: int = 30,
) -> dict[str, Any]:
    """Compute exact two-phase payback: frozen realized history + future projection on remaining capital."""
    max_t = float(max(horizon_years, max_search_years))
    raw_segments: list[tuple[float, float, float, bool]] = []
    t_cur = 0.0
    for dt_raw, ben_eur in realized_segments:
        dt = float(dt_raw or 0.0)
        if dt <= 0.0:
            continue
        raw_segments.append((t_cur, t_cur + dt, float(ben_eur or 0.0) / dt, True))
        t_cur += dt

    elapsed_years = t_cur
    if elapsed_years < max_t:
        raw_segments.append((elapsed_years, max_t, max(0.0, float(future_annual_benefit or 0.0)), False))

    # Collect all integer year boundaries so each atomic sub-segment lies within a single integer year (k-1, k]
    year_bounds = [float(y) for y in range(1, int(max_t) + 1)]
    atomic: list[tuple[float, float, float, bool]] = []
    for t0, t1, rate_lordo, is_real in raw_segments:
        if t1 <= t0 + 1e-12:
            continue
        cuts = [t0]
        for yb in year_bounds:
            if t0 + 1e-12 < yb < t1 - 1e-12:
                cuts.append(yb)
        cuts.append(t1)
        for i in range(len(cuts) - 1):
            a, b = cuts[i], cuts[i + 1]
            if b - a > 1e-12:
                atomic.append((a, b, rate_lordo, is_real))

    cum_lordo = -float(inv_netto_bonus)
    cum_netto = -float(inv_netto_bonus)
    cum_semplice = -float(inv_netto_fiscale)

    payback_lordo: float | None = None
    payback_lordo_raggiunto = False
    payback_netto: float | None = None
    payback_netto_raggiunto = False
    payback_semplice: float | None = None
    payback_semplice_raggiunto = False

    cashflow_15y: list[dict[str, Any]] = [
        {
            "anno": 0,
            "label": "Avvio",
            "cumulato_lordo": round(cum_lordo, 2),
            "cumulato_netto": round(cum_netto, 2),
            "is_real": True,
        }
    ]
    recorded_years: set[int] = set()

    for a, b, rate_lordo, is_real in atomic:
        dt = b - a
        # Determine integer year k (1-indexed) containing midpoint of (a, b]
        mid = 0.5 * (a + b)
        yr_idx = int(mid) + 1
        rate_det = detrazione_annua if yr_idx <= detrazione_anni else 0.0

        d_lordo = rate_lordo * dt
        d_netto = (rate_lordo + rate_det) * dt
        d_semp = d_lordo

        prev_lordo = cum_lordo
        prev_netto = cum_netto
        prev_semp = cum_semplice

        cum_lordo += d_lordo
        cum_netto += d_netto
        cum_semplice += d_semp

        if inv_netto_bonus > 0:
            if payback_lordo is None and prev_lordo < 0.0 <= cum_lordo and d_lordo > 0.0:
                payback_lordo = a + (-prev_lordo / d_lordo) * dt
                payback_lordo_raggiunto = is_real
            if payback_netto is None and prev_netto < 0.0 <= cum_netto and d_netto > 0.0:
                payback_netto = a + (-prev_netto / d_netto) * dt
                payback_netto_raggiunto = is_real
        if inv_netto_fiscale > 0:
            if payback_semplice is None and prev_semp < 0.0 <= cum_semplice and d_semp > 0.0:
                payback_semplice = a + (-prev_semp / d_semp) * dt
                payback_semplice_raggiunto = is_real

        yr_end = int(round(b))
        if abs(b - yr_end) < 1e-9 and 1 <= yr_end <= horizon_years and yr_end not in recorded_years:
            recorded_years.add(yr_end)
            det_yr = detrazione_annua if yr_end <= detrazione_anni else 0.0
            cashflow_15y.append({
                "anno": yr_end,
                "label": f"Anno {yr_end}",
                "cumulato_lordo": round(cum_lordo, 2),
                "cumulato_netto": round(cum_netto, 2),
                "detrazione_anno": round(det_yr, 2),
                "is_real": yr_end <= elapsed_years + 1e-9,
            })

    return {
        "cashflow_15y": cashflow_15y,
        "elapsed_years": round(elapsed_years, 3),
        "payback_netto_anni": _r(payback_netto, 1),
        "payback_netto_raggiunto": payback_netto_raggiunto,
        "payback_lordo_anni": _r(payback_lordo, 1),
        "payback_lordo_raggiunto": payback_lordo_raggiunto,
        "payback_netto_semplice_anni": _r(payback_semplice, 1),
        "payback_netto_semplice_raggiunto": payback_semplice_raggiunto,
    }


def _build_diagnostics(
    *,
    months_out: list[dict[str, Any]],
    manual_monthly: dict[str, dict[str, Any]],
    asm_daily: dict[str, dict[str, Any]],
    ha_daily: dict[str, dict[str, float]],
    activation_date: str,
    pv_asm_imm: float,
    pv_shelly_imm_m: float,
    pv_tesla_imm_m: float,
    pv_prezzo_marg_medio_kwh: float | None,
    tariffa_ac: float,
    gse_schedule: dict[str, int],
    today_date: date,
    forn_lbl: str = "Fornitore",
    dist_lbl: str = "Distributore",
    meter_lbl: str = "Meter",
    inv_lbl: str = "Inverter",
    ha_configured: bool = True,
    regime_gse: str = "RID",
) -> list[dict[str, str]]:
    """Generate live, data-driven anomaly & consistency checks."""
    items: list[dict[str, str]] = []
    pv_rows = [m for m in months_out if m.get("is_pv_era")]

    # 1. Immissione distributore vs meter / inverter (era FV) + drift recente
    diff_sh_imm_pct = _pct_diff(pv_shelly_imm_m, pv_asm_imm)
    diff_te_imm_pct = _pct_diff(pv_tesla_imm_m, pv_asm_imm)
    if ha_configured and pv_asm_imm > 0 and diff_sh_imm_pct is not None:
        if 0.0 <= diff_sh_imm_pct <= 3.5:
            sev = "ok"
            note = f"Scarto fisiologico tra {meter_lbl} e contatore {dist_lbl} (compatibile con perdite sul cavo e tolleranze misura)."
        elif (-1.0 <= diff_sh_imm_pct < 0.0) or (3.5 < diff_sh_imm_pct <= 6.0):
            sev = "warning"
            note = "Scarto leggermente fuori dalla fascia attesa (0% ÷ +3,5%): verificare perdite di linea o calibrazione sensori."
        else:
            sev = "alert"
            note = f"Scarto anomalo in immissione: controllare morsetti CT {meter_lbl}, eventuali fasi invertite o guasti sul montante."
        te_txt = f" · {inv_lbl} {'+' if (diff_te_imm_pct or 0) > 0 else ''}{_fmt_it(diff_te_imm_pct or 0, 1)}%" if diff_te_imm_pct is not None else ""
        items.append({
            "id": "imm_diff",
            "severity": sev,
            "title": f"Immissione era FV: {meter_lbl} / {inv_lbl} vs {dist_lbl}",
            "metric": f"{meter_lbl} {'+' if diff_sh_imm_pct > 0 else ''}{_fmt_it(diff_sh_imm_pct, 1)}%{te_txt}",
            "detail": (
                f"Totale periodo FV: {dist_lbl} {_fmt_it(pv_asm_imm, 1)} kWh, {meter_lbl} {_fmt_it(pv_shelly_imm_m, 1)} kWh"
                + (f", {inv_lbl} {_fmt_it(pv_tesla_imm_m, 1)} kWh" if pv_tesla_imm_m > 0 else "")
                + f". {note}"
            ),
        })

        # Drift check on latest complete PV month with >= 50 kWh export
        cand_imm = [
            m for m in pv_rows
            if not m.get("is_partial_asm_imm")
            and (m.get("asm_immissione") or 0.0) >= 50.0
            and m.get("shelly_immissione") is not None
        ]
        if cand_imm:
            last_m = cand_imm[-1]
            last_pct = _pct_diff(last_m["shelly_immissione"], last_m["asm_immissione"])
            if last_pct is not None and abs(last_pct - diff_sh_imm_pct) > 2.5:
                items.append({
                    "id": "imm_drift",
                    "severity": "warning",
                    "title": f"Variazione recente in immissione ({last_m['month']})",
                    "metric": f"{'+' if last_pct > 0 else ''}{_fmt_it(last_pct, 1)}% vs media {'+' if diff_sh_imm_pct > 0 else ''}{_fmt_it(diff_sh_imm_pct, 1)}%",
                    "detail": (
                        f"Nell'ultimo mese completo ({last_m['month']}, {dist_lbl} {_fmt_it(last_m['asm_immissione'], 1)} kWh vs "
                        f"{meter_lbl} {_fmt_it(last_m['shelly_immissione'], 1)} kWh) lo scarto si discosta di oltre 2,5 punti "
                        "percentuali dalla media storica."
                    ),
                })

    # 2. Prelievo extra distributore rispetto a meter (era FV)
    prel_pairs: list[tuple[str, float]] = []
    if ha_configured:
        for m in pv_rows:
            ap = m.get("asm_prelievo")
            sp = m.get("shelly_prelievo")
            if ap is not None and sp is not None:
                prel_pairs.append((m["month"], ap - sp))
    if prel_pairs:
        extra_tot = sum(v for _, v in prel_pairs)
        avg_m = extra_tot / len(prel_pairs)
        max_ym, max_val = max(prel_pairs, key=lambda x: x[1])
        last_ym, last_val = prel_pairs[-1]
        unit_eur = pv_prezzo_marg_medio_kwh if pv_prezzo_marg_medio_kwh else tariffa_ac
        est_eur = max(0.0, extra_tot) * unit_eur
        if avg_m < 2.0 and last_val < 5.0:
            sev = "ok"
            hint = f"Allineamento ottimo tra contatore {dist_lbl} e {meter_lbl}."
        elif avg_m <= 12.0 and last_val <= 20.0:
            sev = "info"
            hint = f"Compatibile con consumi a monte {meter_lbl} e pendolazione accumulo sui registri separati A+/A−."
        else:
            sev = "warning"
            hint = f"Scarto elevato: verificare carichi a monte di {meter_lbl}, disconnessioni HA o regolazione accumulo."
        items.append({
            "id": "prel_extra",
            "severity": sev,
            "title": f"Prelievo extra {dist_lbl} rispetto a {meter_lbl} (era FV)",
            "metric": f"{'+' if extra_tot > 0 else ''}{_fmt_it(extra_tot, 1)} kWh (~€{_fmt_it(est_eur, 0)})",
            "detail": (
                f"Media {'+' if avg_m > 0 else ''}{_fmt_it(avg_m, 1)} kWh/mese su {len(prel_pairs)} mesi · "
                f"picco {max_ym} ({'+' if max_val > 0 else ''}{_fmt_it(max_val, 1)} kWh) · "
                f"ultimo {last_ym} ({'+' if last_val > 0 else ''}{_fmt_it(last_val, 1)} kWh). {hint}"
            ),
        })

    # 3. Coerenza Bollette Unoenergy vs Contatore ASM (unoenergy_kwh è sempre per singolo mese)
    bill_checked = 0
    bill_max_delta = 0.0
    bill_bad: list[str] = []
    for m in months_out:
        u_kwh = m.get("unoenergy_kwh")
        if u_kwh is None:
            continue
        if m.get("is_partial_asm_prel") or m.get("asm_prelievo") is None:
            continue
        asm_billed = float(m["asm_prelievo"])
        delta = u_kwh - asm_billed
        bill_checked += 1
        bill_max_delta = max(bill_max_delta, abs(delta))
        if abs(delta) > max(5.0, 0.05 * asm_billed):
            bill_bad.append(f"{m['month']} ({'+' if delta > 0 else ''}{_fmt_it(delta, 1)} kWh)")
    if bill_bad:
        items.append({
            "id": "uno_check",
            "severity": "warning",
            "title": f"Differenza kWh {forn_lbl} vs {dist_lbl}",
            "metric": f"{len(bill_bad)} bollett{'a' if len(bill_bad) == 1 else 'e'} fuori soglia",
            "detail": f"Scostamento >5% (o >5 kWh) su: {', '.join(bill_bad)}. Controllare se presenti letture stimate o conguagli.",
        })
    elif bill_checked > 0:
        items.append({
            "id": "uno_check",
            "severity": "ok",
            "title": f"Coerenza kWh {forn_lbl} vs {dist_lbl}",
            "metric": f"{bill_checked} bollette OK",
            "detail": f"Tutte le bollette complete coincidono con i CSV {dist_lbl} (scarto massimo {_fmt_it(bill_max_delta, 1)} kWh).",
        })

    # 4. Coerenza Misure GSE vs Distributore & Scadenzario fatturazione/pagamenti
    gse_checked = 0
    gse_max_delta = 0.0
    gse_bad: list[str] = []
    gse_overdue: list[str] = []
    gse_pending_inv: list[str] = []
    gse_on_track: list[str] = []
    for m in pv_rows:
        ym = m["month"]
        manual = manual_monthly.get(ym, {})
        g_netta = manual.get("gse_energia_netta")
        a_imm = m.get("asm_immissione")
        if g_netta is not None and a_imm is not None:
            delta = float(g_netta) - float(a_imm)
            gse_checked += 1
            gse_max_delta = max(gse_max_delta, abs(delta))
            if abs(delta) > 1.0:
                gse_bad.append(f"{ym} ({'+' if delta > 0 else ''}{_fmt_it(delta, 2)} kWh)")
        if regime_gse != "SSP" and m.get("gse_rid_raw") is None and ((a_imm or 0) > 0 or (m.get("shelly_immissione") or 0) > 0):
            exp = _gse_expected_dates(ym, gse_schedule)
            stato = (manual.get("gse_stato_misura") or "").strip().lower()
            if today_date > exp["valuta_due"]:
                why = "misura Assente" if stato == "assente" else "misura/fattura/pagamento"
                gse_overdue.append(f"{ym} ({why}, valuta attesa {exp['val_range']})")
            elif today_date > exp["fattura_due"]:
                gse_pending_inv.append(f"{ym} (fattura {exp['fattura_lbl']} · valuta {exp['val_range']})")
            else:
                gse_on_track.append(f"{ym} (mis. {exp['acq_range']} · fatt. {exp['fattura_lbl']} · val. {exp['val_range']})")
    if regime_gse == "SSP":
        items.append({
            "id": "gse_ssp_info",
            "severity": "info",
            "title": "Regime Scambio Sul Posto (SSP)",
            "metric": "Conguaglio annuale",
            "detail": "In regime SSP il GSE eroga acconti semestrali e il conguaglio annuale entro giugno dell'anno successivo (nessun avviso mensile M+2).",
        })
    if gse_bad:
        items.append({
            "id": "gse_diff",
            "severity": "warning",
            "title": f"Differenza misure GSE {regime_gse} vs {dist_lbl}",
            "metric": f"{len(gse_bad)} mes{'e' if len(gse_bad) == 1 else 'i'} >1 kWh",
            "detail": f"Scarto tra energia netta GSE e immissione {dist_lbl} su: {', '.join(gse_bad)}.",
        })
    if regime_gse != "SSP" and (gse_overdue or gse_pending_inv or gse_on_track):
        if gse_overdue:
            sched_sev = "alert"
            sched_metric = f"{len(gse_overdue)} in ritardo"
        elif gse_pending_inv:
            sched_sev = "warning"
            sched_metric = f"{len(gse_pending_inv)} fatt. mancante"
        else:
            sched_sev = "info"
            sched_metric = f"Misure {gse_schedule['acq_min']}–{gse_schedule['acq_max']} M+1 · Valuta {gse_schedule['val_min']}–{gse_schedule['val_max']} M+2"
        parts: list[str] = []
        if gse_overdue:
            parts.append(f"IN RITARDO: {', '.join(gse_overdue)}")
        if gse_pending_inv:
            parts.append(f"Misura/fattura attese: {', '.join(gse_pending_inv)}")
        if gse_on_track:
            parts.append(f"Nei termini: {', '.join(gse_on_track)}")
        parts.append(
            f"Ciclo reale osservato: acquisizione {gse_schedule['acq_min']}–{gse_schedule['acq_max']} del mese M+1, "
            f"fattura ~20–25 M+1, bonifico {gse_schedule['val_min']}–{gse_schedule['val_max']} M+2."
        )
        items.append({
            "id": "gse_schedule",
            "severity": sched_sev,
            "title": "Scadenzario e fatturazione GSE RID",
            "metric": sched_metric,
            "detail": " · ".join(parts),
        })
    if gse_checked > 0 and not gse_bad:
        items.append({
            "id": "gse_ok",
            "severity": "ok",
            "title": f"Coerenza misure GSE vs {dist_lbl}",
            "metric": f"{gse_checked} mesi allineati",
            "detail": f"L'energia netta nei file GSE coincide con i CSV {dist_lbl} (scarto massimo {_fmt_it(gse_max_delta, 3)} kWh).",
        })

    # 5. Buchi / picchi giornalieri HA vs distributore (era FV) & divergenza meter vs inverter
    if ha_configured and asm_daily:
        sh_prel_map = ha_daily.get("shelly_prelievo", {})
        sh_imm_map = ha_daily.get("shelly_immissione", {})
        dropouts: list[str] = []
        spikes: list[tuple[str, float, str]] = []
        for d in sorted(asm_daily.keys()):
            if activation_date and d < activation_date:
                continue
            av = asm_daily[d]
            ap = float(av["prelievo"]) if av.get("prelievo") is not None else None
            ai = float(av["immissione"]) if av.get("immissione") is not None else None
            sp = float(sh_prel_map.get(d, 0.0))
            si = float(sh_imm_map.get(d, 0.0))
            if ((ap is not None and ap > 1.0) or (ai is not None and ai > 2.0)) and sp == 0.0 and si == 0.0:
                dropouts.append(d)
                continue
            if ap is not None and abs(sp - ap) > 5.0:
                spikes.append((d, sp - ap, "prelievo"))
            elif ai is not None and abs(si - ai) > 5.0:
                spikes.append((d, si - ai, "immissione"))

        if dropouts:
            items.append({
                "id": "ha_dropouts",
                "severity": "alert",
                "title": f"Buchi giornalieri Home Assistant / {meter_lbl}",
                "metric": f"{len(dropouts)} giorn{'o' if len(dropouts) == 1 else 'i'} a zero",
                "detail": f"Giorni con flusso {dist_lbl} attivo ma {meter_lbl} a 0 kWh (ultimi: {', '.join(dropouts[-3:])}). Verificare uptime Wi-Fi/HA.",
            })
        elif spikes:
            worst_d, worst_delta, worst_kind = max(spikes, key=lambda x: abs(x[1]))
            latest_d, latest_delta, latest_kind = spikes[-1]
            items.append({
                "id": "ha_spikes",
                "severity": "warning",
                "title": f"Picchi giornalieri {meter_lbl} vs {dist_lbl} (>5 kWh)",
                "metric": f"{len(spikes)} giorn{'o' if len(spikes) == 1 else 'i'} anomali",
                "detail": (
                    f"Picco massimo: {worst_d} ({worst_kind} {'+' if worst_delta > 0 else ''}{_fmt_it(worst_delta, 2)} kWh)"
                    + (
                        f" · ultimo: {latest_d} ({latest_kind} {'+' if latest_delta > 0 else ''}{_fmt_it(latest_delta, 2)} kWh)."
                        if latest_d != worst_d
                        else "."
                    )
                ),
            })
        else:
            items.append({
                "id": "ha_days_ok",
                "severity": "ok",
                "title": f"Continuità giornaliera HA vs {dist_lbl} (era FV)",
                "metric": "Nessun buco rilevato",
                "detail": f"Tutti i giorni con dati {dist_lbl} in era FV hanno corrispondenza regolare su {meter_lbl} senza picchi >5 kWh.",
            })

    if ha_configured and pv_tesla_imm_m > 0 and pv_shelly_imm_m > 0:
        sh_vs_te = _pct_diff(pv_tesla_imm_m, pv_shelly_imm_m)
        if sh_vs_te is not None and abs(sh_vs_te) > 4.0:
            items.append({
                "id": "tesla_vs_shelly",
                "severity": "warning",
                "title": f"Divergenza immissione {inv_lbl} vs {meter_lbl}",
                "metric": f"{'+' if sh_vs_te > 0 else ''}{_fmt_it(sh_vs_te, 1)}%",
                "detail": (
                    f"{inv_lbl} ({_fmt_it(pv_tesla_imm_m, 1)} kWh) e {meter_lbl} ({_fmt_it(pv_shelly_imm_m, 1)} kWh) "
                    "divergono oltre il 4%: controllare taratura TA o continuità acquisizione."
                ),
            })

    rank = {"alert": 0, "warning": 1, "info": 2, "ok": 3}
    items.sort(key=lambda x: rank.get(x["severity"], 9))
    return items


def compute_dashboard(
    store_data: dict[str, Any],
    ha_daily: dict[str, dict[str, float]],
    drill_month: str | None = None,
) -> dict[str, Any]:
    """Compute complete monthly comparison, KPIs, payback curve, and anomalies."""
    cfg = store_data.get("config", {})
    asm_daily: dict[str, dict[str, Any]] = store_data.get("asm_daily", {})
    manual_monthly: dict[str, dict[str, Any]] = store_data.get("monthly", {})

    forn_lbl = str(cfg.get("fornitore_nome") or "Fornitore").strip()
    dist_lbl = str(cfg.get("distributore_nome") or "Distributore").strip()
    meter_lbl = str(cfg.get("meter_nome") or "Meter").strip()
    inv_lbl = str(cfg.get("inverter_nome") or "Inverter").strip()
    ha_entities = cfg.get("ha_entities") or {}
    ha_configured = any(bool(str(v or "").strip()) for v in ha_entities.values())
    needs_setup = bool(not str(cfg.get("pod") or "").strip() and not ha_configured and not asm_daily and not manual_monthly)

    today_date = datetime.now(ROME_TZ).date()
    today_str = today_date.isoformat()

    # Determine month range dynamically from earliest date across all datasets + activation date
    all_months_seen: set[str] = {today_str[:7]}
    all_months_seen.update(d[:7] for d in asm_daily if len(d) >= 7)
    all_months_seen.update(k for k in manual_monthly if len(k) == 7)
    for series in ha_daily.values():
        all_months_seen.update(d[:7] for d in series if len(d) >= 7)

    raw_activation = str(cfg.get("data_attivazione") or "").strip()
    if len(raw_activation) >= 7:
        activation_date = raw_activation if len(raw_activation) >= 10 else f"{raw_activation[:7]}-01"
        activation_ym = activation_date[:7]
        all_months_seen.add(activation_ym)
    else:
        activation_ym = min(all_months_seen)
        activation_date = f"{activation_ym}-01"

    min_ym = min(all_months_seen)
    max_ym = max(all_months_seen)
    months_list = _month_range(min_ym, max_ym)
    available_years = sorted({ym[:4] for ym in months_list}, reverse=True)

    # Dynamic year-over-year comparison: latest year with data vs previous year if it has data
    compare_year = available_years[0]
    prev_yr = str(int(compare_year) - 1)
    baseline_year: str | None = prev_yr if any(d.startswith(f"{prev_yr}-") and v.get("prelievo") is not None for d, v in asm_daily.items()) else None

    tariffa_ac = float(cfg.get("tariffa_autoconsumo_eur_kwh") if cfg.get("tariffa_autoconsumo_eur_kwh") is not None else 0.26)
    gse_est_price = float(cfg.get("prezzo_gse_stima_eur_kwh") if cfg.get("prezzo_gse_stima_eur_kwh") is not None else 0.125)
    annual_gse_fee = float(cfg.get("costo_annuale_gse_eur") if cfg.get("costo_annuale_gse_eur") is not None else 8.54)
    regime_gse = str(cfg.get("regime_gse") or "RID").strip().upper()
    if regime_gse not in ("RID", "SSP", "CER"):
        regime_gse = "RID"
    includi_cer = bool(cfg.get("includi_cer", False)) or (regime_gse == "CER")
    usa_prezzo_reale = bool(cfg.get("usa_prezzo_reale_bolletta", True))
    usa_stima_gse_adattiva = bool(cfg.get("usa_stima_gse_adattiva", True))
    sim_ac_futuro = _parse_optional_nonneg_float(cfg.get("sim_ac_futuro_eur_kwh"))
    sim_gse_futuro = _parse_optional_nonneg_float(cfg.get("sim_gse_futuro_eur_kwh"))
    costo_batteria_eur = float(cfg.get("costo_batteria_eur") or 0.0)
    costo_batteria_incluso = bool(cfg.get("costo_batteria_incluso", True))
    batteria_kwh = float(cfg.get("batteria_kwh") or 0.0)
    investimento_base = float(cfg.get("investimento_eur") or 0.0)
    batteria_extra_eur = 0.0 if costo_batteria_incluso else max(0.0, costo_batteria_eur)
    investimento = investimento_base + batteria_extra_eur
    bonus_tesla = float(cfg.get("bonus_tesla_eur") or 0.0)
    detrazione_pct = float(cfg.get("detrazione_pct") if cfg.get("detrazione_pct") is not None else 50.0)
    detrazione_anni = max(1, int(cfg.get("detrazione_anni") or 10))
    quota_fissa_ref = float(cfg.get("quota_fissa_bolletta_mese_eur") if cfg.get("quota_fissa_bolletta_mese_eur") is not None else 15.0)

    # Strictly per-month (or its exact bimestral bill) marginal price — NEVER multi-month averaged
    monthly_bill_price: dict[str, tuple[float, str]] = {}
    for idx_m, ym_m in enumerate(months_list):
        man_m = manual_monthly.get(ym_m, {})
        pm_val = man_m.get("unoenergy_prezzo_marg_kwh")
        if pm_val is not None and float(pm_val) > 0:
            monthly_bill_price[ym_m] = (float(pm_val), "bolletta")
            if bool(man_m.get("unoenergy_bimestrale", False)) and idx_m > 0:
                prev_ym_m = months_list[idx_m - 1]
                if prev_ym_m not in monthly_bill_price:
                    monthly_bill_price[prev_ym_m] = (float(pm_val), "bimestre")

    # Precompute per-month HA market signals (PUN, Prezzo Zonale, hourly-weighted cost/compensation)
    monthly_ha_pun: dict[str, float] = {}
    monthly_ha_pzo: dict[str, float] = {}
    monthly_ha_cost_unit: dict[str, float] = {}
    monthly_ha_comp_unit: dict[str, float] = {}
    for ym_m in months_list:
        p_vals = [float(v) for d, v in ha_daily.get("ha_pun_eur_kwh", {}).items() if d.startswith(ym_m) and v is not None and float(v) > 0]
        if p_vals:
            monthly_ha_pun[ym_m] = sum(p_vals) / len(p_vals)
        z_vals = [float(v) for d, v in ha_daily.get("ha_pzo_eur_kwh", {}).items() if d.startswith(ym_m) and v is not None and float(v) > 0]
        if z_vals:
            monthly_ha_pzo[ym_m] = sum(z_vals) / len(z_vals)
        c_eur = sum(float(v) for d, v in ha_daily.get("shelly_cost_eur", {}).items() if d.startswith(ym_m) and v is not None)
        p_kwh = sum(float(v) for d, v in ha_daily.get("shelly_prelievo", {}).items() if d.startswith(ym_m) and v is not None)
        if p_kwh >= 5.0 and c_eur > 0:
            cu = c_eur / p_kwh
            if 0.04 <= cu <= 0.85:
                monthly_ha_cost_unit[ym_m] = cu
        cp_eur = sum(float(v) for d, v in ha_daily.get("shelly_comp_eur", {}).items() if d.startswith(ym_m) and v is not None)
        i_kwh = sum(float(v) for d, v in ha_daily.get("shelly_immissione", {}).items() if d.startswith(ym_m) and v is not None)
        if i_kwh >= 5.0 and cp_eur > 0:
            cpu = cp_eur / i_kwh
            if 0.02 <= cpu <= 0.60:
                monthly_ha_comp_unit[ym_m] = cpu

    def _median(vals: list[float]) -> float:
        s = sorted(vals)
        n = len(s)
        m = n // 2
        return s[m] if n % 2 == 1 else (s[m - 1] + s[m]) / 2.0

    # Auto-calibrate spreads & ratios from the user's OWN real historical months
    ac_spread_samples: list[float] = []
    for ym_m, (b_px, _b_src) in monthly_bill_price.items():
        base_pun = monthly_ha_pun.get(ym_m) or monthly_ha_cost_unit.get(ym_m)
        if base_pun is not None and b_px > base_pun:
            ac_spread_samples.append(b_px - base_pun)
    ac_spread_eur_kwh: float | None = (
        max(0.04, min(0.30, _median(ac_spread_samples)))
        if ac_spread_samples
        else None
    )

    gse_comp_ratios_full: list[float] = []
    gse_comp_ratios_all: list[float] = []
    gse_pzo_ratios_full: list[float] = []
    gse_pzo_ratios_all: list[float] = []
    gse_paid_prices: list[tuple[str, float]] = []
    for ym_m in months_list:
        if ym_m < activation_ym:
            continue
        man_m = manual_monthly.get(ym_m, {})
        g_raw = man_m.get("gse_rid_eur")
        if g_raw is None or float(g_raw) <= 0:
            continue
        gn = man_m.get("gse_energia_netta")
        if gn is None or float(gn) <= 0:
            a_days = [float(v["immissione"]) for d, v in asm_daily.items() if d.startswith(ym_m) and v.get("immissione") is not None]
            gn = sum(a_days) if a_days else None
        if gn is None or float(gn) <= 0:
            continue
        g_px = float(g_raw) / float(gn)
        gse_paid_prices.append((ym_m, g_px))
        is_full_m = ym_m != activation_ym
        if ym_m in monthly_ha_comp_unit and monthly_ha_comp_unit[ym_m] > 0:
            r_c = g_px / monthly_ha_comp_unit[ym_m]
            gse_comp_ratios_all.append(r_c)
            if is_full_m:
                gse_comp_ratios_full.append(r_c)
        if ym_m in monthly_ha_pzo and monthly_ha_pzo[ym_m] > 0:
            r_p = g_px / monthly_ha_pzo[ym_m]
            gse_pzo_ratios_all.append(r_p)
            if is_full_m:
                gse_pzo_ratios_full.append(r_p)

    comp_pool = gse_comp_ratios_full or gse_comp_ratios_all
    pzo_pool = gse_pzo_ratios_full or gse_pzo_ratios_all
    gse_comp_ratio = (
        max(0.95, min(1.12, _median(comp_pool)))
        if comp_pool
        else 1.052
    )
    gse_pzo_ratio = (
        max(0.90, min(1.15, _median(pzo_pool)))
        if pzo_pool
        else 1.052
    )

    last_bill_ym = max(monthly_bill_price.keys()) if monthly_bill_price else ""
    last_bill_price = monthly_bill_price[last_bill_ym][0] if last_bill_ym else None
    last_gse_ym, last_gse_price = gse_paid_prices[-1] if gse_paid_prices else ("", None)
    avg_gse_price = (sum(p for _, p in gse_paid_prices) / len(gse_paid_prices)) if gse_paid_prices else None
    latest_pun_ym = max(monthly_ha_pun.keys()) if monthly_ha_pun else ""
    latest_pun_price = monthly_ha_pun[latest_pun_ym] if latest_pun_ym else None
    latest_pzo_ym = max(monthly_ha_pzo.keys()) if monthly_ha_pzo else ""
    latest_pzo_price = monthly_ha_pzo[latest_pzo_ym] if latest_pzo_ym else None

    price_hints = {
        "last_bill_price": _r(last_bill_price, 4),
        "last_bill_ym": last_bill_ym,
        "ac_spread_eur_kwh": _r(ac_spread_eur_kwh, 4),
        "last_gse_price": _r(last_gse_price, 4),
        "last_gse_ym": last_gse_ym,
        "avg_gse_price": _r(avg_gse_price, 4),
        "gse_comp_ratio": _r(gse_comp_ratio, 4),
        "gse_pzo_ratio": _r(gse_pzo_ratio, 4),
        "latest_pun_price": _r(latest_pun_price, 4),
        "latest_pun_ym": latest_pun_ym,
        "latest_pzo_price": _r(latest_pzo_price, 4),
        "latest_pzo_ym": latest_pzo_ym,
    }

    ha_keys = list(ha_daily.keys())
    months_out: list[dict[str, Any]] = []
    missing_alerts: list[dict[str, Any]] = []

    # Accumulators
    prel_2025_asm = 0.0
    prel_2025_shelly = 0.0
    prel_2026_asm = 0.0
    prel_2026_shelly = 0.0
    prel_2026_tesla = 0.0

    pv_asm_prel = 0.0
    pv_asm_imm = 0.0
    pv_shelly_prel_m = 0.0
    pv_shelly_imm_m = 0.0
    pv_tesla_prel_m = 0.0
    pv_tesla_imm_m = 0.0
    pv_tesla_solar_full = 0.0
    pv_tesla_home_full = 0.0
    pv_autoconsumo_kwh = 0.0
    pv_risparmio_ac_eur = 0.0
    pv_batt_in_kwh = 0.0
    pv_batt_out_kwh = 0.0
    pv_batt_gain_eur = 0.0
    pv_f1_prel = 0.0
    pv_f2_prel = 0.0
    pv_f3_prel = 0.0
    pv_f1_imm = 0.0
    pv_f2_imm = 0.0
    pv_f3_imm = 0.0
    pv_gse_rid_reale = 0.0
    pv_gse_rid_stime = 0.0
    pv_gse_costi_annuali = 0.0
    pv_cer_eur = 0.0
    pv_unoenergy_eur = 0.0
    pv_unoenergy_energia_eur = 0.0
    pv_unoenergy_rai_eur = 0.0
    pv_marg_prices: list[float] = []
    pv_ha_cost_eur = 0.0
    pv_ha_comp_eur = 0.0
    pv_active_months = 0
    pv_active_equiv_months = 0.0
    pv_history: list[dict[str, Any]] = []

    # For 2025 monthly baseline vs PV era
    prel_2025_by_cal_month: dict[int, float] = {}
    today_date = datetime.now(ROME_TZ).date()
    today_str = today_date.isoformat()
    gse_schedule = _learn_gse_schedule(manual_monthly)

    for ym in months_list:
        dim = _days_in_month(ym)
        is_pv_era = ym >= activation_ym
        m_num = int(ym[5:7])
        manual = manual_monthly.get(ym, {})

        # ASM days in this month
        asm_prel_days = sorted(
            d for d, v in asm_daily.items() if d.startswith(ym) and v.get("prelievo") is not None
        )
        asm_imm_days = sorted(
            d for d, v in asm_daily.items() if d.startswith(ym) and v.get("immissione") is not None
        )

        asm_prel = sum(float(asm_daily[d]["prelievo"]) for d in asm_prel_days) if asm_prel_days else None
        asm_imm = sum(float(asm_daily[d]["immissione"]) for d in asm_imm_days) if asm_imm_days else None

        f1_prel = sum(float(asm_daily[d].get("f1_prel", 0.0)) for d in asm_prel_days)
        f2_prel = sum(float(asm_daily[d].get("f2_prel", 0.0)) for d in asm_prel_days)
        f3_prel = sum(float(asm_daily[d].get("f3_prel", 0.0)) for d in asm_prel_days)
        f1_imm = sum(float(asm_daily[d].get("f1_imm", 0.0)) for d in asm_imm_days)
        f2_imm = sum(float(asm_daily[d].get("f2_imm", 0.0)) for d in asm_imm_days)
        f3_imm = sum(float(asm_daily[d].get("f3_imm", 0.0)) for d in asm_imm_days)

        # HA full month totals
        ha_full: dict[str, float | None] = {}
        for k in ha_keys:
            vals = [v for d, v in ha_daily[k].items() if d.startswith(ym)]
            ha_full[k] = sum(vals) if vals else None

        # HA matched-to-ASM-days totals (apples-to-apples)
        ha_matched_prel_days = asm_prel_days
        ha_matched_imm_days = asm_imm_days
        sh_prel_m = (
            sum(ha_daily.get("shelly_prelievo", {}).get(d, 0.0) for d in ha_matched_prel_days)
            if ha_matched_prel_days
            else ha_full.get("shelly_prelievo")
        )
        te_prel_m = (
            sum(ha_daily.get("tesla_prelievo", {}).get(d, 0.0) for d in ha_matched_prel_days)
            if ha_matched_prel_days
            else ha_full.get("tesla_prelievo")
        )
        if te_prel_m == 0.0 and (ha_full.get("tesla_prelievo") or 0.0) == 0.0:
            te_prel_m = None

        sh_imm_m = (
            sum(ha_daily.get("shelly_immissione", {}).get(d, 0.0) for d in ha_matched_imm_days)
            if ha_matched_imm_days
            else ha_full.get("shelly_immissione")
        )
        te_imm_m = (
            sum(ha_daily.get("tesla_immissione", {}).get(d, 0.0) for d in ha_matched_imm_days)
            if ha_matched_imm_days
            else ha_full.get("tesla_immissione")
        )
        if te_imm_m == 0.0 and (ha_full.get("tesla_immissione") or 0.0) == 0.0:
            te_imm_m = None

        # Solar / Home / Battery (always full month from HA Tesla)
        solar_kwh = ha_full.get("tesla_solar")
        home_kwh = ha_full.get("tesla_home")
        batt_in = ha_full.get("tesla_batt_in")
        batt_out = ha_full.get("tesla_batt_out")
        ha_cost_eur = ha_full.get("shelly_cost_eur")
        ha_comp_eur = ha_full.get("shelly_comp_eur")

        # Self-consumption (full month consistency: solar - export)
        export_for_ac = ha_full.get("shelly_immissione")
        if export_for_ac is None:
            export_for_ac = asm_imm
        import_for_ss = ha_full.get("shelly_prelievo")
        if import_for_ss is None:
            import_for_ss = asm_prel

        autoconsumo_kwh: float | None = None
        autosufficienza_pct: float | None = None
        if solar_kwh is not None and solar_kwh > 0:
            exp_val = export_for_ac or 0.0
            autoconsumo_kwh = max(0.0, solar_kwh - exp_val)
            tot_need = autoconsumo_kwh + (import_for_ss or 0.0)
            if tot_need > 0:
                autosufficienza_pct = autoconsumo_kwh / tot_need * 100.0

        # Unoenergy bill values
        uno_eur = manual.get("unoenergy_eur")
        uno_periodo = manual.get("unoenergy_periodo", "")
        uno_bim = bool(manual.get("unoenergy_bimestrale", False))
        uno_kwh = manual.get("unoenergy_kwh")
        diff_uno_asm = (uno_kwh - asm_prel) if (uno_kwh is not None and asm_prel is not None) else None

        # GSE values
        gse_rid_raw = manual.get("gse_rid_eur")
        gse_netta_raw = manual.get("gse_energia_netta")
        gse_lorda_raw = manual.get("gse_energia_lorda")
        gse_cost_raw = manual.get("gse_costo_annuale_eur") or 0.0
        cer_eur = manual.get("cer_incentivo_eur") or 0.0

        gse_netta = gse_netta_raw if gse_netta_raw is not None else (asm_imm if is_pv_era else None)
        gse_lorda = gse_lorda_raw if gse_lorda_raw is not None else (gse_netta * 1.052 if gse_netta else None)
        gse_lorda_est = gse_lorda_raw is None and gse_lorda is not None

        gse_rid_est = False
        gse_est_source = ""
        if usa_stima_gse_adattiva:
            if ym in monthly_ha_comp_unit:
                gse_est_m_price = monthly_ha_comp_unit[ym] * gse_comp_ratio
                gse_est_m_src = "compenso orario HA"
            elif ym in monthly_ha_pzo:
                gse_est_m_price = monthly_ha_pzo[ym] * gse_pzo_ratio
                gse_est_m_src = "Prezzo Zonale HA"
            elif ym in monthly_ha_pun:
                gse_est_m_price = monthly_ha_pun[ym]
                gse_est_m_src = "PUN HA"
            elif last_gse_price is not None:
                gse_est_m_price = last_gse_price
                gse_est_m_src = f"ultimo GSE ({last_gse_ym})"
            else:
                gse_est_m_price = gse_est_price
                gse_est_m_src = "stima fissa"
        else:
            gse_est_m_price = gse_est_price
            gse_est_m_src = "stima fissa"
        gse_rid_eur: float | None = gse_rid_raw
        if gse_rid_eur is None and is_pv_era and (asm_imm or ha_full.get("shelly_immissione")):
            base_exp = asm_imm if asm_imm is not None else (ha_full.get("shelly_immissione") or 0.0)
            gse_rid_eur = base_exp * gse_est_m_price
            gse_rid_est = True
            gse_est_source = gse_est_m_src

        gse_eur_kwh = (
            (gse_rid_eur / gse_netta)
            if (gse_rid_eur is not None and gse_netta is not None and gse_netta > 0)
            else None
        )

        # Adaptive monthly self-consumption tariff: exact bill -> monthly PUN + calibrated spread -> nearest real bill -> fixed
        if usa_prezzo_reale:
            if ym in monthly_bill_price:
                tariffa_ac_eff, tariffa_ac_src = monthly_bill_price[ym]
            else:
                pun_ref = monthly_ha_pun.get(ym) or monthly_ha_cost_unit.get(ym)
                if pun_ref is not None and ac_spread_eur_kwh is not None:
                    tariffa_ac_eff = round(pun_ref + ac_spread_eur_kwh, 4)
                    tariffa_ac_src = "PUN + oneri bolletta"
                elif last_bill_price is not None:
                    prior_bills = [k for k in monthly_bill_price if k <= ym]
                    ref_ym = max(prior_bills) if prior_bills else last_bill_ym
                    tariffa_ac_eff = monthly_bill_price[ref_ym][0]
                    tariffa_ac_src = f"bolletta {ref_ym}"
                else:
                    tariffa_ac_eff, tariffa_ac_src = tariffa_ac, "fissa"
        else:
            tariffa_ac_eff, tariffa_ac_src = tariffa_ac, "fissa"

        # Economic benefit of PV for this month
        risp_ac_eur = (autoconsumo_kwh * tariffa_ac_eff) if autoconsumo_kwh is not None else 0.0
        cer_eff = cer_eur if includi_cer else 0.0
        gse_eff = gse_rid_eur or 0.0
        beneficio_tot_eur = risp_ac_eur + gse_eff + cer_eff - gse_cost_raw

        # Real cash balance (GSE + CER - Unoenergy - GSE fee)
        saldo_cassa_eur: float | None = None
        if uno_eur is not None or (is_pv_era and gse_rid_raw is not None):
            saldo_cassa_eur = (gse_rid_raw or 0.0) + cer_eff - (uno_eur or 0.0) - gse_cost_raw

        # Missing days info (activation month only expects days from activation_date onward)
        is_current_month = ym == today_str[:7]
        is_incipient_month = is_current_month and (today_date.day < 5) and (ym != activation_ym)
        expected_days = int(today_str[8:10]) if is_current_month else dim
        expected_imm_days = (
            max(1, dim - int(activation_date[8:10]) + 1)
            if ym == activation_ym
            else expected_days
        )
        miss_prel = max(0, expected_days - len(asm_prel_days)) if asm_prel_days else dim
        miss_imm = max(0, expected_imm_days - len(asm_imm_days)) if (is_pv_era and asm_imm_days) else (0 if not is_pv_era else expected_imm_days)

        if baseline_year and ym.startswith(f"{baseline_year}-") and asm_prel is not None:
            prel_2025_by_cal_month[m_num] = asm_prel
            prel_2025_asm += asm_prel
            prel_2025_shelly += sh_prel_m or 0.0
        if ym.startswith(f"{compare_year}-"):
            prel_2026_asm += asm_prel or 0.0
            prel_2026_shelly += sh_prel_m or 0.0
            prel_2026_tesla += te_prel_m or 0.0

        if is_pv_era:
            if ym == activation_ym and is_current_month:
                act_day = int(activation_date[8:10])
                m_equiv = max(1, int(today_str[8:10]) - act_day + 1) / dim
            elif ym == activation_ym:
                act_day = int(activation_date[8:10])
                m_equiv = max(1, dim - act_day + 1) / dim
            elif is_current_month:
                has_cur_flow = (
                    (solar_kwh or 0.0) > 0.01
                    or (asm_prel or 0.0) > 0.01
                    or (asm_imm or 0.0) > 0.01
                    or (ha_full.get("shelly_prelievo") or 0.0) > 0.01
                    or (ha_full.get("shelly_immissione") or 0.0) > 0.01
                )
                m_equiv = 0.0 if (today_date.day == 1 and not has_cur_flow) else (today_date.day / dim)
            else:
                m_equiv = 1.0

            if not (is_incipient_month and m_equiv == 0.0 and beneficio_tot_eur == 0.0):
                pv_active_months += 1
            pv_active_equiv_months += m_equiv

            pv_asm_prel += asm_prel or 0.0
            pv_asm_imm += asm_imm or 0.0
            pv_shelly_prel_m += sh_prel_m or 0.0
            pv_shelly_imm_m += sh_imm_m or 0.0
            pv_tesla_prel_m += te_prel_m or 0.0
            pv_tesla_imm_m += te_imm_m or 0.0
            pv_tesla_solar_full += solar_kwh or 0.0
            pv_tesla_home_full += home_kwh or 0.0
            pv_autoconsumo_kwh += autoconsumo_kwh or 0.0
            pv_risparmio_ac_eur += risp_ac_eur
            if batt_in is not None and batt_in > 0:
                pv_batt_in_kwh += batt_in
            if batt_out is not None and batt_out > 0:
                pv_batt_out_kwh += batt_out
            gse_m_px = gse_eur_kwh if gse_eur_kwh is not None else gse_est_m_price
            m_batt_gain_eur = 0.0
            if (batt_out or 0.0) > 0 or (batt_in or 0.0) > 0:
                m_batt_gain_eur = ((batt_out or 0.0) * tariffa_ac_eff) - ((batt_in or 0.0) * gse_m_px)
                pv_batt_gain_eur += m_batt_gain_eur
            imm_for_hist = asm_imm if asm_imm is not None else (ha_full.get("shelly_immissione") or 0.0)
            pv_history.append({
                "month": ym,
                "m_equiv": m_equiv,
                "is_incipient": is_incipient_month,
                "ben_eur": beneficio_tot_eur,
                "risp_ac_eur": risp_ac_eur,
                "gse_eff": gse_eff,
                "cer_eff": cer_eff,
                "ac_kwh": autoconsumo_kwh or 0.0,
                "imm_kwh": imm_for_hist,
                "batt_in": batt_in or 0.0,
                "batt_out": batt_out or 0.0,
                "batt_gain_eur": m_batt_gain_eur,
            })
            pv_f1_prel += f1_prel
            pv_f2_prel += f2_prel
            pv_f3_prel += f3_prel
            pv_f1_imm += f1_imm
            pv_f2_imm += f2_imm
            pv_f3_imm += f3_imm
            if gse_rid_raw is not None:
                pv_gse_rid_reale += gse_rid_raw
            else:
                pv_gse_rid_stime += gse_eff
            pv_gse_costi_annuali += gse_cost_raw
            pv_cer_eur += cer_eff
            if uno_eur is not None:
                pv_unoenergy_eur += uno_eur
                uno_rai_m = manual.get("unoenergy_canone_rai_eur") or 0.0
                uno_en_m = manual.get("unoenergy_energia_eur")
                pv_unoenergy_rai_eur += uno_rai_m
                pv_unoenergy_energia_eur += uno_en_m if uno_en_m is not None else max(0.0, uno_eur - uno_rai_m)
            if manual.get("unoenergy_prezzo_marg_kwh"):
                pv_marg_prices.append(float(manual["unoenergy_prezzo_marg_kwh"]))
            pv_ha_cost_eur += ha_cost_eur or 0.0
            pv_ha_comp_eur += ha_comp_eur or 0.0

            # Missing data alerts (compact structured rows grouped by source)
            exp_gse = _gse_expected_dates(ym, gse_schedule)
            stato_mis = (manual.get("gse_stato_misura") or "").strip().lower()
            doc_num = (manual.get("gse_numero_documento") or "").strip()
            has_export = (asm_imm or 0.0) > 0.0 or (ha_full.get("shelly_immissione") or 0.0) > 0.0 or stato_mis == "assente"
            meta_est = f"~€{_fmt_it(gse_eff, 2)} · {_fmt_it(gse_netta or 0, 0)} kWh"
            if not needs_setup and regime_gse != "SSP" and gse_rid_raw is None and has_export:
                if today_date > exp_gse["valuta_due"]:
                    short_txt = (
                        f"Misura Assente · Valuta {exp_gse['val_range']}"
                        if stato_mis == "assente"
                        else f"Misura/fattura · Valuta {exp_gse['val_range']}"
                    )
                    missing_alerts.append({
                        "month": ym,
                        "source": "gse",
                        "type": "gse_missing",
                        "severity": "alert",
                        "status": "In ritardo",
                        "short": short_txt,
                        "meta": meta_est,
                        "message": f"{ym}: GSE in ritardo — {short_txt} ({meta_est})",
                    })
                elif today_date > exp_gse["fattura_due"]:
                    miss_mis = gse_netta_raw is None or stato_mis == "assente"
                    short_txt = (
                        f"Misura & fattura · Valuta {exp_gse['val_range']}"
                        if miss_mis
                        else f"Fattura {exp_gse['fattura_lbl']} · Valuta {exp_gse['val_range']}"
                    )
                    missing_alerts.append({
                        "month": ym,
                        "source": "gse",
                        "type": "gse_missing",
                        "severity": "warning",
                        "status": "Fattura mancante",
                        "short": short_txt,
                        "meta": meta_est,
                        "message": f"{ym}: {short_txt} ({meta_est})",
                    })
                elif today_date > exp_gse["misura_due"]:
                    miss_mis = gse_netta_raw is None or stato_mis == "assente"
                    short_txt = (
                        f"Misura {exp_gse['acq_range']} · Fatt. {exp_gse['fattura_lbl']}"
                        if miss_mis
                        else f"Fattura {exp_gse['fattura_lbl']} · Valuta {exp_gse['val_range']}"
                    )
                    missing_alerts.append({
                        "month": ym,
                        "source": "gse",
                        "type": "gse_missing",
                        "severity": "warning" if miss_mis else "info",
                        "status": "Misura in ritardo" if miss_mis else "In attesa fattura",
                        "short": short_txt,
                        "meta": meta_est,
                        "message": f"{ym}: {short_txt} ({meta_est})",
                    })
                else:
                    short_txt = f"Mis. {exp_gse['acq_range']} · Val. {exp_gse['val_range']}"
                    missing_alerts.append({
                        "month": ym,
                        "source": "gse",
                        "type": "gse_missing",
                        "severity": "info",
                        "status": "Nei termini",
                        "short": short_txt,
                        "meta": meta_est,
                        "message": f"{ym}: GSE nei termini — {short_txt} ({meta_est})",
                    })
            elif not needs_setup and regime_gse != "SSP" and gse_rid_raw is not None and not doc_num:
                missing_alerts.append({
                    "month": ym,
                    "source": "gse",
                    "type": "gse_missing",
                    "severity": "info",
                    "status": "Doc. mancante",
                    "short": "Manca numero fattura/doc.",
                    "meta": f"€{_fmt_it(gse_rid_raw, 2)}",
                    "message": f"{ym}: pagamento GSE senza numero documento",
                })
            if asm_imm_days and miss_imm > 0 and not (is_current_month and miss_imm <= 3):
                missing_alerts.append({
                    "month": ym,
                    "source": "asm",
                    "type": "asm_imm_missing",
                    "severity": "info",
                    "status": "Parziale",
                    "short": "Immissione",
                    "meta": f"-{miss_imm} gg",
                    "message": f"{ym}: mancano {miss_imm} giorni di Immissione {dist_lbl}",
                })
            if asm_prel_days and miss_prel > 0 and not (is_current_month and miss_prel <= 3):
                missing_alerts.append({
                    "month": ym,
                    "source": "asm",
                    "type": "asm_prel_missing",
                    "severity": "info",
                    "status": "Parziale",
                    "short": "Prelievo",
                    "meta": f"-{miss_prel} gg",
                    "message": f"{ym}: mancano {miss_prel} giorni di Prelievo {dist_lbl}",
                })

        months_out.append({
            "month": ym,
            "days_in_month": dim,
            "is_pv_era": is_pv_era,
            "is_partial_asm_prel": bool(asm_prel_days and len(asm_prel_days) < dim),
            "is_partial_asm_imm": bool(asm_imm_days and len(asm_imm_days) < dim),
            "asm_days_prel": len(asm_prel_days),
            "asm_days_imm": len(asm_imm_days),
            "asm_prelievo": _r(asm_prel, 2),
            "asm_immissione": _r(asm_imm, 2),
            "asm_f1_prel": _r(f1_prel, 2),
            "asm_f2_prel": _r(f2_prel, 2),
            "asm_f3_prel": _r(f3_prel, 2),
            "asm_f1_imm": _r(f1_imm, 2),
            "asm_f2_imm": _r(f2_imm, 2),
            "asm_f3_imm": _r(f3_imm, 2),
            # HA matched to ASM days
            "shelly_prelievo": _r(sh_prel_m, 2),
            "tesla_prelievo": _r(te_prel_m, 2),
            "shelly_immissione": _r(sh_imm_m, 2),
            "tesla_immissione": _r(te_imm_m, 2),
            # HA full month
            "shelly_prelievo_full": _r(ha_full.get("shelly_prelievo"), 2),
            "tesla_prelievo_full": _r(ha_full.get("tesla_prelievo"), 2),
            "shelly_immissione_full": _r(ha_full.get("shelly_immissione"), 2),
            "tesla_immissione_full": _r(ha_full.get("tesla_immissione"), 2),
            # Deltas (matched)
            "diff_shelly_prel": _r((sh_prel_m - asm_prel) if (sh_prel_m is not None and asm_prel is not None) else None, 2),
            "pct_shelly_prel": _pct_diff(sh_prel_m, asm_prel),
            "diff_tesla_prel": _r((te_prel_m - asm_prel) if (te_prel_m is not None and asm_prel is not None) else None, 2),
            "pct_tesla_prel": _pct_diff(te_prel_m, asm_prel),
            "diff_shelly_imm": _r((sh_imm_m - asm_imm) if (sh_imm_m is not None and asm_imm is not None) else None, 2),
            "pct_shelly_imm": _pct_diff(sh_imm_m, asm_imm),
            "diff_tesla_imm": _r((te_imm_m - asm_imm) if (te_imm_m is not None and asm_imm is not None) else None, 2),
            "pct_tesla_imm": _pct_diff(te_imm_m, asm_imm),
            # Energy flows
            "tesla_solar": _r(solar_kwh, 2),
            "tesla_home": _r(home_kwh, 2),
            "tesla_batt_in": _r(batt_in, 2),
            "tesla_batt_out": _r(batt_out, 2),
            "autoconsumo_kwh": _r(autoconsumo_kwh, 2),
            "autosufficienza_pct": _r(autosufficienza_pct, 1),
            # Unoenergy
            "unoenergy_eur": _r(uno_eur, 2),
            "unoenergy_periodo": uno_periodo,
            "unoenergy_bimestrale": uno_bim,
            "unoenergy_kwh": _r(uno_kwh, 2),
            "unoenergy_quota_fissa_eur": _r(manual.get("unoenergy_quota_fissa_eur"), 2),
            "unoenergy_quota_consumi_eur": _r(manual.get("unoenergy_quota_consumi_eur"), 2),
            "unoenergy_quota_potenza_eur": _r(manual.get("unoenergy_quota_potenza_eur"), 2),
            "unoenergy_canone_rai_eur": _r(manual.get("unoenergy_canone_rai_eur"), 2),
            "unoenergy_energia_eur": _r(manual.get("unoenergy_energia_eur"), 2),
            "unoenergy_prezzo_marg_kwh": _r(manual.get("unoenergy_prezzo_marg_kwh"), 4),
            "unoenergy_fattura_num": manual.get("unoenergy_fattura_num", ""),
            "diff_uno_asm": _r(diff_uno_asm, 2),
            # GSE & CER
            "gse_rid_eur": _r(gse_rid_eur, 2),
            "gse_rid_raw": _r(gse_rid_raw, 2),
            "gse_rid_estimated": gse_rid_est,
            "gse_est_source": gse_est_source,
            "tariffa_ac_eff_eur_kwh": _r(tariffa_ac_eff, 4),
            "tariffa_ac_source": tariffa_ac_src,
            "gse_euro_kwh": _r(gse_eur_kwh, 4),
            "gse_energia_netta": _r(gse_netta, 3),
            "gse_energia_lorda": _r(gse_lorda, 3),
            "gse_energia_lorda_estimated": gse_lorda_est,
            "gse_costo_annuale_eur": _r(gse_cost_raw if gse_cost_raw else None, 2),
            "gse_netto_pagato_eur": _r(manual.get("gse_netto_pagato_eur"), 2),
            "gse_data_valuta": manual.get("gse_data_valuta", ""),
            "gse_numero_documento": manual.get("gse_numero_documento", ""),
            "gse_stato_pagamento": manual.get("gse_stato_pagamento", ""),
            "gse_stato_misura": manual.get("gse_stato_misura", ""),
            "gse_data_acquisizione": manual.get("gse_data_acquisizione", ""),
            "gse_picco_kw": _r(manual.get("gse_picco_kw"), 3),
            "cer_incentivo_eur": _r(cer_eur if cer_eur else None, 2),
            # HA EUR estimates
            "ha_cost_eur": _r(ha_cost_eur, 2),
            "ha_comp_eur": _r(ha_comp_eur, 2),
            # Benefit summary
            "risparmio_autoconsumo_eur": _r(risp_ac_eur, 2),
            "beneficio_totale_eur": _r(beneficio_tot_eur, 2),
            "saldo_cassa_eur": _r(saldo_cassa_eur, 2),
            "note": manual.get("note", ""),
        })

    # Detect missing Unoenergy bills from activation_ym onward (check months without eur AND not covered by a following bimestral)
    pv_rows = [m for m in months_out if m["is_pv_era"]]
    covered_by_bim: set[str] = set()
    for i, m in enumerate(pv_rows):
        if m["unoenergy_eur"] is not None and m["unoenergy_bimestrale"] and i > 0:
            covered_by_bim.add(pv_rows[i - 1]["month"])
    if not needs_setup:
        for m in pv_rows:
            if m["month"] == today_str[:7]:
                continue
            if m["unoenergy_eur"] is None and m["month"] not in covered_by_bim:
                missing_alerts.append({
                    "month": m["month"],
                    "source": "unoenergy",
                    "type": "unoenergy_missing",
                    "severity": "info",
                    "status": "Mancante",
                    "short": "Bolletta non caricata",
                    "meta": "Inserisci/carica",
                    "message": f"{m['month']}: importo bolletta {forn_lbl} mancante",
                })

    # Sort alerts chronologically
    missing_alerts.sort(key=lambda a: (a["month"], a["type"]))

    # Payback calculation: IRPEF deduction applies to full gross invoice total; Tesla bonus reduces out-of-pocket directly
    inv_netto_bonus = max(0.0, investimento - bonus_tesla)
    detrazione_tot = investimento * (detrazione_pct / 100.0)
    detrazione_annua = detrazione_tot / detrazione_anni if detrazione_anni > 0 else 0.0
    inv_netto_fiscale = max(0.0, inv_netto_bonus - detrazione_tot)

    beneficio_reale = pv_risparmio_ac_eur + pv_gse_rid_reale + pv_cer_eur - pv_gse_costi_annuali
    beneficio_con_stime = beneficio_reale + pv_gse_rid_stime

    annual_factor = 12.0 / pv_active_equiv_months if pv_active_equiv_months > 0 else 0.0

    # Recent trailing 12-month window (skip incipient day 1-4 current month when real history exists)
    has_non_incipient = any(not e.get("is_incipient") and float(e["m_equiv"]) > 0.0 for e in pv_history)
    win_months = 0.0
    win_ac_eur = 0.0
    win_gse_eur = 0.0
    win_cer_eur = 0.0
    win_ac_kwh = 0.0
    win_imm_kwh = 0.0
    win_batt_in = 0.0
    win_batt_out = 0.0
    win_batt_gain_eur = 0.0
    for entry in reversed(pv_history):
        if has_non_incipient and entry.get("is_incipient"):
            continue
        me = float(entry["m_equiv"])
        if me <= 0.0:
            continue
        rem = 12.0 - win_months
        if rem <= 1e-9:
            break
        w = 1.0 if me <= rem + 1e-9 else (rem / me)
        win_months += me * w
        win_ac_eur += entry["risp_ac_eur"] * w
        win_gse_eur += entry["gse_eff"] * w
        win_cer_eur += entry["cer_eff"] * w
        win_ac_kwh += entry["ac_kwh"] * w
        win_imm_kwh += entry["imm_kwh"] * w
        win_batt_in += entry["batt_in"] * w
        win_batt_out += entry["batt_out"] * w
        win_batt_gain_eur += entry["batt_gain_eur"] * w

    win_factor = (12.0 / win_months) if win_months > 0.0 else 0.0
    fut_ac_kwh_yr = win_ac_kwh * win_factor
    fut_imm_kwh_yr = win_imm_kwh * win_factor
    fut_cer_eur_yr = win_cer_eur * win_factor
    fut_batt_in_yr = win_batt_in * win_factor
    fut_batt_out_yr = win_batt_out * win_factor
    recent_ac_eur_yr = win_ac_eur * win_factor
    recent_gse_eur_yr = win_gse_eur * win_factor
    recent_batt_gain_yr = win_batt_gain_eur * win_factor

    recent_ac_price_eff = (recent_ac_eur_yr / fut_ac_kwh_yr) if fut_ac_kwh_yr > 0.0 else None
    recent_gse_price_eff = (recent_gse_eur_yr / fut_imm_kwh_yr) if fut_imm_kwh_yr > 0.0 else None
    beneficio_annuo_reale_recente = (
        max(0.0, recent_ac_eur_yr + recent_gse_eur_yr + fut_cer_eur_yr - annual_gse_fee)
        if win_months > 0.0
        else 0.0
    )

    sim_futuro_attivo = (sim_ac_futuro is not None) or (sim_gse_futuro is not None)
    fut_ac_eur_yr = (fut_ac_kwh_yr * sim_ac_futuro) if sim_ac_futuro is not None else recent_ac_eur_yr
    fut_gse_eur_yr = (fut_imm_kwh_yr * sim_gse_futuro) if sim_gse_futuro is not None else recent_gse_eur_yr
    beneficio_annuo_proiettato = (
        max(0.0, fut_ac_eur_yr + fut_gse_eur_yr + fut_cer_eur_yr - annual_gse_fee)
        if win_months > 0.0
        else 0.0
    )

    # Exact two-phase payback: frozen realized history + future projection on remaining capital only
    plant_pb = _build_two_phase_payback(
        inv_netto_bonus=inv_netto_bonus,
        inv_netto_fiscale=inv_netto_fiscale,
        detrazione_annua=detrazione_annua,
        detrazione_anni=detrazione_anni,
        realized_segments=[(e["m_equiv"] / 12.0, e["ben_eur"]) for e in pv_history],
        future_annual_benefit=beneficio_annuo_proiettato,
        horizon_years=15,
        max_search_years=30,
    )
    cashflow_15y = plant_pb["cashflow_15y"]
    payback_netto_anni = plant_pb["payback_netto_anni"]
    payback_lordo_anni = plant_pb["payback_lordo_anni"]
    payback_netto_semplice_anni = plant_pb["payback_netto_semplice_anni"]

    # Estimated Unoenergy fixed costs in PV period (informational)
    uno_mesi_coperti = len({m["month"] for m in pv_rows if m["unoenergy_eur"] is not None} | covered_by_bim)
    costi_fissi_stimati_eur = uno_mesi_coperti * quota_fissa_ref

    # Top daily anomalies (ASM vs Shelly)
    anomalies_prel: list[dict[str, Any]] = []
    anomalies_imm: list[dict[str, Any]] = []
    sh_prel_map = ha_daily.get("shelly_prelievo", {})
    sh_imm_map = ha_daily.get("shelly_immissione", {})
    te_prel_map = ha_daily.get("tesla_prelievo", {})
    te_imm_map = ha_daily.get("tesla_immissione", {})
    for d, v in asm_daily.items():
        if v.get("prelievo") is not None:
            a = float(v["prelievo"])
            s = sh_prel_map.get(d, 0.0)
            t = te_prel_map.get(d, 0.0)
            anomalies_prel.append({
                "date": d,
                "asm": round(a, 3),
                "shelly": round(s, 3),
                "tesla": round(t, 3),
                "diff": round(s - a, 3),
            })
        if v.get("immissione") is not None:
            a = float(v["immissione"])
            s = sh_imm_map.get(d, 0.0)
            t = te_imm_map.get(d, 0.0)
            anomalies_imm.append({
                "date": d,
                "asm": round(a, 3),
                "shelly": round(s, 3),
                "tesla": round(t, 3),
                "diff": round(s - a, 3),
            })
    anomalies_prel.sort(key=lambda x: abs(x["diff"]), reverse=True)
    anomalies_imm.sort(key=lambda x: abs(x["diff"]), reverse=True)

    # Optional daily drill-down for selected month
    daily_drill: list[dict[str, Any]] = []
    if drill_month and len(drill_month) == 7:
        dim = _days_in_month(drill_month)
        for day_num in range(1, dim + 1):
            d = f"{drill_month}-{day_num:02d}"
            av = asm_daily.get(d, {})
            ap = av.get("prelievo")
            ai = av.get("immissione")
            sp = sh_prel_map.get(d)
            si = sh_imm_map.get(d)
            tp = te_prel_map.get(d)
            ti = te_imm_map.get(d)
            sol = ha_daily.get("tesla_solar", {}).get(d)
            hm = ha_daily.get("tesla_home", {}).get(d)
            if any(x is not None for x in (ap, ai, sp, si, tp, ti, sol)):
                daily_drill.append({
                    "date": d,
                    "asm_prelievo": _r(ap, 3),
                    "shelly_prelievo": _r(sp, 3),
                    "tesla_prelievo": _r(tp, 3),
                    "diff_prel": _r((sp - ap) if (sp is not None and ap is not None) else None, 3),
                    "asm_immissione": _r(ai, 3),
                    "shelly_immissione": _r(si, 3),
                    "tesla_immissione": _r(ti, 3),
                    "diff_imm": _r((si - ai) if (si is not None and ai is not None) else None, 3),
                    "tesla_solar": _r(sol, 2),
                    "tesla_home": _r(hm, 2),
                    "f1_prel": _r(av.get("f1_prel"), 3),
                    "f2_prel": _r(av.get("f2_prel"), 3),
                    "f3_prel": _r(av.get("f3_prel"), 3),
                })

    pv_tot_need = pv_autoconsumo_kwh + pv_asm_prel
    pv_autosufficienza = (pv_autoconsumo_kwh / pv_tot_need * 100.0) if pv_tot_need > 0 else 0.0

    # Smart Pre-FV vs PV-era matched-month grid import comparison (never breaks on Jan 1)
    # Prefer strictly earlier calendar years (< activation year) to avoid partial/test activation months
    pre_pv_by_cal_month: dict[int, tuple[str, float]] = {}
    pre_pv_by_cal_month_fallback: dict[int, tuple[str, float]] = {}
    act_yr_str = activation_ym[:4]
    for m in months_out:
        if m["month"] >= activation_ym:
            continue
        mp = m["asm_prelievo"] if m["asm_prelievo"] is not None else m["shelly_prelievo_full"]
        if mp is None:
            continue
        m_num_c = int(m["month"][5:7])
        yr_c = m["month"][:4]
        pre_pv_by_cal_month_fallback[m_num_c] = (yr_c, float(mp))
        if yr_c < act_yr_str:
            pre_pv_by_cal_month[m_num_c] = (yr_c, float(mp))
    for k_m, v_m in pre_pv_by_cal_month_fallback.items():
        if k_m not in pre_pv_by_cal_month:
            pre_pv_by_cal_month[k_m] = v_m

    recent_pv_candidates = [
        m for m in pv_rows
        if not (
            m["month"] == today_str[:7]
            and today_date.day < 5
            and m["month"] != activation_ym
        )
    ][-12:]

    matched_pv_prel = 0.0
    matched_pre_pv_prel = 0.0
    matched_pre_years: list[str] = []
    for m in recent_pv_candidates:
        mp_pv = m["asm_prelievo"] if m["asm_prelievo"] is not None else m["shelly_prelievo_full"]
        m_num_c = int(m["month"][5:7])
        if mp_pv is not None and m_num_c in pre_pv_by_cal_month:
            yr_ref, pre_val = pre_pv_by_cal_month[m_num_c]
            matched_pv_prel += float(mp_pv)
            matched_pre_pv_prel += pre_val
            matched_pre_years.append(yr_ref)
    matched_months = len(matched_pre_years)
    pre_pv_year = (
        max(set(matched_pre_years), key=lambda y: (matched_pre_years.count(y), y))
        if matched_pre_years
        else (max(v[0] for v in pre_pv_by_cal_month.values()) if pre_pv_by_cal_month else None)
    )

    if matched_months > 0 and matched_pre_pv_prel > 0:
        eff_baseline_year = pre_pv_year
        compare_label = f"vs pre-FV {pre_pv_year} ({matched_months}m)"
        eff_compare_asm = matched_pv_prel
        eff_baseline_asm = matched_pre_pv_prel
        riduzione_prelievo_kwh = matched_pre_pv_prel - matched_pv_prel
        riduzione_prelievo_pct: float | None = riduzione_prelievo_kwh / matched_pre_pv_prel * 100.0
    else:
        eff_baseline_year = None
        compare_label = f"Ultimi {len(recent_pv_candidates)} mesi" if recent_pv_candidates else "Era FV"
        eff_compare_asm = sum(
            float(m["asm_prelievo"] if m["asm_prelievo"] is not None else (m["shelly_prelievo_full"] or 0.0))
            for m in recent_pv_candidates
        )
        eff_baseline_asm = 0.0
        riduzione_prelievo_kwh = 0.0
        riduzione_prelievo_pct = None

    # Optional YTD same-day YoY comparison once new year has >= 15 matched days
    yoy_ytd: dict[str, Any] = {"available": False, "year": today_date.year, "prev_year": today_date.year - 1, "days": 0}
    act_year = int(activation_ym[:4]) if len(activation_ym) >= 4 and activation_ym[:4].isdigit() else today_date.year
    if today_date.year > act_year:
        cur_y = today_date.year
        prv_y = cur_y - 1
        sol_map = ha_daily.get("tesla_solar", {})
        cur_p_sum = 0.0
        prv_p_sum = 0.0
        cur_s_sum = 0.0
        prv_s_sum = 0.0
        yoy_days = 0
        yoy_sol_days = 0
        for d_cur_str in sorted(set(asm_daily.keys()) | set(sh_prel_map.keys()) | set(sol_map.keys())):
            if not d_cur_str.startswith(f"{cur_y}-") or d_cur_str > today_str:
                continue
            mm_dd = d_cur_str[5:10]
            if mm_dd == "02-29":
                continue
            d_prv_str = f"{prv_y}-{mm_dd}"
            cur_pv = asm_daily.get(d_cur_str, {}).get("prelievo")
            if cur_pv is None:
                cur_pv = sh_prel_map.get(d_cur_str)
            prv_pv = asm_daily.get(d_prv_str, {}).get("prelievo")
            if prv_pv is None:
                prv_pv = sh_prel_map.get(d_prv_str)
            if cur_pv is not None and prv_pv is not None:
                cur_p_sum += float(cur_pv)
                prv_p_sum += float(prv_pv)
                yoy_days += 1
            cur_sv = sol_map.get(d_cur_str)
            prv_sv = sol_map.get(d_prv_str)
            if cur_sv is not None and prv_sv is not None:
                cur_s_sum += float(cur_sv)
                prv_s_sum += float(prv_sv)
                yoy_sol_days += 1
        if yoy_days >= 15:
            yoy_ytd = {
                "available": True,
                "year": cur_y,
                "prev_year": prv_y,
                "days": yoy_days,
                "prelievo_cur": round(cur_p_sum, 1),
                "prelievo_prev": round(prv_p_sum, 1),
                "prelievo_pct": _r((cur_p_sum - prv_p_sum) / prv_p_sum * 100.0, 1) if prv_p_sum > 0 else None,
                "solar_cur": round(cur_s_sum, 1),
                "solar_prev": round(prv_s_sum, 1),
                "solar_pct": _r((cur_s_sum - prv_s_sum) / prv_s_sum * 100.0, 1) if (yoy_sol_days >= 15 and prv_s_sum > 0) else None,
            }
    pv_prezzo_marg_medio = (sum(pv_marg_prices) / len(pv_marg_prices)) if pv_marg_prices else None
    diagnostics = _build_diagnostics(
        months_out=months_out,
        manual_monthly=manual_monthly,
        asm_daily=asm_daily,
        ha_daily=ha_daily,
        activation_date=activation_date,
        pv_asm_imm=pv_asm_imm,
        pv_shelly_imm_m=pv_shelly_imm_m,
        pv_tesla_imm_m=pv_tesla_imm_m,
        pv_prezzo_marg_medio_kwh=pv_prezzo_marg_medio,
        tariffa_ac=tariffa_ac,
        gse_schedule=gse_schedule,
        today_date=today_date,
        forn_lbl=forn_lbl,
        dist_lbl=dist_lbl,
        meter_lbl=meter_lbl,
        inv_lbl=inv_lbl,
        ha_configured=ha_configured,
        regime_gse=regime_gse,
    )

    # Battery ROI summary (two-phase: frozen realized history + future projection on remaining capital)
    batt_eff_pct = (pv_batt_out_kwh / pv_batt_in_kwh * 100.0) if pv_batt_in_kwh > 0 else None
    batt_cycles = (pv_batt_out_kwh / batteria_kwh) if (batteria_kwh > 0 and pv_batt_out_kwh > 0) else None
    if pv_batt_out_kwh > 0 or pv_batt_in_kwh > 0:
        if sim_futuro_attivo:
            b_ac_px_fut = sim_ac_futuro if sim_ac_futuro is not None else (recent_ac_price_eff or 0.0)
            b_gse_px_fut = sim_gse_futuro if sim_gse_futuro is not None else (recent_gse_price_eff or 0.0)
            batt_gain_annuo = max(0.0, (fut_batt_out_yr * b_ac_px_fut) - (fut_batt_in_yr * b_gse_px_fut))
        else:
            batt_gain_annuo = max(0.0, recent_batt_gain_yr)
    else:
        batt_gain_annuo = 0.0
    batt_netto_fiscale = max(0.0, costo_batteria_eur * (1.0 - detrazione_pct / 100.0)) if costo_batteria_eur > 0 else 0.0
    batt_det_tot = costo_batteria_eur * (detrazione_pct / 100.0) if costo_batteria_eur > 0 else 0.0
    batt_det_annua = (batt_det_tot / detrazione_anni) if (costo_batteria_eur > 0 and detrazione_anni > 0) else 0.0
    batt_pb = _build_two_phase_payback(
        inv_netto_bonus=costo_batteria_eur,
        inv_netto_fiscale=batt_netto_fiscale,
        detrazione_annua=batt_det_annua,
        detrazione_anni=detrazione_anni,
        realized_segments=[(e["m_equiv"] / 12.0, e["batt_gain_eur"]) for e in pv_history],
        future_annual_benefit=batt_gain_annuo,
        horizon_years=15,
        max_search_years=30,
    )
    battery_summary = {
        "has_data": pv_batt_out_kwh > 0 or pv_batt_in_kwh > 0,
        "batt_in_kwh": round(pv_batt_in_kwh, 2),
        "batt_out_kwh": round(pv_batt_out_kwh, 2),
        "efficiency_pct": _r(batt_eff_pct, 1),
        "cicli_equivalenti": _r(batt_cycles, 1),
        "gain_cumulato_eur": round(pv_batt_gain_eur, 2),
        "gain_annuo_proiettato_eur": round(batt_gain_annuo, 2),
        "costo_batteria_eur": round(costo_batteria_eur, 2),
        "costo_batteria_incluso": costo_batteria_incluso,
        "costo_netto_fiscale_eur": round(batt_netto_fiscale, 2),
        "payback_lordo_anni": batt_pb["payback_lordo_anni"],
        "payback_netto_semplice_anni": batt_pb["payback_netto_semplice_anni"],
        "payback_cassa_anni": batt_pb["payback_netto_anni"],
        "payback_cassa_raggiunto": batt_pb["payback_netto_raggiunto"],
    }

    # ARERA F1/F2/F3 summary (PV era)
    tot_prel_f = pv_f1_prel + pv_f2_prel + pv_f3_prel
    tot_imm_f = pv_f1_imm + pv_f2_imm + pv_f3_imm
    f1_p_pct = round(pv_f1_prel / tot_prel_f * 100.0, 1) if tot_prel_f > 0 else 0.0
    f2_p_pct = round(pv_f2_prel / tot_prel_f * 100.0, 1) if tot_prel_f > 0 else 0.0
    f3_p_pct = round(max(0.0, 100.0 - f1_p_pct - f2_p_pct), 1) if tot_prel_f > 0 else 0.0
    f1_i_pct = round(pv_f1_imm / tot_imm_f * 100.0, 1) if tot_imm_f > 0 else 0.0
    f2_i_pct = round(pv_f2_imm / tot_imm_f * 100.0, 1) if tot_imm_f > 0 else 0.0
    f3_i_pct = round(max(0.0, 100.0 - f1_i_pct - f2_i_pct), 1) if tot_imm_f > 0 else 0.0
    if tot_prel_f <= 0:
        fasce_hint = ""
    elif (f2_p_pct + f3_p_pct) >= 70.0:
        fasce_hint = "Prelievi concentrati in F2+F3: una tariffa bioraria o trioraria tende a essere favorevole."
    elif f1_p_pct >= 40.0:
        fasce_hint = "Quota F1 elevata (≥40%): conviene valutare una tariffa monoraria."
    else:
        fasce_hint = "Distribuzione equilibrata tra fasce: la differenza tra monoraria e bioraria è ridotta."
    fasce_summary = {
        "has_prel": tot_prel_f > 0,
        "has_imm": tot_imm_f > 0,
        "prel": {"f1": round(pv_f1_prel, 2), "f2": round(pv_f2_prel, 2), "f3": round(pv_f3_prel, 2), "f1_pct": f1_p_pct, "f2_pct": f2_p_pct, "f3_pct": f3_p_pct},
        "imm": {"f1": round(pv_f1_imm, 2), "f2": round(pv_f2_imm, 2), "f3": round(pv_f3_imm, 2), "f1_pct": f1_i_pct, "f2_pct": f2_i_pct, "f3_pct": f3_i_pct},
        "hint": fasce_hint,
    }

    cer_imm = pv_asm_imm if pv_asm_imm > 0 else max(pv_shelly_imm_m, pv_tesla_imm_m)
    cer_carbonzero = _evaluate_cer_carbonzero(
        cfg,
        regime_gse=regime_gse,
        needs_setup=needs_setup,
        imm_kwh=cer_imm,
    )

    return {
        "generated_at": datetime.now(ROME_TZ).isoformat(timespec="seconds"),
        "config": cfg,
        "months": months_out,
        "summary": {
            "needs_setup": needs_setup,
            "ha_configured": ha_configured,
            "regime_gse": regime_gse,
            "usa_prezzo_reale_bolletta": usa_prezzo_reale,
            "usa_stima_gse_adattiva": usa_stima_gse_adattiva,
            "price_hints": price_hints,
            "cer_carbonzero": cer_carbonzero,
            "battery": battery_summary,
            "fasce_arera": fasce_summary,
            "available_years": available_years,
            "compare_year": compare_year,
            "baseline_year": eff_baseline_year,
            "pre_pv_year": pre_pv_year,
            "compare_label": compare_label,
            "compare_matched_months": matched_months,
            "yoy_ytd": yoy_ytd,
            "prelievo_baseline_asm": round(eff_baseline_asm, 2),
            "prelievo_compare_asm": round(eff_compare_asm, 2),
            "prelievo_2025_asm": round(prel_2025_asm, 2),
            "prelievo_2025_shelly": round(prel_2025_shelly, 2),
            "prelievo_2026_asm": round(prel_2026_asm, 2),
            "prelievo_2026_shelly": round(prel_2026_shelly, 2),
            "prelievo_2026_tesla": round(prel_2026_tesla, 2),
            "riduzione_prelievo_kwh": round(riduzione_prelievo_kwh, 2),
            "riduzione_prelievo_pct": _r(riduzione_prelievo_pct, 1),
            "pv_active_months": pv_active_months,
            "pv_active_equiv_months": round(pv_active_equiv_months, 2),
            "pv_asm_prelievo": round(pv_asm_prel, 2),
            "pv_shelly_prelievo": round(pv_shelly_prel_m, 2),
            "pv_tesla_prelievo": round(pv_tesla_prel_m, 2),
            "pv_asm_immissione": round(pv_asm_imm, 2),
            "pv_shelly_immissione": round(pv_shelly_imm_m, 2),
            "pv_tesla_immissione": round(pv_tesla_imm_m, 2),
            "pv_diff_shelly_imm_pct": _pct_diff(pv_shelly_imm_m, pv_asm_imm),
            "pv_diff_tesla_imm_pct": _pct_diff(pv_tesla_imm_m, pv_asm_imm),
            "pv_diff_shelly_prel_pct": _pct_diff(pv_shelly_prel_m, pv_asm_prel),
            "pv_diff_tesla_prel_pct": _pct_diff(pv_tesla_prel_m, pv_asm_prel),
            "pv_tesla_solar": round(pv_tesla_solar_full, 2),
            "pv_tesla_home": round(pv_tesla_home_full, 2),
            "pv_autoconsumo_kwh": round(pv_autoconsumo_kwh, 2),
            "pv_autosufficienza_pct": round(pv_autosufficienza, 1),
            "pv_risparmio_ac_eur": round(pv_risparmio_ac_eur, 2),
            "pv_gse_rid_reale_eur": round(pv_gse_rid_reale, 2),
            "pv_gse_rid_stime_eur": round(pv_gse_rid_stime, 2),
            "pv_gse_totale_eur": round(pv_gse_rid_reale + pv_gse_rid_stime, 2),
            "pv_gse_costi_annuali_eur": round(pv_gse_costi_annuali, 2),
            "pv_cer_eur": round(pv_cer_eur, 2),
            "pv_unoenergy_eur": round(pv_unoenergy_eur, 2),
            "pv_unoenergy_energia_eur": round(pv_unoenergy_energia_eur, 2),
            "pv_unoenergy_rai_eur": round(pv_unoenergy_rai_eur, 2),
            "pv_prezzo_marg_medio_kwh": _r(pv_prezzo_marg_medio, 3),
            "pv_costi_fissi_stimati_eur": round(costi_fissi_stimati_eur, 2),
            "pv_ha_cost_eur": round(pv_ha_cost_eur, 2),
            "pv_ha_comp_eur": round(pv_ha_comp_eur, 2),
            "payback": {
                "investimento_base": round(investimento_base, 2),
                "batteria_extra_eur": round(batteria_extra_eur, 2),
                "costo_batteria_incluso": costo_batteria_incluso,
                "investimento_lordo": round(investimento, 2),
                "bonus_tesla": round(bonus_tesla, 2),
                "investimento_netto_bonus": round(inv_netto_bonus, 2),
                "detrazione_pct": detrazione_pct,
                "detrazione_anni": detrazione_anni,
                "detrazione_totale": round(detrazione_tot, 2),
                "detrazione_annua": round(detrazione_annua, 2),
                "investimento_netto_fiscale": round(inv_netto_fiscale, 2),
                "beneficio_cumulato_reale": round(beneficio_reale, 2),
                "beneficio_cumulato_con_stime": round(beneficio_con_stime, 2),
                "beneficio_annuo_proiettato": round(beneficio_annuo_proiettato, 2),
                "beneficio_annuo_reale_recente": round(beneficio_annuo_reale_recente, 2),
                "elapsed_years": plant_pb["elapsed_years"],
                "recent_window_months": round(win_months, 2),
                "recent_ac_price_eff": _r(recent_ac_price_eff, 4),
                "recent_gse_price_eff": _r(recent_gse_price_eff, 4),
                "sim_futuro_attivo": sim_futuro_attivo,
                "sim_ac_futuro_eur_kwh": _r(sim_ac_futuro, 4),
                "sim_gse_futuro_eur_kwh": _r(sim_gse_futuro, 4),
                "payback_lordo_anni": _r(payback_lordo_anni, 1),
                "payback_lordo_raggiunto": plant_pb["payback_lordo_raggiunto"],
                "payback_netto_semplice_anni": _r(payback_netto_semplice_anni, 1),
                "payback_netto_semplice_raggiunto": plant_pb["payback_netto_semplice_raggiunto"],
                "payback_netto_anni": _r(payback_netto_anni, 1),
                "payback_netto_raggiunto": plant_pb["payback_netto_raggiunto"],
                "pct_ripagato_lordo": _r((beneficio_con_stime / inv_netto_bonus * 100.0) if inv_netto_bonus > 0 else 0.0, 1),
                "pct_ripagato_netto": _r((beneficio_con_stime / inv_netto_fiscale * 100.0) if inv_netto_fiscale > 0 else 0.0, 1),
                "cashflow_15y": cashflow_15y,
            },
        },
        "missing_alerts": missing_alerts,
        "diagnostics": diagnostics,
        "anomalies": {
            "prelievo": anomalies_prel[:10],
            "immissione": anomalies_imm[:10],
        },
        "daily_drill": daily_drill,
        "meter_readings": store_data.get("meter_readings", []),
        "uploads_log": list(reversed(store_data.get("uploads_log", []))),
    }
