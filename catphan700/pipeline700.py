"""
catphan700/pipeline700.py
-------------------------
Pipeline analisi completa Catphan 700.

Coordina l'analisi dei 4 moduli del Catphan 700:
  - CTP682: Sensitometria + Geometria
  - CTP714: Risoluzione 30 lp (line-pair gauge)
  - CTP515: Low Contrast
  - CTP712: Image Uniformity (acrilico solido)

Struttura speculare a Pipeline600.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

from shared.dicom_loader import DicomSlice, find_slice_at_offset, load_dicom_series


SUPPORTED_MODULES = ["ctp682", "ctp714", "ctp515", "ctp712"]


class Pipeline700:
    """Orchestratore analisi Catphan 700."""

    def __init__(self, slices_or_path):
        if isinstance(slices_or_path, (str, Path)):
            self.input_dir = str(slices_or_path)
            self.slices: List[DicomSlice] = load_dicom_series(self.input_dir)
        else:
            self.input_dir = None
            self.slices = list(slices_or_path)

        self.offsets        = self._load_offsets()
        self.tolerance_mm   = self.offsets.get("tolerance_mm", 2.5)
        self.module_offsets = self.offsets["module_offsets_mm"]
        self.module_order   = self.offsets["module_order"]
        self.results: Dict[str, object] = {}
        self.assigned_slices: Dict[str, DicomSlice] = {}

    def _load_offsets(self) -> dict:
        config = Path(__file__).parent / "config" / "offsets_700.json"
        with open(config, "r", encoding="utf-8") as f:
            return json.load(f)

    # --------------------------------------------------------------
    # ASSEGNAZIONE SLICE
    # --------------------------------------------------------------

    def assign_slices_automatic(self, reference_idx: int = 0) -> Dict[str, DicomSlice]:
        """
        Assegna automaticamente le slice ai moduli partendo da una slice di
        riferimento (presunta CTP682, offset 0). Prova entrambi i segni
        dell'asse z e sceglie quello con più match.
        """
        from shared.assignment_logic import assign_by_offsets

        self.assigned_slices = assign_by_offsets(
            slices            = self.slices,
            reference_idx     = reference_idx,
            module_order      = self.module_order,
            module_offsets_mm = self.module_offsets,
            tolerance_mm      = self.tolerance_mm,
            log_prefix        = "ASSIGN-700",
        )
        return self.assigned_slices

    def assign_slices_manual(self, mapping: Dict[str, int]) -> Dict[str, DicomSlice]:
        assigned: Dict[str, DicomSlice] = {}
        for module, idx in mapping.items():
            if module not in SUPPORTED_MODULES:
                continue
            if not (0 <= idx < len(self.slices)):
                continue
            assigned[module] = self.slices[idx]
        self.assigned_slices = assigned
        return assigned

    # --------------------------------------------------------------
    # ANALISI
    # --------------------------------------------------------------

    def run_full_analysis(self, output_dir: Optional[str] = None,
                            ctp682_kwargs: dict = None,
                            ctp515_kwargs: dict = None) -> Dict[str, object]:
        if not self.assigned_slices:
            raise ValueError("Nessuna slice assegnata.")

        ctp682_kwargs = ctp682_kwargs or {}
        ctp515_kwargs = ctp515_kwargs or {}

        if output_dir:
            Path(output_dir).mkdir(parents=True, exist_ok=True)

        if "ctp682" in self.assigned_slices:
            from catphan700.modules.ctp682 import analyze_ctp682
            self.results["ctp682"] = analyze_ctp682(
                self.assigned_slices["ctp682"], **ctp682_kwargs)

        if "ctp714" in self.assigned_slices:
            from catphan700.modules.ctp714 import analyze_ctp714
            self.results["ctp714"] = analyze_ctp714(self.assigned_slices["ctp714"])

        if "ctp515" in self.assigned_slices:
            # CTP515 è in catphan600/modules: il modulo è identico per i due phantom
            from catphan600.modules.ctp515 import analyze_ctp515
            self.results["ctp515"] = analyze_ctp515(
                self.assigned_slices["ctp515"], **ctp515_kwargs)

        if "ctp712" in self.assigned_slices:
            from catphan700.modules.ctp712 import analyze_ctp712
            self.results["ctp712"] = analyze_ctp712(self.assigned_slices["ctp712"])

        return self.results
