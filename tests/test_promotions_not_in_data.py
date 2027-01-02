"""With no promotion cost in the data, both promotion pages say so and calculate nothing (owner, 2027-01-01)."""
from __future__ import annotations

import pytest

from decisions import pricing_power, promo_roi


@pytest.mark.parametrize("page,args,reader", [
    (promo_roi, ("All Retailers", None), "get_promo_roi_data"),
    (promo_roi, ("Walmart", "CHP-AS-001"), "get_promo_roi_data"),
    (pricing_power, ("All Retailers", None, None, None), "get_pricing_data"),
    (pricing_power, ("Walmart", "Specific SKU", None, "CHP-AS-001"), "get_pricing_data"),
])
def test_the_page_says_not_in_this_data_and_reads_no_promotion(monkeypatch, page, args, reader):
    monkeypatch.setattr(page, "promotions_are_priced", lambda: False)
    monkeypatch.setattr(page, reader, lambda *a: pytest.fail("a figure was calculated"))
    shown = str(page.layout(*args))
    assert "Not in this data: what the promotions cost" in shown and "$" not in shown and "%" not in shown


def test_with_costs_in_the_data_the_page_goes_on_to_its_figures(monkeypatch):
    monkeypatch.setattr(promo_roi, "promotions_are_priced", lambda: True)
    monkeypatch.setattr(promo_roi, "get_promo_roi_data", lambda *a: (__import__("pandas").DataFrame(), 0))
    assert "No promotions found" in str(promo_roi.layout("All Retailers", None))
