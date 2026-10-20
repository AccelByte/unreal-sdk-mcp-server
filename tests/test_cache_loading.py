import importlib.util
import os
from pathlib import Path

import pytest


SERVER_ROOT = Path(__file__).resolve().parents[1]

SYMBOLS = {"FooClass": {"name": "FooClass", "kind": "class"}}
SNIPPET_INDEX = {"snippets": {"s1": {"id": "s1"}}, "byTag": {}, "byArea": {}}


def _load_module(module_name: str, file_name: str):
    spec = importlib.util.spec_from_file_location(module_name, SERVER_ROOT / file_name)
    assert spec is not None
    assert spec.loader is not None

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def parser_module():
    return _load_module("parser_under_test", "parser.py")


@pytest.fixture
def source_indexer():
    return _load_module("source_indexer_under_test", "source_indexer.py")


def _touch_newer_than(path: Path, reference: Path) -> None:
    newer = reference.stat().st_mtime + 60
    os.utime(path, (newer, newer))


def _write_xml_newer_than_cache(parser_module, base_dir: Path, xml_dir: Path) -> Path:
    xml_dir.mkdir(parents=True)
    xml_file = xml_dir / "class_foo.xml"
    xml_file.write_text("<doxygen/>", encoding="utf-8")
    _touch_newer_than(xml_file, parser_module._get_symbols_cache_file(base_dir, "unreal-sdk"))
    return xml_file


def _write_snippet_source_newer_than_cache(source_indexer, base_dir: Path) -> Path:
    src_file = base_dir / "data" / "bytewars-snippets" / "Lobby" / "Foo.h"
    src_file.parent.mkdir(parents=True)
    src_file.write_text("// snippet\n", encoding="utf-8")
    _touch_newer_than(src_file, source_indexer._get_snippet_cache_file(base_dir))
    return src_file


def test_load_only_uses_symbols_cache_older_than_xml(parser_module, tmp_path):
    parser_module.save_symbols_cache(tmp_path, "unreal-sdk", SYMBOLS)
    xml_dir = tmp_path / "data" / "unreal-sdk"
    _write_xml_newer_than_cache(parser_module, tmp_path, xml_dir)

    symbols = parser_module.load_symbols(xml_dir, "unreal-sdk", tmp_path, True, True)

    assert symbols == SYMBOLS


def test_load_only_uses_symbols_cache_without_xml_folder(parser_module, tmp_path):
    parser_module.save_symbols_cache(tmp_path, "unreal-sdk", SYMBOLS)
    xml_dir = tmp_path / "data" / "unreal-sdk"

    symbols = parser_module.load_symbols(xml_dir, "unreal-sdk", tmp_path, True, True)

    assert symbols == SYMBOLS


def test_load_only_without_symbols_cache_returns_empty_and_names_the_path(parser_module, tmp_path, capsys):
    xml_dir = tmp_path / "data" / "unreal-sdk"

    symbols = parser_module.load_symbols(xml_dir, "unreal-sdk", tmp_path, True, True)

    assert symbols == {}
    cache_file = parser_module._get_symbols_cache_file(tmp_path, "unreal-sdk")
    assert str(cache_file) in capsys.readouterr().err


def test_symbols_check_reports_the_newer_xml_file(parser_module, tmp_path, capsys):
    parser_module.save_symbols_cache(tmp_path, "unreal-sdk", SYMBOLS)
    xml_dir = tmp_path / "data" / "unreal-sdk"
    xml_file = _write_xml_newer_than_cache(parser_module, tmp_path, xml_dir)
    capsys.readouterr()

    assert parser_module.is_symbols_cache_valid(tmp_path, "unreal-sdk", xml_dir) is False
    err = capsys.readouterr().err
    assert "stale" in err
    assert str(xml_file) in err


def test_symbols_check_reports_a_missing_xml_folder(parser_module, tmp_path, capsys):
    parser_module.save_symbols_cache(tmp_path, "unreal-sdk", SYMBOLS)
    xml_dir = tmp_path / "data" / "unreal-sdk"
    capsys.readouterr()

    assert parser_module.is_symbols_cache_valid(tmp_path, "unreal-sdk", xml_dir) is False
    assert str(xml_dir) in capsys.readouterr().err


def test_load_only_uses_snippet_cache_older_than_sources(source_indexer, tmp_path):
    source_indexer._save_snippet_index(tmp_path, SNIPPET_INDEX)
    _write_snippet_source_newer_than_cache(source_indexer, tmp_path)

    index = source_indexer.index_snippets(tmp_path, True, True)

    assert index == SNIPPET_INDEX


def test_snippet_check_reports_the_newer_source_file(source_indexer, tmp_path, capsys):
    source_indexer._save_snippet_index(tmp_path, SNIPPET_INDEX)
    src_file = _write_snippet_source_newer_than_cache(source_indexer, tmp_path)
    capsys.readouterr()

    assert source_indexer._is_snippet_cache_valid(tmp_path) is False
    err = capsys.readouterr().err
    assert "stale" in err
    assert str(src_file) in err


def test_load_only_uses_snippet_cache_without_snippets_folder(source_indexer, tmp_path):
    source_indexer._save_snippet_index(tmp_path, SNIPPET_INDEX)

    index = source_indexer.index_snippets(tmp_path, True, True)

    assert index == SNIPPET_INDEX


def test_load_only_without_snippet_cache_returns_empty_and_names_the_path(source_indexer, tmp_path, capsys):
    (tmp_path / "data" / "bytewars-snippets").mkdir(parents=True)

    index = source_indexer.index_snippets(tmp_path, True, True)

    assert index == {"snippets": {}, "byTag": {}, "byArea": {}}
    cache_file = source_indexer._get_snippet_cache_file(tmp_path)
    assert str(cache_file) in capsys.readouterr().err


@pytest.mark.parametrize("content", ["", "{not json"])
def test_load_only_with_corrupt_symbols_cache_returns_empty(parser_module, tmp_path, content):
    cache_file = parser_module._get_symbols_cache_file(tmp_path, "unreal-sdk")
    cache_file.parent.mkdir(parents=True)
    cache_file.write_text(content, encoding="utf-8")
    xml_dir = tmp_path / "data" / "unreal-sdk"

    symbols = parser_module.load_symbols(xml_dir, "unreal-sdk", tmp_path, True, True)

    assert symbols == {}


@pytest.mark.parametrize("content", ["", "{not json"])
def test_load_only_with_corrupt_snippet_cache_returns_empty(source_indexer, tmp_path, content):
    cache_file = source_indexer._get_snippet_cache_file(tmp_path)
    cache_file.parent.mkdir(parents=True)
    cache_file.write_text(content, encoding="utf-8")

    index = source_indexer.index_snippets(tmp_path, True, True)

    assert index == {"snippets": {}, "byTag": {}, "byArea": {}}


def test_load_only_uses_empty_symbols_cache(parser_module, tmp_path, capsys):
    parser_module.save_symbols_cache(tmp_path, "unreal-sdk", {})
    xml_dir = tmp_path / "data" / "unreal-sdk"

    symbols = parser_module.load_symbols(xml_dir, "unreal-sdk", tmp_path, True, True)

    assert symbols == {}
    err = capsys.readouterr().err
    assert "Using cached symbols" in err
    assert "No usable symbols cache" not in err


def test_load_only_uses_empty_snippet_cache(source_indexer, tmp_path, capsys):
    source_indexer._save_snippet_index(tmp_path, {})

    index = source_indexer.index_snippets(tmp_path, True, True)

    assert index == {}
    err = capsys.readouterr().err
    assert "Using cached snippet index" in err
    assert "No usable snippet cache" not in err


def _touch_older_than(path: Path, reference: Path) -> None:
    older = reference.stat().st_mtime - 60
    os.utime(path, (older, older))


def test_without_load_only_rebuilds_stale_symbols_cache(parser_module, tmp_path):
    parser_module.save_symbols_cache(tmp_path, "unreal-sdk", SYMBOLS)
    xml_dir = tmp_path / "data" / "unreal-sdk"
    xml_file = _write_xml_newer_than_cache(parser_module, tmp_path, xml_dir)
    xml_file.write_text(
        '<doxygen><compounddef kind="class"><compoundname>BarClass</compoundname></compounddef></doxygen>',
        encoding="utf-8",
    )
    _touch_newer_than(xml_file, parser_module._get_symbols_cache_file(tmp_path, "unreal-sdk"))

    symbols = parser_module.load_symbols(xml_dir, "unreal-sdk", tmp_path, True, False)

    assert set(symbols) == {"BarClass@cpp"}
    assert parser_module.load_symbols_cache(tmp_path, "unreal-sdk") == symbols


def test_without_load_only_uses_fresh_symbols_cache(parser_module, tmp_path):
    parser_module.save_symbols_cache(tmp_path, "unreal-sdk", SYMBOLS)
    xml_dir = tmp_path / "data" / "unreal-sdk"
    xml_file = _write_xml_newer_than_cache(parser_module, tmp_path, xml_dir)
    _touch_older_than(xml_file, parser_module._get_symbols_cache_file(tmp_path, "unreal-sdk"))

    symbols = parser_module.load_symbols(xml_dir, "unreal-sdk", tmp_path, True, False)

    assert symbols == SYMBOLS


def test_without_load_only_rebuilds_stale_snippet_cache(source_indexer, tmp_path):
    source_indexer._save_snippet_index(tmp_path, SNIPPET_INDEX)
    _write_snippet_source_newer_than_cache(source_indexer, tmp_path)

    index = source_indexer.index_snippets(tmp_path, True, False)

    assert "s1" not in index["snippets"]
    assert source_indexer._load_snippet_index(tmp_path) == index


def test_without_load_only_uses_fresh_snippet_cache(source_indexer, tmp_path):
    source_indexer._save_snippet_index(tmp_path, SNIPPET_INDEX)
    src_file = _write_snippet_source_newer_than_cache(source_indexer, tmp_path)
    _touch_older_than(src_file, source_indexer._get_snippet_cache_file(tmp_path))

    index = source_indexer.index_snippets(tmp_path, True, False)

    assert index == SNIPPET_INDEX
