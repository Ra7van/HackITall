# Meciul 15 („Game 5 - Standard 26”, 5 dec 2026): de ce am căzut de pe 2–3 pe 7 și 9

**Echipe:** noi = **Ra7van 1 (Razvan_Nord) → locul 9, 1,54M** și **Ra7van 2 (Razvan_Sud) → locul 7, 1,71M**. Câștigător: Diana 1, 2,54M.

**Setări:** 13 echipe, 26 de outposturi (max 2/echipă), runde de 10 s, tick de 2 s, 500 de tick-uri, setări implicite (R ≈ 3 × 22,6 ≈ 68).

**Surse:** dump-ul serverului și logurile botului nostru (`Ra7van_1/2_20261205-215255.jsonl` + `.events.jsonl`). Secțiunea 3.4 conține ce au arătat logurile; unde contrazic ipotezele inițiale din dump, am corectat textul.

## 1. Pe scurt

| | Bine | Prost |
|---|---|---|
| **Aprovizionare** | cel mai mic cost/unitate din tier (21,0), serviciu 100%, ~4% risipă, zero anulări, deschidere la tick 0 | — |
| **Licitație** | — | **în 2 din 3 runde oferta planificată nici n-a plecat** (ceasul serverului are un dinte de fierăstrău, §3.4); **oferim mereu tot plafonul** (~79k plătiți în plus); plafoane sub prețul outposturilor cu 2 zone; ambii boți în aceeași zonă |
| **Prețuri** | stabile, aproape de media zonei, fără erori | nu am investit în rating în zonele disputate (rating max 4,5, ceilalți 5,0); la final, preț peste medie cu rating mai mic ⇒ am pierdut cotă |

**Cauza principală a căderii:** venitul nostru pe tick a rămas plat (~3,4k/tick tot jocul). La câștigători a crescut de la ~3,6k la ~6,5k/tick. Ei au avut outposturi cu populație de două ori mai mare și au ajuns la rating 5 până la tick ~300–400.

Startul bun (locul 2–4 până la tick 150) a venit din aprovizionarea bună și din faptul că ceilalți plătiseră mai mult la licitație. Nu a fost un avantaj care să țină.

## 2. Clasamentul în timp

| Echipă | t25 | t100 | t200 | t300 | t400 | t500 | Venit/tick t100→200 | t400→500 |
|---|---|---|---|---|---|---|---|---|
| Diana 1 | 7 | 5 | 3 | 2 | 1 | **1** | 4,4k | 6,3k |
| Andrei 2 | 6 | 1 | 1 | 1 | 2 | **2** | 4,6k | 5,4k |
| Diana 2 | 5 | 10 | 7 | 5 | 5 | **3** | 3,2k | 6,3k |
| Wildcard 1 | 13 | 12 | 12 | 10 | 9 | **8** | 2,7k | 4,8k |
| **Ra7van 2** | 2 | 3 | 4 | 6 | 7 | **7** | 3,3k | 3,7k |
| **Ra7van 1** | 10 | 6 | 6 | 8 | 8 | **9** | 3,0k | 3,5k |

Wildcard 1 a dat tot cash-ul pe licitație (99,6k) și a început de pe 13. A ajuns totuși peste Ra7van 1, pentru că avea un outpost cu 2 zone.

## 3. Licitația

### 3.1 Ce am cumpărat

| Bot | Outpost | Zone (populație) | Plătit | A doua cea mai mare ofertă | Plătit în plus |
|---|---|---|---|---|---|
| Ra7van 2 | Goldsand Supply Counter | Ochre Basin (650) | 37 172 | 25 094 | ~12k |
| Ra7van 2 | Cinder Outfitter | Dusk Dunes (540) | 14 888 | **nicio ofertă** | ~15k |
| Ra7van 1 | Blackglass Trading Post | Hollow Reach (540) | 9 184 | 9 183 | 0 |
| Ra7van 1 | Duneshade Night Market | **Ochre Basin (650)** | **55 816** | **4 042** | **~52k** |

- **Cei doi boți ai noștri au cumpărat în aceeași zonă** (Ochre Basin, 650 de locuitori), împărțită cu încă două echipe (Moto 1, Andrei 1). Am dat 93k pentru două outposturi care își fură clienții unul altuia. La competiție avem o singură echipă, deci problema nu se repetă duminică, dar a tras în jos rezultatul de aici.
- **Ce s-a întâmplat la Duneshade (confirmat în loguri):** `auction_plan` r140: `cap = free = 55 816`, `pred_rival = 69 000`. Predicția rivalului e **aceeași pentru orice outpost** (69 000 sau 72 691 în toate rundele, adică ~70% din cash-ul de start), deci e mereu peste plafon, iar regula „rival + 1, dar cel mult plafonul” dă **mereu tot plafonul**. Plafonul era chiar tot cash-ul liber, așa că am dat tot.
- **Goldsand:** ambii boți au avut plafon 37 172 și au oferit exact asta. Ra7van 2 a ajuns primul; Ra7van 1 a primit `BID_TOO_LOW` la aceeași sumă.
- **Cinder:** `must=True` (al doilea outpost obligatoriu), `pred_rival = 14 887` ⇒ 14 888. Nu oferise nimeni; o ofertă de 1 ar fi câștigat.

### 3.2 Ce n-am cumpărat: outposturile cu 2 zone

Au fost 8 outposturi cu 2 zone (populație 1 120–1 350), vândute cu 44–83k. **Fiecare echipă din top 6 a avut unul. Noi niciunul.**

| Rundă | Outpost | Pop | Câștigător | Preț | Noi |
|---|---|---|---|---|---|
| 130 | Eastgate Spice Vault | 1350 | Wildcard 1 | 65 679 | n-am ofertat |
| 132 | Sunbleach Storehouse | 1240 | Andrei 2 | 78 424 | n-am ofertat |
| 138 | Creosote Provision House | 1350 | Andrei 3 | 83 070 | n-am ofertat |
| 141 | Sandfire Outfitter | 1120 | Moto 1 | 79 602 | Ra7van 1 avea deja 2; Ra7van 2 n-a ofertat |
| 144 | Duneshade Outfitter | 1280 | Moto 2 | 58 572 | Ra7van 2 n-a ofertat |
| 145 | Dustveil Outfitter | 1230 | Diana 2 | 58 773 | Ra7van 2 n-a ofertat |
| 147 | Sandgrouse Trade Depot | 1210 | Wildcard 2 | 62 875 | Ra7van 2 n-a ofertat |
| 151 | **Cedar Bazaar** | 1240 | Diana 1 | **44 469** | Ra7van 2 n-a ofertat |

- **Ra7van 1** și-a umplut cele două locuri până la runda 140, cu outposturi de 540 și 650. Cele mai multe outposturi cu 2 zone abia veneau.
- **Ra7van 2 (confirmat în loguri):** bugetul total de licitație a fost 65 000 din 100 000 (`free = 65 000` la început). După Goldsand (37 172) a rămas `free = 27 828`, iar **toate** planurile de după (rundele 138, 141, 144, 145, 147, 148, 151) au avut plafon exact 27 828. Outposturile cu 2 zone s-au vândut cu 44–83k, deci erau inaccesibile, chiar și Cedar Bazaar la 44,5k. Restul de 35k a stat neatins ca rezervă. Comparație: Diana 1 a plătit 82k în total și a câștigat; Wildcard 1 a plătit 99,6k și tot ne-a depășit.
- **Primele trei** (rundele 130, 132, 138) **nu** au fost ignorate, cum bănuiam din dump: botul le-a planificat (plafoane 56 549, 42 866, 55 816), dar prețurile finale au fost 65–83k. Plafoanele au fost prea mici, nu arbitrajul sau răbdarea.
- **Ce aduce un outpost cu 2 zone:** 2,8–4,8M venit (mediana ~4M), față de 1,6–2,0M pentru outposturile noastre cu o zonă de 540–650. Diferența de preț (20–40k) e neglijabilă pe lângă asta.

### 3.3 Momentul ofertelor

Toate ofertele noastre au ajuns la server cu **1,04–1,38 s înainte de final**: 1,38 / 1,04 / 1,07 / 1,06 / 1,13 / 1,07 s. Snipe-ul ar trebui să ajungă în ultimele ~300 ms. Cauza e în §3.4: ceasul serverului.

Am pierdut două outposturi în fața unor oferte venite după noi:
- **Lizard Night Market:** noi 27 828 la 1,06 s, EduardNita 52 219 la 0,04 s;
- **Blackglass Spice Vault:** noi 18 684 la 1,13 s, Moto 2 19 484 la 0,54 s.

Niciuna dintre explicațiile bănuite (versiune fără `clock_sync_v2`, avans blocat la 1 s) nu e adevărată: logurile arată `lead_ms = 60`, `srtt ≈ 12 ms`, iar botul credea că mai sunt `left_ms ≈ 42–47` ms când a trimis.

### 3.4 Ce au arătat logurile botului: ceasul serverului

**Ceasul serverului merge cu ~5% prea repede și e dat înapoi cu ~1,5 s la fiecare ~30 s** (3 runde). Dovezile:
- Pe laptopul nostru, ceasul de perete (`time.time`) și cel monoton au mers împreună tot meciul (diferența a stat la 300–400 ms, adică timpul de calcul al deciziei). Laptopul e în regulă.
- Tick-urile, programate de server la 2 000 ms după **ceasul lui de perete** (`SimulationEngine.startSchedulers`, `Trigger` cu `Instant`), ne-au ajuns la **~1 900 ms**, cu un gol de **~3 400 ms** la fiecare ~17 tick-uri. Media pe tot jocul: 1 999 ms.
- La deschiderea rundelor, `local − server` a făcut un dinte de fierăstrău care se repetă la fiecare 3 runde: ≈ −220 / −710 / −1 200 ms, apoi iar −220.
- Același fenomen apărea în analiza din 5 dec. Atunci l-am atribuit laptopului; de fapt e serverul (`timing.py` are încă explicația veche în docstring).

**De ce s-au pierdut oferte (reconstituit rulând `ClockSync` pe aceleași eșantioane):**
- Între două runde, decalajul scade cu ~490 ms, peste pragul de salt de 250 ms. **Fiecare eșantion resetează segmentul**, deci panta (deriva) nu e învățată niciodată (`slope = 0` tot meciul), iar botul folosește decalajul de la deschidere, vechi de 10 s.
- **Runda 1 și 2 din ciclu:** ceasul serverului câștigă ~0,5 s în timpul rundei, deci botul se trezește la **~170 ms după ce sosise deja evenimentul CLOSED**. `_snipe` vede `plan.done` și iese **fără să logheze nimic**.
- **Runda 3 din ciclu:** pasul înapoi al serverului cade înainte de final, deci oferta ajunge cu **~1–1,4 s mai devreme** decât finalul (exact ce arată dump-ul). E acceptată, dar fără avantajul snipe-ului.
- Rezultat: oferte trimise doar în rundele 134, 137, 140, 146, 149, 152 (toate „a 3-a din ciclu”).

**Outposturi pe care le-am fi luat dacă oferta pleca** (plafon planificat > prețul final):

| Rundă | Outpost | Bot | Plafonul nostru | Preț final (câștigător) |
|---|---|---|---|---|
| 135 | Sandfire Market Hall (Tamarisk Cistern) | Ra7van 1 / Ra7van 2 | 38 520 / 27 828 | 26 954 (Diana 2) |
| 136 | Mesquite Spice Vault (Hollow Reach) | Ra7van 1 | 10 237 | 9 269 (Andrei 1) |
| 139 | Mirage Waystation (Ochre Basin) | Ra7van 1 | 55 816 | 17 426 (Andrei 1) |
| 150 | Nomad Outfitter (Flint Hollow) | Ra7van 2 | 23 375 | 11 955 (Wildcard 2) |

Ra7van 1 ar fi luat Sandfire MH în runda 135 cu ~27k și n-ar mai fi ajuns să dea 55,8k pe Duneshade în runda 140. Pe lângă asta, ambii boți au planificat și pierdut fără ofertă rundele 130 și 132 (cu 2 zone), dar acolo plafoanele erau oricum sub preț.

**Reparația, verificată pe aceleași date:** resetăm segmentul doar când decalajul **sare în sus** (serverul a dat ceasul înapoi) și tratăm scăderea treptată ca derivă. Panta învățată iese −0,048…−0,055. Cu ea, în rundele 1–2 botul ar trage cu ~250–300 ms înainte de CLOSED, deci la timp, iar în runda 3 tot ar oferi (devreme, dar valid). Toate rundele planificate ar primi ofertă. Separat: `_snipe` trebuie să logheze `snipe_missed` când se trezește după închidere, ca să nu mai pierdem oferte în tăcere.

**Altele din loguri:**
- 55 de deconectări SSE pe bot, dar 500 de decizii din 500 de tick-uri, deci n-am pierdut niciun tick.
- Configurația rulată: implicită + `multizone_priority 1.0`.

## 4. Prețuri și rating

| Moment | Noi (Goldsand, Ochre Basin) | Media zonei | Diana 2 (Dustveil Outfitter) | Media zonei |
|---|---|---|---|---|
| t50 | 34, rating 3,14 | 35,1 | **30**, rating 3,20 | 31,2 |
| t150 | 36, rating 3,53 | 35,5 | **30**, rating 3,84 | 31,4 |
| t300 | 39, rating 3,95 | 37,4 | 37, rating 4,56 | 37,0 |
| t400 | 41, rating 4,19 | 40,2 | 41, rating 4,94 | 40,2 |
| t495 | **45**, rating 4,45 | 42,7 | 44, rating 5,00 | 42,5 |

- **Noi am stat la nivelul mediei zonei.** Ratingul a urcat doar din serviciul de 100% (~+0,003/tick) și n-a ajuns la 5.
- **Câștigătorii au stat 3–7% sub medie în primele ~200 de tick-uri.** Au urcat cu ~+0,005/tick, au ajuns la 5 pe la tick 300–400, apoi au ridicat prețul la 44–54 fără să piardă clienți.
- **La final am urcat la 44–45, peste media zonei, cu rating mai mic decât rivalii.** În Hollow Reach am ajuns la 60 de unități cerute pe tick, în timp ce Andrei 2, în aceeași zonă, a rămas la 39 (sub medie) și a crescut la 85.
- **De ce a contat ratingul atât de mult la noi:** Ochre Basin avea 4 outposturi, iar acolo ratingul e literalmente cota din clienți. Într-o zonă în care ești singur, ratingul nu contează deloc (`SimulationEngine.java`: clienții se împart după rating doar între outposturile cu proprietar).
- **De ce botul nu investește în rating:** optimizatorul de preț se uită înainte doar 150–400 de tick-uri și presupune că profitul ultimului tick continuă. Câștigul din rating vine târziu, așa că îl subestimează. `rating_floor` încerca să repare asta, dar e oprit pentru că a coborât prea mult prețul (43 → 29–34) în testele colegului.

## 5. Ce au făcut diferit câștigătorii

| Echipă | Outposturi (pop) | Plătit | Strategie de preț |
|---|---|---|---|
| Diana 1 (1) | Cedar Bazaar 2 zone (1240) + Dustveil Exchange (660) | 82k | 30 până la rating ~5 (t300), apoi 44–54 |
| Andrei 2 (2) | Sunbleach Storehouse 2 zone (1240) + Sunstone PH (660) | 91k | 34–39 constant, sub medie la final ⇒ cotă în creștere |
| Diana 2 (3) | Dustveil Outfitter 2 zone (1230) + Sandfire MH (690) | 86k | ca Diana 1 |
| Wildcard 1 (8, revenire de pe 13) | Eastgate 2 zone (1350) + Sunbleach MH (740) | 99,6k | a pornit fără bani, ~31–37, apoi 44 |

Tiparul: **un outpost mare** cumpărat chiar scump (44–83k), plus **rating investit devreme** în zonele disputate.

## 6. Ce să îmbunătățim (în ordinea impactului)

1. **Ceasul (bug, cel mai ieftin de reparat):** `ClockSync` să reseteze doar la salt în sus și să învețe deriva; log `snipe_missed`. Fără asta pierdem 2 din 3 runde pe orice server cu ceasul ca la acest meci. (§3.4)
2. **Oferta „rival + 1” să țină cont de calitatea outpostului:**
   - `pred_rival` e aceeași (~70% din cash) pentru orice outpost, deci oferim mereu tot plafonul; fracția învățată a rivalului trebuie scalată cu rangul outpostului;
   - dacă la momentul snipe-ului nu există oferte sau oferta maximă e mică, să nu sărim la zeci de mii (Duneshade: 55,8k contra 4k; Cinder: 14,9k contra 0).
3. **Outposturile cu 2 zone:**
   - au fost planificate, dar cu plafoane sub preț (42–57k contra 65–83k); plafonul pentru un outpost care aduce de 2× mai mult trebuie să fie mai mare;
   - rezerva de cash să nu blocheze un outpost care aduce de 2× mai mult: Ra7van 2 a ținut 35k neatinși și a avut plafon 27 828 în 7 runde la rând. Rezerva după primul outpost să fie cât costă aprovizionarea primelor ~20 de tick-uri, nu o fracție fixă.
4. **Rating în zonele disputate**, o versiune mai blândă decât `rating_floor`:
   - doar în zonele cu ≥ 2 rivali;
   - doar în prima ~40% din joc;
   - preț ~3% sub media zonei;
   - niciodată peste medie cât timp ratingul nostru e sub cel mai bun rival.
5. **(Doar pentru meciurile de antrenament)** Când rulăm mai mulți boți ai noștri, să nu intre în aceeași zonă.

## 7. Ce lipsește încă

Commit-ul exact de pe care au rulat boții (logurile au doar eticheta configurației). Fișierele `*_20261205-224515*` din arhivă sunt goale.
