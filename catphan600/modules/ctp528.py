"""
ctp528 (core, no-GUI)
--------------------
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
from matplotlib.patches import Polygon as MplPolygon
from matplotlib.gridspec import GridSpec
from scipy.signal import savgol_filter
from scipy.ndimage import rotate as nd_rotate, maximum_filter
from dataclasses import dataclass, field


# ==============================================================================
# RILEVAMENTO PICCHI  (portato da _findpeaks.py, adattato Python 3)
# Usato al posto di scipy.signal.find_peaks per profili 1D rumorosi:
# gestisce correttamente plateau piatti e picchi multipli adiacenti.
# ==============================================================================

def _peak_local_max_1d(profile: np.ndarray, min_distance: int = 1,
                       threshold_rel: float = 0.1) -> np.ndarray:
    """
    Trova i massimi locali in un profilo 1D.
    Basato sull'algoritmo di peak_local_max di scikit-image (_findpeaks.py).

    Parametri
    ---------
    profile       : array 1D
    min_distance  : separazione minima tra picchi (pixel)
    threshold_rel : soglia minima come frazione del massimo

    Ritorna
    -------
    indices : array di indici dei picchi trovati
    """
    if profile.size < 3:
        return np.array([], dtype=int)

    size     = 2 * min_distance + 1
    prof_max = maximum_filter(profile, size=size, mode="constant", cval=0)
    mask     = (profile == prof_max)

    # Escludi bordi
    mask[:min_distance]  = False
    mask[-min_distance:] = False

    threshold = float(profile.max()) * threshold_rel
    indices   = np.where(mask & (profile > threshold))[0]
    return indices


# ==============================================================================
# FREQUENZE NOMINALI  (manuale Catphan 600 CTP528, gauge 1-21)
# gauge_id -> (freq_lp_cm, gap_mm)
# gap_mm = larghezza di una coppia barra+spazio in mm
# (da manuale: "Gap Size" in cm × 10 — es. 0.500 cm = 5.000 mm)
#
# Il CTP528 del Catphan 600 ha 21 gauge (1-21 lp/cm).
# Nota: gauge >15 lp/cm sono oltre la risoluzione tipica TC clinica
# ma sono presenti fisicamente nel modulo e possono essere selezionati.
# ==============================================================================

GAUGE_TABLE = {
     1: ( 1.0, 5.000),  2: ( 2.0, 2.500),  3: ( 3.0, 1.670),
     4: ( 4.0, 1.250),  5: ( 5.0, 1.000),  6: ( 6.0, 0.830),
     7: ( 7.0, 0.710),  8: ( 8.0, 0.630),  9: ( 9.0, 0.560),
    10: (10.0, 0.500), 11: (11.0, 0.450), 12: (12.0, 0.420),
    13: (13.0, 0.380), 14: (14.0, 0.360), 15: (15.0, 0.330),
    16: (16.0, 0.310), 17: (17.0, 0.290), 18: (18.0, 0.280),
    19: (19.0, 0.260), 20: (20.0, 0.250), 21: (21.0, 0.240),
}

# Lista ordinata di (freq_lp_cm, gap_mm) per il menu a tendina
FREQ_OPTIONS = [(v[0], v[1]) for v in GAUGE_TABLE.values()]


# ==============================================================================
# STRUTTURE DATI
# ==============================================================================

@dataclass
class GaugeRoi:
    """Una ROI su un singolo gauge, con frequenza assegnata manualmente."""
    roi_id      : int
    # bbox asse-allineata (pixel immagine)
    x0: int; y0: int; x1: int; y1: int
    angle_deg   : float = 0.0     # rotazione (gradi, antiorario +)
    freq_lp_cm  : float = 0.0     # frequenza nominale assegnata dall'utente
    gap_mm      : float = 0.0     # spaziatura corrispondente
    # risultati misura — formula 2×SD/Mean (come Catphan QC software)
    modulation  : float = 0.0
    mean_hu     : float = 0.0     # media HU dentro la ROI
    std_hu      : float = 0.0     # SD HU dentro la ROI
    # profilo 1D (per visualizzazione pannello centrale)
    n_peaks     : int   = 0
    n_valleys   : int   = 0
    profile     : np.ndarray = field(default_factory=lambda: np.array([]))
    peaks_px    : np.ndarray = field(default_factory=lambda: np.array([]))
    valleys_px  : np.ndarray = field(default_factory=lambda: np.array([]))


@dataclass
class Ctp528Results:
    gauges            : list  = field(default_factory=list)   # lista GaugeRoi
    best_freq_lp_cm   : float = 0.0
    max_visible_lp_cm : float = 0.0    # massimo n. di mire visibili dichiarato dall'utente
    recon_filter      : str   = ""     # filtro di ricostruzione (da DICOM)
    mtf_freq          : np.ndarray = field(default_factory=lambda: np.array([]))
    mtf_values        : np.ndarray = field(default_factory=lambda: np.array([]))
    mtf_freq_contrast : np.ndarray = field(default_factory=lambda: np.array([]))
    mtf_values_contrast: np.ndarray = field(default_factory=lambda: np.array([]))
    mtf_50            : float = 0.0
    mtf_10            : float = 0.0
    mtf_50_contrast   : float = 0.0
    mtf_10_contrast   : float = 0.0
    passed            : bool  = False
    phantom_center_rc : tuple = (0, 0)
    flip_horizontal   : bool  = False   # rilevato da CTP682 e propagato qui
    report_wl         : float = 0.0
    report_ww         : float = 0.0


# ==============================================================================
# GEOMETRIA ROI RUOTATA
# ==============================================================================

def _roi_corners(g: GaugeRoi) -> np.ndarray:
    """4 angoli della ROI ruotata, array (4,2) in (x,y) pixel."""
    cx  = (g.x0 + g.x1) / 2.0
    cy  = (g.y0 + g.y1) / 2.0
    hw  = (g.x1 - g.x0) / 2.0
    hh  = (g.y1 - g.y0) / 2.0
    a   = math.radians(g.angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    rot = np.array([[ca, -sa], [sa, ca]])
    loc = np.array([[-hw, -hh], [hw, -hh], [hw, hh], [-hw, hh]], dtype=float)
    return loc @ rot.T + np.array([cx, cy])


# ==============================================================================
# ESTRAZIONE PATCH E MISURA
# ==============================================================================

def _extract_patch(arr: np.ndarray, g: GaugeRoi) -> np.ndarray:
    """
    Estrae la patch campionando direttamente il rettangolo orientato.

    Invece di ruotare l'intera immagine (che include sfondo fuori dalla ROI),
    si costruisce una griglia di coordinate nel sistema di riferimento del
    rettangolo e si campiona arr con interpolazione bilineare (map_coordinates).

    Sistema di riferimento della patch:
      - asse u: lungo il lato LUNGO del rettangolo  (colonne patch)
      - asse v: lungo il lato CORTO                 (righe patch)

    La patch risultante ha sempre w >= h (lato lungo = asse x),
    quindi il profilo perpendicolare alle barre è sempre mean(patch, axis=0).

    Convenzione angolo: angle_deg è l'angolo che il lato LUNGO forma
    con l'asse x dell'immagine, misurato in senso antiorario.
    """
    from scipy.ndimage import map_coordinates

    # Dimensioni bbox originale
    bw = g.x1 - g.x0   # larghezza bbox
    bh = g.y1 - g.y0   # altezza bbox
    if bw < 1 or bh < 1:
        return np.zeros((1, 1), dtype=np.float32)

    # Il lato lungo e corto della patch (indipendentemente da angle_deg)
    long_side  = max(bw, bh)
    short_side = min(bw, bh)

    # Numero di pixel di output
    n_long  = int(long_side)
    n_short = int(short_side)
    if n_long < 2 or n_short < 1:
        return np.zeros((1, max(2, n_long)), dtype=np.float32)

    # Centro della bbox in coordinate immagine
    cx = (g.x0 + g.x1) / 2.0
    cy = (g.y0 + g.y1) / 2.0

    # Versori degli assi del rettangolo orientato
    # angle_deg: angolo del lato lungo rispetto all'asse x (antiorario)
    a  = math.radians(g.angle_deg)
    # asse u = lungo il lato lungo
    ux = math.cos(a);  uy = math.sin(a)
    # asse v = lungo il lato corto (perpendicolare)
    vx = -math.sin(a); vy = math.cos(a)

    # Griglia di campionamento nel sistema (u, v)
    # u varia da -long_side/2 a +long_side/2  (n_long punti)
    # v varia da -short_side/2 a +short_side/2 (n_short punti)
    us = np.linspace(-long_side / 2.0,  long_side / 2.0,  n_long)
    vs = np.linspace(-short_side / 2.0, short_side / 2.0, n_short)
    ug, vg = np.meshgrid(us, vs)   # shape (n_short, n_long)

    # Coordinate immagine (row=y, col=x) per ogni punto della griglia
    x_img = cx + ug * ux + vg * vx   # colonna immagine
    y_img = cy + ug * uy + vg * vy   # riga immagine

    H, W = arr.shape
    # Clip per evitare accesso fuori dai bordi
    x_img = np.clip(x_img, 0, W - 1)
    y_img = np.clip(y_img, 0, H - 1)

    # Campionamento bilineare: map_coordinates vuole (row, col)
    patch = map_coordinates(arr.astype(np.float64),
                            [y_img.ravel(), x_img.ravel()],
                            order=1, mode="nearest")
    patch = patch.reshape(n_short, n_long).astype(np.float32)

    # Garantisce w >= h (lato lungo = asse x = colonne)
    if patch.shape[0] > patch.shape[1]:
        patch = patch.T

    return patch


# ==============================================================================
# MISURA GAUGE CTP528 — metodo barre/spazi individuali
# ==============================================================================
#
# Riferimenti:
#   - AAPM TG-233 (2019): §4.2 High-Contrast Resolution
#   - Catphan 600 Service Manual §6: CTP528 module
#   - ICRU Report 54 (1996): Medical Imaging — The Assessment of Image Quality
#
# Metodo:
#   1. Estrai patch orientata (lato lungo = asse x, garantito da _extract_patch)
#   2. Profilo 1D = media per colonna (axis=0) = profilo perpendicolare alle barre
#   3. Soglia Otsu sul profilo per separare barre (alta HU) da spazi (bassa HU)
#   4. Identifica i segmenti contigui di barre e di spazi
#   5. Per ogni segmento: media HU e SD
#   6. Michelson M = (mean_bars − mean_gaps) / (mean_bars + mean_gaps)
#   7. CNR = (mean_bars − mean_gaps) / sqrt((SD_bars²+SD_gaps²)/2)
#   8. Contrasto relativo C = (mean_bars − mean_gaps) / mean_gaps  [%]
# ==============================================================================

def _otsu_threshold_1d(profile: np.ndarray) -> float:
    """
    Soglia Otsu su profilo 1D.
    Minimizza la varianza intra-classe tra i due gruppi (barre/spazi).
    """
    p = np.sort(profile)
    n = len(p)
    if n < 4:
        return float(np.median(p))
    best_t, best_v = p[n // 2], -1.0
    for ki in range(1, n - 1):
        c1, c2 = p[:ki], p[ki:]
        if len(c1) == 0 or len(c2) == 0:
            continue
        m1, m2 = c1.mean(), c2.mean()
        w1, w2 = ki / n, (n - ki) / n
        v = w1 * w2 * (m1 - m2) ** 2
        if v > best_v:
            best_v = v; best_t = float(p[ki])
    return best_t


def _find_segments(mask: np.ndarray, min_len: int = 1) -> list:
    """
    Trova i run contigui di True in un array booleano.
    Ritorna lista di (start, end) indici inclusi, per run di lunghezza >= min_len.
    """
    segs = []
    in_run = False
    for i, v in enumerate(mask):
        if v and not in_run:
            s = i; in_run = True
        elif not v and in_run:
            if i - 1 - s + 1 >= min_len:
                segs.append((s, i - 1))
            in_run = False
    if in_run and len(mask) - 1 - s + 1 >= min_len:
        segs.append((s, len(mask) - 1))
    return segs


def _measure_gauge_roi(arr: np.ndarray, g: "GaugeRoi", ps_mm: float) -> dict:
    """
    Misura completa di un gauge CTP528 tramite analisi barre/spazi.

    Estrae la patch, calcola il profilo 1D, separa barre e spazi con Otsu,
    misura media±SD per ogni segmento e calcola tutti gli indici di qualità.

    Ritorna un dict con:
      mean_bars   : media HU sulle barre
      std_bars    : SD HU sulle barre
      mean_gaps   : media HU sugli spazi
      std_gaps    : SD HU sugli spazi
      n_bars      : numero di barre trovate
      n_gaps      : numero di spazi trovati
      modulation  : Michelson (mean_bars - mean_gaps)/(mean_bars + mean_gaps)
      cnr         : (mean_bars - mean_gaps)/sqrt((SD_bars²+SD_gaps²)/2)
      contrast_rel: (mean_bars - mean_gaps)/|mean_gaps|  × 100  [%]
      mod_2sd     : 2×SD_patch / |Mean_patch|  (metodo Catphan QC software)
      profile     : profilo 1D smoothed (per display)
      profile_raw : profilo 1D grezzo
      threshold   : soglia Otsu usata
      bar_segs    : lista (start,end) dei segmenti barra nel profilo
      gap_segs    : lista (start,end) dei segmenti spazio nel profilo
      peaks_px    : centri delle barre (per compatibilità display)
      valleys_px  : centri degli spazi (per compatibilità display)
    """
    from scipy.signal import savgol_filter as _sg

    patch = _extract_patch(arr, g)
    if patch.size < 8:
        return _gauge_empty()

    h, w = patch.shape    # w >= h garantito da _extract_patch

    # ---- Profilo 1D ---------------------------------------------------
    profile_raw = np.mean(patch, axis=0).astype(np.float64)
    n = len(profile_raw)
    if n < 4:
        return _gauge_empty()

    # Smoothing leggero: finestra = max(3, gap_px×0.25), ≤ 7 pixel
    # Solo per stabilizzare la soglia Otsu, non per smorzare la modulazione
    gap_px = max(2.0, g.gap_mm / ps_mm) if g.gap_mm > 0 else max(2.0, w / 6.0)
    win = max(3, min(7, int(gap_px * 0.25)))
    if win % 2 == 0:
        win += 1
    try:
        profile_sm = _sg(profile_raw, win, 2)
    except Exception:
        profile_sm = profile_raw.copy()

    # ---- Soglia Otsu --------------------------------------------------
    thresh = _otsu_threshold_1d(profile_sm)

    bar_mask = profile_sm >= thresh    # barre = alta HU
    gap_mask = ~bar_mask               # spazi  = bassa HU

    # Lunghezza minima segmento: 20% del periodo atteso (almeno 1 pixel)
    min_seg = max(1, int(gap_px * 0.20))

    bar_segs = _find_segments(bar_mask, min_len=min_seg)
    gap_segs = _find_segments(gap_mask, min_len=min_seg)

    # ---- Misure per segmento -----------------------------------------
    def _seg_stats(segs, prof):
        """Media e SD pooled sui segmenti."""
        if not segs:
            return None, None, []
        vals_all = []
        per_seg  = []
        for s, e in segs:
            v = prof[s:e+1]
            vals_all.extend(v.tolist())
            per_seg.append((float(v.mean()), float(v.std()), len(v)))
        arr_all = np.array(vals_all)
        return float(arr_all.mean()), float(arr_all.std()), per_seg

    mean_bars, std_bars, bar_stats = _seg_stats(bar_segs, profile_raw)
    mean_gaps, std_gaps, gap_stats = _seg_stats(gap_segs, profile_raw)

    # Fallback se nessun segmento trovato
    mean_all = float(np.mean(profile_raw))
    std_all  = float(np.std(profile_raw))
    if mean_bars is None: mean_bars = mean_all + std_all
    if std_bars  is None: std_bars  = std_all
    if mean_gaps is None: mean_gaps = mean_all - std_all
    if std_gaps  is None: std_gaps  = std_all

    # ---- Indici di qualità -------------------------------------------
    den_mich = abs(mean_bars + mean_gaps)
    mod_mich = (mean_bars - mean_gaps) / den_mich if den_mich > 1e-6 else 0.0
    mod_mich = float(np.clip(mod_mich, 0.0, 1.0))

    noise_pool = math.sqrt((std_bars**2 + std_gaps**2) / 2.0) if (std_bars + std_gaps) > 0 else 1.0
    cnr = (mean_bars - mean_gaps) / noise_pool if noise_pool > 1e-6 else 0.0

    contrast_rel = (mean_bars - mean_gaps) / abs(mean_gaps) * 100.0 if abs(mean_gaps) > 1e-3 else 0.0

    mod_2sd = 2.0 * std_all / abs(mean_all) if abs(mean_all) > 1e-3 else 0.0

    # Centri dei segmenti per il display (compatibilità)
    peaks_px   = np.array([(s+e)//2 for s,e in bar_segs], dtype=int)
    valleys_px = np.array([(s+e)//2 for s,e in gap_segs], dtype=int)

    return dict(
        mean_bars    = round(mean_bars,   1),
        std_bars     = round(std_bars,    1),
        mean_gaps    = round(mean_gaps,   1),
        std_gaps     = round(std_gaps,    1),
        n_bars       = len(bar_segs),
        n_gaps       = len(gap_segs),
        modulation   = round(mod_mich,    4),
        cnr          = round(cnr,         3),
        contrast_rel = round(contrast_rel, 1),
        mod_2sd      = round(mod_2sd,     4),
        mean_hu      = round(mean_all,    1),
        std_hu       = round(std_all,     1),
        profile      = profile_sm,
        profile_raw  = profile_raw,
        threshold    = round(thresh,      1),
        bar_segs     = bar_segs,
        gap_segs     = gap_segs,
        peaks_px     = peaks_px,
        valleys_px   = valleys_px,
        bar_stats    = bar_stats,
        gap_stats    = gap_stats,
    )


def _gauge_empty() -> dict:
    """Dict misura vuoto per compatibilità."""
    return dict(
        mean_bars=0.0, std_bars=0.0, mean_gaps=0.0, std_gaps=0.0,
        n_bars=0, n_gaps=0, modulation=0.0, cnr=0.0, contrast_rel=0.0,
        mod_2sd=0.0, mean_hu=0.0, std_hu=0.0,
        profile=np.array([]), profile_raw=np.array([]),
        threshold=0.0, bar_segs=[], gap_segs=[],
        peaks_px=np.array([], dtype=int), valleys_px=np.array([], dtype=int),
        bar_stats=[], gap_stats=[],
    )


def _apply_measure_to_gauge(g: "GaugeRoi", m: dict) -> "GaugeRoi":
    """Copia i risultati di misura nei campi di GaugeRoi."""
    g.mean_hu     = m["mean_hu"]
    g.std_hu      = m["std_hu"]
    g.modulation  = m["modulation"]   # Michelson — usato per MTF
    g.profile     = m["profile"]
    g.peaks_px    = m["peaks_px"]
    g.valleys_px  = m["valleys_px"]
    g.n_peaks     = m["n_bars"]
    g.n_valleys   = m["n_gaps"]
    # Attributi extra (non nel dataclass — aggiunti dinamicamente)
    g._mean_bars    = m["mean_bars"]
    g._std_bars     = m["std_bars"]
    g._mean_gaps    = m["mean_gaps"]
    g._std_gaps     = m["std_gaps"]
    g._n_bars       = m["n_bars"]
    g._n_gaps       = m["n_gaps"]
    g._cnr          = m["cnr"]
    g._contrast_rel = m["contrast_rel"]
    g._mod_2sd      = m["mod_2sd"]
    g._threshold    = m["threshold"]
    g._bar_segs     = m["bar_segs"]
    g._gap_segs     = m["gap_segs"]
    g._bar_stats    = m["bar_stats"]
    g._gap_stats    = m["gap_stats"]
    g._profile_raw  = m["profile_raw"]
    return g


def _full_measure_roi(arr: np.ndarray, g: "GaugeRoi", ps_mm: float,
                      erode: bool = False) -> "GaugeRoi":
    """API pubblica: misura e aggiorna g in-place. erode ignorato."""
    m = _measure_gauge_roi(arr, g, ps_mm)
    return _apply_measure_to_gauge(g, m)


# Alias di compatibilità (usati da codice vecchio)
def _measure_roi(arr, g, ps_mm):
    return _full_measure_roi(arr, g, ps_mm)

def _erode_to_bars(patch, gap_px):
    return patch

def _measure_patch(patch, gap_mm, ps_mm):
    return _gauge_empty()


# ==============================================================================
# COSTRUZIONE CURVA MTF — due metodi
# ==============================================================================

def _build_mtf(gauges) -> tuple:
    """
    MTF da Michelson normalizzato al primo gauge (freq più bassa).
    Compatibilità con il resto del sistema.
    """
    pts = sorted(
        [(g.freq_lp_cm, g.modulation)
         for g in gauges if g.freq_lp_cm > 0 and g.modulation > 0],
        key=lambda p: p[0])
    if not pts:
        return np.array([]), np.array([])
    freqs = np.array([p[0] for p in pts])
    mtf   = np.array([p[1] for p in pts])
    m_max = float(mtf.max())
    return freqs, (np.clip(mtf / m_max, 0.0, 1.0) if m_max > 1e-6 else mtf)


def _build_mtf_contrast(gauges) -> tuple:
    """
    MTF da contrasto relativo normalizzato al primo gauge.
    C(f) = (mean_bars - mean_gaps) / |mean_gaps|
    MTF_C(f) = C(f) / C(f_0)
    """
    pts = sorted(
        [(g.freq_lp_cm, getattr(g, "_contrast_rel", 0.0))
         for g in gauges if g.freq_lp_cm > 0 and getattr(g, "_contrast_rel", 0.0) > 0],
        key=lambda p: p[0])
    if not pts:
        return np.array([]), np.array([])
    freqs = np.array([p[0] for p in pts])
    ctrs  = np.array([p[1] for p in pts])
    c_max = float(ctrs.max())
    return freqs, (np.clip(ctrs / c_max, 0.0, 1.0) if c_max > 1e-6 else ctrs)


def _find_mtf_at(values, freqs, target) -> float:
    for i in range(len(values) - 1):
        if values[i] >= target >= values[i + 1]:
            t = (target - values[i]) / (values[i + 1] - values[i] + 1e-9)
            return freqs[i] + t * (freqs[i + 1] - freqs[i])
    return 0.0


# ==============================================================================
# VIEWER STANDALONE (non usato nel notebook, mantenuto per compatibilità)
# ==============================================================================



def analyze_ctp528(sl) -> Ctp528Results:
    print("\n[CTP528] Ricerca centro phantom...")
    from shared.phantom_geometry import find_phantom_center
    arr = sl.pixel_array.astype(np.float32)
    res = Ctp528Results()
    cy, cx = find_phantom_center(arr, sl.pixel_spacing_mm)
    res.phantom_center_rc = (cy, cx)
    res.report_wl = float(np.mean(arr))
    res.report_ww = max(400.0, float(np.std(arr) * 8))
    # Legge filtro di ricostruzione dal DICOM (tag 0018,1210 o convolution kernel)
    recon = getattr(sl, "convolution_kernel", "") or getattr(sl, "reconstruction_filter", "") or ""
    res.recon_filter = str(recon).strip()
    print("  Centro: (" + str(cy) + ", " + str(cx) + ")")
    if res.recon_filter:
        print("  Filtro ricostruzione: " + res.recon_filter)
    return res


# ==============================================================================
# ==============================================================================
# LAYOUT ANGOLARE CTP528  (Catphan 600 manual, Fig. 6)
# ==============================================================================
# Posizioni angolari dei gauge 1-15.
# Convenzione: angolo in gradi, 0° = destra, senso ORARIO
# (asse y verso il basso, come coordinate immagine DICOM).
# Per ogni gauge_id: (angolo_sul_cerchio_gradi, angolo_barre_gradi)
#
_GAUGE_ANGULAR_LAYOUT = {
     1: (  5.0,   0.0),   # ~12 o'clock, barre orizzontali
     2: ( 10.0,   0.0),
     3: ( 38.0,  45.0),   # ~1 o'clock
     4: ( 55.0,  45.0),
     5: ( 82.0,  90.0),   # ~3 o'clock, barre verticali
     6: ( 88.0,  90.0),
     7: ( 95.0,  90.0),
     8: (130.0,  45.0),   # ~4-5 o'clock
     9: (138.0,  45.0),
    10: (147.0,  45.0),
    11: (157.0,  45.0),
    12: (172.0,   0.0),   # ~6 o'clock
    13: (178.0,   0.0),
    14: (183.0,   0.0),
    15: (188.0,   0.0),
}


def gauge_color(freq_lp_cm: float) -> str:
    """Colore ROI basato sulla frequenza (funzione di modulo, usabile ovunque)."""
    if freq_lp_cm <= 0:
        return T.FG_MUTED
    t      = min(1.0, (freq_lp_cm - 1.0) / 29.0)
    colors = [T.OVERLAY, T.OK, T.ACCENT, T.PLOT_LINE_2, T.FAIL]
    idx    = t * (len(colors) - 1)
    i      = int(idx); frac = idx - i
    if i >= len(colors) - 1:
        return colors[-1]
    c1  = [int(colors[i][j:j+2], 16) for j in (1, 3, 5)]
    c2  = [int(colors[i+1][j:j+2], 16) for j in (1, 3, 5)]
    rgb = [int(c1[k] + frac * (c2[k] - c1[k])) for k in range(3)]
    return "#{:02x}{:02x}{:02x}".format(*rgb)



# ==============================================================================
# MISURA MODULAZIONE  —  versione migliorata
# ==============================================================================

def save_dicom_roi_only(sl, res, output_dir, wl=None, ww=None):
    """
    Salva l'immagine DICOM CTP528 con le ROI gauge sovrapposte.
    Filename fisso: catphan600_ctp528_dicom.png
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Polygon as MplPolygon
    from catphan600.modules.ctp404 import PHANTOM_RADIUS_MM

    arr = sl.pixel_array.astype(float)
    ps  = sl.pixel_spacing_mm
    cy, cx = res.phantom_center_rc

    if wl is not None and ww is not None:
        lo_disp = float(wl - ww / 2)
        hi_disp = float(wl + ww / 2)
    elif res.report_wl != 0.0:
        lo_disp = float(res.report_wl - res.report_ww / 2)
        hi_disp = float(res.report_wl + res.report_ww / 2)
    else:
        lo_disp = float(np.percentile(arr, 2))
        hi_disp = float(np.percentile(arr, 98))

    fig, ax = plt.subplots(1, 1, figsize=(8, 8))
    fig.patch.set_facecolor(T.CARD)
    ax.set_facecolor(T.CARD)
    ax.imshow(arr, cmap="gray", vmin=lo_disp, vmax=hi_disp, origin="upper")
    ax.axis("off")

    ax.add_patch(plt.Circle(
        (cx, cy), PHANTOM_RADIUS_MM / ps,
        color="white", fill=False, linewidth=1, linestyle="--", alpha=0.4))
    ax.plot(cx, cy, "+w", ms=8, lw=1)

    def _gauge_color(g):
        """Colore dal giallo (basse freq) al rosso (alte freq)."""
        t = min(1.0, (g.freq_lp_cm - 1.0) / 29.0) if g.freq_lp_cm > 0 else 0
        colors = [T.OVERLAY, T.OK, T.ACCENT, T.PLOT_LINE_2, T.FAIL]
        idx = t * (len(colors) - 1); i = int(idx); frac = idx - i
        if i >= len(colors) - 1:
            return colors[-1]
        c1 = [int(colors[i][j:j+2], 16) for j in (1, 3, 5)]
        c2 = [int(colors[i+1][j:j+2], 16) for j in (1, 3, 5)]
        return "#{:02x}{:02x}{:02x}".format(
            *[int(c1[k] + frac * (c2[k] - c1[k])) for k in range(3)])

    for g in res.gauges:
        color   = _gauge_color(g)
        corners = _roi_corners(g)
        ax.add_patch(MplPolygon(
            corners, closed=True,
            edgecolor=color, facecolor="none", linewidth=1.8))
        ctr = corners.mean(axis=0)
        top = corners[:, 1].min()
        mod_str = f"{g.modulation:.3f}" if g.modulation > 0 else "—"
        ax.annotate(
            f"{g.freq_lp_cm} lp/cm\n{mod_str}",
            xy=(ctr[0], top),
            xytext=(ctr[0], top - 12),
            fontsize=5.5, color=color, fontweight="bold",
            ha="center", va="bottom",
            bbox=dict(fc="#00000099", ec=color, lw=0.5,
                      boxstyle="round,pad=0.2"),
            arrowprops=dict(arrowstyle="-", color=color, lw=0.5))

    title = (f"CTP528 — Alta Risoluzione  WL={int((lo_disp+hi_disp)/2)}"
             f"  WW={int(hi_disp-lo_disp)}\n"
             f"{sl.filename}  z={sl.slice_location:.1f}mm"
             f"  MTF50={res.mtf_50} lp/cm")
    ax.set_title(title, color="white", fontsize=8, pad=4)

    plt.tight_layout(pad=0.3)
    out = os.path.join(output_dir, "catphan600_ctp528_dicom.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"  [DICOM-only CTP528] Salvato: {out}")
    return out

def plot_ctp528(sl, res: Ctp528Results, output_dir: str) -> str:
    print("[REPORT] CTP528 MTF")
    arr = sl.pixel_array.astype(np.float32)
    ps  = sl.pixel_spacing_mm
    cy, cx = res.phantom_center_rc
    wl = res.report_wl if res.report_wl != 0.0 else float(np.mean(arr))
    ww = res.report_ww if res.report_ww != 0.0 else max(400.0, float(np.std(arr) * 8))

    fig = plt.figure(figsize=(15, 5))
    fig.subplots_adjust(left=0.04, right=0.97, top=0.85, bottom=0.12, wspace=0.38)
    ax_img = fig.add_subplot(1, 3, 1)
    ax_pro = fig.add_subplot(1, 3, 2)
    ax_mtf = fig.add_subplot(1, 3, 3)
    fig.suptitle(
        "Catphan 600 - CTP528  MTF  |  freq max: " +
        str(res.best_freq_lp_cm) + " lp/cm\n" +
        sl.filename + "  |  WL=" + str(int(wl)) + "  WW=" + str(int(ww)),
        fontsize=9)

    # ---- immagine con ROI ----------------------------------------------------
    ax_img.imshow(arr, cmap="gray", vmin=wl - ww/2, vmax=wl + ww/2,
                  origin="upper")
    ax_img.plot(cx, cy, "+y", ms=12, lw=2)
    ax_img.axis("off")
    ax_img.set_title("ROI gauge (WL=" + str(int(wl)) +
                     " WW=" + str(int(ww)) + ")", fontsize=8)

    def _gauge_color_report(g):
        t = min(1.0, (g.freq_lp_cm - 1.0) / 29.0) if g.freq_lp_cm > 0 else 0
        colors = [T.OVERLAY, T.OK, T.ACCENT, T.PLOT_LINE_2, T.FAIL]
        idx = t * (len(colors) - 1); i = int(idx); frac = idx - i
        if i >= len(colors) - 1: return colors[-1]
        c1 = [int(colors[i][j:j+2], 16) for j in (1, 3, 5)]
        c2 = [int(colors[i+1][j:j+2], 16) for j in (1, 3, 5)]
        return "#{:02x}{:02x}{:02x}".format(*[int(c1[k]+frac*(c2[k]-c1[k])) for k in range(3)])

    for g in res.gauges:
        color   = _gauge_color_report(g)
        corners = _roi_corners(g)
        ax_img.add_patch(MplPolygon(corners, closed=True,
                                    edgecolor=color, facecolor="none", lw=1.5))
        ctr = corners.mean(axis=0); top = corners[:, 1].min()
        ax_img.annotate(
            str(g.freq_lp_cm) + " lp/cm",
            xy=(ctr[0], top), xytext=(ctr[0], top - 14),
            fontsize=5.5, color=color, fontweight="bold",
            ha="center", va="bottom",
            bbox=dict(fc="#00000099", ec=color, lw=0.6, boxstyle="round,pad=0.2"),
            arrowprops=dict(arrowstyle="-", color=color, lw=0.6))

    # ---- pannello profili sovrapposti ----------------------------------------
    gauges_with_profile = [g for g in res.gauges if len(g.profile) > 0]
    gauges_with_mod     = [g for g in res.gauges if g.modulation > 0]
    if gauges_with_profile:
        n    = len(gauges_with_profile)
        slot = 1.0 / max(n, 1)
        for idx, g in enumerate(sorted(gauges_with_profile,
                                       key=lambda x: x.freq_lp_cm,
                                       reverse=True)):
            offset = idx * slot
            rng    = g.profile.max() - g.profile.min()
            xs     = np.arange(len(g.profile)) * ps
            pn     = ((g.profile - g.profile.min()) / rng * slot * 0.85
                      if rng > 1e-6 else g.profile * 0)
            color  = _gauge_color_report(g)
            ax_pro.plot(xs, pn + offset, "-", color=color, lw=1.5)
            if len(g.peaks_px) > 0:
                ax_pro.plot(g.peaks_px * ps,
                            g.profile[g.peaks_px] / rng * slot * 0.85 + offset
                            if rng > 1e-6 else np.zeros_like(g.peaks_px, float) + offset,
                            "v", color=T.FAIL, ms=5)
            if len(g.valleys_px) > 0:
                ax_pro.plot(g.valleys_px * ps,
                            g.profile[g.valleys_px] / rng * slot * 0.85 + offset
                            if rng > 1e-6 else np.zeros_like(g.valleys_px, float) + offset,
                            "^", color=T.ACCENT, ms=5)
            m_str = f"2SD/M={g.modulation:.3f}" if g.modulation > 0 else "n/d"
            ax_pro.text(-0.02, offset + slot * 0.4,
                        f"{g.freq_lp_cm}\nlp/cm\n{m_str}",
                        fontsize=5, color=color, fontweight="bold",
                        ha="right", va="center",
                        transform=ax_pro.get_yaxis_transform())
        ax_pro.set_xlim(0, None); ax_pro.set_ylim(0, 1.02)
        ax_pro.set_yticks([]); ax_pro.set_xlabel("mm", fontsize=8)
        ax_pro.set_title("Profili gauge  (Mod = 2×SD/Mean)", fontsize=8)
        ax_pro.grid(axis="x", alpha=0.3)

    # ---- MTF -----------------------------------------------------------------
    if len(res.mtf_freq) > 1:
        nyquist = 0.5 / ps * 10
        ax_mtf.plot(res.mtf_freq, res.mtf_values, "-",
                    color=T.FG_MUTED, lw=1.5, zorder=1)
        m_max2 = float(np.max([g.modulation for g in gauges_with_mod])) if gauges_with_mod else 1.0
        for g in res.gauges:
            if g.modulation <= 0: continue
            m = min(g.modulation / m_max2, 1.0)
            c = _gauge_color_report(g)
            ax_mtf.scatter(g.freq_lp_cm, m, color=c, s=50,
                           zorder=3, edgecolors=T.PANEL, lw=0.5)
            ax_mtf.annotate(str(g.freq_lp_cm),
                            (g.freq_lp_cm, m),
                            xytext=(0, 7), textcoords="offset points",
                            fontsize=6, ha="center", color=c)
        ax_mtf.axhline(0.5, color="orange", ls="--", lw=1.5, label="MTF 50%")
        ax_mtf.axhline(0.1, color="red",    ls="--", lw=1.5, label="MTF 10%")
        ax_mtf.axvline(nyquist, color="gray", ls=":", lw=1,
                       label="Nyquist " + str(round(nyquist, 1)))
        ax_mtf.set_xlim(0, min(nyquist * 1.1, res.mtf_freq[-1] * 1.3))
        ax_mtf.set_ylim(0, 1.15)
        ax_mtf.set_xlabel("Frequenza [lp/cm]", fontsize=9)
        ax_mtf.set_ylabel("MTF (normalizzata)", fontsize=9)
        ax_mtf.set_title("MTF  MTF50=" + str(res.mtf_50) +
                         "  MTF10=" + str(res.mtf_10) + " lp/cm", fontsize=9)
        ax_mtf.legend(fontsize=8); ax_mtf.grid(True, alpha=0.3)

    # Salva DICOM+ROI per la sezione 'Immagini Analizzate' del report
    plt.close(fig)
    out = save_dicom_roi_only(sl, res, output_dir,
                              wl=res.report_wl or None,
                              ww=res.report_ww or None)
    print("  Salvato: " + (out or "(nessuno)"))
    return out
