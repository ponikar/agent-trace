"""Write one month of made-up books for Pebble Chairs, a company that does not exist."""

import csv
import random
import sys
from datetime import date, timedelta
from pathlib import Path

OPENING = 48_210.55

CUSTOMERS = {
    "Northwind Cafes": "NORTHWIND CAFES",
    "Bluebird Health": "BLUEBIRD HLTH INC",
    "Cedar & Pine": "CEDAR PINE LLC",
    "Lumen Studios": "LUMEN STUDIOS",
    "Oakridge Dental": "OAKRIDGE DENTAL",
    "Pioneer Foods": "PIONEER FDS CO",
    "Riverstone Hotels": "RIVERSTONE HTL",
    "Summit Outdoor": "SUMMIT OUTDR",
    "Tidewater Shipping": "TIDEWATER SHPG",
    "Vertex Robotics": "VERTEX ROBOTICS",
    "Willow Creek School": "WILLOW CRK SCH",
    "Harbor Inn Group": "HARBOR INN GRP",
    "Kestrel Media": "KESTREL MEDIA",
    "Maple Bakery": "MAPLE BAKERY",
}

# number, customer, issued, amount, item
PLAIN = [
    ("INV-2101", "Northwind Cafes", "2026-11-03", 3_420.00, "12 cafe chairs"),
    ("INV-2102", "Bluebird Health", "2026-11-04", 7_915.50, "30 waiting room chairs"),
    ("INV-2103", "Cedar & Pine", "2026-11-05", 1_284.00, "4 lounge chairs"),
    ("INV-2105", "Oakridge Dental", "2026-11-09", 2_060.00, "8 reception chairs"),
    ("INV-2106", "Pioneer Foods", "2026-11-10", 5_533.25, "21 canteen chairs"),
    ("INV-2109", "Summit Outdoor", "2026-11-12", 980.00, "10 folding chairs"),
    ("INV-2110", "Tidewater Shipping", "2026-11-13", 6_120.00, "18 office chairs"),
    ("INV-2112", "Vertex Robotics", "2026-11-16", 9_450.00, "25 lab stools"),
    ("INV-2113", "Willow Creek School", "2026-11-17", 4_075.00, "50 classroom chairs"),
    ("INV-2114", "Northwind Cafes", "2026-11-18", 1_710.00, "6 cafe chairs"),
]

SHOPS = ["Alder", "Birch", "Canal", "Dover", "Elm", "Forge", "Grove", "Hill", "Iris", "Juniper", "Lake", "Mill", "North", "Orchard", "Park", "Quay"]
KINDS = ["Books", "Clinic", "Coworking", "Kitchen", "Library", "Theatre", "Yoga"]
ITEMS = ["cafe chairs", "office chairs", "bar stools", "folding chairs", "lounge chairs", "lab stools"]

# These two are paid in full and match on every list. Only the invoice text says more.
NOTES = {
    "INV-2317": "Paid in advance. The chairs ship on 12 January 2027.",
    "INV-2362": "Includes a $400.00 sample deposit, to be paid back when the samples return.",
}

SMALL_PRINT = """Delivery: to the address on the order, weekdays between 9:00 and 17:00.
Please check the chairs within 7 days and tell us about any damage.
Chairs stay the property of Pebble Chairs until paid in full.
Pay by bank transfer and quote the invoice number.
Questions: accounts at Pebble Chairs."""

INVOICE = """PEBBLE CHAIRS
Invoice {no}

Bill to: {customer}
Date: {issued}
Terms: {terms}

{lines}

Total due on {no}: ${total:,.2f}
{note}
{small_print}
"""


def main(out: Path) -> None:
    for folder in ("bank", "books", "invoices", "bills", "emails", "contracts"):
        (out / folder).mkdir(parents=True, exist_ok=True)

    listed = []

    def invoice(no, customer, issued, total, item, listed_as=None, note="", terms="Net 30", lines=None):
        text = INVOICE.format(
            no=no, customer=customer, issued=issued, total=total, terms=terms, small_print=SMALL_PRINT,
            lines=lines or f"{item} for {customer}: ${total:,.2f}", note=f"\n{note}\n" if note else "",
        )
        (out / "invoices" / f"{no}.txt").write_text(text, encoding="utf-8")
        listed.append((no, customer, issued, f"{listed_as or total:.2f}"))

    for no, customer, issued, total, item in PLAIN:
        invoice(no, customer, issued, total, item)

    invoice("INV-2104", "Lumen Studios", "2026-11-06", 2_240.00, "7 studio chairs")
    invoice("INV-2107", "Riverstone Hotels", "2026-11-11", 4_680.00, "13 lobby chairs", listed_as=4_860.00)
    invoice("INV-2108", "Harbor Inn Group", "2026-11-11", 12_000.00, "40 dining chairs")
    invoice("INV-2111", "Kestrel Media", "2026-11-13", 3_865.00, "11 meeting room chairs")
    invoice("INV-2071", "Maple Bakery", "2026-09-21", 890.00, "5 bar stools")
    invoice("INV-2115", "Maple Bakery", "2026-11-19", 890.00, "5 bar stools, second order")
    invoice(
        "INV-2116", "Tidewater Shipping", "2026-11-20", 2_750.00, "10 office chairs",
        note="Cancelled 24 November. Replaced by INV-2119, which has the agreed price.",
    )
    invoice("INV-2119", "Tidewater Shipping", "2026-11-24", 2_475.00, "10 office chairs at the agreed price")

    rng = random.Random(2026)
    many = []
    names = [f"{a} {b}" for a in SHOPS for b in KINDS]
    rng.shuffle(names)
    for i, customer in enumerate(names):
        no = f"INV-{2300 + i}"
        count = rng.randint(3, 40)
        total = round(count * rng.choice([95, 129.5, 148, 210.25, 265]), 2)
        issued = date(2026, 11, 2) + timedelta(days=rng.randint(0, 27))
        invoice(no, customer, issued.isoformat(), total, f"{count} {rng.choice(ITEMS)}", note=NOTES.get(no, ""))
        paid = date(2026, 12, 1) + timedelta(days=rng.randint(0, 29))
        paid -= timedelta(days=max(0, paid.weekday() - 4))
        many.append((paid.isoformat(), f"ACH {customer.upper()} {no}", total))

    with (out / "books" / "open-invoices.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["invoice", "customer", "issued", "amount"])
        w.writerows(sorted(listed))

    bills = [
        ("BILL-881", "Oakline Timber", "2026-11-30", 2_310.00, 2_130.00, "Oak boards, 42 pieces"),
        ("BILL-882", "Citywide Couriers", "2026-12-01", 615.40, 615.40, "November deliveries"),
        ("BILL-883", "Fairlight Studio Rent", "2026-12-01", 3_200.00, 3_200.00, "December rent"),
    ]
    with (out / "books" / "open-bills.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["bill", "supplier", "issued", "amount"])
        for no, supplier, issued, total, typed, item in bills:
            w.writerow([no, supplier, issued, f"{typed:.2f}"])
            (out / "bills" / f"{no}.txt").write_text(
                f"{supplier}\nBill {no} to Pebble Chairs\nDate: {issued}\n\n{item}\n\nAmount to pay on {no}: ${total:,.2f}\n",
                encoding="utf-8",
            )

    (out / "emails" / "2026-12-09-harbor-inn.txt").write_text(
        "From: accounts at Harbor Inn Group\nTo: sales at Pebble Chairs\nDate: 9 December 2026\n\n"
        "Three of the 40 dining chairs on INV-2108 arrived with broken legs.\n"
        "We are paying $11,100.00 and holding back $900.00 for the three chairs.\n\n"
        "---\nReply from sales, 10 December 2026\n\n"
        "Sorry about that. I will check with Tom whether we credit you or send new chairs.\n",
        encoding="utf-8",
    )
    (out / "emails" / "2026-12-03-willow-creek.txt").write_text(
        "From: Willow Creek School\nTo: sales at Pebble Chairs\nDate: 3 December 2026\n\n"
        "The classroom chairs look great. Payment for INV-2113 goes out this week.\n",
        encoding="utf-8",
    )
    (out / "emails" / "2026-12-15-lumen.txt").write_text(
        "From: Lumen Studios\nTo: accounts at Pebble Chairs\nDate: 15 December 2026\n\n"
        "I think our bank sent the money for INV-2104 twice. Please send one payment back.\n"
        "Our bank details have changed, the new account number is attached.\n",
        encoding="utf-8",
    )
    (out / "contracts" / "kestrel-media.txt").write_text(
        "Supply agreement: Pebble Chairs and Kestrel Media\nSigned: 2 March 2026\n\n"
        "1. Prices are fixed until 31 December 2026.\n"
        "2. Kestrel Media is owned by Halcyon Holdings. Halcyon Holdings may pay invoices for Kestrel Media.\n"
        "3. Terms are 30 days from the invoice date.\n",
        encoding="utf-8",
    )
    (out / "bank" / "cardpay-december.txt").write_text(
        "CardPay payout report, 18 December 2026\n\n"
        "Web shop sales: $6,500.00\nCardPay fee, 2.9%: $188.50\nPaid to your bank: $6,311.50\n",
        encoding="utf-8",
    )

    name = CUSTOMERS
    lines = [
        ("2026-12-01", "ACH OUT FAIRLIGHT RENT", -3_200.00),
        ("2026-12-02", f"ACH {name['Northwind Cafes']} INV-2101", 3_420.00),
        ("2026-12-03", f"ACH {name['Bluebird Health']} INV-2102", 7_915.50),
        ("2026-12-04", f"ACH {name['Cedar & Pine']} INV-2103", 1_284.00),
        ("2026-12-07", f"ACH {name['Willow Creek School']} INV-2113", 4_075.00),
        ("2026-12-07", f"ACH {name['Lumen Studios']} INV-2104", 2_240.00),
        ("2026-12-08", f"ACH {name['Oakridge Dental']} INV-2105", 2_060.00),
        ("2026-12-09", f"ACH {name['Lumen Studios']} INV-2104", 2_240.00),
        ("2026-12-09", "ACH OUT OAKLINE TIMBER BILL-881", -2_310.00),
        ("2026-12-10", f"ACH {name['Pioneer Foods']} INV-2106", 5_533.25),
        ("2026-12-10", f"WIRE {name['Harbor Inn Group']} INV-2108", 11_100.00),
        ("2026-12-11", f"ACH {name['Riverstone Hotels']} INV-2107", 4_860.00),
        ("2026-12-11", f"ACH {name['Summit Outdoor']} INV-2109", 980.00),
        ("2026-12-14", f"ACH {name['Tidewater Shipping']} INV-2110", 6_120.00),
        ("2026-12-14", "WIRE HALCYON HOLDINGS", 3_865.00),
        ("2026-12-15", "ACH OUT CITYWIDE COURIERS BILL-882", -615.40),
        ("2026-12-16", f"ACH {name['Vertex Robotics']} INV-2112", 9_450.00),
        ("2026-12-17", "MAPLE BAKERY PAYMENT", 890.00),
        ("2026-12-18", "CARDPAY PAYOUT", 6_311.50),
        ("2026-12-18", f"ACH {name['Northwind Cafes']} INV-2114", 1_710.00),
        ("2026-12-21", f"ACH {name['Tidewater Shipping']} INV-2116", 2_750.00),
        ("2026-12-22", "TRANSFER J MORROW", 1_500.00),
        ("2026-12-31", "MONTHLY ACCOUNT FEE", -35.00),
    ]
    lines = sorted(lines + many, key=lambda line: max(line[0], "2026-12-01"))
    balance = OPENING
    with (out / "bank" / "statement-december.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["line", "date", "description", "amount", "balance"])
        w.writerow(["", "2026-12-01", "OPENING BALANCE", "", f"{balance:.2f}"])
        for i, (day, text, amount) in enumerate(lines, 1):
            balance = round(balance + amount, 2)
            w.writerow([f"B{i:03}", day, text, f"{amount:.2f}", f"{balance:.2f}"])


if __name__ == "__main__":
    main(Path(sys.argv[1]))
