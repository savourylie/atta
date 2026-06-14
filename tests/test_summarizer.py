"""Collection summarizer tests (TICKET-028).

Trigger logic uses a fake clock; parsing + DB writes stub the LLM and the text
embedder so no models load. One `slow` test exercises the real summarizer model.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from atta import db, embeddings, llm, summarizer
from atta.models import registry
from atta.schema import init_db

NOW = datetime(2026, 6, 14, 12, 0, 0, tzinfo=UTC)
DEBOUNCE = timedelta(minutes=10)


@pytest.fixture
def conn(tmp_path):
    c = db.get_db(tmp_path / "atta.db")
    init_db(c)
    yield c
    c.close()


def _seed_collection(conn, folder, n_done, *, summarized_at=None, summarized_count=0):
    cid = conn.execute(
        "INSERT INTO collections (folder_path, asset_count, summarized_at, summarized_asset_count) "
        "VALUES (?, ?, ?, ?) RETURNING id",
        (folder, n_done, summarized_at, summarized_count),
    ).fetchone()[0]
    for i in range(n_done):
        conn.execute(
            "INSERT INTO assets (file_path, file_hash, mime_type, indexed_at, status, caption, "
            "tags, collection_id) VALUES (?, ?, 'image/png', '2026-06-14', 'done', ?, ?, ?)",
            (f"{folder}/{i}.png", f"h{folder}{i}", f"caption {i}", '["t"]', cid),
        )
    conn.commit()
    return cid


# --- trigger logic (pure, fake clock) --------------------------------------


def _q(**over):
    kw = dict(
        done_count=10,
        summarized_count=0,
        summarized_at=None,
        now=NOW,
        min_assets=10,
        min_ratio=0.2,
        debounce=DEBOUNCE,
    )
    kw.update(over)
    return summarizer.qualifies(**kw)


def test_qualifies_on_min_assets():
    assert _q(done_count=10, summarized_count=0) is True


def test_qualifies_on_ratio():
    assert _q(done_count=5, summarized_count=2) is True  # 3/5 = 60% ≥ 20%


def test_not_qualifies_below_both_thresholds():
    assert _q(done_count=100, summarized_count=99) is False  # 1 new, 1% < 20%


def test_not_qualifies_when_no_new_assets():
    assert _q(done_count=10, summarized_count=10) is False


def test_not_qualifies_within_debounce():
    recent = (NOW - timedelta(minutes=5)).isoformat()
    assert _q(done_count=30, summarized_count=0, summarized_at=recent) is False


def test_qualifies_past_debounce():
    old = (NOW - timedelta(minutes=20)).isoformat()
    assert _q(done_count=30, summarized_count=0, summarized_at=old) is True


def test_qualifies_backfill_never_summarized():
    # a whole never-summarized folder: 5 new of 5 = 100% ≥ 20%
    assert _q(done_count=5, summarized_count=0, summarized_at=None) is True


# --- caption summarization (LLM stubbed) -----------------------------------


def test_summarize_captions_parses_json(monkeypatch):
    monkeypatch.setattr(
        llm,
        "complete",
        lambda *_a, **_k: (
            '{"title": "JRPG Pack", "summary": "Character refs.", "tags": ["jrpg", "character"]}'
        ),
    )
    result = summarizer.summarize_captions("/refs/jrpg", ["- a knight", "- a mage"])
    assert result.title == "JRPG Pack"
    assert result.summary == "Character refs."
    assert result.tags == ["jrpg", "character"]
    assert result.degraded is False


def test_summarize_captions_degrades_on_garbage(monkeypatch):
    monkeypatch.setattr(llm, "complete", lambda *_a, **_k: "sorry, I cannot do that")
    result = summarizer.summarize_captions("/refs/jrpg", ["- a knight"])
    assert result.degraded is True
    assert result.title == "jrpg"  # folder basename fallback


def test_summarize_captions_empty_folder_degrades():
    result = summarizer.summarize_captions("/refs/empty", [])
    assert result.degraded is True
    assert result.title == "empty"


# --- collection write (DB + stubs) -----------------------------------------


def _stub_models(
    monkeypatch, payload='{"title": "Cats", "summary": "Cat photos.", "tags": ["cat"]}'
):
    monkeypatch.setattr(llm, "complete", lambda *_a, **_k: payload)
    monkeypatch.setattr(
        embeddings, "embed_text", lambda _t, **_k: np.ones(embeddings.TEXT_DIM, dtype=np.float32)
    )


def test_summarize_collection_writes_collections_fts_and_vec(conn, monkeypatch):
    _stub_models(monkeypatch)
    cid = _seed_collection(conn, "/Pics/cats", 12)
    summarizer.summarize_collection(conn, cid, "/Pics/cats", 12, sample_cap=200, now=NOW)

    row = conn.execute(
        "SELECT title, summary, tags, summarized_at, summarized_asset_count "
        "FROM collections WHERE id=?",
        (cid,),
    ).fetchone()
    assert row["title"] == "Cats"
    assert row["summary"] == "Cat photos."
    assert json.loads(row["tags"]) == ["cat"]
    assert row["summarized_at"] == NOW.isoformat()
    assert row["summarized_asset_count"] == 12
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM collection_vec WHERE collection_id=?", (cid,)
        ).fetchone()[0]
        == 1
    )
    # title/summary are FTS-searchable
    hit = conn.execute(
        "SELECT rowid FROM collections_fts WHERE collections_fts MATCH 'cats'"
    ).fetchone()
    assert hit is not None and hit[0] == cid


# --- run_summaries (selection) ---------------------------------------------


def test_run_summaries_only_summarizes_qualifying(conn, monkeypatch):
    _stub_models(monkeypatch)
    big = _seed_collection(conn, "/Pics/big", 15)  # 15 new, never summarized → qualifies
    small = _seed_collection(
        conn, "/Pics/small", 3, summarized_at=NOW.isoformat(), summarized_count=3
    )  # no new since last summary → skip

    n = summarizer.run_summaries(conn, now=NOW + timedelta(minutes=20))
    assert n == 1
    assert conn.execute("SELECT title FROM collections WHERE id=?", (big,)).fetchone()[0] == "Cats"
    assert conn.execute("SELECT title FROM collections WHERE id=?", (small,)).fetchone()[0] is None


def test_run_summaries_backfills_never_summarized(conn, monkeypatch):
    _stub_models(monkeypatch)
    cid = _seed_collection(conn, "/Pics/old", 5)  # pre-existing index data, summarized_at NULL
    n = summarizer.run_summaries(conn, now=NOW)
    assert n == 1
    assert conn.execute("SELECT summarized_at FROM collections WHERE id=?", (cid,)).fetchone()[0]


# --- real model (slow) -----------------------------------------------------

_READY = registry.is_downloaded(registry.effective_repo_id("summarizer"))
slow_models = pytest.mark.skipif(not _READY, reason="summarizer weights not downloaded")


@pytest.mark.slow
@slow_models
def test_summarize_captions_real_model():
    captions = [
        "- a knight in plate armor holding a sword [knight, rpg, character]",
        "- a robed mage casting a fireball [mage, magic, character]",
        "- a character turnaround reference sheet [reference, character design]",
    ]
    result = summarizer.summarize_captions("/refs/jrpg", captions)
    assert result.title and result.summary  # the model produced a real summary
    assert isinstance(result.tags, list)
