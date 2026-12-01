/*
 home.js - the Home tab (opens first after an analysis): summary statistics,
 hardness distribution, row/column profiles and an example indent with its
 corner selections. "Generate Report" exports all of it as a PDF.
*/
async function showHome(f, my) {
  const src = f.stitched ? "stitched" : "piece:" + f.name;
  showStage("home");
  const P = $("homePanel");
  P.innerHTML = "<p class='hint'>Preparing the summary…</p>";
  let h;
  try { h = await call("home_summary", [src]); }
  catch (e) { if (my === viewSeq) P.innerHTML = "<p class='msg bad'></p>", P.firstChild.textContent = "Summary not available: " + e.message; return; }
  if (my !== viewSeq) return;
  const s = h.stats, L = `HV${s.load}`;
  const card = (label, value, sub = "") => el("div", { className: "card" }, [
    el("div", { className: "cardLabel", textContent: label }), el("div", { className: "cardValue", textContent: value }),
    el("div", { className: "cardSub", textContent: sub })]);
  const img = (bytes, cls) => el("img", { className: cls, src: URL.createObjectURL(new Blob([bytes], { type: "image/png" })) });
  P.innerHTML = "";
  P.append(
    el("div", { className: "homeTop" }, [
      el("div", { className: "cards" }, [
        card("Mean", `${s.mean.toFixed(1)} ${L}`, `95 % CI ± ${s.ci95.toFixed(2)}`),
        card("Standard deviation", s.sd.toFixed(2), `CV ${s.cv.toFixed(1)} %`),
        card("Median", s.median.toFixed(1), `quartiles ${s.q1.toFixed(1)} – ${s.q3.toFixed(1)}`),
        card("Range", s.range.toFixed(1), `${s.min.toFixed(1)} to ${s.max.toFixed(1)}`),
        card("Softest", `${s.min.toFixed(1)} ${L}`, s.min_at),
        card("Hardest", `${s.max.toFixed(1)} ${L}`, s.max_at),
        card("Indents", String(s.n), (h.blank ? `${h.blank} blank · ` : "") + `${s.flagged} flagged` + (s.edited ? ` · ${s.edited} hand-corrected` : "")),
        card("Mean diagonal", `${s.d_mean.toFixed(1)} µm`, `load ${s.load} kgf · ${h.px_per_mm.toFixed(1)} px/mm`)]),
      el("figure", { className: "example" }, [h.example ? img(h.example, "exImg") : el("div", { className: "hint", textContent: "(no example indent)" }),
        el("figcaption", { className: "hint", textContent: h.caption })])]),
    el("div", { className: "homeCharts" }, [img(h.hist, "chart"), img(h.profiles, "chart wide")]));
  if (h.pieces.length) P.prepend(el("p", { className: "hint", textContent: `Stitched from: ${h.pieces.join(", ")}` }));
  const msg = el("span", { className: "msg" });
  const rep = el("button", { textContent: "Generate Report", className: "primary" });
  rep.onclick = async () => {
    rep.disabled = true; msg.textContent = "Building the PDF…"; msg.className = "msg";
    try {
      const qaName = Object.keys(f.result.files).find((n) => n.endsWith("_HV_QA.jpg"));
      const qa = qaName ? f.result.files[qaName] : null;
      const pdf = await call("home_report", [src, titleOf(f), qa]);
      download(`${titleOf(f)}_HV_report.pdf`, pdf);
      msg.textContent = "Report saved."; msg.className = "msg good";
    } catch (e) { msg.textContent = "Report failed: " + e.message; msg.className = "msg bad"; }
    rep.disabled = false;
  };
  P._report = () => rep.click();         // (tests)
  showResultActions(f, [msg, rep]);
}
