"""Read-only Home Assistant WebSocket & REST reader for configurable energy statistics."""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp

_LOGGER = logging.getLogger(__name__)
ROME_TZ = ZoneInfo("Europe/Rome")

STAT_KEYS: tuple[str, ...] = (
    "shelly_prelievo",
    "shelly_immissione",
    "shelly_cost_eur",
    "shelly_comp_eur",
    "tesla_solar",
    "tesla_prelievo",
    "tesla_immissione",
    "tesla_home",
    "tesla_batt_in",
    "tesla_batt_out",
    "ha_pun_eur_kwh",
    "ha_pzo_eur_kwh",
)

MEAN_STAT_KEYS: frozenset[str] = frozenset({"ha_pun_eur_kwh", "ha_pzo_eur_kwh"})

CACHE_TTL_SECONDS = 60.0


def _to_local_date(start_val: Any) -> str:
    if isinstance(start_val, (int, float)):
        ts = float(start_val)
        # HA WebSocket API returns epoch milliseconds; normalize to seconds
        if ts > 1e11:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=ROME_TZ).strftime("%Y-%m-%d")
    if isinstance(start_val, str):
        s = start_val.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(ROME_TZ).strftime("%Y-%m-%d")
    if isinstance(start_val, datetime):
        dt = start_val if start_val.tzinfo else start_val.replace(tzinfo=timezone.utc)
        return dt.astimezone(ROME_TZ).strftime("%Y-%m-%d")
    raise ValueError(f"Formato timestamp non riconosciuto: {start_val!r}")


class HAStatsClient:
    """Fetches HA recorder statistics strictly read-only via official Supervisor APIs."""

    def __init__(self) -> None:
        self.ws_url = os.environ.get("HA_WS_URL", "ws://supervisor/core/websocket")
        self.api_url = os.environ.get("HA_API_URL", "http://supervisor/core/api")
        self.token = os.environ.get("SUPERVISOR_TOKEN") or os.environ.get("HA_TOKEN") or ""
        self._cache_data: dict[str, dict[str, float]] = {k: {} for k in STAT_KEYS}
        self._cache_ts: float = 0.0
        self._cache_sig: tuple[Any, ...] = ()
        self._last_status: dict[str, Any] = {
            "ok": True,
            "configured": False,
            "error": None,
            "fetched_at": None,
            "points": 0,
        }

    async def list_energy_entities(self) -> dict[str, Any]:
        """Return candidate energy/monetary sensor entities from HA for the UI picker."""
        if not self.token:
            return {"ok": False, "error": "SUPERVISOR_TOKEN non presente nell'ambiente", "entities": []}
        timeout = aiohttp.ClientTimeout(total=15)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(
                    f"{self.api_url.rstrip('/')}/states",
                    headers={"Authorization": f"Bearer {self.token}"},
                ) as resp:
                    if resp.status != 200:
                        txt = await resp.text()
                        return {"ok": False, "error": f"HTTP {resp.status}: {txt[:200]}", "entities": []}
                    states = await resp.json()
        except Exception as err:
            _LOGGER.warning("Errore elenco entità HA: %s", err)
            return {"ok": False, "error": str(err), "entities": []}

        entities: list[dict[str, Any]] = []
        for s in states or []:
            eid = str(s.get("entity_id") or "")
            if not eid.startswith("sensor."):
                continue
            attrs = s.get("attributes") or {}
            dc = str(attrs.get("device_class") or "").lower()
            unit = str(attrs.get("unit_of_measurement") or "")
            sc = str(attrs.get("state_class") or "").lower()
            unit_l = unit.lower()
            is_price = (
                ("/kwh" in unit_l or "/mwh" in unit_l)
                and ("eur" in unit_l or "€" in unit_l or "cent" in unit_l)
            )
            if (
                dc in ("energy", "monetary")
                or is_price
                or unit in ("kWh", "Wh", "MWh", "EUR", "€")
                or sc == "total_increasing"
            ):
                entities.append({
                    "entity_id": eid,
                    "name": str(attrs.get("friendly_name") or eid),
                    "unit": unit,
                    "device_class": "price" if is_price else dc,
                    "state": str(s.get("state") or ""),
                })
        entities.sort(key=lambda x: (x["device_class"] != "energy", x["entity_id"]))
        return {"ok": True, "entities": entities}

    async def fetch_daily_stats(
        self,
        stat_map: dict[str, str] | None = None,
        start_year: int | None = None,
        force_refresh: bool = False,
    ) -> tuple[dict[str, dict[str, float]], dict[str, Any]]:
        active_map = {
            k: str(v).strip()
            for k, v in (stat_map or {}).items()
            if k in STAT_KEYS and v and str(v).strip()
        }
        eff_year = int(start_year or (datetime.now(ROME_TZ).year - 1))
        sig = (tuple(sorted(active_map.items())), eff_year)

        if not active_map:
            empty = {k: {} for k in STAT_KEYS}
            status = {
                "ok": True,
                "configured": False,
                "error": None,
                "fetched_at": None,
                "points": 0,
            }
            self._cache_data = empty
            self._cache_sig = sig
            self._cache_ts = 0.0
            self._last_status = status
            return empty, dict(status)

        now = time.monotonic()
        if (
            not force_refresh
            and sig == self._cache_sig
            and self._cache_ts > 0
            and (now - self._cache_ts) < CACHE_TTL_SECONDS
        ):
            return self._cache_data, dict(self._last_status)

        if not self.token:
            status = {
                "ok": False,
                "configured": True,
                "error": "SUPERVISOR_TOKEN non presente nell'ambiente",
                "fetched_at": self._last_status.get("fetched_at"),
                "points": sum(len(v) for v in self._cache_data.values()),
            }
            self._last_status = status
            return self._cache_data, dict(status)

        start_iso = f"{eff_year:04d}-01-01T00:00:00+01:00"
        change_ids = list(dict.fromkeys(v for k, v in active_map.items() if k not in MEAN_STAT_KEYS))
        mean_ids = list(dict.fromkeys(v for k, v in active_map.items() if k in MEAN_STAT_KEYS))
        timeout = aiohttp.ClientTimeout(total=25)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.ws_connect(self.ws_url, max_msg_size=64 * 1024 * 1024) as ws:
                    msg = await ws.receive_json()
                    if msg.get("type") != "auth_required":
                        raise RuntimeError(f"Risposta WS inattesa: {msg.get('type')}")

                    await ws.send_json({"type": "auth", "access_token": self.token})
                    auth_resp = await ws.receive_json()
                    if auth_resp.get("type") != "auth_ok":
                        raise RuntimeError(f"Autenticazione HA WS fallita: {auth_resp.get('message') or auth_resp}")

                    raw_change: dict[str, Any] = {}
                    raw_mean: dict[str, Any] = {}
                    req_id = 1
                    if change_ids:
                        await ws.send_json({
                            "id": req_id,
                            "type": "recorder/statistics_during_period",
                            "start_time": start_iso,
                            "statistic_ids": change_ids,
                            "period": "day",
                            "types": ["change"],
                        })
                        resp = await ws.receive_json()
                        if not resp.get("success"):
                            raise RuntimeError(f"Errore API recorder: {resp.get('error')}")
                        raw_change = resp.get("result") or {}
                        req_id += 1
                    if mean_ids:
                        await ws.send_json({
                            "id": req_id,
                            "type": "recorder/statistics_during_period",
                            "start_time": start_iso,
                            "statistic_ids": mean_ids,
                            "period": "day",
                            "types": ["mean"],
                        })
                        resp_m = await ws.receive_json()
                        if resp_m.get("success"):
                            raw_mean = resp_m.get("result") or {}

                    parsed: dict[str, dict[str, float]] = {k: {} for k in STAT_KEYS}
                    total_points = 0
                    for key, sid in active_map.items():
                        if key in MEAN_STAT_KEYS:
                            rows = raw_mean.get(sid, []) or []
                            daily: dict[str, float] = {}
                            for row in rows:
                                mv = row.get("mean")
                                if mv is None:
                                    continue
                                val = float(mv)
                                # Normalize €/MWh -> €/kWh when values are clearly per-MWh
                                if val > 5.0:
                                    val /= 1000.0
                                d = _to_local_date(row["start"])
                                daily[d] = round(val, 5)
                            parsed[key] = daily
                            total_points += len(daily)
                        else:
                            rows = raw_change.get(sid, []) or []
                            daily = {}
                            for row in rows:
                                chg = row.get("change")
                                if chg is None:
                                    continue
                                d = _to_local_date(row["start"])
                                daily[d] = round(daily.get(d, 0.0) + float(chg), 4)
                            parsed[key] = daily
                            total_points += len(daily)

                    self._cache_data = parsed
                    self._cache_sig = sig
                    self._cache_ts = now
                    self._last_status = {
                        "ok": True,
                        "configured": True,
                        "error": None,
                        "fetched_at": datetime.now(ROME_TZ).isoformat(timespec="seconds"),
                        "points": total_points,
                    }
                    return self._cache_data, dict(self._last_status)
        except Exception as err:
            _LOGGER.warning("Errore lettura statistiche HA via WebSocket: %s", err)
            status = {
                "ok": False,
                "configured": True,
                "error": str(err),
                "fetched_at": self._last_status.get("fetched_at"),
                "points": sum(len(v) for v in self._cache_data.values()),
            }
            self._last_status = status
            return self._cache_data, dict(status)
