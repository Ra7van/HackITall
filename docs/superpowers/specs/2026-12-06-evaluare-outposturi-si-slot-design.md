# Evaluarea outposturilor + strategiile A și B pentru licitație (design)

Data: 6 dec 2026. Decizii luate cu Rareș în conversație; ce e marcat „alegerea mea” poate fi corectat.

## De ce

În meciurile reale (12 și 15), diferența față de câștigători a venit din **volum** (unități vândute), nu din cât am plătit la licitație sau din contracte. Fiecare echipă din top 6 la meciul 15 a avut un outpost cu 2 zone; noi niciunul. În campania locală night1, pe harta 2, rivalii au luat 94 din 112 outposturi cu 2 zone, noi 15. Cauze:
- botul își umple ambele locuri cu outposturi de 1 zonă înainte să vină cele cu 2 zone (în toate rundele cu 2 zone ratate aveam deja 2 outposturi);
- când ofertăm, plafonul e de obicei sub preț;
- formula de valoare actuală e complicată și slab legată de rezultat (0,16 față de scorul final, în 156 de meciuri locale).

O formulă simplă, cunoscută la licitație, prezice venitul real al outposturilor cu corelație **0,91 (meciul 12) / 0,90 (meciul 15)**:

> **valoare(outpost) = Σ peste zonele lui: populația zonei ÷ numărul de outposturi din zonă**

(numărând doar outposturile care au primit proprietar: 0,93, dar asta se știe abia după licitație.)

## Obiective

1. Botul evaluează outposturile cu formula de mai sus (populație pe outpost).
2. Botul ajunge să dețină un outpost cu 2 zone mult mai des.
3. Două variante de strategie, A și B, comparabile în meciuri locale rulate de Rareș.

**Non-obiective:** nu schimbăm mecanica ofertei (cât oferim la snipe, momentul snipe-ului, `amount_v2`), prețurile, aprovizionarea.
**Anti-obiective:** să terminăm licitația fără niciun outpost; să dăm tot cash-ul (Wildcard 1, meciul 15: 100% ⇒ start fără stoc).

## Constrângeri

- Maxim 2 outposturi pe echipă (setarea serverului `maxStoresPerTeam`, citită la runtime).
- Totul relativ la ce se citește în joc: populații, număr de outposturi pe zonă, cash-ul de start. Nicio valoare de hartă hardcodată.
- Comportament nou doar în spatele unor flaguri `BotConfig`, implicit oprite, până trec testele (regula din `CLAUDE.md`).
- Plafon pentru un outpost cu 2 zone: **85% din cash-ul liber** (decis). Nu 100%.

## Abordări luate în calcul

| | Ce face | Pentru | Contra |
|---|---|---|---|
| **A. Regulă de slot peste BUDGET** | Cât timp nu avem outpost cu 2 zone și mai urmează unul accesibil, cumpărăm cel mult un outpost de 1 zonă; locul 2 așteaptă. Pe cel cu 2 zone oferim până la 85%. | mică, previzibilă, pe logica BUDGET care a câștigat night1 (+14%) | ia „primul cu 2 zone”, nu compară |
| **B. Planificator de pereche** | La fiecare rundă se uită la toate outposturile rămase și alege cea mai bună pereche pe care ne-o permitem; ofertăm doar pe cele din pereche. | alege cea mai bună pereche, nu doar „unul cu 2 zone” | mai mare; depinde de estimarea prețului |
| C. Doar `multizone_priority` mai mare | prioritate mai mare pentru 2 zone | trivial | respins: în majoritatea rundelor cu 2 zone locurile erau deja pline |

Rareș a ales: **construim A și B**, apoi le compară el în meciuri locale. Înainte de ele: formula nouă de valoare.

## Ce se construiește

### Pasul 1: formula de valoare (flag `value_ppo`, implicit oprit)

- `ppo(s) = Σ_{z ∈ zone(s)} pop(z) / |outposturi(z)|`, din `/game/state` (populații și apartenență la zone).
- Când flagul e pornit, `marginal_values` folosește `ppo` în locul formulei actuale (zone completion, ponderi pe proprietari, bonus de pereche).
- **Alegerea mea:** păstrăm plafonul de raft existent (`shelf_cap_value`): un outpost nu valorează mai mult decât poate vinde raftul lui pe tick. Pe hărțile generate cu rafturi diferite contează; pe cele „Standard” nu schimbă nimic.
- **Alegerea mea:** păstrăm bonusul de blocare a monopolului (`denial_weight`), care e separat.
- **Verificare înainte de pasul 2:** aplicăm formula veche și cea nouă pe hărțile din meciurile 12 și 15 și le corelăm cu venitul real pe outpost. Formula nouă trebuie să fie cel puțin la fel de bună. Rezultatul îl arăt înainte de a construi A și B.

### Pasul 2a: strategia A (flag `keep_big_slot`, implicit oprit)

- „Outpost mare” = cu **2+ zone**. Dacă harta nu are niciunul: top ~20% după `ppo` (alegerea mea).
- Cât timp **nu deținem** un outpost mare și mai urmează unul **accesibil** (prețul așteptat ≤ 85% din cash-ul liber): cumpărăm cel mult **un** outpost obișnuit; pe al doilea îl sărim (log `auction_skip reason=keep_big_slot`).
- Pe un outpost mare: plafon până la **85% din cash-ul liber** (`big_share = 0.85`, deja existent).
- Eliberarea locului: când nu mai urmează niciun outpost mare accesibil, regula se oprește și botul cumpără un outpost obișnuit (ideal ieftin, spre final).
- Regulile existente rămân: niciodată 0 outposturi (`must`/`urgent`).
- Se construiește peste `big_store_budget` (A = `big_store_budget` + `keep_big_slot` + `value_ppo`).

### Pasul 2b: strategia B (flag `pair_planner`, implicit oprit)

- Candidați: outpostul din runda curentă + cele încă nelicitate.
- **Prețul așteptat** al fiecăruia: din rundele deja închise în licitația curentă, prețul ca fracție din cash-ul de start în funcție de percentila valorii (vecinii cei mai apropiați); înainte de suficiente runde, un prior învățat din jocurile anterioare (memoria existentă) sau implicit (alegerea mea).
- **Perechea țintă:** perechea cu valoarea totală (`ppo`) maximă, cu suma prețurilor așteptate ≤ cash-ul liber și niciun outpost peste 85% din cash-ul liber. Cu un loc deja ocupat: cel mai bun outpost rămas care încape.
- Ofertăm doar dacă outpostul curent e în perechea țintă (plafon: prețul așteptat cu o marjă, max 85% pe cel mare); altfel sărim (log `auction_skip reason=not_in_plan`). Se recalculează după fiecare rundă.
- Regulile `must`/`urgent` au prioritate (nu terminăm cu 0).

### Pasul 3: testele lui Rareș

- Configurații: `configs/strat_a.json`, `configs/strat_b.json` (ambele cu `value_ppo`; ambele cu reparația de ceas `clock_drift_v3`, care nu ține de strategie și a câștigat clar în night1).
- Meciurile: **doar A și B din partea noastră** + rivalii (rivals.py), ca să nu ne urcăm prețurile unii altora ca cei 6 boți din night1. Comanda exactă o dau după ce sunt gata.
- Rapoarte: `REPORT.md` arată acum și outposturile câștigate și supraplata (high-ul vizibil e logat la fiecare ofertă).

## Ce rămâne la latitudinea celui care construiește

- Detaliile estimatorului de preț pentru B (vecini, prior), cât timp e relativ la cash-ul de start și se învață în joc.
- Teste unitare pentru: formula `ppo`, regula de slot (sare al doilea outpost obișnuit cât timp vine unul mare; eliberează locul când nu mai vine), planificatorul (alege perechea corectă pe un caz mic; respectă 85%; `must` câștigă).
- Toate testele existente trebuie să treacă; `verify.py` fără PROBLEMA pe un meci local scurt.
