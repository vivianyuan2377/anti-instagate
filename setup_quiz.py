#!/usr/bin/env python3
"""Interactive setup & connectivity tester for the Google Sheets Quiz Queue integration."""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_DIR))

from gate_core import DEFAULT_STATEMENT  # noqa: E402
from quiz_client import (  # noqa: E402
    DEFAULT_SHEET_NAME,
    DEFAULT_SPREADSHEET_ID,
    GoogleSheetQuizClient,
    QuizClientError,
    pick_next_question,
)


def get_config_dir() -> Path:
    env_dir = os.environ.get("IG_GATE_CONFIG_DIR")
    return Path(env_dir).expanduser() if env_dir else Path.home() / ".config" / "instagram-gate"


def load_config(config_file: Path) -> dict:
    if config_file.exists():
        try:
            data = json.loads(config_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_config(config_file: Path, data: dict) -> None:
    config_file.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(config_file.parent, 0o700)
    data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    tmp = config_file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(config_file)


def copy_to_clipboard(text: str) -> bool:
    if sys.platform != "darwin":
        return False
    try:
        proc = subprocess.run(["/usr/bin/pbcopy"], input=text.encode("utf-8"), check=True)
        return proc.returncode == 0
    except Exception:
        return False


def read_existing_ready_secret(ready_path: Path) -> str:
    if not ready_path.exists():
        return ""
    try:
        text = ready_path.read_text(encoding="utf-8")
        m = re.search(r'const\s+IG_GATE_SECRET\s*=\s*"([^"]+)"\s*;', text)
        if m and m.group(1) != "PASTE_YOUR_SECRET_HERE":
            return m.group(1)
    except OSError:
        pass
    return ""


def extract_spreadsheet_id(raw: str) -> str:
    """Accept either a full Google Sheets URL or a bare spreadsheet ID."""
    val = (raw or "").strip()
    if not val:
        return ""
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", val)
    if m:
        return m.group(1)
    return val


def cmd_setup(args: argparse.Namespace) -> int:
    config_dir = get_config_dir()
    config_file = config_dir / "config.json"
    ready_path = config_dir / "InstagramGate.ready.gs"
    cfg = load_config(config_file)
    quiz = dict(cfg.get("quiz") or {})

    spreadsheet_id = extract_spreadsheet_id(
        args.spreadsheet_id or quiz.get("spreadsheet_id") or DEFAULT_SPREADSHEET_ID
    )
    sheet_name = args.sheet_name or quiz.get("sheet_name") or DEFAULT_SHEET_NAME
    if args.rotate_secret:
        secret = secrets.token_urlsafe(24)
    else:
        secret = (
            args.secret
            or quiz.get("webhook_secret")
            or read_existing_ready_secret(ready_path)
            or secrets.token_urlsafe(24)
        )

    webhook_url = (args.url or "").strip()

    if not spreadsheet_id and not webhook_url:
        print("============================================================")
        print(" Instagram Gate — Google Sheet Quiz Queue Setup (~60 sec)")
        print("============================================================")
        print("First, create your Quiz Queue Google Sheet (or import templates/quiz_queue_template.csv")
        print("into a new Google Sheet and name the tab 'Quiz Queue').")
        print("")
        entered_sheet = input("Paste your Google Sheet URL (or Spreadsheet ID): ").strip()
        spreadsheet_id = extract_spreadsheet_id(entered_sheet)
        if not spreadsheet_id:
            print("No Google Sheet URL or ID entered. Setup cancelled.", file=sys.stderr)
            return 1

    # Persist the secret immediately so re-running `setup-quiz` never regenerates a mismatched secret.
    cfg.setdefault("statement", DEFAULT_STATEMENT)
    cfg["quiz"] = {
        "enabled": True,
        "spreadsheet_id": spreadsheet_id,
        "sheet_name": sheet_name,
        "webhook_url": str(quiz.get("webhook_url") or "").strip(),
        "webhook_secret": secret,
    }
    save_config(config_file, cfg)

    template_path = PROJECT_DIR / "apps_script" / "InstagramGate.gs"
    script_text = template_path.read_text(encoding="utf-8")
    script_text = script_text.replace(
        'const IG_GATE_SECRET = "PASTE_YOUR_SECRET_HERE";',
        f"const IG_GATE_SECRET = {json.dumps(secret)};",
        1,
    )
    script_text = script_text.replace(
        'const IG_GATE_SHEET_NAME = "Quiz Queue";',
        f"const IG_GATE_SHEET_NAME = {json.dumps(sheet_name)};",
        1,
    )

    config_dir.mkdir(parents=True, exist_ok=True)
    ready_path.write_text(script_text, encoding="utf-8")
    os.chmod(ready_path, 0o600)

    if not webhook_url:
        copied = copy_to_clipboard(script_text)
        sheet_url = (
            f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
            if spreadsheet_id
            else "(open your Google Sheet)"
        )
        print("")
        print("Prepared ready-to-paste Apps Script with your secret:")
        print(f"  File:      {ready_path}")
        print(f"  Secret:    {secret}")
        if copied:
            print("  Clipboard: COPIED! (just press Cmd+V in Apps Script)")
        print("")
        print("Follow these 4 quick steps:")
        print(f"  1. Open your sheet: {sheet_url}")
        print("  2. Click: Extensions -> Apps Script")
        print('  3. Click "+" next to Files -> Script -> name it "InstagramGate"')
        print("     (this keeps any existing scripts untouched),")
        print("     delete the empty placeholder function, paste (Cmd+V), and click Save (Cmd+S).")
        print("  4. Click: Deploy -> New deployment -> gear icon -> Web app")
        print("       Execute as:      Me")
        print("       Who has access:  Anyone")
        print("     Click Deploy -> Authorize -> copy the Web app URL (ends in /exec).")
        print("     (If updating an existing script, use Deploy -> Manage deployments -> Edit -> New version!)")
        print("")
        existing_url = str(quiz.get("webhook_url") or "").strip()
        prompt = (
            f"Paste Web App URL [{existing_url}]: "
            if existing_url
            else "Paste Web App URL (https://script.google.com/macros/s/.../exec): "
        )
        entered = input(prompt).strip()
        webhook_url = entered or existing_url

    if not webhook_url:
        print("No URL entered. Setup cancelled.", file=sys.stderr)
        return 1
    if not webhook_url.startswith("https://") and not webhook_url.startswith("http://127.0.0.1"):
        print("Error: Web App URL must start with https://", file=sys.stderr)
        return 1

    cfg["quiz"]["webhook_url"] = webhook_url
    cfg["quiz"]["webhook_secret"] = secret
    save_config(config_file, cfg)
    print(f"\nSaved config to {config_file} (daemon auto-reloads immediately).")

    if args.skip_verify:
        return 0

    print("\nTesting live connection to your Apps Script Web App...")
    client = GoogleSheetQuizClient(
        spreadsheet_id=spreadsheet_id,
        sheet_name=sheet_name,
        webhook_url=webhook_url,
        webhook_secret=secret,
    )
    try:
        rows = client.fetch_rows_via_webhook()
    except QuizClientError as exc:
        print(f"ERROR: Could not read via webhook: {exc}", file=sys.stderr)
        if "invalid secret token" in str(exc).lower():
            print("", file=sys.stderr)
            print("How to fix in 10 seconds:", file=sys.stderr)
            print("  Option A (fastest — no re-deploy needed if Apps Script already has a real secret):", file=sys.stderr)
            print("    Look at `const IG_GATE_SECRET = \"...\";` inside your Apps Script editor, then run:", file=sys.stderr)
            print(f'    ./ig-gate setup-quiz --url "{webhook_url}" --secret "<PASTE_THAT_SECRET>"', file=sys.stderr)
            print("  Option B (if Apps Script still says PASTE_YOUR_SECRET_HERE or wasn't saved before Deploy):", file=sys.stderr)
            print(f"    1. Set `const IG_GATE_SECRET = \"{secret}\";` in InstagramGate.gs and press Cmd+S.", file=sys.stderr)
            print("    2. Click Deploy -> Manage deployments -> pencil icon -> Version: New version -> Deploy.", file=sys.stderr)
            print("    3. Run `./ig-gate test-quiz` to confirm!", file=sys.stderr)
        return 1

    next_q = pick_next_question(rows)
    unanswered = sum(1 for r in rows if r.id and r.question.strip() and not r.answer.strip())
    print(f"SUCCESS! Connected to tab '{sheet_name}' ({len(rows)} total questions, {unanswered} unanswered).")
    if next_q:
        print(f"Next queued question: {next_q.id} (Row {next_q.row_number}, {next_q.status}, Due {next_q.next_due})")
        print(f"  {next_q.question[:110]}{'...' if len(next_q.question) > 110 else ''}")
    else:
        print("All questions currently have answers in Column E!")
    return 0


def cmd_test(_args: argparse.Namespace) -> int:
    config_file = get_config_dir() / "config.json"
    cfg = load_config(config_file)
    quiz = dict(cfg.get("quiz") or {})

    client = GoogleSheetQuizClient(
        spreadsheet_id=quiz.get("spreadsheet_id") or DEFAULT_SPREADSHEET_ID,
        sheet_name=quiz.get("sheet_name") or DEFAULT_SHEET_NAME,
        webhook_url=quiz.get("webhook_url") or "",
        webhook_secret=quiz.get("webhook_secret") or "",
    )
    if not client.sheet_configured:
        print("Quiz Queue:    NOT CONFIGURED (optional — run ./ig-gate setup-quiz to connect a Google Sheet)")
        return 0
    print(f"Spreadsheet:   {client.sheet_url or '(via Apps Script webhook)'}")
    print(f"Tab:           {client.sheet_name}")
    print(f"Write webhook: {'CONNECTED' if client.write_configured else 'NOT CONFIGURED (run ./ig-gate setup-quiz)'}")

    try:
        if client.write_configured:
            rows = client.fetch_rows_via_webhook()
            source = "Apps Script webhook"
        else:
            rows = client.fetch_rows_via_gviz()
            source = "Public gviz read-only fallback"
    except QuizClientError as exc:
        print(f"Read failed:   {exc}", file=sys.stderr)
        return 1

    unanswered = sum(1 for r in rows if r.id and r.question.strip() and not r.answer.strip())
    next_q = pick_next_question(rows)
    print(f"Read source:   {source}")
    print(f"Rows loaded:   {len(rows)} total, {unanswered} unanswered")
    if next_q:
        print(f"Next question: {next_q.id} (cell E{next_q.row_number}, {next_q.status}, Box {next_q.box}, Due {next_q.next_due})")
        print(f"  Source:      {next_q.source}")
        print(f"  Concept:     {next_q.concept}")
        print(f"  Question:    {next_q.question}")
    else:
        print("Next question: None (all rows already answered!)")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Instagram Gate Quiz Queue setup helper")
    sub = parser.add_subparsers(dest="command", required=True)

    p_setup = sub.add_parser("setup", help="Configure Apps Script webhook for Quiz Queue")
    p_setup.add_argument("--url", help="Deployed Apps Script Web App URL")
    p_setup.add_argument("--secret", help="Shared secret token")
    p_setup.add_argument("--rotate-secret", action="store_true", help="Generate a brand new secret token")
    p_setup.add_argument("--spreadsheet-id", help="Override Google Spreadsheet ID")
    p_setup.add_argument("--sheet-name", help="Override sheet tab name (default: Quiz Queue)")
    p_setup.add_argument("--skip-verify", action="store_true", help="Save config without live network test")

    sub.add_parser("test", help="Test reading Quiz Queue & show next question")

    args = parser.parse_args()
    if args.command == "setup":
        raise SystemExit(cmd_setup(args))
    if args.command == "test":
        raise SystemExit(cmd_test(args))


if __name__ == "__main__":
    main()
