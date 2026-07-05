"""Natural-language -> legal move matching.

The core trick: we never trust free text to be valid notation. Instead we ask
python-chess for every *legal* move in the current position and score each one
against the spoken/typed utterance. Because we only ever match legal moves, we
get automatic error-correction (mishearings that don't fit any legal move are
discarded) and ambiguity detection for free.

Handles inputs like:
    "knight takes e5"      "night to f3"     "e4"      "castle kingside"
    "queen h7"             "bishop b5 check" "Nf3"     "short castle"
    "promote to queen e8"  "pawn takes d5"

Returns a MatchResult describing the single best move, or the ambiguity.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import chess

# Spoken words -> piece type. Includes common mishearings ("night").
_PIECE_WORDS: dict[str, int] = {
    "pawn": chess.PAWN,
    "knight": chess.KNIGHT,
    "night": chess.KNIGHT,      # frequent STT mishearing
    "bishop": chess.BISHOP,
    "rook": chess.ROOK,
    "castle": chess.ROOK,       # only when not part of "castle kingside"
    "queen": chess.QUEEN,
    "king": chess.KING,
}

# Spoken number words -> rank digit.
_NUMBER_WORDS: dict[str, str] = {
    "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8",
}

# NATO / phonetic file names -> file letter (optional fallback vocabulary).
_NATO_FILES: dict[str, str] = {
    "alpha": "a", "bravo": "b", "charlie": "c", "delta": "d",
    "echo": "e", "foxtrot": "f", "golf": "g", "hotel": "h",
}

_CAPTURE_WORDS = {"takes", "take", "captures", "capture", "x", "times"}


@dataclass
class ParsedUtterance:
    """Structured intent extracted from raw text."""

    piece: int | None = None            # chess.PAWN..KING, or None if unknown
    dest: str | None = None             # e.g. "e5", or None
    origin_file: str | None = None      # disambiguator, e.g. "g"
    origin_rank: str | None = None      # disambiguator, e.g. "1"
    is_capture: bool = False
    castle_kingside: bool = False
    castle_queenside: bool = False
    promotion: int | None = None        # piece type to promote to
    raw: str = ""


@dataclass
class MatchResult:
    """Outcome of matching an utterance against the legal move list."""

    move: chess.Move | None = None                 # the chosen move, if unambiguous
    candidates: list[chess.Move] = field(default_factory=list)
    error: str | None = None                       # why matching failed, if it did

    @property
    def ok(self) -> bool:
        return self.move is not None

    @property
    def ambiguous(self) -> bool:
        return self.move is None and len(self.candidates) > 1


def _normalize(text: str) -> str:
    text = text.lower().strip()
    # Split things like "e5" into "e 5" so we can token-scan uniformly,
    # while leaving standalone words alone.
    text = re.sub(r"([a-h])\s*([1-8])", r"\1\2", text)  # keep squares joined
    text = text.replace("-", " ")
    return text


def parse_utterance(text: str) -> ParsedUtterance:
    """Extract a structured intent from natural-language or algebraic text."""
    result = ParsedUtterance(raw=text)
    norm = _normalize(text)

    # Castling — check phrases before we treat "castle" as a rook.
    if re.search(r"\b(o-o-o|queenside|long castle|castle queenside)\b", norm):
        result.castle_queenside = True
        return result
    if re.search(r"\b(o-o|kingside|short castle|castle kingside|castle)\b", norm):
        # bare "castle" defaults to kingside; overridden above if queenside said
        result.castle_kingside = True
        return result

    tokens = norm.split()

    # Promotion, e.g. "promote to queen".
    for i, tok in enumerate(tokens):
        if tok in ("promote", "promoting", "equals", "="):
            for later in tokens[i:]:
                if later in _PIECE_WORDS and _PIECE_WORDS[later] != chess.ROOK:
                    result.promotion = _PIECE_WORDS[later]

    # Capture intent.
    if any(t in _CAPTURE_WORDS for t in tokens) or "x" in norm:
        result.is_capture = True

    # Piece (first piece word wins; ignore promotion targets after "promote").
    for tok in tokens:
        if tok in _PIECE_WORDS:
            result.piece = _PIECE_WORDS[tok]
            break

    # Collect square tokens (e.g. "e5") and NATO/number-word pairs.
    squares: list[str] = re.findall(r"\b([a-h][1-8])\b", norm)

    # NATO + number-word form: "echo five" -> "e5".
    for i in range(len(tokens) - 1):
        f = _NATO_FILES.get(tokens[i])
        r = _NUMBER_WORDS.get(tokens[i + 1])
        if f and r:
            squares.append(f + r)

    # Lone file + number-word: "e four".
    for i in range(len(tokens) - 1):
        if re.fullmatch(r"[a-h]", tokens[i]) and tokens[i + 1] in _NUMBER_WORDS:
            squares.append(tokens[i] + _NUMBER_WORDS[tokens[i + 1]])

    if squares:
        # Last square mentioned is the destination; an earlier one disambiguates.
        result.dest = squares[-1]
        if len(squares) >= 2:
            result.origin_file = squares[0][0]
            result.origin_rank = squares[0][1]

    return result


def match_move(board: chess.Board, text: str) -> MatchResult:
    """Match free text against the board's legal moves.

    Fast path: if the text is already valid SAN or UCI, accept it directly.
    Otherwise, score every legal move against the parsed intent.
    """
    text = text.strip()
    if not text:
        return MatchResult(error="empty input")

    # Fast path 1: exact SAN (e.g. "Nf3", "exd5", "O-O").
    try:
        move = board.parse_san(text)
        return MatchResult(move=move)
    except (ValueError, chess.IllegalMoveError, chess.AmbiguousMoveError):
        pass

    # Fast path 2: raw UCI (e.g. "g1f3").
    try:
        move = chess.Move.from_uci(text.lower())
        if move in board.legal_moves:
            return MatchResult(move=move)
    except ValueError:
        pass

    # Slow path: natural-language scoring against legal moves.
    intent = parse_utterance(text)

    if intent.castle_kingside or intent.castle_queenside:
        return _match_castle(board, intent)

    candidates: list[chess.Move] = []
    for move in board.legal_moves:
        if _move_matches_intent(board, move, intent):
            candidates.append(move)

    if len(candidates) == 1:
        return MatchResult(move=candidates[0])
    if not candidates:
        return MatchResult(error=f"no legal move matches '{text}'")
    return MatchResult(candidates=candidates)


def _match_castle(board: chess.Board, intent: ParsedUtterance) -> MatchResult:
    for move in board.legal_moves:
        if intent.castle_kingside and board.is_kingside_castling(move):
            return MatchResult(move=move)
        if intent.castle_queenside and board.is_queenside_castling(move):
            return MatchResult(move=move)
    side = "kingside" if intent.castle_kingside else "queenside"
    return MatchResult(error=f"cannot castle {side} right now")


def _move_matches_intent(
    board: chess.Board, move: chess.Move, intent: ParsedUtterance
) -> bool:
    piece = board.piece_at(move.from_square)
    if piece is None:  # shouldn't happen for legal moves
        return False

    # Destination square must match if one was given.
    if intent.dest is not None:
        if chess.square_name(move.to_square) != intent.dest:
            return False

    # Piece type must match if one was named.
    if intent.piece is not None and piece.piece_type != intent.piece:
        return False

    # Origin disambiguators.
    from_name = chess.square_name(move.from_square)
    if intent.origin_file is not None and from_name[0] != intent.origin_file:
        return False
    if intent.origin_rank is not None and from_name[1] != intent.origin_rank:
        return False

    # Capture intent, when explicitly stated, must line up.
    if intent.is_capture and not board.is_capture(move):
        return False

    # Promotion target, when stated.
    if intent.promotion is not None and move.promotion != intent.promotion:
        return False

    return True
