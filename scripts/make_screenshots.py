"""Generate the README screenshots.

Launches the UI, drives it into a few representative states, and captures each
to ../assets/*.png using macOS `screencapture`.

Run from the project root:
    ./venv/bin/python scripts/make_screenshots.py

Requires macOS Screen Recording permission for your terminal app
(System Settings ▸ Privacy & Security ▸ Screen Recording). Without it,
screencapture fails with "could not create image from display".
"""
import os
import subprocess
import sys
import time
import tkinter as tk

sys.stdout.reconfigure(line_buffering=True)  # show progress as it happens

# Allow running from the project root: make the package importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import chess  # noqa: E402
import chess_ui  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "assets")
os.makedirs(OUT, exist_ok=True)

root = tk.Tk()
app = chess_ui.ChessUI(root, think_time=0.2)
app.speaker._engine = None  # no audio during capture
root.geometry("760x620+140+120")
root.deiconify()
root.lift()


def settle(sec=0.5):
    end = time.time() + sec
    while time.time() < end:
        root.update()
        time.sleep(0.02)


def shot(name):
    settle(0.5)
    x, y = root.winfo_rootx(), root.winfo_rooty()
    w, h = root.winfo_width(), root.winfo_height()
    ty, th = max(0, y - 30), h + 30  # include the title bar
    path = os.path.join(OUT, name)
    try:
        r = subprocess.run(["screencapture", "-x", "-R", f"{x},{ty},{w},{th}", path],
                           stderr=subprocess.PIPE, text=True)
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED {path} ({exc})", flush=True)
        return
    if r.returncode == 0 and os.path.exists(path):
        print(f"saved {path}", flush=True)
    else:
        print(f"FAILED {path} — {(r.stderr or '').strip()}. "
              "Grant Screen Recording permission to your terminal and retry.",
              flush=True)


settle(1.2)
shot("01_start.png")

# Ruy Lopez main line -> populated move table + eval bar.
for mv in ["e4", "e5", "Nf3", "Nc6", "Bb5", "a6", "Ba4", "Nf6", "O-O", "Be7"]:
    app._apply_text(mv)
    settle(0.35)
settle(0.9)
shot("02_midgame.png")

# Legal-move highlights: pick up the f3 knight (no floating piece, clean shot).
sq = chess.F3
app._legal_targets = {m.to_square: m for m in app.game.board.legal_moves
                      if m.from_square == sq}
app._highlight(sq)
shot("03_legalmoves.png")
app._clear_highlights()
settle(0.3)

# Flipped board.
app._flip_board()
shot("04_flipped.png")

root.destroy()
print("DONE")
