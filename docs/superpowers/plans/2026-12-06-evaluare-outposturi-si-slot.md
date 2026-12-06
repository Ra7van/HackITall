# Evaluarea outposturilor + strategiile A și B: plan de implementare

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** botul evaluează outposturile după populația pe outpost și are două strategii noi (A: păstrează un loc pentru un outpost cu 2 zone; B: planifică cea mai bună pereche), toate în spatele unor flaguri oprite implicit, gata de comparat în meciuri locale.

**Architecture:** formula nouă intră în `AuctionEngine.marginal_values` sub flagul `value_ppo`. A e o regulă în `AuctionEngine.decide` peste `big_store_budget` (flag `keep_big_slot`). B folosește funcții pure într-un modul nou `spicebot/planner.py` (preț așteptat, pereche țintă), apelate din `decide` (flag `pair_planner`). `tools/campaign.py` primește `--variants` ca să ruleze doar A și B contra rivalilor.

**Tech Stack:** Python 3.11+, `unittest`, `requests`; serverul local Java pentru testul de fum.

**Spec:** `docs/superpowers/specs/2026-12-06-evaluare-outposturi-si-slot-design.md`

## Global Constraints

- Flaguri noi în `BotConfig`, toate **implicit oprite**: `value_ppo`, `keep_big_slot`, `pair_planner`.
- Plafon pentru un outpost mare: **85% din cash-ul liber** (`big_share = 0.85`, existent).
- „Outpost mare” pentru A și B: **2+ zone**; dacă harta nu are niciunul, top **20%** după `ppo` (`big_ppo_top = 0.2`).
- Nicio valoare de hartă hardcodată; prețurile ca fracție din `startingBalance`, valorile din `/game/state`.
- Nu se schimbă: cât/când oferim la snipe, prețurile, aprovizionarea.
- Niciodată 0 outposturi: regulile `must`/`urgent` din `decide` au prioritate peste A și B.
- Cod și comentarii în engleză; documentele echipei în română.
- Toate testele: `cd spicebot && ../.venv/bin/python -m unittest discover -s tests -t .` trebuie să treacă după fiecare task.
- Commit doar când Rareș cere; pașii „Commit” de mai jos se fac pe branch-ul curent după confirmare.

## Review Focus

1. **Hartă fără outposturi cu 2 zone:** A și B nu trebuie să blocheze locul la nesfârșit; „mare” cade pe top 20% după `ppo`. Test în Task 3.
2. **Toate outposturile mari prea scumpe** (prețul așteptat > 85% din cash-ul liber): A eliberează locul și cumpără unul obișnuit. Test în Task 3.
3. **Licitația se termină cu un singur outpost la noi cu A:** acceptat de design, dar niciodată 0; `must` trebuie să bată regula de slot. Test în Task 3.
4. **B la începutul licitației, fără istoric de prețuri:** priorul trebuie să dea o pereche validă (nu mulțime vidă când avem cash). Test în Task 4.
5. **Zonă fără populație sau outpost fără zone** (API vechi): `ppo` = 0 fără excepție, iar `decide` păstrează comportamentul existent pentru outposturi necunoscute. Test în Task 1.

---

### Task 1: formula `ppo` și flagul `value_ppo`

**Files:**
- Modify: `spicebot/spicebot/config.py` (flaguri noi lângă `valuation_v2`)
- Modify: `spicebot/spicebot/auction.py` (`ppo`, ramura în `marginal_values`)
- Test: `spicebot/tests/test_value_ppo.py`

**Interfaces:**
- Produces: `AuctionEngine.ppo(sid: int) -> float` = Σ peste `self.w.stores[sid].zones` din `zone.pop / len(zone.store_ids)` (zonele lipsă sau goale contribuie 0). `AuctionEngine._ppo_capped(sid) -> float` = `ppo` limitat de raft exact ca în `_value_v2` (când `shelf_cap_value`). Config: `value_ppo: bool = False`, `big_ppo_top: float = 0.2`.
- Când `value_ppo` e pornit, `marginal_values(current)` întoarce pentru fiecare candidat `_ppo_capped(i) + _denial_bonus(i, held)` (fără bonusul de pereche).

- [ ] **Step 1: testele**

```python
# tests/test_value_ppo.py: world stub cu ZoneInfo/StoreInfo din spicebot.state; est = SimpleNamespace(reservation=69.0, dpc=1.5)
def test_ppo_sums_population_per_outpost():
    # zona 1: pop 600, outposturi {1,2,3}; zona 2: pop 400, outposturi {3,4}
    assert eng.ppo(1) == 200.0
    assert eng.ppo(3) == 200.0 + 200.0          # outpost cu 2 zone
def test_ppo_zero_without_zones():
    assert eng.ppo(9) == 0.0                     # outpost fără zone
def test_marginal_values_use_ppo_when_flag_on():
    mv = eng_on.marginal_values(None)
    assert max(mv, key=mv.get) == 3              # outpostul cu 2 zone e cel mai valoros
```

Comportamentul cu flagul oprit e acoperit de testele existente (`test_snipe`, `test_amount_v2` etc.), care trebuie să treacă neschimbate.

- [ ] **Step 2:** rulează `../.venv/bin/python -m unittest tests.test_value_ppo -v`: FAIL (`ppo` lipsește).
- [ ] **Step 3:** implementează `ppo`, `_ppo_capped`, ramura din `marginal_values`, flagurile.
- [ ] **Step 4:** testul trece; toată suita trece.
- [ ] **Step 5: Commit** `git add spicebot/spicebot/config.py spicebot/spicebot/auction.py spicebot/tests/test_value_ppo.py && git commit -m "value_ppo: outpost value = population per outpost in its zones (flag, off)"`

### Task 2: verificarea formulei pe meciurile reale

**Files:**
- Create: `spicebot/tools/value_check.py`

**Interfaces:**
- Consumes: `AuctionEngine.marginal_values` (vechi și cu `value_ppo`), `spicebot.state.World/StoreInfo/ZoneInfo`.
- Produces: comanda `python tools/value_check.py <dump_dir> [<dump_dir> ...]` care construiește lumea din `db/zones.csv`, `db/stores.csv`, `db/zone_stores.csv` ale dump-ului, calculează `marginal_values(None)` pe harta goală (niciun proprietar, ca la începutul licitației) cu formula veche și cu cea nouă (`est` cu `reservation`/`dpc` implicite) și tipărește corelația fiecăreia cu venitul real (`stores_by_tick.csv`, coloana `revenue`) pe outposturile cu proprietar.

- [ ] **Step 1:** scrie tool-ul (citire ca date, fără a rula nimic din arhivă).
- [ ] **Step 2:** rulează pe dump-urile meciurilor 12 și 15 (în scratchpad). **Condiție de trecere:** corelația formulei noi ≥ cea a formulei vechi pe ambele. Arată rezultatul lui Rareș înainte de Task 3; dacă nu trece, te oprești și discuți.
- [ ] **Step 3: Commit** `git add spicebot/tools/value_check.py && git commit -m "tools/value_check.py: old vs new outpost value against real revenue"`

### Task 3: strategia A (`keep_big_slot`)

**Files:**
- Modify: `spicebot/spicebot/config.py` (`keep_big_slot: bool = False`)
- Modify: `spicebot/spicebot/auction.py` (`is_big`, `_keep_slot_skip`, apel în `decide`)
- Test: `spicebot/tests/test_keep_big_slot.py`

**Interfaces:**
- Consumes: `ppo` (Task 1), `expected_big_price(b0)`, `_pending_store_ids`, `big_share` (existente).
- Produces: `is_big(sid)`: cu `keep_big_slot` pornit → 2+ zone; dacă harta nu are niciun outpost cu 2+ zone → percentila `ppo` ≥ `1 - big_ppo_top`. Fără flag, comportamentul de azi. `_keep_slot_skip(sid, held, need, must, free, b0) -> bool`: True dacă `keep_big_slot` și nu `must` și `need == 1` și niciun outpost deținut nu e mare și `sid` nu e mare și există un outpost mare nelicitat cu `expected_big_price(b0) <= big_share * free`. În `decide`, după calculul lui `must`/`free`: dacă True → `jlog("auction_skip", reason="keep_big_slot", ...)` și `return None`.

- [ ] **Step 1: testele**

```python
def test_skips_second_ordinary_while_big_affordable_ahead():   # held=[ordinar], urmează un 2-zone, cash suficient
    assert eng._keep_slot_skip(sid_ordinary, [held], need=1, must=False, free=60_000, b0=100_000) is True
def test_bids_on_big():
    assert eng._keep_slot_skip(sid_big, [held], 1, False, 60_000, 100_000) is False
def test_releases_when_no_big_left():
    assert eng._keep_slot_skip(sid_ordinary, [held], 1, False, 60_000, 100_000) is False   # niciun mare nelicitat
def test_releases_when_big_out_of_reach():
    assert eng._keep_slot_skip(sid_ordinary, [held], 1, False, 20_000, 100_000) is False   # 0.55*100k > 0.85*20k
def test_must_wins():
    assert eng._keep_slot_skip(sid_ordinary, [held], 1, True, 60_000, 100_000) is False
def test_first_slot_is_free():
    assert eng._keep_slot_skip(sid_ordinary, [], 2, False, 100_000, 100_000) is False
def test_big_falls_back_to_ppo_top_without_multizone():
    assert eng_single_zone_map.is_big(top_ppo_sid) and not eng_single_zone_map.is_big(low_ppo_sid)
```

- [ ] **Step 2:** testele eșuează. **Step 3:** implementează. **Step 4:** trec; suita trece.
- [ ] **Step 5: Commit** `... -m "keep_big_slot: hold one slot for a 2-zone outpost while an affordable one is ahead (flag, off)"`

### Task 4: strategia B (`pair_planner`)

**Files:**
- Create: `spicebot/spicebot/planner.py`
- Modify: `spicebot/spicebot/config.py` (`pair_planner: bool = False`, `pp_price_margin: float = 0.15`, `pp_prior_small: float = 0.10`, `pp_k: int = 5`, `pp_window: float = 0.15`)
- Modify: `spicebot/spicebot/auction.py` (istoric de prețuri, memorie, apel în `decide`)
- Test: `spicebot/tests/test_planner.py`

**Interfaces:**
- Produces în `planner.py`:
  - `expected_price_frac(v_pct: float, hist: list[tuple[float, float]], prior_small: float, prior_big: float, big_pct: float, k: int, window: float) -> float`: mediana fracțiilor de preț din cele mai apropiate `k` puncte din `hist` (perechi `(percentila valorii, preț / cash de start)`) aflate la cel mult `window` în percentilă; fără destule puncte → `prior_big` dacă `v_pct >= big_pct`, altfel `prior_small`.
  - `best_target(cands: dict[int, tuple[float, int]], free: int, slots: int, max_share: float) -> set[int]`: `cands[sid] = (valoare, preț așteptat)`; pentru `slots == 2` întoarce perechea cu suma valorilor maximă cu `p_i + p_j <= free` și fiecare `p <= max_share * free`; pentru `slots == 1`, cel mai valoros care încape; dacă nu încape nimic, mulțimea vidă.
- În `AuctionEngine`: `self.price_hist: list[tuple[float, float]]` alimentat la CLOSED (outposturi vândute: percentila `ppo` a outpostului, preț / `startingBalance`), salvat în `_extra_memory()` ca `"price_hist"` (ultimele 200) și citit în `load_memory`. În `decide`, cu `pair_planner` și fără `must`: candidați = curent + nelicitate, preț = `expected_price_frac(...) * b0`, `prior_big = expected_big_price(b0) / b0`; dacă `sid` nu e în `best_target(...)` → `auction_skip reason=not_in_plan` și `return None`; altfel `cap = min(int(big_share * free), max(cap, int(pret_asteptat * (1 + pp_price_margin))))`.

- [ ] **Step 1: testele**

```python
def test_prior_without_history():
    assert expected_price_frac(0.95, [], 0.10, 0.55, 0.8, 5, 0.15) == 0.55
    assert expected_price_frac(0.30, [], 0.10, 0.55, 0.8, 5, 0.15) == 0.10
def test_neighbours_median():
    hist = [(0.9, 0.6), (0.92, 0.7), (0.88, 0.5), (0.2, 0.05), (0.91, 0.65), (0.89, 0.55)]
    assert expected_price_frac(0.9, hist, 0.10, 0.55, 0.8, 5, 0.15) == 0.6
def test_best_pair_respects_budget_and_share():
    c = {1: (900, 60_000), 2: (500, 10_000), 3: (450, 5_000), 4: (950, 95_000)}
    assert best_target(c, free=80_000, slots=2, max_share=0.85) == {1, 2}   # 4 nu încape (95k > 68k)
def test_single_slot():
    assert best_target({1: (900, 60_000), 2: (500, 10_000)}, 30_000, 1, 0.85) == {2}
def test_nothing_fits():
    assert best_target({1: (900, 60_000)}, 10_000, 1, 0.85) == set()
def test_price_hist_memory_round_trip(): ...   # price_hist salvat și recitit, ca test_memory_round_trip din test_amount_v2
```

- [ ] **Step 2:** eșuează. **Step 3:** implementează. **Step 4:** trec; suita trece.
- [ ] **Step 5: Commit** `... -m "pair_planner: bid only on the best affordable pair of outposts still ahead (flag, off)"`

### Task 5: configurații și campania pentru A contra B

**Files:**
- Create: `spicebot/configs/strat_a.json` = `{"value_ppo": true, "big_store_budget": true, "keep_big_slot": true, "clock_drift_v3": true, "sse_refresh": true}`
- Create: `spicebot/configs/strat_b.json` = `{"value_ppo": true, "pair_planner": true, "clock_drift_v3": true, "sse_refresh": true}`
- Modify: `spicebot/tools/campaign.py`

**Interfaces:**
- `campaign.py --variants NAME=config.json ...` (implicit: cele 6 de azi). Rivalii completează până la 20 de echipe ciclând lista `FILLERS` (azi se taie la 14 ⇒ cu 2 variante ar ieși 16 echipe).

- [ ] **Step 1:** implementează; verifică prin `--help` și construirea listei de jucători pentru 2 variante (20 de echipe).
- [ ] **Step 2: test de fum:** pornește serverul local (127.0.0.1:8081), `local_setup.py`, apoi un meci scurt: `python tools/campaign.py --name smoke_ab --matches 1 --maps 2 --variants A=configs/strat_a.json B=configs/strat_b.json --ticks 120`. Verifică: ambii boți rulează, logurile au `auction_skip` cu `keep_big_slot` / `not_in_plan` acolo unde e cazul, `python tools/verify.py` pe logurile meciului: 0 PROBLEMA. Oprește serverul.
- [ ] **Step 3:** actualizează `spicebot/README.md` (flaguri noi, comanda A contra B) și `CLAUDE.md` (status: A și B există, oprite implicit).
- [ ] **Step 4: Commit** `... -m "configs strat_a/strat_b; campaign.py --variants for A vs B against the rivals"`

### Predare

Comanda pentru Rareș (o rulează el, în terminal, cu serverul pornit și `local_setup.py` rulat):

```bash
caffeinate -is python3 -u tools/campaign.py --name ab1 --matches 12 --maps 2 3 4 --variants A=configs/strat_a.json B=configs/strat_b.json
```
