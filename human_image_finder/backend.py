"""
Face Image Finder — backend (detection, scanning, copying).

No GUI code lives here, so the algorithm can be tested or reused on its own.

Detection backends (face only):
  - YuNet (recommended, accurate): OpenCV's DNN face detector.
    First run downloads the small model (~340 KB) into ./models, then
    works offline. Handles angled / profile-ish faces much better.
  - Haar cascade (built-in fallback): frontal + profile cascades shipped
    with OpenCV. No download needed, fully offline, but weaker on
    tilted, turned, small or poorly lit faces.
"""

import os
import shutil
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

try:
    import cv2
except ImportError:
    cv2 = None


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
# Scanning
# ---------------------------------------------------------------------------

def iter_image_files(input_dir: Path, recursive: bool, exts: set) -> list:
    if recursive:
        files = [p for p in input_dir.rglob("*") if p.is_file() and p.suffix.lower() in exts]
    else:
        files = [p for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() in exts]
    files.sort(key=lambda p: str(p).lower())
    return files


def scan_folder(input_dir: Path, method: str, confidence: float,
                recursive: bool, exts: set):
    """Scan a folder for faces, yielding progress events as they happen.

    Events (kind, payload):
      ("status",   str)                     detector chosen
      ("total",    int)                     number of files to scan
      ("progress", (i, total, file_name))   one file about to be scanned
      ("found",    FoundImage)              image containing at least one face
      ("done",     (total, found, detector_name))

    Raises if the detector cannot be created (e.g. model download failed).
    """
    detector = make_detector(method, confidence)
    yield ("status", f"Scanning with {detector.name}…")

    files = iter_image_files(input_dir, recursive, exts)
    total = len(files)
    yield ("total", total)

    found = 0
    for i, path in enumerate(files, start=1):
        yield ("progress", (i, total, path.name))
        try:
            img = cv2.imread(str(path))
            if img is None:
                continue
            detections = detector.detect(img)
            if detections:
                found += 1
                h, w = img.shape[:2]
                yield ("found", FoundImage(
                    path=path, detections=detections, width=w, height=h,
                ))
        except Exception:
            continue  # unreadable/corrupt image: skip it
    yield ("done", (total, found, detector.name))


# ---------------------------------------------------------------------------
# Copying
# ---------------------------------------------------------------------------

def unique_path(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stem, suffix, parent = dest.stem, dest.suffix, dest.parent
    for n in range(1, 10000):
        candidate = parent / f"{stem}_{n}{suffix}"
        if not candidate.exists():
            return candidate
    return dest


def copy_files(items: list, input_dir: Path, out_dir: Path, preserve: bool) -> int:
    """Copy the given FoundImage files into out_dir; returns how many succeeded."""
    copied = 0
    for f in items:
        if preserve:
            try:
                rel = f.path.relative_to(input_dir)
            except ValueError:
                rel = Path(f.path.name)
            dest = out_dir / rel
        else:
            dest = out_dir / f.path.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest = unique_path(dest)
        try:
            shutil.copy2(f.path, dest)
            copied += 1
        except OSError:
            continue
    return copied
