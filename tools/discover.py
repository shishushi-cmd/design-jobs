"""Diagnostics: load careers portals in headless Chromium and print the JSON/XHR
requests they make, so a reader can call the same data feed directly."""
import json, sys, time
from playwright.sync_api import sync_playwright

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

def main(urls):
    with sync_playwright() as p:
        b = p.chromium.launch()
        for url in urls:
            ctx = b.new_context(user_agent=UA, locale="en-GB")
            page = ctx.new_page()
            seen = []
            def on_resp(r):
                try:
                    ct = r.headers.get("content-type", "")
                    if r.request.resource_type in ("xhr", "fetch") or "json" in ct:
                        body = ""
                        try:
                            body = r.text()[:1500].replace("\n", " ")
                        except Exception:
                            pass
                        noise = ("google", "doubleclick", "facebook", "onetrust", "cookielaw", "hotjar",
                                 "segment", "bing", "linkedin", "tiktok", "clarity", "newrelic",
                                 "sentry", "demdex", "analytics", "cdn-cgi", "challenges.cloudflare",
                                 "myworkdaycdn", "intercom", "hubspot", "gdpr")
                        if not any(n in r.url for n in noise):
                            seen.append((r.status, r.request.method, r.url, ct[:30],
                                         (r.request.post_data or "")[:600], body))
                except Exception:
                    pass
            page.on("response", on_resp)
            print(f"\n######## {url}")
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception as ex:
                print("  load:", type(ex).__name__)
            time.sleep(3)
            try:
                print("  final:", page.url, "| title:", page.title()[:80])
                txt = page.inner_text("body")[:600].replace("\n", " | ")
                print("  text:", txt)
                links = page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
                jl = [l for l in links if any(k in l.lower() for k in ("job", "oferta", "position", "vacan", "career"))]
                jl = list(dict.fromkeys(jl))
                print("  job-ish links:", len(jl), jl[:40])
            except Exception as ex:
                print("  page:", type(ex).__name__)
            for s in seen[:40]:
                print("  XHR", s[0], s[1], s[2], s[3])
                if s[4]:
                    print("      POST", s[4])
                print("      ", s[5][:1500])
            ctx.close()
        b.close()

if __name__ == "__main__":
    main(sys.argv[1:])
