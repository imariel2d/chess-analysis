"""Game state wrapper around python-chess.

Holds the running position, applies moves, supports undo, and exposes a few
conveniences the rest of the app needs (turn name, legal moves, FEN).
"""

from __future__ import annotations

import chess


class GameState:
    """A thin wrapper over chess.Board with undo and readable helpers."""

    def __init__(self, fen: str | None = None) -> None:
        self.board = chess.Board(fen) if fen else chess.Board()

    # --- queries -----------------------------------------------------------

    @property
    def turn_name(self) -> str:
        return "White" if self.board.turn == chess.WHITE else "Black"

    @property
    def is_game_over(self) -> bool:
        return self.board.is_game_over()

    def legal_moves(self) -> list[chess.Move]:
        return list(self.board.legal_moves)

    def outcome_text(self) -> str:
        """Human-readable game result, or '' if the game is ongoing."""
        outcome = self.board.outcome()
        if outcome is None:
            return ""
        if outcome.winner is None:
            return f"Draw by {outcome.termination.name.lower().replace('_', ' ')}"
        winner = "White" if outcome.winner == chess.WHITE else "Black"
        return f"{winner} wins by {outcome.termination.name.lower().replace('_', ' ')}"

    # --- mutations ---------------------------------------------------------

    def push_san(self, san: str) -> chess.Move:
        """Apply a move given in Standard Algebraic Notation (e.g. 'Nf3').

        Raises ValueError if the move is illegal or unparseable.
        """
        move = self.board.parse_san(san)  # raises on illegal/ambiguous
        self.board.push(move)
        return move

    def push(self, move: chess.Move) -> None:
        self.board.push(move)

    def undo(self) -> chess.Move | None:
        """Take back the last move. Returns the undone move, or None if empty."""
        if not self.board.move_stack:
            return None
        return self.board.pop()

    def reset(self) -> None:
        self.board.reset()

    # --- display -----------------------------------------------------------

    def ascii(self) -> str:
        return str(self.board)

    def fen(self) -> str:
        return self.board.fen()
