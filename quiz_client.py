"""Google Sheets Quiz Queue reader & Apps Script answer writer (stdlib-only)."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from typing import Any

DEFAULT_SPREADSHEET_ID = ""
DEFAULT_SHEET_NAME = "Quiz Queue"
MIN_ANSWER_WORDS = 10
MIN_ANSWER_CHARS = 40
REQUEST_TIMEOUT_SECONDS = 15.0


class QuizClientError(RuntimeError):
    """Raised when reading from or writing to the Quiz Queue sheet fails."""


class QuestionAlreadyAnsweredError(QuizClientError):
    """Raised when the target row already has an answer in Column E on the sheet."""

    def __init__(self, question_id: str, cell: str = "", message: str = "") -> None:
        self.question_id = question_id
        self.cell = cell
        super().__init__(message or f"Question {question_id} already has an answer on the sheet.")


@dataclass
class QuizQuestion:
    row_number: int
    id: str
    source: str
    concept: str
    question: str
    answer: str = ""
    box: int = 0
    next_due: str = ""
    last_asked: str = ""
    last_result: str = ""
    status: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "row_number": self.row_number,
            "id": self.id,
            "source": self.source,
            "concept": self.concept,
            "question": self.question,
            "box": self.box,
            "next_due": self.next_due,
            "last_asked": self.last_asked,
            "last_result": self.last_result,
            "status": self.status,
        }


def validate_quiz_answer(
    raw_answer: str,
    keystroke_count: int,
    max_chunk_size: int = 1,
    min_words: int = MIN_ANSWER_WORDS,
    min_chars: int = MIN_ANSWER_CHARS,
) -> str:
    """Validate that a quiz answer is substantive and typed manually."""
    if not isinstance(raw_answer, str):
        raise ValueError("Quiz answer must be a string.")

    cleaned = raw_answer.replace("\r\n", "\n").strip()
    if not cleaned:
        raise ValueError("Please type your answer to the Quiz Queue question.")

    words = cleaned.split()
    if len(words) < min_words:
        missing = min_words - len(words)
        noun = "word" if missing == 1 else "words"
        raise ValueError(
            f"Please write a fuller answer (at least {min_words} words; add {missing} more {noun})."
        )

    non_space_chars = len(re.sub(r"\s+", "", cleaned))
    if non_space_chars < min_chars:
        raise ValueError(
            f"Quiz answer is too short ({non_space_chars} characters; at least {min_chars} required)."
        )

    if not isinstance(max_chunk_size, int) or max_chunk_size > 2:
        raise ValueError("Paste or bulk insertion detected in the quiz answer. Please type manually.")

    min_keystrokes = int(len(cleaned) * 0.70)
    if not isinstance(keystroke_count, int) or keystroke_count < min_keystrokes:
        raise ValueError("Please type your quiz answer manually instead of pasting.")

    return cleaned


def _status_priority(status: str) -> int:
    s = (status or "").strip().lower()
    if s == "learning":
        return 0
    if s == "review":
        return 1
    if s == "new":
        return 2
    return 3


def pick_next_question(
    rows: list[QuizQuestion],
    today_str: str | None = None,
    excluded_ids: set[str] | None = None,
) -> QuizQuestion | None:
    """Pick the highest-priority unanswered question from the Leitner Quiz Queue.

    Priority order:
      1. Unanswered only (Column E blank, not in excluded_ids)
      2. Due today or overdue (`next_due <= today`) before future cards
      3. Learning -> Review -> New -> other
      4. Lowest Box number
      5. Earliest `next_due` date
      6. Topmost sheet row number
    """
    today = today_str or time.strftime("%Y-%m-%d")
    skip = excluded_ids or set()

    candidates = [
        r
        for r in rows
        if r.id
        and r.question.strip()
        and not r.answer.strip()
        and r.id not in skip
    ]
    if not candidates:
        return None

    def sort_key(q: QuizQuestion) -> tuple[int, int, int, str, int]:
        due_bucket = 0 if (q.next_due and q.next_due <= today) else 1
        return (
            due_bucket,
            _status_priority(q.status),
            q.box,
            q.next_due or "9999-99-99",
            q.row_number,
        )

    candidates.sort(key=sort_key)
    return candidates[0]


def _parse_gviz_date(cell: dict[str, Any] | None) -> str:
    if not cell:
        return ""
    formatted = cell.get("f")
    if isinstance(formatted, str) and formatted.strip():
        return formatted.strip()
    val = cell.get("v")
    if isinstance(val, str):
        m = re.match(r"Date\((\d+),(\d+),(\d+)\)", val)
        if m:
            y, m0, d = int(m.group(1)), int(m.group(2)) + 1, int(m.group(3))
            return f"{y:04d}-{m0:02d}-{d:02d}"
        return val.strip()
    return ""


def parse_gviz_response(raw_text: str) -> list[QuizQuestion]:
    """Parse Google Visualization API `setResponse(...)` JSON into QuizQuestion rows."""
    m = re.search(r"setResponse\((.*)\);\s*$", raw_text, re.DOTALL)
    if not m:
        raise QuizClientError("Unexpected response format from Google Sheets gviz endpoint.")
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise QuizClientError(f"Could not parse Google Sheets JSON: {exc}") from exc

    if data.get("status") != "ok":
        errs = data.get("errors") or []
        raise QuizClientError(f"Google Sheets query error: {errs}")

    table = data.get("table") or {}
    raw_rows = table.get("rows") or []

    questions: list[QuizQuestion] = []
    for idx, row in enumerate(raw_rows):
        cells = row.get("c") or []

        def cell_str(col: int) -> str:
            if col >= len(cells) or cells[col] is None:
                return ""
            val = cells[col].get("v")
            if val is None:
                return ""
            return str(val).strip()

        def cell_int(col: int) -> int:
            if col >= len(cells) or cells[col] is None:
                return 0
            val = cells[col].get("v")
            try:
                return int(float(val)) if val is not None else 0
            except (TypeError, ValueError):
                return 0

        qid = cell_str(0)
        question_text = cell_str(3)
        if not qid or not question_text:
            continue

        questions.append(
            QuizQuestion(
                row_number=idx + 2,
                id=qid,
                source=cell_str(1),
                concept=cell_str(2),
                question=question_text,
                answer=cell_str(4),
                box=cell_int(5),
                next_due=_parse_gviz_date(cells[6] if len(cells) > 6 else None),
                last_asked=_parse_gviz_date(cells[7] if len(cells) > 7 else None),
                last_result=cell_str(8),
                status=cell_str(11),
            )
        )
    return questions


def _build_direct_opener() -> urllib.request.OpenerDirector:
    """Create a urllib opener that bypasses system proxy settings (never loops through local PAC)."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


class GoogleSheetQuizClient:
    """Reads questions from the Quiz Queue tab and writes answers via Google Apps Script webhook."""

    def __init__(
        self,
        spreadsheet_id: str = DEFAULT_SPREADSHEET_ID,
        sheet_name: str = DEFAULT_SHEET_NAME,
        webhook_url: str = "",
        webhook_secret: str = "",
        timeout: float = REQUEST_TIMEOUT_SECONDS,
    ) -> None:
        self.spreadsheet_id = (spreadsheet_id or DEFAULT_SPREADSHEET_ID).strip()
        self.sheet_name = (sheet_name or DEFAULT_SHEET_NAME).strip()
        self.webhook_url = (webhook_url or "").strip()
        self.webhook_secret = (webhook_secret or "").strip()
        self.timeout = timeout
        # Short local cache of recently answered question IDs to protect against gviz read lag.
        self._recently_answered: dict[str, float] = {}

    @property
    def write_configured(self) -> bool:
        return bool(self.webhook_url and self.webhook_secret)

    @property
    def sheet_configured(self) -> bool:
        return bool(self.spreadsheet_id or self.write_configured)

    @property
    def sheet_url(self) -> str:
        if not self.spreadsheet_id:
            return ""
        return f"https://docs.google.com/spreadsheets/d/{self.spreadsheet_id}/edit"

    def mark_recently_answered(self, question_id: str) -> None:
        if question_id:
            self._recently_answered[question_id] = time.monotonic()

    def _active_excluded_ids(self, ttl_seconds: float = 120.0) -> set[str]:
        now = time.monotonic()
        expired = [k for k, ts in self._recently_answered.items() if now - ts > ttl_seconds]
        for k in expired:
            self._recently_answered.pop(k, None)
        return set(self._recently_answered.keys())

    def _post_webhook(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.write_configured:
            raise QuizClientError(
                "Google Sheet write-back is not connected yet. Run `./ig-gate setup-quiz` to link Apps Script."
            )
        body = json.dumps({**payload, "secret": self.webhook_secret}).encode("utf-8")
        req = urllib.request.Request(
            self.webhook_url,
            data=body,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Accept": "application/json",
                "User-Agent": "InstagramGate/1.0",
            },
            method="POST",
        )
        opener = _build_direct_opener()
        try:
            with opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise QuizClientError(
                f"Apps Script webhook returned HTTP {exc.code}: {detail}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise QuizClientError(f"Could not reach Apps Script webhook: {exc}") from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            snippet = raw.strip()[:200]
            raise QuizClientError(
                "Apps Script webhook did not return valid JSON. Make sure Web App access is set to "
                f"'Anyone' and the deployment URL ends in '/exec'. Response snippet: {snippet!r}"
            ) from exc

        if not isinstance(data, dict):
            raise QuizClientError("Apps Script webhook returned non-object JSON.")
        return data

    def fetch_rows_via_webhook(self) -> list[QuizQuestion]:
        data = self._post_webhook({"action": "list"})
        if not data.get("ok"):
            raise QuizClientError(data.get("error") or "Apps Script list failed.")
        rows: list[QuizQuestion] = []
        for item in data.get("rows") or []:
            if not isinstance(item, dict):
                continue
            rows.append(
                QuizQuestion(
                    row_number=int(item.get("row_number", 0)),
                    id=str(item.get("id", "")).strip(),
                    source=str(item.get("source", "")).strip(),
                    concept=str(item.get("concept", "")).strip(),
                    question=str(item.get("question", "")).strip(),
                    answer=str(item.get("answer", "")).strip(),
                    box=int(item.get("box", 0) or 0),
                    next_due=str(item.get("next_due", "")).strip(),
                    last_asked=str(item.get("last_asked", "")).strip(),
                    last_result=str(item.get("last_result", "")).strip(),
                    status=str(item.get("status", "")).strip(),
                )
            )
        return rows

    def fetch_rows_via_gviz(self) -> list[QuizQuestion]:
        if not self.spreadsheet_id:
            raise QuizClientError(
                "No Google Sheet configured yet. Run `./ig-gate setup-quiz` to connect your Quiz Queue."
            )
        sheet_q = urllib.parse.quote(self.sheet_name)
        url = (
            f"https://docs.google.com/spreadsheets/d/{self.spreadsheet_id}"
            f"/gviz/tq?tqx=out:json&sheet={sheet_q}"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "InstagramGate/1.0"})
        opener = _build_direct_opener()
        try:
            with opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise QuizClientError(f"Could not read Google Sheet: {exc}") from exc
        return parse_gviz_response(raw)

    def fetch_rows(self) -> list[QuizQuestion]:
        """Fetch Quiz Queue rows, preferring the Apps Script webhook (real-time, works on private sheets)."""
        if self.write_configured:
            try:
                return self.fetch_rows_via_webhook()
            except QuizClientError:
                # Fall back to public gviz read only if webhook read fails transiently.
                return self.fetch_rows_via_gviz()
        return self.fetch_rows_via_gviz()

    def fetch_next_question(self) -> tuple[QuizQuestion | None, int]:
        """Return (next_unanswered_question, total_unanswered_count)."""
        rows = self.fetch_rows()
        excluded = self._active_excluded_ids()
        unanswered = [
            r for r in rows if r.id and r.question.strip() and not r.answer.strip() and r.id not in excluded
        ]
        next_q = pick_next_question(rows, excluded_ids=excluded)
        return next_q, len(unanswered)

    def submit_answer(self, question_id: str, answer: str) -> dict[str, Any]:
        """Write the user's answer into Column E of `question_id` via Apps Script webhook."""
        data = self._post_webhook(
            {
                "action": "submit_answer",
                "question_id": question_id,
                "answer": answer,
            }
        )
        if data.get("already_answered"):
            self.mark_recently_answered(question_id)
            raise QuestionAlreadyAnsweredError(
                question_id=question_id,
                cell=str(data.get("cell", "")),
                message=str(data.get("error") or f"Question {question_id} already answered."),
            )
        if not data.get("ok"):
            raise QuizClientError(str(data.get("error") or "Failed to write answer to Google Sheet."))

        self.mark_recently_answered(question_id)
        return {
            "ok": True,
            "question_id": str(data.get("question_id") or question_id),
            "row_number": int(data.get("row_number", 0)),
            "cell": str(data.get("cell", "")),
        }

    def config_summary(self) -> dict[str, Any]:
        return {
            "spreadsheet_id": self.spreadsheet_id,
            "sheet_name": self.sheet_name,
            "sheet_url": self.sheet_url,
            "sheet_configured": self.sheet_configured,
            "write_configured": self.write_configured,
        }


def serialize_question(q: QuizQuestion | None) -> dict[str, Any] | None:
    return asdict(q) if q is not None else None
