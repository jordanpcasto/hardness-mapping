/*
 compare.js - the Compare tab: agreement between two sets of hardness values
 for the same indents. Choose a reference and a compared method:
   - Automatic method (no corner assistant)
   - Corner assistant (current model; available once a model is trained)
   - Current results (as reported, including hand edits)
   - Uploaded CSV of X, Y, HV (e.g. from the hardness tester), matched to the
     indents by nearest position (same origin: bottom-left corner, mm)
 Statistics: bias, mean/median/RMS % error, limits of agreement, R², Lin's
 CCC, regression, paired tests; plots: parity, Bland-Altman, error
 histogram, error map. Report as PDF; paired values as CSV.
*/
async function showCompare(f, my) {
  const src = f.stitched ? "stitched" : "piece:" + f.name;
  showStage("compare");
  const P = $("comparePanel");
  P.innerHTML = "<p class='hint'>Preparing…</p>";
  let m;
  try { m = await call("compare_methods", [src]); } catch (e) { P.textContent = "Compare not available: " + e.message; return; }
  if (my !== viewSeq) return;
  const opts = [...m.methods, "csv"];
  const sel = (id, value) => {
    const s = el("select", { id });
    for (const k of opts) s.append(el("option", { value: k, textContent: m.names[k] + (k === "csv" && !f.cmpCsv ? " (upload one first)" : "") }));
    s.value = value; return s;
  };
  const hasA = m.methods.includes("assistant");
  const refSel = sel("cmpRef", f.cmpCsv ? "csv" : "auto");
  const testSel = sel("cmpTest", f.cmpCsv ? "current" : hasA ? "assistant" : "current");
  const up = el("input", { type: "file", accept: ".csv,.txt,.tsv", hidden: true });
  const upBtn = el("button", { textContent: "Upload CSV…", className: "small" });
  const csvName = el("span", { className: "hint", textContent: f.cmpCsv ? f.cmpCsv.name : "no CSV uploaded" });
  const tol = el("input", { value: f.cmpTol || "0.2", className: "num" });
  const runBtn = el("button", { textContent: "Compare", className: "primary" });
  const msg = el("p", { className: "msg" }), out = el("div", { className: "cmpOut" });
  upBtn.onclick = () => up.click();
  up.onchange = async () => {
    const file = up.files[0]; up.value = "";
    if (!file) return;
    f.cmpCsv = { name: file.name, text: await file.text() };
    csvName.textContent = file.name;
    refSel.querySelector("option[value=csv]").textContent = m.names.csv;
    testSel.querySelector("option[value=csv]").textContent = m.names.csv;
    refSel.value = "csv"; if (testSel.value === "csv") testSel.value = "current";
    msg.textContent = `Loaded ${file.name}. Choose what to compare it with, then Compare.`; msg.className = "msg";
  };
  P.innerHTML = "";
  P.append(el("div", { className: "cmpBar" }, [
      el("label", { className: "inl" }, ["Reference (treated as correct)", refSel]),
      el("label", { className: "inl" }, ["Compared", testSel]),
      el("div", { className: "inl" }, [upBtn, csvName, up]),
      el("label", { className: "inl", title: "An uploaded value is paired with the nearest indent within this distance" }, ["Match within (mm)", tol]),
      runBtn]),
    el("p", { className: "hint", textContent: (hasA ? "" : "Corner assistant: not available (train a model in Corner Assistant first). ") +
      "CSV: columns X, Y, HV (header optional; comma, semicolon or tab), X and Y in mm from the bottom-left corner of the sample, as in this tool's results." }),
    msg, out);
  let last = null;
  async function run() {
    const ref = refSel.value, test = testSel.value, t = Number(String(tol.value).replace(",", "."));
    if (ref === test) { msg.textContent = "Choose two different sources."; msg.className = "msg bad"; return; }
    if ((ref === "csv" || test === "csv") && !f.cmpCsv) { msg.textContent = "Upload a CSV first."; msg.className = "msg bad"; return; }
    if (!(t > 0)) { msg.textContent = "The matching distance must be a positive number of mm."; msg.className = "msg bad"; return; }
    f.cmpTol = String(t);
    runBtn.disabled = true; msg.textContent = "Comparing…"; msg.className = "msg";
    try { last = await call("compare", [src, ref, test, f.cmpCsv ? f.cmpCsv.text : "", t]); }
    catch (e) { msg.textContent = e.message; msg.className = "msg bad"; runBtn.disabled = false; return; }
    runBtn.disabled = false;
    const s = last.stats;
    msg.textContent = `${s.n} indents paired` + (s.unpaired ? `, ${s.unpaired} not paired` : "") +
      (s.csv_rows !== undefined ? `; CSV: ${s.csv_rows} rows, ${s.csv_unmatched} not matched to an indent` : "") + ".";
    msg.className = "msg good";
    const card = (label, value, sub = "") => el("div", { className: "card" }, [
      el("div", { className: "cardLabel", textContent: label }), el("div", { className: "cardValue", textContent: value }),
      el("div", { className: "cardSub", textContent: sub })]);
    const p = (x) => (x !== x ? "n/a" : x < 1e-4 ? "< 0.0001" : x.toPrecision(3));
    const img = (b) => el("img", { className: "chart", src: URL.createObjectURL(new Blob([b], { type: "image/png" })) });
    out.innerHTML = "";
    out.append(el("div", { className: "cards" }, [
        card("Bias (mean error)", `${s.bias_pct >= 0 ? "+" : ""}${s.bias_pct.toFixed(2)} %`, `${s.bias_hv >= 0 ? "+" : ""}${s.bias_hv.toFixed(2)} HV`),
        card("Mean absolute error", `${s.mape.toFixed(2)} %`, `${s.mae_hv.toFixed(2)} HV · median ${s.median_ape.toFixed(2)} %`),
        card("RMS error", `${s.rms_pct.toFixed(2)} %`, `${s.rmse_hv.toFixed(2)} HV · SD ${s.sd_pct.toFixed(2)} %`),
        card("Largest error", `${s.max_ape.toFixed(2)} %`, s.max_at),
        card("Within ±5 %", `${s.within5} of ${s.n}`, `±2 %: ${s.within2} · ±10 %: ${s.within10}`),
        card("Limits of agreement", `${s.loa_lo.toFixed(2)} to ${s.loa_hi.toFixed(2)}`, "HV (Bland-Altman, 95 %)"),
        card("Correlation", `R² ${s.r2.toFixed(3)}`, `Lin's CCC ${s.ccc.toFixed(3)} · slope ${s.slope.toFixed(3)}`),
        card("Paired t-test", `p = ${p(s.p_t)}`, `Wilcoxon p = ${p(s.p_w)}`)]),
      el("div", { className: "cmpCharts" }, [img(last.plots.parity), img(last.plots.bland), img(last.plots.hist), img(last.plots.map)]));
    actions();
  }
  runBtn.onclick = run;
  function actions() {
    const repBtn = el("button", { textContent: "Download report (PDF)", className: "primary", disabled: !last });
    repBtn.onclick = async () => { const pdf = await call("compare_report", [titleOf(f)]); download(`${titleOf(f)}_HV_comparison.pdf`, pdf); };
    const csvBtn = el("button", { textContent: "Paired values (CSV)", disabled: !last });
    csvBtn.onclick = () => download(`${titleOf(f)}_HV_comparison_pairs.csv`, new TextEncoder().encode(last.paired_csv));
    setActions(csvBtn, repBtn);
  }
  P._run = run; P._ref = refSel; P._test = testSel; P._upload = async (file) => { Object.defineProperty(up, "files", { value: [file], configurable: true }); await up.onchange(); };  // (tests)
  P._report = async () => call("compare_report", [titleOf(f)]);
  actions();
}
