# Vickers HV Mapping Tool — web version (prototype 0.6.0)

Finds every Vickers indent in a stitched micrograph, measures the diagonals and
calculates HV — in the browser. The measurement engine is `hv_core.py`, **the same
file as the desktop program**, running in the browser through
[Pyodide](https://pyodide.org) (Python compiled for the web). Images are processed on
the user's own computer and are never uploaded.

## Files (keep them all in one folder)

| File | What it is |
|---|---|
| `index.html`, `style.css`, `app.js` | the page: image list, settings, steps, review editor, results |
| `viewer.js` | the zoomable image viewer used by every step |
| `edit.js` | Individual Edit (drag tips by hand) |
| `assistant.js`, `store.js` | the Corner Assistant and its data in the browser |
| `stitch.js`, `cmap.js`, `model3d.js` | stitching, colour map, 3D model |
| `home.js`, `compare.js` | Home tab (summary, PDF report) and Compare tab |
| `worker.js`, `engine.js` | run the Python engine in the background |
| `hv_web.py` | connects the page to the engine (keeps files in memory) |
| `hv_core.py` | the measurement engine (identical to the desktop version) |
| `corner_tables.json` | pre-computed corner tables (saves ~40 s per analysis) |
| `start_local_server.py` | test the page on your own computer |
| `README.md` | this file |

## Test on your own computer

1. Open `start_local_server.py` in IDLE and press **F5**.
2. Your browser opens the page. The first time, it downloads the Python engine
   (about 30–60 MB; later visits load it from the browser's cache).
3. Choose an image, check the settings, click **Run analysis**.
4. Keep the IDLE window open while you use the page; close it to stop.

(Double-clicking `index.html` does not work: browsers only run the background engine
when the page is served like a website.)

## Check it against the desktop program

Analyse the same image with the same settings in both versions. On the web page,
under **Compare with the desktop version**, choose the `_HV_results.csv` the desktop
program wrote. It reports `IDENTICAL` when every HV matches.

## Publish on GitHub Pages

1. Create a free account at <https://github.com> (if you do not have one).
2. Click **+ → New repository**. Name it, e.g. `hv-mapping-tool`. Choose **Public**
   (GitHub Pages is free for public repositories). Click **Create repository**.
3. On the new repository page click **uploading an existing file**, drag in **all the
   files of this folder**, and click **Commit changes**.
4. Go to **Settings → Pages**. Under *Build and deployment*, Source: **Deploy from a
   branch**, Branch: **main**, folder **/(root)**, click **Save**.
5. After a minute or two the page is live at
   `https://<your-user-name>.github.io/hv-mapping-tool/` (shown on the Pages settings
   screen). Share that link.

Only the program is public. Images analysed on the page stay on each user's computer.
Do not upload your research images or corner-assistant dataset to a public repository
unless you intend to publish them.

## Updating the published page

1. Replace the changed files in the repository (**Add file → Upload files**, drag the
   new versions in, **Commit changes**).
2. Raise the version number in **both** `app.js` and `worker.js`
   (`const APP_VERSION = "web-0.1.0";` → `"web-0.1.1"`), so browsers fetch the new
   files instead of cached old ones.
3. Every change is kept in the repository history, so an older version can always be
   restored.

## Using the page

* **+ Add images**: one or several (for example the pieces you will stitch). Each image
  has its own settings: select it in the list to see or change them (**Apply to all
  images** copies the current settings to every image).
* **Run selected** or **Run all**. Images are analysed one at a time; each image's full
  resolution data is released before the next, so several large images fit in one
  session (tested: six 162-megapixel images in a row, memory levelled off at ~2 GB of the
  4 GB a browser tab allows).
* The **Steps** list shows where the analysis is. With **Quick mode** off (or when a check
  fails) the main viewer asks you to confirm the axes and the scale bar, then opens the
  **indent review**: click a shape to toggle green/red (orange becomes green), click an
  empty spot to add a missed indent, mouse wheel to zoom (full-resolution detail loads
  when zoomed in), drag to pan, Ctrl+Z to undo, Enter to confirm. Confirm stays locked
  until no orange shape is left.
* **Document title** (top centre): click it to rename the selected image or stitched
  sample, like a document name. Every exported file uses it
  (`<title>_HV_results.csv`, `<title>_HV_relief.stl`, ...).
* **Home** (the first tab; results open here): summary statistics (mean with 95 %
  confidence interval, SD and CV, median and quartiles, range, softest and hardest
  indent with their positions, flagged / hand-corrected counts, mean diagonal), the
  hardness distribution, mean hardness along X and along Y, and an example indent (the
  one closest to the median) showing its four corner points and diagonals.
  **Generate Report** exports a PDF with all of this plus the colour map, the indent
  measurements image and the full list of indents.
* **Compare** (last tab): agreement between two sets of hardness values for the same
  indents. Reference and compared can each be: the automatic method, the corner
  assistant (once a model is trained), the current results (including hand edits), or an
  uploaded CSV of X, Y, HV (e.g. from the hardness tester; X/Y in mm from the bottom-left
  corner of the sample; each value is paired with the nearest indent within the
  matching distance). Reports bias, mean / median / RMS % error, largest error, counts
  within ±2/5/10 %, Bland-Altman limits of agreement, R², Lin's concordance (CCC), the
  regression line and paired tests, with a parity plot, a Bland-Altman plot, an error
  histogram and an error map. **Download report (PDF)** and **Paired values (CSV)**.
* Results open as tabs in the centre of the top row: **Table**, **Indent Measurements**
  (the QA image), **Axes**, **Indents**, **Colour map**, **3D model**. The buttons for the
  current view are at the top right (**Download CSV**, **More files ▾**, and the
  view's own exports).
* The **Table** tab shows two tables: the **HV matrix** laid out like the sample (column
  and row headers show the average X and Y), with **Copy values** (the matrix only), and
  **All indents** with every indent's exact X, Y, d1, d2 and HV, with **Copy with
  positions** (that full listing, ready to paste into Excel).
* **Tools → Compare with a desktop CSV** checks the selected image against the desktop
  program's results (`IDENTICAL` when every HV matches).
* **Details** (bottom edge) opens the log and diagnostics; the memory bar (left panel) shows
  how much of the browser's 4 GB the engine has reserved.

* **Individual Edit** (left panel, after an image is analysed): an overview of the sample
  (grey = not reviewed, orange = flagged, blue = corrected, green = confirmed) and the
  selected indent at full resolution. Drag a red tip to where the dark impression really
  ends; **Enter** = "correct, next" (confirms the indent, or accepts your correction);
  arrows = previous/next; Ctrl+Z = undo; **Reset** = back to automatic. **Save** rewrites
  the image's CSV, log and QA image (corrected values are marked † in the table) and
  stores every reviewed indent as a Corner Assistant label.
* **Corner Assistant** (left panel or Tools): shows the labelled indents and the model;
  **Train assistant** (same method and honest image-by-image test as the desktop);
  the on/off switch (only if the model beat the current method; re-run images to apply);
  **Import bundle…** (e.g. `hv_corner_assistant_bundle.json` from the desktop's
  `export_corner_assistant.py`) and **Export bundle** (same format, for backups or the
  desktop).

### Where the Corner Assistant data is kept

In this browser's own storage on this computer (IndexedDB). It stays between visits,
but it is separate for each browser and computer, and clearing the browser's site data
deletes it. **Export a bundle after each review session** and keep copies (computer,
OneDrive, USB). Importing a bundle adds its labels (re-imported indents replace the
same ones) and, if you agree, its model.

* **Stitch images** (left panel, after two or more images are analysed): drag images into
  the layout slots (top row = top of the sample), drag a placed image to move or swap it
  or back to the list to remove it, rotate with ⟲ ⟳, set rows, columns and the gap (e.g.
  saw-cut loss). A to-scale preview updates as you go. **Stitch Images** adds the stitched
  sample to the image list (it cannot be re-run or hand-edited; re-stitch instead).
* **Colour map** and **3D model** are result tabs for any analysed image or the stitched
  sample. Colour map: X/Y resolution (slider or typed), linear or smooth interpolation,
  extrapolation to the sample edges, opacity; **Export matrix CSV**, **Copy matrix**,
  **Save image**. 3D model: vertical scale, base offset (the base under the softest
  point stays the same when the scale changes), resolution, interpolation, extent, model
  colour, hardness colours on the top, background; left-drag rotate, right-drag pan,
  wheel zoom, view cube (click a face or a corner dot); **Export STL** (Z = height, base
  on Z = 0, X/Y = sample mm) and **Save image**.

Known differences from the desktop: text labels in the QA image use a slightly different
font; the corner assistant's internal corner measurements differ from the desktop's in
about the 11th significant digit (a different NumPy build), far below anything that
affects HV, the CSV, or which model training chooses.

## Requirements

A current desktop browser (Chrome, Edge, Firefox or Safari) and an internet connection
for the first load (Pyodide and Tesseract.js come from the jsDelivr CDN). Large
stitched images need a lot of memory: the engine may use up to 4 GB (Pyodide 0.27.7).
In testing, a 50-megapixel image used about 0.7 GB and a 162-megapixel image
(19181 x 8451 px) about 1.8 GB and took about 20 s. Close other tabs for the largest
images; use the desktop version if an image is still too large.
