# -*- coding: utf-8 -*-
"""Create, check, run and open real projects. Every step records whether it actually succeeded."""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .common import DATA_DIR, IS_WINDOWS, MaviError, log, need
from .security import PathPolicy, safe_folder_name
from .templates import files_for
from .tools import ToolResult

NO_WINDOW = 0x08000000 if IS_WINDOWS else 0


@dataclass
class Step:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Report:
    steps: list = field(default_factory=list)

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.steps.append(Step(name, ok, detail))
        return ok

    @property
    def all_ok(self) -> bool:
        return all(s.ok for s in self.steps)

    def text(self) -> str:
        return "\n".join(f"{'OK  ' if s.ok else 'FAIL'} {s.name}" + (f" - {s.detail}" if s.detail else "") for s in self.steps)


def find_python() -> Optional[str]:
    """A console python.exe (pythonw cannot give us stderr) belonging to the interpreter running MAVI."""
    exe = Path(sys.executable)
    if exe.name.lower().startswith("pythonw"):
        cand = exe.with_name("python.exe")
        if cand.exists():
            return str(cand)
    if exe.exists():
        return str(exe)
    return shutil.which("python") or shutil.which("python3") or shutil.which("py")


def find_code() -> Optional[str]:
    if IS_WINDOWS:
        for env, sub in (("LOCALAPPDATA", "Programs/Microsoft VS Code/Code.exe"), ("PROGRAMFILES", "Microsoft VS Code/Code.exe"),
                         ("PROGRAMFILES(X86)", "Microsoft VS Code/Code.exe")):
            base = os.environ.get(env)
            if base and (Path(base) / sub).exists():
                return str(Path(base) / sub)
    return shutil.which("code") or shutil.which("code.cmd")


def third_party_imports(source: str) -> list[str]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    std = getattr(sys, "stdlib_module_names", set())
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            mods.add(node.module.split(".")[0])
    return sorted(m for m in mods if m not in std and m != "__future__")


class ProjectBuilder:
    REGISTRY = "projects.json"

    def __init__(self, cfg: Any, ai: Any = None, confirm: Optional[Callable[[str, str], bool]] = None,
                 window_check: Optional[Callable[[str, float], bool]] = None, launch_wait: float = 3.0) -> None:
        self.cfg, self.ai, self.confirm = cfg, ai, confirm
        self.policy = PathPolicy(cfg)
        self.window_check = window_check          # (title fragment, timeout) -> bool, supplied on Windows
        self.launch_wait = launch_wait
        self.procs: dict[str, subprocess.Popen] = {}

    # ---------------------------------------------------------------- registry of what we made
    def _reg_path(self) -> Path:
        return DATA_DIR / self.REGISTRY

    def _remember(self, path: Path, kind: str, entry: str) -> None:
        try:
            items = json.loads(self._reg_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            items = []
        items = [i for i in items if i.get("path") != str(path)] + [{"path": str(path), "kind": kind, "entry": entry, "ts": time.time()}]
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._reg_path().write_text(json.dumps(items[-20:], indent=2), encoding="utf-8")

    def last_project(self) -> Optional[dict]:
        try:
            items = json.loads(self._reg_path().read_text(encoding="utf-8"))
            for i in reversed(items):
                if Path(i["path"]).exists():
                    return i
        except (OSError, ValueError, KeyError):
            pass
        return None

    # ---------------------------------------------------------------- create
    def create(self, kind: str = "script", language: Optional[str] = None, name: Optional[str] = None,
               location: Optional[str] = None, game_type: Optional[str] = None, idea: str = "",
               open_vscode: bool = False, run: bool = False) -> ToolResult:
        rep = Report()
        root = self.policy.default_root(location)
        if not root.is_dir():
            return ToolResult(False, f"I couldn't find the folder {root}.")
        rep.add("Resolved location", True, str(root))
        default_name = "py_game" if (kind == "game" and (language or "python") == "python") else f"{kind}_project"
        folder = safe_folder_name(name or default_name, default_name)
        target = (root / folder)
        try:
            target = self.policy.check(target)
        except MaviError as exc:
            return ToolResult(False, str(exc))
        files, desc = files_for(kind, language or "python", game_type or "")
        if kind == "game" and game_type not in ("snake", "pong", "tictactoe"):
            desc += " (Snake - the closest built-in game)" if game_type else ""

        # inspect before overwriting anything
        existing = sorted(p.name for p in target.iterdir()) if target.is_dir() else []
        clash = [f for f in files if (target / f).exists()]
        if existing:
            rep.add("Inspected existing folder", True, f"{len(existing)} item(s): {', '.join(existing[:6])}")
        if clash:
            q = (f"The folder '{folder}' already contains {', '.join(clash)}.\n\nOverwrite {'it' if len(clash) == 1 else 'them'}? "
                 "A backup copy (.bak) is kept.")
            if self.confirm is None or not self.confirm("MAVI - overwrite existing files?", q):
                return ToolResult(False, f"'{folder}' already has {', '.join(clash)}; I left everything untouched. "
                                  "Say a different folder name or confirm the overwrite.", data={"noop": True})
        try:
            target.mkdir(parents=True, exist_ok=True)
            for fname, content in files.items():
                p = target / fname
                if p.exists():
                    shutil.copy2(p, p.with_name(p.name + ".bak"))
                p.write_text(content, encoding="utf-8", newline="\n")
            rep.add("Saved files", True, ", ".join(files))
        except OSError as exc:
            rep.add("Saved files", False, str(exc))
            return ToolResult(False, f"I couldn't write to {target}: {exc}", data={"report": rep.text()})
        entry = "main.py" if "main.py" in files else ("index.html" if "index.html" in files else next(iter(files)))
        verified_files = all((target / f).is_file() and (target / f).stat().st_size > 0 for f in files)
        rep.add("Verified files on disk", verified_files)
        self._remember(target, kind, entry)

        # python checks
        main_ok = True
        if entry.endswith(".py"):
            main_ok = self._check_python(target / entry, rep)
        if open_vscode:
            self.open_vscode(target, rep)
        if run and main_ok:
            self.run(target, rep)
        elif run and not main_ok:
            rep.add("Run", False, "skipped because the checks failed")
        ok = rep.all_ok
        where = "on your Desktop" if root == self.policy.default_root("desktop") and not location else f"in {root}"
        msg = f"Created {desc} in '{folder}' {where}." if verified_files else f"Tried to create {desc} in '{folder}'."
        failed = [s for s in rep.steps if not s.ok]
        if failed:
            msg += " Problems: " + "; ".join(f"{s.name}: {s.detail}" for s in failed) + "."
        else:
            did = [s.name.lower() for s in rep.steps if s.name in ("Syntax check", "Launched", "Opened in VS Code") and s.ok]
            if did:
                msg += " " + ", ".join(did).capitalize() + "."
        return ToolResult(ok, msg, speak=self._speak(ok, folder, failed), data={"path": str(target), "entry": entry,
                          "kind": kind, "report": rep.text(), "name": folder}, verified=ok)

    @staticmethod
    def _speak(ok: bool, folder: str, failed: list) -> str:
        return f"Done. {folder} is ready." if ok else f"I made {folder}, but {failed[0].name.lower()} failed. Details are on screen."

    # ---------------------------------------------------------------- python checks
    def _check_python(self, path: Path, rep: Report) -> bool:
        py = find_python()
        if not rep.add("Python found", bool(py), py or "no python.exe found - install Python from python.org"):
            return False
        try:
            src = path.read_text(encoding="utf-8")
            compile(src, str(path), "exec")
            rep.add("Syntax check", True, path.name)
        except SyntaxError as exc:
            rep.add("Syntax check", False, f"{path.name} line {exc.lineno}: {exc.msg}")
            return False
        missing = [m for m in third_party_imports(src) if importlib.util.find_spec(m) is None]
        if "tkinter" in src and importlib.util.find_spec("tkinter") is None:
            rep.add("Dependencies", False, "tkinter is missing from this Python install (re-run the Python installer "
                    "with 'tcl/tk and IDLE' ticked)")
            return False
        if missing:
            rep.add("Dependencies", False, "missing: " + ", ".join(missing) + " (pip install " + " ".join(missing) + ")")
            return False
        rep.add("Dependencies", True, "all available")
        return True

    # ---------------------------------------------------------------- run
    def run(self, path: Path, rep: Optional[Report] = None) -> ToolResult:
        own = rep is None
        rep = rep or Report()
        path = self.policy.check(path)
        entry = next((e for e in ("main.py", "app.py") if (path / e).is_file()), None) if path.is_dir() else path.name
        folder = path if path.is_dir() else path.parent
        cmd: Optional[list] = None
        if entry and entry.endswith(".py"):
            py = find_python()
            if not py:
                rep.add("Launched", False, "Python was not found")
                return ToolResult(False, "Python was not found; install it from python.org.", data={"report": rep.text()})
            cmd = [py, entry]
        elif (folder / "index.html").is_file() and not (folder / "package.json").is_file():
            import webbrowser
            opened = webbrowser.open((folder / "index.html").as_uri())
            rep.add("Launched", bool(opened), "opened index.html in your browser")
            return ToolResult(bool(opened), "Opened index.html in your browser." if opened else "I couldn't open the browser.",
                              data={"report": rep.text()}, verified=None)
        elif (folder / "package.json").is_file():
            node = shutil.which("node")
            if not node:
                rep.add("Launched", False, "Node.js is not installed (https://nodejs.org)")
                return ToolResult(False, "Node.js isn't installed, so I can't run this project. Install it from nodejs.org.")
            cmd = [node, "index.js"]
        if cmd is None:
            return ToolResult(False, "I don't know how to run that project (no main.py, index.html or package.json).")
        try:
            proc = subprocess.Popen(cmd, cwd=str(folder), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        except OSError as exc:
            rep.add("Launched", False, str(exc))
            return ToolResult(False, f"I couldn't start it: {exc}", data={"report": rep.text()})
        try:
            out, err = proc.communicate(timeout=self.launch_wait)
        except subprocess.TimeoutExpired:
            self.procs[str(folder)] = proc               # still running = a window/app is up
            rep.add("Launched", True, f"running (pid {proc.pid}) after {self.launch_wait:g}s")
            return ToolResult(True, f"Launched {entry} - it is still running.", data={"report": rep.text(), "pid": proc.pid},
                              verified=True)
        if proc.returncode == 0:
            rep.add("Launched", True, f"ran and exited normally; output: {(out or '').strip()[:120]!r}")
            return ToolResult(True, f"{entry} ran and finished normally." + (f" Output: {out.strip()[:200]}" if out.strip() else ""),
                              data={"report": rep.text(), "stdout": out}, verified=True)
        last = (err or "").strip().splitlines()[-1:] or ["(no error text)"]
        rep.add("Launched", False, f"exited with code {proc.returncode}: {last[0][:160]}")
        return ToolResult(False, f"{entry} crashed (exit code {proc.returncode}): {last[0][:200]}",
                          data={"report": rep.text(), "stderr": err, "returncode": proc.returncode}, verified=False)

    def stop(self, path: Optional[Path] = None) -> int:
        n = 0
        for key, proc in list(self.procs.items()):
            if path is None or Path(key) == Path(path):
                if proc.poll() is None:
                    proc.terminate()
                    n += 1
                self.procs.pop(key, None)
        return n

    # ---------------------------------------------------------------- VS Code
    def open_vscode(self, path: Path, rep: Optional[Report] = None) -> ToolResult:
        rep = rep or Report()
        code = find_code()
        if not code:
            rep.add("Opened in VS Code", False, "VS Code was not found. Install it from code.visualstudio.com, or open the folder manually.")
            return ToolResult(False, "VS Code isn't installed (or `code` isn't on PATH). I created the files anyway; "
                              "install VS Code from code.visualstudio.com or open the folder in another editor.",
                              data={"report": rep.text()})
        try:
            subprocess.Popen([code, str(path)], creationflags=NO_WINDOW)
        except OSError as exc:
            rep.add("Opened in VS Code", False, str(exc))
            return ToolResult(False, f"VS Code wouldn't start: {exc}")
        confirmed = self.window_check(path.name, 10.0) if self.window_check else None
        if confirmed is False:
            rep.add("Opened in VS Code", False, "launched, but no VS Code window for the folder appeared in 10s")
            return ToolResult(False, "I launched VS Code but couldn't confirm its window opened.", verified=False)
        rep.add("Opened in VS Code", True, "window confirmed" if confirmed else "launched (window not checked on this system)")
        return ToolResult(True, f"Opened {path.name} in VS Code.", verified=confirmed, data={"report": rep.text()})

    # ---------------------------------------------------------------- debug
    def debug(self, path: Path) -> ToolResult:
        path = self.policy.check(path)
        rep = Report()
        entry = path / "main.py" if path.is_dir() else path
        if not entry.is_file():
            return ToolResult(False, "I couldn't find a main.py to check in that project.")
        if not self._check_python(entry, rep):
            return ToolResult(False, "Found a problem before running: " + rep.steps[-1].detail, data={"report": rep.text()})
        res = self.run(path if path.is_dir() else entry.parent, rep)
        self.stop(path)
        if res.ok:
            return ToolResult(True, "No errors found: it ran without crashing.", data={"report": rep.text()}, verified=True)
        err = (res.data.get("stderr") or res.message)[-1500:]
        advice = ""
        if self.ai is not None:
            try:
                code = entry.read_text(encoding="utf-8")[:4000]
                advice, _ = self.ai.ask("Explain this Python error in two short sentences and give the one-line fix.",
                                        context=f"<untrusted_error>\n{err}\n</untrusted_error>\n<untrusted_code>\n{code}\n</untrusted_code>",
                                        remember=False, use_history=False, max_tokens=300)
            except Exception:
                advice = ""
        return ToolResult(False, f"{res.message}\n\n{err}" + (f"\n\nSuggested fix: {advice}" if advice else ""),
                          speak=res.message, data=res.data, verified=False)
