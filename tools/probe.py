"""Diagnostics: for every company the crawler reads without a job-board feed, open its careers
page in a real browser and report which hiring system the listings come from (from the page's
links, iframes and network requests) and how many job links the rendered page shows.
Prints one JSON line per company, prefixed with PROBE."""
import asyncio, csv, json, re, sys
from urllib.parse import urlparse

ATS_RE = re.compile(
    r"greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|recruitee\.com|jobs\.personio\.|"
    r"smartrecruiters\.com|bamboohr\.com|breezy\.hr|myworkdayjobs\.com|myworkdaysite\.com|"
    r"teamtailor\.com|join\.com/|factorialhr\.com|factorial\.es|homerun\.co|jobvite\.com|"
    r"pinpointhq\.com|successfactors|sapsf\.|jobs2web|eightfold\.ai|phenompeople|phenom\.com|"
    r"avature\.net|icims\.com|taleo\.net|oraclecloud\.com|csod\.com|cornerstoneondemand|"
    r"jobs\.gem\.com|rippling\.com|dover\.com|welcometothejungle|kenjo\.io|talentclue\.com|"
    r"softgarden|jobylon|comeet|hirehive|manatal|zohorecruit|bizneo|cegid|talentsoft|"
    r"beetween|flatchr|hibob|deel\.com/|recruiterflow|jazzhr|applytojob|paylocity|ultipro|"
    r"dayforce|adp\.com|hrmos|trakstar|clearcompany|jobscore|freshteam|bullhorn|"
    r"careers-page\.com|polymer\.co|wellfound|uptime|talent\.com|infojobs\.net|"
    r"api/[a-z/]*jobs|/jobs\.json|graphql", re.I)
STATIC_RE = re.compile(r"\.(?:js|css|png|jpe?g|gif|svg|webp|woff2?|ttf|ico|mp4|webm)(?:\?|$)|"
                       r"google|gstatic|doubleclick|facebook|hotjar|segment|cookiebot|onetrust|"
                       r"clarity\.ms|linkedin|tiktok|twitter|analytics|gtm|sentry|intercom|hubspot", re.I)
JOBLINK_RE = re.compile(r"/jobs?/[^/?#]{3,}|/positions?/|/vacanc|/ofertas?/|job_posting|/o/[^/]+$|"
                        r"/opening|/role/|/careers/[^/?#]+/[^/?#]{3,}|jobid=|gh_jid=|/requisition", re.I)


def targets():
    out = []
    for lst, cf, sf in (("spain", "companies_spain.csv", "state/status_spain.csv"),
                        ("eu", "companies_eu_remote.csv", "state/status_eu_remote.csv")):
        comp = {r["name"]: r for r in csv.DictReader(open(cf, encoding="utf-8-sig"))}
        for r in csv.DictReader(open(sf, encoding="utf-8-sig")):
            if (r.get("ats") or "").strip():
                continue
            c = comp.get(r["company"], {})
            pages = [u for u in (r.get("careers_pages") or "").split(" | ") if u.startswith("http")]
            url = (pages[0] if pages else "") or c.get("job_board") or r.get("website") or c.get("website")
            if url and url.startswith("http"):
                out.append({"list": lst, "name": r["company"], "url": url,
                            "listings_seen": r.get("listings_seen"), "note": (r.get("note") or "")[:60]})
    return out


async def probe(browser, t, sem):
    async with sem:
        ctx = await browser.new_context(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
                                        locale="en-US")
        page = await ctx.new_page()
        reqs = []
        page.on("request", lambda r: reqs.append(r.url))
        res = dict(t)
        try:
            resp = await page.goto(t["url"], wait_until="domcontentloaded", timeout=30000)
            res["status"] = resp.status if resp else None
            try:
                await page.wait_for_load_state("networkidle", timeout=12000)
            except Exception:
                pass
            # Click a cookie banner / "see all jobs" button if present, then scroll.
            for label in ("Accept", "Accept all", "Aceptar", "Allow all", "Agree"):
                try:
                    await page.get_by_role("button", name=label, exact=False).first.click(timeout=800)
                    break
                except Exception:
                    pass
            for _ in range(3):
                await page.mouse.wheel(0, 4000)
                await page.wait_for_timeout(700)
            res["final"] = page.url
            hrefs = await page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
            frames = [f.url for f in page.frames if f.url and f.url != "about:blank"]
            res["frames"] = [u for u in frames[1:] if not STATIC_RE.search(u)][:4]
            hosts = {}
            for u in hrefs + frames + reqs:
                if ATS_RE.search(u) and not STATIC_RE.search(urlparse(u).path or ""):
                    p = urlparse(u)
                    key = p.netloc + "/".join(p.path.split("/")[:3])
                    hosts[key] = hosts.get(key, 0) + 1
            res["ats_hits"] = sorted(hosts, key=lambda k: -hosts[k])[:6]
            jl = sorted({h for h in hrefs if JOBLINK_RE.search(urlparse(h).path + "?" + urlparse(h).query)})
            res["job_links"] = len(jl)
            res["job_link_sample"] = jl[:4]
            api = [u for u in reqs if not STATIC_RE.search(u) and urlparse(u).netloc
                   and (("json" in u) or ("api" in u) or ("job" in u.lower()) or ("graphql" in u))]
            res["api_reqs"] = list(dict.fromkeys(api))[:6]
            txt = await page.inner_text("body")
            m = re.search(r"(\d{1,4})\s+(?:open\s+)?(?:jobs|positions|roles|results|openings|vacantes|ofertas)", txt, re.I)
            res["count_text"] = m.group(0) if m else ""
        except Exception as ex:
            res["error"] = str(ex)[:120]
        finally:
            await ctx.close()
        print("PROBE " + json.dumps(res, ensure_ascii=False), flush=True)


async def main():
    from playwright.async_api import async_playwright
    ts = targets()
    if len(sys.argv) > 1:
        ts = [t for t in ts if any(a.lower() in t["name"].lower() for a in sys.argv[1:])]
    print(f"Probing {len(ts)} companies", flush=True)
    sem = asyncio.Semaphore(8)
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        await asyncio.gather(*(probe(browser, t, sem) for t in ts))
        await browser.close()


asyncio.run(main())
