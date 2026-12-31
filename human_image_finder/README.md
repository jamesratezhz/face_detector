# Face Image Finder

A small Python GUI app that scans a folder for JPG/JPEG images containing
a **face**, lists the matches, previews them with face boxes, and copies
the found files to an output folder you choose.

> Only faces count. Photos showing a body/torso without a visible head
> are **not** matched (an earlier version detected whole people/bodies).

## Install

```powershell
cd C:\Users\J\Documents\Zed_Projects\human_image_finder
pip install -r requirements.txt
```

Or double-click `run.bat` (it installs dependencies on first run).

## Run

```powershell
python human_finder.py
```

## Project layout

| File | Role |
|---|---|
| `human_finder.py` | Entry point (launches the UI) |
| `ui.py` | Tkinter window, results list, preview, background-thread glue |
| `backend.py` | Detection backends, folder scanning, file copying — no GUI code |

## How to use

1. **Input folder** → Browse… and pick the folder containing your JPGs.
2. (Optional) **Output folder** → Browse… and pick/create the destination.
3. Adjust options:
   - *Include subfolders* — scan nested folders too.
   - *Also scan PNG/BMP/WebP* — off by default; the app focuses on JPG/JPEG.
   - *Preserve folder structure* — recreated under the output folder when copying.
   - *Detector* — **Auto** uses YuNet if available, otherwise the built-in Haar cascades.
   - *Confidence* — lower finds more faces (and more false positives).
4. Press **Scan folder**. Results appear in the list as they are found,
   with a progress bar and status line. Scanning runs in the background,
   so the window stays responsive.
5. Click a row to preview the image (green boxes = detected faces).
   Click the ✓ column to select/deselect individual files, or use
   *Select all / Select none*.
6. Press **Copy selected to output** (or **Copy all found**).
   Existing files with the same name are kept — copies get a `_1`, `_2`, … suffix.

## Detection backends (face only)

| Backend | Accuracy | Needs download? |
|---|---|---|
| YuNet (OpenCV DNN face detector) | High — angled and profile-ish faces, small faces | Yes, ~340 KB model into `./models` on first run, then offline |
| Haar cascades (OpenCV built-in, frontal + profile) | Medium — mainly upright, front-facing faces | No, works fully offline |

Leave the detector on **Auto**: it tries YuNet first and automatically
falls back to Haar if the model cannot be downloaded (e.g. no internet).

> Note: `requirements.txt` pins `opencv-python>=4.8,<5` — the tested
> 4.x series, which ships both YuNet support and the Haar cascades.

## Notes

- Corrupt/unreadable images are skipped silently.
- Copying runs in the background; a dialog confirms how many files were copied.
- Windows only for the *Open output folder* button (`os.startfile`).
