"""
scripts/run_pipeline.py
------------------------
CLI entry point for the full OIG-Guardian pipeline.

Usage:
    # Validator only (no API key needed):
    python scripts/run_pipeline.py --no-llm

    # Full pipeline (requires ANTHROPIC_API_KEY in .env):
    python scripts/run_pipeline.py

    # Custom data dir:
    python scripts/run_pipeline.py --data-dir data/raw --output-dir data/processed
"""

import sys
import os
import argparse

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from agents.pipeline import run_pipeline


def main():
    parser = argparse.ArgumentParser(description="Run OIG-Guardian compliance pipeline")
    parser.add_argument("--data-dir",   default="data/raw",       help="Input CSV directory")
    parser.add_argument("--output-dir", default="data/processed",  help="Output JSON directory")
    parser.add_argument("--no-llm",     action="store_true",        help="Validator only, skip Claude API calls")
    parser.add_argument("--no-remediate", action="store_true",      help="Explain flags but skip remediation")
    args = parser.parse_args()

    explain   = not args.no_llm
    remediate = not args.no_llm and not args.no_remediate

    result = run_pipeline(
        data_dir=args.data_dir,
        output_dir=args.output_dir,
        explain=explain,
        remediate=remediate,
        verbose=True,
    )

    print(f"\nDone. {result['flags']} flags written to {result.get('remediation_report') or result.get('audit_report')}")


if __name__ == "__main__":
    main()
