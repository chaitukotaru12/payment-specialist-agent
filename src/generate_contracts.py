"""Write the synthetic contract documents the agent searches (the "R" in RAG).

Creates markdown files in contracts/:
  MSA_<vendor>.md            one Master Services Agreement per CRO / vendor
  SOW_<po>.md                one Statement of Work per purchase order
  CO_<po>-<n>.md             change orders that amend a SOW

Everything here is invented for learning. The vendor names, studies,
clauses and numbers are not taken from any real contract.

Four change orders are planted on purpose so the demo has a story:
  CO-4504-01  executed: adds Biostatistician to PO-4504  -> clears INV-1003
  CO-4502-01  executed: raises CRA rate on PO-4502 to 131 -> clears INV-1015
  CO-4501-01  DRAFT, never signed: would add Data Manager  -> INV-1048 stays a problem
  CO-4503-01  executed: adds 60 Medical Writer hours        -> a distractor, matches nothing
A rule-based check cannot see any of this. Only reading the documents can.
"""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA, OUT = ROOT / "data", ROOT / "contracts"
OUT.mkdir(exist_ok=True)

rate_card = pd.read_csv(DATA / "rate_card.csv")
pos = pd.read_csv(DATA / "purchase_orders.csv")
sow = pd.read_csv(DATA / "sow_lines.csv")

# Vendor-specific terms, so the agent has to read the right MSA
MSA_TERMS = {
    "Northbridge Clinical": {"id": "MSA-NBC-2025", "payment_days": 45, "escalation": "3%",
                             "dispute_days": 15, "travel": "at cost, no mark-up"},
    "Helix Lab Services": {"id": "MSA-HLX-2025", "payment_days": 60, "escalation": "2.5%",
                           "dispute_days": 10, "travel": "at cost plus 5% handling fee"},
    "Vantage Data Partners": {"id": "MSA-VDP-2025", "payment_days": 30, "escalation": "3.5%",
                              "dispute_days": 20, "travel": "at cost, no mark-up"},
}


def slug(text: str) -> str:
    return text.replace(" ", "_")


def write_msa(vendor: str, t: dict) -> None:
    rates = rate_card[rate_card.vendor == vendor]
    table = "\n".join(f"| {r.role} | {r.hourly_rate} |" for r in rates.itertuples())
    text = f"""# Master Services Agreement {t['id']}
Sponsor: Aurora Biopharma (fictional) | Vendor: {vendor} | Effective: 1 January 2025 | Term: 3 years
SYNTHETIC DOCUMENT FOR TRAINING. NOT A REAL CONTRACT.

## Section 4.1 Fees and Schedule A rates
Vendor shall charge for time-and-materials services at the hourly rates in Schedule A.
Schedule A rates are fixed for each calendar year. Vendor may increase rates once per year,
on 1 January, by no more than {t['escalation']}, and only after 60 days' written notice.
A rate that differs from Schedule A is payable only if an executed Change Order states the new rate.

## Section 4.2 Out-of-scope work
Vendor shall not start work on a role, task or deliverable that is not listed in the relevant
Statement of Work unless a Change Order has been signed by both parties first.
Work performed before a Change Order is executed is at Vendor's own risk and is not payable.
A draft or unsigned Change Order has no effect.

## Section 5.1 Invoicing requirements
Vendor shall invoice monthly in arrears. Each invoice line must reference a valid Sponsor
purchase order (PO) number issued for the study, the role, the hours and the Schedule A rate.
Invoices that do not cite a valid PO issued to Vendor will be returned unpaid and are not
considered received for the purpose of payment terms.

## Section 5.2 Payment terms
Sponsor shall pay undisputed amounts within {t['payment_days']} days of receipt of a correct invoice.

## Section 5.3 Disputed invoices
Sponsor may dispute all or part of an invoice by written notice within {t['dispute_days']} business days
of receipt, stating the reason. Sponsor shall pay the undisputed portion on time.
Vendor shall issue a credit note or corrected invoice within 10 business days of agreement.

## Section 6.1 Pass-through costs
Travel and other pass-through costs are reimbursed {t['travel']}, with receipts, and only if
budgeted in the Statement of Work.

## Section 9.2 Order of precedence
If documents conflict, the order of precedence is: (1) an executed Change Order, (2) the
Statement of Work, (3) this Agreement, (4) Schedule A.

## Schedule A Hourly rates (USD)
| Role | Hourly rate |
|---|---|
{table}
"""
    (OUT / f"MSA_{slug(vendor)}.md").write_text(text, encoding="utf-8")


def write_sow(po) -> None:
    lines = sow[sow.po_number == po.po_number]
    table = "\n".join(f"| {r.role} | {r.budgeted_hours} |" for r in lines.itertuples())
    msa_id = MSA_TERMS[po.vendor]["id"]
    text = f"""# Statement of Work for {po.po_number}
Study: {po.study} | Vendor: {po.vendor} | Governed by: {msa_id} | Currency: {po.currency}
SYNTHETIC DOCUMENT FOR TRAINING. NOT A REAL CONTRACT.

## Scope of services
{po.vendor} will provide the roles below for {po.study}, a fictional Phase II study.
Only the roles listed in the budget table are in scope under {po.po_number}.
Any other role needs a Change Order under Section 4.2 of {msa_id} before work starts.

## Budgeted roles and hours
| Role | Budgeted hours |
|---|---|
{table}

## Rates
Rates are the Schedule A rates in {msa_id}, unless a Change Order to this SOW states otherwise.
"""
    (OUT / f"SOW_{po.po_number}.md").write_text(text, encoding="utf-8")


CHANGE_ORDERS = {
    "CO_PO-4504-01": """# Change Order CO-4504-01 to SOW for PO-4504
Vendor: Helix Lab Services | Study: STUDY-202 | Governed by: MSA-HLX-2025
Status: EXECUTED. Signed by Sponsor and Vendor on 28 August 2026. Effective 1 September 2026.
SYNTHETIC DOCUMENT FOR TRAINING. NOT A REAL CONTRACT.

## Reason for change
An unplanned interim analysis was requested by the study's Data Monitoring Committee.

## Change to scope
Adds the role Biostatistician to PO-4504 with 120 budgeted hours.
The Biostatistician is billed at the Schedule A rate of 182 USD per hour.
All other terms of the SOW are unchanged.
""",
    "CO_PO-4502-01": """# Change Order CO-4502-01 to SOW for PO-4502
Vendor: Northbridge Clinical | Study: STUDY-202 | Governed by: MSA-NBC-2025
Status: EXECUTED. Signed by Sponsor and Vendor on 15 August 2026. Effective 1 September 2026.
SYNTHETIC DOCUMENT FOR TRAINING. NOT A REAL CONTRACT.

## Reason for change
Three new oncology sites were added with longer monitoring visits and more travel time.

## Change to rates
The Clinical Research Associate rate on PO-4502 changes from 118 to 131 USD per hour
for all monitoring work performed from 1 September 2026. Budgeted hours stay at 300.
All other terms of the SOW are unchanged.
""",
    "CO_PO-4501-01": """# Change Order CO-4501-01 to SOW for PO-4501
Vendor: Northbridge Clinical | Study: STUDY-101 | Governed by: MSA-NBC-2025
Status: DRAFT. Sent by Vendor for review on 2 October 2026. NOT SIGNED by Sponsor.
SYNTHETIC DOCUMENT FOR TRAINING. NOT A REAL CONTRACT.

## Reason for change
Vendor proposes adding data management support for database lock.

## Proposed change to scope
Would add the role Data Manager to PO-4501 with 150 budgeted hours at the Schedule A rate.
This change order takes effect only when signed by both parties.
""",
    "CO_PO-4503-01": """# Change Order CO-4503-01 to SOW for PO-4503
Vendor: Helix Lab Services | Study: STUDY-101 | Governed by: MSA-HLX-2025
Status: EXECUTED. Signed by Sponsor and Vendor on 3 September 2026. Effective 10 September 2026.
SYNTHETIC DOCUMENT FOR TRAINING. NOT A REAL CONTRACT.

## Reason for change
Additional clinical study report appendices were requested by the regulator.

## Change to scope
Adds 60 hours to the Medical Writer budget on PO-4503 (new total 260 hours).
Rates are unchanged.
""",
}

if __name__ == "__main__":
    for vendor, terms in MSA_TERMS.items():
        write_msa(vendor, terms)
    for po in pos.itertuples():
        write_sow(po)
    for name, text in CHANGE_ORDERS.items():
        (OUT / f"{name}.md").write_text(text, encoding="utf-8")
    print(f"wrote {len(list(OUT.glob('*.md')))} documents to contracts/")
