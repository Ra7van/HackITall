# spicebot — botul nostru pentru The Spice Rush

Python 3.11+ și `requests`. Strategia e descrisă în `../strategie/`.

## Rulare (duminică)

```powershell
cd C:\Users\rzvni\Desktop\HackITall\spicebot
python -u -m spicebot --server https://URL-PRIMIT --api-key CHEIA-NOASTRA --label final
```

- Un singur proces per cheie. **Nu deschide Player Console cu cheia noastră** (ne fură stream-ul SSE).
- Procesul poate rămâne pornit între runde: detectează singur jocul nou și își resetează starea.
- Loguri JSONL în `logs/`: fiecare eveniment, decizie, ofertă, comandă.
- Configurația implicită din `spicebot/config.py` e cea aleasă la tuning; nu e nevoie de `--config`.
- **Memorie între runde:** `memory/<server>__<echipă>.json` păstrează ce s-a învățat la licitație: marja de snipe, agresivitatea și cât oferă fiecare rival din banii lui. Se încarcă automat la jocul următor și după restart. Fișierul e per server, deci memoria din testele locale nu se amestecă cu cea de duminică. Pentru un start curat, șterge folderul `memory/` înainte de prima rundă.

## Module

| Fișier | Rol |
|---|---|
| `model.py` | Formulele exacte ale serverului (rotunjiri Java) + simulator de zone pentru MPC |
| `transport.py` | REST (Retry-After, RTT) + SSE cu reconectare |
| `state.py` | Harta, starea live, istoric pe tick-uri |
| `estimators.py` | Estimează `dpc` și `k` (deci `R`), media de preț a zonelor, prețurile și stocul rivalilor |
| `auction.py` | Evaluare magazine (cu bonus de zonă completă), buget, snipe sincronizat, memorie despre rivali |
| `supply.py` | Sondaj durată joc, deschidere la tick 0 pe mai mulți furnizori, scară de contracte, coadă, overflow, final |
| `pricing.py` | Îngheț fără stoc, MPC până la finalul jocului (ține cont de stocul real), preț de raritate, final de joc |
| `bot.py` | Bucla de evenimente, fazele jocului, jocuri consecutive, buget de calcul adaptiv |

## Test 6 dec: funcțiile noi pornite implicit (commit aed2078)

Două meciuri locale (tick de 1 s, runde de 5 s, ca pe serverul de probă), câte 2–3 copii pe variantă:

| Variantă | Scoruri |
|---|---|
| `configs/safe_new.json`: ceas și moment de ofertă noi, **fără** `rating_floor`, `adaptive_budget`, `two_shot` | **351k, 304k** |
| `configs/old.json`: comportamentul de dinainte | 278k, 249k / 335k, 306k, 247k |
| implicit pe `main` (toate funcțiile noi) | 230k, 195k / 238k, 157k, 70k |

Cauza: cu `rating_floor`, prețul mediu scade la 29–34 față de 43, deci marja per unitate de la ~20 la 5–10. Volumul se dublează, dar profitul scade. Bugetul adaptiv cheltuie 84–88k la licitație față de 35–72k.

**Decizie (6 dec):** `safe_new` e acum configurația implicită: `rating_floor`, `adaptive_budget` și `two_shot` sunt oprite, restul funcțiilor noi rămân pornite. `configs/safe_new.json` e gol (= implicit). Pentru a le testa din nou: `{"rating_floor": true, "adaptive_budget": true, "two_shot": true}`.

**Prioritate intersecții (6 dec, implicit oprită):** `multizone_priority` (`configs/multizone.json` = `{"multizone_priority": 1.0}`): cât timp nu deținem niciun magazin care servește 2+ zone, valoarea acestor magazine se înmulțește cu (1+x). Test local scurt (6 echipe): ambii boți cu flag au luat cel puțin un magazin de intersecție. Încă nu e validat cu `suite.py`, deci rămâne opțional.

Pornire meci (boți + evenimente brute + recorder REST pentru datele publice ale tuturor echipelor):

```powershell
python tools\launch_multi.py --server http://HOST:8080 --keys-file keys_X.json --log-dir logs\joc --record-raw --recorder --assign "Team 1=configs/safe_new.json" "Team 2=configs/safe_new.json"
```

Panou live (doar citire): `python -u tools\watch.py --server http://HOST:8080 --keys-file keys_X.json --team "Team 1" --names logs\joc\names.json --events "logs\joc\Team_1_*.events.jsonl"`

## Evaluare după populația pe outpost + strategiile A și B (6 dec, implicit oprite)

Design: `docs/superpowers/specs/2026-12-06-evaluare-outposturi-si-slot-design.md`.

| Flag | Ce face |
|---|---|
| `value_ppo` | valoare outpost = Σ peste zonele lui (populația zonei ÷ outposturi în zonă), limitată de raft; bonusul de blocare a monopolului rămâne |
| `keep_big_slot` (A) | cât timp nu avem outpost cu 2+ zone și mai urmează unul accesibil (preț așteptat ≤ 85% din cash-ul liber), cumpărăm cel mult unul obișnuit; log `auction_skip reason=keep_big_slot` |
| `pair_planner` (B) | ofertăm doar pe outposturile din cea mai valoroasă pereche pe care ne-o permitem (preț așteptat din rundele închise, apoi din memorie, apoi prior); log `auction_skip reason=not_in_plan` |

„Outpost mare” la A și B = 2+ zone **și** cel puțin cât outpostul median al hărții (după populația pe outpost); dacă nu există niciunul, top 20% după populația pe outpost (`big_ppo_top`).
Verificare pe meciurile reale 12 și 15 (`python tools/value_check.py <dump> ...`): corelația cu venitul real pe outpost e 0,91 / 0,90 cu formula nouă și 0,89 / 0,90 cu cea veche. La începutul licitației cele două formule ordonează outposturile aproape la fel; câștigul formulei noi e simplitatea.

Configurații: `configs/strat_a.json`, `configs/strat_b.json` (ambele cu `value_ppo`, `reserve_v2`, `clock_drift_v3`, `sse_refresh`). Meciuri A contra B, cu rivalii până la 20 de echipe:

```bash
caffeinate -is python3 -u tools/campaign.py --name ab1 --matches 12 --maps 2 3 4 --variants A=configs/strat_a.json B=configs/strat_b.json
```

## Configurația finală (rezultatul tuning-ului)

| Reglaj | Valoare | De ce |
|---|---|---|
| `first_store_budget_share` | 0.55 | 70% a pierdut în runda 2, cu magazine disputate ca în finală |
| `mpc_full_horizon` | da | +6…25% în simulare; câștigător în runda 2 |
| `mpc_stock_aware` | da | cea mai bună variantă în runda 3 (1,09 față de 0,98 fără) |
| `mpc_budget_auto` | da | bugetul = 40% din tick − 4×RTT (~700 ms la tick de 2 s); se adaptează dacă tick-ul se schimbă |
| `rival_reactivity` | 0.25 | reacția mare la rivali a pierdut în runda 1 |
| `learn_across_games` | da | aceeași echipă, același bot în toate cele 3 runde |
| `mpc_refine` | nu | netestat separat; varianta care îl includea a ieșit mai slab |
| `rival_bid_model` | da | parte din contra-strategii (mai jos) |
| `queue_aware_supply` | da | contract blocat în coadă: anulat la a doua ratare, banii refolosiți la alt furnizor; goluri de stoc 17,2% → 6,5%, scor +5% (suita `robust3`) |
| `valuation_v2` (`share_exponent` 0.5, `shelf_cap_value`) | da | cea mai bună medie în două suite de robustețe (+6% față de CUR, 90% probabilitate să fie mai bună) |
| **contra-strategii licitație** | da | `arbitrage_strength` 0.8, `patience_bonus` 0.5, `smart_amount`, `denial_weight` 0.3, `weak_cash_weight` 0.85; **+23%** față de configurația anterioară, câștig în 5 din 6 meciuri |

| **ceas + buget adaptiv + snipe învățat + rating floor** (5 dec) | da | pornite toate la cererea echipei după meciurile de antrenament din 5 dec; **încă nevalidate în turneu**. Lista flag-urilor e în `docs/superpowers/plans/2026-12-05-buget-licitatie-adaptiv.md` (Addendum). Comportamentul vechi: `--config configs/old.json` |

### Contra-strategii la licitație (contra echipelor care sortează și ofertează în ultima clipă)

| Flag | Ce face |
|---|---|
| `arbitrage_strength` | plătim mai mult unde „mulțimea” (sortare după raft + populație) subevaluează outpostul față de valoarea noastră, mai puțin unde îl supraevaluează |
| `patience_bonus` | în primele runde, când toți au bugetul întreg, ofertăm doar pe outposturi clar peste alternativă; pragul dispare după 60% din licitație |
| `smart_amount` + `rival_bid_model` | oferim „cea mai probabilă ofertă a rivalului + 1”: banii lui × cât oferă de obicei (învățat în joc și din memorie), nu o parte fixă din plafonul nostru |
| `denial_weight` | valoare în plus pentru ultimul outpost liber dintr-o zonă în care restul sunt ale unui singur rival (îi blocăm monopolul) |
| `weak_cash_weight` | un rival rămas fără bani după licitație contează ca un concurent mai slab în zonă |

Testat în turneul `counter1`: 20 de echipe pe o hartă de 40 de outposturi, 6 meciuri, contra a 10 boți „sorter”. Sorterul e botul nostru cu licitația înlocuită: sortează după raft + populație, oferă o parte fixă din bani, în ultima clipă (`auction_mode: "sorter"`, configurații `configs/s1..s10.json`).

| Variantă | Față de configurația anterioară |
|---|---|
| toate contra-strategiile | **1,23** (±0,07) |
| doar arbitraj + răbdare | 1,14 |
| doar oferta „cât e nevoie” | 1,10 |
| media sorterilor | 1,12 |

**Deschis:** cel mai bun sorter (S1, 645k) a ieșit peste contra-strategii (566k), la ~1,6 erori standard. Ipoteza: evaluarea noastră presupune clienți împărțiți egal în zonă și ignoră raftul, deși în joc câștigăm des ratingul și ajungem limitați de raft.

## Fără presupuneri despre hartă sau setări

Botul nu conține nume, ID-uri sau valori din vreo hartă; totul se citește din API. Toate pragurile sunt relative la mărimi citite sau măsurate în joc:

| Ce | Din ce se derivă |
|---|---|
| prima la furnizor | procent din prețul listat |
| rezervele de cash | procent din banii de start |
| fereastra de final | procent din durata jocului |
| durata jocului | limita de durată a contractelor (sondaj); se extinde dacă jocul continuă |
| pragul ofertelor din ultima clipă | intervalul de poll al licitației |
| limitele de rating | învățate din ratingurile observate |
| produsul | citit de la furnizori |
| „scorul mulțimii” la arbitraj | percentile, independente de scară |

Rămân presupuse doar constantele ascunse ale ratingului (ținta de servire, recompensă, penalizare, sensibilitatea la preț), cu valorile din manual. Dacă diferă, deciziile de preț pierd din calitate, dar prognoza vânzărilor rămâne corectă.

### Boți rivali după echipe reale (`tools/rivals.py`)

Cinci stiluri reconstituite din meciul 12 (fără noi), analiza e în `strategie/05_ANALIZA_RIVALI_GAME12.md`:
- `escalator` (Andrei), `climber` (Diana, Wildcard), `fixed` (Yolooo), `sniper` (Moto), `valuer` (ioan);
- în `match.py`/`tournament.py` se dau ca `rival-<stil>` sau `rival-<stil>@parametri.json`.

Exemplu, cu amestecul din meciul 12:

```bash
python tools/tournament.py --name rv --teams 12 --matches 6 --ticks 500 --tick-ms 1000 --round-s 5 --clear-memory --variants OURS=configs/safe_new.json OURS=configs/safe_new.json --fillers rival-escalator rival-escalator rival-escalator rival-climber rival-climber rival-climber rival-sniper rival-sniper rival-fixed rival-valuer
```

Suita de robustețe (`tools/suite.py`) rulează aceeași listă de boți pe hărți intenționat diferite:
- regula raftului: aleator, după cerere împărțită, după zonă, după populație totală;
- prețuri 8 / 22 / 60, populație 335 / 600, 3 sau 4 outposturi pe zonă;
- setări de joc diferite: `k`, cerere per client, bani de start, fracția de durată a contractelor, scalele de rating.

Hărțile se generează cu `tools/gen_map.py --shelf-mode ... --base-price ... --pop-per-player ...`.

## Verificare după orice meci

```powershell
python tools\verify.py logs\<folderul-meciului>
```

Raportul ia fiecare bot de-al nostru din loguri și afișează OK / ATENȚIE / PROBLEMĂ pentru:
- identificare și hartă, erori;
- licitație: câte outposturi, cât am plătit, oferte la timp, plafon în buget;
- deschiderea la tick 0 și reluarea după restart (fără a doua deschidere);
- reconectarea stream-ului și decizii în fiecare tick;
- timpul de calcul față de buget;
- **prognoza vânzărilor față de vânzările reale** și parametrii estimați;
- prețuri valide;
- tick-uri fără marfă, marfă aruncată, contracte;
- scorul și locul din clasamentul serverului.

Iese cu cod 1 dacă există vreo PROBLEMĂ. A fost verificat:
- **pe date reale:** 0 probleme pe testele finale;
- **pe defecte introduse intenționat** (o eroare, un gol de 10 tick-uri, prognoze greșite, preț 0, deschidere refăcută după restart): toate 5 marcate PROBLEMĂ.

Duminică, după fiecare rundă: `python tools\verify.py logs` (folderul cu logul rundei).

## Testare locală

Server local (al nostru rulează pe 8081, ca să nu atingă serverul de pe 8080):

```powershell
cd C:\Users\rzvni\Desktop\HackITall\SpiceRush\game-server
& "C:\Program Files\Java\jdk-25\bin\java" -jar target\retail-sim-0.0.1-SNAPSHOT.jar --spring.profiles.active=local --server.port=8081 --management.server.port=8082
```

Meci automat (creează jocul, pornește boții, afișează clasamentul):

```powershell
python tools\match.py --server http://127.0.0.1:8081 --ticks 200 --tick-ms 1000 --round-s 2 --players spice:alpha spice@configs/r3_old.json:beta coop:gamma aggressive:delta reference:eta
```

Tipuri de jucători: `spice`, `spice@config.json`, `ext` (bot pornit separat), `reference`, `coop`, `aggressive`.

Turneu cu variante rotite pe echipe:

```powershell
python tools\tournament.py --name test --teams 12 --matches 6 --ticks 300 --tick-ms 1000 --variants A=configs/r3_new.json B=configs/r3_stock.json --fillers coop aggressive reference aggressive
```

Analiza unui log: `python tools\analyze.py "logs\...\*.jsonl"` (risipă, stockout, anulări, costuri).

Hartă de 40 de outposturi (după regulile generatorului organizatorilor) și test cu defecte:

```powershell
python tools\gen_map.py --players 20 --seed 7 --out maps\map40.zip --upload http://127.0.0.1:8081
```
```powershell
python tools\chaos.py --log-dir logs\big40 --intrude-team alpha --intrude-tick 40 --restart-team beta --kill-tick 80
```
```powershell
python tools\match.py --map-id 2 --ticks 200 --tick-ms 2000 --round-s 3 --start-delay 6 --log-dir logs\big40 --players spice:alpha ext:beta spice:gamma coop:delta aggressive:epsilon
```

`chaos.py` deschide un al doilea stream cu cheia unei echipe (preluarea stream-ului) și oprește/repornește botul altei echipe în mijlocul jocului. Echipa repornită se dă la `match.py` ca `ext:<echipă>`. Pentru 20 de echipe locale, creează echipe în plus cu `/admin/teams/named-bulk` și pune cheile în `keys_local.json`.

## Rezultate verificate (server local, harta Default)

- Modelul prezice vânzările reale exact în 184/226 de cazuri (eroare medie 0,19 unități).
- `dpc` și `k` estimate corect (1.50 / 3.00) după ~5 tick-uri.
- Sondajul de durată găsește `P` corect (± 9 tick-uri).
- Același proces joacă jocuri consecutive fără restart.
- 3 runde de tuning (16 meciuri): toate variantele noastre au terminat peste adversarii de test în fiecare meci. Diferențele dintre variante sunt de ±10%, cât zgomotul dat de norocul la licitație.
- Două hărți generate de 40 de outposturi, 20 de echipe, tick de 2 s: cei 10 boți ai noștri pe locurile 1–10. Preluarea stream-ului a fost recuperată în același tick. Un bot oprit forțat la tick-ul 80 a reluat la tick-ul 85 fără să refacă deschiderea (`resume_midgame` în log).
- Corecturi din aceste teste: anularea pentru raft plin e acum o decizie economică (risipă −60%); marja ofertei finale e 260 ms (oferte întârziate: 9% → 1%).

## Înregistrarea meciurilor (pe serverul altei echipe)

Două procese, pornite în LOBBY:

```bash
python3 -u -m spicebot --server http://HOST:PORT --api-key CHEIA_NOASTRA --label scrim --record-raw
```
```bash
python3 -u tools/recorder.py --server http://HOST:PORT --api-key CHEIA_NOASTRA [--spectator-key CHEIA_SPECTATOR]
```

- `--record-raw`: botul scrie tot stream-ul primit (licitația completă, clasamentul pe tick, ratingurile pe zone, piața și contractele noastre) în `logs/<label>_<data>.events.jsonl`. Nu schimbă deciziile.
- `tools/recorder.py` face câte un folder pentru fiecare joc, automat: `recordings/<server>/<data>_<joc>/` cu `meta.json`, `snapshots.jsonl` (captură REST pe fiecare tick), `events.jsonl` (stream-ul spectatorului), `final.json`, `bot/` (logurile botului din acel joc) și `theirs/` (logurile primite de la alte echipe).
- Cu cheia noastră folosește doar REST (un al doilea stream cu cheia noastră i-ar fura stream-ul botului). Cu cheie de spectator vede în plus prețurile tuturor magazinelor și stocul magazinelor deținute. Nu apelează niciodată `/admin`.
- Se oprește cu Ctrl+C; jocul curent se salvează la oprire. `recordings/` nu intră în git.
