"""Stockfish engine wrapper: best move + evaluation.

Uses python-chess's UCI engine integration. Requires the `stockfish` binary
on PATH (install with `brew install stockfish` on macOS).
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass

import chess
import chess.engine


@dataclass
class Analysis:
    """Result of analysing a position."""

    best_move: chess.Move
    best_move_san: str
    score_cp: int | None      # centipawns from White's POV; None if mate
    mate_in: int | None       # positive => side to move mates; None otherwise

    def spoken_eval(self) -> str:
        """A short, speakable evaluation summary from White's perspective."""
        if self.mate_in is not None:
            side = "White" if self.mate_in > 0 else "Black"
            return f"Mate in {abs(self.mate_in)} for {side}"
        if self.score_cp is None:
            return "even"
        pawns = self.score_cp / 100.0
        if abs(pawns) < 0.2:
            return "roughly equal"
        leader = "White" if pawns > 0 else "Black"
        return f"{leader} is better by {abs(pawns):.1f}"


class Engine:
    """Context-manager wrapper around a Stockfish UCI process."""

    def __init__(self, binary: str = "stockfish") -> None:
        resolved = shutil.which(binary)
        if resolved is None:
            raise FileNotFoundError(
                f"Could not find '{binary}' on PATH. "
                "Install it with `brew install stockfish`."
            )
        self._binary = resolved
        self._engine: chess.engine.SimpleEngine | None = None

    def __enter__(self) -> "Engine":
        self._engine = chess.engine.SimpleEngine.popen_uci(self._binary)
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._engine is not None:
            self._engine.quit()
            self._engine = None

    def analyse(self, board: chess.Board, think_time: float = 0.5) -> Analysis:
        """Return the best move and evaluation for the given position."""
        if self._engine is None:
            raise RuntimeError("Engine not started. Use `with Engine() as e:`.")

        info = self._engine.analyse(
            board, chess.engine.Limit(time=think_time)
        )
        pov_score = info["score"]                       # relative to side to move
        white_score = pov_score.white()                 # normalise to White POV
        pv = info.get("pv", [])
        best_move = pv[0] if pv else next(iter(board.legal_moves))

        return Analysis(
            best_move=best_move,
            best_move_san=board.san(best_move),
            score_cp=white_score.score(),               # None if forced mate
            mate_in=white_score.mate(),                 # None if no mate
        )
