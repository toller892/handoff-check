"""Command-line entry point."""

import argparse
from pathlib import Path
import sys

from .api import ApiError
from .ori import OriError
from .runner import FailedCheck, run, verify


def main(argv=None):
    parser = argparse.ArgumentParser(prog="handoff-check", description="Test cross-agent task handoffs.")
    actions = parser.add_subparsers(dest="action", required=True)
    start = actions.add_parser("run", help="Run the synthetic test. Default is offline.")
    source = start.add_mutually_exclusive_group()
    source.add_argument("--writer", default="reference", help="reference or provider:model")
    source.add_argument("--reuse", type=Path, help="Reuse the checkpoint from a verified run directory")
    start.add_argument("--reader", default="reference", help="reference or provider:model")
    start.add_argument("--out", type=Path, required=True, help="New output directory")
    check = actions.add_parser("verify", help="Recheck a saved run offline")
    check.add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "run":
            report = run(args.out, args.writer, args.reader, args.reuse)
        else:
            report = verify(args.folder)
    except FailedCheck as exc:
        print("Check failed:", exc, file=sys.stderr)
        return 1
    except FileExistsError:
        print("Output exists. Choose a fresh --out directory.", file=sys.stderr)
        return 2
    except (OSError, ValueError, ApiError, OriError, KeyError, TypeError) as exc:
        print("Run error:", str(exc) if isinstance(exc, (ApiError, OriError, ValueError))
              else "Check input files, permissions and run metadata.", file=sys.stderr)
        return 2
    print(f"Verified {len(report['cases'])} scenarios. "
          f"{report['writer']['agent']} -> {report['reader']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
