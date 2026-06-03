# ============================================================
# merge_dicom_reconstructions.py
# ------------------------------------------------------------
# Ricostruisce automaticamente una struttura DICOM pulita
# separando:
#
#   - ricostruzioni
#   - spessori slice
#   - kernel
#   - MPR
#   - lung / bone / soft
#   - PET / CT
#
# Anche quando il CT GE mette tutto nella stessa serie.
#
# ============================================================
#
# REQUISITI
#
# pip install pydicom
#
# ============================================================
#
# USO
#
# python merge_dicom_reconstructions.py
#
# ============================================================

import os
import shutil
from pathlib import Path
from collections import defaultdict

import pydicom


# ============================================================
# CONFIG
# ============================================================

INPUT_FOLDER = r"D:\TC_VENARIA\A"

OUTPUT_FOLDER = r"D:\TC_VENARIA\A\DICOM_SORTED"

# True = sposta
# False = copia
MOVE_FILES = False

# evita duplicati SOP
SKIP_DUPLICATES = True


# ============================================================
# UTILS
# ============================================================

def safe(text):

    if text is None:
        return "UNKNOWN"

    text = str(text)

    invalid = '<>:"/\\|?*'

    for c in invalid:
        text = text.replace(c, "_")

    text = text.strip()

    if text == "":
        text = "EMPTY"

    return text


def is_dicom(path):

    try:

        with open(path, "rb") as f:

            f.seek(128)

            return f.read(4) == b"DICM"

    except:

        return False


def read_tag(ds, tag, default="UNKNOWN"):

    try:
        return getattr(ds, tag)

    except:
        return default


# ============================================================
# MAIN
# ============================================================

print("\n================================================")
print(" SCANSIONE DICOM")
print("================================================\n")

# struttura gruppi
dicom_groups = defaultdict(list)

# evita duplicati
seen_sop = set()

total_files = 0

# ============================================================
# SCANSIONE FILE
# ============================================================

for root, dirs, files in os.walk(INPUT_FOLDER):

    for file in files:

        filepath = os.path.join(root, file)

        try:

            # ------------------------------------------------
            # CHECK DICOM
            # ------------------------------------------------

            if not is_dicom(filepath):
                continue

            ds = pydicom.dcmread(
                filepath,
                stop_before_pixels=True,
                force=True
            )

            # ------------------------------------------------
            # SOP DUPLICATI
            # ------------------------------------------------

            sop_uid = str(
                read_tag(ds, "SOPInstanceUID", "")
            )

            if SKIP_DUPLICATES:

                if sop_uid in seen_sop:
                    continue

                seen_sop.add(sop_uid)

            # ------------------------------------------------
            # TAG PRINCIPALI
            # ------------------------------------------------

            patient_name = safe(
                read_tag(ds, "PatientName", "UNKNOWN_PATIENT")
            )

            study_uid = safe(
                read_tag(ds, "StudyInstanceUID", "UNKNOWN_STUDY")
            )

            series_uid = safe(
                read_tag(ds, "SeriesInstanceUID", "UNKNOWN_SERIES")
            )

            modality = safe(
                read_tag(ds, "Modality", "UNK")
            )

            series_number = safe(
                read_tag(ds, "SeriesNumber", "0")
            )

            series_description = safe(
                read_tag(ds, "SeriesDescription", "NO_DESCRIPTION")
            )

            # ------------------------------------------------
            # PARAMETRI RICOSTRUZIONE
            # ------------------------------------------------

            slice_thickness = safe(
                read_tag(ds, "SliceThickness", "UNK")
            )

            kernel = safe(
                read_tag(ds, "ConvolutionKernel", "NO_KERNEL")
            )

            recon_diameter = safe(
                read_tag(ds, "ReconstructionDiameter", "UNK")
            )

            image_type = safe(
                "_".join(
                    read_tag(ds, "ImageType", ["UNK"])
                )
            )

            pixel_spacing = safe(
                str(
                    read_tag(ds, "PixelSpacing", "UNK")
                )
            )

            # ------------------------------------------------
            # CARTELLA SERIE
            # ------------------------------------------------

            series_folder = (
                f"{modality}"
                f"_SERIES_{series_number}"
                f"_{series_description}"
                f"_THK_{slice_thickness}mm"
                f"_KERNEL_{kernel}"
            )

            # ------------------------------------------------
            # CHIAVE OMOGENEA
            # ------------------------------------------------

            key = (

                patient_name,
                study_uid,

                # serie originale
                series_uid,

                # parametri ricostruzione
                slice_thickness,
                kernel,
                image_type,
                pixel_spacing,
                recon_diameter,

                # nome finale
                series_folder
            )

            dicom_groups[key].append(filepath)

            total_files += 1

        except Exception as e:

            print(f"[ERRORE] {filepath}")
            print(e)

# ============================================================
# REPORT
# ============================================================

print("\n================================================")
print(f"DICOM trovati : {total_files}")
print(f"Gruppi creati : {len(dicom_groups)}")
print("================================================\n")

# ============================================================
# CREAZIONE OUTPUT
# ============================================================

for key, file_list in dicom_groups.items():

    (
        patient_name,
        study_uid,
        series_uid,
        slice_thickness,
        kernel,
        image_type,
        pixel_spacing,
        recon_diameter,
        series_folder
    ) = key

    # --------------------------------------------------------
    # OUTPUT
    # --------------------------------------------------------

    out_dir = os.path.join(
        OUTPUT_FOLDER,
        patient_name,
        study_uid,
        series_folder
    )

    os.makedirs(out_dir, exist_ok=True)

    # --------------------------------------------------------
    # LOG
    # --------------------------------------------------------

    print("------------------------------------------------")
    print(f"PAZIENTE       : {patient_name}")
    print(f"SERIE          : {series_folder}")
    print(f"SLICE THICKNESS: {slice_thickness}")
    print(f"KERNEL         : {kernel}")
    print(f"IMAGE TYPE     : {image_type}")
    print(f"PIXEL SPACING  : {pixel_spacing}")
    print(f"FILES          : {len(file_list)}")
    print("------------------------------------------------")

    # --------------------------------------------------------
    # ORDINA INSTANCE NUMBER
    # --------------------------------------------------------

    sortable = []

    for path in file_list:

        try:

            ds = pydicom.dcmread(
                path,
                stop_before_pixels=True,
                force=True
            )

            instance_number = int(
                read_tag(ds, "InstanceNumber", 0)
            )

            sortable.append(
                (instance_number, path)
            )

        except:

            sortable.append(
                (0, path)
            )

    sortable.sort(key=lambda x: x[0])

    # --------------------------------------------------------
    # COPIA / MOVE
    # --------------------------------------------------------

    for idx, (_, src) in enumerate(sortable, start=1):

        ext = Path(src).suffix

        if ext == "":
            ext = ".dcm"

        dst_name = f"{idx:05d}{ext}"

        dst = os.path.join(
            out_dir,
            dst_name
        )

        try:

            if MOVE_FILES:
                shutil.move(src, dst)

            else:
                shutil.copy2(src, dst)

        except Exception as e:

            print(f"[ERRORE COPIA] {src}")
            print(e)

# ============================================================
# FINE
# ============================================================

print("\n================================================")
print(" COMPLETATO ")
print("================================================\n")