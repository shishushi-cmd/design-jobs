"""Diagnostics: run the crawler on a few named companies and print what it read for each
(job board found, listings seen, design jobs kept), to check a fix to the company lists.
Edit CHECK below, then run the "Probe job-board APIs" workflow."""
import csv, subprocess, sys
from pathlib import Path

CHECK = {
    "companies_spain.csv": ("spain", ["Delivery Hero", "Glovo", "AirDNA", "Dentsu Creative", "Designit (Wipro)",
                                      "eDreams ODIGEO", "Havas", "McCann", "Red Points", "Smadex"]),
    "companies_eu_remote.csv": ("eu-remote", ["Delivery Hero", "Bitrise", "CoachHub", "DuckDuckGo", "Everli",
                                              "Hubstaff", "Mews", "Wellhub (Gympass)"]),
}

for src, (scope, names) in CHECK.items():
    rows = list(csv.reader(open(src, encoding="utf-8-sig", newline="")))
    keep = [rows[0]] + [r for r in rows[1:] if r and r[0] in names]
    mini = Path(f"/tmp/check_{scope}.csv")
    with open(mini, "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(keep)
    out = Path(f"/tmp/out_{scope}")
    print(f"\n######## {src}: {len(keep) - 1} companies, scope {scope}", flush=True)
    subprocess.run([sys.executable, "design_jobs_crawler.py", str(mini), "--scope", scope, "--out", str(out),
                    "--render", "--browsers", "2", "--workers", "8", "--render-minutes", "8",
                    "--state", f"/tmp/seen_{scope}.json"], check=False)
    st = out / "companies_status.csv"
    if st.exists():
        for r in csv.DictReader(open(st, encoding="utf-8-sig")):
            print(f"STATUS {scope} | {r.get('company')} | ats={r.get('ats')} | listings={r.get('listings_seen')} "
                  f"| design={r.get('design_jobs')} | {r.get('note', '')[:90]}", flush=True)
    jobs = out / "design_jobs.csv"
    if jobs.exists():
        for r in csv.DictReader(open(jobs, encoding="utf-8-sig")):
            print(f"JOB {scope} | {r.get('company')} | {r.get('title')} | {r.get('location')} | {r.get('url')}", flush=True)
