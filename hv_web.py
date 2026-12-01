"""
hv_web.py  -  connects the web page to the measurement engine (hv_core.py).

Runs inside the browser (Pyodide). For each image the page calls, in order:
    load(name, data)          decode the file (the raw file data is freed after)
    start(rows, cols, ...)    Stage 1 (axes) + the scale-bar label for OCR
    scale(texts)              Stage 2 with the text Tesseract.js read
    find_indents(...)         calibration + Stages 3-4; returns the candidates
                              for the review editor
    segment_at(x, y)          (review) outline a missed indent at a click
    tile(...)                 (viewer) full-resolution detail of a region
    review_done(...)          apply the review, Stage 5 (grid)
    decide(choice)            only after a grid mismatch
    finish()                  Stages 6-7, results and output files
Memory: only one image is held at full resolution at a time. finish() keeps
a small summary of the image in PIECES (for stitching later) and frees the
rest, so several large images can be analysed one after another.
"""
import os
import gc
import math
import time

import numpy as np
import cv2
import hv_core as core


class MemoryStorage:
    """Files kept in memory (the browser has no disk to write to)."""

    def __init__(self):
        self.files = {}

    def read_bytes(self, path):
        return self.files[path]

    def write_bytes(self, path, data):
        self.files[path] = bytes(data)

    def read_text(self, path):
        return self.files[path].decode("utf-8")

    def write_text(self, path, text, newline=None):
        self.files[path] = text.encode("utf-8")

    def exists(self, path):
        return path in self.files

    def _prefix(self, folder):
        return folder.rstrip("/") + "/"

    def isdir(self, path):
        p = self._prefix(path)
        return any(k.startswith(p) for k in self.files)

    def makedirs(self, path):
        pass

    def listdir(self, folder):
        p = self._prefix(folder)
        return sorted({k[len(p):].split("/")[0] for k in self.files if k.startswith(p)})

    def remove(self, path):
        self.files.pop(path, None)

    def walk(self, folder):
        p = self._prefix(folder)
        groups = {}
        for k in self.files:
            if k.startswith(p):
                groups.setdefault(os.path.dirname(k), []).append(os.path.basename(k))
        for d in sorted(groups):
            yield d, groups[d]


STORE = MemoryStorage()
core.set_storage(STORE)
S = {}                       # the image being analysed
PIECES = []                  # finished images (small summaries, for stitching)
_log_cb = None


def set_log_callback(fn):
    global _log_cb
    _log_cb = fn


def load_corner_tables(text):
    """Pre-computed corner blur tables shipped with the page (saves ~40 s)."""
    STORE.write_text(os.path.join(os.path.expanduser("~"), ".hv_tool_corner_tables.json"), text)


def _png(img):
    return core.encode_image(img)


def _jpg(img, q=90):
    return core.encode_image(img, ".jpg", [cv2.IMWRITE_JPEG_QUALITY, q])


def _t(key, t0):
    S["times"][key] = round(time.time() - t0, 2)


def _release():
    """Free the previous analysis' full-resolution data."""
    S.clear()
    for k in [k for k in STORE.files if k.startswith("/session/")]:
        del STORE.files[k]
    gc.collect()


def load(name, data):
    """Decode the image file. The raw file data is released by the page right
    after this call, before the analysis needs memory."""
    _release()
    t0 = time.time()
    full = core.load_image_bytes(data, name)
    del data
    S.update(full=full, name=name, path="/session/" + name, times={})
    _t("0 reading the file", t0)
    h, w = full.shape[:2]
    return {"width": w, "height": h}


def start(rows, cols, load_kgf, mag):
    """Stage 1. Returns the axes overlay and the scale-bar label image."""
    S["log"] = core.LiveLog(_log_cb) if _log_cb else []
    log = S["log"]
    S["inputs"] = {"rows": int(rows), "cols": int(cols), "load": float(load_kgf),
                   "mag": float(mag)}
    log.append(f"INPUTS: magnification {float(mag):g}x, load {float(load_kgf):g} kgf "
               f"({float(load_kgf) * 9.80665:.3f} N), expected matrix {int(rows)} rows x "
               f"{int(cols)} columns = {int(rows) * int(cols)} indents (web version)")
    t0 = time.time()
    s1 = core.stage1_analyse(S["path"], log, image=S.pop("full"))
    _t("1 sample axes", t0)
    S["s1"] = s1
    loc = core.locate_scalebar(s1["preview"], s1["scale"])
    label = core.ocr_label_image(s1["full"], loc["text_box"]) if loc["text_box"] else None
    return {"overlay": _png(s1["overlay"]), "question": s1["question"], "auto_ok": s1["auto_ok"],
            "label": _png(label) if label is not None else None}


def scale(texts):
    """Stage 2 with the OCR texts (page modes 7, 8, 13, in that order)."""
    s1, log = S["s1"], S["log"]
    texts = [str(t) for t in (texts or [])]

    def ocr(full, box):
        if box is None:
            return None, "", "no label text found next to the bar"
        if not texts:
            return None, "", "text recognition did not run"
        return core.ocr_interpret(texts)
    t0 = time.time()
    info = core.stage2_analyse(s1["full"], s1["preview"], s1["scale"], log, ocr=ocr)
    _t("2 scale bar", t0)
    S["s2"] = info
    return {"value_mm": info["value_mm"], "length_px": float(info["length_px"]),
            "crop": _png(info["crop"]), "question": info["question"], "auto_ok": info["auto_ok"]}


def _cand_view(c, k):
    """One candidate for the review editor: simplified outline (full-res px)."""
    cnt = c["contour"]
    simple = cv2.approxPolyDP(cnt, 0.6, True).reshape(-1, 2) if len(cnt) > 8 else cnt.reshape(-1, 2)
    cx, cy = c["centroid_px"]
    return {"id": k, "pts": [round(float(v), 2) for v in simple.ravel()], "status": c["status"],
            "auto": c.get("auto_status", c["status"]), "cx": float(cx), "cy": float(cy)}


def find_indents(value_mm, length_px, user_checked):
    """Calibration and Stages 3-4. Returns everything the review editor needs;
    auto_ok tells the page whether quick mode may skip the review."""
    s1, log, inp = S["s1"], S["log"], S["inputs"]
    if user_checked:
        cal = core.stage2_calibrate(S["s2"], float(value_mm), float(length_px), log,
                                    user_checked=True)
    else:
        cal = core.stage2_calibrate(S["s2"], log=log)
    S["cal"] = cal
    t0 = time.time()
    info = core.stage34_analyse(S["path"], s1["full"], s1["preview"], s1["scale"], s1["axes"],
                                cal, inp["rows"], inp["cols"], log)
    _t("3-4 indent candidates", t0)
    S["info"] = info
    for c in info["candidates"]:
        c.setdefault("auto_status", c["status"])
    S["added"] = []
    return {"auto_ok": info["auto_ok"], "n_auto": info["n_auto"], "n_orange": info["n_orange"],
            "expected": info["expected"],
            "candidates": [_cand_view(c, k) for k, c in enumerate(info["candidates"])],
            "preview": _jpg(s1["preview"]), "preview_scale": float(s1["scale"]),
            "full_w": int(s1["full"].shape[1]), "full_h": int(s1["full"].shape[0])}


def segment_at(x, y):
    """Outline a missed indent at a clicked point (full-res px), as the desktop
    review does. Returns the new candidate, or a reason string."""
    s1, info = S["s1"], S["info"]
    H, W = s1["full"].shape[:2]
    ix, iy = int(x), int(y)
    if not (0 <= ix < W and 0 <= iy < H) or s1["axes"]["sample_mask"][iy, ix] == 0:
        return "That point is outside the sample; nothing added."
    cnt = core.segment_at_click(info["norm"], float(x), float(y), info["ref_area_px"])
    if cnt is None or len(cnt) < 5:
        return "No dark indent-sized shape found at that spot; nothing added. Zoom in and click inside the indent."
    new = {"contour": cnt, "area_px": cv2.contourArea(cnt)}
    new.update(core.shape_features(cnt))
    new["score"] = core.diamond_score(new)
    M = cv2.moments(cnt)
    new["centroid_px"] = (M["m10"] / M["m00"], M["m01"] / M["m00"])
    new["status"] = new["auto_status"] = "user_added"
    k = len(info["candidates"]) + len(S["added"])
    S["added"].append(new)
    return _cand_view(new, k)


def tile(x0, y0, w, h, out_w, out_h):
    """Full-resolution detail of a region (full-res px) for the zoomed viewer."""
    full = S.get("s1", {}).get("full")
    if full is None:
        return None
    H, W = full.shape[:2]
    x0, y0 = max(0, int(x0)), max(0, int(y0))
    x1, y1 = min(W, int(x0 + w)), min(H, int(y0 + h))
    if x1 <= x0 or y1 <= y0:
        return None
    crop = full[y0:y1, x0:x1]
    ow, oh = max(1, int(out_w)), max(1, int(out_h))
    interp = cv2.INTER_AREA if ow < crop.shape[1] else cv2.INTER_LINEAR
    return {"x0": x0, "y0": y0, "w": x1 - x0, "h": y1 - y0,
            "jpg": _jpg(cv2.resize(crop, (ow, oh), interpolation=interp), 88)}


def review_done(reviewed, statuses, added_ids, edits, note):
    """Apply the review (or the quick-mode skip), then Stage 5 (grid).
    statuses: final status of every original candidate (by id); added_ids:
    ids of user-added indents still kept; edits: the review's edit lines."""
    s1, log, inp, info = S["s1"], S["log"], S["inputs"], S["info"]
    if note:
        log.append(str(note))
    cands = info["candidates"]
    if reviewed:
        st = list(statuses)
        for k, c in enumerate(cands):
            c["status"] = str(st[k])
        n0 = len(cands)
        keep = {int(i) for i in added_ids}
        for j, a in enumerate(S["added"]):
            if n0 + j in keep:
                a["status"] = str(st[n0 + j]) if n0 + j < len(st) else "user_added"
                cands.append(a)
        edits = [str(e) for e in edits]
        if edits:
            log.append(f"Manual review: {len(edits)} edit(s):")
            log.extend("   " + e for e in edits)
        else:
            log.append("Manual review: confirmed with no edits.")
    det = core.stage34_finish(S["path"], s1["preview"], s1["scale"], info, log,
                              reviewed=bool(reviewed))
    S["det"] = det
    log.append("--- Stage 5: grid ---")
    t0 = time.time()
    grid = core.stage5_analyse(det, inp["rows"], inp["cols"], s1["axes"], S["cal"], log)
    _t("5 grid", t0)
    S["grid"] = grid
    if grid["mismatch"]:
        ov = core.draw_grid_overlay(s1["preview"], s1["scale"], grid)
        return {"mismatch": True, "found": grid["found"], "missing": len(grid["missing"]),
                "extra": len(grid["extras"]), "expected": inp["rows"] * inp["cols"],
                "overlay": _png(ov)}
    # The same picture for a clean grid, so the Grid step can be viewed later.
    return {"mismatch": False,
            "overlay": _png(core.draw_grid_overlay(s1["preview"], s1["scale"], grid))}


def decide(choice):
    """Mismatch decision. Returns False if the analysis was aborted."""
    S["grid"] = core.stage5_decide(S["grid"], str(choice), S["log"])
    if S["grid"] is None:
        _release()
        return False
    return True


def finish():
    """Stages 6-7. Returns results and output files; keeps a small summary of
    the image for stitching and frees all full-resolution data."""
    s1, log, inp = S["s1"], S["log"], S["inputs"]
    det, grid, cal, p = S["det"], S["grid"], S["cal"], S["path"]
    t0 = time.time()
    log.append("--- Stage 6: diagonals and HV ---")
    measured = core.run_stage6(det, grid, cal, inp["load"], log)
    _t("6 diagonals and HV", t0)
    t0 = time.time()
    log.append("--- Stage 7: output ---")
    paths, n_hv, n_blank, results = core.run_stage7(p, inp, s1["full"], s1["axes"], cal, det,
                                                    grid, measured, log)
    log.append(f"DONE: {n_hv} indents processed" + (f" + {n_blank} blank" if n_blank else "")
               + ".")
    piece = core.finish_piece(p, inp, s1["full"], det, grid, results, cal, paths,
                              s1["preview"], s1["scale"], s1["axes"], measured, log)
    _t("7 outputs", t0)
    # Keep a small summary only: the outline is now cached, so the full-size
    # sample mask can shrink to preview size.
    axes = s1["axes"]
    core.sample_outline_mm(axes, cal["px_per_mm"])
    ph, pw = s1["preview"].shape[:2]
    axes["sample_mask"] = cv2.resize(axes["sample_mask"], (pw, ph),
                                     interpolation=cv2.INTER_NEAREST)
    PIECES[:] = [q for q in PIECES if q["name"] != piece["name"]] + [piece]
    cells = []
    for n in grid["nodes"]:
        c = n["cand"]
        cells.append({"row": n["row"], "col": n["col"],
                      "HV": (c["HV"] if c is not None and "HV" in c else None),
                      "X": (c["X_mm"] if c is not None and "X_mm" in c else None),
                      "Y": (c["Y_mm"] if c is not None and "Y_mm" in c else None),
                      "d1": (c["d1_um"] if c is not None and "d1_um" in c else None),
                      "d2": (c["d2_um"] if c is not None and "d2_um" in c else None),
                      "flag": bool(c is not None and "HV" in c and _cell_flag(c)),
                      "edited": False})
    files = {os.path.basename(k): v for k, v in STORE.files.items()
             if k.startswith("/session/")}
    hv = [r["HV"] for r in results if r["HV"] is not None]
    out = {"results": [{"X_mm": r["X_mm"], "Y_mm": r["Y_mm"], "HV": r["HV"]} for r in results],
           "cells": cells, "rows": inp["rows"], "cols": inp["cols"], "n_hv": n_hv,
           "n_blank": n_blank, "mean": float(np.mean(hv)) if hv else None,
           "sd": float(np.std(hv, ddof=1)) if len(hv) > 1 else 0.0,
           "files": files, "times": dict(S["times"]), "px_per_mm": cal["px_per_mm"],
           "pieces": [q["name"] for q in PIECES]}
    _release()
    return out


def pieces_summary():
    """Images analysed in this session (kept for stitching)."""
    return [{"name": q["name"], "n": sum(r["HV"] is not None for r in q["results"])}
            for q in PIECES]


# =============================================================================
#                 INDIVIDUAL EDIT (drag tips by hand)
# =============================================================================
def _piece(name):
    for q in PIECES:
        if q["name"] == os.path.splitext(name)[0] or q["path"].endswith("/" + name):
            return q
    raise KeyError(f"{name} has not been analysed in this session")


def _flat_tips(tips):
    """[(-u, +u), (-v, +v)] -> [x,y] x4 in that order."""
    return [round(float(v), 3) for pair in tips for pt in pair for v in pt]


def _cell_flag(c):
    return bool(c.get("half_flags") or c.get("assist_flags")
                or c.get("asym_pct", 0) > core.ASYMMETRY_WARN_PCT)


def edit_list(name):
    """Everything the Individual Edit view needs for one analysed image."""
    p = _piece(name)
    pv, sc = p["map"][0], p["map"][1]
    items = []
    for c in sorted([c for c in p["measured"] if "patch" in c], key=lambda c: int(c.get("label", 0))):
        a = c["auto"]
        items.append({"label": str(c.get("label")), "row": c.get("row"), "col": c.get("col"),
                      "cx": float(c["centre_px"][0]), "cy": float(c["centre_px"][1]),
                      "tips": _flat_tips(c["tips"]), "auto_tips": _flat_tips(a["tips"]),
                      "HV": float(c["HV"]), "auto_HV": float(a["HV"]),
                      "auto_d1": float(a["d1_um"]), "auto_d2": float(a["d2_um"]),
                      "flagged": _cell_flag(c),
                      "edited": bool(c.get("edited")), "review": c.get("review", ""),
                      "patch_x": float(c["patch_xy"][0]), "patch_y": float(c["patch_xy"][1]),
                      "patch_w": int(c["patch"].shape[1]), "patch_h": int(c["patch"].shape[0])})
    return {"items": items, "preview": _jpg(pv), "preview_scale": float(sc),
            "ppm": float(p["cal"]["px_per_mm"]), "load": float(p["inputs"]["load"])}


def edit_patch(name, label):
    """Full-resolution crop around one indent (PNG)."""
    p = _piece(name)
    for c in p["measured"]:
        if str(c.get("label")) == str(label):
            return _png(c["patch"])
    return None


def _cells_and_results(p):
    cells = []
    for n in p["grid"]["nodes"]:
        c = n["cand"]
        has = c is not None and "HV" in c
        cells.append({"row": n["row"], "col": n["col"], "HV": c["HV"] if has else None,
                      "X": c["X_mm"] if has else None, "Y": c["Y_mm"] if has else None,
                      "d1": c["d1_um"] if has else None, "d2": c["d2_um"] if has else None,
                      "flag": bool(has and _cell_flag(c)), "edited": bool(has and c.get("edited"))})
    res = p["results"]
    hv = [r["HV"] for r in res if r["HV"] is not None]
    return {"cells": cells,
            "results": [{"X_mm": r["X_mm"], "Y_mm": r["Y_mm"], "HV": r["HV"]} for r in res],
            "n_hv": len(hv), "n_blank": len(res) - len(hv),
            "mean": float(np.mean(hv)) if hv else None,
            "sd": float(np.std(hv, ddof=1)) if len(hv) > 1 else 0.0}


def edit_save(name, data, changes, confirmed, resets):
    """
    Save Individual Edit work for one image. changes: {label: [x,y]*4 tips}
    (order -u, +u, -v, +v); confirmed / resets: lists of labels. data: the
    original image file (only needed when tips changed: the QA image is
    redrawn). Returns updated files and results, and the image's labels for
    the corner assistant's dataset (stored by the page in the browser).
    """
    p = _piece(name)
    by = {str(c.get("label")): c for c in p["measured"]}
    changes = {str(k): list(v) for k, v in dict(changes).items()}
    resets = {str(x) for x in resets}
    confirmed = {str(x) for x in confirmed}
    work, rs = {}, set()
    for lab, t in changes.items():
        c = by[lab]
        t = [float(v) for v in t]
        work[id(c)] = [(np.array(t[0:2]), np.array(t[2:4])), (np.array(t[4:6]), np.array(t[6:8]))]
        if lab in resets:
            rs.add(id(c))
    cands = [by[lab] for lab in changes]
    if cands:
        if data is None:
            raise ValueError("The original image is needed to redraw the QA image.")
        STORE.write_bytes(p["path"], data if isinstance(data, bytes) else bytes(data))
        del data
        try:
            core.save_piece_edits(p, cands, work, rs)
        finally:
            STORE.remove(p["path"])
            gc.collect()
    for lab, c in by.items():
        if lab in changes:
            c["review"] = "auto" if lab in resets else "edited"
        elif lab in confirmed:
            c["review"] = "confirmed"
    n = core.export_review_labels(p)
    # Hand the labels and the rewritten files to the page, keep memory clean.
    labels = []
    for root, files in list(STORE.walk(core.assistant_config()["dataset_dir"])):
        for fn in files:
            k = os.path.join(root, fn)
            labels.append({"folder": os.path.basename(root), "file": fn, "data": STORE.files.pop(k)})
    out_files = {}
    for k in list(STORE.files):
        if k.startswith("/session/"):
            out_files[os.path.basename(k)] = STORE.files.pop(k)
    out = _cells_and_results(p)
    out.update({"files": out_files, "labels": labels, "n_labels": n,
                "image_id": core._image_id(p["path"])})
    return out


# =============================================================================
#                 CORNER ASSISTANT (dataset lives in the browser)
# =============================================================================
def set_assistant(model_json, enabled):
    """The page's current model and on/off switch, where the engine reads them."""
    home = core.assistant_home()
    cfg = {"dataset_dir": os.path.join(home, "dataset"), "enabled": bool(enabled)}
    STORE.write_text(os.path.join(home, "config.json"), core.json.dumps(cfg, indent=1))
    mp = core.assistant_model_path()
    if model_json:
        STORE.write_text(mp, str(model_json))
    else:
        STORE.remove(mp)
    m = core.load_assistant_model()
    return {"has_model": m is not None, "chosen": (m or {}).get("chosen"),
            "version": (m or {}).get("version")}


def train(records_json):
    """Train on the labelled indents (a JSON list of label records)."""
    import json
    recs = [r for r in json.loads(str(records_json))
            if r.get("feature_names") == core.FEATURE_NAMES]
    if not recs:
        raise ValueError("No usable labelled indents (wrong format or none).")
    model, report = core.train_assistant(recs)
    out = {k: (v.tolist() if isinstance(v, np.ndarray) else v) for k, v in model.items()}
    return {"model": json.dumps(out, indent=1), "report": report, "chosen": model["chosen"],
            "version": model["version"], "n": len(recs)}


# =============================================================================
#   DATA SOURCES for the data views: one analysed image, or the stitched sample
# =============================================================================
STITCHED = {}


def _source(src):
    """(data tuple, map tuple) of 'piece:<name>' or 'stitched'."""
    if src == "stitched":
        if not STITCHED:
            raise KeyError("No stitched sample yet")
        return STITCHED["data"], STITCHED["map"]
    p = _piece(str(src).split(":", 1)[1])
    return p["data"], p["map"]


# =============================================================================
#                              STITCHING
# =============================================================================
def _small_crop(p, max_side=500):
    """Straightened sample crop, area outside the sample light grey (as the
    desktop stitch window shows it)."""
    crop, mask = p["crop"], p["mask"]
    f = min(1.0, max_side / max(crop.shape[:2]))
    c = cv2.resize(crop, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    m = cv2.resize(mask, (c.shape[1], c.shape[0]), interpolation=cv2.INTER_AREA) > 127
    c = c.copy()
    c[~m] = (235, 235, 235)
    return c


def stitch_pieces():
    """The analysed images available for stitching (thumbnail + facts)."""
    out = []
    for k, p in enumerate(PIECES):
        x0, x1, y0, y1 = p["bbox"]
        out.append({"idx": k, "name": p["name"], "rows": p["inputs"]["rows"],
                    "cols": p["inputs"]["cols"], "load": p["inputs"]["load"],
                    "w_mm": round(x1 - x0, 3), "h_mm": round(y1 - y0, 3),
                    "thumb": _jpg(_small_crop(p), 88)})
    return out


def _layout(state):
    """Page layout -> engine state: {'R','C','gap','layout': {(i,j): (idx,k)}}."""
    st = dict(state)
    lay = {(int(e["i"]), int(e["j"])): (int(e["idx"]), int(e["k"]) % 4) for e in st["layout"]}
    return {"R": int(st["R"]), "C": int(st["C"]), "gap": float(st["gap"]), "layout": lay}


def stitch_preview(state, width=900, height=260):
    """To-scale picture of the stitched sample (as the desktop's preview)."""
    st = _layout(state)
    if not st["layout"]:
        return None
    places, GW, GH = core.stitch_geometry(PIECES, st["layout"], st["R"], st["C"], st["gap"])
    s = min((width - 20) / max(GW, 1e-6), (height - 34) / max(GH, 1e-6))
    img = np.full((height, width, 3), 230, np.uint8)
    for pl in places:
        sm = np.ascontiguousarray(np.rot90(_small_crop(PIECES[pl["idx"]]), pl["k"]))
        w, h = max(1, int(round(pl["w"] * s))), max(1, int(round(pl["h"] * s)))
        sm = cv2.resize(sm, (w, h), interpolation=cv2.INTER_AREA)
        x = 10 + int(round(pl["cx"] * s)); y = 10 + int(round((GH - pl["cy"] - pl["h"]) * s))
        img[y:y + h, x:x + w] = sm[:min(h, height - y), :min(w, width - x)]
        cv2.rectangle(img, (x, y), (x + w - 1, y + h - 1), (200, 120, 60), 1)
    cv2.putText(img, f"Stitched size: {GW:.2f} x {GH:.2f} mm (origin bottom-left, X right, Y up)",
                (10, height - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (40, 40, 40), 1, cv2.LINE_AA)
    return {"png": _png(img), "w_mm": GW, "h_mm": GH}


def _cells_from_grid(grid, results):
    cells = []
    for n in grid["nodes"]:
        c = n["cand"]
        has = c is not None and "HV" in c
        cells.append({"row": n["row"], "col": n["col"], "HV": c["HV"] if has else None,
                      "X": c["X_mm"] if has else None, "Y": c["Y_mm"] if has else None,
                      "d1": c["d1_um"] if has else None, "d2": c["d2_um"] if has else None,
                      "flag": bool(has and _cell_flag(c)), "edited": bool(has and c.get("edited"))})
    hv = [r["HV"] for r in results if r["HV"] is not None]
    return {"cells": cells,
            "results": [{"X_mm": r["X_mm"], "Y_mm": r["Y_mm"], "HV": r["HV"]} for r in results],
            "n_hv": len(hv), "n_blank": len(results) - len(hv),
            "mean": float(np.mean(hv)) if hv else None,
            "sd": float(np.std(hv, ddof=1)) if len(hv) > 1 else 0.0}


def stitch_build(state):
    """Stitch the placed images into one continuous sample (engine's
    build_stitched, as on the desktop). Returns the stitched results/files."""
    st = _layout(state)
    log = core.LiveLog(_log_cb) if _log_cb else []
    data, mp, paths = core.build_stitched(PIECES, st, log)
    STITCHED.clear()
    STITCHED.update(data=data, map=mp, paths=paths)
    files = {}
    for k in list(STORE.files):
        if k.startswith("/session/"):
            files[os.path.basename(k)] = STORE.files.pop(k)
    out = _cells_from_grid(data[2], data[3])
    out.update({"files": files, "rows": data[1]["rows"], "cols": data[1]["cols"],
                "name": os.path.splitext(os.path.basename(data[0]))[0],
                "px_per_mm": data[4]["px_per_mm"], "load": data[1]["load"]})
    return out


# =============================================================================
#            COLOUR MAP (the desktop's ColorMapWindow calculations)
# =============================================================================
CM = {}


def cmap_open(src):
    """Prepare the colour map of a data source (same geometry as the desktop)."""
    from scipy.spatial import ConvexHull
    (image_path, inputs, grid, results, cal, paths), (preview, scale, axes) = _source(src)
    CM.clear()
    ppm = cal["px_per_mm"]
    name = os.path.splitext(os.path.basename(image_path))[0]
    meas = [r for r in results if r["HV"] is not None]
    pts = np.array([[r["X_mm"], r["Y_mm"]] for r in meas], np.float64)
    hv = np.array([r["HV"] for r in meas], np.float64)
    core.make_interpolator(pts, hv, "linear")          # fail early if impossible
    outlines = core.sample_outlines_mm(axes, ppm)
    h, w = preview.shape[:2]
    ds = min(1.0, core.DISPLAY_MAX_WIDTH / w, 650 / h)
    dw, dh = int(w * ds), int(h * ds)
    base = cv2.cvtColor(cv2.resize(preview, (dw, dh), interpolation=cv2.INTER_AREA),
                        cv2.COLOR_BGR2RGB)
    u, v = np.meshgrid(np.arange(dw) + 0.5, np.arange(dh) + 0.5)
    f = 1.0 / (scale * ds)
    dx = u * f - axes["origin_px"][0]
    dy = v * f - axes["origin_px"][1]
    mm_to_disp = lambda x, y: (axes["origin_px"] + (x * axes["x_unit"] + y * axes["y_unit"]) * ppm) * scale * ds
    CM.update(name=name, load=inputs["load"], pts=pts, hv=hv, outlines=outlines,
              outline=np.vstack(outlines), hull=pts[ConvexHull(pts).vertices], base=base,
              Xpix=(dx * axes["x_unit"][0] + dy * axes["x_unit"][1]) / ppm,
              Ypix=(dx * axes["y_unit"][0] + dy * axes["y_unit"][1]) / ppm,
              disp_mask=cv2.resize(axes["sample_mask"], (dw, dh), interpolation=cv2.INTER_NEAREST) > 0,
              mm_to_disp=mm_to_disp, ind_disp=[mm_to_disp(x, y) for x, y in pts])
    return {"name": name, "title": f"{name}: interpolated Vickers hardness HV{inputs['load']:g}",
            "dw": dw, "dh": dh, "n": len(hv), "lo": float(hv.min()), "hi": float(hv.max())}


def _cm_grid(rx, ry, method, ext):
    pts, hv = CM["pts"], CM["hv"]
    src = CM["outline"] if ext else pts
    x0, x1 = src[:, 0].min(), src[:, 0].max()
    y0, y1 = src[:, 1].min(), src[:, 1].max()
    nx = int(math.floor((x1 - x0) * rx + 1e-9)) + 1
    ny = int(math.floor((y1 - y0) * ry + 1e-9)) + 1
    xs = x0 + np.arange(nx) / rx
    ys = y0 + np.arange(ny) / ry
    interp = core.make_interpolator(pts, hv, method, extrapolate=ext)
    GX, GY = np.meshgrid(xs, ys)
    Z = interp(GX, GY)
    if ext:
        inside = np.zeros(Z.shape, bool)
        for poly in CM["outlines"]:
            inside |= core.polygon_grid_mask(poly, xs, ys)
        Z[~inside] = np.nan
    return xs, ys, Z, x0, y0


def cmap_render(rx, ry, method, ext, alpha, show_pts):
    """The colour map image (PNG) and its texts, as the desktop draws it."""
    rx, ry, ext = float(rx), float(ry), bool(ext)
    xs, ys, Z, x0, y0 = _cm_grid(rx, ry, str(method), ext)
    ix = np.round((CM["Xpix"] - x0) * rx).astype(np.int64)
    iy = np.round((CM["Ypix"] - y0) * ry).astype(np.int64)
    inside = (ix >= 0) & (ix < len(xs)) & (iy >= 0) & (iy < len(ys))
    vals = np.full(CM["Xpix"].shape, np.nan)
    vals[inside] = Z[iy[inside], ix[inside]]
    ok = ~np.isnan(vals) & CM["disp_mask"]
    lo, hi = float(np.nanmin(Z)), float(np.nanmax(Z))
    out = CM["base"].copy()
    a = float(alpha)
    col = core.hv_rgb_array(vals[ok], lo, hi).astype(np.float64)
    out[ok] = np.round(out[ok] * (1 - a) + col * a).astype(np.uint8)
    if ext:
        hp = np.array([CM["mm_to_disp"](x, y) for x, y in CM["hull"]])
        for a_, b_ in zip(hp, np.roll(hp, -1, axis=0)):
            L = np.linalg.norm(b_ - a_)
            for t0 in np.arange(0, L, 12):
                p0 = a_ + (b_ - a_) * (t0 / L)
                p1 = a_ + (b_ - a_) * (min(t0 + 7, L) / L)
                cv2.line(out, tuple(np.round(p0).astype(int)), tuple(np.round(p1).astype(int)),
                         (30, 30, 30), 2, cv2.LINE_AA)
    if show_pts:
        for p in CM["ind_disp"]:
            cv2.circle(out, (int(p[0]), int(p[1])), 4, (0, 0, 0), -1, cv2.LINE_AA)
            cv2.circle(out, (int(p[0]), int(p[1])), 4, (255, 255, 255), 1, cv2.LINE_AA)
    n = int(np.count_nonzero(~np.isnan(Z)))
    hv = CM["hv"]
    where = "inside the sample outline" if ext else "inside the indent area"
    info = (f"Grid: {len(xs)} x {len(ys)} points (X {xs[0]:.3f} to {xs[-1]:.3f} mm, "
            f"Y {ys[0]:.3f} to {ys[-1]:.3f} mm; step {1 / rx * 1000:.1f} µm x "
            f"{1 / ry * 1000:.1f} µm); {n} values {where}; shown range "
            f"{lo:.1f}-{hi:.1f} HV (measured {hv.min():.1f}-{hv.max():.1f})")
    warn = (f"Values are estimates from {len(hv)} measured indents (black dots): interpolated "
            f"inside the dashed line, EXTRAPOLATED outside it (less reliable the farther from "
            f"the indents)." if ext else
            f"Colours between indents are INTERPOLATED estimates from {len(hv)} measured "
            f"indents (black dots). Only the area enclosed by the indents is coloured.")
    return {"png": _png(cv2.cvtColor(out, cv2.COLOR_RGB2BGR)), "lo": lo, "hi": hi,
            "info": info, "warn": warn, "nx": len(xs), "ny": len(ys)}


def cmap_matrix(rx, ry, method, ext, tabs):
    """The interpolated matrix (first row X mm, first column Y mm, top row
    first): CSV text as the desktop exports it, or tab-separated for copying."""
    import csv as _csv
    import io as _io
    xs, ys, Z, _, _ = _cm_grid(float(rx), float(ry), str(method), bool(ext))
    rows = [["Y_mm (rows) / X_mm (columns)"] + [f"{x:.3f}" for x in xs]]
    for iy in range(len(ys) - 1, -1, -1):
        rows.append([f"{ys[iy]:.3f}"] + ["" if np.isnan(z) else f"{z:.1f}" for z in Z[iy]])
    if tabs:
        return "\n".join("\t".join(r) for r in rows)
    f = _io.StringIO()
    _csv.writer(f).writerows(rows)
    return f.getvalue()


# =============================================================================
#                 3D MODEL (surface data; drawing is done by the page)
# =============================================================================
M3 = {}


def m3d_open(src):
    (image_path, inputs, grid, results, cal, paths), (preview, scale, axes) = _source(src)
    M3.clear()
    o = np.vstack(core.sample_outlines_mm(axes, cal["px_per_mm"]))
    extent = (o[:, 0].min(), o[:, 0].max(), o[:, 1].min(), o[:, 1].max())
    meas = [r for r in results if r["HV"] is not None]
    core.build_height_grid(results, 2, "linear")        # fails if no area of indents
    width = max(r["X_mm"] for r in meas) - min(r["X_mm"] for r in meas)
    depth = max(r["Y_mm"] for r in meas) - min(r["Y_mm"] for r in meas)
    hv = np.array([r["HV"] for r in meas])
    rel = max(float(hv.max() - hv.min()), 1e-6)
    scale0 = float(f"{0.15 * max(width, depth) / rel:.2g}")
    name = os.path.splitext(os.path.basename(image_path))[0]
    M3.update(results=results, extent=extent, meas=meas, name=name)
    return {"name": name, "title": f"{name}: Vickers hardness HV{inputs['load']:g} relief",
            "scale0": scale0, "base_t": 2.0}


def _m3_footprint(ext):
    if ext:
        x0, x1, y0, y1 = M3["extent"]
        return x1 - x0, y1 - y0
    meas = M3["meas"]
    return (max(r["X_mm"] for r in meas) - min(r["X_mm"] for r in meas),
            max(r["Y_mm"] for r in meas) - min(r["Y_mm"] for r in meas))


def m3d_hv_range(method, ext):
    """HV range of the surface (the base and the colours use it)."""
    _, _, HV, _ = core.build_height_grid(M3["results"], 5, str(method), M3["extent"], bool(ext))
    w, d = _m3_footprint(bool(ext))
    return {"hv_min": float(HV.min()), "hv_max": float(HV.max()), "w": w, "d": d}


def m3d_grid(cells, res, method, ext):
    """Surface grid for drawing: at most `cells` cells on the long side."""
    w, d = _m3_footprint(bool(ext))
    r = min(float(res), float(cells) / max(w, d, 1e-6))
    xs, ys, HV, _ = core.build_height_grid(M3["results"], r, str(method), M3["extent"], bool(ext))
    return {"xs": [float(v) for v in xs], "ys": [float(v) for v in ys],
            "hv": [float(v) for v in HV.ravel()]}


def m3d_stl(res, method, ext, sc, off):
    """The STL file, built exactly as the desktop builds it."""
    xs, ys, HV, _ = core.build_height_grid(M3["results"], float(res), str(method),
                                           M3["extent"], bool(ext))
    top = np.maximum(HV * float(sc) + float(off), 0.0)
    tris, kinds = core.heightfield_mesh(xs, ys, top)
    path = "/session/_model.stl"
    core.write_binary_stl(path, tris, M3["name"])
    return {"stl": STORE.files.pop(path), "n": int(len(tris)), "nx": len(xs), "ny": len(ys)}


# =============================================================================
#      HOME (summary) and COMPARE (methods / reference values), PDF reports
# =============================================================================
def _plt():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 9, "axes.titlesize": 10, "figure.dpi": 110})
    return plt


def _fig_png(fig):
    import io as _io
    b = _io.BytesIO()
    fig.savefig(b, format="png", bbox_inches="tight", facecolor="white")
    _plt().close(fig)
    return b.getvalue()


def _hv_from_tips(tips, ppm, load):
    (a, b), (c, d) = tips
    d1 = float(np.linalg.norm(np.asarray(b) - np.asarray(a)))
    d2 = float(np.linalg.norm(np.asarray(d) - np.asarray(c)))
    dmm = (d1 + d2) / 2 / ppm
    return 1.8544 * load / (dmm * dmm)


def _indents(src):
    """Every measured indent of a source with the information needed for the
    summary and for comparing methods (the original indent for stitched data)."""
    (image_path, inputs, grid, results, cal, paths), mp = _source(src)
    out = []
    for n in grid["nodes"]:
        c = n["cand"]
        if c is None or "HV" not in c:
            continue
        if src == "stitched":
            p = _piece(c["piece"])
            orig = next((m for m in p["measured"] if str(m.get("label")) == str(c.get("label"))), None)
            ppm, load = p["cal"]["px_per_mm"], p["inputs"]["load"]
        else:
            orig, ppm, load = c, cal["px_per_mm"], inputs["load"]
        out.append({"row": n["row"], "col": n["col"], "X": float(c["X_mm"]), "Y": float(c["Y_mm"]),
                    "HV": float(c["HV"]), "d1": float(c["d1_um"]), "d2": float(c["d2_um"]),
                    "flag": _cell_flag(c), "edited": bool(c.get("edited")), "orig": orig,
                    "ppm": ppm, "load": load, "piece": c.get("piece")})
    return out


def _example_indent(ind):
    """A typical indent (HV nearest the median, preferably unflagged) drawn
    with its outline, diagonals and the four corner points."""
    cand = [i for i in ind if i["orig"] is not None and "patch" in i["orig"]]
    if not cand:
        return None, ""
    med = float(np.median([i["HV"] for i in cand]))
    pool = [i for i in cand if not i["flag"]] or cand
    i = min(pool, key=lambda i: abs(i["HV"] - med))
    c = i["orig"]
    img = c["patch"].copy()
    ox, oy = c["patch_xy"]
    f = max(1.0, 420 / max(img.shape[:2]))
    img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
    P = lambda p: (int(round((p[0] - ox) * f)), int(round((p[1] - oy) * f)))
    cnt = np.array([P(p) for p in c["contour"].reshape(-1, 2)], np.int32)
    cv2.polylines(img, [cnt], True, (0, 170, 0), 1, cv2.LINE_AA)
    for (a, b), col in zip(c["tips"], ((0, 140, 255), (255, 120, 30))):
        cv2.line(img, P(a), P(b), col, 2, cv2.LINE_AA)
    for a, b in c["tips"]:
        for t in (a, b):
            cv2.circle(img, P(t), 7, (255, 255, 255), -1, cv2.LINE_AA)
            cv2.circle(img, P(t), 5, (0, 0, 230), -1, cv2.LINE_AA)
    L = int(round(0.05 * i["ppm"] * f))                 # 50 µm scale bar
    h = img.shape[0]
    cv2.rectangle(img, (10, h - 30), (16 + L, h - 8), (255, 255, 255), -1)
    cv2.line(img, (13, h - 15), (13 + L, h - 15), (0, 0, 0), 3)
    cv2.putText(img, "50 um", (13, h - 19), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 0), 1, cv2.LINE_AA)
    cap = (f"Example indent (HV closest to the median): row {i['row']}, col {i['col']}"
           + (f" of {i['piece']}" if i["piece"] else "") +
           f" - d1 {i['d1']:.1f} µm, d2 {i['d2']:.1f} µm, HV {i['HV']:.1f}. "
           f"Red dots = the four corner points used; orange/blue = the two diagonals.")
    return img, cap


def _summary_stats(ind, inputs):
    v = np.array([i["HV"] for i in ind])
    n = len(v)
    sd = float(v.std(ddof=1)) if n > 1 else 0.0
    from scipy import stats as st
    ci = float(st.t.ppf(0.975, n - 1) * sd / math.sqrt(n)) if n > 1 else 0.0
    lo, hi = ind[int(v.argmin())], ind[int(v.argmax())]
    d = np.array([(i["d1"] + i["d2"]) / 2 for i in ind])
    return {"n": n, "mean": float(v.mean()), "sd": sd, "cv": 100 * sd / float(v.mean()),
            "median": float(np.median(v)), "min": float(v.min()), "max": float(v.max()),
            "range": float(v.max() - v.min()), "ci95": ci,
            "q1": float(np.percentile(v, 25)), "q3": float(np.percentile(v, 75)),
            "min_at": f"row {lo['row']}, col {lo['col']} (X {lo['X']:.2f}, Y {lo['Y']:.2f} mm)",
            "max_at": f"row {hi['row']}, col {hi['col']} (X {hi['X']:.2f}, Y {hi['Y']:.2f} mm)",
            "d_mean": float(d.mean()), "flagged": sum(i["flag"] for i in ind),
            "edited": sum(i["edited"] for i in ind), "load": float(inputs["load"])}


def _home_charts(ind, s):
    plt = _plt()
    v = np.array([i["HV"] for i in ind])
    fig, ax = plt.subplots(figsize=(4.6, 2.9))
    ax.hist(v, bins=min(15, max(5, len(v) // 3)), color="#4f9d69", edgecolor="white")
    ax.axvline(s["mean"], color="#1d3f8f", lw=1.5, label=f"mean {s['mean']:.1f}")
    ax.axvline(s["median"], color="#c25d0b", lw=1.2, ls="--", label=f"median {s['median']:.1f}")
    ax.set_xlabel(f"HV{s['load']:g}"); ax.set_ylabel("indents"); ax.set_title("Hardness distribution")
    ax.legend(frameon=False, fontsize=8)
    hist = _fig_png(fig)
    rows = sorted({i["row"] for i in ind}); cols = sorted({i["col"] for i in ind})
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(7.4, 2.9))
    for axx, keys, pos, lab in ((a1, rows, "Y", "row"), (a2, cols, "X", "col")):
        xs, ms, sds = [], [], []
        for k in keys:
            g = [i for i in ind if i[lab] == k]
            xs.append(np.mean([i[pos] for i in g])); hv = [i["HV"] for i in g]
            ms.append(np.mean(hv)); sds.append(np.std(hv, ddof=1) if len(hv) > 1 else 0)
        axx.errorbar(xs, ms, yerr=sds, fmt="o-", color="#1d3f8f", ecolor="#8aa1d1", capsize=3, ms=4)
        axx.set_xlabel(f"{pos} (mm)"); axx.set_ylabel(f"mean HV{s['load']:g}")
        axx.set_title(f"Mean by {'row (along Y)' if lab == 'row' else 'column (along X)'}  ± SD")
        axx.grid(alpha=.3)
    fig.tight_layout()
    prof = _fig_png(fig)
    return hist, prof


def home_summary(src):
    """Statistics, charts and an example indent for the Home tab."""
    (image_path, inputs, grid, results, cal, paths), mp = _source(src)
    ind = _indents(src)
    if not ind:
        raise ValueError("No measured indents.")
    s = _summary_stats(ind, inputs)
    hist, prof = _home_charts(ind, s)
    img, cap = _example_indent(ind)
    return {"stats": s, "hist": hist, "profiles": prof, "example": _png(img) if img is not None else None,
            "caption": cap, "px_per_mm": float(cal["px_per_mm"]), "blank": len(results) - s["n"],
            "pieces": sorted({i["piece"] for i in ind if i["piece"]})}


def _pdf_text_page(pdf, title, lines, plt, extra=None):
    fig = plt.figure(figsize=(8.27, 11.69))
    fig.text(0.07, 0.95, title, fontsize=15, weight="bold", va="top")
    y = 0.91
    for ln in lines:
        bold = ln.startswith("## ")
        fig.text(0.07, y, ln[3:] if bold else ln, fontsize=11 if bold else 9.5,
                 weight="bold" if bold else "normal", va="top", family="DejaVu Sans")
        y -= 0.028 if bold else 0.022
    if extra:
        extra(fig, y)
    pdf.savefig(fig); plt.close(fig)
    return y


def _pdf_image(fig, png, rect):
    import io as _io
    ax = fig.add_axes(rect); ax.axis("off")
    ax.imshow(_plt().imread(_io.BytesIO(png), format="png"))


def _pdf_table_pages(pdf, title, header, rows, plt, per_page=46):
    for k in range(0, len(rows), per_page):
        fig = plt.figure(figsize=(8.27, 11.69))
        fig.text(0.07, 0.96, title + (f" (continued)" if k else ""), fontsize=12, weight="bold", va="top")
        ax = fig.add_axes([0.07, 0.04, 0.86, 0.89]); ax.axis("off")
        chunk = rows[k:k + per_page]
        t = ax.table(cellText=chunk, colLabels=header, loc="upper center", cellLoc="right")
        t.auto_set_font_size(False); t.set_fontsize(8); t.scale(1, 1.15)
        for (r_, c_), cell in t.get_celld().items():
            if r_ == 0:
                cell.set_facecolor("#d9dde3"); cell.set_text_props(weight="bold")
        pdf.savefig(fig); plt.close(fig)


def home_report(src, title, qa_jpg=None):
    """PDF summary: statistics, charts, example indent, colour map, indent
    measurement overview and the full list of indents."""
    import io as _io, datetime
    from matplotlib.backends.backend_pdf import PdfPages
    plt = _plt()
    h = home_summary(src)
    s = h["stats"]
    (image_path, inputs, grid, results, cal, paths), mp = _source(src)
    ind = _indents(src)
    buf = _io.BytesIO()
    with PdfPages(buf) as pdf:
        lines = [f"Generated {datetime.datetime.now():%Y-%m-%d %H:%M} by the Vickers HV Mapping Tool (web)",
                 "Source: " + (", ".join(h["pieces"]) + " (stitched)" if h["pieces"] else os.path.basename(image_path)),
                 f"Load {s['load']:g} kgf; scale {h['px_per_mm']:.2f} px/mm; {s['n']} indents measured"
                 + (f", {h['blank']} blank" if h["blank"] else "")
                 + (f"; {s['edited']} corrected by hand" if s["edited"] else ""), "",
                 "## Statistical summary",
                 f"Mean {s['mean']:.1f} HV   SD {s['sd']:.2f} HV   CV {s['cv']:.1f} %   95 % CI of the mean ± {s['ci95']:.2f} HV",
                 f"Median {s['median']:.1f} HV   quartiles {s['q1']:.1f} to {s['q3']:.1f} HV",
                 f"Minimum {s['min']:.1f} HV at {s['min_at']}",
                 f"Maximum {s['max']:.1f} HV at {s['max_at']}",
                 f"Range {s['range']:.1f} HV   mean diagonal {s['d_mean']:.1f} µm   flagged for checking: {s['flagged']}"]

        def figs(fig, y):
            _pdf_image(fig, h["hist"], [0.05, y - 0.30, 0.48, 0.28])
            if h["example"]:
                _pdf_image(fig, h["example"], [0.55, y - 0.30, 0.40, 0.28])
                fig.text(0.55, y - 0.315, "\n".join(_wrap(h["caption"], 70)), fontsize=7, va="top")
            _pdf_image(fig, h["profiles"], [0.05, max(0.02, y - 0.60), 0.90, 0.24])
        _pdf_text_page(pdf, title, lines, plt, figs)
        # colour map + indent measurement overview
        fig = plt.figure(figsize=(8.27, 11.69))
        fig.text(0.07, 0.96, "Hardness map", fontsize=13, weight="bold", va="top")
        try:
            cmap_open(src)
            r = cmap_render(10, 10, "linear", True, 0.75, True)
            _pdf_image(fig, r["png"], [0.05, 0.62, 0.9, 0.31])
            fig.text(0.07, 0.61, "\n".join(_wrap(r["warn"] + f"  Colour scale {r['lo']:.1f} (green) to "
                                                 f"{r['hi']:.1f} HV (yellow); 10 values per mm, linear.", 110)),
                     fontsize=7.5, va="top")
        except Exception as e:
            fig.text(0.07, 0.9, f"(colour map not available: {e})", fontsize=9)
        if qa_jpg is not None:
            fig.text(0.07, 0.55, "Indent measurements", fontsize=13, weight="bold", va="top")
            img = cv2.imdecode(np.frombuffer(bytes(qa_jpg), np.uint8), cv2.IMREAD_COLOR)
            if img is not None:
                f = min(1.0, 2400 / max(img.shape[:2]))
                img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
                ax = fig.add_axes([0.05, 0.08, 0.9, 0.45]); ax.axis("off")
                ax.imshow(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        pdf.savefig(fig); plt.close(fig)
        rows = [[str(k + 1), str(i["row"]), str(i["col"]), f"{i['X']:.3f}", f"{i['Y']:.3f}", f"{i['d1']:.1f}",
                 f"{i['d2']:.1f}", f"{i['HV']:.1f}", ("*" if i["flag"] else "") + (" edited" if i["edited"] else "")]
                for k, i in enumerate(sorted(ind, key=lambda i: (i["col"], i["row"])))]
        _pdf_table_pages(pdf, "All indents", ["No", "Row", "Col", "X (mm)", "Y (mm)", "d1 (µm)", "d2 (µm)",
                                              f"HV{s['load']:g}", "Note"], rows, plt)
    return buf.getvalue()


def _wrap(text, n):
    import textwrap
    return textwrap.wrap(text, n)


# ----------------------------------------------------------------- compare
METHOD_NAMES = {"current": "Current results (as reported, incl. hand edits)",
                "auto": "Automatic method (no corner assistant)",
                "assistant": "Corner assistant (current model)", "csv": "Uploaded CSV"}


def compare_methods(src):
    """Which per-indent methods can be compared for this source."""
    ind = _indents(src)
    m = core.load_assistant_model()
    ok_ast = m is not None and m.get("chosen") not in (None, "none") and \
        any(i["orig"] is not None and i["orig"].get("corner_feats") for i in ind)
    out = ["current", "auto"] + (["assistant"] if ok_ast else [])
    return {"methods": out, "names": METHOD_NAMES,
            "model": (m or {}).get("version"), "n": len(ind)}


def _method_values(ind, method):
    m = core.load_assistant_model() if method == "assistant" else None
    vals = []
    for i in ind:
        c = i["orig"]
        if method == "current":
            vals.append(i["HV"])
        elif method == "auto":
            vals.append(_hv_from_tips(c["profile_tips"], i["ppm"], i["load"])
                        if c is not None and c.get("profile_tips") else None)
        elif method == "assistant":
            v = None
            if c is not None and c.get("corner_feats"):
                cc = dict(c)
                if core.apply_assistant(cc, m, i["ppm"], i["load"]):
                    v = float(cc["HV"])
            vals.append(v)
    return vals


def _parse_csv_points(text):
    """X, Y, HV from a CSV/TSV (header optional; the first three numeric columns)."""
    pts = []
    for line in str(text).splitlines():
        parts = [p.strip() for p in line.replace(";", ",").replace("\t", ",").split(",")]
        nums = []
        for p in parts:
            try:
                nums.append(float(p))
            except ValueError:
                pass
        if len(nums) >= 3:
            pts.append(tuple(nums[:3]))
    if not pts:
        raise ValueError("No rows with three numbers (X, Y, HV) were found in the CSV.")
    return np.array(pts, float)


def _stats(A, B):
    from scipy import stats as st
    A, B = np.asarray(A, float), np.asarray(B, float)
    n = len(A)
    d = B - A
    e = d / A * 100
    sd_d = float(d.std(ddof=1)) if n > 1 else 0.0
    r = float(np.corrcoef(A, B)[0, 1]) if n > 2 else float("nan")
    slope, icpt = (np.polyfit(A, B, 1) if n > 2 else (float("nan"), float("nan")))
    ccc = (2 * np.cov(A, B, ddof=1)[0, 1] / (A.var(ddof=1) + B.var(ddof=1) + (A.mean() - B.mean()) ** 2)) \
        if n > 2 else float("nan")
    k = int(np.argmax(np.abs(e)))
    try:
        p_t = float(st.ttest_rel(B, A).pvalue) if n > 2 else float("nan")
    except Exception:
        p_t = float("nan")
    try:
        p_w = float(st.wilcoxon(d).pvalue) if n > 5 and np.any(d != 0) else float("nan")
    except Exception:
        p_w = float("nan")
    return {"n": n, "mean_ref": float(A.mean()), "mean_test": float(B.mean()),
            "bias_hv": float(d.mean()), "bias_pct": float(e.mean()), "mae_hv": float(np.abs(d).mean()),
            "mape": float(np.abs(e).mean()), "median_ape": float(np.median(np.abs(e))),
            "rmse_hv": float(np.sqrt((d ** 2).mean())), "rms_pct": float(np.sqrt((e ** 2).mean())),
            "sd_pct": float(e.std(ddof=1)) if n > 1 else 0.0, "max_ape": float(np.abs(e).max()), "max_k": k,
            "within2": int((np.abs(e) <= 2).sum()), "within5": int((np.abs(e) <= 5).sum()),
            "within10": int((np.abs(e) <= 10).sum()), "r": r, "r2": r * r, "slope": float(slope),
            "intercept": float(icpt), "ccc": float(ccc), "loa_lo": float(d.mean() - 1.96 * sd_d),
            "loa_hi": float(d.mean() + 1.96 * sd_d), "p_t": p_t, "p_w": p_w}


def compare(src, ref, test, csv_text, tol_mm):
    """Pair the reference and the compared values indent by indent, compute
    agreement statistics and plots (parity, Bland-Altman, error histogram,
    error map) and keep them for the PDF report."""
    ind = _indents(src)
    tol = float(tol_mm)
    vals, info = {}, {}
    csv_pts = _parse_csv_points(csv_text) if "csv" in (ref, test) else None
    for m in {ref, test}:
        if m != "csv":
            vals[m] = _method_values(ind, m)
    if csv_pts is not None:                  # nearest position, one to one, within the tolerance
        pairs = sorted(((float(np.hypot(i["X"] - x, i["Y"] - y)), k, j)
                        for k, i in enumerate(ind) for j, (x, y, _) in enumerate(csv_pts)))
        used_i, used_j, cv = set(), set(), [None] * len(ind)
        for dist, k, j in pairs:
            if dist > tol:
                break
            if k in used_i or j in used_j:
                continue
            used_i.add(k); used_j.add(j); cv[k] = float(csv_pts[j][2])
        vals["csv"] = cv
        info["csv_rows"] = len(csv_pts)
        info["csv_unmatched"] = len(csv_pts) - len(used_j)
    rows = []
    for k, i in enumerate(ind):
        a, b = vals[ref][k], vals[test][k]
        if a is None or b is None:
            continue
        rows.append({"row": i["row"], "col": i["col"], "X": i["X"], "Y": i["Y"], "piece": i["piece"],
                     "A": float(a), "B": float(b), "d": float(b) - float(a),
                     "e": (float(b) - float(a)) / float(a) * 100})
    if len(rows) < 2:
        raise ValueError("Fewer than two indents could be paired. For an uploaded CSV, check that X and Y "
                         "use the same origin (bottom-left corner of the sample, mm) or raise the tolerance.")
    s = _stats([r["A"] for r in rows], [r["B"] for r in rows])
    mk = rows[s["max_k"]]
    s["max_at"] = f"row {mk['row']}, col {mk['col']}"
    s["unpaired"] = len(ind) - len(rows)
    s.update(info)
    plots = _compare_plots(rows, s, METHOD_NAMES[ref], METHOD_NAMES[test])
    CMP.clear()
    CMP.update(src=src, ref=ref, test=test, rows=rows, stats=s, plots=plots, tol=tol)
    paired = "Row,Col,X_mm,Y_mm,Reference_HV,Compared_HV,Difference_HV,Error_pct\r\n" + "".join(
        f"{r['row']},{r['col']},{r['X']:.3f},{r['Y']:.3f},{r['A']:.1f},{r['B']:.1f},{r['d']:.2f},{r['e']:.2f}\r\n"
        for r in rows)
    return {"stats": s, "plots": plots, "paired_csv": paired, "ref_name": METHOD_NAMES[ref],
            "test_name": METHOD_NAMES[test]}


CMP = {}


def _compare_plots(rows, s, ref_name, test_name):
    plt = _plt()
    A = np.array([r["A"] for r in rows]); B = np.array([r["B"] for r in rows])
    d = B - A; e = d / A * 100
    out = {}
    lo, hi = min(A.min(), B.min()), max(A.max(), B.max()); pad = 0.05 * (hi - lo + 1)
    fig, ax = plt.subplots(figsize=(4.4, 4.0))
    xx = np.linspace(lo - pad, hi + pad, 2)
    ax.fill_between(xx, xx * 0.95, xx * 1.05, color="#9fd3a8", alpha=.35, label="±5 %")
    ax.plot(xx, xx, color="#333", lw=1, label="y = x (perfect agreement)")
    ax.plot(xx, s["slope"] * xx + s["intercept"], color="#c25d0b", lw=1.2, ls="--",
            label=f"fit y = {s['slope']:.3f}x {s['intercept']:+.2f}")
    ax.scatter(A, B, s=18, color="#1d3f8f", zorder=3)
    ax.set_xlim(lo - pad, hi + pad); ax.set_ylim(lo - pad, hi + pad); ax.set_aspect("equal")
    ax.set_xlabel(f"Reference HV\n({ref_name})", fontsize=8); ax.set_ylabel(f"Compared HV\n({test_name})", fontsize=8)
    ax.set_title(f"Parity plot  (R² = {s['r2']:.3f}, CCC = {s['ccc']:.3f})"); ax.legend(fontsize=7, frameon=False)
    out["parity"] = _fig_png(fig)
    fig, ax = plt.subplots(figsize=(4.4, 4.0))
    m = (A + B) / 2
    ax.scatter(m, d, s=18, color="#1d3f8f")
    for y, lab, ls in ((s["bias_hv"], f"bias {s['bias_hv']:+.2f}", "-"), (s["loa_lo"], f"-1.96 SD {s['loa_lo']:+.2f}", "--"),
                       (s["loa_hi"], f"+1.96 SD {s['loa_hi']:+.2f}", "--")):
        ax.axhline(y, color="#c25d0b", ls=ls, lw=1); ax.text(m.max(), y, " " + lab, va="bottom", ha="right", fontsize=7)
    ax.axhline(0, color="#333", lw=.6)
    ax.set_xlabel("Mean of the two (HV)"); ax.set_ylabel("Compared - reference (HV)")
    ax.set_title("Bland-Altman agreement"); ax.grid(alpha=.3)
    out["bland"] = _fig_png(fig)
    fig, ax = plt.subplots(figsize=(4.4, 3.4))
    ax.hist(e, bins=min(15, max(5, len(e) // 3)), color="#4f9d69", edgecolor="white")
    ax.axvline(0, color="#333", lw=.8); ax.axvline(e.mean(), color="#c25d0b", lw=1.2, label=f"mean {e.mean():+.2f} %")
    ax.set_xlabel("Error (%) = (compared - reference) / reference"); ax.set_ylabel("indents")
    ax.set_title("Distribution of the percent error"); ax.legend(fontsize=7, frameon=False)
    out["hist"] = _fig_png(fig)
    fig, ax = plt.subplots(figsize=(6.2, 3.4))
    lim = max(1.0, float(np.abs(e).max()))
    sc = ax.scatter([r["X"] for r in rows], [r["Y"] for r in rows], c=e, cmap="coolwarm", vmin=-lim, vmax=lim,
                    s=60, edgecolor="#333", linewidth=.4)
    fig.colorbar(sc, ax=ax, label="error (%)")
    ax.set_aspect("equal"); ax.set_xlabel("X (mm)"); ax.set_ylabel("Y (mm)"); ax.set_title("Where the differences are")
    out["map"] = _fig_png(fig)
    return out


def compare_report(title):
    """PDF report of the last comparison."""
    import io as _io, datetime
    from matplotlib.backends.backend_pdf import PdfPages
    plt = _plt()
    s, rows = CMP["stats"], CMP["rows"]
    buf = _io.BytesIO()
    fmt_p = lambda p: "n/a" if p != p else (f"{p:.3g}" if p >= 1e-4 else "< 0.0001")
    with PdfPages(buf) as pdf:
        lines = [f"Generated {datetime.datetime.now():%Y-%m-%d %H:%M} by the Vickers HV Mapping Tool (web)",
                 f"Reference: {METHOD_NAMES[CMP['ref']]}", f"Compared:  {METHOD_NAMES[CMP['test']]}",
                 f"Paired indents: {s['n']}" + (f"   (not paired: {s['unpaired']})" if s["unpaired"] else "")
                 + (f"   CSV rows: {s['csv_rows']}, unmatched: {s['csv_unmatched']} (tolerance {CMP['tol']:g} mm)"
                    if "csv_rows" in s else ""), "",
                 "## Agreement",
                 f"Mean reference {s['mean_ref']:.2f} HV, mean compared {s['mean_test']:.2f} HV",
                 f"Bias (mean signed difference): {s['bias_hv']:+.2f} HV = {s['bias_pct']:+.2f} %",
                 f"Mean absolute error: {s['mae_hv']:.2f} HV = {s['mape']:.2f} %   (median {s['median_ape']:.2f} %)",
                 f"RMS error: {s['rmse_hv']:.2f} HV = {s['rms_pct']:.2f} %   SD of the % error: {s['sd_pct']:.2f} %",
                 f"Largest error: {s['max_ape']:.2f} % at {s['max_at']}",
                 f"Within ±2 %: {s['within2']}   within ±5 %: {s['within5']}   within ±10 %: {s['within10']}   (of {s['n']})",
                 f"Bland-Altman 95 % limits of agreement: {s['loa_lo']:+.2f} to {s['loa_hi']:+.2f} HV",
                 f"Pearson r = {s['r']:.4f}, R² = {s['r2']:.4f}; Lin's concordance CCC = {s['ccc']:.4f}",
                 f"Linear fit: compared = {s['slope']:.4f} x reference {s['intercept']:+.3f}",
                 f"Paired t-test p = {fmt_p(s['p_t'])};  Wilcoxon signed-rank p = {fmt_p(s['p_w'])}",
                 "(p < 0.05: the two differ systematically; a small bias can be significant with many indents.)"]

        p = CMP["plots"]

        def figs(fig, y):
            _pdf_image(fig, p["parity"], [0.05, max(0.02, y - 0.40), 0.44, 0.38])
            _pdf_image(fig, p["bland"], [0.51, max(0.02, y - 0.40), 0.44, 0.38])
        _pdf_text_page(pdf, title + " - method comparison", lines, plt, figs)
        fig = plt.figure(figsize=(8.27, 11.69))
        fig.text(0.07, 0.96, "Error distribution and location", fontsize=13, weight="bold", va="top")
        _pdf_image(fig, p["hist"], [0.12, 0.55, 0.76, 0.38])
        _pdf_image(fig, p["map"], [0.07, 0.10, 0.86, 0.40])
        pdf.savefig(fig); plt.close(fig)
        _pdf_table_pages(pdf, "Paired values", ["Row", "Col", "X (mm)", "Y (mm)", "Reference", "Compared",
                                                "Diff (HV)", "Error (%)"],
                         [[str(r["row"]), str(r["col"]), f"{r['X']:.3f}", f"{r['Y']:.3f}", f"{r['A']:.1f}",
                           f"{r['B']:.1f}", f"{r['d']:+.2f}", f"{r['e']:+.2f}"] for r in rows], plt)
    return buf.getvalue()
