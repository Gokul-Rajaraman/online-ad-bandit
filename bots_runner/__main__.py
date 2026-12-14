"""Run bots against the API.

    python -m bots_runner --serve                  wait for runs started from the stats page
    python -m bots_runner --minutes 2 --rate fast  run bots now, for local testing
"""

import argparse
import asyncio
import logging
import os
import time

from adbandit.scenarios import load_scenario
from bots_runner.runner import RATES, BotRunner
from bots_runner.service import serve_forever


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m bots_runner")
    parser.add_argument("--api", default=os.environ.get("API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--bot-key", default=os.environ.get("BOT_KEY", "dev-bot-key"))
    parser.add_argument("--serve", action="store_true", help="wait for run requests in Redis")
    parser.add_argument("--redis", default=os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"))
    parser.add_argument("--scenario", default="demo")
    parser.add_argument("--minutes", type=float, default=2.0)
    parser.add_argument("--rate", choices=sorted(RATES), default="fast")
    parser.add_argument("--seed", type=int)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    if args.serve:
        asyncio.run(serve_forever(args.api, args.bot_key, args.redis))
        return
    runner = BotRunner(args.api, args.bot_key, load_scenario(args.scenario), RATES[args.rate], seed=args.seed)
    stats = asyncio.run(runner.run(time.monotonic() + 60 * args.minutes))
    print(stats)


if __name__ == "__main__":
    main()
