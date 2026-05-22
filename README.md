# 🚀 CATPHAN QC ANALYZER  
## *Next-Generation Medical Physics Quality Control Platform*

> *“From raw DICOM slices to fully automated QA intelligence.”*

---

![banner](https://img.shields.io/badge/Medical%20Physics-Catphan%20600%20%2F%20700-0ea5e9?style=for-the-badge)
![backend](https://img.shields.io/badge/Backend-FastAPI-059669?style=for-the-badge)
![frontend](https://img.shields.io/badge/Frontend-Electron%20%2B%20HTML5-7c3aed?style=for-the-badge)
![status](https://img.shields.io/badge/Status-Experimental-orange?style=for-the-badge)

---

# 🌌 OVERVIEW

**Catphan QC Analyzer** is a high-performance desktop application designed for advanced **CT Quality Control** workflows using:

- Catphan 600
- Catphan 700

The platform combines:

✅ Interactive Electron GUI  
✅ Python scientific backend  
✅ FastAPI REST architecture  
✅ Real-time DICOM visualization  
✅ Interactive ROI editing  
✅ Automated module detection  
✅ Advanced physics analysis  
✅ HTML/PDF report generation

The project is a full migration of legacy Python/Tkinter notebooks into a modern modular architecture while preserving the original scientific algorithms.

---

# ⚛️ ARCHITECTURE

```text
 ┌────────────────────────────┐
 │        ELECTRON UI         │
 │  HTML + CSS + JavaScript   │
 └────────────┬───────────────┘
              │ IPC
 ┌────────────▼───────────────┐
 │       preload.js API       │
 │   Secure context bridge    │
 └────────────┬───────────────┘
              │ HTTP REST
 ┌────────────▼───────────────┐
 │        FASTAPI BACKEND     │
 │        backend/api.py      │
 └────────────┬───────────────┘
              │
 ┌────────────▼───────────────┐
 │ Scientific Analysis Engine │
 │ Catphan600 / Catphan700    │
 │ Legacy Notebook Algorithms │
 └────────────────────────────┘
```

---

# 🧠 CORE PHILOSOPHY

This project does **NOT** rewrite the physics.

Instead:

✅ Existing validated scientific notebooks are preserved  
✅ GUI dependencies are removed  
✅ FastAPI wraps the original analysis pipeline  
✅ Electron provides the new interactive frontend

This guarantees:

- Scientific consistency
- Faster migration
- Lower validation risk
- Easier debugging
- Maximum reuse of proven code

---

# 🔬 SUPPORTED MODULES

## 🟥 Catphan 600

| Module | Description |
|---|---|
| CTP404 | Sensitometry / Geometry |
| CTP591 | Slice Thickness |
| CTP528 | MTF / Resolution |
| CTP515 | Low Contrast |
| CTP486 | Uniformity |

---

## 🟦 Catphan 700

| Module | Description |
|---|---|
| CTP682 | Sensitometry |
| CTP714 | MTF / Resolution |
| CTP515 | Low Contrast |
| CTP712 | Uniformity |

---

# 🎨 FRONTEND FEATURES

The Electron frontend provides a modern dark-theme medical UI with:

- Interactive thumbnail grid
- Dynamic WL/WW
- Large slice preview
- ROI overlays
- Drag & drop ROI manipulation
- PSF / ramp selection
- Real-time HU measurements
- Automatic module assignment
- Step-by-step workflow
- HTML report viewer

---

# 🧬 INTERACTIVE ROI SYSTEM

The new widget system replicates the legacy Tkinter experience with modern web technologies.

Example features from the `CTP682` interactive widget:

✅ ROI drag  
✅ Rotation controls  
✅ Mirror mode  
✅ WL/WW sliders  
✅ Ramp wire selection  
✅ PSF pin placement  
✅ Real-time HU tables  
✅ Overlay rendering

---

# ⚡ BACKEND ENGINE

The backend is implemented using **FastAPI** and exposes a complete REST API for the frontend.

## Available capabilities

### 📂 DICOM
- Load DICOM series
- Thumbnail generation
- WL/WW rendering
- Metadata extraction

### 🎯 Assignment
- Automatic slice assignment
- Manual override
- Offset-based module localization

### 🔍 Analysis
- Per-module analysis
- Overlay generation
- Result serialization
- Interactive ROI support

### 📄 Reports
- HTML reports
- PDF export
- QC summaries

---

# 🛰️ ELECTRON MAIN PROCESS

The Electron application automatically:

- Starts the Python backend
- Opens the BrowserWindow
- Handles IPC dialogs
- Manages process cleanup

---

# 🧪 TECHNOLOGY STACK

## FRONTEND
- Electron
- Vanilla JavaScript
- HTML5
- CSS3

## BACKEND
- FastAPI
- Uvicorn
- NumPy
- Pydicom
- Pillow
- Scientific Python ecosystem

## COMMUNICATION
- REST API
- IPC bridge
- JSON serialization

---

# 🌠 UI STYLE

The interface uses a cinematic dark medical theme inspired by:

- Radiology workstations
- PACS viewers
- Scientific dashboards
- Aerospace telemetry systems

Key visual characteristics:

```text
• Deep blue backgrounds
• Neon accent highlights
• High-contrast readability
• Large thumbnail workflows
• Medical-grade layout spacing
• Animated status feedback
```

---

# 🚀 QUICK START

## 1️⃣ Install dependencies

```bash
npm install
```

---

## 2️⃣ Install Python requirements

```bash
pip install fastapi uvicorn numpy pillow pydicom scipy matplotlib scikit-image
```

---

## 3️⃣ Start application

```bash
npm start
```

Electron will:

✅ Launch the FastAPI backend  
✅ Open the desktop UI  
✅ Connect automatically to port `8700`

---

# 🧭 PROJECT STRUCTURE

```text
project/
│
├── backend/
│   └── api.py
│
├── frontend/
│   ├── index.html
│   ├── style.css
│   ├── app.js
│   └── widgets/
│       └── ctp682_widget.js
│
├── catphan600/
├── catphan700/
├── shared/
│
├── preload.js
├── main.js
└── package.json
```

---

# 🧠 LONG-TERM ROADMAP

## Planned Features

### 🔥 Advanced Analysis
- Fully interactive MTF
- Automated LCD detection
- Advanced PSF fitting
- 3D phantom localization

### 🌍 Platform Expansion
- Linux support
- macOS notarization
- Portable builds

### 📊 Reporting
- Enterprise PDF engine
- Batch analysis
- Historical QC database
- Trend analysis

### 🤖 AI / ML
- Intelligent ROI suggestions
- Auto anomaly detection
- Predictive QC alerts

---

# 🛡️ DESIGN PRINCIPLES

```text
✔ Preserve validated scientific logic
✔ Separate physics from GUI
✔ Maximum transparency
✔ Operator override always possible
✔ Fast iteration
✔ Modular architecture
✔ Future-proof backend
```

---

# 🌌 FINAL VISION

Catphan QC Analyzer aims to become:

> A complete next-generation CT Quality Control ecosystem  
> combining scientific rigor, interactive visualization,  
> and modern software engineering.

---

# 👨‍🚀 AUTHOR

**Christian Bracco**  
Medical Physics Specialist  
CT / Nuclear Medicine / Advanced QC Systems

---

# ⭐ STATUS

```text
Current Phase:
[███████████░░░░░░░] 65%

✔ Backend architecture
✔ Electron integration
✔ DICOM loading
✔ Interactive widgets
⏳ Full module migration
⏳ Advanced reporting
⏳ Final validation
```

---

# ✨ “The physics already works.  
The mission now is to build the cockpit.”
