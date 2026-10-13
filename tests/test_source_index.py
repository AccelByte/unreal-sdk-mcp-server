import asyncio
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest


SERVER_ROOT = Path(__file__).resolve().parents[1]
SHIPPED_SNIPPETS_DIR = SERVER_ROOT / "data" / "bytewars-snippets"

HEADER_CPP = (
    "class UBarWidget;\n\n"
    "UCLASS()\nclass ACCELBYTEWARS_API UFooSubsystem : public UObject\n{\n};\n"
)
IMPL_CPP = "#include \"FooSubsystem.h\"\n\nstatic void LogResult()\n{\n}\n\nvoid UFooSubsystem::Login()\n{\n}\n"


def _load_module(module_name: str, file_name: str):
    spec = importlib.util.spec_from_file_location(module_name, SERVER_ROOT / file_name)
    assert spec is not None
    assert spec.loader is not None

    module = importlib.util.module_from_spec(spec)
    previous_module = sys.modules.get(module_name)
    sys.modules[module_name] = module
    sys.path.insert(0, str(SERVER_ROOT))
    try:
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(SERVER_ROOT))
        if previous_module is None:
            if sys.modules.get(module_name) is module:
                del sys.modules[module_name]
        else:
            sys.modules[module_name] = previous_module


@pytest.fixture
def source_indexer():
    return _load_module("source_indexer_under_test", "source_indexer.py")


@pytest.fixture(scope="module")
def server_module():
    return _load_module("unreal_sdk_mcp_server_source_index_under_test", "server.py")


def _write_fake_snippets(base_dir: Path) -> Path:
    snippets_dir = base_dir / "data" / "bytewars-snippets"
    module_dir = snippets_dir / "Access" / "Foo"
    module_dir.mkdir(parents=True)
    (module_dir / "FooSubsystem.h").write_text(HEADER_CPP, encoding="utf-8")
    (module_dir / "FooSubsystem.cpp").write_text(IMPL_CPP, encoding="utf-8")
    (snippets_dir / "README.txt").write_text("not indexed", encoding="utf-8")
    return snippets_dir


def _shipped_header(**overrides) -> dict:
    header = {
        "bytewarsRepo": "https://github.com/AccelByte/accelbyte-unreal-bytewars-game",
        "bytewarsTag": "2.19.3",
        "commit": "fa91e788869a896df1159d4aa8d5c2edc4e9630e",
        "sdkVersions": {"unrealSdk": "28.5.0", "oss": "0.13.8", "networkUtilities": "5.0.4"},
        "localChanges": [],
    }
    header.update(overrides)
    return header


def _write_shipped_index(source_indexer, base_dir: Path, **overrides) -> dict:
    snippets_dir = _write_fake_snippets(base_dir)
    data = {**_shipped_header(**overrides), "index": source_indexer.build_shipped_source_index(snippets_dir)}
    (snippets_dir / "index.json").write_text(json.dumps(data), encoding="utf-8")
    return data


# ---------------------------------------------------------------------------
# Builder and loader
# ---------------------------------------------------------------------------

def test_build_uses_posix_paths_without_contents(source_indexer, tmp_path):
    snippets_dir = _write_fake_snippets(tmp_path)

    index = source_indexer.build_shipped_source_index(snippets_dir)

    assert set(index["files"]) == {"Access/Foo/FooSubsystem.h", "Access/Foo/FooSubsystem.cpp"}
    for entry in index["files"].values():
        assert "content" not in entry
        assert "fullPath" not in entry
    assert index["files"]["Access/Foo/FooSubsystem.h"]["type"] == "header"
    assert index["classes"]["UFooSubsystem"] == ["Access/Foo/FooSubsystem.h", "Access/Foo/FooSubsystem.cpp"]
    assert "UBarWidget" not in index["classes"]
    assert "ACCELBYTEWARS_API" not in index["classes"]
    assert index["methods"]["LogResult"] == ["Access/Foo/FooSubsystem.cpp"]
    assert str(tmp_path) not in json.dumps(index)


def test_build_does_not_index_scoped_enums_as_classes(source_indexer, tmp_path):
    snippets_dir = _write_fake_snippets(tmp_path)
    module_dir = snippets_dir / "Access" / "Foo"
    (module_dir / "FooModels.h").write_text("UENUM()\nenum class EFooState : uint8\n{\n\tIdle\n};\n", encoding="utf-8")
    (module_dir / "FooWidget.cpp").write_text(
        "void UFooWidget::Refresh()\n{\n\tSetState(EFooState::Idle);\n}\n", encoding="utf-8"
    )

    index = source_indexer.build_shipped_source_index(snippets_dir)

    assert "EFooState" not in index["classes"]


def test_build_lists_only_cpp_files_that_define_members(source_indexer, tmp_path):
    snippets_dir = _write_fake_snippets(tmp_path)
    module_dir = snippets_dir / "Access" / "Foo"
    (module_dir / "FooWidget.cpp").write_text(
        "UFooWidget::UFooWidget()\n{\n}\n\n"
        "void UFooWidget::Refresh()\n{\n"
        "\tUClass* Class = UFooSubsystem::StaticClass();\n"
        "\tif (UFooSubsystem::OnLogin.IsBound())\n\t{\n\t}\n}\n",
        encoding="utf-8",
    )

    index = source_indexer.build_shipped_source_index(snippets_dir)

    assert index["classes"]["UFooSubsystem"] == ["Access/Foo/FooSubsystem.h", "Access/Foo/FooSubsystem.cpp"]


def test_load_missing_shipped_index_returns_none_and_names_the_path(source_indexer, tmp_path, capsys):
    assert source_indexer.load_shipped_source_index(tmp_path) is None
    assert "index.json" in capsys.readouterr().err


def test_generate_without_repo_keeps_the_existing_header(source_indexer, tmp_path):
    note = {"path": "Access/Foo/FooSubsystem.cpp", "note": "Hand-added code."}
    _write_shipped_index(source_indexer, tmp_path, localChanges=[note])

    data = source_indexer.generate_shipped_source_index(tmp_path)

    assert data["bytewarsTag"] == "2.19.3"
    assert data["sdkVersions"]["unrealSdk"] == "28.5.0"
    assert data["localChanges"] == [note]
    assert data["fileCount"] == 2


def test_generate_keeps_the_timestamp_when_nothing_changed(source_indexer, tmp_path):
    _write_shipped_index(source_indexer, tmp_path)
    first = source_indexer.generate_shipped_source_index(tmp_path)

    assert source_indexer.generate_shipped_source_index(tmp_path)["generatedAt"] == first["generatedAt"]

    (tmp_path / "data" / "bytewars-snippets" / "Access" / "Foo" / "Bar.h").write_text(
        "class UBar : public UObject {};\n", encoding="utf-8"
    )
    assert source_indexer.generate_shipped_source_index(tmp_path)["generatedAt"] != first["generatedAt"]


@pytest.mark.parametrize("existing", [None, {"bytewarsTag": None}])
def test_generate_without_repo_fails_when_there_is_no_header_to_keep(source_indexer, tmp_path, existing):
    snippets_dir = _write_fake_snippets(tmp_path)
    if existing is not None:
        (snippets_dir / "index.json").write_text(json.dumps(existing), encoding="utf-8")

    with pytest.raises(RuntimeError, match="--bytewars-repo"):
        source_indexer.generate_shipped_source_index(tmp_path)

    if existing is None:
        assert not (snippets_dir / "index.json").exists()


def test_generate_requires_repo_and_ref_together(source_indexer, tmp_path):
    with pytest.raises(ValueError):
        source_indexer.generate_shipped_source_index(tmp_path, bytewars_repo=tmp_path)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "core.longpaths=true", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        capture_output=True, check=True, text=True,
    ).stdout.strip()


def _make_plugin_repo(path: Path, name: str, version: str | None) -> str:
    path.mkdir(parents=True)
    _git(path, "init", "-q")
    descriptor = {"VersionName": version} if version else {}
    (path / f"{name}.uplugin").write_text(json.dumps(descriptor), encoding="utf-8")
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", "plugin")
    return _git(path, "rev-parse", "HEAD")


def _make_bytewars_repo(source_indexer, path: Path, files: dict, without_version: str | None = None) -> str:
    """Create a Byte Wars-like repo tagged 9.9.9 with `files` (relative path -> bytes) as TutorialModules.

    The plugin named by `without_version` gets a .uplugin with no VersionName.
    """
    path.mkdir()
    _git(path, "init", "-q")
    _git(path, "config", "core.autocrlf", "false")
    modules_dir = path / "Source" / "AccelByteWars" / "TutorialModules"
    for rel_path, content in files.items():
        (modules_dir / rel_path).parent.mkdir(parents=True, exist_ok=True)
        (modules_dir / rel_path).write_bytes(content)
    _git(path, "add", ".")
    for key, submodule in source_indexer._PLUGIN_SUBMODULES.items():
        version = None if key == without_version else f"{key}-1.0"
        sha = _make_plugin_repo(path / submodule, Path(submodule).name, version)
        _git(path, "update-index", "--add", "--cacheinfo", f"160000,{sha},{submodule}")
    _git(path, "commit", "-q", "-m", "tag me")
    _git(path, "tag", "9.9.9")
    return _git(path, "rev-parse", "HEAD")


def test_generate_with_repo_reads_commit_versions_and_local_changes(source_indexer, tmp_path):
    base_dir = tmp_path / "server"
    snippets_dir = _write_fake_snippets(base_dir)

    bytewars = tmp_path / "bytewars"
    commit = _make_bytewars_repo(source_indexer, bytewars, {
        "Access/Foo/FooSubsystem.h": (snippets_dir / "Access/Foo/FooSubsystem.h").read_bytes(),
        "Access/Foo/FooSubsystem.cpp": b"// upstream version\n",
    })

    data = source_indexer.generate_shipped_source_index(base_dir, bytewars, "9.9.9")

    assert data["bytewarsTag"] == "9.9.9"
    assert data["commit"] == commit
    assert data["sdkVersions"] == {
        "unrealSdk": "unrealSdk-1.0",
        "oss": "oss-1.0",
        "networkUtilities": "networkUtilities-1.0",
    }
    assert [c["path"] for c in data["localChanges"]] == ["Access/Foo/FooSubsystem.cpp"]
    assert json.loads((snippets_dir / "index.json").read_text(encoding="utf-8"))["commit"] == commit


@pytest.mark.parametrize("plugin", ["unrealSdk", "oss", "networkUtilities"])
def test_generate_with_repo_fails_when_a_plugin_has_no_version(source_indexer, tmp_path, plugin):
    base_dir = tmp_path / "server"
    snippets_dir = _write_fake_snippets(base_dir)
    bytewars = tmp_path / "bytewars"
    _make_bytewars_repo(source_indexer, bytewars, {"Access/Foo/FooSubsystem.h": b"// upstream\n"}, plugin)

    with pytest.raises(RuntimeError, match="VersionName"):
        source_indexer.generate_shipped_source_index(base_dir, bytewars, "9.9.9")

    assert not (snippets_dir / "index.json").exists()


@pytest.mark.parametrize("local_eol, upstream_eol", [(b"\n", b"\r\n"), (b"\r\n", b"\n")])
def test_generate_with_repo_ignores_line_ending_differences(source_indexer, tmp_path, local_eol, upstream_eol):
    base_dir = tmp_path / "server"
    snippets_dir = _write_fake_snippets(base_dir)
    files = {}
    for rel_path in ("Access/Foo/FooSubsystem.h", "Access/Foo/FooSubsystem.cpp"):
        lf = (snippets_dir / rel_path).read_bytes().replace(b"\r\n", b"\n")
        (snippets_dir / rel_path).write_bytes(lf.replace(b"\n", local_eol))
        files[rel_path] = lf.replace(b"\n", upstream_eol)
    bytewars = tmp_path / "bytewars"
    _make_bytewars_repo(source_indexer, bytewars, files)

    data = source_indexer.generate_shipped_source_index(base_dir, bytewars, "9.9.9")

    assert data["localChanges"] == []


# ---------------------------------------------------------------------------
# Reading shipped files
# ---------------------------------------------------------------------------

def test_read_shipped_file_serves_listed_paths(source_indexer, tmp_path):
    shipped = _write_shipped_index(source_indexer, tmp_path)

    content = source_indexer.read_shipped_source_file(tmp_path, shipped, "Access/Foo/FooSubsystem.cpp")

    assert "UFooSubsystem::Login" in content


@pytest.mark.parametrize(
    "rel_path",
    [
        "README.txt",
        "../index.json",
        "Access/../Access/Foo/FooSubsystem.cpp",
        "/etc/passwd",
        "C:/Windows/win.ini",
        "Access\\Foo\\FooSubsystem.cpp",
    ],
)
def test_read_shipped_file_rejects_unlisted_and_escaping_paths(source_indexer, tmp_path, rel_path):
    shipped = _write_shipped_index(source_indexer, tmp_path)

    with pytest.raises(ValueError):
        source_indexer.read_shipped_source_file(tmp_path, shipped, rel_path)


def test_read_shipped_file_rejects_listed_paths_that_escape(source_indexer, tmp_path):
    shipped = _write_shipped_index(source_indexer, tmp_path)
    shipped["index"]["files"]["../outside.h"] = {"type": "header"}
    (tmp_path / "data" / "outside.h").write_text("secret", encoding="utf-8")

    with pytest.raises(ValueError):
        source_indexer.read_shipped_source_file(tmp_path, shipped, "../outside.h")


# ---------------------------------------------------------------------------
# Server: index selection, resources, version reporting
# ---------------------------------------------------------------------------

def test_select_prefers_a_local_clone_index(server_module, source_indexer, tmp_path):
    clone_cache = tmp_path / ".cache"
    (clone_cache / "accelbyte-unreal-bytewars-game" / "Source" / "AccelByteWars" / "TutorialModules").mkdir(
        parents=True
    )
    clone_index = {"files": {"A.cpp": {"content": "// clone"}}, "classes": {}, "methods": {}}
    source_indexer._save_source_index_cache(clone_cache, clone_index)
    shipped = _write_shipped_index(source_indexer, tmp_path)

    index, origin = server_module._select_source_index(clone_cache, shipped)

    assert origin == "clone"
    assert index["files"]["A.cpp"]["content"] == "// clone"


def test_select_falls_back_to_the_shipped_index(server_module, source_indexer, tmp_path):
    shipped = _write_shipped_index(source_indexer, tmp_path)

    index, origin = server_module._select_source_index(tmp_path / "missing", shipped)

    assert origin == "shipped"
    assert index is shipped["index"]


def test_select_logs_why_the_local_clone_index_was_not_used(
    server_module, source_indexer, tmp_path, monkeypatch, capsys
):
    shipped = _write_shipped_index(source_indexer, tmp_path)

    def broken_index(*args):
        raise ValueError("cache entry 'files' is not an object")

    monkeypatch.setattr(server_module, "index_source_files", broken_index)

    index, origin = server_module._select_source_index(tmp_path / "clone", shipped)

    assert origin == "shipped"
    assert "ValueError: cache entry 'files' is not an object" in capsys.readouterr().err


def test_select_without_any_index(server_module, tmp_path):
    assert server_module._select_source_index(tmp_path / "missing", None) == (None, None)


@pytest.fixture
def shipped_server(server_module, source_indexer, tmp_path, monkeypatch):
    shipped = _write_shipped_index(source_indexer, tmp_path)
    monkeypatch.setattr(server_module, "BASE_DIR", tmp_path)
    monkeypatch.setattr(server_module, "shipped_source_index", shipped)
    monkeypatch.setattr(server_module, "source_index", shipped["index"])
    monkeypatch.setattr(server_module, "source_index_origin", "shipped")
    return server_module


def test_shipped_resources_list_and_read(shipped_server):
    resources = asyncio.run(shipped_server.list_resources())
    source_uris = {str(r.uri): r for r in resources if str(r.uri).startswith("source://")}

    assert "source://Access/Foo/FooSubsystem.cpp" in source_uris
    assert "Byte Wars 2.19.3" in source_uris["source://Access/Foo/FooSubsystem.cpp"].description
    assert "source://class/UFooSubsystem" in source_uris

    content = asyncio.run(shipped_server.read_resource("source://Access/Foo/FooSubsystem.cpp"))
    assert "UFooSubsystem::Login" in content


def test_shipped_class_resource_reads_the_implementation(shipped_server):
    content = asyncio.run(shipped_server.read_resource("source://class/UFooSubsystem"))

    assert content.startswith("// Source file: Access/Foo/FooSubsystem.cpp")
    assert "UFooSubsystem::Login" in content


def test_class_resources_are_listed_once_per_class(shipped_server):
    resources = asyncio.run(shipped_server.list_resources())
    class_uris = [str(r.uri) for r in resources if str(r.uri).startswith("source://class/")]

    assert class_uris == ["source://class/UFooSubsystem"]


@pytest.mark.parametrize(
    "code, expected",
    [
        ("class ACCELBYTEWARS_API UFoo : public UObject\n{", ["UFoo"]),
        ("struct FBar\n{\n};", ["FBar"]),
        ("class UFoo final : public UObject {", ["UFoo"]),
        ("enum class EState : uint8\n{", []),
        ("UENUM()\nenum struct EMode\n{", []),
        ("enum class EState : uint8 { A };\nstruct FBar\n{", ["FBar"]),
        ("class UForwardDeclared;", []),
        ("template <class T> void Run(T Value) {}", []),
        ("// This class handles login.", []),
        ("// class UOld : public UObject {", []),
        ("/*\nclass UOld : public UObject\n{\n*/\nstruct FBar\n{", ["FBar"]),
        ('FString Url = TEXT("https://example.com"); class UFoo : public UObject {', ["UFoo"]),
        ("void Set(struct FBar* Bar);", []),
        ("void UFoo::Login() {}", []),
    ],
)
def test_class_pattern_finds_only_definitions(source_indexer, code, expected):
    assert source_indexer._extract_code_metadata(code, "Foo.h")["classes"] == expected


def test_method_pattern_skips_commented_out_code(source_indexer):
    code = "// void OldLogin() {\n/* void Retired() { } */\nvoid Login()\n{\n}\n"

    assert source_indexer._extract_code_metadata(code, "Foo.cpp")["methods"] == ["Login"]


def test_shipped_resource_rejects_unlisted_path(shipped_server):
    with pytest.raises(ValueError):
        asyncio.run(shipped_server.read_resource("source://Access/Foo/Missing.cpp"))


SNIPPET = {
    "id": "oss/access/login", "uri": "snippet://oss/access/login", "name": "Login",
    "area": "access", "function": "Login", "file": "Access/Foo/FooSubsystem.cpp",
    "filePath": "Access/Foo/FooSubsystem.cpp", "startLine": 1, "endLine": 2, "language": "cpp",
    "tags": ["login"], "uses": [], "symbols": [], "content": "Login();",
}


def test_search_snippets_reports_the_example_source(shipped_server, monkeypatch):
    monkeypatch.setattr(shipped_server, "search_snippets", lambda *a, **k: [{"id": "oss/access/login"}])

    response = shipped_server._handle_search_snippets({"query": "login"})

    assert response["exampleSource"]["bytewarsTag"] == "2.19.3"
    assert response["exampleSource"]["sdkVersions"]["unrealSdk"] == "28.5.0"
    assert "Byte Wars 2.19.3" in response["nextSteps"]
    assert "28.5.0" in response["nextSteps"]


def test_search_snippets_omits_next_steps_without_results(shipped_server, monkeypatch):
    monkeypatch.setattr(shipped_server, "search_snippets", lambda *a, **k: [])

    response = shipped_server._handle_search_snippets({"query": "nothing"})

    assert response["exampleSource"]["bytewarsTag"] == "2.19.3"
    assert "nextSteps" not in response


def test_search_snippets_still_returns_results_without_a_shipped_index(server_module, monkeypatch):
    monkeypatch.setattr(server_module, "shipped_source_index", None)
    monkeypatch.setattr(server_module, "search_snippets", lambda *a, **k: [{"id": "oss/access/login"}])

    response = server_module._handle_search_snippets({"query": "login"})

    assert response["count"] == 1
    assert "exampleSource" not in response
    assert "nextSteps" not in response


def test_snippet_resource_reports_the_example_source(shipped_server, monkeypatch):
    monkeypatch.setattr(shipped_server, "snippet_index", {"snippets": {SNIPPET["id"]: SNIPPET}})

    data = json.loads(asyncio.run(shipped_server.read_resource(SNIPPET["uri"])))

    assert data["content"] == "Login();"
    assert data["exampleSource"]["bytewarsTag"] == "2.19.3"


# ---------------------------------------------------------------------------
# The shipped index in this repository
# ---------------------------------------------------------------------------

def test_shipped_index_is_up_to_date(source_indexer):
    data = json.loads((SHIPPED_SNIPPETS_DIR / "index.json").read_text(encoding="utf-8"))

    rebuilt = source_indexer.build_shipped_source_index(SHIPPED_SNIPPETS_DIR)

    assert rebuilt == data["index"], (
        "data/bytewars-snippets/index.json is out of date with the files it indexes; "
        "regenerate it with 'python generate_cache.py --skip-clone'"
    )
    assert (data["fileCount"], data["classCount"], data["methodCount"]) == (
        len(rebuilt["files"]), len(rebuilt["classes"]), len(rebuilt["methods"])
    )


def test_shipped_index_matches_the_shipped_files():
    data = json.loads((SHIPPED_SNIPPETS_DIR / "index.json").read_text(encoding="utf-8"))
    sources = {
        p.relative_to(SHIPPED_SNIPPETS_DIR).as_posix()
        for p in SHIPPED_SNIPPETS_DIR.rglob("*")
        if p.is_file() and p.suffix in (".h", ".cpp")
    }

    assert data["bytewarsTag"] == "2.19.3"
    assert data["commit"] == "fa91e788869a896df1159d4aa8d5c2edc4e9630e"
    assert data["sdkVersions"] == {"unrealSdk": "28.5.0", "oss": "0.13.8", "networkUtilities": "5.0.4"}
    assert set(data["index"]["files"]) == sources
    assert data["fileCount"] == len(sources)
    assert not any("content" in entry or "fullPath" in entry for entry in data["index"]["files"].values())


def test_shipped_index_records_the_hand_added_achievements_code():
    data = json.loads((SHIPPED_SNIPPETS_DIR / "index.json").read_text(encoding="utf-8"))
    changes = {c["path"]: c["note"] for c in data["localChanges"]}

    assert set(changes) == {
        "Access/AuthEssentials/AuthEssentialsSubsystem.cpp",
        "Access/AuthEssentials/AuthEssentialsSubsystem.h",
    }
    assert all("QueryPlayerAchievements" in note for note in changes.values())


def test_shipped_index_maps_classes_to_their_definition_and_implementation():
    classes = json.loads((SHIPPED_SNIPPETS_DIR / "index.json").read_text(encoding="utf-8"))["index"]["classes"]

    assert classes["UAuthEssentialsSubsystem"] == [
        "Access/AuthEssentials/AuthEssentialsSubsystem.h",
        "Access/AuthEssentials/AuthEssentialsSubsystem.cpp",
    ]
    assert "ACCELBYTEWARS_API" not in classes
