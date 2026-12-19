# -*- coding: utf-8 -*-
"""Path safety: real Windows known folders (OneDrive-aware), approved directories, traversal protection."""
from __future__ import annotations

import os
import re
import uuid
from pathlib import Path
from typing import Any, Optional

from .common import DATA_DIR, IS_WINDOWS, MaviError

_FOLDER_IDS = {"desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
               "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
               "downloads": "374DE290-123F-4565-9164-39C4925E467B"}
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def known_folder(name: str) -> Path:
    """The user's REAL Desktop/Documents/Downloads (follows OneDrive redirection via SHGetKnownFolderPath)."""
    name = name.lower()
    if name not in _FOLDER_IDS:
        raise MaviError(f"Unknown folder '{name}'.")
    if IS_WINDOWS:
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                            ("Data4", ctypes.c_ubyte * 8)]
            u = uuid.UUID(_FOLDER_IDS[name])
            g = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
            fn = ctypes.windll.shell32.SHGetKnownFolderPath
            fn.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
            fn.restype = ctypes.c_long
            out = ctypes.c_wchar_p()
            if fn(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0 and out.value:
                p = Path(out.value)
                ctypes.windll.ole32.CoTaskMemFree(out)
                return p
        except Exception:
            pass
    return Path.home() / name.capitalize()


def safe_folder_name(name: str, fallback: str = "mavi_project") -> str:
    n = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "", (name or "").strip()).strip(" .")
    n = re.sub(r"\s+", "_", n)[:60]
    if not n or n in (".", "..") or n.lower().split(".")[0] in _RESERVED:
        return fallback
    return n


class PathPolicy:
    """File operations are limited to approved directories; '..' tricks and symlink escapes are rejected."""

    def __init__(self, cfg: Any) -> None:
        self.cfg = cfg

    def roots(self) -> list[Path]:
        roots = [known_folder(n) for n in ("desktop", "documents", "downloads")] + [DATA_DIR]
        if getattr(self.cfg, "projects_root", ""):
            roots.append(Path(self.cfg.projects_root))
        roots += [Path(p) for p in getattr(self.cfg, "extra_allowed_dirs", []) or []]
        return roots

    def default_root(self, location: Optional[str] = None) -> Path:
        if getattr(self.cfg, "projects_root", "") and not location:
            return Path(self.cfg.projects_root)
        return known_folder(location or "desktop")

    def check(self, path: Any) -> Path:
        p = Path(os.path.expandvars(str(path))).expanduser()
        if ".." in Path(str(path)).parts:
            raise MaviError("Paths containing '..' are not allowed.")
        real = Path(os.path.realpath(p))
        for root in self.roots():
            r = Path(os.path.realpath(root))
            try:
                real.relative_to(r)
                return real
            except ValueError:
                continue
        raise MaviError("That location is outside the folders MAVI is allowed to use (Desktop, Documents, Downloads "
                        "and any folders added in Settings).")
