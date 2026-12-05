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
# Communication & visual design roles, in English, Spanish, Catalan, German, French, Italian,
# Dutch and Portuguese: graphic, brand, communication, visual, motion, digital, marketing, web,
# editorial, packaging, presentation, social/campaign and 3D designers, illustrators and art
# directors. A title must name a role ("Brand Designer", "Diseñador/a gráfico/a"); section names
# like "Product Design" or "Design & UX" never count. "\w*designer" also catches compounds such as
# Grafikdesigner and Kommunikationsdesignerin.
_ROLE_NOUNS = [
    r"\w*designer(?:in|innen|s)?",
    r"\w*gestalter(?:in)?",                                          # Mediengestalter (DE)
    r"dise[ñn]ador(?:a|es|as)?(?:/a)?", r"dissenyador(?:a|s)?",      # ES, CA
    r"graphiste", r"concepteur(?:rice)?\s+graphique",                 # FR
    r"grafic[oa]", r"gr[aá]fic[oa]\s+(?:designer|digital)",           # IT, PT
    r"vormgever", r"ontwerper",                                       # NL
    r"maquetador(?:a)?", r"ilustrador(?:a)?", r"il[·.]?lustrador(?:a)?", r"illustrat(?:or|rice|eur)",
    r"art\s+director", r"director(?:a)?\s+de\s+arte", r"directeur\s+artistique",
    r"directrice\s+artistique", r"art\s+direction",
    r"visualizer", r"motion\s+graphics?\s+(?:artist|designer)", r"3d\s+(?:artist|designer|generalist)",
]
DESIGN_TERMS = list(_ROLE_NOUNS)
ROLE_TERMS = list(_ROLE_NOUNS)
# Roles to drop: UX/UI, product, interaction and service design, research, design systems,
# developer/engineer titles, plus non-communication "design" (fashion, interior, game, hardware...).
EXCLUDE_TERMS = [
    r"ux", r"ui", r"u\.x\.", r"user\s+(?:experience|interface|research\w*)", r"usability",
    r"product\s+design\w*", r"dise[ñn]ador(?:a|/a)?\s+de\s+producto", r"dise[ñn]o\s+de\s+producto", r"interaction\s+design\w*",
    r"service\s+design\w*", r"(?:customer|learning)\s+experience", r"cx", r"research\w*",
    r"content\s+design\w*", r"design\s+systems?", r"design\s*ops", r"design\s+(?:engineer|technologist)",
    r"conversation(?:al)?\s+design\w*", r"developer\w*", r"engineer\w*", r"architect\w*",
    r"analyst", r"strateg\w*", r"salesforce", r"front[\s-]?end", r"programador\w*",
    r"desarrollador\w*", r"ingenier\w*", r"app\s+designer", r"mobile\s+designer",
    r"asic", r"fpga", r"pcb", r"vlsi", r"rtl", r"circuit", r"silicon", r"analog",
    r"verification", r"mechanical", r"electrical", r"hardware", r"chip", r"interior",
    r"civil", r"structural", r"instructional", r"fashion", r"textile", r"jewell?ery",
    r"footwear", r"apparel", r"kitchen", r"landscape", r"lighting", r"sound", r"audio",
    r"floral", r"hvac", r"piping", r"bim", r"cad", r"mep", r"solutions?\s+design\w*",
    r"network\s+design\w*", r"test\s+design\w*", r"database\s+design\w*",
    r"(?:game|level|narrative|systems|combat|quest|economy|gameplay|mission|encounter)\s+design\w*",
    r"moda", r"interiorismo", r"innenarchitekt\w*", r"industrial\s+design\w*",
]


def _alt(terms):
    return re.compile(r"\b(?:" + "|".join(terms) + r")\b", re.I)


# --------------------------------------------------------------------------- seniority
LEVELS = ["intern", "junior", "mid", "senior", "lead", "head", "founding"]
_ART_DIRECTOR_RE = re.compile(
    r"\b(?:art\s+director|director(?:a)?\s+de\s+arte|directeur\s+artistique|"
    r"directrice\s+artistique|art\s+direct(?:ion|ing))\b", re.I)
_LEVEL_RULES = [  # checked in this order; the first match wins
    ("founding", r"founding|founder\w*|first\s+(?:\w+\s+)?(?:designer|design\s+hire|creative\s+hire)|"
                 r"design(?:er)?\s+#\s*1|employee\s+#?\s*\d{1,2}|0\s*(?:to|-|→|->)\s*1|"
                 r"fundador\w*|primer(?:a|o)?\s+dise[ñn]ador\w*"),
    ("intern", r"intern|internship|becari[oa]|pr[aá]cticas|practicante|trainee|apprentice\w*|"
               r"aprendiz|werkstudent\w*|working\s+student|stagiaire|tirocinio|stagista|"
               r"praktikant\w*|praktikum|graduate|new\s+grad|student|estudiante|beca"),
    ("head", r"head\s+of|director|directora|directeur|directrice|direttore|vp|vice\s+president|"
             r"chief|cdo|(?:design|ux|creative|brand)\s+manager|manager,?\s+(?:design|ux)|"
             r"leiter\w*|jefe|jefa|responsable\s+de\s+dise[ñn]o"),
    ("lead", r"lead|l[ií]der|team\s*lead|tech\s+lead"),
    ("mid", r"semi[\s-]?s[eé]nior|ssr"),
    ("senior", r"senior|s[eé]nior|sr\.?|staff|principal|iii|iv|expert|experienced|experimentad[oa]|confirm[ée]e?"),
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


# --------------------------------------------------------------------------- location
_MADBCN = (r"madrid|barcelona|catalonia|catalunya|catalu[ñn]a|sant\s+cugat|alcobendas|pozuelo|"
           r"las\s+rozas|tres\s+cantos|majadahonda|boadilla|getafe|legan[eé]s|"
           r"san\s+sebasti[aá]n\s+de\s+los\s+reyes|l'?hospitalet|badalona|cornell[aà]|viladecans|"
           r"martorell|terrassa|sabadell|sant\s+joan\s+desp[ií]|el\s+prat|castelldefels|"
           r"granollers|matar[oó]|esplugues|sant\s+boi|rub[ií]")
MADBCN_RE = re.compile(r"\b(?:" + _MADBCN + r")\b", re.I)
SPAIN_RE = re.compile(r"\b(?:spain|espa[ñn]a|espanya|spanien|espagne|spagna)\b", re.I)
SPAIN_CODE_RE = re.compile(r"(?:^|[\s,(/-])(?:ES|ESP)(?:$|[\s,)/-])")   # location field only
OTHER_ES_RE = re.compile(
    r"\b(?:valencia|val[eè]ncia|m[aá]laga|sevilla|seville|bilbao|zaragoza|alicante|palma|mallorca|"
    r"granada|murcia|vigo|coru[ñn]a|valladolid|pamplona|donostia|san\s+sebasti[aá]n|santander|"
    r"oviedo|gij[oó]n|c[oó]rdoba|c[aá]diz|tenerife|las\s+palmas|castell[oó]n|girona|tarragona|"
    r"lleida|elche|salamanca|le[oó]n|burgos|vitoria|logro[ñn]o|almer[ií]a|huelva|ja[eé]n)\b", re.I)
OTHER_PLACE_RE = re.compile(
    r"\b(?:united\s+kingdom|uk|u\.k\.|england|scotland|wales|ireland|dublin|london|manchester|"
    r"edinburgh|bristol|germany|deutschland|berlin|munich|m[uü]nchen|hamburg|cologne|k[oö]ln|"
    r"frankfurt|stuttgart|d[uü]sseldorf|france|paris|lyon|marseille|toulouse|portugal|lisbon|lisboa|"
    r"porto|braga|italy|italia|milan|milano|rome|roma|turin|torino|netherlands|holland|amsterdam|"
    r"rotterdam|utrecht|the\s+hague|eindhoven|belgium|brussels|bruxelles|ghent|antwerp|austria|"
    r"vienna|wien|switzerland|zurich|z[uü]rich|geneva|gen[eè]ve|basel|lausanne|poland|polska|"
    r"warsaw|warszawa|krak[oó]w|cracow|wroc[lł]aw|gda[nń]sk|pozna[nń]|czech|czechia|prague|praha|"
    r"brno|slovakia|bratislava|hungary|budapest|romania|bucharest|cluj|bulgaria|sofia|greece|athens|"
    r"denmark|copenhagen|sweden|stockholm|gothenburg|malm[oö]|norway|oslo|finland|helsinki|estonia|"
    r"tallinn|latvia|riga|lithuania|vilnius|kaunas|cyprus|limassol|nicosia|malta|croatia|zagreb|"
    r"slovenia|ljubljana|serbia|belgrade|ukraine|kyiv|kiev|lviv|turkey|t[uü]rkiye|istanbul|israel|"
    r"tel\s+aviv|united\s+states|usa|us|u\.s\.|america|new\s+york|nyc|san\s+francisco|"
    r"los\s+angeles|seattle|austin|boston|chicago|denver|miami|atlanta|canada|toronto|vancouver|"
    r"montreal|mexico|m[eé]xico|cdmx|brazil|brasil|s[aã]o\s+paulo|argentina|buenos\s+aires|colombia|"
    r"bogot[aá]|medell[ií]n|chile|peru|lima|uruguay|montevideo|india|bangalore|bengaluru|mumbai|"
    r"delhi|gurgaon|hyderabad|pune|chennai|singapore|philippines|manila|makati|taguig|australia|"
    r"sydney|melbourne|new\s+zealand|auckland|japan|tokyo|china|shanghai|beijing|shenzhen|"
    r"hong\s+kong|taiwan|taipei|korea|seoul|dubai|abu\s+dhabi|uae|saudi|riyadh|qatar|doha|"
    r"south\s+africa|cape\s+town|johannesburg|nigeria|lagos|kenya|nairobi|egypt|cairo|morocco|"
    r"casablanca|indonesia|jakarta|malaysia|kuala\s+lumpur|thailand|bangkok|vietnam)\b", re.I)
REMOTE_RE = re.compile(
    r"\b(?:remote|remoto|remota|teletrabajo|telework\w*|work\s+from\s+home|wfh|home[\s-]?office|"
    r"distributed|fully\s+remote|remote[\s-]first|anywhere|en\s+remoto|a\s+distancia|"
    r"t[eé]l[eé]travail|homeoffice|mobiles\s+arbeiten)\b", re.I)
HYBRID_RE = re.compile(r"\b(?:hybrid|h[ií]brido|hybride|in[\s-]office|on[\s-]?site|presencial)\b", re.I)
EU_WIDE_RE = re.compile(r"\b(?:europe|european|eu|eea|emea|anywhere|worldwide|global|cet|cest)\b", re.I)
# In a job ad's text, Europe-wide remote must be stated explicitly.
EU_REMOTE_TEXT_RE = re.compile(
    r"(?:(?:remote(?:ly)?|anywhere|based|located|live|work(?:ing)?)\s+(?:\w+\s+){0,3}"
    r"(?:in|within|across|from)\s+(?:the\s+)?(?:europe|eu|emea|european\s+union|spain|the\s+world)\b"
    r"|remote\s*[-–(,/:]\s*(?:europe|eu|emea|spain|worldwide|anywhere|global)\b"
    r"|\b(?:europe|eu|emea|spain)\s*[-–(,/]\s*remote"
    r"|european\s+time\s*zones?|\bcet\s*[±+-]|work\s+from\s+anywhere|anywhere\s+in\s+the\s+world)",
    re.I)


def _has_place(loc: str) -> bool:
    return bool(MADBCN_RE.search(loc) or SPAIN_RE.search(loc) or SPAIN_CODE_RE.search(loc)
                or OTHER_ES_RE.search(loc) or OTHER_PLACE_RE.search(loc))


def location_in_spain(loc: str, text: str = "") -> str | None:
    """Spain list: a job in Madrid/Barcelona (incl. metro area) or remote within Spain.
    Returns the location to show, or None. A location field naming another place wins over
    the ad's text, so "London" stays out even if the ad mentions a Madrid office."""
    loc = loc or ""
    if _has_place(loc):
        if MADBCN_RE.search(loc):
            return loc
        if SPAIN_RE.search(loc) or SPAIN_CODE_RE.search(loc):
            if OTHER_ES_RE.search(loc) and not REMOTE_RE.search(loc):
                return None          # another Spanish city, in the office
            return loc
        if OTHER_ES_RE.search(loc) and REMOTE_RE.search(loc) and not OTHER_PLACE_RE.search(loc):
            return loc               # remote within Spain, listed with a home-base city
        return None
    # No place in the location field (empty, "Remote", "Europe"): read the ad itself.
    text = text or ""
    head = text[:800]
    m = MADBCN_RE.search(text)
    if m and not OTHER_PLACE_RE.search(head):
        return (loc + " · " if loc else "") + m.group(0).title() + " (from ad)"
    if SPAIN_RE.search(text) and REMOTE_RE.search(loc + " " + text) and not OTHER_PLACE_RE.search(head):
        return (loc + " · " if loc else "") + "Spain (from ad)"
    return None


def location_eu_remote(loc: str, text: str = "") -> str | None:
    """EU list: a remote job someone living in Spain can take (remote in Spain, the EU,
    Europe, EMEA or anywhere). "Remote - Germany" or an office job is out."""
    loc = loc or ""
    remote_loc = bool(REMOTE_RE.search(loc))
    if _has_place(loc):
        if not remote_loc:
            return None
        if SPAIN_RE.search(loc) or SPAIN_CODE_RE.search(loc) or MADBCN_RE.search(loc) \
                or EU_WIDE_RE.search(loc):
            return loc
        return None              # remote, but only for another country
    if HYBRID_RE.search(loc) and not remote_loc:
        return None
    if remote_loc and EU_WIDE_RE.search(loc):
        return loc               # "Remote - EMEA", "Remote (Europe)"
    if text and EU_REMOTE_TEXT_RE.search(text):
        return (loc or "Remote") + " · Europe (from ad)"
    return None


_POSTING_SIGNALS = re.compile(
    r"\b(?:apply|application|aplicar|aplica|inscr[ií]bete|postula|candidat\w*|bewerb\w*|postuler|"
    r"responsibilit\w*|requirements?|qualifications?|requisitos|responsabilidades|funciones|"
    r"what\s+you.ll\s+do|what\s+we.re\s+looking\s+for|about\s+the\s+role|the\s+role|your\s+role|"
    r"your\s+profile|tu\s+perfil|qu[eé]\s+buscamos|ofrecemos|we\s+offer|benefits|beneficios|"
    r"years\s+of\s+experience|a[ñn]os\s+de\s+experiencia|you\s+will|you.ll|full[\s-]time|"
    r"jornada|contrat\w*|salary|salario)\b", re.I)


def looks_like_job_ad(text: str) -> bool:
    """True if a page reads like a real job ad, not a section or category page."""
    if not text or len(text) < 400:
        return False
    return len({m.group(0).lower() for m in _POSTING_SIGNALS.finditer(text)}) >= 3


def fetch_details(f: "Fetcher", job: "Job") -> tuple[str, str, bool]:
    """(description text, location found on the ad, whether it is a real job ad)."""
    text = job.description or ""
    loc, is_ad = "", job.source != "html-link"
    if len(text) < 200 and job.desc_url:
        d = f.get_json(job.desc_url)
        if d:
            text = description_from_json(d) or text
    need_page = len(text) < 200 or job.source == "html-link" or not job.location
    if need_page and job.url:
        res = f.get_html(job.url)
        if res:
            soup = BeautifulSoup(res[1], PARSER)
            for j in jsonld_jobs(soup, job.url, job.company):
                is_ad = True
                loc = loc or j.location
                job.posted = job.posted or j.posted
                if j.description and len(text) < 200:
                    text = j.description
            for t in soup(["nav", "footer", "header", "script", "style", "noscript", "template", "form"]):
                t.decompose()
            main = soup.find("main") or soup.find("article") or soup.body or soup
            page_text = clean(main.get_text(" "))[:8000]
            if len(text) < 200:
                text = page_text
            if not is_ad:
                is_ad = looks_like_job_ad(page_text)
    return text, loc, is_ad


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
    ("workday", re.compile(r"//" + _T + r"\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}(?:-[A-Z]{2})?/)?" + _T)),
    ("teamtailor", re.compile(r"//" + _T + r"\.teamtailor\.com")),
    ("join", re.compile(r"join\.com/companies/" + _T)),
    ("factorial", re.compile(r"//" + _T + r"\.factorialhr\.com")),
    ("homerun", re.compile(r"//" + _T + r"\.homerun\.co")),
    ("jobvite", re.compile(r"jobs\.jobvite\.com/" + _T)),
    ("pinpoint", re.compile(r"//" + _T + r"\.pinpointhq\.com")),
    ("feed", re.compile(r"^feed:([a-z]+)$")),
    ("talentclue", re.compile(r"talentclue\.com/jswidget-ajax/jswidget/(?:jobs|settings)/([0-9a-f]{32})")),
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

NO_PAGE_NOTE = "no careers page on their website - small studios often hire by email or LinkedIn"
NO_OPENINGS_RE = re.compile(
    r"\bno (?:current |open |available )?(?:open )?(?:positions|openings|vacancies|roles|jobs)\b"
    r"|\b(?:there are|we have) (?:currently )?no (?:open |current )?(?:positions|openings|vacancies|roles|jobs)"
    r"|\bcurrently (?:no|not hiring)|\bnot hiring right now|\bno jobs (?:found|available)"
    r"|\bno hay (?:ofertas|vacantes|posiciones|procesos)|\bno tenemos (?:ofertas|vacantes|posiciones)"
    r"|\bactualmente no (?:hay|tenemos)|\bsin ofertas (?:activas|disponibles)"
    r"|\b0 (?:open )?(?:jobs|positions|openings|ofertas|vacantes)\b", re.I)

SOURCE_RANK = {"schema.org": 1, "html-link": 2}  # ATS feeds rank 0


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
    posted: str = ""   # date the ad was published (YYYY-MM-DD), when the job board says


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
    feed_ok: bool = False       # a job-board feed answered (even with zero openings)
    no_openings: bool = False   # a careers page says there are no open roles right now
    rendered: bool = False      # pages came from a real browser (JavaScript has run)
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

    FAST_HOSTS = {"boards-api.greenhouse.io", "boards-api.eu.greenhouse.io", "api.lever.co",
                  "api.eu.lever.co", "api.ashbyhq.com", "apply.workable.com",
                  "api.smartrecruiters.com"}

    def _throttle(self, host: str):
        gap = min(self.delay, 0.2) if host in self.FAST_HOSTS else self.delay
        with self._lock:
            now = time.monotonic()
            at = max(now, self._next.get(host, 0.0))
            self._next[host] = at + gap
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
            else:   # 4xx/5xx/unreachable: no readable rules (RFC 9309 treats 4xx as "allow")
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
                         headers={"Accept": "application/json", "Content-Type": "application/json",
                                  **getattr(self._local, "extra_headers", {})})
        if r is None or not r.ok:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    def probe(self, url: str):
        """One quick GET without retries (used to ask job-board APIs if a company exists).
        Returns parsed JSON, the text for XML, or None."""
        self._throttle(urlparse(url).netloc)
        try:
            r = requests.get(url, timeout=8, headers={"User-Agent": self.ua, "Accept": "application/json"})
        except requests.RequestException:
            return None
        if not r.ok:
            return None
        if "json" in r.headers.get("Content-Type", ""):
            try:
                return r.json()
            except ValueError:
                return None
        return r.text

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
                if tenant.lower() in BAD_TOKENS or site.lower() in ("wday", "cxs", "login"):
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


def _date(v) -> str:
    """Publication date from a job board as YYYY-MM-DD: ISO strings, epoch milliseconds,
    or Workday's "Posted 3 Days Ago"."""
    if v in (None, "", 0):
        return ""
    try:
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
            n = float(v)
            return datetime.utcfromtimestamp(n / 1000 if n > 1e11 else n).date().isoformat()
        v = str(v).strip()
        m = re.search(r"(\d{4}-\d{2}-\d{2})", v)
        if m:
            return m.group(1)
        m = re.search(r"posted\s+(today|yesterday|(\d+)\s+days?\s+ago)", v, re.I)   # "30+ days" isn't a date
        if m:
            days = 0 if m.group(1).lower() == "today" else 1 if m.group(1).lower() == "yesterday" \
                else int(m.group(2))
            from datetime import timedelta
            return (datetime.utcnow().date() - timedelta(days=days)).isoformat()
    except (ValueError, OverflowError, OSError):
        pass
    return ""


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
                        "greenhouse", description=_desc(j.get("content")),
                        posted=_date(j.get("first_published")))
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
                                         j.get("additionalPlain")),
                       posted=_date(j.get("createdAt"))))
    return out


def ats_ashby(f, t, extra):
    d = f.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{t}")
    if not isinstance(d, dict) or "jobs" not in d:
        return None
    out = []
    for j in d["jobs"]:
        loc = j.get("location") or ""
        more = [x.get("location") if isinstance(x, dict) else str(x)
                for x in (j.get("secondaryLocations") or [])]
        loc = "; ".join(x for x in [loc, *more] if x)   # e.g. "United Kingdom; Spain; Poland"
        if j.get("isRemote") and "remote" not in loc.lower():
            loc = _loc(loc, "Remote")
        out.append(Job("", clean(j.get("title")), j.get("jobUrl") or j.get("applyUrl") or "",
                       loc, clean(j.get("department") or j.get("team")), "ashby",
                       description=_desc(j.get("descriptionPlain") or j.get("descriptionHtml")),
                       posted=_date(j.get("publishedAt") or j.get("publishedDate"))))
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
                       posted=_date(j.get("published_on") or j.get("created_at")),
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
                description=_desc(j.get("description"), j.get("requirements")),
                posted=_date(j.get("published_at") or j.get("created_at"))) for j in d["offers"]]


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
                           description=_desc(*texts), posted=_date(p.findtext("createdAt"))))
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
                           posted=_date(j.get("releasedDate")),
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
                       description=_desc(j.get("description")),
                       posted=_date(j.get("published_date") or j.get("creation_date"))))
    return out


def ats_workday(f, t, extra):
    wd, site = extra.split("/", 1)
    host = f"https://{t}.{wd}.myworkdayjobs.com"
    api = f"{host}/wday/cxs/{t}/{site}/jobs"
    first = f.post_json(api, {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""})
    if not isinstance(first, dict):
        # Some tenants want the session cookie and CSRF token the board page sets first.
        f.request("GET", f"{host}/{site}")
        tok = f.session.cookies.get("CALYPSO_CSRF_TOKEN")
        if tok:
            f._local.extra_headers = {"X-Calypso-Csrf-Token": tok}
        first = f.post_json(api, {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""})
        if not isinstance(first, dict):
            f._local.extra_headers = {}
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
                               posted=_date(j.get("postedOn")),
                               desc_url=f"{host}/wday/cxs/{t}/{site}{path}"))
            if len(posts) < 20:
                break
    # Pad the count so the status sheet shows the board's real size.
    total = int(first.get("total") or 0)
    out.extend(Job("", "", "", "", "", "workday-uncounted") for _ in range(max(0, total - len(out))))
    return out


def ats_talentclue(f, t, extra):
    """TalentClue job widget (e.g. Decathlon Spain): the widget's own JSON feed."""
    import base64
    out, seen = [], set()
    for page in range(1, 80):
        q = {"op": page, "position": [], "cdef": "362", "subs": "1", "lang": "es", "industry": [],
             "department": [], "contract": False, "countries": None, "provinces": [],
             "includeOnlyClosedJobs": False, "closedJobsOfTheLastMonths": "12",
             "showArchivedJobs": False}
        b64 = base64.b64encode(json.dumps(q, separators=(",", ":")).encode()).decode()
        r = f.request("POST", f"https://api.talentclue.com/jswidget-ajax/jswidget/jobs/{t}/{b64}",
                      headers={"Accept": "application/json"})
        try:
            d = r.json() if r is not None and r.ok else None
        except ValueError:
            d = None
        jobs = (d or {}).get("jobs") if isinstance(d, dict) else None
        if not isinstance(jobs, dict) or not jobs:
            break
        new = [k for k in jobs if k not in seen]
        if not new:
            break
        for k in new:
            seen.add(k)
            j = jobs[k]
            if str(j.get("is_archived")) == "1":
                continue
            posted = ""
            if j.get("post_date_timestamp"):
                posted = _date(int(j["post_date_timestamp"]) * 1000)
            out.append(Job("", clean(j.get("title")), j.get("url") or "",
                           _loc(j.get("city"), j.get("province_label"), j.get("country_label"),
                                "Remote" if "remot" in str(j.get("work_modality", "")).lower() else ""),
                           clean(j.get("department") or j.get("discipline_label")), "talentclue",
                           posted=posted))
    return out if seen else None


def ats_pinpoint(f, t, extra):
    d = f.get_json(f"https://{t}.pinpointhq.com/postings.json")
    items = d.get("data") if isinstance(d, dict) else None
    if not isinstance(items, list):
        return None
    out = []
    for j in items:
        loc = j.get("location") or {}
        place = loc.get("name") or _loc(loc.get("city"), loc.get("province"), loc.get("country")) \
            if isinstance(loc, dict) else str(loc)
        if str(j.get("workplace_type") or "").lower() == "remote" and "remote" not in place.lower():
            place = _loc(place, "Remote")
        dept = j.get("department") or {}
        out.append(Job("", clean(j.get("title")), j.get("url") or "", place,
                       clean(dept.get("name") if isinstance(dept, dict) else dept), "pinpoint",
                       description=_desc(j.get("description"), j.get("key_responsibilities"),
                                         j.get("skills_knowledge_expertise")),
                       posted=_date(j.get("published_at") or j.get("created_at"))))
    return out


# --------------------------------------------------------------------------- public job feeds
# Remote-job sites that publish their listings openly for tools like this one. Each job keeps
# its employer's name, marked "via <site>".
def _feed_job(company, site, title, url, loc, posted, desc="", dept=""):
    loc = clean(loc) or "Remote"
    if "remote" not in loc.lower():
        loc = _loc(loc, "Remote")
    return Job(f"{clean(company)} · via {site}", clean(title), url or "", loc, clean(dept),
               f"feed-{site.lower().replace(' ', '')}", description=_desc(desc), posted=posted)


def _rfc822(v) -> str:
    from email.utils import parsedate_to_datetime
    try:
        return parsedate_to_datetime(v).date().isoformat()
    except (TypeError, ValueError, IndexError):
        return _date(v)


def feed_remotive(f):
    d = f.get_json("https://remotive.com/api/remote-jobs?category=design")
    if not isinstance(d, dict) or "jobs" not in d:
        return None
    return [_feed_job(j.get("company_name"), "Remotive", j.get("title"), j.get("url"),
                      j.get("candidate_required_location"), _date(j.get("publication_date")),
                      j.get("description"), j.get("category")) for j in d["jobs"]]


def feed_remoteok(f):
    d = f.get_json("https://remoteok.com/api")
    if not isinstance(d, list):
        return None
    return [_feed_job(j.get("company"), "RemoteOK", j.get("position"), j.get("url"),
                      j.get("location"), _date(j.get("date") or j.get("epoch")), j.get("description"))
            for j in d if isinstance(j, dict) and j.get("position")]


def feed_himalayas(f):
    out = []
    for page in range(0, 60):
        d = f.get_json(f"https://himalayas.app/jobs/api?limit=20&offset={page * 20}")
        jobs = d.get("jobs") if isinstance(d, dict) else None
        if not jobs:
            break
        for j in jobs:
            locs = j.get("locationRestrictions") or []
            loc = ", ".join(x if isinstance(x, str) else str(x.get("name", "")) for x in locs) or "Anywhere"
            out.append(_feed_job(j.get("companyName"), "Himalayas", j.get("title"),
                                 j.get("applicationLink") or j.get("guid"), loc,
                                 _date(j.get("pubDate")), j.get("description") or j.get("excerpt")))
    return out or None


def feed_workingnomads(f):
    d = f.get_json("https://www.workingnomads.com/api/exposed_jobs/")
    if not isinstance(d, list):
        return None
    return [_feed_job(j.get("company_name"), "Working Nomads", j.get("title"), j.get("url"),
                      j.get("location"), _date(j.get("pub_date")), j.get("description"),
                      j.get("category_name")) for j in d if isinstance(j, dict)]


def feed_jobicy(f):
    out = []
    for tag in ("designer", "design"):
        d = f.get_json(f"https://jobicy.com/api/v2/remote-jobs?count=100&tag={tag}")
        for j in (d or {}).get("jobs") or [] if isinstance(d, dict) else []:
            out.append(_feed_job(j.get("companyName"), "Jobicy", j.get("jobTitle"), j.get("url"),
                                 j.get("jobGeo"), _date(j.get("pubDate")),
                                 j.get("jobDescription") or j.get("jobExcerpt")))
    return out or None


def feed_weworkremotely(f):
    import xml.etree.ElementTree as ET
    out = []
    for cat in ("remote-design-jobs", "remote-sales-and-marketing-jobs"):
        txt = f.get_text(f"https://weworkremotely.com/categories/{cat}.rss")
        if not txt:
            continue
        try:
            root = ET.fromstring(txt.encode("utf-8") if isinstance(txt, str) else txt)
        except ET.ParseError:
            continue
        for it in root.iter("item"):
            title = it.findtext("title") or ""
            company, _, role = title.partition(":")
            if not role:
                company, role = "", title
            out.append(_feed_job(company, "We Work Remotely", role, it.findtext("link"),
                                 it.findtext("region") or "Anywhere", _rfc822(it.findtext("pubDate")),
                                 it.findtext("description")))
    return out or None


def feed_arbeitnow(f):
    out = []
    for page in range(1, 6):
        d = f.get_json(f"https://www.arbeitnow.com/api/job-board-api?page={page}")
        jobs = d.get("data") if isinstance(d, dict) else None
        if not jobs:
            break
        for j in jobs:
            if not j.get("remote"):
                continue
            out.append(_feed_job(j.get("company_name"), "Arbeitnow", j.get("title"), j.get("url"),
                                 j.get("location"), _date(j.get("created_at")), j.get("description")))
    return out or None


FEEDS = {"remotive": feed_remotive, "remoteok": feed_remoteok, "himalayas": feed_himalayas,
         "workingnomads": feed_workingnomads, "jobicy": feed_jobicy,
         "weworkremotely": feed_weworkremotely, "arbeitnow": feed_arbeitnow}


def ats_feed(f, t, extra):
    fn = FEEDS.get(t)
    return fn(f) if fn else None


ATS_HANDLERS = {
    "greenhouse": ats_greenhouse, "lever": ats_lever, "ashby": ats_ashby,
    "workable": ats_workable, "recruitee": ats_recruitee, "personio": ats_personio,
    "smartrecruiters": ats_smartrecruiters, "bamboohr": ats_bamboohr, "breezy": ats_breezy,
    "workday": ats_workday, "pinpoint": ats_pinpoint, "talentclue": ats_talentclue,
    "feed": ats_feed,
}


# --------------------------------------------------------------------------- ATS probing
_LEGAL_RE = re.compile(r"\b(?:inc|ltd|llc|gmbh|sl|slu|sa|bv|ag|plc|group|grupo|technologies|"
                       r"technology|tech|labs?|hq|the|formerly|spain|espana|global)\b")


def _unaccent(s: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def _norm_name(s: str) -> str:
    s = _unaccent(re.sub(r"\(.*?\)", " ", s or "")).lower()
    return re.sub(r"[^a-z0-9]+", "", _LEGAL_RE.sub(" ", s))


def names_match(board_name: str, company: str) -> bool:
    """Board "Datadog, Inc." matches "Datadog"; board "Docplanner" matches our
    "Docplanner / Doctoralia"; board "Beta Pharmaceuticals" does NOT match "Beta"."""
    nb, nc = _norm_name(board_name), _norm_name(company)
    if not nb or not nc:
        return False
    return nb == nc or (len(nb) >= 4 and nc.startswith(nb))


def token_matches(token: str, company: str, root: str) -> bool:
    t = _norm_name(token)
    if not t or len(t) < 3:
        return False
    c, r = _norm_name(company), _norm_name(root.split(".")[0])
    return any(x and len(x) >= 3 and (t.startswith(x) or x.startswith(t)) for x in (c, r))


def slug_candidates(name: str, website: str) -> tuple[str, list[str]]:
    """(domain label, slugs to try): feverup.com + "Fever" -> feverup, fever."""
    root = site_root(urlparse(website).hostname).split(".")[0]
    words = re.findall(r"[a-z0-9]+", _unaccent(re.sub(r"\(.*?\)", " ", name)).lower())
    cands = [root, "".join(words), "-".join(words)]
    return root, [c for c in dict.fromkeys(cands) if len(c) >= 3]


def probe_ats(f: "Fetcher", name: str, website: str) -> list[tuple[str, str, str]]:
    """Ask job-board systems directly whether this company has a board with open jobs.
    A board counts if its company name matches ours or its web address (Fever's board is
    named after feverup.com), or - for systems that don't say whose board it is - if the
    slug is the company's own domain name."""
    root, slugs = slug_candidates(name, website)
    own = lambda slug: slug == root or (slug == _norm_name(name) and len(slug) >= 5)
    ours = lambda board_name: names_match(board_name, name) or _norm_name(board_name) == _norm_name(root)
    for slug in slugs:   # Greenhouse has a US and an EU site (Fever: job-boards.eu.greenhouse.io/feverup)
        for host, extra in (("boards-api.greenhouse.io", ""), ("boards-api.eu.greenhouse.io", "eu")):
            d = f.probe(f"https://{host}/v1/boards/{slug}")
            if isinstance(d, dict) and d.get("name") and (ours(d["name"]) or own(slug)):
                jobs = f.probe(f"https://{host}/v1/boards/{slug}/jobs")
                if isinstance(jobs, dict) and jobs.get("jobs"):
                    return [("greenhouse", slug, extra)]
    for slug in slugs:
        d = f.probe(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
        if isinstance(d, dict) and d.get("jobs") and d.get("name") and (ours(d["name"]) or own(slug)):
            return [("workable", slug, "")]
    for slug in slugs:
        d = f.probe(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=5")
        if isinstance(d, dict) and d.get("content"):
            cname = ((d["content"][0].get("company") or {}).get("name") or "")
            if ours(cname):
                return [("smartrecruiters", slug, "")]
    for slug in [x for x in slugs if own(x)]:
        for api, extra in (("https://api.lever.co", ""), ("https://api.eu.lever.co", "eu")):
            d = f.probe(f"{api}/v0/postings/{slug}?mode=json&limit=1")
            if isinstance(d, list) and d:
                return [("lever", slug, extra)]
        d = f.probe(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
        if isinstance(d, dict) and d.get("jobs"):
            return [("ashby", slug, "")]
        d = f.probe(f"https://{slug}.recruitee.com/api/offers/")
        if isinstance(d, dict) and d.get("offers"):
            return [("recruitee", slug, "")]
        for tld in ("de", "com"):
            d = f.probe(f"https://{slug}.jobs.personio.{tld}/xml?language=en")
            if isinstance(d, str) and "<position" in d:
                return [("personio", slug, tld)]
        d = f.probe(f"https://{slug}.teamtailor.com/jobs")
        if isinstance(d, str) and "/jobs/" in d and "teamtailor" in d.lower():
            return [("teamtailor", slug, "")]
        d = f.probe(f"https://{slug}.factorialhr.com/")
        if isinstance(d, str) and "factorial" in d.lower() and ("job_posting" in d or "/job_posting" in d
                                                                or "vacancies" in d.lower()):
            return [("factorial", slug, "")]
    return []


class AtsCache:
    """Remembers which job board each company uses (state/ats_cache.json), so boards are
    only looked up once; companies with no board found are re-checked weekly."""

    def __init__(self, path: str | None, save_path: str | None = None):
        self.path = Path(path) if path else None
        self.save_path = Path(save_path) if save_path else self.path
        self.lock = threading.Lock()
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8")) if self.path else {}
        except (OSError, ValueError):
            self.data = {}

    def get(self, website: str):
        with self.lock:
            e = self.data.get(norm_url(website))
        if not e:
            return None
        if e.get("hits"):
            return [tuple(h) for h in e["hits"]]
        try:
            age = (datetime.now() - datetime.fromisoformat(e.get("checked", ""))).days
        except ValueError:
            return None
        return [] if age < 7 else None

    def put(self, website: str, hits):
        with self.lock:
            self.data[norm_url(website)] = {"hits": [list(h) for h in hits],
                                            "checked": datetime.now().date().isoformat()}

    def save(self):
        if self.save_path:
            self.save_path.parent.mkdir(parents=True, exist_ok=True)
            with self.lock:
                self.save_path.write_text(json.dumps(self.data, indent=1, sort_keys=True), encoding="utf-8")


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
                               description=_desc(o.get("description")),
                               posted=_date(o.get("datePosted"))))
    return out


CLOSED_RE = re.compile(
    r"applications?\s+(?:are\s+)?closed|no\s+longer\s+(?:accepting|available|open)|"
    r"(?:job|position|posting|vacancy)\s+(?:is\s+)?(?:closed|expired|no\s+longer)|"
    r"this\s+job\s+(?:has\s+)?expired|oferta\s+(?:cerrada|caducada|finalizada)|"
    r"ya\s+no\s+(?:est[aá]\s+disponible|acepta)", re.I)


_GENERIC_TITLE_RE = re.compile(r"^\s*(?:jobs?|careers?|open\s+(?:positions|roles)|join\s+us)\b|\bjobs\s+at\b", re.I)


def _next_data_job(soup) -> dict:
    """Job fields from a Next.js page's embedded data (title, location), if any."""
    tag = soup.find("script", id="__NEXT_DATA__")
    if not tag:
        return {}
    try:
        data = json.loads(tag.string or tag.get_text() or "")
    except (ValueError, TypeError):
        return {}
    for o in _walk(data):
        title = o.get("jobTitle") or (o.get("title") if ("officeLocations" in o or "location" in o) else None)
        if isinstance(title, str) and title.strip():
            locs = o.get("officeLocations") or o.get("locations") or o.get("location") or []
            if isinstance(locs, list):
                loc = ", ".join((x.get("title") or x.get("name") or "") if isinstance(x, dict) else str(x)
                                for x in locs)
            else:
                loc = str(locs.get("name", "")) if isinstance(locs, dict) else str(locs)
            remote = o.get("availableAsRemoteInDefaultCountries") or o.get("isRemote")
            return {"title": clean(title), "location": _loc(loc, "Remote" if remote else "")}
    return {}


def saved_link_job(f: "Fetcher", url: str, title: str = "", company: str = "",
                   location: str = "") -> "Job | None":
    """A job link saved by hand (e.g. found on LinkedIn): kept while the ad is still open.
    Title, company and location can be given in saved_jobs.csv; otherwise read from the page."""
    res = f.get_html(url, check_robots=False)
    if res is None:
        if not title:
            return None
        # The site blocks automated visits: keep the role as saved, marked as not re-checked.
        return Job(company or site_root(urlparse(url).hostname or "").split(".")[0].title(), title,
                   re.sub(r"[?&]utm_[^&]*", "", url).rstrip("?&"), location,
                   "saved by hand - site can't be re-checked automatically", "saved-link")
    final, html = res
    soup = BeautifulSoup(html, PARSER)
    host = urlparse(final).hostname or ""
    page_title = clean(soup.title.get_text(" ")) if soup.title else ""
    site = soup.find("meta", property="og:site_name")
    if not company:
        if site and site.get("content"):
            company = clean(site.get("content"))
        else:
            m = re.search(r"\bjobs?\s+at\s+(.+)$|[|\-–]\s*([^|\-–]+)$", page_title, re.I)
            company = clean((m.group(1) or m.group(2)) if m else "") or \
                site_root(host).split(".")[0].replace("-", " ").title()
    found = jsonld_jobs(soup, final, company)
    nd = _next_data_job(soup)
    og = soup.find("meta", property="og:title")
    h1 = clean(soup.h1.get_text(" ")) if soup.h1 else ""
    for t in soup(["script", "style", "noscript", "template", "nav", "footer"]):
        t.decompose()
    text = clean(soup.get_text(" "))
    if CLOSED_RE.search(text[:6000]):
        return None
    if found:
        j = found[0]
    else:
        candidates = [nd.get("title", ""), h1, clean(og.get("content")) if og else "",
                      page_title.split(" | ")[0]]
        best = next((c for c in candidates if c and not _GENERIC_TITLE_RE.search(c)), "")
        j = Job(company, best or "Saved job (open the link)", final, nd.get("location", ""), "",
                "saved-link", description=text[:6000])
    if title:
        j.title = title
    if location:
        j.location = location
    j.company = company or j.company
    j.url = re.sub(r"[?&]utm_[^&]*", "", url).rstrip("?&")
    j.source = "saved-link"
    j.language = detect_language(j.description, j.title)
    return j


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


_TRAILING_UI_RE = re.compile(
    r"\s*(?:learn\s+more|read\s+more|apply(?:\s+now)?|view\s+(?:job|role|position)|see\s+more|"
    r"more\s+info|ver\s+(?:oferta|m[aá]s)|saber\s+m[aá]s|m[aá]s\s+info)\s*[→›>»]*\s*$", re.I)


def _best_title(a, text: str) -> str:
    return _TRAILING_UI_RE.sub("", _best_title_raw(a, text)).strip()


def _best_title_raw(a, text: str) -> str:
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
    """Design jobs from links on a careers page. Mutates soup (strips nav/footer).
    A link counts only if its text names a role (e.g. "Brand Designer"); each one is later
    opened to check it is a real job ad. Returns (number of job-like links, design jobs)."""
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
        if p.path.rstrip("/") == page_path or BARE_CATEGORY_RE.match(title):
            continue
        if is_design_title(title):
            jobs.append(Job(company, title, u, "", "", "html-link"))
    return n_joblike, jobs


def dedupe(jobs: list[Job]) -> list[Job]:
    jobs = sorted(jobs, key=lambda j: SOURCE_RANK.get(j.source, 0))
    feed_titles = [norm_title(j.title) for j in jobs if SOURCE_RANK.get(j.source, 0) == 0]
    jobs = [j for j in jobs if SOURCE_RANK.get(j.source, 0) == 0
            or not any(norm_title(j.title).startswith(t) for t in feed_titles if t)]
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
    def __init__(self, fetcher: Fetcher, max_pages=8, ats_cache: "AtsCache | None" = None):
        self.f = fetcher
        self.max_pages = max_pages
        self.cache = ats_cache or AtsCache(None)

    def add_probed_boards(self, ctx: Ctx, website: str):
        self._own_boards(ctx)
        if any(n in ATS_HANDLERS and (src in ("listed", "job-board lookup")
                                      or token_matches(t, ctx.company, ctx.root))
               for (n, t, _), src in ctx.ats.items()):
            return   # the site links to the company's own board: no lookup needed
        hits = self.cache.get(website)
        if hits is None:
            hits = probe_ats(self.f, ctx.company, website)
            self.cache.put(website, hits)
        for h in hits:
            ctx.ats.setdefault(tuple(h), "job-board lookup")

    def process_page(self, ctx: Ctx, html: str, url: str, depth: int) -> list[str]:
        for hit in detect_ats(html):
            ctx.ats.setdefault(hit, url)
        soup = BeautifulSoup(html, PARSER)
        # Only trust "no open jobs" once JavaScript has run: many job apps show that
        # placeholder until their list loads.
        if ctx.rendered and depth >= 1 and NO_OPENINGS_RE.search(soup.get_text(" ", strip=True)[:20000]):
            ctx.no_openings = True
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
        board = JOB_BOARDS.get(company)
        if board:   # the list says exactly where this company's jobs are
            hits = detect_ats(board)
            if hits:
                for h in hits:
                    ctx.ats.setdefault(h, "listed")
                return self.finish(ctx, st)
            website = board   # a careers page that isn't a known job board: start there
        res = self.f.get_html(website)
        if res is None:   # main site blocked: careers often live on their own host
            for alt in (f"https://careers.{ctx.root}/", f"https://jobs.{ctx.root}/",
                        f"https://empleo.{ctx.root}/", f"https://talent.{ctx.root}/",
                        f"https://join.{ctx.root}/"):
                res = self.f.get_html(alt)
                if res:
                    break
        if res is None:
            self.add_probed_boards(ctx, website)
            jobs, st = self.finish(ctx, st)
            if st.listings_seen == 0:
                st.note = "website blocked the crawler and no job board was found - check by hand"
            return jobs, st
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

        self.add_probed_boards(ctx, website)
        return self.finish(ctx, st)

    def _own_boards(self, ctx: Ctx):
        """Drop job-board links that belong to other companies (e.g. a site showing
        customers' boards as examples). Boards found via the list or lookup are kept."""
        mine = {h: src for h, src in ctx.ats.items() if src in ("listed", "job-board lookup")
                or token_matches(h[1], ctx.company, ctx.root)}
        if not mine:   # no name match: trust only boards linked from its careers pages
            mine = {h: src for h, src in ctx.ats.items() if src in ctx.careers_pages}
        ctx.ats = mine

    def finish(self, ctx: Ctx, st: Status) -> tuple[list[Job], Status]:
        self._own_boards(ctx)
        for name, token, extra in list(ctx.ats)[:4]:
            handler = ATS_HANDLERS.get(name)
            jobs = handler(self.f, token, extra) if handler else None
            if jobs is not None:
                ctx.ats_jobs += jobs
                ctx.feed_ok = True
                continue
            if handler and ctx.ats.get((name, token, extra)) == "job-board lookup":
                continue   # a looked-up feed that failed: don't fall back to guessing pages
            b = board_url(name, token, extra)
            if b:  # no feed (or feed failed): read the hosted job board as HTML
                self._visit(ctx, b, 2, check_robots=True)
        for j in ctx.ats_jobs:
            j.company = j.company or ctx.company   # job feeds already name the employer
        feed = [j for j in ctx.ats_jobs + [j for j in ctx.page_jobs if j.source == "schema.org"]
                if j.title and is_design_title(j.title)]
        html_found = [j for j in ctx.page_jobs if j.source.startswith("html")]
        jobs = dedupe(feed + html_found)

        st.careers_pages = " | ".join(dict.fromkeys(ctx.careers_pages))
        st.ats = ", ".join(dict.fromkeys(f"{n}:{t}" for n, t, _ in ctx.ats))
        if ctx.ats_jobs:
            st.note = ""
        st.listings_seen = len(ctx.ats_jobs) + ctx.schema_count + ctx.joblike_links
        st.design_jobs = len(jobs)
        if ctx.feed_ok or ctx.schema_count or ctx.joblike_links or ctx.no_openings:
            st.note = ""   # listings were read (or the page says there are none right now)
        elif not ctx.careers_pages and not ctx.ats:
            st.note = NO_PAGE_NOTE
        else:
            st.note = "careers page found, but its listings could not be read - check by hand"
        return jobs, st


# --------------------------------------------------------------------------- JS rendering
def render_pass(crawler: Crawler, items, results, log, budget_minutes: float = 25.0, browsers: int = 4):
    """Second pass with headless browsers for companies whose listings we couldn't read.
    Several browsers work in parallel; ~20 s per page, at most 2 pages per company, and a
    total time budget so a run always finishes."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log("! --render needs Playwright: pip install playwright && playwright install chromium")
        return
    import queue
    todo = queue.Queue()
    items = [(n, JOB_BOARDS.get(n) or w) for n, w in items if results[n][1].note]
    for it in items:
        todo.put(it)
    deadline = time.monotonic() + budget_minutes * 60
    lock = threading.Lock()
    log(f"Rendering {len(items)} sites with {browsers} browsers (budget {budget_minutes:.0f} min)...")

    def worker():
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
                try:
                    page.wait_for_load_state("networkidle", timeout=6000)
                except Exception:
                    pass
                try:
                    return page.url, page.content()
                except Exception:
                    return None

            while time.monotonic() < deadline:
                try:
                    name, website = todo.get_nowait()
                except queue.Empty:
                    break
                with lock:
                    jobs, st = results[name]
                ctx = Ctx(name, site_root(urlparse(website).hostname), rendered=True)
                targets = [u for u in st.careers_pages.split(" | ") if u]
                try:
                    if not targets:
                        r = render(website)
                        if r:
                            ctx.root = site_root(urlparse(r[0]).hostname)
                            fp = urlparse(r[0])
                            if CAREER_LINK_RE.search(f"{(fp.hostname or '').split('.')[0]} {fp.path}"):
                                ctx.careers_pages.append(r[0])
                                crawler.process_page(ctx, r[1], r[0], 1)
                            else:
                                targets = crawler.process_page(ctx, r[1], r[0], 0) \
                                    or [urljoin(r[0], "/careers")]
                    for u in targets[:2]:
                        r = render(u)
                        if r:
                            ctx.careers_pages.append(r[0])
                            crawler.process_page(ctx, r[1], r[0], 1)
                    new_jobs, new_st = crawler.finish(ctx, Status(name, website))
                except Exception as ex:
                    log(f"  render {name}: skipped ({type(ex).__name__})")
                    continue
                if new_st.listings_seen > st.listings_seen or len(new_jobs) > len(jobs) \
                        or not new_st.note:
                    if new_st.note:
                        new_st.note += " (rendered)"
                    with lock:
                        results[name] = (dedupe(jobs + new_jobs), new_st)
                    log(f"  render {name}: {new_st.listings_seen} listings, {len(new_jobs)} design")
            try:
                browser.close()
            except Exception:
                pass

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, browsers))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=budget_minutes * 60 + 120)
    if not todo.empty():
        log(f"  render budget used up; {todo.qsize()} sites left for 'check by hand'")


# --------------------------------------------------------------------------- I/O
JOB_BOARDS: dict[str, str] = {}   # company name -> job board / careers URL from the list


def read_companies(path: str) -> list[tuple[str, str]]:
    """Reads name,website[,...] lines. If the header has a "job_board" column, its value
    (e.g. https://job-boards.eu.greenhouse.io/feverup) is used instead of searching."""
    out = []
    board_col = None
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
            low = [x.lower() for x in parts]
            board_col = low.index("job_board") if "job_board" in low else None
            continue  # header row
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        if not name:
            name = site_root(urlparse(url).hostname).split(".")[0].replace("-", " ").title()
        if board_col is not None and len(parts) > board_col \
                and parts[board_col].startswith(("http", "feed:")):
            JOB_BOARDS[name] = parts[board_col]
        out.append((name, url))
    return list(dict.fromkeys(out))


_JOB_FIELDS = [f for f in Job.__dataclass_fields__ if f not in ("description", "desc_url")]


def save_batch(path: str, companies, results):
    data = {"companies": companies,
            "results": {n: {"jobs": [{f: getattr(j, f) for f in _JOB_FIELDS} for j in results[n][0]],
                            "status": asdict(results[n][1])} for n, _ in companies}}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def load_batches(paths, ats_cache_path=None):
    """Read batch results (and the job-board findings saved next to them) back together."""
    companies, results, cache = [], {}, {}
    if ats_cache_path:
        try:
            cache = json.loads(Path(ats_cache_path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cache = {}
    for p in sorted(paths):
        if p.endswith(".cache.json"):
            continue
        try:
            d = json.loads(Path(p).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for n, u in d["companies"]:
            r = d["results"][n]
            companies.append((n, u))
            results[n] = ([Job(**j) for j in r["jobs"]], Status(**r["status"]))
        try:
            cache.update(json.loads(Path(p[:-5] + ".cache.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    if ats_cache_path:
        Path(ats_cache_path).parent.mkdir(parents=True, exist_ok=True)
        Path(ats_cache_path).write_text(json.dumps(cache, indent=1, sort_keys=True), encoding="utf-8")
    companies.sort(key=lambda c: c[0].lower())
    return companies, results


def job_key(j: Job) -> str:
    return f"{j.company}|{norm_title(j.title)}|{norm_url(j.url) if j.url else ''}"


def _pretty_date(iso: str) -> str:
    try:
        d = datetime.fromisoformat(iso[:10])
    except ValueError:
        return iso
    return f"{d.day} {d:%b}" + ("" if d.year == datetime.now().year else f" {d.year}")


def write_report(path: Path, rows, statuses, started, title="Design vacancies", back_link=None):
    e = htmllib.escape
    new = sum(1 for r in rows if r["new"])
    cards = []
    n_old = sum(1 for r in rows if r.get("older"))
    for i, r in enumerate(rows):
        if r.get("older") and (i == 0 or not rows[i - 1].get("older")):
            cards.append(f'<h2 class="olderh">Still open, posted over 6 weeks ago ({n_old})</h2>'
                         '<p class="sub">Listed on the company\'s job board today, so still open, '
                         'but first published more than 45 days ago.</p>')
        lvl = r.get("level", "") or "unstated"
        lvl_label = "Level not stated" if lvl == "unstated" else lvl.capitalize()
        meta = " · ".join(x for x in (lvl_label, r["location"], r["department"]) if x)
        since = r["first_seen"][:10]
        when = f"Posted {_pretty_date(r['posted'])}" if r.get("posted") else ""
        search = e(" ".join([r["company"], r["title"], r.get("level", ""), r["location"],
                             r["department"]]).lower())
        cards.append(
            f'<a class="job{" new" if r["new"] else ""}" data-new="{1 if r["new"] else 0}" data-s="{search}" '
            f'data-level="{e(lvl)}" data-older="{1 if r.get("older") else 0}" '
            f'href="{e(r["url"])}" target="_blank" rel="noopener">'
            f'<div class="top"><span class="co">{e(r["company"])}</span>'
            f'<span class=right>{"<span class=badge>NEW</span> " if r["new"] else ""}'
            f'{f"<span class=since>{e(when)}</span>" if when else ""}'
            f'<button class="rm" type="button" aria-label="Remove this role" title="Remove">✕</button></span></div>'
            f'<div class="title">{e(r["title"])}</div><div class="meta">{e(meta)}</div></a>')
    manual = [s for s in statuses if s.note and s.note != NO_PAGE_NOTE]
    no_page = [s for s in statuses if s.note == NO_PAGE_NOTE]

    def items(lst, with_note=True):
        return "".join(
            f'<li><a href="{e((s.careers_pages.split(" | ")[0] if s.careers_pages else s.website))}" '
            f'target="_blank" rel="noopener">{e(s.company)}</a>'
            f'{f" <span>{e(s.note)}</span>" if with_note else ""}</li>' for s in lst)
    manual_rows = items(manual)
    no_page_rows = items(no_page, with_note=False)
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
.since{{font-size:12px;color:#78716c;white-space:nowrap}} .right{{display:flex;gap:6px;align-items:center}}
.title{{font-size:17px;font-weight:600;margin:4px 0 2px}} .meta{{font-size:13px;color:#78716c}}
h2{{font-size:18px;margin-top:32px}} ul{{padding-left:18px}} li{{margin:8px 0}} li span{{color:#78716c;font-size:13px}}
#none{{color:#78716c;display:none}}
.chips{{display:flex;gap:6px;overflow-x:auto;padding:2px 0 6px;-webkit-overflow-scrolling:touch}}
.chips button{{font-size:13px;padding:6px 11px;border:1px solid #d6d3d1;border-radius:99px;background:#fff;color:#44403c;white-space:nowrap}}
.chips button.on{{background:#1c1917;color:#fff;border-color:#1c1917}}
.rm{{font-size:13px;line-height:1;padding:6px 8px;margin:-6px -8px -6px 0;border:0;background:none;color:#a8a29e;cursor:pointer}}
.rm:hover{{color:#b91c1c}}
</style></head><body>
{back}
<h1>{e(title)}</h1>
<div class="sub">{len(rows)} roles at {len({r['company'] for r in rows})} companies · {new} new · {len(statuses)} sites checked · updated {started:%d %b %Y %H:%M}</div>
<div class="bar"><input id="q" type="search" placeholder="Filter: senior, madrid, ux…" autocomplete="off">
<button id="nw" type="button">New only</button></div>
<div class="chips" id="lv"><button class="on" data-l="">All levels</button><button data-l="senior">Senior</button>
<button data-l="mid">Mid</button><button data-l="unstated">Not stated</button><button data-l="founding">Founding</button></div>
<div id="list">{''.join(cards) or '<p>No design roles found this run.</p>'}</div>
<p id="none">No roles match.</p>
<h2>Worth checking by hand ({len(manual)})</h2>
<p class="sub">Sites where the crawler couldn't read the listings. Tap to open their careers page.</p>
<ul>{manual_rows or '<li>None</li>'}</ul>
<h2>No careers page online ({len(no_page)})</h2>
<p class="sub">Their websites have no jobs page or job board. Mostly small studios and startups that hire by email or LinkedIn. Tap to open their site.</p>
<ul>{no_page_rows or '<li>None</li>'}</ul>
<script>
const q=document.getElementById('q'),nw=document.getElementById('nw'),jobs=[...document.querySelectorAll('.job')];
let onlyNew=false,level='';
document.querySelectorAll('#lv button').forEach(b=>b.addEventListener('click',()=>{{
 document.querySelectorAll('#lv button').forEach(x=>x.classList.remove('on'));b.classList.add('on');level=b.dataset.l;apply();}}));
function apply(){{const t=q.value.trim().toLowerCase().split(/\\s+/).filter(Boolean);let n=0;
 for(const j of jobs){{const ok=(!onlyNew||j.dataset.new==='1')&&(!level||j.dataset.level===level)&&t.every(w=>j.dataset.s.includes(w));j.style.display=ok?'':'none';if(ok)n++;}}
 document.getElementById('none').style.display=(jobs.length&&!n)?'block':'none';
 const oh=[...document.querySelectorAll('.olderh, .olderh + .sub')],anyOld=jobs.some(j=>j.dataset.older==='1'&&j.style.display!=='none');
 oh.forEach(x=>x.style.display=anyOld?'':'none');}}
q.addEventListener('input',apply);
// Remove: hides the role here at once, then opens a short GitHub form. Tap "Create" there and the
// crawler adds the link to hidden_jobs.csv, so the role never comes back (on any device).
const HK='removedJobs';let removed=[];try{{removed=JSON.parse(localStorage.getItem(HK)||'[]')}}catch(_){{}}
function drop(j){{j.remove();const i=jobs.indexOf(j);if(i>=0)jobs.splice(i,1);}}
jobs.filter(j=>removed.includes(j.getAttribute('href'))).forEach(drop);
document.querySelectorAll('.rm').forEach(b=>b.addEventListener('click',ev=>{{
 ev.preventDefault();ev.stopPropagation();const j=b.closest('.job'),u=j.getAttribute('href');
 const what=j.querySelector('.title').textContent+' · '+j.querySelector('.co').textContent;
 if(!confirm('Remove "'+what+'" from the page for good?\\n\\nGitHub opens next: tap "Create" there to save it.'))return;
 removed.push(u);try{{localStorage.setItem(HK,JSON.stringify(removed.slice(-500)))}}catch(_){{}}
 drop(j);apply();
 const owner=location.hostname.split('.')[0],repo=location.pathname.split('/').filter(Boolean)[0]||'design-jobs';
 const url='https://github.com/'+owner+'/'+repo+'/issues/new?title='+encodeURIComponent('Remove job: '+u)+
  '&body='+encodeURIComponent(what+'\\n\\nTap "Create" to remove this role from the page for good.');
 window.open(url,'_blank','noopener');}}));
apply();
nw.addEventListener('click',()=>{{onlyNew=!onlyNew;nw.classList.toggle('on',onlyNew);apply();}});
</script>
</body></html>""", encoding="utf-8")


# --------------------------------------------------------------------------- main
def main(argv=None):
    global DESIGN_RE, ROLE_RE, EXCLUDE_RE
    ap = argparse.ArgumentParser(description="Crawl company websites for open design vacancies.")
    ap.add_argument("companies", nargs="?", help="text/CSV file: one website per line, or name,website")
    ap.add_argument("--shard", help="crawl only batch K of N, e.g. 3/9 (for running many batches in parallel)")
    ap.add_argument("--raw-out", help="save this batch's results here (JSON) instead of writing the report")
    ap.add_argument("--merge", nargs="+", help="build the report from these batch result files")
    ap.add_argument("-o", "--out", default="results", help="output folder (default: results)")
    ap.add_argument("--workers", type=int, default=8, help="companies crawled in parallel (default 8)")
    ap.add_argument("--max-pages", type=int, default=8, help="pages fetched per company site (default 8)")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests to one host")
    ap.add_argument("--timeout", type=float, default=15.0)
    ap.add_argument("--scope", choices=["spain", "eu-remote", "any"], default="any",
                    help="spain: only jobs in Madrid/Barcelona or remote within Spain; eu-remote: only "
                         "remote jobs open to someone in Spain (Spain/EU/Europe/EMEA/anywhere); "
                         "any: no location rule beyond --location")
    ap.add_argument("--ats-cache", help="file that remembers each company's job board between runs")
    ap.add_argument("--location", help='regex, e.g. "madrid|spain|remote"; jobs with no location are kept')
    ap.add_argument("--location-exclude",
                    help='regex; drop jobs whose location matches, e.g. "united states|canada|india"')
    ap.add_argument("--title", default="Design vacancies", help="heading of report.html")
    ap.add_argument("--back-link", help="optional link shown at the top of the report (e.g. ../)")
    ap.add_argument("--state", help="file that remembers jobs between runs (default: OUT/seen_jobs.json)")
    ap.add_argument("--tz", default="Europe/Madrid", help="time zone for dates in the report")
    ap.add_argument("--levels", default="mid,senior,founding",
                    help="seniority to keep, comma-separated from: intern, junior, mid, senior, lead, "
                         "head, or 'all' (default: mid,senior; titles with no level count as mid)")
    ap.add_argument("--languages", default="en",
                    help="keep only ads written in these languages, judged from the job description "
                         "(comma-separated codes: en, es, ca, de, fr, it, nl, pt; or 'all'). "
                         "Bilingual ads count for both; ads whose language can't be told are kept.")
    ap.add_argument("--hidden", metavar="CSV",
                    help="jobs you removed from the page (column: url). Never shown again")
    ap.add_argument("--saved", metavar="CSV",
                    help="job links you saved by hand (columns: url,list). Shown while still open")
    ap.add_argument("--max-age-days", type=int, default=45,
                    help="hide roles published more than this many days ago (default 45, about 1.5 months). "
                         "Undated roles from a company's live job board are kept (those boards only list "
                         "open jobs); undated roles found as website links are hidden.")
    ap.add_argument("--extra-keywords", help='regex alternatives to count as design, e.g. "visual|brand"')
    ap.add_argument("--exclude", help='regex alternatives to drop, e.g. "intern|junior"')
    ap.add_argument("--render-minutes", type=float, default=25.0,
                    help="time budget for the --render pass (default 25)")
    ap.add_argument("--browsers", type=int, default=4, help="browsers used in parallel by --render")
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

    if args.merge:
        companies = []
    else:
        if not args.companies:
            sys.exit("Give a company list file (or --merge batch files)")
        companies = read_companies(args.companies)
        if args.shard:
            k, n = (int(x) for x in args.shard.split("/"))
            companies = companies[k - 1::n]      # every n-th company: batches of equal size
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

    t0 = time.monotonic()
    if args.merge:
        companies, results = load_batches(args.merge, args.ats_cache)
        log(f"Merging {len([p for p in args.merge if not p.endswith('.cache.json')])} batches: {len(companies)} companies")
    else:
        cache = AtsCache(args.ats_cache, (args.raw_out[:-5] + ".cache.json") if args.raw_out else None)
        crawler = Crawler(Fetcher(args.delay, args.timeout, args.user_agent), args.max_pages, cache)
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
            render_pass(crawler, companies, results, log, args.render_minutes, args.browsers)

        cache.save()

        # Filters. Title first (role + seniority), then each remaining ad is opened once to confirm
        # it's a real job ad, find its location if the listing had none, and check its language.
        def location_ok(j):
            if not j.location:
                return True
            if loc_re and not (loc_re.search(j.location) or loc_re.search(j.title)):
                return False
            return not (loc_ex and loc_ex.search(j.location) and not EUROPE_HINT_RE.search(j.location))

        for name, _ in companies:
            jobs, st = results[name]
            results[name] = ([j for j in jobs if is_design_title(j.title)
                              and level_allowed(job_level(j.title), levels)
                              and (args.scope != "any" or location_ok(j))], st)
        todo = [j for name, _ in companies for j in results[name][0]]
        log(f"Reading {len(todo)} job ads (real ad? where? which language?)...")
        verdict: dict[int, str] = {}

        def check(j):
            try:
                text, loc, is_ad = fetch_details(crawler.f, j)
            except Exception:
                text, loc, is_ad = j.description, "", j.source != "html-link"
            j.description = text or ""
            if loc and not j.location:
                j.location = loc
            if not is_ad:
                verdict[id(j)] = "not a job ad"
                return
            if args.scope == "spain":
                where = location_in_spain(j.location, j.description)
            elif args.scope == "eu-remote":
                where = location_eu_remote(j.location, j.description)
            else:
                where = j.location
            if args.scope != "any" and not where:
                verdict[id(j)] = "location"
                return
            j.location = where or j.location
            j.language = detect_language(j.description, j.title)
            if languages and not language_allowed(j.language, languages):
                verdict[id(j)] = "language"
                return
            verdict[id(j)] = "ok"

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(check, todo))
        from collections import Counter
        log("  " + ", ".join(f"{k}: {v}" for k, v in Counter(verdict.values()).items()))
        for name, _ in companies:
            jobs, st = results[name]
            results[name] = ([j for j in jobs if verdict.get(id(j)) == "ok"], st)


        if args.raw_out:   # batch mode: save raw results for the merge step and stop here
            save_batch(args.raw_out, companies, results)
            log(f"\nBatch done in {int(time.monotonic() - t0)}s: "
                f"{sum(len(results[n][0]) for n, _ in companies)} design roles -> {args.raw_out}")
            return

    if args.saved and Path(args.saved).exists():
        want = {"spain": "spain", "eu-remote": "eu", "any": "any"}[args.scope]
        links = []
        for row in csv.DictReader(open(args.saved, encoding="utf-8-sig")):
            lst = (row.get("list") or "both").strip().lower()
            if (row.get("url") or "").startswith("http") and lst in ("both", "any", want):
                links.append(row)
        if links:
            log(f"Checking {len(links)} saved job links...")
            saved = [j for j in (saved_link_job(Fetcher(args.delay, args.timeout, args.user_agent), row["url"].strip(),
                                  (row.get("title") or "").strip(), (row.get("company") or "").strip(),
                                  (row.get("location") or "").strip()) for row in links) if j]
            st = Status("Saved links", args.saved, listings_seen=len(links), design_jobs=len(saved))
            companies = list(companies) + [("Saved links", args.saved)]
            results["Saved links"] = (saved, st)

    # state: what we've seen before
    state_path = Path(args.state) if args.state else out / "seen_jobs.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        seen = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    now = started.isoformat(timespec="seconds")
    from datetime import timedelta
    cutoff = (started - timedelta(days=args.max_age_days)).date().isoformat() if args.max_age_days else ""

    def on_live_board(j: Job) -> bool:   # listed in the company's job-board feed right now
        # (Remote-job sites keep ads for a while, so their roles need a recent date instead.)
        return SOURCE_RANK.get(j.source, 0) == 0 and not j.source.startswith("feed-")

    def older(j: Job) -> bool:
        return bool(cutoff and j.posted and j.posted < cutoff and on_live_board(j))

    def fresh(j: Job) -> bool:
        """Roles on a live job board are open now, whatever their age (older ones get their
        own section). Roles found as website links only count when dated in the window,
        since those pages can keep ads that have already closed."""
        if not cutoff or on_live_board(j):
            return True
        return bool(j.posted) and j.posted >= cutoff

    hidden = set()
    if getattr(args, "hidden", None) and Path(args.hidden).exists():
        for row in csv.DictReader(open(args.hidden, encoding="utf-8-sig")):
            if (row.get("url") or "").strip().startswith("http"):
                hidden.add(norm_url(re.sub(r"[?&]utm_[^&]*", "", row["url"].strip()).rstrip("?&")))
        if hidden:
            log(f"{len(hidden)} roles removed by hand will stay hidden")

    rows, statuses = [], []
    old = 0
    for name, _ in companies:
        jobs, st = results[name]
        if hidden:
            jobs = [j for j in jobs if not j.url or norm_url(
                re.sub(r"[?&]utm_[^&]*", "", j.url).rstrip("?&")) not in hidden]
        kept = [j for j in jobs if fresh(j)]
        old += len(jobs) - len(kept)
        jobs = kept
        st.design_jobs = len(jobs)
        statuses.append(st)
        for j in jobs:
            k = job_key(j)
            rows.append({"new": k not in seen, "first_seen": seen.get(k, now),
                         "level": job_level(j.title), "older": older(j), **asdict(j)})
            seen.setdefault(k, now)
    state_path.write_text(json.dumps(seen, indent=1, ensure_ascii=False), encoding="utf-8")
    if old:
        log(f"Hid {old} website-link roles that were older than {args.max_age_days} days or undated")
    # Recent roles first (newest first), then older roles that are still open on a job board.
    def _key(r):
        co = re.sub(r"[^a-z0-9]", "", r["company"].split(" · via ")[0].lower())
        return co, norm_title(r["title"])
    def _secondary(r):   # remote-job feeds and hand-saved links give way to the company's own board
        return r["source"].startswith("feed-") or r["source"] == "saved-link"
    direct = {_key(r) for r in rows if not _secondary(r)}
    kept, seen_feed = [], set()
    for r in rows:
        if _secondary(r):
            k = _key(r)
            if k in direct or k in seen_feed:
                continue   # the same role is already listed from the company's own board
            seen_feed.add(k)
        kept.append(r)
    rows = kept
    rows.sort(key=lambda r: (not r["older"], r.get("posted") or "", r["first_seen"]), reverse=True)

    with open(out / "design_jobs.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=["new", "posted", "first_seen", "company", "title", "level",
                                           "language", "location", "department", "source", "url"],
                           extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({**r, "new": "NEW" if r["new"] else ""})
    with open(out / "companies_status.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(Status.__dataclass_fields__))
        w.writeheader()
        for s in statuses:
            w.writerow(asdict(s))
    write_report(out / "report.html", rows, statuses, started, args.title, args.back_link)
    (out / "summary.json").write_text(json.dumps({
        "title": args.title, "updated": started.isoformat(timespec="minutes"),
        "roles": len(rows), "new": sum(1 for r in rows if r["new"]),
        "older_still_open": sum(1 for r in rows if r["older"]),
        "companies_with_roles": len({r["company"] for r in rows}), "sites": len(statuses),
        "check_by_hand": sum(1 for s in statuses if s.note and s.note != NO_PAGE_NOTE),
        "no_careers_page": sum(1 for s in statuses if s.note == NO_PAGE_NOTE)}, ensure_ascii=False), encoding="utf-8")

    new = sum(1 for r in rows if r["new"])
    log(f"\nDone in {int(time.monotonic() - t0)}s: {len(rows)} design roles ({new} new) "
        f"-> {out / 'report.html'}")


if __name__ == "__main__":
    main()
