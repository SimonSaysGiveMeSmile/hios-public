"""python3 -m hios demo | runs JOURNAL | show JOURNAL RUN"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .journal import Journal


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="hios", description="Inspect HiOS runs, or watch the demo.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="offline, crash and recovery in a few seconds")
    commands.add_parser("runs", help="list the runs in a journal").add_argument("journal", type=Path)
    show = commands.add_parser("show", help="print what happened in one run")
    show.add_argument("journal", type=Path)
    show.add_argument("run")
    args = parser.parse_args(argv)
    if args.command == "demo":
        from .demo import main as demo
        return demo()
    if not args.journal.is_file():
        print(f"no journal at {args.journal}", file=sys.stderr)
        return 2
    with Journal(args.journal) as journal:
        if args.command == "runs":
            for run in journal.runs():
                print(f"{run['id']}  {run['status']}  {run['reason']}")
            return 0
        try:
            print(f"{args.run}: {journal.run(args.run)['status']}")
        except KeyError:
            print(f"no run {args.run}", file=sys.stderr)
            return 2
        for event in journal.events(args.run):
            rest = {k: v for k, v in event.items() if k not in ("at", "node", "kind") and v not in (None, {}, "")}
            print(f"  {event['node'] or '-':12} {event['kind']:14} " + " ".join(f"{k}={v}" for k, v in rest.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
