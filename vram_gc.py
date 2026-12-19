#!/usr/bin/env python
"""Preview local cleanup. Add --apply to execute the requested mode."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "dashboard"))
_REPO = Path(__file__).resolve().parents[2] / "hermes-agent"
if _REPO.is_dir():
    sys.path.insert(0, str(_REPO))

import plugin_api as pa


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["clean", "deep", "zombies"], default="clean",
                        help="clean: models, deep: models and registered helpers, zombies: verified orphans only")
    parser.add_argument("--apply", "--kill", action="store_true", help="execute instead of previewing")
    parser.add_argument("--no-sidecar", action="store_true", help="allow model-only cleanup")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        result = pa.gc(dry_run=not args.apply, mode=args.mode,
                       include_sidecar=False if args.no_sidecar else None)
    except Exception as exc:
        result = {"ok": False, "error": str(exc)}
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        strata = result.get("strata") or {}
        if not args.apply:
            print("Preview only. Use --apply to execute.")
        models = result.get("ejected" if args.apply else "would_eject", [])
        print("llama.cpp:", ", ".join(models) or "-")
        print("Strata:", ", ".join(strata.get("unloaded_models" if args.apply else "loaded", [])) or "-")
        helpers = (result.get("stopped", []) + result.get("killed", []) if args.apply
                   else result.get("auxiliaries", []))
        for row in helpers:
            print(f"{row['role']} (PID {row['pid']})")
        before, after = result.get("vram_before_mb"), result.get("vram_after_mb")
        if before is not None and after is not None and args.apply:
            print(f"GPU 0: {before} -> {after} MiB ({before-after:+d} MiB freed)")
        if result.get("error"):
            print(result["error"], file=sys.stderr)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
