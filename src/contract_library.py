"""Read a folder of real-looking contract files (PDF, DOCX or Markdown) and make
them searchable and checkable.

This is what lets the agent work on *your* contracts folder (for example the
synthetic CRO pack you saved on your desktop) instead of only the demo
contracts in contracts/. For each file it works out:

  - what it is (MSA, SOW or Change Order) and its number, vendor and PO
  - whether it is executed or a draft / unsigned
  - its numbered clauses (e.g. MSA 6.4), so a finding can quote the exact words
  - its budget tables: task codes with unit costs, pass-through codes, milestones

It also builds the same BM25 search index as rag.py, one chunk per clause, so
Claude can search the folder (RAG).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from rag import Chunk, ContractIndex

MONEY = r"-?[\d,]+\.\d\d"


def money(text: str) -> float:
    return float(text.replace(",", ""))


# ---------------------------------------------------------------- reading files

def read_pdf(path: Path) -> str:
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def read_docx(path: Path) -> str:
    """Paragraphs and table rows in document order; a table row becomes one line."""
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = docx.Document(str(path))
    lines = []
    for sec in doc.sections[:1]:
        lines += [p.text for p in sec.header.paragraphs]
    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            lines.append(Paragraph(child, doc).text)
        elif tag == "tbl":
            for row in Table(child, doc).rows:
                cells, seen = [], set()
                for cell in row.cells:  # a merged cell repeats; keep it once
                    if id(cell._tc) not in seen:
                        seen.add(id(cell._tc))
                        cells.append(cell.text)
                lines.append(" ".join(c for c in cells if c.strip()))
    return "\n".join(lines)


def read_any(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        text = read_pdf(path)
    elif suffix == ".docx":
        text = read_docx(path)
    else:
        text = path.read_text(encoding="utf-8", errors="replace")
    # Normalise spaces and tabs so "6.4  A Change" and "6.4 A Change" look the same
    return "\n".join(re.sub(r"[ \t ]+", " ", ln).strip() for ln in text.splitlines())


# ---------------------------------------------------------------- one contract

@dataclass
class Contract:
    doc_no: str
    doc_type: str                 # MSA | SOW | CO
    source: str                   # file name
    text: str
    vendor: str = ""              # e.g. "Kestrelmont Clinical Research, Inc."
    po: str = ""
    parent: str = ""              # SOW for a CO, MSA for a SOW
    executed: bool = True
    status_note: str = ""
    payment_days: int | None = None
    clauses: dict[str, str] = field(default_factory=dict)       # "6.4" -> text
    service_lines: dict[str, dict] = field(default_factory=dict)  # "A1" -> {...}
    pass_through: dict[str, dict] = field(default_factory=dict)   # "P4" -> {...}
    milestones: dict[str, dict] = field(default_factory=dict)     # "M5" -> {...}

    def cite(self, section: str) -> str:
        return f"{self.doc_no} Section {section}"


DOC_NO = re.compile(r"\b((?:MSA|SOW|CO)-[A-Z0-9]+(?:-[A-Z0-9]+)*)\b")


def identify(text: str, filename: str) -> tuple[str, str] | None:
    head = text[:1500]
    for pattern, kind in [(r"Change Order number (CO-[A-Z0-9-]+)", "CO"),
                          (r"SOW number (SOW-[A-Z0-9-]+)", "SOW"),
                          (r"Agreement No\.? (MSA-[A-Z0-9-]+)", "MSA")]:
        m = re.search(pattern, head)
        if m:
            return m.group(1), kind
    m = DOC_NO.search(filename.upper()) or DOC_NO.search(head)
    if m:
        no = m.group(1)
        return no, no.split("-")[0]
    return None


def parse_contract(path: Path) -> Contract | None:
    text = read_any(path)
    ident = identify(text, path.name)
    if not ident:
        return None
    doc_no, kind = ident
    c = Contract(doc_no=doc_no, doc_type=kind, source=path.name, text=text)

    m = re.search(r"\b(PO-\d+)\b", text)
    c.po = m.group(1) if m else ""
    m = re.search(r"Governing agreement (MSA-[A-Z0-9-]+)", text) or \
        re.search(r"SOW / Work Order (SOW-[A-Z0-9-]+)", text)
    if kind == "CO":
        m = re.search(r"SOW / Work Order (SOW-[A-Z0-9-]+)", text)
    c.parent = m.group(1) if m else ""
    m = re.search(r"^CRO (.+(?:Inc\.|Ltd\.|LLC|GmbH|plc))$", text, re.M)
    if m:
        c.vendor = m.group(1).strip()
    else:  # MSA: the party named just before ("CRO" ...)
        cro_at = text.find('("CRO"')
        parties = [p for p in re.finditer(r"^([A-Z][\w .,&-]+?(?:Inc\.|Ltd\.|LLC|GmbH|plc)), a",
                                          text, re.M) if 0 <= p.start() < cro_at]
        c.vendor = parties[-1].group(1).strip() if parties else ""

    # Executed or not: a draft banner, a "Status Draft" field or a blank signature date
    draft_banner = re.search(r"\bDRAFT\b|NOT EXECUTED|^Status Draft", text, re.M)
    blank_dates = len(re.findall(r"Date: _{4,}", text))
    if draft_banner or blank_dates:
        c.executed = False
        bits = []
        if draft_banner:
            bits.append("marked draft / not executed")
        if blank_dates:
            bits.append(f"{blank_dates} signature date(s) left blank")
        c.status_note = "; ".join(bits)
    else:
        c.status_note = "executed (signed by both parties)"

    m = re.search(r"within (\d+) days of receipt of a correct invoice", text)
    c.payment_days = int(m.group(1)) if m else None

    # Numbered clauses like "6.4 A Change Order takes effect..." (MSA), joined to the next clause
    for m in re.finditer(r"^(\d{1,2}\.\d{1,2}) (.+?)(?=^\d{1,2}\.\d{1,2} |^\d{1,2}\. [A-Z]|^Synthetic|\Z)",
                         text, re.M | re.S):
        c.clauses.setdefault(m.group(1), " ".join(m.group(2).split()))

    # Budget tables
    for line in text.splitlines():
        m = re.match(rf"^(M\d+) (.+?) (\d+)% ({MONEY})$", line)
        if m:
            c.milestones[m.group(1)] = {"desc": m.group(2), "pct": int(m.group(3)),
                                        "amount": money(m.group(4))}
            continue
        m = re.match(rf"^([PQ]\d+) (.+?) \+?(-?\d+) ({MONEY}) ({MONEY})$", line)
        if m:
            c.pass_through[m.group(1)] = {"desc": m.group(2), "units": int(m.group(3)),
                                          "unit_cost": money(m.group(4)), "total": money(m.group(5))}
            continue
        m = re.match(rf"^([A-FN]\d+) (.+?) \+?(-?\d+) .*?({MONEY}) ({MONEY})$", line)
        if m:
            c.service_lines[m.group(1)] = {"desc": m.group(2), "units": int(m.group(3)),
                                           "unit_cost": money(m.group(4)), "total": money(m.group(5))}
    return c


# ---------------------------------------------------------------- the library

class ContractLibrary:
    def __init__(self, folder: Path | str):
        self.folder = Path(folder)
        if not self.folder.is_dir():
            raise FileNotFoundError(f"Contracts folder not found: {self.folder}")
        self.docs: dict[str, Contract] = {}
        self.skipped: list[str] = []
        files = sorted(p for p in self.folder.rglob("*")
                       if p.suffix.lower() in {".pdf", ".docx", ".md"} and not p.name.startswith("~$"))
        # If the same document is saved as both PDF and DOCX, read the PDF (the signed copy)
        files.sort(key=lambda p: {".pdf": 0, ".docx": 1, ".md": 2}[p.suffix.lower()])
        for path in files:
            try:
                c = parse_contract(path)
            except Exception as exc:  # a broken file should not stop the agent
                self.skipped.append(f"{path.name} ({exc})")
                continue
            if c is None:
                self.skipped.append(f"{path.name} (not recognised as an MSA, SOW or CO)")
            elif c.doc_no not in self.docs:
                self.docs[c.doc_no] = c
        # Fill in a vendor on a CO from its SOW, and on a SOW from its MSA
        for c in self.docs.values():
            if not c.vendor:
                parent = self.docs.get(c.parent)
                c.vendor = parent.vendor if parent else ""
        self.index = ContractIndex(self._chunks()) if self.docs else None

    # --- lookups used by the checks
    def get(self, doc_no: str) -> Contract | None:
        return self.docs.get(doc_no.strip().upper())

    def sow_for_po(self, po: str) -> Contract | None:
        return next((c for c in self.docs.values() if c.doc_type == "SOW" and c.po == po), None)

    def msa_for(self, c: Contract | None) -> Contract | None:
        seen = 0
        while c is not None and c.doc_type != "MSA" and seen < 3:
            c = self.docs.get(c.parent)
            seen += 1
        return c if c is not None and c.doc_type == "MSA" else None

    def change_orders(self, sow_no: str) -> list[Contract]:
        return [c for c in self.docs.values() if c.doc_type == "CO" and c.parent == sow_no]

    def summary(self) -> str:
        rows = [f"{c.doc_no:<22} {c.doc_type:<4} {c.po or '-':<8} "
                f"{'executed' if c.executed else 'NOT EXECUTED':<13} {c.source}"
                for c in sorted(self.docs.values(), key=lambda c: c.doc_no)]
        return "\n".join(rows)

    # --- RAG
    def _chunks(self) -> list[Chunk]:
        chunks = []
        for c in self.docs.values():
            header = (f"# {c.doc_no} ({c.doc_type})\nVendor: {c.vendor}\nPO: {c.po or '-'}\n"
                      f"Status: {'EXECUTED' if c.executed else 'NOT EXECUTED: ' + c.status_note}")
            if c.clauses:
                for sec, body in c.clauses.items():
                    chunks.append(Chunk(c.source, c.doc_no, sec, f"{header}\n\n{sec} {body}"))
            # Budget pages and anything without numbered clauses: chunk by ~25 lines
            lines = [ln for ln in c.text.splitlines() if ln and not ln.startswith("Synthetic,")]
            for i in range(0, len(lines), 25):
                chunks.append(Chunk(c.source, c.doc_no, f"lines {i + 1}-{i + 25}",
                                    header + "\n\n" + "\n".join(lines[i:i + 25])))
        return chunks

    def search(self, query: str, k: int = 5) -> list[dict]:
        if not self.index:
            return []
        return [{"document": ch.title, "file": ch.source, "section": ch.section,
                 "score": round(s, 2), "text": ch.text} for s, ch in self.index.search(query, k)]


if __name__ == "__main__":
    import sys
    lib = ContractLibrary(sys.argv[1])
    print(lib.summary())
    for s in lib.skipped:
        print("skipped:", s)
