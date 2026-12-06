"""Tests for the email edition: contracts folder, invoice checks, and the
Gmail path with a fake mailbox (no real email is read or sent)."""
import sys
from email.message import EmailMessage
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import invoice_desk  # noqa: E402
from contract_library import ContractLibrary  # noqa: E402
from invoice_checks import review_invoice  # noqa: E402
from invoice_reader import read_invoice  # noqa: E402
from make_invoices import main as make_invoices  # noqa: E402

CONTRACTS = ROOT / "sample_contracts"
CLEAN = ROOT / "invoices" / "KCR-INV-2026-1187_Kestrelmont_PO-7101.pdf"
ISSUE = ROOT / "invoices" / "KCR-INV-2026-1204_Kestrelmont_PO-7101.pdf"


@pytest.fixture(scope="module")
def lib():
    if not CLEAN.exists():
        make_invoices()
    return ContractLibrary(CONTRACTS)


def test_contract_folder_is_read(lib):
    assert len(lib.docs) == 10
    assert not lib.get("CO-KCR-03").executed          # the unsigned draft
    assert lib.get("CO-KCR-02").executed
    assert "no contractual effect" in lib.get("MSA-HRT-KCR-2025").clauses["6.4"]
    assert lib.get("SOW-HRT2041-KCR-01").milestones["M5"]["amount"] == 423966.00


def test_rag_finds_the_change_order_rule(lib):
    hits = lib.search("change order signed both parties draft no effect invoice")
    assert any(h["document"] == "MSA-HRT-KCR-2025" and h["section"] == "6.4" for h in hits)


def test_clean_invoice_is_verified(lib):
    r = review_invoice(read_invoice(CLEAN), lib)
    assert r.verdict == "VERIFIED" and r.payable == 443619.63


def test_planted_issues_are_caught_with_clauses(lib):
    r = review_invoice(read_invoice(ISSUE), lib)
    assert r.verdict == "NOT VERIFIED"
    assert r.payable == 10726.88 and r.disputed == 42647.13
    cited = {c for f in r.issues for c, _ in f.citations}
    assert {"MSA-HRT-KCR-2025 Section 6.4", "MSA-HRT-KCR-2025 Section 6.5",
            "MSA-HRT-KCR-2025 Section 7.2"} <= cited


def _cfg(tmp_path, mode):
    cfg = invoice_desk.load_settings()
    cfg.update({"contracts": str(CONTRACTS), "inbox_mode": mode, "inbox_folder": str(ROOT / "invoices"),
                "outputs": str(tmp_path), "address": "me@example.com", "password": "x",
                "notify_to": "me@example.com"})
    return cfg


def test_folder_mode_end_to_end_and_duplicates(lib, tmp_path):
    desk = invoice_desk.InvoiceDesk(_cfg(tmp_path, "folder"))
    emails = desk.new_invoice_emails()
    assert len(emails) == 3                                      # 2 Kestrelmont + 1 Velorin
    for em in emails:
        f = em["invoice_files"][0]
        assert desk.send_notification(f)["status"].startswith("saved")
    assert desk.new_invoice_emails() == []                       # nothing processed twice
    assert len(list((tmp_path / "folder_mode" / "outbox").glob("*.eml"))) == 3


def test_velorin_site_initiation_invoice_verified(lib):
    from invoice_checks import review_invoice
    from invoice_reader import read_invoice
    r = review_invoice(read_invoice(ROOT / "invoices" / "VCS-INV-2026-0412_Velorin_PO-7201.pdf"), lib)
    assert r.verdict == "VERIFIED" and r.payable == 26280.00 and r.vendor_msa == "MSA-HRT-VCS-2025"


class FakeIMAP:
    """Stands in for Gmail's IMAP server: one unread invoice email."""
    stored = []

    def __init__(self, host):
        m = EmailMessage()
        m["Subject"], m["From"], m["Message-ID"] = "November billing", "ar@x.example", "<m1@x>"
        m.set_content("attached")
        m.add_attachment(ISSUE.read_bytes(), maintype="application", subtype="pdf", filename=ISSUE.name)
        self.raw = bytes(m)

    def __enter__(self): return self
    def __exit__(self, *a): return False
    def login(self, user, pw): assert pw == "x"
    def select(self, box): return "OK", [b"1"]

    def search(self, charset, crit):
        assert "SINCE" in crit and "SUBJECT" not in crit           # any subject
        return "OK", [b"1"]

    def fetch(self, num, what):
        if what == "(BODYSTRUCTURE)":
            return "OK", [b'1 (BODYSTRUCTURE (("TEXT" "PLAIN") ("APPLICATION" "PDF" ("NAME" "x.pdf"))))']
        assert "PEEK" in what
        return "OK", [(b"1 (BODY[] {n})", self.raw), b")"]

    def store(self, num, op, flag): FakeIMAP.stored.append((num, flag))


class FakeSMTP:
    sent = []

    def __init__(self, host, port, timeout=None): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def starttls(self, context=None): pass
    def login(self, u, p): pass
    def send_message(self, msg): FakeSMTP.sent.append(msg)


def test_gmail_mode_with_fake_mailbox(lib, tmp_path, monkeypatch):
    monkeypatch.setattr(invoice_desk.imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(invoice_desk.smtplib, "SMTP", FakeSMTP)
    desk = invoice_desk.InvoiceDesk(_cfg(tmp_path, "gmail"))
    emails = desk.new_invoice_emails()
    assert len(emails) == 1
    result = desk.send_notification(emails[0]["invoice_files"][0], "test note")
    assert result["status"] == "emailed"
    msg = FakeSMTP.sent[-1]
    assert msg["To"] == "me@example.com" and "NOT VERIFIED" in msg["Subject"]
    assert "MSA-HRT-KCR-2025 Section 6.4" in msg.get_body(("plain",)).get_content()
    assert FakeIMAP.stored == [("1", "\\Seen")]                   # marked read only after notifying


def _docx_invoice(path):
    """The Velorin invoice re-typed as a Word file: header lines + a line-item table."""
    import docx
    d = docx.Document()
    d.add_paragraph("Velorin Clinical Sciences Ltd.")
    for k, v in [("Invoice number", "VCS-INV-2026-0413"), ("Invoice date", "5 December 2026"),
                 ("Sponsor PO number", "PO-7201"), ("SOW / Work Order", "SOW-HRT3180-VCS-01"),
                 ("Payment terms", "Net 60 days"), ("Currency", "USD")]:
        d.add_paragraph(f"{k}: {v}")
    t = d.add_table(rows=2, cols=6)
    for row, cells in zip(t.rows, [["Code", "Description", "Reference", "Qty", "Unit price", "Amount"],
                                   ["A6", "Site initiation visits, 2 sites", "SOW-HRT3180-VCS-01", "2",
                                    "2,628.00", "5,256.00"]]):
        for c, v in zip(row.cells, cells):
            c.text = v
    d.add_paragraph("Total due (USD): 5,256.00")
    d.save(path)


def _pdf(path, lines):
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path))
    for i, ln in enumerate(lines):
        c.drawString(72, 750 - 16 * i, ln)
    c.save()


def test_any_attachment_matched_to_contracts(lib, tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    _docx_invoice(inbox / "velorin_dec.docx")                                  # Word invoice, matches PO-7201
    _pdf(inbox / "newsletter.pdf", ["Monthly newsletter", "Nothing to pay here."])  # not an invoice
    _pdf(inbox / "unknown_vendor.pdf", ["Acme Widgets LLC", "Invoice number: ACME-77",
                                        "Sponsor PO number: PO-9999", "Total due (USD): 1,000.00"])
    (inbox / "sow_copy.pdf").write_bytes(next(CONTRACTS.glob("*SOW*Velorin*.pdf")).read_bytes())  # a contract
    cfg = _cfg(tmp_path, "folder")
    cfg["inbox_folder"] = str(inbox)
    desk = invoice_desk.InvoiceDesk(cfg)
    emails = desk.new_invoice_emails()
    files = [f for e in emails for f in e["invoice_files"]]
    skipped = {s["file"].split("_", 1)[1]: s["reason"] for e in emails for s in e["skipped"]}
    assert len(files) == 1 and files[0].endswith("velorin_dec.docx")
    assert set(skipped) == {"newsletter.pdf", "unknown_vendor.pdf", "sow_copy.pdf"}
    assert "contract document" in skipped["sow_copy.pdf"]
    assert "no PO" in skipped["unknown_vendor.pdf"]
    result = desk.check_invoice(files[0])
    assert result["verdict"] == "VERIFIED" and result["payable"] == 5256.00
    desk.send_notification(files[0])
    assert desk.new_invoice_emails() == []          # skipped ones are logged and not read again
    log = (tmp_path / "folder_mode" / "processed_invoices.csv").read_text()
    assert log.count("SKIPPED") == 3


def test_rules_first_sends_only_flagged_invoices_to_claude(lib, tmp_path, monkeypatch):
    """CLAUDE_FOR=flagged: clean invoices are handled by the rules; only flagged ones reach Claude."""
    import argparse
    import asyncio
    import shutil

    import email_agent

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    for f in (CLEAN, ISSUE):
        shutil.copy(f, inbox / f.name)
    sent_to_claude = []

    async def fake_claude(mcp, tools, invoice_file, email_info):
        sent_to_claude.append(Path(invoice_file).name)
        await email_agent.process_rules_only(mcp, invoice_file)

    monkeypatch.setattr(email_agent, "process_with_claude", fake_claude)
    monkeypatch.setenv("OUTPUTS_FOLDER", str(tmp_path / "out"))
    cfg = invoice_desk.load_settings()
    cfg.update(contracts=str(CONTRACTS), inbox_mode="folder", inbox_folder=str(inbox),
               use_claude="yes", claude_for="flagged", outputs=str(tmp_path / "out"))
    asyncio.run(email_agent.run(argparse.Namespace(once=True), cfg))
    assert len(sent_to_claude) == 1 and sent_to_claude[0].endswith(ISSUE.name)
