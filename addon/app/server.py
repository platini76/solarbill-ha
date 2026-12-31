"""Standalone aiohttp web server for SolarBill (HAOS Local App)."""
from __future__ import annotations

import asyncio
import calendar
import csv
import io
import logging
import os
import re
import time
from datetime import datetime
from typing import Any

import aiohttp
from aiohttp import web

from calculations import compute_dashboard
from ha_reader import HAStatsClient
from parsers import detect_and_parse
from storage import JsonStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
_LOGGER = logging.getLogger("solarbill")

DATA_PATH = os.environ.get("DATA_PATH", "/data/fotovoltaico_confronto.json")
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
PORT = int(os.environ.get("PORT", "8099"))

store = JsonStore(DATA_PATH)
ha_client = HAStatsClient()

APP_VERSION = "2.0.0-beta.12"
GITHUB_REPO_URL = "https://github.com/platini76/solarbill-ha-addon"
GITHUB_SPONSORS_URL = "https://github.com/sponsors/platini76"
BMC_URL = "https://buymeacoffee.com/platini76"
SPONSORS_BADGE_JSON = "https://img.shields.io/github/sponsors/platini76.json"
SPONSORS_LIST_JSON = "https://raw.githubusercontent.com/platini76/solarbill-ha-addon/main/sponsors.json"
GITHUB_API_REPO = "https://api.github.com/repos/platini76/solarbill-ha-addon"
GITHUB_API_LATEST_RELEASE = "https://api.github.com/repos/platini76/solarbill-ha-addon/releases/latest"
GHCR_PKG_AMD64_URL = "https://github.com/platini76/solarbill-ha-addon/pkgs/container/solarbill-amd64"
GHCR_PKG_AARCH64_URL = "https://github.com/platini76/solarbill-ha-addon/pkgs/container/solarbill-aarch64"
GITHUB_TRAFFIC_URL = "https://github.com/platini76/solarbill-ha-addon/graphs/traffic"
_support_cache: dict[str, Any] = {"ts": 0.0, "sponsors_count": None, "sponsors": []}
_project_stats_cache: dict[str, Any] = {"ts": 0.0, "data": None}


def _parse_compact_count(raw: str | None) -> int | None:
    if not raw:
        return None
    s = str(raw).strip().replace(",", "").replace(" ", "")
    m = re.match(r"^(\d+(?:\.\d+)?)([kKmM]?)$", s)
    if not m:
        return None
    val = float(m.group(1))
    suf = m.group(2).lower()
    if suf == "k":
        val *= 1000.0
    elif suf == "m":
        val *= 1_000_000.0
    return int(round(val))


def _extract_ghcr_downloads(html: str) -> int | None:
    if not html:
        return None
    m = re.search(r"Total downloads.*?<h3[^>]*>\s*([^<]+?)\s*</h3>", html, re.S | re.I)
    return _parse_compact_count(m.group(1)) if m else None


def _apply_maintainer_baseline(raw: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    base_amd64 = max(0, int(cfg.get("maintainer_dl_baseline_amd64") or 0))
    base_aarch64 = max(0, int(cfg.get("maintainer_dl_baseline_aarch64") or 0))
    base_total = base_amd64 + base_aarch64
    base_at = str(cfg.get("maintainer_dl_baseline_at") or "").strip()
    raw_amd64 = raw.get("downloads_amd64")
    raw_aarch64 = raw.get("downloads_aarch64")
    net_amd64 = max(0, int(raw_amd64) - base_amd64) if raw_amd64 is not None else None
    net_aarch64 = max(0, int(raw_aarch64) - base_aarch64) if raw_aarch64 is not None else None
    net_parts = [x for x in (net_amd64, net_aarch64) if x is not None]
    net_total = sum(net_parts) if net_parts else None
    return {
        **raw,
        "baseline_amd64": base_amd64,
        "baseline_aarch64": base_aarch64,
        "baseline_total": base_total,
        "baseline_at": base_at,
        "downloads_net_amd64": net_amd64,
        "downloads_net_aarch64": net_aarch64,
        "downloads_net_total": net_total,
    }


async def handle_project_stats(request: web.Request) -> web.Response:
    cfg = store.data.get("config", {})
    if not bool(cfg.get("mostra_stats_maintainer", False)):
        return web.json_response({"enabled": False})

    now = time.monotonic()
    force = request.query.get("refresh") in ("1", "true", "yes")
    if (not force) and _project_stats_cache["data"] is not None and (now - _project_stats_cache["ts"]) < 900.0:
        return web.json_response(_apply_maintainer_baseline(_project_stats_cache["data"], cfg))

    dl_amd64: int | None = None
    dl_aarch64: int | None = None
    stars: int | None = None
    forks: int | None = None
    open_issues: int | None = None
    latest_tag = ""
    latest_url = f"{GITHUB_REPO_URL}/releases"
    latest_published_at = ""

    timeout = aiohttp.ClientTimeout(total=6)
    headers = {"User-Agent": "SolarBill-App"}

    async def _get_text(session: aiohttp.ClientSession, url: str) -> str:
        try:
            async with session.get(url) as resp:
                if resp.status == 200:
                    return await resp.text()
        except Exception as err:
            _LOGGER.debug("project-stats GET %s failed: %s", url, err)
        return ""

    async def _get_json(session: aiohttp.ClientSession, url: str) -> dict[str, Any] | None:
        try:
            async with session.get(url) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if isinstance(data, dict):
                        return data
        except Exception as err:
            _LOGGER.debug("project-stats JSON %s failed: %s", url, err)
        return None

    try:
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            html_amd64, html_aarch64, repo_json, rel_json = await asyncio.gather(
                _get_text(session, GHCR_PKG_AMD64_URL),
                _get_text(session, GHCR_PKG_AARCH64_URL),
                _get_json(session, GITHUB_API_REPO),
                _get_json(session, GITHUB_API_LATEST_RELEASE),
            )
        dl_amd64 = _extract_ghcr_downloads(html_amd64)
        dl_aarch64 = _extract_ghcr_downloads(html_aarch64)
        if repo_json:
            stars = repo_json.get("stargazers_count")
            forks = repo_json.get("forks_count")
            open_issues = repo_json.get("open_issues_count")
        if rel_json:
            latest_tag = str(rel_json.get("tag_name") or "").strip()
            latest_url = str(rel_json.get("html_url") or latest_url).strip()
            latest_published_at = str(rel_json.get("published_at") or "").strip()
    except Exception as err:
        _LOGGER.debug("Errore fetch project-stats: %s", err)

    dl_parts = [x for x in (dl_amd64, dl_aarch64) if x is not None]
    downloads_total = sum(dl_parts) if dl_parts else None
    latest_version = latest_tag.lstrip("v") if latest_tag else ""
    update_available = bool(latest_version and latest_version != APP_VERSION)

    result = {
        "enabled": True,
        "installed_version": APP_VERSION,
        "latest_version": latest_version,
        "latest_tag": latest_tag,
        "latest_url": latest_url,
        "latest_published_at": latest_published_at,
        "update_available": update_available,
        "downloads_amd64": dl_amd64,
        "downloads_aarch64": dl_aarch64,
        "downloads_total": downloads_total,
        "stars": stars,
        "forks": forks,
        "open_issues": open_issues,
        "fetched_at": datetime.now().strftime("%H:%M:%S"),
        "packages_amd64_url": GHCR_PKG_AMD64_URL,
        "packages_aarch64_url": GHCR_PKG_AARCH64_URL,
        "traffic_url": GITHUB_TRAFFIC_URL,
        "releases_url": f"{GITHUB_REPO_URL}/releases",
    }
    _project_stats_cache["ts"] = now
    _project_stats_cache["data"] = result
    return web.json_response(_apply_maintainer_baseline(result, cfg))


def _labels(cfg: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        (cfg.get("fornitore_nome") or "Fornitore").strip(),
        (cfg.get("distributore_nome") or "Distributore").strip(),
        (cfg.get("meter_nome") or "Meter").strip(),
        (cfg.get("inverter_nome") or "Inverter").strip(),
    )


def _compute_start_year() -> int:
    years: list[int] = [datetime.now().year - 1]
    cfg = store.data.get("config", {})
    act = str(cfg.get("data_attivazione") or "")
    if len(act) >= 4 and act[:4].isdigit():
        years.append(int(act[:4]) - 1)
    for d in store.data.get("asm_daily", {}):
        if len(d) >= 4 and d[:4].isdigit():
            years.append(int(d[:4]))
    for k in store.data.get("monthly", {}):
        if len(k) >= 4 and k[:4].isdigit():
            years.append(int(k[:4]))
    return max(2015, min(years))


async def build_payload(drill_month: str | None = None, force_refresh: bool = False) -> dict[str, Any]:
    cfg = store.data.get("config", {})
    ha_entities = cfg.get("ha_entities") or {}
    ha_daily, ha_status = await ha_client.fetch_daily_stats(
        stat_map=ha_entities,
        start_year=_compute_start_year(),
        force_refresh=force_refresh,
    )
    payload = compute_dashboard(store.data, ha_daily, drill_month=drill_month)
    payload["ha_status"] = ha_status
    return payload


async def handle_index(_request: web.Request) -> web.StreamResponse:
    return web.FileResponse(
        os.path.join(STATIC_DIR, "index.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


async def handle_health(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "storage_exists": os.path.exists(DATA_PATH)})


async def handle_data(request: web.Request) -> web.Response:
    drill_month = request.query.get("month")
    force_refresh = request.query.get("refresh") in ("1", "true", "yes")
    try:
        payload = await build_payload(drill_month=drill_month, force_refresh=force_refresh)
        return web.json_response(payload)
    except Exception as err:
        _LOGGER.exception("Errore generazione dashboard")
        return web.json_response({"error": str(err)}, status=500)


async def handle_ha_entities(_request: web.Request) -> web.Response:
    res = await ha_client.list_energy_entities()
    return web.json_response(res)


async def handle_support(_request: web.Request) -> web.Response:
    now = time.monotonic()
    if _support_cache["ts"] == 0.0 or (now - _support_cache["ts"]) > 3600.0:
        count: int | None = _support_cache["sponsors_count"]
        sponsors: list[dict[str, Any]] = list(_support_cache.get("sponsors") or [])
        try:
            timeout = aiohttp.ClientTimeout(total=5)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                try:
                    async with session.get(SPONSORS_BADGE_JSON) as resp:
                        if resp.status == 200:
                            payload = await resp.json()
                            raw_val = payload.get("value")
                            if raw_val is not None:
                                count = int(raw_val)
                            elif str(payload.get("message", "")).isdigit():
                                count = int(payload["message"])
                except Exception as err:
                    _LOGGER.debug("Impossibile leggere conteggio GitHub Sponsors: %s", err)
                try:
                    async with session.get(SPONSORS_LIST_JSON) as resp_l:
                        if resp_l.status == 200:
                            raw_txt = await resp_l.text()
                            import json as _json
                            data_l = _json.loads(raw_txt)
                            if isinstance(data_l, dict) and isinstance(data_l.get("sponsors"), list):
                                sponsors = data_l["sponsors"]
                except Exception as err:
                    _LOGGER.debug("Impossibile leggere sponsors.json: %s", err)
        except Exception:
            pass
        if count is None and sponsors:
            count = len(sponsors)
        elif count is not None and len(sponsors) > count:
            count = len(sponsors)
        _support_cache["ts"] = now
        _support_cache["sponsors_count"] = count
        _support_cache["sponsors"] = sponsors
    return web.json_response({
        "github_repo": GITHUB_REPO_URL,
        "github_sponsors_url": GITHUB_SPONSORS_URL,
        "bmc_url": BMC_URL,
        "sponsors_count": _support_cache["sponsors_count"],
        "sponsors": _support_cache.get("sponsors", []),
    })


async def handle_backup(_request: web.Request) -> web.Response:
    import json as _json
    stamp = datetime.now().strftime("%Y%m%d")
    body = _json.dumps(store.data, ensure_ascii=False, indent=2).encode("utf-8")
    return web.Response(
        body=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Content-Disposition": f'attachment; filename="solarbill_backup_{stamp}.json"',
        },
    )


async def handle_restore(request: web.Request) -> web.Response:
    try:
        body = await request.json()
        store.replace_all(body)
        payload = await build_payload(force_refresh=True)
        return web.json_response({"ok": True, "dashboard": payload})
    except Exception as err:
        return web.json_response({"error": str(err)}, status=400)


async def handle_upload(request: web.Request) -> web.Response:
    hint = "auto"
    files: list[tuple[str, bytes]] = []
    try:
        reader = await request.multipart()
        async for field in reader:
            if field.name == "kind":
                hint = (await field.text()).strip().lower() or "auto"
            elif field.filename:
                content = await field.read(decode=False)
                files.append((field.filename, content))
    except Exception as err:
        return web.json_response({"error": f"Errore lettura multipart: {err}"}, status=400)

    if not files:
        return web.json_response({"error": "Nessun file inviato"}, status=400)

    cfg = store.data.get("config", {})
    forn_lbl, dist_lbl, _, _ = _labels(cfg)

    reports: list[dict[str, Any]] = []
    any_saved = False
    loop = asyncio.get_running_loop()

    for fname, content in files:
        try:
            parsed = await loop.run_in_executor(None, detect_and_parse, content, fname, hint)
            kind = parsed["kind"]
            if kind == "asm":
                res = store.merge_asm_daily(parsed["daily"])
                summary = (
                    f"{dist_lbl} {parsed['date_min']}→{parsed['date_max']}: "
                    f"{parsed['days_prelievo']}gg prel ({parsed['sum_prelievo_kwh']} kWh), "
                    f"{parsed['days_immissione']}gg imm ({parsed['sum_immissione_kwh']} kWh)"
                )
                if parsed["dst_merged_days"]:
                    summary += f" [ora legale unita: {', '.join(parsed['dst_merged_days'])}]"
                store.append_log(fname, "asm", summary)
                reports.append({"filename": fname, "ok": True, "kind": kind, "summary": summary, **res})
                any_saved = True
            elif kind == "unoenergy":
                cfg_pod = (store.data.get("config", {}).get("pod") or "").strip().upper()
                bill_pod = (parsed.get("pod") or "").strip().upper()
                if cfg_pod and bill_pod and bill_pod != cfg_pod:
                    reports.append({
                        "filename": fname,
                        "ok": False,
                        "error": f"POD bolletta ({bill_pod}) diverso dal POD configurato ({cfg_pod}) — file ignorato per sicurezza",
                    })
                    continue
                m_updates = parsed.get("monthly_updates", {})
                warnings: list[str] = list(parsed.get("warnings", []))
                fnum = (parsed.get("fattura_num") or "").strip()
                if fnum:
                    dup_months = [
                        km for km, rec in store.data.get("monthly", {}).items()
                        if (rec.get("unoenergy_fattura_num") or "").strip() == fnum
                    ]
                    if dup_months:
                        warnings.append(
                            f"Fattura n. {fnum} già caricata in precedenza — dati aggiornati/sovrascritti senza duplicare"
                        )
                asm_daily_map = store.data.get("asm_daily", {})
                for ym, upd in sorted(m_updates.items()):
                    u_kwh = upd.get("unoenergy_kwh")
                    if u_kwh is None:
                        continue
                    try:
                        dim = calendar.monthrange(int(ym[:4]), int(ym[5:7]))[1]
                        asm_vals = [
                            float(v["prelievo"])
                            for d, v in asm_daily_map.items()
                            if d.startswith(ym) and v.get("prelievo") is not None
                        ]
                        if len(asm_vals) >= dim:
                            asm_sum = sum(asm_vals)
                            delta = float(u_kwh) - asm_sum
                            if abs(delta) > max(5.0, 0.05 * asm_sum):
                                warnings.append(
                                    f"{ym}: kWh bolletta ({float(u_kwh):.0f}) diversi da {dist_lbl} ({asm_sum:.1f} kWh, Δ {delta:+.1f} kWh) — possibili consumi stimati o conguaglio"
                                )
                    except (ValueError, TypeError):
                        pass
                for ym, upd in m_updates.items():
                    store.update_month(ym, upd)
                if parsed.get("is_storno"):
                    summary = f"{forn_lbl} STORNO {parsed.get('period_label') or '?'}: NC {parsed.get('fattura_num')} (€{parsed.get('total_eur')}) — azzerato mese"
                else:
                    rai_txt = f" (en. €{parsed.get('energia_eur')} + RAI €{parsed.get('canone_rai_eur')})" if (parsed.get("canone_rai_eur") or 0) > 0 else ""
                    marg_txt = f" · €{parsed['prezzo_marg_kwh']:.3f}/kWh" if parsed.get("prezzo_marg_kwh") else ""
                    summary = (
                        f"{forn_lbl} {parsed.get('period_label') or '?'}: "
                        f"€{parsed.get('total_eur')}{rai_txt}, {parsed.get('total_kwh')} kWh{marg_txt}"
                    )
                if warnings:
                    summary += f" [⚠ {len(warnings)} avvis{'o' if len(warnings) == 1 else 'i'}]"
                store.append_log(fname, "bolletta", summary)
                reports.append({
                    "filename": fname,
                    "ok": True,
                    "kind": kind,
                    "summary": summary,
                    "warnings": warnings,
                    "months_updated": sorted(m_updates),
                })
                any_saved = True
            else:
                m_updates = parsed.get("monthly_updates", {})
                for ym, upd in m_updates.items():
                    store.update_month(ym, upd)
                summary = parsed.get("summary") or f"{kind.upper()}: {len(m_updates)} mesi aggiornati ({', '.join(sorted(m_updates)[:6])})"
                store.append_log(fname, kind, summary)
                reports.append({
                    "filename": fname,
                    "ok": True,
                    "kind": kind,
                    "summary": summary,
                    "warnings": parsed.get("warnings", []),
                    "months_updated": sorted(m_updates),
                })
                any_saved = True
        except Exception as err:
            _LOGGER.warning("Errore parsing file %s: %s", fname, err)
            reports.append({"filename": fname, "ok": False, "error": str(err)})

    if any_saved:
        store.save()

    payload = await build_payload()
    return web.json_response({"reports": reports, "dashboard": payload})


async def handle_month(request: web.Request) -> web.Response:
    try:
        body = await request.json()
        month = str(body.get("month", "")).strip()
        updates = body.get("updates", {})
        if len(month) != 7 or month[4] != "-":
            return web.json_response({"error": "Formato mese non valido (atteso YYYY-MM)"}, status=400)
        store.update_month(month, updates)
        store.append_log("Modifica manuale", "manual", f"Aggiornato mese {month}")
        store.save()
        payload = await build_payload()
        return web.json_response({"ok": True, "dashboard": payload})
    except Exception as err:
        return web.json_response({"error": str(err)}, status=400)


async def handle_config(request: web.Request) -> web.Response:
    try:
        body = await request.json()
        store.update_config(body)
        store.save()
        payload = await build_payload(force_refresh=True)
        return web.json_response({"ok": True, "dashboard": payload})
    except Exception as err:
        return web.json_response({"error": str(err)}, status=400)


async def handle_panel_post(request: web.Request) -> web.Response:
    try:
        body = await request.json()
        store.add_panel(body)
        store.save()
        payload = await build_payload()
        return web.json_response({"ok": True, "dashboard": payload})
    except Exception as err:
        return web.json_response({"error": str(err)}, status=400)


async def handle_panel_delete(request: web.Request) -> web.Response:
    seriale = request.query.get("seriale", "").strip()
    if not seriale:
        return web.json_response({"error": "Parametro seriale mancante"}, status=400)
    store.delete_panel(seriale)
    store.save()
    payload = await build_payload()
    return web.json_response({"ok": True, "dashboard": payload})


async def handle_reading_post(request: web.Request) -> web.Response:
    try:
        body = await request.json()
        store.upsert_reading(body)
        store.append_log("Lettura contatore", "meter", f"Salvata lettura {body.get('date')}")
        store.save()
        payload = await build_payload()
        return web.json_response({"ok": True, "dashboard": payload})
    except Exception as err:
        return web.json_response({"error": str(err)}, status=400)


async def handle_reading_delete(request: web.Request) -> web.Response:
    date_str = request.query.get("date", "").strip()
    if not date_str:
        return web.json_response({"error": "Parametro date mancante"}, status=400)
    store.delete_reading(date_str)
    store.save()
    payload = await build_payload()
    return web.json_response({"ok": True, "dashboard": payload})


async def handle_export(_request: web.Request) -> web.Response:
    payload = await build_payload()
    cfg = payload.get("config", {})
    forn_lbl, dist_lbl, meter_lbl, inv_lbl = _labels(cfg)
    raw_slug = (cfg.get("nome_impianto") or cfg.get("pod") or "export").strip().lower()
    safe_slug = re.sub(r"[^a-z0-9]+", "_", raw_slug).strip("_") or "export"

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow([
        "Mese",
        f"{forn_lbl} EUR",
        f"{forn_lbl} Energia Netto RAI EUR",
        f"{forn_lbl} Canone RAI EUR",
        f"{forn_lbl} Periodo",
        f"{forn_lbl} Bimestrale",
        f"{forn_lbl} kWh",
        f"Prelievo {dist_lbl} kWh",
        f"Prelievo {meter_lbl} HA kWh",
        f"Prelievo {inv_lbl} HA kWh",
        f"Diff {meter_lbl} vs {dist_lbl} kWh",
        f"Solare {inv_lbl} kWh",
        f"Casa {inv_lbl} kWh",
        "Autoconsumo kWh",
        "Autosufficienza %",
        f"Immissione {dist_lbl} kWh",
        f"Immissione {meter_lbl} HA kWh",
        f"Immissione {inv_lbl} HA kWh",
        "GSE Energia Netta kWh",
        "GSE Energia Lorda kWh",
        "GSE RID EUR",
        "GSE Stimato",
        "EUR/kWh GSE",
        "Costo Annuale GSE EUR",
        "CER EUR",
        "Stima Costo HA EUR",
        "Stima Compenso HA EUR",
        "Risparmio Autoconsumo EUR",
        "Beneficio Totale FV EUR",
        "Saldo Cassa EUR",
        "Note",
    ])

    def _fmt(v: Any) -> str:
        if v is None:
            return ""
        if isinstance(v, float):
            return f"{v:.4f}".rstrip("0").rstrip(".").replace(".", ",")
        s = str(v)
        if s and s[0] in ("=", "+", "-", "@"):
            return "'" + s
        return s

    for m in payload["months"]:
        writer.writerow([
            m["month"],
            _fmt(m["unoenergy_eur"]),
            _fmt(m["unoenergy_energia_eur"]),
            _fmt(m["unoenergy_canone_rai_eur"]),
            m["unoenergy_periodo"],
            "SI" if m["unoenergy_bimestrale"] else "NO",
            _fmt(m["unoenergy_kwh"]),
            _fmt(m["asm_prelievo"]),
            _fmt(m["shelly_prelievo"]),
            _fmt(m["tesla_prelievo"]),
            _fmt(m["diff_shelly_prel"]),
            _fmt(m["tesla_solar"]),
            _fmt(m["tesla_home"]),
            _fmt(m["autoconsumo_kwh"]),
            _fmt(m["autosufficienza_pct"]),
            _fmt(m["asm_immissione"]),
            _fmt(m["shelly_immissione"]),
            _fmt(m["tesla_immissione"]),
            _fmt(m["gse_energia_netta"]),
            _fmt(m["gse_energia_lorda"]),
            _fmt(m["gse_rid_eur"]),
            "SI" if m["gse_rid_estimated"] else "NO",
            _fmt(m["gse_euro_kwh"]),
            _fmt(m["gse_costo_annuale_eur"]),
            _fmt(m["cer_incentivo_eur"]),
            _fmt(m["ha_cost_eur"]),
            _fmt(m["ha_comp_eur"]),
            _fmt(m["risparmio_autoconsumo_eur"]),
            _fmt(m["beneficio_totale_eur"]),
            _fmt(m["saldo_cassa_eur"]),
            m["note"],
        ])

    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return web.Response(
        body=csv_bytes,
        headers={
            "Content-Type": "text/csv; charset=utf-8",
            "Content-Disposition": f'attachment; filename="solarbill_{safe_slug}.csv"',
        },
    )


@web.middleware
async def no_cache_middleware(request: web.Request, handler):
    resp = await handler(request)
    if request.path == "/" or request.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
    return resp


def create_app() -> web.Application:
    store.load()
    _LOGGER.info(
        "Archivio caricato da %s (%d giorni distributore, %d mesi)",
        DATA_PATH,
        len(store.data.get("asm_daily", {})),
        len(store.data.get("monthly", {})),
    )
    app = web.Application(
        client_max_size=50 * 1024 * 1024,
        middlewares=[no_cache_middleware],
    )
    app.router.add_get("/", handle_index)
    app.router.add_static("/static", STATIC_DIR, append_version=False)
    app.router.add_get("/api/health", handle_health)
    app.router.add_get("/api/data", handle_data)
    app.router.add_get("/api/ha/entities", handle_ha_entities)
    app.router.add_get("/api/support", handle_support)
    app.router.add_get("/api/project-stats", handle_project_stats)
    app.router.add_get("/api/backup", handle_backup)
    app.router.add_post("/api/restore", handle_restore)
    app.router.add_post("/api/upload", handle_upload)
    app.router.add_post("/api/month", handle_month)
    app.router.add_post("/api/config", handle_config)
    app.router.add_post("/api/panel", handle_panel_post)
    app.router.add_delete("/api/panel", handle_panel_delete)
    app.router.add_post("/api/reading", handle_reading_post)
    app.router.add_delete("/api/reading", handle_reading_delete)
    app.router.add_get("/api/export", handle_export)
    return app


if __name__ == "__main__":
    _LOGGER.info("Avvio SolarBill su porta %d", PORT)
    web.run_app(create_app(), host="0.0.0.0", port=PORT, access_log=None)
