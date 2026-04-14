"""
scripts/generate_data.py
-------------------------
Generates all 6 synthetic CSV files and saves them to data/raw/.

Usage:
    python scripts/generate_data.py
    python scripts/generate_data.py --n-claims 5000
"""

import sys
import os
import argparse

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


def main():
    parser = argparse.ArgumentParser(description="Generate OIG-Guardian synthetic data")
    parser.add_argument("--n-claims",    type=int, default=5000, help="Number of claim rows (default: 5000)")
    parser.add_argument("--output-dir",  type=str, default="data/raw", help="Output directory")
    parser.add_argument("--seed",        type=int, default=42, help="Random seed")
    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)

    # Import the generator (it lives in scripts/ or can be imported inline)
    # The full generator code is in scripts/generate_data_core.py
    # For now, run it directly:
    import importlib.util, pathlib

    core_path = pathlib.Path(__file__).parent / "generate_data_core.py"
    if core_path.exists():
        spec = importlib.util.spec_from_file_location("gen", core_path)
        mod  = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.N_CLAIMS   = args.n_claims
        mod.OUTPUT_DIR = args.output_dir
        mod.main()
    else:
        print(f"Generator core not found at {core_path}")
        print("Copy your generate_oig_data.py to scripts/generate_data_core.py")
        sys.exit(1)


if __name__ == "__main__":
    main()
