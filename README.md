<div align="center">

<img src="addon/logo.png" alt="SolarBill" width="340" />

# SolarBill

**App isolata per Home Assistant OS dedicata al bilancio economico del fotovoltaico in Italia**

Confronta in **sola lettura** le statistiche di Home Assistant con i **CSV quartorari del distributore**, le **bollette PDF del fornitore** e gli export ufficiali **GSE Ritiro Dedicato (`RID`)**.

![Version](https://img.shields.io/badge/versione-v2.0.0--beta.13-f59e0b?style=for-the-badge)
[![Build App](https://github.com/platini76/solarbill-ha-addon/actions/workflows/build.yml/badge.svg)](https://github.com/platini76/solarbill-ha-addon/actions/workflows/build.yml)
![License](https://img.shields.io/badge/licenza-MIT-10b981?style=for-the-badge)
![Home Assistant](https://img.shields.io/badge/Home%20Assistant-OS%20App-41BDF5?style=for-the-badge&logo=home-assistant&logoColor=white)

<br/>

[![GitHub Sponsors](https://img.shields.io/github/sponsors/platini76?style=for-the-badge&logo=githubsponsors&label=GitHub%20Sponsors&color=ea4aaa)](https://github.com/sponsors/platini76)
&nbsp;
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-Supporta%20SolarBill-FFDD00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/platini76)

<br/>

[![Aggiungi repository App in Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fplatini76%2Fsolarbill-ha-addon)

<sub>Clicca il pulsante **My Home Assistant** (EZ-Button) per aprire direttamente lo **Store → Aggiungi repository** nella tua istanza di Home Assistant.</sub>

</div>

> **Nota sulla privacy degli screenshot:** tutte le immagini in questa guida sono state generate con un set di **dati completamente fittizi** (*Casa Solare, Via Roma 10, Milano — 6 kWp + 10 kWh*), senza alcun dato reale.

---

## ✨ Cosa fa SolarBill

- **Zero impatto su Home Assistant Core:** gira in un container isolato con Ingress nella barra laterale e legge le statistiche a lungo termine tramite WebSocket/API ufficiali in **sola lettura**. Non modifica `home-assistant_v2.db`, `configuration.yaml` né le dashboard.
- **Recupero reale ben distinto:** separa chiaramente **risparmio da consumi evitati** (a tariffa fissa oppure, con un clic, al **prezzo marginale reale mese per mese / bimestre** ricavato dalle tue bollette, senza medie multi-mese fuorvianti) e **incasso energia venduta (`GSE RID` / `SSP` / `CER`)** con barra di ripartizione percentuale.
- **Rendimento & ROI Batteria:** calcola efficienza round-trip reale (`scarica ÷ carica`), cicli equivalenti, valore economico netto cumulato/annuo e payback dedicato della sola batteria (opzionale).
- **Stima GSE con sensore PUN di HA:** collega un eventuale sensore `PUN` / prezzo zonale (`€/kWh` o `€/MWh`) di Home Assistant per stimare i mesi GSE non ancora liquidati.
- **Ripartizione fasce ARERA `F1 / F2 / F3`:** barre percentuali di prelievo e immissione dai quartorari con indicazione su tariffa monoraria vs bioraria/trioraria.
- **Backup JSON 1-clic & Stampa/PDF:** scarica/ripristina l'intero archivio locale di SolarBill e genera un report stampabile/PDF pulito con un clic.
- **Bacheca «Grazie agli Sponsor»:** riconosce pubblicamente gli sponsor GitHub (sincronizzati tramite GitHub Action opzionale in `sponsors.json`) e supporter Buy Me a Coffee.
- **Storico reale congelato & Payback a 2 fasi (impianto e batteria):** ogni mese passato resta calcolato con i prezzi reali di quel mese (bollette, GSE e storico HA) e non viene mai riscritto. La curva di rientro a 15 anni separa lo **storico reale fino ad oggi** dalla **proiezione futura sul solo capitale residuo** (calcolata sul ritmo degli ultimi 12 mesi); una volta raggiunto il pareggio, il rientro resta definitivamente bloccato (`✓ Già ammortizzato`).
- **Payback completo e simulatore What-If futuro:** calcola il rientro di cassa con **rate di detrazione fiscale** applicate al totale lordo della fattura, eventuale contributo/bonus diretto, curva cumulativa a 15 anni, confronto anno su anno e campi opzionali di **scenario prezzi futuri** validi solo da oggi in avanti.
- **Scadenzario dinamico GSE RID:** apprende automaticamente dalle date reali dei tuoi file `DETTAGLIO_MISURE` e `PAGEXP` la finestra di acquisizione misura (`M+1`), fatturazione stimata (`~25 M+1`) e bonifico/valuta (`M+2`), segnalando ritardi e mesi in attesa con **kWh stimati**.
- **Diagnostica automatica in tempo reale:** verifica scarti tra distributore, meter principale e inverter, variazioni improvvise sull'ultimo mese, coerenza kWh bolletta vs distributore (segnalando consumi stimati o conguagli), misure GSE vs distributore e buchi giornalieri di acquisizione HA.
- **Dati mancanti raggruppati per fonte:** riquadri compatti cliccabili divisi per **GSE RID**, **Fornitore** e **Distributore**, con accesso rapido all'upload preimpostato.
- **Totalmente personalizzabile da UI:** nome impianto, anagrafica, POD, kWp, accumulo, etichette (*Fornitore*, *Distributore*, *Meter*, *Inverter*, *Bonus*), mappatura dei sensori Home Assistant tramite menu a tendina, letture fisiche contatore e lista moduli.
- **Auto-refresh silenzioso e cache-busting:** aggiorna automaticamente le statistiche di HA ogni 5 minuti e quando torni sulla scheda, senza interrompere eventuali modifiche in corso.

---

## 📸 Panoramica delle schermate (dati mockup)

### 1. Panoramica & Payback
Riepilogo del rientro dell'investimento, barra bicolore **risparmio vs vendita GSE**, bollette **nette RAI** (con importo comprensivo di RAI indicato sotto), grafici SVG interattivi, avvisi raggruppati per fonte e simulatore economico.

![Panoramica e Payback](docs/images/01-panoramica-payback.png)

### 2. Tabella Mensile
Filtri dinamici (**`Era FV`** attiva di default, singoli anni presenti, **`Tutti`**), modalità **`Giorni distributore (equo)`** vs **`Mese intero HA`**, colonna dedicata **`Risp. €`** accanto a **`Benef.`**, evidenziazione dei valori stimati e modifica rapida di ogni singolo mese (incluso campo **Canone RAI** separato).

![Tabella Mensile](docs/images/02-tabella-mensile.png)

### 3. Diagnostica automatica & Scostamenti
Controlli calcolati dinamicamente sui tuoi dati (nessun testo statico), grafici comparativi di prelievo e immissione, drill-down giornaliero con fasce ARERA **F1 / F2 / F3** e top 10 scostamenti giornalieri.

![Diagnostica e Scostamenti](docs/images/03-diagnostica-scostamenti.png)

### 4. Carica File & Storico
Upload multiplo con trascinamento e rilevamento automatico del formato, **zero duplicati** sui CSV quartorari (i giorni già presenti vengono aggiornati in sicurezza), avvisi automatici su **fatture duplicate** e **scostamenti kWh bolletta vs distributore**, e storico completo delle importazioni.

![Carica File](docs/images/04-carica-file.png)

### 5. Impostazioni & Impianto
Form completo per anagrafica, potenze, etichette personalizzate, selezione dei **sensori energia/costo di Home Assistant** tramite menu a tendina, registro delle letture fisiche del contatore (`A1+/A2+/A3+`, `A1−/A2−/A3−`) e gestione dei moduli installati.

![Impostazioni e Impianto](docs/images/05-impostazioni-impianto.png)

---

## 🚀 Guida all'installazione e configurazione

### Passo 1 — Aggiungere il repository in Home Assistant OS
Clicca il pulsante **Aggiungi repository** qui sopra, oppure manualmente:
1. Apri **Impostazioni → App → Store**.
2. Menu **⋮** in alto a destra → **Repository**.
3. Aggiungi l'URL:
   ```text
   https://github.com/platini76/solarbill-ha-addon
   ```
4. Cerca **SolarBill**, clicca **Installa** (immagini Docker precompilate **`amd64` / `aarch64`** da GitHub Container Registry `ghcr.io`, avvio rapido) e poi **Avvia**.
5. Attiva **Mostra nella barra laterale** (già preconfigurato tramite Ingress).

### Passo 2 — Configurare l'impianto e le etichette
1. Apri **SolarBill** dalla barra laterale di Home Assistant.
2. Vai nella scheda **Impostazioni & Impianto**.
3. Nel primo riquadro (**Dati impianto & etichette configurabili**) inserisci:
   - Nome impianto, POD (usato come **blocco di sicurezza** per ignorare bollette di altri POD), CENSIMP, contratto GSE RID e data di attivazione FV.
   - Potenza moduli (`kWp`), inverter (`kW`), accumulo (`kWh`) e descrizioni libere.
   - **Etichette personalizzate** (es. *Enel / Octopus / Fornitore*, *e-distribuzione / Areti*, *Shelly / Meter*, *Inverter*, *Bonus / Contributo*). Si aggiorneranno automaticamente in tutta l'interfaccia, nei grafici, nella diagnostica e nell'export CSV.
4. Premi **Salva impostazioni impianto**.

### Passo 3 — Collegare i sensori Home Assistant
Nel riquadro **Sensori Home Assistant (sola lettura)**:
- **Contatore / Meter principale:** scegli i tuoi sensori cumulativi (`kWh`) di **Energia prelevata** e **Energia immessa** dalla rete (ed eventualmente costo/compenso in `€`).
- **Inverter & Batteria *(opzionali)*:** scegli produzione solare, prelievo/immissione visti dall'inverter, consumo casa e carica/scarica batteria.
- Premi **Salva sensori HA**. I dati storici del recorder verranno caricati istantaneamente.

> Puoi cambiare o scollegare qualsiasi sensore in ogni momento senza riavviare Home Assistant.

### Passo 4 — Caricare CSV, bollette PDF ed export GSE
Vai nella scheda **Carica File** (il rilevamento formato è automatico):

| Fonte | Formati supportati | Note |
| :--- | :--- | :--- |
| **Distributore (quartorari)** | `POD;Grandezza;Data;00:00…`, `POD;Data;00:00 - 00:15…`, **e-distribuzione / Portale Consumi ARERA** | Gestisce i giorni di **cambio ora legale** (25 ore) e mantiene le fasce ARERA `F1/F2/F3` allineate anche con celle vuote. |
| **Bollette PDF** | Layout standard testati + fallback **Scontrino dell'Energia ARERA** | Separa **quota energia** e **Canone RAI**, riconosce note di credito/storno, blocca POD errati e avvisa su fatture duplicate o scarti kWh >5%. |
| **GSE Ritiro Dedicato (`RID`)** | `DETTAGLIO_MISURE-*.csv` e `PAGEXP*.csv` ufficiali (più CSV/XLSX generici) | Allinea `kWh` netti, picco kW, stato misura (`Assente` / `Valida`), data acquisizione, data valuta (`M+2`), costi amministrativi e numero documento. |

> **Zero duplicati:** ricaricare un CSV di mese completo sopra un parziale aggiorna i giorni sovrapposti e aggiunge quelli nuovi senza mai sommarli due volte.

### Passo 5 — Impostare i parametri economici (e scenario futuro opzionale)
Nella scheda **Panoramica & Payback** scorri fino al **Simulatore parametri economici** e imposta:
- **Investimento lordo (€)** della fattura
- **Bonus / Contributo diretto (€)** detratto dalla spesa viva
- **Detrazione fiscale (%)** e **Anni detrazione** (calcolata sul totale lordo della fattura e spalmata per anno sulla curva di cassa a 15 anni)
- **Costo annuale GSE (€)**
- *(Opzionale)* **Scenario prezzi futuri (What-If · solo da oggi in avanti)**: **Autoconsumo futuro (€/kWh)** e **Vendita GSE futura (€/kWh)** per simulare prezzi diversi **solo** sul capitale residuo futuro, senza mai toccare i mesi passati già calcolati ai prezzi reali. I prezzi manuali di fallback restano disponibili in *Opzioni avanzate* (usati solo se mancano bollette e sensori HA).

Premi **Salva e aggiorna** per aggiornare curva, KPI e tempi di rientro.

---

## 🔒 Privacy, sicurezza ed esportazione

- Tutti i dati caricati e le impostazioni restano esclusivamente in **`/data/fotovoltaico_confronto.json`** dentro il container isolato di SolarBill (incluso nei backup automatici delle App di Home Assistant).
- Il repository non contiene alcun dato reale: `.gitignore` e `.dockerignore` escludono automaticamente `*.json`, `*.csv`, `*.pdf`, `*.xlsx` e `*.numbers`.
- Il pulsante **Esporta CSV** in alto genera un file compatibile con **Numbers ed Excel** (separatore `;`, virgola decimale, protezione anti formula-injection).

---

## 🧪 Stato della beta (`v2.0.0-beta.13`)

- Compatibile con **Home Assistant OS** (`amd64` e `aarch64`).
- Testato su flussi reali italiani con parser ufficiali GSE RID (`DETTAGLIO_MISURE` + `PAGEXP`) e bollette con Scontrino ARERA / Canone RAI / storni.
- Per fornitori PDF molto particolari che non seguono la nomenclatura standard ARERA, ogni campo mensile resta sempre modificabile manualmente dalla **Tabella Mensile**.

Segnalazioni, bug e miglioramenti sono benvenuti nella sezione **Issues**!

---

## 🌱 Comunità Energetica Rinnovabile (CER)

Vuoi aderire a una **Comunità Energetica Rinnovabile (CER)** per valorizzare l'energia solare condivisa? SolarBill include una **verifica automatica dei requisiti** per **CER Carbon Zero** (regime `RID`, attivazione dopo `08/08/2025`, assenza di Superbonus 110%, potenza `≤ 1 MW` e nota sull'area prioritaria Nord-Ovest) direttamente in **Impostazioni** e, se il tuo impianto è idoneo come produttore, con una card dedicata e richiudibile in **Panoramica**:

- **[Aderisci alla CER Carbon Zero](https://carbonzero.odoo.com/aderire?utm_source=solarbill)** — *vantaggio SolarBill: **12 mesi di adesione scontati**, quota a zero fino al **31/12/2027** (il link e la card si nascondono automaticamente se hai già attivato `CER` nelle impostazioni).*

---

## ❤️ Supporta il progetto

Se **SolarBill** ti aiuta a tenere sotto controllo il tuo impianto fotovoltaico e le bollette, puoi supportarne lo sviluppo con **GitHub Sponsors** o offrendomi un caffè:

<p align="left">
  <a href="https://github.com/sponsors/platini76">
    <img src="https://img.shields.io/github/sponsors/platini76?style=for-the-badge&logo=githubsponsors&label=GitHub%20Sponsors&color=ea4aaa" alt="GitHub Sponsors" />
  </a>
  &nbsp;
  <a href="https://buymeacoffee.com/platini76">
    <img src="https://img.shields.io/badge/Buy%20Me%20a%20Coffee-Supporta%20SolarBill-FFDD00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black" alt="Buy Me a Coffee" />
  </a>
</p>

Rilasciato sotto licenza **[MIT](LICENSE)** — Copyright © 2026 `platini76`.
