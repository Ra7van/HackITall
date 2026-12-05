"""Run: python -m spicebot --server URL --api-key KEY [--config cfg.json] [--log-dir logs]"""
from __future__ import annotations

import argparse
import logging
import os

from .bot import Bot
from .config import BotConfig


def main() -> None:
    ap = argparse.ArgumentParser(prog="spicebot")
    ap.add_argument("--server", default=os.environ.get("SPICE_SERVER", "http://localhost:8080"))
    ap.add_argument("--api-key", default=os.environ.get("SPICE_API_KEY"))
    ap.add_argument("--config", default=os.environ.get("SPICE_CONFIG"))
    ap.add_argument("--log-dir", default="logs")
    ap.add_argument("--label", default="")
    ap.add_argument("--log-level", default="INFO")
    ap.add_argument("--record-raw", action="store_true",
                    help="also write every stream event, raw, to <log-dir>/<label>_<stamp>.events.jsonl")
    ap.add_argument("--friendly", nargs="*", default=None,
                    help="practice only: names of our other teams in the same game (split rounds, avoid their zones)")
    a = ap.parse_args()
    if not a.api_key:
        ap.error("--api-key (or SPICE_API_KEY) is required")
    logging.basicConfig(level=getattr(logging, a.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = BotConfig.load(a.config)
    if a.friendly:
        cfg.friendly_teams = list(a.friendly)
    bot = Bot(a.server, a.api_key, cfg, log_dir=a.log_dir, label=a.label,
              record_raw=a.record_raw)
    try:
        bot.run()
    except KeyboardInterrupt:
        bot.stop_flag.set()


if __name__ == "__main__":
    main()
