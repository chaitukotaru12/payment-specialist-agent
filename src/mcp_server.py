"""An MCP server that gives any AI app the clinical outsourcing tools.

MCP (Model Context Protocol) is a standard plug: you write your tools once,
here, and any MCP-aware app can use them - our Payment Specialist Agent (agent.py), Claude Desktop,
Claude Code, or another vendor's assistant. The app starts this file, asks
"what tools do you have?", and then calls them by name.

Run it on its own to check it starts (it will sit waiting for a client):
    python src/mcp_server.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp.server.mcpserver import MCPServer  # noqa: E402

from checks import OutsourcingData  # noqa: E402
from rag import ContractIndex, load_chunks  # noqa: E402

data = OutsourcingData()
index = ContractIndex(load_chunks())

server = MCPServer(
    name="payment-specialist-agent",
    instructions="Tools for reviewing CRO / vendor invoices in clinical outsourcing. "
                 "Structured data comes from purchase orders, SOW budgets and the rate card; "
                 "contract wording comes from search_contracts. All data is synthetic.",
)


@server.tool()
def list_flagged_invoices() -> list[dict]:
    """List every invoice line that fails at least one rule-based check
    (unknown PO, role not in SOW, rate above Schedule A, vendor mismatch, arithmetic).
    A flag is a candidate problem, not a verdict: check the contracts before deciding."""
    return data.flagged()


@server.tool()
def check_invoice(invoice_id: str) -> dict:
    """Return one invoice line (e.g. INV-1003) with the findings of every rule-based check."""
    return data.check(invoice_id)


@server.tool()
def get_purchase_order(po_number: str) -> dict:
    """Return a purchase order (e.g. PO-4504): vendor, study, currency and the SOW roles
    with budgeted hours, as held in the system. Change orders are NOT reflected here;
    use search_contracts to find them."""
    return data.po(po_number) or {"po_number": po_number, "error": "no such purchase order"}


@server.tool()
def search_contracts(query: str, top_k: int = 4) -> list[dict]:
    """Search the contract library (MSAs, SOWs, change orders) and return the most
    relevant passages with their source, so you can quote and cite them.
    Write the query with the specific words you expect in the clause, for example
    'change order PO-4504 Biostatistician' or 'Helix payment terms disputed invoice'."""
    hits = index.search(query, k=max(1, min(top_k, 8)))
    return [{"source": c.source, "section": c.section, "score": round(s, 2), "text": c.text}
            for s, c in hits]


if __name__ == "__main__":
    server.run()  # stdio: the client talks to us through standard input/output
