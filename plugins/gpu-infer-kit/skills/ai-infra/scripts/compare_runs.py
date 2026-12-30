"""Compatibility entry point for controlled comparisons in the installed bundle."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5] / "scripts/shared"))
from run_comparison import REQUIRED, compare, label, main, require, summary


if __name__ == "__main__":
    raise SystemExit(main())
