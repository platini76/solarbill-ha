"""Parsers for ASM quarter-hour CSV, Unoenergy PDF bills, and GSE CSV/XLSX files."""
from __future__ import annotations

import csv
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

ITALIAN_MONTHS = {
    "gennaio": 1, "gen": 1,
    "febbraio": 2, "feb": 2,
    "marzo": 3, "mar": 3,
    "aprile": 4, "apr": 4,
    "maggio": 5, "mag": 5,
    "giugno": 6, "giu": 6,
    "luglio": 7, "lug": 7,
    "agosto": 8, "ago": 8,
    "settembre": 9, "set": 9,
    "ottobre": 10, "ott": 10,
    "novembre": 11, "nov": 11,
    "dicembre": 12, "dic": 12,
}


def _easter_date(year: int) -> date:
    """Compute Western Easter Sunday (Anonymous Gregorian algorithm)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _is_italian_holiday(d: date) -> bool:
    fixed = {
        (1, 1), (1, 6), (4, 25), (5, 1), (6, 2),
        (8, 15), (11, 1), (12, 8), (12, 25), (12, 26),
    }
    if (d.month, d.day) in fixed:
        return True
    pasquetta = _easter_date(d.year) + timedelta(days=1)
    return d == pasquetta


def _arera_band(d: date, hour: int) -> str:
    """Return ARERA tariff band ('f1', 'f2', or 'f3') for a date and hour (0-23)."""
    wd = d.weekday()  # 0=Mon .. 5=Sat, 6=Sun
    if wd == 6 or _is_italian_holiday(d):
        return "f3"
    if wd == 5:
        return "f2" if 7 <= hour < 23 else "f3"
    if 8 <= hour < 19:
        return "f1"
    if (7 <= hour < 8) or (19 <= hour < 23):
        return "f2"
    return "f3"


def _parse_it_float(raw: str | None) -> float | None:
    if raw is None:
        return None
    s = str(raw).strip().replace("\xa0", "").replace("€", "").replace(" ", "")
    if not s:
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _decode_bytes(content: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    return content.decode("latin-1", errors="replace")


def parse_asm_csv(content_bytes: bytes, filename: str = "") -> dict[str, Any]:
    """Parse Italian distributor quarter-hour CSV (ASM, e-distribuzione, Portale Consumi ARERA).

    Supports:
    - Standard `POD;Grandezza;Data;00:00;...` (sums autumn DST duplicate rows within the same file)
    - e-distribuzione / Portale Consumi `Giorno;00:00 - 00:15;...` or `Data;00:15;...`
    """
    text = _decode_bytes(content_bytes)
    all_lines = [ln for ln in text.splitlines() if ln.strip()]
    if not all_lines:
        raise ValueError("File CSV distributore vuoto")

    # Locate the actual header row (skip optional metadata lines above table)
    hdr_idx = 0
    for i, ln in enumerate(all_lines[:15]):
        ll = ln.lower()
        if any(tok in ll for tok in ("00:00", "00:15", "00:00 - 00:15", "grandezza")):
            hdr_idx = i
            break
    header_line = all_lines[hdr_idx]
    delimiter = ";" if header_line.count(";") >= header_line.count(",") else ","

    reader = csv.reader(io.StringIO("\n".join(all_lines[hdr_idx:])), delimiter=delimiter)
    header = next(reader, None)
    if not header or len(header) < 4:
        raise ValueError("Header CSV distributore non riconosciuto")

    hdr_lower = [c.strip().lower() for c in header]
    is_standard_3col = len(hdr_lower) >= 4 and "grandezza" in hdr_lower[1]

    if is_standard_3col:
        slot_start_col = 3
        col_date = 2
        col_grand = 1
        col_pod = 0
    else:
        # e-distribuzione / Portale Consumi variant: Giorno/Data;00:00-00:15;...
        col_date = 0
        col_pod = None
        col_grand = None
        slot_start_col = 1
        for idx, h in enumerate(hdr_lower):
            if any(k in h for k in ("giorno", "data")):
                col_date = idx
            elif "pod" in h:
                col_pod = idx
            elif "grandezza" in h or "tipo" in h:
                col_grand = idx
            elif re.match(r"^\d{1,2}:\d{2}", h):
                slot_start_col = idx
                break

    # Infer default kind when Grandezza column is absent
    meta_txt = " ".join(all_lines[:hdr_idx]).lower() + " " + (filename or "").lower()
    inferred_kind = "prelievo"
    inferred_suffix: str | None = "prel"
    if any(k in meta_txt for k in ("immess", "immiss", "produz", "export", "cedut")):
        inferred_kind = "immissione"
        inferred_suffix = "imm"

    # Extract POD from metadata lines if present
    meta_pod_m = re.search(r"\b(IT\d{3}E\d{8})\b", "\n".join(all_lines[:hdr_idx]))
    default_pod = meta_pod_m.group(1) if meta_pod_m else ""

    # Map slot column index -> hour (0..23)
    slot_hours: list[int] = []
    for col in header[slot_start_col:]:
        m = re.match(r"^\s*(\d{1,2}):\d{2}", col)
        if m:
            slot_hours.append(int(m.group(1)))
        else:
            slot_hours.append(len(slot_hours) // 4 % 24)

    # Accumulate per (date_iso, grandezza_kind) across rows in the same file
    # so autumn DST split days (12 + 88 slots) are SUMMED properly.
    daily_totals: dict[str, dict[str, float]] = defaultdict(dict)
    daily_bands: dict[str, dict[str, float]] = defaultdict(dict)
    row_counts: dict[tuple[str, str], int] = defaultdict(int)
    pods: set[str] = set()
    if default_pod:
        pods.add(default_pod)
    dst_merged_days: set[str] = set()

    for row in reader:
        if len(row) <= slot_start_col:
            continue
        pod = row[col_pod].strip() if (col_pod is not None and col_pod < len(row)) else default_pod
        dstr = row[col_date].strip() if col_date < len(row) else ""
        if not dstr:
            continue

        dt_obj = None
        for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
            try:
                dt_obj = datetime.strptime(dstr, fmt).date()
                break
            except ValueError:
                continue
        if dt_obj is None:
            continue

        iso_d = dt_obj.isoformat()
        if col_grand is not None and col_grand < len(row) and row[col_grand].strip():
            gl = row[col_grand].strip().lower()
            if "prelev" in gl:
                kind = "prelievo"
                band_suffix: str | None = "prel"
            elif "immess" in gl or "immiss" in gl:
                kind = "immissione"
                band_suffix = "imm"
            elif "reatt" in gl:
                kind = "reattiva"
                band_suffix = None
            else:
                continue
        else:
            kind = inferred_kind
            band_suffix = inferred_suffix

        if pod:
            pods.add(pod)
        row_counts[(iso_d, kind)] += 1
        if row_counts[(iso_d, kind)] > 1:
            dst_merged_days.add(iso_d)

        raw_slots = row[slot_start_col:]
        non_empty_slots = [v.strip() for v in raw_slots if v.strip() != ""]
        is_packed_dst_row = row_counts[(iso_d, kind)] == 2 and len(non_empty_slots) == 88

        total = 0.0
        bands = {"f1": 0.0, "f2": 0.0, "f3": 0.0}
        if is_packed_dst_row:
            for idx, raw_v in enumerate(non_empty_slots):
                v = _parse_it_float(raw_v)
                if v is None:
                    continue
                total += v
                if band_suffix:
                    s_idx = idx + 8  # starts at 02:00 slot
                    hour = slot_hours[s_idx] if s_idx < len(slot_hours) else (s_idx // 4) % 24
                    bands[_arera_band(dt_obj, hour)] += v
        else:
            for idx, raw_v in enumerate(raw_slots):
                raw_s = raw_v.strip()
                if not raw_s:
                    continue
                v = _parse_it_float(raw_s)
                if v is None:
                    continue
                total += v
                if band_suffix:
                    hour = slot_hours[idx] if idx < len(slot_hours) else (idx // 4) % 24
                    bands[_arera_band(dt_obj, hour)] += v

        daily_totals[iso_d][kind] = daily_totals[iso_d].get(kind, 0.0) + total
        if band_suffix:
            for b in ("f1", "f2", "f3"):
                bk = f"{b}_{band_suffix}"
                daily_bands[iso_d][bk] = daily_bands[iso_d].get(bk, 0.0) + bands[b]

    if not daily_totals:
        raise ValueError("Nessun dato valido trovato nel file CSV distributore")

    merged_daily: dict[str, dict[str, Any]] = {}
    days_prel = 0
    days_imm = 0
    sum_prel = 0.0
    sum_imm = 0.0
    for iso_d in sorted(daily_totals):
        entry: dict[str, Any] = {}
        entry.update({k: round(v, 4) for k, v in daily_totals[iso_d].items()})
        entry.update({k: round(v, 4) for k, v in daily_bands.get(iso_d, {}).items()})
        if "prelievo" in entry:
            days_prel += 1
            sum_prel += entry["prelievo"]
        if "immissione" in entry:
            days_imm += 1
            sum_imm += entry["immissione"]
        merged_daily[iso_d] = entry

    dates_sorted = sorted(merged_daily)
    return {
        "kind": "asm",
        "filename": filename,
        "pods": sorted(pods),
        "date_min": dates_sorted[0],
        "date_max": dates_sorted[-1],
        "days_prelievo": days_prel,
        "days_immissione": days_imm,
        "sum_prelievo_kwh": round(sum_prel, 3),
        "sum_immissione_kwh": round(sum_imm, 3),
        "dst_merged_days": sorted(dst_merged_days),
        "daily": merged_daily,
    }


def _read_xlsx_rows(content_bytes: bytes) -> list[list[Any]]:
    """Minimal pure-stdlib XLSX reader (first worksheet, sharedStrings + inlineStr)."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(io.BytesIO(content_bytes)) as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", ns):
                parts = [t.text or "" for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")]
                shared.append("".join(parts))

        sheet_names = sorted(
            n for n in zf.namelist() if re.match(r"^xl/worksheets/sheet\d+\.xml$", n)
        )
        if not sheet_names:
            raise ValueError("Nessun foglio trovato nel file XLSX")

        sheet_root = ET.fromstring(zf.read(sheet_names[0]))
        rows_out: list[list[Any]] = []
        for row_el in sheet_root.findall(".//m:sheetData/m:row", ns):
            row_map: dict[int, Any] = {}
            max_col = -1
            for c_el in row_el.findall("m:c", ns):
                ref = c_el.attrib.get("r", "")
                col_letters = re.sub(r"\d+", "", ref)
                col_idx = 0
                for ch in col_letters:
                    col_idx = col_idx * 26 + (ord(ch.upper()) - ord("A") + 1)
                col_idx -= 1
                if col_idx < 0:
                    continue
                ctype = c_el.attrib.get("t", "")
                val: Any = None
                if ctype == "s":
                    v_el = c_el.find("m:v", ns)
                    if v_el is not None and v_el.text is not None:
                        try:
                            val = shared[int(v_el.text)]
                        except (ValueError, IndexError):
                            val = v_el.text
                elif ctype == "inlineStr":
                    t_parts = [t.text or "" for t in c_el.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")]
                    val = "".join(t_parts)
                else:
                    v_el = c_el.find("m:v", ns)
                    if v_el is not None and v_el.text is not None:
                        val = v_el.text
                row_map[col_idx] = val
                if col_idx > max_col:
                    max_col = col_idx
            if max_col >= 0:
                rows_out.append([row_map.get(i) for i in range(max_col + 1)])
        return rows_out


def _parse_month_from_text(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip().lower()
    if not s:
        return None
    m = re.match(r"^(\d{4})[-/](\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"
    m = re.match(r"^(\d{1,2})[-/](\d{4})$", s)
    if m:
        return f"{int(m.group(2)):04d}-{int(m.group(1)):02d}"
    m = re.match(r"^\d{1,2}[-/](\d{1,2})[-/](\d{4})$", s)
    if m:
        return f"{int(m.group(2)):04d}-{int(m.group(1)):02d}"
    for name, num in ITALIAN_MONTHS.items():
        if name in s:
            ym = re.search(r"(20\d{2})", s)
            if ym:
                return f"{int(ym.group(1)):04d}-{num:02d}"
    return None


def parse_gse_file(content_bytes: bytes, filename: str = "") -> dict[str, Any]:
    """Parse GSE CSV or XLSX files (RID payments or CER corrispettivi)."""
    lower_fn = filename.lower()
    rows: list[list[Any]] = []
    if lower_fn.endswith(".xlsx") or content_bytes[:2] == b"PK":
        rows = _read_xlsx_rows(content_bytes)
    else:
        text = _decode_bytes(content_bytes)
        first_line = text.splitlines()[0] if text.splitlines() else ""
        delim = ";" if first_line.count(";") >= first_line.count(",") else ","
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))

    rows = [r for r in rows if any(c is not None and str(c).strip() != "" for c in r)]
    if not rows:
        raise ValueError("File GSE vuoto o illeggibile")

    # Find header row
    header_idx = 0
    for i, r in enumerate(rows[:10]):
        joined = " ".join(str(c or "").lower() for c in r)
        if any(k in joined for k in ("mese", "anno", "periodo", "importo", "netta", "corrispettivo", "pagamento")):
            header_idx = i
            break

    headers = [str(c or "").strip().lower() for c in rows[header_idx]]
    data_rows = rows[header_idx + 1:]

    def _find_col(*keywords: str, exclude: tuple[str, ...] = ()) -> int | None:
        for idx, h in enumerate(headers):
            if exclude and any(ex in h for ex in exclude):
                continue
            if any(kw in h for kw in keywords):
                return idx
        return None

    # Format A: Official GSE RID "DETTAGLIO_MISURE-*.csv"
    col_mis_tot = _find_col("misura totale kwh", "misura totale")
    col_stato_mis = _find_col("stato misura")
    if col_mis_tot is not None and col_stato_mis is not None:
        col_anno = _find_col("anno")
        col_mese = _find_col("mese")
        col_tipo_mis = _find_col("tipologia misura")
        col_data_acq = _find_col("data acquisizione")
        col_picco = _find_col("picco massimo immessa", "picco massimo")
        col_contratto = _find_col("codice contratto")
        monthly_updates: dict[str, dict[str, Any]] = {}
        warnings: list[str] = []
        valid_months = 0
        absent_months: list[str] = []
        total_kwh = 0.0
        contratto = None

        for r in data_rows:
            if col_anno is None or col_mese is None or col_anno >= len(r) or col_mese >= len(r):
                continue
            a_raw = _parse_it_float(str(r[col_anno] or ""))
            m_raw = _parse_it_float(str(r[col_mese] or ""))
            if not a_raw or not m_raw or not (2020 <= int(a_raw) <= 2040 and 1 <= int(m_raw) <= 12):
                continue
            if col_tipo_mis is not None and col_tipo_mis < len(r):
                tm = str(r[col_tipo_mis] or "").strip().lower()
                if tm and "immess" not in tm:
                    continue
            if col_contratto is not None and col_contratto < len(r) and str(r[col_contratto] or "").strip():
                contratto = str(r[col_contratto]).strip()

            ym = f"{int(a_raw):04d}-{int(m_raw):02d}"
            stato = str(r[col_stato_mis] or "").strip() if col_stato_mis < len(r) else ""
            rec: dict[str, Any] = {}
            if stato:
                rec["gse_stato_misura"] = stato
            val_kwh = _parse_it_float(str(r[col_mis_tot] or "")) if col_mis_tot < len(r) else None
            if val_kwh is not None:
                rec["gse_energia_netta"] = round(val_kwh, 3)
                valid_months += 1
                total_kwh += val_kwh
            elif stato.lower() == "assente":
                absent_months.append(ym)
                warnings.append(f"{ym}: misura GSE Assente (non ancora trasmessa dal distributore)")

            if col_data_acq is not None and col_data_acq < len(r):
                da = str(r[col_data_acq] or "").strip()
                if da and da.lower() != "null":
                    rec["gse_data_acquisizione"] = da
            if col_picco is not None and col_picco < len(r):
                p_raw = str(r[col_picco] or "").strip()
                if p_raw and p_raw.lower() != "null":
                    # GSE exports Picco Massimo Immessa with '.' decimal separator (e.g. "6.346" kW)
                    try:
                        rec["gse_picco_kw"] = round(float(p_raw.replace(",", ".")), 3)
                    except ValueError:
                        pass
            if rec:
                monthly_updates[ym] = rec

        if not monthly_updates:
            raise ValueError("Nessuna riga valida trovata nel file DETTAGLIO_MISURE GSE")
        return {
            "kind": "gse_misure",
            "filename": filename,
            "contratto": contratto,
            "months_count": len(monthly_updates),
            "valid_months": valid_months,
            "absent_months": absent_months,
            "total_kwh": round(total_kwh, 3),
            "warnings": warnings,
            "monthly_updates": monthly_updates,
            "summary": (
                f"GSE Misure ({contratto or 'RID'}): {valid_months} mesi validi "
                f"({total_kwh:.3f} kWh)"
                + (f" · Assenti: {', '.join(absent_months)}" if absent_months else "")
            ),
        }

    # Format B: Official GSE RID "PAGEXP*.csv"
    col_valuta = _find_col("data valuta")
    col_imp_doc = _find_col("importo documento")
    col_imp_netto = _find_col("importo netto")
    if col_valuta is not None and col_imp_doc is not None and col_imp_netto is not None:
        col_servizio = _find_col("servizio")
        col_num_doc = _find_col("numero documento")
        col_stato_pag = _find_col("stato pagamento")
        col_num_contr = _find_col("numero contratto")
        monthly_updates = {}
        total_doc = 0.0
        total_net = 0.0
        total_fees = 0.0
        contratto = None

        for r in data_rows:
            if col_valuta >= len(r):
                continue
            dv_str = str(r[col_valuta] or "").strip()
            dt_val = None
            for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
                try:
                    dt_val = datetime.strptime(dv_str, fmt).date()
                    break
                except ValueError:
                    continue
            if dt_val is None:
                continue

            servizio = str(r[col_servizio] or "").strip().lower() if col_servizio is not None and col_servizio < len(r) else ""
            # RID payments settle at end of month M+2 -> subtract 2 calendar months
            comp_y, comp_m = dt_val.year, dt_val.month
            if "ritiro dedicato" in servizio or "rid" in servizio:
                comp_m -= 2
                if comp_m <= 0:
                    comp_m += 12
                    comp_y -= 1
            ym = f"{comp_y:04d}-{comp_m:02d}"

            doc_eur = _parse_it_float(str(r[col_imp_doc] or "")) if col_imp_doc < len(r) else None
            net_eur = _parse_it_float(str(r[col_imp_netto] or "")) if col_imp_netto < len(r) else None
            if doc_eur is None and net_eur is None:
                continue
            if col_num_contr is not None and col_num_contr < len(r) and str(r[col_num_contr] or "").strip():
                contratto = str(r[col_num_contr]).strip()

            rec = monthly_updates.setdefault(ym, {})
            if doc_eur is not None:
                rec["gse_rid_eur"] = round(doc_eur, 2)
                total_doc += doc_eur
            if net_eur is not None:
                rec["gse_netto_pagato_eur"] = round(net_eur, 2)
                total_net += net_eur
            if doc_eur is not None and net_eur is not None and (doc_eur - net_eur) > 0.01:
                fee = round(doc_eur - net_eur, 2)
                rec["gse_costo_annuale_eur"] = fee
                total_fees += fee
            rec["gse_data_valuta"] = dt_val.strftime("%d/%m/%Y")
            if col_num_doc is not None and col_num_doc < len(r):
                rec["gse_numero_documento"] = str(r[col_num_doc] or "").strip()
            if col_stato_pag is not None and col_stato_pag < len(r):
                rec["gse_stato_pagamento"] = str(r[col_stato_pag] or "").strip()

        if not monthly_updates:
            raise ValueError("Nessun pagamento valido trovato nel file PAGEXP GSE")
        return {
            "kind": "gse_pagamenti",
            "filename": filename,
            "contratto": contratto,
            "months_count": len(monthly_updates),
            "total_doc_eur": round(total_doc, 2),
            "total_net_eur": round(total_net, 2),
            "total_fees_eur": round(total_fees, 2),
            "monthly_updates": monthly_updates,
            "summary": (
                f"GSE Pagamenti ({contratto or 'RID'}): {len(monthly_updates)} mesi · "
                f"Lordo €{total_doc:.2f} · Netto €{total_net:.2f}"
                + (f" · Costi amm. €{total_fees:.2f}" if total_fees > 0 else "")
            ),
        }

    # Format C: Generic GSE RID / CER CSV & XLSX
    col_anno = _find_col("anno")
    col_mese = _find_col("mese", "periodo", "competenza", "data")
    col_tipo = _find_col("tipo_corrispettivo", "tipo corrispettivo", "descrizione", "causale")
    col_importo = _find_col("importo", "totale", "pagamento", "valore", "corrispettivo")
    col_netta = _find_col("netta", "energia netta", "kwh netti", exclude=("picco", "massimo"))
    col_lorda = _find_col("lorda", "energia lorda", "kwh lordi", exclude=("picco", "massimo"))

    monthly_updates: dict[str, dict[str, Any]] = {}
    is_cer = col_tipo is not None and any("condivisa" in str(r[col_tipo] or "").lower() or "autoconsumata" in str(r[col_tipo] or "").lower() for r in data_rows if col_tipo < len(r))

    for r in data_rows:
        ym: str | None = None
        if col_anno is not None and col_mese is not None and col_anno < len(r) and col_mese < len(r):
            a_raw = _parse_it_float(str(r[col_anno] or ""))
            m_raw = _parse_it_float(str(r[col_mese] or ""))
            if a_raw and m_raw and 2020 <= int(a_raw) <= 2040 and 1 <= int(m_raw) <= 12:
                ym = f"{int(a_raw):04d}-{int(m_raw):02d}"
        if not ym and col_mese is not None and col_mese < len(r):
            ym = _parse_month_from_text(r[col_mese])
        if not ym:
            continue

        rec = monthly_updates.setdefault(ym, {})
        imp = _parse_it_float(str(r[col_importo] or "")) if col_importo is not None and col_importo < len(r) else None
        net = _parse_it_float(str(r[col_netta] or "")) if col_netta is not None and col_netta < len(r) else None
        lor = _parse_it_float(str(r[col_lorda] or "")) if col_lorda is not None and col_lorda < len(r) else None

        if is_cer and col_tipo is not None and col_tipo < len(r):
            tipo = str(r[col_tipo] or "").lower()
            if imp is not None and ("incentiv" in tipo or "valorizz" in tipo or "remuneraz" in tipo):
                rec["cer_incentivo_eur"] = round(rec.get("cer_incentivo_eur", 0.0) + imp, 2)
        else:
            if imp is not None:
                if imp < 0:
                    rec["gse_costo_annuale_eur"] = round(abs(imp), 2)
                else:
                    rec["gse_rid_eur"] = round(imp, 2)
            if net is not None:
                rec["gse_energia_netta"] = round(net, 3)
            if lor is not None:
                rec["gse_energia_lorda"] = round(lor, 3)

    if not monthly_updates:
        raise ValueError(
            "Nessuna riga mensile GSE riconosciuta (attese colonne Anno/Mese/Periodo e Importo/Energia Netta)"
        )

    return {
        "kind": "gse_cer" if is_cer else "gse",
        "filename": filename,
        "months_count": len(monthly_updates),
        "monthly_updates": monthly_updates,
    }


def parse_unoenergy_pdf(content_bytes: bytes, filename: str = "") -> dict[str, Any]:
    """Parse Unoenergy PDF invoice text (2024, 2025, 2026 layouts, storni, Canone RAI)."""
    import logging
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        from pypdf import PdfReader
    except ImportError as err:
        raise ValueError(
            "Libreria pypdf non installata nel container Home Assistant. "
            "Inserisci i dati della bolletta manualmente nella tabella mensile."
        ) from err

    reader = PdfReader(io.BytesIO(content_bytes))
    full_text = "\n".join((page.extract_text() or "") for page in reader.pages[:6])
    if not full_text.strip():
        raise ValueError("Impossibile estrarre testo dal PDF (potrebbe essere scansionato)")

    warnings: list[str] = []
    pod_m = re.search(r"\b(IT\d{3}E\d{8})\b", full_text)
    pod = pod_m.group(1) if pod_m else None

    fat_m = re.search(
        r"(?:Numero\s+fattura\s+elettronica[^\d]{0,40}|Fattura\s+n\.?\s*|N\.?\s*(?:fattura|documento)[^\w]{0,12})([A-Z0-9/-]{6,})",
        full_text,
        re.I,
    )
    fattura_num = fat_m.group(1) if fat_m else ""

    tot_m = re.search(
        r"(?:TOTALE\s+DA\s+PAGARE|IMPORTO\s+DA\s+PAGARE|TOTALE\s+FATTURA)[^\d-]{0,30}(-?[\d\.]+,\d{2})",
        full_text,
        re.I,
    )
    total_eur = _parse_it_float(tot_m.group(1)) if tot_m else None
    if total_eur is None:
        warnings.append("Importo 'Totale da pagare' non rilevato automaticamente")

    bol_m = re.search(
        r"(?:TOTALE\s+BOLLETTA|TOTALE\s+SPESA\s+(?:ENERGIA|MATERIA)|TOTALE\s+FORNITURA)[^\d-]{0,30}(-?[\d\.]+,\d{2})",
        full_text,
        re.I,
    )
    energia_eur = _parse_it_float(bol_m.group(1)) if bol_m else None

    is_storno = ("storno di un documento" in full_text.lower()) or (total_eur is not None and total_eur < 0)

    # Canone RAI extraction (Unoenergy + generic Scontrino dell'Energia ARERA)
    canone_rai_eur = 0.0
    rai_m1 = re.search(r"importo\s+di\s+([\d\.]+,\d{2})\s*€?\s+relativi\s+al\s+Canone", full_text, re.I)
    rai_m2 = re.search(r"(?:Addebito\s*/\s*Rimborso\s+)?Canone\s+(?:RAI|TV|di\s+abbonamento\s+alla\s+televisione)[^\d-]{0,25}(-?[\d\.]+,\d{2})", full_text, re.I)
    if rai_m1:
        canone_rai_eur = _parse_it_float(rai_m1.group(1)) or 0.0
    elif rai_m2:
        canone_rai_eur = _parse_it_float(rai_m2.group(1)) or 0.0
    else:
        rai_lines = re.findall(r"Canone\s+(?:RAI|TV)[^\n]{0,60}?(-?[\d\.]+,\d{2})\s*€", full_text, re.I)
        if rai_lines:
            canone_rai_eur = sum((_parse_it_float(x) or 0.0) for x in rai_lines)

    if energia_eur is None and total_eur is not None and not is_storno:
        energia_eur = round(max(0.0, total_eur - canone_rai_eur), 2)

    # Consumption (kWh) — handles Italian thousands dot (e.g. "1.271 kWh") & ARERA Scontrino
    cons_m = re.search(r"(?:Consumo\s+totale\s+fatturato|Totale\s+consumi?\s+fatturat[oi]|Consumi\s+fatturati)[^\d]{0,30}([\d\.]+(?:,\d+)?)\s*kWh", full_text, re.I)
    if not cons_m:
        cons_m = re.search(r"CONSUMO\s*\(kWh\)[^\d]{0,20}([\d\.]+)", full_text, re.I)
    if not cons_m:
        cons_m = re.search(r"Quota\s+per\s+consumi\s+([\d\.]+(?:,\d+)?)\b", full_text, re.I)
    if cons_m:
        raw_kwh = cons_m.group(1)
        total_kwh = _parse_it_float(raw_kwh if "," in raw_kwh else raw_kwh.replace(".", ""))
    else:
        total_kwh = None

    # Quota per consumi + quantity (strip Italian thousands dot when comma is absent)
    qc_m = re.search(r"Quota\s+per\s+consumi\s+([\d\.]+(?:,\d+)?)\s+[\d,]+(?:\s*€)?\s+([\d\.]+,\d{2})\s*€", full_text, re.I)
    if qc_m:
        raw_qc_qty = qc_m.group(1)
        qc_qty = _parse_it_float(raw_qc_qty if "," in raw_qc_qty else raw_qc_qty.replace(".", ""))
        quota_consumi = _parse_it_float(qc_m.group(2))
    else:
        qc_qty = None
        quota_consumi = None

    qf_matches = re.findall(r"Quota\s+Fissa\s+\d+\s+[\d,]+(?:\s*€)?\s+([\d\.]+,\d{2})\s*€", full_text, re.I)
    quota_fissa = sum((_parse_it_float(x) or 0.0) for x in qf_matches) if qf_matches else None

    qp_matches = re.findall(r"Quota\s+potenza[^\n]*?\s+([\d\.]+,\d{2})\s*€", full_text, re.I)
    quota_potenza = sum((_parse_it_float(x) or 0.0) for x in qp_matches) if qp_matches else None

    prezzo_marg_kwh: float | None = None
    if quota_consumi is not None and qc_qty is not None and qc_qty > 0 and not is_storno:
        # Marginal variable cost incl. accisa (0.0227 €/kWh domestic) + IVA 10%
        prezzo_marg_kwh = round(((quota_consumi + 0.0227 * qc_qty) * 1.10) / qc_qty, 4)

    # Billing period: handles "AGOSTO - SETTEMBRE 2026", "DICEMBRE 2025 - GENNAIO 2026", "DICEMBRE - GENNAIO 2025"
    period_months: list[str] = []
    period_label = ""
    pm2 = re.search(
        r"PERIODO\s+DI\s+RIFERIMENTO[:\s]*\n?\s*([A-ZÀ-Ù]+)\s+(20\d{2})\s*[-–/]\s*([A-ZÀ-Ù]+)\s+(20\d{2})",
        full_text,
        re.I,
    )
    pm1 = re.search(
        r"PERIODO\s+DI\s+RIFERIMENTO[:\s]*\n?\s*([A-ZÀ-Ù]+)(?:\s*[-–/]\s*([A-ZÀ-Ù]+))?\s+(20\d{2})",
        full_text,
        re.I,
    )
    if pm2:
        m1 = ITALIAN_MONTHS.get(pm2.group(1).lower())
        y1 = int(pm2.group(2))
        m2 = ITALIAN_MONTHS.get(pm2.group(3).lower())
        y2 = int(pm2.group(4))
        if m1 and m2:
            period_months = [f"{y1:04d}-{m1:02d}", f"{y2:04d}-{m2:02d}"]
            period_label = f"{pm2.group(1).title()} {y1} - {pm2.group(3).title()} {y2}"
    elif pm1:
        m1_name = pm1.group(1).lower()
        m2_name = pm1.group(2).lower() if pm1.group(2) else None
        year = int(pm1.group(3))
        m1 = ITALIAN_MONTHS.get(m1_name)
        m2 = ITALIAN_MONTHS.get(m2_name) if m2_name else None
        if m1 and m2:
            y1 = year - 1 if m1 > m2 else year
            period_months = [f"{y1:04d}-{m1:02d}", f"{year:04d}-{m2:02d}"]
            period_label = f"{pm1.group(1).title()} - {pm1.group(2).title()} {year}"
        elif m1:
            period_months = [f"{year:04d}-{m1:02d}"]
            period_label = f"{pm1.group(1).title()} {year}"
    else:
        # Generic date-range fallback (ARERA Scontrino: "dal 01/03/2026 al 30/04/2026")
        dr_m = re.search(
            r"(?:dal\s+)?(\d{2}/\d{2}/20\d{2})\s*(?:al|[-–])\s*(\d{2}/\d{2}/20\d{2})",
            full_text,
            re.I,
        )
        if dr_m:
            try:
                d1 = datetime.strptime(dr_m.group(1), "%d/%m/%Y").date()
                d2 = datetime.strptime(dr_m.group(2), "%d/%m/%Y").date()
                ym1 = f"{d1.year:04d}-{d1.month:02d}"
                ym2 = f"{d2.year:04d}-{d2.month:02d}"
                period_months = [ym1] if ym1 == ym2 else [ym1, ym2]
                period_label = f"{dr_m.group(1)} - {dr_m.group(2)}"
            except ValueError:
                warnings.append("Periodo di riferimento non rilevato automaticamente")
        else:
            warnings.append("Periodo di riferimento non rilevato automaticamente")

    # Historical monthly consumption table (YYYYMM F1 F2 F3 ...)
    monthly_kwh: dict[str, float] = {}
    for mm in re.finditer(
        r"\b(20\d{2})(0[1-9]|1[0-2])\s+(\d+)\s+(\d+)\s+(\d+)\s+\d+\s+(?:Si|Sì|No)\b",
        full_text,
        re.I,
    ):
        ym = f"{mm.group(1)}-{mm.group(2)}"
        f1, f2, f3 = int(mm.group(3)), int(mm.group(4)), int(mm.group(5))
        monthly_kwh[ym] = float(f1 + f2 + f3)

    monthly_updates: dict[str, dict[str, Any]] = {}
    if period_months:
        target_ym = period_months[-1]
        if is_storno:
            storno_rec: dict[str, Any] = {
                "unoenergy_eur": 0.0,
                "unoenergy_energia_eur": 0.0,
                "unoenergy_canone_rai_eur": 0.0,
                "unoenergy_periodo": period_label,
                "unoenergy_bimestrale": len(period_months) >= 2,
                "note": f"Stornata (NC {fattura_num}) e rifatturata nel periodo successivo",
            }
            if fattura_num:
                storno_rec["unoenergy_fattura_num"] = fattura_num
            monthly_updates[target_ym] = storno_rec
        else:
            rec = monthly_updates.setdefault(target_ym, {})
            if total_eur is not None:
                rec["unoenergy_eur"] = round(total_eur, 2)
            if energia_eur is not None:
                rec["unoenergy_energia_eur"] = round(energia_eur, 2)
            rec["unoenergy_canone_rai_eur"] = round(canone_rai_eur, 2)
            if period_label:
                rec["unoenergy_periodo"] = period_label
            rec["unoenergy_bimestrale"] = len(period_months) >= 2
            if fattura_num:
                rec["unoenergy_fattura_num"] = fattura_num
            if quota_fissa is not None:
                rec["unoenergy_quota_fissa_eur"] = round(quota_fissa, 2)
            if quota_consumi is not None:
                rec["unoenergy_quota_consumi_eur"] = round(quota_consumi, 2)
            if quota_potenza is not None:
                rec["unoenergy_quota_potenza_eur"] = round(quota_potenza, 2)
            if prezzo_marg_kwh is not None:
                rec["unoenergy_prezzo_marg_kwh"] = prezzo_marg_kwh
            if total_kwh is not None and len(period_months) == 1:
                rec["unoenergy_kwh"] = round(total_kwh, 2)

            for ym in period_months:
                if ym in monthly_kwh:
                    monthly_updates.setdefault(ym, {})["unoenergy_kwh"] = monthly_kwh[ym]

    return {
        "kind": "unoenergy",
        "filename": filename,
        "pod": pod,
        "fattura_num": fattura_num,
        "is_storno": is_storno,
        "period_label": period_label,
        "period_months": period_months,
        "total_eur": total_eur,
        "energia_eur": energia_eur,
        "canone_rai_eur": round(canone_rai_eur, 2),
        "total_kwh": total_kwh,
        "quota_fissa_eur": round(quota_fissa, 2) if quota_fissa is not None else None,
        "quota_consumi_eur": round(quota_consumi, 2) if quota_consumi is not None else None,
        "quota_potenza_eur": round(quota_potenza, 2) if quota_potenza is not None else None,
        "prezzo_marg_kwh": prezzo_marg_kwh,
        "monthly_updates": monthly_updates,
        "warnings": warnings,
    }


def detect_and_parse(content_bytes: bytes, filename: str, hint: str = "auto") -> dict[str, Any]:
    """Auto-detect file format and dispatch to appropriate parser."""
    h = (hint or "auto").lower().strip()
    lf = (filename or "").lower()

    if h == "asm":
        return parse_asm_csv(content_bytes, filename)
    if h == "unoenergy":
        return parse_unoenergy_pdf(content_bytes, filename)
    if h in ("gse", "gse_cer"):
        return parse_gse_file(content_bytes, filename)

    # Auto-detection
    if lf.endswith(".pdf") or content_bytes[:4] == b"%PDF":
        return parse_unoenergy_pdf(content_bytes, filename)
    if lf.endswith(".xlsx") or content_bytes[:2] == b"PK":
        return parse_gse_file(content_bytes, filename)

    # CSV inspection — check official GSE exports BEFORE generic ASM "pod" check
    head = _decode_bytes(content_bytes[:1500]).lower()
    if (
        ("misura totale" in head and "stato misura" in head)
        or ("data valuta" in head and "importo documento" in head)
        or "ritiro dedicato" in head
    ):
        return parse_gse_file(content_bytes, filename)
    if (
        ("pod" in head and ("grandezza" in head or "00:00" in head or "00:15" in head))
        or "00:00 - 00:15" in head
        or ("giorno" in head and "00:" in head)
        or ("data" in head and "00:15" in head)
    ):
        return parse_asm_csv(content_bytes, filename)
    return parse_gse_file(content_bytes, filename)
