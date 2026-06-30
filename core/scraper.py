"""
zivefirmy.cz scraper, adapted for ViceInter.

This is a port of the original standalone ``zivefirmy_scraper.py``. The parsing
and crawling logic is unchanged; only the storage layer differs — instead of a
private SQLite database it upserts into the :class:`core.models.Lead` table,
reusing the same deduplication strategy (IČO > firm id > normalized name + PSČ)
and the same "only bump *last_changed* when content actually changes" rule.

The scraper deliberately never touches a lead's workflow fields (status, notes,
assignee, converted client) — a re-crawl refreshes the contact data and the
``last_seen`` timestamp but leaves the team's triage decisions intact.

Please be polite: keep the default delay (or increase it), don't run massive
parallel crawls, and check the site's terms of use / robots.txt before large
jobs.
"""
import json
import logging
import re
import time
from hashlib import sha256
from urllib.parse import (
    urljoin,
    urlparse,
    urlencode,
    parse_qs,
    urlsplit,
    urlunsplit,
)

import requests
from bs4 import BeautifulSoup
from django.utils import timezone

from .models import Client, Lead

logger = logging.getLogger(__name__)

BASE = "https://www.zivefirmy.cz"

# Default listing page used when no URL is supplied.
DEFAULT_URL = "https://www.zivefirmy.cz/?loc=1&order=abc"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "cs,en;q=0.8",
}

# Company profile URLs look like /nazev-firmy_f123456
FIRM_LINK_RE = re.compile(r"_f(\d+)(?:[/?#]|$)")

PHONE_RE = re.compile(r"(?:\+420\s?)?(?:\d{3}\s?\d{3}\s?\d{3})")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ICO_RE = re.compile(r"I[ČC]O?:?\s*(\d{8})")  # IČO = 8-digit company reg. number
PSC_RE = re.compile(r"\b\d{3}\s?\d{2}\b")    # Czech postal code

# Fields that define a company's "content" for change detection.
CONTENT_FIELDS = ["name", "address", "phone", "email", "website", "categories"]


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


def get_soup(session, url, retries=3, log=print):
    for attempt in range(retries):
        try:
            r = session.get(url, timeout=20)
            if r.status_code == 200:
                return BeautifulSoup(r.text, "lxml")
            if r.status_code in (403, 429):
                wait = 10 * (attempt + 1)
                log(f"  ! HTTP {r.status_code} on {url}, backing off {wait}s")
                time.sleep(wait)
            else:
                log(f"  ! HTTP {r.status_code} on {url}")
                return None
        except requests.RequestException as e:
            log(f"  ! Request error on {url}: {e}")
            time.sleep(5)
    return None


# ---------------------------------------------------------------- dedup helpers

def firm_id_from_url(url: str) -> str:
    m = FIRM_LINK_RE.search(urlparse(url).path)
    return m.group(1) if m else ""


def normalize_name(name: str) -> str:
    n = (name or "").lower().strip()
    # strip common Czech legal-form suffixes so "Firma s.r.o." == "Firma"
    n = re.sub(
        r"\b(s\.?\s?r\.?\s?o\.?|a\.?\s?s\.?|spol\.?\s?s\s?r\.?\s?o\.?|"
        r"v\.?\s?o\.?\s?s\.?|k\.?\s?s\.?)\b",
        "",
        n,
    )
    n = re.sub(r"[^\w\s]", " ", n)
    n = re.sub(r"\s+", " ", n).strip()
    return n


def compute_dedup_key(rec: dict) -> str:
    """Best available stable identifier. IČO > firm_id > normalized name+PSČ."""
    if rec.get("ico"):
        return f"ico:{rec['ico']}"
    fid = rec.get("firm_id") or firm_id_from_url(rec.get("url", ""))
    if fid:
        return f"f:{fid}"
    psc = ""
    pm = PSC_RE.search(rec.get("address", "") or "")
    if pm:
        psc = pm.group(0).replace(" ", "")
    return f"n:{normalize_name(rec.get('name', ''))}:{psc}"


def content_hash(rec: dict) -> str:
    blob = "|".join((rec.get(f) or "").strip() for f in CONTENT_FIELDS)
    return sha256(blob.encode("utf-8")).hexdigest()


def find_existing(rec: dict):
    """
    Locate a pre-existing Lead representing the same company, even if it was
    first stored under a weaker key. Priority: IČO -> firm_id -> dedup_key. This
    lets a record originally keyed by firm_id be "promoted" to an IČO key
    instead of being duplicated.
    """
    if rec.get("ico"):
        lead = Lead.objects.filter(ico=rec["ico"]).first()
        if lead:
            return lead
    fid = rec.get("firm_id") or firm_id_from_url(rec.get("url", ""))
    if fid:
        lead = Lead.objects.filter(firm_id=fid).first()
        if lead:
            return lead
    key = compute_dedup_key(rec)
    return Lead.objects.filter(dedup_key=key).first()


def upsert_lead(rec: dict) -> str:
    """Insert / update one Lead. Returns 'NEW' | 'UPDATED' | 'UNCHANGED'.

    Only scraped content and bookkeeping timestamps are written; the team's
    workflow fields are left untouched. ``last_changed`` advances only when the
    content actually differs from what we already had.
    """
    rec.setdefault("firm_id", firm_id_from_url(rec.get("url", "")))
    new_key = compute_dedup_key(rec)
    h = content_hash(rec)
    now = timezone.now()

    existing = find_existing(rec)

    if existing is None:
        Lead.objects.create(
            dedup_key=new_key,
            ico=rec.get("ico", ""),
            firm_id=rec.get("firm_id", ""),
            name=rec.get("name", "") or "(bez názvu)",
            address=rec.get("address", ""),
            phone=rec.get("phone", ""),
            email=rec.get("email", ""),
            website=rec.get("website", ""),
            categories=rec.get("categories", ""),
            url=rec.get("url", ""),
            content_hash=h,
            first_seen=now,
            last_seen=now,
            last_changed=now,
        )
        return "NEW"

    changed = existing.content_hash != h

    # Promote to a stronger dedup_key when possible — but never collide with a
    # different existing lead that already owns that key.
    if new_key != existing.dedup_key and not (
        Lead.objects.filter(dedup_key=new_key).exclude(pk=existing.pk).exists()
    ):
        existing.dedup_key = new_key

    existing.ico = rec.get("ico", "") or existing.ico
    existing.firm_id = rec.get("firm_id", "") or existing.firm_id
    existing.last_seen = now

    if changed:
        existing.name = rec.get("name", "") or existing.name
        existing.address = rec.get("address", "")
        existing.phone = rec.get("phone", "")
        existing.email = rec.get("email", "")
        existing.website = rec.get("website", "")
        existing.categories = rec.get("categories", "")
        existing.url = rec.get("url", "") or existing.url
        existing.content_hash = h
        existing.last_changed = now

    existing.save()
    return "UPDATED" if changed else "UNCHANGED"


# ---------------------------------------------------------------- listing pages

def set_page_param(url: str, page: int) -> str:
    """Return ``url`` with its pagination query param (pg) set to ``page``."""
    parts = urlsplit(url)
    qs = parse_qs(parts.query, keep_blank_values=True)
    if page <= 1:
        qs.pop("pg", None)
    else:
        qs["pg"] = [str(page)]
    new_query = urlencode(qs, doseq=True)
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, new_query, parts.fragment)
    )


def extract_firm_links(soup, page_url):
    """Collect unique company-profile links (URLs containing _f<digits>)."""
    links, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = urljoin(page_url, a["href"])
        m = FIRM_LINK_RE.search(urlparse(href).path)
        if not m:
            continue
        firm_id = m.group(1)
        if firm_id not in seen and urlparse(href).netloc.endswith("zivefirmy.cz"):
            seen.add(firm_id)
            links.append(href.split("#")[0])
    return links


# ---------------------------------------------------------------- detail pages

def parse_json_ld(soup) -> dict:
    """Many directories embed schema.org JSON-LD — most reliable when present."""
    out = {}
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            t = item.get("@type", "")
            types = t if isinstance(t, list) else [t]
            if not any(
                x in ("LocalBusiness", "Organization", "Corporation")
                for x in types
            ):
                continue
            out["name"] = item.get("name") or out.get("name")
            out["phone"] = item.get("telephone") or out.get("phone")
            out["email"] = item.get("email") or out.get("email")
            out["website"] = item.get("url") or out.get("website")
            addr = item.get("address")
            if isinstance(addr, dict):
                parts = [
                    addr.get("streetAddress"),
                    addr.get("postalCode"),
                    addr.get("addressLocality"),
                ]
                out["address"] = ", ".join(p for p in parts if p)
            elif isinstance(addr, str):
                out["address"] = addr
    return out


def parse_firm_page(soup, url) -> dict:
    record = {
        "name": "", "address": "", "phone": "", "email": "",
        "website": "", "ico": "", "categories": "", "url": url,
        "firm_id": firm_id_from_url(url),
    }

    # 1) JSON-LD first
    record.update({k: v for k, v in parse_json_ld(soup).items() if v})

    # 2) HTML fallbacks
    if not record["name"]:
        h1 = soup.find("h1")
        if h1:
            record["name"] = h1.get_text(" ", strip=True)

    page_text = soup.get_text("\n", strip=True)

    if not record["ico"]:
        m = ICO_RE.search(page_text)
        if m:
            record["ico"] = m.group(1)

    if not record["phone"]:
        tel = soup.select_one('a[href^="tel:"]')
        if tel:
            record["phone"] = tel["href"].replace("tel:", "").strip()
        else:
            m = PHONE_RE.search(page_text)
            if m:
                record["phone"] = m.group(0).strip()

    if not record["email"]:
        mail = soup.select_one('a[href^="mailto:"]')
        if mail:
            record["email"] = mail["href"].replace("mailto:", "").split("?")[0].strip()
        else:
            m = EMAIL_RE.search(page_text)
            if m:
                record["email"] = m.group(0)

    if not record["website"] or "zivefirmy" in record["website"]:
        record["website"] = ""  # reset a zivefirmy self-link before searching
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if href.startswith("http") and "zivefirmy.cz" not in href and not any(
                d in href
                for d in ("facebook.com", "google.com", "databox.cz", "play.google")
            ):
                record["website"] = href
                break

    if not record["address"]:
        for el in soup.find_all(["p", "div", "span", "address"]):
            txt = el.get_text(" ", strip=True)
            if PSC_RE.search(txt) and len(txt) < 120 and "IČ" not in txt:
                record["address"] = txt
                break

    # categories / obory: breadcrumb or tag links pointing to _t<id> pages
    cats = []
    for a in soup.find_all("a", href=True):
        if re.search(r"_t\d+/?$", urlparse(a["href"]).path):
            t = a.get_text(strip=True)
            if t and t not in cats:
                cats.append(t)
    record["categories"] = "; ".join(cats[:10])

    return record


# ---------------------------------------------------------------- main crawl

def collect_firm_urls(session, start_url, from_page, to_page, delay, single, log):
    if single or FIRM_LINK_RE.search(urlparse(start_url).path):
        return [start_url]

    firm_urls = []
    seen_ids = set()
    for page_num in range(from_page, to_page + 1):
        page_url = set_page_param(start_url, page_num)
        log(f"[listing {page_num}] {page_url}")
        soup = get_soup(session, page_url, log=log)
        if soup is None:
            break
        new = []
        for u in extract_firm_links(soup, page_url):
            fid = firm_id_from_url(u)
            if fid and fid not in seen_ids:
                seen_ids.add(fid)
                new.append(u)
        log(f"  found {len(new)} new company links")
        firm_urls.extend(new)
        if not new:  # no results / blocked / last page
            break
        if page_num < to_page:
            time.sleep(delay)
    return firm_urls


def crawl(start_url=DEFAULT_URL, from_page=1, to_page=5, delay=2.0,
          single=False, log=None) -> dict:
    """Crawl ``start_url`` and upsert every company found into ``Lead``.

    ``log`` is an optional one-arg callable for progress output. When omitted it
    falls back to this module's logger, so web-triggered crawls are recorded in
    the log file. Returns a stats dict:
    ``{"NEW": n, "UPDATED": n, "UNCHANGED": n, "scraped": n}``.
    """
    if log is None:
        log = logger.info

    session = make_session()
    firm_urls = collect_firm_urls(
        session, start_url, from_page, to_page, delay, single, log
    )

    log(f"\nScraping {len(firm_urls)} company pages...\n")
    stats = {"NEW": 0, "UPDATED": 0, "UNCHANGED": 0, "scraped": 0}
    for i, url in enumerate(firm_urls, 1):
        soup = get_soup(session, url, log=log)
        if soup is None:
            continue
        rec = parse_firm_page(soup, url)
        status = upsert_lead(rec)
        stats[status] += 1
        stats["scraped"] += 1
        log(f"  [{i}/{len(firm_urls)}] {status:9} {rec['name'] or '(no name)'}")
        time.sleep(delay)

    log(
        f"\nDone. new={stats['NEW']} updated={stats['UPDATED']} "
        f"unchanged={stats['UNCHANGED']}."
    )
    return stats


def lead_to_client(lead: Lead, account_manager=None) -> Client:
    """Create a :class:`Client` from a qualified lead and link them together.

    Idempotent: if the lead was already converted, the existing client is
    returned untouched. The lead is flagged ``CONVERTED`` and points at the new
    client via ``converted_client``.
    """
    if lead.converted_client_id:
        return lead.converted_client

    client = Client.objects.create(
        name=lead.name,
        email=lead.email,
        phone=lead.phone,
        account_manager=account_manager or lead.assigned_to,
        notes=_client_notes_from_lead(lead),
    )
    lead.converted_client = client
    lead.status = Lead.Status.CONVERTED
    lead.save(update_fields=["converted_client", "status"])
    return client


def _client_notes_from_lead(lead: Lead) -> str:
    """Carry the scraped context that has no dedicated Client field into notes."""
    bits = []
    if lead.ico:
        bits.append(f"IČO: {lead.ico}")
    if lead.address:
        bits.append(f"Adresa: {lead.address}")
    if lead.website:
        bits.append(f"Web: {lead.website}")
    if lead.categories:
        bits.append(f"Obory: {lead.categories}")
    if lead.url:
        bits.append(f"Zdroj: {lead.url}")
    if lead.notes:
        bits.append("")
        bits.append(lead.notes)
    return "\n".join(bits)
