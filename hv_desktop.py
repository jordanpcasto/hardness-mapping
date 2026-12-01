"""
hv_desktop.py  -  Vickers HV mapping tool: DESKTOP PROGRAM (Tkinter windows)
=============================================================================
Run THIS file (IDLE: open it and press F5, or double-click it).

It needs hv_core.py in the same folder: that file is the measurement engine
(all calculations, no windows) and holds the CONFIGURATION section with all
tunable settings. This file only contains the windows: main menu,
confirmations, review, Individual Edit, Corner Assistant, stitching, raw
data, colour map and 3D model.
"""
import os
import io
import csv
import math
import json
import re
import shutil
import numpy as np
import cv2

import hv_core
from hv_core import *                      # settings and engine functions
from hv_core import (_rot)



def _open_window(parent, title):
    """
    Create a dialog window. With a parent (the main menu) it is a child
    window on top of the menu; without one it is a standalone window.
    """
    import tkinter as tk
    if parent is None:
        w = tk.Tk()
        is_root = True
    else:
        w = tk.Toplevel(parent)
        w.transient(parent)
        is_root = False
    w.title(title)
    return w, is_root


def _run_window(w, is_root, parent):
    """Wait until the dialog window is closed."""
    if is_root:
        w.mainloop()
    else:
        w.grab_set()          # block the main menu while the dialog is open
        w.focus_set()
        parent.wait_window(w)


def confirm_image_dialog(bgr_image, title, question, parent=None):
    """
    Show an image in a window with Confirm / Cancel buttons.
    Returns True if the user clicked Confirm, False otherwise.
    """
    import tkinter as tk
    from PIL import Image, ImageTk

    h, w = bgr_image.shape[:2]
    s = min(1.0, DISPLAY_MAX_WIDTH / w)
    disp = cv2.resize(bgr_image, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    rgb = cv2.cvtColor(disp, cv2.COLOR_BGR2RGB)

    result = {"ok": False}
    root, is_root = _open_window(parent, title)
    photo = ImageTk.PhotoImage(Image.fromarray(rgb), master=root)
    tk.Label(root, image=photo).pack()
    tk.Label(root, text=question, font=("Segoe UI", 11), wraplength=int(w * s)).pack(pady=6)
    bar = tk.Frame(root)
    bar.pack(pady=6)

    def ok():
        result["ok"] = True
        root.destroy()

    tk.Button(bar, text="Confirm", width=14, command=ok).pack(side="left", padx=8)
    tk.Button(bar, text="Cancel", width=14, command=root.destroy).pack(side="left", padx=8)
    _run_window(root, is_root, parent)
    return result["ok"]


def scale_confirm_dialog(crop_bgr, value_mm, length_px, info, parent=None):
    """
    Show the scale-bar crop with editable fields for the value (mm) and the
    length (px). Returns (value_mm, length_px) or None if cancelled.
    Confirm is refused until both fields hold positive numbers.
    """
    import tkinter as tk
    from tkinter import messagebox
    from PIL import Image, ImageTk

    f = min(6.0, 600 / crop_bgr.shape[1])
    disp = cv2.resize(crop_bgr, None, fx=f, fy=f, interpolation=cv2.INTER_NEAREST)
    result = {}
    root, is_root = _open_window(parent, "Stage 2: scale bar")
    photo = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(disp, cv2.COLOR_BGR2RGB)),
                               master=root)
    tk.Label(root, image=photo, bg="black").pack(padx=8, pady=8)
    tk.Label(root, text=info, justify="left", font=("Segoe UI", 10)).pack(padx=8)

    form = tk.Frame(root); form.pack(pady=8)
    tk.Label(form, text="Scale bar value (mm):").grid(row=0, column=0, sticky="e")
    e_val = tk.Entry(form, width=12); e_val.grid(row=0, column=1, padx=6)
    tk.Label(form, text="(500 µm = 0.5 mm)").grid(row=0, column=2, sticky="w")
    tk.Label(form, text="Scale bar length (px):").grid(row=1, column=0, sticky="e")
    e_px = tk.Entry(form, width=12); e_px.grid(row=1, column=1, padx=6)
    if value_mm is not None:
        e_val.insert(0, f"{value_mm:g}")
    e_px.insert(0, f"{length_px:.2f}")

    def ok():
        try:
            v, p = float(e_val.get()), float(e_px.get())
            if v <= 0 or p <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid input",
                                 "Both fields must be positive numbers.", parent=root)
            return
        result["v"], result["p"] = v, p
        root.destroy()

    bar = tk.Frame(root); bar.pack(pady=8)
    tk.Button(bar, text="Confirm", width=14, command=ok).pack(side="left", padx=8)
    tk.Button(bar, text="Cancel", width=14, command=root.destroy).pack(side="left", padx=8)
    _run_window(root, is_root, parent)
    return (result["v"], result["p"]) if result else None


class ReviewEditor:
    """
    A zoomable window where you can correct the automatic detection.

      Left-click any outlined shape -> toggle it:
                                   green -> red, red -> green,
                                   orange (undecided) -> green
                                   (the program may mark shapes orange when
                                    unsure; your clicks only give green/red)
      Left-click an EMPTY spot  -> add a missed indent there (the tool
                                   outlines the dark shape under the click;
                                   if there is none, nothing is added)
      Highlight orange button   -> yellow rings around every orange shape
      Confirm                   -> only possible when no orange is left
      Mouse wheel               -> zoom in/out around the cursor
      Right-button drag         -> move (pan) the view
      Undo / Fit buttons        -> undo last edit / show the whole sample

    Every change is recorded and written to the log.
    """
    COLORS = {"green": (0, 200, 0), "orange": (0, 140, 255),
              "red": (60, 60, 230)}
    NEXT = {"red": ("user_accepted", "green"), "orange": ("user_accepted", "green"),
            "green": ("user_rejected", "red")}

    def __init__(self, full, preview, scale, cands, norm, ref_area, expected,
                 sample_mask=None):
        self.full, self.preview, self.scale = full, preview, scale
        self.mask = sample_mask
        self.cands, self.norm, self.ref_area = cands, norm, ref_area
        self.expected = expected
        self.edits, self.undo = [], []
        for c in cands:
            c.setdefault("auto_status", c["status"])
            x, y, w, h = cv2.boundingRect(c["contour"])
            c["bbox"] = (x, y, w, h)
        self.result = None
        self.highlight = False

    def _remove(self, cand):
        """Remove one candidate by identity (dicts hold arrays, so == fails)."""
        for i, c in enumerate(self.cands):
            if c is cand:
                del self.cands[i]
                return

    # ----- coordinate helpers -------------------------------------------------
    def to_full(self, cx, cy):
        return self.vx + cx / self.d, self.vy + cy / self.d

    def fit_view(self):
        H, W = self.full.shape[:2]
        self.d = min(self.cw / W, self.ch / H)       # display px per full px
        self.vx = (W - self.cw / self.d) / 2
        self.vy = (H - self.ch / self.d) / 2
        self.render()

    # ----- drawing ------------------------------------------------------------
    def render(self):
        from PIL import Image, ImageTk
        H, W = self.full.shape[:2]
        cw, ch, d = self.cw, self.ch, self.d
        # Visible region in full-res pixels.
        x0, y0 = self.vx, self.vy
        x1, y1 = x0 + cw / d, y0 + ch / d
        # Use the small preview when zoomed out, full image when zoomed in.
        if d <= self.scale:
            src, s = self.preview, self.scale
        else:
            src, s = self.full, 1.0
        sx0, sy0 = max(0, int(x0 * s)), max(0, int(y0 * s))
        sx1, sy1 = min(src.shape[1], int(math.ceil(x1 * s))), min(src.shape[0], int(math.ceil(y1 * s)))
        canvas = np.zeros((ch, cw, 3), np.uint8)
        if sx1 > sx0 and sy1 > sy0:
            crop = src[sy0:sy1, sx0:sx1]
            f = d / s
            tw, th = max(1, int(round(crop.shape[1] * f))), max(1, int(round(crop.shape[0] * f)))
            crop = cv2.resize(crop, (tw, th), interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR)
            ox, oy = int(round((sx0 / s - x0) * d)), int(round((sy0 / s - y0) * d))
            ax0, ay0 = max(0, ox), max(0, oy)
            ax1, ay1 = min(cw, ox + tw), min(ch, oy + th)
            if ax1 > ax0 and ay1 > ay0:
                canvas[ay0:ay1, ax0:ax1] = crop[ay0 - oy:ay1 - oy, ax0 - ox:ax1 - ox]
        t = 2 if d > 0.5 else 1
        for c in self.cands:
            bx, by, bw, bh = c["bbox"]
            if bx > x1 or by > y1 or bx + bw < x0 or by + bh < y0:
                continue
            cls = colour_class(c)
            col = self.COLORS[cls]
            thick = 1 if cls == "red" else t + 1
            pts = ((c["contour"].reshape(-1, 2) - [x0, y0]) * d).round().astype(np.int32)
            cv2.polylines(canvas, [pts], True, col, thick, cv2.LINE_AA)
        # Yellow rings around undecided (orange) shapes, big enough to spot
        # even when zoomed all the way out.
        if self.highlight:
            for c in self.cands:
                if colour_class(c) != "orange":
                    continue
                bx, by, bw, bh = c["bbox"]
                p = (int((bx + bw / 2 - x0) * d), int((by + bh / 2 - y0) * d))
                r = int(max(22, 1.2 * max(bw, bh) * d))
                cv2.circle(canvas, p, r, (0, 0, 0), 7, cv2.LINE_AA)
                cv2.circle(canvas, p, r, (0, 255, 255), 4, cv2.LINE_AA)
                cv2.circle(canvas, p, r + 12, (0, 255, 255), 2, cv2.LINE_AA)
        img = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)
        self.photo = ImageTk.PhotoImage(Image.fromarray(img), master=self.cv)
        self.cv.delete("all")
        self.cv.create_image(0, 0, anchor="nw", image=self.photo)
        self.update_status()

    def counts(self):
        cls = [colour_class(c) for c in self.cands]
        return cls.count("green"), cls.count("orange")

    def update_status(self, extra=None):
        n_inc, n_o = self.counts()
        txt = (f"Accepted: {n_inc} of {self.expected} expected"
               + f"   |   Undecided (orange): {n_o}   |   manual edits: {len(self.edits)}")
        if extra:
            txt += "\n" + extra
        elif n_o:
            txt += "\nDecide every orange shape (click to turn it green or red) before confirming."
        self.status.config(text=txt, fg="darkgreen" if (n_inc == self.expected and not n_o)
                           else "firebrick")
        if hasattr(self, "b_confirm"):
            self.b_confirm.config(state="disabled" if n_o else "normal",
                                  text=f"Confirm ({n_o} orange left)" if n_o else "Confirm")

    # ----- interaction --------------------------------------------------------
    def hit(self, fx, fy):
        """Candidate under a full-res point (with a few screen px tolerance)."""
        tol = 4 / self.d
        best, best_dist = None, 1e18
        for c in self.cands:
            bx, by, bw, bh = c["bbox"]
            if not (bx - tol <= fx <= bx + bw + tol and by - tol <= fy <= by + bh + tol):
                continue
            dist = -cv2.pointPolygonTest(c["contour"], (float(fx), float(fy)), True)
            dist = max(dist, 0) if dist <= tol else 1e18
            if dist < best_dist:
                best, best_dist = c, dist
        return best

    def on_click(self, e):
        fx, fy = self.to_full(e.x, e.y)
        c = self.hit(fx, fy)
        if c is not None:
            old = c["status"]
            cls = colour_class(c)
            new_status, new_cls = self.NEXT[cls]    # green <-> red; orange -> green
            c["status"] = new_status
            self.undo.append(("status", c, old))
            self.edits.append(f"{cls} -> {new_cls} at ({c['centroid_px'][0]:.0f}, "
                              f"{c['centroid_px'][1]:.0f}) px (automatic result: "
                              f"{c['auto_status']})")
        else:
            H, W = self.full.shape[:2]
            ix, iy = int(fx), int(fy)
            if not (0 <= ix < W and 0 <= iy < H) or (
                    self.mask is not None and self.mask[iy, ix] == 0):
                self.update_status("That point is outside the sample; nothing added.")
                return
            cnt = segment_at_click(self.norm, fx, fy, self.ref_area)
            if cnt is not None and len(cnt) >= 5:
                new = {"contour": cnt, "area_px": cv2.contourArea(cnt)}
                new.update(shape_features(cnt))
                new["score"] = diamond_score(new)
                M = cv2.moments(cnt)
                new["centroid_px"] = (M["m10"] / M["m00"], M["m01"] / M["m00"])
                new["status"] = new["auto_status"] = "user_added"
                self.edits.append(f"added indent outlined at ({new['centroid_px'][0]:.0f}, "
                                  f"{new['centroid_px'][1]:.0f}) px")
            else:
                self.update_status("No dark indent-sized shape found at that spot; "
                                   "nothing added. Zoom in and click inside the indent.")
                return
            x, y, w, h = cv2.boundingRect(new["contour"])
            new["bbox"] = (x, y, w, h)
            self.cands.append(new)
            self.undo.append(("add", new))
        self.render()

    def on_undo(self):
        if not self.undo:
            return
        item = self.undo.pop()
        if item[0] == "status":
            item[1]["status"] = item[2]
        elif item[0] == "add":
            self._remove(item[1])
        elif item[0] == "remove_added":
            self.cands.append(item[1])
        self.edits.append("undo")
        self.render()

    def toggle_highlight(self):
        self.highlight = not self.highlight
        self.b_high.config(text="Hide highlight" if self.highlight else "Highlight orange",
                           relief="sunken" if self.highlight else "raised")
        self.render()

    def on_wheel(self, e):
        up = (getattr(e, "delta", 0) > 0) or getattr(e, "num", 0) == 4
        f = 1.25 if up else 1 / 1.25
        H, W = self.full.shape[:2]
        dmin = min(self.cw / W, self.ch / H) * 0.8
        nd = min(max(self.d * f, dmin), 8.0)
        fx, fy = self.to_full(e.x, e.y)              # keep the point under
        self.d = nd                                   # the cursor fixed
        self.vx, self.vy = fx - e.x / nd, fy - e.y / nd
        self.render()

    def on_pan_start(self, e):
        self.pan = (e.x, e.y, self.vx, self.vy)

    def on_pan(self, e):
        x, y, vx, vy = self.pan
        self.vx, self.vy = vx - (e.x - x) / self.d, vy - (e.y - y) / self.d
        self.render()

    def run(self, parent=None):
        import tkinter as tk
        root, is_root = _open_window(parent, "Stage 4: review indents (click to correct)")
        self.cw = min(DISPLAY_MAX_WIDTH, root.winfo_screenwidth() - 80)
        self.ch = min(int(self.cw * 0.5), root.winfo_screenheight() - 220)
        tk.Label(root, justify="left", font=("Segoe UI", 9), text=(
            "GREEN = accepted   |   ORANGE = undecided (needs your decision)   |   RED = rejected\n"
            "Left-click a shape: green <-> red (orange becomes green)   |   "
            "Left-click an EMPTY spot = add a missed indent there\n"
            "Mouse wheel = zoom   |   Right-drag = pan   |   Ctrl+Z = undo")).pack(pady=4)
        self.cv = tk.Canvas(root, width=self.cw, height=self.ch, bg="black",
                            highlightthickness=0, cursor="crosshair")
        self.cv.pack()
        self.status = tk.Label(root, font=("Segoe UI", 11, "bold"))
        self.status.pack(pady=4)
        bar = tk.Frame(root); bar.pack(pady=6)

        def ok():
            if self.counts()[1]:                 # safety net: orange left
                return
            self.result = True
            root.destroy()
        tk.Button(bar, text="Fit view", width=12, command=self.fit_view).pack(side="left", padx=6)
        tk.Button(bar, text="Undo", width=12, command=self.on_undo).pack(side="left", padx=6)
        self.b_high = tk.Button(bar, text="Highlight orange", width=16,
                                command=self.toggle_highlight)
        self.b_high.pack(side="left", padx=6)
        self.b_confirm = tk.Button(bar, text="Confirm", width=20, command=ok)
        self.b_confirm.pack(side="left", padx=6)
        tk.Button(bar, text="Cancel", width=12, command=root.destroy).pack(side="left", padx=6)
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<MouseWheel>", self.on_wheel)        # Windows
        self.cv.bind("<Button-4>", self.on_wheel)          # Linux
        self.cv.bind("<Button-5>", self.on_wheel)
        self.cv.bind("<ButtonPress-3>", self.on_pan_start)
        self.cv.bind("<B3-Motion>", self.on_pan)
        root.bind("<Control-z>", lambda e: self.on_undo())
        self.fit_view()
        _run_window(root, is_root, parent)
        return self.result


def mismatch_dialog(overlay, grid, rows, cols, parent=None):
    """
    Ask what to do when the detected indents do not fill the matrix exactly.
    Returns 'abort', 'continue' or 'blanks'.
    """
    import tkinter as tk
    from PIL import Image, ImageTk
    h, w = overlay.shape[:2]
    s = min(1.0, DISPLAY_MAX_WIDTH / w)
    disp = cv2.resize(overlay, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    choice = {"v": "abort"}
    root, is_root = _open_window(parent, "Stage 5: indent count mismatch")
    photo = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(disp, cv2.COLOR_BGR2RGB)),
                               master=root)
    tk.Label(root, image=photo).pack()
    msg = (f"Expected {rows} x {cols} = {rows * cols} indents. "
           f"Found {grid['found']} on the matrix, {len(grid['missing'])} missing "
           f"(magenta X), {len(grid['extras'])} extra (orange circle).\n"
           f"What would you like to do?")
    tk.Label(root, text=msg, font=("Segoe UI", 11), wraplength=int(w * s)).pack(pady=6)
    bar = tk.Frame(root); bar.pack(pady=8)

    def pick(v):
        choice["v"] = v
        root.destroy()
    for text, v in (("Abort (write nothing)", "abort"),
                    ("Continue: detected indents only", "continue"),
                    ("Continue with blanks for missing", "blanks")):
        tk.Button(bar, text=text, width=30, command=lambda v=v: pick(v)).pack(side="left", padx=6)
    _run_window(root, is_root, parent)
    return choice["v"]


class ResultsWindow:
    """
    Shows the HV matrix as a coloured table laid out like the sample
    (top row first, columns left to right) with positions, plus buttons to
    export a CSV anywhere and to copy the values to the clipboard.
    """

    def __init__(self, parent, image_path, inputs, grid, results, cal, paths):
        import tkinter as tk
        self.tk = tk
        self.parent = parent
        self.results, self.paths = results, paths
        self.rows, self.cols = inputs["rows"], inputs["cols"]
        ppm = cal["px_per_mm"]
        name = os.path.splitext(os.path.basename(image_path))[0]
        self.title_text = f"{name}: Vickers hardness HV{inputs['load']:g}"
        self.default_name = f"{name}_HV_results.csv"

        # (row, col) -> cell info. Positions come from the measured indent,
        # or from the fitted grid for a blank.
        self.cells = {}
        for n in grid["nodes"]:
            c = n["cand"]
            if c is not None and "HV" in c:
                self.cells[(n["row"], n["col"])] = {
                    "HV": c["HV"], "X": c["X_mm"], "Y": c["Y_mm"],
                    "d1": c["d1_um"], "d2": c["d2_um"], "asym": c["asym_pct"],
                    "halves": list(c.get("half_flags") or []), "edited": bool(c.get("edited")),
                    "assist": list(c.get("assist_flags") or []),
                    "flag": bool(c.get("half_flags") or c.get("assist_flags")
                                 or c["asym_pct"] > ASYMMETRY_WARN_PCT)}
            else:
                x, y = n["xy_px"][0] / ppm, n["xy_px"][1] / ppm
                self.cells[(n["row"], n["col"])] = {"HV": None, "X": x, "Y": y,
                                                    "empty": n.get("empty", False)}
        col_x = {j: np.nanmean([v["X"] for (i, jj), v in self.cells.items() if jj == j] + [np.nan])
                 for j in range(1, self.cols + 1)}
        row_y = {i: np.nanmean([v["Y"] for (ii, j), v in self.cells.items() if ii == i] + [np.nan])
                 for i in range(1, self.rows + 1)}
        vals = [v["HV"] for v in self.cells.values() if v["HV"] is not None]
        lo, hi = (min(vals), max(vals)) if vals else (0, 1)

        win, _ = _open_window(parent, "Raw data: " + self.title_text)
        self.win = win
        tk.Label(win, text=self.title_text, font=("Segoe UI", 15, "bold")).pack(pady=(12, 2))
        n_blank = sum(v["HV"] is None for v in self.cells.values())
        sub = (f"{len(vals)} indents" + (f", {n_blank} blank" if n_blank else "")
               + f"  |  load {inputs['load']:g} kgf  |  positions in mm from the sample origin")
        tk.Label(win, text=sub, font=("Segoe UI", 9), fg="gray30").pack()

        tbl = tk.Frame(win, bg="black", padx=1, pady=1)
        tbl.pack(padx=16, pady=10)
        hdr = dict(bg="#a6a6a6", font=("Segoe UI", 10, "bold"), padx=10, pady=4)
        tk.Label(tbl, text="Row / Col", **hdr).grid(row=0, column=0, sticky="nsew", padx=1, pady=1)
        for j in range(1, self.cols + 1):
            xs_ = "-" if np.isnan(col_x[j]) else f"{col_x[j]:.2f}"
            tk.Label(tbl, text=f"Col {j}\nX ≈ {xs_}", **hdr).grid(
                row=0, column=j, sticky="nsew", padx=1, pady=1)
        for r, i in enumerate(range(self.rows, 0, -1), start=1):     # top row first
            ys_ = "-" if np.isnan(row_y[i]) else f"{row_y[i]:.2f}"
            tk.Label(tbl, text=f"Row {i}   Y ≈ {ys_}", anchor="w", **hdr).grid(
                row=r, column=0, sticky="nsew", padx=1, pady=1)
            for j in range(1, self.cols + 1):
                v = self.cells[(i, j)]
                txt = "" if v["HV"] is None else (f"{v['HV']:.1f}" + (" *" if v["flag"] else "")
                                                  + (" †" if v.get("edited") else ""))
                bg = ("#d9d9d9" if v.get("empty") else "white") if v["HV"] is None \
                    else hv_colour(v["HV"], lo, hi)
                lab = tk.Label(tbl, text=txt, bg=bg, width=10, font=("Segoe UI", 11), pady=4)
                lab.grid(row=r, column=j, sticky="nsew", padx=1, pady=1)
                lab.bind("<Enter>", lambda e, i=i, j=j: self.show_cell(i, j))

        if vals:
            a = np.array(vals)
            sd = a.std(ddof=1) if len(a) > 1 else 0.0
            stats = (f"Mean {a.mean():.1f} HV   |   SD {sd:.1f}   |   min {a.min():.1f}   |   "
                     f"max {a.max():.1f}   |   colour: green = lowest, yellow = highest")
            tk.Label(win, text=stats, font=("Segoe UI", 10)).pack()
        n_flag = sum(1 for v in self.cells.values() if v.get("flag"))
        tk.Label(win, justify="left", font=("Segoe UI", 9), fg="#7a4b00", text=(
            f"* = measurement flagged for checking ({n_flag} of {len(vals)} indents): the two "
            f"diagonals differ by more than {ASYMMETRY_WARN_PCT:g} %, and/or the two halves of a "
            f"diagonal differ by more\n   than {HALF_DIAGONAL_WARN_PCT:g} % (often a pore or crack "
            f"at a tip, or a tilted surface), or the corner assistant was unsure. The HV value is "
            f"still calculated\n   from the mean diagonal; check these indents before relying on "
            f"them.   † = tips corrected by hand in Individual Edit.")
        ).pack(pady=(4, 0))
        self.info = tk.Label(win, text="Hover over a cell for its exact position, diagonals and "
                                       "any flag reason.", font=("Segoe UI", 9), fg="gray30")
        self.info.pack(pady=(4, 8))

        bar = tk.Frame(win); bar.pack(pady=(0, 6))
        for text, cmd in (("Export as CSV...", self.export_csv),
                          ("Copy values", self.copy_values),
                          ("Copy values with positions", self.copy_with_positions),
                          ("Open QA image", lambda: self.open_file(paths["qa"])),
                          ("Close", win.destroy)):
            tk.Button(bar, text=text, width=24 if "positions" in text else 16,
                      command=cmd).pack(side="left", padx=5)
        self.msg = tk.Label(win, text=f"Results also saved automatically next to the image:\n"
                                      f"{paths['csv']}", font=("Segoe UI", 8), fg="gray40")
        self.msg.pack(pady=(0, 10))

    def show_cell(self, i, j):
        v = self.cells[(i, j)]
        if v.get("empty"):
            t = f"Row {i}, Col {j}: no indent position here (stitched matrices of different sizes)"
        elif v["HV"] is None:
            t = f"Row {i}, Col {j}: no indent measured (blank)   X = {v['X']:.3f} mm, Y = {v['Y']:.3f} mm"
        else:
            t = (f"Row {i}, Col {j}:   X = {v['X']:.3f} mm,  Y = {v['Y']:.3f} mm,   "
                 f"d1 = {v['d1']:.1f} µm,  d2 = {v['d2']:.1f} µm,   HV = {v['HV']:.1f}")
            if v.get("flag"):
                why = []
                if v["asym"] > ASYMMETRY_WARN_PCT:
                    why.append(f"diagonals differ by {v['asym']:.1f} % (limit "
                               f"{ASYMMETRY_WARN_PCT:g} %)")
                if v["halves"]:
                    why.append(f"uneven halves of {' and '.join(v['halves'])} "
                               f"(limit {HALF_DIAGONAL_WARN_PCT:g} %)")
                if v.get("assist"):
                    why.append("assistant: " + ", ".join(v["assist"]))
                t += "\n*  Flagged: " + "; ".join(why)
        self.info.config(text=t, fg="black")

    def matrix_text(self):
        """HV values as tab-separated lines, top row first: pastes into Excel
        or Google Sheets as a grid."""
        lines = []
        for i in range(self.rows, 0, -1):
            lines.append("\t".join("" if self.cells[(i, j)]["HV"] is None
                                   else f"{self.cells[(i, j)]['HV']:.1f}"
                                   for j in range(1, self.cols + 1)))
        return "\n".join(lines)

    def _to_clipboard(self, text, what):
        self.win.clipboard_clear()
        self.win.clipboard_append(text)
        self.win.update()                  # keep the clipboard after the click
        self.msg.config(text=f"Copied {what} to the clipboard. Paste with Ctrl+V.",
                        fg="darkgreen")

    def copy_values(self):
        self._to_clipboard(self.matrix_text(),
                           f"the {self.rows} x {self.cols} HV values (top row first)")

    def copy_with_positions(self):
        lines = ["X_mm\tY_mm\tHV"]
        for r in self.results:
            lines.append(f"{r['X_mm']:.3f}\t{r['Y_mm']:.3f}\t"
                         + ("" if r["HV"] is None else f"{r['HV']:.1f}"))
        self._to_clipboard("\n".join(lines), f"{len(self.results)} rows of X, Y, HV")

    def export_csv(self):
        from tkinter import filedialog, messagebox
        p = filedialog.asksaveasfilename(
            parent=self.win, title="Export results as CSV",
            initialdir=os.path.dirname(self.paths["csv"]), initialfile=self.default_name,
            defaultextension=".csv", filetypes=[("CSV file", "*.csv"), ("All files", "*.*")])
        if not p:
            return
        try:
            write_csv(p, self.results)
        except PermissionError:
            messagebox.showerror("Could not save", f"{p}\n\nThe file may be open in Excel. "
                                 f"Close it and try again.", parent=self.win)
            return
        self.msg.config(text=f"Exported: {p}", fg="darkgreen")

    @staticmethod
    def open_file(path):
        try:
            os.startfile(path)                        # Windows
        except AttributeError:
            import subprocess, sys
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


class ColorMapWindow:
    """
    The original image with an interpolated HV colour map on top, adjustable
    grid resolution (values per mm in X and Y), and export / copy of the
    interpolated matrix.
    """
    RES_MIN, RES_MAX = 0.1, 500.0          # allowed values per mm (typed)
    SLIDER_MAX = 50                        # slider range 1..50 per mm
    CELL_WARN = 2_000_000                  # warn before exporting more cells

    def __init__(self, parent, image_path, inputs, grid, results, cal, paths,
                 preview, scale, axes):
        import tkinter as tk
        self.tk = tk
        self.preview, self.scale, self.axes = preview, scale, axes
        self.ppm = cal["px_per_mm"]
        self.paths = paths
        name = os.path.splitext(os.path.basename(image_path))[0]
        self.title_text = f"{name}: interpolated Vickers hardness HV{inputs['load']:g}"
        self.default_name = f"{name}_HV_interpolated_matrix.csv"

        meas = [r for r in results if r["HV"] is not None]
        self.pts = np.array([[r["X_mm"], r["Y_mm"]] for r in meas], np.float64)
        self.hv = np.array([r["HV"] for r in meas], np.float64)
        self.lo, self.hi = float(self.hv.min()), float(self.hv.max())
        self.x0, self.x1 = self.pts[:, 0].min(), self.pts[:, 0].max()
        self.y0, self.y1 = self.pts[:, 1].min(), self.pts[:, 1].max()
        make_interpolator(self.pts, self.hv, "linear")   # fail early if impossible
        self.outlines = sample_outlines_mm(axes, self.ppm)
        self.outline = np.vstack(self.outlines)          # all outline points
        from scipy.spatial import ConvexHull
        self.hull = self.pts[ConvexHull(self.pts).vertices]

        # Display geometry: the preview image fitted to the window width.
        h, w = preview.shape[:2]
        self.ds = min(1.0, DISPLAY_MAX_WIDTH / w, 650 / h)
        self.dw, self.dh = int(w * self.ds), int(h * self.ds)
        self.base = cv2.cvtColor(cv2.resize(preview, (self.dw, self.dh),
                                            interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
        # Sample coordinates (mm) of every display pixel, computed once.
        u, v = np.meshgrid(np.arange(self.dw) + 0.5, np.arange(self.dh) + 0.5)
        f = 1.0 / (self.scale * self.ds)                 # display px -> full px
        dx = u * f - axes["origin_px"][0]
        dy = v * f - axes["origin_px"][1]
        self.Xpix = (dx * axes["x_unit"][0] + dy * axes["x_unit"][1]) / self.ppm
        self.Ypix = (dx * axes["y_unit"][0] + dy * axes["y_unit"][1]) / self.ppm
        # Display position of each indent; sample mask at display size.
        self.ind_disp = [self.mm_to_disp(x, y) for x, y in self.pts]
        self.disp_mask = cv2.resize(axes["sample_mask"], (self.dw, self.dh),
                                    interpolation=cv2.INTER_NEAREST) > 0

        win, _ = _open_window(parent, "Colour map: " + self.title_text)
        self.win = win
        tk.Label(win, text=self.title_text, font=("Segoe UI", 14, "bold")).pack(pady=(10, 0))
        self.warn = tk.Label(win, font=("Segoe UI", 9), fg="firebrick")
        self.warn.pack()
        self.canvas = tk.Label(win, bg="black")
        self.canvas.pack(padx=10, pady=6)
        self.legend = tk.Label(win)
        self.legend.pack()

        ctl = tk.Frame(win); ctl.pack(pady=6)
        self.res = {}
        for r, (axis, label) in enumerate((("x", "X resolution (values per mm):"),
                                           ("y", "Y resolution (values per mm):"))):
            tk.Label(ctl, text=label).grid(row=r, column=0, sticky="e")
            var = tk.DoubleVar(value=10.0)
            sl = tk.Scale(ctl, from_=1, to=self.SLIDER_MAX, resolution=1, orient="horizontal",
                          length=320, showvalue=False, variable=var,
                          command=lambda _v, a=axis: self.slider_moved(a))
            sl.grid(row=r, column=1, padx=6)
            ent = tk.Entry(ctl, width=8)
            ent.insert(0, "10")
            ent.grid(row=r, column=2)
            ent.bind("<Return>", lambda e, a=axis: self.entry_changed(a))
            ent.bind("<FocusOut>", lambda e, a=axis: self.entry_changed(a))
            tk.Label(ctl, text="(type any value 0.1-500, press Enter)", fg="gray40").grid(
                row=r, column=3, sticky="w", padx=4)
            self.res[axis] = {"value": 10.0, "var": var, "entry": ent}

        opt = tk.Frame(win); opt.pack(pady=2)
        tk.Label(opt, text="Interpolation:").pack(side="left")
        self.method = tk.StringVar(value="linear")
        for txt, val in (("Linear", "linear"), ("Smooth (spline)", "cubic")):
            tk.Radiobutton(opt, text=txt, variable=self.method, value=val,
                           command=self.schedule).pack(side="left", padx=4)
        self.extrap = tk.BooleanVar(value=True)
        tk.Checkbutton(opt, text="Extrapolate to sample edges", variable=self.extrap,
                       command=self.schedule).pack(side="left", padx=8)
        tk.Label(opt, text="   Opacity:").pack(side="left")
        self.alpha = tk.DoubleVar(value=0.7)
        tk.Scale(opt, from_=0.1, to=1.0, resolution=0.05, orient="horizontal", length=140,
                 variable=self.alpha, command=lambda _v: self.schedule()).pack(side="left")
        self.show_pts = tk.BooleanVar(value=True)
        tk.Checkbutton(opt, text="Show indents", variable=self.show_pts,
                       command=self.schedule).pack(side="left", padx=6)

        self.info = tk.Label(win, font=("Segoe UI", 9), fg="gray30")
        self.info.pack()
        bar = tk.Frame(win); bar.pack(pady=6)
        for text, cmd in (("Export as CSV...", self.export_csv),
                          ("Copy data", self.copy_data),
                          ("Save image...", self.save_image),
                          ("Close", win.destroy)):
            tk.Button(bar, text=text, width=16, command=cmd).pack(side="left", padx=5)
        self.msg = tk.Label(win, font=("Segoe UI", 9))
        self.msg.pack(pady=(0, 8))
        self._job = None
        self.render()

    def mm_to_disp(self, x, y):
        a = self.axes
        return (a["origin_px"] + (x * a["x_unit"] + y * a["y_unit"]) * self.ppm) \
            * self.scale * self.ds

    # ----- resolution controls ------------------------------------------------
    def slider_moved(self, axis):
        r = self.res[axis]
        r["value"] = float(r["var"].get())
        r["entry"].delete(0, "end")
        r["entry"].insert(0, f"{r['value']:g}")
        self.schedule()

    def entry_changed(self, axis):
        r = self.res[axis]
        try:
            v = float(r["entry"].get().replace(",", "."))
            if not (self.RES_MIN <= v <= self.RES_MAX):
                raise ValueError
        except ValueError:
            self.msg.config(text=f"Resolution must be a number between {self.RES_MIN:g} and "
                                 f"{self.RES_MAX:g} values per mm.", fg="firebrick")
            r["entry"].delete(0, "end")
            r["entry"].insert(0, f"{r['value']:g}")
            return
        r["value"] = v
        r["var"].set(min(max(v, 1), self.SLIDER_MAX))   # slider follows if in range
        self.schedule()

    def schedule(self):
        """Redraw shortly after the last change (keeps sliders responsive)."""
        if self._job is not None:
            self.win.after_cancel(self._job)
        self._job = self.win.after(120, self.render)

    # ----- the interpolated grid -------------------------------------------------
    def grid_values(self):
        """
        Interpolated HV on a regular grid in sample coordinates.
        Returns (xs, ys, Z) with Z[iy, ix] at (xs[ix], ys[iy]); NaN outside
        the area enclosed by the indents. ys ascend (bottom to top).
        """
        rx, ry = self.res["x"]["value"], self.res["y"]["value"]
        ext = self.extrap.get()
        src = self.outline if ext else self.pts          # grid covers this area
        self.x0, self.x1 = src[:, 0].min(), src[:, 0].max()
        self.y0, self.y1 = src[:, 1].min(), src[:, 1].max()
        nx = int(math.floor((self.x1 - self.x0) * rx + 1e-9)) + 1
        ny = int(math.floor((self.y1 - self.y0) * ry + 1e-9)) + 1
        xs = self.x0 + np.arange(nx) / rx
        ys = self.y0 + np.arange(ny) / ry
        interp = make_interpolator(self.pts, self.hv, self.method.get(), extrapolate=ext)
        GX, GY = np.meshgrid(xs, ys)
        Z = interp(GX, GY)
        if ext:                                          # blank outside the sample
            inside = np.zeros(Z.shape, bool)
            for poly in self.outlines:
                inside |= polygon_grid_mask(poly, xs, ys)
            Z[~inside] = np.nan
        return xs, ys, Z

    def render(self):
        from PIL import Image, ImageTk
        self._job = None
        xs, ys, Z = self.grid_values()
        rx, ry = self.res["x"]["value"], self.res["y"]["value"]
        # Each display pixel shows the value of the grid cell it falls in, so
        # what you see is exactly what is exported.
        ix = np.round((self.Xpix - self.x0) * rx).astype(np.int64)
        iy = np.round((self.Ypix - self.y0) * ry).astype(np.int64)
        inside = (ix >= 0) & (ix < len(xs)) & (iy >= 0) & (iy < len(ys))
        vals = np.full(self.Xpix.shape, np.nan)
        vals[inside] = Z[iy[inside], ix[inside]]
        ok = ~np.isnan(vals) & self.disp_mask
        ext = self.extrap.get()
        # Colour scale = range of the values shown (extrapolation can go
        # beyond the measured range).
        self.lo, self.hi = float(np.nanmin(Z)), float(np.nanmax(Z))
        out = self.base.copy()
        a = float(self.alpha.get())
        col = hv_rgb_array(vals[ok], self.lo, self.hi).astype(np.float64)
        out[ok] = np.round(out[ok] * (1 - a) + col * a).astype(np.uint8)
        if ext:            # dashed outline of the measured area (indent hull)
            hp = np.array([self.mm_to_disp(x, y) for x, y in self.hull])
            for a_, b_ in zip(hp, np.roll(hp, -1, axis=0)):
                L = np.linalg.norm(b_ - a_)
                for t0 in np.arange(0, L, 12):
                    p0 = a_ + (b_ - a_) * (t0 / L)
                    p1 = a_ + (b_ - a_) * (min(t0 + 7, L) / L)
                    cv2.line(out, tuple(np.round(p0).astype(int)), tuple(np.round(p1).astype(int)),
                             (30, 30, 30), 2, cv2.LINE_AA)
        if self.show_pts.get():
            for p in self.ind_disp:
                cv2.circle(out, (int(p[0]), int(p[1])), 4, (0, 0, 0), -1, cv2.LINE_AA)
                cv2.circle(out, (int(p[0]), int(p[1])), 4, (255, 255, 255), 1, cv2.LINE_AA)
        self.last_render = out
        self.photo = ImageTk.PhotoImage(Image.fromarray(out), master=self.win)
        self.canvas.config(image=self.photo)
        self.render_legend()
        n = np.count_nonzero(~np.isnan(Z))
        where = "inside the sample outline" if ext else "inside the indent area"
        self.info.config(text=(
            f"Grid: {len(xs)} x {len(ys)} points (X {xs[0]:.3f} to {xs[-1]:.3f} mm, "
            f"Y {ys[0]:.3f} to {ys[-1]:.3f} mm; step {1 / rx * 1000:.1f} µm x "
            f"{1 / ry * 1000:.1f} µm); {n} values {where}; shown range "
            f"{self.lo:.1f}-{self.hi:.1f} HV (measured {self.hv.min():.1f}-{self.hv.max():.1f})"))
        if ext:
            self.warn.config(text=(
                f"Values are estimates from {len(self.hv)} measured indents (black dots): "
                f"interpolated inside the dashed line, EXTRAPOLATED outside it "
                f"(less reliable the farther from the indents)."))
        else:
            self.warn.config(text=(
                f"Colours between indents are INTERPOLATED estimates from {len(self.hv)} "
                f"measured indents (black dots). Only the area enclosed by the indents is coloured."))

    def render_legend(self):
        from PIL import Image, ImageTk
        w, h = 360, 16
        bar = np.repeat(hv_rgb_array(np.linspace(self.lo, self.hi, w), self.lo, self.hi)[None],
                        h, axis=0)
        img = np.full((h + 22, w + 120, 3), 240, np.uint8)
        img[0:h, 60:60 + w] = bar
        for v, x in ((self.lo, 60), ((self.lo + self.hi) / 2, 60 + w // 2), (self.hi, 60 + w)):
            cv2.putText(img, f"{v:.1f}", (x - 14, h + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
                        (40, 40, 40), 1, cv2.LINE_AA)
        cv2.putText(img, "HV", (20, 13), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (40, 40, 40), 1, cv2.LINE_AA)
        self.legend_photo = ImageTk.PhotoImage(Image.fromarray(img), master=self.win)
        self.legend.config(image=self.legend_photo)

    # ----- export ------------------------------------------------------------------
    def matrix_rows(self):
        """
        The interpolated values as a matrix: first row = X positions (mm),
        first column = Y positions (mm), top row of the sample first.
        Blank cells are outside the area enclosed by the indents.
        """
        xs, ys, Z = self.grid_values()
        rows = [["Y_mm (rows) / X_mm (columns)"] + [f"{x:.3f}" for x in xs]]
        for iy in range(len(ys) - 1, -1, -1):
            rows.append([f"{ys[iy]:.3f}"] + ["" if np.isnan(z) else f"{z:.1f}"
                                             for z in Z[iy]])
        return rows

    def _size_ok(self):
        from tkinter import messagebox
        xs, ys, _ = self.grid_values()
        n = len(xs) * len(ys)
        if n > self.CELL_WARN:
            return messagebox.askyesno(
                "Large matrix", f"This matrix has {len(xs)} x {len(ys)} = {n:,} values and may "
                f"be slow to open in Excel (max 16,384 columns). Continue?", parent=self.win)
        if len(xs) + 1 > 16384:
            return messagebox.askyesno(
                "Too wide for Excel", f"{len(xs)} columns exceeds Excel's limit of 16,384. "
                f"Lower the X resolution, or continue anyway?", parent=self.win)
        return True

    def export_csv(self):
        import csv
        from tkinter import filedialog, messagebox
        if not self._size_ok():
            return
        p = filedialog.asksaveasfilename(
            parent=self.win, title="Export interpolated matrix as CSV",
            initialdir=os.path.dirname(self.paths["csv"]), initialfile=self.default_name,
            defaultextension=".csv", filetypes=[("CSV file", "*.csv"), ("All files", "*.*")])
        if not p:
            return
        try:
            with open(p, "w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerows(self.matrix_rows())
        except PermissionError:
            messagebox.showerror("Could not save", f"{p}\n\nThe file may be open in Excel. "
                                 f"Close it and try again.", parent=self.win)
            return
        self.msg.config(text=f"Exported: {p}", fg="darkgreen")

    def copy_data(self):
        if not self._size_ok():
            return
        rows = self.matrix_rows()
        self.win.clipboard_clear()
        self.win.clipboard_append("\n".join("\t".join(r) for r in rows))
        self.win.update()
        self.msg.config(text=f"Copied a {len(rows) - 1} x {len(rows[0]) - 1} matrix (with X "
                             f"header row and Y first column). Paste with Ctrl+V.", fg="darkgreen")

    def save_image(self):
        from tkinter import filedialog
        p = filedialog.asksaveasfilename(
            parent=self.win, title="Save colour map image",
            initialdir=os.path.dirname(self.paths["csv"]),
            initialfile=os.path.splitext(self.default_name)[0].replace("_matrix", "_map") + ".png",
            defaultextension=".png", filetypes=[("PNG image", "*.png")])
        if p:
            cv2.imencode(".png", cv2.cvtColor(self.last_render, cv2.COLOR_RGB2BGR))[1].tofile(p)
            self.msg.config(text=f"Saved: {p}", fg="darkgreen")


class SliderEntry:
    """A slider with a typed-value box beside it, kept in sync."""

    def __init__(self, parent, row, label, from_, to, step, value, vmin, vmax, callback,
                 fmt="{:g}", hint=""):
        import tkinter as tk
        self.vmin, self.vmax, self.cb, self.fmt = vmin, vmax, callback, fmt
        self.from_, self.to = from_, to
        self.value = value
        tk.Label(parent, text=label, anchor="w").grid(row=row, column=0, columnspan=2,
                                                      sticky="w", pady=(6, 0))
        self._mute = False
        self.var = tk.DoubleVar(value=min(max(value, from_), to))
        self.scale_w = tk.Scale(parent, from_=from_, to=to, resolution=step,
                                orient="horizontal", length=230, showvalue=False,
                                variable=self.var, command=lambda _v: self._slid())
        self.scale_w.grid(row=row + 1, column=0, sticky="w")
        self.ent = tk.Entry(parent, width=9)
        self.ent.grid(row=row + 1, column=1, sticky="w", padx=4)
        self.ent.insert(0, fmt.format(value))
        self.ent.bind("<Return>", lambda e: self._typed())
        self.ent.bind("<FocusOut>", lambda e: self._typed())
        self.hint = None
        if hint:
            self.hint = tk.Label(parent, text=hint, fg="gray40", font=("Segoe UI", 8))
            self.hint.grid(row=row + 2, column=0, columnspan=2, sticky="w")

    def _slid(self):
        if self._mute:
            return
        self.value = float(self.var.get())
        self.ent.delete(0, "end"); self.ent.insert(0, self.fmt.format(self.value))
        self.cb()

    def _typed(self):
        try:
            v = float(self.ent.get().replace(",", "."))
            if not (self.vmin <= v <= self.vmax):
                raise ValueError
        except ValueError:
            self.ent.delete(0, "end"); self.ent.insert(0, self.fmt.format(self.value))
            return
        if abs(v - self.value) < 1e-12:
            return
        self.value = v
        self.var.set(min(max(v, self.from_), self.to))
        self.cb()

    def set_range(self, vmin, vmax, from_=None, to=None):
        """Change the allowed typed range and (optionally) the slider range."""
        self.vmin, self.vmax = vmin, vmax
        if from_ is not None:
            self.from_, self.to = from_, to
            self._mute = True
            self.scale_w.config(from_=from_, to=to)
            self._mute = False

    def set_value(self, v):
        """Set the value without triggering the callback."""
        self.value = v
        self._mute = True
        self.var.set(min(max(v, self.from_), self.to))
        self._mute = False
        self.ent.delete(0, "end"); self.ent.insert(0, self.fmt.format(v))


class Model3DWindow:
    """Interactive orthographic 3D view of the hardness relief + STL export."""
    VIEW_W, VIEW_H = 900, 620
    PREVIEW_CELLS = 70          # mesh cells (long side) while dragging
    VIEW_CELLS = 160            # mesh cells (long side) for the still view

    def __init__(self, parent, image_path, inputs, grid, results, cal, paths, axes=None):
        import tkinter as tk
        self.tk = tk
        self.results, self.paths = results, paths
        self.extent = None
        if axes is not None:                     # sample's bounding rectangle (mm)
            o = np.vstack(sample_outlines_mm(axes, cal["px_per_mm"]))
            self.extent = (o[:, 0].min(), o[:, 0].max(), o[:, 1].min(), o[:, 1].max())
        name = os.path.splitext(os.path.basename(image_path))[0]
        self.name = name
        self.title_text = f"{name}: Vickers hardness HV{inputs['load']:g} relief"
        hv = np.array([r["HV"] for r in results if r["HV"] is not None])
        self.hv_min, self.hv_max = float(hv.min()), float(hv.max())
        self.extrap = tk.BooleanVar(value=self.extent is not None)
        # Test that a surface can be made at all (needs an area of indents).
        build_height_grid(results, 2, "linear")
        meas = [r for r in results if r["HV"] is not None]
        width = max(r["X_mm"] for r in meas) - min(r["X_mm"] for r in meas)
        depth = max(r["Y_mm"] for r in meas) - min(r["Y_mm"] for r in meas)
        rel = max(self.hv_max - self.hv_min, 1e-6)
        # Default scale: relief height about 15 % of the model's long side.
        scale0 = float(f"{0.15 * max(width, depth) / rel:.2g}")

        self.R = _rot(*VIEWS["ISO"]) @ VIEWER_FRAME.T   # model -> camera rotation
        self.zoom, self.pan = 1.0, np.array([0.0, 0.0])
        self.bg_dark = False
        self.colour = (176, 180, 188)                 # RGB, neutral grey
        self._job, self._drag = None, None
        self._mesh_key, self._mesh = None, {}

        win, _ = _open_window(parent, "3D model: " + self.title_text)
        self.win = win
        left = tk.Frame(win); left.grid(row=0, column=0, padx=8, pady=8, sticky="n")
        right = tk.Frame(win); right.grid(row=0, column=1, padx=8, pady=8, sticky="n")
        tk.Label(left, text=self.title_text, font=("Segoe UI", 13, "bold")).pack()
        self.view = tk.Label(left, bd=1, relief="sunken", cursor="fleur")
        self.view.pack()
        tk.Label(left, fg="gray30", font=("Segoe UI", 9), text=(
            "Left-drag = rotate   |   Right- or middle-drag = pan   |   Wheel = zoom   |   "
            "Cube: click a face = view normal to it, click a corner dot = 3-face corner view"
            )).pack(pady=(4, 0))
        tk.Label(left, fg="firebrick", font=("Segoe UI", 9), text=(
            "Surface between indents is interpolated; with 'Extend to sample edges' it is "
            "extrapolated beyond them (estimates, not measurements).")).pack()

        # --- controls ------------------------------------------------------
        r = 0
        tk.Label(right, text="Height", font=("Segoe UI", 10, "bold")).grid(row=r, column=0, sticky="w"); r += 1
        # Height of a point:  z = HV x scale + offset   (offset in mm, added
        # AFTER scaling). Changing the scale keeps the base thickness under
        # the lowest point constant by adjusting the offset.
        self.base_t = 2.0                    # mm of material under the lowest point
        self.s_scale = SliderEntry(right, r, "Vertical scale (mm of height per 1 HV):",
                                   0.005, 1.0, 0.005, scale0, 1e-5, 100, self.scale_changed,
                                   fmt="{:.4g}"); r += 2
        off0 = self.base_t - self.hv_min * scale0
        self.s_off = SliderEntry(right, r, "Base offset (mm, added after scaling):",
                                 off0 - self.base_t, off0 + 20, 0.1, off0,
                                 off0 - self.base_t, 1e5, self.offset_changed, fmt="{:.4g}",
                                 hint=""); r += 3
        self.update_offset_range()
        self.s_res = SliderEntry(right, r, "Surface resolution (points per mm):",
                                 1, 30, 1, 5.0, 0.2, 100, self.changed, fmt="{:g}"); r += 2
        self.method = tk.StringVar(value="linear")
        mf = tk.Frame(right); mf.grid(row=r, column=0, columnspan=2, sticky="w", pady=(4, 0)); r += 1
        tk.Label(mf, text="Interpolation:").pack(side="left")
        for t, v in (("Linear", "linear"), ("Smooth", "cubic")):
            tk.Radiobutton(mf, text=t, variable=self.method, value=v,
                           command=self.surface_changed).pack(side="left")
        tk.Checkbutton(right, text="Extend to sample edges (extrapolated)", variable=self.extrap,
                       state="normal" if self.extent is not None else "disabled",
                       command=self.surface_changed).grid(row=r, column=0, columnspan=2,
                                                          sticky="w"); r += 1
        self.dims = tk.Label(right, justify="left", font=("Segoe UI", 9), fg="gray20")
        self.dims.grid(row=r, column=0, columnspan=2, sticky="w", pady=(4, 8)); r += 1

        tk.Label(right, text="Appearance", font=("Segoe UI", 10, "bold")).grid(row=r, column=0, sticky="w"); r += 1
        tk.Label(right, text="Model colour (whole model):").grid(row=r, column=0, columnspan=2,
                                                                 sticky="w"); r += 1
        rgbf = tk.Frame(right); rgbf.grid(row=r, column=0, columnspan=2, sticky="w", pady=2); r += 1
        tk.Button(rgbf, text="Colour panel...", command=self.pick_colour).pack(side="left")
        self.rgb_ent = []
        for k, ch in enumerate("RGB"):
            tk.Label(rgbf, text=f" {ch}").pack(side="left")
            e = tk.Entry(rgbf, width=4); e.insert(0, str(self.colour[k])); e.pack(side="left")
            e.bind("<Return>", lambda ev: self.rgb_typed())
            e.bind("<FocusOut>", lambda ev: self.rgb_typed())
            self.rgb_ent.append(e)
        self.swatch = tk.Label(rgbf, width=3, bg="#%02x%02x%02x" % self.colour, relief="groove")
        self.swatch.pack(side="left", padx=6)
        self.hv_colours = tk.BooleanVar(value=False)
        self.sw_hv = tk.Checkbutton(right, text="Hardness colours on top surface:  OFF",
                                    variable=self.hv_colours, indicatoron=False, width=34,
                                    selectcolor="#b9e3a1", relief="raised", pady=3,
                                    command=self.toggle_hv)
        self.sw_hv.grid(row=r, column=0, columnspan=2, sticky="w", pady=(4, 0)); r += 1
        self.b_bg = tk.Button(right, text="Background: white", font=("Segoe UI", 8),
                              command=self.toggle_bg)
        self.b_bg.grid(row=r, column=0, sticky="w", pady=4); r += 1

        tk.Label(right, text="View", font=("Segoe UI", 10, "bold")).grid(row=r, column=0, sticky="w", pady=(8, 0)); r += 1
        vf = tk.Frame(right); vf.grid(row=r, column=0, columnspan=2, sticky="w"); r += 1
        tk.Button(vf, text="Isometric", command=lambda: self.set_view("ISO")).pack(side="left")
        tk.Button(vf, text="Fit", command=self.fit).pack(side="left", padx=4)

        tk.Label(right, text="Export", font=("Segoe UI", 10, "bold")).grid(row=r, column=0, sticky="w", pady=(10, 0)); r += 1
        ef = tk.Frame(right); ef.grid(row=r, column=0, columnspan=2, sticky="w"); r += 1
        tk.Button(ef, text="Export STL...", width=14, command=self.export_stl).pack(side="left")
        tk.Button(ef, text="Save image...", width=14, command=self.save_image).pack(side="left", padx=4)
        self.img_axes = tk.BooleanVar(value=True)
        tk.Checkbutton(right, text="Include orientation cube + axes in saved image",
                       variable=self.img_axes).grid(row=r, column=0, columnspan=2, sticky="w"); r += 1
        self.msg = tk.Label(right, font=("Segoe UI", 9), wraplength=330, justify="left")
        self.msg.grid(row=r, column=0, columnspan=2, sticky="w", pady=6); r += 1
        tk.Button(right, text="Close", width=12, command=win.destroy).grid(row=r, column=0, sticky="w")

        v = self.view
        v.bind("<ButtonPress-1>", self.on_press)
        v.bind("<B1-Motion>", self.on_rotate)
        v.bind("<ButtonRelease-1>", self.on_release)
        for b in ("2", "3"):
            v.bind(f"<ButtonPress-{b}>", self.on_press)
            v.bind(f"<B{b}-Motion>", self.on_pan)
            v.bind(f"<ButtonRelease-{b}>", self.on_release)
        v.bind("<MouseWheel>", self.on_wheel)
        v.bind("<Button-4>", self.on_wheel)
        v.bind("<Button-5>", self.on_wheel)
        self.update_hv_range()
        self.s_off.set_value(self.base_t - self.hv_min * self.s_scale.value)
        self.update_offset_range()
        self.fit(render=False)
        self.changed()

    # ----- model data ------------------------------------------------------------
    def params(self):
        return (self.s_scale.value, self.s_off.value, self.s_res.value, self.method.get(),
                bool(self.extrap.get()))

    def update_hv_range(self):
        """HV range of the surface itself (extrapolation can go beyond the
        measured range); the base and colours are based on it."""
        _, _, HV, _ = build_height_grid(self.results, 5, self.method.get(), self.extent,
                                        bool(self.extrap.get()))
        self.hv_min, self.hv_max = float(HV.min()), float(HV.max())

    def surface_changed(self):
        """Interpolation method or extent changed: keep the base thickness."""
        self.update_hv_range()
        self.s_off.set_value(self.base_t - self.hv_min * self.s_scale.value)
        self.update_offset_range()
        self.changed()

    def height(self, HV):
        """z (mm) = HV x scale + offset, never below the base (z = 0)."""
        sc, off = self.s_scale.value, self.s_off.value
        return np.maximum(HV * sc + off, 0.0)

    def update_offset_range(self):
        """The lowest allowed offset puts the softest point exactly on the
        base: -(minimum HV x scale). The slider covers that up to +20 mm."""
        lo = -self.hv_min * self.s_scale.value
        self.s_off.set_range(lo, 1e5, from_=round(lo, 1), to=round(lo, 1) + 20)
        if self.s_off.hint is not None:
            self.s_off.hint.config(text=f"Lowest allowed: {lo:.3g} mm (= -{self.hv_min:.1f} HV "
                                        f"x scale; softest point touches the base)")

    def scale_changed(self):
        """Keep the base thickness under the lowest point unchanged."""
        self.s_off.set_value(self.base_t - self.hv_min * self.s_scale.value)
        self.update_offset_range()
        self.changed()

    def offset_changed(self):
        self.base_t = self.hv_min * self.s_scale.value + self.s_off.value
        self.changed()

    def mesh(self, cells=None):
        """(tris, kinds, hv_per_tri) for display (cells = max cells on the
        long side) or at the full chosen resolution (cells=None)."""
        sc, off, res, meth, ext = self.params()
        key = (sc, off, res, meth, ext, cells)
        if key in self._mesh:
            return self._mesh[key]
        if cells is not None:
            w, d = self.footprint()
            res = min(res, cells / max(w, d, 1e-6))
        xs, ys, HV, _ = build_height_grid(self.results, res, meth, self.extent, ext)
        tris, kinds = heightfield_mesh(xs, ys, self.height(HV))
        hv_tri = np.where(kinds == 0, (tris[:, :, 2].mean(axis=1) - off) / sc, np.nan)
        if len(self._mesh) > 6:
            self._mesh.clear()
        self._mesh[key] = (tris, kinds, hv_tri, (xs, ys, HV))
        return self._mesh[key]

    def footprint(self):
        """Model width (X) and depth (Y) in mm."""
        if self.extrap.get() and self.extent is not None:
            x0, x1, y0, y1 = self.extent
            return x1 - x0, y1 - y0
        meas = [r for r in self.results if r["HV"] is not None]
        return (max(r["X_mm"] for r in meas) - min(r["X_mm"] for r in meas),
                max(r["Y_mm"] for r in meas) - min(r["Y_mm"] for r in meas))

    def changed(self):
        """A model parameter changed: update the dimension text and redraw."""
        sc, off, res, _, _ = self.params()
        lo, hi = self.height(np.array([self.hv_min, self.hv_max]))
        w, d = self.footprint()
        txt = (f"Model: {w:.2f} x {d:.2f} mm, height {lo:.2f} to {hi:.2f} mm\n"
               f"Relief (peak - valley): {hi - lo:.2f} mm"
               f"  ({self.hv_max - self.hv_min:.1f} HV x {sc:.4g} mm/HV)\n"
               f"Base under the softest point: {lo:.2f} mm (unchanged by the scale)")
        if lo < 0.5:
            txt += "\nWARNING: very thin at the lowest point; raise the base offset for printing."
        self.dims.config(text=txt, fg="firebrick" if lo < 0.5 else "gray20")
        self.redraw()

    # ----- rendering ----------------------------------------------------------------
    def _centre(self):
        tris = self.mesh(self.PREVIEW_CELLS)[0]
        lo, hi = tris.reshape(-1, 3).min(axis=0), tris.reshape(-1, 3).max(axis=0)
        return (lo + hi) / 2, lo, hi

    def fit(self, render=True):
        c, lo, hi = self._centre()
        R = self.R
        corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1])
                            for z in (lo[2], hi[2])]) - c
        cam = corners @ R.T
        ext = np.maximum(np.ptp(cam[:, 0]), 1e-6), np.maximum(np.ptp(cam[:, 1]), 1e-6)
        self.zoom = 0.8 * min(self.VIEW_W / ext[0], self.VIEW_H / ext[1])
        self.pan = np.array([0.0, 0.0])
        if render:
            self.redraw()

    def set_view(self, name):
        """Named views: the standard CAD views of the frame shown on the view
        cube (Z up on screen). ISO is the TOP / FRONT / LEFT corner."""
        self.R = _rot(*VIEWS[name]) @ VIEWER_FRAME.T
        self.redraw()

    def view_corner(self, d):
        """Look from a corner of the view cube (d in the cube's frame), with
        the cube's Z axis up on screen, like the ISO view."""
        d = np.asarray(d, float) / np.linalg.norm(d)
        e = -math.degrees(math.acos(float(np.clip(d[2], -1, 1))))
        se = math.sin(math.radians(e))
        a = 0.0 if abs(se) < 1e-9 else math.degrees(math.atan2(d[0] / se, d[1] / se))
        self.R = _rot(a, e) @ VIEWER_FRAME.T
        self.redraw()

    def render_image(self, cells, ss=1, W=None, H=None, cube=True):
        """Draw the model (RGB image). ss = supersampling factor."""
        W, H = W or self.VIEW_W, H or self.VIEW_H
        bg = (25, 25, 28) if self.bg_dark else (255, 255, 255)
        img = np.zeros((H * ss, W * ss, 3), np.uint8); img[:] = bg
        tris, kinds, hv_tri, _ = self.mesh(cells)
        c, _, _ = self._centre()
        R = self.R
        cam = (tris - c) @ R.T
        nrm = np.cross(cam[:, 1] - cam[:, 0], cam[:, 2] - cam[:, 0])
        vis = nrm[:, 2] > 1e-12                       # faces turned toward viewer
        cam, nrm, kinds_v, hv_v = cam[vis], nrm[vis], kinds[vis], hv_tri[vis]
        nrm /= np.linalg.norm(nrm, axis=1, keepdims=True)
        L = np.array([-0.35, 0.45, 0.82]); L /= np.linalg.norm(L)
        shade = 0.38 + 0.62 * np.clip(nrm @ L, 0, 1)
        # Whole model in the model colour; with the switch ON, the top
        # surface is painted with the hardness colours on top of it.
        base = np.tile(np.array(self.colour, np.float64), (len(cam), 1))
        if self.hv_colours.get():
            top = kinds_v == 0
            base[top] = hv_rgb_array(hv_v[top], self.hv_min, self.hv_max)
        col = np.clip(base * shade[:, None], 0, 255).astype(np.uint8)
        order = np.argsort(cam[:, :, 2].mean(axis=1))        # far to near
        f = self.zoom * ss
        sx = (W / 2 + self.pan[0]) * ss + cam[:, :, 0] * f
        sy = (H / 2 + self.pan[1]) * ss - cam[:, :, 1] * f
        P = np.round(np.dstack([sx, sy]) * 16).astype(np.int32)   # 4-bit sub-pixel
        for k in order:
            cv2.fillConvexPoly(img, P[k], tuple(int(x) for x in col[k]), cv2.LINE_8, 4)
        if ss > 1:
            img = cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)
        if cube:
            self.cube_targets = self.draw_view_cube(img, R @ VIEWER_FRAME, (W - 95, 95), 34)
        return img

    # Face name, outward normal, and the face's own "right" and "up"
    # directions when looked at straight on (so labels read correctly).
    CUBE_SPEC = [("TOP", (0, 0, 1), (1, 0, 0), (0, 1, 0)),
                 ("BOTTOM", (0, 0, -1), (1, 0, 0), (0, -1, 0)),
                 ("FRONT", (0, -1, 0), (1, 0, 0), (0, 0, 1)),
                 ("BACK", (0, 1, 0), (-1, 0, 0), (0, 0, 1)),
                 ("RIGHT", (1, 0, 0), (0, 1, 0), (0, 0, 1)),
                 ("LEFT", (-1, 0, 0), (0, -1, 0), (0, 0, 1))]

    def draw_view_cube(self, img, R, c, s):
        """
        Combined orientation cube and XYZ axes (like Onshape/SolidWorks).
        Face labels are printed onto the faces and turn with them. The axes
        start at the cube's left-front-bottom corner. Returns click targets:
        faces (polygons) and the visible corners (view along that diagonal).
        """
        c = np.array(c, float)
        P = lambda w: c + np.array([w[0], -w[1]]) * s          # camera -> screen
        dark = self.bg_dark
        targets = {"faces": [], "corners": []}

        # Axes: drawn behind the cube if their origin corner faces away.
        O = np.array([-1.0, -1.0, -1.0])
        axes = [("X", (1, 0, 0), (220, 50, 50)), ("Y", (0, 1, 0), (40, 160, 60)),
                ("Z", (0, 0, 1), (50, 90, 230))]

        def draw_axes():
            o = P(R @ (O * 1.18))
            for name, v, col in axes:
                tip = O * 1.18 + np.array(v, float) * 3.15
                e = P(R @ tip)
                cv2.arrowedLine(img, tuple(np.round(o).astype(int)), tuple(np.round(e).astype(int)),
                                col, max(2, int(s / 22)), cv2.LINE_AA, tipLength=0.12)
                lab = P(R @ (tip + np.array(v, float) * 0.35))
                fs = s / 70
                (tw, th), _ = cv2.getTextSize(name, cv2.FONT_HERSHEY_SIMPLEX, fs, 2)
                cv2.putText(img, name, (int(lab[0] - tw / 2), int(lab[1] + th / 2)),
                            cv2.FONT_HERSHEY_SIMPLEX, fs, col, max(1, int(s / 25)), cv2.LINE_AA)

        origin_in_front = (R @ O)[2] > 0
        if not origin_in_front:
            draw_axes()

        faces = []
        for name, n, rt, up in self.CUBE_SPEC:
            n, rt, up = (np.array(v, float) for v in (n, rt, up))
            nc = R @ n
            if nc[2] <= 1e-6:
                continue
            corners = [n - rt + up, n + rt + up, n + rt - up, n - rt - up]   # TL TR BR BL
            pts = np.array([P(R @ q) for q in corners], np.float32)
            faces.append((nc[2], name, pts))
        S = 120                                                    # label texture size
        for depth, name, pts in sorted(faces, key=lambda f: f[0]):
            g = int(165 + 75 * depth)
            face_col = (g - 10, g - 6, g) if not dark else (g - 60, g - 55, g - 45)
            tex = np.zeros((S, S, 3), np.uint8); tex[:] = face_col
            fs = 0.9 if len(name) <= 5 else 0.75
            (tw, th), _ = cv2.getTextSize(name, cv2.FONT_HERSHEY_SIMPLEX, fs, 2)
            cv2.putText(tex, name, ((S - tw) // 2, (S + th) // 2), cv2.FONT_HERSHEY_SIMPLEX,
                        fs, (35, 35, 45), 2, cv2.LINE_AA)
            src = np.float32([[0, 0], [S, 0], [S, S], [0, S]])
            x0, y0 = np.floor(pts.min(axis=0)).astype(int) - 1
            x1, y1 = np.ceil(pts.max(axis=0)).astype(int) + 2
            x0, y0 = max(x0, 0), max(y0, 0)
            x1, y1 = min(x1, img.shape[1]), min(y1, img.shape[0])
            if x1 - x0 < 2 or y1 - y0 < 2:
                continue
            M = cv2.getPerspectiveTransform(src, pts - np.float32([x0, y0]))
            warped = cv2.warpPerspective(tex, M, (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR)
            mask = np.zeros((y1 - y0, x1 - x0), np.uint8)
            cv2.fillConvexPoly(mask, np.round(pts - [x0, y0]).astype(np.int32), 255, cv2.LINE_AA)
            a = (mask.astype(np.float32) / 255)[..., None]
            roi = img[y0:y1, x0:x1].astype(np.float32)
            img[y0:y1, x0:x1] = np.round(roi * (1 - a) + warped * a).astype(np.uint8)
            cv2.polylines(img, [np.round(pts).astype(np.int32)], True, (75, 75, 90), 1, cv2.LINE_AA)
            targets["faces"].append((name, pts))

        # Corners of the visible faces: click one for the 3-face corner view
        # (front-right-top is the standard isometric view).
        for sx in (-1, 1):
            for sy in (-1, 1):
                for sz in (-1, 1):
                    d = np.array([sx, sy, sz], float)
                    dc = R @ d
                    if dc[2] <= 0.2:
                        continue
                    p = P(dc)
                    cv2.circle(img, tuple(np.round(p).astype(int)), max(3, int(s / 12)),
                               (95, 95, 110), -1, cv2.LINE_AA)
                    targets["corners"].append((d / np.linalg.norm(d), p))
        if origin_in_front:
            draw_axes()
        return targets

    def view_along(self, d):
        """Look along model direction d (viewer placed at +d), with the
        relief's height axis kept pointing up on screen (as in the ISO view)."""
        dz = float(np.clip(d[2], -1, 1))
        e = -math.degrees(math.acos(dz))
        se = math.sin(math.radians(e))
        a = 0.0 if abs(se) < 1e-9 else math.degrees(math.atan2(d[0] / se, d[1] / se))
        self.R = _rot(a, e)
        self.redraw()

    def redraw(self, quick=False):
        from PIL import Image, ImageTk
        if quick:
            img = self.render_image(self.PREVIEW_CELLS, ss=1)
            if self._job is not None:
                self.win.after_cancel(self._job)
            self._job = self.win.after(250, self.redraw)
        else:
            self._job = None
            img = self.render_image(self.VIEW_CELLS, ss=2)
        self.photo = ImageTk.PhotoImage(Image.fromarray(img), master=self.win)
        self.view.config(image=self.photo)

    # ----- mouse ----------------------------------------------------------------------
    def on_press(self, e):
        self._drag = (e.x, e.y, self.R.copy(), None, self.pan.copy(), False)

    def on_rotate(self, e):
        if not self._drag:
            return
        x, y, R0, _, _, _ = self._drag
        if abs(e.x - x) + abs(e.y - y) > 2:
            self._drag = self._drag[:5] + (True,)
            # Orbit: horizontal drag turns about the screen's vertical axis,
            # vertical drag about the screen's horizontal axis.
            ay = math.radians((e.x - x) * 0.4)
            ax = math.radians((e.y - y) * 0.4)
            Ry = np.array([[math.cos(ay), 0, math.sin(ay)], [0, 1, 0],
                           [-math.sin(ay), 0, math.cos(ay)]])
            Rx = np.array([[1, 0, 0], [0, math.cos(ax), -math.sin(ax)],
                           [0, math.sin(ax), math.cos(ax)]])
            self.R = Rx @ Ry @ R0
            self.redraw(quick=True)

    def on_pan(self, e):
        if not self._drag:
            return
        x, y, _, _, p, _ = self._drag
        self.pan = p + np.array([e.x - x, e.y - y], float)
        self._drag = self._drag[:5] + (True,)
        self.redraw(quick=True)

    def on_release(self, e):
        if self._drag and not self._drag[5]:            # a click, not a drag
            t = getattr(self, "cube_targets", {"faces": [], "corners": []})
            for d, p in t["corners"]:                    # corners take priority
                if math.hypot(e.x - p[0], e.y - p[1]) <= 9:
                    self.view_corner(d)
                    self._drag = None
                    return
            for name, poly in reversed(t["faces"]):
                if cv2.pointPolygonTest(poly, (float(e.x), float(e.y)), False) >= 0:
                    self.set_view(name)
                    break
        self._drag = None

    def on_wheel(self, e):
        up = (getattr(e, "delta", 0) > 0) or getattr(e, "num", 0) == 4
        f = 1.15 if up else 1 / 1.15
        m = np.array([e.x - self.VIEW_W / 2, e.y - self.VIEW_H / 2], float)
        self.pan = m - (m - self.pan) * f                 # zoom about the cursor
        self.zoom *= f
        self.redraw(quick=True)

    # ----- appearance -------------------------------------------------------------------
    def set_colour(self, rgb):
        self.colour = tuple(int(v) for v in rgb)
        for e, v in zip(self.rgb_ent, self.colour):
            e.delete(0, "end"); e.insert(0, str(v))
        self.swatch.config(bg="#%02x%02x%02x" % self.colour)
        self.redraw()

    def toggle_hv(self):
        on = self.hv_colours.get()
        self.sw_hv.config(text="Hardness colours on top surface:  " + ("ON" if on else "OFF"))
        self.redraw()

    def pick_colour(self):
        from tkinter import colorchooser
        rgb, _ = colorchooser.askcolor(color="#%02x%02x%02x" % self.colour, parent=self.win,
                                       title="Model colour")
        if rgb:
            self.set_colour(rgb)

    def rgb_typed(self):
        try:
            rgb = [int(float(e.get())) for e in self.rgb_ent]
            if any(not 0 <= v <= 255 for v in rgb):
                raise ValueError
        except ValueError:
            self.msg.config(text="R, G and B must be whole numbers from 0 to 255.", fg="firebrick")
            for e, v in zip(self.rgb_ent, self.colour):
                e.delete(0, "end"); e.insert(0, str(v))
            return
        if tuple(rgb) != self.colour:
            self.set_colour(rgb)

    def toggle_bg(self):
        self.bg_dark = not self.bg_dark
        self.b_bg.config(text="Background: black" if self.bg_dark else "Background: white")
        self.redraw()

    # ----- export -------------------------------------------------------------------------
    def export_stl(self):
        from tkinter import filedialog, messagebox
        tris, kinds, _, (xs, ys, _) = self.mesh(None)
        n = len(tris)
        if n > 4_000_000 and not messagebox.askyesno(
                "Large file", f"The model has {n:,} triangles ({n * 50 / 1e6:.0f} MB). "
                f"Lower the surface resolution, or continue?", parent=self.win):
            return
        lo = self.height(np.array([self.hv_min]))[0]
        if lo <= 0 and not messagebox.askyesno(
                "Zero thickness", "The lowest point has zero thickness above the base, so the "
                "model is not printable there. Export anyway?", parent=self.win):
            return
        p = filedialog.asksaveasfilename(
            parent=self.win, title="Export 3D model as STL",
            initialdir=os.path.dirname(self.paths["csv"]),
            initialfile=f"{self.name}_HV_relief.stl", defaultextension=".stl",
            filetypes=[("STL file", "*.stl")])
        if not p:
            return
        write_binary_stl(p, tris, self.name)
        sc, off, res, meth, ext = self.params()
        self.msg.config(fg="darkgreen", text=(
            f"Exported {n:,} triangles ({len(xs)} x {len(ys)} surface points) to:\n{p}\n"
            f"Units mm; z = HV x {sc:.4g} mm/HV + {off:.4g} mm; {meth} interpolation.\n"
            f"File orientation: Z = height (peaks point up), base on Z = 0, X/Y = sample "
            f"X/Y, ready for CAD and slicers without re-orienting."))

    def save_image(self):
        from tkinter import filedialog
        p = filedialog.asksaveasfilename(
            parent=self.win, title="Save 3D view as image",
            initialdir=os.path.dirname(self.paths["csv"]),
            initialfile=f"{self.name}_HV_3D.png", defaultextension=".png",
            filetypes=[("PNG image", "*.png")])
        if not p:
            return
        k = 3                                    # 3x the on-screen size
        z, pan = self.zoom, self.pan.copy()
        self.zoom, self.pan = z * k, pan * k
        try:
            img = self.render_image(None, ss=2, W=self.VIEW_W * k, H=self.VIEW_H * k,
                                    cube=False)
        finally:
            self.zoom, self.pan = z, pan
        if self.img_axes.get():
            self.draw_view_cube(img, self.R @ VIEWER_FRAME,
                                ((self.VIEW_W - 95) * k, 95 * k), 34 * k)
        cv2.imencode(".png", cv2.cvtColor(img, cv2.COLOR_RGB2BGR))[1].tofile(p)
        self.msg.config(fg="darkgreen", text=f"Saved image ({img.shape[1]} x {img.shape[0]} px):\n{p}")


class IndividualEditWindow:
    """
    Check and correct the tips of individual indents.

    Left: the whole sample with every indent numbered (as in the QA image);
    click one to select it. Right: the selected indent at full resolution;
    drag any red tip to where the dark diamond really ends. d1, d2 and HV
    update live. Mouse wheel zooms the detail view, right-drag pans it.
    Save writes the corrected CSV, log and QA image.
    """
    OV_W, OV_H = 620, 330
    DET = 560

    def __init__(self, parent, entries, on_saved):
        """entries: list of (file name, piece) for analysed images."""
        import tkinter as tk
        self.tk, self.entries, self.on_saved = tk, entries, on_saved
        self.work = {}                  # id(cand) -> edited tips (not yet saved)
        self.confirmed = set()          # id(cand) confirmed as correct (not yet saved)
        self.resets = set()             # id(cand) of indents reset to automatic
        self.undo = []
        win, _ = _open_window(parent, "Individual Edit: correct indent tips")
        self.win = win
        top = tk.Frame(win); top.grid(row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 2))
        tk.Label(top, text="Image:", font=("Segoe UI", 10, "bold")).pack(side="left")
        self.file_var = tk.StringVar(value=entries[0][0])
        if len(entries) > 1:
            tk.OptionMenu(top, self.file_var, *[n for n, _ in entries],
                          command=lambda _v: self.load_piece()).pack(side="left", padx=6)
        else:
            tk.Label(top, text=entries[0][0]).pack(side="left", padx=6)
        tk.Label(top, fg="gray30", font=("Segoe UI", 9), text=(
            "   Click an indent on the left to select it. Drag a red tip on the right to move it. "
            "Wheel = zoom, right-drag = pan.")).pack(side="left")

        self.ov = tk.Label(win, cursor="hand2", bd=1, relief="sunken")
        self.ov.grid(row=1, column=0, padx=(10, 5), pady=5, sticky="n")
        self.ov.bind("<Button-1>", self.ov_click)
        right = tk.Frame(win); right.grid(row=1, column=1, padx=(5, 10), pady=5, sticky="n")
        self.det = tk.Label(right, cursor="crosshair", bd=1, relief="sunken")
        self.det.pack()
        self.det.bind("<ButtonPress-1>", self.press)
        self.det.bind("<B1-Motion>", self.drag)
        self.det.bind("<ButtonRelease-1>", self.release)
        self.det.bind("<ButtonPress-3>", self.pan_start)
        self.det.bind("<B3-Motion>", self.pan_move)
        self.det.bind("<MouseWheel>", self.wheel)
        self.det.bind("<Button-4>", self.wheel)
        self.det.bind("<Button-5>", self.wheel)
        self.readout = tk.Label(right, font=("Consolas", 10), justify="left")
        self.readout.pack(anchor="w", pady=4)

        legend = tk.Label(win, fg="gray25", font=("Segoe UI", 9), justify="left", text=(
            "Overview colours: green = automatic, orange = flagged (*), blue = edited by you, "
            "yellow ring = selected. Edited values are marked † in Raw Data."))
        legend.grid(row=2, column=0, sticky="w", padx=10)
        nav = tk.Frame(win); nav.grid(row=3, column=0, columnspan=2, pady=6)
        tk.Button(nav, text="✓ Correct, next  (Enter)", bg="#d7f0d7",
                  command=self.confirm_next).pack(side="left", padx=(0, 10))
        win.bind("<Return>", lambda e: self.confirm_next())
        for t, cmd in (("◀ Previous", lambda: self.step(-1)), ("Next ▶", lambda: self.step(1)),
                       ("Next to review ▶", self.next_to_review),
                       ("Next flagged ▶", self.next_flagged), ("Undo", self.do_undo),
                       ("Reset this indent to automatic", self.reset_one),
                       ("Fit view", self.fit)):
            tk.Button(nav, text=t, command=cmd).pack(side="left", padx=4)
        fin = tk.Frame(win); fin.grid(row=4, column=0, columnspan=2, pady=(2, 10))
        tk.Button(fin, text="Save edits + Close", width=20, height=2,
                  command=self.save).pack(side="left", padx=6)
        tk.Button(fin, text="Cancel (discard edits)", width=20, height=2,
                  command=win.destroy).pack(side="left", padx=6)
        self.msg = tk.Label(win, font=("Segoe UI", 9))
        self.msg.grid(row=5, column=0, columnspan=2)
        self.dragging = None
        self.load_piece()

    # ----- data helpers -----------------------------------------------------------
    def piece(self):
        return dict(self.entries)[self.file_var.get()]

    def tips_of(self, c):
        return self.work.get(id(c), c["tips"])

    def numbers(self, c, tips=None):
        """d1, d2 (µm), HV for a set of tips (without changing the indent)."""
        p = self.piece()
        ppm, load = p["cal"]["px_per_mm"], p["inputs"]["load"]
        (a1, a2), (b1, b2) = tips if tips is not None else self.tips_of(c)
        d1 = np.linalg.norm(np.subtract(a2, a1)); d2 = np.linalg.norm(np.subtract(b2, b1))
        d_mm = (d1 + d2) / 2 / ppm
        return d1 / ppm * 1000, d2 / ppm * 1000, 1.8544 * load / d_mm ** 2

    def status_of(self, c):
        if id(c) in self.resets:
            return "flagged" if (c["auto"]["half_flags"] or c["auto"].get("corner_flags") or
                                 c["auto"].get("assist_flags") or
                                 c["auto"]["asym_pct"] > ASYMMETRY_WARN_PCT) else "auto"
        if id(c) in self.work or c.get("edited"):
            return "edited"
        if id(c) in self.confirmed or c.get("review") == "confirmed":
            return "confirmed"
        if (c.get("half_flags") or c.get("corner_flags") or c.get("assist_flags")
                or c["asym_pct"] > ASYMMETRY_WARN_PCT):
            return "flagged"
        return "auto"

    def reviewed(self, c):
        return self.status_of(c) in ("edited", "confirmed")

    def confirm_next(self):
        """Your verdict: the tips of this indent are correct. Recorded as a
        label for the corner assistant; jumps to the next indent to review."""
        c = self.cands[self.sel]
        if id(c) not in self.work:
            self.confirmed.add(id(c))
        self.next_to_review()

    def next_to_review(self):
        """Next unreviewed indent: flagged ones first, then the rest."""
        order = [(self.sel + s) % len(self.cands) for s in range(1, len(self.cands) + 1)]
        for want in ("flagged", "auto"):
            for k in order:
                if self.status_of(self.cands[k]) == want:
                    self.sel = k
                    self.fit()
                    return
        self.msg.config(text="Every indent in this image is reviewed. Save to add them to the "
                             "assistant's dataset.", fg="darkgreen")
        self.redraw()

    # ----- piece / selection ----------------------------------------------------------
    def load_piece(self):
        p = self.piece()
        self.cands = sorted([c for c in p["measured"] if "patch" in c],
                            key=lambda c: int(c.get("label", 0)))
        if not self.cands:
            self.msg.config(text="No editable indents in this image (re-run the analysis "
                                 "with this version of the tool).", fg="firebrick")
            return
        preview, scale = p["map"][0], p["map"][1]
        h, w = preview.shape[:2]
        self.ovs = min(self.OV_W / w, self.OV_H / h)
        self.ov_base = cv2.cvtColor(cv2.resize(preview, (int(w * self.ovs), int(h * self.ovs)),
                                               interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
        self.ov_scale = scale * self.ovs
        self.sel = 0
        self.fit()

    def ov_click(self, e):
        pts = np.array([np.array(c["centre_px"]) * self.ov_scale for c in self.cands])
        d = np.hypot(pts[:, 0] - e.x, pts[:, 1] - e.y)
        k = int(np.argmin(d))
        if d[k] < 25:
            self.sel = k
            self.fit()

    def step(self, d):
        self.sel = (self.sel + d) % len(self.cands)
        self.fit()

    def next_flagged(self):
        for s in range(1, len(self.cands) + 1):
            k = (self.sel + s) % len(self.cands)
            if self.status_of(self.cands[k]) == "flagged":
                self.sel = k
                self.fit()
                return
        self.msg.config(text="No more flagged indents that are not yet edited.", fg="darkgreen")

    # ----- drawing ----------------------------------------------------------------------
    def fit(self):
        c = self.cands[self.sel]
        ph, pw = c["patch"].shape[:2]
        self.z = self.DET / max(ph, pw)
        self.view = np.array([0.0, 0.0])          # patch coords at the screen's top-left
        self.redraw()

    def to_screen(self, c, p):
        return (np.asarray(p, float) - c["patch_xy"] - self.view) * self.z

    def to_full(self, c, sx, sy):
        return np.array([sx, sy], float) / self.z + self.view + c["patch_xy"]

    def redraw(self):
        from PIL import Image, ImageTk
        # Overview
        ov = self.ov_base.copy()
        cols = {"auto": (150, 150, 150), "flagged": (240, 140, 0), "edited": (40, 110, 230),
                "confirmed": (40, 170, 60)}
        for k, c in enumerate(self.cands):
            p = tuple(int(v) for v in np.array(c["centre_px"]) * self.ov_scale)
            cv2.circle(ov, p, 5, cols[self.status_of(c)], -1, cv2.LINE_AA)
            cv2.putText(ov, str(c.get("label", k + 1)), (p[0] + 6, p[1] - 4),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.35, (20, 20, 20), 1, cv2.LINE_AA)
            if k == self.sel:
                cv2.circle(ov, p, 11, (255, 220, 0), 2, cv2.LINE_AA)
        self.ov_photo = ImageTk.PhotoImage(Image.fromarray(ov), master=self.win)
        self.ov.config(image=self.ov_photo)
        # Detail
        c = self.cands[self.sel]
        M = np.float32([[self.z, 0, -self.view[0] * self.z], [0, self.z, -self.view[1] * self.z]])
        img = cv2.warpAffine(c["patch"], M, (self.DET, self.DET),
                             flags=cv2.INTER_CUBIC if self.z > 1 else cv2.INTER_AREA,
                             borderValue=(60, 60, 60))
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        tips = self.tips_of(c)
        if self.status_of(c) == "edited" or id(c) in self.work:      # show automatic tips faintly
            for a, b in c["auto"]["tips"]:
                pa, pb = self.to_screen(c, a), self.to_screen(c, b)
                cv2.line(img, tuple(np.round(pa).astype(int)), tuple(np.round(pb).astype(int)),
                         (170, 170, 170), 1, cv2.LINE_AA)
        # Diamond outline through the four tips (+u, +v, -u, -v): with the
        # side-fitting method these are the fitted sides; check that they lie
        # on the real edges of the indent.
        (um, up), (vm, vp) = tips
        quad = np.array([self.to_screen(c, q) for q in (up, vp, um, vm)])
        cv2.polylines(img, [np.round(quad).astype(np.int32)], True, (0, 230, 120), 1, cv2.LINE_AA)
        for (a, b), col in zip(tips, ((255, 140, 0), (30, 120, 255))):
            pa, pb = self.to_screen(c, a), self.to_screen(c, b)
            cv2.line(img, tuple(np.round(pa).astype(int)), tuple(np.round(pb).astype(int)),
                     col, 2, cv2.LINE_AA)
        for a, b in tips:
            for t in (a, b):
                q = tuple(np.round(self.to_screen(c, t)).astype(int))
                cv2.circle(img, q, 7, (255, 255, 255), -1, cv2.LINE_AA)
                cv2.circle(img, q, 5, (230, 0, 0), -1, cv2.LINE_AA)
        # scale bar: 50 µm
        p = self.piece(); ppm = p["cal"]["px_per_mm"]
        L = 0.05 * ppm * self.z
        cv2.line(img, (12, self.DET - 14), (12 + int(L), self.DET - 14), (255, 255, 0), 3)
        cv2.putText(img, "50 um", (12, self.DET - 22), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                    (255, 255, 0), 1, cv2.LINE_AA)
        self.det_photo = ImageTk.PhotoImage(Image.fromarray(img), master=self.win)
        self.det.config(image=self.det_photo)
        d1, d2, hv = self.numbers(c)
        a = c["auto"]
        lines = [f"Indent #{c.get('label', '?')}   Row {c.get('row', '?')}, Col {c.get('col', '?')}"
                 f"   ({self.status_of(c)})",
                 f"Now:        d1 = {d1:6.1f} µm   d2 = {d2:6.1f} µm   HV = {hv:5.1f}   "
                 f"asym = {abs(d1 - d2) / ((d1 + d2) / 2) * 100:4.1f} %",
                 f"Automatic:  d1 = {a['d1_um']:6.1f} µm   d2 = {a['d2_um']:6.1f} µm   "
                 f"HV = {a['HV']:5.1f}"]
        self.readout.config(text="\n".join(lines))
        n_ed = sum(self.status_of(x) == "edited" for x in self.cands)
        n_ok = sum(self.status_of(x) == "confirmed" for x in self.cands)
        n_todo = len(self.cands) - n_ed - n_ok
        self.msg.config(text=f"This image: {n_ed} corrected, {n_ok} confirmed correct, {n_todo} not "
                             f"reviewed yet. Unsaved work is kept while you switch indents or "
                             f"images.", fg="gray25")

    # ----- mouse ----------------------------------------------------------------------------
    def press(self, e):
        c = self.cands[self.sel]
        tips = self.tips_of(c)
        best, bd = None, 14.0
        for i, pair in enumerate(tips):
            for j, t in enumerate(pair):
                s = self.to_screen(c, t)
                d = math.hypot(s[0] - e.x, s[1] - e.y)
                if d < bd:
                    best, bd = (i, j), d
        if best is not None:
            self.undo.append((id(c), [(np.array(a), np.array(b)) for a, b in tips]))
            self.resets.discard(id(c))
            self.work[id(c)] = [(np.array(a, float), np.array(b, float)) for a, b in tips]
            self.dragging = best

    def drag(self, e):
        if self.dragging is None:
            return
        c = self.cands[self.sel]
        i, j = self.dragging
        ph, pw = c["patch"].shape[:2]
        sx = min(max(e.x, 0), self.DET - 1); sy = min(max(e.y, 0), self.DET - 1)
        p = self.to_full(c, sx, sy)
        lo = c["patch_xy"]; hi = c["patch_xy"] + [pw - 1, ph - 1]
        p = np.minimum(np.maximum(p, lo), hi)
        pair = list(self.work[id(c)][i]); pair[j] = p
        self.work[id(c)][i] = tuple(pair)
        self.redraw()

    def release(self, e):
        self.dragging = None

    def pan_start(self, e):
        self._pan = (e.x, e.y, self.view.copy())

    def pan_move(self, e):
        x, y, v = self._pan
        self.view = v - np.array([e.x - x, e.y - y]) / self.z
        self.redraw()

    def wheel(self, e):
        up = (getattr(e, "delta", 0) > 0) or getattr(e, "num", 0) == 4
        f = 1.25 if up else 1 / 1.25
        c = self.cands[self.sel]
        before = np.array([e.x, e.y]) / self.z + self.view
        self.z = min(max(self.z * f, 0.5), 40.0)
        self.view = before - np.array([e.x, e.y]) / self.z
        self.redraw()

    # ----- edits ------------------------------------------------------------------------------
    def do_undo(self):
        if not self.undo:
            return
        cid, tips = self.undo.pop()
        self.work[cid] = tips
        for k, c in enumerate(self.cands):
            if id(c) == cid:
                self.sel = k
        self.redraw()

    def reset_one(self):
        c = self.cands[self.sel]
        self.undo.append((id(c), [(np.array(a), np.array(b)) for a, b in self.tips_of(c)]))
        self.work[id(c)] = [(a.copy(), b.copy()) for a, b in c["auto"]["tips"]]
        self.resets.add(id(c))
        self.redraw()

    def save(self):
        from tkinter import messagebox
        changed, touched = {}, set()
        for name, p in self.entries:
            for c in p["measured"]:
                if id(c) in self.work:
                    changed.setdefault(name, []).append(c)
                    touched.add(name)
                if id(c) in self.confirmed:
                    touched.add(name)
        if not touched:
            self.win.destroy()
            return
        self.win.config(cursor="watch"); self.win.update()
        n_lab = 0
        try:
            for name, p in self.entries:
                if name in changed:
                    save_piece_edits(p, changed[name], self.work, self.resets)
                for c in p["measured"]:
                    if id(c) in self.work:
                        c["review"] = "auto" if id(c) in self.resets else "edited"
                    elif id(c) in self.confirmed:
                        c["review"] = "confirmed"
                if name in touched:
                    n_lab += export_review_labels(p)
        except Exception as e:
            messagebox.showerror("Saving edits", str(e), parent=self.win)
            return
        finally:
            self.win.config(cursor="")
        self.win.destroy()
        self.on_saved(sorted(touched), n_lab)


class AssistantWindow:
    """Dataset overview, training, and the on/off switch for the assistant."""

    def __init__(self, parent):
        import tkinter as tk
        from tkinter import scrolledtext
        self.tk = tk
        win, _ = _open_window(parent, "Corner Assistant (trained on your corrections)")
        self.win = win
        self.cfg = assistant_config()
        tk.Label(win, justify="left", font=("Segoe UI", 9), fg="gray25", wraplength=760, text=(
            "The assistant learns where YOU place tips. Review indents in Individual Edit: drag "
            "wrong tips, press 'Correct, next' on right ones, then Save. Each reviewed indent is "
            "added to the dataset below. Train here; the assistant is only switched on if it beats "
            "your current method on images it was not trained on.")).pack(padx=12, pady=(10, 4),
                                                                          anchor="w")
        f = tk.Frame(win); f.pack(fill="x", padx=12)
        tk.Label(f, text="Dataset folder:").pack(side="left")
        self.l_dir = tk.Label(f, text=self.cfg["dataset_dir"], fg="navy")
        self.l_dir.pack(side="left", padx=6)
        tk.Button(f, text="Change...", command=self.change_dir).pack(side="left")
        tk.Button(f, text="Open", command=self.open_dir).pack(side="left", padx=4)
        self.l_data = tk.Label(win, justify="left", font=("Segoe UI", 10))
        self.l_data.pack(anchor="w", padx=12, pady=6)
        self.l_model = tk.Label(win, justify="left", font=("Segoe UI", 10))
        self.l_model.pack(anchor="w", padx=12)
        self.enabled = tk.BooleanVar(value=bool(self.cfg.get("enabled")))
        self.cb = tk.Checkbutton(win, text="Use the assistant when analysing images",
                                 variable=self.enabled, command=self.toggle)
        self.cb.pack(anchor="w", padx=12, pady=4)
        self.txt = scrolledtext.ScrolledText(win, width=100, height=16, font=("Consolas", 9))
        self.txt.pack(padx=12, pady=6)
        b = tk.Frame(win); b.pack(pady=(0, 10))
        tk.Button(b, text="Train assistant", width=18, height=2, command=self.train).pack(
            side="left", padx=6)
        tk.Button(b, text="Close", width=12, height=2, command=win.destroy).pack(side="left")
        self.refresh()

    def refresh(self):
        recs = load_assistant_dataset(self.cfg["dataset_dir"])
        imgs = len({r["image_id"] for r in recs})
        ed = sum(r["review"] == "edited" for r in recs)
        self.l_data.config(text=(f"Labelled: {len(recs)} indents ({4 * len(recs)} corners) from "
                                 f"{imgs} image(s); {ed} corrected by you, {len(recs) - ed} confirmed "
                                 f"as correct." + ("" if len(recs) >= ASSIST_MIN_INDENTS else
                                 f"  Training needs at least {ASSIST_MIN_INDENTS} indents.")))
        m = load_assistant_model()
        if m is None:
            self.l_model.config(text="Trained model: none yet.")
            self.cb.config(state="disabled"); self.enabled.set(False)
        else:
            usable = m.get("chosen") != "none"
            self.l_model.config(text=(f"Trained model: version {m['version']} ({m.get('chosen')}), "
                                      f"{m['n_indents']} indents from {m['n_images']} image(s)."
                                      + ("" if usable else "  Did not beat the current method.")))
            self.cb.config(state="normal" if usable else "disabled")
            if not usable:
                self.enabled.set(False)
        self.cfg["enabled"] = bool(self.enabled.get())
        save_assistant_config(self.cfg)

    def change_dir(self):
        from tkinter import filedialog
        d = filedialog.askdirectory(parent=self.win, title="Dataset folder",
                                    initialdir=self.cfg["dataset_dir"])
        if d:
            self.cfg["dataset_dir"] = d
            self.l_dir.config(text=d)
            self.refresh()

    def open_dir(self):
        os.makedirs(self.cfg["dataset_dir"], exist_ok=True)
        ResultsWindow.open_file(self.cfg["dataset_dir"])

    def toggle(self):
        self.cfg["enabled"] = bool(self.enabled.get())
        save_assistant_config(self.cfg)

    def train(self):
        from tkinter import messagebox
        recs = load_assistant_dataset(self.cfg["dataset_dir"])
        if len(recs) < ASSIST_MIN_INDENTS:
            messagebox.showinfo("Not enough labels", f"{len(recs)} labelled indents so far; "
                                f"at least {ASSIST_MIN_INDENTS} are needed. Review more indents "
                                f"in Individual Edit.", parent=self.win)
            return
        self.win.config(cursor="watch"); self.win.update()
        try:
            model, report = train_assistant(recs)
            save_assistant_model(model)
        finally:
            self.win.config(cursor="")
        self.txt.delete("1.0", "end"); self.txt.insert("end", report)
        with open(os.path.join(assistant_home(), f"training_report_{model['version']}.txt"), "w",
                  encoding="utf-8") as f:
            f.write(report + "\n")
        if model["chosen"] != "none" and messagebox.askyesno(
                "Use the assistant?", "The trained assistant beat your current method on unseen "
                "images. Switch it on for future analyses?\n\n(Re-run images to apply it.)",
                parent=self.win):
            self.enabled.set(True)
        self.refresh()


class StitchWindow:
    """
    Arrange analysed images of one continuous sample into a rows x columns
    layout by drag and drop, rotate pieces in 90-degree steps, and stitch.

      Drag an image from the left panel into a slot.
      Drag a placed image to another slot to move it (swaps if occupied),
      or drag it outside the layout to remove it.
      Slot buttons:  rotate counter-clockwise / clockwise / remove.
    """
    AREA_W, AREA_H = 780, 380            # layout slots area (pixels)
    PREV_W, PREV_H = 780, 170            # to-scale preview
    THUMB_W = 220

    def __init__(self, parent, pieces, state, on_done):
        import tkinter as tk
        self.tk, self.pieces, self.on_done = tk, pieces, on_done
        st = state or {}
        self.R = int(st.get("R", 1))
        self.C = int(st.get("C", max(2, len(pieces))))
        self.layout = {k: v for k, v in st.get("layout", {}).items() if v[0] < len(pieces)}
        self.drag, self.ghost = None, None
        self.small = [self._small_crop(p) for p in pieces]

        win, _ = _open_window(parent, "Stitch images: one continuous sample")
        self.win = win
        left = tk.Frame(win); left.grid(row=0, column=0, sticky="ns", padx=(10, 4), pady=8)
        tk.Label(left, text="Images (drag into the layout)",
                 font=("Segoe UI", 10, "bold")).pack(anchor="w")
        lf = tk.Frame(left); lf.pack(fill="y", expand=True)
        self.lc = tk.Canvas(lf, width=self.THUMB_W + 8, height=self.AREA_H + self.PREV_H + 40,
                            highlightthickness=0)
        sb = tk.Scrollbar(lf, orient="vertical", command=self.lc.yview)
        self.lc.configure(yscrollcommand=sb.set)
        self.lc.pack(side="left", fill="y"); sb.pack(side="left", fill="y")
        self.lframe = tk.Frame(self.lc)
        self.lc.create_window((0, 0), window=self.lframe, anchor="nw")
        self.lframe.bind("<Configure>",
                         lambda e: self.lc.configure(scrollregion=self.lc.bbox("all")))
        self.lc.bind("<MouseWheel>", lambda e: self.lc.yview_scroll(-int(e.delta / 120), "units"))
        self.thumb_lbl, self.thumb_img = [], [None] * len(pieces)
        for idx, p in enumerate(pieces):
            lab = tk.Label(self.lframe, bd=2, relief="groove", cursor="hand2")
            lab.pack(pady=4)
            lab.bind("<ButtonPress-1>", lambda e, i=idx: self.start_drag(("list", i), e))
            lab.bind("<B1-Motion>", self.move_drag)
            lab.bind("<ButtonRelease-1>", self.end_drag)
            lab.bind("<MouseWheel>", lambda e: self.lc.yview_scroll(-int(e.delta / 120), "units"))
            self.thumb_lbl.append(lab)

        mid = tk.Frame(win); mid.grid(row=0, column=1, padx=(4, 10), pady=8, sticky="n")
        tk.Label(mid, justify="left", font=("Segoe UI", 9), fg="gray25", text=(
            "Layout: the top row of slots is the top of the sample. Drag images into slots; "
            "drag a placed image to move or swap it,\nor outside the layout to remove it. "
            "Slot buttons: rotate 90 deg counter-clockwise / clockwise, remove.")).pack(anchor="w")
        self.cv = tk.Canvas(mid, width=self.AREA_W, height=self.AREA_H, bg="#f2f2f2",
                            highlightthickness=1, highlightbackground="#999")
        self.cv.pack(pady=4)
        self.cv.bind("<B1-Motion>", self.move_drag)
        self.cv.bind("<ButtonRelease-1>", self.end_drag)
        tk.Label(mid, text="To-scale preview of the stitched sample (pieces butted edge to edge)",
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(6, 0))
        self.pv = tk.Label(mid, bg="#e6e6e6", width=self.PREV_W, height=self.PREV_H)
        self.pv.pack()

        bot = tk.Frame(win); bot.grid(row=1, column=0, columnspan=2, pady=4)
        tk.Label(bot, text="Layout rows:").pack(side="left")
        self.e_r = tk.Entry(bot, width=4); self.e_r.insert(0, str(self.R)); self.e_r.pack(side="left")
        tk.Label(bot, text="  columns:").pack(side="left")
        self.e_c = tk.Entry(bot, width=4); self.e_c.insert(0, str(self.C)); self.e_c.pack(side="left")
        tk.Button(bot, text="Set layout", command=self.set_layout).pack(side="left", padx=6)
        tk.Label(bot, text="    Gap between pieces (mm):").pack(side="left")
        self.e_gap = tk.Entry(bot, width=6); self.e_gap.insert(0, f"{st.get('gap', 0.0):g}")
        self.e_gap.pack(side="left")
        self.e_gap.bind("<Return>", lambda e: self.redraw())
        self.e_gap.bind("<FocusOut>", lambda e: self.redraw())
        tk.Label(bot, text="(e.g. saw-cut loss; 0 = touching)", fg="gray40").pack(side="left", padx=4)
        tk.Button(bot, text="Auto-fill in list order", command=self.auto_fill).pack(side="left", padx=8)
        tk.Button(bot, text="Clear layout", command=self.clear_all).pack(side="left")
        self.status = tk.Label(win, font=("Segoe UI", 9), justify="left")
        self.status.grid(row=2, column=0, columnspan=2, sticky="w", padx=12)
        fb = tk.Frame(win); fb.grid(row=3, column=0, columnspan=2, pady=8)
        self.b_ok = tk.Button(fb, text="Stitch Images + Close", width=24, height=2,
                              command=self.finish)
        self.b_ok.pack(side="left", padx=6)
        tk.Button(fb, text="Cancel", width=12, height=2, command=win.destroy).pack(side="left")
        self.redraw()

    # ----- helpers -----------------------------------------------------------------
    @staticmethod
    def _small_crop(p, max_side=500):
        """Downsized straightened crop with the area outside the sample made
        light grey (no black background)."""
        crop, mask = p["crop"], p["mask"]
        f = min(1.0, max_side / max(crop.shape[:2]))
        c = cv2.resize(crop, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        m = cv2.resize(mask, (c.shape[1], c.shape[0]), interpolation=cv2.INTER_AREA) > 127
        c = c.copy(); c[~m] = (235, 235, 235)
        return cv2.cvtColor(c, cv2.COLOR_BGR2RGB)

    def _photo(self, rgb):
        from PIL import Image, ImageTk
        return ImageTk.PhotoImage(Image.fromarray(rgb), master=self.win)

    def slot_of(self, idx):
        for s, (i, k) in self.layout.items():
            if i == idx:
                return s
        return None

    def gap(self):
        try:
            g = float(self.e_gap.get().replace(",", "."))
            return g if g >= 0 else 0.0
        except ValueError:
            return 0.0

    # ----- drawing -----------------------------------------------------------------
    def thumb(self, idx):
        """Side-panel thumbnail with the file name written on it."""
        rgb = self.small[idx]
        f = self.THUMB_W / rgb.shape[1]
        t = cv2.resize(rgb, (self.THUMB_W, max(30, int(rgb.shape[0] * f))),
                       interpolation=cv2.INTER_AREA)
        t = np.ascontiguousarray(t)
        name = self.pieces[idx]["name"]
        cv2.rectangle(t, (0, 0), (t.shape[1], 20), (30, 30, 30), -1)
        cv2.putText(t, name[:30], (4, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (255, 255, 255), 1,
                    cv2.LINE_AA)
        s = self.slot_of(idx)
        p = self.pieces[idx]
        info = f"{p['inputs']['rows']}x{p['inputs']['cols']}  HV{p['inputs']['load']:g}"
        if s is not None:
            info = f"placed R{s[0] + 1}C{s[1] + 1}   " + info
            t = (t * 0.55 + np.array([120, 200, 120]) * 0.45).astype(np.uint8)
        h = t.shape[0]
        cv2.rectangle(t, (0, h - 18), (t.shape[1], h), (30, 30, 30), -1)
        cv2.putText(t, info, (4, h - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (230, 230, 230), 1,
                    cv2.LINE_AA)
        return t

    def redraw(self):
        tk = self.tk
        for idx, lab in enumerate(self.thumb_lbl):
            self.thumb_img[idx] = self._photo(self.thumb(idx))
            lab.config(image=self.thumb_img[idx])
        cv = self.cv
        cv.delete("all")
        sw, sh = self.AREA_W / self.C, self.AREA_H / self.R
        self.slot_imgs = []
        for i in range(self.R):
            for j in range(self.C):
                x0, y0 = j * sw, i * sh
                cv.create_rectangle(x0 + 3, y0 + 3, x0 + sw - 3, y0 + sh - 3, outline="#888",
                                    dash=(4, 3), fill="#fafafa")
                cv.create_text(x0 + 8, y0 + 10, text=f"R{i + 1} C{j + 1}", anchor="w",
                               fill="#777", font=("Segoe UI", 8))
                if (i, j) not in self.layout:
                    cv.create_text(x0 + sw / 2, y0 + sh / 2, text="drop image here",
                                   fill="#aaa", font=("Segoe UI", 9))
                    continue
                idx, k = self.layout[(i, j)]
                rgb = np.ascontiguousarray(np.rot90(self.small[idx], k))
                f = min((sw - 16) / rgb.shape[1], (sh - 44) / rgb.shape[0])
                rgb = cv2.resize(rgb, (max(1, int(rgb.shape[1] * f)), max(1, int(rgb.shape[0] * f))),
                                 interpolation=cv2.INTER_AREA)
                ph = self._photo(rgb); self.slot_imgs.append(ph)
                tag = f"piece_{i}_{j}"
                cv.create_image(x0 + sw / 2, y0 + 20 + (sh - 44) / 2, image=ph, tags=(tag,))
                cv.tag_bind(tag, "<ButtonPress-1>", lambda e, s=(i, j): self.start_drag(("slot", s), e))
                cv.create_text(x0 + 8, y0 + sh - 13, anchor="w", font=("Segoe UI", 8, "bold"),
                               text=f"{self.pieces[idx]['name'][:24]}  ({k * 90}°)")
                for n, (sym, cmd) in enumerate((("⟲", lambda s=(i, j): self.rotate(s, 1)),
                                                ("⟳", lambda s=(i, j): self.rotate(s, -1)),
                                                ("✕", lambda s=(i, j): self.remove(s)))):
                    bt = f"btn_{i}_{j}_{n}"
                    bx = x0 + sw - 70 + n * 22
                    cv.create_rectangle(bx - 9, y0 + 5, bx + 9, y0 + 23, fill="white",
                                        outline="#666", tags=(bt,))
                    cv.create_text(bx, y0 + 14, text=sym, font=("Segoe UI", 10), tags=(bt,))
                    cv.tag_bind(bt, "<ButtonPress-1>", lambda e, c=cmd: (c(), "break")[1])
        self.draw_preview()
        self.update_status()

    def draw_preview(self):
        g = self.gap()
        img = np.full((self.PREV_H, self.PREV_W, 3), 230, np.uint8)
        if self.layout:
            places, GW, GH = stitch_geometry(self.pieces, self.layout, self.R, self.C, g)
            s = min((self.PREV_W - 20) / GW, (self.PREV_H - 34) / GH)
            ox, oy = 10, 10
            for pl in places:
                rgb = np.ascontiguousarray(np.rot90(self.small[pl["idx"]], pl["k"]))
                w, h = max(1, int(round(pl["w"] * s))), max(1, int(round(pl["h"] * s)))
                rgb = cv2.resize(rgb, (w, h), interpolation=cv2.INTER_AREA)
                x = ox + int(round(pl["cx"] * s)); y = oy + int(round((GH - pl["cy"] - pl["h"]) * s))
                img[y:y + h, x:x + w] = rgb[:min(h, self.PREV_H - y), :min(w, self.PREV_W - x)]
                cv2.rectangle(img, (x, y), (x + w - 1, y + h - 1), (60, 120, 200), 1)
            cv2.putText(img, f"Stitched size: {GW:.2f} x {GH:.2f} mm (origin bottom-left, X right, "
                             f"Y up)", (10, self.PREV_H - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
                        (40, 40, 40), 1, cv2.LINE_AA)
        else:
            cv2.putText(img, "Place images in the layout to see the stitched sample.",
                        (10, self.PREV_H // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (90, 90, 90), 1,
                        cv2.LINE_AA)
        self.prev_img = self._photo(img)
        self.pv.config(image=self.prev_img, width=self.PREV_W, height=self.PREV_H)

    def update_status(self):
        placed = {i for i, _ in self.layout.values()}
        unplaced = [p["name"] for k, p in enumerate(self.pieces) if k not in placed]
        empty = self.R * self.C - len(self.layout)
        loads = sorted({self.pieces[i]["inputs"]["load"] for i in placed})
        lines = [f"{len(placed)} of {len(self.pieces)} images placed"
                 + (f"; {empty} empty slot(s)" if empty else "")]
        if unplaced:
            lines.append("Not placed (will be left out): " + ", ".join(unplaced))
        if len(loads) > 1:
            lines.append("WARNING: placed images use different loads ("
                         + ", ".join(f"{l:g}" for l in loads) + " kgf); HV values are not "
                         "strictly comparable.")
        self.status.config(text="\n".join(lines),
                           fg="firebrick" if (len(loads) > 1 or unplaced) else "gray20")
        self.b_ok.config(state="normal" if placed else "disabled")

    # ----- editing ------------------------------------------------------------------
    def rotate(self, s, d):
        idx, k = self.layout[s]
        self.layout[s] = (idx, (k + d) % 4)
        self.redraw()

    def remove(self, s):
        self.layout.pop(s, None)
        self.redraw()

    def set_layout(self):
        from tkinter import messagebox
        try:
            R, C = int(self.e_r.get()), int(self.e_c.get())
            if not (1 <= R <= 10 and 1 <= C <= 10):
                raise ValueError
        except ValueError:
            messagebox.showerror("Layout", "Rows and columns must be whole numbers from 1 to 10.",
                                 parent=self.win)
            return
        self.R, self.C = R, C
        self.layout = {s: v for s, v in self.layout.items() if s[0] < R and s[1] < C}
        self.redraw()

    def auto_fill(self):
        placed = {i for i, _ in self.layout.values()}
        todo = [k for k in range(len(self.pieces)) if k not in placed]
        for i in range(self.R):
            for j in range(self.C):
                if (i, j) not in self.layout and todo:
                    self.layout[(i, j)] = (todo.pop(0), 0)
        self.redraw()

    def clear_all(self):
        self.layout = {}
        self.redraw()

    # ----- drag and drop ------------------------------------------------------------
    def start_drag(self, src, e):
        tk = self.tk
        idx = src[1] if src[0] == "list" else self.layout[src[1]][0]
        k = 0 if src[0] == "list" else self.layout[src[1]][1]
        self.drag = src
        rgb = np.ascontiguousarray(np.rot90(self.small[idx], k))
        f = 140 / max(rgb.shape[:2])
        rgb = cv2.resize(rgb, (max(1, int(rgb.shape[1] * f)), max(1, int(rgb.shape[0] * f))))
        self.ghost = tk.Toplevel(self.win)
        self.ghost.overrideredirect(True)
        try:
            self.ghost.attributes("-alpha", 0.75)
            self.ghost.attributes("-topmost", True)
        except Exception:
            pass
        self.ghost_img = self._photo(rgb)
        tk.Label(self.ghost, image=self.ghost_img, bd=1, relief="solid").pack()
        self.ghost.geometry(f"+{e.x_root + 8}+{e.y_root + 8}")

    def move_drag(self, e):
        if self.ghost is not None:
            self.ghost.geometry(f"+{e.x_root + 8}+{e.y_root + 8}")

    def end_drag(self, e):
        if self.drag is None:
            return
        src, self.drag = self.drag, None
        if self.ghost is not None:
            self.ghost.destroy(); self.ghost = None
        x = e.x_root - self.cv.winfo_rootx()
        y = e.y_root - self.cv.winfo_rooty()
        inside = 0 <= x < self.AREA_W and 0 <= y < self.AREA_H
        target = (int(y // (self.AREA_H / self.R)), int(x // (self.AREA_W / self.C))) if inside else None
        self.drop(src, target)

    def drop(self, src, target):
        """Apply a drag from src (('list', idx) or ('slot', (i, j))) to a target
        slot, or to None (dropped outside the layout)."""
        if src[0] == "list":
            idx = src[1]
            if target is None:
                return
            old = self.slot_of(idx)
            k = 0
            if old is not None:
                k = self.layout.pop(old)[1]
            self.layout[target] = (idx, k)          # any image there goes back to the list
        else:
            s = src[1]
            if target is None:
                self.layout.pop(s, None)            # dragged out: remove
            elif target != s:
                a, b = self.layout[s], self.layout.get(target)
                self.layout[target] = a
                if b is not None:
                    self.layout[s] = b              # swap
                else:
                    del self.layout[s]
        self.redraw()

    # ----- finish -----------------------------------------------------------------------
    def finish(self):
        from tkinter import messagebox
        placed = {i for i, _ in self.layout.values()}
        unplaced = [p["name"] for k, p in enumerate(self.pieces) if k not in placed]
        if unplaced and not messagebox.askyesno(
                "Images not placed", "These images are not in the layout and will be left "
                "out of the stitched data:\n\n" + "\n".join(unplaced) + "\n\nStitch anyway?",
                parent=self.win):
            return
        loads = {self.pieces[i]["inputs"]["load"] for i in placed}
        if len(loads) > 1 and not messagebox.askyesno(
                "Different loads", "The placed images were made with different loads. HV values "
                "at different loads are not strictly comparable. Stitch anyway?", parent=self.win):
            return
        state = {"R": self.R, "C": self.C, "gap": self.gap(), "layout": dict(self.layout)}
        self.win.destroy()
        self.on_done(state)


class MainApp:
    """
    The start-up window: a list of images (each with its own settings), a
    Run button, Stitch Images (when there is more than one image), the three
    data windows, and a live log.
    """
    FIELDS = (("mag", "Magnification (x):", "e.g. 100 (recorded in the log)"),
              ("load", "Load (kgf):", "e.g. 1 for HV1, 0.3 for HV0.3"),
              ("rows", "Expected indent rows:", "whole number"),
              ("cols", "Expected indent columns:", "whole number"))

    def __init__(self):
        import tkinter as tk
        from tkinter import scrolledtext, ttk
        self.tk = tk
        self.root = tk.Tk()
        self.root.title("Vickers HV mapping tool")
        self.settings = self.load_settings()
        self.thumb = None
        self.files = []              # dicts: path, mag, load, rows, cols, status, piece
        self.stitch_state = None     # last layout used in the stitch window
        self.last = self.last_map = None

        form = tk.Frame(self.root, padx=12, pady=10)
        form.grid(row=0, column=0, sticky="nw")
        top = tk.Frame(form); top.grid(row=0, column=0, columnspan=4, sticky="w")
        tk.Label(top, text="Image files:", font=("Segoe UI", 10, "bold")).pack(side="left")
        tk.Button(top, text="Add files...", command=self.add_files).pack(side="left", padx=(10, 4))
        tk.Button(top, text="Remove selected", command=self.remove_selected).pack(side="left", padx=4)
        tk.Button(top, text="Clear list", command=self.clear_list).pack(side="left", padx=4)

        cols = ("file", "matrix", "load", "status")
        self.tree = ttk.Treeview(form, columns=cols, show="headings", height=5,
                                 selectmode="extended")
        for c, t, w in zip(cols, ("File", "Rows x cols", "Load (kgf)", "Status"),
                           (300, 85, 75, 170)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w" if c in ("file", "status") else "center")
        self.tree.grid(row=1, column=0, columnspan=4, sticky="w", pady=(4, 6))
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        self.entries = {}
        for i, (key, label, hint) in enumerate(self.FIELDS, start=2):
            tk.Label(form, text=label).grid(row=i, column=0, sticky="e", pady=2)
            e = tk.Entry(form, width=12)
            e.grid(row=i, column=1, sticky="w")
            e.insert(0, str(self.settings.get(key, "")))
            tk.Label(form, text=hint, fg="gray40").grid(row=i, column=2, sticky="w", padx=6)
            self.entries[key] = e
        tk.Button(form, text="Apply to selected file(s)", command=self.apply_to_selected).grid(
            row=2, column=3, rowspan=2, padx=6)
        tk.Label(form, text="New files get these settings.\nSelect a file to see or change "
                            "its own.", fg="gray40", font=("Segoe UI", 8), justify="left").grid(
            row=4, column=3, rowspan=2, padx=6, sticky="nw")

        self.quick = tk.BooleanVar(value=bool(self.settings.get("quick", False)))
        tk.Checkbutton(form, variable=self.quick, justify="left", text=(
            "Quick mode: skip the axes, scale and indent-review windows when\n"
            "all automatic checks pass (overlay images are still saved)")
        ).grid(row=6, column=0, columnspan=4, sticky="w", pady=(8, 2))

        btns = tk.Frame(form)
        btns.grid(row=7, column=0, columnspan=4, sticky="w", pady=10)
        self.b_run = tk.Button(btns, text="Run analysis", width=16, height=2, command=self.run)
        self.b_run.pack(side="left", padx=(0, 10))
        self.b_stitch = tk.Button(btns, text="Stitch Images", width=16, height=2,
                                  bg="#dde8f7", command=self.open_stitch)
        self.b_edit = tk.Button(btns, text="Individual Edit", width=16, height=2,
                                state="disabled", command=self.open_edit)
        self.b_edit.pack(side="left", padx=(0, 4))
        self.b_assist = tk.Button(btns, text="Corner Assistant", width=16, height=2,
                                  bg="#efe6f7", command=self.open_assistant)
        self.b_assist.pack(side="left", padx=(0, 10))
        self.data_btns = tk.Frame(btns); self.data_btns.pack(side="left")
        self.b_show = tk.Button(self.data_btns, text="Show Raw Data", width=16, height=2,
                                state="disabled", command=self.show_results)
        self.b_map = tk.Button(self.data_btns, text="Show Color Map", width=16, height=2,
                               state="disabled", command=self.show_colour_map)
        self.b_3d = tk.Button(self.data_btns, text="Show 3D Model", width=16, height=2,
                              state="disabled", command=self.show_3d_model)
        for b in (self.b_show, self.b_map, self.b_3d):
            b.pack(side="left", padx=3)
        self.b_hint = tk.Label(form, fg="gray30", font=("Segoe UI", 9))
        self.b_hint.grid(row=8, column=0, columnspan=4, sticky="w")

        self.l_thumb = tk.Label(self.root, text="(image preview)", width=50, height=12,
                                relief="groove", bg="black", fg="white")
        self.l_thumb.grid(row=0, column=1, padx=12, pady=10)
        self.t_log = scrolledtext.ScrolledText(self.root, width=120, height=14,
                                               font=("Consolas", 9))
        self.t_log.grid(row=1, column=0, columnspan=2, padx=12, pady=(0, 12))
        self.update_buttons()

    # ----- settings remembered between sessions ----------------------------
    @staticmethod
    def load_settings():
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {"mag": 100, "load": 1}

    def save_settings(self):
        data = {k: self.entries[k].get() for k in ("mag", "load", "rows", "cols")}
        data.update(quick=self.quick.get(), last_dir=self.settings.get("last_dir", ""))
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f)
        except Exception:
            pass   # remembering settings is a convenience only

    # ----- file list ---------------------------------------------------------------
    def field_values(self, path="dummy.tif"):
        """Validated numbers from the setting fields (path checked separately)."""
        v, errors, warnings = validate_inputs(
            path, *(self.entries[k].get() for k in ("mag", "load", "rows", "cols")))
        errors = [e for e in errors if "image" not in e.lower()]
        return v, errors, warnings

    def refresh_tree(self):
        sel = [self.tree.index(i) for i in self.tree.selection()]
        self.tree.delete(*self.tree.get_children())
        for f in self.files:
            self.tree.insert("", "end", values=(os.path.basename(f["path"]),
                                                f"{f['rows']} x {f['cols']}",
                                                f"{f['load']:g}", f["status"]))
        kids = self.tree.get_children()
        for k in sel:
            if k < len(kids):
                self.tree.selection_add(kids[k])
        self.update_buttons()

    def add_files(self):
        from tkinter import filedialog, messagebox
        v, errors, _ = self.field_values()
        if errors:
            messagebox.showerror("Please check the settings first",
                                 "New files take the settings shown below the list:\n\n"
                                 + "\n".join(errors), parent=self.root)
            return
        ps = filedialog.askopenfilenames(
            parent=self.root, title="Choose stitched micrographs (one or more)",
            initialdir=self.settings.get("last_dir") or None,
            filetypes=[("Images", "*.tif *.tiff *.png *.jpg *.jpeg *.bmp"), ("All files", "*.*")])
        known = {f["path"] for f in self.files}
        added = 0
        for p in ps:
            if p in known or not p.lower().endswith(IMAGE_TYPES):
                continue
            self.files.append({"path": p, "mag": v["mag"], "load": v["load"], "rows": v["rows"],
                               "cols": v["cols"], "status": "Not analysed", "piece": None})
            added += 1
        if ps:
            self.settings["last_dir"] = os.path.dirname(ps[0])
        if added:
            self.invalidate_stitch()
            self.refresh_tree()
            kids = self.tree.get_children()
            self.tree.selection_set(kids[-1])

    def selected_indices(self):
        return [self.tree.index(i) for i in self.tree.selection()]

    def remove_selected(self):
        for k in sorted(self.selected_indices(), reverse=True):
            del self.files[k]
        self.invalidate_stitch()
        self.refresh_tree()

    def clear_list(self):
        self.files = []
        self.invalidate_stitch()
        self.refresh_tree()
        self.l_thumb.config(image="", text="(image preview)")

    def on_select(self, _e=None):
        idx = self.selected_indices()
        if len(idx) != 1:
            return
        f = self.files[idx[0]]
        for k in ("mag", "load", "rows", "cols"):
            self.entries[k].delete(0, "end")
            self.entries[k].insert(0, f"{f[k]:g}")
        self.show_thumbnail(f["path"])

    def apply_to_selected(self):
        from tkinter import messagebox
        idx = self.selected_indices()
        if not idx:
            messagebox.showinfo("Apply", "Select one or more files in the list first.",
                                parent=self.root)
            return
        v, errors, warnings = self.field_values()
        if errors:
            messagebox.showerror("Please check the settings", "\n".join(errors), parent=self.root)
            return
        if warnings and not messagebox.askyesno("Unusual input", "\n\n".join(warnings)
                                                + "\n\nApply anyway?", parent=self.root):
            return
        for k in idx:
            f = self.files[k]
            new = {key: v[key] for key in ("mag", "load", "rows", "cols")}
            if any(f[key] != new[key] for key in new):
                f.update(new)
                if f["piece"] is not None:
                    f["piece"], f["status"] = None, "Settings changed: re-run"
                    self.invalidate_stitch()
        self.refresh_tree()

    def show_thumbnail(self, p):
        from PIL import Image, ImageTk
        self.root.config(cursor="watch"); self.root.update()
        try:
            try:                              # fast path: Pillow reads lazily
                Image.MAX_IMAGE_PIXELS = None
                im = Image.open(p)
                im.thumbnail((420, 420))
                im = im.convert("RGB")
            except Exception:                 # slow path: our own loader
                small, _ = make_preview(load_image(p), 420)
                im = Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB))
            self.thumb = ImageTk.PhotoImage(im, master=self.root)
            self.l_thumb.config(image=self.thumb, text="", width=im.width, height=im.height)
        except Exception as e:
            self.l_thumb.config(image="", text=f"Cannot preview:\n{e}")
        finally:
            self.root.config(cursor="")

    # ----- button states ---------------------------------------------------------------
    def invalidate_stitch(self):
        """Stitched data no longer matches the files (added/removed/changed)."""
        if len(self.files) > 1:
            self.last = self.last_map = None

    def update_buttons(self):
        n = len(self.files)
        done = [f for f in self.files if f["piece"] is not None]
        if n > 1:
            if not self.b_stitch.winfo_ismapped():
                self.b_stitch.pack(side="left", padx=(0, 10), before=self.b_edit)
            self.b_stitch.config(state="normal" if len(done) >= 2 else "disabled")
        elif self.b_stitch.winfo_ismapped():
            self.b_stitch.pack_forget()
        self.b_edit.config(state="normal" if done else "disabled")
        if n == 1 and done:
            self.last, self.last_map = done[0]["piece"]["data"], done[0]["piece"]["map"]
        elif n <= 1 and not done:
            self.last = self.last_map = None
        state = "normal" if self.last is not None else "disabled"
        for b in (self.b_show, self.b_map, self.b_3d):
            b.config(state=state)
        if n > 1 and self.last is None:
            self.b_hint.config(text=("Analyse the images, then use Stitch Images to arrange them; "
                                     "the data windows open on the stitched sample."
                                     if len(done) < 2 else
                                     "Images analysed. Click Stitch Images to arrange them into "
                                     "one sample; the data windows are then available."))
        elif n > 1:
            self.b_hint.config(text="Data windows show the STITCHED sample. Re-open Stitch "
                                    "Images to change the layout.")
        else:
            self.b_hint.config(text="")

    # ----- log pane --------------------------------------------------------------
    def show_line(self, line):
        self.t_log.insert("end", line + "\n")
        self.t_log.see("end")
        self.root.update()

    # ----- the analysis ------------------------------------------------------------
    def run(self):
        from tkinter import messagebox
        if not self.files:
            messagebox.showinfo("No images", "Add one or more image files first.",
                                parent=self.root)
            return
        todo = [f for f in self.files if f["piece"] is None]
        if not todo:
            if not messagebox.askyesno("Run again?", "All images are already analysed. "
                                       "Analyse them all again?", parent=self.root):
                return
            todo = list(self.files)
        for f in todo:
            v, errors, warnings = validate_inputs(f["path"], *(str(f[k]) for k in
                                                               ("mag", "load", "rows", "cols")))
            if errors:
                messagebox.showerror("Please check the inputs", os.path.basename(f["path"])
                                     + ":\n\n" + "\n\n".join(errors), parent=self.root)
                return
        self.save_settings()
        self.b_run.config(state="disabled")
        self.t_log.delete("1.0", "end")
        ok = 0
        try:
            for n, f in enumerate(todo, 1):
                f["status"] = "Analysing..."; self.refresh_tree()
                self.show_line(f"===== Image {n} of {len(todo)}: {os.path.basename(f['path'])} =====")
                piece = self.run_one(f)
                if piece is not None:
                    f["piece"], ok = piece, ok + 1
                    nh = sum(r["HV"] is not None for r in piece["results"])
                    f["status"] = f"Done: {nh} indents"
                else:
                    f["piece"] = None
                    if not f["status"].startswith("Error"):
                        f["status"] = "Stopped (no results)"
                self.invalidate_stitch()
                self.refresh_tree()
        finally:
            self.b_run.config(state="normal")
            self.update_buttons()
        if len(self.files) == 1 and self.files[0]["piece"] is not None:
            msg = (f"{self.files[0]['status']}.\n\nOpen the results with Show Raw Data, "
                   f"Show Color Map or Show 3D Model.")
        else:
            msg = (f"{ok} of {len(todo)} image(s) analysed.\n\n"
                   + ("Next: click Stitch Images to arrange them into one sample."
                      if sum(f["piece"] is not None for f in self.files) >= 2 and len(self.files) > 1
                      else "Check the log for any image that stopped."))
        messagebox.showinfo("Done", msg, parent=self.root)

    def run_one(self, f):
        """Analyse one image (Stages 1-7). Returns its stitching piece or None."""
        from tkinter import messagebox
        import traceback
        import datetime
        v, _, _ = validate_inputs(f["path"], *(str(f[k]) for k in ("mag", "load", "rows", "cols")))
        log = LiveLog(self.show_line)           # each image gets its own log file
        quick = self.quick.get()
        log.append(f"Run started {datetime.datetime.now():%Y-%m-%d %H:%M:%S}")
        log.append(f"INPUTS: magnification {v['mag']:g}x, load {v['load']:g} kgf "
                   f"({v['load'] * 9.80665:.3f} N), expected matrix {v['rows']} rows x "
                   f"{v['cols']} columns = {v['rows'] * v['cols']} indents, "
                   f"quick mode {'ON' if quick else 'OFF'}")
        base = os.path.splitext(v["path"])[0]
        try:
            self.root.config(cursor="watch"); self.root.update()
            res = run_stage1(v["path"], True, log, self.root, quick)
            if res is None:
                return None
            full, preview, scale, axes = res
            cal = run_stage2(full, preview, scale, True, log, self.root, quick)
            if cal is None:
                return None
            det = run_stage34(v["path"], full, preview, scale, axes, cal,
                              v["rows"], v["cols"], True, log, self.root, quick)
            if det is None:
                return None
            log.append("--- Stage 5: grid ---")
            grid = run_stage5(v["path"], preview, scale, axes, cal, det,
                              v["rows"], v["cols"], True, log, self.root)
            if grid is None:
                return None
            log.append("--- Stage 6: diagonals and HV ---")
            measured = run_stage6(det, grid, cal, v["load"], log)
            log.append("--- Stage 7: output ---")
            paths, n_hv, n_blank, results = run_stage7(v["path"], v, full, axes, cal, det,
                                                       grid, measured, log)
            log.append(f"DONE: {n_hv} indents processed"
                       + (f" + {n_blank} blank" if n_blank else "") + ".")
            store_indent_patches(full, measured, det["ref_area_px"], det["norm"])
            piece = make_piece(v["path"], v, grid, results, cal, paths, preview, scale, axes)
            piece["data"] = (v["path"], v, grid, results, cal, paths)
            piece["map"] = (preview, scale, axes)
            piece["measured"] = measured
            piece["det_cands"] = list(det["candidates"])
            for c in piece["det_cands"]:
                c.pop("bbox", None)
            piece["log"] = list(log)
            del full, det                       # free the full-resolution image
            return piece
        except Exception as e:
            log.append("ERROR: " + str(e))
            log.append(traceback.format_exc())
            f["status"] = "Error (see log)"
            try:
                with open(base + "_HV_error_log.txt", "w", encoding="utf-8") as fh:
                    fh.write("\n".join(log) + "\n")
            except Exception:
                pass
            messagebox.showerror("Error", f"{os.path.basename(v['path'])}:\n{e}\n\nDetails are "
                                          f"in the log window and in\n{base}_HV_error_log.txt",
                                 parent=self.root)
            return None
        finally:
            self.root.config(cursor="")

    # ----- stitching -----------------------------------------------------------------
    def open_stitch(self):
        done = [f for f in self.files if f["piece"] is not None]
        if len(done) < 2:
            return
        self.stitch_files = done
        pieces = [f["piece"] for f in done]
        state = self.stitch_state
        if state is not None and state.get("paths") != [f["path"] for f in done]:
            state = None                        # file set changed: start a fresh layout
        StitchWindow(self.root, pieces, state, self.stitched)

    def open_edit(self):
        done = [f for f in self.files if f["piece"] is not None]
        if done:
            IndividualEditWindow(self.root, [(os.path.basename(f["path"]), f["piece"])
                                             for f in done], self.edits_saved)

    def open_assistant(self):
        AssistantWindow(self.root)

    def edits_saved(self, names, n_labels=0):
        """Review saved: results files rewritten for edited images, labels
        added to the assistant's dataset; stitched data rebuilt if needed."""
        from tkinter import messagebox
        self.show_line(f"Individual Edit saved for {', '.join(names)}; {n_labels} reviewed "
                       f"indents in the Corner Assistant dataset for these images.")
        if len(self.files) > 1 and self.stitch_state is not None and self.last is not None:
            self.stitched(self.stitch_state, quiet=True)
        total = len(load_assistant_dataset())
        messagebox.showinfo("Individual Edit", f"Saved. {n_labels} reviewed indents from these "
                            f"image(s) are in the assistant's dataset ({total} in total).\n\n"
                            f"Re-open the data windows to see corrected values; train the "
                            f"assistant from the Corner Assistant button.", parent=self.root)

    def stitched(self, state, quiet=False):
        from tkinter import messagebox
        import traceback
        state["paths"] = [f["path"] for f in self.stitch_files]
        self.stitch_state = state
        log = LiveLog(self.show_line)
        try:
            data, mp, paths = build_stitched([f["piece"] for f in self.stitch_files], state, log)
        except Exception as e:
            log.append("ERROR: " + str(e)); log.append(traceback.format_exc())
            messagebox.showerror("Stitching failed", str(e), parent=self.root)
            return
        self.last, self.last_map = data, mp
        self.update_buttons()
        if quiet:
            return
        messagebox.showinfo("Stitched", "The images are stitched into one sample. Show Raw "
                            "Data, Show Color Map and Show 3D Model now use the stitched data.\n\n"
                            f"Saved: {os.path.basename(paths['csv'])}, "
                            f"{os.path.basename(paths['qa'])}", parent=self.root)

    # ----- data windows ---------------------------------------------------------------
    def show_results(self):
        if self.last is not None:
            ResultsWindow(self.root, *self.last)

    def show_3d_model(self):
        from tkinter import messagebox
        if self.last is None:
            return
        try:
            Model3DWindow(self.root, *self.last, axes=self.last_map[2])
        except Exception as e:
            messagebox.showerror("3D model", str(e), parent=self.root)

    def show_colour_map(self):
        from tkinter import messagebox
        if self.last is None:
            return
        try:
            ColorMapWindow(self.root, *self.last, *self.last_map)
        except Exception as e:
            messagebox.showerror("Colour map", str(e), parent=self.root)

    def mainloop(self):
        self.root.mainloop()


if __name__ == "__main__":
    MainApp().mainloop()


# =============================================================================
#   STAGES 1-5 WITH THEIR CONFIRMATION WINDOWS (same behaviour as before)
# =============================================================================
def run_stage1(image_path, show_dialog=True, log=None, parent=None, quick=False):
    """Stage 1 + axes confirmation. Returns (full, preview, scale, axes) or
    None if the user cancelled."""
    log = log if log is not None else []
    s1 = stage1_analyse(image_path, log)
    if show_dialog and quick and s1["auto_ok"]:
        log.append("Sample axes auto-confirmed (quick mode; edge-angle check passed). "
                   "See the _stage1_axes.png overlay.")
    elif show_dialog:
        if not confirm_image_dialog(s1["overlay"], "Stage 1: sample axes", s1["question"],
                                    parent):
            log.append("User CANCELLED at the axes confirmation.")
            return None
        log.append("User confirmed the sample axes.")
    return s1["full"], s1["preview"], s1["scale"], s1["axes"]


def run_stage2(full_img, preview, scale, show_dialog=True, log=None, parent=None,
               quick=False):
    """Stage 2 + scale confirmation. Returns the calibration dict or None."""
    log = log if log is not None else []
    info = stage2_analyse(full_img, preview, scale, log)
    if show_dialog and quick and info["auto_ok"]:
        log.append("Scale auto-confirmed (quick mode; label read successfully).")
        return stage2_calibrate(info, log=log)
    if show_dialog:
        ans = scale_confirm_dialog(info["crop"], info["value_mm"], info["length_px"],
                                   info["question"], parent)
        if ans is None:
            log.append("User CANCELLED at the scale confirmation.")
            return None
        return stage2_calibrate(info, ans[0], ans[1], log, user_checked=True)
    return stage2_calibrate(info, log=log)


def run_stage34(image_path, full, preview, scale, axes, cal, rows, cols,
                show_dialog=True, log=None, parent=None, quick=False):
    """Stages 3-4 + the indent review window."""
    log = log if log is not None else []
    info = stage34_analyse(image_path, full, preview, scale, axes, cal, rows, cols, log)
    reviewed = False
    if show_dialog and quick and info["auto_ok"]:
        log.append("Indent review skipped (quick mode; count matches, nothing "
                   "undecided). See the _stage4_candidates.png overlay.")
    elif show_dialog:
        if quick:
            log.append(f"Quick mode: {info['n_auto']} accepted of {info['expected']} expected, "
                       f"{info['n_orange']} undecided; opening the review window.")
        ed = ReviewEditor(full, preview, scale, info["candidates"], info["norm"],
                          info["ref_area_px"], info["expected"], axes["sample_mask"])
        if not ed.run(parent):
            log.append("User CANCELLED at the indent review.")
            return None
        if ed.edits:
            log.append(f"Manual review: {len(ed.edits)} edit(s):")
            log.extend("   " + e for e in ed.edits)
        else:
            log.append("Manual review: confirmed with no edits.")
        reviewed = True
    return stage34_finish(image_path, preview, scale, info, log, reviewed)


def run_stage5(image_path, preview, scale, axes, cal, det, rows, cols,
               show_dialog=True, log=None, parent=None, default_choice="blanks"):
    """Stage 5 + the mismatch window (always shown on a mismatch)."""
    log = log if log is not None else []
    grid = stage5_analyse(det, rows, cols, axes, cal, log)
    if not grid["mismatch"]:
        return grid
    if show_dialog:
        choice = mismatch_dialog(draw_grid_overlay(preview, scale, grid), grid, rows, cols,
                                 parent)
    else:
        choice = default_choice
    return stage5_decide(grid, choice, log)


