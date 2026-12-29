
"""
fetch_zones.py

Discover OpenNIC TLDs, locate their authoritative master servers,
download their zones using AXFR, and update data/domains.json.

Existing data is preserved whenever a zone cannot be transferred.
"""

import json
import os
import re
from datetime import datetime, timezone

import dns.rdatatype

from opennic_common import (
    find_opennic_server,
    query_txt,
    query_a,
    do_axfr,
)

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "..", "data")
DOMAINS_FILE = os.path.join(DATA_DIR, "domains.json")
CHANGES_LOG = os.path.join(DATA_DIR, "changes.log")

IGNORED_ZONES = {
    "opennic.glue",
    "dns.opennic.glue",
}


# OpenNIC authoritative master IPs, based on its published
# BIND9 zone configuration.
#
# These are candidate servers, not a guarantee that every server
# is currently online or permits AXFR.

MASTER_IPS_BY_TLD = {
    "cyb": [
        "161.97.219.84", "104.168.144.17", "163.172.168.171",
        "178.63.116.152", "209.141.36.19", "188.226.146.136",
        "198.98.51.33", "79.124.7.81",
    ],
    "geek": [
        "161.97.219.84", "163.172.168.171", "94.103.153.176",
        "207.192.71.13", "178.63.116.152", "209.141.36.19",
        "198.98.51.33", "79.124.7.81", "144.76.103.143",
    ],
    "dyn": [
        "161.97.219.84", "163.172.168.171", "94.103.153.176",
        "207.192.71.13", "178.63.116.152", "209.141.36.19",
        "198.98.51.33", "79.124.7.81", "144.76.103.143",
    ],
    "gopher": [
        "161.97.219.84", "163.172.168.171", "94.103.153.176",
        "207.192.71.13", "178.63.116.152", "209.141.36.19",
        "198.98.51.33", "79.124.7.81", "144.76.103.143",
    ],
    "indy": [
        "161.97.219.84", "163.172.168.171", "94.103.153.176",
        "207.192.71.13", "178.63.116.152", "209.141.36.19",
        "198.98.51.33", "79.124.7.81", "144.76.103.143",
    ],
    "libre": [
        "161.97.219.84", "163.172.168.171", "94.103.153.176",
        "207.192.71.13", "178.63.116.152", "209.141.36.19",
        "198.98.51.33", "79.124.7.81", "144.76.103.143",
    ],
    "oss": [
        "161.97.219.84", "163.172.168.171", "94.103.153.176",
        "207.192.71.13", "178.63.116.152", "209.141.36.19",
        "198.98.51.33", "79.124.7.81", "144.76.103.143",
    ],
    "parody": [
        "161.97.219.84", "163.172.168.171", "94.103.153.176",
        "207.192.71.13", "178.63.116.152", "209.141.36.19",
        "198.98.51.33", "79.124.7.81", "144.76.103.143",
    ],
    "pirate": [
        "161.97.219.84", "163.172.168.171", "94.103.153.176",
        "207.192.71.13", "178.63.116.152", "209.141.36.19",
        "198.98.51.33", "79.124.7.81", "144.76.103.143",
    ],
    "bbs": [
        "161.97.219.84", "104.168.144.17", "163.172.168.171",
        "94.103.153.176", "207.192.71.13", "178.63.116.152",
        "188.226.146.136",
    ],
    "null": [
        "163.172.168.171", "94.103.153.176",
        "207.192.71.13", "178.63.116.152",
        "188.226.146.136",
    ],
    "neo": [
        "161.97.219.84", "104.168.144.17", "163.172.168.171",
        "94.103.153.176", "207.192.71.13", "178.63.116.152",
        "209.141.36.19", "188.226.146.136",
    ],
    "oz": [
        "161.97.219.84", "104.168.144.17", "163.172.168.171",
        "94.103.153.176", "207.192.71.13", "178.63.116.152",
        "209.141.36.19", "188.226.146.136",
        "198.98.51.33", "79.124.7.81",
    ],
    "chan": [
        "161.97.219.84", "163.172.168.171",
        "207.192.71.13", "178.63.116.152",
        "209.141.36.19", "188.226.146.136",
    ],
    "epic": [
        "161.97.219.84",
    ],
    "o": [
        "161.97.219.84",
    ],
}


TLD_PATTERN = re.compile(r"^[a-z0-9-]+$")


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_existing_domains():
    if not os.path.exists(DOMAINS_FILE):
        return {}

    with open(DOMAINS_FILE, "r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError("data/domains.json must contain a JSON object")

    return data


def discover_tlds(server_ip):
    raw = query_txt(server_ip, "tlds.opennic.glue.")

    tlds = set()

    for entry in raw:
        name = entry.strip().strip('"').strip(".").lower()

        if not name or name in IGNORED_ZONES:
            continue

        if not TLD_PATTERN.fullmatch(name):
            print(f"  Ignoring unexpected TLD entry: {name}")
            continue

        tlds.add(name)

    if not tlds:
        raise RuntimeError(
            "OpenNIC returned no usable TLDs. "
            "Existing domain data has not been changed."
        )

    return sorted(tlds)



def discover_masters(server_ip, tld):
    """
    Return the published candidate master IPs for this TLD.

    The server_ip argument is retained for compatibility with the
    existing calling code. We no longer depend on resolving
    master hostnames through that server.
    """
    masters = MASTER_IPS_BY_TLD.get(tld, [])

    if not masters:
        print(f"  [{tld}] no master IP mapping available")
        return []

    print(f"  [{tld}] {len(masters)} candidate master servers")

    return masters.copy()



def collect_glue(zone, tld):
    """Collect A records from the transferred zone."""
    glue = {}

    for name, node in zone.nodes.items():
        name_text = name.to_text().rstrip(".")

        if name_text in ("", "@"):
            qualified = tld
        else:
            qualified = f"{name_text}.{tld}"

        for rdataset in node.rdatasets:
            if rdataset.rdtype == dns.rdatatype.A:
                glue[qualified] = str(rdataset[0])

    return glue


def extract_domains_from_zone(zone, tld):
    """Extract directly registered domains from a transferred zone."""
    glue = collect_glue(zone, tld)
    found = {}

    for name, node in zone.nodes.items():
        name_text = name.to_text().rstrip(".")

        if name_text in ("", "@"):
            continue

        # Only direct children of the TLD are registered domains.
        if "." in name_text:
            continue

        rdtypes = {
            rdataset.rdtype
            for rdataset in node.rdatasets
        }

        is_domain = (
            dns.rdatatype.NS in rdtypes
            or dns.rdatatype.A in rdtypes
            or dns.rdatatype.AAAA in rdtypes
        )

        if not is_domain:
            continue

        domain = f"{name_text}.{tld}"
        nameservers = []

        for rdataset in node.rdatasets:
            if rdataset.rdtype != dns.rdatatype.NS:
                continue

            for rdata in rdataset:
                ns_text = rdata.target.to_text()

                if ns_text.endswith("."):
                    nameserver = ns_text.rstrip(".")
                else:
                    nameserver = f"{ns_text}.{tld}"

                if nameserver and nameserver not in nameservers:
                    nameservers.append(nameserver)

        nameserver_ips = {
            ns: glue[ns]
            for ns in nameservers
            if ns in glue
        }

        if domain in glue:
            nameserver_ips.setdefault(domain, glue[domain])

        found[domain] = {
            "tld": tld,
            "nameservers": sorted(nameservers),
            "nameserver_ips": nameserver_ips,
        }

    return found


def transfer_tld(server_ip, tld):
    """
    Try every discovered master until one successfully transfers
    the zone. A single offline master must not block the TLD.
    """
    master_ips = discover_masters(server_ip, tld)

    if not master_ips:
        print(f"  [{tld}] no usable master servers found")
        return None

    for master_ip in master_ips:
        try:
            print(f"    Trying AXFR from {master_ip}...")

            zone = do_axfr(master_ip, f"{tld}.")

            domains = extract_domains_from_zone(zone, tld)

            print(
                f"  [{tld}] transferred successfully: "
                f"{len(domains)} domains ({master_ip})"
            )

            return domains

        except Exception as exc:
            print(f"    AXFR failed on {master_ip}: {exc}")

    print(f"  [{tld}] all master servers failed")
    return None


def main():
    os.makedirs(DATA_DIR, exist_ok=True)

    existing = load_existing_domains()
    timestamp = now_iso()

    print("Discovering an OpenNIC DNS server...")
    server_ip = find_opennic_server()

    print(f"Using OpenNIC server: {server_ip}")

    tlds = discover_tlds(server_ip)

    print(f"Found {len(tlds)} TLDs: {', '.join(tlds)}")

    all_current = {}
    successful_tlds = set()

    for tld in tlds:
        domains = transfer_tld(server_ip, tld)

        if domains is None:
            continue

        successful_tlds.add(tld)
        all_current.update(domains)

    if not successful_tlds:
        raise RuntimeError(
            "No OpenNIC zone transfers succeeded. "
            "Existing domain data has been preserved."
        )

    if not all_current and existing:
        raise RuntimeError(
            "Zone transfers succeeded but returned zero domains. "
            "Refusing to replace the existing populated database."
        )

    # Preserve domains belonging to TLDs that could not be refreshed.
    # Also preserve TLDs missing from the latest discovery list:
    # absence from the list alone is not proof that a TLD was removed.
    for domain, info in existing.items():
        old_tld = info.get("tld")

        if old_tld not in successful_tlds:
            all_current.setdefault(domain, info)

    merged = {}

    for domain, info in all_current.items():
        prior = existing.get(domain, {})
        tld = info.get("tld", prior.get("tld", ""))

        merged[domain] = {
            "tld": tld,
            "nameservers": info.get(
                "nameservers",
                prior.get("nameservers", []),
            ),
            "nameserver_ips": info.get(
                "nameserver_ips",
                prior.get("nameserver_ips", {}),
            ),
            "first_seen": prior.get("first_seen", timestamp),
            "last_seen": (
                timestamp
                if tld in successful_tlds
                else prior.get("last_seen", timestamp)
            ),
        }

    added = sorted(set(merged) - set(existing))
    removed = sorted(set(existing) - set(merged))

    # Write the database atomically so an interrupted write does not
    # leave a partially written domains.json.
    temporary_file = DOMAINS_FILE + ".tmp"

    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(merged, file, indent=2, sort_keys=True)

    os.replace(temporary_file, DOMAINS_FILE)

    with open(CHANGES_LOG, "a", encoding="utf-8") as file:
        if added or removed:
            file.write(
                f"{timestamp} +{len(added)} -{len(removed)}\n"
            )

            for domain in added:
                file.write(f"  + {domain}\n")

            for domain in removed:
                file.write(f"  - {domain}\n")
        else:
            file.write(
                f"{timestamp} no changes ({len(merged)} domains total)\n"
            )

    print()
    print("OpenNIC update completed.")
    print(f"Successful TLD transfers: {len(successful_tlds)}")
    print(f"Total domains: {len(merged)}")
    print(f"New domains: {len(added)}")
    print(f"Removed domains: {len(removed)}")


if __name__ == "__main__":
    main()
