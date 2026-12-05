# Buget adaptiv și timing robust la licitație — plan de implementare

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Botul să nu rămână fără outposturi: plafon care crește spre finalul licitației, ponderat cu calitatea outpostului și cu „disperarea”, plus trimiterea bid-ului la termen robustă la latență (conexiune caldă, marjă învățată în stil TCP, două oferte când e nevoie).

**Architecture:** Matematica nouă stă în două module pure, ușor de testat: `bidding.py` (cotă, calitate, disperare, sumă) și `timing.py` (estimatorul de latență la termen). `auction.py` le folosește în `decide()` și `_snipe()`, `transport.py` primește o sesiune HTTP dedicată pentru bid-uri și un hook de latență artificială pentru teste. Tot comportamentul nou e în spatele unor flag-uri din `BotConfig`, oprite implicit, cu excepția reparațiilor de transport (obligatorii).

**Tech Stack:** Python 3.11+, `requests`, teste cu `unittest` din biblioteca standard (pytest nu e instalat și nu adăugăm dependențe).

**Spec:** `docs/superpowers/specs/2026-12-05-buget-licitatie-adaptiv-design.md`

**Punct de pornire:** se execută **după** ce colegul face push și facem merge (`git pull --ff-only` sau merge pe `main`). Înainte de Task 1: recitește `auction.py`, `transport.py`, `config.py`, `bot.py`; dacă numerele de linii sau semnăturile de mai jos s-au schimbat, adaptează-le, păstrând deciziile.

## Global Constraints

- Python 3.11+; singura dependență a botului rămâne `requests`. Testele: `unittest` (stdlib).
- Fără date de hartă în cod și **fără presupuneri de scară**: praguri relative (procent din cash liber, procent din runde, percentile, multipli ai intervalului de poll), conform `CLAUDE.md`.
- Comportament nou = flag în `BotConfig`, implicit oprit, până câștigă în turneu (`adaptive_budget`, `adaptive_margin`, `two_shot`, `probe_bids`). Excepție: conexiunea caldă, reîncercarea la eroare de rețea și liniștea din fereastra de snipe sunt obligatorii.
- Cod și comentarii în engleză; documente de echipă în română.
- Nu edita `spicebot/` cât rulează un turneu sau un meci.
- Toate testele rulează din `spicebot/`: `python -m unittest discover -s tests -t . -v`.

## Review Focus

1. **Bid-sondă într-o rundă fără nicio ofertă:** nu trebuie să plaseze o ofertă reală. Sonda se trimite doar dacă `currentHighBid > 0`, cu suma = `currentHighBid` (egală ⇒ `BID_TOO_LOW`). Test în Task 5.
2. **Plafonul nu depășește niciodată cash-ul liber sau balanța**, oricât de mari sunt calitatea × (1 + disperare). Test în Task 1 și Task 2.
3. **Contorul de runde pierdute:** crește doar în rundele în care am trimis cel puțin un bid (inclusiv respins cu `ROUND_EXPIRED`), nu în cele sărite; se resetează la câștig. Test în Task 2.
4. **Marja adaptivă fără nicio măsurătoare:** se comportă exact ca azi (`rtt_quantile(0.95) + snipe_margin_ms`). Test în Task 4.
5. **Reîncercarea la eroare de rețea** nu trimite niciodată după termen și respectă cooldown-ul. Test în Task 5.

---

### Task 1: Matematica bugetului adaptiv (`bidding.py`)

**Files:**
- Create: `spicebot/spicebot/bidding.py`
- Modify: `spicebot/spicebot/config.py` (câmpuri noi, secțiunea auction)
- Create: `spicebot/tests/__init__.py` (gol), `spicebot/tests/test_bidding.py`

**Interfaces:**
- Produces (toate pure, fără I/O):
  - `progress_share(progress: float, need: int, cfg) -> float` — `start + (1 − start) × progress`, `start = cfg.ab_share_start_first` dacă `need >= 2`, altfel `cfg.ab_share_start_last`; rezultat în [0, 1].
  - `quality_mult(q: float, cfg) -> float` — `ab_quality_min + (ab_quality_max − ab_quality_min) × q`.
  - `desperation(held: int, total_need: int, progress: float, lost_bids: int, cfg) -> float` — `min(1, ab_desp_deficit × max(0, total_need × progress − held) + ab_desp_loss × lost_bids)`, minim 0.
  - `adaptive_share(progress, need, q, d, cfg) -> float` — `min(1, progress_share × quality_mult × (1 + d))`.
  - `skip_threshold(base: float, d: float) -> float` — `base × (1 − d)`.
  - `bid_amount(pred: int, cap: int, d: float, inc: int, min_bid: int) -> int` — `pred + inc + d × (cap − pred − inc)`, apoi `max(min_bid, min(cap, ·))`, întreg.
- Config nou (`BotConfig`): `adaptive_budget: bool = False`, `ab_share_start_first: float = 0.35`, `ab_share_start_last: float = 0.6`, `ab_quality_min: float = 0.7`, `ab_quality_max: float = 1.3`, `ab_desp_deficit: float = 0.6`, `ab_desp_loss: float = 0.15`.

- [ ] **Step 1: Scrie testele care pică** în `tests/test_bidding.py` (`unittest.TestCase`, `cfg = BotConfig()`):
  - `test_progress_share_bounds`: `progress_share(0, 2, cfg) == 0.35`, `progress_share(1, 2, cfg) == 1.0`, `progress_share(0, 1, cfg) == 0.6`, `progress_share(0.5, 2, cfg) == 0.675`.
  - `test_quality_mult`: `quality_mult(0, cfg) == 0.7`, `quality_mult(1, cfg) == 1.3`, `quality_mult(0.5, cfg) == 1.0` (cu `assertAlmostEqual`).
  - `test_desperation`: `desperation(0, 2, 0.0, 0, cfg) == 0`; `desperation(0, 2, 0.5, 0, cfg) == 0.6`; `desperation(1, 2, 0.5, 0, cfg) == 0`; `desperation(0, 2, 0.1, 2, cfg)` ≈ `0.6×0.2 + 0.3 = 0.42`; `desperation(0, 2, 1.0, 10, cfg) == 1.0`.
  - `test_share_capped_at_one`: `adaptive_share(1.0, 2, 1.0, 1.0, cfg) == 1.0`.
  - `test_skip_threshold`: `skip_threshold(1.1, 0) == 1.1`, `skip_threshold(1.1, 1) == 0`.
  - `test_bid_amount`: `bid_amount(1000, 5000, 0, 1, 1) == 1001`; `bid_amount(1000, 5000, 1, 1, 1) == 5000`; `bid_amount(9000, 5000, 0, 1, 1) == 5000`; `bid_amount(0, 5000, 0, 1, 10) == 10`.

- [ ] **Step 2: Rulează și verifică că pică**
  Run: `cd spicebot && python -m unittest tests.test_bidding -v`
  Expected: FAIL / ERROR cu `ModuleNotFoundError: spicebot.bidding`.

- [ ] **Step 3: Adaugă câmpurile în `BotConfig` și implementează funcțiile** din Interfaces în `spicebot/spicebot/bidding.py`.

- [ ] **Step 4: Rulează testele**
  Run: `cd spicebot && python -m unittest tests.test_bidding -v`
  Expected: toate PASS.

- [ ] **Step 5: Commit**
  ```bash
  git add spicebot/spicebot/bidding.py spicebot/spicebot/config.py spicebot/tests
  git commit -m "Add adaptive auction budget math behind a flag (off)"
  ```

---

### Task 2: Bugetul adaptiv în `decide()` + contorul de runde pierdute

**Files:**
- Modify: `spicebot/spicebot/auction.py` (`__init__`, `decide`, `on_auction_event`, `_snipe`/`_attempt`, `RoundPlan`)
- Create: `spicebot/configs/adapt.json` = `{"adaptive_budget": true}`
- Create: `spicebot/tests/test_auction_adaptive.py`

**Interfaces:**
- Consumes: funcțiile din Task 1.
- Produces:
  - `AuctionEngine.lost_bids: int` (pornește 0) și `AuctionEngine.desperation(progress: float) -> float` (apelează `bidding.desperation(held, cap_stores(), progress, lost_bids, cfg)`).
  - `RoundPlan.bid_sent: bool = False` — setat `True` în `_attempt` după orice request de bid trimis.
  - La `CLOSED`: dacă `plans[rid].bid_sent` și câștigătorul ≠ noi ⇒ `lost_bids += 1`; dacă câștigătorul = noi ⇒ `lost_bids = 0`.

Comportament în `decide()` când `cfg.adaptive_budget` (altfel neschimbat):
- `progress` = cel calculat deja pentru răbdare; `q = self._percentile(my_v, list(mv.values()))`; `d = self.desperation(progress)`.
- `threshold = bidding.skip_threshold(threshold_actual, d)`.
- `cash_cap = int(free × bidding.adaptive_share(progress, need, q, d, cfg))`, înlocuind atât ramura `first_store_budget_share` cât și reducerea `max(0.3, min(1, ratio))`. Rundele `must` rămân la `free` întreg.
- Arbitrajul, limita `rival_max + inc`, `cap = min(cap, balance)` rămân după, ca azi.
- Cu `smart_amount`: `amount = bidding.bid_amount(pred, cap, d, cfg.bid_increment, min_bid)`.
- `auction_plan` log primește `progress`, `q`, `d`, `share`, `lost_bids`.

Testele construiesc un `AuctionEngine` cu `World()` populat manual (4 zone, 8 `StoreInfo` cu `shelf`, `ZoneInfo` cu `pop`, `auction_settings = {"startingBalance": 100000, "maxStoresPerTeam": 2, "minBid": 1, "roundDurationSeconds": 10}`, `team_name = "us"`, `balance = 100000`), un stub `est` cu `reservation = 60.0`, `dpc = 1.5`, un `rest` stub (nefolosit în `decide`) și `logger = lambda *a, **k: None`; `balances` setat direct.

- [ ] **Step 1: Scrie testele care pică**
  - `test_flag_off_unchanged`: cu `adaptive_budget=False`, `decide()` dă același `cap` și `amount` ca înainte de modificare (salvează valorile de referință rulând testul o dată pe codul vechi și pune-le ca constante).
  - `test_cap_grows_with_progress`: același outpost, `closed_rounds` cu 0 vs. 6 din 8 runde ⇒ `cap` mai mare la progres mare.
  - `test_cap_never_exceeds_free_or_balance`: `lost_bids = 50`, outpost cel mai bun ⇒ `plan.cap <= balance − reserve_needed(need)` și `<= balance`.
  - `test_desperation_lowers_skip`: un outpost slab sărit la `d = 0` (`decide()` → `None`) e licitat când `lost_bids` dă `d = 1`.
  - `test_lost_bids_counter`: rundă cu `plan.bid_sent=True` închisă cu alt câștigător ⇒ `lost_bids == 1`; rundă fără bid ⇒ neschimbat; rundă câștigată ⇒ `0`.

- [ ] **Step 2: Rulează și verifică că pică**
  Run: `cd spicebot && python -m unittest tests.test_auction_adaptive -v`
  Expected: FAIL pe testele noi (atributele `lost_bids` / `bid_sent` nu există).

- [ ] **Step 3: Implementează** comportamentul de mai sus în `auction.py` și creează `configs/adapt.json`.

- [ ] **Step 4: Rulează toate testele**
  Run: `cd spicebot && python -m unittest discover -s tests -t . -v`
  Expected: toate PASS.

- [ ] **Step 5: Commit**
  ```bash
  git add spicebot/spicebot/auction.py spicebot/configs/adapt.json spicebot/tests/test_auction_adaptive.py
  git commit -m "Wire adaptive budget and lost-bid desperation into the auction (flag off)"
  ```

---

### Task 3: Transport: sesiune caldă pentru bid + latență artificială pentru teste

**Files:**
- Modify: `spicebot/spicebot/transport.py`
- Create: `spicebot/tests/test_transport.py`

**Interfaces:**
- Produces:
  - `RestClient.bid(...)` folosește o **singură** `requests.Session` dedicată (`self._bid_session`, creată leneș, protejată de `self._bid_lock`), nu sesiunea per fir. Semnătura `bid(round_id, amount, timeout=2.0) -> ApiResult` rămâne.
  - `RestClient.warm_bid_connection() -> float | None` — `GET /teams/me` pe sesiunea de bid; întoarce RTT-ul în ms sau `None` la eroare.
  - `RestClient.ping_bid(n: int) -> list[float]` — `n` × `warm_bid_connection()`, doar RTT-urile reușite.
  - `RestClient.deadline_rtt` — instanță de `timing.DeadlineRtt` (Task 4), creată în `__init__`, deci persistă între jocuri (RestClient nu se recreează la joc nou).
  - Latență artificială: variabila de mediu `SPICEBOT_FAKE_LATENCY="base_ms,jitter_ms,bid_extra_ms,timeout_prob"`. Dacă e setată, fiecare request doarme `base + U(0, jitter)` ms înainte de trimitere; bid-urile mai doarme `bid_extra × U(0.5, 1.5)`; cu probabilitatea `timeout_prob` un bid întoarce `ApiResult(status=0, error_code="NETWORK")` după `timeout` (simulează pierderea). Parsată o dată în `__init__`. Fără variabilă ⇒ zero efect.

Testele pornesc un `http.server.ThreadingHTTPServer` local într-un fir (răspunde 200 JSON la `/teams/me` și `/auction/bid`, numărând conexiunile TCP noi prin `server.connections` incrementat în `setup()` al handler-ului cu `protocol_version = "HTTP/1.1"`).

- [ ] **Step 1: Scrie testele care pică**
  - `test_bids_reuse_one_connection`: 3 bid-uri din 3 fire diferite (`threading.Thread`, câte unul pe rând) ⇒ serverul vede **o singură** conexiune nouă.
  - `test_warm_returns_rtt`: `warm_bid_connection()` întoarce un `float > 0`.
  - `test_fake_latency_off_by_default`: fără variabila de mediu, un request durează < 50 ms.
  - `test_fake_latency_delays_bids`: cu `SPICEBOT_FAKE_LATENCY="0,0,100,0"` (setată prin `unittest.mock.patch.dict(os.environ, ...)` înainte de `RestClient(...)`), un bid durează ≥ 50 ms.

- [ ] **Step 2: Rulează și verifică că pică**
  Run: `cd spicebot && python -m unittest tests.test_transport -v`
  Expected: FAIL (`test_bids_reuse_one_connection` vede 3 conexiuni; `warm_bid_connection` nu există).

- [ ] **Step 3: Implementează** în `transport.py`. `deadline_rtt` poate fi introdus în Task 4; aici lasă `self.deadline_rtt = None` dacă Task 4 nu e încă făcut.

- [ ] **Step 4: Rulează toate testele**
  Run: `cd spicebot && python -m unittest discover -s tests -t . -v`
  Expected: toate PASS.

- [ ] **Step 5: Commit**
  ```bash
  git add spicebot/spicebot/transport.py spicebot/tests/test_transport.py
  git commit -m "Reuse one warm connection for bids; optional fake latency for tests"
  ```

---

### Task 4: Estimatorul de latență la termen (`timing.py`)

**Files:**
- Create: `spicebot/spicebot/timing.py`
- Modify: `spicebot/spicebot/config.py`, `spicebot/spicebot/transport.py` (`self.deadline_rtt = DeadlineRtt(...)`)
- Create: `spicebot/tests/test_timing.py`

**Interfaces:**
- Produces:
  - `class DeadlineRtt(alpha: float, beta: float, reserve_ms: float, reserve_max_ms: float, reserve_decay_ms: float)` cu:
    - `seed(rtt_ms: float) -> None` — folosit doar cât `samples == 0`: setează `srtt = rtt`, `rttvar = rtt / 2` (ca RFC 6298 la prima măsurătoare).
    - `on_bid(duration_ms: float, expired: bool) -> None` — actualizare RFC 6298 (`rttvar ← (1−β)·rttvar + β·|srtt − d|`, apoi `srtt ← (1−α)·srtt + α·d`; prima măsurătoare reală ca la `seed`), `samples += 1`; dacă `expired`: `reserve = min(reserve_max, reserve × 2)`; altfel `reserve = max(reserve_min, reserve − reserve_decay)` (`reserve_min` = valoarea inițială).
    - `lead_ms(k: float) -> float | None` — `srtt + k × rttvar + reserve`, sau `None` dacă nu există nici seed, nici măsurători.
    - atribute citibile: `srtt`, `rttvar`, `reserve`, `samples`.
  - `k_for(d: float, cfg) -> float` — `am_k_min + (am_k_max − am_k_min) × d`.
  - `clamp_lead(lead_ms: float, poll_ms: float, cfg) -> float` — în `[cfg.snipe_min_lead_ms, cfg.am_lead_max_polls × poll_ms]`.
- Config nou: `adaptive_margin: bool = False`, `am_alpha: float = 0.125`, `am_beta: float = 0.25`, `am_k_min: float = 1.0`, `am_k_max: float = 4.0`, `am_reserve_ms: float = 40.0`, `am_reserve_max_ms: float = 600.0`, `am_reserve_decay_ms: float = 10.0`, `am_lead_max_polls: float = 4.0`, `am_warm_pings: int = 3`.

- [ ] **Step 1: Scrie testele care pică**
  - `test_no_data_returns_none`: `DeadlineRtt(...).lead_ms(1) is None`.
  - `test_seed_then_lead`: `seed(100)` ⇒ `lead_ms(1) == 100 + 50 + 40`.
  - `test_rfc6298_update`: după `seed(100)` și `on_bid(200, False)`: `rttvar == 0.75×50 + 0.25×100 = 62.5`, `srtt == 0.875×100 + 0.125×200 = 112.5`.
  - `test_seed_ignored_after_samples`: `on_bid(100, False)` apoi `seed(999)` ⇒ `srtt == 100`.
  - `test_expired_doubles_reserve_and_caps`: reserve 40 → `on_bid(x, True)` ⇒ 80; de 10 ori ⇒ 600.
  - `test_reserve_decays_to_floor`: după un `expired` (80), 10 × `on_bid(x, False)` ⇒ 40, nu mai jos.
  - `test_k_for`: `k_for(0) == 1`, `k_for(1) == 4`.
  - `test_clamp_lead`: cu poll 250 ⇒ `clamp_lead(5, 250, cfg) == cfg.snipe_min_lead_ms`, `clamp_lead(5000, 250, cfg) == 1000`.

- [ ] **Step 2: Rulează și verifică că pică**
  Run: `cd spicebot && python -m unittest tests.test_timing -v`
  Expected: ERROR `ModuleNotFoundError: spicebot.timing`.

- [ ] **Step 3: Implementează** `timing.py`, câmpurile de config și instanța din `RestClient.__init__` (parametrii din `BotConfig()` implicit — RestClient nu primește config; acceptă un argument opțional `deadline_rtt` pe care `Bot.__init__` îl construiește din `cfg`).

- [ ] **Step 4: Rulează toate testele**
  Run: `cd spicebot && python -m unittest discover -s tests -t . -v`
  Expected: toate PASS.

- [ ] **Step 5: Commit**
  ```bash
  git add spicebot/spicebot/timing.py spicebot/spicebot/config.py spicebot/spicebot/transport.py spicebot/spicebot/bot.py spicebot/tests/test_timing.py
  git commit -m "Add TCP-style deadline latency estimator (flag off)"
  ```

---

### Task 5: Snipe-ul: marjă adaptivă, reîncercare, liniște, două oferte, sondă

**Files:**
- Modify: `spicebot/spicebot/auction.py` (`on_auction_event`, `_snipe`, `_attempt`, metodă nouă `in_quiet_window`), `spicebot/spicebot/bot.py` (`_poll_state`), `spicebot/spicebot/config.py`
- Create: `spicebot/configs/timing.json` = `{"adaptive_margin": true, "two_shot": true}`
- Create: `spicebot/tests/test_snipe.py`

**Interfaces:**
- Consumes: `RestClient.warm_bid_connection`, `ping_bid`, `deadline_rtt` (Task 3, 4); `k_for`, `clamp_lead` (Task 4); `AuctionEngine.desperation` (Task 2).
- Produces:
  - `AuctionEngine.in_quiet_window(now_ms: float | None = None) -> bool` — `True` dacă există o rundă OPEN și timpul serverului e în ultima `max(1000, 4 × poll_ms)` ms înainte de termen.
  - `AuctionEngine._send_lead_ms(d: float) -> float` — cu `adaptive_margin` și `deadline_rtt.lead_ms(k_for(d))` disponibil: `clamp_lead(...)`; altfel exact formula de azi `rtt_quantile(0.95, 60) + margin`.
- Config nou: `two_shot: bool = False`, `two_shot_desp: float = 0.6`, `probe_bids: bool = False`.

Comportament:
- **La OPEN** (după `decide`): în firul de snipe, înainte de somn, `ping_bid(cfg.am_warm_pings)`; fiecare RTT ⇒ `deadline_rtt.seed(...)` (ignorat dacă există deja măsurători reale). Întotdeauna (obligatoriu): conexiunea e încălzită.
- **Momentul trimiterii:** `send_local = ends_at + offset − _send_lead_ms(d)`.
- **După fiecare bid** din `_attempt`: `deadline_rtt.on_bid(r.rtt_ms, expired=(r.error_code == "ROUND_EXPIRED"))`, doar pentru bid-urile trimise în fereastra de snipe (nu pentru prima ofertă din two-shot).
- **Reîncercare (obligatorie):** la `error_code == "NETWORK"`, dacă `timp rămas > _send_lead_ms(d) + cfg.snipe_min_lead_ms`, `continue` (bucla existentă de 3 încercări, cooldown-ul e respectat de `_attempt`); altfel ieși.
- **Liniște (obligatorie):** `bot._poll_state` iese imediat dacă `self.auction.in_quiet_window()`; ramura `INSUFFICIENT_FUNDS` din `_snipe` nu mai apelează `refresh_balances()` în fereastra de liniște (folosește balanța cunoscută).
- **Two-shot** (`two_shot` și (`d >= two_shot_desp` sau `must`)): o primă ofertă la `ends_at + offset − (cooldown_ms + 2 × lead + reserve)` cu suma `min(cap, pred + inc)`; apoi snipe-ul normal, care deja nu trimite dacă suntem lideri și oferă plafonul dacă nu.
- **Sondă** (`probe_bids`): în rundele fără plan, dacă `currentHighBid > 0` și avem `< cap_stores()` outposturi, la momentul normal de snipe trimite `bid(round, currentHighBid)` (egal ⇒ respins) și dă `on_bid(rtt, expired=...)` cu rezultatul. Niciodată când `currentHighBid == 0`.
- Loguri noi: `bid` primește `lead_ms`, `srtt`, `rttvar`, `reserve`; `probe_bid` separat.

Testele folosesc un `FakeRest` cu `bid()` / `warm_bid_connection()` / `ping_bid()` programabile (listă de rezultate) și un ceas controlabil (patch pe `time.time` și `time.sleep` în `spicebot.auction` prin `unittest.mock.patch`).

- [ ] **Step 1: Scrie testele care pică**
  - `test_lead_falls_back_without_samples`: `adaptive_margin=True`, `deadline_rtt` gol ⇒ `_send_lead_ms(0) == rtt_quantile(0.95, 60) + cfg.snipe_margin_ms`.
  - `test_lead_uses_estimator`: după `seed(100)` ⇒ `_send_lead_ms(0) == clamp_lead(100 + 1×50 + 40, poll, cfg)`; cu `d=1` mai mare decât cu `d=0`.
  - `test_network_error_retried_when_time_left`: primul `bid()` întoarce `NETWORK`, al doilea OK ⇒ 2 bid-uri trimise.
  - `test_network_error_not_retried_after_deadline`: ceasul e deja la termen după primul `NETWORK` ⇒ un singur bid.
  - `test_quiet_window`: rundă OPEN cu termen peste 500 ms ⇒ `in_quiet_window() is True`; peste 5 s ⇒ `False`.
  - `test_two_shot_only_when_desperate`: `two_shot=True`, `d=0` ⇒ un singur moment de trimitere; `d=0.8` ⇒ prima ofertă = `pred + inc` înainte de fereastra de snipe.
  - `test_probe_never_bids_on_empty_round`: `probe_bids=True`, `currentHighBid == 0` ⇒ niciun `bid()`; `currentHighBid == 500` ⇒ `bid(round, 500)`.

- [ ] **Step 2: Rulează și verifică că pică**
  Run: `cd spicebot && python -m unittest tests.test_snipe -v`
  Expected: FAIL pe testele noi.

- [ ] **Step 3: Implementează** comportamentul de mai sus și creează `configs/timing.json`.

- [ ] **Step 4: Rulează toate testele**
  Run: `cd spicebot && python -m unittest discover -s tests -t . -v`
  Expected: toate PASS.

- [ ] **Step 5: Meci local scurt de fum** (server local pornit pe 8081, vezi `spicebot/README.md`):
  Run: `python tools/match.py --server http://127.0.0.1:8081 --ticks 60 --tick-ms 1000 --round-s 10 --players spice@configs/adapt.json:alpha spice@configs/timing.json:beta spice:gamma reference:delta` apoi `python tools/verify.py logs`
  Expected: meciul se termină, `verify.py` raportează 0 PROBLEMĂ.

- [ ] **Step 6: Commit**
  ```bash
  git add spicebot/spicebot/auction.py spicebot/spicebot/bot.py spicebot/spicebot/config.py spicebot/configs/timing.json spicebot/tests/test_snipe.py
  git commit -m "Snipe: adaptive TCP-style lead, network retry, quiet window, two-shot and probe bids (flags off)"
  ```

---

### Task 6: `tools/ping.py` pentru duminică dimineață

**Files:**
- Create: `spicebot/tools/ping.py`
- Create: `spicebot/tests/test_ping.py`

**Interfaces:**
- Produces:
  - `summarize(rtts: list[float], timeouts: int) -> dict` cu cheile `n`, `timeouts`, `p50`, `p95`, `max`, `jitter` (abaterea medie absolută față de mediană), `suggested_margin_ms` = `p95 + 4 × jitter`.
  - CLI: `python tools/ping.py --server URL --api-key KEY [--n 200] [--interval-ms 100]` — `GET /teams/me` pe o sesiune caldă (`RestClient.warm_bid_connection`), afișează rezumatul în română și `suggested_margin_ms`. Nu face niciodată bid-uri și nu apelează `/admin`.

- [ ] **Step 1: Scrie testele care pică**
  - `test_summarize_basic`: `summarize([10, 20, 30, 40, 100], 1)` ⇒ `n == 5`, `timeouts == 1`, `p50 == 30`, `max == 100`, `suggested_margin_ms >= p95`.
  - `test_summarize_empty`: `summarize([], 3)` ⇒ `n == 0` și `suggested_margin_ms is None`.

- [ ] **Step 2: Rulează și verifică că pică**
  Run: `cd spicebot && python -m unittest tests.test_ping -v`
  Expected: ERROR (modul inexistent). Testul importă `tools.ping` (adaugă `tools/__init__.py` gol dacă lipsește).

- [ ] **Step 3: Implementează** `tools/ping.py`.

- [ ] **Step 4: Rulează testele și o probă pe serverul local**
  Run: `cd spicebot && python -m unittest discover -s tests -t . -v` și `python tools/ping.py --server http://127.0.0.1:8081 --api-key alpha-key-0000000100000000000000 --n 50`
  Expected: PASS; raportul afișează p50/p95/max.

- [ ] **Step 5: Commit**
  ```bash
  git add spicebot/tools/ping.py spicebot/tools/__init__.py spicebot/tests/test_ping.py
  git commit -m "Add ping tool to measure server latency before the competition"
  ```

---

### Task 7: Validare în turneu și documentare

**Files:**
- Modify (doar după rezultate): `spicebot/spicebot/config.py` (implicitele, dacă variantele câștigă), `spicebot/README.md` (tabelul de config), `strategie/02_PLAN_IMPLEMENTARE.md` §16, `CLAUDE.md` (Current status), `strategie/03_CUM_FUNCTIONEAZA_BOTUL.md`.

**Pregătire:** clonează și compilează serverul oficial (lipsește pe acest laptop):
```bash
cd /Users/rarescazan/Desktop/HackItAll/HackITall && git clone https://github.com/lmarsanu/SpiceRush.git
```
```bash
cd SpiceRush/game-server && mvn -q -DskipTests package
```
Pornește-l pe 8081/8082 (comanda din `CLAUDE.md`, adaptată pentru macOS) și generează o hartă cu 40 de outposturi cu `tools/gen_map.py` (vezi `spicebot/README.md`).

- [ ] **Step 1: Turneu fără latență artificială** — trei variante în același turneu: nou, anterior, greedy:
  Run: `python tools/tournament.py --name adapt1 --teams 20 --matches 6 --ticks 300 --tick-ms 1000 --clear-memory --variants NEW=configs/adapt.json OLD=configs/cur.json --fillers spice@configs/s1.json spice@configs/s2.json spice@configs/s3.json spice@configs/s4.json spice@configs/s5.json spice@configs/s6.json spice@configs/s7.json spice@configs/s8.json spice@configs/s9.json spice@configs/s10.json spice@configs/s11.json coop aggressive reference coop aggressive reference aggressive` (18 umpluturi: cei 11 „sorter” = greedy simplu, plus boții simpli; `tournament.py` adaugă `:<echipă>` la fiecare)
  Expected: rezultatele în `tournament/adapt1/`; notează scorul mediu pe variantă, câte meciuri au terminat cu 0/1 outposturi, prețul mediu pe outpost, `lost_bids` din loguri.

- [ ] **Step 2: Turneu cu latență artificială** — `SPICEBOT_FAKE_LATENCY="20,30,150,0.02"` exportată înainte de rulare (se aplică tuturor boților, ca în realitate), variante `NEW=configs/adapt.json`, `TIMING=configs/timing.json`, `BOTH` = `{"adaptive_budget": true, "adaptive_margin": true, "two_shot": true}` (creează `configs/adapt_timing.json`), `OLD=configs/cur.json`.
  Expected: comparăm rata de `ROUND_EXPIRED`, rundele pierdute la latență și scorul.

- [ ] **Step 3: Suita de robustețe** cu varianta câștigătoare contra `cur.json`: `python tools/suite.py --name adapt_suite ...` (după argumentele din README).
  Expected: varianta nouă nu e mai slabă pe niciun tip de hartă/setare cu mai mult decât zgomotul (±10%).

- [ ] **Step 4: `verify.py`** pe logurile din pașii 1–3.
  Expected: 0 PROBLEMĂ.

- [ ] **Step 5: Decizie cu echipa** — implicitele se schimbă doar dacă varianta câștigă consecvent; altfel flag-urile rămân oprite și pot fi pornite duminică din JSON. Actualizează documentele din lista Files cu rezultatele (în română) și commit:
  ```bash
  git add -A spicebot/README.md strategie CLAUDE.md spicebot/spicebot/config.py
  git commit -m "Adaptive auction budget and timing: tournament results and defaults"
  ```

---

## Addendum (5 Dec 2026, seara): ce s-a implementat după analiza meciurilor

Implementat pe branch-ul `adaptive-auction-timing`, totul în spatele unor flag-uri din `BotConfig` (implicit oprite până la validare). Pe lângă planul inițial, s-au adăugat recomandările din `strategie/04_ANALIZA_MECIURI_5DEC.md` §6:

| Flag | Ce face | Fișiere |
|---|---|---|
| `clock_sync_v2` | ceas local monoton (`timing.now_ms`) + `ClockSync`: dreaptă de drift pe segmente, panta se păstrează după un salt de ceas. Repară bug-ul cu ofertele trimise cu ~1 s prea devreme (ceasul laptopului mergea cu ~3.5% mai încet și sărea cu ~1 s la ~30 s) | `timing.py`, `auction.py`, `transport.py` (SSE) |
| `adaptive_budget` | cota din cash crește cu progresul licitației × calitatea outpostului × (1 + disperare); plafon pentru outposturi de top până la `ab_top_share` (70%) din cash-ul inițial, lăsând `reserve_min_frac` per outpost; urgența pornește la `ab_urgent_after` (75%) | `bidding.py`, `auction.py` |
| `bargain_bids` | când sărim un outpost, tot punem o ofertă minimă (chilipir) dacă valoarea o justifică | `auction.py` |
| `adaptive_margin` | avansul snipe-ului = srtt + k·rttvar + rezervă (RFC 6298), k crește cu disperarea, rezerva se dublează la ROUND_EXPIRED; conexiune dedicată și caldă pentru oferte (ping-uri înainte de termen); fără polling în ultima secundă; reîncercare la eroare de rețea. Cât timp nu s-a măsurat nicio ofertă reală, avansul nu scade sub formula veche | `timing.py`, `transport.py`, `auction.py`, `bot.py` |
| `two_shot` | o ofertă devreme (pred + increment) și snipe-ul final, doar când e disperat / outpost de top | `auction.py` |
| `opening_cash_floor_duration` | când banii nu ajung la deschidere, contracte mai scurte (minim N tick-uri, nu X/3) ca să avem mai mult stoc pe tick | `supply.py` |
| `price_hold_ticks` | prețul se păstrează doar dacă câștigul e sub o fracțiune din profitul unui tick (regula veche, 1% din valoarea pe tot orizontul, îngheța prețurile) | `pricing.py` |
| `rating_floor` | ținta de rating = cel mai bun rival din zonele noastre + `rf_delta` (max 5.0); sub țintă, prețul coboară la media zonei −8% (niciodată sub cost × markup sau mai jos decât permite stocul); se oprește în ultimele 10% din joc | `pricing.py` |

Unelte: `tools/ping.py` (RTT către server cu cheia noastră, doar GET), `SPICEBOT_FAKE_LATENCY` pentru teste. Teste: `python -m unittest discover -s tests -t .` din `spicebot/`.
