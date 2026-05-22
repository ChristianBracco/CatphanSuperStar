# Catphan QC Analyzer

Applicazione web per l'analisi di Qualità (QC) di phantom Catphan 600 e Catphan 700 da serie CT DICOM.

Sviluppato da **S.C.I. Fisica Sanitaria** — A.O. Ospedale Mauriziano, Torino / A.O.U. San Luigi Gonzaga, Orbassano.

---

## Architettura

```
┌─────────────────────────────────────────────────────────┐
│                    Frontend (HTML/JS)                     │
│  index.html + CSS + JS modules (step1-5, charts, ui)    │
├─────────────────────────────────────────────────────────┤
│                  Backend (FastAPI/Python)                 │
│  api.py — REST endpoints, overlay generation            │
├─────────────────────────────────────────────────────────┤
│              Moduli di Analisi (Python)                   │
│  catphan700/ (CTP682, CTP714, CTP515, CTP712)          │
│  catphan600/ (CTP404, CTP591, CTP528, CTP515, CTP486)  │
│  shared/ (dicom_loader, phantom_geometry, roi_tools)    │
└─────────────────────────────────────────────────────────┘
```

### Stack Tecnologico
- **Backend**: Python 3.12+, FastAPI, uvicorn, numpy, scipy, scikit-image, matplotlib, pydicom
- **Frontend**: HTML5, CSS3, JavaScript vanilla (no framework)
- **Grafici**: SVG inline (charts.js) + matplotlib (overlay PNG)
- **Report**: HTML statico con CSS print-ready → PDF via browser

---

## Struttura Directory

```
Catphan6C7C_Analysis/
├── backend/
│   └── api.py                 # Server FastAPI — tutti gli endpoint REST
├── catphan700/
│   ├── config/offsets_700.json
│   ├── modules/
│   │   ├── ctp682.py          # Sensitometria + Geometria + Spessore + PSF/MTF
│   │   ├── ctp714.py          # Alta Risoluzione (gauge visivo)
│   │   ├── ctp712.py          # Uniformità (5 ROI + profili + NPS)
│   │   └── ctp404.py          # Clone CTP682 per compatibilità
│   └── pipeline700.py         # Orchestratore analisi Catphan 700
├── catphan600/
│   ├── config/offsets_600.json
│   ├── modules/
│   │   ├── ctp404.py          # Sensitometria + Geometria + Spessore + PSF/MTF
│   │   ├── ctp591.py          # Slice Thickness (bead ramps) + PSF/MTF
│   │   ├── ctp528.py          # Alta Risoluzione (MTF gauge)
│   │   ├── ctp515.py          # Low Contrast (supra-slice)
│   │   └── ctp486.py          # Uniformità
│   └── pipeline600.py         # Orchestratore analisi Catphan 600
├── shared/
│   ├── dicom_loader.py        # Caricamento serie DICOM
│   ├── phantom_geometry.py    # Centro phantom, ROI, offset
│   ├── phantom_detection.py   # Auto-detect modello phantom
│   ├── assignment_logic.py    # Assegnazione slice → moduli
│   └── roi_tools.py           # Utilità ROI circolari
├── frontend/
│   ├── index.html             # Pagina principale (5 step)
│   ├── css/
│   │   ├── style.css          # Stili globali + tema dark/light
│   │   └── modules.css        # Stili specifici moduli
│   └── js/
│       ├── api.js             # Client HTTP per backend
│       ├── state.js           # Stato applicazione (AppState)
│       ├── ui.js              # Utilità UI (show/hide, format, icons)
│       ├── app.js             # Entry point (init, theme, hospital toggle)
│       ├── step1-load.js      # Step 1: Caricamento DICOM
│       ├── step2-slices.js    # Step 2: Selezione slice → moduli
│       ├── step3-info.js      # Step 3: Informazioni controllo QC
│       ├── step4-analysis.js  # Step 4: Analisi interattiva per modulo
│       ├── step5-report.js    # Step 5: Report con card e export
│       └── charts.js          # Libreria grafici SVG inline
├── catphan700_custom.py       # Generazione report HTML/PDF
├── attinuationCoef.py         # Coefficienti attenuazione NIST (energia efficace)
├── sensitometrydata.xlsx      # Dati sensitometria di riferimento
├── run_server.py              # Avvio server
├── logo-mauriziano.jpg        # Logo A.O. Mauriziano
└── logoSanLuigiOrbassano.png  # Logo A.O.U. San Luigi
```

---

## Flusso di Lavoro (5 Step)

### Step 1 — Caricamento DICOM
- Seleziona cartella con serie CT del phantom
- Auto-detect modello (Catphan 600 o 700)
- Caricamento e ordinamento per SliceLocation

### Step 2 — Selezione Slice
- Griglia thumbnail con WL/WW regolabile
- Assegnazione manuale o automatica slice → moduli
- Codice colore per modulo

### Step 3 — Informazioni Controllo
- Tipo controllo (Costanza, Annuale, Accettazione)
- Operatori, Presidio, Sala
- Metadati DICOM automatici

### Step 4 — Analisi Interattiva
Per ogni modulo:
- Canvas DICOM con overlay ROI interattivo
- Drag/drop ROI, rotazione, mirror
- WL/WW presets per modulo
- Analisi con risultati in tempo reale
- Grafici SVG (linearità, MTF, NPS, profili, deviazioni)

### Step 5 — Report
- Card riassuntive per modulo con PASS/FAIL
- Export HTML (report completo con grafici SVG)
- Export PDF (via stampa browser con CSS ottimizzato)
- Salvataggio database (JSON fallback)

---

## Moduli di Analisi

### CTP682 / CTP404 — Sensitometria e Geometria

| Misura | Metodo |
|--------|--------|
| **Linearità HU** | Regressione lineare HU misurato vs nominale → R² (PASS se ≥ 0.9) |
| **Inserti** | ROI circolari su 7-10 materiali, confronto con valori nominali da manuale |
| **Energia efficace** | Regressione μ_rel vs HU su griglia 40-150 keV (dati NIST) |
| **Pixel Spacing** | Valore DICOM + verifica geometrica dal raggio phantom |
| **Spessore di strato** | FWHM dell'envelope dei picchi bead × spaziatura (metodo bead ramp) |
| **PSF / MTF** | LSF radiale → |FFT| normalizzata per ogni pin (bead/wire) |

**Materiali (Catphan 700):** Air, Lung #7112, PMP, LDPE, Polystyrene, Acrylic, Bone 20%, Delrin, Bone 50%, Teflon

**Materiali (Catphan 600):** Air, PMP, LDPE, Polystyrene, Acrylic, Delrin, Teflon

### CTP591 — Slice Thickness + PSF (solo Catphan 600)

Modulo dedicato con bead ramps e pin PSF. Importa le funzioni di calcolo da CTP404.

- **Bead Ramp 1**: spacing 1.0 mm (coarse)
- **Bead Ramp 2**: spacing 0.25 mm (fine)
- **PSF pins**: Bead 0.28mm, Wire 0.05mm, Bead 0.18mm

### CTP714 / CTP528 — Alta Risoluzione

Metodo: esame obiettivo visivo delle mire (gauge 1-15 lp/cm).
L'operatore dichiara il numero massimo di coppie di linee visibili.

### CTP515 — Low Contrast

| Misura | Metodo |
|--------|--------|
| **CNR** | \|HU_obj − HU_bg\| / σ_bg (soglia ≥ 1.0) |
| **d' (Rose)** | Indice di detezione statistico |
| **PC (erf)** | Probabilità di risposta corretta |
| **d50** | Diametro minimo rilevabile (interpolazione curva CD) |
| **Costante CD** | k = Contrasto × Diametro |

3 livelli di contrasto (1.0%, 0.5%, 0.3%) × 9 diametri (2-15 mm) = 27 target.

### CTP712 / CTP486 — Uniformità

| Misura | Metodo |
|--------|--------|
| **Uniformity Index** | (max − min) / 2 delle 5 ROI |
| **INU** | (max − min) / (max + min + 2000) × 100% |
| **Deviazioni** | Centro − periferia per ogni ROI |
| **Noise** | σ media delle 4 ROI periferiche (PASS se < 5 HU) |
| **Mean CT#** | HU centro vs atteso (12 ± 10 HU) |
| **NPS** | Noise Power Spectrum radiale (FFT 2D) |
| **Profili** | Diametrali H/V con UI = (max−min)/2 |

ROI: 5 circolari (centro + top/bottom/left/right a 80mm).
Profili limitati al raggio interno (≤ 75mm o distanza ROI − 5mm).

---

## Backend API — Endpoint Principali

| Endpoint | Metodo | Descrizione |
|----------|--------|-------------|
| `/health` | GET | Stato server |
| `/load-dicom` | POST | Carica serie DICOM |
| `/slices` | GET | Lista slice caricate |
| `/slice-image/{idx}` | GET | Immagine PNG con windowing |
| `/assign-slices` | POST | Assegnazione automatica |
| `/assign-slices-manual` | POST | Assegnazione manuale |
| `/analyze` | POST | Analisi singolo modulo |
| `/analyze-all` | POST | Analisi tutti i moduli |
| `/generate-report` | POST | Genera report HTML |
| `/save-to-database` | POST | Salva risultati |
| `/roi-positions/{mod}` | GET | Posizioni ROI per overlay interattivo |
| `/pixel-value/{mod}` | GET | Valore HU a coordinate |
| `/measure-roi/{mod}` | GET | Misura ROI circolare |

---

## Report HTML/PDF

Il report viene generato come file HTML statico con:
- Logo ospedale dinamico (Mauriziano / San Luigi)
- Sezioni: Apparecchiatura, Informazioni controllo, Parametri di analisi
- Card per modulo con badge PASS/FAIL
- Grafici SVG inline (linearità, MTF, deviazioni, profili, contrast-detail)
- Tabelle dati (inserti HU, ROI uniformità, target low contrast)
- Sezione conclusioni con checkbox normativa D.Lgs 101/2020
- Immagini DICOM analizzate (griglia 2×2)

### Stampa PDF
- CSS `@media print` ottimizzato per A4
- `print-color-adjust: exact` per colori badge
- Font Georgia serif per leggibilità
- Grafici SVG scalabili senza perdita di qualità

---

## Configurazione e Avvio

### Requisiti
```
pip install fastapi uvicorn numpy scipy scikit-image matplotlib pydicom pillow openpyxl
```

### Avvio Server
```bash
cd Catphan6C7C_Analysis
uvicorn backend.api:app --port 8700 --reload
```

### Accesso Frontend
Aprire `frontend/index.html` nel browser (o servire con un web server).
Il frontend si connette a `http://127.0.0.1:8700`.

---

## Costanti e Tolleranze

| Parametro | Valore | Fonte |
|-----------|--------|-------|
| Tolleranza HU | ±40 HU (globale), per-materiale da manuale | IPEM 91 |
| Scaling | ±1.0 mm | AAPM TG-66 |
| Spessore | ±1.0 mm (adattiva: ±1.5 per 5-10mm, ±2.0 per >10mm) | ACR |
| CNR soglia | 1.0 | — |
| Uniformità | ±5.0 HU | IPEM 91 |
| Noise | < 5.0 HU (σ periferiche) | IPEM 91 |
| Mean CT# | 12 ± 10 HU (acrilico) | Catphan Manual |
| Linearità | R² ≥ 0.9 | — |
| Raggio ROI uniformità | 10 mm (diametro 20mm) | ACR / IPEM 91 |
| Distanza ROI periferiche | 80 mm | Catphan 700 Manual |
| Raggio phantom CTP682 | 75.25 mm | Catphan 700 Manual |
| Bead spacing R1 | 1.0 mm | Catphan Manual |
| Bead spacing R2 | 0.25 mm | Catphan Manual |

---

## Normativa di Riferimento

- **D.Lgs 31.07.2020 n.101** — Art. 163 (controlli di qualità)
- **IPEM Report 91** — Recommended Standards for CT Scanner QA
- **AAPM TG-66** — Quality Assurance for CT Simulators
- **ACR CT QC Manual** — American College of Radiology

---

## Autori

- Christian Bracco — S.C.I. Fisica Sanitaria, A.O. Ospedale Mauriziano, Torino
