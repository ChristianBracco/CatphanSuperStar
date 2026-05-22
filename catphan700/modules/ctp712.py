"""
ctp712.py
---------
Analisi del modulo CTP712 (Solid Image Uniformity) del Catphan 700.

Uso:
    from ctp712 import analyze_ctp712, plot_ctp712, Ctp712Results

Dipendenze: numpy, matplotlib
"""

import os
import numpy as np
import matplotlib.pyplot as plt
from dataclasses import dataclass
from scipy.ndimage import uniform_filter


# ==============================================================================
# COSTANTI
# ==============================================================================

UNIFORMITY_TOLERANCE = 5.0   # ± HU  (Uniformity Index)
ROI_RADIUS_MM        = 10.0  # raggio ROI misure HU (diam 20mm — ACR / IPEM 91)
ROI_DIST_MM          = 80.0  # distanza ROI periferiche dal centro (Catphan 700 Manual, pag. 22)
NOISE_TOLERANCE      = 5.0   # σ massima accettabile (HU) nelle ROI periferiche
MEAN_CT_EXPECTED     = 12.0  # HU atteso per acrilico (Catphan 700 Manual)
MEAN_CT_TOLERANCE    = 10.0  # ±10 HU (IPEM 91)


# ==============================================================================
# STRUTTURA DATI
# ==============================================================================

# ==============================================================================
# NPS RADIALE  (ispirato a analysisMethods.nps())
#
# Calcola il Noise Power Spectrum su una ROI centrale libera da oggetti.
# Metodo:
#   1. Estrae una patch quadrata centrata sul phantom (lato ~50 mm).
#   2. Sottrae il trend locale con uniform_filter (detrending low-freq).
#   3. Calcola il modulo quadrato della FFT 2D normalizzato per area e ps².
#   4. Costruisce il profilo radiale mediando i bin annulari in frequenza.
# Ritorna freq [lp/mm] e NPS [HU²·mm²] (o unità pixel² se scala 0-255).
# ==============================================================================

def compute_nps(arr: np.ndarray, center_rc: tuple,
                pixel_spacing_mm: float, roi_side_mm: float = 50.0,
                detrend_mm: float = 5.0) -> tuple:
    """
    Calcola il profilo NPS radiale da una ROI centrale.

    Parametri
    ----------
    arr             : immagine 2D float
    center_rc       : (row, col) centro phantom
    pixel_spacing_mm: pixel spacing [mm]
    roi_side_mm     : lato della patch quadrata [mm]  (default 50 mm)
    detrend_mm      : dimensione filtro detrending [mm]  (default 5 mm)

    Ritorna
    -------
    freq_lpmm : array frequenze [lp/mm]
    nps       : array NPS radiale [HU²·mm² o pixel²·mm²]
    """
    ps       = pixel_spacing_mm
    half_px  = max(8, int(roi_side_mm / 2.0 / ps))
    cr, cc   = center_rc
    r0, r1   = max(0, cr - half_px), min(arr.shape[0], cr + half_px)
    c0, c1   = max(0, cc - half_px), min(arr.shape[1], cc + half_px)
    patch    = arr[r0:r1, c0:c1].astype(np.float64)

    if patch.size < 16:
        return np.array([]), np.array([])

    # Detrending: sottrai il trend di bassa frequenza con filtro uniforme
    fsize    = max(3, int(detrend_mm / ps))
    trend    = uniform_filter(patch, size=fsize, mode="reflect")
    detrended = patch - trend

    # FFT 2D normalizzata: NPS = |FFT|² * ps² / N_pixel
    n_rows, n_cols = detrended.shape
    fft2   = np.fft.fft2(detrended)
    nps2d  = (np.abs(fft2) ** 2) * (ps ** 2) / (n_rows * n_cols)
    nps2d  = np.fft.fftshift(nps2d)

    # Profilo radiale: media sui bin annulari
    freq_row = np.fft.fftshift(np.fft.fftfreq(n_rows, d=ps))
    freq_col = np.fft.fftshift(np.fft.fftfreq(n_cols, d=ps))
    fc, fr   = np.meshgrid(freq_col, freq_row)
    freq_map = np.sqrt(fr ** 2 + fc ** 2)

    freq_max  = float(freq_map.max())
    n_bins    = min(64, n_rows // 2)
    bin_edges = np.linspace(0, freq_max, n_bins + 1)
    freq_lpmm = 0.5 * (bin_edges[:-1] + bin_edges[1:])
    nps_radial = np.zeros(n_bins)

    for i in range(n_bins):
        mask = (freq_map >= bin_edges[i]) & (freq_map < bin_edges[i + 1])
        if mask.sum() > 0:
            nps_radial[i] = float(np.mean(nps2d[mask]))

    return freq_lpmm, nps_radial


@dataclass
class Ctp712Results:
    """Risultati analisi uniformità CTP712."""
    roi_center              : object = None
    roi_top                 : object = None
    roi_bottom              : object = None
    roi_left                : object = None
    roi_right               : object = None
    uniformity_index        : float  = 0.0
    integral_non_uniformity : float  = 0.0
    # Deviazione centro-periferia (da analysisMethods.homogeneity):
    # per ogni ROI periferica: dev_i = centro - periferia_i
    # più informativo del solo max-min perché mostra la direzione dell'offset
    dev_top                 : float  = 0.0
    dev_bottom              : float  = 0.0
    dev_left                : float  = 0.0
    dev_right               : float  = 0.0
    dev_mean                : float  = 0.0   # media delle 4 deviazioni
    dev_std                 : float  = 0.0   # std delle 4 deviazioni
    # Rumore (σ) — IPEM 91
    noise_mean              : float  = 0.0   # σ media delle ROI periferiche
    noise_passed            : bool   = True  # noise_mean < NOISE_TOLERANCE
    # Mean CT# vs atteso (Catphan 700 Manual)
    mean_ct_center          : float  = 0.0
    mean_ct_passed          : bool   = True  # |mean_ct - 12| ≤ 10
    # NPS radiale (da analysisMethods.nps())
    nps_freq                : object = None  # np.ndarray lp/mm, None se non calc.
    nps_values              : object = None  # np.ndarray HU²·mm²
    # Profilo continuo diametrale
    # profile_h / profile_v: array HU lungo il diametro orizzontale/verticale
    # profile_mm           : array coordinate spaziali in mm (asse comune)
    # profile_ui           : Uniformity Index da profilo = (max-min)/2 sul diametro
    profile_h               : object = None
    profile_v               : object = None
    profile_mm              : object = None
    profile_ui              : float  = 0.0   # semi-escursione (max-min)/2 in HU
    profile_inu             : float  = 0.0   # INU % = (max-min)/(max+min)*100
    profile_ui_pct          : float  = 100.0 # UI % = (1-INU)*100
    profile_ui_passed       : bool   = True
    passed                  : bool   = False
    phantom_center_rc       : tuple  = (0, 0)
    is_hu                   : bool   = False


# ==============================================================================
# ANALISI
# ==============================================================================

def analyze_ctp712(sl, center_override=None,
                   roi_radius_mm=None, dist_mm=None) -> Ctp712Results:
    """
    Analisi uniformità del modulo CTP712.

    Parametri opzionali per personalizzazione via viewer:
      center_override : (row, col) — centro phantom
      roi_radius_mm   : raggio ROI in mm (default: ROI_RADIUS_MM = 5mm)
      dist_mm         : distanza ROI periferiche dal centro in mm (default: 60% del raggio phantom)
    """
    print(f"\n[CTP712] Analisi uniformità  "
          f"(scala: {'HU' if sl.is_hu else '0-255'})...")

    from shared.phantom_geometry import find_phantom_center_large, measure_roi, offset_center

    arr, ps = sl.pixel_array, sl.pixel_spacing_mm
    res     = Ctp712Results(is_hu=sl.is_hu)

    if center_override is not None:
        center = center_override
        print(f"    [CENTER] Override: {center}")
    else:
        # CTP712 = disco acrilico uniforme = corpo esterno Catphan 700
        # Raggio 100mm (diametro 200mm), non 75mm del modulo CTP682
        center = find_phantom_center_large(arr, ps, phantom_radius_mm=100.0)
    res.phantom_center_rc = center

    # Raggio ROI: usa parametro esterno o default (10mm, diam=20mm — ACR / IPEM 91)
    _roi_r_mm = roi_radius_mm if roi_radius_mm and roi_radius_mm > 0 else ROI_RADIUS_MM
    roi_r = max(3, int(_roi_r_mm / ps))

    # Distanza ROI periferiche: usa parametro esterno o default 80mm (Catphan 700 Manual, pag. 22)
    _dist_mm = dist_mm if dist_mm and dist_mm > 0 else ROI_DIST_MM
    dist = _dist_mm

    print(f"    ROI raggio={_roi_r_mm:.1f}mm  dist={_dist_mm:.1f}mm")

    res.roi_center = measure_roi(arr, center,                                   roi_r, "Centro")
    res.roi_top    = measure_roi(arr, offset_center(center, dist,  90.0, ps),   roi_r, "Top")
    res.roi_bottom = measure_roi(arr, offset_center(center, dist, 270.0, ps),   roi_r, "Bottom")
    res.roi_right  = measure_roi(arr, offset_center(center, dist,   0.0, ps),   roi_r, "Right")
    res.roi_left   = measure_roi(arr, offset_center(center, dist, 180.0, ps),   roi_r, "Left")

    all_rois = [res.roi_center, res.roi_top, res.roi_bottom,
                res.roi_right,  res.roi_left]
    for r in all_rois:
        print(f"    {r.name:8s}: {r.mean_val:7.1f} ± {r.std_val:.1f}")

    vals = [r.mean_val for r in all_rois]
    mx, mn = max(vals), min(vals)

    res.uniformity_index = round((mx - mn) / 2.0, 2)

    denom = mx + mn + (2000.0 if sl.is_hu else 255.0)
    res.integral_non_uniformity = round((mx - mn) / max(denom, 1.0) * 100.0, 4)

    # Deviazioni centro-periferia
    c = res.roi_center.mean_val
    devs = {
        "top"   : round(c - res.roi_top.mean_val,    2),
        "bottom": round(c - res.roi_bottom.mean_val, 2),
        "left"  : round(c - res.roi_left.mean_val,   2),
        "right" : round(c - res.roi_right.mean_val,  2),
    }
    res.dev_top    = devs["top"]
    res.dev_bottom = devs["bottom"]
    res.dev_left   = devs["left"]
    res.dev_right  = devs["right"]
    dev_arr        = np.array(list(devs.values()))
    res.dev_mean   = round(float(dev_arr.mean()), 2)
    res.dev_std    = round(float(dev_arr.std()),  2)
    print(f"  Dev centro-periferia: "
          f"T={devs['top']:+.1f}  B={devs['bottom']:+.1f}  "
          f"L={devs['left']:+.1f}  R={devs['right']:+.1f}  "
          f"media={res.dev_mean:+.2f}")

    # Noise (σ) — std media delle 4 ROI periferiche (IPEM 91)
    # Scala non-HU: tolleranza scalata proporzionalmente (5 HU / 2000 HU * 255)
    periph_stds = [res.roi_top.std_val, res.roi_bottom.std_val,
                   res.roi_left.std_val, res.roi_right.std_val]
    res.noise_mean = round(float(np.mean(periph_stds)), 2)
    noise_tol = NOISE_TOLERANCE if sl.is_hu else (NOISE_TOLERANCE * 255.0 / 2000.0)
    res.noise_passed = res.noise_mean < noise_tol
    print(f"  Noise (σ periferiche): {res.noise_mean:.2f}  "
          f"[{'PASS' if res.noise_passed else 'FAIL'} < {noise_tol:.2f}]")

    # Mean CT# — solo significativo in scala HU; in scala 0-255 skip
    res.mean_ct_center = round(float(c), 1)
    if sl.is_hu:
        res.mean_ct_passed = abs(c - MEAN_CT_EXPECTED) <= MEAN_CT_TOLERANCE
        print(f"  Mean CT#: {c:.1f} HU  atteso={MEAN_CT_EXPECTED}±{MEAN_CT_TOLERANCE}  "
              f"[{'PASS' if res.mean_ct_passed else 'FAIL'}]")
    else:
        res.mean_ct_passed = True   # non applicabile in scala 0-255
        print(f"  Mean CT#: {c:.1f} px  (verifica HU non applicabile su scala 0-255)")

    tol = UNIFORMITY_TOLERANCE if sl.is_hu else (UNIFORMITY_TOLERANCE * 255.0 / 2000.0)
    res.passed = (res.uniformity_index <= tol) and res.noise_passed

    # NPS radiale sulla ROI centrale
    try:
        freq, nps = compute_nps(arr, center, ps)
        if len(freq) > 0:
            res.nps_freq   = freq
            res.nps_values = nps
            print(f"  NPS: calcolato su {len(freq)} bin  "
                  f"(freq max={freq[-1]:.3f} lp/mm)")
    except Exception as e:
        print(f"  [WARN] NPS non calcolabile: {e}")

    # ── Profilo diametrale mediato su banda (come da manuale Catphan 700) ──────
    # Il profilo deve coprire solo la regione interna uniforme, non il bordo.
    # Usa la distanza ROI periferiche come raggio massimo del profilo (default 80mm)
    # con un margine di sicurezza di 5mm per evitare effetti di bordo.
    BAND_MM  = 10.0                 # semi-larghezza banda media (±10mm = 20mm totali)
    _prof_radius_mm = min(_dist_mm - 5.0, 75.0)  # max 75mm, o dist_ROI - 5mm

    cr, cc   = int(round(center[0])), int(round(center[1]))
    r_prof   = int(_prof_radius_mm / ps)
    band_px  = max(1, int(BAND_MM / ps))                       # semi-larghezza banda

    # Profilo ORIZZONTALE: media su banda verticale ±band_px attorno alla riga cr
    c0h = max(0, cc - r_prof); c1h = min(arr.shape[1], cc + r_prof)
    r_lo = max(0, cr - band_px); r_hi = min(arr.shape[0], cr + band_px + 1)
    ph = arr[r_lo:r_hi, c0h:c1h].astype(float).mean(axis=0)

    # Profilo VERTICALE: media su banda orizzontale ±band_px attorno alla colonna cc
    r0v = max(0, cr - r_prof); r1v = min(arr.shape[0], cr + r_prof)
    c_lo = max(0, cc - band_px); c_hi = min(arr.shape[1], cc + band_px + 1)
    pv = arr[r0v:r1v, c_lo:c_hi].astype(float).mean(axis=1)

    xh = (np.arange(len(ph)) - len(ph) / 2.0) * ps
    xv = (np.arange(len(pv)) - len(pv) / 2.0) * ps

    # INU secondo il manuale Catphan 700:
    #   INU = (CTmax - CTmin) / (CTmax + CTmin)   [adimensionale, es. 0.005]
    #   UI  = 1 - INU                              [0=pessimo, 1=perfetto]
    # Per compatibilità con il resto del codice memorizziamo anche p_ui = (max-min)/2
    p_all = np.concatenate([ph, pv])
    if len(p_all) > 0:
        ct_max = float(p_all.max()); ct_min = float(p_all.min())
        denom  = abs(ct_max + ct_min)
        inu    = (ct_max - ct_min) / denom if denom > 1e-6 else 0.0
        ui_pct = round((1.0 - inu) * 100.0, 2)          # UI in %
        p_ui   = round((ct_max - ct_min) / 2.0, 2)      # semi-escursione in HU
    else:
        p_ui = 0.0; ui_pct = 100.0

    res.profile_h        = ph
    res.profile_v        = pv
    res.profile_mm       = xh
    res.profile_ui       = p_ui
    res.profile_inu      = round(inu * 100.0, 4) if len(p_all) > 0 else 0.0
    res.profile_ui_pct   = ui_pct

    tol_prof = UNIFORMITY_TOLERANCE if sl.is_hu else (UNIFORMITY_TOLERANCE * 255.0 / 2000.0)
    res.profile_ui_passed = p_ui <= tol_prof * 2.0
    print(f"  Profilo mediato (banda ±{BAND_MM:.0f}mm, raggio={_prof_radius_mm:.0f}mm): "
          f"HU range={ct_min:.1f}÷{ct_max:.1f}  "
          f"INU={inu*100:.3f}%  UI={ui_pct:.2f}%  "
          f"[{'PASS' if res.profile_ui_passed else 'FAIL'} ≤ {tol_prof*2:.1f} HU]")

    print(f"  UI={res.uniformity_index}  INU={res.integral_non_uniformity}%  "
          f"[{'PASS' if res.passed else 'FAIL'}]")
    return res


# ==============================================================================
# PLOT REPORT
# ==============================================================================


def save_dicom_roi_only(sl, res, output_dir, wl=None, ww=None):
    """
    Salva l'immagine DICOM CTP712 con le 5 ROI di uniformità sovrapposte.
    Filename fisso: catphan700_ctp712_dicom.png
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.patheffects as _pe
    from catphan700.modules.ctp682 import PHANTOM_RADIUS_MM
    from shared.phantom_geometry import _draw_circle

    arr = sl.pixel_array
    ps  = sl.pixel_spacing_mm

    if wl is not None and ww is not None:
        lo_disp = float(wl - ww / 2)
        hi_disp = float(wl + ww / 2)
    elif sl.is_hu:
        # finestra stretta centrata su 0 HU (acqua): mostra bene le variazioni
        lo_disp = -100.0
        hi_disp =  100.0
    else:
        lo_disp = float(np.percentile(arr, 2))
        hi_disp = float(np.percentile(arr, 98))

    fig, ax = plt.subplots(1, 1, figsize=(8, 8))
    fig.patch.set_facecolor("#0f172a")
    ax.set_facecolor("#0f172a")
    ax.imshow(arr, cmap="gray", vmin=lo_disp, vmax=hi_disp, origin="upper")
    ax.axis("off")

    cy, cx = res.phantom_center_rc
    _draw_circle(ax, (cy, cx), int(PHANTOM_RADIUS_MM / ps), "white", 1)
    ax.plot(cx, cy, "+w", ms=8, lw=1)

    _stroke = [_pe.withStroke(linewidth=3, foreground="black")]

    roi_cfg = [
        (res.roi_center, "yellow",  "Centro"),
        (res.roi_top,    "cyan",    "Top"),
        (res.roi_bottom, "magenta", "Bottom"),
        (res.roi_right,  "lime",    "Right"),
        (res.roi_left,   "orange",  "Left"),
    ]
    for roi, color, label in roi_cfg:
        if roi is None:
            continue
        _draw_circle(ax, roi.center_rc, roi.radius_px, color, 2)
        # Font proporzionale al raggio ROI (figura 8" a 150dpi)
        _fs = max(9, min(14, int(roi.radius_px * ps * 1.8)))
        # Nome ROI sopra il cerchio
        ax.text(roi.center_rc[1], roi.center_rc[0] - roi.radius_px - 4,
                label,
                color=color, fontsize=_fs, ha="center", va="bottom",
                fontweight="bold", path_effects=_stroke)
        # Media ± sigma al centro
        ax.text(roi.center_rc[1], roi.center_rc[0],
                f"{roi.mean_val:.1f}\n±{roi.std_val:.1f}",
                color=color, fontsize=_fs + 1, ha="center", va="center",
                fontweight="bold", linespacing=1.2,
                path_effects=_stroke)

    unit = "HU" if sl.is_hu else "px"
    title = (f"CTP712 — Uniformità  WL={int((lo_disp+hi_disp)/2)}"
             f"  WW={int(hi_disp-lo_disp)}\n"
             f"{sl.filename}  z={sl.slice_location:.1f}mm"
             f"  UI={res.uniformity_index:.2f}{unit}")
    ax.set_title(title, color="white", fontsize=8, pad=4)

    plt.tight_layout(pad=0.3)
    out = os.path.join(output_dir, "catphan700_ctp712_dicom.png")
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"  [DICOM-only CTP712] Salvato: {out}")
    return out

def plot_ctp712(sl, res: Ctp712Results, output_dir: str) -> str:
    """Genera la figura report PNG per CTP712 (layout 2×2)."""
    print("[PLOT] CTP712...")

    from shared.phantom_geometry import _draw_circle
    from catphan700.modules.ctp682 import PHANTOM_RADIUS_MM

    arr, ps = sl.pixel_array, sl.pixel_spacing_mm
    lo = float(np.percentile(arr, 2))
    hi = float(np.percentile(arr, 98))
    unit = "HU" if sl.is_hu else "pixel"

    fig, ((ax, ax2), (ax3, ax4)) = plt.subplots(2, 2, figsize=(14, 12))
    fig.suptitle(f"CTP712 — Uniformità\n{sl.filename}", fontsize=11)

    # ── Pannello 1: immagine + ROI ────────────────────────────────────────────
    ax.imshow(arr, cmap="gray", vmin=lo, vmax=hi, origin="upper")
    ax.set_title("5 ROI uniformità")
    ax.axis("off")

    roi_colors = [
        (res.roi_center, "yellow"),
        (res.roi_top,    "cyan"),
        (res.roi_bottom, "magenta"),
        (res.roi_right,  "lime"),
        (res.roi_left,   "orange"),
    ]
    for roi, color in roi_colors:
        if roi:
            _draw_circle(ax, roi.center_rc, roi.radius_px, color, 2)
            ax.text(roi.center_rc[1], roi.center_rc[0], f"{roi.mean_val:.0f}",
                    color=color, fontsize=7, ha="center", va="center",
                    fontweight="bold")

    _draw_circle(ax, res.phantom_center_rc, int(PHANTOM_RADIUS_MM / ps), "white", 1)

    # ── Pannello 2: profili orizzontale e verticale (mediati su banda) ────────
    cr, cc = res.phantom_center_rc

    if res.profile_h is not None and len(res.profile_h) > 0:
        ph = res.profile_h
        pv = res.profile_v
        xh = res.profile_mm
        xv = (np.arange(len(pv)) - len(pv) / 2.0) * ps
    else:
        # Fallback: profilo mediato su banda 10mm (retrocompatibilità)
        r_ph   = int(80.0 / ps)   # CTP712: 100mm raggio - 20mm margine
        band   = max(1, int(10.0 / ps))
        ph = arr[max(0,cr-band):min(arr.shape[0],cr+band+1),
                 max(0,cc-r_ph):min(arr.shape[1],cc+r_ph)].astype(float).mean(axis=0)
        pv = arr[max(0,cr-r_ph):min(arr.shape[0],cr+r_ph),
                 max(0,cc-band):min(arr.shape[1],cc+band+1)].astype(float).mean(axis=1)
        xh = (np.arange(len(ph)) - len(ph) / 2.0) * ps
        xv = (np.arange(len(pv)) - len(pv) / 2.0) * ps

    # Soglia tolleranza per il profilo
    tol_val = UNIFORMITY_TOLERANCE if sl.is_hu else UNIFORMITY_TOLERANCE * 255.0 / 2000.0

    ax2.plot(xh, ph, "b-",  lw=1.5, label="Orizzontale")
    ax2.plot(xv, pv, "r--", lw=1.5, label="Verticale")
    ax2.axhline(0 if sl.is_hu else 128, color="gray", lw=0.5, ls=":")
    # Banda tolleranza centrata sulla media del profilo
    p_mean = float(np.mean(np.concatenate([ph, pv])))
    ax2.axhspan(p_mean - tol_val * 2, p_mean + tol_val * 2,
                alpha=0.08, color="orange", label=f"±{tol_val*2:.0f} {unit} (profilo)")
    ax2.set_xlabel("Posizione dal centro (mm)")
    ax2.set_ylabel(f"Valore ({unit})")
    _inu_str = f"{res.profile_inu:.3f}%" if hasattr(res,"profile_inu") and res.profile_inu else "—"
    _ui_str  = f"{res.profile_ui_pct:.2f}%" if hasattr(res,"profile_ui_pct") and res.profile_ui_pct<100 else "—"
    p_ui_str = f"{res.profile_ui:.2f}" if res.profile_ui > 0 else "—"
    ax2.set_title(f"Profili diametrali mediati (banda ±10mm)\n"
                  f"INU={_inu_str}  UI={_ui_str}  "
                  f"escursione={p_ui_str}{unit}  UI(ROI)={res.uniformity_index}{unit}")
    ax2.legend(fontsize=8)
    ax2.grid(True, alpha=0.3)

    # ── Pannello 3: deviazioni centro-periferia ───────────────────────────────
    tol_val    = UNIFORMITY_TOLERANCE if sl.is_hu else UNIFORMITY_TOLERANCE * 255.0 / 2000.0
    labels_dev = ["Top", "Bottom", "Left", "Right"]
    devs       = [res.dev_top, res.dev_bottom, res.dev_left, res.dev_right]
    colors_dev = ["#ef4444" if abs(d) > tol_val else "#22c55e" for d in devs]
    bars = ax3.bar(labels_dev, devs, color=colors_dev, edgecolor="black", lw=0.5)
    ax3.axhline(0,         color="black",  lw=0.8)
    ax3.axhline( tol_val,  color="orange", lw=1, ls="--",
                label=f"+{tol_val} {unit}")
    ax3.axhline(-tol_val,  color="orange", lw=1, ls="--",
                label=f"-{tol_val} {unit}")
    ax3.set_ylabel(f"Centro − Periferia ({unit})")
    ax3.set_title(f"Dev. centro-periferia\n"
                  f"media={res.dev_mean:+.2f} ± {res.dev_std:.2f} {unit}")
    ax3.legend(fontsize=7)
    ax3.grid(axis="y", alpha=0.3)
    for bar, d in zip(bars, devs):
        ax3.text(bar.get_x() + bar.get_width() / 2,
                 d + (tol_val * 0.05 if d >= 0 else -tol_val * 0.15),
                 f"{d:+.1f}", ha="center", va="bottom", fontsize=8)

    # ── Pannello 4: NPS radiale ───────────────────────────────────────────────
    if res.nps_freq is not None and len(res.nps_freq) > 1:
        ax4.plot(res.nps_freq, res.nps_values, "k-", lw=1.5)
        ax4.fill_between(res.nps_freq, 0, res.nps_values, alpha=0.15, color="steelblue")
        ax4.set_xlabel("Frequenza (lp/mm)")
        nps_unit = "HU²·mm²" if sl.is_hu else "pixel²·mm²"
        ax4.set_ylabel(f"NPS ({nps_unit})")
        ax4.set_title("NPS radiale (ROI centrale)")
        ax4.set_xlim(left=0)
        ax4.set_ylim(bottom=0)
        ax4.grid(True, alpha=0.3)
        # Nyquist
        nyq = 0.5 / ps
        ax4.axvline(nyq, color="red", lw=0.8, ls=":",
                    label=f"Nyquist {nyq:.2f} lp/mm")
        ax4.legend(fontsize=8)
    else:
        ax4.text(0.5, 0.5, "NPS non disponibile",
                 ha="center", va="center", transform=ax4.transAxes,
                 fontsize=10, color="gray")
        ax4.set_title("NPS radiale")

    plt.tight_layout()
    # PNG eliminato - grafici in SVG
    out = save_dicom_roi_only(sl, res, output_dir)
    plt.close(fig)
    print(f"  Salvato: {out}")
    return out
