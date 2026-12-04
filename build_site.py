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
    ("eu_remote", "companies_eu_remote.csv"),
]


# Shown on every page: asks GitHub (public API, no login) whether a run is going on right now.
# If so, a banner says which list is being checked; when the run ends the page reloads itself.
STATUS_JS = """
<div id="upd" style="display:none;position:sticky;top:0;z-index:9;margin:-4px 0 12px;padding:10px 14px;
 border-radius:12px;background:#fef3c7;color:#78350f;font:14px/1.4 -apple-system,system-ui,sans-serif"></div>
<script>
(function(){
  var repo = "__REPO__"; if (!repo) return;
  var api = "https://api.github.com/repos/" + repo + "/actions";
  var box = document.getElementById("upd"), runId = null, wasRunning = false;
  function t(iso){ try { return new Date(iso).toLocaleTimeString([], {hour:"2-digit", minute:"2-digit"}); } catch(e){ return ""; } }
  function show(html){ box.innerHTML = html; box.style.display = "block"; }
  function poll(){
    var url = runId ? api + "/runs/" + runId + "/jobs" : api + "/runs?per_page=5";
    fetch(url, {cache: "no-store"}).then(function(r){ return r.json(); }).then(function(d){
      if (!runId) {
        var run = (d.workflow_runs || []).filter(function(x){ return x.status !== "completed"; })[0];
        if (!run) return;                       // nothing running: no banner
        runId = run.id; wasRunning = true;
        show("&#x21bb; <b>Updating now</b> &middot; started " + t(run.run_started_at || run.created_at) +
             " &middot; takes about 10 min. These are the previous results.");
        return setTimeout(poll, 5000);
      }
      var jobs = d.jobs || [], done = jobs.length && jobs.every(function(j){ return j.status === "completed"; });
      if (done && jobs.some(function(j){ return j.name === "publish"; })) {
        show("&#x2713; <b>Update finished</b> &middot; loading the new results&hellip;");
        return setTimeout(function(){ location.reload(); }, 45000);   // give GitHub Pages a moment
      }
      var batches = jobs.filter(function(j){ return /^crawl/.test(j.name); });
      var left = batches.filter(function(j){ return j.status !== "completed"; }).length;
      var label = batches.length && left ? "checking companies (" + (batches.length - left) + " of " +
                    batches.length + " batches done)"
                : jobs.some(function(j){ return /^(combine|publish)/.test(j.name) && j.status !== "completed"; })
                ? "putting the results together" : "starting";
      show("&#x21bb; <b>Updating now</b> &middot; " + label + " &middot; these are the previous results; " +
           "the page refreshes by itself when it's done.");
      setTimeout(poll, 90000);
    }).catch(function(){});
  }
  poll();
})();
</script>
"""


def add_status_banner(path: Path, repo: str):
    if not path.exists():
        return
    html = path.read_text(encoding="utf-8")
    if 'id="upd"' in html:
        return
    snippet = STATUS_JS.replace("__REPO__", repo)
    # banner right after <body>, so it sits at the top of the page
    html = html.replace("<body>", "<body>" + snippet, 1) if "<body>" in html else html + snippet
    path.write_text(html, encoding="utf-8")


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
               f'<p class="hint">Opens GitHub. Tap <b>Run workflow</b> there, the page shows progress and refreshes itself when done.</p>'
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
    if repo:
        for page in [SITE / "index.html"] + [SITE / folder / "report.html" for folder, _ in LISTS]:
            add_status_banner(page, repo)
    print("site/index.html written")


if __name__ == "__main__":
    main()
