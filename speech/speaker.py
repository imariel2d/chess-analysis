"""Offline text-to-speech via pyttsx3 (macOS NSSpeechSynthesizer).

Wrapped so the rest of the app can just call `speaker.say("...")`. If pyttsx3
isn't installed, degrades gracefully to printing (so the core loop still runs).
"""

from __future__ import annotations


class Speaker:
    def __init__(self, rate: int = 175, enabled: bool = True) -> None:
        self.enabled = enabled
        self._engine = None
        if not enabled:
            return
        try:
            import pyttsx3

            self._engine = pyttsx3.init()
            self._engine.setProperty("rate", rate)
        except Exception as exc:  # noqa: BLE001 - degrade gracefully
            print(f"[speaker] TTS unavailable ({exc}); falling back to text only.")
            self._engine = None

    def say(self, text: str) -> None:
        """Speak text aloud (and always echo it to the console)."""
        print(f"🔊 {text}")
        if self._engine is not None:
            self._engine.say(text)
            self._engine.runAndWait()

    def stop(self) -> None:
        """Interrupt any in-progress speech immediately."""
        if self._engine is not None:
            try:
                self._engine.stop()
            except Exception:  # noqa: BLE001 - stop() can race; ignore
                pass
