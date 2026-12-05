# Analiza meciurilor de antrenament din 5 decembrie

Sursa: cele 3 înregistrări din `recordings/` (exportul serverului gazdă). Am folosit tabelele `db/` (oferte, runde, contracte, vânzări), `stores_by_tick.csv`, `teams_by_tick.csv` și `server.log`.
Boturile noastre sunt **Razvan_Nord, _Sud, _Est, _Vest, _Centru și _Delta** (Team C 1–6). Au jucat în jocurile 2 și 3, cu 20 de echipe, 40 de outposturi și maximum 2 outposturi de echipă.
- **Jocul 2:** runde de licitație de 5 s.
- **Jocul 3:** runde de licitație de 10 s.

În jocul 1, boturile noastre (Team B) n-au licitat deloc din cauza bug-ului cu `zones[].storeIds`. Colegul l-a reparat în `4847a8f`.

> **Actualizare după logurile botului:** am analizat și logurile proprii ale boturilor (`logs/trial2`). Ele corectează mai multe afirmații de mai jos; vezi **secțiunea 6**, care are prioritate acolo unde contrazice restul.
> Cele 6 boturi **n-au fost aceeași versiune**:
> - Nord și Sud: `main`;
> - Est: CURQ;
> - Vest: V2A;
> - Centru: CUR (versiunea veche);
> - Delta: „licitație răbdătoare”.
>
> **Atenție la interpretare:** am rulat 6 boturi ale noastre în același joc. Ele s-au licitat și între ele (de exemplu runda 23 din jocul 2: Delta 20 312 contra Nord 35 750) și au împărțit aceleași zone. Duminică vom avea un singur bot, deci o parte din prețurile plătite aici sunt umflate artificial.
>
> Câteva boturi ale altora au fost stricate și nu intră în comparații: Team A 3 și A 4 (rating 0,5, preț 20) și ph0en1x 4 (Team B 4 în jocurile 2–3, cu 850 de tick-uri fără stoc).

---

## 1. Pe scurt

| | Jocul 2 | Jocul 3 |
|---|---|---|
| Cel mai bun bot al nostru | **locul 3** (Delta, 2,38M) | **locul 2** (Centru, 2,69M) |
| Media boturilor noastre | 1,92M | 1,87M |
| Media ph0en1x (fără ph0en1x 4, stricat) | 2,13M | 2,30M |
| Câștigător | ph0en1x 1: 2,55M (benchmark_ph0en1x: 2,45M) | benchmark_ph0en1x: 2,93M |

**Ce merge bine:**
- Alegem outposturi bune, și ieftin, în a doua jumătate a licitației. În jocul 2, Cactus Outfitter (al nostru) a fost al 3-lea cel mai profitabil outpost din tot jocul, Brasswork Waystation al 4-lea, iar Falcon al 6-lea.
- Marja pe unitate e mai bună decât a câștigătorilor. Bunurile ne costă ~20,5/unitate, iar pe ph0en1x ~22.
- După primele ~15 tick-uri aproape că nu mai rămânem fără stoc.

**Ce ne costă locul 1, în ordinea impactului:**
1. **Nu putem lua outposturile de top.** Plafonul de buget e 35 750 (= 55% × 65 000). Cele mai bune outposturi, cu 2 zone și peste 1 100 de locuitori, s-au vândut cu 55 000–79 000. Ele aduc net **1,6–1,9M**, față de ~0,9M cât aduce un outpost obișnuit.
2. **Rating-ul ne crește prea încet**, pentru că prețul nostru e prea mare la început. Boturile Team A ajung la rating 5 pe la tick-ul 300; noi ajungem abia pe la 450–500.
3. **Ofertele noastre ajung prea devreme.** Mediana e ~800–940 ms înainte de final, față de ~20–200 ms la ph0en1x când contează. Așa ajungem să fim depășiți în ultima clipă.
4. **Când în sfârșit licităm, plătim plafonul întreg.** În medie am plătit ~25 000 pe outpost peste a doua cea mai mare ofertă, adică ~300 000 în total pe joc pentru cele 12 outposturi.
5. **Rămânem fără stoc în primele ~10 tick-uri**, pentru că primele contracte sunt prea mici. Fiecare tick cu clienți neserviți ne scade ratingul.

---

## 2. Licitația

### 2.1 De ce nu licităm nimic la început? E de la ping?

**Nu e de la ping. E o regulă din cod, făcută intenționat.**

Dovezi din loguri:
- **Jocul 2:** în rundele 1–16, boturile noastre n-au trimis nicio ofertă. Excepție face Centru, în rundele 6 și 12. În `server.log` nu există nici măcar oferte respinse în acele runde.
- Serverul procesează o ofertă în **≤ 14 ms**, iar noi n-am primit **niciun `ROUND_EXPIRED`** în tot weekendul. Deci n-am ratat nicio ofertă din cauza întârzierii.

Cauza e regula de „răbdare” din `auction.py` (`decide()`):
- Pragul este `threshold = 0.6 + patience_bonus(0.5) × (1 − progres/0.6)`. La începutul licitației, un outpost trebuie să valoreze cu ~10% peste alternativă ca să licităm. Pragul scade abia până la 60% din licitație, adică runda 24 din 40.
- Apoi `urgent_after_progress = 0.4`: dacă nu avem niciun outpost după 40% din licitație, intrăm în modul „trebuie să câștig” și licităm plafonul întreg.

Asta se vede exact în date:
- Primele noastre câștiguri vin în **runda 17**, adică la 40% din licitație.
- De acolo licităm aproape numai **35 750**, plafonul pentru primul outpost.
- Pentru al doilea outpost licităm **29 250** = 65 000 − 35 750.

**Ce ne-a costat:**
- **Jocul 2:** rundele de la început au fost ieftine, pentru că Team A și E licitau puțin. Alții au luat:

  | Outpost | Preț plătit | Profit net |
  |---|---|---|
  | Creosote Storehouse | **2** | 0,66M |
  | Heat Haze | 1 572 | 0,57M |
  | Sage | 1 808 | 0,59M |
  | Smuggler Salt Shop | 6 447 | 0,61M |
  | Windscar | 10 591 | 0,91M |

  Noi am plătit apoi 35 750 pentru outposturi comparabile sau mai slabe: Smuggler Water Market (net 0,38M) și Eastgate (net 0,63M).
- **Jocul 3:** la început prețurile au fost mari (40 000–79 000), deci răbdarea ne-a ferit de cheltuieli.

**Concluzie:** problema nu e că avem răbdare. Problema e că regula **nu se uită la preț**. Dacă un outpost bun se vinde ieftin, ar trebui să licităm chiar și în runda 1. Acum îl sărim fără să ne uităm la oferta curentă.

### 2.2 Ar trebui să plătim mai mult pentru un outpost bun?

**Da. Asta e cea mai mare pârghie pe care o văd în date.**

**Cele mai profitabile outposturi:**

| Joc | Outpost | Zone, locuitori | Câștigător | Preț | Net |
|---|---|---|---|---|---|
| 2 | Lowmarch Provision House | 2 zone, 1 310 | benchmark_ph0en1x | 70 400 | **1,64M** |
| 2 | Basalt Market Hall | 2 zone, 1 290 | ph0en1x 1 | 36 841 | 1,57M |
| 3 | Lamplight Exchange II | 2 zone, 1 350 | benchmark_ph0en1x | 70 400 | **1,93M** |
| 3 | Mirage Water Market II | 2 zone, 1 140 | ph0en1x 5 | 64 417 | 1,74M (noi am oferit 47 450) |
| 3 | Redrock Trading Post II | 2 zone, 1 270 | ph0en1x 6 | 78 741 | 1,62M |

Un outpost cu o singură zonă, de 400–600 de locuitori, aduce de obicei 0,6–0,9M net.

Câștigătorul ambelor jocuri, benchmark_ph0en1x, a aplicat aceeași rețetă de fiecare dată:
- **~70% din bani** pe cel mai bun outpost cu 2 zone;
- apoi un outpost ieftin, rămas spre final (15 560 și 16 020);
- cei ~35 000 plătiți în plus i-au adus ~0,7–1,0M profit în plus.

**Noi nu avem cum să facem asta acum:**
- `reserve_max_frac = 0.35` ține deoparte 35 000 pentru stoc;
- `first_store_budget_share = 0.55` limitează primul outpost la 35 750;
- așa că pierdem orice outpost care trece de ~36 000–44 000.

Rezerva atât de mare vine din faptul că plătim contracte lungi în avans (~17 tick-uri). ph0en1x folosește contracte de 3 tick-uri, plătește ~7% mai mult pe unitate și are nevoie de mult mai puțini bani blocați.

**Ce propun:** când un outpost e clar în top (de exemplu primele ~10% după valoarea noastră, mai ales cele cu 2 zone), plafonul să urce spre ~70% din banii de start. Rezerva se poate micșora dacă primele contracte sunt mai scurte. E exact partea de „calitate” din planul de buget adaptiv pe care l-am aprobat deja (detalii la secțiunea 5).

### 2.3 Când intrăm într-o luptă de oferte?

**Practic niciodată.** Botul nostru face un singur snipe pe rundă. Dacă primește `BID_TOO_LOW`, mai are maximum 2 reîncercări, dar numai cât îi mai permite timpul rămas. Ofertele noastre ajung prea devreme:

| Câte ms înainte de final ajunge ultima ofertă | Mediana | Cea mai târzie ofertă |
|---|---|---|
| Noi, jocul 2 | 940 ms | 283 ms |
| ph0en1x, jocul 2 | 908 ms | **28 ms** |
| Noi, jocul 3 | 786 ms | 359 ms |
| ph0en1x, jocul 3 | 471 ms | **23 ms** |

ph0en1x își pune ofertele câștigătoare la 23–220 ms înainte de final. Oferta noastră ajunge cu ~1 s înainte, rivalul o vede (oferta cea mai mare e publică), iar liderul nu-și poate mări propria ofertă. Deci cine licitează ultimul câștigă.

**Cazurile în care am fost depășiți în ultima clipă:**

| Joc, rundă | Oferta noastră (ms înainte de final) | Oferta câștigătoare | Diferență |
|---|---|---|---|
| 2, runda 35 (Lowmarch Outfitter) | Delta 20 637 @ 1 250 | ph0en1x 3: 21 240 @ 198 | **+603** |
| 2, runda 34 (Ironwood Supply) | Delta 22 298 @ 283 | Team D: 30 859 @ 134 | +8 561 |
| 3, runda 32 (Sage Trading Post) | Centru 19 223 @ 1 138 | ph0en1x 1: 22 723 @ **69** | +3 500 |
| 3, runda 33 (Fig Storehouse) | Centru 16 879 @ 786 | ph0en1x 5: 21 583 @ 507 | +4 704 |
| 3, runda 15 (Brasswork Bazaar) | Centru 29 195 @ 755 | A 3: 29 695 @ 553 | +500 (din noroc: outpostul n-a vândut nimic) |
| 3, runda 17 (Mirage) | Nord 47 450 @ 1 158 | ph0en1x 5: 64 417 @ 222 | +16 967 (plafonul nu ne permitea) |

**De ce ajungem atât de devreme:** ora de trimitere este `final + offset − rtt_p95 − marjă (260 ms, crește până la 600 ms)`.
- Folosim **RTT-ul p95 întreg**, adică dus-întors în cel mai rău caz, plus o marjă fixă. O ofertă are nevoie doar de drumul dus.
- Faptul că n-am avut niciun `ROUND_EXPIRED` arată că ne asigurăm prea mult: avem loc de ~500–700 ms.
- N-am avut logurile botului de pe laptopul colegului, deci nu știu exact ce RTT a măsurat. Explicația se potrivește însă cu datele.

### 2.4 Cum să nu mai fim depășiți în ultima clipă?

Propunerea voastră a fost: o ofertă mai „nesimțită” la început, apoi un snipe mai riscant. Datele spun așa:

**Oferta mare la început nu ajută**, decât dacă e mai mare decât **plafonul** rivalului:
- toată lumea vede oferta cea mai mare, iar liderul nu și-o poate mări;
- o ofertă mare pusă devreme le spune rivalilor exact cât trebuie să depășească;
- ph0en1x și Team D licitează oricum în ultimele ~200 ms, peste orice ofertă de la început.

Funcționează doar ca **blocaj**: o ofertă pe care rivalul nu și-o permite. Banii rivalilor îi vedem în `/leaderboard`, iar botul deja estimează plafonul fiecăruia (`rival_max`).

**Snipe-ul mai riscant, în schimb, merită făcut:**
1. **O marjă care se învață, în locul celei fixe.** Calculul în stil TCP (SRTT + k×RTTVAR) se bazează pe drumul dus, nu pe RTT-ul p95, și crește doar după un `ROUND_EXPIRED`. Țintă: ~100–150 ms înainte de final, nu ~900.
2. **Două oferte în rundele care contează**, adică outposturi de top sau situații în care trebuie să câștigăm. Serverul impune 500 ms între două oferte ale aceleiași echipe (`bidCooldownMs`), deci:
   - prima ofertă la ~650 ms, ca să fim lider;
   - a doua, deja programată, la ~120 ms: suma cea mai mare de până atunci + 1, dacă nu mai suntem lider și dacă încape în plafon.
3. Conexiunea pentru oferte deschisă dinainte. Acum fiecare snipe deschide o conexiune HTTP nouă, ceea ce adaugă un handshake chiar în momentul critic.

Toate trei sunt deja în planul aprobat (Task 3–5) și se pot implementa acum, după push-ul colegului.

### 2.5 Plătim prea mult când câștigăm

Comparat cu cea mai mare ofertă a altei echipe (fără ofertele boturilor noastre între ele), am plătit în plus:

| Joc | În plus, pe outpost | Total |
|---|---|---|
| Jocul 2 | ~25 000 | 302 000 |
| Jocul 3 | ~21 000 | 257 000 |

Exemple: Ashfall, Cinder Trading Post și Nomad Caravan, cumpărate cu 35 750 când cel mai mare rival oferise 2 000–3 700.

**Cauza:** `smart_amount` ar trebui să liciteze „cea mai mare ofertă așteptată a unui rival + 1”. Dar până nu observă un rival, presupune că acesta oferă 0,6 × 1,15 = **69% din banii lui**. Cu toți rivalii la ~100 000, asta trece de plafon, deci oferim plafonul.

Duminică, cu un singur bot, nu ne mai licităm singuri, dar presupunerea asta rămâne. Totuși, cu atâția rivali care licitează în ultima clipă, a oferi puțin e riscant. Propun ca oferta să țină cont de rivalii care **chiar mai pot cumpăra**, de cât le permit banii și de cât de târziu au licitat până acum.

---

## 3. Faza de joc

### 3.1 La început nu cumpărăm destul stoc

Trimitem contractele la tick 0 și vindem din tick 2, la fel ca ceilalți. Dar primele contracte sunt **prea mici**: ~19–23 unități/tick fiecare. Exemplu, Falcon:
- tick 2: 60 vândute din 126 cerute;
- tick 4: 85 din 136;
- abia pe la tick-ul 8 acoperim cererea.

| Tick-urile 1–15, pe outpost | Unități nevândute | Tick-uri cu clienți neserviți |
|---|---|---|
| Noi (jocul 2) | 312 | 6,7 |
| Noi (jocul 3) | 162 | 3,8 |
| ph0en1x | 6–28 | 1,7–2,4 |
| Team A | 0–1 | 0,4–0,8 |

benchmark_ph0en1x deschide cu **156 + 69 unități/tick** încă de la tick 0, în contracte de 3 tick-uri.

Unitățile pierdute contează puțin. **Ratingul contează mult:** un tick fără stoc scade ratingul cu 0,04, iar serviciul bun îl crește cu cel mult 0,004 pe tick. Cele 6,7 tick-uri pierdute ne costă ~0,27 rating, adică ~70 de tick-uri de creștere. Asta ne ține în urmă tot jocul.

**Propunere:** primul contract să acopere cererea estimată cu o marjă de siguranță, ca boturile mai bune, chiar dacă la început dăm o mică parte din marfă la gunoi.

### 3.2 De ce ne iau în timp boturile care maximizează ratingul?

Clienții unei zone se împart între outposturi **după rating**. Ratingul se schimbă încet: din serviciu crește cu cel mult +0,004 pe tick, iar prețul sub media zonei îl mai împinge în sus. Un avans de 0,5 rating rămâne sute de tick-uri, iar avantajul se adună.

Evoluția medie (tick-urile 0–500, din 50 în 50):

| Jocul 2 | t0 | t100 | t200 | t300 | t400 | t500 |
|---|---|---|---|---|---|---|
| Rating noi | 2,99 | 3,22 | 3,51 | 3,87 | 4,32 | 4,56 |
| Rating Team A | 3,10 | 3,78 | 4,41 | 4,84 | 4,95 | 4,98 |
| Preț noi | 37,1 | 36,5 | 36,7 | 37,7 | 38,3 | 39,7 |
| Preț Team A | 39,1 | 32,6 | 34,1 | 38,2 | 40,3 | 40,7 |

**Ce face Team A:**
- la început vinde cu **30–33**, sub media zonei, deci ratingul crește repede;
- pe la tick-ul 300 atinge **5,0** (maximul);
- apoi urcă prețul la 40–42 și își păstrează clienții.

**Noi** stăm la 36–39 tot jocul. Ratingul ne crește aproape numai din serviciu.

La outposturile noastre cu 2 zone e și mai rău. Brasswork, Falcon, Stillwater Night Market și Scorpion au stat cu ratingul la **2,9–3,4 până pe la tick-ul 300**. Prețul nostru de 38–39 era cu ~8–12% peste concurenții din zonă (33–35), iar penalizarea de preț anula aproape tot câștigul din serviciu.

**Comparații directe, în zone de aceeași mărime (jocul 2):**

| Team A | Noi | Venit A față de noi |
|---|---|---|
| Lowmarch Market Hall (760 locuitori): 2,34M | Yucca Market Hall (760): 2,13M | +10% |
| Agave Salt Shop (620): 2,00M | Eastgate (620): 1,45M | +38% |
| Greystone Water Market (650): 1,99M | Ironwood Provision (650): 1,76M | +13% |
| Smuggler Salt Shop (510): 1,65M | Nomad Trade Depot (510): 1,39M | +19% |

**Atunci de ce Team A nu iese pe primul loc?** Pentru că pierde la licitație: plătește 40 000–48 000 în primele runde pe outposturi cu o singură zonă, iar două boturi ale lor sunt stricate. **benchmark_ph0en1x face ambele lucruri bine:**
- cel mai bun outpost din joc;
- preț de 30–34 la început: rating 3,6 la tick-ul 100 și 5,0 la final, cu 290–320 de unități vândute pe tick.

**De ce nu face MPC-ul nostru asta singur?** Nu putem confirma din aceste loguri, pentru că lipsesc logurile botului. Două ipoteze, de verificat:
1. **Estimăm greșit media de preț a zonei.** Prețurile celorlalți nu se văd, așa că le estimăm. Dacă estimarea iese prea mare, botul crede că 38 e „la medie”.
2. **Subestimăm cât valorează ratingul pe termen lung**, din cauza modelului de reacție a rivalilor sau a orizontului MPC.

**Test simplu:** comparăm media zonei estimată de bot (din logul `decisions`) cu cea reală din aceste înregistrări (`stores_by_tick.csv`).

---

## 4. Răspunsuri scurte la întrebări

| Întrebare | Răspuns |
|---|---|
| De ce nu licităm la început? E de la ping? | Nu e de la ping: n-avem niciun `ROUND_EXPIRED`, iar serverul răspunde în ≤14 ms. E regula de răbdare (`patience_bonus`), care dispare abia la 60% din licitație, plus `urgent_after_progress = 0.4`. Am luat outposturi numai după runda 17, cu plafonul întreg. Regula nu se uită la preț, așa că am ratat outposturi bune vândute cu 2–10 000. |
| Putem cumpăra mai mult când vedem un outpost bun? | Da, e cea mai mare pârghie. Outposturile de top (2 zone, peste 1 100 locuitori) aduc 1,6–1,9M net, față de ~0,9M. Plafonul nostru de 35 750 ne scoate din joc la ele. Câștigătorul dă ~70% din bani pe un outpost de top. |
| Când intrăm într-o luptă de oferte? | Practic niciodată. Facem un snipe care ajunge cu ~0,8–0,9 s înainte de final. Rivalii ne văd oferta și licitează peste ea la 20–200 ms înainte de final. |
| Cum să nu mai fim depășiți în ultima clipă? | O marjă învățată (țintă ~100–150 ms, nu ~900), două oferte la 500 ms distanță în rundele importante și conexiunea de licitare deschisă dinainte. |
| O ofertă „nesimțită” la început, apoi un snipe mai riscant? | Oferta mare la început nu ajută (le arată rivalilor cât să bată), decât dacă e peste ce își permite rivalul. Snipe-ul mai riscant ajută: avem ~500–700 ms rezervă nefolosită. |
| De ce ne iau boturile care maximizează ratingul? | Clienții se împart după rating. Ele vând sub media zonei la început, ajung la 5,0 până la tick-ul ~300, apoi urcă prețul. Noi stăm la 36–39, peste concurenții din zonă: la outposturile cu 2 zone ratingul a stat la ~3 timp de 300 de tick-uri. În plus, rămânem fără stoc la început. |

---

## 5. Ce propun să facem, în ordinea impactului

1. **Plafon mai mare pentru outposturile de top**, până la ~70% din banii de start, cu o rezervă mai mică. (Planul de buget adaptiv: partea de calitate și progres.)
2. **Răbdare care ține cont de preț:** licităm oricând un outpost bun care se vinde ieftin.
3. **Snipe mai târziu:** marjă învățată, a doua ofertă în rundele importante, conexiune pregătită. (Task 3–5 din plan.)
4. **Prețuri care cresc ratingul la început:** sub media zonei până la rating ~4,5–5, apoi urcăm. Mai întâi verificăm cât de bine estimăm media zonei.
5. **Primele contracte mai mari**, ca să nu rămânem fără stoc în tick-urile 2–10.
6. **O ofertă mai ieftină când rivalii care mai pot cumpăra sunt puțini sau săraci**, ca să nu mai plătim ~25 000 în plus pe outpost.

Fiecare schimbare intră în spatele unui flag din `BotConfig` și se validează cu `tools/suite.py` pe hărți variate, conform regulilor din `CLAUDE.md`.

---

## 6. Ce arată logurile botului (`logs/trial2`, Team C 1–6)

Aceste date vin din logurile boturilor noastre: deciziile de licitație, fiecare încercare de ofertă cu răspunsul serverului, deciziile de preț și stream-ul brut. Ele **corectează** câteva concluzii de mai sus.

### 6.1 De ce ajung ofertele cu ~1 s prea devreme: ceasul laptopului, nu ping-ul

- **Rețeaua era foarte bună:** RTT 22–64 ms la fiecare ofertă.
- **Toate cele 6 boturi trimiteau oferta în aceeași milisecundă**, la ~1,3 s înainte de final după ceasul local. Pe server, ofertele au ajuns între 313 și 1 300 ms înainte de final.
- **Cauza e ceasul laptopului.** Am comparat momentul în care am primit fiecare deschidere de rundă cu ora de start înregistrată de server:
  - Diferența arată ca un fierăstrău: −2, −154, −386, −608, −808, −986 ms, apoi revine la 0. Ciclul se repetă la ~25–30 s.
  - Am primit evenimente „înainte” ca serverul să le trimită, ceea ce e imposibil fără un ceas decalat.
  - Laptopul gazdei, măsurat în același fel, avea o diferență constantă de 2–8 ms. Deci problema e la ceasul laptopului nostru (Windows), care o ia înainte cu ~4% și apoi e corectat brusc.
- **De ce contează:** `server_offset()` estimează diferența dintre ceasul nostru și al serverului. Ia valoarea de la percentila 10 din ultimele 30 de măsurători, adică practic **cea mai negativă**, ~−1 000 ms. Așa trimitem oferta cu până la ~1 s prea devreme.
- **Remediu (în cod, nu în configurare):**
  - ancorăm termenul limită la deschiderea rundei curente;
  - măsurăm timpul cu `time.monotonic()`, care nu sare la corecțiile de ceas;
  - nu mai luăm minimul pe 30 de runde.

  Duminică nu știm pe ce laptop rulăm, deci trebuie făcut oricum.

### 6.2 La început am încercat să licităm, dar n-am avut destui bani

**Corectez secțiunea 2.1:** acolo am scris că în rundele 1–16 boturile n-au trimis nicio ofertă. De fapt au trimis, dar serverul înregistrează doar ofertele acceptate, iar logul lui ascunde avertismentele repetate. Exemple din jocul 2, cu Nord:

| Runda | Outpost | Plafonul nostru | Vândut cu |
|---|---|---|---|
| 3 | Ginger | 46 641 | 55 159 |
| 8 | Farwatch | 49 984 | 60 322 |
| 6, 9, 12, 13 | outposturi cu o zonă | ~32 000–34 000 | 43 000–54 000 |

Outposturile ieftine (Creosote, vândut cu 2; Sage și Heat Haze, cu ~1 600; Windscar, cu 10 591) au fost sărite. Valoarea lor relativă era 0,56–0,81, sub pragul de răbdare de 0,79–1,0. **Prețul nu intră deloc în decizie.**

Cea mai gravă greșeală se vede în jocul 2:
- Runda 17: botul intră în modul „trebuie să câștig” și cumpără outposturi slabe (valoare relativă 0,52–0,97) cu tot plafonul.
- Runda 27: vine Lowmarch Provision, cu **valoare 1,98**, cel mai bun outpost din joc. Ne mai rămăseseră doar 29 250 (s-a vândut cu 70 400).
- Runda 29: vine Basalt Market Hall, cu **valoare 2,46**. Tot 29 250 aveam (s-a vândut cu 36 841).

Botul *știa* că urmează outposturi mult mai bune, dar regula `urgent_after_progress = 0.4` l-a făcut să-și cheltuiască banii înainte.

`smart_amount` n-a funcționat deloc. Rivalul estimat a fost **69 000 la fiecare decizie**, așa că suma oferită a fost mereu egală cu plafonul.

### 6.3 Majoritatea ofertelor respinse le-am pierdut în fața propriilor boturi

| | Acceptate | Respinse: oferta mai mare era a unui bot de-al nostru | Respinse: oferta mai mare era a unui rival |
|---|---|---|---|
| Jocul 2 | 22 | **37** | 19 |
| Jocul 3 | 20 | **32** | 2 |

E un efect al faptului că am rulat 6 boturi pe același laptop, care trimiteau în aceeași milisecundă. Duminică dispare. Concluzia: **în meciurile de antrenament ar trebui să rulăm mai puține copii**, altfel ne încurcăm singuri.

### 6.4 Stocul de la început: n-a fost destul cash

Planul pentru primele contracte a fost redus la **29–73% din cât era nevoie** (`scale` = 0,29–0,73 în jocul 2) din lipsă de cash. După licitație, fiecărui bot îi rămăseseră 33 000–44 000. Imediat după, apar mesaje `order_unaffordable`, la un sold de ~2 000.

Cauza nu e calculul cererii, ci faptul că **contractele de 17 tick-uri se plătesc integral în avans**. Asta leagă direct propunerile 1 și 5: un plafon mai mare la licitație cere contracte de început mai scurte, altfel rămânem și mai repede fără stoc.

### 6.5 Rating: media zonei e estimată corect; problema e că prețul aproape nu se schimbă

- **Media zonei e estimată perfect.** Am comparat `zone_avg` din fiecare decizie cu media reală din vânzările serverului: eroarea mediană e 0,0%, pe ~13 000 de comparații. Ipoteza 1 de la secțiunea 3.2 e infirmată.
- Prețul nostru a stat la −2,5% … +2,7% față de media reală a zonei. N-am fost cu 8–12% peste medie. Media e ponderată cu vânzările și include volumul nostru mare, deci ne „trage” spre prețul nostru.
- **Problema reală:** în tick-urile 50–450, **99% din deciziile de preț au fost `mpc_hold`**, adică am păstrat prețul vechi. Prețul s-a schimbat doar de 0–9 ori pe joc.
  - Cauza e `price_change_min_gain = 0.01`: un preț nou trebuie să aducă cu 1% mai mult profit *pe tot orizontul*.
  - Profitul variază foarte puțin când prețul e aproape de optim, deci pragul ăsta nu e aproape niciodată atins.
  - Practic, algoritmul de preț e blocat.
- Orizontul a fost scurt în jocul 2: în medie 74–136 de tick-uri, din ~350–450 rămase. Pe un tick de 1 s, cele 6 boturi împărțeau procesorul aceluiași laptop. Un orizont scurt subestimează cât valorează ratingul în viitor.
- **Concluzie pentru regula de rating:** varianta „rating peste cel mai bun rival din zonă” e utilă ca *rating minim*, dar mai întâi trebuie deblocat prețul. Înainte de orice altceva, trebuie testat un prag `price_change_min_gain` mult mai mic (de exemplu 0,001) sau unul raportat la profitul pe tick.

### 6.6 Versiunile între ele

| Bot (versiune) | Jocul 2 | Jocul 3 |
|---|---|---|
| Delta („licitație răbdătoare”) | **2,38M (#3)** | 1,18M (#17) |
| Centru (CUR, vechi) | 1,79M | **2,69M (#2)** |
| Est (CURQ) | 2,00M | 2,25M |
| Sud (`main`) | 2,01M | 2,01M |
| Vest (V2A) | 1,90M | 1,68M |
| Nord (`main`) | 1,44M | 1,41M |

Nicio versiune nu câștigă constant. Ce outposturi obții la licitație domină rezultatul, așa cum spune deja `CLAUDE.md`. Două jocuri nu sunt suficiente ca să alegem o versiune.
