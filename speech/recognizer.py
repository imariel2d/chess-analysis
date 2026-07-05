"""Offline speech-to-text via Vosk.

Recognizes one spoken chess utterance at a time. Recognition is constrained to
CHESS_GRAMMAR — a small chess-only vocabulary — which is the main trick for
getting reliable offline accuracy: Vosk can't mishear "bishop" as "fish shop"
because "fish" isn't in the grammar.

Interaction model: "press-Enter-then-speak". The caller triggers listen(), the
user speaks a move, and recording stops automatically on a pause (Vosk's
end-of-utterance detection) or after MAX_SECONDS. This avoids needing raw
held-key capture in the terminal.
"""

from __future__ import annotations

import json
import os
import queue

# Constrained vocabulary. Restricting recognition to these words dramatically
# improves accuracy vs. open dictation. "[unk]" lets Vosk emit an unknown token
# rather than force-fitting audio to a real word.
CHESS_GRAMMAR = json.dumps([
    # pieces (incl. common mishearing "night")
    "pawn", "knight", "night", "bishop", "rook", "queen", "king",
    # files
    "a", "b", "c", "d", "e", "f", "g", "h",
    # NATO files (optional fallback for shaky letters)
    "alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel",
    # ranks
    "one", "two", "three", "four", "five", "six", "seven", "eight",
    # actions
    "takes", "captures", "to", "check", "castle", "kingside", "queenside",
    "short", "long", "promote", "en", "passant",
    # commands
    "undo", "back", "repeat", "position", "resign", "quit",
    "[unk]",
])

SAMPLE_RATE = 16000
BLOCK_SIZE = 8000
MAX_SECONDS = 8.0  # hard cap per utterance


class Recognizer:
    """Vosk-backed speech recognizer for single chess utterances."""

    def __init__(
        self,
        model_path: str = "models/vosk-model-small-en-us-0.15",
    ) -> None:
        self.model_path = model_path
        self.available = False
        self._model = None
        self._sd = None

        if not os.path.isdir(model_path):
            print(
                f"[recognizer] Vosk model not found at '{model_path}'. "
                "Download it (see README) to enable voice input."
            )
            return

        try:
            import sounddevice as sd
            from vosk import Model, SetLogLevel

            SetLogLevel(-1)  # silence Vosk's verbose logging
            self._model = Model(model_path)
            self._sd = sd
            self.available = True
        except Exception as exc:  # noqa: BLE001 - degrade gracefully
            print(f"[recognizer] Voice input unavailable ({exc}).")
            self.available = False

    def listen(self) -> str:
        """Record one spoken utterance and return the recognized text.

        Blocks until the user pauses (end of utterance) or MAX_SECONDS elapse.
        Returns '' if nothing intelligible was captured.
        """
        if not self.available:
            raise RuntimeError("Recognizer not available — check the Vosk model.")

        from vosk import KaldiRecognizer

        rec = KaldiRecognizer(self._model, SAMPLE_RATE, CHESS_GRAMMAR)
        rec.SetWords(False)

        audio_q: queue.Queue[bytes] = queue.Queue()

        def callback(indata, frames, time_info, status):  # noqa: ANN001
            audio_q.put(bytes(indata))

        max_blocks = int(MAX_SECONDS * SAMPLE_RATE / BLOCK_SIZE)
        got_speech = False

        with self._sd.RawInputStream(
            samplerate=SAMPLE_RATE,
            blocksize=BLOCK_SIZE,
            dtype="int16",
            channels=1,
            callback=callback,
        ):
            for _ in range(max_blocks):
                data = audio_q.get()
                if rec.AcceptWaveform(data):
                    # End of utterance detected (a pause).
                    text = json.loads(rec.Result()).get("text", "").strip()
                    if text:
                        return _clean(text)
                    # Empty final result before any speech — keep listening.
                else:
                    partial = json.loads(rec.PartialResult()).get("partial", "")
                    if partial:
                        got_speech = True

        # Hit the time cap — return whatever we have.
        final = json.loads(rec.FinalResult()).get("text", "").strip()
        return _clean(final) if (final or got_speech) else ""


def _clean(text: str) -> str:
    """Strip Vosk's unknown-token markers from recognized text."""
    return " ".join(t for t in text.split() if t != "[unk]").strip()
