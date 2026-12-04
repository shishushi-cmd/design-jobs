#!/usr/bin/env python3
"""
design_jobs_crawler.py - find open design vacancies on company websites.

Give it a list of company websites. For each one it:
  1. finds the careers page (links on the homepage, then common paths like /careers),
  2. detects the applicant-tracking system (ATS) behind it - Greenhouse, Lever, Ashby,
     Workable, Recruitee, Personio, SmartRecruiters, BambooHR, Breezy, Workday - and
     reads that system's public job feed,
  3. otherwise reads listings straight from the HTML (schema.org JobPosting data,
     job links and job headings),
  4. keeps the jobs whose title looks like a design role.

Outputs (in --out, default ./results):
  design_jobs.csv       every design vacancy found
  report.html           the same as a phone-friendly page, new jobs first
  companies_status.csv  what happened per company (spot the sites to check by hand)
  seen_jobs.json        memory between runs, so new vacancies are flagged NEW

Usage:
  pip install -r requirements.txt
  python design_jobs_crawler.py companies.txt
  python design_jobs_crawler.py companies.txt --location "madrid|barcelona|spain|remote"
  python design_jobs_crawler.py companies.txt --render     # also render JS-heavy career pages
"""
from __future__ import annotations

import argparse
import csv
import html as htmllib
import json
import re
import sys
import threading
import time
import xml.etree.ElementTree as ET
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from urllib import robotparser
from urllib.parse import urldefrag, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

try:
    import lxml  # noqa: F401
    PARSER = "lxml"
except ImportError:
    PARSER = "html.parser"

ROBOTS_AGENT = "design-jobs-crawler"
DEFAULT_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0 Safari/537.36 design-jobs-crawler/1.0")

# --------------------------------------------------------------------------- keywords
# Role titles in English, Spanish, Catalan, German, French, Italian, Dutch and Portuguese.
# Covers product, UX/UI, interaction, service, visual, graphic, communication, brand,
# motion, digital, web, marketing, editorial, packaging, presentation, 3D and illustration
# roles, plus UX writing/content design, UX research and art direction.
# "\w*designer" also catches compounds like Grafikdesigner, Kommunikationsdesignerin.
_ROLE_NOUNS = [
    r"\w*designer(?:in|innen|s)?",                       # graphic/brand/communication/... designer
    r"\w*gestalter(?:in)?",                              # Mediengestalter, Kommunikationsgestalter (DE)
    r"dise[ñn]ador(?:a|es|as)?(?:/a)?", r"dissenyador(?:a|s)?",     # ES, CA
    r"graphiste", r"concepteur(?:rice)?\s+(?:ux|ui|graphique|r[ée]dacteur)",   # FR
    r"grafic[oa]", r"gr[aá]fic[oa]\s+(?:designer|digital)",                # IT, PT
    r"vormgever", r"ontwerper",                                            # NL
    r"maquetador(?:a)?", r"ilustrador(?:a)?", r"il[·.]?lustrador(?:a)?", r"illustrat(?:or|rice|eur)",
    r"(?:ux|ui|design|user|ux/ui|ui/ux)\s+(?:researcher|writer|lead|manager|director|engineer|"
    r"strategist|architect|technologist|specialist|consultant|analyst)",
    r"content\s+designer", r"ux\s+copywriter", r"user\s+researcher", r"design\s+researcher",
    r"head\s+of\s+(?:design|ux|brand|creative)", r"(?:art|creative|design)\s+director",
    r"director(?:a)?\s+(?:de\s+arte|creativ[oa]|de\s+dise[ñn]o)",
    r"directeur\s+artistique", r"directrice\s+artistique", r"direttore\s+creativo",
    r"visualizer", r"motion\s+graphics?\s+(?:artist|designer)", r"3d\s+(?:artist|designer|generalist)",
]
# Broad: used for titles that are certainly jobs (ATS feeds, schema.org, job links).
DESIGN_TERMS = _ROLE_NOUNS + [
    r"design", r"\w+design", r"ux", r"user\s+experience", r"user\s+interface",
    r"user\s+research", r"ux\s+writ(?:er|ing)", r"design\s*ops",
    r"dise[ñn]o", r"disseny", r"gestaltung", r"conception\s+graphique",
]
# Strict: used where we can't be sure the text is a job (headings, non-job links).
ROLE_TERMS = list(_ROLE_NOUNS)
# Design roles outside digital/communication design, and hardware "design", to drop.
EXCLUDE_TERMS = [
    r"asic", r"fpga", r"pcb", r"vlsi", r"rtl", r"circuit", r"silicon", r"analog",
    r"verification", r"mechanical", r"electrical", r"hardware", r"chip", r"interior",
    r"civil", r"structural", r"instructional", r"fashion", r"textile", r"jewell?ery",
    r"footwear", r"apparel", r"kitchen", r"landscape", r"lighting", r"sound", r"audio",
    r"floral", r"hvac", r"piping", r"bim", r"cad", r"mep", r"solutions?\s+design\w*",
    r"network\s+design\w*", r"system\s+design\s+engineer", r"test\s+design\w*",
    r"database\s+design\w*", r"(?:game|level|narrative|systems|combat|quest|economy|"
    r"gameplay|mission|encounter)\s+designer", r"moda", r"interiorismo", r"innenarchitekt\w*",
]


def _alt(terms):
    return re.compile(r"\b(?:" + "|".join(terms) + r")\b", re.I)


# --------------------------------------------------------------------------- seniority
LEVELS = ["intern", "junior", "mid", "senior", "lead", "head"]
_ART_DIRECTOR_RE = re.compile(
    r"\b(?:art\s+director|director(?:a)?\s+de\s+arte|directeur\s+artistique|"
    r"directrice\s+artistique|art\s+direct(?:ion|ing))\b", re.I)
_LEVEL_RULES = [  # checked in this order; the first match wins
    ("intern", r"intern|internship|becari[oa]|pr[aá]cticas|practicante|trainee|apprentice\w*|"
               r"aprendiz|werkstudent\w*|working\s+student|stagiaire|tirocinio|stagista|"
               r"praktikant\w*|praktikum|graduate|new\s+grad|student|estudiante|beca"),
    ("head", r"head\s+of|director|directora|directeur|directrice|direttore|vp|vice\s+president|"
             r"chief|cdo|(?:design|ux|creative|brand)\s+manager|manager,?\s+(?:design|ux)|"
             r"leiter\w*|jefe|jefa|responsable\s+de\s+dise[ñn]o"),
    ("lead", r"lead|l[ií]der|staff|principal|team\s*lead|tech\s+lead"),
    ("mid", r"semi[\s-]?s[eé]nior|ssr"),
    ("senior", r"senior|s[eé]nior|sr\.?|iii|iv|expert|experienced|experimentad[oa]|confirm[ée]e?"),
    ("junior", r"junior|j[uú]nior|jr\.?|entry[\s-]level|associate|asociad[oa]|beginner|"
               r"berufseinsteiger\w*|young\s+graduate"),
    ("mid", r"mid|mid[\s-]level|middle|medior|intermediate|ii|regular|professional"),
]
_LEVEL_RES = [(lvl, re.compile(r"\b(?:" + rx + r")\b", re.I)) for lvl, rx in _LEVEL_RULES]


def job_level(title: str) -> str:
    """Seniority from the title: intern, junior, mid, senior, lead, head or 'unstated'.
    Art director counts as senior (it's a craft role, not a director-level role)."""
    t = _ART_DIRECTOR_RE.sub(" ", title)
    art_director = t != title
    t = re.sub(r"\(\s*[mwfdx](?:\s*/\s*[mwfdx])+\s*\)|\b[mwfdx]/[mwfdx](?:/[mwfdx])?\b", " ", t, flags=re.I)
    for lvl, rx in _LEVEL_RES:
        if rx.search(t):
            return lvl
    return "senior" if art_director else "unstated"


# --------------------------------------------------------------------------- language
# Common words that are (nearly) unique to each language. A text is scored by how many of
# its words fall in each list; job ads are long, so this is reliable without extra libraries.
_STOPWORDS = {
    "en": "the and of to with for you your our we will are is be this that have has as on at "
          "from or an who what about work working team experience skills about join role",
    "es": "el los las del y que con para por una unos nuestro nuestra nuestros tu tus te se "
          "como más sobre trabajo equipo experiencia buscamos ofrecemos conocimientos requisitos "
          "años muy también será serás puesto empresa",
    "ca": "els les amb per una nostre nostra teu teva què més sobre treball equip experiència "
          "busquem oferim coneixements requisits anys també seràs lloc empresa",
    "de": "und der die das mit für du wir ist ein eine zu von bei auf im den dich dein deine "
          "unser unsere uns sind werden kenntnisse erfahrung aufgaben bieten bist hast",
    "fr": "et les des du pour vous avec nous une est dans sur au aux votre vos notre nos sont "
          "être ce cette qui expérience équipe poste profil missions compétences",
    "it": "il che per con gli della delle nel nella sono una dei tuo tua nostro nostra "
          "esperienza lavoro competenze offriamo cerchiamo requisiti anni",
    "nl": "het een van je voor met op wij zijn bij te jouw ons onze ervaring werken team "
          "bieden zoeken functie kennis jaar",
    "pt": "o os um uma do da dos das em você sua seu nossa nosso equipe experiência trabalho "
          "conhecimento requisitos oferecemos procuramos anos não",
}
_STOP_SETS = {k: set(v.split()) for k, v in _STOPWORDS.items()}
_WORD_RE = re.compile(r"[a-zà-ÿ]+", re.I)
# Fallback when there's no description: non-English role nouns in the title.
_TITLE_LANG = [
    ("es", re.compile(r"dise[ñn]ador|dise[ñn]o|ilustrador|maquetador|director(?:a)?\s+de\s+arte|"
                      r"\bgr[aá]fic[oa]\b|redactor", re.I)),
    ("ca", re.compile(r"dissenyador|il[·.]?lustrador", re.I)),
    ("de", re.compile(r"gestalter|grafikdesign|kommunikationsdesign|\(m/w/d\)|\bm/w/d\b|"
                      r"designerin|mitarbeiter", re.I)),
    ("fr", re.compile(r"graphiste|concepteur|conceptrice|directeur|directrice|\bh/f\b|\bf/h\b", re.I)),
    ("it", re.compile(r"\bgrafico\b|progettista", re.I)),
    ("nl", re.compile(r"vormgever|ontwerper", re.I)),
]


def language_scores(text: str) -> dict[str, float]:
    words = [w.lower() for w in _WORD_RE.findall(text or "")]
    if len(words) < 25:
        return {}
    return {lang: sum(w in st for w in words) / len(words) for lang, st in _STOP_SETS.items()}


def detect_language(text: str, title: str = "") -> str:
    """'en', 'es', 'de', ... ; 'en+xx' for bilingual ads; '' when it can't tell."""
    sc = language_scores(text)
    if sc:
        ranked = sorted(sc.items(), key=lambda kv: kv[1], reverse=True)
        (top, s1), (second, s2) = ranked[0], ranked[1]
        if s1 >= 0.06:
            if top == "en" and s2 >= 0.6 * s1:
                return f"en+{second}"
            if top != "en" and sc["en"] >= 0.6 * s1:
                return f"en+{top}"
            return top
    for lang, rx in _TITLE_LANG:
        if rx.search(title or ""):
            return lang
    return ""


def description_from_json(d) -> str:
    """Join the text values of a job-detail JSON (Workday, SmartRecruiters, BambooHR, Workable)."""
    parts = []
    for o in _walk(d):
        for k, v in o.items():
            if isinstance(v, str) and len(v) > 40 and not v.startswith("http"):
                parts.append(v)
    return _desc(*parts)


def fetch_description(f: "Fetcher", job: "Job") -> str:
    if job.description and len(job.description) > 200:
        return job.description
    if job.desc_url:
        d = f.get_json(job.desc_url)
        if d:
            text = description_from_json(d)
            if text:
                return text
    if job.url:
        res = f.get_html(job.url)
        if res:
            soup = BeautifulSoup(res[1], PARSER)
            for j in jsonld_jobs(soup, job.url, job.company):
                if j.description:
                    return j.description
            for t in soup(["nav", "footer", "header", "script", "style", "noscript", "template", "form"]):
                t.decompose()
            main = soup.find("main") or soup.find("article") or soup.body or soup
            return clean(main.get_text(" "))[:6000]
    return job.description


def language_allowed(lang: str, languages: set[str]) -> bool:
    if not lang:
        return True  # couldn't tell (no readable description): keep rather than lose it
    return any(part in languages for part in lang.split("+"))


def level_allowed(level: str, levels: set[str]) -> bool:
    # A title with no level is usually a mid-level role, so it counts as mid.
    return level in levels or (level == "unstated" and "mid" in levels)


DESIGN_RE = _alt(DESIGN_TERMS)
ROLE_RE = _alt(ROLE_TERMS)
EXCLUDE_RE = _alt(EXCLUDE_TERMS)
BARE_CATEGORY_RE = re.compile(
    r"^(?:design|ux|ui|ux\s*/\s*ui|ui\s*/\s*ux|dise[ñn]o)\W*(?:\(?\d+\)?)?\s*"
    r"(?:jobs?|roles?|positions?|ofertas|vacantes)?\W*$", re.I)
PROSE_RE = re.compile(r"\b(?:our|we|we're|you|your|meet|nuestr[oa]s?|conoce)\b", re.I)

CAREER_LINK_RE = re.compile(
    r"career|carreer|jobs?\b|join[\s_-]?(?:us|the[\s_-]team|our[\s_-]team)|joinus|/join\b|"
    r"hiring|vacanc|openings|open-positions|positions|work[\s_-]with[\s_-]us|workwithus|"
    r"work[\s_-]at|life[\s_-]at|talent|trabaja|trabajar|empleo|carreras|[uú]nete|ofertas|"
    r"vacantes|karriere|stellen|emplois|carri[eè]res|lavora|vacatures|werken-bij|treballa",
    re.I)
LISTING_LINK_RE = re.compile(
    r"open[\s_-]?(?:positions|roles|jobs)|all[\s_-]?(?:jobs|positions|roles|openings)|"
    r"(?:see|view|browse|explore)\s+(?:all\s+)?(?:jobs|roles|positions|openings|vacancies)|"
    r"current[\s_-]openings|job[\s_-]openings|vacanc|openings|ofertas|vacantes|"
    r"posiciones|see\s+all|view\s+all|/jobs/?$|/positions/?$",
    re.I)
JOBISH_HREF_RE = re.compile(
    r"job|career|position|vacanc|opening|/roles?/|apply|posting|oferta|vacante|empleo|trabaja|unete|"
    r"stelle|requisition|/o/|/j/", re.I)
SKIP_PATH_RE = re.compile(
    r"/(?:blog|news|press|articles?|insights|stories|case-studies|podcast|events?)/|"
    r"\.(?:pdf|jpe?g|png|gif|svg|webp|zip|docx?|xlsx?|mp4)$", re.I)
SKIP_HOSTS = ("linkedin.", "facebook.", "twitter.", "instagram.", "youtube.", "glassdoor.",
              "indeed.", "github.", "medium.", "tiktok.", "welcometothejungle.", "infojobs.",
              "wellfound.", "angel.co", "google.", "apple.com", "play.google")

COMMON_PATHS = ["/careers", "/jobs", "/join-us", "/join", "/work-with-us", "/company/careers",
                "/about/careers", "/en/careers", "/trabaja-con-nosotros", "/empleo",
                "/karriere", "/vacatures"]

# --------------------------------------------------------------------------- ATS patterns
_T = r"([A-Za-z0-9_-]+)"
ATS_PATTERNS = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)(\.eu)?\.greenhouse\.io/" + _T)),
    ("greenhouse", re.compile(r"greenhouse\.io/embed/job_(?:board|app)(?:/js)?\?(?:[^\"'\s<>]*?[&;])?for=" + _T)),
    ("lever", re.compile(r"jobs\.(eu\.)?lever\.co/" + _T)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)")),
    ("workable", re.compile(r"apply\.workable\.com/" + _T)),
    ("workable", re.compile(r"//" + _T + r"\.workable\.com")),
    ("recruitee", re.compile(r"//" + _T + r"\.recruitee\.com")),
    ("personio", re.compile(r"//" + _T + r"\.jobs\.personio\.(de|com)")),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/" + _T)),
    ("bamboohr", re.compile(r"//" + _T + r"\.bamboohr\.com")),
    ("breezy", re.compile(r"//" + _T + r"\.breezy\.hr")),
    ("workday", re.compile(r"//" + _T + r"\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?" + _T)),
    ("teamtailor", re.compile(r"//" + _T + r"\.teamtailor\.com")),
    ("join", re.compile(r"join\.com/companies/" + _T)),
    ("factorial", re.compile(r"//" + _T + r"\.factorialhr\.com")),
    ("homerun", re.compile(r"//" + _T + r"\.homerun\.co")),
    ("jobvite", re.compile(r"jobs\.jobvite\.com/" + _T)),
    ("pinpoint", re.compile(r"//" + _T + r"\.pinpointhq\.com")),
]
BAD_TOKENS = {"embed", "api", "v1", "js", "static", "assets", "www", "jobs", "careers", "apply",
              "app", "cdn", "images", "img", "css", "widget", "widgets", "wday", "boards",
              "job-boards", "oneclick-ui", "support", "help", "blog", "status", "en", "es", "de"}

BOARD_URL = {
    "greenhouse": "https://job-boards.greenhouse.io/{t}",
    "lever": "https://jobs.lever.co/{t}",
    "ashby": "https://jobs.ashbyhq.com/{t}",
    "workable": "https://apply.workable.com/{t}/",
    "recruitee": "https://{t}.recruitee.com/",
    "personio": "https://{t}.jobs.personio.de/",
    "smartrecruiters": "https://jobs.smartrecruiters.com/{t}",
    "bamboohr": "https://{t}.bamboohr.com/careers",
    "breezy": "https://{t}.breezy.hr/",
    "teamtailor": "https://{t}.teamtailor.com/jobs",
    "join": "https://join.com/companies/{t}",
    "factorial": "https://{t}.factorialhr.com/",
    "homerun": "https://{t}.homerun.co/",
    "jobvite": "https://jobs.jobvite.com/{t}/jobs",
    "pinpoint": "https://{t}.pinpointhq.com/",
}

# A location that also names Europe/Spain is never dropped by --location-exclude
# ("Remote - Europe or US" stays).
EUROPE_HINT_RE = re.compile(r"\b(?:europe|european|emea|eu|spain|espa[ñn]a|madrid|barcelona)\b", re.I)

SOURCE_RANK = {"schema.org": 1, "html-link": 2, "html-heading": 3}  # ATS feeds rank 0


# --------------------------------------------------------------------------- data
@dataclass
class Job:
    company: str
    title: str
    url: str
    location: str = ""
    department: str = ""
    source: str = ""
    description: str = field(default="", repr=False)  # plain text, used for the language check
    desc_url: str = field(default="", repr=False)     # JSON endpoint with the description, if any
    language: str = ""


@dataclass
class Status:
    company: str
    website: str
    careers_pages: str = ""
    ats: str = ""
    listings_seen: int = 0
    design_jobs: int = 0
    note: str = ""


@dataclass
class Ctx:
    company: str
    root: str
    ats: dict = field(default_factory=dict)       # (name, token, extra) -> page where found
    ats_jobs: list = field(default_factory=list)
    page_jobs: list = field(default_factory=list)  # schema.org + html
    careers_pages: list = field(default_factory=list)
    joblike_links: int = 0
    schema_count: int = 0
    visited: set = field(default_factory=set)


# --------------------------------------------------------------------------- helpers
def clean(s) -> str:
    return " ".join(str(s or "").split())


def norm_title(t: str) -> str:
    return re.sub(r"[\W_]+", " ", t.lower()).strip()


def norm_url(u: str) -> str:
    u = urldefrag(u)[0]
    p = urlparse(u)
    host = (p.hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    path = p.path.rstrip("/") or "/"
    return f"{host}{path}" + (f"?{p.query}" if p.query else "")


def site_root(host: str | None) -> str:
    host = (host or "").lower().split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "gov", "ac", "edu") \
            and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def skip_host(host: str | None) -> bool:
    h = (host or "").lower()
    return h in ("x.com", "www.x.com", "t.co") or any(s in h for s in SKIP_HOSTS)


def is_design_title(title: str) -> bool:
    return bool(DESIGN_RE.search(title)) and not EXCLUDE_RE.search(title)


# --------------------------------------------------------------------------- fetching
class Fetcher:
    """Polite HTTP client: per-host delay, retries, robots.txt for company sites."""

    def __init__(self, delay=1.0, timeout=15.0, user_agent=DEFAULT_UA):
        self.delay, self.timeout, self.ua = delay, timeout, user_agent
        self._local = threading.local()
        self._lock = threading.Lock()
        self._next: dict[str, float] = {}
        self._robots: dict[str, robotparser.RobotFileParser] = {}

    @property
    def session(self) -> requests.Session:
        s = getattr(self._local, "s", None)
        if s is None:
            s = requests.Session()
            retry = Retry(total=2, backoff_factor=1.0, status_forcelist=(429, 500, 502, 503, 504),
                          allowed_methods=frozenset(["GET", "POST"]), respect_retry_after_header=True)
            adapter = HTTPAdapter(max_retries=retry)
            s.mount("http://", adapter)
            s.mount("https://", adapter)
            s.headers.update({"User-Agent": self.ua,
                              "Accept-Language": "en,es;q=0.8,*;q=0.5"})
            self._local.s = s
        return s

    def _throttle(self, host: str):
        with self._lock:
            now = time.monotonic()
            at = max(now, self._next.get(host, 0.0))
            self._next[host] = at + self.delay
        if at > now:
            time.sleep(at - now)

    def request(self, method: str, url: str, **kw):
        self._throttle(urlparse(url).netloc)
        try:
            return self.session.request(method, url, timeout=self.timeout, **kw)
        except requests.RequestException:
            return None

    def allowed(self, url: str) -> bool:
        p = urlparse(url)
        key = f"{p.scheme}://{p.netloc}"
        with self._lock:
            rp = self._robots.get(key)
        if rp is None:
            rp = robotparser.RobotFileParser()
            r = self.request("GET", key + "/robots.txt")
            if r is not None and r.status_code == 200:
                rp.parse(r.text.splitlines())
            elif r is not None and r.status_code in (401, 403):
                rp.disallow_all = True
            else:
                rp.allow_all = True
            with self._lock:
                self._robots[key] = rp
        return rp.can_fetch(ROBOTS_AGENT, url)

    def get_html(self, url: str, check_robots=True):
        """Return (final_url, html) or None."""
        if check_robots and not self.allowed(url):
            return None
        r = self.request("GET", url, headers={"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})
        if r is None or not r.ok:
            return None
        ctype = r.headers.get("Content-Type", "")
        if ctype and "html" not in ctype and "xml" not in ctype:
            return None
        if len(r.content) > 6_000_000:
            return None
        return r.url, r.text

    def get_json(self, url: str):
        r = self.request("GET", url, headers={"Accept": "application/json"})
        if r is None or not r.ok:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    def post_json(self, url: str, payload: dict):
        r = self.request("POST", url, json=payload,
                         headers={"Accept": "application/json", "Content-Type": "application/json"})
        if r is None or not r.ok:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    def get_text(self, url: str):
        r = self.request("GET", url)
        return r.text if r is not None and r.ok else None


# --------------------------------------------------------------------------- ATS feeds
def detect_ats(text: str) -> list[tuple[str, str, str]]:
    hits = []
    for name, rx in ATS_PATTERNS:
        for m in rx.finditer(text):
            if name == "workday":
                tenant, wd, site = m.group(1), m.group(2), m.group(3)
                if tenant.lower() in BAD_TOKENS or site.lower() in BAD_TOKENS:
                    continue
                hits.append(("workday", tenant, f"{wd}/{site}"))
                continue
            groups = m.groups()
            extra = ""
            if name == "personio":
                token, extra = groups[0], groups[1]
            else:
                token = groups[-1].rstrip(".")
                if name in ("greenhouse", "lever") and len(groups) == 2 and groups[0]:
                    extra = "eu"
            if not token or token.lower() in BAD_TOKENS:
                continue
            hits.append((name, token, extra))
    return list(dict.fromkeys(hits))


def strip_html(h) -> str:
    """HTML (possibly entity-escaped, as Greenhouse sends it) to plain text."""
    if not h:
        return ""
    h = htmllib.unescape(str(h))
    if "<" not in h:
        return clean(h)
    return clean(BeautifulSoup(h, PARSER).get_text(" "))


def _desc(*parts, limit=6000) -> str:
    return clean(" ".join(strip_html(p) for p in parts if p))[:limit]


def _loc(*parts) -> str:
    return ", ".join(clean(p) for p in parts if clean(p))


def ats_greenhouse(f: Fetcher, t, extra):
    hosts = ["boards-api.eu.greenhouse.io", "boards-api.greenhouse.io"] if extra == "eu" \
        else ["boards-api.greenhouse.io", "boards-api.eu.greenhouse.io"]
    for host in hosts:
        d = f.get_json(f"https://{host}/v1/boards/{t}/jobs?content=true")
        if isinstance(d, dict) and "jobs" in d:
            return [Job("", clean(j.get("title")), j.get("absolute_url") or "",
                        _loc((j.get("location") or {}).get("name")),
                        clean(", ".join(x.get("name", "") for x in (j.get("departments") or []))),
                        "greenhouse", description=_desc(j.get("content")))
                    for j in d["jobs"]]
    return None


def ats_lever(f, t, extra):
    base = "https://api.eu.lever.co" if extra == "eu" else "https://api.lever.co"
    d = f.get_json(f"{base}/v0/postings/{t}?mode=json")
    if not isinstance(d, list):
        return None
    out = []
    for j in d:
        cat = j.get("categories") or {}
        loc = cat.get("location") or ""
        if j.get("workplaceType") == "remote" and "remote" not in loc.lower():
            loc = _loc(loc, "Remote")
        lists = " ".join(f"{x.get('text', '')} {x.get('content', '')}" for x in (j.get("lists") or []))
        out.append(Job("", clean(j.get("text")), j.get("hostedUrl") or "", loc,
                       clean(cat.get("team") or cat.get("department")), "lever",
                       description=_desc(j.get("descriptionPlain") or j.get("description"), lists,
                                         j.get("additionalPlain"))))
    return out


def ats_ashby(f, t, extra):
    d = f.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{t}")
    if not isinstance(d, dict) or "jobs" not in d:
        return None
    out = []
    for j in d["jobs"]:
        loc = j.get("location") or ""
        if j.get("isRemote") and "remote" not in loc.lower():
            loc = _loc(loc, "Remote")
        out.append(Job("", clean(j.get("title")), j.get("jobUrl") or j.get("applyUrl") or "",
                       loc, clean(j.get("department") or j.get("team")), "ashby",
                       description=_desc(j.get("descriptionPlain") or j.get("descriptionHtml"))))
    return out


def ats_workable(f, t, extra):
    d = f.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{t}")
    if not isinstance(d, dict) or "jobs" not in d:
        return None
    out = []
    for j in d["jobs"]:
        url = j.get("url") or j.get("shortlink") or \
            (f"https://apply.workable.com/{t}/j/{j['shortcode']}/" if j.get("shortcode") else "")
        loc = _loc(j.get("city"), j.get("country"), "Remote" if j.get("telecommuting") else "")
        out.append(Job("", clean(j.get("title")), url, loc, clean(j.get("department")), "workable",
                       description=_desc(j.get("description")),
                       desc_url=(f"https://apply.workable.com/api/v2/accounts/{t}/jobs/{j['shortcode']}"
                                 if j.get("shortcode") else "")))
    return out


def ats_recruitee(f, t, extra):
    d = f.get_json(f"https://{t}.recruitee.com/api/offers/")
    if not isinstance(d, dict) or "offers" not in d:
        return None
    return [Job("", clean(j.get("title")), j.get("careers_url") or j.get("url") or "",
                clean(j.get("location")) or _loc(j.get("city"), j.get("country")),
                clean(j.get("department")), "recruitee",
                description=_desc(j.get("description"), j.get("requirements"))) for j in d["offers"]]


def ats_personio(f, t, extra):
    tlds = [extra] if extra else []
    tlds += [x for x in ("de", "com") if x not in tlds]
    for tld in tlds:
        txt = f.get_text(f"https://{t}.jobs.personio.{tld}/xml?language=en")
        if not txt or "<position" not in txt:
            continue
        try:
            root = ET.fromstring(txt.encode("utf-8"))
        except ET.ParseError:
            continue
        out = []
        for p in root.iter("position"):
            pid = (p.findtext("id") or "").strip()
            texts = [v.text or "" for v in p.iter("value")]
            out.append(Job("", clean(p.findtext("name")),
                           f"https://{t}.jobs.personio.{tld}/job/{pid}" if pid else "",
                           clean(p.findtext("office")), clean(p.findtext("department")), "personio",
                           description=_desc(*texts)))
        return out
    return None


def ats_smartrecruiters(f, t, extra):
    out, offset = [], 0
    while True:
        d = f.get_json(f"https://api.smartrecruiters.com/v1/companies/{t}/postings?limit=100&offset={offset}")
        if not isinstance(d, dict) or "content" not in d:
            return out or None
        for j in d["content"]:
            loc = j.get("location") or {}
            out.append(Job("", clean(j.get("name")), f"https://jobs.smartrecruiters.com/{t}/{j.get('id')}",
                           _loc(loc.get("city"), loc.get("country"), "Remote" if loc.get("remote") else ""),
                           clean((j.get("department") or {}).get("label")), "smartrecruiters",
                           desc_url=f"https://api.smartrecruiters.com/v1/companies/{t}/postings/{j.get('id')}"))
        offset += 100
        if offset >= int(d.get("totalFound") or 0) or offset >= 2000 or not d["content"]:
            return out


def ats_bamboohr(f, t, extra):
    d = f.get_json(f"https://{t}.bamboohr.com/careers/list")
    if not isinstance(d, dict) or "result" not in d:
        return None
    out = []
    for j in d["result"]:
        loc = j.get("location") or {}
        out.append(Job("", clean(j.get("jobOpeningName")), f"https://{t}.bamboohr.com/careers/{j.get('id')}",
                       _loc(loc.get("city"), loc.get("state"), "Remote" if j.get("isRemote") else ""),
                       clean(j.get("departmentLabel")), "bamboohr",
                       desc_url=f"https://{t}.bamboohr.com/careers/{j.get('id')}/detail"))
    return out


def ats_breezy(f, t, extra):
    d = f.get_json(f"https://{t}.breezy.hr/json")
    if not isinstance(d, list):
        return None
    out = []
    for j in d:
        loc = j.get("location") or {}
        dept = j.get("department")
        out.append(Job("", clean(j.get("name")), j.get("url") or "",
                       clean(loc.get("name") if isinstance(loc, dict) else loc),
                       clean(dept.get("name") if isinstance(dept, dict) else dept), "breezy",
                       description=_desc(j.get("description"))))
    return out


def ats_workday(f, t, extra):
    wd, site = extra.split("/", 1)
    host = f"https://{t}.{wd}.myworkdayjobs.com"
    api = f"{host}/wday/cxs/{t}/{site}/jobs"
    first = f.post_json(api, {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""})
    if not isinstance(first, dict):
        return None
    out, seen = [], set()
    # Workday boards can hold thousands of jobs, so search server-side for design terms.
    for q in ("design", "designer", "UX", "user research", "graphic", "brand", "visual",
              "illustrator", "art director", "diseño", "diseñador"):
        for offset in range(0, 200, 20):
            d = f.post_json(api, {"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": q})
            posts = (d or {}).get("jobPostings") or []
            for j in posts:
                path = j.get("externalPath") or ""
                if path in seen:
                    continue
                seen.add(path)
                out.append(Job("", clean(j.get("title")), f"{host}/{site}{path}",
                               clean(j.get("locationsText")), "", "workday",
                               desc_url=f"{host}/wday/cxs/{t}/{site}{path}"))
            if len(posts) < 20:
                break
    # Pad the count so the status sheet shows the board's real size.
    total = int(first.get("total") or 0)
    out.extend(Job("", "", "", "", "", "workday-uncounted") for _ in range(max(0, total - len(out))))
    return out


ATS_HANDLERS = {
    "greenhouse": ats_greenhouse, "lever": ats_lever, "ashby": ats_ashby,
    "workable": ats_workable, "recruitee": ats_recruitee, "personio": ats_personio,
    "smartrecruiters": ats_smartrecruiters, "bamboohr": ats_bamboohr, "breezy": ats_breezy,
    "workday": ats_workday,
}


def board_url(name, token, extra):
    if name == "workday":
        wd, site = extra.split("/", 1)
        return f"https://{token}.{wd}.myworkdayjobs.com/{site}"
    if name == "personio" and extra:
        return f"https://{token}.jobs.personio.{extra}/"
    tpl = BOARD_URL.get(name)
    return tpl.format(t=token) if tpl else None


# --------------------------------------------------------------------------- HTML parsing
def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def _jsonld_location(o) -> str:
    locs = o.get("jobLocation") or []
    locs = locs if isinstance(locs, list) else [locs]
    parts = []
    for l in locs:
        if not isinstance(l, dict):
            continue
        a = l.get("address")
        if isinstance(a, str):
            parts.append(a)
        elif isinstance(a, dict):
            c = a.get("addressCountry")
            c = c.get("name") if isinstance(c, dict) else c
            parts.append(_loc(a.get("addressLocality"), a.get("addressRegion"), c))
    if str(o.get("jobLocationType", "")).upper() == "TELECOMMUTE":
        parts.append("Remote")
    return "; ".join(p for p in dict.fromkeys(parts) if p)


def jsonld_jobs(soup, page_url, company) -> list[Job]:
    out = []
    for s in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        try:
            data = json.loads(s.string or s.get_text() or "")
        except (ValueError, TypeError):
            continue
        for o in _walk(data):
            t = o.get("@type")
            if "JobPosting" not in (t if isinstance(t, list) else [t]):
                continue
            title = clean(o.get("title") or o.get("name"))
            if title:
                org = o.get("hiringOrganization") or {}
                out.append(Job(company, title, str(o.get("url") or page_url), _jsonld_location(o),
                               clean(org.get("department") if isinstance(org, dict) else ""), "schema.org",
                               description=_desc(o.get("description"))))
    return out


def career_links(soup, page_url, root, depth) -> list[str]:
    page_host = urlparse(page_url).hostname
    out = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        u = urldefrag(urljoin(page_url, href))[0]
        p = urlparse(u)
        if p.scheme not in ("http", "https") or skip_host(p.hostname) or SKIP_PATH_RE.search(p.path):
            continue
        text = clean(a.get_text(" "))[:80]
        same = site_root(p.hostname) == root or p.hostname == page_host
        sub = (p.hostname or "").split(".")[0]
        if depth == 0:
            by_text = bool(CAREER_LINK_RE.search(text))
            by_url = bool(CAREER_LINK_RE.search(p.path)) or bool(CAREER_LINK_RE.search(sub))
            if (same and (by_text or by_url)) or (not same and by_text):
                out.append(u)
        elif same and (LISTING_LINK_RE.search(text) or LISTING_LINK_RE.search(p.path)):
            out.append(u)
    return list(dict.fromkeys(out))[:6]


def _best_title(a, text: str) -> str:
    # Job cards often wrap title + location + type in one link; prefer the heading inside.
    for el in a.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "strong", "b"]):
        t = clean(el.get_text(" "))
        if 3 <= len(t) <= 100 and DESIGN_RE.search(t):
            return t
    if len(text) <= 80:
        return text
    for el in a.find_all(["span", "p", "div"]):
        t = clean(el.get_text(" "))
        if 3 <= len(t) <= 100 and DESIGN_RE.search(t):
            return t
    return text[:120]


def html_jobs(soup, page_url, company) -> tuple[int, list[Job]]:
    """Design jobs from links and headings. Mutates soup (strips nav/footer). Returns
    (number of job-like links, design jobs)."""
    for t in soup(["nav", "footer", "script", "style", "noscript", "template"]):
        t.decompose()
    for h in soup.find_all("header"):
        if h.find("nav") or h.find("ul"):
            h.decompose()
    page_path = urlparse(page_url).path.rstrip("/")
    jobs, n_joblike = [], 0
    for a in soup.find_all("a", href=True):
        u = urldefrag(urljoin(page_url, a["href"]))[0]
        p = urlparse(u)
        if p.scheme not in ("http", "https") or skip_host(p.hostname):
            continue
        text = clean(a.get_text(" "))
        if not text or len(text) > 300:
            continue
        jobish = bool(JOBISH_HREF_RE.search(f"{p.path}?{p.query}")) and p.path.rstrip("/") != page_path
        if jobish:
            n_joblike += 1
        title = _best_title(a, text)
        if EXCLUDE_RE.search(title) or BARE_CATEGORY_RE.match(title):
            continue
        if ROLE_RE.search(title) or (jobish and DESIGN_RE.search(title) and len(title.split()) >= 2):
            jobs.append(Job(company, title, u, "", "", "html-link"))
    for h in soup.find_all(["h1", "h2", "h3", "h4", "h5"]):
        if h.find_parent("a"):
            continue
        t = clean(h.get_text(" "))
        if 3 <= len(t) <= 100 and ROLE_RE.search(t) and not EXCLUDE_RE.search(t) \
                and not PROSE_RE.search(t):
            jobs.append(Job(company, t, page_url, "", "", "html-heading"))
    return n_joblike, jobs


def dedupe(jobs: list[Job]) -> list[Job]:
    jobs = sorted(jobs, key=lambda j: SOURCE_RANK.get(j.source, 0))
    best: dict[str, int] = {}
    seen, out = set(), []
    for j in jobs:
        nt = norm_title(j.title)
        rank = SOURCE_RANK.get(j.source, 0)
        key = (nt, norm_url(j.url) if j.url else "", j.location.lower())
        if key in seen or (nt in best and best[nt] < rank):
            continue
        seen.add(key)
        best.setdefault(nt, rank)
        out.append(j)
    return out


# --------------------------------------------------------------------------- crawler
class Crawler:
    def __init__(self, fetcher: Fetcher, max_pages=8):
        self.f = fetcher
        self.max_pages = max_pages

    def process_page(self, ctx: Ctx, html: str, url: str, depth: int) -> list[str]:
        for hit in detect_ats(html):
            ctx.ats.setdefault(hit, url)
        soup = BeautifulSoup(html, PARSER)
        links = career_links(soup, url, ctx.root, depth)
        sj = jsonld_jobs(soup, url, ctx.company)
        ctx.schema_count += len(sj)
        ctx.page_jobs += sj
        if depth >= 1:
            n, hj = html_jobs(soup, url, ctx.company)
            ctx.joblike_links += n
            ctx.page_jobs += hj
        return links

    def _visit(self, ctx, url, depth, check_robots=True):
        k = norm_url(url)
        if k in ctx.visited:
            return None
        ctx.visited.add(k)
        res = self.f.get_html(url, check_robots=check_robots)
        if res is None:
            return None
        final, html = res
        ctx.visited.add(norm_url(final))
        if depth >= 1:
            ctx.careers_pages.append(final)
        return self.process_page(ctx, html, final, depth)

    def crawl(self, company: str, website: str) -> tuple[list[Job], Status]:
        st = Status(company, website)
        ctx = Ctx(company, site_root(urlparse(website).hostname))
        res = self.f.get_html(website)
        if res is None:
            st.note = "homepage unreachable or disallowed by robots.txt"
            return [], st
        final, html = res
        ctx.root = site_root(urlparse(final).hostname)
        ctx.visited |= {norm_url(website), norm_url(final)}
        # A list entry may already point at a careers site (jobs.example.com, /careers).
        fp = urlparse(final)
        start = 1 if CAREER_LINK_RE.search(f"{(fp.hostname or '').split('.')[0]} {fp.path}") else 0
        if start:
            ctx.careers_pages.append(final)
        queue = deque((u, start + 1) for u in self.process_page(ctx, html, final, start))

        if not queue and not ctx.ats:  # nothing linked: guess common careers paths
            for path in COMMON_PATHS:
                cand = urljoin(final, path)
                r = self.f.get_html(cand)
                if r is None:
                    continue
                fu, h = r
                fp = urlparse(fu)
                if site_root(fp.hostname) != ctx.root or fp.path.strip("/") == "":
                    continue
                head = h[:4000].lower()
                if re.search(r"404|not found|no encontrad|page introuvable", head):
                    continue
                ctx.visited |= {norm_url(cand), norm_url(fu)}
                ctx.careers_pages.append(fu)
                queue.extend((u, 2) for u in self.process_page(ctx, h, fu, 1))
                break

        pages = 1
        while queue and pages < self.max_pages:
            u, d = queue.popleft()
            if norm_url(u) in ctx.visited:
                continue
            pages += 1
            nxt = self._visit(ctx, u, d)
            if nxt and d < 2:
                queue.extend((n, d + 1) for n in nxt)

        return self.finish(ctx, st)

    def finish(self, ctx: Ctx, st: Status) -> tuple[list[Job], Status]:
        for name, token, extra in list(ctx.ats)[:4]:
            handler = ATS_HANDLERS.get(name)
            jobs = handler(self.f, token, extra) if handler else None
            if jobs is not None:
                ctx.ats_jobs += jobs
                continue
            b = board_url(name, token, extra)
            if b:  # no feed (or feed failed): read the hosted job board as HTML
                self._visit(ctx, b, 2, check_robots=True)
        for j in ctx.ats_jobs:
            j.company = ctx.company
        feed = [j for j in ctx.ats_jobs + [j for j in ctx.page_jobs if j.source == "schema.org"]
                if j.title and is_design_title(j.title)]
        html_found = [j for j in ctx.page_jobs if j.source.startswith("html")]
        jobs = dedupe(feed + html_found)

        st.careers_pages = " | ".join(dict.fromkeys(ctx.careers_pages))
        st.ats = ", ".join(dict.fromkeys(f"{n}:{t}" for n, t, _ in ctx.ats))
        st.listings_seen = len(ctx.ats_jobs) + ctx.schema_count + ctx.joblike_links
        st.design_jobs = len(jobs)
        if not ctx.careers_pages and not ctx.ats:
            st.note = "no careers page found"
        elif not ctx.ats_jobs and ctx.schema_count == 0 and ctx.joblike_links < 3:
            st.note = "careers page found but listings not readable (JS-rendered?) - try --render or check by hand"
        return jobs, st


# --------------------------------------------------------------------------- JS rendering
def render_pass(crawler: Crawler, items, results, log, budget_minutes: float = 25.0):
    """Second pass with a headless browser for companies whose listings we couldn't read.
    Bounded: ~20 s per page, at most 2 pages per company, and a total time budget."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log("! --render needs Playwright: pip install playwright && playwright install chromium")
        return
    todo = [(n, w) for n, w in items
            if results[n][1].note and "unreachable" not in results[n][1].note]
    deadline = time.monotonic() + budget_minutes * 60
    log(f"Rendering {len(todo)} sites (budget {budget_minutes:.0f} min)...")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(user_agent=crawler.f.ua)
        page.set_default_timeout(15000)
        page.set_default_navigation_timeout(20000)

        def render(url):
            if not crawler.f.allowed(url):
                return None
            try:
                page.goto(url, wait_until="domcontentloaded")
            except Exception:
                return None
            try:  # give client-side job lists a moment to appear, but never wait long
                page.wait_for_load_state("networkidle", timeout=6000)
            except Exception:
                pass
            try:
                return page.url, page.content()
            except Exception:
                return None

        done = 0
        for name, website in todo:
            if time.monotonic() > deadline:
                log(f"  render budget used up; {len(todo) - done} sites left for 'check by hand'")
                break
            done += 1
            jobs, st = results[name]
            ctx = Ctx(name, site_root(urlparse(website).hostname))
            targets = [u for u in st.careers_pages.split(" | ") if u]
            try:
                if not targets:
                    r = render(website)
                    if r:
                        targets = crawler.process_page(ctx, r[1], r[0], 0)
                for u in targets[:2]:
                    r = render(u)
                    if r:
                        ctx.careers_pages.append(r[0])
                        crawler.process_page(ctx, r[1], r[0], 1)
                new_jobs, new_st = crawler.finish(ctx, Status(name, website))
            except Exception as ex:
                log(f"  render {name}: skipped ({type(ex).__name__})")
                continue
            if new_st.listings_seen > st.listings_seen or len(new_jobs) > len(jobs):
                new_st.note = (new_st.note + " (rendered)").strip()
                results[name] = (dedupe(jobs + new_jobs), new_st)
                log(f"  render {name}: {new_st.listings_seen} listings, {len(new_jobs)} design")
        try:
            browser.close()
        except Exception:
            pass


# --------------------------------------------------------------------------- I/O
def read_companies(path: str) -> list[tuple[str, str]]:
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [x.strip() for x in next(csv.reader([line]))]
        if len(parts) >= 2:
            a, b = parts[0], parts[1]
            name, url = (b, a) if ("." in a and " " not in a and "." not in b) else (a, b)
        else:
            name, url = "", parts[0]
        if url.lower() in ("url", "website", "site", "web"):
            continue  # header row
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        if not name:
            name = site_root(urlparse(url).hostname).split(".")[0].replace("-", " ").title()
        out.append((name, url))
    return list(dict.fromkeys(out))


def job_key(j: Job) -> str:
    return f"{j.company}|{norm_title(j.title)}|{norm_url(j.url) if j.url else ''}"


def write_report(path: Path, rows, statuses, started, title="Design vacancies", back_link=None):
    e = htmllib.escape
    new = sum(1 for r in rows if r["new"])
    cards = []
    for r in rows:
        lvl = r.get("level", "")
        meta = " · ".join(x for x in (lvl.capitalize() if lvl and lvl != "unstated" else "",
                                     r["location"], r["department"]) if x)
        since = r["first_seen"][:10]
        search = e(" ".join([r["company"], r["title"], r.get("level", ""), r["location"],
                             r["department"]]).lower())
        cards.append(
            f'<a class="job{" new" if r["new"] else ""}" data-new="{1 if r["new"] else 0}" data-s="{search}" '
            f'href="{e(r["url"])}" target="_blank" rel="noopener">'
            f'<div class="top"><span class="co">{e(r["company"])}</span>'
            f'{"<span class=badge>NEW</span>" if r["new"] else f"<span class=since>since {e(since)}</span>"}</div>'
            f'<div class="title">{e(r["title"])}</div><div class="meta">{e(meta)}</div></a>')
    manual = [s for s in statuses if s.note]
    manual_rows = "".join(
        f'<li><a href="{e((s.careers_pages.split(" | ")[0] if s.careers_pages else s.website))}" '
        f'target="_blank" rel="noopener">{e(s.company)}</a> <span>{e(s.note)}</span></li>' for s in manual)
    back = f'<a class="back" href="{e(back_link)}">‹ All lists</a>' if back_link else ""
    path.write_text(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="theme-color" content="#fafaf9">
<title>{e(title)}</title>
<style>
body{{font:16px/1.45 -apple-system,system-ui,sans-serif;margin:0 auto;padding:16px 16px 40px;max-width:760px;background:#fafaf9;color:#1c1917;
  padding-top:max(16px,env(safe-area-inset-top))}}
h1{{font-size:24px;margin:4px 0}} .sub{{color:#78716c;margin-bottom:14px;font-size:14px}}
.back{{color:#57534e;text-decoration:none;font-size:15px}}
.bar{{position:sticky;top:0;background:#fafaf9;padding:8px 0;display:flex;gap:8px;z-index:2}}
.bar input{{flex:1;font-size:16px;padding:10px 12px;border:1px solid #d6d3d1;border-radius:10px;background:#fff}}
.bar button{{font-size:15px;padding:10px 12px;border:1px solid #d6d3d1;border-radius:10px;background:#fff;color:#1c1917;white-space:nowrap}}
.bar button.on{{background:#166534;color:#fff;border-color:#166534}}
.job{{display:block;background:#fff;border:1px solid #e7e5e4;border-radius:12px;padding:14px 16px;margin:10px 0;text-decoration:none;color:inherit}}
.job.new{{border-left:4px solid #16a34a}} .top{{display:flex;justify-content:space-between;align-items:center;gap:8px}}
.co{{font-size:13px;color:#57534e;font-weight:600;text-transform:uppercase;letter-spacing:.03em}}
.badge{{font-size:11px;background:#dcfce7;color:#166534;padding:2px 8px;border-radius:99px;font-weight:700}}
.since{{font-size:12px;color:#a8a29e}}
.title{{font-size:17px;font-weight:600;margin:4px 0 2px}} .meta{{font-size:13px;color:#78716c}}
h2{{font-size:18px;margin-top:32px}} ul{{padding-left:18px}} li{{margin:8px 0}} li span{{color:#78716c;font-size:13px}}
#none{{color:#78716c;display:none}}
</style></head><body>
{back}
<h1>{e(title)}</h1>
<div class="sub">{len(rows)} roles at {len({r['company'] for r in rows})} companies · {new} new · {len(statuses)} sites checked · updated {started:%d %b %Y %H:%M}</div>
<div class="bar"><input id="q" type="search" placeholder="Filter: senior, madrid, ux…" autocomplete="off">
<button id="nw" type="button">New only</button></div>
<div id="list">{''.join(cards) or '<p>No design roles found this run.</p>'}</div>
<p id="none">No roles match.</p>
<h2>Worth checking by hand ({len(manual)})</h2>
<p class="sub">Sites where the crawler couldn't read the listings. Tap to open their careers page.</p>
<ul>{manual_rows or '<li>None</li>'}</ul>
<script>
const q=document.getElementById('q'),nw=document.getElementById('nw'),jobs=[...document.querySelectorAll('.job')];
let onlyNew=false;
function apply(){{const t=q.value.trim().toLowerCase().split(/\\s+/).filter(Boolean);let n=0;
 for(const j of jobs){{const ok=(!onlyNew||j.dataset.new==='1')&&t.every(w=>j.dataset.s.includes(w));j.style.display=ok?'':'none';if(ok)n++;}}
 document.getElementById('none').style.display=(jobs.length&&!n)?'block':'none';}}
q.addEventListener('input',apply);
nw.addEventListener('click',()=>{{onlyNew=!onlyNew;nw.classList.toggle('on',onlyNew);apply();}});
</script>
</body></html>""", encoding="utf-8")


# --------------------------------------------------------------------------- main
def main(argv=None):
    global DESIGN_RE, ROLE_RE, EXCLUDE_RE
    ap = argparse.ArgumentParser(description="Crawl company websites for open design vacancies.")
    ap.add_argument("companies", help="text/CSV file: one website per line, or name,website")
    ap.add_argument("-o", "--out", default="results", help="output folder (default: results)")
    ap.add_argument("--workers", type=int, default=8, help="companies crawled in parallel (default 8)")
    ap.add_argument("--max-pages", type=int, default=8, help="pages fetched per company site (default 8)")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests to one host")
    ap.add_argument("--timeout", type=float, default=15.0)
    ap.add_argument("--location", help='regex, e.g. "madrid|spain|remote"; jobs with no location are kept')
    ap.add_argument("--location-exclude",
                    help='regex; drop jobs whose location matches, e.g. "united states|canada|india"')
    ap.add_argument("--title", default="Design vacancies", help="heading of report.html")
    ap.add_argument("--back-link", help="optional link shown at the top of the report (e.g. ../)")
    ap.add_argument("--state", help="file that remembers jobs between runs (default: OUT/seen_jobs.json)")
    ap.add_argument("--tz", default="Europe/Madrid", help="time zone for dates in the report")
    ap.add_argument("--levels", default="mid,senior",
                    help="seniority to keep, comma-separated from: intern, junior, mid, senior, lead, "
                         "head, or 'all' (default: mid,senior; titles with no level count as mid)")
    ap.add_argument("--languages", default="en",
                    help="keep only ads written in these languages, judged from the job description "
                         "(comma-separated codes: en, es, ca, de, fr, it, nl, pt; or 'all'). "
                         "Bilingual ads count for both; ads whose language can't be told are kept.")
    ap.add_argument("--extra-keywords", help='regex alternatives to count as design, e.g. "visual|brand"')
    ap.add_argument("--exclude", help='regex alternatives to drop, e.g. "intern|junior"')
    ap.add_argument("--render-minutes", type=float, default=25.0,
                    help="time budget for the --render pass (default 25)")
    ap.add_argument("--render", action="store_true",
                    help="render JS-heavy career pages with Playwright in a second pass")
    ap.add_argument("--user-agent", default=DEFAULT_UA)
    args = ap.parse_args(argv)

    if args.extra_keywords:
        DESIGN_RE = _alt(DESIGN_TERMS + [args.extra_keywords])
        ROLE_RE = _alt(ROLE_TERMS + [args.extra_keywords])
    if args.exclude:
        EXCLUDE_RE = _alt(EXCLUDE_TERMS + [args.exclude])
    loc_re = re.compile(args.location, re.I) if args.location else None
    loc_ex = re.compile(args.location_exclude, re.I) if args.location_exclude else None
    levels = set(LEVELS) if args.levels.strip().lower() == "all" else \
        {x.strip().lower() for x in args.levels.split(",") if x.strip()}
    bad = levels - set(LEVELS)
    if bad:
        sys.exit(f"Unknown level(s): {', '.join(sorted(bad))}. Use: {', '.join(LEVELS)} or all")
    languages = None if args.languages.strip().lower() == "all" else \
        {x.strip().lower() for x in args.languages.split(",") if x.strip()}

    companies = read_companies(args.companies)
    if not companies:
        sys.exit("No companies found in " + args.companies)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        from zoneinfo import ZoneInfo
        started = datetime.now(ZoneInfo(args.tz)).replace(tzinfo=None)
    except Exception:
        started = datetime.now()
    print_lock = threading.Lock()

    def log(msg):
        with print_lock:
            print(msg, file=sys.stderr, flush=True)

    crawler = Crawler(Fetcher(args.delay, args.timeout, args.user_agent), args.max_pages)
    results: dict[str, tuple[list[Job], Status]] = {}
    log(f"Crawling {len(companies)} companies with {args.workers} workers...")
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(crawler.crawl, n, u): (n, u) for n, u in companies}
        for i, fut in enumerate(as_completed(futs), 1):
            n, u = futs[fut]
            try:
                jobs, st = fut.result()
            except Exception as ex:  # one bad site must not stop the run
                jobs, st = [], Status(n, u, note=f"error: {type(ex).__name__}: {ex}")
            results[n] = (jobs, st)
            log(f"[{i}/{len(companies)}] {n}: {st.ats or '-'} | {st.listings_seen} listings, "
                f"{len(jobs)} design{' | ' + st.note if st.note else ''}")

    if args.render:
        log("Rendering pages we couldn't read...")
        render_pass(crawler, companies, results, log, args.render_minutes)

    # Filters: location, then seniority, then language (the language check reads each ad,
    # so it runs last, on the few jobs that are left).
    def location_ok(j):
        if not j.location:
            return True
        if loc_re and not (loc_re.search(j.location) or loc_re.search(j.title)):
            return False
        return not (loc_ex and loc_ex.search(j.location) and not EUROPE_HINT_RE.search(j.location))

    for name, _ in companies:
        jobs, st = results[name]
        results[name] = ([j for j in jobs if location_ok(j) and level_allowed(job_level(j.title), levels)], st)
    if languages:
        todo = [j for name, _ in companies for j in results[name][0]]
        log(f"Checking the language of {len(todo)} job ads...")

        def check(j):
            try:
                j.description = fetch_description(crawler.f, j)
            except Exception:
                pass
            j.language = detect_language(j.description, j.title)

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(check, todo))
        for name, _ in companies:
            jobs, st = results[name]
            results[name] = ([j for j in jobs if language_allowed(j.language, languages)], st)

    # state: what we've seen before
    state_path = Path(args.state) if args.state else out / "seen_jobs.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        seen = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    now = started.isoformat(timespec="seconds")
    rows, statuses = [], []
    for name, _ in companies:
        jobs, st = results[name]
        st.design_jobs = len(jobs)
        statuses.append(st)
        for j in jobs:
            k = job_key(j)
            rows.append({"new": k not in seen, "first_seen": seen.get(k, now),
                         "level": job_level(j.title), **asdict(j)})
            seen.setdefault(k, now)
    state_path.write_text(json.dumps(seen, indent=1, ensure_ascii=False), encoding="utf-8")
    rows.sort(key=lambda r: (not r["new"], r["company"].lower(), r["title"].lower()))

    with open(out / "design_jobs.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=["new", "first_seen", "company", "title", "level",
                                           "language", "location", "department", "source", "url"],
                           extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({**r, "new": "NEW" if r["new"] else ""})
    with open(out / "companies_status.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(asdict(statuses[0]).keys()))
        w.writeheader()
        for s in statuses:
            w.writerow(asdict(s))
    write_report(out / "report.html", rows, statuses, started, args.title, args.back_link)
    (out / "summary.json").write_text(json.dumps({
        "title": args.title, "updated": started.isoformat(timespec="minutes"),
        "roles": len(rows), "new": sum(1 for r in rows if r["new"]),
        "companies_with_roles": len({r["company"] for r in rows}), "sites": len(statuses),
        "check_by_hand": sum(1 for s in statuses if s.note)}, ensure_ascii=False), encoding="utf-8")

    new = sum(1 for r in rows if r["new"])
    log(f"\nDone in {(datetime.now() - started).seconds}s: {len(rows)} design roles ({new} new) "
        f"-> {out / 'report.html'}")


if __name__ == "__main__":
    main()
