"""Run with: pytest -q   (no API key needed)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from checks import OutsourcingData  # noqa: E402
from rag import ContractIndex, load_chunks  # noqa: E402

data = OutsourcingData()
index = ContractIndex(load_chunks())


def test_rules_flag_exactly_the_planted_errors():
    planted = set(data.invoices[data.invoices.planted_error != ""].invoice_id)
    assert {f["invoice_id"] for f in data.flagged()} == planted


def test_answer_key_is_hidden_from_the_agent():
    assert "planted_error" not in data.check("INV-1003")["invoice"]


def test_retrieval_finds_the_executed_change_order():
    top = index.search("change order PO-4504 Biostatistician", k=1)[0][1]
    assert top.source == "CO_PO-4504-01.md" and "EXECUTED" in top.text


def test_retrieval_finds_the_unsigned_draft():
    top = index.search("change order PO-4501 Data Manager Northbridge", k=1)[0][1]
    assert top.source == "CO_PO-4501-01.md" and "NOT SIGNED" in top.text


def test_retrieval_finds_vendor_payment_terms():
    hits = [c for _, c in index.search("Helix Lab Services payment terms", k=3)]
    assert any(c.source == "MSA_Helix_Lab_Services.md" and "60 days" in c.text for c in hits)
