#!/usr/bin/env python3
"""Builds site/index.html: the home page that links the two daily reports.

Run after the crawls (the GitHub workflow does this for you):
  python build_site.py
"""
import html
import json
import os
import shutil
from pathlib import Path

SITE = Path("site")
LISTS = [  # (folder in site/, list file shown on the "edit list" link)
    ("spain", "companies_spain.csv"),
    ("eu-remote", "companies_eu_remote.csv"),
]


def main():
    SITE.mkdir(exist_ok=True)
    if Path("icon.png").exists():
        shutil.copy("icon.png", SITE / "icon.png")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    wf_ref = os.environ.get("GITHUB_WORKFLOW_REF", "")  # owner/repo/.github/workflows/x.yml@ref
    wf_file = wf_ref.split("@")[0].rsplit("/", 1)[-1] if wf_ref else "crawl.yml"
    gh = f"https://github.com/{repo}" if repo else ""

    cards, updated = [], ""
    for folder, list_file in LISTS:
        try:
            s = json.loads((SITE / folder / "summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cards.append(f'<div class="card off"><div class="t">{html.escape(folder)}</div>'
                         f'<div class="m">No results yet. The first run may still be going.</div></div>')
            continue
        updated = updated or s.get("updated", "")
        new = s.get("new", 0)
        badge = f'<span class="badge">{new} new</span>' if new else ""
        edit = f' · <a href="{gh}/blob/HEAD/{list_file}">edit list</a>' if gh else ""
        cards.append(
            f'<a class="card" href="{folder}/report.html"><div class="t">{html.escape(s["title"])}{badge}</div>'
            f'<div class="big">{s["roles"]} <span>design roles</span></div>'
            f'<div class="m">at {s["companies_with_roles"]} of {s["sites"]} companies · '
            f'{s["check_by_hand"]} to check by hand</div></a>'
            f'<div class="links"><a href="{folder}/design_jobs.csv">spreadsheet</a> · '
            f'<a href="{folder}/companies_status.csv">per-company status</a>{edit}</div>')

    run_now = (f'<a class="btn" href="{gh}/actions/workflows/{wf_file}">Run now ↗</a>'
               f'<p class="hint">Opens GitHub. Tap <b>Run workflow</b> there, wait ~30–60 min, then pull down here to refresh.</p>'
               if gh else "")
    (SITE / "index.html").write_text(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Design jobs">
<link rel="apple-touch-icon" href="icon.png"><link rel="icon" href="icon.png">
<meta name="theme-color" content="#fafaf9"><title>Design jobs</title>
<style>
body{{font:16px/1.45 -apple-system,system-ui,sans-serif;margin:0 auto;max-width:640px;padding:20px 16px 40px;
  padding-top:max(20px,env(safe-area-inset-top));background:#fafaf9;color:#1c1917}}
h1{{font-size:28px;margin:8px 0 2px}} .sub{{color:#78716c;font-size:14px;margin-bottom:18px}}
.card{{display:block;background:#fff;border:1px solid #e7e5e4;border-radius:16px;padding:18px;margin:14px 0 6px;
  text-decoration:none;color:inherit}}
.card.off{{color:#78716c}}
.t{{font-weight:600;display:flex;justify-content:space-between;align-items:center;gap:8px}}
.badge{{font-size:12px;background:#dcfce7;color:#166534;padding:3px 9px;border-radius:99px;font-weight:700}}
.big{{font-size:40px;font-weight:700;margin:6px 0 0;letter-spacing:-.02em}} .big span{{font-size:16px;font-weight:500;color:#57534e}}
.m{{color:#78716c;font-size:14px}} .links{{font-size:13px;color:#a8a29e;margin:0 4px 8px}} .links a{{color:#57534e}}
.btn{{display:block;text-align:center;background:#1c1917;color:#fff;text-decoration:none;padding:14px;border-radius:12px;
  font-weight:600;margin-top:24px}}
.hint{{color:#78716c;font-size:13px;text-align:center}}
</style></head><body>
<h1>Design jobs</h1>
<div class="sub">Updated {html.escape(updated.replace("T", " "))} (Madrid time) · checks every morning</div>
{''.join(cards)}
{run_now}
</body></html>""", encoding="utf-8")
    print("site/index.html written")


if __name__ == "__main__":
    main()
