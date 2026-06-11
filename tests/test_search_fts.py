"""FTS5/BM25 search route tests (TICKET-013). Seeds FTS rows directly — no models."""

from __future__ import annotations

import pytest

from atta import db
from atta.schema import init_db
from atta.search import build_fts_match, search_fts_assets, search_fts_collections

# (id, caption, ocr_text, tags, file_name)
ASSETS = [
    (1, "a black cat sitting on a calendar", "", "cat calendar pet", "vacation_blackcat.jpg"),
    (2, "a red sports car on a street", "", "car vehicle red", "garage.png"),
    (3, "a desktop screenshot", "黑貓日曆 系統設定 臺北", "ui screen", "shot.png"),
]


@pytest.fixture
def conn(tmp_path):
    connection = db.get_db(tmp_path / "atta.db")
    init_db(connection)
    for aid, caption, ocr, tags, fname in ASSETS:
        connection.execute(
            "INSERT INTO assets (id, file_path, file_hash, mime_type, indexed_at, status, "
            "caption, ocr_text, tags) VALUES (?, ?, ?, 'image/png', '2026-06-11', 'done', ?, ?, ?)",
            (aid, f"/Pics/{fname}", f"hash{aid}", caption, ocr, tags),
        )
        connection.execute(
            "INSERT INTO assets_fts (rowid, caption, ocr_text, tags, file_name) "
            "VALUES (?, ?, ?, ?, ?)",
            (aid, caption, ocr, tags, fname),
        )
    connection.execute("INSERT INTO collections (id, folder_path) VALUES (1, '/Pics/cats')")
    connection.execute(
        "INSERT INTO collections_fts (rowid, title, summary, tags, folder_path) "
        "VALUES (1, 'Cat Photos', 'a folder of cat pictures', 'cat pet', '/Pics/cats')"
    )
    connection.commit()
    yield connection
    connection.close()


def _ids(results):
    return [rid for rid, _ in results]


def test_black_cat_matches_caption(conn):
    results = search_fts_assets(conn, "black cat")
    assert results, "expected at least one match"
    assert results[0][0] == 1  # the black-cat asset ranks first
    assert results[0][1] == 1  # rank is 1-based


def test_filename_fragment_matches(conn):
    # "garage" appears only in asset 2's file_name.
    assert _ids(search_fts_assets(conn, "garage")) == [2]


def test_ranks_are_sequential(conn):
    results = search_fts_assets(conn, "a")  # the stop-ish token 'a' matches several
    ranks = [rank for _, rank in results]
    assert ranks == list(range(1, len(ranks) + 1))


@pytest.mark.parametrize(
    "query",
    ['"black cat"', "(black cat)", "cat-dog", "cat's car", 'say "hi"', "a AND b OR c", "NEAR(x)"],
)
def test_special_characters_never_raise(conn, query):
    assert isinstance(search_fts_assets(conn, query), list)


def test_empty_query_returns_empty(conn):
    assert search_fts_assets(conn, "") == []
    assert search_fts_assets(conn, "   ") == []


def test_all_punctuation_returns_empty(conn):
    assert search_fts_assets(conn, "()!!") == []
    assert search_fts_assets(conn, "--- ...") == []
    assert build_fts_match("()!!") is None


def test_zh_hant_query_does_not_raise_and_misses_english_caption(conn):
    # Documented (§5 註記): FTS can match exact CJK chars present in OCR text, but a
    # zh-Hant query cannot bridge to asset 1's *English* "black cat" caption — that
    # is the vector route's job. Here we only assert it never raises and never
    # surfaces the English-caption asset.
    results = search_fts_assets(conn, "黑貓")
    assert isinstance(results, list)
    assert 1 not in _ids(results)


def test_collections_search(conn):
    results = search_fts_collections(conn, "cat")
    assert _ids(results) == [1]


def test_operators_are_inert(conn):
    # "AND" must be a literal term, not an FTS operator: nothing in the corpus
    # contains the word "and" as caption/ocr/tag/file_name, so this finds nothing.
    assert search_fts_assets(conn, "AND") == []
