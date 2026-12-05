# Design jobs crawler

This tool checks about 545 company websites every morning and lists their open **communication and visual design** roles: graphic, brand, communication, visual, motion, digital, marketing, packaging, editorial, presentation and web designers, plus illustrators and art directors. It reads each company's own job board or careers page, which often has roles that never reach LinkedIn.

You get one web page with two lists. You can open it on your iPhone like an app:

- **Spain · Madrid, Barcelona & remote in Spain**: 327 companies with offices in Madrid or Barcelona or that hire remotely in Spain, including 65 startups funded in the last year (`companies_spain.csv`). Only jobs actually based in Madrid or Barcelona, or remote within Spain, are shown.
- **EU · remote, open to Spain**: 219 remote-first or remote-friendly companies hiring across Europe, including 30 recently funded startups (`companies_eu_remote.csv`). Only remote jobs someone living in Spain can take are shown: remote in Spain, the EU, Europe, EMEA or anywhere. "Remote – Germany" doesn't count.

The crawler runs on GitHub's servers for free, so you don't need a laptop.

---

## Your page

**https://shishushi-cmd.github.io/design-jobs/**: open it in Safari, then **Share → Add to Home Screen**.

It updates by itself every morning at about 07:20 Madrid time.

---

## Everyday use

- While a run is going, a yellow **Updating now** banner shows at the top, with the previous results underneath. The page reloads itself when the run is done.
- Roles **published in the last 45 days** come first, newest first, with **Posted [date]** when the job board or the ad gives one. Below them, **Still open, posted over 6 weeks ago** lists older roles that are still on the company's live job board today (those boards only list open jobs). Roles found only as links on a website are shown only when dated within 45 days, because such pages can keep ads that have closed.
- Open the **Design jobs** icon. New roles have a green **NEW** badge, and **New only** hides everything else.
- Tap **✕** on a role to remove it for good. It disappears at once on that phone, then GitHub opens a short form: tap **Create** there and the role is added to `hidden_jobs.csv`, so it never comes back, on any device. (You need to be signed in to GitHub.)
- Type in the filter box to narrow the list, for example `senior`, `barcelona` or `research`.
- **Run now** (at the bottom of the home page) opens GitHub. Tap *Run workflow* there to refresh outside the morning schedule.
- **Worth checking by hand** at the bottom of each list shows sites the crawler couldn't read. A site isn't listed there when its job board answered (even with zero openings), when listings were read, or when the careers page says there are no open roles. Sites that block the plain crawler, or careers subdomains like careers.example.com, are retried in a real headless browser before they end up here. Tap one to open its careers page.
- **Email**: when a run finds new roles, it opens a GitHub issue that mentions you, and GitHub emails it to you with the list and links. You can close those issues whenever you like. (If no email arrives, check that GitHub notifications by email are on: github.com/settings/notifications.)
- **spreadsheet** links download the results as CSV for Excel, Numbers or Google Sheets.

## Saving a job you found elsewhere (e.g. LinkedIn)

Some roles are only reachable from a link, like a LinkedIn ad that points to a page missing from the company's own jobs list. To keep one on your page:

1. On your phone, open `saved_jobs.csv` in the repository and tap the pencil (Edit).
2. Add a line: the job's link, a comma, then `spain`, `eu` or `both`. Example: `https://jobs.example.com/positions/123,spain`
3. Tap **Commit changes**.

The title, company and location are read from the job page. If one comes out wrong, the file also accepts the optional columns `title`, `company` and `location` to set them by hand.

From the next run the role is listed (company "Saved links") as long as its page is still open. Once the page says applications are closed, it disappears.

## Remote-job feeds

Besides company sites, the crawler reads the public feeds of Remotive, RemoteOK, Himalayas, Working Nomads, Jobicy, We Work Remotely and Arbeitnow. Their roles show the employer's name with "via <site>". The same filters apply (communication/visual design, level, Spain or EU-remote, English), they must be published in the last 45 days, and a role already found on the company's own board isn't shown twice.

LinkedIn itself isn't read: its terms forbid automated collection. Use LinkedIn's own job alerts for that, and save anything good with the steps above.

## Adding or removing companies

On the home page, tap **edit list** under either list, then the ✏️ pencil. Add a line like:

```
Company name,https://www.company.com
```

The other columns are optional notes. The crawler only needs the name and the website. A careers-page address such as `https://jobs.company.com` works even better than the homepage. Tap **Commit changes**, and the next run uses the new list.

---

## How it works

Each run splits the two lists into 18 batches that run **at the same time** on separate GitHub machines, then merges them into the page. A full run takes about 10 minutes.


1. **It finds the careers page.** It looks for homepage links like *careers, jobs, join us, trabaja con nosotros, empleo* and tries common paths such as `/careers`. If a list entry already points to a careers site, it starts there.
2. **It finds the company's job board.** First it looks for one linked from the website. If there isn't one, or the website blocks bots, it asks Greenhouse (US and EU), Lever, Ashby, Workable, SmartRecruiters, Recruitee and Personio directly whether the company has a board. A board only counts if its company name matches. Findings are remembered in `state/ats_cache.json`. Then **it reads the hiring system's public job feed.** It recognises Greenhouse, Lever, Ashby, Workable, Recruitee, Personio, SmartRecruiters, BambooHR, Breezy and Workday. These feeds are the most reliable source and include the location. It also reads Teamtailor, JOIN, Factorial, Homerun, Jobvite and Pinpoint pages.
3. **Otherwise it reads the page itself.** It uses `schema.org/JobPosting` data where present, then links and headings that look like job titles. It skips menus and footers, so an agency's "UX/UI Design" services page doesn't count as a job.
4. **It renders JavaScript-only pages** in a headless browser in a second pass.
5. **It filters each job, then opens the ad to check it.**
   - **Roles kept:** graphic, brand, communication, visual, motion, digital, marketing, web, editorial, packaging, presentation, campaign, social and 3D designers, illustrators and art directors. The title must name a role, so section links like "Product Design" never count.
   - **Languages:** titles are recognised in English, Spanish, Catalan, German, French, Italian, Dutch and Portuguese. That includes forms like *Diseñador/a gráfico/a*, *Grafikdesigner*, *Kommunikationsdesignerin*, *Mediengestalter* and *Graphiste*.
   - **Roles dropped:**
     - UX, UI, product, interaction and service design
     - user research and content design or UX writing
     - design systems, and any developer or engineer title
     - fashion, interior, game, sound, instructional and hardware "design"
   - **Seniority:** **mid, senior and founding** roles are kept, plus roles with no level in the title (shown as "Level not stated"). Founding covers titles like *Founding Designer* or *First Brand Designer*. Junior, associate, intern and trainee roles are dropped, and so are lead, staff, principal, head-of, manager and director roles. Art director counts as senior. On the page, the level buttons (Senior, Mid, Not stated, Founding) narrow the list.
   - **Real ads only:** a job found as a link on a company website is opened. It must read like a job ad, with things like responsibilities, requirements and an apply button. Team pages and category pages are dropped.
   - **Location:** taken from the job board, or read from the ad itself when the listing has none (shown as "from ad"). The Spain list keeps Madrid, Barcelona (including their metro areas) and remote-in-Spain. The EU list keeps only remote roles open to Spain, the EU, Europe, EMEA or anywhere.
   - **Language:** only ads **written in English** are kept, including bilingual ads that include English.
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
