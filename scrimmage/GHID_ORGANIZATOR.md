# Ghid de organizator — meci de antrenament (pentru noi)

Toate comenzile se rulează din `C:\Users\rzvni\Desktop\HackITall\scrimmage`.

## 0. O singură dată, înainte

- Laptopul la priză, fără sleep, conectat la **același Wi-Fi** cu echipele invitate.
- Serverul ascultă **doar pe adresa Wi-Fi**, nu pe Ethernet. Laptopul are pe Ethernet o adresă publică, care l-ar expune în Internet.
- La prima pornire, Windows poate întreba dacă Java are voie să primească conexiuni. Răspunzi tu:
  - permite **doar pentru rețele private**, dacă Wi-Fi-ul e marcat ca privat;
  - dacă Wi-Fi-ul e marcat „Public”, echipele nu se vor putea conecta până nu permiți și acolo;
  - nu schimba setările pentru rețeaua Ethernet.
- `admin_secret.txt` e secretul de organizator, generat aleator. **Nu-l da nimănui.**

## 1. Pornește serverul (fereastră separată, rămâne deschisă)

```powershell
powershell -ExecutionPolicy Bypass -File start_server.ps1
```

Afișează URL-ul, de forma `http://172.21.x.x:8090`, și îl salvează în `server_url.txt`.

## 2. Creează echipele (după fiecare repornire a serverului)

```powershell
python scrimmage.py setup --guests "Nume Echipa 1" "Nume Echipa 2" "Nume Echipa 3" --bots 9
```

- 3 invitați + 9 boți ai noștri = 12 echipe × 2 = 24 de outposturi, adică raportul din finală.
- În `cards\` apare câte un fișier per echipă invitată. Trimite **fiecărei echipe doar cardul ei**, pe privat, împreună cu `GHID_ECHIPE.md`.
- `keys.json` conține toate cheile. Rămâne doar la noi.

## 3. Rulează un meci

```powershell
python scrimmage.py run --ticks 300
```

1. Publică jocul și pornește cei 9 boți. **Acum** anunță echipele că pot porni botul (vezi DNS în ghidul lor).
2. Afișează câți invitați și câți boți sunt conectați. Când sunt toți, **apeși Enter** și pornește licitația.
   - `--auto-start` pornește singur, fără Enter.
   - `--wait-s 900` așteaptă mai mult după echipe.
3. La final afișează clasamentul și îl salvează în `logs\<data>\final.json`, lângă logurile boților noștri.

Pentru încă un meci rulezi din nou `run`; echipele rămân aceleași cât timp serverul e pornit.

Boții noștri folosesc configurația finală din tuning și **învață între meciuri**: marja de snipe, agresivitatea și cât oferă fiecare echipă la licitație. Memoria stă în `..\spicebot\memory\`, separat pentru fiecare server și echipă. La meciuri repetate cu aceleași echipe invitate, boții devin mai greu de bătut la licitație. Pentru un meci „de la zero”, șterge fișierele din `..\spicebot\memory\` al căror nume începe cu adresa serverului de antrenament.

Opțiuni:
- `--ticks` / `--tick-ms` / `--round-s`: durata jocului;
- `--config ..\spicebot\configs\xxx.json`: altă configurație pentru boții noștri.

## 4. Urmărire

- Status: `python scrimmage.py status` (cine e conectat, faza, tick-ul).
- Vizual: `http://<IP>:8090/player/index.html` cu cheia de spectator `spectator00000000000000000000000`, care e read-only.

## 5. La final

- Oprește serverul cu Ctrl+C în fereastra lui. Datele sunt doar în memorie: dispar echipele și cheile.
- Revocă permisiunea de firewall dacă nu mai vrei serverul accesibil.
- Logurile boților noștri rămân în `logs\`. Raport de verificare: `python ..\spicebot\tools\verify.py logs\<data>` (OK / ATENȚIE / PROBLEMĂ pentru fiecare bot).

## Ce am verificat

Test complet pe `127.0.0.1:8092`, cu 3 invitați simulați și 3 boți de-ai noștri:
- setup → publicare → boți conectați → licitație → joc → clasament: toate au mers;
- secretul implicit `changeme-local` e respins (401);
- un invitat care s-a identificat înainte de publicare a ieșit DNS. De aceea echipele se conectează abia după anunț.
