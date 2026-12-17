"""Diagnostics: find where a company's job listings really come from.

1. Ask the public job-board APIs (Greenhouse US/EU, Lever US/EU, Ashby, SmartRecruiters,
   Workable, Recruitee, Teamtailor) whether a board exists under some guessed names.
2. Open careers pages in a real browser, follow the "see jobs" link, and report hiring-system
   links, iframes, network requests and job-like links found in the rendered page and its source.
Prints one JSON line per check, prefixed with PROBE / SLUG."""
import asyncio, json, re
from urllib.parse import urlparse, urljoin
import requests

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

SLUGS = {
    "Glovo": ["glovo", "glovoapp", "Glovo", "GlovoApp"],
    "Mews": ["mews", "mewssystems", "mewscareers"],
    "Hubstaff": ["hubstaff"],
    "Integral Ad Science": ["integralads", "integraladscience", "IntegralAdScience"],
    "Skyscanner": ["skyscanner", "Skyscanner"],
    "Domestika": ["domestika", "Domestika"],
    "Adevinta": ["adevinta", "Adevinta", "adevintaspain", "AdevintaSpain"],
    "eDreams ODIGEO": ["edreamsodigeo", "eDreamsODIGEO", "edreams", "eDreams"],
    "Wallbox": ["wallbox", "Wallbox", "wallboxchargers"],
    "Genially": ["genially", "Genially", "genial-ly"],
    "Wellhub": ["gympass", "wellhub", "Gympass", "Wellhub"],
    "Clarity AI": ["clarityai", "clarity-ai", "ClarityAI"],
    "ManoMano": ["manomano", "ManoMano", "colibri"],
    "Designit": ["designit", "Designit"],
    "Red Points": ["RedPoints1", "redpoints"],
    "King": ["king", "King", "kingcom"],
    "Shopify": ["shopify", "Shopify"],
    "Productboard": ["productboard"],
    "Automattic": ["automattic", "Automattic"],
    "Typeform": ["typeform"],
    "Wizink": ["wizink", "WiZink", "WizinkBank"],
    "Housfy": ["housfy", "Housfy"],
    "Clicars": ["clicars", "Clicars"],
    "Rastreator": ["rastreator", "Rastreator"],
    "LLYC": ["llyc", "LLYC"],
    "Good Rebels": ["goodrebels", "good-rebels", "GoodRebels"],
    "Runroom": ["runroom"],
    "Netcentric": ["netcentric", "Netcentric"],
    "Porsche Digital": ["porschedigital", "porsche-digital", "PorscheDigital"],
    "Publicis Sapient": ["publicissapient", "PublicisSapient", "PublicisGroupe"],
    "McCann": ["mccann", "McCann", "mccannworldgroup"],
    "Havas": ["havas", "Havas", "havasgroup"],
    "HBX Group": ["hbxgroup", "hotelbeds", "HBXGroup", "Hotelbeds"],
    "Smadex": ["smadex", "Smadex"],
    "Mango": ["mango", "Mango", "MANGO"],
    "Multiplier": ["multiplier", "usemultiplier", "Multiplier"],
    "CoachHub": ["coachhub", "CoachHub"],
    "STX Next": ["stxnext", "STXNext"],
    "Stack Overflow": ["stackoverflow", "stackexchange"],
    "Allfunds": ["allfunds", "Allfunds"],
    "Bankinter": ["bankinter", "Bankinter"],
    "Fintonic": ["fintonic", "Fintonic"],
    "Badi": ["badi", "Badi"],
    "ID Finance": ["idfinance", "IDFinance"],
}

PAGES = {
    "Glovo": "https://careers.glovoapp.com/jobs-at-glovo/",
    "Mews": "https://www.mews.com/en/careers",
    "Hubstaff": "https://hubstaff.com/jobs",
    "Havas": "https://www.havas.com/who-we-are/our-careers/",
    "McCann": "https://careers.mccann.com/en_US/careersmccann",
    "Genially": "https://genially.com/we-are-hiring/",
    "eDreams ODIGEO": "https://www.edreamsodigeocareers.com/",
    "ManoMano": "https://www.manomano.com/careers",
    "Designit": "https://www.designit.com/jobs",
    "Clarity AI": "https://clarity.ai/careers/",
    "Wallbox": "https://wallbox.com/",
    "LLYC": "https://llyc.global/",
    "Publicis Sapient": "https://careers.publicissapient.com/",
    "Shopify": "https://www.shopify.com/careers/search",
    "Adevinta": "https://adevinta.com/es/careers/",
    "Domestika": "https://www.domestika.org/en/careers",
    "HBX Group": "https://www.hbxgroup.com/careers",
    "Productboard": "https://www.productboard.com/careers/",
    "Automattic": "https://automattic.com/work-with-us/",
    "Netcentric": "https://www.netcentric.biz/careers",
    "Porsche Digital": "https://www.porsche.digital/en/career",
    "Smadex": "https://smadex.com/careers",
    "Good Rebels": "https://www.goodrebels.com/",
    "Runroom": "https://www.runroom.com/",
    "Summa Branding": "https://summa.es/",
    "Toormix": "https://www.toormix.com/",
    "Vasava": "https://vasava.es/",
    "Saffron": "https://saffron-consultants.com/careers",
    "Erretres": "https://erretres.com/",
    "Mucho": "https://wearemucho.com/",
    "Folch": "https://www.folchstudio.com/",
    "Hey Studio": "https://heystudio.es/",
    "Clicars": "https://www.clicars.com/",
    "Housfy": "https://housfy.com/",
    "Wizink": "https://www.wizink.es/",
    "Rastreator": "https://www.rastreator.com/",
    "Wellhub": "https://wellhub.com/en-us/careers/",
    "Stack Overflow": "https://stackoverflow.co/company/careers",
    "CoachHub": "https://www.coachhub.com/careers",
    "Multiplier": "https://www.usemultiplier.com/careers",
}

ATS_RE = re.compile(
    r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/[A-Za-z0-9_-]+|greenhouse\.io/embed/job_board\?for=[A-Za-z0-9_-]+|"
    r"boards-api(?:\.eu)?\.greenhouse\.io/v1/boards/[A-Za-z0-9_-]+|jobs\.(?:eu\.)?lever\.co/[A-Za-z0-9_-]+|"
    r"api(?:\.eu)?\.lever\.co/v0/postings/[A-Za-z0-9_-]+|jobs\.ashbyhq\.com/[A-Za-z0-9_.%-]+|"
    r"api\.ashbyhq\.com/posting-api/job-board/[A-Za-z0-9_.%-]+|apply\.workable\.com/[A-Za-z0-9_-]+|"
    r"[A-Za-z0-9_-]+\.recruitee\.com|[A-Za-z0-9_-]+\.jobs\.personio\.(?:de|com)|"
    r"(?:jobs|careers)\.smartrecruiters\.com/[A-Za-z0-9_-]+|smartrecruiters\.com/job-api/public/search/widgets/[A-Za-z0-9_-]+|"
    r"[A-Za-z0-9_-]+\.bamboohr\.com|[A-Za-z0-9_-]+\.breezy\.hr|[A-Za-z0-9_-]+\.wd\d+\.myworkdayjobs\.com/[A-Za-z0-9_/-]+|"
    r"wd\d+\.myworkdaysite\.com/[A-Za-z0-9_/-]+|[A-Za-z0-9_-]+\.teamtailor\.com|app\.teamtailor\.com/companies/[A-Za-z0-9@_-]+|"
    r"join\.com/companies/[A-Za-z0-9_-]+|[A-Za-z0-9_-]+\.factorialhr\.com|[A-Za-z0-9_-]+\.factorial\.es|"
    r"[A-Za-z0-9_-]+\.homerun\.co|jobs\.jobvite\.com/[A-Za-z0-9_-]+|[A-Za-z0-9_-]+\.pinpointhq\.com|"
    r"[a-z0-9.-]*successfactors\.[a-z]+/[A-Za-z0-9_/?=&.-]*|[a-z0-9.-]*jobs2web\.com|[A-Za-z0-9_-]+\.eightfold\.ai|"
    r"content-[a-z]+\.phenompeople\.com/api/[A-Za-z0-9]+|[A-Za-z0-9_-]+\.avature\.net|[A-Za-z0-9_-]+\.icims\.com|"
    r"[A-Za-z0-9_-]+\.taleo\.net|[a-z0-9.-]+\.oraclecloud\.com/hcmUI/CandidateExperience/[A-Za-z0-9_/-]*|"
    r"[A-Za-z0-9_-]+\.csod\.com|jobs\.gem\.com/[A-Za-z0-9_-]+|ats\.rippling\.com/[A-Za-z0-9_-]+|"
    r"[A-Za-z0-9_-]+\.applytojob\.com|recruiterflow\.com/[A-Za-z0-9_-]+|welcometothejungle\.com/[a-z]{2}/companies/[A-Za-z0-9_-]+|"
    r"[A-Za-z0-9_-]+\.kenjo\.io|talentclue\.com/[A-Za-z0-9_/-]+|[A-Za-z0-9_-]+\.softgarden\.io|"
    r"[A-Za-z0-9_-]+\.jobylon\.com|comeet\.com/jobs/[A-Za-z0-9_/-]+|[A-Za-z0-9_-]+\.bizneohr\.com|"
    r"[A-Za-z0-9_-]+\.hibob\.com|[A-Za-z0-9_-]+\.zohorecruit\.[a-z]+|[A-Za-z0-9_-]+\.talent-soft\.com|"
    r"[A-Za-z0-9_-]+\.cegid\.cloud|jobs\.dayforcehcm\.com/[A-Za-z0-9_/-]+", re.I)
STATIC_RE = re.compile(r"\.(?:css|png|jpe?g|gif|svg|webp|woff2?|ttf|ico|mp4|webm)(?:\?|$)|"
                       r"google|gstatic|doubleclick|facebook|hotjar|segment|cookiebot|onetrust|cookielaw|"
                       r"usercentrics|clarity\.ms|linkedin|tiktok|twitter|analytics|gtm|sentry|intercom|hubspot|"
                       r"hscollected|hubapi|adsrvr|liadm|openai\.com/pixel|privacy-center|weglot", re.I)
JOBLINK_RE = re.compile(r"/jobs?/[^/?#]{3,}|/positions?/|/vacanc|/ofertas?/|job_posting|/o/[^/]+$|"
                        r"/opening|/role/|/careers/[^/?#]+/[^/?#]{3,}|jobid=|gh_jid=|/requisition", re.I)
SEE_JOBS_RE = re.compile(r"\b(?:see|view|browse|explore|all|open)\s+(?:all\s+)?(?:jobs|positions|roles|openings|vacancies)|"
                         r"\bjob\s+openings\b|\bopen\s+positions\b|\bcareers?\b|\bjobs\b|\bvacantes\b|\bofertas\b|"
                         r"trabaja\s+con\s+nosotros|\bempleo\b|join\s+us|work\s+with\s+us", re.I)


def slug_checks():
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept": "application/json"})
    def get(url):
        try:
            r = s.get(url, timeout=15)
            return r.status_code, (r.json() if "json" in r.headers.get("content-type", "") else r.text)
        except Exception as ex:
            return None, str(ex)[:80]
    for name, slugs in SLUGS.items():
        for slug in slugs:
            hits = []
            for host in ("boards-api.greenhouse.io", "boards-api.eu.greenhouse.io"):
                st, d = get(f"https://{host}/v1/boards/{slug}/jobs")
                if st == 200 and isinstance(d, dict) and d.get("jobs") is not None:
                    hits.append(f"greenhouse{'-eu' if '.eu.' in host else ''}:{slug} jobs={len(d['jobs'])}")
            for host in ("api.lever.co", "api.eu.lever.co"):
                st, d = get(f"https://{host}/v0/postings/{slug}?mode=json")
                if st == 200 and isinstance(d, list):
                    hits.append(f"lever{'-eu' if '.eu.' in host else ''}:{slug} jobs={len(d)}")
            st, d = get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
            if st == 200 and isinstance(d, dict) and d.get("jobs") is not None:
                hits.append(f"ashby:{slug} jobs={len(d['jobs'])}")
            st, d = get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=1")
            if st == 200 and isinstance(d, dict) and d.get("totalFound"):
                cn = ((d.get("content") or [{}])[0].get("company") or {}).get("name")
                hits.append(f"smartrecruiters:{slug} jobs={d['totalFound']} company={cn}")
            st, d = get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
            if st == 200 and isinstance(d, dict) and d.get("jobs") is not None:
                hits.append(f"workable:{slug} jobs={len(d['jobs'])} name={d.get('name')}")
            st, d = get(f"https://{slug.lower()}.recruitee.com/api/offers/")
            if st == 200 and isinstance(d, dict) and d.get("offers") is not None:
                hits.append(f"recruitee:{slug.lower()} jobs={len(d['offers'])}")
            st, d = get(f"https://{slug.lower()}.teamtailor.com/jobs")
            if st == 200 and isinstance(d, str) and "teamtailor" in d.lower():
                hits.append(f"teamtailor:{slug.lower()} job_links={len(set(re.findall(r'/jobs/[0-9]+', d)))}")
            if hits:
                print("SLUG " + json.dumps({"name": name, "hits": hits}), flush=True)
    print("SLUG done", flush=True)


async def probe(browser, name, url, sem):
    async with sem:
        ctx = await browser.new_context(user_agent=UA, locale="en-US")
        page = await ctx.new_page()
        reqs = []
        page.on("request", lambda r: reqs.append(r.url))
        res = {"name": name, "url": url, "visited": []}
        try:
            for hop in range(2):
                resp = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                try:
                    await page.wait_for_load_state("networkidle", timeout=12000)
                except Exception:
                    pass
                for label in ("Accept all", "Accept", "Aceptar", "Allow all", "Agree"):
                    try:
                        await page.get_by_role("button", name=label, exact=False).first.click(timeout=700)
                        break
                    except Exception:
                        pass
                for _ in range(3):
                    await page.mouse.wheel(0, 4000)
                    await page.wait_for_timeout(700)
                res["visited"].append([page.url, resp.status if resp else None])
                links = await page.eval_on_selector_all(
                    "a[href]", "els => els.map(e => [e.href, (e.innerText || '').trim().slice(0, 60)])")
                jl = sorted({h for h, _ in links if JOBLINK_RE.search(urlparse(h).path + "?" + urlparse(h).query)})
                if len(jl) >= 3 or hop == 1:
                    break
                nxt = [h for h, t in links if SEE_JOBS_RE.search(t) and h.startswith("http") and h != page.url
                       and not STATIC_RE.search(h)]
                if not nxt:
                    break
                url = nxt[0]
            html = await page.content()
            frames = [f.url for f in page.frames][1:]
            blob = "\n".join([html] + [h for h, _ in links] + frames + reqs)
            res["ats"] = sorted(set(m.group(0) for m in ATS_RE.finditer(blob)))[:12]
            res["job_links"] = len(jl)
            res["job_link_sample"] = jl[:5]
            res["frames"] = [u for u in frames if u and u != "about:blank" and not STATIC_RE.search(u)][:4]
            res["api_reqs"] = [u[:160] for u in dict.fromkeys(reqs) if not STATIC_RE.search(u) and
                               re.search(r"json|/api/|graphql|job|career|position|vacan", u, re.I)
                               and not u.endswith(".js")][:10]
            txt = await page.inner_text("body")
            m = re.search(r"(\d{1,4})\s+(?:open\s+)?(?:jobs|positions|roles|results|openings|vacantes|ofertas)", txt, re.I)
            res["count_text"] = m.group(0) if m else ""
        except Exception as ex:
            res["error"] = str(ex)[:160]
        finally:
            await ctx.close()
        print("PROBE " + json.dumps(res, ensure_ascii=False), flush=True)


async def main():
    from playwright.async_api import async_playwright
    sem = asyncio.Semaphore(8)
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        await asyncio.gather(*(probe(browser, n, u, sem) for n, u in PAGES.items()))
        await browser.close()


slug_checks()
asyncio.run(main())
