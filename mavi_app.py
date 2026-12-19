# -*- coding: utf-8 -*-
"""MAVI launcher.   python mavi_app.py [--background] [--no-hotkey] [--diagnose] [--version]"""
import sys


def run() -> int:
    argv = sys.argv
    if "--version" in argv:
        from mavi.common import VERSION
        print("MAVI", VERSION)
        return 0
    if "--diagnose" in argv:
        from mavi import diagnostics
        print(diagnostics.run())
        return 0
    try:
        from mavi.qt_app import main
    except ImportError as exc:
        print(f"MAVI needs PySide6 ({exc}). Run:  pip install -r requirements.txt")
        return 1
    return main(argv)


if __name__ == "__main__":
    sys.exit(run())
