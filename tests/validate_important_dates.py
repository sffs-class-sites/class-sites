#!/usr/bin/env python3
"""Check each school year's data file against its transcribed source calendar.

data.json is 2026-27; each later year is data-YYYY-YY.json beside its source-YYYY-YY.txt.
Every dated line in the source must match exactly one event (start, end, star),
every event must come from a source line, and dates must fall in the school year.
UIDs must be unique across all years (a family may import both).
"""
import datetime as dt
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "build"))
from style import data_issues  # noqa: E402  house style: a capital after a colon
DIR = ROOT / "shared/important-dates"

MONTHS = {m: i + 1 for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July",
     "August", "September", "October", "November", "December"])}
SHORT = {k[:3]: v for k, v in MONTHS.items()}

LINE = re.compile(r"^(January|February|March|April|May|June|July|August|September|October|November|December)\s+"
                  r"(\d{1,2})(?:-(?:(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+)?(\d{1,2}))?\s+(.*)$")


def year_files():
    """[(data path, school_year)] for data.json and every data-YYYY-YY.json."""
    paths = [DIR / "data.json"] + sorted(DIR.glob("data-????-??.json"))
    return [(p, json.loads(p.read_text())["school_year"]) for p in paths]


def parse_source(src, first_year):
    def year_for(month):
        return first_year if month >= 8 else first_year + 1
    out = []
    for line in src.splitlines():
        m = LINE.match(line.strip())
        if not m:
            continue
        mon = MONTHS[m.group(1)]
        start = dt.date(year_for(mon), mon, int(m.group(2)))
        end = None
        if m.group(4):
            emon = SHORT[m.group(3)] if m.group(3) else mon
            end = dt.date(year_for(emon), emon, int(m.group(4)))
        rest = m.group(5).strip()
        out.append({"date": start.isoformat(), "end": end.isoformat() if end else None,
                    "star": rest.endswith("*"), "text": rest})
    return out


def check_year(path, sy):
    errors = []
    data = json.loads(path.read_text())
    first_year = int(sy[:4])
    if path.name != "data.json" and path.name != f"data-{sy}.json":
        errors.append(f"school_year {sy!r} does not match the file name")
    src_path = DIR / f"source-{sy}.txt"
    if not src_path.exists():
        return data, [f"no {src_path.name} beside {path.name}"]
    src = parse_source(src_path.read_text(), first_year)
    evs = data["events"]
    valid_cats = set(data["categories"])
    if len(src) != len(evs):
        errors.append(f"source has {len(src)} dated lines, data.json has {len(evs)} events")
    key = lambda e: (e["date"], e.get("end") or None)
    by_key = {}
    for e in evs:
        by_key.setdefault(key(e), []).append(e)
        if e["cat"] not in valid_cats:
            errors.append(f"{e['date']}: unknown category {e['cat']!r}")
        if e.get("end") and e["end"] <= e["date"]:
            errors.append(f"{e['date']}: end {e['end']} is not after start")
        first = e["title"].split()[0].lower().strip("'")
    for s in src:
        matches = by_key.get(key(s), [])
        if not matches:
            errors.append(f"missing from the data file: {s['date']}{'–' + s['end'] if s['end'] else ''} {s['text']}")
            continue
        e = matches.pop(0)
        if bool(e.get("star")) != s["star"]:
            errors.append(f"{s['date']}: star mismatch (source {s['star']}, data {e.get('star')})")
        if re.sub(r"[^a-z0-9-]", "", e["title"].split()[0].lower()) not in re.sub(r"[^a-z0-9 -]", "", s["text"].lower()):
            errors.append(f"{s['date']}: title {e['title']!r} not found in source line {s['text']!r}")
    leftovers = [e for v in by_key.values() for e in v]
    for e in leftovers:
        errors.append(f"in the data file but not in the source: {e['date']} {e['title']}")
    for e in evs:
        if not (f"{first_year}-08-01" <= e["date"] and (e.get("end") or e["date"]) <= f"{first_year + 1}-06-30"):
            errors.append(f"{e['date']}: outside the {sy} school year")
    for issue in data_issues(data):
        errors.append(f"after a colon, start the next word with a capital letter: {issue}")
    return data, [f"{path.name}: {x}" for x in errors]


def main():
    errors, seen, years, total = [], {}, [], 0
    for path, sy in year_files():
        data, errs = check_year(path, sy)
        errors += errs
        years.append(sy)
        total += len(data["events"])
        for e in data["events"]:
            if e.get("uid") in seen:
                errors.append(f"uid {e['uid']} is in both {seen[e['uid']]} and {path.name}")
            seen[e.get("uid")] = path.name
    if len(set(years)) != len(years):
        errors.append(f"two files claim the same school_year: {years}")
    if errors:
        print("FAIL\n  " + "\n  ".join(errors))
        return 1
    print(f"OK: {total} events in {len(years)} school years ({', '.join(years)}) match their source PDFs' lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
