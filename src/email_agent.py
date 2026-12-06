"""Payment Specialist Agent, email edition.

Watches your mailbox for CRO invoices, checks each one against your contracts
folder, and emails you whether it is verified and ready for your approval or
what is wrong, with the contract clause behind each problem. A person approves;
the agent never pays.

How the pieces fit (RAG + MCP + agent):

    email_agent.py  (this file, the MCP client)
        |  starts and talks to, over MCP
        v
    mcp_server_invoices.py  (7 tools: inbox, read invoice, search contracts (RAG),
        |                    clause, contract status, check invoice, notify)
        v
    invoice_desk.py -> contract_library.py (reads + indexes your contracts folder)

With Claude API access, Claude is handed the 7 tools and decides which to call
for each invoice (the agent loop). Without it, this script calls the same tools
in a fixed order ("rules only" mode), so you can run everything for free.

    python src/email_agent.py --check-setup   # test settings, change nothing
    python src/email_agent.py --once          # check the inbox once
    python src/email_agent.py                 # keep watching every POLL_MINUTES (Ctrl+C stops)
    python src/email_agent.py --folder invoices --once   # no email: PDFs in a folder are the "inbox"
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

sys.path.insert(0, str(Path(__file__).resolve().parent))
from invoice_desk import ROOT, load_settings  # noqa: E402

AGENT = "Payment Specialist Agent"
MODEL = "claude-sonnet-5-5"  # default; set CLAUDE_MODEL in .env to change it (e.g. claude-opus-5-5)

SYSTEM = f"""You are {AGENT}, supporting the clinical outsourcing team at a pharmaceutical \
sponsor. For each invoice you are given, decide whether it is supported by the contracts, then \
notify the owner. You recommend; a person approves. You never pay or contact vendors.

How to work on one invoice:
1. read_invoice, then check_invoice (the rule checks, with clauses).
2. Treat rule findings as a starting point. Use search_contracts (RAG over the contracts \
folder), get_contract_status and get_contract_clause to confirm each problem and to look for \
anything the rules cannot see (e.g. a change order that changes the picture, payment terms, \
work started before a change order was signed).
3. Contract precedence: executed Change Order > SOW > MSA > Schedule A. A draft or unsigned \
change order has no effect. Cite only text the tools returned, as "document Section x.y".
4. Finish by calling send_approval_notification once, with analyst_note: at most 10 short \
plain-text lines: whether you agree with the rule verdict and why, anything extra you found, \
and, if anything is disputed, a 2-3 sentence message the owner could send the vendor.
All data is synthetic."""


def claude_available() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    for d in [Path.home() / ".config" / "anthropic", Path(os.environ.get("APPDATA", "~")) / "anthropic"]:
        if d.is_dir() and any(d.iterdir()):
            return True
    return False


async def call(mcp: ClientSession, name: str, **args):
    result = await mcp.call_tool(name, args)
    if result.is_error:
        raise RuntimeError(" ".join(b.text for b in result.content if b.type == "text"))
    if result.structured_content is not None:
        return result.structured_content.get("result", result.structured_content)
    texts = [json.loads(b.text) for b in result.content if b.type == "text"]
    return texts[0] if len(texts) == 1 else texts


async def process_rules_only(mcp: ClientSession, invoice_file: str) -> None:
    """No Claude: call the tools in the order a payment specialist would."""
    print(f"  -> read_invoice / check_invoice({invoice_file!r})")
    result = await call(mcp, "check_invoice", invoice_file=invoice_file)
    print(f"     {result['invoice']}: {result['verdict']}  payable {result['payable']:,.2f}  "
          f"disputed {result['disputed']:,.2f}")
    sent = await call(mcp, "send_approval_notification", invoice_file=invoice_file)
    print(f"  -> send_approval_notification: {sent['status']}"
          + (f" to {sent['to']}" if sent.get("to") else f" ({sent.get('copy', '')})"))


async def process_rules_first(mcp: ClientSession, tools, invoice_file: str, email_info: dict) -> None:
    """CLAUDE_FOR=flagged: the free rule checks run first; only invoices they cannot verify go
    to Claude. Clean invoices cost nothing in Claude usage."""
    result = await call(mcp, "check_invoice", invoice_file=invoice_file)
    if result["verdict"] == "VERIFIED":
        print(f"  rules: {result['invoice']} VERIFIED, no Claude review needed")
        await process_rules_only(mcp, invoice_file)
    else:
        print(f"  rules: {result['invoice']} {result['verdict']}, asking Claude to review")
        await process_with_claude(mcp, tools, invoice_file, email_info)


async def process_with_claude(mcp: ClientSession, tools, invoice_file: str, email_info: dict) -> None:
    from anthropic import AsyncAnthropic
    from anthropic.lib.tools.mcp import async_mcp_tool

    client = AsyncAnthropic()  # ANTHROPIC_API_KEY or your `ant auth login` profile
    runner = client.beta.messages.tool_runner(
        model=os.environ.get("CLAUDE_MODEL", "").strip() or MODEL,
        max_tokens=16000,
        system=SYSTEM,
        output_config={"effort": "medium"},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        tools=[async_mcp_tool(t, mcp) for t in tools if t.name != "new_invoice_emails"],
        messages=[{"role": "user", "content":
                   f"New invoice email from {email_info['from']}, subject {email_info['subject']!r}. "
                   f"Invoice file: {invoice_file}. Review it and notify the owner."}],
        max_iterations=20,
    )
    async for message in runner:
        for block in message.content:
            if block.type == "tool_use":
                args = ", ".join(f"{k}={str(v)[:60]!r}" for k, v in block.input.items())
                print(f"  Claude -> {block.name}({args})")
    # Safety net: if Claude stopped without notifying, send the rule result (the tool ignores repeats)
    sent = await call(mcp, "send_approval_notification", invoice_file=invoice_file)
    if sent.get("status") != "already notified":
        print(f"  (Claude did not notify; sent the rule result: {sent['status']})")


async def run(args, cfg: dict) -> None:
    env = dict(os.environ)
    env.update({"CONTRACTS_FOLDER": cfg["contracts"], "INBOX_MODE": cfg["inbox_mode"],
                "INBOX_FOLDER": cfg["inbox_folder"]})
    use_claude = cfg["use_claude"] == "yes" or (cfg["use_claude"] == "auto" and claude_available())
    server = StdioServerParameters(command=sys.executable,
                                   args=[str(ROOT / "src" / "mcp_server_invoices.py")], env=env)
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as mcp:
            await mcp.initialize()
            tools = (await mcp.list_tools()).tools
            print(f"{AGENT} connected to MCP server. Tools: {[t.name for t in tools]}")
            print(f"Mode: {'Claude agent' if use_claude else 'rules only (no Claude credentials)'}; "
                  f"inbox: {cfg['inbox_mode'] if cfg['inbox_mode'] == 'folder' else cfg['address']}; "
                  f"notify: {cfg['notify_to'] or '(saved to outputs/outbox)'}")
            while True:
                try:
                    emails = await call(mcp, "new_invoice_emails")
                except Exception as exc:
                    print(f"[{dt.datetime.now():%H:%M}] could not read the inbox: {exc}")
                    emails = []
                for em in emails:
                    print(f"\nEmail: {em['subject']!r} from {em['from']}")
                    for sk in em.get("skipped", []):
                        print(f"  skipped {sk['file']}: {sk['reason']}")
                    for f in em["invoice_files"]:
                        try:
                            if use_claude and cfg["claude_for"] == "flagged":
                                await process_rules_first(mcp, tools, f, em)
                            elif use_claude:
                                await process_with_claude(mcp, tools, f, em)
                            else:
                                await process_rules_only(mcp, f)
                        except Exception as exc:
                            print(f"  could not process {f}: {type(exc).__name__}: {exc}")
                print(f"[{dt.datetime.now():%H:%M}] inbox checked: "
                      f"{sum(1 for e in emails if e['invoice_files'])} new invoice email(s), "
                      f"{sum(len(e.get('skipped', [])) for e in emails)} attachment(s) skipped")
                if args.once:
                    return
                await asyncio.sleep(cfg["poll_minutes"] * 60)


def check_setup(cfg: dict) -> None:
    import imaplib
    import smtplib
    import ssl

    from contract_library import ContractLibrary
    ok = True
    print("1. Contracts folder:", cfg["contracts"] or "(CONTRACTS_FOLDER not set)")
    try:
        lib = ContractLibrary(cfg["contracts"])
        print(lib.summary() or "   No contracts recognised.")
        for s in lib.skipped:
            print("   skipped:", s)
        ok &= bool(lib.docs)
    except Exception as exc:
        print("   PROBLEM:", exc)
        ok = False
    if cfg["inbox_mode"] == "folder":
        print("\n2. Inbox: folder mode,", cfg["inbox_folder"], "(no email is read or sent)")
    else:
        print("\n2. Gmail:", cfg["address"] or "(GMAIL_ADDRESS not set)")
        try:
            if not (cfg["address"] and cfg["password"]):
                raise ValueError("GMAIL_ADDRESS or GMAIL_APP_PASSWORD is empty in .env")
            with imaplib.IMAP4_SSL(cfg["imap_host"]) as imap:
                imap.login(cfg["address"], cfg["password"])
            print("   Reading mail (IMAP): OK")
            with smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=30) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(cfg["address"], cfg["password"])
            print("   Sending mail (SMTP): OK")
        except Exception as exc:
            print(f"   PROBLEM: {exc}\n   GMAIL_APP_PASSWORD must be the 16-letter app password, "
                  "not your normal Gmail password.")
            ok = False
    print("\n3. Notifications go to:", cfg["notify_to"] or "(not set)")
    model = os.environ.get("CLAUDE_MODEL", "").strip() or MODEL
    if cfg["use_claude"] == "no":
        print("\n4. Claude: switched off (USE_CLAUDE=no), rules-only mode")
    elif not claude_available():
        print("\n4. Claude: no credentials found, rules-only mode (still works)")
    else:
        print(f"\n4. Claude: credentials found; testing them with model {model} ...")
        try:
            from anthropic import Anthropic
            Anthropic().models.retrieve(model)
            print("   Claude API: OK" + ("  (Claude reviews only invoices the rules flag)"
                                         if cfg["claude_for"] == "flagged" else ""))
        except Exception as exc:
            print(f"   PROBLEM: {type(exc).__name__}: {str(exc)[:200]}\n   Check ANTHROPIC_API_KEY in .env "
                  "(a fresh key from console.anthropic.com) and CLAUDE_MODEL. A 401 error means the key "
                  "is wrong or was deleted.")
            ok = False
    print("\nAll good. Run:  python src\\email_agent.py" if ok else "\nFix the PROBLEM lines, then run this again.")


def main() -> None:
    ap = argparse.ArgumentParser(description="Payment Specialist Agent: invoice emails -> contract check -> notification")
    ap.add_argument("--once", action="store_true", help="check the inbox once and stop")
    ap.add_argument("--folder", metavar="FOLDER", help="use PDFs in FOLDER as the inbox; send nothing")
    ap.add_argument("--contracts", metavar="FOLDER", help="contracts folder (overrides CONTRACTS_FOLDER)")
    ap.add_argument("--no-claude", action="store_true", help="rules only, even if Claude is set up")
    ap.add_argument("--check-setup", action="store_true", help="test the settings and stop")
    args = ap.parse_args()

    cfg = load_settings()
    if args.contracts:
        cfg["contracts"] = args.contracts
    if args.folder:
        cfg["inbox_mode"], cfg["inbox_folder"] = "folder", str(Path(args.folder).resolve())
    if args.no_claude:
        cfg["use_claude"] = "no"
    if args.check_setup:
        return check_setup(cfg)
    if not cfg["contracts"]:
        sys.exit("Set CONTRACTS_FOLDER in .env (the folder with your MSA, SOW and change order files).")
    if not Path(cfg["contracts"]).is_dir():
        sys.exit(f"CONTRACTS_FOLDER not found: {cfg['contracts']}")
    if cfg["inbox_mode"] == "gmail" and not (cfg["address"] and cfg["password"]):
        sys.exit("Set GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env first (README, step 3).")
    try:
        asyncio.run(run(args, cfg))
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
