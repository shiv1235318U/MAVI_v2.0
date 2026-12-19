"""Camera access and single-owner coordination for MAVI camera features."""
from __future__ import annotations
import threading
from typing import Any

PRIVACY_SETTINGS_URL = "ms-settings:privacy-webcam"
_lock = threading.Lock()
_owner: str | None = None

class CameraError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message); self.code, self.message = code, message

def acquire(owner: str) -> bool:
    global _owner
    with _lock:
        if _owner not in (None, owner): return False
        _owner = owner
        return True

def release(owner: str) -> None:
    global _owner
    with _lock:
        if _owner == owner: _owner = None

def current_owner() -> str | None:
    with _lock: return _owner

def import_cv2() -> Any:
    try: import cv2
    except Exception as exc: raise CameraError("opencv_missing", "OpenCV is not installed. Run install_windows.bat or install opencv-python.") from exc
    return cv2

def open_camera(index: int = 0, width: int = 640, height: int = 480, fps: int = 30) -> Any:
    """Open the preferred webcam, then safely probe nearby OpenCV indices/backends.

    DroidCam's *phone camera name* (for example, 1-Front) is not the same as
    OpenCV's device index. On many Windows installations DroidCam is index 0.
    Existing installations vary, so we try the saved index first and then a
    short list of alternatives, using DirectShow, Media Foundation and CAP_ANY.
    """
    cv2 = import_cv2()
    backends = []
    for name in ("CAP_DSHOW", "CAP_MSMF", "CAP_ANY"):
        value = getattr(cv2, name, None)
        if value is not None and value not in backends:
            backends.append(value)
    if not backends:
        backends = [None]

    preferred = max(0, int(index))
    indices = [preferred] + [i for i in range(6) if i != preferred]
    attempted = []
    for device_index in indices:
        for backend in backends:
            attempted.append(f"{device_index}/{backend}")
            cap = None
            try:
                cap = (cv2.VideoCapture(device_index, backend)
                       if backend is not None else cv2.VideoCapture(device_index))
                if not cap or not cap.isOpened():
                    if cap:
                        cap.release()
                    continue
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
                cap.set(cv2.CAP_PROP_FPS, fps)
                ok, frame = cap.read()
                if ok and frame is not None:
                    # Record what actually worked for diagnostics and the UI.
                    try:
                        cap._mavi_camera_index = device_index
                    except Exception:
                        pass
                    return cap
                cap.release()
            except Exception:
                try:
                    if cap:
                        cap.release()
                except Exception:
                    pass
    raise CameraError(
        "not_found",
        "MAVI could not open a webcam. DroidCam's '1-Front' is the phone-camera label, "
        "not necessarily OpenCV camera index 1. Start/connect DroidCam on your phone and "
        "Windows PC, close Camera/Zoom/Teams/other apps using it, then retry. MAVI tried "
        "OpenCV indices 0–5 with DirectShow, Media Foundation and automatic backends. "
        "Also check Windows Settings > Privacy & security > Camera and allow desktop apps."
    )
