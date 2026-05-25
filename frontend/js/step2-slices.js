/**
 * step2-slices.js — Step 2: Slice selection and module assignment
 */
"use strict";

const Step2 = {
  gridSize: "M",
  gridSizes: { S: 80, M: 120, L: 180, XL: 260 },

  init() {
    // Auto-assign button
    document.getElementById("btn-auto-assign").addEventListener("click", () => this.autoAssign());

    // Reset buttons
    document.getElementById("btn-reset-all").addEventListener("click", () => this.resetAll());
    document.getElementById("btn-reset-active").addEventListener("click", () => this.resetActiveModule());

    // Confirm button
    document.getElementById("btn-confirm-slices").addEventListener("click", () => {
      if (Object.keys(AppState.assignments).length > 0) {
        Step3.setup();
        UI.showStep(3);
      }
    });

    // Refresh thumbnails
    document.getElementById("btn-refresh-thumbs").addEventListener("click", () => this.refreshThumbnails());


// =====================================
// WL / WW LIVE UPDATE
// =====================================

	const wlInput =
		document.getElementById("wl-val");

	const wwInput =
		document.getElementById("ww-val");

	function updateWLWW() {

		AppState.wl =
			Number(wlInput.value);

		AppState.ww =
			Number(wwInput.value);

		console.log(
			"UPDATED WL/WW",
			AppState.wl,
			AppState.ww
		);
	}

	wlInput.addEventListener(
		"input",
		updateWLWW
	);

	wwInput.addEventListener(
		"input",
		updateWLWW
	);

	// init
	updateWLWW();

    // Preset buttons
    document.querySelectorAll(".preset-btn").forEach(btn => {
      btn.addEventListener("click",async () => {
        document.querySelectorAll(".preset-btn").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        const wl = parseFloat(btn.dataset.wl);
        const ww = parseFloat(btn.dataset.ww);
        document.getElementById("wl-val").value = wl;
        document.getElementById("ww-val").value = ww;
		wlInput.value = wl;
		wwInput.value = ww;

		updateWLWW();

		await this.refreshThumbnails();
      });
    });

    // Grid size buttons
    document.querySelectorAll(".size-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".size-btn").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        this.gridSize = btn.dataset.size;
        this.applyGridSize();
      });
    });
  },

  async setup() {
    this.buildModuleLegend();
    this.applyGridSize();
    await this.refreshThumbnails();

    // Try auto-assign
    await this.autoAssign();
  },

  buildModuleLegend() {
    const legend = document.getElementById("module-legend");
    legend.innerHTML = "";

    const modules = AppState.moduleOrder;
    modules.forEach((mod, i) => {
      const color = UI.getModuleColor(mod);
      const label = UI.getModuleLabel(mod);

      const chip = UI.el("div", {
        className: `module-chip ${i === 0 ? "active" : ""}`,
        style: `background: ${color}22; color: ${color};`,
      });

      chip.innerHTML = `
        <span class="dot" style="background: ${color}"></span>
        <span>${label}</span>
        <span class="assigned-badge" id="chip-badge-${mod}">—</span>
      `;

      chip.addEventListener("click", () => {
        document.querySelectorAll(".module-chip").forEach(c => c.classList.remove("active"));
        chip.classList.add("active");
        AppState.activeModule = mod;
        UI.setStatus(`Clicca una slice per assegnare: ${label}`);
      });

      legend.appendChild(chip);
    });

    // Set first module as active
    if (modules.length > 0) {
      AppState.activeModule = modules[0];
    }
  },

  applyGridSize() {
    const minPx = this.gridSizes[this.gridSize] || 120;
    const grid = document.getElementById("slice-grid");
    if (grid) {
      grid.style.gridTemplateColumns = `repeat(auto-fill, minmax(${minPx}px, 1fr))`;
    }
  },

async refreshThumbnails() {

    UI.setStatus(
        `Thumbnail WL=${AppState.wl} WW=${AppState.ww}`
    );

    try {

        console.log(
            "REQUEST THUMBNAILS",
            {
                wl: AppState.wl,
                ww: AppState.ww
            }
        );

        // force refresh cache-busting
        const resp =
            await API.getThumbnails(
                AppState.wl,
                AppState.ww,
                128,
                Date.now()
            );

        console.log(
            "THUMBNAILS RECEIVED",
            resp
        );

        AppState.thumbnails =
            [...resp.thumbnails];

        // clear grid completely
        const grid =
            document.getElementById(
                "slice-grid"
            );

        grid.innerHTML = "";

        // hard redraw
        this.renderGrid();

        UI.setStatus(
            `${AppState.thumbnails.length} thumbnail generate`
        );

    } catch (err) {

        console.error(err);

        UI.setStatus(
            `Errore thumbnail: ${err.message}`
        );
    }
},

  renderGrid() {
    const grid = document.getElementById("slice-grid");
    grid.innerHTML = "";

    AppState.thumbnails.forEach((thumb) => {
      const card = UI.el("div", { className: "slice-card" });

      // Check if this slice is assigned to a module
      let assignedModule = null;
      for (const [mod, idx] of Object.entries(AppState.assignments)) {
        if (idx === thumb.idx) {
          assignedModule = mod;
          break;
        }
      }

      if (assignedModule) {
        const color = UI.getModuleColor(assignedModule);
        card.style.borderColor = color;
        card.classList.add("assigned");
        card.innerHTML = `
          <img src="data:image/png;base64,${thumb.image}" alt="Slice ${thumb.idx}" />
          <div class="module-tag" style="background: ${color}">${assignedModule.replace("ctp", "")}</div>
          <div class="slice-info">
            <span>#${thumb.idx}</span>
            <span>z=${thumb.z}</span>
          </div>
        `;
      } else {
        card.innerHTML = `
          <img src="data:image/png;base64,${thumb.image}" alt="Slice ${thumb.idx}" />
          <div class="slice-info">
            <span>#${thumb.idx}</span>
            <span>z=${thumb.z}</span>
          </div>
        `;
      }

      // Click to assign / right-click to unassign
      card.addEventListener("click", () => {
        if (AppState.activeModule) {
          this.assignSlice(AppState.activeModule, thumb.idx);
        }
      });

      card.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        // Right-click: unassign this slice from whatever module it belongs to
        if (assignedModule) {
          delete AppState.assignments[assignedModule];
          const badge = document.getElementById(`chip-badge-${assignedModule}`);
          if (badge) badge.textContent = "—";
          this.renderGrid();
          UI.setStatus(`Rimosso: ${UI.getModuleLabel(assignedModule)} da slice #${thumb.idx}`);
        }
      });

      grid.appendChild(card);
    });

    this.updateConfirmButton();
  },

  assignSlice(module, idx) {
    // Remove previous assignment of this module
    AppState.assignments[module] = idx;

    // Update badge
    const badge = document.getElementById(`chip-badge-${module}`);
    if (badge) badge.textContent = `#${idx}`;

    // ── AUTO-ASSIGN REMAINING MODULES BY OFFSET ──────────────────────────
    // If this is the reference module (first in order, offset 0), or if
    // no other modules are assigned yet, auto-assign all others using
    // the known z-offsets from the module config.
    const modules = AppState.moduleOrder;
    const referenceModule = modules[0];
    const offsets = AppState.moduleConfig ? AppState.moduleConfig.module_offsets_mm : null;
    const tolerance = AppState.moduleConfig ? (AppState.moduleConfig.tolerance_mm || 2.5) : 2.5;

    if (offsets && module === referenceModule) {
      // This is the reference module — auto-assign all others
      this._autoAssignFromReference(idx, offsets, tolerance);
    } else if (offsets && Object.keys(AppState.assignments).length === 1) {
      // First assignment but not the reference module — still try to
      // compute the reference offset and assign others
      const thisOffset = offsets[module] || 0;
      if (thisOffset !== 0) {
        // Find the reference slice by subtracting this module's offset
        const thisZ = AppState.slices[idx].z;
        const refZ = thisZ - this._bestSign(idx, offsets, module) * thisOffset;
        const refIdx = this._findClosestSliceByZ(refZ, tolerance);
        if (refIdx !== null) {
          AppState.assignments[referenceModule] = refIdx;
          const refBadge = document.getElementById(`chip-badge-${referenceModule}`);
          if (refBadge) refBadge.textContent = `#${refIdx}`;
          this._autoAssignFromReference(refIdx, offsets, tolerance);
        }
      }
    }

    this.renderGrid();
    this._updateAllBadges();

    // Check if all assigned
    const assigned = Object.keys(AppState.assignments).length;
    if (assigned >= modules.length) {
      UI.setStatus(`✓ Tutti i ${assigned} moduli assegnati automaticamente dagli offset!`);
    } else {
      UI.setStatus(`Assegnato ${module} → slice #${idx}. ${assigned}/${modules.length} moduli.`);
    }
  },

  /**
   * Auto-assign all modules from the reference slice using z-offsets.
   * Tries both z-directions (positive and negative) and picks the one
   * that produces more matches.
   */
  _autoAssignFromReference(refIdx, offsets, tolerance) {
    const modules = AppState.moduleOrder;
    const referenceModule = modules[0];
    const refZ = AppState.slices[refIdx].z;

    // Try both signs
    const trySign = (sign) => {
      const result = {};
      let matches = 0;
      for (const mod of modules) {
        if (mod === referenceModule) {
          result[mod] = refIdx;
          matches++;
          continue;
        }
        const offset = offsets[mod] || 0;
        const targetZ = refZ + sign * offset;
        const foundIdx = this._findClosestSliceByZ(targetZ, tolerance);
        if (foundIdx !== null) {
          result[mod] = foundIdx;
          matches++;
        }
      }
      return { result, matches };
    };

    const pos = trySign(+1);
    const neg = trySign(-1);

    // Pick the direction with more matches
    const best = neg.matches > pos.matches ? neg : pos;

    // Apply assignments
    for (const [mod, sliceIdx] of Object.entries(best.result)) {
      AppState.assignments[mod] = sliceIdx;
    }
  },

  /**
   * Determine the best z-sign for a given module assignment.
   */
  _bestSign(idx, offsets, module) {
    const modules = AppState.moduleOrder;
    const thisZ = AppState.slices[idx].z;
    const thisOffset = offsets[module] || 0;

    // Try both directions and see which gives more valid matches
    let posMatches = 0, negMatches = 0;
    for (const mod of modules) {
      const offset = offsets[mod] || 0;
      const relOffset = offset - thisOffset;
      const posTarget = thisZ + relOffset;
      const negTarget = thisZ - relOffset;
      if (this._findClosestSliceByZ(posTarget, 3.0) !== null) posMatches++;
      if (this._findClosestSliceByZ(negTarget, 3.0) !== null) negMatches++;
    }
    return negMatches > posMatches ? -1 : 1;
  },

  /**
   * Find the slice index closest to a target z-location within tolerance.
   */
  _findClosestSliceByZ(targetZ, tolerance) {
    let bestIdx = null;
    let bestDist = Infinity;

    for (const sl of AppState.slices) {
      const dist = Math.abs(sl.z - targetZ);
      if (dist < bestDist) {
        bestDist = dist;
        bestIdx = sl.idx;
      }
    }

    if (bestIdx !== null && bestDist <= tolerance) {
      return bestIdx;
    }
    return null;
  },

  /**
   * Update all module badges from current assignments.
   */
  _updateAllBadges() {
    for (const mod of AppState.moduleOrder) {
      const badge = document.getElementById(`chip-badge-${mod}`);
      if (badge) {
        if (mod in AppState.assignments) {
          badge.textContent = `#${AppState.assignments[mod]}`;
        } else {
          badge.textContent = "—";
        }
      }
    }
  },

  async autoAssign() {
    UI.setStatus("Auto-assegnazione slice…");
    try {
      const resp = await API.assignSlices(0, AppState.phantomModel);
      AppState.assignments = resp.assignments;

      // Update badges
      for (const [mod, idx] of Object.entries(AppState.assignments)) {
        const badge = document.getElementById(`chip-badge-${mod}`);
        if (badge) badge.textContent = `#${idx}`;
      }

      this.renderGrid();
      UI.setStatus(`Auto-assign completato: ${Object.keys(resp.assignments).length} moduli`);
    } catch (err) {
      UI.setStatus(`Auto-assign fallito: ${err.message}. Assegna manualmente.`);
    }
  },

  /**
   * Reset tutte le assegnazioni modulo → slice.
   */
  resetAll() {
    AppState.assignments = {};

    // Reset all badges
    for (const mod of AppState.moduleOrder) {
      const badge = document.getElementById(`chip-badge-${mod}`);
      if (badge) badge.textContent = "—";
    }

    // Reset active module to first
    if (AppState.moduleOrder.length > 0) {
      AppState.activeModule = AppState.moduleOrder[0];
      document.querySelectorAll(".module-chip").forEach((c, i) => {
        c.classList.toggle("active", i === 0);
      });
    }

    this.renderGrid();
    UI.setStatus("Tutte le assegnazioni resettate. Seleziona i moduli.");
  },

  /**
   * Reset solo il modulo attualmente selezionato.
   */
  resetActiveModule() {
    const mod = AppState.activeModule;
    if (!mod) {
      UI.setStatus("Nessun modulo selezionato da resettare.");
      return;
    }

    if (mod in AppState.assignments) {
      delete AppState.assignments[mod];

      // Reset badge
      const badge = document.getElementById(`chip-badge-${mod}`);
      if (badge) badge.textContent = "—";

      this.renderGrid();
      UI.setStatus(`Reset: ${UI.getModuleLabel(mod)} — clicca una slice per riassegnare.`);
    } else {
      UI.setStatus(`${UI.getModuleLabel(mod)} non era assegnato.`);
    }
  },

  updateConfirmButton() {
    const btn = document.getElementById("btn-confirm-slices");
    const assigned = Object.keys(AppState.assignments).length;
    const total = AppState.moduleOrder.length;
    btn.disabled = assigned === 0;
    btn.textContent = `Conferma (${assigned}/${total}) ›`;
  },
};
