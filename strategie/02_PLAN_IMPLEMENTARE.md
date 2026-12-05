# The Spice Rush — Plan de implementare, strategie și contra-strategii

> Se bazează pe `01_LOGICA_JOCULUI.md` (formulele și secțiunile §x de acolo).
> Totul e generic: botul descoperă harta și estimează parametrii la runtime; nimic hardcodat.

---

## 1. Principii

1. **Robustețe înainte de optimizare.** Un bot care pierde un magazin, ratează startul sau intră în stockout pierde mai mult decât câștigă orice optimizare fină. P0 = un meci complet, fără erori, pe orice hartă.
2. **Decizii bazate pe model, nu pe reguli fixe.** Avem formulele exacte ⇒ botul conține un **simulator intern** al zonelor și alege prețul/cantitățile maximizând profitul prognozat pe orizontul rămas.
3. **Estimare continuă.** `k`, `d`, `P`, prețurile rivalilor, media zonelor — toate estimate online și corectate tick cu tick.
4. **Fără dependență de ceas propriu**: ritmul vine din evenimentele `tick`; în licitație, din `endsAtEpochMs` cu offset sincronizat.
5. **Scorul e absolut și se adună pe 3 runde** ⇒ maximizăm valoarea așteptată, dar evităm riscurile catastrofale (0 magazine, faliment de cash, stockout prelungit).
6. **Reguli de fair-play**: zero acces la endpoint-urile `/admin`, o singură instanță per cheie, respectarea `Retry-After`. Nimic care ar putea aduce DSQ.

---

## 2. Arhitectura botului

```
┌──────────────────────────────────────────────────────────────────────────┐
│ Transport                                                                │
│  ├─ SseClient    (reconectare cu backoff, deduplicare, watchdog heartbeat)│
│  └─ RestClient   (rate limit local, Retry-After, timeouts, idempotență)   │
├──────────────────────────────────────────────────────────────────────────┤
│ WorldState (o singură sursă de adevăr, versionată per joc)                │
│  ├─ Map: zone, populații, magazine, rafturi, furnizori, W, c_min         │
│  ├─ Live: tick, fază, ratinguri, proprietari, clasament, contracte, stoc │
│  └─ History: serii per tick (ratinguri, venituri, balance-uri, used cap)  │
├──────────────────────────────────────────────────────────────────────────┤
│ Estimators                                                               │
│  ├─ ParamEstimator   (k, d ⇒ R; P din sondaj; Δt)                         │
│  ├─ ZoneAvgEstimator (media ponderată a zonei din Δrating propriu)        │
│  └─ RivalModel       (preț, stoc, cash, comportament estimat per rival)   │
├──────────────────────────────────────────────────────────────────────────┤
│ Simulator (port 1:1 al pașilor 2–6 din tick, aceleași rotunjiri Java)     │
├──────────────────────────────────────────────────────────────────────────┤
│ Strategii                                                                │
│  ├─ AuctionEngine   (evaluare magazine, buget, snipe sincronizat)        │
│  ├─ OpeningBook     (contracte + prețuri pre-calculate pentru tick 0)    │
│  ├─ SupplyPlanner   (scara de contracte, alegerea furnizorului, final)   │
│  └─ PricingEngine   (MPC pe orizont, regimuri, apărare)                   │
├──────────────────────────────────────────────────────────────────────────┤
│ Ops: logging structurat JSONL (toate evenimentele + deciziile), replay,  │
│      dashboard local read-only (fără SSE pe cheia noastră!), kill switch │
└──────────────────────────────────────────────────────────────────────────┘
```

Fir de execuție: SSE într-un thread/goroutine care doar pune evenimentele într-o coadă (să nu fim deconectați pentru consum lent); un loop de decizie care procesează evenimentul `tick` în < 300 ms și trimite request-urile în paralel.

---

## 3. Faza 0 — Uneltele (înainte de strategie)

| Unealtă | De ce | Criteriu de gata |
|---|---|---|
| **Simulator offline** (port fidel al `SimulationEngine`) | Să testăm mii de meciuri în secunde, cu orice hartă și orice rivali | Pe un meci înregistrat de pe serverul local, ratingurile și vânzările reproduse identic (diferență 0) |
| **Generator de hărți aleatoare** după regulile din `generation.json` (zone ~4 magazine, 21% magazine cu 2 zone, duopoluri, capacitate 1.13×, ±20% prețuri) | Botul să nu fie suprapotrivit pe harta Default | 50+ hărți variate |
| **Arhetipuri de rivali** (vezi §11) ca boți reali și ca modele în simulator | Testăm contra-strategiile | Toate arhetipurile implementate |
| **Harness local**: serverul real + N instanțe de boți cu chei demo, script care pornește un joc și colectează scorurile | Teste end-to-end cu latență reală | Un meci complet automat, cu raport |
| **Logger + replay** | Analiză între rundele de duminică | Orice decizie e reconstructibilă din log |

---

## 4. LOBBY

1. `GET /teams/me` (identificare) → `GET /stream` → `GET /game/state`, `GET /suppliers`, `GET /stores/{id}` pentru toate magazinele (raftul).
2. Construiește modelul hărții: zone, `storeIds` per zonă, magazine cu 2 zone, `W`, `c_min`, numărul de magazine per zonă `n_z`, zone de duopol.
3. Calculează **valoarea relativă** a fiecărui magazin (§5.1) și perechile sinergice (duopoluri).
4. Numără echipele conectate (`lobbyTeams`) ⇒ estimează competiția la licitație.
5. Nu seta display name inutil (sau setează unul neutru); nu e relevant pentru scor.
6. Pre-calculează **OpeningBook** pentru fiecare magazin posibil (§6).

---

## 5. Licitația

### 5.1 Evaluarea magazinelor
```
E_i  = Σ_{z∈zone(i)} Pop_z × w_z / n_z_așteptat           (clienți așteptați la rating egal)
V_i  = E_i × d̂ × (R̂ − ĉ)² / (4R̂) × (P̂ − rampă)            (profit brut estimat)
```
- `n_z_așteptat` = magazinele din zonă care vor avea proprietar (scade dacă sunt puțini participanți: `#magazine > 2 × #echipe active` ⇒ unele rămân nevândute).
- Bonus de **sinergie**: dacă deținem deja un magazin din zona `z` cu `n_z = 2`, celălalt magazin din `z` valorează în plus (monopol, preț optim fără război). Același lucru, mai slab, pentru zone cu 3 magazine.
- Penalizare pentru două magazine proprii în aceeași zonă cu concurenți: își împart aceeași populație, deci aduc mai puțini clienți în total decât două magazine în zone diferite (excepție: când împreună acoperă toată zona).
- Folosim `V_i` doar **relativ** (rang/percentilă) — valoarea absolută depinde de parametri necunoscuți.

### 5.1b Aceeași zonă sau zone diferite?
Ce știm înainte de licitație (din LOBBY): toate magazinele, raftul fiecăruia, toate zonele cu populația și lista de magazine (`zones[].storeIds`). Nu știm ordinea rundelor și nici cine va câștiga celelalte magazine.

La ratinguri egale, cele două variante aduc exact aceiași clienți (`Σ Pop_z / n_z`). Diferența apare din calitatea rivalilor. Simulare cu 500 de tick-uri și populații egale (valori implicite):

| Rivalii din zonă | 2 magazine în aceeași zonă (4 magazine) | Câte unul în 2 zone (4 magazine fiecare) |
|---|---|---|
| egali cu noi | 1.00× | 1.00× |
| slabi (stockout, preț mic) | 1.00× | **1.44–1.54×** |
| agresivi (preț mic, stoc complet), noi la p* | 1.00× | 0.71× |
| agresivi, noi le egalăm prețul | 1.00× | 1.00× |

Monopol pe o zonă cu 2 magazine (le luăm pe amândouă) comparat cu două magazine în două astfel de zone: 0.64× până la 1.64× pentru varianta împărțită, în funcție de rivali.

Rivali competenți (în finală jucăm contra boților celorlalte echipe, nu contra botului de referință), aceeași populație pe magazin:

| Scenariu | Profit |
|---|---|
| Zonă completă (2/2 ale noastre), preț optim | **2.24×** |
| Câte un magazin în 2 zone de duopol, fiecare cu un rival care face undercut | 1.00× |
| Zonă cu 4 magazine, toți „deștepți” (război de preț) | profitul per magazin scade cu 25–55% față de prețuri stabile |

⇒ **Contra echipelor competente, zona completă este tactica de aur.** Împărțirea câștigă doar dacă rivalii se dovedesc slabi, iar asta afli abia pe parcurs.

Concluzii:
- **Împărțit** = pariu pe rivali slabi: dominăm ratingul în două zone deodată (un magazin la 5 vs. 3 rivali la 0.5 ia 77% din zonă; două magazine în aceeași zonă nu pot depăși 100% dintr-o singură populație).
- **Aceeași zonă** = asigurare împotriva rivalilor puternici. Cazul ideal e **zona completă** (toate magazinele ei ale noastre): fără război de preț, prețul optim din primul tick, rezultat garantat.
- Un magazin cu 2 zone este deja un „împărțit” cu un singur slot.

Regula de prioritate (recalculată după fiecare CLOSED):
```
E_i = Σ_{z∈zone(i)} Pop_z × cotă_z(i)
cotă_z(i) = 1 / Σ_{j∈z, cu proprietar sau încă în licitație} greutate_j
greutate: noi = 1, rival slab ≈ 0.3–0.5, rival puternic/necunoscut = 1, magazin nevândut = 0
```
- Bonus de **zonă completă**: dacă magazinul `i` ne-ar face proprietari pe toată zona `z` ⇒ cota devine 1 și marja e cea optimă.
- Pentru primul magazin dintr-o zonă de duopol: `valoare = E_i + Prob(câștigăm și perechea) × bonus`, iar `Prob = 0` dacă perechea s-a vândut deja altcuiva.
- Rivalii se clasifică din comportamentul la licitație (ex. ofertă fixă de ~30% din cash la prima rundă, apoi nimic ⇒ bot de referință ⇒ slab).
- Fără informații despre rivali: preferăm magazine cu 2 zone și zone cu populație mare/puțini concurenți; zona completă doar dacă perechea e încă disponibilă și o putem plăti.

### 5.2 Bugetul
- `Rezervă_capital = Σ_{magazine țintă} q̂_i × ĉ × D_boot` (cât trebuie pentru contractele de pornire, cu `D_boot` 8–15 tick-uri) + marjă de siguranță.
- `Buget_licitație = B0 − Rezervă_capital`. Pentru 2 magazine, bugetul se împarte dinamic: primul magazin nu poate consuma tot bugetul dacă al doilea ar rămâne nefinanțat.
- Regula de aur: **niciodată 0 magazine**, și ținta e **2 magazine**. Un al doilea magazin aproape dublează scorul ⇒ merită plătit mult.

### 5.3 Politica de ofertare (pentru fiecare rundă)
1. `prag_i` = suma maximă pe care o acceptăm pentru magazinul `i`:
   - crește cu percentila lui `V_i` printre magazinele **rămase**;
   - crește cu **urgența**: `(sloturi_rivale_rămase) / (magazine_bune_rămase)` — dacă sunt mai mulți cumpărători decât magazine bune, nu mai poți aștepta;
   - crește puternic când suntem la final și avem < 2 magazine (luăm orice magazin cu `V > 0`);
   - plafonat de `Buget_disponibil`.
2. **Informația despre rivali**: din `/leaderboard` știm cash-ul fiecărui rival și câte magazine are ⇒ `max_rival = max(cash_j)` peste rivalii eligibili. Dacă `max_rival < prag_i`, nu are rost să oferim mai mult de `max_rival + 1`.
3. **Nu conducem devreme** (liderul nu își poate mări oferta). O singură ofertă, la final:
   - `t_send = endsAt + offset − RTT_p95 − marjă` (marjă inițială 150–250 ms, ajustată din experiență);
   - `sumă = min(prag_i, oferta_estimată_necesară)`, unde estimarea folosește prețurile de închidere observate anterior (rivalii care fac snipe) și cash-ul rivalilor;
   - dacă primim `BID_TOO_LOW` cu un highBid nou și mai avem timp + cooldown, retrimitem cu `min(prag_i, high+Δ)`.
4. **Plasă de siguranță**: dacă nimeni nu a oferit cu ~1 s înainte de final și magazinul are valoare, punem o ofertă mică. Atenție: o ofertă nu se poate retrage, deci o punem doar dacă acceptăm să luăm magazinul la acel preț.
5. **Învățare în timpul licitației**: după fiecare CLOSED, actualizăm distribuția prețurilor de închidere și profilul fiecărui rival (snipe-uiește? ofertează fracții fixe din cash? se oprește după 1 magazin?).

### 5.4 Sincronizarea ceasului
- La fiecare eveniment OPEN: `offset_sample = t_local_primire − (endsAt − durată)`; păstrăm minimul robust (percentila 10) din ultimele eșantioane.
- RTT: măsurat continuu cu `GET` ușoare (ex. `/teams/me`) în timpul licitației; folosim p95.
- Dacă primim `ROUND_EXPIRED`, mărim marja; dacă vedem că rivalii ne bat consistent cu oferte în ultimele ms, micșorăm marja cu grijă.

### 5.5 Prețul în AUCTION
Imediat după ce câștigăm un magazin: `PUT pricing` cu un preț **≥ R̂ (ex. 10×W)** ⇒ zero cerere la tick 1 ⇒ fără penalizare de stockout înainte de prima livrare (§12.2 din doc 1).

### 5.6 Cazuri-limită ale licitației
- Pierdem conexiunea în licitație ⇒ reconectare, snapshot cu rundele deschise, continuăm.
- `429 BID_RATE_LIMITED` ⇒ respectăm `retryAfterMs`; planificăm snipe-ul astfel încât cooldown-ul să fie liber.
- `409 STORE_LIMIT_REACHED` ⇒ actualizăm starea (am 2 magazine).
- `GAME_RESET` ⇒ reset complet.
- Câștigăm un magazin pe care nu-l voiam (o ofertă de siguranță) ⇒ e ok, îl exploatăm.
- Toate rundele închise și avem 0 magazine ⇒ DNQ; de evitat prin urgența de la final (§5.3.1).

---

## 6. Trecerea în PLAYING (OpeningBook)

1. Detectăm PLAYING la `CLOSED` pentru ultima rundă (numărăm rundele închise vs. numărul de magazine) **și** confirmăm cu `GET /game/state` în paralel.
2. Trimitem instantaneu, în paralel:
   - **sondajul de durată** (`durationTicks = 100000` pe un contract valid) ⇒ `X = D_max` ⇒ `P̂`;
   - contractele de deschidere (precalculate): cantitate `q_i ≈ cererea dorită estimată la prețul țintă + buffer`, pe furnizorii cei mai ieftini, cu `offeredPrice = c_s + ε` (prioritate față de cei care oferă exact prețul listat), împărțite în 2–3 contracte mai mici pe furnizori diferiți (mai mari șanse să încapă integral);
   - durata: `D_boot` dacă cash-ul e strâns; altfel cât mai lung (limita `X`).
3. După tick 1: dacă contractele sunt ACTIVE ⇒ prima livrare vine la tick 2 ⇒ setăm **prețul țintă** imediat (înainte de tick 2). Dacă un contract a rămas QUEUED ⇒ evaluăm: capacitate liberă la alt furnizor? Trimitem altul (decizia cancel-vs-așteaptă din §7.4).

---

## 7. Aprovizionarea (SupplyPlanner)

### 7.1 Ținta de stoc
Pentru fiecare magazin, după cumpărăturile tick-ului `t`:
```
cerere_prognozată(t+1) = Σ_z dorit_z(p_planificat, r_prognozat)     (din simulator)
aport_planificat(t+1)  = Σ contracte ACTIVE la începutul t+1: q
stoc_după_livrare      = min(S_i, stoc(t) + aport)                   (verificare de overflow)
```
Reguli: `aport ≈ cerere_prognozată`, buffer post-cumpărături ≈ 1–2 tick-uri de cerere (acoperă golul de reînnoire și variațiile de rating), **niciodată** `stoc + aport > S_i` sistematic (pierdere).

### 7.2 Scara de contracte (ladder)
- Cererea per magazin se împarte în `m` contracte (ex. 3–5) cu durate lungi (`≈ D_max`) și **porniri decalate** (la fiecare `D_max/m` tick-uri expiră unul).
- Avantaje: cost aproape de prețul listat; la fiecare expirare putem ajusta cantitatea (urcăm/coborâm cu ratingul) fără anulări; golul de un tick la reînnoire e acoperit de celelalte contracte + buffer.
- Reînnoirea: trimitem contractul nou **imediat după broadcast-ul tick-ului în care cel vechi face ultima livrare** (`endTick`). Se activează la tick-ul următor, la fel de repede ca un contract trimis mai devreme, dar fără să piardă tick-uri în coadă.

### 7.3 Alegerea furnizorului și a ofertei
- Pentru fiecare furnizor: `liber_s = K_s − U_s` (vizibil). Coada e invizibilă ⇒ estimăm contenția din: câți rivali activi, ce `usedCapacity` am văzut cum se umple la tick 1, istoric de activări ratate.
- Cost efectiv = `offeredPrice × D/(D−1)`; ofertăm `c_s + ε` la furnizorii ieftini și contestați; **niciodată mai mult decât prețul listat al următorului furnizor cu capacitate liberă sigură** (altfel e mai ieftin să mergi direct acolo).
- Preferăm contracte care încap sigur (`q ≤ liber_s − marjă`). Un contract mic pe un furnizor ieftin + restul pe unul sigur > un contract mare care stă în coadă.

### 7.4 Contract rămas în coadă
Comparăm (prin simulator) trei opțiuni: (a) aștept (pierd un tick de livrare/tick; risc 100% dacă nu se activează până la endTick), (b) anulez (pierd π% din cost), (c) mai trimit unul în altă parte (dublă acoperire). Regula implicită: dacă nu s-a activat după 1 tick și `liber_s` nu crește, anulez și mut cantitatea pe furnizorul următor.

### 7.5 Capitalul de lucru
- La început cash-ul e limitat ⇒ contracte mai scurte (8–15 tick-uri) cât e nevoie, apoi, pe măsură ce intră venitul, trecem la durata maximă.
- Prag minim de cash (ex. 1–2 tick-uri de cost) pentru reacții rapide (un furnizor pierdut, un spike de cerere).

### 7.6 Finalul jocului
- Ultimul val de contracte: durata aleasă astfel încât `endTick ≤ P̂_max` (cel mai târziu final posibil, din intervalul sondajului). Costul depășirii (π% din rest) e mult mai mic decât profitul pierdut dacă jocul continuă fără stoc.
- Nu cumpărăm stoc care nu poate fi vândut până la final (stocul rămas e evaluat la `c_min`; diferența `offeredPrice − c_min` se pierde).
- Ultimele tick-uri: vezi „dump” în §8.3.

---

## 8. Prețul (PricingEngine)

### 8.1 Ce optimizăm
Pentru fiecare magazin al nostru, la fiecare tick (sau la câteva tick-uri), alegem `p` care maximizează:
```
Σ_{τ=t+1}^{P̂} profit_τ(p, ratinguri prognozate, prețuri rivale estimate, stoc disponibil)
```
folosind simulatorul intern (MPC: căutare pe grilă de ~20 prețuri × 3–4 scenarii de rival, orizont rulant 30–100 tick-uri + valoare terminală pentru rating). Recalculăm la fiecare tick; schimbăm prețul doar când câștigul estimat depășește un prag (evităm oscilația).

### 8.2 Regimuri (euristici de siguranță peste MPC)
| Regim | Când | Acțiune |
|---|---|---|
| **Îngheț** | fără stoc / livrare întârziată / anomalie | preț ≥ R̂ ⇒ rating neschimbat, zero vânzări |
| **Urcare** | rating sub maxim, rivali cu stoc | preț cu 5–20% sub media estimată a zonei (doar cât marja e sănătoasă) |
| **Dominare** | suntem vânzătorul de volum din zonă | preț ușor sub media rivalilor ⇒ îi împingem spre minim, noi rămânem aproape de optim |
| **Recoltare** | rating la plafon sau monopol | urcăm prețul spre p* = (R̂ + u)/2, dar rămânem în banda de toleranță (+8% peste media zonei) dacă avem concurență |
| **Apărare** | un rival vinde volum mare foarte ieftin / gratis în zonă | simulăm: rămânem (pierdem rating) vs. ne stingem temporar; alegem câștigul mai mare |
| **Final** | ultimele ~`h` tick-uri, unde câștigul de rating nu mai are timp să se amortizeze | prețul static optim; în ultimele 1–3 tick-uri „dump” al stocului rămas: `max_p p × min(dorit(p), stoc) + c_min × (stoc − vândut)` |

### 8.3 Calibrarea lui `R` și `d`
- Tick 2–5: observăm vânzările nelimitate de stoc ⇒ `dorit`; știm `clienți` exact ⇒ ecuații pentru `d` și `R`. Pentru identificare, cele două magazine pot folosi prețuri ușor diferite în primele tick-uri.
- Verificare continuă: diferența dintre vânzări prognozate și reale; dacă iese din toleranță, recalibrăm.

### 8.4 Media zonei
- Din `Δr` propriu: `Pr = Δr − F` ⇒ `avg = p / (1 − Pr/0.05)` (magazine cu o zonă). Pentru magazine cu 2 zone, sistem combinat cu informația de la celălalt magazin / rivali.
- Când ratingul e clampat la 5 (informație pierdută), folosim estimarea din veniturile publice ale rivalilor.

---

## 9. Intelligence despre rivali (RivalModel)

Per echipă rivală, la fiecare tick, din date publice:
- `venit_j = ΔtotalRevenue_j`; `cheltuieli_contracte_j ≈ venit_j − Δbalance_j` (corectat pentru refund-uri);
- magazinele și zonele lor (`owner`), ratingurile și Δrating;
- `clienți_j` exact ⇒ `p_j` estimat (din venit și din Δrating);
- stoc estimat ⇒ **probabilitate de stockout** (un rival care nu mai cumpără va pica);
- clasificare comportamentală (arhetip din §11) ⇒ alimentează scenariile MPC.

---

## 10. Robustețe și operare

| Situație | Tratare |
|---|---|
| SSE închis / expirat (30 min) / eroare rețea | reconectare cu backoff exponențial + jitter (respectă 12/min), apoi `GET /game/state` + reconciliere; între timp, polling `/game/state` pentru tick |
| Heartbeat lipsă > 20 s | considerăm stream-ul mort, reconectăm |
| `429` | respectăm `Retry-After`; coadă de prioritate (snipe > contracte > prețuri > citiri) |
| Request POST cu timeout | **nu** retrimitem orbește; așteptăm `contracts`/`market`, apoi decidem |
| `409 WRONG_PHASE` | resincronizăm faza |
| `409 GAME_RESET` / faza revine la LOBBY | reset complet al stării (hartă nouă, ID-uri noi) |
| `400` la contract | parsează mesajul: limită durată ⇒ actualizează `D_max`; preț sub listat ⇒ reîncarcă `/suppliers` |
| `403` | suntem clasificați / nu suntem în roster ⇒ alertă |
| Laptop / rețea | laptop la priză, sleep dezactivat, cablu dacă e posibil, hotspot de rezervă testat, botul pornit ca proces supravegheat (restart automat, starea se reconstruiește din server) |
| Player Console | **nu** o deschidem cu cheia noastră (ne fură stream-ul); folosim un dashboard propriu care citește logurile botului sau doar `GET`-uri |
| Configurare | URL + cheie din variabile de mediu / fișier, verificate în LOBBY cu `GET /teams/me` |

---

## 11. Catalog de strategii rivale și contra-măsuri

| # | Strategia rivalului | Cum o detectăm | Cum o contracarăm / exploatăm |
|---|---|---|---|
| 1 | **Botul de referință nemodificat** (30% din cash pe primul magazin, un singur magazin, 10 u/tick, preț 1.2× cost) | ofertă de 30% din balance pe prima rundă, apoi nimic; Δbalance mic, rating în cădere | Concurent slab: se prăbușește prin stockout. Nu ne batem cu el la licitație; în zonă îl lăsăm să cadă, nu coborâm prețul inutil. |
| 2 | **All-in la licitație** (tot cash-ul pe 1–2 magazine) | balance aproape 0 după licitație | Îi lăsăm să plătească scump. Fără cash ⇒ contracte mici/scurte ⇒ stockout ⇒ cotă pentru noi în zona lui. |
| 3 | **Sniper la licitație** | oferte câștigătoare în ultimele ~300 ms | Sniping propriu mai precis (sincronizare + RTT), suma = pragul nostru (nu +1). Nu conducem devreme. |
| 4 | **Price-driver** (ofertează ca să ne urce prețul, fără să vrea magazinul) | oferte timpurii, retrageri de interes | Nu ofertăm devreme ⇒ nu are ce urca. Dacă ajunge peste pragul nostru, îl lăsăm să-l plătească. |
| 5 | **Licitație „la coadă”** (așteaptă magazinele ieftine de la final) | nu ofertează pe primele runde | Calculăm urgența corect; dacă sunt multe magazine pentru puțini cumpărători, facem la fel. |
| 6 | **Undercutter agresiv** (preț mult sub optim, stoc complet) | venit mare cu marjă mică, Δrating pozitiv, media zonei scade | MPC: răspundem parțial (preț în jurul nivelului unde Δr ≈ 0 pentru noi), nu sub costul nostru. Îi costă marja; nu poate susține fără volum de stoc ⇒ urmărim când intră în stockout. |
| 7 | **Vânzător gratis / preț aproape 0** (bug sau sabotaj) | Δrating al nostru brusc foarte negativ, venit 0 la el | **Îngheț** (preț ≥ R) pe durata anomaliei; ne protejăm ratingul; reluăm când i se termină stocul. |
| 8 | **Război de capacitate la furnizorii ieftini** (oferte mari peste prețul listat) | `usedCapacity` umplut la tick 1, contracte noastre rămase în coadă | Plafon de ofertă = prețul următorului furnizor liber; mutăm cantitatea. Aprovizionarea totală e abundentă. |
| 9 | **Blocare de capacitate** (contracte uriașe, de durată maximă, la furnizorul ieftin) | un furnizor plin pe toată durata | Ignorăm, mergem la următorul. Îi costă: surplusul îi este aruncat. |
| 10 | **„Crush then harvest”** (coboară prețul, apoi îl urcă) | prețul estimat oscilează | Nu panicăm: banda de toleranță absoarbe diferențe mici; în faza lui de recoltare, rămânem ușor sub ⇒ ne recuperăm. |
| 11 | **Copiatul prețului nostru** (follower) | prețul lor urmărește al nostru cu întârziere | Exploatabil: liderul stabilește nivelul; ținem un nivel apropiat de optim, nu începem un război. |
| 12 | **Dump la final** (vânzare ieftină a stocului) | ultimele tick-uri, media scade | Ratingul nu mai contează la final ⇒ ignorăm. |
| 13 | **Rival „stins”** (preț ≥ R, ocupă cota fără să vândă) | rating constant, venit 0 | Nu putem face nimic direct; el pierde bani, noi doar o cotă mică. |
| 14 | **Echipe care nu se conectează / DNS** | absente din lobby, fără oferte | Magazinele lor rămân nevândute ⇒ zone mai bune; bugetul nostru de licitație poate fi mai mic. |
| 14b | **Echipe competente care țintesc și ele zonele complete** | ofertă mare pe primul magazin dintr-o zonă de duopol | Dacă perechea o ia un rival, magazinul rămas își pierde bonusul pentru noi, dar devine foarte valoros pentru el ⇒ nu ne batem peste valoarea de bază; dacă noi avem primul magazin, ne așteptăm la ofertă mare pe pereche și o includem în buget. |
| 14c | **Cooperare tacită la preț** (toți țin prețul mare, în banda de +8%) | media zonei stabilă lângă optim | Cooperăm condiționat (tit-for-tat): ținem prețul cât timp media nu scade; dacă cineva face undercut susținut, răspundem. Prețurile stabile aduc 1.3–2.2× față de un război de preț. |
| 15 | **Overload intenționat al serverului** de către alții | latențe mari | Marjă de snipe adaptivă, timeouts, request-uri esențiale prioritare. |

---

## 12. Vulnerabilitățile noastre și cum le închidem („proofing”)

| Vulnerabilitate | Contra-măsură implementată |
|---|---|
| Ratăm o rundă de licitație (deconectare, snipe întârziat) | marjă adaptivă, test de latență înainte de start, reconectare rapidă |
| Rămânem cu 0–1 magazine | urgență la final, buget împărțit, plasă de siguranță |
| Rămânem fără cash după licitație | rezervă de capital calculată, nu procent fix |
| Fereastra de la tick 0 ratată | OpeningBook precalculat, trimis la CLOSED-ul ultimei runde |
| Stockout la tick 1 | preț ≥ R setat încă din AUCTION |
| Contract blocat în coadă | contracte mai mici, pe mai mulți furnizori, cu verificare `liber_s` |
| Overflow (plătim stoc aruncat) | verificare `stoc + aport ≤ S_i` la fiecare tick, scara de contracte ajustabilă |
| Estimare greșită a lui `k`/`d` | calibrare online + limite de siguranță (prețul nu iese din [1.2·u, 0.9·R̂]) |
| Rival care ne prăbușește ratingul prin preț | regimul de apărare / îngheț, simulat |
| Necunoașterea lui `P` | sondaj la tick 0 + interval; final planificat pe cazul cel mai târziu |
| Dubla comandă după timeout | reconciliere din `contracts` înainte de retrimitere |
| Stream furat de consolă | regulă operațională + alertă la `stream replaced` |
| Bug în strategie avansată | **fallback** pe o strategie simplă robustă (MPC dezactivabil dintr-un flag) |

---

## 13. Testare și calibrare

1. **Validarea simulatorului**: meci pe server local cu log complet ⇒ re-rulăm în simulator ⇒ identic.
2. **Turneu offline**: botul nostru vs. mix de arhetipuri, pe 50+ hărți generate, cu `P ∈ {200, 500, 1000}`, `k ∈ {2, 3, 4}`, `d ∈ {1.2, 1.5, 1.8}`. Metrică: scor mediu + percentila 10 (robustețe).
2b. **Self-play**: în finală rivalii sunt boții altor echipe, pe care nu-i putem testa înainte. Rulăm botul nostru contra unor copii ale lui cu parametri diferiți (mai agresiv / mai cooperant / alt buget de licitație). Strategia trebuie să câștige și contra propriei copii, nu doar contra botului de referință.
3. **Ablații**: fără MPC (preț fix), fără ladder, fără snipe ⇒ cât aduce fiecare componentă (util și pentru pitch).
4. **Teste end-to-end pe serverul local** cu 8–20 boți reali (latență reală, rate limits, reconectări provocate: kill la stream, restart al botului în mijlocul jocului).
5. **Teste de haos**: tăiem rețeaua 10 s, server repornit (GAME_RESET), răspunsuri 429/500, ceas local decalat cu ±2 s.
6. **KPI urmăriți per meci**: magazine câștigate și preț plătit vs. valoare, % tick-uri cu stockout, unități aruncate, cost mediu/unitate, rating mediu, cotă medie de clienți, scor final.

---

## 14. Runbook pentru duminică

**Înainte de prima rundă**
- Pull pe ultima versiune a serverului; rulăm un meci local complet cu botul final.
- Configurăm URL + cheie; `GET /teams/me` OK; deschidem stream-ul; verificăm `lobbyTeams`.
- Măsurăm RTT spre server (p50/p95) și decalajul ceasului.
- Laptop la priză, fără sleep/update, logging pornit, al doilea laptop pentru monitorizare read-only.

**În rundă**
- Nimeni nu intervine manual (botul e autonom), dar avem un kill switch și fallback.
- Urmărim: magazinele câștigate, contractele active la tick 1, stockout-uri, ratingurile.

**Între runde**
- Analizăm logurile: ce arhetipuri au rivalii (cine snipe-uiește, cine face undercut), prețurile de închidere la licitație, marja de snipe.
- Ajustăm doar parametri (marjă de snipe, agresivitate, prag de urgență), nu rescriem logica.
- Reconectăm botul la noul lobby; verificăm resetul complet al stării.

---

## 15. Prioritizare (ordinea de implementare)

| Prioritate | Livrabil | Rezultat |
|---|---|---|
| **P0** | Client REST + SSE robust, WorldState, meci complet cu strategie simplă (licitație rezonabilă, 2 magazine, contracte la cel mai ieftin furnizor, preț fix ~p*, îngheț la start) | Un bot care nu pierde nimic stupid |
| **P0** | Simulator fidel + validare pe log real | Baza tuturor optimizărilor |
| **P1** | OpeningBook + sondaj de durată + ladder de contracte + final de joc | Cost minim, zero overflow/stockout |
| **P1** | Snipe sincronizat + evaluarea magazinelor + buget dinamic | Magazine mai bune, mai ieftin |
| **P1** | Calibrare `R`, `d`; estimarea mediei zonei | Prețuri corecte pe orice configurație |
| **P2** | PricingEngine MPC + regimuri + apărare | Dominația de rating |
| **P2** | RivalModel + intelligence din clasament | Contra-strategii adaptive |
| **P3** | Generator de hărți, turneu offline, ablații, dashboard | Tuning și material pentru pitch |

---

## 16. Stadiul implementării și rezultatele tuning-ului

Implementat în `../spicebot/` (vezi README-ul de acolo): toate modulele din §2, simulatorul fidel (validat pe date reale: 184/226 de prognoze exacte), harness de meciuri și turnee.

| Rundă de tuning | Format | Concluzie |
|---|---|---|
| 1 | 8 echipe, 150 de tick-uri, 4 meciuri | reacție mică la rivali și orizont lung câștigă |
| Simulare offline | o zonă, 500 de tick-uri | MPC până la finalul jocului: +6…25% față de orizontul 60 |
| 2 | 12 echipe (raportul din finală), 300 de tick-uri, 6 meciuri | 55% din buget pe primul magazin bate 70% când magazinele sunt disputate |
| 3 | 12 echipe, 300 de tick-uri, 6 meciuri × 2 copii | MPC care ține cont de stocul real: cea mai bună variantă (1,09) |

Diferențele dintre variante (±10%) sunt de același ordin cu zgomotul dat de licitație. Decisive sunt mecanismele robuste: zero overflow, aprovizionare continuă, preț calculat pe tot orizontul. Reglajele fine contează mai puțin.

Teste de robustețe (2 hărți generate de 40 de magazine, 20 de echipe, tick de 2 s):

| Test | Rezultat |
|---|---|
| Al doilea stream cu cheia noastră (Player Console) | reconectare în același tick, 0 decizii ratate |
| Bot oprit forțat și repornit în mijlocul jocului | reluare la tick-ul 85, prețuri păstrate, fără a doua deschidere |
| Risipă la magazine limitate de raft | corectată prin anulare economică: −60% |
| Oferte de licitație ajunse după termen | 9% → 1% (marjă 260 ms) |

Contra-strategii la licitație (turneu cu 20 de echipe pe o hartă de 40, contra a 10 boți care sortează după raft + populație și ofertează în ultima clipă): toate împreună dau **+23%** față de configurația anterioară (câștig în 5 din 6 meciuri) și sunt pornite implicit. Cel mai bun sorter simplu a ieșit totuși peste noi (645k vs 566k, ~1,6 erori standard), deci evaluarea outposturilor trebuie revizuită: împărțirea egală a clienților și ignorarea raftului.

Suite de robustețe (hărți și setări de joc intenționat diferite):
- aprovizionarea care ține cont de coada furnizorilor reduce golurile reale de stoc de la 17% la 7%;
- evaluarea v2 (cotă cu exponent 0,5 + plafon de raft) dă cea mai bună medie (+6%); ambele sunt pornite;
- tot suitele au găsit și corectat trei probleme: rezerva de cash dependentă de prețuri, lipsa siguranței anti-zero outposturi și o capcană de cash în aprovizionare.

Rămase deschise:
- din 156 de jocuri analizate, ce outposturi câștigăm explică cea mai mare parte din diferențe, iar estimarea noastră de valoare se corelează doar 0,16 cu rezultatul real. Următorul pas: evaluare învățată din date, garanția celui de-al doilea outpost, clasament contra tuturor versiunilor;
- latența reală a rețelei de concurs pentru oferta din ultima clipă (de măsurat duminică dimineață).

Runbook-ul pentru duminică (§14) se completează cu:
- șterge `spicebot/memory/` înainte de prima rundă;
- lasă botul pornit între runde ca să păstreze ce a învățat (memoria se păstrează și după restart).
