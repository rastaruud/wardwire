# wardwire

Sammelt öffentliche Blocklisten, bewertet sie, und liefert sie an Pi-hole (Domains) und optional an UniFi (IPs).
Dazu ein Dashboard mit Weltkarte, Lookup, Feed-Überlappung und Auslieferungsstatus. Nur für das LAN gedacht.

## Was läuft

Ein einziger Container (`wardwire`): Ein Prozess baut alle `interval_hours` (Standard 6 Std.) die Listen neu und bedient gleichzeitig den Webserver auf Port 8080.
Ohne eigene Konfiguration gelten die im Image mitgelieferten Standard-Feeds aus `config/feeds.yaml`.

## Variablen für den Stack (Portainer > Stack > Environment variables)

Alles hat einen Standardwert. **Pflicht ist keine Variable**, der Stack läuft auch ohne jede Eingabe.
Du setzt Werte in Portainer, nicht in der YAML-Datei.

| Variable | Standard | Wofür |
|---|---|---|
| `GHCR_OWNER` | `rastaruud` | GitHub-Name im Image-Pfad `ghcr.io/<name>/wardwire` (klein geschrieben) |
| `WEB_PORT` | `8078` | Port auf docker01 für Dashboard und Listen |
| `TZ` | `Europe/Berlin` | Zeitzone für Logs. Intern UTC, das Dashboard nutzt die Browser-Zeitzone |
| `LOG_LEVEL` | `INFO` | `DEBUG` für mehr Details |
| `SMTP_HOST` | `10.0.0.104` | Mailserver für Meldungen bei Feed-Problemen (ohne Login, ohne TLS); `-` = aus |
| `SMTP_PORT` | `25` | Port des Mailservers |
| `MAIL_FROM` | `hostmaster@jaekle.ch` | Absender |
| `MAIL_TO` | `yves@jaekle.ch` | Empfänger, mehrere mit Komma |
| `UNIFI_URL` | leer (UniFi aus) | z. B. `https://10.0.0.1`. Erst wenn gesetzt, läuft der UniFi-Abgleich |
| `UNIFI_USER` / `UNIFI_PASS` | leer | lokaler UniFi-Benutzer mit minimalen Rechten (nötig, sobald `UNIFI_URL` gesetzt ist) |
| `UNIFI_SITE` | `default` | UniFi-Site |
| `UNIFI_GROUP` | `wardwire` | Name der IPv4-Adressgruppe in UniFi |
| `UNIFI_DRY_RUN` | `true` | Trockenlauf. Erst auf `false`, wenn das Ergebnis passt |
| `UNIFI_VERIFY_TLS` | `true` | bei selbstsigniertem Zertifikat `false` oder Pfad zu einer CA-Datei |

Hinweis: Portainer reicht die Werte als Container-Umgebung durch, ein `docker inspect` zeigt sie also. Das ist für ein LAN meist okay,
verwende das UniFi-Passwort aber nirgends sonst.

## Erst-Push vorbereiten (Mac)

Voraussetzungen: `git`, `gh`, `jq` (`brew install gh jq`) und `gh auth login` (wähle HTTPS oder SSH, bei HTTPS danach `gh auth setup-git`).

1. **Repo klonen.** Das Repo ist `https://github.com/rastaruud/wardwire`:
   ```bash
   git clone https://github.com/rastaruud/wardwire.git ~/wardwire-git     # oder SSH: git@github.com:rastaruud/wardwire.git
   cd ~/wardwire-git
   git branch --show-current       # muss "main" ausgeben
   ```
   Ist das Repo noch leer und es erscheint nichts oder ein anderer Name: `git checkout -b main`.
   Prüfe außerdem `git config user.name` und `git config user.email` (sonst setzen).
2. **Skript installieren:**
   ```bash
   mkdir -p ~/bin && cp ~/Downloads/ww-push.sh ~/bin/ && chmod +x ~/bin/ww-push.sh
   ```
   Falls `~/bin` nicht im PATH ist: `export PATH="$HOME/bin:$PATH"` in `~/.zshrc`.
3. **Portainer-Zugang für das Deploy** (nur nötig, wenn das Skript auch den Stack neu ausrollen soll):
   ```bash
   printf 'PORTAINER_URL=https://portainer.example.com:9443\n' > ~/.ww-push.env && chmod 600 ~/.ww-push.env
   security add-generic-password -a "$USER" -s wardwire-portainer -w      # fragt den API-Schlüssel ab, landet im Schlüsselbund
   ```
   Den Schlüssel erzeugst du in Portainer unter *My account > Access tokens*. Bei selbstsigniertem TLS zusätzlich `PORTAINER_INSECURE=1` in die Env-Datei.
   Ohne Schlüssel läuft das Skript mit `WW_SKIP_DEPLOY=1` (nur pushen), dann in Portainer von Hand neu deployen.
4. **Erste Version pushen, noch ohne Deploy.** `wardwire-step1.zip` liegt in `~/Downloads`:
   ```bash
   WW_SKIP_DEPLOY=1 ww-push.sh
   ```
   Das Skript ersetzt den Inhalt des Klons (alles außer `.git`), committet mit dem Text aus der ZIP und pusht `main`.
   **Achtung:** Dateien, die nur auf GitHub liegen (z. B. eine dort angelegte `LICENSE`), werden dabei entfernt. Sie müssen in der ZIP enthalten sein.
5. Auf GitHub unter *Actions* abwarten, bis `build` grün ist (Tests, dann Image für amd64 und arm64).
6. **Paket freigeben:** GitHub > Profil > *Packages* > `wardwire` > *Package settings* > Sichtbarkeit **Public** (einfachste Variante, das Image enthält nur Code und öffentliche Feed-Adressen).
   Alternativ in Portainer unter *Registries* `ghcr.io` mit einem Token (`read:packages`) hinterlegen.
7. **Stack anlegen:** Portainer > *Stacks* > *Add stack*, Name **`wardwire`** (das Skript sucht diesen Namen), *Web editor*, Inhalt von `portainer-stack.yml` einfügen, optional Variablen setzen > *Deploy*.

**Danach bei jeder neuen Version:** ZIP von Claude in `~/Downloads` legen und `ww-push.sh` ausführen. Das Skript

1. nimmt die neueste `wardwire-step*.zip`, ersetzt den Inhalt deines Klons, committet mit dem Text aus `COMMIT_MSG.txt` und pusht `main`,
2. wartet auf die GitHub-Actions-Läufe dieses Commits,
3. löst in Portainer ein Redeploy mit frischem Image aus (Web-Editor- und Git-Stacks werden erkannt) und wartet, bis der Container `running` und `healthy` ist.

Fehlt der Portainer-Zugang, wird nur gepusht. Weitere Schalter stehen im Kopf des Skripts (`WW_SKIP_DEPLOY`, `WW_SKIP_BUILD_WAIT`, `PORTAINER_STACK`, `PORTAINER_INSECURE`, …).
Dependabot (`.github/dependabot.yml`) schlägt monatlich neue Versionen der Actions, des Basisimages und der Python-Pakete als Pull Requests vor.

### Ohne GitHub (nur docker01)

```bash
docker build -t wardwire:latest .
```
In `portainer-stack.yml` dann `image: wardwire:latest` eintragen und `pull_policy: never` ergänzen. Nach Änderungen neu bauen und den Stack in Portainer neu deployen.
Auf der Kommandozeile geht auch `docker compose up -d --build` (`docker-compose.yml`).

## Eigene Feeds und Allowlist

Die Standardwerte sind im Image. Zum Anpassen:

```bash
mkdir -p /opt/wardwire/config && cd /opt/wardwire/config
docker run --rm ghcr.io/rastaruud/wardwire:latest cat /app/config/feeds.yaml > feeds.yaml
docker run --rm ghcr.io/rastaruud/wardwire:latest cat /app/config/allowlist.txt > allowlist.txt
```
Dann in der Stack-Datei die Zeile `- /opt/wardwire/config:/config:ro` einkommentieren und den Stack neu deployen.
Jede Datei im Ordner überschreibt die gleichnamige Standarddatei. Nach Änderungen den Container neu starten, die Konfiguration wird beim Start gelesen.
Welche Feed-URLs von docker01 aus erreichbar sind, zeigt `docker exec wardwire python -m wardwire check`.

## Pi-hole umstellen

Es entsteht pro Kategorie eine Datei. Trage in Pi-hole (**Lists**) die URLs ein, die du aktiv haben willst (Port wie `WEB_PORT`, hier 8078):

| Datei | Inhalt |
|---|---|
| `http://<docker01-IP>:8078/lists/domains-security.txt` | Malware, Phishing, Threat Intelligence |
| `http://<docker01-IP>:8078/lists/domains-ads.txt` | Werbung und Tracking |
| `http://<docker01-IP>:8078/lists/domains-bypass.txt` | DoH/VPN/Proxy-Umgehung |
| `http://<docker01-IP>:8078/lists/domains-adult.txt` | Erwachseneninhalte (z. B. nur einer Gruppe zuweisen) |
| `http://<docker01-IP>:8078/lists/domains-smarttv.txt` | Smart-TV-Telemetrie (z. B. nur Fernseher-Gruppe) |

Empfohlenes Vorgehen: neue Listen zusätzlich eintragen, Gravity updaten, im Dashboard unter „Auslieferung" prüfen, dass beide Pi-holes abholen,
und erst dann die alten Einzel-Adlists entfernen. Mit `nebula-sync` wird die Adlist-Konfiguration vom Primary zum Replica übertragen; du musst
die URLs also nur auf einem Pi-hole ändern (bitte bei dir prüfen, was genau synchronisiert wird).

Hinweise:
- `domains-security.txt` enthält mit Hagezi TIF (Variante `tif.txt`) knapp eine Million Domains. Wenn dir das zu viel ist, nimm in `feeds.yaml` die kleinere Variante `tif.medium.txt`.
- Das Dashboard zeigt dir in der Überlappungsmatrix, welche Feeds fast vollständig in anderen stecken (in meinem Test z. B. `hagezi-fake` fast komplett in `hagezi-tif` und `hagezi-pro`). Solche Feeds kannst du streichen.
- Fällt der Container aus, behalten die Pi-holes ihre zuletzt geladene Gravity-Datenbank. DNS läuft weiter, die Listen werden nur nicht aktualisiert.
- Der Container braucht mit den Standard-Feeds rund 650 MB RAM (gemessen in meinem Test). Plane für den LXC mindestens 1 GB ein.

## Funktionen im Überblick

- **Scoring:** Score = Summe der Feed-Gewichte (`weight`). `min_score` je Kategorie filtert schwach bestätigte Einträge.
- **Allowlist:** `allowlist.txt` (Domains inkl. Subdomains, IPs/CIDR) plus Allow-Feeds. Private und nicht öffentliche IP-Bereiche werden nie gesperrt.
- **Schutz vor kaputten Feeds:** Fehler oder auffällig kleine Antworten (unter 50 % der letzten Größe) werden verworfen, der letzte gute Stand aus dem Cache wird genutzt. Zusätzlich bleibt eine Liste unverändert, wenn sie um mehr als die Hälfte schrumpfen würde.
- **Änderungsbericht:** pro Build neu/entfernt je Liste im Dashboard.
- **Zeiten:** Logs und `data.json` sind UTC. Das Dashboard zeigt Zeiten in der Zeitzone deines Browsers (mit Zonenangabe).

## Geo-Daten (Karte, Länder, Netze)

Optional. Der Builder versucht, die kostenlosen DB-IP-Lite-Datenbanken (Country und ASN) in `/data/geo` zu laden. Lizenz CC BY 4.0, der Link
im Dashboard-Footer erfüllt die Namensnennung. Die Country-URL folgt dem Muster `dbip-country-lite-JJJJ-MM.mmdb.gz`. Das ASN-Muster
`dbip-asn-lite-JJJJ-MM.mmdb.gz` habe ich nicht verifiziert. Falls der Download scheitert, lege `country.mmdb` und `asn.mmdb` selbst in das Volume
(`/data/geo`). Ohne Geo-Daten läuft alles andere normal.

## UniFi (optional, nicht gegen echte Hardware getestet)

UniFi holt keine IP-Liste per URL ab. Üblich ist, per API die Mitglieder einer Firewall-Gruppe zu aktualisieren.
Das macht `wardwire unifi` mit `ips-unifi.txt` (nur IPv4, begrenzt auf `unifi.max_entries`, höchste Scores zuerst).

1. In UniFi: IPv4-Adressgruppe `wardwire` anlegen und eine Firewall-Regel, die Verkehr zu dieser Gruppe blockiert. Beides erledigt das Tool bewusst nicht selbst.
2. Lokalen UniFi-Benutzer mit minimalen Rechten anlegen.
3. In Portainer `UNIFI_URL`, `UNIFI_USER`, `UNIFI_PASS` setzen (Tabelle oben). Standard ist ein **Trockenlauf**.
4. Trockenlauf ansehen: `docker exec wardwire python -m wardwire unifi`. Erst wenn das Ergebnis passt, `UNIFI_DRY_RUN=false` setzen.
5. Teste zuerst mit kleinem `max_entries`. Welche Größe deine Gruppe verträgt, habe ich nicht prüfen können.

Sicherungen: kein Löschen von mehr als der Hälfte der Gruppe auf einmal, falsche Gruppentypen werden abgelehnt.

## Zweite Instanz (Raspberry Pi / Synology)?

Nur sinnvoll, wenn dir das Dashboard wichtig ist. Die Pi-hole-Listen-URLs sind pro Eintrag fest, ein automatischer Wechsel auf eine zweite Instanz ist damit nicht ohne Zusatzaufwand möglich
(z. B. eine zweite VIP). Das Image gibt es auch für arm64.

## Grenzen

- Pi-hole bekommt nur, was die Feeds nennen (exakte Domains, wie in deinen jetzigen Listen).
- Die Lookup-Datenbank ist mit den Standard-Feeds rund 110 MB groß.
- Keine Authentifizierung: nicht ins Internet weiterleiten.
- Nicht jede Feed-URL ist von mir erreichbar gewesen (siehe `check`). Lizenzen und Nutzungsbedingungen der Feeds bitte selbst prüfen.

## Entwicklung

```bash
pip install -r requirements.txt pytest
PYTHONPATH=src pytest -q
```
