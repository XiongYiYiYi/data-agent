from app.modules.analysis.intent import merge_query

ORDER = [{"field": "gmv", "direction": "desc"}]


def test_switching_to_trend_drops_ranking() -> None:
    previous = {"metrics": ["gmv"], "dimensions": ["product"], "order_by": ORDER, "limit": 5}
    assert merge_query(previous, {"dimensions": ["time"]})["order_by"] == []
    assert merge_query(previous, {"dimensions": ["time"], "order_by": ORDER})["order_by"] == ORDER
    ranked = {**previous, "dimensions": ["time"]}
    assert merge_query(ranked, {"dimensions": ["time"]})["order_by"] == ORDER
