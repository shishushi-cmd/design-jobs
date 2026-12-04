# Design jobs crawler

This tool checks about 390 company websites every morning and lists their open **design** roles (product, UX/UI, visual, brand, motion, UX research, UX writing, design leadership). It reads each company's own careers page, which often has roles that never reach LinkedIn.

You get one web page with two lists. You can open it on your iPhone like an app:

- **Spain · Madrid, Barcelona & remote**: 219 companies with design teams in Madrid or Barcelona, or that hire remotely in Spain (`companies_spain.csv`).
- **EU · remote only**: 173 remote-first companies that hire across Europe (`companies_eu_remote.csv`). Only remote or Europe-wide roles are kept.

The crawler runs on GitHub's servers for free, so you don't need a laptop.

---

## Your page

**https://shishushi-cmd.github.io/design-jobs/**: open it in Safari, then **Share → Add to Home Screen**.

It updates by itself every morning at about 07:20 Madrid time.

---

## Everyday use

- Open the **Design jobs** icon. New roles have a green **NEW** badge, and **New only** hides everything else.
- Type in the filter box to narrow the list, for example `senior`, `barcelona` or `research`.
- **Run now** (at the bottom of the home page) opens GitHub. Tap *Run workflow* there to refresh outside the morning schedule.
- **Worth checking by hand** at the bottom of each list shows sites the crawler couldn't read. They're usually JavaScript-heavy pages or sites that block bots. Tap one to open its careers page.
- **spreadsheet** links download the results as CSV for Excel, Numbers or Google Sheets.

## Adding or removing companies

On the home page, tap **edit list** under either list, then the ✏️ pencil. Add a line like:

```
Company name,https://www.company.com
```

The other columns are optional notes. The crawler only needs the name and the website. A careers-page address such as `https://jobs.company.com` works even better than the homepage. Tap **Commit changes**, and the next run uses the new list.

---

## How it works

1. **It finds the careers page.** It looks for homepage links like *careers, jobs, join us, trabaja con nosotros, empleo* and tries common paths such as `/careers`. If a list entry already points to a careers site, it starts there.
2. **It reads the hiring system's public job feed.** It recognises Greenhouse, Lever, Ashby, Workable, Recruitee, Personio, SmartRecruiters, BambooHR, Breezy and Workday. These feeds are the most reliable source and include the location. It also reads Teamtailor, JOIN, Factorial, Homerun, Jobvite and Pinpoint pages.
3. **Otherwise it reads the page itself.** It uses `schema.org/JobPosting` data where present, then links and headings that look like job titles. It skips menus and footers, so an agency's "UX/UI Design" services page doesn't count as a job.
4. **It renders JavaScript-only pages** in a headless browser in a second pass.
5. **It filters by role and seniority.**
   - **Roles kept:** product, UX/UI, interaction, service, visual, graphic, communication, brand, motion, digital, web, marketing, editorial, packaging, presentation, 3D and illustration designers. Also UX writers and content designers, UX researchers, and art directors.
   - **Languages:** titles are recognised in English, Spanish, Catalan, German, French, Italian, Dutch and Portuguese. That includes forms like *Diseñador/a gráfico/a*, *Grafikdesigner*, *Kommunikationsdesignerin*, *Mediengestalter* and *Graphiste*.
   - **Roles dropped:** fashion, interior, game/level, sound, instructional and hardware "design".
   - **Seniority:** only **mid and senior** roles are kept. Titles with no level stated count as mid. Junior, associate, intern and trainee roles are dropped. So are lead, staff, principal, head-of, manager and director roles. Art director counts as senior. The report shows the level on each job.
   - **Language:** only ads **written in English** are kept. The crawler reads each remaining job's description, either from the hiring system's feed or by opening the job page, and judges its language. Bilingual ads that include English are kept, and so are the few ads whose language can't be told. The spreadsheet has a `language` column. Location filters then apply:
   - The Spain list keeps Madrid, Barcelona, Spain, remote, Europe and EMEA.
   - The EU list keeps remote, Europe, EMEA and worldwide.
   - Both lists drop roles that are only US, Americas or Asia. Roles with no stated location are kept.
6. **It remembers what it has seen** in `state/`, so the next run can flag new roles.

## Changing the seniority filter

In `.github/workflows/crawl.yml`, add `--levels` to both crawl commands. For example, `--levels mid,senior,lead` also keeps lead and staff roles. The available levels are `intern, junior, mid, senior, lead, head`, or `all`.

## Changing the language filter

In `.github/workflows/crawl.yml`, add `--languages en,es` to both crawl commands to also keep Spanish ads, or `--languages all` to switch the check off.

## Troubleshooting

- **The run fails at "Remember seen jobs".** Go to Settings → Actions → General → Workflow permissions, choose **Read and write permissions** and save.
- **The page shows 404.** Check that Settings → Pages → Source is set to *GitHub Actions* and that at least one run has finished.
- **A company's roles never appear.** Look for it in *per-company status* or *Worth checking by hand*. Replacing its website with the direct careers-page link often fixes it.
- **The schedule stops.** GitHub pauses schedules in repositories with no activity for 60 days. The daily run saves a file, which counts as activity, so this shouldn't happen. If it does, run it once by hand.

## Running it on a computer (optional)

```bash
pip install -r requirements.txt
python design_jobs_crawler.py companies_spain.csv --location "madrid|barcelona|spain|remote"
# open results/report.html
```

Options: `--render` (needs `pip install playwright && playwright install chromium`), `--extra-keywords "visual|brand"`, `--exclude "intern|junior"`, `--location-exclude "united states|canada"`, `--workers 8`, `--delay 1.0`, `--max-pages 8`.

## About the company lists

The lists were put together in December 2026 from several sources:
- Barcelona/Catalonia and Madrid tech-hub reports
- the [European Remote](https://github.com/EuropeanRemote/european-remote-software-companies) directory (fully remote companies, checked 1 Dec 2026)
- Remote Work Europe's list of companies hiring across Europe
- Remote In Tech
- well-known Spanish product companies, consultancies and design studios

The columns `where`, `type`, `approx_size`, `remote_model` and `source` are notes for you. Company sizes are rough estimates. Remote policies change, so check the country list on each job ad.

## Good manners

The crawler obeys `robots.txt` on company sites, waits between requests to the same site and identifies itself as `design-jobs-crawler`. It only reads public pages and never applies, logs in or submits anything.
