"""Write the notification email from a Review, and send it (or save it).

The email says, in plain words: verified and ready for your approval, or not
verified and why, with the contract clause quoted under each problem.
"""
from __future__ import annotations

import html
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from invoice_checks import Review

AGENT = "Payment Specialist Agent"


def subject(r: Review) -> str:
    inv = r.invoice
    amount = f"USD {inv.total:,.2f}" if inv.total is not None else "amount unreadable"
    if r.verdict == "VERIFIED":
        return f"[{AGENT}] VERIFIED, ready for your approval: {inv.number} from {inv.vendor} ({amount})"
    if r.verdict == "RETURN UNPAID":
        return f"[{AGENT}] RETURN UNPAID, no valid PO: {inv.number or inv.source} ({amount})"
    return f"[{AGENT}] NOT VERIFIED, action needed: {inv.number} from {inv.vendor} ({amount})"


def body_text(r: Review, analyst_note: str = "") -> str:
    inv = r.invoice
    out = []
    if r.verdict == "VERIFIED":
        out.append(f"Invoice {inv.number} has been checked against the contracts and is VERIFIED.")
        out.append(f"It is ready for your approval: USD {r.payable:,.2f}.")
    elif r.verdict == "RETURN UNPAID":
        out.append(f"Invoice {inv.number or inv.source} cannot be processed: it does not reference a valid PO.")
    else:
        out.append(f"Invoice {inv.number} is NOT VERIFIED. {len(r.issues)} problem(s) found.")
        out.append(f"Can be approved now: USD {r.payable:,.2f}. "
                   f"On hold or disputed: USD {r.disputed:,.2f}.")
        if r.dispute_deadline:
            out.append(f"Send the vendor a written dispute notice within {r.dispute_deadline} of receipt "
                       f"({r.vendor_msa} Section 8.3) and pay the undisputed part on time.")
    out.append("Nothing has been paid. The decision is yours.")
    out.append("")
    out.append("INVOICE")
    out.append(f"  Vendor: {inv.vendor}")
    out.append(f"  Invoice: {inv.number}, dated {inv.date}")
    out.append(f"  PO: {inv.po}   SOW: {inv.sow or '-'}   Change orders quoted: {', '.join(inv.change_orders) or '-'}")
    out.append(f"  Total: USD {inv.total:,.2f}" if inv.total is not None else "  Total: not readable")
    out.append(f"  File: {inv.source}")
    out.append("")

    issues = [(None, f) for f in r.header if f.severity == "issue"]
    for lr in r.lines:
        issues += [(lr, f) for f in lr.findings if f.severity == "issue"]
    if issues:
        out.append("WHAT IS WRONG")
        for i, (lr, f) in enumerate(issues, 1):
            where = f"Line {lr.line.code} (USD {lr.line.amount:,.2f}): " if lr else ""
            out.append(f"  {i}. {where}{f.message}")
            for cite, text in f.citations:
                out.append(f"     {cite}: \"{text}\"")
        out.append("")

    out.append("LINE BY LINE")
    for lr in r.lines:
        ln = lr.line
        out.append(f"  {ln.code:<6} {lr.status:<8} USD {ln.amount:>12,.2f}  {ln.description}")
        if lr.basis:
            out.append(f"         Contract basis: {lr.basis}")
    notes = [f for f in r.header if f.severity == "note"]
    for lr in r.lines:
        notes += [f for f in lr.findings if f.severity == "note"]
    seen, uniq = set(), []
    for f in notes:
        if f.message not in seen:
            seen.add(f.message)
            uniq.append(f)
    if uniq:
        out.append("")
        out.append("CHECKS PASSED AND THINGS TO CONFIRM")
        for f in uniq:
            out.append(f"  - {f.message}" + (f" ({', '.join(c for c, _ in f.citations)})" if f.citations else ""))
    if analyst_note:
        out.append("")
        out.append("CLAUDE'S REVIEW (read the contracts folder)")
        out += ["  " + ln for ln in analyst_note.strip().splitlines()]
    out.append("")
    out.append(f"-- {AGENT}. Synthetic demo data. Recommendations only: a person approves every payment.")
    return "\n".join(out)


def build_message(r: Review, to_addr: str, from_addr: str, analyst_note: str = "",
                  attach: Path | None = None) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject(r)
    msg["From"] = from_addr
    msg["To"] = to_addr
    text = body_text(r, analyst_note)
    msg.set_content(text)
    colour = {"VERIFIED": "#1b7f3b"}.get(r.verdict, "#b00020")
    msg.add_alternative(
        f"<div style='font-family:Segoe UI,Arial,sans-serif'>"
        f"<p style='font-size:18px;font-weight:bold;color:{colour}'>{html.escape(r.verdict)}</p>"
        f"<pre style='font-family:Consolas,monospace;font-size:13px;white-space:pre-wrap'>"
        f"{html.escape(text)}</pre></div>", subtype="html")
    if attach and attach.exists():
        msg.add_attachment(attach.read_bytes(), maintype="application", subtype="pdf", filename=attach.name)
    return msg


def send_smtp(msg: EmailMessage, host: str, port: int, user: str, password: str) -> None:
    with smtplib.SMTP(host, port, timeout=60) as s:
        s.starttls(context=ssl.create_default_context())
        s.login(user, password)
        s.send_message(msg)


def save_eml(msg: EmailMessage, folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.eml"
    path.write_bytes(bytes(msg))
    (folder / f"{name}.txt").write_text(msg["Subject"] + "\n\n" + msg.get_body(("plain",)).get_content(),
                                        encoding="utf-8")
    return path
