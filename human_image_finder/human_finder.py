"""
Face Image Finder
Find JPG/JPEG images containing a FACE in a folder, list them, preview
them, and copy the found files to an output folder.

Only faces count: photos showing a body/torso without a visible head are
NOT matched (the previous version detected whole people/bodies).

Detection backends (face only):
  - YuNet (recommended, accurate): OpenCV's DNN face detector.
    First run downloads the small model (~340 KB) into ./models, then
    works offline. Handles angled / profile-ish faces much better.
  - Haar cascade (built-in fallback): frontal + profile cascades shipped
    with OpenCV. No download needed, fully offline, but weaker on
    tilted, turned, small or poorly lit faces.

Run:
  pip install -r requirements.txt
  python human_finder.py
"""

import os
import queue
import shutil
import threading
import tkinter as tk
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:
    import cv2
except ImportError:
    cv2 = None

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:
    Image = ImageDraw = ImageTk = None


IMAGE_EXTENSIONS = {".jpg", ".jpeg"}
ALL_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

@dataclass
class Detection:
    x: int
    y: int
    w: int
    h: int
    conf: float


@dataclass
class FoundImage:
    path: Path
    detections: list = field(default_factory=list)  # list[Detection]
    width: int = 0
    height: int = 0
    selected: bool = True

    @property
    def max_conf(self) -> float:
        return max((d.conf for d in self.detections), default=0.0)


def _iou(a: Detection, b: Detection) -> float:
    x1, y1 = max(a.x, b.x), max(a.y, b.y)
    x2, y2 = min(a.x + a.w, b.x + b.w), min(a.y + a.h, b.y + b.h)
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    union = a.w * a.h + b.w * b.h - inter
    return inter / union if union else 0.0


def _suppress_overlaps(detections: list, iou_threshold: float = 0.4) -> list:
    """Keep the strongest box when two boxes overlap heavily (e.g. the same
    face found by both the frontal and profile Haar cascades)."""
    kept = []
    for det in sorted(detections, key=lambda d: d.conf, reverse=True):
        if all(_iou(det, k) < iou_threshold for k in kept):
            kept.append(det)
    return kept


class HaarFaceDetector:
    """Built-in Haar cascades (frontal + profile). Offline, no download.

    Only faces are reported, so a body without a visible head/face
    will not match. Weaker than YuNet on tilted/turned/small faces.
    """

    name = "Haar cascade (built-in, face only)"

    def __init__(self, confidence: float = 0.5):
        if cv2 is None:
            raise RuntimeError("OpenCV is not installed. Run: pip install opencv-python")
        cascade_dir = cv2.data.haarcascades
        self.cascades = []
        for filename in ("haarcascade_frontalface_default.xml",
                         "haarcascade_profileface.xml"):
            cascade = cv2.CascadeClassifier(os.path.join(cascade_dir, filename))
            if not cascade.empty():
                self.cascades.append(cascade)
        if not self.cascades:
            raise RuntimeError("OpenCV Haar cascade files not found.")
        self.confidence = confidence
        # Haar has no real confidence score; map the slider to minNeighbors
        # (higher confidence -> stricter -> fewer false positives).
        self.min_neighbors = max(3, min(10, round(confidence * 10)))

    def detect(self, image_bgr) -> list:
        gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
        gray = cv2.equalizeHist(gray)
        out = []
        for cascade in self.cascades:
            rects = cascade.detectMultiScale(
                gray, scaleFactor=1.1, minNeighbors=self.min_neighbors,
                minSize=(30, 30),
            )
            for (x, y, w, h) in rects:
                # No native score from Haar; report the slider value so the
                # column stays meaningful-ish instead of a fake 1.00.
                out.append(Detection(int(x), int(y), int(w), int(h),
                                     conf=float(self.confidence)))
        return _suppress_overlaps(out)


YUNET_MODEL_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_detection_yunet/face_detection_yunet_2023mar.onnx"
)
YUNET_MODEL_PATH = Path(__file__).resolve().parent / "models" / "face_detection_yunet_2023mar.onnx"


class YunetFaceDetector:
    """OpenCV YuNet DNN face detector. Accurate; model downloads once.

    Only faces are reported, so a body without a visible head/face
    will not match.
    """

    name = "YuNet (accurate, face only)"

    def __init__(self, confidence: float = 0.6):
        if cv2 is None:
            raise RuntimeError("OpenCV is not installed. Run: pip install opencv-python")
        if not hasattr(cv2, "FaceDetectorYN_create"):
            raise RuntimeError(
                "This OpenCV version has no YuNet face detector.\n"
                "Fix: pip install \"opencv-python>=4.8,<5\"  — or use the Haar detector."
            )
        self.confidence = confidence
        model_path = self._ensure_model()
        self.detector = cv2.FaceDetectorYN_create(
            str(model_path), "", (320, 320),
            score_threshold=float(confidence), nms_threshold=0.3, top_k=5000,
        )

    @staticmethod
    def _ensure_model() -> Path:
        if YUNET_MODEL_PATH.is_file() and YUNET_MODEL_PATH.stat().st_size > 100_000:
            return YUNET_MODEL_PATH
        YUNET_MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
        try:
            urllib.request.urlretrieve(YUNET_MODEL_URL, YUNET_MODEL_PATH)
        except Exception as e:
            raise RuntimeError(
                "Could not download the YuNet face model (internet needed once).\n"
                f"URL: {YUNET_MODEL_URL}\nError: {e}\n"
                "Or choose the Haar detector, which works fully offline."
            ) from e
        return YUNET_MODEL_PATH

    def detect(self, image_bgr) -> list:
        h, w = image_bgr.shape[:2]
        if hasattr(self.detector, "setInputSize"):
            self.detector.setInputSize((w, h))
        result = self.detector.detect(image_bgr)
        # OpenCV returns (retval, faces); some versions return just faces.
        faces = result[1] if isinstance(result, tuple) and len(result) > 1 else result
        out = []
        if faces is None:
            return out
        for face in faces:
            # YuNet row: x, y, w, h, 5 landmarks (10 values), score
            x, y, bw, bh = (int(v) for v in face[:4])
            score = float(face[-1])
            if score < self.confidence:
                continue
            out.append(Detection(x, y, bw, bh, conf=score))
        return out


def make_detector(method: str, confidence: float):
    """method: 'auto' | 'yunet' | 'haar' — all detectors are face-only."""
    if method == "yunet":
        return YunetFaceDetector(max(confidence, 0.5))
    if method == "haar":
        return HaarFaceDetector(confidence)
    # auto: prefer YuNet (accurate), fall back to built-in Haar offline
    try:
        return YunetFaceDetector(max(confidence, 0.5))
    except Exception:
        return HaarFaceDetector(confidence)


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------

class FaceFinderApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Face Image Finder — find JPGs containing a face")
        self.geometry("1080x680")
        self.minsize(820, 520)

        if cv2 is None:
            messagebox.showerror(
                "Missing dependency",
                "OpenCV is not installed.\n\nRun:\n  pip install -r requirements.txt",
            )
        if Image is None:
            messagebox.showerror(
                "Missing dependency",
                "Pillow is not installed.\n\nRun:\n  pip install -r requirements.txt",
            )

        self.input_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.recursive_var = tk.BooleanVar(value=True)
        self.preserve_var = tk.BooleanVar(value=False)
        self.include_png_var = tk.BooleanVar(value=False)
        self.method_var = tk.StringVar(value="Auto (YuNet if available, else Haar)")
        self.conf_var = tk.DoubleVar(value=0.60)

        self.results: list = []          # list[FoundImage]
        self._item_by_id: dict = {}      # tree iid -> FoundImage
        self._queue: queue.Queue = queue.Queue()
        self._scanning = False
        self._preview_photo = None
        self._preview_source = None      # (PIL image, detections) of selected row
        self._preview_after_id = None

        self._build_ui()
        self.after(80, self._poll_queue)
        self.after(120, self._init_sash)

    # -- layout -------------------------------------------------------------

    def _build_ui(self):
        pad = {"padx": 6, "pady": 4}

        # Folders
        folders = ttk.LabelFrame(self, text="Folders")
        folders.pack(fill="x", **pad)

        ttk.Label(folders, text="Input folder:").grid(row=0, column=0, sticky="e", **pad)
        ttk.Entry(folders, textvariable=self.input_var).grid(row=0, column=1, sticky="ew", **pad)
        ttk.Button(folders, text="Browse…", command=self._browse_input).grid(row=0, column=2, **pad)

        ttk.Label(folders, text="Output folder:").grid(row=1, column=0, sticky="e", **pad)
        ttk.Entry(folders, textvariable=self.output_var).grid(row=1, column=1, sticky="ew", **pad)
        ttk.Button(folders, text="Browse…", command=self._browse_output).grid(row=1, column=2, **pad)
        folders.columnconfigure(1, weight=1)

        # Options
        opts = ttk.LabelFrame(self, text="Options")
        opts.pack(fill="x", **pad)

        ttk.Checkbutton(opts, text="Include subfolders", variable=self.recursive_var).grid(row=0, column=0, sticky="w", **pad)
        ttk.Checkbutton(opts, text="Also scan PNG/BMP/WebP", variable=self.include_png_var).grid(row=0, column=1, sticky="w", **pad)
        ttk.Checkbutton(opts, text="Preserve folder structure when copying", variable=self.preserve_var).grid(row=0, column=2, sticky="w", **pad)

        ttk.Label(opts, text="Detector:").grid(row=1, column=0, sticky="e", **pad)
        ttk.Combobox(
            opts, textvariable=self.method_var, state="readonly", width=38,
            values=[
                "Auto (YuNet if available, else Haar)",
                "YuNet (accurate, may download model once)",
                "Haar (built-in, no download)",
            ],
        ).grid(row=1, column=1, columnspan=2, sticky="w", **pad)

        ttk.Label(opts, text="Confidence:").grid(row=2, column=0, sticky="e", **pad)
        conf_row = ttk.Frame(opts)
        conf_row.grid(row=2, column=1, sticky="w", **pad)
        ttk.Scale(conf_row, from_=0.1, to=0.9, variable=self.conf_var,
                  command=lambda _v: self._conf_label.config(
                      text=f"{self.conf_var.get():.2f}")).pack(side="left")
        self._conf_label = ttk.Label(conf_row, text="0.60")
        self._conf_label.pack(side="left", padx=4)
        ttk.Label(opts, text="(lower = finds more, incl. false positives)").grid(row=2, column=2, sticky="w", **pad)

        # Actions
        actions = ttk.Frame(self)
        actions.pack(fill="x", **pad)
        self.scan_btn = ttk.Button(actions, text="🔍  Scan folder", command=self._start_scan)
        self.scan_btn.pack(side="left", **pad)
        ttk.Button(actions, text="Copy selected to output", command=self._copy_selected).pack(side="left", **pad)
        ttk.Button(actions, text="Copy all found", command=lambda: self._copy(all_found=True)).pack(side="left", **pad)
        ttk.Button(actions, text="Open output folder", command=self._open_output).pack(side="left", **pad)
        ttk.Button(actions, text="Clear list", command=self._clear).pack(side="right", **pad)

        self.progress = ttk.Progressbar(self, mode="determinate")
        self.progress.pack(fill="x", padx=6, pady=2)
        self.status_var = tk.StringVar(value="Pick an input folder, then press “Scan folder”.")
        ttk.Label(self, textvariable=self.status_var).pack(fill="x", padx=8)

        # Results + preview
        body = ttk.PanedWindow(self, orient="horizontal")
        body.pack(fill="both", expand=True, **pad)
        self._body = body

        left = ttk.Frame(body)
        cols = ("sel", "name", "faces", "conf", "size", "path")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse")
        headings = {"sel": "✓", "name": "File name", "faces": "Faces",
                    "conf": "Max conf.", "size": "Dimensions", "path": "Full path"}
        widths = {"sel": 32, "name": 220, "faces": 60, "conf": 80, "size": 110, "path": 320}
        for c in cols:
            self.tree.heading(c, text=headings[c])
            self.tree.column(c, width=widths[c], anchor="center" if c != "name" and c != "path" else "w")
        scroll = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Button-1>", self._on_click)
        body.add(left, weight=3)

        right = ttk.LabelFrame(body, text="Preview (green boxes = faces)")
        self.preview_label = ttk.Label(right, text="Select a result to preview it here.", anchor="center")
        self.preview_label.pack(fill="both", expand=True, padx=6, pady=6)
        self.preview_label.bind("<Configure>", self._on_preview_resize)
        body.add(right, weight=2)

        # Selection helpers under the list
        sel_row = ttk.Frame(self)
        sel_row.pack(fill="x", **pad)
        ttk.Button(sel_row, text="Select all", command=lambda: self._set_all_selected(True)).pack(side="left", **pad)
        ttk.Button(sel_row, text="Select none", command=lambda: self._set_all_selected(False)).pack(side="left", **pad)
        self.count_var = tk.StringVar(value="0 found · 0 selected")
        ttk.Label(sel_row, textvariable=self.count_var).pack(side="right", padx=8)

    def _init_sash(self):
        # Give the preview pane ~40% of the width instead of the narrow
        # remainder left by the list's requested column widths.
        try:
            self._body.sashpos(0, int(self.winfo_width() * 0.60))
        except tk.TclError:
            pass

    # -- folder picking -----------------------------------------------------

    def _browse_input(self):
        path = filedialog.askdirectory(title="Select input folder")
        if path:
            self.input_var.set(path)

    def _browse_output(self):
        path = filedialog.askdirectory(title="Select output folder")
        if path:
            self.output_var.set(path)

    def _open_output(self):
        out = self.output_var.get().strip()
        if not out or not Path(out).is_dir():
            messagebox.showwarning("No output folder", "Choose an existing output folder first.")
            return
        os.startfile(out)  # Windows

    # -- scanning (background thread) ---------------------------------------

    def _start_scan(self):
        if self._scanning:
            return
        input_dir = Path(self.input_var.get().strip())
        if not input_dir.is_dir():
            messagebox.showwarning("No input folder", "Please select a valid input folder.")
            return
        if cv2 is None or Image is None:
            return

        method_map = {
            "Auto (YuNet if available, else Haar)": "auto",
            "YuNet (accurate, may download model once)": "yunet",
            "Haar (built-in, no download)": "haar",
        }
        method = method_map.get(self.method_var.get(), "auto")
        confidence = float(self.conf_var.get())
        recursive = self.recursive_var.get()
        exts = ALL_EXTENSIONS if self.include_png_var.get() else IMAGE_EXTENSIONS

        self._clear()
        self._scanning = True
        self.scan_btn.configure(state="disabled")
        self.progress.configure(value=0, maximum=100)
        self.status_var.set("Loading face detector… (first YuNet run may download the model)")

        threading.Thread(
            target=self._scan_worker,
            args=(input_dir, method, confidence, recursive, exts),
            daemon=True,
        ).start()

    def _scan_worker(self, input_dir: Path, method: str, confidence: float,
                     recursive: bool, exts: set):
        try:
            detector = make_detector(method, confidence)
        except Exception as e:
            self._queue.put(("error", str(e)))
            return
        self._queue.put(("status", f"Scanning with {detector.name}…"))

        if recursive:
            files = [p for p in input_dir.rglob("*") if p.is_file() and p.suffix.lower() in exts]
        else:
            files = [p for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() in exts]
        files.sort(key=lambda p: str(p).lower())

        total = len(files)
        self._queue.put(("total", total))
        found = 0
        for i, path in enumerate(files, start=1):
            self._queue.put(("progress", (i, total, path.name)))
            try:
                img = cv2.imread(str(path))
                if img is None:
                    continue
                detections = detector.detect(img)
                if detections:
                    found += 1
                    h, w = img.shape[:2]
                    self._queue.put(("found", FoundImage(
                        path=path, detections=detections, width=w, height=h,
                    )))
            except Exception:
                continue  # unreadable/corrupt image: skip it
        self._queue.put(("done", (total, found, detector.name)))

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "status":
                    self.status_var.set(payload)
                elif kind == "total":
                    self.progress.configure(maximum=max(payload, 1), value=0)
                elif kind == "progress":
                    i, total, name = payload
                    self.progress.configure(value=i)
                    self.status_var.set(f"Scanning {i}/{total}: {name}")
                elif kind == "found":
                    self._add_result(payload)
                elif kind == "done":
                    total, found, detector_name = payload
                    self._scanning = False
                    self.scan_btn.configure(state="normal")
                    self.status_var.set(
                        f"Done ({detector_name}): scanned {total} image(s), "
                        f"found faces in {found}."
                    )
                    self._update_count()
                elif kind == "copied":
                    copied, dest = payload
                    self.status_var.set(f"Copied {copied} file(s) to {dest}")
                    messagebox.showinfo("Done", f"Copied {copied} file(s) to:\n{dest}")
                elif kind == "error":
                    self._scanning = False
                    self.scan_btn.configure(state="normal")
                    self.status_var.set("Error — see dialog.")
                    messagebox.showerror("Detector error", payload)
        except queue.Empty:
            pass
        self.after(80, self._poll_queue)

    # -- results list ---------------------------------------------------------

    def _add_result(self, found: FoundImage):
        iid = self.tree.insert("", "end", values=(
            "☑", found.path.name, len(found.detections),
            f"{found.max_conf:.2f}", f"{found.width}×{found.height}", str(found.path),
        ))
        self.results.append(found)
        self._item_by_id[iid] = found
        self._update_count()

    def _refresh_row(self, iid: str):
        f = self._item_by_id[iid]
        self.tree.item(iid, values=(
            "☑" if f.selected else "☐", f.path.name, len(f.detections),
            f"{f.max_conf:.2f}", f"{f.width}×{f.height}", str(f.path),
        ))

    def _on_click(self, event):
        # Clicking the ✓ column toggles selection instead of just selecting.
        region = self.tree.identify("region", event.x, event.y)
        if region != "cell":
            return
        column = self.tree.identify_column(event.x)
        if column != "#1":
            return
        iid = self.tree.identify_row(event.y)
        if iid in self._item_by_id:
            f = self._item_by_id[iid]
            f.selected = not f.selected
            self._refresh_row(iid)
            self._update_count()

    def _set_all_selected(self, value: bool):
        for f in self.results:
            f.selected = value
        for iid in self._item_by_id:
            self._refresh_row(iid)
        self._update_count()

    def _update_count(self):
        selected = sum(1 for f in self.results if f.selected)
        self.count_var.set(f"{len(self.results)} found · {selected} selected")

    def _clear(self):
        self.results.clear()
        self._item_by_id.clear()
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self.preview_label.configure(image="", text="Select a result to preview it here.")
        self._preview_photo = None
        self._preview_source = None
        self._update_count()

    # -- preview --------------------------------------------------------------

    def _on_select(self, _event=None):
        iid = self.tree.focus()
        found = self._item_by_id.get(iid)
        if found is None or Image is None:
            return
        try:
            img = Image.open(found.path).convert("RGB")
        except Exception as e:
            self._preview_source = None
            self.preview_label.configure(image="", text=f"Could not open image:\n{e}")
            return
        self._preview_source = (img, found.detections)
        self._render_preview()

    def _on_preview_resize(self, _event=None):
        # Re-render (debounced) so the whole image always fits the pane.
        if self._preview_source is None:
            return
        if self._preview_after_id is not None:
            self.after_cancel(self._preview_after_id)
        self._preview_after_id = self.after(60, self._render_preview)

    def _render_preview(self):
        self._preview_after_id = None
        if self._preview_source is None or Image is None:
            return
        img, detections = self._preview_source

        # Fit the WHOLE image into the preview area: scale down large photos
        # and scale up small ones, preserving aspect ratio.
        avail_w = self.preview_label.winfo_width()
        avail_h = self.preview_label.winfo_height()
        if avail_w <= 1 or avail_h <= 1:
            avail_w, avail_h = 480, 480
        avail_w = max(avail_w - 8, 40)
        avail_h = max(avail_h - 8, 40)
        scale = min(avail_w / img.width, avail_h / img.height)
        new_w = max(1, int(round(img.width * scale)))
        new_h = max(1, int(round(img.height * scale)))

        resampling = getattr(Image, "Resampling", Image)
        shown = img.resize(
            (new_w, new_h),
            resampling.LANCZOS if scale < 1 else resampling.BICUBIC,
        )

        # Draw boxes on the scaled image so they stay crisp at any size.
        draw = ImageDraw.Draw(shown)
        line_w = max(2, new_w // 300)
        for d in detections:
            x, y = d.x * scale, d.y * scale
            w, h = d.w * scale, d.h * scale
            draw.rectangle([x, y, x + w, y + h], outline=(0, 220, 0), width=line_w)
            label = f"face {d.conf:.2f}"
            draw.rectangle([x, max(0, y - 18), x + len(label) * 8, y], fill=(0, 180, 0))
            draw.text((x + 2, max(0, y - 16)), label, fill="white")

        self._preview_photo = ImageTk.PhotoImage(shown)
        self.preview_label.configure(image=self._preview_photo, text="")

    # -- copying --------------------------------------------------------------

    def _copy_selected(self):
        self._copy(all_found=False)

    def _copy(self, all_found: bool):
        out = Path(self.output_var.get().strip())
        if not str(out):
            messagebox.showwarning("No output folder", "Please select an output folder.")
            return
        items = self.results if all_found else [f for f in self.results if f.selected]
        if not items:
            messagebox.showwarning("Nothing to copy", "No images are selected/found. Run a scan first.")
            return

        input_dir = Path(self.input_var.get().strip())
        preserve = self.preserve_var.get()
        out.mkdir(parents=True, exist_ok=True)

        def worker():
            copied = 0
            for f in items:
                if preserve:
                    try:
                        rel = f.path.relative_to(input_dir)
                    except ValueError:
                        rel = Path(f.path.name)
                    dest = out / rel
                else:
                    dest = out / f.path.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest = self._unique_path(dest)
                try:
                    shutil.copy2(f.path, dest)
                    copied += 1
                except OSError:
                    continue
            self._queue.put(("copied", (copied, str(out))))

        threading.Thread(target=worker, daemon=True).start()
        self.status_var.set(f"Copying {len(items)} file(s)…")

    @staticmethod
    def _unique_path(dest: Path) -> Path:
        if not dest.exists():
            return dest
        stem, suffix, parent = dest.stem, dest.suffix, dest.parent
        for n in range(1, 10000):
            candidate = parent / f"{stem}_{n}{suffix}"
            if not candidate.exists():
                return candidate
        return dest


def main():
    app = FaceFinderApp()
    app.mainloop()


if __name__ == "__main__":
    main()
