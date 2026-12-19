"""A *stub* PySide6 so the GUI modules can at least be imported and their painting/logic paths executed on a machine
without Qt. This catches typos, bad names and arithmetic errors in MAVI's own code. It does NOT validate real Qt
behaviour (layout, signals across threads, focus, transparency) - that needs a real run on Windows."""
import sys
import types


class _Fn:
    def __init__(self, *a, **k): pass
    def __call__(self, *a, **k): return _Fn()
    def __getattr__(self, n): return _Fn()
    def __or__(self, o): return self
    __ror__ = __or__
    def __iter__(self): return iter(())
    def __bool__(self): return True
    def __int__(self): return 0
    def __float__(self): return 0.0
    def __truediv__(self, o): return 0.016
    __rtruediv__ = __mul__ = __rmul__ = __sub__ = __rsub__ = __add__ = __radd__ = __floordiv__ = __rfloordiv__ = __truediv__
    def connect(self, *a, **k): return None
    def emit(self, *a, **k): return None


class _Meta(type):
    def __getattr__(cls, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return _Fn()
    def __or__(cls, o): return cls


class _Base(metaclass=_Meta):
    def __init__(self, *a, **k): pass
    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return _Fn()
    def width(self): return 400
    def height(self): return 400
    def isVisible(self): return False


def install():
    def module(name):
        m = types.ModuleType(name)
        def getattr_(attr):
            if attr.startswith("__"):
                raise AttributeError(attr)
            if attr == "Signal":
                return lambda *a, **k: _Fn()
            return type(attr, (_Base,), {})
        m.__getattr__ = getattr_
        sys.modules[name] = m
        return m
    pkg = module("PySide6")
    for sub in ("QtCore", "QtGui", "QtWidgets", "QtNetwork"):
        setattr(pkg, sub, module(f"PySide6.{sub}"))
