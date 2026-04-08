#!/usr/bin/env python3
"""
PreToolUse hook — gates Edit/Write/MultiEdit calls when read:write ratio is too low.

If the AI hasn't read enough files relative to how many it has edited, this hook
fires an Ollama-generated pushback message. Falls back to a static message if
Ollama is unavailable or too slow.

Output: {"decision": "block", "reason": "<message>"} to allow Claude Code to
inject the feedback as a tool result before Claude continues.
"""

import json
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "watchdog.db"
OLLAMA_URL = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "qwen2.5-coder:7b"
OLLAMA_TIMEOUT = 1.8  # seconds — must not stall the workflow
RATIO_THRESHOLD = 3.0  # reads required per write before gating kicks in


def get_session_counts(session_id: str) -> tuple[int, int]:
    """Return (reads, writes) for this session. Returns (0, 0) on any error."""
    try:
        conn = sqlite3.connect(str(DB_PATH), timeout=1.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            cur = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN tool_name IN ('Read','Glob','Grep') THEN 1 ELSE 0 END) as reads,
                    SUM(CASE WHEN tool_name IN ('Write','Edit','MultiEdit') THEN 1 ELSE 0 END) as writes
                FROM tool_calls
                WHERE session_id = ?
                """,
                (session_id,),
            )
            row = cur.fetchone()
            if row:
                return (int(row[0] or 0), int(row[1] or 0))
        finally:
            conn.close()
    except Exception:
        pass
    return (0, 0)


def call_ollama(prompt: str) -> str | None:
    """Call Ollama synchronously with a hard timeout. Returns None on failure."""
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {
            "temperature": 0.3,
            "num_predict": 100,
        },
    }
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        OLLAMA_URL,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=OLLAMA_TIMEOUT) as resp:
            result = json.loads(resp.read().decode())
            return result.get("response", "").strip()
    except Exception:
        return None


def build_pushback(reads: int, writes: int, ratio: float, file_path: str) -> str:
    prompt = (
        f"An AI coding assistant is about to edit '{file_path}'. "
        f"So far this session it has done {reads} research tool calls (Read/Glob/Grep) "
        f"and {writes} edit operations — a ratio of {ratio:.1f}:1 (minimum required: {RATIO_THRESHOLD}:1). "
        f"Write exactly 2 sharp sentences telling it to stop and read more relevant files "
        f"before editing. Be direct. Do not use placeholder text."
    )
    message = call_ollama(prompt)
    if message:
        return message
    # Static fallback
    return (
        f"Laziness guard: {reads} reads vs {writes} writes ({ratio:.1f}:1 ratio, "
        f"threshold {RATIO_THRESHOLD}:1). Read more relevant files before editing '{file_path}'."
    )


def main() -> None:
    try:
        raw = sys.stdin.read()
        event = json.loads(raw) if raw.strip() else {}
    except Exception:
        sys.exit(0)

    tool_name = event.get("tool_name", "")
    if tool_name not in ("Write", "Edit", "MultiEdit"):
        sys.exit(0)

    tool_input = event.get("tool_input", {})
    session_id = event.get("session_id") or event.get("sessionId") or "unknown"
    file_path = tool_input.get("file_path") or tool_input.get("path") or "unknown"

    reads, writes = get_session_counts(session_id)

    # First write of the session — allow without gating
    if writes == 0:
        sys.exit(0)

    ratio = reads / (writes + 1)  # +1 because this write hasn't been counted yet
    if ratio >= RATIO_THRESHOLD:
        sys.exit(0)  # healthy

    # Below threshold — generate pushback
    message = build_pushback(reads, writes, ratio, file_path)
    print(json.dumps({"decision": "block", "reason": message}))
    sys.exit(0)


if __name__ == "__main__":
    main()
