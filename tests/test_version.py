"""Check that every file that carries the version string agrees on one value."""
import importlib.util
import json
import re
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = REPO_ROOT / "pyproject.toml"
UPLUGIN = REPO_ROOT / "data" / "AccelByteUITools" / "AccelByteUITools.uplugin"


def _pyproject_version() -> str:
    """Return the version declared in the [project] table of pyproject.toml."""
    text = PYPROJECT.read_text(encoding="utf-8")
    # Isolate the [project] table: from its header to the next section header.
    project_block_match = re.search(
        r"^\[project\](.*?)(?=^\[|\Z)", text, re.MULTILINE | re.DOTALL
    )
    assert project_block_match, f"[project] table not found in {PYPROJECT}"
    block = project_block_match.group(1)
    version_match = re.search(r'^version\s*=\s*"([^"]+)"', block, re.MULTILINE)
    assert version_match, f"version key not found in [project] table of {PYPROJECT}"
    return version_match.group(1)


def _server_version() -> str:
    """Return server.__version__ by loading server.py from the repo root."""
    module_name = "_test_version_server_module"
    module_path = REPO_ROOT / "server.py"
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get(module_name)
    sys.modules[module_name] = module
    sys.path.insert(0, str(REPO_ROOT))
    try:
        spec.loader.exec_module(module)  # type: ignore[union-attr]
        return module.__version__
    finally:
        sys.path.remove(str(REPO_ROOT))
        if previous is None:
            sys.modules.pop(module_name, None)
        else:
            sys.modules[module_name] = previous


def test_server_version_matches_pyproject() -> None:
    """server.__version__ must equal the version in pyproject.toml [project]."""
    expected = _pyproject_version()
    actual = _server_version()
    assert actual == expected, (
        f"server.py __version__ is {actual!r} but pyproject.toml [project] version"
        f" is {expected!r} ({PYPROJECT})"
    )


def test_uplugin_version_matches_pyproject() -> None:
    """AccelByteUITools.uplugin VersionName must equal the pyproject.toml version."""
    expected = _pyproject_version()
    data = json.loads(UPLUGIN.read_text(encoding="utf-8"))
    actual = data["VersionName"]
    assert actual == expected, (
        f"AccelByteUITools.uplugin VersionName is {actual!r} but pyproject.toml"
        f" [project] version is {expected!r} ({UPLUGIN})"
    )
