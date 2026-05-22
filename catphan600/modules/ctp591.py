"""
ctp591.py
---------
Analisi del modulo CTP591 (Slice Geometry & Point Source Bead) del Catphan 600.

Il CTP591 contiene:
  - 2 point source bead (sfere ad alta densità) per misura PSF/MTF
  - 2 wire ramps per misura slice thickness fine (multi-slice)

Differenza con il 700:
  - Nel Catphan 700, PSF (bead pin) e thickness (bead ramps) stanno entrambi
    dentro il CTP682 insieme alla sensitometria.
  - Nel Catphan 600 sono in un modulo dedicato (CTP591) separato dal CTP404.

Per evitare duplicazione di codice matematico, questo modulo IMPORTA dalle
funzioni già implementate in ctp404 (che a sua volta è il porting del 682):
  - compute_psf_mtf, _pin_mtf_lsf, _mtf_of_disk, plot_psf_report
  - measure_thickness_from_bead_ramps

Uso:
    from ctp591 import analyze_ctp591, plot_ctp591, Ctp591Results

Dipendenze: numpy, scipy, matplotlib
"""

import os
import math
import numpy as np
import matplotlib.pyplot as plt
from dataclasses import dataclass, field
from pathlib import Path

# Import delle funzioni di calcolo dal ctp404 (porting del 682).
# Tenere le funzioni in un solo posto evita di mantenere due copie.
from .ctp404 import (
    compute_psf_mtf,
    measure_thickness_from_bead_ramps,
    plot_psf_report,
    find_phantom_center,
    _PIN_DIAMETERS_MM,
)


# ==============================================================================
# COSTANTI CTP591 Catphan 600
# ==============================================================================

# Diametro dei bead point source nel CTP591 (manuale Catphan 600).
# Il modulo include due bead di diametro diverso per coprire un range
# più ampio di frequenze spaziali.
PSF_PIN_DEFAULT_TYPES = ["bead_0.28", "bead_0.18"]

# Tolleranze MTF (AAPM TG-66 / IPEM 91)
MTF50_TOLERANCE_LP_MM = 0.30   # MTF50 minima accettabile (lp/mm) — kernel standard
MTF10_TOLERANCE_LP_MM = 0.60   # MTF10 minima accettabile (lp/mm) — kernel standard

# Tolleranze slice thickness (vedi _thickness_tolerance in ctp404)
THICKNESS_TOLERANCE_MM = 1.0   # ± mm  default (sovrascritto da regola adattiva)


# ==============================================================================
# STRUTTURA DATI
# ==============================================================================

@dataclass
class Ctp591Results:
    """Risultati analisi CTP591 — PSF + slice thickness."""

    # ── PSF / MTF da bead pin ──────────────────────────────────────────────
    psf_pins_data    : list = field(default_factory=list)  # copia dei pin di input
    psf_freq         : np.ndarray = field(default_factory=lambda: np.array([]))
    psf_mtf          : np.ndarray = field(default_factory=lambda: np.array([]))
    psf_mtf50        : float = 0.0   # lp/mm
    psf_mtf10        : float = 0.0   # lp/mm
    psf_mtf02        : float = 0.0   # lp/mm
    psf_mtf_per_type : dict  = field(default_factory=dict)
    psf_passed       : bool  = False

    # ── Slice thickness da bead ramps ──────────────────────────────────────
    thickness_nominal_mm : float = 0.0   # da DICOM SliceThickness
    thickness_measured_mm: float = 0.0   # media delle 2 rampe
    thickness_ramp1_mm   : float = 0.0
    thickness_ramp2_mm   : float = 0.0
    thickness_delta_pct  : float = 0.0
    thickness_passed     : bool  = False

    # Coordinate rettangoli rampe (per visualizzazione)
    ramp1_rect_pts : list = field(default_factory=list)
    ramp2_rect_pts : list = field(default_factory=list)

    # Profili e info di debug per ogni rampa
    ramp_debug : dict = field(default_factory=dict)

    # ── Metadata ───────────────────────────────────────────────────────────
    pixel_spacing_mm : float = 0.0
    phantom_center_rc: tuple = (0, 0)


# ==============================================================================
# ANALISI PSF
# ==============================================================================

def analyze_ctp591_psf(sl, psf_pins: list,
                       roi_radius_mm: float = 4.0) -> dict:
    """
    Analizza la PSF/MTF da bead point source nel CTP591.

    Args
    ----
    sl            : DicomSlice del CTP591
    psf_pins      : lista di dict [{"rc": (row,col), "type": "bead_0.28"}, ...]
                    forniti dall'utente (selezione interattiva o automatica)
    roi_radius_mm : raggio ROI attorno al pin per estrarre la patch

    Ritorna
    -------
    dict con freq, mtf, mtf50, mtf10, mtf02, per_type
    """
    if not psf_pins:
        print("[CTP591] Nessun bead pin fornito — skip PSF")
        return {}

    arr = sl.pixel_array.astype(float)
    ps  = sl.pixel_spacing_mm

    pin_centers = [p["rc"] for p in psf_pins]
    pin_types   = [p.get("type", PSF_PIN_DEFAULT_TYPES[0]) for p in psf_pins]

    print(f"[CTP591] PSF da {len(psf_pins)} bead pin...")
    freq, mtf, mtf50, mtf10, mtf02, per_type = compute_psf_mtf(
        arr, pin_centers, ps,
        roi_radius_mm=roi_radius_mm,
        pin_types=pin_types,
    )

    return {
        "freq"     : freq,
        "mtf"      : mtf,
        "mtf50"    : mtf50,
        "mtf10"    : mtf10,
        "mtf02"    : mtf02,
        "per_type" : per_type,
    }


# ==============================================================================
# ANALISI SLICE THICKNESS
# ==============================================================================

def analyze_ctp591_thickness(sl,
                              ramp1_rect: list,
                              ramp2_rect: list,
                              spacing_z_r1_mm: float = 1.0,
                              spacing_z_r2_mm: float = None) -> dict:
    """
    Analizza slice thickness dalle bead ramps del CTP591.

    Le bead ramps del Catphan 600 hanno bead spaziati di 1mm (rampa thin)
    e 2.5mm (rampa thick), entrambi inclinati a 23° rispetto al piano assiale.
    Il rapporto tra il numero di bead visibili nella FWHM e lo spaziamento z
    fornisce la slice thickness misurata.

    Args
    ----
    sl              : DicomSlice del CTP591
    ramp1_rect      : [(r0,c0), (r1,c1)] bbox della rampa 1 (verticale)
    ramp2_rect      : [(r0,c0), (r1,c1)] bbox della rampa 2 (verticale)
    spacing_z_r1_mm : spaziamento z dei bead lungo rampa 1 (default 1mm = thin)
    spacing_z_r2_mm : spaziamento z dei bead lungo rampa 2
                      (default = spacing_z_r1_mm; passare 2.5 per la rampa thick)

    Ritorna
    -------
    dict con thickness misurate, profili, picchi (per debug e plot)
    """
    arr = sl.pixel_array.astype(float)
    ps  = sl.pixel_spacing_mm
    nom = sl.slice_thickness_mm

    print(f"[CTP591] Slice thickness — nominale={nom:.2f}mm, "
          f"spacing_z r1={spacing_z_r1_mm}mm, "
          f"r2={spacing_z_r2_mm or spacing_z_r1_mm}mm")

    return measure_thickness_from_bead_ramps(
        arr,
        ramp1_rect, ramp2_rect,
        ps,
        spacing_z_mm=spacing_z_r1_mm,
        nom_thickness=nom,
        spacing_z_r2=spacing_z_r2_mm,
    )


# ==============================================================================
# ENTRYPOINT UNIFICATO
# ==============================================================================

def analyze_ctp591(sl,
                   psf_pins: list = None,
                   ramp1_rect: list = None,
                   ramp2_rect: list = None,
                   spacing_z_r1_mm: float = 1.0,
                   spacing_z_r2_mm: float = None) -> Ctp591Results:
    """
    Analisi completa del CTP591: PSF + slice thickness.

    Entrambe le analisi sono OPZIONALI: se l'utente non fornisce i bead pin
    (per la PSF) o i rettangoli rampa (per la thickness), la rispettiva
    sezione del risultato resta vuota.

    Args
    ----
    sl                : DicomSlice del CTP591
    psf_pins          : list[dict] pin point source — se None, salta PSF
    ramp1_rect        : bbox rampa 1 (per thickness) — se None, salta thickness
    ramp2_rect        : bbox rampa 2
    spacing_z_r1_mm   : spaziamento z bead rampa 1 (1mm thin, 2.5mm thick)
    spacing_z_r2_mm   : spaziamento z bead rampa 2 (None ⇒ uguale a r1)

    Ritorna
    -------
    Ctp591Results
    """
    res = Ctp591Results()
    res.pixel_spacing_mm     = sl.pixel_spacing_mm
    res.thickness_nominal_mm = sl.slice_thickness_mm

    arr = sl.pixel_array.astype(float)
    ps  = sl.pixel_spacing_mm

    # Centro phantom (utile per il plot)
    try:
        center_rc, _ = find_phantom_center(arr, ps)
        res.phantom_center_rc = center_rc
    except Exception as e:
        print(f"[CTP591] find_phantom_center fallito: {e}")

    # ── PSF ────────────────────────────────────────────────────────────────
    if psf_pins:
        psf = analyze_ctp591_psf(sl, psf_pins)
        if psf:
            res.psf_pins_data    = list(psf_pins)
            res.psf_freq         = psf["freq"]
            res.psf_mtf          = psf["mtf"]
            res.psf_mtf50        = psf["mtf50"]
            res.psf_mtf10        = psf["mtf10"]
            res.psf_mtf02        = psf["mtf02"]
            res.psf_mtf_per_type = psf["per_type"]
            # Test PASS/FAIL
            res.psf_passed = (
                res.psf_mtf50 >= MTF50_TOLERANCE_LP_MM and
                res.psf_mtf10 >= MTF10_TOLERANCE_LP_MM
            )

    # ── Slice thickness ────────────────────────────────────────────────────
    if ramp1_rect and ramp2_rect:
        th = analyze_ctp591_thickness(
            sl, ramp1_rect, ramp2_rect,
            spacing_z_r1_mm=spacing_z_r1_mm,
            spacing_z_r2_mm=spacing_z_r2_mm,
        )
        res.thickness_ramp1_mm    = th.get("ramp1_thickness", 0.0)
        res.thickness_ramp2_mm    = th.get("ramp2_thickness", 0.0)
        res.thickness_measured_mm = th.get("mean_thickness", 0.0)
        res.ramp1_rect_pts        = ramp1_rect
        res.ramp2_rect_pts        = ramp2_rect
        res.ramp_debug            = th

        if res.thickness_nominal_mm > 0:
            res.thickness_delta_pct = (
                (res.thickness_measured_mm - res.thickness_nominal_mm)
                / res.thickness_nominal_mm * 100.0
            )
            # Test PASS/FAIL — usa la regola adattiva del 682
            from .ctp404 import _thickness_tolerance
            tol = _thickness_tolerance(res.thickness_nominal_mm)
            res.thickness_passed = abs(
                res.thickness_measured_mm - res.thickness_nominal_mm
            ) <= tol

    return res


# ==============================================================================
# REPORT PNG
# ==============================================================================

def plot_ctp591(sl, res: Ctp591Results, output_dir: str) -> str:
    """
    Genera report PNG per il CTP591.

    Layout:
      - Pannello sinistro: immagine DICOM con bead pin e rampe sovrapposti
      - Pannello centrale: curva MTF (se PSF disponibile)
      - Pannello destro: profili rampe con picchi e half-max (se thickness)
    """
    arr = sl.pixel_array.astype(float)
    has_psf       = bool(res.psf_pins_data)
    has_thickness = bool(res.ramp1_rect_pts and res.ramp2_rect_pts)

    n_panels = 1 + (1 if has_psf else 0) + (1 if has_thickness else 0)
    fig, axes = plt.subplots(1, n_panels,
                              figsize=(7 * n_panels, 7),
                              facecolor="#0a0f1e")
    if n_panels == 1:
        axes = [axes]

    # ── Pannello 1: immagine ────────────────────────────────────────────────
    ax_img = axes[0]
    ax_img.set_facecolor("#0a0f1e")
    ax_img.imshow(arr, cmap="gray", vmin=-200, vmax=400)

    if has_psf:
        for pin in res.psf_pins_data:
            r, c = pin["rc"]
            ptype = pin.get("type", "bead")
            ax_img.scatter(c, r, s=120, marker="o",
                           edgecolor="#e879f9", facecolor="none", linewidth=2)
            ax_img.text(c + 8, r, f"PSF\n{ptype}",
                        color="#e879f9", fontsize=8, fontweight="bold")

    if has_thickness:
        from matplotlib.patches import Polygon as MplPolygon
        for pts, color, label in [
            (res.ramp1_rect_pts, "#fb923c", "Rampa 1"),
            (res.ramp2_rect_pts, "#22d3ee", "Rampa 2"),
        ]:
            if pts and len(pts) >= 2:
                # pts può essere [(r0,c0),(r1,c1)] (bbox) → conversione a 4 punti
                if len(pts) == 2:
                    (r0, c0), (r1, c1) = pts
                    poly = [(c0, r0), (c1, r0), (c1, r1), (c0, r1)]
                else:
                    poly = [(c, r) for r, c in pts]
                rect = MplPolygon(poly, closed=True, fill=False,
                                  edgecolor=color, linewidth=2, label=label)
                ax_img.add_patch(rect)

    ax_img.set_title("CTP591 — Geometria & Bead", color="white",
                     fontsize=13, pad=10)
    ax_img.axis("off")

    # ── Pannello 2: MTF ─────────────────────────────────────────────────────
    panel_idx = 1
    if has_psf:
        ax_mtf = axes[panel_idx]; panel_idx += 1
        ax_mtf.set_facecolor("#0a0f1e")
        if len(res.psf_freq) > 0:
            ax_mtf.plot(res.psf_freq, res.psf_mtf, "o-",
                        color="#60a5fa", linewidth=2, markersize=4,
                        label="MTF media")
            # Curve per tipo
            for ptype, data in res.psf_mtf_per_type.items():
                ax_mtf.plot(data["freq"], data["mtf"], "--",
                            linewidth=1, alpha=0.6,
                            label=f"{ptype}")
            ax_mtf.axhline(0.5, color="#22c55e", ls="--", lw=1,
                           label="MTF 50%")
            ax_mtf.axhline(0.1, color="#ef4444", ls="--", lw=1,
                           label="MTF 10%")

        ax_mtf.set_xlabel("Frequenza (lp/mm)", color="white", fontsize=11)
        ax_mtf.set_ylabel("MTF", color="white", fontsize=11)
        ax_mtf.set_title(f"MTF50={res.psf_mtf50:.3f} lp/mm  "
                         f"MTF10={res.psf_mtf10:.3f} lp/mm",
                         color="white", fontsize=11)
        ax_mtf.set_ylim(0, 1.05)
        ax_mtf.tick_params(colors="white")
        ax_mtf.grid(True, alpha=0.2, color="white")
        ax_mtf.legend(facecolor="#1e293b", edgecolor="white",
                      labelcolor="white", fontsize=8)

        status = "PASS ✓" if res.psf_passed else "FAIL ✗"
        color  = "#22c55e" if res.psf_passed else "#ef4444"
        ax_mtf.text(0.98, 0.98, status, transform=ax_mtf.transAxes,
                    ha="right", va="top", color=color,
                    fontsize=14, fontweight="bold",
                    bbox=dict(boxstyle="round", facecolor="#1e293b", alpha=0.9))

    # ── Pannello 3: profili thickness ───────────────────────────────────────
    if has_thickness:
        ax_th = axes[panel_idx]
        ax_th.set_facecolor("#0a0f1e")

        for idx, color in [(1, "#fb923c"), (2, "#22d3ee")]:
            prof_key = f"ramp{idx}_profile"
            peaks_key = f"ramp{idx}_peaks"
            half_key  = f"ramp{idx}_half_max"
            if prof_key in res.ramp_debug:
                prof = res.ramp_debug[prof_key]
                ax_th.plot(prof, color=color, linewidth=1.5,
                           label=f"Rampa {idx}")
                if peaks_key in res.ramp_debug:
                    peaks = res.ramp_debug[peaks_key]
                    ax_th.plot(peaks, prof[peaks], "o", color=color,
                               markersize=5)
                if half_key in res.ramp_debug:
                    ax_th.axhline(res.ramp_debug[half_key], color=color,
                                  ls=":", lw=1, alpha=0.7)

        ax_th.set_xlabel("Pixel (asse rampa)", color="white", fontsize=11)
        ax_th.set_ylabel("HU", color="white", fontsize=11)
        title = (f"Spessore: nom={res.thickness_nominal_mm:.2f}mm, "
                 f"mis={res.thickness_measured_mm:.2f}mm "
                 f"(Δ{res.thickness_delta_pct:+.1f}%)")
        ax_th.set_title(title, color="white", fontsize=11)
        ax_th.tick_params(colors="white")
        ax_th.grid(True, alpha=0.2, color="white")
        ax_th.legend(facecolor="#1e293b", edgecolor="white",
                     labelcolor="white", fontsize=9)

        status = "PASS ✓" if res.thickness_passed else "FAIL ✗"
        color  = "#22c55e" if res.thickness_passed else "#ef4444"
        ax_th.text(0.98, 0.98, status, transform=ax_th.transAxes,
                   ha="right", va="top", color=color,
                   fontsize=14, fontweight="bold",
                   bbox=dict(boxstyle="round", facecolor="#1e293b", alpha=0.9))

    plt.tight_layout()
    filename = os.path.join(output_dir, "catphan600_ctp591.png")
    fig.savefig(filename, dpi=150, facecolor="#0a0f1e")
    plt.close(fig)
    print(f"[PLOT] CTP591 salvato: {filename}")
    return filename
