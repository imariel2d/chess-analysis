"""Offline voice chess analysis assistant — main loop.

Steps 1-2 are live: type a move (natural language OR algebraic), it applies to
the board, asks Stockfish for the best reply, and speaks it with an evaluation.
Voice input (step 3, Vosk) is stubbed in speech/recognizer.py.

Usage:
    python main.py                 # type moves, spoken replies
    python main.py --voice         # speak moves (Vosk mic) + spoken replies
    python main.py --no-voice      # text-only (no TTS), useful for quick tests
    python main.py --think 1.0     # give Stockfish 1.0s per move

Commands you can type at the prompt:
    undo / back        take back the last move
    position          show the board + FEN
    fen               print the FEN string
    help              list commands
    quit / exit       leave
"""

from __future__ import annotations

import argparse

from chess_engine.board import GameState
from chess_engine.matcher import match_move
from chess_engine.stockfish import Engine
from speech.recognizer import Recognizer
from speech.speaker import Speaker

import chess


def _sample_legal(game: GameState, n: int = 6) -> str:
    """A short comma-separated sample of legal moves in SAN, for hints."""
    moves = [game.board.san(m) for m in game.legal_moves()[:n]]
    return ", ".join(moves) if moves else "(none)"


def _print_board(game: GameState) -> None:
    print()
    print(game.ascii())
    print(f"\n{game.turn_name} to move.  FEN: {game.fen()}")


def _analyse_and_speak(game: GameState, engine: Engine, speaker: Speaker,
                       think_time: float) -> None:
    """Ask Stockfish for the best move in the current position and speak it."""
    if game.is_game_over:
        speaker.say(game.outcome_text() or "Game over.")
        return
    analysis = engine.analyse(game.board, think_time=think_time)
    speaker.say(
        f"Best move for {game.turn_name}: {analysis.best_move_san}. "
        f"Evaluation: {analysis.spoken_eval()}."
    )


def _get_move_input(game: GameState, recognizer: Recognizer | None) -> str:
    """Get one move/command, from the mic if available else the keyboard."""
    prompt = f"\n[{game.turn_name}] your move"
    if recognizer is not None and recognizer.available:
        input(f"{prompt} — press Enter, then speak (or type here) > ") or None
        print("🎙️  listening...")
        heard = recognizer.listen()
        if heard:
            print(f"🗣️  heard: \"{heard}\"")
            return heard
        print("(didn't catch that — type it instead)")
        return input(f"{prompt} > ").strip()
    return input(f"{prompt} > ").strip()


def run(think_time: float, use_voice: bool, use_mic: bool) -> None:
    game = GameState()
    speaker = Speaker(enabled=use_voice)
    recognizer = Recognizer() if use_mic else None
    if use_mic and not (recognizer and recognizer.available):
        print("⚠️  Voice input unavailable; falling back to typed moves.")
        recognizer = None

    print("=" * 60)
    print("  Offline Chess Analysis Assistant")
    print("  Narrate both sides' moves; I'll suggest the best reply.")
    if recognizer is not None:
        print("  🎤 Voice input ON — press Enter then speak your move.")
    print("  Type 'help' for commands.")
    print("=" * 60)

    with Engine() as engine:
        _print_board(game)
        # Opening suggestion for White.
        _analyse_and_speak(game, engine, speaker, think_time)

        while True:
            try:
                raw = _get_move_input(game, recognizer).strip()
            except (EOFError, KeyboardInterrupt):
                print("\nBye.")
                return

            if not raw:
                continue

            cmd = raw.lower()
            if cmd in ("quit", "exit"):
                print("Bye.")
                return
            if cmd == "help":
                print(__doc__)
                continue
            if cmd in ("position", "board"):
                _print_board(game)
                continue
            if cmd == "fen":
                print(game.fen())
                continue
            if cmd in ("undo", "back"):
                undone = game.undo()
                if undone is None:
                    print("Nothing to undo.")
                else:
                    print(f"Took back {undone.uci()}.")
                    _print_board(game)
                continue

            # Treat everything else as a move (natural language or SAN).
            result = match_move(game.board, raw)

            if result.error:
                print(f"❌ {result.error}.")
                print(f"   It's {game.turn_name}'s turn. "
                      f"Some legal moves: {_sample_legal(game)}.")
                print("   (Say 'position' to see the board, or 'undo'.)")
                continue
            if result.ambiguous:
                options = ", ".join(game.board.san(m) for m in result.candidates)
                print(f"🤔 Ambiguous — did you mean: {options}? Be more specific.")
                continue

            san = game.board.san(result.move)
            game.push(result.move)
            print(f"✅ Played {san}.")

            if game.is_game_over:
                _print_board(game)
                speaker.say(game.outcome_text() or "Game over.")
                return

            _analyse_and_speak(game, engine, speaker, think_time)


def main() -> None:
    parser = argparse.ArgumentParser(description="Offline chess analysis assistant")
    parser.add_argument("--think", type=float, default=0.5,
                        help="Seconds Stockfish thinks per move (default 0.5)")
    parser.add_argument("--no-voice", action="store_true",
                        help="Disable text-to-speech (text only)")
    parser.add_argument("--voice", action="store_true",
                        help="Enable microphone input (Vosk speech-to-text)")
    args = parser.parse_args()

    try:
        run(
            think_time=args.think,
            use_voice=not args.no_voice,
            use_mic=args.voice,
        )
    except FileNotFoundError as exc:
        print(f"\n⚠️  {exc}")


if __name__ == "__main__":
    main()
