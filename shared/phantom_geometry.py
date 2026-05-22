"""
shared/phantom_geometry.py
--------------------------
Geometria phantom Catphan: rilevamento centro, misura ROI circolari, offset.

Estratto da catphan700_custom.py — qui SENZA dipendenze Tkinter/theme.

Espone:
    - RoiMeasurement                : dataclass misura ROI
    - adaptive_threshold()          : soglia phantom/sfondo
    - find_phantom_center()         : Hough + raffinamento simmetria radiale
    - find_phantom_center_large()   : variante per disco grande (CTP712)
    - circular_roi_mask()           : maschera booleana cerchio
    - measure_roi()                 : misura mean/std su ROI circolare
    - offset_center()               : centro ROI a (dist_mm, angle_deg)
    - draw_circle()                 : helper matplotlib (rinominato senza _)
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np
import matplotlib.pyplot as plt
from scipy import ndimage
from skimage.transform import hough_circle, hough_circle_peaks
from skimage.filters import sobel


# ==============================================================================
# COSTANTI DEFAULT
# ==============================================================================

# Tolleranza HU di default (valore preso da ctp682, era HU_TOLERANCE)
DEFAULT_HU_TOLERANCE   = 50.0
# Raggio phantom default per Catphan 600/700 (sezione modulare)
DEFAULT_PHANTOM_RADIUS_MM = 100.0


# ==============================================================================
# DATACLASS
# ==============================================================================

@dataclass
class RoiMeasurement:
    """Misura su ROI circolare."""
    name      : str
    center_rc : tuple
    radius_px : int
    mean_val  : float
    std_val   : float
    nominal_hu: Optional[float] = None
    passed    : Optional[bool]  = None


# ==============================================================================
# SOGLIA PHANTOM/SFONDO
# ==============================================================================

def adaptive_threshold(arr: np.ndarray) -> float:
    """
    Soglia adattiva per separare phantom da sfondo.

    Funziona sia con HU (-1024..3071) che con 0-255.
    Soglia = p5 + 25% del range dinamico (p5 → p95).
    """
    p_lo = np.percentile(arr, 5)
    p_hi = np.percentile(arr, 95)
    return p_lo + (p_hi - p_lo) * 0.25


# ==============================================================================
# RILEVAMENTO CENTRO PHANTOM
# ==============================================================================

def _build_phantom_mask(arr: np.ndarray) -> np.ndarray:
    """
    Costruisce la maschera del phantom: blur → soglia → riempi → mantieni
    componente connessa più grande.
    """
    from skimage.filters import gaussian as _gauss

    arr_b  = _gauss(arr, sigma=2.0)
    thresh = adaptive_threshold(arr_b)
    mask   = ndimage.binary_fill_holes(arr_b > thresh).astype(np.uint8)

    labeled, n = ndimage.label(mask)
    if n > 1:
        sizes   = ndimage.sum(mask, labeled, range(1, n + 1))
        largest = int(np.argmax(sizes)) + 1
        mask    = (labeled == largest).astype(np.uint8)

    return ndimage.binary_fill_holes(mask).astype(np.uint8)


def _radial_variance(arr_clamp: np.ndarray, cy_c: float, cx_c: float,
                      r_px: float) -> float:
    """
    Varianza radiale: somma su 8 raggi della varianza dei valori campionati
    su 360 punti angolari. Minima al centro vero del phantom (simmetria
    massima).
    """
    n_ang, n_r = 360, 8
    rmax       = r_px * 0.55
    angles     = np.linspace(0, 2 * np.pi, n_ang, endpoint=False)
    tv         = 0.0

    for k in range(1, n_r + 1):
        r    = rmax * k / n_r
        rows = cy_c - r * np.sin(angles)
        cols = cx_c + r * np.cos(angles)
        r0   = np.clip(rows.astype(int), 0, arr_clamp.shape[0] - 2)
        c0   = np.clip(cols.astype(int), 0, arr_clamp.shape[1] - 2)
        dr   = rows - r0
        dc   = cols - c0
        v = (arr_clamp[r0,     c0    ] * (1 - dr) * (1 - dc)
           + arr_clamp[r0 + 1, c0    ] * dr       * (1 - dc)
           + arr_clamp[r0,     c0 + 1] * (1 - dr) * dc
           + arr_clamp[r0 + 1, c0 + 1] * dr       * dc)
        tv += np.var(v)
    return tv


def _refine_center_radial(arr: np.ndarray, mask: np.ndarray,
                           cy0: float, cx0: float, r_px: float) -> Tuple[int, int]:
    """
    Raffina il centro minimizzando la varianza radiale.

    Procedura a tre stadi:
      1. griglia grossolana ±12px passo 2px
      2. griglia media      ±3px  passo 1px
      3. griglia fine       ±1px  passo 0.5px
    """
    mask_bool = mask.astype(bool)
    p10 = float(np.percentile(arr[mask_bool], 10))
    p90 = float(np.percentile(arr[mask_bool], 90))
    arr_clamp = np.clip(arr.astype(float), p10, p90)

    best_var = _radial_variance(arr_clamp, cy0, cx0, r_px)
    best_cy, best_cx = cy0, cx0

    # Stadio 1: ±12px passo 2
    for dy in range(-12, 13, 2):
        for dx in range(-12, 13, 2):
            if dy == 0 and dx == 0:
                continue
            v = _radial_variance(arr_clamp, cy0 + dy, cx0 + dx, r_px)
            if v < best_var:
                best_var, best_cy, best_cx = v, cy0 + dy, cx0 + dx

    # Stadio 2: ±3px passo 1
    mcy, mcx = best_cy, best_cx
    for dy in range(-3, 4):
        for dx in range(-3, 4):
            if dy == 0 and dx == 0:
                continue
            v = _radial_variance(arr_clamp, mcy + dy, mcx + dx, r_px)
            if v < best_var:
                best_var, best_cy, best_cx = v, mcy + dy, mcx + dx

    # Stadio 3: ±1px passo 0.5
    fcy, fcx = best_cy, best_cx
    for dy2 in [-1.0, -0.5, 0.0, 0.5, 1.0]:
        for dx2 in [-1.0, -0.5, 0.0, 0.5, 1.0]:
            if dy2 == 0.0 and dx2 == 0.0:
                continue
            v = _radial_variance(arr_clamp, fcy + dy2, fcx + dx2, r_px)
            if v < best_var:
                best_var, best_cy, best_cx = v, fcy + dy2, fcx + dx2

    return int(round(best_cy)), int(round(best_cx))


def _find_phantom_center_generic(arr: np.ndarray, ps: float,
                                  phantom_radius_mm: float,
                                  hough_radius_factor: Tuple[float, float],
                                  hough_dist_threshold_mm: float,
                                  log_tag: str) -> Tuple[int, int]:
    """
    Rilevamento centro phantom generico, parametrizzabile per dimensioni
    diverse (Catphan 600/700, sezioni interne/esterne).
    """
    r_px = phantom_radius_mm / ps
    mask = _build_phantom_mask(arr)

    # Centroide
    inner = mask.copy()
    inner[:10, :] = inner[-10:, :] = inner[:, :10] = inner[:, -10:] = 0
    com = ndimage.center_of_mass(inner)
    if np.isnan(com[0]) or np.isnan(com[1]):
        com = (arr.shape[0] / 2.0, arr.shape[1] / 2.0)
    com = (float(com[0]), float(com[1]))

    # Hough
    edges = sobel(mask.astype(float))
    edges = (edges > edges.max() * 0.25).astype(np.uint8)
    radii = np.arange(int(r_px * hough_radius_factor[0]),
                      int(r_px * hough_radius_factor[1]), 3)
    hres  = hough_circle(edges, radii)
    _, cx, cy, _ = hough_circle_peaks(hres, radii, num_peaks=3)

    cy0, cx0 = com
    if len(cx) > 0:
        dists  = [math.hypot(cy[i] - com[0], cx[i] - com[1]) for i in range(len(cx))]
        best_i = int(np.argmin(dists))
        if dists[best_i] * ps <= hough_dist_threshold_mm:
            cy0 = float(cy[best_i])
            cx0 = float(cx[best_i])
            print(f"    [{log_tag}] Hough OK: ({cy0:.1f},{cx0:.1f})")
        else:
            print(f"    [{log_tag}] Hough scartato (dist {dists[best_i]*ps:.1f}mm) — uso centroide")

    return _refine_center_radial(arr, mask, cy0, cx0, r_px)


def find_phantom_center(arr: np.ndarray, pixel_spacing_mm: float) -> Tuple[int, int]:
    """
    Trova il centro del phantom Catphan (sezioni modulari standard).

    Hough con raggio phantom ~100mm, intervallo ±20%.
    Usato da: ctp404, ctp528, ctp682, ctp714, ctp515.
    """
    return _find_phantom_center_generic(
        arr                      = arr,
        ps                       = pixel_spacing_mm,
        phantom_radius_mm        = DEFAULT_PHANTOM_RADIUS_MM,
        hough_radius_factor      = (0.80, 1.20),
        hough_dist_threshold_mm  = 30.0,
        log_tag                  = "CENTER",
    )


def find_phantom_center_large(arr: np.ndarray, pixel_spacing_mm: float,
                                phantom_radius_mm: float = 100.0
                                ) -> Tuple[int, int]:
    """
    Centro phantom per CTP712 (disco uniforme grande).

    Strategia a 3 livelli:
    1. Hough circle sul bordo interno (cerchio nero, raggio ~75-80mm)
       — il bordo più netto e affidabile
    2. Centroide della maschera erosa (fallback)
    3. Metodo generico Hough (ultimo fallback)
    """
    ps = pixel_spacing_mm
    from skimage.filters import gaussian as _gauss
    from skimage.transform import hough_circle, hough_circle_peaks

    # ── Metodo 1: Hough circle sul bordo interno (~75mm) ──────────────────
    # Il CTP712 mostra un cerchio nero netto (bordo del supporto interno)
    # a circa 75-80mm dal centro. Questo è il riferimento più affidabile.
    try:
        arr_f = arr.astype(float)

        # Per il bordo interno, usiamo il gradiente dell'immagine HU direttamente
        # (non la normalizzazione 0-1 che perde il contrasto HU)
        from skimage.filters import sobel as _sobel
        edges_grad = _sobel(arr_f)
        # Soglia sul gradiente: solo bordi forti (transizione acrilico/aria)
        edge_thresh = np.percentile(edges_grad, 92)
        edges = (edges_grad > edge_thresh).astype(np.uint8)

        # Cerca cerchi con raggio 65-90mm (bordo interno del disco)
        r_inner_mm = 65.0
        r_outer_mm = 90.0
        r_lo = max(10, int(r_inner_mm / ps))
        r_hi = int(r_outer_mm / ps)
        radii = np.arange(r_lo, r_hi + 1, 2)

        if len(radii) > 0:
            hres = hough_circle(edges, radii)
            acc, cx_h, cy_h, rr_h = hough_circle_peaks(
                hres, radii, num_peaks=5,
                min_xdistance=int(10.0 / ps),
                min_ydistance=int(10.0 / ps),
            )

            if len(acc) > 0:
                # Scegli il picco con accumulatore più alto
                best_i = int(np.argmax(acc))
                cy0 = float(cy_h[best_i])
                cx0 = float(cx_h[best_i])
                r_found = float(rr_h[best_i]) * ps

                # Verifica ragionevolezza: centro dentro l'immagine con margine
                margin = 30
                if (margin < cy0 < arr.shape[0] - margin and
                    margin < cx0 < arr.shape[1] - margin):
                    print(f"    [CENTER712] Hough bordo interno: ({cy0:.0f},{cx0:.0f}) "
                          f"r={r_found:.1f}mm  acc={acc[best_i]:.0f}")
                    return int(round(cy0)), int(round(cx0))
                else:
                    print(f"    [CENTER712] Hough bordo interno fuori margine, skip")
    except Exception as e:
        print(f"    [CENTER712] Hough bordo interno fallito: {e}")

    # ── Metodo 2: Centroide maschera erosa ────────────────────────────────
    try:
        arr_b = _gauss(arr.astype(float), sigma=3.0)
        if float(arr.min()) < -500:
            mask = (arr_b > -400).astype(np.uint8)
        else:
            thresh = adaptive_threshold(arr_b)
            mask = (arr_b > thresh).astype(np.uint8)

        mask = ndimage.binary_fill_holes(mask).astype(np.uint8)
        labeled, n = ndimage.label(mask)
        if n > 1:
            sizes = ndimage.sum(mask, labeled, range(1, n + 1))
            largest = int(np.argmax(sizes)) + 1
            mask = (labeled == largest).astype(np.uint8)

        # Erosione per rimuovere custodia esterna
        erosion_px = max(5, int(20.0 / ps))
        mask_eroded = ndimage.binary_erosion(mask, iterations=erosion_px).astype(np.uint8)
        if mask_eroded.sum() < 100:
            mask_eroded = mask

        com = ndimage.center_of_mass(mask_eroded)
        if not np.isnan(com[0]) and not np.isnan(com[1]):
            cy0, cx0 = float(com[0]), float(com[1])
            margin = 30
            if margin < cy0 < arr.shape[0] - margin and margin < cx0 < arr.shape[1] - margin:
                print(f"    [CENTER712] Centroide eroso: ({cy0:.0f},{cx0:.0f})")
                return int(round(cy0)), int(round(cx0))
    except Exception as e:
        print(f"    [CENTER712] Centroide eroso fallito: {e}")

    # ── Metodo 3: Fallback generico ───────────────────────────────────────
    return _find_phantom_center_generic(
        arr=arr, ps=ps, phantom_radius_mm=phantom_radius_mm,
        hough_radius_factor=(0.75, 1.25),
        hough_dist_threshold_mm=40.0, log_tag="CENTER712",
    )


# ==============================================================================
# ROI CIRCOLARI
# ==============================================================================

def circular_roi_mask(shape, center_rc, radius_px) -> np.ndarray:
    """Maschera booleana: True dentro al cerchio."""
    r, c = center_rc
    Y, X = np.ogrid[:shape[0], :shape[1]]
    return ((Y - r) ** 2 + (X - c) ** 2) <= radius_px ** 2


def measure_roi(arr: np.ndarray, center_rc, radius_px, name: str,
                nominal_hu: Optional[float] = None,
                hu_tolerance: Optional[float] = None) -> RoiMeasurement:
    """
    Misura media e std su ROI circolare.

    Se è fornito `nominal_hu`, valuta il pass/fail rispetto a `hu_tolerance`
    (default DEFAULT_HU_TOLERANCE).
    """
    if hu_tolerance is None:
        hu_tolerance = DEFAULT_HU_TOLERANCE

    mask   = circular_roi_mask(arr.shape, center_rc, radius_px)
    vals   = arr[mask]
    mean   = float(np.mean(vals))
    std    = float(np.std(vals))
    passed = (abs(mean - nominal_hu) <= hu_tolerance) if nominal_hu is not None else None

    return RoiMeasurement(
        name      = name,
        center_rc = center_rc,
        radius_px = radius_px,
        mean_val  = round(mean, 1),
        std_val   = round(std, 1),
        nominal_hu= nominal_hu,
        passed    = passed,
    )


def offset_center(center_rc, dist_mm: float, angle_deg: float,
                   pixel_spacing_mm: float) -> tuple:
    """
    Centro ROI a distanza `dist_mm` e angolo `angle_deg` dal centro phantom.

    Convenzione angolare: 0° = ore 3, antiorario (sistema matematico).
    """
    d = dist_mm / pixel_spacing_mm
    a = math.radians(angle_deg)
    return (int(round(center_rc[0] - d * math.sin(a))),
            int(round(center_rc[1] + d * math.cos(a))))


# ==============================================================================
# UTILITY PLOTTING
# ==============================================================================

def draw_circle(ax, center_rc, radius_px, color: str, lw: float = 1.5) -> None:
    """Aggiunge un cerchio matplotlib a un asse."""
    ax.add_patch(plt.Circle(
        (center_rc[1], center_rc[0]), radius_px,
        color=color, fill=False, linewidth=lw,
    ))


# Alias per retrocompatibilità con i moduli che importano _draw_circle
_draw_circle = draw_circle
