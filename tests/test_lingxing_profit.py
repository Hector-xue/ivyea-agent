"""领星利润表只用合成响应，覆盖巡检和带缓存的优化器入口。"""
from __future__ import annotations

import time

import pytest


@pytest.mark.parametrize("sids, ids", [(7, [7]), ("7", [7]), (" 7, 15 ", [7, 15]), (["7", 15], [7, 15])])
def test_profit_normalizes_before_send(monkeypatch, sids, ids):
    from ivyea_agent import lingxing_datasets as ds

    args = {"sids": sids, "length": 2, "offset": 4}
    sent = []
    monkeypatch.setattr(ds, "call", lambda route, params, **kw: sent.append(params) or {"code": 0, "data": []})
    assert ds.fetch_dataset("asin_profit", args) == []
    assert sent == [{"sids": ids, "length": 2, "offset": 4}]
    assert all(type(v) is int for v in sent[0]["sids"])
    assert args["sids"] == sids


@pytest.mark.parametrize("bad", [None, "", [], "7,", "7, ,8", True, 1.5, 0, -1, "７", "7.2",
                                 ["7", False], [7, "bad"], [7, None], [["7"]], {"7": 1}])
def test_invalid_profit_scope_never_sent_or_cached(ivyea_home, monkeypatch, bad):
    from ivyea_agent import lingxing_cache as cache, lingxing_datasets as ds

    monkeypatch.setattr(ds, "call", lambda *a, **kw: pytest.fail("unexpected request"))
    for fetch in (ds.fetch_dataset, cache.fetch_dataset):
        with pytest.raises(ds.LingXingError):
            fetch("asin_profit", {"sids": bad})
    assert not cache._DB.exists()


def test_profit_never_drops_filter(monkeypatch):
    from ivyea_agent import lingxing_datasets as ds

    monkeypatch.setattr(ds, "call", lambda *a, **kw: pytest.fail("unexpected request"))
    for params in ({}, {"sid": 7}, {"sid": 8, "sids": [7]}):
        with pytest.raises(ds.LingXingError):
            ds.fetch_dataset("asin_profit", params)


@pytest.mark.parametrize("error", [
    {"code": 1, "message": "synthetic failure", "data": None},
    {"code": "1", "data": []},
    {"code": 0, "success": False, "data": []},
    {"code": 0, "success": "false", "data": []},
    {"code": 0, "error": "denied", "data": []},
    {"code": 0, "data": {"error": "denied", "list": []}},
    {"code": 0, "data": [{}]},
    {"code": 0, "data": [{"asin": "SYNTHETIC", "totalSalesAmount": None}]},
    {"code": 0, "data": [{"sid": 8, "asin": "SYNTHETIC", "totalSalesAmount": "100"}]},
    {"code": 0, "data": [{"sid": "7,8", "grossRate": "40"}]},
    {"code": 0, "data": [{"sid": None, "grossRate": "40"}]},
    {"code": 0, "data": None},
    {"code": 200, "data": {}},
    {"code": 0, "data": {"list": [None]}},
    {"code": 0, "data": {"list": "bad"}},
    {"data": []},
])
def test_failed_profit_is_a_gap_and_never_cached(ivyea_home, monkeypatch, error):
    from ivyea_agent import lingxing_cache as cache, lingxing_datasets as ds, metrics
    from ivyea_agent.datasources.lingxing_source import LingxingSource

    monkeypatch.setattr(ds, "call", lambda *a, **kw: error)
    monkeypatch.setattr(metrics, "sources_for", lambda _: [LingxingSource()])
    args = ("profit.asin", {"sid": 7}, metrics.Window(("2026-01-01",)))
    result = metrics.get_metric(*args)
    assert result.gap is not None and result.provenance is None
    with pytest.raises(ds.LingXingError):
        cache.fetch_dataset("asin_profit", {"sids": [7]})
    assert cache.clear() == 0
    monkeypatch.setattr(ds, "call", lambda *a, **kw: {"code": "200", "data": {"list": []}})
    empty = metrics.get_metric(*args)
    assert empty.rows == [] and empty.gap is None and empty.provenance.row_count == 0


def test_profit_provider_error_is_redacted(ivyea_home, monkeypatch):
    from ivyea_agent import lingxing_cache as cache, lingxing_datasets as ds, metrics
    from ivyea_agent.datasources.lingxing_source import LingxingSource

    def fail(*a, **kw):
        raise ds.LingXingError("private-provider-body")

    monkeypatch.setattr(ds, "call", fail)
    monkeypatch.setattr(metrics, "sources_for", lambda _: [LingxingSource()])
    result = metrics.get_metric("profit.asin", {"sid": 7}, metrics.Window(("2026-01-01",)))
    assert result.gap and "private-provider-body" not in result.gap.reason
    with pytest.raises(ds.LingXingError, match="^领星 ASIN 利润查询失败$"):
        cache.fetch_dataset("asin_profit", {"sids": 7})
    assert cache.clear() == 0


def test_profit_single_store_rejects_multiple_before_send(ivyea_home, monkeypatch):
    from ivyea_agent import lingxing_datasets as ds, lingxing_optimizer as opt, metrics
    from ivyea_agent.datasources.lingxing_source import LingxingSource

    monkeypatch.setattr(ds, "call", lambda *a, **kw: pytest.fail("unexpected request"))
    monkeypatch.setattr(metrics, "sources_for", lambda _: [LingxingSource()])
    assert metrics.get_metric("profit.asin", {"sid": "7,8"}, metrics.Window(("2026-01-01",))).gap
    assert opt._store_margin("7,8") is None


def test_profit_explicit_multi_and_implicit_single_scope(monkeypatch):
    from ivyea_agent import lingxing_datasets as ds, metrics
    from ivyea_agent.datasources.lingxing_source import LingxingSource

    rows = [{"sid": "7", "asin": "SYNTHETIC", "totalSalesAmount": 0}, {"sid": 8, "grossProfit": -1}]
    monkeypatch.setattr(ds, "call", lambda *a, **kw: {"code": 0, "success": True, "error": "", "data": rows})
    assert ds.fetch_dataset("asin_profit", {"sids": "7,8"}) == rows
    with pytest.raises(ds.LingXingError):
        ds.fetch_dataset("asin_profit", {"sids": "7,9"})
    rows[:] = [{"asin": "SYNTHETIC", "totalSalesAmount": "125.5"}]
    got = LingxingSource().fetch("profit.asin", {"sid": 7}, metrics.Window(("2026-01-01",)))
    assert got[0]["sid"] == 7 and got[0]["sales_amount"] == 125.5


def test_optimizer_bypasses_old_false_empty_and_caches_valid_result(ivyea_home, monkeypatch):
    from ivyea_agent import lingxing_cache as cache, lingxing_datasets as ds, lingxing_optimizer as opt

    legacy = {"sids": "7"}
    conn = cache._conn()
    conn.execute("INSERT INTO cache VALUES (?, ?, ?)", (cache._key("asin_profit", legacy), time.time(), "[]"))
    conn.commit()
    conn.close()
    sent = []

    def respond(route, params, **kwargs):
        sent.append(params)
        return {"code": 200, "data": {"list": [{"grossRate": "40"}]}}

    monkeypatch.setattr(ds, "call", respond)
    assert cache.fetch_dataset("asin_profit", legacy) == [{"grossRate": "40"}]
    assert cache.fetch_dataset("asin_profit", {"sids": [7]}) == [{"grossRate": "40"}]
    assert opt._store_margin(7) == 0.4
    assert len(sent) == 2 and all(p["sids"] == [7] for p in sent)


def test_other_datasets_keep_their_wire_formats(monkeypatch):
    from ivyea_agent import lingxing_datasets as ds

    sent = []
    monkeypatch.setattr(ds, "call", lambda route, params, **kw: sent.append(params) or {"code": 1, "data": []})
    assert ds.fetch_dataset("fba_stock", {"sid": "7"}) == []
    assert sent == [{"sid": "7"}]
