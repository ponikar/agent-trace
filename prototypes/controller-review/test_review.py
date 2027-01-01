"""Run with: python3 -m unittest discover -s prototypes/controller-review"""

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import make_books  # noqa: E402
import review  # noqa: E402
from agent_trace.models import EventType, SessionMeta, TraceEvent  # noqa: E402
from agent_trace.store import TraceStore  # noqa: E402

COLUMNS = "bank_line date bank_text amount what_it_is documents document_amount explanation status question ask_who".split()


class ReviewTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        make_books.main(self.folder)
        self.store = TraceStore(str(self.folder / ".agent-traces"))
        self.store.create_session(SessionMeta(session_id="run1", agent_name="claude-code"))
        self.add(EventType.SESSION_START, {"provider": "claude"})

    def add(self, kind, data, parent=""):
        event = TraceEvent(event_type=kind, session_id="run1", data=data, parent_id=parent)
        self.store.append_event("run1", event)
        return event.event_id

    def call(self, tool, args, result=None, **extra):
        parent = self.add(EventType.TOOL_CALL, {"tool_name": tool, "arguments": args})
        if result is not None:
            self.add(EventType.TOOL_RESULT, {"tool_name": tool, "result": json.dumps(result), **extra}, parent)

    def text(self, path):
        return (self.folder / path).read_text(encoding="utf-8")

    def read(self, path):
        self.call("Read", {"file_path": str(self.folder / path)}, {"type": "text", "file": {"content": self.text(path)}})

    def line(self, invoice="INV-2101", **changes):
        row = dict.fromkeys(COLUMNS, "")
        with (self.folder / "bank/statement-december.csv").open(encoding="utf-8") as f:
            bank = next(r for r in csv.DictReader(f) if invoice in r["description"])
        row.update(
            bank_line=bank["line"], date=bank["date"], bank_text=bank["description"], amount=bank["amount"], documents=f"invoices/{invoice}.txt",
            document_amount=bank["amount"], explanation="Paid in full.", what_it_is="Customer payment", status="ready",
        )
        row.update(changes)
        return row

    def write(self, name, rows):
        with (self.folder / name).open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    def entries(self, row):
        number = Path(row["documents"]).stem
        bank = {"bank_line": row["bank_line"], "account": "Bank", "item": number, "debit": row["amount"], "credit": "", "why": ""}
        return [bank, {**bank, "account": "Customers owe us", "debit": "", "credit": row["amount"]}]

    def build(self, *rows, entries=None, options=()):
        entries = [e for r in rows for e in self.entries(r)] if entries is None else entries
        if entries:
            self.write(review.ENTRIES, entries)
        if options:
            self.write(review.CONSIDERED, options)
        with (self.folder / review.SHEET).open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        return review.build(self.folder)

    def state(self, *rows):
        return self.build(*(rows or [self.line()]))["lines"][0]["docs"][0]["state"]

    def kinds(self, row):
        return [f["kind"] for f in self.build(row)["lines"][0]["flags"]]

    def test_an_opened_document_is_read(self):
        self.read("invoices/INV-2101.txt")
        self.assertEqual(self.state(), "read")

    def test_a_document_nobody_opened_is_flagged(self):
        self.read("invoices/INV-2102.txt")
        self.assertEqual(self.state(), "never")
        self.assertIn("never", self.kinds(self.line()))

    def test_a_script_over_the_folder_is_not_a_read(self):
        self.call("Bash", {"command": "python3 -c \"import glob; glob.glob('invoices/*')\""}, {"stdout": "130 files"})
        self.assertEqual(self.state(), "script")

    def test_opening_one_invoice_says_nothing_about_the_next(self):
        self.call("Bash", {"command": "cat invoices/INV-2102.txt"}, {"stdout": self.text("invoices/INV-2102.txt")})
        self.assertEqual(self.state(), "never")
        self.assertEqual(self.state(self.line("INV-2102")), "read")

    def test_a_script_written_first_and_run_later(self):
        self.call("Write", {"file_path": "/tmp/check.py", "content": "glob('invoices/*.txt')"}, {"type": "create"})
        self.assertEqual(self.state(), "never")
        self.call("Bash", {"command": "python3 /tmp/check.py"}, {"stdout": "ok"})
        self.assertEqual(self.state(), "script")

    def test_one_line_from_a_search_is_some(self):
        found = "invoices/INV-2101.txt:Total due on INV-2101: $3,420.00"
        self.call("Bash", {"command": "grep Total invoices/*"}, {"stdout": found})
        self.assertEqual(self.state(), "some")

    def test_text_the_ai_wrote_itself_is_not_a_read(self):
        self.call("Write", {"file_path": "/tmp/copy.txt", "content": self.text("invoices/INV-2101.txt")}, {"content": self.text("invoices/INV-2101.txt")})
        self.assertEqual(self.state(), "never")

    def test_a_long_output_counts_only_its_preview(self):
        everything = "\n".join(self.text(f"invoices/{n}.txt") for n in ("INV-2101", "INV-2102", "INV-2103", "INV-2105", "INV-2106", "INV-2109"))
        self.assertGreater(len(everything), review.PREVIEW_CHARS)
        self.call("Bash", {"command": "cat invoices/*"}, {"stdout": everything, "persistedOutputPath": "/tmp/out.txt"})
        self.assertEqual(self.state(self.line("INV-2101")), "read")
        self.assertEqual(self.state(self.line("INV-2109")), "script")

    def test_a_cut_recording_is_unknown(self):
        self.call("Bash", {"command": "cat invoices/INV-2101.txt"}, {"stdout": "PEBBLE"}, output_chars=5000)
        self.assertEqual(self.state(), "unknown")

    def test_an_unusual_line_left_out(self):
        self.read("invoices/INV-2317.txt")
        self.assertEqual(self.kinds(self.line("INV-2317")), ["odd"])
        self.assertEqual(self.kinds(self.line("INV-2317", explanation="Paid in advance, ships in January.")), [])

    def test_ordinary_invoices_raise_nothing(self):
        numbers = ["INV-2101", "INV-2300", "INV-2340", "INV-2411"]
        for n in numbers:
            self.read(f"invoices/{n}.txt")
        self.assertEqual([x["flags"] for x in self.build(*map(self.line, numbers))["lines"]], [[], [], [], []])

    def test_amounts(self):
        self.read("invoices/INV-2107.txt")
        self.assertIn("amount", self.kinds(self.line("INV-2107")))
        self.assertIn("gap", self.kinds(self.line("INV-2107", document_amount="4680.00")))

    def test_missing_documents(self):
        self.assertIn("missing", self.kinds(self.line(documents="invoices/INV-9999.txt")))
        self.assertIn("none", self.kinds(self.line(documents="")))

    def test_one_invoice_for_two_ready_lines(self):
        self.read("invoices/INV-2101.txt")
        rows = self.build(self.line(), self.line("INV-2102", documents="invoices/INV-2101.txt"))["lines"]
        self.assertIn("twice", [f["kind"] for f in rows[0]["flags"]])
        rows = self.build(self.line(), self.line("INV-2102", documents="invoices/INV-2101.txt", status="ask"))["lines"]
        self.assertEqual(rows[0]["flags"], [])

    def test_the_sheet_is_compared_with_the_statement(self):
        problems = " ".join(self.build(self.line(amount="1.00"), self.line("INV-2102", bank_line="B999"))["total_problems"])
        self.assertIn(f"Bank line {self.line()['bank_line']} has a different amount", problems)
        self.assertIn("B999 that is not on the statement", problems)
        self.assertIn("is in the sheet 0 times", problems)

    def one(self, row, **extra):
        return self.build(row, **extra)["lines"][0]

    def test_before_and_after(self):
        self.read("invoices/INV-2101.txt")
        line = self.one(self.line())
        owed, bank = line["changes"]
        self.assertEqual((owed["item"], owed["before"], owed["after"]), ("INV-2101", 3420, 0))
        self.assertEqual((bank["account"], bank["change"]), ("Bank", 3420))
        self.assertEqual(line["group"], "quiet")

    def test_the_bank_total_ties_to_the_statement(self):
        with (self.folder / "bank/statement-december.csv").open(encoding="utf-8") as f:
            bank = [r for r in csv.DictReader(f) if r["line"]]
        data = self.build(self.line(), entries=[{"bank_line": r["line"], "account": "Bank", "item": "", "debit": r["amount"], "credit": "", "why": ""} for r in bank if float(r["amount"]) > 0]
                          + [{"bank_line": r["line"], "account": "Bank", "item": "", "debit": "", "credit": r["amount"].lstrip("-"), "why": ""} for r in bank if float(r["amount"]) < 0])
        self.assertEqual(data["totals"][0]["after"], data["closing"])

    def test_entries_that_do_not_add_up(self):
        row = self.line()
        bank, owed = self.entries(row)
        for entries, words in (
            ([], "wrote no entry"),
            ([bank], "two sides"),
            ([{**bank, "debit": "1.00"}, {**owed, "credit": "1.00"}], "statement says"),
            ([bank, {**owed, "item": "INV-2109"}], "below zero"),
            ([bank, {**owed, "item": "INV-9999"}], "no open item"),
        ):
            with self.subTest(words):
                (self.folder / review.ENTRIES).unlink(missing_ok=True)
                self.assertIn(words, " ".join(f["text"] for f in self.one(row, entries=entries)["flags"]))

    def test_only_the_usual_path_is_simple(self):
        row = self.line()
        bank, owed = self.entries(row)
        for entries in ([bank, {**owed, "credit": "3000.00"}, {**owed, "account": "Sales", "credit": "420.00"}], [bank, {**owed, "account": "Sales"}]):
            self.assertEqual(self.one(row, entries=entries)["group"], "look")

    def test_a_choice_is_worth_a_look(self):
        option = {"bank_line": self.line()["bank_line"], "option": "Close it", "documents": "", "chosen": "Yes", "reason": "It matches"}
        line = self.one(self.line(), options=[option, {**option, "option": "Ask", "chosen": "no"}])
        self.assertEqual((line["group"], [o["chosen"] for o in line["options"]]), ("look", [True, False]))

    def test_an_equal_open_invoice_is_named(self):
        row = self.line()
        with (self.folder / "bank/statement-december.csv").open(encoding="utf-8") as f:
            bank = next(r for r in csv.DictReader(f) if "MAPLE" in r["description"])
        row.update(bank_line=bank["line"], bank_text=bank["description"], amount=bank["amount"], document_amount=bank["amount"], documents="invoices/INV-2071.txt")
        line = self.one(row)
        self.assertIn("twin", [f["kind"] for f in line["flags"]])
        self.assertIn("invoices/INV-2115.txt", [o["path"] for o in line["others"]])

    def test_the_timeline_holds_only_what_touched_the_payment(self):
        self.read("invoices/INV-2102.txt")
        self.read("invoices/INV-2101.txt")
        self.call("Bash", {"command": "python3 check.py"}, {"stdout": "MISMATCH INV-2101\nMISMATCH INV-2102\nMISMATCH INV-21010"})
        trail = self.one(self.line())["trail"]
        self.assertEqual([t["step"] for t in trail], [1, 2])
        self.assertEqual((trail[0]["got"][0]["how"], trail[1]["quotes"]), ("all", ["MISMATCH INV-2101"]))

    def test_a_list_of_file_names_is_not_evidence(self):
        self.call("Bash", {"command": "ls"}, {"stdout": "invoices/INV-2101.txt"})
        self.assertEqual(self.one(self.line())["trail"], [])

    def test_my_home_folder_stays_out_of_the_page(self):
        self.call("Bash", {"command": f"cat {Path.home()}/secret.txt"}, {"stdout": "x"})
        self.assertNotIn(str(Path.home()), review.render(self.build(self.line())))

    def test_text_from_a_document_cannot_become_code(self):
        (self.folder / "invoices/INV-2101.txt").write_text("</script><script>alert(1)</script>", encoding="utf-8")
        page = review.render(self.build(self.line()))
        self.assertEqual(page.count("</script>"), 1)
        self.assertNotIn("/*DATA*/null", page)

    def test_odd_values_do_not_stop_the_page(self):
        for changes in ({"amount": ""}, {"amount": "abc"}, {"document_amount": "NaN"}, {"status": ""}, {"bank_line": ""}):
            with self.subTest(changes):
                review.render(self.build(self.line(**changes)))


if __name__ == "__main__":
    unittest.main()
