"""
hv_core.py  -  Vickers HV mapping: MEASUREMENT ENGINE (no windows)
==================================================================
Everything that measures, calculates and builds results lives here:
sample axes, scale bar, indent detection, grid, diagonals and HV, results,
stitching, interpolation, 3D mesh / STL, corner candidates and the corner
assistant. There is no Tkinter (or any other window) code in this file, so
the same engine runs in the desktop program (hv_desktop.py) and, later, in
the web version (in the browser via Pyodide).

  Stage 1  Sample isolation, fitted edge lines, origin and X/Y axes
  Stage 2  Scale bar detection and OCR -> pixels per mm
  Stage 3  Dark candidate detection inside the sample
  Stage 4  Shape/size classification (+ review in the interface)
  Stage 5  Grid fitting (rows x columns) and mismatch handling
  Stage 6  Diagonal measurement (sub-pixel tip edges) and HV
  Stage 7  Sample coordinates, CSV, log and QA image

Interactive steps are split in two: an "..._analyse" function measures and
returns what the user must decide; the interface asks; a "..._finish" /
"..._decide" / "..._calibrate" function applies the decision. See the
STAGE ENTRY POINTS section at the end.

All reading and writing of files goes through STORAGE (see the STORAGE
section): on the desktop that is the disk; the web version plugs in browser
storage and downloads with set_storage().

The analysis is deterministic: the same image and inputs always give the
same results. No AI model is used in the measurement itself; the optional
corner assistant is a small model trained only on your own corrections.
All tunable settings are in the CONFIGURATION section below.

Do not run this file directly: run hv_desktop.py.
"""

# =============================================================================
#                         CONFIGURATION  (edit here)
# =============================================================================
# Every number that changes how detection behaves lives in this section.
# If something goes wrong on a particular image, this is the place to adjust.

# --- Image handling ----------------------------------------------------------
# Largest side (in pixels) of the preview copy used for fast steps and display.
# Bigger = slower but slightly more accurate preview. Measurements are ALWAYS
# made on the full-resolution image regardless of this value.
PREVIEW_MAX_SIDE = 2000

# --- Sample isolation --------------------------------------------------------
# Brightness threshold (0-255) separating the bright sample from the black
# background. None = choose automatically with Otsu's method (recommended).
# If the sample outline looks wrong, set a number such as 60 or 90.
SAMPLE_THRESHOLD_OVERRIDE = None

# Gaussian blur size (odd number, in preview pixels) applied before
# thresholding to suppress noise. 0 = no blur.
SAMPLE_BLUR_KSIZE = 5

# --- Edge-line fitting -------------------------------------------------------
# Fraction of each edge's length to IGNORE at both ends, so that rounded
# corners do not bend the fitted line. 0.15 = ignore the first and last 15 %.
# Increase (e.g. 0.20) if corners are very rounded; decrease if edges are short.
CORNER_EXCLUDE_FRACTION = 0.15

# Outlier rejection while fitting: points farther than this many robust
# standard deviations from the line are dropped, then the line is refitted.
EDGE_OUTLIER_SIGMA = 2.5

# How many fit -> drop outliers -> refit rounds to perform.
EDGE_FIT_ITERATIONS = 4

# Warn if the angle between the fitted bottom and left edges differs from
# 90 degrees by more than this (degrees). This is a diagnostic only; the
# Y axis is always made exactly perpendicular to the X axis, so a
# non-square cut only shifts the origin along X. Your samples are cut at
# imperfect angles, so 5 degrees is used; a warning means 'look closely',
# not 'wrong'.
EDGE_ANGLE_TOLERANCE_DEG = 5.0

# --- Scale bar (Stage 2) -----------------------------------------------------
# Yellow colour range in OpenCV HSV units (Hue 0-180, Sat 0-255, Val 0-255).
# Yellow is Hue ~30. Widen the hue range if the bar is not found.
YELLOW_HSV_LOW = (18, 80, 120)
YELLOW_HSV_HIGH = (40, 255, 255)

# The bar line is the yellow object that is much wider than tall.
# Minimum width/height ratio for an object to count as the bar.
SCALEBAR_MIN_ASPECT = 3.0

# HOW THE BAR LENGTH IS MEASURED. This matters: the end caps are thick, so
# the two choices differ by one cap width (several % of the length).
#   "outer"       = outside edge of left cap to outside edge of right cap
#   "cap_centers" = centre of left cap to centre of right cap
# VERIFY WHICH IS CORRECT FOR YOUR KEYENCE VHX with a stage micrometer
# (see instructions). Both values are always written to the log.
SCALEBAR_MEASURE = "outer"

# Path to tesseract.exe. None = look in the usual Windows install folders
# and on the system PATH automatically.
TESSERACT_PATH = None

# Text height (pixels) the label is enlarged to before OCR. Tesseract reads
# best when characters are roughly 30-50 px tall.
OCR_TARGET_HEIGHT = 48

# --- Indent candidate detection (Stage 3) -----------------------------------
# All sizes are in millimetres so they work at any resolution/magnification.

# Uneven illumination (stitching seams, vignetting) is removed by dividing
# the image by a smoothed "background" image. This is the size of the
# smoothing window in mm. It must be clearly LARGER than an indent.
BACKGROUND_WINDOW_MM = 0.6

# Thresholding method for dark features:
#   "relative" = a pixel is dark if it is darker than
#                INDENT_DARK_FRACTION x the local background (recommended;
#                works even though indents are a tiny % of the area)
#   "otsu"     = automatic Otsu threshold on the background-corrected image
INDENT_THRESHOLD_MODE = "relative"
INDENT_DARK_FRACTION = 0.55      # 0.55 = darker than 55 % of the background

# A thin strip along the sample edge is ignored so the dark edge shadow is
# not mistaken for features. Keep this much smaller than 0.5 mm.
EDGE_MARGIN_MM = 0.02

# Speck removal: morphological opening with a square of this size (mm).
SPECK_SIZE_MM = 0.006

# Dark objects smaller than this area (mm^2) are ignored completely.
MIN_CANDIDATE_AREA_MM2 = 0.0003

# --- Shape filtering (Stage 4) -------------------------------------------------
# Each measure gives a 0-1 sub-score; the diamond score is their geometric
# mean (1 = perfect diamond). Widen a tolerance to be more forgiving.
CIRCULARITY_TARGET = 0.785       # ideal for a square/diamond
CIRCULARITY_TOL = 0.12           # rounded pores ~0.9+, cracks < 0.4
ASPECT_TOL = 0.30                # rotated-box long/short side; ideal 1.0
SOLIDITY_MIN = 0.80              # area / convex hull area; branched shapes fail
EXTENT_TARGET = 0.95             # area / rotated-box area: square ~1, circle ~0.79
EXTENT_TOL = 0.15
POLY_EPSILON_FRAC = 0.04         # polygon simplification (fraction of perimeter)

# Learning the typical indent size: the tool takes the N largest "compact"
# objects (N = rows x columns) and uses their median area. Indents are the
# largest solid, convex dark shapes; cracks are large but not solid, pores
# are solid but small. An object is "compact" if it meets both limits below.
REFERENCE_SOLIDITY_MIN = 0.75
REFERENCE_ASPECT_MAX = 1.6

# HOW EACH CANDIDATE IS CLASSIFIED
# GREEN (accepted automatically) if ALL of these hold:
#   * area within ACCEPT_AREA_TOLERANCE of the typical indent area
#   * solidity >= ACCEPT_SOLIDITY_MIN   (solid and convex: not a crack)
#   * aspect   <= ACCEPT_ASPECT_MAX     (not elongated: not a stringer pore)
#   * diamond score >= MIN_DIAMOND_SCORE (0 = do not use the score at all)
# ORANGE (you decide) if it fails a GREEN limit but still meets the looser
#   AREA_TOLERANCE / POSSIBLE_SOLIDITY_MIN / POSSIBLE_ASPECT_MAX limits.
# RED (rejected) otherwise.
# Safety net: the tool never auto-accepts more indents than rows x columns.
# If more pass, the least diamond-like extras are turned ORANGE for you.
#
# To get FEWER orange shapes: lower ACCEPT_SOLIDITY_MIN, raise
# ACCEPT_ASPECT_MAX or ACCEPT_AREA_TOLERANCE. To get MORE caution: do the
# opposite, or raise MIN_DIAMOND_SCORE (e.g. 0.3).
ACCEPT_AREA_TOLERANCE = 0.45     # 0.45 = 55 % to 145 % of the typical area
ACCEPT_SOLIDITY_MIN = 0.75
ACCEPT_ASPECT_MAX = 1.6
MIN_DIAMOND_SCORE = 0.0

AREA_TOLERANCE = 0.6             # orange band: 40 % to 160 % of typical area
POSSIBLE_SOLIDITY_MIN = 0.60
POSSIBLE_ASPECT_MAX = 2.0

# Warn if the typical indent diagonal is shorter than this many pixels:
# shape measures and diagonals become unreliable on very small indents.
MIN_RELIABLE_DIAGONAL_PX = 30

# --- Manual review (Stage 4 editor) ---------------------------------------
# When you click an empty spot to add an indent, the tool searches a window
# this many typical-indent-diagonals wide around the click for a dark shape.
MANUAL_SEARCH_DIAGONALS = 1.5
# A dark shape found there is added if its area is at least this fraction
# of the typical indent area; otherwise nothing is added.
MANUAL_MIN_AREA_FRACTION = 0.2

# --- Grid fitting (Stage 5) ----------------------------------------------------
# Neighbour vectors within this many degrees of the dominant direction are
# used to measure the grid direction and spacing.
GRID_ANGLE_SEARCH_DEG = 20
# An indent farther than this fraction of the grid spacing from its ideal
# grid position is flagged in the log (it is still used).
GRID_OFFSET_WARN_FRACTION = 0.25

# --- Diagonal measurement (Stage 6) ------------------------------------------
# Where the tip is placed along the brightness profile at each diamond tip:
# 0.0 = at the darkest level inside the indent, 1.0 = at full background
# brightness. 0.5 = halfway (the standard "half-maximum" edge).
# You place tips on the OUTSIDE edge of the dark diamond: if the tool's
# diagonals come out shorter than your ImageJ values, RAISE this (e.g. 0.6
# or 0.7); if longer, lower it. Calibrate once against your manual values.
TIP_EDGE_LEVEL = 0.5

# --- Corner candidates for the Corner Assistant ------------------------------
# These settings only affect the extra candidate tips the assistant learns
# from; the measurement itself still uses the profile method above unless a
# trained assistant is switched on (Corner Assistant window).
EDGE_TRACE_SMOOTH_PX = 0.8        # smoothing before tracing the indent's edge
ARM_ANGLE_MIN = 10                # arm lines beside each tip: degrees from it
ARM_ANGLE_MAX = 26
ARM_CURVE_EXTRA = 14              # longer stretch for the curved-arm fits
PORE_TOL_FRACTION = 0.05          # "dark region runs past the corner" tolerance
IRREGULAR_LATERAL_FRACTION = 0.08
CORNER_MODE = "visible"           # hybrid candidate: real end of the impression
# Tips are searched along each diagonal from the indent centre out to this
# multiple of the typical half-diagonal.
TIP_SEARCH_EXTEND = 1.8
# Flag a diagonal if one half (centre to tip) is longer than the other by
# more than this percentage: usually a pore touching that tip.
HALF_DIAGONAL_WARN_PCT = 20.0
# Half-width (px) of the strip averaged across the profile at each tip.
TIP_PROFILE_HALF_WIDTH_PX = 1
# Flag indents whose two diagonals differ by more than this percentage.
ASYMMETRY_WARN_PCT = 5.0

# --- Output files (Stage 7) ----------------------------------------------------
# The quality-check image is saved with its longest side limited to this
# many pixels (full stitched images can be enormous). JPEG keeps it small.
QA_MAX_SIDE = 8000
QA_JPEG_QUALITY = 92
# Also save the intermediate check files (_stage1_axes.png,
# _stage4_candidates.png, _candidates_debug.csv). Useful while validating.
SAVE_CHECK_FILES = True

# --- Display -----------------------------------------------------------------
# Maximum width (pixels) of confirmation windows on your screen.
DISPLAY_MAX_WIDTH = 1400

# =============================================================================
#                      END OF CONFIGURATION SECTION
# =============================================================================

import os
import io
import csv
import math
import numpy as np
import cv2


# =============================================================================
#            STORAGE: the only place that touches files
# =============================================================================
class FileStorage:
    """Files on the local disk (desktop). The web version provides an object
    with the same methods (browser storage + downloads) via set_storage()."""

    def read_bytes(self, path):
        with open(path, "rb") as f:
            return f.read()

    def write_bytes(self, path, data):
        with open(path, "wb") as f:
            f.write(data)

    def read_text(self, path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read()

    def write_text(self, path, text, newline=None):
        """newline="" writes the text exactly (CSV); None = platform default."""
        with open(path, "w", encoding="utf-8", newline=newline) as f:
            f.write(text)

    def exists(self, path):
        return os.path.isfile(path)

    def isdir(self, path):
        return os.path.isdir(path)

    def makedirs(self, path):
        os.makedirs(path, exist_ok=True)

    def listdir(self, folder):
        return os.listdir(folder)

    def remove(self, path):
        os.remove(path)

    def walk(self, folder):
        """(folder, [file names]) for every folder below `folder`."""
        for root, _, files in os.walk(folder):
            yield root, files


STORAGE = FileStorage()


def set_storage(storage):
    """Replace where files are read and written (used by the web version)."""
    global STORAGE
    STORAGE = storage


def encode_image(img, ext=".png", params=None):
    """Image array -> file bytes (PNG/JPEG)."""
    ok, buf = cv2.imencode(ext, img, params or [])
    if not ok:
        raise RuntimeError(f"Could not encode image as {ext}")
    return buf.tobytes()


# -----------------------------------------------------------------------------
# Image loading
# -----------------------------------------------------------------------------
def load_image(path):
    """
    Load an image at full resolution as an 8-bit, 3-channel BGR array
    (BGR is OpenCV's colour order).

    np.fromfile + cv2.imdecode is used instead of cv2.imread because it
    also works with Windows paths containing spaces, accents or 'µ'.
    16-bit TIFFs are converted to 8-bit. If OpenCV cannot read a TIFF,
    the 'tifffile' library is tried as a fallback.
    """
    if not STORAGE.exists(path):
        raise FileNotFoundError(f"Image not found: {path}")
    return load_image_bytes(STORAGE.read_bytes(path), path)


def load_image_bytes(data, name="image"):
    """Decode image file bytes (TIFF, PNG, JPEG, BMP) into an 8-bit BGR array.
    Used directly by the web version, which receives files as bytes."""
    img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_UNCHANGED)

    if img is None and name.lower().endswith((".tif", ".tiff")):
        try:
            import tifffile
            img = tifffile.imread(io.BytesIO(data))
            if img.ndim == 3 and img.shape[2] >= 3:
                img = cv2.cvtColor(img[:, :, :3], cv2.COLOR_RGB2BGR)
        except ImportError:
            pass
    if img is None:                        # last resort: Pillow (also in the browser)
        try:
            from PIL import Image
            pil = np.array(Image.open(io.BytesIO(data)))
            if pil.ndim == 3 and pil.shape[2] >= 3:
                pil = cv2.cvtColor(pil[:, :, :3], cv2.COLOR_RGB2BGR)
            img = pil
        except Exception:
            pass
    if img is None:
        raise ValueError(f"Could not read image: {name}")

    # Convert 16-bit (or other) data to 8-bit by stretching to 0-255.
    if img.dtype != np.uint8:
        img = cv2.normalize(img, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    # Make sure we always have 3 colour channels.
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    elif img.shape[2] == 4:
        img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
    return img


def make_preview(img, max_side=PREVIEW_MAX_SIDE):
    """
    Return (preview_image, scale) where scale = preview_size / full_size.
    A point (x, y) in the preview corresponds to (x / scale, y / scale)
    in the full-resolution image.
    """
    h, w = img.shape[:2]
    scale = min(1.0, max_side / max(h, w))
    if scale < 1.0:
        small = cv2.resize(img, (int(round(w * scale)), int(round(h * scale))),
                           interpolation=cv2.INTER_AREA)
    else:
        small = img.copy()
    return small, scale


# -----------------------------------------------------------------------------
# Stage 1a: sample isolation
# -----------------------------------------------------------------------------
def isolate_sample(full_img, preview_img):
    """
    Find the bright sample against the black background.

    The threshold value is chosen on the small preview (fast), then applied
    to the full-resolution image so that the outline is pixel-accurate.

    Returns:
        mask_full : uint8 array (255 = sample, 0 = background), holes filled
        contour   : the sample's outer outline in full-resolution pixels (N x 2)
        threshold : the brightness threshold used
    """
    gray_small = cv2.cvtColor(preview_img, cv2.COLOR_BGR2GRAY)
    if SAMPLE_BLUR_KSIZE and SAMPLE_BLUR_KSIZE > 1:
        gray_small = cv2.GaussianBlur(gray_small, (SAMPLE_BLUR_KSIZE,) * 2, 0)

    if SAMPLE_THRESHOLD_OVERRIDE is None:
        thr, _ = cv2.threshold(gray_small, 0, 255,
                               cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    else:
        thr = float(SAMPLE_THRESHOLD_OVERRIDE)

    gray_full = cv2.cvtColor(full_img, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray_full, thr, 255, cv2.THRESH_BINARY)
    del gray_full  # free memory early on huge images

    # RETR_EXTERNAL only returns OUTER outlines, so dark indents and pores
    # inside the sample are ignored automatically (this is the "hole fill").
    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_NONE)
    if not contours:
        raise RuntimeError("No bright region found. Try setting "
                           "SAMPLE_THRESHOLD_OVERRIDE in the configuration.")
    largest = max(contours, key=cv2.contourArea)

    mask_full = np.zeros(binary.shape, np.uint8)
    cv2.drawContours(mask_full, [largest], -1, 255, thickness=cv2.FILLED)
    return mask_full, largest.reshape(-1, 2).astype(np.float64), thr


# -----------------------------------------------------------------------------
# Stage 1b: robust straight-line fitting
# -----------------------------------------------------------------------------
def robust_fit_line(points):
    """
    Fit a straight line that tolerates wavy edges and outliers.

    Method (deterministic):
      1. cv2.fitLine with the Huber distance (down-weights far points).
      2. Measure each point's perpendicular distance to the line.
      3. Drop points beyond EDGE_OUTLIER_SIGMA robust standard deviations
         (robust sigma = 1.4826 * median absolute deviation).
      4. Repeat EDGE_FIT_ITERATIONS times.

    Returns (point_on_line, unit_direction, inlier_points, rms_residual_px).
    """
    pts = np.asarray(points, np.float32)
    if len(pts) < 10:
        raise RuntimeError("Too few edge points to fit a line. Try lowering "
                           "CORNER_EXCLUDE_FRACTION.")
    for _ in range(EDGE_FIT_ITERATIONS):
        vx, vy, x0, y0 = cv2.fitLine(pts, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        d = np.array([vx, vy], np.float64)
        p0 = np.array([x0, y0], np.float64)
        normal = np.array([-d[1], d[0]])
        resid = (pts - p0) @ normal                       # signed distances
        med = np.median(resid)
        sigma = max(1.4826 * np.median(np.abs(resid - med)), 1.0)
        keep = np.abs(resid - med) <= EDGE_OUTLIER_SIGMA * sigma
        if keep.all() or keep.sum() < 10:
            break
        pts = pts[keep]
    resid = (pts - p0) @ normal
    return p0, d / np.linalg.norm(d), pts.astype(np.float64), float(
        np.sqrt(np.mean(resid ** 2)))


def line_intersection(p1, d1, p2, d2):
    """Intersection of two infinite lines given as point + direction."""
    A = np.array([d1, -d2]).T
    t = np.linalg.solve(A, p2 - p1)
    return p1 + t[0] * d1


# -----------------------------------------------------------------------------
# Stage 1c: sample coordinate system
# -----------------------------------------------------------------------------
def find_sample_axes(contour, image_shape):
    """
    Define the sample coordinate system.

    Steps:
      * minAreaRect gives an approximate rectangle around the sample.
      * The rectangle corner closest to the image's bottom-left corner is
        taken as the sample's bottom-left corner.
      * Of the two rectangle sides touching that corner, the LONGER one is
        the bottom edge (X axis); the other is the left edge.
      * Each outline point is assigned to the nearest rectangle side.
      * Points near the corners are discarded, robust lines are fitted to
        the bottom and left edge points, and their intersection is the origin.

    Returns a dictionary with everything later stages need.
    """
    H, W = image_shape[:2]
    rect = cv2.minAreaRect(contour.astype(np.float32))
    box = cv2.boxPoints(rect).astype(np.float64)          # 4 corners

    # Corner closest to the image frame's bottom-left (x = 0, y = H).
    i_bl = int(np.argmin(np.linalg.norm(box - np.array([0.0, H]), axis=1)))
    c_bl = box[i_bl]
    n1, n2 = box[(i_bl + 1) % 4], box[(i_bl - 1) % 4]     # neighbouring corners
    # The longer neighbouring side is the bottom edge.
    if np.linalg.norm(n1 - c_bl) >= np.linalg.norm(n2 - c_bl):
        c_br, c_tl = n1, n2
    else:
        c_br, c_tl = n2, n1

    u_dir = (c_br - c_bl) / np.linalg.norm(c_br - c_bl)   # along bottom
    v_dir = (c_tl - c_bl) / np.linalg.norm(c_tl - c_bl)   # along left
    L = np.linalg.norm(c_br - c_bl)                       # long side length
    Wd = np.linalg.norm(c_tl - c_bl)                      # short side length

    # Express each outline point in rectangle coordinates (u, v).
    rel = contour - c_bl
    u, v = rel @ u_dir, rel @ v_dir
    # Distance to each of the 4 rectangle sides; pick the nearest.
    dist = np.stack([np.abs(v),        # 0 bottom
                     np.abs(v - Wd),   # 1 top
                     np.abs(u),        # 2 left
                     np.abs(u - L)],   # 3 right
                    axis=1)
    side = np.argmin(dist, axis=1)

    f = CORNER_EXCLUDE_FRACTION
    bottom_pts = contour[(side == 0) & (u > f * L) & (u < (1 - f) * L)]
    left_pts = contour[(side == 2) & (v > f * Wd) & (v < (1 - f) * Wd)]

    pb, db, bottom_in, rms_b = robust_fit_line(bottom_pts)
    pl, dl, left_in, rms_l = robust_fit_line(left_pts)

    origin = line_intersection(pb, db, pl, dl)

    # X axis: along the fitted bottom line, pointing toward the bottom-right.
    x_unit = db if np.dot(db, u_dir) > 0 else -db
    # Y axis: exactly perpendicular to X, pointing into the sample.
    y_unit = np.array([x_unit[1], -x_unit[0]])
    if np.dot(y_unit, v_dir) < 0:
        y_unit = -y_unit

    # Diagnostic: interior angle at the origin between the fitted bottom edge
    # (X direction) and the fitted left edge pointing up into the sample.
    l_up = dl if np.dot(dl, v_dir) > 0 else -dl
    edge_angle = math.degrees(math.acos(np.clip(np.dot(x_unit, l_up), -1, 1)))
    deviation = abs(90.0 - edge_angle)

    # Sample tilt relative to the image frame (positive = counter-clockwise
    # as seen on screen).
    tilt = math.degrees(math.atan2(-x_unit[1], x_unit[0]))

    return {
        "origin_px": origin,
        "x_unit": x_unit,
        "y_unit": y_unit,
        "bottom_line": (pb, db),
        "left_line": (pl, dl),
        "bottom_points": bottom_in,
        "left_points": left_in,
        "bottom_rms_px": rms_b,
        "left_rms_px": rms_l,
        "edge_angle_deg": edge_angle,
        "edge_angle_deviation_deg": deviation,
        "edge_angle_warning": deviation > EDGE_ANGLE_TOLERANCE_DEG,
        "sample_tilt_deg": tilt,
        "rect_box": box,
    }


def to_sample_coords_px(point_px, axes):
    """Project an image pixel position onto the sample X/Y axes (still px)."""
    vec = np.asarray(point_px, np.float64) - axes["origin_px"]
    return float(vec @ axes["x_unit"]), float(vec @ axes["y_unit"])


# -----------------------------------------------------------------------------
# Stage 1d: overlay drawing and confirmation window
# -----------------------------------------------------------------------------
def draw_axes_overlay(preview_img, scale, axes):
    """
    Draw the fitted edge lines, the edge points used, the origin and the
    X/Y arrows on a copy of the preview image. Inputs in full-res pixels are
    multiplied by `scale` to land on the preview.
    """
    out = preview_img.copy()
    h, w = out.shape[:2]
    t = max(2, int(round(max(h, w) / 700)))              # line thickness
    big = max(h, w) * 2

    def line_ends(p, d):
        p = p * scale
        return (tuple(np.round(p - d * big).astype(int)),
                tuple(np.round(p + d * big).astype(int)))

    # Edge points actually used in the fits (every few points, for speed).
    for pts, col in ((axes["bottom_points"], (0, 200, 255)),
                     (axes["left_points"], (255, 120, 0))):
        for x, y in (pts[:: max(1, len(pts) // 400)] * scale):
            cv2.circle(out, (int(x), int(y)), t, col, -1)

    # Fitted lines (extended across the whole image).
    cv2.line(out, *line_ends(*axes["bottom_line"]), (0, 255, 255), t, cv2.LINE_AA)
    cv2.line(out, *line_ends(*axes["left_line"]), (255, 255, 0), t, cv2.LINE_AA)

    # Axis arrows: 25 % of the sample's long side.
    o = axes["origin_px"] * scale
    arrow = 0.25 * np.linalg.norm(axes["rect_box"][0] - axes["rect_box"][1]) * scale
    arrow = max(arrow, 0.15 * max(h, w))
    ox, oy = int(round(o[0])), int(round(o[1]))
    xe = tuple(np.round(o + axes["x_unit"] * arrow).astype(int))
    ye = tuple(np.round(o + axes["y_unit"] * arrow).astype(int))
    cv2.arrowedLine(out, (ox, oy), xe, (0, 0, 255), t + 1, cv2.LINE_AA, tipLength=0.08)
    cv2.arrowedLine(out, (ox, oy), ye, (0, 255, 0), t + 1, cv2.LINE_AA, tipLength=0.08)
    cv2.circle(out, (ox, oy), 4 * t, (255, 0, 255), -1)

    fs = 0.5 * t
    cv2.putText(out, "X", (xe[0] + 5, xe[1] + 5), cv2.FONT_HERSHEY_SIMPLEX, fs, (0, 0, 255), t)
    cv2.putText(out, "Y", (ye[0] + 5, ye[1]), cv2.FONT_HERSHEY_SIMPLEX, fs, (0, 255, 0), t)
    cv2.putText(out, "(0,0)", (ox + 6 * t, oy - 6 * t), cv2.FONT_HERSHEY_SIMPLEX, fs, (255, 0, 255), t)

    msg = (f"Edge angle {axes['edge_angle_deg']:.2f} deg | "
           f"sample tilt {axes['sample_tilt_deg']:.2f} deg")
    if axes["edge_angle_warning"]:
        msg += "  [WARNING: edges not square]"
    cv2.putText(out, msg, (10, 15 + 12 * t), cv2.FONT_HERSHEY_SIMPLEX, fs,
                (255, 255, 255), t, cv2.LINE_AA)
    return out


# -----------------------------------------------------------------------------
# Stage 1 driver
# -----------------------------------------------------------------------------


# =============================================================================
#                       STAGE 2: SCALE BAR CALIBRATION
# =============================================================================
import re
import shutil


def yellow_mask(bgr):
    """255 where a pixel is yellow (scale bar / label), 0 elsewhere."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    return cv2.inRange(hsv, YELLOW_HSV_LOW, YELLOW_HSV_HIGH)


def locate_scalebar(preview_img, scale):
    """
    Find the scale bar line and its text label on the preview image.

    Returns a dict with full-resolution bounding boxes (x, y, w, h):
        'bar_box'  : the line with its end caps
        'text_box' : all label characters together (or None)
        'all_box'  : bar + text, used later to exclude this area from
                     indent detection
    """
    m = yellow_mask(preview_img)
    n, _, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    comps = [st[i] for i in range(1, n) if st[i, cv2.CC_STAT_AREA] >= 5]
    if not comps:
        raise RuntimeError("No yellow pixels found. Check YELLOW_HSV_LOW/HIGH.")

    # The bar: the widest object that is clearly wider than it is tall.
    bars = [c for c in comps if c[2] >= SCALEBAR_MIN_ASPECT * c[3]]
    if not bars:
        raise RuntimeError("No bar-shaped yellow object found. "
                           "Try lowering SCALEBAR_MIN_ASPECT.")
    bar = max(bars, key=lambda c: c[2])
    bx, by, bw, bh = (int(v) for v in bar[:4])
    bcy = by + bh / 2

    # Label characters: other yellow objects on roughly the same line,
    # within three bar-lengths horizontally.
    chars = []
    for c in comps:
        x, y, w, h = (int(v) for v in c[:4])
        if (x, y, w, h) == (bx, by, bw, bh):
            continue
        cy = y + h / 2
        gap = max(x - (bx + bw), bx - (x + w), 0)
        if abs(cy - bcy) < 2.0 * max(bh, h) and gap < 3 * bw and h < 4 * bh:
            chars.append((x, y, w, h))

    def union(boxes):
        x0 = min(b[0] for b in boxes); y0 = min(b[1] for b in boxes)
        x1 = max(b[0] + b[2] for b in boxes); y1 = max(b[1] + b[3] for b in boxes)
        return x0, y0, x1 - x0, y1 - y0

    def to_full(b, pad):
        x, y, w, h = b
        return (int(math.floor((x - pad) / scale)), int(math.floor((y - pad) / scale)),
                int(math.ceil((w + 2 * pad) / scale)), int(math.ceil((h + 2 * pad) / scale)))

    text_box = to_full(union(chars), 3) if chars else None
    all_box = to_full(union([(bx, by, bw, bh)] + chars), 6)
    return {"bar_box": to_full((bx, by, bw, bh), 3),
            "text_box": text_box, "all_box": all_box}


def _clip_box(box, shape):
    x, y, w, h = box
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(shape[1], x + w), min(shape[0], y + h)
    return x0, y0, x1 - x0, y1 - y0


def measure_bar_length(full_img, bar_box):
    """
    Measure the bar at FULL resolution, with sub-pixel precision.

    * The thin horizontal line is found as the row band where the yellow
      coverage is longest.
    * Along that band, a yellow "strength" profile (fraction of yellow
      pixels per column) is built. The outer ends are the columns where the
      profile crosses 50 % (linear interpolation = sub-pixel).
    * The end caps are the columns where the yellow object is much taller
      than the line. The cap centre is the mean column of each cap.

    Returns a dict with 'outer_px', 'cap_centers_px', 'cap_width_px'.
    """
    x, y, w, h = _clip_box(bar_box, full_img.shape)
    m = (yellow_mask(full_img[y:y + h, x:x + w]) > 0).astype(np.float64)

    # Vertical extent of yellow in every column.
    col_height = m.sum(axis=0)
    rows_cov = m.sum(axis=1)
    line_rows = rows_cov >= 0.5 * rows_cov.max()           # the thin line
    line_thick = max(1.0, float(line_rows.sum()))

    # Outer ends: half-max crossings of the column coverage profile
    # (caps included, since they are part of the bar).
    prof = np.minimum(col_height / line_thick, 1.0)
    on = np.where(prof >= 0.5)[0]
    if len(on) < 3:
        raise RuntimeError("Scale bar line too short to measure.")
    i0, i1 = on[0], on[-1]

    def crossing(i_in, i_out):
        a, b = prof[i_out], prof[i_in]
        frac = (0.5 - a) / (b - a) if b != a else 0.5
        return i_out + frac * (i_in - i_out)

    left = crossing(i0, i0 - 1) if i0 > 0 else float(i0) - 0.5
    right = crossing(i1, i1 + 1) if i1 < len(prof) - 1 else float(i1) + 0.5
    outer = right - left

    # Caps: columns noticeably taller than the line itself.
    cap_cols = np.where(col_height >= max(2.0, 1.8 * line_thick))[0]
    cap_centers = None
    cap_width = None
    if len(cap_cols) >= 2:
        mid = (i0 + i1) / 2
        lc, rc = cap_cols[cap_cols < mid], cap_cols[cap_cols >= mid]
        if len(lc) and len(rc):
            wl = col_height[lc]; wr = col_height[rc]
            cap_centers = float(np.average(rc, weights=wr) - np.average(lc, weights=wl))
            cap_width = float((len(lc) + len(rc)) / 2)
    return {"outer_px": float(outer), "cap_centers_px": cap_centers,
            "cap_width_px": cap_width, "line_thickness_px": line_thick}


def find_tesseract():
    """Return the path to tesseract.exe, or None if it is not installed."""
    candidates = []
    if TESSERACT_PATH:
        candidates.append(TESSERACT_PATH)
    candidates += [r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                   r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                   os.path.join(os.environ.get("LOCALAPPDATA", ""),
                                "Programs", "Tesseract-OCR", "tesseract.exe")]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return shutil.which("tesseract")


def parse_scale_text(text):
    """
    Turn OCR text such as '1.00mm', '500µm', '500um', '1,00 mm' into a value
    in mm. Returns (value_mm, explanation) or (None, reason) if the text
    cannot be read unambiguously. Never guesses an unclear unit.
    """
    t = text.strip().replace(" ", "").replace(",", ".")
    # Common OCR confusions inside numbers and units.
    t = t.replace("O", "0").replace("o", "0") if re.search(r"\d[Oo]", t) else t
    t = t.replace("rn", "m")
    mt = re.match(r"^([0-9]+(?:\.[0-9]+)?)([^0-9].*)$", t)
    if not mt:
        return None, f"could not find a number in '{text.strip()}'"
    num, unit = float(mt.group(1)), mt.group(2).lower()
    if num <= 0:
        return None, "number is zero"
    if unit == "mm":
        return num, f"{num} mm"
    # micrometre: µm, μm, um, or OCR variants (pm, jm, ym, qm, Hm, wm)
    if re.fullmatch(r"[µμupjyqhw]{1,2}m", unit):
        return num / 1000.0, f"{num} µm"
    if unit == "m":
        return None, f"unit '{unit}' is ambiguous (could be mm or µm)"
    return None, f"unknown unit '{mt.group(2)}'"


def ocr_scale_label(full_img, text_box):
    """
    Read the label with Tesseract. Returns (value_mm, raw_text, message).
    value_mm is None if Tesseract is missing or the text is unclear.
    Uses a fixed sequence of settings, so the result is deterministic.
    """
    if text_box is None:
        return None, "", "no label text found next to the bar"
    exe = find_tesseract()
    if exe is None:
        return None, "", "Tesseract is not installed"
    try:
        import pytesseract
    except ImportError:
        return None, "", "the pytesseract library is not installed"
    pytesseract.pytesseract.tesseract_cmd = exe
    big = ocr_label_image(full_img, text_box)
    return ocr_interpret(
        lambda psm: pytesseract.image_to_string(big, config=f"--psm {psm}").strip())


OCR_PAGE_MODES = (7, 8, 13)     # Tesseract page modes tried, in this order


def ocr_label_image(full_img, text_box):
    """The scale-bar label prepared for OCR: black text on white, enlarged to
    OCR_TARGET_HEIGHT, with a white margin (what Tesseract reads best).
    Shared by the desktop (Tesseract) and web (Tesseract.js) versions."""
    x, y, w, h = _clip_box(text_box, full_img.shape)
    m = yellow_mask(full_img[y:y + h, x:x + w])
    f = OCR_TARGET_HEIGHT / max(1, h)
    big = cv2.resize(m, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
    big = cv2.threshold(big, 127, 255, cv2.THRESH_BINARY_INV)[1]
    return cv2.copyMakeBorder(big, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)


def ocr_interpret(read):
    """Try the page modes in OCR_PAGE_MODES with read(psm) -> text and return
    (value_mm or None, raw_text, message) for the first readable label.
    `read` may also be a list of texts already read in that order."""
    raw_all = []
    for k, psm in enumerate(OCR_PAGE_MODES):
        if isinstance(read, (list, tuple)):
            if k >= len(read):
                break
            raw = str(read[k]).strip()
        else:
            raw = read(psm)
        raw_all.append(raw)
        val, why = parse_scale_text(raw)
        if val is not None:
            return val, raw, f"read '{raw}' as {why}"
    return None, " | ".join(raw_all), f"OCR text unclear: {' | '.join(raw_all)!r}"




# =============================================================================
#                 STAGE 3: INDENT CANDIDATE DETECTION
# =============================================================================
def _box_mask(shape, box):
    """Boolean-ready uint8 mask with 255 inside an (x, y, w, h) box."""
    m = np.zeros(shape[:2], np.uint8)
    x, y, w, h = _clip_box(box, shape)
    m[y:y + h, x:x + w] = 255
    return m


def detect_candidates(full_img, axes, cal, scale, log=None):
    """
    Find every dark object inside the sample (indents, pores, cracks, dirt).

    1. Grayscale, then divide by a smoothed background so that brightness
       differences across the stitched image disappear (1.0 = background).
    2. Threshold: 'relative' (darker than a fraction of background) or Otsu.
    3. Keep only pixels inside the (slightly shrunk) sample, outside the
       scale bar.
    4. Remove specks with a small morphological opening.
    5. Outer contours of what is left = candidates.

    Returns (candidates, normalized_gray). Each candidate is a dict with its
    full-resolution contour.
    """
    log = log if log is not None else []
    ppm = cal["px_per_mm"]
    gray = cv2.cvtColor(full_img, cv2.COLOR_BGR2GRAY)

    # --- background estimate on a small copy (fast), then enlarged --------
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) \
        if scale < 1 else gray.copy()
    k = int(round(BACKGROUND_WINDOW_MM * ppm * scale)) | 1      # odd size
    k = max(3, min(k, 255))
    bg_small = cv2.medianBlur(small, k)
    bg = cv2.resize(bg_small, (gray.shape[1], gray.shape[0]),
                    interpolation=cv2.INTER_LINEAR)
    bg = np.maximum(bg, 1)
    # norm: 128 = background brightness, 0 = black.
    norm = cv2.divide(gray, bg, scale=128)
    del gray, bg

    # --- region of interest -----------------------------------------------
    margin = max(1, int(round(EDGE_MARGIN_MM * ppm)))
    roi = cv2.erode(axes["sample_mask"],
                    cv2.getStructuringElement(cv2.MORPH_RECT, (2 * margin + 1,) * 2))
    roi[_box_mask(roi.shape, cal["exclude_box"]) > 0] = 0

    # --- threshold -------------------------------------------------------------
    if INDENT_THRESHOLD_MODE == "otsu":
        vals = norm[roi > 0]
        thr, _ = cv2.threshold(vals.reshape(-1, 1), 0, 255,
                               cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    else:
        thr = INDENT_DARK_FRACTION * 128
    dark = ((norm < thr) & (roi > 0)).astype(np.uint8) * 255
    log.append(f"Indent threshold: {thr:.1f} on background-normalised scale "
               f"(128 = background), mode '{INDENT_THRESHOLD_MODE}'")

    # --- speck removal -----------------------------------------------------------
    sk = max(1, int(round(SPECK_SIZE_MM * ppm)))
    if sk > 1:
        dark = cv2.morphologyEx(dark, cv2.MORPH_OPEN,
                                cv2.getStructuringElement(cv2.MORPH_RECT, (sk, sk)))

    contours, _ = cv2.findContours(dark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    min_area_px = MIN_CANDIDATE_AREA_MM2 * ppm * ppm
    cands = []
    for c in contours:
        a = cv2.contourArea(c)
        if a >= min_area_px and len(c) >= 5:
            cands.append({"contour": c, "area_px": a})
    log.append(f"Stage 3: {len(cands)} dark candidates found "
               f"(ignored {len(contours) - len(cands)} specks below "
               f"{MIN_CANDIDATE_AREA_MM2} mm^2)")
    return cands, norm


# =============================================================================
#                 STAGE 4: SHAPE FILTERING (DIAMOND SCORE)
# =============================================================================
def shape_features(contour):
    """Compute the shape measures used to recognise a diamond."""
    area = cv2.contourArea(contour)
    perim = cv2.arcLength(contour, True)
    circ = 4 * math.pi * area / perim ** 2 if perim > 0 else 0.0
    (cx, cy), (w, h), ang = cv2.minAreaRect(contour)
    aspect = max(w, h) / max(1e-9, min(w, h))
    extent = area / max(1e-9, w * h)
    hull_area = cv2.contourArea(cv2.convexHull(contour))
    solidity = area / hull_area if hull_area > 0 else 0.0
    poly = cv2.approxPolyDP(contour, POLY_EPSILON_FRAC * perim, True)
    return {"circularity": circ, "aspect": aspect, "extent": extent,
            "solidity": solidity, "vertices": len(poly)}


def diamond_score(f):
    """
    Combine the shape measures into one 0-1 score (geometric mean of
    sub-scores). Each sub-score is 1 at the ideal value and falls off
    smoothly; the tolerances are set in the configuration section.
    """
    s_circ = math.exp(-((f["circularity"] - CIRCULARITY_TARGET) / CIRCULARITY_TOL) ** 2)
    s_asp = math.exp(-((f["aspect"] - 1.0) / ASPECT_TOL) ** 2)
    s_ext = math.exp(-(max(0.0, EXTENT_TARGET - f["extent"]) / EXTENT_TOL) ** 2)
    s_sol = min(1.0, max(0.0, (f["solidity"] - SOLIDITY_MIN) / (0.95 - SOLIDITY_MIN)))
    s_ver = {4: 1.0, 5: 0.8, 3: 0.6, 6: 0.6}.get(f["vertices"], 0.3)
    parts = [s_circ, s_asp, s_ext, max(s_sol, 1e-6), s_ver]
    return float(np.prod(parts) ** (1 / len(parts)))


def filter_candidates(cands, expected_count, cal, log=None):
    """
    Score every candidate, learn the typical indent size from the most
    diamond-like ones, then accept candidates that are both diamond-shaped
    and of the typical size. Each candidate gets 'status' = 'accepted' or a
    short rejection reason ('shape', 'size', 'shape+size').
    """
    log = log if log is not None else []
    ppm = cal["px_per_mm"]
    for c in cands:
        c.update(shape_features(c["contour"]))
        c["score"] = diamond_score(c)
        M = cv2.moments(c["contour"])
        c["centroid_px"] = (M["m10"] / M["m00"], M["m01"] / M["m00"]) if M["m00"] \
            else tuple(c["contour"].reshape(-1, 2).mean(axis=0))

    # Typical indent size: median area of the N largest compact candidates
    # (N = expected number of indents). See the configuration notes.
    compact = [c for c in cands if c["solidity"] >= REFERENCE_SOLIDITY_MIN
               and c["aspect"] <= REFERENCE_ASPECT_MAX]
    good = sorted(compact, key=lambda c: -c["area_px"])[:max(3, expected_count)]
    if len(good) < max(3, expected_count // 2):
        log.append("WARNING: few compact candidates; reference size may be "
                   "unreliable. Check the overlay.")
    if not good:
        good = sorted(cands, key=lambda c: -c["area_px"])[:max(3, expected_count)]
    if not good:
        raise RuntimeError("No dark candidates found inside the sample.")
    ref_area = float(np.median([c["area_px"] for c in good]))

    for c in cands:
        rel = abs(c["area_px"] - ref_area) / ref_area
        green = (rel <= ACCEPT_AREA_TOLERANCE
                 and c["solidity"] >= ACCEPT_SOLIDITY_MIN
                 and c["aspect"] <= ACCEPT_ASPECT_MAX
                 and c["score"] >= MIN_DIAMOND_SCORE)
        size_ok = rel <= AREA_TOLERANCE
        loose_ok = (c["solidity"] >= POSSIBLE_SOLIDITY_MIN
                    and c["aspect"] <= POSSIBLE_ASPECT_MAX)
        if green:
            c["status"] = "accepted"
        elif size_ok and loose_ok:
            c["status"] = "possible"
        else:
            c["status"] = ("shape+size" if not (size_ok or loose_ok)
                           else "size" if not size_ok else "shape")

    # Safety net: never auto-accept more than rows x columns. Extras with the
    # weakest diamond score (closest to "not an indent") go to orange.
    greens = sorted([c for c in cands if c["status"] == "accepted"],
                    key=lambda c: -c["score"])
    for c in greens[expected_count:]:
        c["status"] = "possible"
    if len(greens) > expected_count:
        log.append(f"{len(greens)} candidates passed the green rules but only "
                   f"{expected_count} expected; the {len(greens) - expected_count} "
                   f"least diamond-like were set to orange for your decision.")

    counts = {}
    for c in cands:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    n_acc = counts.get("accepted", 0)
    n_pos = counts.get("possible", 0)
    reasons = {k: v for k, v in counts.items() if k not in ("accepted", "possible")}

    eq_d_um = math.sqrt(2 * ref_area) / ppm * 1000   # diamond: A = d^2 / 2
    log.append(f"Reference indent area: {ref_area:.0f} px = "
               f"{ref_area / ppm ** 2 * 1e6:.0f} µm^2 (diagonal approx {eq_d_um:.1f} µm), "
               f"from the {len(good)} largest compact candidates")
    log.append(f"Stage 4: {n_acc} accepted (green) + {n_pos} undecided (orange, "
               f"need your decision); expected {expected_count}; rejected: "
               + (", ".join(f"{k} {v}" for k, v in sorted(reasons.items())) or "none"))
    d_px = math.sqrt(2 * ref_area)
    if d_px < MIN_RELIABLE_DIAGONAL_PX:
        log.append(f"WARNING: typical indent diagonal is only {d_px:.0f} px. Shape "
                   f"scores and diagonals are unreliable at this resolution; use the "
                   f"full-resolution image.")
    return cands, ref_area


# Candidate statuses, grouped by the colour they are shown in:
#   GREEN  = accepted indent (used in the results)
#   ORANGE = undecided; the user must turn it green or red before continuing
#   RED    = rejected (anything else: 'shape', 'size', 'shape+size', ...)
GREEN_STATUSES = ("accepted", "user_accepted", "user_added")
ORANGE_STATUSES = ("possible", "user_possible")
# Statuses that count as "this is an indent" in later stages.
INCLUDED_STATUSES = GREEN_STATUSES


def colour_class(c):
    """'green', 'orange' or 'red' for a candidate."""
    st = c["status"]
    if st in GREEN_STATUSES:
        return "green"
    if st in ORANGE_STATUSES:
        return "orange"
    return "red"


def draw_candidates_overlay(preview, scale, cands, expected_count):
    """
    Accepted = green outline + number + score; rejected = thin red outline
    with a letter code (S = shape, Z = size, B = both).
    """
    out = preview.copy()
    t = max(1, int(round(max(out.shape[:2]) / 1500)))
    fs = 0.35 * max(1, max(out.shape[:2]) / 1500)
    code = {"shape": "S", "size": "Z", "shape+size": "B", "user_rejected": "U"}
    acc = [c for c in cands if colour_class(c) == "green"]
    for c in cands:
        cnt = np.round(c["contour"].astype(np.float64) * scale).astype(np.int32)
        if colour_class(c) == "green":
            continue
        if colour_class(c) == "orange":
            cv2.drawContours(out, [cnt], -1, (0, 140, 255), t + 1, cv2.LINE_AA)
            x, y = cnt.reshape(-1, 2).max(axis=0)
            cv2.putText(out, f"?{c['score']:.2f}", (int(x) + 3, int(y)),
                        cv2.FONT_HERSHEY_SIMPLEX, fs, (0, 110, 230), t, cv2.LINE_AA)
        else:
            cv2.drawContours(out, [cnt], -1, (60, 60, 230), 1, cv2.LINE_AA)
            x, y = cnt.reshape(-1, 2).max(axis=0)
            cv2.putText(out, code.get(c["status"], "?"), (int(x) + 1, int(y)),
                        cv2.FONT_HERSHEY_SIMPLEX, fs * 0.8, (60, 60, 230), 1, cv2.LINE_AA)
    for i, c in enumerate(sorted(acc, key=lambda c: (c["centroid_px"][0], c["centroid_px"][1])), 1):
        cnt = np.round(c["contour"].astype(np.float64) * scale).astype(np.int32)
        cv2.drawContours(out, [cnt], -1, (0, 200, 0), t + 1, cv2.LINE_AA)
        x, y = cnt.reshape(-1, 2).max(axis=0)
        cv2.putText(out, f"{i}:{c['score']:.2f}", (int(x) + 3, int(y)),
                    cv2.FONT_HERSHEY_SIMPLEX, fs, (0, 140, 0), t, cv2.LINE_AA)
    n_pos = sum(colour_class(c) == "orange" for c in cands)
    msg = (f"Accepted {len(acc)} / expected {expected_count}, undecided {n_pos}   "
           f"(green = accepted, orange = needs your decision, red = rejected: "
           f"S shape, Z size, B both, U by user)")
    cv2.rectangle(out, (0, 0), (out.shape[1], int(30 * fs * 2.5)), (0, 0, 0), -1)
    cv2.putText(out, msg, (10, int(20 * fs * 2.5)), cv2.FONT_HERSHEY_SIMPLEX,
                fs * 1.6, (255, 255, 255), t, cv2.LINE_AA)
    return out


def save_candidate_table(path, cands, ppm):
    """Write every candidate's measures to a CSV for tuning the filters."""
    import csv
    f = io.StringIO()
    if True:
        w = csv.writer(f)
        w.writerow(["x_px", "y_px", "area_um2", "score", "circularity", "aspect",
                    "extent", "solidity", "vertices", "status"])
        for c in sorted(cands, key=lambda c: -c["score"]):
            w.writerow([f"{c['centroid_px'][0]:.1f}", f"{c['centroid_px'][1]:.1f}",
                        f"{c['area_px'] / ppm ** 2 * 1e6:.1f}", f"{c['score']:.3f}",
                        f"{c['circularity']:.3f}", f"{c['aspect']:.3f}",
                        f"{c['extent']:.3f}", f"{c['solidity']:.3f}",
                        c["vertices"], c["status"]])
    STORAGE.write_text(path, f.getvalue(), newline="")


# =============================================================================
#              STAGE 4b: INTERACTIVE REVIEW / MANUAL CORRECTION
# =============================================================================


def segment_at_click(norm, x, y, ref_area_px, dark_limit=None):
    """
    Try to outline an indent around a clicked point (full-res coordinates).
    A local Otsu threshold is used inside a small window, so this also works
    on faint or blurred indents. Returns a contour (full-res) or None.
    """
    d = math.sqrt(2 * ref_area_px)
    half = int(round(MANUAL_SEARCH_DIAGONALS * d))
    H, W = norm.shape
    x0, y0 = max(0, int(x) - half), max(0, int(y) - half)
    x1, y1 = min(W, int(x) + half + 1), min(H, int(y) + half + 1)
    win = norm[y0:y1, x0:x1]
    if win.size == 0:
        return None
    _, bw = cv2.threshold(win, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    n, lab, st, cen = cv2.connectedComponentsWithStats(bw, connectivity=8)
    best, best_d = None, 1e18
    for i in range(1, n):
        if st[i, cv2.CC_STAT_AREA] < MANUAL_MIN_AREA_FRACTION * ref_area_px:
            continue
        # Prefer the component under the click, else the nearest one.
        if lab[int(y) - y0, int(x) - x0] == i:
            best = i
            break
        dd = (cen[i][0] + x0 - x) ** 2 + (cen[i][1] + y0 - y) ** 2
        if dd < best_d:
            best, best_d = i, dd
    if best is None:
        return None
    # The shape must be genuinely dark (not just the darker half of a
    # uniform patch of sample surface).
    if dark_limit is None:
        dark_limit = min(0.8 * 128, 1.3 * INDENT_DARK_FRACTION * 128)
    if float(win[lab == best].mean()) > dark_limit:
        return None
    comp = (lab == best).astype(np.uint8) * 255
    cs, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    c = max(cs, key=cv2.contourArea)
    return c + np.array([[[x0, y0]]], dtype=c.dtype)




# =============================================================================
#                  STAGE 5: GRID FITTING AND MISMATCH HANDLING
# =============================================================================
def _axial_diff(a, b):
    """Difference between two directions in degrees, ignoring sign (0-90)."""
    d = abs(a - b) % 180.0
    return min(d, 180.0 - d)


def estimate_grid_direction(P):
    """
    Find the direction and spacing of the closest-spaced grid lines,
    with no assumption about orientation.

    Every indent's nearest-neighbour vectors are collected; their directions
    are histogrammed (0-180 deg, since +v and -v are the same direction);
    the peak is refined by a doubled-angle average of the vectors near it.
    Returns (unit_vector, spacing_px).
    """
    n = len(P)
    D = np.linalg.norm(P[:, None, :] - P[None, :, :], axis=2)
    np.fill_diagonal(D, np.inf)
    nn1 = D.min(axis=1)
    s0 = float(np.median(nn1))
    k = min(4, n - 1)
    vecs = []
    for i in range(n):
        for j in np.argsort(D[i])[:k]:
            if D[i, j] <= 1.5 * s0:
                vecs.append(P[j] - P[i])
    V = np.array(vecs)
    ang = np.degrees(np.arctan2(V[:, 1], V[:, 0])) % 180.0
    hist = np.zeros(180)
    for a in ang:
        hist[int(a) % 180] += 1
    smooth = sum(np.roll(hist, s) for s in range(-3, 4))    # circular smoothing
    peak = float(np.argmax(smooth)) + 0.5
    sel = np.array([_axial_diff(a, peak) <= GRID_ANGLE_SEARCH_DEG for a in ang])
    two = np.radians(2 * ang[sel])
    theta = 0.5 * math.atan2(np.sin(two).sum(), np.cos(two).sum())
    u = np.array([math.cos(theta), math.sin(theta)])
    spacing = float(np.median(np.abs(V[sel] @ u)))
    return u, spacing


def fit_lattice(P):
    """
    Fit an ideal grid  p = o + i*e1 + j*e2  (i, j whole numbers) to the
    indent positions P. e1 runs along the closest-spaced lines; e2 across
    them. e2 is fitted freely, so a slightly skewed grid is handled.

    Returns (o, e1, e2, idx) with idx = integer (i, j) for each point,
    shifted so the smallest i and j are 0.
    """
    n = len(P)
    if n < 2:
        raise RuntimeError("At least two indents are needed to fit a grid.")
    u, s1 = estimate_grid_direction(P)
    v = np.array([-u[1], u[0]])

    # Group into lines along u by gaps in the across-line coordinate.
    b = P @ v
    order = np.argsort(b)
    centres, current = [], [b[order[0]]]
    for k in order[1:]:
        if b[k] - current[-1] > 0.5 * s1:
            centres.append(np.mean(current))
            current = []
        current.append(b[k])
    centres.append(np.mean(current))
    s2 = float(np.median(np.diff(centres))) if len(centres) > 1 else s1

    o, e1, e2 = P[0].copy(), s1 * u, s2 * v
    multi_i = multi_j = True
    for _ in range(6):
        M = np.column_stack([e1, e2])
        frac = np.linalg.solve(M, (P - o).T).T
        idx = np.round(frac).astype(int)
        idx -= idx.min(axis=0)
        multi_i = len(set(idx[:, 0])) > 1
        multi_j = len(set(idx[:, 1])) > 1
        cols = [np.ones(n)]
        if multi_i:
            cols.append(idx[:, 0])
        if multi_j:
            cols.append(idx[:, 1])
        A = np.column_stack(cols).astype(np.float64)
        sol, *_ = np.linalg.lstsq(A, P, rcond=None)
        o = sol[0]
        r = 1
        if multi_i:
            e1 = sol[r]; r += 1
        if multi_j:
            e2 = sol[r]
    if np.dot(e1, u) < 0:
        e1 = -e1
    M = np.column_stack([e1, e2])
    idx = np.round(np.linalg.solve(M, (P - o).T).T).astype(int)
    shift = idx.min(axis=0)
    idx -= shift
    o = o + shift[0] * e1 + shift[1] * e2
    return o, e1, e2, idx


def build_grid(cands, rows, cols, axes, ppm, log):
    """
    Organise the accepted indents into the expected rows x columns matrix.

    Returns a dict with:
      nodes    : one entry per matrix position: row, col (row 1 = bottom,
                 col 1 = left in sample coordinates), ideal position (px)
                 and the indent found there (or None if missing)
      extras   : accepted indents that do not fit the matrix
      mismatch : True if anything is missing or extra
    """
    acc = [c for c in cands if c["status"] in INCLUDED_STATUSES]
    if len(acc) < 2:
        raise RuntimeError(f"Only {len(acc)} indent(s) accepted; at least 2 are "
                           f"needed to fit the grid.")
    P = np.array([c["centroid_px"] for c in acc], np.float64)
    o, e1, e2, idx = fit_lattice(P)
    ideal = o + idx[:, :1] * e1 + idx[:, 1:] * e2
    resid = np.linalg.norm(P - ideal, axis=1)
    I, J = idx[:, 0].max() + 1, idx[:, 1].max() + 1

    # Which lattice direction runs along the COLUMNS? A column has `rows`
    # indents. Try both assignments; prefer one that fits, then the one in
    # which columns run along the sample's Y axis.
    def fits(nr, nc):          # lines along e1 hold nr indents, nc lines
        return I <= nr and J <= nc
    along_y = abs(np.dot(e1, axes["y_unit"])) >= abs(np.dot(e1, axes["x_unit"]))
    optA, optB = fits(rows, cols), fits(cols, rows)   # A: e1 lines = columns
    if optA and optB:
        use_A = along_y
    elif optA or optB:
        use_A = optA
    else:
        use_A = along_y
    n_i, n_j = (rows, cols) if use_A else (cols, rows)

    # Choose the n_i x n_j window holding the most indents (smallest total
    # residual on ties). Normally the window covers everything.
    best = None
    for oi in range(min(0, I - n_i), max(0, I - n_i) + 1):
        for oj in range(min(0, J - n_j), max(0, J - n_j) + 1):
            inside = ((idx[:, 0] >= oi) & (idx[:, 0] < oi + n_i) &
                      (idx[:, 1] >= oj) & (idx[:, 1] < oj + n_j))
            key = (-int(inside.sum()), float(resid[inside].sum()), oi, oj)
            if best is None or key < best[0]:
                best = (key, oi, oj, inside)
    _, oi, oj, inside = best

    # Map lattice indices -> matrix positions; detect duplicates.
    slot = {}
    extras = []
    for k in np.argsort(resid):                       # best-fitting first
        c = acc[k]
        key = (int(idx[k, 0]), int(idx[k, 1]))
        if not inside[k]:
            c["grid_flag"] = "outside the expected matrix"
            extras.append(c)
        elif key in slot:
            c["grid_flag"] = "second indent at the same grid position"
            extras.append(c)
        else:
            slot[key] = c
            c["grid_resid_px"] = float(resid[k])

    # Build every node of the matrix, with sample coordinates for labelling.
    nodes = []
    for i in range(oi, oi + n_i):
        for j in range(oj, oj + n_j):
            pos = o + i * e1 + j * e2
            nodes.append({"li": i, "lj": j, "ideal_px": pos,
                          "cand": slot.get((i, j)),
                          "xy_px": to_sample_coords_px(pos, axes)})
    # Column = line of `rows` indents. In option A that is constant j.
    col_key, row_key = ("lj", "li") if use_A else ("li", "lj")
    col_ids = sorted({n[col_key] for n in nodes},
                     key=lambda c: np.mean([n["xy_px"][0] for n in nodes if n[col_key] == c]))
    row_ids = sorted({n[row_key] for n in nodes},
                     key=lambda r: np.mean([n["xy_px"][1] for n in nodes if n[row_key] == r]))
    for n in nodes:
        n["col"] = col_ids.index(n[col_key]) + 1
        n["row"] = row_ids.index(n[row_key]) + 1
        if n["cand"] is not None:
            n["cand"]["row"], n["cand"]["col"] = n["row"], n["col"]

    # Diagnostics.
    col_vec, row_vec = (e1, e2) if use_A else (e2, e1)   # along a column / a row
    sp_col = np.linalg.norm(col_vec) / ppm               # spacing between rows
    sp_row = np.linalg.norm(row_vec) / ppm               # spacing between columns
    cosang = abs(np.dot(e1, e2)) / (np.linalg.norm(e1) * np.linalg.norm(e2))
    skew = 90.0 - math.degrees(math.acos(min(1.0, cosang)))
    gx = np.dot(row_vec, axes["x_unit"]); gy = np.dot(row_vec, axes["y_unit"])
    grid_rot = math.degrees(math.atan2(gy, gx))
    grid_rot = (grid_rot + 90) % 180 - 90
    missing = [n for n in nodes if n["cand"] is None]
    found = len(nodes) - len(missing)
    rs = f"{sp_col * 1000:.1f} µm" if rows > 1 else "n/a"
    cs = f"{sp_row * 1000:.1f} µm" if cols > 1 else "n/a"
    log.append(f"Grid: {rows} rows x {cols} columns; row spacing {rs}, column spacing {cs}")
    log.append(f"Grid rotation relative to the sample X axis: {grid_rot:.2f} deg; "
               f"grid skew (deviation from square): {skew:.2f} deg")
    used = [c for c in slot.values()]
    if used:
        r_um = np.array([c["grid_resid_px"] for c in used]) / ppm * 1000
        log.append(f"Distance of indents from their ideal grid position: median "
                   f"{np.median(r_um):.1f} µm, max {r_um.max():.1f} µm (columns indented "
                   f"with a small offset from each other show up here; only the "
                   f"assignment to rows/columns uses the grid, coordinates are measured)")
        warn_px = GRID_OFFSET_WARN_FRACTION * min(np.linalg.norm(e1), np.linalg.norm(e2))
        for c in used:
            if c["grid_resid_px"] > warn_px:
                log.append(f"WARNING: indent at row {c['row']}, col {c['col']} is "
                           f"{c['grid_resid_px'] / ppm * 1000:.1f} µm from its ideal grid "
                           f"position. Check it in the QA image.")
    log.append(f"Detected vs expected: {found} of {rows * cols} matrix positions filled; "
               f"{len(missing)} missing; {len(extras)} extra (not on the matrix)")
    return {"nodes": nodes, "extras": extras, "missing": missing,
            "mismatch": bool(missing or extras), "found": found,
            "row_spacing_mm": sp_col, "col_spacing_mm": sp_row}


def draw_grid_overlay(preview, scale, grid):
    """Preview with found indents (green), missing positions (magenta X) and
    extra indents (orange)."""
    out = preview.copy()
    t = max(2, int(round(max(out.shape[:2]) / 900)))
    for n in grid["nodes"]:
        p = tuple(int(round(v * scale)) for v in n["ideal_px"])
        if n["cand"] is None:
            cv2.drawMarker(out, p, (255, 0, 255), cv2.MARKER_TILTED_CROSS, 8 * t, t + 1)
            cv2.putText(out, f"R{n['row']}C{n['col']} missing", (p[0] + 5 * t, p[1]),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.25 * t, (255, 0, 255), max(1, t // 2))
        else:
            cv2.circle(out, p, 4 * t, (0, 200, 0), t)
    for c in grid["extras"]:
        p = tuple(int(round(v * scale)) for v in c["centroid_px"])
        cv2.circle(out, p, 6 * t, (0, 140, 255), t + 1)
        cv2.putText(out, "extra", (p[0] + 7 * t, p[1]), cv2.FONT_HERSHEY_SIMPLEX,
                    0.25 * t, (0, 140, 255), max(1, t // 2))
    return out




# =============================================================================
#                STAGE 6: DIAGONAL MEASUREMENT AND HARDNESS
# =============================================================================
def _bilinear(img, xs, ys):
    """Sample an image at fractional pixel positions (bilinear interpolation)."""
    h, w = img.shape
    xs = np.clip(xs, 0, w - 1.001); ys = np.clip(ys, 0, h - 1.001)
    x0 = np.floor(xs).astype(int); y0 = np.floor(ys).astype(int)
    fx = xs - x0; fy = ys - y0
    # Read only the 4 neighbouring pixels of each sample point (converting the
    # whole image here would copy hundreds of MB on every call).
    a = img[y0, x0].astype(np.float64); b = img[y0, x0 + 1].astype(np.float64)
    c = img[y0 + 1, x0].astype(np.float64); d = img[y0 + 1, x0 + 1].astype(np.float64)
    return (a * (1 - fx) * (1 - fy) + b * fx * (1 - fy) +
            c * (1 - fx) * fy + d * fx * fy)


def _corner_diagonals(contour):
    """
    If the convex outline simplifies to a clean 4-corner diamond, return the
    angle (degrees) of one of its diagonals; otherwise None. Used only to
    learn the indenter orientation from the cleanest indents.
    """
    hull = cv2.convexHull(contour)
    peri = cv2.arcLength(hull, True)
    poly = cv2.approxPolyDP(hull, POLY_EPSILON_FRAC * peri, True).reshape(-1, 2).astype(float)
    if len(poly) != 4:
        return None
    a, b = poly[2] - poly[0], poly[3] - poly[1]
    la, lb = np.linalg.norm(a), np.linalg.norm(b)
    if la == 0 or lb == 0:
        return None
    if abs(np.dot(a, b)) / (la * lb) > 0.2 or abs(la - lb) / max(la, lb) > 0.15:
        return None                      # not square enough to trust
    return math.degrees(math.atan2(a[1], a[0]))


def estimate_indenter_angle(cands, log):
    """
    Every indent in one image was made by the same indenter at the same
    orientation, so its diagonals point the same way everywhere. Learn that
    angle from the cleanest indents (4-fold symmetric average: a diagonal at
    0 deg is the same as one at 90 deg). Returns degrees in [0, 90).
    """
    angles = [a for a in (_corner_diagonals(c["contour"]) for c in cands) if a is not None]
    if not angles:
        log.append("WARNING: no clean diamond outline found to learn the indenter "
                   "orientation; assuming diagonals at 45 deg to the image axes.")
        return 45.0, 0
    four = np.radians(4 * np.array(angles))
    theta = math.degrees(math.atan2(np.sin(four).sum(), np.cos(four).sum())) / 4 % 90
    spread = [min(abs(a - theta) % 90, 90 - abs(a - theta) % 90) for a in angles]
    log.append(f"Indenter diagonal orientation: {theta:.2f} deg and {theta + 90:.2f} deg "
               f"to the image x axis (from {len(angles)} clean indents; spread "
               f"{np.median(spread):.2f} deg median)")
    return theta, len(angles)


def _profile(norm, c, w, s):
    """Mean brightness along c + s*w, averaged across a thin strip."""
    nrm = np.array([-w[1], w[0]])
    offs = np.arange(-TIP_PROFILE_HALF_WIDTH_PX, TIP_PROFILE_HALF_WIDTH_PX + 1)
    prof = np.zeros(len(s))
    for o in offs:
        pts = c + np.outer(s, w) + o * nrm
        prof += _bilinear(norm, pts[:, 0], pts[:, 1])
    return prof / len(offs)


def _edge_distance(norm, c, w, h_ref):
    """
    Distance from centre c along direction w to the outer edge of the dark
    diamond, with sub-pixel precision. The edge is where the brightness first
    rises above  dark + TIP_EDGE_LEVEL x (background - dark), with dark taken
    from the inner part of the indent and background = 128 (the normalised
    background level from Stage 3). Returns (distance, success).
    """
    step = 0.25
    s = np.arange(0, TIP_SEARCH_EXTEND * h_ref, step)
    prof = _profile(norm, c, w, s)
    inner = prof[s <= 0.4 * h_ref]
    dark = float(np.median(inner)) if len(inner) else float(prof[0])
    bg = 128.0
    if bg - dark < 15:
        return 0.0, False
    level = dark + TIP_EDGE_LEVEL * (bg - dark)
    start = max(1, int(0.25 * h_ref / step))
    for k in range(start, len(s)):
        if prof[k - 1] < level <= prof[k]:
            f = (level - prof[k - 1]) / (prof[k] - prof[k - 1])
            return s[k - 1] + f * step, True
    return float(s[-1]), False


def _deepest_point(contour):
    """The point deepest inside the outline (largest distance to its edge).
    Unlike the centroid, this is not pulled sideways by an attached pore."""
    x, y, w, h = cv2.boundingRect(contour)
    m = np.zeros((h + 2, w + 2), np.uint8)
    cv2.drawContours(m, [contour - [x - 1, y - 1]], -1, 255, cv2.FILLED)
    dt = cv2.distanceTransform(m, cv2.DIST_L2, 5)
    iy, ix = np.unravel_index(np.argmax(dt), dt.shape)
    return np.array([x - 1 + ix, y - 1 + iy], np.float64)


def measure_indent(cand, norm, ppm, load_kgf, theta_deg, h_ref):
    """
    Measure both diagonals of one indent and compute HV.

    1. Start at the deepest point inside the dark outline.
    2. Along the four diagonal directions (indenter orientation theta and
       theta + 90 deg, both ways), find the edge of the dark diamond from a
       brightness profile (sub-pixel).
    3. Move the centre to the midpoint of the tips and repeat once, so both
       halves of each diagonal are measured from the true centre.
    d1, d2 = tip-to-tip distances; valid at any rotation.
    """
    t = math.radians(theta_deg)
    dirs = [np.array([math.cos(t), math.sin(t)]),
            np.array([-math.sin(t), math.cos(t)])]
    c = _deepest_point(cand["contour"])
    first_halves = None
    ok = 0
    for it in range(3):
        halves, ok = [], 0
        for w in dirs:
            dp, g1 = _edge_distance(norm, c, w, h_ref)
            dm, g2 = _edge_distance(norm, c, -w, h_ref)
            halves.append((dp, dm)); ok += g1 + g2
        if first_halves is None:
            first_halves = halves
        shift = sum(((dp - dm) / 2) * w for (dp, dm), w in zip(halves, dirs))
        c = c + shift
        if np.linalg.norm(shift) < 0.05:
            break
    tips = [(c - dm * w, c + dp * w) for (dp, dm), w in zip(halves, dirs)]
    d1 = float(sum(halves[0])); d2 = float(sum(halves[1]))
    # Half-diagonal check from the starting point (a pore at one tip makes
    # that half much longer than the other).
    half_flags = []
    for k, (dp, dm) in enumerate(first_halves):
        if min(dp, dm) > 0 and abs(dp - dm) / min(dp, dm) * 100 > HALF_DIAGONAL_WARN_PCT:
            half_flags.append(f"d{k + 1}")
    d_mm = (d1 + d2) / 2 / ppm
    hv = 1.8544 * load_kgf / d_mm ** 2 if d_mm > 0 else float("nan")
    asym = abs(d1 - d2) / ((d1 + d2) / 2) * 100 if d1 + d2 > 0 else 0.0
    cand.update({"tips": tips, "d1_px": d1, "d2_px": d2,
                 "d1_um": d1 / ppm * 1000, "d2_um": d2 / ppm * 1000,
                 "d_um": d_mm * 1000, "HV": hv, "asym_pct": asym,
                 "centre_px": c, "method": "profile", "tips_refined": ok,
                 "half_flags": half_flags})
    return cand


def run_stage6(det, grid, cal, load_kgf, log=None):
    """Measure every indent that will be reported."""
    log = log if log is not None else []
    ppm = cal["px_per_mm"]
    to_measure = [n["cand"] for n in grid["nodes"] if n["cand"] is not None]
    if grid["choice"] in ("continue", "blanks"):
        to_measure += grid["extras"]
    theta, _ = estimate_indenter_angle(to_measure, log)
    h_ref = math.sqrt(2 * det["ref_area_px"]) / 2          # typical half-diagonal
    for c in to_measure:
        measure_indent(c, det["norm"], ppm, load_kgf, theta, h_ref)
        c["theta_deg"], c["h_ref"] = theta, h_ref
        c["profile_tips"] = [(a.copy(), b.copy()) for a, b in c["tips"]]
        try:                    # candidates + descriptors for the corner assistant
            c["corner_feats"] = corner_features(c, det["norm"], theta, h_ref)
        except Exception:
            c["corner_feats"] = None
    cfg = assistant_config()
    model = load_assistant_model() if cfg.get("enabled") else None
    if model is not None and model.get("chosen") not in (None, "none"):
        n_ap = sum(apply_assistant(c, model, ppm, load_kgf) for c in to_measure)
        n_fl = sum(1 for c in to_measure if c.get("assist_flags"))
        log.append(f"CORNER ASSISTANT version {model['version']} ({model['chosen']}, trained on "
                   f"{model['n_indents']} indents from {model['n_images']} images) applied to "
                   f"{n_ap} indents; {n_fl} with unsure corners flagged.")
    else:
        log.append("Corner assistant: off (profile method only).")
    if to_measure:
        hv = np.array([c["HV"] for c in to_measure])
        d = np.array([c["d_um"] for c in to_measure])
        log.append(f"Measured {len(to_measure)} indents at {load_kgf:g} kgf: mean diagonal "
                   f"{d.mean():.1f} µm (range {d.min():.1f}-{d.max():.1f}); HV mean "
                   f"{hv.mean():.1f}, SD {hv.std(ddof=1) if len(hv) > 1 else 0:.1f}, "
                   f"range {hv.min():.1f}-{hv.max():.1f}")
        log.append(f"Tip placement: TIP_EDGE_LEVEL = {TIP_EDGE_LEVEL} "
                   f"(0.5 = half-way between indent darkness and background)")
        for c in to_measure:
            if c["asym_pct"] > ASYMMETRY_WARN_PCT:
                log.append(f"FLAG: asymmetric indent at row {c.get('row', '?')}, col "
                           f"{c.get('col', '?')}: d1 {c['d1_um']:.1f} µm vs d2 "
                           f"{c['d2_um']:.1f} µm ({c['asym_pct']:.1f} % difference)")
            if c["tips_refined"] < 4:
                log.append(f"FLAG: {4 - c['tips_refined']} tip(s) of the indent at row "
                           f"{c.get('row', '?')}, col {c.get('col', '?')} had no clear "
                           f"edge. Check it in the QA image.")
            if c.get("assist_flags"):
                log.append(f"FLAG: indent at row {c.get('row', '?')}, col {c.get('col', '?')}: "
                           + "; ".join(c["assist_flags"]))
            if c["half_flags"]:
                log.append(f"FLAG: indent at row {c.get('row', '?')}, col {c.get('col', '?')}: "
                           f"the two halves of {' and '.join(c['half_flags'])} differ by more "
                           f"than {HALF_DIAGONAL_WARN_PCT:.0f} % (possibly a pore at a tip). "
                           f"Check it in the QA image.")
    return to_measure


# =============================================================================
#           STAGE 7: COORDINATES AND OUTPUT FILES (CSV, LOG, QA IMAGE)
# =============================================================================
def sample_xy_mm(point_px, axes, ppm):
    """Image pixel position -> (X_mm, Y_mm) in the sample coordinate system:
    translate to the origin, project onto the sample axes, scale to mm."""
    x_px, y_px = to_sample_coords_px(point_px, axes)
    return x_px / ppm, y_px / ppm


def build_results(grid, measured, axes, ppm):
    """One result row per reported indent (and per blank, if chosen)."""
    rows = []
    for c in measured:
        x, y = sample_xy_mm(c["centre_px"], axes, ppm)
        c["X_mm"], c["Y_mm"] = x, y
        rows.append({"X_mm": x, "Y_mm": y, "HV": c["HV"], "cand": c})
    if grid["choice"] == "blanks":
        for n in grid["missing"]:
            x, y = sample_xy_mm(n["ideal_px"], axes, ppm)
            rows.append({"X_mm": x, "Y_mm": y, "HV": None, "cand": None, "node": n})
    def order(r):
        src = r["cand"] if r["cand"] is not None else r["node"]
        return (src.get("col", 999), src.get("row", 999), r["X_mm"], r["Y_mm"])
    rows.sort(key=order)
    return rows


def csv_text(results):
    """Results as CSV text: three columns, ready for Excel."""
    f = io.StringIO()
    w = csv.writer(f)
    w.writerow(["X_mm", "Y_mm", "HV"])
    for r in results:
        w.writerow([f"{r['X_mm']:.3f}", f"{r['Y_mm']:.3f}",
                    "" if r["HV"] is None else f"{r['HV']:.1f}"])
    return f.getvalue()


def write_csv(path, results):
    """Three columns, comma-separated, ready to open in or paste into Excel."""
    STORAGE.write_text(path, csv_text(results), newline="")


def results_tables(grid, results, rows, cols):
    """Text tables for the log: one line per indent (tab-separated, pastes
    into Excel) and an HV matrix laid out like the sample (top row first)."""
    lines = ["", "PER-INDENT RESULTS (tab-separated; row 1 = bottom, col 1 = left)",
             "No\tRow\tCol\tX_mm\tY_mm\td1_um\td2_um\td_um\tHV\tAsym_%\tNote"]
    for k, r in enumerate(results, 1):
        c = r["cand"]
        if c is None:
            n = r["node"]
            lines.append(f"{k}\t{n['row']}\t{n['col']}\t{r['X_mm']:.3f}\t{r['Y_mm']:.3f}"
                         f"\t\t\t\t\t\tMISSING (blank)")
            continue
        note = c.get("grid_flag", "")
        if c["asym_pct"] > ASYMMETRY_WARN_PCT:
            note = (note + "; " if note else "") + "asymmetric"
        if c.get("half_flags"):
            note = (note + "; " if note else "") + "uneven halves " + "/".join(c["half_flags"])
        if c.get("status") in ("user_accepted", "user_added"):
            note = (note + "; " if note else "") + f"manual ({c['status']})"
        lines.append(f"{k}\t{c.get('row', '')}\t{c.get('col', '')}\t{r['X_mm']:.3f}"
                     f"\t{r['Y_mm']:.3f}\t{c['d1_um']:.1f}\t{c['d2_um']:.1f}\t{c['d_um']:.1f}"
                     f"\t{c['HV']:.1f}\t{c['asym_pct']:.1f}\t{note}")
    lines += ["", "HV MATRIX (as seen on the sample: top row first, columns left to right)",
              "Row\t" + "\t".join(f"C{j}" for j in range(1, cols + 1))]
    table = {(n["row"], n["col"]): n for n in grid["nodes"]}
    for i in range(rows, 0, -1):
        cells = []
        for j in range(1, cols + 1):
            n = table.get((i, j))
            cells.append(f"{n['cand']['HV']:.1f}" if n and n["cand"] is not None
                         and "HV" in n["cand"] else "")
        lines.append(f"R{i}\t" + "\t".join(cells))
    return lines


def draw_qa_image(full, axes, cands, grid, measured, ppm):
    """
    Annotated quality-check image: sample axes and origin, every reported
    indent outlined with its diagonals, number, HV and d1/d2, rejected
    candidates faint red, missing positions as magenta X.
    """
    H, W = full.shape[:2]
    q = min(1.0, QA_MAX_SIDE / max(H, W))
    img = cv2.resize(full, (int(W * q), int(H * q)), interpolation=cv2.INTER_AREA) \
        if q < 1 else full.copy()
    P = lambda p: (int(round(p[0] * q)), int(round(p[1] * q)))
    d_med = float(np.median([(c["d1_px"] + c["d2_px"]) / 2 for c in measured])) \
        if measured else 50.0
    ds = d_med * q                                   # indent size in QA pixels
    fs = max(0.35, ds / 90)                          # font scale
    th = max(1, int(round(ds / 60)))

    # Rejected candidates, faint.
    layer = img.copy()
    for c in cands:
        if colour_class(c) == "red":
            cnt = np.round(c["contour"].reshape(-1, 2) * q).astype(np.int32)
            cv2.polylines(layer, [cnt], True, (40, 40, 230), max(1, th // 2), cv2.LINE_AA)
    img = cv2.addWeighted(layer, 0.4, img, 0.6, 0)

    # Axes and origin.
    o = axes["origin_px"]
    L = 0.2 * max(H, W)
    for vec, col, name in ((axes["x_unit"], (0, 0, 255), "X"), (axes["y_unit"], (0, 180, 0), "Y")):
        end = o + vec * L
        cv2.arrowedLine(img, P(o), P(end), col, 2 * th + 1, cv2.LINE_AA, tipLength=0.04)
        cv2.putText(img, name, P(end + vec * 20 / q), cv2.FONT_HERSHEY_SIMPLEX, 2 * fs, col,
                    2 * th, cv2.LINE_AA)
    cv2.circle(img, P(o), 4 * th + 3, (255, 0, 255), -1)
    cv2.putText(img, "(0,0)", (P(o)[0] + 8 * th, P(o)[1] - 8 * th), cv2.FONT_HERSHEY_SIMPLEX,
                1.5 * fs, (255, 0, 255), 2 * th, cv2.LINE_AA)

    def text(img, s, org, col):
        (tw, tht), bl = cv2.getTextSize(s, cv2.FONT_HERSHEY_SIMPLEX, fs, th)
        x0, y0 = org
        cv2.rectangle(img, (x0 - 3, y0 - tht - 4), (x0 + tw + 3, y0 + bl + 2), (255, 255, 255), -1)
        cv2.putText(img, s, org, cv2.FONT_HERSHEY_SIMPLEX, fs, col, th, cv2.LINE_AA)

    for k, c in enumerate(measured, 1):
        cnt = np.round(c["contour"].reshape(-1, 2) * q).astype(np.int32)
        col = (0, 170, 0) if not c.get("grid_flag") else (0, 140, 255)
        cv2.polylines(img, [cnt], True, col, th, cv2.LINE_AA)
        for a, b in c["tips"]:
            cv2.line(img, P(a), P(b), (255, 160, 0), th, cv2.LINE_AA)
            for t in (a, b):
                cv2.circle(img, P(t), th + 1, (0, 0, 255), -1)
        x = int(max(cnt[:, 0])) + int(0.3 * ds)
        y = int(c["centre_px"][1] * q)
        label = c.get("label", str(k))
        text(img, f"#{label}  HV {c['HV']:.1f}" + ("  (edited)" if c.get("edited") else ""),
             (x, y - int(6 * fs)), (150, 70, 0) if c.get("edited") else (0, 90, 0))
        text(img, f"{c['d1_um']:.1f} / {c['d2_um']:.1f} um", (x, y + int(34 * fs)), (120, 60, 0))
    for n in grid["missing"]:
        p = P(n["ideal_px"])
        cv2.drawMarker(img, p, (255, 0, 255), cv2.MARKER_TILTED_CROSS, int(ds), 2 * th)
        text(img, f"R{n['row']}C{n['col']} missing", (p[0] + int(0.6 * ds), p[1]), (180, 0, 180))
    return img


def run_stage7(image_path, inputs, full, axes, cal, det, grid, measured, log):
    """Coordinates, then write the CSV, the log and the QA image."""
    ppm = cal["px_per_mm"]
    rows, cols = inputs["rows"], inputs["cols"]
    results = build_results(grid, measured, axes, ppm)
    for k, r in enumerate(results, 1):
        if r["cand"] is not None:
            r["cand"]["label"] = str(k)
    base = os.path.splitext(image_path)[0]
    paths = {"csv": base + "_HV_results.csv", "log": base + "_HV_log.txt",
             "qa": base + "_HV_QA.jpg"}
    write_csv(paths["csv"], results)
    qa = draw_qa_image(full, axes, det["candidates"], grid, measured, ppm)
    STORAGE.write_bytes(paths["qa"], encode_image(qa, ".jpg", [cv2.IMWRITE_JPEG_QUALITY,
                                                                QA_JPEG_QUALITY]))
    n_hv = sum(r["HV"] is not None for r in results)
    n_blank = len(results) - n_hv
    log.append(f"Coordinates: centre of each indent (intersection of its diagonals), "
               f"relative to the origin, along the sample X/Y axes.")
    log.extend(results_tables(grid, results, rows, cols))
    log.append("")
    log.append(f"OUTPUT: {len(results)} rows written ({n_hv} with HV"
               + (f", {n_blank} blank" if n_blank else "") + ")")
    for k in ("csv", "qa", "log"):
        log.append(f"   {paths[k]}")
    STORAGE.write_text(paths["log"], "\n".join(log) + "\n")
    return paths, n_hv, n_blank, results


# =============================================================================
#                 RESULTS WINDOW (coloured table, export, copy)
# =============================================================================
def hv_colour(v, lo, hi):
    """Green (lowest HV) to yellow (highest HV), like an Excel 2-colour scale."""
    green, yellow = (99, 190, 123), (255, 235, 132)
    f = 0.5 if hi <= lo else (v - lo) / (hi - lo)
    r, g, b = (int(round(a + (b_ - a) * f)) for a, b_ in zip(green, yellow))
    return f"#{r:02x}{g:02x}{b:02x}"


# =============================================================================
#            COLOUR MAP WINDOW (interpolated hardness over the image)
# =============================================================================
HV_GREEN = np.array([99, 190, 123], np.float64)     # RGB, lowest HV
HV_YELLOW = np.array([255, 235, 132], np.float64)   # RGB, highest HV


def hv_rgb_array(values, lo, hi):
    """Vectorised green -> yellow colours (RGB uint8) for an array of HV."""
    f = np.clip((values - lo) / (hi - lo if hi > lo else 1.0), 0, 1)[..., None]
    return np.round(HV_GREEN + (HV_YELLOW - HV_GREEN) * f).astype(np.uint8)


class _LinearInterp:
    """
    Piecewise-linear surface over triangles between the indents.

    With extrapolate=True, a point P outside the indents is projected onto
    the nearest edge of the measured area (point B, between indents a and b)
    and continues outward with the local slope there:
        value = surface(B) + slope(B) . (P - B)
    surface(B) is exact (the surface is linear along that edge). The slope
    at each edge indent is a distance-weighted least-squares plane through
    ALL indents (weights 1 / (d^2 + s^2), s = typical indent spacing), and
    is blended linearly along the edge. This is stable even when a column of
    indents is almost collinear, and continuous at the edge.
    """

    def __init__(self, pts, hv, extrapolate):
        from scipy.spatial import Delaunay
        from scipy.interpolate import LinearNDInterpolator
        tri = Delaunay(pts)
        self.lin = LinearNDInterpolator(tri, hv)
        self.extrapolate = extrapolate
        if not extrapolate:
            return
        S = tri.simplices
        edges = set()
        for si, nb in enumerate(tri.neighbors):
            for k in range(3):
                if nb[k] == -1:                          # edge on the outside
                    i, j = sorted(int(S[si][m]) for m in range(3) if m != k)
                    edges.add((i, j))
        self.edges = np.array(sorted(edges))
        D = np.linalg.norm(pts[:, None] - pts[None], axis=2)
        np.fill_diagonal(D, np.inf)
        s = float(np.median(D.min(axis=1)))              # typical spacing
        A = np.column_stack([pts, np.ones(len(pts))])
        g_all = np.linalg.lstsq(A, hv, rcond=None)[0][:2]
        self.grad = np.zeros((len(pts), 2))
        for i in np.unique(self.edges):
            w = np.sqrt(1.0 / (np.sum((pts - pts[i]) ** 2, axis=1) + s * s))
            sol, _, rank, _ = np.linalg.lstsq(A * w[:, None], hv * w, rcond=None)
            self.grad[i] = sol[:2] if rank == 3 else g_all
        self.pts, self.hv = pts, hv

    def __call__(self, X, Y):
        X, Y = np.broadcast_arrays(np.asarray(X, float), np.asarray(Y, float))
        shape = X.shape
        x, y = X.ravel(), Y.ravel()
        v = np.asarray(self.lin(x, y), float)
        out = np.isnan(v)
        if self.extrapolate and out.any():
            P = np.column_stack([x[out], y[out]])
            best_d = np.full(len(P), np.inf)
            best_v = np.zeros(len(P))
            for i, j in self.edges:                      # nearest outside edge
                a, b = self.pts[i], self.pts[j]
                ab = b - a
                t = np.clip(((P - a) @ ab) / max(ab @ ab, 1e-12), 0, 1)
                B = a + t[:, None] * ab
                d = np.sum((P - B) ** 2, axis=1)
                g = (1 - t)[:, None] * self.grad[i] + t[:, None] * self.grad[j]
                val = (1 - t) * self.hv[i] + t * self.hv[j] + np.sum(g * (P - B), axis=1)
                better = d < best_d
                best_d[better], best_v[better] = d[better], val[better]
            v[out] = best_v
        return v.reshape(shape)


class _SplineInterp:
    """
    Smooth thin-plate-spline surface through every indent (exact at the
    indents). It extends naturally beyond them, levelling off to a gentle
    linear trend far away. Without extrapolation it is cut off outside the
    area enclosed by the indents.
    """

    def __init__(self, pts, hv, extrapolate):
        from scipy.interpolate import RBFInterpolator
        from scipy.spatial import Delaunay
        self.rbf = RBFInterpolator(pts, hv, kernel="thin_plate_spline")
        self.tri = None if extrapolate else Delaunay(pts)

    def __call__(self, X, Y):
        X, Y = np.broadcast_arrays(np.asarray(X, float), np.asarray(Y, float))
        P = np.column_stack([X.ravel(), Y.ravel()])
        v = np.empty(len(P))
        for k in range(0, len(P), 200_000):                # limit memory use
            v[k:k + 200_000] = self.rbf(P[k:k + 200_000])
        if self.tri is not None:
            v[self.tri.find_simplex(P) < 0] = np.nan
        return v.reshape(X.shape)


def make_interpolator(points_xy, hv, method, extrapolate=False):
    """
    Interpolator in sample coordinates (mm), called as f(X, Y).
      'linear' : piecewise-linear between indents (inside the indent area it
                 never exceeds the measured range).
      'cubic'  : smooth thin-plate spline through the indents.
    extrapolate=False -> NaN outside the area enclosed by the indents.
    extrapolate=True  -> values continue to the sample edges following the
                         chosen method's trend (estimates, not measurements).
    """
    try:
        from scipy.spatial import Delaunay
        import scipy.interpolate  # noqa: F401
    except ImportError:
        raise RuntimeError("The colour map needs the 'scipy' library. Install it with:\n"
                           "py -m pip install scipy")
    pts = np.asarray(points_xy, float); hv = np.asarray(hv, float)
    try:
        Delaunay(pts)
    except Exception:
        raise RuntimeError("A colour map needs indents spread over an area (at least "
                           "2 rows and 2 columns); a single line of indents cannot be "
                           "interpolated into a map.")
    if method == "cubic":
        return _SplineInterp(pts, hv, extrapolate)
    return _LinearInterp(pts, hv, extrapolate)


def sample_outline_mm(axes, ppm):
    """The sample's outline as a polygon in sample coordinates (mm)."""
    key = ("outline_mm", round(ppm, 6))
    if key in axes:
        return axes[key]
    cs, _ = cv2.findContours(axes["sample_mask"], cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    c = max(cs, key=cv2.contourArea)
    c = cv2.approxPolyDP(c, 0.002 * ppm, True).reshape(-1, 2).astype(float)   # ~2 µm
    rel = c - axes["origin_px"]
    poly = np.column_stack([rel @ axes["x_unit"], rel @ axes["y_unit"]]) / ppm
    axes[key] = poly
    return poly


def sample_outlines_mm(axes, ppm):
    """All sample outlines (mm): several for a stitched layout, else one."""
    if "outline_polys" in axes:
        return list(axes["outline_polys"])
    return [sample_outline_mm(axes, ppm)]


def polygon_grid_mask(poly, xs, ys):
    """True for grid points (xs[ix], ys[iy]) inside the polygon (mm)."""
    rx = (len(xs) - 1) / max(xs[-1] - xs[0], 1e-12) if len(xs) > 1 else 1.0
    ry = (len(ys) - 1) / max(ys[-1] - ys[0], 1e-12) if len(ys) > 1 else 1.0
    p = np.column_stack([(poly[:, 0] - xs[0]) * rx, (poly[:, 1] - ys[0]) * ry])
    m = np.zeros((len(ys), len(xs)), np.uint8)
    cv2.fillPoly(m, [np.round(p * 16).astype(np.int32)], 1, cv2.LINE_8, 4)
    return m.astype(bool)


# =============================================================================
#              3D MODEL WINDOW (hardness relief, STL export)
# =============================================================================
# The model is a closed, printable solid:
#   top surface : z = (HV + base offset) x vertical scale, over the area of
#                 the indent matrix (X, Y in mm in sample coordinates)
#   walls+base  : vertical walls down to z = 0 and a flat bottom
# It is drawn with an orthographic (no perspective) software renderer, so
# no OpenGL or extra libraries are needed and it works in the packaged .exe.

def build_height_grid(results, res_per_mm, method, extent=None, extrapolate=False):
    """
    Interpolated HV on a regular grid covering the indent matrix's bounding
    box. Corner cells outside the area enclosed by the indents (staggered
    columns) are filled with the nearest interpolated value, so the model is
    a full rectangle. Returns xs, ys, HV[iy, ix], filled_mask.
    """
    from scipy.interpolate import NearestNDInterpolator
    meas = [r for r in results if r["HV"] is not None]
    pts = np.array([[r["X_mm"], r["Y_mm"]] for r in meas], np.float64)
    hv = np.array([r["HV"] for r in meas], np.float64)
    interp = make_interpolator(pts, hv, method, extrapolate=extrapolate)
    if extrapolate and extent is not None:
        x0, x1, y0, y1 = extent                  # the sample's bounding rectangle
    else:
        x0, x1 = pts[:, 0].min(), pts[:, 0].max()
        y0, y1 = pts[:, 1].min(), pts[:, 1].max()
    nx = max(2, int(math.floor((x1 - x0) * res_per_mm + 1e-9)) + 1)
    ny = max(2, int(math.floor((y1 - y0) * res_per_mm + 1e-9)) + 1)
    xs = np.linspace(x0, x1, nx)
    ys = np.linspace(y0, y1, ny)
    GX, GY = np.meshgrid(xs, ys)
    Z = interp(GX, GY)
    missing = np.isnan(Z)
    if missing.any():
        good = ~missing
        nn = NearestNDInterpolator(np.column_stack([GX[good], GY[good]]), Z[good])
        Z[missing] = nn(GX[missing], GY[missing])
    return xs, ys, Z, missing


def heightfield_mesh(xs, ys, top):
    """
    Closed triangle mesh (watertight, outward-facing) of a height field.
    top[iy, ix] = surface height (mm) at (xs[ix], ys[iy]); bottom at z = 0.
    Returns (tris, kind): tris (N, 3, 3) float64 vertices in mm, listed
    counter-clockwise seen from outside; kind = 0 top, 1 wall, 2 bottom.
    """
    nx, ny = len(xs), len(ys)
    X, Y = np.meshgrid(xs, ys)
    T = np.dstack([X, Y, top])                       # top vertices
    B = np.dstack([X, Y, np.zeros_like(top)])        # bottom vertices
    out, kind = [], []

    def cells(V):
        return V[:-1, :-1], V[:-1, 1:], V[1:, :-1], V[1:, 1:]   # v00 v10 v01 v11
    v00, v10, v01, v11 = cells(T)
    for tri in ((v00, v10, v11), (v00, v11, v01)):              # CCW from above
        out.append(np.stack(tri, axis=2).reshape(-1, 3, 3)); kind.append(0)
    b00, b10, b01, b11 = cells(B)
    for tri in ((b00, b11, b10), (b00, b01, b11)):              # CCW from below
        out.append(np.stack(tri, axis=2).reshape(-1, 3, 3)); kind.append(2)

    def wall(top_line, bot_line, flip):
        a, b = top_line[:-1], top_line[1:]
        a0, b0 = bot_line[:-1], bot_line[1:]
        t1 = (a0, b, b0) if flip else (a0, b0, b)
        t2 = (a0, a, b) if flip else (a0, b, a)
        for t in (t1, t2):
            out.append(np.stack(t, axis=1)); kind.append(1)
    wall(T[0, :], B[0, :], False)          # front  (y = min, faces -Y)
    wall(T[-1, :], B[-1, :], True)         # back   (y = max, faces +Y)
    wall(T[:, 0], B[:, 0], True)           # left   (x = min, faces -X)
    wall(T[:, -1], B[:, -1], False)        # right  (x = max, faces +X)
    kinds = np.concatenate([np.full(len(o), k) for o, k in zip(out, kind)])
    return np.concatenate(out).astype(np.float64), kinds


def write_binary_stl(path, tris, name="hardness_model"):
    """Standard binary STL (millimetres). Normals from the vertex order."""
    tris = np.asarray(tris, np.float32)
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n = np.where(ln > 0, n / np.maximum(ln, 1e-30), 0).astype(np.float32)
    rec = np.zeros(len(tris), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["n"], rec["v"] = n, tris
    header = (f"{name} - Vickers HV relief, units mm").encode("ascii", "replace")[:80]
    STORAGE.write_bytes(path, stl_bytes_from_parts(header, len(tris), rec))


def stl_bytes_from_parts(header, n, rec):
    return header.ljust(80, b" ") + np.uint32(n).tobytes() + rec.tobytes()


def _rot(azim_deg, elev_deg):
    """World -> camera rotation. elev 0 = looking straight down (top view),
    elev -90 = front view. Camera x = right, y = up, z = toward the viewer."""
    a, e = math.radians(azim_deg), math.radians(elev_deg)
    Rz = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    Rx = np.array([[1, 0, 0], [0, math.cos(e), -math.sin(e)], [0, math.sin(e), math.cos(e)]])
    return Rx @ Rz


# Orientation frame shown by the view cube (the "viewer frame"):
#   X' = sample X (to the right), Z' = sample Y (normal to the back face of
#   the relief), Y' = -height (so the frame is right-handed).
# Columns of VIEWER_FRAME are X', Y', Z' expressed in model coordinates
# (model: X = sample X, Y = sample Y, Z = height; this is also the STL frame).
VIEWER_FRAME = np.array([[1.0, 0.0, 0.0],
                         [0.0, 0.0, 1.0],
                         [0.0, -1.0, 0.0]])

# Named views (azimuth, elevation) for the view cube and the buttons.
VIEWS = {"TOP": (0, 0), "BOTTOM": (0, -180), "FRONT": (0, -90), "BACK": (180, -90),
         "RIGHT": (-90, -90), "LEFT": (90, -90), "ISO": (45, -54.7356)}
# ISO = the corner between the TOP, FRONT and LEFT faces of the view cube,
# seen in the cube's own frame with its Z axis pointing up on screen.
CUBE_FACES = [("TOP", (0, 0, 1)), ("BOTTOM", (0, 0, -1)), ("FRONT", (0, -1, 0)),
              ("BACK", (0, 1, 0)), ("RIGHT", (1, 0, 0)), ("LEFT", (-1, 0, 0))]


# =============================================================================
#              STITCHING: several images of ONE continuous sample
# =============================================================================
# Each image is analysed on its own (its own origin, axes and scale). For
# stitching, every image becomes a "piece": its sample cropped out and
# straightened (aligned with its sample axes, black background removed),
# plus its results in its own sample coordinates (mm).
# Pieces are placed in a rows x columns layout, each optionally rotated by
# 90-degree steps, and butted together edge to edge (plus an optional gap,
# e.g. for material lost to the saw cut). Their outlines' bounding
# rectangles touch. All results are converted into one global coordinate
# system: origin at the bottom-left of the layout, X to the right, Y up.

def make_piece(path, inputs, grid, results, cal, paths, preview, scale, axes):
    """Everything about one analysed image that stitching needs."""
    ppm = cal["px_per_mm"]
    poly = sample_outline_mm(axes, ppm)
    x0, x1 = float(poly[:, 0].min()), float(poly[:, 0].max())
    y0, y1 = float(poly[:, 1].min()), float(poly[:, 1].max())
    r = ppm * scale                                   # preview pixels per mm
    W = max(1, int(math.ceil((x1 - x0) * r)))
    H = max(1, int(math.ceil((y1 - y0) * r)))
    # Straightened crop: crop pixel (u, v) -> sample (X, Y) -> preview pixel.
    u, v = np.meshgrid(np.arange(W, dtype=np.float32) + 0.5,
                       np.arange(H, dtype=np.float32) + 0.5)
    X = x0 + u / r
    Y = y1 - v / r
    o, xu, yu = axes["origin_px"], axes["x_unit"], axes["y_unit"]
    mapx = ((o[0] + (X * xu[0] + Y * yu[0]) * ppm) * scale).astype(np.float32)
    mapy = ((o[1] + (X * xu[1] + Y * yu[1]) * ppm) * scale).astype(np.float32)
    crop = cv2.remap(preview, mapx, mapy, cv2.INTER_LINEAR, borderValue=(0, 0, 0))
    mask = np.zeros((H, W), np.uint8)
    pp = np.column_stack([(poly[:, 0] - x0) * r, (y1 - poly[:, 1]) * r])
    cv2.fillPoly(mask, [np.round(pp * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
    return {"name": os.path.splitext(os.path.basename(path))[0], "path": path,
            "inputs": inputs, "grid": grid, "results": results, "cal": cal,
            "paths": paths, "outline": poly, "bbox": (x0, x1, y0, y1),
            "crop": crop, "mask": mask, "r": r}


def rotate_xy(x, y, k, W, H):
    """Rotate points of a W x H rectangle by k x 90 deg counter-clockwise,
    keeping the result inside [0, W'] x [0, H'] (same as numpy.rot90)."""
    k %= 4
    if k == 0:
        return x, y
    if k == 1:
        return H - y, x
    if k == 2:
        return W - x, H - y
    return y, W - x


def piece_size(p, k):
    """Width and height (mm) of a piece after rotation."""
    x0, x1, y0, y1 = p["bbox"]
    W, H = x1 - x0, y1 - y0
    return (W, H) if k % 2 == 0 else (H, W)


def stitch_geometry(pieces, layout, R, C, gap):
    """
    Position of every placed piece. layout maps (i, j) -> (piece index, k)
    with i = layout row (0 = TOP row, as seen in the stitch window) and
    j = layout column (0 = left). Column widths / row heights are set by the
    largest piece in that column / row; pieces sit at the bottom-left of
    their cell so bottom edges line up along a row.
    Returns (placements, total_width_mm, total_height_mm).
    """
    colW, rowH = [0.0] * C, [0.0] * R
    for (i, j), (idx, k) in layout.items():
        w, h = piece_size(pieces[idx], k)
        colW[j] = max(colW[j], w)
        rowH[i] = max(rowH[i], h)
    used_c = [j for j in range(C) if colW[j] > 0]
    used_r = [i for i in range(R) if rowH[i] > 0]
    xoff, x = {}, 0.0
    for j in range(C):
        xoff[j] = x
        if colW[j] > 0:
            x += colW[j] + (gap if j != used_c[-1] else 0)
    yoff, y = {}, 0.0
    for i in range(R - 1, -1, -1):                      # bottom row first
        yoff[i] = y
        if rowH[i] > 0:
            y += rowH[i] + (gap if i != used_r[0] else 0)
    places = []
    for (i, j), (idx, k) in sorted(layout.items()):
        w, h = piece_size(pieces[idx], k)
        places.append({"idx": idx, "k": k % 4, "i": i, "j": j, "cx": xoff[j], "cy": yoff[i],
                       "w": w, "h": h})
    return places, x, y


def piece_to_global(p, pl, X, Y):
    """Piece sample coordinates (mm) -> global stitched coordinates (mm)."""
    x0, x1, y0, y1 = p["bbox"]
    xr, yr = rotate_xy(np.asarray(X, float) - x0, np.asarray(Y, float) - y0,
                       pl["k"], x1 - x0, y1 - y0)
    return xr + pl["cx"], yr + pl["cy"]


def build_stitched(pieces, state, log):
    """
    Combine the placed pieces into one dataset shaped exactly like a single
    image's results, so the Raw Data, Color Map and 3D Model windows work
    unchanged. Also writes the stitched CSV, log and QA image.
    Returns (data_tuple, map_tuple, paths).
    """
    R, C, gap = state["R"], state["C"], state["gap"]
    layout = state["layout"]
    places, GW, GH = stitch_geometry(pieces, layout, R, C, gap)
    if not places:
        raise RuntimeError("No images were placed in the layout.")
    used = [pieces[pl["idx"]] for pl in places]

    # --- global results, outlines and the HV table ------------------------
    # Table blocks: each layout column is as wide as its widest matrix,
    # each layout row as tall as its tallest (after rotation).
    def mat(p, k):
        nr, nc = p["inputs"]["rows"], p["inputs"]["cols"]
        return (nr, nc) if k % 2 == 0 else (nc, nr)
    bw, bh = [0] * C, [0] * R
    for pl in places:
        nr, nc = mat(pieces[pl["idx"]], pl["k"])
        bw[pl["j"]] = max(bw[pl["j"]], nc)
        bh[pl["i"]] = max(bh[pl["i"]], nr)
    coff = np.concatenate([[0], np.cumsum(bw)])[:C]
    roff = {}
    acc = 0
    for i in range(R - 1, -1, -1):
        roff[i] = acc
        acc += bh[i]
    n_rows, n_cols = int(acc), int(sum(bw))

    def map_rc(r, c, nr, nc, k):
        k %= 4
        if k == 0:
            return r, c
        if k == 1:
            return c, nr + 1 - r
        if k == 2:
            return nr + 1 - r, nc + 1 - c
        return nc + 1 - c, r

    results, nodes, outlines = [], [], []
    for pl in places:
        p = pieces[pl["idx"]]
        ppm_p = p["cal"]["px_per_mm"]
        outlines.append(np.column_stack(piece_to_global(p, pl, p["outline"][:, 0],
                                                        p["outline"][:, 1])))
        for rrow in p["results"]:
            gx, gy = piece_to_global(p, pl, rrow["X_mm"], rrow["Y_mm"])
            results.append({"X_mm": float(gx), "Y_mm": float(gy), "HV": rrow["HV"],
                            "cand": None, "piece": p["name"]})
        nr, nc = p["inputs"]["rows"], p["inputs"]["cols"]
        for n in p["grid"]["nodes"]:
            c = n["cand"]
            if c is not None and "HV" in c:
                X, Y = c["X_mm"], c["Y_mm"]
            else:
                X, Y = n["xy_px"][0] / ppm_p, n["xy_px"][1] / ppm_p
            gx, gy = piece_to_global(p, pl, X, Y)
            r2, c2 = map_rc(n["row"], n["col"], nr, nc, pl["k"])
            node = {"row": int(roff[pl["i"]] + r2), "col": int(coff[pl["j"]] + c2),
                    "xy_mm": (float(gx), float(gy)), "cand": None}
            if c is not None and "HV" in c:
                node["cand"] = {"HV": c["HV"], "X_mm": float(gx), "Y_mm": float(gy),
                                "d1_um": c["d1_um"], "d2_um": c["d2_um"],
                                "asym_pct": c["asym_pct"], "half_flags": c.get("half_flags", []),
                                "assist_flags": list(c.get("assist_flags") or []),
                                "edited": bool(c.get("edited")), "piece": p["name"],
                                "label": c.get("label")}
            nodes.append(node)
    # Fill empty table cells (blocks of different sizes) with blank nodes.
    have = {(n["row"], n["col"]) for n in nodes}
    for rr in range(1, n_rows + 1):
        for cc in range(1, n_cols + 1):
            if (rr, cc) not in have:
                nodes.append({"row": rr, "col": cc, "xy_mm": (np.nan, np.nan), "cand": None,
                              "empty": True})

    # --- mosaic image (straightened crops, black background removed) -------
    r_mos = min(p["r"] for p in used)
    r_mos = min(r_mos, 6000.0 / max(GW, GH, 1e-6))
    Wm, Hm = max(1, int(math.ceil(GW * r_mos))), max(1, int(math.ceil(GH * r_mos)))
    mosaic = np.zeros((Hm, Wm, 3), np.uint8)
    mmask = np.zeros((Hm, Wm), np.uint8)
    for pl in places:
        p = pieces[pl["idx"]]
        crop = np.ascontiguousarray(np.rot90(p["crop"], pl["k"]))
        msk = np.ascontiguousarray(np.rot90(p["mask"], pl["k"]))
        w = max(1, int(round(pl["w"] * r_mos))); h = max(1, int(round(pl["h"] * r_mos)))
        crop = cv2.resize(crop, (w, h), interpolation=cv2.INTER_AREA)
        msk = cv2.resize(msk, (w, h), interpolation=cv2.INTER_AREA)
        x = int(round(pl["cx"] * r_mos)); y = int(round((GH - pl["cy"] - pl["h"]) * r_mos))
        w2, h2 = min(w, Wm - x), min(h, Hm - y)
        if w2 <= 0 or h2 <= 0:
            continue
        sel = msk[:h2, :w2] > 127
        mosaic[y:y + h2, x:x + w2][sel] = crop[:h2, :w2][sel]
        mmask[y:y + h2, x:x + w2][sel] = 255

    # --- outputs ---------------------------------------------------------------
    first = used[0]
    out_dir = os.path.dirname(first["path"])
    name = f"stitched_{len(used)}pieces_{first['name']}"
    base = os.path.join(out_dir, name)
    paths = {"csv": base + "_HV_results.csv", "log": base + "_HV_log.txt",
             "qa": base + "_HV_QA.jpg"}
    write_csv(paths["csv"], results)
    loads = sorted({p["inputs"]["load"] for p in used})
    qa = mosaic.copy()
    fs = max(0.4, r_mos / 120)
    for rr in results:
        if rr["HV"] is None:
            continue
        pt = (int(rr["X_mm"] * r_mos), int((GH - rr["Y_mm"]) * r_mos))
        cv2.circle(qa, pt, max(3, int(r_mos / 25)), (0, 0, 255), -1, cv2.LINE_AA)
        cv2.putText(qa, f"{rr['HV']:.1f}", (pt[0] + 5, pt[1] - 5), cv2.FONT_HERSHEY_SIMPLEX,
                    fs, (110, 30, 0), max(1, int(fs * 2)), cv2.LINE_AA)        # dark blue
    for pl in places:            # piece name: black on white, kept inside the piece
        p = pieces[pl["idx"]]
        px0, py0 = int(pl["cx"] * r_mos), int((GH - pl["cy"] - pl["h"]) * r_mos)
        pw, ph = int(pl["w"] * r_mos), int(pl["h"] * r_mos)
        txt = f"{p['name']} ({pl['k'] * 90} deg)"
        f2, t2 = fs * 1.3, max(1, int(fs * 2.5))
        (tw, th), bl = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, f2, t2)
        margin = max(6, int(0.03 * min(pw, ph)))
        if tw + 2 * margin + 8 > pw:                     # shrink to fit the piece width
            f2 *= (pw - 2 * margin - 8) / max(tw, 1)
            t2 = max(1, int(t2 * f2 / (fs * 1.3)))
            (tw, th), bl = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, f2, t2)
        x = px0 + margin + 4; y = py0 + margin + th + 4
        cv2.rectangle(qa, (x - 4, y - th - 4), (x + tw + 4, y + bl + 3), (255, 255, 255), -1)
        cv2.putText(qa, txt, (x, y), cv2.FONT_HERSHEY_SIMPLEX, f2, (0, 0, 0), t2, cv2.LINE_AA)
    STORAGE.write_bytes(paths["qa"], encode_image(qa, ".jpg", [cv2.IMWRITE_JPEG_QUALITY,
                                                                QA_JPEG_QUALITY]))

    log.append(f"STITCHED {len(used)} images as one continuous sample: layout {R} x {C}, "
               f"gap {gap:g} mm; total size {GW:.3f} x {GH:.3f} mm")
    for pl in places:
        p = pieces[pl["idx"]]
        log.append(f"   R{pl['i'] + 1}C{pl['j'] + 1}: {p['name']}  rotated {pl['k'] * 90} deg "
                   f"CCW, placed at X = {pl['cx']:.3f} mm, Y = {pl['cy']:.3f} mm, size "
                   f"{pl['w']:.3f} x {pl['h']:.3f} mm, load {p['inputs']['load']:g} kgf")
    unplaced = [p["name"] for k, p in enumerate(pieces) if k not in {pl["idx"] for pl in places}]
    if unplaced:
        log.append(f"   Not included: {', '.join(unplaced)}")
    if len(loads) > 1:
        log.append(f"WARNING: the images use different loads ({', '.join(f'{l:g}' for l in loads)}"
                   f" kgf); HV values at different loads are not strictly comparable.")
    n_hv = sum(r["HV"] is not None for r in results)
    log.append(f"Stitched data: {n_hv} indents" +
               (f" + {len(results) - n_hv} blank" if len(results) > n_hv else "") +
               f"; table {n_rows} rows x {n_cols} columns (row 1 = bottom)")
    log.append("Coordinates: origin at the bottom-left of the stitched layout, X right, Y up.")
    for k in ("csv", "qa", "log"):
        log.append(f"   {paths[k]}")
    STORAGE.write_text(paths["log"], "\n".join(log) + "\n")

    # --- shapes the data windows expect ----------------------------------------
    grid = {"nodes": [dict(n, xy_px=(n["xy_mm"][0] * r_mos, n["xy_mm"][1] * r_mos))
                      for n in nodes]}
    inputs = {"rows": n_rows, "cols": n_cols, "load": loads[0]}
    cal = {"px_per_mm": r_mos}
    axes = {"origin_px": np.array([0.0, GH * r_mos]), "x_unit": np.array([1.0, 0.0]),
            "y_unit": np.array([0.0, -1.0]), "sample_mask": mmask, "outline_polys": outlines}
    data = (base + ".tif", inputs, grid, results, cal, paths)
    return data, (mosaic, 1.0, axes), paths


# =============================================================================
#                      MAIN MENU (all inputs in one window)
# =============================================================================
import json

SETTINGS_FILE = os.path.join(os.path.expanduser("~"), ".hv_tool_settings.json")
IMAGE_TYPES = (".tif", ".tiff", ".png", ".jpg", ".jpeg", ".bmp")


def validate_inputs(path, mag, load, rows, cols):
    """
    Check the menu inputs. Returns (values, errors, warnings):
      values   : dict of parsed numbers (only meaningful if no errors)
      errors   : problems that must be fixed before running
      warnings : unusual but allowed values; the user is asked to confirm
    """
    errors, warnings, v = [], [], {}
    path = (path or "").strip().strip('"')
    if not path:
        errors.append("Choose an image file.")
    elif not STORAGE.exists(path):
        errors.append(f"Image file not found:\n{path}")
    elif not path.lower().endswith(IMAGE_TYPES):
        errors.append("The image must be a .tif, .png, .jpg or .bmp file.")
    v["path"] = path

    def number(name, text, integer=False):
        text = (text or "").strip().replace(",", ".")
        if not text:
            errors.append(f"{name} is empty.")
            return None
        try:
            x = float(text)
        except ValueError:
            errors.append(f"{name} must be a number (you typed '{text}').")
            return None
        if not math.isfinite(x) or x <= 0:
            errors.append(f"{name} must be greater than zero.")
            return None
        if integer:
            if abs(x - round(x)) > 1e-9:
                errors.append(f"{name} must be a whole number.")
                return None
            return int(round(x))
        return x

    v["mag"] = number("Magnification", mag)
    v["load"] = number("Load (kgf)", load)
    v["rows"] = number("Rows", rows, integer=True)
    v["cols"] = number("Columns", cols, integer=True)

    if v["load"] is not None and v["load"] > 100:
        warnings.append(f"A load of {v['load']:g} kgf is unusually high. "
                        f"The load must be in kgf (1 kgf = 9.807 N), not grams or newtons.")
    if v["load"] is not None and v["load"] < 0.01:
        warnings.append(f"A load of {v['load']:g} kgf is unusually low. "
                        f"The load must be in kgf (e.g. HV1 = 1 kgf, HV0.3 = 0.3 kgf).")
    if v["rows"] and v["cols"] and not (5 <= v["rows"] * v["cols"] <= 70):
        warnings.append(f"{v['rows']} x {v['cols']} = {v['rows'] * v['cols']} indents is "
                        f"outside the usual 5-70 range.")
    return v, errors, warnings


class LiveLog(list):
    """A list of log lines that also shows each new line in the menu window."""
    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def append(self, line):
        super().append(line)
        self.callback(line)

    def extend(self, lines):
        for line in lines:
            self.append(line)


# =============================================================================
#        INDIVIDUAL EDIT and CORNER CANDIDATES (ported) + CORNER ASSISTANT
# =============================================================================
_WEDGE_TABLES = {}


def wedge_blur_table(level, alpha_deg):
    """
    Like corner_blur_table, for a corner of any opening angle alpha (a
    pincushion indent has corners sharper than 90 deg, a barrel one blunter).
    Returns (g_obs, g_true) in units of the blur sigma, where g_obs = how far
    the traced apex lies inside the intersection of the traced arm lines and
    g_true = how far the real (unblurred) apex lies inside it, for corners
    rounded to radius r = 0 ... 12 sigma. Cached per 5-degree step.
    """
    a = float(min(max(round(alpha_deg / 5.0) * 5.0, 50.0), 130.0))
    key = (round(float(level), 4), a)
    if key in _WEDGE_TABLES:
        return _WEDGE_TABLES[key]
    cache = os.path.join(os.path.expanduser("~"), ".hv_tool_corner_tables.json")
    try:                                   # computed once, then reused from disk
        disk = json.loads(STORAGE.read_text(cache))
        if f"{key[0]}_{key[1]}" in disk:
            g, t = disk[f"{key[0]}_{key[1]}"]
            _WEDGE_TABLES[key] = (np.array(g), np.array(t))
            return _WEDGE_TABLES[key]
    except Exception:
        disk = {}
    from statistics import NormalDist
    s = 8.0
    e = s * NormalDist().inv_cdf(min(max(level, 1e-3), 1 - 1e-3))
    half = math.radians(a / 2)
    rhos = np.linspace(0.0, 12.0, 49)
    g_obs, g_true = [], []
    for rho in rhos:
        r = rho * s
        N = int(math.ceil(r / math.sin(half) + 10 * s))
        SS = 4                                    # supersampling (anti-aliased edges)
        g = (np.arange(2 * N * SS) + 0.5) / SS - N
        yy, xx = np.meshgrid(g, g, indexing="ij")
        # Wedge with its apex at the origin, opening toward -x, bisector = +x.
        dark = np.abs(np.arctan2(yy, -xx)) <= half
        if r > 0:                     # round the apex with a circle of radius r
            dc = r / math.sin(half)   # circle centre on the bisector, inside
            tang = dc * math.cos(half)            # tangent points' distance from apex
            near = (-xx < tang * math.cos(half)) & dark
            dark &= ~(near & ((xx + dc) ** 2 + yy ** 2 > r * r))
        cover = cv2.resize(dark.astype(np.float32), (2 * N, 2 * N), interpolation=cv2.INTER_AREA)
        del dark, xx, yy
        blur = cv2.GaussianBlur(1.0 - cover.astype(np.float64), (0, 0), s)
        row = 0.5 * (blur[N - 1] + blur[N])       # along the bisector (y = 0 exactly)
        t = np.arange(2 * N) - N + 0.5
        k = int(np.argmax((t > -N / 2) & (row >= level)))
        ta = t[k - 1] + (level - row[k - 1]) / (row[k] - row[k - 1]) * (t[k] - t[k - 1])
        # Traced arm lines are offset outward by e from the true sides; they
        # meet at distance e / sin(half) beyond the true apex.
        I_obs = e / math.sin(half)
        g_obs.append((I_obs - ta) / s)
        apex_true = 0.0 if r == 0 else -(r / math.sin(half) - r)
        g_true.append((I_obs - apex_true) / s)
    tab = (np.maximum.accumulate(np.array(g_obs)), np.array(g_true))
    _WEDGE_TABLES[key] = tab
    try:
        disk[f"{key[0]}_{key[1]}"] = [tab[0].tolist(), tab[1].tolist()]
        STORAGE.write_text(cache, json.dumps(disk))
    except Exception:
        pass                               # caching is only a speed-up
    return tab


def _edge_sigma(win, p0, d, nrm, tlo, thi, dark, bg):
    """Blur sigma (px) of one straight side, from the brightness across it:
    fits  brightness = dark + (bg - dark) * Phi((distance - shift) / sigma)."""
    from scipy.optimize import curve_fit
    from statistics import NormalDist
    yy, xx = np.mgrid[0:win.shape[0], 0:win.shape[1]].astype(np.float64)
    rx, ry = xx - p0[0], yy - p0[1]
    t = rx * d[0] + ry * d[1]
    sd = rx * nrm[0] + ry * nrm[1]
    sel = (t > tlo) & (t < thi) & (np.abs(sd) < 7)
    if sel.sum() < 30:
        return None
    S = sd[sel]; V = (win[sel] - dark) / (bg - dark)
    nd = NormalDist()
    phi = np.vectorize(nd.cdf)
    try:
        (sh, sg), _ = curve_fit(lambda x, a, b: phi((x - a) / b), S, V, p0=(0.0, 1.5),
                                bounds=([-4, 0.2], [4, 10]))
        return float(sg)
    except Exception:
        return None


def _trace_edge(norm, c, h_ref):
    """Sub-pixel iso-level contour around an indent (shared by the corner
    methods). Returns dict or (None, reason)."""
    from skimage import measure
    R = int(math.ceil(1.8 * h_ref))
    H, W = norm.shape
    cx, cy = int(round(c[0])), int(round(c[1]))
    x0, y0 = max(0, cx - R), max(0, cy - R)
    x1, y1 = min(W, cx + R + 1), min(H, cy + R + 1)
    win = norm[y0:y1, x0:x1].astype(np.float64)
    if EDGE_TRACE_SMOOTH_PX > 0:
        win = cv2.GaussianBlur(win, (0, 0), EDGE_TRACE_SMOOTH_PX)
    cc = np.asarray(c, float) - [x0, y0]
    yy, xx = np.mgrid[0:win.shape[0], 0:win.shape[1]]
    inner = win[(xx - cc[0]) ** 2 + (yy - cc[1]) ** 2 <= (0.4 * h_ref) ** 2]
    if inner.size == 0:
        return None, "no inner zone"
    dark, bg = float(np.median(inner)), 128.0
    if bg - dark < 15:
        return None, "no contrast"
    level = dark + TIP_EDGE_LEVEL * (bg - dark)
    best = None
    for con in measure.find_contours(win, level):
        if len(con) < 20 or np.linalg.norm(con[0] - con[-1]) > 1.5:
            continue
        Pc = con[:, ::-1].astype(np.float32)
        if cv2.pointPolygonTest(Pc.reshape(-1, 1, 2), (float(cc[0]), float(cc[1])), False) < 0:
            continue
        if best is None or len(Pc) > len(best):
            best = Pc
    if best is None:
        return None, "no closed edge around the centre"
    return {"P": best.astype(np.float64), "cc": cc, "off": np.array([x0, y0], float),
            "win": win, "dark": dark, "bg": bg, "level": level}, None


def _fit_line_pts(pts):
    """Least-squares line (point, unit direction, rms) through points."""
    if len(pts) < 6:
        return None
    vx, vy, x0, y0 = cv2.fitLine(pts.astype(np.float32), cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
    d = np.array([vx, vy], float); p0 = np.array([x0, y0], float)
    n = np.array([-d[1], d[0]])
    rms = float(np.sqrt(np.mean(((pts - p0) @ n) ** 2)))
    return p0, d, rms


def _fit_arm_curve(pts, d_hint):
    """Quadratic curve through an arm's edge points, in a frame along the
    arm: y = c0 + c1 x + c2 x^2. Captures inward/outward bowing sides."""
    f = _fit_line_pts(pts)
    if f is None or len(pts) < 10:
        return None
    m = pts.mean(axis=0)
    d = f[1] if np.dot(f[1], d_hint) > 0 else -f[1]          # pointing toward the tip
    n = np.array([-d[1], d[0]])
    x = (pts - m) @ d; y = (pts - m) @ n
    keep = np.ones(len(x), bool)
    for _ in range(4):                     # trim outliers (pore bulges, specks)
        if keep.sum() < 8:
            return None
        coef = np.polyfit(x[keep], y[keep], 2)                 # c2, c1, c0
        res = y - np.polyval(coef, x)
        med = np.median(res[keep])
        mad = max(1.4826 * np.median(np.abs(res[keep] - med)), 0.3)
        new = np.abs(res - med) <= 2.5 * mad
        if np.array_equal(new, keep):
            break
        keep = new
    rms = float(np.sqrt(np.mean((y[keep] - np.polyval(coef, x[keep])) ** 2)))
    return m, d, n, coef, rms, float(keep.mean())


def _curve_pt(cv, x):
    m, d, n, coef = cv[:4]
    return m + x * d + np.polyval(coef, x) * n


def _curve_tan(cv, x):
    m, d, n, coef = cv[:4]
    t = d + np.polyval(np.polyder(coef), x) * n
    return t / np.linalg.norm(t)


def _curves_meet(ca, cb, start):
    """Where two arm curves meet (Gauss-Newton from a starting point).
    Returns (point, opening angle in degrees) or None."""
    xa = float(np.dot(start - ca[0], ca[1])); xb = float(np.dot(start - cb[0], cb[1]))
    xa0, xb0 = xa, xb
    with np.errstate(all="ignore"):
        for _ in range(30):
            pa, pb = _curve_pt(ca, xa), _curve_pt(cb, xb)
            r = pa - pb
            J = np.column_stack([_curve_tan(ca, xa), -_curve_tan(cb, xb)])
            try:
                step = np.linalg.solve(J, -r)
            except np.linalg.LinAlgError:
                return None
            if not np.all(np.isfinite(step)):
                return None
            step = np.clip(step, -5, 5)                    # damped steps
            xa += step[0]; xb += step[1]
            if abs(xa - xa0) > 1e3 or abs(xb - xb0) > 1e3:
                return None                                # diverging
            if np.linalg.norm(step) < 1e-4:
                break
        pa, pb = _curve_pt(ca, xa), _curve_pt(cb, xb)
    if not (np.all(np.isfinite(pa)) and np.all(np.isfinite(pb))) or np.linalg.norm(pa - pb) > 0.5:
        return None
    ta, tb = _curve_tan(ca, xa), _curve_tan(cb, xb)
    alpha = math.degrees(math.acos(np.clip(np.dot(-ta, -tb), -1, 1)))
    return (pa + pb) / 2, alpha, ta, tb


def _support_tips(norm, c, theta_deg, h_ref):
    """
    Hybrid corner finder (default). For each of the four corners:

    1. SUPPORT POINT: the traced edge point farthest along the corner's
       direction. For a convex corner this is the corner itself even if the
       direction is off by tens of degrees, and it does not assume straight
       sides (works for pincushion / barrel indents, rotation, off-centre).
    2. LOCAL ARMS: straight lines fitted to the edge just beside the tip
       (between ARM_ANGLE_MIN and ARM_ANGLE_MAX degrees from the corner, seen
       from the centre), i.e. not the rounded tip and not the far, curved part
       of the sides. Their bisector refines the corner direction (step 1 is
       repeated) and their opening angle selects the blur model.
    3. BLUR: the traced apex lies inside the real one by an amount that
       depends on blur, corner angle and rounding; a model table converts
       the observed gap between the apex and the arms' intersection into the
       real apex position. Sharp corners regain the blur shortfall; rounded
       corners stay where the material really ends.
    4. CHECKS: if the dark region runs clearly past where the arms meet (a
       pore or crack at the tip), the tip goes to the arms' intersection and
       is flagged; a support point well off the corner's bisector is flagged
       as an irregular corner.
    """
    tr, why = _trace_edge(norm, c, h_ref)
    if tr is None:
        return None, why
    P, cc, off = tr["P"], tr["cc"], tr["off"]
    t0 = math.radians(theta_deg)
    rel = P - cc
    ang_all = np.degrees(np.arctan2(rel[:, 1], rel[:, 0]))
    corners, kinds, arms_all = [], [], []
    for k in range(4):
        phi = theta_deg + 90 * k               # corner direction (deg, image coords)
        e = np.array([math.cos(math.radians(phi)), math.sin(math.radians(phi))])
        res = None
        for _ in range(3):
            phi_e = math.degrees(math.atan2(e[1], e[0]))
            dang = (ang_all - phi_e + 180) % 360 - 180
            sector = np.abs(dang) <= 40
            if sector.sum() < 5:
                break
            idx = np.where(sector)[0]
            S = P[idx[int(np.argmax(P[idx] @ e))]]
            # Arms by angle from the centre, measured from the support point's
            # own direction (so a pore at the tip is excluded from the arms).
            phi_s = math.degrees(math.atan2(*(S - cc)[::-1]))
            ds = (ang_all - phi_s + 180) % 360 - 180
            armA = P[(ds > ARM_ANGLE_MIN) & (ds < ARM_ANGLE_MAX)]
            armB = P[(ds < -ARM_ANGLE_MIN) & (ds > -ARM_ANGLE_MAX)]
            fa, fb = _fit_line_pts(armA), _fit_line_pts(armB)
            if fa is None or fb is None:
                res = (S, None, None, None, e)
                break
            # Arm directions pointing toward the tip.
            da = fa[1] if np.dot(fa[1], S - armA.mean(axis=0)) > 0 else -fa[1]
            db = fb[1] if np.dot(fb[1], S - armB.mean(axis=0)) > 0 else -fb[1]
            b = da + db
            if np.linalg.norm(b) < 1e-6:
                res = (S, None, None, None, e)
                break
            b /= np.linalg.norm(b)
            try:
                L = line_intersection(fa[0], da, fb[0], db)
            except np.linalg.LinAlgError:
                L = None
            alpha = math.degrees(math.acos(np.clip(np.dot(-da, -db), -1, 1)))
            # Curved arms (longer stretch): where the actual sides converge,
            # and their true opening angle there (sharper on pincushion
            # indents, blunter on barrel ones).
            def arm_curve(sgn, dvec):
                """Long arm stretch (sees the curvature) unless it contains a
                bulge (pore): then the short stretch."""
                fits = []
                for extra in (ARM_CURVE_EXTRA, 4):
                    lo, hi = ARM_ANGLE_MIN, ARM_ANGLE_MAX + extra
                    sel = (ds > lo) & (ds < hi) if sgn > 0 else (ds < -lo) & (ds > -hi)
                    fits.append(_fit_arm_curve(P[sel], dvec))
                long_, short_ = fits
                if long_ is None:
                    return short_
                if short_ is not None and (long_[5] < 0.9 or long_[4] > 1.5 * short_[4] + 0.2):
                    return short_
                return long_
            ca, cb = arm_curve(1, da), arm_curve(-1, db)
            if L is not None and ca is not None and cb is not None:
                meet = _curves_meet(ca, cb, L)
                if meet is not None and np.linalg.norm(meet[0] - L) < 0.25 * h_ref:
                    L, alpha, ta, tb = meet
                    b2 = ta + tb
                    if np.linalg.norm(b2) > 1e-6:
                        b = b2 / np.linalg.norm(b2)
            res = (S, L, b, alpha, e)
            arms = (fa, fb)
            if math.degrees(math.acos(np.clip(np.dot(b, e), -1, 1))) < 0.5:
                break
            e = b                                  # refine direction and repeat
        if res is None:
            return None, "no edge points near a corner"
        S, L, b, alpha, e = res
        corners.append((S, L, b, alpha))
    sigma = _arm_sigma(tr, corners, h_ref)        # blur of this indent
    tips, info_k = [], []
    for (S, L, b, alpha) in corners:
        if L is None or b is None:
            tips.append(S + 0.77 * sigma * (S - cc) / np.linalg.norm(S - cc))
            info_k.append({"type": "support point only", "flag": False})
            continue
        g_obs = float(np.dot(L - S, b))              # >0: apex inside the arms' meeting point
        lateral = float(abs((S - L)[0] * b[1] - (S - L)[1] * b[0]))
        if CORNER_MODE == "sharp":
            tips.append(L); info_k.append({"type": "arms intersection", "flag": False})
            continue
        if g_obs < -(1.0 + sigma + PORE_TOL_FRACTION * h_ref):
            tips.append(L)                         # refined below from the other corners
            info_k.append({"type": "extended beyond corner (pore/crack?)", "flag": True,
                           "gap_px": g_obs, "_L": L, "_b": b})
            continue
        g_tab, t_tab = wedge_blur_table(TIP_EDGE_LEVEL, alpha)
        g_true = sigma * float(np.interp(g_obs / sigma, g_tab, t_tab, left=t_tab[0]))
        tip = S + (g_obs - g_true) * b
        rounded = g_true - t_tab[0] * sigma > max(1.0, 0.02 * h_ref)
        irregular = lateral > max(2.0, IRREGULAR_LATERAL_FRACTION * h_ref, 1.5 * sigma)
        tips.append(tip)
        info_k.append({"type": ("irregular" if irregular else
                                "rounded" if rounded else "sharp"),
                       "flag": irregular, "gap_px": g_true, "angle_deg": alpha,
                       "_set_back": float(np.dot(L - tip, b))})
    # A tip hidden by a pore/crack: the same indenter in the same material
    # rounds all four corners alike, so set it back from the arms' meeting
    # point by the median set-back of this indent's other corners.
    backs = [k["_set_back"] for k in info_k if "_set_back" in k]
    for i, k in enumerate(info_k):
        if "_L" in k:
            sb = float(np.median(backs)) if backs else 0.0
            tips[i] = k["_L"] - max(sb, 0.0) * k["_b"]
    for k in info_k:
        for key in ("_L", "_b", "_set_back"):
            k.pop(key, None)
    off = tr["off"]
    T = [t + off for t in tips]                     # order: +u, +v, -u, -v
    # Raw geometry per corner for the corner assistant: support point S and
    # the arms' meeting point L (None where the arms could not be fitted).
    S_pts = [c_[0] + off for c_ in corners]
    L_pts = [None if c_[1] is None else c_[1] + off for c_ in corners]
    return [(T[2], T[0]), (T[3], T[1])], {
        "sigma_px": sigma, "corners_from_sides": 4, "side_rms_px": [],
        "corner_kinds": {"+u": info_k[0], "+v": info_k[1], "-u": info_k[2], "-v": info_k[3]},
        "S": S_pts, "L": L_pts}


def _arm_sigma(tr, corners, h_ref):
    """Median blur sigma over the arm segments next to the corners."""
    P, cc, win = tr["P"], tr["cc"], tr["win"]
    vals = []
    # Brightness profiles across the arm segments (straight, short stretches
    # of side next to each corner).
    rel = P - cc
    ang = np.degrees(np.arctan2(rel[:, 1], rel[:, 0]))
    for (S, L, b, alpha) in corners:
        if L is None:
            continue
        phi_s = math.degrees(math.atan2(*(S - cc)[::-1]))
        for lo, hi in ((ARM_ANGLE_MIN, ARM_ANGLE_MAX), (-ARM_ANGLE_MAX, -ARM_ANGLE_MIN)):
            ds = (ang - phi_s + 180) % 360 - 180
            pts = P[(ds > lo) & (ds < hi)]
            f = _fit_line_pts(pts)
            if f is None:
                continue
            p0, d, _ = f
            n = np.array([-d[1], d[0]])
            if np.dot(p0 - cc, n) < 0:
                n = -n
            t = (pts - p0) @ d
            sg = _edge_sigma(win, p0, d, n, t.min(), t.max(), tr["dark"], tr["bg"])
            if sg is not None:
                vals.append(sg)
    return float(np.median(vals)) if vals else 1.0


def _line_intersection_pts(a1, a2, b1, b2):
    """Intersection of line a1-a2 with line b1-b2 (mean of the points if parallel)."""
    try:
        return line_intersection(np.asarray(a1, float), np.asarray(a2, float) - a1,
                                 np.asarray(b1, float), np.asarray(b2, float) - b1)
    except np.linalg.LinAlgError:
        return (np.asarray(a1) + a2 + b1 + b2) / 4


def store_indent_patches(full, measured, ref_area_px, norm=None):
    """
    Keep a small full-resolution crop around every measured indent so its
    tips can be edited precisely later without reloading the image, and
    remember the automatic measurement so it can be restored.
    """
    R = int(math.ceil(2.2 * math.sqrt(2 * ref_area_px) / 2))
    H, W = full.shape[:2]
    for c in measured:
        cx, cy = int(round(c["centre_px"][0])), int(round(c["centre_px"][1]))
        x0, y0 = max(0, cx - R), max(0, cy - R)
        x1, y1 = min(W, cx + R + 1), min(H, cy + R + 1)
        c["patch"] = full[y0:y1, x0:x1].copy()
        if norm is not None:
            c["norm_patch"] = norm[y0:y1, x0:x1].copy()
        c["patch_xy"] = np.array([x0, y0], float)
        c["auto"] = {k: (np.array(c[k]).copy() if k == "centre_px" else c[k]) for k in
                     ("d1_px", "d2_px", "d1_um", "d2_um", "d_um", "HV", "asym_pct",
                      "centre_px", "method", "tips_refined", "X_mm", "Y_mm")}
        c["auto"]["tips"] = [(a.copy(), b.copy()) for a, b in c["tips"]]
        c["auto"]["half_flags"] = list(c.get("half_flags", []))
        c["auto"]["corner_flags"] = list(c.get("corner_flags", []))
        c["auto"]["assist_flags"] = list(c.get("assist_flags", []))


def apply_manual_tips(c, tips, ppm, load_kgf, axes):
    """Recalculate one indent from four tips placed by hand."""
    (a1, a2), (b1, b2) = [(np.array(a, float), np.array(b, float)) for a, b in tips]
    d1 = float(np.linalg.norm(a2 - a1)); d2 = float(np.linalg.norm(b2 - b1))
    centre = _line_intersection_pts(a1, a2, b1, b2)
    if not np.all(np.isfinite(centre)):
        centre = (a1 + a2 + b1 + b2) / 4
    d_mm = (d1 + d2) / 2 / ppm
    c.update({"tips": [(a1, a2), (b1, b2)], "d1_px": d1, "d2_px": d2,
              "d1_um": d1 / ppm * 1000, "d2_um": d2 / ppm * 1000, "d_um": d_mm * 1000,
              "HV": 1.8544 * load_kgf / d_mm ** 2 if d_mm > 0 else float("nan"),
              "asym_pct": abs(d1 - d2) / ((d1 + d2) / 2) * 100 if d1 + d2 > 0 else 0.0,
              "centre_px": centre, "half_flags": [], "corner_flags": [], "assist_flags": [],
              "method": "manual",
              "tips_refined": 4, "edited": True})
    c["X_mm"], c["Y_mm"] = sample_xy_mm(centre, axes, ppm)


def restore_auto_tips(c):
    a = c["auto"]
    c.update({k: v for k, v in a.items() if k not in ("tips", "centre_px", "half_flags",
                                                       "corner_flags", "assist_flags")})
    c["tips"] = [(p.copy(), q.copy()) for p, q in a["tips"]]
    c["centre_px"] = a["centre_px"].copy()
    c["half_flags"] = list(a["half_flags"])
    c["corner_flags"] = list(a.get("corner_flags", []))
    c["assist_flags"] = list(a.get("assist_flags", []))
    c["edited"] = False


def save_piece_edits(p, cands, work, resets=()):
    """Apply edited tips to one image's results and rewrite its CSV, log and
    QA image (the original image is re-read for the QA image)."""
    ppm, load = p["cal"]["px_per_mm"], p["inputs"]["load"]
    axes = p["map"][2]
    lines = ["", "MANUAL TIP EDITS (Individual Edit)"]
    for c in cands:
        w = work[id(c)]
        before = c["HV"]
        if id(c) in resets:
            restore_auto_tips(c)
            lines.append(f"   #{c.get('label', '?')} (row {c.get('row', '?')}, col "
                         f"{c.get('col', '?')}): reset to automatic, HV {c['HV']:.1f}")
            continue
        apply_manual_tips(c, w, ppm, load, axes)
        lines.append(f"   #{c.get('label', '?')} (row {c.get('row', '?')}, col {c.get('col', '?')}): "
                     f"d1 {c['auto']['d1_um']:.1f} -> {c['d1_um']:.1f} µm, d2 "
                     f"{c['auto']['d2_um']:.1f} -> {c['d2_um']:.1f} µm, HV {before:.1f} -> "
                     f"{c['HV']:.1f} (automatic {c['auto']['HV']:.1f})")
    # Results rows point to the same indent records: refresh their values.
    for r in p["results"]:
        c = r.get("cand")
        if c is not None:
            r["X_mm"], r["Y_mm"], r["HV"] = c["X_mm"], c["Y_mm"], c["HV"]
    write_csv(p["paths"]["csv"], p["results"])
    log = p.setdefault("log", [])
    log.extend(lines)
    log.extend(results_tables(p["grid"], p["results"], p["inputs"]["rows"], p["inputs"]["cols"]))
    STORAGE.write_text(p["paths"]["log"], "\n".join(log) + "\n")
    full = load_image(p["path"])
    qa = draw_qa_image(full, axes, p["det_cands"], p["grid"], p["measured"], ppm)
    STORAGE.write_bytes(p["paths"]["qa"], encode_image(qa, ".jpg", [cv2.IMWRITE_JPEG_QUALITY,
                                                                     QA_JPEG_QUALITY]))
    del full


# =============================================================================
#        CORNER ASSISTANT: learns tip placement from your own corrections
# =============================================================================
# How it works (see also the Corner Assistant window):
#  * Every measured indent gets, for each of its four corners, several
#    CANDIDATE tips (the profile method at other edge levels, the support
#    point, where the curved sides meet, the hybrid corner tip) and a few
#    DESCRIPTORS (corner angle, blur, contrast, corner type, lopsidedness).
#  * Everything is expressed relative to the profile-method tip T0, as an
#    offset ALONG the diagonal and SIDEWAYS, divided by the indent's typical
#    half-diagonal, so examples compare across loads and magnifications.
#  * In Individual Edit you correct tips or confirm them. Each reviewed
#    indent is saved to the dataset folder (patch images + a JSON file).
#  * Training fits a ridge regression (a heavily regularised linear model,
#    robust with few examples; its constant term learns systematic bias) that
#    predicts your tip from the candidates and descriptors. It is compared,
#    leaving out one image at a time, with "no correction" and "constant
#    offset"; the simplest option that is clearly best is used.
#  * With the assistant switched on, analysis applies the model, records its
#    version in the log, and flags corners where it is unsure.
ASSIST_TAG = "corner-assistant-1"
CORNER_KEYS = ("+u", "+v", "-u", "-v")
FEATURE_NAMES = ["prof40_along", "prof60_along", "prof70_along", "prof_missing",
                 "hybrid_along", "hybrid_side", "support_along", "support_side",
                 "arms_along", "arms_side", "hybrid_missing", "arms_missing",
                 "corner_angle", "blur", "contrast", "is_rounded", "is_extended",
                 "is_irregular", "half_lopsided", "indent_asym"]
# Continuous features used for the "unusual corner" check.
_OOD_FEATURES = [0, 1, 2, 4, 5, 6, 7, 8, 9, 12, 13, 14, 18, 19]
ASSIST_MIN_INDENTS = 20           # minimum labelled indents before training
ASSIST_RIDGE_LAMBDAS = (0.3, 1, 3, 10, 30, 100, 300)
ASSIST_LARGE_CORR_FRACTION = 0.08  # corrections are only "large" (unsure) above this
                                   # x half-diagonal AND 1.5 x the largest seen in training
ASSIST_UNUSUAL_Z = 6.0             # a corner is "unusual" if a measurement lies this many
                                   # standard deviations outside the training examples
ASSIST_MIN_GAIN_PCT = 3.0          # a model must beat the next simpler one by this much


def assistant_home():
    return os.path.join(os.path.expanduser("~"), "HV_corner_assistant")


def assistant_config():
    """{'dataset_dir': ..., 'enabled': bool}; stored in the assistant folder."""
    cfg = {"dataset_dir": os.path.join(assistant_home(), "dataset"), "enabled": False}
    try:
        cfg.update(json.loads(STORAGE.read_text(os.path.join(assistant_home(), "config.json"))))
    except Exception:
        pass
    return cfg


def save_assistant_config(cfg):
    STORAGE.makedirs(assistant_home())
    STORAGE.write_text(os.path.join(assistant_home(), "config.json"), json.dumps(cfg, indent=1))


def assistant_model_path():
    return os.path.join(assistant_home(), "model.json")


def load_assistant_model():
    try:
        m = json.loads(STORAGE.read_text(assistant_model_path()))
        for k in ("mu", "sd", "W", "b"):
            if k in m:
                m[k] = np.array(m[k], float)
        return m
    except Exception:
        return None


def _edge_distance_level(norm, c, w, h_ref, level_frac):
    """_edge_distance with an explicit edge level (fraction dark -> background)."""
    step = 0.25
    s = np.arange(0, TIP_SEARCH_EXTEND * h_ref, step)
    prof = _profile(norm, c, w, s)
    inner = prof[s <= 0.4 * h_ref]
    dark = float(np.median(inner)) if len(inner) else float(prof[0])
    if 128.0 - dark < 15:
        return 0.0, False, dark
    level = dark + level_frac * (128.0 - dark)
    start = max(1, int(0.25 * h_ref / step))
    for k in range(start, len(s)):
        if prof[k - 1] < level <= prof[k]:
            f = (level - prof[k - 1]) / (prof[k] - prof[k - 1])
            return s[k - 1] + f * step, True, dark
    return float(s[-1]), False, dark


def tips_to_corners(tips):
    """[(-u, +u), (-v, +v)] -> [+u, +v, -u, -v]."""
    return [np.asarray(tips[0][1], float), np.asarray(tips[1][1], float),
            np.asarray(tips[0][0], float), np.asarray(tips[1][0], float)]


def corners_to_tips(cs):
    return [(cs[2], cs[0]), (cs[3], cs[1])]


def corner_features(cand, norm, theta_deg, h_ref):
    """
    Candidates and descriptors for the four corners of one measured indent
    (cand["tips"] must be the profile-method tips). Returns
    {"frames": [[T0, e, p] x4], "feats": 4 x n list, "h_ref": h} with every
    candidate expressed relative to T0 in units of h.
    """
    C = np.asarray(cand["centre_px"], float)
    base = tips_to_corners(cand["tips"])
    try:
        hyb, info = _support_tips(norm, C, theta_deg, h_ref)
    except Exception:
        hyb, info = None, None
    hyb_c = tips_to_corners(hyb) if hyb is not None else [None] * 4
    S = info["S"] if isinstance(info, dict) and "S" in info else [None] * 4
    L = info["L"] if isinstance(info, dict) and "L" in info else [None] * 4
    kinds = info["corner_kinds"] if isinstance(info, dict) and "corner_kinds" in info else {}
    sigma = info["sigma_px"] if isinstance(info, dict) and "sigma_px" in info else None
    d1, d2 = cand["d1_px"], cand["d2_px"]
    frames, feats = [], []
    dark = None
    for k, key in enumerate(CORNER_KEYS):
        T0 = base[k]
        e = T0 - C
        e = e / max(np.linalg.norm(e), 1e-9)
        p = np.array([-e[1], e[0]])
        rel = lambda X: (float(np.dot(X - T0, e) / h_ref), float(np.dot(X - T0, p) / h_ref))
        f = []
        miss = 0.0
        for lv in (0.4, 0.6, 0.7):
            dist, ok, dk = _edge_distance_level(norm, C, e, h_ref, lv)
            dark = dk if dark is None else dark
            if ok:
                f.append(rel(C + dist * e)[0])
            else:
                f.append(0.0); miss = 1.0
        f.append(miss)
        hm = 0.0 if hyb_c[k] is not None else 1.0
        for X in (hyb_c[k], S[k], L[k]):
            f.extend(rel(X) if X is not None else (0.0, 0.0))
        f.extend([hm, 0.0 if L[k] is not None else 1.0])
        kd = kinds.get(key) or {}
        f.append((kd.get("angle_deg", 90.0) - 90.0) / 30.0)
        f.append((sigma if sigma is not None else 1.0) / h_ref)
        f.append((128.0 - (dark if dark is not None else 20.0)) / 128.0)
        t = kd.get("type", "")
        f.extend([1.0 if t.startswith("rounded") else 0.0,
                  1.0 if t.startswith("extended") else 0.0,
                  1.0 if t.startswith("irregular") else 0.0])
        opp = base[(k + 2) % 4]
        f.append(float((np.linalg.norm(T0 - C) - np.linalg.norm(opp - C)) / h_ref))
        f.append(float((d1 - d2) / max(d1 + d2, 1e-9)))
        frames.append([T0.tolist(), e.tolist(), p.tolist()])
        feats.append(f)
    return {"frames": frames, "feats": feats, "h_ref": float(h_ref)}


def _set_tips(c, tips, ppm, load_kgf, method):
    """Recalculate an indent's numbers from four tips (no 'edited' mark)."""
    (a1, a2), (b1, b2) = [(np.asarray(a, float), np.asarray(b, float)) for a, b in tips]
    d1 = float(np.linalg.norm(a2 - a1)); d2 = float(np.linalg.norm(b2 - b1))
    centre = _line_intersection_pts(a1, a2, b1, b2)
    d_mm = (d1 + d2) / 2 / ppm
    halves = [(np.linalg.norm(a2 - centre), np.linalg.norm(a1 - centre)),
              (np.linalg.norm(b2 - centre), np.linalg.norm(b1 - centre))]
    half_flags = [f"d{k + 1}" for k, (dp, dm) in enumerate(halves)
                  if min(dp, dm) > 0 and abs(dp - dm) / min(dp, dm) * 100 > HALF_DIAGONAL_WARN_PCT]
    c.update({"tips": [(a1, a2), (b1, b2)], "d1_px": d1, "d2_px": d2,
              "d1_um": d1 / ppm * 1000, "d2_um": d2 / ppm * 1000, "d_um": d_mm * 1000,
              "HV": 1.8544 * load_kgf / d_mm ** 2 if d_mm > 0 else float("nan"),
              "asym_pct": abs(d1 - d2) / ((d1 + d2) / 2) * 100 if d1 + d2 > 0 else 0.0,
              "centre_px": centre, "half_flags": half_flags, "method": method})


def _ridge_fit(X, Y, lam):
    mu = X.mean(axis=0); sd = X.std(axis=0); sd[sd < 1e-9] = 1.0
    Xs = (X - mu) / sd
    b = Y.mean(axis=0)
    W = np.linalg.solve(Xs.T @ Xs + lam * np.eye(X.shape[1]), Xs.T @ (Y - b))
    return {"kind": "ridge", "mu": mu, "sd": sd, "W": W, "b": b, "lambda": lam}


def assistant_predict(model, X):
    """Predicted (along, side) offsets in half-diagonal units, rows of X."""
    X = np.atleast_2d(np.asarray(X, float))
    if model["kind"] == "none":
        return np.zeros((len(X), 2))
    if model["kind"] == "bias":
        return np.tile(np.asarray(model["b"], float), (len(X), 1))
    return ((X - model["mu"]) / model["sd"]) @ model["W"] + model["b"]


def apply_assistant(c, model, ppm, load_kgf):
    """Correct one indent's tips with the trained model; flag unsure corners."""
    cf = c.get("corner_feats")
    if cf is None or model is None or model.get("kind") in (None, "none"):
        return False
    X = np.array(cf["feats"], float)
    off = assistant_predict(model, X)
    h = cf["h_ref"]
    unusual = np.zeros(4, bool)
    if model.get("kind") == "ridge":
        z = np.abs((X[:, _OOD_FEATURES] - model["mu"][_OOD_FEATURES]) /
                   model["sd"][_OOD_FEATURES])
        unusual = z.max(axis=1) > ASSIST_UNUSUAL_Z
    new, flags = [], []
    for k, ((T0, e, p), (a, s_)) in enumerate(zip(cf["frames"], off)):
        T0, e, p = np.array(T0), np.array(e), np.array(p)
        corr = h * (a * e + s_ * p)
        limit = max(3.0, ASSIST_LARGE_CORR_FRACTION * h,
                    1.5 * model.get("corr_p99", 0.0) * h)
        big = np.linalg.norm(corr) > limit
        # Never trust the model outside what it has learned: an unusual corner
        # or a very large correction keeps the profile tip and is flagged.
        if unusual[k] or big:
            new.append(T0)
            why = "unlike the training examples" if unusual[k] else \
                f"would move the tip {np.linalg.norm(corr):.1f} px"
            flags.append(f"{CORNER_KEYS[k]}: assistant unsure ({why}); profile tip kept")
        else:
            new.append(T0 + corr)
    _set_tips(c, corners_to_tips(new), ppm, load_kgf, f"assistant {model.get('version', '?')}")
    c["assist_flags"] = flags
    return True


# ----- dataset -------------------------------------------------------------------
def _image_id(path):
    import hashlib
    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    return hashlib.sha1(f"{os.path.abspath(path)}|{size}".encode("utf-8")).hexdigest()[:10]


def export_review_labels(piece, dataset_dir=None):
    """Save every reviewed (edited or confirmed) indent of one image to the
    dataset folder: colour patch, normalised patch, and a JSON label file.
    Re-saving the same image replaces its earlier labels. Returns count."""
    dataset_dir = dataset_dir or assistant_config()["dataset_dir"]
    stem = os.path.splitext(os.path.basename(piece["path"]))[0]
    iid = _image_id(piece["path"])
    folder = os.path.join(dataset_dir, f"{stem}_{iid}")
    STORAGE.makedirs(folder)
    for fn in STORAGE.listdir(folder):
        if fn.startswith("indent_"):
            STORAGE.remove(os.path.join(folder, fn))
    n = 0
    import datetime
    for c in piece.get("measured", []):
        if c.get("review") not in ("edited", "confirmed") or c.get("corner_feats") is None:
            continue
        lab = str(c.get("label", n + 1))
        rec = {"tool": ASSIST_TAG, "image": piece["path"], "image_id": iid,
               "indent": lab, "row": c.get("row"), "col": c.get("col"),
               "review": c["review"], "ppm": piece["cal"]["px_per_mm"],
               "load_kgf": piece["inputs"]["load"], "theta_deg": c.get("theta_deg"),
               "h_ref": c["corner_feats"]["h_ref"],
               "patch_xy": [float(v) for v in c.get("patch_xy", (0, 0))],
               "base_tips": [[list(map(float, a)), list(map(float, b))]
                             for a, b in c["profile_tips"]],
               "label_tips": [[list(map(float, a)), list(map(float, b))] for a, b in c["tips"]],
               "frames": c["corner_feats"]["frames"], "features": c["corner_feats"]["feats"],
               "feature_names": FEATURE_NAMES,
               "saved": f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}"}
        STORAGE.write_text(os.path.join(folder, f"indent_{lab}.json"), json.dumps(rec))
        if "patch" in c:
            STORAGE.write_bytes(os.path.join(folder, f"indent_{lab}.png"), encode_image(c["patch"]))
        if "norm_patch" in c:
            STORAGE.write_bytes(os.path.join(folder, f"indent_{lab}_norm.png"),
                                encode_image(c["norm_patch"]))
        n += 1
    return n


def load_assistant_dataset(dataset_dir=None):
    """All labelled indents in the dataset folder (list of dicts)."""
    dataset_dir = dataset_dir or assistant_config()["dataset_dir"]
    recs = []
    if not STORAGE.isdir(dataset_dir):
        return recs
    for root, files in STORAGE.walk(dataset_dir):
        for fn in sorted(files):
            if fn.startswith("indent_") and fn.endswith(".json"):
                try:
                    r = json.loads(STORAGE.read_text(os.path.join(root, fn)))
                    if r.get("feature_names") == FEATURE_NAMES:
                        recs.append(r)
                except Exception:
                    pass
    return recs


def _dataset_arrays(recs):
    """Per-corner rows: X features, Y = label offsets (along, side) / h."""
    X, Y, groups, owner = [], [], [], []
    for i, r in enumerate(recs):
        lab = tips_to_corners([(np.array(a), np.array(b)) for a, b in r["label_tips"]])
        for k in range(4):
            T0, e, p = (np.array(v) for v in r["frames"][k])
            X.append(r["features"][k])
            Y.append([np.dot(lab[k] - T0, e) / r["h_ref"], np.dot(lab[k] - T0, p) / r["h_ref"]])
            groups.append(r["image_id"]); owner.append(i)
    return np.array(X, float), np.array(Y, float), np.array(groups), np.array(owner)


def _errors(recs, owner, Y, P):
    """Corner errors (px) and per-indent |HV error| (%) for predictions P."""
    corner_px, hv_pct = [], []
    for i, r in enumerate(recs):
        rows = np.where(owner == i)[0]
        if len(rows) != 4:
            continue
        h = r["h_ref"]
        pred, lab = [], []
        for j, k in enumerate(rows):
            T0, e, p = (np.array(v) for v in r["frames"][j])
            pred.append(T0 + h * (P[k, 0] * e + P[k, 1] * p))
            lab.append(T0 + h * (Y[k, 0] * e + Y[k, 1] * p))
            corner_px.append(float(np.linalg.norm(pred[-1] - lab[-1])))
        dp = (np.linalg.norm(pred[0] - pred[2]) + np.linalg.norm(pred[1] - pred[3])) / 2
        dl = (np.linalg.norm(lab[0] - lab[2]) + np.linalg.norm(lab[1] - lab[3])) / 2
        hv_pct.append(abs((dl / dp) ** 2 - 1) * 100)
    return np.array(corner_px), np.array(hv_pct)


def train_assistant(recs, log=None):
    """
    Fit and honestly test the assistant. Testing leaves out ONE IMAGE at a
    time (falls back to 5 folds of indents with a single image), trains on
    the rest and measures error on the left-out part, for: no correction,
    constant offset, and ridge regression (lambda chosen by the same test).
    Returns (model_dict, report_text).
    """
    import datetime
    log = log if log is not None else []
    X, Y, groups, owner = _dataset_arrays(recs)
    ug = sorted(set(groups))
    if len(ug) >= 2:
        folds = [np.isin(groups, [g]) for g in ug]
        how = f"leave-one-image-out over {len(ug)} images"
    else:
        ind = np.unique(owner)
        rng = np.random.RandomState(0)                    # fixed: reproducible
        perm = rng.permutation(ind)
        folds = [np.isin(owner, perm[k::5]) for k in range(min(5, len(ind)))]
        how = "5-fold over indents of ONE image (optimistic: add a second image)"

    def cv_predict(fit):
        P = np.zeros_like(Y)
        for test in folds:
            m = fit(X[~test], Y[~test])
            P[test] = assistant_predict(m, X[test])
        return P
    results = {}
    results["none"] = (np.zeros_like(Y), {"kind": "none"})
    results["bias"] = (cv_predict(lambda a, b: {"kind": "bias", "b": b.mean(axis=0)}), None)
    best_lam, best_err, best_P = None, np.inf, None
    for lam in ASSIST_RIDGE_LAMBDAS:
        P = cv_predict(lambda a, b, lam=lam: _ridge_fit(a, b, lam))
        err = _errors(recs, owner, Y, P)[0].mean()
        if err < best_err:
            best_lam, best_err, best_P = lam, err, P
    results["ridge"] = (best_P, None)
    stats = {}
    for name, (P, _) in results.items():
        cp, hv = _errors(recs, owner, Y, P)
        stats[name] = {"corner_mean_px": float(cp.mean()), "corner_median_px": float(np.median(cp)),
                       "corner_p90_px": float(np.percentile(cp, 90)),
                       "hv_mean_pct": float(hv.mean()), "hv_p90_pct": float(np.percentile(hv, 90))}
    # Choose the simplest model that is clearly better than the simpler one.
    chosen = "none"
    for cand_ in ("bias", "ridge"):
        if stats[cand_]["corner_mean_px"] < stats[chosen]["corner_mean_px"] * (1 - ASSIST_MIN_GAIN_PCT / 100):
            chosen = cand_
    version = f"{datetime.datetime.now():%Y%m%d-%H%M%S}"
    if chosen == "ridge":
        model = _ridge_fit(X, Y, best_lam)
    elif chosen == "bias":
        model = {"kind": "bias", "b": Y.mean(axis=0)}
    else:
        model = {"kind": "none"}
    # Size of corrections seen in training: larger predicted corrections are
    # treated as "unsure" when the assistant is applied.
    model["corr_p99"] = float(np.percentile(np.linalg.norm(Y, axis=1), 99))
    model.update({"version": version, "tag": ASSIST_TAG, "feature_names": FEATURE_NAMES,
                  "n_images": len(ug), "n_indents": len(recs), "n_corners": int(len(Y)),
                  "test": how, "stats": stats, "chosen": chosen, "lambda": best_lam})
    names = {"none": "No correction (your current method)", "bias": "Constant offset",
             "ridge": f"Ridge model (lambda {best_lam:g})"}
    lines = [f"Training data: {len(recs)} indents ({len(Y)} corners) from {len(ug)} image(s).",
             f"Test: {how}. Errors are against YOUR labels, on data the model did not see.", "",
             f"{'Method':38s} {'corner error px':>22s} {'|HV error| %':>16s}",
             f"{'':38s} {'mean / median / 90%':>22s} {'mean / 90%':>16s}"]
    for name in ("none", "bias", "ridge"):
        s_ = stats[name]
        lines.append(f"{names[name]:38s} {s_['corner_mean_px']:6.2f} / {s_['corner_median_px']:5.2f}"
                     f" / {s_['corner_p90_px']:5.2f}   {s_['hv_mean_pct']:6.2f} / {s_['hv_p90_pct']:5.2f}"
                     + ("   <- chosen" if name == chosen else ""))
    lines.append("")
    if chosen == "none":
        lines.append("Result: neither model beat your current method by at least "
                     f"{ASSIST_MIN_GAIN_PCT:g} %. The assistant stays OFF. Review more images "
                     "(especially ones with errors) and train again.")
    else:
        gain = 100 * (1 - stats[chosen]["corner_mean_px"] / stats["none"]["corner_mean_px"])
        lines.append(f"Result: {names[chosen]} reduces the mean corner error by {gain:.0f} % "
                     f"on unseen data. Model version {version}.")
        if chosen == "bias":
            b = model["b"]
            lines.append(f"It moves every tip {b[0]:+.3f} x half-diagonal along the diagonal and "
                         f"{b[1]:+.3f} sideways (a systematic difference between the method and "
                         f"your placement).")
    if len(ug) < 3:
        lines.append("Note: with fewer than 3 images the test result is uncertain; it improves "
                     "as you review more images.")
    log.extend(lines)
    return model, "\n".join(lines)


def save_assistant_model(model):
    STORAGE.makedirs(assistant_home())
    out = {k: (v.tolist() if isinstance(v, np.ndarray) else v) for k, v in model.items()}
    STORAGE.write_text(assistant_model_path(), json.dumps(out, indent=1))


# =============================================================================
#     STAGE ENTRY POINTS: measure -> (the interface asks the user) -> apply
# =============================================================================
# Any interface (desktop windows, web page, or a script with no windows) uses
# these. The pattern for the interactive stages is:
#   info = stageN_analyse(...)          measure; returns what needs deciding
#   ... the interface shows info["overlay"] etc. and asks the user ...
#   result = stageN_finish / _decide / _calibrate(info, <decision>, log)
# Log lines are written in the same order as in the original program.

def stage1_analyse(image_path, log=None, image=None):
    """
    Stage 1: load the image (or use `image`, an already-decoded BGR array),
    isolate the sample and fit its axes. Saves '<image>_stage1_axes.png' if
    SAVE_CHECK_FILES. Returns a dict with full, preview, scale, axes,
    overlay, auto_ok (True if quick mode may skip the confirmation) and
    question (text for the confirmation).
    """
    log = log if log is not None else []
    full = load_image(image_path) if image is None else image
    preview, scale = make_preview(full)
    log.append(f"Image: {image_path}")
    log.append(f"Full size: {full.shape[1]} x {full.shape[0]} px; "
               f"preview scale {scale:.4f}")

    mask, contour, thr = isolate_sample(full, preview)
    log.append(f"Sample threshold: {thr:.1f} "
               f"({'auto/Otsu' if SAMPLE_THRESHOLD_OVERRIDE is None else 'manual'})")
    log.append(f"Sample area: {int(mask.sum() // 255)} px")

    axes = find_sample_axes(contour, full.shape)
    axes["sample_mask"] = mask   # kept for indent detection (Stage 3)
    o = axes["origin_px"]
    log.append(f"Origin (image px): ({o[0]:.2f}, {o[1]:.2f})")
    log.append(f"X unit vector: ({axes['x_unit'][0]:.5f}, {axes['x_unit'][1]:.5f})")
    log.append(f"Y unit vector: ({axes['y_unit'][0]:.5f}, {axes['y_unit'][1]:.5f})")
    log.append(f"Sample tilt vs image frame: {axes['sample_tilt_deg']:.3f} deg")
    log.append(f"Angle between fitted bottom and left edges: "
               f"{axes['edge_angle_deg']:.3f} deg "
               f"(deviation from 90: {axes['edge_angle_deviation_deg']:.3f} deg)")
    log.append(f"Edge fit RMS residual: bottom {axes['bottom_rms_px']:.2f} px, "
               f"left {axes['left_rms_px']:.2f} px "
               f"({len(axes['bottom_points'])} / {len(axes['left_points'])} points used)")
    if axes["edge_angle_warning"]:
        log.append(f"WARNING: edge angle deviates from 90 deg by more than "
                   f"{EDGE_ANGLE_TOLERANCE_DEG} deg. Check the overlay.")

    overlay = draw_axes_overlay(preview, scale, axes)
    base = os.path.splitext(image_path)[0]
    if SAVE_CHECK_FILES:
        STORAGE.write_bytes(base + "_stage1_axes.png", encode_image(overlay))
    q = ("Yellow = fitted bottom edge, cyan = fitted left edge, "
         "magenta dot = origin (0,0), red = X axis, green = Y axis.\n"
         "Is the coordinate system correct?")
    if axes["edge_angle_warning"]:
        q = (f"WARNING: edges deviate {axes['edge_angle_deviation_deg']:.1f} deg "
             f"from square.\n") + q
    return {"full": full, "preview": preview, "scale": scale, "axes": axes,
            "overlay": overlay, "auto_ok": not axes["edge_angle_warning"], "question": q}


def stage2_analyse(full_img, preview, scale, log=None, ocr=None):
    """
    Stage 2: find and measure the scale bar and read its label.
    `ocr(full_img, text_box) -> (value_mm or None, raw_text, message)` reads
    the label; default = Tesseract via pytesseract (the web version passes
    its own reader). Returns a dict with value_mm (None if unread),
    length_px, the label crop for the confirmation, and the measurement.
    """
    log = log if log is not None else []
    ocr = ocr or ocr_scale_label
    loc = locate_scalebar(preview, scale)
    meas = measure_bar_length(full_img, loc["bar_box"])
    value_mm, raw, ocr_msg = ocr(full_img, loc["text_box"])

    chosen = meas["outer_px"]
    if SCALEBAR_MEASURE == "cap_centers" and meas["cap_centers_px"]:
        chosen = meas["cap_centers_px"]
    log.append(f"Scale bar box (full px): {loc['bar_box']}")
    log.append(f"Bar length, outer edges: {meas['outer_px']:.2f} px")
    if meas["cap_centers_px"]:
        log.append(f"Bar length, cap centres: {meas['cap_centers_px']:.2f} px "
                   f"(cap width ~{meas['cap_width_px']:.1f} px)")
    log.append(f"Measurement convention: {SCALEBAR_MEASURE}")
    log.append(f"OCR: {ocr_msg}")
    cx, cy, cw, ch = _clip_box(loc["all_box"], full_img.shape)
    if value_mm is None:
        info = (f"Could not read the label automatically ({ocr_msg}).\n"
                f"Please type the scale bar value in mm.")
    else:
        info = (f"Scale bar detected: {value_mm:g} mm = {chosen:.2f} px "
                f"({chosen / value_mm:.2f} px/mm).\nCorrect? Edit either field if not.")
    return {"loc": loc, "meas": meas, "value_mm": value_mm, "raw": raw, "ocr_msg": ocr_msg,
            "length_px": chosen, "crop": full_img[cy:cy + ch, cx:cx + cw], "question": info,
            "auto_ok": value_mm is not None}


def stage2_calibrate(info, value_mm=None, length_px=None, log=None, user_checked=False):
    """
    Stage 2 result. With user_checked=True, value_mm/length_px are what the
    user confirmed or typed; otherwise the automatic values are used (an
    unread label then raises an error, as there is nobody to ask).
    """
    log = log if log is not None else []
    if user_checked:
        if (info["value_mm"] is None or abs(value_mm - info["value_mm"]) > 1e-12
                or abs(length_px - info["length_px"]) > 1e-9):
            log.append(f"User entered/edited scale: {value_mm:g} mm = {length_px:.2f} px")
    else:
        value_mm, length_px = info["value_mm"], info["length_px"]
        if value_mm is None:
            raise RuntimeError("Scale value could not be read and no dialog is allowed.")
    px_per_mm = length_px / value_mm
    log.append(f"CALIBRATION: {value_mm:g} mm = {length_px:.2f} px -> {px_per_mm:.3f} px/mm "
               f"({1000 / px_per_mm:.4f} µm/px)")
    return {"px_per_mm": px_per_mm, "value_mm": value_mm, "length_px": length_px,
            "measurement": info["meas"], "exclude_box": info["loc"]["all_box"],
            "ocr_raw": info["raw"]}


def stage34_analyse(image_path, full, preview, scale, axes, cal, rows, cols, log=None):
    """
    Stages 3-4: find dark candidates and classify them (green / orange /
    red). Saves the check files if SAVE_CHECK_FILES. Returns a dict with the
    candidates, norm image, reference area, overlay, and counts; auto_ok is
    True if quick mode may skip the review (count matches, nothing orange).
    """
    log = log if log is not None else []
    expected = rows * cols
    cands, norm = detect_candidates(full, axes, cal, scale, log)
    cands, ref_area = filter_candidates(cands, expected, cal, log)
    overlay = draw_candidates_overlay(preview, scale, cands, expected)
    base = os.path.splitext(image_path)[0]
    if SAVE_CHECK_FILES:
        STORAGE.write_bytes(base + "_stage4_candidates.png", encode_image(overlay))
        save_candidate_table(base + "_candidates_debug.csv", cands, cal["px_per_mm"])
    n_auto = sum(c["status"] in INCLUDED_STATUSES for c in cands)
    n_orange = sum(colour_class(c) == "orange" for c in cands)
    return {"candidates": cands, "ref_area_px": ref_area, "norm": norm, "overlay": overlay,
            "expected": expected, "n_auto": n_auto, "n_orange": n_orange,
            "auto_ok": n_auto == expected and n_orange == 0}


def stage34_finish(image_path, preview, scale, info, log=None, reviewed=False):
    """
    Stages 3-4 result after the (optional) review, which changes candidate
    statuses in place. Orange candidates left undecided are excluded.
    """
    log = log if log is not None else []
    cands, expected = info["candidates"], info["expected"]
    if reviewed and SAVE_CHECK_FILES:
        # Save the reviewed result as well, so the PNG matches what was approved.
        overlay = draw_candidates_overlay(preview, scale, cands, expected)
        base = os.path.splitext(image_path)[0]
        STORAGE.write_bytes(base + "_stage4_candidates.png", encode_image(overlay))
    n_left = sum(colour_class(c) == "orange" for c in cands)
    if n_left:      # only possible when no review window was shown
        log.append(f"WARNING: {n_left} undecided (orange) candidates were not "
                   f"reviewed and are EXCLUDED.")
    n_inc = sum(c["status"] in INCLUDED_STATUSES for c in cands)
    log.append(f"Indents passed to grid check: {n_inc} (expected {expected})")
    return {"candidates": cands, "ref_area_px": info["ref_area_px"], "norm": info["norm"]}


def stage5_analyse(det, rows, cols, axes, cal, log=None):
    """Stage 5: fit the grid. If grid["mismatch"] the user must choose
    'abort', 'continue' or 'blanks' (stage5_decide)."""
    log = log if log is not None else []
    grid = build_grid(det["candidates"], rows, cols, axes, cal["px_per_mm"], log)
    grid["choice"] = "complete"
    return grid


def stage5_decide(grid, choice, log=None):
    """Apply the mismatch decision. Returns the grid, or None for 'abort'."""
    log = log if log is not None else []
    grid["choice"] = choice
    names = {"abort": "ABORT (no output written)",
             "continue": "CONTINUE ANYWAY (detected indents only)",
             "blanks": "CONTINUE WITH BLANKS (missing positions get an empty HV)"}
    log.append(f"MISMATCH decision: {names[choice]}")
    return None if choice == "abort" else grid


def analyse_image(image_path, rows, cols, load_kgf, mag=100, log=None, image=None,
                  ocr=None, mismatch_choice="blanks"):
    """
    The whole pipeline with no user interaction (automatic decisions as in
    the program's non-interactive mode). Returns the image's 'piece' (all
    results, ready for stitching, editing and the assistant) or None if a
    mismatch with mismatch_choice='abort'. Useful for batch runs and tests.
    """
    log = log if log is not None else []
    s1 = stage1_analyse(image_path, log, image=image)
    full, preview, scale, axes = s1["full"], s1["preview"], s1["scale"], s1["axes"]
    cal = stage2_calibrate(stage2_analyse(full, preview, scale, log, ocr=ocr), log=log)
    det = stage34_finish(image_path, preview, scale,
                         stage34_analyse(image_path, full, preview, scale, axes, cal, rows, cols,
                                         log), log)
    log.append("--- Stage 5: grid ---")
    grid = stage5_analyse(det, rows, cols, axes, cal, log)
    if grid["mismatch"]:
        grid = stage5_decide(grid, mismatch_choice, log)
        if grid is None:
            return None
    log.append("--- Stage 6: diagonals and HV ---")
    v = {"rows": rows, "cols": cols, "load": load_kgf, "mag": mag}
    measured = run_stage6(det, grid, cal, load_kgf, log)
    log.append("--- Stage 7: output ---")
    paths, n_hv, n_blank, results = run_stage7(image_path, v, full, axes, cal, det, grid,
                                               measured, log)
    log.append(f"DONE: {n_hv} indents processed" + (f" + {n_blank} blank" if n_blank else "")
               + ".")
    return finish_piece(image_path, v, full, det, grid, results, cal, paths, preview, scale,
                        axes, measured, log)


def finish_piece(image_path, inputs, full, det, grid, results, cal, paths, preview, scale,
                 axes, measured, log):
    """Bundle one analysed image as a 'piece' (patches for Individual Edit,
    everything for stitching, the data windows and the assistant)."""
    store_indent_patches(full, measured, det["ref_area_px"], det["norm"])
    piece = make_piece(image_path, inputs, grid, results, cal, paths, preview, scale, axes)
    piece["data"] = (image_path, inputs, grid, results, cal, paths)
    piece["map"] = (preview, scale, axes)
    piece["measured"] = measured
    piece["det_cands"] = list(det["candidates"])
    for c in piece["det_cands"]:
        c.pop("bbox", None)
    piece["log"] = list(log)
    return piece
