#!/usr/bin/env python3
"""
Cache generation entry point.
Generates symbol, source index, and snippet caches.
Python translation of generateCache.js.
"""

import argparse
import sys
from pathlib import Path

BASE_DIR = Path(__file__).parent
SOURCES_DIR = BASE_DIR / "data"
UNREAL_SDK_XML_DIR = SOURCES_DIR / "unreal-sdk"
OSS_SDK_DIR = SOURCES_DIR / "oss-sdk"
CACHE_DIR = BASE_DIR.parent / ".cache"


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument(
        "--bytewars-repo",
        type=Path,
        help="Local Byte Wars Unreal checkout used to record the tag, commit, plugin versions, "
        "and locally changed files in data/bytewars-snippets/index.json",
    )
    arg_parser.add_argument(
        "--bytewars-ref",
        help="Byte Wars tag that data/bytewars-snippets/ was copied from (e.g. 2.19.3)",
    )
    arg_parser.add_argument(
        "--skip-clone",
        action="store_true",
        help="Skip cloning the latest Byte Wars branch into ../.cache for the local source index",
    )
    args = arg_parser.parse_args(argv)
    if (args.bytewars_repo is None) != (args.bytewars_ref is None):
        arg_parser.error("--bytewars-repo and --bytewars-ref must be used together")
    return args


def main(argv: list[str] | None = None) -> None:
    from parser import generate_symbols_cache
    from source_indexer import (
        generate_shipped_source_index,
        generate_snippet_cache,
        generate_source_index_cache,
    )

    args = _parse_args(argv)

    print("=== Generating Cache Files ===", file=sys.stderr)
    print(f"Base directory: {BASE_DIR}", file=sys.stderr)
    print("", file=sys.stderr)

    # 1. Generate symbols cache
    print("1. Generating symbols cache...", file=sys.stderr)
    try:
        print("   - unreal-sdk symbols...", file=sys.stderr)
        unreal_symbols = generate_symbols_cache(UNREAL_SDK_XML_DIR, "unreal-sdk", BASE_DIR)
        print(f"   + Generated {len(unreal_symbols)} unreal-sdk symbols", file=sys.stderr)

        print("   - oss-sdk symbols...", file=sys.stderr)
        oss_symbols = generate_symbols_cache(OSS_SDK_DIR, "oss-sdk", BASE_DIR)
        print(f"   + Generated {len(oss_symbols)} oss-sdk symbols", file=sys.stderr)
    except Exception as e:
        print(f"   x Error generating symbols cache: {e}", file=sys.stderr)
        sys.exit(1)

    print("", file=sys.stderr)

    # 2. Generate the shipped source index (data/bytewars-snippets/index.json)
    print("2. Generating shipped source index...", file=sys.stderr)
    try:
        shipped = generate_shipped_source_index(BASE_DIR, args.bytewars_repo, args.bytewars_ref)
        print(
            f"   + Generated shipped source index (Byte Wars {shipped.get('bytewarsTag')}): "
            f"{shipped['fileCount']} files, {shipped['classCount']} classes, "
            f"{shipped['methodCount']} methods, {len(shipped.get('localChanges') or [])} local changes",
            file=sys.stderr,
        )
    except Exception as e:
        import traceback
        print(f"   x Error generating shipped source index: {e}", file=sys.stderr)
        print(f"   Stack trace: {traceback.format_exc()}", file=sys.stderr)
        sys.exit(1)

    print("", file=sys.stderr)

    # 3. Generate the local source index from a clone of the latest Byte Wars branch
    if args.skip_clone:
        print("3. Skipping the local source index (--skip-clone)", file=sys.stderr)
    else:
        print("3. Generating source index cache...", file=sys.stderr)
        try:
            source_index = generate_source_index_cache(CACHE_DIR)
            file_count = len(source_index.get("files", {}))
            class_count = len(source_index.get("classes", {}))
            method_count = len(source_index.get("methods", {}))
            print(
                f"   + Generated source index: {file_count} files, "
                f"{class_count} classes, {method_count} methods",
                file=sys.stderr,
            )
        except Exception as e:
            import traceback
            print(f"   x Error generating source index cache: {e}", file=sys.stderr)
            print(f"   Stack trace: {traceback.format_exc()}", file=sys.stderr)
            sys.exit(1)

    print("", file=sys.stderr)

    # 4. Generate snippet index cache
    print("4. Generating snippet index cache...", file=sys.stderr)
    try:
        snippet_index = generate_snippet_cache(BASE_DIR)
        snippet_count = len(snippet_index.get("snippets", {}))
        print(f"   + Generated snippet index: {snippet_count} snippets", file=sys.stderr)
    except Exception as e:
        import traceback
        print(f"   x Error generating snippet index cache: {e}", file=sys.stderr)
        print(f"   Stack trace: {traceback.format_exc()}", file=sys.stderr)
        sys.exit(1)

    print("", file=sys.stderr)
    print("=== Cache Generation Complete ===", file=sys.stderr)


if __name__ == "__main__":
    main()
