/** REST + SSE client for the local sCT Validation server. */

async function requestJson(url, options = {}) {
  // Spread `options` first so caller headers are merged into, not replacing,
  // the JSON Content-Type the server requires on POST.
  const res = await fetch(url, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status}).`);
  }
  return data;
}

/**
 * Thin client for the viewer's REST routes (see viewer/server.py). JSON helpers
 * resolve to the parsed response and reject with the server's `detail` message.
 */
export const Api = {
  getInfo() {
    return requestJson("/api/info");
  },

  pickFolder(title, initialDir = "") {
    return requestJson("/api/pick-folder", {
      method: "POST",
      body: JSON.stringify({ title, initial_dir: initialDir }),
    });
  },

  autofillRoot(root) {
    return requestJson("/api/autofill-root", {
      method: "POST",
      body: JSON.stringify({ root }),
    });
  },

  discoverCohort(pctDir, sctDir) {
    return requestJson("/api/discover-cohort", {
      method: "POST",
      body: JSON.stringify({ pct_dir: pctDir, sct_dir: sctDir }),
    });
  },

  discoverPair(pctDir, sctDir, label = "") {
    return requestJson("/api/discover-pair", {
      method: "POST",
      body: JSON.stringify({ pct_dir: pctDir, sct_dir: sctDir, label }),
    });
  },

  startRun(pairs, force = false) {
    return requestJson("/api/runs", {
      method: "POST",
      body: JSON.stringify({ pairs, force }),
    });
  },

  /**
   * Follow a run's server-sent events.
   * @param {string} runId
   * @param {{ onProgress?: Function, onCase?: Function, onFinished?: Function, onError?: Function }} handlers
   * @returns {() => void} Call to stop listening.
   */
  subscribeRun(runId, handlers) {
    const source = new EventSource(`/api/runs/${encodeURIComponent(runId)}/events`);
    const bind = (eventName, fn) => {
      source.addEventListener(eventName, (evt) => {
        try {
          fn?.(JSON.parse(evt.data));
        } catch (err) {
          console.error(`Failed to parse SSE ${eventName}:`, err);
        }
      });
    };
    bind("progress", handlers.onProgress);
    bind("case", handlers.onCase);
    bind("finished", (payload) => {
      source.close();
      handlers.onFinished?.(payload);
    });
    source.onerror = () => {
      if (source.readyState === EventSource.CLOSED) {
        handlers.onError?.();
      }
    };
    return () => source.close();
  },

  listCases() {
    return requestJson("/api/cases");
  },

  getCaseDetail(caseId) {
    return requestJson(`/api/cases/${encodeURIComponent(caseId)}`);
  },

  /**
   * Download one cached NIfTI volume as raw bytes.
   * @param {string} caseId
   * @param {"reference" | "evaluated" | "difference" | "mask" | "context"} name
   * @returns {Promise<ArrayBuffer>}
   */
  async getVolumeBuffer(caseId, name) {
    const url = `/api/cases/${encodeURIComponent(caseId)}/volumes/${encodeURIComponent(name)}`;
    const res = await fetch(url);
    if (!res.ok) {
      throw new Error(`Could not load ${name} volume (${res.status}).`);
    }
    return res.arrayBuffer();
  },

  csvDownloadUrl() {
    return "/api/export/csv";
  },

  pdfDownloadUrl() {
    return "/api/export/pdf";
  },

  heatmapDownloadUrl(caseId) {
    return `/api/cases/${encodeURIComponent(caseId)}/heatmap.png`;
  },

  shutdown() {
    return requestJson("/api/shutdown", { method: "POST", body: "{}" });
  },
};

