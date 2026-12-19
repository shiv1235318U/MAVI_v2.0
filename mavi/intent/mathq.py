# -*- coding: utf-8 -*-
"""Safe arithmetic for questions like "what is 25 x 4" (English / Hinglish words). No eval()."""
from __future__ import annotations

import ast
import operator
import re
from typing import Optional

from ..textutil import words_to_digits

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv}
_WORDS = [(r"\b(?:multiplied by|times|into|guna|gunaa|x|cross)\b", "*"), (r"\b(?:divided by|by|bhag|upon)\b", "/"),
          (r"\b(?:plus|jod|jode|add|and)\b", "+"), (r"\b(?:minus|ghata|ghatao|less)\b", "-"),
          (r"\b(?:to the power of|power|raised to)\b", "**"), (r"\b(?:mod|modulo)\b", "%")]
_LEAD = re.compile(r"^(?:what(?:'s| is)|calculate|compute|solve|kitna hai|kitne hote hain|batao|tell me|how much is|"
                   r"find|evaluate|answer)\s+", re.I)


def _eval(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        a, b = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and (abs(b) > 64 or abs(a) > 1e6):
            raise ValueError("exponent too large")
        return _OPS[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return -_eval(node.operand) if isinstance(node.op, ast.USub) else _eval(node.operand)
    raise ValueError("unsupported expression")


def to_expression(text: str) -> Optional[str]:
    t = words_to_digits(text.strip().lower()).replace("\u00d7", "*").replace("\u00f7", "/").replace("^", "**")
    t = t.replace("\u2212", "-").rstrip("?=. ")
    t = _LEAD.sub("", t)
    t = re.sub(r"(\d)\s*x\s*(\d)", r"\1*\2", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*%\s*of\s*(\d+(?:\.\d+)?)", r"(\1/100)*\2", t)
    for pat, rep in _WORDS:
        t = re.sub(pat, rep, t)
    t = re.sub(r"\b(?:hai|kya|is|equal to|equals)\b", "", t).strip()
    if not re.search(r"\d", t) or not re.search(r"[-+*/%]", t):
        return None
    if not re.fullmatch(r"[\d\s.+\-*/%()]+", t):
        return None
    return t


def calculate(text: str) -> Optional[str]:
    """Returns the formatted answer ("100") or None when the text is not plain arithmetic."""
    expr = to_expression(text)
    if not expr:
        return None
    try:
        val = _eval(ast.parse(expr, mode="eval"))
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, RecursionError):
        return None
    if isinstance(val, float):
        if val != val or val in (float("inf"), float("-inf")):
            return None
        val = round(val, 8)
        return str(int(val)) if val == int(val) else f"{val:g}"
    return str(val)
