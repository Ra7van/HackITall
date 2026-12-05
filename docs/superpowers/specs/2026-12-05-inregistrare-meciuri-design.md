# Înregistrarea meciurilor jucate pe serverul altei echipe — design scurt

Data: 5 dec. 2026. Aprobat de echipă în conversație.

## De ce
Jucăm mai multe meciuri de antrenament pe serverul altei echipe. Vrem, pentru fiecare joc, tot ce se întâmplă: logurile noastre și tot ce putem observa despre ceilalți, ca să analizăm după meci cum joacă.

## Obiective
- Tot stream-ul primit de botul nostru, brut, cu ora primirii (licitația completă, clasamentul pe tick, ratingurile pe zone, piața și contractele noastre).
- O captură REST pe fiecare tick: `/game/state`, `/leaderboard`, `/suppliers`.
- Cu cheie de spectator (opțional): stream-ul spectatorului, prețurile tuturor magazinelor (din `/game/state`) și stocul magazinelor deținute (`/stores/{id}`).
- Un folder per joc, detectat automat, cu copia logurilor botului din acel joc și un loc pentru logurile primite de la alte echipe.

## Non-obiective / anti-obiective
- Nu deschidem un al doilea stream cu cheia noastră (ar da botul afară).
- Nu apelăm nimic din `/admin/...` (inclusiv `supplier-links`).
- Nu încărcăm serverul gazdei: request-uri puține, `Retry-After` respectat.
- Înregistrarea nu are voie să încetinească deciziile botului.

## Abordări
- **Ales:** botul scrie stream-ul brut (`--record-raw`) + un proces separat `tools/recorder.py` pentru capturi REST și stream-ul spectatorului.
- Respins: un al doilea stream cu cheia noastră (fură stream-ul botului).
- Respins: doar REST, fără stream (pierde schimbările de ofertă din timpul licitației).

## Design
1. **`--record-raw`** (implicit oprit) în `python -m spicebot`: fiecare eveniment scos din coadă în bucla principală se scrie ca `{"t": <ora primirii, s>, "event": <nume>, "data": <payload>}` în `<log_dir>/<label>_<stamp>.events.jsonl`, lângă logul obișnuit.
2. **`tools/recorder.py`**:
   - `--server`, `--api-key` (a noastră, doar REST), `--spectator-key` (opțional), `--out` (implicit `recordings/` în rădăcina repo-ului), `--bot-logs` (implicit `spicebot/logs`), `--poll-ms` (implicit 1000), `--inventory-every` (tick-uri, implicit 2).
   - Citește `/game/state` (cu cheia de spectator dacă există, altfel cu a noastră) la `poll-ms` în AUCTION/PLAYING și la 3 s în LOBBY/FINISHED.
   - Joc nou = altă pereche (`gameName`, `mapId`) sau LOBBY după FINISHED ⇒ închide folderul vechi și deschide `recordings/<host>/<YYYYmmdd-HHMMSS>_<gameName>/` cu `meta.json` (starea, setările licitației, furnizorii).
   - Captură în `snapshots.jsonl` la fiecare tick nou, la fiecare schimbare de fază și, în AUCTION, la fiecare schimbare de proprietar.
   - Cu spectator: stream-ul spectatorului în `events.jsonl` al jocului curent; stocul magazinelor deținute la fiecare `inventory-every` tick-uri.
   - La FINISHED: `final.json` (clasament + starea finală) și copia liniilor din logurile botului (`*.jsonl` din `--bot-logs`) cu `t` în intervalul jocului, în `bot/`. Creează `theirs/` gol.
3. `recordings/` în `.gitignore`.

## Testare
Teste `unittest` pentru logica pură (detectarea jocului nou, decizia de captură, filtrarea logurilor botului pe interval) și un meci scurt pe serverul local cu botul (`--record-raw`) și înregistratorul (cu cheia de spectator de demo).
