# HackITall 2026 — The Spice Rush (team workspace)

Shared instructions for every team member and every Claude Code session working in this folder.
Detailed docs are in Romanian; this file is the entry point.

## What we are building

An autonomous bot (`spicebot/`, Python) for **The Spice Rush**, a retail economy game run on the
organizers' server. It bids for outposts (stores), signs prepaid supplier contracts and sets prices.
**Score = net worth** (cash + inventory at the cheapest supplier price + refund value of live contracts).

Competition facts (Sunday, from the organizers' chat; may still change):
- 3 scored rounds, **3 different maps**, scores are **summed**. Top 7 teams pitch (final = 70% bot rank + 30% pitch).
- **40 outposts, max 2 per team** (~20 teams), auction **SEQUENTIAL**, ~10 s per round.
- Tick ≈ 2 s in PLAYING; game length ~500 ticks (not guaranteed; the bot measures it).
- Other teams' prices and inventory are **not** visible (`publicStoreVisibility=false`).
- Production server URL and our team key are handed out Sunday morning.

## Folder layout

| Path | What |
|---|---|
| `SpiceRush/` | Clone of the official repo `lmarsanu/SpiceRush` (server, reference bot, manual). **Do not edit**; `git pull` for organizer updates. |
| `strategie/01_LOGICA_JOCULUI.md` | Complete game logic: every formula, parameter and edge case, verified against the server code (RO) |
| `strategie/02_PLAN_IMPLEMENTARE.md` | Strategy, rival strategies and counters, tuning results (§16) (RO) |
| `spicebot/` | **Our bot.** `README.md` there has run/test commands and the final config table |
| `spicebot/spicebot/` | Bot package (see Architecture) |
| `spicebot/tools/` | `verify.py` (**verification report**), `match.py` (one local match, `--map-id`), `tournament.py` (variant comparison), `analyze.py` (log metrics), `archetype.py` (simple rival bots), `rivals.py` (**rival bots modelled on real teams**, see below), `gen_map.py` (random maps with deliberately varied shelf rules, price and population scales), `suite.py` (robustness suite across maps AND game settings), `chaos.py` (fault injection: stream takeover, crash/restart) |
| `spicebot/configs/` | JSON overrides for `BotConfig` (tuning variants; `rivalmodel.json` is optional for Sunday) |
| `spicebot/memory/` | Learned auction knowledge per server+team (persists across games/restarts) |
| `spicebot/logs/`, `spicebot/tournament/` | Run logs (JSONL) and tournament results; large, not needed to sync |
| `scrimmage/` | Practice match on our laptop with other teams: `GHID_ECHIPE.md` (for guests), `GHID_ORGANIZATOR.md` (for us), `start_server.ps1`, `scrimmage.py` |

## Setup (per machine)

```powershell
git clone https://github.com/Ra7van/HackITall.git
cd HackITall
git clone https://github.com/lmarsanu/SpiceRush.git
```

The official repo goes inside our checkout as `SpiceRush/`; it is git-ignored, so `git pull` it separately.
Secrets, logs, tournament results and bot memory are git-ignored too (see `.gitignore`); each member generates their own.

- **Python 3.11+** with `requests` (`pip install requests`). Nothing else is needed for the bot.
- **Java 25 + Maven** only to build/run the local game server. Maven can be the one bundled with IntelliJ:
  `C:\Program Files\JetBrains\IntelliJ IDEA <ver>\plugins\maven\lib\maven3\bin\mvn`.

Build the server once:

```powershell
cd SpiceRush\game-server
$env:JAVA_HOME = "C:\Program Files\Java\jdk-25"
& "C:\Program Files\JetBrains\IntelliJ IDEA 2025.2.2\plugins\maven\lib\maven3\bin\mvn" -q -DskipTests package
```

Run it locally on **8081** (8080 may already be taken; the management port must move too):

```powershell
& "C:\Program Files\Java\jdk-25\bin\java" -jar SpiceRush\game-server\target\retail-sim-0.0.1-SNAPSHOT.jar --spring.profiles.active=local --server.port=8081 --management.server.port=8082
```

Local demo keys (local server only): `alpha-key-0000000100000000000000`, `beta-key-00000000200000000000000`, …
(see `SpiceRush/README.md`); spectator `spectator00000000000000000000000`; local organizer secret `changeme-local`.
Extra local test teams (iota…mu) are created by us; their keys are in `spicebot/keys_local.json`
(regenerate after a server restart, because the local server keeps everything in memory).

## Running the bot

```powershell
cd spicebot
python -u -m spicebot --server <URL> --api-key=<KEY> --label <name>
```

- Always write `--api-key=<KEY>` with `=`: a key that starts with `-` is otherwise read as an option and the bot exits at once (this silently disabled Team Tau in all 40 matches of campaign night1).

- The default `BotConfig` (`spicebot/spicebot/config.py`) **is** the tuned competition config; `--config` only for experiments.
- One process per key. The bot handles LOBBY → AUCTION → PLAYING → FINISHED and **consecutive games** by itself; keep it running between rounds.
- Watch a game read-only: `<server>/player/index.html` with a **spectator** key.

### Sunday runbook (short)

1. `git pull` in `SpiceRush/` (organizers push API changes), rebuild if the server code changed, run one local match.
2. Delete `spicebot/memory/` for a clean start; start the bot with the production URL and our key **in LOBBY, before the auction**.
3. Check: log line `identified as …`, SSE connected, `world` record with the right store count.
4. Laptop on power, sleep off, stable network. Do not touch the bot during a round.
5. Between rounds: run the verification report `python tools\verify.py logs` (OK / ATENTIE / PROBLEMA per check, exit code 1 on any PROBLEMA), then adjust **parameters only**; optionally enable `configs/rivalmodel.json` after round 1.

## Hard rules (everyone, every Claude session)

- **Never open the Player Console with our team key while the bot runs.** It takes over the bot's SSE stream (one stream per key). Use a spectator key.
- **Never call `/admin/...` on the competition server** or use keys that are not ours (risk of DSQ).
- **Never hardcode map data** (names, ids, populations, capacities, prices). Everything comes from `/game/state`, `/stores/{id}` and `/suppliers` at runtime; Sunday's maps differ from Default.
- **No scale or settings assumptions either:** thresholds must be relative to values read or measured in the game (listed price, starting cash, game length, auction poll interval, observed ratings), never absolute numbers tuned on one map. Validate strategy changes with `tools/suite.py` (varied maps + varied game settings), not on a single map.
- Respect `Retry-After` on 429. Keep request volume modest.
- **Do not share secrets:** `scrimmage/admin_secret.txt`, `scrimmage/keys.json`, `scrimmage/cards/`, `spicebot/keys_local.json`. Guests get only their own card and `GHID_ECHIPE.md`.
- The practice server must stay bound to the **Wi-Fi address only**; this laptop has a public IP on Ethernet. Use `scrimmage/start_server.ps1`, not `0.0.0.0`.
- **Don't edit `spicebot/` while a tournament or match is running.** Every match spawns fresh bot processes from the current code, so mid-run edits mix versions. Put new behavior behind a `BotConfig` flag that defaults to off until it is tested.

## Architecture (`spicebot/spicebot/`)

| Module | Responsibility |
|---|---|
| `model.py` | **Exact port of the server's tick math** (Java `Math.round`, Hamilton stock allocation, ratings, refunds) + a forward zone simulator. Keep it in sync with `SpiceRush/game-server/.../SimulationEngine.java` if organizers change it. |
| `transport.py` | REST client (RTT tracking, Retry-After) and SSE reader with reconnect |
| `state.py` | World model: map, live data, per-tick history, contracts |
| `estimators.py` | Online estimates of hidden values: `demandPerCustomer`, `k` (→ reservation price R), zone sales-weighted average price, rival prices and service level |
| `auction.py` | Store valuation (zone-completion synergy), budget, synchronized last-moment bid, persistent rival memory |
| `supply.py` | Game-length probe, tick-0 opening across suppliers, contract ladder, queue/overflow handling, endgame |
| `pricing.py` | Freeze when out of stock, MPC to the end of the game (stock-aware, adaptive time budget), endgame dump |
| `bot.py` | Event loop, phase handling, new-game reset, JSONL decision log |

## Game facts that drive the code (verified in server code)

- Tick order: deliveries → queue expiry/activation (by `offeredPrice` desc, whole quantity must fit) → active expiry → shopping → ratings → score → broadcast.
- No event marks AUCTION→PLAYING; the first tick comes 0–2 s after the last auction round closes, so the opening contracts must be sent immediately.
- A contract of D ticks delivers at most D−1 times (one-tick activation lag), so short contracts are expensive. Full cost is prepaid. Overflow above the shelf is discarded.
- `playingTicks` is not exposed. A contract request with a huge duration returns 400 "limit of X ticks" without charging, and P ≈ 10·X.
- Customers split by rating; the price signal on rating is unbounded below. Being >8% above the zone average (with 100% service) loses rating. A price ≥ R freezes rating (no demand, no penalty).
- A store with no price set sells for free. A store with no stock still takes customers and gets the stockout penalty.

## Rival bots modelled on real teams (`spicebot/tools/rivals.py`)

Built from the full server dump of practice game 12 (5 Dec, 12 other teams, none of them ours); the analysis is
`strategie/05_ANALIZA_RIVALI_GAME12.md`. Five styles, each a *competent* version of what a real team did
(demand-sized supply with our model, supplier-capacity check, cancels contracts stuck in the queue):

| Mode | Real team | Auction | Price |
|---|---|---|---|
| `escalator` | Andrei 1-3 | from the open, +40% over the high bid every cooldown, cap up to 85% of starting cash on big outposts | 0.49 R rising with rating |
| `climber` | Diana 1-2, Wildcard 2 | last ~1.5 s, +5% each cooldown | 0.42 R until rating ~5, then up to the static optimum |
| `fixed` | Yolooo 1 | fixed steps of 6% of starting cash (max ~21%), ~5 s before the end | fixed 0.45 R |
| `sniper` | Moto 1-2 | small increment ~3 s before the end, then a 90 ms snipe up to 82% | fixed 0.56 R, 20-tick contracts |
| `valuer` | ioan 1 | one bid ~4.5 s before the end at its own valuation | fixed 0.55 R |

Prices are fractions of R = k x average wholesale (k = 3 assumed) and bids are fractions of starting cash, so
they work on any map. Use them in `match.py` / `tournament.py` as `rival-<mode>` (optionally
`rival-<mode>@params.json` to override any parameter in `MODES`), e.g. the game-12 mix:
`--fillers rival-escalator rival-escalator rival-escalator rival-climber rival-climber rival-climber rival-sniper rival-sniper rival-fixed rival-valuer`.
Climbers need long games (500 ticks) to reach their harvest phase; at 300 ticks they are handicapped.
Local extra teams (iota...mu) must exist on the local server first (`keys_local.json`, see Setup).

## How to change strategy safely

1. Make the change behind a flag in `BotConfig` (default off).
2. Compare with a tournament (12 teams = the final store/team ratio, ≥ 6 matches):
   `python tools\tournament.py --name X --teams 12 --matches 6 --ticks 300 --tick-ms 1000 --variants A=configs/a.json B=configs/b.json --fillers coop aggressive reference aggressive`
3. Expect **±10% noise** between variants from auction luck. Trust consistent multi-round trends and the efficiency metrics (stockouts, waste, cancellations), not one match.
   After any code change, run `python tools\verify.py <log folder>` on a fresh match. It must report 0 PROBLEMA (model forecast accuracy, no decision gaps, no errors, valid prices, resume without a second opening).
4. Flip the default only after it wins, and update `spicebot/README.md` (config table) and `strategie/02_PLAN_IMPLEMENTARE.md` §16.

## Current status (5 Dec 2026, updated after the 40-outpost tests)
- 6 Dec (branch `outpost-value-ab`): new outpost value `value_ppo` (population per outpost) and two auction strategies, A `keep_big_slot` (keep a slot for a 2-zone outpost, up to 85% of free cash) and B `pair_planner` (bid only on the best affordable pair). All off by default; `configs/strat_a.json` / `strat_b.json`; compare with `tools/campaign.py --variants A=configs/strat_a.json B=configs/strat_b.json`.
- 6 Dec: of the adaptive auction/timing/pricing features (commit aed2078), the new clock sync, learned send lead, bargain bids, price hold and cash-limited opening stay ON; `rating_floor`, `adaptive_budget` and `two_shot` are OFF by default, because they lost in two local matches (rating_floor dropped the price from ~43 to 29-34; adaptive budget spent 84-88k at the auction). Details in `spicebot/README.md`.

- Bot complete and validated locally: model predicts real sales exactly in 184/226 cases; estimates `dpc`/`k` correctly; plays consecutive games; zero errors in the final 2-second-tick check (our 4 bots averaged 633k vs 459k for the old config).
- Final config: 55% budget on the first store, full-horizon stock-aware MPC, auto compute budget (~780 ms at 2 s ticks), rival reactivity 0.25, cross-game learning on, **auction counter-strategies on** (value arbitrage vs. the crowd, early-round patience, bid = expected best rival bid + 1, monopoly blocking, cash-poor rivals weighted lower): +23% vs. the previous config against 10 "sort and snipe" rivals (`auction_mode: "sorter"`, `configs/s*.json`) on a 40-outpost map. `mpc_refine` is off.
- Robustness suite `robust3` (6 scenarios: very different maps AND game settings, 20 teams, 4 copies per variant): queue-aware supply + valuation v2 are on by default: +6% vs the previous config, real stockouts 17% → 7%; sorters average 0.76 of us but beat us in 2 of 6 scenarios.
- Also fixed by the suite: a cash reserve that scaled with goods prices (no bids at all on a 3x-price map), an anti-zero-stores insurance, and a supply cash trap.
- Open (biggest lever, from 156 logged games): which stores we win explains most of the variance; our own value estimate correlates only 0.16 with the realized result. Next: a valuation learned from logged outcomes with scale-free features (validated leave-one-map-out), a second-store guarantee (~8% of games ended with one store), and a league against all our previous versions.
- Tested on two generated **40-outpost maps with 20 teams** at 2 s ticks: our 10 bots took places 1–10. A stream takeover (second SSE stream with our key) was recovered within the same tick, and a bot killed mid-game and restarted resumed without re-buying the opening or resetting prices.
- Fixed from those tests: shelf-bound stores were discarding paid stock, so overflow cancellation is now an economic decision (waste avoided vs 20% penalty), with waste down ~60%. Late auction bids went from 9% to 1% after raising the snipe margin to 260 ms; learning can only widen it.
- 5 Dec evening: after the practice games, all new features are **on by default** (team decision, before the tournament validation finished): drift-aware deadline clock (`clock_sync_v2`, fixes snipes leaving ~1 s early), adaptive auction budget with a top-store cap, bargain bids, learned snipe lead (RFC 6298) with a warm bid connection, two-shot bids, rating floor (best rival in our zones + 0.15), a price-hold rule based on per-tick profit, and a shorter cash-limited opening. `configs/old.json` restores the previous behaviour for A/B runs (`configs/cur.json` = `{}` now means the new defaults). `tools/ping.py` measures RTT to the server.
- 5 Dec night: rival bots from game 12 added (`tools/rivals.py`). First results (300-tick matches, 12 teams = 2 ours + the game-12 mix): our two bots took 1st and 2nd in the first two matches (~743k vs ~436k for the best rival style); full results in `strategie/05_ANALIZA_RIVALI_GAME12.md` §6.
- Not yet tested: real network latency for the last-moment bid (measure on Sunday morning).
- Docs language: Romanian for team documents; code and code comments in English.
