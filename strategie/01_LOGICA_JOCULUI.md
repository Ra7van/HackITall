# The Spice Rush — Schema completă a logicii de joc

> Sursa adevărului: codul serverului (`SpiceRush/game-server`, commit `82f6e7e`, 4 dec. 2026), nu doar manualul.
> Acolo unde manualul și codul diferă sau manualul tace, scrie explicit **[COD]**.
> Totul e formulat generic (simboluri), valid pentru orice hartă. Exemplele numerice sunt marcate „ex. (valori implicite)”.

---

## 0. Notații

| Simbol | Ce este | Vizibil pentru noi? |
|---|---|---|
| `P` | `playingTicks`, durata fazei PLAYING în tick-uri | **NU** direct (se poate deduce, §11) |
| `Δt` | durata unui tick (implicit 2000 ms) | NU direct; se măsoară din evenimentele `tick` |
| `B0` | cash de start (`startingBalance`) | DA — `auctionSettings.startingBalance` |
| `c_s` | prețul listat al furnizorului `s` (`pricePerUnit`) | DA — `GET /suppliers` |
| `K_s` | capacitatea furnizorului `s` / tick | DA |
| `U_s` | capacitatea ocupată de contracte ACTIVE la `s` | DA (`usedCapacity`) |
| `W` | media aritmetică a prețurilor listate ale tuturor furnizorilor din hartă | DA (calculat) |
| `c_min` | cel mai mic preț listat din hartă | DA (calculat) |
| `k` | `demandElasticityK` (implicit 3) | **NU** — se estimează (§11) |
| `R` | prețul de rezervare = `k × W` | se estimează |
| `d` | `demandPerCustomer` (implicit 1.5) | **NU** — se estimează |
| `Pop_z` | populația zonei `z` | DA |
| `r_i` | rating-ul magazinului `i` | DA pentru toate magazinele (`zone-stats`, `/game/state`) |
| `p_i` | prețul magazinului `i` | doar pentru ale noastre (vizibilitatea publică va fi `false`) |
| `S_i` | capacitatea raftului magazinului `i` | DA (`/stores/{id}`, `auction` event) |
| `D_max` | durata maximă a unui contract = `max(1, min(P, floor(P × f)))`, `f` implicit 0.1 | se află prin sondaj (§11) |
| `π%` | penalizarea la anulare (implicit 20%) | NU direct |

---

## 1. Harta cauzală (cine influențează pe cine)

```
                        ┌──────────────── LICITAȚIE (o singură dată) ───────────────┐
 B0 (cash start) ──────►│ ofertă câștigătoare (cost pur, NU intră în scor ca activ)  │
                        └───────────┬────────────────────────────────────────────────┘
                                    │ deții magazinul i (max 2/echipă)
                                    ▼
 furnizori (c_s, K_s, U_s) ──► CONTRACTE (plătite integral în avans) ──► coadă după offeredPrice
                                    │ activare dacă încape integral în K_s − U_s
                                    ▼ livrare din tick-ul următor activării, plafonată de raft
                         STOC pe raft (S_i)  ── surplusul peste raft se ARUNCĂ (plătit, fără refund)
                                    │
 Pop_z, r_i/Σr ──► CLIENȚI_i,z ──► CERERE MAX = round(clienți × d)
                                    │
 p_i, R=k·W ──────────────────────► CERERE DORITĂ = round(CERERE MAX × (1 − p_i/R))
                                    │
                                    ▼
                         VÂNZĂRI = min(cerere dorită, stoc alocat zonei) ──► VENIT = p_i × vânzări (cash)
                                    │
               ┌────────────────────┴───────────────────────┐
               ▼                                            ▼
     FULFILLMENT = vândut / dorit                PREȚ vs MEDIA ZONEI (ponderată cu vânzările reale)
               └──────────────► RATING NOU (clamp [min, max]) ◄─────┘
                                    │
                                    └──► cota de clienți din TICK-UL URMĂTOR (buclă de feedback)

 SCOR = cash + stoc × c_min + valoarea de rambursare a contractelor QUEUED/ACTIVE
```

Cele trei pârghii pe care le controlăm: **oferta la licitație**, **contractele** (furnizor, cantitate, ofertă, durată, momentul), **prețul de vânzare**. Tot restul e consecință.

---

## 2. Faze și cronologie exactă

```
LOBBY ──(organizator)──► AUCTION ──(automat, toate rundele închise)──► PLAYING ──(automat, tick = P)──► FINISHED
```

### 2.1 LOBBY
- `GET /teams/me` → echipa devine „identificată” (contează pentru DNS/DNQ). `GET /stream` → „conectată”.
- `PUT /teams/me {displayName}` doar aici.
- Se pot citi harta (`/game/state`, `/stores/{id}`, `/suppliers`) și setările licitației.
- `lobbyTeams` din `/game/state` arată cine e conectat → estimăm numărul de rivali activi.

### 2.2 AUCTION (SEQUENTIAL în finală — confirmat pe chat)
- **[COD]** La startul licitației: fiecare participant primește `B0`, ratingurile magazinelor sunt resetate la `initialRating`, capacitățile furnizorilor sunt resetate.
- Se creează câte o rundă PENDING pentru fiecare magazin din hartă; ordinea e cea a unui `Set` intern ⇒ **imprevizibilă**. Știm însă setul complet de magazine (deci câte runde mai sunt și ce magazine au rămas).
- O singură rundă OPEN la un moment dat. Durata `auctionRoundDurationSeconds` (prob. 10 s). **Deadline absolut, nu se prelungește.**
- Serverul verifică la fiecare `auctionPollIntervalMs` (implicit 250 ms): dacă `acum ≥ endTime` → închide runda și deschide imediat următoarea. Evenimentul `auction` e trimis doar când starea rundei se schimbă (o nouă ofertă, deschidere, închidere).
- ⇒ O ofertă care aterizează în ultimele ~250 ms + latență **nu mai poate primi răspuns** de la rivali (află de ea abia la următorul poll). Vezi §4.4.
- Prețurile se pot seta deja în AUCTION pentru magazinele câștigate.
- **[COD]** Nu există niciun eveniment special la trecerea AUCTION → PLAYING. Ultimul eveniment e `auction` cu `status: CLOSED` pentru ultima rundă; în aceeași tranzacție serverul trece în PLAYING (tick = 0).

### 2.3 PLAYING
- **[COD]** Scheduler-ul de tick rulează periodic de la începutul licitației și ignoră tick-urile cât timp faza nu e PLAYING ⇒ **primul tick (tick 1) vine după 0…Δt de la intrarea în PLAYING**, nu exact după Δt. Fereastra pentru contractele de la tick 0 poate fi de câteva zeci de ms. Contractele de deschidere trebuie pre-calculate și trimise instant.
- Ordinea pașilor într-un tick `t` **[COD verificat]**:
  1. `t = t + 1`
  2. **Livrări** din contractele ACTIVE la începutul tick-ului (fiecare plafonat la spațiul liber din raft, contract cu contract).
  3. **Coada**: întâi expiră contractele QUEUED cu `t ≥ endTick` (fără refund); apoi, per furnizor, contractele QUEUED rămase sunt sortate după `offeredPrice` descrescător și activate dacă `K_s − U_s ≥ quantityPerTick` (întreaga cantitate). Nu există tie-break explicit la egalitate de preț.
  4. **Expirare ACTIVE**: contractele ACTIVE cu `t ≥ endTick` expiră și eliberează capacitatea (deci capacitatea eliberată e disponibilă abia la pasul 3 al tick-ului următor).
  5. **Cumpărături** (§7).
  6. **Re-rating** (§8).
  7. **Scor** recalculat; dacă `t ≥ P` → FINISHED, clasamentul înghețat.
  8. **Broadcast**: `tick` (public, cu clasamentul: score, balance, totalRevenue pentru toate echipele), `zone-stats` (public), `market` și `contracts` (privat).
- Toate mutațiile (contracte, prețuri) sunt serializate cu tick-ul printr-un lock ⇒ un request trimis după broadcast-ul tick-ului `t` este aplicat înainte de tick-ul `t+1`, dacă ajunge la timp.

### 2.4 FINISHED
- Scorul final = scorul calculat la tick-ul `P` după cumpărături și rating. Contractele vii NU sunt anulate automat; intră în scor cu valoarea de rambursare.

---

## 3. Toți parametrii configurabili și efectul lor

| Parametru | Implicit | Ne e expus? | Efect și sensibilitate |
|---|---|---|---|
| `startingBalance` | 100 000 | DA (`auctionSettings`) | Plafonul ofertelor + capitalul de lucru inițial. |
| `auctionRoundDurationSeconds` | 10 | DA | Fereastra de licitație per magazin. |
| `auctionPollIntervalMs` | 250 | DA | Rezoluția închiderii și a broadcast-urilor → mărimea „ferestrei de snipe”. |
| `auctionBidCooldownMs` | 500 | DA | Max ~2 încercări/secundă; orice încercare admisă (chiar respinsă) consumă cooldown-ul. |
| `auctionMaxStoresPerTeam` | 2 | DA | Plafon magazine. |
| `auctionMinBid` / `auctionMaxBid` | 1 / 1 000 000 | DA | Limite ofertă. |
| `tickIntervalMs` | 2000 | NU (se măsoară) | Timpul nostru de reacție per tick. |
| `playingTicks` (`P`) | — (~500 anunțat informal) | **NU** | Orizontul: valoarea unui magazin ∝ P; planificarea finalului. |
| `maxContractDurationFraction` (`f`) | 0.1 | NU | `D_max = floor(P·f)`; contracte mai lungi = cost/unitate livrată mai mic (§5.3). |
| `contractCancelPenaltyPercent` (`π%`) | 20 | NU | Costul anulării și „discount-ul” contractelor vii în scorul final. |
| `initialRating` | 3.0 | NU direct (se vede ratingul în AUCTION) | Punctul de plecare al tuturor. |
| `minRating` / `maxRating` | 0.5 / 5.0 | NU (se observă clamparea) | Raport maxim de cotă între două magazine = max/min = 10×. |
| `demandPerCustomer` (`d`) | 1.5 (generatorul de hărți folosește 1.66) | **NU** | Scalează liniar toată cererea și deci tot profitul. |
| `demandElasticityK` (`k`) | 3 | **NU** | `R = k·W` — determină prețul optim și marja. Parametrul cel mai important de estimat. |
| `fulfillmentTarget` | 0.8 | NU | Pragul neutru de servire. |
| `fulfillmentRewardScale` | 0.02 | NU | Bonus max = (1 − 0.8) × 0.02 = **+0.004/tick**. |
| `stockoutPenaltyScale` | 0.05 | NU | Penalizare max = 0.8 × 0.05 = **−0.04/tick** (de 10× bonusul). |
| `ratingDeltaScale` | 0.05 | NU | Semnalul de preț: max **+0.05/tick**, minim **nelimitat** (poate fi −0.1, −0.3…). |
| `publicStoreVisibility` | false (confirmat) | — | Nu vedem prețuri/stocuri rivale. |
| `exposeQueuedDemand` | false | — | Nu vedem cererea din coadă la furnizori. |
| `playerSupplierAssociationsVisibility` | false | — | Nu vedem cine e la ce furnizor. |
| limite request | 1000 req/s, 100 write/s, 256 contracte vii, 5000 total | parțial | Practic nelimitant pentru un bot rezonabil. |

---

## 4. Licitația — mecanica exactă

### 4.1 Validarea unei oferte (`POST /auction/bid`)
Ordinea verificărilor **[COD]**: `amount` în `[minBid, maxBid]` (altfel 400) → runda e OPEN (409) → `acum < endTime` (409 `ROUND_EXPIRED`) → echipa e participant (403) → **echipa are < `maxStores` magazine** (409 `STORE_LIMIT_REACHED`) → `amount > highBid` (400 `BID_TOO_LOW`, mesajul conține highBid-ul curent) → nu ești deja lider (409 `ALREADY_LEADING`) → `balance ≥ amount` (400) → re-verificare deadline → acceptat.

Consecințe:
- **Liderul nu își poate mări oferta.** Dacă conduci la 30k și cineva pune 30 001 în ultimele 200 ms, ai pierdut.
- Cash-ul **nu e rezervat** de oferte; în SEQUENTIAL, singurul debit e la închiderea rundei câștigate.
- Egalitate de sumă = respinsă (deci nu există egalitate).

### 4.2 Închiderea rundei
Ofertele se parcurg de la cea mai mare la cea mai mică: prima echipă eligibilă (participant, < plafon) care își permite suma câștigă și plătește **propria ofertă** (licitație cu prima ofertă, *first-price*). Dacă nimeni nu poate plăti → magazin nevândut (rămâne fără proprietar toată runda, nu primește clienți). În SEQUENTIAL, fallback-ul aproape nu apare (nu se modifică balance-ul între ofertă și închidere).

### 4.3 Ce aflăm public în timpul licitației
- Din `auction`: magazinul, zonele lui, raftul, highBid, liderul, deadline-ul, iar la CLOSED câștigătorul (leader) și `winOutcome`.
- Din `GET /leaderboard` (oricând): **balance-ul fiecărei echipe** ⇒ știm exact cât poate oferi maxim fiecare rival și câte magazine are (din evenimentele CLOSED).
- Din `GET /game/state`: `owner` pentru fiecare magazin.

### 4.4 Fizica timpului (snipe)
- Serverul acceptă oferte până la `endTime` (ceasul serverului); închide la primul poll ≥ `endTime` (întârziere 0–250 ms).
- Un rival află de oferta noastră abia la următorul poll (≤ 250 ms) + latența lui, apoi trebuie să-și trimită oferta + latență, și să respecte propriul cooldown.
- ⇒ O ofertă care aterizează la `endTime − m` cu `m` mic (≈ 100–250 ms) este practic **ne-contrabilă**. Riscul: dacă aterizează după `endTime` → `ROUND_EXPIRED` → ratezi magazinul.
- Sincronizarea ceasului: `start_server = endsAtEpochMs − durată`; evenimentul OPEN e trimis imediat după start ⇒ `offset ≈ t_local_primire − start_server` (include latența de coborâre). Ora de trimitere: `t_send_local = endsAt + offset − RTT − marjă`.

### 4.5 Valoarea economică a unui magazin (de ce licitația e decizia cu cel mai mare impact)
Profitul pe tick la preț optim static (§7.4), cu cotă egală de rating:

```
clienți_așteptați(i) = Σ_{z ∈ zone(i)} Pop_z / n_z          (n_z = magazine deținute în zona z)
profit/tick(i)      ≈ clienți_așteptați(i) × d × (R − u)² / (4R)
valoare(i)          ≈ profit/tick(i) × (P − rampă)
```
ex. (valori implicite, harta Default, W≈21.9, R≈65.6, u=18): ~**12.9 profit / client / tick**. Un magazin cu ~150 clienți ⇒ ~1 900/tick ⇒ ~**950 000 pe 500 de tick-uri**, adică ~10× `B0`.

⇒ Diferența de calitate dintre magazine (clienți așteptați) și **numărul de magazine (1 vs 2)** contează mult mai mult decât prețul plătit la licitație. Prețul plătit contează totuși: e scăzut 1:1 din scor.

Ce face un magazin bun:
1. **Clienți așteptați mari**: populație mare împărțită la puțini concurenți; magazinele care deservesc 2 zone adună două cote.
2. **Zone de duopol** (zone cu doar 2 magazine): dacă le iei pe amândouă ⇒ **monopol** pe acea populație (fără război de preț, prețul optim pur).
3. Rivalii din zonă slabi (necunoscut la momentul ofertei, dar ajustabil pe parcurs).
4. Raftul `S_i` contează doar dacă `S_i` < cererea pe ~1–2 tick-uri (rar; livrările vin în fiecare tick).

---

## 5. Contracte de aprovizionare — mecanica exactă

### 5.1 Validare (`POST /contracts`, doar PLAYING) **[COD]**, în ordine
deții magazinul → toate valorile > 0 → `offeredPrice ≥ c_s` → `quantityPerTick ≤ K_s` (capacitatea totală, nu cea liberă!) → `durationTicks ≤ D_max` (400 cu mesajul „must not exceed the limit of X ticks”) → limitele 5000/256 (429) → `balance ≥ cost` → **debit imediat** `cost = offeredPrice × quantityPerTick × durationTicks`.
Contractul pornește QUEUED cu `submittedTick = t_curent`, `endTick = t_curent + durationTicks` (fix, nu se mută la activare).

### 5.2 Activare și livrare
- Activarea se încearcă la pasul 3 al fiecărui tick, cât timp `t < endTick`. Prioritate = `offeredPrice` descrescător, per furnizor. Un contract mare care nu încape e sărit; unul mai mic, mai ieftin, poate intra.
- Un contract ACTIVE **nu poate fi dislocat** de o ofertă mai mare. Capacitatea rămâne blocată până la `endTick` sau anulare.
- Contract trimis după tick-ul `t0` (deci `submittedTick = t0`) și activat imediat la `t0+1` ⇒ livrări la `t0+2 … t0+D` ⇒ **`D − 1` livrări**. Fiecare tick petrecut în coadă scade încă o livrare.
- Fiecare livrare: `min(q, S_i − stoc_curent)`; restul **se pierde** (plătit, nu se rambursează).

### 5.3 Costul efectiv pe unitate livrată
```
u_efectiv = offeredPrice × D / (D − 1 − tick-uri_în_coadă)        (dacă raftul nu e plin)
```
ex. la offeredPrice 18: D=2 → 36; D=5 → 22.5; D=10 → 20; D=20 → 18.9; D=50 → 18.4.
⇒ **Contractele scurte sunt foarte scumpe.** Contractele lungi blochează cash și flexibilitate, dar sunt aproape la prețul listat.

### 5.4 Anulare și valoarea de rambursare (identice; e și componenta din scor)
```
QUEUED, t < endTick :  rest = D
QUEUED, t ≥ endTick :  0
ACTIVE              :  rest = max(0, D − (t − startTick))
refund = rest × q × offeredPrice − floor(... × π%)   (clamp la [0, cost inițial])
```
Observații **[COD]**:
- Un contract QUEUED valorează `(1 − π%)` din cost până la `endTick`, apoi **0** (dacă n-a apucat să se activeze, pierzi tot).
- Pentru ACTIVE, `rest` se calculează față de `startTick`, nu față de `endTick` ⇒ un contract care a stat în coadă are o valoare de rambursare mai mare decât livrările rămase reale.
- Anularea unui ACTIVE e neutră pentru scor în acel moment (valoarea de rambursare deja era în scor), dar convertește livrările viitoare în cash cu pierderea `π%`.
- Un contract care depășește finalul jocului ⇒ partea neconsumată intră în scor doar cu `(1 − π%)` ⇒ pierdere `π% × rest × q × offeredPrice`.

### 5.5 Echilibrul global cerere–ofertă (indicii din generatorul de hărți)
Generatorul (`config/generation.json`) construiește harta astfel:
- `Σ Pop = populationPerPlayer × nr_jucători`; `Σ K_s = supplierCapacityMultiplier (1.13) × Σ Pop × d_gen`.
- ⇒ capacitatea totală ≈ 1.13 × cererea **maximă** (la preț 0). La prețuri raționale (cerere dorită ≈ 30–45% din max) oferta totală e de **~2.5–3.5× cererea** ⇒ **aprovizionarea globală nu e o resursă rară**. Rare sunt doar **furnizorii ieftini** (în Default, cei mai ieftini au și capacitatea cea mai mică).
- Prețurile furnizorilor variază ±20% în jurul unui preț de bază; 7 furnizori.
- Nicio zonă nu e monopol natural (`allowZoneMonopoly: false`), dar duopolurile sunt permise; ~79% din magazine au o zonă, ~21% au două; țintă ~4 magazine/zonă.

---

## 6. Raftul (stocul)
- Un singur stoc per magazin, comun pentru toate zonele lui.
- Raft plin ⇒ livrările se pierd. Raft gol ⇒ penalizare de rating (§8).
- Stocul la sfârșitul jocului e evaluat la `c_min` (cel mai mic preț listat din hartă, indiferent cât ai plătit tu).

---

## 7. Cumpărăturile — formulele exacte **[COD]**

Pentru fiecare zonă `z`, se iau magazinele **deținute de participanți** (cele fără proprietar sunt ignorate).

```
clienți_i,z   = round( Pop_z × r_i / Σ_{j∈z} r_j )                 (rotunjire Java: floor(x + 0.5))
pool_i,z      = round( clienți_i,z × d )
fracție_i     = max(0, 1 − p_i / R),      R = k × W                (p_i nesetat = 0 ⇒ fracție 1)
dorit_i,z     = round( pool_i,z × fracție_i )
```
- Stocul magazinului `i` se împarte între zonele lui proporțional cu `dorit_i,z` (Hamilton: părți întregi, apoi resturile cele mai mari; egalitate → zona cu id mai mic).
- `vândut_i,z = alocat_i,z`, `venit = p_i × vândut` (creditat imediat în cash).
- **Un magazin fără stoc primește oricum clienți** (îi „ocupă” degeaba) și ia penalizarea de stockout.

### 7.1 Monotonii
- Cota de clienți ∝ rating relativ. Rating 5 vs. trei rivali la 0.5 ⇒ 5/6.5 = **77%** din zonă; patru egali ⇒ 25%.
- Prețul nu schimbă câți clienți primești (doar ratingul face asta), ci câți dintre ei cumpără.
- `p ≥ R` ⇒ cerere dorită 0 ⇒ **nicio vânzare, nicio penalizare, ratingul înghețat** (vezi §8.3).

### 7.2 Profitul pe tick al unui magazin (static, rating fix)
```
profit(p) = (p − u) × round(clienți × d) × (1 − p/R)
p*_profit = (R + u) / 2          (NU R/2 — R/2 maximizează venitul, nu profitul)
fracție vândută la p* = (R − u) / (2R)
profit maxim / client / tick = d × (R − u)² / (4R)
```
ex. (valori implicite): R≈65.6, u=18 ⇒ p*≈42, ~36% din cererea maximă.
**Curba e foarte plată lângă optim**: ±10% preț ⇒ −1…−3% profit static. Deci reducerea prețului cu 5–15% „costă” foarte puțin static, dar poate aduce mult rating (§8).

---

## 8. Ratingul — formulele exacte **[COD]**

Un singur rating per magazin, actualizat o dată pe tick, după cumpărături:

```
r_nou = clamp( r + F + Pr ,  minRating, maxRating )
```

### 8.1 Componenta de servire F
```
dorit_total = Σ_z min(dorit_i,z, pool_i,z),   vândut_total = Σ_z vândut_i,z
f = vândut_total / dorit_total                                    (dacă dorit_total = 0 ⇒ F = 0)
F = (f − 0.8) × 0.02   dacă f ≥ 0.8          ∈ [0, +0.004]
F = −(0.8 − f) × 0.05  dacă f < 0.8          ∈ [−0.04, 0)
```

### 8.2 Componenta de preț Pr
Pentru fiecare zonă unde **cel puțin 2 magazine distincte au vândut** în acest tick:
```
avg_z  = Σ(p_j × vândut_j,z) / Σ vândut_j,z          (media ponderată cu VÂNZĂRILE reale, include vânzările noastre)
Pr = 0.05 × Σ_z (vândut_i,z / vândut_total_i) × (avg_z − p_i) / avg_z
```
- Dacă n-am vândut nimic ⇒ Pr = 0. Dacă suntem singurii vânzători din zonă ⇒ contribuția zonei = 0.
- **Asimetrie critică**: Pr ≤ +0.05 (când p→0), dar **nu are limită inferioară**. Dacă un rival vinde volum mare la preț foarte mic, `avg_z` scade mult și noi putem pierde −0.1…−0.4 rating pe tick.
- Media e dominată de cine vinde **volum mare**. Vânzătorul dominant are `avg ≈ prețul lui` ⇒ Pr mic pentru el, dar amplificat pentru cei mici. Un rival mic cu preț peste media noastră e pedepsit puternic.
- Vânzările la preț 0 (rival care a uitat să-și seteze prețul) intră în medie cu 0.

### 8.3 Mărimi derivate esențiale
| Mărime | Formula | ex. (implicit) |
|---|---|---|
| Bandă de toleranță (cât poți fi peste medie fără să pierzi rating, servind 100%) | `(1−target)×reward / ratingDeltaScale` | **+8%** peste media zonei |
| Viteza de urcare la `x`% sub medie | `0.004 + 0.05·x` | 10% sub ⇒ +0.009/tick ⇒ 3→5 în ~220 tick-uri; 20% sub ⇒ ~140 |
| Viteza de cădere fără stoc | până la −0.04/tick | 3 → 0.5 în ~62 tick-uri |
| „Înghețarea” ratingului | prețul ≥ R ⇒ dorit 0 ⇒ F=0, Pr=0 | folositor când nu ai stoc sau zona e „otrăvită” |
| Raport maxim de cotă | max/min | 10× |

### 8.4 Ce arată simulările (model fidel al formulelor, zonă cu 4 magazine, 500 tick-uri, ex. valori implicite)
| Scenariu | Rezultat |
|---|---|
| Noi vs 3 rivali ficși la p*≈42, toți cu stoc complet | Cel mai bun preț constant pentru noi ≈ **30–34** (nu 42!): rivalii cad la 0.5, noi luăm ~77% din zonă. Profit +40% vs. a juca p*. |
| Noi vs 1 rival agresiv la 30 cu stoc complet | Optimul nostru ≈ 34 (nu poți ignora un vânzător de volum ieftin). |
| Noi vs 3 boți „naivi” (preț ~26, 10 u/tick) | Rivalii se prăbușesc singuri prin stockout; optimul nostru ≈ 38. |
| Un rival vinde gratis 20 de tick-uri | „Stingerea” (preț ≥ R) pe durata anomaliei bate rămânerea în piață (+14% profit total). |
| Noi ridicăm prețul după ce rivalii au căzut | Rivalii (rămași sub noi) urcă la loc ⇒ strategia „zdrobește apoi recoltează” trebuie dozată, nu binară. |

**Concluzie de bază**: ratingul este multiplicatorul principal al profitului, prețul relativ este pârghia principală a ratingului, iar curba de profit e plată lângă optim ⇒ undercut moderat + servire 100% domină, în limitele marjei.

---

## 9. Scorul

```
scor = cash + Σ_magazine stoc × c_min + Σ_contracte QUEUED/ACTIVE refund(t_curent)
```
- Prețul plătit pe magazine = cheltuială pierdută (magazinul nu are valoare de revânzare).
- Stocul cumpărat de la un furnizor mai scump decât `c_min` pierde diferența dacă rămâne nevândut la final.
- Clasamentul competiției = **suma scorurilor absolute din cele 3 runde** (hărți diferite). Top 7 → pitch (30% din nota finală).
- DNS/DNQ: echipă fără magazin ⇒ nu poate face comerț. **Trebuie câștigat minim un magazin în fiecare rundă.**

---

## 10. Ce contează cât (clasament de sensibilitate)

| # | Factor | Ordin de mărime al impactului |
|---|---|---|
| 1 | Câte magazine deținem (0/1/2) | ×2 pe tot profitul rundei |
| 2 | Calitatea magazinelor (clienți așteptați, monopol/duopol) | ±50–150% |
| 3 | Rating relativ în zonă pe parcursul jocului | cotă 25% ↔ 77% (×3) |
| 4 | Servire continuă (zero stockout) | −0.04/tick la ratare; ratingul se reface greu |
| 5 | Nivelul prețului (lângă optim) | ±3% static, dar decide ratingul |
| 6 | Costul unitar (furnizor ieftin + durată lungă) | ~10–25% din marjă |
| 7 | Prețul plătit la licitație | 1:1 din scor (de obicei 2–10% din scorul final) |
| 8 | Finalul jocului (contracte peste final, stoc rămas, „dump”) | ~1–3% |
| 9 | Primele tick-uri (fereastra de la tick 0, rampa de capital) | ~1–3%, dar riscul de a rata startul e mare |

---

## 11. Informație: ce vedem, ce nu, ce putem deduce

| Ce vrem | Cum aflăm |
|---|---|
| `P` (durata jocului) | **Sondaj gratuit**: la tick 0, un `POST /contracts` valid cu `durationTicks = 100000` ⇒ 400 „must not exceed the limit of X ticks” (nu se taxează). `X = floor(P·f)` ⇒ cu f=0.1, `P ∈ [10X, 10X+9]`. Confirmare: FINISHED. |
| Durata tick-ului | Diferența de timp dintre evenimentele `tick`. |
| `k`, `d` (deci `R`) | Calibrare: știm exact `clienți` (ratinguri publice + populații) ⇒ `pool = round(clienți·d)`; observăm vânzările când nu suntem limitați de stoc ⇒ `dorit`. Două prețuri diferite (sau 2 magazine) ⇒ rezolvăm `d` și `R`. Pornim de la valorile implicite și corectăm. |
| Media zonei `avg_z` | Din schimbarea propriului rating: `Δr = F + Pr` ⇒ cu F calculabil, pentru un magazin cu o singură zonă `avg = p / (1 − Pr/0.05)`. Indisponibil când ratingul e clampat la 5. |
| Prețurile rivalilor | (a) Δrating public al rivalului: `Δr_j − F_j = 0.05(avg − p_j)/avg` (F_j ∈ [−0.04, 0.004] ⇒ interval); (b) `totalRevenue` public per echipă per tick ⇒ venit = `p_j × vândut_j`, cu `clienți_j` calculabil ⇒ ecuație de gradul 2 în `p_j`. |
| Achizițiile rivalilor | `Δbalance = venit − contracte + refund` ⇒ cât au cheltuit pe contracte în fiecare tick. `score − balance` = stoc×c_min + refund ⇒ stocul lor aproximativ (risc de stockout). |
| Ocuparea furnizorilor | `GET /suppliers` → `usedCapacity` (doar ACTIVE). Coada e invizibilă. |
| Banii rivalilor la licitație | `GET /leaderboard` în AUCTION ⇒ oferta maximă posibilă a fiecăruia. |

---

## 12. Capcane și cazuri-limită găsite în cod

1. **Fără preț setat = vinzi gratis.** Și vânzarea gratis îți urcă ratingul (+0.05) dar distruge media zonei pentru toți.
2. **Stockout înainte de prima livrare**: la tick 1 nu ai stoc (prima livrare e la tick 2) ⇒ dacă prețul e < R, iei −0.04. Soluție: preț ≥ R până ajunge stocul.
3. **Contract cu durata 1** nu livrează niciodată. Durata 2 livrează o dată (cost dublu/unitate).
4. **Contract rămas în coadă până la endTick** ⇒ pierdere 100%. Contract anulat din coadă ⇒ pierdere 20%.
5. **`quantityPerTick` > spațiul liber din raft** ⇒ surplusul se aruncă în fiecare tick.
6. **Capacitatea eliberată la expirare** e disponibilă abia în tick-ul următor; ofertele mai mari din coadă o iau primele.
7. **Ofertă de licitație fără cash** ⇒ respinsă la plasare; cash-ul nu e rezervat între runde.
8. **Un singur stream SSE per cheie**: deschiderea Player Console cu aceeași cheie **dă afară botul** din stream.
9. **Stream-ul expiră la 30 min**; licitația (~40 × 10 s ≈ 7 min) + joc (~500 × 2 s ≈ 17 min) + lobby pot depăși 30 min ⇒ reconectare obligatorie fără pierdere de stare.
10. **Coada SSE are 32 de evenimente**; un consumator lent este deconectat.
11. **Cerere POST cu răspuns pierdut** poate fi deja executată ⇒ reconciliere prin evenimentul `contracts` înainte de a re-trimite (altfel comanzi dublu).
12. **ID-urile `expired`/`cancelled`** sunt retrimise la reconectare ⇒ deduplicare.
13. **Evenimentul `auction` conține `storeName`, nu `storeId`** ⇒ mapare prin `/game/state`.
14. **`zones[].storeIds`** există acum în `/game/state` (update recent) ⇒ apartenența magazin–zonă vine direct.
15. **Între runde**: altă hartă, alte ID-uri, alte prețuri ⇒ reset complet al stării la `GAME_RESET` / LOBBY.
16. **Magazinele nevândute nu primesc clienți** ⇒ zonele cu magazine nevândute sunt mai profitabile pentru cei rămași.
17. Un magazin cu preț ≥ R ocupă cota de clienți fără să vândă ⇒ un rival „stins” îți fură clienți, dar nu și din medie.
