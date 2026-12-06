"""The Payment Specialist's desk: the jobs the MCP server offers as tools.

Each method is one thing a payment specialist does by hand today:

  new_invoice_emails()       open the inbox, take every new email with a PDF or Word
                             attachment (any subject), read each attachment and keep it
                             only if it matches a contract in the folder (PO, SOW, change
                             order or vendor); the rest are skipped and logged
  read_invoice(file)         read the invoice: number, vendor, PO, SOW, change orders, lines
  search_contracts(query)    RAG: find the contract passages that answer a question
  get_clause(doc, section)   pull the exact words of one clause, e.g. MSA 6.4
  contract_status(doc)       is this SOW / change order executed or only a draft?
  check_invoice(file)        run every contract rule on the invoice, with clause citations
  send_notification(file)    email the owner: verified and ready for approval, or what is wrong

mcp_server_invoices.py wraps these as MCP tools. Settings come from .env:
the mailbox (Gmail over IMAP/SMTP with an app password) or, for testing with no
email at all, INBOX_MODE=folder, which treats each PDF or .docx in INBOX_FOLDER as an
incoming invoice email and saves notifications to outputs/outbox/ instead of sending.

Safety: send_notification only ever writes to NOTIFY_TO (you). No tool pays,
approves, or emails a vendor.
"""
from __future__ import annotations

import csv
import datetime as dt
import email
import hashlib
import imaplib
import os
import re
import smtplib
import ssl
from email import policy
from email.message import EmailMessage
from pathlib import Path

from contract_library import ContractLibrary
from invoice_checks import Review, review_invoice
from invoice_reader import Invoice, attachment_text, parse_invoice_text
import notify

ROOT = Path(__file__).resolve().parent.parent
ATTACHMENT_TYPES = {".pdf": "application/pdf",
                    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
CONTRACT_HEADING = re.compile(r"Change Order number CO-|SOW number SOW-|Agreement No\.? MSA-")
DOC_NO = re.compile(r"\b((?:MSA|SOW|CO|PO)-[A-Z0-9]+(?:-[A-Z0-9]+)*)\b")
OUTPUTS = ROOT / "outputs"
LOG_FIELDS = ["processed_at", "message_id", "file", "invoice", "vendor", "po", "total",
              "verdict", "payable", "disputed", "notified"]


def load_settings() -> dict:
    try:
        from dotenv import load_dotenv
        from dotenv import dotenv_values
        load_dotenv(ROOT / ".env")
        # The Claude key in .env always wins: an out-of-date ANTHROPIC_API_KEY saved in
        # Windows environment variables would otherwise hide it and cause 401 errors.
        file_key = (dotenv_values(ROOT / ".env").get("ANTHROPIC_API_KEY") or "").strip()
        if file_key:
            os.environ["ANTHROPIC_API_KEY"] = file_key
    except ImportError:
        pass
    for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        if key in os.environ and not os.environ[key].strip():
            del os.environ[key]  # an empty key in .env must not hide an `ant auth login` profile
    env = os.environ.get
    address = env("GMAIL_ADDRESS", "").strip()
    return {
        "address": address,
        "password": env("GMAIL_APP_PASSWORD", "").replace(" ", ""),
        "notify_to": env("NOTIFY_TO", "").strip() or address,
        "contracts": env("CONTRACTS_FOLDER", "").strip().strip('"'),
        "inbox_mode": env("INBOX_MODE", "gmail").strip().lower(),      # gmail | folder
        "inbox_folder": env("INBOX_FOLDER", str(ROOT / "invoices")).strip().strip('"'),
        "poll_minutes": float(env("POLL_MINUTES", "5")),
        "lookback_days": int(env("LOOKBACK_DAYS", "1")),
        "only_unread": env("ONLY_UNREAD", "no").strip().lower() in {"yes", "true", "1"},
        "use_claude": env("USE_CLAUDE", "auto").lower(),
        "claude_for": env("CLAUDE_FOR", "all").strip().lower(),        # all | flagged
        "imap_host": env("IMAP_HOST", "imap.gmail.com"),
        "smtp_host": env("SMTP_HOST", "smtp.gmail.com"),
        "smtp_port": int(env("SMTP_PORT", "587")),
        "outputs": env("OUTPUTS_FOLDER", str(OUTPUTS)),
    }


class InvoiceDesk:
    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or load_settings()
        if not self.cfg["contracts"]:
            raise ValueError("CONTRACTS_FOLDER is not set in .env")
        self.lib = ContractLibrary(self.cfg["contracts"])
        self.out = Path(self.cfg["outputs"])
        if self.cfg["inbox_mode"] == "folder":
            self.out = self.out / "folder_mode"  # keep test runs apart from the real mailbox log
        self.pdf_dir = self.out / "inbox_pdfs"
        self.log_path = self.out / "processed_invoices.csv"
        self.emails: dict[str, dict] = {}   # invoice file name -> email it came from
        self.reviews: dict[str, Review] = {}

    # ------------------------------------------------------------ the log
    def _log(self) -> list[dict]:
        if not self.log_path.exists():
            return []
        with self.log_path.open(encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def _append_log(self, row: dict) -> None:
        self.out.mkdir(parents=True, exist_ok=True)
        new = not self.log_path.exists()
        with self.log_path.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=LOG_FIELDS)
            if new:
                w.writeheader()
            w.writerow(row)

    # ------------------------------------------------------------ inbox
    def new_invoice_emails(self) -> list[dict]:
        """Every new email with a PDF or Word attachment, whatever its subject. Each attachment
        is read and matched against the contracts folder; only matches go on as invoices.
        An email whose attachments match nothing is logged as SKIPPED, so it is not read again."""
        done = {r["message_id"] for r in self._log()}
        found = []
        for msg_id, raw, imap_num in self._fetch_unread():
            if msg_id in done:
                continue
            msg = email.message_from_bytes(raw, policy=policy.default)
            if str(msg.get("Subject", "")).startswith(f"[{notify.AGENT}]"):
                continue  # our own notification
            files, skipped = [], []
            for part in msg.iter_attachments():
                name = Path(part.get_filename() or "attachment").name
                ext = Path(name).suffix.lower()
                if ext not in ATTACHMENT_TYPES:
                    ext = next((e for e, t in ATTACHMENT_TYPES.items() if t == part.get_content_type()), "")
                    if not ext:
                        continue  # images, spreadsheets, signatures ...
                    name += ext
                tag = hashlib.sha1(msg_id.encode()).hexdigest()[:6]
                path = self.pdf_dir / f"{tag}_{name}"
                self.pdf_dir.mkdir(parents=True, exist_ok=True)
                path.write_bytes(part.get_payload(decode=True) or b"")
                match, reason = self.match_contracts(path)
                if match:
                    files.append(path.name)
                    self.emails[path.name] = {"message_id": msg_id, "imap_num": imap_num, "match": reason}
                else:
                    skipped.append({"file": path.name, "reason": reason})
                    self._append_log({"processed_at": dt.datetime.now().isoformat(timespec="seconds"),
                                      "message_id": msg_id, "file": path.name,
                                      "verdict": f"SKIPPED: {reason}", "notified": "no"})
            if files or skipped:
                found.append({"message_id": msg_id, "subject": str(msg.get("Subject", "")),
                              "from": str(msg.get("From", "")), "date": str(msg.get("Date", "")),
                              "invoice_files": files, "skipped": skipped})
        return found

    def match_contracts(self, path: Path) -> tuple[bool, str]:
        """Is this attachment an invoice related to a contract in the folder?
        Returns (True, what it matched) or (False, why it was skipped)."""
        try:
            text = attachment_text(path)
        except Exception as exc:  # a corrupt or password-protected file must not stop the agent
            return False, f"could not read the file ({type(exc).__name__})"
        if not text.strip():
            return False, "no text in the file (a scan or image?)"
        if CONTRACT_HEADING.search(text[:1500]):
            return False, "it is a contract document, not an invoice"
        inv = parse_invoice_text(text, path.name)
        if not (inv.number or inv.lines or re.search(r"\binvoice\b", text[:800], re.I)):
            return False, "does not look like an invoice"
        lib = self.lib
        if inv.po and lib.sow_for_po(inv.po):
            return True, f"PO {inv.po} -> {lib.sow_for_po(inv.po).doc_no}"
        for no in dict.fromkeys(DOC_NO.findall(text)):
            if no in lib.docs:
                return True, f"quotes {no}"
            if no.startswith("PO-") and lib.sow_for_po(no):
                return True, f"PO {no} -> {lib.sow_for_po(no).doc_no}"
        low = text.lower()
        for doc in lib.docs.values():
            key = doc.vendor.split(",")[0].split()[0].lower() if doc.vendor else ""
            if len(key) > 3 and key in low:
                return True, f"vendor {doc.vendor}"
        return False, "an invoice, but no PO, SOW, change order or vendor matches the contracts folder"

    def _fetch_unread(self):
        if self.cfg["inbox_mode"] == "folder":
            folder = Path(self.cfg["inbox_folder"])
            for p in sorted(folder.glob("*")):
                if p.suffix.lower() == ".eml":
                    raw = p.read_bytes()
                elif p.suffix.lower() in ATTACHMENT_TYPES and not p.name.startswith("~$"):
                    m = EmailMessage()
                    m["Subject"] = f"Documents {p.stem}"
                    m["From"] = "vendor@example.com"
                    m["Message-ID"] = f"<folder-{p.name}>"
                    m.set_content("Please find attached.")
                    maintype, subtype = ATTACHMENT_TYPES[p.suffix.lower()].split("/")
                    m.add_attachment(p.read_bytes(), maintype=maintype, subtype=subtype, filename=p.name)
                    raw = bytes(m)
                else:
                    continue
                mid = str(email.message_from_bytes(raw, policy=policy.default).get("Message-ID", "")).strip()
                yield mid or f"<folder-{p.name}>", raw, None
            return
        since = (dt.date.today() - dt.timedelta(days=self.cfg["lookback_days"])).strftime("%d-%b-%Y")
        with imaplib.IMAP4_SSL(self.cfg["imap_host"]) as imap:
            imap.login(self.cfg["address"], self.cfg["password"])
            imap.select("INBOX")
            # All recent emails, any subject. Emails already handled are skipped by their
            # Message-ID (outputs/processed_invoices.csv), so read/unread does not matter
            # (an email you send to yourself may already show as read).
            unseen = "UNSEEN " if self.cfg.get("only_unread") else ""
            typ, data = imap.search(None, f"({unseen}SINCE {since})")
            for num in (data[0].split() if typ == "OK" and data and data[0] else []):
                # Look at the email's structure first and download only those with a PDF or Word file
                typ, parts = imap.fetch(num, "(BODYSTRUCTURE)")
                shape = b" ".join(p if isinstance(p, bytes) else b" ".join(p) for p in parts or []).lower()
                if not any(k in shape for k in (b"pdf", b"wordprocessingml", b".docx")):
                    continue
                typ, parts = imap.fetch(num, "(BODY.PEEK[])")  # PEEK: leave it unread for now
                raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
                if raw:
                    mid = str(email.message_from_bytes(raw, policy=policy.default).get("Message-ID", "")).strip()
                    yield mid or f"<imap-{num.decode()}>", raw, num.decode()

    def _mark_read(self, imap_num: str | None) -> None:
        if self.cfg["inbox_mode"] != "gmail" or not imap_num:
            return
        with imaplib.IMAP4_SSL(self.cfg["imap_host"]) as imap:
            imap.login(self.cfg["address"], self.cfg["password"])
            imap.select("INBOX")
            imap.store(imap_num, "+FLAGS", "\\Seen")

    # ------------------------------------------------------------ invoice
    def _path(self, invoice_file: str) -> Path:
        p = self.pdf_dir / Path(invoice_file).name
        if not p.exists():
            raise FileNotFoundError(f"{invoice_file} not found. Call new_invoice_emails first.")
        return p

    def _invoice(self, invoice_file: str) -> Invoice:
        p = self._path(invoice_file)
        return parse_invoice_text(attachment_text(p), p.name)

    def read_invoice(self, invoice_file: str) -> dict:
        inv = self._invoice(invoice_file)
        d = inv.as_dict()
        d["text"] = inv.text
        return d

    def check_invoice(self, invoice_file: str) -> dict:
        msg_id = self.emails.get(invoice_file, {}).get("message_id")
        seen = {r["invoice"] for r in self._log() if r["invoice"] and r["message_id"] != msg_id}
        r = review_invoice(self._invoice(invoice_file), self.lib, seen)
        self.reviews[invoice_file] = r

        def f(x):
            return {"severity": x.severity, "message": x.message,
                    "clauses": [{"where": w, "text": t} for w, t in x.citations]}
        return {
            "invoice": r.invoice.number, "vendor": r.invoice.vendor, "total": r.invoice.total,
            "verdict": r.verdict, "payable": r.payable, "disputed": r.disputed,
            "dispute_deadline": r.dispute_deadline, "governing_msa": r.vendor_msa,
            "header_checks": [f(x) for x in r.header],
            "lines": [{"code": lr.line.code, "description": lr.line.description,
                       "reference": lr.line.reference, "amount": lr.line.amount, "status": lr.status,
                       "contract_basis": lr.basis, "findings": [f(x) for x in lr.findings]}
                      for lr in r.lines],
        }

    # ------------------------------------------------------------ contracts (RAG)
    def search_contracts(self, query: str, top_k: int = 5) -> list[dict]:
        return self.lib.search(query, k=max(1, min(top_k, 8)))

    def get_clause(self, document: str, section: str) -> dict:
        doc = self.lib.get(document)
        if not doc:
            return {"error": f"{document} is not in the contracts folder",
                    "documents": sorted(self.lib.docs)}
        return {"document": doc.doc_no, "file": doc.source, "section": section,
                "executed": doc.executed, "text": doc.clauses.get(section, "no such numbered section")}

    def contract_status(self, document: str) -> dict:
        doc = self.lib.get(document)
        if not doc:
            return {"error": f"{document} is not in the contracts folder",
                    "documents": sorted(self.lib.docs)}
        return {"document": doc.doc_no, "type": doc.doc_type, "file": doc.source, "vendor": doc.vendor,
                "po": doc.po, "parent": doc.parent, "executed": doc.executed, "status": doc.status_note}

    # ------------------------------------------------------------ notify
    def send_notification(self, invoice_file: str, analyst_note: str = "") -> dict:
        if invoice_file not in self.reviews:
            self.check_invoice(invoice_file)
        r = self.reviews[invoice_file]
        info = self.emails.get(invoice_file, {})
        if any(row["message_id"] == info.get("message_id") and row["file"] == invoice_file
               for row in self._log()):
            return {"status": "already notified", "invoice": r.invoice.number}
        cfg = self.cfg
        msg = notify.build_message(r, cfg["notify_to"] or "you@example.com",
                                   cfg["address"] or "payment-specialist-agent@localhost",
                                   analyst_note, self._path(invoice_file))
        stem = (f"{dt.datetime.now():%Y%m%d-%H%M%S}_{r.invoice.number or Path(invoice_file).stem}_"
                f"{Path(invoice_file).name[:6]}")
        saved = notify.save_eml(msg, self.out / "outbox", stem)
        sent = cfg["inbox_mode"] == "gmail"
        if sent:
            with smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=60) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(cfg["address"], cfg["password"])
                s.send_message(msg)
            self._mark_read(info.get("imap_num"))
        inv = r.invoice
        self._append_log({"processed_at": dt.datetime.now().isoformat(timespec="seconds"),
                          "message_id": info.get("message_id", ""), "file": invoice_file,
                          "invoice": inv.number, "vendor": inv.vendor, "po": inv.po, "total": inv.total,
                          "verdict": r.verdict, "payable": r.payable, "disputed": r.disputed,
                          "notified": "emailed" if sent else "saved"})
        return {"status": "emailed" if sent else "saved (folder mode, nothing sent)",
                "to": cfg["notify_to"], "subject": msg["Subject"], "copy": str(saved)}
