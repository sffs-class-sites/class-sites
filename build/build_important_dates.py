#!/usr/bin/env python3
"""Build the Important Dates embed page from every school year's data file.

Input: shared/important-dates/data.json (2026-27) and data-YYYY-YY.json for each later year.
Output: _site/shared/important-dates/index.html (+ each data file, events.ics for data.json's
year and events-YYYY-YY.ics for the others).

One page holds every year; a school-year picker in the title row chooses which one shows.
It opens on the school year today falls in (shared/school-years.json, rolling over the day
after the last day of school); ?year=YYYY-YY opens another.

Design rules (see docs/architecture.md §7 and the Google Sites playbook):
- Served by GitHub Pages and embedded BY URL in every class Google Site.
- Fills whatever box Sites gives it: one scroll region, scroll hint on phones.
- Interactive controls are <button>s + JS. No href="#..." anywhere.
- Outbound links open in a new tab (Sites' sandbox blocks top-level navigation).
- A <meta name="sffs-embed"> marker carries id@version for the monitor.
"""
import datetime as dt
import hashlib
import html
import json
import pathlib
import re
import sys
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import classinfo

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "shared" / "important-dates"
SRC = SRC_DIR / "data.json"
OUT = ROOT / "_site" / "shared" / "important-dates"

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTHS_LONG = ["January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December"]
CAT_ORDER = ["noschool", "break", "early", "event", "info"]


def d(s):
    return dt.date.fromisoformat(s)


def fmt_range(e):
    a = d(e["date"])
    if not e.get("end"):
        return f"{MONTHS[a.month-1]} {a.day}"
    b = d(e["end"])
    if a.month == b.month:
        return f"{MONTHS[a.month-1]} {a.day}–{b.day}"
    return f"{MONTHS[a.month-1]} {a.day} – {MONTHS[b.month-1]} {b.day}"


def q(v):
    """encodeURIComponent equivalent."""
    return urllib.parse.quote(v, safe="-_.!~*'()")


def full_details(e):
    b, t = e.get("badge") or "", e.get("details") or ""
    return f"{b}. {t}" if b and t else (b or t)


def span(e):
    a = d(e["date"])
    b = d(e.get("end") or e["date"]) + dt.timedelta(days=1)  # all-day end is exclusive
    return a, b


def gcal_url(e):
    a, b = span(e)
    return ("https://calendar.google.com/calendar/render?action=TEMPLATE"
            f"&text={q(e['title'])}&dates={a:%Y%m%d}/{b:%Y%m%d}&details={q(full_details(e))}&location={q('SFFS')}")


def outlook_url(e):
    a, b = span(e)
    return ("https://outlook.live.com/calendar/0/deeplink/compose?path=/calendar/action/compose&rru=addevent"
            f"&startdt={q(a.isoformat() + 'T00:00:00')}&enddt={q(b.isoformat() + 'T00:00:00')}"
            f"&subject={q(e['title'])}&body={q(full_details(e))}&location={q('SFFS')}&allday=true")


def slugify(text):
    """Same as the live embed. Names per-event .ics files; UIDs are stored in data.json, not derived."""
    return re.sub(r"(^-|-$)", "", re.sub(r"[^a-z0-9]+", "-", (text or "").lower()))[:40] or "event"


def ics_escape(s):
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def ics_event(e, uid):
    a, b = span(e)
    lines = ["BEGIN:VEVENT", f"UID:{uid}", "DTSTAMP:20260101T000000Z",
             f"DTSTART;VALUE=DATE:{a:%Y%m%d}", f"DTEND;VALUE=DATE:{b:%Y%m%d}",
             f"SUMMARY:{ics_escape(e['title'])}"]
    if full_details(e):
        lines.append(f"DESCRIPTION:{ics_escape(full_details(e))}")
    lines.append("END:VEVENT")
    return "\r\n".join(lines)


def ics_calendar(vevents):
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//SFFS Class Page//Important Dates//EN\r\n"
            "CALSCALE:GREGORIAN\r\n" + "\r\n".join(vevents) + "\r\nEND:VCALENDAR\r\n")


def check_uids(events):
    """Every event carries its own stored uid (docs/dates-pipeline.md). Never recompute one:
    a changed UID duplicates the event in every family calendar that already imported it."""
    errors, seen = [], set()
    for e in events:
        uid = e.get("uid")
        if not uid:
            errors.append(f"{e['date']} {e['title']!r}: no uid. Assign one once, when the event is approved, "
                          f"e.g. {e['date']}-{slugify(e['title'])}@sffs-calendar, and never change it")
        elif uid in seen:
            errors.append(f"{e['date']} {e['title']!r}: duplicate uid {uid}")
        seen.add(uid)
    if errors:
        sys.exit("uid check failed:\n  " + "\n  ".join(errors))


def load_years():
    """[data] for data.json and every data-YYYY-YY.json, oldest school year first."""
    paths = [SRC] + sorted(SRC_DIR.glob("data-????-??.json"))
    years = [json.loads(p.read_text()) for p in paths]
    for p, y in zip(paths, years):
        if not re.fullmatch(r"\d{4}-\d{2}", y.get("school_year", "")):
            sys.exit(f"{p.name}: school_year must be like 2027-28")
    years.sort(key=lambda y: y["school_year"])
    if len({y["school_year"] for y in years}) != len(years):
        sys.exit("two Important Dates files claim the same school_year")
    return years


def year_label(data):
    """’26–’27, from the data file's title ("Important Dates ’26–’27")."""
    return data["title"].split()[-1]


def build(years):
    if isinstance(years, dict):
        years = [years]
    all_events = [e for y in years for e in y["events"]]
    check_uids(all_events)
    raw = json.dumps(years, sort_keys=True, ensure_ascii=False).encode()
    version = f"{max(y['source']['revised'] for y in years)}.{hashlib.sha256(raw).hexdigest()[:8]}"
    data = years[0]  # shared wording: star note and category names are the same every year
    vevents, metas, ics_by_year = [], [], {}
    year_of = {}
    for y in years:
        for e in y["events"]:
            year_of[e["uid"]] = y["school_year"]
    events = sorted(all_events, key=lambda e: e["date"])

    rows, months_seen = [], []
    for i, e in enumerate(events):
        a = d(e["date"])
        sy = year_of[e["uid"]]
        mkey = f"m-{a.year}-{a.month:02d}"
        if mkey not in months_seen:
            months_seen.append(mkey)
            rows.append(f'<tr class="month-row" id="{mkey}" data-month="{mkey}" data-year="{sy}">'
                        f'<td colspan="4">{MONTHS_LONG[a.month-1]} {a.year}</td></tr>')
        vevents.append(ics_event(e, e["uid"]))
        ics_by_year.setdefault(sy, []).append(vevents[-1])
        metas.append({"g": gcal_url(e), "o": outlook_url(e), "f": f"{e['date']}-{slugify(e['title'])}.ics", "t": e["title"]})
        cat = e["cat"]
        star = ' <span class="star" title="{0}" aria-label="{0}">*</span>'.format(html.escape(data["star_note"])) if e.get("star") else ""
        details = f'<div class="event-details">{html.escape(e["details"])}</div>' if e.get("details") else ""
        end_attr = f' data-date-end="{e["end"]}"' if e.get("end") else ""
        rows.append(
            f'<tr class="ev" data-i="{i}" data-year="{sy}" data-date="{e["date"]}"{end_attr} data-cat="{cat}" data-month="{mkey}">'
            f'<td class="date-cell">{fmt_range(e)}</td>'
            f'<td class="badge-cell"><span class="badge {cat}">{html.escape(e.get("badge") or data["categories"][cat])}</span></td>'
            f'<td class="what-cell"><div class="event-title">{html.escape(e["title"])}{star}</div>{details}</td>'
            f'<td class="action-cell"></td></tr>'
        )

    month_year = {m: year_of[e["uid"]] for e in events for m in [f"m-{d(e['date']).year}-{d(e['date']).month:02d}"]}
    month_btns = "".join(
        f'<button type="button" class="chip jump" data-jump="{m}" data-year="{month_year[m]}">{MONTHS[int(m[-2:])-1]}</button>'
        for m in months_seen)
    cat_btns = '<button type="button" class="chip cat on" data-cat="all" aria-pressed="true">All</button>' + "".join(
        f'<button type="button" class="chip cat" data-cat="{c}" aria-pressed="false"><span class="dot {c}"></span>{html.escape(data["categories"][c])}</button>'
        for c in CAT_ORDER if any(e["cat"] == c for e in events))
    footer = "".join(f'<div class="per-year" data-year="{y["school_year"]}">'
                     + "".join(f"<p>{html.escape(p)}</p>" for p in y["footer"]) + "</div>" for y in years)
    subtitles = "".join(
        f'<p class="subtitle per-year" data-year="{y["school_year"]}"><a class="src" href="{html.escape(y["source"]["url"])}" '
        f'target="_blank" rel="noopener noreferrer">Taken from the school\'s PDF ↗</a> {html.escape(y["subtitle"])}</p>' for y in years)
    sources = "".join(
        f'<a class="source-link per-year" data-year="{y["school_year"]}" href="{html.escape(y["source"]["url"])}" '
        f'target="_blank" rel="noopener noreferrer">{html.escape(y["source"]["label"])} ↗</a>' for y in years)
    options = "".join(
        f'<option value="{y["school_year"]}">Academic Year {html.escape(year_label(y))}</option>' for y in years)
    years_meta = [{"sy": y["school_year"], "end_year": int(y["school_year"][:4]) + 1, "label": year_label(y)} for y in years]

    page = TEMPLATE
    for k, v in {
        "{{ID}}": data["id"],
        "{{VERSION}}": version,
        "{{SUBTITLES}}": subtitles,
        "{{SOURCES}}": sources,
        "{{YEAR_OPTIONS}}": options,
        "{{YEARS_JSON}}": json.dumps(years_meta, ensure_ascii=False),
        "{{ICS_YEAR_JSON}}": json.dumps([year_of[e["uid"]] for e in events]),
        "{{STAR_NOTE}}": html.escape(data["star_note"]),
        "{{MONTH_BUTTONS}}": month_btns,
        "{{CAT_BUTTONS}}": cat_btns,
        "{{ROWS}}": "\n".join(rows),
        "{{FOOTER}}": footer,
        "{{ICS_EVENTS_JSON}}": json.dumps(vevents).replace("</", "<\\/"),
        "{{META_JSON}}": json.dumps(metas, ensure_ascii=False).replace("</", "<\\/"),
        "{{CLASS_JS}}": classinfo.class_js(),
        "{{LANG_JS}}": classinfo.lang_js(),
    }.items():
        page = page.replace(k, v)
    return page, {sy: ics_calendar(v) for sy, v in ics_by_year.items()}, version


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="sffs-embed" content="{{ID}}@{{VERSION}}">
<meta name="robots" content="noindex">
<title>Important Dates</title>
<style>
:root{
  --ink:#1f2937;--sub:#5b6472;--line:#e2e5ea;--bg:#fff;--panel:#f7f8fa;
  --accent:#3457a6;--accent-light:#eaeffb;
  --noschool:#c0392b;--noschool-bg:#fdecea;--break:#7a4fb5;--break-bg:#f2ebfa;
  --early:#b4720a;--early-bg:#fdf3e0;--event:#1a7f5a;--event-bg:#e7f6ef;
  --info:#2166b0;--info-bg:#e8f1fb;--today-bg:#fff6d8;--today-border:#e3c22b;
}
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{overflow:hidden;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;color:var(--ink);background:var(--bg);line-height:1.45}
.wrap{height:100%;overflow-y:auto;overscroll-behavior:contain;scrollbar-width:thin;border:2px solid #d6dff5;border-radius:12px;padding:16px 16px 16px}
header{margin-bottom:10px}
h1{font-size:1.35rem;margin:0 0 4px}
.title-row{display:flex;align-items:center;gap:8px}
.title-row h1{flex:0 1 auto;white-space:nowrap}
.year-pick{flex:0 1 auto;min-width:0;margin-right:auto;font-family:inherit;font-weight:700;font-size:.82rem;line-height:1.2;color:var(--accent);background:var(--accent-light);border:1px solid #c9d5f0;border-radius:999px;padding:5px 26px 5px 10px;cursor:pointer;-webkit-appearance:none;appearance:none;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6'%3E%3Cpath d='M0 0l5 6 5-6z' fill='%233457a6'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 10px center}
.year-pick.other{color:#7a4a00;background-color:#fdf3e0;border-color:#e8c27a;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6'%3E%3Cpath d='M0 0l5 6 5-6z' fill='%237a4a00'/%3E%3C/svg%3E")}
.year-pick:focus-visible{outline:3px solid #f0a055;outline-offset:2px}
.per-year[hidden]{display:none}
.btn.tiny{padding:5px 9px;font-size:.74rem}
#hdr-toggle[hidden],#hdr-more[hidden]{display:none}
.subtitle{margin:0 0 10px;color:var(--sub);font-size:.9rem}
.subtitle .src{color:var(--accent);font-weight:600;text-decoration:none}
.subtitle .src:hover{text-decoration:underline}
.class-line{display:inline-block;margin:0 0 8px;padding:4px 10px;border-radius:999px;background:var(--accent-light);color:var(--accent);font-weight:700;font-size:.82rem}
.class-line[hidden]{display:none}
.header-actions{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.btn,.source-link{display:inline-flex;align-items:center;gap:6px;font-family:inherit;font-weight:600;font-size:.82rem;line-height:1;padding:8px 12px;border-radius:999px;border:1px solid var(--line);background:#fff;color:var(--accent);text-decoration:none;cursor:pointer}
.btn:hover,.source-link:hover{background:var(--accent-light)}
.toolbar{position:sticky;top:-16px;z-index:5;background:#fff;margin:0 -16px;padding:10px 16px 8px;border-bottom:1px solid var(--line)}
.row{display:flex;gap:6px;overflow-x:auto;scrollbar-width:none;padding-bottom:2px}
.row::-webkit-scrollbar{display:none}
.row+.row{margin-top:6px}
.chip{flex:0 0 auto;font-family:inherit;font-weight:600;font-size:.8rem;line-height:1;padding:7px 11px;border-radius:999px;border:1px solid var(--line);background:var(--panel);color:var(--ink);cursor:pointer;display:inline-flex;align-items:center;gap:6px}
.chip:hover{background:var(--accent-light)}
.chip.on,.chip.pref.on{background:var(--accent);border-color:var(--accent);color:#fff}
.chip:focus-visible,.btn:focus-visible,.add:focus-visible{outline:3px solid #f0a055;outline-offset:2px}
.chip[hidden]{display:none}
.chip.full{display:none;text-decoration:none;color:var(--accent)}
.toggle{font-size:.8rem;color:var(--sub);display:inline-flex;align-items:center;gap:6px;margin-left:auto;white-space:nowrap}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block}
.dot.noschool{background:var(--noschool)}.dot.break{background:var(--break)}.dot.early{background:var(--early)}.dot.event{background:var(--event)}.dot.info{background:var(--info)}
table{width:100%;border-collapse:collapse;margin-top:6px}
td{padding:9px 8px;border-bottom:1px solid var(--line);vertical-align:top;font-size:.9rem}
.month-row td{background:var(--panel);font-weight:700;color:var(--accent);padding:7px 8px;scroll-margin-top:96px}
.date-cell{white-space:nowrap;font-weight:700;width:1%}
.badge{display:inline-block;font-family:inherit;font-weight:700;font-size:.72rem;line-height:1;padding:5px 8px;border-radius:999px;white-space:nowrap}
.badge.noschool{color:var(--noschool);background:var(--noschool-bg)}.badge.break{color:var(--break);background:var(--break-bg)}
.badge.early{color:var(--early);background:var(--early-bg)}.badge.event{color:var(--event);background:var(--event-bg)}.badge.info{color:var(--info);background:var(--info-bg)}
.event-title{font-weight:600}
.next-flag{display:inline-block;margin-left:8px;font-size:.7rem;font-weight:800;letter-spacing:.04em;color:#fff;background:var(--accent);border-radius:999px;padding:3px 7px;vertical-align:2px}
.addall-note{margin:8px 0 0;color:var(--sub);font-size:.8rem}
.pref-row{margin-top:10px;padding:10px 12px;background:var(--panel);border:1px solid var(--line);border-radius:12px}
.pref-label{margin:0 0 8px;font-size:.84rem;font-weight:600}
.pref-pills{display:flex;flex-wrap:wrap;gap:6px}
.pref-hint{display:block;margin-top:6px;font-size:.75rem;color:var(--sub)}
.event-details{color:var(--sub);font-size:.84rem}
.star{color:var(--early);font-weight:700;cursor:help}
.action-cell{white-space:nowrap;text-align:right;width:1%}
.add{font-family:inherit;font-weight:600;font-size:.75rem;line-height:1;padding:6px 9px;border-radius:8px;border:1px solid var(--line);background:#fff;color:var(--accent);text-decoration:none;cursor:pointer;display:inline-block;margin-left:4px}
.add:hover{background:var(--accent-light)}
tr.today td{background:var(--today-bg)}
tr.today td:first-child{box-shadow:inset 4px 0 0 var(--today-border)}
tr[hidden]{display:none}
.empty{padding:18px;text-align:center;color:var(--sub)}
footer{margin-top:14px;color:var(--sub);font-size:.8rem}
footer p{margin:4px 0}
.sffs-fade{position:fixed;left:2px;right:2px;bottom:2px;height:58px;z-index:8;pointer-events:none;background:linear-gradient(to bottom,rgba(255,255,255,0),#fff 72%);border-radius:0 0 10px 10px}
.sffs-hint{position:fixed;left:50%;bottom:12px;transform:translateX(-50%);z-index:9;pointer-events:none;white-space:nowrap;font:600 12px/1 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;color:#3457a6;background:#eaeffb;border:1px solid #d6dff5;padding:7px 13px;border-radius:999px;box-shadow:0 1px 5px rgba(0,0,0,.13)}
.sffs-fade[hidden],.sffs-hint[hidden]{display:none}
/* Phone: three upcoming dates must fit under the filter bar on first load (tests/render_check.py).
   Filters become one swipeable row; each date is two lines: date, badge, add / title · details. */
@media (max-width:560px){
  .wrap{padding:12px}
  .toolbar{top:-12px;margin:0 -12px;padding:7px 12px;display:flex;gap:6px;overflow-x:auto;scrollbar-width:none}
  .toolbar::-webkit-scrollbar{display:none}
  .toolbar .row{flex:0 0 auto;overflow:visible;padding-bottom:0}
  .toolbar .row+.row{margin-top:0;padding-left:6px;border-left:1px solid var(--line)}
  .chip{padding:6px 10px;font-size:.78rem}
  .toggle{margin-left:0;padding-right:4px}
  h1{font-size:1.15rem;margin:0}
  header{margin-bottom:6px}  /* one line: title and the Options button; the rest folds under it (Ahin, 2026-11-11) */
  #hdr-more:not([hidden]){margin-top:6px}
  table,tbody,tr,td{display:block;width:100%}
  table{margin-top:0}
  /* Month headings repeat the card dates, so collapse them; they stay in place as month-jump targets. */
  tr.month-row td{height:0;margin:0;padding:0;border:0;overflow:hidden;font-size:0;line-height:0}
  tr.ev{border:1px solid var(--line);border-radius:10px;padding:4px 9px;margin:4px 0;display:grid;grid-template-columns:auto 1fr auto;column-gap:8px;row-gap:2px;align-items:center}
  tr.ev[hidden]{display:none}
  tr.ev td{border:0;padding:0;width:auto;font-size:.86rem;line-height:1.25}
  tr.today{background:var(--today-bg);border-color:var(--today-border)}
  tr.today td{background:none}
  tr.today td:first-child{box-shadow:none}
  .date-cell{grid-column:1;grid-row:1}
  .badge-cell{grid-column:2;grid-row:1}
  .badge{font-size:.68rem;padding:4px 7px}
  .action-cell{grid-column:3;grid-row:1}
  .what-cell{grid-column:1/4;grid-row:2}
  .event-title,.event-details{display:inline}
  .event-details{font-size:.8rem}
  .event-details::before{content:" · "}
  .next-flag{margin-left:6px;font-size:.7rem;padding:2px 6px}
  .add{margin:0;padding:5px 8px;font-size:.72rem}
  .sffs-fade{height:30px}
  .sffs-hint{bottom:6px;padding:5px 11px;font-size:11px}
  .chip.full:not([hidden]){display:inline-flex}
}
/* Narrow phone column (Sites gives 315-352px): one line per date so three fit in a short box.
   The category shows as a coloured edge (the filter chips above are the legend); tap a date for
   its badge and details. Measured in tests/render_check.py (THREE_UP_FRAME). */
@media (max-width:400px){
  .toolbar{padding:5px 12px}
  h1{font-size:1rem;line-height:1.2}
  .btn.tiny{padding:4px 8px;font-size:.7rem}
  header{margin-bottom:4px}
  .chip{padding:6px 9px}
  tr.ev{grid-template-columns:auto 1fr auto;column-gap:6px;row-gap:3px;padding:3px 6px 3px 7px;margin:2px 0;border-left-width:4px;border-left-color:var(--info);cursor:pointer}
  tr.ev[data-cat="noschool"]{border-left-color:var(--noschool)}tr.ev[data-cat="break"]{border-left-color:var(--break)}
  tr.ev[data-cat="early"]{border-left-color:var(--early)}tr.ev[data-cat="event"]{border-left-color:var(--event)}
  tr.ev td{font-size:.84rem;line-height:1.15}
  .date-cell{grid-column:1;grid-row:1;align-self:start;padding-top:1px}
  .what-cell{grid-column:2;grid-row:1;align-self:center}
  .action-cell{grid-column:3;grid-row:1;align-self:start}
  .badge-cell{display:none}
  .event-details{display:none}
  tr.ev.open .badge-cell{display:block;grid-column:1/4;grid-row:2}
  tr.ev.open .event-details{display:block;margin-top:2px}
  tr.ev.open .event-details::before{content:none}
  .add{padding:4px 6px;min-height:24px}
  .add .add-label{display:none}
  .add::after{content:" Add"}
  .date-cell .next-flag{display:block;width:max-content;margin:3px 0 0;font-size:.7rem;padding:2px 5px}
  .sffs-hint{bottom:4px;padding:4px 10px}
}
@media print{html,body{height:auto}body{overflow:visible}.wrap{height:auto;overflow:visible;border:0}.toolbar,.action-cell,.header-actions,.sffs-fade,.sffs-hint{display:none}}
</style>
</head>
<body>
<div class="wrap" id="wrap">
  <header>
    <div class="title-row"><h1>Important Dates</h1><select id="year" class="year-pick" aria-label="School year">{{YEAR_OPTIONS}}</select><button type="button" class="btn tiny" id="hdr-toggle" aria-expanded="false" aria-controls="hdr-more" hidden>Options</button></div>
    <div id="hdr-more">
    <p class="class-line" id="class-line" hidden></p>
    {{SUBTITLES}}
    <div class="header-actions">
      {{SOURCES}}
      <button type="button" class="btn" id="addall">Add all dates to my calendar</button>
    </div>
    <p class="addall-note" id="addall-note"></p>
    <div class="pref-row">
      <p class="pref-label">Which calendar do you use? Each date below will get one matching "add" button.</p>
      <div class="pref-pills" role="group" aria-label="Your calendar">
        <button type="button" class="chip pref" data-pref="google" aria-pressed="false">Google Calendar</button>
        <button type="button" class="chip pref" data-pref="outlook" aria-pressed="false">Outlook</button>
        <button type="button" class="chip pref" data-pref="apple" aria-pressed="false">Apple Calendar</button>
      </div>
      <span class="pref-hint">Remembers your choice next time you visit this page.</span>
    </div>
    </div>
  </header>
  <nav class="toolbar" id="toolbar" aria-label="Filter dates">
    <div class="row" role="group" aria-label="Show">{{CAT_BUTTONS}}
      <label class="toggle"><input type="checkbox" id="showpast"> Show past dates</label>
    </div>
    <div class="row" role="group" aria-label="Jump to month">{{MONTH_BUTTONS}}
      <a class="chip full" id="fullpage" href="" target="_blank" rel="noopener noreferrer" hidden>Full page &#8599;</a>
    </div>
  </nav>
  <table><tbody id="cal-body">
{{ROWS}}
  </tbody></table>
  <p class="empty" id="empty" hidden>Nothing matches this filter.</p>
  <footer>
    {{FOOTER}}
  </footer>
</div>
<div class="sffs-fade" hidden></div>
<div class="sffs-hint" hidden>Scroll for more &#8595;</div>
<script>
{{CLASS_JS}}
</script>
<script>
{{LANG_JS}}
</script>
<script>
(function(){
  var ICS = {{ICS_EVENTS_JSON}};
  var ICS_YEAR = {{ICS_YEAR_JSON}};
  var YEARS = {{YEARS_JSON}};
  var META = {{META_JSON}};
  var KEY = 'sffsCalendarPref', LABEL = {google: 'Google', outlook: 'Outlook', apple: 'Apple'};
  function safeGet(k){ try { return localStorage.getItem(k); } catch(e) { return null; } }
  function safeSet(k, v){ try { localStorage.setItem(k, v); } catch(e) {} }
  var w = document.getElementById('wrap');
  var bar = document.getElementById('toolbar');
  var rows = [].slice.call(document.querySelectorAll('tr.ev'));
  var months = [].slice.call(document.querySelectorAll('tr.month-row'));
  var jumps = [].slice.call(document.querySelectorAll('.chip.jump'));
  var cats = [].slice.call(document.querySelectorAll('.chip.cat'));
  var showPast = document.getElementById('showpast');
  var empty = document.getElementById('empty');
  var state = {cat: 'all', year: null};
  var pick = document.getElementById('year');
  var perYear = [].slice.call(document.querySelectorAll('.per-year'));

  function ymd(s){ var p = s.split('-'); return new Date(+p[0], +p[1]-1, +p[2]); }
  var today = new Date(); today.setHours(0,0,0,0);
  if (/[?&]today=\d{4}-\d{2}-\d{2}/.test(location.search)) { today = ymd(location.search.match(/today=(\d{4}-\d{2}-\d{2})/)[1]); }  // for tests
  function isPast(r){ return ymd(r.getAttribute('data-date-end') || r.getAttribute('data-date')) < today; }

  /* School year (Ahin, 2026-12-16): the page holds every published year and opens on the one today
     falls in (rolling over the day after the last day of school, shared/school-years.json). If today is
     past the newest published year, the newest shows; ?year=2027-28 opens another. Picking a year that
     isn't today's turns the picker amber, so next year's dates are never mistaken for this year's. */
  var nowEnd = SFFS.schoolYear(today).end_year, current = null;
  YEARS.forEach(function(y){ if (y.end_year === nowEnd) current = y.sy; });
  if (!current) current = nowEnd > YEARS[YEARS.length - 1].end_year ? YEARS[YEARS.length - 1].sy : YEARS[0].sy;
  var asked = /[?&]year=(\d{4}-\d{2})(?:&|$)/.exec(location.search);
  state.year = asked && YEARS.some(function(y){ return y.sy === asked[1]; }) ? asked[1] : current;

  /* Class and grade (CLAUDE.md section 1): placed with ?class=2034, the header names the grade in the
     chosen school year; ?grade=N previews another. Without ?class= the page is the schoolwide calendar. */
  var classLine = document.getElementById('class-line');
  function firstDay(sy){ var e = +sy.slice(0, 4) + 1; for (var i = 0; i < SFFS.YEARS.length; i++) if (SFFS.YEARS[i].end_year === e) return ymd(SFFS.YEARS[i].first_day); return new Date(e - 1, 8, 1); }
  function classFor(sy){
    var ci = SFFS.classInfo(location.search, sy === current ? today : firstDay(sy));
    classLine.hidden = !ci.cls; if (ci.cls) classLine.textContent = ci.heading;
    document.documentElement.setAttribute('data-class-status', ci.status);
  }
  function inYear(r){ return r.getAttribute('data-year') === state.year; }

  rows.forEach(function(r){
    var a = ymd(r.getAttribute('data-date')), b = ymd(r.getAttribute('data-date-end') || r.getAttribute('data-date'));
    if (a <= today && today <= b) r.classList.add('today');
  });
  var flag = document.createElement('span'); flag.className = 'next-flag'; flag.textContent = innerWidth <= 400 ? 'NEXT' : 'NEXT UP';
  function placeFlag(){
    /* Only in the year now under way: in another year "next" would mean nothing. */
    if (flag.parentNode) flag.parentNode.removeChild(flag);
    if (state.year !== current) return;
    var up = null;
    rows.forEach(function(r){ if (!up && inYear(r) && !isPast(r)) up = r; });
    /* Narrow frames: under the date, where there is room beside a two-line title. */
    if (up && !up.classList.contains('today')) up.querySelector(innerWidth <= 400 ? '.date-cell' : '.event-title').appendChild(flag);
  }

  function apply(){
    var allPast = rows.every(function(r){ return !inYear(r) || isPast(r); });  // year over or stale calendar: never render empty
    var past = showPast.checked || allPast, any = false;
    rows.forEach(function(r){
      var hide = !inYear(r) || (!past && isPast(r)) || (state.cat !== 'all' && r.getAttribute('data-cat') !== state.cat);
      r.hidden = hide; if (!hide) any = true;
    });
    months.forEach(function(m){
      var key = m.getAttribute('data-month');
      var vis = rows.some(function(r){ return !r.hidden && r.getAttribute('data-month') === key; });
      m.hidden = !vis;
      jumps.forEach(function(j){ if (j.getAttribute('data-jump') === key) j.hidden = !vis; });
    });
    empty.hidden = any;
    perYear.forEach(function(el){ el.hidden = el.getAttribute('data-year') !== state.year; });
    pick.value = state.year;
    pick.classList.toggle('other', state.year !== current);
    pick.title = state.year !== current ? 'Not the school year under way now' : '';
    cats.forEach(function(c){ var on = c.getAttribute('data-cat') === state.cat; c.classList.toggle('on', on); c.setAttribute('aria-pressed', on); });
    hint();
  }

  function jump(id){
    var t = document.getElementById(id); if (!t) return;
    var top = t.getBoundingClientRect().top - w.getBoundingClientRect().top - w.clientTop + w.scrollTop - bar.offsetHeight - 2;  // land just under the stuck filter bar
    try { w.scrollTo({top: Math.max(0, top), behavior: 'smooth'}); } catch(e) { w.scrollTop = Math.max(0, top); }
  }

  cats.forEach(function(c){ c.addEventListener('click', function(){ state.cat = c.getAttribute('data-cat'); apply(); }); });
  /* Narrow frames hide each date's badge and details; tapping the date shows them. */
  rows.forEach(function(r){
    r.setAttribute('aria-expanded', 'false');
    r.addEventListener('click', function(ev){
      if (ev.target.closest('.cal-btn') || innerWidth > 400) return;
      var open = !r.classList.contains('open'); r.classList.toggle('open', open); r.setAttribute('aria-expanded', open); hint();
    });
  });
  /* In a Sites frame on a phone the box is small; offer the same page in a full tab. */
  var full = document.getElementById('fullpage');
  full.href = location.origin + location.pathname;
  if (window.self !== window.top) full.hidden = false;
  jumps.forEach(function(j){ j.addEventListener('click', function(){ jump(j.getAttribute('data-jump')); }); });
  showPast.addEventListener('change', apply);
  pick.addEventListener('change', function(){
    state.year = pick.value; classFor(state.year); placeFlag(); apply();
    w.scrollTop = 0;
  });

  function download(name, text){
    var blob = new Blob([text], {type: 'text/calendar;charset=utf-8'});
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = name;
    document.body.appendChild(a); a.click();
    setTimeout(function(){ URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  }
  function wrapCal(list){
    return 'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//SFFS Class Page//Important Dates//EN\r\nCALSCALE:GREGORIAN\r\n' + list.join('\r\n') + '\r\nEND:VCALENDAR\r\n';
  }
  document.getElementById('addall').addEventListener('click', function(){
    var label = YEARS.filter(function(y){ return y.sy === state.year; })[0].label.replace(/[’‘]/g, '');
    download('SFFS-' + label + '-important-dates.ics', wrapCal(ICS.filter(function(v, i){ return ICS_YEAR[i] === state.year; })));
  });

  var NOTE = {
    google: 'Downloads a calendar file with every date below. In Google Calendar, go to <strong>Settings &rarr; Import &amp; export &rarr; Import</strong> and choose the downloaded file to add them all at once.',
    outlook: 'Downloads a calendar file with every date below. In Outlook, open the file (or use <strong>Import</strong> in your calendar settings) to add them all at once.',
    apple: 'Downloads a calendar file with every date below. Open it and Apple Calendar will offer to add them all at once.'
  };
  function renderButtons(pref){
    rows.forEach(function(r){
      var i = +r.getAttribute('data-i'), m = META[i], cell = r.querySelector('.action-cell'), el;
      cell.textContent = '';
      if (pref === 'apple') {
        el = document.createElement('button'); el.type = 'button';
        el.addEventListener('click', function(){ download(m.f, wrapCal([ICS[i]])); });
      } else {
        el = document.createElement('a'); el.href = pref === 'outlook' ? m.o : m.g;
        el.target = '_blank'; el.rel = 'noopener noreferrer';
      }
      el.className = 'add cal-btn';
      el.textContent = '+';
      var lab = document.createElement('span'); lab.className = 'add-label'; lab.textContent = ' ' + LABEL[pref]; el.appendChild(lab);
      el.setAttribute('aria-label', 'Add ' + m.t + ' to ' + LABEL[pref] + (pref === 'apple' ? ' Calendar' : ''));
      cell.appendChild(el);
    });
  }
  function setPref(pref){
    if (!LABEL[pref]) pref = 'google';
    [].slice.call(document.querySelectorAll('.chip.pref')).forEach(function(b){
      var on = b.getAttribute('data-pref') === pref; b.classList.toggle('on', on); b.setAttribute('aria-pressed', on);
    });
    document.getElementById('addall-note').innerHTML = NOTE[pref];
    renderButtons(pref);
  }
  [].slice.call(document.querySelectorAll('.chip.pref')).forEach(function(b){
    b.addEventListener('click', function(){ var p = b.getAttribute('data-pref'); safeSet(KEY, p); setPref(p); });
  });
  setPref(safeGet(KEY) || 'google');

  var h = document.querySelector('.sffs-hint'), f = document.querySelector('.sffs-fade');
  function hint(){ var more = w.scrollHeight - w.clientHeight - w.scrollTop > 8; h.hidden = !more; f.hidden = !more; }
  w.addEventListener('scroll', hint, {passive: true});
  window.addEventListener('resize', hint);
  if (window.ResizeObserver) new ResizeObserver(hint).observe(w);

  classFor(state.year); placeFlag(); apply();

  /* Opens at the top, title first, at every width (Ahin, 2026-11-11; it used to scroll to the filter bar on
     load, which hid the header). Phones (<=560px) fold the subhead, PDF link, add-all and calendar choice
     behind an Options button so the next three dates still show in the standard box. */
  var hdrToggle = document.getElementById('hdr-toggle'), hdrMore = document.getElementById('hdr-more');
  function setHdr(open){ hdrMore.hidden = !open; hdrToggle.setAttribute('aria-expanded', open); hdrToggle.textContent = open ? 'Done' : 'Options'; hint(); }
  hdrToggle.addEventListener('click', function(){ setHdr(hdrMore.hidden); });
  if (window.innerWidth <= 560) {
    hdrToggle.hidden = false; setHdr(false);
    /* The full "Academic Year ’26–’27" doesn't fit beside the title and Options on a phone; the picker's
       aria-label still says "School year". */
    [].slice.call(pick.options).forEach(function(o, i){ o.textContent = YEARS[i].label; });
  }
})();
</script>
</body>
</html>
"""


def main():
    years = load_years()
    page, ics, version = build(years)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "index.html").write_text(page)
    for i, y in enumerate(years):
        # data.json and events.ics keep the first year (the Updates embed reads data.json); later years
        # get their own files.
        sfx = "" if i == 0 else f"-{y['school_year']}"
        (OUT / f"events{sfx}.ics").write_text(ics[y["school_year"]])
        (OUT / f"data{sfx}.json").write_text(json.dumps(y, ensure_ascii=False, indent=2))
    n = sum(len(y["events"]) for y in years)
    print(f"important-dates@{version}: {n} events in {len(years)} school years -> {OUT / 'index.html'} ({len(page)} bytes)")


if __name__ == "__main__":
    sys.exit(main())
