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
| `rival_bid_model` | nu | în teste toți rivalii erau copii ale botului, deci n-a putut fi evaluat; se poate porni duminică după runda 1 |

Pentru a porni modelul de rivali la licitație: `--config configs/rivalmodel.json`, cu `{"rival_bid_model": true}`.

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

## Rezultate verificate (server local, harta Default)

- Modelul prezice vânzările reale exact în 184/226 de cazuri (eroare medie 0,19 unități).
- `dpc` și `k` estimate corect (1.50 / 3.00) după ~5 tick-uri.
- Sondajul de durată găsește `P` corect (± 9 tick-uri).
- Același proces joacă jocuri consecutive fără restart.
- 3 runde de tuning (16 meciuri): toate variantele noastre au terminat peste adversarii de test în fiecare meci. Diferențele dintre variante sunt de ±10%, cât zgomotul dat de norocul la licitație.
