/*
 edit.js - Individual Edit: check and correct the tips of single indents.
 Overview (top left of the viewer): the sample with every indent numbered and
 coloured (grey = not reviewed, orange = flagged, blue = corrected by you,
 green = confirmed correct). Main viewer: the selected indent at full
 resolution; drag a red tip to move it. Enter = "correct, next".
 Save rewrites the image's CSV / log / QA image and stores every reviewed
 indent as a label for the Corner Assistant (in this browser).
*/
async function openIndividualEdit() {
  const done = S.files.filter((f) => f.status === "done" && f.result && !f.stitched);
  if (!done.length || S.busy) return;
  viewSeq++;            // any image still loading for the previous view is not shown
  const backTab = currentTab;          // Close returns to this view
  S.busy = true; renderFiles();
  $("tabs").classList.add("hidden");
  // Switch to the edit screen at once, with an empty viewer: the previous
  // view's picture must not stay on screen while the indents load (the
  // engine may first have to finish work that view started).
  showStage("viewer");
  viewer.clear();
  setMain("Individual Edit", "Loading the indents…");
  setActions();
  const imgs = new Map();         // name -> {f, data, work, confirmed, resets, patches}
  const undo = [];
  let cur = null, sel = 0, highlightMsg = "";
  const ov = $("overview"), ovCtx = ov.getContext("2d");
  // Overview width: up to 300 px, smaller in a narrow window.
  const ovWidth = () => Math.round(Math.min(300, Math.max(130, (viewer._w || 600) * 0.3)));

  async function loadImage(f) {
    if (!imgs.has(f.name)) {
      const data = await call("edit_list", [f.name]);
      imgs.set(f.name, { f, data, work: new Map(), confirmed: new Set(), resets: new Set(), patches: new Map(),
                         preview: await bitmap(data.preview, "image/jpeg") });
    }
    cur = imgs.get(f.name); sel = 0;
    await selectIndent(0);
  }
  const item = () => cur.data.items[sel];
  const tipsOf = (it) => cur.work.get(it.label) || it.tips;
  function statusOf(it) {
    if (cur.resets.has(it.label)) return it.flagged ? "flagged" : "auto";
    if (cur.work.has(it.label) || it.edited) return "edited";
    if (cur.confirmed.has(it.label) || it.review === "confirmed") return "confirmed";
    return it.flagged ? "flagged" : "auto";
  }
  function numbers(t) {
    const d1 = Math.hypot(t[2] - t[0], t[3] - t[1]), d2 = Math.hypot(t[6] - t[4], t[7] - t[5]);
    const ppm = cur.data.ppm, dmm = (d1 + d2) / 2 / ppm;
    return { d1: d1 / ppm * 1000, d2: d2 / ppm * 1000, hv: 1.8544 * cur.data.load / (dmm * dmm),
             asym: Math.abs(d1 - d2) / ((d1 + d2) / 2) * 100 };
  }

  async function selectIndent(k) {
    sel = (k + cur.data.items.length) % cur.data.items.length;
    const it = item();
    if (!cur.patches.has(it.label)) cur.patches.set(it.label, await bitmap(await call("edit_patch", [cur.f.name, it.label])));
    viewer.setImage(cur.patches.get(it.label), it.patch_w, it.patch_h, 1);
    refresh();
  }

  // ---------------------------------------------------------------- drawing
  const COL = { auto: "#9a9a9a", flagged: "#f08c00", edited: "#2f6ed6", confirmed: "#21a336" };
  function drawOverview() {
    const W = ovWidth(), p = cur.preview, s = W / p.width, h = Math.round(p.height * s);
    ov.width = W; ov.height = h; ov.style.width = W + "px"; ov.style.height = h + "px";
    ovCtx.drawImage(p, 0, 0, W, h);
    const k = cur.data.preview_scale * s;
    cur.data.items.forEach((it, i) => {
      const x = it.cx * k, y = it.cy * k;
      ovCtx.fillStyle = COL[statusOf(it)];
      ovCtx.beginPath(); ovCtx.arc(x, y, 3.5, 0, 2 * Math.PI); ovCtx.fill();
      if (i === sel) { ovCtx.strokeStyle = "#ffe600"; ovCtx.lineWidth = 2; ovCtx.beginPath(); ovCtx.arc(x, y, 8, 0, 2 * Math.PI); ovCtx.stroke(); }
    });
  }
  ov.onclick = (e) => {
    const r = ov.getBoundingClientRect(), k = cur.data.preview_scale * ov.width / cur.preview.width;
    let best = -1, bd = 400;
    cur.data.items.forEach((it, i) => { const d = (it.cx * k - (e.clientX - r.left)) ** 2 + (it.cy * k - (e.clientY - r.top)) ** 2; if (d < bd) { bd = d; best = i; } });
    if (best >= 0) selectIndent(best);
  };
  viewer.overlay = (ctx, toScreen) => {
    const it = item(), t = tipsOf(it), ox = it.patch_x, oy = it.patch_y;
    const P = (k) => toScreen(t[2 * k] - ox, t[2 * k + 1] - oy);
    if (cur.work.has(it.label)) {                // automatic tips, faint, for comparison
      const a = it.auto_tips, A = (k) => toScreen(a[2 * k] - ox, a[2 * k + 1] - oy);
      ctx.strokeStyle = "rgba(200,200,200,.8)"; ctx.lineWidth = 1;
      for (const [i, j] of [[0, 1], [2, 3]]) { ctx.beginPath(); ctx.moveTo(...A(i)); ctx.lineTo(...A(j)); ctx.stroke(); }
    }
    ctx.strokeStyle = "rgba(0,230,120,.9)"; ctx.lineWidth = 1;   // outline through the tips
    ctx.beginPath(); [1, 3, 0, 2].forEach((k, n) => (n ? ctx.lineTo(...P(k)) : ctx.moveTo(...P(k)))); ctx.closePath(); ctx.stroke();
    ctx.lineWidth = 2;
    for (const [i, j, c] of [[0, 1, "#ff8c00"], [2, 3, "#1e78ff"]]) { ctx.strokeStyle = c; ctx.beginPath(); ctx.moveTo(...P(i)); ctx.lineTo(...P(j)); ctx.stroke(); }
    for (let k = 0; k < 4; k++) {
      const [x, y] = P(k);
      ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.arc(x, y, 7, 0, 2 * Math.PI); ctx.fill();
      ctx.fillStyle = "#e60000"; ctx.beginPath(); ctx.arc(x, y, 5, 0, 2 * Math.PI); ctx.fill();
    }
    const L = 0.05 * cur.data.ppm * viewer.zoom, y0 = viewer._h - 16;   // 50 µm scale bar
    ctx.strokeStyle = "#ffff00"; ctx.lineWidth = 3; ctx.beginPath(); ctx.moveTo(12, y0); ctx.lineTo(12 + L, y0); ctx.stroke();
  };

  // ---------------------------------------------------------- dragging tips
  viewer.onPress = (wx, wy) => {
    const it = item(), t = tipsOf(it), tol = 14 / viewer.zoom;
    let best = -1, bd = tol;
    for (let k = 0; k < 4; k++) { const d = Math.hypot(t[2 * k] - it.patch_x - wx, t[2 * k + 1] - it.patch_y - wy); if (d < bd) { bd = d; best = k; } }
    if (best < 0) return null;
    undo.push({ img: cur, label: it.label, prev: cur.work.has(it.label) ? cur.work.get(it.label).slice() : null,
                wasReset: cur.resets.has(it.label), wasConfirmed: cur.confirmed.has(it.label) });
    cur.work.set(it.label, t.slice()); cur.resets.delete(it.label); cur.confirmed.delete(it.label);
    return { k: best };
  };
  viewer.onHandleMove = (h, wx, wy) => {
    const it = item(), t = cur.work.get(it.label);
    t[2 * h.k] = Math.min(Math.max(wx, 0), it.patch_w - 1) + it.patch_x;
    t[2 * h.k + 1] = Math.min(Math.max(wy, 0), it.patch_h - 1) + it.patch_y;
    refresh(false);
  };
  viewer.onHandleUp = () => refresh();
  viewer.onClick = null; viewer.tileProvider = null;

  // ---------------------------------------------------------------- actions
  function nextWhere(want) {
    const n = cur.data.items.length;
    for (const w of [].concat(want)) for (let s = 1; s <= n; s++) {
      const k = (sel + s) % n;
      if (statusOf(cur.data.items[k]) === w) return selectIndent(k);
    }
    highlightMsg = want === "flagged" ? "No more flagged indents that are not yet reviewed."
                                      : "Every indent in this image is reviewed. Save to keep the work.";
    refresh();
  }
  const confirmNext = () => { const it = item(); if (!cur.work.has(it.label)) cur.confirmed.add(it.label); nextWhere(["flagged", "auto"]); };
  function doUndo() {
    const u = undo.pop(); if (!u) return;
    if (u.prev) u.img.work.set(u.label, u.prev); else u.img.work.delete(u.label);
    if (u.wasReset) u.img.resets.add(u.label); else u.img.resets.delete(u.label);
    if (u.wasConfirmed) u.img.confirmed.add(u.label);
    refresh();
  }
  function resetOne() {
    const it = item();
    undo.push({ img: cur, label: it.label, prev: cur.work.has(it.label) ? cur.work.get(it.label).slice() : null,
                wasReset: cur.resets.has(it.label), wasConfirmed: cur.confirmed.has(it.label) });
    cur.work.set(it.label, it.auto_tips.slice()); cur.resets.add(it.label); cur.confirmed.delete(it.label);
    refresh();
  }
  const unsaved = () => [...imgs.values()].some((m) => m.work.size || m.confirmed.size);

  const readout = el("div", { className: "q mono" });
  const sel_ = el("select");
  for (const f of done) sel_.append(el("option", { value: f.name, textContent: f.name }));
  sel_.onchange = () => loadImage(done.find((f) => f.name === sel_.value));
  // (buttons wait until the first indent has loaded; Close always works)
  const B = (label, fn, cls = "") => el("button", { textContent: label, className: cls, onclick: () => { if (cur) fn(); } });
  const saveBtn = B("Save", () => save(), "primary");
  setActions(...(done.length > 1 ? [sel_] : []), readout,
             B("✓ Correct, next", confirmNext, "okBtn"), B("◀", () => selectIndent(sel - 1)), B("▶", () => selectIndent(sel + 1)),
             B("Next to review", () => nextWhere(["flagged", "auto"])), B("Next flagged", () => nextWhere("flagged")),
             B("Undo", doUndo), B("Reset", resetOne), el("button", { textContent: "Close", onclick: () => close() }), saveBtn);
  function refresh(full = true) {
    const it = item(), t = tipsOf(it), n = numbers(t);
    const counts = { edited: 0, confirmed: 0 };
    for (const x of cur.data.items) { const s = statusOf(x); if (s in counts) counts[s]++; }
    const todo = cur.data.items.length - counts.edited - counts.confirmed;
    readout.textContent =
      `#${it.label}  R${it.row} C${it.col} (${statusOf(it)})   now: d1 ${n.d1.toFixed(1)} µm  d2 ${n.d2.toFixed(1)} µm  HV ${n.hv.toFixed(1)}  asym ${n.asym.toFixed(1)} %` +
      `\nautomatic: d1 ${it.auto_d1.toFixed(1)}  d2 ${it.auto_d2.toFixed(1)}  HV ${it.auto_HV.toFixed(1)}   |   ` +
      `this image: ${counts.edited} corrected, ${counts.confirmed} confirmed, ${todo} to review` + (highlightMsg ? "  —  " + highlightMsg : "");
    highlightMsg = "";
    saveBtn.disabled = !unsaved();
    viewer.draw();
    if (full) drawOverview();
  }

  async function save() {
    saveBtn.disabled = true;
    let nLab = 0;
    try {
      for (const m of imgs.values()) {
        if (!m.work.size && !m.confirmed.size) continue;
        setMain("Individual Edit: saving " + m.f.name + "…", m.work.size ? "Redrawing the QA image needs the original file (a few seconds)." : "");
        const changes = Object.fromEntries(m.work);
        let bytes = null;
        if (m.work.size) bytes = new Uint8Array(await m.f.file.arrayBuffer());
        const r = await call("edit_save", [m.f.name, bytes, changes, [...m.confirmed], [...m.resets]], bytes ? [bytes.buffer] : []);
        Object.assign(m.f.result.files, r.files);
        for (const k of ["cells", "results", "n_hv", "n_blank", "mean", "sd"]) m.f.result[k] = r[k];
        nLab += await storeLabels(r.image_id, r.labels);
        m.data = await call("edit_list", [m.f.name]);   // fresh state (review marks, edited values)
        m.work.clear(); m.confirmed.clear(); m.resets.clear();
        appendLog(`Individual Edit saved for ${m.f.name}: ${Object.keys(changes).length} corrected; ${r.n_labels} reviewed indents in the assistant's dataset.`);
      }
      setMain("Individual Edit: saved", `${nLab} reviewed indent(s) stored as Corner Assistant labels in this browser.`);
      await refreshAssistantLine();
      refresh();
    } catch (e) {
      setMain("Individual Edit: saving failed", e.message);
      appendLog("ERROR saving edits: " + e.message);
      saveBtn.disabled = false;
    }
  }
  function keys(e) {
    if (!cur || (e.target && e.target.tagName === "SELECT")) return;
    if (e.key === "Enter") { e.preventDefault(); confirmNext(); }
    else if ((e.ctrlKey || e.metaKey) && e.key === "z") { e.preventDefault(); doUndo(); }
    else if (e.key === "ArrowRight") selectIndent(sel + 1);
    else if (e.key === "ArrowLeft") selectIndent(sel - 1);
  }
  document.addEventListener("keydown", keys);
  function close() {
    if (unsaved() && !window.confirm("Close Individual Edit and discard the unsaved work?")) return;
    document.removeEventListener("keydown", keys);
    ov.classList.add("hidden");
    viewer.clear();
    S.busy = false; renderFiles();
    returnToResults(backTab);
  }

  const start = done.includes(S.files[S.sel]) ? S.files[S.sel] : done[0];
  sel_.value = start.name;
  try {
    await loadImage(start);
  } catch (e) {
    appendLog("Individual Edit could not open: " + e.message);
    setMain("Individual Edit could not open", e.message);
    setActions(el("button", { textContent: "Close", onclick: () => { document.removeEventListener("keydown", keys); ov.classList.add("hidden");
                                  viewer.clear(); S.busy = false; renderFiles(); returnToResults(backTab); } }));
    return;
  }
  ov.classList.remove("hidden");
  setMain("Individual Edit", "Drag a red tip to where the dark impression really ends. Enter = correct, next. Wheel = zoom, drag = pan.");
  refresh();
}

/** Store one image's labels (from the engine) in the browser's dataset. */
async function storeLabels(imageId, labels) {
  const byIndent = new Map();
  for (const l of labels) {
    const m = l.file.match(/^indent_([^._]+)(_norm)?\.(json|png)$/);
    if (!m) continue;
    const r = byIndent.get(m[1]) || { key: imageId + "/" + m[1], image_id: imageId, folder: l.folder };
    if (m[3] === "json") r.json = JSON.parse(new TextDecoder().decode(l.data));
    else if (m[2]) r.norm = l.data; else r.patch = l.data;
    byIndent.set(m[1], r);
  }
  const recs = [...byIndent.values()].filter((r) => r.json);
  await HVStore.putImageLabels(imageId, recs);
  return recs.length;
}
