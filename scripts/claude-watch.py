"""Read-only live log observer; never owns or signals the worker process."""

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL_NAMES = {}  # tool_use id -> tool name, to label results.
STATE = {"denied": False}  # permission denial seen earlier in the current log.
ERROR_TAIL = 8
BASH_TAIL = 3
TEXT_LIMIT = 160


def paint(text, code):
    """ANSI colour only on a real terminal; pipes and NO_COLOR get plain text."""
    if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
        return text
    return f"\033[{code}m{text}\033[0m"


def short(text, limit=TEXT_LIMIT):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def rel(path):
    try:
        return str(Path(path).resolve().relative_to(ROOT.resolve()))
    except (ValueError, OSError):
        return str(path)


def reset_state():
    """Forget transient per-log state (tool labels, earlier permission denial)."""
    TOOL_NAMES.clear()
    STATE["denied"] = False


def denial_marker(event):
    """Same denial markers the adapter uses."""
    return event.get("subtype") == "permission_denied" or bool(event.get("permission_denials"))


def final_failed(event):
    """Single decision for the result label and the single-log exit code."""
    return bool(event.get("is_error")) or denial_marker(event) or STATE["denied"]


def tool_summary(name, data):
    data = data if isinstance(data, dict) else {}
    if name in {"Read", "Edit", "Write"} and isinstance(data.get("file_path"), str):
        return rel(data["file_path"])
    if name == "Bash" and isinstance(data.get("command"), str):
        return short(data["command"])
    if name in {"Grep", "Glob"} and isinstance(data.get("pattern"), str):
        where = (f"  ({rel(data['path'])})"
                 if isinstance(data.get("path"), str) and data["path"] else "")
        return short(f"{data['pattern']}{where}")
    return short(json.dumps(data, ensure_ascii=False))


def result_lines(content):
    if isinstance(content, list):
        content = "\n".join(
            part.get("text", "") for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return [line for line in str(content or "").splitlines() if line.strip()]


def tool_result(block):
    name = TOOL_NAMES.pop(block.get("tool_use_id"), "")
    lines = result_lines(block.get("content"))
    if block.get("is_error"):
        tail = lines[-ERROR_TAIL:]
        more = f" (son {len(tail)}/{len(lines)} satır)" if len(lines) > len(tail) else ""
        body = "".join(f"\n      {paint(short(line), '31')}" for line in tail)
        return "    " + paint("✗ hata" + more, "1;31") + body
    if name == "Bash" and lines:
        tail = lines[-BASH_TAIL:]
        return "    " + paint("✓", "32") + "".join(
            f"\n      {paint(short(line), '2')}" for line in tail)
    count = f" {len(lines)} satır" if len(lines) > 1 else (
        f" {short(lines[0], 100)}" if lines else "")
    return "    " + paint("✓", "32") + paint(count, "2")


def duration(ms):
    seconds = int((ms or 0) / 1000)
    return f"{seconds // 60}m{seconds % 60:02d}s" if seconds >= 60 else f"{seconds}s"


def render(event):
    """Human-readable text for one stream event, or None when it is noise."""
    kind = event.get("type")
    if kind == "system":
        if event.get("subtype") == "init":
            title = " · ".join(str(x) for x in (event.get("model"), event.get("session_id")) if x)
            return paint(f"━━━ {title or 'Claude'} ━━━", "1;36")
        if event.get("subtype") == "permission_denied":
            return paint(f"  ⛔ izin reddi: {short(json.dumps(event, ensure_ascii=False))}", "1;31")
        return None
    if kind in {"assistant", "user"}:
        lines = []
        for block in event.get("message", {}).get("content", []):
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                name = block.get("name") or "?"
                TOOL_NAMES[block.get("id")] = name
                lines.append(f"  {paint('▸ ' + name.ljust(6), '1;33')} "
                             f"{tool_summary(name, block.get('input'))}")
            elif block.get("type") == "tool_result":
                lines.append(tool_result(block))
            elif block.get("type") == "text" and block.get("text", "").strip():
                text = block["text"].strip().replace("\n", "\n  ")
                lines.append(paint("Claude:", "1;35") + " " + text)
        return "\n".join(lines) or None
    if kind == "result":
        ok = not final_failed(event)
        parts = ["BİTTİ ✓" if ok else "BİTTİ ✗", duration(event.get("duration_ms"))]
        if event.get("num_turns"):
            parts.append(f"{event['num_turns']} tur")
        bar = paint(f"━━━ {' · '.join(parts)} ━━━", "1;32" if ok else "1;31")
        text = str(event.get("result") or "").strip()
        return bar + ("\n" + text if text else "")
    return None


def show(pending):
    """Print one complete line; return an exit code once it is the final result."""
    try:
        event = json.loads(pending)
        if not isinstance(event, dict):
            return None
        text = render(event)
        if text:
            print(text, flush=True)
        if event.get("type") == "result":
            code = 1 if final_failed(event) else 0
            reset_state()
            return code
        STATE["denied"] |= denial_marker(event)
    except ValueError:
        print(pending.rstrip(), flush=True)
    return None


def newest_log():
    """Newest adapter log by filename (timestamp-pid); never creates anything."""
    try:
        logs = (ROOT / "tmp" / "claude").resolve()
        if not logs.is_relative_to(ROOT.resolve()):
            return None
        names = []
        for entry in logs.glob("*.jsonl"):
            real = entry.resolve()
            if real.parent == logs and real.is_file():
                names.append(entry)
        return max(names, key=lambda entry: entry.name, default=None)
    except OSError:
        return None


def follow_latest():
    """Follow the newest log, switching to newer ones; never exits on a result."""
    waiting = "Yeni görev bekleniyor..."
    current = None
    handle = None
    pending = ""
    announced = False
    next_scan = 0.0
    try:
        while True:
            if time.monotonic() >= next_scan:
                next_scan = time.monotonic() + 1.0
                latest = newest_log()
                if latest is not None and (current is None or latest.name > current):
                    try:
                        opened = latest.open(encoding="utf-8")
                    except OSError:
                        opened = None
                    if opened is not None:
                        if handle is not None:
                            handle.close()
                        handle, current, pending, announced = opened, latest.name, "", False
                        reset_state()
                        print(paint(f"=== Log: {current} ===", "1;34"), flush=True)
            if handle is not None:
                line = handle.readline()
                if line:
                    pending += line
                    if pending.endswith("\n"):
                        done = show(pending) is not None
                        pending = ""
                        if done:
                            handle.close()
                            handle = None
                    continue
            if handle is None and not announced:
                print(waiting, flush=True)
                announced = True
            time.sleep(0.1 if handle is not None else 1.0)
    finally:
        if handle is not None:
            handle.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", nargs="?",
                        help="JSONL log under tmp/claude (relative to repo root)")
    parser.add_argument("--follow-latest", action="store_true",
                        help="follow the newest tmp/claude log and switch to new ones "
                             "(does not exit on a result; use Ctrl+C)")
    args = parser.parse_args()
    if args.follow_latest == (args.log is not None):
        parser.error("Provide either a log path or --follow-latest, not both or neither")
    try:
        if args.follow_latest:
            follow_latest()
            return 0
        path = (ROOT / args.log).resolve()
        if not path.is_relative_to((ROOT / "tmp" / "claude").resolve()):
            parser.error("Log must be under tmp/claude")
        with path.open(encoding="utf-8") as log:
            pending = ""
            while True:
                line = log.readline()
                if not line:
                    time.sleep(0.1)
                    continue
                pending += line
                if not pending.endswith("\n"):
                    continue
                code = show(pending)
                if code is not None:
                    return code
                pending = ""
    except (KeyboardInterrupt, BrokenPipeError):
        return 0
    except OSError as exc:
        print(f"Observer NOT RUN: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
