/*
 engine.js - starts Pyodide with the measurement engine and exposes the
 analysis steps. Used by worker.js in the browser (and by tests in Node).
 PYODIDE_VERSION is written ONLY here; worker.js reads it.
*/
const PYODIDE_VERSION = "0.27.7";   // 4 GB memory limit (0.26 had 2 GB)
const PACKAGES = ["numpy", "opencv-python", "scipy", "scikit-image", "pillow"];

function createEngine(loadPyodide, opts) {
  // opts: { indexURL, fetchText(name), onLog(line), onStatus(text) }
  let py = null, web = null;
  const toJs = (p) => {
    if (p === undefined || p === null || typeof p !== "object" || !p.toJs) return p;
    const v = p.toJs({ dict_converter: Object.fromEntries, create_pyproxies: false });
    p.destroy();
    return v;
  };
  const withPy = (value, fn) => {          // pass a JS value to Python and free it right after
    const p = py.toPy(value);
    try { return fn(p); } finally { if (p && p.destroy) p.destroy(); }
  };
  return {
    async init() {
      const t0 = Date.now();
      opts.onStatus && opts.onStatus("Loading Python (Pyodide " + PYODIDE_VERSION + ")...");
      py = await loadPyodide({ indexURL: opts.indexURL });
      opts.onStatus && opts.onStatus("Loading NumPy, SciPy, OpenCV, scikit-image...");
      await py.loadPackage(PACKAGES, { messageCallback: () => {} });
      opts.onStatus && opts.onStatus("Loading the measurement engine...");
      py.FS.writeFile("/home/pyodide/hv_core.py", await opts.fetchText("hv_core.py"));
      py.FS.writeFile("/home/pyodide/hv_web.py", await opts.fetchText("hv_web.py"));
      py.runPython("import sys; sys.path.insert(0, '/home/pyodide')");
      web = py.pyimport("hv_web");
      web.set_log_callback((line) => opts.onLog && opts.onLog(String(line)));
      web.load_corner_tables(await opts.fetchText("corner_tables.json"));
      return { seconds: (Date.now() - t0) / 1000 };
    },
    load(name, bytes) { return withPy(bytes, (b) => toJs(web.load(name, b))); },
    start(rows, cols, load, mag) { return toJs(web.start(rows, cols, load, mag)); },
    scale(texts) { return withPy(texts, (t) => toJs(web.scale(t))); },
    find_indents(value, length, userChecked) { return toJs(web.find_indents(value, length, userChecked)); },
    segment_at(x, y) { return toJs(web.segment_at(x, y)); },
    tile(x0, y0, w, h, ow, oh) { return toJs(web.tile(x0, y0, w, h, ow, oh)); },
    review_done(reviewed, statuses, addedIds, edits, note) {
      return withPy(statuses, (s) => withPy(addedIds, (a) => withPy(edits, (e) =>
        toJs(web.review_done(reviewed, s, a, e, note || "")))));
    },
    decide(choice) { return web.decide(choice); },
    finish() { return toJs(web.finish()); },
    pieces() { return toJs(web.pieces_summary()); },
    edit_list(name) { return toJs(web.edit_list(name)); },
    edit_patch(name, label) { return toJs(web.edit_patch(name, label)); },
    edit_save(name, bytes, changes, confirmed, resets) {
      return withPy(changes, (c) => withPy(confirmed, (k) => withPy(resets, (r) => {
        if (!bytes) return toJs(web.edit_save(name, null, c, k, r));
        return withPy(bytes, (b) => toJs(web.edit_save(name, b, c, k, r)));
      })));
    },
    set_assistant(modelJson, enabled) { return toJs(web.set_assistant(modelJson || "", !!enabled)); },
    train(recordsJson) { return toJs(web.train(recordsJson)); },
    stitch_pieces() { return toJs(web.stitch_pieces()); },
    stitch_preview(state) { return withPy(state, (s) => toJs(web.stitch_preview(s))); },
    stitch_build(state) { return withPy(state, (s) => toJs(web.stitch_build(s))); },
    cmap_open(src) { return toJs(web.cmap_open(src)); },
    cmap_render(rx, ry, method, ext, alpha, pts) { return toJs(web.cmap_render(rx, ry, method, ext, alpha, pts)); },
    cmap_matrix(rx, ry, method, ext, tabs) { return web.cmap_matrix(rx, ry, method, ext, tabs); },
    m3d_open(src) { return toJs(web.m3d_open(src)); },
    m3d_hv_range(method, ext) { return toJs(web.m3d_hv_range(method, ext)); },
    m3d_grid(cells, res, method, ext) { return toJs(web.m3d_grid(cells, res, method, ext)); },
    m3d_stl(res, method, ext, sc, off) { return toJs(web.m3d_stl(res, method, ext, sc, off)); },
    home_summary(src) { return toJs(web.home_summary(src)); },
    home_report(src, title, qa) {
      if (!qa) return toJs(web.home_report(src, title, null));
      return withPy(qa, (q) => toJs(web.home_report(src, title, q)));
    },
    compare_methods(src) { return toJs(web.compare_methods(src)); },
    compare(src, ref, test, csv, tol) { return toJs(web.compare(src, ref, test, csv || "", tol)); },
    compare_report(title) { return toJs(web.compare_report(title)); },
    heapMB() { return py ? Math.round(py._module.HEAPU8.length / 1e6) : 0; },
  };
}
if (typeof module !== "undefined") module.exports = { createEngine, PYODIDE_VERSION };
