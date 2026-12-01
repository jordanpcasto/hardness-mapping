/*
 cmap.js - interpolated hardness colour map over the sample image (the
 desktop's colour map calculations, run by the engine). Controls on the
 right; exports: interpolated matrix (CSV or clipboard) and the image.
*/
async function showColourMap(f, my = viewSeq) {
  const src = f.stitched ? "stitched" : "piece:" + f.name;
  showStage("viewer", true);
  viewer.clear();
  $("ctrlPanel").innerHTML = "<p class='hint'>Preparing the colour map…</p>";
  setMain(f.name + ": colour map", "Preparing…");
  let info;
  try { info = await call("cmap_open", [src]); }
  catch (e) { if (my === viewSeq) setMain(f.name + ": colour map not available", e.message); return; }
  if (my !== viewSeq) return;
  setMain(info.title, "");
  const st = { rx: 10, ry: 10, method: "linear", ext: true, alpha: 0.7, pts: true };
  const P = $("ctrlPanel"); P.innerHTML = "";
  const warn = el("p", { className: "warnText" }), infoP = el("p", { className: "hint" }), msg = el("p", { className: "msg" });
  const legend = el("canvas", { className: "legend", width: 250, height: 38 });
  function resControl(axis) {
    const range = el("input", { type: "range", min: 1, max: 50, step: 1, value: st[axis] });
    const box = el("input", { value: st[axis], className: "num" });
    range.oninput = () => { st[axis] = Number(range.value); box.value = range.value; schedule(); };
    box.onchange = () => {
      const v = Number(String(box.value).replace(",", "."));
      if (!(v >= 0.1 && v <= 500)) { msg.textContent = "Resolution must be 0.1 to 500 values per mm."; msg.className = "msg bad"; box.value = st[axis]; return; }
      st[axis] = v; range.value = Math.min(Math.max(v, 1), 50); msg.textContent = ""; schedule();
    };
    return el("div", { className: "ctrl" }, [el("label", { textContent: `${axis === "rx" ? "X" : "Y"} resolution (values per mm)` }), el("div", { className: "row" }, [range, box])]);
  }
  const radio = (val, label) => {
    const r = el("input", { type: "radio", name: "cmMethod", checked: st.method === val });
    r.onchange = () => { st.method = val; schedule(); };
    return el("label", { className: "check" }, [r, label]);
  };
  const extBox = el("input", { type: "checkbox", checked: st.ext }); extBox.onchange = () => { st.ext = extBox.checked; schedule(); };
  const ptsBox = el("input", { type: "checkbox", checked: st.pts }); ptsBox.onchange = () => { st.pts = ptsBox.checked; schedule(); };
  const alpha = el("input", { type: "range", min: 0.1, max: 1, step: 0.05, value: st.alpha });
  alpha.oninput = () => { st.alpha = Number(alpha.value); schedule(); };
  P.append(el("h3", { textContent: "Colour map" }), resControl("rx"), resControl("ry"),
           el("div", { className: "ctrl" }, [el("label", { textContent: "Interpolation" }), radio("linear", "Linear"), radio("cubic", "Smooth (spline)")]),
           el("label", { className: "check" }, [extBox, "Extrapolate to sample edges"]),
           el("div", { className: "ctrl" }, [el("label", { textContent: "Opacity" }), alpha]),
           el("label", { className: "check" }, [ptsBox, "Show indents"]),
           legend, warn, infoP, msg);
  let last = null, timer = null, seq = 0;
  const viewToken = my;
  function schedule() { clearTimeout(timer); timer = setTimeout(render, 150); }
  async function render() {
    const my = ++seq;
    const r = await call("cmap_render", [st.rx, st.ry, st.method, st.ext, st.alpha, st.pts]);
    if (my !== seq || viewToken !== viewSeq) return;
    last = r;
    viewer.overlay = null; viewer.onClick = null; viewer.tileProvider = null;
    viewer.setImage(await bitmap(r.png), info.dw, info.dh, 1, true);
    warn.textContent = r.warn; infoP.textContent = r.info;
    drawLegend(r.lo, r.hi);
  }
  function drawLegend(lo, hi) {
    const c = legend.getContext("2d"), w = 230;
    for (let x = 0; x < w; x++) { c.fillStyle = hvColour(lo + (hi - lo) * x / (w - 1), lo, hi); c.fillRect(10 + x, 4, 1, 14); }
    c.fillStyle = getComputedStyle(document.body).color || "#333"; c.font = "11px sans-serif";
    c.fillText(lo.toFixed(1), 6, 33); c.fillText(((lo + hi) / 2).toFixed(1), 10 + w / 2 - 12, 33); c.fillText(hi.toFixed(1) + " HV", 10 + w - 40, 33);
  }
  async function matrix(tabs) {
    if (!last) return null;
    if (last.nx * last.ny > 2e6 && !window.confirm(`This matrix has ${last.nx} x ${last.ny} values and may be slow to open in Excel. Continue?`)) return null;
    if (last.nx + 1 > 16384 && !window.confirm(`${last.nx} columns exceeds Excel's limit of 16,384. Continue anyway?`)) return null;
    return call("cmap_matrix", [st.rx, st.ry, st.method, st.ext, tabs]);
  }
  const exportCsv = async () => { const t = await matrix(false); if (t === null) return;
    download(outName(f, `${info.name}_HV_interpolated_matrix.csv`), new TextEncoder().encode(t));
    msg.textContent = `Exported a ${last.ny} x ${last.nx} matrix (first row X mm, first column Y mm).`; msg.className = "msg good"; };
  const copyM = async () => { const t = await matrix(true); if (t === null) return;
    navigator.clipboard.writeText(t).then(() => { msg.textContent = `Copied a ${last.ny} x ${last.nx} matrix. Paste with Ctrl+V.`; msg.className = "msg good"; },
                                         () => { msg.textContent = "Copying is blocked by the browser."; msg.className = "msg bad"; }); };
  const saveImg = () => { if (!last) return; download(outName(f, `${info.name}_HV_interpolated_map.png`), last.png); msg.textContent = "Image saved."; msg.className = "msg good"; };
  P._exportCsv = exportCsv; P._render = render; P._state = st;     // (used by tests)
  showResultActions(f, [el("button", { textContent: "Export matrix CSV", onclick: exportCsv }),
                        el("button", { textContent: "Copy matrix", onclick: copyM }),
                        el("button", { textContent: "Save image", onclick: saveImg })]);
  await render();
}
