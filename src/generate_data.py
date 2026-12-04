"""Generate synthetic CRO procurement data for the invoice validation agent.

Creates four CSV files in data/:
  rate_card.csv        agreed hourly rates per vendor and role (from the MSA)
  purchase_orders.csv  approved POs, one per vendor and study
  sow_lines.csv        services each PO covers, with the budgeted hours
  invoices.csv         50 invoice lines, 8 with planted errors

All names and numbers are made up. The 'planted_error' column is the
answer key, so we can later measure how many errors our checks catch.
"""
import random
from pathlib import Path

import pandas as pd

random.seed(42)  # same "random" data every time, so results are repeatable
DATA = Path(__file__).resolve().parent.parent / "data"
DATA.mkdir(exist_ok=True)

vendors = ["Northbridge Clinical", "Helix Lab Services", "Vantage Data Partners"]
roles = {"Project Manager": 165, "Clinical Research Associate": 130,
         "Data Manager": 120, "Biostatistician": 185, "Medical Writer": 150}
studies = ["STUDY-101", "STUDY-202"]

# 1. Rate card: each vendor has slightly different agreed rates
rate_card = [{"vendor": v, "role": r, "hourly_rate": round(base * random.uniform(0.9, 1.1))}
             for v in vendors for r, base in roles.items()]
rate_card = pd.DataFrame(rate_card)

# 2. Purchase orders and 3. SOW lines
pos, sow = [], []
for i, (v, s) in enumerate([(v, s) for v in vendors for s in studies], start=1):
    po = f"PO-{4500 + i}"
    pos.append({"po_number": po, "vendor": v, "study": s, "currency": "USD"})
    for r in random.sample(list(roles), 3):  # each PO covers 3 roles
        sow.append({"po_number": po, "role": r, "budgeted_hours": random.choice([200, 300, 400])})
pos, sow = pd.DataFrame(pos), pd.DataFrame(sow)

# 4. Invoices: 50 lines, 8 of them (16%) with one planted error
error_lines = set(random.sample(range(1, 51), 8))
invoices = []
for n in range(1, 51):
    line = sow.sample(1, random_state=n).iloc[0]
    vendor = pos.loc[pos.po_number == line.po_number, "vendor"].iloc[0]
    rate = rate_card.query("vendor == @vendor and role == @line.role").hourly_rate.iloc[0]
    hours = random.randint(10, 60)
    po_number, role, error = line.po_number, line.role, ""
    if n in error_lines:
        error = random.choice(["rate_above_card", "role_not_in_sow", "unknown_po"])
        if error == "rate_above_card":
            rate = round(rate * random.uniform(1.08, 1.25))
        elif error == "role_not_in_sow":
            covered = set(sow.loc[sow.po_number == po_number, "role"])
            role = random.choice([r for r in roles if r not in covered])
            rate = rate_card.query("vendor == @vendor and role == @role").hourly_rate.iloc[0]
        else:
            po_number = "PO-9999"
    invoices.append({"invoice_id": f"INV-{1000 + n}", "vendor": vendor, "po_number": po_number,
                     "role": role, "hours": hours, "hourly_rate": rate,
                     "amount": hours * rate, "planted_error": error})
invoices = pd.DataFrame(invoices)

for name, df in [("rate_card", rate_card), ("purchase_orders", pos),
                 ("sow_lines", sow), ("invoices", invoices)]:
    df.to_csv(DATA / f"{name}.csv", index=False)
    print(f"wrote data/{name}.csv ({len(df)} rows)")
print("planted errors:", invoices.planted_error.value_counts().to_dict())
