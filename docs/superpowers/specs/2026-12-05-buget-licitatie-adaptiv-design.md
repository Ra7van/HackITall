# Buget adaptiv și timing robust la licitație — design scurt

Data: 5 dec. 2026. Bază de cod: `0b5e1ea`.

## De ce
Să nu rămânem fără outpost sau doar cu unul. Un outpost aduce ~10× cash-ul de start, deci un outpost pierdut costă mult mai mult decât câțiva bani plătiți în plus. Azi botul are plafonul fix (55% pe primul outpost), nu reacționează când pierde runde și nu e mai dispus să liciteze pe măsură ce licitația avansează și rivalii rămân fără bani.

## Ce vrem (cerințele echipei)
1. **Disperare:** dacă până la un punct n-am luat (destule) outposturi, botul devine mai dispus să cumpere.
2. **Plafonul crește spre finalul licitației**, în loc de 55% fix pe primul outpost.
3. **Ponderea depinde de cât de bun e outpostul**, după valoarea calculată deja în cod (`marginal_values`), comparată cu outposturile rămase.

Non-obiective: nu schimbăm evaluarea outposturilor (v1/v2 rămân cum sunt, ponderea folosește oricare e activă), nici snipe-ul, nici fazele de după licitație.

Anti-obiectiv: să plătim sistematic prea mult la începutul licitației, când toți au tot cash-ul.

## Constrângeri
- Totul în spatele unui flag `adaptive_budget` (implicit oprit) până câștigă în teste (regula din `CLAUDE.md`).
- Fără presupuneri de scară: totul relativ (procent din cash liber, procent din runde, percentile), conform regulii noi din `CLAUDE.md`.
- Validare cu `tools/tournament.py` (20 de echipe, 40 de outposturi) și `tools/suite.py` (hărți și setări variate).

## Abordări luate în calcul
- **A) Formulă pentru plafon cu 3 factori (progres, calitate, disperare)** — aleasă. Transparentă, se reglează din JSON între runde, conține și reacția la pierderi.
- B) Doar reacție la pierderi (+pas după fiecare rundă pierdută) — acoperă doar cerința 1, ignoră calitatea și progresul.
- C) Planificare pe valoarea așteptată pe toată licitația — cea mai riguroasă, dar depinde de modelul de rivali (vedem doar oferta care conduce) și e prea riscantă ca timp înainte de competiție.

## Designul (A, adaptat la codul de la `0b5e1ea`)

În `auction.decide()`, când `adaptive_budget` e pornit:

**1. Progres** `p = runde închise / total runde` (există deja, folosit la răbdare).

**2. Calitate** `q = percentila valorii outpostului curent printre outposturile rămase` (din `marginal_values`, deci respectă v1 sau v2).
`mult_calitate = calitate_min + (calitate_max − calitate_min) × q` (propunere: 0,7 … 1,3).

**3. Disperare** `d ∈ [0, 1]`:
- `outposturi așteptate până acum = câte ne trebuie în total × p`
- `deficit = max(0, așteptate − deținute)`
- `d = min(1, desp_deficit × deficit + desp_pierderi × runde pierdute în care am licitat)`
- propunere: `desp_deficit = 0,6`, `desp_pierderi = 0,15`. Contorul de pierderi se resetează când câștigăm un outpost.

**4. Cota din cash-ul liber** (înlocuiește `first_store_budget_share` / `great_store_bonus_share` și reducerea după `ratio`):
- `cota_bază = start + (1 − start) × p`, cu `start = 0,35` pentru primul outpost și `0,6` pentru ultimul (propunere);
- `cota = min(1, cota_bază × mult_calitate × (1 + d))`;
- `plafon = cash liber × cota`.

**5. Pragul de „sar peste”** coboară cu disperarea: `prag = prag_actual × (1 − d)`. Altfel un bot disperat ar sări în continuare peste outposturi și plafonul n-ar conta.

**6. Suma ofertei:** azi `min(plafon, oferta rival așteptată + 1)`. Cu disperare, botul pune o parte din diferența până la plafon: `oferta = așteptat + 1 + d × (plafon − așteptat − 1)`, tot plafonată. Așa nu pierde din cauza unei estimări prea mici a rivalilor.

Rămân neschimbate: arbitrajul (×0,6…1,4), limita „cât poate plăti realist cel mai bogat rival + 1”, rundele obligatorii (tot cash-ul liber), snipe-ul.

Log: `auction_plan` primește în plus `p`, `q`, `d`, `cota`, `pierderi`, ca să putem verifica decizia în `verify.py` / `analyze.py`.

Parametrii noi intră în `BotConfig`; varianta de test e `configs/adapt.json` = `{"adaptive_budget": true}`.

## Partea 2: timing robust la latență (aprobat de echipă)

### De ce
Toate echipele trimit oferte în ultimele ~300 ms ale rundei, deci serverul e cel mai aglomerat exact la termen. Serverul verifică termenul când **procesează** bid-ul, deci un bid care stă la coadă primește `ROUND_EXPIRED`. Un ping făcut înainte de termen măsoară latența pe liniște, nu pe aglomerație. Nu toate echipele vor măsura latența, deci ne putem permite să fim agresivi când nu suntem disperați.

### Ce s-a constatat în cod (`0b5e1ea`)
- Fiecare rundă pornește un fir nou pentru snipe, iar sesiunea HTTP e per fir (`threading.local` în `transport.py`), deci **fiecare bid deschide o conexiune nouă** (TCP și eventual TLS) exact în momentul critic.
- Latența folosită la calcul e p95 din ultimele 200 de request-uri, amestecate (`/leaderboard`, prețuri…), măsurate pe conexiuni calde și în afara aglomerației.
- La eroare de rețea (`NETWORK`), `_snipe` renunță la rundă.
- Marja: 260 ms fix, crește cu 60 ms la `ROUND_EXPIRED` (până la 600), memoria poate doar s-o mărească.

### Obligatorii (fără flag)
1. **Conexiune caldă pentru bid:** toate bid-urile folosesc o singură sesiune HTTP dedicată, păstrată pe toată licitația, încălzită la deschiderea rundei cu un request ușor.
2. **Reîncercare la eroare de rețea** dacă timpul rămas permite (`timp rămas > latența estimată + snipe_min_lead_ms`).
3. **Fără request-uri de-ale noastre în ultima secundă**, în afară de bid (nicio reîmprospătare a `/leaderboard` etc. în fereastra de snipe).
4. **`tools/ping.py`:** N request-uri ușoare la server, raport cu mediană, p95, maxim și timeout-uri, plus o marjă de pornire recomandată. Pentru duminică dimineață.

### Marjă învățată în stil TCP (flag `adaptive_margin`, oprit implicit)
După fiecare bid al nostru notăm durata lui reală (`rtt` al bid-ului) și rezultatul. Ca la timeout-ul TCP (RFC 6298):
```
SRTT   ← (1 − α) × SRTT   + α × durata bid-ului          (α = 1/8)
RTTVAR ← (1 − β) × RTTVAR + β × |SRTT − durata|          (β = 1/4)
trimit la = termen + diferența de ceas − SRTT − k × RTTVAR − rezervă
```
- **Pornire:** SRTT și RTTVAR din ping-urile de la deschiderea rundei / din `ping.py`, până avem bid-uri reale.
- **`ROUND_EXPIRED`** (echivalentul pierderii unui pachet): rezerva sare imediat (×2, plafonată), apoi scade câte puțin după fiecare bid acceptat la timp (AIMD: retragere bruscă, revenire treptată).
- **Agresivitatea legată de disperare:** `k = k_min + (k_max − k_min) × d` (propunere: `k_min = 1`, `k_max = 4`). Când avem deja outposturi, ajungem foarte aproape de termen; când nu, suntem prudenți.
- Rămâne o limită inferioară și una superioară pentru momentul trimiterii, relative la intervalul de poll al licitației.

### Două oferte când e nevoie (flag `two_shot`, oprit implicit)
Pornește doar când `d ≥ prag_disperare` (propunere 0,6) sau runda e obligatorie:
- la `termen − (cooldown + 2 × latență estimată + rezervă)` (~1,5 s): ofertă „sigură” = rivalul așteptat + 1, plafonată;
- la momentul normal de snipe: dacă nu mai suntem lideri, a doua ofertă la plafon; dacă suntem lideri, nimic.
- Știm că nu ne apără de un snipe-r din ultima clipă; ne asigură doar o ofertă înregistrată și răspunsul la cei care licitează devreme.

### Bid-sondă (flag `probe_bids`, oprit implicit, decizia echipei)
În rundele pe care nu le vrem și doar dacă există deja o ofertă, trimitem la termen un bid **sub** oferta curentă (respins cu `BID_TOO_LOW`, fără efect) ca să măsurăm latența la termen pe drumul bid-ului. Rezerve: un request în plus în momentul aglomerat, efect necunoscut în ochii organizatorilor.

### Testarea latenței
Local latența e ~0, deci adăugăm în `RestClient` o **întârziere artificială opțională** (doar pentru teste, din variabilă de mediu sau argument): întârziere de bază + jitter, mai mare în ultima secundă a rundei, plus timeout-uri ocazionale. Comparăm rata de bid-uri întârziate și rundele pierdute la latență cu și fără `adaptive_margin` / `two_shot`.

## Testare
Trei variante în același turneu: **nou** (`adapt.json`), **anterior** (`cur.json`, configurația implicită) și **greedy simplu** (boții „sorter”, `configs/s1..s11.json`).
- `tournament.py --teams 20 --matches ≥ 6` pe o hartă generată cu 40 de outposturi, `--clear-memory`;
- apoi `suite.py` pentru robustețe pe hărți și setări diferite;
- `verify.py` pe loguri: 0 PROBLEMĂ.

Pentru partea 2, aceleași meciuri cu întârzierea artificială pornită.

Comparăm: scorul final, câte meciuri am terminat cu 0 sau 1 outposturi, prețul mediu plătit pe outpost, rundele pierdute în care am licitat. Zgomotul e ±10% din norocul la licitație, deci ne uităm la tendințe consecvente.

Pregătire: clonăm și compilăm `SpiceRush/` pe acest laptop (Java și Maven sunt instalate).

## Lăsat pe seama implementării
Valorile exacte de pornire (cele marcate „propunere”) se reglează din turneu. Numele exacte ale câmpurilor din `BotConfig`.
