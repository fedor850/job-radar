"""Job alerts by e-mail: LinkedIn (a SECONDARY channel) and DER STANDARD (its only channel: the site closes its
job pages to servers, so the radar reads the e-mails of a "Suchagent" the owner subscribed to).

LinkedIn:

The owner saves LinkedIn searches with e-mail alerts; the Apps Script bridge returns those e-mails (action
"get_job_alerts", any Gmail category). Every job id from an alert becomes a RawJob with the SAME uid as the LinkedIn
scraper uses ("linkedin:<id>"), so:
  * a job the scraper already found is skipped silently (uid exists) — never sent twice;
  * a job the alert brings first goes through the normal pipeline (dedupe by company+title and by text against
    everything already sent, AI scoring, filters); when the scraper sees it later, the uid exists → skipped.
"""
from __future__ import annotations

import hashlib
import logging
import re
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup

from . import http
from .models import RawJob

log = logging.getLogger(__name__)

DS_SENDER = "marketplaces.derstandard.at"
_DS_JOB = re.compile(r"jobs\.derstandard\.at/[^\s\"'<>?#]*detail/([0-9a-f\-]{36})")
# links that must never be opened: opening them could change or delete the subscription
_DS_CONTROL = re.compile(r"abmeld|abbestell|löschen|loeschen|unsubscri|delete|cancel|bearbeit|verwalt|einstellung|"
                         r"datenschutz|impressum|bestätig|bestaetig|confirm|aktivier|alle jobs|weitere jobs", re.I)
_DS_BUTTON = re.compile(r"^(zum (job|inserat|stellenangebot)|job ansehen|ansehen|details?|jetzt (ansehen|bewerben)|"
                        r"mehr( erfahren| lesen)?|bewerben)\b.{0,10}$", re.I)

JOB_LINK = re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(?:[^/\s?]*-)?(\d{8,})")
VIEW = "https://www.linkedin.com/jobs/view/{id}/"
_NOISE = re.compile(
    r"^(view job|apply|easy apply|be an early applicant|actively (recruiting|hiring)|this company is actively|"
    r"promoted|\d+ (alumni|connections?|school alum)|.*\bapplicants?\b|.*\bago$|new$|top applicant|"
    r"your job alert|new jobs? match|see all jobs|-{3,}|={3,}|_{3,}|\.{3,}|https?://|unsubscribe|you are receiving|"
    r"manage (job )?alerts|.*job alert for|search for more|jobs similar to|get the new linkedin|linkedin corporation|"
    r"©|\d+\+? new jobs|.*\bresume\b|.*\bprofile\b$|salary|€|\$)", re.I)


def _clean(line: str) -> str:
    return re.sub(r"\s+", " ", line.replace("‌", "").replace(" ", " ")).strip(" \t-–|·•")


def parse_alert(body: str) -> list[dict]:
    """Extract jobs from the plain-text body of a LinkedIn job-alert e-mail.

    Layout per job (varies a bit): title / company / location / optional badges / "View job: <url>".
    We take the job id from the link and the 1–3 meaningful lines right above it (top → bottom = title,
    company, location). Title/company are refreshed from the LinkedIn page when the details are loaded."""
    lines = (body or "").splitlines()
    out: dict[str, dict] = {}
    for i, raw in enumerate(lines):
        m = JOB_LINK.search(raw)
        if not m:
            continue
        jid = m.group(1)
        if jid in out:
            continue
        ctx: list[str] = []
        j = i - 1
        while j >= 0 and len(ctx) < 3 and i - j <= 9:
            t = _clean(lines[j])
            j -= 1
            if not t:
                if ctx:  # blank line above the block → block starts here
                    break
                continue
            if JOB_LINK.search(t) or _NOISE.search(t) or len(t) > 140:
                if ctx:
                    break
                continue
            ctx.insert(0, t)
        # the text before the link on the same line ("Consulting Intern: https://…") also counts
        same = _clean(raw[: m.start()].rsplit("http", 1)[0]).rstrip(":")
        if same and not _NOISE.search(same) and not ctx:
            ctx = [same]
        title = ctx[0] if ctx else ""
        company = ctx[1] if len(ctx) > 1 else ""
        location = ctx[2] if len(ctx) > 2 else ""
        out[jid] = {"id": jid, "title": title, "company": company, "location": location}
    return list(out.values())


def alert_jobs(emails: list[dict]) -> list[RawJob]:
    jobs: dict[str, RawJob] = {}
    for e in emails:
        for j in parse_alert(e.get("body") or ""):
            if j["id"] in jobs or not j["title"]:
                continue
            jobs[j["id"]] = RawJob(
                source="linkedin", external_id=j["id"], title=j["title"], company=j["company"],
                location=j["location"] or "Vienna", url=VIEW.format(id=j["id"]),
                meta={"from_alert": True, "alert_subject": (e.get("subject") or "")[:120]}, needs_detail=True,
            )
    return list(jobs.values())


def _ds_resolve(url: str) -> str:
    """Follow a mail tracking redirect by hand until it points at a job ad; the job page itself is never opened."""
    for _ in range(3):
        if _DS_JOB.search(url) or _DS_CONTROL.search(unquote(url)):
            break
        try:
            r = http.session().get(url, allow_redirects=False, timeout=15)
        except Exception as e:  # noqa: BLE001
            log.info("alert link not resolved: %s", e)
            break
        nxt = r.headers.get("Location")
        if not nxt:
            break
        url = urljoin(url, nxt)
    return url


def _strings(node) -> list[str]:
    return [t for t in (_clean(x) for x in node.stripped_strings) if t and t.upper() not in ("NEU", "JOB-TIPP!")]


def parse_derstandard(html: str, resolve=_ds_resolve) -> list[dict]:
    """Jobs of a DER STANDARD "Suchagent" e-mail: one link (or button) per job inside a small card."""
    soup = BeautifulSoup(html or "", "lxml")
    found: list[tuple] = []
    for a in soup.find_all("a", href=True):
        href, text = a["href"], " ".join(_strings(a))
        host = urlsplit(href).netloc.lower()
        if not host or _DS_CONTROL.search(text) or len(text) < 3:
            continue
        direct = _DS_JOB.search(unquote(href))
        if not direct and not (("derstandard" in host or "awstrack" in host) and (len(text) >= 8
                                                                                or _DS_BUTTON.search(text))):
            continue
        url = unquote(href)[direct.start():] if direct else resolve(href)
        m = _DS_JOB.search(url)
        if not m:
            continue
        found.append((a, m.group(1), "https://" + url[m.start():].split("?")[0].split("&")[0]))
    out: dict[str, dict] = {}
    for a, jid, url in found:
        card = a
        while card.parent is not None and card.parent.name not in ("body", "html", "[document]"):
            if any(card.parent is not x and x is not a and other != jid and card.parent in x.parents
                   for x, other, _ in found):
                break
            card = card.parent
            if len(_strings(card)) >= 4:
                break
        parts = [t for t in _strings(card) if not _DS_BUTTON.search(t) and not _DS_CONTROL.search(t)]
        own = [t for t in _strings(a) if not _DS_BUTTON.search(t)]
        title = own[0] if own else (parts[0] if parts else "")
        rest = parts[parts.index(title) + 1:] if title in parts else [t for t in parts if t != title]
        if not title or jid in out:
            continue
        where = next((t for t in rest if re.search(r"\bwien\b|\b1\d{3}\b|home.?office|remote", t, re.I)), "")
        company = next((t for t in rest if t != where and "€" not in t), "")
        out[jid] = {"id": jid, "title": title[:200], "company": company, "location": where, "url": url,
                    "text": " · ".join([title, *rest])[:1500]}
    return list(out.values())


def is_derstandard(email: dict) -> bool:
    return DS_SENDER in (email.get("from") or "").lower()


def is_ds_service_mail(email: dict) -> bool:
    return bool(re.search(r"aktivier|bestätig|passwort|willkommen", email.get("subject") or "", re.I))


def derstandard_jobs(email: dict) -> list[RawJob]:
    out = []
    for j in parse_derstandard(email.get("html") or ""):
        jid = j["id"] or hashlib.sha1(j["title"].encode()).hexdigest()[:20]
        out.append(RawJob(
            source="derstandard", external_id=jid, title=j["title"], company=j["company"],
            location=j["location"] or "Wien", url=j["url"], description=j["text"],
            meta={"from_alert": True, "alert_subject": (email.get("subject") or "")[:120]}, needs_detail=True,
        ))
    return out
