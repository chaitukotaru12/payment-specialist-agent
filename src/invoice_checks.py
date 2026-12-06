"""Check one invoice against the contracts folder and decide what to tell you.

Every check is a plain rule taken from the contracts, and every finding quotes
the clause it relies on, pulled from your contract files (not written here):

  Header   PO exists and belongs to an executed SOW (MSA 8.2), vendor matches,
           SOW matches the PO, payment terms match the MSA, not a duplicate.
  Lines    the referenced SOW / change order is in the folder and executed
           (MSA 6.4, 6.5); milestone amounts match the SOW payment schedule;
           task and pass-through codes exist in that document; unit prices do
           not exceed the contracted unit cost; no fees on pass-throughs (MSA 7.2).
  Maths    qty x unit price = amount; lines add up to the total.

The result is a recommendation for a human. The agent never pays anything.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from contract_library import Contract, ContractLibrary
from invoice_reader import Invoice, InvoiceLine

TOL = 0.011  # one cent, for rounding

FEE_WORDS = re.compile(r"\b(handling|management fee|admin(istration|istrative)?|mark-?up|surcharge)\b", re.I)


@dataclass
class Finding:
    severity: str      # "issue" (blocks approval) or "note" (for your information)
    message: str
    citations: list[tuple[str, str]] = field(default_factory=list)  # (where, quoted text)


@dataclass
class LineResult:
    line: InvoiceLine
    status: str = "OK"          # OK | DISPUTE
    payable: float = 0.0
    basis: str = ""             # the contract line that supports it
    findings: list[Finding] = field(default_factory=list)


@dataclass
class Review:
    invoice: Invoice
    verdict: str = ""           # VERIFIED | NOT VERIFIED | RETURN UNPAID
    header: list[Finding] = field(default_factory=list)
    lines: list[LineResult] = field(default_factory=list)
    payable: float = 0.0
    disputed: float = 0.0
    vendor_msa: str = ""
    dispute_deadline: str = ""

    @property
    def issues(self) -> list[Finding]:
        out = [f for f in self.header if f.severity == "issue"]
        for lr in self.lines:
            out += [f for f in lr.findings if f.severity == "issue"]
        return out


def _clause(msa: Contract | None, section: str) -> tuple[str, str] | None:
    if msa and section in msa.clauses:
        return (msa.cite(section), msa.clauses[section])
    return None


def _cites(msa: Contract | None, *sections: str) -> list[tuple[str, str]]:
    return [c for c in (_clause(msa, s) for s in sections) if c]


def _codes(code: str) -> list[str]:
    """'N1-N3' -> ['N1', 'N2', 'N3']; 'P4' -> ['P4']."""
    m = re.fullmatch(r"([A-Z]+)(\d+)-(?:[A-Z]+)?(\d+)", code)
    if m:
        return [f"{m.group(1)}{i}" for i in range(int(m.group(2)), int(m.group(3)) + 1)]
    return [code]


def review_invoice(inv: Invoice, lib: ContractLibrary, already_seen: set[str] | None = None) -> Review:
    r = Review(invoice=inv)
    sow = lib.sow_for_po(inv.po) if inv.po else None
    msa = lib.msa_for(sow) if sow else None
    r.vendor_msa = msa.doc_no if msa else ""
    if msa and "8.3" in msa.clauses:
        m = re.search(r"within ([\w ()]+?business days)", msa.clauses["8.3"])
        r.dispute_deadline = m.group(1) if m else ""

    # ---------------- header checks
    if inv.missing:
        r.header.append(Finding("issue", "Could not read from the invoice: " + ", ".join(inv.missing)
                                + ". Check the PDF by hand."))
    if already_seen and inv.number and inv.number in already_seen:
        r.header.append(Finding("issue", f"Invoice number {inv.number} was already processed. "
                                         "Possible duplicate: do not pay twice."))
    if not sow:
        # Without a valid PO we cannot even find the right MSA; quote any MSA's 8.2
        any_msa = next((c for c in lib.docs.values() if c.doc_type == "MSA"), None)
        r.header.append(Finding("issue", f"PO {inv.po or '(none)'} does not match any executed SOW in the "
                                         "contracts folder. Invoices without a valid PO are returned unpaid.",
                                _cites(any_msa, "8.2")))
        r.verdict = "RETURN UNPAID"
        r.disputed = inv.total or 0.0
        return r
    if not sow.executed:
        r.header.append(Finding("issue", f"{sow.doc_no} is not executed ({sow.status_note}).",
                                _cites(msa, "6.4")))
    vendor_key = sow.vendor.split(",")[0].split()[0].lower() if sow.vendor else ""
    if vendor_key and vendor_key not in inv.vendor.lower():
        r.header.append(Finding("issue", f"Invoice is from '{inv.vendor}', but {inv.po} was issued to "
                                         f"{sow.vendor}. Possible wrong or fraudulent vendor."))
    else:
        r.header.append(Finding("note", f"Vendor matches {inv.po} ({sow.vendor})."))
    if inv.sow and inv.sow != sow.doc_no:
        r.header.append(Finding("issue", f"Invoice quotes {inv.sow}, but {inv.po} belongs to {sow.doc_no}."))
    if not inv.sow:
        r.header.append(Finding("issue", "Invoice does not quote the SOW / Work Order number.",
                                _cites(msa, "8.1")))
    if msa and msa.payment_days and inv.payment_days and inv.payment_days != msa.payment_days:
        r.header.append(Finding("note", f"Invoice states {inv.payment_days} days; {msa.doc_no} says "
                                        f"{msa.payment_days} days from receipt of a correct invoice. "
                                        "The contract terms apply.", _cites(msa, "8.2")))
    for co_no in inv.change_orders:
        co = lib.get(co_no)
        if co is None:
            r.header.append(Finding("issue", f"{co_no} is quoted on the invoice but is not in the contracts folder."))

    # ---------------- line checks
    for line in inv.lines:
        lr = LineResult(line=line)
        r.lines.append(lr)
        doc = lib.get(line.reference)
        if abs(line.qty * line.unit_price - line.amount) > max(TOL, 0.005 * line.qty):
            lr.findings.append(Finding("issue", f"Arithmetic: {line.qty:g} x {line.unit_price:,.2f} is "
                                                f"{line.qty * line.unit_price:,.2f}, not {line.amount:,.2f}."))
        if doc is None:
            lr.findings.append(Finding("issue", f"{line.reference} is not in the contracts folder, so nothing "
                                                "supports this charge."))
        elif doc.po and doc.po != inv.po:
            lr.findings.append(Finding("issue", f"{doc.doc_no} belongs to {doc.po}, not {inv.po}."))
        elif not doc.executed:
            cites = _cites(msa, "6.4")
            started_early = re.search(r"commenced[^.]*?on (\d{1,2} \w+ \d{4})", doc.text)
            msg = (f"{doc.doc_no} is NOT executed ({doc.status_note}). A draft or partly signed change "
                   "order has no effect and does not authorise the vendor to invoice.")
            if started_early:
                msg += (f" The document says work started on {started_early.group(1)}, before execution; "
                        "that work is at the vendor's risk and not payable.")
                cites += _cites(msa, "6.5")
            lr.findings.append(Finding("issue", msg, cites))
        else:
            _check_line_against(lr, doc, msa)

        if FEE_WORDS.search(line.description) and not any(
                line.code in (d.service_lines or {}) for d in [doc] if d):
            lr.findings.append(Finding("issue", f"'{line.description}' is a fee charged on pass-through "
                                                "costs. Pass-throughs are reimbursed at actual cost with no "
                                                "handling, management or administrative fee.",
                                       _cites(msa, "7.2")))

        if any(f.severity == "issue" for f in lr.findings):
            lr.status, lr.payable = "DISPUTE", 0.0
        else:
            lr.payable = line.amount
        r.payable += lr.payable

    # ---------------- totals
    line_sum = round(sum(ln.amount for ln in inv.lines), 2)
    if inv.total is not None and abs(line_sum - inv.total) > TOL:
        r.header.append(Finding("issue", f"Lines add up to {line_sum:,.2f} but the invoice total is "
                                         f"{inv.total:,.2f}."))
    # A problem with the invoice as a whole (duplicate, wrong vendor or SOW, unreadable, totals)
    # puts every line on hold until it is resolved
    if any(f.severity == "issue" for f in r.header):
        for lr in r.lines:
            if lr.status == "OK":
                lr.status, lr.payable = "HOLD", 0.0
        r.payable = 0.0
    r.payable = round(r.payable, 2)
    r.disputed = round((inv.total if inv.total is not None else line_sum) - r.payable, 2)
    r.verdict = "VERIFIED" if not r.issues else "NOT VERIFIED"
    return r


def _check_line_against(lr: LineResult, doc: Contract, msa: Contract | None) -> None:
    line = lr.line
    codes = _codes(line.code)
    if line.code.startswith("M") and line.code in doc.milestones:
        ms = doc.milestones[line.code]
        lr.basis = f"{doc.doc_no} payment schedule {line.code} ({ms['desc']}, {ms['pct']}%): {ms['amount']:,.2f}"
        if abs(line.amount - ms["amount"]) > TOL:
            lr.findings.append(Finding("issue", f"Milestone {line.code} is {ms['amount']:,.2f} in "
                                                f"{doc.doc_no}, invoiced at {line.amount:,.2f}."))
        lr.findings.append(Finding("note", f"Confirm milestone '{ms['desc']}' was actually achieved "
                                           "(the agent cannot see CTMS data).", _cites(msa, "8.4")))
        return
    if all(c in doc.pass_through for c in codes):
        budget = sum(doc.pass_through[c]["unit_cost"] for c in codes)
        pt = doc.pass_through[codes[0]]
        lr.basis = f"{doc.doc_no} pass-through {line.code} ({pt['desc']}): budget {budget:,.2f} per unit"
        if line.unit_price - budget > TOL:
            lr.findings.append(Finding("issue", f"Actual cost {line.unit_price:,.2f} per unit is above the "
                                                f"budgeted {budget:,.2f} in {doc.doc_no}. Ask for receipts "
                                                "and a change order.", _cites(msa, "7.2")))
        else:
            lr.findings.append(Finding("note", "Pass-through at actual cost within budget. Receipts for items "
                                               "of USD 75 or more must be on file.", _cites(msa, "7.2")))
        return
    if all(c in doc.service_lines for c in codes):
        unit_cost = sum(doc.service_lines[c]["unit_cost"] for c in codes)
        lr.basis = f"{doc.doc_no} task {line.code}: unit cost {unit_cost:,.2f}"
        if line.unit_price - unit_cost > TOL:
            lr.findings.append(Finding("issue", f"Unit price {line.unit_price:,.2f} is above the contracted "
                                                f"unit cost {unit_cost:,.2f} in {doc.doc_no}.",
                                       _cites(msa, "6.3")))
        return
    lr.findings.append(Finding("issue", f"Code {line.code} is not a task, pass-through or milestone in "
                                        f"{doc.doc_no}, so nothing in the contract supports it."))
