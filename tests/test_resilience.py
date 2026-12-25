"""Source resilience (Nov 2026): one-off failures must not lose jobs.

Covers the shared HTTP layer (network errors, 5xx, random 403/202, empty JSON), "keep what was fetched" in the sources,
sites that must not forget an ad after a timeout, the JOIN layout change, ZBP's browser fallback and the back-off
for jobs whose page could not be opened."""
import asyncio
import os
import sys
from datetime import timedelta

import pytest
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from jobradar import http  # noqa: E402
from jobradar.db import DB  # noqa: E402
from jobradar.models import RawJob  # noqa: E402
from jobradar.pipeline import Pipeline  # noqa: E402
from jobradar.sources import boards_extra, karriere, willhaben, zbp  # noqa: E402
from jobradar.sources.base import Source  # noqa: E402
from jobradar.sources.sites import SiteSource  # noqa: E402
from jobradar.util import iso, now_utc  # noqa: E402


class Resp:
    def __init__(self, status=200, text="", headers=None, payload=None):
        self.status_code, self.text, self.headers, self._p = status, text, headers or {}, payload
        self.encoding = "utf-8"

    def json(self):
        if self._p is not None:
            return self._p
        import json
        return json.loads(self.text)


class Seq:
    """Fake requests.Session: a list of outcomes (Resp or exception) used in order; the last one repeats."""

    def __init__(self, outcomes):
        self.outcomes, self.calls = outcomes, 0

    def request(self, method, url, timeout=None, **kw):
        o = self.outcomes[min(self.calls, len(self.outcomes) - 1)]
        self.calls += 1
        if isinstance(o, Exception):
            raise o
        return o


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    sleeps = []
    monkeypatch.setattr(http.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr("time.sleep", lambda s: sleeps.append(s))
    return sleeps


def use(monkeypatch, outcomes):
    s = Seq(outcomes)
    monkeypatch.setattr(http, "session", lambda: s)
    return s


# ------------------------------------------------------------------------------------------------ http layer
def test_connection_error_is_retried_once(monkeypatch):
    s = use(monkeypatch, [requests.exceptions.ReadTimeout("slow"), Resp(200, "ok")])
    assert http.get("https://x").text == "ok" and s.calls == 2


def test_half_read_body_is_retried(monkeypatch):
    s = use(monkeypatch, [requests.exceptions.ChunkedEncodingError("IncompleteRead"), Resp(200, "ok")])
    assert http.get("https://x").text == "ok" and s.calls == 2


def test_network_error_twice_raises(monkeypatch):
    s = use(monkeypatch, [requests.exceptions.ConnectionError("down")])
    with pytest.raises(requests.exceptions.ConnectionError):
        http.get("https://x")
    assert s.calls == 2
    s2 = use(monkeypatch, [requests.exceptions.ConnectionError("down")])
    with pytest.raises(requests.exceptions.ConnectionError):
        http.get("https://x", retry_net=0)
    assert s2.calls == 1


def test_5xx_retried_once_then_raised(monkeypatch):
    s = use(monkeypatch, [Resp(503), Resp(200, "ok")])
    assert http.get("https://x").text == "ok" and s.calls == 2
    s2 = use(monkeypatch, [Resp(502)])
    with pytest.raises(http.HttpError) as e:
        http.get("https://x")
    assert e.value.status == 502 and s2.calls == 2


def test_404_is_never_retried(monkeypatch):
    s = use(monkeypatch, [Resp(404)])
    with pytest.raises(http.HttpError):
        http.get("https://x")
    assert s.calls == 1


def test_random_403_is_retried_with_a_fresh_session(monkeypatch):
    resets = []
    monkeypatch.setattr(http, "reset_session", lambda: resets.append(1))
    s = use(monkeypatch, [Resp(403), Resp(200, "ok")])
    assert http.get("https://x", retry_block=(403,)).text == "ok" and s.calls == 2 and resets == [1]
    s2 = use(monkeypatch, [Resp(403)])
    with pytest.raises(http.HttpError):  # a permanent block: one retry only, then the error
        http.get("https://x", retry_block=(403,))
    assert s2.calls == 2
    s3 = use(monkeypatch, [Resp(403)])
    with pytest.raises(http.HttpError):  # default: no retry for 403
        http.get("https://x")
    assert s3.calls == 1


def test_202_challenge_retry_and_ok_wins(monkeypatch):
    s = use(monkeypatch, [Resp(202), Resp(200, "page")])
    assert http.get("https://x", ok=(200, 404), retry_block=(202, 403)).text == "page" and s.calls == 2
    s2 = use(monkeypatch, [Resp(404)])
    assert http.get("https://x", ok=(200, 404), retry_block=(202, 403)).status_code == 404 and s2.calls == 1


def test_empty_json_body_is_fetched_again(monkeypatch):
    s = use(monkeypatch, [Resp(200, ""), Resp(200, '{"a": 1}')])
    assert http.get_json("https://x") == {"a": 1} and s.calls == 2
    s2 = use(monkeypatch, [Resp(200, "<html>")])
    with pytest.raises(ValueError):
        http.post_json("https://x", {})
    assert s2.calls == 2


def test_reset_session_gives_a_new_session():
    a = http.session()
    http.reset_session()
    assert http.session() is not a


# ------------------------------------------------------------------------------------------------ base helper
class Dummy(Source):
    name = "dummy"


def test_finish_raises_only_when_nothing_was_fetched():
    d = Dummy(None)
    d.begin()
    d.note_error(RuntimeError("boom"), "page 2")
    job = RawJob("dummy", "1", "Intern", "ACME")
    assert d.finish([job]) == [job]
    with pytest.raises(RuntimeError):
        d.finish([])
    d.begin()  # a new run forgets the old errors
    assert d.finish([]) == []


# ------------------------------------------------------------------------------------------------ sources
def test_karriere_keeps_page_1_when_page_2_fails(monkeypatch):
    item = {"jobsItem": {"id": 7, "title": "Intern", "company": {"name": "ACME"}, "locations": [], "link": "u"}}
    page1 = {"data": {"jobsSearchList": {"activeItems": {"items": [item]}}}}

    def fake(url, **kw):
        if "page=1" in url:
            return page1
        raise http.HttpError(403, url)

    monkeypatch.setattr(karriere.http, "get_json", fake)
    got = karriere.KarriereSource(None, {"pages": 3}).fetch()
    assert [j.external_id for j in got] == ["7"]


def test_karriere_first_page_failure_is_an_error(monkeypatch):
    def fake(url, **kw):
        raise http.HttpError(503, url)

    monkeypatch.setattr(karriere.http, "get_json", fake)
    with pytest.raises(http.HttpError):
        karriere.KarriereSource(None, {"pages": 3}).fetch()


def test_willhaben_keeps_earlier_pages_and_retries_403(monkeypatch):
    html = ('<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"jobsSearchResultRoot":'
            '{"data":{"entries":[{"id":"5","title":"Werkstudent","company":{"title":"ACME"}}]}}}}}</script>')
    seen = []

    def fake_get(url, **kw):
        seen.append(kw.get("retry_block"))
        if "page=1" in url:
            return Resp(200, html)
        raise http.HttpError(403, url)

    monkeypatch.setattr(willhaben.http, "get", fake_get)
    got = willhaben.WillhabenSource(None, {"pages": 3}).fetch()
    assert [j.external_id for j in got] == ["5"] and all(b == (403,) for b in seen)


LIST_HTML = '<a href="/jobs/ok-100000">a</a><a href="/jobs/bad-200000">b</a>'
SITE = {"name": "xingtest", "urls": ["https://x/list?p={page}"], "pages": 2,
        "link": r'href="(?P<url>/jobs/[a-z]+-(?P<id>\d{6}))"', "detail": "https://x{url}", "vienna_only": False}


def site(monkeypatch, getter, db=None):
    monkeypatch.setattr("jobradar.sources.sites.http.get", getter)
    return SiteSource(None, dict(SITE), db=db)


def test_site_list_page_failure_does_not_lose_the_other_page(monkeypatch):
    def getter(url, **kw):
        if "p=1" in url:
            raise http.HttpError(202, url)
        if "/list" in url:
            return Resp(200, LIST_HTML)
        return Resp(200, "<html><h1>Title</h1><main>" + "text " * 100 + "</main></html>")

    jobs = site(monkeypatch, getter).fetch()
    assert {j.external_id for j in jobs} == {"100000", "200000"} and not any(j.meta.get("drop") for j in jobs)


def test_site_all_list_pages_failing_raises(monkeypatch):
    def getter(url, **kw):
        raise http.HttpError(202, url)

    with pytest.raises(http.HttpError):
        site(monkeypatch, getter).fetch()


def test_site_timeout_on_detail_is_not_remembered_as_dropped(monkeypatch):
    """A timeout/429 on the ad page used to be stored as 'dropped' → the ad was lost for good."""
    def getter(url, **kw):
        if "/list" in url:
            return Resp(200, LIST_HTML)
        raise requests.exceptions.ReadTimeout("slow")

    jobs = site(monkeypatch, getter).fetch()
    assert jobs == []  # nothing returned → nothing stored → fetched again on the next run


def test_site_404_on_detail_is_dropped(monkeypatch):
    def getter(url, **kw):
        if "/list" in url:
            return Resp(200, '<a href="/jobs/gone-300000">a</a>')
        return Resp(404)

    jobs = site(monkeypatch, getter).fetch()
    assert len(jobs) == 1 and jobs[0].meta.get("drop")


def test_site_stops_after_five_transient_detail_failures(monkeypatch):
    calls = []
    links = "".join(f'<a href="/jobs/x-{100000 + i}">a</a>' for i in range(20))

    def getter(url, **kw):
        if "/list" in url:
            return Resp(200, links)
        calls.append(url)
        raise http.HttpError(429, url)

    site(monkeypatch, getter).fetch()
    assert len(calls) == 5


# ------------------------------------------------------------------------------------------------ JOIN
def test_join_board_reads_the_embedded_page_data(monkeypatch):
    def page(n):
        data = ('{"pageData":{"jobs":{"items":[{"id":%d,"idParam":"%d-sales","title":"Sales Intern","city":'
                '{"cityName":"Vienna","countryName":"Austria"}}],"pagination":{"pageCount":2}}}}') % (n, n)
        return Resp(200, f'<script type="application/json" id="island-page-data">{data}</script>')

    monkeypatch.setattr(boards_extra.http, "get", lambda url, **kw: page(2 if "page=2" in url else 1))
    got = boards_extra.join("acme", {}, "Acme")
    assert [j.external_id for j in got] == ["1", "2"] and got[0].url == "https://join.com/companies/acme/1-sales"


def test_join_board_reports_a_changed_layout(monkeypatch):
    monkeypatch.setattr(boards_extra.http, "get", lambda url, **kw: Resp(200, "<html></html>"))
    with pytest.raises(RuntimeError):
        boards_extra.join("acme", {}, "Acme")


# ------------------------------------------------------------------------------------------------ ZBP
CARD = '<div><div><div><div><a href="/de/jobs/detail/?id={id}">Werkstudent</a><span>ACME</span></div></div></div></div>'
JOB_ID = "0123456789abcdef0123456789abcdef"


def zbp_source(monkeypatch, browser):
    monkeypatch.setattr(zbp.http, "get", lambda url, **kw: Resp(200, "<html>no jobs rendered</html>"))
    s = zbp.ZbpSource(None, {})
    monkeypatch.setattr(zbp.ZbpSource, "_browser_pages", browser)
    return s


def test_zbp_browser_is_retried_after_a_crash(monkeypatch):
    attempts = []

    def browser(self, max_pages, pages):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("Target page, context or browser has been closed")
        pages.append(CARD.format(id=JOB_ID))

    got = zbp_source(monkeypatch, browser).fetch()
    assert len(attempts) == 2 and [j.external_id for j in got] == [JOB_ID]


def test_zbp_keeps_pages_read_before_an_error(monkeypatch):
    attempts = []

    def browser(self, max_pages, pages):
        attempts.append(1)
        pages.append(CARD.format(id=JOB_ID))
        raise RuntimeError("page 2 never loaded")

    got = zbp_source(monkeypatch, browser).fetch()
    assert len(attempts) == 1 and len(got) == 1


def test_zbp_two_failures_without_pages_raise(monkeypatch):
    def browser(self, max_pages, pages):
        raise RuntimeError("no list")

    with pytest.raises(RuntimeError):
        zbp_source(monkeypatch, browser).fetch()


# ------------------------------------------------------------------------------------------------ retry back-off
@pytest.fixture
def pipe(tmp_path):
    db = DB(tmp_path / "t.sqlite3")
    p = Pipeline.__new__(Pipeline)
    p.db = db
    p.sources = {"karriere": object()}
    p.evaluated = []

    async def evaluate(job_id, raw, name, silent=False, backfill=False):
        p.evaluated.append(job_id)
        db.update_job(job_id, stage="error", reason="HttpError: HTTP 503")  # still failing
        return "error"

    p.evaluate = evaluate
    return p


def error_job(db, minutes_ago, attempts):
    raw = RawJob("karriere", f"id{minutes_ago}-{attempts}", "Intern", "ACME", url="u")
    jid = db.insert_job(raw, f"fp{minutes_ago}{attempts}", stage="error", reason="HttpError: HTTP 503")
    meta = {"attempts": attempts}
    db.update_job(jid, meta=meta)
    db.execute("UPDATE jobs SET updated=? WHERE id=?", (iso(now_utc() - timedelta(minutes=minutes_ago)), jid))
    return jid


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_failed_page_is_retried_with_growing_gaps(pipe):
    due = error_job(pipe.db, 30, 2)  # 3rd attempt needs a 10-min gap → due
    early = error_job(pipe.db, 12, 4)  # 5th attempt needs 40 min → not yet
    run(pipe.retry_errors())
    assert pipe.evaluated == [due]
    assert pipe.db.get_job(early)["stage"] == "error"  # waiting, no attempt spent
    assert (pipe.db.get_job(early)["meta"] or {}).get("attempts") == 4


def test_job_survives_hours_of_outage_but_is_finally_written_off(pipe):
    survivor = error_job(pipe.db, 300, 5)  # 6th attempt after 5 h of trouble: still tried
    dead = error_job(pipe.db, 300, 8)  # 9th attempt: written off
    run(pipe.retry_errors())
    assert pipe.evaluated == [survivor] and pipe.db.get_job(dead)["stage"] == "failed"


def test_waiting_jobs_do_not_block_due_ones(pipe):
    for i in range(60):  # 60 jobs still in back-off must not use up the batch
        error_job(pipe.db, 6 + i % 3, 6)
    due = error_job(pipe.db, 400, 1)
    run(pipe.retry_errors())
    assert due in pipe.evaluated


# ------------------------------------------------------------------------------------------------ broken-site alert
def test_failing_boards_query(tmp_path):
    db = DB(tmp_path / "b.sqlite3")
    db.upsert_board("join", "dead", "Dead Co", "seed", {})
    db.upsert_board("join", "fine", "Fine Co", "seed", {})
    bid = db.one("SELECT id FROM boards WHERE key='dead'")["id"]
    for _ in range(31):
        db.board_result(bid, False, "KeyError: 'x'")
    assert [b["key"] for b in db.failing_boards(30)] == ["dead"]
    db.board_result(bid, True)
    assert db.failing_boards(30) == []


def test_rate_limits_never_disable_a_learned_board(tmp_path):
    db = DB(tmp_path / "x.sqlite3")
    db.upsert_board("workday", "a/b", "A", "learned", {})
    db.upsert_board("join", "gone", "G", "learned", {})
    ids = {b["key"]: b["id"] for b in db.boards()}
    for _ in range(40):
        db.board_result(ids["a/b"], False, "HttpError: HTTP 429 for https://x")
        db.board_result(ids["gone"], False, "HttpError: HTTP 404 for https://x")
    assert [b["key"] for b in db.boards()] == ["a/b"]


def test_rate_limited_system_is_rotated(tmp_path):
    from jobradar.sources.boards import BoardsSource

    db = DB(tmp_path / "x.sqlite3")
    for i in range(5):
        db.upsert_board("workday", f"t{i}/s", "A", "learned", {})
    db.upsert_board("lever", "x", "X", "learned", {})
    src = BoardsSource.__new__(BoardsSource)
    src.params, src._tried = {"kind_per_run": {"workday": 2}}, {}
    seen = []
    for _ in range(3):
        picked = [b["key"] for b in src._rotate(db.boards())]
        assert len(picked) == 2
        seen += picked
    assert set(seen) == {f"t{i}/s" for i in range(5)}


def test_slow_boards_do_not_hold_up_the_others(tmp_path, monkeypatch):
    import threading

    from jobradar.sources import boards as B

    db = DB(tmp_path / "x.sqlite3")
    db.upsert_board("workday", "a/s", "A", "learned", {})
    db.upsert_board("lever", "x", "X", "learned", {})
    gate = threading.Event()
    monkeypatch.setitem(B.ADAPTERS, "workday", lambda *a: gate.wait(5) and [])
    monkeypatch.setitem(B.ADAPTERS, "lever", lambda *a: [])
    src = B.BoardsSource({}, {"kind_per_run": {"workday": 1}}, db)
    src.fetch()  # returns although the paced board is still waiting
    ok = {b["key"]: b["last_ok"] for b in db.boards()}
    assert ok["x"] and not ok["a/s"]
    gate.set()
    src._slow[0].result(5)
    src.fetch()
    assert all(b["last_ok"] for b in db.boards())


def test_derstandard_alert_mail():
    from jobradar.alerts import derstandard_jobs, parse_derstandard

    a, b = "11111111-2222-3333-4444-555555555555", "99999999-2222-3333-4444-555555555555"
    html = f"""<table><tr><td>
      <table><tr><td><a href="https://jobs.derstandard.at/jobsuche/detail/{a}?utm=x">Marketing Intern (m/w/d)</a></td></tr>
      <tr><td>Acme GmbH</td></tr><tr><td>1010 Wien</td></tr></table>
      <table><tr><td>Junior Analyst</td></tr><tr><td>Beta AG</td></tr><tr><td>Wien</td></tr>
      <tr><td><a href="https://x.awstrack.me/L0/abc">Zum Job</a></td></tr></table>
      <a href="https://cfssdsj.searchagent.marketplaces.derstandard.at/subscription?action=delete&id=1">Suchagent löschen</a>
    </td></tr></table>"""
    opened = []

    def resolve(u):
        opened.append(u)
        return f"https://jobs.derstandard.at/jobsuche/detail/{b}"

    jobs = parse_derstandard(html, resolve)
    assert [(j["title"], j["company"], j["location"]) for j in jobs] == [
        ("Marketing Intern (m/w/d)", "Acme GmbH", "1010 Wien"), ("Junior Analyst", "Beta AG", "Wien")]
    assert opened == ["https://x.awstrack.me/L0/abc"]  # the unsubscribe link is never opened
    assert derstandard_jobs({"html": ""}) == []
