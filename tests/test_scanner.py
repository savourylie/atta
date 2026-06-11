"""Filesystem scanner tests (TICKET-004) against a fixture tree."""

from __future__ import annotations

import os

import pytest

from atta.scanner import ScannedFile, is_image_path, scan_dir, scan_paths


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "photo.JPG").write_bytes(b"x" * 10)  # uppercase ext
    (tmp_path / "pic.png").write_bytes(b"y" * 20)
    (tmp_path / "notes.txt").write_text("nope")  # not whitelisted
    (tmp_path / ".hidden.jpg").write_bytes(b"z" * 10)  # hidden file
    (tmp_path / "empty.gif").write_bytes(b"")  # zero-byte
    (tmp_path / ".DS_Store").write_bytes(b"junk")
    dotdir = tmp_path / ".git"
    dotdir.mkdir()
    (dotdir / "secret.png").write_bytes(b"s" * 10)  # inside dot-dir
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "deep.webp").write_bytes(b"w" * 30)
    (sub / "shot.HEIC").write_bytes(b"h" * 10)
    return tmp_path


def _names(results):
    return sorted(r.path.name for r in results)


def test_whitelist_and_recursion(tree):
    assert _names(scan_dir(tree)) == ["deep.webp", "photo.JPG", "pic.png", "shot.HEIC"]


def test_excludes_non_whitelisted(tree):
    assert "notes.txt" not in _names(scan_dir(tree))
    assert ".DS_Store" not in _names(scan_dir(tree))


def test_skips_hidden_files_and_dotdirs(tree):
    names = _names(scan_dir(tree))
    assert ".hidden.jpg" not in names
    assert "secret.png" not in names  # lives inside .git/


def test_skips_zero_byte_files(tree):
    assert "empty.gif" not in _names(scan_dir(tree))


def test_case_insensitive_extensions(tree):
    names = _names(scan_dir(tree))
    assert "photo.JPG" in names
    assert "shot.HEIC" in names


def test_returns_size_and_mtime(tree):
    by_name = {r.path.name: r for r in scan_dir(tree)}
    assert isinstance(by_name["pic.png"], ScannedFile)
    assert by_name["pic.png"].size == 20
    assert by_name["pic.png"].mtime > 0


def test_directory_symlink_not_followed(tmp_path):
    (tmp_path / "a.png").write_bytes(b"x" * 10)
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.png").write_bytes(b"y" * 10)
    # A symlink pointing back at the parent would loop forever if followed.
    os.symlink(tmp_path, tmp_path / "loop", target_is_directory=True)
    names = _names(scan_dir(tmp_path))  # must terminate
    assert names == ["a.png", "b.png"]


def test_missing_root_yields_nothing(tmp_path):
    assert list(scan_dir(tmp_path / "does-not-exist")) == []


def test_is_image_path():
    assert is_image_path("x.JPG")
    assert is_image_path("/a/b/c.webp")
    assert not is_image_path("x.txt")
    assert not is_image_path("x")


def test_scan_paths_dedupes_overlapping_roots(tmp_path):
    d1 = tmp_path / "one"
    d1.mkdir()
    (d1 / "p.png").write_bytes(b"x" * 10)
    results = list(scan_paths([d1, d1]))  # same root twice
    assert len(results) == 1
