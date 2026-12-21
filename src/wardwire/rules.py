"""Pi-hole domain rules managed by wardwire (allow/deny, exact/regex).

wardwire only ever touches rules whose comment starts with TAG. Rules created by hand in Pi-hole are listed
as "foreign" and never changed or deleted.

Input modes:
  domain  a plain domain or a top-level domain (".microsoft"). The regex (\\.|^)domain$ is generated.
  exact   exactly this domain, no subdomains (Pi-hole "exact" rule).
  regex   a raw regular expression (Pi-hole uses POSIX ERE; Python's re is only used as a sanity check).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

TAG = "wardwire"
MODES = ("domain", "exact", "regex")
TYPES = ("allow", "deny")
_DOMAIN_RE = re.compile(r"^(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\.)*[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?$")
_PROBES = ("example.com", "a.b.c.org", "pi-hole.net", "www.google.com", "x.de")


class RuleError(ValueError):
    pass


def clean_domain(value: str) -> str:
    v = (value or "").strip().lower().rstrip(".")
    if v.startswith("*."):
        v = v[2:]
    lead = v.startswith(".")
    core = v[1:] if lead else v
    if not core or len(core) > 253 or not _DOMAIN_RE.match(core):
        raise RuleError(f"'{value}' is not a valid domain")
    return core


def is_tld(core: str) -> bool:
    return "." not in core


def make_regex(core: str) -> str:
    return r"(\.|^)" + core.replace(".", r"\.") + "$"


def plan(rtype: str, mode: str, value: str) -> dict:
    """Validates the input and says what will be written to Pi-hole and whether it needs a confirmation."""
    if rtype not in TYPES:
        raise RuleError("type must be allow or deny")
    if mode not in MODES:
        raise RuleError("mode must be domain, exact or regex")
    value = (value or "").strip()
    if mode == "regex":
        if not value or len(value) > 500:
            raise RuleError("regex is empty or longer than 500 characters")
        try:
            rx = re.compile(value)
        except re.error as e:
            raise RuleError(f"regex does not compile: {e}") from e
        broad = sum(1 for p in _PROBES if rx.search(p)) >= 3
        return {"type": rtype, "mode": mode, "kind": "regex", "sent": value, "value": value, "tld": False,
                "broad": broad, "needs_confirm": rtype == "deny"}
    core = clean_domain(value)
    tld = is_tld(core)
    if mode == "exact" and tld:
        raise RuleError("an exact rule needs a full domain (use mode 'domain' for a top-level domain)")
    if mode == "domain":
        return {"type": rtype, "mode": mode, "kind": "regex", "sent": make_regex(core), "value": core, "tld": tld,
                "broad": tld, "needs_confirm": rtype == "deny" and tld}
    return {"type": rtype, "mode": mode, "kind": "exact", "sent": core, "value": core, "tld": False,
            "broad": False, "needs_confirm": False}


def is_ours(comment) -> bool:
    return isinstance(comment, str) and comment.startswith(TAG)


def comment_for(note: str = "") -> str:
    note = " ".join((note or "").split())[:100]
    return f"{TAG}: {note}" if note else TAG


# ---- state: what wardwire created (for the lookup and for the list view)
def _path(state_dir: Path) -> Path:
    return Path(state_dir) / "rules.json"


def load_state(state_dir) -> list[dict]:
    try:
        return json.loads(_path(state_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save_state(state_dir, items: list[dict]) -> None:
    p = _path(state_dir)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1), encoding="utf-8")
    tmp.replace(p)


def remember(state_dir, pl: dict, groups: list[str], note: str, user: str) -> None:
    items = [i for i in load_state(state_dir) if not (i["type"] == pl["type"] and i["mode"] == pl["mode"] and i["value"] == pl["value"])]
    items.append({"type": pl["type"], "mode": pl["mode"], "kind": pl["kind"], "sent": pl["sent"], "value": pl["value"],
                  "groups": groups, "note": note[:100], "by": user, "t": int(time.time())})
    save_state(state_dir, items)


def forget(state_dir, rtype: str, kind: str, sent: str) -> None:
    save_state(state_dir, [i for i in load_state(state_dir) if not (i["type"] == rtype and i["kind"] == kind and i["sent"] == sent)])


def covering(state_dir, domain: str) -> dict | None:
    """The first wardwire rule that covers this domain (allow rules first), or None. Python's re approximates ERE."""
    d = (domain or "").strip().lower().rstrip(".")
    items = sorted(load_state(state_dir), key=lambda i: i["type"] != "allow")
    for i in items:
        hit = False
        if i["mode"] == "exact":
            hit = d == i["value"]
        elif i["mode"] == "domain":
            hit = d == i["value"] or d.endswith("." + i["value"])
        else:
            try:
                hit = re.search(i["value"], d) is not None
            except re.error:
                hit = False
        if hit:
            return {"type": i["type"], "mode": i["mode"], "value": i["value"], "sent": i["sent"]}
    return None


def globs(pl: dict) -> list[str]:
    """Query-log patterns for the counts of a domain/exact plan (the domain itself and everything below it)."""
    if pl["mode"] == "exact":
        return [pl["value"]]
    return [pl["value"], "*." + pl["value"]]


def rule_matches(kind: str, pattern: str, domain: str) -> bool:
    """Does one Pi-hole rule (exact or regex) match a domain? Pi-hole uses POSIX ERE, Python's re is an approximation."""
    d = (domain or "").strip().lower().rstrip(".")
    pat = (pattern or "").strip()
    if not d or not pat:
        return False
    if kind == "exact":
        return d == pat.lower().rstrip(".")
    try:
        return re.search(pat, d, re.IGNORECASE) is not None
    except re.error:
        return False


def check_target(kind: str, text: str) -> None:
    """Validates the text of a rule that is moved to a new match kind (raises RuleError)."""
    if kind == "regex":
        if not text or len(text) > 500:
            raise RuleError("regex is empty or longer than 500 characters")
        try:
            re.compile(text)
        except re.error as e:
            raise RuleError(f"regex does not compile: {e}") from e
    elif kind == "exact":
        if is_tld(clean_domain(text)):
            raise RuleError("an exact rule needs a full domain")
    else:
        raise RuleError("kind must be exact or regex")


def retype(state_dir, rtype: str, kind: str, sent: str, new_type: str, new_kind: str) -> None:
    """Keeps wardwire's own list in step when one of its rules changes action or match kind."""
    items = load_state(state_dir)
    for i in items:
        if i["type"] == rtype and i["kind"] == kind and i["sent"] == sent:
            i["type"], i["kind"] = new_type, new_kind
            if new_kind != kind:
                i["mode"] = new_kind
                i["value"] = sent
    save_state(state_dir, items)
