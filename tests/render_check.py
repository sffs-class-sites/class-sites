#!/usr/bin/env python3
"""Render-check embeds inside an iframe that copies Google Sites' sandbox.

The sandbox attribute below was read from a published Google Site on 2026-09-16.
It allows scripts/popups/downloads but NOT top-level navigation, which is exactly
what decides whether filters stay in place and links open new tabs.

Usage: python3 tests/render_check.py   (expects ./_site built)
"""
import contextlib
import datetime
import functools
import json
import http.server
import pathlib
import sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
import threading

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
SITE = ROOT / "_site"
SANDBOX = ("allow-scripts allow-popups allow-forms allow-same-origin allow-popups-to-escape-sandbox "
           "allow-downloads allow-storage-access-by-user-activation")

# (label, frame width, frame height). Desktop = the live homepage box (1154 x 1154 published).
# Phone = Sites' narrowest phone column (315px) at the recommended box shape; phone-tall = a taller box.
FRAMES = [("desktop", 1154, 1154), ("tablet", 700, 672), ("phone", 315, 210), ("phone-tall", 315, 560)]
TODAY = "2026-09-16"

# Phone: the embed opens at the top with its title line, and the next three dates must be fully visible
# below the sticky filter bar and above the scroll pill, on every day of the year (the upcoming set
# changes as dates pass), at the standard `card` box as an iPhone 13 shows it (352 x 235, h / w 0.667;
# an editor box of about 935 x 625, 1154 x 770 on a desktop). On the narrowest phones (315 x 210) the
# title line costs one date on the busiest days, so that frame must show at least two. Below 400px the
# embed switches to one line per date (the compact layout).
THREE_UP_FRAME = (352, 235)   # the standard box on an iPhone 13; newer phones are wider
NARROW_FRAME = (315, 210)     # the narrowest phones: the title line costs one date on the busiest days, so at least two
PHONE_MAX = 400  # the compact layout's breakpoint, in the embed's CSS
UPCOMING_JS = """() => {
  const w = document.getElementById('wrap'), bar = document.getElementById('toolbar');
  const wr = w.getBoundingClientRect(), top = Math.max(wr.top, bar.getBoundingClientRect().bottom);
  const hint = document.querySelector('.sffs-hint'), lim = hint.hidden ? wr.bottom : hint.getBoundingClientRect().top;
  return [...document.querySelectorAll('tr.ev')].filter(r => !r.hidden).filter(r => {
    const b = r.getBoundingClientRect(); return b.top >= top - 1 && b.bottom <= lim + 1; }).length;
}"""


def upcoming_days():
    """For each school year: its first date, plus the day after each date ends: every distinct 'next three'.
    The page shows one year at a time, so the three must come from the same year's file."""
    out = set()
    d_ = SITE / "shared/important-dates"
    for f in [d_ / "data.json"] + sorted(d_.glob("data-????-??.json")):
        events = json.loads(f.read_text())["events"]
        ends = [e.get("end") or e["date"] for e in events]
        days = {events[0]["date"]} | {(datetime.date.fromisoformat(x) + datetime.timedelta(days=1)).isoformat() for x in ends}
        out |= {d for d in days if sum(x >= d for x in ends) >= 3}
    return sorted(out)


def serve(directory, port):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def main():
    http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
    harness_dir = ROOT / "_harness"
    harness_dir.mkdir(exist_ok=True)
    s1 = serve(SITE, 8701)       # "GitHub Pages"
    s2 = serve(harness_dir, 8702)  # "Google Sites" (different origin)
    failures = []

    def check(cond, msg):
        (print("  ok  ", msg) if cond else (failures.append(msg), print("  FAIL", msg)))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        for label, fw, fh in FRAMES:
            print(f"[{label} {fw}x{fh}]")
            src = f"http://127.0.0.1:8701/shared/important-dates/?today={TODAY}"
            (harness_dir / "index.html").write_text(
                f'<!doctype html><body style="margin:0"><iframe id="f" sandbox="{SANDBOX}" '
                f'src="{src}" style="border:0;width:{fw}px;height:{fh}px"></iframe></body>')
            ctx = browser.new_context(viewport={"width": max(fw, 390), "height": fh + 40}, accept_downloads=True)
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            # CI/sandbox may have no internet: answer Google Calendar locally so the popup URL is observable
            ctx.route("https://calendar.google.com/**", lambda route: route.fulfill(status=200, content_type="text/html", body="<p>gcal stub</p>"))
            page.goto("http://127.0.0.1:8702/index.html")
            frame = page.frame_locator("#f")
            fr = next(f for f in page.frames if "important-dates" in f.url)
            fr.wait_for_load_state("load")
            page.wait_for_timeout(800)
            url0 = fr.url

            m = fr.evaluate("""() => {
              const w = document.getElementById('wrap');
              return {vw: innerWidth, docSW: document.documentElement.scrollWidth, docSH: document.documentElement.scrollHeight,
                      docCH: document.documentElement.clientHeight, wrapSW: w.scrollWidth, wrapCW: w.clientWidth,
                      wrapSH: w.scrollHeight, wrapCH: w.clientHeight, scrollTop: w.scrollTop,
                      marker: document.querySelector('meta[name=sffs-embed]')?.content,
                      hashLinks: document.querySelectorAll('a[href^="#"]').length,
                      badLinks: [...document.querySelectorAll('a[href]')].filter(a => a.target !== '_blank' || !/noopener/.test(a.rel)).length,
                      visibleRows: [...document.querySelectorAll('tr.ev')].filter(r => !r.hidden).length,
                      totalRows: document.querySelectorAll('tr.ev[data-year="' + document.getElementById('year').value + '"]').length,
                      pastVisible: [...document.querySelectorAll('tr.ev')].filter(r => !r.hidden && (r.dataset.dateEnd||r.dataset.date) < '2026-09-16').length,
                      overflowCells: [...document.querySelectorAll('td, .chip, .btn, .add')].filter(e => e.getBoundingClientRect().right > innerWidth + 1 && !e.closest('.row')).length,
                      titleTop: Math.round(document.querySelector('h1').getBoundingClientRect().top - w.getBoundingClientRect().top),
                      hdrToggle: document.getElementById('hdr-toggle').hidden ? null : document.getElementById('hdr-toggle').textContent,
                      hdrMoreHidden: document.getElementById('hdr-more').hidden,
                      titleOneLine: Math.abs(document.getElementById('hdr-toggle').getBoundingClientRect().top - document.querySelector('h1').getBoundingClientRect().top) < 8 }
            }""")
            check(not errors, f"no JS errors {errors[:1]}")
            check(m["marker"] and m["marker"].startswith("important-dates@"), f"version marker present ({m['marker']})")
            check(m["hashLinks"] == 0, "no href=\"#...\" links")
            check(m["badLinks"] == 0, "every link opens a new tab with rel=noopener")
            check(m["docSW"] <= m["vw"], f"no horizontal scroll on the page ({m['docSW']} <= {m['vw']})")
            check(m["wrapSW"] <= m["wrapCW"], f"no horizontal scroll inside the embed ({m['wrapSW']} <= {m['wrapCW']})")
            check(m["overflowCells"] == 0, "no cell or button pokes past the right edge")
            check(m["docSH"] <= m["docCH"], "page itself never scrolls (one scroll region)")
            check(m["pastVisible"] == 0 and m["visibleRows"] < m["totalRows"], f"past dates hidden ({m['visibleRows']}/{m['totalRows']} shown)")
            check(m["scrollTop"] == 0 and 0 <= m["titleTop"] < 40, f"opens at the top with the title first (scrollTop {m['scrollTop']}, title at {m['titleTop']}px)")
            if fw <= 560:
                check(m["hdrToggle"] == "Options" and m["hdrMoreHidden"] and m["titleOneLine"], f"phone: title and an Options button on one line, the rest of the header folded ({m['hdrToggle']!r})")
            else:
                check(m["hdrToggle"] is None and not m["hdrMoreHidden"], "wide frame: full header, no Options button")

            # Category filter stays in place
            popups = []
            ctx.on("page", lambda pg: popups.append(pg))
            frame.locator('.chip.cat[data-cat="noschool"]').click()
            page.wait_for_timeout(200)
            vis = fr.evaluate("() => [...document.querySelectorAll('tr.ev')].filter(r => !r.hidden).map(r => r.dataset.cat)")
            check(vis and all(c == "noschool" for c in vis), f"'No school' filter shows only no-school rows ({len(vis)})")
            check(fr.url == url0 and not popups, "filter click: no navigation, no new tab")

            frame.locator('.chip.cat[data-cat="all"]').click()
            frame.locator("#showpast").check()
            page.wait_for_timeout(150)
            allv = fr.evaluate("() => [...document.querySelectorAll('tr.ev')].filter(r => !r.hidden).length")
            check(allv == m["totalRows"], f"'Show past dates' shows everything ({allv})")

            before = fr.evaluate("() => document.getElementById('wrap').scrollTop")
            frame.locator('.chip.jump[data-jump="m-2027-03"]').click()
            page.wait_for_timeout(900)
            after = fr.evaluate("() => document.getElementById('wrap').scrollTop")
            check(after != before, f"month jump scrolls the embed ({before} -> {after})")
            vis_mar = fr.evaluate("""() => { const t = document.getElementById('m-2027-03').getBoundingClientRect();
                                             const b = document.getElementById('toolbar').getBoundingClientRect();
                                             return t.top >= b.bottom - 1 && t.top < innerHeight; }""")
            check(vis_mar, "March heading lands just below the sticky filter bar")
            check(fr.url == url0 and not popups, "month jump: no navigation, no new tab")

            nxt = fr.evaluate("() => [...document.querySelectorAll('.next-flag')].map(f => f.closest('tr').dataset.date)")
            check(nxt == ["2026-09-17"], f"NEXT UP flag on the next upcoming date ({nxt})")

            # Phone usability: the compact layout must stay usable, not just fit. Wider frames keep the
            # full layout: details inline, no tap-to-open, no full-page link.
            frame.locator("#showpast").uncheck()
            page.wait_for_timeout(150)
            u = fr.evaluate("""() => {
              const box = e => e.getBoundingClientRect();
              const vis = e => box(e).height > 0 && box(e).width > 0;  // collapsed month headings don't count
              const targets = [...document.querySelectorAll('.chip, .add, .toggle')].filter(vis);
              const small = targets.filter(e => box(e).height < 24 || box(e).width < 24).map(e => e.textContent.trim().slice(0, 12) + ' ' + Math.round(box(e).width) + 'x' + Math.round(box(e).height));
              const texty = [...document.querySelectorAll('td, .chip, .add, .next-flag, .sffs-hint, .badge, .event-details, .toggle')].filter(vis);
              const tiny = texty.filter(e => parseFloat(getComputedStyle(e).fontSize) < 11).map(e => e.className + ' ' + getComputedStyle(e).fontSize);
              const full = document.getElementById('fullpage');
              const row = [...document.querySelectorAll('tr.ev')].find(r => !r.hidden && r.querySelector('.event-details'));
              return {small, tiny, fullShown: vis(full), fullHref: full.href, fullBlank: full.target === '_blank',
                      detailsShown: !!row && vis(row.querySelector('.event-details')), rowDate: row && row.dataset.date};
            }""")
            check(not u["small"], f"every tap target is at least 24px ({u['small'][:3]})")
            check(not u["tiny"], f"no text under 11px ({u['tiny'][:3]})")
            embed_url = src.split("?")[0]
            if fw <= PHONE_MAX:
                check(u["fullShown"] and u["fullHref"] == embed_url and u["fullBlank"], f"'Full page' link shows in a phone frame and opens the embed in a new tab ({u['fullHref']})")
                check(not u["detailsShown"], "compact layout: details hidden until tapped")
                row = frame.locator(f'tr.ev[data-date="{u["rowDate"]}"]')
                row.locator(".what-cell").click()
                page.wait_for_timeout(150)
                opened = fr.evaluate(f"() => {{ const r = document.querySelector('tr.ev[data-date=\"{u['rowDate']}\"]'); return r.classList.contains('open') && r.getAttribute('aria-expanded') === 'true' && r.querySelector('.event-details').getClientRects().length > 0 && r.querySelector('.badge').getClientRects().length > 0; }}")
                check(opened, f"tapping a date shows its badge and details ({u['rowDate']})")
                row.locator(".what-cell").click()
                page.wait_for_timeout(150)
                closed = fr.evaluate(f"() => {{ const r = document.querySelector('tr.ev[data-date=\"{u['rowDate']}\"]'); return !r.classList.contains('open') && r.querySelector('.event-details').getClientRects().length === 0; }}")
                check(closed, "tapping again hides them")
                check(fr.url == url0 and not popups, "tapping a date: no navigation, no new tab")
                with ctx.expect_page(timeout=5000) as newp:
                    frame.locator("#fullpage").click()
                pg = newp.value
                pg.wait_for_load_state()
                check(pg.url == embed_url, f"'Full page' opens the embed itself in a new tab ({pg.url})")
                pg.close()
                popups.clear()
            else:
                check(not u["fullShown"], "no 'Full page' link in a wide frame")
                check(u["detailsShown"], "wide frame: details shown inline")
                frame.locator(f'tr.ev[data-date="{u["rowDate"]}"] .what-cell').click()
                page.wait_for_timeout(100)
                check(not fr.evaluate("() => !!document.querySelector('tr.ev.open')"), "wide frame: clicking a date does nothing")
            frame.locator("#showpast").check()  # back to the state the next checks expect
            page.wait_for_timeout(150)

            # Calendar preference: Google (default) -> link in new tab. On a phone the chooser is behind Options.
            if fw <= 560:
                frame.locator("#hdr-toggle").click()
                page.wait_for_timeout(150)
                check(fr.evaluate("() => !document.getElementById('hdr-more').hidden && document.getElementById('hdr-toggle').textContent === 'Done'"), "phone: Options opens the subhead, PDF link, add-all and calendar chooser")
            n_btn = fr.evaluate("() => [...document.querySelectorAll('tr.ev')].filter(r => r.querySelectorAll('.cal-btn').length === 1).length")
            check(n_btn == fr.evaluate("() => document.querySelectorAll('tr.ev').length"), f"exactly one add button per date ({n_btn})")
            with ctx.expect_page(timeout=5000) as newp:
                frame.locator("a.cal-btn").first.click()
            pg = newp.value
            pg.wait_for_load_state()
            check(pg.url.startswith("https://calendar.google.com/calendar/render?action=TEMPLATE"), f"+ Google opens Google Calendar in a new tab ({pg.url[:55]})")
            pg.close()
            check(fr.url == url0, "+ Google: embed did not navigate")

            # Outlook
            frame.locator('.chip.pref[data-pref="outlook"]').click()
            href = fr.evaluate("() => document.querySelector('.cal-btn').href")
            check(href.startswith("https://outlook.live.com/calendar/0/deeplink/compose"), "Outlook pill switches every button to Outlook links")
            check(fr.url == url0 and len(popups) <= 1, "choosing a calendar: no navigation")

            # Apple -> .ics download
            frame.locator('.chip.pref[data-pref="apple"]').click()
            with page.expect_download(timeout=5000) as dl:
                frame.locator("button.cal-btn").first.click()
            txt = pathlib.Path(dl.value.path()).read_text()
            check(txt.startswith("BEGIN:VCALENDAR") and txt.count("BEGIN:VEVENT") == 1 and "UID:2026-08-26-first-day-of-school@sffs-calendar" in txt,
                  f"+ Apple downloads a one-event .ics with the live embed's UID ({dl.value.suggested_filename})")
            with page.expect_download(timeout=5000) as dl:
                frame.locator("#addall").click()
            txt = pathlib.Path(dl.value.path()).read_text()
            check(txt.count("BEGIN:VEVENT") == m["totalRows"], f"Add all downloads every date ({txt.count('BEGIN:VEVENT')})")

            # Remembered after reload
            fr.evaluate("() => location.reload()")
            page.wait_for_timeout(1500)
            fr = next(f for f in page.frames if "important-dates" in f.url)
            remembered = fr.evaluate("() => document.querySelector('.chip.pref.on')?.dataset.pref")
            check(remembered == "apple", f"calendar choice remembered after reload ({remembered})")

            page.screenshot(path=str(ROOT / "_harness" / f"shot-{label}.png"))
            ctx.close()

        # Class and grade model: the browser module must agree with build/classinfo.py on every row of
        # the shared table, and the header must show the class line only when ?class= is present.
        print("[class and grade model]")
        table = json.loads((ROOT / "tests" / "classinfo_table.json").read_text())
        ctx = browser.new_context(viewport={"width": 700, "height": 700})
        page = ctx.new_page()
        page.goto("http://127.0.0.1:8701/shared/important-dates/?class=2034&today=2026-09-16")
        page.wait_for_timeout(300)
        wrong = []
        for q, today, want in table:
            got = page.evaluate("([q, t]) => SFFS.classInfo(q, t ? new Date(t.slice(0,4), t.slice(5,7) - 1, t.slice(8,10)) : null).heading", [q, today])
            if got != want:
                wrong.append(f"{q} on {today}: {got!r} != {want!r}")
        check(not wrong, f"class.js agrees with classinfo.py on {len(table)} cases ({wrong[:2]})")
        line = page.evaluate("() => { const l = document.getElementById('class-line'); return [l.hidden, l.textContent]; }")
        check(line == [False, "1st grade · Class of 2034"], f"?class=2034 shows the grade in the header ({line})")
        page.goto("http://127.0.0.1:8701/shared/important-dates/?today=2026-09-16")
        page.wait_for_timeout(300)
        check(page.evaluate("() => document.getElementById('class-line').hidden"), "no ?class=: no class line (schoolwide calendar)")
        page.goto("http://127.0.0.1:8701/shared/important-dates/?class=2034&grade=3&today=2026-09-16")
        page.wait_for_timeout(300)
        check(page.evaluate("() => document.getElementById('class-line').textContent") == "3rd grade · Class of 2034 (preview)", "?grade=3 previews another grade")
        ctx.close()

        # School-year picker (Ahin, 2026-12-16): opens on the year today falls in, rolling over the day after
        # the last day of school; another year turns the picker amber and shows only that year's dates.
        print("[school-year picker]")
        years = [json.loads(f.read_text()) for f in [SITE / "shared/important-dates/data.json"]
                 + sorted((SITE / "shared/important-dates").glob("data-????-??.json"))]
        if len(years) < 2:
            print("  (one school year published: picker checks skipped)")
        else:
            y0, y1 = years[0], years[1]
            ctx = browser.new_context(viewport={"width": 700, "height": 700}, accept_downloads=True)
            page = ctx.new_page()
            state_js = """() => { const p = document.getElementById('year'), vis = [...document.querySelectorAll('tr.ev')].filter(r => !r.hidden);
              return {year: p.value, other: p.classList.contains('other'), years: [...new Set(vis.map(r => r.dataset.year))],
                      first: vis.length ? vis[0].dataset.date : null, n: vis.length, flag: !!document.querySelector('.next-flag'),
                      cls: document.getElementById('class-line').textContent,
                      src: [...document.querySelectorAll('a.source-link')].filter(a => !a.hidden).map(a => a.href)} }"""
            last0 = next(r for r in json.loads((ROOT / "shared/school-years.json").read_text())["years"]
                         if r["end_year"] == int(y0["school_year"][:4]) + 1)["last_day"]
            after = (datetime.date.fromisoformat(last0) + datetime.timedelta(days=1)).isoformat()
            page.goto(f"http://127.0.0.1:8701/shared/important-dates/?class=2034&today=2026-12-17")
            page.wait_for_timeout(300)
            s = page.evaluate(state_js)
            check(s["year"] == y0["school_year"] and not s["other"] and s["years"] == [y0["school_year"]] and s["flag"],
                  f"opens on the year under way, only its dates, NEXT UP shown ({s['year']}, {s['years']})")
            check(len(s["src"]) == 1 and y0["source"]["url"] in s["src"][0], "one PDF link, this year's")
            page.select_option("#year", y1["school_year"])
            page.wait_for_timeout(200)
            s = page.evaluate(state_js)
            check(s["year"] == y1["school_year"] and s["other"] and s["years"] == [y1["school_year"]] and s["n"] == len(y1["events"]),
                  f"picking {y1['school_year']} shows all {len(y1['events'])} of its dates and only those ({s['n']}, {s['years']})")
            check(s["first"] == y1["events"][0]["date"] and not s["flag"], f"next year starts at its first date, no NEXT UP flag ({s['first']})")
            check(s["cls"] == "2nd grade · Class of 2034", f"class line names the grade in the chosen year ({s['cls']!r})")
            check(len(s["src"]) == 1 and y1["source"]["url"] in s["src"][0], "PDF link follows the chosen year")
            with page.expect_download(timeout=5000) as dl:
                page.locator("#addall").click()
            txt = pathlib.Path(dl.value.path()).read_text()
            check(txt.count("BEGIN:VEVENT") == len(y1["events"]) and y1["school_year"][2:] in dl.value.suggested_filename.replace("–", "-"),
                  f"Add all downloads only the chosen year ({txt.count('BEGIN:VEVENT')}, {dl.value.suggested_filename})")
            page.goto(f"http://127.0.0.1:8701/shared/important-dates/?today={last0}")
            page.wait_for_timeout(300)
            s = page.evaluate(state_js)
            check(s["year"] == y0["school_year"], f"last day of school ({last0}): still {y0['school_year']} ({s['year']})")
            page.goto(f"http://127.0.0.1:8701/shared/important-dates/?today={after}")
            page.wait_for_timeout(300)
            s = page.evaluate(state_js)
            check(s["year"] == y1["school_year"] and not s["other"] and s["flag"], f"day after ({after}): opens on {y1['school_year']} with NEXT UP ({s['year']})")
            page.goto(f"http://127.0.0.1:8701/shared/important-dates/?year={y1['school_year']}&today=2026-12-16")
            page.wait_for_timeout(300)
            check(page.evaluate(state_js)["year"] == y1["school_year"], "?year= opens another year")
            page.goto("http://127.0.0.1:8701/shared/important-dates/?today=2040-01-01")
            page.wait_for_timeout(300)
            s = page.evaluate(state_js)
            check(s["year"] == years[-1]["school_year"] and s["n"] == len(years[-1]["events"]), f"past the newest year: shows the newest, every date ({s['year']}, {s['n']})")
            ctx.close()

        for (fw, fh), need in ((THREE_UP_FRAME, 3), (NARROW_FRAME, 2)):
            print(f"[phone {fw}x{fh}: {need} upcoming dates without scrolling, every day of the year]")
            short = []
            ctx = browser.new_context(viewport={"width": 390, "height": fh + 40})
            for day in upcoming_days():
                (harness_dir / "index.html").write_text(
                    f'<!doctype html><body style="margin:0"><iframe id="f" sandbox="{SANDBOX}" '
                    f'src="http://127.0.0.1:8701/shared/important-dates/?today={day}" style="border:0;width:{fw}px;height:{fh}px"></iframe></body>')
                page = ctx.new_page()
                page.goto("http://127.0.0.1:8702/index.html")
                page.wait_for_timeout(600)
                fr = next(f for f in page.frames if "important-dates" in f.url)
                n = fr.evaluate(UPCOMING_JS)
                if n < need:
                    short.append(f"{day}: {n}")
                page.close()
            ctx.close()
            check(not short, f"{need} upcoming dates fully visible on load at {fw}x{fh} ({len(upcoming_days())} days checked; short: {short[:5]})")
        print("[translation notice]")
        from lang_check import check_lang
        check_lang(browser, "http://127.0.0.1:8701/shared/important-dates/?class=2034&today=2026-10-31", check)
        browser.close()
    s1.shutdown(); s2.shutdown()
    print("\nRESULT:", "PASS" if not failures else f"FAIL ({len(failures)})")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
