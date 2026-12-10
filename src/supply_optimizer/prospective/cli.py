"""Separate CLI for prospective episodes and paired experiments."""

import argparse
from pathlib import Path

from .environment import ROOT_SEED, SCENARIOS, SPLITS
from .evaluation import Experiment, HORIZONS, run_experiment
from .forecasting import METHODS
from .policies import Settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    episode = commands.add_parser("episode", help="one paired episode under A, B, C and D")
    episode.add_argument("--scenario", choices=SCENARIOS, default="normal")
    episode.add_argument("--weeks", type=int, default=24)
    experiment = commands.add_parser("experiment", help="checkpointed paired experiment")
    experiment.add_argument("--profile", choices=("pilot", "exploratory", "full"), default="pilot")
    experiment.add_argument("--blocks", type=int, default=1)
    for command in (episode, experiment):
        command.add_argument("--horizon", choices=HORIZONS, type=int, default=4)
        command.add_argument("--method", choices=METHODS, default="seasonal_naive")
        command.add_argument("--lookback", choices=(4, 8), type=int, default=4)
        command.add_argument("--buffer-quantile", type=float, default=0.)
        command.add_argument("--split", choices=tuple(SPLITS), default="development")
        command.add_argument("--seed", type=int, default=ROOT_SEED)
        command.add_argument("--time-limit", type=float, default=.5)
        command.add_argument("--oracle-time-limit", type=float, default=1.)
        command.add_argument("--mip-gap", type=float, default=.005)
        command.add_argument("--wall-seconds", type=float, required=True)
        command.add_argument("--max-calls", type=int, required=True)
        command.add_argument("--output", type=Path, required=True)
        command.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    try:
        settings = Settings(args.method, args.horizon, args.lookback, args.buffer_quantile, args.time_limit, args.mip_gap)
        spec = Experiment(getattr(args, "profile", "episode"), args.split, settings, getattr(args, "blocks", 1),
                          args.wall_seconds, args.max_calls, args.oracle_time_limit, args.seed,
                          getattr(args, "weeks", 24), getattr(args, "scenario", "normal"))
        result = run_experiment(spec, args.output, resume=args.resume)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"{exc}\n")
    print(f"{result['status']}: {result['solver_calls']} solver calls, "
          f"{result['fallbacks']} fallbacks, {result['paired_rows']} paired comparisons")
    return 0 if result["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
