#!/usr/bin/env python3
"""Sync the papers on a Google Scholar profile into _data/scholar_papers.yml.

Run weekly by .github/workflows/update-scholar.yml; can also be run by hand:

    pip install requests beautifulsoup4 pyyaml
    python bin/update_scholar.py

The Scholar user ID is read from `scholar_userid` in _config.yml.
Articles listed in _data/scholar_exclude.yml are skipped.

What it does:
- Reads the paper list on the Scholar profile (title, authors, venue, year,
  citations) and the profile's citation totals. Title, year, venue and citation
  counts are refreshed on every run.
- Scholar's per-article pages are behind a bot check, so full author lists,
  journal details and DOIs come from Crossref instead. A Crossref record is used
  only if its title matches exactly and the profile owner's surname is among its
  authors. Papers with no match keep Scholar's short author list and are looked
  up again on the next run.
- A paper that has a `doi` or `url` in the data file is never looked up again,
  and hand edits to its authors/journal/etc. are kept. To stop lookups for a
  paper, give it a `url` by hand.
- If Scholar can't be reached or serves a CAPTCHA, the script exits with an
  error and leaves the data file untouched, so the page never goes empty.
"""

import argparse
import datetime as dt
import html
import random
import re
import sys
import time
from pathlib import Path

import requests
import yaml
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "_config.yml"
DATA = ROOT / "_data" / "scholar_papers.yml"
EXCLUDE = ROOT / "_data" / "scholar_exclude.yml"

SCHOLAR = "https://scholar.google.com/citations"
CROSSREF = "https://api.crossref.org/works"
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}
CROSSREF_HEADERS = {"User-Agent": "scholar-papers-sync/1.0 (al-folio site; python-requests)"}
PAGE_SIZE = 100
FIELD_ORDER = ["id", "title", "authors", "year", "date", "journal", "volume", "issue", "pages", "publisher", "venue", "doi", "url", "citations"]


class Blocked(RuntimeError):
    pass


def pause(lo, hi):
    time.sleep(random.uniform(lo, hi))


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", html.unescape(s or "").lower()).strip()


def text_of(el):
    if el is None:
        return ""
    for hidden in el.select(".gs_oph"):  # hidden ", 2022" suffix on venue lines
        hidden.decompose()
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()


# --------------------------------------------------------------------------- Scholar


def scholar_page(session, params, tries=3):
    last = None
    for attempt in range(tries):
        try:
            r = session.get(SCHOLAR, params=params, headers=BROWSER_HEADERS, timeout=30)
            low = r.text.lower()
            if r.status_code == 429 or "/sorry/" in r.url or "sgsync" in r.url or "gs_captcha" in low or "unusual traffic" in low:
                raise Blocked(f"Google Scholar blocked the request (HTTP {r.status_code})")
            r.raise_for_status()
            return BeautifulSoup(r.text, "html.parser")
        except (requests.RequestException, Blocked) as e:
            last = e
            if attempt < tries - 1:
                pause(20 * (attempt + 1), 40 * (attempt + 1))
    raise last


def fetch_profile(session, user):
    """Return (profile dict, list of paper rows) from the profile page."""
    rows, start, profile = [], 0, {}
    while True:
        soup = scholar_page(session, {"user": user, "hl": "en", "cstart": start, "pagesize": PAGE_SIZE})
        if start == 0:
            name = soup.select_one("#gsc_prf_in")
            if name is None:
                raise Blocked("profile page did not load (no name found): blocked, or wrong user ID")
            profile["name"] = text_of(name)
            for tr in soup.select("#gsc_rsb_st tbody tr"):
                label = text_of(tr.select_one(".gsc_rsb_sc1")).lower()
                cells = tr.select(".gsc_rsb_std")
                value = cells[0].get_text(strip=True) if cells else ""
                if value.isdigit():
                    key = {"citations": "citations", "h-index": "h_index", "i10-index": "i10_index"}.get(label)
                    if key:
                        profile[key] = int(value)
        page = soup.select("tr.gsc_a_tr")
        for tr in page:
            a = tr.select_one("a.gsc_a_at")
            href = (a.get("href") or a.get("data-href") or "") if a else ""
            m = re.search(r"citation_for_view=[^:&]+:([\w-]+)", href)
            if not m:
                continue
            grays = tr.select("div.gs_gray")
            cites = tr.select_one("a.gsc_a_ac")
            year = tr.select_one(".gsc_a_y span")
            cites_text = cites.get_text(strip=True) if cites else ""
            year_text = year.get_text(strip=True) if year else ""
            rows.append(
                {
                    "id": m.group(1),
                    "title": text_of(a),
                    "authors": text_of(grays[0]) if grays else "",
                    "venue": text_of(grays[1]) if len(grays) > 1 else "",
                    "citations": int(cites_text) if cites_text.isdigit() else 0,
                    "year": int(year_text) if year_text.isdigit() else None,
                }
            )
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE
        pause(3, 6)
    if not rows:
        # Real empty profiles exist, but a stripped or blocked page is far more likely.
        raise Blocked("profile loaded but listed no papers; refusing to overwrite the data file")
    return profile, rows


# --------------------------------------------------------------------------- Crossref


def crossref_match(session, title, surname):
    """Return a Crossref record whose title equals `title` and lists `surname` as an author."""
    params = {
        "query.bibliographic": title,
        "query.author": surname,
        "rows": 5,
        "select": "DOI,title,author,container-title,volume,issue,page,article-number,issued,publisher,type",
    }
    for attempt in range(4):
        time.sleep(1.5)  # public pool allows ~1 request/second
        r = session.get(CROSSREF, params=params, headers=CROSSREF_HEADERS, timeout=30)
        if r.status_code == 429:
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        break
    else:
        raise RuntimeError("Crossref kept rate-limiting")
    hits = []
    for item in r.json()["message"].get("items", []):
        if norm((item.get("title") or [""])[0]) != norm(title):
            continue
        if norm(surname) not in {norm(a.get("family")) for a in item.get("author", [])}:
            continue
        hits.append(item)
    hits.sort(key=lambda it: it.get("type") != "journal-article")  # prefer the published version over a preprint
    return hits[0] if hits else None


def crossref_fields(item):
    authors = []
    for a in item.get("author", []):
        name = " ".join(x for x in (a.get("given"), a.get("family")) if x) or a.get("name")
        if name:
            authors.append(html.unescape(name))
    venue = (item.get("container-title") or [None])[0]  # empty for preprints: the page then shows Scholar's venue
    parts = [x for x in (((item.get("issued") or {}).get("date-parts") or [[]])[0] or []) if x]
    doi = item["DOI"]
    out = {
        "authors": ", ".join(authors),
        "date": "/".join(str(p) for p in parts) if parts else None,
        "journal": html.unescape(venue) if venue else None,
        "volume": item.get("volume"),
        "issue": item.get("issue"),
        "pages": item.get("page") or item.get("article-number"),
        "publisher": html.unescape(item["publisher"]) if item.get("publisher") else None,
        "doi": doi,
        "url": f"https://doi.org/{doi}",
    }
    return {k: v for k, v in out.items() if v}


# --------------------------------------------------------------------------- main


def load_yaml(path, default):
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or default


def sort_key(p):
    parts = [int(x) for x in re.findall(r"\d+", str(p.get("date") or ""))][1:3]
    parts += [0] * (2 - len(parts))
    return (p.get("year") or 0, parts, p.get("citations", 0))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--user", help="Scholar user ID (default: scholar_userid in _config.yml)")
    ap.add_argument("--no-crossref", action="store_true", help="skip Crossref lookups")
    args = ap.parse_args()

    config = load_yaml(CONFIG, {})
    user = args.user or config.get("scholar_userid")
    if not user:
        sys.exit("No Scholar user ID: set scholar_userid in _config.yml or pass --user")

    old = load_yaml(DATA, {})
    old_by_id = {p["id"]: p for p in old.get("papers", []) if "id" in p}
    exclude = {str(x) for x in (load_yaml(EXCLUDE, []) or [])}

    session = requests.Session()
    try:
        profile, rows = fetch_profile(session, user)
    except Exception as e:
        print(f"::error::Could not read the Google Scholar profile: {e}")
        sys.exit(1)
    surname = (profile.get("name") or "").split()[-1] if profile.get("name") else ""

    papers = []
    for row in rows:
        if row["id"] in exclude:
            continue
        paper = dict(old_by_id.get(row["id"], {}))
        paper.update({k: row[k] for k in ("id", "title", "venue", "citations")})
        if row["year"]:
            paper["year"] = row["year"]
        paper.setdefault("authors", row["authors"])
        if not args.no_crossref and surname and not (paper.get("doi") or paper.get("url")):
            try:
                item = crossref_match(session, row["title"], surname)
                if item:
                    paper.update(crossref_fields(item))
                else:
                    print(f"No Crossref match yet for '{row['title']}'")
            except Exception as e:
                print(f"::warning::Crossref lookup failed for '{row['title']}': {e}")
        papers.append(paper)

    papers.sort(key=sort_key, reverse=True)
    papers = [{k: p[k] for k in FIELD_ORDER if p.get(k) not in (None, "")} | {k: v for k, v in p.items() if k not in FIELD_ORDER} for p in papers]

    new = {
        "name": profile.get("name"),
        "user": user,
        "profile_url": f"https://scholar.google.com/citations?user={user}&hl=en",
        "citations": profile.get("citations", 0),
        "h_index": profile.get("h_index", 0),
        "i10_index": profile.get("i10_index", 0),
        "papers": papers,
    }
    if {k: v for k, v in old.items() if k != "updated"} == new:
        print(f"No changes ({len(papers)} papers, {new['citations']} citations).")
        return

    new["updated"] = dt.date.today().isoformat()
    header = (
        "# Generated by bin/update_scholar.py from Google Scholar + Crossref (run weekly by .github/workflows/update-scholar.yml).\n"
        "# Title, year, venue and citations are refreshed each run; hand edits to the other fields are kept.\n"
    )
    with open(DATA, "w", encoding="utf-8") as fh:
        fh.write(header)
        yaml.safe_dump(new, fh, sort_keys=False, allow_unicode=True, width=1000)
    print(f"Updated {DATA.relative_to(ROOT)}: {len(papers)} papers, {new['citations']} citations.")


if __name__ == "__main__":
    main()
