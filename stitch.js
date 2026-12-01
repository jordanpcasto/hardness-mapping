/*
 stitch.js - arrange analysed images of ONE continuous sample into a layout
 and stitch them (the engine's build_stitched, as on the desktop).
 Drag images from the left into the slots; drag a placed image to another
 slot to move/swap it, or back to the left to remove it. Slot buttons:
 rotate 90 deg counter-clockwise / clockwise, remove. The stitched sample
 then appears in the image list like another analysed image.
*/
let stitchState = null;          // remembered layout {R, C, gap, slots: Map("i,j" -> {idx, k}), names}

async function openStitch() {
  if (S.busy) return;
  viewSeq++;
  const backTab = currentTab;          // Close returns to this view
  S.busy = true; renderFiles();        // (blocks a second click while the list loads)
  const pieces = await call("stitch_pieces");
  if (pieces.length < 2) { S.busy = false; renderFiles(); setMain("Stitch: analyse at least two images first."); return; }
  $("tabs").classList.add("hidden");
  const names = pieces.map((p) => p.name).join("|");
  if (!stitchState || stitchState.names !== names)
    stitchState = { R: 1, C: Math.max(2, pieces.length), gap: 0, slots: new Map(), names };
  const st = stitchState;
  const thumbs = await Promise.all(pieces.map((p) => URL.createObjectURL(new Blob([p.thumb], { type: "image/jpeg" }))));
  const P = $("stitchPanel");
  P.innerHTML = "";
  const list = el("div", { className: "stList" }), grid = el("div", { className: "stGrid" });
  const prevImg = el("img", { className: "stPreview", alt: "" }), status = el("div", { className: "msg" });
  const rIn = el("input", { value: st.R }), cIn = el("input", { value: st.C }), gIn = el("input", { value: st.gap });
  const B = (t, fn, cls = "") => el("button", { textContent: t, onclick: fn, className: "small " + cls });
  const bar = el("div", { className: "stBar" }, [
    el("label", { className: "inl" }, ["Layout rows", rIn]), el("label", { className: "inl" }, ["columns", cIn]),
    B("Set layout", setLayout), el("label", { className: "inl" }, ["Gap between pieces (mm)", gIn]),
    B("Auto-fill in list order", autoFill), B("Clear layout", () => { st.slots.clear(); redraw(); })]);
  P.append(el("div", { className: "stLeft" }, [el("div", { className: "blockHead", textContent: "Images (drag into the layout)" }), list]),
           el("div", { className: "stRight" }, [bar, el("div", { className: "hint", textContent:
             "The top row of slots is the top of the sample. Drag a placed image to move or swap it, or back to the list to remove it." }),
             grid, el("div", { className: "blockHead", textContent: "To-scale preview" }), prevImg, status]));

  const slotOf = (idx) => { for (const [k, v] of st.slots) if (v.idx === idx) return k; return null; };
  function drop(src, target) {            // src: {list: idx} or {slot: "i,j"}; target: "i,j" or null
    if (src.list !== undefined) {
      if (!target) return;
      const old = slotOf(src.list); let k = 0;
      if (old) { k = st.slots.get(old).k; st.slots.delete(old); }
      st.slots.set(target, { idx: src.list, k });
    } else {
      if (!target) st.slots.delete(src.slot);
      else if (target !== src.slot) {
        const a = st.slots.get(src.slot), b = st.slots.get(target);
        st.slots.set(target, a);
        if (b) st.slots.set(src.slot, b); else st.slots.delete(src.slot);
      }
    }
    redraw();
  }
  P._drop = drop;                          // (used by tests)
  const dragData = (e, v) => { e.dataTransfer.setData("text/plain", JSON.stringify(v)); };
  const readDrag = (e) => { try { return JSON.parse(e.dataTransfer.getData("text/plain")); } catch (x) { return null; } };
  list.ondragover = (e) => e.preventDefault();
  list.ondrop = (e) => { e.preventDefault(); const s = readDrag(e); if (s && s.slot) drop(s, null); };

  function setLayout() {
    const R = Number(rIn.value), C = Number(cIn.value), g = Number(String(gIn.value).replace(",", "."));
    if (!(Number.isInteger(R) && Number.isInteger(C) && R >= 1 && C >= 1 && R <= 10 && C <= 10)) { status.textContent = "Rows and columns must be whole numbers from 1 to 10."; status.className = "msg bad"; return; }
    st.R = R; st.C = C; st.gap = isFinite(g) && g >= 0 ? g : 0;
    for (const k of [...st.slots.keys()]) { const [i, j] = k.split(",").map(Number); if (i >= R || j >= C) st.slots.delete(k); }
    redraw();
  }
  gIn.onchange = setLayout;
  function autoFill() {
    const placed = new Set([...st.slots.values()].map((v) => v.idx));
    const todo = pieces.map((p) => p.idx).filter((i) => !placed.has(i));
    for (let i = 0; i < st.R; i++) for (let j = 0; j < st.C; j++) if (!st.slots.has(i + "," + j) && todo.length) st.slots.set(i + "," + j, { idx: todo.shift(), k: 0 });
    redraw();
  }
  const stateForEngine = () => ({ R: st.R, C: st.C, gap: st.gap,
    layout: [...st.slots].map(([key, v]) => { const [i, j] = key.split(",").map(Number); return { i, j, idx: v.idx, k: v.k }; }) });
  let prevTimer = null;
  function redraw() {
    list.innerHTML = "";
    pieces.forEach((p) => {
      const s = slotOf(p.idx);
      const card = el("div", { className: "stCard" + (s ? " placed" : ""), draggable: true }, [
        el("img", { src: thumbs[p.idx], alt: "" }),
        el("div", { className: "stName", textContent: p.name }),
        el("div", { className: "hint", textContent: `${p.rows}×${p.cols} · HV${p.load} · ${p.w_mm.toFixed(1)}×${p.h_mm.toFixed(1)} mm` +
          (s ? ` · placed R${+s.split(",")[0] + 1}C${+s.split(",")[1] + 1}` : "") })]);
      card.ondragstart = (e) => dragData(e, { list: p.idx });
      list.append(card);
    });
    grid.innerHTML = "";
    grid.style.gridTemplateColumns = `repeat(${st.C}, 1fr)`;
    for (let i = 0; i < st.R; i++) for (let j = 0; j < st.C; j++) {
      const key = i + "," + j, v = st.slots.get(key);
      const slot = el("div", { className: "stSlot" + (v ? " full" : "") });
      slot.ondragover = (e) => e.preventDefault();
      slot.ondrop = (e) => { e.preventDefault(); const s = readDrag(e); if (s) drop(s, key); };
      slot.append(el("div", { className: "stSlotHead", textContent: `R${i + 1} C${j + 1}` }));
      if (!v) slot.append(el("div", { className: "stEmpty", textContent: "drop image here" }));
      else {
        const p = pieces[v.idx];
        const img = el("img", { src: thumbs[v.idx], draggable: true, className: "stImg" });
        img.style.transform = `rotate(${-90 * v.k}deg)`;      // k quarter turns counter-clockwise
        img.ondragstart = (e) => dragData(e, { slot: key });
        const tools = el("div", { className: "stTools" }, [
          B("⟲", () => { v.k = (v.k + 1) % 4; redraw(); }), B("⟳", () => { v.k = (v.k + 3) % 4; redraw(); }),
          B("✕", () => { st.slots.delete(key); redraw(); })]);
        slot.append(el("div", { className: "stImgBox" }, [img]), el("div", { className: "stCap", textContent: `${p.name} (${v.k * 90}°)` }), tools);
      }
      grid.append(slot);
    }
    const placed = new Set([...st.slots.values()].map((v) => v.idx));
    const unplaced = pieces.filter((p) => !placed.has(p.idx)).map((p) => p.name);
    const loads = [...new Set([...placed].map((i) => pieces[i].load))];
    status.textContent = `${placed.size} of ${pieces.length} images placed` +
      (unplaced.length ? `; not placed (left out): ${unplaced.join(", ")}` : "") +
      (loads.length > 1 ? `. WARNING: different loads (${loads.join(", ")} kgf): HV values are not strictly comparable.` : "");
    status.className = "msg" + (unplaced.length || loads.length > 1 ? " bad" : "");
    okBtn.disabled = !placed.size;
    clearTimeout(prevTimer);
    prevTimer = setTimeout(async () => {
      if (!st.slots.size) { prevImg.removeAttribute("src"); return; }
      const r = await call("stitch_preview", [stateForEngine()]);
      if (r) prevImg.src = URL.createObjectURL(new Blob([r.png], { type: "image/png" }));
    }, 150);
  }
  async function doStitch() {
    const placed = new Set([...st.slots.values()].map((v) => v.idx));
    const unplaced = pieces.filter((p) => !placed.has(p.idx)).map((p) => p.name);
    if (unplaced.length && !window.confirm("These images are not in the layout and will be left out:\n\n" + unplaced.join("\n") + "\n\nStitch anyway?")) return;
    if (new Set([...placed].map((i) => pieces[i].load)).size > 1 &&
        !window.confirm("The placed images use different loads; HV values are not strictly comparable. Stitch anyway?")) return;
    setMain("Stitching…"); okBtn.disabled = true;
    try {
      const r = await call("stitch_build", [stateForEngine()]);
      const entry = { name: r.name, stitched: true, size: 0, status: "done",
                      settings: { mag: 0, load: r.load, rows: r.rows, cols: r.cols },
                      result: Object.assign(r, { total_s: 0, times: {}, steps: { results: "done" }, size: "stitched" }) };
      S.files = S.files.filter((x) => !x.stitched);
      S.files.push(entry);
      appendLog(`Stitched ${placed.size} images into ${r.name}: ${r.n_hv} indents.`);
      close(entry);
    } catch (e) { setMain("Stitching failed", e.message); okBtn.disabled = false; }
  }
  const okBtn = el("button", { textContent: "Stitch Images", className: "primary", onclick: doStitch });
  function close(selectEntry) {
    S.busy = false;
    if (selectEntry) { S.sel = S.files.indexOf(selectEntry); }
    renderFiles();
    returnToResults(backTab);          // a new stitched sample opens on its Home tab
  }
  setActions(el("div", { className: "q", textContent: "Arrange the images of one continuous sample, then stitch. Pieces butt together edge to edge (plus the gap)." }),
             el("button", { textContent: "Close", onclick: () => close() }), okBtn);
  setMain("Stitch images", `${pieces.length} analysed images available.`);
  showStage("stitch");
  P._stitch = doStitch;                    // (used by tests)
  redraw();
}
