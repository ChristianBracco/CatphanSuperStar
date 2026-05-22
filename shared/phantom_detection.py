"""
shared/phantom_detection.py
---------------------------
Rilevamento automatico tipo phantom (Catphan 600 vs 700).

VERSIONE CORRETTA - Fix algoritmo rilevamento.
"""

import numpy as np
from typing import List
from .dicom_loader import DicomSlice
from .roi_tools import find_phantom_center_simple, circle_mask


def detect_phantom_model(slices: List[DicomSlice]) -> str:
    """
    Rileva automaticamente il modello Catphan dalla serie DICOM.
    
    Criteri di rilevamento:
    1. Series Description DICOM
    2. Range slice location (600: ~200-210mm, 700: ~190-200mm)
    3. Geometria ROI sensitometria (CTP763 vs CTP682)
    4. Pattern HU caratteristico (Teflon presente solo in 700)
    
    Args:
        slices: Lista slice DICOM ordinate
        
    Returns:
        "Catphan 600" o "Catphan 700"
        
    Raises:
        ValueError: Se rilevamento fallisce
    """
    if not slices:
        raise ValueError("Lista slice vuota")
    
    scores = {"Catphan 600": 0, "Catphan 700": 0}
    
    # =========================================================================
    # CRITERIO 1: Series Description
    # =========================================================================
    series_desc = slices[0].series_description.lower()
    
    if "catphan" in series_desc:
        if "600" in series_desc:
            scores["Catphan 600"] += 3
            print("[DETECT] Series Description contiene '600' (+3 pt)")
        elif "700" in series_desc:
            scores["Catphan 700"] += 3
            print("[DETECT] Series Description contiene '700' (+3 pt)")
    
    # =========================================================================
    # CRITERIO 2: Range Slice Location (FIXED!)
    # =========================================================================
    locations = [s.slice_location for s in slices]
    loc_range = max(locations) - min(locations)
    
    # Catphan 600: moduli a 0, 70, 110, 160mm → range tipico ~200-210mm
    # Catphan 700: moduli a 0, 40, 80, 160mm → range tipico ~190-200mm
    
    if loc_range > 200:
        scores["Catphan 600"] += 3  # Score aumentato
        print(f"[DETECT] Range location {loc_range:.1f}mm > 200mm (+3 pt Catphan 600)")
    else:
        scores["Catphan 700"] += 2
        print(f"[DETECT] Range location {loc_range:.1f}mm <= 200mm (+2 pt Catphan 700)")
    
    # =========================================================================
    # CRITERIO 3: Geometria ROI Sensitometria
    # =========================================================================
    sens_slice = slices[0]
    
    try:
        geometry_score = _analyze_sensitometry_geometry(sens_slice)
        scores["Catphan 600"] += geometry_score["600"]
        scores["Catphan 700"] += geometry_score["700"]
        print(f"[DETECT] Analisi geometria ROI: 600={geometry_score['600']}, 700={geometry_score['700']}")
    except Exception as e:
        print(f"[DETECT] ⚠ Analisi geometria fallita: {e}")
    
    # =========================================================================
    # CRITERIO 4: Pattern HU - Teflon (FIXED!)
    # =========================================================================
    try:
        hu_score = _analyze_hu_pattern(sens_slice)
        scores["Catphan 600"] += hu_score["600"]
        scores["Catphan 700"] += hu_score["700"]
        print(f"[DETECT] Analisi pattern HU: 600={hu_score['600']}, 700={hu_score['700']}")
    except Exception as e:
        print(f"[DETECT] ⚠ Analisi HU fallita: {e}")
    
    # =========================================================================
    # DECISIONE FINALE
    # =========================================================================
    print(f"\n[DETECT] Punteggi finali: {scores}")
    
    if scores["Catphan 600"] > scores["Catphan 700"]:
        detected = "Catphan 600"
    elif scores["Catphan 700"] > scores["Catphan 600"]:
        detected = "Catphan 700"
    else:
        # Pareggio: usa range location come tie-breaker
        detected = "Catphan 600" if loc_range > 200 else "Catphan 700"
        print(f"[DETECT] ⚠ Pareggio, tie-breaker su range: {detected}")
    
    print(f"[DETECT] ✓ Rilevato: {detected}\n")
    return detected


def _analyze_sensitometry_geometry(sl: DicomSlice) -> dict:
    """
    Analizza geometria ROI sensitometria.
    CTP763 (600): 6 inserti, CTP682 (700): 7 inserti + Teflon
    """
    arr = sl.pixel_array
    ps = sl.pixel_spacing_mm
    
    cx, cy = find_phantom_center_simple(arr, threshold=0.0)
    roi_radius_px = int(5.0 / ps)
    
    # Distanze tipiche
    dist_px_700 = 40.0 / ps
    dist_px_600 = 38.0 / ps
    
    angles = np.linspace(0, 360, 12, endpoint=False)
    
    high_density_700 = 0
    high_density_600 = 0
    
    for angle in angles:
        angle_rad = np.deg2rad(angle)
        
        x_700 = cx + dist_px_700 * np.cos(angle_rad)
        y_700 = cy + dist_px_700 * np.sin(angle_rad)
        mask_700 = circle_mask(arr.shape, roi_radius_px, (x_700, y_700))
        mean_hu_700 = np.mean(arr[mask_700.astype(bool)])
        
        x_600 = cx + dist_px_600 * np.cos(angle_rad)
        y_600 = cy + dist_px_600 * np.sin(angle_rad)
        mask_600 = circle_mask(arr.shape, roi_radius_px, (x_600, y_600))
        mean_hu_600 = np.mean(arr[mask_600.astype(bool)])
        
        if mean_hu_700 > 50:
            high_density_700 += 1
        if mean_hu_600 > 50:
            high_density_600 += 1
    
    score_700 = min(2, high_density_700 // 2)
    score_600 = min(2, high_density_600 // 2)
    
    return {"600": score_600, "700": score_700}


def _analyze_hu_pattern(sl: DicomSlice) -> dict:
    """
    Analizza pattern HU caratteristici.
    Teflon (>900 HU) presente SOLO in CTP682 (Catphan 700).
    """
    arr = sl.pixel_array
    
    # Conta pixel ad altissima densità (Teflon ~990 HU)
    teflon_pixels = np.sum(arr > 900)
    
    if teflon_pixels > 100:
        # Teflon trovato → Catphan 700
        return {"600": 0, "700": 4}
    else:
        # NO Teflon → Catphan 600
        return {"600": 3, "700": 0}


def validate_phantom_model(slices: List[DicomSlice], expected_model: str) -> bool:
    """Valida che le slice corrispondano al modello atteso."""
    try:
        detected = detect_phantom_model(slices)
        return detected == expected_model
    except:
        return False


def get_expected_module_offsets(phantom_model: str) -> dict:
    """
    Ritorna offset moduli attesi per il phantom.
    
    Args:
        phantom_model: "Catphan 600" o "Catphan 700"
        
    Returns:
        Dict {module_name: offset_mm}
    """
    if phantom_model == "Catphan 600":
        return {
            "ctp763": 0,      # Sensitometria
            "ctp591": 70,     # Slice Thickness
            "ctp764": 110,    # MTF
            "ctp486": 160,    # Uniformità
        }
    elif phantom_model == "Catphan 700":
        return {
            "ctp682": 0,      # Sensitometria
            "ctp714": 40,     # MTF
            "ctp515": 80,     # Low Contrast
            "ctp712": 160,    # Uniformità
        }
    else:
        raise ValueError(f"Modello phantom non riconosciuto: {phantom_model}")
