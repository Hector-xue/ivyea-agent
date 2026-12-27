"""检索索引：增量同步、热路径不重建、稠密档开关。"""
from __future__ import annotations

import pytest


@pytest.fixture()
def index(ivyea_home):
    from ivyea_agent import retrieval_index
    return retrieval_index


def test_second_sync_reuses_everything(index):
    """增量的全部意义：没变的分块不重编。

    原来是"整张表删掉重来"，改一个字也要把上千个分块全部重新编码——稀疏下只是浪费，
    稠密下就是每次改动卡几分钟，这才是稠密向量一直上不了的真正原因。
    """
    first = index.sync_incremental()
    assert first["encoded"] > 0
    second = index.sync_incremental()
    assert second["encoded"] == 0
    assert second["reused"] == first["encoded"]
    assert second["changed"] is False


def test_changed_card_only_reencodes_its_own_chunks(index, monkeypatch):
    """改一张卡，只该重编这张卡的分块，别的原样留着。"""
    index.sync_incremental()
    from ivyea_agent import knowledge

    real_read_body = knowledge._read_body

    def patched(card):
        body = real_read_body(card)
        if card["id"] == "listing.product_detail_page":
            body += "\n新增一句用于触发重编。"
        return body

    monkeypatch.setattr(index.knowledge, "_read_body", patched)
    result = index.sync_incremental()
    assert result["encoded"] > 0
    # 绝大多数分块必须是复用的，否则等于又退回全量重建
    assert result["reused"] > result["encoded"] * 5


def test_removed_source_drops_its_chunks(index, monkeypatch):
    index.sync_incremental()
    before = index.status()["chunks"]
    real_list = index.knowledge.list_cards

    monkeypatch.setattr(index.knowledge, "list_cards", lambda: real_list()[:5])
    result = index.sync_incremental()
    assert result["removed"] > 0
    assert index.status()["chunks"] < before


def test_search_never_rebuilds_on_hot_path(index, monkeypatch):
    """搜索是热路径（提示词注入每条消息都走），绝不能在里面重建索引。"""
    called = {"n": 0}

    def boom(*args, **kwargs):
        called["n"] += 1
        raise AssertionError("search 不该触发重建")

    monkeypatch.setattr(index, "rebuild", boom)
    monkeypatch.setattr(index, "sync_incremental", boom)
    # 索引还没建过：应当直接返回空，而不是当场重建
    assert index.search("广告花了钱不出单", 5) == []
    assert called["n"] == 0


def test_dense_is_off_by_default(index):
    """默认必须是关的：打开后第一次同步要把全部分块过一遍模型。

    那种一次性开销不该藏在用户随便一条命令里发生。
    """
    assert index.dense_enabled() is False
    result = index.sync_incremental()
    assert result["dense"] is False


def test_dense_toggle_changes_signature(index):
    """换档位要让签名变，否则开了稠密也不会重编，等于开关无效。"""
    from ivyea_agent import config

    sparse_sig = index._vector_signature("some chunk text")
    config.set_setting(index.DENSE_SETTING, True)
    if not index.dense_enabled():
        pytest.skip("本机没有可用的 dense 后端")
    assert index._vector_signature("some chunk text") != sparse_sig


def test_query_encoding_follows_stored_vector_kind(index):
    """查询侧必须按分块实际存的种类编码。

    `cosine` 在 kind 不一致时直接返 0——存了稠密却拿稀疏查询去比，整个索引会**静默**
    失效：不报错、只是永远没有命中。
    """
    index.sync_incremental()
    hits = index.search("negative targeting search term", 5, sources=("knowledge",))
    assert hits
    assert all(hit.get("vector_score", 0) > 0 for hit in hits)


def test_deleted_knowledge_hidden_before_sync_and_after_reopen(index, ivyea_home, monkeypatch):
    """Old index files can outlive a service restart. No stale hit may reach MCP."""
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    from ivyea_agent import knowledge, mcp_server, service

    old = knowledge.import_text("Legacy", "RetiredP6Marker " * 100, card_id="user.retired")
    knowledge.import_text("Current", "RetiredP6Marker control", card_id="user.control")
    index.sync_incremental()
    args = {"query": "RetiredP6Marker", "sources": ["knowledge"], "limit": 10}
    before = index.search(**args)
    assert sum(r["source_id"] == old["id"] for r in before) >= 2
    monkeypatch.setattr(index, "sync_incremental", lambda: pytest.fail("unexpected index rebuild"))
    assert service.knowledge_file_delete(old["path"])["removed_card_ids"] == [old["id"]]
    assert [r["source_id"] for r in index.search(**args)] == ["user.control"]
    result = mcp_server.call_tool("ivyea_retrieval_search", args)
    assert not result["isError"] and "user.retired" not in json.dumps(result)
    assert "user.control" in json.dumps(result)

    code = (
        "import json, sys; sys.path.insert(0, sys.argv[1]); "
        "from ivyea_agent import retrieval_index; "
        "print(json.dumps([r['source_id'] for r in retrieval_index.search(**json.loads(sys.argv[2]))]))"
    )
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "LANG") if k in os.environ}
    env.update(IVYEA_HOME=str(ivyea_home), HOME=str(ivyea_home), USERPROFILE=str(ivyea_home))
    reopened = subprocess.check_output(
        [sys.executable, "-B", "-c", code, str(Path(index.__file__).resolve().parents[1]), json.dumps(args)],
        cwd=ivyea_home, env=env, timeout=30,
    )
    assert json.loads(reopened) == ["user.control"]


def test_rewritten_knowledge_hides_old_text_and_reuses_current_chunks(index):
    from ivyea_agent import knowledge

    prefix = "StableP6Chunk " * 100
    key = "user.edited"
    knowledge.import_text("Edited", prefix + "RetiredP6Text", card_id=key)
    index.sync_incremental()
    assert any(h["source_id"] == key for h in index.search("RetiredP6Text"))
    updated = knowledge.import_text("Edited", prefix + "CurrentP6Text", card_id=key)
    assert all(h["source_id"] != key for h in index.search("RetiredP6Text"))
    assert index.sync_incremental()["encoded"] == 1
    hits = [h for h in index.search("StableP6Chunk") if h["source_id"] == key]
    assert len(hits) == 2 and all(h["body_hash"] == updated["body_hash"] for h in hits)
    assert any(h["source_id"] == key for h in index.search("CurrentP6Text"))


def test_recreated_card_same_body_invalidates_old_title_and_tags(index):
    from ivyea_agent import knowledge

    key = "user.recreated"
    body = "P6SameBodyMarker"
    old = knowledge.import_text("Retired", body, card_id=key, tags=["retired"], source_url="https://old.invalid")
    index.sync_incremental()
    knowledge.delete_file(old["path"])
    new = knowledge.import_text("Current", body, card_id=key, tags=["current"], source_url="https://new.invalid")
    assert old["body_hash"] == new["body_hash"]
    assert not index.search("P6SameBodyMarker")
    assert index.status()["needs_rebuild"]
    assert index.sync()["encoded"] == 1
    hit, = index.search(body)
    assert (hit["title"], hit["tags"], hit["source_url"]) == ("Current", ["current"], "https://new.invalid")


@pytest.mark.parametrize("change", [{"source_url": "https://new.invalid"}, {"confidence": "low"},
                                    {"source_type": "official"}])
def test_metadata_only_update_refreshes_index_without_reencoding(index, change):
    from ivyea_agent import knowledge

    args = {"card_id": "user.provenance", "title": "P6Provenance", "body": "P6ProvenanceBody"}
    knowledge.import_text(**args)
    first = index.sync_incremental()
    knowledge.import_text(**args, **change)
    assert not index.search(args["body"])
    assert index.status()["needs_rebuild"]
    result = index.sync_incremental()
    assert result["changed"] and result["encoded"] == 0 and result["reused"] == first["chunks"]
    hit, = index.search(args["body"])
    assert change.items() <= hit.items()
    assert not index.status()["needs_rebuild"]


def test_same_card_id_in_two_scopes_keeps_body_and_provenance_together(index, monkeypatch):
    from ivyea_agent import knowledge, retrieval

    key = "listing.product_detail_page"
    original = knowledge.get_card(key)
    first = index.sync_incremental()
    marker = "UserScopeP6Marker"
    user = knowledge.import_text("LocalP6", marker, card_id=key, source_url="https://local.invalid")
    result = index.sync_incremental()
    assert result["knowledge_cards"] == index.status()["knowledge_cards"] == first["knowledge_cards"] + 1
    assert knowledge.get_card(key) == original
    hit, = index.search(marker)
    assert (hit["source_id"], hit["scope"], hit["snippet"], hit["source_url"]) == (
        key, "user", marker, user["source_url"],
    )
    sparse, = retrieval._knowledge_vector_hits(marker, 5)
    assert sparse["scope"] == "user" and sparse["snippet"] == marker
    hits = [h for h in retrieval.search(key, limit=50, sources=["knowledge"])["hits"]
            if h.get("source_id") == key]
    assert {h["scope"] for h in hits} == {"builtin", "user"}
    assert all((marker in h["snippet"]) == (h["scope"] == "user") for h in hits)
    # Force a vector-only recall for prompt evidence.
    monkeypatch.setattr(knowledge, "search", lambda *a, **kw: [])
    fused, = knowledge._fused_candidates(marker, 5)
    assert (fused["scope"], fused["snippet"], fused["source_url"]) == ("user", marker, user["source_url"])
    knowledge.delete_file(user["path"])
    assert not index.search(marker)
    assert any(h["source_id"] == key and h["scope"] == "builtin" for h in index.search(key))


def test_same_vector_text_preserves_new_title_and_tag_boundaries(index):
    from ivyea_agent import knowledge

    args = {"card_id": "user.shift", "body": "P6BoundaryMarker"}
    knowledge.import_text("Header", tags=["old", "tag"], **args)
    index.sync_incremental()
    knowledge.import_text("Header old", tags=["tag"], **args)
    assert index.sync()["encoded"] == 0
    hit, = index.search(args["body"])
    assert (hit["title"], hit["tags"]) == ("Header old", ["tag"])


def test_legacy_collision_row_hidden_until_correct_scope_synced(index):
    from ivyea_agent import knowledge

    key = "listing.product_detail_page"
    marker = "LegacyP6Collision"
    knowledge.import_text("Local", marker, card_id=key)
    index.sync_incremental()
    # Pre-fix DB could store a builtin snippet under a user card's version and unscoped key.
    conn = index._conn()
    conn.execute("DELETE FROM chunks WHERE source_id=? AND scope='builtin'", (key,))
    conn.execute("UPDATE chunks SET id=?, text=? WHERE source_id=? AND scope='user'",
                 (f"knowledge:{key}:1", "Obsolete builtin text", key))
    conn.commit()
    conn.close()
    assert not index.search(marker)
    index.sync_incremental()
    hit, = index.search(marker)
    assert hit["scope"] == "user" and hit["snippet"] == marker
