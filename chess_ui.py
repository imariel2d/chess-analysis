"""Desktop UI for the offline chess analysis assistant.

A Tkinter window showing:
  - a chessboard that updates as moves are entered
  - a WHITE | BLACK move-history table
  - Stockfish's best move + evaluation for the side to move
  - a "type a move" box (natural language or algebraic)
  - a microphone ON/OFF toggle (Vosk speech-to-text)

Threading model: Tkinter is single-threaded and not thread-safe, so the mic
listener and Stockfish analysis run on background threads that push results
onto a queue; the UI drains that queue on the main thread via root.after().

Run:  ./venv/bin/python chess_ui.py
"""

from __future__ import annotations

import math
import queue
import threading
import tkinter as tk
from tkinter import ttk

import chess

from chess_engine.board import GameState
from chess_engine.matcher import match_move
from chess_engine.stockfish import Engine
from speech.recognizer import Recognizer
from speech.speaker import Speaker

# Unicode glyphs for pieces, keyed by python-chess symbol.
_GLYPHS = {
    "K": "♔", "Q": "♕", "R": "♖",
    "B": "♗", "N": "♘", "P": "♙",
    "k": "♚", "q": "♛", "r": "♜",
    "b": "♝", "n": "♞", "p": "♟",
}

# Soft, low-contrast "warm paper" palette — gentle on the eyes: muted tones,
# no near-black-on-near-white pairing, calm accents.
LIGHT = "#E4D9C3"     # light board square (soft cream)
DARK = "#B7A184"      # dark board square (soft taupe)
SELECT = "#D8CB93"    # picked-up (source) square — muted gold
TARGET = "#D8CB93"
CAPTURE = "#CBA0A0"   # legal capture — dusty rose
DOT = "#8A9A78"       # legal-move dot — sage
PIECE_FG = "#33302B"  # piece glyphs — soft near-black, not pure black

WHITE_BAR = "#F0EBE1"  # eval bar — White's share (cream)
BLACK_BAR = "#575147"  # eval bar — Black's share (brown-grey)
BG = "#E9E4DA"        # window background — warm light grey
PANEL = "#DED8CC"     # side panel
PANEL2 = "#EFEAE1"    # inputs / table background
TEXT = "#575147"      # soft dark brown-grey (not pure black)
MUTED = "#8C8577"     # secondary text
ACCENT = "#7E9A83"    # muted sage green (buttons, best move)
BTN = "#C9C2B4"       # neutral button
BTN_TEXT = "#4A453D"
MIC_ON = "#7E9A83"    # calm green
MIC_OFF = "#C29B9B"   # calm rose


class ChessUI:
    def __init__(self, root: tk.Tk, think_time: float = 0.5) -> None:
        self.root = root
        self.think_time = think_time

        self.game = GameState()
        self.speaker = Speaker(enabled=True)
        self.engine = Engine().__enter__()   # kept open for the session
        self.san_history: list[str] = []      # SAN of each played move

        self.recognizer: Recognizer | None = None
        self.mic_on = False
        self._mic_thread: threading.Thread | None = None
        self.voice_on = True   # spoken replies (text-to-speech) on/off

        # Drag-and-drop state.
        self._sq_of_label: dict[tk.Label, int] = {}
        self._drag_from: int | None = None
        self._drag_label: tk.Label | None = None
        self._legal_targets: dict[int, chess.Move] = {}  # to_square -> move

        # Latest engine best move for the current position (None until analysed
        # or once superseded by a new move).
        self._best_move: chess.Move | None = None
        # Last evaluation (White POV) for redrawing the bar, e.g. on flip.
        self._last_eval: tuple[int | None, int | None] = (0, None)  # (cp, mate)

        # Board orientation. False = White at bottom, True = Black at bottom.
        self.flipped = False
        self._rank_labels: dict[int, tk.Label] = {}
        self._file_labels: dict[int, tk.Label] = {}

        # Background workers post (kind, payload) tuples here.
        self.q: "queue.Queue[tuple[str, object]]" = queue.Queue()

        # A single engine worker thread serializes all Stockfish access
        # (python-chess engines are NOT safe to call from multiple threads).
        # New requests overwrite the pending one, so we always analyse the
        # latest position and skip stale intermediate ones.
        self._closing = False
        self._pending_board: chess.Board | None = None
        self._analysis_cv = threading.Condition()
        threading.Thread(target=self._engine_worker, daemon=True).start()

        self._build_ui()
        self._refresh_board()
        self.root.after(100, self._drain_queue)
        self._analyse_async()  # opening suggestion

    # --- UI construction ---------------------------------------------------

    def _build_ui(self) -> None:
        self.root.title("Chess Voice Assistant")
        self.root.configure(bg=BG)
        self.root.geometry("760x620")

        main = tk.Frame(self.root, bg=BG)
        main.pack(fill="both", expand=True, padx=12, pady=12)

        # Left: eval bar + chessboard.
        left = tk.Frame(main, bg=BG)
        left.pack(side="left", padx=(0, 12))

        board_row = tk.Frame(left, bg=BG)
        board_row.pack()

        eval_col = tk.Frame(board_row, bg=BG)
        eval_col.pack(side="left", padx=(0, 8))
        self.eval_canvas = tk.Canvas(
            eval_col, width=24, height=392, bg=BLACK_BAR,
            highlightthickness=1, highlightbackground="#CFC8BA")
        self.eval_canvas.pack()
        self.eval_num = tk.Label(eval_col, text="0.0", bg=BG, fg=MUTED,
                                 font=("Helvetica", 10, "bold"))
        self.eval_num.pack(pady=(3, 0))

        self.square_labels: dict[int, tk.Label] = {}
        self._board_frame = tk.Frame(board_row, bg=BG)
        self._board_frame.pack(side="left")
        coord_font = ("Helvetica", 11, "bold")

        # Create square labels once; positions are assigned by _layout_board().
        for rank in range(8):
            for file in range(8):
                sq = chess.square(file, rank)
                is_light = (file + rank) % 2 == 1
                lbl = tk.Label(
                    self._board_frame, text="", width=2,
                    font=("DejaVu Sans", 30),
                    bg=LIGHT if is_light else DARK,
                    fg=PIECE_FG,
                )
                self.square_labels[sq] = lbl
                self._sq_of_label[lbl] = sq
                lbl.bind("<Button-1>", self._on_press)
                lbl.bind("<B1-Motion>", self._on_drag)
                lbl.bind("<ButtonRelease-1>", self._on_release)

        # Coordinate labels (created once, repositioned on flip).
        for rank in range(8):
            self._rank_labels[rank] = tk.Label(
                self._board_frame, text=str(rank + 1), bg=BG, fg=MUTED,
                font=coord_font, width=2)
        for file in range(8):
            self._file_labels[file] = tk.Label(
                self._board_frame, text="abcdefgh"[file], bg=BG, fg=MUTED,
                font=coord_font)

        self._layout_board()
        self._draw_eval(0, None)

        self.turn_label = tk.Label(
            left, text="White to move", bg=BG, fg=TEXT,
            font=("Helvetica", 14, "bold"),
        )
        self.turn_label.pack(pady=(10, 4))

        self.best_label = tk.Label(
            left, text="", bg=BG, fg=ACCENT,
            font=("Helvetica", 13), wraplength=340, justify="center",
        )
        self.best_label.pack(pady=2)

        self.best_btn = tk.Button(
            left, text="▶  Play Best Move", command=self._play_best,
            bg=ACCENT, fg="white", relief="flat", borderwidth=0,
            highlightthickness=0, font=("Helvetica", 12, "bold"),
            state="disabled",
        )
        self.best_btn.pack(pady=(4, 0), ipadx=6, ipady=2)

        # Right: move table + controls.
        right = tk.Frame(main, bg=PANEL)
        right.pack(side="left", fill="both", expand=True)

        tk.Label(right, text="Moves", bg=PANEL, fg=TEXT,
                 font=("Helvetica", 13, "bold")).pack(pady=(8, 4))

        table_frame = tk.Frame(right, bg=PANEL)
        table_frame.pack(fill="both", expand=True, padx=8)

        style = ttk.Style()
        style.theme_use("default")
        style.configure("Moves.Treeview", background=PANEL2,
                        fieldbackground=PANEL2, foreground=TEXT,
                        rowheight=24, font=("Menlo", 12), borderwidth=0)
        style.configure("Moves.Treeview.Heading",
                        background=PANEL, foreground=MUTED,
                        font=("Helvetica", 11, "bold"))
        style.map("Moves.Treeview", background=[("selected", "#CDBE9A")],
                  foreground=[("selected", TEXT)])

        self.tree = ttk.Treeview(
            table_frame, columns=("num", "white", "black"),
            show="headings", style="Moves.Treeview", height=12,
        )
        self.tree.heading("num", text="#")
        self.tree.heading("white", text="WHITE")
        self.tree.heading("black", text="BLACK")
        self.tree.column("num", width=36, anchor="center")
        self.tree.column("white", width=110, anchor="center")
        self.tree.column("black", width=110, anchor="center")
        scroll = ttk.Scrollbar(table_frame, orient="vertical",
                               command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        # Controls: mic toggle + input + buttons.
        controls = tk.Frame(right, bg=PANEL)
        controls.pack(fill="x", padx=8, pady=8)

        toggle_row = tk.Frame(controls, bg=PANEL)
        toggle_row.pack(fill="x", pady=(0, 6))
        self.mic_btn = tk.Button(
            toggle_row, text="\U0001F3A4  Mic: OFF", command=self._toggle_mic,
            bg=MIC_OFF, fg=BTN_TEXT, font=("Helvetica", 12, "bold"),
            relief="flat", activebackground=MIC_OFF, borderwidth=0,
            highlightthickness=0,
        )
        self.mic_btn.pack(side="left", fill="x", expand=True, padx=(0, 3))
        self.voice_btn = tk.Button(
            toggle_row, text="\U0001F50A  Voice: ON", command=self._toggle_voice,
            bg=MIC_ON, fg=BTN_TEXT, font=("Helvetica", 12, "bold"),
            relief="flat", activebackground=MIC_ON, borderwidth=0,
            highlightthickness=0,
        )
        self.voice_btn.pack(side="left", fill="x", expand=True, padx=(3, 0))

        entry_row = tk.Frame(controls, bg=PANEL)
        entry_row.pack(fill="x")
        self.entry = tk.Entry(entry_row, font=("Helvetica", 13),
                              bg=PANEL2, fg=TEXT, insertbackground=TEXT,
                              relief="flat", highlightthickness=1,
                              highlightbackground="#CFC8BA")
        self.entry.pack(side="left", fill="x", expand=True, ipady=3)
        self.entry.bind("<Return>", lambda _e: self._submit_typed())
        tk.Button(entry_row, text="Play", command=self._submit_typed,
                  bg=ACCENT, fg="white", relief="flat", borderwidth=0,
                  highlightthickness=0,
                  font=("Helvetica", 11, "bold")).pack(side="left", padx=(6, 0))

        btn_row = tk.Frame(controls, bg=PANEL)
        btn_row.pack(fill="x", pady=(6, 0))
        for text, cmd in (("Undo", self._undo),
                          ("Switch Sides ⇅", self._flip_board),
                          ("New Game", self._new_game)):
            tk.Button(btn_row, text=text, command=cmd, bg=BTN, fg=BTN_TEXT,
                      relief="flat", borderwidth=0, highlightthickness=0,
                      font=("Helvetica", 11)).pack(
                      side="left", expand=True, fill="x", padx=2)

        self.status = tk.Label(right, text="Ready.", bg=PANEL, fg=MUTED,
                               font=("Helvetica", 11), anchor="w")
        self.status.pack(fill="x", padx=8, pady=(0, 8))

    # --- board orientation ------------------------------------------------

    def _layout_board(self) -> None:
        """(Re)grid squares and coordinates for the current orientation."""
        for sq, lbl in self.square_labels.items():
            file, rank = chess.square_file(sq), chess.square_rank(sq)
            if self.flipped:            # Black at bottom
                row, col = rank, 8 - file
            else:                        # White at bottom
                row, col = 7 - rank, file + 1
            lbl.grid(row=row, column=col, ipadx=4, ipady=2)

        for rank, lbl in self._rank_labels.items():
            lbl.grid(row=(rank if self.flipped else 7 - rank), column=0)
        for file, lbl in self._file_labels.items():
            lbl.grid(row=8, column=(8 - file if self.flipped else file + 1))

    def _flip_board(self) -> None:
        self.flipped = not self.flipped
        self._layout_board()
        self._draw_eval(*self._last_eval)  # White's side follows the board
        side = "Black" if self.flipped else "White"
        self._set_status(f"Board flipped — {side} at bottom.")

    def _draw_eval(self, score_cp: int | None, mate_in: int | None) -> None:
        """Render the vertical eval bar. White fills from the side of the
        board White is on; a logistic maps centipawns to a bar fraction."""
        self._last_eval = (score_cp, mate_in)
        H = int(self.eval_canvas.cget("height"))
        W = int(self.eval_canvas.cget("width"))

        if mate_in is not None:
            white_frac = 1.0 if mate_in > 0 else 0.0
            label = f"M{abs(mate_in)}"
        else:
            cp = score_cp if score_cp is not None else 0
            white_frac = 1.0 / (1.0 + math.exp(-cp / 400.0))  # ~win prob
            label = f"{cp / 100.0:+.1f}"
        white_frac = max(0.02, min(0.98, white_frac))  # always show a sliver

        c = self.eval_canvas
        c.delete("all")
        c.create_rectangle(0, 0, W, H, fill=BLACK_BAR, width=0)
        wh = white_frac * H
        if self.flipped:                         # White at top
            c.create_rectangle(0, 0, W, wh, fill=WHITE_BAR, width=0)
        else:                                    # White at bottom
            c.create_rectangle(0, H - wh, W, H, fill=WHITE_BAR, width=0)
        c.create_line(0, H / 2, W, H / 2, fill="#9A9385")  # midline
        self.eval_num.config(text=label)

    # --- board / table rendering ------------------------------------------

    def _refresh_board(self) -> None:
        for sq, lbl in self.square_labels.items():
            piece = self.game.board.piece_at(sq)
            lbl.config(text=_GLYPHS.get(piece.symbol(), "") if piece else "")
        self.turn_label.config(
            text=self.game.outcome_text() or f"{self.game.turn_name} to move")

    def _refresh_table(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for i in range(0, len(self.san_history), 2):
            num = i // 2 + 1
            white = self.san_history[i]
            black = self.san_history[i + 1] if i + 1 < len(self.san_history) else ""
            self.tree.insert("", "end", values=(num, white, black))
        children = self.tree.get_children()
        if children:
            self.tree.see(children[-1])

    def _set_status(self, text: str) -> None:
        self.status.config(text=text)

    # --- move handling -----------------------------------------------------

    def _apply_text(self, raw: str) -> None:
        """Interpret raw text as a command or a move and apply it."""
        raw = raw.strip()
        if not raw:
            return
        cmd = raw.lower()
        if cmd in ("undo", "back"):
            self._undo()
            return
        if cmd in ("new game", "reset"):
            self._new_game()
            return

        result = match_move(self.game.board, raw)
        if result.error:
            self._set_status(f"❌ {result.error} (it's {self.game.turn_name}'s turn)")
            return
        if result.ambiguous:
            opts = ", ".join(self.game.board.san(m) for m in result.candidates)
            self._set_status(f"\U0001F914 Ambiguous — did you mean: {opts}?")
            return
        self._commit_move(result.move)

    def _play_best(self) -> None:
        """Play the engine's suggested best move for the current position."""
        move = self._best_move
        if move is None or move not in self.game.board.legal_moves:
            self._set_status("No best move ready yet — let it finish thinking.")
            return
        self._commit_move(move)

    def _commit_move(self, move: chess.Move) -> None:
        """Apply an already-validated legal move and update everything."""
        san = self.game.board.san(move)
        self.game.push(move)
        self.san_history.append(san)
        self._set_status(f"✅ Played {san}")
        self._refresh_board()
        self._refresh_table()

        if self.game.is_game_over:
            self._say_async(self.game.outcome_text() or "Game over.")
            return
        self._analyse_async()

    def _submit_typed(self) -> None:
        raw = self.entry.get()
        self.entry.delete(0, "end")
        self._apply_text(raw)

    # --- drag-and-drop + legal-move highlighting --------------------------

    @staticmethod
    def _base_bg(sq: int) -> str:
        is_light = (chess.square_file(sq) + chess.square_rank(sq)) % 2 == 1
        return LIGHT if is_light else DARK

    def _on_press(self, event: tk.Event) -> None:
        sq = self._sq_of_label.get(event.widget)
        if sq is None:
            return
        board = self.game.board
        piece = board.piece_at(sq)
        if piece is None or piece.color != board.turn:
            return  # empty square or not the side to move — nothing to grab

        # Collect legal destinations; auto-queen for promotions.
        self._legal_targets = {}
        for m in board.legal_moves:
            if m.from_square != sq:
                continue
            if m.to_square not in self._legal_targets or m.promotion == chess.QUEEN:
                self._legal_targets[m.to_square] = m

        self._drag_from = sq
        self._highlight(sq)

        # Lift the piece: hide it on its square and float a copy under the cursor.
        glyph = _GLYPHS.get(piece.symbol(), "")
        self.square_labels[sq].config(text="")
        self._drag_label = tk.Label(
            self.root, text=glyph, font=("DejaVu Sans", 30),
            bg=SELECT, fg=PIECE_FG,
        )
        self._move_drag_label(event)

    def _on_drag(self, event: tk.Event) -> None:
        if self._drag_label is not None:
            self._move_drag_label(event)

    def _move_drag_label(self, event: tk.Event) -> None:
        x = event.x_root - self.root.winfo_rootx() - 18
        y = event.y_root - self.root.winfo_rooty() - 22
        self._drag_label.place(x=x, y=y)

    def _on_release(self, event: tk.Event) -> None:
        if self._drag_from is None:
            return
        # Destroy the floating piece first so winfo_containing sees the square.
        if self._drag_label is not None:
            self._drag_label.destroy()
            self._drag_label = None

        target_widget = self.root.winfo_containing(event.x_root, event.y_root)
        target_sq = self._sq_of_label.get(target_widget)
        move = self._legal_targets.get(target_sq) if target_sq is not None else None

        self._clear_highlights()
        self._drag_from = None
        self._legal_targets = {}

        if move is not None:
            self._commit_move(move)
        else:
            self._refresh_board()  # snap the lifted piece back

    def _highlight(self, src: int) -> None:
        self.square_labels[src].config(bg=SELECT)
        for tsq in self._legal_targets:
            lbl = self.square_labels[tsq]
            if self.game.board.piece_at(tsq) is not None:
                lbl.config(bg=CAPTURE)          # capture: tint the square
            else:
                lbl.config(text="●", fg=DOT)  # empty: show a dot

    def _clear_highlights(self) -> None:
        for sq, lbl in self.square_labels.items():
            lbl.config(bg=self._base_bg(sq))
        self._refresh_board()  # restores piece glyphs / clears dots

    def _undo(self) -> None:
        undone = self.game.undo()
        if undone is None:
            self._set_status("Nothing to undo.")
            return
        if self.san_history:
            self.san_history.pop()
        self._set_status("Took back last move.")
        self._refresh_board()
        self._refresh_table()
        self._analyse_async()  # refresh the best-move suggestion

    def _new_game(self) -> None:
        self.game.reset()
        self.san_history.clear()
        self._set_status("New game.")
        self._refresh_board()
        self._refresh_table()
        self._analyse_async()

    # --- background workers ------------------------------------------------

    def _analyse_async(self) -> None:
        """Queue the current position for analysis on the engine worker.

        Passes a *copy* so the worker never reads a board the main thread is
        mutating. A newer request supersedes any not-yet-started one.
        """
        if self.game.is_game_over:
            return
        # Invalidate the previous best move until the new one arrives.
        self._best_move = None
        self.best_btn.config(state="disabled")
        self._set_status("Thinking…")
        with self._analysis_cv:
            self._pending_board = self.game.board.copy()
            self._analysis_cv.notify()

    def _engine_worker(self) -> None:
        """The only thread that ever touches the Stockfish engine."""
        while True:
            with self._analysis_cv:
                while self._pending_board is None and not self._closing:
                    self._analysis_cv.wait()
                if self._closing:
                    return
                board = self._pending_board
                self._pending_board = None
            try:
                analysis = self.engine.analyse(board, self.think_time)
                turn = "White" if board.turn == chess.WHITE else "Black"
                self.q.put(("analysis", (analysis, turn)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("status", f"Engine error: {exc}"))

    def _say_async(self, text: str) -> None:
        if not self.voice_on:
            return
        threading.Thread(target=lambda: self.speaker.say(text),
                         daemon=True).start()

    def _toggle_voice(self) -> None:
        self.voice_on = not self.voice_on
        if self.voice_on:
            self.voice_btn.config(text="\U0001F50A  Voice: ON", bg=MIC_ON)
            self._set_status("Spoken replies on.")
        else:
            self.voice_btn.config(text="\U0001F507  Voice: OFF", bg=MIC_OFF)
            self._set_status("Spoken replies off.")
            self.speaker.stop()  # cut off anything mid-sentence

    def _toggle_mic(self) -> None:
        if self.mic_on:
            self.mic_on = False
            self.mic_btn.config(text="\U0001F3A4  Mic: OFF", bg=MIC_OFF)
            self._set_status("Mic off.")
            return

        # Lazily construct the recognizer on first use.
        if self.recognizer is None:
            self._set_status("Loading speech model…")
            self.root.update_idletasks()
            self.recognizer = Recognizer()
        if not self.recognizer.available:
            self._set_status("⚠ Mic unavailable — check the Vosk model.")
            self.mic_btn.config(text="\U0001F3A4  Mic: OFF", bg=MIC_OFF)
            return

        self.mic_on = True
        self.mic_btn.config(text="\U0001F3A4  Mic: ON (listening)", bg=MIC_ON)
        self._set_status("Listening… say a move.")
        self._mic_thread = threading.Thread(target=self._mic_loop, daemon=True)
        self._mic_thread.start()

    def _mic_loop(self) -> None:
        """Continuously listen while mic is on; enqueue each heard utterance."""
        while self.mic_on:
            try:
                text = self.recognizer.listen()
            except Exception as exc:  # noqa: BLE001
                self.q.put(("status", f"Mic error: {exc}"))
                break
            if text and self.mic_on:
                self.q.put(("heard", text))

    # --- main-thread queue drain ------------------------------------------

    def _drain_queue(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "analysis":
                    analysis, turn = payload  # type: ignore[misc]
                    self._on_analysis(analysis, turn)
                elif kind == "heard":
                    self._set_status(f"\U0001F5E3 Heard: \"{payload}\"")
                    self._apply_text(str(payload))
                elif kind == "status":
                    self._set_status(str(payload))
        except queue.Empty:
            pass
        self.root.after(100, self._drain_queue)

    def _on_analysis(self, analysis, turn: str) -> None:  # noqa: ANN001
        self.best_label.config(text=f"Best move for {turn}: {analysis.best_move_san}")
        self._draw_eval(analysis.score_cp, analysis.mate_in)
        # Stash the move and enable the "Play Best Move" button, but only if it
        # still applies to the position on the board right now.
        if analysis.best_move in self.game.board.legal_moves:
            self._best_move = analysis.best_move
            self.best_btn.config(state="normal",
                                 text=f"▶  Play Best: {analysis.best_move_san}")
        self._set_status("Your move.")
        self._say_async(
            f"Best move for {turn}: {analysis.best_move_san}. "
            f"Evaluation: {analysis.spoken_eval()}.")

    def on_close(self) -> None:
        self.mic_on = False
        with self._analysis_cv:
            self._closing = True
            self._analysis_cv.notify()
        try:
            self.engine.close()
        except Exception:  # noqa: BLE001
            pass
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    app = ChessUI(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
