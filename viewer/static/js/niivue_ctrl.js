/** NiiVue 0.69.0 controller for Compare (3-pane synced) and polished 3D Quad views. */

import { WINDOW_PRESETS } from "./state.js";

// Colour-blind-safe diverging blue (sCT < pCT) -> white (0) -> red (sCT > pCT).
// Index 0..2 map outside-body sentinel voxels to alpha 0 (transparent).
const DIVERGING_STOPS = [
  { pos: 0, r: 0, g: 0, b: 0, a: 0 },
  { pos: 2, r: 33, g: 102, b: 172, a: 0 },
  { pos: 3, r: 33, g: 102, b: 172, a: 255 },
  { pos: 66, r: 103, g: 169, b: 207, a: 255 },
  { pos: 129, r: 247, g: 247, b: 247, a: 255 },
  { pos: 192, r: 239, g: 138, b: 98, a: 255 },
  { pos: 255, r: 178, g: 24, b: 43, a: 255 },
];

const DIVERGING_CMAP = {
  I: DIVERGING_STOPS.map((s) => s.pos),
  R: DIVERGING_STOPS.map((s) => s.r),
  G: DIVERGING_STOPS.map((s) => s.g),
  B: DIVERGING_STOPS.map((s) => s.b),
  A: DIVERGING_STOPS.map((s) => s.a),
};

const ROI_OUTLINE_CMAP = {
  I: [0, 127, 128, 255],
  R: [0, 0, 37, 37],
  G: [0, 0, 84, 84],
  B: [0, 0, 176, 176],
  A: [0, 0, 255, 255],
};

// Linear diagnostic grayscale on 2D slices (which ignore alpha), paired with a
// translucent 3D glass ramp so air/lungs vanish and ribs/soft tissue frame interior errors.
const CT_GHOST_CMAP = {
  I: [0, 56, 128, 196, 255],
  R: [0, 56, 128, 196, 255],
  G: [0, 56, 128, 196, 255],
  B: [0, 56, 128, 196, 255],
  A: [0, 0, 2, 11, 30],
};

// Smooth-feathered dual-polarity overlays for 3D Quad mode (index 0 transparent).
// Gradual alpha ramp avoids jagged binary edges around the HU threshold boundary.
const DIFF_POS_CMAP = {
  I: [0, 1, 36, 128, 255],
  R: [0, 245, 242, 224, 178],
  G: [0, 165, 146, 86, 24],
  B: [0, 128, 108, 66, 43],
  A: [0, 64, 168, 232, 255],
};

const DIFF_NEG_CMAP = {
  I: [0, 1, 36, 128, 255],
  R: [0, 140, 108, 60, 33],
  G: [0, 195, 174, 134, 102],
  B: [0, 225, 212, 192, 172],
  A: [0, 64, 168, 232, 255],
};

// NiiVue 0.69.0 colormapType 2: transparent below |cal_min| (hard deadzone cutoff).
const COLORMAP_TRANSPARENT_BELOW_MIN = 2;

const CROSSHAIR_RGBA = [37 / 255, 84 / 255, 176 / 255, 1.0];
const AIR_SENTINEL = -32000;

function detectWebGL() {
  const probe = document.createElement("canvas");
  const gl = probe.getContext("webgl2");
  if (!gl) return { supported: false, software: false };
  const dbg = gl.getExtension("WEBGL_debug_renderer_info");
  const renderer = dbg ? String(gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) || "") : "";
  const software = /swiftshader|llvmpipe|software|basic render driver/i.test(renderer);
  gl.getExtension("WEBGL_lose_context")?.loseContext();
  return { supported: true, software };
}

function planeToSliceType(plane) {
  const { SLICE_TYPE } = window.niivue;
  if (plane === "coronal") return SLICE_TYPE.CORONAL;
  if (plane === "sagittal") return SLICE_TYPE.SAGITTAL;
  return SLICE_TYPE.AXIAL;
}

function resolveWindow(viewerState) {
  if (viewerState.windowPreset === "custom") return viewerState.customWindow;
  const preset = WINDOW_PRESETS[viewerState.windowPreset] || WINDOW_PRESETS.soft;
  return [preset.min, preset.max];
}

function sampleDivergingRgb(t) {
  const pos = 3 + Math.max(0, Math.min(1, t)) * 252;
  const stops = DIVERGING_STOPS.slice(2);
  for (let i = 0; i < stops.length - 1; i += 1) {
    const a = stops[i];
    const b = stops[i + 1];
    if (pos >= a.pos && pos <= b.pos) {
      const f = (pos - a.pos) / Math.max(1, b.pos - a.pos);
      return [
        Math.round(a.r + f * (b.r - a.r)),
        Math.round(a.g + f * (b.g - a.g)),
        Math.round(a.b + f * (b.b - a.b)),
      ];
    }
  }
  const last = stops[stops.length - 1];
  return [last.r, last.g, last.b];
}

/**
 * Paint the HU difference colorbar onto *canvas*.
 * @param {HTMLCanvasElement | null} canvas
 * @param {{ rangeHu?: number, thresholdHu?: number }} [options] Quad layout only:
 *   differences smaller than *thresholdHu* (on a ±*rangeHu* scale) are painted
 *   dark, matching the hidden voxels in the 3D overlay.
 */
export function drawColorbar(canvas, options = {}) {
  if (!canvas) return;
  const width = canvas.clientWidth || 240;
  const height = 8;
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const rangeHu = Number(options.rangeHu || 0);
  const thresholdHu = Number(options.thresholdHu || 0);
  const showDeadzone = rangeHu > 0 && thresholdHu > 0;

  const img = ctx.createImageData(width, height);
  for (let x = 0; x < width; x += 1) {
    const t = x / Math.max(1, width - 1);
    const hu = (t * 2 - 1) * rangeHu;
    const [r, g, b] =
      showDeadzone && Math.abs(hu) < thresholdHu
        ? [28, 25, 23]
        : sampleDivergingRgb(t);
    for (let y = 0; y < height; y += 1) {
      const idx = (y * width + x) * 4;
      img.data[idx] = r;
      img.data[idx + 1] = g;
      img.data[idx + 2] = b;
      img.data[idx + 3] = 255;
    }
  }
  ctx.putImageData(img, 0, 0);
}

function maskDifferenceArray(rawDiff, maskData, rangeHu) {
  const out = new Int16Array(rawDiff.length);
  for (let i = 0; i < rawDiff.length; i += 1) {
    if (!maskData[i]) {
      out[i] = AIR_SENTINEL;
    } else {
      const v = rawDiff[i];
      out[i] = v < -rangeHu ? -rangeHu : v > rangeHu ? rangeHu : v;
    }
  }
  return out;
}

function zeroMaskDifferenceArray(rawDiff, maskData) {
  const out = new Int16Array(rawDiff.length);
  for (let i = 0; i < rawDiff.length; i += 1) {
    out[i] = maskData[i] ? rawDiff[i] : 0;
  }
  return out;
}

function paintRoiWireframe(outlineVol, contextGrid) {
  const dims = outlineVol.hdr?.dims;
  const minN = contextGrid?.roi_min_norm;
  const maxN = contextGrid?.roi_max_norm;
  if (!dims || !minN || !maxN) return;

  const nx = dims[1];
  const ny = dims[2];
  const nz = dims[3];
  outlineVol.img.fill(0);

  const clamp = (v, n) => Math.max(0, Math.min(n - 1, Math.round(v * (n - 1))));
  const x0 = clamp(minN[0], nx);
  const x1 = clamp(maxN[0], nx);
  const y0 = clamp(minN[1], ny);
  const y1 = clamp(maxN[1], ny);
  const z0 = clamp(minN[2], nz);
  const z1 = clamp(maxN[2], nz);

  const put = (x, y, z) => {
    outlineVol.img[x + y * nx + z * nx * ny] = 255;
  };
  for (let x = x0; x <= x1; x += 1) {
    put(x, y0, z0); put(x, y1, z0); put(x, y0, z1); put(x, y1, z1);
  }
  for (let y = y0; y <= y1; y += 1) {
    put(x0, y, z0); put(x1, y, z0); put(x0, y, z1); put(x1, y, z1);
  }
  for (let z = z0; z <= z1; z += 1) {
    put(x0, y0, z); put(x1, y0, z); put(x0, y1, z); put(x1, y1, z);
  }
}

/**
 * Owns the NiiVue instances for one case: the three synced Compare panes or the
 * single 3D Quad canvas. Setter methods are safe before `loadCase` finishes;
 * they no-op until volumes exist.
 */
export class NiiVueController {
  /**
   * @param {{ compareCanvases: Array<HTMLCanvasElement | null>, quadCanvas: HTMLCanvasElement | null }} elements
   * @param {object} callbacks onStatus, onSliceChange, onWindowDragged, onZoomChange, onPanDragging.
   */
  constructor(elements, callbacks) {
    this.elements = elements;
    this.callbacks = callbacks;
    this.instances = [];
    this.cleanups = [];
    this.buffers = null;
    this.meta = null;
    this.rawRef = null;
    this.rawEval = null;
    this.rawDiff = null;
    this.rawDiffInts = null;
    this.maskInts = null;
    this.ctVolumes = [];
    this.diffVolumes = [];
    this.currentLayout = "compare";
    this.panMode = false;
    this.syncing = false;
    this.destroyed = false;
    this.webgl = detectWebGL();
  }

  getCapability() {
    return this.webgl;
  }

  async loadCase(meta, buffers, viewerState) {
    this.meta = meta;
    this.buffers = buffers;
    if (!this.webgl.supported) return;

    const { NVImage } = window.niivue;
    const decode = (name, buf) =>
      NVImage.loadFromUrl({ url: name, name, buffer: buf.slice(0) });

    this.rawRef = await decode("reference.nii.gz", buffers.reference);
    this.rawEval = await decode("evaluated.nii.gz", buffers.evaluated);
    this.rawDiff = await decode("difference.nii.gz", buffers.difference);
    const maskVol = await decode("mask.nii.gz", buffers.mask);

    for (const vol of [this.rawRef, this.rawEval, this.rawDiff]) {
      vol.calculateRAS();
      vol.dims = vol.dimsRAS;
    }
    this.rawDiffInts = new Int16Array(this.rawDiff.img);
    this.maskInts = maskVol.img;

    await this.rebuild(viewerState);
  }

  destroyInstances() {
    for (const fn of this.cleanups) fn();
    this.cleanups = [];
    for (const nv of this.instances) {
      try {
        nv.otherNV = [];
        nv.gl?.getExtension("WEBGL_lose_context")?.loseContext();
      } catch {
        // Ignore teardown errors during rapid view switching.
      }
    }
    this.instances = [];
    this.ctVolumes = [];
    this.diffVolumes = [];
  }

  destroy() {
    this.destroyed = true;
    this.destroyInstances();
  }

  resize() {
    requestAnimationFrame(() => {
      if (this.destroyed) return;
      for (const nv of this.instances) {
        try {
          if (typeof nv.resizeListener === "function") {
            nv.resizeListener();
          } else {
            nv.drawScene();
          }
        } catch {
          // Ignore transient resize errors.
        }
      }
    });
  }

  async _createInstance(canvas, opts = {}) {
    const { Niivue, DRAG_MODE, SHOW_RENDER } = window.niivue;
    const nv = new Niivue({
      backColor: [0, 0, 0, 1],
      crosshairColor: CROSSHAIR_RGBA,
      crosshairWidth: 1,
      fontMinPx: 0,
      fontSizeScaling: 0,
      isColorbar: false,
      isRadiologicalConvention: true,
      isNearestInterpolation: false,
      show3Dcrosshair: Boolean(opts.show3Dcrosshair),
      multiplanarShowRender: opts.showRender ?? SHOW_RENDER.NEVER,
      dragMode: DRAG_MODE.contrast,
      logging: false,
      ...(opts.extra || {}),
    });
    nv.addColormap("sct_diverging", DIVERGING_CMAP);
    nv.addColormap("sct_roi_outline", ROI_OUTLINE_CMAP);
    nv.addColormap("sct_ct_ghost", CT_GHOST_CMAP);
    nv.addColormap("sct_pos", DIFF_POS_CMAP);
    nv.addColormap("sct_neg", DIFF_NEG_CMAP);
    await nv.attachToCanvas(canvas);
    return nv;
  }

  _makeVol(name, buffer, opts = {}) {
    return window.niivue.NVImage.loadFromUrl({
      url: name,
      name,
      buffer: buffer.slice(0),
      ...opts,
    });
  }

  async _makeCompareDiffVol(rangeHu) {
    const vol = await this._makeVol("difference.nii.gz", this.buffers.difference, {
      colormap: "sct_diverging",
      opacity: 1.0,
      trustCalMinMax: false,
    });
    vol.img.set(maskDifferenceArray(this.rawDiffInts, this.maskInts, rangeHu));
    vol.cal_min = (-rangeHu * 129) / 126;
    vol.cal_max = rangeHu;
    vol.colormapType = 0;
    return vol;
  }

  async _makeQuadDiffVol(rangeHu, thresholdHu, opacity = 0.65) {
    const effThresh = Math.min(Math.max(0, thresholdHu), Math.max(0, rangeHu - 10));
    const vol = await this._makeVol("difference.nii.gz", this.buffers.difference, {
      colormap: "sct_pos",
      colormapNegative: "sct_neg",
      opacity,
      trustCalMinMax: false,
    });
    vol.img.set(zeroMaskDifferenceArray(this.rawDiffInts, this.maskInts));
    vol.cal_min = effThresh;
    vol.cal_max = rangeHu;
    vol.cal_minNeg = -rangeHu;
    vol.cal_maxNeg = -effThresh;
    vol.colormapType = COLORMAP_TRANSPARENT_BELOW_MIN;
    return vol;
  }

  async rebuild(viewerState) {
    if (this.destroyed || !this.buffers || !this.webgl.supported) return;
    this.destroyInstances();
    this.currentLayout = viewerState.layout;

    const [winMin, winMax] = resolveWindow(viewerState);
    if (viewerState.layout === "compare") {
      await this._buildCompare(viewerState, winMin, winMax);
    } else {
      await this._buildQuad(viewerState, winMin, winMax);
    }
  }

  async _buildCompare(viewerState, winMin, winMax) {
    const canvases = this.elements.compareCanvases;
    if (!canvases || canvases.length < 3 || canvases.some((c) => !c)) return;
    const sliceType = planeToSliceType(viewerState.plane);

    const nvRef = await this._createInstance(canvases[0]);
    const nvEval = await this._createInstance(canvases[1]);
    const nvDiff = await this._createInstance(canvases[2]);
    this.instances = [nvRef, nvEval, nvDiff];

    if (viewerState.contextOn && this.buffers.context) {
      const ctxVol = await this._makeVol("context.nii.gz", this.buffers.context, {
        colormap: "gray",
        cal_min: winMin,
        cal_max: winMax,
        trustCalMinMax: false,
      });
      const outline = await this._makeVol("roi_outline.nii.gz", this.buffers.context, {
        colormap: "sct_roi_outline",
        cal_min: 0,
        cal_max: 255,
        opacity: 0.9,
        trustCalMinMax: false,
      });
      paintRoiWireframe(outline, this.meta?.context_grid);
      nvRef.addVolume(ctxVol);
      nvRef.addVolume(outline);
      this.ctVolumes.push(ctxVol);
    } else {
      const refVol = await this._makeVol("reference.nii.gz", this.buffers.reference, {
        colormap: "gray",
        cal_min: winMin,
        cal_max: winMax,
        trustCalMinMax: false,
      });
      nvRef.addVolume(refVol);
      this.ctVolumes.push(refVol);
    }

    const evalVol = await this._makeVol("evaluated.nii.gz", this.buffers.evaluated, {
      colormap: "gray",
      cal_min: winMin,
      cal_max: winMax,
      trustCalMinMax: false,
    });
    nvEval.addVolume(evalVol);
    this.ctVolumes.push(evalVol);

    const diffVol = await this._makeCompareDiffVol(viewerState.diffRange);
    nvDiff.addVolume(diffVol);
    this.diffVolumes.push(diffVol);

    for (const nv of this.instances) {
      nv.setSliceType(sliceType);
      nv.setSliceMM(true);
      nv.scene.crosshairPos = [0.5, 0.5, 0.5];
      nv.scene.pan2Dxyzmm = [0, 0, 0, 1];
      nv.drawScene();
    }
    this.panMode = viewerState.dragMode === "pan";
    const initZoom = Math.max(1.0, Number(viewerState.zoom || 1.0));
    if (initZoom > 1.001) {
      this.applyZoom(initZoom);
    }

    if (viewerState.contextOn && this.buffers.context && nvEval.volumes[0]) {
      const centerMm = nvEval.frac2mm([0.5, 0.5, 0.5]);
      nvRef.scene.crosshairPos = nvRef.mm2frac(centerMm);
      nvRef.drawScene();
    }

    nvRef.broadcastTo([nvEval, nvDiff], { "2d": true, "3d": false, crosshair: true, zoomPan: true });
    nvEval.broadcastTo([nvRef, nvDiff], { "2d": true, "3d": false, crosshair: true, zoomPan: true });
    nvDiff.broadcastTo([nvRef, nvEval], { "2d": true, "3d": false, crosshair: true, zoomPan: true });

    this.instances.forEach((nv, idx) => {
      nv.onLocationChange = () => {
        if (this.syncing) return;
        this.syncing = true;
        try {
          const mm = nv.frac2mm(nv.scene.crosshairPos);
          for (const other of this.instances) {
            if (other !== nv && other.volumes.length > 0) {
              other.scene.crosshairPos = other.mm2frac(mm);
              other.scene.pan2Dxyzmm = [...nv.scene.pan2Dxyzmm];
              other.drawScene();
            }
          }
          this._emitCrosshair(nv, viewerState.plane);
        } finally {
          this.syncing = false;
        }
      };

      const canvas = canvases[idx];
      const onMove = (evt) => this._handleHover(nv, evt, viewerState.plane);
      const onUp = () => {
        if (idx < 2 && nv.volumes[0]) this._syncWindow(nv.volumes[0]);
      };
      canvas.addEventListener("mousemove", onMove);
      canvas.addEventListener("mouseup", onUp);
      this.cleanups.push(() => {
        canvas.removeEventListener("mousemove", onMove);
        canvas.removeEventListener("mouseup", onUp);
      });
      this._attachZoomPanHandlers(nv, canvas);
    });

    this._emitCrosshair(nvEval, viewerState.plane);
  }

  async _buildQuad(viewerState, winMin, winMax) {
    const canvas = this.elements.quadCanvas;
    if (!canvas) return;
    const { SHOW_RENDER, SLICE_TYPE } = window.niivue;
    const showRender = viewerState.enable3D ? SHOW_RENDER.ALWAYS : SHOW_RENDER.NEVER;

    const nv = await this._createInstance(canvas, {
      show3Dcrosshair: viewerState.enable3D,
      showRender,
      extra: {
        // Second-order gradients + balanced volumetric overlay blend reduce 3D blockiness.
        gradientOrder: 2,
        renderOverlayBlend: 0.62,
        multiplanarPadPixels: 4,
        clipPlaneColor: [0.15, 0.33, 0.69, 0.28],
      },
    });
    this.instances = [nv];

    if (viewerState.contextOn && this.buffers.context) {
      const ctxVol = await this._makeVol("context.nii.gz", this.buffers.context, {
        colormap: "sct_ct_ghost",
        cal_min: winMin,
        cal_max: winMax,
        trustCalMinMax: false,
      });
      const outline = await this._makeVol("roi_outline.nii.gz", this.buffers.context, {
        colormap: "sct_roi_outline",
        cal_min: 0,
        cal_max: 255,
        opacity: 0.9,
        trustCalMinMax: false,
      });
      paintRoiWireframe(outline, this.meta?.context_grid);
      nv.addVolume(ctxVol);
      nv.addVolume(outline);
      this.ctVolumes.push(ctxVol);
    } else {
      const baseName = viewerState.quadBase === "evaluated" ? "evaluated.nii.gz" : "reference.nii.gz";
      const baseBuf = viewerState.quadBase === "evaluated" ? this.buffers.evaluated : this.buffers.reference;
      const baseVol = await this._makeVol(baseName, baseBuf, {
        colormap: "sct_ct_ghost",
        cal_min: winMin,
        cal_max: winMax,
        trustCalMinMax: false,
      });
      const diffVol = await this._makeQuadDiffVol(
        viewerState.diffRange,
        viewerState.diffThreshold ?? 40,
        viewerState.overlayOpacity
      );
      nv.addVolume(baseVol);
      nv.addVolume(diffVol);
      this.ctVolumes.push(baseVol);
      this.diffVolumes.push(diffVol);
    }

    nv.setSliceType(SLICE_TYPE.MULTIPLANAR);
    nv.setSliceMM(true);
    nv.scene.crosshairPos = [0.5, 0.5, 0.5];
    nv.scene.pan2Dxyzmm = [0, 0, 0, 1];
    this.panMode = viewerState.dragMode === "pan";
    if (typeof nv.setRenderAzimuthElevation === "function") {
      nv.setRenderAzimuthElevation(205, 14);
    }
    try {
      if (typeof nv.setVolumeRenderIllumination === "function") {
        await nv.setVolumeRenderIllumination(0.32);
      }
    } catch {
      // Fallback gracefully if illumination shader is unavailable.
    }
    nv.drawScene();
    const initZoom = Math.max(1.0, Number(viewerState.zoom || 1.0));
    if (initZoom > 1.001) {
      this.applyZoom(initZoom);
    }

    nv.onLocationChange = () => this._emitCrosshair(nv, "axial");

    const onMove = (evt) => this._handleHover(nv, evt, "axial");
    const onUp = () => {
      if (nv.volumes[0]) this._syncWindow(nv.volumes[0]);
    };
    canvas.addEventListener("mousemove", onMove);
    canvas.addEventListener("mouseup", onUp);
    this.cleanups.push(() => {
      canvas.removeEventListener("mousemove", onMove);
      canvas.removeEventListener("mouseup", onUp);
    });
    this._attachZoomPanHandlers(nv, canvas);

    this._emitCrosshair(nv, "axial");
  }

  _syncWindow(sourceVol) {
    const min = Math.round(sourceVol.cal_min);
    const max = Math.round(sourceVol.cal_max);
    for (const v of this.ctVolumes) {
      v.cal_min = min;
      v.cal_max = max;
    }
    for (const nv of this.instances) nv.updateGLVolume();
    this.callbacks.onWindowDragged?.([min, max]);
  }

  applyWindow(viewerState) {
    const [min, max] = resolveWindow(viewerState);
    for (const v of this.ctVolumes) {
      v.cal_min = min;
      v.cal_max = max;
    }
    for (const nv of this.instances) nv.updateGLVolume();
  }

  applyPlane(plane) {
    const st = planeToSliceType(plane);
    for (const nv of this.instances) nv.setSliceType(st);
    const primary = this.instances[1] || this.instances[0];
    if (primary) this._emitCrosshair(primary, plane);
  }

  applyDiffRange(rangeHu, thresholdHu = 40) {
    // Before the volumes finish loading there is nothing to update yet; the
    // new range is picked up from the viewer state when the panes are built.
    if (!this.rawDiffInts || !this.maskInts) return;
    if (this.currentLayout === "quad") {
      const effThresh = Math.min(Math.max(0, thresholdHu), Math.max(0, rangeHu - 10));
      for (const v of this.diffVolumes) {
        v.cal_min = effThresh;
        v.cal_max = rangeHu;
        v.cal_minNeg = -rangeHu;
        v.cal_maxNeg = -effThresh;
      }
    } else {
      const masked = maskDifferenceArray(this.rawDiffInts, this.maskInts, rangeHu);
      for (const v of this.diffVolumes) {
        v.img.set(masked);
        v.cal_min = (-rangeHu * 129) / 126;
        v.cal_max = rangeHu;
      }
    }
    for (const nv of this.instances) {
      if (nv.volumes.some((v) => this.diffVolumes.includes(v))) {
        nv.updateGLVolume();
      }
    }
  }

  applyOverlayOpacity(opacity) {
    for (const v of this.diffVolumes) v.opacity = opacity;
    for (const nv of this.instances) {
      if (nv.volumes.some((v) => this.diffVolumes.includes(v))) {
        nv.updateGLVolume();
      }
    }
  }

  _attachZoomPanHandlers(nv, canvas) {
    // Custom capture-phase pan (left-drag when Pan mode is active, or middle-drag
    // anytime) and Ctrl+wheel zoom. Normal mouse wheel ALWAYS scrolls slices.
    let dragging = false;
    let startX = 0;
    let startY = 0;
    let startPan = [0, 0, 0, 1];
    let vecX = [0, 0, 0];
    let vecY = [0, 0, 0];

    const getCanvasDprPos = (evt) => {
      const rect = canvas.getBoundingClientRect();
      const dpr = nv.uiData?.dpr || window.devicePixelRatio || 1;
      return [(evt.clientX - rect.left) * dpr, (evt.clientY - rect.top) * dpr];
    };

    const computeTileBasis = (tileIdx, clickX, clickY) => {
      const slice = nv.screenSlices?.[tileIdx];
      if (!slice || !slice.leftTopWidthHeight) return null;
      const [l, t, w, h] = slice.leftTopWidthHeight;
      const step = Math.max(4, Math.min(w, h) * 0.05);
      const candidates = [
        [l + w * 0.5, t + h * 0.5],
        [clickX, clickY],
        [l + w * 0.25, t + h * 0.5],
        [l + w * 0.75, t + h * 0.5],
        [l + w * 0.5, t + h * 0.25],
        [l + w * 0.5, t + h * 0.75],
      ];
      for (const [cx, cy] of candidates) {
        const p0 = nv.screenXY2mm(cx, cy, tileIdx);
        const px = nv.screenXY2mm(cx + step, cy, tileIdx);
        const py = nv.screenXY2mm(cx, cy + step, tileIdx);
        if (
          p0 && px && py &&
          !Number.isNaN(p0[0]) && !Number.isNaN(px[0]) && !Number.isNaN(py[0])
        ) {
          return {
            vx: [(px[0] - p0[0]) / step, (px[1] - p0[1]) / step, (px[2] - p0[2]) / step],
            vy: [(py[0] - p0[0]) / step, (py[1] - p0[1]) / step, (py[2] - p0[2]) / step],
          };
        }
      }
      return null;
    };

    const findTileAt = (x, y) => {
      const slices = nv.screenSlices || [];
      for (let i = 0; i < slices.length; i += 1) {
        const s = slices[i];
        if (!s || s.axCorSag > 2 || !s.leftTopWidthHeight) continue;
        const [l, t, w, h] = s.leftTopWidthHeight;
        if (x >= l && y >= t && x <= l + w && y <= t + h) return i;
      }
      return -1;
    };

    const onMouseDown = (evt) => {
      const isMiddle = evt.button === 1;
      const isPanLeft = evt.button === 0 && this.panMode;
      if (!isMiddle && !isPanLeft) return;
      if (!nv.gl || !nv.volumes.length) return;

      const [x, y] = getCanvasDprPos(evt);
      // In 3D Quad mode, let NiiVue handle 3D rotation inside the render tile.
      if (typeof nv.inRenderTile === "function" && nv.inRenderTile(x, y) !== -1) {
        return;
      }

      const tileIdx = findTileAt(x, y);
      if (tileIdx < 0) return;
      const basis = computeTileBasis(tileIdx, x, y);
      if (!basis) return;

      evt.preventDefault();
      evt.stopPropagation();

      dragging = true;
      startX = x;
      startY = y;
      vecX = basis.vx;
      vecY = basis.vy;
      const cur = nv.scene?.pan2Dxyzmm || [0, 0, 0, 1];
      startPan = [cur[0], cur[1], cur[2], cur[3]];
      this.callbacks.onPanDragging?.(true);
    };

    const onWindowMove = (evt) => {
      if (!dragging || this.destroyed) return;
      evt.preventDefault();
      const [currX, currY] = getCanvasDprPos(evt);
      const dx = currX - startX;
      const dy = currY - startY;
      const z = startPan[3];
      const nextPan = [
        startPan[0] + z * (dx * vecX[0] + dy * vecY[0]),
        startPan[1] + z * (dx * vecX[1] + dy * vecY[1]),
        startPan[2] + z * (dx * vecX[2] + dy * vecY[2]),
        z,
      ];
      for (const inst of this.instances) {
        inst.setPan2Dxyzmm([...nextPan]);
      }
    };

    const onWindowUp = () => {
      if (!dragging) return;
      dragging = false;
      this.callbacks.onPanDragging?.(false);
    };

    const onWheel = (evt) => {
      // Only intercept Ctrl+wheel for zoom; plain wheel always scrolls slices.
      if (!evt.ctrlKey || !nv.gl || !nv.volumes.length) return;
      const [x, y] = getCanvasDprPos(evt);
      if (typeof nv.inRenderTile === "function" && nv.inRenderTile(x, y) !== -1) {
        return;
      }
      evt.preventDefault();
      evt.stopPropagation();

      const curZoom = Number(nv.scene?.pan2Dxyzmm?.[3] || 1.0);
      const factor = evt.deltaY < 0 ? 1.18 : 1 / 1.18;
      const nextZoom = Math.round(Math.max(1.0, Math.min(6.0, curZoom * factor)) * 20) / 20;
      const cursorMm = nv.screenXY2mm(x, y);
      const anchorMm =
        cursorMm && !Number.isNaN(cursorMm[0])
          ? [cursorMm[0], cursorMm[1], cursorMm[2]]
          : null;
      this.applyZoom(nextZoom, anchorMm);
    };

    canvas.addEventListener("mousedown", onMouseDown, { capture: true });
    canvas.addEventListener("wheel", onWheel, { capture: true, passive: false });
    window.addEventListener("mousemove", onWindowMove);
    window.addEventListener("mouseup", onWindowUp);
    this.cleanups.push(() => {
      canvas.removeEventListener("mousedown", onMouseDown, { capture: true });
      canvas.removeEventListener("wheel", onWheel, { capture: true });
      window.removeEventListener("mousemove", onWindowMove);
      window.removeEventListener("mouseup", onWindowUp);
    });
  }

  applyZoom(zoom, anchorMm = null) {
    const newZoom = Math.max(1.0, Math.min(6.0, Number(zoom) || 1.0));
    const primary = this.instances[1] || this.instances[0];
    if (!primary || !primary.volumes.length) {
      this.callbacks.onZoomChange?.(newZoom);
      return;
    }

    if (newZoom <= 1.001) {
      for (const nv of this.instances) {
        nv.setPan2Dxyzmm([0, 0, 0, 1]);
      }
      this.callbacks.onZoomChange?.(1.0);
      return;
    }

    const cur = primary.scene?.pan2Dxyzmm || [0, 0, 0, 1];
    const oldZoom = Number(cur[3] || 1.0);
    const focus = anchorMm || primary.frac2mm(primary.scene.crosshairPos);
    const dz = oldZoom - newZoom;
    const nextPan = [
      cur[0] + dz * focus[0],
      cur[1] + dz * focus[1],
      cur[2] + dz * focus[2],
      newZoom,
    ];
    for (const nv of this.instances) {
      nv.setPan2Dxyzmm([...nextPan]);
    }
    this.callbacks.onZoomChange?.(newZoom);
  }

  applyDragMode(mode) {
    this.panMode = mode === "pan";
  }

  stepSlice(plane, delta) {
    const nv = this.instances[1] || this.instances[0];
    if (!nv || !nv.volumes.length) return;
    if (plane === "axial") nv.moveCrosshairInVox(0, 0, delta);
    else if (plane === "coronal") nv.moveCrosshairInVox(0, delta, 0);
    else nv.moveCrosshairInVox(delta, 0, 0);
    this._syncFrom(nv, plane);
  }

  setSliceIndex(plane, sliceOneBased) {
    const nv = this.instances[1] || this.instances[0];
    if (!nv || !nv.volumes.length) return;
    const dims = nv.volumes[0].dimsRAS;
    const axis = plane === "axial" ? 2 : plane === "coronal" ? 1 : 0;
    const count = dims[axis + 1];
    const vox = nv.frac2vox(nv.scene.crosshairPos);
    vox[axis] = Math.max(0, Math.min(count - 1, sliceOneBased - 1));
    nv.scene.crosshairPos = nv.vox2frac(vox);
    nv.drawScene();
    this._syncFrom(nv, plane);
  }

  resetView(viewerState) {
    const [min, max] = resolveWindow(viewerState);
    for (const v of this.ctVolumes) {
      v.cal_min = min;
      v.cal_max = max;
    }
    for (const nv of this.instances) {
      nv.scene.crosshairPos = [0.5, 0.5, 0.5];
      nv.scene.pan2Dxyzmm = [0, 0, 0, 1];
      if (typeof nv.setRenderAzimuthElevation === "function") {
        nv.setRenderAzimuthElevation(205, 14);
      }
      nv.updateGLVolume();
    }
    const primary = this.instances[1] || this.instances[0];
    if (primary) this._emitCrosshair(primary, viewerState.plane);
    this.callbacks.onZoomChange?.(1.0);
  }

  _syncFrom(sourceNv, plane) {
    if (this.syncing) return;
    this.syncing = true;
    try {
      const mm = sourceNv.frac2mm(sourceNv.scene.crosshairPos);
      for (const other of this.instances) {
        if (other !== sourceNv && other.volumes.length > 0) {
          other.scene.crosshairPos = other.mm2frac(mm);
          other.drawScene();
        }
      }
      this._emitCrosshair(sourceNv, plane);
    } finally {
      this.syncing = false;
    }
  }

  _emitCrosshair(nv, plane) {
    if (!nv || !nv.volumes.length) return;
    const mm = nv.frac2mm(nv.scene.crosshairPos);
    const axis = plane === "axial" ? 2 : plane === "coronal" ? 1 : 0;
    const count = nv.volumes[0].dimsRAS[axis + 1];
    const vox = nv.frac2vox(nv.scene.crosshairPos);
    const current = Math.max(1, Math.min(count, Math.round(vox[axis]) + 1));
    this.callbacks.onSliceChange?.({ current, total: count });
    this._emitValues(mm, current, count);
  }

  _handleHover(nv, evt, plane) {
    if (!nv.gl || !nv.volumes.length) return;
    const pos = nv.getNoPaddingNoBorderCanvasRelativeMousePosition(evt, nv.gl.canvas);
    if (!pos) return;
    const dpr = nv.uiData?.dpr || 1;
    const frac = nv.canvasPos2frac([pos.x * dpr, pos.y * dpr]);
    if (!frac || frac[0] < 0 || frac[1] < 0 || frac[2] < 0) return;
    const mm = nv.frac2mm(frac);
    const axis = plane === "axial" ? 2 : plane === "coronal" ? 1 : 0;
    const count = nv.volumes[0].dimsRAS[axis + 1];
    const vox = nv.frac2vox(frac);
    const current = Math.max(1, Math.min(count, Math.round(vox[axis]) + 1));
    this._emitValues(mm, current, count);
  }

  _emitValues(mm, sliceCurrent, sliceTotal) {
    const coordText = `Slice ${sliceCurrent} of ${sliceTotal} \u00b7 x ${mm[0].toFixed(1)}  y ${mm[1].toFixed(1)}  z ${mm[2].toFixed(1)} mm`;
    let readoutText = "Hover over a slice to read HU values";

    if (this.rawRef && this.rawEval && this.rawDiff) {
      const frac = this.rawRef.convertMM2Frac
        ? this.rawRef.convertMM2Frac(mm, true)
        : (this.instances[1] || this.instances[0])?.mm2frac(mm);
      if (frac && frac[0] >= 0 && frac[0] <= 1 && frac[1] >= 0 && frac[1] <= 1 && frac[2] >= 0 && frac[2] <= 1) {
        const vox = this.rawRef.convertFrac2Vox(frac);
        const dims = this.rawRef.dimsRAS;
        const vx = Math.round(vox[0]);
        const vy = Math.round(vox[1]);
        const vz = Math.round(vox[2]);
        if (vx >= 0 && vx < dims[1] && vy >= 0 && vy < dims[2] && vz >= 0 && vz < dims[3]) {
          const p = Math.round(this.rawRef.getValue(vx, vy, vz));
          const s = Math.round(this.rawEval.getValue(vx, vy, vz));
          const d = Math.round(this.rawDiff.getValue(vx, vy, vz));
          const ds = d > 0 ? `+${d}` : `${d}`;
          readoutText = `pCT ${p} HU \u00b7 sCT ${s} HU \u00b7 Difference ${ds} HU`;
        }
      }
    }
    this.callbacks.onStatus?.({ coordText, readoutText });
  }
}
