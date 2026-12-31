"""
catphan700_custom.py
--------------------
Analisi del Catphan 700 da serie CT completa.

Compatibile con:
  - DICOM originali in scala HU  (-1024..+3071)
  - DICOM esportati come RGB/grayscale 0-255 (es. da microDICOM)

Flusso:
  1. Seleziona cartella con la serie CT
  2. Raccolta informazioni controllo (dialog Tk)
  3. Finestra tkinter con thumbnail cliccabili: assegni CTP682/714/515/712
  4. Revisione interattiva ROI CTP682
  5. Analisi moduli + report HTML + PNG per ogni modulo

Struttura moduli:
  ctp682.py  — Sensitometria & Geometria
  ctp714.py  — MTF / Risoluzione
  ctp515.py  — Low Contrast
  ctp712.py  — Uniformità

Dipendenze: pydicom numpy scipy scikit-image matplotlib Pillow
"""

# matplotlib in modalità NON-interattiva (Agg) per tutto il codice di report.
# I viewer interattivi (CTP682, CTP714, CTP515) usano FigureCanvasTkAgg
# embedded nelle finestre Tkinter — non richiedono il backend TkAgg globale.
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import os
import sys
import math
import datetime
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox
from pathlib import Path
from dataclasses import dataclass

import numpy as np
import pydicom
import matplotlib.patches as mpatches
from PIL import Image, ImageTk, ImageDraw
from scipy import ndimage
from skimage.transform import hough_circle, hough_circle_peaks
from skimage.filters import sobel

from catphan700.modules import ctp682 as _ctp682


from catphan700.modules import ctp712 as _ctp712
from catphan600.modules import ctp515 as _ctp515
from catphan700.modules import ctp714 as _ctp714

print("Matplotlib backend:", matplotlib.get_backend())


# ==============================================================================
# ROOT TK GLOBALE — una sola istanza per tutta la durata del programma.
# Tutte le finestre secondarie usano tk.Toplevel(root) + root.wait_window(win).
# Non creiamo mai una seconda tk.Tk().
# ==============================================================================

_TK_ROOT: tk.Tk = None


def init_tk_root() -> tk.Tk:
    """Crea (o restituisce) la root Tk globale nascosta."""
    global _TK_ROOT
    if _TK_ROOT is None or not _TK_ROOT.winfo_exists():
        _TK_ROOT = tk.Tk()
        _TK_ROOT.withdraw()
        _TK_ROOT.title("Catphan 700")
    return _TK_ROOT


def _make_toplevel(title: str = "", size: str = "") -> tk.Toplevel:
    """Crea un Toplevel sulla root globale."""
    root = init_tk_root()
    win  = tk.Toplevel(root)
    if title:
        win.title(title)
    if size:
        win.geometry(size)
    return win


# ==============================================================================
# COSTANTI LOCALI (condivise con i sottomoduli via importazione)
# ==============================================================================

# Costanti condivise con ctp682.py — importate per evitare duplicazioni
HU_TOLERANCE         = _ctp682.HU_TOLERANCE
SCALING_TOLERANCE    = _ctp682.SCALING_TOLERANCE
PHANTOM_RADIUS_MM    = _ctp682.PHANTOM_RADIUS_MM
THICKNESS_TOLERANCE  = _ctp682.THICKNESS_TOLERANCE

# Soglie locali (usate anche nei sottomoduli tramite importazione)
CNR_THRESHOLD        = _ctp515.CNR_THRESHOLD
UNIFORMITY_TOLERANCE = _ctp712.UNIFORMITY_TOLERANCE
ROI_RADIUS_MM        = _ctp712.ROI_RADIUS_MM


# ==============================================================================
# STRUTTURE DATI CONDIVISE
# ==============================================================================

@dataclass
class DicomSlice:
    """Slice DICOM con pixel array e metadati."""
    filename          : str
    pixel_array       : np.ndarray   # 2D float32, scala originale
    pixel_spacing_mm  : float
    slice_thickness_mm: float
    slice_location    : float
    rows              : int
    cols              : int
    is_hu             : bool         # True se valori in scala HU
    # Metadati DICOM — stringa vuota se assenti
    manufacturer      : str = ""
    model_name        : str = ""
    serial_number     : str = ""
    institution_name  : str = ""
    station_name      : str = ""
    study_date        : str = ""   # YYYYMMDD
    study_time        : str = ""   # HHMMSS
    kvp               : str = ""
    tube_current      : str = ""   # mA
    exposure_time     : str = ""   # ms
    protocol_name     : str = ""
    operators_name    : str = ""
    patient_position  : str = ""     # HFS, FFS, HFP, FFP
    needs_mirror      : bool = False # True se FeetFirst → specchiare L-R
    series_description: str = ""     # Serie Description


@dataclass
class RoiMeasurement:
    """Misura su ROI circolare."""
    name      : str
    center_rc : tuple
    radius_px : int
    mean_val  : float
    std_val   : float
    nominal_hu: object = None
    passed    : object = None


# ==============================================================================
# RILEVAMENTO SCALA (HU vs 0-255)
# ==============================================================================

def detect_scale(arr: np.ndarray) -> bool:
    """
    Restituisce True se l'array è in scala HU (valori < -200 presenti),
    False se è in scala 0-255 o altra scala normalizzata.
    """
    return bool(arr.min() < -200)


# ==============================================================================
# CARICAMENTO SERIE DICOM
# ==============================================================================

def _to_2d(ds) -> np.ndarray:
    """
    Converte pixel_array in 2D float32. Gestisce:
      - RGB/RGBA (H,W,3/4) -> canale 0
      - multiframe (N,H,W)  -> frame centrale
      - grayscale (H,W)     -> direttamente
    Applica RescaleSlope/Intercept se presenti.
    """
    raw = ds.pixel_array.astype(np.float32)
    if raw.ndim == 3:
        if raw.shape[2] in (3, 4):
            raw = raw[:, :, 0]          # RGB: canale R
        else:
            raw = raw[raw.shape[0] // 2]  # multiframe: frame centrale
    slope     = float(getattr(ds, "RescaleSlope",     1.0))
    intercept = float(getattr(ds, "RescaleIntercept", 0.0))
    return raw * slope + intercept


def load_series(input_dir: str) -> list:
    """Carica tutti i DICOM dalla cartella, ordina per SliceLocation."""
    print(f"[LOAD] Scansione: {input_dir}")
    paths = sorted([
        os.path.join(input_dir, f)
        for f in os.listdir(input_dir)
        if os.path.isfile(os.path.join(input_dir, f))
    ])
    print(f"[LOAD] File trovati: {len(paths)}")

    slices = []
    for path in paths:
        fname = os.path.basename(path)
        try:
            ds = pydicom.dcmread(path)
            if not hasattr(ds, "PixelData"):
                continue
            arr = _to_2d(ds)
            ps  = ds.PixelSpacing
            psp = (float(ps[0]) + float(ps[1])) / 2.0
            th  = float(getattr(ds, "SliceThickness", 0.0))
            loc = float(getattr(ds, "SliceLocation",  0.0))
            is_hu = detect_scale(arr)

            def _ds(tag, default=""):
                v = getattr(ds, tag, None)
                return str(v).strip() if v is not None else default

            # Lettura PatientPosition per determinare orientamento
            patient_pos = _ds("PatientPosition", "HFS").upper()
            # FeetFirst (FFS, FFP) → immagine vista "dalla testa" → specchiare L-R
            needs_mirror = False
            
            slices.append(DicomSlice(
                filename=fname, pixel_array=arr,
                pixel_spacing_mm=psp, slice_thickness_mm=th,
                slice_location=loc, rows=arr.shape[0], cols=arr.shape[1],
                is_hu=is_hu,
                manufacturer     = _ds("Manufacturer"),
                model_name       = _ds("ManufacturerModelName"),
                serial_number    = _ds("DeviceSerialNumber"),
                institution_name = _ds("InstitutionName"),
                station_name     = _ds("StationName"),
                study_date       = _ds("StudyDate"),
                study_time       = _ds("StudyTime"),
                kvp              = _ds("KVP"),
                tube_current     = _ds("XRayTubeCurrent"),
                exposure_time    = _ds("ExposureTime"),
                protocol_name    = _ds("ProtocolName"),
                operators_name   = _ds("OperatorsName"),
                patient_position = patient_pos,
                needs_mirror     = needs_mirror,
                series_description = _ds("SeriesDescription"),
            ))
            print(f"  OK {fname:30s} z={loc:7.1f}mm  "
                  f"{'HU' if is_hu else '0-255':5s}  "
                  f"[{arr.min():.0f}..{arr.max():.0f}]")
        except Exception as e:
            print(f"  SKIP {fname}: {e}")

    slices.sort(key=lambda s: s.slice_location)
    print(f"[LOAD] Slice caricate: {len(slices)}")
    return slices


# ==============================================================================
# UTILITÀ GEOMETRICHE  (usate anche dai sottomoduli)
# ==============================================================================

def adaptive_threshold(arr: np.ndarray) -> float:
    """
    Soglia per separare il phantom dallo sfondo.
    Funziona sia con HU (-1024..3071) che con 0-255.
    Usa: lo + 25% del range dinamico (percentile 5-95%).
    """
    p_lo = np.percentile(arr, 5)
    p_hi = np.percentile(arr, 95)
    return p_lo + (p_hi - p_lo) * 0.25


def find_phantom_center(arr: np.ndarray, pixel_spacing_mm: float) -> tuple:
    """
    Trova il centro del phantom con Hough circle + raffinamento simmetria radiale.

    Usa un'immagine clampata (p10-p90 della maschera) per il raffinamento,
    così gli inserti ad alto contrasto (Teflon, Air) non distorcono il risultato.
    """
    from skimage.filters import gaussian as _gauss

    ps = pixel_spacing_mm

    arr_b  = _gauss(arr, sigma=2.0)
    thresh = adaptive_threshold(arr_b)
    mask   = ndimage.binary_fill_holes(arr_b > thresh).astype(np.uint8)

    labeled_m, n_m = ndimage.label(mask)
    if n_m > 1:
        sizes   = ndimage.sum(mask, labeled_m, range(1, n_m + 1))
        largest = int(np.argmax(sizes)) + 1
        mask    = (labeled_m == largest).astype(np.uint8)
    mask = ndimage.binary_fill_holes(mask).astype(np.uint8)

    inner = mask.copy()
    inner[:10, :] = inner[-10:, :] = inner[:, :10] = inner[:, -10:] = 0
    com = ndimage.center_of_mass(inner)
    if np.isnan(com[0]) or np.isnan(com[1]):
        com = (arr.shape[0] / 2.0, arr.shape[1] / 2.0)
    com = (float(com[0]), float(com[1]))
    print(f"    [CENTER] Centroide: ({com[0]:.1f}, {com[1]:.1f})")

    edges  = sobel(mask.astype(float))
    edges  = (edges > edges.max() * 0.25).astype(np.uint8)
    r_px   = PHANTOM_RADIUS_MM / ps
    radii  = np.arange(int(r_px * 0.80), int(r_px * 1.20), 3)
    hres   = hough_circle(edges, radii)
    accums, cx, cy, rr = hough_circle_peaks(hres, radii, num_peaks=3)

    cy0, cx0 = com
    if len(cx) > 0:
        dists  = [math.hypot(cy[i] - com[0], cx[i] - com[1]) for i in range(len(cx))]
        best_i = int(np.argmin(dists))
        if dists[best_i] * ps <= 30.0:   # soglia generosa — il raffinamento corregge residui
            cy0 = float(cy[best_i])
            cx0 = float(cx[best_i])
            print(f"    [CENTER] Hough OK: ({cy0:.1f},{cx0:.1f})  "
                  f"r={rr[best_i]*ps:.1f}mm  dist={dists[best_i]*ps:.1f}mm")
        else:
            print(f"    [CENTER] Hough scartato "
                  f"(dist {dists[best_i]*ps:.1f}mm > 30mm) — uso centroide")

    # Raffinamento simmetria radiale con immagine clampata
    mask_bool = mask.astype(bool)
    p10 = float(np.percentile(arr[mask_bool], 10))
    p90 = float(np.percentile(arr[mask_bool], 90))
    arr_clamp = np.clip(arr.astype(float), p10, p90)

    def _radvar(cy_c, cx_c):
        n_ang = 360; n_r = 8; rmax = r_px * 0.55
        angles = np.linspace(0, 2*np.pi, n_ang, endpoint=False)
        tv = 0.0
        for k in range(1, n_r+1):
            r = rmax * k / n_r
            rows = cy_c - r * np.sin(angles)
            cols = cx_c + r * np.cos(angles)
            r0 = np.clip(rows.astype(int), 0, arr.shape[0]-2)
            c0 = np.clip(cols.astype(int), 0, arr.shape[1]-2)
            dr = rows - r0; dc = cols - c0
            v = (arr_clamp[r0,   c0  ]*(1-dr)*(1-dc)
               + arr_clamp[r0+1, c0  ]*dr*(1-dc)
               + arr_clamp[r0,   c0+1]*(1-dr)*dc
               + arr_clamp[r0+1, c0+1]*dr*dc)
            tv += np.var(v)
        return tv

    best_var = _radvar(cy0, cx0)
    best_cy, best_cx = cy0, cx0
    # griglia grossolana ±12px passo 2px
    for dy in range(-12, 13, 2):
        for dx in range(-12, 13, 2):
            if dy == 0 and dx == 0: continue
            v = _radvar(cy0+dy, cx0+dx)
            if v < best_var:
                best_var = v; best_cy, best_cx = cy0+dy, cx0+dx
    # griglia media ±3px passo 1px
    mcy, mcx = best_cy, best_cx
    for dy in range(-3, 4):
        for dx in range(-3, 4):
            if dy == 0 and dx == 0: continue
            v = _radvar(mcy+dy, mcx+dx)
            if v < best_var:
                best_var = v; best_cy, best_cx = mcy+dy, mcx+dx
    # griglia fine ±1px passo 0.5px
    fcy, fcx = best_cy, best_cx
    for dy2 in [-1, -0.5, 0, 0.5, 1]:
        for dx2 in [-1, -0.5, 0, 0.5, 1]:
            if dy2 == 0 and dx2 == 0: continue
            v = _radvar(fcy+dy2, fcx+dx2)
            if v < best_var:
                best_var = v; best_cy, best_cx = fcy+dy2, fcx+dx2

    shift = np.sqrt((best_cy - cy0)**2 + (best_cx - cx0)**2)
    print(f"    [CENTER] raffinato (clamp [{p10:.0f},{p90:.0f}] HU): "
          f"({best_cy:.1f},{best_cx:.1f})  shift={shift:.1f}px")
    return int(round(best_cy)), int(round(best_cx))


def find_phantom_center_large(arr: np.ndarray, pixel_spacing_mm: float,
                               phantom_radius_mm: float = 100.0) -> tuple:
    """
    Trova il centro del phantom per moduli con disco grande (es. CTP712).
    Identico a find_phantom_center ma accetta un raggio phantom variabile.
    Default 100mm = raggio corpo esterno Catphan 700 (diametro 200mm).

    Metodo:
      1. Soglia adattiva + Hough circle sul bordo del disco acrilico
      2. Raffinamento con minimizzazione varianza radiale (immagine clampata)
    """
    from skimage.filters import gaussian as _gauss

    ps = pixel_spacing_mm
    r_px = phantom_radius_mm / ps

    arr_b  = _gauss(arr, sigma=2.0)
    thresh = adaptive_threshold(arr_b)
    mask   = ndimage.binary_fill_holes(arr_b > thresh).astype(np.uint8)

    labeled_m, n_m = ndimage.label(mask)
    if n_m > 1:
        sizes   = ndimage.sum(mask, labeled_m, range(1, n_m + 1))
        largest = int(np.argmax(sizes)) + 1
        mask    = (labeled_m == largest).astype(np.uint8)
    mask = ndimage.binary_fill_holes(mask).astype(np.uint8)

    inner = mask.copy()
    inner[:10, :] = inner[-10:, :] = inner[:, :10] = inner[:, -10:] = 0
    com = ndimage.center_of_mass(inner)
    if np.isnan(com[0]) or np.isnan(com[1]):
        com = (arr.shape[0] / 2.0, arr.shape[1] / 2.0)
    com = (float(com[0]), float(com[1]))

    edges  = sobel(mask.astype(float))
    edges  = (edges > edges.max() * 0.25).astype(np.uint8)
    # Cerca cerchi con raggio phantom_radius_mm (intervallo ±25%)
    radii  = np.arange(int(r_px * 0.75), int(r_px * 1.25), 3)
    hres   = hough_circle(edges, radii)
    accums, cx, cy, rr = hough_circle_peaks(hres, radii, num_peaks=3)

    cy0, cx0 = com
    if len(cx) > 0:
        dists  = [math.hypot(cy[i] - com[0], cx[i] - com[1]) for i in range(len(cx))]
        best_i = int(np.argmin(dists))
        if dists[best_i] * ps <= 40.0:
            cy0 = float(cy[best_i])
            cx0 = float(cx[best_i])
            print(f"    [CENTER712] Hough OK: ({cy0:.1f},{cx0:.1f})  "
                  f"r={rr[best_i]*ps:.1f}mm  dist={dists[best_i]*ps:.1f}mm")
        else:
            print(f"    [CENTER712] Hough scartato (dist {dists[best_i]*ps:.1f}mm) — uso centroide")

    # Raffinamento simmetria radiale
    mask_bool = mask.astype(bool)
    p10 = float(np.percentile(arr[mask_bool], 10))
    p90 = float(np.percentile(arr[mask_bool], 90))
    arr_clamp = np.clip(arr.astype(float), p10, p90)

    def _radvar(cy_c, cx_c):
        n_ang = 360; n_r = 8; rmax = r_px * 0.55
        angles = np.linspace(0, 2*np.pi, n_ang, endpoint=False)
        tv = 0.0
        for k in range(1, n_r + 1):
            r = rmax * k / n_r
            rows = cy_c - r * np.sin(angles)
            cols = cx_c + r * np.cos(angles)
            r0 = np.clip(rows.astype(int), 0, arr.shape[0] - 2)
            c0 = np.clip(cols.astype(int), 0, arr.shape[1] - 2)
            dr = rows - r0; dc = cols - c0
            v = (arr_clamp[r0,   c0  ] * (1-dr) * (1-dc)
               + arr_clamp[r0+1, c0  ] * dr     * (1-dc)
               + arr_clamp[r0,   c0+1] * (1-dr) * dc
               + arr_clamp[r0+1, c0+1] * dr     * dc)
            tv += np.var(v)
        return tv

    best_var = _radvar(cy0, cx0)
    best_cy, best_cx = cy0, cx0
    for dy in range(-12, 13, 2):
        for dx in range(-12, 13, 2):
            if dy == 0 and dx == 0: continue
            v = _radvar(cy0 + dy, cx0 + dx)
            if v < best_var:
                best_var = v; best_cy, best_cx = cy0 + dy, cx0 + dx
    mcy, mcx = best_cy, best_cx
    for dy in range(-3, 4):
        for dx in range(-3, 4):
            if dy == 0 and dx == 0: continue
            v = _radvar(mcy + dy, mcx + dx)
            if v < best_var:
                best_var = v; best_cy, best_cx = mcy + dy, mcx + dx
    fcy, fcx = best_cy, best_cx
    for dy2 in [-1.0, -0.5, 0.0, 0.5, 1.0]:
        for dx2 in [-1.0, -0.5, 0.0, 0.5, 1.0]:
            if dy2 == 0.0 and dx2 == 0.0: continue
            v = _radvar(fcy + dy2, fcx + dx2)
            if v < best_var:
                best_var = v; best_cy, best_cx = fcy + dy2, fcx + dx2

    shift = math.hypot(best_cy - com[0], best_cx - com[1])
    print(f"    [CENTER712] raffinato: ({best_cy:.1f},{best_cx:.1f})  shift={shift:.1f}px")
    return int(round(best_cy)), int(round(best_cx))


def circular_roi_mask(shape, center_rc, radius_px) -> np.ndarray:
    """Maschera booleana circolare."""
    r, c = center_rc
    Y, X = np.ogrid[:shape[0], :shape[1]]
    return ((Y - r) ** 2 + (X - c) ** 2) <= radius_px ** 2


def measure_roi(arr, center_rc, radius_px, name,
                nominal_hu=None, hu_tolerance=None) -> RoiMeasurement:
    """Misura media e std su ROI circolare, con verifica opzionale su HU nominale."""
    if hu_tolerance is None:
        hu_tolerance = HU_TOLERANCE
    mask = circular_roi_mask(arr.shape, center_rc, radius_px)
    vals = arr[mask]
    mean = float(np.mean(vals))
    std  = float(np.std(vals))
    passed = (abs(mean - nominal_hu) <= hu_tolerance) if nominal_hu is not None else None
    return RoiMeasurement(
        name=name, center_rc=center_rc, radius_px=radius_px,
        mean_val=round(mean, 1), std_val=round(std, 1),
        nominal_hu=nominal_hu, passed=passed,
    )


def offset_center(center_rc, dist_mm, angle_deg, pixel_spacing_mm) -> tuple:
    """Centro di una ROI a distanza dist_mm e angolo angle_deg dal centro phantom."""
    d = dist_mm / pixel_spacing_mm
    a = math.radians(angle_deg)
    return (int(round(center_rc[0] - d * math.sin(a))),
            int(round(center_rc[1] + d * math.cos(a))))


# ==============================================================================
# UTILITÀ PLOT  (usate anche dai sottomoduli)
# ==============================================================================

def _display_window(arr, pct_lo=2, pct_hi=98):
    """Finestra adattiva per visualizzazione matplotlib."""
    return float(np.percentile(arr, pct_lo)), float(np.percentile(arr, pct_hi))


def _draw_circle(ax, center_rc, radius_px, color, lw=1.5):
    """Aggiunge un cerchio all'asse matplotlib."""
    ax.add_patch(plt.Circle(
        (center_rc[1], center_rc[0]), radius_px,
        color=color, fill=False, linewidth=lw))


# ==============================================================================
# FINESTRA SELEZIONE SLICE
# ==============================================================================

THUMB_SIZE    = 230
THUMB_COLS    = 6
MODULE_ORDER  = ["ctp682", "ctp714", "ctp515", "ctp712"]
# Distanze nominali dei moduli dal centro CTP682 (manuale pag. 10)
MODULE_OFFSETS_MM = {
    "ctp682":   0,
    "ctp714":  40,
    "ctp515":  80,
    "ctp712": 160,
}
MODULE_LABELS = {
    "ctp682": "CTP682 — Sensitometria & Geometria  (z=0mm)",
    "ctp714": "CTP714 — Risoluzione 30 lp  (z=+40mm)",
    "ctp515": "CTP515 — Low Contrast  (z=+80mm)",
    "ctp712": "CTP712 — Uniformità  (z=+160mm)",
}
MODULE_COLORS = {
    "ctp682": "#e63946",
    "ctp714": "#2a9d8f",
    "ctp515": "#e9c46a",
    "ctp712": "#457b9d",
}


def _make_thumb(
        sl,
        idx: int,
        assigned_module,
        size: int,
        module_colors,
        wl: float = None,
        ww: float = None
) -> Image.Image:
    """
    Genera thumbnail DICOM con:
      - Window/Level manuale o automatico
      - Badge modulo assegnato
      - Bordo colorato
      - Supporto mirror L-R
    """

    # ==========================================================
    # ARRAY
    # ==========================================================

    arr = sl.pixel_array.astype(np.float32)

    # Mirror solo VISIVO
    if getattr(sl, "needs_mirror", False):
        arr = np.fliplr(arr)

    # ==========================================================
    # WINDOW / LEVEL
    # ==========================================================

    if wl is not None and ww is not None and ww > 0:

        lo = wl - ww / 2.0
        hi = wl + ww / 2.0

    else:

        lo = np.percentile(arr, 2)
        hi = np.percentile(arr, 98)

        if (hi - lo) < 1.0:
            lo = float(arr.min())
            hi = float(arr.max()) + 1.0

    # ==========================================================
    # NORMALIZZAZIONE
    # ==========================================================

    norm = np.clip(
        (arr - lo) / (hi - lo),
        0.0,
        1.0
    )

    img8 = (norm * 255).astype(np.uint8)

    # ==========================================================
    # PIL IMAGE
    # ==========================================================

    img = (
        Image.fromarray(img8, mode="L")
        .resize((size, size), Image.LANCZOS)
        .convert("RGB")
    )

    draw = ImageDraw.Draw(img)

    # ==========================================================
    # INFO TESTUALI
    # ==========================================================

    line1 = f"#{idx}   z={sl.slice_location:.1f} mm"

    line2 = (
        f"[{sl.pixel_array.min():.0f}"
        f".."
        f"{sl.pixel_array.max():.0f}]"
    )

    # Background footer
    draw.rectangle(
        [0, size - 30, size, size],
        fill=(0, 0, 0)
    )

    draw.text(
        (4, size - 28),
        line1,
        fill=(255, 255, 255)
    )

    draw.text(
        (4, size - 15),
        line2,
        fill=(180, 180, 180)
    )

    # ==========================================================
    # BADGE MODULO
    # ==========================================================

    if assigned_module:

        c = module_colors.get(
            assigned_module,
            "#ffffff"
        )

        rgb = (
            int(c[1:3], 16),
            int(c[3:5], 16),
            int(c[5:7], 16)
        )

        # Bordo colorato
        for t in range(4):

            draw.rectangle(
                [t, t, size - 1 - t, size - 1 - t],
                outline=rgb
            )

        # Badge
        badge = assigned_module.upper()

        badge_w = len(badge) * 7 + 8

        draw.rectangle(
            [0, 0, badge_w, 16],
            fill=rgb
        )

        draw.text(
            (4, 2),
            badge,
            fill=(255, 255, 255)
        )

    # ==========================================================
    # INDICATORE MIRROR
    # ==========================================================

    if getattr(sl, "needs_mirror", False):

        draw.rectangle(
            [size - 42, 0, size, 16],
            fill=(180, 30, 30)
        )

        draw.text(
            (size - 38, 2),
            "MIR",
            fill=(255, 255, 255)
        )

    return img


class SliceSelectorWindow:
    """Finestra Tk per l'assegnazione delle slice ai 4 moduli del Catphan 700."""

    def __init__(
            self,
            root,
            slices,
            phantom_model="catphan700"
    ):

        self.root = root

        self.slices = slices

        # Normalizza phantom_model: "Catphan 600", "catphan 600", "Catphan600"
        # devono tutti dare "catphan600". Stessa cosa per il 700.
        # Senza .replace(" ", "") il ramo Catphan 600 non veniva mai preso
        # quando il chiamante passava "Catphan 600".
        self.phantom_model = str(phantom_model).lower().replace(" ", "")

        self.result: dict = {}

        self.current_module_idx = 0

        self._assignments: dict = {}

        # ==========================================================
        # CONFIGURAZIONE DINAMICA MODULI
        # ==========================================================
        # Le chiavi tecniche (ctpNNN) corrispondono ai nomi DEFINITIVI
        # dei moduli del manuale Catphan 600 (Phantom Laboratory):
        #   ctp404 — sensitometria + pixel spacing + slice geometry (4 wire ramps)
        #   ctp591 — point source bead (PSF/MTF) + slice thickness fini (bead ramps)
        #   ctp528 — high resolution: gauge 1-21 lp/mm + 2 bead per MTF
        #   ctp515 — low contrast (supra-slice + sub-slice)  [identico a 700]
        #   ctp486 — image uniformity                         [identico a 700]
        # Offset z (mm) dal manuale Catphan 600 con CTP404 come riferimento z=0:
        #   CTP404:   0   mm
        #   CTP591:  32.5 mm
        #   CTP528:  70   mm
        #   CTP515: 110   mm
        #   CTP486: 160   mm

        if self.phantom_model == "catphan600":

            self.module_order = [
                "ctp404",
                "ctp591",
                "ctp528",
                "ctp515",
                "ctp486",
            ]

            self.module_offsets_mm = {
                "ctp404":    0,
                "ctp591":   32.5,
                "ctp528":   70,
                "ctp515":  110,
                "ctp486":  160,
            }

            self.module_labels = {
                "ctp404": "CTP404 — Sensitometria & Geometria",
                "ctp591": "CTP591 — Slice Thickness (beads) & PSF",
                "ctp528": "CTP528 — Alta Risoluzione (MTF gauge)",
                "ctp515": "CTP515 — Low Contrast",
                "ctp486": "CTP486 — Uniformità",
            }

            self.module_colors = {
                "ctp404": "#e63946",
                "ctp591": "#2a9d8f",
                "ctp528": "#e9c46a",
                "ctp515": "#f4a261",
                "ctp486": "#457b9d",
            }

            self.root.title("Catphan 600 — Selezione moduli")

        else:

            self.module_order = [
                "ctp682",
                "ctp714",
                "ctp515",
                "ctp712",
            ]

            self.module_offsets_mm = {
                "ctp682":   0,
                "ctp714":  40,
                "ctp515":  80,
                "ctp712": 160,
            }

            self.module_labels = {
                "ctp682": "CTP682 — Sensitometria & Geometria",
                "ctp714": "CTP714 — Risoluzione",
                "ctp515": "CTP515 — Low Contrast",
                "ctp712": "CTP712 — Uniformità",
            }
            self.module_colors = {
            "ctp682": "#e63946",
            "ctp714": "#2a9d8f",
            "ctp515": "#e9c46a",
            "ctp712": "#457b9d",
            }

            self.root.title("Catphan 700 — Selezione moduli")

        # ==========================================================
        # WINDOW
        # ==========================================================

        self.root.resizable(True, True)

        self._wl = tk.DoubleVar(value=700)

        self._ww = tk.DoubleVar(value=1500)

        all_min = min(
            s.pixel_array.min()
            for s in slices
        )

        all_max = max(
            s.pixel_array.max()
            for s in slices
        )

        self._val_range = (
            float(all_min),
            float(all_max)
        )

        # ==========================================================
        # BUILD UI
        # ==========================================================

        self._build_ui()

        self.root.update_idletasks()

        self._refresh_grid()

    def _build_ui(self):
        # Header
        frm_h = tk.Frame(self.root, bg="#1e3a5f", pady=8)
        frm_h.pack(fill=tk.X)
        tk.Label(frm_h, text=f"Selezione slice {self.phantom_model.upper()}",
                 bg="#1e3a5f", fg="white",
                 font=("Segoe UI", 13, "bold")).pack(side=tk.LEFT, padx=12)

        # Istruzione
        self.frm_inst = tk.Frame(self.root, bg="#f0f4f8", pady=6)
        self.frm_inst.pack(fill=tk.X)
        self.lbl_inst = tk.Label(self.frm_inst, text="",
                                  bg="#f0f4f8", font=("Segoe UI", 11), anchor="w")
        self.lbl_inst.pack(side=tk.LEFT, padx=12)

        # Legenda moduli
        frm_leg = tk.Frame(self.root, bg="#ffffff", pady=4)
        frm_leg.pack(fill=tk.X)
        self.legend_labels = {}
        for mod in self.module_order:
            color = self.module_colors[mod]
            frm   = tk.Frame(frm_leg, bg="#ffffff")
            frm.pack(side=tk.LEFT, padx=8)
            tk.Label(frm, text="  ", bg=color, width=2).pack(side=tk.LEFT)
            lbl = tk.Label(frm, text=f"{mod.upper()}: —",
                           bg="#ffffff", font=("Segoe UI", 9))
            lbl.pack(side=tk.LEFT, padx=2)
            self.legend_labels[mod] = lbl

        # Banner warning CTP682 — inizialmente nascosto, mostrato da _check_682_slice
        self.frm_682_warn = tk.Frame(self.root, bg="#7f1d1d", pady=4)
        self.lbl_682_warn = tk.Label(
            self.frm_682_warn,
            text="",
            bg="#7f1d1d", fg="#fecaca",
            font=("Segoe UI", 9, "bold"),
            justify=tk.LEFT,
            anchor="w",
            wraplength=1000,
        )
        self.lbl_682_warn.pack(fill=tk.X, padx=12, pady=2)
        # Non fare pack() del frame qui — lo mostriamo solo se necessario

        # Barra Window Level / Window Width
        v_min, v_max = self._val_range
        frm_wl = tk.Frame(self.root, bg="#e8eef4", pady=5, padx=10)
        frm_wl.pack(fill=tk.X)

        tk.Label(frm_wl, text="Finestra di visualizzazione:",
                 bg="#e8eef4", font=("Segoe UI", 9, "bold"),
                 fg="#1e3a5f").pack(side=tk.LEFT, padx=(0, 12))

        tk.Label(frm_wl, text="WL:", bg="#e8eef4",
                 font=("Segoe UI", 9), fg="#334155").pack(side=tk.LEFT)
        tk.Label(frm_wl, textvariable=self._wl, width=6,
                 bg="#e8eef4", font=("Cascadia Code", 9, "bold"),
                 fg="#1e3a5f", anchor="e").pack(side=tk.LEFT, padx=(2, 4))
        tk.Scale(frm_wl, variable=self._wl,
                 from_=v_min, to=v_max, resolution=1,
                 orient=tk.HORIZONTAL, length=220,
                 bg="#e8eef4", highlightthickness=0, showvalue=False,
                 command=lambda _: self._refresh_grid()).pack(side=tk.LEFT, padx=(0, 16))

        tk.Label(frm_wl, text="WW:", bg="#e8eef4",
                 font=("Segoe UI", 9), fg="#334155").pack(side=tk.LEFT)
        tk.Label(frm_wl, textvariable=self._ww, width=6,
                 bg="#e8eef4", font=("Cascadia Code", 9, "bold"),
                 fg="#1e3a5f", anchor="e").pack(side=tk.LEFT, padx=(2, 4))
        tk.Scale(frm_wl, variable=self._ww,
                 from_=1, to=max(1, v_max - v_min), resolution=1,
                 orient=tk.HORIZONTAL, length=220,
                 bg="#e8eef4", highlightthickness=0, showvalue=False,
                 command=lambda _: self._refresh_grid()).pack(side=tk.LEFT, padx=(0, 16))

        tk.Button(frm_wl, text="Auto", font=("Segoe UI", 8),
                  bg="#64748b", fg="white", padx=6, pady=1,
                  command=self._reset_wl_ww).pack(side=tk.LEFT, padx=4)

        for label, wl, ww in [("Pin (def.)", 700, 1500), ("Tessuti", 40, 400), ("Polmone", -600, 1500), ("Osso", 400, 1500)]:
            tk.Button(frm_wl, text=label, font=("Segoe UI", 8),
                      bg="#1e3a5f", fg="white", padx=6, pady=1,
                      command=lambda wl=wl, ww=ww: self._apply_preset(wl, ww)
                      ).pack(side=tk.LEFT, padx=2)
        
        # Pulsante MIRROR per HeadFirst/FeetFirst
        # Mostra warning se rilevato FeetFirst
        patient_pos = self.slices[0].patient_position if self.slices else "HFS"
        mirror_needed = patient_pos.startswith("F")
        
        tk.Label(frm_wl, text="  │  ", bg="#e8eef4", fg="#94a3b8").pack(side=tk.LEFT)
        
        self._mirror_var = tk.BooleanVar(value=mirror_needed)
        mirror_btn = tk.Checkbutton(
            frm_wl, text="⇄ MIRROR L-R", variable=self._mirror_var,
            font=("Segoe UI", 8, "bold"),
            bg="#e8eef4", fg="#dc2626" if mirror_needed else "#334155",
            selectcolor="#fecaca" if mirror_needed else "#e8eef4",
            command=self._toggle_mirror
        )
        mirror_btn.pack(side=tk.LEFT, padx=4)
        
        if mirror_needed:
            tk.Label(frm_wl, text=f"⚠ {patient_pos} rilevato",
                    bg="#e8eef4", fg="#dc2626",
                    font=("Segoe UI", 7, "bold")).pack(side=tk.LEFT)

        # Canvas scrollabile
        frm_c = tk.Frame(self.root)
        frm_c.pack(fill=tk.BOTH, expand=True)
        self.canvas = tk.Canvas(frm_c, bg="#2d2d2d")
        sb_v = tk.Scrollbar(frm_c, orient=tk.VERTICAL,   command=self.canvas.yview)
        sb_h = tk.Scrollbar(frm_c, orient=tk.HORIZONTAL, command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=sb_v.set, xscrollcommand=sb_h.set)
        sb_v.pack(side=tk.RIGHT,  fill=tk.Y)
        sb_h.pack(side=tk.BOTTOM, fill=tk.X)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.frm_grid = tk.Frame(self.canvas, bg="#2d2d2d")
        self._cw = self.canvas.create_window((0, 0), window=self.frm_grid, anchor="nw")
        self.frm_grid.bind("<Configure>",
            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>",
            lambda e: self.canvas.itemconfig(self._cw, width=e.width))
        # bind_all propagherebbe l'evento a tutti i widget Tk anche dopo che
        # questa finestra è chiusa, causando TclError su canvas già distrutto.
        # Si usa bind sul canvas e sul frame interno: lo scroll funziona quando
        # il cursore è sopra di essi, che è l'unico caso utile.
        def _scroll_canvas(e):
            if self.canvas.winfo_exists():
                self.canvas.yview_scroll(-1 * (e.delta // 120), "units")
        self.canvas.bind("<MouseWheel>",   _scroll_canvas)
        self.frm_grid.bind("<MouseWheel>", _scroll_canvas)

        # Bottom bar
        frm_b = tk.Frame(self.root, bg="#f0f4f8", pady=6)
        frm_b.pack(fill=tk.X)
        self.btn_confirm = tk.Button(
            frm_b, text="Conferma e avvia analisi",
            font=("Segoe UI", 10, "bold"),
            bg="#1a7f3c", fg="white", state=tk.DISABLED,
            command=self._on_confirm, padx=12, pady=4)
        self.btn_confirm.pack(side=tk.RIGHT, padx=12)
        tk.Button(frm_b, text="Reset", font=("Segoe UI", 9),
                  bg="#b91c1c", fg="white",
                  command=self._on_reset, padx=8, pady=4).pack(side=tk.RIGHT, padx=4)
        self.btn_auto = tk.Button(
            frm_b, text="⚡ Auto-assegna dagli altri",
            font=("Segoe UI", 9, "bold"),
            bg="#1e3a5f", fg="white", state=tk.DISABLED,
            command=self._auto_assign, padx=10, pady=4)
        self.btn_auto.pack(side=tk.RIGHT, padx=8)
        self.lbl_status = tk.Label(frm_b, text="", bg="#f0f4f8",
                                    font=("Segoe UI", 9), fg="#555")
        self.lbl_status.pack(side=tk.LEFT, padx=12)

        self._update_instruction()

    def _reset_wl_ww(self):
        # Preset "Auto" → ricentra sui pin ad alta HU
        self._wl.set(700)
        self._ww.set(1500)
        self._refresh_grid()

    def _apply_preset(self, wl: float, ww: float):
        self._wl.set(wl)
        self._ww.set(ww)
        self._refresh_grid()
    
    def _toggle_mirror(self):
        """
        Attiva/disattiva mirror SOLO VISIVO.
        NON modifica permanentemente pixel_array.
        """

        mirror_on = self._mirror_var.get()

        for sl in self.slices:
            sl.needs_mirror = mirror_on

        self._refresh_grid()

    def _update_instruction(self):
        if self.current_module_idx < len(self.module_order):
            mod = self.module_order[self.current_module_idx]
            extra = ""
            if mod == self.module_order[0]:
                extra = "  →  poi usa ⚡ Auto-assegna per gli altri"
            self.lbl_inst.config(
                text=f"  Clicca sulla slice per  {self.module_labels[mod]}{extra}",
                fg=self.module_colors[mod])
        else:
            self.lbl_inst.config(
                text="  Tutti i moduli assegnati. Controlla e clicca 'Conferma'.",
                fg="#1a7f3c")
            self.btn_confirm.config(state=tk.NORMAL)

    def _refresh_grid(self):
        for w in self.frm_grid.winfo_children():
            w.destroy()
        self._photos = []

        for idx, sl in enumerate(self.slices):
            mod   = self._assignments.get(idx)
            thumb = _make_thumb(
                sl,
                idx,
                mod,
                THUMB_SIZE,
                self.module_colors,
                wl=self._wl.get(),
                ww=self._ww.get()
            )
            photo = ImageTk.PhotoImage(image=thumb, master=self.root) 
            self._photos.append(photo)

            row = idx // THUMB_COLS
            col = idx  % THUMB_COLS
            frm = tk.Frame(self.frm_grid, bg="#2d2d2d", padx=2, pady=2)
            frm.grid(row=row, column=col, padx=1, pady=1, sticky="nw")
            lbl = tk.Label(frm, image=photo, cursor="hand2", bg="#2d2d2d")
            lbl.image = photo 
            lbl.pack()
            lbl.bind("<Button-1>", lambda e, i=idx: self._assign(i))

        for mod in self.module_order:
            i = next((k for k, v in self._assignments.items() if v == mod), None)
            if i is not None:
                sl  = self.slices[i]
                txt = f"{mod.upper()}: #{i} z={sl.slice_location:.0f}mm"
            else:
                txt = f"{mod.upper()}: —"
            self.legend_labels[mod].config(text=txt)

        done = len(set(self._assignments.values()))
        self.lbl_status.config(text=f"Assegnati {done}/{len(self.module_order)} moduli")

    def _assign(self, slice_idx: int):
        if self.current_module_idx >= len(self.module_order):
            return
        mod = self.module_order[self.current_module_idx]
        self._assignments = {i: m for i, m in self._assignments.items() if m != mod}
        self._assignments[slice_idx] = mod
        self.current_module_idx += 1
        self._refresh_grid()
        self._update_instruction()
        # Dopo CTP682: controlla la slice e abilita Auto-assegna
        if mod == self.module_order[0]:
            self._check_682_slice(slice_idx)
            if hasattr(self, "btn_auto"):
                self.btn_auto.config(state=tk.NORMAL)

    def _check_682_slice(self, slice_idx: int):
        """
        Controlla se la slice assegnata a CTP682 è plausibile:
        deve contenere inserti ad alta HU (Teflon ~950 HU, Bone 50% ~680 HU).
        Mostra/nasconde il banner warning direttamente nella griglia di selezione.
        """
        sl = self.slices[slice_idx]
        arr = sl.pixel_array.astype(float)
        max_hu   = float(arr.max())
        n_high   = int((arr > 200).sum())    # pixel di materiali duri
        n_tissue = int(((arr > -100) & (arr < 200)).sum())  # corpo acrilico
        slice_ok = (max_hu > 500) and (n_high > 10) and (n_tissue > 500)

        if not slice_ok:
            msg = (
                f"⚠  ATTENZIONE: la slice CTP682 selezionata sembra sbagliata!  "
                f"HU max = {max_hu:.0f}  —  pixel >200 HU: {n_high}  —  "
                f"pixel corpo (-100..200 HU): {n_tissue}.  "
                f"Una slice CTP682 corretta deve contenere Teflon (>800 HU) e "
                f"Bone 50% (>600 HU). Scegli una slice più centrale del modulo sensitometrico."
            )
            self.lbl_682_warn.config(text=msg)
            # Mostra il banner subito sopra la barra WL/WW
            self.frm_682_warn.pack(fill=tk.X, after=self.frm_inst)
        else:
            # Slice OK → nascondi il banner se visibile
            self.frm_682_warn.pack_forget()

    def _auto_assign(self):
        """
        Partendo dalla slice CTP682 (z_ref), trova per ogni altro modulo
        la slice con z più vicino a z_ref + offset_nominale.
        Non sovrascrive assegnazioni manuali già presenti per quei moduli.
        Lascia il modulo CTP682 invariato.
        """
        ref_idx = next((i for i, m in self._assignments.items() if m == self.module_order[0]), None)
        if ref_idx is None:
            return
        z_ref = self.slices[ref_idx].slice_location

        # Alcune TC hanno SliceLocation con segno invertito rispetto alla
        # convenzione del manuale (z cresce verso il gantry, non verso i piedi).
        # Proviamo entrambi i segni e scegliamo quello che minimizza l'errore
        # totale su tutti i moduli.
        def _best_for_sign(sign):
            """Ritorna (total_error, assignments) per un dato segno degli offset."""
            total_err = 0.0
            asgn = {}
            for mod, offset in self.module_offsets_mm.items():
                if mod == self.module_order[0]:
                    continue
                z_target = z_ref + sign * offset

                # Con spessori di slice ≤ 2 mm l'errore di quantizzazione può
                # raggiungere 1 mm, spostando la selezione di una slice.
                # Cerchiamo la slice con |Δz| minimo; a parità di distanza
                # preferiamo la slice con z > z_target (più lontana dal gantry)
                # che corrisponde fisicamente al centro del modulo.
                best_i = min(
                    range(len(self.slices)),
                    key=lambda i: (
                        abs(self.slices[i].slice_location - z_target),
                        -(self.slices[i].slice_location - z_target) * sign
                    )
                )
                total_err += abs(self.slices[best_i].slice_location - z_target)
                asgn[mod] = best_i
            return total_err, asgn

        err_pos, asgn_pos = _best_for_sign(+1)
        err_neg, asgn_neg = _best_for_sign(-1)
        best_sign   = +1 if err_pos <= err_neg else -1
        best_assigns = asgn_pos if best_sign == +1 else asgn_neg
        if best_sign == -1:
            print("  [AUTO] Rilevato segno z invertito — uso offset negativi")

        assigned_count = 0
        for mod, offset in self.module_offsets_mm.items():
            if mod == self.module_order[0]:
                continue
            # Non sovrascrivere se già assegnato manualmente
            if any(m == mod for m in self._assignments.values()):
                continue
            best_idx   = best_assigns[mod]
            z_target   = z_ref + best_sign * offset
            self._assignments[best_idx] = mod
            assigned_count += 1
            print(f"  [AUTO] {mod}: slice #{best_idx}  "
                  f"z={self.slices[best_idx].slice_location:.1f}mm  "
                  f"(target z_ref{best_sign*offset:+.0f}={z_target:.1f}mm)")

        # Aggiorna current_module_idx al prossimo modulo non ancora assegnato
        assigned_mods = set(self._assignments.values())
        self.current_module_idx = next(
            (i for i, m in enumerate(self.module_order) if m not in assigned_mods),
            len(self.module_order)
        )
        self._refresh_grid()
        self._update_instruction()
        if assigned_count > 0:
            self.lbl_status.config(
                text=f"Auto-assegnati {assigned_count} moduli — puoi correggere cliccando",
                fg="#1e3a5f")

    def _on_reset(self):
        self._assignments       = {}
        self.current_module_idx = 0
        self.btn_confirm.config(state=tk.DISABLED)
        if hasattr(self, "btn_auto"):
            self.btn_auto.config(state=tk.DISABLED)
        # Nascondi il banner CTP682 al reset
        if hasattr(self, "frm_682_warn"):
            self.frm_682_warn.pack_forget()
        self._refresh_grid()
        self._update_instruction()

    def _on_confirm(self):
        for mod in self.module_order:
            i = next((k for k, v in self._assignments.items() if v == mod), None)
            if i is None:
                messagebox.showerror("Errore", f"Modulo {mod.upper()} non assegnato!")
                return
            self.result[mod] = self.slices[i]
        self.root.destroy()   # chiude il Toplevel → sblocca wait_window

def select_slices_interactively(
        slices,
        phantom_model="Catphan700",
        parent_root=None,
        pre_selected=None
) -> dict:
    """
    GUI selezione slice Catphan.

    Compatibile:
      - Catphan600
      - Catphan700

    Args:
        slices          : lista DicomSlice
        phantom_model   : "Catphan600" | "Catphan700"
        parent_root     : root Tk opzionale
        pre_selected    : dict modulo -> slice preassegnata
    """

    phantom_model = str(phantom_model).lower().replace(" ", "")

    # ==========================================================
    # ROOT
    # ==========================================================

    if parent_root is not None:

        root = parent_root

    else:

        root = init_tk_root()

    # ==========================================================
    # WINDOW
    # ==========================================================

    win = tk.Toplevel(root)

    win.geometry("1400x800")

    win.minsize(1400, 700)

    win.update()

    # ==========================================================
    # SELECTOR
    # ==========================================================

    sel = SliceSelectorWindow(
        win,
        slices,
        phantom_model=phantom_model
    )

    # ==========================================================
    # PRE-POPOLA ASSEGNAZIONI
    # ==========================================================

    if pre_selected:

        for mod, sl in pre_selected.items():

            try:

                idx = slices.index(sl)

                sel._assignments[idx] = mod

            except Exception:

                pass

        assigned_mods = set(
            sel._assignments.values()
        )

        sel.current_module_idx = next(
            (
                i for i, m
                in enumerate(sel.module_order)
                if m not in assigned_mods
            ),
            len(sel.module_order)
        )

        sel._refresh_grid()

        sel._update_instruction()

    # ==========================================================
    # WAIT
    # ==========================================================

    root.wait_window(win)

    # ==========================================================
    # VALIDAZIONE
    # ==========================================================

    if len(sel.result) == 0:

        print("[ERRORE] Nessuna slice selezionata")

        return {}

    # ==========================================================
    # LOG
    # ==========================================================

    print("")
    print("=" * 60)
    print("[ASSIGN] Selezione confermata")
    print("=" * 60)

    for mod, sl in sel.result.items():

        print(
            f"{mod:8s} | "
            f"z={sl.slice_location:.1f} mm | "
            f"{sl.filename}"
        )

    print("=" * 60)
    print("")

    return sel.result


# ==============================================================================
# CTP682: REVISIONE INTERATTIVA ROI + ANALISI
# ==============================================================================

class Ctp682RoiReviewWindow:
    """
    Finestra Tk per il posizionamento ROI CTP682.

    Modalità di click (radiobutton):
      ROI            — (default) sposta/aggiunge inserti sensitometria
      Collocazione   — click su area vuota → nuova ROI identificata da HU
      Rampa          — drag per disegnare ROI rettangolare sulla rampa 23°
      PSF/MTF        — click sui pin (bead 0.28mm o wire 0.05mm), tagging type

    Altri controlli:
      Slider "Rotazione"    → ruota tutto il gruppo ROI
      Drag centro CYAN      → trasla tutto il gruppo
      Drag ROI gialla       → sposta singola ROI
      Click destro ROI      → rimuove ROI
      Reset Densitometria   → azzera le ROI sensitometria
      Bottone "Auto"        → riallinea gli inserti al fantoccio
      Bottone "Calcola"     → conferma
    """

    _CENTER_HIT_PX = 18
    _ROI_HIT_PX    = 8

    _TABLE_COLS   = ("Nome", "Row", "Col", "Ang°", "Dist mm", "HU mis.", "Range HU", "Δ range")
    _TABLE_WIDTHS = (    90,    46,    46,     50,        58,        52,       52,     50)

    # Tipi di pin PSF disponibili
    _PSF_TYPES  = ["bead_0.28", "wire_0.05", "bead_0.18"]
    _PSF_COLORS = _ctp682.PSF_PIN_COLORS
    _PSF_LABELS = {"bead_0.28": "Bead 0.28mm", "wire_0.05": "Wire 0.05mm", "bead_0.18": "Bead 0.18mm"}

    def __init__(self, sl):
        self.sl   = sl
        self.arr  = sl.pixel_array
        self.ps   = sl.pixel_spacing_mm
        self.result = None

        self._center  = list(_ctp682.find_phantom_center(self.arr, self.ps))
        self._r_roi   = max(3, int(_ctp682.ROI_RADIUS_MM / self.ps))
        self._rot_deg = 0.0

        self._offsets   = []
        self.positions  = []
        self._drag_what = None
        self._drag_off  = (0.0, 0.0)

        # WL/WW interattivi (inizializzati dopo _build_ui)
        self._wl_val  = float(_ctp682.REVIEW_WL)
        self._ww_val  = float(_ctp682.REVIEW_WW)
        # Zoom: livello 1.0 = nessuno zoom; aumenta con scroll mouse
        self._zoom_scale  = 1.0
        self._zoom_center = None  # (col, row) in coordinate immagine

        # Ramp wire: rettangolo 2 click (angoli opposti), FWHM × 0.42
        self._ramp_rect_pts  = []   # list of (row, col) — max 2

        # Bead ramp: 2 rettangoli verticali (rampa1 + rampa2)
        self._bead_ramp_pts  = [[], []]   # [rampa1_pts, rampa2_pts]
        self._bead_ramp_sel  = 0          # indice rampa attiva (0 o 1)
        self._spacing_z_var  = None       # tk.StringVar

        # PSF: lista di dict {"rc": (row,col), "type": "bead_0.28"|"wire_0.05"|"bead_0.18"}
        self._psf_pins       = []
        self._psf_type_var   = None  # tk.StringVar per la selezione tipo PSF

        self._mode_var  = None  # tk.StringVar "roi"|"collocazione"|"ramp"|"bead_ramp"|"psf"

        self.win = _make_toplevel("CTP682 — Posizionamento ROI")
        self.win.resizable(True, True)
        self._build_ui()
        self._auto_place()
        self._propose_psf_pins()
        init_tk_root().wait_window(self.win)

    # ── Misure HU e assegnazione materiali ───────────────────────────────────

    def _measure_hu(self, row, col):
        mask = _ctp682._mask_circle(self.arr.shape, (row, col), self._r_roi)
        vals = self.arr[mask]
        return float(np.mean(vals)) if vals.size > 0 else 0.0

    def _compute_offsets(self):
        cy, cx = self._center
        self._offsets = [[p["row"] - cy, p["col"] - cx] for p in self.positions]

    def _apply_rotation(self, delta_deg):
        rad = math.radians(delta_deg)
        cos_r, sin_r = math.cos(rad), math.sin(rad)
        for i, (ro, co) in enumerate(self._offsets):
            self._offsets[i] = [cos_r * ro - sin_r * co,
                                 sin_r * ro + cos_r * co]
        cy, cx = self._center
        for p, (ro, co) in zip(self.positions, self._offsets):
            p["row"]     = int(round(cy + ro))
            p["col"]     = int(round(cx + co))
            p["mean_hu"] = self._measure_hu(p["row"], p["col"])

    def _auto_place(self):
        layout = _ctp682.locate_ctp682_rois(self.arr, self._center, self.ps, self.sl.is_hu)
        self._layout_positions = layout["inserts"]
        self._water_position = layout["water"]
        self._psf_suggestions = layout["pins"]
        self.positions = [self._measured_position(pos) for pos in self._layout_positions]
        if self._water_var.get() and self._water_position:
            self.positions.append(self._measured_position(self._water_position))
        if self._water_position is None:
            self._water_var.set(False)
        self._water_checkbox.config(state=tk.NORMAL if self._water_position else tk.DISABLED)
        self._compute_offsets()
        self._rot_deg = 0.0
        self._rot_var.set(0.0)
        self._rot_lbl.config(text="0.0°")

    def _measured_position(self, pos):
        return {**pos, "mean_hu": self._measure_hu(pos["row"], pos["col"])}

    def _toggle_water(self):
        self.positions = [pos for pos in self.positions if pos["name"] != "Water"]
        if self._water_var.get() and self._water_position:
            self.positions.append(self._measured_position(self._water_position))
        self._compute_offsets()
        self._draw()

    def _propose_psf_pins(self):
        self._psf_pins = [dict(pin) for pin in self._psf_suggestions]
        self._draw()

    def _build_ui(self):
        from matplotlib.figure import Figure as MplFigure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

        frm_top = tk.Frame(self.win, bg="#1e3a5f", pady=4)
        frm_top.pack(fill=tk.X)
        tk.Label(frm_top,
                 text="Drag CYAN=trasla  |  Slider=ruota  |  "
                      "Drag ROI=sposta  |  Click dx=rimuovi",
                 bg="#1e3a5f", fg="white", font=("Segoe UI", 9)
                 ).pack(side=tk.LEFT, padx=8)
        self._lbl_count = tk.Label(frm_top, text="0/11",
                                    bg="#1e3a5f", fg="#facc15",
                                    font=("Segoe UI", 10, "bold"))
        self._lbl_count.pack(side=tk.RIGHT, padx=12)
        self._hu_profile = _ctp682.DEFAULT_HU_PROFILE
        self._hu_profile_label = tk.StringVar(value=_ctp682.HU_PROFILE_LABELS[self._hu_profile])
        tk.OptionMenu(frm_top, self._hu_profile_label, *_ctp682.HU_PROFILE_LABELS.values(),
                      command=self._change_hu_profile).pack(side=tk.RIGHT, padx=8)

        # ── Selezione modalità click ───────────────────────────────────────────
        frm_mode = tk.Frame(self.win, bg="#0f172a", pady=4)
        frm_mode.pack(fill=tk.X)
        tk.Label(frm_mode, text="Modalità:",
                 bg="#0f172a", fg="#94a3b8",
                 font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=8)
        self._mode_var = tk.StringVar(value="roi")
        modes = [
            ("roi",          "ROI sensitometria",         "#facc15"),
            ("collocazione", "Collocazione manuale",      "#38bdf8"),
            ("ramp",         "Ramp wire (rect)",          "#a3e635"),
            ("bead_ramp",    "Bead Ramp (2 rect vert.)",  "#fb923c"),
            ("psf",          "PSF / MTF",                 "#e879f9"),
        ]
        for val, label, color in modes:
            tk.Radiobutton(
                frm_mode, text=label, variable=self._mode_var, value=val,
                bg="#0f172a", fg=color, selectcolor="#1e293b",
                activebackground="#0f172a", activeforeground=color,
                font=("Segoe UI", 9),
                command=self._on_mode_change
            ).pack(side=tk.LEFT, padx=10)

        self._psf_type_var = tk.StringVar(value="bead_0.28")

        # Label istruzione modalità corrente
        self._lbl_mode_inst = tk.Label(
            frm_mode, text="", bg="#0f172a", fg="#94a3b8",
            font=("Segoe UI", 8, "italic"))
        self._lbl_mode_inst.pack(side=tk.RIGHT, padx=12)

        # ── Sotto-barra Bead Ramp (creata ma non packed — _on_mode_change la mostra) ──
        self._frm_bead_ramp = tk.Frame(self.win, bg="#431407", pady=3)
        self._bead_ramp_sel_var = tk.IntVar(value=0)
        tk.Label(self._frm_bead_ramp, text="Bead Ramp:",
                 bg="#431407", fg="#fb923c",
                 font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=8)
        # Spacing fisso per tipo: R1=1mm (grossolana), R2=0.25mm (fine) — dal manuale
        for i, lbl in enumerate(["Rampa 1 — grossolana (1 mm)", "Rampa 2 — fine (0.25 mm)"]):
            tk.Radiobutton(
                self._frm_bead_ramp, text=lbl,
                variable=self._bead_ramp_sel_var, value=i,
                bg="#431407", fg="#fb923c", selectcolor="#7c2d12",
                activebackground="#431407", font=("Segoe UI", 9),
                command=lambda: setattr(self, "_bead_ramp_sel",
                                        self._bead_ramp_sel_var.get())
            ).pack(side=tk.LEFT, padx=8)
        tk.Button(self._frm_bead_ramp, text="Reset Bead Ramp",
                  bg="#431407", fg="#fb923c",
                  command=lambda: [self._bead_ramp_pts[0].clear(),
                                   self._bead_ramp_pts[1].clear(),
                                   self._draw()]
                  ).pack(side=tk.RIGHT, padx=8)

        # ── Sotto-barra PSF: selettore tipo pin + Reset PSF ──────────────────
        self._frm_psf_type = tk.Frame(self.win, bg="#1e1b4b", pady=3)
        tk.Label(self._frm_psf_type, text="Tipo pin:",
                 bg="#1e1b4b", fg="#e879f9",
                 font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(8, 2))
        for val, label in self._PSF_LABELS.items():
            tk.Radiobutton(
                self._frm_psf_type, text=label,
                variable=self._psf_type_var, value=val,
                bg="#1e1b4b", fg=self._PSF_COLORS[val],
                selectcolor="#312e81", activebackground="#1e1b4b",
                font=("Segoe UI", 9),
            ).pack(side=tk.LEFT, padx=6)
        tk.Button(self._frm_psf_type, text="Proponi pin",
                  command=self._propose_psf_pins).pack(side=tk.RIGHT, padx=8)
        tk.Button(self._frm_psf_type, text="Reset PSF", width=9,
                  fg="#e879f9", bg="#1e1b4b",
                  command=lambda: [self._psf_pins.clear(), self._draw()]
                  ).pack(side=tk.RIGHT, padx=8)

        # ── Pulsanti azione ────────────────────────────────────────────────────
        frm_btn = tk.Frame(self.win)
        frm_btn.pack(fill=tk.X, pady=2)
        self._water_var = tk.BooleanVar(value=False)
        self._water_checkbox = tk.Checkbutton(
            frm_btn, text="Misura fiala riempita d’acqua",
            variable=self._water_var, command=self._toggle_water)
        self._water_checkbox.pack(side=tk.LEFT, padx=8)
        tk.Button(frm_btn, text="✔  Calcola", width=14,
                  bg="#1a7f3c", fg="white", font=("Segoe UI", 10, "bold"),
                  command=self._on_confirm).pack(side=tk.LEFT, padx=8)
        tk.Button(frm_btn, text="⟳  Auto ROI", width=11,
                  command=lambda: [self._auto_place(), self._draw()]
                  ).pack(side=tk.LEFT, padx=4)
        tk.Button(frm_btn, text="Reset Densitometria", width=18,
                  fg="#facc15", bg="#1e293b",
                  command=self._reset_densitometria).pack(side=tk.LEFT, padx=4)
        tk.Button(frm_btn, text="Reset Ramp", width=10, fg="#a3e635",
                  command=self._reset_ramp).pack(side=tk.LEFT, padx=2)
        tk.Button(frm_btn, text="✖  Annulla", width=10,
                  bg="#b91c1c", fg="white",
                  command=self._on_cancel).pack(side=tk.RIGHT, padx=8)

        # ── Layout principale ──────────────────────────────────────────────────
        frm_main = tk.Frame(self.win)
        frm_main.pack(fill=tk.BOTH, expand=True)

        self.fig = MplFigure(figsize=(7, 7))
        self.fig.patch.set_facecolor("#111827")
        self.ax  = self.fig.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.fig, master=frm_main)
        self.canvas.get_tk_widget().pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.canvas.mpl_connect("button_press_event",   self._on_press)
        self.canvas.mpl_connect("motion_notify_event",  self._on_motion)
        self.canvas.mpl_connect("button_release_event", self._on_release)
        self.canvas.mpl_connect("scroll_event",         self._on_scroll)

        frm_tbl = tk.Frame(frm_main, bg="#111827", width=460)
        frm_tbl.pack(side=tk.RIGHT, fill=tk.Y, padx=(2, 4), pady=2)
        frm_tbl.pack_propagate(False)

        tk.Label(frm_tbl, text="Coordinate ROI",
                 bg="#1e3a5f", fg="white",
                 font=("Segoe UI", 9, "bold")).pack(fill=tk.X, pady=(0, 2))

        frm_head = tk.Frame(frm_tbl, bg="#1e3a5f")
        frm_head.pack(fill=tk.X)
        for col, w in zip(self._TABLE_COLS, self._TABLE_WIDTHS):
            tk.Label(frm_head, text=col, bg="#1e3a5f", fg="#cbd5e1",
                     font=("Cascadia Code", 8, "bold"), anchor="center",
                     width=w // 8
                     ).pack(side=tk.LEFT, ipadx=1, ipady=2, padx=1)

        self._frm_rows = tk.Frame(frm_tbl, bg="#111827")
        self._frm_rows.pack(fill=tk.BOTH, expand=True)

        self._lbl_center = tk.Label(frm_tbl, text="Centro: —",
                                     bg="#111827", fg="#94a3b8",
                                     font=("Cascadia Code", 8))
        self._lbl_center.pack(side=tk.BOTTOM, pady=4, fill=tk.X)

        # ── Slider WL / WW / Zoom ──────────────────────────────────────────────
        frm_wlww = tk.Frame(self.win, bg="#1e293b")
        frm_wlww.pack(fill=tk.X, pady=1, padx=8)
        v_min = float(self.arr.min())
        v_max = float(self.arr.max())
        self._wl_var  = tk.DoubleVar(value=self._wl_val)
        self._ww_var  = tk.DoubleVar(value=self._ww_val)
        self._zoom_var = tk.DoubleVar(value=1.0)

        def _on_wlww(_=None):
            self._wl_val     = self._wl_var.get()
            self._ww_val     = self._ww_var.get()
            self._zoom_scale = self._zoom_var.get()
            self._lbl_wlww.config(
                text=f"WL={int(self._wl_val)}  WW={int(self._ww_val)}  "
                     f"Z={self._zoom_scale:.1f}×")
            self._draw()

        for txt, var, lo, hi, res_val in [
            ("WL:", self._wl_var,  v_min, v_max,              1),
            ("WW:", self._ww_var,  1,     max(1,v_max-v_min), 1),
            ("Z:",  self._zoom_var, 1.0,  8.0,                0.1),
        ]:
            tk.Label(frm_wlww, text=txt, bg="#1e293b", fg="#94a3b8",
                     font=("Segoe UI", 8)).pack(side=tk.LEFT)
            tk.Scale(frm_wlww, variable=var, from_=lo, to=hi,
                     resolution=res_val, orient=tk.HORIZONTAL, length=120,
                     showvalue=False, bg="#1e293b", highlightthickness=0,
                     troughcolor="#334155", sliderrelief="flat",
                     command=_on_wlww
                     ).pack(side=tk.LEFT, padx=(0, 6))

        self._lbl_wlww = tk.Label(
            frm_wlww,
            text=f"WL={int(self._wl_val)}  WW={int(self._ww_val)}  Z=1.0×",
            bg="#1e293b", fg="#e2e8f0", font=("Cascadia Code", 8))
        self._lbl_wlww.pack(side=tk.LEFT, padx=6)
        tk.Button(frm_wlww, text="Reset W/Z", font=("Segoe UI", 8),
                  bg="#475569", fg="white", padx=4,
                  command=lambda: [
                      self._wl_var.set(float(_ctp682.REVIEW_WL)),
                      self._ww_var.set(float(_ctp682.REVIEW_WW)),
                      self._zoom_var.set(1.0),
                  ]).pack(side=tk.LEFT, padx=4)

        frm_sl = tk.Frame(self.win)
        frm_sl.pack(fill=tk.X, pady=2, padx=8)
        tk.Label(frm_sl, text="Rotazione:").pack(side=tk.LEFT)
        self._rot_var = tk.DoubleVar(value=0.0)
        self._rot_lbl = tk.Label(frm_sl, text="0.0°", width=7)
        self._rot_lbl.pack(side=tk.RIGHT)
        tk.Scale(frm_sl, from_=-180, to=180, resolution=0.5,
                 orient=tk.HORIZONTAL, variable=self._rot_var,
                 command=self._on_rot_slider, showvalue=False
                 ).pack(fill=tk.X, expand=True, side=tk.LEFT, padx=4)

        self._on_mode_change()  # aggiorna istruzione iniziale

    def _on_mode_change(self):
        mode = self._mode_var.get() if self._mode_var else "roi"
        sel = self._bead_ramp_sel if hasattr(self, "_bead_ramp_sel") else 0
        n1 = len(self._bead_ramp_pts[0]) if hasattr(self, "_bead_ramp_pts") else 0
        n2 = len(self._bead_ramp_pts[1]) if hasattr(self, "_bead_ramp_pts") else 0
        instructions = {
            "roi"         : "Drag ROI = sposta  |  Click dx = rimuovi",
            "collocazione": "Click su area vuota = aggiungi ROI identificata da HU",
            "ramp"        : f"Click 1° angolo, poi 2° angolo del rettangolo wire ramp  "
                            f"({len(self._ramp_rect_pts)}/2 indicati)",
            "bead_ramp"   : f"Seleziona Rampa 1 o 2, poi clicca 2 angoli del rettangolo verticale  "
                            f"(R1:{n1}/2  R2:{n2}/2)",
            "psf"         : f"Click su pin (bead/wire) — seleziona tipo nella barra sotto  "
                            f"({len(self._psf_pins)} pin indicati)",
        }
        if hasattr(self, "_lbl_mode_inst"):
            self._lbl_mode_inst.config(text=instructions.get(mode, ""))
        # Mostra/nasconde sotto-barre
        if hasattr(self, "_frm_bead_ramp"):
            if mode == "bead_ramp":
                self._frm_bead_ramp.pack(fill=tk.X)
            else:
                self._frm_bead_ramp.pack_forget()
        if hasattr(self, "_frm_psf_type"):
            if mode == "psf":
                self._frm_psf_type.pack(fill=tk.X)
            else:
                self._frm_psf_type.pack_forget()

    def _on_rot_slider(self, val):
        new_deg = float(val)
        delta   = new_deg - self._rot_deg
        self._rot_deg = new_deg
        self._rot_lbl.config(text=f"{new_deg:.1f}°")
        self._apply_rotation(delta)
        self._draw()

    # ── Draw ──────────────────────────────────────────────────────────────────

    def _draw(self):
        from matplotlib.patches import Circle, Rectangle

        lo = self._wl_val - self._ww_val / 2
        hi = self._wl_val + self._ww_val / 2

        self.ax.clear()

        # Zoom: restringe i limiti dell'asse attorno al centro zoom
        h, w = self.arr.shape
        if self._zoom_scale > 1.01 and self._zoom_center is not None:
            zc, zr = self._zoom_center  # col, row
            half_w = w / (2 * self._zoom_scale)
            half_h = h / (2 * self._zoom_scale)
            x0 = max(0, zc - half_w); x1 = min(w, zc + half_w)
            y0 = max(0, zr - half_h); y1 = min(h, zr + half_h)
        else:
            x0, x1, y0, y1 = 0, w, 0, h

        self.ax.imshow(self.arr, cmap="gray", vmin=lo, vmax=hi, origin="upper",
                       extent=[0, w, h, 0])
        self.ax.set_xlim(x0, x1)
        self.ax.set_ylim(y1, y0)

        cy, cx = self._center
        r_ph   = _ctp682.PHANTOM_RADIUS_MM / self.ps
        self.ax.add_patch(Circle((cx, cy), r_ph,
            color="cyan", fill=False, lw=1.5, ls="--", alpha=0.5))
        self.ax.add_patch(Circle((cx, cy), self._CENTER_HIT_PX,
            color="cyan", fill=False, lw=1, ls=":", alpha=0.6))
        self.ax.plot(cx, cy, "+c", ms=14, lw=2)

        # ROI sensitometria
        for pos in self.positions:
            r, c    = int(round(pos["row"])), int(round(pos["col"]))
            rpx     = pos["radius_px"]
            hu      = pos["mean_hu"]
            nom, hu_lo, hu_hi = _ctp682.HU_PROFILES[self._hu_profile][pos["name"]]
            delta = _ctp682.delta_to_hu_range(hu, hu_lo, hu_hi) if self.sl.is_hu else None
            ok = delta == 0 if self.sl.is_hu else None
            color = "#22c55e" if ok is True else "#ef4444" if ok is False else "#60a5fa"
            dist_mm = math.hypot(r - cy, c - cx) * self.ps
            ang_deg = math.degrees(math.atan2(-(r - cy), c - cx)) % 360
            self.ax.add_patch(Circle((c, r), rpx, color=color, fill=False, lw=2.0))
            self.ax.text(c, r - rpx - 3, pos["name"],
                color=color, fontsize=7, ha="center", va="bottom",
                fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.1", fc="#00000099", ec="none"))
            self.ax.text(c, r,
                f"{hu:.1f} / {nom:.1f}\nΔ range {_ctp682.format_hu_range_delta(delta)}",
                color="#aaffaa", fontsize=5.5, ha="center", va="center",
                bbox=dict(boxstyle="round,pad=0.1", fc="#00000077", ec="none"))
            self.ax.text(c, r + rpx + 3,
                f"r={r} c={c}\n{dist_mm:.1f}mm {ang_deg:.0f}\u00b0",
                color="#93c5fd", fontsize=5.5, ha="center", va="top",
                bbox=dict(boxstyle="round,pad=0.1", fc="#00000088", ec="none"))

        # Rettangoli bead ramp — spacing fisso per tipo (R1=1mm, R2=0.25mm)
        bead_colors   = ["#fb923c", "#fcd34d"]
        bead_spacings = [1.00, 0.25]   # mm — dal manuale Catphan 700
        for ri, (pts, color, spacing_z) in enumerate(
                zip(self._bead_ramp_pts, bead_colors, bead_spacings)):
            if len(pts) == 1:
                pr, pc = pts[0]
                self.ax.plot(pc, pr, "s", ms=8, color=color)
                self.ax.text(pc + 6, pr - 6, f"Bead Ramp {ri+1} — P1",
                    color=color, fontsize=7, fontweight="bold")
            elif len(pts) == 2:
                (r0, c0), (r1, c1) = pts
                r_min, r_max = min(r0, r1), max(r0, r1)
                c_min, c_max = min(c0, c1), max(c0, c1)
                rect_h = (r_max - r_min) * self.ps
                self.ax.add_patch(Rectangle(
                    (c_min, r_min), c_max - c_min, r_max - r_min,
                    color=color, fill=False, lw=2.5, ls="-"))
                try:
                    bd = _ctp682.measure_thickness_from_bead_ramps(
                        self.arr, list(pts), list(pts),
                        self.ps, spacing_z, self.sl.slice_thickness_mm)
                    th  = bd.get("ramp1_thickness", 0.0)
                    np_ = bd.get("ramp1_n_peaks", 0)
                    th_str = (f"Bead Ramp {ri+1} — Z={th:.2f}mm ({np_} picchi)"
                              if th > 0 else f"Bead Ramp {ri+1} — nessun picco")
                except Exception:
                    th_str = f"Bead Ramp {ri+1}"
                # Etichetta spostata a destra del rettangolo, non sopra
                self.ax.text(c_max + 6, (r_min + r_max) / 2, th_str,
                    color=color, fontsize=7, ha="left", va="center",
                    bbox=dict(boxstyle="round,pad=0.15", fc="#00000099", ec="none"))

        # Rettangolo ramp wire — con spessore live
        if len(self._ramp_rect_pts) == 1:
            pr, pc = self._ramp_rect_pts[0]
            self.ax.plot(pc, pr, "D", ms=8, color="#a3e635")
            self.ax.text(pc + 6, pr - 6, "Wire R1",
                color="#a3e635", fontsize=8, fontweight="bold")
        elif len(self._ramp_rect_pts) == 2:
            (r0, c0), (r1, c1) = self._ramp_rect_pts
            r_min, r_max = min(r0, r1), max(r0, r1)
            c_min, c_max = min(c0, c1), max(c0, c1)
            self.ax.add_patch(Rectangle(
                (c_min, r_min), c_max - c_min, r_max - r_min,
                color="#a3e635", fill=False, lw=2, ls="-"))
            try:
                th_live = _ctp682.measure_thickness_from_rect(
                    self.arr, self._ramp_rect_pts, self.ps, self.sl.slice_thickness_mm)
                th_str = f"Ramp wire — Z={th_live:.2f}mm"
            except Exception:
                th_str = f"Ramp wire {(c_max-c_min)*self.ps:.1f}×{(r_max-r_min)*self.ps:.1f}mm"
            self.ax.text((c_min + c_max) / 2, r_min - 4, th_str,
                color="#a3e635", fontsize=7, ha="center",
                bbox=dict(boxstyle="round,pad=0.15", fc="#00000099", ec="none"))

        # Pin PSF — tipo visibile direttamente nell'immagine
        for i, pin in enumerate(self._psf_pins):
            pr, pc   = pin["rc"]
            ptype    = pin.get("type", "bead_0.28")
            color    = self._PSF_COLORS.get(ptype, "#e879f9")
            label    = self._PSF_LABELS.get(ptype, ptype)
            r_px = _ctp682.draw_psf_roi(self.ax, (pr, pc), self.ps, ptype)
            self.ax.text(pc + r_px + 3, pr, f"PSF{i+1} " + label,
                color=color, fontsize=6.5, fontweight="bold",
                va="center", ha="left",
                bbox=dict(boxstyle="round,pad=0.2", fc="#000000bb", ec=color, lw=0.8))

        n = len(self.positions)
        ramp_str = (f"Ramp: {len(self._ramp_rect_pts)}/2 angoli"
                    if self._ramp_rect_pts else "Ramp: —")
        psf_str  = f"PSF: {len(self._psf_pins)} pin"
        self._lbl_count.config(text=f"{n}/11")
        self.ax.set_title(
            f"Centro: row={int(cy)} col={int(cx)}  |  "
            f"Rot={self._rot_deg:.1f}\u00b0  |  [{n}/11 ROI]  "
            f"{ramp_str}  {psf_str}",
            fontsize=7.5, color="white", pad=3)
        self.ax.set_facecolor("#111827")
        self.ax.axis("off")
        self.fig.tight_layout(pad=0.2)
        self.canvas.draw()
        self._refresh_table()
        self._on_mode_change()  # aggiorna istruzione

    # ── Mouse ─────────────────────────────────────────────────────────────────

    def _roi_at(self, xd, yd):
        for i, pos in enumerate(self.positions):
            if math.hypot(xd - pos["col"], yd - pos["row"]) <= pos["radius_px"] + self._ROI_HIT_PX:
                return i
        return None

    def _on_press(self, event):
        if event.inaxes is None or event.xdata is None:
            return
        xd, yd = event.xdata, event.ydata
        mode   = self._mode_var.get() if self._mode_var else "roi"

        # ── Modalità Bead Ramp ────────────────────────────────────────────────
        if mode == "bead_ramp":
            ri = self._bead_ramp_sel if hasattr(self, "_bead_ramp_sel") else 0
            if event.button == 1:
                if len(self._bead_ramp_pts[ri]) < 2:
                    self._bead_ramp_pts[ri].append(
                        (int(round(yd)), int(round(xd))))
                    self._draw()
            elif event.button == 3 and self._bead_ramp_pts[ri]:
                self._bead_ramp_pts[ri].pop()
                self._draw()
            return

        # ── Modalità Rampa wire ───────────────────────────────────────────────
        if mode == "ramp":
            if event.button == 1:
                if len(self._ramp_rect_pts) < 2:
                    self._ramp_rect_pts.append((int(round(yd)), int(round(xd))))
                    self._draw()
            elif event.button == 3 and self._ramp_rect_pts:
                self._ramp_rect_pts.pop()
                self._draw()
            return

        # ── Modalità PSF ──────────────────────────────────────────────────────
        if mode == "psf":
            if event.button == 1:
                ptype = self._psf_type_var.get() if self._psf_type_var else "bead_0.28"
                self._psf_pins = [pin for pin in self._psf_pins if pin["type"] != ptype]
                self._psf_pins.append({
                    "rc"  : (int(round(yd)), int(round(xd))),
                    "type": ptype,
                })
                self._draw()
            elif event.button == 3 and self._psf_pins:
                nearest = min(self._psf_pins, key=lambda pin: math.hypot(pin["rc"][0] - yd, pin["rc"][1] - xd))
                if math.hypot(nearest["rc"][0] - yd, nearest["rc"][1] - xd) * self.ps <= _ctp682.PSF_ROI_HALF_MM:
                    self._psf_pins.remove(nearest)
                self._draw()
            return

        # ── Modalità Collocazione manuale ─────────────────────────────────────
        # Ripristina l’inserto più vicino alla posizione registrata.
        if mode == "collocazione":
            if event.button == 1:
                used = {pos["name"] for pos in self.positions}
                nearest = min((pos for pos in self._layout_positions if pos["name"] not in used),
                              key=lambda pos: math.hypot(pos["row"] - yd, pos["col"] - xd),
                              default=None)
                if nearest and math.hypot(nearest["row"] - yd, nearest["col"] - xd) * self.ps <= 8:
                    pos = {**nearest, "row": int(round(yd)), "col": int(round(xd))}
                    self.positions.append(self._measured_position(pos))
                    self._compute_offsets()
                    self._draw()
            elif event.button == 3:
                idx = self._roi_at(xd, yd)
                if idx is not None:
                    self.positions.pop(idx)
                    self._compute_offsets()
                    self._draw()
            return

        # ── Modalità ROI (default) ────────────────────────────────────────────
        if event.button == 3:
            idx = self._roi_at(xd, yd)
            if idx is not None:
                self.positions.pop(idx)
                self._compute_offsets()
                self._draw()
            return

        cy, cx = self._center
        if math.hypot(xd - cx, yd - cy) <= self._CENTER_HIT_PX:
            self._drag_what = "center"
            self._drag_off  = (xd - cx, yd - cy)
        else:
            idx = self._roi_at(xd, yd)
            if idx is not None:
                self._drag_what = idx
                pos = self.positions[idx]
                self._drag_off = (xd - pos["col"], yd - pos["row"])

    def _on_motion(self, event):
        if self._drag_what is None or event.xdata is None:
            return
        xd, yd = event.xdata, event.ydata

        if self._drag_what == "center":
            old_cy, old_cx = self._center
            new_cx = xd - self._drag_off[0]
            new_cy = yd - self._drag_off[1]
            d_r = new_cy - old_cy
            d_c = new_cx - old_cx
            self._center = [new_cy, new_cx]
            for pos in self.positions:
                pos["row"] = int(round(pos["row"] + d_r))
                pos["col"] = int(round(pos["col"] + d_c))
        else:
            pos = self.positions[self._drag_what]
            pos["col"]     = int(round(xd - self._drag_off[0]))
            pos["row"]     = int(round(yd - self._drag_off[1]))
            pos["mean_hu"] = self._measure_hu(pos["row"], pos["col"])
            self._compute_offsets()

        self._draw()

    def _on_release(self, event):
        self._drag_what = None

    def _reset_ramp(self):
        """Azzera sia la ramp wire che entrambe le bead ramp."""
        self._ramp_rect_pts = []
        self._bead_ramp_pts = [[], []]
        self._draw()

    def _on_scroll(self, event):
        """Zoom con rotellina del mouse."""
        if event.xdata is None or event.ydata is None:
            return
        factor = 1.2 if event.button == "up" else (1 / 1.2)
        new_zoom = max(1.0, min(8.0, self._zoom_scale * factor))
        self._zoom_scale  = new_zoom
        self._zoom_center = (event.xdata, event.ydata)
        if hasattr(self, "_zoom_var"):
            self._zoom_var.set(round(new_zoom, 2))
        self._draw()

    def _reset_densitometria(self):
        """Azzera solo le ROI sensitometria (lascia ramp e PSF invariati)."""
        self.positions = []
        self._offsets  = []
        self._water_var.set(False)
        self._draw()

    def _on_confirm(self):
        ramp_rect = (self._ramp_rect_pts
                     if len(self._ramp_rect_pts) == 2 else None)

        bead_ramps = None
        r1_pts = self._bead_ramp_pts[0]
        r2_pts = self._bead_ramp_pts[1]
        # Spacing fisso dal manuale: R1 grossolana=1mm, R2 fine=0.25mm
        if len(r1_pts) == 2 and len(r2_pts) == 2:
            bead_ramps = {
                "rect1"        : list(r1_pts),
                "rect2"        : list(r2_pts),
                "spacing_r1_mm": 1.00,
                "spacing_r2_mm": 0.25,
            }
        elif len(r1_pts) == 2:
            bead_ramps = {
                "rect1"        : list(r1_pts),
                "spacing_r1_mm": 1.00,
            }
        elif len(r2_pts) == 2:
            bead_ramps = {
                "rect2"        : list(r2_pts),
                "spacing_r2_mm": 0.25,
            }

        self.result = {
            "positions"  : [dict(p) for p in self.positions],
            "hu_profile" : self._hu_profile,
            "ramp_rect"  : ramp_rect,
            "bead_ramps" : bead_ramps,
            "psf_pins"   : list(self._psf_pins),
        }
        self.win.destroy()

    def _on_reset(self):
        self.positions       = []
        self._offsets        = []
        self._ramp_rect_pts  = []
        self._bead_ramp_pts  = [[], []]
        self._psf_pins       = []
        self._water_var.set(False)
        self._draw()

    def _on_cancel(self):
        self.result = None
        self.win.destroy()

    def _change_hu_profile(self, label):
        self._hu_profile = next(key for key, name in _ctp682.HU_PROFILE_LABELS.items() if name == label)
        self._draw()

    def _refresh_table(self):
        """Ricostruisce le righe della tabella laterale con i valori aggiornati."""
        for w in self._frm_rows.winfo_children():
            w.destroy()

        cy, cx = self._center
        self._lbl_center.config(
            text=f"Centro: row={int(cy)}  col={int(cx)}  ps={self.ps:.4f} mm/px")

        # Ordina per angolo crescente per leggibilita'
        positions_sorted = sorted(
            self.positions,
            key=lambda p: math.degrees(math.atan2(-(p["row"] - cy), p["col"] - cx)) % 360
        )

        BG_EVEN = "#1e293b"
        BG_ODD  = "#0f172a"

        for i, pos in enumerate(positions_sorted):
            r, c    = pos["row"], pos["col"]
            hu      = pos["mean_hu"]
            _, hu_lo, hu_hi = _ctp682.HU_PROFILES[self._hu_profile][pos["name"]]
            delta = _ctp682.delta_to_hu_range(hu, hu_lo, hu_hi) if self.sl.is_hu else None
            ok = delta == 0 if self.sl.is_hu else None
            dist_mm = math.hypot(r - cy, c - cx) * self.ps
            ang_deg = math.degrees(math.atan2(-(r - cy), c - cx)) % 360

            bg    = BG_EVEN if i % 2 == 0 else BG_ODD
            fg_hu = "#22c55e" if ok is True else "#ef4444" if ok is False else "#60a5fa"

            frm_r = tk.Frame(self._frm_rows, bg=bg)
            frm_r.pack(fill=tk.X)

            cells = [
                (pos["name"],              "#e2e8f0"),
                (str(r),                   "#93c5fd"),
                (str(c),                   "#93c5fd"),
                (f"{ang_deg:.1f}",         "#fbbf24"),
                (f"{dist_mm:.1f}",         "#fbbf24"),
                (f"{hu:.1f}",              fg_hu),
                (f"[{hu_lo:g}÷{hu_hi:g}]", "#64748b"),
                (_ctp682.format_hu_range_delta(delta), fg_hu),
            ]
            for (val, fg), col_w in zip(cells, self._TABLE_WIDTHS):
                tk.Label(frm_r, text=val, bg=bg, fg=fg,
                         font=("Cascadia Code", 8), anchor="center",
                         width=col_w // 8
                         ).pack(side=tk.LEFT, ipadx=2, ipady=1, padx=1)


def review_and_analyze_ctp682(sl, output_dir):
    """
    Workflow CTP682:
      1. Ctp682RoiReviewWindow — ROI sensitometria + ramp (wire o bead) + PSF
      2. analyze_ctp682 con le posizioni confermate
      3. plot PNG sensitometria + PNG PSF/LSF/MTF
    """
    review = Ctp682RoiReviewWindow(sl)
    data   = review.result

    positions  = None
    ramp_rect  = None
    bead_ramps = None
    psf_pins   = None
    hu_profile = _ctp682.DEFAULT_HU_PROFILE

    if data:
        positions  = data.get("positions")
        hu_profile = data.get("hu_profile", hu_profile)
        ramp_rect  = data.get("ramp_rect")  or None
        bead_ramps = data.get("bead_ramps") or None
        psf_pins   = data.get("psf_pins")   or None
        print(f"  [CTP682] ROI={len(positions or [])}  "
              f"ramp_wire={'sì' if ramp_rect else 'no'}  "
              f"bead_ramp={'sì' if bead_ramps else 'no'}  "
              f"psf={len(psf_pins or [])}")
    else:
        print("  [CTP682] Revisione annullata — uso posizioni nominali")

    res = _ctp682.analyze_ctp682(
        sl, positions=positions,
        ramp_rect=ramp_rect, bead_ramps=bead_ramps, psf_pins=psf_pins, hu_profile=hu_profile)
    img_path = _ctp682.plot_ctp682(sl, res, output_dir)

    # Immagine DICOM con rampe + pin PSF per 'Immagini Analizzate'
    try:
        _ctp682.save_dicom_ramp_psf(
            sl, res, output_dir,
            bead_ramps=getattr(res, '_bead_ramps_input', None),
            psf_pins=res.psf_pins_data if res.psf_pins_data else None)
    except Exception:
        pass

    psf_img_path = ""
    if res.psf_pins_data:
        try:
            psf_img_path = _ctp682.plot_psf_report(
                sl.pixel_array, res.psf_pins_data,
                sl.pixel_spacing_mm, output_dir,
                freq_lpmm=res.psf_mtf_freq,
                mtf_mean=res.psf_mtf_values,
                mtf50=res.psf_mtf_50,
                mtf10=res.psf_mtf_10,
                mtf02=res.psf_mtf_02,
                per_type=res.psf_mtf_per_type,
            )
            res.psf_img_path = psf_img_path
        except Exception as e:
            print(f"  [WARN] PSF plot fallito: {e}")

    return res, img_path


# ==============================================================================
# REPORT HTML
# ==============================================================================

def _badge(passed):
    if passed is True:
        return '<span class="badge pass">PASS &#10004;</span>'
    elif passed is False:
        return '<span class="badge fail">FAIL &#10008;</span>'
    return '<span class="badge na">N/A</span>'


def _img_tag(path, alt):
    if path and os.path.isfile(path):
        return f'<img src="{Path(path).as_uri()}" alt="{alt}" class="img">'
    return f'<p class="noimg">Immagine non disponibile</p>'


def _img_b64(path: str) -> str:
    """Restituisce la stringa data-URI base64 dell'immagine, o '' se non disponibile."""
    if not path or not os.path.isfile(path):
        return ""
    import base64, mimetypes
    mime = mimetypes.guess_type(path)[0] or "image/png"
    with open(path, "rb") as f:
        data = base64.b64encode(f.read()).decode()
    return f"data:{mime};base64,{data}"


def _sensitometry_svg(r682, unit="HU") -> str:
    """
    Grafico SVG inline sensitometria CTP682.
    Layout report HTML:
      - Sfondo bianco, griglia grigio chiaro
      - Un punto colorato per materiale con valore HU annotato
      - Linea identità HU mis = HU nom (tratteggiata)
      - Banda di tolleranza ±40 HU attorno alla identità
      - Legenda a due colonne
    """
    if not r682.inserts:
        return ""
    materials = [(r.name, r.nominal_hu, r.mean_val, r.passed)
                 for r in r682.inserts if r.nominal_hu is not None]
    if not materials:
        return ""

    nom_vals  = [m[1] for m in materials]
    meas_vals = [m[2] for m in materials]
    all_vals  = nom_vals + meas_vals
    v_lo = min(all_vals) - 100
    v_hi = max(all_vals) + 100
    v_range = max(v_hi - v_lo, 1.0)

    W, H    = 860, 420
    PAD_L   = 72; PAD_R = 28; PAD_T = 58; PAD_B = 56
    chart_w = W - PAD_L - PAD_R
    chart_h = H - PAD_T - PAD_B

    def _px(v): return PAD_L + (v - v_lo) / v_range * chart_w
    def _py(v): return PAD_T + (1.0 - (v - v_lo) / v_range) * chart_h

    COLORS = [
        "#1d4ed8","#dc2626","#16a34a","#d97706","#7c3aed",
        "#0891b2","#be185d","#65a30d","#ea580c","#0f766e",
    ]

    L = []
    L.append(f'<svg xmlns="http://www.w3.org/2000/svg" ')
    L.append(f'     viewBox="0 0 {W} {H}" width="100%" ')
    L.append(f'     style="font-family:Segoe UI,Arial,sans-serif;')
    L.append(f'            background:#ffffff;border-radius:8px;">' )

    # Sfondo e area grafico
    L.append(f'<rect width="{W}" height="{H}" fill="#ffffff" rx="8" ')
    L.append(f'      stroke="#e2e8f0" stroke-width="1.5"/>' )
    L.append(f'<rect x="{PAD_L}" y="{PAD_T}" width="{chart_w}" height="{chart_h}" ')
    L.append(f'      fill="#f8fafc" rx="3" stroke="#e2e8f0" stroke-width="1"/>' )

    # Griglia + tick HU (assi simmetrici)
    step = 200 if v_range > 1200 else 100
    tick = (int(v_lo / step) - 1) * step
    while tick <= v_hi + step:
        if v_lo - 1 <= tick <= v_hi + 1:
            yp = _py(tick); xp = _px(tick)
            cl = "#e2e8f0" if tick != 0 else "#94a3b8"
            lw = "1"      if tick != 0 else "1.5"
            L.append(f'<line x1="{PAD_L}" y1="{yp:.1f}" ')
            L.append(f'      x2="{PAD_L+chart_w}" y2="{yp:.1f}" ')
            L.append(f'      stroke="{cl}" stroke-width="{lw}"/>' )
            L.append(f'<text x="{PAD_L-6}" y="{yp+4:.1f}" ')
            L.append(f'      text-anchor="end" font-size="11" fill="#64748b">{tick}</text>' )
            L.append(f'<line x1="{xp:.1f}" y1="{PAD_T}" ')
            L.append(f'      x2="{xp:.1f}" y2="{PAD_T+chart_h}" ')
            L.append(f'      stroke="{cl}" stroke-width="{lw}"/>' )
            L.append(f'<text x="{xp:.1f}" y="{PAD_T+chart_h+16}" ')
            L.append(f'      text-anchor="middle" font-size="11" fill="#64748b">{tick}</text>' )
        tick += step

    # Banda tolleranza ±40 HU attorno alla retta identità
    _tol = 40.0
    x0 = _px(v_lo); x1 = _px(v_hi)
    y0 = _py(v_lo); y1 = _py(v_hi)
    dt_x = _tol / v_range * chart_w
    dt_y = _tol / v_range * chart_h
    for sx, sy in [(+1, -1), (-1, +1)]:
        pts = (f"{x0+sx*dt_x:.1f},{y0+sy*dt_y:.1f} "
               f"{x1+sx*dt_x:.1f},{y1+sy*dt_y:.1f} "
               f"{x1:.1f},{y1:.1f} {x0:.1f},{y0:.1f}")
        L.append(f'<polygon points="{pts}" fill="#dbeafe" opacity="0.45"/>' )

    # Retta identità
    L.append(f'<line x1="{x0:.1f}" y1="{y0:.1f}" x2="{x1:.1f}" y2="{y1:.1f}" ')
    L.append(f'      stroke="#94a3b8" stroke-width="1.5" stroke-dasharray="7,4"/>' )

    # Punti materiali + valore annotato
    for i, (name, nom, meas, passed) in enumerate(materials):
        col  = COLORS[i % len(COLORS)]
        xp   = _px(nom); yp = _py(meas)
        ring = "#16a34a" if passed is True else "#dc2626"
        L.append(f'<circle cx="{xp:.1f}" cy="{yp:.1f}" r="6" ')
        L.append(f'        fill="{col}" stroke="{ring}" stroke-width="2.2"/>' )
        off_y = -11 if meas >= nom else 16
        L.append(f'<text x="{xp:.1f}" y="{yp+off_y:.1f}" ')
        L.append(f'      text-anchor="middle" font-size="10" ')
        L.append(f'      font-weight="600" fill="{ring}">{meas:.0f}</text>' )

    # Legenda 2 colonne
    lx0 = PAD_L + 10; ly0 = PAD_T + 8
    for i, (name, nom, meas, _p) in enumerate(materials):
        col = COLORS[i % len(COLORS)]
        lx  = lx0 + (i // 5) * 176
        ly  = ly0 + (i %  5) * 17
        L.append(f'<circle cx="{lx+5}" cy="{ly+5}" r="4.5" fill="{col}"/>' )
        L.append(f'<text x="{lx+14}" y="{ly+9}" font-size="10" fill="#374151">')
        L.append(f'{name} ({nom:.0f})</text>' )

    # Titoli e assi
    L.append(f'<text x="{W//2}" y="22" text-anchor="middle" ')
    L.append(f'      font-size="13" font-weight="700" fill="#1e3a5f">')
    L.append(f'Sensitometria &#8212; {unit} misurato vs {unit} nominale</text>' )
    L.append(f'<text x="{W//2}" y="40" text-anchor="middle" ')
    L.append(f'      font-size="11" fill="#94a3b8">')
    L.append(f'Cerchio verde = PASS &#10004; &nbsp; Rosso = FAIL &#10008;')
    L.append(f' &nbsp; Banda ±{_tol:.0f} {unit}</text>' )
    L.append(f'<text x="{PAD_L + chart_w//2}" y="{H-8}" ')
    L.append(f'      text-anchor="middle" font-size="11" fill="#64748b">')
    L.append(f'{unit} nominale</text>' )
    L.append(f'<text x="14" y="{PAD_T + chart_h//2}" ')
    L.append(f'      text-anchor="middle" font-size="11" fill="#64748b" ')
    L.append(f'      transform="rotate(-90,14,{PAD_T + chart_h//2})">')
    L.append(f'{unit} misurato</text>' )
    L.append('</svg>')
    return '\n'.join(L)




def _sensitometry_svg(r682, unit="HU") -> str:
    """
    Grafico SVG inline sensitometria CTP682.
    Layout report HTML:
      - Sfondo bianco, griglia grigio chiaro
      - Un punto colorato per materiale con valore HU annotato
      - Linea identità HU mis = HU nom (tratteggiata)
      - Banda di tolleranza ±40 HU attorno alla identità
      - Legenda a due colonne
    """
    if not r682.inserts:
        return ""
    materials = [(r.name, r.nominal_hu, r.mean_val, r.passed)
                 for r in r682.inserts if r.nominal_hu is not None]
    if not materials:
        return ""

    nom_vals  = [m[1] for m in materials]
    meas_vals = [m[2] for m in materials]
    all_vals  = nom_vals + meas_vals
    v_lo = min(all_vals) - 100
    v_hi = max(all_vals) + 100
    v_range = max(v_hi - v_lo, 1.0)

    W, H    = 860, 420
    PAD_L   = 72; PAD_R = 28; PAD_T = 58; PAD_B = 56
    chart_w = W - PAD_L - PAD_R
    chart_h = H - PAD_T - PAD_B

    def _px(v): return PAD_L + (v - v_lo) / v_range * chart_w
    def _py(v): return PAD_T + (1.0 - (v - v_lo) / v_range) * chart_h

    COLORS = [
        "#1d4ed8","#dc2626","#16a34a","#d97706","#7c3aed",
        "#0891b2","#be185d","#65a30d","#ea580c","#0f766e",
    ]

    L = []
    L.append(f'<svg xmlns="http://www.w3.org/2000/svg" ')
    L.append(f'     viewBox="0 0 {W} {H}" width="100%" ')
    L.append(f'     style="font-family:Segoe UI,Arial,sans-serif;')
    L.append(f'            background:#ffffff;border-radius:8px;">' )

    # Sfondo e area grafico
    L.append(f'<rect width="{W}" height="{H}" fill="#ffffff" rx="8" ')
    L.append(f'      stroke="#e2e8f0" stroke-width="1.5"/>' )
    L.append(f'<rect x="{PAD_L}" y="{PAD_T}" width="{chart_w}" height="{chart_h}" ')
    L.append(f'      fill="#f8fafc" rx="3" stroke="#e2e8f0" stroke-width="1"/>' )

    # Griglia + tick HU (assi simmetrici)
    step = 200 if v_range > 1200 else 100
    tick = (int(v_lo / step) - 1) * step
    while tick <= v_hi + step:
        if v_lo - 1 <= tick <= v_hi + 1:
            yp = _py(tick); xp = _px(tick)
            cl = "#e2e8f0" if tick != 0 else "#94a3b8"
            lw = "1"      if tick != 0 else "1.5"
            L.append(f'<line x1="{PAD_L}" y1="{yp:.1f}" ')
            L.append(f'      x2="{PAD_L+chart_w}" y2="{yp:.1f}" ')
            L.append(f'      stroke="{cl}" stroke-width="{lw}"/>' )
            L.append(f'<text x="{PAD_L-6}" y="{yp+4:.1f}" ')
            L.append(f'      text-anchor="end" font-size="11" fill="#64748b">{tick}</text>' )
            L.append(f'<line x1="{xp:.1f}" y1="{PAD_T}" ')
            L.append(f'      x2="{xp:.1f}" y2="{PAD_T+chart_h}" ')
            L.append(f'      stroke="{cl}" stroke-width="{lw}"/>' )
            L.append(f'<text x="{xp:.1f}" y="{PAD_T+chart_h+16}" ')
            L.append(f'      text-anchor="middle" font-size="11" fill="#64748b">{tick}</text>' )
        tick += step

    # Banda tolleranza ±40 HU attorno alla retta identità
    _tol = 40.0
    x0 = _px(v_lo); x1 = _px(v_hi)
    y0 = _py(v_lo); y1 = _py(v_hi)
    dt_x = _tol / v_range * chart_w
    dt_y = _tol / v_range * chart_h
    for sx, sy in [(+1, -1), (-1, +1)]:
        pts = (f"{x0+sx*dt_x:.1f},{y0+sy*dt_y:.1f} "
               f"{x1+sx*dt_x:.1f},{y1+sy*dt_y:.1f} "
               f"{x1:.1f},{y1:.1f} {x0:.1f},{y0:.1f}")
        L.append(f'<polygon points="{pts}" fill="#dbeafe" opacity="0.45"/>' )

    # Retta identità
    L.append(f'<line x1="{x0:.1f}" y1="{y0:.1f}" x2="{x1:.1f}" y2="{y1:.1f}" ')
    L.append(f'      stroke="#94a3b8" stroke-width="1.5" stroke-dasharray="7,4"/>' )

    # Punti materiali + valore annotato
    for i, (name, nom, meas, passed) in enumerate(materials):
        col  = COLORS[i % len(COLORS)]
        xp   = _px(nom); yp = _py(meas)
        ring = "#16a34a" if passed is True else "#dc2626"
        L.append(f'<circle cx="{xp:.1f}" cy="{yp:.1f}" r="6" ')
        L.append(f'        fill="{col}" stroke="{ring}" stroke-width="2.2"/>' )
        off_y = -11 if meas >= nom else 16
        L.append(f'<text x="{xp:.1f}" y="{yp+off_y:.1f}" ')
        L.append(f'      text-anchor="middle" font-size="10" ')
        L.append(f'      font-weight="600" fill="{ring}">{meas:.0f}</text>' )

    # Legenda 2 colonne
    lx0 = PAD_L + 10; ly0 = PAD_T + 8
    for i, (name, nom, meas, _p) in enumerate(materials):
        col = COLORS[i % len(COLORS)]
        lx  = lx0 + (i // 5) * 176
        ly  = ly0 + (i %  5) * 17
        L.append(f'<circle cx="{lx+5}" cy="{ly+5}" r="4.5" fill="{col}"/>' )
        L.append(f'<text x="{lx+14}" y="{ly+9}" font-size="10" fill="#374151">')
        L.append(f'{name} ({nom:.0f})</text>' )

    # Titoli e assi
    L.append(f'<text x="{W//2}" y="22" text-anchor="middle" ')
    L.append(f'      font-size="13" font-weight="700" fill="#1e3a5f">')
    L.append(f'Sensitometria &#8212; {unit} misurato vs {unit} nominale</text>' )
    L.append(f'<text x="{W//2}" y="40" text-anchor="middle" ')
    L.append(f'      font-size="11" fill="#94a3b8">')
    L.append(f'Cerchio verde = PASS &#10004; &nbsp; Rosso = FAIL &#10008;')
    L.append(f' &nbsp; Banda ±{_tol:.0f} {unit}</text>' )
    L.append(f'<text x="{PAD_L + chart_w//2}" y="{H-8}" ')
    L.append(f'      text-anchor="middle" font-size="11" fill="#64748b">')
    L.append(f'{unit} nominale</text>' )
    L.append(f'<text x="14" y="{PAD_T + chart_h//2}" ')
    L.append(f'      text-anchor="middle" font-size="11" fill="#64748b" ')
    L.append(f'      transform="rotate(-90,14,{PAD_T + chart_h//2})">')
    L.append(f'{unit} misurato</text>' )
    L.append('</svg>')
    return '\n'.join(L)




def _sensitometry_svg(r682, unit="HU") -> str:
    """
    Grafico SVG inline sensitometria CTP682.
    Layout report HTML:
      - Sfondo bianco, griglia grigio chiaro
      - Un punto colorato per materiale con valore HU annotato
      - Linea identità HU mis = HU nom (tratteggiata)
      - Intervalli HU per materiale per CTP682
      - Legenda a due colonne
    """
    if not r682.inserts:
        return ""
    materials = [(r.name, r.nominal_hu, r.mean_val, r.passed)
                 for r in r682.inserts if r.nominal_hu is not None]
    if not materials:
        return ""

    nom_vals  = [m[1] for m in materials]
    meas_vals = [m[2] for m in materials]
    all_vals  = nom_vals + meas_vals
    v_lo = min(all_vals) - 100
    v_hi = max(all_vals) + 100
    v_range = max(v_hi - v_lo, 1.0)

    W, H    = 860, 420
    PAD_L   = 72; PAD_R = 28; PAD_T = 58; PAD_B = 56
    chart_w = W - PAD_L - PAD_R
    chart_h = H - PAD_T - PAD_B

    def _px(v): return PAD_L + (v - v_lo) / v_range * chart_w
    def _py(v): return PAD_T + (1.0 - (v - v_lo) / v_range) * chart_h

    COLORS = [
        "#1d4ed8","#dc2626","#16a34a","#d97706","#7c3aed",
        "#0891b2","#be185d","#65a30d","#ea580c","#0f766e",
    ]

    L = []
    L.append(f'<svg xmlns="http://www.w3.org/2000/svg" ')
    L.append(f'     viewBox="0 0 {W} {H}" width="100%" ')
    L.append(f'     style="font-family:Segoe UI,Arial,sans-serif;')
    L.append(f'            background:#ffffff;border-radius:8px;">' )

    # Sfondo e area grafico
    L.append(f'<rect width="{W}" height="{H}" fill="#ffffff" rx="8" ')
    L.append(f'      stroke="#e2e8f0" stroke-width="1.5"/>' )
    L.append(f'<rect x="{PAD_L}" y="{PAD_T}" width="{chart_w}" height="{chart_h}" ')
    L.append(f'      fill="#f8fafc" rx="3" stroke="#e2e8f0" stroke-width="1"/>' )

    # Griglia + tick HU (assi simmetrici)
    step = 200 if v_range > 1200 else 100
    tick = (int(v_lo / step) - 1) * step
    while tick <= v_hi + step:
        if v_lo - 1 <= tick <= v_hi + 1:
            yp = _py(tick); xp = _px(tick)
            cl = "#e2e8f0" if tick != 0 else "#94a3b8"
            lw = "1"      if tick != 0 else "1.5"
            L.append(f'<line x1="{PAD_L}" y1="{yp:.1f}" ')
            L.append(f'      x2="{PAD_L+chart_w}" y2="{yp:.1f}" ')
            L.append(f'      stroke="{cl}" stroke-width="{lw}"/>' )
            L.append(f'<text x="{PAD_L-6}" y="{yp+4:.1f}" ')
            L.append(f'      text-anchor="end" font-size="11" fill="#64748b">{tick}</text>' )
            L.append(f'<line x1="{xp:.1f}" y1="{PAD_T}" ')
            L.append(f'      x2="{xp:.1f}" y2="{PAD_T+chart_h}" ')
            L.append(f'      stroke="{cl}" stroke-width="{lw}"/>' )
            L.append(f'<text x="{xp:.1f}" y="{PAD_T+chart_h+16}" ')
            L.append(f'      text-anchor="middle" font-size="11" fill="#64748b">{tick}</text>' )
        tick += step

    x0 = _px(v_lo); x1 = _px(v_hi)
    y0 = _py(v_lo); y1 = _py(v_hi)
    ctp682 = hasattr(r682, "insert_ranges_passed")
    if ctp682:
        for roi in r682.inserts:
            if roi.nominal_hu is not None and roi.hu_min is not None and roi.hu_max is not None:
                x = _px(roi.nominal_hu)
                L.append(f'<line x1="{x:.1f}" y1="{_py(roi.hu_min):.1f}" '
                         f'x2="{x:.1f}" y2="{_py(roi.hu_max):.1f}" '
                         f'stroke="#d97706" stroke-width="2"/>')
    else:
        _tol = 40.0
        dt_x = _tol / v_range * chart_w
        dt_y = _tol / v_range * chart_h
        for sx, sy in [(+1, -1), (-1, +1)]:
            pts = (f"{x0+sx*dt_x:.1f},{y0+sy*dt_y:.1f} "
                   f"{x1+sx*dt_x:.1f},{y1+sy*dt_y:.1f} "
                   f"{x1:.1f},{y1:.1f} {x0:.1f},{y0:.1f}")
            L.append(f'<polygon points="{pts}" fill="#dbeafe" opacity="0.45"/>' )

    # Retta identità
    L.append(f'<line x1="{x0:.1f}" y1="{y0:.1f}" x2="{x1:.1f}" y2="{y1:.1f}" ')
    L.append(f'      stroke="#94a3b8" stroke-width="1.5" stroke-dasharray="7,4"/>' )

    # Punti materiali + valore annotato
    for i, (name, nom, meas, passed) in enumerate(materials):
        col  = COLORS[i % len(COLORS)]
        xp   = _px(nom); yp = _py(meas)
        ring = "#16a34a" if passed is True else "#dc2626"
        L.append(f'<circle cx="{xp:.1f}" cy="{yp:.1f}" r="6" ')
        L.append(f'        fill="{col}" stroke="{ring}" stroke-width="2.2"/>' )
        off_y = -11 if meas >= nom else 16
        L.append(f'<text x="{xp:.1f}" y="{yp+off_y:.1f}" ')
        L.append(f'      text-anchor="middle" font-size="10" ')
        L.append(f'      font-weight="600" fill="{ring}">{meas:.0f}</text>' )

    # Legenda 2 colonne
    lx0 = PAD_L + 10; ly0 = PAD_T + 8
    for i, (name, nom, meas, _p) in enumerate(materials):
        col = COLORS[i % len(COLORS)]
        lx  = lx0 + (i // 5) * 176
        ly  = ly0 + (i %  5) * 17
        L.append(f'<circle cx="{lx+5}" cy="{ly+5}" r="4.5" fill="{col}"/>' )
        L.append(f'<text x="{lx+14}" y="{ly+9}" font-size="10" fill="#374151">')
        L.append(f'{name} ({nom:.0f})</text>' )

    # Titoli e assi
    L.append(f'<text x="{W//2}" y="22" text-anchor="middle" ')
    L.append(f'      font-size="13" font-weight="700" fill="#1e3a5f">')
    L.append(f'Sensitometria &#8212; {unit} misurato vs {unit} nominale</text>' )
    L.append(f'<text x="{W//2}" y="40" text-anchor="middle" ')
    L.append(f'      font-size="11" fill="#94a3b8">')
    L.append(f'Cerchio verde = PASS &#10004; &nbsp; Rosso = FAIL &#10008;')
    L.append(' &nbsp; Barre arancioni = intervalli HU</text>' if ctp682
             else f' &nbsp; Banda ±{_tol:.0f} {unit}</text>')
    L.append(f'<text x="{PAD_L + chart_w//2}" y="{H-8}" ')
    L.append(f'      text-anchor="middle" font-size="11" fill="#64748b">')
    L.append(f'{unit} nominale</text>' )
    L.append(f'<text x="14" y="{PAD_T + chart_h//2}" ')
    L.append(f'      text-anchor="middle" font-size="11" fill="#64748b" ')
    L.append(f'      transform="rotate(-90,14,{PAD_T + chart_h//2})">')
    L.append(f'{unit} misurato</text>' )

    # R² annotation (bottom-right of chart area)
    _r2_val = getattr(r682, "linearity_r2", 0.0)
    if _r2_val > 0:
        _r2_x = PAD_L + chart_w - 10
        _r2_y = PAD_T + chart_h - 10
        L.append(f'<text x="{_r2_x}" y="{_r2_y}" text-anchor="end" ')
        L.append(f'      font-size="12" font-weight="700" fill="#0891b2">')
        L.append(f'R&#178; = {_r2_val:.5f}</text>')

    L.append('</svg>')
    return '\n'.join(L)





def _inserts_svg(r682) -> str:
    """
    Disegno SVG schematico del modulo CTP682 con i cerchi degli inserti
    posizionati secondo le coordinate ROI misurate.
    I colori corrispondono agli stessi usati nel grafico di sensitometria.
    PASS = bordo verde, FAIL = bordo rosso.
    """
    if not r682.inserts or r682.phantom_center_rc == (0, 0):
        return ""

    import math

    cy, cx = r682.phantom_center_rc

    # Stima raggio phantom in pixel dalla distanza massima degli inserti
    dists = [math.hypot(r.center_rc[0] - cy, r.center_rc[1] - cx)
             for r in r682.inserts if hasattr(r, "center_rc")]
    if not dists:
        return ""
    r_max_px = max(dists) * 1.45   # margine per mostrare il bordo phantom

    # Scala: vogliamo che il phantom occupi ~85% del viewBox (W=340)
    W = H = 340
    cx_svg = W / 2
    cy_svg = H / 2
    scale  = (W * 0.42) / max(r_max_px, 1.0)

    COLORS = [
        "#1d4ed8","#dc2626","#16a34a","#d97706","#7c3aed",
        "#0891b2","#be185d","#65a30d","#ea580c","#0f766e",
    ]

    L = []
    L.append(f'<svg xmlns="http://www.w3.org/2000/svg" ')
    L.append(f'     viewBox="0 0 {W} {H}" width="340" height="340" ')
    L.append(f'     style="font-family:Segoe UI,Arial,sans-serif;')
    L.append(f'            display:block;margin:12px auto 0;">')

    # Sfondo bianco con bordo
    L.append(f'<rect width="{W}" height="{H}" fill="#f8fafc" rx="6" ')
    L.append(f'      stroke="#e2e8f0" stroke-width="1"/>')

    # Cerchio phantom (tratteggiato)
    r_ph_svg = r_max_px * scale * 0.95
    L.append(f'<circle cx="{cx_svg:.1f}" cy="{cy_svg:.1f}" r="{r_ph_svg:.1f}" ')
    L.append(f'        fill="none" stroke="#cbd5e1" ')
    L.append(f'        stroke-width="1.5" stroke-dasharray="6,4"/>')

    # Croce centro
    L.append(f'<line x1="{cx_svg-8}" y1="{cy_svg}" ')
    L.append(f'      x2="{cx_svg+8}" y2="{cy_svg}" ')
    L.append(f'      stroke="#94a3b8" stroke-width="1"/>')
    L.append(f'<line x1="{cx_svg}" y1="{cy_svg-8}" ')
    L.append(f'      x2="{cx_svg}" y2="{cy_svg+8}" ')
    L.append(f'      stroke="#94a3b8" stroke-width="1"/>')

    # ROI raggio SVG: fissa a ~14px indipendentemente dalla scala
    r_roi_svg = 14.0

    for i, ins in enumerate(r682.inserts):
        if not hasattr(ins, "center_rc"):
            continue
        col  = COLORS[i % len(COLORS)]
        # Coordinate in pixel originali → SVG
        dr   = ins.center_rc[0] - cy
        dc   = ins.center_rc[1] - cx
        xsvg = cx_svg + dc * scale
        ysvg = cy_svg + dr * scale
        ring = "#16a34a" if ins.passed is True else "#dc2626"

        L.append(f'<circle cx="{xsvg:.1f}" cy="{ysvg:.1f}" r="{r_roi_svg:.1f}" ')
        L.append(f'        fill="{col}" fill-opacity="0.18" ')
        L.append(f'        stroke="{ring}" stroke-width="2.5"/>')

        # Nome materiale (abbreviato)
        short = ins.name[:4] if len(ins.name) > 4 else ins.name
        L.append(f'<text x="{xsvg:.1f}" y="{ysvg-1:.1f}" ')
        L.append(f'      text-anchor="middle" dominant-baseline="middle" ')
        L.append(f'      font-size="8" font-weight="700" fill="{ring}">{short}</text>')

        # Valore HU misurato sotto
        L.append(f'<text x="{xsvg:.1f}" y="{ysvg+10:.1f}" ')
        L.append(f'      text-anchor="middle" font-size="7" fill="#475569">')
        L.append(f'{ins.mean_val:.0f}</text>')

    # Titolo
    L.append(f'<text x="{W//2}" y="16" text-anchor="middle" ')
    L.append(f'      font-size="11" font-weight="600" fill="#1e3a5f">')
    L.append(f'Schema inserti CTP682</text>')

    L.append('</svg>')
    return '\n'.join(L)


def _inserts_svg(r682) -> str:
    """
    Disegno SVG schematico del modulo CTP682 con i cerchi degli inserti
    posizionati secondo le coordinate ROI misurate.
    I colori corrispondono agli stessi usati nel grafico di sensitometria.
    PASS = bordo verde, FAIL = bordo rosso.
    """
    if not r682.inserts or r682.phantom_center_rc == (0, 0):
        return ""

    import math

    cy, cx = r682.phantom_center_rc

    # Stima raggio phantom in pixel dalla distanza massima degli inserti
    dists = [math.hypot(r.center_rc[0] - cy, r.center_rc[1] - cx)
             for r in r682.inserts if hasattr(r, "center_rc")]
    if not dists:
        return ""
    r_max_px = max(dists) * 1.45   # margine per mostrare il bordo phantom

    # Scala: vogliamo che il phantom occupi ~85% del viewBox (W=340)
    W = H = 340
    cx_svg = W / 2
    cy_svg = H / 2
    scale  = (W * 0.42) / max(r_max_px, 1.0)

    COLORS = [
        "#1d4ed8","#dc2626","#16a34a","#d97706","#7c3aed",
        "#0891b2","#be185d","#65a30d","#ea580c","#0f766e",
    ]

    L = []
    L.append(f'<svg xmlns="http://www.w3.org/2000/svg" ')
    L.append(f'     viewBox="0 0 {W} {H}" width="340" height="340" ')
    L.append(f'     style="font-family:Segoe UI,Arial,sans-serif;')
    L.append(f'            display:block;margin:12px auto 0;">')

    # Sfondo bianco con bordo
    L.append(f'<rect width="{W}" height="{H}" fill="#f8fafc" rx="6" ')
    L.append(f'      stroke="#e2e8f0" stroke-width="1"/>')

    # Cerchio phantom (tratteggiato)
    r_ph_svg = r_max_px * scale * 0.95
    L.append(f'<circle cx="{cx_svg:.1f}" cy="{cy_svg:.1f}" r="{r_ph_svg:.1f}" ')
    L.append(f'        fill="none" stroke="#cbd5e1" ')
    L.append(f'        stroke-width="1.5" stroke-dasharray="6,4"/>')

    # Croce centro
    L.append(f'<line x1="{cx_svg-8}" y1="{cy_svg}" ')
    L.append(f'      x2="{cx_svg+8}" y2="{cy_svg}" ')
    L.append(f'      stroke="#94a3b8" stroke-width="1"/>')
    L.append(f'<line x1="{cx_svg}" y1="{cy_svg-8}" ')
    L.append(f'      x2="{cx_svg}" y2="{cy_svg+8}" ')
    L.append(f'      stroke="#94a3b8" stroke-width="1"/>')

    # ROI raggio SVG: fissa a ~14px indipendentemente dalla scala
    r_roi_svg = 14.0

    for i, ins in enumerate(r682.inserts):
        if not hasattr(ins, "center_rc"):
            continue
        col  = COLORS[i % len(COLORS)]
        # Coordinate in pixel originali → SVG
        dr   = ins.center_rc[0] - cy
        dc   = ins.center_rc[1] - cx
        xsvg = cx_svg + dc * scale
        ysvg = cy_svg + dr * scale
        ring = "#16a34a" if ins.passed is True else "#dc2626"

        L.append(f'<circle cx="{xsvg:.1f}" cy="{ysvg:.1f}" r="{r_roi_svg:.1f}" ')
        L.append(f'        fill="{col}" fill-opacity="0.18" ')
        L.append(f'        stroke="{ring}" stroke-width="2.5"/>')

        # Nome materiale (abbreviato)
        short = ins.name[:4] if len(ins.name) > 4 else ins.name
        L.append(f'<text x="{xsvg:.1f}" y="{ysvg-1:.1f}" ')
        L.append(f'      text-anchor="middle" dominant-baseline="middle" ')
        L.append(f'      font-size="8" font-weight="700" fill="{ring}">{short}</text>')

        # Valore HU misurato sotto
        L.append(f'<text x="{xsvg:.1f}" y="{ysvg+10:.1f}" ')
        L.append(f'      text-anchor="middle" font-size="7" fill="#475569">')
        L.append(f'{ins.mean_val:.0f}</text>')

    # Titolo
    L.append(f'<text x="{W//2}" y="16" text-anchor="middle" ')
    L.append(f'      font-size="11" font-weight="600" fill="#1e3a5f">')
    L.append(f'Schema inserti CTP682</text>')

    L.append('</svg>')
    return '\n'.join(L)

def _lc_kv_and_cd(r515, ps: float) -> str:
    """
    Genera i KV box + curva CD SVG per la card CTP515 nel report HTML.
    Layout: KPI a sinistra, SVG curva contrast-detail a destra.
    """

    # usa modulo già importato globalmente:
    # from catphan700.modules import ctp515 as _ctp515

    cd = _ctp515.compute_cd_model(r515.rois, ps) if r515.rois else None

    k_str = f"{cd['k']:.1f}" if cd else "—"
    d50_str = f"{r515.d50_mm} mm" if r515.d50_mm else "—"

    kv_html = f"""
  <div style="display:flex;gap:24px;align-items:flex-start;flex-wrap:wrap;margin-bottom:12px">

    <div class="kv-grid" style="flex:0 0 auto">

      <div class="kv">
        <div class="lbl">Oggetti visibili</div>
        <div class="val">{r515.n_visible} / {len(r515.rois)}</div>
      </div>

      <div class="kv">
        <div class="lbl">Soglia CNR</div>
        <div class="val">{_ctp515.CNR_THRESHOLD}</div>
      </div>

      <div class="kv">
        <div class="lbl">d50 (diam. min. rilevabile)</div>
        <div class="val">{d50_str}</div>
      </div>

      <div class="kv">
        <div class="lbl">Costante CD (k = C × D)</div>
        <div class="val">{k_str}</div>
      </div>

    </div>

    <div class="svg-gauge" style="flex:1 1 280px">
      {_cd_svg(cd) if cd else ""}
    </div>

  </div>
"""

    return kv_html


def _cd_svg(cd: dict) -> str:
    """Curva Contrast-Detail SVG inline per il report HTML."""
    import numpy as _np
    from catphan600.modules.ctp515 import CNR_THRESHOLD as _CNR_THR

    W, H    = 580, 300
    PAD_L   = 56; PAD_R = 20; PAD_T = 36; PAD_B = 44
    chart_w = W - PAD_L - PAD_R
    chart_h = H - PAD_T - PAD_B

    d_arr = cd["d_curve"]
    c_arr = cd["c_curve"]
    pts   = cd["points"]

    d_max = 16.0
    # c_max fisso: asse Y mostra i 3 livelli nominali (0.3 / 0.5 / 1.0%)
    # con un po' di margine sopra 1.0%, esattamente come il plot matplotlib.
    c_max = 1.35

    def _x(d): return PAD_L + (d / d_max) * chart_w
    def _y(c): return PAD_T + chart_h * (1.0 - c / c_max)

    L = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
         f'width="100%" style="font-family:Segoe UI,Arial,sans-serif;">']

    # Sfondo
    L.append(f'<rect width="{W}" height="{H}" fill="#f8fafc" rx="6" '
             f'stroke="#e2e8f0" stroke-width="1"/>')
    L.append(f'<rect x="{PAD_L}" y="{PAD_T}" width="{chart_w}" '
             f'height="{chart_h}" fill="#ffffff" stroke="#e2e8f0" stroke-width="1"/>')

    # Griglia
    for d_t in [2, 4, 6, 8, 10, 12, 14, 16]:
        x = _x(d_t)
        L.append(f'<line x1="{x:.1f}" y1="{PAD_T}" x2="{x:.1f}" '
                 f'y2="{PAD_T+chart_h}" stroke="#e5e7eb" stroke-width="1"/>')
        L.append(f'<text x="{x:.1f}" y="{PAD_T+chart_h+14}" text-anchor="middle" '
                 f'font-size="10" fill="#6b7280">{d_t}</text>')
    c_ticks = [0.3, 0.5, 1.0]   # livelli nominali del phantom
    for c_t in c_ticks:
        y = _y(c_t)
        L.append(f'<line x1="{PAD_L}" y1="{y:.1f}" x2="{PAD_L+chart_w}" '
                 f'y2="{y:.1f}" stroke="#e5e7eb" stroke-width="1"/>')
        L.append(f'<text x="{PAD_L-4}" y="{y+4:.1f}" text-anchor="end" '
                 f'font-size="10" fill="#6b7280">{c_t:.1f}</text>')

    # Curva CD
    poly = " ".join(f"{_x(d):.1f},{_y(c):.1f}"
                    for d, c in zip(d_arr, c_arr) if c <= c_max * 1.1)
    L.append(f'<polyline points="{poly}" fill="none" stroke="#7c3aed" '
             f'stroke-width="2.5" stroke-linejoin="round"/>')

    # Linee orizzontali di riferimento per ogni livello nominale
    c_colors = {1.0: "#1d4ed8", 0.5: "#0891b2", 0.3: "#059669"}
    for c_nom, col in c_colors.items():
        y_ref = _y(c_nom)
        L.append(f'<line x1="{PAD_L}" y1="{y_ref:.1f}" x2="{PAD_L+chart_w}" '
                 f'y2="{y_ref:.1f}" stroke="{col}" stroke-width="0.8" '
                 f'stroke-dasharray="4,3" opacity="0.5"/>')

    # Punti: posizione Y = contrasto NOMINALE (come il plot C-D classico di Rose).
    # Pieni = visibili (CNR ≥ soglia), bordo rosso = non visibili.
    for d_mm, c_nom, cnr, c_pct in pts:
        col  = c_colors.get(c_nom, "#94a3b8")
        xp   = _x(d_mm); yp = _y(c_nom)
        vis  = cnr >= _CNR_THR
        if vis:
            L.append(f'<circle cx="{xp:.1f}" cy="{yp:.1f}" r="5" '
                     f'fill="{col}" stroke="#111" stroke-width="1.2"/>')
        else:
            L.append(f'<circle cx="{xp:.1f}" cy="{yp:.1f}" r="5" '
                     f'fill="none" stroke="{col}" stroke-width="2"/>')

    # Legenda contrasti
    legend_x = PAD_L + chart_w - 100
    for i, (c_lev, col) in enumerate(c_colors.items()):
        ly = PAD_T + 12 + i * 16
        L.append(f'<circle cx="{legend_x}" cy="{ly}" r="4.5" fill="{col}"/>')
        L.append(f'<text x="{legend_x+8}" y="{ly+4}" font-size="10" '
                 f'fill="#374151">{c_lev:.1f}%</text>')

    # Assi etichette
    L.append(f'<text x="{PAD_L+chart_w//2}" y="{H-6}" text-anchor="middle" '
             f'font-size="11" fill="#374151">Diametro (mm)</text>')
    mid_y = PAD_T + chart_h // 2
    L.append(f'<text x="12" y="{mid_y}" text-anchor="middle" font-size="11" '
             f'fill="#374151" transform="rotate(-90,12,{mid_y})">Contrasto (%)</text>')

    # Titolo
    L.append(f'<text x="{W//2}" y="20" text-anchor="middle" font-size="12" '
             f'font-weight="700" fill="#1e3a5f">'
             f'Curva Contrast-Detail  (k = {cd["k"]:.1f})</text>')

    L.append('</svg>')
    return '\n'.join(L)


def _profile_svg(r712, unit="HU") -> str:
    """
    SVG inline del profilo diametrale orizzontale e verticale CTP712.
    Mostra i due profili sovrapposti con banda di tolleranza ±TOL attorno alla media.
    """
    _TOL = _ctp712.UNIFORMITY_TOLERANCE

    ph = getattr(r712, "profile_h", None)
    pv = getattr(r712, "profile_v", None)
    pm = getattr(r712, "profile_mm", None)

    if ph is None or pv is None or pm is None or len(ph) < 4:
        return ""   # profili non disponibili — skip silenzioso

    import numpy as np
    ph = np.array(ph, dtype=float)
    pv = np.array(pv, dtype=float)
    pm = np.array(pm, dtype=float)
    xv = (np.arange(len(pv)) - len(pv) / 2.0) * (pm[1] - pm[0]) if len(pm) > 1 else pm

    W, H    = 860, 280
    PAD_L   = 64; PAD_R = 24; PAD_T = 42; PAD_B = 36
    chart_w = W - PAD_L - PAD_R
    chart_h = H - PAD_T - PAD_B

    all_vals = np.concatenate([ph, pv])
    p_mean   = float(np.mean(all_vals))
    p_min    = float(np.min(all_vals))
    p_max    = float(np.max(all_vals))
    # Asse Y: centrato sulla media, range almeno ±TOL*2
    half_r = max(_TOL * 2.5, (p_max - p_min) / 2.0 * 1.15, 2.0)
    y_lo   = p_mean - half_r
    y_hi   = p_mean + half_r

    x_lo = float(pm[0]); x_hi = float(pm[-1])
    x_range = max(x_hi - x_lo, 1.0)

    def _px(x):
        return PAD_L + (x - x_lo) / x_range * chart_w

    def _py(y):
        return PAD_T + (1.0 - (y - y_lo) / (y_hi - y_lo)) * chart_h

    def _polyline(xs, ys, color, dash=""):
        pts = " ".join(f"{_px(x):.1f},{_py(y):.1f}" for x, y in zip(xs, ys))
        da  = f'stroke-dasharray="{dash}"' if dash else ""
        return (f'<polyline points="{pts}" fill="none" stroke="{color}" '
                f'stroke-width="1.8" {da} stroke-linejoin="round"/>')

    L = []
    L.append(f'<svg xmlns="http://www.w3.org/2000/svg" '
             f'viewBox="0 0 {W} {H}" width="100%" '
             f'style="font-family:Segoe UI,Arial,sans-serif;">')
    L.append(f'<rect width="{W}" height="{H}" fill="#ffffff" rx="8" '
             f'stroke="#e2e8f0" stroke-width="1.5"/>')
    L.append(f'<rect x="{PAD_L}" y="{PAD_T}" width="{chart_w}" height="{chart_h}" '
             f'fill="#f8fafc" rx="3" stroke="#e2e8f0" stroke-width="1"/>')

    # Banda tolleranza ±TOL attorno alla media
    y_band_t = _py(p_mean + _TOL)
    y_band_b = _py(p_mean - _TOL)
    band_h_px = abs(y_band_b - y_band_t)
    L.append(f'<rect x="{PAD_L}" y="{y_band_t:.1f}" width="{chart_w}" '
             f'height="{band_h_px:.1f}" fill="#dcfce7" opacity="0.6"/>')

    # Griglia orizzontale e tick asse Y
    n_ticks = 5
    for i in range(n_ticks + 1):
        yv  = y_lo + i * (y_hi - y_lo) / n_ticks
        yp  = _py(yv)
        cl  = "#cbd5e1" if abs(yv - p_mean) > 0.1 else "#94a3b8"
        lw  = "1" if abs(yv - p_mean) > 0.1 else "1.5"
        L.append(f'<line x1="{PAD_L}" y1="{yp:.1f}" x2="{PAD_L+chart_w}" '
                 f'y2="{yp:.1f}" stroke="{cl}" stroke-width="{lw}"/>')
        L.append(f'<text x="{PAD_L-4}" y="{yp+4:.1f}" text-anchor="end" '
                 f'font-size="10" fill="#64748b">{yv:.1f}</text>')

    # Griglia verticale (ogni ~30mm)
    tick_mm = 30.0
    xv_tick = x_lo - (x_lo % tick_mm)
    while xv_tick <= x_hi:
        if x_lo <= xv_tick <= x_hi:
            xp = _px(xv_tick)
            L.append(f'<line x1="{xp:.1f}" y1="{PAD_T}" x2="{xp:.1f}" '
                     f'y2="{PAD_T+chart_h}" stroke="#e2e8f0" stroke-width="1"/>')
            L.append(f'<text x="{xp:.1f}" y="{PAD_T+chart_h+14}" '
                     f'text-anchor="middle" font-size="10" fill="#64748b">{xv_tick:.0f}</text>')
        xv_tick += tick_mm

    # Linee tolleranza
    for yv, lbl in [(p_mean + _TOL, f"+{_TOL} {unit}"),
                    (p_mean - _TOL, f"−{_TOL} {unit}")]:
        yp = _py(yv)
        L.append(f'<line x1="{PAD_L}" y1="{yp:.1f}" x2="{PAD_L+chart_w}" '
                 f'y2="{yp:.1f}" stroke="#16a34a" stroke-width="1.5" '
                 f'stroke-dasharray="6,4"/>')
        L.append(f'<text x="{PAD_L+chart_w+4}" y="{yp+4:.1f}" '
                 f'font-size="10" fill="#16a34a" font-weight="600">{lbl}</text>')

    # Profili
    L.append(_polyline(pm, ph, "#2563eb"))          # orizzontale blu
    L.append(_polyline(xv, pv, "#dc2626", "5,3"))   # verticale rosso tratteggiato

    # Legenda
    leg_x = PAD_L + 12; leg_y = PAD_T + 10
    L.append(f'<line x1="{leg_x}" y1="{leg_y+4}" x2="{leg_x+18}" y2="{leg_y+4}" '
             f'stroke="#2563eb" stroke-width="1.8"/>')
    L.append(f'<text x="{leg_x+22}" y="{leg_y+8}" font-size="10" fill="#374151">Orizzontale</text>')
    L.append(f'<line x1="{leg_x+90}" y1="{leg_y+4}" x2="{leg_x+108}" y2="{leg_y+4}" '
             f'stroke="#dc2626" stroke-width="1.8" stroke-dasharray="5,3"/>')
    L.append(f'<text x="{leg_x+112}" y="{leg_y+8}" font-size="10" fill="#374151">Verticale</text>')

    # Titolo
    p_ui_str = f"{r712.profile_ui:.2f}" if getattr(r712, "profile_ui", 0) > 0 else "—"
    L.append(f'<text x="{W//2}" y="18" text-anchor="middle" '
             f'font-size="13" font-weight="700" fill="#1e3a5f">'
             f'Profili diametrali  —  UI(profilo) = {p_ui_str} {unit}</text>')
    L.append(f'<text x="{PAD_L+chart_w//2}" y="{H-4}" text-anchor="middle" '
             f'font-size="10" fill="#64748b">Posizione dal centro (mm)</text>')
    L.append(f'<text x="14" y="{PAD_T+chart_h//2}" text-anchor="middle" '
             f'font-size="10" fill="#64748b" '
             f'transform="rotate(-90,14,{PAD_T+chart_h//2})">{unit}</text>')

    L.append('</svg>')
    return '\n'.join(L)


def _uni_svg(r712, unit="HU") -> str:
    """
    Grafico SVG grande delle deviazioni centro-periferia CTP712.
    Larghezza piena, leggibile nel report HTML/PDF.
    """
    _TOL = _ctp712.UNIFORMITY_TOLERANCE

    labels = ["Top", "Bottom", "Left", "Right"]
    devs   = [
        getattr(r712, "dev_top",    0.0) or 0.0,
        getattr(r712, "dev_bottom", 0.0) or 0.0,
        getattr(r712, "dev_left",   0.0) or 0.0,
        getattr(r712, "dev_right",  0.0) or 0.0,
    ]
    roi_vals = {
        "Top":    r712.roi_top.mean_val    if r712.roi_top    else 0.0,
        "Bottom": r712.roi_bottom.mean_val if r712.roi_bottom else 0.0,
        "Left":   r712.roi_left.mean_val   if r712.roi_left   else 0.0,
        "Right":  r712.roi_right.mean_val  if r712.roi_right  else 0.0,
    }
    BAR_COLORS  = ["#3b82f6", "#10b981", "#8b5cf6", "#f59e0b"]
    PASS_STROKE = "#16a34a"
    FAIL_STROKE = "#dc2626"

    W, H    = 860, 320   # più largo per dare spazio alle etichette a destra
    PAD_L   = 64
    PAD_R   = 80          # era 40 — serve spazio per "+5.0 HU" (~60px)
    PAD_T   = 50
    PAD_B   = 52
    chart_w = W - PAD_L - PAD_R
    chart_h = H - PAD_T - PAD_B

    y_abs = max(_TOL * 1.5, max(abs(d) for d in devs) * 1.3, 0.5)

    def _y(v):
        return PAD_T + chart_h * (1.0 - (v + y_abs) / (2.0 * y_abs))

    y_zero  = _y(0)
    y_tol_p = _y(+_TOL)
    y_tol_n = _y(-_TOL)

    n       = len(labels)
    slot    = chart_w / n
    bw      = slot * 0.55
    _xbar   = lambda i: PAD_L + slot * i + (slot - bw) / 2

    L = []

    # ── Sfondo ────────────────────────────────────────────────────────────────
    L.append(f'<svg xmlns="http://www.w3.org/2000/svg" '
             f'viewBox="0 0 {W} {H}" width="100%" '
             f'style="font-family:Segoe UI,Arial,sans-serif;">')
    L.append(f'<rect width="{W}" height="{H}" fill="#ffffff" rx="8" '
             f'stroke="#e2e8f0" stroke-width="1.5"/>')

    # Zona grafico sfondo
    L.append(f'<rect x="{PAD_L}" y="{PAD_T}" width="{chart_w}" height="{chart_h}" '
             f'fill="#f8fafc" rx="3" stroke="#e2e8f0" stroke-width="1"/>')

    # ── Righe griglia orizzontali ──────────────────────────────────────────────
    ticks = []
    step  = 1.0 if y_abs <= 5 else (2.0 if y_abs <= 10 else 5.0)
    v = -y_abs
    while v <= y_abs + 1e-9:
        if abs(round(v / step) * step - v) < 1e-6:
            ticks.append(round(v, 6))
        v += step / 4
    ticks = sorted(set(round(t, 1) for t in ticks
                       if -y_abs * 1.05 <= t <= y_abs * 1.05))
    for t in ticks:
        yt = _y(t)
        lw = "1" if t != 0 else "1.5"
        cl = "#cbd5e1" if t != 0 else "#94a3b8"
        L.append(f'<line x1="{PAD_L}" y1="{yt:.1f}" x2="{PAD_L+chart_w}" '
                 f'y2="{yt:.1f}" stroke="{cl}" stroke-width="{lw}"/>')
        L.append(f'<text x="{PAD_L-8}" y="{yt+4:.1f}" text-anchor="end" '
                 f'font-size="12" fill="#64748b">{t:+.1f}</text>')

    # ── Banda tolleranza ──────────────────────────────────────────────────────
    band_y = min(y_tol_p, y_tol_n)
    band_h = abs(y_tol_p - y_tol_n)
    L.append(f'<rect x="{PAD_L}" y="{band_y:.1f}" width="{chart_w}" '
             f'height="{band_h:.1f}" fill="#dcfce7" opacity="0.5"/>')

    # Linee tolleranza
    for yt, lbl in [(y_tol_p, f"+{_TOL} {unit}"), (y_tol_n, f"−{_TOL} {unit}")]:
        L.append(f'<line x1="{PAD_L}" y1="{yt:.1f}" x2="{PAD_L+chart_w}" '
                 f'y2="{yt:.1f}" stroke="#16a34a" stroke-width="1.5" '
                 f'stroke-dasharray="6,4"/>')
        side_y = yt - 4 if yt < y_zero else yt + 13
        L.append(f'<text x="{PAD_L+chart_w+4}" y="{side_y:.1f}" '
                 f'font-size="11" fill="#16a34a" font-weight="600">{lbl}</text>')

    # ── Barre ─────────────────────────────────────────────────────────────────
    for i, (lbl, dev, col) in enumerate(zip(labels, devs, BAR_COLORS)):
        xb   = _xbar(i)
        ybar = _y(dev)
        rect_y = min(ybar, y_zero)
        rect_h = max(abs(ybar - y_zero), 2.0)
        ok     = abs(dev) <= _TOL
        stroke = PASS_STROKE if ok else FAIL_STROKE

        # Barra con gradiente visuale
        L.append(f'<rect x="{xb:.1f}" y="{rect_y:.1f}" width="{bw:.1f}" '
                 f'height="{rect_h:.1f}" fill="{col}" fill-opacity="0.85" '
                 f'stroke="{stroke}" stroke-width="2" rx="3"/>')

        # Valore sulla barra
        val_y = ybar - 8 if dev >= 0 else ybar + 16
        L.append(f'<text x="{xb+bw/2:.1f}" y="{val_y:.1f}" text-anchor="middle" '
                 f'font-size="14" font-weight="700" fill="{stroke}">{dev:+.2f}</text>')

        # Valore ROI assoluto sotto etichetta
        rv = roi_vals.get(lbl, 0.0)
        L.append(f'<text x="{xb+bw/2:.1f}" y="{H-PAD_B+16:.0f}" '
                 f'text-anchor="middle" font-size="11" fill="#64748b">'
                 f'{rv:.1f} {unit}</text>')

        # Etichetta ROI
        L.append(f'<text x="{xb+bw/2:.1f}" y="{H-PAD_B+30:.0f}" '
                 f'text-anchor="middle" font-size="13" font-weight="600" '
                 f'fill="#1e293b">{lbl}</text>')

        # Badge PASS/FAIL sotto
        badge_col = "#dcfce7" if ok else "#fee2e2"
        badge_txt = "#16a34a" if ok else "#dc2626"
        badge_lbl = "PASS" if ok else "FAIL"
        L.append(f'<rect x="{xb+bw/2-18:.1f}" y="{H-PAD_B+34:.0f}" '
                 f'width="36" height="14" rx="7" fill="{badge_col}"/>')
        L.append(f'<text x="{xb+bw/2:.1f}" y="{H-PAD_B+44:.0f}" '
                 f'text-anchor="middle" font-size="9" font-weight="700" '
                 f'fill="{badge_txt}">{badge_lbl}</text>')

    # ── Titolo ────────────────────────────────────────────────────────────────
    _centro_hu = r712.roi_center.mean_val if r712.roi_center else "—"
    L.append(f'<text x="{W//2}" y="22" text-anchor="middle" '
             f'font-size="14" font-weight="700" fill="#1e3a5f">'
             f'Deviazioni centro-periferia</text>')
    L.append(f'<text x="{W//2}" y="38" text-anchor="middle" '
             f'font-size="11" fill="#64748b">'
             f'Centro: {_centro_hu} {unit}  —  '
             f'Tolleranza: ±{_TOL} {unit}</text>')

    # ── Etichetta asse Y ──────────────────────────────────────────────────────
    L.append(f'<text x="14" y="{PAD_T + chart_h//2}" text-anchor="middle" '
             f'font-size="11" fill="#64748b" '
             f'transform="rotate(-90,14,{PAD_T + chart_h//2})">'
             f'Δ HU (centro − periferia)</text>')

    L.append('</svg>')
    return '\n'.join(L)


def _build_714_card(r714, slices, images) -> str:
    """
    Card HTML CTP714 — Esame obiettivo.
    Riporta parametri DICOM e mire visibili dichiarate dall'operatore.
    Nessuna analisi automatica della MTF.
    """
    sl714 = slices.get("ctp714") or slices.get("ctp528")
    if sl714 is None:
        return ""

    ps      = sl714.pixel_spacing_mm
    nyquist = round(0.5 / ps * 10, 1)
    kvp     = str(getattr(sl714, "kvp",                None) or "—")
    ma      = str(getattr(sl714, "tube_current",       None) or "—")
    ms      = str(getattr(sl714, "exposure_time",      None) or "—")
    thick   = str(getattr(sl714, "slice_thickness_mm", None) or "—")
    fov     = str(getattr(sl714, "fov_mm", None) or
                  getattr(sl714, "recon_fov_mm", None) or "—")
    recon   = (r714.recon_filter or
               str(getattr(sl714, "protocol_name", None) or "—"))
    max_vis = r714.max_visible_lp_cm

    vis_html = (
        f"<b style='font-size:18px;color:#d97706'>{max_vis:.0f} lp/cm</b>"
        if max_vis > 0 else
        "<span style='color:#94a3b8'>— (non dichiarato)</span>"
    )

    def _kv(lbl, val, unit=""):
        u = f" {unit}" if unit and val != "—" else ""
        return (f'<div class="kv"><div class="lbl">{lbl}</div>'
                f'<div class="val">{val}{u}</div></div>')

    return f"""
<div class="card card-nobreak">
  <h2>CTP714 &#8212; Alta Risoluzione</h2>
  <div class="meta" style="margin-bottom:8px">
    Slice: <code>{sl714.filename}</code>
    &nbsp; z={sl714.slice_location:.1f} mm
    &nbsp;&mdash;&nbsp; <em>Metodo: esame obiettivo visivo</em>
  </div>

  <div class="kv-grid">
    {_kv("kVp",                kvp,   "kV")}
    {_kv("Corrente",           ma,    "mA")}
    {_kv("Tempo esposizione",  ms,    "ms")}
    {_kv("Spessore strato",    thick, "mm")}
    {_kv("FOV",                fov,   "mm")}
    {_kv("Filtro/Protocollo",  recon)}
    {_kv("Pixel spacing",      f"{ps:.4f}", "mm")}
    {_kv("Freq. di Nyquist",   f"{nyquist}", "lp/cm")}
  </div>

  <div style="margin-top:16px;padding:14px 20px;background:#fffbeb;
              border-left:5px solid #f59e0b;border-radius:6px;">
    <div style="font-size:12px;color:#92400e;margin-bottom:4px;
                font-weight:600;">Mire visibili (operatore):</div>
    {vis_html}
  </div>
</div>
"""





def _embed_image_base64(img_path: str) -> str:
    """Converte immagine PNG in data URI base64."""
    import base64
    import os
    if not os.path.isfile(img_path):
        return ""
    with open(img_path, "rb") as f:
        data = base64.b64encode(f.read()).decode("utf-8")
    return f'data:image/png;base64,{data}'


def _mtf_svg_inline(r682) -> str:
    """Genera SVG inline della curva MTF se i dati sono disponibili."""
    freq = getattr(r682, "psf_mtf_freq", None)
    mtf = getattr(r682, "psf_mtf_values", None)
    if freq is None or mtf is None or not hasattr(freq, '__len__') or len(freq) < 3:
        return '<p class="noimg">Grafico MTF non disponibile</p>'

    import numpy as _np
    freq = _np.array(freq, dtype=float)
    mtf = _np.array(mtf, dtype=float)

    W, H = 860, 320
    PAD_L, PAD_R, PAD_T, PAD_B = 60, 30, 40, 50
    cw = W - PAD_L - PAD_R
    ch = H - PAD_T - PAD_B
    x_max = float(freq.max()) * 1.05
    y_max = 1.05

    def px(v): return PAD_L + v / x_max * cw
    def py(v): return PAD_T + (1.0 - v / y_max) * ch

    L = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
         f'width="100%" style="font-family:Georgia,serif;background:#fff;border-radius:8px;border:1px solid #e2e8f0;">']
    # Background
    L.append(f'<rect width="{W}" height="{H}" fill="#fff" rx="8"/>')
    L.append(f'<rect x="{PAD_L}" y="{PAD_T}" width="{cw}" height="{ch}" fill="#f8fafc" stroke="#e2e8f0"/>')
    # Grid
    for i in range(6):
        yv = i * 0.2
        yp = py(yv)
        L.append(f'<line x1="{PAD_L}" y1="{yp:.0f}" x2="{PAD_L+cw}" y2="{yp:.0f}" stroke="#e2e8f0"/>')
        L.append(f'<text x="{PAD_L-5}" y="{yp+4:.0f}" text-anchor="end" font-size="10" fill="#64748b">{yv:.2f}</text>')
    # 50% and 10% lines
    L.append(f'<line x1="{PAD_L}" y1="{py(0.5):.0f}" x2="{PAD_L+cw}" y2="{py(0.5):.0f}" stroke="#16a34a" stroke-dasharray="5,3" stroke-width="1.5"/>')
    L.append(f'<text x="{PAD_L+cw+3}" y="{py(0.5)+4:.0f}" font-size="9" fill="#16a34a">50%</text>')
    L.append(f'<line x1="{PAD_L}" y1="{py(0.1):.0f}" x2="{PAD_L+cw}" y2="{py(0.1):.0f}" stroke="#dc2626" stroke-dasharray="5,3" stroke-width="1.5"/>')
    L.append(f'<text x="{PAD_L+cw+3}" y="{py(0.1)+4:.0f}" font-size="9" fill="#dc2626">10%</text>')
    # MTF curve
    pts = " ".join(f"{px(freq[i]):.1f},{py(mtf[i]):.1f}" for i in range(len(freq)))
    L.append(f'<polyline points="{pts}" fill="none" stroke="#2563eb" stroke-width="2.5"/>')
    # MTF50 marker
    mtf50 = getattr(r682, "psf_mtf_50", 0)
    if mtf50 > 0:
        L.append(f'<circle cx="{px(mtf50):.0f}" cy="{py(0.5):.0f}" r="5" fill="#16a34a"/>')
        L.append(f'<text x="{px(mtf50):.0f}" y="{py(0.5)-8:.0f}" text-anchor="middle" font-size="10" font-weight="bold" fill="#16a34a">{mtf50:.3f}</text>')
    # MTF10 marker
    mtf10 = getattr(r682, "psf_mtf_10", 0)
    if mtf10 > 0:
        L.append(f'<circle cx="{px(mtf10):.0f}" cy="{py(0.1):.0f}" r="5" fill="#dc2626"/>')
        L.append(f'<text x="{px(mtf10):.0f}" y="{py(0.1)-8:.0f}" text-anchor="middle" font-size="10" font-weight="bold" fill="#dc2626">{mtf10:.3f}</text>')
    # Title and axes
    L.append(f'<text x="{W//2}" y="20" text-anchor="middle" font-size="13" font-weight="bold" fill="#1e3a5f">MTF &#8212; MTF50={mtf50:.2f} lp/cm</text>')
    L.append(f'<text x="{W//2}" y="{H-10}" text-anchor="middle" font-size="11" fill="#64748b">Frequenza (lp/cm)</text>')
    L.append(f'<text x="14" y="{PAD_T+ch//2}" text-anchor="middle" font-size="11" fill="#64748b" transform="rotate(-90,14,{PAD_T+ch//2})">MTF</text>')
    # X axis ticks
    x_step = max(1, int(x_max / 5))
    for xv in range(0, int(x_max) + 1, x_step):
        L.append(f'<text x="{px(xv):.0f}" y="{PAD_T+ch+15}" text-anchor="middle" font-size="10" fill="#64748b">{xv}</text>')
    L.append('</svg>')
    return '\n'.join(L)


def _mtf_svg_591(r591) -> str:
    """Genera SVG inline della curva MTF per CTP591."""
    freq = getattr(r591, "psf_freq", None)
    mtf = getattr(r591, "psf_mtf", None)
    if freq is None or mtf is None or not hasattr(freq, '__len__') or len(freq) < 3:
        return ''
    class _W:
        def __init__(self, r):
            self.psf_mtf_freq = getattr(r, "psf_freq", None)
            self.psf_mtf_values = getattr(r, "psf_mtf", None)
            self.psf_mtf_50 = getattr(r, "psf_mtf50", 0)
            self.psf_mtf_10 = getattr(r, "psf_mtf10", 0)
    return _mtf_svg_inline(_W(r591))


def _generate_images_section(output_dir: str, excluded: set) -> str:
    """
    Genera HTML sezione 'Immagini Analizzate'.
    Griglia 2x2 con sfondo dark, tutte le immagini DICOM+ROI.
    Il plot matplotlib CTP682 (sfondo bianco) e' stato rimosso dal corpo
    del report; qui mostriamo la versione dark con inserti sensitometrici.
    PSF/MTF esclusa dalla griglia: gia' presente come card nel report.
    """
    import os

    # Ordine fisico nel fantoccio.
    # Sono incluse sia le immagini Catphan 700 (catphan700_*) sia quelle
    # Catphan 600 (catphan600_*). Le entry inesistenti sono filtrate dal
    # check os.path.isfile, quindi avere la lista combinata è sicuro:
    # finiscono in griglia solo i file effettivamente prodotti.
    images_map = [
        # ----- Catphan 700 -----
        ("ctp682", "catphan700_ctp682_dicom.png",       "CTP682 — Sensitometria"),
        ("ctp682", "catphan700_ctp682_ramp.png",        "CTP682 — Rampe & PSF"),
        ("ctp714", "catphan700_ctp714_dicom.png",       "CTP714 — Alta Risoluzione"),
        ("ctp515", "catphan700_ctp515_dicom.png",       "CTP515 — Low Contrast"),
        ("ctp712", "catphan700_ctp712_dicom.png",       "CTP712 — Uniformità"),
        # ----- Catphan 600 -----
        # I nuovi moduli del 600 (porting dai corrispondenti del 700) salvano
        # PNG con prefisso catphan600_ — coerente con il nome del phantom.
        ("ctp404", "catphan600_ctp404_dicom.png",       "CTP404 — Sensitometria"),
        ("ctp404", "catphan600_ctp404_ramp.png",        "CTP404 — Wire Ramps & Thickness"),
        ("ctp404", "catphan600_ctp404_psf.png",         "CTP404 — PSF/MTF (se presente)"),
        ("ctp591", "catphan600_ctp591_dicom.png",      "CTP591 — Beads (PSF + Thickness)"),
        ("ctp591", "catphan600_ctp591.png",             "CTP591 — Beads (PSF + Thickness)"),
        ("ctp528", "catphan600_ctp528_dicom.png",       "CTP528 — Alta Risoluzione (MTF)"),
        ("ctp515", "catphan600_ctp515_dicom.png",       "CTP515 — Low Contrast"),
        ("ctp486", "catphan600_ctp486_dicom.png",       "CTP486 — Uniformità"),
    ]

    dicom_items = []
    for mod_id, filename, title in images_map:
        if mod_id in excluded:
            continue
        img_path = os.path.join(output_dir, filename)
        if not os.path.isfile(img_path):
            continue
        img_data = _embed_image_base64(img_path)
        if img_data:
            dicom_items.append((title, img_data))

    if not dicom_items:
        return '<p style="color:#94a3b8;font-style:italic">Nessuna immagine disponibile.</p>'

    rows = ['<div class="screenshots-grid">']
    for title, img_data in dicom_items:
        cell = (
            '<div class="screenshot-cell">'
            '<p>' + title + '</p>'
            '<div class="dicom-img-wrap">'
            '<img src="' + img_data + '" alt="' + title + '" />'
            '</div>'
            '</div>'
        )
        rows.append(cell)
    rows.append('</div>')
    return '\n'.join(rows) + '\n'


def _build_multi_thickness_card(thickness_buffer) -> str:
    """
    Genera la sezione HTML "Riepilogo Multi-Spessore" per il report.
    Ritorna stringa vuota se il buffer è None o vuoto.
    Accetta sia lista di dataclass che lista di dict.
    """
    if not thickness_buffer:
        return ""

    def _get(e, key, default=0):
        """Accede a un campo sia da dict che da dataclass."""
        if isinstance(e, dict):
            return e.get(key, default)
        return getattr(e, key, default)

    global_passed = all(_get(e, "passed", False) for e in thickness_buffer)

    def _badge(ok):
        if ok:
            return '<span class="badge pass">PASS</span>'
        return '<span class="badge fail">FAIL</span>'

    rows_html = ""
    for i, e in enumerate(thickness_buffer):
        nom = float(_get(e, "nominal_mm", 0))
        meas = float(_get(e, "measured_mm", 0))
        ramp1 = float(_get(e, "ramp1_mm", 0))
        ramp2 = float(_get(e, "ramp2_mm", 0))
        tol = float(_get(e, "tolerance_mm", 1.0))
        passed = _get(e, "passed", False)
        desc = _get(e, "series_description", "") or ""
        sign = "+" if (meas - nom) >= 0 else ""
        delta_str = f"{sign}{meas - nom:.2f}"
        rows_html += f"""<tr>
  <td>{i + 1}</td>
  <td>{desc or "—"}</td>
  <td>{nom:.2f}</td>
  <td>{f"{ramp1:.2f}" if ramp1 > 0 else "—"}</td>
  <td>{f"{ramp2:.2f}" if ramp2 > 0 else "—"}</td>
  <td><strong>{meas:.2f}</strong></td>
  <td>{delta_str}</td>
  <td>&plusmn;{tol:.1f}</td>
  <td>{_badge(passed)}</td>
</tr>
"""

    return f"""<div class="card card-break">
  <h2>Riepilogo Multi-Spessore &nbsp; {_badge(global_passed)}</h2>
  <p style="font-size:11px;color:#64748b;margin:0 0 8px;">
    Verifica spessore di strato su {len(thickness_buffer)} acquisizioni assiali a diversi protocolli.
    Tolleranza adattiva (AAPM TG-66): &le;5mm &rarr; &plusmn;1.0, &le;10mm &rarr; &plusmn;1.5, &gt;10mm &rarr; &plusmn;2.0 mm.
  </p>
  <table>
    <thead>
      <tr><th>#</th><th>Serie</th><th>Nominale (mm)</th><th>Rampa 1</th><th>Rampa 2</th>
          <th>Media (mm)</th><th>&Delta; (mm)</th><th>Tolleranza</th><th>Esito</th></tr>
    </thead>
    <tbody>{rows_html}</tbody>
  </table>
  <div style="margin-top:8px;font-size:12px;font-weight:600;color:{'var(--pass,#1a7f3c)' if global_passed else 'var(--fail,#b91c1c)'};">
    Esito Globale: {"PASS ✓" if global_passed else "FAIL ✗"}
  </div>
</div>
"""



def generate_html_report(slices, r682, r714, r515, r712,
                          images, input_dir, output_dir,
                          meta_info: dict | None = None,
                          excluded_modules: set | None = None,
                          psf_img_path: str = "",
                          r591=None,
                          phantom_model: str = "catphan700",
                          thickness_buffer=None) -> str:
    """
    Genera il report HTML completo.

    Catphan 700 (default): usa r682, r714, r515, r712.

    Catphan 600 (opzionale, retro-compatibile):
        Il chiamante (integrated_notebook.py) mappa i risultati 600 sugli slot
        700 per riusare la struttura del report:
            ctp404 (CTP404)  → r682   (sensitometria)
            ctp528 (CTP528)  → r714   (MTF gauge)
            ctp486 (CTP486)  → r712   (uniformità)
            ctp515           → r515   (stesso modulo low contrast del 700)
            ctp591 (CTP591)  → r591   (kwarg dedicato, PSF + slice thickness)
        e passa phantom_model="catphan600". Se r591 è None la sezione PSF/spessore
        viene omessa: il comportamento Catphan 700 resta invariato.

    excluded_modules : set di chiavi ("ctp682","ctp714","ctp515","ctp712",
                       e per il 600 anche "ctp591") da omettere dal report.
    """
    excluded = excluded_modules or set()
    now = datetime.datetime.now().strftime("%d/%m/%Y %H:%M")
    if meta_info is None:
        meta_info = {}

    # Normalizzo phantom_model per i confronti interni
    _ph = str(phantom_model).lower().replace(" ", "")
    is_600 = (_ph == "catphan600")

    # Slice di riferimento per metadati: prova prima 700 (ctp712), poi
    # 600 (ctp486), infine qualunque slice disponibile.
    ref_sl = (slices.get("ctp712")
              or slices.get("ctp486")
              or next(iter(slices.values())))

    def _kv(lbl, val, unit=""):
        val = val or "—"
        u   = f" {unit}" if unit and val != "—" else ""
        return (f'<div class="kv"><div class="lbl">{lbl}</div>'
                f'<div class="val">{val}{u}</div></div>')

    raw_date = ref_sl.study_date
    fmt_date = (f"{raw_date[6:8]}/{raw_date[4:6]}/{raw_date[:4]}"
                if len(raw_date) == 8 else raw_date or "—")

    raw_time = ref_sl.study_time.split(".")[0]
    fmt_time = (f"{raw_time[:2]}:{raw_time[2:4]}:{raw_time[4:6]}"
                if len(raw_time) >= 6 else raw_time or "—")

    equip_card = f"""<div class="card card-nobreak">
  <h2>Apparecchiatura</h2>
  <div class="kv-grid">
    {_kv("Produttore",       ref_sl.manufacturer)}
    {_kv("Modello",          ref_sl.model_name)}
    {_kv("Numero di serie",  getattr(ref_sl, 'serial_number', '—'))}
    {_kv("Istituzione",      ref_sl.institution_name)}
    {_kv("Sala / Stazione",  ref_sl.station_name)}
    {_kv("Data esame DICOM", fmt_date)}
    {_kv("Ora esame DICOM",  fmt_time)}
    {_kv("kVp",              ref_sl.kvp, "kV")}
    {_kv("Corrente tubo",    ref_sl.tube_current, "mA")}
    {_kv("Tempo esposizione",ref_sl.exposure_time, "ms")}
    {_kv("Protocollo",       ref_sl.protocol_name)}
  </div>
</div>"""

    tipo      = meta_info.get("tipo_controllo", "") or "—"
    operatori = meta_info.get("operatori",      "") or "—"
    presidio  = meta_info.get("presidio",       "") or "—"
    sala_info = meta_info.get("sala",           "") or "—"
    note      = meta_info.get("note",           "") or ""
    note_html = f'<div style="margin-top:8px"><b>Note:</b> {note}</div>' if note else ""

    meta_card = f"""<div class="card card-nobreak">
  <h2>Informazioni controllo</h2>
  <div class="kv-grid">
    {_kv("Tipo di controllo", tipo)}
    {_kv("Operatori",         operatori)}
    {_kv("Presidio",          presidio)}
    {_kv("Sala / TC",         sala_info)}
  </div>
  {note_html}
</div>"""

    # Risultati di default per i moduli None (esclusi)
    from catphan700.modules import ctp712 as _ctp712
    from catphan600.modules import ctp515 as _ctp515
    from catphan700.modules import ctp714 as _ctp714
    from catphan700.modules import ctp682 as _ctp682
    if r682 is None: r682 = _ctp682.Ctp682Results()
    if r714 is None: r714 = _ctp714.Ctp714Results()
    if r515 is None: r515 = _ctp515.Ctp515Results()
    if r712 is None: r712 = _ctp712.Ctp712Results()

    # Calcolo esito globale: considera solo i moduli NON esclusi
    _pass_checks = []
    _insert_passed = getattr(r682, "insert_ranges_passed", None)
    if "ctp682" not in excluded:
        _pass_checks += [r682.linearity_passed, r682.thickness_passed]
        if _insert_passed is not None:
            _pass_checks.append(_insert_passed)
    if "ctp714" not in excluded: _pass_checks.append(r714.passed)
    if "ctp515" not in excluded: _pass_checks.append(r515.passed)
    if "ctp712" not in excluded: _pass_checks.append(r712.passed)
    overall  = all(_pass_checks) if _pass_checks else None

    unit682  = "HU" if r682.is_hu else "px"
    unit712  = "HU" if r712.is_hu else "px"
    _noise_tol_712 = (_ctp712.NOISE_TOLERANCE if r712.is_hu
                      else round(_ctp712.NOISE_TOLERANCE * 255.0 / 2000.0, 2))

    bead_data = getattr(r682, "bead_ramp_data", {})
    bead_mode = bead_data.get("mode")
    ramp_prefix = "F" if bead_mode == "automatic" else "R"
    bead_reason_rows = ""
    for ramp in (1, 2):
        reason = bead_data.get(f"ramp{ramp}_reason")
        if bead_mode == "manual" and f"ramp{ramp}_method" not in bead_data:
            reason = "ROI non definita"
        if reason:
            bead_reason_rows += (f'<div class="kv"><div class="lbl">Rampa {ramp_prefix}{ramp}</div>'
                                 f'<div class="val">Non misurabile · {reason}</div></div>')

    thickness_source = ""
    if r682.meas_thickness_mm > 0 and bead_mode in ("manual", "automatic"):
        if bead_mode == "manual":
            thickness_source = " · ROI manuali"
        else:
            thickness_source = " · Rampe fini riposizionate" if bead_data.get("adjusted") else " · Rampe fini automatiche"
        widths = (r682.bead_thickness_r1, r682.bead_thickness_r2)
        if bool(widths[0]) != bool(widths[1]):
            thickness_source += f" · solo {ramp_prefix}{1 if widths[0] else 2}"

    thickness_comparison_row = ""
    if comparison := bead_data.get("automatic_comparison"):
        comparison_values = [
            f"{comparison[key]:.2f} mm" if comparison[key] > 0 else "Non misurabile"
            for key in ("mean_thickness", "ramp1_thickness", "ramp2_thickness")
        ]
        thickness_comparison_row = (
            '<div class="kv"><div class="lbl">Confronto automatico FWHM</div>'
            f'<div class="val">{comparison_values[0]}<br>'
            f'F1 {comparison_values[1]} · F2 {comparison_values[2]}</div></div>'
        )

    hu_rows = ""
    hu_profile_label = _ctp682.HU_PROFILE_LABELS.get(getattr(r682, "hu_profile", ""), "Riferimento registrato")
    for r in r682.inserts:
        nom  = r.nominal_hu if r.nominal_hu is not None else "—"
        if is_600:
            diff = round(r.delta_hu, 1) if r.delta_hu is not None else "—"
            limits = f"±{_ctp682._hu_tolerance(r.name):.0f}"
            status = _badge(r.passed)
        else:
            limits = f"[{r.hu_min:g}, {r.hu_max:g}]" if r.hu_min is not None and r.hu_max is not None else "—"
            diff = _ctp682.format_hu_range_delta(getattr(r, "delta_to_range_hu", None))
            status = ('<span class="badge pass">Nel range</span>' if r.passed is True
                      else '<span class="badge fail">Fuori range</span>' if r.passed is False
                      else "—")
        hu_rows += (f"<tr><td>{r.name}</td>"
                    f"<td>{nom}</td>"
                    f"<td>{limits}</td>"
                    f"<td>{r.mean_val} {unit682}</td>"
                    f"<td>{diff}</td>"
                    f"<td>{status}</td></tr>")

    # Offset centro phantom in mm
    _cy, _cx = r682.phantom_center_rc
    # Chiave slice sensitometria: ctp682 per Catphan 700, ctp404 per Catphan 600
    _sens_key = "ctp404" if is_600 else "ctp682"
    _sens_sl = slices.get(_sens_key) or next(iter(slices.values()))
    _cy_ref  = _sens_sl.pixel_array.shape[0] / 2.0
    _cx_ref  = _sens_sl.pixel_array.shape[1] / 2.0
    _ps682   = _sens_sl.pixel_spacing_mm
    _off_h   = round((_cx - _cx_ref) * _ps682, 2)   # + = destra
    _off_v   = round((_cy - _cy_ref) * _ps682, 2)   # + = basso
    _off_str = (f"{abs(_off_h):.2f} mm {'destra' if _off_h >= 0 else 'sinistra'} "
                f"e {abs(_off_v):.2f} mm {'sotto' if _off_v >= 0 else 'sopra'} il centro")

    # Mappa deviazioni centro-periferia per nome ROI
    _dev_map = {
        "Centro": "—",
        "Top"   : f"{r712.dev_top:+.1f}",
        "Bottom": f"{r712.dev_bottom:+.1f}",
        "Right" : f"{r712.dev_right:+.1f}",
        "Left"  : f"{r712.dev_left:+.1f}",
    }
    uni_rows = "".join(
        f"<tr><td>{r.name}</td>"
        f"<td>{r.mean_val} ± {r.std_val} {unit712}</td>"
        f"<td>{_dev_map.get(r.name, '—')}</td></tr>"
        for r in [r712.roi_center, r712.roi_top, r712.roi_bottom,
                  r712.roi_right,  r712.roi_left] if r
    )
    # Ordina ROI per: contrasto nominale desc (1.0 → 0.5 → 0.3), poi diametro desc
    def _roi_sort_key(r):
        nom = getattr(r, 'nominal_contrast', 0.0)
        rpx = getattr(r, 'radius_px', 0)
        return (-nom, -rpx)
    _rois_sorted = sorted(r515.rois, key=_roi_sort_key)
    lc_rows = "".join(
        f"<tr>"
        f"<td>{r.name}"
        f"{'&nbsp;<span title=\'ROI tracciata manualmente\' style=\'color:#f59e0b;font-size:10px\'>man.</span>' if getattr(r,'manual',False) else ''}"
        f"</td>"
        f"<td style='font-weight:600;color:{"#16a34a" if r.cnr >= 1.0 else "#dc2626"}'>{r.cnr:.2f}</td>"
        f"<td>{getattr(r,'contrast_pct',0.0):+.2f}%</td>"
        f"<td>{r.d_index:.3f}</td>"
        f"<td>{r.pc:.3f}</td>"
        f"<td>{_badge(r.visible)}</td></tr>"
        for r in _rois_sorted
    )

    # ── Tabella CNR griglia contrasto × diametro ─────────────────────────────

    _cd_data = _ctp515.compute_cd_model(r515.rois, slices.get("ctp515", _sens_sl).pixel_spacing_mm)
    _cnr_table = _cd_data.get("cnr_table", {})
    _contrasts  = sorted(_cnr_table.keys(), reverse=True)  # 1.0, 0.5, 0.3
    _all_diams  = sorted({d for row in _cnr_table.values() for d in row})

    if _cnr_table:
        _th_diams = "".join(f"<th>{d:.0f}</th>" for d in _all_diams)
        _grid_rows = ""
        for c in _contrasts:
            _grid_rows += f"<tr><td><b>{c}%</b></td>"
            for d in _all_diams:
                v = _cnr_table.get(c, {}).get(d)
                _cell_style = ""
                if v is not None:
                    _color = "#1a7f3c" if v >= 1.0 else "#b91c1c"
                    _cell_style = f' style="color:{_color};font-weight:600"'
                _grid_rows += f"<td{_cell_style}>{f'{v:.1f}' if v is not None else '—'}</td>"
            _grid_rows += "</tr>"
        cnr_grid_html = f"""<h3>CNR per contrasto × diametro (mm)</h3>
  <table style="width:auto;font-size:12px">
    <thead><tr><th>Contrasto</th><th colspan="{len(_all_diams)}">Diametro (mm)</th></tr>
    <tr><th></th>{_th_diams}</tr></thead>
    <tbody>{_grid_rows}</tbody>
  </table>"""
    else:
        cnr_grid_html = ""

    scale_warn = ""
    if not _sens_sl.is_hu:
        scale_warn = """<div class="card" style="border-color:#e9c46a;background:#fffbeb;">
  <strong>&#9888; Attenzione:</strong> Le immagini sono in scala 0-255 (non HU).
  I confronti con i valori nominali HU non sono disponibili.
  Per un'analisi completa, usa i DICOM originali dal sistema CT.
</div>"""

    # ── Card PSF / LSF / MTF (CTP682 pin) ────────────────────────────────────
    _psf_type_labels = {
        "bead_0.28": "Bead 0.28 mm (W)",
        "wire_0.05": "Wire 0.05 mm (W)",
        "bead_0.18": "Bead 0.18 mm (W)",
    }
    if r682.psf_pins_data:
        # Valori in lp/mm (unità nativa del calcolo PSF)
        _mtf50_mm = round(r682.psf_mtf_50, 3) if r682.psf_mtf_50 > 0 else 0
        _mtf10_mm = round(r682.psf_mtf_10, 3) if r682.psf_mtf_10 > 0 else 0
        _mtf02_mm = round(r682.psf_mtf_02, 3) if r682.psf_mtf_02 > 0 else 0
        _nyq_mm   = round(0.5 / _sens_sl.pixel_spacing_mm * 10, 1)  # lp/cm
        _eff_psf_img = psf_img_path or r682.psf_img_path

        # Tabella MTF per tipo (wire e bead separati)
        _per = r682.psf_mtf_per_type or {}
        if _per:
            _per_rows = "".join(
                f"<tr>"
                f"<td>{_psf_type_labels.get(pt, pt)}</td>"
                f"<td>{round(d['mtf_50'],2) if d['mtf_50']>0 else '—'} lp/cm</td>"
                f"<td>{round(d['mtf_10'],2) if d['mtf_10']>0 else '—'} lp/cm</td>"
                f"<td>{round(d['mtf_02'],2) if d['mtf_02']>0 else '—'} lp/cm</td>"
                f"</tr>"
                for pt, d in _per.items()
            )
            _per_table = f"""<h3>MTF per tipo di sorgente</h3>
  <table style="width:auto"><thead>
    <tr><th>Tipo</th><th>MTF 50%</th><th>MTF 10%</th><th>MTF 2%</th></tr>
  </thead><tbody>{_per_rows}</tbody></table>"""
        else:
            _per_table = ""

        psf_card = f"""<div class="card card-break">
  <h2>CTP682 &#8212; PSF / LSF / MTF (pin puntiformi)</h2>
  <div class="meta" style="margin-bottom:8px">
    Metodo: LSF radiale &#8594; |FFT(LSF)| normalizzata per ogni pin.
    MTF per tipo = media delle curve dello stesso tipo (wire / bead separati).
  </div>
  <div class="kv-grid">
    <div class="kv"><div class="lbl">Pin indicati</div>
      <div class="val">{len(r682.psf_pins_data)}</div></div>
    <div class="kv"><div class="lbl">MTF50 (aggregata)</div>
      <div class="val">{f"{_mtf50_mm:.2f} lp/cm" if _mtf50_mm > 0 else "—"}</div></div>
    <div class="kv"><div class="lbl">MTF10 (aggregata)</div>
      <div class="val">{f"{_mtf10_mm:.2f} lp/cm" if _mtf10_mm > 0 else "—"}</div></div>
    <div class="kv"><div class="lbl">MTF2% (aggregata)</div>
      <div class="val">{f"{_mtf02_mm:.2f} lp/cm" if _mtf02_mm > 0 else "—"}</div></div>
    <div class="kv"><div class="lbl">Nyquist</div>
      <div class="val">{_nyq_mm} lp/cm</div></div>
  </div>
  {_per_table}
  {('<div class="psf-img-wrap"><img src="' + _img_b64(_eff_psf_img) + '" alt="PSF LSF MTF" style="width:100%;height:auto;display:block"></div>') if _img_b64(_eff_psf_img) else _mtf_svg_inline(r682)}
</div>"""
    else:
        psf_card = ""

    # pdf_suggested_name: calcolato QUI perché usato nella f-string html
    # Naming convention: {DataAcquisizione}_{Presidio}_{Sala}_CQ_imm
    import re as _re_pdf
    def _sfp(s, n=20):
        s = str(s or "").strip()
        s = _re_pdf.sub(r'[\\/:*?"<>|]+', "_", s)
        s = _re_pdf.sub(r'\s+', "_", s)
        return s[:n] if s else ""

    # Fallback intelligenti per Data Acquisizione
    _acq_date = raw_date if len(raw_date) == 8 else ""
    if not _acq_date:
        # Fallback: data controllo inserita dall'utente (formato YYYY-MM-DD → YYYYMMDD)
        _dc = (meta_info.get("data_controllo") or "").replace("-", "")
        if len(_dc) == 8 and _dc.isdigit():
            _acq_date = _dc
    if not _acq_date:
        # Ultimo fallback: data odierna
        _acq_date = datetime.datetime.now().strftime("%Y%m%d")

    # Fallback intelligenti per Presidio
    _presidio = _sfp(meta_info.get("presidio", ""), 30)
    if not _presidio:
        _presidio = _sfp(ref_sl.institution_name, 30)
    if not _presidio:
        _presidio = "SedeSconosciuta"

    # Fallback intelligenti per Sala
    _sala = _sfp(meta_info.get("sala", ""), 30)
    if not _sala:
        _sala = _sfp(ref_sl.station_name, 30)
    if not _sala:
        _sala = "SalaSconosciuta"

    _pdf_base = f"{_acq_date}_{_presidio}_{_sala}_CQ_imm"
    _pdf_base = _re_pdf.sub(r'_{2,}', '_', _pdf_base)
    pdf_suggested_name = _pdf_base + ".pdf"

    # Costruisco card CTP591 (slice thickness Catphan 600).
    # Visibile solo se r591 è stato passato esplicitamente (Catphan 600).
    # Per il Catphan 700 r591 resta None → card vuota → nessuna modifica.
    if r591 is not None and "ctp591" not in excluded:
        _r591_pass     = bool(getattr(r591, "thickness_passed", False))
        _r591_nominal  = float(getattr(r591, "thickness_nominal_mm", 0.0) or 0.0)
        _r591_ramp1    = float(getattr(r591, "thickness_ramp1_mm",   0.0) or 0.0)
        _r591_ramp2    = float(getattr(r591, "thickness_ramp2_mm",   0.0) or 0.0)
        _r591_mean     = float(getattr(r591, "thickness_measured_mm", 0.0) or 0.0)
        _r591_delta    = float(getattr(r591, "thickness_delta_pct", 0.0) or 0.0)
        _ctp591_slice  = slices.get("ctp591")
        _ctp591_meta   = (f'Slice: <code>{_ctp591_slice.filename}</code>'
                          f' &nbsp; z={_ctp591_slice.slice_location:.1f} mm'
                         ) if _ctp591_slice is not None else ""
        ctp591_card = f"""<div class="card card-break">
  <h2>CTP591 &#8212; Slice Thickness (Bead Geometry) &nbsp; {_badge(_r591_pass)}</h2>
  <div class="meta" style="margin-bottom:8px">{_ctp591_meta}</div>
  <div class="kv-grid">
    <div class="kv"><div class="lbl">Spessore nominale</div>
      <div class="val">{_r591_nominal:.2f} mm</div></div>
    <div class="kv"><div class="lbl">Spessore misurato</div>
      <div class="val">{_r591_mean:.2f} mm</div></div>
    <div class="kv"><div class="lbl">Δ (mis. − nom.)</div>
      <div class="val">{_r591_mean - _r591_nominal:+.2f} mm ({_r591_delta:+.1f}%)</div></div>
    <div class="kv"><div class="lbl">Rampa 1 (spessore)</div>
      <div class="val">{f"{_r591_ramp1:.2f} mm" if _r591_ramp1 > 0 else "—"}</div></div>
    <div class="kv"><div class="lbl">Rampa 2 (spessore)</div>
      <div class="val">{f"{_r591_ramp2:.2f} mm" if _r591_ramp2 > 0 else "—"}</div></div>
    <div class="kv"><div class="lbl">Esito</div>
      <div class="val">{_badge(_r591_pass)}</div></div>
  </div>
  {_mtf_svg_591(r591)}
</div>"""
    else:
        ctp591_card = ""

    # Genera HTML immagini
    images_html_content = _generate_images_section(output_dir, excluded)

    _report_title = "Catphan 600 Report QC" if is_600 else "Catphan 700 Report QC"

    # ── Logo dinamico basato su hospital ──────────────────────────────────────
    _hospital = meta_info.get("hospital", "mauriziano")
    if _hospital == "sanluigi":
        _logo_file = "logoSanLuigiOrbassano.png"
        _hospital_label = "A.O.U. San Luigi Gonzaga &middot; Orbassano"
    else:
        _logo_file = "logo-mauriziano.jpg"
        _hospital_label = "A.O. Ospedale Mauriziano &middot; Torino"
    # Embed logo as base64
    _logo_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), _logo_file)
    _logo_b64 = _img_b64(_logo_path)
    if not _logo_b64:
        # Fallback: try relative to input_dir parent
        _logo_path = os.path.join(os.path.dirname(input_dir) if input_dir else ".", _logo_file)
        _logo_b64 = _img_b64(_logo_path)

    html = f"""<!DOCTYPE html>
<html lang="it"><head><meta charset="UTF-8">
<title>{_report_title}</title>
<style>
:root{{--pass:#1a7f3c;--fail:#b91c1c;--na:#6b7280;
      --primary:#1e3a5f;--border:#e2e8f0;--bg:#f8fafc}}
*{{box-sizing:border-box;margin:0;padding:0}}
/* ── Layout pagina ── */
body{{font-family:Georgia,'Times New Roman',serif;background:var(--bg);
     color:#1e293b;font-size:14px;
     padding:20px;padding-top:66px;
     max-width:960px;margin:0 auto}}
h1{{font-size:1.5em;color:var(--primary);margin-bottom:5px;font-weight:700}}
h2{{font-size:1.15em;color:var(--primary);margin:18px 0 8px;
   border-bottom:2px solid var(--primary);padding-bottom:4px;font-weight:700}}
h3{{font-size:0.98em;margin:10px 0 5px;color:#334155;font-weight:600}}
.hdr{{margin-bottom:14px}}
.hdr-center{{display:flex;flex-direction:column;align-items:center;
             text-align:center;gap:6px;padding:8px 0 12px}}
.logo-mauriziano{{height:50px;width:auto;border-radius:5px}}
.hdr-center-titles{{display:flex;flex-direction:column;gap:3px;align-items:center}}
.hdr-titles{{display:flex;flex-direction:column;gap:2px}}
.sci-label{{font-size:11px;color:#5eead4;font-weight:600;letter-spacing:0.02em}}
.meta{{font-size:11px;color:#64748b;text-align:center}}
.card{{background:#fff;border:1px solid var(--border);
      border-radius:7px;padding:12px 14px;margin-bottom:14px}}
.badge{{display:inline-block;padding:2px 9px;border-radius:12px;
       font-size:11px;font-weight:bold;color:#fff;white-space:nowrap}}
.badge.pass{{background:var(--pass)}}
.badge.fail{{background:var(--fail)}}
.badge.na{{background:var(--na)}}
table{{width:100%;border-collapse:collapse;margin-top:8px;font-size:12.5px}}
th{{background:#dbeafe;color:var(--primary);padding:6px 10px;
   text-align:left;border:1px solid var(--border);font-size:11.5px;font-weight:700}}
td{{padding:5px 10px;border:1px solid var(--border);font-size:12.5px}}
tr:nth-child(even){{background:#f1f5f9}}
.kv-grid{{display:grid;
         grid-template-columns:repeat(auto-fill,minmax(170px,1fr));
         gap:8px;margin-bottom:12px}}
.kv{{background:#f1f5f9;border-radius:5px;padding:8px 12px;
    border-left:3px solid #bfdbfe}}
.kv .lbl{{font-size:11px;color:#64748b;margin-bottom:2px;font-weight:500}}
.kv .val{{font-size:14px;font-weight:700}}
.img{{max-width:100%;border:1px solid var(--border);border-radius:4px;margin-top:8px}}
.noimg{{color:var(--na);font-style:italic;font-size:11px;margin-top:5px}}

/* ── SVG plot — contenitori con max-height su schermo ── */
.svg-schema{{display:block;max-width:280px;margin:10px auto}}
.svg-schema svg{{width:100%;height:auto}}
/* Su schermo: width:100% + height:auto — l'SVG si espande secondo il viewBox,
   nessun overflow:hidden che tagli il contenuto. */
.svg-linearita{{display:block;margin:10px 0}}
.svg-linearita svg{{width:100%;height:auto}}
.svg-gauge{{display:block;margin:10px 0}}
.svg-gauge svg{{width:100%;height:auto}}
.svg-bar{{display:block;margin:10px 0}}
.svg-bar svg{{width:100%;height:auto}}
.svg-nps{{display:block;margin:10px 0}}
.svg-nps svg{{width:100%;height:auto}}

/* PSF/MTF: immagine raster — max 380px di altezza su schermo */
.psf-img-wrap{{border:1px solid #334155;background:#0f172a;
               border-radius:5px;overflow:hidden;margin-top:10px}}
.psf-img-wrap img{{width:100%;height:auto;max-height:380px;
                   object-fit:contain;display:block}}

/* ── Immagini DICOM screenshot ── */
.screenshots-grid{{display:grid;grid-template-columns:repeat(2,1fr);
                   gap:14px;margin:12px 0}}
.screenshot-cell{{page-break-inside:avoid}}
.screenshot-cell p{{font-size:0.78em;font-weight:600;color:#64748b;
                    margin:0 0 4px;text-transform:uppercase;letter-spacing:.04em}}
.screenshot-cell .dicom-img-wrap{{border:1px solid #334155;background:#0f172a;
                                   border-radius:5px;overflow:hidden;line-height:0}}
.screenshot-cell .dicom-img-wrap img{{width:100%;height:auto;
                                       max-height:320px;object-fit:contain;display:block}}

/* ── Toolbar ── */
.toolbar{{position:fixed;top:0;left:0;right:0;z-index:999;
          background:var(--primary);padding:6px 18px;
          display:flex;align-items:center;gap:10px;
          box-shadow:0 2px 8px rgba(0,0,0,.25)}}
.toolbar span{{color:#fff;font-size:12px;font-weight:600;
               font-family:'Segoe UI',Arial,sans-serif;margin-right:6px}}
.tbtn{{display:inline-flex;align-items:center;gap:5px;
       padding:5px 12px;border:none;border-radius:6px;
       font-size:12px;font-weight:600;cursor:pointer;
       font-family:'Segoe UI',Arial,sans-serif;transition:filter .15s}}
.tbtn:hover{{filter:brightness(1.15)}}
.tbtn-print{{background:#22c55e;color:#fff}}
.tbtn-pdf{{background:#f59e0b;color:#fff}}
.tbtn-top{{background:#475569;color:#fff}}

/* ══════════════════════════════════════════
   STAMPA — A4 portrait, 12mm margins
   Area utile ≈ 186×273 mm
   ══════════════════════════════════════════ */
@page{{size:A4 portrait;margin:13mm 12mm 12mm 12mm}}

@media print{{
  /* ── Forza stampa colori di sfondo (badge, grafici) ── */
  *{{-webkit-print-color-adjust:exact!important;print-color-adjust:exact!important;color-adjust:exact!important}}

  /* ── Reset layout ── */
  html,body{{margin:0!important;padding:0!important;
             background:#fff;max-width:100%;width:100%}}
  .toolbar{{display:none !important}}

  /* ── Tipografia compatta ── */
  body{{font-size:11px;line-height:1.35}}
  h1{{font-size:1.3em;margin-bottom:4px}}
  h2{{font-size:1.1em;margin:8px 0 4px;padding-bottom:3px}}
  h3{{font-size:0.95em;margin:6px 0 3px}}

  /* ── Header ── */
  .hdr-center{{padding:4px 0 8px}}
  .logo-mauriziano{{height:40px}}
  .sci-label{{font-size:10px}}
  .meta{{font-size:10px}}

  /* ── Card: flusso libero — nessun page-break-inside su nessuna card.
     Il browser distribuisce il contenuto sulle pagine naturalmente.
     Solo h2 tiene il titolo ancorato al contenuto successivo.       ── */
  .card{{margin-bottom:3mm;padding:6px 8px;border-radius:3px;
         page-break-inside:auto}}
  .card-nobreak{{page-break-inside:auto}}
  .card-break{{page-break-inside:auto}}
  h2{{page-break-after:avoid}}

  /* ── Tabelle ── */
  table{{font-size:10px;margin-top:4px}}
  th{{font-size:9.5px;padding:3px 6px}}
  td{{font-size:10px;padding:3px 6px}}
  tr{{line-height:1.3}}

  /* ── KV grid ── */
  .kv-grid{{gap:4px;margin-bottom:6px;
            grid-template-columns:repeat(auto-fill,minmax(140px,1fr))}}
  .kv{{padding:4px 8px;border-radius:3px}}
  .kv .lbl{{font-size:9px;margin-bottom:1px}}
  .kv .val{{font-size:11px}}

  /* ── Badge ── */
  .badge{{font-size:9px;padding:2px 6px}}

  /* ── SVG: scala proporzionale, altezza adattiva ──
     Usiamo max-height senza overflow:hidden per non tagliare,
     ma scalando l'intero SVG tramite width/height auto.       ── */
  .svg-schema{{max-width:220px;margin:10px auto}}
  .svg-schema svg{{width:100%;height:auto}}

  /* Per gli altri SVG: contenitore con max-height + aspect-ratio
     mantenuto via width:auto sull'svg stesso                   */
  .svg-linearita{{display:block;max-height:320px}}
  .svg-linearita svg{{width:100%;height:auto;max-height:320px}}

  .svg-gauge{{display:block;max-height:200px}}
  .svg-gauge svg{{width:100%;height:auto;max-height:200px}}

  .svg-bar{{display:block;max-height:220px}}
  .svg-bar svg{{width:100%;height:auto;max-height:220px}}

  .svg-nps{{display:block;max-height:180px}}
  .svg-nps svg{{width:100%;height:auto;max-height:180px}}

  /* ── PSF ── */
  .psf-img-wrap img{{max-height:320px;object-fit:contain}}

  /* ── Screenshot DICOM ── */
  .screenshots-grid{{gap:6px}}
  .screenshot-cell .dicom-img-wrap img{{max-height:200px}}
  .screenshot-cell p{{font-size:0.62em}}

  /* ── Sezione immagini: nuova pagina ── */
  .section-immagini{{page-break-before:always}}

  /* ── Note e Conclusioni: evita salto a metà firma ── */
  .card-break .conclusioni-firma{{page-break-inside:avoid}}
}}
</style></head><body>

<!-- ── Toolbar stampa / PDF ── -->
<div class="toolbar">
  <span>{_report_title.replace(" Report QC", "")} &#8212; Report QC</span>
  <button class="tbtn tbtn-print" onclick="window.print()">
    🖨 Stampa
  </button>
  <button class="tbtn tbtn-pdf" onclick="_savePdf()"
          title="Suggerisce nome file e apre dialog stampa → Salva come PDF">
    📄 Salva PDF
  </button>
  <button class="tbtn tbtn-top" onclick="document.getElementById('top').scrollIntoView({{behavior:'smooth'}})">
    ↑ Inizio
  </button>
  <span id="pdf-name-hint" style="font-size:11px;color:#93c5fd;margin-left:8px"></span>
</div>
<script>
(function(){{
  var suggested = "{pdf_suggested_name}";
  if(suggested) {{
    document.getElementById('pdf-name-hint').textContent = "PDF: " + suggested;
  }}
  window._savePdf = function(){{
    if(suggested) {{
      var old = document.title;
      document.title = suggested.replace(/\\.pdf$/i, "");
      window.print();
      setTimeout(function(){{ document.title = old; }}, 2000);
    }} else {{
      window.print();
    }}
  }};
}})();
</script>

<div id="top" class="hdr">
  <div class="hdr-center">
    {f'<img src="{_logo_b64}" class="logo-mauriziano" alt="{_hospital_label}" />' if _logo_b64 else ''}
    <div class="hdr-titles">
      <h1>{_report_title.replace(" Report QC", "")} &#8212; Report QC</h1>
      <div class="sci-label">S.C.I. Fisica Sanitaria &nbsp;&middot;&nbsp; {_hospital_label}</div>
      <div class="meta">
        <strong>{ref_sl.institution_name or '—'}</strong>
        &nbsp;|&nbsp; <strong>{ref_sl.model_name or '—'}</strong>
        &nbsp;|&nbsp; Stazione: <strong>{ref_sl.station_name or '—'}</strong>
        &nbsp;|&nbsp; Data esame: <strong>{fmt_date}</strong>
      </div>
      <div class="meta" style="margin-top:3px">
        Data analisi: <strong>{now}</strong>
        &nbsp;|&nbsp;
      </div>
    </div>
  </div>
</div>

{equip_card}

{meta_card}

{scale_warn}

<div class="card card-nobreak">
  <h2>Parametri di analisi</h2>
  <div class="meta">
    {f'Tolleranza HU: <b>±{HU_TOLERANCE} HU</b>' if is_600 else 'HU: <b>intervallo per materiale</b>'} &nbsp;|&nbsp;
    Scaling: <b>±{SCALING_TOLERANCE} mm</b> &nbsp;|&nbsp;
    Spessore: <b>±{_ctp682._thickness_tolerance(_sens_sl.slice_thickness_mm)} mm</b> (adattiva) &nbsp;|&nbsp;
    CNR soglia: <b>{CNR_THRESHOLD}</b> &nbsp;|&nbsp;
    Uniformità: <b>±{UNIFORMITY_TOLERANCE} HU</b>
  </div>
</div>

{"" if "ctp682" in excluded else f'''
<div class="card card-break">
  <h2>CTP682 &#8212; Sensitometria e Spessore di Strato
    &nbsp; {_badge(r682.linearity_passed and r682.thickness_passed and _insert_passed)
             if _insert_passed is not None else _badge(r682.linearity_passed)}</h2>
  <div class="meta" style="margin-bottom:8px">
    Slice: <code>{_sens_sl.filename}</code>
    &nbsp; z={_sens_sl.slice_location:.1f} mm
    &nbsp; Scala: <b>{"HU" if r682.is_hu else "0-255 (non-HU)"}</b>
    &nbsp; Inserti: <b>{r682.n_assigned}/{r682.n_found} assegnati</b><br>
  </div>
  <div class="kv-grid">
    <div class="kv"><div class="lbl">Centro trovato</div>
      <div class="val" style="font-family:monospace">
        row&nbsp;{r682.phantom_center_rc[0]:.0f}&nbsp;&nbsp;col&nbsp;{r682.phantom_center_rc[1]:.0f}
      </div></div>
    <div class="kv"><div class="lbl">Centro desiderato</div>
      <div class="val" style="font-family:monospace">
        row&nbsp;{_sens_sl.pixel_array.shape[0]/2:.0f}&nbsp;&nbsp;col&nbsp;{_sens_sl.pixel_array.shape[1]/2:.0f}
      </div></div>
    <div class="kv"><div class="lbl">Offset fantoccio</div>
      <div class="val">{_off_str}</div></div>
    <div class="kv"><div class="lbl">Linearità HU</div>
      <div class="val">{_badge(r682.linearity_passed)}{f" (R²={r682.linearity_r2:.5f})" if r682.linearity_r2 > 0 else ""}</div></div>
    <div class="kv"><div class="lbl">Energia efficace fascio</div>
      <div class="val">{f"{r682.effective_kev} keV  (R²={r682.eff_r_squared})" if r682.effective_kev else "Non calcolata"}</div></div>
    <div class="kv"><div class="lbl">Pixel Spacing nominale (DICOM)</div>
      <div class="val">{_sens_sl.pixel_spacing_mm:.4f} mm</div></div>
    <div class="kv"><div class="lbl">Spessore misurato</div>
      <div class="val">{f"{r682.meas_thickness_mm} mm{thickness_source}" if r682.meas_thickness_mm > 0 and r682.meas_thickness_mm < 20 else "Non misurabile"}</div></div>
    <div class="kv"><div class="lbl">Spessore nominale</div>
      <div class="val">{_sens_sl.slice_thickness_mm} mm</div></div>
    <div class="kv"><div class="lbl">Spessore</div>
      <div class="val">{_badge(r682.thickness_passed) if r682.meas_thickness_mm > 0 and r682.meas_thickness_mm < 20 else '<span class="badge na">N/A</span>'}</div></div>
    {f'<div class="kv"><div class="lbl">Rampa {ramp_prefix}1 ({r682.bead_n_peaks_r1} picchi)</div><div class="val">{r682.bead_thickness_r1} mm</div></div>' if r682.bead_thickness_r1 > 0 else ""}
    {f'<div class="kv"><div class="lbl">Rampa {ramp_prefix}2 ({r682.bead_n_peaks_r2} picchi)</div><div class="val">{r682.bead_thickness_r2} mm</div></div>' if r682.bead_thickness_r2 > 0 else ""}
    {bead_reason_rows}
    {thickness_comparison_row}
  </div>
  <h3>Valori ROI materiali{f" · {hu_profile_label}" if not is_600 else ""}</h3>
  <table><thead>
    <tr><th>Materiale</th><th>Nom. HU</th><th>{"Toll." if is_600 else "Range HU"}</th>
      <th>Misurato ({unit682})</th><th>{"&#916; HU" if is_600 else "&#916; dal range (HU)"}</th><th>Esito</th></tr>
  </thead><tbody>{hu_rows}</tbody></table>
  <div class="svg-schema">{_inserts_svg(r682)}</div>
  <div class="svg-linearita">{_sensitometry_svg(r682, unit682)}</div>
</div>

{psf_card}
'''}

{ctp591_card}

{_build_multi_thickness_card(thickness_buffer)}

{"" if "ctp714" in excluded else _build_714_card(r714, slices, images)}

{"" if "ctp515" in excluded else f'''
<div class="card card-break">
  <h2>CTP515 &#8212; Low Contrast &nbsp; {_badge(r515.passed)}</h2>
  <div class="meta" style="margin-bottom:8px">
    Slice: <code>{slices.get("ctp515", _sens_sl).filename}</code>
    &nbsp; z={slices.get("ctp515", _sens_sl).slice_location:.1f} mm</div>
  {_lc_kv_and_cd(r515, slices.get("ctp515", _sens_sl).pixel_spacing_mm)}
  {cnr_grid_html}
  <h3>Dettaglio ROI</h3>
  <table><thead>
    <tr><th title='Nome dell\'inserto: diametro fisico e livello di contrasto nominale'>Inserto</th><th title='Contrast-to-Noise Ratio = |HU_obj − HU_bg| / σ_bg  (soglia: ≥1.0)'>CNR</th><th title='Contrasto misurato = (HU_obj − HU_bg) / |HU_bg| × 100  (valore relativo al background locale)'>ΔHU/BG %</th><th title='Indice di detezione di Rose: d\' = |HU_obj − HU_bg| / √(½σ_obj² + ½σ_bg²)  — d\'>1 = oggetto statisticamente distinguibile'>d\' (Rose)</th><th title='Probabilità di risposta corretta: PC = 0.5 + 0.5 · erf(d\'/√2)  — PC>0.84 ≈ visibile con certezza 84%'>PC (erf)</th><th title='Visibile se CNR ≥ 1.0'>Visibile</th></tr>
  </thead><tbody>{lc_rows}</tbody></table>
</div>
'''}

{"" if "ctp712" in excluded else f'''
<div class="card card-break">
  <h2>CTP712 &#8212; Uniformità &nbsp; {_badge(r712.passed)}</h2>
  <div class="meta" style="margin-bottom:8px">
    Slice: <code>{slices.get("ctp712", slices.get("ctp486", _sens_sl)).filename}</code>
    &nbsp; z={slices.get("ctp712", slices.get("ctp486", _sens_sl)).slice_location:.1f} mm
    &nbsp; Scala: <b>{"HU" if r712.is_hu else "0-255 (non-HU)"}</b>
  </div>
  <div style="display:flex;gap:32px;align-items:flex-start;flex-wrap:wrap;margin-bottom:16px">
    <div class="kv-grid" style="flex:0 0 auto">
      <div class="kv"><div class="lbl">Uniformity Index (ROI)</div>
        <div class="val">{r712.uniformity_index} {unit712}</div></div>
      <div class="kv"><div class="lbl">UI profilo continuo</div>
        <div class="val">{r712.profile_ui:.2f} {unit712} &nbsp;{_badge(r712.profile_ui_passed)}</div></div>
      <div class="kv"><div class="lbl">INU</div>
        <div class="val">{r712.integral_non_uniformity} %</div></div>
      <div class="kv"><div class="lbl">Tolleranza UI</div>
        <div class="val">±{UNIFORMITY_TOLERANCE} {unit712}</div></div>
      <div class="kv"><div class="lbl">Dev. media centro-periferia</div>
        <div class="val">{r712.dev_mean:+.2f} ± {r712.dev_std:.2f} {unit712}</div></div>
      <div class="kv"><div class="lbl">Noise (σ periferiche)</div>
        <div class="val">{r712.noise_mean:.2f} {unit712} &nbsp;(lim &lt; {_noise_tol_712}) &nbsp;{_badge(r712.noise_passed)}</div></div>
      <div class="kv"><div class="lbl">Mean CT# (centro)</div>
        <div class="val">{r712.mean_ct_center:.1f} {unit712}{" &nbsp;(att. 12 \u00b1 10)" if r712.is_hu else " &nbsp;(scala 0-255, N/A)"} &nbsp;{_badge(r712.mean_ct_passed) if r712.is_hu else ""}</div></div>
    </div>
    <div style="flex:1 1 auto;min-width:260px">
      <h3 style="margin-bottom:6px">Valori ROI</h3>
      <table style="width:100%"><thead>
        <tr><th>ROI</th><th>Media ± std</th><th>Δ da centro</th></tr>
      </thead><tbody>{uni_rows}</tbody></table>
    </div>
  </div>
  <div class="svg-bar">{_uni_svg(r712, unit712)}</div>
  <div class="svg-nps">{_profile_svg(r712, unit712)}</div>
</div>
'''}

<div class="card card-break" style="page-break-inside:avoid">
  <p style="font-size:13px;color:#475569;margin-bottom:4px">Note:</p>
  <div contenteditable="true" style="border:1px solid #e2e8f0;border-radius:4px;
       min-height:48px;padding:8px;font-size:13px;color:#1e293b;margin-bottom:18px"
       data-placeholder="(inserire note)"></div>
  <h2>Conclusioni</h2>

  <p style="margin-bottom:10px;font-size:13px;color:#475569">
    Giudizio sulla qualità tecnica delle attrezzature medico-radiologiche ai sensi dell&#39;art.163 comma 5 del D.Lgs 31.07.2020 n.101:
  </p>
  <div style="display:flex;gap:32px;margin-bottom:14px;font-size:13px">
    <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
      <input type="checkbox" style="width:14px;height:14px"> adeguato
    </label>
    <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
      <input type="checkbox" style="width:14px;height:14px"> non adeguato
    </label>
    <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
      <input type="checkbox" style="width:14px;height:14px"> adeguato con limitazioni
    </label>
  </div>

  <div style="display:flex;justify-content:flex-end;margin-bottom:24px">
    <div style="text-align:center">
      <div style="font-size:12px;color:#64748b;margin-bottom:4px">Lo Specialista in fisica medica</div>
      <div contenteditable="true" style="border-bottom:1px solid #94a3b8;
           min-width:220px;padding:4px 8px;font-size:13px;text-align:center;color:#1e293b"
           data-placeholder="Nome e firma"></div>
    </div>
  </div>

  <p style="margin-bottom:10px;font-size:13px;color:#475569">
    Giudizio di idoneità sull&#39;uso clinico delle attrezzature medico-radiologiche ai sensi dell&#39;art.163 comma 6 del D.Lgs 31.07.2020 n.101:
  </p>
  <div style="display:flex;gap:32px;margin-bottom:14px;font-size:13px">
    <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
      <input type="checkbox" style="width:14px;height:14px"> idoneo
    </label>
    <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
      <input type="checkbox" style="width:14px;height:14px"> non idoneo
    </label>
    <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
      <input type="checkbox" style="width:14px;height:14px"> idoneo con limitazioni
    </label>
  </div>

  <p style="margin-bottom:10px;font-size:13px;color:#475569">
    Verifica del mantenimento dei criteri specifici di accettabilità dell&#39;attrezzatura ai sensi dell&#39;art.163 comma 10 del D.Lgs 31.07.2020 n.101:
  </p>
  <div style="display:flex;gap:32px;margin-bottom:18px;font-size:13px">
    <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
      <input type="checkbox" style="width:14px;height:14px"> sì
    </label>
    <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
      <input type="checkbox" style="width:14px;height:14px"> no
    </label>
  </div>

  <p style="font-size:13px;color:#475569;margin-bottom:4px">
    Opportuni interventi correttivi ai sensi dell&#39;art.163 comma 12 del D.Lgs 31.07.2020 n.101:
  </p>
  <div contenteditable="true" style="border:1px solid #e2e8f0;border-radius:4px;
       min-height:48px;padding:8px;font-size:13px;color:#1e293b;margin-bottom:18px"
       data-placeholder="(inserire interventi correttivi se necessari)"></div>

  <div style="display:flex;justify-content:space-between;align-items:flex-end;margin-top:16px">
    <div>
      <span style="font-size:13px;color:#475569">Data: </span>
      <span contenteditable="true" style="border-bottom:1px solid #94a3b8;
            min-width:120px;display:inline-block;padding:2px 8px;
            font-size:13px;color:#1e293b">{datetime.datetime.now().strftime("%d/%m/%Y")}</span>
    </div>
    <div style="text-align:center">
      <div style="font-size:12px;color:#64748b;margin-bottom:4px">Il Responsabile dell&#39;impianto radiologico</div>
      <div contenteditable="true" style="border-bottom:1px solid #94a3b8;
           min-width:220px;padding:4px 8px;font-size:13px;text-align:center;color:#1e293b"
           data-placeholder="Nome e firma"></div>
    </div>
  </div>
</div>

<style>
[contenteditable]:empty:before {{
  content: attr(data-placeholder);
  color: #94a3b8;
  font-style: italic;
}}
[contenteditable]:focus {{ outline: 2px solid #3b82f6; border-radius:2px; }}
@media print {{
  [contenteditable] {{ border-color: #cbd5e1 !important; }}
}}
</style>



<!-- ════════════════════════════════════════════════════════════════════ -->
<!-- SEZIONE IMMAGINI ANALIZZATE -->
<!-- ════════════════════════════════════════════════════════════════════ -->

<div class="section-immagini" style="margin-top:20px">
    <h2 style="font-size:1.4em;color:#1e3a5f;margin-bottom:16px;border-bottom:2px solid #1e3a5f;padding-bottom:6px">
        Immagini Analizzate
    </h2>
    
{images_html_content}
</div>

<div style="margin-top:20px;padding-top:12px;border-top:1px solid #e2e8f0;
     text-align:center;font-size:12px;color:#94a3b8;">
  <strong>S.C.I. Fisica Sanitaria</strong> &middot; A.O. Ospedale Mauriziano &middot; Torino
  &nbsp;&middot;&nbsp;
  <a href="mailto:cbracco@mauriziano.it"
     style="color:#1d4ed8;text-decoration:none;">cbracco@mauriziano.it</a>
</div>

</body></html>"""

    # ── Nome file HTML: stessa convenzione del PDF ───────────────────────────
    # Naming convention: {DataAcquisizione}_{Presidio}_{Sala}_CQ_imm.html
    import re as _re

    def _safe(s: str, maxlen: int = 20) -> str:
        """Rimuove caratteri non validi per nomi file e tronca."""
        s = str(s or "").strip()
        s = _re.sub(r'[\\/:*?"<>|]+', "_", s)
        s = _re.sub(r'\s+', "_", s)
        return s[:maxlen] if s else ""

    # Riuso gli stessi fallback calcolati per il PDF
    # (variabili _acq_date, _presidio, _sala già disponibili sopra)
    _html_base = f"{_acq_date}_{_presidio}_{_sala}_CQ_imm"
    _html_base = _re.sub(r'_{2,}', '_', _html_base)
    _fname = _html_base + ".html"

    out = os.path.join(output_dir, _fname)
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[HTML] Report salvato: {out}")
    return out


# ==============================================================================
# MAIN
# ==============================================================================

def _collect_meta_info() -> dict:
    """Dialog Tk per raccogliere le informazioni del controllo."""
    result = {}
    root   = init_tk_root()
    win    = tk.Toplevel(root)
    win.title("Informazioni controllo")
    win.resizable(False, False)
    win.grab_set()   # modale

    frm_top = tk.Frame(win, bg="#1e3a5f", pady=6)
    frm_top.pack(fill=tk.X)
    tk.Label(frm_top, text="Catphan 700 — Informazioni controllo",
             bg="#1e3a5f", fg="white",
             font=("Segoe UI", 11, "bold")).pack(padx=12)

    frm = tk.Frame(win, padx=16, pady=10)
    frm.pack(fill=tk.BOTH)
    frm.columnconfigure(1, weight=1)

    TIPI = ["Annuale (stato)", "Costanza", "Semestrale",
            "Accettazione", "Collaudo", "Altro"]

    def _row(parent, label, widget_fn, row):
        tk.Label(parent, text=label, anchor="e", width=18,
                 font=("Segoe UI", 9)).grid(row=row, column=0,
                                             sticky="e", pady=4, padx=(0, 8))
        w = widget_fn(parent)
        w.grid(row=row, column=1, sticky="ew", pady=4)
        return w

    tipo_var = tk.StringVar(value=TIPI[0])
    _row(frm, "Tipo di controllo:", lambda p: tk.OptionMenu(p, tipo_var, *TIPI), 0)

    fields = {}
    for i, (key, label) in enumerate([
        ("presidio",  "Presidio / Ospedale:"),
        ("sala",      "Sala / TC:"),
        ("operatori", "Operatori:"),
        ("note",      "Note:"),
    ], start=1):
        fields[key] = _row(frm, label,
                           lambda p: tk.Entry(p, width=40, font=("Segoe UI", 9)), i)

    def _on_ok():
        result["tipo_controllo"] = tipo_var.get()
        for key in ("presidio", "sala", "operatori", "note"):
            result[key] = fields[key].get().strip()
        win.destroy()

    frm_btn = tk.Frame(win, pady=8)
    frm_btn.pack()
    tk.Button(frm_btn, text="✔  Conferma", width=14,
              bg="#1a7f3c", fg="white", font=("Segoe UI", 10, "bold"),
              command=_on_ok).pack(side=tk.LEFT, padx=8)
    tk.Button(frm_btn, text="Salta", width=10,
              command=lambda: win.destroy()
              ).pack(side=tk.LEFT, padx=4)

    root.wait_window(win)
    return result


def main():
    print("=" * 60)
    print("  Catphan 700 — Analisi QC")
    print("=" * 60)

    root = init_tk_root()

    print("[GUI] Seleziona la cartella della serie CT...")
    input_dir = filedialog.askdirectory(title="Serie CT Catphan 700", parent=root)
    if not input_dir:
        print("[ERRORE] Nessuna cartella."); sys.exit(1)

    print("[GUI] Seleziona la cartella di output...")
    output_dir = filedialog.askdirectory(title="Cartella output", parent=root)
    if not output_dir:
        print("[ERRORE] Nessuna cartella output."); sys.exit(1)

    print("\n[STEP 1] Caricamento serie DICOM...")
    slices = load_series(input_dir)
    if len(slices) < 4:
        print(f"[ERRORE] Solo {len(slices)} slice valide."); sys.exit(1)

    print("\n[STEP 2] Raccolta informazioni controllo...")
    meta_info = _collect_meta_info()

    print("\n[STEP 3] Selezione slice per modulo...")
    selected = select_slices_interactively(slices)

    print("\n[STEP 4] Apertura notebook di analisi...")
    from analysis_notebook import run_analysis_notebook
    results, images = run_analysis_notebook(root, selected, output_dir,
                                            meta_info=meta_info)

    r682 = results.get("ctp682", _ctp682.Ctp682Results())
    r714 = results.get("ctp714", _ctp714.Ctp714Results())
    r515 = results.get("ctp515", _ctp515.Ctp515Results())
    r712 = results.get("ctp712", _ctp712.Ctp712Results())

    if "ctp682" not in results and "ctp714" not in results:
        print("\n[INFO] Nessun risultato — chiusura.")
        return

    print("\n[STEP 5] Report HTML...")
    html_path = generate_html_report(
        selected, r682, r714, r515, r712, images, input_dir, output_dir,
        meta_info=meta_info, psf_img_path=getattr(r682, "psf_img_path", ""))

    print("\n" + "=" * 60)
    print("  RIEPILOGO FINALE")
    print("=" * 60)
    print(f"  CTP682 linearità : {'PASS' if r682.linearity_passed else 'FAIL'}")
    print(f"  CTP682 spessore  : {'PASS' if r682.thickness_passed else 'FAIL'}")
    if r682.effective_kev:
        print(f"  CTP682 eff. keV  : {r682.effective_kev} keV  R²={r682.eff_r_squared}")
    print(f"  CTP714 MTF50%    : {r714.mtf_50} lp/mm")
    print(f"  CTP714 MTF10%    : {r714.mtf_10} lp/mm")
    print(f"  CTP515 visibili  : {r515.n_visible}/{len(r515.rois)}")
    print(f"  CTP712 UI        : {r712.uniformity_index}")
    print(f"  CTP712 INU       : {r712.integral_non_uniformity} %")
    print(f"  CTP712 Dev c-p   : {r712.dev_mean:+.2f} ± {r712.dev_std:.2f}")
    print(f"\n  Output: {output_dir}")
    print(f"  Report: {html_path}")
    print("=" * 60)


if __name__ == "__main__":
    main()
