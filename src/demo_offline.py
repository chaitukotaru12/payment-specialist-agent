"""See the RAG and MCP parts work without an API key or any cost.

This script plays Payment Specialist Agent's part by hand: it connects to the MCP server
exactly as agent.py does, lists the tools, and calls them in the order a
good analyst would for one invoice. Claude's job in agent.py is to make
these choices itself and write the verdict.

    python src/demo_offline.py            # walks through INV-1003
    python src/demo_offline.py INV-1048
"""
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parent.parent


async def call(mcp: ClientSession, name: str, **args):
    print(f"\n-> {name}({', '.join(f'{k}={v!r}' for k, v in args.items())})")
    result = await mcp.call_tool(name, args)
    if result.structured_content is not None:  # lists come back as {"result": [...]}
        return result.structured_content.get("result", result.structured_content)
    texts = [json.loads(b.text) for b in result.content if b.type == "text"]
    return texts[0] if len(texts) == 1 else texts


async def main(invoice_id: str) -> None:
    server = StdioServerParameters(command=sys.executable,
                                   args=[str(ROOT / "src" / "mcp_server.py")])
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as mcp:
            await mcp.initialize()
            tools = await mcp.list_tools()
            print("MCP server offers these tools:")
            for t in tools.tools:
                print(f"  - {t.name}: {t.description.splitlines()[0]}")

            flagged = await call(mcp, "list_flagged_invoices")
            print(f"   {len(flagged)} lines flagged by rules")

            check = await call(mcp, "check_invoice", invoice_id=invoice_id)
            print("   " + json.dumps(check, indent=2).replace("\n", "\n   "))

            inv = check["invoice"]
            query = f"{inv['po_number']} {inv['role']} {inv['vendor']} change order"
            hits = await call(mcp, "search_contracts", query=query, top_k=3)
            for h in hits:
                print(f"\n   [{h['score']}] {h['source']} > {h['section']}")
                print("   " + h["text"].replace("\n", "\n   "))

    print("\nIn agent.py, Claude reads these passages, decides APPROVE / PARTIAL / REJECT,"
          "\nand cites the clause. Run it with an API key to see that step.")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "INV-1003"))
