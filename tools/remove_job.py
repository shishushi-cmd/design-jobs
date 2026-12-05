"""Handles a "Remove job: <url>" issue opened from the page's ✕ button.

Adds the link to hidden_jobs.csv (so the crawler never shows it again) and drops it from
saved_jobs.csv if it was saved there by hand. The issue title comes in through the TITLE
environment variable, and the issue body through BODY.
"""
import csv
import io
import os
import re
import sys
from datetime import date
from pathlib import Path

title = os.environ.get("TITLE", "")
m = re.match(r"\s*Remove job:\s*(https?://\S+)\s*$", title)
if not m:
    sys.exit(f"No job link in the issue title: {title!r}")
url = m.group(1)
body = os.environ.get("BODY", "").strip().splitlines()
what = body[0].strip() if body else ""
role, _, company = what.partition(" · ")


def key(u: str) -> str:
    u = re.sub(r"[?&]utm_[^&]*", "", u.strip()).rstrip("?&").split("#")[0]
    u = re.sub(r"^https?://(www\.)?", "", u, flags=re.I)
    host, _, rest = u.partition("/")
    return host.lower() + "/" + rest.rstrip("/")


hidden = Path("hidden_jobs.csv")
if not hidden.exists():
    hidden.write_bytes(b"url,title,company,removed_on\r\n")
rows = list(csv.DictReader(open(hidden, encoding="utf-8-sig")))
if any(key(r.get("url", "")) == key(url) for r in rows):
    print("Already hidden:", url)
else:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\r\n").writerow([url, role, company, date.today().isoformat()])
    data = hidden.read_bytes()
    if data and not data.endswith(b"\n"):
        data += b"\r\n"
    hidden.write_bytes(data + buf.getvalue().encode("utf-8"))
    print("Hidden:", url)

saved = Path("saved_jobs.csv")
if saved.exists():
    raw = saved.read_bytes()
    lines = raw.split(b"\r\n") if b"\r\n" in raw else raw.split(b"\n")
    keep = [lines[0]] + [l for l in lines[1:]
                         if not (l.strip() and key(next(csv.reader([l.decode("utf-8")]))[0]) == key(url))]
    if len(keep) != len(lines):
        saved.write_bytes(b"\r\n".join(keep))
        print("Also removed from saved_jobs.csv")
