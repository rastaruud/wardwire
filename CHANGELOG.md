# Changelog

## 0.23.1
- The chosen start page now opens directly; the Overview no longer shows for a moment first.

## 0.23.0
- Settings has a new section "My preferences": theme, start page, density, map style and map colours. They are saved on the server per account, as are the radar choices.
- Ctrl+K / Cmd+K (also the Search button at the top): go to a page, open a saved view, look up an IP or domain, switch light/dark, rebuild, edit the layout.
- Saved views: a page with its filters (Rules, Radar, Logs), saved by name from Ctrl+K.
- The unsaved-changes bar no longer covers the end of the page.
- Phone layout unchanged (no Search button there).

## 0.22.3
- Radar: the grey dot in the lower left corner is gone. Requests whose country is not known flash grey at home (no line).
- A refused save says why (for example "Not a domain: test123") instead of "HTTP 400".
- Times in the save toasts read CET/CEST; toasts no longer overlap the unsaved-changes bar.

## 0.22.2
- Fix: unsaved changes in Settings were never detected (0.22.0/0.22.1). Now: "Unsaved" chip, bar with Save / Discard, leave warning.
- Fix: saving one box (or muting alerts) no longer overwrites what you typed elsewhere in the same section.
- Fix: the Settings menu started below the content; short sections were pushed down the page.
- Fix: the Pi-hole page sometimes showed very narrow, overlapping node cards (the layout editor split them if the data arrived first).
- Fix: adding a new tag with the check mark closed the dropdown.
- Fix: switching the Overview to Radar (live) could stay empty for up to a minute; recent requests are now replayed at once.
- Fix: phone, alert checkboxes beside their text; fold arrows next to their heading.
- New: browser test of the whole dashboard (tests/ui/check.py): real server, two fake Pi-holes, four screen widths, delayed scripts.

## 0.22.1
- Settings: the section menu is a framed box with a "Settings" heading, clearly separated from the content. The unsaved marker is now an "Unsaved" chip.

## 0.22.0
- Settings: the section menu is now a column on the left (tablet/desktop); sections renamed Lists and build, Connections, Users and security, Backup and info. Rarely used cards (Minimum score, Dashboard layout) fold away.
- Save feedback: every saved settings action shows a toast with the time and zone ("Saved: Alert settings · 13:21 CET"); failures show a red toast.
- Unsaved changes in Lists and build and Connections: the card is marked "unsaved", a bar at the bottom offers Save and Discard, and leaving the Settings (or closing the tab) asks first.

## 0.21.6
- Fix: the Radar page showed no pulses (0.21.5 wrongly decided the page was hidden).
- Requests with an unknown country are a grey dot at the lower left corner without a trail line.
- Show dropdown (Radar): search box for the country list.
- Resized widgets: maps scale with the widget instead of being cut off.

## 0.21.5
- Layout editor: free placement. Drop a widget on the top or bottom edge of another to put it above or below (new row), on the left or right half to put it beside it.
- Resize grip ◢ at the bottom right of every widget in edit mode: drag for width (1-6 columns) and height (pixels); the content (map, chart, table) fills the widget; double-click resets the height. Phone layout unchanged.
- Multi-select dropdowns show "N selected" as soon as more than one entry is ticked.
- Live radar: every request is shown. Requests whose country is not known yet appear at the lower left corner instead of being dropped; the first load replays up to 80 requests; the server returns up to 1000 per poll.

## 0.21.4
- Radar page: the Home dropdown is gone. Blocked requests flash at the country of the browser language (fallback Switzerland).
- Overview: while the page is being edited (Edit button) and the map style is Radar (live), a "Radar settings" bar appears above the map with Live, Trails and Show. It shares the settings with the Radar page.

## 0.21.3
- Multi-select dropdowns (Radar "Show", Rules "Group" and "Tags"): checkbox on the left, text next to it, list left-aligned.

## 0.21.2
- Buttons that are links (Download, Account) now have their text centred like all other buttons.
- Radar page: "Show" is a dropdown with checkboxes: all origins or any number of countries (remembered). The Overview radar always shows all activity.
- Lists page: the Copy buttons are gone; hover an address to see "Click to copy", click to copy.
- Pi-hole rules: the Group field only appears when there is more than one group, as a dropdown with checkboxes. Tags (the note of a rule) are a dropdown of the tags already in use plus a box with ✓ / ✕ to add a new one.

## 0.21.1
- **One control size everywhere:** buttons, dropdowns and text fields are all 36 px high (small buttons 32, table buttons 28); primary and ghost buttons now have the same border, so Add and Check are exactly equal.
- **All dropdown arrows** have clear space to the right edge.
- **Map style Radar (live)** no longer offers "Map colours" (it has no effect there).
- **Radar page:** new "Show" dropdown: all origins or home country only.

## 0.21.0
- **Edit layout on every page** (Overview, Pi-hole, Radar, Feeds, Lists, Rules, Logs; tablet and desktop). The button at the top right of each page switches to edit mode: drag a widget by its ⠿ handle (or use ◀ ▶), resize it (⅓ ½ ⅔ full width), hide it with ✕, add hidden widgets back from "Add widget", or reset the page. Cards that used to sit side by side are now separate widgets.
- **The layout belongs to your account** and is stored on the server (`state/prefs.json`, new endpoint `/api/prefs`), so it follows you to other browsers. Every user, also read-only ones, has their own. Settings has "Reset all pages".
- The old per-browser Customize list is replaced; hidden widgets from it are taken over once. The phone layout is unchanged (single column in the original order; hidden widgets stay hidden). On narrow tablets (up to 900 px) widgets stack, the order still applies.

## 0.20.1
- Own lists: buttons and fields in the card sit level with each other; one wording for your entries: **own** (was "yours" / "mine").

## 0.20.0
- **Own-lists editor** (Feeds tab, card "Own lists", admin only). Works on the lists made from `block-<category>.txt` (e.g. socialmedia) as an overlay: the shipped file is never changed. You can add entries (paste many at once; a **Check** shows new, duplicate and unusable lines), switch single entries on or off, delete your own entries, see which entries are shipped and which are yours, reset a list to the shipped version, and **create new lists** (they publish `domains-<name>.txt`). Every change starts a rebuild.
- Settings export/import includes the overlay. A shipped list can still be replaced by a file in the config folder as before; the overlay applies on top of it.

## 0.19.4
- **Shrink guard can be approved.** A list that becomes much smaller than the published one (less than half) is held back; until now this could only be solved by hand, so an intended change (e.g. a feed moved out of a category) kept the old list forever. In the changes list on the Overview a held list now has **Accept the smaller list**; the next build publishes it (one time only).
- Editing, adding, removing or resetting a feed (URL, type, category, enabled) approves one shrink automatically, because you asked for that change. A feed that itself shrinks suspiciously is still rejected.

## 0.19.3
- **Fix: Overview radar was dead after switching tabs** (it only came back with F5). Returning to the Overview now polls at once and puts the overlay back on the map if needed.
- Export dropdown arrows moved further in from the border.

## 0.19.2
- **Fix: with Map style "Radar (live)" saved, the Overview showed no pulses after loading the page** until you reloaded or switched the style. The radar code loads after the first map drawing; it now attaches to the map as soon as it is there.
- The dropdown arrows in the Export row sit inside the field instead of at the border.

## 0.19.1
- **Fix: "Back to shipped values" was missing** after a change of weight or enabled only. A built-in feed now counts as edited (dot on Edit, reset button in the dialog) whenever any value differs from the shipped one, and the reset covers weight and enabled too. Values set back to the shipped value no longer leave an override.
- **Fix: the Radar tab sometimes stayed empty until F5.** If the Overview had loaded the Radar style first, the Radar tab skipped drawing its own map. It now draws whenever its map is empty.
- **Fix: the Download button in Export sat lower than the selects.**

## 0.19.0
- **Feeds editor.** Every feed row has an **Edit** button (replacing the weight prompt). The dialog changes URL, type, category, weight and enabled for **any** feed, built-in ones included. Changes to built-in feeds are stored as overrides in the dashboard settings (the shipped `feeds.yaml` is never touched), so they survive updates; a dot on the button marks an edited feed, and **Back to shipped values** undoes the URL/type/category override. Feeds you added can also be removed there; built-in feeds can be disabled.
- **Test before save.** Changing a URL or type, and adding a feed, first downloads and parses the source; saving is refused when nothing valid comes back. The preview shows entry count, size, how much is already blocked and a sample.
- The name of a feed is fixed (history and statistics hang on it). Export/import of settings includes the overrides.

## 0.18.2
- **Radar on the Overview is readable:** in Radar style the land is drawn neutral grey instead of the red/amber palette (which hid the pulses), and the lines and dots are thicker and clearer.

## 0.18.1
- **"Radar (live)" is now a map style on the Overview.** The Map style list is Shaded or Radar; Bubbles and Cartogram are gone (a saved choice of them falls back to Shaded). With Radar, the main Overview map shows the live pulses (same data and Live switch as the Radar tab; admin only). The DNS map always stays shaded.

## 0.18.0
- **Map styles.** All world maps (Overview "blocked IPs", "Where your clients connect") now use the Equal Earth projection and have a **Map style** switch. The choice is remembered in the browser.
- **Click a country** (mouse or keyboard) to open a side panel. DNS map: the top domains there with Look up / Block / Allow buttons (asks first). Blocked-IP map: networks and feeds behind that country.
- **New Radar tab (admin only; phone: in the Menu).** Pulses on the map for requests your Pi-holes answered: green allowed (placed at the destination country), red blocked (flash at "home", because blocked requests have no address), yellow first contact with a country. Replay mode (default) asks once a minute; the **Live** switch asks every 10 s. The server never queries a Pi-hole more often than every 4 s.
- **Collapsible request log** below the map: allowed or blocked, by which list or rule, client (can be hidden), Pi-hole. Click a row to edit the rule right there (the Rules editor opens), allow or block the domain, or look it up. Times in your browser's time zone.
- The Rules dialogs now work from every tab.

## 0.17.2
- The buttons in the Rules dialogs (OK/Cancel question, Edit rule) now have the same size; the grey Cancel button was smaller than the green one.

## 0.17.1
- **Fix: the Rules list stayed empty after reloading the page (F5) on the Rules tab** (the page size was restored, but the list only loaded after switching tabs). The panels are now told once more about the open tab after the page has loaded, which also covers Pi-hole, Logs and Settings.
- **Enabling or disabling a rule always asks first.** The Enabled/Disabled button in the table opens an OK/Cancel question for every rule (wardwire-made ones too; hand-made ones say so). The questions in the Rules tab are now wardwire's own dialogs instead of browser pop-ups, so they also appear when the browser has switched pop-ups off for the site (the likely reason the hand-made rule asked nothing during the 0.17.0 test). Deleting a rule uses the same dialog.

## 0.17.0
- **The Rules tab lists every Pi-hole rule, like Pi-hole's own list.** Both Pi-holes are merged into one table (one row per rule), including the 200+ rules made by hand. Choose how many entries to show (**10, 25 or 100**, remembered in the browser; default 25), page through them, sort by rule, action, match or status, and filter by text, action, match, who made the rule (wardwire or by hand) and status. Rules that differ between the two Pi-holes (missing on one, or a different group, comment or enabled state) carry a "differs" marker; the filter "Show → Differs between Pi-holes" lists them.
- **Edit any rule from there.** The Edit dialog changes enabled/disabled, groups and comment, and can move a rule between **Allow and Block** and between **Exact and Regex** (the text is used as it is; wardwire says so). The rule text itself is read-only: to change it, delete the rule and add a new one. Changes go to all Pi-holes or to one. The Enabled button in the table flips a rule at once. If Pi-hole does not accept a move through its update call, wardwire deletes and re-adds the rule with the same comment, groups and enabled state. A rule that already exists at the target is never overwritten.
- **Rules made by hand can be edited and deleted, but only after you confirm.** The dialog asks you to tick a box, delete always asks again, and the server refuses a change to a hand-made rule without the `confirmed` flag. Turning a rule into a regex block or enabling a regex block asks once more. wardwire-created rules keep their `wardwire` tag when you edit the comment; hand-made rules stay untagged.
- **The Overview lookup shows the matching Pi-hole rules** (admins only), allow rules first, with action, match, who made them, comment and the Pi-holes they are on, plus an **Open in Rules** link that opens the Rules tab with the search filled in. This covers rules made by hand too. Regex matching uses Python's regex, an approximation of the POSIX matching Pi-hole uses; the page says so.
- New audit entries `rules-update` and `rules-delete` (the entry says when the rule was made by hand). No new settings or variables.

## 0.16.1
- **New desktop layout: the menu is a sidebar on the left** (screens wider than 700 px), grouped as Overview, Watch (Pi-hole, Logs), Block (Feeds, Lists, Rules) and Configure (Settings). The logo moved into the sidebar. "Collapse menu" at the bottom shrinks it to an icon rail; the choice is remembered in the browser.
- **The Customize button only shows on the Overview** (at the bottom of the sidebar). Its panel closes when you leave the Overview.
- **Phones are unchanged** (bottom bar and Menu sheet). The Rules tab, which appeared in the phone's bottom bar with 0.16.0 and had no icon, is back in the Menu sheet only, like Lists, Logs and Settings.
- The Rules form uses the same form layout as the feed form.

## 0.16.0
- **New "Rules" tab: Pi-hole domain rules from wardwire.** Allow or block a domain in Pi-hole (exact or regex rules) without opening Pi-hole. Type a plain domain and wardwire writes the regex `(\.|^)domain$` for you; a second input mode takes a raw regex, a third an exact domain only. Rules are written to the chosen Pi-hole(s) (default: all) and to the chosen group(s) (default: Default).
- **Only wardwire's own rules are touched.** Every rule gets the comment `wardwire` (plus your note). Rules made by hand in Pi-hole are counted but never changed or deleted; an identical hand-made rule is left alone and reported.
- **Confirmation before risky blocks.** A regex block or a top-level-domain block asks first and shows the queries of the last 24 hours and the last 30 days, summed over the Pi-holes. Counts for plain domains come from the query log (exact); counts for a hand-typed regex come from a capped scan and are marked as lower bounds. If Pi-hole keeps fewer than 30 days of history the 30-day number is marked as too low. The server enforces the question (`confirmed` flag), not only the page.
- **Allow rules no longer downgrade wildcards.** An allow rule lives in Pi-hole, not in the generated lists, so `||microsoft^` stays a wildcard while `cloud.microsoft` is allowed by a rule (Pi-hole applies allow rules first).
- The Lookup shows when a wardwire rule covers the name.
- State is kept in `state/rules.json`. No new variables.

## 0.15.0
- **Manual "Always block" entries are wildcards.** An entry such as `example.com` is now written as `||example.com^` in `domains-custom.txt`, so Pi-hole blocks all of its subdomains too (like the own block lists and the adblock feeds). `LIST_WILDCARD=false` still returns to plain output. An allowlisted subdomain below a manual block still downgrades the wildcard to a plain entry; the allowlist always wins.
- **The Lookup understands wildcards.** A subdomain of a wildcard entry (also of a whole top-level domain such as `||tracker^`) is shown as blocked, with the note which wildcard covers it. A parent that is only listed as an exact entry still shows as "parent listed" (its subdomains are not covered). The lookup database gets a `wild` column; a database from 0.14.x keeps working until the next build.
- The Always block text in Settings now says that subdomains are included.

## 0.14.2
- `block-socialmedia.txt`: all of Duolingo (`duolingo.com`, `duolingo.cn`, plus the `.duolingo` top-level domain) and Adobe's own domains (`adobelogin.com`, `adobedtm.com`, `adobecc.com`, `acrobat.com` and the rest of Adobe's network-endpoint list, plus the Adobe analytics domains `demdex.net`, `omtrdc.net`, `2o7.net`).

## 0.14.1
- **Own block lists**: a file `block-<category>.txt` in the config folder (or the bundled one) becomes the list `domains-<category>.txt`. Included: `block-socialmedia.txt` -> `domains-socialmedia.txt` (social networks, TikTok/ByteDance, session recording, vendor telemetry, Adobe, `dns.google`, and the top-level domains `.tracker`, `.duolingo`, `.microsoft`). Every entry includes its subdomains; `.tld` blocks a whole top-level domain (common ones like `.com` are refused). The allowlist still wins.
- The default feed `hagezi-fake` is removed (it was 100 % contained in other feeds).
- Unusable lines in a local list are ignored and logged.

## 0.14.0
- **Wildcards stay wildcards.** Entries that come from adblock sources as `||domain^` (HaGeZi, OISD, ...) are now written as `||domain^` in `domains-*.txt`. Pi-hole blocks these with all their subdomains, exactly like the original lists did. Before, wardwire wrote plain domains, so subdomains such as `x7.eu.adnetwork.com` were no longer blocked and ads came back (e.g. in mobile games). Entries from hosts files and plain domain lists stay exact.
- A wildcard entry makes the exact entries below it unnecessary, they are left out (smaller lists). A wildcard is written as a plain entry instead when an allowlisted subdomain would otherwise be blocked by it.
- `LIST_WILDCARD=false` returns to the old plain output (for tools other than Pi-hole). Default: on.
- Overview "Security" panel understands the new notation.

## 0.13.1
- Overview > Delivery shows the list addresses with the address you set in *Settings > Connections > Lists for Pi-hole* (`LIST_BASE_URL`, e.g. the direct http address of the container). Without it the addresses are derived from the page address (often the https proxy name, which Pi-hole should not use) and a hint says so.
- `/lists` (without a file name) now returns the list of available files instead of "Authentication required".

## 0.13.0
- **Encrypted backup to Cloudflare R2** (or any S3-compatible bucket): Settings > Connections > Backup (R2). Saves the login database (users, passkeys), the dashboard settings and the audit log, encrypted with your own password (AES-256-GCM, key from scrypt). Buttons *Back up now* and *Check newest backup* (downloads, decrypts and verifies the newest one, applies nothing), download of each backup file, optional daily automatic backup (`BACKUP_AUTO`).
- Keeps the newest `BACKUP_KEEP` backups (default 14). **Hard size limit for the whole bucket** (`BACKUP_MAX_GB`, default and maximum 5 GB): checked before every upload; the oldest backups are removed to make room, and the upload is refused rather than going over. R2 itself has no spending cap, so this is enforced here.
- Restore is a command line action: `docker exec -it wardwire python -m wardwire restore latest` (or a key, or a downloaded `.wwbk` file) stages the files; the next start applies them and keeps the previous ones in `state/pre-restore-*`.
- A failed automatic backup is reported through webhook, ntfy and Telegram (once a day).
- UniFi settings form: fields line up again.
- `portainer-stack.yml` no longer pre-fills your own services: SMTP host/port and the mail sender/recipient are empty (set them in Settings > Connections or in Portainer). New variables are added empty.
- `portainer-stack.yml` no longer pre-fills your own services: SMTP host/port and the mail sender/recipient are empty (set them in Settings > Connections or in Portainer). New variables are added empty.

## 0.12.0
- UniFi: optional second address `UNIFI_URL_FALLBACK` (plus `UNIFI_VERIFY_TLS_FALLBACK`, e.g. Traefik name first with a valid certificate, then `https://10.0.0.1` with `false`). It is only used when the first address cannot be reached (connection error or timeout); a 401/403 answer from the console does not switch. Test and status line say "via fallback address". Settable in Settings > Connections > UniFi.

## 0.11.0
- UniFi: Settings > Connections > UniFi now has **Preview** (shows what would change, writes nothing) and **Update groups now** (writes). Last result is shown there.
- UniFi: the DoH server group (`UNIFI_GROUP_DOH`, default `wardwire-doh-ips`) is the main use. The security-IP group is optional (`UNIFI_GROUP=-` switches it off). wardwire only ever changes the groups named in its settings.
- UniFi: new switch `UNIFI_AUTO` (default `false`): update automatically after every build. Automatic runs obey `UNIFI_DRY_RUN`; the button always writes. **Behaviour change:** earlier versions synced after every build as soon as `UNIFI_URL` was set.
- UniFi: `UNIFI_VERIFY_TLS` and `UNIFI_API_KEY` can now be set in the dashboard (the UDM's certificate is self-signed: `false`).
- The status of the last run is stored in `state/unifi-last.json` (no secrets); button actions are in the audit log.

## 0.10.0
- Pi-hole: "Enable" only appears when blocking is off; Pause/Disable only when it is on.
- Pi-hole: blocked queries are now a line chart (last 24 h) with a dashed line for the 24 h before, hover numbers and a numbers table. Hourly values are kept for 9 days.
- Lookup: the "Is it blocked?" box is merged into the lookup; every domain lookup also shows the live DNS answer of both Pi-holes and the VIP.
- Feed overlap: lists feeds that are 90 % or more covered by another feed.
- Notifications: ntfy (NTFY_URL, NTFY_TOKEN) and Telegram (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID) as channels, switchable per channel in Alerts (untick "Send e-mails" to use only these).

## 0.9.0
- **Fix:** the build loop crashed at start (`sync` was not imported), so no scheduled build ran since 0.6.0. A regression test now covers it.
- New **Logs** tab (admins only): last 2000 lines, filter by level, area and search, live updates, download. Passwords and tokens are hidden. Kept in `state/wardwire-log.jsonl`.
- The "next build is overdue" notice links to the Logs.

## 0.8.0
- Settings tidy-up: only secondary cards (Sessions, Audit log, Backup, Changelog, Replica) fold; equal-size tiles and cards; new "Dashboard layout" card in Settings (same as the Customize button); aligned form fields.

## 0.7.0
- UniFi: lists are split into groups of at most 5000 entries (`wardwire`, `wardwire-2`, ...); missing groups are created on the first real sync; optional API key (`UNIFI_API_KEY`) instead of user and password.
- Phone: compact key figures in one row. The header now says "building now" or "next build is overdue" instead of a stuck 00:00:00.
- Phone layout like an app: bottom bar with icons (Overview, Pi-hole, Feeds, Menu), menu sheet (Lists, Settings, Customize, Account, theme, sign out), bell for alert settings, and a status banner ("All good" or what needs you).
- Alerts (Settings > Connections): choose which problem types are reported, mail and/or webhook, checks in a row, minutes between mails, drift/security thresholds, mute for 1/24 h. Far fewer mails: numbers changing in a message no longer count as a new problem, drift and security alerts are off by default, all-clear mails are opt-in.
- Settings reorganised: sub-tabs (General, Connections, Users and security, Info and backup), collapsible cards, and connection tiles that open a form overlay.
- Pi-hole description (e.g. "Pi-hole 1 (RaspberryPI)"), set in Connections or via PIHOLE_1_DESC / PIHOLE_2_DESC.

## 0.6.0
- Several users with roles: admin or read-only viewer (Settings > Users).
- Pi-hole groups and clients: assign devices and adlists to groups from the dashboard.
- "Preview build": shows what would change before anything is published.
- Automatic quarantine: feeds that grow >2x or contain many allowlisted domains are held back until approved.
- Last 7 days panel: added/removed per day and newly blocked entries.
- Export blocklists (CSV/JSON) and lookup results.
- Map of where clients really connect (Pi-hole top permitted domains).
- Replica mode: a second instance copies settings (SYNC_TOKEN, SYNC_FROM, SYNC_FROM_TOKEN).

## 0.5.0
- Lookup moved to the Overview. New **Customize** button: show or hide every widget (saved per browser).
- Phone layout: bottom tab bar, two-column tiles, single-column cards.
- **Connections** in Settings: Pi-hole 1/2 + VIP, mail, UniFi, tokens, webhook / Uptime Kuma, each with a Test button. Values saved there override the Portainer variables; passwords are never shown again.
- Pi-hole tab: pause / enable blocking per node or all, run gravity, blocked-queries-per-hour heatmap, "Is it blocked?" DNS test against both nodes and the VIP.
- VIP holder is found by trying the nodes' passwords, so no separate VIP password is needed.
- Feeds: "Hits 24 h" column marks feeds that contributed no blocked query in the last 24 h (sample based).
- Webhook (JSON POST) and Uptime Kuma push heartbeat next to the mail alerts.

## 0.4.0
- Dashboard split into tabs: Overview, Pi-hole, Lookup, Feeds, Lists, Settings.
- New muted colour scheme (grey surfaces, red/amber/teal/green tiles); selectable map palette.
- Pi-hole tab: status of both nodes, which node holds the VIP, adlist/gravity drift, top blocked domains and clients, security hits per client. Mail alert when something changes.
- Settings in the dashboard: add / disable / remove feeds (with a test download), always-allow and always-block lists, minimum score per category, export / import, "Rebuild now".
- Lookup: "why is it blocked" explanation, domain-age badge, first / last seen for IPs, one-click "false positive: always allow".
- Feed rating (unique entries per feed), IPv6 UniFi list and optional IPv6 group sync, newest threats first in the UniFi list.
- Optional `LIST_TOKEN` for the list URLs and `METRICS_TOKEN` for a Prometheus `/metrics` endpoint.
- Sessions overview and audit log.

## 0.3.0
- Version in the footer with update check, rsync in ww-push.sh.

## 0.2.0
- English UI, login with password + TOTP + passkeys, mail alerts, DNS / RDAP lookup, logo, dark mode, Checks workflow.

## 0.1.0
- First version: feeds, scoring, lists for Pi-hole and UniFi, dashboard.
