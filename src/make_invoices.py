"""Make synthetic CRO invoices (PDF) to email to the agent for the demo.

Two come from Kestrelmont Clinical Research (fictional) under PO-7101, and use
the numbers in the synthetic contract pack (MSA-HRT-KCR-2025, SOW-HRT2041-KCR-01,
CO-KCR-01..03). One comes from Velorin Clinical Sciences (fictional) under
PO-7201 (MSA-HRT-VCS-2025, SOW-HRT3180-VCS-01):

  KCR-INV-2026-1187  clean: SOW milestone M5 + November pass-through costs.
                     Every line matches an executed contract. Expect: VERIFIED.
  KCR-INV-2026-1204  planted issues: bills IDMC work under CO-KCR-03, which is an
                     unsigned draft (MSA 6.4, 6.5), and adds a 5% handling fee on
                     travel (MSA 7.2). Expect: NOT VERIFIED, pay only the courier line.
  VCS-INV-2026-0412  clean: SOW task A6, 10 site initiation visits at the
                     contracted 2,628.00 each, Net 60 per MSA 8.2. Expect: VERIFIED.

    python src/make_invoices.py            # writes invoices/*.pdf
"""
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "invoices"

KESTRELMONT = {
    "name": "Kestrelmont Clinical Research, Inc.",
    "address": ["4800 Meridian Park Boulevard, Building C", "Durham, NC 27713, USA"],
    "tax_id": "Tax ID: 00-0000000 (synthetic)",
    "email": "ar@kestrelmont.example",
}
VELORIN = {
    "name": "Velorin Clinical Sciences Ltd.",
    "address": ["Block 3, Kilbarrack Business Campus", "Dublin 5, D05 X2Y7, Ireland"],
    "tax_id": "VAT No: IE0000000X (synthetic)",
    "email": "ar@velorin.example",
}
KCR_STUDY = {"po": "PO-7101", "sow": "SOW-HRT2041-KCR-01", "protocol": "HRT-2041-201", "terms": "Net 45 days"}
VCS_STUDY = {"po": "PO-7201", "sow": "SOW-HRT3180-VCS-01", "protocol": "HRT-3180-301", "terms": "Net 60 days"}
KCR_NOTES = [
    "Service fees are invoiced on milestones per SOW Section 7; pass-through costs monthly in arrears at actual cost.",
    "Receipts for each pass-through item of USD 75 or more are attached in the supporting listing (not reproduced).",
    "Remit to: First Synthetic Bank, Account 000000000 (synthetic), Routing 000000000 (synthetic).",
    "Questions: ar@kestrelmont.example, quoting the invoice number.",
]
VCS_NOTES = [
    "Task A6 (SOW Section 6.1): site initiation visits completed in November 2026, billed at the contracted unit cost.",
    "Visit list (10 sites, with SIV dates and visit report IDs) attached in the supporting listing (not reproduced).",
    "VAT reverse charge: services to a non-EU sponsor, no Irish VAT charged (MSA 7.5).",
    "Remit to: Second Synthetic Bank, IBAN IE00 SYNT 0000 0000 0000 00 (synthetic). Questions: ar@velorin.example.",
]
BILL_TO = ["Halvorsen Ridge Therapeutics, Inc.", "Attn: Accounts Payable / Clinical Outsourcing",
           "1200 Harbor Point Drive, Suite 500", "Boston, MA 02210, USA"]

INVOICES = [
    {
        "file": "KCR-INV-2026-1187_Kestrelmont_PO-7101.pdf",
        "vendor": KESTRELMONT, "study": KCR_STUDY, "notes": KCR_NOTES,
        "number": "KCR-INV-2026-1187",
        "date": "1 December 2026",
        "due": "15 January 2027",
        "period": "November 2026",
        "co_refs": "CO-KCR-01, CO-KCR-02",
        "lines": [
            # code, description, reference, qty, unit price
            ("M5", "Milestone M5: Last patient in (27 Nov 26)", "SOW-HRT2041-KCR-01", 1, 423966.00),
            ("P4", "Monitoring travel, 16 visits (actuals)", "SOW-HRT2041-KCR-01", 16, 1121.03),
            ("P5", "Courier and shipping, Nov 2026 (actuals)", "SOW-HRT2041-KCR-01", 1, 862.15),
            ("Q2", "PK sample kit shipping, 9 pts (actuals)", "CO-KCR-02", 9, 95.00),
        ],
    },
    {
        "file": "KCR-INV-2026-1204_Kestrelmont_PO-7101.pdf",
        "vendor": KESTRELMONT, "study": KCR_STUDY, "notes": KCR_NOTES,
        "number": "KCR-INV-2026-1204",
        "date": "3 December 2026",
        "due": "17 January 2027",
        "period": "November 2026",
        "co_refs": "CO-KCR-03",
        "lines": [
            ("N1-N3", "IDMC support, 50% on CO execution", "CO-KCR-03", 0.5, 84310.00),
            ("P4", "Monitoring travel, 9 visits (actuals)", "SOW-HRT2041-KCR-01", 9, 1093.62),
            ("ADM", "Travel admin and handling fee (5%)", "SOW-HRT2041-KCR-01", 1, 492.13),
            ("P5", "Courier and shipping, Nov 2026 (actuals)", "SOW-HRT2041-KCR-01", 1, 884.30),
        ],
    },
    {
        "file": "VCS-INV-2026-0412_Velorin_PO-7201.pdf",
        "vendor": VELORIN, "study": VCS_STUDY, "notes": VCS_NOTES,
        "number": "VCS-INV-2026-0412",
        "date": "4 December 2026",
        "due": "2 February 2027",
        "period": "November 2026",
        "co_refs": "None",
        "lines": [
            ("A6", "Site initiation visits, 10 sites (Nov 2026)", "SOW-HRT3180-VCS-01", 10, 2628.00),
        ],
    },
]


def money(x: float) -> str:
    return f"{x:,.2f}"


def draw(inv: dict, path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=letter)
    c.setTitle(f"Invoice {inv['number']} (synthetic)")
    w, h = letter
    VENDOR, study = inv["vendor"], inv["study"]
    left, right = 18 * mm, w - 18 * mm
    navy = colors.HexColor("#1f3a5f")

    # Letterhead
    c.setFillColor(navy)
    c.rect(0, h - 30 * mm, w, 30 * mm, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 17)
    c.drawString(left, h - 15 * mm, VENDOR["name"])
    c.setFont("Helvetica", 9)
    c.drawString(left, h - 21 * mm, "  |  ".join(VENDOR["address"]))
    c.drawString(left, h - 26 * mm, f"{VENDOR['email']}  |  {VENDOR['tax_id']}")
    c.setFont("Helvetica-Bold", 22)
    c.drawRightString(right, h - 17 * mm, "INVOICE")

    # Invoice facts (label: value lines; the agent's parser reads these)
    y = h - 42 * mm
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(left, y, "Bill to")
    c.setFont("Helvetica", 10)
    for i, line in enumerate(BILL_TO):
        c.drawString(left, y - (i + 1) * 5 * mm, line)

    facts = [
        ("Invoice number", inv["number"]),
        ("Invoice date", inv["date"]),
        ("Service period", inv["period"]),
        ("Sponsor PO number", study["po"]),
        ("SOW / Work Order", study["sow"]),
        ("Change Order(s)", inv["co_refs"]),
        ("Protocol", study["protocol"]),
        ("Payment terms", study["terms"]),
        ("Due date", inv["due"]),
        ("Currency", "USD"),
    ]
    fx = w / 2 + 10 * mm
    for i, (k, v) in enumerate(facts):
        c.setFont("Helvetica-Bold", 9)
        c.drawString(fx, y - i * 5 * mm, f"{k}:")
        c.setFont("Helvetica", 9)
        c.drawString(fx + 36 * mm, y - i * 5 * mm, v)

    # Line items
    y = h - 100 * mm
    cols = [left, left + 16 * mm, left + 90 * mm, left + 124 * mm, left + 134 * mm, right]
    c.setFillColor(colors.HexColor("#e8eef5"))
    c.rect(left, y - 2 * mm, right - left, 7 * mm, stroke=0, fill=1)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 9)
    for x, label in zip(cols[:3], ["Code", "Description", "Reference"]):
        c.drawString(x + 1 * mm, y, label)
    c.drawRightString(cols[4] - 1 * mm, y, "Qty")
    c.drawRightString(left + 158 * mm, y, "Unit price")
    c.drawRightString(cols[5] - 1 * mm, y, "Amount")

    c.setFont("Helvetica", 8.5)
    subtotal = 0.0
    for code, desc, ref, qty, unit in inv["lines"]:
        y -= 8 * mm
        amount = round(qty * unit, 2)
        subtotal += amount
        c.drawString(cols[0] + 1 * mm, y, code)
        c.drawString(cols[1] + 1 * mm, y, desc)
        c.drawString(cols[2] + 1 * mm, y, ref)
        c.drawRightString(cols[4] - 1 * mm, y, f"{qty:g}")
        c.drawRightString(left + 158 * mm, y, money(unit))
        c.drawRightString(cols[5] - 1 * mm, y, money(amount))
        c.setStrokeColor(colors.HexColor("#d0d7e0"))
        c.line(left, y - 3 * mm, right, y - 3 * mm)

    y -= 12 * mm
    for label, val, bold in [("Subtotal", subtotal, False), ("Tax (not applicable)", 0.0, False),
                             ("Total due (USD)", subtotal, True)]:
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 10 if bold else 9)
        c.drawRightString(cols[5] - 32 * mm, y, f"{label}:")
        c.drawRightString(cols[5] - 1 * mm, y, money(val))
        y -= 6 * mm

    # Notes and remittance
    y -= 6 * mm
    c.setFont("Helvetica-Bold", 9)
    c.drawString(left, y, "Notes")
    c.setFont("Helvetica", 8.5)
    notes = inv["notes"]
    for i, n in enumerate(notes):
        c.drawString(left, y - (i + 1) * 4.5 * mm, n)

    # Synthetic footer on every page
    c.setFont("Helvetica-Oblique", 8)
    c.setFillColor(colors.HexColor("#b00020"))
    c.drawCentredString(w / 2, 12 * mm, "SYNTHETIC INVOICE FOR DEMONSTRATION ONLY. Fictional companies, "
                                        "people and figures. Not a request for payment.")
    c.save()


def main() -> list[Path]:
    OUT.mkdir(exist_ok=True)
    paths = []
    for inv in INVOICES:
        p = OUT / inv["file"]
        draw(inv, p)
        total = sum(round(q * u, 2) for _, _, _, q, u in inv["lines"])
        print(f"{p.relative_to(ROOT)}  total USD {total:,.2f}")
        paths.append(p)
    return paths


if __name__ == "__main__":
    main()
