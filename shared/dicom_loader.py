# ==============================================================================
# shared/dicom_loader.py
# Loader DICOM UNIVERSALE
# Compatibile:
#   - GE
#   - Siemens
#   - Philips
#   - Canon/Toshiba
#   - Catphan 600
#   - Catphan 700
#   - RGB / grayscale / multiframe
# ==============================================================================

import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# Lazy import
_pydicom = None


def _get_pydicom():
    global _pydicom

    if _pydicom is None:
        import pydicom
        _pydicom = pydicom

    return _pydicom


# ==============================================================================
# SAFE CONVERSION
# ==============================================================================

def _safe_float(v, default=0.0):
    """
    Converte:
      - float
      - int
      - string
      - MultiValue
      - list/tuple
    """

    if v is None:
        return default

    try:

        # pydicom MultiValue
        if hasattr(v, "__iter__") and not isinstance(v, (str, bytes)):

            if len(v) == 0:
                return default

            return float(v[0])

        return float(v)

    except Exception:
        return default


def _safe_str(v, default=""):

    if v is None:
        return default

    try:
        return str(v).strip()
    except Exception:
        return default


# ==============================================================================
# DICOM SLICE
# ==============================================================================

@dataclass
class DicomSlice:

    # ==========================================================
    # DATI PRINCIPALI
    # ==========================================================

    filename: str

    pixel_array: np.ndarray

    slice_location: float

    slice_thickness_mm: float

    pixel_spacing_mm: float

    patient_position: str

    series_description: str

    kvp: float

    ma: float

    exposure_time_ms: float

    is_hu: bool

    # ==========================================================
    # METADATA
    # ==========================================================

    study_date: str = ""

    study_time: str = ""

    manufacturer: str = ""

    model_name: str = ""

    institution_name: str = ""

    station_name: str = ""

    serial_number: str = ""

    operators_name: str = ""

    protocol_name: str = ""

    instance_number: int = 0

    series_instance_uid: str = ""

    reconstruction_kernel: str = ""

    body_part: str = ""

    window_center: float = 0.0

    window_width: float = 0.0

    needs_mirror: bool = False

    rows: int = 0

    cols: int = 0

    # ==========================================================
    # LEGACY PROPERTY
    # ==========================================================

    @property
    def image(self):
        return self.pixel_array

    @property
    def array(self):
        return self.pixel_array

    @property
    def pixel_spacing(self):
        return self.pixel_spacing_mm

    @property
    def pixel_spacing_x(self):
        return self.pixel_spacing_mm

    @property
    def pixel_spacing_y(self):
        return self.pixel_spacing_mm

    @property
    def slice_thickness(self):
        return self.slice_thickness_mm

    @property
    def tube_current(self):
        return self.ma

    @property
    def exposure_time(self):
        return self.exposure_time_ms

    @property
    def model(self):
        return self.model_name

    @property
    def institution(self):
        return self.institution_name

    @property
    def kv(self):
        return self.kvp

    @property
    def current_ma(self):
        return self.ma

    @property
    def exposure_ms(self):
        return self.exposure_time_ms

    @property
    def thickness_mm(self):
        return self.slice_thickness_mm


# ==============================================================================
# ARRAY NORMALIZATION
# ==============================================================================

def _to_2d_array(ds) -> np.ndarray:
    """
    Converte qualsiasi DICOM in array 2D float32.

    Supporta:
      - grayscale
      - RGB
      - multiframe
      - MONOCHROME1
      - secondary capture
    """

    arr = ds.pixel_array

    # RGB / RGBA
    if arr.ndim == 3:

        if arr.shape[-1] in (3, 4):
            arr = arr[:, :, 0]

        else:
            arr = arr[arr.shape[0] // 2]

    # Multiframe
    elif arr.ndim > 3:

        arr = arr[0]

    arr = arr.astype(np.float32)

    # MONOCHROME1 inversion
    photo = _safe_str(
        getattr(ds, "PhotometricInterpretation", "")
    ).upper()

    if photo == "MONOCHROME1":
        arr = arr.max() - arr

    # Rescale
    slope = _safe_float(
        getattr(ds, "RescaleSlope", 1.0),
        1.0
    )

    intercept = _safe_float(
        getattr(ds, "RescaleIntercept", 0.0),
        0.0
    )

    arr = arr * slope + intercept

    return arr


# ==============================================================================
# LOAD SINGLE SLICE
# ==============================================================================

def load_dicom_slice(filepath: str) -> DicomSlice:

    pydicom = _get_pydicom()

    # ==========================================================
    # HEADER FAST READ
    # ==========================================================

    try:

        hdr = pydicom.dcmread(
            filepath,
            stop_before_pixels=True,
            force=True
        )

    except Exception as e:

        raise ValueError(
            f"Header non leggibile: {e}"
        )

    modality = _safe_str(
        getattr(hdr, "Modality", "")
    ).upper()

    # Accetta CT, vuoto, o OT (secondary capture / export)
    if modality not in ("CT", "", "OT"):

        raise ValueError(
            f"Modality non CT: {modality}"
        )

    # ==========================================================
    # FULL READ
    # ==========================================================

    try:

        ds = pydicom.dcmread(
            filepath,
            force=True
        )

    except Exception as e:

        raise ValueError(
            f"Errore lettura completa: {e}"
        )

    # ==========================================================
    # PIXEL ARRAY
    # ==========================================================

    if not hasattr(ds, "PixelData"):

        raise ValueError(
            "Nessun PixelData"
        )

    try:

        arr = _to_2d_array(ds)

    except Exception as e:

        raise ValueError(
            f"Errore pixel_array: {e}"
        )

    # ==========================================================
    # HU DETECTION
    # ==========================================================

    is_hu = bool(
        arr.min() < -200
        or arr.max() > 400
    )

    # ==========================================================
    # GEOMETRIA
    # ==========================================================

    # Slice location robusta
    ipp = getattr(ds, "ImagePositionPatient", None)

    if ipp is not None and len(ipp) >= 3:

        slice_location = _safe_float(ipp[2])

    else:

        slice_location = _safe_float(
            getattr(ds, "SliceLocation", 0.0)
        )

    pixel_spacing = 1.0

    if hasattr(ds, "PixelSpacing"):

        pixel_spacing = _safe_float(
            ds.PixelSpacing,
            1.0
        )

    slice_thickness = _safe_float(
        getattr(ds, "SliceThickness", 0.0)
    )

    patient_position = _safe_str(
        getattr(ds, "PatientPosition", "HFS")
    ).upper()

    # Mirror DISABILITATO
    needs_mirror = False

    # ==========================================================
    # WINDOW
    # ==========================================================

    wc = _safe_float(
        getattr(ds, "WindowCenter", 0.0)
    )

    ww = _safe_float(
        getattr(ds, "WindowWidth", 0.0)
    )

    # ==========================================================
    # RETURN
    # ==========================================================

    return DicomSlice(

        filename=os.path.basename(filepath),

        pixel_array=arr,

        slice_location=slice_location,

        slice_thickness_mm=slice_thickness,

        pixel_spacing_mm=pixel_spacing,

        patient_position=patient_position,

        series_description=_safe_str(
            getattr(ds, "SeriesDescription", "")
        ),

        kvp=_safe_float(
            getattr(ds, "KVP", 0.0)
        ),

        ma=_safe_float(
            getattr(ds, "XRayTubeCurrent", 0.0)
        ),

        exposure_time_ms=_safe_float(
            getattr(ds, "ExposureTime", 0.0)
        ),

        is_hu=is_hu,

        study_date=_safe_str(
            getattr(ds, "StudyDate", "")
        ),

        study_time=_safe_str(
            getattr(ds, "StudyTime", "")
        ),

        manufacturer=_safe_str(
            getattr(ds, "Manufacturer", "")
        ),

        model_name=_safe_str(
            getattr(ds, "ManufacturerModelName", "")
        ),

        institution_name=_safe_str(
            getattr(ds, "InstitutionName", "")
        ),

        station_name=_safe_str(
            getattr(ds, "StationName", "")
        ),

        serial_number=_safe_str(
            getattr(ds, "DeviceSerialNumber", "")
        ),

        operators_name=_safe_str(
            getattr(ds, "OperatorsName", "")
        ),

        protocol_name=_safe_str(
            getattr(ds, "ProtocolName", "")
        ),

        instance_number=int(
            _safe_float(
                getattr(ds, "InstanceNumber", 0)
            )
        ),

        series_instance_uid=_safe_str(
            getattr(ds, "SeriesInstanceUID", "")
        ),

        reconstruction_kernel=_safe_str(
            getattr(ds, "ConvolutionKernel", "")
        ),

        body_part=_safe_str(
            getattr(ds, "BodyPartExamined", "")
        ),

        window_center=wc,

        window_width=ww,

        needs_mirror=needs_mirror,

        rows=arr.shape[0],

        cols=arr.shape[1],
    )


# ==============================================================================
# LOAD SERIES
# ==============================================================================

def load_dicom_series(directory: str,
                      recursive: bool = True) -> list[DicomSlice]:

    if not os.path.isdir(directory):

        raise ValueError(
            f"Directory non valida: {directory}"
        )

    print("")
    print("=" * 70)
    print("[DICOM] Scansione directory")
    print(directory)
    print("=" * 70)

    dicom_files = []

    # ==========================================================
    # SCAN
    # ==========================================================

    if recursive:

        for root, dirs, files in os.walk(directory):

            for f in files:

                if f.startswith("."):
                    continue

                dicom_files.append(
                    os.path.join(root, f)
                )

    else:

        for f in os.listdir(directory):

            path = os.path.join(directory, f)

            if not os.path.isfile(path):
                continue

            dicom_files.append(path)

    print(f"[DICOM] File trovati: {len(dicom_files)}")

    # ==========================================================
    # LOAD
    # ==========================================================

    slices = []

    errors = []

    for i, filepath in enumerate(dicom_files):

        filename = os.path.basename(filepath)

        if i % 20 == 0:
            print(f"[DICOM] {i}/{len(dicom_files)}")

        try:

            sl = load_dicom_slice(filepath)

            slices.append(sl)

            print(
                f"[OK] {filename:40s} "
                f"z={sl.slice_location:8.1f} "
                f"HU[{sl.pixel_array.min():.0f}.."
                f"{sl.pixel_array.max():.0f}]"
            )

        except Exception as e:

            err = f"{filename}: {e}"

            errors.append(err)

            print(f"[SKIP] {err}")

    # ==========================================================
    # VALIDAZIONE
    # ==========================================================

    if not slices:

        msg = (
            f"Nessun DICOM CT valido trovato in:\n"
            f"{directory}"
        )

        if errors:

            msg += "\n\nPrimi errori:\n"

            msg += "\n".join(errors[:15])

        raise ValueError(msg)

    # ==========================================================
    # SORT
    # ==========================================================

    slices.sort(
        key=lambda s: (
            s.slice_location,
            s.instance_number
        )
    )

    # ==========================================================
    # LOG
    # ==========================================================

    print("")
    print("=" * 70)

    print(f"[DICOM] ✓ Slice valide : {len(slices)}")
    print(f"[DICOM] ⚠ Errori       : {len(errors)}")

    print(f"[DICOM] Manufacturer : {slices[0].manufacturer}")
    print(f"[DICOM] Model        : {slices[0].model_name}")

    print(
        f"[DICOM] PixelSpacing : "
        f"{slices[0].pixel_spacing_mm:.4f} mm"
    )

    print(
        f"[DICOM] Thickness    : "
        f"{slices[0].slice_thickness_mm:.2f} mm"
    )

    zmin = slices[0].slice_location
    zmax = slices[-1].slice_location

    print(
        f"[DICOM] Range z      : "
        f"{zmin:.1f} → {zmax:.1f} mm"
    )

    print("=" * 70)
    print("")

    return slices


# ==============================================================================
# UTILS
# ==============================================================================

def filter_slices_by_location(
        slices: list[DicomSlice],
        min_loc: float = None,
        max_loc: float = None
) -> list[DicomSlice]:

    filtered = slices

    if min_loc is not None:
        filtered = [
            s for s in filtered
            if s.slice_location >= min_loc
        ]

    if max_loc is not None:
        filtered = [
            s for s in filtered
            if s.slice_location <= max_loc
        ]

    return filtered


def find_slice_at_offset(
        slices: list[DicomSlice],
        reference_idx: int,
        offset_mm: float,
        tolerance_mm: float = 2.0
) -> DicomSlice:

    ref_location = slices[reference_idx].slice_location

    target = ref_location + offset_mm

    best = None
    best_dist = float("inf")

    for sl in slices:

        d = abs(sl.slice_location - target)

        if d < best_dist:
            best_dist = d
            best = sl

    if best is None or best_dist > tolerance_mm:

        raise ValueError(
            f"Nessuna slice trovata "
            f"offset={offset_mm:.1f}mm "
            f"target={target:.1f}mm"
        )

    return best


def get_series_stats(
        slices: list[DicomSlice]
) -> dict:

    if not slices:
        return {}

    locations = [s.slice_location for s in slices]

    return {

        "n_slices": len(slices),

        "location_min": min(locations),

        "location_max": max(locations),

        "location_range":
            max(locations) - min(locations),

        "pixel_spacing_mm":
            slices[0].pixel_spacing_mm,

        "slice_thickness_mm":
            slices[0].slice_thickness_mm,

        "manufacturer":
            slices[0].manufacturer,

        "model":
            slices[0].model_name,

        "kvp":
            slices[0].kvp,
    }


# ==============================================================================
# SERIES DISCOVERY (scan senza caricare pixel data)
# ==============================================================================

def discover_series(directory: str, recursive: bool = True) -> list[dict]:
    """
    Scansiona una cartella DICOM e ritorna un elenco delle serie trovate,
    raggruppate per SeriesInstanceUID.

    Di default ricorsivo (cerca anche nelle sottocartelle).

    Ritorna una lista di dict con:
      - series_uid: SeriesInstanceUID
      - series_description: SeriesDescription
      - n_slices: numero di file nella serie
      - slice_thickness_mm: spessore strato
      - pixel_spacing_mm: pixel spacing
      - kvp: kVp
      - modality: CT, ecc.
      - manufacturer: produttore
      - model: modello scanner
      - protocol: ProtocolName
      - kernel: ConvolutionKernel
      - location_range: escursione z (mm)
      - files: lista percorsi file (per caricare la serie selezionata)
    """
    pydicom = _get_pydicom()

    if not os.path.isdir(directory):
        raise ValueError(f"Directory non valida: {directory}")

    # Scan file — ricorsivo di default per trovare serie in sottocartelle
    all_files = []
    if recursive:
        for root, dirs, files in os.walk(directory):
            for f in files:
                if not f.startswith("."):
                    all_files.append(os.path.join(root, f))
    else:
        for f in os.listdir(directory):
            path = os.path.join(directory, f)
            if os.path.isfile(path) and not f.startswith("."):
                all_files.append(path)

    # Raggruppa per SeriesInstanceUID leggendo solo gli header
    series_map = {}  # uid -> { meta, files, locations }

    for filepath in all_files:
        try:
            hdr = pydicom.dcmread(filepath, stop_before_pixels=True, force=True)

            # Accetta CT o modality assente (molti DICOM exportati non hanno Modality)
            modality = _safe_str(getattr(hdr, "Modality", "")).upper()
            if modality not in ("CT", "", "OT"):
                continue

            # Verifica minima che sia un'immagine (Rows presente = ha pixel data)
            if not hasattr(hdr, "Rows") and not hasattr(hdr, "Columns"):
                continue

            uid = _safe_str(getattr(hdr, "SeriesInstanceUID", ""))
            if not uid:
                # Fallback: usa SeriesDescription + SliceThickness come chiave
                desc = _safe_str(getattr(hdr, "SeriesDescription", "unknown"))
                thick = _safe_float(getattr(hdr, "SliceThickness", 0.0))
                uid = f"_no_uid_{desc}_{thick:.1f}"

            if uid not in series_map:
                # Prima occorrenza: salva metadati
                ps_raw = getattr(hdr, "PixelSpacing", None)
                ps = _safe_float(ps_raw, 1.0)

                series_map[uid] = {
                    "series_uid": uid,
                    "series_description": _safe_str(getattr(hdr, "SeriesDescription", "")),
                    "slice_thickness_mm": _safe_float(getattr(hdr, "SliceThickness", 0.0)),
                    "pixel_spacing_mm": ps,
                    "kvp": _safe_float(getattr(hdr, "KVP", 0.0)),
                    "modality": modality or "CT",
                    "manufacturer": _safe_str(getattr(hdr, "Manufacturer", "")),
                    "model": _safe_str(getattr(hdr, "ManufacturerModelName", "")),
                    "protocol": _safe_str(getattr(hdr, "ProtocolName", "")),
                    "kernel": _safe_str(getattr(hdr, "ConvolutionKernel", "")),
                    "files": [],
                    "locations": [],
                }

            # Aggiungi file e location
            ipp = getattr(hdr, "ImagePositionPatient", None)
            if ipp is not None and len(ipp) >= 3:
                loc = _safe_float(ipp[2])
            else:
                loc = _safe_float(getattr(hdr, "SliceLocation", 0.0))

            series_map[uid]["files"].append(filepath)
            series_map[uid]["locations"].append(loc)

        except Exception:
            continue

    # Costruisci risultato ordinato per numero di slice (serie più grande prima)
    result = []
    for uid, info in series_map.items():
        n = len(info["files"])
        if n == 0:
            continue
        locs = info["locations"]
        loc_min = min(locs) if locs else 0.0
        loc_max = max(locs) if locs else 0.0
        result.append({
            "series_uid": uid,
            "series_description": info["series_description"],
            "n_slices": n,
            "slice_thickness_mm": info["slice_thickness_mm"],
            "pixel_spacing_mm": info["pixel_spacing_mm"],
            "kvp": info["kvp"],
            "modality": info["modality"],
            "manufacturer": info["manufacturer"],
            "model": info["model"],
            "protocol": info["protocol"],
            "kernel": info["kernel"],
            "location_range": round(loc_max - loc_min, 1),
            "location_min": round(loc_min, 1),
            "location_max": round(loc_max, 1),
            "files": info["files"],
        })

    # Ordina: più slice prima (la spirale è tipicamente la più numerosa)
    result.sort(key=lambda s: s["n_slices"], reverse=True)

    print(f"[DICOM] Trovate {len(result)} serie in {directory}")
    for i, s in enumerate(result):
        print(f"  [{i}] {s['series_description']:30s} "
              f"N={s['n_slices']:3d}  th={s['slice_thickness_mm']:.1f}mm  "
              f"z=[{s['location_min']:.0f}..{s['location_max']:.0f}]  "
              f"kernel={s['kernel']}")

    return result


def load_dicom_series_by_files(filepaths: list[str]) -> list[DicomSlice]:
    """
    Carica una serie DICOM da una lista esplicita di percorsi file.
    Usato dopo discover_series per caricare solo la serie selezionata.
    """
    slices = []
    errors = []

    for i, filepath in enumerate(filepaths):
        filename = os.path.basename(filepath)
        try:
            sl = load_dicom_slice(filepath)
            slices.append(sl)
        except Exception as e:
            errors.append(f"{filename}: {e}")

    if not slices:
        msg = "Nessun DICOM valido nei file forniti."
        if errors:
            msg += "\n" + "\n".join(errors[:10])
        raise ValueError(msg)

    slices.sort(key=lambda s: (s.slice_location, s.instance_number))

    print(f"[DICOM] Caricati {len(slices)} slice dalla serie selezionata")
    return slices