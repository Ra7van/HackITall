# Meci de antrenament The Spice Rush — ghid pentru echipe

Jucăm un meci de antrenament pe un server găzduit de noi, în rețeaua Wi-Fi locală. Serverul e **exact codul oficial al competiției** (repo-ul `lmarsanu/SpiceRush`, ultima versiune), cu aceleași reguli ca duminică. Botul vostru trebuie doar să primească alt URL și altă cheie.

## 1. Ce primiți de la noi (în privat)

Un fișier-card cu:

```
Echipa:   <numele echipei voastre>
Server:   http://<IP>:<PORT>
X-Api-Key: <cheia voastră>
Spectator: http://<IP>:<PORT>/player/index.html  (cheie de spectator)
```

- Cheia e doar a voastră. Nu o puneți pe chat-uri publice.
- Atenție, serverul e pe **http**, nu https.

## 2. Ce aveți nevoie

- Să fiți conectați la **aceeași rețea Wi-Fi** cu noi. De pe date mobile sau din altă rețea nu merge.
- Botul vostru, configurat cu URL-ul și cheia de mai sus.

## 3. Test de conectare (înainte de meci)

PowerShell:

```powershell
Invoke-RestMethod -Uri "http://<IP>:<PORT>/teams/me" -Headers @{ "X-Api-Key" = "<cheia>" }
```

Bash / Git Bash:

```bash
curl -s http://<IP>:<PORT>/teams/me -H "X-Api-Key: <cheia>"
```

Trebuie să vedeți `teamName` cu numele echipei voastre. Dacă nu merge, vedeți secțiunea 8.

## 4. Setările meciului

| Setare | Valoare |
|---|---|
| Hartă | Default (8 zone, 24 de outposturi, 7 furnizori). Botul trebuie s-o citească din API, nu s-o aibă hardcodată. |
| Echipe | 12: echipele invitate + boții noștri |
| Bani de start | 100.000 |
| Licitație | SEQUENTIAL, câte 10 s pe outpost, maxim 2 outposturi de echipă, 500 ms între oferte |
| Tick | 2 s |
| Durata fazei PLAYING | anunțată înainte de fiecare meci (implicit 300 de tick-uri ≈ 10 min) |
| Durata maximă a unui contract | 10% din numărul de tick-uri |
| Restul (cerere, rating, penalizare 20%) | valorile implicite din manual |

Pe 24 de outposturi la 12 echipe, raportul e același ca în finală (40 la 20): dacă toată lumea joacă, fiecare ia 2.

## 5. Cum decurge un meci

1. **LOBBY:** publicăm jocul și anunțăm pe chat. **Abia după anunț** porniți botul: `GET /teams/me`, apoi `GET /stream` (SSE, cu headerul `X-Api-Key`). Publicarea unui joc nou resetează identificarea. Un bot care a apelat `/teams/me` înainte de publicare și nu-l mai apelează iese **DNS**, adică nu a participat (am verificat în test). Dacă botul rămâne pornit între jocuri, trebuie să apeleze din nou `/teams/me` când vede faza LOBBY.
2. Așteptăm să fie toate echipele conectate și **pornim licitația**. Vă anunțăm pe chat cu ~1 minut înainte.
3. **AUCTION:** 24 de runde × 10 s ≈ 4 minute. Ordinea outposturilor e aleatoare.
4. **PLAYING:** începe automat după ultima rundă. Primul tick vine în 0–2 s, deci botul trebuie să fie gata să semneze contracte imediat.
5. **FINISHED:** clasamentul se îngheață. Dacă mai jucăm o rundă, publicăm un joc nou, iar botul trebuie să detecteze din nou LOBBY-ul. Puteți și să-l reporniți.

## 6. Reguli de fair-play

- **Un singur proces per cheie.** Un al doilea stream SSE cu aceeași cheie îl înlocuiește pe primul.
- **Nu deschideți Player Console cu cheia echipei cât timp rulează botul**, pentru că îi fură stream-ul. Ca să urmăriți meciul, folosiți cheia de spectator.
- Nu folosiți endpoint-urile `/admin/...` și nu încercați alte chei.
- Respectați `Retry-After` la răspunsurile 429. Limitele sunt cele ale serverului oficial: 1.000 de cereri/s și 100 de scrieri/s.

## 7. Urmărirea meciului

Deschideți în browser `http://<IP>:<PORT>/player/index.html` și conectați-vă cu cheia de spectator. Vedeți harta, banii fiecărei case, ratingurile și licitațiile live.

## 8. Probleme frecvente

| Simptom | Cauză probabilă |
|---|---|
| Connection refused / timeout | nu sunteți pe același Wi-Fi, IP greșit sau serverul nu e pornit încă |
| 401 | cheie greșită sau lipsă (headerul e `X-Api-Key`, nu în URL) |
| 403 | echipa nu e în jocul curent (spuneți-ne) |
| 409 `WRONG_PHASE` | acțiune în faza greșită (ex. contract înainte de PLAYING) |
| 400 la `/contracts` | preț sub cel listat, cantitate peste capacitate sau durată peste limită (mesajul spune limita) |
| Botul nu primește evenimente | altcineva a deschis un stream cu aceeași cheie (de ex. Player Console) |

Serverul ține datele doar în memorie: dacă îl repornim, primiți chei noi.
