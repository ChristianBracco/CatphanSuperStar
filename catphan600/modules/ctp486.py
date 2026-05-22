"""
CTP486 wrapper → riuso diretto CTP712 (Catphan 700)
"""

from catphan700.modules import ctp712 as _ctp712

# Costanti richieste dalla GUI
UNIFORMITY_TOLERANCE = _ctp712.UNIFORMITY_TOLERANCE
ROI_RADIUS_MM        = _ctp712.ROI_RADIUS_MM
ROI_DIST_MM          = 70.0   # override Catphan 600

# Alias risultati
Ctp486Results = _ctp712.Ctp712Results


def analyze_ctp486(*args, **kwargs):
    return _ctp712.analyze_ctp712(*args, **kwargs)


def plot_ctp486(*args, **kwargs):
    return _ctp712.plot_ctp712(*args, **kwargs)