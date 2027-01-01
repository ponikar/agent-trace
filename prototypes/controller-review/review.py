"""Turn a recorded AI reconciliation into a page a controller can review.

    python3 review.py FOLDER [--session ID] [--out review.html]

FOLDER is where the AI worked. It holds the documents, the AI's sheet
(reconciliation.csv) and the agent-trace recording (.agent-traces/).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))

from agent_trace.models import EventType  # noqa: E402
from agent_trace.store import TraceStore  # noqa: E402

SHEET = "reconciliation.csv"
STATEMENT_GLOB = "bank/statement*.csv"
NAMES = {"claude": "Claude", "codex": "Codex"}
WRITES = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
TEXT_FILES = {".txt", ".csv", ".md", ".eml"}
# Fewer documents than this in a folder say nothing about what is usual there.
ENOUGH_TO_COMPARE = 10
# Claude Code saves a long output to a file and shows the AI only its first 2 KB.
# The hook still receives up to 30,000 characters of it.
PREVIEW_CHARS = 2000
MONEY = re.compile(r"\d[\d,]*\.\d\d")
WORD = re.compile(r"[a-z]{3,}")


def money(text: str) -> Decimal | None:
    try:
        value = Decimal(re.sub(r"[,$\s]", "", text or ""))
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = list(value.values())
    return [s for item in value for s in strings(item)] if isinstance(value, list) else []


def was_previewed(raw: object) -> bool:
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return False
    return isinstance(value, dict) and bool(value.get("persistedOutputPath"))


def result_text(raw: object) -> str:
    """The text the AI was shown. Claude Code wraps it in JSON, and a cut result no longer parses."""
    raw = raw if isinstance(raw, str) else json.dumps(raw)
    try:
        value = json.loads(raw)
        if isinstance(value, dict) and value.get("persistedOutputPath"):
            return str(value.get("stdout", ""))[:PREVIEW_CHARS].rpartition("\n")[0]
        return "\n".join(strings(value))
    except ValueError:
        return raw.replace("\\n", "\n").replace('\\"', '"')


class Recording:
    """What the AI ran, and what came back."""

    def __init__(self, events: list, folder: Path) -> None:
        self.folder = folder
        self.calls = []
        by_id = {}
        for event in events:
            data = event.data
            if event.event_type == EventType.TOOL_CALL:
                call = {
                    "tool": data.get("tool_name", ""),
                    "args": data.get("arguments") or {},
                    "time": event.timestamp,
                    "shown": "",
                    "cut": False,
                    "failed": False,
                    "answered": False,
                    "preview": False,
                }
                self.calls.append(call)
                by_id[event.event_id] = call
            elif event.event_type in (EventType.TOOL_RESULT, EventType.ERROR):
                call = by_id.get(event.parent_id)
                if call:
                    call["answered"] = True
                    call["failed"] = event.event_type == EventType.ERROR
                    call["shown"] = result_text(data.get("result") or data.get("error") or "")
                    call["preview"] = was_previewed(data.get("result"))
                    call["cut"] = data.get("output_chars", 0) > len(str(data.get("result") or data.get("error") or ""))
        self.reads = [c for c in self.calls if c["tool"] not in WRITES and c["answered"]]

    def names(self, call: dict, path: str) -> bool:
        """Whether the call names this file, or its folder."""
        text = " ".join(strings(call["args"]))
        folder = path.rsplit("/", 1)[0]
        return path in text or Path(path).name in text or re.search(rf"\b{re.escape(folder)}\b(?!/[\w.-]+\.\w)", text) is not None

    def seen_lines(self, path: str, lines: list[str], common: Counter) -> set[int]:
        """Which lines of the file came back to the AI in some result."""
        whole = "\n".join(lines).strip()
        seen: set[int] = set()
        for call in self.reads:
            if whole and whole in call["shown"]:
                return set(range(len(lines)))
            shown = None
            for i, line in enumerate(lines):
                # A line that other files share does not prove that this one was shown.
                if line.strip() and common[line.strip()] == 1:
                    if shown is None:
                        shown = call["shown"]
                    if line.strip() in shown:
                        seen.add(i)
        return seen

    def evidence(self, path: str, lines: list[str], common: Counter) -> tuple[str, set[int]]:
        seen = self.seen_lines(path, lines, common)
        unique = {i for i, line in enumerate(lines) if line.strip() and common[line.strip()] == 1}
        if seen and unique <= seen:
            return "read", seen
        touching = [c for c in self.calls if c["tool"] not in WRITES and self.names(c, path)]
        if any(c["cut"] for c in touching):
            return "unknown", seen
        if seen:
            return "some", seen
        if any(c["tool"] == "Bash" for c in touching) or self._script_names(path):
            return "script", seen
        return "never", seen

    def _script_names(self, path: str) -> bool:
        """Whether a script the AI wrote, and then ran, names this file or its folder."""
        ran = " ".join(s for c in self.calls if c["tool"] == "Bash" for s in strings(c["args"]))
        return any(
            c["tool"] == "Write"
            and str(c["args"].get("file_path", "")).endswith((".py", ".js", ".sh"))
            and Path(c["args"]["file_path"]).name in ran
            and self.names({"args": c["args"].get("content", "")}, path)
            for c in self.calls
        )


def read_documents(folder: Path) -> dict[str, list[str]]:
    found = {}
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        if path.is_file() and path.suffix in TEXT_FILES and not name.startswith(".") and name != SHEET:
            found[name] = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return found


class Folders:
    """What is usual in each folder, to spot the one document that says something else."""

    def __init__(self, documents: dict[str, list[str]]) -> None:
        self.size: Counter = Counter()
        self.words: dict[str, Counter] = {}
        self.lines: Counter = Counter()
        for path, lines in documents.items():
            folder = path.rsplit("/", 1)[0]
            self.size[folder] += 1
            self.words.setdefault(folder, Counter()).update(set(WORD.findall("\n".join(lines).lower())))
            self.lines.update({line.strip() for line in lines})

    def rare_words(self, path: str, text: str) -> set[str]:
        folder = path.rsplit("/", 1)[0]
        return {w for w in WORD.findall(text.lower()) if self.words[folder][w] <= self.size[folder] * 0.05}

    def odd_lines(self, path: str, lines: list[str], known: str) -> list[int]:
        if self.size[path.rsplit("/", 1)[0]] < ENOUGH_TO_COMPARE:
            return []
        # The customer's name is rare in the folder, and the sheet has it already.
        known_words = set(WORD.findall(known.lower()))
        amounts = Counter(m for line in lines for m in set(MONEY.findall(line)))

        def repeats_the_total(line: str) -> bool:
            found = MONEY.findall(line)
            return bool(found) and all(amounts[m] > 1 for m in found)

        return [
            i
            for i, line in enumerate(lines)
            if not repeats_the_total(line)
            and len(self.rare_words(path, line) - known_words) >= 2
        ]


def check_row(row: dict, documents: dict, folders: Folders, recording: Recording, used: Counter, who: str) -> dict:
    paths = [p.strip() for p in (row.get("documents") or "").split(";") if p.strip()]
    said = " ".join(row.get(k) or "" for k in ("what_it_is", "explanation", "entry", "question"))
    known = f"{row.get('bank_text', '')} {row.get('what_it_is', '')}"
    flags, docs = [], []
    for path in paths:
        lines = documents.get(path)
        if lines is None:
            docs.append({"path": path, "state": "missing", "lines": [], "seen": [], "odd": []})
            flags.append({"kind": "missing", "text": f"{who} points to {path}, and that file is not in the folder."})
            continue
        state, seen = recording.evidence(path, lines, folders.lines)
        odd = folders.odd_lines(path, lines, known)
        docs.append({"path": path, "state": state, "lines": lines, "seen": sorted(seen), "odd": odd})
        name = Path(path).stem
        if state == "never":
            flags.append({"kind": "never", "text": f"{who} gives {name} as the support, and the recording shows no sign that it was opened."})
        for i in odd:
            if folders.rare_words(path, lines[i]) & set(WORD.findall(said.lower())) - set(WORD.findall(known.lower())):
                continue
            if i in seen:
                text = f"{name} has a line that the others do not. {who} was shown it and did not mention it."
            elif state == "unknown":
                text = f"{name} has a line that the others do not, and {who} did not mention it."
            else:
                text = f"{name} has a line that the others do not. The recording has no sign that {who} saw it."
            flags.append({"kind": "odd", "text": text, "quote": lines[i].strip()})

    amount = money(row.get("amount", ""))
    stated = money(row.get("document_amount", ""))
    texts = [x for d in docs for x in d["lines"]]
    if stated is not None and texts:
        found = {money(m) for line in texts for m in MONEY.findall(line)}
        if abs(stated) not in found:
            flags.append({"kind": "amount", "text": f"{who} says the document shows {stated:,.2f}. That number is not in it."})
    if amount is not None and stated is not None and abs(amount) != abs(stated) and row.get("status") == "ready":
        flags.append({"kind": "gap", "text": f"The bank shows {abs(amount):,.2f} and the document {abs(stated):,.2f}, a difference of {abs(abs(amount) - abs(stated)):,.2f}. {who} marked this ready."})
    if not paths and row.get("status") == "ready":
        flags.append({"kind": "none", "text": f"{who} marked this ready and gives no document for it."})
    for path in paths:
        if used[path] > 1 and path.startswith(("invoices/", "bills/")) and row.get("status") == "ready":
            flags.append({"kind": "twice", "text": f"{Path(path).stem} is used for {used[path]} bank lines."})

    return {
        **{k: (row.get(k) or "") for k in ("bank_line", "date", "bank_text", "amount", "what_it_is", "explanation", "entry", "question", "ask_who")},
        "group": "ask" if row.get("status") != "ready" else "look" if flags else "quiet",
        "flags": flags,
        "docs": docs,
    }


def check_total(rows: list[dict], folder: Path) -> list[str]:
    """Compare the sheet with the bank statement, without using anything the AI said about it."""
    statement = next(iter(sorted(folder.glob(STATEMENT_GLOB))), None)
    if statement is None:
        return ["No bank statement was found, so the sheet was not compared with one."]
    with statement.open(encoding="utf-8", newline="") as f:
        bank = {r["line"]: money(r["amount"]) for r in csv.DictReader(f) if r.get("line")}
    counts = Counter(r.get("bank_line", "") for r in rows)
    wrong = []
    for line, amount in bank.items():
        if counts[line] != 1:
            wrong.append(f"Bank line {line} is in the sheet {counts[line]} times.")
    for row in rows:
        line = row.get("bank_line", "")
        if line not in bank:
            wrong.append(f"The sheet has a line {line or 'with no number'} that is not on the statement.")
        elif money(row.get("amount", "")) != bank[line]:
            wrong.append(f"Bank line {line} has a different amount on the statement.")
    return wrong


def plain_steps(recording: Recording, documents: dict, who: str) -> list[dict]:
    steps: list[dict] = []
    for call in recording.calls:
        args, tool = call["args"], call["tool"]
        target = str(args.get("file_path") or "")
        name = next((p for p in [*documents, SHEET] if target.endswith("/" + p) or target == p), Path(target).name)
        raw = str(args.get("command") or args.get("content") or args.get("pattern") or target)
        if tool == "Read":
            kind, text = "open", name
        elif tool == "Write" and name == SHEET:
            kind, text = "sheet", "Wrote the reconciliation sheet"
        elif tool in WRITES:
            kind, text = "script", f"Wrote a file of its own, {name}"
        elif tool in ("Glob", "Grep"):
            kind, text = "search", f"Searched the files for “{args.get('pattern', '')}”"
        elif tool == "Bash":
            kind, text = "run", args.get("description") or "Ran a command"
        else:
            kind, text = "other", f"Used {tool}"
        if not call["answered"]:
            text, kind = f"{text if kind != 'open' else 'Open ' + text} (it did not run, or no result was recorded)", "gap"
        elif call["failed"]:
            text, kind = f"{text if kind != 'open' else 'Open ' + text} (this failed)", "failed"
        if kind == "open" and steps and steps[-1]["kind"] == "open":
            steps[-1]["files"].append(text)
            continue
        steps.append({"kind": kind, "text": text, "files": [text] if kind == "open" else [], "note": f"The output was too long. {who} was shown only the first part of it." if call["preview"] else "", "raw": raw.replace(f"{recording.folder}/", "").replace(str(recording.folder), ".")[:6000], "time": call["time"]})
    for step in steps:
        if step["kind"] == "open":
            n = len(step["files"])
            step["text"] = f"Opened {step['files'][0]}" if n == 1 else f"Opened {n} files"
            step["raw"] = "\n".join(step["files"])
    return steps


def build(folder: Path, session: str | None = None, note: str = "") -> dict:
    store = TraceStore(str(folder / ".agent-traces"))
    session = (store.find_session(session) if session else store.get_latest_session_id()) or ""
    if not session:
        raise SystemExit(f"No agent-trace recording was found in {folder / '.agent-traces'}.")
    sheet = folder / SHEET
    if not sheet.exists():
        raise SystemExit(f"The AI's sheet was not found: {sheet}")
    events = store.load_events(session)
    start = next((e.data for e in events if e.event_type == EventType.SESSION_START), {})
    who = NAMES.get(str(start.get("provider", "")), "The AI")
    with sheet.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    documents = read_documents(folder)
    folders = Folders(documents)
    recording = Recording(events, folder)
    used = Counter(p for r in rows if r.get("status") == "ready" for p in {p.strip() for p in (r.get("documents") or "").split(";") if p.strip()})
    lines = [check_row(r, documents, folders, recording, used, who) for r in rows]
    answers = [str(e.data.get("text", "")) for e in events if e.event_type == EventType.ASSISTANT_RESPONSE]
    times = [e.timestamp for e in events]
    states = {d["path"]: d["state"] for line in lines for d in line["docs"]}
    return {
        "session": session,
        "sheet": hashlib.sha256(sheet.read_bytes()).hexdigest()[:12],
        "note": note,
        "who": who,
        "started": times[0] if times else 0,
        "minutes": round((times[-1] - times[0]) / 60, 1) if times else 0,
        "lines": lines,
        "total_problems": check_total(rows, folder),
        "states": Counter(states.values()),
        "said": answers[-1] if answers else "",
        "steps": plain_steps(recording, documents, who),
    }


def render(data: dict) -> str:
    page = (HERE / "page.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return page.replace("/*DATA*/null", payload)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Turn a recorded AI reconciliation into a page a controller can review.")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--session", help="a session ID or its first characters (default: the latest)")
    parser.add_argument("--out", type=Path, default=Path("review.html"))
    parser.add_argument("--note", default="", help="a line to show at the top of the page")
    args = parser.parse_args(argv)
    data = build(args.folder.resolve(), args.session, args.note)
    args.out.write_text(render(data), encoding="utf-8")
    groups = Counter(line["group"] for line in data["lines"])
    print(f"{len(data['lines'])} bank lines: {groups['ask']} need an answer, {groups['look']} to look at, {groups['quiet']} where nothing stood out.")
    print(f"Open {args.out.resolve()} in a browser.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
