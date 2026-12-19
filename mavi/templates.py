# -*- coding: utf-8 -*-
"""Complete, runnable starter projects (standard library only, so nothing needs installing)."""
from __future__ import annotations

SNAKE = '''"""Snake - arrow keys or WASD to move, Space to restart. Standard library only (tkinter)."""
import random
import tkinter as tk

CELL, COLS, ROWS = 20, 30, 22
KEYS = {"Up": (0, -1), "Down": (0, 1), "Left": (-1, 0), "Right": (1, 0),
        "w": (0, -1), "s": (0, 1), "a": (-1, 0), "d": (1, 0)}


class SnakeGame:
    def __init__(self, root):
        self.root = root
        root.title("Snake")
        root.resizable(False, False)
        self.canvas = tk.Canvas(root, width=CELL * COLS, height=CELL * ROWS, bg="#101018", highlightthickness=0)
        self.canvas.pack()
        self.label = tk.Label(root, font=("Segoe UI", 12))
        self.label.pack()
        root.bind("<Key>", self.on_key)
        self.reset()
        self.tick()

    def reset(self):
        self.snake = [(COLS // 2, ROWS // 2), (COLS // 2 - 1, ROWS // 2), (COLS // 2 - 2, ROWS // 2)]
        self.direction = self.pending = (1, 0)
        self.score, self.alive, self.delay = 0, True, 120
        self.place_food()

    def place_food(self):
        free = [(x, y) for x in range(COLS) for y in range(ROWS) if (x, y) not in self.snake]
        self.food = random.choice(free) if free else None

    def on_key(self, event):
        if event.keysym in KEYS:
            d = KEYS[event.keysym]
            if (d[0] + self.direction[0], d[1] + self.direction[1]) != (0, 0):
                self.pending = d
        elif event.keysym == "space" and not self.alive:
            self.reset()

    def tick(self):
        if self.alive:
            self.direction = self.pending
            head = (self.snake[0][0] + self.direction[0], self.snake[0][1] + self.direction[1])
            if not (0 <= head[0] < COLS and 0 <= head[1] < ROWS) or head in self.snake:
                self.alive = False
            else:
                self.snake.insert(0, head)
                if head == self.food:
                    self.score += 1
                    self.delay = max(55, self.delay - 3)
                    self.place_food()
                else:
                    self.snake.pop()
        self.draw()
        self.root.after(self.delay, self.tick)

    def draw(self):
        c = self.canvas
        c.delete("all")
        if self.food:
            x, y = self.food
            c.create_oval(x * CELL + 2, y * CELL + 2, x * CELL + CELL - 2, y * CELL + CELL - 2, fill="#ff5252", outline="")
        for i, (x, y) in enumerate(self.snake):
            c.create_rectangle(x * CELL + 1, y * CELL + 1, x * CELL + CELL - 1, y * CELL + CELL - 1,
                               fill="#00e676" if i else "#b9f6ca", outline="")
        if not self.alive:
            c.create_text(CELL * COLS / 2, CELL * ROWS / 2, text="Game over - press Space", fill="white",
                          font=("Segoe UI", 20, "bold"))
        self.label.config(text=f"Score: {self.score}")


if __name__ == "__main__":
    window = tk.Tk()
    SnakeGame(window)
    window.mainloop()
'''

PONG = '''"""Pong vs the computer - W/S or Up/Down to move. Standard library only (tkinter)."""
import random
import tkinter as tk

W, H, PAD_H, PAD_W, BALL = 640, 400, 70, 10, 10


class Pong:
    def __init__(self, root):
        self.root = root
        root.title("Pong")
        root.resizable(False, False)
        self.canvas = tk.Canvas(root, width=W, height=H, bg="black", highlightthickness=0)
        self.canvas.pack()
        self.keys = set()
        root.bind("<KeyPress>", lambda e: self.keys.add(e.keysym))
        root.bind("<KeyRelease>", lambda e: self.keys.discard(e.keysym))
        self.left = self.right = (H - PAD_H) / 2
        self.score = [0, 0]
        self.serve(random.choice((-1, 1)))
        self.step()

    def serve(self, direction):
        self.bx, self.by = W / 2, H / 2
        self.vx, self.vy = 5 * direction, random.choice((-3, -2, 2, 3))

    def step(self):
        if {"w", "Up"} & self.keys:
            self.left = max(0, self.left - 7)
        if {"s", "Down"} & self.keys:
            self.left = min(H - PAD_H, self.left + 7)
        target = self.by - PAD_H / 2
        self.right += max(-5, min(5, target - self.right))
        self.right = max(0, min(H - PAD_H, self.right))
        self.bx += self.vx
        self.by += self.vy
        if self.by <= 0 or self.by >= H - BALL:
            self.vy = -self.vy
        if self.bx <= 20 + PAD_W and self.left <= self.by <= self.left + PAD_H and self.vx < 0:
            self.vx, self.vy = -self.vx * 1.05, self.vy + (self.by - self.left - PAD_H / 2) / 20
        if self.bx >= W - 20 - PAD_W - BALL and self.right <= self.by <= self.right + PAD_H and self.vx > 0:
            self.vx = -self.vx * 1.05
        if self.bx < 0:
            self.score[1] += 1
            self.serve(1)
        elif self.bx > W:
            self.score[0] += 1
            self.serve(-1)
        self.draw()
        self.root.after(16, self.step)

    def draw(self):
        c = self.canvas
        c.delete("all")
        c.create_line(W / 2, 0, W / 2, H, fill="#444", dash=(4, 6))
        c.create_rectangle(20, self.left, 20 + PAD_W, self.left + PAD_H, fill="white")
        c.create_rectangle(W - 20 - PAD_W, self.right, W - 20, self.right + PAD_H, fill="white")
        c.create_oval(self.bx, self.by, self.bx + BALL, self.by + BALL, fill="#ffb300")
        c.create_text(W / 2, 24, text=f"{self.score[0]}   {self.score[1]}", fill="white", font=("Consolas", 22))


if __name__ == "__main__":
    window = tk.Tk()
    Pong(window)
    window.mainloop()
'''

TICTACTOE = '''"""Tic-tac-toe vs the computer (you are X). Standard library only (tkinter)."""
import tkinter as tk

LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]


def winner(b):
    for a, c, d in LINES:
        if b[a] and b[a] == b[c] == b[d]:
            return b[a]
    return "draw" if all(b) else None


def minimax(b, player):
    w = winner(b)
    if w:
        return {"O": 1, "X": -1, "draw": 0}[w], None
    best = (-2 if player == "O" else 2, None)
    for i in range(9):
        if not b[i]:
            b[i] = player
            score, _ = minimax(b, "X" if player == "O" else "O")
            b[i] = ""
            if (player == "O" and score > best[0]) or (player == "X" and score < best[0]):
                best = (score, i)
    return best


class Game:
    def __init__(self, root):
        root.title("Tic-tac-toe")
        self.board = [""] * 9
        self.buttons = []
        for i in range(9):
            b = tk.Button(root, text="", width=5, height=2, font=("Segoe UI", 26, "bold"), command=lambda i=i: self.play(i))
            b.grid(row=i // 3, column=i % 3)
            self.buttons.append(b)
        self.status = tk.Label(root, text="Your move (X)", font=("Segoe UI", 12))
        self.status.grid(row=3, column=0, columnspan=2)
        tk.Button(root, text="Restart", command=self.restart).grid(row=3, column=2)

    def restart(self):
        self.board = [""] * 9
        for b in self.buttons:
            b.config(text="", state="normal")
        self.status.config(text="Your move (X)")

    def play(self, i):
        if self.board[i] or winner(self.board):
            return
        self.board[i] = "X"
        if not self.finish():
            _, move = minimax(self.board, "O")
            self.board[move] = "O"
            self.finish()
        for b, v in zip(self.buttons, self.board):
            b.config(text=v)

    def finish(self):
        w = winner(self.board)
        if w:
            self.status.config(text="Draw!" if w == "draw" else f"{w} wins!")
            return True
        return False


if __name__ == "__main__":
    window = tk.Tk()
    Game(window)
    window.mainloop()
'''

CALCULATOR_PY = '''"""Simple calculator. Expressions are evaluated safely (no eval)."""
import ast
import operator
import tkinter as tk

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.Pow: operator.pow, ast.USub: operator.neg}


def evaluate(node):
    if isinstance(node, ast.Expression):
        return evaluate(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        return OPS[type(node.op)](evaluate(node.left), evaluate(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in OPS:
        return OPS[type(node.op)](evaluate(node.operand))
    raise ValueError("unsupported")


def calculate(text):
    try:
        value = evaluate(ast.parse(text, mode="eval"))
        return str(int(value)) if float(value).is_integer() else f"{value:.10g}"
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError):
        return "Error"


class App:
    def __init__(self, root):
        root.title("Calculator")
        self.var = tk.StringVar()
        tk.Entry(root, textvariable=self.var, font=("Consolas", 20), justify="right").grid(row=0, column=0, columnspan=4, sticky="ew")
        keys = ["7", "8", "9", "/", "4", "5", "6", "*", "1", "2", "3", "-", "0", ".", "=", "+"]
        for i, k in enumerate(keys):
            tk.Button(root, text=k, width=5, height=2, font=("Segoe UI", 14), command=lambda k=k: self.press(k)).grid(row=1 + i // 4, column=i % 4)
        tk.Button(root, text="C", command=lambda: self.var.set(""), font=("Segoe UI", 14)).grid(row=5, column=0, columnspan=4, sticky="ew")
        root.bind("<Return>", lambda e: self.press("="))

    def press(self, k):
        self.var.set(calculate(self.var.get()) if k == "=" else self.var.get() + k)


if __name__ == "__main__":
    window = tk.Tk()
    App(window)
    window.mainloop()
'''

SCRIPT_PY = '''"""Starter script: run with  python main.py  [name]"""
import sys


def main(argv):
    name = argv[1] if len(argv) > 1 else "world"
    print(f"Hello, {name}!")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
'''

WEBSITE = {
    "index.html": '''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>My Website</title><link rel="stylesheet" href="style.css"></head>
<body><header><h1>My Website</h1><p>Built by MAVI</p></header>
<main><button id="btn">Click me</button><p id="out"></p></main>
<script src="script.js"></script></body></html>
''',
    "style.css": "body{font-family:Segoe UI,Arial,sans-serif;margin:0;background:#0b0f19;color:#e6edf7;text-align:center}\n"
                 "header{padding:3rem 1rem;background:linear-gradient(135deg,#ff9800,#ff5722);color:#111}\n"
                 "button{margin-top:2rem;padding:.8rem 1.6rem;font-size:1rem;border:0;border-radius:8px;background:#ff9800;cursor:pointer}\n",
    "script.js": "let n = 0;\ndocument.getElementById('btn').addEventListener('click', () => {\n"
                 "  n += 1;\n  document.getElementById('out').textContent = `Clicked ${n} time${n === 1 ? '' : 's'}`;\n});\n",
}

JS_CALC = {
    "index.html": '''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Calculator</title>
<style>body{font-family:Segoe UI,sans-serif;display:grid;place-items:center;height:100vh;background:#10131c;color:#fff}
#app{width:260px}#screen{width:100%;font-size:1.6rem;text-align:right;padding:.5rem;box-sizing:border-box}
.keys{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-top:8px}button{padding:.9rem;font-size:1.1rem}</style></head>
<body><div id="app"><input id="screen" readonly><div class="keys" id="keys"></div></div><script src="script.js"></script></body></html>
''',
    "script.js": '''const keys = ["7","8","9","/","4","5","6","*","1","2","3","-","0",".","=","+"];
const screen = document.getElementById("screen");
function calc(expr) {
  if (!/^[0-9+\\-*/. ()]+$/.test(expr)) return "Error";
  try { const v = Function('"use strict"; return (' + expr + ')')(); return Number.isFinite(v) ? String(v) : "Error"; }
  catch { return "Error"; }
}
keys.forEach(k => {
  const b = document.createElement("button"); b.textContent = k;
  b.onclick = () => { screen.value = k === "=" ? calc(screen.value) : screen.value + k; };
  document.getElementById("keys").appendChild(b);
});
''',
}

NODE_APP = {
    "package.json": '{\n  "name": "mavi-node-app",\n  "version": "1.0.0",\n  "main": "index.js",\n  "scripts": {"start": "node index.js"}\n}\n',
    "index.js": "const name = process.argv[2] || 'world';\nconsole.log(`Hello, ${name}!`);\n",
}


def files_for(kind: str, language: str, game_type: str = "") -> tuple[dict, str]:
    """Returns ({filename: content}, human description)."""
    kind, language, game_type = (kind or "script").lower(), (language or "").lower(), (game_type or "").lower()
    if kind == "website" or language == "html":
        return dict(WEBSITE), "a small website (index.html, style.css, script.js)"
    if kind == "calculator":
        if language in ("javascript", "html"):
            return dict(JS_CALC), "a web calculator (index.html, script.js)"
        return {"main.py": CALCULATOR_PY}, "a calculator"
    if language == "javascript":
        return dict(NODE_APP), "a Node.js starter (index.js)"
    if kind == "game":
        table = {"pong": (PONG, "Pong"), "tictactoe": (TICTACTOE, "Tic-tac-toe")}
        src, label = table.get(game_type, (SNAKE, "Snake"))
        return {"main.py": src}, f"a {label} game"
    return {"main.py": SCRIPT_PY}, "a Python starter script"
