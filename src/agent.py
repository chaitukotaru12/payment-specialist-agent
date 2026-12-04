"""Payment Specialist Agent: Claude + the MCP tools, working through flagged CRO invoices.

What happens when you run it:
  1. This script starts mcp_server.py and connects to it (MCP client side).
  2. It asks the server for its tool list and hands those tools to Claude.
  3. Claude decides which tool to call, the SDK runs it, the result goes back
     to Claude, and this repeats until Claude has enough to answer. That
     loop - model chooses an action, sees the result, chooses the next - is
     what makes it an *agent* rather than a single prompt.
  4. The final answer is saved to outputs/review_report.md.

Usage:
    python src/agent.py                       # review every flagged invoice
    python src/agent.py "Why was INV-1003 flagged, and should we pay it?"
"""
import asyncio
import sys
from pathlib import Path

from anthropic import AsyncAnthropic, AuthenticationError
from anthropic.lib.tools.mcp import async_mcp_tool
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parent.parent
AGENT_NAME = "Payment Specialist Agent"
MODEL = "claude-opus-5-5"

SYSTEM = f"""You are {AGENT_NAME}, an AI agent supporting the clinical outsourcing team at a \
pharmaceutical sponsor. You review invoices from CROs and other clinical vendors against their contracts.

How to work:
- Rule-based flags are candidates, not verdicts. For every flagged line, search the contracts \
for anything that changes the picture: an executed change order, an SOW clause, an MSA clause.
- Contract precedence: executed Change Order > SOW > MSA > Schedule A. A draft or unsigned \
change order has no effect.
- Base every decision on a passage returned by search_contracts, and cite it as \
"file > section". If the contracts do not settle a point, say so and choose QUERY VENDOR; \
never fill a gap from general knowledge.
- Decisions: APPROVE (contract supports the charge), PARTIAL (pay the part the contract \
supports, dispute the rest), REJECT (contract does not support it).

Finish with a markdown report titled "{AGENT_NAME}: invoice review", with one table with Invoice | Vendor | Amount (USD) | Flag | \
Decision | Amount to pay | Contract basis, then a short note per vendor on what to send them \
(dispute notice deadline and payment terms from that vendor's MSA). All data is synthetic."""

DEFAULT_TASK = ("Review every flagged invoice line. Decide what to pay and what to dispute, "
                "with the contract clause behind each decision.")


def show(message) -> None:
    """Print what Payment Specialist Agent is doing, so you can watch the loop."""
    for block in message.content:
        if block.type == "tool_use":
            args = ", ".join(f"{k}={v!r}" for k, v in block.input.items())
            print(f"  -> {block.name}({args})")
        elif block.type == "text" and block.text.strip() and message.stop_reason == "tool_use":
            print(f"  .. {block.text.strip()[:160]}")


async def main(task: str) -> None:
    server = StdioServerParameters(command=sys.executable,
                                   args=[str(ROOT / "src" / "mcp_server.py")])
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as mcp:
            await mcp.initialize()
            listed = await mcp.list_tools()
            print(f"{AGENT_NAME} connected to MCP server. Tools: {[t.name for t in listed.tools]}\n")

            client = AsyncAnthropic()  # reads ANTHROPIC_API_KEY or your `ant auth login` profile
            runner = client.beta.messages.tool_runner(
                model=MODEL,
                max_tokens=16000,
                system=SYSTEM,
                output_config={"effort": "medium"},
                # If Claude declines a request, retry on a fallback model chosen by the API
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                tools=[async_mcp_tool(t, mcp) for t in listed.tools],
                messages=[{"role": "user", "content": task}],
                max_iterations=40,
            )
            final = None
            async for message in runner:
                show(message)
                final = message

    if final is None or final.stop_reason == "refusal":
        print("\nNo answer: the request was declined.")
        return
    report = "\n".join(b.text for b in final.content if b.type == "text").strip()
    out = ROOT / "outputs" / "review_report.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text(report + "\n", encoding="utf-8")
    print("\n" + report + f"\n\nSaved to {out.relative_to(ROOT)}")


if __name__ == "__main__":
    try:
        asyncio.run(main(" ".join(sys.argv[1:]) or DEFAULT_TASK))
    except* AuthenticationError:
        sys.exit("\nNo valid Claude API credentials. Run `ant auth login`, or set ANTHROPIC_API_KEY.\n"
                 "To try the tools without a key: python src/demo_offline.py")
