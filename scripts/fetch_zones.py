"""
fetch_zones.py

This is the script that solves the "stale data" problem. Instead of
reading a dataset someone else uploaded once, it talks directly to
OpenNIC's own DNS servers *right now* and asks:
  1. "What TLDs currently exist?" (.geek, .libre, .pirate, etc.)
  2. For each one, "who is the master server for this TLD's zone?"
  3. "Please give me a full copy of that zone" (a zone transfer / AXFR)

A zone transfer lists every domain name registered under that TLD, plus
their nameserver records. That's the raw material for everything else
this project does.

Run it like: python scripts/fetch_zones.py
It writes/updates:
  data/domains.json   -- the current live list of every known domain
  data/changes.log     -- a running log of what was added/removed, and when

This script is designed to be run over and over (e.g. every few hours by
GitHub Actions) -- each run merges with what's already in domains.json
rather than starting from scratch, so "first_seen" dates are preserved.
"""

import json
import os
from datetime import datetime, timezone

import dns.rdatatype

from opennic_common import find_opennic_server, query_txt, query_a, do_axfr

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "..", "data")
DOMAINS_FILE = os.path.join(DATA_DIR, "domains.json")
CHANGES_LOG = os.path.join(DATA_DIR, "changes.log")

# Zones that are OpenNIC infrastructure, not real registerable domains.
# We don't want these cluttering up search results.
IGNORED_ZONES = {"opennic.glue", "dns.opennic.glue"}


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_existing_domains():
    if os.path.exists(DOMAINS_FILE):
        with open(DOMAINS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def discover_tlds(server_ip):
    raw = query_txt(server_ip, "tlds.opennic.glue")
    tlds = set()
    for entry in raw:
        name = entry.strip().strip(".").lower()
        if name and name not in IGNORED_ZONES:
            tlds.add(name)
    return sorted(tlds)


def discover_master(server_ip, tld):
    """
    Each TLD zone publishes a TXT record on itself listing its master
    nameserver(s) (this is how OpenNIC's own tooling finds masters too).
    We then resolve that nameserver's own hostname to an IP address.
    """
    raw = query_txt(server_ip, f"{tld}.")
    master_hostnames = [line.strip().strip(".") for line in raw if line.strip().lower().startswith("ns")]
    for hostname in master_hostnames:
        ip = query_a(server_ip, hostname)
        if ip:
            return ip
    return None


def collect_glue(zone, tld):
    """
    Collect every A record in this zone, keyed by its fully-qualified
    name (e.g. "ns1.example.geek" -> "203.0.113.10"). Zone transfers
    include these "glue" records specifically so that a resolver doesn't
    need an extra round trip to find a nameserver's address -- we reuse
    that here so the crawler can often skip an extra DNS query too.
    """
    glue = {}
    for name, node in zone.nodes.items():
        name_text = name.to_text()
        qualified = tld if name_text == "@" else f"{name_text}.{tld}"
        for rds in node.rdatasets:
            if rds.rdtype == dns.rdatatype.A:
                glue[qualified] = str(rds[0])
    return glue


def extract_domains_from_zone(zone, tld):
    """
    Walk every name in the transferred zone and pull out anything that
    looks like a registered domain: a name (other than the zone apex
    itself) that has NS records (delegated to its own nameservers) or
    A/AAAA records (hosted directly).
    """
    glue = collect_glue(zone, tld)
    found = {}
    for name, node in zone.nodes.items():
        name_text = name.to_text()
        if name_text == "@":
            continue  # this is the TLD apex itself, not a registered domain

        rdtypes_here = {rds.rdtype for rds in node.rdatasets}
        is_domain = dns.rdatatype.NS in rdtypes_here or dns.rdatatype.A in rdtypes_here or dns.rdatatype.AAAA in rdtypes_here
        if not is_domain:
            continue

        # Only treat direct children of the TLD as domains, e.g. "example"
        # under "geek." -> "example.geek", not "sub.example.geek".
        if "." in name_text.rstrip("."):
            continue

        domain = f"{name_text}.{tld}"
        nameservers = []
        for rds in node.rdatasets:
            if rds.rdtype == dns.rdatatype.NS:
                for rdata in rds:
                    ns_text = rdata.target.to_text()
                    if ns_text.endswith("."):
                        # Absolute name outside this zone (e.g. an external
                        # nameserver) -- just drop the trailing dot.
                        nameservers.append(ns_text.rstrip("."))
                    else:
                        # dnspython relativized this because it's inside
                        # the zone we just transferred -- re-qualify it.
                        nameservers.append(f"{ns_text}.{tld}")

        # If this domain is hosted directly (A record at its own apex),
        # or if one of its nameservers has a glue A record in this same
        # zone, record that IP now -- it saves the crawler an extra
        # DNS lookup later.
        nameserver_ips = {ns: glue[ns] for ns in nameservers if ns in glue}
        if domain in glue:
            nameserver_ips.setdefault(domain, glue[domain])

        found[domain] = {
            "tld": tld,
            "nameservers": nameservers,
            "nameserver_ips": nameserver_ips,
        }
    return found


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    existing = load_existing_domains()
    timestamp = now_iso()

    server_ip = find_opennic_server()
    tlds = discover_tlds(server_ip)
    print(f"Found {len(tlds)} TLDs: {', '.join(tlds)}")

    all_current = {}
    for tld in tlds:
        master_ip = discover_master(server_ip, tld)
        if not master_ip:
            print(f"  [{tld}] could not find a master server, skipping")
            continue
        try:
            zone = do_axfr(master_ip, f"{tld}.")
        except Exception as exc:
            print(f"  [{tld}] zone transfer failed ({exc}), skipping")
            continue

        domains = extract_domains_from_zone(zone, tld)
        print(f"  [{tld}] {len(domains)} domains (master {master_ip})")
        all_current.update(domains)

    added = sorted(set(all_current) - set(existing))
    removed = sorted(set(existing) - set(all_current))

    merged = {}
    for domain, info in all_current.items():
        prior = existing.get(domain, {})
        merged[domain] = {
            "tld": info["tld"],
            "nameservers": info["nameservers"],
            "nameserver_ips": info.get("nameserver_ips", {}),
            "first_seen": prior.get("first_seen", timestamp),
            "last_seen": timestamp,
        }

    with open(DOMAINS_FILE, "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2, sort_keys=True)

    with open(CHANGES_LOG, "a", encoding="utf-8") as f:
        if added or removed:
            f.write(f"{timestamp} +{len(added)} -{len(removed)}\n")
            for d in added:
                f.write(f"  + {d}\n")
            for d in removed:
                f.write(f"  - {d}\n")
        else:
            f.write(f"{timestamp} no changes ({len(merged)} domains total)\n")

    print(f"Done. {len(merged)} domains total, {len(added)} new, {len(removed)} removed.")


if __name__ == "__main__":
    main()
