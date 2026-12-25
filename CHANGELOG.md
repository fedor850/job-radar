# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## 1.5.0

- DER STANDARD through its e-mail alerts (`sources.derstandard.alerts_only: true`): the site closes its job pages to
  servers, so the radar reads the "Suchagent" e-mails and takes the full text from the employer's own posting.
  Needs the updated `apps_script/Code.gs`.

## 1.4.1

- WU ZBP: the plain page now carries one job link, which hid the rest of the list; the browser reads it again, declines the cookie banner that covered the pager and walks all pages.
- JOIN: read the job data embedded in the company page (the public jobs API is gone).
- Workday: requests are spaced and each board is polled less often (`sources.boards.kind_interval_sec`) to stay under the rate limit; a rate limit or server error no longer disables a learned board.

## 1.4.0

- `health.board_alerts: false` turns off the Telegram messages about failing company career sites.
- Fixed: the failing-company-sites alert crashed the health job, so the API budget warning after it could be lost.
- `ai.skip_backlog_without_credit`: ads that appear while the API balance is empty are skipped for good, so a top-up is spent only on new ads. A spend-limit error is treated like an empty balance.
- `tracker.followup_reminders` switches the Telegram follow-up reminders off; the weekly report counts sent follow-ups.

## 1.1.6 — 2026-11-04
- Morning digest (08:15, `digest.*` in config): jobs cut ONLY by the German-ad / full-time filters but rated `digest.min_score`+ (default 60) by the AI without the stop factor. The pre-cap score is stored as `analysis._raw_score`.

## [1.1.5] — 2026-11-04

Nothing is sent below the score threshold.

### Fixed
- **Jobs scored 8–38 were delivered to a 45 threshold.** (1) When the model kept a reason it could not prove, the job was
  raised to the threshold whatever its score; now only a score within 20 points of the threshold is raised (15 of 41
  jobs sent overnight were raised from 8–20: "JavaScript Developer", "Sekretärin"...). (2) The lowered floor for
  snippet-only student ads of 1.1.4 is removed: below the threshold means not sent.
- **Cut-off ads:** an ad where only the start (or a snippet) is known is sent only when that text is clearly English;
  a German or unclear cut-off ad is not sent.

## [1.3.0] — 2026-11-08
- **Side jobs outside the field** (`niche.enabled`, `niche.since` in config): shop/retail sales assistants, cashiers, customer
  advisors, receptionists, office/administrative assistants, event hosts and desk/reception security are no longer rejected
  as "unrelated field". The AI marks them `niche: true`, scores them as a side job and the card carries the line
  "🏷 OUTSIDE YOUR FIELD · side job". Heavy physical work (cleaning, delivery, driving, warehouse, kitchen, trades, care)
  stays excluded. Every other stop factor — above all the language rules (`german_required`, German ads without an
  English / optional-German sentence) and full-time — applies unchanged.
- Only ads the radar saw for the first time after `niche.since` can be delivered as side jobs; anything older is not
  re-screened. The security keywords were removed from `filters.title_exclude`.

## [1.2.1] — 2026-11-08

### Fixed
- **Adaptive LinkedIn pace left slow mode too early.** 12 clean requests made at the slow pace proved nothing about the
  fast one: the bot sped up, was refused again within 3–18 minutes and paused for 20–30 min (observed 11:26→11:44 and
  12:18→12:21). Slow mode is now left only when at most 1 of the last 12 requests was refused AND the last refusal is
  `adaptive_hold_sec` (45 min) old. Simulated with a structured limiter: 135 instead of 86–108 requests an hour and
  about 14× fewer refusals; with purely random 10 % refusals it keeps slow mode longer than needed (rare on real quiet days).

## [1.2.0] — 2026-11-08

### Added
- **Remote-first employers.** Many jobs workable from Vienna (fintechs in Mexico staffed from Europe, SaaS / crypto / AI
  firms hiring "EMEA / Worldwide") are only on the employers' own career sites. New source `remotejobs`
  (`sources/remote.py`) reads six public remote-job boards (Remotive, RemoteOK, We Work Remotely, Himalayas — filtered
  server-side to Austria —, Jobicy, Working Nomads), keeps business-type titles that can be done from Austria
  (`boards.role_ok`, `boards.region_ok`) and **teaches the bot the employer's own board**: from an ATS link in the ad, or
  by guessing the slug on Greenhouse / Lever / Ashby / Recruitee / SmartRecruiters and accepting a board only when the
  job seen on the remote board is on it with the same title (or the Greenhouse board's own name equals the company's).
  Learned boards get `origin = remote-learned`, `remote_first` and a 30-min poll interval; a company that has no
  board is not probed again for 10 days. Dry run on live data: 279 business-type jobs per full pass, 12 of the first
  40 companies got their own board, no wrong match.
- `remote_first` company boards (config `companies`): jobs outside Vienna are read only when the place is
  Remote / Worldwide / Europe / EMEA / Austria / DACH (not "Remote - US", "Mexico") **and** the title is a business
  role. 15 seeded (Plata, Nebius, OKX, GitLab, Supabase, Oyster, Eneba, lemlist, Synthesia, Cohere, Zapier, Sentry,
  Lokalise, Typeform, SwissBorg).
- Stop factor `not_vienna` now also covers a remote job open only to people living in another country ("remote, US
  only", "must be located in Canada"); the quote is checked in code (`ai._ok_not_vienna`).

### Fixed
- Company boards dropped ads located "Worldwide" / "Global" (e.g. 30 of Plata's roles); they are kept now.

## [1.1.9] — 2026-11-08

### Added
- **Adaptive LinkedIn pace** (`sources.linkedin.adaptive_pace`, `slow_delay_sec`). Weekend 07–08.11.2026: with a 3–5 s gap
  every guest request got a 429 and passed only after a 25–50 s wait; 1 in ~15 gave up (30-min pause) and the source
  delivered 1–4 new jobs an hour instead of 30–40. Now the gap widens to 20–32 s while ≥ 40 % of the last 12 requests
  were refused (at least 6 requests seen) and returns to `delay_sec` once at most 1 of the last 12 was. Random single
  429s on a quiet day do not trigger it. Simulated (virtual time, limiter models): same throughput when calm, 15–65 %
  more requests and about half the 429s while LinkedIn throttles. 8 new tests.

## [1.1.8] — 2026-11-06

### Added
- **`candidate.summer_fulltime`** (config.yaml, optional). With `enabled: true`, a full-time role is not a `fulltime_only`
  stop factor when it is a summer internship / job (Sommerpraktikum, Ferialpraktikum, Ferialjob, summer internship …) or
  when the ad says it starts on or after `start_from` (e.g. `2027-05-01`). The length does not matter. Full-time roles
  that start earlier or have no start date are still blocked. Optional `note` adds a risk line to the card.

## [1.1.4] — 2026-11-03

Recall audit: vacancies the bot saw but wrongly dropped, and vacancies it never saw.

### Fixed
- **karriere.at coverage.** A day brings more ads than the 3 list pages held, and ads older than the bot never reached
  the first pages (184 open ads, many of them internships / Werkstudent, were absent from the database). The list is
  read 4 pages deep and, every run, 4 of 40 keyword searches (`keywords`, rotating; a full backfill runs all of them);
  HTTP 404/410 means "past the last page"; the search no longer dies on list entries without `jobsItem`.
- **`not remote` pre-filter** dropped Vienna/Austria-only ads found by the "Austria" LinkedIn search that have no
  remote wording; a bare country name is now accepted.
- **Title pre-filter** no longer drops student/intern/junior ads over soft words (`senior`, `head of`, `Assistant to
  the Head`, "Junior to Senior" …).
- **Triage** no longer rejects "Junior …/Assistenz der Geschäftsführung" as a senior title (entry-level word in the title).
- **Duplicate detection** is not allowed to hide a fresh posting behind an old, already-rejected copy of the same title.
- **Snippet-only student ads** (LinkedIn/search snippets without the ad body) are kept at a lower score floor and
  flagged instead of being thrown away.

## [1.1.3] — 2026-11-03

Full ad text: no more scoring on a cut-off snippet.

### Fixed
- **A failed attempt to open an ad page turned into scoring on the list snippet.** karriere.at (and any source that
  stores a short list text) kept the ~200-character snippet in the database, so the retry saw "description present"
  and never fetched the real ad (16 karriere.at jobs on 1 Nov). The queue now remembers `pending_detail` until the
  full text has been read. karriere.at and LinkedIn also retry instead of falling back to the snippet when the page
  comes back without an ad.
- **Personio accounts with an empty XML feed** (Denzel and others: `<jobDescriptions>` empty) were evaluated with no
  text at all; the ad is now read from the posting page.
- **XING ads ended with ten lines of `null`** (46 of 126 recent ads).
- **Adzuna shows only the start of the ad** and its "read the original" link is behind a CAPTCHA; texts cut off
  (shorter than 900 characters, or ending with "…") are replaced by the same ad from another source / the company's
  ATS / JOIN; a job that would be sent without the original carries a warning.

### Added
- `jobradar/browser.py`: headless Chromium reader that presses "show more" / "mehr anzeigen" / "Read more" buttons.
  `fetch_posting()` (originals found for aggregator jobs and by the web search) falls back to it when a plain
  request returns an empty, blocked or short page. Sites that block data-centre IPs (LinkedIn, Indeed, Jooble,
  Careerjet, Adzuna redirects) are skipped.

## [1.1.2] — 2026-11-02

Source resilience: a one-off network error, a random 403 or an overloaded API no longer loses jobs.

### Fixed
- **A timeout on one ad page made generic sites (XING, Adzuna, iAgora, Work in Austria, WU Jobs …) forget the ad
  for good** (it was stored as "dropped"). Only 404/410 and non-Vienna ads are dropped now; transient errors are
  retried on the next run, and after 5 in a row the run stops hammering the site.
- **One failed page lost the whole run** (karriere.at, jobs.at, DER STANDARD, willhaben, Jooble, Careerjet, Indeed,
  generic sites): results fetched before the error are kept (`Source.begin/note_error/finish`); a run only fails
  when it produced nothing.
- **Jobs whose page could not be opened were written off after 3 tries in ~15 minutes.** Now up to 8 tries with
  growing gaps (5, 5, 10, 20, 40, 80, 160, 180 min), so an ad survives a site outage of several hours.
- **WU ZBP Career Center** (Playwright): `eval_on_selector` crashed while the list was being redrawn, `networkidle`
  never fires on a Blazor page, and one crash lost the run. Now `domcontentloaded`, a safe link probe, pages are kept
  as they are read, and the browser is started a second time after a crash.
- **JOIN**: the company id moved from `pageProps.initialState.company` to `pageProps.pageData.company`; two company
  boards had been failing for days. The id is cached, pages are 0.4–1 s apart.

### Added
- `http.request`: one retry after a timeout / dropped connection / half-read body (`retry_net`), after 5xx incl.
  Cloudflare 52x (`retry_5xx`), after a random 403 / 202 with a brand-new session and User-Agent (`retry_block`, used by
  willhaben, karriere.at, jobs.at, DER STANDARD, SuccessFactors, Jooble and the generic sites), and a second request
  when a JSON endpoint returns an empty or HTML body (Workday did this for two hours on 31.10.2026).
- Telegram alert when a company career site has failed for ≈ 3 h in a row (`health.board_alert_fails`, default 30) and
  a message when it works again. Before, one dead site was only visible in the log.

## [1.1.1] — 2026-11-02

### Fixed
- **LinkedIn lost most of its results.** A guest search page holds 10 cards but `start` advanced by 25, so cards
  10–24 of every block were never seen. Pages now advance by 10 (`page_size`).
- **LinkedIn was paused almost all day.** The limit is per request and random (measured from a data-centre IP: ≈ 20–30 %
  of requests got a 429, the next one usually passed), but one 429 paused the whole source for 15 → 60 min (14 pauses
  in a row on 01–02.11.2026). Now every request goes through one global queue and a 429 is retried after a pause
  (25–50 s, then 50–100 s); only a request that fails on every retry pauses LinkedIn (10 → 20 → 30 min).
- Job pages used to be requested in parallel (one thread per new job); they are now opened one at a time,
  3–5.5 s apart, like the searches.
- A give-up was counted as two strikes (in the request and again in `fetch`).

### Changed
- Other sources: a 429 is repeated once after a short pause (`Retry-After` when it is ≤ 40 s, else 8–15 s) instead of
  failing the whole run (`http.request(..., retry_429=1)`; LinkedIn uses its own queue and passes 0).
- Example config: LinkedIn window 2 h (was 3 h), `max_pages` 6, `delay_sec` [3.0, 5.5], new `page_size`, `retries`,
  `retry_wait_sec`, shorter `cooldown_sec` (600) / `cooldown_max_sec` (1800); `detail_delay_sec` is gone.

### Upgrading from 1.1.0
- Update `sources.linkedin` in your `config.yaml` as in `examples/config.example.yaml` (the old keys still work, but
  `cooldown_sec: 900` / `window_sec: 10800` keep the old behaviour).

## [1.1.0] — 2026-11-01

### Changed
- The whole interface is in English: Telegram cards, buttons, commands and messages, the AI's summaries
  ("why it fits", risks, how to apply), e-mail summaries, watchdog alerts and the Google Sheet
  (*Dashboard*, *Applications*, *Feed*, English statuses).
- E-mail classification fields are now `summary` / `action` (older stored e-mails still display).
- Unknown status labels typed into the sheet no longer overwrite the bot's status.

### Upgrading from 1.0.0
- Update the Apps Script (see [docs/google-bridge.md](docs/google-bridge.md#updating-the-script)). An existing sheet with
  other sheet names or status labels can be migrated once by filling in `LEGACY` at the top of `Code.gs`.
- If you set `ai.why_example` or `referrals.alumni_label` in your `config.yaml`, write them in English.

## [1.0.0] — 2026-11-01

First public release, after daily production use since October 2026.

### Added
- Real-time sources: LinkedIn (guest), Indeed, karriere.at, jobs.at, willhaben, DER STANDARD, WU ZBP, Jooble,
  Careerjet, generic schema.org sites, and 20 ATS adapters with automatic discovery of new company boards.
- Claude scoring with verbatim evidence for every stop factor, a one-time re-ask, and delivery with a warning instead
  of silently hiding a job when the evidence is missing.
- Telegram bot with job cards, referral searches, feedback learning, commands and scheduled reminders.
- Google Sheet tracker, Gmail classification, Calendar events and LinkedIn job-alert e-mails through Apps Script.
- Watchdog, source-health and AI-budget alerts, nightly backups, hardened systemd install.
- `cv_builder` (one-page CV and cover letter from JSON) and a Claude Project workflow for tailored applications.
- Candidate and region settings in `config.yaml` (`candidate.*`, `location.*`, `ai.extra_scoring_rules`,
  `ai.why_example`, `referrals.alumni_label`); private files kept outside the repository.

### Fixed
- The full-time check accepted only some ways of writing hours. It now reads "40-hour week" and "37.5-hour", checks
  part-time options only for this job (not "part-time MBA" or "24h support"), and treats salary "auf
  Vollzeitbasis" as proof only for regular jobs. Before, such jobs were delivered with "⚠️ the AI suspected…".
- Seniority wording "7 plus years" and German "fundierte / solide / sichere Deutschkenntnisse" are recognised.

[1.1.0]: https://github.com/fedor850/job-radar/releases/tag/v1.1.0
[1.0.0]: https://github.com/fedor850/job-radar/releases/tag/v1.0.0
