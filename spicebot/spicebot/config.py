"""All tunable knobs in one place. Override from a JSON file with --config."""
from __future__ import annotations

import json
from dataclasses import dataclass, asdict, field, fields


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
    # reserve v2 / big-store budget (6 Dec 2026, from game 15: the 35% reserve fixed Ra7van 2's cap at 27.8k for
    # 7 rounds while 2-zone stores went for 44-83k; every winner owned one)
    reserve_v2: bool = False
    reserve_boot_ticks_v2: int = 6           # one shortest useful contract at a realistic demand
    reserve_max_frac_v2: float = 0.20
    big_store_budget: bool = False
    big_q: float = 0.8                       # top store = crowd percentile (shelf + population) at least this, or 2+ zones
    big_share: float = 0.85                  # a top store may take this share of the free cash
    big_price_prior: float = 0.55            # expected top-store price / starting cash before observing any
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
    multizone_priority: float = 0.0          # >0: until we own a store serving 2+ zones, such stores are worth (1+x) times more
    # amount v2 (6 Dec 2026, from game 15): the old amount was 'expected best rival bid + 1' with a rival bid
    # that did not depend on the store (~70% of cash on every store), so we always bid the whole cap (55.8k for
    # a store whose best rival bid was 4k). v2 bids the visible high at snipe time plus a markup learned from
    # how much bids we cannot see (last poll + lead) raised it. On 154 recorded rounds: same 90% coverage as
    # the old amount, overpay 13% instead of 44% of the starting cash
    amount_v2: bool = False
    amount_q: float = 0.9                    # quantile of observed late raises used as the markup
    amount_m_prior: float = 0.25             # markup before amount_min_obs rounds were observed (data: q90 0.36)
    amount_m_min: float = 0.1
    amount_m_max: float = 1.0
    amount_min_obs: int = 8
    amount_must_mult: float = 2.0            # wider markup on must-win and top stores
    amount_must_floor: float = 0.3           # ... and at least this share of the cap when nobody has bid
    # valuation v2 (off = previous valuation)
    valuation_v2: bool = True                # best mean in two robustness suites (with share_exponent 0.5 + shelf cap)
    share_exponent: float = 0.5              # zone share = (ours/total)**exp; <1 leans toward the whole zone (we win ratings)
    shelf_cap_value: bool = True             # cap a store's value by what its shelf can sell per tick
    # outpost value = population per outpost of its zones (corr. 0.9 with real revenue in games 12/15)
    value_ppo: bool = False
    big_ppo_top: float = 0.2                 # maps without 2-zone outposts: the top share by ppo counts as big
    # strategy A: while we hold no 2-zone outpost and an affordable one is still ahead, buy at most one ordinary one
    keep_big_slot: bool = False
    # strategy B: bid only on outposts of the most valuable pair we can afford, by expected price
    pair_planner: bool = False
    pp_price_margin: float = 0.15            # cap = expected price x (1 + margin), at most big_share of free cash
    pp_prior_small: float = 0.10             # ordinary outpost price / starting cash, no history (x 0.5..1.5 by value)
    pp_k: int = 5                            # nearest observed outposts (by value percentile) for the price
    pp_window: float = 0.15                  # ... within this distance in value percentile
    # 'sorter' mode: imitate a naive rival (rank by shelf + population, fixed share of cash, last-moment bid)
    auction_mode: str = "value"              # value | sorter
    sorter_shelf_w: float = 1.0
    sorter_pop_w: float = 1.0
    sorter_top_mult: float = 2.0             # bid on the top need*mult stores by that ranking
    sorter_frac_first: float = 0.5           # share of spendable cash for the 1st of 2 stores
    sorter_frac_second: float = 0.9
    sorter_offset_ms: float = 300.0

    # ---- 6 Dec 2026: changes from the 5 Dec practice games (all off by default until tested) ----
    # deadline clock: monotonic local clock + drift-aware server-offset tracking (a laptop clock drifted
    # ~4% and stepped every ~30 s, so the old minimum-offset estimate sent every bid ~1 s early)
    clock_sync_v2: bool = True
    # 6 Dec 2026, from game 15: the server clock runs ~5% fast with a ~1.5 s step back every ~30 s. The v2 fit
    # reset on every round and never learned that drift, so 2 of 3 snipes woke after the close. v3: only an
    # upward jump restarts the fit, the drift is learned (and kept per server), a missed snipe is logged
    clock_drift_v3: bool = False
    # adaptive budget: the cap grows with auction progress, store quality and desperation
    adaptive_budget: bool = False            # off: spent 84-88k at the auction vs 35-72k without, lower score (6 Dec test)
    ab_share_start_first: float = 0.35       # share of free cash at progress 0 when we still need 2 stores
    ab_share_start_last: float = 0.6         # same when we need 1 store
    ab_quality_min: float = 0.7              # multiplier for the worst store (value percentile 0)
    ab_quality_max: float = 1.3              # multiplier for the best store (value percentile 1)
    ab_desp_deficit: float = 0.6             # desperation per missing store, scaled by progress
    ab_desp_loss: float = 0.15               # desperation per lost round in which we bid
    ab_top_quality: float = 0.9              # value percentile from which a store counts as top
    ab_top_share: float = 0.7                # a top store may take up to this share of the starting cash
    ab_urgent_after: float = 0.75            # with adaptive_budget, the zero-store 'must' starts this late
    # bargains: bid on a store our patience rule skips if it goes cheap (price-aware patience)
    bargain_bids: bool = True
    bargain_frac: float = 0.35               # bargain cap = this x the normal cap x value ratio
    bargain_min_ratio: float = 0.4           # never for stores worth less than this vs the alternative
    # sniping
    adaptive_margin: bool = True             # TCP-style learned send lead instead of rtt_p95 + fixed margin
    am_alpha: float = 0.125
    am_beta: float = 0.25
    am_k_min: float = 1.0
    am_k_max: float = 4.0
    am_reserve_ms: float = 40.0
    am_reserve_max_ms: float = 600.0
    am_reserve_decay_ms: float = 10.0
    am_lead_max_polls: float = 4.0           # the lead never exceeds this many poll intervals
    am_warm_pings: int = 3
    two_shot: bool = False                   # a first bid one cooldown earlier, then the last-moment snipe
    two_shot_desp: float = 0.6               # ... when desperation is at least this, or must, or a top store
    # opening: when cash is short, use contracts this short (0 = previous floor of max(6, X/3))
    opening_cash_floor_duration: int = 6
    # pricing
    price_hold_ticks: float = 0.5            # >0: keep the old price only if the new one gains less than
                                             # this many ticks of profit (0 = old 1%-of-horizon rule)
    rating_floor: bool = False               # keep our rating just above the best rival in our zones; off: price
                                             # 29-34 instead of ~43, margin per unit 5-10 instead of ~20 (6 Dec test)
    rf_delta: float = 0.15                   # target = best rival rating + this (capped at the max rating)
    rf_undercut: float = 0.08                # price this far below the zone average while under target
    rf_max_undercut: float = 0.15            # never further below the zone average than this
    rf_stop_frac: float = 0.1                # stop chasing in the last share of the game
    # contested-zone rating (6 Dec 2026, from game 15): early, a small undercut in crowded zones; never above
    # the zone average while a rival there is rated higher. Monopoly zones are untouched (rating does not matter)
    rating_contest: bool = False
    contest_frac: float = 0.4                # the early undercut applies in this first share of the game
    contest_min_rivals: int = 2              # ... in zones with at least this many rival stores
    contest_undercut: float = 0.03
    contest_behind: float = 0.05             # 'behind' = our rating below the best rival's minus this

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

    # practice only: names of other teams run by us (e.g. two of our bots in one game). Our bots then split the
    # rounds instead of bidding the same amount at the same moment, and avoid zones a friend already serves
    # (game 15: both bought in the same 650-pop zone and tied on Goldsand). Leave empty in the competition.
    friendly_teams: list = field(default_factory=list)

    # ---- ops ----
    decision_timeout_ms: int = 350
    # renew the event stream between games (FINISHED) or in a long lobby, so the server's fixed stream lifetime
    # (30 min by default) never ends it during an auction, where a reconnect gap can swallow a round's opening
    sse_refresh: bool = False
    sse_refresh_lobby_age_s: float = 1200.0     # in LOBBY, renew only a stream at least this old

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
