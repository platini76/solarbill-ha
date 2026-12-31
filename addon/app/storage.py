"""Isolated atomic JSON file storage (zero interaction with HA SQLite DB)."""
from __future__ import annotations

import copy
import json
import os
import tempfile
from datetime import datetime, timezone
from typing import Any

MAX_UPLOADS_LOG = 100

HA_ENTITY_KEYS = (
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

DEFAULT_HA_ENTITIES: dict[str, str] = {k: "" for k in HA_ENTITY_KEYS}

DEFAULT_CONFIG: dict[str, Any] = {
    "nome_impianto": "",
    "pod": "",
    "censimp": "",
    "contratto_gse": "",
    "indirizzo": "",
    "titolare": "",
    "fornitore_nome": "Fornitore",
    "distributore_nome": "Distributore",
    "meter_nome": "Meter",
    "inverter_nome": "Inverter",
    "modelli_pannelli": "",
    "modello_inverter": "",
    "bonus_label": "Bonus / Contributo",
    "potenza_kwp": 0.0,
    "potenza_inverter_kw": 0.0,
    "batteria_kwh": 0.0,
    "data_attivazione": "",
    "investimento_eur": 0.0,
    "bonus_tesla_eur": 0.0,
    "detrazione_pct": 50.0,
    "detrazione_anni": 10,
    "tariffa_autoconsumo_eur_kwh": 0.26,
    "quota_fissa_bolletta_mese_eur": 15.0,
    "costo_annuale_gse_eur": 8.54,
    "prezzo_gse_stima_eur_kwh": 0.125,
    "sim_ac_futuro_eur_kwh": None,
    "sim_gse_futuro_eur_kwh": None,
    "includi_cer": False,
    "regime_gse": "RID",
    "usa_prezzo_reale_bolletta": True,
    "usa_stima_gse_adattiva": True,
    "costo_batteria_eur": 0.0,
    "costo_batteria_incluso": True,
    "mostra_stats_maintainer": False,
    "maintainer_dl_baseline_amd64": 0,
    "maintainer_dl_baseline_aarch64": 0,
    "maintainer_dl_baseline_at": "",
    "ha_entities": DEFAULT_HA_ENTITIES,
    "panels": [],
}

DEFAULT_DATA: dict[str, Any] = {
    "config": DEFAULT_CONFIG,
    "asm_daily": {},
    "monthly": {},
    "meter_readings": [],
    "uploads_log": [],
}

MONTHLY_ALLOWED_FIELDS = {
    "unoenergy_eur": "float",
    "unoenergy_periodo": "str",
    "unoenergy_bimestrale": "bool",
    "unoenergy_kwh": "float",
    "unoenergy_quota_fissa_eur": "float",
    "unoenergy_quota_consumi_eur": "float",
    "unoenergy_quota_potenza_eur": "float",
    "unoenergy_canone_rai_eur": "float",
    "unoenergy_energia_eur": "float",
    "unoenergy_prezzo_marg_kwh": "float",
    "unoenergy_fattura_num": "str",
    "gse_rid_eur": "float",
    "gse_energia_netta": "float",
    "gse_energia_lorda": "float",
    "gse_costo_annuale_eur": "float",
    "gse_netto_pagato_eur": "float",
    "gse_data_valuta": "str",
    "gse_numero_documento": "str",
    "gse_stato_pagamento": "str",
    "gse_stato_misura": "str",
    "gse_data_acquisizione": "str",
    "gse_picco_kw": "float",
    "cer_incentivo_eur": "float",
    "note": "str",
}

CONFIG_ALLOWED_FIELDS = {
    "nome_impianto": "str",
    "pod": "str",
    "censimp": "str",
    "contratto_gse": "str",
    "indirizzo": "str",
    "titolare": "str",
    "fornitore_nome": "str",
    "distributore_nome": "str",
    "meter_nome": "str",
    "inverter_nome": "str",
    "modelli_pannelli": "str",
    "modello_inverter": "str",
    "bonus_label": "str",
    "potenza_kwp": "float",
    "potenza_inverter_kw": "float",
    "batteria_kwh": "float",
    "data_attivazione": "str",
    "investimento_eur": "float",
    "bonus_tesla_eur": "float",
    "detrazione_pct": "float",
    "detrazione_anni": "int",
    "tariffa_autoconsumo_eur_kwh": "float",
    "quota_fissa_bolletta_mese_eur": "float",
    "costo_annuale_gse_eur": "float",
    "prezzo_gse_stima_eur_kwh": "float",
    "sim_ac_futuro_eur_kwh": "float",
    "sim_gse_futuro_eur_kwh": "float",
    "includi_cer": "bool",
    "regime_gse": "str",
    "usa_prezzo_reale_bolletta": "bool",
    "usa_stima_gse_adattiva": "bool",
    "costo_batteria_eur": "float",
    "costo_batteria_incluso": "bool",
    "mostra_stats_maintainer": "bool",
    "maintainer_dl_baseline_amd64": "int",
    "maintainer_dl_baseline_aarch64": "int",
    "maintainer_dl_baseline_at": "str",
}

CONFIG_NULLABLE_FIELDS = frozenset({
    "sim_ac_futuro_eur_kwh",
    "sim_gse_futuro_eur_kwh",
})


def _coerce(value: Any, kind: str) -> Any:
    if value is None or value == "":
        if kind == "str":
            return ""
        if kind == "bool":
            return False
        return None
    if kind == "float":
        if isinstance(value, str):
            value = value.strip().replace("€", "").replace(" ", "")
            if "," in value and "." in value:
                value = value.replace(".", "").replace(",", ".")
            else:
                value = value.replace(",", ".")
        return float(value)
    if kind == "int":
        return int(float(str(value).replace(",", ".")))
    if kind == "bool":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "si", "sì", "on")
    return str(value).strip()


class JsonStore:
    """Atomic JSON file persistence stored in /data inside the isolated container."""

    def __init__(self, path: str = "/data/fotovoltaico_confronto.json") -> None:
        self.path = path
        self.data: dict[str, Any] = copy.deepcopy(DEFAULT_DATA)

    def load(self) -> dict[str, Any]:
        if not os.path.exists(self.path):
            self.data = copy.deepcopy(DEFAULT_DATA)
            return self.data
        with open(self.path, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict) and isinstance(loaded.get("data"), dict) and "asm_daily" not in loaded:
            loaded = loaded["data"]
        merged = copy.deepcopy(DEFAULT_DATA)
        if isinstance(loaded, dict):
            if isinstance(loaded.get("config"), dict):
                cfg_in = loaded["config"]
                ha_ent = copy.deepcopy(DEFAULT_HA_ENTITIES)
                if isinstance(cfg_in.get("ha_entities"), dict):
                    for k in HA_ENTITY_KEYS:
                        if cfg_in["ha_entities"].get(k) is not None:
                            ha_ent[k] = str(cfg_in["ha_entities"][k]).strip()
                merged["config"].update(cfg_in)
                merged["config"]["ha_entities"] = ha_ent
                if not isinstance(merged["config"].get("panels"), list):
                    merged["config"]["panels"] = []
            if isinstance(loaded.get("asm_daily"), dict):
                merged["asm_daily"] = loaded["asm_daily"]
            if isinstance(loaded.get("monthly"), dict):
                merged["monthly"] = loaded["monthly"]
            if isinstance(loaded.get("meter_readings"), list):
                merged["meter_readings"] = loaded["meter_readings"]
            if isinstance(loaded.get("uploads_log"), list):
                merged["uploads_log"] = loaded["uploads_log"][-MAX_UPLOADS_LOG:]
        self.data = merged
        return self.data

    def save(self) -> None:
        self.data["uploads_log"] = self.data.get("uploads_log", [])[-MAX_UPLOADS_LOG:]
        parent = os.path.dirname(self.path) or "."
        os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".sb_tmp_", suffix=".json", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.path)
        except Exception:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise

    def append_log(self, filename: str, kind: str, summary: str) -> None:
        entry = {
            "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "filename": filename,
            "kind": kind,
            "summary": summary,
        }
        self.data.setdefault("uploads_log", []).append(entry)
        self.data["uploads_log"] = self.data["uploads_log"][-MAX_UPLOADS_LOG:]

    def merge_asm_daily(self, parsed_daily: dict[str, dict[str, Any]]) -> dict[str, int]:
        asm_daily = self.data.setdefault("asm_daily", {})
        updated_days = 0
        for day, fields in parsed_daily.items():
            existing = asm_daily.get(day, {})
            changed = False
            for k, v in fields.items():
                if v is not None:
                    existing[k] = round(float(v), 4)
                    changed = True
            if changed:
                asm_daily[day] = existing
                updated_days += 1
        return {"days_updated": updated_days, "total_days": len(asm_daily)}

    def update_month(self, month: str, updates: dict[str, Any]) -> dict[str, Any]:
        monthly = self.data.setdefault("monthly", {})
        rec = monthly.get(month, {})
        for field, raw_val in updates.items():
            if field not in MONTHLY_ALLOWED_FIELDS:
                continue
            val = _coerce(raw_val, MONTHLY_ALLOWED_FIELDS[field])
            if val is None or val == "":
                rec.pop(field, None)
            else:
                rec[field] = val
        if rec:
            monthly[month] = rec
        else:
            monthly.pop(month, None)
        return rec

    def update_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        cfg = self.data.setdefault("config", copy.deepcopy(DEFAULT_CONFIG))
        if "bonus_eur" in updates and "bonus_tesla_eur" not in updates:
            updates = {**updates, "bonus_tesla_eur": updates["bonus_eur"]}
        for field, raw_val in updates.items():
            if field == "ha_entities" and isinstance(raw_val, dict):
                cur_ent = cfg.get("ha_entities") if isinstance(cfg.get("ha_entities"), dict) else copy.deepcopy(DEFAULT_HA_ENTITIES)
                for ek in HA_ENTITY_KEYS:
                    if ek in raw_val:
                        cur_ent[ek] = str(raw_val[ek] or "").strip()
                cfg["ha_entities"] = cur_ent
                continue
            if field not in CONFIG_ALLOWED_FIELDS:
                continue
            kind = CONFIG_ALLOWED_FIELDS[field]
            val = _coerce(raw_val, kind)
            if field in CONFIG_NULLABLE_FIELDS:
                cfg[field] = None if val is None else max(0.0, float(val))
                continue
            if val is not None:
                if field == "regime_gse":
                    val = val.upper() if val.upper() in ("RID", "SSP", "CER") else "RID"
                cfg[field] = val
        return cfg

    def replace_all(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Validate and atomically replace store contents from a JSON backup."""
        if not isinstance(payload, dict):
            raise ValueError("Backup JSON non valido (atteso oggetto radice)")
        for req_key in ("config", "asm_daily", "monthly"):
            if req_key not in payload or not isinstance(payload[req_key], dict):
                raise ValueError(f"Backup JSON non valido: sezione '{req_key}' mancante o errata")
        merged = copy.deepcopy(DEFAULT_DATA)
        cfg_in = payload["config"]
        ha_ent = copy.deepcopy(DEFAULT_HA_ENTITIES)
        if isinstance(cfg_in.get("ha_entities"), dict):
            for k in HA_ENTITY_KEYS:
                if cfg_in["ha_entities"].get(k) is not None:
                    ha_ent[k] = str(cfg_in["ha_entities"][k]).strip()
        merged["config"].update(cfg_in)
        merged["config"]["ha_entities"] = ha_ent
        if not isinstance(merged["config"].get("panels"), list):
            merged["config"]["panels"] = []
        reg = str(merged["config"].get("regime_gse") or "RID").upper()
        merged["config"]["regime_gse"] = reg if reg in ("RID", "SSP", "CER") else "RID"
        merged["asm_daily"] = payload["asm_daily"]
        merged["monthly"] = payload["monthly"]
        merged["meter_readings"] = payload["meter_readings"] if isinstance(payload.get("meter_readings"), list) else []
        merged["uploads_log"] = (payload["uploads_log"] if isinstance(payload.get("uploads_log"), list) else [])[-MAX_UPLOADS_LOG:]
        self.data = merged
        self.append_log("Ripristino backup", "backup", f"Ripristinati {len(merged['asm_daily'])}gg e {len(merged['monthly'])} mesi")
        self.save()
        return self.data

    def add_panel(self, panel: dict[str, Any]) -> list[dict[str, Any]]:
        seriale = str(panel.get("seriale", "") or "").strip()
        if not seriale:
            raise ValueError("Numero seriale modulo obbligatorio")
        rec = {
            "marca": str(panel.get("marca", "") or "").strip(),
            "modello": str(panel.get("modello", "") or "").strip(),
            "seriale": seriale,
        }
        cfg = self.data.setdefault("config", copy.deepcopy(DEFAULT_CONFIG))
        panels = [p for p in (cfg.get("panels") or []) if p.get("seriale") != seriale]
        panels.append(rec)
        cfg["panels"] = panels
        return panels

    def delete_panel(self, seriale: str) -> list[dict[str, Any]]:
        cfg = self.data.setdefault("config", copy.deepcopy(DEFAULT_CONFIG))
        cfg["panels"] = [p for p in (cfg.get("panels") or []) if p.get("seriale") != seriale]
        return cfg["panels"]

    def upsert_reading(self, reading: dict[str, Any]) -> list[dict[str, Any]]:
        date_str = str(reading.get("date", "")).strip()
        if not date_str:
            raise ValueError("Data lettura obbligatoria (YYYY-MM-DD)")
        rec: dict[str, Any] = {"date": date_str}
        for f in ("a1_plus", "a2_plus", "a3_plus", "a1_minus", "a2_minus", "a3_minus"):
            rec[f] = _coerce(reading.get(f), "float")
        rec["note"] = str(reading.get("note", "") or "").strip()

        readings = self.data.setdefault("meter_readings", [])
        readings = [r for r in readings if r.get("date") != date_str]
        readings.append(rec)
        readings.sort(key=lambda r: r.get("date", ""))
        self.data["meter_readings"] = readings
        return readings

    def delete_reading(self, date_str: str) -> list[dict[str, Any]]:
        readings = self.data.get("meter_readings", [])
        self.data["meter_readings"] = [r for r in readings if r.get("date") != date_str]
        return self.data["meter_readings"]
