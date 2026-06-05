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

# Tolleranze per-materiale (IPEM 91 Tab. A2
# e le tolleranze del manuale Catphan 700)
# Tolleranze derivate dal range del manuale: (hi - lo) / 2 arrotondate
# Mantenute come riferimento IPEM 91 — i range in HU_NOMINAL sono la fonte primaria
HU_TOLERANCE_PER_MAT = {
    "Air"        : 30.0,   # range manuale: 60 HU  → ±30
    "Lung #7112" : 57.5,   # range manuale: 115 HU → ±57.5
    "PMP"        : 24.0,   # range manuale: 48 HU  → ±24
    "LDPE"       : 17.0,   # range manuale: 34 HU  → ±17
    "Polystyrene": 18.0,   # range manuale: 36 HU  → ±18
    "Acrylic"    : 22.5,   # range manuale: 45 HU  → ±22.5
    "Bone 20%"   : 26.0,   # range manuale: 52 HU  → ±26
    "Delrin"     : 21.5,   # range manuale: 43 HU  → ±21.5
    "Bone 50%"   : 58.0,   # range manuale: 116 HU → ±58
    "Teflon"     : 59.5,   # range manuale: 119 HU → ±59.5
}

def _hu_tolerance(material_name: str) -> float:
    """Tolleranza HU per-materiale. Fallback a HU_TOLERANCE globale."""
    return HU_TOLERANCE_PER_MAT.get(material_name, HU_TOLERANCE)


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

# Distanza minima/massima degli inserti sensitometrici dal centro  [mm]
INSERT_DIST_MIN_MM = 30.0
INSERT_DIST_MAX_MM = 70.0

# Valori HU nominali dal manuale Catphan 700, tolleranze ±40 HU (IPEM 91).
# Valori HU nominali e range di tolleranza per-materiale (IPEM 91 Tab. A2).
# Formato: (nominale, lo, hi) — lo/hi calcolati da nominale ± tolleranza per-materiale.
# Nota: le tolleranze variano per materiale (IPEM 91, manuale Catphan 700):
#   Air: ±50  |  Lung: ±80  |  Bone50: ±60  |  Teflon: ±50  |  tutti gli altri: ±20
# Range HU dal manuale Catphan 700 (tabella "Nominal material formulation", pag. 13)
# Formato: (nominale, lo, hi) — lo/hi sono i range ESATTI del manuale
HU_NOMINAL = {
    "Air"        : (-1016.0, -1046, -986),   # manuale: -1046 : -986
    "Lung #7112" : ( -867.5,  -925, -810),   # manuale: -925  : -810
    "PMP"        : ( -196.0,  -220, -172),   # manuale: -220  : -172
    "LDPE"       : ( -104.0,  -121,  -87),   # manuale: -121  : -87
    "Polystyrene": (  -47.0,   -65,  -29),   # manuale: -65   : -29
    "Acrylic"    : (  114.5,    92,  137),   # manuale: 92    : 137
    "Bone 20%"   : (  237.0,   211,  263),   # manuale: 211   : 263
    "Delrin"     : (  365.5,   344,  387),   # manuale: 344   : 387
    "Bone 50%"   : (  725.0,   667,  783),   # manuale: 667   : 783
    "Teflon"     : ( 1000.5,   941, 1060),   # manuale: 941   : 1060
}
#==============================================================================
#── INSERT_POSITIONS ─────────────────────────────────────────────────
#===========================================================================
# ─── Posizioni nominali inserti CTP682 (schema fisico fisso) ─────────────────
# (nome, angolo_CCW_gradi_da_asse_+X, dist_mm)
# Angoli misurati in senso antiorario (CCW) dall'asse +X (ore 3).
# Air è al centro (dist=0). Tutti gli altri inserti periferici sono a ~30 mm.
# Fonte: Catphan 700 User Manual Rev. F, Fig. 3-3 / 3-4.
#
# Orientamento di riferimento con Air-hole in alto (ore 12 = 90° CCW):
#
#               Air  ← top (centro)
#         PMP             Acrylic
#     Lung Foam               Bone 20%
#    LDPE                         Bone 50%
#     Polystyrene             Delrin
#         Teflon  ← bottom (ore 6)
#
INSERT_POSITIONS = [
    # nome           ang_CCW_deg  dist_mm  (calibrazione FINALE 26/03/2026)
    ("Air",              90.5,    59.3),   # alto (ore 12)
    ("PMP",             120.5,    57.4),   # alto-sinistra
    ("Lung #7112",      166.0,    59.1),   # sinistra
    ("LDPE",            344.8,    58.4),   # destra-basso
    ("Polystyrene",     237.9,    57.7),   # basso-sinistra
    ("Teflon",          270.5,    57.8),   # basso (ore 6)
    ("Delrin",          194.4,    59.7),   # sinistra-basso
    ("Bone 20%",        299.6,    58.0),   # basso-destra
    ("Bone 50%",         15.2,    58.4),   # alto-destra (ore 1)
    ("Acrylic",          60.0,    58.2),   # alto-destra
]

# Nomi ordinati per HU crescente (usato per assegnazione)
MATERIALS_BY_HU = sorted(HU_NOMINAL.keys(), key=lambda n: HU_NOMINAL[n][0])

# ---------------------------------------------------------------------------
# Database μ_lin (cm⁻¹) per i materiali CTP682.
# Fonte primaria: attinuationCoef.py (NIST XCOM, già in cm⁻¹).
# Lung #7112, Bone 20%, Bone 50%: da sensitometrydata.xlsx (μ_mass × densità).
# Il database è costruito una volta sola (_get_mu_lin_db) e restituisce
#   {nome: (kev_array, mu_lin_array)}  — numpy arrays.
# ---------------------------------------------------------------------------

def _find_sensitometry_xlsx() -> str:
    """Cerca sensitometrydata.xlsx accanto a ctp682.py o nella CWD."""
    candidates = [
        Path(__file__).parent / "sensitometrydata.xlsx",
        Path("sensitometrydata.xlsx"),
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return ""


def _build_mu_lin_db() -> dict:
    """
    Costruisce il database μ_lin (cm⁻¹) per tutti i materiali CTP682.

    Materiali da attinuationCoef.py (già in cm⁻¹):
        Water, Air, Acrylic, Delrin, LDPE, PMP, Polystyrene, Teflon
    Materiali da sensitometrydata.xlsx (μ_mass cm²/g × densità g/cm³):
        Lung #7112, Bone 20%, Bone 50%

    Ritorna {nome: (kev_array, mu_lin_array)}.
    """
    try:
        from attinuationCoef import AttCoef
    except ImportError as e:
        print(f"[WARN] _build_mu_lin_db: {e}")
        return {}

    kev_arr = np.array(AttCoef["kev"], dtype=float)
    db: dict = {}

    for key, name in [
        ("Water",       "Water"),
        ("Air",         "Air"),
        ("Acrylic",     "Acrylic"),
        ("Delrin",      "Delrin"),
        ("LDPE",        "LDPE"),
        ("PMP",         "PMP"),
        ("Polystyrene", "Polystyrene"),
        ("Teflon",      "Teflon"),
    ]:
        if key in AttCoef:
            db[name] = (kev_arr, np.array(AttCoef[key], dtype=float))

    xlsx_path = _find_sensitometry_xlsx()
    if xlsx_path:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(xlsx_path)
            for sheet, ctp_name, rho in [
                ("Lung",    "Lung #7112", 0.19),
                ("Bone 20", "Bone 20%",   1.14),
                ("Bone 50", "Bone 50%",   1.40),
            ]:
                if sheet not in wb.sheetnames:
                    continue
                rows = [(r[0], r[7]) for r in wb[sheet].iter_rows(min_row=2, values_only=True)
                        if r[0] and r[7] is not None]
                if not rows:
                    continue
                db[ctp_name] = (
                    np.array([r[0] * 1000 for r in rows]),   # MeV → keV
                    np.array([r[1] * rho   for r in rows]),  # cm²/g × g/cm³
                )
        except Exception as exc:
            print(f"[WARN] Lettura Excel sensitometria: {exc}")
    else:
        print("[WARN] sensitometrydata.xlsx non trovato — Lung e Bone esclusi da E_eff")

    return db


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

    Metodo fisico (griglia continua 40-150 keV, passo 1 keV):
      Per ogni energia E:
        1. Calcola μ_rel(E) = μ_lin_mat(E) / μ_lin_water(E) usando i dati
           NIST da attinuationCoef.py e sensitometrydata.xlsx.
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

    for kev in np.arange(40, 151, 1, dtype=float):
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

def measure_thickness_from_bead_ramps(arr: np.ndarray,
                                       rect1: list, rect2: list,
                                       ps: float,
                                       spacing_z_mm: float,
                                       nom_thickness: float,
                                       spacing_z_r2: float = None,
                                       threshold: float = 0.5) -> dict:
    """
    Calcola lo spessore di strato dai profili verticali delle due rampe bead.

    Metodo corretto (manuale Catphan 700 CTP682, identico al CTP591 del 600):
      1. Profilo verticale dalla ROI (media sull'asse orizzontale).
      2. Trova tutti i picchi bead con _peak_local_max_1d_simple.
      3. Calcola la distanza media inter-picco in pixel → calibra la scala
         spaziale (ogni inter-picco corrisponde a spacing_z_mm sull'asse Z).
      4. Costruisce l'envelope delle ampiezze nette dei picchi.
      5. Interpola l'envelope e misura la FWHM continua (al 50% del massimo).
      6. Spessore = (FWHM_envelope_px / mean_inter_peak_px) × spacing_z_mm

    Nota: le rampe sono inclinate a 23° rispetto al piano assiale.
    """
    from scipy.ndimage import uniform_filter1d
    from scipy.interpolate import interp1d

    def _profile_from_rect(rect):
        (r0, c0), (r1, c1) = rect
        r_min, r_max = int(min(r0, r1)), int(max(r0, r1))
        c_min, c_max = int(min(c0, c1)), int(max(c0, c1))
        r_min = max(0, r_min); r_max = min(arr.shape[0] - 1, r_max)
        c_min = max(0, c_min); c_max = min(arr.shape[1] - 1, c_max)
        patch = arr[r_min:r_max + 1, c_min:c_max + 1].astype(float)
        # MIP (Maximum Intensity Projection) lungo l'asse orizzontale:
        # prende il valore massimo per ogni riga → le bead emergono con
        # pieno contrasto senza diluizione dal background acrilico
        return np.max(patch, axis=1), r_min, r_max

    def _fwhm_of_envelope(peak_positions, peak_amplitudes):
        """Misura la FWHM dell'envelope dei picchi bead con interpolazione."""
        if len(peak_positions) < 2:
            return 0.0
        order = np.argsort(peak_positions)
        pos = peak_positions[order].astype(float)
        amp = peak_amplitudes[order].astype(float)
        env_max = amp.max()
        half_max = env_max / 2.0
        if len(pos) >= 4:
            env_interp = interp1d(pos, amp, kind='cubic',
                                  bounds_error=False, fill_value=0.0)
        else:
            env_interp = interp1d(pos, amp, kind='linear',
                                  bounds_error=False, fill_value=0.0)
        x_fine = np.linspace(pos[0], pos[-1], max(500, int(pos[-1] - pos[0]) * 10))
        env_fine = env_interp(x_fine)
        above_half = env_fine >= half_max
        if not np.any(above_half):
            return 0.0
        idx_above = np.where(above_half)[0]
        left_idx = idx_above[0]
        right_idx = idx_above[-1]
        if left_idx > 0:
            x_l, x_r = x_fine[left_idx - 1], x_fine[left_idx]
            y_l, y_r = env_fine[left_idx - 1], env_fine[left_idx]
            if abs(y_r - y_l) > 1e-9:
                left_crossing = x_l + (half_max - y_l) / (y_r - y_l) * (x_r - x_l)
            else:
                left_crossing = x_fine[left_idx]
        else:
            left_crossing = x_fine[left_idx]
        if right_idx < len(x_fine) - 1:
            x_l, x_r = x_fine[right_idx], x_fine[right_idx + 1]
            y_l, y_r = env_fine[right_idx], env_fine[right_idx + 1]
            if abs(y_r - y_l) > 1e-9:
                right_crossing = x_l + (half_max - y_l) / (y_r - y_l) * (x_r - x_l)
            else:
                right_crossing = x_fine[right_idx]
        else:
            right_crossing = x_fine[right_idx]
        return max(0.0, right_crossing - left_crossing)

    results = {}
    thicknesses = []
    # spacing per rampa: r1 usa spacing_z_mm, r2 usa spacing_z_r2 se fornito
    spacings = [spacing_z_mm, spacing_z_r2 if spacing_z_r2 is not None else spacing_z_mm]

    for idx, (rect, spacing_z) in enumerate(zip([rect1, rect2], spacings), start=1):
        profile, r_min, r_max = _profile_from_rect(rect)
        # usa spacing_z (locale al loop, corretto per questa rampa)
        smooth_px  = max(1, int(spacing_z * 0.3 / ps))
        profile_sm = uniform_filter1d(profile, size=smooth_px)
        n_pts      = len(profile_sm)

        results[f"ramp{idx}_profile"]  = profile_sm
        results[f"ramp{idx}_spacing"]  = spacing_z   # salvato per debug/report

        if n_pts < 4:
            results[f"ramp{idx}_thickness"] = 0.0
            results[f"ramp{idx}_n_peaks"]   = 0
            continue

        # ── Baseline e soglia (metodo manuale Catphan) ────────────────────
        # 1. Baseline: mediana del profilo (robusto — le bead sono pochi pixel,
        #    la maggioranza del profilo è background acrilico)
        baseline = float(np.median(profile_sm))
        # 2. Peak: massimo del profilo
        peak_val = float(profile_sm.max())
        # 3. Profilo netto = profilo - baseline (solo valori positivi)
        prof_net = np.clip(profile_sm - baseline, 0, None)
        peak_max = peak_val - baseline

        results[f"ramp{idx}_bg"] = baseline

        if peak_max < 5.0:
            print(f"    [THICK bead] Rampa {idx}: contrasto troppo basso — skip")
            results[f"ramp{idx}_thickness"] = 0.0
            results[f"ramp{idx}_n_peaks"]   = 0
            continue

        # Trova picchi bead sull'asse netto
        # Usa scipy.signal.find_peaks con distanza minima 1 — trova OGNI massimo locale.
        # Nessun pre-filtro: la soglia interattiva farà il resto.
        from scipy.signal import find_peaks as _find_peaks
        peak_indices, _ = _find_peaks(prof_net, distance=2, height=0)
        peaks = peak_indices

        results[f"ramp{idx}_peaks"]   = peaks
        results[f"ramp{idx}_n_peaks"] = len(peaks)

        if len(peaks) < 2:
            results[f"ramp{idx}_thickness"] = 0.0
            print(f"    [THICK bead] Rampa {idx}: "
                  f"{'nessun picco' if len(peaks) == 0 else '1 solo picco'} — skip")
            continue

        peak_amps = prof_net[peaks]
        env_max = float(peak_amps.max())

        # Distanza mediana inter-picco (dai picchi trovati direttamente)
        inter_peak_diffs = np.diff(peaks.astype(float))
        mean_inter_peak_px = float(np.median(inter_peak_diffs))

        print(f"    [THICK bead] Rampa {idx}: {len(peaks)} picchi trovati  "
              f"inter_peak_median={mean_inter_peak_px:.1f}px")

        if mean_inter_peak_px < 1.0:
            results[f"ramp{idx}_thickness"] = 0.0
            print(f"    [THICK bead] Rampa {idx}: inter-peak troppo piccolo")
            continue

        # ═══════════════════════════════════════════════════════════════════
        # FORMULA BEAD RAMP (Catphan Manual / Image Owl):
        #
        #   thickness = N_bead_sopra_50% × spacing_z
        #
        # Metodo: conta le bead con ampiezza netta ≥ 50% del picco massimo
        # netto, poi moltiplica per lo spacing Z noto tra bead:
        #   - Coarse ramps: 1.0 mm
        #   - Fine ramps: 0.25 mm
        #
        # Non serve tan(23°) perché lo spacing è già in Z (dato dal costruttore).
        # ═══════════════════════════════════════════════════════════════════

        # Conta bead sopra la soglia (threshold, default 50%)
        half_max_env = env_max * threshold
        n_above_half = int(np.sum(peak_amps >= half_max_env))

        if n_above_half < 1:
            results[f"ramp{idx}_thickness"] = 0.0
            print(f"    [THICK bead] Rampa {idx}: nessuna bead sopra 50% — skip")
            continue

        # Spessore = N × spacing_z
        thickness = round(n_above_half * spacing_z, 2)
        results[f"ramp{idx}_method"] = "count"

        half_max_abs = baseline + half_max_env

        thicknesses.append(thickness)
        results[f"ramp{idx}_thickness"] = thickness
        results[f"ramp{idx}_half_max"]  = half_max_abs
        results[f"ramp{idx}_mean_inter_peak_px"] = mean_inter_peak_px
        # Per la visualizzazione: salva solo i picchi sopra il 50% (quelli che contano)
        results[f"ramp{idx}_peaks_above"] = peaks[peak_amps >= half_max_env].tolist()
        print(f"    [THICK bead] Rampa {idx}: {len(peaks)} picchi totali, "
              f"{n_above_half} sopra 50% × {spacing_z}mm = {thickness:.2f}mm "
              f"(nom={nom_thickness}mm)")

    mean_th = round(float(np.mean(thicknesses)), 2) if thicknesses else 0.0
    results["mean_thickness"] = mean_th
    return results


def _peak_local_max_1d_simple(profile: np.ndarray,
                               min_distance: int = 2,
                               threshold_rel: float = 0.15) -> np.ndarray:
    """Trova massimi locali in un profilo 1D (versione locale per ctp682)."""
    from scipy.ndimage import maximum_filter
    if profile.size < 3:
        return np.array([], dtype=int)
    size     = 2 * min_distance + 1
    prof_max = maximum_filter(profile, size=size, mode="constant", cval=0)
    mask     = (profile == prof_max)
    mask[:min_distance]  = False
    mask[-min_distance:] = False
    threshold = float(profile.max()) * threshold_rel
    return np.where(mask & (profile > threshold))[0]


# ==============================================================================
# STRUTTURE DATI
# ==============================================================================

@dataclass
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


@dataclass
class Ctp682Results:
    """Risultati completi dell'analisi CTP682."""
    # Sensitometria
    inserts          : list  = field(default_factory=list)
    n_found          : int   = 0
    n_assigned       : int   = 0
    linearity_passed : bool  = False
    linearity_r2     : float = 0.0    # R² regressione HU misurato vs nominale

    # Spessore di strato (ramp 23°): Z = FWHM × 0.42
    meas_thickness_mm  : float = 0.0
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


def _segment_inserts(arr, center_rc, ps):
    """
    Trova i centri degli inserti CTP682 tramite Hough circle nella corona
    anulare r=38..68mm (dove stanno fisicamente gli inserti), poi assegna
    nome per nearest-HU.

    Modifiche rispetto alla versione precedente:
    - Corona piu' stretta (38..68mm vs 30..70mm) per escludere la zona
      centrale piena di sfere acriliche e strutture CTP515
    - num_peaks aumentato a 40 con distanza minima 8mm
    - Filtro per accumulatore: scarta picchi con acc < 20% del massimo
    """
    from skimage.feature import canny
    from skimage.transform import hough_circle, hough_circle_peaks

    cy, cx = center_rc
    r_roi_px = max(3, int(ROI_RADIUS_MM / ps))

    if arr.min() > -100:
        print("    [SEG] Scala non-HU - skip segmentazione automatica")
        return []

    # 1. Corona anulare stretta dove stanno gli inserti (38..68mm)
    R_INNER_MM = 38.0
    R_OUTER_MM = 68.0
    r_min_px = R_INNER_MM / ps
    r_max_px = R_OUTER_MM / ps
    Y, X = np.ogrid[:arr.shape[0], :arr.shape[1]]
    dist_map = np.sqrt((Y - cy)**2 + (X - cx)**2)
    ring_mask = (dist_map >= r_min_px) & (dist_map <= r_max_px)

    # 2. Bordi Canny solo nella corona
    arr_f    = arr.astype(float)
    lo, hi   = np.percentile(arr_f, 1), np.percentile(arr_f, 99)
    arr_norm = np.clip((arr_f - lo) / max(hi - lo, 1.0), 0.0, 1.0)
    arr_ring = np.where(ring_mask, arr_norm, 0.0)
    edges = canny(arr_ring, sigma=2.0, low_threshold=0.05, high_threshold=0.25)

    # 3. Hough circle: raggi fisici 5..16mm
    r_px_min  = max(2, int(5.0  / ps))
    r_px_max  =        int(16.0 / ps)
    radii     = np.arange(r_px_min, r_px_max + 1, 1)
    hough_res = hough_circle(edges, radii)
    min_dist  = int(8.0 / ps)    # distanza minima tra centri
    acc, cx_h, cy_h, rr_h = hough_circle_peaks(
        hough_res, radii,
        num_peaks=40,
        min_xdistance=min_dist,
        min_ydistance=min_dist,
    )
    print(f"    [SEG] Hough: {len(cx_h)} picchi totali")

    # 4. Filtra: solo picchi nella corona + accumulatore >= 20% del max
    acc_thresh = float(acc.max()) * 0.20 if len(acc) > 0 else 0.0
    candidates = []
    for i in range(len(cx_h)):
        if acc[i] < acc_thresh:
            continue
        r_c = float(cy_h[i])
        c_c = float(cx_h[i])
        d   = math.hypot(r_c - cy, c_c - cx)
        if not (r_min_px <= d <= r_max_px):
            continue
        roi_mask = _mask_circle(arr.shape, (int(round(r_c)), int(round(c_c))), r_roi_px)
        vals = arr[roi_mask]
        if vals.size == 0:
            continue
        mean_hu = float(np.mean(vals))
        std_hu  = float(np.std(vals))
        candidates.append({
            "row"    : int(round(r_c)),
            "col"    : int(round(c_c)),
            "acc"    : float(acc[i]),
            "mean_hu": mean_hu,
            "std_hu" : std_hu,
            "dist_mm": d * ps,
        })

    print(f"    [SEG] Candidati nella corona (acc>={acc_thresh:.2f}): {len(candidates)}")
    if len(candidates) < 5:
        print("    [SEG] Candidati insufficienti - fallback posizioni nominali")
        return []

    # 5. Nearest-HU matching greedy
    #    Priorita' ai candidati piu' distinguibili (gap HU dal secondo materiale)
    materials_by_hu = sorted(HU_NOMINAL.keys(), key=lambda n: HU_NOMINAL[n][0])

    for cand in candidates:
        dists = sorted(abs(cand["mean_hu"] - HU_NOMINAL[n][0]) for n in materials_by_hu)
        cand["confidence"] = dists[1] - dists[0] if len(dists) > 1 else 0.0

    candidates.sort(key=lambda c: -c["confidence"])

    used_mat = set()
    used_rc  = []
    positions = []

    for cand in candidates:
        # Deduplicazione spaziale: scarta se troppo vicino a un centro gia' assegnato
        too_close = any(
            math.hypot(cand["row"] - r, cand["col"] - c) * ps < 8.0
            for r, c in used_rc
        )
        if too_close:
            continue

        remaining = [n for n in materials_by_hu if n not in used_mat]
        if not remaining:
            break
        best_d, best_n = min(
            (abs(cand["mean_hu"] - HU_NOMINAL[n][0]), n)
            for n in remaining
        )
        if best_d > 300.0:
            print(f"    [SEG] HU={cand['mean_hu']:.0f}: delta minimo {best_d:.0f} > 300, scartato")
            continue

        used_mat.add(best_n)
        used_rc.append((cand["row"], cand["col"]))
        positions.append({
            "name"     : best_n,
            "row"      : cand["row"],
            "col"      : cand["col"],
            "radius_px": r_roi_px,
            "nom_hu"   : HU_NOMINAL[best_n][0],
        })
        print(f"    [SEG] {best_n:12s}: HU={cand['mean_hu']:7.1f} "
              f"nom={HU_NOMINAL[best_n][0]:7.1f} "
              f"delta={cand['mean_hu']-HU_NOMINAL[best_n][0]:+.0f} "
              f"dist={cand['dist_mm']:.1f}mm "
              f"rc=({cand['row']},{cand['col']})")

        if len(positions) == len(HU_NOMINAL):
            break

    print(f"    [SEG] Inserti assegnati: {len(positions)}/11")
    return positions


def _find_anchors(arr, center_rc, ps):
    """
    Trova i tre inserti "ancora" piu' distinguibili nella corona 35..70mm:
      - Teflon:    massimo HU assoluto  (>800 HU)
      - Air:       minimo HU assoluto   (<-800 HU)
      - Bone 50%:  secondo massimo HU   (600..800 HU)

    Per ognuno: scansione griglia angolare x radiale, misura HU in ROI 5mm,
    poi raffinamento locale ±5mm.

    Ritorna dict {name: (angle_rad, dist_mm, hu)} per gli ancore trovate,
    e il valore medio di rotazione implicita rispetto alle posizioni nominali.
    """
    cy, cx  = center_rc
    r_inner = 35.0 / ps
    r_outer = 70.0 / ps
    n_ang   = 720
    n_rad   = 10
    r_roi   = max(3, int(5.0 / ps))

    # Griglia completa: misura HU media in ROI 5mm su tutti i punti
    grid = []
    for i_ang in range(n_ang):
        ang = 2 * math.pi * i_ang / n_ang
        for i_r in range(n_rad):
            d_px = r_inner + (r_outer - r_inner) * i_r / max(n_rad - 1, 1)
            r_c  = int(round(cy - d_px * math.sin(ang)))
            c_c  = int(round(cx + d_px * math.cos(ang)))
            if not (r_roi <= r_c < arr.shape[0]-r_roi and
                    r_roi <= c_c < arr.shape[1]-r_roi):
                continue
            mask = _mask_circle(arr.shape, (r_c, c_c), r_roi)
            hu   = float(np.mean(arr[mask]))
            grid.append((hu, ang, d_px * ps, r_c, c_c))

    if not grid:
        return {}

    grid.sort(key=lambda x: x[0])  # ordine crescente HU

    def _best_in_range(hu_min, hu_max, from_end):
        """Trova il punto con HU nel range, separato almeno 15mm dagli altri ancoraggi."""
        seq = reversed(grid) if from_end else iter(grid)
        for hu, ang, dist, rc, cc in seq:
            if not (hu_min <= hu <= hu_max):
                continue
            return {"angle_rad": ang, "dist_mm": dist,
                    "row": rc, "col": cc, "hu": hu}
        return None

    anchors = {}

    # 1. Teflon: HU > 800
    a = _best_in_range(800, 1200, from_end=True)
    if a:
        anchors["Teflon"] = a
        print(f"    [ANC] Teflon: {math.degrees(a['angle_rad']):.1f}deg  "
              f"HU={a['hu']:.0f}  dist={a['dist_mm']:.1f}mm")

    # 2. Air: HU < -800
    a = _best_in_range(-1200, -800, from_end=False)
    if a:
        anchors["Air"] = a
        print(f"    [ANC] Air:    {math.degrees(a['angle_rad']):.1f}deg  "
              f"HU={a['hu']:.0f}  dist={a['dist_mm']:.1f}mm")

    # 3. Bone 50%: HU 550..800
    a = _best_in_range(550, 800, from_end=True)
    if a:
        anchors["Bone 50%"] = a
        print(f"    [ANC] Bone50: {math.degrees(a['angle_rad']):.1f}deg  "
              f"HU={a['hu']:.0f}  dist={a['dist_mm']:.1f}mm")

    return anchors


def _rotation_from_anchors(anchors, flip_horizontal: bool = False):
    """
    Stima la rotazione del phantom dalla media pesata degli ancoraggi.
    Ogni ancora contribuisce: rot = angolo_trovato - angolo_nominale.
    Peso = distinguibilita' (piu' estremo il materiale, piu' affidabile).

    Se flip_horizontal=True, gli angoli nominali sono già adattati
    per la configurazione specchiata.
    """
    # Angoli nominali (convenzione: 0°=destra, 90°=alto, CCW positivo)
    # Calibrati da misure reali GE Revolution 16/03/2026 + bias -161.5°.
    ANCHOR_NOMINAL_DEG_NORMAL = {
        "Teflon"  : 110.4,
        "Air"     : 286.1,
        "Bone 50%":   2.3,
    }
    # Con flip orizzontale (specchio sull'asse verticale), cos(ang) cambia segno.
    # Quindi l'angolo nominale diventa 180° - ang_originale.
    ANCHOR_NOMINAL_DEG_FLIPPED = {
        name: (180.0 - deg) % 360.0
        for name, deg in ANCHOR_NOMINAL_DEG_NORMAL.items()
    }
    # Bone 50% ha peso ridotto perché condivide la zona con la rampa 23°
    ANCHOR_WEIGHT = {"Teflon": 3.0, "Air": 3.0, "Bone 50%": 2.0}

    nom_map = ANCHOR_NOMINAL_DEG_FLIPPED if flip_horizontal else ANCHOR_NOMINAL_DEG_NORMAL

    rots    = []
    weights = []
    for name, info in anchors.items():
        if name not in nom_map:
            continue
        nom_rad   = math.radians(nom_map[name])
        found_rad = info["angle_rad"]
        rot       = found_rad - nom_rad
        # Normalizza in [-pi, pi]
        rot = (rot + math.pi) % (2 * math.pi) - math.pi
        rots.append(rot)
        weights.append(ANCHOR_WEIGHT.get(name, 1.0))
        print(f"    [ROT] {name:10s}: trovato={math.degrees(found_rad):6.1f}deg  "
              f"nom={nom_map[name]:5.1f}deg  "
              f"rot_implicita={math.degrees(rot):+.1f}deg")

    if not rots:
        return 0.0

    # Filtro outlier: se un'ancora differisce > 40° dalla mediana delle altre,
    # viene esclusa (probabilmente ha trovato il materiale sbagliato).
    if len(rots) >= 3:
        rots_deg = [math.degrees(r) for r in rots]
        med_deg  = sorted(rots_deg)[len(rots_deg) // 2]
        filtered_rots = []; filtered_weights = []
        for r, w, rd in zip(rots, weights, rots_deg):
            diff = abs((rd - med_deg + 180) % 360 - 180)
            if diff <= 40.0:
                filtered_rots.append(r); filtered_weights.append(w)
            else:
                print(f"    [ROT] Outlier escluso: rot={rd:+.1f}° (|Δ|={diff:.0f}° > 40°)")
        if filtered_rots:
            rots, weights = filtered_rots, filtered_weights

    # Media pesata circolare
    sin_sum = sum(w * math.sin(r) for w, r in zip(weights, rots))
    cos_sum = sum(w * math.cos(r) for w, r in zip(weights, rots))
    rot_avg = math.atan2(sin_sum, cos_sum)
    print(f"    [ROT] Rotazione finale (media pesata): {math.degrees(rot_avg):+.2f}deg")
    return rot_avg


def _detect_flip(anchors) -> bool:
    """
    Decide se l'immagine richiede un flip orizzontale confrontando le posizioni
    di Air e Teflon.

    Convenzione senza flip: Air ~90° (alto), Teflon ~270° (basso).
    Con flip orizzontale i loro angoli si specchiano rispetto all'asse verticale:
    Air rimane ~90° (invariato perché sul meridiano), Teflon rimane ~270°
    (invariato); quello che cambia è il lato (sinistra/destra) degli altri inserti.

    Per rilevare il flip usiamo la coppia Air–Teflon: nel layout normale,
    procedendo da Air (alto) in senso orario si incontra prima Bone50% (destra)
    e poi Teflon (basso). Nel layout specchiato si incontra prima Teflon (basso)
    ma da sinistra.

    Euristica robusta:
    - Senza flip: ang(Bone50) deve trovarsi a DESTRA dell'asse Air-Teflon,
      cioè ang_bone50 ∈ (270°, 90°) in senso orario ≈ lato col>cx.
    - Con flip:   ang(Bone50) si trova a SINISTRA.

    Se Bone50% non è disponibile, usa il segno della differenza angolare
    tra la posizione trovata di Teflon e quella di Air rispetto all'atteso.
    """
    # Recupera gli angoli trovati in gradi
    air_found   = math.degrees(anchors["Air"]["angle_rad"])   if "Air"     in anchors else None
    teflon_found= math.degrees(anchors["Teflon"]["angle_rad"])if "Teflon"  in anchors else None
    bone_found  = math.degrees(anchors["Bone 50%"]["angle_rad"]) if "Bone 50%" in anchors else None

    # Angoli nominali calibrati + bias -161.5°
    AIR_NOM    = 286.1
    TEFLON_NOM = 110.4
    BONE50_NOM =   2.3

    # ── Strategia 1: usa Bone 50% come discriminatore laterale ────────────────
    if bone_found is not None and air_found is not None:
        # Calcola rotazione stimata dall'ancora Air (più stabile)
        rot_from_air = air_found - AIR_NOM
        # Angolo di Bone50% atteso senza flip, dopo applicazione rotazione
        bone_expected_no_flip = (BONE50_NOM + rot_from_air) % 360.0
        # Angolo di Bone50% atteso con flip (specchio rispetto asse verticale)
        bone_expected_flip    = ((180.0 - BONE50_NOM) - rot_from_air) % 360.0

        def _ang_diff(a, b):
            """Differenza angolare minima in gradi [-180, 180]."""
            d = (a - b + 180) % 360 - 180
            return abs(d)

        dist_no_flip = _ang_diff(bone_found, bone_expected_no_flip)
        dist_flip    = _ang_diff(bone_found, bone_expected_flip)
        flip = dist_flip < dist_no_flip
        print(f"    [FLIP] Bone50 trovato={bone_found:.1f}°  "
              f"atteso_noflip={bone_expected_no_flip:.1f}° (Δ{dist_no_flip:.1f})  "
              f"atteso_flip={bone_expected_flip:.1f}° (Δ{dist_flip:.1f})  "
              f"→ flip={'SÌ' if flip else 'NO'}")
        return flip

    # ── Strategia 2: solo Air + Teflon ────────────────────────────────────────
    if air_found is not None and teflon_found is not None:
        # Senza flip, il vettore Air→Teflon dovrebbe avere segno della differenza
        # angolare ~180° (sono opposti). Con flip, la chirality cambia:
        # la differenza angolare Air→Teflon in senso CW vs CCW discrimina.
        diff = (teflon_found - air_found + 360) % 360   # [0, 360)
        # Senza flip: Teflon è 180° dopo Air in senso CCW (antiorario) = diff ~180°
        # Con flip: diff ~180° anche, quindi questa strategia è meno affidabile.
        # Usiamo il segno della componente est (cos) di Bone50 rispetto al centro.
        # Fallback: nessun flip rilevato.
        print(f"    [FLIP] Solo Air+Teflon disponibili, flip non determinabile — assume NO")
        return False

    print(f"    [FLIP] Ancore insufficienti — assume NO flip")
    return False


def get_roi_positions(arr: np.ndarray, center_rc: tuple, ps: float) -> list:
    """
    Posizioni inserti CTP682 dal layout fisso INSERT_POSITIONS,
    ruotato dell'angolo effettivo del phantom.

    Stima rotazione:
      - Campiona un anello a 30 mm dal centro (720 punti).
      - Teflon (massimo HU, nominale 270° CCW) e Air (minimo HU,
        nominale 90° CCW) vengono usati come anchor.
      - Peso 65% Teflon + 35% Air; fallback a 0° se eccezione.

    Parametri
    ----------
    arr       : array 2D float (HU)
    center_rc : (row, col) centro phantom
    ps        : pixel spacing mm/px

    Ritorna
    -------
    list di dict {name, row, col, radius_px, nom_hu}
    """
    import math
    import numpy as np

    cy, cx   = center_rc
    r_roi_px = max(3, int(ROI_RADIUS_MM / ps))
    
    # Rotazione automatica DISABILITATA
    # Gli angoli in INSERT_POSITIONS sono già calibrati dal phantom reale.
    # Non serve cercare Teflon/Air perché le coordinate sono esatte.
    rot_deg = 0.0
    
    # Debug: stampa comunque per conferma
    print(f"    [CTP682] Rotazione: 0.0° (coordinate calibrate, auto-rotazione disabilitata)")
    
    # Nessuna rotazione da applicare (coordinate già calibrate)
    results = []
    for name, nom_ang_deg, dist_mm in INSERT_POSITIONS:
        ang = math.radians(nom_ang_deg)  # Usa direttamente l'angolo calibrato
        d   = dist_mm / ps
        row = int(round(cy - d * math.sin(ang)))
        col = int(round(cx + d * math.cos(ang)))
        row = max(r_roi_px, min(arr.shape[0] - r_roi_px - 1, row))
        col = max(r_roi_px, min(arr.shape[1] - r_roi_px - 1, col))
        nom_hu = HU_NOMINAL[name][0] if name in HU_NOMINAL else 0.0
        results.append({"name": name, "row": row, "col": col,
                         "radius_px": r_roi_px, "nom_hu": nom_hu})
    return results


# ==============================================================================
# PASSO 2b: MISURA ROI DALLE POSIZIONI
# ==============================================================================

def _measure_rois(arr, positions, ps) -> list[dict]:
    """
    Misura media e std in una ROI circolare per ogni posizione fornita.
    Non fa nessuna ricerca automatica: usa direttamente le coordinate.
    Compatibile con _assign_materials (campo "name" già presente).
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
def _assign_materials(blobs, is_hu) -> list[InsertRoi]:
    """
    Converte i blob misurati in InsertRoi assegnando il materiale
    in base al valore HU misurato (nearest-match greedy).

    L'assegnazione per HU è la più robusta perché funziona indipendentemente
    dall'orientamento del phantom (rotazione, mirror, posizione paziente).
    """
    if not blobs:
        return []

    if not is_hu:
        # Scala non-HU: usa il nome posizionale senza verifica
        results = []
        for blob in blobs:
            name = blob.get("name", "Unknown")
            if name not in HU_NOMINAL:
                continue
            nom, lo, hi = HU_NOMINAL[name]
            results.append(InsertRoi(
                name=name,
                center_rc=blob["center_rc"],
                radius_px=blob["radius_px"],
                mean_val=round(blob["mean_val"], 1),
                std_val=round(blob["std_val"], 1),
                nominal_hu=nom,
                hu_min=lo,
                hu_max=hi,
                delta_hu=None,
                passed=None,
            ))
        return results

    # HU scale: assign materials by nearest-HU matching (greedy, most distinctive first)
    materials = sorted(HU_NOMINAL.keys(), key=lambda n: -abs(HU_NOMINAL[n][0]))
    used_blobs = set()
    assignments = []  # (blob_idx, material_name)

    for mat_name in materials:
        nom_hu = HU_NOMINAL[mat_name][0]
        best_idx = -1
        best_delta = float('inf')

        for i, blob in enumerate(blobs):
            if i in used_blobs:
                continue
            delta = abs(blob["mean_val"] - nom_hu)
            if delta < best_delta:
                best_delta = delta
                best_idx = i

        if best_idx >= 0:
            used_blobs.add(best_idx)
            assignments.append((best_idx, mat_name))

    # Build results
    results = []
    for blob_idx, name in sorted(assignments, key=lambda x: blobs[x[0]]["mean_val"]):
        blob = blobs[blob_idx]
        nom, lo, hi = HU_NOMINAL[name]
        delta = round(blob["mean_val"] - nom, 1)
        passed = lo <= blob["mean_val"] <= hi
        status = "PASS" if passed else "FAIL"
        print(
            f"      {name:12s}: mis={blob['mean_val']:7.1f}  "
            f"nom={nom:7.1f}  [{lo}:{hi}]  Δ={delta:+.1f}  [{status}]"
        )
        results.append(InsertRoi(
            name=name,
            center_rc=blob["center_rc"],
            radius_px=blob["radius_px"],
            mean_val=round(blob["mean_val"], 1),
            std_val=round(blob["std_val"], 1),
            nominal_hu=nom,
            hu_min=lo,
            hu_max=hi,
            delta_hu=delta,
            hu_tolerance=round((hi - lo) / 2.0, 1),
            passed=passed,
        ))

    return results


def _assign_materials_from_names(blobs, is_hu) -> list[InsertRoi]:
    """Build insert results using the material names attached to manual ROI positions."""
    results = []
    for blob in blobs:
        name = blob.get("name", "Unknown")
        if name not in HU_NOMINAL:
            continue
        nom, lo, hi = HU_NOMINAL[name]
        mean_val = float(blob["mean_val"])
        delta = round(mean_val - nom, 1) if is_hu else None
        passed = (lo <= mean_val <= hi) if is_hu else None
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
            hu_tolerance=HU_TOLERANCE_PER_MAT.get(name, HU_TOLERANCE),
            passed=passed,
        ))
    return results

# ==============================================================================
# PASSO 4: SPESSORE DI STRATO (RAMP 23°) — ROI RETTANGOLARE
# ==============================================================================

def _measure_slice_thickness(arr, center_rc, ps, nom_thickness) -> float:
    """
    Stima automatica dello spessore di strato cercando le rampe bead nel CTP682.

    Le rampe sono disposte simmetricamente a ~45° e ~135° (o 315° e 225°)
    rispetto al centro, a circa 28mm di distanza. Ogni rampa occupa una regione
    rettangolare verticale di circa 10mm×30mm.

    Metodo:
      1. Per ciascuna delle 4 posizioni candidate, estrae un profilo verticale
      2. Cerca picchi periodici (signature delle bead) con autocorrelazione
      3. Seleziona le due migliori rampe e misura con measure_thickness_from_bead_ramps
    """
    import math
    from scipy.ndimage import uniform_filter1d

    cy, cx = center_rc
    # Posizioni candidate delle rampe (angolo, distanza dal centro in mm)
    # Catphan 700: le rampe sono tipicamente a ~45° e ~315° (simmetriche)
    RAMP_CANDIDATES = [
        (45.0, 28.0),   # ore 1-2
        (135.0, 28.0),  # ore 10-11
        (225.0, 28.0),  # ore 7-8
        (315.0, 28.0),  # ore 4-5
    ]
    # Dimensioni ROI rettangolare per profilo (verticale)
    RECT_HALF_W_MM = 4.0   # ±4mm orizzontale
    RECT_HALF_H_MM = 18.0  # ±18mm verticale

    best_ramps = []  # [(score, rect), ...]

    for angle_deg, dist_mm in RAMP_CANDIDATES:
        # Centro della ROI
        a = math.radians(angle_deg)
        rc = int(round(cy - (dist_mm / ps) * math.sin(a)))
        cc = int(round(cx + (dist_mm / ps) * math.cos(a)))

        # Rettangolo
        hw = int(RECT_HALF_W_MM / ps)
        hh = int(RECT_HALF_H_MM / ps)
        r0 = max(0, rc - hh)
        r1 = min(arr.shape[0] - 1, rc + hh)
        c0 = max(0, cc - hw)
        c1 = min(arr.shape[1] - 1, cc + hw)

        if r1 - r0 < 10 or c1 - c0 < 3:
            continue

        # Profilo verticale (media orizzontale)
        patch = arr[r0:r1+1, c0:c1+1].astype(float)
        profile = patch.mean(axis=1)
        profile_sm = uniform_filter1d(profile, size=max(1, int(0.5 / ps)))

        # Score: quanti picchi periodici ci sono? (signature delle bead)
        bg = float(np.percentile(profile_sm, 15))
        net = np.clip(profile_sm - bg, 0, None)
        peak_max = float(net.max())

        if peak_max < 10.0:
            continue

        # Conta i picchi sopra il 20% del massimo
        from scipy.signal import find_peaks
        peaks, _ = find_peaks(net, height=peak_max * 0.2, distance=max(2, int(1.0 / ps)))
        n_peaks = len(peaks)

        if n_peaks >= 3:
            # Score = numero di picchi × ampiezza media (più picchi = più probabile rampa)
            score = n_peaks * float(net[peaks].mean())
            rect = [(r0, c0), (r1, c1)]
            best_ramps.append((score, rect, n_peaks))

    if len(best_ramps) < 1:
        print("    [THICK auto] Nessuna rampa bead trovata automaticamente")
        return 0.0

    # Ordina per score e prendi le 2 migliori
    best_ramps.sort(key=lambda x: x[0], reverse=True)

    if len(best_ramps) >= 2:
        rect1 = best_ramps[0][1]
        rect2 = best_ramps[1][1]
        print(f"    [THICK auto] 2 rampe trovate: "
              f"{best_ramps[0][2]} picchi (score={best_ramps[0][0]:.0f}), "
              f"{best_ramps[1][2]} picchi (score={best_ramps[1][0]:.0f})")
    else:
        # Una sola rampa: duplica
        rect1 = best_ramps[0][1]
        rect2 = best_ramps[0][1]
        print(f"    [THICK auto] 1 sola rampa trovata: {best_ramps[0][2]} picchi")

    # Usa il metodo bead ramp standard con spacing default
    # Catphan 700: spacing 1.0mm per rampa grossa, 0.25mm per rampa fine
    sp1 = 1.0
    sp2 = 0.25 if len(best_ramps) >= 2 else 1.0

    try:
        bd = measure_thickness_from_bead_ramps(arr, rect1, rect2, ps, sp1, nom_thickness, spacing_z_r2=sp2)
        th = bd.get("mean_thickness", 0.0)
        if th > 0:
            print(f"    [THICK auto] Spessore misurato: {th:.2f}mm (nominale={nom_thickness}mm)")
            return th
    except Exception as e:
        print(f"    [THICK auto] Errore measure_thickness_from_bead_ramps: {e}")

    return 0.0


def measure_thickness_from_rect(arr: np.ndarray,
                                 rect_corners: list,
                                 ps: float,
                                 nom_thickness: float) -> float:
    """
    Calcola lo spessore di strato dalla ROI rettangolare disegnata dall'utente
    sulla rampa 23° del CTP682.

    Metodo (manuale Catphan 700, pag. 15):
      1. Estrae la patch rettangolare definita dai 2 angoli cliccati.
      2. Media le righe (profilo sull'asse Z del phantom ≈ asse verticale nell'immagine).
      3. Misura FWHM netto:
           - CT_peak = max del profilo
           - CT_bg   = media dei valori al di fuori della semiampiezza
           - net_peak = CT_peak - CT_bg
           - half_max = CT_bg + net_peak / 2
      4. Z = FWHM_mm × 0.42

    rect_corners : [(r0,c0), (r1,c1)] — due angoli opposti del rettangolo
    Ritorna lo spessore stimato [mm] oppure 0.0 se il profilo è piatto.
    """
    from scipy.ndimage import uniform_filter1d

    (r0, c0), (r1, c1) = rect_corners
    r_min, r_max = int(min(r0, r1)), int(max(r0, r1))
    c_min, c_max = int(min(c0, c1)), int(max(c0, c1))

    # Clamp ai bordi immagine
    r_min = max(0, r_min);  r_max = min(arr.shape[0] - 1, r_max)
    c_min = max(0, c_min);  c_max = min(arr.shape[1] - 1, c_max)

    patch = arr[r_min:r_max + 1, c_min:c_max + 1].astype(float)
    if patch.size < 4:
        print("    [THICK rect] Patch troppo piccola")
        return 0.0

    # Profilo: media delle colonne → varia lungo l'asse Z (righe)
    prof = patch.mean(axis=1)
    prof = uniform_filter1d(prof, size=max(2, int(0.5 / ps)))

    ct_peak = float(prof.max())
    ct_bg   = float(np.percentile(prof, 20))
    net_peak = ct_peak - ct_bg

    if net_peak < 10.0:
        return 0.0

    half_max = ct_bg + net_peak / 2.0
    above    = np.where(prof >= half_max)[0]

    if len(above) < 2:
        return 0.0

    fwhm_px   = above[-1] - above[0]
    fwhm_mm   = fwhm_px * ps
    thickness = round(fwhm_mm * RAMP_THICKNESS_FACTOR, 2)
    return thickness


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
                    ps: float, roi_radius_mm: float = 4.0,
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
        r0 = max(0, pr - half_px); r1 = min(arr.shape[0], pr + half_px)
        c0 = max(0, pc - half_px); c1 = min(arr.shape[1], pc + half_px)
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
_PSF_PIN_COLORS = {
    "bead_0.28": "#e879f9",
    "wire_0.05": "#fb923c",
    "bead_0.18": "#38bdf8",
}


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

    roi_radius_mm = 5.0
    half_px       = max(6, int(roi_radius_mm / ps))
    n_pins        = len(psf_pins)

    _TYPE_COLORS = {
        "wire_0.05": "#fb923c",
        "bead_0.18": "#38bdf8",
        "bead_0.28": "#e879f9",
    }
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
        color = _TYPE_COLORS.get(ptype, "#e879f9")
        label = _TYPE_LABELS.get(ptype, ptype)

        pr, pc = int(round(rc[0])), int(round(rc[1]))
        r0, r1 = max(0, pr - half_px), min(arr.shape[0], pr + half_px)
        c0, c1 = max(0, pc - half_px), min(arr.shape[1], pc + half_px)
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
            c      = _TYPE_COLORS.get(ptype, "#94a3b8")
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
                   psf_pins=None) -> "Ctp682Results":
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
    res = Ctp682Results(is_hu=sl.is_hu, pixel_spacing_mm=ps)

    # ── 1. Centro phantom ─────────────────────────────────────────────────────
    print("\n  [1] Centro phantom")
    center = find_phantom_center(arr, ps)
    res.phantom_center_rc = center

    # ── 2. Misura ROI ─────────────────────────────────────────────────────────
    print("\n  [2] Misura ROI inserti")
    manual_positions = positions is not None
    if manual_positions:
        print(f"    Posizioni corrette dall'utente ({len(positions)} inserti)")
    else:
        print("    Tentativo segmentazione automatica...")
        positions = _segment_inserts(arr, center, ps)
        if len(positions) >= 8:
            print(f"    Segmentazione automatica OK ({len(positions)} inserti)")
        else:
            print(f"    Segmentazione insufficiente ({len(positions)}) "
                  f"→ fallback posizioni nominali")
            positions = get_roi_positions(arr, center, ps)
            print(f"    Posizioni nominali ({len(positions)} inserti)")
    blobs = _measure_rois(arr, positions, ps)
    res.n_found = len(blobs)

    # ── 3. Assegnazione materiali ─────────────────────────────────────────────
    print("\n  [3] Assegnazione materiali")
    if manual_positions:
        res.inserts = _assign_materials_from_names(blobs, sl.is_hu)
    else:
        res.inserts = _assign_materials(blobs, sl.is_hu)
    res.n_assigned = len(res.inserts)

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

    # Metodo bead ramp (prioritario se indicato dall'utente)
    _bead_th  = 0.0
    _wire_th  = 0.0

    if bead_ramps and bead_ramps.get("rect1") and bead_ramps.get("rect2"):
        try:
            # Il dict contiene spacing separati per le due rampe
            sp1 = bead_ramps.get("spacing_r1_mm") or bead_ramps.get("spacing_z_mm", 1.0)
            sp2 = bead_ramps.get("spacing_r2_mm") or bead_ramps.get("spacing_z_mm", 1.0)
            _thr = bead_ramps.get("threshold", 0.5)
            bd = measure_thickness_from_bead_ramps(
                arr, bead_ramps["rect1"], bead_ramps["rect2"],
                ps, sp1, sl.slice_thickness_mm,
                spacing_z_r2=sp2, threshold=_thr)
            res.bead_ramp_data    = bd
            res.bead_thickness_r1 = bd.get("ramp1_thickness", 0.0)
            res.bead_thickness_r2 = bd.get("ramp2_thickness", 0.0)
            res.bead_n_peaks_r1   = bd.get("ramp1_n_peaks", 0)
            res.bead_n_peaks_r2   = bd.get("ramp2_n_peaks", 0)
            _bead_th = bd.get("mean_thickness", 0.0)
        except Exception as e:
            print(f"    [WARN] Spessore bead ramp: {e}")

    if ramp_rect and len(ramp_rect) == 2:
        try:
            _wire_th = measure_thickness_from_rect(arr, ramp_rect, ps, sl.slice_thickness_mm)
        except Exception as e:
            print(f"    [WARN] Spessore wire rect: {e}")

    # Scelta del valore finale: preferisce bead ramp se plausibile,
    # altrimenti usa wire rect. "Plausibile" = entro 50% dal nominale.
    nom = sl.slice_thickness_mm
    def _plausible(v): return v > 0 and abs(v - nom) <= nom * 0.6

    if _bead_th > 0 and _plausible(_bead_th):
        th = _bead_th
        method = "bead ramp"
    elif _wire_th > 0 and _plausible(_wire_th):
        th = _wire_th
        method = "wire rect"
    elif _wire_th > 0:
        th = _wire_th
        method = "wire rect (fuori range)"
    elif _bead_th > 0:
        th = _bead_th
        method = "bead ramp (fuori range)"
    else:
        # Fallback automatico
        th = 0.0
        method = "auto"
        try:
            th = _measure_slice_thickness(arr, center, ps, nom)
            method = "auto"
        except Exception as e:
            print(f"    [WARN] Spessore auto: {e}")

    if th == 0.0 and method == "auto":
        print("    Nessuna ramp indicata — spessore non misurabile")

    res.meas_thickness_mm = th
    res.thickness_passed  = (
        th > 0 and abs(th - nom) <= _thickness_tolerance(nom))
    print(f"    Spessore ({method}): {th:.2f}mm  "
          f"nom={nom}mm  tol=±{_thickness_tolerance(nom)}mm  "
          f"[{'PASS' if res.thickness_passed else 'FAIL'}]"
          + (f"  [bead={_bead_th:.2f}mm  wire={_wire_th:.2f}mm]"
             if _bead_th > 0 and _wire_th > 0 else ""))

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
            print(f"    MTF50={mtf50} lp/mm  MTF10={mtf10} lp/mm  MTF2={mtf02} lp/mm")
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
        print(f"    PSF MTF50        : {res.psf_mtf_50} lp/mm")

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

    # Pin PSF — cerchi colorati per tipo
    _PSF_COLORS = {
        "bead_0.28": "#e879f9",
        "wire_0.05": "#fb923c",
        "bead_0.18": "#38bdf8",
    }
    _PSF_LABELS = {
        "bead_0.28": "Bead 0.28",
        "wire_0.05": "Wire 0.05",
        "bead_0.18": "Bead 0.18",
    }
    if has_psf:
        r_psf_px = max(6, int(4.0 / ps))
        for i, pin in enumerate(psf_pins):
            rc    = pin.get("rc") or pin.get("center_rc") or (0, 0)
            ptype = pin.get("type", "bead_0.28")
            color = _PSF_COLORS.get(ptype, "#e879f9")
            label = _PSF_LABELS.get(ptype, ptype)
            pr, pc = int(round(rc[0])), int(round(rc[1]))
            ax.add_patch(plt.Circle(
                (pc, pr), r_psf_px,
                color=color, fill=False, linewidth=2))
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

        # Linea ideale y=x e fascia di tolleranza
        lo2 = min(nom + meas) - 80
        hi2 = max(nom + meas) + 80
        ax2.plot([lo2, hi2], [lo2, hi2], "k--", lw=1, label="Ideale y=x")
        ax2.fill_between(
            [lo2, hi2],
            [lo2 - HU_TOLERANCE, hi2 - HU_TOLERANCE],
            [lo2 + HU_TOLERANCE, hi2 + HU_TOLERANCE],
            alpha=0.12, color="green", label=f"±{HU_TOLERANCE} HU"
        )
        # Range manuale per ogni materiale (barre verticali sottili)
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
    

