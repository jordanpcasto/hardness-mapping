/*
 assistant.js - the Corner Assistant in the browser.
 Labels (reviewed indents from Individual Edit, or imported from a desktop
 bundle) and the trained model are kept in this browser (store.js).
 Training runs the same Python code as the desktop (hv_core.train_assistant).
 Bundles use the same format as the desktop's export_corner_assistant.py.
*/
const BUNDLE_FORMAT = "hv-corner-assistant-bundle-1";
const MIN_LABELS = 20;

function modelInfo(text) {
  try { const m = JSON.parse(text); return { ok: true, chosen: m.chosen, version: m.version, n: m.n_indents, images: m.n_images }; }
  catch (e) { return { ok: false }; }
}
async function pushAssistantToEngine() {
  const model = await HVStore.getKV("model"), enabled = await HVStore.getKV("enabled");
  const usable = model && modelInfo(model).chosen && modelInfo(model).chosen !== "none";
  return call("set_assistant", [model || "", !!(enabled && usable)]);
}
async function refreshAssistantLine() {
  const n = await HVStore.countLabels(), model = await HVStore.getKV("model"), on = await HVStore.getKV("enabled");
  const mi = model ? modelInfo(model) : null;
  $("assistLine").textContent = `Assistant: ${mi && mi.chosen !== "none" && on ? "ON" : "off"}` +
    (mi ? ` (model ${mi.version}, ${mi.chosen})` : " (no model)") + ` · ${n} labelled indents`;
}
function toB64(bytes) {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(s);
}
function fromB64(b64) {
  const s = atob(b64), out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
}

async function openAssistant() {
  if (S.busy) return;
  viewSeq++;
  S.busy = true; renderFiles();
  $("tabs").classList.add("hidden");
  showStage("assist");
  setMain("Corner Assistant", "Learns where YOU place tips, from indents you reviewed in Individual Edit (or imported).");
  const P = $("assistPanel");
  const info = el("p", { className: "summary" }), modelP = el("p"), msg = el("p", { className: "msg" });
  const onBox = el("input", { type: "checkbox" });
  const onLabel = el("label", { className: "check" }, [onBox, " Use the assistant when analysing images"]);
  const report = el("pre", { className: "report" });
  P.innerHTML = "";
  P.append(info, modelP, onLabel, msg, el("h3", { textContent: "Last training report" }), report,
           el("p", { className: "hint", textContent:
             "Labels and the model are stored in this browser on this computer. Export a bundle regularly " +
             "as a backup; the same bundle format works with the desktop program's export script." }));
  async function refresh() {
    const recs = await HVStore.allLabels();
    const imgs = new Set(recs.map((r) => r.image_id)).size;
    const ed = recs.filter((r) => r.json.review === "edited").length;
    info.textContent = `Labelled: ${recs.length} indents (${4 * recs.length} corners) from ${imgs} image(s); ` +
      `${ed} corrected, ${recs.length - ed} confirmed correct.` +
      (recs.length < MIN_LABELS ? `  Training needs at least ${MIN_LABELS}.` : "");
    const model = await HVStore.getKV("model"), mi = model ? modelInfo(model) : null;
    const usable = mi && mi.chosen && mi.chosen !== "none";
    modelP.textContent = !mi ? "Trained model: none yet." :
      `Trained model: version ${mi.version} (${mi.chosen}), ${mi.n} indents from ${mi.images} image(s).` +
      (usable ? "" : "  It did not beat the current method, so it cannot be switched on.");
    onBox.disabled = !usable;
    onBox.checked = !!(usable && (await HVStore.getKV("enabled")));
    report.textContent = (await HVStore.getKV("report")) || "(not trained in this browser yet)";
    await refreshAssistantLine();
  }
  onBox.onchange = async () => { await HVStore.setKV("enabled", onBox.checked); await pushAssistantToEngine(); await refresh();
    msg.textContent = onBox.checked ? "Switched on: it applies to images analysed from now on (re-run images to apply it)." : "Switched off.";
    appendLog(`Corner assistant switched ${onBox.checked ? "ON" : "off"}.`); };

  const B = (label, fn, cls = "") => el("button", { textContent: label, className: cls, onclick: fn });
  async function train() {
    const recs = await HVStore.allLabels();
    if (recs.length < MIN_LABELS) { msg.textContent = `Training not started: ${recs.length} labelled indents so far; at least ${MIN_LABELS} are needed.`; msg.className = "msg bad"; return; }
    msg.textContent = `Training on ${recs.length} indents…`; msg.className = "msg";
    try {
      const r = await call("train", [JSON.stringify(recs.map((x) => x.json))]);
      await HVStore.setKV("model", r.model);
      await HVStore.setKV("report", r.report);
      appendLog("CORNER ASSISTANT training:\n" + r.report);
      if (r.chosen !== "none") {
        const on = window.confirm("The trained assistant beat your current method on images it was not trained on. Switch it on for future analyses?\n\n(Re-run images to apply it.)");
        await HVStore.setKV("enabled", on);
      } else await HVStore.setKV("enabled", false);
      await pushAssistantToEngine();
      msg.textContent = `Trained: model version ${r.version}.`; msg.className = "msg good";
    } catch (e) { msg.textContent = "Training failed: " + e.message; msg.className = "msg bad"; }
    await refresh();
  }
  async function importBundle(file) {
    msg.textContent = "Reading " + file.name + "…"; msg.className = "msg";
    try {
      const b = JSON.parse(await file.text());
      if (b.bundle_format !== BUNDLE_FORMAT) throw new Error("not a Corner Assistant bundle");
      const recs = [];
      let skipped = 0;
      (b.records || []).forEach((r, i) => {
        const json = Object.fromEntries(Object.entries(r).filter(([k]) => !k.endsWith("_b64") && k !== "_source_folder"));
        if (!json.image_id || !json.features || !json.label_tips) { skipped++; return; }
        // Records without an indent number still get a unique, stable key.
        const ind = json.indent !== undefined ? json.indent : "rec" + i;
        recs.push({ key: json.image_id + "/" + ind, image_id: json.image_id, folder: r._source_folder || "",
                    json, patch: r.patch_png_b64 ? fromB64(r.patch_png_b64) : null,
                    norm: r.norm_patch_png_b64 ? fromB64(r.norm_patch_png_b64) : null });
      });
      await HVStore.putLabels(recs);
      let modelNote = "";
      if (b.model) {
        const existing = await HVStore.getKV("model");
        if (!existing || window.confirm("The bundle contains a trained model. Replace the model in this browser with it?")) {
          await HVStore.setKV("model", JSON.stringify(b.model));
          const usable = b.model.chosen && b.model.chosen !== "none";
          await HVStore.setKV("enabled", !!(usable && b.config && b.config.enabled));
          const rep = Object.values(b.training_reports || {}).pop();
          if (rep) await HVStore.setKV("report", rep);
          modelNote = ` and model ${b.model.version} (${b.model.chosen})`;
        }
      }
      await pushAssistantToEngine();
      msg.textContent = `Imported ${recs.length} labelled indents${modelNote} from ${file.name}.` +
        (skipped ? ` ${skipped} record(s) skipped (incomplete).` : ""); msg.className = "msg good";
      appendLog("Corner assistant: " + msg.textContent);
    } catch (e) { msg.textContent = "Import failed: " + e.message; msg.className = "msg bad"; }
    await refresh();
  }
  async function exportBundle() {
    const recs = await HVStore.allLabels(), model = await HVStore.getKV("model");
    const enabled = !!(await HVStore.getKV("enabled")), report = await HVStore.getKV("report");
    const bundle = {
      bundle_format: BUNDLE_FORMAT, exported: new Date().toISOString().replace("T", " ").slice(0, 19),
      assistant_folder: "(web browser)", dataset_folder: "(web browser)",
      config: { enabled }, model: model ? JSON.parse(model) : null,
      training_reports: report ? { "training_report_web.txt": report } : {},
      includes_patch_images: true, n_records: recs.length,
      n_images: new Set(recs.map((r) => r.image_id)).size,
      records: recs.map((r) => Object.assign({}, r.json, { _source_folder: r.folder || "" },
        r.patch ? { patch_png_b64: toB64(r.patch) } : {}, r.norm ? { norm_patch_png_b64: toB64(r.norm) } : {})),
    };
    download("hv_corner_assistant_bundle.json", new TextEncoder().encode(JSON.stringify(bundle)));
    msg.textContent = `Exported ${recs.length} labelled indents` + (model ? " and the model" : "") + "."; msg.className = "msg good";
  }
  const imp = el("input", { type: "file", accept: ".json", hidden: true });
  imp.onchange = () => { const f = imp.files[0]; imp.value = ""; if (f) importBundle(f); };
  const close = () => { S.busy = false; renderFiles(); const f = S.files[S.sel];
                        if (f && f.result) showResults(f); else { showStage("welcome"); setActions(); setMain("Add one or more images to start."); } };
  setActions(B("Import bundle…", () => imp.click()), B("Export bundle", exportBundle),
             B("Clear all labels…", async () => { if (window.confirm("Delete ALL labelled indents stored in this browser? (Export a bundle first if you may need them.)")) { await HVStore.clearLabels(); await refresh(); } }),
             el("div", { className: "spacer" }), imp, B("Close", close), B("Train assistant", train, "primary"));
  P._import = importBundle; P._train = train; P._export = exportBundle; P._refresh = refresh;  // (used by tests)
  await refresh();
}
