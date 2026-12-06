"""MCP server: the Payment Specialist's desk as tools any AI app can use.

MCP (Model Context Protocol) is a standard plug. This file wraps each job of
the desk (invoice_desk.py) as a named tool. The email agent (email_agent.py)
starts this server and hands the tools to Claude; Claude Desktop can use the
very same tools with no code changes (see README).

Tools:
  new_invoice_emails       inbox: new emails with a PDF/Word file that matches a contract
  read_invoice             invoice (PDF or Word) -> fields and line items
  search_contracts         RAG search over your contracts folder
  get_contract_clause      exact words of one clause (e.g. MSA 6.4)
  get_contract_status      executed or draft? which PO and vendor?
  check_invoice            every contract rule, with clause citations
  send_approval_notification   email YOU the result (never the vendor)

    python src/mcp_server_invoices.py     # starts and waits for a client
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp.server.mcpserver import MCPServer  # noqa: E402

from invoice_desk import InvoiceDesk  # noqa: E402

desk = InvoiceDesk()

server = MCPServer(
    name="payment-specialist-invoices",
    instructions="Tools for a clinical outsourcing payment specialist: read invoice emails, search "
                 "the contracts folder (MSAs, SOWs, change orders), check invoices against the "
                 "contracts and notify the owner. Recommendations only; a person approves payment. "
                 "All data is synthetic.",
)


@server.tool()
def new_invoice_emails() -> list[dict]:
    """Check the inbox for new (not yet processed) emails, any subject, with a PDF or Word attachment.
    Each attachment is read and matched to the contracts folder (PO, SOW, change order or vendor).
    Returns each email with its invoice_files (matched; names to pass to the other tools) and
    skipped (attachments that match no contract, with the reason)."""
    return desk.new_invoice_emails()


@server.tool()
def read_invoice(invoice_file: str) -> dict:
    """Read one invoice PDF: number, date, vendor, PO, SOW, change orders, payment terms,
    line items (code, description, reference, qty, unit price, amount) and the full text."""
    return desk.read_invoice(invoice_file)


@server.tool()
def search_contracts(query: str, top_k: int = 5) -> list[dict]:
    """RAG search over the contracts folder. Returns the best-matching passages with document,
    file and section, so you can quote them. Use the words you expect in the clause, e.g.
    'change order signed both parties invoice' or 'pass-through handling fee mark-up'."""
    return desk.search_contracts(query, top_k)


@server.tool()
def get_contract_clause(document: str, section: str) -> dict:
    """Return the exact text of one numbered clause, e.g. document='MSA-HRT-KCR-2025', section='6.4'."""
    return desk.get_clause(document, section)


@server.tool()
def get_contract_status(document: str) -> dict:
    """Is an MSA, SOW or change order (e.g. 'CO-KCR-03') executed by both parties, or a draft?
    Also returns its PO, vendor and parent document."""
    return desk.contract_status(document)


@server.tool()
def check_invoice(invoice_file: str) -> dict:
    """Run every contract rule on one invoice: valid PO and SOW, vendor match, change orders
    executed, milestone amounts, task and pass-through codes and unit costs, no fees on
    pass-throughs, arithmetic, duplicates. Each finding quotes the clause it relies on.
    Returns verdict VERIFIED / NOT VERIFIED / RETURN UNPAID, amount payable and disputed."""
    return desk.check_invoice(invoice_file)


@server.tool()
def send_approval_notification(invoice_file: str, analyst_note: str = "") -> dict:
    """Email the owner (NOTIFY_TO in .env, never the vendor) the result for one invoice:
    'VERIFIED, ready for your approval' or 'NOT VERIFIED' with each problem and its clause.
    analyst_note: your short review (what you checked, anything the rules missed, a draft
    message for the vendor). Call once per invoice, after check_invoice."""
    return desk.send_notification(invoice_file, analyst_note)


if __name__ == "__main__":
    server.run()  # stdio
