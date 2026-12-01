/*
 app.js - the web page. All calculations run in worker.js (the Python engine);
 this file handles the layout, the image list, the step-by-step flow in the
 main viewer, the indent review editor, results, downloads and tools.
*/
const APP_VERSION = "web-0.7.0";
// Every switch of the main view gets a number; slow work (loading a big image,
// building a chart) only shows its result if no other view was opened since.
let viewSeq = 0;
const MEMORY_LIMIT_MB = 4096;
const $ = (id) => document.getElementById(id);
const IMAGE_TYPES = [".tif", ".tiff", ".png", ".jpg", ".jpeg", ".bmp"];
const GREEN = ["accepted", "user_accepted", "user_added"];
const ORANGE = ["possible", "user_possible"];
const colourClass = (st) => (GREEN.includes(st) ? "green" : ORANGE.includes(st) ? "orange" : "red");

// =============================================================== worker ====
const worker = new Worker("worker.js?v=" + APP_VERSION);
let nextId = 1, heapMB = 0;
const pending = new Map();
worker.onmessage = (ev) => {
  const m = ev.data;
  if (m.type === "log") return appendLog(m.line);
  if (m.type === "status") return setStatus(m.text, "loading");
  const p = pending.get(m.id);
  if (!p) return;
  pending.delete(m.id);
  if (m.heapMB) { heapMB = m.heapMB; renderMemory(); }
  if (m.type === "result") p.resolve(m.result);
  else { if (m.detail) appendLog("ERROR DETAILS:\n" + m.detail); p.reject(new Error(m.message)); }
};
function call(cmd, args = [], transfer = []) {
  return new Promise((resolve, reject) => {
    const id = nextId++;
    pending.set(id, { resolve, reject });
    worker.postMessage({ id, cmd, args }, transfer);
  });
}

// ============================================================== helpers ====
function setStatus(text, kind) { const s = $("engineStatus"); s.textContent = text; s.title = text; s.className = "pill " + kind; }
function appendLog(line) {
  const el = $("log");
  el.textContent += line + "\n";
  el.scrollTop = el.scrollHeight;
  $("lastLog").textContent = line;
}
function num(text) {
  const t = String(text || "").trim().replace(",", ".");
  if (!t) return { error: "is empty" };
  const v = Number(t);
  if (!isFinite(v)) return { error: `must be a number (you typed '${t}')` };
  if (v <= 0) return { error: "must be greater than zero" };
  return { value: v };
}
const bitmap = (bytes, type = "image/png") => createImageBitmap(new Blob([bytes], { type }));
function download(name, bytes) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([bytes]));
  a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}
function hvColour(v, lo, hi) {
  const f = hi > lo ? (v - lo) / (hi - lo) : 0.5;
  const g = [99, 190, 123], y = [255, 235, 132];
  return `rgb(${g.map((a, k) => Math.round(a + (y[k] - a) * f)).join(",")})`;
}
function el(tag, props = {}, children = []) {
  const e = Object.assign(document.createElement(tag), props);
  for (const c of [].concat(children)) e.append(c);
  return e;
}
function renderMemory() {
  const f = Math.min(1, heapMB / MEMORY_LIMIT_MB);
  document.querySelector("#memBar .memFill").style.width = (f * 100).toFixed(1) + "%";
  document.querySelector("#memBar .memText").textContent =
    `Memory: ${heapMB} MB of ${MEMORY_LIMIT_MB} MB`;
}

// ============================================================ layout UI ====
const viewer = new Viewer($("canvas"));
$("zoomIn").onclick = () => viewer.zoomBy(1.4);
$("zoomOut").onclick = () => viewer.zoomBy(1 / 1.4);
$("zoomFit").onclick = () => viewer.fit();
$("drawerToggle").onclick = () => {
  const d = $("drawer"); d.classList.toggle("collapsed");
  $("drawerToggle").textContent = d.classList.contains("collapsed") ? "▲ Details" : "▼ Details";
  setTimeout(() => viewer.resize(), 0);
};
document.querySelectorAll("#drawerTabs button").forEach((b) => b.onclick = () => {
  document.querySelectorAll("#drawerTabs button").forEach((x) => x.classList.toggle("on", x === b));
  $("log").classList.toggle("hidden", b.dataset.dtab !== "log");
  $("diag").classList.toggle("hidden", b.dataset.dtab !== "diag");
  renderDiag();
});
$("toolsBtn").onclick = (e) => { e.stopPropagation(); $("toolsMenu").classList.toggle("hidden"); };
document.addEventListener("click", () => document.querySelectorAll(".menu").forEach((m) => m.classList.add("hidden")));

function showStage(which, panel = false) {   // viewer | 3d | table | home | compare | assist | stitch | welcome
  if (typeof show3D !== "undefined" && show3D._cleanup && which !== "3d") { show3D._cleanup(); show3D._cleanup = null; }
  const withPanel = panel || which === "3d";
  $("ctrlPanel").classList.toggle("hidden", !withPanel);
  $("viewerBox").classList.toggle("withPanel", withPanel);
  const panes = { viewer: "viewerBox", "3d": "c3dBox", table: "tablePanel", home: "homePanel", compare: "comparePanel",
                  assist: "assistPanel", stitch: "stitchPanel", welcome: "welcome" };
  for (const [k, id] of Object.entries(panes)) $(id).classList.toggle("hidden", k !== which);
  if (which !== "viewer") $("overview").classList.add("hidden");
  $("zoomBtns").classList.toggle("hidden", which !== "viewer");
  if (which === "viewer") viewer.resize();
}
function setMain(title, hint = "") { $("mainTitle").textContent = title; $("mainHint").textContent = hint; }
function setActions(...items) {
  // Explanations / readouts (class "q") go under the title on the left;
  // everything else (buttons, inputs) goes to the top right.
  const a = $("actionBar"), n = $("mainNote");
  a.innerHTML = ""; n.innerHTML = "";
  for (const i of items) (i.classList && i.classList.contains("q") ? n : a).append(i);
}
function setSteps(states) {        // {axes: "done"|"active"|"skipped"|"", ...}
  document.querySelectorAll("#steps li").forEach((li) => {
    li.dataset.state = states[li.dataset.step] || "";
    li.className = li.dataset.state;
  });
  refreshStepLinks();
}

// ======================================================== document title ====
// The name at the top centre: click to rename. Every exported file uses it
// ("<title>_HV_results.csv", "<title>_HV_relief.stl", ...). Each image (and
// the stitched sample) keeps its own title.
const stemOf = (f) => (f.stitched ? f.name : f.name.replace(/\.[^.]+$/, ""));
const titleOf = (f) => (f && f.title) || (f ? stemOf(f) : "");
function outName(f, fileName) {
  const stem = stemOf(f);
  return fileName.startsWith(stem) ? titleOf(f) + fileName.slice(stem.length) : fileName;
}
function showTitle() {
  const f = S.files[S.sel], t = $("docTitle");
  t.disabled = !f; t.value = f ? titleOf(f) : "";
}
$("docTitle").addEventListener("keydown", (e) => { if (e.key === "Enter") e.target.blur(); if (e.key === "Escape") { showTitle(); e.target.blur(); } });
$("docTitle").addEventListener("change", () => {
  const f = S.files[S.sel];
  if (!f) return;
  const v = $("docTitle").value.replace(/[\\/:*?"<>|]/g, "").trim();
  f.title = v && v !== stemOf(f) ? v : "";
  showTitle(); renderFiles();
  if (f.result && currentResult === f) showResults(f);
  appendLog(`Export name for ${f.name}: ${titleOf(f)}`);
});

// =========================================================== image list ====
const S = { files: [], sel: -1, busy: false, ready: false };
const FIELDS = ["mag", "load", "rows", "cols"];
function fieldValues() {
  const v = {}, errors = [];
  for (const [key, label, integer] of [["mag", "Magnification", false], ["load", "Load", false],
                                       ["rows", "Rows", true], ["cols", "Columns", true]]) {
    const r = num($(key).value);
    if (r.error) { errors.push(`${label} ${r.error}.`); continue; }
    if (integer && !Number.isInteger(r.value)) { errors.push(`${label} must be a whole number.`); continue; }
    v[key] = r.value;
  }
  return { v, errors };
}
function sideMsg(text, kind = "") { $("sideMsg").textContent = text; $("sideMsg").className = "msg " + kind; }

$("addBtn").onclick = () => $("fileInput").click();
$("fileInput").addEventListener("change", () => {
  const { v, errors } = fieldValues();
  if (errors.length) { sideMsg("Fix the settings first (new images take them): " + errors.join(" "), "bad"); return; }
  for (const f of $("fileInput").files) {
    if (!IMAGE_TYPES.some((e) => f.name.toLowerCase().endsWith(e))) { sideMsg(`${f.name}: not an image type this tool reads.`, "bad"); continue; }
    if (S.files.some((x) => x.name === f.name)) { sideMsg(`${f.name} is already in the list.`, "bad"); continue; }
    S.files.push({ file: f, name: f.name, size: f.size, settings: { ...v }, status: "pending", result: null });
  }
  $("fileInput").value = "";
  if (S.sel < 0 && S.files.length) S.sel = 0;
  renderFiles();
});
function renderFiles() {
  const ul = $("fileList");
  ul.innerHTML = "";
  if (!S.files.length) ul.append(el("li", { className: "empty", textContent: "No images yet. Click “+ Add images”." }));
  const icon = { pending: "○", running: "◐", done: "✓", error: "!", stopped: "–" };
  S.files.forEach((f, i) => {
    const li = el("li", { className: i === S.sel ? "sel" : "", title: f.name }, [
      el("span", { className: "fst", textContent: icon[f.status] || "○" }),
      el("span", { className: "fname", textContent: titleOf(f) }),
      el("span", { className: "fsize", textContent: f.stitched ? `stitched · ${f.settings.rows}×${f.settings.cols}`
                                                              : `${f.settings.rows}×${f.settings.cols} · ${(f.size / 1e6).toFixed(0)} MB` }),
    ]);
    const rm = el("button", { className: "rm", textContent: "×", title: "Remove from the list" });
    rm.onclick = (e) => { e.stopPropagation(); if (S.busy) return; S.files.splice(i, 1);
                          S.sel = Math.min(S.sel, S.files.length - 1); renderFiles(); };
    li.append(rm);
    li.onclick = () => selectFile(i);
    ul.append(li);
  });
  const f = S.files[S.sel];
  showTitle();
  $("settingsFor").textContent = f ? "for " + titleOf(f) : "";
  if (f) FIELDS.forEach((k) => $(k).value = f.settings[k]);
  $("runSel").disabled = !S.ready || S.busy || !f;
  $("runAll").disabled = !S.ready || S.busy || !S.files.length;
  const analysed = S.files.filter((x) => x.status === "done" && !x.stitched);
  $("editBtn").disabled = !S.ready || S.busy || !analysed.length;
  $("stitchBtn").disabled = !S.ready || S.busy || analysed.length < 2;
  if (f && f.stitched) $("runSel").disabled = true;
  $("assistBtn").disabled = $("assistBtn2").disabled = !S.ready || S.busy;
  refreshStepLinks();
}
function selectFile(i) {
  S.sel = i; renderFiles();
  const f = S.files[i];
  if (!S.busy && f && f.result) showResults(f);
  else if (!S.busy) { showStage("welcome"); setMain(f ? f.name + ": not analysed yet" : "Add one or more images to start."); setActions(); setSteps({}); }
}
FIELDS.forEach((k) => $(k).addEventListener("change", () => {
  const f = S.files[S.sel];
  if (!f) return;
  const { v, errors } = fieldValues();
  if (errors.length) { sideMsg(errors.join(" "), "bad"); return; }
  sideMsg("");
  const changed = FIELDS.some((x) => f.settings[x] !== v[x]);
  f.settings = v;
  if (changed && f.status === "done") { f.status = "pending"; f.result = null; sideMsg(`${f.name}: settings changed; run it again.`); }
  renderFiles();
}));
$("applyAll").onclick = () => {
  const { v, errors } = fieldValues();
  if (errors.length) { sideMsg(errors.join(" "), "bad"); return; }
  for (const f of S.files) {
    if (FIELDS.some((x) => f.settings[x] !== v[x]) && f.status === "done") { f.status = "pending"; f.result = null; }
    f.settings = { ...v };
  }
  sideMsg("Settings applied to all images.", "good"); renderFiles();
};

// ======================================================== text recognition ==
let ocrWorker = null;
async function readLabel(pngBytes) {
  if (!window.Tesseract) throw new Error("Text recognition (Tesseract.js) could not be loaded.");
  if (!ocrWorker) ocrWorker = await Tesseract.createWorker("eng");
  const texts = [];
  for (const psm of ["7", "8", "13"]) {            // same page modes and order as the desktop
    await ocrWorker.setParameters({ tessedit_pageseg_mode: psm });
    texts.push((await ocrWorker.recognize(new Blob([pngBytes], { type: "image/png" }))).data.text.trim());
  }
  return texts;
}

// ============================================================ the flow =====
function decision(buttons, question = "") {
  // buttons: [{label, value, primary, enabled?}] -> Promise(value)
  return new Promise((resolve) => {
    const items = [];
    if (question) items.push(el("div", { className: "q", textContent: question }));
    for (const b of buttons) {
      const btn = el("button", { textContent: b.label, className: b.primary ? "primary" : "" });
      btn.onclick = () => resolve(b.value);
      items.push(btn);
    }
    setActions(...items);
  });
}

async function runImage(f) {
  viewSeq++;
  const st = f.settings, quick = $("quick").checked, t0 = performance.now();
  const steps = {};
  const step = (k, s) => { steps[k] = s; setSteps(steps); };
  f.status = "running"; f.result = null; renderFiles();
  $("stepFile").textContent = f.name;
  $("log").textContent = "";
  $("tabs").classList.add("hidden");
  const run = { times: {}, name: f.name };
  try {
    // ---------------------------------------------------- load + Stage 1
    step("axes", "active");
    setMain(f.name + ": reading the image…", "Large TIFFs take a few seconds.");
    showStage("viewer"); viewer.clear(); setActions();
    const bytes = new Uint8Array(await f.file.arrayBuffer());
    const info = await call("load", [f.name, bytes], [bytes.buffer]);
    run.size = `${info.width} x ${info.height} px (${(info.width * info.height / 1e6).toFixed(1)} MP), ${(f.size / 1e6).toFixed(1)} MB`;
    setMain(f.name + ": finding the sample and its axes…");
    const s1 = await call("start", [st.rows, st.cols, st.load, st.mag]);
    run.axes = s1.overlay;
    const axesImg = await bitmap(s1.overlay);
    viewer.overlay = null; viewer.onClick = null; viewer.tileProvider = null;
    viewer.setImage(axesImg);
    if (quick && s1.auto_ok) {
      appendLog("Sample axes auto-confirmed (quick mode; edge-angle check passed).");
      step("axes", "skipped");
    } else {
      setMain("Stage 1: sample axes", "Yellow = bottom edge, cyan = left edge, magenta = origin, red = X, green = Y.");
      const ok = await decision([{ label: "Cancel", value: false }, { label: "Confirm", value: true, primary: true }],
                                s1.question.replace(/^Yellow.*\n/, ""));
      if (!ok) throw new Error("Cancelled at the axes confirmation.");
      appendLog("User confirmed the sample axes.");
      step("axes", "done");
    }

    // ---------------------------------------------------- Stage 2
    step("scale", "active");
    setMain(f.name + ": reading the scale bar…"); setActions();
    let texts = [];
    if (s1.label) {
      try { texts = await readLabel(s1.label); } catch (e) { appendLog("Text recognition failed: " + e.message); }
    }
    const s2 = await call("scale", [texts]);
    let value = null, length = null, userChecked = false;
    if (quick && s2.auto_ok) {
      appendLog("Scale auto-confirmed (quick mode; label read successfully).");
      step("scale", "skipped");
    } else {
      setMain("Stage 2: scale bar", "Check the value and the bar length; edit either if needed.");
      const crop = el("img", { className: "crop", src: URL.createObjectURL(new Blob([s2.crop], { type: "image/png" })) });
      const val = el("input", { value: s2.value_mm ?? "" }), len = el("input", { value: s2.length_px.toFixed(2) });
      const msg = el("span", { className: "msg" });
      for (;;) {
        const p = new Promise((resolve) => {
          const ok = el("button", { textContent: "Confirm", className: "primary", onclick: () => resolve(true) });
          const cancel = el("button", { textContent: "Cancel", onclick: () => resolve(false) });
          setActions(crop, el("div", { className: "q", textContent: s2.question }),
                     el("label", { className: "inl" }, ["mm", val]), el("label", { className: "inl" }, ["px", len]),
                     msg, cancel, ok);
        });
        if (!(await p)) throw new Error("Cancelled at the scale confirmation.");
        const a = num(val.value), b = num(len.value);
        if (a.error || b.error) { msg.textContent = "Both fields must be positive numbers."; msg.className = "msg bad"; continue; }
        value = a.value; length = b.value; userChecked = true; break;
      }
      step("scale", "done");
    }
    run.scale = { crop: s2.crop, value_mm: value ?? s2.value_mm, length_px: length ?? s2.length_px,
                  read: texts.find((t) => t) || "", checked: userChecked };

    // ---------------------------------------------------- Stages 3-4
    step("indents", "active");
    setMain(f.name + ": finding the indents…"); setActions();
    const found = await call("find_indents", [value, length, userChecked]);
    let rd;
    if (quick && found.auto_ok) {
      step("indents", "skipped");
      rd = await call("review_done", [false, [], [], [],
        "Indent review skipped (quick mode; count matches, nothing undecided). See the _stage4_candidates.png overlay."]);
    } else {
      const note = quick ? `Quick mode: ${found.n_auto} accepted of ${found.expected} expected, ${found.n_orange} undecided; opening the review window.` : "";
      const rev = await reviewIndents(found);
      if (!rev) throw new Error("Cancelled at the indent review.");
      step("indents", "done");
      rd = await call("review_done", [true, rev.statuses, rev.addedIds, rev.edits, note]);
    }
    viewer.overlay = null; viewer.onClick = null; viewer.tileProvider = null;

    // ---------------------------------------------------- Stage 5
    step("grid", "active");
    if (rd.mismatch) {
      setMain("Stage 5: indent count mismatch", `Expected ${rd.expected}; found ${rd.found} on the matrix, ${rd.missing} missing (magenta X), ${rd.extra} extra (orange circle).`);
      viewer.setImage(await bitmap(rd.overlay));
      const choice = await decision([{ label: "Abort (no output)", value: "abort" },
                                     { label: "Continue: detected indents only", value: "continue" },
                                     { label: "Continue with blanks for missing", value: "blanks", primary: true }],
                                    "What would you like to do?");
      if (!(await call("decide", [choice]))) throw new Error("Analysis aborted: no output written.");
    }
    run.grid = rd.overlay || null;
    step("grid", "done");

    // ---------------------------------------------------- Stages 6-7
    step("results", "active");
    setMain(f.name + ": measuring diagonals and calculating HV…"); setActions();
    const r = await call("finish");
    step("results", "done");
    r.total_s = (performance.now() - t0) / 1000;
    r.size = run.size; r.axes = run.axes; r.scale = run.scale; r.grid = run.grid; r.steps = { ...steps };
    f.result = r; f.status = "done";
    appendLog(`Finished ${f.name}: ${r.n_hv} indents in ${r.total_s.toFixed(1)} s.`);
    return true;
  } catch (e) {
    let msg = e.message;
    if (/Insufficient memory|MemoryError|out of memory|Cannot enlarge memory/i.test(msg))
      msg = "The image is too large for the memory available to this browser tab. Close other tabs and reload the page, or use the desktop version for this image. (" + msg + ")";
    appendLog("STOPPED: " + msg);
    f.status = /Cancelled|aborted/.test(msg) ? "stopped" : "error";
    setMain(f.name + ": " + msg);
    setActions();
    if (!/Cancelled|aborted/.test(msg)) { $("drawer").classList.remove("collapsed"); $("drawerToggle").textContent = "▼ Details"; }
    return false;
  } finally {
    viewer.overlay = null; viewer.onClick = null; viewer.tileProvider = null;
    renderFiles(); renderDiag();
  }
}

async function runList(list) {
  if (S.busy || !list.length) return;
  S.busy = true; renderFiles();
  let last = null;
  for (const f of list) {
    S.sel = S.files.indexOf(f); renderFiles();
    if (await runImage(f)) last = f;
  }
  S.busy = false; renderFiles();
  if (last) { S.sel = S.files.indexOf(last); renderFiles(); showResults(last); }
}
$("runSel").onclick = () => { const f = S.files[S.sel]; if (f) runList([f]); };
$("runAll").onclick = () => { const imgs = S.files.filter((f) => !f.stitched);
  runList(imgs.filter((f) => f.status !== "done").length ? imgs.filter((f) => f.status !== "done") : imgs); };

// ======================================================== review editor ====
function reviewIndents(found) {
  return new Promise(async (resolve) => {
    const cands = found.candidates.map((c) => prepCand(c));
    const undo = [], edits = [];
    let highlight = false, message = "";
    setMain("Stage 4: review the indents",
            "Click a shape: green ↔ red (orange → green). Click an empty spot to add a missed indent. Wheel = zoom, drag = pan.");
    const base = await bitmap(found.preview, "image/jpeg");
    viewer.tileProvider = (x0, y0, w, h, ow, oh) => call("tile", [x0, y0, w, h, ow, oh]);
    viewer.setImage(base, found.full_w, found.full_h, found.preview_scale);

    const colours = { green: "#16c216", orange: "#ff8c00", red: "rgba(235,60,60,.9)" };
    viewer.overlay = (ctx, toScreen, v) => {
      const [vx0, vy0] = v.toWorld(0, 0), [vx1, vy1] = v.toWorld(v._w, v._h);
      for (const c of cands) {
        if (c.removed || c.x1 < vx0 || c.x0 > vx1 || c.y1 < vy0 || c.y0 > vy1) continue;
        const cls = colourClass(c.status);
        ctx.beginPath();
        for (let k = 0; k < c.pts.length; k += 2) {
          const [sx, sy] = toScreen(c.pts[k], c.pts[k + 1]);
          k ? ctx.lineTo(sx, sy) : ctx.moveTo(sx, sy);
        }
        ctx.closePath();
        ctx.strokeStyle = colours[cls]; ctx.lineWidth = cls === "red" ? 1 : 2.2; ctx.stroke();
      }
      if (highlight) {
        for (const c of cands) {
          if (c.removed || colourClass(c.status) !== "orange") continue;
          const [sx, sy] = toScreen((c.x0 + c.x1) / 2, (c.y0 + c.y1) / 2);
          const r = Math.max(16, 1.2 * Math.max(c.x1 - c.x0, c.y1 - c.y0) * v.zoom);
          ctx.lineWidth = 3; ctx.strokeStyle = "#ffe600";
          ctx.beginPath(); ctx.arc(sx, sy, r, 0, 2 * Math.PI); ctx.stroke();
        }
      }
    };

    const counter = el("div", { className: "q" });
    const hlBtn = el("button", { textContent: "Highlight orange" });
    const undoBtn = el("button", { textContent: "Undo" });
    const cancelBtn = el("button", { textContent: "Cancel" });
    const okBtn = el("button", { textContent: "Confirm", className: "primary" });
    function refresh() {
      const live = cands.filter((c) => !c.removed);
      const nG = live.filter((c) => colourClass(c.status) === "green").length;
      const nO = live.filter((c) => colourClass(c.status) === "orange").length;
      counter.textContent = `Accepted: ${nG} of ${found.expected} expected  |  Undecided (orange): ${nO}  |  edits: ${edits.length}` +
        (message ? "\n" + message : nO ? "\nDecide every orange shape (click to turn it green or red) before confirming." : "");
      counter.style.color = nG === found.expected && !nO ? "var(--ok)" : "var(--warn)";
      okBtn.disabled = nO > 0;
      okBtn.textContent = nO ? `Confirm (${nO} orange left)` : "Confirm";
      undoBtn.disabled = !undo.length;
      viewer.draw();
    }
    setActions(counter, hlBtn, undoBtn, cancelBtn, okBtn);
    hlBtn.onclick = () => { highlight = !highlight; hlBtn.classList.toggle("primary", highlight); refresh(); };
    undoBtn.onclick = () => doUndo();
    const finish = (val) => { document.removeEventListener("keydown", keys); resolve(val); };
    cancelBtn.onclick = () => finish(null);
    okBtn.onclick = () => {
      if (cands.some((c) => !c.removed && colourClass(c.status) === "orange")) return;
      const n0 = found.candidates.length;
      const statuses = cands.map((c) => c.status);
      const addedIds = cands.filter((c) => c.id >= n0 && !c.removed).map((c) => c.id);
      finish({ statuses, addedIds, edits });
    };
    function keys(e) {
      if ((e.ctrlKey || e.metaKey) && e.key === "z") { e.preventDefault(); doUndo(); }
      else if (e.key === "Enter" && !okBtn.disabled) okBtn.click();
    }
    document.addEventListener("keydown", keys);

    function doUndo() {
      const u = undo.pop();
      if (!u) return;
      if (u.kind === "status") u.c.status = u.old;
      else if (u.kind === "add") u.c.removed = true;
      edits.push("undo"); message = ""; refresh();
    }
    const NEXT = { red: ["user_accepted", "green"], orange: ["user_accepted", "green"], green: ["user_rejected", "red"] };
    viewer.onClick = async (wx, wy) => {
      const tol = 4 / viewer.zoom;
      let best = null, bd = Infinity;
      for (const c of cands) {
        if (c.removed || wx < c.x0 - tol || wx > c.x1 + tol || wy < c.y0 - tol || wy > c.y1 + tol) continue;
        const d = polyDistance(c.pts, wx, wy);
        if (d <= tol && d < bd) { bd = d; best = c; }
      }
      message = "";
      if (best) {
        const cls = colourClass(best.status), [ns, ncls] = NEXT[cls];
        undo.push({ kind: "status", c: best, old: best.status });
        best.status = ns;
        edits.push(`${cls} -> ${ncls} at (${best.cx.toFixed(0)}, ${best.cy.toFixed(0)}) px (automatic result: ${best.auto})`);
        return refresh();
      }
      const r = await call("segment_at", [wx, wy]);
      if (typeof r === "string") { message = r; return refresh(); }
      const c = prepCand(r);
      cands.push(c);
      undo.push({ kind: "add", c });
      edits.push(`added indent outlined at (${c.cx.toFixed(0)}, ${c.cy.toFixed(0)}) px`);
      refresh();
    };
    refresh();
  });
}
function prepCand(c) {
  const xs = c.pts.filter((_, k) => k % 2 === 0), ys = c.pts.filter((_, k) => k % 2 === 1);
  return { ...c, x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys), removed: false };
}
function polyDistance(p, x, y) {
  // 0 inside the polygon, else the distance to its outline (world px)
  let inside = false, best = Infinity;
  for (let i = 0, j = p.length - 2; i < p.length; j = i, i += 2) {
    const xi = p[i], yi = p[i + 1], xj = p[j], yj = p[j + 1];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
    const dx = xj - xi, dy = yj - yi, L = dx * dx + dy * dy || 1;
    const t = Math.max(0, Math.min(1, ((x - xi) * dx + (y - yi) * dy) / L));
    best = Math.min(best, Math.hypot(x - (xi + t * dx), y - (yi + t * dy)));
  }
  return inside ? 0 : best;
}

// ============================================================== results ====
let currentResult = null;
// The view open in the results area ("home", "table", "qa", ..., or a step
// view such as "axes"). Tools (Individual Edit, Corner Assistant, Stitch)
// remember it and return to it when they close.
let currentTab = "home";
const TAB_BUTTONS = ["home", "table", "qa", "cmap", "3d", "compare"];
async function showResults(f, tab = "home") {
  const r = f.result;
  currentResult = f;
  setSteps(r.steps || {});
  $("stepFile").textContent = f.name;
  const stem = titleOf(f);
  setMain(`${stem}: ${r.n_hv} indents` + (r.n_blank ? `, ${r.n_blank} blank` : ""),
          r.mean !== null ? `mean ${r.mean.toFixed(1)} HV, SD ${r.sd.toFixed(1)} · ${r.px_per_mm.toFixed(2)} px/mm` : "");
  $("tabs").classList.remove("hidden");
  // Condensed HV matrix, laid out like the sample (top row first), with the
  // average X of each column and Y of each row in the headers.
  const name = titleOf(f);
  $("summary").textContent = `${name}: ${r.n_hv} indents` + (r.n_blank ? `, ${r.n_blank} blank` : "") +
    (r.mean !== null ? ` | mean ${r.mean.toFixed(1)} HV, SD ${r.sd.toFixed(1)}` : "") + ` | ${r.px_per_mm.toFixed(2)} px/mm`;
  const vals = r.cells.filter((c) => c.HV !== null && c.HV !== undefined).map((c) => c.HV);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const byRC = new Map(r.cells.map((c) => [c.row + "," + c.col, c]));
  const mean = (xs) => { const v = xs.filter((x) => x !== null && x !== undefined); return v.length ? v.reduce((s, x) => s + x, 0) / v.length : null; };
  const t = $("hvTable"); t.innerHTML = "";
  const head = t.insertRow();
  head.append(el("th", { textContent: "Row / Col" }));
  for (let j = 1; j <= r.cols; j++) {
    const mx = mean(r.cells.filter((c) => c.col === j).map((c) => c.X));
    head.append(el("th", {}, ["Col " + j, el("small", { textContent: mx === null ? "" : `X ≈ ${mx.toFixed(2)}` })]));
  }
  for (let i = r.rows; i >= 1; i--) {
    const tr = t.insertRow();
    const my = mean(r.cells.filter((c) => c.row === i).map((c) => c.Y));
    tr.append(el("th", {}, ["Row " + i, el("small", { textContent: my === null ? "" : `Y ≈ ${my.toFixed(2)}` })]));
    for (let j = 1; j <= r.cols; j++) {
      const c = byRC.get(i + "," + j), td = tr.insertCell();
      if (!c || c.HV === null || c.HV === undefined) { td.className = "blank"; continue; }
      td.textContent = c.HV.toFixed(1) + (c.flag ? " *" : "") + (c.edited ? " †" : "");
      td.style.background = hvColour(c.HV, lo, hi);
      td.onmouseenter = () => $("cellInfo").textContent =
        `Row ${i}, Col ${j}: X = ${c.X.toFixed(3)} mm, Y = ${c.Y.toFixed(3)} mm, d1 = ${c.d1.toFixed(1)} µm, d2 = ${c.d2.toFixed(1)} µm, HV = ${c.HV.toFixed(1)}`;
    }
  }
  // Full listing: every indent with its exact position and diagonals.
  const list = r.cells.slice().sort((p, q) => p.col - q.col || p.row - q.row);
  const lt = $("listTable"); lt.innerHTML = "";
  const lh = lt.insertRow();
  for (const h of ["No", "Row", "Col", "X (mm)", "Y (mm)", "d1 (µm)", "d2 (µm)", "HV", ""]) lh.append(el("th", { textContent: h }));
  const fx = (v, d) => (v === null || v === undefined ? "" : v.toFixed(d));
  list.forEach((c, k) => {
    const tr = lt.insertRow();
    for (const v of [k + 1, c.row, c.col, fx(c.X, 3), fx(c.Y, 3), fx(c.d1, 1), fx(c.d2, 1), fx(c.HV, 1),
                     (c.HV == null ? "blank" : "") + (c.flag ? "*" : "") + (c.edited ? " †" : "")]) tr.insertCell().textContent = v;
  });
  const copy = (text, what) => navigator.clipboard.writeText(text).then(
    () => { $("copyMsg").textContent = `Copied ${what}. Paste with Ctrl+V.`; $("copyMsg").className = "msg good"; },
    () => { $("copyMsg").textContent = "Copying is blocked by the browser."; $("copyMsg").className = "msg bad"; });
  $("copyVals").onclick = () => {
    const lines = [];
    for (let i = r.rows; i >= 1; i--) {
      const row = [];
      for (let j = 1; j <= r.cols; j++) { const c = byRC.get(i + "," + j); row.push(c && c.HV != null ? c.HV.toFixed(1) : ""); }
      lines.push(row.join("\t"));
    }
    copy(lines.join("\n"), `the ${r.rows} x ${r.cols} HV matrix (values only, top row first)`);
  };
  $("copyPos").onclick = () => copy(["Row\tCol\tX_mm\tY_mm\td1_um\td2_um\tHV"].concat(list.map((c) =>
    [c.row, c.col, fx(c.X, 3), fx(c.Y, 3), fx(c.d1, 1), fx(c.d2, 1), fx(c.HV, 1)].join("\t"))).join("\n"),
    `all ${list.length} indents with their positions and diagonals`);
  $("copyMsg").textContent = "";
  showTab(viewAvailable(tab, f) ? tab : "home");
}
/** Back to the results after a tool closes: the same view if the same image
    is still selected, otherwise that image's Home (or the welcome screen). */
function returnToResults(tab) {
  const f = S.files[S.sel];
  if (f && f.result) { showResults(f, f === currentResult ? tab : "home"); return; }
  showStage("welcome"); setActions(); setSteps({});
  setMain(f ? f.name + ": not analysed yet" : "Add one or more images to start.");
}
/** Top-right buttons for results: optional view-specific buttons, then downloads. */
function showResultActions(f, extra = []) {
  const r = f.result;
  const files = Object.keys(r.files);
  const csv = files.find((n) => n.endsWith("_HV_results.csv"));
  const dl = (n) => download(outName(f, n), r.files[n]);
  const dlMain = el("button", { textContent: "Download CSV", className: "primary", onclick: () => dl(csv) });
  const menu = el("div", { className: "menu hidden" });
  const order = (n) => (n.includes("_HV_log") ? 0 : n.includes("_HV_QA") ? 1 : 2);
  const label = (n) => outName(f, n).replace("_HV_QA.jpg", "_HV_QA.jpg (indent measurements)")
                                    .replace("_stage4_candidates.png", "_stage4_candidates.png (indents)");
  for (const n of files.filter((x) => x !== csv).sort((a, b) => order(a) - order(b) || a.localeCompare(b)))
    menu.append(el("button", { textContent: label(n), onclick: () => dl(n) }));
  menu.append(el("button", { textContent: "All files", onclick: () => files.forEach((n, k) => setTimeout(() => dl(n), k * 300)) }));
  const more = el("button", { textContent: "More files ▾" });
  more.onclick = (e) => { e.stopPropagation(); menu.classList.toggle("hidden"); };
  const wrap = el("div", { className: "menuWrap" }, [more, menu]);
  setActions(el("div", { className: "q", textContent: f.stitched ? "Stitched sample." : `Finished in ${r.total_s.toFixed(1)} s.` }),
             ...extra, wrap, dlMain);
}

// Pictures from the analysis steps, opened from the Steps list in the sidebar.
const STEP_VIEWS = { axes: "axes", scale: "scale", indents: "cands", grid: "grid", results: "qa" };
const pickFile = (f, suffix) => Object.keys(f.result.files).find((n) => n.endsWith(suffix));
function viewAvailable(tab, f) {
  if (!f || !f.result) return false;
  const r = f.result;
  if (TAB_BUTTONS.includes(tab)) return tab !== "qa" || !!pickFile(f, "_HV_QA.jpg");
  if (f.stitched) return false;
  if (tab === "axes") return !!r.axes;
  if (tab === "scale") return !!(r.scale && r.scale.crop);
  if (tab === "cands") return !!pickFile(f, "_stage4_candidates.png");
  if (tab === "grid") return !!r.grid;
  return false;
}
function refreshStepLinks() {
  const f = currentResult, idle = !S.busy && f && S.files[S.sel] === f;
  let any = false;
  document.querySelectorAll("#steps li").forEach((li) => {
    const st = li.dataset.state, view = STEP_VIEWS[li.dataset.step];
    const link = !!(idle && (st === "done" || st === "skipped") && viewAvailable(view, f));
    li.classList.toggle("link", link);
    li.classList.toggle("viewing", link && $("tabs").classList.contains("hidden") === false && currentTab === view);
    li.tabIndex = link ? 0 : -1;
    li.title = link ? "Show this step’s picture" : "";
    any = any || link;
  });
  $("stepHint").classList.toggle("hidden", !any);
}
const STEP_TEXT = {
  axes: (f) => ["Sample axes", "Yellow = bottom edge, cyan = left edge, magenta = origin, red = X axis, green = Y axis."],
  scale: (f) => {
    const sc = f.result.scale;
    return ["Scale bar", `${Number(sc.value_mm).toFixed(3).replace(/\.?0+$/, "")} mm = ${Number(sc.length_px).toFixed(2)} px  →  ` +
            `${f.result.px_per_mm.toFixed(2)} px/mm` + (sc.read ? `   (label read as “${sc.read}”)` : "") +
            (sc.checked ? "   — confirmed by you" : "   — confirmed automatically")];
  },
  cands: (f) => ["Indents found", "Green = accepted, orange = undecided, red = rejected (pores, cracks, debris)."],
  grid: (f) => ["Grid", "Green circle = indent on the expected row/column position; magenta X = missing; orange = extra."],
};

async function showTab(tab) {
  const f = currentResult;
  if (!f) return;
  currentTab = tab;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
  refreshStepLinks();
  const my = ++viewSeq;
  if (tab === "home") return showHome(f, my);
  if (tab === "compare") return showCompare(f, my);
  if (tab === "cmap") return showColourMap(f, my);
  if (tab === "3d") return show3D(f, my);
  const text = STEP_TEXT[tab] && STEP_TEXT[tab](f);
  showResultActions(f, text ? [el("div", { className: "q", textContent: text[0] + ": " + text[1] })] : []);
  if (tab === "table") return showStage("table");
  showStage("viewer");
  viewer.clear();            // nothing from the previous view stays on screen while this one loads
  const files = f.result.files;
  // (a large image takes a moment to decode: show it only if this view is still wanted)
  const show = (img) => { if (my === viewSeq) viewer.setImage(img); };
  try {
    if (tab === "qa") show(await bitmap(files[pickFile(f, "_HV_QA.jpg")], "image/jpeg"));
    if (tab === "axes") show(await bitmap(f.result.axes));
    if (tab === "scale") show(await bitmap(f.result.scale.crop));
    if (tab === "cands") show(await bitmap(files[pickFile(f, "_stage4_candidates.png")]));
    if (tab === "grid") show(await bitmap(f.result.grid));
  } catch (e) { if (my === viewSeq) setMain(titleOf(f) + ": this picture could not be shown", e.message); }
}
document.querySelectorAll("#tabs button").forEach((b) => b.onclick = () => showTab(b.dataset.tab));
document.querySelectorAll("#steps li").forEach((li) => {
  const open = () => { if (li.classList.contains("link")) showTab(STEP_VIEWS[li.dataset.step]); };
  li.onclick = open;
  li.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } };
});

// ================================================================ tools ====
$("editBtn").onclick = () => openIndividualEdit();
$("stitchBtn").onclick = () => openStitch();
$("assistBtn").onclick = $("assistBtn2").onclick = () => openAssistant();
$("cmpBtn").onclick = () => {
  if (!currentResult) { setMain("Compare: first select an analysed image in the list."); return; }
  $("cmpFile").click();
};
$("cmpFile").addEventListener("change", async () => {
  const file = $("cmpFile").files[0];
  $("cmpFile").value = "";
  if (!file || !currentResult) return;
  const desk = (await file.text()).trim().split(/\r?\n/).slice(1).map((l) => l.split(","))
    .map((p) => ({ x: Number(p[0]), y: Number(p[1]), hv: p[2] === "" ? null : Number(p[2]), raw: p[2] }));
  const web = currentResult.result.results.map((r) => ({ x: r.X_mm, y: r.Y_mm, hv: r.HV ?? null,
                                                          raw: r.HV == null ? "" : r.HV.toFixed(1) }));
  let matched = 0, same = 0, maxd = 0, sumd = 0, unmatched = 0;
  for (const d of desk) {
    let best = null, bd = Infinity;
    for (const w of web) { const dist = Math.hypot(w.x - d.x, w.y - d.y); if (dist < bd) { bd = dist; best = w; } }
    if (!best || bd > 0.05) { unmatched++; continue; }
    matched++;
    if (best.raw === d.raw) same++;
    if (best.hv !== null && d.hv !== null) { const diff = Math.abs(best.hv - d.hv); maxd = Math.max(maxd, diff); sumd += diff; }
  }
  const ok = matched === desk.length && same === matched && desk.length === web.length;
  const text = ok ? `IDENTICAL: all ${matched} indents have the same HV as the desktop CSV (${file.name}).`
    : `${matched} of ${desk.length} desktop indents matched by position; ${same} with exactly the same HV. ` +
      `Largest HV difference ${maxd.toFixed(2)}, mean ${(sumd / Math.max(1, matched)).toFixed(3)}.` +
      (unmatched ? ` ${unmatched} not matched (different settings or decisions?).` : "");
  appendLog("COMPARE: " + text);
  setMain(ok ? "Compare: IDENTICAL" : "Compare: differences found", text);
});

// ======================================================== diagnostics ======
let engineLoad = null;
function renderDiag() {
  const L = [];
  if (engineLoad !== null) L.push(`Engine load time: ${engineLoad.toFixed(1)} s (cached by the browser after the first visit)`);
  L.push(`Memory reserved by the engine (peak so far): ${heapMB} MB of ${MEMORY_LIMIT_MB} MB`);
  for (const f of S.files) {
    if (!f.result) { L.push(`${f.name}: ${f.status}`); continue; }
    if (f.stitched) { L.push(`${f.name}: stitched sample, ${f.result.n_hv} indents`); continue; }
    const r = f.result;
    L.push(`${f.name}: ${r.size}; ${r.n_hv} indents; total ${r.total_s.toFixed(1)} s`);
    for (const [k, v] of Object.entries(r.times)) L.push(`   stage ${k}: ${v.toFixed(2)} s`);
  }
  if (performance.memory) L.push(`Page memory: ${(performance.memory.usedJSHeapSize / 1e6).toFixed(0)} MB`);
  L.push(`Version ${APP_VERSION}; ${navigator.userAgent}`);
  $("diag").textContent = L.join("\n");
}

// ============================================================== startup ====
(async () => {
  $("appVersion").textContent = APP_VERSION;
  showStage("welcome");
  try {
    const r = await call("init");
    engineLoad = r.seconds;
    S.ready = true;
    try { await pushAssistantToEngine(); await refreshAssistantLine(); }
    catch (e) { appendLog("Corner assistant data could not be read from this browser: " + e.message); }
    setStatus(`Ready (engine loaded in ${r.seconds.toFixed(1)} s)`, "ready");
  } catch (e) {
    setStatus("Engine could not load: " + e.message, "error");
    appendLog("The measurement engine could not be loaded: " + e.message + " (check the internet connection and reload).");
  }
  renderFiles(); renderMemory(); renderDiag();
})();
