"""
catphan600/pipeline600.py
-------------------------
Pipeline analisi completa Catphan 600.

Coordina l'analisi dei 5 moduli del Catphan 600:
  - CTP404: Sensitometria (7 inserti) + Pixel Spacing + Slice Thickness
            (4 wire ramps a 23°)
  - CTP591: PSF/MTF da bead pin + Slice Thickness fine (bead ramps)
  - CTP528: MTF da line-pair gauge (1-21 lp/cm)
  - CTP515: Low Contrast (supra-slice + sub-slice)
  - CTP486: Image Uniformity + Noise

ZERO dipendenze da Catphan 700 — tutto il codice è auto-contenuto in catphan600/.

Uso:
    from catphan600.pipeline600 import Pipeline600
    pipeline = Pipeline600(slices)
    pipeline.assign_slices_automatic(reference_idx=0)
    results = pipeline.run_full_analysis(output_dir="./report")
"""

import json
import sys
from pathlib import Path
from typing import List, Dict, Optional

# Import shared utilities (modulo condiviso esistente nel progetto principale)
sys.path.append(str(Path(__file__).parent.parent))
from shared.dicom_loader import DicomSlice, find_slice_at_offset


# ==============================================================================
# COSTANTI
# ==============================================================================

# Lista dei moduli supportati nell'ordine di analisi
SUPPORTED_MODULES = ["ctp404", "ctp591", "ctp528", "ctp515", "ctp486"]


# ==============================================================================
# PIPELINE
# ==============================================================================

class Pipeline600:
    """Orchestratore analisi Catphan 600."""

    def __init__(self, slices_or_path):
        """
        Args
        ----
        slices_or_path : una di queste due opzioni:
            - List[DicomSlice]   : lista di slice già caricate, ordinate per location
            - str | Path         : directory contenente DICOM da caricare

        In caso di stringa/Path, le slice vengono caricate al volo via
        shared.dicom_loader.load_dicom_series.
        Se è preferibile rinviare il caricamento (es. l'utente vuole popolare
        manualmente self.slices in un secondo momento, come fa
        integrated_notebook), passare una lista vuota [] e poi assegnare
        self.pipeline.slices = ...
        """
        if isinstance(slices_or_path, (str, Path)):
            from shared.dicom_loader import load_dicom_series
            self.input_dir = str(slices_or_path)
            self.slices: List[DicomSlice] = load_dicom_series(self.input_dir)
        else:
            self.input_dir = None
            self.slices: List[DicomSlice] = list(slices_or_path)

        self.offsets: dict                 = self._load_offsets()
        self.tolerance_mm: float           = self.offsets.get("tolerance_mm", 2.5)
        self.module_offsets: dict          = self.offsets["module_offsets_mm"]
        self.module_order: list            = self.offsets["module_order"]
        self.results: Dict[str, object]    = {}
        self.assigned_slices: Dict[str, DicomSlice] = {}

    # --------------------------------------------------------------------------
    # CONFIG
    # --------------------------------------------------------------------------

    def _load_offsets(self) -> dict:
        """Carica gli offset moduli da config/offsets_600.json."""
        config_path = Path(__file__).parent / "config" / "offsets_600.json"
        with open(config_path, "r", encoding="utf-8") as f:
            return json.load(f)

    # --------------------------------------------------------------------------
    # ASSEGNAZIONE SLICE → MODULI
    # --------------------------------------------------------------------------

    def assign_slices_automatic(self, reference_idx: int = 0) -> Dict[str, DicomSlice]:
        """
        Assegna automaticamente le slice DICOM ai moduli a partire da una slice
        di riferimento (presunta CTP404, offset 0).

        Prova entrambi i segni dell'asse z (head-first vs feet-first) e sceglie
        quello che produce più match entro tolleranza.

        Args
        ----
        reference_idx : indice della slice CTP404 (z=0 nel sistema di offset)

        Ritorna
        -------
        dict {module_name: DicomSlice}
        """
        from shared.assignment_logic import assign_by_offsets

        self.assigned_slices = assign_by_offsets(
            slices            = self.slices,
            reference_idx     = reference_idx,
            module_order      = self.module_order,
            module_offsets_mm = self.module_offsets,
            tolerance_mm      = self.tolerance_mm,
            log_prefix        = "ASSIGN-600",
        )
        return self.assigned_slices

    def assign_slices_manual(self, mapping: Dict[str, int]) -> Dict[str, DicomSlice]:
        """
        Assegnazione manuale: l'utente specifica esplicitamente l'indice di
        ogni modulo (utile quando il rilevamento automatico fallisce o quando
        i moduli non sono allineati agli offset standard).

        Args
        ----
        mapping : dict {"ctp404": idx404, "ctp591": idx591, ...}

        Ritorna
        -------
        dict {module_name: DicomSlice}
        """
        assigned: Dict[str, DicomSlice] = {}
        for module, idx in mapping.items():
            if module not in SUPPORTED_MODULES:
                print(f"[ASSIGN] ⚠ Modulo sconosciuto ignorato: {module}")
                continue
            if not (0 <= idx < len(self.slices)):
                print(f"[ASSIGN] ⚠ {module}: idx={idx} fuori range")
                continue
            assigned[module] = self.slices[idx]
            print(f"[ASSIGN] {module}: z={self.slices[idx].slice_location:.1f}mm "
                  f"(idx {idx} — manuale)")

        self.assigned_slices = assigned
        return assigned

    # --------------------------------------------------------------------------
    # ANALISI
    # --------------------------------------------------------------------------

    def run_full_analysis(self,
                           output_dir: Optional[str] = None,
                           ctp404_kwargs: dict = None,
                           ctp591_kwargs: dict = None,
                           ctp515_kwargs: dict = None) -> Dict[str, object]:
        """
        Esegue l'analisi di tutti i moduli assegnati.

        Args
        ----
        output_dir    : se fornito, salva i PNG di report di ogni modulo qui
        ctp404_kwargs : kwargs aggiuntivi per analyze_ctp404 (es. positions=...)
        ctp591_kwargs : kwargs aggiuntivi per analyze_ctp591 (psf_pins, ramp1_rect, ...)
        ctp515_kwargs : kwargs aggiuntivi per analyze_ctp515 (es. center_override=...)

        Ritorna
        -------
        dict {module_name: results_object}
        """
        if not self.assigned_slices:
            raise ValueError(
                "Nessuna slice assegnata. Chiamare prima assign_slices_automatic() "
                "o assign_slices_manual()."
            )

        ctp404_kwargs = ctp404_kwargs or {}
        ctp591_kwargs = ctp591_kwargs or {}
        ctp515_kwargs = ctp515_kwargs or {}

        if output_dir:
            Path(output_dir).mkdir(parents=True, exist_ok=True)

        print("\n" + "=" * 70)
        print("  ANALISI CATPHAN 600 — Pipeline Completa")
        print("=" * 70 + "\n")

        # ── CTP404 ──────────────────────────────────────────────────────────
        if "ctp404" in self.assigned_slices:
            print("[1/5] CTP404 — Sensitometria + Pixel Spacing + Thickness ramps")
            from catphan600.modules.ctp404 import analyze_ctp404, plot_ctp404
            sl = self.assigned_slices["ctp404"]
            res = analyze_ctp404(sl, **ctp404_kwargs)
            self.results["ctp404"] = res
            if output_dir:
                plot_ctp404(sl, res, output_dir)
            print(f"      ✓ R²={getattr(res, 'linearity_r2', 0):.4f}  "
                  f"inserti={len(getattr(res, 'inserts', []))}")

        # ── CTP591 ──────────────────────────────────────────────────────────
        if "ctp591" in self.assigned_slices:
            print("\n[2/5] CTP591 — PSF/MTF da bead + Thickness fine")
            from catphan600.modules.ctp591 import analyze_ctp591, plot_ctp591
            sl = self.assigned_slices["ctp591"]
            res = analyze_ctp591(sl, **ctp591_kwargs)
            self.results["ctp591"] = res
            if output_dir:
                plot_ctp591(sl, res, output_dir)
            if res.psf_mtf50:
                print(f"      ✓ MTF50={res.psf_mtf50:.3f} lp/mm  "
                      f"MTF10={res.psf_mtf10:.3f} lp/mm")
            if res.thickness_measured_mm:
                print(f"      ✓ Spessore: nom={res.thickness_nominal_mm:.2f}mm "
                      f"mis={res.thickness_measured_mm:.2f}mm "
                      f"({res.thickness_delta_pct:+.1f}%)")
            if not ctp591_kwargs:
                print("      ⚠ Nessun pin/rampa fornito — usare interactive_viewer "
                      "o passare ctp591_kwargs={'psf_pins':..., 'ramp1_rect':..., 'ramp2_rect':...}")

        # ── CTP528 ──────────────────────────────────────────────────────────
        if "ctp528" in self.assigned_slices:
            print("\n[3/5] CTP528 — MTF da line-pair gauge (1-21 lp/cm)")
            from catphan600.modules.ctp528 import analyze_ctp528, plot_ctp528
            sl = self.assigned_slices["ctp528"]
            res = analyze_ctp528(sl)
            self.results["ctp528"] = res
            if output_dir:
                plot_ctp528(sl, res, output_dir)
            print(f"      ✓ Gauge analizzati: {len(getattr(res, 'gauges', []))}  "
                  "(lanciare interactive_viewer per tracciare le ROI)")

        # ── CTP515 ──────────────────────────────────────────────────────────
        if "ctp515" in self.assigned_slices:
            print("\n[4/5] CTP515 — Low Contrast")
            from catphan600.modules.ctp515 import analyze_ctp515, plot_ctp515
            sl = self.assigned_slices["ctp515"]
            res = analyze_ctp515(sl, **ctp515_kwargs)
            self.results["ctp515"] = res
            if output_dir:
                plot_ctp515(sl, res, output_dir)
            print(f"      ✓ ROI auto: {len(getattr(res, 'rois', []))}")

        # ── CTP486 ──────────────────────────────────────────────────────────
        if "ctp486" in self.assigned_slices:
            print("\n[5/5] CTP486 — Image Uniformity")
            from catphan600.modules.ctp486 import analyze_ctp486, plot_ctp486
            sl = self.assigned_slices["ctp486"]
            res = analyze_ctp486(sl)
            self.results["ctp486"] = res
            if output_dir:
                plot_ctp486(sl, res, output_dir)
            ui = getattr(res, "uniformity_index", None)
            if ui is not None:
                print(f"      ✓ Uniformity Index: {ui:.2f} HU")

        print("\n" + "=" * 70)
        print("  ANALISI COMPLETATA")
        print("=" * 70 + "\n")
        return self.results

    # --------------------------------------------------------------------------
    # REPORT / DB (TODO — adattare le funzioni esistenti del 700)
    # --------------------------------------------------------------------------

    def generate_html_report(self, output_dir: str,
                              meta_info: dict = None) -> str:
        """
        Genera un report HTML unificato dei 5 moduli.

        TODO: adattare il template HTML del 700 per i nomi moduli del 600.
        """
        out = Path(output_dir) / "catphan600_report.html"
        print(f"[REPORT] HTML report (TODO): {out}")
        return str(out)

    def save_to_database(self, meta_info: dict) -> int:
        """
        Salva i risultati nel database SQLite del progetto QC.

        TODO: estendere lo schema db_client per supportare i moduli del 600.
        """
        print("[DB] Salvataggio (TODO): adattare db_client per Catphan 600")
        return 0


# ==============================================================================
# USAGE EXAMPLE
# ==============================================================================

if __name__ == "__main__":
    """Esempio di uso minimale (richiede shared.dicom_loader e dataset DICOM)."""
    from shared.dicom_loader import load_dicom_series
    from shared.phantom_detection import detect_phantom_model

    dicom_dir = (
        "//srv-omto.mauriziano.it/omto_online2/FisicaSanitaria/"
        "Area_FisicaSan/Christian/CatPhanGithub/CatPha600SanLuigi"
    )

    print("Caricamento DICOM...")
    slices = load_dicom_series(dicom_dir)

    print("Rilevamento modello phantom...")
    phantom = detect_phantom_model(slices)
    print(f"Rilevato: {phantom}")

    if phantom != "Catphan 600":
        print(f"⚠ Phantom rilevato è {phantom}, non Catphan 600!")
        sys.exit(1)

    pipeline = Pipeline600(slices)
    pipeline.assign_slices_automatic(reference_idx=0)
    results = pipeline.run_full_analysis(output_dir="./catphan600_report")

    print(f"\nRisultati: {list(results.keys())}")
