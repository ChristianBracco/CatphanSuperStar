"""
backend/api.py
--------------
FastAPI REST backend per Catphan QC Analyzer.

Espone tutti gli endpoint necessari al frontend JS per:
  - Caricare serie DICOM
  - Ottenere thumbnail/immagini con WL/WW
  - Assegnare slice ai moduli (auto/manuale)
  - Eseguire analisi per modulo
  - Generare report

Avvio:
    uvicorn backend.api:app --host 0.0.0.0 --port 8700 --reload
"""

from __future__ import annotations

import io
import os
import sys
import math
import base64
import traceback
from pathlib import Path
from threading import Lock
from typing import Dict, List, Literal, Optional
from uuid import uuid4

import json as _json
import numpy as np
import logging
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from backend.pdf_export import export_report_pdf, printable_report_html
from pydantic import BaseModel


# ---------------------------------------------------------------------------
# Custom JSON encoder that handles ALL numpy types transparently.
# This avoids the problem of FastAPI's jsonable_encoder choking on numpy
# scalars (bool_, float64, int64, ndarray, etc.) anywhere in a response dict.
# ---------------------------------------------------------------------------

class _NumpyEncoder(_json.JSONEncoder):
    """JSON encoder that converts numpy types to native Python types."""

    def default(self, obj):
        if isinstance(obj, np.bool_):
            return bool(obj)
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        if isinstance(obj, (np.complex_, np.complexfloating)):
            return {"real": float(obj.real), "imag": float(obj.imag)}
        return super().default(obj)


from starlette.responses import Response as _StarletteResponse


class NumpyJSONResponse(_StarletteResponse):
    """A response class that serializes dicts with full numpy support."""
    media_type = "application/json"

    def __init__(self, content: dict, status_code: int = 200, **kwargs):
        body = _json.dumps(content, cls=_NumpyEncoder, ensure_ascii=False)
        super().__init__(content=body, status_code=status_code, **kwargs)

logger = logging.getLogger("catphan_api")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)

# Aggiungi root progetto al path per import shared/catphan600/catphan700
PROJECT_ROOT = str(Path(__file__).parent.parent)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from shared.dicom_loader import DicomSlice, load_dicom_series, get_series_stats, discover_series, load_dicom_series_by_files
from shared.phantom_detection import detect_phantom_model
from shared.assignment_logic import assign_by_offsets

# ==============================================================================
# APP
# ==============================================================================

app = FastAPI(
    title="Catphan QC Analyzer API",
    version="2.0.3",
    description="Backend REST per analisi interattiva Catphan 600/700",
)

# Robust CORS: custom middleware that adds headers to ALL responses
# (including error responses where Starlette's CORSMiddleware may fail)
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response


class ForceCORSMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # Handle preflight OPTIONS requests
        if request.method == "OPTIONS":
            response = Response(status_code=200)
        else:
            try:
                response = await call_next(request)
            except Exception:
                response = Response(status_code=500)

        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "*"
        response.headers["Access-Control-Expose-Headers"] = "*"
        return response


app.add_middleware(ForceCORSMiddleware)

# Keep the standard middleware too (handles preflight properly for most cases)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

# ==============================================================================
# STATE (in-memory per sessione singola)
# ==============================================================================

from dataclasses import dataclass, asdict as _dc_asdict


@dataclass
class ThicknessEntry:
    """Singola misura di spessore da serie assiale aggiuntiva."""
    index: int
    nominal_mm: float
    measured_mm: float
    ramp1_mm: float
    ramp2_mm: float
    delta_mm: float
    tolerance_mm: float
    passed: bool
    series_description: str
    acquisition_datetime: str
    spacing_r1: float = 1.0
    spacing_r2: float = 0.25


def _thickness_tolerance(nom_mm: float) -> float:
    """Tolleranza adattiva spessore (AAPM TG-66): ≤5→±1, ≤10→±1.5, >10→±2."""
    if nom_mm <= 5.0:
        return 1.0
    elif nom_mm <= 10.0:
        return 1.5
    else:
        return 2.0


class AppState:
    def __init__(self):
        self.reset()

    def reset(self):
        self.slices: List[DicomSlice] = []
        self.input_dir: str = ""
        self.phantom_model: str = ""
        self.assigned_slices: Dict[str, DicomSlice] = {}
        self.assigned_indices: Dict[str, int] = {}
        self.pipeline = None
        self.results: Dict[str, object] = {}
        self.meta_info: dict = {}
        # Multi-thickness buffer
        self.thickness_buffer: List[ThicknessEntry] = []
        self.additional_series_slices: List[DicomSlice] = []

state = AppState()

# Cache globale per le serie scoperte (NON viene resettata da state.reset())
_series_file_cache: Dict[str, List[str]] = {}


# ==============================================================================
# PYDANTIC MODELS
# ==============================================================================

class LoadRequest(BaseModel):
    input_dir: str
    phantom_model: Optional[str] = None  # None = auto-detect
    series_uid: Optional[str] = None  # None = carica tutto, altrimenti filtra per UID

class AssignRequest(BaseModel):
    reference_idx: int = 0
    phantom_model: Optional[str] = None

class ManualAssignRequest(BaseModel):
    assignments: Dict[str, int]  # {module_name: slice_index}

class AnalyzeRequest(BaseModel):
    module: str
    kwargs: Optional[dict] = None
    slice_key: Optional[str] = None

class MetaInfoRequest(BaseModel):
    data_controllo: str = ""
    tipo_controllo: str = "Costanza"
    presidio: str = ""
    sala: str = ""
    operatori: str = ""
    note: str = ""

class WlWwParams(BaseModel):
    wl: float = 40.0
    ww: float = 400.0


class LoadAdditionalRequest(BaseModel):
    input_dir: str


class AnalyzeAdditionalThicknessRequest(BaseModel):
    nominal_thickness_mm: float
    spacing_r1_mm: float = 1.0
    spacing_r2_mm: float = 0.25
    ramp1_rect: Optional[List] = None
    ramp2_rect: Optional[List] = None


# ==============================================================================
# UTILITY
# ==============================================================================

def _slice_to_base64(
    arr: np.ndarray,
    wl: float | None = None,
    ww: float | None = None,
    size: int = 0
) -> str:

    from PIL import Image

    arr = arr.astype(np.float32)

    # ==========================================
    # AUTO WINDOWING ROBUSTO
    # ==========================================

    if wl is None or ww is None or ww <= 1:

        finite = arr[np.isfinite(arr)]

        if finite.size == 0:
            finite = arr.flatten()

        p2 = np.percentile(finite, 2)
        p98 = np.percentile(finite, 98)

        if abs(p98 - p2) < 1:
            p2 = np.min(finite)
            p98 = np.max(finite)

        wl = (p98 + p2) / 2.0
        ww = (p98 - p2)

    # ==========================================
    # WINDOWING
    # ==========================================

    lo = wl - ww / 2.0
    hi = wl + ww / 2.0

    den = max(hi - lo, 1e-6)

    img = np.clip(
        (arr - lo) / den * 255.0,
        0,
        255
    ).astype(np.uint8)
    
    # ==========================================
    # CLAHE SOLO IN AUTO-WINDOWING
    # ==========================================

    if wl is None or ww is None:

        try:

            import cv2

            clahe = cv2.createCLAHE(
                clipLimit=1.2,
                tileGridSize=(8,8)
            )

            img = clahe.apply(img)

        except Exception:
            pass


    # ==========================================
    # PIL
    # ==========================================

    pil_img = Image.fromarray(img, mode="L")

    if size > 0 and size != img.shape[0]:

        pil_img = pil_img.resize(
            (size, size),
            Image.LANCZOS
        )

    buf = io.BytesIO()

    pil_img.save(
        buf,
        format="PNG",
        optimize=True
    )

    return base64.b64encode(
        buf.getvalue()
    ).decode("ascii")



def _slice_summary(sl: DicomSlice, idx: int) -> dict:
    """Riassunto compatto di una slice per il frontend."""
    return {
        "idx": idx,
        "filename": sl.filename,
        "z": round(sl.slice_location, 2),
        "thickness": round(sl.slice_thickness_mm, 2),
        "instance": sl.instance_number,
        "hu_min": float(np.min(sl.pixel_array)),
        "hu_max": float(np.max(sl.pixel_array)),
    }


def _normalize_kwargs(module: str, kwargs: dict) -> dict:
    """
    Normalizza i kwargs ricevuti dal frontend JSON per compatibilità
    con le funzioni Python di analisi.
    - Liste [row, col] → tuple (row, col)
    - psf_pins: [{rc: [r,c], type: "..."}] → [{rc: (r,c), type: "..."}]
    - ramp_rect / ramp1_rect / ramp2_rect: [[r0,c0],[r1,c1]] → [(r0,c0),(r1,c1)]
    - roi_positions: [{name, row, col, nominal_hu}] → positions param for analyze_ctp404
    """
    normalized = {}

    for key, val in kwargs.items():
        if key == "roi_positions" and isinstance(val, list):
            # Convert frontend ROI positions to the format expected by analyze_ctp404
            # analyze_ctp404 expects: positions=[{name, row, col, radius_px}, ...]
            positions = []
            for roi in val:
                if isinstance(roi, dict) and "row" in roi and "col" in roi:
                    positions.append({
                        "name": roi.get("name", "Unknown"),
                        "row": int(roi["row"]),
                        "col": int(roi["col"]),
                        "radius_px": int(roi.get("radius_px", 4)),
                    })
            if positions or not val:
                normalized["positions"] = positions

        elif key == "psf_pins" and isinstance(val, list):
            pins = []
            for pin in val:
                if isinstance(pin, dict) and "rc" in pin:
                    rc = pin["rc"]
                    pins.append({
                        "rc": tuple(rc) if isinstance(rc, list) else rc,
                        "type": pin.get("type", "bead_0.28"),
                    })
            normalized[key] = pins if pins else None

        elif key in ("ramp_rect", "ramp1_rect", "ramp2_rect") and isinstance(val, list):
            # Convert [[r0,c0],[r1,c1]] → [(r0,c0),(r1,c1)]
            pts = [tuple(p) if isinstance(p, list) else p for p in val]
            normalized[key] = pts if len(pts) >= 2 else None

        elif key == "center_override" and isinstance(val, list) and len(val) == 2:
            normalized[key] = tuple(val)

        elif key == "fine_ramp_offsets" and module == "ctp682":
            if not (isinstance(val, list) and len(val) == 2 and all(
                isinstance(offset, list) and len(offset) == 2
                and all(type(value) in (float, int) and abs(value) <= 8192 for value in offset)
                for offset in val
            )):
                raise HTTPException(422, "Servono due spostamenti di rampa, in pixel (riga, colonna).")
            normalized[key] = val

        elif key == "bead_ramps" and isinstance(val, dict):
            br = {}
            for k, v in val.items():
                if isinstance(v, list) and len(v) >= 2:
                    br[k] = [tuple(p) if isinstance(p, list) else p for p in v]
                else:
                    br[k] = v
            normalized[key] = br

        else:
            normalized[key] = val

    # Remove None values
    normalized = {k: v for k, v in normalized.items() if v is not None}

    return normalized


def _results_to_json(results_obj) -> dict:
    """Converte un dataclass di risultati in dict JSON-serializzabile."""
    import dataclasses
    if dataclasses.is_dataclass(results_obj):
        d = dataclasses.asdict(results_obj)
    elif isinstance(results_obj, dict):
        d = results_obj
    else:
        d = {"raw": str(results_obj)}

    def _convert(obj):
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        elif isinstance(obj, (np.bool_, bool)):
            return bool(obj)
        elif isinstance(obj, np.floating):
            return float(obj)
        elif isinstance(obj, np.integer):
            return int(obj)
        elif isinstance(obj, dict):
            return {k: _convert(v) for k, v in obj.items()}
        elif isinstance(obj, (list, tuple)):
            return [_convert(i) for i in obj]
        return obj

    return _convert(d)


# ==============================================================================
# ENDPOINTS
# ==============================================================================

@app.get("/health")
async def health():
    return {"status": "ok", "version": app.version}


class PickFolderRequest(BaseModel):
    purpose: Literal["input", "output"]
    initial_path: str = ""


_folder_dialog_lock = Lock()


@app.post("/pick-folder")
def pick_folder(req: PickFolderRequest, request: Request):
    if os.name != "nt":
        return {"supported": False, "path": None}
    loopback_hosts = {"127.0.0.1", "::1", "localhost"}
    if (request.url.hostname not in loopback_hosts or not request.client
            or request.client.host not in loopback_hosts
            or request.headers.get("origin") != f"{request.url.scheme}://{request.url.netloc}"):
        raise HTTPException(403, "Il selettore di Windows è disponibile dalla pagina locale di Catphan.")

    if not _folder_dialog_lock.acquire(blocking=False):
        raise HTTPException(409, "Il selettore di Windows è già aperto.")
    try:
        from backend.windows_folder_picker import pick_folder as windows_pick_folder

        title = "Seleziona cartella DICOM" if req.purpose == "input" else "Seleziona cartella output"
        return {"supported": True, "path": windows_pick_folder(title, req.initial_path)}
    except (OSError, ValueError):
        logger.exception("Impossibile aprire il selettore di Windows")
        raise HTTPException(503, "Impossibile aprire il selettore di Windows.")
    finally:
        _folder_dialog_lock.release()


@app.get("/browse-folder")
def browse_folder(path: str = Query("")):
    """
    Elenca le sotto-cartelle di un percorso.
    Se path è vuoto, ritorna le radici del filesystem (home, Desktop, etc.).
    Usato dal frontend in modalità browser per navigare il filesystem.
    """
    if not path:
        home = Path.home()
        shortcuts = [
            ("Home", home),
            ("Desktop", home / "Desktop"),
            ("Documenti", home / "Documents"),
            ("Download", home / "Downloads"),
        ]
        roots = [{"name": name, "path": str(folder)} for name, folder in shortcuts if folder.is_dir()]
        if os.name == "nt":
            # GetLogicalDrives also supports Python versions before os.listdrives.
            from ctypes import windll

            drive_mask = windll.kernel32.GetLogicalDrives()
            for index, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
                if drive_mask & (1 << index):
                    roots.append({"name": f"{letter}:", "path": f"{letter}:\\"})
        else:
            roots.append({"name": "/", "path": "/"})
        if sys.platform == "darwin":
            volumes = Path("/Volumes")
            if volumes.is_dir():
                roots.append({"name": "Volumes", "path": str(volumes)})
        return {"current": "", "parent": "", "folders": roots, "is_root": True}

    target = Path(path).absolute()
    folders = []
    try:
        for entry in sorted(target.iterdir()):
            if entry.is_dir() and not entry.name.startswith("."):
                folders.append({
                    "name": entry.name,
                    "path": str(entry),
                })
    except (FileNotFoundError, NotADirectoryError):
        raise HTTPException(400, f"Non è una directory: {path}")
    except PermissionError:
        raise HTTPException(403, f"Permesso negato: {path}")
    except (OSError, ValueError):
        raise HTTPException(400, f"Cartella non accessibile: {path}")

    parent = str(target.parent) if target.parent != target else ""

    return {
        "current": str(target),
        "parent": parent,
        "folders": folders,
        "is_root": False,
    }


@app.get("/resolve-folder")
async def resolve_folder(name: str = Query("")):
    """
    Cerca cartelle con un dato nome nelle posizioni comuni.
    Usato dal frontend quando il browser fornisce solo il nome della cartella
    (File System Access API) ma non il percorso assoluto.
    """
    from pathlib import Path as P

    if not name:
        return {"matches": []}

    # Cerca nelle posizioni più probabili
    search_roots = [
        P.home() / "Desktop",
        P.home() / "Documents",
        P.home() / "Downloads",
        P.home(),
    ]

    # Aggiungi /Volumes su macOS
    if sys.platform == "darwin":
        volumes = P("/Volumes")
        if volumes.is_dir():
            search_roots.append(volumes)

    matches = []
    for root in search_roots:
        if not root.is_dir():
            continue
        # Cerca a profondità 1 e 2
        candidate = root / name
        if candidate.is_dir():
            matches.append(str(candidate))
        try:
            for sub in root.iterdir():
                if sub.is_dir() and not sub.name.startswith("."):
                    candidate = sub / name
                    if candidate.is_dir() and str(candidate) not in matches:
                        matches.append(str(candidate))
        except PermissionError:
            continue

    return {"matches": matches}


@app.post("/scan-series")
async def scan_series(req: LoadRequest):
    """
    Scansiona una cartella e ritorna l'elenco delle serie DICOM trovate.
    L'utente può poi scegliere quale serie caricare con /load-dicom.
    Se c'è una sola serie, il frontend può procedere direttamente al load.
    """
    if not os.path.isdir(req.input_dir):
        raise HTTPException(400, f"Directory non valida: {req.input_dir}")

    try:
        logger.info("=== SCAN-SERIES === dir=%s", req.input_dir)
        series_list = discover_series(req.input_dir)
        logger.info("  discover_series returned %d series", len(series_list))

        if not series_list:
            raise HTTPException(400, "Nessun file DICOM CT trovato nella directory")

        # Ritorna info senza i percorsi file (pesanti)
        result = []
        for i, s in enumerate(series_list):
            logger.info("  [%d] uid=%s  desc='%s'  n=%d  thick=%.1f  files=%d",
                        i, s["series_uid"][:20], s["series_description"],
                        s["n_slices"], s["slice_thickness_mm"], len(s["files"]))
            result.append({
                "series_uid": s["series_uid"],
                "series_description": s["series_description"],
                "n_slices": s["n_slices"],
                "slice_thickness_mm": s["slice_thickness_mm"],
                "pixel_spacing_mm": s["pixel_spacing_mm"],
                "kvp": s["kvp"],
                "modality": s["modality"],
                "manufacturer": s["manufacturer"],
                "model": s["model"],
                "protocol": s["protocol"],
                "kernel": s["kernel"],
                "location_range": s["location_range"],
            })

        # Cache i file per serie in variabile GLOBALE (sopravvive al reset di state)
        # E SCRIVI SU DISCO un file JSON temporaneo per sicurezza
        global _series_file_cache
        _series_file_cache = {s["series_uid"]: s["files"] for s in series_list}

        # Scrivi il file cache su disco (nella cartella input)
        import tempfile
        cache_path = os.path.join(tempfile.gettempdir(), "catphan_series_cache.json")
        cache_data = {
            "input_dir": req.input_dir,
            "series": {s["series_uid"]: s["files"] for s in series_list},
        }
        with open(cache_path, "w", encoding="utf-8") as f:
            _json.dump(cache_data, f, ensure_ascii=False)
        logger.info("  Cached %d series → %s", len(_series_file_cache), cache_path)

        return {
            "success": True,
            "n_series": len(result),
            "series": result,
        }
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, str(e))


@app.post("/load-dicom")
async def load_dicom(req: LoadRequest):
    """
    Carica una serie DICOM da directory.
    Se series_uid è specificato, carica solo quella serie.
    Altrimenti carica tutti i DICOM dalla cartella.
    """
    if not os.path.isdir(req.input_dir):
        raise HTTPException(400, f"Directory non valida: {req.input_dir}")

    try:
        logger.info("=== LOAD-DICOM === dir=%s  series_uid=%s  phantom=%s",
                    req.input_dir, req.series_uid or "(none)", req.phantom_model or "auto")

        state.reset()
        state.input_dir = req.input_dir

        if req.series_uid:
            # Leggi la lista file dal file cache su disco
            import tempfile
            cache_path = os.path.join(tempfile.gettempdir(), "catphan_series_cache.json")
            files = None

            if os.path.isfile(cache_path):
                with open(cache_path, "r", encoding="utf-8") as f:
                    cache_data = _json.load(f)
                series_map = cache_data.get("series", {})
                files = series_map.get(req.series_uid)
                logger.info("  Cache file letto: %d serie, match=%s",
                            len(series_map), "YES" if files else "NO")
            else:
                logger.warning("  Cache file non trovato: %s", cache_path)

            if files:
                logger.info("  Loading %d files for selected series", len(files))
                state.slices = load_dicom_series_by_files(files)
                logger.info("  ✓ Loaded %d slices", len(state.slices))
            else:
                logger.error("  Series UID '%s' non trovata nel cache file!", req.series_uid[:40])
                # Fallback: carica tutto
                state.slices = load_dicom_series(req.input_dir)
                logger.info("  Fallback: loaded %d slices (all)", len(state.slices))
        else:
            # Nessun UID: carica tutto
            logger.info("  No series_uid — loading ALL from directory")
            state.slices = load_dicom_series(req.input_dir)
            logger.info("  Loaded %d slices (all)", len(state.slices))

        # Auto-detect o usa modello fornito
        if req.phantom_model:
            state.phantom_model = req.phantom_model
        else:
            state.phantom_model = detect_phantom_model(state.slices)

        stats = get_series_stats(state.slices)
        logger.info("  phantom_model=%s  n_slices=%d", state.phantom_model, len(state.slices))

        return NumpyJSONResponse({
            "success": True,
            "phantom_model": state.phantom_model,
            "n_slices": len(state.slices),
            "stats": stats,
            "slices": [_slice_summary(sl, i) for i, sl in enumerate(state.slices)],
        })
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, str(e))


@app.get("/slices")
async def get_slices():
    """Lista slice caricate."""
    if not state.slices:
        raise HTTPException(400, "Nessuna serie caricata")
    return {
        "n_slices": len(state.slices),
        "phantom_model": state.phantom_model,
        "slices": [_slice_summary(sl, i) for i, sl in enumerate(state.slices)],
    }


@app.get("/slice-image/{idx}")
async def get_slice_image(idx: int,
                          wl: float | None = Query(None),
                          ww: float | None = Query(None),
                          size: int = Query(0)):
    """Ritorna immagine PNG base64 di una slice con windowing."""
    if not state.slices or idx < 0 or idx >= len(state.slices):
        raise HTTPException(400, f"Indice slice non valido: {idx}")

    sl = state.slices[idx]
    b64 = _slice_to_base64(sl.pixel_array, wl, ww, size)
    return {"idx": idx, "image": b64, "wl": wl, "ww": ww}


@app.get("/slice-thumbnails")
async def get_thumbnails(wl: float | None = Query(None),
                         ww: float | None = Query(None),
                         size: int = Query(128)):
    """Ritorna tutte le thumbnail in un'unica risposta."""
    if not state.slices:
        raise HTTPException(400, "Nessuna serie caricata")

    thumbs = []
    for i, sl in enumerate(state.slices):
        b64 = _slice_to_base64(sl.pixel_array, wl, ww, size)
        thumbs.append({
            "idx": i,
            "image": b64,
            "z": round(sl.slice_location, 2),
        })
    return {"thumbnails": thumbs}


@app.post("/assign-slices")
async def assign_slices(req: AssignRequest):
    """Assegnazione automatica slice → moduli."""
    if not state.slices:
        raise HTTPException(400, "Nessuna serie caricata")

    model = req.phantom_model or state.phantom_model

    try:
        if "600" in model:
            from catphan600.pipeline600 import Pipeline600
            pipeline = Pipeline600(state.slices)
            pipeline.assign_slices_automatic(req.reference_idx)
            state.pipeline = pipeline
            state.assigned_slices = pipeline.assigned_slices
        else:
            from catphan700.pipeline700 import Pipeline700
            pipeline = Pipeline700(state.slices)
            pipeline.assign_slices_automatic(req.reference_idx)
            state.pipeline = pipeline
            state.assigned_slices = pipeline.assigned_slices

        # Mappa modulo → indice slice
        state.assigned_indices = {}
        for module, sl in state.assigned_slices.items():
            for i, s in enumerate(state.slices):
                if s is sl:
                    state.assigned_indices[module] = i
                    break

        logger.info("Assigned slices: %s", state.assigned_indices)
        return {
            "success": True,
            "phantom_model": model,
            "assignments": state.assigned_indices,
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, str(e))


@app.post("/assign-slices-manual")
async def assign_slices_manual(req: ManualAssignRequest):
    """Assegnazione manuale slice → moduli."""
    if not state.slices:
        raise HTTPException(400, "Nessuna serie caricata")

    try:
        model = state.phantom_model
        if "600" in model:
            from catphan600.pipeline600 import Pipeline600
            pipeline = Pipeline600(state.slices)
            pipeline.assign_slices_manual(req.assignments)
            state.pipeline = pipeline
        else:
            from catphan700.pipeline700 import Pipeline700
            pipeline = Pipeline700(state.slices)
            pipeline.assign_slices_manual(req.assignments)
            state.pipeline = pipeline

        state.assigned_slices = state.pipeline.assigned_slices
        state.assigned_indices = req.assignments

        return {
            "success": True,
            "assignments": state.assigned_indices,
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, str(e))


@app.post("/analyze")
async def analyze_module(req: AnalyzeRequest):
    """Esegue l'analisi di un singolo modulo."""
    if not state.assigned_slices:
        raise HTTPException(400, "Nessuna slice assegnata")

    module = req.module.lower()
    if module not in state.assigned_slices:
        raise HTTPException(400, f"Modulo '{module}' non assegnato")

    kwargs = req.kwargs or {}
    sl = state.assigned_slices[module]
    if req.slice_key is not None and req.slice_key != _analysis_slice_key(sl):
        raise HTTPException(409, "La sezione DICOM attiva è cambiata. Ricarica la serie in questa scheda.")

    # Normalizza kwargs dal frontend (liste → tuple dove necessario)
    kwargs = _normalize_kwargs(module, kwargs)
    logger.info("Analyze %s (model=%s) kwargs=%s", module, state.phantom_model, list(kwargs.keys()) if kwargs else "none")

    try:
        result = _run_module_analysis(module, sl, state.phantom_model, kwargs)

        if result is None:
            raise HTTPException(400, f"Modulo '{module}' non supportato per {state.phantom_model}")

        state.results[module] = result

        # Genera anche l'immagine con overlay
        overlay_b64 = _generate_overlay_image(module, sl, result)

        return NumpyJSONResponse({
            "success": True,
            "module": module,
            "results": _results_to_json(result),
            "overlay_image": overlay_b64,
            "slice_info": {
                "filename": getattr(sl, "filename", ""),
                "z": getattr(sl, "slice_location", 0),
                "is_hu": getattr(sl, "is_hu", False),
            },
        })
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"Errore analisi {module}: {e}")


def _analysis_slice_key(sl):
    return f"{state.input_dir}|{sl.series_instance_uid}|{sl.filename}"


def _run_module_analysis(module: str, sl, model: str, kwargs: dict):
    """Core analysis logic shared by /analyze and /analyze-all."""
    result = None

    # ── Per ctp682/ctp404: combina ramp1_rect + ramp2_rect in bead_ramps ──
    if module in ("ctp682", "ctp404"):
        if "ramp1_rect" in kwargs or "ramp2_rect" in kwargs:
            r1 = kwargs.pop("ramp1_rect", None)
            r2 = kwargs.pop("ramp2_rect", None)
            sp1 = kwargs.pop("spacing_z_r1_mm", 1.0)
            sp2 = kwargs.pop("spacing_z_r2_mm", 0.25 if module == "ctp682" else 1.0)
            threshold = kwargs.pop("bead_threshold", 0.5)
            if r1 or r2:
                kwargs["bead_ramps"] = {
                    "rect1": r1 if module == "ctp682" else r1 or r2,
                    "rect2": r2 if module == "ctp682" else r2 or r1,
                    "spacing_r1_mm": sp1,
                    "spacing_r2_mm": sp2,
                    "threshold": threshold,
                }

    # ── Catphan 600 ──────────────────────────────────────────────────
    if "600" in model:
        if module == "ctp404":
            from catphan600.modules.ctp404 import analyze_ctp404
            result = analyze_ctp404(sl, **kwargs)
        elif module == "ctp591":
            from catphan600.modules.ctp591 import analyze_ctp591
            result = analyze_ctp591(sl, **kwargs)
        elif module == "ctp528":
            from catphan600.modules.ctp528 import analyze_ctp528
            result = analyze_ctp528(sl, **kwargs)
        elif module == "ctp515":
            from catphan600.modules.ctp515 import analyze_ctp515
            result = analyze_ctp515(sl, **kwargs)
        elif module == "ctp486":
            from catphan600.modules.ctp486 import analyze_ctp486
            result = analyze_ctp486(sl, **kwargs)

    # ── Catphan 700 ──────────────────────────────────────────────────
    else:
        if module == "ctp682":
            from catphan700.modules.ctp682 import analyze_ctp682, HU_PROFILES

            profile = kwargs.get("hu_profile", "autoqa")
            if not isinstance(profile, str) or profile not in HU_PROFILES:
                raise HTTPException(422, "Profilo HU CTP682 non valido")
            result = analyze_ctp682(sl, **kwargs)
        elif module == "ctp714":
            from catphan700.modules.ctp714 import analyze_ctp714
            result = analyze_ctp714(sl, **kwargs)
        elif module == "ctp515":
            from catphan600.modules.ctp515 import analyze_ctp515
            result = analyze_ctp515(sl, **kwargs)
        elif module == "ctp712":
            from catphan700.modules.ctp712 import analyze_ctp712
            result = analyze_ctp712(sl, **kwargs)

    return result


@app.post("/analyze-all")
async def analyze_all():
    """Esegue l'analisi di tutti i moduli assegnati."""
    if not state.assigned_slices:
        raise HTTPException(400, "Nessuna slice assegnata")

    results = {}
    errors = {}

    for module in state.assigned_slices:
        try:
            # Call the analysis logic directly instead of the endpoint
            # (the endpoint returns NumpyJSONResponse which can't be nested)
            sl = state.assigned_slices[module]
            kwargs = _normalize_kwargs(module, {})
            result = _run_module_analysis(module, sl, state.phantom_model, kwargs)
            if result is None:
                errors[module] = f"Modulo '{module}' non supportato"
                continue
            state.results[module] = result
            overlay_b64 = _generate_overlay_image(module, sl, result)
            results[module] = {
                "success": True,
                "module": module,
                "results": _results_to_json(result),
                "overlay_image": overlay_b64,
                "slice_info": {
                    "filename": getattr(sl, "filename", ""),
                    "z": getattr(sl, "slice_location", 0),
                    "is_hu": getattr(sl, "is_hu", False),
                },
            }
        except Exception as e:
            errors[module] = str(e)

    return NumpyJSONResponse({
        "success": len(errors) == 0,
        "results": results,
        "errors": errors,
    })


@app.post("/meta-info")
async def set_meta_info(req: MetaInfoRequest):
    """Salva le informazioni QC."""
    state.meta_info = req.model_dump()
    return {"success": True}


@app.get("/module-config/{phantom_model}")
async def get_module_config(phantom_model: str):
    """Ritorna la configurazione moduli per il phantom specificato."""

    if "600" in phantom_model:
        config_path = Path(PROJECT_ROOT) / "catphan600" / "config" / "offsets_600.json"
    else:
        config_path = Path(PROJECT_ROOT) / "catphan700" / "config" / "offsets_700.json"

    if not config_path.exists():
        raise HTTPException(404, f"Config non trovata: {config_path}")

    with open(config_path, "r", encoding="utf-8") as f:
        config = _json.load(f)

    return config


@app.get("/preview-roi/{module}")
async def preview_roi(module: str,
                      wl: float | None = Query(None),
                      ww: float | None = Query(None)):
    """
    Genera un'immagine preview con le ROI attese disegnate PRIMA dell'analisi.
    Utile per uniformità e low contrast dove l'utente deve vedere dove cadranno le ROI.
    """
    if module not in state.assigned_slices:
        raise HTTPException(400, f"Modulo '{module}' non assegnato")

    sl = state.assigned_slices[module]
    arr = sl.pixel_array.astype(float)
    ps = sl.pixel_spacing_mm

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.patheffects as pe

    # Create figure with exact pixel dimensions matching the DICOM array
    h, w = arr.shape
    dpi = 100
    fig, ax = plt.subplots(1, 1, figsize=(w/dpi, h/dpi), dpi=dpi,
                           facecolor="#0f172a")
    ax.set_facecolor("#0f172a")
    # ==========================================
    # AUTO WINDOWING ROBUSTO
    # ==========================================

    if wl is None or ww is None or ww <= 1:

        finite = arr[np.isfinite(arr)]

        if finite.size == 0:
            finite = arr.flatten()

        # ==========================================
        # ROBUST PERCENTILE WINDOWING
        # ==========================================

        p2 = np.percentile(finite, 2)
        p98 = np.percentile(finite, 98)

        # fallback sicurezza
        if abs(p98 - p2) < 1:

            p2 = np.min(finite)
            p98 = np.max(finite)

        wl = (p98 + p2) / 2.0
        ww = (p98 - p2)

    vmin = wl - ww / 2.0
    vmax = wl + ww / 2.0    

    ax.imshow(
        arr,
        cmap="gray",
        vmin=vmin,
        vmax=vmax,
        interpolation="nearest",
        extent=[0, w, h, 0],
        origin="upper"
    )

    ax.set_xlim(0, w)
    ax.set_ylim(h, 0)
    ax.axis("off")

    ax.set_position([0, 0, 1, 1])

    stroke = [
        pe.withStroke(
            linewidth=3,
            foreground="black"
        )
    ]

    try:
        from shared.phantom_geometry import find_phantom_center, find_phantom_center_large

        if module in ("ctp712", "ctp486"):
            # Uniformità: mostra 5 ROI previste
            center = find_phantom_center_large(arr, ps, phantom_radius_mm=100.0)
            cr, cc = center
            roi_r_mm = 10.0
            dist_mm = 80.0
            rpx = max(3, int(roi_r_mm / ps))
            dpx = max(5, int(dist_mm / ps))

            rois = {
                "Centro": (cr, cc, "#60a5fa"),
                "Top": (cr - dpx, cc, "#34d399"),
                "Bottom": (cr + dpx, cc, "#f87171"),
                "Right": (cr, cc + dpx, "#fbbf24"),
                "Left": (cr, cc - dpx, "#a78bfa"),
            }

            # Phantom outline
            r_ph = 100.0 / ps
            ax.add_patch(plt.Circle((cc, cr), r_ph, color="cyan",
                                    fill=False, lw=1, ls="--", alpha=0.3))
            ax.plot(cc, cr, "+", color="#22d3ee", markersize=14, markeredgewidth=2.5)

            for name, (r, c, color) in rois.items():
                circle = plt.Circle((c, r), rpx, color=color, fill=False, linewidth=2)
                ax.add_patch(circle)
                ax.text(c, r - rpx - 3, name, color=color, fontsize=7,
                        ha="center", va="bottom", fontweight="bold",
                        path_effects=stroke)

        elif module == "ctp515":
            # Low contrast: mostra posizioni target attese
            center = find_phantom_center(arr, ps)
            cr, cc = center
            ax.plot(cc, cr, "+", color="#22d3ee", markersize=14, markeredgewidth=2.5)

            # Disegna i target supra-slice a 1% (i più grandi/visibili)
            import math
            targets_1pct = [
                (300.0, 40.0, 2.0), (330.0, 40.0, 3.0), (0.0, 40.0, 4.0),
                (30.0, 40.0, 5.0), (60.0, 40.0, 6.0), (90.0, 40.0, 7.0),
                (120.0, 40.0, 8.0), (150.0, 40.0, 9.0), (180.0, 45.0, 15.0),
            ]
            for ang_deg, dist_mm, diam_mm in targets_1pct:
                ang = math.radians(ang_deg)
                d = dist_mm / ps
                r = int(cr - d * math.sin(ang))
                c = int(cc + d * math.cos(ang))
                rpx = max(2, int((diam_mm / 2.0) / ps))
                circle = plt.Circle((c, r), rpx, color="#22c55e",
                                    fill=False, linewidth=1.5, alpha=0.7)
                ax.add_patch(circle)

            # BG ring
            bg_inner = 62.0 / ps
            bg_outer = 72.0 / ps
            ax.add_patch(plt.Circle((cc, cr), (bg_inner + bg_outer) / 2,
                                    color="#fb923c", fill=False, linewidth=1.5,
                                    linestyle="--", alpha=0.6))

        elif module in ("ctp682", "ctp404"):
            # Sensitometria: mostra posizioni inserti attese
            center = find_phantom_center(arr, ps)
            cr, cc = center
            ax.plot(cc, cr, "+", color="#22d3ee", markersize=14, markeredgewidth=2.5)

            # Phantom outline
            r_ph = 75.0 / ps
            ax.add_patch(plt.Circle((cc, cr), r_ph, color="cyan",
                                    fill=False, lw=1, ls="--", alpha=0.3))

            # Import insert positions and use the module's get_roi_positions
            # which applies PHANTOM_ROTATION_DEG correctly
            import math
            if "600" in state.phantom_model:
                from catphan600.modules.ctp404 import INSERT_POSITIONS, ROI_RADIUS_MM, PHANTOM_ROTATION_DEG
            else:
                from catphan700.modules.ctp682 import INSERT_POSITIONS, PHANTOM_ROTATION_DEG
                ROI_RADIUS_MM = 3.5

            # Apply phantom rotation to nominal angles
            rot_deg = PHANTOM_ROTATION_DEG

            # Visual ROI radius: use a larger radius for visibility (5mm instead of 3.5mm)
            rpx = max(5, int(5.0 / ps))

            for name, ang_deg, dist_mm in INSERT_POSITIONS:
                # Apply phantom rotation
                ang = math.radians(ang_deg + rot_deg)
                d = dist_mm / ps
                r = int(cr - d * math.sin(ang))
                c = int(cc + d * math.cos(ang))
                circle = plt.Circle((c, r), rpx, color="#60a5fa",
                                    fill=False, linewidth=2)
                ax.add_patch(circle)
                ax.text(c, r - rpx - 3, name, color="#60a5fa", fontsize=6,
                        ha="center", va="bottom", fontweight="bold",
                        path_effects=stroke)

    except Exception as e:
        logger.warning("Preview ROI error: %s", e)

    plt.tight_layout(pad=0)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor="#0f172a",
                pad_inches=0)
    plt.close(fig)
    buf.seek(0)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return {"image": b64, "module": module}


@app.get("/roi-positions/{module}")
async def get_roi_positions(module: str, hu_profile: Literal["autoqa", "manual"] = "autoqa"):
    """
    Ritorna le posizioni ROI calcolate per un modulo come dati strutturati.
    Il frontend le disegna interattivamente (non baked in un'immagine).
    Rotation is applied from calibration constants so ROIs land on inserts.
    """
    if module not in state.assigned_slices:
        raise HTTPException(400, f"Modulo '{module}' non assegnato")

    sl = state.assigned_slices[module]
    arr = sl.pixel_array
    ps = sl.pixel_spacing_mm
    model = state.phantom_model

    try:
        from shared.phantom_geometry import find_phantom_center, find_phantom_center_large
        import math

        result = {
            "module": module,
            "image_shape": [int(arr.shape[0]), int(arr.shape[1])],
            "pixel_spacing_mm": float(ps),
            "center_rc": [0, 0],
            "phantom_radius_px": 0,
            "rois": [],
            "nominal_rotation_deg": 0.0,
        }

        if module in ("ctp682", "ctp404"):
            is_700 = "600" not in model
            if not is_700:
                from catphan600.modules.ctp404 import (
                    INSERT_POSITIONS, ROI_RADIUS_MM, PHANTOM_ROTATION_DEG,
                    HU_NOMINAL, HU_TOLERANCE_PER_MAT, HU_TOLERANCE,
                    find_phantom_center as find_module_center
                )
            else:
                from catphan700.modules.ctp682 import (
                    ROI_RADIUS_MM, PSF_ROI_HALF_MM, HU_PROFILES, delta_to_hu_range,
                    locate_ctp682_rois,
                    find_phantom_center as find_module_center,
                )

            # Use the MODULE's own center detection (tuned for the correct radius)
            # CTP404 uses 75mm radius, CTP682 uses 75.25mm — NOT the 100mm outer housing
            cr, cc = find_module_center(arr, ps)

            result["center_rc"] = [int(cr), int(cc)]
            result["phantom_radius_px"] = int(75.0 / ps)

            meas_rpx = max(3, int(ROI_RADIUS_MM / ps))
            vis_rpx = max(5, int(5.0 / ps))

            if is_700:
                references = HU_PROFILES[hu_profile]
                result["hu_profile"] = hu_profile
                layout = locate_ctp682_rois(arr, (cr, cc), ps, sl.is_hu)
                detected = layout["inserts"]
                result["slice_key"] = _analysis_slice_key(sl)
                result["fine_ramps"] = layout["fine_ramps"]
                result["psf_suggestions"] = layout["pins"]
                result["psf_half_px"] = max(8, int(PSF_ROI_HALF_MM / ps))
                result["is_hu"] = sl.is_hu
                if layout["water"]:
                    detected = [*detected, layout["water"]]
            else:
                references = HU_NOMINAL
                detected = _detect_all_inserts_by_hu(
                    arr, cr, cc, ps, meas_rpx, INSERT_POSITIONS, HU_NOMINAL)

            result["nominal_rotation_deg"] = 0.0

            for det in detected:
                nom_entry = references.get(det["name"], (0, -9999, 9999))
                nom_hu = nom_entry[0]
                hu_lo = nom_entry[1] if len(nom_entry) > 1 else nom_hu - 40
                hu_hi = nom_entry[2] if len(nom_entry) > 2 else nom_hu + 40
                tol = ((hu_hi - hu_lo) / 2 if is_700
                       else HU_TOLERANCE_PER_MAT.get(det["name"], HU_TOLERANCE))
                mean_hu = (_measure_roi_hu(arr, det["row"], det["col"], meas_rpx)
                           if is_700 else det["mean_hu"])
                passed = hu_lo <= mean_hu <= hu_hi if sl.is_hu or not is_700 else None
                roi = {
                    "name": det["name"],
                    "row": det["row"],
                    "col": det["col"],
                    "radius_px": vis_rpx,
                    "meas_radius_px": meas_rpx,
                    "angle_deg": det.get("angle_deg", 0.0),
                    "dist_mm": det.get("dist_mm", 0.0),
                    "mean_hu": round(mean_hu, 1),
                    "nominal_hu": float(nom_hu),
                    "hu_min": float(hu_lo),
                    "hu_max": float(hu_hi),
                    "tolerance": float(tol),
                    "passed": passed,
                }
                if is_700:
                    roi["delta_to_range_hu"] = delta_to_hu_range(mean_hu, hu_lo, hu_hi) if sl.is_hu else None
                if is_700 and det["name"] == "Water":
                    result["water_roi"] = roi
                else:
                    result["rois"].append(roi)

        elif module in ("ctp712", "ctp486"):
            center = find_phantom_center_large(arr, ps, phantom_radius_mm=100.0)
            cr, cc = center
            result["center_rc"] = [int(cr), int(cc)]
            result["phantom_radius_px"] = int(100.0 / ps)

            roi_r_mm = 10.0
            dist_mm = 80.0
            rpx = max(3, int(roi_r_mm / ps))
            dpx = max(5, int(dist_mm / ps))

            positions = [
                ("Centro", cr, cc),
                ("Top", cr - dpx, cc),
                ("Bottom", cr + dpx, cc),
                ("Right", cr, cc + dpx),
                ("Left", cr, cc - dpx),
            ]
            for name, r, c in positions:
                r, c = int(r), int(c)
                mean_hu = _measure_roi_hu(arr, r, c, rpx)
                result["rois"].append({
                    "name": name,
                    "row": r,
                    "col": c,
                    "radius_px": rpx,
                    "mean_hu": round(mean_hu, 1),
                    "passed": True,
                })

        elif module == "ctp515":
            # Use the SAME center function as analyze_ctp515 (_mass_center_ctp515)
            from catphan600.modules.ctp515 import _mass_center_ctp515
            cy_r, cx_c = _mass_center_ctp515(arr)
            cr, cc = int(round(cy_r)), int(round(cx_c))
            result["center_rc"] = [cr, cc]
            result["phantom_radius_px"] = int(75.0 / ps)
            # CTP515 ROIs are complex — return center only, analysis handles the rest

        return NumpyJSONResponse(result)

    except Exception as e:
        logger.warning("ROI positions error for %s: %s", module, e)
        traceback.print_exc()
        raise HTTPException(500, f"Errore calcolo ROI: {e}")


def _measure_roi_hu(arr: np.ndarray, row: int, col: int, radius_px: int) -> float:
    """Measure mean HU in a circular ROI centered at (row, col)."""
    h, w = arr.shape
    r0 = max(0, row - radius_px)
    r1 = min(h, row + radius_px + 1)
    c0 = max(0, col - radius_px)
    c1 = min(w, col + radius_px + 1)
    patch = arr[r0:r1, c0:c1]
    if patch.size == 0:
        return 0.0
    # Create circular mask
    yr = np.arange(r0, r1) - row
    xr = np.arange(c0, c1) - col
    yy, xx = np.meshgrid(yr, xr, indexing="ij")
    mask = (yy**2 + xx**2) <= radius_px**2
    if mask.sum() == 0:
        return float(np.mean(patch))
    return float(np.mean(patch[mask]))


def _detect_all_inserts_by_hu(arr: np.ndarray, cr: int, cc: int, ps: float,
                              meas_rpx: int, insert_positions: list,
                              hu_nominal: dict) -> list:
    """
    Detect sensitometry inserts using the pylinac approach:

    1. Find phantom roll (rotation) by locating Air (-1000 HU) and Teflon (+1000 HU)
       — the two most distinctive inserts that are unmistakable
    2. Compute rotation offset from their known angular positions
    3. Place all ROIs at fixed angles + detected rotation, at the correct distance

    The CTP404 inserts are at 58.7mm from center (pylinac reference),
    evenly spaced at 60° intervals (with gaps for background ROIs).

    This is a RIGID system: once the rotation is known, all positions are fixed.
    Each ROI then measures HU and the material is confirmed by the measurement.
    """
    h, w = arr.shape

    # Only works with HU scale
    if np.std(arr) < 5:
        return []

    # Get the insert distance from INSERT_POSITIONS (use average)
    if insert_positions:
        dist_mm = sum(d for _, _, d in insert_positions) / len(insert_positions)
    else:
        dist_mm = 58.7  # pylinac default

    d_px = dist_mm / ps

    # Step 1: Find Air (min HU) and Teflon (max HU) on the insert circle
    # Scan at 0.5° intervals for precision
    n_samples = 720
    best_min_hu = float('inf')
    best_max_hu = float('-inf')
    air_angle = 0.0
    teflon_angle = 0.0

    for i in range(n_samples):
        ang_deg = i * (360.0 / n_samples)
        ang = math.radians(ang_deg)
        r = int(cr - d_px * math.sin(ang))
        c = int(cc + d_px * math.cos(ang))
        if r < meas_rpx or r >= h - meas_rpx or c < meas_rpx or c >= w - meas_rpx:
            continue
        hu = _measure_roi_hu(arr, r, c, meas_rpx)
        if hu < best_min_hu:
            best_min_hu = hu
            air_angle = ang_deg
        if hu > best_max_hu:
            best_max_hu = hu
            teflon_angle = ang_deg

    # Verify we found real inserts (not just background noise)
    if best_min_hu > -300 or best_max_hu < 300:
        logger.warning("Could not find Air (%.0f) or Teflon (%.0f) on insert circle",
                       best_min_hu, best_max_hu)
        return []

    # Step 2: Compute rotation offset
    # Find the nominal angles of Air and Teflon in INSERT_POSITIONS
    air_nom_angle = None
    teflon_nom_angle = None
    for name, ang, _ in insert_positions:
        if name == "Air":
            air_nom_angle = ang
        elif name == "Teflon":
            teflon_nom_angle = ang

    if air_nom_angle is None or teflon_nom_angle is None:
        return []

    # Compute rotation from both anchors and average
    rot_from_air = air_angle - air_nom_angle
    rot_from_teflon = teflon_angle - teflon_nom_angle

    # Normalize to [-180, 180]
    while rot_from_air > 180: rot_from_air -= 360
    while rot_from_air < -180: rot_from_air += 360
    while rot_from_teflon > 180: rot_from_teflon -= 360
    while rot_from_teflon < -180: rot_from_teflon += 360

    # Average if they agree, otherwise trust Air (more distinctive)
    if abs(rot_from_air - rot_from_teflon) < 15:
        rotation = (rot_from_air + rot_from_teflon) / 2.0
    else:
        rotation = rot_from_air

    logger.info("Insert detection: Air at %.1f° (nom %.1f°), Teflon at %.1f° (nom %.1f°), "
                "rotation=%.1f°", air_angle, air_nom_angle, teflon_angle, teflon_nom_angle, rotation)

    # Step 3: Place all ROIs at fixed angles + rotation, MEASURE HU,
    # then ASSIGN material names by nearest-HU match.
    # This handles mirrored images and small rotation errors gracefully.
    roi_positions = []
    for name, ang_deg, d_mm in insert_positions:
        actual_ang = ang_deg + rotation
        ang = math.radians(actual_ang)
        d = d_mm / ps
        r = int(cr - d * math.sin(ang))
        c = int(cc + d * math.cos(ang))

        # Clamp to image bounds
        r = max(meas_rpx, min(h - meas_rpx - 1, r))
        c = max(meas_rpx, min(w - meas_rpx - 1, c))

        # Measure HU at this position
        hu = _measure_roi_hu(arr, r, c, meas_rpx)
        roi_positions.append({
            "row": r,
            "col": c,
            "mean_hu": hu,
            "angle_deg": actual_ang,
            "dist_mm": d_mm,
        })

    # Assign material names by nearest-HU matching (greedy, most distinctive first)
    materials = sorted(hu_nominal.keys(), key=lambda n: -abs(hu_nominal[n][0]))
    used_rois = set()
    results = []

    for mat_name in materials:
        nom_hu = hu_nominal[mat_name][0]
        best_idx = -1
        best_delta = float('inf')

        for i, pos in enumerate(roi_positions):
            if i in used_rois:
                continue
            delta = abs(pos["mean_hu"] - nom_hu)
            if delta < best_delta:
                best_delta = delta
                best_idx = i

        if best_idx >= 0:
            used_rois.add(best_idx)
            pos = roi_positions[best_idx]
            results.append({
                "name": mat_name,
                "row": pos["row"],
                "col": pos["col"],
                "mean_hu": pos["mean_hu"],
                "angle_deg": pos["angle_deg"],
                "dist_mm": pos["dist_mm"],
            })

    return results


def _detect_inserts_hough(arr: np.ndarray, cr: int, cc: int, ps: float,
                           meas_rpx: int, hu_nominal: dict) -> list:
    """
    Detect sensitometry inserts using Hough circle transform in the
    insert annulus, then assign material names by nearest-HU matching.

    This is the standard approach from the Catphan manual:
    1. Apply Canny edge detection in the annular region (35-70mm from center)
    2. Hough circle transform to find circular inserts (radius 4-14mm)
    3. Measure HU at each detected center
    4. Greedy assignment: match each detection to the nearest known material

    Returns list of dicts: [{name, row, col, mean_hu}, ...]
    """
    from skimage.feature import canny
    from skimage.transform import hough_circle, hough_circle_peaks

    h, w = arr.shape

    # Only works with HU scale
    if np.std(arr) < 5:
        return []

    # 1. Define annular region where inserts live (35-70mm from center)
    R_INNER_MM = 35.0
    R_OUTER_MM = 70.0
    r_min_px = R_INNER_MM / ps
    r_max_px = R_OUTER_MM / ps
    Y, X = np.ogrid[:h, :w]
    dist_map = np.sqrt((Y - cr)**2 + (X - cc)**2)
    ring_mask = (dist_map >= r_min_px) & (dist_map <= r_max_px)

    # 2. Edge detection in the annulus only
    arr_f = arr.astype(float)
    lo, hi = np.percentile(arr_f, 1), np.percentile(arr_f, 99)
    arr_norm = np.clip((arr_f - lo) / max(hi - lo, 1.0), 0.0, 1.0)
    arr_ring = np.where(ring_mask, arr_norm, 0.0)
    edges = canny(arr_ring, sigma=2.0, low_threshold=0.05, high_threshold=0.25)

    # 3. Hough circle: insert radii 4-14mm (covers all Catphan insert sizes)
    r_px_min = max(2, int(4.0 / ps))
    r_px_max = int(14.0 / ps)
    radii = np.arange(r_px_min, r_px_max + 1, 1)
    if len(radii) == 0:
        return []

    hough_res = hough_circle(edges, radii)
    min_dist = int(8.0 / ps)  # minimum distance between insert centers
    acc, cx_h, cy_h, rr_h = hough_circle_peaks(
        hough_res, radii,
        num_peaks=40,
        min_xdistance=min_dist,
        min_ydistance=min_dist,
    )

    if len(acc) == 0:
        return []

    # 4. Filter: only peaks in the annulus with accumulator >= 15% of max
    acc_thresh = float(acc.max()) * 0.15
    candidates = []
    for i in range(len(cx_h)):
        if acc[i] < acc_thresh:
            continue
        r_c = int(cy_h[i])
        c_c = int(cx_h[i])
        d = math.hypot(r_c - cr, c_c - cc)
        if not (r_min_px <= d <= r_max_px):
            continue
        # Measure HU at this position
        mean_hu = _measure_roi_hu(arr, r_c, c_c, meas_rpx)
        candidates.append({
            "row": r_c,
            "col": c_c,
            "mean_hu": mean_hu,
            "dist_mm": d * ps,
            "acc": float(acc[i]),
        })

    if len(candidates) < 4:
        return []

    # 5. Greedy nearest-HU assignment
    # Sort materials by distinctiveness (Air and Teflon are most distinctive)
    materials = list(hu_nominal.keys())

    # For each candidate, compute distance to all materials
    for cand in candidates:
        dists = sorted(abs(cand["mean_hu"] - hu_nominal[n][0]) for n in materials)
        cand["confidence"] = dists[1] - dists[0] if len(dists) > 1 else 0.0

    # Process most confident matches first
    candidates.sort(key=lambda c: -c["confidence"])

    used_mat = set()
    used_positions = []
    results = []

    for cand in candidates:
        # Skip if too close to an already-assigned position
        too_close = any(
            math.hypot(cand["row"] - r, cand["col"] - c) * ps < 8.0
            for r, c in used_positions
        )
        if too_close:
            continue

        # Find best matching material among remaining
        remaining = [n for n in materials if n not in used_mat]
        if not remaining:
            break

        best_delta, best_name = min(
            (abs(cand["mean_hu"] - hu_nominal[n][0]), n)
            for n in remaining
        )

        # Only accept if delta is reasonable (< 200 HU)
        if best_delta > 200.0:
            continue

        used_mat.add(best_name)
        used_positions.append((cand["row"], cand["col"]))
        results.append({
            "name": best_name,
            "row": cand["row"],
            "col": cand["col"],
            "mean_hu": cand["mean_hu"],
        })

        if len(results) >= len(materials):
            break

    return results


def _find_insert_on_circle(arr: np.ndarray, cr: int, cc: int,
                            dist_mm: float, ps: float,
                            radius_px: int, nominal_hu: float,
                            tolerance: float) -> tuple:
    """
    Scan the full insert circle to find a spot matching the nominal HU.
    Used as fallback when local refinement fails (large rotation error).

    Samples at 1° intervals on a circle of radius dist_mm from center,
    also checking ±3mm radial offsets for robustness.

    Returns (row, col) or (None, None) if not found.
    """
    d_px = dist_mm / ps
    best_r, best_c = None, None
    best_delta = tolerance * 2  # must beat this to be accepted

    for ang_deg in np.arange(0, 360, 1.0):
        ang = math.radians(ang_deg)
        for d_offset in [-3.0/ps, 0, 3.0/ps]:
            d = d_px + d_offset
            r = int(cr - d * math.sin(ang))
            c = int(cc + d * math.cos(ang))
            if r < radius_px or r >= arr.shape[0] - radius_px:
                continue
            if c < radius_px or c >= arr.shape[1] - radius_px:
                continue
            hu = _measure_roi_hu(arr, r, c, radius_px)
            delta = abs(hu - nominal_hu)
            if delta < best_delta:
                best_delta = delta
                best_r, best_c = r, c

    if best_r is not None and best_delta <= tolerance:
        return best_r, best_c
    return None, None


def _refine_insert_position(arr: np.ndarray, row: int, col: int,
                             radius_px: int, nominal_hu: float,
                             search_px: int = 8) -> tuple:
    """
    Refine an insert ROI position by searching for the spot with HU
    closest to the nominal value in a neighborhood around (row, col).

    Uses a two-pass approach:
    1. Coarse grid search with step = max(2, radius_px//2)
    2. Fine grid search with step = 1px around the best coarse result

    Returns (refined_row, refined_col).
    """
    h, w = arr.shape
    best_r, best_c = row, col
    best_delta = abs(_measure_roi_hu(arr, row, col, radius_px) - nominal_hu)

    # Coarse search
    step = max(2, radius_px // 2)
    for dr in range(-search_px, search_px + 1, step):
        for dc in range(-search_px, search_px + 1, step):
            r = max(radius_px, min(h - radius_px - 1, row + dr))
            c = max(radius_px, min(w - radius_px - 1, col + dc))
            hu = _measure_roi_hu(arr, r, c, radius_px)
            delta = abs(hu - nominal_hu)
            if delta < best_delta:
                best_delta = delta
                best_r, best_c = r, c

    # Fine search: ±step around best coarse result
    ref_r, ref_c = best_r, best_c
    for dr in range(-step, step + 1):
        for dc in range(-step, step + 1):
            r = max(radius_px, min(h - radius_px - 1, ref_r + dr))
            c = max(radius_px, min(w - radius_px - 1, ref_c + dc))
            hu = _measure_roi_hu(arr, r, c, radius_px)
            delta = abs(hu - nominal_hu)
            if delta < best_delta:
                best_delta = delta
                best_r, best_c = r, c

    return best_r, best_c


def _auto_detect_rotation(arr: np.ndarray, cr: int, cc: int, ps: float,
                           insert_positions: list, hu_nominal: dict) -> float:
    """
    Auto-detect phantom rotation by finding the Air and Teflon inserts.

    Strategy:
      1. Sample HU values at many angles on the insert circle (~50mm radius)
      2. Find the angle with the LOWEST HU (Air, ~-1000) and HIGHEST HU (Teflon, ~990)
      3. Compute the rotation offset needed to align nominal positions with actual

    Returns the rotation in degrees to apply to nominal angles.
    """
    # Get the insert distance (all inserts are at the same radius)
    dist_mm = insert_positions[0][2] if insert_positions else 50.0
    d_px = dist_mm / ps
    meas_rpx = max(3, int(3.5 / ps))

    # Sample HU at 0.5° intervals around the insert circle for better precision
    n_samples = 720
    angles_deg = np.linspace(0, 360, n_samples, endpoint=False)
    hu_values = np.zeros(n_samples)

    for i, ang_deg in enumerate(angles_deg):
        ang = math.radians(ang_deg)
        r = int(cr - d_px * math.sin(ang))
        c = int(cc + d_px * math.cos(ang))
        hu_values[i] = _measure_roi_hu(arr, r, c, meas_rpx)

    # Smooth to reduce noise but keep insert peaks sharp
    from scipy.ndimage import uniform_filter1d
    hu_smooth = uniform_filter1d(hu_values, size=3, mode='wrap')

    # Find Air (minimum HU) — should be well below -500 HU
    air_idx = int(np.argmin(hu_smooth))
    air_hu = hu_smooth[air_idx]
    air_angle_measured = angles_deg[air_idx]

    # Find Teflon (maximum HU) — should be well above 500 HU
    teflon_idx = int(np.argmax(hu_smooth))
    teflon_hu = hu_smooth[teflon_idx]
    teflon_angle_measured = angles_deg[teflon_idx]

    # Find the nominal angle of Air in INSERT_POSITIONS
    air_nominal_angle = None
    teflon_nominal_angle = None
    for name, ang_deg, _ in insert_positions:
        if name == "Air":
            air_nominal_angle = ang_deg
        if name == "Teflon":
            teflon_nominal_angle = ang_deg

    # Decide which anchor to use based on HU contrast
    # Air should be < -500, Teflon should be > 500
    use_air = (air_hu < -500 and air_nominal_angle is not None)
    use_teflon = (teflon_hu > 500 and teflon_nominal_angle is not None)

    if use_air and use_teflon:
        # Use both: average the two rotation estimates for better accuracy
        rot_from_air = air_angle_measured - air_nominal_angle
        rot_from_teflon = teflon_angle_measured - teflon_nominal_angle
        # Normalize both to [-180, 180]
        while rot_from_air > 180: rot_from_air -= 360
        while rot_from_air < -180: rot_from_air += 360
        while rot_from_teflon > 180: rot_from_teflon -= 360
        while rot_from_teflon < -180: rot_from_teflon += 360
        # Average (they should agree within a few degrees)
        if abs(rot_from_air - rot_from_teflon) < 20:
            rot_offset = (rot_from_air + rot_from_teflon) / 2.0
        else:
            # Disagreement — trust Air (more distinctive HU)
            rot_offset = rot_from_air
    elif use_air:
        rot_offset = air_angle_measured - air_nominal_angle
    elif use_teflon:
        rot_offset = teflon_angle_measured - teflon_nominal_angle
    else:
        logger.warning("Auto-rotation: no clear Air or Teflon found (air_hu=%.0f, teflon_hu=%.0f)",
                       air_hu, teflon_hu)
        return 0.0

    # Normalize to [-180, 180]
    while rot_offset > 180:
        rot_offset -= 360
    while rot_offset < -180:
        rot_offset += 360

    logger.info("Auto-rotation: Air at %.1f° (HU=%.0f, nominal %.1f°), "
                "Teflon at %.1f° (HU=%.0f, nominal %.1f°), offset=%.1f°",
                air_angle_measured, air_hu, air_nominal_angle or 0,
                teflon_angle_measured, teflon_hu, teflon_nominal_angle or 0,
                rot_offset)

    return round(rot_offset, 1)


@app.get("/dicom-meta")
async def get_dicom_meta():
    """Ritorna metadati DICOM della serie caricata."""
    if not state.slices:
        raise HTTPException(400, "Nessuna serie caricata")

    sl = state.slices[0]
    return {
        "manufacturer": sl.manufacturer,
        "model": sl.model_name,
        "institution": sl.institution_name,
        "station": sl.station_name,
        "protocol": sl.protocol_name,
        "kernel": sl.reconstruction_kernel,
        "kvp": sl.kvp,
        "ma": sl.ma,
        "pixel_spacing_mm": sl.pixel_spacing_mm,
        "slice_thickness_mm": sl.slice_thickness_mm,
        "study_date": sl.study_date,
        "series_description": sl.series_description,
        "patient_position": sl.patient_position,
        "n_slices": len(state.slices),
    }


# ==============================================================================
# REPORT HTML GENERATION
# ==============================================================================

class GenerateReportRequest(BaseModel):
    output_dir: Optional[str] = None
    excluded_modules: Optional[List[str]] = None
    max_visible_lp_cm: Optional[float] = None  # From frontend resolution registration
    hospital: Optional[str] = None  # "mauriziano" or "sanluigi"
    export_pdf: bool = False
    existing_html_path: Optional[str] = None


_latest_report_path: Optional[Path] = None
_latest_report_pdf: Optional[tuple[str, Path]] = None


@app.get("/report-pdf/{token}")
def download_report_pdf(token: str):
    exported = _latest_report_pdf
    if exported is None or token != exported[0] or not exported[1].is_file():
        raise HTTPException(404, "PDF non disponibile. Esporta di nuovo il report.")
    path = exported[1]
    return FileResponse(path, filename=path.name, media_type="application/pdf",
                        headers={"Cache-Control": "no-store"})


async def _report_response(html_path: Path, export_pdf: bool) -> dict:
    global _latest_report_pdf
    response = {
        "success": True,
        "html_path": str(html_path),
        "output_dir": str(html_path.parent),
    }
    if export_pdf:
        html = None
        try:
            html = html_path.read_text(encoding="utf-8")
            pdf_path = await run_in_threadpool(export_report_pdf, html, html_path)
            token = uuid4().hex
            _latest_report_pdf = (token, pdf_path)
            response["pdf_path"] = str(pdf_path)
            response["pdf_download"] = f"/report-pdf/{token}"
        except (OSError, RuntimeError) as error:
            logger.warning("Esportazione PDF non riuscita: %s", error)
            response["pdf_error"] = str(error)
            if html and "<head>" in html:
                response["print_html"] = printable_report_html(html)
    return response


@app.post("/generate-report")
async def generate_report(req: GenerateReportRequest):
    """
    Genera il report HTML completo usando la funzione Python esistente.
    Ritorna il path del file HTML generato.
    """
    global _latest_report_path
    if req.existing_html_path:
        if (not req.export_pdf or _latest_report_path is None
                or req.existing_html_path != str(_latest_report_path)):
            raise HTTPException(400, "Il report della serie principale non è disponibile in questa sessione.")
        return await _report_response(_latest_report_path, True)

    if not state.results:
        raise HTTPException(400, "Nessun risultato di analisi disponibile")
    if not state.assigned_slices:
        raise HTTPException(400, "Nessuna slice assegnata")

    output_dir = req.output_dir or state.meta_info.get("output_dir", "")
    if not output_dir:
        # Default: cartella output accanto all'input
        output_dir = str(Path(state.input_dir).parent / "catphan_report") if state.input_dir else "/tmp/catphan_report"

    excluded = set(req.excluded_modules or [])
    logger.info("Generating report → %s (excluded: %s)", output_dir, excluded or "none")

    try:
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        import catphan700_custom as _main

        model = state.phantom_model
        if "600" in model:
            from catphan600.modules.ctp404 import Ctp404Results
            from catphan600.modules.ctp591 import Ctp591Results
            from catphan600.modules.ctp528 import Ctp528Results
            from catphan600.modules.ctp486 import Ctp486Results
            from catphan600.modules.ctp515 import Ctp515Results

            r682 = state.results.get("ctp404", Ctp404Results())
            r714 = state.results.get("ctp528", Ctp528Results())
            r515 = state.results.get("ctp515", Ctp515Results())
            r712 = state.results.get("ctp486", Ctp486Results())
            r591 = state.results.get("ctp591", Ctp591Results())
            extra = {"r591": r591, "phantom_model": "catphan600"}
        else:
            from catphan700.modules.ctp682 import Ctp682Results
            from catphan700.modules.ctp714 import Ctp714Results
            from catphan600.modules.ctp515 import Ctp515Results
            from catphan700.modules.ctp712 import Ctp712Results

            r682 = state.results.get("ctp682", Ctp682Results())
            r714 = state.results.get("ctp714", Ctp714Results())
            r515 = state.results.get("ctp515", Ctp515Results())
            r712 = state.results.get("ctp712", Ctp712Results())
            extra = {}

        # Apply max_visible_lp_cm from frontend if provided
        if req.max_visible_lp_cm and req.max_visible_lp_cm > 0:
            r714.max_visible_lp_cm = req.max_visible_lp_cm

        # Pass hospital selection to meta_info for report
        _meta = dict(state.meta_info)
        if req.hospital:
            _meta["hospital"] = req.hospital

        # Save overlay images to disk for the HTML report 'Immagini Analizzate' section
        images = {}
        _prefix = "catphan600" if "600" in model else "catphan700"
        for mod_key, sl in state.assigned_slices.items():
            if mod_key in excluded:
                continue
            result = state.results.get(mod_key)
            if result is None:
                continue
            try:
                overlay_b64 = _generate_overlay_image(mod_key, sl, result)
                if overlay_b64:
                    img_filename = f"{_prefix}_{mod_key}_dicom.png"
                    img_path = os.path.join(output_dir, img_filename)
                    with open(img_path, "wb") as f:
                        f.write(base64.b64decode(overlay_b64))
                    images[mod_key] = img_path
            except Exception as e:
                logger.warning("Failed to save overlay for %s: %s", mod_key, e)

        # Generate PSF/MTF plot if PSF data is available
        _psf_img_path = ""
        _sens_key = "ctp404" if "600" in model else "ctp682"
        if r682.psf_pins_data and _sens_key in state.assigned_slices:
            try:
                _sens_mod = __import__(f"catphan{'600' if '600' in model else '700'}.modules.{_sens_key}", fromlist=["plot_psf_report"])
                if hasattr(_sens_mod, "plot_psf_report"):
                    _psf_sl = state.assigned_slices[_sens_key]
                    _psf_img_path = _sens_mod.plot_psf_report(
                        _psf_sl.pixel_array, r682.psf_pins_data,
                        _psf_sl.pixel_spacing_mm, output_dir,
                        freq=r682.psf_mtf_freq, mtf=r682.psf_mtf_values,
                        mtf50=r682.psf_mtf_50, mtf10=r682.psf_mtf_10,
                        per_type=getattr(r682, "psf_mtf_per_type", None),
                    )
            except Exception as e:
                logger.warning("Failed to generate PSF plot: %s", e)

        html_path = _main.generate_html_report(
            state.assigned_slices, r682, r714, r515, r712,
            images, state.input_dir or "", output_dir,
            meta_info=_meta,
            excluded_modules=excluded,
            psf_img_path=_psf_img_path,
            thickness_buffer=state.thickness_buffer or None,
            **extra,
        )

        _latest_report_path = Path(html_path).resolve()
        return await _report_response(_latest_report_path, req.export_pdf)
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"Errore generazione report: {e}")


# ==============================================================================
# DATABASE SAVE
# ==============================================================================

@app.post("/save-to-database")
async def save_to_database():
    """Salva i risultati nel database SQLite (usa il nuovo db_manager)."""
    # Redirect al nuovo endpoint /db/save
    return await db_save()


# ==============================================================================
# HU READOUT (pixel value at coordinates)
# ==============================================================================

@app.get("/pixel-value/{module}")
async def get_pixel_value(module: str,
                          row: int = Query(0),
                          col: int = Query(0)):
    """Ritorna il valore HU/pixel alle coordinate specificate."""
    if module not in state.assigned_slices:
        raise HTTPException(400, f"Modulo '{module}' non assegnato")

    sl = state.assigned_slices[module]
    arr = sl.pixel_array
    r = max(0, min(arr.shape[0] - 1, row))
    c = max(0, min(arr.shape[1] - 1, col))
    value = float(arr[r, c])

    return NumpyJSONResponse({
        "row": r,
        "col": c,
        "value": round(value, 1),
        "is_hu": bool(sl.is_hu),
    })


@app.get("/measure-roi/{module}")
async def measure_roi(module: str,
                      row: int = Query(0),
                      col: int = Query(0),
                      radius_px: int = Query(4),
                      material: Optional[str] = Query(None),
                      hu_profile: Literal["autoqa", "manual"] = "autoqa"):
    """Misura HU media in una ROI circolare centrata su (row, col)."""
    if module not in state.assigned_slices:
        raise HTTPException(400, f"Modulo '{module}' non assegnato")

    sl = state.assigned_slices[module]
    arr = sl.pixel_array
    r = max(0, min(arr.shape[0] - 1, row))
    c = max(0, min(arr.shape[1] - 1, col))
    rpx = max(1, min(50, radius_px))

    mean_hu = _measure_roi_hu(arr, r, c, rpx)

    result = {
        "row": r,
        "col": c,
        "radius_px": rpx,
        "mean_hu": round(mean_hu, 1),
        "is_hu": bool(sl.is_hu),
    }
    if module == "ctp682" and material:
        from catphan700.modules.ctp682 import HU_PROFILES, delta_to_hu_range

        reference = HU_PROFILES[hu_profile].get(material)
        if reference is not None:
            nom, lo, hi = reference
            delta = delta_to_hu_range(mean_hu, lo, hi) if sl.is_hu else None
            result.update(nominal_hu=nom, hu_min=lo, hu_max=hi,
                          delta_to_range_hu=delta, passed=delta == 0 if sl.is_hu else None)
    return NumpyJSONResponse(result)


@app.get("/measure-distance/{module}")
async def measure_distance(module: str,
                           r1: int = Query(0), c1: int = Query(0),
                           r2: int = Query(0), c2: int = Query(0)):
    """
    Misura la distanza in mm tra due punti nell'immagine.
    Usato per la verifica del pixel spacing (geometria CTP404).
    """
    if module not in state.assigned_slices:
        raise HTTPException(400, f"Modulo '{module}' non assegnato")

    sl = state.assigned_slices[module]
    ps = sl.pixel_spacing_mm

    # Distance in pixels
    dist_px = math.sqrt((r2 - r1)**2 + (c2 - c1)**2)
    # Distance in mm
    dist_mm = dist_px * ps

    return NumpyJSONResponse({
        "r1": r1, "c1": c1,
        "r2": r2, "c2": c2,
        "dist_px": round(dist_px, 2),
        "dist_mm": round(dist_mm, 2),
        "pixel_spacing_mm": float(ps),
    })


@app.post("/ramp-profile/{module}")
async def get_ramp_profile(module: str, body: dict):
    """
    Estrae il profilo verticale (MIP) da un rettangolo e identifica i picchi bead.
    Usato per aggiornare in tempo reale il profilo quando si trascinano i rettangoli R1/R2.

    Body: { rect: [[r0,c0],[r1,c1]], spacing_z_mm: float, threshold: float }
    Returns: { profile, peaks, bg, half_max, n_above, thickness_mm }
    """
    if module not in state.assigned_slices:
        raise HTTPException(400, f"Modulo '{module}' non assegnato")

    sl = state.assigned_slices[module]
    arr = sl.pixel_array
    ps = sl.pixel_spacing_mm

    rect = body.get("rect")
    spacing_z = float(body.get("spacing_z_mm", 1.0))
    threshold_pct = float(body.get("threshold", 0.5))

    if not rect or len(rect) < 2:
        raise HTTPException(400, "rect deve avere almeno 2 punti [[r0,c0],[r1,c1]]")

    if module == "ctp682":
        from catphan700.modules.ctp682 import measure_bead_ramp

        return NumpyJSONResponse(measure_bead_ramp(arr, rect, ps, spacing_z))

    (r0, c0), (r1, c1) = rect[0], rect[1]
    r_min, r_max = int(min(r0, r1)), int(max(r0, r1))
    c_min, c_max = int(min(c0, c1)), int(max(c0, c1))
    r_min = max(0, r_min); r_max = min(arr.shape[0] - 1, r_max)
    c_min = max(0, c_min); c_max = min(arr.shape[1] - 1, c_max)

    if r_max - r_min < 3 or c_max - c_min < 1:
        return NumpyJSONResponse({"profile": [], "peaks": [], "bg": 0,
                                   "half_max": 0, "n_above": 0, "thickness_mm": 0})

    patch = arr[r_min:r_max + 1, c_min:c_max + 1].astype(float)
    # MIP along horizontal axis
    profile_raw = np.max(patch, axis=1)

    from scipy.ndimage import uniform_filter1d
    smooth_px = max(1, int(spacing_z * 0.3 / ps))
    profile_sm = uniform_filter1d(profile_raw, size=smooth_px)

    n_pts = len(profile_sm)
    if n_pts < 4:
        return NumpyJSONResponse({"profile": profile_sm.tolist(), "peaks": [],
                                   "bg": 0, "half_max": 0, "n_above": 0, "thickness_mm": 0})

    baseline = float(np.median(profile_sm))
    peak_val = float(profile_sm.max())
    prof_net = np.clip(profile_sm - baseline, 0, None)
    peak_max = peak_val - baseline

    if peak_max < 5.0:
        return NumpyJSONResponse({"profile": profile_sm.tolist(), "peaks": [],
                                   "bg": baseline, "half_max": baseline + peak_max * threshold_pct,
                                   "n_above": 0, "thickness_mm": 0})

    from scipy.signal import find_peaks as _find_peaks
    peak_indices, _ = _find_peaks(prof_net, distance=2, height=0)

    # Count peaks above threshold
    n_above = 0
    all_peaks = peak_indices.tolist()
    for pi in peak_indices:
        if prof_net[pi] >= peak_max * threshold_pct:
            n_above += 1

    thickness_mm = n_above * spacing_z

    return NumpyJSONResponse({
        "profile": profile_sm.tolist(),
        "peaks": all_peaks,
        "bg": round(baseline, 2),
        "half_max": round(baseline + peak_max * threshold_pct, 2),
        "n_above": n_above,
        "thickness_mm": round(thickness_mm, 3),
    })


# ==============================================================================
# OVERLAY IMAGE GENERATION
# ==============================================================================

def _generate_overlay_image(module: str, sl: DicomSlice, result) -> str:
    """Genera immagine PNG con overlay ROI spaziali (cerchi geometrici precisi)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.patheffects as pe
    from matplotlib.patches import Circle, Rectangle, FancyBboxPatch

    arr = sl.pixel_array
    h, w = arr.shape
    dpi = 100
    fig, ax = plt.subplots(1, 1, figsize=(w/dpi, h/dpi), dpi=dpi,
                           facecolor="#0f172a")
    ax.set_facecolor("#0f172a")

    # Windowing adattivo per modulo
    if module in ("ctp712", "ctp486"):
        tissue = arr[arr > -500]
        wl = float(np.mean(tissue)) if tissue.size > 0 else 0
        ww = 80
    elif module == "ctp515":
        tissue = arr[arr > -500]
        wl = float(np.mean(tissue)) if tissue.size > 0 else 0
        ww = 80
    else:
        wl, ww = 40, 400

    # ==========================================
    # AUTO WINDOWING ROBUSTO
    # ==========================================

    if wl is None or ww is None or ww <= 1:

        finite = arr[np.isfinite(arr)]

        if finite.size == 0:
            finite = arr.flatten()

        p1 = np.percentile(finite, 1)
        p99 = np.percentile(finite, 99)

        # fallback sicurezza
        if abs(p99 - p1) < 1:
            p1 = np.min(finite)
            p99 = np.max(finite)

        wl = (p99 + p1) / 2.0
        ww = (p99 - p1)

    vmin = wl - ww / 2.0
    vmax = wl + ww / 2.0

    ax.imshow(
        arr,
        cmap="gray",
        vmin=vmin,
        vmax=vmax,
        interpolation="nearest",
        extent=[0, w, h, 0],
        origin="upper"
    )

    ax.set_xlim(0, w)
    ax.set_ylim(h, 0)
    ax.axis("off")
    ax.set_position([0, 0, 1, 1])

    stroke = [pe.withStroke(linewidth=1.5, foreground="black")]
    stroke_thin = [pe.withStroke(linewidth=1.0, foreground="black")]

    try:
        # ── Centro phantom ────────────────────────────────────────────────
        if hasattr(result, "phantom_center_rc") and result.phantom_center_rc != (0, 0):
            cr, cc = result.phantom_center_rc
            ax.plot(cc, cr, "+", color="#22d3ee", markersize=12, markeredgewidth=2,
                    path_effects=stroke_thin)

        # ── SENSITOMETRIA (CTP682/CTP404): cerchi geometrici precisi ──────
        if hasattr(result, "inserts") and result.inserts:
            for ins in result.inserts:
                if hasattr(ins, "center_rc"):
                    r, c = ins.center_rc
                    rpx = getattr(ins, "radius_px", 7)
                    passed = getattr(ins, "passed", None)
                    color = "#22c55e" if passed else "#ef4444" if passed is False else "#60a5fa"
                    # Cerchio ROI spaziale — linea sottile, nessun fill
                    circle = Circle((c, r), rpx, color=color, fill=False,
                                    linewidth=1.8, linestyle="-")
                    ax.add_patch(circle)
                    # Etichetta compatta: nome abbreviato + HU
                    name = getattr(ins, "name", "")
                    mean_val = getattr(ins, "mean_val", None)
                    short_name = name.split()[0] if name else ""
                    label = f"{short_name}\n{mean_val:.0f}" if mean_val is not None else short_name
                    ax.text(c, r - rpx - 4, label, color=color, fontsize=5.5,
                            ha="center", va="bottom", fontweight="bold",
                            path_effects=stroke_thin)

        # ── UNIFORMITÀ (CTP712/CTP486): 5 ROI circolari con label ─────────
        if hasattr(result, "roi_center") and result.roi_center:
            roi_colors = {
                "roi_center": "#f97316",
                "roi_top": "#22c55e",
                "roi_bottom": "#22c55e",
                "roi_right": "#22c55e",
                "roi_left": "#22c55e",
            }
            roi_labels = {
                "roi_center": "Centro",
                "roi_top": "Top",
                "roi_bottom": "Bottom",
                "roi_right": "Right",
                "roi_left": "Left",
            }
            for roi_name, color in roi_colors.items():
                roi = getattr(result, roi_name, None)
                if roi and hasattr(roi, "center_rc"):
                    r, c = roi.center_rc
                    rpx = getattr(roi, "radius_px", 10)
                    # Cerchio ROI — solo bordo, nessun fill
                    circle = Circle((c, r), rpx, edgecolor=color, facecolor="none",
                                    linewidth=1.5, linestyle="-")
                    ax.add_patch(circle)
                    # Label: nome sopra il cerchio
                    lbl_name = roi_labels.get(roi_name, "")
                    mean_v = getattr(roi, "mean_val", 0)
                    std_v = getattr(roi, "std_val", 0)
                    ax.text(c, r - rpx - 2, lbl_name,
                            color=color, fontsize=6.5, ha="center", va="bottom",
                            fontweight="bold", path_effects=stroke_thin)
                    # Valori dentro il cerchio — senza sfondo
                    ax.text(c, r - 1, f"{mean_v:.1f}",
                            color=color, fontsize=6.5, ha="center", va="center",
                            fontweight="bold", path_effects=stroke_thin)
                    ax.text(c, r + 7, f"±{std_v:.1f}",
                            color=color, fontsize=5, ha="center", va="center",
                            path_effects=stroke_thin)

        # ── LOW CONTRAST (CTP515): cerchi ROI verdi/rossi spaziali ────────
        if hasattr(result, "rois") and result.rois and module == "ctp515":
            for roi in result.rois:
                if hasattr(roi, "center_rc") and roi.center_rc:
                    r, c = roi.center_rc
                    rpx = getattr(roi, "radius_px", 5)
                    cnr = getattr(roi, "cnr", 0)
                    visible = cnr >= 1.0
                    color = "#22c55e" if visible else "#ef4444"
                    alpha = 0.9 if visible else 0.35
                    # Cerchio spaziale — linea tratteggiata per non visibili
                    ls = "-" if visible else "--"
                    circle = Circle((c, r), rpx, edgecolor=color, facecolor="none",
                                    linewidth=1.5, linestyle=ls, alpha=alpha)
                    ax.add_patch(circle)

        # ── SPESSORE (rampe) ──────────────────────────────────────────────
        if hasattr(result, "ramp1_rect_pts") and result.ramp1_rect_pts:
            for pts, color in [(result.ramp1_rect_pts, "#fb923c"),
                               (getattr(result, "ramp2_rect_pts", []), "#22d3ee")]:
                if pts and len(pts) >= 2:
                    (r0, c0), (r1, c1) = pts[0], pts[1]
                    rect = Rectangle((min(c0, c1), min(r0, r1)),
                                     abs(c1 - c0), abs(r1 - r0),
                                     fill=False, edgecolor=color, linewidth=2, linestyle="--")
                    ax.add_patch(rect)

        # ── PSF pins ──────────────────────────────────────────────────────
        if hasattr(result, "psf_pins_data") and result.psf_pins_data:
            for pin in result.psf_pins_data:
                if isinstance(pin, dict) and "rc" in pin:
                    r, c = pin["rc"]
                else:
                    continue
                pin_type = pin.get("type", "")
                if module == "ctp682":
                    from catphan700.modules.ctp682 import draw_psf_roi, PSF_PIN_COLORS

                    half = draw_psf_roi(ax, (r, c), ps, pin_type)
                    ax.text(c, r - half - 2, pin_type.replace("_", " "),
                            color=PSF_PIN_COLORS.get(pin_type, "#e879f9"), fontsize=5,
                            ha="center", va="bottom", path_effects=stroke_thin)
                    continue
                # Cerchio + croce per pin PSF
                circle = Circle((c, r), 4, edgecolor="#e879f9", facecolor="none",
                                linewidth=1.5)
                ax.add_patch(circle)
                ax.plot(c, r, "+", color="#e879f9", markersize=8, markeredgewidth=1.2,
                        path_effects=stroke_thin)
                # Label tipo pin
                if pin_type:
                    ax.text(c, r - 7, pin_type.replace("_", " "),
                            color="#e879f9", fontsize=5, ha="center", va="bottom",
                            path_effects=stroke_thin)

    except Exception as e:
        logger.warning("Overlay error for %s: %s", module, e)

    # Titolo immagine in alto
    _mod_titles = {
        "ctp682": "CTP682 — Sensitometria",
        "ctp404": "CTP404 — Sensitometria",
        "ctp712": "CTP712 — Uniformità",
        "ctp486": "CTP486 — Uniformità",
        "ctp515": "CTP515 — Low Contrast",
        "ctp714": "CTP714 — Alta Risoluzione",
        "ctp528": "CTP528 — Alta Risoluzione",
        "ctp591": "CTP591 — Slice Thickness",
    }
    title_text = _mod_titles.get(module, module.upper())
    # Slice info
    _sl_name = getattr(sl, "filename", "")
    _sl_z = getattr(sl, "slice_location", 0)
    subtitle = f"{_sl_name}  z={_sl_z:.1f}mm" if _sl_name else ""
    ax.text(w/2, 12, title_text, color="white", fontsize=8, ha="center",
            va="top", fontweight="bold", path_effects=stroke_thin)
    if subtitle:
        ax.text(w/2, 22, subtitle, color="#94a3b8", fontsize=6, ha="center",
                va="top", path_effects=stroke_thin)

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor="#0f172a",
                pad_inches=0)
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.getvalue()).decode("ascii")


# ==============================================================================
# MULTI-THICKNESS STATE MANAGEMENT
# ==============================================================================

import tempfile as _tempfile

_MAIN_STATE_PATH = os.path.join(_tempfile.gettempdir(), "catphan_main_state.json")


class AppendThicknessRequest(BaseModel):
    html_path: str
    thickness_buffer: List[dict]


class UpdateThicknessRequest(BaseModel):
    module: str
    meas_thickness_mm: float = 0
    bead_thickness_r1: float = 0
    bead_thickness_r2: float = 0


@app.post("/update-thickness-values")
async def update_thickness_values(req: UpdateThicknessRequest):
    """Aggiorna i valori di spessore nel risultato in memoria (dal drag interattivo frontend)."""
    if req.module not in state.results:
        return {"success": False, "note": "Module not in results"}

    r = state.results[req.module]
    import dataclasses
    if dataclasses.is_dataclass(r):
        if req.meas_thickness_mm > 0:
            r.meas_thickness_mm = req.meas_thickness_mm
        if req.bead_thickness_r1 > 0:
            r.bead_thickness_r1 = req.bead_thickness_r1
        if req.bead_thickness_r2 > 0:
            r.bead_thickness_r2 = req.bead_thickness_r2
        # Ricalcola pass/fail
        nom = getattr(r, "pixel_spacing_mm", 0)  # fallback
        # Usa lo spessore nominale dalla slice
        ref_sl = state.assigned_slices.get(req.module)
        nom_th = ref_sl.slice_thickness_mm if ref_sl else 0
        if nom_th > 0 and req.meas_thickness_mm > 0:
            r.thickness_passed = abs(req.meas_thickness_mm - nom_th) <= _thickness_tolerance(nom_th)
    elif isinstance(r, dict):
        if req.meas_thickness_mm > 0:
            r["meas_thickness_mm"] = req.meas_thickness_mm
        if req.bead_thickness_r1 > 0:
            r["bead_thickness_r1"] = req.bead_thickness_r1
        if req.bead_thickness_r2 > 0:
            r["bead_thickness_r2"] = req.bead_thickness_r2

    logger.info("Updated thickness: meas=%.2f r1=%.2f r2=%.2f",
                req.meas_thickness_mm, req.bead_thickness_r1, req.bead_thickness_r2)
    return {"success": True}


@app.post("/append-thickness-to-report")
async def append_thickness_to_report(req: AppendThicknessRequest):
    """
    Aggiorna il report HTML esistente inserendo/aggiornando la sezione Multi-Spessore.
    Cerca il marker <!-- MULTI-THICKNESS --> e lo sostituisce, oppure lo inserisce
    prima di </body>.
    """
    if not os.path.isfile(req.html_path):
        raise HTTPException(400, f"Report non trovato: {req.html_path}")

    try:
        with open(req.html_path, "r", encoding="utf-8") as f:
            html = f.read()

        # Genera la sezione HTML multi-spessore
        import catphan700_custom as _main
        section_html = _main._build_multi_thickness_card(req.thickness_buffer)

        # Wrap con marker per poterla sostituire in futuro
        marker_start = "<!-- MULTI-THICKNESS-START -->"
        marker_end = "<!-- MULTI-THICKNESS-END -->"
        new_block = f"{marker_start}\n{section_html}\n{marker_end}"

        if marker_start in html:
            # Sostituisci la sezione esistente
            import re
            html = re.sub(
                f"{re.escape(marker_start)}.*?{re.escape(marker_end)}",
                new_block, html, flags=re.DOTALL
            )
        else:
            # Inserisci dopo la sezione CTP682 (prima di CTP714)
            # Cerca la card CTP714 come punto di inserimento
            ctp714_marker = "CTP714 &#8212; Alta Risoluzione"
            if ctp714_marker in html:
                # Inserisci prima del <div class="card"> che contiene CTP714
                insert_pos = html.find(ctp714_marker)
                # Torna indietro fino al <div class="card
                card_start = html.rfind('<div class="card', 0, insert_pos)
                if card_start > 0:
                    html = html[:card_start] + new_block + "\n" + html[card_start:]
                else:
                    html = html.replace("</body>", f"{new_block}\n</body>")
            else:
                # Fallback: prima di </body>
                html = html.replace("</body>", f"{new_block}\n</body>")

        with open(req.html_path, "w", encoding="utf-8") as f:
            f.write(html)

        logger.info("Thickness section appended to %s (%d entries)",
                    req.html_path, len(req.thickness_buffer))
        return {"success": True}
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"Errore aggiornamento report: {e}")


@app.post("/save-main-state")
async def save_main_state():
    """Salva i risultati principali in un file JSON temporaneo."""
    if not state.results:
        raise HTTPException(400, "Nessun risultato da salvare")
    try:
        data = {
            "phantom_model": state.phantom_model,
            "input_dir": state.input_dir,
            "meta_info": state.meta_info,
        }
        with open(_MAIN_STATE_PATH, "w", encoding="utf-8") as f:
            _json.dump(data, f, ensure_ascii=False, cls=_NumpyEncoder)
        logger.info("Main state saved to %s", _MAIN_STATE_PATH)
        return {"success": True, "path": _MAIN_STATE_PATH}
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"Errore salvataggio stato: {e}")


@app.post("/restore-main-state")
async def restore_main_state():
    """Ripristina i metadati dal file JSON (per l'UI, non per il report)."""
    if not os.path.isfile(_MAIN_STATE_PATH):
        return {"success": False, "note": "Nessuno stato salvato"}
    try:
        with open(_MAIN_STATE_PATH, "r", encoding="utf-8") as f:
            data = _json.load(f)
        state.phantom_model = data.get("phantom_model", state.phantom_model)
        state.meta_info = data.get("meta_info", state.meta_info)
        return {"success": True}
    except Exception as e:
        return {"success": False, "note": str(e)}


# ==============================================================================
# DATABASE QC — storico controlli e trend
# ==============================================================================

_qc_db = None

def _get_db():
    global _qc_db
    if _qc_db is None:
        from shared.db_manager import QCDatabase
        _qc_db = QCDatabase()
    return _qc_db


@app.post("/db/save")
async def db_save():
    """Salva il controllo corrente nel database."""
    if not state.results:
        raise HTTPException(400, "Nessun risultato da salvare")
    try:
        db = _get_db()
        ref_sl = next(iter(state.assigned_slices.values()), None)
        if not ref_sl and state.slices:
            ref_sl = state.slices[0]
        if not ref_sl:
            raise HTTPException(400, "Nessuna slice disponibile")

        app_id = db.get_or_create_apparecchiatura(
            serial_number=getattr(ref_sl, "serial_number", ""),
            manufacturer=getattr(ref_sl, "manufacturer", ""),
            model_name=getattr(ref_sl, "model_name", ""),
            institution_name=getattr(ref_sl, "institution_name", ""),
            station_name=getattr(ref_sl, "station_name", ""),
            presidio=state.meta_info.get("presidio", ""),
            sala=state.meta_info.get("sala", ""),
        )
        dicom_meta = {
            "study_date": getattr(ref_sl, "study_date", ""),
            "series_description": getattr(ref_sl, "series_description", ""),
            "kvp": getattr(ref_sl, "kvp", 0),
            "ma": getattr(ref_sl, "ma", 0) if hasattr(ref_sl, "ma") else 0,
            "protocol": getattr(ref_sl, "protocol_name", ""),
            "kernel": getattr(ref_sl, "reconstruction_kernel", ""),
            "slice_thickness_mm": getattr(ref_sl, "slice_thickness_mm", 0),
            "pixel_spacing_mm": getattr(ref_sl, "pixel_spacing_mm", 0),
        }
        ctrl_id = db.save_controllo(app_id, state.meta_info, state.results,
                                     state.phantom_model, dicom_meta)
        logger.info("DB save: controllo_id=%d app_id=%d", ctrl_id, app_id)
        return {"success": True, "controllo_id": ctrl_id, "apparecchiatura_id": app_id}
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"Errore salvataggio DB: {e}")


@app.get("/db/apparecchiature")
async def db_apparecchiature():
    db = _get_db()
    return {"apparecchiature": db.get_apparecchiature()}


@app.get("/db/controlli/{apparecchiatura_id}")
async def db_controlli(apparecchiatura_id: int):
    db = _get_db()
    return {"controlli": db.get_controlli(apparecchiatura_id)}


@app.get("/db/controllo/{controllo_id}")
async def db_controllo_detail(controllo_id: int):
    db = _get_db()
    detail = db.get_controllo_detail(controllo_id)
    if not detail:
        raise HTTPException(404, "Controllo non trovato")
    return detail


@app.get("/db/baseline/{apparecchiatura_id}")
async def db_get_baseline(apparecchiatura_id: int):
    db = _get_db()
    return {"baseline": db.get_baseline(apparecchiatura_id)}


class SetBaselineRequest(BaseModel):
    controllo_id: int

@app.put("/db/baseline/{apparecchiatura_id}")
async def db_set_baseline(apparecchiatura_id: int, req: SetBaselineRequest):
    db = _get_db()
    try:
        db.set_baseline(req.controllo_id)
        return {"success": True}
    except ValueError as e:
        raise HTTPException(404, str(e))


@app.get("/db/trend/{apparecchiatura_id}/{parametro}")
async def db_trend(apparecchiatura_id: int, parametro: str):
    db = _get_db()
    data = db.get_trend(apparecchiatura_id, parametro)
    baseline = db.get_baseline(apparecchiatura_id)
    baseline_value = _extract_baseline_value(baseline, parametro) if baseline else None
    return {"data": data, "baseline_value": baseline_value, "parametro": parametro}


@app.get("/db/params/{apparecchiatura_id}")
async def db_available_params(apparecchiatura_id: int):
    db = _get_db()
    return {"params": db.get_available_params(apparecchiatura_id)}


@app.get("/db/export-csv/{apparecchiatura_id}/{parametro}")
async def db_export_csv(apparecchiatura_id: int, parametro: str):
    db = _get_db()
    data = db.get_trend(apparecchiatura_id, parametro)
    lines = ["data,valore,esito,baseline"]
    for row in data:
        lines.append(f"{row['date']},{row['value']},{row['passed']},{row['is_baseline']}")
    from starlette.responses import Response as _Resp
    return _Resp(content="\n".join(lines), media_type="text/csv",
                 headers={"Content-Disposition": f"attachment; filename=trend_{parametro}.csv"})


def _extract_baseline_value(baseline: dict, parametro: str):
    """Estrae il valore di un parametro dal controllo baseline."""
    if parametro.startswith("hu_"):
        for ins in baseline.get("sensitometria", []):
            if ins.get("insert_name") == parametro[3:]:
                return ins.get("measured_hu")
        return None
    if parametro.startswith("thickness_"):
        try:
            nominal = float(parametro.split("_", 1)[1])
        except (ValueError, IndexError):
            return None
        for sp in baseline.get("spessore", []):
            if abs((sp.get("nominal_mm") or 0) - nominal) < 0.1:
                return sp.get("measured_mm")
        return None
    param_map = {
        "uniformity_index": ("uniformita", "uniformity_index"),
        "noise_mean": ("uniformita", "noise_mean"),
        "mean_ct_center": ("uniformita", "mean_ct_center"),
        "mtf_50": ("risoluzione", "mtf_50"),
        "mtf_10": ("risoluzione", "mtf_10"),
        "max_visible_lp_cm": ("risoluzione", "max_visible_lp_cm"),
        "n_visible": ("low_contrast", "n_visible"),
        "d50_mm": ("low_contrast", "d50_mm"),
        "psf_mtf50": ("psf", "mtf50_lpmm"),
        "psf_mtf10": ("psf", "mtf10_lpmm"),
    }
    if parametro in param_map:
        sub, key = param_map[parametro]
        sub_data = baseline.get(sub)
        if sub_data and isinstance(sub_data, dict):
            return sub_data.get(key)
    return None


# ==============================================================================
# MULTI-THICKNESS (serie assiali aggiuntive)
# ==============================================================================

@app.post("/load-additional-series")
async def load_additional_series(req: LoadAdditionalRequest):
    """
    Carica una serie DICOM aggiuntiva per analisi spessore.
    NON resetta risultati principali né il thickness_buffer.
    """
    if not os.path.isdir(req.input_dir):
        raise HTTPException(400, f"Directory non valida: {req.input_dir}")

    try:
        additional_slices = load_dicom_series(req.input_dir)
        if not additional_slices:
            raise HTTPException(400, "Nessun file DICOM valido trovato nella directory")

        state.additional_series_slices = additional_slices
        logger.info("Loaded %d additional slices from %s", len(additional_slices), req.input_dir)

        # Estrai spessore nominale e serie description dal primo slice
        ref = additional_slices[0]
        nominal = ref.slice_thickness_mm if ref.slice_thickness_mm > 0 else 0.0
        series_desc = getattr(ref, "series_description", "") or ""

        return {
            "success": True,
            "n_slices": len(additional_slices),
            "nominal_thickness_mm": nominal,
            "series_description": series_desc,
        }
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"Errore caricamento serie aggiuntiva: {e}")


@app.post("/analyze-additional-thickness")
async def analyze_additional_thickness(req: AnalyzeAdditionalThicknessRequest):
    """
    Esegue SOLO l'analisi spessore (bead-ramp) sulla serie aggiuntiva caricata.
    Appende il risultato al thickness_buffer.
    """
    if not state.additional_series_slices:
        raise HTTPException(409, "Nessuna serie aggiuntiva caricata. Usa /load-additional-series prima.")

    try:
        # Seleziona la slice migliore
        if len(state.additional_series_slices) == 1:
            sl = state.additional_series_slices[0]
        else:
            # Usa la slice con il miglior centro phantom rilevato
            from shared.phantom_geometry import find_phantom_center
            best_sl = state.additional_series_slices[0]
            best_var = float('inf')
            for candidate in state.additional_series_slices:
                try:
                    center = find_phantom_center(candidate.pixel_array, candidate.pixel_spacing_mm)
                    # Proxy per qualità: distanza dal centro immagine (più centrato = meglio)
                    img_center = (candidate.pixel_array.shape[0] / 2, candidate.pixel_array.shape[1] / 2)
                    dist = math.hypot(center[0] - img_center[0], center[1] - img_center[1])
                    if dist < best_var:
                        best_var = dist
                        best_sl = candidate
                except Exception:
                    continue
            sl = best_sl

        arr = sl.pixel_array
        ps = sl.pixel_spacing_mm
        nom = req.nominal_thickness_mm

        # Se non forniti i rect delle rampe, usa l'analisi automatica completa
        from catphan700.modules.ctp682 import measure_thickness_from_bead_ramps, analyze_ctp682

        ramp1_mm = 0.0
        ramp2_mm = 0.0
        measured_mm = 0.0

        if req.ramp1_rect and req.ramp2_rect:
            # Rettangoli forniti dall'utente
            r1 = [tuple(p) if isinstance(p, list) else p for p in req.ramp1_rect]
            r2 = [tuple(p) if isinstance(p, list) else p for p in req.ramp2_rect]
            bd = measure_thickness_from_bead_ramps(
                arr, r1, r2, ps,
                spacing_z_mm=req.spacing_r1_mm,
                nom_thickness=nom,
                spacing_z_r2=req.spacing_r2_mm,
            )
            ramp1_mm = bd.get("ramp1_thickness", 0.0)
            ramp2_mm = bd.get("ramp2_thickness", 0.0)
            # Media delle rampe valide
            valid = [t for t in [ramp1_mm, ramp2_mm] if t > 0]
            measured_mm = sum(valid) / len(valid) if valid else 0.0
        else:
            # Analisi automatica completa CTP682 — estrai solo lo spessore
            kwargs = {}
            if "600" in state.phantom_model:
                from catphan600.modules.ctp404 import analyze_ctp404
                result = analyze_ctp404(sl, **kwargs)
            else:
                result = analyze_ctp682(sl, **kwargs)

            measured_mm = getattr(result, "meas_thickness_mm", 0.0) or 0.0
            ramp1_mm = getattr(result, "bead_thickness_r1", 0.0) or 0.0
            ramp2_mm = getattr(result, "bead_thickness_r2", 0.0) or 0.0

        if measured_mm <= 0:
            raise HTTPException(422, "Impossibile misurare lo spessore: picchi bead non rilevati sulla serie aggiuntiva")

        # Calcola pass/fail
        tol = _thickness_tolerance(nom)
        delta = abs(measured_mm - nom)
        passed = delta <= tol

        # Metadata
        series_desc = getattr(sl, "series_description", "") or ""
        acq_dt = f"{getattr(sl, 'study_date', '')} {getattr(sl, 'study_time', '').split('.')[0]}"

        entry = ThicknessEntry(
            index=len(state.thickness_buffer),
            nominal_mm=round(nom, 2),
            measured_mm=round(measured_mm, 2),
            ramp1_mm=round(ramp1_mm, 2),
            ramp2_mm=round(ramp2_mm, 2),
            delta_mm=round(delta, 2),
            tolerance_mm=round(tol, 2),
            passed=bool(passed),
            series_description=series_desc,
            acquisition_datetime=acq_dt.strip(),
            spacing_r1=req.spacing_r1_mm,
            spacing_r2=req.spacing_r2_mm,
        )
        state.thickness_buffer.append(entry)
        logger.info("Thickness entry added: nom=%.1f meas=%.2f %s",
                    nom, measured_mm, "PASS" if passed else "FAIL")

        return NumpyJSONResponse({
            "success": True,
            "entry": _dc_asdict(entry),
            "buffer_length": len(state.thickness_buffer),
        })
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"Errore analisi spessore: {e}")


@app.get("/thickness-buffer")
async def get_thickness_buffer():
    """Ritorna il buffer multi-spessore corrente."""
    entries = [_dc_asdict(e) for e in state.thickness_buffer]
    global_passed = all(e.passed for e in state.thickness_buffer) if state.thickness_buffer else True
    return {
        "entries": entries,
        "global_passed": global_passed,
        "count": len(entries),
    }


@app.delete("/thickness-buffer/{index}")
async def delete_thickness_entry(index: int):
    """Rimuove una entry dal buffer per indice e ri-indicizza."""
    if index < 0 or index >= len(state.thickness_buffer):
        raise HTTPException(404, f"Entry con indice {index} non trovata")

    state.thickness_buffer.pop(index)
    # Re-index
    for i, entry in enumerate(state.thickness_buffer):
        entry.index = i

    return {"success": True, "buffer_length": len(state.thickness_buffer)}


@app.get("/additional-series-image/{slice_idx}")
async def get_additional_series_image(slice_idx: int,
                                       wl: float | None = Query(None),
                                       ww: float | None = Query(None),
                                       size: int = Query(0)):
    """Ritorna immagine PNG base64 di una slice della serie aggiuntiva."""
    if not state.additional_series_slices:
        raise HTTPException(400, "Nessuna serie aggiuntiva caricata")
    if slice_idx < 0 or slice_idx >= len(state.additional_series_slices):
        raise HTTPException(400, f"Indice slice non valido: {slice_idx}")

    sl = state.additional_series_slices[slice_idx]
    b64 = _slice_to_base64(sl.pixel_array, wl, ww, size)
    return {"idx": slice_idx, "image": b64, "wl": wl, "ww": ww}


# ==============================================================================
# MAIN
# ==============================================================================

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("CATPHAN_API_PORT", "8700"))
    uvicorn.run("backend.api:app", host="0.0.0.0", port=port, reload=True)
