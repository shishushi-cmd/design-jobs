"""Diagnostics: try job-board API requests from the runner and print what comes back."""
import base64, json, re, requests
UA_BOT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 design-jobs-crawler/1.0"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

def show(label, r):
    try:
        print(f"== {label}: {r.status_code} {r.headers.get('content-type','')[:40]} | {r.text[:400]!r}")
    except Exception as ex:
        print(f"== {label}: {ex}")

for ua_name, ua in (("bot-ua", UA_BOT), ("browser-ua", UA)):
    s = requests.Session(); s.headers.update({"User-Agent": ua, "Accept-Language": "en,es;q=0.8"})
    print(f"\n######## {ua_name}")
    show("greenhouse himshers", s.get("https://boards-api.greenhouse.io/v1/boards/himshers/jobs", timeout=20))
    for tenant, wd, site in (("amadeus", "wd502", "jobs"), ("iberdrola", "wd3", "Iberdrola")):
        host = f"https://{tenant}.{wd}.myworkdayjobs.com"
        api = f"{host}/wday/cxs/{tenant}/{site}/jobs"
        body = {"appliedFacets": {}, "limit": 2, "offset": 0, "searchText": "designer"}
        show(f"workday {tenant} plain", s.post(api, json=body, headers={"Accept": "application/json"}, timeout=20))
        g = s.get(f"{host}/{site}", timeout=20)
        print("   page", g.status_code, "cookies", list(s.cookies.keys()))
        h = {"Accept": "application/json", "Origin": host, "Referer": f"{host}/{site}"}
        tok = s.cookies.get("CALYPSO_CSRF_TOKEN")
        if tok:
            h["X-Calypso-Csrf-Token"] = tok
        show(f"workday {tenant} w/ cookies+origin", s.post(api, json=body, headers=h, timeout=20))
    q = {"op": 1, "position": [], "cdef": "362", "subs": "1", "lang": "es", "industry": [], "department": [],
         "contract": False, "countries": None, "provinces": [], "includeOnlyClosedJobs": False,
         "closedJobsOfTheLastMonths": "12", "showArchivedJobs": False}
    b64 = base64.b64encode(json.dumps(q, separators=(",", ":")).encode()).decode()
    url = f"https://api.talentclue.com/jswidget-ajax/jswidget/jobs/ab1c62a7331dda3ee254559964560b88/{b64}"
    show("talentclue post", s.post(url, headers={"Accept": "application/json"}, timeout=20))
    show("talentclue post+origin", s.post(url, headers={"Accept": "application/json",
         "Origin": "https://trabajaconnosotros.decathlon.es", "Referer": "https://trabajaconnosotros.decathlon.es/"}, timeout=20))
    r = s.get("https://jobs.bendingspoons.com/", timeout=20)
    m = re.search(r'"buildId":"([^"]+)"', r.text)
    print("   bendingspoons page", r.status_code, "buildId", m and m.group(1), "| positions in html:", len(set(re.findall(r"positions/([0-9a-f]{24})", r.text))))
    if m:
        show("bendingspoons index.json", s.get(f"https://jobs.bendingspoons.com/_next/data/{m.group(1)}/index.json", timeout=20))
    i = r.text.find("__NEXT_DATA__")
    print("   next_data snippet:", r.text[i:i+1500] if i >= 0 else None)
