#!/usr/bin/env python3
"""Job ad finder: pulls remote-job listings from free public APIs, scores them
against the keyword tracks in config.json, and writes phone-readable outputs.

Outputs (all repo-relative):
  JOBS.md            digest rendered nicely by the GitHub mobile app
  docs/index.html    standalone mobile dashboard (works via GitHub Pages)
  data/jobs.json     current scored results
  data/seen.json     job-id ledger so new listings can be flagged
  data/issue_body.md body for the daily notification issue (only when new jobs)
  data/new_count.txt number of newly seen matches this run

Stdlib only — no pip installs needed on the Actions runner.
"""

import html
import json
import re
import ssl
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "jobfinder" / "config.json").read_text())
NOW = datetime.now(timezone.utc)
TODAY = NOW.date().isoformat()
UA = {"User-Agent": "Mozilla/5.0 (job-finder; personal job search tool)"}


def fetch(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        return r.read().decode("utf-8", errors="replace")


def fetch_json(url):
    return json.loads(fetch(url))


def strip_html(text, limit=400):
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def norm_date(raw):
    """Best-effort ISO date from the various formats the APIs emit."""
    if not raw:
        return None
    raw = str(raw).strip()
    if raw.isdigit():  # epoch
        try:
            return datetime.fromtimestamp(int(raw), tz=timezone.utc).date().isoformat()
        except (ValueError, OSError):
            return None
    m = re.match(r"(\d{4}-\d{2}-\d{2})", raw)
    if m:
        return m.group(1)
    for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def job(source, jid, title, company, url, date=None, salary="", location="", tags=None, excerpt=""):
    return {
        "key": f"{source}:{jid}",
        "source": source,
        "title": (title or "").strip(),
        "company": (company or "").strip(),
        "url": url,
        "date": norm_date(date),
        "salary": (salary or "").strip(),
        "location": (location or "").strip(),
        "tags": [t.lower() for t in (tags or []) if isinstance(t, str)],
        "excerpt": strip_html(excerpt),
    }


# ---------------------------------------------------------------- fetchers

def remotive():
    # NOTE (2026-08): remotive's search/category params are ignored server-side;
    # the API returns only its latest listings, so one plain fetch is all we get.
    out = []
    try:
        data = fetch_json("https://remotive.com/api/remote-jobs")
    except Exception as e:
        print(f"  remotive failed: {e}", file=sys.stderr)
        return out
    for j in data.get("jobs", []):
        out.append(job("remotive", j.get("id"), j.get("title"), j.get("company_name"),
                       j.get("url"), j.get("publication_date"), j.get("salary") or "",
                       j.get("candidate_required_location") or "", j.get("tags"),
                       j.get("description")))
    return out


def remoteok():
    out = []
    try:
        data = fetch_json("https://remoteok.com/api")
    except Exception as e:
        print(f"  remoteok failed: {e}", file=sys.stderr)
        return out
    for j in data:
        if not isinstance(j, dict) or not j.get("id"):
            continue
        salary = ""
        if j.get("salary_min") and j.get("salary_max"):
            salary = f"${int(j['salary_min']):,}-${int(j['salary_max']):,}"
        out.append(job("remoteok", j.get("id"), j.get("position"), j.get("company"),
                       j.get("url"), j.get("date"), salary, j.get("location") or "",
                       j.get("tags"), j.get("description")))
    return out


def jobicy():
    out = []
    # base feed plus fuzzy tag sweeps; the scorer discards non-matches
    urls = ["https://jobicy.com/api/v2/remote-jobs?count=100"]
    urls += [f"https://jobicy.com/api/v2/remote-jobs?count=50&tag={t}"
             for t in ("grant", "fundraising", "writer", "research", "visualization")]
    rows = []
    for u in urls:
        try:
            rows.extend(fetch_json(u).get("jobs", []))
        except Exception as e:
            print(f"  jobicy {u} failed: {e}", file=sys.stderr)
    for j in rows:
        salary = ""
        if j.get("annualSalaryMin") and j.get("annualSalaryMax"):
            salary = f"${int(j['annualSalaryMin']):,}-${int(j['annualSalaryMax']):,}"
        industry = j.get("jobIndustry") or []
        if isinstance(industry, str):
            industry = [industry]
        out.append(job("jobicy", j.get("id"), j.get("jobTitle"), j.get("companyName"),
                       j.get("url"), j.get("pubDate"), salary, j.get("jobGeo") or "",
                       industry, j.get("jobExcerpt")))
    return out


def workingnomads():
    out = []
    try:
        data = fetch_json("https://www.workingnomads.com/api/exposed_jobs/")
    except Exception as e:
        print(f"  workingnomads failed: {e}", file=sys.stderr)
        return out
    for j in data:
        tags = j.get("tags") or ""
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        out.append(job("workingnomads", j.get("url"), j.get("title"), j.get("company_name"),
                       j.get("url"), j.get("pub_date"), "", j.get("location") or "",
                       tags + [j.get("category_name") or ""], j.get("description")))
    return out


def himalayas():
    out = []
    for offset in range(0, 100, 20):  # API serves 20 per page
        try:
            data = fetch_json(f"https://himalayas.app/jobs/api?limit=20&offset={offset}")
        except Exception as e:
            print(f"  himalayas offset={offset} failed: {e}", file=sys.stderr)
            break
        for j in data.get("jobs", []):
            url = j.get("applicationLink") or j.get("guid")
            if not url:
                continue
            company = j.get("companyName") or ""
            if company.lower() in ("", "name", "company"):  # anonymized postings
                company = (j.get("companySlug") or "").replace("-", " ").title()
            salary = ""
            if j.get("minSalary") and j.get("maxSalary"):
                unit = "/hr" if j.get("salaryPeriod") == "hourly" else ""
                salary = f"${int(j['minSalary']):,}-${int(j['maxSalary']):,}{unit}"
            out.append(job("himalayas", url, j.get("title"), company,
                           url, j.get("pubDate"), salary,
                           ", ".join(j.get("locationRestrictions") or []),
                           (j.get("categories") or []) + (j.get("parentCategories") or []),
                           j.get("excerpt") or j.get("description")))
    return out


def weworkremotely():
    out = []
    # category feeds sit behind a Cloudflare challenge; only the main feed is open
    feeds = ["https://weworkremotely.com/remote-jobs.rss"]
    for feed in feeds:
        try:
            xml_text = fetch(feed)
            root = ET.fromstring(xml_text)
        except Exception as e:
            print(f"  wwr {feed} failed: {e}", file=sys.stderr)
            continue
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if not link:
                continue
            company, _, position = title.partition(":")
            out.append(job("weworkremotely", link, position.strip() or title,
                           company.strip(), link, item.findtext("pubDate"),
                           "", (item.findtext("region") or "").strip(), [],
                           item.findtext("description")))
    return out


# ---------------------------------------------------------------- scoring

def score_job(j):
    """Return (track, score) for the best-matching track, or (None, 0)."""
    title = j["title"].lower()
    for bad in CONFIG["exclude_title_keywords"]:
        if bad.lower() in title:
            return None, 0
    haystack_tags = " ".join(j["tags"]).lower()
    haystack_all = f"{title} {haystack_tags} {j['excerpt'].lower()}"
    best = (None, 0)
    for track, kw in CONFIG["tracks"].items():
        s = 0
        for k in kw["title_keywords"]:
            if k.lower() in title:
                s += 3
        for k in kw["any_keywords"]:
            k = k.lower()
            if k in haystack_tags:
                s += 2
            elif k in haystack_all:
                s += 1
        if s > best[1]:
            best = (track, s)
    return best


def main():
    print("Fetching sources...")
    raw = []
    for f in (remotive, remoteok, jobicy, workingnomads, himalayas, weworkremotely):
        batch = f()
        print(f"  {f.__name__}: {len(batch)} listings")
        raw.extend(batch)

    # de-dup within run (same job can arrive from several searches/feeds)
    by_key, by_identity = {}, {}
    for j in raw:
        ident = (j["title"].lower(), j["company"].lower())
        if j["key"] in by_key or (all(ident) and ident in by_identity):
            continue
        by_key[j["key"]] = j
        if all(ident):
            by_identity[ident] = j

    cutoff = (NOW - timedelta(days=CONFIG["max_age_days"])).date().isoformat()
    matched = []
    for j in by_key.values():
        if j["date"] and j["date"] < cutoff:
            continue
        track, s = score_job(j)
        if track and s >= CONFIG["min_score"]:
            j["track"], j["score"] = track, s
            matched.append(j)

    seen_path = ROOT / "data" / "seen.json"
    seen = json.loads(seen_path.read_text()) if seen_path.exists() else {}
    new_jobs = []
    for j in matched:
        if j["key"] not in seen:
            seen[j["key"]] = TODAY
            new_jobs.append(j)
        j["first_seen"] = seen[j["key"]]
        j["new"] = seen[j["key"]] == TODAY
    # prune ledger entries older than 120 days so the file stays small
    prune = (NOW - timedelta(days=120)).date().isoformat()
    seen = {k: v for k, v in seen.items() if v >= prune}

    matched.sort(key=lambda j: j["date"] or "", reverse=True)
    matched.sort(key=lambda j: (not j["new"], -j["score"]))

    (ROOT / "data").mkdir(exist_ok=True)
    seen_path.write_text(json.dumps(seen, indent=0, sort_keys=True))
    (ROOT / "data" / "jobs.json").write_text(json.dumps(matched, indent=1))
    (ROOT / "data" / "new_count.txt").write_text(str(len(new_jobs)))

    write_markdown(matched)
    write_html(matched)
    write_issue_body(new_jobs)
    print(f"Done: {len(matched)} matches ({len(new_jobs)} new) from {len(by_key)} listings.")


def fmt_line(j):
    bits = [f"**[{j['title']}]({j['url']})** — {j['company'] or j['source']}"]
    if j["salary"]:
        bits.append(j["salary"])
    if j["location"]:
        bits.append(j["location"])
    if j["date"]:
        bits.append(j["date"])
    bits.append(f"via {j['source']}")
    flag = "🆕 " if j["new"] else ""
    return f"- {flag}" + " · ".join(bits)


ONE_TAP = """
## One-tap searches (boards without APIs)

- [Idealist — remote grant writer](https://www.idealist.org/en/jobs?q=grant%20writer&locationType=REMOTE)
- [Idealist — remote fundraising](https://www.idealist.org/en/jobs?q=fundraising&locationType=REMOTE)
- [Work for Good — grant writing](https://www.workforgood.org/jobs/?keywords=grant+writer)
- [Chronicle of Philanthropy jobs](https://careers.philanthropy.com/jobs/?keywords=grant+writer&location=Remote)
- [LinkedIn — remote grant writer](https://www.linkedin.com/jobs/search/?keywords=grant%20writer&f_WT=2)
- [LinkedIn — remote data storytelling](https://www.linkedin.com/jobs/search/?keywords=data%20storytelling&f_WT=2)
- [LinkedIn — remote research analyst (nonprofit)](https://www.linkedin.com/jobs/search/?keywords=research%20analyst%20nonprofit&f_WT=2)
- [Upwork — grant writing gigs](https://www.upwork.com/nx/search/jobs/?q=grant%20writing)
- [Upwork — data visualization gigs](https://www.upwork.com/nx/search/jobs/?q=data%20visualization)
- [EvalCommunity — remote M&E / evaluation](https://www.evalcommunity.com/job-search/?search_keywords=remote)
"""


def write_markdown(matched):
    lines = [
        "# Job Digest",
        "",
        f"_Updated {NOW.strftime('%Y-%m-%d %H:%M UTC')} · {len(matched)} matches · "
        f"🆕 = first seen today · edit keywords in [`jobfinder/config.json`](jobfinder/config.json)_",
        "",
    ]
    for track in CONFIG["tracks"]:
        rows = [j for j in matched if j["track"] == track][: CONFIG["max_per_track"]]
        lines.append(f"## {track} ({len(rows)})")
        lines.append("")
        if rows:
            lines.extend(fmt_line(j) for j in rows)
        else:
            lines.append("_No matches today._")
        lines.append("")
    lines.append(ONE_TAP)
    lines.append("\n---\n_Sources: Remotive, RemoteOK, Jobicy, Working Nomads, Himalayas, We Work Remotely._")
    (ROOT / "JOBS.md").write_text("\n".join(lines))


def write_issue_body(new_jobs):
    path = ROOT / "data" / "issue_body.md"
    if not new_jobs:
        path.write_text("")
        return
    lines = [f"{len(new_jobs)} new matches today. Full digest: [JOBS.md](../blob/HEAD/JOBS.md)", ""]
    for track in CONFIG["tracks"]:
        rows = [j for j in new_jobs if j["track"] == track]
        if not rows:
            continue
        lines.append(f"### {track}")
        lines.extend(fmt_line(j).replace("🆕 ", "") for j in rows[:15])
        lines.append("")
    path.write_text("\n".join(lines))


def write_html(matched):
    data = json.dumps([{k: j[k] for k in ("title", "company", "url", "date", "salary",
                                          "location", "track", "source", "new")}
                       for j in matched])
    tracks = json.dumps(list(CONFIG["tracks"].keys()))
    page = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Job Finder</title>
<style>
:root{--bg:#faf9f7;--card:#fff;--ink:#1a1a1a;--muted:#6b6b6b;--accent:#7c5cff;--line:#e5e2dc;--new:#0a7d4f}
@media(prefers-color-scheme:dark){:root{--bg:#161519;--card:#211f26;--ink:#ece9f1;--muted:#9b96a5;--line:#37343e;--new:#4ade80}}
*{box-sizing:border-box;margin:0}
body{background:var(--bg);color:var(--ink);font:16px/1.45 system-ui,-apple-system,sans-serif;padding:16px;max-width:720px;margin:0 auto}
h1{font-size:22px;margin-bottom:2px}
.meta{color:var(--muted);font-size:13px;margin-bottom:14px}
.filters{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
.filters button{border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:20px;padding:7px 13px;font-size:13px}
.filters button.on{background:var(--accent);border-color:var(--accent);color:#fff}
input[type=search]{width:100%;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:var(--card);color:var(--ink);font-size:15px;margin-bottom:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin-bottom:10px;display:block;text-decoration:none;color:var(--ink)}
.card .t{font-weight:600}
.card .s{color:var(--muted);font-size:13px;margin-top:3px}
.badge{color:var(--new);font-size:12px;font-weight:700;margin-right:6px}
</style></head><body>
<h1>Job Finder</h1>
<div class="meta">Updated __UPDATED__ · __COUNT__ matches</div>
<input type="search" id="q" placeholder="Filter by title, company…">
<div class="filters" id="filters"></div>
<div id="list"></div>
<script>
const JOBS=__DATA__,TRACKS=__TRACKS__;let track=null,q="";
const fEl=document.getElementById("filters"),lEl=document.getElementById("list");
function render(){
 fEl.innerHTML=["All",...TRACKS].map(t=>`<button class="${(t==="All"?!track:track===t)?"on":""}" data-t="${t}">${t.replace(" & "," / ")}</button>`).join("");
 const rows=JOBS.filter(j=>(!track||j.track===track)&&(!q||(j.title+" "+j.company).toLowerCase().includes(q)));
 lEl.innerHTML=rows.map(j=>`<a class="card" href="${j.url}" target="_blank" rel="noopener">
  <div class="t">${j.new?'<span class="badge">NEW</span>':''}${esc(j.title)}</div>
  <div class="s">${esc(j.company)}${j.salary?" · "+esc(j.salary):""}${j.location?" · "+esc(j.location):""}${j.date?" · "+j.date:""} · ${j.source}</div></a>`).join("")
  ||'<div class="meta">No matches.</div>';
}
function esc(s){return String(s||"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]))}
fEl.addEventListener("click",e=>{const t=e.target.dataset.t;if(!t)return;track=t==="All"?null:t;render()});
document.getElementById("q").addEventListener("input",e=>{q=e.target.value.toLowerCase();render()});
render();
</script></body></html>"""
    page = (page.replace("__DATA__", data).replace("__TRACKS__", tracks)
                .replace("__UPDATED__", NOW.strftime("%Y-%m-%d %H:%M UTC"))
                .replace("__COUNT__", str(len(matched))))
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "index.html").write_text(page)


if __name__ == "__main__":
    main()
