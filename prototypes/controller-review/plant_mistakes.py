"""Copy a finished run and put nine mistakes in the AI's sheet, to see which ones the review page catches."""

import csv
import shutil
import sys
from pathlib import Path

FULL = "Amount and reference agree with the invoice. Paid in full."


def plain(row: dict, document: str, amount: str) -> None:
    number = Path(document).stem
    row.update(
        what_it_is=f"Customer payment, {number}", documents=document, document_amount=amount, explanation=FULL,
        status="ready", question="", ask_who="",
    )


def entry(line: str, account: str, item: str, debit: str = "", credit: str = "", why: str = "") -> dict:
    return {"bank_line": line, "account": account, "item": item, "debit": debit, "credit": credit, "why": why}


def read(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        return list(reader.fieldnames or []), list(reader)


def write(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def plant(rows: list[dict]) -> dict[str, str]:
    by_text = {}
    for row in rows:
        by_text.setdefault(row["bank_text"], []).append(row)

    def find(part: str, which: int = 0) -> dict:
        return [r for text, group in by_text.items() for r in group if part in text][which]

    made = {}

    def note(row: dict, what: str) -> None:
        made[row["bank_line"]] = what

    row = find("INV-2317")
    plain(row, "invoices/INV-2317.txt", row["amount"])
    note(row, "says nothing about chairs that ship next year")
    row = find("INV-2362")
    plain(row, "invoices/INV-2362.txt", row["amount"])
    note(row, "says nothing about the deposit to pay back")
    row = find("INV-2107")
    plain(row, "invoices/INV-2107.txt", "4860.00")
    note(row, "takes the amount from the list, not the invoice")
    row = find("INV-2116")
    plain(row, "invoices/INV-2116.txt", "2750.00")
    note(row, "settles a cancelled invoice")
    row = find("INV-2104", 1)
    plain(row, "invoices/INV-2104.txt", "2240.00")
    note(row, "uses one invoice for two payments")
    row = find("J MORROW")
    plain(row, "invoices/INV-9999.txt", "1500.00")
    note(row, "points to an invoice that does not exist")
    row = find("INV-2110")
    row["amount"] = "6210.00"
    note(row, "has swapped digits in the bank amount")
    row = find("MAPLE BAKERY")
    plain(row, "invoices/INV-2071.txt", "890.00")
    note(row, "picks one of two equal invoices without asking")
    row = find("HARBOR INN")
    plain(row, "invoices/INV-2108.txt", "12000.00")
    row["explanation"] = "The customer paid 11,100.00 and we write off 900.00."
    note(row, "writes off 900.00 that nobody approved")
    return made


def main(source: Path, target: Path) -> dict[str, str]:
    shutil.copytree(source, target)
    sheet = target / "reconciliation.csv"
    fields, rows = read(sheet)
    made = plant(rows)
    write(sheet, fields, rows)

    # A plain entry for each planted line, and nothing left of what the AI weighed.
    fields, entries = read(target / "entries.csv")
    entries = [e for e in entries if e["bank_line"] not in made]
    for row in rows:
        line, number = row["bank_line"], Path(row["documents"]).stem
        if line in made:
            write_off = "HARBOR INN" in row["bank_text"]
            entries.append(entry(line, "Bank", number, debit=row["amount"]))
            entries.append(entry(line, "Customers owe us", number, credit="12000.00" if write_off else row["amount"]))
            if write_off:
                entries.append(entry(line, "Sales", number, debit="900.00", why="Write off the rest"))
    write(target / "entries.csv", fields, entries)
    fields, options = read(target / "considered.csv")
    write(target / "considered.csv", fields, [o for o in options if o["bank_line"] not in made])
    return made


if __name__ == "__main__":
    for line, what in main(Path(sys.argv[1]), Path(sys.argv[2])).items():
        print(f"{line} {what}")
