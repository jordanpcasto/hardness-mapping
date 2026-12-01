/*
 model3d.js - the hardness relief as a 3D model (port of the desktop 3D
 window). The engine supplies the interpolated surface grid and builds the
 STL file (identical to the desktop); this file draws the model with the
 same orthographic painter's renderer, lighting, view cube and controls.
   Left-drag = rotate, right/middle-drag = pan, wheel = zoom.
   View cube: click a face = view normal to it, a corner dot = corner view.
*/
const M3D = (() => {
  // ------------------------------------------------------------ geometry
  const VIEWS = { TOP: [0, 0], BOTTOM: [0, -180], FRONT: [0, -90], BACK: [180, -90],
                  RIGHT: [-90, -90], LEFT: [90, -90], ISO: [45, -54.7356] };   // ISO = TOP/FRONT/LEFT corner
  const VF = [[1, 0, 0], [0, 0, 1], [0, -1, 0]];                                 // viewer frame (desktop VIEWER_FRAME)
  const CUBE = [["TOP", [0, 0, 1], [1, 0, 0], [0, 1, 0]], ["BOTTOM", [0, 0, -1], [1, 0, 0], [0, -1, 0]],
                ["FRONT", [0, -1, 0], [1, 0, 0], [0, 0, 1]], ["BACK", [0, 1, 0], [-1, 0, 0], [0, 0, 1]],
                ["RIGHT", [1, 0, 0], [0, 1, 0], [0, 0, 1]], ["LEFT", [-1, 0, 0], [0, -1, 0], [0, 0, 1]]];
  const rad = Math.PI / 180;
  const mul = (A, B) => A.map((r) => [0, 1, 2].map((j) => r[0] * B[0][j] + r[1] * B[1][j] + r[2] * B[2][j]));
  const T = (A) => [0, 1, 2].map((i) => [A[0][i], A[1][i], A[2][i]]);
  const mv = (A, v) => [A[0][0] * v[0] + A[0][1] * v[1] + A[0][2] * v[2], A[1][0] * v[0] + A[1][1] * v[1] + A[1][2] * v[2],
                        A[2][0] * v[0] + A[2][1] * v[1] + A[2][2] * v[2]];
  function rot(azim, elev) {          // desktop _rot: Rx(elev) @ Rz(azim)
    const a = azim * rad, e = elev * rad;
    const Rz = [[Math.cos(a), -Math.sin(a), 0], [Math.sin(a), Math.cos(a), 0], [0, 0, 1]];
    const Rx = [[1, 0, 0], [0, Math.cos(e), -Math.sin(e)], [0, Math.sin(e), Math.cos(e)]];
    return mul(Rx, Rz);
  }
  const viewR = (name) => mul(rot(...VIEWS[name]), T(VF));

  /** Closed mesh of a height field (port of hv_core.heightfield_mesh). */
  function buildMesh(g, height) {
    const nx = g.xs.length, ny = g.ys.length;
    const V = (ix, iy, top) => [g.xs[ix], g.ys[iy], top ? height(g.hv[iy * nx + ix]) : 0];
    const H = (ix, iy) => g.hv[iy * nx + ix];
    const tris = [], kinds = [], hvs = [];
    const add = (a, b, c, k, hv) => { tris.push(a, b, c); kinds.push(k); hvs.push(hv); };
    for (let iy = 0; iy < ny - 1; iy++) for (let ix = 0; ix < nx - 1; ix++) {
      const v00 = V(ix, iy, 1), v10 = V(ix + 1, iy, 1), v01 = V(ix, iy + 1, 1), v11 = V(ix + 1, iy + 1, 1);
      add(v00, v10, v11, 0, (H(ix, iy) + H(ix + 1, iy) + H(ix + 1, iy + 1)) / 3);
      add(v00, v11, v01, 0, (H(ix, iy) + H(ix + 1, iy + 1) + H(ix, iy + 1)) / 3);
      const b00 = V(ix, iy, 0), b10 = V(ix + 1, iy, 0), b01 = V(ix, iy + 1, 0), b11 = V(ix + 1, iy + 1, 0);
      add(b00, b11, b10, 2, NaN); add(b00, b01, b11, 2, NaN);
    }
    function wall(line, flip) {          // line(i) -> [top, bottom] vertices along an edge
      const n = line.n;
      for (let i = 0; i < n - 1; i++) {
        const [a, a0] = line(i), [b, b0] = line(i + 1);
        if (flip) { add(a0, b, b0, 1, NaN); add(a0, a, b, 1, NaN); }
        else { add(a0, b0, b, 1, NaN); add(a0, b, a, 1, NaN); }
      }
    }
    const L = (fn, n) => Object.assign(fn, { n });
    wall(L((i) => [V(i, 0, 1), V(i, 0, 0)], nx), false);            // front (y min)
    wall(L((i) => [V(i, ny - 1, 1), V(i, ny - 1, 0)], nx), true);   // back
    wall(L((i) => [V(0, i, 1), V(0, i, 0)], ny), true);             // left (x min)
    wall(L((i) => [V(nx - 1, i, 1), V(nx - 1, i, 0)], ny), false);  // right
    return { tris, kinds, hvs };
  }

  // ------------------------------------------------------------- render
  const LIGHT = (() => { const l = [-0.35, 0.45, 0.82], n = Math.hypot(...l); return l.map((v) => v / n); })();
  function rgbHV(v, lo, hi) {
    const f = Math.min(1, Math.max(0, (v - lo) / (hi - lo || 1)));
    return [99 + (255 - 99) * f, 190 + (235 - 190) * f, 123 + (132 - 123) * f];
  }
  function drawModel(ctx, W, H, m, view, look) {
    ctx.fillStyle = look.dark ? "rgb(25,25,28)" : "#ffffff";
    ctx.fillRect(0, 0, W, H);
    const R = view.R, c = view.centre, n = m.kinds.length;
    const sx = new Float64Array(n * 3), sy = new Float64Array(n * 3), depth = new Float64Array(n), shade = new Float64Array(n);
    const vis = new Uint8Array(n);
    for (let t = 0; t < n; t++) {
      const q = [0, 1, 2].map((k) => mv(R, [m.tris[3 * t + k][0] - c[0], m.tris[3 * t + k][1] - c[1], m.tris[3 * t + k][2] - c[2]]));
      const ux = q[1][0] - q[0][0], uy = q[1][1] - q[0][1], uz = q[1][2] - q[0][2];
      const wx = q[2][0] - q[0][0], wy = q[2][1] - q[0][1], wz = q[2][2] - q[0][2];
      const nx = uy * wz - uz * wy, ny = uz * wx - ux * wz, nz = ux * wy - uy * wx;
      if (!(nz > 1e-12)) continue;                       // faces turned toward the viewer only
      vis[t] = 1;
      const L = Math.hypot(nx, ny, nz);
      shade[t] = 0.38 + 0.62 * Math.min(1, Math.max(0, (nx * LIGHT[0] + ny * LIGHT[1] + nz * LIGHT[2]) / L));
      depth[t] = (q[0][2] + q[1][2] + q[2][2]) / 3;
      for (let k = 0; k < 3; k++) { sx[3 * t + k] = W / 2 + view.pan[0] + q[k][0] * view.zoom; sy[3 * t + k] = H / 2 + view.pan[1] - q[k][1] * view.zoom; }
    }
    const order = [];
    for (let t = 0; t < n; t++) if (vis[t]) order.push(t);
    order.sort((a, b) => depth[a] - depth[b]);          // far to near (painter's algorithm)
    ctx.lineWidth = 0.6;
    for (const t of order) {
      const base = look.hvColours && m.kinds[t] === 0 ? rgbHV(m.hvs[t], look.hvMin, look.hvMax) : look.colour;
      const s = shade[t];
      const col = `rgb(${Math.min(255, Math.floor(base[0] * s))},${Math.min(255, Math.floor(base[1] * s))},${Math.min(255, Math.floor(base[2] * s))})`;
      ctx.fillStyle = col; ctx.strokeStyle = col;        // stroke hides hairline seams between triangles
      ctx.beginPath(); ctx.moveTo(sx[3 * t], sy[3 * t]); ctx.lineTo(sx[3 * t + 1], sy[3 * t + 1]); ctx.lineTo(sx[3 * t + 2], sy[3 * t + 2]);
      ctx.closePath(); ctx.fill(); ctx.stroke();
    }
  }
  /** Combined orientation cube and XYZ axes (port of the desktop's). Returns click targets. */
  function drawCube(ctx, Rc, cx, cy, s, dark) {
    const P = (w) => [cx + w[0] * s, cy - w[1] * s];
    const targets = { faces: [], corners: [] };
    const O = [-1, -1, -1];
    const axes = [["X", [1, 0, 0], "rgb(220,50,50)"], ["Y", [0, 1, 0], "rgb(40,160,60)"], ["Z", [0, 0, 1], "rgb(50,90,230)"]];
    function drawAxes() {
      const o = P(mv(Rc, O.map((v) => v * 1.18)));
      for (const [name, v, col] of axes) {
        const tip = O.map((x, i) => x * 1.18 + v[i] * 3.15), e = P(mv(Rc, tip));
        ctx.strokeStyle = col; ctx.fillStyle = col; ctx.lineWidth = Math.max(2, s / 22);
        ctx.beginPath(); ctx.moveTo(...o); ctx.lineTo(...e); ctx.stroke();
        const ang = Math.atan2(e[1] - o[1], e[0] - o[0]), hl = 0.12 * Math.hypot(e[0] - o[0], e[1] - o[1]);
        ctx.beginPath(); ctx.moveTo(...e);
        ctx.lineTo(e[0] - hl * Math.cos(ang - 0.45), e[1] - hl * Math.sin(ang - 0.45));
        ctx.lineTo(e[0] - hl * Math.cos(ang + 0.45), e[1] - hl * Math.sin(ang + 0.45)); ctx.closePath(); ctx.fill();
        const lab = P(mv(Rc, tip.map((x, i) => x + v[i] * 0.35)));
        ctx.font = `bold ${Math.round(s / 2.6)}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        ctx.fillText(name, ...lab);
      }
    }
    const inFront = mv(Rc, O)[2] > 0;
    if (!inFront) drawAxes();
    const faces = [];
    for (const [name, n, rt, up] of CUBE) {
      const nc = mv(Rc, n);
      if (nc[2] <= 1e-6) continue;
      const cs = [[-1, 1], [1, 1], [1, -1], [-1, -1]].map(([a, b]) => P(mv(Rc, n.map((x, i) => x + a * rt[i] + b * up[i]))));
      faces.push([nc[2], name, cs]);
    }
    faces.sort((a, b) => a[0] - b[0]);
    for (const [d, name, cs] of faces) {
      const g = Math.round(165 + 75 * d);
      ctx.fillStyle = dark ? `rgb(${g - 45},${g - 55},${g - 60})` : `rgb(${g},${g - 6},${g - 10})`;
      ctx.beginPath(); cs.forEach((p, i) => (i ? ctx.lineTo(...p) : ctx.moveTo(...p))); ctx.closePath(); ctx.fill();
      ctx.save();                     // label printed onto the face (affine: orthographic view)
      const S = 120, [tl, tr, , bl] = cs;
      ctx.setTransform(...(() => { const m = (ctx.getTransform && ctx.getTransform()) || { a: 1, b: 0, c: 0, d: 1, e: 0, f: 0 };
        const a = (tr[0] - tl[0]) / S, b = (tr[1] - tl[1]) / S, c2 = (bl[0] - tl[0]) / S, d2 = (bl[1] - tl[1]) / S;
        return [m.a * a + m.c * b, m.b * a + m.d * b, m.a * c2 + m.c * d2, m.b * c2 + m.d * d2, m.a * tl[0] + m.c * tl[1] + m.e, m.b * tl[0] + m.d * tl[1] + m.f]; })());
      ctx.fillStyle = "rgb(45,35,35)"; ctx.font = `bold ${name.length <= 5 ? 26 : 22}px sans-serif`;
      ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(name, S / 2, S / 2);
      ctx.restore();
      ctx.strokeStyle = "rgb(90,75,75)"; ctx.lineWidth = 1;
      ctx.beginPath(); cs.forEach((p, i) => (i ? ctx.lineTo(...p) : ctx.moveTo(...p))); ctx.closePath(); ctx.stroke();
      targets.faces.push([name, cs]);
    }
    for (const sx of [-1, 1]) for (const sy of [-1, 1]) for (const sz of [-1, 1]) {
      const dc = mv(Rc, [sx, sy, sz]);
      if (dc[2] <= 0.2) continue;
      const p = P(dc);
      ctx.fillStyle = "rgb(110,95,95)"; ctx.beginPath(); ctx.arc(...p, Math.max(3, s / 12), 0, 2 * Math.PI); ctx.fill();
      const L = Math.sqrt(3);
      targets.corners.push([[sx / L, sy / L, sz / L], p]);
    }
    if (inFront) drawAxes();
    return targets;
  }
  const inPoly = (pts, x, y) => {
    let inside = false;
    for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
      const [xi, yi] = pts[i], [xj, yj] = pts[j];
      if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  };
  return { VIEWS, VF, rot, viewR, mul, T, mv, buildMesh, drawModel, drawCube, inPoly };
})();

async function show3D(f, my = viewSeq) {
  const src = f.stitched ? "stitched" : "piece:" + f.name;
  showStage("3d");
  $("ctrlPanel").innerHTML = "<p class='hint'>Preparing the 3D model…</p>";
  setMain(f.name + ": 3D model", "Preparing…");
  let info;
  try { info = await call("m3d_open", [src]); }
  catch (e) { if (my === viewSeq) setMain(f.name + ": 3D model not available", e.message); return; }
  if (my !== viewSeq) return;
  setMain(info.title, "Left-drag = rotate · right-drag = pan · wheel = zoom · cube: click a face or corner");
  const canvas = $("c3d"), box = $("c3dBox");
  const st = { scale: info.scale0, off: 0, baseT: info.base_t, res: 5, method: "linear", ext: true,
               colour: [176, 180, 188], hvColours: false, dark: false, hvMin: 0, hvMax: 1, w: 0, d: 0 };
  const view = { R: M3D.viewR("ISO"), zoom: 1, pan: [0, 0], centre: [0, 0, 0] };
  let gridView = null, gridPrev = null, meshView = null, meshPrev = null, targets = { faces: [], corners: [] };
  const height = (hv) => Math.max(hv * st.scale + st.off, 0);
  const P = $("ctrlPanel"); P.innerHTML = "";
  const msg = el("p", { className: "msg" }), dims = el("p", { className: "hint pre" });

  // ---- controls (slider + typed value, as on the desktop)
  function sliderEntry(label, min, max, step, value, onSet, typedMin = -Infinity) {
    const range = el("input", { type: "range", min, max, step, value });
    const box = el("input", { className: "num", value: fmt(value) });
    const hint = el("div", { className: "hint" });
    const api = { range, box, hint, value,
      set(v, silent) { api.value = v; range.value = Math.min(Math.max(v, Number(range.min)), Number(range.max)); box.value = fmt(v); if (!silent) onSet(v); },
      setRange(lo, hi, tmin) { range.min = lo; range.max = hi; typedMin = tmin; range.value = Math.min(Math.max(api.value, lo), hi); } };
    range.oninput = () => api.set(Number(range.value));
    box.onchange = () => { const v = Number(String(box.value).replace(",", ".")); if (!isFinite(v) || v < typedMin) { box.value = fmt(api.value); return; } api.set(v); };
    api.el = el("div", { className: "ctrl" }, [el("label", { textContent: label }), el("div", { className: "row" }, [range, box]), hint]);
    return api;
  }
  function fmt(v) { return Number(v.toPrecision(4)).toString(); }
  const sScale = sliderEntry("Vertical scale (mm of height per 1 HV)", 0.005, 1, 0.005, st.scale, (v) => {
    st.scale = v; st.off = st.baseT - st.hvMin * v; sOff.set(st.off, true); offRange(); changed(); }, 1e-5);
  const sOff = sliderEntry("Base offset (mm, added after scaling)", -10, 10, 0.1, 0, (v) => {
    st.off = v; st.baseT = st.hvMin * st.scale + v; changed(); });
  const sRes = sliderEntry("Surface resolution (points per mm)", 1, 30, 1, st.res, (v) => { st.res = v; surface(false); }, 0.2);
  function offRange() {
    const lo = -st.hvMin * st.scale;
    sOff.setRange(Math.round(lo * 10) / 10, Math.round(lo * 10) / 10 + 20, lo);
    sOff.hint.textContent = `Lowest allowed: ${Number(lo.toPrecision(3))} mm (= -${st.hvMin.toFixed(1)} HV x scale; softest point touches the base)`;
  }
  const radio = (val, label) => { const r = el("input", { type: "radio", name: "m3Method", checked: st.method === val });
    r.onchange = () => { st.method = val; surface(true); }; return el("label", { className: "check" }, [r, label]); };
  const extBox = el("input", { type: "checkbox", checked: st.ext }); extBox.onchange = () => { st.ext = extBox.checked; surface(true); };
  const colIn = el("input", { type: "color", value: "#b0b4bc" });
  colIn.oninput = () => { const h = colIn.value; st.colour = [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)); draw(); };
  const hvBtn = el("button", { textContent: "Hardness colours on top: OFF", className: "small" });
  hvBtn.onclick = () => { st.hvColours = !st.hvColours; hvBtn.textContent = "Hardness colours on top: " + (st.hvColours ? "ON" : "OFF"); hvBtn.classList.toggle("primary", st.hvColours); draw(); };
  const bgBtn = el("button", { textContent: "Background: white", className: "small" });
  bgBtn.onclick = () => { st.dark = !st.dark; bgBtn.textContent = "Background: " + (st.dark ? "black" : "white"); draw(); };
  const cubeBox = el("input", { type: "checkbox", checked: true });
  P.append(el("h3", { textContent: "Height" }), sScale.el, sOff.el, sRes.el,
           el("div", { className: "ctrl" }, [el("label", { textContent: "Interpolation" }), radio("linear", "Linear"), radio("cubic", "Smooth")]),
           el("label", { className: "check" }, [extBox, "Extend to sample edges (extrapolated)"]), dims,
           el("h3", { textContent: "Appearance" }), el("div", { className: "row" }, [el("label", { className: "inl" }, ["Model colour", colIn])]),
           el("div", { className: "row" }, [hvBtn, bgBtn]),
           el("h3", { textContent: "View" }), el("div", { className: "row" }, [
             el("button", { textContent: "Isometric", className: "small", onclick: () => { view.R = M3D.viewR("ISO"); draw(); } }),
             el("button", { textContent: "Fit", className: "small", onclick: () => { fit(); draw(); } })]),
           el("label", { className: "check" }, [cubeBox, "Include orientation cube in saved image"]),
           el("p", { className: "warnText", textContent: "Surface between indents is interpolated; with 'Extend to sample edges' it is extrapolated beyond them (estimates, not measurements)." }),
           msg);

  // ---- data
  async function surface(rangeChanged) {
    if (rangeChanged || !gridView) {
      const r = await call("m3d_hv_range", [st.method, st.ext]);
      st.hvMin = r.hv_min; st.hvMax = r.hv_max; st.w = r.w; st.d = r.d;
      st.off = st.baseT - st.hvMin * st.scale; sOff.set(st.off, true); offRange();
    }
    [gridView, gridPrev] = await Promise.all([call("m3d_grid", [160, st.res, st.method, st.ext]), call("m3d_grid", [70, st.res, st.method, st.ext])]);
    changed();
  }
  function rebuild() {
    meshView = M3D.buildMesh(gridView, height); meshPrev = M3D.buildMesh(gridPrev, height);
    let lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    for (const v of meshPrev.tris) for (let i = 0; i < 3; i++) { lo[i] = Math.min(lo[i], v[i]); hi[i] = Math.max(hi[i], v[i]); }
    view.centre = lo.map((v, i) => (v + hi[i]) / 2); view.lo = lo; view.hi = hi;
  }
  function fit() {
    const { lo, hi, centre } = view, R = view.R;
    const xs = [], ys = [];
    for (const x of [lo[0], hi[0]]) for (const y of [lo[1], hi[1]]) for (const z of [lo[2], hi[2]]) {
      const q = M3D.mv(R, [x - centre[0], y - centre[1], z - centre[2]]); xs.push(q[0]); ys.push(q[1]);
    }
    const ex = Math.max(Math.max(...xs) - Math.min(...xs), 1e-6), ey = Math.max(Math.max(...ys) - Math.min(...ys), 1e-6);
    view.zoom = 0.8 * Math.min(cw() / ex, ch() / ey); view.pan = [0, 0];
  }
  let fitted = false;
  function changed() {
    rebuild();
    if (!fitted) { fit(); fitted = true; }
    const lo = height(st.hvMin), hi = height(st.hvMax);
    dims.textContent = `Model: ${st.w.toFixed(2)} x ${st.d.toFixed(2)} mm, height ${lo.toFixed(2)} to ${hi.toFixed(2)} mm\n` +
      `Relief (peak - valley): ${(hi - lo).toFixed(2)} mm  (${(st.hvMax - st.hvMin).toFixed(1)} HV x ${fmt(st.scale)} mm/HV)\n` +
      `Base under the softest point: ${lo.toFixed(2)} mm (unchanged by the scale)` +
      (lo < 0.5 ? "\nWARNING: very thin at the lowest point; raise the base offset for printing." : "");
    dims.style.color = lo < 0.5 ? "var(--warn)" : "";
    draw();
  }

  // ---- drawing
  const cw = () => Math.max(100, Math.floor(box.getBoundingClientRect().width));
  const ch = () => Math.max(100, Math.floor(box.getBoundingClientRect().height));
  const look = () => ({ dark: st.dark, colour: st.colour, hvColours: st.hvColours, hvMin: st.hvMin, hvMax: st.hvMax });
  function draw(quick = false) {
    if (!meshView) return;
    const W = cw(), H = ch(), dpr = window.devicePixelRatio || 1;
    if (canvas.width !== W * dpr || canvas.height !== H * dpr) { canvas.width = W * dpr; canvas.height = H * dpr; canvas.style.width = W + "px"; canvas.style.height = H + "px"; }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    M3D.drawModel(ctx, W, H, quick ? meshPrev : meshView, view, look());
    targets = M3D.drawCube(ctx, M3D.mul(view.R, M3D.VF), W - 95, 95, 34, st.dark);
    if (quick) { clearTimeout(draw._t); draw._t = setTimeout(() => draw(false), 250); }
  }
  const ro = new ResizeObserver(() => { if (!$("c3dBox").classList.contains("hidden")) draw(); }); ro.observe(box);

  // ---- mouse
  let drag = null;
  canvas.onmousedown = (e) => { drag = { x: e.clientX, y: e.clientY, R0: view.R, pan0: view.pan.slice(), btn: e.button, moved: false }; };
  canvas.oncontextmenu = (e) => e.preventDefault();
  const onMove = (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (Math.abs(dx) + Math.abs(dy) <= 2 && !drag.moved) return;
    drag.moved = true;
    if (drag.btn === 0) {              // orbit about the screen axes (as the desktop)
      const ay = dx * 0.4 * Math.PI / 180, ax = dy * 0.4 * Math.PI / 180;
      const Ry = [[Math.cos(ay), 0, Math.sin(ay)], [0, 1, 0], [-Math.sin(ay), 0, Math.cos(ay)]];
      const Rx = [[1, 0, 0], [0, Math.cos(ax), -Math.sin(ax)], [0, Math.sin(ax), Math.cos(ax)]];
      view.R = M3D.mul(M3D.mul(Rx, Ry), drag.R0);
    } else view.pan = [drag.pan0[0] + dx, drag.pan0[1] + dy];
    draw(true);
  };
  const onUp = (e) => {
    if (!drag) return;
    const d = drag; drag = null;
    if (d.moved || d.btn !== 0) return;
    const r = canvas.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
    for (const [dir, p] of targets.corners) if (Math.hypot(x - p[0], y - p[1]) <= 9) return viewCorner(dir);
    for (const [name, pts] of targets.faces.slice().reverse()) if (M3D.inPoly(pts, x, y)) { view.R = M3D.viewR(name); return draw(); }
  };
  window.addEventListener("mousemove", onMove); window.addEventListener("mouseup", onUp);
  canvas.onwheel = (e) => {
    e.preventDefault();
    const f = e.deltaY < 0 ? 1.15 : 1 / 1.15, r = canvas.getBoundingClientRect();
    const m = [e.clientX - r.left - cw() / 2, e.clientY - r.top - ch() / 2];
    view.pan = [m[0] - (m[0] - view.pan[0]) * f, m[1] - (m[1] - view.pan[1]) * f]; view.zoom *= f;
    draw(true);
  };
  function viewCorner(d) {               // desktop view_corner: cube Z kept up on screen
    const e = -Math.acos(Math.max(-1, Math.min(1, d[2]))) * 180 / Math.PI, se = Math.sin(e * Math.PI / 180);
    const a = Math.abs(se) < 1e-9 ? 0 : Math.atan2(d[0] / se, d[1] / se) * 180 / Math.PI;
    view.R = M3D.mul(M3D.rot(a, e), M3D.T(M3D.VF)); draw();
  }

  // ---- exports
  async function exportStl() {
    const lo = height(st.hvMin);
    if (lo <= 0 && !window.confirm("The lowest point has zero thickness above the base, so the model is not printable there. Export anyway?")) return;
    msg.textContent = "Building the STL file…"; msg.className = "msg";
    const r = await call("m3d_stl", [st.res, st.method, st.ext, st.scale, st.off]);
    if (r.n > 4e6 && !window.confirm(`The model has ${r.n.toLocaleString()} triangles (${(r.n * 50 / 1e6).toFixed(0)} MB). Save anyway?`)) return;
    download(outName(f, `${info.name}_HV_relief.stl`), r.stl);
    msg.textContent = `Exported ${r.n.toLocaleString()} triangles (${r.nx} x ${r.ny} surface points). Units mm; z = HV x ${fmt(st.scale)} mm/HV + ${fmt(st.off)} mm; ${st.method} interpolation. ` +
      "File orientation: Z = height (peaks point up), base on Z = 0, X/Y = sample X/Y.";
    msg.className = "msg good";
  }
  async function saveImage() {
    const k = 3, W = cw() * k, H = ch() * k;
    const full = M3D.buildMesh(await call("m3d_grid", [1e9, st.res, st.method, st.ext]), height);
    const c = document.createElement("canvas"); c.width = W; c.height = H;
    const ctx = c.getContext("2d");
    M3D.drawModel(ctx, W, H, full, { R: view.R, zoom: view.zoom * k, pan: [view.pan[0] * k, view.pan[1] * k], centre: view.centre }, look());
    if (cubeBox.checked) M3D.drawCube(ctx, M3D.mul(view.R, M3D.VF), W - 95 * k, 95 * k, 34 * k, st.dark);
    c.toBlob(async (b) => { download(outName(f, `${info.name}_HV_3D.png`), new Uint8Array(await b.arrayBuffer()));
      msg.textContent = `Saved image (${W} x ${H} px).`; msg.className = "msg good"; }, "image/png");
  }
  P._exportStl = exportStl; P._state = st; P._view = view; P._targets = () => targets; P._draw = draw;   // (tests)
  showResultActions(f, [el("button", { textContent: "Export STL", onclick: exportStl }),
                        el("button", { textContent: "Save image", onclick: saveImage })]);
  const cleanup = () => { window.removeEventListener("mousemove", onMove); window.removeEventListener("mouseup", onUp); ro.disconnect(); };
  show3D._cleanup && show3D._cleanup();
  show3D._cleanup = cleanup;            // registered before the slow part, so leaving early still cleans up
  try { await surface(true); }
  catch (e) { if (my === viewSeq) setMain(f.name + ": 3D model not available", e.message); return; }
  if (my !== viewSeq) return;
  sScale.set(st.scale, true);
}
