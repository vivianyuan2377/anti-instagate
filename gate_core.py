"""Core state machine, 100-word statement management, quiz integration, and host matching."""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from quiz_client import (
    DEFAULT_SHEET_NAME,
    DEFAULT_SPREADSHEET_ID,
    MIN_ANSWER_CHARS,
    MIN_ANSWER_WORDS,
    GoogleSheetQuizClient,
    QuizQuestion,
    validate_quiz_answer,
)

DEFAULT_STATEMENT = (
    "I am choosing to open Instagram right now with full awareness of my time and attention. "
    "Social feeds are designed to pull me into endless scrolling, so I am pausing first to "
    "decide why I am here and when I will leave. For the next three minutes, I will look at "
    "only what I came for, stay present, and notice the urge to keep refreshing. My focus "
    "belongs to the work, people, and goals that matter most in my real life. When this short "
    "timer ends, I will close the tab calmly and return to what I was doing before."
)

MIN_WORD_COUNT = 100
MAX_WORD_COUNT = 500
MIN_NON_SPACE_CHARS = 350
MIN_UNIQUE_WORDS = 25
DEFAULT_UNLOCK_DURATION_SECONDS = 180
CHALLENGE_TTL_SECONDS = 1800
MAX_ACTIVE_CHALLENGES = 64

_TYPOGRAPHIC_REPLACEMENTS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u00a0": " ",
        "\u200b": "",
    }
)


def normalize_statement(text: str) -> str:
    """Normalize typography and whitespace so every character is easy to type manually."""
    if not isinstance(text, str):
        raise ValueError("Statement must be a string.")
    cleaned = text.translate(_TYPOGRAPHIC_REPLACEMENTS)
    cleaned = cleaned.replace("\u2026", "...")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def count_words(text: str) -> int:
    """Count whitespace-separated words."""
    stripped = text.strip()
    if not stripped:
        return 0
    return len(stripped.split())


def validate_statement(raw_text: str) -> str:
    """Normalize and validate a custom statement (must be >= 100 real words, ASCII-typable)."""
    normalized = normalize_statement(raw_text)
    words = normalized.split()
    word_count = len(words)

    if word_count < MIN_WORD_COUNT:
        missing = MIN_WORD_COUNT - word_count
        noun = "word" if missing == 1 else "words"
        raise ValueError(
            f"Statement must be at least {MIN_WORD_COUNT} words "
            f"(currently {word_count}; add {missing} more {noun})."
        )
    if word_count > MAX_WORD_COUNT:
        raise ValueError(
            f"Statement is too long ({word_count} words; maximum is {MAX_WORD_COUNT})."
        )

    non_space_chars = len(re.sub(r"\s+", "", normalized))
    if non_space_chars < MIN_NON_SPACE_CHARS:
        raise ValueError(
            "Statement contains too many tiny filler tokens. Please write real sentences."
        )

    unique_words = {
        re.sub(r"^[^a-z0-9]+|[^a-z0-9]+$", "", w.lower())
        for w in words
    }
    unique_words.discard("")
    if len(unique_words) < MIN_UNIQUE_WORDS:
        raise ValueError(
            f"Statement needs more variety (at least {MIN_UNIQUE_WORDS} unique words)."
        )

    non_ascii = sorted({ch for ch in normalized if ord(ch) < 32 or ord(ch) > 126})
    if non_ascii:
        sample = ", ".join(repr(c) for c in non_ascii[:5])
        raise ValueError(
            f"Statement contains non-ASCII characters ({sample}). Please use standard keyboard characters."
        )

    return normalized


def compute_min_typing_seconds(statement: str) -> float:
    """Minimum physically plausible manual typing time for a statement."""
    words = count_words(statement)
    return round(max(12.0, words * 0.15), 2)


def clean_host(host: str) -> str:
    """Normalize a hostname (strip brackets, port, trailing dot, lowercase)."""
    h = (host or "").strip().lower()
    if not h:
        return ""
    if h.startswith("["):
        end = h.find("]")
        if end != -1:
            h = h[1:end]
    elif ":" in h:
        h = h.split(":", 1)[0]
    return h.rstrip(".")


def is_instagram_navigable_host(host: str) -> bool:
    """Hosts users directly navigate to for Instagram."""
    h = clean_host(host)
    return (
        h == "instagram.com"
        or h.endswith(".instagram.com")
        or h == "ig.me"
        or h.endswith(".ig.me")
    )


def is_instagram_primary_web_host(host: str) -> bool:
    """Primary web entrypoints (used for debounced browser popup in --no-ca fallback mode)."""
    h = clean_host(host)
    return h in {"instagram.com", "www.instagram.com", "m.instagram.com", "ig.me", "www.ig.me"}


def is_instagram_subresource_host(host: str) -> bool:
    """Instagram CDN/media subresource hosts blocked while locked & cut off when timer expires."""
    h = clean_host(host)
    if h == "cdninstagram.com" or h.endswith(".cdninstagram.com"):
        return True
    if h.startswith("instagram.") and h.endswith(".fbcdn.net"):
        return True
    return False


def is_gated_host(host: str) -> bool:
    """Any host controlled by Instagram Gate."""
    return is_instagram_navigable_host(host) or is_instagram_subresource_host(host)


def sanitize_next_url(raw_url: str | None) -> str:
    """Allow redirecting after unlock ONLY to safe HTTPS Instagram URLs."""
    default_url = "https://www.instagram.com/"
    if not raw_url:
        return default_url
    try:
        parsed = urlparse(raw_url.strip())
    except ValueError:
        return default_url
    if parsed.scheme not in ("http", "https"):
        return default_url
    host = clean_host(parsed.hostname or "")
    if not is_instagram_navigable_host(host):
        return default_url
    path = parsed.path or "/"
    query = f"?{parsed.query}" if parsed.query else ""
    return f"https://{host}{path}{query}"


@dataclass
class Challenge:
    challenge_id: str
    statement: str
    issued_at_mono: float
    min_typing_seconds: float
    question: QuizQuestion | None = None
    quiz_required: bool = False
    quiz_load_error: str = ""


class GateState:
    """State machine for lock/unlock timing, 100-word challenges, Quiz Queue, and custom statement."""

    def __init__(
        self,
        config_dir: Path | None = None,
        unlock_duration_seconds: float | None = None,
        min_typing_seconds_override: float | None = None,
        quiz_enabled: bool | None = None,
        quiz_client: GoogleSheetQuizClient | None = None,
    ) -> None:
        if config_dir is None:
            env_dir = os.environ.get("IG_GATE_CONFIG_DIR")
            config_dir = (
                Path(env_dir).expanduser()
                if env_dir
                else Path.home() / ".config" / "instagram-gate"
            )
        self.config_dir = config_dir
        self.config_file = self.config_dir / "config.json"

        if unlock_duration_seconds is None:
            env_dur = os.environ.get("IG_GATE_UNLOCK_SECONDS")
            unlock_duration_seconds = (
                float(env_dur) if env_dur else float(DEFAULT_UNLOCK_DURATION_SECONDS)
            )
        self.unlock_duration_seconds = max(1.0, float(unlock_duration_seconds))
        self.min_typing_seconds_override = min_typing_seconds_override

        if quiz_enabled is None:
            env_quiz = os.environ.get("IG_GATE_QUIZ_ENABLED", "1").strip().lower()
            quiz_enabled = env_quiz not in {"0", "false", "no", "off"}
        self._quiz_enabled_override = quiz_enabled

        self._statement: str = DEFAULT_STATEMENT
        self._quiz_config: dict[str, Any] = {
            "enabled": quiz_enabled,
            "spreadsheet_id": DEFAULT_SPREADSHEET_ID,
            "sheet_name": DEFAULT_SHEET_NAME,
            "webhook_url": "",
            "webhook_secret": "",
        }
        self._custom_quiz_client = quiz_client is not None
        self.quiz_client: GoogleSheetQuizClient = quiz_client or GoogleSheetQuizClient()

        self._unlocked_until_mono: float = 0.0
        self._unlocked_until_wall: float = 0.0
        self._challenges: dict[str, Challenge] = {}
        self._sessions_today: int = 0
        self._sessions_day: str = time.strftime("%Y-%m-%d")
        self._warned_30s: bool = False
        self._last_config_mtime: float = -1.0
        self._last_sheet_write: dict[str, Any] | None = None

        self._load_config()

    @property
    def statement(self) -> str:
        return self._statement

    @property
    def quiz_enabled(self) -> bool:
        # Active when enabled AND the user has configured either a spreadsheet ID or Apps Script webhook.
        return bool(self._quiz_config.get("enabled", True) and self.quiz_client.sheet_configured)

    @property
    def warned_30s(self) -> bool:
        return self._warned_30s

    @warned_30s.setter
    def warned_30s(self, value: bool) -> None:
        self._warned_30s = value

    def _sync_quiz_client(self) -> None:
        if self._custom_quiz_client:
            return
        self.quiz_client.spreadsheet_id = (
            str(self._quiz_config.get("spreadsheet_id") or DEFAULT_SPREADSHEET_ID).strip()
        )
        self.quiz_client.sheet_name = (
            str(self._quiz_config.get("sheet_name") or DEFAULT_SHEET_NAME).strip()
        )
        self.quiz_client.webhook_url = str(self._quiz_config.get("webhook_url") or "").strip()
        self.quiz_client.webhook_secret = str(self._quiz_config.get("webhook_secret") or "").strip()

    def _load_config(self) -> None:
        if not self.config_file.exists():
            self._sync_quiz_client()
            return
        try:
            st = self.config_file.stat()
            self._last_config_mtime = st.st_mtime
            data = json.loads(self.config_file.read_text(encoding="utf-8"))

            saved_statement = data.get("statement")
            if isinstance(saved_statement, str) and saved_statement.strip():
                self._statement = validate_statement(saved_statement)

            saved_quiz = data.get("quiz")
            if isinstance(saved_quiz, dict):
                self._quiz_config["enabled"] = bool(
                    saved_quiz.get("enabled", self._quiz_enabled_override)
                )
                if saved_quiz.get("spreadsheet_id"):
                    self._quiz_config["spreadsheet_id"] = str(saved_quiz["spreadsheet_id"]).strip()
                if saved_quiz.get("sheet_name"):
                    self._quiz_config["sheet_name"] = str(saved_quiz["sheet_name"]).strip()
                self._quiz_config["webhook_url"] = str(saved_quiz.get("webhook_url") or "").strip()
                self._quiz_config["webhook_secret"] = str(
                    saved_quiz.get("webhook_secret") or ""
                ).strip()
        except Exception:
            pass
        self._sync_quiz_client()

    def reload_config_if_changed(self) -> None:
        """Hot-reload config.json if updated externally (e.g. via `./ig-gate setup-quiz`)."""
        if not self.config_file.exists():
            return
        try:
            mtime = self.config_file.stat().st_mtime
        except OSError:
            return
        if mtime != self._last_config_mtime:
            self._load_config()

    def _save_config(self) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "statement": self._statement,
            "quiz": dict(self._quiz_config),
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        tmp_path = self.config_file.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        tmp_path.replace(self.config_file)
        try:
            self._last_config_mtime = self.config_file.stat().st_mtime
        except OSError:
            pass

    def _roll_daily_counter(self) -> None:
        today = time.strftime("%Y-%m-%d")
        if today != self._sessions_day:
            self._sessions_day = today
            self._sessions_today = 0

    def remaining_seconds(self) -> float:
        """Remaining unlock time in seconds, bounded by BOTH monotonic and wall clocks."""
        if self._unlocked_until_mono <= 0.0 or self._unlocked_until_wall <= 0.0:
            return 0.0
        rem_mono = self._unlocked_until_mono - time.monotonic()
        rem_wall = self._unlocked_until_wall - time.time()
        rem = min(rem_mono, rem_wall)
        if rem <= 0.0:
            self._unlocked_until_mono = 0.0
            self._unlocked_until_wall = 0.0
            self._warned_30s = False
            return 0.0
        return rem

    def is_unlocked(self) -> bool:
        return self.remaining_seconds() > 0.0

    def lock_now(self) -> bool:
        """Immediately lock Instagram. Returns True if it was previously unlocked."""
        was_unlocked = self._unlocked_until_mono > 0.0 or self._unlocked_until_wall > 0.0
        self._unlocked_until_mono = 0.0
        self._unlocked_until_wall = 0.0
        self._warned_30s = False
        return was_unlocked

    def _prune_challenges(self) -> None:
        now = time.monotonic()
        expired = [
            cid
            for cid, ch in self._challenges.items()
            if now - ch.issued_at_mono > CHALLENGE_TTL_SECONDS
        ]
        for cid in expired:
            self._challenges.pop(cid, None)
        while len(self._challenges) >= MAX_ACTIVE_CHALLENGES:
            oldest = min(self._challenges.values(), key=lambda c: c.issued_at_mono)
            self._challenges.pop(oldest.challenge_id, None)

    def _min_typing_seconds_for(self, statement: str) -> float:
        if self.min_typing_seconds_override is not None:
            return max(0.0, float(self.min_typing_seconds_override))
        return compute_min_typing_seconds(statement)

    def issue_challenge(
        self,
        question: QuizQuestion | None = None,
        quiz_unanswered_count: int = 0,
        quiz_load_error: str = "",
    ) -> dict[str, Any]:
        """Issue a single-use challenge combining the 100-word statement + optional Quiz Queue question."""
        self._prune_challenges()
        cid = secrets.token_urlsafe(24)
        min_sec = self._min_typing_seconds_for(self._statement)
        quiz_required = bool(self.quiz_enabled and (question is not None or bool(quiz_load_error)))

        challenge = Challenge(
            challenge_id=cid,
            statement=self._statement,
            issued_at_mono=time.monotonic(),
            min_typing_seconds=min_sec,
            question=question,
            quiz_required=quiz_required,
            quiz_load_error=quiz_load_error,
        )
        self._challenges[cid] = challenge

        return {
            "challenge_id": cid,
            "statement": challenge.statement,
            "word_count": count_words(challenge.statement),
            "char_count": len(challenge.statement),
            "min_typing_seconds": min_sec,
            "issued_at_ms": int(time.time() * 1000),
            "quiz_enabled": self.quiz_enabled,
            "quiz_required": quiz_required,
            "quiz_question": question.to_public_dict() if question is not None else None,
            "quiz_unanswered_count": quiz_unanswered_count,
            "quiz_queue_empty": bool(self.quiz_enabled and question is None and not quiz_load_error),
            "quiz_load_error": quiz_load_error,
            "quiz_write_configured": self.quiz_client.write_configured,
            "quiz_sheet_url": self.quiz_client.sheet_url,
            "quiz_min_answer_words": MIN_ANSWER_WORDS,
            "quiz_min_answer_chars": MIN_ANSWER_CHARS,
        }

    def replace_challenge_question(
        self,
        challenge_id: str,
        next_question: QuizQuestion | None,
    ) -> Challenge | None:
        """Swap in a fresh question on an existing challenge (e.g. if prior row was already answered)."""
        ch = self._challenges.get(challenge_id)
        if ch is None:
            return None
        ch.question = next_question
        ch.quiz_load_error = ""
        ch.quiz_required = bool(self.quiz_enabled and next_question is not None)
        return ch

    def validate_unlock_attempt(
        self,
        challenge_id: str,
        typed_text: str,
        keystroke_count: int,
        max_chunk_size: int = 1,
        quiz_answer: str = "",
        answer_keystroke_count: int = 0,
        answer_max_chunk_size: int = 1,
    ) -> tuple[Challenge, str]:
        """Validate 100-word statement + Quiz Queue answer without yet consuming the challenge."""
        self._prune_challenges()
        if not isinstance(challenge_id, str) or challenge_id not in self._challenges:
            raise ValueError("Challenge expired or invalid. Please reload the page and try again.")

        challenge = self._challenges[challenge_id]
        expected = challenge.statement

        if not isinstance(typed_text, str):
            raise ValueError("Typed text must be a string.")

        submitted = typed_text.replace("\r\n", "\n")
        if submitted != expected:
            mismatch_idx = next(
                (i for i, (a, b) in enumerate(zip(submitted, expected)) if a != b),
                min(len(submitted), len(expected)),
            )
            raise ValueError(
                f"100-word statement does not match exactly (first difference at character {mismatch_idx + 1})."
            )

        elapsed = time.monotonic() - challenge.issued_at_mono
        if elapsed < challenge.min_typing_seconds:
            remaining_wait = challenge.min_typing_seconds - elapsed
            raise ValueError(
                f"Completed too quickly ({elapsed:.1f}s). Please type manually without pasting "
                f"(at least {challenge.min_typing_seconds:.0f}s required; {remaining_wait:.1f}s short)."
            )

        if not isinstance(max_chunk_size, int) or max_chunk_size > 2:
            raise ValueError("Bulk insertion or paste detected in statement. Please type manually.")

        min_keystrokes = int(len(expected) * 0.85)
        if not isinstance(keystroke_count, int) or keystroke_count < min_keystrokes:
            raise ValueError(
                "Insufficient manual keystrokes detected. Please type the full statement manually."
            )

        cleaned_answer = ""
        if challenge.quiz_required:
            if challenge.quiz_load_error or challenge.question is None:
                raise ValueError(
                    "Could not load a Quiz Queue question from Google Sheets yet. "
                    "Click Retry to load your question first."
                )
            cleaned_answer = validate_quiz_answer(
                raw_answer=quiz_answer,
                keystroke_count=answer_keystroke_count,
                max_chunk_size=answer_max_chunk_size,
            )

        return challenge, cleaned_answer

    def complete_unlock(
        self, challenge_id: str, sheet_write: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Consume a validated challenge and unlock Instagram for 3 minutes."""
        self._challenges.pop(challenge_id, None)

        now_mono = time.monotonic()
        now_wall = time.time()
        self._unlocked_until_mono = now_mono + self.unlock_duration_seconds
        self._unlocked_until_wall = now_wall + self.unlock_duration_seconds
        self._warned_30s = False
        if sheet_write:
            self._last_sheet_write = dict(sheet_write)

        self._roll_daily_counter()
        self._sessions_today += 1

        return {
            "ok": True,
            "locked": False,
            "remaining_seconds": round(self.remaining_seconds(), 2),
            "unlock_duration_seconds": self.unlock_duration_seconds,
            "unlocked_until_ms": int(self._unlocked_until_wall * 1000),
            "sessions_today": self._sessions_today,
            "sheet_write": sheet_write,
        }

    def verify_and_unlock(
        self,
        challenge_id: str,
        typed_text: str,
        keystroke_count: int,
        max_chunk_size: int = 1,
        quiz_answer: str = "",
        answer_keystroke_count: int = 0,
        answer_max_chunk_size: int = 1,
    ) -> dict[str, Any]:
        """Convenience synchronous unlock helper (used when sheet write is not needed or mocked)."""
        challenge, _ = self.validate_unlock_attempt(
            challenge_id=challenge_id,
            typed_text=typed_text,
            keystroke_count=keystroke_count,
            max_chunk_size=max_chunk_size,
            quiz_answer=quiz_answer,
            answer_keystroke_count=answer_keystroke_count,
            answer_max_chunk_size=answer_max_chunk_size,
        )
        return self.complete_unlock(challenge.challenge_id)

    def update_statement(self, raw_text: str) -> dict[str, Any]:
        """Customize the 100-word statement (strictly permitted ONLY while unlocked)."""
        if not self.is_unlocked():
            raise PermissionError(
                "You can only customize your 100-word statement while Instagram is unlocked."
            )
        validated = validate_statement(raw_text)
        self._statement = validated
        self._challenges.clear()
        self._save_config()
        return {
            "ok": True,
            "statement": self._statement,
            "word_count": count_words(self._statement),
            "char_count": len(self._statement),
        }

    def reset_statement(self) -> dict[str, Any]:
        """Reset to the default 100-word statement (strictly permitted ONLY while unlocked)."""
        if not self.is_unlocked():
            raise PermissionError(
                "You can only reset your 100-word statement while Instagram is unlocked."
            )
        self._statement = DEFAULT_STATEMENT
        self._challenges.clear()
        self._save_config()
        return {
            "ok": True,
            "statement": self._statement,
            "word_count": count_words(self._statement),
            "char_count": len(self._statement),
        }

    def status_payload(self, ca_enabled: bool = False) -> dict[str, Any]:
        self._roll_daily_counter()
        rem = self.remaining_seconds()
        locked = rem <= 0.0
        return {
            "locked": locked,
            "remaining_seconds": round(rem, 2),
            "unlock_duration_seconds": self.unlock_duration_seconds,
            "unlocked_until_ms": int(self._unlocked_until_wall * 1000) if not locked else 0,
            "statement": self._statement,
            "word_count": count_words(self._statement),
            "char_count": len(self._statement),
            "min_word_count": MIN_WORD_COUNT,
            "min_typing_seconds": self._min_typing_seconds_for(self._statement),
            "ca_enabled": ca_enabled,
            "sessions_today": self._sessions_today,
            "is_default_statement": self._statement == DEFAULT_STATEMENT,
            "quiz": {
                "enabled": self.quiz_enabled,
                **self.quiz_client.config_summary(),
                "min_answer_words": MIN_ANSWER_WORDS,
                "min_answer_chars": MIN_ANSWER_CHARS,
                "last_write": self._last_sheet_write,
            },
            "server_time_ms": int(time.time() * 1000),
        }
