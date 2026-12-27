<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
    <img src="docs/logo-light.svg" alt="wardwire" width="320">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/rastaruud/wardwire/actions/workflows/checks.yml"><img src="https://github.com/rastaruud/wardwire/actions/workflows/checks.yml/badge.svg" alt="Checks"></a>
  <a href="https://github.com/rastaruud/wardwire/actions/workflows/docker.yml"><img src="https://github.com/rastaruud/wardwire/actions/workflows/docker.yml/badge.svg" alt="build"></a>
</p>

# wardwire

Collects public blocklists, scores them, and serves them to Pi-hole (domains) and optionally to UniFi (IPs).
Comes with a dashboard (world map, look-up, feed overlap, delivery status) behind a login with MFA and passkeys.
Intended for the LAN only. The web interface follows your system's light/dark setting and has a toggle (half-circle button) on every page.

## What runs

One container (`wardwire`): a single process rebuilds all lists every `interval_hours` (default 6 h) and serves the web UI on port 8080 at the same time.
Without your own configuration the default feeds from `config/feeds.yaml`, bundled in the image, apply.

What needs a login and what does not:

| Path | Login |
|---|---|
| `/lists/*.txt` (Pi-hole, UniFi), `/healthz`, `/static/*` | no (Pi-hole cannot log in; the lists only contain public feed data) |
| `/`, `/account`, `/data.json`, `/api/lookup` | yes |

## Variables for the stack (Portainer > Stack > Environment variables)

Everything has a default. **No variable is mandatory**; the stack runs without any input.
Set values in Portainer, not in the YAML file.

| Variable | Default | Purpose |
|---|---|---|
| `GHCR_OWNER` | `rastaruud` | GitHub name in the image path `ghcr.io/<name>/wardwire` (lower case) |
| `WEB_PORT` | `8078` | port on docker01 for dashboard and lists |
| `TZ` | `Europe/Berlin` | time zone of the log time stamps. Everything else is UTC, the dashboard uses the browser time zone |
| `LOG_LEVEL` | `INFO` | `DEBUG` for more detail |
| `PUBLIC_URL` | empty | HTTPS address of the dashboard, e.g. `https://wardwire.example.com`. Needed for passkeys behind a reverse proxy (see "Login") |
| `REQUIRE_MFA` | `true` | `true` = a second factor (authenticator app or passkey) is mandatory |
| `UPDATE_CHECK` | `true` | footer shows the version and whether GitHub has a newer one (reads `VERSION` on `main`; `false` = never contact GitHub) |
| `RDAP_URL` | `https://rdap.org` | source of registrar data for the look-up; `-` = off (see "Look-up") |
| `SMTP_HOST` | empty (mail off) | mail server for feed-problem alerts (no login, no TLS); `-` = off |
| `SMTP_PORT` | `25` | port of the mail server |
| `MAIL_FROM` | empty | sender |
| `MAIL_TO` | empty | recipient, several separated by commas |
| `UNIFI_URL` | empty (UniFi off) | e.g. `https://10.0.0.1`. The UniFi sync only runs when this is set |
| `UNIFI_URL_FALLBACK` | empty | optional second address, used only when `UNIFI_URL` is unreachable. `UNIFI_VERIFY_TLS_FALLBACK` sets its certificate check (empty = same as `UNIFI_VERIFY_TLS`) |
| `UNIFI_USER` / `UNIFI_PASS` | empty | local UniFi user with minimal rights (required as soon as `UNIFI_URL` is set) |
| `UNIFI_SITE` | `default` | UniFi site |
| `UNIFI_GROUP` | `wardwire` (stack file: `-`) | name of the security-IP group; `-` = off |
| `UNIFI_GROUP_DOH` | empty (stack file: `wardwire-doh-ips`) | group for the DoH server IPs (HaGeZi `ips/doh.txt`) |
| `UNIFI_API_KEY` | empty | API key (Network > Control Plane > Integrations) instead of user and password |
| `UNIFI_AUTO` | `false` | `true` = update the groups after every build; `false` = buttons only |
| `UNIFI_DRY_RUN` | `true` | dry run. Switch to `false` only when the result looks right |
| `UNIFI_VERIFY_TLS` | `true` | `false` for a self-signed certificate, or a path to a CA file |

Note: Portainer passes the values on as container environment, so `docker inspect` shows them. That is usually fine on a LAN,
but do not reuse the UniFi password anywhere else.

## Dashboard tabs, settings and Pi-hole status

The dashboard has six tabs: Overview, Pi-hole, Lookup, Feeds, Lists, Settings.

**Settings tab / Feeds tab**: add, disable or remove feeds (with a *Test download* that shows the entry count and how many would be new), always-allow and always-block lists, minimum score per category, export/import and *Rebuild now*. Everything is stored in `state/settings.json` (volume) and layered over `feeds.yaml`; YAML feeds can be disabled but not deleted. The allowlist always wins over blocks. A custom block list ends up in `domains-custom.txt`; a new category gets its own `domains-<category>.txt` that you add to Pi-hole yourself.

**Pi-hole status**: set `PIHOLE_1_URL`, `PIHOLE_2_URL`, `PIHOLE_VIP_URL`, `PIHOLE_PASSWORD` (create an *app password* in Pi-hole: Settings > Web interface / API). Only read requests are made. The VIP holder is detected by comparing the host name answered on the VIP with the nodes, so the two Pi-holes need different host names. A background check mails when a node/VIP is down, blocking is off, nodes drift apart, or a client hits `PIHOLE_ALERT_HITS` (default 5) security-listed domains in 24 h (`PIHOLE_MONITOR=false` disables it). This was written against the official Pi-hole v6 API spec and tested with a fake server, not yet against your real Pi-holes.

**Tokens**: `LIST_TOKEN` makes `/lists/*` require `?token=...` (add it to the URLs in Pi-hole/UniFi). `METRICS_TOKEN` enables `/metrics` (Prometheus, `Authorization: Bearer ...` or `?token=`).

**IPv6**: `ips-unifi6.txt` is always built; set `UNIFI_GROUP6` to sync it into an IPv6 group (same dry-run rule as IPv4).

**Connections in the dashboard (0.5.0)**: Settings > Connections edits Pi-hole, mail, UniFi, tokens and notifications without touching Portainer. Saved values win over the environment; clearing one falls back to the Portainer value. They are stored in `state/connections.json` (mode 0600, not encrypted) and passwords are write-only. Each Pi-hole has its own app password unless nebula-sync copies it; the VIP needs none (the nodes' passwords are tried). The Pi-hole tab can pause blocking and run gravity (these change the Pi-holes and are written to the audit log). `WEBHOOK_URL` receives a JSON POST (`title`, `message`, `problems`) on the same events as the mail; `UPTIME_KUMA_URL` is a push-monitor URL that gets `status=up|down` after every build and Pi-hole check.

## Version and update check

The dashboard footer shows `wardwire vX.Y.Z (commit)`. The version is the `VERSION` file; bump it in every ZIP you push (`ww-push.sh` prints it).
A small server-side check reads `VERSION` on the `main` branch of `UPDATE_REPO` (default `rastaruud/wardwire`, at most every 6 hours) and shows
"update available" when it is higher than the running version. It does not need GitHub releases. Because it looks at `main`, the hint can appear a few minutes
before the new image has finished building. Set `UPDATE_CHECK=false` to disable it.

## Login

### First start

1. Start the stack and read the log: `docker logs wardwire` shows `FIRST START ... Setup code: xxxx-xxxx-xxxx`.
2. Open the dashboard. It redirects to `/setup`. Enter the setup code, a user name and a password (12 characters or more).
3. Sign in. Because `REQUIRE_MFA` is on, you land on the account page and must add a second factor before the dashboard opens:
   - **Authenticator app (TOTP):** scan the QR code, type the 6-digit code. Works over plain HTTP.
   - **Passkey:** Touch ID, Windows Hello, a phone or a security key. Needs HTTPS (see below).

### Signing in later

- Password, then the second factor (code or passkey), or
- **passkey alone:** one tap/touch. A passkey always requires user verification (biometrics or PIN), so it counts as both factors.

### Passkeys need HTTPS

Browsers only offer passkeys on `https://` pages (or `localhost`), and a passkey is bound to the host name, not to an IP address.
So on `http://docker01:8078` the passkey buttons stay hidden and the account page tells you why. Setup:

1. Publish wardwire through a TLS reverse proxy you already run (Traefik, Caddy, Nginx Proxy Manager, ...) under a host name, e.g. `https://wardwire.example.com`.
   The proxy should pass the `Host` header and ideally `X-Forwarded-Proto: https`.
2. Set `PUBLIC_URL=https://wardwire.example.com` in Portainer. **Choose it once and keep it:** passkeys registered for a host name stop working if it changes.
3. Pi-hole keeps using the plain `http://<docker01-IP>:8078/lists/...` addresses; they do not need the proxy.

Without `PUBLIC_URL`, wardwire derives the address from the request headers, which also works but is less strict.

### Lost your second factor, or forgot the password?

```bash
docker exec -it wardwire python -m wardwire passwd <user>                # new password
docker exec -it wardwire python -m wardwire passwd <user> --reset-mfa    # also removes the authenticator app and all passkeys
```
This ends all sessions. The next sign-in asks for a new second factor again.

### What it does and does not do

- Passwords are stored as scrypt hashes. Sessions are random tokens (12 h), kept as hashes in the database, in an `HttpOnly`, `SameSite=Lax` cookie (`Secure` when the request came over HTTPS).
- Failed logins are rate-limited per client address and per user name (8 failures, then 15 minutes pause).
- State-changing requests must be JSON and, if the browser sends an `Origin`, it must match the host (CSRF protection). Responses carry a strict Content-Security-Policy.
- The authenticator-app secret is stored in `/data/state/auth.db` (mode 600) in clear text, because the server needs it to check codes. Treat that volume accordingly, and include it in backups only if you trust the backup.
- Behind a reverse proxy the rate limit sees the proxy's address for the "per address" counter; the per-user counter still applies.
- There is one admin user created through `/setup`. More users can be added with the `passwd` command; the dashboard has no user management page.

## Look-up

Enter an IP or a domain on the dashboard. The result has two parts:

1. **Blocklist check** (from the last build): which feeds list it, the score, the category, whether it is allowlisted or below `min_score`.
2. **Live data:**
   - **IP:** reverse DNS name(s), the registrar and dates of the host name's registered domain, and the network owner (name, organisation, country, range).
   - **Domain:** the IPv4/IPv6 addresses (each one also checked against the IP blocklist, with country and network), the registrar, registration and expiry dates, status and name servers.
   - **CIDR ranges** (e.g. `8.8.8.0/24`) only get the blocklist check.

Good to know:

- DNS uses the container's resolver. If that is your Pi-hole, a blocked domain resolves to `0.0.0.0`; wardwire reports this as "blocked by your own DNS filter" instead of showing an address.
- Registrar data comes from **RDAP** via `RDAP_URL` (default `https://rdap.org`, which redirects to the registry's own RDAP server). The queried name leaves your network. Set `RDAP_URL=-` to keep every query inside the LAN; registrar data is then not shown.
- Not every registry publishes the registrar. Some registries (for example country-code domains) only return the registry itself or nothing; the result then says "not published by the registry".
- Private addresses only get the reverse-DNS lookup. Results are cached for one hour, temporary failures are not.

## Prepare the first push (Mac)

Prerequisites: `git`, `gh`, `jq` (`brew install gh jq`) and `gh auth login` (choose HTTPS or SSH; with HTTPS run `gh auth setup-git` afterwards).
Pushing the workflow file needs the `workflow` permission; if GitHub rejects the push for that reason run `gh auth refresh -s workflow`.

1. **Clone the repo** `https://github.com/rastaruud/wardwire`:
   ```bash
   git clone https://github.com/rastaruud/wardwire.git ~/wardwire-git     # or SSH: git@github.com:rastaruud/wardwire.git
   cd ~/wardwire-git
   git branch --show-current       # must print "main"
   ```
   If the repo is still empty and the branch is missing or has another name: `git checkout -b main`.
   Also check `git config user.name` and `git config user.email`.
2. **Install the script:**
   ```bash
   mkdir -p ~/bin && cp ~/Downloads/ww-push.sh ~/bin/ && chmod +x ~/bin/ww-push.sh
   ```
   If `~/bin` is not in your PATH add `export PATH="$HOME/bin:$PATH"` to `~/.zshrc`. Run it with `bash`, not `sh`.
3. **Portainer access for the deploy** (only needed if the script should also redeploy the stack):
   ```bash
   printf 'PORTAINER_URL=https://portainer.example.com:9443\n' > ~/.ww-push.env && chmod 600 ~/.ww-push.env
   security add-generic-password -a "$USER" -s wardwire-portainer -w      # prompts for the API key and stores it in the Keychain
   ```
   Create the key in Portainer under *My account > Access tokens*. With a self-signed certificate also put `PORTAINER_INSECURE=1` in the env file.
   Without a key, run the script with `WW_SKIP_DEPLOY=1` (push only) and redeploy by hand in Portainer.
4. **Push the version, without deploy at first.** Put `wardwire-step*.zip` into `~/Downloads`:
   ```bash
   WW_SKIP_DEPLOY=1 bash ~/bin/ww-push.sh
   ```
   The script replaces the contents of the clone (everything except `.git`), commits with the text from the ZIP and pushes `main`.
   **Careful:** files that exist only on GitHub (for example a `LICENSE` created there) are removed. They have to be part of the ZIP.
5. On GitHub under *Actions* wait until `build` is green (tests, then the image for amd64 and arm64).
6. **Make the package public:** GitHub > profile > *Packages* > `wardwire` > *Package settings* > visibility **Public** (simplest; the image contains only code and public feed addresses).
   Alternatively add `ghcr.io` under *Registries* in Portainer with a token (`read:packages`).
7. **Create the stack:** Portainer > *Stacks* > *Add stack*, name **`wardwire`** (the script looks for this name), *Web editor*, paste the contents of `portainer-stack.yml`, optionally set variables > *Deploy*.

**Afterwards, for every new version:** put the ZIP into `~/Downloads` and run `ww-push.sh`. The script

1. takes the newest `wardwire-step*.zip`, replaces the contents of your clone, commits with the text from `COMMIT_MSG.txt` and pushes `main`,
2. waits for the GitHub Actions runs of that commit,
3. triggers a Portainer redeploy with a fresh image (web-editor and git stacks are detected) and waits until the container is `running` and `healthy`.

Without Portainer access it only pushes. More switches are listed at the top of the script (`WW_SKIP_DEPLOY`, `WW_SKIP_BUILD_WAIT`, `PORTAINER_STACK`, `PORTAINER_INSECURE`, ...).
Dependabot (`.github/dependabot.yml`) proposes monthly updates of the actions, the base image and the Python packages as pull requests.

### Without GitHub (docker01 only)

```bash
docker build -t wardwire:latest .
```
Then set `image: wardwire:latest` in `portainer-stack.yml` and add `pull_policy: never`. After changes rebuild and redeploy the stack in Portainer.
On the command line `docker compose up -d --build` works too (`docker-compose.yml`).

## Own feeds and allowlist

The defaults are inside the image. To customise them:

```bash
mkdir -p /opt/wardwire/config && cd /opt/wardwire/config
docker run --rm ghcr.io/rastaruud/wardwire:latest cat /app/config/feeds.yaml > feeds.yaml
docker run --rm ghcr.io/rastaruud/wardwire:latest cat /app/config/allowlist.txt > allowlist.txt
```
Then uncomment the line `- /opt/wardwire/config:/config:ro` in the stack file and redeploy.
Each file in the folder overrides the default file of the same name. Restart the container after changes; the configuration is read at start.
`docker exec wardwire python -m wardwire check` shows which feed URLs are reachable from docker01.

## Pi-hole rules (0.16.0, list and editor 0.17.0)

The **Rules** tab writes allow and block rules into Pi-hole through its API (exact and regex). Needs the Pi-hole connection (Settings → Connections). Whether an app password may write domain rules on every Pi-hole v6 setup is not verified; if saving fails (for example HTTP 403) the reason is shown in the result line.

- Input **Domain or TLD** writes the regex `(\.|^)domain$` (covers the domain and all subdomains). **Exact** covers only the name itself. **Raw regex** takes a POSIX extended regex as Pi-hole understands it.
- Rules created in wardwire carry the comment `wardwire`. The list below the form shows **all** rules of all Pi-holes (10, 25 or 100 per page, search, filters, sort). Rules made by hand can be edited or deleted too, after a confirmation; the rule text is read-only (delete and add a new rule to change it).
- Editable: enabled, groups, comment, action (Allow/Block) and match (Exact/Regex). Hand-made rules keep their own comment and stay untagged.
- The Overview Lookup lists the matching Pi-hole rules (admins) with a link to the Rules tab. Regex matching there is approximate.
- Regex blocks and top-level-domain blocks ask for confirmation and show the queries of the last 24 h / 30 days.
- Example: block `.microsoft` (TLD) and allow `cloud.microsoft` so Teams keeps working. Allow rules win in Pi-hole.

## Map, country panel and Radar (0.18.0)
Maps have a style switch (Shaded, Bubbles, Cartogram). Click a country for a side panel with top domains (DNS map) or networks and feeds (IP map). The admin-only **Radar** tab replays recent Pi-hole requests (refresh once a minute) or follows them live (switch, every 10 s; the server asks a Pi-hole at most every 4 s). The log shows allowed/blocked, the list or rule behind it, and opens the rule editor. Blocked requests carry no address, so they flash at your "home" country (browser language, changeable). Nothing needs configuring.

## Feeds editor (0.19.0)
Feeds tab, **Edit** on any row: URL, type, category, weight, enabled. Built-in feeds are saved as overrides in the dashboard settings (feeds.yaml stays untouched, "Back to shipped values" resets). A changed URL/type or a new feed must download and parse first. Applies on the next build (a rebuild is started).

## Page layout (0.21.0)
**Edit layout** on each page: move, resize, hide and add widgets. Stored per user on the server (`state/prefs.json`), not part of the settings export. Phone view unchanged.

## Preferences, Ctrl+K and saved views (0.23.0)
Settings → **My preferences**: theme, start page, density, map style and colours, stored per account on the server (also the radar choices). **Ctrl+K / Cmd+K** goes to pages, looks up an IP or domain, runs commands and saves or opens views (a page with its filters).

## Own block lists (domains-socialmedia.txt)

A file `block-<category>.txt` creates the list `domains-<category>.txt`. The bundled `config/block-socialmedia.txt` gives `domains-socialmedia.txt`. You can change it without touching the file: Feeds tab, card **Own lists** (overlay with add, switch off, reset, new lists). To replace the file itself, copy it into the mounted config folder (`/config`, see the stack file) and edit it there; the file in the config folder replaces the bundled one.
One entry per line, every entry includes its subdomains (`facebook.com` blocks `m.facebook.com` too). `.tracker` blocks a whole top-level domain; common ones (`.com`, `.ch`, ...) are refused on purpose.
Pi-hole regex filters cannot be subscribed to as a list. Where a regex named a pattern (`adobe\.[a-z]{2,24}`), the file lists the common cases; add the regex itself once under *Domains > Regex filter* for the exact behaviour.
Manual entries from Settings → *Always block* work the same way: each one is written as `||domain^` to `domains-custom.txt` and includes its subdomains. The list only takes effect once it is subscribed in Pi-hole (add `<base-URL>/lists/domains-custom.txt` and assign it to a group). The Lookup shows a subdomain of such an entry as blocked and names the covering wildcard.
In Pi-hole, add `http://<docker01-IP>:8078/lists/domains-socialmedia.txt` and assign it to a **group** (for example the children's devices), not to everybody: it also blocks Adobe, LinkedIn, X and parts of Apple/Samsung telemetry.

## Switch Pi-hole over

One file per category is produced. In Pi-hole (**Lists**) add the URLs you want active (port as `WEB_PORT`, here 8078):

| File | Content |
|---|---|
| `http://<docker01-IP>:8078/lists/domains-security.txt` | malware, phishing, threat intelligence |
| `http://<docker01-IP>:8078/lists/domains-ads.txt` | ads and tracking |
| `http://<docker01-IP>:8078/lists/domains-bypass.txt` | DoH/VPN/proxy bypass |
| `http://<docker01-IP>:8078/lists/domains-adult.txt` | adult content (e.g. assign to one group only) |
| `http://<docker01-IP>:8078/lists/domains-smarttv.txt` | smart-TV telemetry (e.g. TV group only) |

Entries that come from adblock sources (`||domain^`) are written in that notation, so Pi-hole blocks the domain **and its subdomains** (Pi-hole 5.22+/6).
Entries from hosts files or plain lists stay exact. `LIST_WILDCARD=false` writes plain domains only (for DNS tools that do not understand `||domain^`).

Recommended approach: add the new lists in addition, update gravity, check under "Delivery" on the dashboard that both Pi-holes fetch them,
and only then remove the old individual adlists. With `nebula-sync` the adlist configuration is copied from the primary to the replica, so you
only need to change the URLs on one Pi-hole (please check what exactly your setup syncs).

Notes:
- `domains-security.txt` contains almost a million domains with Hagezi TIF (the `tif.txt` variant). If that is too much, use the smaller `tif.medium.txt` in `feeds.yaml`.
- The overlap matrix on the dashboard shows which feeds are almost entirely contained in others (in my test `hagezi-fake` was almost completely inside `hagezi-tif` and `hagezi-pro`). You can drop such feeds.
- If the container goes down, the Pi-holes keep their last loaded gravity database. DNS keeps working, the lists are just not updated.
- With the default feeds the container needs about 650 MB RAM (measured in my test). Plan at least 1 GB for the LXC.

## Features at a glance

- **Scoring:** score = sum of the feed weights (`weight`). `min_score` per category filters weakly confirmed entries.
- **Allowlist:** `allowlist.txt` (domains incl. subdomains, IPs/CIDR) plus allow feeds. Private and non-public IP ranges are never blocked.
- **Protection against broken feeds:** errors or suspiciously small downloads (below 50 % of the last size) are rejected and the last good state from the cache is used. In addition a list stays unchanged if it would shrink by more than half.
- **Change report:** added/removed entries per list for every build, on the dashboard.
- **Alerts:** a mail is sent when the set of problems changes (and once more when everything is fine again).
- **Times:** logs and `data.json` are UTC. The dashboard shows times in your browser's time zone (with the zone).

## Geo data (map, countries, networks)

Optional. The builder tries to download the free DB-IP Lite databases (country and ASN) to `/data/geo`. Licence CC BY 4.0; the link
in the dashboard footer provides the attribution. The country URL follows the pattern `dbip-country-lite-YYYY-MM.mmdb.gz`. The ASN pattern
`dbip-asn-lite-YYYY-MM.mmdb.gz` is unverified. If the download fails, put `country.mmdb` and `asn.mmdb` into the volume yourself
(`/data/geo`). Everything else works without geo data.

## UniFi (optional, not tested against real hardware)

UniFi does not fetch an IP list from a URL. The usual way is to update the members of a firewall group through the API.
`wardwire unifi` does that with `ips-unifi.txt` (IPv4 only, capped at `unifi.max_entries`, highest scores first).

1. In UniFi: create an IPv4 address group `wardwire` and a firewall rule that blocks traffic to that group. The tool deliberately does neither itself.
2. Create a local UniFi user with minimal rights.
3. Set `UNIFI_URL`, `UNIFI_USER`, `UNIFI_PASS` in Portainer (table above). The default is a **dry run**.
4. Look at the dry run: `docker exec wardwire python -m wardwire unifi`. Only when the result looks right set `UNIFI_DRY_RUN=false`.
5. Start with a small `max_entries`. I could not check which size your group can take.

Safeguards: it never removes more than half of the group at once, and wrong group types are rejected.

## Second instance (Raspberry Pi / Synology)?

Only worthwhile if the dashboard matters to you. The list URLs in Pi-hole are fixed per entry, so an automatic switch to a second instance is not possible without extra work
(for example a second VIP). The image is also built for arm64.

## Limits

- Pi-hole only gets what the feeds list (exact domains, like in your current lists).
- The look-up database is about 110 MB with the default feeds.
- The list files are not protected by the login (Pi-hole cannot sign in). Do not forward the port to the internet.
- Not every feed URL was reachable for me (see `check`). Please check the licences and terms of the feeds yourself.

## Development

```bash
pip install -r requirements.txt pytest
PYTHONPATH=src pytest -q
```

## Roles, quarantine, preview, replica (0.6.0)
- **Users**: Settings > Users. Viewers are read-only.
- **Quarantine**: a feed growing more than 2x, or with 200+ allowlisted domains, is held back (old cache stays) until you approve it in the Feeds tab.
- **Preview**: Settings > Preview build, nothing is published.
- **Export**: Feeds tab (CSV/JSON); lookup results have export buttons.
- **Replica**: primary sets `SYNC_TOKEN`; replica sets `SYNC_FROM` and `SYNC_FROM_TOKEN`. Only settings are copied, connections stay local.

## Alerts
Settings > Connections > Alerts controls what is mailed. A problem is reported once when it has lasted `checks in a row` checks (5 min apart); mails are limited by `minutes between mails`. Defaults: drift and security alerts off, all-clear off. Stored in `state/alerts.json`.

## Backup to Cloudflare R2 (0.13.0)
wardwire's own data (users and passkeys, dashboard settings, audit log) lives in one Docker volume. If the host dies, it is gone. The backup copies it, **encrypted with your password**, into an R2 bucket. Lists, caches and geo databases are not saved (they are rebuilt).
1. Cloudflare dashboard > R2: create a bucket (e.g. `wardwire`). Under *Manage API tokens* create a token with *Object Read & Write* **for this bucket only**. Note the endpoint (`https://<account id>.r2.cloudflarestorage.com`), the access key ID and the secret access key (shown once).
2. Choose a backup password of at least 12 characters and **store it somewhere other than this server** (password manager). Without it no backup can be opened, by anyone.
3. Settings > Connections > Backup (R2): enter endpoint, bucket, both keys and the password, *Save*, *Test*. Then *Back up now* and *Check newest backup* (it downloads, decrypts and verifies; nothing is changed). Set `Back up daily` to `true` when satisfied.
4. **Limits:** newest 14 backups are kept (`BACKUP_KEEP`); the whole bucket is held under 5 GB (`BACKUP_MAX_GB`, never more than 5). The free tier of R2 is 10 GB, 1 million write and 10 million read operations a month; a backup of this size uses a tiny fraction. Cloudflare has no hard spending cap, so wardwire enforces the limit before every upload.
5. **Restore** (after a new install, with the same password): `docker exec -it wardwire python -m wardwire restore latest` (also: a key from the list, or the path of a downloaded `.wwbk` file). Then `docker restart wardwire`. The previous files are kept in `state/pre-restore-<time>/`.

## DoH blocking with UniFi (0.11.0)
1. UniFi: create an API key (Settings > Control Plane > Integrations, expiry Never). Enter it in wardwire: Settings > Connections > UniFi (`API key`, `URL https://10.0.0.1`, `Check certificate = false`, `DoH server group = wardwire-doh-ips`). Press **Test**.
2. Press **Preview**, then **Update groups now**. wardwire creates the group `wardwire-doh-ips` (about 1300 IPv4 addresses) and only ever changes that group. It refuses to replace a group with a list that is less than half the size.
3. In UniFi, create **the rule yourself**: Block, source zone Internal (Network Default), destination External, destination IP group `wardwire-doh-ips`, **port 443 only** (TCP/UDP). Do not block all ports: the list contains resolvers such as 1.1.1.1, 8.8.8.8 and 9.9.9.9. Keep `Allow DNS from Pi-holes` above it. Turn Flows Logging off on rules that matter for the guest portal (UniFi 11.1.61 broke the portal with it).
4. Optional: `UNIFI_AUTO=true` keeps the group current after every build (use `UNIFI_DRY_RUN=false` for real writes).

## UniFi dynamic blocking: setup
1. In UniFi create a local API key (Network > Integrations) or a local user with minimal rights. Enter it in Settings > Connections > UniFi.
2. Leave `Dry run` on `true`, press Test, then run `docker exec wardwire python -m wardwire unifi` and read the plan.
3. Set `Dry run` to `false`. The first sync creates the groups `wardwire`, `wardwire-2`, ... (5000 entries each, highest scores first).
4. In UniFi create one firewall rule (or zone policy) per group, destination = that group, action Block/Drop, from LAN and IoT to WAN. wardwire never creates rules.
5. Check the blocked counters of the rules after a day. Not tested against real UniFi hardware.

## ntfy and Telegram

Settings → Connections → Notifications: set `NTFY_URL` (full topic URL, optional `NTFY_TOKEN`) and/or `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`. Untick "Send e-mails" in Alerts to use only these. The container needs outbound access to the ntfy server / `api.telegram.org`. Telegram: create a bot with @BotFather, send it a message, then read your chat ID from `https://api.telegram.org/bot<token>/getUpdates`.

## Browser test (development)
`pip install playwright` and run `python3 tests/ui/check.py` (uses the installed Chrome; `CHROME=/path` to choose another).
It starts the real server with two fake Pi-holes on 127.0.0.1 and a tiny made-up country database (tests/ui/country.mmdb).
