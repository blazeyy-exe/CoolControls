"""Microphone listener and conservative presenter voice command parsing.

Speech is transcribed with SpeechRecognition's Google recognizer. Only the
explicit phrases below produce commands; this module never interprets arbitrary
speech as a desktop action.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable

log = logging.getLogger(__name__)


class PresenterVoiceCommands:
    """Parse the presenter's explicit allowlisted voice phrases."""

    _ARM = frozenset(("presenter mode", "start presenter mode",
                      "enable presenter mode", "presenter mode on"))
    _DISARM = frozenset(("stop presenter mode", "disable presenter mode",
                         "presenter mode off"))
    _PHRASES = {
        "next": "pagedown",
        "next slide": "pagedown",
        "go to next slide": "pagedown",
        "go to the next slide": "pagedown",
        "move to the next slide": "pagedown",
        "advance": "pagedown",
        "advance slide": "pagedown",
        "advance one slide": "pagedown",
        "go forward one slide": "pagedown",
        "forward one slide": "pagedown",
        "show the next slide": "pagedown",
        "previous": "pageup",
        "previous slide": "pageup",
        "go to previous slide": "pageup",
        "go to the previous slide": "pageup",
        "move to the previous slide": "pageup",
        "go back one slide": "pageup",
        "back one slide": "pageup",
        "one slide back": "pageup",
        "go to prior slide": "pageup",
        "show the previous slide": "pageup",
        "start presentation": "f5",
        "begin presentation": "f5",
        "start slideshow": "f5",
        "start the presentation": "f5",
        "begin the presentation": "f5",
        "begin slideshow": "f5",
        "begin the slideshow": "f5",
        "exit presentation": "esc",
        "end presentation": "esc",
        "stop presentation": "esc",
        "exit the presentation": "esc",
        "end the presentation": "esc",
        "stop the presentation": "esc",
        "exit slideshow": "esc",
        "end slideshow": "esc",
        "stop slideshow": "esc",
        "finish presentation": "esc",
    }

    def __init__(self):
        self.armed = False
        self._last_action_at = -1e9

    @staticmethod
    def normalize(text: str) -> str:
        return " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower()).split())

    def handle(self, text: str) -> tuple[str, str | None]:
        """Return (feedback, key) for a transcript. Unknown phrases do nothing."""
        phrase = self.normalize(text)
        if phrase in self._ARM:
            self.armed = True
            return "Presenter voice controls armed.", None
        if phrase in self._DISARM:
            self.armed = False
            return "Presenter voice controls disarmed.", None
        if not self.armed:
            return "", None
        key = self._PHRASES.get(phrase)
        if key is None:
            return "", None
        now = time.monotonic()
        if now - self._last_action_at < 0.8:
            return "", None
        self._last_action_at = now
        return {
            "pagedown": "Moving to the next slide.",
            "pageup": "Moving to the previous slide.",
            "f5": "Starting the presentation.",
            "esc": "Exiting the presentation.",
        }[key], key


class MicrophoneListener:
    """Listen in a background thread; callbacks never block camera or UI work."""

    def __init__(self, callback: Callable[[str, float], None], language: str = "en-US"):
        self.callback = callback
        self.language = language
        self._recognizer = None
        self._stop_listening = None
        self._callback_lock = threading.Lock()

    def start(self) -> None:
        try:
            import speech_recognition as sr
        except ImportError as exc:
            raise RuntimeError(
                "Voice dependencies are missing; install AirSpace with the [voice] extra.") from exc

        recognizer = sr.Recognizer()
        recognizer.pause_threshold = 0.8
        microphone = sr.Microphone()

        def recognized(_recognizer, audio):
            captured_at = time.perf_counter()
            try:
                transcript = _recognizer.recognize_google(audio, language=self.language)
            except sr.UnknownValueError:
                return
            except sr.RequestError:
                log.warning("voice transcription is unavailable; check the network connection")
                return
            except Exception:
                log.exception("microphone recognition failed")
                return

            # Background callbacks can overlap; keep delivery small and ordered.
            with self._callback_lock:
                self.callback(transcript, captured_at)

        self._recognizer = recognizer
        self._stop_listening = recognizer.listen_in_background(
            microphone, recognized, phrase_time_limit=5)

    def stop(self) -> None:
        stop = self._stop_listening
        self._stop_listening = None
        if stop is not None:
            stop(wait_for_stop=False)
