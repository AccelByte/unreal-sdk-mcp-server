import importlib.util
import sys
import types
from pathlib import Path

import pytest


SERVER_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def generate_cache():
    spec = importlib.util.spec_from_file_location("generate_cache_under_test", SERVER_ROOT / "generate_cache.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def fake_generators(monkeypatch):
    """Replace the cache generators that main() imports with stubs that record their calls."""
    calls = []

    def record(name, result):
        def generator(*args):
            calls.append((name, args))
            return result
        return generator

    shipped = {"bytewarsTag": "2.19.3", "fileCount": 1, "classCount": 1, "methodCount": 1, "localChanges": []}
    monkeypatch.setitem(
        sys.modules, "parser", types.SimpleNamespace(generate_symbols_cache=record("symbols", []))
    )
    monkeypatch.setitem(
        sys.modules,
        "source_indexer",
        types.SimpleNamespace(
            generate_shipped_source_index=record("shipped", shipped),
            generate_source_index_cache=record("clone", {}),
            generate_snippet_cache=record("snippets", {}),
        ),
    )
    return calls


@pytest.mark.parametrize("argv", [["--bytewars-repo", "x"], ["--bytewars-ref", "2.19.3"]])
def test_bytewars_repo_and_ref_must_be_used_together(generate_cache, argv):
    with pytest.raises(SystemExit) as exc_info:
        generate_cache._parse_args(argv)

    assert exc_info.value.code == 2


def test_parse_args_accepts_repo_ref_and_skip_clone(generate_cache):
    args = generate_cache._parse_args(["--bytewars-repo", "x", "--bytewars-ref", "2.19.3", "--skip-clone"])

    assert args.bytewars_repo == Path("x")
    assert args.bytewars_ref == "2.19.3"
    assert args.skip_clone is True


def test_parse_args_defaults(generate_cache):
    args = generate_cache._parse_args([])

    assert args.bytewars_repo is None
    assert args.bytewars_ref is None
    assert args.skip_clone is False


def test_main_skips_the_clone_step_with_skip_clone(generate_cache, fake_generators):
    generate_cache.main(["--skip-clone"])

    assert [name for name, _ in fake_generators] == ["symbols", "symbols", "shipped", "snippets"]


def test_main_runs_the_clone_step_by_default(generate_cache, fake_generators):
    generate_cache.main([])

    assert [name for name, _ in fake_generators] == ["symbols", "symbols", "shipped", "clone", "snippets"]
    assert ("clone", (generate_cache.CACHE_DIR,)) in fake_generators


def test_main_passes_the_bytewars_repo_and_ref_to_the_shipped_index(generate_cache, fake_generators):
    generate_cache.main(["--bytewars-repo", "repo", "--bytewars-ref", "2.19.3", "--skip-clone"])

    assert ("shipped", (generate_cache.BASE_DIR, Path("repo"), "2.19.3")) in fake_generators


@pytest.mark.parametrize(
    "module, attr, step",
    [
        ("parser", "generate_symbols_cache", "symbols"),
        ("source_indexer", "generate_shipped_source_index", "shipped"),
        ("source_indexer", "generate_source_index_cache", "clone"),
        ("source_indexer", "generate_snippet_cache", "snippets"),
    ],
)
def test_main_exits_with_1_when_a_step_fails(generate_cache, fake_generators, monkeypatch, module, attr, step):
    def fail(*args):
        fake_generators.append((step, args))
        raise RuntimeError("boom")

    monkeypatch.setattr(sys.modules[module], attr, fail)

    with pytest.raises(SystemExit) as exc_info:
        generate_cache.main([])

    assert exc_info.value.code == 1
    assert fake_generators[-1][0] == step
