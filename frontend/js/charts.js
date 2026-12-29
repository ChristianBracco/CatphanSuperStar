/**
 * charts.js — Lightweight inline SVG chart library for Catphan QC results.
 *
 * Renders scientific plots (MTF curves, linearity, NPS, profiles, bar charts)
 * directly as SVG elements in the DOM. No external dependencies.
 */
"use strict";

const Charts = {
  // Default dimensions and colors
  W: 400, H: 250, PAD: { top: 30, right: 20, bottom: 40, left: 55 },
  COLORS: {
    bg: "#0f172a", grid: "rgba(255,255,255,0.1)", axis: "#94a3b8",
    text: "#e2e8f0", title: "#f8fafc",
    blue: "#60a5fa", green: "#22c55e", red: "#ef4444", orange: "#fb923c",
    cyan: "#22d3ee", purple: "#a78bfa", yellow: "#fbbf24", pink: "#f472b6",
  },

  /**
   * Create an SVG element with standard viewBox and dark background.
   */
  _svg(w, h) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    svg.setAttribute("width", "100%");
    svg.style.maxWidth = `${w}px`;
    svg.style.borderRadius = "6px";
    svg.style.background = this.COLORS.bg;
    svg.style.marginTop = "8px";
    return svg;
  },

  _text(svg, x, y, txt, opts = {}) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", "text");
    el.setAttribute("x", x); el.setAttribute("y", y);
    el.setAttribute("fill", opts.fill || this.COLORS.text);
    el.setAttribute("font-size", opts.size || "10");
    el.setAttribute("font-family", "-apple-system, sans-serif");
    if (opts.anchor) el.setAttribute("text-anchor", opts.anchor);
    if (opts.weight) el.setAttribute("font-weight", opts.weight);
    el.textContent = txt;
    svg.appendChild(el);
    return el;
  },

  _line(svg, x1, y1, x2, y2, color, width = 1, dash = "") {
    const el = document.createElementNS("http://www.w3.org/2000/svg", "line");
    el.setAttribute("x1", x1); el.setAttribute("y1", y1);
    el.setAttribute("x2", x2); el.setAttribute("y2", y2);
    el.setAttribute("stroke", color); el.setAttribute("stroke-width", width);
    if (dash) el.setAttribute("stroke-dasharray", dash);
    svg.appendChild(el);
  },

  _polyline(svg, points, color, width = 2, fill = "none") {
    const el = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    el.setAttribute("points", points.map(p => `${p[0]},${p[1]}`).join(" "));
    el.setAttribute("stroke", color); el.setAttribute("stroke-width", width);
    el.setAttribute("fill", fill); el.setAttribute("stroke-linejoin", "round");
    svg.appendChild(el);
  },

  _circle(svg, cx, cy, r, color, fill = "none") {
    const el = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    el.setAttribute("cx", cx); el.setAttribute("cy", cy); el.setAttribute("r", r);
    el.setAttribute("stroke", color); el.setAttribute("fill", fill);
    el.setAttribute("stroke-width", "1.5");
    svg.appendChild(el);
  },

  _rect(svg, x, y, w, h, fill, stroke = "none") {
    const el = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    el.setAttribute("x", x); el.setAttribute("y", y);
    el.setAttribute("width", w); el.setAttribute("height", h);
    el.setAttribute("fill", fill); el.setAttribute("stroke", stroke);
    svg.appendChild(el);
  },

  /**
   * Draw axes, grid, and labels for a standard XY chart.
   */
  _axes(svg, w, h, pad, xLabel, yLabel, title, xRange, yRange, nTicksX = 5, nTicksY = 5) {
    const plotW = w - pad.left - pad.right;
    const plotH = h - pad.top - pad.bottom;

    // Grid lines
    for (let i = 0; i <= nTicksY; i++) {
      const y = pad.top + (plotH * i / nTicksY);
      this._line(svg, pad.left, y, w - pad.right, y, this.COLORS.grid, 0.5);
      const val = yRange[1] - (yRange[1] - yRange[0]) * i / nTicksY;
      this._text(svg, pad.left - 5, y + 3, val.toFixed(yRange[1] > 10 ? 0 : 2),
        { size: "8", anchor: "end", fill: this.COLORS.axis });
    }
    for (let i = 0; i <= nTicksX; i++) {
      const x = pad.left + (plotW * i / nTicksX);
      this._line(svg, x, pad.top, x, h - pad.bottom, this.COLORS.grid, 0.5);
      const val = xRange[0] + (xRange[1] - xRange[0]) * i / nTicksX;
      this._text(svg, x, h - pad.bottom + 12, val.toFixed(xRange[1] > 10 ? 0 : 2),
        { size: "8", anchor: "middle", fill: this.COLORS.axis });
    }

    // Axis lines
    this._line(svg, pad.left, h - pad.bottom, w - pad.right, h - pad.bottom, this.COLORS.axis, 1);
    this._line(svg, pad.left, pad.top, pad.left, h - pad.bottom, this.COLORS.axis, 1);

    // Labels
    if (xLabel) this._text(svg, w / 2, h - 5, xLabel, { size: "9", anchor: "middle" });
    if (yLabel) {
      const yl = document.createElementNS("http://www.w3.org/2000/svg", "text");
      yl.setAttribute("x", 12); yl.setAttribute("y", h / 2);
      yl.setAttribute("fill", this.COLORS.text); yl.setAttribute("font-size", "9");
      yl.setAttribute("text-anchor", "middle");
      yl.setAttribute("transform", `rotate(-90, 12, ${h/2})`);
      yl.textContent = yLabel; svg.appendChild(yl);
    }
    if (title) this._text(svg, w / 2, 14, title, { size: "11", anchor: "middle", weight: "bold", fill: this.COLORS.title });

    return { plotW, plotH, toX: (v) => pad.left + (v - xRange[0]) / (xRange[1] - xRange[0]) * plotW,
             toY: (v) => pad.top + (1 - (v - yRange[0]) / (yRange[1] - yRange[0])) * plotH };
  },

  // ═══════════════════════════════════════════════════════════════════════════
  // PUBLIC CHART FUNCTIONS
  // ═══════════════════════════════════════════════════════════════════════════

  /**
   * MTF curve chart (for CTP404 PSF, CTP591, CTP528, CTP714)
   * data: { freq: number[], mtf: number[], mtf50: number, mtf10: number,
   *          perType?: { [type]: { freq, mtf, mtf_50, mtf_10 } } }
   * opts: { xLabel, yLabel, title, freqUnit }
   */
  mtfChart(data, opts = {}) {
    if (!data || !data.freq || data.freq.length < 2) return null;
    const w = opts.width || this.W;
    const h = opts.height || this.H;
    const pad = this.PAD;
    const svg = this._svg(w, h);

    const freqUnit = opts.freqUnit || "lp/mm";
    const xMax = Math.max(...data.freq) * 1.05;
    const xRange = [0, xMax];
    const yRange = [0, 1.05];
    const title = opts.title || `MTF — MTF50=${(data.mtf50||0).toFixed(3)} ${freqUnit}`;

    const { toX, toY } = this._axes(svg, w, h, pad,
      opts.xLabel || `Frequenza (${freqUnit})`, "MTF", title, xRange, yRange, 5, 5);

    // 50% and 10% reference lines
    this._line(svg, pad.left, toY(0.5), w - pad.right, toY(0.5), this.COLORS.green, 1, "4,3");
    this._line(svg, pad.left, toY(0.1), w - pad.right, toY(0.1), this.COLORS.red, 1, "4,3");
    this._text(svg, w - pad.right + 2, toY(0.5) + 3, "50%", { size: "7", fill: this.COLORS.green });
    this._text(svg, w - pad.right + 2, toY(0.1) + 3, "10%", { size: "7", fill: this.COLORS.red });

    // Per-type curves (dashed)
    const typeColors = {
      "bead_0.28": this.COLORS.pink,
      "bead_0.18": this.COLORS.cyan,
      "wire_0.05": opts.wireColor || this.COLORS.orange,
    };
    if (data.perType) {
      for (const [ptype, td] of Object.entries(data.perType)) {
        if (!td.freq || !td.mtf) continue;
        const pts = [];
        for (let i = 0; i < td.freq.length && i < td.mtf.length; i++) {
          pts.push([toX(td.freq[i]), toY(td.mtf[i])]);
        }
        if (pts.length > 1) {
          const el = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
          el.setAttribute("points", pts.map(p => `${p[0]},${p[1]}`).join(" "));
          el.setAttribute("stroke", typeColors[ptype] || this.COLORS.purple);
          el.setAttribute("stroke-width", "1.5"); el.setAttribute("fill", "none");
          el.setAttribute("stroke-dasharray", "4,2"); el.setAttribute("opacity", "0.7");
          svg.appendChild(el);
        }
      }
    }

    // Main MTF curve (solid)
    const pts = [];
    for (let i = 0; i < data.freq.length && i < data.mtf.length; i++) {
      pts.push([toX(data.freq[i]), toY(data.mtf[i])]);
    }
    if (pts.length > 1) this._polyline(svg, pts, this.COLORS.blue, 2.5);

    // MTF50 marker
    if (data.mtf50 > 0) {
      const mx = toX(data.mtf50), my = toY(0.5);
      this._circle(svg, mx, my, 4, this.COLORS.green, this.COLORS.green);
      this._text(svg, mx, my - 8, data.mtf50.toFixed(3), { size: "8", anchor: "middle", fill: this.COLORS.green });
    }
    // MTF10 marker
    if (data.mtf10 > 0) {
      const mx = toX(data.mtf10), my = toY(0.1);
      this._circle(svg, mx, my, 4, this.COLORS.red, this.COLORS.red);
      this._text(svg, mx, my - 8, data.mtf10.toFixed(3), { size: "8", anchor: "middle", fill: this.COLORS.red });
    }

    return svg;
  },

  /**
   * HU Linearity scatter plot (for CTP404/CTP682)
   * data: { inserts: [{name, mean_val, nominal_hu, std_val, hu_min, hu_max, passed}] }
   */
  linearityChart(data, opts = {}) {
    if (!data || !data.inserts || data.inserts.length === 0) return null;
    const w = opts.width || this.W;
    const h = opts.height || this.H;
    const pad = this.PAD;
    const svg = this._svg(w, h);

    const inserts = data.inserts.filter(i => i.nominal_hu != null);
    if (inserts.length === 0) return null;

    const allVals = inserts.flatMap(i => [i.nominal_hu, i.mean_val]);
    const vMin = Math.min(...allVals) - 80;
    const vMax = Math.max(...allVals) + 80;
    const xRange = [vMin, vMax], yRange = [vMin, vMax];

    const { toX, toY } = this._axes(svg, w, h, pad,
      "HU nominale", "HU misurato", opts.title || "Linearità HU", xRange, yRange, 5, 5);

    // Ideal line y=x
    this._line(svg, toX(vMin), toY(vMin), toX(vMax), toY(vMax), this.COLORS.axis, 1, "4,3");

    // Tolerance band ±40 HU
    if (!opts.materialRanges) {
      const bandPts = [
      `${toX(vMin)},${toY(vMin + 40)}`, `${toX(vMax)},${toY(vMax + 40)}`,
      `${toX(vMax)},${toY(vMax - 40)}`, `${toX(vMin)},${toY(vMin - 40)}`
      ].join(" ");
      const poly = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
      poly.setAttribute("points", bandPts);
      poly.setAttribute("fill", "rgba(34,197,94,0.08)"); poly.setAttribute("stroke", "none");
      svg.appendChild(poly);
    }

    // Data points
    for (const ins of inserts) {
      const x = toX(ins.nominal_hu), y = toY(ins.mean_val);
      const color = ins.passed ? this.COLORS.green : this.COLORS.red;
      this._circle(svg, x, y, 5, color, color);
      // Manual range bar
      if (ins.hu_min != null && ins.hu_max != null) {
        this._line(svg, toX(ins.nominal_hu), toY(ins.hu_min),
                   toX(ins.nominal_hu), toY(ins.hu_max), this.COLORS.orange, 1.5);
      }
      // Label
      this._text(svg, x + 7, y - 2, ins.name, { size: "7", fill: color });
    }

    // R² annotation (top-left corner of plot area)
    if (opts.r2 !== undefined && opts.r2 > 0) {
      this._text(svg, pad.left + 8, pad.top + 14, `R² = ${opts.r2.toFixed(5)}`,
        { size: "10", fill: this.COLORS.cyan, weight: "bold" });
    }

    return svg;
  },

  /**
   * NPS (Noise Power Spectrum) chart (for CTP712/CTP486)
   * data: { freq: number[], nps: number[], nyquist?: number }
   */
  npsChart(data, opts = {}) {
    if (!data || !data.freq || data.freq.length < 2) return null;
    const w = opts.width || this.W;
    const h = opts.height || this.H;
    const pad = this.PAD;
    const svg = this._svg(w, h);

    const xMax = Math.max(...data.freq);
    const yMax = Math.max(...data.nps) * 1.1;
    const xRange = [0, xMax], yRange = [0, yMax];

    const { toX, toY } = this._axes(svg, w, h, pad,
      "Frequenza (lp/mm)", "NPS (HU²·mm²)", opts.title || "NPS Radiale", xRange, yRange, 5, 4);

    // Filled area
    const pts = [[toX(0), toY(0)]];
    for (let i = 0; i < data.freq.length; i++) {
      pts.push([toX(data.freq[i]), toY(data.nps[i])]);
    }
    pts.push([toX(data.freq[data.freq.length - 1]), toY(0)]);
    const fillPoly = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
    fillPoly.setAttribute("points", pts.map(p => `${p[0]},${p[1]}`).join(" "));
    fillPoly.setAttribute("fill", "rgba(96,165,250,0.15)"); fillPoly.setAttribute("stroke", "none");
    svg.appendChild(fillPoly);

    // Line
    const linePts = [];
    for (let i = 0; i < data.freq.length; i++) {
      linePts.push([toX(data.freq[i]), toY(data.nps[i])]);
    }
    this._polyline(svg, linePts, this.COLORS.blue, 2);

    // Nyquist line
    if (data.nyquist) {
      const nx = toX(data.nyquist);
      this._line(svg, nx, pad.top, nx, h - pad.bottom, this.COLORS.red, 1, "3,3");
      this._text(svg, nx + 3, pad.top + 10, `Nyq ${data.nyquist.toFixed(2)}`, { size: "7", fill: this.COLORS.red });
    }

    return svg;
  },

  /**
   * Bar chart for uniformity deviations (CTP712/CTP486)
   * data: { labels: string[], values: number[], tolerance: number }
   */
  deviationBarChart(data, opts = {}) {
    if (!data || !data.labels || data.labels.length === 0) return null;
    const w = opts.width || 300;
    const h = opts.height || 180;
    const pad = { top: 25, right: 15, bottom: 35, left: 45 };
    const svg = this._svg(w, h);

    const maxVal = Math.max(Math.abs(Math.min(...data.values)), Math.abs(Math.max(...data.values)), data.tolerance * 1.5);
    const yRange = [-maxVal, maxVal];
    const plotW = w - pad.left - pad.right;
    const plotH = h - pad.top - pad.bottom;

    // Y axis
    const toY = (v) => pad.top + (1 - (v - yRange[0]) / (yRange[1] - yRange[0])) * plotH;
    this._line(svg, pad.left, toY(0), w - pad.right, toY(0), this.COLORS.axis, 1);

    // Tolerance lines
    this._line(svg, pad.left, toY(data.tolerance), w - pad.right, toY(data.tolerance), this.COLORS.orange, 1, "4,3");
    this._line(svg, pad.left, toY(-data.tolerance), w - pad.right, toY(-data.tolerance), this.COLORS.orange, 1, "4,3");

    // Bars
    const barW = plotW / data.labels.length * 0.6;
    const gap = plotW / data.labels.length;
    for (let i = 0; i < data.labels.length; i++) {
      const x = pad.left + gap * i + (gap - barW) / 2;
      const v = data.values[i];
      const color = Math.abs(v) > data.tolerance ? this.COLORS.red : this.COLORS.green;
      const y0 = toY(0), yv = toY(v);
      const barH = Math.abs(yv - y0);
      this._rect(svg, x, Math.min(y0, yv), barW, barH, color);
      this._text(svg, x + barW / 2, h - pad.bottom + 12, data.labels[i], { size: "8", anchor: "middle" });
      this._text(svg, x + barW / 2, yv + (v >= 0 ? -4 : 12), v.toFixed(1), { size: "7", anchor: "middle", fill: color });
    }

    this._text(svg, w / 2, 12, opts.title || "Deviazioni centro-periferia", { size: "10", anchor: "middle", weight: "bold", fill: this.COLORS.title });
    return svg;
  },

  /**
   * Profile chart (horizontal/vertical profiles for uniformity)
   * data: { profiles: [{values: number[], label: string, color: string}], xMm?: number[], tolerance?: number }
   */
  profileChart(data, opts = {}) {
    if (!data || !data.profiles || data.profiles.length === 0) return null;
    const w = opts.width || this.W;
    const h = opts.height || 200;
    const pad = this.PAD;
    const svg = this._svg(w, h);

    const allVals = data.profiles.flatMap(p => p.values);
    const yMin = Math.min(...allVals) - 5;
    const yMax = Math.max(...allVals) + 5;
    const n = data.profiles[0].values.length;
    const xRange = data.xMm ? [data.xMm[0], data.xMm[data.xMm.length - 1]] : [0, n - 1];
    const yRange = [yMin, yMax];

    const { toX, toY } = this._axes(svg, w, h, pad,
      "Posizione (mm)", "HU", opts.title || "Profili", xRange, yRange, 5, 4);

    for (const prof of data.profiles) {
      const pts = [];
      for (let i = 0; i < prof.values.length; i++) {
        const x = data.xMm ? data.xMm[i] : i;
        pts.push([toX(x), toY(prof.values[i])]);
      }
      this._polyline(svg, pts, prof.color || this.COLORS.blue, 1.5);
    }

    return svg;
  },

  /**
   * CNR vs Diameter chart (for CTP515 low contrast)
   * data: { series: [{label, color, marker, points: [{d_mm, cnr}]}], threshold: number }
   */
  cnrChart(data, opts = {}) {
    if (!data || !data.series || data.series.length === 0) return null;
    const w = opts.width || this.W;
    const h = opts.height || this.H;
    const pad = this.PAD;
    const svg = this._svg(w, h);

    const allD = data.series.flatMap(s => s.points.map(p => p.d_mm));
    const allC = data.series.flatMap(s => s.points.map(p => p.cnr));
    const xRange = [0, Math.max(...allD) * 1.1];
    const yRange = [0, Math.max(...allC, data.threshold * 2) * 1.1];

    const { toX, toY } = this._axes(svg, w, h, pad,
      "Diametro (mm)", "CNR", opts.title || "CNR vs Diametro", xRange, yRange, 6, 5);

    // Threshold line
    this._line(svg, pad.left, toY(data.threshold), w - pad.right, toY(data.threshold),
      this.COLORS.orange, 1.5, "5,3");
    this._text(svg, w - pad.right - 5, toY(data.threshold) - 5, `CNR=${data.threshold}`,
      { size: "7", anchor: "end", fill: this.COLORS.orange });

    // Series
    for (const s of data.series) {
      const pts = s.points.sort((a, b) => a.d_mm - b.d_mm);
      const linePts = pts.map(p => [toX(p.d_mm), toY(p.cnr)]);
      if (linePts.length > 1) this._polyline(svg, linePts, s.color, 1.5);
      for (const p of pts) {
        this._circle(svg, toX(p.d_mm), toY(p.cnr), 3, s.color, p.cnr >= data.threshold ? s.color : "none");
      }
    }

    return svg;
  },
};
