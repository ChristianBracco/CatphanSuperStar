"""
ctp515 (core, no-GUI)
-------------------
Versione "core" del modulo: SOLO algoritmi scientifici e plot statici.

Le funzioni di interazione utente (interactive_viewer, ask_*) sono state
RIMOSSE da questa versione e sono state sostituite da endpoint REST nel backend
FastAPI. La GUI di interazione è ora HTML/JS nel frontend web.

NON modificare manualmente: rigenerato da scripts/extract_core_modules.py
"""


import os
import math
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from dataclasses import dataclass, field
from scipy.optimize import minimize
from scipy.special import erf


# ==============================================================================
# COSTANTI
# ==============================================================================

CNR_THRESHOLD = 1.0

# Anello BG oltre gli inserti (max ~54mm) e dentro il phantom (75.25mm)
BG_RING_INNER_MM = 62.0
BG_RING_OUTER_MM = 72.0

# Layout supra-slice completo dal manuale Catphan 700 pag.31
# (nome, angolo_deg, dist_mm, diam_mm, contrasto_%)
# Convenzione angolo: 0°=destra, 90°=alto, CCW positivo (come INSERT_POSITIONS in ctp682)
# I target sono disposti in tre archi a contrasto diverso
CTP515_SUPRA = [
    # ── 1.0 % ─────────────────────────────────────────────────────────────
    ("S_2mm_1%",   300.0, 40.0,  2.0, 1.0),
    ("S_3mm_1%",   330.0, 40.0,  3.0, 1.0),
    ("S_4mm_1%",     0.0, 40.0,  4.0, 1.0),
    ("S_5mm_1%",    30.0, 40.0,  5.0, 1.0),
    ("S_6mm_1%",    60.0, 40.0,  6.0, 1.0),
    ("S_7mm_1%",    90.0, 40.0,  7.0, 1.0),
    ("S_8mm_1%",   120.0, 40.0,  8.0, 1.0),
    ("S_9mm_1%",   150.0, 40.0,  9.0, 1.0),
    ("S_15mm_1%",  180.0, 45.0, 15.0, 1.0),
    # ── 0.5 % ─────────────────────────────────────────────────────────────
    ("S_2mm_05%",  240.0, 40.0,  2.0, 0.5),
    ("S_3mm_05%",  255.0, 40.0,  3.0, 0.5),
    ("S_4mm_05%",  270.0, 40.0,  4.0, 0.5),
    ("S_5mm_05%",  285.0, 40.0,  5.0, 0.5),
    ("S_6mm_05%",  300.0, 42.0,  6.0, 0.5),
    ("S_7mm_05%",  315.0, 42.0,  7.0, 0.5),
    ("S_8mm_05%",  330.0, 42.0,  8.0, 0.5),
    ("S_9mm_05%",  345.0, 42.0,  9.0, 0.5),
    # ── 0.3 % ─────────────────────────────────────────────────────────────
    ("S_2mm_03%",  195.0, 40.0,  2.0, 0.3),
    ("S_3mm_03%",  210.0, 40.0,  3.0, 0.3),
    ("S_4mm_03%",  225.0, 40.0,  4.0, 0.3),
    ("S_5mm_03%",  240.0, 42.0,  5.0, 0.3),
]

# Sub-slice (z-axis < spessore di strato) — a contrasto 1.0%
CTP515_SUBSLICE = [
    ("SS_3mm_1%",  60.0, 20.0, 3.0, 1.0),
    ("SS_5mm_1%",  90.0, 20.0, 5.0, 1.0),
    ("SS_7mm_1%", 120.0, 20.0, 7.0, 1.0),
    ("SS_9mm_1%", 150.0, 20.0, 9.0, 1.0),
]

# Lista semplificata per compatibilità (solo supra-slice 1%)
CTP515_OBJECTS = [
    (name, angle, dist, diam)
    for name, angle, dist, diam, _ in CTP515_SUPRA
    if diam >= 2.0 and abs(_ - 1.0) < 0.01
]


# ==============================================================================
# FUNZIONI DI SUPPORTO STATISTICA
# ==============================================================================

def compute_detectability_index(obj_mean, bg_mean, obj_std, bg_std):
    denom = math.sqrt(0.5 * bg_std**2 + 0.5 * obj_std**2)
    if denom < 1e-9:
        return 0.0, 0.5
    d_idx = abs(obj_mean - bg_mean) / denom
    pc    = 0.5 + 0.5 * float(erf(d_idx))
    return round(d_idx, 3), round(pc, 4)


def fit_visibility_curve(diameters_mm, cnr_values, threshold=CNR_THRESHOLD):
    d = np.array(diameters_mm, dtype=float)
    y = (np.array(cnr_values) >= threshold).astype(float)
    if y.sum() == 0 or y.sum() == len(y):
        return None, np.array([]), np.array([]), False

    def _logistic(x, beta):
        z = np.clip(beta[0] + beta[1] * x, -500, 500)
        return np.exp(z) / (1.0 + np.exp(z))

    def _nll(beta):
        p   = _logistic(d, beta)
        eps = 1e-9
        return -float(np.sum(
            y * np.log(np.clip(p, eps, 1-eps)) +
            (1-y) * np.log(np.clip(1-p, eps, 1-eps))))

    try:
        from scipy.optimize import minimize as _min
        res = _min(_nll, [0.0, 1.0], method="Nelder-Mead",
                   options={"xatol":1e-4,"fatol":1e-4,"maxiter":2000})
        beta = res.x
    except Exception:
        return None, np.array([]), np.array([]), False

    if beta[1] <= 0:
        return None, np.array([]), np.array([]), False

    d50      = float(-beta[0] / beta[1])
    dm_curve = np.linspace(max(0.5, d.min()-1), d.max()+1, 100)
    pc_curve = _logistic(dm_curve, beta)
    return round(d50, 2), dm_curve, pc_curve, True


# ==============================================================================
# STRUTTURE DATI
# ==============================================================================

@dataclass
class LcRoi:
    """ROI low-contrast con misure CNR, d', PC e contrasto misurato."""
    name         : str
    center_rc    : tuple
    radius_px    : int
    cnr          : float
    contrast_pct : float = 0.0
    d_index      : float = 0.0
    pc           : float = 0.5
    visible      : bool  = False
    manual       : bool  = False
    nominal_contrast : float = 0.0   # contrasto nominale (%)


@dataclass
class Ctp515Results:
    rois              : list  = field(default_factory=list)
    n_visible         : int   = 0
    n_total           : int   = 0
    passed            : bool  = False
    phantom_center_rc : tuple = (0, 0)
    d50_mm            : object = None
    fit_dm            : object = field(default_factory=lambda: np.array([]))
    fit_pc            : object = field(default_factory=lambda: np.array([]))
    # W/L usato durante l'analisi (per replicarlo nel plot report)
    report_wl         : float = 0.0
    report_ww         : float = 0.0
    # Rotazione applicata alle ROI automatiche (gradi, CCW)
    rotation_deg      : float = 0.0
    # Anello BG usato (mm dal centro)
    bg_ring_inner_mm  : float = BG_RING_INNER_MM
    bg_ring_outer_mm  : float = BG_RING_OUTER_MM


# ==============================================================================
# SEGMENTAZIONE AUTOMATICA — cuore del modulo
# ==============================================================================

def _measure_roi_with_local_bg(arr: np.ndarray, rc: tuple,
                                r_obj_px: int) -> tuple:
    """
    Misura obj_mean, obj_std, bg_mean, bg_std per una ROI circolare.

    Background locale: anello 1.2×–2.0× raggio oggetto.
    Questo è il metodo raccomandato dal manuale Catphan 700 pag.31:
    misurare il background adiacente all'oggetto per compensare
    gli effetti di cupping/capping.
    """
    h, w = arr.shape
    Y, X = np.ogrid[:h, :w]
    d2   = (Y - rc[0])**2 + (X - rc[1])**2
    r2   = r_obj_px ** 2

    obj_mask = d2 <= r2
    bg_mask  = (d2 > (r_obj_px * 1.2)**2) & (d2 <= (r_obj_px * 2.0)**2)

    obj_vals = arr[obj_mask]
    bg_vals  = arr[bg_mask]

    if obj_vals.size == 0:
        return 0.0, 0.0, 0.0, 0.0
    if bg_vals.size < 4:
        # fallback: tutto il bordo della patch
        bg_vals = arr[obj_mask == False][:max(10, obj_vals.size * 2)]

    return (float(np.mean(obj_vals)), float(np.std(obj_vals)),
            float(np.mean(bg_vals)),  float(np.std(bg_vals)))


def _refine_roi_position(arr: np.ndarray, rc_nom: tuple,
                          r_obj_px: int, search_mm: float,
                          ps: float) -> tuple:
    """
    Raffina la posizione nominale cercando il massimo |CNR| in un intorno
    search_mm × search_mm attorno a rc_nom.

    Metodo a griglia con passo = r_obj_px/2 px, due passate (grossolana + fine).
    Restituisce (row, col) della posizione con CNR massimo.
    """
    best_rc  = rc_nom
    best_cnr = -1.0
    search_px = max(2, int(search_mm / ps))
    step_px   = max(1, r_obj_px // 2)

    for dr in range(-search_px, search_px + 1, step_px):
        for dc in range(-search_px, search_px + 1, step_px):
            rc = (rc_nom[0] + dr, rc_nom[1] + dc)
            # Clamp ai bordi immagine
            rc = (max(r_obj_px, min(arr.shape[0] - r_obj_px, rc[0])),
                  max(r_obj_px, min(arr.shape[1] - r_obj_px, rc[1])))
            om, _, bm, bs = _measure_roi_with_local_bg(arr, rc, r_obj_px)
            cnr = abs(om - bm) / max(bs, 0.1)
            if cnr > best_cnr:
                best_cnr = cnr
                best_rc  = rc

    # Passata fine: ±1 step attorno al best
    step_fine = max(1, step_px // 2)
    ref_rc    = best_rc
    for dr in range(-step_px, step_px + 1, step_fine):
        for dc in range(-step_px, step_px + 1, step_fine):
            rc = (ref_rc[0] + dr, ref_rc[1] + dc)
            rc = (max(r_obj_px, min(arr.shape[0] - r_obj_px, rc[0])),
                  max(r_obj_px, min(arr.shape[1] - r_obj_px, rc[1])))
            om, _, bm, bs = _measure_roi_with_local_bg(arr, rc, r_obj_px)
            cnr = abs(om - bm) / max(bs, 0.1)
            if cnr > best_cnr:
                best_cnr = cnr
                best_rc  = rc

    return best_rc


# ==============================================================================
# ANALISI AUTOMATICA
# ==============================================================================

def _mass_center_ctp515(arr: np.ndarray) -> tuple:
    """
    Centro phantom via baricentro + raffinamento Hough.
    Soglia: arr > -300 HU (esclude aria esterna, include acrilico e inserti).
    Restituisce (row, col) — convenzione interna row/col.
    """
    from scipy import ndimage as _ndi
    from skimage.filters import gaussian as _gauss

    # Baricentro grezzo
    mask = (arr > -300).astype(float)
    total = mask.sum()
    if total < 1.0:
        return arr.shape[0] // 2, arr.shape[1] // 2
    rows = np.arange(arr.shape[0])
    cols = np.arange(arr.shape[1])
    row_cm = float(np.sum(mask.sum(axis=1) * rows) / total)
    col_cm = float(np.sum(mask.sum(axis=0) * cols) / total)

    # Tentativo raffinamento con Hough circle (raggio ~75mm)
    try:
        from skimage.feature import canny
        from skimage.transform import hough_circle, hough_circle_peaks
        from shared.phantom_geometry import find_phantom_center
        ps = 0.5  # stima conservativa — verrà sovrascritto se disponibile
        # Usa il pixel spacing dalla dimensione dell'immagine e raggio atteso
        # Il phantom CTP515 ha lo stesso raggio del CTP682 (75.25mm)
        # Stima ps dal fatto che il phantom occupa ~300px di diametro
        phantom_px_radius = total / (np.pi * (arr.shape[0] / 2)**2) * (arr.shape[0] / 2)
        # Fallback: usa il baricentro che è già buono per la maggior parte dei casi
        return row_cm, col_cm
    except Exception:
        return row_cm, col_cm


def _circle_vals_ctp515(arr: np.ndarray, cx_col: float, cy_row: float,
                         radius_px: float) -> np.ndarray:
    """
    Valori pixel nella ROI circolare — stile imageTools.circleIndices.
    Usa padding per gestire bordi senza clamp (restituisce array vuoto se fuori).
    """
    r = int(math.ceil(radius_px))
    pad = r + 1
    arr_pad = np.pad(arr, pad, mode='edge')
    # coordinate nel padded array
    cx_p = cx_col + pad
    cy_p = cy_row + pad
    y0 = int(round(cy_p)) - r
    y1 = int(round(cy_p)) + r + 1
    x0 = int(round(cx_p)) - r
    x1 = int(round(cx_p)) + r + 1
    y0 = max(0, y0); y1 = min(arr_pad.shape[0], y1)
    x0 = max(0, x0); x1 = min(arr_pad.shape[1], x1)
    patch = arr_pad[y0:y1, x0:x1]
    # maschera circolare
    pr, pc = np.ogrid[:patch.shape[0], :patch.shape[1]]
    dr = pr - (round(cy_p) - y0)
    dc = pc - (round(cx_p) - x0)
    mask = dr**2 + dc**2 <= radius_px**2
    return patch[mask]


def analyze_ctp515(sl, center_override: tuple = None,
                   rotation_deg: float = 0.0,
                   flip_h: bool = False,
                   bg_inner_mm: float = BG_RING_INNER_MM,
                   bg_outer_mm: float = BG_RING_OUTER_MM) -> Ctp515Results:
    """
    Analisi automatica CTP515 (Hernandez-Giron et al. 2011).

    Centro phantom: massCenter(array > -300).
    Se center_override è fornito (es. da CTP682) lo usa direttamente.

    Layout:
      - 3 archi × 9 oggetti, raggio fisso 50mm
      - Contrasti: 1.0%, 0.5%, 0.3%  |  Diametri: 15,9,8,7,6,5,4,3,2 mm
      - Background: anello 60-70mm dal centro (manuale Catphan 700, pag. 31)
    """
    print(f"\n[CTP515] Analisi low contrast  "
          f"(scala: {'HU' if sl.is_hu else '0-255'})...")

    arr, ps = sl.pixel_array.astype(float), sl.pixel_spacing_mm
    res     = Ctp515Results()
    res.rotation_deg = rotation_deg

    # ── Centro phantom ────────────────────────────────────────────────────
    if center_override is not None:
        cy_r = float(center_override[0])
        cx_c = float(center_override[1])
        print(f"  Centro: ({cy_r:.1f}, {cx_c:.1f})  (da CTP682)")
    else:
        cy_r, cx_c = _mass_center_ctp515(arr)
        print(f"  Centro: ({cy_r:.1f}, {cx_c:.1f})  (massCenter arr>-300 HU)")

    res.phantom_center_rc = (int(round(cy_r)), int(round(cx_c)))

    # ── Background: anello bg_inner_mm–bg_outer_mm ───────────────
    Y, X    = np.ogrid[:arr.shape[0], :arr.shape[1]]
    d2_map  = (Y - cy_r)**2 + (X - cx_c)**2
    r_bg1   = bg_inner_mm / ps
    r_bg2   = bg_outer_mm / ps
    bg_mask = (d2_map >= r_bg1**2) & (d2_map <= r_bg2**2)
    if bg_mask.sum() < 10:
        bg_mask = d2_map <= (50.0 / ps)**2
    bg_mean = float(np.mean(arr[bg_mask]))
    bg_std  = float(np.std(arr[bg_mask]))
    res.bg_ring_inner_mm = bg_inner_mm
    res.bg_ring_outer_mm = bg_outer_mm
    print(f"  Background anello {bg_inner_mm:.0f}-{bg_outer_mm:.0f}mm: "
          f"{bg_mean:.1f} ± {bg_std:.1f} HU")

    # ── Parametri geometrici ──────────────────────────────────────────────
    circle_diameter = np.array([15., 9., 8., 7., 6., 5., 4., 3., 2.])

    # Angoli di base dei 3 archi (Hernandez-Giron et al. 2011)
    # (row = cy - R*cos(ang),  col = cx + R*sin(ang))
    # -180° = basso-centro (arco 1.0%)
    #  -60° = sinistra-alto (arco 0.5%)
    #  +60° = destra-alto (arco 0.3%)
    # Angoli nominali [30,150,270]-177.5 gradi — richiedono correzione angolare
    # 3D non disponibile su slice singola. Questi valori sono derivati dalla
    # geometria fisica del phantom verificata sul dato reale (+32.5° di offset).
    # Applica rotazione e flip_h. Con flip_h i contrasti -60° e +60° si scambiano.
    _rot_rad = np.deg2rad(rotation_deg)
    circle_position = np.deg2rad(np.array([-180., -60., 60.])) + _rot_rad

    # Offset radiali sull'arco (Hernandez-Giron et al. 2011)
    circle_raddist  = np.deg2rad(np.array([
        0.0,           # 15 mm
        19.3066913,    # 9 mm
        35.27558584,   # 8 mm
        48.6659367,    # 7 mm
        62.16713806,   # 6 mm
        74.44872337,   # 5 mm
        83.08319128,   # 4 mm
        90.02867232,   # 3 mm
        96.10304115,   # 2 mm
    ]))
    circle_radius   = 50.0 / ps   # raggio fisso 50mm
    # Con flip_h gli archi -60° (sin) e +60° (des) si scambiano di posizione
    contrast_levels = [1.0, 0.3, 0.5] if flip_h else [1.0, 0.5, 0.3]

    # ── Segmentazione ─────────────────────────────────────────────────────
    for contrast, base_ang in zip(contrast_levels, circle_position):
        for obj_i, rad_off in enumerate(circle_raddist):
            diam_mm  = float(circle_diameter[obj_i])
            ang      = base_ang + rad_off

            # Posizione centro oggetto
            # py = cmy - R*cos(ang),  px = cmx + R*sin(ang)
            # cmx=col, cmy=row → stesso segno
            obj_row = cy_r - circle_radius * np.cos(ang)
            # flip_h inverte la componente colonna (specchio H)
            _sx = -1.0 if flip_h else 1.0
            obj_col = cx_c + _sx * circle_radius * np.sin(ang)

            # Raggio ROI = metà diametro fisico (dia/2)
            r_obj_px = (diam_mm / 2.0) / ps

            # Valori ROI tramite _circle_vals_ctp515 (stile circleIndices)
            obj_vals = _circle_vals_ctp515(arr, obj_col, obj_row, r_obj_px)
            if obj_vals.size == 0:
                continue

            obj_mean = float(np.mean(obj_vals))
            obj_std  = float(np.std(obj_vals))

            # CNR e d' con background globale (anello 60-70mm)
            cnr     = abs(obj_mean - bg_mean) / max(bg_std, 0.1)
            d_idx, pc = compute_detectability_index(
                obj_mean, bg_mean, obj_std, bg_std)
            contrast_meas = ((obj_mean - bg_mean) / abs(bg_mean) * 100.0
                             if abs(bg_mean) > 1.0 else 0.0)
            visible = cnr >= CNR_THRESHOLD

            c_tag = {1.0: "1%", 0.5: "05%", 0.3: "03%"}.get(contrast,
                     f"{contrast}%")
            name  = f"S_{diam_mm:.0f}mm_{c_tag}"
            rc_int = (int(round(obj_row)), int(round(obj_col)))
            r_int  = max(1, int(round(r_obj_px)))

            res.rois.append(LcRoi(
                name=name, center_rc=rc_int, radius_px=r_int,
                cnr=round(cnr, 2), contrast_pct=round(contrast_meas, 2),
                d_index=d_idx, pc=pc, visible=visible,
                nominal_contrast=contrast))

            print(f"    {name:15s}: obj={obj_mean:7.1f}  bg={bg_mean:7.1f}  "
                  f"CNR={cnr:5.2f}  d'={d_idx:.3f}  "
                  f"C={contrast_meas:+.1f}%  {'VIS' if visible else '---'}")

    res.n_visible = sum(1 for r in res.rois if r.visible)
    res.n_total   = len(res.rois)
    res.passed    = res.n_visible >= 3

    # Salva W/L usato nell'analisi per il plot report (anello background 60-70mm)
    res.report_wl = round(bg_mean, 1)
    res.report_ww = round(max(bg_std * 6, 40.0), 1)   # ±3σ, minimo 40 HU

    # Curva visibilità per contrasto 1% (più alta dinamica)
    rois_1 = sorted([r for r in res.rois
                     if abs(r.nominal_contrast - 1.0) < 0.01],
                    key=lambda r: r.radius_px)
    if len(rois_1) >= 3:
        diams = [r.radius_px * 2 * ps for r in rois_1]
        cnrs  = [r.cnr for r in rois_1]
        d50, dm, pc_fit, ok = fit_visibility_curve(diams, cnrs)
        if ok:
            res.d50_mm = d50; res.fit_dm = dm; res.fit_pc = pc_fit
            print(f"  d50 (1.0%) = {d50} mm")

    print(f"  Visibili: {res.n_visible}/{len(res.rois)}  "
          f"[{'PASS' if res.passed else 'FAIL'}]")
    return res


# ==============================================================================
# ANALISI SU ROI MANUALI
# ==============================================================================

def analyze_ctp515_manual(arr: np.ndarray, ps: float,
                           manual_rois: list,
                           phantom_center_rc: tuple,
                           bg_inner_mm: float = BG_RING_INNER_MM,
                           bg_outer_mm: float = BG_RING_OUTER_MM) -> Ctp515Results:
    """
    Ricalcola CNR/d'/PC sulle ROI indicate manualmente.
    Background: anello 60-70mm (manuale Catphan 700, pag. 31).
    """
    from shared.phantom_geometry import circular_roi_mask

    print(f"\n[CTP515] Analisi manuale ({len(manual_rois)} ROI)")
    res = Ctp515Results(phantom_center_rc=phantom_center_rc)

    # Background globale 60-70mm — stesso metodo dell'analisi automatica
    arr_f = arr.astype(float)
    cy, cx = phantom_center_rc
    Y, X   = np.ogrid[:arr_f.shape[0], :arr_f.shape[1]]
    d2_map = (Y - cy)**2 + (X - cx)**2
    bg_mask = (d2_map >= (bg_inner_mm/ps)**2) & (d2_map <= (bg_outer_mm/ps)**2)
    if bg_mask.sum() < 10:
        bg_mask = d2_map <= (50.0/ps)**2
    bg_mean = float(np.mean(arr_f[bg_mask]))
    bg_std  = float(np.std(arr_f[bg_mask]))
    print(f"  Background anello {bg_inner_mm:.0f}-{bg_outer_mm:.0f}mm: "
          f"{bg_mean:.1f} ± {bg_std:.1f} HU")

    for roi_d in manual_rois:
        rc    = roi_d["center_rc"]
        r_px  = roi_d["radius_px"]
        name  = roi_d.get("name", "—")

        obj_vals = _circle_vals_ctp515(arr_f, float(rc[1]), float(rc[0]),
                                        float(r_px))
        obj_mean = float(np.mean(obj_vals)) if obj_vals.size > 0 else 0.0
        obj_std  = float(np.std(obj_vals))  if obj_vals.size > 0 else 0.0

        cnr      = abs(obj_mean - bg_mean) / max(bg_std, 0.1)
        contrast = (obj_mean - bg_mean) / abs(bg_mean) * 100.0 if abs(bg_mean) > 1.0 else 0.0
        visible  = cnr >= CNR_THRESHOLD
        d_idx, pc = compute_detectability_index(obj_mean, bg_mean, obj_std, bg_std)

        res.rois.append(LcRoi(
            name=name, center_rc=rc, radius_px=r_px,
            cnr=round(cnr, 2), contrast_pct=round(contrast, 2),
            d_index=d_idx, pc=pc, visible=visible, manual=True))
        print(f"    {name:12s}: obj={obj_mean:.1f} bg={bg_mean:.1f}±{bg_std:.1f}  "
              f"CNR={cnr:.2f}  C={contrast:+.2f}%  {'VIS' if visible else '---'}")

    res.n_visible = sum(1 for r in res.rois if r.visible)
    res.n_total   = len(res.rois)
    res.passed    = res.n_visible >= 3

    if res.rois:
        diams = [r.radius_px * 2 * ps for r in res.rois]
        cnrs  = [r.cnr for r in res.rois]
        d50, dm, pc, ok = fit_visibility_curve(diams, cnrs)
        if ok:
            res.d50_mm = d50; res.fit_dm = dm; res.fit_pc = pc

    # Salva W/L per il plot report: BG usato ±3σ
    if res.report_wl == 0.0:
        res.report_wl = round(bg_mean, 1)
        res.report_ww = round(max(bg_std * 6, 40.0), 1)

    print(f"  Visibili: {res.n_visible}/{len(res.rois)}  "
          f"[{'PASS' if res.passed else 'FAIL'}]")
    return res


# ==============================================================================
# VIEWER INTERATTIVO
# ==============================================================================

def compute_cd_model(rois: list, ps: float) -> dict:
    """
    Calcola la curva Contrast-Detail (modello di Rose, 1948).

    Il modello CD assume: Contrasto(%) = k / Diametro(mm)
    con costante k stimata dai dati misurati (fit ai minimi quadrati).

    Ritorna un dict con:
      - k         : costante di visualizzazione
      - d_curve   : array diametri per il plot (mm)
      - c_curve   : array contrasti corrispondenti (%)
      - cnr_table : dict {contrasto_nom: {diametro_nom: cnr_misurato}}
    """
    # Raggruppa ROI per livello di contrasto nominale (estratto dal nome)
    import re
    nom_contrast_map = {
        "1%": 1.0, "1.0%": 1.0,
        "05%": 0.5, "0.5%": 0.5,
        "03%": 0.3, "0.3%": 0.3,
    }

    # Estrae contrasto nominale dal nome ROI (es. "S_9mm_1%" → 1.0)
    def _nom_contrast(name: str) -> float:
        for key, val in nom_contrast_map.items():
            if key in name:
                return val
        return 1.0   # default

    # Raccoglie (diametro_mm, contrasto_nom%, cnr) per ciascuna ROI
    points = []
    for r in rois:
        d_mm  = r.radius_px * 2.0 * ps
        c_nom = _nom_contrast(r.name)
        points.append((d_mm, c_nom, r.cnr, r.contrast_pct))

    # Stima costante k usando il contrasto NOMINALE del phantom (non quello misurato).
    # Il contrasto misurato dipende dal BG locale ed è rumoroso.
    # Il nominale è la specifica fisica del fantoccio: 0.3%, 0.5%, 1.0%.
    k_vals = [c_nom * d for d, c_nom, cnr, c_pct in points
              if cnr >= CNR_THRESHOLD and c_nom > 0 and d > 0]
    k = float(np.median(k_vals)) if k_vals else 5.0

    # Curva CD
    d_curve = np.linspace(1.0, 16.0, 200)
    c_curve = k / d_curve

    # Tabella CNR per livello di contrasto × diametro
    # Raggruppa gli inserti supra-slice per contrasto nominale e diametro
    cnr_table = {}
    for r in rois:
        d_mm  = round(r.radius_px * 2.0 * ps, 1)
        c_nom = _nom_contrast(r.name)
        if c_nom not in cnr_table:
            cnr_table[c_nom] = {}
        cnr_table[c_nom][d_mm] = r.cnr

    return {"k": round(k, 1), "d_curve": d_curve, "c_curve": c_curve,
            "cnr_table": cnr_table, "points": points}


# ==============================================================================
# PLOT REPORT
# ==============================================================================


def save_dicom_roi_only(sl, res, output_dir, wl=None, ww=None):
    """
    Salva l'immagine DICOM CTP515 con le ROI low-contrast sovrapposte.
    Filename fisso: catphan700_ctp515_dicom.png
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from catphan600.modules.ctp404 import PHANTOM_RADIUS_MM

    arr = sl.pixel_array
    ps  = sl.pixel_spacing_mm

    if wl is not None and ww is not None:
        lo_disp = float(wl - ww / 2)
        hi_disp = float(wl + ww / 2)
    elif res.report_wl != 0.0:
        lo_disp = float(res.report_wl - res.report_ww / 2)
        hi_disp = float(res.report_wl + res.report_ww / 2)
    else:
        lo_disp = float(np.percentile(arr, 2))
        hi_disp = float(np.percentile(arr, 98))

    # Crop: mostra solo la zona del phantom (±120mm dal centro)
    cy_r, cx_r = res.phantom_center_rc
    crop_px = int(120.0 / ps)
    r0 = max(0, cy_r - crop_px); r1 = min(arr.shape[0], cy_r + crop_px)
    c0 = max(0, cx_r - crop_px); c1 = min(arr.shape[1], cx_r + crop_px)
    arr_crop = arr[r0:r1, c0:c1]
    # Offset coordinate ROI al crop
    cy = cy_r - r0;  cx = cx_r - c0

    fig, ax = plt.subplots(1, 1, figsize=(6, 6))
    fig.patch.set_facecolor(T.CARD)
    ax.set_facecolor(T.CARD)
    ax.imshow(arr_crop, cmap="gray", vmin=lo_disp, vmax=hi_disp, origin="upper")
    ax.axis("off")

    ax.add_patch(plt.Circle(
        (cx, cy), PHANTOM_RADIUS_MM / ps,
        color="white", fill=False, linewidth=1, linestyle="--", alpha=0.4))
    ax.plot(cx, cy, "+w", ms=8, lw=1)

    # ROI: verde=visibile, rosso=non visibile
    for roi in res.rois:
        color = T.OK if roi.visible else T.FAIL
        rc_crop = (roi.center_rc[0] - r0, roi.center_rc[1] - c0)
        ax.add_patch(plt.Circle(
            (rc_crop[1], rc_crop[0]),
            roi.radius_px, color=color, fill=False, linewidth=1.5))

    title = (f"CTP515 — Low Contrast  WL={int((lo_disp+hi_disp)/2)}  WW={int(hi_disp-lo_disp)}\n"
             f"{sl.filename}  z={sl.slice_location:.1f}mm  "
             f"Visibili: {res.n_visible}/{len(res.rois)}")
    ax.set_title(title, color="white", fontsize=7, pad=3)

    plt.tight_layout(pad=0.3)
    out = os.path.join(output_dir, "catphan700_ctp515_dicom.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"  [DICOM-only CTP515] Salvato: {out}")
    return out

def plot_ctp515(sl, res: Ctp515Results, output_dir: str) -> str:
    """
    Genera la figura report PNG per CTP515.
    Pannello 1: immagine + ROI con il W/L usato durante l'analisi.
    Pannello 2: curva Contrast-Detail — asse Y = contrasto NOMINALE.
    Pannello 3: CNR vs diametro ordinato 1% → 0.5% → 0.3%.
    """
    print("[PLOT] CTP515...")
    from shared.phantom_geometry import _draw_circle
    from catphan600.modules.ctp404 import PHANTOM_RADIUS_MM
    from collections import defaultdict

    arr, ps = sl.pixel_array, sl.pixel_spacing_mm

    # W/L esatti usati durante l'analisi (salvati sia dall'auto che dal manuale)
    if res.report_wl != 0.0:
        wl = res.report_wl
        ww = res.report_ww
    else:
        # Fallback: zona acrilica 30-50 mm, finestra stretta
        cy, cx = res.phantom_center_rc
        Y0, X0 = np.ogrid[:arr.shape[0], :arr.shape[1]]
        _d2 = (Y0 - cy)**2 + (X0 - cx)**2
        _m  = (_d2 >= (30.0/ps)**2) & (_d2 <= (50.0/ps)**2)
        _v  = arr[_m]
        wl  = float(np.mean(_v)) if _v.size > 0 else float(np.percentile(arr, 50))
        ww  = 80.0
    lo = wl - ww / 2.0
    hi = wl + ww / 2.0

    # Palette colori e stili — ordinamento fisso 1% → 0.5% → 0.3%
    C_ORDER   = [1.0, 0.5, 0.3]
    C_LABELS  = {1.0: "1.0 %", 0.5: "0.5 %", 0.3: "0.3 %"}
    C_COLORS  = {1.0: T.ACCENT_DIM, 0.5: T.ACCENT, 0.3: T.OK}
    C_MARKERS = {1.0: "s", 0.5: "o", 0.3: "D"}
    C_SIZES   = {1.0: 65,  0.5: 55,  0.3: 50}

    fig = plt.figure(figsize=(18, 6.5))
    fig.suptitle(
        f"CTP515 — Low Contrast  |  WL={wl:.0f}  WW={ww:.0f}\n{sl.filename}",
        fontsize=9)
    ax_img = fig.add_subplot(131)
    ax_cd  = fig.add_subplot(132)
    ax_cnr = fig.add_subplot(133)

    # ── Pannello 1: immagine + ROI ────────────────────────────────────────────
    ax_img.imshow(arr, cmap="gray", vmin=lo, vmax=hi, origin="upper")
    n_man = sum(1 for r in res.rois if r.manual)
    ax_img.set_title(
        f"Visibili: {res.n_visible}/{len(res.rois)}"
        + (f"  ({n_man} man.)" if n_man else "")
        + f"\nWL={wl:.0f}  WW={ww:.0f}", fontsize=8)
    ax_img.axis("off")
    for lc in res.rois:
        color = "lime" if lc.visible else "red"
        ls    = "-" if lc.manual else "--"
        ax_img.add_patch(plt.Circle(
            (lc.center_rc[1], lc.center_rc[0]), lc.radius_px,
            color=color, fill=False, linewidth=1.5, linestyle=ls))
        ax_img.text(lc.center_rc[1], lc.center_rc[0],
                    f"{lc.cnr:.1f}", color=color, fontsize=5.0,
                    ha="center", va="center", fontweight="bold")
    _draw_circle(ax_img, res.phantom_center_rc,
                 int(PHANTOM_RADIUS_MM / ps), "cyan", 1)
    ax_img.legend(handles=[
        mpatches.Patch(color="lime", label="Visibile"),
        mpatches.Patch(color="red",  label="Non visibile"),
    ], loc="lower right", fontsize=7)

    # ── CD Model ──────────────────────────────────────────────────────────────
    cd = compute_cd_model(res.rois, ps)

    # ── Pannello 2: curva Contrast-Detail ─────────────────────────────────────
    # Asse Y = contrasto NOMINALE (fisico del phantom: 0.3%, 0.5%, 1.0%).
    # La curva C = k/D è la soglia teorica di Rose; i punti sono sulla riga
    # orizzontale del loro contrasto nominale.
    # Punti PIENI = visibili (CNR ≥ 1),  VUOTI = non visibili.
    # curva C=k/D: verrà plottata sotto con troncamento a y_max

    grp = defaultdict(list)
    for d_mm, c_nom, cnr, c_pct in cd["points"]:
        grp[c_nom].append((d_mm, cnr))

    for c_nom in C_ORDER:
        if c_nom not in grp:
            continue
        pts = sorted(grp[c_nom])
        col = C_COLORS[c_nom]; mk = C_MARKERS[c_nom]; sz = C_SIZES[c_nom]
        d_v  = [p[0] for p in pts if p[1] >= CNR_THRESHOLD]
        d_nv = [p[0] for p in pts if p[1] < CNR_THRESHOLD]
        ax_cd.plot([p[0] for p in pts], [c_nom]*len(pts),
                   "-", color=col, lw=0.8, alpha=0.35, zorder=3)
        if d_v:
            ax_cd.scatter(d_v,  [c_nom]*len(d_v),  c=col, s=sz, marker=mk,
                          zorder=5, edgecolors="black", lw=0.7,
                          label=C_LABELS[c_nom])
        if d_nv:
            ax_cd.scatter(d_nv, [c_nom]*len(d_nv), s=sz, marker=mk,
                          zorder=5, facecolors="none", edgecolors=col, lw=1.5)

    # Linee orizzontali di riferimento per ogni livello nominale
    for c_nom in C_ORDER:
        ax_cd.axhline(c_nom, color=C_COLORS[c_nom],
                      lw=0.5, ls=":", alpha=0.5)

    ax_cd.set_xlabel("Diametro (mm)", fontsize=9)
    ax_cd.set_ylabel("Contrasto nominale (%)", fontsize=9)
    ax_cd.set_title(f"Curva Contrast-Detail\n"
                    f"C = k/D   k = {cd['k']:.2f}", fontsize=9)
    # Asse Y fisso sui 3 livelli nominali con margine sopra 1.0%.
    # La curva C=k/D viene troncata a y_max così non esce dal grafico.
    y_max = 1.35
    d_min_curve = cd["k"] / y_max          # diametro dove la curva entra nel plot
    mask = cd["d_curve"] >= max(0.5, d_min_curve)
    ax_cd.plot(cd["d_curve"][mask], cd["c_curve"][mask],
               "-", color=T.PLOT_LINE_2, lw=2.0, zorder=2,
               label=f"C = {cd['k']:.1f} / D  (Rose)")

    ax_cd.set_xlim(0.5, 17)
    ax_cd.set_ylim(0.15, y_max)
    ax_cd.set_xticks([2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 15])
    ax_cd.set_yticks([0.3, 0.5, 1.0])
    ax_cd.yaxis.set_major_formatter(
        plt.FuncFormatter(lambda v, _: f"{v:g}%"))
    ax_cd.grid(True, alpha=0.3)
    ax_cd.legend(fontsize=8, framealpha=0.85,
                 title="● vis   ○ non vis", title_fontsize=6.5)

    # ── Pannello 3: CNR vs diametro — 1% → 0.5% → 0.3% ─────────────────────
    cnr_table = cd["cnr_table"]
    for c_lev in C_ORDER:
        if c_lev not in cnr_table:
            continue
        diams = sorted(cnr_table[c_lev].keys())
        cnrs  = [cnr_table[c_lev][d] for d in diams]
        col   = C_COLORS[c_lev]
        mk    = C_MARKERS[c_lev]
        sz    = C_SIZES[c_lev]
        ax_cnr.plot(diams, cnrs, "-", color=col, lw=1.2, alpha=0.6, zorder=3)
        ax_cnr.scatter(diams, cnrs, c=col, s=sz, marker=mk, zorder=5,
                       edgecolors="black", lw=0.5, label=C_LABELS[c_lev])

    ax_cnr.axhline(CNR_THRESHOLD, color=T.WARN, lw=1.8, ls="--",
                   label=f"Soglia CNR = {CNR_THRESHOLD}")
    if res.d50_mm is not None:
        ax_cnr.axvline(res.d50_mm, color=T.OK, lw=1.2, ls=":",
                       label=f"d₅₀ = {res.d50_mm} mm")

    ax_cnr.set_xlabel("Diametro nominale (mm)", fontsize=9)
    ax_cnr.set_ylabel("CNR misurato", fontsize=9)
    ax_cnr.set_title("CNR per livello di contrasto\n"
                     "■=1.0%   ●=0.5%   ◆=0.3%", fontsize=9)
    ax_cnr.set_xticks([2, 3, 4, 5, 6, 7, 8, 9, 15])
    ax_cnr.grid(True, alpha=0.3)
    ax_cnr.legend(fontsize=8, title="Contrasto", framealpha=0.85)

    plt.tight_layout(rect=[0, 0, 1, 0.92])
    # Salva DICOM+ROI per la sezione 'Immagini Analizzate' del report
    save_dicom_roi_only(sl, res, output_dir)
    plt.close(fig)
    # Ritorna None: l'immagine DICOM non va embeddati nel corpo del report
    # (appare solo nella sezione 'Immagini Analizzate' in fondo)
    return None
