"""Turn an invoice (PDF or Word .docx) into structured fields: number, date, vendor, PO, SOW,
change orders, payment terms and line items.

The parser reads the common "Label: value" header and a line-item table
(Code | Description | Reference | Qty | Unit price | Amount). That covers the
demo invoices. A vendor's own layout may differ: anything the parser cannot
find is reported as missing, and the notification says so, instead of guessing.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

MONEY = r"-?[\d,]+\.\d\d"


def _num(x: str) -> float:
    return float(x.replace(",", ""))


@dataclass
class InvoiceLine:
    code: str
    description: str
    reference: str
    qty: float
    unit_price: float
    amount: float


@dataclass
class Invoice:
    source: str
    text: str
    number: str = ""
    date: str = ""
    vendor: str = ""
    po: str = ""
    sow: str = ""
    change_orders: list[str] = field(default_factory=list)
    payment_days: int | None = None
    currency: str = ""
    subtotal: float | None = None
    total: float | None = None
    lines: list[InvoiceLine] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        d = asdict(self)
        d.pop("text")
        return d


def pdf_text(path: Path) -> str:
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def attachment_text(path: Path) -> str:
    """Text of an invoice attachment: PDF or Word (.docx)."""
    path = Path(path)
    if path.suffix.lower() == ".docx":
        from contract_library import read_docx
        return read_docx(path)
    return pdf_text(path)


def _field(text: str, *labels: str) -> str:
    for label in labels:
        m = re.search(rf"{label}\s*:?\s*([^\n]+?)\s*$", text, re.I | re.M)
        if m:
            return m.group(1).strip()
    return ""


def parse_invoice_text(text: str, source: str = "") -> Invoice:
    inv = Invoice(source=source, text=text)
    inv.number = _field(text, r"Invoice (?:number|no\.?|#)")
    inv.date = _field(text, r"Invoice date")
    inv.currency = _field(text, r"Currency")
    m = re.search(r"\b(PO-\d+)\b", _field(text, r"(?:Sponsor )?PO (?:number|no\.?)") or text)
    inv.po = m.group(1) if m else ""
    m = re.search(r"\b(SOW-[A-Z0-9-]+)\b", _field(text, r"SOW / Work Order", r"SOW") or text)
    inv.sow = m.group(1) if m else ""
    inv.change_orders = sorted(set(re.findall(r"\b(CO-[A-Z0-9]+-\d+)\b",
                                              _field(text, r"Change Order\(s\)", r"Change Orders?"))))
    m = re.search(r"(?:Net|within)\s*(\d+)\s*days", _field(text, r"Payment terms"), re.I)
    inv.payment_days = int(m.group(1)) if m else None
    # Vendor: the first line of the letterhead, before any "INVOICE" word
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    inv.vendor = re.sub(r"\s*\bINVOICE\b\s*", "", first).strip()

    for line in text.splitlines():
        m = re.match(rf"^([A-Z]{{1,4}}\d*(?:-[A-Z]?\d+)?)\s+(.+?)\s+((?:SOW|CO|MSA)-[A-Z0-9-]+)\s+"
                     rf"([\d.]+)\s+({MONEY})\s+({MONEY})\s*$", line.strip())
        if m:
            inv.lines.append(InvoiceLine(m.group(1), m.group(2), m.group(3), float(m.group(4)),
                                         _num(m.group(5)), _num(m.group(6))))
    m = re.search(rf"Subtotal:?\s*({MONEY})", text)
    inv.subtotal = _num(m.group(1)) if m else None
    m = re.search(rf"Total (?:due|amount)[^\n\d-]*({MONEY})", text, re.I)
    inv.total = _num(m.group(1)) if m else None

    for name in ["number", "date", "vendor", "po", "total"]:
        if not getattr(inv, name):
            inv.missing.append(name)
    if not inv.lines:
        inv.missing.append("line items")
    return inv


def read_invoice(path: Path) -> Invoice:
    return parse_invoice_text(attachment_text(path), Path(path).name)


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(read_invoice(Path(sys.argv[1])).as_dict(), indent=2))
