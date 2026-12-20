"""Wake-word gate & active conversation window for Tier 1 Voice Activation.

Allows hands-free activation with "Hey Amelie" / "Amelie" (plus common STT
phonetic variants like "Emily" / "Ameli"), then keeps an active conversation
window open for `active_window_s` seconds so follow-up turns don't require
repeating the wake word.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple

DEFAULT_WAKE_WORDS = (
    "hey amelie",
    "hi amelie",
    "okay amelie",
    "ok amelie",
    "amelie",
    "ameli",
    "emily",
    "hey emily",
)


@dataclass
class GateResult:
    accepted: bool
    text: str
    reason: str
    wake_matched: bool = False
    window_remaining_s: float = 0.0


class WakeGate:
    def __init__(
        self,
        wake_words: Iterable[str] = DEFAULT_WAKE_WORDS,
        active_window_s: float = 25.0,
        always_listen: bool = False,
    ) -> None:
        # Sort longest first so "hey amelie" strips before "amelie"
        cleaned = sorted(
            {w.strip().lower() for w in wake_words if w and w.strip()},
            key=len,
            reverse=True,
        )
        self.wake_words: List[str] = cleaned or list(DEFAULT_WAKE_WORDS)
        self.active_window_s = max(0.0, float(active_window_s))
        self.always_listen = bool(always_listen)
        self._active_until = 0.0
        self._patterns: List[Tuple[str, re.Pattern[str]]] = [
            (w, re.compile(rf"(?:^|\b){re.escape(w)}(?:\b|[,.:!?])", re.IGNORECASE))
            for w in self.wake_words
        ]

    def reset_window(self) -> None:
        self._active_until = 0.0

    def touch_window(self, now: Optional[float] = None) -> None:
        ts = time.monotonic() if now is None else now
        self._active_until = ts + self.active_window_s

    def window_remaining(self, now: Optional[float] = None) -> float:
        ts = time.monotonic() if now is None else now
        return max(0.0, round(self._active_until - ts, 2))

    def evaluate(self, raw_text: str, now: Optional[float] = None) -> GateResult:
        ts = time.monotonic() if now is None else now
        text = re.sub(r"\s+", " ", str(raw_text or "")).strip()
        if not text:
            return GateResult(False, "", "empty", False, self.window_remaining(ts))

        if self.always_listen:
            self.touch_window(ts)
            return GateResult(True, text, "always_listen", False, self.window_remaining(ts))

        # Check for wake word anywhere in utterance
        for word, pat in self._patterns:
            m = pat.search(text)
            if m:
                self.touch_window(ts)
                # Strip leading wake phrase if followed by a real sentence
                prefix = text[: m.start()].strip()
                suffix = text[m.end() :].lstrip(" ,.:;!?-").strip()
                if not prefix and suffix:
                    out_text = suffix
                else:
                    out_text = text
                return GateResult(True, out_text, f"wake:{word}", True, self.window_remaining(ts))

        # Otherwise check active conversation window
        rem = self.window_remaining(ts)
        if rem > 0.0:
            self.touch_window(ts)
            return GateResult(True, text, "active_window", False, self.window_remaining(ts))

        return GateResult(False, "", "no_wake_word", False, 0.0)
