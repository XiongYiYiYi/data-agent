"""推理说明中的数值归属。"""

from fractions import Fraction

import pytest

from app.modules.analysis.gather import Evidence
from app.modules.report.answer import CheckError
from app.modules.report.attribution import label_reason, reason_slots, slot_labels


def evidence(by_gmv: bool = False) -> Evidence:
    facts = {"units_change": Fraction(-1), "share": Fraction(1, 2)}
    return Evidence("stockout", "inventory", "华南 空气炸锅", {}, dict(facts), [], by_gmv=by_gmv)


def test_label_reason() -> None:
    labels = slot_labels(evidence(), "gmv")
    assert label_reason("销量随之{units_change}", labels) == "销量随之{units_change}"
    assert label_reason("出现断货，{units_change}", labels) == "出现断货，销量{units_change}"
    with pytest.raises(CheckError):
        label_reason("销量上升{units_change}", labels)


def test_share_basis() -> None:
    assert reason_slots(evidence(), "gmv", 7)["share"] == "50.00%"
    assert reason_slots(evidence(True), "conversion_rate", 7)["share"] == "50.00%（按 GMV 计）"
