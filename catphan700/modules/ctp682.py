"""
ctp682.py
---------
Analisi del modulo CTP682 (Geometry and Sensitometry) del Catphan 700.

Dati geometrici e HU nominali ricavati dal manuale Catphan 700
(The Phantom Laboratory, edizione corrente).

Uso:
    from ctp682 import analyze_ctp682, plot_ctp682, Ctp682Results

Dipendenze: numpy, scipy, scikit-image, matplotlib
"""

import math
import os
import numpy as np
from dataclasses import dataclass, field
from pathlib import Path
from scipy import ndimage
from skimage import measure
from skimage.filters import gaussian, sobel
from skimage.transform import hough_circle, hough_circle_peaks


# ==============================================================================
# COSTANTI DAL MANUALE CATPHAN 700
# ==============================================================================


PHANTOM_ROTATION_DEG = -75


# Raggio nominale del phantom CTP682  [mm]
PHANTOM_RADIUS_MM = 75.25          # diametro 150.5 mm (manuale pag. 22)
RAMP_THICKNESS_FACTOR = 0.42

# Raggio ROI per misure HU — 3.5 mm (raggio), 7 mm diametro (IPEM 91 / Catphan 700 Manual)
ROI_RADIUS_MM = 3.5

# Tolleranze
HU_TOLERANCE         = 40.0        # ± HU  default (sovrascritto da HU_TOLERANCE_PER_MAT)
SCALING_TOLERANCE    = 1.0         # ± mm  (geometria)
THICKNESS_TOLERANCE  = 1.0         # ± mm  default

def _thickness_tolerance(nom_mm: float) -> float:
    """
    Tolleranza adattiva per lo spessore di strato (AAPM TG-66, ACR):
      nom ≤ 5mm  → ±1.0mm
      5 < nom ≤ 10mm → ±1.5mm
      nom > 10mm → ±2.0mm
    """
    if nom_mm <= 5.0:
        return 1.0
    elif nom_mm <= 10.0:
        return 1.5
    else:
        return 2.0

# Intervalli del manuale Catphan 700, pag. 28, estremi inclusi.
_HU_RANGES = {
    "Air": (-1046, -986),
    "Lung #7112": (-925, -810),
    "PMP": (-220, -172),
    "LDPE": (-121, -87),
    "Water": (-7, 7),
    "Polystyrene": (-65, -29),
    "Acrylic": (92, 137),
    "Bone 20%": (211, 263),
    "Delrin": (344, 387),
    "Bone 50%": (667, 783),
    "Teflon": (941, 1060),
}
HU_NOMINAL = {name: ((lo + hi) / 2, lo, hi) for name, (lo, hi) in _HU_RANGES.items()}
HU_TOLERANCE_PER_MAT = {name: (hi - lo) / 2 for name, (lo, hi) in _HU_RANGES.items()}

# Valori Expected del report AutoQA Plus fornito per la serie 201.
_AUTOQA_EXPECTED = {
    "Air": (-1000, 50),
    "Lung #7112": (-810, 80),
    "PMP": (-185, 20),
    "LDPE": (-90, 20),
    "Water": (0, 7),  # Fiala opzionale: riferimento del manuale.
    "Polystyrene": (-35, 20),
    "Acrylic": (120, 20),
    "Bone 20%": (180, 20),
    "Delrin": (340, 20.3),
    "Bone 50%": (680, 60),
    "Teflon": (950, 50),
}
HU_PROFILES = {
    "autoqa": {name: (nom, nom - tol, nom + tol) for name, (nom, tol) in _AUTOQA_EXPECTED.items()},
    "manual": HU_NOMINAL,
}
HU_PROFILE_LABELS = {"autoqa": "AutoQA Plus", "manual": "Manuale Catphan 700"}
DEFAULT_HU_PROFILE = "autoqa"


def delta_to_hu_range(value, lo, hi):
    """Scostamento con segno dal limite superato, zero entro l'intervallo."""
    return value - min(hi, max(lo, value))


def format_hu_range_delta(delta):
    if delta is None:
        return "—"
    if delta == 0:
        return "0"
    if abs(delta) < 0.005:
        return ">0" if delta > 0 else "<0"
    return f"{delta:+.2f}" if abs(delta) < 0.1 else f"{delta:+.1f}"


def _hu_tolerance(material_name: str) -> float:
    return HU_TOLERANCE_PER_MAT.get(material_name, HU_TOLERANCE)


# ---------------------------------------------------------------------------
# Coefficienti XCOM del foglio Catphan, convertiti da cm²/g a cm⁻¹
# con le densità riportate nello stesso foglio.
# ---------------------------------------------------------------------------

def _find_sensitometry_xlsx() -> Path | None:
    module_dir = Path(__file__).resolve().parent
    candidates = (module_dir / "sensitometrydata.xlsx",
                  module_dir.parents[1] / "sensitometrydata.xlsx")
    return next((path for path in candidates if path.is_file()), None)


def _build_mu_lin_db() -> dict:
    """Carica i coefficienti totali, inclusa la diffusione coerente, per CTP682."""
    xlsx_path = _find_sensitometry_xlsx()
    if xlsx_path is None:
        print("[WARN] sensitometrydata.xlsx non trovato: energia efficace CTP682 non calcolabile")
        return {}

    try:
        from contextlib import closing
        from openpyxl import load_workbook

        sheet_names = {"Lung #7112": "Lung", "Bone 20%": "Bone 20", "Bone 50%": "Bone 50"}
        database = {}
        with closing(load_workbook(xlsx_path, read_only=True, data_only=True)) as workbook:
            densities = {
                name: float(density)
                for name, density in workbook["Info"].iter_rows(
                    min_row=2, max_col=2, values_only=True
                )
                if name and isinstance(density, (int, float))
            }
            for material in HU_NOMINAL:
                sheet_name = sheet_names.get(material, material)
                density = densities[sheet_name.replace(" ", "")]
                rows = workbook[sheet_name].iter_rows(values_only=True)
                header = next(rows)
                energy_col = header.index("Energy (MeV)")
                total_col = header.index("Total With Coherent (cm2/g)")
                pairs = [(row[energy_col], row[total_col]) for row in rows
                         if row[energy_col] is not None and row[total_col] is not None]
                energies, attenuation = np.asarray(pairs, dtype=float).T
                energies *= 1000  # MeV → keV
                if (not np.all(np.isfinite(energies)) or not np.all(np.isfinite(attenuation))
                        or np.any(np.diff(energies) < 0) or energies[0] > 40 or energies[-1] < 140):
                    raise ValueError(f"Tabella dei coefficienti incompleta per {material}")
                database[material] = (energies, attenuation * density)
        return database
    except (ImportError, OSError, KeyError, ValueError, StopIteration) as exc:
        print(f"[WARN] Energia efficace CTP682 non calcolabile: {exc}")
        return {}


# Cache del database — costruita al primo uso
_MU_LIN_DB: dict = {}


def _get_mu_lin_db() -> dict:
    global _MU_LIN_DB
    if not _MU_LIN_DB:
        _MU_LIN_DB = _build_mu_lin_db()
    return _MU_LIN_DB


def compute_effective_kev(inserts: list) -> tuple:
    """
    Stima l'energia efficace del fascio dai dati HU misurati sugli inserti CTP682.

    Metodo fisico (griglia 40–140 keV, passo 1 keV):
      Per ogni energia E:
        1. Calcola μ_rel(E) = μ_lin_mat(E) / μ_lin_water(E) usando i dati
           XCOM di sensitometrydata.xlsx, totali con diffusione coerente.
        2. Regressione lineare OLS: HU_mis = a·μ_rel + b.
        3. Calcola R².
      L'energia con R² massimo è l'energia efficace stimata.

    Ritorna (effective_kev, a, b, r_squared) oppure (0, 0.0, 0.0, 0.0).
    """
    db = _get_mu_lin_db()
    if not db or "Water" not in db:
        return 0, 0.0, 0.0, 0.0

    data = [(r.name, r.mean_val) for r in inserts
            if r.name in db and r.nominal_hu is not None]
    if len(data) < 4:
        return 0, 0.0, 0.0, 0.0

    hu_vals  = np.array([hu for _, hu in data])
    mat_keys = [name for name, _ in data]
    kev_w, mu_w_arr = db["Water"]

    best_kev, best_r2, best_a, best_b = 0, -1.0, 0.0, 0.0

    for kev in np.arange(40, 141, 1, dtype=float):
        mu_w = float(np.interp(kev, kev_w, mu_w_arr))
        if mu_w < 1e-9:
            continue
        mu_vals = np.array([
            float(np.interp(kev, db[name][0], db[name][1])) / mu_w
            for name in mat_keys
        ])
        n    = len(mu_vals)
        sx   = float(mu_vals.sum())
        sy   = float(hu_vals.sum())
        sxx  = float((mu_vals ** 2).sum())
        sxy  = float((mu_vals * hu_vals).sum())
        dnom = n * sxx - sx * sx
        if abs(dnom) < 1e-9:
            continue
        a = (n * sxy - sx * sy) / dnom
        b = (sy - a * sx) / n
        hu_pred = a * mu_vals + b
        ss_res  = float(((hu_vals - hu_pred) ** 2).sum())
        ss_tot  = float(((hu_vals - hu_vals.mean()) ** 2).sum())
        r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-9 else 0.0
        if r2 > best_r2:
            best_r2, best_kev, best_a, best_b = r2, float(kev), a, b

    if best_kev == 0:
        return 0, 0.0, 0.0, 0.0

    kev_int = int(round(best_kev))
    print(f"    [EFF keV] E_eff={kev_int} keV  "
          f"a={best_a:.1f}  b={best_b:.1f}  R²={best_r2:.4f}")
    return kev_int, round(best_a, 2), round(best_b, 2), round(best_r2, 4)


# ==============================================================================
# SPESSORE CON 2 RAMP BEAD — METODO MANUALE (2 ROI RETTANGOLARI VERTICALI)
# ==============================================================================

def _half_height_bounds(x, values, height):
    """Interpolate the two half-height crossings surrounding the profile peak."""
    peak = int(np.argmax(values))
    left = np.flatnonzero(values[:peak] < height)
    right = np.flatnonzero(values[peak + 1:] < height) + peak + 1
    if not left.size or not right.size:
        return None
    lo, hi = int(left[-1]), int(right[0])
    return (
        float(np.interp(height, values[lo:lo + 2], x[lo:lo + 2])),
        float(np.interp(height, values[hi - 1:hi + 1][::-1], x[hi - 1:hi + 1][::-1])),
    )


def _bead_profile_measurement(profile, ps, spacing_z_mm):
    from scipy.signal import find_peaks

    profile = np.asarray(profile, dtype=float)
    result = {
        "profile": profile.tolist(), "peaks": [], "bg": 0.0, "half_max": 0.0,
        "n_above": 0, "thickness_mm": 0.0, "crossings": None,
        "spacing": spacing_z_mm, "method": "fwhm",
        "reason": "Profilo o passo della rampa non valido",
    }
    if (profile.size < 5 or not np.isfinite(profile).all()
            or not math.isfinite(ps) or ps <= 0
            or not math.isfinite(spacing_z_mm) or spacing_z_mm <= 0):
        return result

    # Background robusto su una ROI che include i due lati della rampa.
    bg = float(np.percentile(profile, 25))
    height = (float(profile.max()) + bg) / 2.0
    background = profile[profile <= np.median(profile)]
    noise = 1.4826 * float(np.median(np.abs(background - np.median(background))))
    prominence = max(12.0, 4 * noise)
    result.update(bg=bg, half_max=height, reason="Picchi distinguibili insufficienti")
    if float(profile.max()) - bg < prominence:
        return result

    candidates, _ = find_peaks(profile, prominence=prominence, distance=max(2, int(1.2 / ps)))
    if not candidates.size:
        return result

    # Isola la sequenza regolare attorno alla bead più intensa. La distanza
    # proiettata osservata nel CTP682 è circa 2 mm, distinta dal passo in Z.
    peak = int(candidates[np.argmax(profile[candidates])])
    train = [peak]
    for side in (-1, 1):
        previous = peak
        for index in (candidates if side == 1 else candidates[::-1]):
            distance_mm = side * (int(index) - previous) * ps
            if distance_mm < 1.4:
                continue
            if distance_mm > 2.65:
                break
            previous = int(index)
            train.append(previous)
    peaks = np.array(sorted(train))
    values = profile[peaks]
    n_above = int(np.count_nonzero(values >= height))
    result.update(peaks=peaks.tolist(), n_above=n_above)
    if n_above < (3 if spacing_z_mm >= 1.0 else 2):
        result["reason"] = "Campionamento insufficiente a metà altezza"
        return result

    crossings = _half_height_bounds(peaks, values, height)
    if crossings is None:
        result["reason"] = "I due lati della FWHM non sono campionati"
        return result

    pitch_px = float(np.polyfit(np.arange(len(peaks)), peaks, 1)[0])
    thickness = (crossings[1] - crossings[0]) * spacing_z_mm / pitch_px
    result.update(thickness_mm=round(thickness, 3), crossings=crossings, reason="")
    return result


def _ramp_patch(arr, rect):
    if rect is None:
        return np.empty((0, 0))
    (r0, c0), (r1, c1) = rect
    row_end = max(0, min(arr.shape[0], int(max(r0, r1)) + 1))
    col_end = max(0, min(arr.shape[1], int(max(c0, c1)) + 1))
    return arr[max(0, int(min(r0, r1))):row_end, max(0, int(min(c0, c1))):col_end]


def measure_bead_ramp(arr, rect, ps, spacing_z_mm):
    """Return one bead-ramp profile and its FWHM at fixed 50% net height."""
    patch = _ramp_patch(arr, rect)
    profile = patch.max(axis=1) if patch.size else []
    return _bead_profile_measurement(profile, ps, spacing_z_mm)


def _bead_ramp_results(measurements):
    results = {}
    valid_widths = []
    for index, measurement in enumerate(measurements, 1):
        if measurement is None:
            continue
        width = measurement["thickness_mm"]
        if width > 0:
            valid_widths.append(width)
        fields = {**measurement, "thickness": round(width, 2), "n_peaks": measurement["n_above"]}
        results.update({f"ramp{index}_{key}": value for key, value in fields.items()})
    results["mean_thickness"] = round(float(np.mean(valid_widths)), 2) if valid_widths else 0.0
    return results


def measure_thickness_from_bead_ramps(arr, rect1, rect2, ps, spacing_z_mm,
                                      nom_thickness, spacing_z_r2=None, threshold=0.5):
    """Measure one or two selected ramps without using the nominal value as a target.

    The legacy nominal and threshold arguments are accepted for existing callers.
    CTP682 uses a fixed half-height and a measured inter-bead distance.
    """
    spacing2 = spacing_z_mm if spacing_z_r2 is None else spacing_z_r2
    return _bead_ramp_results([
        measure_bead_ramp(arr, rect, ps, spacing) if rect is not None else None
        for rect, spacing in ((rect1, spacing_z_mm), (rect2, spacing2))
    ])


# ==============================================================================
# STRUTTURE DATI
# ==============================================================================

@dataclass
class InsertRoi:
    """ROI di un inserto sensitometrico."""
    name        : str
    center_rc   : tuple          # (row, col) nell'immagine
    radius_px   : int
    mean_val    : float          # valore misurato (HU se is_hu, altrimenti 0-255)
    std_val     : float
    nominal_hu  : float | None   # HU nominale da manuale (None se scala non-HU)
    hu_min      : float | None   # limite inferiore range manuale
    hu_max      : float | None   # limite superiore range manuale
    delta_hu    : float | None   # differenza misurato - nominale
    hu_tolerance: float | None = None  # tolleranza ± per questo materiale
    passed      : bool  | None = None  # None se scala non-HU
    delta_to_range_hu: float | None = None


@dataclass
class Ctp682Results:
    """Risultati completi dell'analisi CTP682."""
    # Sensitometria
    inserts          : list  = field(default_factory=list)
    n_found          : int   = 0
    n_assigned       : int   = 0
    insert_ranges_passed: bool | None = None
    hu_profile: str = DEFAULT_HU_PROFILE
    linearity_passed : bool  = False
    linearity_r2     : float = 0.0    # R² regressione HU misurato vs nominale

    # Spessore di strato (ramp 23°): Z = FWHM × 0.42
    meas_thickness_mm  : float = 0.0
    thickness_nominal_mm: float = 0.0
    thickness_method   : str   = ""
    thickness_passed   : bool  = False
    # Spessore da bead ramp (metodo conteggio picchi gaussiani)
    bead_thickness_r1  : float = 0.0   # rampa 1
    bead_thickness_r2  : float = 0.0   # rampa 2
    bead_n_peaks_r1    : int   = 0
    bead_n_peaks_r2    : int   = 0
    bead_ramp_data     : dict  = field(default_factory=dict)  # profili grezzo

    # Energia efficace del fascio (da attinuationCoef.py)
    effective_kev    : int   = 0
    eff_reg_a        : float = 0.0
    eff_reg_b        : float = 0.0
    eff_r_squared    : float = 0.0

    # MTF da PSF (bead 0.28mm o wire 0.05mm indicati dall'utente)
    psf_mtf_freq     : object = None
    psf_mtf_values   : object = None
    psf_mtf_50       : float  = 0.0
    psf_mtf_10       : float  = 0.0
    psf_mtf_02       : float  = 0.0   # MTF al 2% — limite risoluzione pratico
    psf_img_path     : str    = ""    # path PNG report PSF/LSF/MTF
    psf_pins_data    : list   = field(default_factory=list)  # copia psf_pins
    # MTF50/10/2 per tipo di pin (wire vs bead separati)
    # {ptype: {"mtf_50": float, "mtf_10": float, "mtf_02": float, "freq": arr, "mtf": arr}}
    psf_mtf_per_type : dict   = field(default_factory=dict)

    # Metadati
    phantom_center_rc : tuple = (0, 0)
    is_hu             : bool  = False
    pixel_spacing_mm  : float = 0.0


# ==============================================================================
# UTILITÀ INTERNE
# ==============================================================================

def _mask_circle(shape, center_rc, radius_px) -> np.ndarray:
    r, c = center_rc
    Y, X = np.ogrid[:shape[0], :shape[1]]
    return ((Y - r)**2 + (X - c)**2) <= radius_px**2


def _offset_rc(center_rc, dist_mm, angle_deg, ps) -> tuple:
    """Posizione (row, col) spostata di dist_mm nella direzione angle_deg.
    Convenzione: 0° = destra (+col), 90° = alto (-row), CCW positivo."""
    d = dist_mm / ps
    a = math.radians(angle_deg)
    return (int(round(center_rc[0] - d * math.sin(a))),
            int(round(center_rc[1] + d * math.cos(a))))


def _adaptive_threshold(arr) -> float:
    """Soglia adattiva: p5 + 25% del range dinamico p5-p95.
    Funziona sia con valori HU che con scala 0-255."""
    lo = np.percentile(arr, 5)
    hi = np.percentile(arr, 95)
    return lo + (hi - lo) * 0.25


# ==============================================================================
# PASSO 1: CENTRO PHANTOM
# ==============================================================================

def find_phantom_center(arr, ps):
    """
    Trova il centro del Catphan 700 con alta precisione.

    Il phantom CTP682 mostra tre anelli concentrici in sezione:
      - Anello esterno (custodia blu)  ~r > 80 mm
      - Corpo del phantom (acrilico)   r ≈ 75.25 mm  ← quello che vogliamo
      - Anello interno (supporto)      r < 70 mm

    Strategia:
      1. Centroide grezzo dalla maschera binaria (soglia HU > -400).
      2. Canny direttamente sull'immagine HU normalizzata — i bordi
         rispecchiano la vera struttura fisica dei tre anelli.
      3. Hough circle su finestra stretta ±5 mm attorno al raggio nominale
         del corpo del phantom: elimina automaticamente gli altri due anelli.
      4. Scelta del picco Hough con raggio più vicino al nominale e centro
         non troppo lontano dal centroide (max 30 px).
      5. Raffinamento sub-pixel: minimizzazione della varianza campionata
         sull'anello a raggio best_r, con scansione a griglia gerarchica
         (grossolana → media → fine) attorno al picco Hough.
    """
    from scipy import ndimage
    from skimage.filters import gaussian
    from skimage.feature import canny
    from skimage.transform import hough_circle, hough_circle_peaks

    r_nom_px = PHANTOM_RADIUS_MM / ps   # raggio nominale in pixel

    # ── 1. Centroide grezzo dalla maschera ────────────────────────────
    arr_g  = gaussian(arr.astype(float), sigma=2)
    mask   = ndimage.binary_fill_holes(arr_g > -400).astype(np.uint8)
    lab, n = ndimage.label(mask)
    if n > 1:
        sizes = ndimage.sum(mask, lab, range(1, n + 1))
        mask  = (lab == np.argmax(sizes) + 1).astype(np.uint8)
    cy0, cx0 = ndimage.center_of_mass(mask)
    if np.isnan(cy0) or np.isnan(cx0):
        cy0, cx0 = arr.shape[0] / 2.0, arr.shape[1] / 2.0
    print(f"[CENTER] centroide blob: ({cy0:.1f}, {cx0:.1f})")

    # ── 2. Canny sull'immagine HU normalizzata ────────────────────────
    lo, hi = np.percentile(arr, 1), np.percentile(arr, 99)
    arr_n  = np.clip((arr.astype(float) - lo) / max(hi - lo, 1.0), 0.0, 1.0)
    edges  = canny(arr_n, sigma=1.5, low_threshold=0.05, high_threshold=0.20)

    # ── 3. Hough su finestra stretta ±5 mm attorno al raggio nominale ─
    r_lo  = max(2, int(r_nom_px - 5.0 / ps))
    r_hi  = int(r_nom_px + 5.0 / ps)
    radii = np.arange(r_lo, r_hi + 1, 1)
    hres  = hough_circle(edges, radii)
    acc, cx_h, cy_h, rr_h = hough_circle_peaks(
        hres, radii, num_peaks=5,
        min_xdistance=int(r_nom_px * 0.05),
        min_ydistance=int(r_nom_px * 0.05),
    )

    # ── 4. Scelta del picco migliore ──────────────────────────────────
    best_cy, best_cx, best_r = cy0, cx0, r_nom_px
    best_score = float("inf")
    for i in range(len(cx_h)):
        dr    = abs(float(rr_h[i]) - r_nom_px)
        dc    = math.hypot(float(cy_h[i]) - cy0, float(cx_h[i]) - cx0)
        if dc > 30.0:
            continue
        score = dr * 3.0 + dc * 0.5
        if score < best_score:
            best_score = score
            best_cy    = float(cy_h[i])
            best_cx    = float(cx_h[i])
            best_r     = float(rr_h[i])

    print(f"[CENTER] Hough: cy={best_cy:.1f} cx={best_cx:.1f} "
          f"r={best_r * ps:.2f} mm  (nom={PHANTOM_RADIUS_MM} mm)  "
          f"shift={math.hypot(best_cy-cy0, best_cx-cx0):.1f} px")

    # ── 5. Raffinamento sub-pixel: varianza sull'anello a raggio best_r ──
    # L'immagine è clampata al range dell'acrilico (p20-p80 della maschera)
    # per escludere Teflon (+950 HU) e Air (-1000 HU) che distorcerebbero
    # la stima della simmetria.
    mask_bool = mask.astype(bool)
    # Guard: se la maschera è vuota (slice fuori dal fantoccio) usa i percentili globali
    masked_vals = arr[mask_bool]
    if masked_vals.size == 0:
        masked_vals = arr.ravel()
    p20 = float(np.percentile(masked_vals, 20))
    p80 = float(np.percentile(masked_vals, 80))
    arr_c = np.clip(arr.astype(float), p20, p80)

    def _ring_var(cy_c, cx_c):
        """Varianza campionata su 5 anelli concentrici attorno a best_r."""
        n_ang  = 720
        angles = np.linspace(0, 2 * np.pi, n_ang, endpoint=False)
        total  = 0.0
        for delta_r in (-2, -1, 0, 1, 2):
            r    = best_r + delta_r
            rows = cy_c - r * np.sin(angles)
            cols = cx_c + r * np.cos(angles)
            r0   = np.clip(rows.astype(int), 0, arr.shape[0] - 2)
            c0   = np.clip(cols.astype(int), 0, arr.shape[1] - 2)
            dr_  = rows - r0
            dc_  = cols - c0
            vals = (arr_c[r0,     c0    ] * (1 - dr_) * (1 - dc_)
                  + arr_c[r0 + 1, c0    ] *       dr_  * (1 - dc_)
                  + arr_c[r0,     c0 + 1] * (1 - dr_) *       dc_
                  + arr_c[r0 + 1, c0 + 1] *       dr_  *       dc_)
            total += float(np.var(vals))
        return total

    # Griglia grossolana ±10 px, passo 2 px
    best_var = _ring_var(best_cy, best_cx)
    ref_cy, ref_cx = best_cy, best_cx
    for dy in range(-10, 11, 2):
        for dx in range(-10, 11, 2):
            if dy == 0 and dx == 0:
                continue
            v = _ring_var(ref_cy + dy, ref_cx + dx)
            if v < best_var:
                best_var = v
                best_cy, best_cx = ref_cy + dy, ref_cx + dx

    # Griglia media ±3 px, passo 1 px
    ref_cy, ref_cx = best_cy, best_cx
    for dy in range(-3, 4):
        for dx in range(-3, 4):
            if dy == 0 and dx == 0:
                continue
            v = _ring_var(ref_cy + dy, ref_cx + dx)
            if v < best_var:
                best_var = v
                best_cy, best_cx = ref_cy + dy, ref_cx + dx

    # Griglia fine ±1 px, passo 0.5 px
    ref_cy, ref_cx = best_cy, best_cx
    for dy in [-1.0, -0.5, 0.0, 0.5, 1.0]:
        for dx in [-1.0, -0.5, 0.0, 0.5, 1.0]:
            if dy == 0.0 and dx == 0.0:
                continue
            v = _ring_var(ref_cy + dy, ref_cx + dx)
            if v < best_var:
                best_var = v
                best_cy, best_cx = ref_cy + dy, ref_cx + dx

    shift = math.hypot(best_cy - cy0, best_cx - cx0)
    print(f"[CENTER] raffinato: ({best_cy:.1f}, {best_cx:.1f})  "
          f"shift={shift:.1f} px  var={best_var:.1f}")

    return int(round(best_cy)), int(round(best_cx))


# ==============================================================================
# POSIZIONI INSERTI — manuale CTP682
# angoli definiti come sul diagramma del manuale (clockwise, 0°=destra)
# ==============================================================================

INSERT_POSITIONS = [
    # Convenzione: 0°=destra (+col), 90°=alto (-row), antiorario positivo.
    # Calibrazione FINALE da HS134771-CT_CT_Head_CATPhan_8.6 (26/03/2026)
    # Coordinate misurate con rot=0.0° (senza rotazione automatica)
    # (centro=row259,col256  ps=0.4901mm/px)
    #
    #   nome                ang°    dist_mm
    ("Bone 50%",           15.2,   58.4),   # alto-destra (ore 1)
    ("Acrylic",            60.0,   58.2),   # alto-destra
    ("Air",                90.5,   59.3),   # alto (ore 12, foro aria)
    ("PMP",               120.5,   57.4),   # alto-sinistra
    ("Lung #7112",        166.0,   59.1),   # sinistra
    ("Delrin",            194.4,   59.7),   # sinistra-basso
    ("Polystyrene",       237.9,   57.7),   # basso-sinistra
    ("Teflon",            270.5,   57.8),   # basso (ore 6)
    ("Bone 20%",          299.6,   58.0),   # basso-destra
    ("LDPE",              344.8,   58.4),   # destra-basso
]

# Raggio ROI in mm (= 3.5 mm, diametro 7 mm — IPEM 91 / Catphan 700 Manual)
# già definito in ROI_RADIUS_MM = 3.5 in cima al file

# WL/WW per il display del plot finale (copre Air→Teflon)
DISPLAY_WL = 0
DISPLAY_WW = 2200

# WL/WW per la revisione ROI interattiva (contrasto "Cerebro")
REVIEW_WL = 40
REVIEW_WW = 400


# Offset (riga, colonna) in mm nello stesso orientamento degli inserti.
PSF_PIN_OFFSETS_MM = {
    "bead_0.28": (18.2, 18.0),
    "bead_0.18": (-18.0, 18.0),
    "wire_0.05": (0.0, 24.5),
}
PSF_ROI_HALF_MM = 5.0
_WATER_OFFSET_MM = (-19.7, -20.0)


def locate_ctp682_rois(arr, center_rc, ps, is_hu=True):
    """Registra gli inserti e propone le ROI PSF sul layout CTP682."""
    arr = np.asarray(arr, dtype=float)
    center = np.asarray(center_rc)
    radius = max(3, int(ROI_RADIUS_MM / ps))
    pin_half = max(8, int(PSF_ROI_HALF_MM / ps))
    names, angles, distances = zip(*INSERT_POSITIONS)
    angles = np.radians(angles)
    distances = np.asarray(distances)
    smooth = ndimage.gaussian_filter(arr, sigma=2.0 / ps)

    # La correlazione stima orientamento e specchiatura dal profilo dell'anello.
    # L'identità dei singoli inserti rimane legata alla loro posizione.
    expected = np.array([HU_NOMINAL[name][0] for name in names])
    expected -= expected.mean()
    rotations = np.radians(np.arange(-180.0, 180.0, 0.5))
    best_score = 0.0
    anchor_contrast = 0.0
    rotation, mirror = 0.0, 1
    for side in (1, -1):
        angle = angles if side == 1 else np.pi - angles
        theta = angle + rotations[:, None]
        rows = center[0] - np.sin(theta) * distances / ps
        cols = center[1] + np.cos(theta) * distances / ps
        values = ndimage.map_coordinates(smooth, [rows, cols], order=1, mode="nearest")
        values -= values.mean(axis=1, keepdims=True)
        norms = np.linalg.norm(values, axis=1) * np.linalg.norm(expected)
        scores = (values @ expected) / np.maximum(norms, 1e-6)
        index = int(np.argmax(scores))
        if scores[index] > best_score:
            best_score = scores[index]
            rotation, mirror = rotations[index], side
            anchor_contrast = values[index, names.index("Teflon")] - values[index, names.index("Air")]

    registered = best_score >= 0.75 and anchor_contrast >= (500 if is_hu else 40)
    if not registered:
        rotation, mirror = 0.0, 1
    sine, cosine = math.sin(rotation), math.cos(rotation)

    def project(row_mm, col_mm):
        col_mm *= mirror
        return center + np.array([
            cosine * row_mm - sine * col_mm,
            sine * row_mm + cosine * col_mm,
        ]) / ps

    def position(name, rc, refine=False):
        if refine and registered:
            rr, cc = np.ogrid[:arr.shape[0], :arr.shape[1]]
            dist2 = ((rr - rc[0]) * ps)**2 + ((cc - rc[1]) * ps)**2
            core_rows, core_cols = np.where(dist2 <= 8**2)
            background = smooth[(dist2 >= 9**2) & (dist2 <= 11**2)]
            if core_rows.size and background.size:
                nominal = HU_NOMINAL[name][0]
                level = float(np.median(background))
                sign = 1 if nominal > (level if is_hu else 60) else -1
                contrast = sign * (smooth[core_rows, core_cols] - level)
                peak = float(np.percentile(contrast, 90))
                if peak > (8 if is_hu else 3):
                    weights = np.maximum(contrast - peak * 0.55, 0)
                    measured_center = np.average([core_rows, core_cols], axis=1, weights=weights)
                    if np.linalg.norm(measured_center - rc) * ps <= 4.0:
                        rc = measured_center
        rc = np.clip(np.rint(rc).astype(int), radius, np.array(arr.shape) - radius - 1)
        return {"name": name, "row": int(rc[0]), "col": int(rc[1]),
                "radius_px": radius, "nom_hu": HU_NOMINAL[name][0]}

    inserts = [
        position(name, project(-dist * math.sin(angle), dist * math.cos(angle)), refine=True)
        for name, angle, dist in zip(names, angles, distances)
    ]
    water = position("Water", project(*_WATER_OFFSET_MM)) if registered else None

    pins = []
    if registered:
        for pin_type, offset in PSF_PIN_OFFSETS_MM.items():
            row, col = project(*offset)
            search_px = max(2, int(math.ceil(3.0 / ps)))
            r, c = int(round(row)), int(round(col))
            patch = arr[max(0, r-search_px):r+search_px+1, max(0, c-search_px):c+search_px+1]
            if patch.shape != (2*search_px+1, 2*search_px+1):
                continue
            pr, pc = np.unravel_index(np.argmax(patch), patch.shape)
            background = float(np.median(patch))
            noise = 1.4826 * np.median(np.abs(patch - background))
            if patch[pr, pc] - background < max(45 if is_hu else 8, 6 * noise):
                continue
            pr, pc = r-search_px+pr, c-search_px+pc
            if pin_half <= pr < arr.shape[0]-pin_half and pin_half <= pc < arr.shape[1]-pin_half:
                pins.append({"type": pin_type, "rc": [int(pr), int(pc)]})
    return {
        "inserts": inserts, "water": water, "pins": pins,
        "fine_ramps": [
            {
                "center_rc": project(0, col).tolist(),
                "axis_rc": [cosine, sine],
                "half_length_px": math.ceil(25 / ps),
                "half_width_px": max(1, round(1.5 / ps)),
            }
            for col in (-35, 35) if registered
        ],
    }


def get_roi_positions(arr: np.ndarray, center_rc: tuple, ps: float, is_hu=True) -> list:
    """Restituisce le ROI dei dieci inserti fissi."""
    return locate_ctp682_rois(arr, center_rc, ps, is_hu)["inserts"]


def _measure_rois(arr, positions, ps) -> list[dict]:
    """
    Misura media e std in una ROI circolare per ogni posizione fornita.
    Non fa nessuna ricerca automatica: usa direttamente le coordinate.
    Mantiene il nome associato a ciascuna posizione.
    """
    blobs = []
    for pos in positions:
        r, c  = pos["row"], pos["col"]
        r_px  = pos["radius_px"]
        mask  = _mask_circle(arr.shape, (r, c), r_px)
        vals  = arr[mask]
        if vals.size == 0:
            continue
        mean_val = float(np.mean(vals))
        std_val  = float(np.std(vals))
        blobs.append({
            "name"      : pos["name"],
            "center_rc" : (r, c),
            "radius_px" : r_px,
            "mean_val"  : mean_val,
            "std_val"   : std_val,
        })
    blobs.sort(key=lambda b: b["mean_val"])
    return blobs


# ==============================================================================
# PASSO 3: ASSEGNAZIONE MATERIALI
# ==============================================================================
def _assign_materials_from_names(blobs, is_hu, hu_profile=DEFAULT_HU_PROFILE) -> list[InsertRoi]:
    """Valuta ogni ROI rispetto all’intervallo del materiale nella sua posizione."""
    references = HU_PROFILES[hu_profile]
    results = []
    for blob in blobs:
        name = blob.get("name", "Unknown")
        if name not in references:
            continue
        nom, lo, hi = references[name]
        mean_val = float(blob["mean_val"])
        delta = round(mean_val - nom, 1) if is_hu else None
        range_delta = delta_to_hu_range(mean_val, lo, hi) if is_hu else None
        results.append(InsertRoi(
            name=name,
            center_rc=blob["center_rc"],
            radius_px=blob["radius_px"],
            mean_val=round(mean_val, 1),
            std_val=round(blob["std_val"], 1),
            nominal_hu=nom,
            hu_min=lo,
            hu_max=hi,
            delta_hu=delta,
            hu_tolerance=round((hi - lo) / 2, 1),
            passed=range_delta == 0 if is_hu else None,
            delta_to_range_hu=range_delta,
        ))
    return results

# ==============================================================================
# PASSO 4: SPESSORE DI STRATO (RAMP 23°) — ROI RETTANGOLARE
# ==============================================================================

def _measure_slice_thickness(arr, center_rc, ps, is_hu, fine_ramp_offsets=None):
    """Sample both fine ramps in the registered phantom orientation."""
    layout = locate_ctp682_rois(arr, center_rc, ps, is_hu)
    offsets = fine_ramp_offsets if fine_ramp_offsets is not None else [(0, 0), (0, 0)]
    measurements = []
    for ramp, (dr, dc) in zip(layout["fine_ramps"], offsets):
        length, width = ramp["half_length_px"], ramp["half_width_px"]
        along = np.arange(-length, length + 1)
        across = np.arange(-width, width + 1)
        row, col = ramp["center_rc"]
        row_axis, col_axis = ramp["axis_rc"]
        row, col = row + dr, col + dc
        rr = row + along[:, None] * row_axis - across * col_axis
        cc = col + along[:, None] * col_axis + across * row_axis
        if rr.min() < 0 or cc.min() < 0 or rr.max() >= arr.shape[0] or cc.max() >= arr.shape[1]:
            invalid = _bead_profile_measurement([], ps, 0.25)
            invalid["reason"] = "La finestra della rampa esce dall’immagine"
            measurements.append(invalid)
            continue
        patch = ndimage.map_coordinates(np.asarray(arr, dtype=float), [rr, cc], order=1)
        measurements.append(_bead_profile_measurement(patch.max(axis=1), ps, 0.25))
    return _bead_ramp_results(measurements)


def measure_thickness_from_rect(arr, rect_corners, ps, nom_thickness):
    """Measure a 23° wire ramp along the long axis of its ROI."""
    patch = _ramp_patch(arr, rect_corners)
    if not patch.size:
        return 0.0
    profile = patch.max(axis=int(patch.shape[0] >= patch.shape[1]))
    if profile.size < 5:
        return 0.0
    edge = max(1, len(profile) // 5)
    background = float(np.median(np.r_[profile[:edge], profile[-edge:]]))
    net_peak = float(profile.max()) - background
    if net_peak < 10:
        return 0.0
    bounds = _half_height_bounds(np.arange(profile.size), profile, background + net_peak / 2)
    return round((bounds[1] - bounds[0]) * ps * RAMP_THICKNESS_FACTOR, 2) if bounds else 0.0


# ==============================================================================
# FUNZIONE PRINCIPALE
# ==============================================================================


# ==============================================================================
# PASSO 6: PSF RADIALE → MTF (da pin acrilici indicati dall'utente)
# ==============================================================================

def _mtf_of_disk(freq_lpmm: np.ndarray, diam_mm: float) -> np.ndarray:
    """MTF analitica di un disco uniforme di diametro diam_mm: |2J1(πdf)/(πdf)|"""
    from scipy.special import j1
    x = np.pi * diam_mm * freq_lpmm
    with np.errstate(invalid="ignore", divide="ignore"):
        mtf = np.where(x < 1e-6, 1.0, np.abs(2.0 * j1(x) / x))
    return np.clip(mtf, 1e-6, 1.0)


def _pin_mtf_lsf(patch: np.ndarray, ps: float,
                 n_bins: int = 48) -> tuple:
    """
    Calcola la MTF da un singolo pin tramite ESF radiale → LSF → |FFT|.

    Metodo Droege & Morin (1982) adattato:
    1. Rileva il centro del pin con fit parabolico sub-pixel (max 2D)
    2. Costruisce l'ESF: media in anelli radiali 0..r_max
    3. Normalizza ESF: 0 all'esterno, 1 al centro
    4. Deriva LSF = -dESF/dr  (negativa perché ESF scende con r)
    5. |FFT(LSF)| normalizzata al valore a freq→0

    Ritorna (freq_lpmm, mtf) con frequenze uniformi 0..Nyquist.
    """
    from scipy.ndimage import uniform_filter1d

    h, w = patch.shape
    # ── Centro sub-pixel tramite fit parabolico ────────────────────────────
    cy0, cx0 = np.unravel_index(np.argmax(patch), patch.shape)
    # fit parabolico 3x3 attorno al massimo
    cy, cx = float(cy0), float(cx0)
    if 1 <= cy0 <= h - 2 and 1 <= cx0 <= w - 2:
        Zy = patch[cy0-1:cy0+2, cx0]
        Zx = patch[cy0, cx0-1:cx0+2]
        if Zy[1] > Zy[0] and Zy[1] > Zy[2]:
            cy = cy0 + 0.5 * (Zy[0] - Zy[2]) / (Zy[0] - 2*Zy[1] + Zy[2] + 1e-9)
        if Zx[1] > Zx[0] and Zx[1] > Zx[2]:
            cx = cx0 + 0.5 * (Zx[0] - Zx[2]) / (Zx[0] - 2*Zx[1] + Zx[2] + 1e-9)

    # ── ESF radiale ───────────────────────────────────────────────────────
    r_max_px = min(cy, h - cy, cx, w - cx) * 0.9
    r_max_px = min(r_max_px, h / 2.0, w / 2.0)
    if r_max_px < 3:
        return None, None

    # Campiona l'ESF in bin di 0.5 pixel
    r_step  = 0.5
    r_edges = np.arange(0, r_max_px + r_step, r_step)
    r_cents = 0.5 * (r_edges[:-1] + r_edges[1:])
    esf     = np.zeros(len(r_cents))
    counts  = np.zeros(len(r_cents), dtype=int)

    Y, X   = np.mgrid[:h, :w]
    dist   = np.sqrt((Y - cy)**2 + (X - cx)**2)

    for i in range(len(r_cents)):
        mask = (dist >= r_edges[i]) & (dist < r_edges[i+1])
        if mask.sum() > 0:
            esf[i]    = float(np.mean(patch[mask]))
            counts[i] = int(mask.sum())

    # Rimuovi bin vuoti
    ok  = counts > 0
    if ok.sum() < 6:
        return None, None
    r_cents = r_cents[ok]
    esf     = esf[ok]

    # Normalizza: bg = media ultimi 20% dei raggi
    n_bg   = max(1, int(len(esf) * 0.2))
    bg     = float(np.mean(esf[-n_bg:]))
    peak   = float(esf[0])
    rng    = peak - bg
    if abs(rng) < 1.0:
        return None, None

    esf_n  = (esf - bg) / rng   # 1 al centro, 0 all'esterno

    # ── LSF = −dESF/dr ───────────────────────────────────────────────────
    esf_sm = uniform_filter1d(esf_n, size=3)
    lsf    = -np.gradient(esf_sm, r_step * ps)   # unità: 1/mm
    lsf    = np.clip(lsf, 0, None)               # solo il lato positivo

    if lsf.max() < 1e-9:
        return None, None

    # ── FFT della LSF → MTF ───────────────────────────────────────────────
    # Zero-pad generosamente per risoluzione in frequenza fine
    n_fft  = max(512, int(2 ** np.ceil(np.log2(len(lsf) * 16))))
    lsf_p  = np.zeros(n_fft)
    lsf_p[:len(lsf)] = lsf / lsf.sum()   # normalizza energia

    fft_l  = np.abs(np.fft.rfft(lsf_p))
    freq   = np.fft.rfftfreq(n_fft, d=r_step * ps)  # lp/mm

    # Normalizza a MTF(0) = 1
    if fft_l[0] < 1e-9:
        return None, None
    mtf = fft_l / fft_l[0]

    # Resampling a n_bins uniformi 0..freq_max (non solo Nyquist)
    # Estende il range per catturare MTF10 anche con pixel spacing grande
    freq_max   = min(float(freq[-1]), 1.0 / ps)  # max = 1/ps lp/mm
    freq_uni   = np.linspace(0, freq_max, n_bins)
    mtf_uni    = np.interp(freq_uni, freq, mtf, right=0.0)
    mtf_uni    = np.clip(mtf_uni, 0.0, 1.5)

    return freq_uni, mtf_uni


# Diametri fisici nominali dei pin (mm) per la deconvoluzione
_PIN_DIAMETERS_MM = {
    "bead_0.28": 0.28,
    "wire_0.05": 0.05,
    "bead_0.18": 0.18,
}


def compute_psf_mtf(arr: np.ndarray, pin_centers_rc: list,
                    ps: float, roi_radius_mm: float = PSF_ROI_HALF_MM,
                    pin_types: list = None) -> tuple:
    """
    Calcola la MTF da pin puntiformi.

    Metodo: ESF radiale → LSF → |FFT(LSF)| con deconvoluzione
    della dimensione fisica del pin (solo per bead ≥ 0.1 mm).

    Ritorna (freq_lpmm, mtf_mean, mtf50, mtf10).
    """
    if pin_types is None:
        pin_types = ["bead_0.28"] * len(pin_centers_rc)

    half_px  = max(8, int(roi_radius_mm / ps))
    mtf_ind  = {}   # {ptype: [mtf1, mtf2, ...]}
    freq_axis = None

    for pin_rc, ptype in zip(pin_centers_rc, pin_types):
        pr, pc = int(round(pin_rc[0])), int(round(pin_rc[1]))
        r0 = max(0, pr - half_px); r1 = min(arr.shape[0], pr + half_px + 1)
        c0 = max(0, pc - half_px); c1 = min(arr.shape[1], pc + half_px + 1)
        patch = arr[r0:r1, c0:c1].astype(np.float64)

        if patch.shape[0] < 8 or patch.shape[1] < 8:
            print(f"    [PSF] Pin ({pr},{pc}): patch troppo piccola — skip")
            continue

        # Sottrai background (percentile 5% bordo esterno)
        border = max(2, int(min(patch.shape) * 0.20))
        bm = np.zeros(patch.shape, dtype=bool)
        bm[:border, :] = bm[-border:, :] = bm[:, :border] = bm[:, -border:] = True
        bg = float(np.percentile(patch[bm], 5)) if bm.sum() > 0 else 0.0
        patch_bg = patch - bg

        freq, mtf_raw = _pin_mtf_lsf(patch_bg, ps)

        if freq is None:
            print(f"    [PSF] Pin ({pr},{pc}) [{ptype}]: LSF fallita — skip")
            continue

        if freq_axis is None:
            freq_axis = freq

        # Deconvoluzione della dimensione fisica del pin
        d_mm = _PIN_DIAMETERS_MM.get(ptype, 0.05)
        if d_mm >= 0.1:
            mtf_disc = _mtf_of_disk(freq, d_mm)
            mtf_sys  = np.clip(mtf_raw / mtf_disc, 0.0, 1.2)
        else:
            mtf_sys = mtf_raw.copy()

        # Rinormalizza e smoothing finale
        from scipy.ndimage import uniform_filter1d
        mtf_sys = uniform_filter1d(mtf_sys, size=3)
        if mtf_sys[0] > 1e-6:
            mtf_sys = mtf_sys / mtf_sys[0]
        mtf_sys = np.clip(mtf_sys, 0.0, 1.0)

        mtf_ind.setdefault(ptype, []).append(mtf_sys)
        print(f"    [PSF] Pin ({pr},{pc}) [{ptype}] d={d_mm}mm: "
              f"patch {patch.shape}  bg={bg:.1f}")

    if not mtf_ind or freq_axis is None:
        return np.array([]), np.array([]), 0.0, 0.0

    # Media intra-tipo poi media inter-tipo
    mtf_per_type = {t: np.mean(curves, axis=0)
                    for t, curves in mtf_ind.items()}
    mtf_mean = np.mean(list(mtf_per_type.values()), axis=0)

    # ── Converti frequenze da lp/mm a lp/cm ──────────────────────────────
    freq_axis_lpcm = freq_axis * 10.0  # lp/mm → lp/cm

    def _at(target, freq, mtf):
        for i in range(len(mtf) - 1):
            if mtf[i] >= target >= mtf[i + 1]:
                t = (target - mtf[i]) / (mtf[i + 1] - mtf[i] + 1e-9)
                return round(float(freq[i] + t * (freq[i + 1] - freq[i])), 2)
        return 0.0

    mtf50 = _at(0.5,  freq_axis_lpcm, mtf_mean)
    mtf10 = _at(0.1,  freq_axis_lpcm, mtf_mean)
    mtf02 = _at(0.02, freq_axis_lpcm, mtf_mean)
    print(f"    [PSF] MTF aggregata: MTF50={mtf50:.2f} lp/cm  "
          f"MTF10={mtf10:.2f} lp/cm  MTF2={mtf02:.2f} lp/cm  "
          f"({sum(len(v) for v in mtf_ind.values())} pin)")
    for ptype, mtf_t in mtf_per_type.items():
        m50 = _at(0.5,  freq_axis_lpcm, mtf_t)
        m10 = _at(0.1,  freq_axis_lpcm, mtf_t)
        m02 = _at(0.02, freq_axis_lpcm, mtf_t)
        print(f"      [{ptype}]: MTF50={m50:.2f}  MTF10={m10:.2f}  MTF2={m02:.2f}")

    # Costruisce dizionario MTF50/10/2 per tipo — ritornato al chiamante
    # Il chiamante (analyze_ctp682) lo salverà in res.psf_mtf_per_type
    _per_type_out = {}
    for ptype, mtf_t in mtf_per_type.items():
        _per_type_out[ptype] = {
            "mtf_50": _at(0.5,  freq_axis_lpcm, mtf_t),
            "mtf_10": _at(0.1,  freq_axis_lpcm, mtf_t),
            "mtf_02": _at(0.02, freq_axis_lpcm, mtf_t),
            "freq"  : freq_axis_lpcm,
            "mtf"   : mtf_t,
        }

    return freq_axis_lpcm, mtf_mean, mtf50, mtf10, mtf02, _per_type_out


# Etichette e colori per i tipi di pin PSF (usati nel plot e nel report)
_PSF_PIN_LABELS = {
    "bead_0.28": "Bead 0.28 mm (Tungsteno)",
    "wire_0.05": "Wire 0.05 mm (Tungsteno)",
    "bead_0.18": "Bead 0.18 mm (Tungsteno)",
}
PSF_PIN_COLORS = {
    "bead_0.28": "#e879f9",
    "wire_0.05": "#facc15",
    "bead_0.18": "#38bdf8",
}


def draw_psf_roi(ax, center_rc, ps, pin_type):
    """Disegna la regione PSF e restituisce il semilato in pixel."""
    from matplotlib.patches import Rectangle

    row, col = center_rc
    half = max(8, int(PSF_ROI_HALF_MM / ps))
    color = PSF_PIN_COLORS.get(pin_type, PSF_PIN_COLORS["bead_0.28"])
    ax.add_patch(Rectangle((col - half, row - half), 2 * half, 2 * half,
                           edgecolor=color, fill=False, linewidth=1.5))
    for direction in (-1, 1):
        ax.plot((col - half, col + half), (row - direction * half, row + direction * half),
                color=color, linewidth=0.8)
    return half


def plot_psf_report(arr: np.ndarray, psf_pins: list,
                    ps: float, output_dir: str,
                    freq_lpmm=None, mtf_mean=None,
                    mtf50: float = 0.0, mtf10: float = 0.0,
                    mtf02: float = 0.0,
                    per_type: dict = None) -> str:
    """
    Genera il PNG di report PSF/MTF.

    Layout 2 righe:
      Riga 1: una colonna per pin (LSF radiale)
      Riga 2: profili ESF per pin + pannello MTF grande (per tipo + media)
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    if not psf_pins:
        return ""

    half_px = max(8, int(PSF_ROI_HALF_MM / ps))
    n_pins        = len(psf_pins)

    _TYPE_LABELS = {
        "wire_0.05": "Wire 0.05 mm",
        "bead_0.18": "Bead 0.18 mm",
        "bead_0.28": "Bead 0.28 mm",
    }

    # Layout: 2 righe
    # Riga 1: n_pins colonne (LSF)
    # Riga 2: n_pins colonne (ESF/profilo) + 1 colonna grande MTF
    n_cols_r2 = n_pins + 1
    n_cols    = max(n_pins, n_cols_r2)

    fig = plt.figure(figsize=(max(4 * n_cols, 14), 8))
    fig.suptitle("CTP682 — PSF / LSF / MTF  (pin bead & wire)", fontsize=10)

    # Griglia: 2 righe, n_cols colonne
    # Riga 2 ultima colonna spanning nello stesso spazio ma più larga
    import matplotlib.gridspec as gridspec
    gs = gridspec.GridSpec(2, n_cols, figure=fig,
                           hspace=0.45, wspace=0.35,
                           left=0.05, right=0.97)

    axes_lsf = [fig.add_subplot(gs[0, i]) for i in range(n_pins)]
    axes_esf = [fig.add_subplot(gs[1, i]) for i in range(n_pins)]
    ax_mtf   = fig.add_subplot(gs[:, n_pins])  # ultima colonna, entrambe le righe

    mtf_curves_local = []  # (freq, mtf, label, color) da LSF locale

    for idx, pin in enumerate(psf_pins):
        ax_lsf = axes_lsf[idx]
        ax_esf = axes_esf[idx]

        rc    = pin.get("rc") or pin.get("center_rc") or (0, 0)
        ptype = pin.get("type", "bead_0.28")
        color = PSF_PIN_COLORS.get(ptype, "#e879f9")
        label = _TYPE_LABELS.get(ptype, ptype)

        pr, pc = int(round(rc[0])), int(round(rc[1]))
        r0, r1 = max(0, pr - half_px), min(arr.shape[0], pr + half_px + 1)
        c0, c1 = max(0, pc - half_px), min(arr.shape[1], pc + half_px + 1)
        patch  = arr[r0:r1, c0:c1].astype(np.float64)

        if patch.shape[0] < 4 or patch.shape[1] < 4:
            for ax in (ax_lsf, ax_esf):
                ax.text(0.5, 0.5, "Patch\nnon disp.", ha="center", va="center",
                        transform=ax.transAxes, fontsize=7)
            ax_lsf.set_title(f"Pin {idx+1}: {label}", fontsize=7)
            continue

        h, w   = patch.shape
        cy_p, cx_p = h / 2.0, w / 2.0
        Y, X   = np.ogrid[:h, :w]
        dist_p = np.sqrt((Y - cy_p)**2 + (X - cx_p)**2)

        r_max = int(half_px * 0.9)
        radii = np.arange(0, r_max + 1)
        esf   = np.zeros(len(radii))
        for i_r, r in enumerate(radii):
            ring = (dist_p >= r - 0.5) & (dist_p < r + 0.5)
            esf[i_r] = float(np.mean(patch[ring])) if ring.sum() > 0 else 0.0

        from scipy.ndimage import uniform_filter1d
        esf_sm = uniform_filter1d(esf, size=3)
        lsf    = np.abs(np.gradient(esf_sm))
        if lsf.max() > 1e-9:
            lsf = lsf / lsf.max()

        # MTF locale
        fft_lsf = np.abs(np.fft.rfft(lsf))
        freq_ax = np.fft.rfftfreq(len(lsf), d=ps)
        if fft_lsf[0] > 1e-9:
            fft_lsf = fft_lsf / fft_lsf[0]
        mtf_curves_local.append((freq_ax, fft_lsf, label, color))

        r_mm = radii * ps

        # ── Riga 1: LSF ──────────────────────────────────────────────────────
        ax_lsf.plot(r_mm, lsf, "-", color=color, lw=2)
        ax_lsf.fill_between(r_mm, 0, lsf, alpha=0.15, color=color)
        ax_lsf.set_xlabel("r (mm)", fontsize=7)
        ax_lsf.set_ylabel("LSF norm.", fontsize=7)
        ax_lsf.set_title(f"Pin {idx+1}: {label}", fontsize=7)
        ax_lsf.tick_params(labelsize=6)
        ax_lsf.grid(True, alpha=0.25)
        ax_lsf.set_xlim(0, None); ax_lsf.set_ylim(0, 1.05)

        # ── Riga 2: ESF normalizzata ──────────────────────────────────────────
        esf_norm = (esf_sm - esf_sm.min()) / max(esf_sm.max() - esf_sm.min(), 1e-9)
        ax_esf.plot(r_mm, esf_norm, "-", color=color, lw=2)
        ax_esf.fill_between(r_mm, 0, esf_norm, alpha=0.12, color=color)
        ax_esf.set_xlabel("r (mm)", fontsize=7)
        ax_esf.set_ylabel("ESF norm.", fontsize=7)
        ax_esf.set_title(f"ESF Pin {idx+1}", fontsize=7)
        ax_esf.tick_params(labelsize=6)
        ax_esf.grid(True, alpha=0.25)
        ax_esf.set_xlim(0, None); ax_esf.set_ylim(-0.05, 1.1)

    # ── Pannello MTF grande (ultima colonna, entrambe le righe) ──────────────
    nyq_lpcm = 0.5 / ps * 10

    if per_type:
        # Curve per tipo con marker ai valori MTF50/10/2
        for ptype, data in per_type.items():
            c      = PSF_PIN_COLORS.get(ptype, "#94a3b8")
            lbl    = _TYPE_LABELS.get(ptype, ptype)
            f50    = round(data["mtf_50"], 2)
            f10    = round(data["mtf_10"], 2)
            f02    = round(data["mtf_02"], 2)
            freq_t = data["freq"]
            mtf_t  = data["mtf"]
            ax_mtf.plot(freq_t, mtf_t, "-", color=c, lw=2.2,
                        label=f"{lbl}", zorder=4)
            # Marker sui valori MTF50/10/2
            for fval, mval, mk, ms_ in [(f50, 0.5, "o", 9),
                                         (f10, 0.1, "s", 8),
                                         (f02, 0.02,"^", 8)]:
                if fval > 0:
                    ax_mtf.plot(fval, mval, mk, color=c, ms=ms_,
                                mec="white", mew=1.2, zorder=6)
                    ax_mtf.annotate(f"{fval}",
                                    (fval, mval),
                                    xytext=(4, 4), textcoords="offset points",
                                    fontsize=6.5, color=c, fontweight="bold")

    # Curva media aggregata (con deconvoluzione) — prominente
    if mtf_mean is not None and freq_lpmm is not None and len(freq_lpmm) > 1:
        mtf50_cm = round(mtf50, 2) if mtf50 else 0
        mtf10_cm = round(mtf10, 2) if mtf10 else 0
        mtf02_cm = round(mtf02, 2) if mtf02 else 0
        mean_lbl = f"Media  MTF50={mtf50_cm}  MTF10={mtf10_cm}  MTF2={mtf02_cm} lp/cm"
        ax_mtf.plot(freq_lpmm, mtf_mean, "k-", lw=2.8,
                    alpha=0.85, label=mean_lbl, zorder=5)
        # Marker prominenti sulla curva media
        for fval, mval, mk in [(mtf50_cm, 0.5, "D"),
                                (mtf10_cm, 0.1, "D"),
                                (mtf02_cm, 0.02,"D")]:
            if fval > 0:
                ax_mtf.plot(fval, mval, mk, color="black", ms=9,
                            mec="white", mew=1.5, zorder=7)
                ax_mtf.annotate(f"  {fval} lp/cm",
                                (fval, mval),
                                xytext=(6, 0), textcoords="offset points",
                                fontsize=7.5, color="black", fontweight="bold",
                                va="center")

    # Curve LSF locali (raw, no deconvoluzione) — tratteggio sottile
    for freq_ax, fft_lsf, lbl, color in mtf_curves_local:
        ax_mtf.plot(freq_ax * 10, fft_lsf, ":", color=color,
                    lw=1.0, alpha=0.30, zorder=2)

    # Linee orizzontali MTF 50/10/2
    ax_mtf.axhline(0.5,  color="orange", ls="--", lw=1.5,
                   label="50%", alpha=0.8, zorder=3)
    ax_mtf.axhline(0.1,  color="red",    ls="--", lw=1.5,
                   label="10%", alpha=0.8, zorder=3)
    ax_mtf.axhline(0.02, color="#f43f5e", ls=":", lw=1.2,
                   label="2%", alpha=0.8, zorder=3)
    ax_mtf.axvline(nyq_lpcm, color="gray", ls=":", lw=1,
                   label=f"Nyquist {nyq_lpcm:.1f}", zorder=3)

    ax_mtf.set_title("MTF", fontsize=9, fontweight="bold")
    ax_mtf.set_xlabel("Frequenza [lp/cm]", fontsize=9)
    ax_mtf.set_ylabel("MTF (normalizzata)", fontsize=9)
    ax_mtf.set_xlim(0, nyq_lpcm * 1.1)
    ax_mtf.set_ylim(0, 1.18)
    ax_mtf.legend(fontsize=6.5, loc="upper right", framealpha=0.9)
    ax_mtf.grid(True, alpha=0.3)

    out = os.path.join(output_dir, "catphan700_ctp682_psf.png")
    fig.savefig(out, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"  [PSF] Salvato: {out}")
    return out


def analyze_ctp682(sl, positions=None,
                   ramp_rect=None,
                   bead_ramps=None,
                   psf_pins=None,
                   hu_profile=DEFAULT_HU_PROFILE,
                   fine_ramp_offsets=None) -> "Ctp682Results":
    """
    Analisi completa del modulo CTP682.

    Parametri:
        sl          : DicomSlice
        positions   : list[dict] | None — posizioni ROI sensitometria
        ramp_rect   : list[tuple] | None — [(r0,c0),(r1,c1)] rettangolo ramp 23°
                      (metodo wire: FWHM × 0.42)
        bead_ramps  : dict | None — {"rect1": [(r0,c0),(r1,c1)],
                                     "rect2": [(r0,c0),(r1,c1)],
                                     "spacing_z_mm": float}
                      (metodo bead: conta picchi gaussiani)
        psf_pins    : list[dict] | None — pin PSF/MTF
    """
    print(f"\n{'='*60}")
    print(f"[CTP682] Analisi  "
          f"scala={'HU' if sl.is_hu else '0-255'}  "
          f"ps={sl.pixel_spacing_mm:.4f}mm  "
          f"file={sl.filename}")
    print(f"{'='*60}")

    arr = sl.pixel_array
    ps  = sl.pixel_spacing_mm
    res = Ctp682Results(is_hu=sl.is_hu, pixel_spacing_mm=ps, hu_profile=hu_profile)

    # ── 1. Centro phantom ─────────────────────────────────────────────────────
    print("\n  [1] Centro phantom")
    center = find_phantom_center(arr, ps)
    res.phantom_center_rc = center

    # ── 2. Misura ROI ─────────────────────────────────────────────────────────
    print("\n  [2] Misura ROI inserti")
    if positions is None:
        positions = get_roi_positions(arr, center, ps, sl.is_hu)
    blobs = _measure_rois(arr, positions, ps)
    res.n_found = len(blobs)

    # ── 3. Valutazione materiali ──────────────────────────────────────────────
    res.inserts = _assign_materials_from_names(blobs, sl.is_hu, hu_profile)
    res.n_assigned = len(res.inserts)
    if sl.is_hu:
        required = {name for name, *_ in INSERT_POSITIONS}
        measured = {roi.name for roi in res.inserts}
        res.insert_ranges_passed = required <= measured and all(roi.passed for roi in res.inserts)

    if sl.is_hu and res.inserts:
        n_pass = sum(1 for r in res.inserts if r.passed is True)
        n_tot  = sum(1 for r in res.inserts if r.passed is not None)
        # Calcola R² linearità: regressione HU misurato vs HU nominale
        _nom = [r.nominal_hu for r in res.inserts if r.nominal_hu is not None]
        _mis = [r.mean_val for r in res.inserts if r.nominal_hu is not None]
        if len(_nom) >= 3:
            _nom_a = np.array(_nom, dtype=float)
            _mis_a = np.array(_mis, dtype=float)
            _ss_tot = float(((_mis_a - _mis_a.mean()) ** 2).sum())
            _n = len(_nom_a)
            _sx = _nom_a.sum(); _sy = _mis_a.sum()
            _sxx = (_nom_a**2).sum(); _sxy = (_nom_a * _mis_a).sum()
            _denom = _n * _sxx - _sx * _sx
            if abs(_denom) > 1e-9 and _ss_tot > 1e-9:
                _a = (_n * _sxy - _sx * _sy) / _denom
                _b = (_sy - _a * _sx) / _n
                _pred = _a * _nom_a + _b
                _ss_res = float(((_mis_a - _pred) ** 2).sum())
                res.linearity_r2 = round(1.0 - _ss_res / _ss_tot, 5)
        # Criterio PASS: R² > 0.9 (non dipende dal numero di inserti entro tolleranza)
        res.linearity_passed = res.linearity_r2 >= 0.9
        print(f"    Linearità: {n_pass}/{n_tot} inserti OK  R²={res.linearity_r2:.5f}  "
              f"[{'PASS' if res.linearity_passed else 'FAIL'} — soglia R²≥0.9]")

    # ── 3b. Energia efficace del fascio ───────────────────────────────────────
    print("\n  [3b] Energia efficace del fascio")
    if sl.is_hu and res.inserts:
        try:
            kev, a, b, r2 = compute_effective_kev(res.inserts)
            res.effective_kev   = kev
            res.eff_reg_a       = a
            res.eff_reg_b       = b
            res.eff_r_squared   = r2
        except Exception as e:
            print(f"    [WARN] Energia efficace: {e}")
    else:
        print("    Skip (scala non-HU)")

    # ── 4. Spessore di strato ─────────────────────────────────────────────────
    print("\n  [4] Spessore di strato")

    bead_data = {}
    wire_thickness = 0.0
    has_bead_roi = bead_ramps and (bead_ramps.get("rect1") or bead_ramps.get("rect2"))
    if has_bead_roi:
        base_spacing = bead_ramps.get("spacing_z_mm", 1.0)
        bead_data = measure_thickness_from_bead_ramps(
            arr, bead_ramps.get("rect1"), bead_ramps.get("rect2"), ps,
            bead_ramps.get("spacing_r1_mm", base_spacing), sl.slice_thickness_mm,
            spacing_z_r2=bead_ramps.get("spacing_r2_mm", base_spacing),
        )
        bead_data["mode"] = "manual"
        if not (bead_data.get("ramp1_thickness") and bead_data.get("ramp2_thickness")):
            automatic = _measure_slice_thickness(arr, center, ps, sl.is_hu)
            bead_data["automatic_comparison"] = {
                key: automatic.get(key, 0.0)
                for key in ("mean_thickness", "ramp1_thickness", "ramp2_thickness")
            }
    elif not ramp_rect:
        bead_data = _measure_slice_thickness(arr, center, ps, sl.is_hu, fine_ramp_offsets)
        bead_data["mode"] = "automatic"
        bead_data["adjusted"] = any(dr or dc for dr, dc in fine_ramp_offsets or [])
    else:
        bead_data["mode"] = "wire"

    if ramp_rect:
        wire_thickness = measure_thickness_from_rect(arr, ramp_rect, ps, sl.slice_thickness_mm)

    res.bead_ramp_data = bead_data
    res.bead_thickness_r1 = bead_data.get("ramp1_thickness", 0.0)
    res.bead_thickness_r2 = bead_data.get("ramp2_thickness", 0.0)
    res.bead_n_peaks_r1 = bead_data.get("ramp1_n_peaks", 0)
    res.bead_n_peaks_r2 = bead_data.get("ramp2_n_peaks", 0)
    bead_thickness = bead_data.get("mean_thickness", 0.0)
    th = bead_thickness or wire_thickness
    method = "FWHM bead" if bead_thickness else "FWHM filo" if wire_thickness else "non misurabile"
    nom = sl.slice_thickness_mm

    res.meas_thickness_mm = th
    res.thickness_nominal_mm = nom
    res.thickness_method = method
    res.thickness_passed  = (
        th > 0 and nom > 0 and abs(th - nom) <= _thickness_tolerance(nom))
    print(f"    Spessore ({method}): {th:.2f}mm  "
          f"nom={nom}mm  tol=±{_thickness_tolerance(nom)}mm  "
          f"[{'PASS' if res.thickness_passed else 'FAIL'}]"
          + (f"  [bead={bead_thickness:.2f}mm  wire={wire_thickness:.2f}mm]"
             if bead_thickness > 0 and wire_thickness > 0 else ""))

    # ── 5. PSF → MTF ──────────────────────────────────────────────────────────
    print("\n  [5] PSF / MTF")
    if psf_pins and len(psf_pins) >= 1:
        try:
            pin_centers = [p["rc"] for p in psf_pins]
            pin_types   = [p.get("type", "bead_0.28") for p in psf_pins]
            print(f"    Pin indicati: {len(pin_centers)} ({', '.join(pin_types)})")
            freq, mtf, mtf50, mtf10, mtf02, per_type = compute_psf_mtf(
                arr, pin_centers, ps, pin_types=pin_types)
            res.psf_mtf_freq     = freq
            res.psf_mtf_values   = mtf
            res.psf_mtf_50       = mtf50
            res.psf_mtf_10       = mtf10
            res.psf_mtf_02       = mtf02
            res.psf_pins_data    = list(psf_pins)
            res.psf_mtf_per_type = per_type
            print(f"    MTF50={mtf50} lp/cm  MTF10={mtf10} lp/cm  MTF2={mtf02} lp/cm")
        except Exception as e:
            print(f"    [WARN] PSF/MTF: {e}")
    else:
        print("    Pin PSF non indicati — skip")

    # ── Riepilogo ─────────────────────────────────────────────────────────────
    print(f"\n  [RIEPILOGO CTP682]")
    print(f"    Inserti trovati  : {res.n_found}")
    print(f"    Inserti assegnati: {res.n_assigned}")
    print(f"    Linearità HU     : {'PASS' if res.linearity_passed else 'FAIL'}")
    if res.effective_kev:
        print(f"    Energia efficace : {res.effective_kev} keV  R²={res.eff_r_squared}")
    print(f"    Spessore stimato : {res.meas_thickness_mm} mm")
    print(f"    Spessore         : {'PASS' if res.thickness_passed else 'FAIL'}")
    if res.psf_mtf_50:
        print(f"    PSF MTF50        : {res.psf_mtf_50} lp/cm")

    return res


# ==============================================================================
# PLOT
# ==============================================================================

def save_dicom_roi_only(sl, res, output_dir, wl: float = None, ww: float = None):
    """
    Salva l'immagine DICOM CTP682 con gli inserti sensitometrici.
    Stile dark coerente con gli altri moduli.
    Filename: catphan700_ctp682_dicom.png
    Nota: usata solo come archivio — la griglia 'Immagini Analizzate'
    mostra catphan700_ctp682_ramp.png al suo posto.
    """
    import os
    import numpy as np
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    arr = sl.pixel_array
    ps  = sl.pixel_spacing_mm

    if wl is not None and ww is not None:
        lo_disp = float(wl - ww / 2)
        hi_disp = float(wl + ww / 2)
    elif sl.is_hu:
        lo_disp = float(DISPLAY_WL - DISPLAY_WW / 2)
        hi_disp = float(DISPLAY_WL + DISPLAY_WW / 2)
    else:
        lo_disp = float(np.percentile(arr, 2))
        hi_disp = float(np.percentile(arr, 98))

    fig, ax = plt.subplots(1, 1, figsize=(7, 7))
    fig.patch.set_facecolor("#0f172a")
    ax.set_facecolor("#0f172a")
    ax.imshow(arr, cmap="gray", vmin=lo_disp, vmax=hi_disp, origin="upper")
    ax.axis("off")

    # Cerchio phantom
    cy, cx = res.phantom_center_rc
    ax.add_patch(plt.Circle(
        (cx, cy), PHANTOM_RADIUS_MM / ps,
        color="white", fill=False, linewidth=1, linestyle="--", alpha=0.4))
    ax.plot(cx, cy, "+w", ms=8, lw=1)

    # ROI inserti: verde=PASS, rosso=FAIL, giallo=non-HU
    for roi in res.inserts:
        color = "#22c55e" if roi.passed is True else (
                "#ef4444" if roi.passed is False else "#facc15")
        ax.add_patch(plt.Circle(
            (roi.center_rc[1], roi.center_rc[0]),
            roi.radius_px, color=color, fill=False, linewidth=2))
        ax.text(
            roi.center_rc[1], roi.center_rc[0] - roi.radius_px - 3,
            f"{roi.name.split()[0]}\n{roi.mean_val:.0f}",
            color=color, fontsize=6, ha="center", va="bottom", fontweight="bold")

    title = (f"CTP682 — Sensitometria  WL={int((lo_disp+hi_disp)/2)}"
             f"  WW={int(hi_disp-lo_disp)}\n"
             f"{sl.filename}  z={sl.slice_location:.1f}mm"
             f"  Z={res.meas_thickness_mm:.2f}mm")
    ax.set_title(title, color="white", fontsize=7, pad=3)

    plt.tight_layout(pad=0.3)
    out = os.path.join(output_dir, "catphan700_ctp682_dicom.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"  [DICOM-only CTP682] Salvato: {out}")
    return out



def save_dicom_ramp_psf(sl, res, output_dir, bead_ramps=None, psf_pins=None,
                         wl: float = None, ww: float = None):
    """
    Salva l'immagine DICOM CTP682 con sovrapposte:
      - Rettangoli delle bead-ramp (spessore di strato)
      - Cerchi dei pin PSF/MTF
    Filename fisso: catphan700_ctp682_ramp.png
    """
    import os
    import numpy as np
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    # Niente da disegnare → skip
    has_ramps = bead_ramps and (bead_ramps.get("rect1") or bead_ramps.get("rect2"))
    has_psf   = psf_pins and len(psf_pins) > 0
    if not has_ramps and not has_psf:
        return None

    arr = sl.pixel_array
    ps  = sl.pixel_spacing_mm

    if wl is not None and ww is not None:
        lo_disp = float(wl - ww / 2)
        hi_disp = float(wl + ww / 2)
    elif sl.is_hu:
        lo_disp = float(REVIEW_WL - REVIEW_WW / 2)
        hi_disp = float(REVIEW_WL + REVIEW_WW / 2)
    else:
        lo_disp = float(np.percentile(arr, 2))
        hi_disp = float(np.percentile(arr, 98))

    fig, ax = plt.subplots(1, 1, figsize=(7, 7))
    fig.patch.set_facecolor("#0f172a")
    ax.set_facecolor("#0f172a")
    ax.imshow(arr, cmap="gray", vmin=lo_disp, vmax=hi_disp, origin="upper")
    ax.axis("off")

    # Cerchio phantom
    cy, cx = res.phantom_center_rc
    ax.add_patch(plt.Circle(
        (cx, cy), PHANTOM_RADIUS_MM / ps,
        color="white", fill=False, linewidth=1, linestyle="--", alpha=0.35))
    ax.plot(cx, cy, "+w", ms=8, lw=1)

    # Bead ramp — rettangoli gialli
    if has_ramps:
        for key, color, label in [("rect1", "#facc15", "Ramp 1"),
                                   ("rect2", "#fb923c", "Ramp 2")]:
            rect = bead_ramps.get(key)
            if not rect:
                continue
            (r0, c0), (r1, c1) = rect
            rmin, rmax = min(r0, r1), max(r0, r1)
            cmin, cmax = min(c0, c1), max(c0, c1)
            ax.add_patch(Rectangle(
                (cmin, rmin), cmax - cmin, rmax - rmin,
                edgecolor=color, facecolor="none", linewidth=2))
            ax.text(cmin, rmin - 4, label,
                    color=color, fontsize=8, fontweight="bold", va="bottom")

    # ROI PSF quadrate, con diagonali centrate sul pin.
    _PSF_LABELS = {
        "bead_0.28": "Bead 0.28",
        "wire_0.05": "Wire 0.05",
        "bead_0.18": "Bead 0.18",
    }
    if has_psf:
        for i, pin in enumerate(psf_pins):
            rc    = pin.get("rc") or pin.get("center_rc") or (0, 0)
            ptype = pin.get("type", "bead_0.28")
            color = PSF_PIN_COLORS.get(ptype, "#e879f9")
            label = _PSF_LABELS.get(ptype, ptype)
            pr, pc = int(round(rc[0])), int(round(rc[1]))
            r_psf_px = draw_psf_roi(ax, (pr, pc), ps, ptype)
            ax.text(pc, pr - r_psf_px - 3,
                    f"PSF{i+1} {label}",
                    color=color, fontsize=7, ha="center", va="bottom",
                    fontweight="bold",
                    bbox=dict(fc="#00000099", ec="none", pad=1))

    # Titolo compatto
    th_str = f"  Z={res.meas_thickness_mm:.2f}mm" if res.meas_thickness_mm > 0 else ""
    title = (f"CTP682 — Rampe + PSF  WL={int((lo_disp+hi_disp)/2)}"
             f"  WW={int(hi_disp-lo_disp)}{th_str}\n"
             f"{sl.filename}  z={sl.slice_location:.1f}mm")
    ax.set_title(title, color="white", fontsize=7, pad=3)

    plt.tight_layout(pad=0.3)
    out = os.path.join(output_dir, "catphan700_ctp682_ramp.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"  [DICOM ramp+PSF] Salvato: {out}")
    return out

def plot_ctp682(sl, res: Ctp682Results, output_dir: str) -> str:
    """
    Genera un PNG con due pannelli:
      - Sinistra: immagine con ROI sovrapposte
      - Destra: grafico linearità HU (se scala HU) o barchart valori (se 0-255)

    Ritorna il path del PNG salvato.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    print("[PLOT] CTP682...")
    arr, ps = sl.pixel_array, sl.pixel_spacing_mm
    # WL/WW: copre tutto il range Air (-1100) → Teflon (+1100)
    if sl.is_hu:
        lo_disp = float(DISPLAY_WL - DISPLAY_WW / 2)
        hi_disp = float(DISPLAY_WL + DISPLAY_WW / 2)
    else:
        lo_disp = float(np.percentile(arr, 2))
        hi_disp = float(np.percentile(arr, 98))

    fig, axes = plt.subplots(1, 2, figsize=(16, 7))
    fig.suptitle(
        f"CTP682 — Sensitometria & Geometria\n"
        f"{sl.filename}  "
        f"({'HU' if sl.is_hu else '0-255'})  "
        f"z={sl.slice_location:.1f}mm  "
        f"ps={ps:.4f}mm",
        fontsize=11
    )

    # ── Pannello sinistro: immagine + ROI ─────────────────────────────────────
    ax = axes[0]
    ax.imshow(arr, cmap="gray", vmin=lo_disp, vmax=hi_disp, origin="upper")
    ax.set_title(
        f"ROI inserti ({res.n_found} trovati, {res.n_assigned} assegnati)\n"
        f"Spessore={res.meas_thickness_mm}mm  "
        f"[{'PASS' if res.thickness_passed else 'FAIL'}]",
        fontsize=8
    )
    ax.axis("off")

    # Cerchio phantom
    ax.add_patch(plt.Circle(
        (res.phantom_center_rc[1], res.phantom_center_rc[0]),
        PHANTOM_RADIUS_MM / ps,
        color="cyan", fill=False, linewidth=1, linestyle="--", alpha=0.7
    ))
    ax.plot(res.phantom_center_rc[1], res.phantom_center_rc[0],
            "+c", ms=10, lw=1.5)

    # ROI inserti
    for roi in res.inserts:
        if roi.passed is True:
            color = "lime"
        elif roi.passed is False:
            color = "red"
        else:
            color = "yellow"
        ax.add_patch(plt.Circle(
            (roi.center_rc[1], roi.center_rc[0]),
            roi.radius_px, color=color, fill=False, linewidth=2
        ))
        ax.text(
            roi.center_rc[1],
            roi.center_rc[0] - roi.radius_px - 4,
            f"{roi.name}\n{roi.mean_val:.0f}",
            color=color, fontsize=6, ha="center", va="bottom", fontweight="bold"
        )

    # ── Pannello destro: linearità HU o barchart ──────────────────────────────
    ax2 = axes[1]
    rois_with_nom = [r for r in res.inserts if r.nominal_hu is not None]

    if res.is_hu and rois_with_nom:
        nom   = [r.nominal_hu for r in rois_with_nom]
        meas  = [r.mean_val   for r in rois_with_nom]
        errs  = [r.std_val    for r in rois_with_nom]
        names = [r.name       for r in rois_with_nom]
        colors= ["lime" if r.passed else ("red" if r.passed is False else "yellow")
                 for r in rois_with_nom]

        # Barre di errore ± std
        ax2.errorbar(nom, meas, yerr=errs, fmt="none",
                     ecolor="gray", capsize=3, zorder=3)
        ax2.scatter(nom, meas, c=colors, s=80, zorder=5,
                    edgecolors="black", linewidths=0.5)
        for n, m, nm in zip(nom, meas, names):
            ax2.annotate(nm, (n, m), textcoords="offset points",
                         xytext=(6, 3), fontsize=7)

        # Linea ideale y=x e intervalli dei singoli materiali.
        lo2 = min(nom + meas) - 80
        hi2 = max(nom + meas) + 80
        ax2.plot([lo2, hi2], [lo2, hi2], "k--", lw=1, label="Ideale y=x")
        for roi in rois_with_nom:
            if roi.hu_min is not None and roi.hu_max is not None:
                ax2.plot([roi.nominal_hu, roi.nominal_hu],
                         [roi.hu_min, roi.hu_max],
                         color="orange", lw=1.5, alpha=0.6, zorder=2)

        ax2.set_xlabel("HU nominale (centro range manuale)")
        ax2.set_ylabel("HU misurato")
        ax2.set_title("Linearità HU")
        ax2.legend(fontsize=8)

    else:
        # Scala non-HU: barchart con colori per passed/failed
        if rois_with_nom:
            names  = [r.name     for r in rois_with_nom]
            vals   = [r.mean_val for r in rois_with_nom]
            colors = ["steelblue"] * len(names)
            bars   = ax2.bar(range(len(names)), vals, color=colors)
            ax2.set_xticks(range(len(names)))
            ax2.set_xticklabels(names, rotation=35, ha="right", fontsize=8)
            ax2.set_ylabel("Valore pixel (0-255)")
            ax2.set_title("Valori ROI\n(scala non-HU — confronto nominale non disponibile)")
        else:
            ax2.text(0.5, 0.5, "Nessun inserito assegnato",
                     ha="center", va="center", transform=ax2.transAxes)

    ax2.grid(True, alpha=0.3)
    plt.tight_layout()

    # Salva versione completa (con grafici)
    out = os.path.join(output_dir, "catphan700_ctp682.png")
    fig.savefig(out, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"  Salvato: {out}")
    
    # Salva ANCHE versione DICOM-only per report (stessa finestra del plot principale)
    dicom_only_path = save_dicom_roi_only(
        sl, res, output_dir,
        wl=float(DISPLAY_WL if sl.is_hu else (lo_disp + hi_disp) / 2),
        ww=float(DISPLAY_WW if sl.is_hu else (hi_disp - lo_disp)))
    
    return out
    

