#!/usr/bin/env python3
"""Weekly check that each team's games still match the league's published schedule.

For every team file in shared/team-schedule/teams/ with a "watch" block, this:
  1. opens the league's page (watch.page) and follows the Google Sheets link whose text
     contains watch.link_text, so a new sheet is followed without a code change;
  2. reads that sheet as CSV and keeps the rows for watch.division where watch.team is the
     Home or the Away team (exact name: "Kinder Super Friends" is another team);
  3. compares date, time, court, location, opponent and home/away with the team file.

It emails (with --send) only when something needs a person: a game added, removed or
changed, the league moving to a different sheet, or the check itself failing (page down,
link gone, team not found). A failed check is tried again after 1, 5 and 15 minutes before it
counts: on 2026-12-22 the league's page came back once without its schedule link and was
normal again within about two hours. A clean week sends nothing; the job summary says so. Decided
with Ahin 2026-12-14; run by .github/workflows/team-schedule-watch.yml on Tuesdays.

The team file is not changed here: a correction is a PR to the team file, so families'
calendar UIDs stay as they are (CLAUDE.md section 6).

  python3 build/watch_team_schedule.py [--send] [--to ADDRESS]
"""
import argparse
import csv
import datetime as dt
import html
import io
import json
import os
import pathlib
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROOT = pathlib.Path(__file__).resolve().parents[1]
TEAMS = ROOT / "shared" / "team-schedule" / "teams"
REPO = "https://github.com/sffs-class-sites/class-sites"
UA = "Mozilla/5.0 (compatible; schedule-check)"
SHEET_RE = re.compile(r"https://docs\.google\.com/spreadsheets/d/([A-Za-z0-9_-]+)[^\"'\s<>]*")
FIELDS = ("time", "court", "location", "opponent", "home_away")
RETRY_WAITS = (60, 300, 900)   # seconds before each further try when a check fails
LABEL = {"time": "time", "court": "court", "location": "place", "opponent": "opponent", "home_away": "home/away"}


class CheckFailed(Exception):
    pass


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read().decode("utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001 - any failure is reported the same way
        raise CheckFailed(f"could not open {url} ({e})")


def sheet_link(page_html, link_text):
    """(sheet id, gid) of the Sheets link whose text contains link_text; else the only Sheets link."""
    links = []
    for m in re.finditer(r"<a\b([^>]*)>(.*?)</a>", page_html, re.S | re.I):
        href = re.search(r"href\s*=\s*[\"']([^\"']+)", m.group(1))
        s = href and SHEET_RE.match(html.unescape(href.group(1)))
        if s:
            text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(2)))).strip()
            gid = re.search(r"[#?&]gid=(\d+)", s.group(0))
            links.append((s.group(1), gid.group(1) if gid else "0", text))
    want = [x for x in links if link_text.lower() in x[2].lower()]
    if want:
        return want[0][:2]
    ids = {x[0] for x in links}
    if len(ids) == 1:
        return links[0][:2]
    title = re.search(r"<title[^>]*>(.*?)</title>", page_html, re.S | re.I)
    title = re.sub(r"\s+", " ", html.unescape(title.group(1))).strip()[:80] if title else ""
    raise CheckFailed(f"no schedule link with the words \"{link_text}\" on the league page "
                      f"({len(ids)} Google Sheets links found; the page was titled \"{title}\", "
                      f"{len(page_html)} characters)")


def sheet_id(url):
    m = SHEET_RE.match(url or "")
    return m.group(1) if m else None


def iso_date(s):
    s = re.sub(r"^[A-Za-z]+,\s*", "", s.strip())   # drop the weekday
    for f in ("%B %d, %Y", "%b %d, %Y", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    raise CheckFailed(f"unreadable date in the league sheet: {s!r}")


def hhmm(s):
    s = s.strip().upper().replace(".", "")
    for f in ("%I:%M %p", "%I %p", "%H:%M"):
        try:
            return dt.datetime.strptime(s, f).strftime("%H:%M")
        except ValueError:
            pass
    raise CheckFailed(f"unreadable time in the league sheet: {s!r}")


def league_games(csv_text, watch):
    """{date: game} for this team, from the league CSV (header row: Date, Time, Court, Location, Home, Away, Division)."""
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    need = {"Date", "Time", "Court", "Location", "Home", "Away", "Division"}
    if not rows or not need <= set(rows[0]):
        raise CheckFailed("the league sheet's columns changed; expected " + ", ".join(sorted(need)))
    out = {}
    for r in rows:
        if r["Division"].strip() != watch["division"]:
            continue
        home, away = r["Home"].strip(), r["Away"].strip()
        if watch["team"] not in (home, away):
            continue
        d = iso_date(r["Date"])
        if d in out:
            raise CheckFailed(f"two games for {watch['team']} on {d} in the league sheet")
        out[d] = {"time": hhmm(r["Time"]), "court": r["Court"].strip(), "location": r["Location"].strip(),
                  "opponent": away if home == watch["team"] else home,
                  "home_away": "Home" if home == watch["team"] else "Away"}
    if not out:
        raise CheckFailed(f"no games for {watch['team']} in {watch['division']} in the league sheet")
    return out


def our_games(team):
    loc = team["watch"]["location"]
    return {g["date"]: {"time": g["time"], "court": g["court"], "location": loc,
                        "opponent": g["opponent"], "home_away": g["home_away"]}
            for g in team["games"] if not g.get("no_game")}


def day(d):
    return dt.date.fromisoformat(d).strftime("%a %b %-d")


def clock(t):
    h, m = map(int, t.split(":"))
    return f"{(h + 11) % 12 + 1}:{m:02d} {'AM' if h < 12 else 'PM'}"


def show(g):
    return f"{clock(g['time'])}, {g['court']}, {g['location']}, vs. {g['opponent']} ({g['home_away']})"


def compare(ours, theirs):
    """Plain-English lines, one per difference; empty when they match."""
    lines = []
    for d in sorted(set(ours) | set(theirs)):
        a, b = ours.get(d), theirs.get(d)
        if a and not b:
            lines.append(f"{day(d)}: removed by the league (was {show(a)})")
        elif b and not a:
            lines.append(f"{day(d)}: new game ({show(b)})")
        else:
            ch = [f"{LABEL[k]} {clock(a[k]) if k == 'time' else a[k]} -> {clock(b[k]) if k == 'time' else b[k]}"
                  for k in FIELDS if a[k] != b[k]]
            if ch:
                lines.append(f"{day(d)}: " + "; ".join(ch))
    return lines


def check_team(team, get=fetch):
    """dict: status ok|changed|failed, lines, sheet url."""
    w = team["watch"]
    try:
        sid, gid = sheet_link(get(w["page"]), w["link_text"])
        url = f"https://docs.google.com/spreadsheets/d/{sid}/edit?gid={gid}#gid={gid}"
        text = get(f"https://docs.google.com/spreadsheets/d/{sid}/export?format=csv&gid={gid}")
        if text.lstrip().startswith("<"):
            raise CheckFailed(f"the league sheet {url} did not open as a spreadsheet (deleted or not shared?)")
        lines = compare(our_games(team), league_games(text, w))
    except CheckFailed as e:
        return {"status": "failed", "lines": [str(e)], "sheet": None}
    if sid != sheet_id(team["source"]["url"]):
        lines.append(f"The league now publishes its schedule in a different sheet: {url} "
                     f"(the widget's \"{team['source']['label']}\" link still points to the old one)")
    return {"status": "changed" if lines else "ok", "lines": lines, "sheet": url}


def check_with_retries(team, get=fetch, waits=RETRY_WAITS, sleep=time.sleep):
    """check_team, tried again after each wait while it fails; the result carries the number of tries."""
    result = check_team(team, get)
    tries = 1
    for wait in waits:
        if result["status"] != "failed":
            break
        print(f"Try {tries} failed: {result['lines'][0]}. Trying again in {wait // 60} min.", flush=True)
        sleep(wait)
        result = check_team(team, get)
        tries += 1
    return {**result, "tries": tries}


def compose(team, result):
    name = team["title"]
    if result["status"] == "ok":
        return None, f"{name}: all {len(our_games(team))} games match the league's schedule."
    if result["status"] == "failed":
        subject = f"Team schedule check could not run: {team['team']}"
        lines = [f"The weekly check of {name} against the league's schedule could not run:", "",
                 f"  {result['lines'][0]}", ""]
        if result.get("tries", 1) > 1:
            lines += [f"It was tried {result['tries']} times over about {sum(RETRY_WAITS) // 60} minutes.", ""]
        lines.append(f"League page: {team['watch']['page']}")
    else:
        n = len(result["lines"])
        subject = f"Team schedule changed: {team['team']} ({n} {'change' if n == 1 else 'changes'})"
        lines = [f"The league's schedule no longer matches {name} on the class site:", ""]
        lines += [f"  - {x}" for x in result["lines"]]
        lines += ["", f"League schedule: {result['sheet']}"]
    lines += ["", "The class site still shows the old details until the team file is updated: "
              f"shared/team-schedule/teams/{team['id']}.json in {REPO} "
              "(ask a Claude session to update it from this email).",
              "This check runs on Tuesdays (.github/workflows/team-schedule-watch.yml)."]
    return subject, "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true", help="email when something changed or the check failed")
    ap.add_argument("--to", default=os.environ.get("UPDATES_NOTIFY_TO", ""))
    a = ap.parse_args()
    teams = [json.loads(p.read_text()) for p in sorted(TEAMS.glob("*.json"))]
    teams = [t for t in teams if t.get("watch")]
    failed = False
    for t in teams:
        today = dt.date.today().isoformat()
        if max(g["date"] for g in t["games"]) < today:
            print(f"{t['title']}: season over, not checked.")
            continue
        r = check_with_retries(t)
        subject, body = compose(t, r)
        print(f"### {subject or 'No change'}\n\n```\n{body}\n```\n")
        if subject and a.send:
            pw = os.environ.get("BOT_GMAIL_APP_PASSWORD", "")
            if not (a.to and pw):
                sys.exit("cannot email: needs --to (or UPDATES_NOTIFY_TO) and BOT_GMAIL_APP_PASSWORD")
            from notify_changes import send
            send(subject, body, a.to, pw)
            print(f"Emailed {a.to}.")
        failed = failed or r["status"] == "failed"
    if not teams:
        print("No team has a watch block; nothing to check.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
