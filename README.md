# Payment Specialist Agent: clinical outsourcing AI (RAG + MCP + Claude)

**Payment Specialist Agent** is an AI agent that reviews CRO and clinical vendor invoices the way a clinical outsourcing
analyst does: it checks each invoice line against the purchase order, SOW budget and rate
card, then **reads the contracts** (MSAs, SOWs, change orders) before deciding what to pay,
what to dispute and why, citing the clause behind every decision.

I built it to learn the three ideas behind most enterprise AI work today, by applying them to
the work I know: **RAG**, **MCP** and **agents**.

> All vendors, studies, contracts and numbers are synthetic. Nothing comes from a real
> company or contract.

![Workflow and estimated running cost](docs/workflow_and_cost.png)

---

## Email edition: invoice in, verdict out

The newest part of the project does the payment specialist's daily loop on its own:

1. A vendor emails an invoice (PDF or Word) to your mailbox. The subject does not matter.
2. The agent, running on your laptop, opens every new email with a PDF or Word attachment,
   reads the attachment and looks for a match in **your contracts folder** (MSAs, SOWs, change
   orders, as PDF or Word files): the PO, the SOW or change order number, or the vendor's name.
   An attachment that matches a contract is treated as an invoice and checked against it.
   Anything else (a contract, a newsletter, an invoice for work you have no contract for) is
   skipped and written to the log, so you can see what was ignored and why.
3. It emails **you**: *VERIFIED, ready for your approval*, or *NOT VERIFIED* with each problem,
   the amount at stake, and the exact contract clause quoted.
4. You decide. The agent never pays, approves, or writes to the vendor; its only outgoing
   email goes to you.

![How the Payment Specialist Agent checks an invoice](docs/how_it_works.png)

### Where RAG and MCP sit in it

**RAG ("look it up before you answer").** `src/contract_library.py` opens every file in the
contracts folder, splits it into clauses (MSA 6.4, 7.2 ...) and budget lines, and builds a
search index. When the agent needs to know whether a change order lets the vendor invoice, it
searches the index, gets back the few clauses that matter, and quotes them. It also records
whether each document is **executed or still a draft**, because an unsigned change order
supports nothing.

**MCP ("a standard plug for AI tools").** `src/mcp_server_invoices.py` turns each task a
payment specialist does by hand into a named tool:

| Tool | The job it does |
|---|---|
| `new_invoice_emails` | Open the inbox, take new emails with a PDF or Word file (any subject), keep the attachments that match a contract |
| `read_invoice` | Read the invoice (PDF or Word): number, vendor, PO, SOW, change orders, lines, total |
| `search_contracts` | RAG search over the contracts folder |
| `get_contract_clause` | The exact words of one clause, e.g. MSA 6.4 |
| `get_contract_status` | Is this SOW or change order executed, or a draft? |
| `check_invoice` | Every contract rule on the invoice, each finding with its clause |
| `send_approval_notification` | Email you the result (only you, never the vendor) |

**The agent.** `src/email_agent.py` starts the MCP server and gives the tools to Claude.
Claude decides which tool to call next for each invoice, for example "the rules flag CO-KCR-03,
let me check whether it is signed and what MSA 6.4 says", and finishes by sending you the
notification with its own short note. Without Claude API access the same script calls the same
tools in a fixed order (**rules-only mode**), so everything works for free; Claude adds the
judgement and the draft message to the vendor.

The checks (`src/invoice_checks.py`): PO belongs to an executed SOW, vendor matches the PO,
SOW and change orders quoted are in the folder and executed, milestone amounts match the SOW
payment schedule, task and pass-through codes exist with unit price within the contracted
unit cost, no handling or management fee on pass-throughs, arithmetic and totals, duplicate
invoice numbers.

The same seven tools also work inside Claude Desktop with no code: add a server entry as in
"Step 3, plug the MCP server into Claude Desktop" below, pointing at `src\mcp_server_invoices.py`,
then ask *"Check the new invoice emails against the contracts and tell me what to approve."*

### Three test invoices (synthetic)

`invoices/` holds two invoices from the fictional CRO Kestrelmont under PO-7101 and one from
Velorin under PO-7201, made by
`src/make_invoices.py` from the contract pack in `sample_contracts/`:

| Invoice | Total (USD) | What it contains | Result |
|---|---|---|---|
| KCR-INV-2026-1187 | 443,619.63 | SOW milestone M5 + November pass-throughs | **VERIFIED**, ready for approval |
| KCR-INV-2026-1204 | 53,374.01 | IDMC work under CO-KCR-03 (an unsigned draft) + 5% handling fee on travel | **NOT VERIFIED**: MSA 6.4 and 6.5 (draft CO, work started early), MSA 7.2 (no fees on pass-throughs). USD 10,726.88 can be approved, 42,647.13 disputed |
| VCS-INV-2026-0412 | 26,280.00 | Velorin, SOW task A6: 10 site initiation visits at 2,628.00 | **VERIFIED**, ready for approval |

### Set it up on Windows (about 20 minutes)

You need Windows, Python 3.11 or later, and a Gmail account. Type each line in the black
Command Prompt window and press Enter.

**Step 1. Install Python.** Download it from python.org. On the first installer screen, tick
**"Add python.exe to PATH"**.

**Step 2. Unzip this project** somewhere easy, for example your Desktop. Open the folder,
click the address bar at the top, type `cmd` and press Enter. A Command Prompt opens in the
folder. Then:

```
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

**Step 3. Try it with no email at all** (uses the sample contracts and the three test invoices):

```
python src\email_agent.py --folder invoices --contracts sample_contracts --once
```

Open `outputs\folder_mode\outbox\`: the `.txt` files are the emails you would have received.

**Step 4. Make a Gmail app password.** The agent signs in to Gmail with an *app password*,
a separate 16-letter password that only this program uses and that you can delete at any time.
Go to myaccount.google.com > Security > turn on **2-Step Verification** if it is off. Then
search the account settings for **App passwords**, create one called "Payment agent", and copy
the 16 letters.

**Step 5. Fill in your settings.** In the Command Prompt:

```
copy .env.example .env
notepad .env
```

Set `CONTRACTS_FOLDER` to your contracts folder (in File Explorer, Shift + right-click the
folder > *Copy as path*, then paste), `GMAIL_ADDRESS` to the mailbox the invoices go to, and
`GMAIL_APP_PASSWORD` to the 16 letters. Save and close. `.env` stays on your laptop: it is in
`.gitignore`, so it is never uploaded to GitHub.

**Step 6. Check the setup:**

```
python src\email_agent.py --check-setup
```

It lists the contracts it found (each marked executed or NOT EXECUTED) and tests the Gmail
sign-in. Fix any line marked PROBLEM.

**Step 7 (optional). Turn on Claude.** Rules-only mode needs nothing more. For the Claude
agent, sign in with `ant auth login` (Claude Console account, billed separately from a
claude.ai subscription), or paste an API key from console.anthropic.com into
`ANTHROPIC_API_KEY` in `.env`. `--check-setup` shows which mode will run.

**Step 8. Run it:**

```
python src\email_agent.py
```

Leave the window open; it checks the inbox every 5 minutes (Ctrl + C stops it). Now email one
of the invoice PDFs in `invoices\` to your Gmail address, with any subject. Within
a few minutes you receive the notification, with the invoice attached. Each email is handled
once (the log is `outputs\processed_invoices.csv`); sending the same invoice again is flagged
as a possible duplicate. Attachments that match no contract appear in the same log as
`SKIPPED`, with the reason.

### What has been tested, and what has not

**First live run, 6 December 2026.** On a Windows laptop, the three invoice PDFs were emailed
to a real Gmail inbox. The agent picked them up, and Claude worked through the MCP tools and
the RAG search over the contract pack to reach its verdicts:

| Invoice | Verdict | Why |
|---|---|---|
| KCR-INV-2026-1187 | VERIFIED | Milestone M5 and pass-throughs match the SOW |
| KCR-INV-2026-1204 | NOT VERIFIED | Work billed under CO-KCR-03, an unsigned draft, plus a 5% handling fee on travel. USD 10,726.88 of 53,374.01 can be approved |
| VCS-INV-2026-0412 | VERIFIED | USD 26,280.00 matches SOW line A6, 10 site initiation visits at 2,628.00 |

Each verdict arrived by email within minutes, with the clause behind every finding. Measured
cost was about USD 0.25 per invoice on Claude Opus; the default is now Claude Sonnet, which
costs less (set `CLAUDE_MODEL` in `.env` to change it). To cut cost further, set
`CLAUDE_FOR=flagged`: the free rule checks run first, and only invoices they cannot verify go
to Claude.

Automated tests (`pytest -q`, 14 tests): reading the contract pack as PDF and as Word; all three
invoices give the results above; folder mode end to end through the MCP server; the Gmail path
against a fake mailbox (search, download, notification, mark as read); attachments that match no
contract are skipped; Claude reviewing only flagged invoices; duplicate detection; the Claude tool loop against a fake Claude API.

Limits. This is a prototype tested on three synthetic invoices and one contract pack, not a
production system. The invoice reader handles the common "Label: value" layout and a
Code / Description / Reference / Qty / Unit price / Amount table; a real vendor's layout may
need the parser, or Claude, to read it. It has not been measured against a labelled set of
real invoices.

---

## The three ideas, in plain language

### 1. RAG (Retrieval-Augmented Generation): "look it up before you answer"

A language model knows a lot about the world, but nothing about *your* contracts. RAG fixes
that in two steps:

1. **Retrieve**: search your own documents and pull out the few passages relevant to the question.
2. **Generate**: give those passages to the model with the question, so it answers from
   your documents, and can quote them, instead of from memory.

It is the same thing an analyst does: before approving an out-of-scope charge, you open the
SOW and the change-order folder. In this project:

| RAG step | File | What it does here |
|---|---|---|
| Documents | `contracts/*.md` | 3 MSAs, 6 SOWs, 4 change orders |
| Chunking | `src/rag.py` `load_chunks()` | Splits each contract into one piece per clause, and keeps the document header (vendor, PO, **signed or draft**) on every piece |
| Indexing + search | `src/rag.py` `ContractIndex` | Ranks the pieces against a question with BM25, a keyword-scoring formula |
| Generation | `src/agent.py` | Claude reads the retrieved clauses and writes the decision with citations |

**Why chunk?** A model reads best when you give it the five relevant clauses, not five hundred pages.
**Why keep the header on each chunk?** A clause that says "adds Biostatistician" means nothing
if you lose the line saying the change order was never signed.

**Keyword search vs embeddings.** BM25 matches words, so a search for "CRA" will not find
"Clinical Research Associate". Production systems add *embeddings*: each chunk becomes a list
of numbers that captures its meaning, stored in a vector database, so "fee" can match "rate".
I kept BM25 because every line of it is readable; swapping in embeddings changes `rag.py` only.

### 2. MCP (Model Context Protocol): "a standard plug for AI tools"

Before MCP, every AI app needed its own custom code to reach each system (ERP, contract
repository, CTMS). MCP is an open standard, like USB-C for AI: you wrap your system **once**
as an MCP server, and any MCP-aware app can use it.

`src/mcp_server.py` is that server. It offers four tools:

| Tool | What it returns |
|---|---|
| `list_flagged_invoices` | Invoice lines that fail a rule (unknown PO, role not in SOW, rate above Schedule A) |
| `check_invoice` | One invoice line with every rule finding |
| `get_purchase_order` | PO, study and SOW roles with budgeted hours |
| `search_contracts` | The RAG search: best-matching contract clauses, with file and section |

The same server works with Payment Specialist Agent, with **Claude Desktop** (see below) or with
any other MCP client, with no code changes. That reuse is the point.

### 3. Agent: "the model decides the next step"

A plain chatbot answers once. An agent works in a loop:

```
   ┌──────────────────────────────────────────────────────────┐
   │  Claude: "INV-1003 is flagged role_not_in_sow.           │
   │           Is there a change order? Let me search."       │
   │        │ calls search_contracts("change order PO-4504…") │
   │        ▼                                                 │
   │  MCP server runs the tool ──► result goes back to Claude │
   │        │                                                 │
   │        ▼                                                 │
   │  Claude: "Executed CO adds the role. Next invoice…"      │
   └──────────── repeats until it has enough to answer ───────┘
```

Nobody wrote "for INV-1003, search for a change order" in the code. Claude chose that step
because the system prompt tells it flags are candidates and the contract decides.

---

## Why rules alone are not enough: the demo story

The rule checks (`src/checks.py`) flag 8 of 50 invoice lines, worth USD 42,543. A rules-only
process would hold all of it. Reading the contracts changes the answer:

| Invoice | Vendor | Amount | Rule flag | What the contracts say | Correct outcome |
|---|---|---|---|---|---|
| INV-1003 | Helix | 9,100 | role not in SOW | Executed **CO-4504-01** added Biostatistician, 120 h at 182/h | **Approve** |
| INV-1015 | Northbridge | 7,336 | rate above card | Executed **CO-4502-01** raised the CRA rate on PO-4502 to 131/h | **Approve** |
| INV-1025 | Helix | 2,223 | rate above card | No change order; MSA 4.1 caps billing at Schedule A (140/h) | **Partial**: pay 1,820, dispute 403 |
| INV-1048 | Northbridge | 5,405 | role not in SOW | CO-4501-01 exists but is a **draft, not signed**; MSA 4.2 says drafts have no effect | **Reject** |
| INV-1006 | Northbridge | 2,645 | unknown PO | MSA 5.1: no valid PO, return unpaid | **Reject** |
| INV-1007, 1019, 1043 | Vantage | 15,834 | unknown PO | MSA 5.1: no valid PO, return unpaid | **Reject** |

So Payment Specialist Agent releases **USD 16,436** that rules would have wrongly held, and backs each of the
remaining disputes with a clause. `CO-4503-01` is a distractor that matches no invoice. The
unsigned draft is the hardest case: a careless reader sees "adds Data Manager" and approves.

This table is my own reading of the synthetic contracts, as the answer key. Compare it with
Payment Specialist Agent's report in `outputs/review_report.md` after you run it.

---

## Run it

Needs Python 3.10 or later. On Windows, use `py` instead of `python` if `python` is not found.

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows   (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
```

**Step 1, no API key, no cost:** watch the MCP and RAG parts work.

```bash
python src/rag.py "change order PO-4501 Data Manager"    # just the search
python src/demo_offline.py INV-1048                       # MCP client + tools, by hand
pytest -q                                                 # 5 tests
```

**Step 2, run Payment Specialist Agent:** needs Claude API access from the Claude Console
(console.anthropic.com), which is billed separately from a claude.ai subscription.

```bash
ant auth login                 # or: set ANTHROPIC_API_KEY=sk-ant-...   (Windows cmd)
python src/agent.py            # reviews all flagged invoices, writes outputs/review_report.md
python src/agent.py "Why was INV-1003 flagged and should we pay it?"
```

You will see each tool call Payment Specialist Agent makes as it happens. A full review is a few dozen tool
calls on Claude Opus 5.5.

**Step 3, plug the MCP server into Claude Desktop** (no code, no API key): open Claude Desktop >
Settings > Developer > Edit Config, and add (use your own path):

```json
{
  "mcpServers": {
    "payment-specialist-agent": {
      "command": "C:\\path\\to\\payment-specialist-agent\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\payment-specialist-agent\\src\\mcp_server.py"]
    }
  }
}
```

Restart Claude Desktop, then ask: *"Which flagged Helix invoices should we dispute, and by when?"*
The same four tools now work inside Claude Desktop. That is MCP's reuse in practice.

---

## Project layout

```
contracts/            synthetic MSAs, SOWs, change orders (generated, then read by RAG)
data/                 invoices, POs, SOW lines, rate card (CSV; planted_error is the answer key)
src/generate_data.py      makes the CSVs
src/generate_contracts.py makes the contract documents
src/checks.py         rule-based checks on the structured data
src/rag.py            chunking + BM25 search over the contracts
src/mcp_server.py     the MCP server: four tools
src/agent.py          Payment Specialist Agent: Claude + the MCP tools in an agent loop
src/demo_offline.py   the same tools, called by hand, no API key
tests/test_tools.py   checks the rules and the retrieval

Email edition
sample_contracts/         synthetic CRO contract pack (2 MSAs, 2 SOWs, 6 change orders, PDF)
invoices/                 three synthetic invoice PDFs (two clean, one with planted issues)
src/make_invoices.py      makes those invoices
src/contract_library.py   reads a contracts folder (PDF/Word), clauses, budgets, status, RAG index
src/invoice_reader.py     invoice (PDF or Word) -> fields and line items
src/invoice_checks.py     contract rules, each finding with the clause it relies on
src/invoice_desk.py       the payment specialist's tasks (inbox, read, check, notify)
src/mcp_server_invoices.py  the MCP server: those tasks as seven tools
src/email_agent.py        the agent: watches the inbox, Claude drives the tools, emails you
src/notify.py             writes and sends the notification email
tests/test_email_flow.py  contract reading, all three invoices, fake Gmail mailbox
.env.example              settings template (copy to .env, never upload .env)
```

## What a real deployment would add

- **Real documents**: PDF contracts parsed into text, with embeddings and a vector database.
- **Real systems behind MCP**: ERP (POs, invoices), the contract repository and CTMS, read-only first.
- **Human in the loop**: Payment Specialist Agent drafts; an analyst approves every dispute before it goes to a vendor.
- **A real mailbox integration**: a shared AP mailbox through the Gmail or Microsoft Graph API with OAuth, instead of an app password, and the agent running on a server rather than a laptop.
- **Evaluation**: a labelled set of past invoices to measure how often Payment Specialist Agent's decision matches the analyst's.
- **Audit trail**: log every tool call and cited clause for GxP and SOX review.

## Built with

Claude (Sonnet 5.5 by default, Opus 5.5 optional) through the Anthropic Python SDK (tool runner and MCP helpers), the official
MCP Python SDK, pandas, pdfplumber, python-docx and reportlab. Synthetic data only.
