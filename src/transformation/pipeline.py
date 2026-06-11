"""
RetailNexus - Transformation Pipeline Orchestrator
Runs the full Bronze -> Silver -> Gold pipeline in order:
  1. Cleaner   (Bronze -> Silver)
  2. SCD Type 2 (Silver -> Gold dim_users)
  3. Star Schema (Silver -> Gold dims + fact)

Each step is independent — missing data is skipped gracefully.
"""
import sys
import os
import json

# ensure project root is on path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.transformation.cleaner import clean_all
from src.transformation.scd_logic import apply_scd_type_2
from src.transformation.star_schema import build_star_schema

# Marker line the API parses out of stdout to surface a structured summary.
SUMMARY_MARKER = "__PIPELINE_SUMMARY__"


def run_pipeline() -> dict:
    """Execute the full Bronze -> Silver -> Gold pipeline.

    Each stage runs independently, but the result is reported honestly: a stage
    that raises is recorded as failed (summary['ok'] = False) instead of being
    swallowed into a blanket 'complete OK'. Tables that are simply absent are
    reported as 'not built', not as failures."""
    print("=" * 60)
    print("  RetailNexus Transformation Pipeline")
    print("=" * 60)

    summary = {"ok": True, "stages": {}}

    # Step 1: Bronze -> Silver
    print("\n> Step 1/3: Cleaning raw data (Bronze -> Silver)")
    try:
        clean_results = clean_all() or {}
        cleaned = [k for k, v in clean_results.items() if v]
        summary["stages"]["clean"] = {"ok": True, "cleaned": cleaned}
    except Exception as e:
        print(f"[Pipeline] Cleaner error: {e}")
        summary["stages"]["clean"] = {"ok": False, "error": str(e)}
        summary["ok"] = False
        cleaned = []

    # If the cleaner produced no Silver at all, there is nothing to model — stop
    # rather than letting the Gold builders run against stale/empty inputs.
    if not cleaned and summary["stages"]["clean"]["ok"]:
        print("[Pipeline] No Silver data produced - skipping SCD and Star Schema.")
        summary["stages"]["scd"] = {"ok": True, "skipped": "no silver data"}
        summary["stages"]["star"] = {"ok": True, "skipped": "no silver data", "built": []}
        _print_summary(summary)
        return summary

    # Step 2: SCD Type 2 on Users
    print("\n> Step 2/3: Applying SCD Type 2 (dim_users)")
    try:
        apply_scd_type_2()
        summary["stages"]["scd"] = {"ok": True}
    except FileNotFoundError:
        print("[Pipeline] Silver users not found - skipping SCD (no user data uploaded)")
        summary["stages"]["scd"] = {"ok": True, "skipped": "no silver users"}
    except Exception as e:
        print(f"[Pipeline] SCD error: {e}")
        summary["stages"]["scd"] = {"ok": False, "error": str(e)}
        summary["ok"] = False

    # Step 3: Build Star Schema (works with whatever Silver data is available)
    print("\n> Step 3/3: Building Star Schema (Silver -> Gold)")
    try:
        build_results = build_star_schema() or {}
        built = [k for k, v in build_results.items() if v]
        summary["stages"]["star"] = {"ok": True, "built": built}
    except Exception as e:
        print(f"[Pipeline] Star Schema error: {e}")
        summary["stages"]["star"] = {"ok": False, "error": str(e)}
        summary["ok"] = False

    _print_summary(summary)
    return summary


def _print_summary(summary: dict) -> None:
    print("\n" + "=" * 60)
    print("  Pipeline complete" if summary["ok"] else "  Pipeline FAILED")
    print("=" * 60)
    # Machine-readable summary for the API to parse.
    print(f"{SUMMARY_MARKER}{json.dumps(summary)}")


if __name__ == "__main__":
    result = run_pipeline()
    sys.exit(0 if result.get("ok") else 1)
