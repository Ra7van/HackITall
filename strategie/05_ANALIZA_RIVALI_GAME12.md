# Analiza rivalilor — meciul 12 („Game 4 - Standard 24”, 5 dec 2026, fără noi)

Sursă: dump-ul complet al serverului (toate ofertele, schimbările de preț, contractele și vânzările), 12 echipe, 24 de outposturi, max 2/echipă, runde de 10 s, tick de 2 s, 500 de tick-uri. Setări implicite: `demandPerCustomer` 1,5, `k` 3 ⇒ R ≈ 3 × 23,1 ≈ 69; cel mai ieftin furnizor 18 ⇒ optimul static (R + c)/2 ≈ 44.

Scripturile de analiză nu sunt în repo (au rulat pe arhivă); boții care imită stilurile sunt în `spicebot/tools/rivals.py`.

## 1. Clasament și ce l-a decis

| # | Echipă | Scor | Outposturi | Preț plătit | Observație |
|---|---|---|---|---|---|
| 1 | Andrei 3 | 3,22M | **1** (Ginger Trading Post, 2 zone, pop 980) | 85 459 | 186 k unități vândute la ~36, serviciu 100% |
| 2 | Diana 1 | 3,07M | 2 (unul cu 2 zone) | 78 479 | rating 5 de la ~tick 400, preț urcat la 44 |
| 3 | Moto 2 | 2,41M | 2 | 85 453 | rating blocat la ~3 în zona lui Andrei 3 |
| 4 | Wildcard 2 | 2,36M | 2 (unul cu 2 zone) | 75 819 | același stil ca Diana |
| 9 | Yolooo 1 | 1,18M | 2 (1 zonă, mici) | **12 000** | preț fix 31 tot jocul, rating 5 |
| 11 | EduardNita 1 (ph0en1x) | 0,20M | 2 | 8 410 | 8 unități/tick ⇒ 43% serviciu, rating 0,7 |

**Câștigătorul a avut un singur outpost.** Ce a contat:
- outpost cu 2 zone, iar concurenții din zonele lui erau slabi: Moto 2 cu rating ~3 și EduardNita cu stoc lipsă;
- serviciu 100% tot jocul și un preț stabil, ușor sub media zonei (34 → 39).

Un outpost bun cu concurență slabă bate două outposturi medii.

## 2. Licitația

- Outposturile cu **2 zone** (pop 910–1160) s-au dus pe **55–85 k** (55–85% din cash-ul inițial). Cele cu **1 zonă** au mers pe 3–12 k. **5 din 24 n-au primit nicio ofertă.**
- Raportul venit/preț e uriaș la outposturile ieftine: Yolooo a plătit 6 k pe fiecare și a scos ~1,58M venit din fiecare. Concluzia: nu rămânem niciodată cu un singur outpost când există unele cu 1 zonă aproape gratis.
- **Auto-concurență:** Andrei 1/2/3 (aceeași echipă) au licitat unul împotriva celuilalt. Highdune a urcat de la 50 la 55 888 doar între Andrei 2 și Andrei 3, iar Ginger a ajuns la 85 459.

### Stiluri de licitare

| Stil | Echipe | Când ofertează | Cât |
|---|---|---|---|
| **Escaladare** | Andrei 1–3 | de la deschidere (9,9 s), la fiecare cooldown | +35…50% peste oferta curentă, până la 55–85% din cash, doar pe outposturile mari |
| **Procent târziu** | Diana 1–2 | ultimele ~1,5 s | +3…6% peste oferta curentă, repetat; plafon ~65% pe 2 zone, ~10% pe 1 zonă |
| **Salt târziu** | Wildcard 2 | ultimele 0,4–1,5 s | sare direct la valoarea lui (de ex. 26 863 → 65 815) |
| **Increment + snipe** | Moto 1–2 | ~3 s: ofertă curentă + 160/800; apoi snipe la **70 ms** | snipe +1,3% (Moto 2) sau direct plafonul (Moto 1: 18 310 → 64 351) |
| **Pași ficși** | Yolooo 1 | 4–9 s înainte de final | 6 000, apoi +6 000 până la ~21 000 |
| **O singură ofertă** | ioan 1 | ~4,5 s înainte de final | valoarea lui (1,5 k…44 k) sau oferta curentă + puțin |
| **Ofertă la deschidere** | EduardNita 1 | 9,8 s | sume mici (3–9 k) |

**Concluzii pentru noi:**
- În afară de Moto 2 (70 ms) și Wildcard 2 (360 ms), nimeni nu ofertează în ultimele ~300 ms. Snipe-ul nostru bate aproape pe toată lumea, dar doar dacă plafonul nostru e mai mare decât oferta lor.
- Licitațiile pentru cele câteva outposturi cu 2 zone sunt un război al plafoanelor (60–85%). Cine plătește 85 k mai are doar ~15 k pentru stoc la început.

## 3. Prețuri și rating

| Stil | Echipe | Preț (raportat la R ≈ 69) | Rating |
|---|---|---|---|
| **Urcare lentă** | Andrei | 34 → 39 (0,49 R → 0,56 R), crește pe măsură ce urcă ratingul | 3,1 → 5,0 la final |
| **Cățărare apoi recoltare** | Diana, Wildcard | **28–30 (0,42 R) până ratingul ajunge la 5**, apoi urcă la 44 (= optimul static) | 5,0 de la tick ~280–400 |
| **Preț fix** | Yolooo | 31 (0,45 R) tot jocul | 5,0 de la ~tick 420 |
| **Constant mai sus** | Moto | 38–43 (0,56–0,6 R) | rămâne la ~3 (prea scump față de media zonei) |
| **Ieftin fără stoc** | ioan, EduardNita | 28–40 | se prăbușește (1,8 / 0,7) din cauza lipsei de stoc |

Aproape toate echipele bune ajung la rating 5 până la tick 300–400. Ratingul e o cursă pe care o câștigă toți până la urmă, așa că ce contează e:
1. cota din zonă în prima jumătate a jocului (cine urcă primul);
2. marja din a doua jumătate (prețul la rating 5).

Diana face exact asta: prețul jos cât timp ratingul urcă, apoi crește spre 44 fără să piardă ratingul.

## 4. Aprovizionare

- Echipele bune folosesc contracte de **durată maximă (50)** la cel mai ieftin furnizor. Multe le **anulează la vârsta 49** (Andrei, Diana, Wildcard): din contractul de 50 de tick-uri mai rămâne cel mult un tick de livrat, deci penalizarea e mică.
- Moto 2 folosește contracte de 20 de tick-uri, una după alta (961 de contracte!), și ține ~350 de unități pe raft din 610: mult stoc imobilizat.
- Toate echipele din top au **serviciu 100%**. Cele de jos au lipsă de stoc ⇒ ratingul se prăbușește ⇒ cota scade ⇒ cercul vicios.

## 5. Boții care imită aceste stiluri

`spicebot/tools/rivals.py`, câte un mod pe stil:
- `escalator`, `climber`, `fixed`, `sniper`, `valuer`.
- Prețurile sunt fracțiuni din R și ofertele fracțiuni din cash-ul inițial, deci boții se adaptează la orice hartă.
- Sunt versiuni **bune** ale stilurilor: aprovizionarea e dimensionată după cerere cu modelul nostru, verifică dacă furnizorul mai are capacitate și anulează contractele blocate în coadă.

Rulare într-un meci local: `python tools/match.py ... --players spice:alpha rival-escalator:beta rival-climber:gamma ...`. Parametrii se pot schimba cu `rival-climber@params.json`.

## 6. Simulare: botul nostru (main, configurația safe_new) contra acestor stiluri

_Rezultatele se completează după turneul `rv1`._
