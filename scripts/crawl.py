"""
crawl.py

Visits a batch of domains from data/domains.json, fetches their homepage,
and extracts the title + readable text so it can be searched later.

Why "a batch" and not "all of them every time"? Two reasons:
  1. A single GitHub Actions run has a time limit, and most OpenNIC
     infrastructure is run by volunteers on modest hardware -- we should
     be gentle rather than hammering everything at once.
  2. data/crawl_state.json remembers when each domain was last crawled,
     so every run picks up where the last one left off: new domains
     first, then whichever domains haven't been checked in the longest.

Run it like: python scripts/crawl.py
It reads:  data/domains.json
It writes: data/pages/<domain>.json   (one file per successfully crawled page)
           data/crawl_state.json       (bookkeeping, so we don't re-crawl
                                         the same domains every single run)
"""

import json
import os
import re
import socket
import time
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup
from requests.packages.urllib3.exceptions import InsecureRequestWarning

from opennic_common import find_opennic_server, query_a

requests.packages.urllib3.disable_warnings(InsecureRequestWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "..", "data")
DOMAINS_FILE = os.path.join(DATA_DIR, "domains.json")
CRAWL_STATE_FILE = os.path.join(DATA_DIR, "crawl_state.json")
PAGES_DIR = os.path.join(DATA_DIR, "pages")

# How many domains to attempt per run. Tune this to fit inside your
# GitHub Actions job's time limit -- see the comment in the workflow file.
BATCH_SIZE = int(os.environ.get("CRAWL_BATCH_SIZE", "100"))

REQUEST_TIMEOUT = 8  # seconds, per HTTP request attempt
MAX_TEXT_CHARS = 20000  # keep saved pages a sane size

# --- DNS override plumbing -------------------------------------------------
# `requests` (and Python's `socket` module underneath it) has no idea how
# to look up ".geek" or ".libre" domains -- as far as your computer's
# normal DNS is concerned, they don't exist. Instead of rewriting the HTTP
# client from scratch, we temporarily tell Python "when you look up THIS
# exact hostname, use THIS IP address instead of asking normal DNS" --
# everything else (the Host header, HTTPS certificate name checking, etc.)
# still behaves as if a real DNS lookup happened, because we only patched
# the lookup step itself.

_orig_getaddrinfo = socket.getaddrinfo
_dns_overrides = {}


def _patched_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if host in _dns_overrides:
        ip = _dns_overrides[host]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
    return _orig_getaddrinfo(host, port, family, type, proto, flags)


socket.getaddrinfo = _patched_getaddrinfo


def set_dns_override(hostname, ip):
    _dns_overrides[hostname] = ip


def clear_dns_overrides():
    _dns_overrides.clear()


# --- helpers -----------------------------------------------------------


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path, default):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


def safe_filename(domain):
    return re.sub(r"[^a-zA-Z0-9.-]", "_", domain) + ".json"


def pick_batch(domains, crawl_state, batch_size):
    never_crawled = [d for d in domains if d not in crawl_state]
    already_crawled = [d for d in domains if d in crawl_state]
    already_crawled.sort(key=lambda d: crawl_state[d].get("last_attempt", ""))
    ordered = never_crawled + already_crawled
    return ordered[:batch_size]


def resolve_domain(domain, info, opennic_server_ip):
    """
    Figure out an IP address to connect to for this domain, using (in
    order of preference): glue IPs we already captured during the zone
    transfer, then a direct query to a live OpenNIC server for each of
    the domain's nameservers.
    """
    nameserver_ips = info.get("nameserver_ips", {})
    if domain in nameserver_ips:
        return nameserver_ips[domain]
    for ns in info.get("nameservers", []):
        if ns in nameserver_ips:
            return nameserver_ips[ns]

    for ns in info.get("nameservers", []):
        ip = query_a(opennic_server_ip, ns)
        if ip:
            return ip
    return None


def fetch_page(domain, ip):
    set_dns_override(domain, ip)
    set_dns_override(f"www.{domain}", ip)
    try:
        for scheme in ("http", "https"):
            url = f"{scheme}://{domain}/"
            try:
                resp = requests.get(
                    url,
                    timeout=REQUEST_TIMEOUT,
                    verify=False,
                    allow_redirects=True,
                    headers={"User-Agent": "OpenNICSearchBot/0.1 (a small hobby search engine for OpenNIC)"},
                )
                if resp.status_code < 400 and resp.text.strip():
                    return url, resp.text
            except requests.RequestException:
                continue
        return None, None
    finally:
        clear_dns_overrides()


def extract_text(html):
    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(strip=True) if soup.title else ""
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = " ".join(soup.get_text(separator=" ").split())
    return title[:300], text[:MAX_TEXT_CHARS]


def main():
    os.makedirs(PAGES_DIR, exist_ok=True)
    domains = load_json(DOMAINS_FILE, {})
    crawl_state = load_json(CRAWL_STATE_FILE, {})

    if not domains:
        print("data/domains.json is empty -- run fetch_zones.py first.")
        return

    opennic_server_ip = find_opennic_server()
    batch = pick_batch(list(domains.keys()), crawl_state, BATCH_SIZE)
    print(f"Crawling {len(batch)} of {len(domains)} known domains this run...")

    ok_count = 0
    for domain in batch:
        info = domains[domain]
        attempt_time = now_iso()
        ip = resolve_domain(domain, info, opennic_server_ip)
        if not ip:
            crawl_state[domain] = {"last_attempt": attempt_time, "status": "dns_failed"}
            continue

        url, html = fetch_page(domain, ip)
        if not html:
            crawl_state[domain] = {"last_attempt": attempt_time, "status": "unreachable"}
            continue

        title, text = extract_text(html)
        page_record = {
            "domain": domain,
            "tld": info["tld"],
            "url": url,
            "title": title or domain,
            "text": text,
            "crawled_at": attempt_time,
        }
        with open(os.path.join(PAGES_DIR, safe_filename(domain)), "w", encoding="utf-8") as f:
            json.dump(page_record, f, indent=2)

        crawl_state[domain] = {"last_attempt": attempt_time, "status": "ok"}
        ok_count += 1
        time.sleep(0.5)  # be polite -- small, deliberate pause between sites

    with open(CRAWL_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(crawl_state, f, indent=2, sort_keys=True)

    print(f"Done. {ok_count}/{len(batch)} pages crawled successfully this run.")


if __name__ == "__main__":
    main()
