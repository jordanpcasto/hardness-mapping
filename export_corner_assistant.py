"""
Export the Corner Assistant's training data and model into ONE file.

What it does
------------
* Finds your assistant folder:  C:\\Users\\<you>\\HV_corner_assistant
* Reads config.json to find the dataset folder (also if you moved it,
  e.g. to OneDrive, with "Change..." in the Corner Assistant window).
* Collects every reviewed indent (indent_*.json: features, corner frames,
  your corrected tip positions), the trained model (model.json, including
  its "stats" section) and, optionally, the indent images.
* Writes  hv_corner_assistant_bundle.json  next to this script.

It ONLY READS your files: nothing in the assistant folder is changed,
moved or deleted, so that folder stays as your backup.

How to run: open this file in IDLE and press F5 (or double-click it).
"""

# --------------------------- settings -----------------------------------------
# Include the indent crops (PNG, stored as text inside the bundle). Training
# only needs the numbers; set to False if the bundle gets too large.
INCLUDE_PATCH_IMAGES = True

# Leave as None to use the standard location; otherwise give a folder path,
# e.g. r"C:\Users\jorda\HV_corner_assistant"
ASSISTANT_FOLDER = None
# -------------------------------------------------------------------------------

import base64
import datetime
import json
import os
import sys


def main():
    home = ASSISTANT_FOLDER or os.path.join(os.path.expanduser("~"), "HV_corner_assistant")
    if not os.path.isdir(home):
        print(f"Assistant folder not found:\n  {home}\n"
              f"Has the Corner Assistant been used on this computer and user account?")
        return 1

    config = {}
    try:
        with open(os.path.join(home, "config.json"), "r", encoding="utf-8") as f:
            config = json.load(f)
    except Exception:
        pass
    dataset_dir = config.get("dataset_dir") or os.path.join(home, "dataset")

    model = None
    try:
        with open(os.path.join(home, "model.json"), "r", encoding="utf-8") as f:
            model = json.load(f)
    except Exception:
        print("Note: no trained model (model.json) found; exporting the labels only.")

    reports = {}
    for fn in sorted(os.listdir(home)):
        if fn.startswith("training_report_") and fn.endswith(".txt"):
            with open(os.path.join(home, fn), "r", encoding="utf-8") as f:
                reports[fn] = f.read()

    records, images, skipped = [], set(), 0
    if not os.path.isdir(dataset_dir):
        print(f"Dataset folder not found:\n  {dataset_dir}")
    else:
        for root, _, files in os.walk(dataset_dir):
            for fn in sorted(files):
                if not (fn.startswith("indent_") and fn.endswith(".json")):
                    continue
                path = os.path.join(root, fn)
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        rec = json.load(f)
                except Exception:
                    skipped += 1
                    continue
                rec["_source_folder"] = os.path.basename(root)
                if INCLUDE_PATCH_IMAGES:
                    stem = fn[:-5]                                   # "indent_12"
                    for key, png in (("patch_png_b64", stem + ".png"),
                                     ("norm_patch_png_b64", stem + "_norm.png")):
                        p = os.path.join(root, png)
                        if os.path.isfile(p):
                            with open(p, "rb") as f:
                                rec[key] = base64.b64encode(f.read()).decode("ascii")
                records.append(rec)
                images.add(rec.get("image_id", rec["_source_folder"]))

    bundle = {
        "bundle_format": "hv-corner-assistant-bundle-1",
        "exported": f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}",
        "assistant_folder": home,
        "dataset_folder": dataset_dir,
        "config": config,
        "model": model,
        "training_reports": reports,
        "includes_patch_images": INCLUDE_PATCH_IMAGES,
        "n_records": len(records),
        "n_images": len(images),
        "records": records,
    }
    here = os.path.dirname(os.path.abspath(sys.argv[0] if sys.argv[0] else __file__))
    out = os.path.join(here, "hv_corner_assistant_bundle.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(bundle, f)

    size_mb = os.path.getsize(out) / 1e6
    n_ed = sum(r.get("review") == "edited" for r in records)
    print("Export finished.")
    print(f"  Labelled indents: {len(records)} from {len(images)} image(s) "
          f"({n_ed} corrected by you, {len(records) - n_ed} confirmed correct)"
          + (f"; {skipped} unreadable file(s) skipped" if skipped else ""))
    if model:
        print(f"  Trained model: version {model.get('version')} ({model.get('chosen')}), "
              f"{model.get('n_indents')} indents from {model.get('n_images')} image(s)")
        print("  Model test results (stats):")
        for name, s in (model.get("stats") or {}).items():
            print(f"    {name:6s} corner error mean {s['corner_mean_px']:.2f} px, "
                  f"|HV error| mean {s['hv_mean_pct']:.2f} %")
    print(f"  Bundle: {out}  ({size_mb:.1f} MB)")
    if size_mb > 50 and INCLUDE_PATCH_IMAGES:
        print("  Tip: set INCLUDE_PATCH_IMAGES = False at the top of this script for a much "
              "smaller file (training only needs the numbers).")
    return 0


if __name__ == "__main__":
    code = main()
    try:
        input("\nPress Enter to close.")
    except EOFError:
        pass
    sys.exit(code)
