
"""Run the historical sales, lot-sizing and paired planning studies."""

import argparse
from pathlib import Path

from ..prospective.checkpoint import read_json
from ..prospective.policies import Settings
from . import flexibility, retail, study, trigeiro, workflow


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, argument):
        sub = commands.add_parser(name)
        sub.add_argument(argument, type=Path)
        sub.add_argument("output", type=Path)
        return sub

    command("prepare-retail", "archive")
    command("historical", "panel").add_argument("--horizon", type=int, choices=(1, 4), default=1)
    command("trigeiro", "archive").add_argument("--time-limit", type=float, default=60.)
    commands.add_parser("develop").add_argument("output", type=Path)
    command("sensitivity", "selection")
    command("pilot", "selection")
    command("freeze", "pilot")
    command("confirm", "protocol")
    sensitivity = commands.add_parser("flexibility")
    sensitivity.add_argument("output", type=Path)
    sensitivity.add_argument("--preflight", action="store_true")
    audit = commands.add_parser("verify-block")
    audit.add_argument("directory", type=Path)
    audit.add_argument("index", type=int)
    args = parser.parse_args()
    try:
        if args.command == "prepare-retail":
            result = retail.prepare(args.archive, args.output)
        elif args.command == "historical":
            result = workflow.historical(args.panel, args.output, horizon=args.horizon)
        elif args.command == "trigeiro":
            result = trigeiro.benchmark(args.archive, args.output, time_limit=args.time_limit)
        elif args.command == "develop":
            result = workflow.develop(args.output)
        elif args.command in ("sensitivity", "pilot"):
            settings = Settings(**read_json(args.selection)["settings"])
            if args.command == "sensitivity":
                args.output.mkdir(parents=True, exist_ok=True)
                result = workflow.penalty_sensitivity(args.output, settings)
            else:
                result = study.run_blocks(args.output, split="pilot", count=12, settings=settings,
                                          max_calls=12 * study.CALLS_PER_BLOCK, wall_seconds=7_200)
        elif args.command == "freeze":
            result = study.freeze(args.pilot, args.output)
        elif args.command == "confirm":
            result = study.confirm(args.protocol, args.output)
        elif args.command == "flexibility":
            result = flexibility.run(args.output, preflight=args.preflight)
        else:
            result = None
            print(f"{study.verify_saved_block(args.directory, args.index)} verified trajectories")
    except (ValueError, OSError) as exc:
        parser.exit(2, f"{exc}\n")
    if isinstance(result, dict):
        print(result.get("status", "complete"), flush=True)
        if args.command == "confirm" and result["status"] != "complete":
            return 3
        if args.command == "flexibility" and not args.preflight and result["status"] != "complete":
            return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
