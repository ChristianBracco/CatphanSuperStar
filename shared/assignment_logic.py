"""
shared/assignment_logic.py
--------------------------
Logica di assegnazione automatica slice → moduli per offset z.

Estratto e generalizzato dalle pipeline Catphan 600 e 700.

Il problema risolto qui: l'orientamento di acquisizione (head-first vs
feet-first, supine vs prone) può invertire il senso della progressione z
del phantom. Il manuale Catphan dà gli offset come "positivi" partendo da
CTP404/CTP682, ma a seconda di come è stato acquisito il phantom, dalla
slice di riferimento si può andare in z crescente o decrescente.

Strategia: provare entrambi i segni e scegliere quello che produce più
match entro tolleranza.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from shared.dicom_loader import DicomSlice, find_slice_at_offset


def _try_assignment(slices: List[DicomSlice],
                    reference_idx: int,
                    module_order: List[str],
                    module_offsets_mm: Dict[str, float],
                    reference_module: str,
                    sign: float,
                    tolerance_mm: float) -> Tuple[Dict[str, DicomSlice], int]:
    """
    Tenta l'assegnazione con un dato segno (sign = +1 o -1).

    Ritorna (assigned, num_matches).
    """
    assigned: Dict[str, DicomSlice] = {}

    # Riferimento: sempre la slice scelta dall'utente
    assigned[reference_module] = slices[reference_idx]
    matches = 1

    for module in module_order:
        if module == reference_module:
            continue
        offset = module_offsets_mm.get(module)
        if offset is None:
            continue
        try:
            sl = find_slice_at_offset(
                slices, reference_idx,
                sign * offset,
                tolerance_mm=tolerance_mm,
            )
            assigned[module] = sl
            matches += 1
        except ValueError:
            pass  # modulo non trovato — passiamo al prossimo

    return assigned, matches


def assign_by_offsets(slices: List[DicomSlice],
                      reference_idx: int,
                      module_order: List[str],
                      module_offsets_mm: Dict[str, float],
                      tolerance_mm: float = 2.5,
                      log_prefix: str = "ASSIGN"
                      ) -> Dict[str, DicomSlice]:
    """
    Assegna le slice ai moduli del phantom, partendo da una slice di
    riferimento e provando entrambi i segni dell'asse z.

    Il primo modulo in `module_order` è considerato il riferimento (offset 0).

    Args
    ----
    slices             : lista DicomSlice ordinata per slice_location
    reference_idx      : indice della slice di riferimento
    module_order       : ordine moduli (es. ["ctp404", "ctp591", ...])
    module_offsets_mm  : {module_name: offset_mm} dal manuale phantom
    tolerance_mm       : tolleranza per il matching dell'offset
    log_prefix         : prefisso per i print di log

    Ritorna
    -------
    dict {module_name: DicomSlice} con SOLO i moduli effettivamente trovati
    """
    if reference_idx < 0 or reference_idx >= len(slices):
        raise IndexError(
            f"reference_idx={reference_idx} fuori range (0..{len(slices)-1})"
        )

    if not module_order:
        return {}

    reference_module = module_order[0]

    # Prova entrambi i segni e scegli quello con più match
    pos_assigned, pos_matches = _try_assignment(
        slices, reference_idx, module_order, module_offsets_mm,
        reference_module, +1.0, tolerance_mm,
    )
    neg_assigned, neg_matches = _try_assignment(
        slices, reference_idx, module_order, module_offsets_mm,
        reference_module, -1.0, tolerance_mm,
    )

    if neg_matches > pos_matches:
        chosen, sign_label = neg_assigned, "z-decrescente"
    else:
        # In caso di pareggio, preferisce z-crescente (convenzione manuale)
        chosen, sign_label = pos_assigned, "z-crescente"

    # Log: stampa tutti i moduli trovati e segnala quelli mancanti
    ref = chosen[reference_module]
    print(f"[{log_prefix}] {reference_module}: z={ref.slice_location:.1f}mm  "
          f"(riferimento, direzione {sign_label})")

    for module in module_order:
        if module == reference_module:
            continue
        if module in chosen:
            sl = chosen[module]
            offset = module_offsets_mm.get(module, 0)
            print(f"[{log_prefix}] {module}: z={sl.slice_location:.1f}mm "
                  f"(offset {offset}mm)")
        else:
            print(f"[{log_prefix}] ⚠ {module}: nessuna slice entro tolleranza")

    return chosen
