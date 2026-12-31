/**
 * ui.js — UI utility functions
 */
"use strict";

const UI = {
  /**
   * Show a specific step panel
   */
  showStep(n) {
    document.querySelectorAll(".step-panel").forEach(p => p.classList.remove("active"));
    const panel = document.getElementById(`step-${n}`);
    if (panel) panel.classList.add("active");

    document.querySelectorAll(".step-btn").forEach(btn => {
      const s = parseInt(btn.dataset.step);
      btn.classList.remove("active", "done");
      if (s === n) btn.classList.add("active");
      else if (s < n) btn.classList.add("done");
    });

    AppState.currentStep = n;
  },

  /**
   * Set status bar message
   */
  setStatus(msg) {
    const el = document.getElementById("status-msg");
    if (el) el.textContent = msg;
  },

  /**
   * Update API status badge
   */
  setApiStatus(ok, version) {
    const badge = document.getElementById("api-status");
    if (!badge) return;
    if (ok) {
      badge.textContent = version ? `API ${version} ✓` : "API ✓";
      badge.className = "badge badge-ok";
    } else {
      badge.textContent = "API ✗";
      badge.className = "badge badge-red";
    }
  },

  /**
   * Update phantom badge
   */
  setPhantomBadge(model) {
    const badge = document.getElementById("phantom-badge");
    if (badge) badge.textContent = model || "—";
  },

  /**
   * Show/hide element
   */
  show(el) {
    if (typeof el === "string") el = document.getElementById(el);
    if (el) el.classList.remove("hidden");
  },

  hide(el) {
    if (typeof el === "string") el = document.getElementById(el);
    if (el) el.classList.add("hidden");
  },

  /**
   * Format number
   */
  fmt(v, decimals = 2) {
    if (v === null || v === undefined) return "–";
    const n = parseFloat(v);
    if (isNaN(n)) return "–";
    return n.toFixed(decimals);
  },

  fmtHuRangeDelta(roi) {
    let delta = roi.delta_to_range_hu;
    const measured = roi.mean_val ?? roi.mean_hu;
    if (delta === undefined && roi.passed != null && Number.isFinite(measured)
        && Number.isFinite(roi.hu_min) && Number.isFinite(roi.hu_max)) {
      delta = measured - Math.min(roi.hu_max, Math.max(roi.hu_min, measured));
      if (delta === 0 && roi.passed === false) return "≈0";
    }
    if (!Number.isFinite(delta)) return "—";
    if (delta === 0) return "0";
    if (Math.abs(delta) < 0.005) return delta > 0 ? ">0" : "<0";
    return `${delta > 0 ? "+" : ""}${this.fmt(delta, Math.abs(delta) < 0.1 ? 2 : 1)}`;
  },

  huRangeStatus(passed) {
    if (passed == null) return '<span class="text-muted">—</span>';
    return passed
      ? '<span class="pass">Nel range</span>'
      : '<span class="fail">Fuori range</span>';
  },

  huProfileLabel(profile) {
    if (profile === "autoqa") return "AutoQA Plus";
    if (profile === "manual") return "Manuale Catphan 700";
    return "Riferimento registrato";
  },

  /**
   * Pass/Fail icon
   */
  passIcon(passed) {
    if (passed === null || passed === undefined) return '<span class="text-muted">–</span>';
    return passed
      ? '<span class="pass">✓ Pass</span>'
      : '<span class="fail">✗ Fail</span>';
  },

  /**
   * Create element helper
   */
  el(tag, attrs = {}, children = []) {
    const elem = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "className") elem.className = v;
      else if (k === "innerHTML") elem.innerHTML = v;
      else if (k === "textContent") elem.textContent = v;
      else if (k.startsWith("on")) elem.addEventListener(k.slice(2).toLowerCase(), v);
      else elem.setAttribute(k, v);
    }
    for (const child of children) {
      if (typeof child === "string") elem.appendChild(document.createTextNode(child));
      else if (child) elem.appendChild(child);
    }
    return elem;
  },

  /**
   * Get module color
   */
  getModuleColor(module) {
    if (AppState.moduleConfig && AppState.moduleConfig.module_colors) {
      return AppState.moduleConfig.module_colors[module] || MODULE_COLORS[module] || "#64748b";
    }
    return MODULE_COLORS[module] || "#64748b";
  },

  /**
   * Get module label
   */
  getModuleLabel(module) {
    if (AppState.moduleConfig && AppState.moduleConfig.module_labels) {
      return AppState.moduleConfig.module_labels[module] || MODULE_LABELS[module] || module;
    }
    return MODULE_LABELS[module] || module;
  },
};
