"""All tunable knobs in one place. Override from a JSON file with --config."""
from __future__ import annotations

import json
from dataclasses import dataclass, asdict, fields


@dataclass
class BotConfig:
    # ---- general assumptions (only used until estimated) ----
    assumed_playing_ticks: int = 500
    assumed_k: float = 3.0
    assumed_dpc: float = 1.5
    assumed_contract_fraction: float = 0.1   # maxContractDurationFraction (manual default) to turn the probed limit into a game length
    freeze_price: int = 999_999           # price >= reservation => zero demand, rating frozen

    # ---- auction ----
    competitive_margin_factor: float = 0.6   # margin in a contested zone relative to a monopoly zone
    weak_rival_weight: float = 1.0           # weight of a rival store in share computations (1 = equal)
    pair_completion_prob: float = 0.45       # chance we also win the partner store of a zone
    reserve_boot_ticks: int = 10             # working capital kept per store: demand * cost * ticks
    reserve_min_frac: float = 0.06           # minimum working capital per store, as a share of the starting cash
    reserve_max_frac: float = 0.35           # total working-capital reserve never exceeds this share of the starting cash
    urgent_after_progress: float = 0.4       # with zero stores after this share of the auction, bid as if we must win
    first_store_budget_share: float = 0.55   # share of free budget for the 1st of 2 needed stores
    great_store_bonus_share: float = 0.20    # extra share for a clearly superior store
    bid_aggressiveness: float = 0.85         # fraction of our cap we snipe with (if above high+inc)
    bid_increment: int = 1
    snipe_margin_ms: float = 260.0           # safety margin before the deadline
    snipe_min_lead_ms: float = 60.0
    min_value_ratio_to_bid: float = 0.6      # ignore stores worse than this vs the alternative
    rival_bid_model: bool = True             # cap our bid at what each rival historically bids (share of its cash)
    rival_bid_safety: float = 1.15
    rival_model_min_samples: int = 3
    learn_across_games: bool = True          # reuse learned snipe margin / aggressiveness from earlier games
    # counter-strategies vs. 'sort and snipe' rivals (on by default: +23% vs. the previous config in the
    # 20-team tournament against sorter rivals)
    arbitrage_strength: float = 0.8          # pay more where the crowd under-rates a store, less where it over-rates it
    patience_bonus: float = 0.5              # extra value ratio required in early rounds (fades out by 60% of the auction)
    smart_amount: bool = True                # bid expected best rival bid + 1 instead of a fixed share of our cap
    rival_prior_frac: float = 0.6            # assumed share of cash a rival bids before we have observed it
    denial_weight: float = 0.3               # value of blocking a rival's zone monopoly (customer-equivalents per pop)
    weak_cash_weight: float = 0.85           # weight of a cash-poor rival's store in zone shares (<1 = weaker competitor)
    # valuation v2 (off = previous valuation)
    valuation_v2: bool = True                # best mean in two robustness suites (with share_exponent 0.5 + shelf cap)
    share_exponent: float = 0.5              # zone share = (ours/total)**exp; <1 leans toward the whole zone (we win ratings)
    shelf_cap_value: bool = True             # cap a store's value by what its shelf can sell per tick
    # 'sorter' mode: imitate a naive rival (rank by shelf + population, fixed share of cash, last-moment bid)
    auction_mode: str = "value"              # value | sorter
    sorter_shelf_w: float = 1.0
    sorter_pop_w: float = 1.0
    sorter_top_mult: float = 2.0             # bid on the top need*mult stores by that ranking
    sorter_frac_first: float = 0.5           # share of spendable cash for the 1st of 2 stores
    sorter_frac_second: float = 0.9
    sorter_offset_ms: float = 300.0

    # ---- contracts ----
    supplier_premium_frac: float = 0.04      # premium over the listed price on contested suppliers (min 1 unit)
    max_premium_over_next: int = 0           # never offer more than next supplier's listed + this
    opening_tranches: int = 3
    ladder_min_duration: int = 6
    demand_buffer: float = 0.08              # order this much above forecast demand
    stock_target_ticks: float = 0.6          # desired stock after shopping, in ticks of demand
    min_cash_reserve_frac: float = 0.02      # cash kept free, as a share of the starting cash
    queued_patience_ticks: int = 1           # minimum ticks before cancelling a queued contract
    queued_wait_frac: float = 1.0            # patience = frac * penalty% * duration
    capacity_safety: float = 1.5             # only plan on free_capacity / this
    queue_aware_supply: bool = True          # a contract stuck in a supplier queue is not counted as inflow; reorder elsewhere at once
    contested_ticks: int = 8                 # treat a supplier as crowded this long after one of our contracts got stuck there
    overflow_cancel_ticks: int = 2
    overflow_cancel_frac: float = 0.03       # consider cancelling once the projected overflow exceeds this share of the shelf
    overflow_cancel_min_units: int = 5
    opening_spread_pct: float = 0.10         # opening tranches rotate over suppliers within +10% of the cheapest

    # ---- pricing ----
    mpc_horizon: int = 60
    mpc_full_horizon: bool = True            # simulate to the end of the game (better, slower)
    mpc_horizon_max: int = 400
    mpc_horizon_start: int = 150             # first decisions start shorter; the horizon then adapts
    opening_price_factor: float = 0.9        # size the opening supply for a price this much below the static optimum
    mpc_time_budget_ms: float = 700.0        # per decision round; the horizon shrinks if exceeded
    mpc_grid: int = 16
    mpc_stock_aware: bool = True             # MPC knows next ticks' real stock (avoids stockouts)
    mpc_refine: bool = False                 # coarse grid, then refine around the best price
    mpc_budget_auto: bool = True             # time budget from measured tick interval and RTT
    mpc_budget_frac: float = 0.4             # share of the tick available for the price computation
    mpc_terminal_weight: float = 1.0
    rival_reactivity: float = 0.25           # weight of the "rivals react" scenario
    price_floor_markup: float = 1.12         # never below unit cost * this (unless dumping)
    price_ceiling_frac: float = 0.9          # never above reservation * this (unless freezing)
    price_change_min_gain: float = 0.01
    endgame_frac: float = 0.05               # last share of the game where rating no longer pays off (min 5 ticks)
    defend_freeze: bool = True

    # ---- ops ----
    decision_timeout_ms: int = 350

    @classmethod
    def load(cls, path: str | None) -> "BotConfig":
        cfg = cls()
        if path:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            names = {f.name for f in fields(cls)}
            for k, v in raw.items():
                if k in names:
                    setattr(cfg, k, v)
        return cfg

    def to_dict(self) -> dict:
        return asdict(self)
