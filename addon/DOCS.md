# SolarBill (`v2.0.0-beta.11`) — Documentazione

**SolarBill** è un'App (Add-on) isolata per **Home Assistant OS** che confronta in **sola lettura** le statistiche energetiche di Home Assistant con:

1. **CSV quartorari del distributore** (`POD;Grandezza;Data;00:00…`, `POD;Data;00:00 - 00:15…`, **e-distribuzione / Portale Consumi ARERA**), inclusi giorni da 25 ore del cambio ora legale.
2. **Bollette PDF del fornitore** (layout standard e fallback sullo **Scontrino dell'Energia ARERA**), separando automaticamente quota energia e Canone RAI, con controllo duplicati e scostamenti kWh.
3. **Export ufficiali GSE Ritiro Dedicato (`RID`)**: `DETTAGLIO_MISURE-*.csv` e `PAGEXP*.csv`, con scadenzario appreso automaticamente dalle date reali.

## Configurazione iniziale

1. Apri **SolarBill** dalla barra laterale di Home Assistant.
2. Vai su **Impostazioni & Impianto**:
   - compila anagrafica impianto, POD (usato come protezione anti-errore sui PDF), regime **GSE (`RID` / `SSP` / `CER`)**, kWp, accumulo, costo opzionale batteria e data di attivazione;
   - personalizza le etichette (*Fornitore*, *Distributore*, *Meter*, *Inverter*, *Bonus / Contributo*);
   - seleziona i tuoi sensori energia/costo/PUN di Home Assistant dal menu a tendina e premi **Salva sensori HA**.
3. Carica CSV distributore, PDF bollette e CSV GSE dalla scheda **Carica File**.
4. Dalla barra in alto puoi esportare il **CSV** o usare **Stampa / PDF**; in fondo a **Impostazioni** trovi **Backup & Ripristino JSON**.

## Privacy e isolamento

- Non modifica `home-assistant_v2.db`, `configuration.yaml` o le dashboard di Home Assistant.
- Tutti i dati caricati e le impostazioni restano in `/data/fotovoltaico_confronto.json`.

## Supporta il progetto

- **Aderisci alla CER (Carbon Zero — 12 mesi scontati tramite SolarBill, zero fino al 31/12/2027):** https://carbonzero.odoo.com/aderire?utm_source=solarbill
- **GitHub Sponsors:** https://github.com/sponsors/platini76
- **Buy Me a Coffee:** https://buymeacoffee.com/platini76
- **Repository e guida completa:** https://github.com/platini76/solarbill-ha-addon
