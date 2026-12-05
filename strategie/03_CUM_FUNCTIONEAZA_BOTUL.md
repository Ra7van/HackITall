# Cum funcționează spicebot — explicație pentru echipă

> Rezumat al regulilor jocului (din `01_LOGICA_JOCULUI.md`, verificat pe codul serverului) și al comportamentului botului (din codul din `spicebot/spicebot/`), stare la 5 dec. 2026, după commit-ul `a42526e` (contra-strategii la licitație, teste pe hărți cu 40 de magazine).

---

## 1. Ce e `simulate()`? O copie separată a jocului, ca să vedem înainte?

Da. `model.simulate()` e o copie mică a regulilor jocului care rulează doar în procesul nostru și nu trimite nimic la server. E un motor de tip „ce-ar fi dacă”.

**Ce face:** primește magazinele dintr-o zonă (ale noastre și ale rivalilor), fiecare cu un rating, un preț și cât stoc poate vinde. Apoi joacă N tick-uri înainte cu exact formulele serverului:
- clienții se împart după rating;
- câți dintre ei cumpără la fiecare preț;
- vânzările sunt limitate de stoc;
- ratingul se actualizează din servire și preț.

La final dă profitul fiecărui magazin.

**Cine îl folosește:** doar pricing-ul (`pricing._mpc_price`), la fiecare tick, pentru fiecare magazin al nostru:
1. Alege ~16 prețuri-candidat între `cost × 1,12` și `0,9 × R` (R = prețul maxim pe care îl acceptă clienții). Adaugă prețul curent, „prețul care umple exact raftul” și prețul la care nu cumpără nimeni.
2. Pentru fiecare candidat rulează `simulate()` de acum până la finalul jocului, cel mult 400 de tick-uri. O face de două ori: o dată cu rivalii care își păstrează prețul (pondere 75%) și o dată cu rivalii care ne subcotează (pondere 25%).
3. Păstrează prețul cu profitul simulat cel mai mare. Schimbă prețul doar dacă câștigul e peste 1%.

Asta înseamnă „MPC” aici: simulezi, alegi, aplici doar primul pas, apoi refaci totul la tick-ul următor cu date noi. Contează pentru că un preț mai mic azi urcă ratingul, iar asta aduce mai mulți clienți la fiecare tick de după. Efectul se vede doar dacă te uiți înainte.

---

## 2. Hartă nouă: ce știm la început și se adaptează botul?

### Ce știm din momentul conectării (în LOBBY, înainte de licitație)
| Ce | De unde |
|---|---|
| Fiecare magazin: id, nume, ce zonă/zone deservește | `/game/state` (`zones[].storeIds`) |
| **Populația** fiecărei zone | `/game/state` |
| Capacitatea raftului fiecărui magazin | `/stores/{id}` |
| Fiecare furnizor: **preț pe unitate, capacitate pe tick**, capacitate ocupată | `/suppliers` |
| Setările licitației: cash de start, durata rundei, max. 2 magazine, oferta minimă… | `auctionSettings` |
| Cine e conectat și, mai târziu, **cash-ul** fiecărei echipe | `lobbyTeams`, `/leaderboard` |

### Ce NU știm la început (se estimează sau se măsoară în joc)
| Valoare ascunsă | Cum o aflăm |
|---|---|
| Durata jocului `P` | Un truc gratuit la tick 0 (vezi secțiunea despre stoc) |
| `k` și `d` (cât de sensibili sunt clienții la preț și cât cumpără fiecare) → R | Calculate din vânzările noastre în primele ~5 tick-uri. Până atunci presupunem valorile implicite k=3, d=1,5. |
| Durata unui tick | Măsurată din timpul dintre evenimentele de tick |
| Prețurile și stocurile rivalilor | Nu se văd niciodată. Le estimăm din schimbările lor publice de rating și din venituri. |
| Ordinea licitației | Aleatorie. Aflăm ce magazin urmează abia când i se deschide runda. |

### Se adaptează botul imediat la harta nouă?
Da. Nimic nu e scris de mână în cod. `load_world()` citește tot ce e mai sus, iar `auction.marginal_values()` evaluează magazinele direct din datele hărții:

- **Valoarea unui magazin** ≈ populația pe care o poate atinge, exprimată în „clienți”:
  `Σ peste zonele lui: populație × (1 / nr. de magazine concurente în zonă) × factor de marjă`
  - Factorul de marjă e 1,0 dacă am avea zona doar pentru noi și 0,6 dacă sunt și rivali în ea (concurența coboară prețurile).
  - Un magazin care deservește 2 zone adună două cote.
- **Bonus pentru zona completă:** dacă o zonă are doar 2 magazine și le-am putea lua pe amândouă, am avea zona întreagă doar pentru noi. Un magazin care poate completa o astfel de pereche primește un bonus de 45% din valoarea în plus (șansa să-l câștigăm și pe celălalt).
- **Se recalculează la fiecare rundă**, pe măsură ce magazinele se vând. Magazinele care urmează la licitație contează parțial ca concurenți. Cele rămase nevândute contează zero, pentru că nu primesc clienți.
- **Blocarea unui monopol:** dacă un magazin e ultimul liber dintr-o zonă în care toate celelalte magazine sunt ale **aceluiași** rival, primește un bonus (`denial_weight` = 0,3), pentru că luându-l îl împiedicăm pe rival să aibă zona doar pentru el. Clasamentul e relativ, deci și ce le luăm altora contează.
- **Rivali fără bani:** un magazin al unui rival care a rămas cu prea puțin cash pentru stoc contează ca un concurent mai slab (pondere 0,85 în loc de 1).
- **Licitez acum sau aștept?** Ordinea în care magazinele sunt scoase la licitație e aleatorie (serverul nu garantează nicio ordine), deci botul nu știe ce urmează. Compară magazinul curent cu un magazin tipic dintre cele care urmează (o percentilă din cele rămase, ajustată după câte echipe mai au nevoie de magazine). Sare peste magazin dacă valorează sub un prag față de acela:
  - pragul de bază e 0,6;
  - **la începutul licitației e mai mare** (până la 0,6 + 0,5 = 1,1), pentru că atunci toată lumea are încă tot cash-ul și magazinele sunt scumpe. Bonusul de răbdare scade liniar și dispare după ce s-au jucat 60% din runde;
  - e obligat să liciteze dacă au rămas prea puține magazine.

**Ce nu intră în evaluare:** mărimea raftului și prețurile furnizorilor. Furnizorii deservesc toate magazinele la fel, deci nu schimbă care magazin e mai bun. Nici k și d nu se știu la licitație, dar înmulțesc valoarea tuturor magazinelor la fel, deci clasamentul rămâne același.

---

## 3. Tot jocul și ce face botul la fiecare pas

### Faza 0: LOBBY
**Jocul:** echipele se conectează și pot citi harta.
**Botul:** `identify()` (află numele echipei) → `load_world()` → deschide stream-ul live de evenimente → încarcă memoria de licitație. Scrie în log o linie `world` cu numărul de magazine, zone și furnizori găsiți. Pe linia asta trebuie să ne uităm în ziua competiției.

### Faza 1: LICITAȚIA (o rundă per magazin, câte una pe rând, ~10 s fiecare)
**Regulile (din codul serverului):**
- Toată lumea pornește cu același cash `B0`.
- Trebuie să oferi mai mult decât oferta curentă. **Liderul nu își poate mări propria ofertă.** Câștigătorul plătește **propria ofertă** (licitație „first-price”).
- Termenul e fix și nu se prelungește. Serverul verifică la fiecare 250 ms dacă runda s-a terminat.
- De aceea merge snipe-ul: o ofertă care ajunge în ultimele câteva sute de ms înainte de termen nu mai poate primi răspuns, pentru că rivalii află de ea prea târziu.
- Maximum 2 magazine per echipă. **0 magazine înseamnă niciun scor în runda respectivă.**
- Prețul plătit pe un magazin e bani pierduți: se scade 1:1 din scor.

**De ce contează:** un magazin bun câștigă pe parcursul unui joc cam de 10 ori cash-ul de start (documentul estimează ~950k pe harta Default). Deci **să câștigăm 2 magazine contează mai mult decât cât plătim pe ele**.

**Botul, la fiecare rundă (`on_auction_event` → `decide` → `_snipe`):**
1. Se deschide runda → ia cash-ul fiecărei echipe din `/leaderboard` și evaluează magazinul ca mai sus.
2. **Buget:** cash liber = cash minus o rezervă păstrată pentru stocul de deschidere. Pentru primul din cele 2 magazine permite ~55% din el (mai mult dacă magazinul e clar peste medie). Pentru ultimul magazin permite tot. Un magazin mediocru (raport de valoare sub 1) primește un plafon redus proporțional, minimum 30%.
3. **Arbitraj de valoare** (`arbitrage_strength` = 0,8): botul presupune că mulți rivali judecă magazinele simplu, după **raft + populație**. Compară locul magazinului în clasamentul nostru de valoare cu locul lui în clasamentul „naiv”:
   - dacă noi îl vedem mai bun decât îl văd ceilalți → plafon mai mare (până la ×1,4), pentru că probabil îl luăm mai ieftin decât valorează;
   - dacă ceilalți îl supraevaluează → plafon mai mic (până la ×0,6), îi lăsăm pe ei să plătească prea mult.
4. **Plafon maxim:** niciodată mai mult decât poate plăti realist cel mai bogat rival eligibil, plus 1. Cu `rival_bid_model` pornit (implicit acum), „realist” = cash-ul rivalului × fracția pe care o oferă de obicei (vezi mai jos).
5. **Suma ofertei** (`smart_amount`, pornit): **cea mai mare ofertă așteptată de la un rival + 1**, dar nu peste plafon. Oferta așteptată a fiecărui rival = cash-ul lui × percentila 90 a fracțiilor observate × 1,15. Fără destule observații (sub 3) sau în rundele pe care trebuie neapărat să le câștigăm, presupunem că un rival oferă 60% din cash (`rival_prior_frac`).
6. Un fir de execuție separat doarme până la `termen − timp dus-întors − 260 ms` (corectat cu diferența de ceas față de server) și trimite oferta. Marja a fost mărită de la 180 la 260 ms după teste (ofertele care ajungeau prea târziu au scăzut de la 9% la 1%); memoria salvată poate doar s-o mărească, niciodată s-o micșoreze.
7. Dacă vede rivali care supralicitează în ultima clipă, își crește agresivitatea cu 5%. Notează și fracțiile din cash pe care le oferă rivalii (vezi mai jos).
8. Când se închide ultima rundă, pornește jocul **imediat**: niciun eveniment nu marchează trecerea, iar primul tick poate veni după 0–2 s.

#### Cum „vedem” ofertele rivalilor
Nu le vedem exact. Evenimentele de licitație conțin doar liderul curent (`currentLeader`) și oferta maximă (`currentHighBid`). Botul notează, pentru lider, fracția `oferta / cash-ul lui la deschiderea rundei` (cash-ul vine din `/leaderboard`) și păstrează ultimele 60 de valori per echipă în `memory/`. Cu aceste fracții (percentila 90 × 1,15) calculează atât plafonul, cât și suma ofertei. `rival_bid_model` e acum **pornit implicit**. Limite: vedem doar oferta care conduce, nu și ofertele pierzătoare sau cât ar fi dat un rival maxim, deci estimarea e o limită inferioară.

#### Rezultatul contra-strategiilor și ce a rămas deschis
- Testat pe o hartă cu 40 de magazine și 20 de echipe, contra a 10 boți „sortez după raft + populație și fac snipe” (`auction_mode: "sorter"`, `configs/s1..s10.json`): **+23%** față de configurația veche, 5 din 6 meciuri câștigate.
- **Deschis:** cel mai bun bot de tip „sortez simplu” a avut totuși scor mai mare decât noi (645k față de 566k, ~1,6 erori standard). Cauza probabilă: evaluarea noastră presupune clienți împărțiți egal și ignoră limita raftului.
- Botul poate și să imite un astfel de rival (`auction_mode: "sorter"`), ca să avem adversari realiști în teste.

### Faza 2: PLAYING, un tick ≈ 2 s, ~500 de tick-uri
**Ce face serverul la fiecare tick, exact în ordinea asta:**
1. **Livrări** din contractele ACTIVE. Ce depășește spațiul liber din raft **se aruncă**, deși a fost plătit.
2. **Cozile furnizorilor:** contractele QUEUED expirate mor fără rambursare. Celelalte se activează, întâi cele cu prețul oferit cel mai mare, dar doar dacă toată cantitatea încape în capacitatea liberă a furnizorului.
3. Contractele ACTIVE terminate expiră și eliberează capacitate, dar abia de la tick-ul următor.
4. **Cumpărăturile:**
   - clienții magazinului i = `populație × ratingul meu / suma ratingurilor din zonă`
   - unități dorite = `clienți × d`
   - unități cumpărate la prețul p = `dorite × (1 − p/R)`, unde `R = k × prețul mediu al furnizorilor`
   - vânzări = min(numărul acesta, stocul). Venit = p × vânzări, intră imediat în cash.
5. **Actualizarea ratingului**, două componente:
   - **Servire:** dacă ai vândut ≥80% din ce au vrut clienții, câștigi puțin (max. +0,004). Dacă ai vândut mai puțin, pierzi până la **−0,04**, de zece ori mai mult. Rămasul fără stoc costă foarte mult.
   - **Preț:** comparat cu prețul mediu al zonei, ponderat cu vânzările. Dacă ești mai ieftin câștigi până la +0,05. Dacă ești mai scump, pierderea **nu are limită inferioară**. Până la ~8% peste medie e tolerat, dacă servești 100%.
   - Ratingul rămâne între 0,5 și 5,0, deci un magazin poate avea până la 10× cota altuia.
6. **Scorul** = cash + stoc × cel mai mic preț de furnizor + valoarea de rambursare a contractelor active.
7. Se trimit actualizările: `tick` (clasamentul public), `zone-stats` (ratingurile publice), `market` și `contracts` (doar ale noastre).

**Bucla de bază:** prețul mai mic urcă ratingul, ratingul aduce mai mulți clienți și mai multe vânzări, cu condiția să nu rămânem niciodată fără stoc. Profitul pe client e maxim la ~`(R + cost)/2`. Curba e **plată** lângă vârf (±10% la preț costă doar 1–3%), deci un preț puțin sub al rivalilor ne costă puțin și ne aduce mult rating.

**Botul, la fiecare tick (`_on_tick_complete`):** așteaptă să primească și `market`, și `contracts` (sau 350 ms), apoi:
1. `est.update_after_tick`: recalculează d și R din vânzările noastre, estimează prețul mediu al zonelor din propria schimbare de rating și estimează prețurile rivalilor.
2. `refresh_suppliers`: ia capacitatea ocupată a furnizorilor.
3. `pricing.decide()` → un preț per magazin (vezi secțiunea 1), plus prognoza de unități vândute la acel preț.
4. `_set_price` trimite prețurile noi la server.
5. `supply.plan_tick(prices, forecasts)` se ocupă de stoc (secțiunea următoare).
6. Scrie o linie `decision` în log.

**Repornire în mijlocul jocului:** dacă procesul botului pornește (sau repornește după un crash) când jocul e deja la tick ≥ 2, nu mai face deschiderea. Păstrează prețurile în vigoare (pune prețul la care nu cumpără nimeni doar pe magazinele fără preț, ca să nu vândă gratis), află din nou limita de durată a contractelor și continuă cu planul normal pe tick. Testat cu `tools/chaos.py`.

Cazuri speciale la preț:
- **Fără stoc** → preț 999.999: nu cumpără nimeni, deci ratingul nu scade.
- **Primele tick-uri** → mișcă prețul cu ±6% intenționat, ca estimatorii să poată afla d și R.
- **Surplus care ar da peste raft** → coboară puțin prețul ca să vândă mai mult.
- **Ultimele 25 de tick-uri** → `_endgame_price`, lichidează stocul.

---

## 4. Cum funcționează cumpărarea de stoc

### Regulile contractelor
- Un contract = furnizor, magazin, **cantitate pe tick**, **preț oferit** (≥ prețul listat al furnizorului), **durată D**.
- **Plătești tot costul în avans**: `preț oferit × cantitate × D`.
- Pornește QUEUED (în coadă). Tick-ul de final se fixează când îl trimiți, chiar dacă stă în coadă.
- Se activează când furnizorul are loc pentru **toată** cantitatea. În coadă trece primul cel cu prețul oferit mai mare.
- **Activarea durează un tick, deci un contract de D tick-uri livrează de cel mult D−1 ori.** Fiecare tick petrecut în coadă mai taie o livrare. De aceea contractele scurte sunt scumpe pe unitate livrată efectiv:
  `cost real pe unitate = preț × D / (D−1)` → D=2: 2× prețul; D=10: 1,11×; D=50: 1,02×.
- D maxim e o fracțiune ascunsă din durata jocului (~10%, deci ~50 de tick-uri la un joc de 500).
- **Anularea** rambursează partea nefolosită minus o penalizare de 20%. Un contract încă QUEUED când ajunge la tick-ul de final rambursează **0**.
- Orice livrare peste spațiul liber din raft se aruncă.
- Per total, furnizorii au de ~2,5–3,5 ori capacitatea de care au nevoie efectiv clienții, deci stocul în general nu e rar. **Rari sunt furnizorii ieftini** (pe Default, cei mai ieftini au și cea mai mică capacitate).

### Ce face botul (`supply.py`)

**A) Sondajul pentru durata jocului (tick 0, `probe_duration`).** Cere un contract de 1 unitate pe 100.000 de tick-uri. Serverul îl respinge gratuit cu mesajul „must not exceed the limit of X ticks”. Deci D maxim = X, iar durata jocului P ∈ [10X, 10X+9]. Dacă jocul durează mai mult decât estimarea, `ensure_end_estimate` mută finalul mai încolo.

**B) Comanda de deschidere (tick 0, `opening`), trimisă cât mai repede:**
- Până ajunge primul stoc, pune prețuri atât de mari încât nu cumpără nimeni. Prima livrare vine la tick 2, iar un magazin fără stoc dar cu preț normal ar lua penalizarea de −0,04.
- Unitățile necesare pe tick pentru fiecare magazin = cererea estimată la ~90% din prețul-țintă, +8% rezervă, plafonată la mărimea raftului. Prețul-țintă folosește R implicit, pentru că R nu e încă estimat.
- Cantitatea se împarte în **3 tranșe cu durate eșalonate**: cam X, ¾X și ½X (niciodată sub ⅓X sau 6 tick-uri). Așa tranșele nu expiră toate în același tick, iar botul poate ajusta treptat.
- Fiecare tranșă pornește la **alt furnizor dintre cei mai ieftini**: orice furnizor în limita a +10% față de cel mai ieftin, pentru că la tick 0 toată lumea se înghesuie la cel mai ieftin.
- La tick 0 folosește doar 35% din capacitatea liberă a unui furnizor și adaugă +1 la prețul oferit la furnizorii aglomerați, ca să treacă în fața cozii. Nu oferă niciodată mai mult decât prețul listat al furnizorului următor.
- Dacă nu ajung banii, întâi scurtează contractele, apoi scade cantitățile, păstrând mereu 2.000 de cash de rezervă.

**C) La fiecare tick după aceea (`plan_tick`), per magazin:**
```
stoc estimat după vânzările de la tick-ul următor = stoc + livrarea următoare − vânzări prognozate
stoc rămas dorit                                  = 0,6 × cererea pe un tick (o rezervă)
livrare dorită pe tick                            = prognoza × 1,08 + (dorit − estimat) / 3
                                                    (plafonată ca livrările să nu dea peste raft)
deficit                                           = livrarea dorită − ce livrează deja contractele active la t+2
dacă deficitul ≥ max(3, 6% din cerere) → comandă deficitul
```
- Comenzile noi folosesc durata maximă permisă, până la finalul jocului. Un contract lung e cel mai ieftin pe unitate și nu trece niciodată de final.
- Alegerea furnizorului (`_choose_suppliers`): întâi cel mai ieftin. Presupune că e disponibilă de fapt doar `capacitatea liberă / 1,5`, pentru că comenzile din coadă ale rivalilor nu se văd. Adaugă +1 doar la furnizorii aglomerați.
- **Blocat în coadă (`_handle_queued`):** fiecare tick de așteptare pierde 1/D din contract, iar anularea pierde 20%. Deci așteaptă până la `20% × D` tick-uri, apoi anulează, cu excepția cazului în care furnizorul are între timp loc.
- **Depășirea raftului (`_cancel_for_overflow`):** dacă livrările ar depăși raftul cu mai mult de max(5 unități, 3% din raft) două tick-uri la rând, botul ia o **decizie economică**: pentru fiecare contract ACTIVE calculează `marfă aruncată evitată − penalizarea de 20% − costul de a recumpăra ce mai trebuia`, și îl anulează pe cel cu câștigul cel mai mare (doar dacă e pozitiv). Pe hărțile cu 40 de magazine, asta a redus risipa cu ~60%. Pricing-ul coboară și el puțin prețul ca să vândă surplusul.
- **Finalul jocului:** nu cumpără nimic ce nu poate vinde înainte de final. În ultimele 25 de tick-uri pricing-ul trece pe `_endgame_price`, care lichidează stocul. Stocul rămas la final valorează doar cât cel mai mic preț de furnizor.
- **Fără comenzi duble:** o comandă al cărei răspuns s-a pierdut poate să fi trecut totuși. `reconcile_pending` potrivește comenzile trimise cu evenimentul `contracts` înainte să comande din nou.

---

## 5. Ce e în fiecare fișier (`spicebot/spicebot/`)

| Fișier | Linii | Ce conține |
|---|---|---|
| `config.py` | 102 | `BotConfig`: toate reglajele (~60), suprascrise din JSON cu `--config` |
| `transport.py` | 178 | `RestClient` (cheie API, Retry-After la 429, măsurare RTT, `bid()`) și `SseClient` (stream live cu reconectare, pune evenimentele într-o coadă) |
| `model.py` | 224 | Formulele exacte ale serverului (`jround`, `customers_split`, `willing_units`, `allocate_stock`, `refund_value`) + `simulate()` |
| `state.py` | 263 | `World`: harta, furnizorii, contractele, istoricul pe tick-uri; actualizări din REST și din evenimente |
| `estimators.py` | 252 | Estimează `dpc`, `k` → R, media de preț a zonelor, prețurile și servirea rivalilor; `willing_for()` = vânzări prognozate la un preț |
| `auction.py` | 519 | Evaluarea magazinelor, bugetul, decizia per rundă, contra-strategiile (arbitraj, răbdare, ofertă = rival așteptat + 1, blocarea monopolului), modul „sorter”, snipe-ul sincronizat, memoria despre rivali |
| `supply.py` | 353 | Sondajul de durată, deschiderea, scara de contracte, coada, depășirea raftului, finalul |
| `pricing.py` | 252 | Îngheț fără stoc, MPC până la final, preț de final de joc, protecție la depășirea raftului |
| `bot.py` | 295 | Bucla de evenimente, fazele jocului, decizia pe tick, jocuri consecutive, repornire în mijlocul jocului, log JSONL |
| `__main__.py` | 33 | Citește argumentele (`--server --api-key --config --label`) și pornește `Bot.run()` |

Unelte (`spicebot/tools/`):
- `verify.py`: **raport de verificare** din loguri, OK / ATENȚIE / PROBLEMĂ per verificare (licitație, deschidere, decizie la fiecare tick, prognoze vs. vânzări reale, stockout, risipă, clasament); cod de ieșire 1 la orice PROBLEMĂ. Se rulează între runde.
- `match.py`: un meci local (`--map-id` pentru o hartă generată).
- `tournament.py`: compară variante de config (acum până la 20 de echipe, `--clear-memory`).
- `gen_map.py`: hărți aleatoare după regulile generatorului organizatorilor (de ex. 40 de magazine pentru 20 de echipe).
- `chaos.py`: injectează defecte (stream SSE furat, crash și repornire în mijlocul jocului).
- `analyze.py`: risipă, stockout, anulări din log.
- `archetype.py`: boți rivali simpli pentru teste.

---

## 6. Totul pe scurt

```
LOBBY:     citește harta, furnizorii, setările → evaluează magazinele din populație și concurență
LICITAȚIE: la fiecare rundă → magazinul comparat cu cele care urmează (mai pretențios la început) → buget, arbitraj, plafon
           → ofertă = cel mai bun rival așteptat + 1 → snipe cu ~260 ms înainte de termen
tick 0:    prețuri la care nu cumpără nimeni → sondaj pentru durata jocului → 3 tranșe eșalonate la furnizori ieftini
tick t:    serverul: livrări → coadă → cumpărături → rating → scor → evenimente
           botul:    estimează d, R și rivalii → simulează fiecare preț-candidat până la final → setează prețul
                     → completează contractele pentru cererea prognozată + rezervă → anulează contractele blocate sau în exces
ultimele 25: ratingul nu mai contează → lichidează stocul, nu mai cumpără
FINISHED:  reset, așteaptă harta următoare
```
