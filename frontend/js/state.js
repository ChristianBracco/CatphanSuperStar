/**
 * state.js — Application state management
 */
"use strict";

const AppState = {
  currentStep: 1,
  phantomModel: "",
  inputDir: "",
  outputDir: "",

  // Slice data
  slices: [],
  thumbnails: [],

  // Module config
  moduleConfig: null,
  moduleOrder: [],
  moduleLabels: {},
  moduleColors: {},

  // Assignments
  assignments: {},       // { module: sliceIndex }
  activeModule: null,    // currently selected module for assignment

  // WL/WW
  wl: null,
  ww: null,

  // Analysis results
  results: {},           // { module: { results, overlay_image } }
  analysisComplete: false,

  // Meta info
  metaInfo: {},

  // DICOM metadata
  dicomMeta: null,

  // Multi-thickness buffer
  thicknessBuffer: [],
  additionalSeriesLoaded: false,
  additionalSeriesMeta: null,

  reset() {
    this.slices = [];
    this.thumbnails = [];
    this.assignments = {};
    this.activeModule = null;
    this.results = {};
    this.analysisComplete = false;
    this.moduleConfig = null;
    this.dicomMeta = null;
    this.thicknessBuffer = [];
    this.additionalSeriesLoaded = false;
    this.additionalSeriesMeta = null;
    this._generatedReportPath = null;
    this._mtMainResults = null;
    this._mtSubSession = false;
  },
};

// Module color presets
const MODULE_COLORS = {
  // Catphan 700
  ctp682: "#e63946",
  ctp714: "#2a9d8f",
  ctp515: "#e9c46a",
  ctp712: "#457b9d",
  // Catphan 600
  ctp404: "#e63946",
  ctp591: "#2a9d8f",
  ctp528: "#f4a261",
  ctp486: "#457b9d",
};

const MODULE_LABELS = {
  // Catphan 700
  ctp682: "CTP682 — Sensitometria",
  ctp714: "CTP714 — Risoluzione",
  ctp515: "CTP515 — Low Contrast",
  ctp712: "CTP712 — Uniformità",
  // Catphan 600
  ctp404: "CTP404 — Sensitometria",
  ctp591: "CTP591 — Slice Thickness",
  ctp528: "CTP528 — Risoluzione",
  ctp486: "CTP486 — Uniformità",
};
