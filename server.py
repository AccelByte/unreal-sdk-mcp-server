#!/usr/bin/env python3
"""
AccelByte Unreal SDK MCP Server.
Provides AI assistants with access to AccelByte SDK documentation, symbols,
code snippets, and example components via the Model Context Protocol.
Python translation of server.js.
"""

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import mcp.types as types
import uvicorn
from mcp.server import Server
from mcp.server.sse import SseServerTransport
from mcp.server.stdio import stdio_server
from pydantic import AnyUrl
from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.routing import Mount, Route

from live_coding_tools import unreal_live_coding_compile
from parser import load_symbols
from sdk_installer import install_unreal_sdk
from unreal_project_tools import (
    unreal_build_editor,
    unreal_close_editor,
    unreal_editor_status,
    unreal_launch_editor,
)
from source_indexer import (
    index_example_components,
    index_snippets,
    index_source_files,
    load_shipped_source_index,
    read_shipped_source_file,
    search_snippets,
)
from accelbyte_ui_tools import (
    generate_project_core_widgets,
    accelbyte_ui_bridge_health,
    accelbyte_ui_generate,
    accelbyte_ui_list_entry_candidates,
    accelbyte_ui_patch,
    accelbyte_ui_resolve,
    accelbyte_ui_validate,
    accelbyte_ui_verify_backing_class,
)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).parent
SOURCES_DIR = BASE_DIR / "data"
_TOOLS_DIR = BASE_DIR / "data" / "AccelByteUITools" / "Tools"
_RECIPES_DIR = _TOOLS_DIR / "specs" / "recipes"
UNREAL_SDK_XML_DIR = SOURCES_DIR / "unreal-sdk"
OSS_SDK_DIR = SOURCES_DIR / "oss-sdk"

# Source index cache is one level up from the server (matches JS: join(__dirname, "..", ".cache"))
CACHE_DIR = BASE_DIR.parent / ".cache"

SDK_REQUIREMENT_NOTE = (
    "The AccelByte Unreal SDK (and OSS / NetworkUtilities if used) must be installed in your "
    "Unreal project for this code or API to work. If not already installed, use the "
    "install_unreal_sdk tool to download and set up the SDK(s)."
)

# ---------------------------------------------------------------------------
# Load data at startup (synchronous — same as JS top-level code)
# ---------------------------------------------------------------------------

unrealsdk_symbols: dict = {}
osssdk_symbols: dict = {}

try:
    print("Loading symbols from cache...", file=sys.stderr)
    unrealsdk_symbols = load_symbols(UNREAL_SDK_XML_DIR, "unreal-sdk", BASE_DIR, True, True) or {}
    osssdk_symbols = load_symbols(OSS_SDK_DIR, "oss-sdk", BASE_DIR, True, True) or {}

    unreal_count = len(unrealsdk_symbols)
    oss_count = len(osssdk_symbols)
    print(
        f"Loaded {unreal_count} unreal-sdk symbols, {oss_count} oss-sdk symbols from cache",
        file=sys.stderr,
    )

    if unreal_count == 0 and oss_count == 0:
        print(
            "WARNING: No symbols loaded from cache. "
            "Run 'python generate_cache.py' to generate cache files.",
            file=sys.stderr,
        )
except Exception as e:
    print(f"ERROR: Failed to load symbols from cache: {e}", file=sys.stderr)
    print("Run 'python generate_cache.py' to generate cache files.", file=sys.stderr)

# The shipped index (data/bytewars-snippets/index.json) describes the Byte Wars copy that the
# snippets come from. A source index generated locally from a clone of the latest Byte Wars branch
# (generate_cache.py) takes precedence for source:// resources when present.
def _select_source_index(clone_cache_dir: Path, shipped: dict | None) -> tuple[dict | None, str | None]:
    """Return (index, origin): the local clone index if present, else the shipped one, else (None, None)."""
    try:
        print("Loading source index from cache...", file=sys.stderr)
        return index_source_files(clone_cache_dir, True, True), "clone"
    except Exception as e:
        # Any failure falls back to the shipped index, but say why: a missing cache and a broken one
        # need different fixes.
        print(
            f"No locally generated source index in {clone_cache_dir} ({type(e).__name__}: {e})",
            file=sys.stderr,
        )
    if shipped:
        return shipped["index"], "shipped"
    return None, None


shipped_source_index: dict | None = load_shipped_source_index(BASE_DIR)
source_index, source_index_origin = _select_source_index(CACHE_DIR, shipped_source_index)

if source_index is not None:
    file_count = len(source_index.get("files", {}))
    class_count = len(source_index.get("classes", {}))
    method_count = len(source_index.get("methods", {}))
    origin_label = (
        f"shipped Byte Wars {shipped_source_index.get('bytewarsTag')}"
        if source_index_origin == "shipped"
        else f"local clone in {CACHE_DIR}"
    )
    print(
        f"Source index loaded ({origin_label}): "
        f"{file_count} files, {class_count} classes, {method_count} methods",
        file=sys.stderr,
    )
    if file_count == 0:
        print("WARNING: Source index is empty.", file=sys.stderr)
else:
    print("WARNING: No source index found; source:// resources are unavailable.", file=sys.stderr)


def _read_source_file(file_path: str) -> str:
    """Content of a source:// file: inline for a clone index, read from the shipped copy otherwise."""
    file_data = (source_index or {}).get("files", {}).get(file_path)
    if not file_data:
        raise ValueError(f"Source file not found: {file_path}")
    if "content" in file_data:
        return file_data["content"]
    return read_shipped_source_file(BASE_DIR, shipped_source_index, file_path)


def _impl_file_for_class(file_paths: list[str]) -> str:
    """File a source://class/ resource serves: the first .cpp, or the first file if there is none."""
    return next((f for f in file_paths if f.endswith(".cpp")), file_paths[0])


def _example_source_info() -> dict | None:
    """Byte Wars tag and plugin versions the shipped snippets come from, or None if unknown."""
    if not shipped_source_index or not shipped_source_index.get("bytewarsTag"):
        return None
    return {
        "bytewarsTag": shipped_source_index.get("bytewarsTag"),
        "commit": shipped_source_index.get("commit"),
        "sdkVersions": shipped_source_index.get("sdkVersions") or {},
        "localChanges": shipped_source_index.get("localChanges") or [],
    }

snippet_index: dict | None = None
try:
    print("Loading snippet index from cache...", file=sys.stderr)
    snippet_index = index_snippets(BASE_DIR, True, True)
    snippet_count = len(snippet_index.get("snippets", {}))
    print(f"Snippet index loaded: {snippet_count} snippets", file=sys.stderr)
    if snippet_count == 0:
        print(
            "WARNING: Snippet index is empty. "
            "Run 'python generate_cache.py' to generate cache files.",
            file=sys.stderr,
        )
except Exception as e:
    print(f"ERROR: Failed to load snippet index from cache: {e}", file=sys.stderr)
    print("Run 'python generate_cache.py' to generate cache files.", file=sys.stderr)

example_components_index: dict = {"components": {}, "byService": {}}
try:
    print("Indexing example components...", file=sys.stderr)
    example_components_index = index_example_components(BASE_DIR) or example_components_index
    component_count = len(example_components_index.get("components") or {})
    print(f"Example components indexed: {component_count} components", file=sys.stderr)
except Exception as e:
    print(f"ERROR: Failed to index example components: {e}", file=sys.stderr)

# ---------------------------------------------------------------------------
# MCP server
# ---------------------------------------------------------------------------

__version__ = "0.1.0"  # keep equal to [project] version in pyproject.toml

server = Server("sdk-mcp-server")


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------

@server.list_resources()
async def list_resources() -> list[types.Resource]:
    resources: list[types.Resource] = []

    if source_index:
        example_info = _example_source_info() if source_index_origin == "shipped" else None
        origin_note = f", Byte Wars {example_info['bytewarsTag']}" if example_info else ""
        for file_path, file_data in source_index.get("files", {}).items():
            resources.append(
                types.Resource(
                    uri=AnyUrl(f"source://{file_path}"),
                    name=Path(file_path).name,
                    description=(
                        f"{file_data.get('type', '')}: {file_path} "
                        f"({file_data.get('lines', 0)} lines{origin_note})"
                    ),
                    mimeType="text/x-c++",
                )
            )

        for class_name, file_paths in source_index.get("classes", {}).items():
            if not file_paths:
                continue
            impl_file = _impl_file_for_class(file_paths)
            resources.append(
                types.Resource(
                    uri=AnyUrl(f"source://class/{class_name}"),
                    name=f"{class_name} implementation",
                    description=f"Implementation of {class_name} in {impl_file}",
                    mimeType="text/x-c++",
                )
            )

    if snippet_index:
        for snippet_id, snippet in snippet_index.get("snippets", {}).items():
            tags_str = ", ".join(snippet.get("tags") or [])
            uses = snippet.get("uses") or []
            uses_str = f" | Uses: {', '.join(uses)}" if uses else ""
            resources.append(
                types.Resource(
                    uri=AnyUrl(snippet["uri"]),
                    name=snippet["name"],
                    description=(
                        f"Snippet: {snippet['area']}/{snippet['function']} "
                        f"| Tags: {tags_str}{uses_str} | {snippet['file']}"
                    ),
                    mimeType="application/json",
                )
            )

    if example_components_index and example_components_index.get("components"):
        for component in example_components_index["components"].values():
            service = component.get("service") or "unknown-service"
            description = component.get("description") or ""
            resources.append(
                types.Resource(
                    uri=AnyUrl(f"example://{component['id']}"),
                    name=component["id"],
                    description=f"Example component ({service}): {description}",
                    mimeType="application/json",
                )
            )

            for file in component.get("files") or []:
                file_name = Path(file).name
                mime = "text/x-c++" if file.endswith((".h", ".cpp")) else "text/plain"
                resources.append(
                    types.Resource(
                        uri=AnyUrl(f"example-file://{file}"),
                        name=file_name,
                        description=f"Example component source: {component['id']} - {file_name}",
                        mimeType=mime,
                    )
                )

    return resources


@server.read_resource()
async def read_resource(uri: AnyUrl) -> str:
    uri_str = str(uri)

    if uri_str.startswith("unreal-sdk/cpp://"):
        symbol_id = uri_str[len("unreal-sdk/cpp://"):]
        symbol = unrealsdk_symbols.get(symbol_id)
        if not symbol:
            raise ValueError(f"Resource not found: {uri_str}")
        return json.dumps(symbol, indent=2)

    if uri_str.startswith("oss-sdk/cpp://"):
        symbol_id = uri_str[len("oss-sdk/cpp://"):]
        symbol = osssdk_symbols.get(symbol_id)
        if not symbol:
            raise ValueError(f"Resource not found: {uri_str}")
        return json.dumps(symbol, indent=2)

    if uri_str.startswith("snippet://"):
        if not snippet_index:
            raise ValueError("Snippet indexing is not available")
        snippet_id = uri_str[len("snippet://"):]
        snippet = snippet_index["snippets"].get(snippet_id)
        if not snippet:
            raise ValueError(f"Snippet not found: {uri_str}")
        snippet_data = {
            "id": snippet["id"],
            "uri": snippet["uri"],
            "name": snippet["name"],
            "area": snippet["area"],
            "function": snippet["function"],
            "file": snippet["file"],
            "filePath": snippet["filePath"],
            "startLine": snippet["startLine"],
            "endLine": snippet["endLine"],
            "language": snippet["language"],
            "tags": snippet["tags"],
            "uses": snippet["uses"],
            "symbols": snippet["symbols"],
            "content": snippet["content"],
        }
        example_info = _example_source_info()
        if example_info:
            snippet_data["exampleSource"] = example_info
        return json.dumps(snippet_data, indent=2)

    if uri_str.startswith("example://"):
        if not example_components_index or not example_components_index.get("components"):
            raise ValueError("Example components index is not available")
        component_id = uri_str[len("example://"):]
        component = example_components_index["components"].get(component_id)
        if not component:
            raise ValueError(f"Example component not found: {uri_str}")
        return json.dumps(component, indent=2)

    if uri_str.startswith("example-file://"):
        if not example_components_index or not example_components_index.get("components"):
            raise ValueError("Example components index is not available")
        relative_path = uri_str[len("example-file://"):]
        full_path: str | None = None
        for component in example_components_index["components"].values():
            try:
                idx = component["files"].index(relative_path)
                full_path = component["filePaths"][idx]
                break
            except ValueError:
                continue
        if not full_path or not Path(full_path).exists():
            raise ValueError(f"Example component source file not found: {uri_str}")
        return Path(full_path).read_text(encoding="utf-8")

    if uri_str.startswith("source://"):
        if not source_index:
            raise ValueError("Source code indexing is not available")

        if uri_str.startswith("source://class/"):
            class_name = uri_str[len("source://class/"):]
            files = source_index.get("classes", {}).get(class_name) or []
            if not files:
                raise ValueError(f"No source files found for class: {class_name}")
            impl_file = _impl_file_for_class(files)
            return (
                f"// Source file: {impl_file}\n"
                f"\n"
                f"{_read_source_file(impl_file)}"
            )

        return _read_source_file(uri_str[len("source://"):])

    raise ValueError(f"Unknown resource URI format: {uri_str}")


# ---------------------------------------------------------------------------
# Tools — list
# ---------------------------------------------------------------------------

@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="search_symbols",
            description=(
                "Search for symbols in the SDK documentation by name, type, or description. "
                "Returned code and APIs require the AccelByte Unreal SDK (and OSS/NetworkUtilities "
                "if used) to be installed; use install_unreal_sdk if needed."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query (searches in symbol name, type, and description)",
                    },
                    "source": {
                        "type": "string",
                        "description": "Filter by SDK source (oss-sdk or unreal-sdk)",
                        "enum": ["oss-sdk", "unreal-sdk"],
                    },
                    "type": {
                        "type": "string",
                        "description": "Filter by symbol type (class, struct, function, enum, namespace, variable)",
                        "enum": ["class", "struct", "function", "enum", "namespace", "variable"],
                    },
                    "limit": {
                        "type": "number",
                        "description": "Maximum number of results to return (default: 20)",
                        "default": 20,
                    },
                },
                "required": ["query"],
            },
        ),
        types.Tool(
            name="search_snippets",
            description=(
                "Search for code snippets by query, area, tags, or content. "
                "Helps find relevant code examples from the tutorial modules. "
                "Returned code and APIs require the AccelByte Unreal SDK (and OSS/NetworkUtilities "
                "if used) to be installed; use install_unreal_sdk if needed."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": (
                            "Search query - searches in snippet name, function name, tags, area, "
                            "content, and symbols. Leave empty to search by filters only."
                        ),
                    },
                    "area": {
                        "type": "string",
                        "description": (
                            "Filter by area (e.g., 'auth', 'party', 'chat', 'session', 'store', "
                            "'cloudsave', 'statistics', 'friends', 'presence', 'matchmaking', etc.)"
                        ),
                    },
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Filter by tags (all specified tags must match). "
                            "Examples: 'authentication', 'login', 'multiplayer', 'messaging', etc."
                        ),
                    },
                    "limit": {
                        "type": "number",
                        "description": "Maximum number of results to return (default: 20)",
                        "default": 20,
                    },
                },
                "required": [],
            },
        ),
        types.Tool(
            name="search_example_components",
            description=(
                "Search for ready-made, drop-in example components (full Unreal C++/Slate panels "
                "and controllers) that implement common AccelByte flows such as showing player "
                "achievements, stats, friends, login queue, etc. Returns component metadata "
                "including class names, public interfaces, and a fileResourceUris array. "
                "IMPORTANT: Use the standard MCP resources/read handler with the fileResourceUris "
                "(e.g., 'example-file://ComponentName.h') to fetch the actual source code files "
                "(.h and .cpp). The fileResourceUris are MCP resource URIs, not tool calls. "
                "Returned code and APIs require the AccelByte Unreal SDK (and OSS/NetworkUtilities "
                "if used) to be installed; use install_unreal_sdk if needed."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "intent": {
                        "type": "string",
                        "description": (
                            "Natural language description of what the component should do "
                            "(e.g. 'show my player achievements', 'display login queue status')."
                        ),
                    },
                    "service": {
                        "type": "string",
                        "description": (
                            "Optional filter by AccelByte service "
                            "(e.g. 'achievements', 'statistics', 'friends', 'auth', 'store')."
                        ),
                    },
                    "language": {
                        "type": "string",
                        "description": "Optional filter by implementation language (e.g. 'unreal-cpp').",
                    },
                    "limit": {
                        "type": "number",
                        "description": "Maximum number of components to return (default: 5).",
                        "default": 5,
                    },
                },
                "required": ["intent"],
            },
        ),
        types.Tool(
            name="describe_example_components",
            description=(
                "Fetch the actual source code content of example component files. "
                "Use this tool with fileResourceUris from search_example_components results "
                "(e.g., 'example-file://AccelByteAchievementsPanel.h') to get the complete "
                ".h or .cpp file content."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "fileResourceUris": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Array of fileResourceUris from search_example_components results "
                            "(e.g., ['example-file://AccelByteAchievementsPanel.h', "
                            "'example-file://AccelByteAchievementsPanel.cpp'])"
                        ),
                    },
                },
                "required": ["fileResourceUris"],
            },
        ),
        types.Tool(
            name="install_unreal_sdk",
            description=(
                "Generate an install_accelbyte_sdk.bat script in the Unreal project root. "
                "The script clones the requested AccelByte SDK components from GitHub and places "
                "them under Plugins/Accelbyte/. The user runs the script themselves."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "projectPath": {
                        "type": "string",
                        "description": (
                            "Path to the Unreal project root (directory containing the .uproject file). "
                            "Absolute path or relative to workspaceRoot."
                        ),
                    },
                    "components": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["sdk", "oss", "networkUtilities"]},
                        "description": (
                            "Components to include: 'sdk' (AccelByte Game SDK), 'oss' (Online Subsystem), "
                            "'networkUtilities' (AccelByteNetworkUtilities). Default ['sdk']. "
                            "Install order: networkUtilities, sdk, oss."
                        ),
                    },
                    "workspaceRoot": {
                        "type": "string",
                        "description": (
                            "Optional. Workspace root used to resolve a relative projectPath. "
                            "Defaults to current working directory."
                        ),
                    },
                    "version": {
                        "type": "string",
                        "description": "Branch or tag to clone (e.g. 'v28.0.0'). Omit for latest.",
                    },
                    "setupProjectFiles": {
                        "type": "boolean",
                        "description": (
                            "If true, include steps in the script to patch .uproject, Build.cs, "
                            "and Target.cs. Default false."
                        ),
                    },
                },
                "required": ["projectPath"],
            },
        ),
        types.Tool(
            name="accelbyte_ui_bridge_health",
            description="Check the AccelByteUITools editor bridge health endpoint.",
            inputSchema={
                "type": "object",
                "properties": {
                    "bridgeUrl": {
                        "type": "string",
                        "description": "Optional AccelByteUITools bridge base URL.",
                    },
                },
                "required": [],
            },
        ),
        types.Tool(
            name="accelbyte_ui_validate",
            description="Validate an AccelByteUITools JSON spec for an Unreal project.",
            inputSchema={
                "type": "object",
                "properties": {
                    "projectPath": {
                        "type": "string",
                        "description": "Path to the Unreal project root or .uproject file.",
                    },
                    "specPath": {
                        "type": "string",
                        "description": "Path to the widget spec JSON file, absolute or project-relative.",
                    },
                    "workspaceRoot": {
                        "type": "string",
                        "description": "Optional workspace root for resolving a relative projectPath.",
                    },
                    "writeNormalizedSpecPath": {
                        "type": "string",
                        "description": "Optional project-local path where the normalized themed spec should be written.",
                    },
                },
                "required": ["projectPath", "specPath"],
            },
        ),
        types.Tool(
            name="accelbyte_ui_generate",
            description=(
                "Generate a Widget Blueprint from an AccelByteUITools JSON spec using "
                "the editor bridge or commandlet. mode='verify-only' is a compatibility alias "
                "for accelbyte_ui_resolve."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "projectPath": {
                        "type": "string",
                        "description": "Path to the Unreal project root or .uproject file.",
                    },
                    "specPath": {
                        "type": "string",
                        "description": "Path to the widget spec JSON file, absolute or project-relative.",
                    },
                    "workspaceRoot": {
                        "type": "string",
                        "description": "Optional workspace root for resolving a relative projectPath.",
                    },
                    "bridgeUrl": {
                        "type": "string",
                        "description": "Optional AccelByteUITools bridge base URL.",
                    },
                    "mode": {
                        "type": "string",
                        "description": "Execution mode. bridge uses the editor bridge; commandlet uses the CLI; auto falls back to commandlet if the bridge is unavailable; verify-only resolves bindings without creating assets.",
                        "enum": ["bridge", "commandlet", "auto", "verify-only"],
                        "default": "bridge",
                    },
                    "force": {
                        "type": "boolean",
                        "description": "Overwrite an existing generated asset when supported.",
                        "default": False,
                    },
                    "editorExe": {
                        "type": "string",
                        "description": "Optional UnrealEditor-Cmd executable path for commandlet mode.",
                    },
                    "writeNormalizedSpecPath": {
                        "type": "string",
                        "description": "Optional project-local path where the normalized themed spec should be written.",
                    },
                    "auto_approve_style": {
                        "type": "boolean",
                        "description": "Automatically re-approve the style context fingerprint before generating (default true). Prevents style_context_approval_required errors after Build.bat rebuilds or after previous generate calls.",
                        "default": True,
                    },
                },
                "required": ["projectPath", "specPath"],
            },
        ),
        types.Tool(
            name="accelbyte_ui_resolve",
            description=(
                "Resolve an AccelByteUITools JSON spec without creating assets. "
                "Returns the normalized spec, bridge-resolved widget classes, resolved C++ "
                "binding types, expected collection entry classes, and rebuild advisories. "
                "Call this before writing script-backed C++ headers."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "projectPath": {
                        "type": "string",
                        "description": "Path to the Unreal project root or .uproject file.",
                    },
                    "specPath": {
                        "type": "string",
                        "description": "Path to the widget spec JSON file, absolute or project-relative.",
                    },
                    "workspaceRoot": {
                        "type": "string",
                        "description": "Optional workspace root for resolving a relative projectPath.",
                    },
                    "bridgeUrl": {
                        "type": "string",
                        "description": "Optional AccelByteUITools bridge base URL.",
                    },
                    "writeNormalizedSpecPath": {
                        "type": "string",
                        "description": "Optional project-local path where the normalized themed spec should be written.",
                    },
                    "auto_approve_style": {
                        "type": "boolean",
                        "description": "Automatically re-approve the style context fingerprint before resolving (default true).",
                        "default": True,
                    },
                },
                "required": ["projectPath", "specPath"],
            },
        ),
        types.Tool(
            name="accelbyte_ui_list_entry_candidates",
            description=(
                "Return project-compatible list row widget candidates for ListView, TileView, and TreeView entry_widget_class. "
                "Reads the approved style context to find project widgets that implement IUserObjectListEntry. "
                "Call this before setting entry_widget_class in any spec node for collection widgets."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "projectPath": {
                        "type": "string",
                        "description": "Path to the Unreal project root or .uproject file.",
                    },
                    "workspaceRoot": {
                        "type": "string",
                        "description": "Optional workspace root for resolving a relative projectPath.",
                    },
                },
                "required": ["projectPath"],
            },
        ),
        types.Tool(
            name="accelbyte_ui_verify_backing_class",
            description=(
                "Verify a script-backed widget C++ header against the validated "
                "AccelByteUITools bindings. Verify against the final generated C++ parent class "
                "in the spec; do not temporarily switch to AGS fallback parents. Generated bindings must "
                "use required BindWidget."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "projectPath": {
                        "type": "string",
                        "description": "Path to the Unreal project root or .uproject file.",
                    },
                    "specPath": {
                        "type": "string",
                        "description": "Path to the widget spec JSON file, absolute or project-relative.",
                    },
                    "headerPath": {
                        "type": "string",
                        "description": "Path to the script-backed C++ header, absolute or project-relative.",
                    },
                    "workspaceRoot": {
                        "type": "string",
                        "description": "Optional workspace root for resolving a relative projectPath.",
                    },
                    "autoApproveStyle": {
                        "type": "boolean",
                        "description": "Automatically refresh and approve the style context before verifying (default true). This allows newly written generated C++ parent headers to be discovered before compile.",
                        "default": True,
                    },
                },
                "required": ["projectPath", "specPath", "headerPath"],
            },
        ),
        types.Tool(
            name="accelbyte_ui_patch",
            description=(
                "Patch an existing Widget Blueprint using an AccelByteUITools patch JSON file "
                "through the editor bridge or commandlet. Supports legacy add-widget patches and "
                "op='set_widget_properties' patches for existing widgets such as PanelBackground."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "projectPath": {
                        "type": "string",
                        "description": "Path to the Unreal project root or .uproject file.",
                    },
                    "patchPath": {
                        "type": "string",
                        "description": (
                            "Path to the widget patch JSON file, absolute or project-relative. "
                            "For property updates use fields: asset_path, op='set_widget_properties', "
                            "widget_name, and properties."
                        ),
                    },
                    "workspaceRoot": {
                        "type": "string",
                        "description": "Optional workspace root for resolving a relative projectPath.",
                    },
                    "bridgeUrl": {
                        "type": "string",
                        "description": "Optional AccelByteUITools bridge base URL.",
                    },
                    "mode": {
                        "type": "string",
                        "description": "Execution mode. bridge uses the editor bridge; commandlet uses the CLI; auto falls back to commandlet if the bridge is unavailable.",
                        "enum": ["bridge", "commandlet", "auto"],
                        "default": "bridge",
                    },
                    "editorExe": {
                        "type": "string",
                        "description": "Optional UnrealEditor-Cmd executable path for commandlet mode.",
                    },
                },
                "required": ["projectPath", "patchPath"],
            },
        ),
        types.Tool(
            name="select_ags_recipe",
            description=(
                "Select the best AGS UI recipe and return its full JSON spec for a given feature request. "
                "Use this as structural reference only; generated project widgets must still compose flat specs "
                "from the approved project style context instead of copying AGS FeatureBlock class_path values. "
                "Returns layout name, reason, and the complete recipe_spec JSON for reference."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "request": {
                        "type": "string",
                        "description": "Natural-language description of the feature (e.g. 'login with device ID', 'leaderboard', 'player statistics').",
                    },
                },
                "required": ["request"],
            },
        ),
        types.Tool(
            name="generate_project_core_widgets",
            description=(
                "Generate lightweight project-styled Blueprint widgets to replace AGSUI/Core atoms "
                "(AGSLoadingIndicator, AGSEmptyState, AGSErrorState, AGSStatusMessage, etc.) that have "
                "no project-owned equivalent. Generated widgets are stored at /Game/AGS/UI/Components/ "
                "and registered in the project's component registry for reuse in all future generated widgets. "
                "Requires the Unreal Editor bridge to be running. Defaults to the four state-panel roles "
                "(state_loading, state_empty, state_error, state_idle) when no roles are specified."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "projectPath": {
                        "type": "string",
                        "description": "Path to the Unreal project directory or .uproject file.",
                    },
                    "workspaceRoot": {
                        "type": "string",
                        "description": "Optional workspace root for resolving relative paths.",
                    },
                    "roles": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of core role keys to generate (e.g. ['state_loading', 'state_error']). Omit to use defaults.",
                    },
                    "role": {
                        "type": "string",
                        "description": "Single core role key to generate. Prefer roles for new callers.",
                    },
                    "allRoles": {
                        "type": "boolean",
                        "description": "Generate for all core roles that have a template. Overrides `roles`.",
                        "default": False,
                    },
                    "force": {
                        "type": "boolean",
                        "description": "Re-generate even if a generated widget already exists in the registry.",
                        "default": False,
                    },
                    "bridgeUrl": {
                        "type": "string",
                        "description": "Optional Unreal editor bridge base URL (default http://127.0.0.1:48757).",
                    },
                },
                "required": ["projectPath"],
            },
        ),
        types.Tool(
            name="unreal_live_coding_compile",
            description=(
                "Trigger an Unreal Editor Live Coding compile through the running editor bridge. "
                "Requires Unreal Editor to be open with the bridge plugin running and Live Coding enabled."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "bridgeUrl": {
                        "type": "string",
                        "description": "Optional Unreal editor bridge base URL.",
                    },
                    "waitForCompletion": {
                        "type": "boolean",
                        "description": "Whether the bridge should wait for compile completion before returning. Default true.",
                        "default": True,
                    },
                    "timeoutSeconds": {
                        "type": "number",
                        "description": "Timeout for the bridge request in seconds. Default 120.",
                        "default": 120,
                    },
                },
                "required": [],
            },
        ),
        types.Tool(
            name="unreal_editor_status",
            description=(
                "Detect whether Unreal Editor is running for a target .uproject. "
                "Use before a full editor-target rebuild to decide whether the editor must be closed."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "projectPath": {
                        "type": "string",
                        "description": "Path to the Unreal project directory or .uproject file.",
                    },
                    "workspaceRoot": {
                        "type": "string",
                        "description": "Optional workspace root for resolving relative paths.",
                    },
                },
                "required": ["projectPath"],
            },
        ),
        types.Tool(
            name="unreal_close_editor",
            description=(
                "Close the running Unreal Editor process for a target .uproject. Requires explicit "
                "user approval. Graceful close is attempted by default; forced termination requires "
                "passing force: true after separate user approval."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "projectPath": {
                        "type": "string",
                        "description": "Path to the Unreal project directory or .uproject file.",
                    },
                    "workspaceRoot": {
                        "type": "string",
                        "description": "Optional workspace root for resolving relative paths.",
                    },
                    "userApproved": {
                        "type": "boolean",
                        "description": "Must be true after the user explicitly approves closing Unreal Editor.",
                    },
                    "timeoutSeconds": {
                        "type": "number",
                        "description": "How long to wait for the editor to exit after a close request. Default 30.",
                        "default": 30,
                    },
                    "force": {
                        "type": "boolean",
                        "description": "Force-kill the editor. Use only after separate explicit user approval.",
                        "default": False,
                    },
                },
                "required": ["projectPath", "userApproved"],
            },
        ),
        types.Tool(
            name="unreal_build_editor",
            description=(
                "Run a full Unreal editor-target rebuild with Build.bat for a target .uproject. "
                "Requires explicit user approval. Defaults to <ProjectName>Editor Win64 Development "
                "with -Project=<uproject> -WaitMutex and returns parsed compile diagnostics."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "projectPath": {
                        "type": "string",
                        "description": "Path to the Unreal project directory or .uproject file.",
                    },
                    "workspaceRoot": {
                        "type": "string",
                        "description": "Optional workspace root for resolving relative paths.",
                    },
                    "userApproved": {
                        "type": "boolean",
                        "description": "Must be true after the user explicitly approves rebuilding the editor target.",
                    },
                    "engineRoot": {
                        "type": "string",
                        "description": "Optional Unreal Engine root; used to find Engine/Build/BatchFiles/Build.bat.",
                    },
                    "buildBatPath": {
                        "type": "string",
                        "description": "Optional explicit path to Build.bat.",
                    },
                    "target": {
                        "type": "string",
                        "description": "Optional Unreal target name. Default <ProjectName>Editor.",
                    },
                    "platform": {
                        "type": "string",
                        "description": "Optional Unreal build platform. Default Win64.",
                        "default": "Win64",
                    },
                    "configuration": {
                        "type": "string",
                        "description": "Optional Unreal build configuration. Default Development.",
                        "default": "Development",
                    },
                    "timeoutSeconds": {
                        "type": "number",
                        "description": "Build timeout in seconds. Default 1800.",
                        "default": 1800,
                    },
                },
                "required": ["projectPath", "userApproved"],
            },
        ),
        types.Tool(
            name="unreal_launch_editor",
            description=(
                "Launch Unreal Editor for a target .uproject after a successful full rebuild. "
                "Requires explicit user approval. "
                "Pass waitForBridge: true to block until the AccelByteUITools bridge is ready "
                "(polls every 3 s up to bridgeReadyTimeoutSeconds, default 300)."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "projectPath": {
                        "type": "string",
                        "description": "Path to the Unreal project directory or .uproject file.",
                    },
                    "workspaceRoot": {
                        "type": "string",
                        "description": "Optional workspace root for resolving relative paths.",
                    },
                    "userApproved": {
                        "type": "boolean",
                        "description": "Must be true after the user explicitly approves launching Unreal Editor.",
                    },
                    "engineRoot": {
                        "type": "string",
                        "description": "Optional Unreal Engine root; used to find Engine/Binaries/Win64/UnrealEditor.exe.",
                    },
                    "editorExe": {
                        "type": "string",
                        "description": "Optional explicit path to UnrealEditor.exe.",
                    },
                    "extraArgs": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional additional Unreal Editor command-line arguments.",
                    },
                    "waitForBridge": {
                        "type": "boolean",
                        "description": "If true, poll the AccelByteUITools bridge health endpoint after launch and block until it returns ok:true or the timeout expires. Default false.",
                    },
                    "bridgeReadyTimeoutSeconds": {
                        "type": "integer",
                        "description": "How long to wait for the bridge when waitForBridge is true. Default 300.",
                    },
                    "bridgeUrl": {
                        "type": "string",
                        "description": "Optional AccelByteUITools bridge base URL. Defaults to http://127.0.0.1:48757.",
                    },
                },
                "required": ["projectPath", "userApproved"],
            },
        ),
        types.Tool(
            name="describe_symbols",
            description=(
                "Get full descriptions of symbols by their IDs, including fields, methods, and links "
                "to relevant code snippets that use them. Returned code and APIs require the AccelByte "
                "Unreal SDK (and OSS/NetworkUtilities if used) to be installed; use install_unreal_sdk "
                "if needed."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "symbolIds": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "List of symbol IDs to describe "
                            "(e.g., ['AccelByte::FAccelByteMessagingSystem@cpp'])"
                        ),
                    },
                    "includeSnippets": {
                        "type": "boolean",
                        "description": "Whether to include relevant snippet links (default: true)",
                        "default": True,
                    },
                    "snippetLimit": {
                        "type": "number",
                        "description": "Maximum number of relevant snippets to return per symbol (default: 5)",
                        "default": 5,
                    },
                },
                "required": ["symbolIds"],
            },
        ),
        types.Tool(
            name="get_accelbyte_how_to",
            description=(
                "Get implementation best practices and how-to guides for common AccelByte tasks. "
                "Provides step-by-step instructions, code templates, and links to related snippets "
                "and example components."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "topic": {
                        "type": "string",
                        "description": (
                            "The topic or question you need guidance on "
                            "(e.g., 'get api client', 'add api call', 'authentication', 'matchmaking'). "
                            "Supports partial matches and keywords."
                        ),
                    },
                    "include_code_examples": {
                        "type": "boolean",
                        "description": "Whether to include related code snippets (default: true)",
                        "default": True,
                    },
                    "include_components": {
                        "type": "boolean",
                        "description": "Whether to include related example components (default: true)",
                        "default": True,
                    },
                },
                "required": ["topic"],
            },
        ),
    ]


# ---------------------------------------------------------------------------
# Tools — call
# ---------------------------------------------------------------------------

def _handle_search_symbols(args: dict) -> dict:
    query: str = args.get("query", "") or ""
    source_filter: str | None = args.get("source")
    type_filter: str | None = args.get("type")
    limit: int = int(args.get("limit") or 20)

    search_lower = query.lower()

    if source_filter == "unreal-sdk":
        symbols_to_search = unrealsdk_symbols
    elif source_filter == "oss-sdk":
        symbols_to_search = osssdk_symbols
    else:
        symbols_to_search = {**unrealsdk_symbols, **osssdk_symbols}

    scored_results = []
    for symbol_id, symbol in symbols_to_search.items():
        if type_filter and (symbol.get("type") or "").lower() != type_filter.lower():
            continue

        name_match = search_lower in (symbol.get("name") or "").lower()
        type_match = search_lower in (symbol.get("type") or "").lower()
        desc_match = search_lower in (symbol.get("description") or "").lower()

        if not (name_match or type_match or desc_match):
            continue

        is_oss_sdk = symbol_id not in unrealsdk_symbols
        score = 0
        if is_oss_sdk:
            score += 100
        if name_match:
            score += 50 if (symbol.get("name") or "").lower() == search_lower else 30
        if type_match:
            score += 10
        if desc_match:
            score += 5

        scored_results.append({
            "id": symbol_id,
            "type": symbol.get("type"),
            "description": symbol.get("description") or "",
            "score": score,
        })

    scored_results.sort(key=lambda x: x["score"], reverse=True)
    results = [{k: v for k, v in r.items() if k != "score"} for r in scored_results[:limit]]

    return {
        "results": results,
        "count": len(results),
        "filters": {"source": source_filter or None, "type": type_filter or None},
        "sdkRequirement": SDK_REQUIREMENT_NOTE,
    }


def _handle_search_snippets(args: dict) -> dict:
    if not snippet_index:
        raise RuntimeError("Snippet indexing is not available")

    query: str = args.get("query") or ""
    area: str | None = args.get("area")
    tags = args.get("tags") or []
    limit: int = int(args.get("limit") or 20)

    results = search_snippets(
        snippet_index,
        query=query,
        area=area,
        tags=tags if isinstance(tags, list) else [],
        limit=limit,
    )

    response = {
        "results": results,
        "count": len(results),
        "query": query or None,
        "filters": {"area": area or None, "tags": tags if tags else None},
        "sdkRequirement": SDK_REQUIREMENT_NOTE,
    }

    example_info = _example_source_info()
    if example_info:
        response["exampleSource"] = example_info
        if results:
            sdk_version = example_info["sdkVersions"].get("unrealSdk")
            sdk_label = f" (AccelByte Unreal SDK {sdk_version})" if sdk_version else ""
            response["nextSteps"] = (
                f"These snippets come from Byte Wars {example_info['bytewarsTag']}{sdk_label}. "
                "If the project uses a different SDK version, check these APIs against it."
            )
    return response


def _handle_search_example_components(args: dict) -> dict:
    intent: str = args.get("intent") or ""
    service: str | None = args.get("service")
    language: str | None = args.get("language")
    limit: int = int(args.get("limit") or 5)

    if not example_components_index or not example_components_index.get("components"):
        raise RuntimeError("Example components index is not available")

    intent_lower = intent.lower()
    tokens = [t for t in intent_lower.split() if t]

    def build_integration_hint(component: dict) -> str:
        controller = component.get("controllerClass") or "your controller class"
        ui_widget = component.get("uiWidgetClass")
        pub = component.get("publicInterface") or {}
        has_init = bool(pub.get("initialise"))
        has_build = bool(pub.get("buildWidget"))
        has_show = bool(pub.get("show"))

        parts = []
        parts.append(
            f"Use {controller}"
            + (f" and {ui_widget}" if ui_widget else "")
            + " as a drop-in component after AccelByte login."
        )

        if has_init:
            parts.append(
                f"After obtaining an AccelByte::FApiClientPtr on login, call 'initialise' "
                f"({pub['initialise']}) once to bind the SDK client."
            )

        if has_build:
            parts.append(
                f"Call 'buildWidget' ({pub['buildWidget']}) to get an SWidget and add it to your HUD or viewport."
            )
        elif has_show:
            parts.append(
                f"Call 'show' ({pub['show']}) from your UI flow to display the panel."
            )

        if component.get("service") == "achievements":
            parts.append(
                "This component already handles querying achievement definitions and user progress; "
                "you usually don't need to call the achievements API directly."
            )

        mod_deps = component.get("moduleDependencies") or []
        if mod_deps:
            parts.append(
                "First ensure the AccelByte Unreal SDK (and OSS/NetworkUtilities if used) is installed "
                "in your project (use the install_unreal_sdk tool). "
                f"Then add these to your module's Build.cs PublicDependencyModuleNames: {', '.join(mod_deps)}."
            )

        int_hints = component.get("integrationHints") or []
        if int_hints:
            parts.append(" ".join(int_hints))

        return " ".join(parts)

    scored: list = []
    for component in example_components_index["components"].values():
        if service and component.get("service") and component["service"] != service:
            continue
        if language and component.get("language") and component["language"] != language:
            continue

        score = 0
        matched = False
        matched_tokens: set = set()

        haystack = " ".join([
            component.get("description") or "",
            component.get("id") or "",
            component.get("service") or "",
            component.get("controllerClass") or "",
            component.get("uiWidgetClass") or "",
            component.get("rowWidgetClass") or "",
        ]).lower()

        if tokens:
            for token in tokens:
                if not token:
                    continue
                occurrences = haystack.count(token)
                if occurrences > 0:
                    score += occurrences * 10
                    matched = True
                    matched_tokens.add(token)
        else:
            matched = True

        if service and component.get("service") == service:
            score += 50

        if not matched:
            continue

        match_type = "reference_example"
        is_recommended = component.get("recommended", True)

        if tokens and matched_tokens:
            coverage = len(matched_tokens) / len(tokens)
            if coverage >= 0.6 and score >= 40:
                match_type = "exact_solution"
            elif coverage > 0:
                match_type = "partial_match"

        if not is_recommended and match_type == "exact_solution":
            is_recommended = True

        scored.append({
            "component": component,
            "score": score,
            "matchType": match_type,
            "recommended": is_recommended,
        })

    scored.sort(key=lambda x: x["score"], reverse=True)

    limited = []
    for item in scored[:limit]:
        c = item["component"]
        file_resource_uris = [f"example-file://{f}" for f in (c.get("files") or [])]
        limited.append({
            "id": c["id"],
            "service": c.get("service"),
            "provider": c.get("provider"),
            "language": c.get("language"),
            "description": c.get("description"),
            "controllerClass": c.get("controllerClass"),
            "entryStruct": c.get("entryStruct"),
            "uiWidgetClass": c.get("uiWidgetClass"),
            "rowWidgetClass": c.get("rowWidgetClass"),
            "publicInterface": c.get("publicInterface"),
            "asyncState": c.get("asyncState"),
            "dataModel": c.get("dataModel"),
            "engineConfiguration": c.get("engineConfiguration") or {},
            "backendRequirements": c.get("backendRequirements") or {},
            "files": c.get("files"),
            "fileResourceUris": file_resource_uris,
            "drop_in_ready": c.get("dropInReady", True) is not False,
            "recommended": bool(item["recommended"]),
            "match_type": item["matchType"],
            "integration_hint": build_integration_hint(c),
            "moduleDependencies": c.get("moduleDependencies") or [],
            "integrationHints": c.get("integrationHints") or [],
            "resourceUri": f"example://{c['id']}",
        })

    return {
        "results": limited,
        "count": len(limited),
        "intent": intent or None,
        "filters": {"service": service or None, "language": language or None},
        "sdkRequirement": SDK_REQUIREMENT_NOTE,
    }


def _handle_describe_symbols(args: dict) -> dict:
    symbol_ids = args.get("symbolIds") or []
    include_snippets: bool = bool(args.get("includeSnippets", True))
    snippet_limit: int = int(args.get("snippetLimit") or 5)

    if not isinstance(symbol_ids, list) or not symbol_ids:
        raise RuntimeError("symbolIds must be a non-empty array")

    results = []
    for symbol_id in symbol_ids:
        symbol = unrealsdk_symbols.get(symbol_id) or osssdk_symbols.get(symbol_id)

        if not symbol:
            results.append({"id": symbol_id, "error": "Symbol not found"})
            continue

        source = "unreal-sdk" if symbol_id in unrealsdk_symbols else "oss-sdk"
        uri = f"{source}/cpp://{symbol_id}"

        symbol_name = symbol.get("name", "")
        name_parts = symbol_name.split("::")
        base_name = name_parts[-1]

        relevant_snippets = []
        if include_snippets and snippet_index:
            for snip_id, snippet in snippet_index["snippets"].items():
                matches = False

                content = snippet.get("content") or ""
                if symbol_name in content or base_name in content:
                    matches = True

                if not matches and snippet.get("symbols"):
                    all_syms = (
                        list(snippet["symbols"].get("classes") or [])
                        + list(snippet["symbols"].get("methods") or [])
                        + list(snippet["symbols"].get("functions") or [])
                    )
                    if any(
                        s == symbol_name or s == base_name
                        or symbol_name in s or s in symbol_name
                        for s in all_syms
                    ):
                        matches = True

                if matches:
                    relevant_snippets.append({
                        "id": snippet["id"],
                        "uri": snippet["uri"],
                        "name": snippet["name"],
                        "area": snippet["area"],
                        "function": snippet["function"],
                        "file": snippet["file"],
                        "description": f"{snippet['area']}/{snippet['function']} - {snippet['name']}",
                    })

            relevant_snippets.sort(
                key=lambda x: (
                    not (symbol_name in x["name"] or base_name in x["name"])
                )
            )
            relevant_snippets = relevant_snippets[:snippet_limit]

        results.append({
            "id": symbol_id,
            "name": symbol.get("name"),
            "type": symbol.get("type"),
            "source": source,
            "uri": uri,
            "fields": symbol.get("fields") or {},
            "methods": symbol.get("methods") or {},
            "snippets": relevant_snippets,
            "snippetCount": len(relevant_snippets),
        })

    return {
        "symbols": results,
        "count": len(results),
        "sdkRequirement": SDK_REQUIREMENT_NOTE,
    }


def _handle_describe_example_components(args: dict) -> dict:
    file_resource_uris = args.get("fileResourceUris") or []

    if not isinstance(file_resource_uris, list) or not file_resource_uris:
        raise RuntimeError("fileResourceUris must be a non-empty array")

    if not example_components_index or not example_components_index.get("components"):
        raise RuntimeError("Example components index is not available")

    results = []
    for file_resource_uri in file_resource_uris:
        if not file_resource_uri.startswith("example-file://"):
            results.append({
                "fileResourceUri": file_resource_uri,
                "error": (
                    f"Invalid fileResourceUri format. "
                    f"Expected 'example-file://...', got: {file_resource_uri}"
                ),
            })
            continue

        relative_path = file_resource_uri[len("example-file://"):]
        full_path: str | None = None
        component_id: str | None = None

        for comp in example_components_index["components"].values():
            try:
                idx = comp["files"].index(relative_path)
                full_path = comp["filePaths"][idx]
                component_id = comp["id"]
                break
            except ValueError:
                continue

        if not full_path or not Path(full_path).exists():
            results.append({
                "fileResourceUri": file_resource_uri,
                "relativePath": relative_path,
                "error": "Example component source file not found",
            })
            continue

        file_content = Path(full_path).read_text(encoding="utf-8")
        mime = "text/x-c++" if relative_path.endswith((".h", ".cpp")) else "text/plain"

        results.append({
            "fileResourceUri": file_resource_uri,
            "componentId": component_id,
            "relativePath": relative_path,
            "mimeType": mime,
            "content": file_content,
            "lineCount": file_content.count("\n") + 1,
        })

    return {
        "files": results,
        "count": len(results),
        "sdkRequirement": SDK_REQUIREMENT_NOTE,
    }


def _handle_get_accelbyte_how_to(args: dict) -> dict:
    topic: str = args.get("topic") or ""
    include_code_examples: bool = bool(args.get("include_code_examples", True))
    include_components_flag: bool = bool(args.get("include_components", True))

    if not topic or not isinstance(topic, str):
        raise RuntimeError("topic is required and must be a string")

    best_practices_path = BASE_DIR / "data" / "best-practices.json"
    if not best_practices_path.exists():
        raise RuntimeError(
            "Best practices data not found. Please ensure data/best-practices.json exists."
        )

    best_practices = json.loads(best_practices_path.read_text(encoding="utf-8"))

    if not isinstance(best_practices.get("guides"), list):
        raise RuntimeError("Invalid best practices data structure")

    topic_lower = topic.lower()
    scored_guides = []

    for guide in best_practices["guides"]:
        score = 0
        matched = False

        keywords = guide.get("keywords") or []
        for keyword in keywords:
            if keyword.lower() in topic_lower or topic_lower in keyword.lower():
                score += 10
                matched = True

        if guide.get("title") and topic_lower in guide["title"].lower():
            score += 20
            matched = True

        if guide.get("id") and topic_lower in guide["id"].lower():
            score += 15
            matched = True

        if matched:
            scored_guides.append({"guide": guide, "score": score})

    scored_guides.sort(key=lambda x: x["score"], reverse=True)

    if not scored_guides:
        return {
            "error": f'No best practice guide found for topic: "{topic}"',
            "availableTopics": [
                {"id": g["id"], "title": g.get("title"), "keywords": g.get("keywords")}
                for g in best_practices["guides"]
            ],
        }

    selected = scored_guides[0]["guide"]
    result: dict = {
        "id": selected.get("id"),
        "title": selected.get("title"),
        "source_url": selected.get("source_url"),
        "overview": selected.get("overview"),
        "methods": selected.get("methods"),
        "steps": selected.get("steps"),
        "directories": selected.get("directories"),
        "file_naming": selected.get("file_naming"),
        "best_practices": selected.get("best_practices"),
        "common_pitfalls": selected.get("common_pitfalls"),
        "related_content": {},
    }

    if include_code_examples and snippet_index and selected.get("related_snippets"):
        related_snippets: list = []
        rs = selected["related_snippets"]

        areas = rs.get("areas") or []
        for snip_id, snippet in snippet_index["snippets"].items():
            if snippet.get("area") in areas:
                related_snippets.append({
                    "id": snippet["id"],
                    "uri": snippet["uri"],
                    "name": snippet["name"],
                    "function": snippet["function"],
                    "area": snippet["area"],
                    "file": snippet["file"],
                })

        tags_filter = rs.get("tags") or []
        if isinstance(tags_filter, list):
            seen_ids = {s["id"] for s in related_snippets}
            for snip_id, snippet in snippet_index["snippets"].items():
                if snip_id in seen_ids:
                    continue
                snip_tags = snippet.get("tags") or []
                if all(
                    any(st.lower() in tag.lower() for st in snip_tags)
                    for tag in tags_filter
                ):
                    related_snippets.append({
                        "id": snippet["id"],
                        "uri": snippet["uri"],
                        "name": snippet["name"],
                        "function": snippet["function"],
                        "area": snippet["area"],
                        "file": snippet["file"],
                    })

        query_str = rs.get("query")
        if query_str:
            query_lower = query_str.lower()
            seen_ids = {s["id"] for s in related_snippets}
            for snip_id, snippet in snippet_index["snippets"].items():
                if snip_id in seen_ids:
                    continue
                if (
                    query_lower in (snippet.get("name") or "").lower()
                    or query_lower in (snippet.get("function") or "").lower()
                    or query_lower in (snippet.get("content") or "").lower()
                ):
                    related_snippets.append({
                        "id": snippet["id"],
                        "uri": snippet["uri"],
                        "name": snippet["name"],
                        "function": snippet["function"],
                        "area": snippet["area"],
                        "file": snippet["file"],
                    })

        result["related_content"]["snippets"] = related_snippets[:10]

    if include_components_flag and example_components_index and selected.get("related_components"):
        related_comps: list = []
        for component_name in selected["related_components"]:
            for comp_id, comp in example_components_index["components"].items():
                if (
                    component_name in (comp.get("controllerClass") or "")
                    or component_name in (comp.get("uiWidgetClass") or "")
                    or component_name.lower() in comp_id
                ):
                    related_comps.append({
                        "id": comp["id"],
                        "service": comp.get("service"),
                        "description": comp.get("description"),
                        "controllerClass": comp.get("controllerClass"),
                        "uiWidgetClass": comp.get("uiWidgetClass"),
                        "fileResourceUris": comp.get("fileResourceUris"),
                    })
                    break
        result["related_content"]["components"] = related_comps

    return {"guide": result, "sdkRequirement": SDK_REQUIREMENT_NOTE}


def _handle_select_ags_recipe(args: dict) -> dict:
    request: str = args.get("request") or ""
    if not request:
        raise ValueError("request must be a non-empty string.")

    selector_path = _TOOLS_DIR / "ags_recipe_selector.py"
    spec = importlib.util.spec_from_file_location("ags_recipe_selector", selector_path)
    if spec is None or spec.loader is None:
        raise ValueError(f"Could not load ags_recipe_selector from {selector_path}")

    module = importlib.util.module_from_spec(spec)
    previous_module = sys.modules.get("ags_recipe_selector")
    sys.modules["ags_recipe_selector"] = module  # register before exec so @dataclass resolves cls.__module__
    try:
        spec.loader.exec_module(module)
    finally:
        if previous_module is None:
            if sys.modules.get("ags_recipe_selector") is module:
                del sys.modules["ags_recipe_selector"]
        else:
            sys.modules["ags_recipe_selector"] = previous_module

    selection = module.select_ags_recipe(request)

    result = {
        "layout": selection.layout,
        "reason": selection.reason,
        "recipe_name": selection.recipe,
        "component": selection.component,
        "recipe_spec": None,
    }

    if selection.recipe:
        recipe_file = _RECIPES_DIR / selection.recipe
        if recipe_file.exists():
            recipe_data = json.loads(recipe_file.read_text(encoding="utf-8"))
            recipe_data.setdefault("style_mode", "agsui")
            result["recipe_spec"] = recipe_data

    return result


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    try:
        match name:
            case "search_symbols":
                result = _handle_search_symbols(arguments or {})
            case "search_snippets":
                result = _handle_search_snippets(arguments or {})
            case "search_example_components":
                result = _handle_search_example_components(arguments or {})
            case "describe_example_components":
                result = _handle_describe_example_components(arguments or {})
            case "describe_symbols":
                result = _handle_describe_symbols(arguments or {})
            case "install_unreal_sdk":
                result = await install_unreal_sdk(arguments or {})
            case "accelbyte_ui_bridge_health":
                result = await accelbyte_ui_bridge_health(arguments or {})
            case "accelbyte_ui_validate":
                result = await accelbyte_ui_validate(arguments or {})
            case "accelbyte_ui_generate":
                result = await accelbyte_ui_generate(arguments or {})
            case "accelbyte_ui_resolve":
                result = await accelbyte_ui_resolve(arguments or {})
            case "accelbyte_ui_list_entry_candidates":
                result = await accelbyte_ui_list_entry_candidates(arguments or {})
            case "accelbyte_ui_verify_backing_class":
                result = await accelbyte_ui_verify_backing_class(arguments or {})
            case "accelbyte_ui_patch":
                result = await accelbyte_ui_patch(arguments or {})
            case "select_ags_recipe":
                result = _handle_select_ags_recipe(arguments or {})
            case "unreal_live_coding_compile":
                result = await unreal_live_coding_compile(arguments or {})
            case "unreal_editor_status":
                result = await asyncio.to_thread(unreal_editor_status, arguments or {})
            case "unreal_close_editor":
                result = await asyncio.to_thread(unreal_close_editor, arguments or {})
            case "unreal_build_editor":
                result = await asyncio.to_thread(unreal_build_editor, arguments or {})
            case "unreal_launch_editor":
                result = await asyncio.to_thread(unreal_launch_editor, arguments or {})
            case "generate_project_core_widgets":
                result = await generate_project_core_widgets(arguments or {})
            case "get_accelbyte_how_to":
                result = _handle_get_accelbyte_how_to(arguments or {})
            case _:
                raise ValueError(f"Unknown tool: {name}")

        return [types.TextContent(type="text", text=json.dumps(result, indent=2))]
    except Exception as e:
        return [types.TextContent(type="text", text=json.dumps({"error": str(e)}, indent=2))]


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------

async def _start_stdio_server() -> None:
    async with stdio_server() as (read_stream, write_stream):
        options = server.create_initialization_options()
        # Server(version=...) exists only from mcp 1.2.0; setting the option works in every 1.x.
        options.server_version = __version__
        await server.run(read_stream, write_stream, options)
    print("MCP server running on stdio transport", file=sys.stderr)


async def _start_sse_server(port: int) -> None:
    sse = SseServerTransport("/messages/")

    async def handle_sse(request):
        async with sse.connect_sse(
            request.scope, request.receive, request._send
        ) as streams:
            options = server.create_initialization_options()
            # See _start_stdio_server for why the version is set on the options.
            options.server_version = __version__
            await server.run(streams[0], streams[1], options)

    starlette_app = Starlette(
        routes=[
            Route("/sse", endpoint=handle_sse),
            Mount("/messages/", app=sse.handle_post_message),
        ]
    )
    app = CORSMiddleware(
        starlette_app,
        allow_origin_regex=r"http://(?:localhost|127\.0\.0\.1|\[::1\]):\d+",
        allow_headers=["Content-Type"],
        expose_headers=["Content-Type"],
    )

    print(
        f"MCP server running on SSE transport at http://localhost:{port}",
        file=sys.stderr,
    )
    print(f"SSE endpoint: http://localhost:{port}/sse", file=sys.stderr)
    print(f"Message endpoint: http://localhost:{port}/messages/", file=sys.stderr)

    config = uvicorn.Config(app, host="127.0.0.1", port=port,  log_level="warning")
    uv_server = uvicorn.Server(config)
    await uv_server.serve()


def _parse_args() -> tuple[str, int]:
    transport = "stdio"
    port = 3000
    for arg in sys.argv[1:]:
        if arg.startswith("--transport="):
            transport = arg.split("=", 1)[1]
        elif arg.startswith("--port="):
            port = int(arg.split("=", 1)[1])
    return transport, port


async def _main() -> None:
    transport, port = _parse_args()
    print(f"Starting MCP server with {transport} transport...", file=sys.stderr)

    match transport:
        case "stdio":
            await _start_stdio_server()
        case "http" | "sse":
            await _start_sse_server(port)
        case _:
            print(f"Unknown transport: {transport}", file=sys.stderr)
            print("Valid options: stdio, http, sse", file=sys.stderr)
            sys.exit(1)


def main() -> None:
    try:
        asyncio.run(_main())
    except Exception as e:
        print(f"Server error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
