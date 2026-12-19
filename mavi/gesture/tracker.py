"""MediaPipe Tasks hand tracker with a one-time, user-approved model download."""
from __future__ import annotations
import os, urllib.request
from pathlib import Path
from typing import Any, Callable
from ..common import DATA_DIR
MODEL_URL = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
class TrackerUnavailable(RuntimeError):
    def __init__(self, code: str, message: str): super().__init__(message); self.code=code; self.message=message

def default_model_path(cfg: Any = None) -> Path:
    custom = getattr(cfg, "gesture_model_path", "") if cfg else ""
    return Path(custom).expanduser() if custom else Path(DATA_DIR) / "models" / "hand_landmarker.task"

def download_model(path: Path, progress: Callable[[int,int],None] | None = None) -> None:
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True); tmp = path.with_suffix(path.suffix+".part")
    try:
        def report(block, size, total):
            if progress: progress(min(block*size,total) if total>0 else block*size, total)
        urllib.request.urlretrieve(MODEL_URL, tmp, reporthook=report)
        if tmp.stat().st_size < 1_000_000: raise OSError("Downloaded model is unexpectedly small")
        tmp.replace(path)
    except Exception as exc:
        try: tmp.unlink(missing_ok=True)
        except OSError: pass
        raise TrackerUnavailable("model_download", f"Could not download the hand-tracking model: {exc}") from exc

def create_tracker(model_path: Path):
    path = Path(model_path)
    if not path.is_file(): raise TrackerUnavailable("model_missing", f"Hand-tracking model not found: {path}")
    try:
        import mediapipe as mp
        from mediapipe.tasks import python
        from mediapipe.tasks.python import vision
        options = vision.HandLandmarkerOptions(base_options=python.BaseOptions(model_asset_path=str(path)), num_hands=2,
            min_hand_detection_confidence=0.55, min_hand_presence_confidence=0.5, min_tracking_confidence=0.5)
        return _TasksTracker(vision.HandLandmarker.create_from_options(options), mp)
    except ImportError as exc: raise TrackerUnavailable("mediapipe_missing", "MediaPipe is not installed. Install the optional gesture dependencies: pip install mediapipe opencv-python.") from exc
    except Exception as exc: raise TrackerUnavailable("tracker_init", f"Could not initialize MediaPipe hand tracking ({type(exc).__name__}): {exc}") from exc

class _TasksTracker:
    backend = "MediaPipe Tasks / CPU"
    def __init__(self, landmarker, mp): self.landmarker, self.mp = landmarker, mp
    def process(self, rgb):
        image = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb)
        result = self.landmarker.detect(image); out=[]
        for i, landmarks in enumerate(result.hand_landmarks or []):
            category = result.handedness[i][0] if result.handedness and i < len(result.handedness) and result.handedness[i] else None
            label = getattr(category, "category_name", "Right") if category else "Right"
            score = getattr(category, "score", 1.0) if category else 1.0
            out.append({"landmarks": landmarks, "label": label, "score": score})
        return out
    def close(self): self.landmarker.close()
