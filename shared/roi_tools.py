"""
shared/roi_tools.py
-------------------
Strumenti ROI universali per entrambi i phantom Catphan.

Estratto da imageTools_minimal.py e ctp682.py
Usabile da catphan600 e catphan700 senza dipendenze incrociate.
"""

import numpy as np


def mass_center(mask: np.ndarray) -> tuple[float, float]:
    """
    Centro di massa di una maschera binaria.
    
    Args:
        mask: Array 2D binario (True/False o 0/1)
        
    Returns:
        (cx, cy): Coordinate centro in pixel
    """
    coords = np.argwhere(mask)
    if len(coords) == 0:
        # Fallback: centro immagine
        return mask.shape[1] // 2, mask.shape[0] // 2
    
    y, x = coords[:, 0], coords[:, 1]
    return float(x.mean()), float(y.mean())


def circle_mask(shape: tuple[int, int], radius: float, center: tuple[float, float]) -> np.ndarray:
    """
    Crea maschera binaria circolare.
    
    Args:
        shape: (rows, cols) shape immagine
        radius: Raggio in pixel
        center: (cx, cy) centro in pixel
        
    Returns:
        Array 2D binario (0/1)
    """
    cx, cy = center
    Y, X = np.ogrid[:shape[0], :shape[1]]
    mask = ((X - cx)**2 + (Y - cy)**2 <= radius**2).astype(int)
    return mask


def circle_indices(shape: tuple[int, int], radius: float, center: tuple[float, float]) -> tuple:
    """
    Indici pixel dentro ROI circolare.
    
    Args:
        shape: (rows, cols) shape immagine
        radius: Raggio in pixel
        center: (cx, cy) centro in pixel
        
    Returns:
        Tuple (row_indices, col_indices) da usare con arr[indices]
    """
    mask = circle_mask(shape, radius, center)
    return np.where(mask)


def measure_roi_mean_std(arr: np.ndarray, center: tuple[float, float], radius: float) -> tuple[float, float]:
    """
    Misura media e std in ROI circolare.
    
    Args:
        arr: Array 2D pixel values
        center: (cx, cy) centro ROI
        radius: Raggio in pixel
        
    Returns:
        (mean, std): Valori medi e deviazione standard
    """
    mask = circle_mask(arr.shape, radius, center)
    vals = arr[mask.astype(bool)]
    
    if vals.size == 0:
        return 0.0, 0.0
    
    return float(np.mean(vals)), float(np.std(vals))


def find_phantom_center_simple(arr: np.ndarray, threshold: float = 0.0) -> tuple[float, float]:
    """
    Trova centro phantom tramite soglia semplice.
    
    Args:
        arr: Array 2D pixel values (HU o gray level)
        threshold: Soglia per binarizzazione (default 0 per HU)
        
    Returns:
        (cx, cy): Centro phantom in pixel
    """
    mask = arr > threshold
    return mass_center(mask)


def rotate_point(point: tuple[float, float], center: tuple[float, float], angle_deg: float) -> tuple[float, float]:
    """
    Ruota un punto attorno a un centro.
    
    Args:
        point: (x, y) punto da ruotare
        center: (cx, cy) centro rotazione
        angle_deg: Angolo in gradi (senso antiorario)
        
    Returns:
        (x_rot, y_rot): Coordinate ruotate
    """
    x, y = point
    cx, cy = center
    angle_rad = np.deg2rad(angle_deg)
    
    # Trasla a origine
    dx = x - cx
    dy = y - cy
    
    # Ruota
    x_rot = dx * np.cos(angle_rad) - dy * np.sin(angle_rad)
    y_rot = dx * np.sin(angle_rad) + dy * np.cos(angle_rad)
    
    # Trasla indietro
    return cx + x_rot, cy + y_rot


def polar_to_cartesian(center: tuple[float, float], angle_deg: float, distance: float) -> tuple[float, float]:
    """
    Converte coordinate polari in cartesiane.
    
    Args:
        center: (cx, cy) centro riferimento
        angle_deg: Angolo in gradi da asse X positivo
        distance: Distanza dal centro
        
    Returns:
        (x, y): Coordinate cartesiane
    """
    cx, cy = center
    angle_rad = np.deg2rad(angle_deg)
    x = cx + distance * np.cos(angle_rad)
    y = cy + distance * np.sin(angle_rad)
    return x, y


def create_annulus_mask(shape: tuple[int, int], center: tuple[float, float], 
                       inner_radius: float, outer_radius: float) -> np.ndarray:
    """
    Crea maschera binaria a forma di anello (annulus).
    
    Args:
        shape: (rows, cols) shape immagine
        center: (cx, cy) centro anello
        inner_radius: Raggio interno
        outer_radius: Raggio esterno
        
    Returns:
        Array 2D binario (0/1)
    """
    cx, cy = center
    Y, X = np.ogrid[:shape[0], :shape[1]]
    dist_sq = (X - cx)**2 + (Y - cy)**2
    
    mask = (dist_sq >= inner_radius**2) & (dist_sq <= outer_radius**2)
    return mask.astype(int)


def measure_contrast_cnr(signal_roi: np.ndarray, background_roi: np.ndarray) -> tuple[float, float]:
    """
    Misura contrasto e CNR tra due ROI.
    
    Args:
        signal_roi: Valori pixel ROI segnale
        background_roi: Valori pixel ROI background
        
    Returns:
        (contrast_pct, cnr): Contrasto percentuale e Contrast-to-Noise Ratio
    """
    if signal_roi.size == 0 or background_roi.size == 0:
        return 0.0, 0.0
    
    mean_s = float(np.mean(signal_roi))
    mean_b = float(np.mean(background_roi))
    std_b = float(np.std(background_roi))
    
    # Contrasto percentuale
    if mean_b != 0:
        contrast_pct = abs(mean_s - mean_b) / abs(mean_b) * 100
    else:
        contrast_pct = 0.0
    
    # CNR
    if std_b > 0:
        cnr = abs(mean_s - mean_b) / std_b
    else:
        cnr = 0.0
    
    return contrast_pct, cnr
