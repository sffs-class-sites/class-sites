#!/usr/bin/env python3
"""Checks build/watch_team_schedule.py offline, against fixtures of the league page and sheet."""
import copy
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "build"))
import watch_team_schedule as w  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "league-watch"
PAGE = (FIX / "league-page.html").read_text()
CSV = (FIX / "master-schedule.csv").read_text()
TEAM = json.loads((ROOT / "shared" / "team-schedule" / "teams" / "hoops-2034-2027-winter.json").read_text())
failures = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    cond or failures.append(msg)


def getter(page=PAGE, sheet=CSV):
    def get(url):
        if "/export?format=csv" in url:
            if sheet is None:
                raise w.CheckFailed(f"could not open {url} (HTTP Error 410: Gone)")
            return sheet
        return page
    return get


sid, gid = w.sheet_link(PAGE, TEAM["watch"]["link_text"])
check(sid == "1eJbUXmhsM5DncS7QOJGAjxoA1xxEZCV4_JEC6sOIKqE" and gid == "0", f"finds the schedule link by its words ({sid}, gid {gid})")

theirs = w.league_games(CSV, TEAM["watch"])
check(len(theirs) == 8 and theirs["2027-01-03"]["home_away"] == "Away" and theirs["2027-01-10"]["home_away"] == "Home",
      "reads 8 games for Super Friends, Home/Away from our side, not Kinder Super Friends'")

r = w.check_team(TEAM, getter())
check(r["status"] == "ok" and r["lines"] == [], f"today's team file matches the league sheet ({r['lines']})")
s, b = w.compose(TEAM, r)
check(s is None and "all 8 games match" in b, "a clean week sends no email")

moved = CSV.replace('"Sunday, January 24, 2027",8:00 AM,Court 2', '"Sunday, January 24, 2027",9:00 AM,Court 1')
moved = moved.replace("Pegasus 1,Super Friends", "Pegasus 2,Super Friends")
moved += '"Sunday, March 7, 2027",10:00 AM,Court 2,St. Stephen,Super Friends,Cubs,2027 Winter — 1st Boys\n'
moved = "\n".join(x for x in moved.split("\n") if not x.startswith('"Sunday, February 21, 2027",11:00 AM,Court 2,St. Stephen,Super Friends'))
r = w.check_team(TEAM, getter(sheet=moved))
check(r["status"] == "changed" and len(r["lines"]) == 4, f"four differences found ({len(r['lines'])})")
check("Sun Jan 24: time 8:00 AM -> 9:00 AM; court Court 2 -> Court 1" in r["lines"], "a moved time and court, in one line")
check(any(x.startswith("Sun Feb 21: removed") for x in r["lines"]) and any(x.startswith("Sun Mar 7: new game (10:00 AM") for x in r["lines"]),
      "a removed game and an added game")
check("Sun Feb 28: opponent Pegasus 1 -> Pegasus 2" in r["lines"], "a changed opponent")
s, b = w.compose(TEAM, r)
check(s == "Team schedule changed: Super Friends (4 changes)" and "  - Sun Jan 24: time" in b and "League schedule: https://docs.google.com/" in b,
      f"the email says what changed and links the sheet ({s})")

r = w.check_team(TEAM, getter(sheet=None))
s, b = w.compose(TEAM, r)
check(r["status"] == "failed" and s.startswith("Team schedule check could not run") and "410" in b, "a deleted sheet is reported, not ignored")

r = w.check_team(TEAM, getter(page="<p>Schedules coming soon</p>"))
check(r["status"] == "failed" and "no schedule link" in r["lines"][0], "a league page without the link is reported")

r = w.check_team(TEAM, getter(page="<title>\n Site down </title>"))
check('titled "Site down"' in r["lines"][0], "a page without the link is described, so the email hints at the cause")


def flaky(bad_pages):
    """A league page that lacks the link the first bad_pages times it is opened."""
    left = [bad_pages]

    def get(url):
        if "/export?format=csv" not in url and left[0]:
            left[0] -= 1
            return "<p>Back soon</p>"
        return getter()(url)
    return get


slept = []
r = w.check_with_retries(TEAM, flaky(1), sleep=slept.append)
check(r["status"] == "ok" and slept == [60] and w.compose(TEAM, r)[0] is None, "a one-off bad page is retried and sends no email")
slept.clear()
r = w.check_with_retries(TEAM, flaky(99), sleep=slept.append)
s, b = w.compose(TEAM, r)
check(r["status"] == "failed" and slept == [60, 300, 900] and "tried 4 times over about 21 minutes" in b, "a page that stays bad is emailed after 4 tries")
slept.clear()
r = w.check_with_retries(TEAM, getter(sheet=moved), sleep=slept.append)
check(r["status"] == "changed" and slept == [], "a changed game is reported at once, without retrying")

old = copy.deepcopy(TEAM)
old["source"]["url"] = "https://docs.google.com/spreadsheets/d/1yt4BqKV1B9GRYvB8HigbZp232yIL1bL7k44elidcheU/edit"
r = w.check_team(old, getter())
check(r["status"] == "changed" and "different sheet" in r["lines"][0], "a league sheet that moved is reported, so the widget's link gets fixed")

if failures:
    sys.exit(f"test_watch_team_schedule: {len(failures)} failure(s)")
print("test_watch_team_schedule: ok")
