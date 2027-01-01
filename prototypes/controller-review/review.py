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
ENTRIES = "entries.csv"
CONSIDERED = "considered.csv"
OWN_FILES = {SHEET, ENTRIES, CONSIDERED}
INVOICES = "books/open-invoices.csv"
BILLS = "books/open-bills.csv"
BANK, OWED_TO_US, WE_OWE = "Bank", "Customers owe us", "We owe suppliers"
DEBIT_ACCOUNTS = {BANK, OWED_TO_US, "Costs", "Fees"}
PLACES = {
    "bank": "the bank statement", "books": "your lists", "invoices": "the invoices",
    "bills": "the bills", "emails": "the emails", "contracts": "the contracts",
}
TOTAL = re.compile(r"\b(total|amount to pay|paid to)\b", re.I)
SCRIPTS = (".py", ".js", ".sh")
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

    def seen_lines(self, path: str, lines: list[str], common: Counter, calls: list | None = None) -> set[int]:
        """Which lines of the file came back to the AI in some result."""
        whole = "\n".join(lines).strip()
        seen: set[int] = set()
        for call in self.reads if calls is None else calls:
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
            and str(c["args"].get("file_path", "")).endswith(SCRIPTS)
            and Path(c["args"]["file_path"]).name in ran
            and self.names({"args": c["args"].get("content", "")}, path)
            for c in self.calls
        )


def read_documents(folder: Path) -> dict[str, list[str]]:
    found = {}
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        if path.is_file() and path.suffix in TEXT_FILES and not name.startswith(".") and name not in OWN_FILES:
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


def stated_total(lines: list[str], claimed: Decimal | None) -> Decimal | None:
    """The amount a document asks for: the one the AI named if it is there, or the one on the total line."""
    if claimed is not None and abs(claimed) in {money(m) for line in lines for m in MONEY.findall(line)}:
        return abs(claimed)
    return next((money(MONEY.findall(line)[-1]) for line in lines if TOTAL.search(line) and MONEY.search(line)), None)


def check_row(row: dict, documents: dict, folders: Folders, recording: Recording, used: Counter, who: str) -> dict:
    paths = [p.strip() for p in (row.get("documents") or "").split(";") if p.strip()]
    said = " ".join(row.get(k) or "" for k in ("what_it_is", "explanation", "entry", "question"))
    known = f"{row.get('bank_text', '')} {row.get('what_it_is', '')}"
    flags, docs = [], []
    for path in paths:
        lines = documents.get(path)
        if lines is None:
            docs.append({"path": path, "state": "missing", "seen": [], "odd": []})
            flags.append({"kind": "missing", "text": f"{who} points to {path}, and that file is not in the folder."})
            continue
        state, seen = recording.evidence(path, lines, folders.lines)
        odd = folders.odd_lines(path, lines, known)
        docs.append({"path": path, "state": state, "seen": sorted(seen), "odd": odd, "total": stated_total(lines, money(row.get("document_amount", "")))})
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
    texts = [x for d in docs for x in documents.get(d["path"], [])]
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
        **{k: (row.get(k) or "") for k in ("bank_line", "date", "bank_text", "amount", "what_it_is", "explanation", "question", "ask_who")},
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


def split(text: str | None) -> list[str]:
    return [p.strip() for p in (text or "").split(";") if p.strip()]


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class Books:
    """What the books said before, and the AI's entries on top of them."""

    def __init__(self, folder: Path, entries: list[dict]) -> None:
        self.items: dict[str, dict] = {}
        self.before: dict[str, Decimal] = {BANK: Decimal(0), OWED_TO_US: Decimal(0), WE_OWE: Decimal(0)}
        for file, key, name, account in ((INVOICES, "invoice", "customer", OWED_TO_US), (BILLS, "bill", "supplier", WE_OWE)):
            for row in read_csv(folder / file):
                amount = money(row.get("amount", "")) or Decimal(0)
                self.items[row[key]] = {"account": account, "name": row.get(name, ""), "amount": amount, "file": file}
                self.before[account] += amount
        self.statement = next(iter(sorted(folder.glob(STATEMENT_GLOB))), None)
        rows = read_csv(self.statement) if self.statement else []
        self.bank = {r["line"]: money(r["amount"]) for r in rows if r.get("line")}
        self.closing = money(rows[-1].get("balance", "")) if rows else None
        if rows and not rows[0].get("line"):
            self.before[BANK] = money(rows[0].get("balance", "")) or Decimal(0)
        self.entries: dict[str, list[dict]] = {}
        for row in entries:
            debit, credit = money(row.get("debit", "")) or Decimal(0), money(row.get("credit", "")) or Decimal(0)
            self.entries.setdefault(row.get("bank_line", ""), []).append({
                "account": (row.get("account") or "").strip(),
                "item": (row.get("item") or "").strip(),
                "why": (row.get("why") or "").strip(),
                "net": debit - credit,
            })
        self.now = {no: item["amount"] for no, item in self.items.items()}
        self.loose: dict[str, Decimal] = {}

    def natural(self, account: str, net: Decimal) -> Decimal:
        """Debits add to what we own or spend. Credits add to what we owe or earn."""
        return net if account in DEBIT_ACCOUNTS else -net

    def change(self, line: str) -> list[dict]:
        """Before and after for each thing this bank line touches. Call once per line, in order."""
        grouped: dict[tuple[str, str], dict] = {}
        for entry in self.entries.get(line, []):
            listed = self.items.get(entry["item"])
            known = listed is not None and listed["account"] == entry["account"]
            key = (entry["account"], entry["item"] if entry["account"] != BANK else "")
            row = grouped.setdefault(key, {
                "account": entry["account"], "item": entry["item"], "name": listed["name"] if listed else "",
                "before": self.now[entry["item"]] if known else None, "parts": [], "listed": known,
            })
            row["parts"].append({"amount": self.natural(entry["account"], entry["net"]), "why": entry["why"]})
        for (account, item), row in grouped.items():
            row["change"] = sum((p["amount"] for p in row["parts"]), Decimal(0))
            if row["listed"]:
                row["after"] = self.now[item] = row["before"] + row["change"]
            elif account in (OWED_TO_US, WE_OWE):
                self.loose[item] = self.loose.get(item, Decimal(0)) + row["change"]
        order = [OWED_TO_US, WE_OWE, BANK]
        return sorted(grouped.values(), key=lambda r: order.index(r["account"]) if r["account"] in order else len(order))

    def problems(self, line: str, amount: Decimal | None, changes: list[dict], who: str) -> list[dict]:
        entries = self.entries.get(line, [])
        if not entries:
            return [{"kind": "entry", "text": f"{who} wrote no entry for this line."}]
        found = []
        off = sum((e["net"] for e in entries), Decimal(0))
        if off:
            found.append({"kind": "entry", "text": f"The two sides of the entry differ by {abs(off):,.2f}."})
        bank = sum((e["net"] for e in entries if e["account"] == BANK), Decimal(0))
        actual = self.bank.get(line, amount)
        if actual is not None and bank != actual:
            found.append({"kind": "entry", "text": f"The entry moves {bank:,.2f} in the bank account. The statement says {actual:,.2f}."})
        for row in changes:
            if row["listed"] and row["after"] < 0:
                found.append({"kind": "entry", "text": f"After this, {row['item']} is {abs(row['after']):,.2f} below zero. It is settled more than once, or for too much."})
            if not row["listed"] and row["account"] in (OWED_TO_US, WE_OWE):
                found.append({"kind": "entry", "text": f"The entry uses “{row['item']}”, and the books have no open item with that name."})
        return found

    def twins(self, named: list[str], who: str) -> list[dict]:
        """Another open item for the same name and amount, which the AI never mentioned."""
        numbers = {Path(p).stem for p in named}
        return [
            {"kind": "twin", "text": f"{no} is also open for {item['name']}, for the same {item['amount']:,.2f}. {who} did not mention it."}
            for no, item in self.items.items()
            if no not in numbers
            and any(n in self.items and (self.items[n]["name"], self.items[n]["amount"]) == (item["name"], item["amount"]) for n in numbers)
        ]

    def totals(self) -> list[dict]:
        moved: dict[str, dict] = {}
        for entries in self.entries.values():
            for e in entries:
                amount = self.natural(e["account"], e["net"])
                row = moved.setdefault(e["account"], {"up": Decimal(0), "down": Decimal(0), "lines": 0})
                row["up" if amount > 0 else "down"] += amount
        rows = []
        for account in [*self.before, *(a for a in moved if a not in self.before)]:
            row = moved.get(account, {"up": Decimal(0), "down": Decimal(0)})
            before = self.before.get(account)
            after = None if before is None else before + row["up"] + row["down"]
            rows.append({"account": account, "before": before, "up": row["up"], "down": row["down"], "after": after})
        return rows

    def left_open(self) -> list[dict]:
        listed = [{"item": no, "name": self.items[no]["name"], "amount": left} for no, left in self.now.items() if left]
        return listed + [{"item": item, "name": "", "amount": left} for item, left in self.loose.items() if left]


def off_the_path(line: dict, changes: list[dict]) -> list[dict]:
    """The usual path: the bank text names one open item, for that amount, and the payment closes it."""
    listed = [c for c in changes if c["listed"]]
    others = [c["account"] for c in changes if not c["listed"] and c["account"] != BANK]
    if len(listed) != 1 or listed[0]["item"] not in line["bank_text"]:
        return [{"kind": "path", "text": "The bank text does not name one open invoice or bill."}]
    if others:
        return [{"kind": "path", "text": f"This also changes {' and '.join(others)}."}]
    if listed[0]["after"]:
        return [{"kind": "path", "text": f"{listed[0]['item']} stays open for {listed[0]['after']:,.2f}."}]
    return []


def describe(call: dict, documents: dict, who: str) -> str:
    args, tool = call["args"], call["tool"]
    target = str(args.get("file_path") or "")
    name = next((p for p in documents if target.endswith("/" + p) or target == p), Path(target).name)
    command = str(args.get("command") or "")
    if tool == "Read":
        return f"Opened {name}"
    if tool in WRITES:
        if name in OWN_FILES:
            return f"Wrote {name}"
        return f"{'Wrote' if tool == 'Write' else 'Changed'} its own script, {name}" if name.endswith(SCRIPTS) else f"Wrote {name}"
    if tool == "Glob":
        return "Listed the files"
    if tool == "Grep":
        return "Searched the files"
    if tool == "Bash":
        script = re.search(r"python[\d.]*\s+(?:-\S+\s+)*(\S+\.py)\b", command)
        if script:
            return f"Ran its own script, {Path(script[1]).name}"
        if args.get("description"):
            return str(args["description"])
        places = [p for p in PLACES if re.search(rf"(?<![\w-]){p}(?![\w-])", command)]
        if places:
            return f"Looked through {' and '.join([', '.join(PLACES[p] for p in places[:-1]), PLACES[places[-1]]] if places[1:] else [PLACES[places[0]]])}"
        return "Listed the files" if re.match(r"\s*(find|ls)\b", command) else "Ran a command"
    return f"Used {tool}"


def trail(paths: list[str], keys: list[str], documents: dict, folders: Folders, recording: Recording, who: str) -> list[dict]:
    """The recorded moments that touched this payment, oldest first."""
    events = []
    for number, call in enumerate(recording.calls):
        if call["tool"] in WRITES or not call["answered"] or call["failed"]:
            continue
        got = []
        for path in paths:
            lines = documents.get(path)
            if lines is None:
                continue
            seen = recording.seen_lines(path, lines, folders.lines, [call])
            unique = {i for i, line in enumerate(lines) if line.strip() and folders.lines[line.strip()] == 1}
            name = Path(path).stem
            if seen and unique <= seen:
                got.append({"path": path, "how": "all", "text": f"{name}: all of it came back"})
            elif seen:
                got.append({"path": path, "how": "some", "text": f"{name}: {len(seen)} of its {sum(1 for x in lines if x.strip())} lines came back"})
            elif call["preview"] and recording.names(call, path):
                got.append({"path": path, "how": "none", "text": f"The output was too long. {name} was not in the part {who} got"})
        shown = call["shown"].splitlines()
        # A line of a source file is covered above. What is left is what a script or search said about it.
        quotes = [] if any(g["how"] != "none" for g in got) else [
            line.strip()[:220] for line in shown
            if any(re.search(rf"(?<![\w-]){re.escape(k)}(?![\w-])", line) for k in keys) and folders.lines[line.strip()] == 0
            and not any(path in line for path in documents)
        ]
        sources = [] if got else [
            path for path, lines in documents.items()
            if path not in paths and path.startswith(("bank/", "books/"))
            and any(k in line and line.strip() in call["shown"] for line in lines if line.strip() for k in keys)
        ]
        if got or quotes or sources:
            events.append({"step": number, "got": got, "quotes": quotes[:3], "sources": sources})
    return events


def related(paths: list[str], keys: list[str], names: set[str], documents: dict, recording: Recording, folders: Folders) -> list[dict]:
    """Other files about the same customer, supplier or number that the AI did not list."""
    found = []
    for path, lines in documents.items():
        if path in paths or path.startswith(("bank/", "books/")):
            continue
        text = "\n".join(lines)
        why = next((w for w in [*keys, *sorted(names)] if w and re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", text)), None)
        if why:
            found.append({"path": path, "why": why, "state": recording.evidence(path, lines, folders.lines)[0]})
    return found


def plain_steps(recording: Recording, documents: dict, who: str, start: float) -> list[dict]:
    steps = []
    for call in recording.calls:
        args = call["args"]
        raw = str(args.get("command") or args.get("content") or args.get("pattern") or args.get("file_path") or "")
        for path, short in ((f"{recording.folder}/", ""), (str(recording.folder), "."), (str(Path.home()), "~")):
            raw = raw.replace(path, short)
        note = ""
        if not call["answered"]:
            note = "It did not run, or no result was recorded."
        elif call["failed"]:
            note = "This failed."
        elif call["preview"]:
            note = f"The output was too long. {who} was shown only the first part of it."
        steps.append({"text": describe(call, documents, who), "note": note, "ran": call["answered"], "raw": raw[:6000], "at": round(call["time"] - start)})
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
    rows = read_csv(sheet)
    documents = read_documents(folder)
    folders = Folders(documents)
    recording = Recording(events, folder)
    books = Books(folder, read_csv(folder / ENTRIES))
    weighed: dict[str, list[dict]] = {}
    for row in read_csv(folder / CONSIDERED):
        weighed.setdefault(row.get("bank_line", ""), []).append({
            "option": row.get("option") or "", "chosen": (row.get("chosen") or "").strip().lower() == "yes",
            "reason": row.get("reason") or "", "documents": split(row.get("documents")),
        })
    used = Counter(p for r in rows if r.get("status") == "ready" for p in set(split(r.get("documents"))))
    lines = []
    for row in rows:
        number = row.get("bank_line") or ""
        options = weighed.get(number, [])
        row["entry"] = " ".join([*(e["why"] for e in books.entries.get(number, [])), *(f"{o['option']} {o['reason']}" for o in options)])
        line = check_row(row, documents, folders, recording, used, who)
        paths = [d["path"] for d in line["docs"]]
        opening = dict(books.now)
        changes = books.change(number)
        for flag in line["flags"]:
            if flag["kind"] == "gap":
                gap = abs(abs(money(line["amount"])) - abs(money(row["document_amount"])))
                place = next((c["account"] for c in changes if c["account"] not in (BANK, OWED_TO_US, WE_OWE) and abs(c["change"]) == gap), None)
                flag["text"] = flag["text"].replace("marked this ready", f"put it under “{place}”" if place else "marked this ready")
        line["flags"] += books.problems(number, money(line["amount"]), changes, who)
        named = list(dict.fromkeys([*paths, *(p for o in options for p in o["documents"])]))
        numbers = re.findall(r"\b(?:INV|BILL)-\d+\b", line["bank_text"] + " " + " ".join(named))
        keys = list(dict.fromkeys(k for k in [*numbers, number] if k))
        names = {books.items[n]["name"] for n in numbers if n in books.items}
        line["flags"] += books.twins(named, who)
        line["books"] = [{"item": n, **books.items[n], "now": opening[n]} for n in dict.fromkeys(numbers) if n in books.items]
        line["flags"] += off_the_path(line, changes) if not line["flags"] and not options else []
        line["changes"] = changes
        line["options"] = options
        line["trail"] = trail(paths, keys, documents, folders, recording, who)
        line["others"] = related(named, numbers, names, documents, recording, folders)
        if line["group"] == "quiet" and (line["flags"] or options):
            line["group"] = "look"
        lines.append(line)
    times = [e.timestamp for e in events]
    began = times[0] if times else 0
    answers = [str(e.data.get("text", "")) for e in events if e.event_type == EventType.ASSISTANT_RESPONSE]
    states = {d["path"]: d["state"] for line in lines for d in line["docs"]}
    wanted = {p for line in lines for p in [*(d["path"] for d in line["docs"]), *(o["path"] for o in line["others"])]}
    marks = hashlib.sha256()
    for file in (SHEET, ENTRIES, CONSIDERED):
        marks.update((folder / file).read_bytes() if (folder / file).exists() else b"")
    return {
        "session": session,
        "sheet": marks.hexdigest()[:12],
        "note": note,
        "who": who,
        "seconds": round(times[-1] - began) if times else 0,
        "lines": lines,
        "documents": {p: documents[p] for p in sorted(wanted) if p in documents},
        "totals": books.totals(),
        "closing": books.closing,
        "left_open": books.left_open(),
        "total_problems": check_total(rows, folder),
        "states": Counter(states.values()),
        "said": answers[-1] if answers else "",
        "steps": plain_steps(recording, documents, who, began),
    }


def plain(value: object) -> object:
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError(type(value).__name__)


def render(data: dict) -> str:
    page = (HERE / "page.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False, default=plain).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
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
