/*
 worker.js - runs the measurement engine (Python, via Pyodide) in the
 background so the page stays responsive during an analysis.
 The page sends {id, cmd, args}; the worker answers {type: "result"|"error", id, ...}
 and streams {type: "log"} and {type: "status"} messages.
*/
const APP_VERSION = "web-0.7.0";
// engine.js defines PYODIDE_VERSION (the ONLY place the version is written);
// Pyodide's loader is then fetched for exactly that version.
importScripts("engine.js?v=" + APP_VERSION);
const PYODIDE_URL = "https://cdn.jsdelivr.net/pyodide/v" + PYODIDE_VERSION + "/full/";
importScripts(PYODIDE_URL + "pyodide.js");

const BASE = self.location.href.replace(/[^/]*$/, "");
let eng = null;

async function fetchText(name) {
  const r = await fetch(BASE + name + "?v=" + APP_VERSION);
  if (!r.ok) throw new Error("Could not load " + name + " (" + r.status + ")");
  return await r.text();
}

self.onmessage = async (ev) => {
  const { id, cmd, args } = ev.data;
  try {
    let result;
    if (cmd === "init") {
      eng = createEngine(loadPyodide, {
        indexURL: PYODIDE_URL,
        fetchText,
        onLog: (line) => self.postMessage({ type: "log", line }),
        onStatus: (text) => self.postMessage({ type: "status", text }),
      });
      result = await eng.init();
    } else {
      if (!eng) throw new Error("The engine is not loaded yet.");
      result = await eng[cmd](...(args || []));
    }
    self.postMessage({ type: "result", id, result, heapMB: eng ? eng.heapMB() : 0 });
  } catch (err) {
    let msg = String((err && err.message) || err);
    // Python errors: show the last line (the actual error) prominently.
    const lines = msg.trim().split("\n");
    self.postMessage({ type: "error", id, message: lines[lines.length - 1], detail: msg });
  }
};
