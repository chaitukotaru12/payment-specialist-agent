"""Rule-based invoice checks against the structured data (CSV files).

These are the fast, cheap, deterministic checks any finance system can run.
They catch candidates but cannot judge them: a rule sees "role not in SOW",
it cannot see that a signed change order added that role last month.
That judgement is the agent's job, using the contract documents.
"""
from pathlib import Path

import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "data"


class OutsourcingData:
    def __init__(self, folder: Path = DATA):
        self.invoices = pd.read_csv(folder / "invoices.csv").fillna("")
        self.pos = pd.read_csv(folder / "purchase_orders.csv")
        self.rates = pd.read_csv(folder / "rate_card.csv")
        self.sow = pd.read_csv(folder / "sow_lines.csv")

    def invoice(self, invoice_id: str) -> dict | None:
        rows = self.invoices[self.invoices.invoice_id == invoice_id.strip().upper()]
        if rows.empty:
            return None
        # The answer key stays hidden from the agent, so it cannot "cheat"
        return rows.iloc[0].drop("planted_error").to_dict()

    def po(self, po_number: str) -> dict | None:
        rows = self.pos[self.pos.po_number == po_number.strip().upper()]
        if rows.empty:
            return None
        po = rows.iloc[0].to_dict()
        po["sow_roles"] = self.sow[self.sow.po_number == po["po_number"]][
            ["role", "budgeted_hours"]].to_dict("records")
        return po

    def check(self, invoice_id: str) -> dict:
        """Run every rule on one invoice line and return the findings."""
        inv = self.invoice(invoice_id)
        if inv is None:
            return {"invoice_id": invoice_id, "error": "invoice not found"}
        findings = []
        po = self.po(inv["po_number"])
        if po is None:
            findings.append({"rule": "unknown_po",
                             "detail": f"{inv['po_number']} is not a purchase order in the system"})
        else:
            if po["vendor"] != inv["vendor"]:
                findings.append({"rule": "vendor_mismatch",
                                 "detail": f"{inv['po_number']} was issued to {po['vendor']}"})
            if inv["role"] not in {r["role"] for r in po["sow_roles"]}:
                findings.append({"rule": "role_not_in_sow",
                                 "detail": f"{inv['role']} is not in the SOW budget for {inv['po_number']}"})
        card = self.rates.query("vendor == @inv['vendor'] and role == @inv['role']")
        if not card.empty and inv["hourly_rate"] > card.hourly_rate.iloc[0]:
            agreed = int(card.hourly_rate.iloc[0])
            pct = (inv["hourly_rate"] - agreed) / agreed * 100
            findings.append({"rule": "rate_above_card",
                             "detail": f"billed {inv['hourly_rate']}/h vs Schedule A {agreed}/h (+{pct:.1f}%)",
                             "overbilled_amount": int((inv["hourly_rate"] - agreed) * inv["hours"])})
        if inv["amount"] != inv["hours"] * inv["hourly_rate"]:
            findings.append({"rule": "arithmetic", "detail": "amount is not hours x rate"})
        return {"invoice": inv, "findings": findings,
                "status": "flagged" if findings else "passes_rules"}

    def flagged(self) -> list[dict]:
        out = []
        for inv_id in self.invoices.invoice_id:
            result = self.check(inv_id)
            if result["findings"]:
                out.append({"invoice_id": inv_id, "vendor": result["invoice"]["vendor"],
                            "amount": int(result["invoice"]["amount"]),
                            "rules": [f["rule"] for f in result["findings"]]})
        return out
