# Changelog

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
