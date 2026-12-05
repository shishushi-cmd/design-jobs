"""Write the text of the "new roles" email from the crawl results.

Reads site/spain/design_jobs.csv and site/eu_remote/design_jobs.csv, keeps the rows marked NEW,
and writes new_roles.md (the message) and new_roles_count.txt. The workflow then opens a GitHub
issue with that text, and GitHub emails it to the repository owner.
"""
import csv
import sys
from pathlib import Path

LISTS = [("Spain · Madrid, Barcelona & remote in Spain", "site/spain/design_jobs.csv"),
         ("EU · remote, open to Spain", "site/eu_remote/design_jobs.csv")]


def main(owner: str, page: str) -> None:
    parts, total = [], 0
    for title, path in LISTS:
        p = Path(path)
        if not p.exists():
            continue
        rows = [r for r in csv.DictReader(open(p, encoding="utf-8-sig")) if r.get("new") == "NEW"]
        if not rows:
            continue
        total += len(rows)
        parts.append(f"### {title} ({len(rows)} new)\n")
        for r in rows:
            loc = f" · {r['location']}" if r.get("location") else ""
            posted = f" · posted {r['posted']}" if r.get("posted") else ""
            parts.append(f"- [{r['title']}]({r['url']}) at **{r['company']}**{loc}{posted}")
        parts.append("")
    Path("new_roles_count.txt").write_text(str(total))
    if total:
        body = [f"@{owner} {total} new design role{'s' if total != 1 else ''} on your page: {page}", ""]
        Path("new_roles.md").write_text("\n".join(body + parts), encoding="utf-8")
    print(f"{total} new roles")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
