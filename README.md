# AccelByte Unreal SDK MCP Server

An MCP (Model Context Protocol) server that provides access to AccelByte's Unreal SDK documentation, symbols, and code snippets. This server enables AI assistants and development tools to search and retrieve information about SDK classes, functions, and code examples.

## Overview

This MCP server indexes and provides access to:
- **Symbols**: Classes, structs, functions, enums, and other symbols from both the Unreal SDK and OSS SDK documentation
- **Source Code**: Source files from the Byte Wars tutorial modules
- **Code Snippets**: Tutorial code snippets from the same Byte Wars files

The server uses a cache-based approach for fast startup times. The symbol caches, the snippet cache, and the source index ship with the server, so these tools and resources work without a build step. See [Cache Generation](#cache-generation).

## Prerequisites

- **Python** 3.10 or later
- **Git** (only for cache generation)
- **XML Documentation Files**: Doxygen XML files for both Unreal SDK and OSS SDK should be placed in:
  - `data/unreal-sdk/` - Unreal SDK XML files
  - `data/oss-sdk/` - OSS SDK XML files

## Installation

### Run with uvx

[uv](https://docs.astral.sh/uv/) can install and start the server with one command:

```bash
uvx --from git+https://github.com/AccelByte/unreal-sdk-mcp-server@main accelbyte-unreal-sdk-mcp-server
```

The GitHub repository `AccelByte/unreal-sdk-mcp-server` is the public mirror of this Bitbucket repository, and the AccelByte AI Plugin installs from it. The `Jenkinsfile.github` job copies `main` to the mirror when it runs with `ACTION=PUSH`, so a change merged here reaches `uvx` users only after that job runs.

### Run from a clone

1. Clone or download this repository. On Windows, clone with `git -c core.longpaths=true clone`, because some XML file paths are long.
2. Install dependencies:

```bash
pip install -r requirements.txt
```

## Cache Generation

The repository includes all caches. Run cache generation only after you change the files in `data/unreal-sdk/`, `data/oss-sdk/`, or `data/bytewars-snippets/`.

### Generate All Caches

```bash
python generate_cache.py
```

This script does these steps:
1. **Parse XML Documentation**: Extract symbols from the Doxygen XML files for the Unreal SDK and the OSS SDK.
2. **Index the shipped Byte Wars files**: Write `data/bytewars-snippets/index.json`.
3. **Index a local Byte Wars clone** (optional): Clone the latest `tutorialmodules` branch of [accelbyte-unreal-bytewars-game](https://github.com/AccelByte/accelbyte-unreal-bytewars-game) and index it. Use `--skip-clone` to skip this step.
4. **Index Code Snippets**: Extract the code snippets from `data/bytewars-snippets/`.

Options:
- `--bytewars-repo <path>` and `--bytewars-ref <tag>`: Read the Byte Wars commit, the plugin versions, and the changed files from a local Byte Wars checkout. Use the tag that `data/bytewars-snippets/` came from. Without these options, the script keeps the values that are in the current `index.json`.
- `--skip-clone`: Do not clone Byte Wars. Step 3 needs network access.

### Cache Files

The repository includes these files:

- `data/cache/unreal-sdk-symbols.json`: Symbols from the Unreal SDK XML
- `data/cache/oss-sdk-symbols.json`: Symbols from the OSS SDK XML
- `data/cache/bytewars-snippets.json`: Code snippets from the Byte Wars tutorial modules
- `data/bytewars-snippets/index.json`: The source index. It lists the Byte Wars source files, classes, and methods, and records the Byte Wars version (see [Byte Wars Examples](#byte-wars-examples)).

Step 3 writes a second source index, `source-index.json`, to a `.cache/` directory outside the repository. The repository does not include it. If this file is present, the server uses it for the `source://` resources instead of the shipped index.

### Byte Wars Examples

The source files and snippets come from a copy of the Byte Wars tutorial modules in `data/bytewars-snippets/`. The `index.json` file records the source of the copy:

| Field | Value |
|---|---|
| Byte Wars tag | `2.19.3` (commit `fa91e788869a896df1159d4aa8d5c2edc4e9630e`) |
| AccelByte Unreal SDK | 28.5.0 |
| AccelByte OSS | 0.13.8 |
| AccelByte Network Utilities | 5.0.4 |

Two files in the copy are different from Byte Wars `2.19.3`. `Access/AuthEssentials/AuthEssentialsSubsystem.cpp` and `AuthEssentialsSubsystem.h` contain added code that queries the player's achievements after a successful login (`QueryPlayerAchievements`). Byte Wars does not contain this code, and it has no achievements module. The `localChanges` field in `index.json` lists these files.

The server returns the same snippets and source files for every SDK version. `search_snippets` reports the Byte Wars tag and the SDK versions, so you can compare them with the SDK version in your project.

To update the copy to a different Byte Wars tag:
1. Copy `Source/AccelByteWars/TutorialModules/` from that tag into `data/bytewars-snippets/`.
2. Run `python generate_cache.py --bytewars-repo <path to Byte Wars> --bytewars-ref <tag> --skip-clone`.
3. Update the table above.

### Cache Generation Notes

- Cache generation can take several minutes. The time depends on the size of the XML files.
- Step 3 clones Byte Wars to `.cache/accelbyte-unreal-bytewars-game/` outside the repository, if the clone does not exist.
- If cache generation fails, make sure that:
  - The XML files are in `data/unreal-sdk/` and `data/oss-sdk/`.
  - You have network access to GitHub, or you use `--skip-clone`.
  - You have sufficient disk space.

## Running the Server

Start the MCP server:

```bash
python server.py
```

The server defaults to stdio transport, which is required for MCP clients like Claude Code and Cursor. It will:
- Load all cache files on startup
- Display warnings if cache files are missing or empty
- Accept MCP protocol requests via stdin/stdout

### SSE Transport

To run with HTTP/SSE transport instead:

```bash
python server.py --transport=sse --port=3000
```

SSE endpoints:
- `http://localhost:3000/sse` — SSE connection endpoint
- `http://localhost:3000/messages/` — POST message endpoint

### Server Startup

On startup, the server will log:
- Number of symbols loaded from each SDK
- Source index statistics (files, classes, methods)
- Snippet count

If any cache is missing, you'll see warnings instructing you to run `generate_cache.py`.

## Tools

The server provides tools for searching and retrieving SDK information, getting implementation guidance, and installing the Unreal SDK. Tools that return or suggest AccelByte code (search_symbols, search_snippets, search_example_components, describe_symbols, describe_example_components, get_accelbyte_how_to) include a top-level `sdkRequirement` field in their response stating that the AccelByte Unreal SDK (and OSS/NetworkUtilities if used) must be installed for the code to work and that `install_unreal_sdk` can be used if needed.

### AccelByte UI Tools

The MCP server also exposes tools for project-local UMG Widget Blueprint generation through `Plugins/AccelByteUITools`.

The server repository includes the Unreal editor plugin package at `data/AccelByteUITools`. Starting the MCP server does not install that package into an Unreal project; downstream assistant or project setup flows should copy it into the target project when Widget Blueprint generation is needed. Keep `AccelByteUITools.uplugin`, `Source/`, `Content/`, and `Tools/` together when moving or installing the package.

- `accelbyte_ui_bridge_health`: checks the running Unreal Editor bridge at `http://127.0.0.1:48757` unless `bridgeUrl` is provided.
- `accelbyte_ui_validate`: validates an AccelByteUITools JSON spec without launching Unreal. Required: `projectPath`, `specPath`.
- `accelbyte_ui_resolve`: resolves a Widget Blueprint spec without creating assets. Required: `projectPath`, `specPath`. Optional: `bridgeUrl`, `workspaceRoot`, `writeNormalizedSpecPath`, `auto_approve_style`.
- `accelbyte_ui_generate`: generates a Widget Blueprint from a spec. Required: `projectPath`, `specPath`. Optional: `mode` (`bridge`, `commandlet`, `auto`, `verify-only` compatibility alias for `accelbyte_ui_resolve`), `force`, `bridgeUrl`, `editorExe`, `workspaceRoot`.
- `accelbyte_ui_patch`: patches an existing Widget Blueprint from a patch JSON file. Required: `projectPath`, `patchPath`. Optional: `mode` (`bridge`, `commandlet`, `auto`), `bridgeUrl`, `editorExe`, `workspaceRoot`.
- `unreal_live_coding_compile`: triggers a Live Coding compile through the running Unreal Editor bridge. Optional: `bridgeUrl`, `waitForCompletion`, `timeoutSeconds`. Waiting calls cap the bridge request at 105 seconds and then poll only newly appended UnrealBuildTool log output for the remaining timeout budget, returning diagnostic context when available.
- `unreal_editor_status`: detects whether Unreal Editor is running for the target `.uproject`. Required: `projectPath`.
- `unreal_close_editor`: closes the running editor for the target `.uproject`. Required: `projectPath`, `userApproved`. Optional: `timeoutSeconds`, `force`.
- `unreal_build_editor`: runs a full editor-target `Build.bat` rebuild and returns parsed compile diagnostics. Required: `projectPath`, `userApproved`. Optional: `engineRoot`, `buildBatPath`, `target`, `platform`, `configuration`, `timeoutSeconds`.
- `unreal_launch_editor`: launches Unreal Editor for the target `.uproject`. Required: `projectPath`, `userApproved`. Optional: `engineRoot`, `editorExe`, `extraArgs`.

Use `mode: "bridge"` when Unreal Editor is already running with the plugin loaded. For script-backed widgets, write the C++ class, call `unreal_live_coding_compile` with `waitForCompletion: true`, then validate and generate through bridge mode. Use `mode: "auto"` only for non-script-backed widgets where commandlet fallback is acceptable. `validate` and all file paths are restricted to the resolved project root.

For newly generated script-backed `UCLASS` files, Live Coding cannot register the new reflected type. Agents should ask for explicit user approval, use `unreal_editor_status` / `unreal_close_editor` if the editor blocks a full rebuild, run `unreal_build_editor`, fix only current generated UI files when compile diagnostics point there, and then ask approval to relaunch with `unreal_launch_editor`.

When invoking the bundled `accelbyte_ui_tools.py` CLI directly from PowerShell, capture JSON output before filtering it. Direct pipelines into early-closing consumers such as `Select-Object -First 1` can close stdout while Python is still writing and produce exit code `255` even after a successful operation. Use `$output = & python ... 2>&1`, check `$LASTEXITCODE`, then pipe `$output` to `Select-String` / `Select-Object`.

By default, generated/temp request specs should be written under `Saved/Generated/Spec/` in the target project. Generated project widget assets should use Unreal virtual paths under `/Game/AGS/UI/Generated/`, which correspond to on-disk content under `<project-root>/Content/AGS/UI/Generated/`. These are defaults only; user-specified project-local paths are allowed when they remain valid for Unreal and the project module layout.

Example:

```json
{
  "projectPath": "D:/demo/bytewarscore",
  "specPath": "Saved/Generated/Spec/WBP_AGS_LeaderboardPanel.json",
  "mode": "auto",
  "force": true
}
```

### 1. `search_symbols`

Search for symbols (classes, structs, functions, etc.) in the SDK documentation.

**Parameters:**
- `query` (required, string): Search query that matches symbol names, types, or descriptions
- `source` (optional, enum): Filter by SDK source - `"oss-sdk"` or `"unreal-sdk"`
- `type` (optional, enum): Filter by symbol type - `"class"`, `"struct"`, `"function"`, `"enum"`, `"namespace"`, `"variable"`
- `limit` (optional, number): Maximum results to return (default: 20)

**Returns:**
- Array of symbol results with:
  - `id`: Symbol identifier (e.g., `"FOnlineIdentityAccelByte@cpp"`)
  - `type`: Symbol type (e.g., `"class"`, `"struct"`)
  - `description`: Brief description extracted from XML documentation

**Example:**
```json
{
  "query": "login",
  "source": "oss-sdk",
  "type": "class",
  "limit": 10
}
```

**Scoring:**
- OSS SDK symbols are prioritized (receive +100 base score)
- Exact name matches score higher than partial matches
- Results are sorted by relevance score

### 2. `search_snippets`

Search for code snippets from tutorial modules by query, area, or tags.

**Parameters:**
- `query` (optional, string): Search query that matches snippet content, name, or function
- `area` (optional, string): Filter by area (e.g., `"auth"`, `"party"`, `"chat"`, `"session"`, `"store"`, `"cloudsave"`, `"statistics"`, `"friends"`, `"presence"`, `"matchmaking"`)
- `tags` (optional, array of strings): Filter by tags (all specified tags must match). Examples: `"authentication"`, `"login"`, `"multiplayer"`, `"messaging"`, `"storage"`, `"monetization"`
- `limit` (optional, number): Maximum results to return (default: 20)

**Returns:**
- Array of snippet results with:
  - `id`: Snippet identifier
  - `uri`: Resource URI for fetching the snippet
  - `name`: Snippet name
  - `area`: Functional area (e.g., `"access"`, `"monetization"`)
  - `function`: Function name
  - `file`: Source file name
  - `description`: Human-readable description
- `exampleSource`: The Byte Wars tag, commit, plugin versions (`sdkVersions`), and changed files (`localChanges`) of the snippets. See [Byte Wars Examples](#byte-wars-examples).
- `nextSteps` (only when there are results): A note to compare the snippets' SDK version with the SDK version in your project

**Example:**
```json
{
  "query": "device id login",
  "area": "access",
  "tags": ["authentication"],
  "limit": 5
}
```

### 3. `describe_symbols`

Get detailed information about specific symbols, including their fields, methods, and related code snippets.

**Parameters:**
- `symbolIds` (required, array of strings): List of symbol IDs to describe (e.g., `["FOnlineIdentityAccelByte@cpp", "FOnlineSubsystemAccelByte@cpp"]`)
- `includeSnippets` (optional, boolean): Whether to include relevant snippet links (default: `true`)
- `snippetLimit` (optional, number): Maximum number of relevant snippets per symbol (default: 5)

**Returns:**
- Array of symbol descriptions with:
  - `id`: Symbol identifier
  - `name`: Full symbol name
  - `type`: Symbol type
  - `source`: SDK source (`"oss-sdk"` or `"unreal-sdk"`)
  - `uri`: Resource URI
  - `fields`: Object containing field definitions with types and descriptions
  - `methods`: Object containing method definitions with parameters, return types, and descriptions
  - `snippets`: Array of relevant code snippets that use this symbol
  - `snippetCount`: Number of snippets found

**Example:**
```json
{
  "symbolIds": ["FOnlineIdentityAccelByte@cpp"],
  "includeSnippets": true,
  "snippetLimit": 5
}
```

### 4. `get_accelbyte_how_to`

Get implementation best practices and how-to guides for common AccelByte tasks. Provides step-by-step instructions, code templates, and links to related snippets and example components.

**Parameters:**
- `topic` (required, string): The topic or question you need guidance on (e.g., `"get api client"`, `"add api call"`, `"authentication"`, `"matchmaking"`). Supports partial matches and keywords.
- `include_code_examples` (optional, boolean): Whether to include related code snippets from the snippet index (default: `true`)
- `include_components` (optional, boolean): Whether to include related example components (default: `true`)

**Available Topics:**
- **get-apiclient** - How to Get AccelByte API Client Instance
- **add-api-call** - How to Add New API Calls to Unreal SDK
- **authentication** - How to Authenticate Users with AccelByte
- **matchmaking** - How to Implement Matchmaking with AccelByte
- **achievements** - How to Query and Display Player Achievements

**Returns:**
- `guide`: Structured guide with:
  - `id`, `title`, `source_url`: Basic metadata
  - `overview`: Description of the topic
  - `methods`: Different approaches with code templates, prerequisites, and steps
  - `steps`: Overall implementation steps (for topics with sequential processes)
  - `best_practices`: Recommended practices
  - `common_pitfalls`: Things to avoid
  - `related_content`: Related snippets and example components (if enabled)
- `sdkRequirement`: SDK installation note

**Example:**
```json
{
  "topic": "get api client",
  "include_code_examples": true,
  "include_components": true
}
```

See [BEST_PRACTICES.md](BEST_PRACTICES.md) for detailed documentation.

### 5. `search_example_components`

Search for ready-made, drop-in example components, including full Unreal C++/Slate panels and controllers for common AccelByte flows such as achievements, stats, friends, and login queue.

**Parameters:**
- `intent` (required, string): Natural language description of what the component should do (e.g. `"show my player achievements"`, `"display login queue status"`).
- `service` (optional, string): Filter by AccelByte service (e.g. `"achievements"`, `"statistics"`, `"friends"`, `"auth"`, `"store"`).
- `language` (optional, string): Filter by implementation language (e.g. `"unreal-cpp"`).
- `limit` (optional, number): Maximum number of components to return (default: 5).

**Returns:**
- Component metadata, including class names, public interfaces, and `fileResourceUris`.
- `sdkRequirement`: SDK installation note.

Use the returned `fileResourceUris` with `describe_example_components` or the standard MCP resources/read handler to fetch the actual `.h` and `.cpp` files.

**Example:**
```json
{
  "intent": "show player achievements",
  "service": "achievements",
  "language": "unreal-cpp",
  "limit": 3
}
```

### 6. `describe_example_components`

Fetch the actual source code content for example component files returned by `search_example_components`.

**Parameters:**
- `fileResourceUris` (required, array of strings): Resource URIs from `search_example_components` results, such as `example-file://AccelByteAchievementsPanel.h` or `example-file://AccelByteAchievementsPanel.cpp`.

**Returns:**
- The requested `.h` or `.cpp` file content for the example component.

**Example:**
```json
{
  "fileResourceUris": [
    "example-file://AccelByteAchievementsPanel.h",
    "example-file://AccelByteAchievementsPanel.cpp"
  ]
}
```

### 7. `install_unreal_sdk`

Download from GitHub and install AccelByte Unreal components into an Unreal project; optionally update `.uproject`, Build files, and DefaultEngine.ini. Supports the **AccelByte Game SDK**, **AccelByte OSS** (Online Subsystem), and **AccelByteNetworkUtilities**. All plugins are installed under `Plugins/Accelbyte/` with full integration (plugin entries, Build.cs, Target.cs, and default config where applicable).

**Parameters:**
- `projectPath` (required, string): Path to the Unreal project root (directory containing the `.uproject` file). Use an absolute path or a path relative to `workspaceRoot`.
- `components` (optional, array of strings): Components to install: `"sdk"` (AccelByte Game SDK), `"oss"` (Online Subsystem), `"networkUtilities"` (AccelByteNetworkUtilities). Default `["sdk"]`. Install order: networkUtilities, sdk, oss. Use `["sdk", "oss", "networkUtilities"]` for full integration.
- `workspaceRoot` (optional, string): Workspace root used to resolve a relative `projectPath`. Defaults to current working directory.
- `source` (optional, enum): How to get each component - `"release"` (default) = download latest release ZIP from GitHub; `"git"` = clone the repository via Git.
- `version` (optional, string): For `source: "release"`: tag name (e.g. `"v1.2.0"`). Omit for latest release. For `source: "git"`: branch or tag to clone. Applies to all components.
- `setupProjectFiles` (optional, boolean): If `true`, add plugins to `.uproject`, `Build.cs`, and `Target.cs`, and add default AccelByte config (and [OnlineSubsystem] when using OSS) to `DefaultEngine.ini`. Default `false`.
- `regenerateProjectFiles` (optional, boolean): If `true`, run UnrealVersionSelector (Windows) or GenerateProjectFiles (Mac) to regenerate the IDE project files (`.sln` / `.vcxproj`) after setup. Default `false`.

**Returns:**
- `success` (boolean): Whether the operation succeeded.
- `installedPaths` (array of strings, if success): Full paths to the installed plugin folders (e.g. `Project/Plugins/Accelbyte/AccelByteUe4Sdk`, `Project/Plugins/Accelbyte/OnlineSubsystemAccelByte`).
- `message` (string): Human-readable result or next steps.
- `setupDetails` (array, optional): When `setupProjectFiles` is true, list of changes made; when `regenerateProjectFiles` succeeds, includes the regeneration message.
- `regenerateResult` (object, optional): When `regenerateProjectFiles` is true, `{ success, message }` (and `stderr` on failure).

**Example (SDK only, default):**
```json
{
  "projectPath": "C:/MyGame",
  "source": "release",
  "setupProjectFiles": true
}
```

**Example (full integration: SDK + OSS + NetworkUtilities):**
```json
{
  "projectPath": "C:/MyGame",
  "components": ["sdk", "oss", "networkUtilities"],
  "source": "release",
  "setupProjectFiles": true,
  "regenerateProjectFiles": true
}
```

After installation, configure `DefaultEngine.ini` with your AGS credentials. See the [official AccelByte Unreal SDK install docs](https://docs.accelbyte.io/gaming-services/getting-started/setup-game-sdk/unreal-sdk) for manual steps and configuration.

## Resources

The server exposes several types of resources that can be listed and read:

### Symbol Resources

**URI Format:**
- `unreal-sdk/cpp://{symbolId}` - Unreal SDK symbols
- `oss-sdk/cpp://{symbolId}` - OSS SDK symbols

**Example:** `oss-sdk/cpp://FOnlineIdentityAccelByte@cpp`

**Content:** Full JSON representation of the symbol, including all fields, methods, and metadata.

### Source File Resources

**URI Format:**
- `source://{filePath}` - File path relative to the Byte Wars tutorial modules folder (e.g., `source://Access/AuthEssentials/AuthEssentialsSubsystem.cpp`)
- `source://class/{ClassName}` - Class implementation lookup

**Content:** Full source code of the file in C++ format. The server reads only the files that the source index lists.

### Snippet Resources

**URI Format:**
- `snippet://{snippetId}` - Code snippet (e.g., `snippet://oss/access/login`)

**Content:** JSON object containing:
- Snippet metadata (id, name, area, function, file)
- File path and line numbers
- Tags and uses
- Associated symbols
- Full code content
- `exampleSource`: The Byte Wars tag and plugin versions of the snippet

## Usage Examples

### Example 1: Find Login Classes

```json
{
  "tool": "search_symbols",
  "arguments": {
    "query": "login",
    "source": "oss-sdk",
    "type": "class"
  }
}
```

### Example 2: Get Detailed Symbol Information

```json
{
  "tool": "describe_symbols",
  "arguments": {
    "symbolIds": ["FOnlineIdentityAccelByte@cpp"],
    "includeSnippets": true
  }
}
```

### Example 3: Find Authentication Snippets

```json
{
  "tool": "search_snippets",
  "arguments": {
    "area": "access",
    "tags": ["authentication", "login"],
    "limit": 10
  }
}
```

### Example 4: Read a Symbol Resource

```
Resource URI: oss-sdk/cpp://FOnlineIdentityAccelByte@cpp
```

Returns the full symbol definition as JSON.

### Example 5: Read a Code Snippet

```
Resource URI: snippet://oss/access/login
```

Returns the snippet with full code content and metadata.

### Example 6: Get AccelByte How-To Guide for API Client

```json
{
  "tool": "get_accelbyte_how_to",
  "arguments": {
    "topic": "get api client",
    "include_code_examples": true,
    "include_components": true
  }
}
```

Returns a comprehensive guide with multiple methods, code templates, and related snippets/components.

## Troubleshooting

### Cache Files Missing

If you see warnings about missing cache files:
1. Ensure XML files are in `data/unreal-sdk/` and `data/oss-sdk/`
2. Run `python generate_cache.py` to regenerate all caches

### Empty Search Results

- Verify cache files were generated successfully
- Check that XML files contain the expected documentation
- Try broader search queries (fewer filters)

### Server Won't Start

- Check Python version: `python --version` (should be 3.10+)
- Verify dependencies are installed: `pip install -r requirements.txt`
- Check for errors in cache files (may need to regenerate)

### Source Index Empty

- Make sure that `data/bytewars-snippets/index.json` exists. The server logs a warning when it cannot find a source index.
- If you generated a local source index with `generate_cache.py`, the server uses it instead of `index.json`. To use the shipped index again, delete `source-index.json` from the `.cache/` directory outside the repository.

## Project Structure

```
.
├── server.py              # Main MCP server implementation
├── parser.py              # XML parser for symbol extraction
├── source_indexer.py      # Source code and snippet indexing
├── generate_cache.py      # Cache generation script
├── sdk_installer.py       # Unreal SDK download and installation
├── requirements.txt       # Python dependencies
├── README.md              # This file
├── BEST_PRACTICES.md      # Best practices tool documentation
├── TRANSPORT.md           # Transport modes documentation
├── pyproject.toml         # Package definition for uvx and pip
├── MANIFEST.in            # Data files included in the package
└── data/                  # XML documentation, caches, and best practices
    ├── unreal-sdk/        # Unreal SDK XML files
    ├── oss-sdk/           # OSS SDK XML files
    ├── cache/             # Symbol and snippet caches
    │   ├── unreal-sdk-symbols.json
    │   ├── oss-sdk-symbols.json
    │   └── bytewars-snippets.json
    ├── bytewars-snippets/ # Byte Wars tutorial module files
    │   └── index.json     # Source index and Byte Wars version
    └── best-practices.json # Best practices content
```

## License

Apache-2.0

See [LICENSE](LICENSE) and [NOTICE](NOTICE). The Byte Wars example code under `data/bytewars-snippets/`, and its copy in `data/cache/bytewars-snippets.json`, is not covered by this license; it keeps its own license, `data/bytewars-snippets/LICENSE.md`.

