"""
opennic_common.py

Shared helper code for talking to the OpenNIC DNS network.

OpenNIC domains (.geek, .libre, .pirate, etc.) are NOT part of the normal
ICANN DNS system, so normal DNS lookups on your computer or on a GitHub
Actions runner cannot see them by default. To find out which domains exist,
and to resolve their IP addresses, we must talk directly to OpenNIC's own
DNS servers using the `dnspython` library.

This file has two jobs:
  1. find_opennic_server() -- find *some* currently-working OpenNIC server
     to talk to, without hard-coding an IP address that might go offline.
  2. query_txt() / query_a() / do_axfr() -- small wrappers around dnspython
     for the specific queries this project needs.

If OpenNIC ever changes the API below, this is the one file you need to fix.
"""

import re

import requests
import dns.resolver
import dns.query
import dns.zone
import dns.exception
import dns.name

# Official OpenNIC API that lists currently healthy OpenNIC servers,
# documented at: https://wiki.opennic.org/api/geoip
# It normally returns Tier 2 servers, but Tier 2 servers hold full copies
# of every OpenNIC zone too, so they work fine as our "front door" into
# the network for both TLD discovery and (usually) zone transfers.
OPENNIC_SERVER_LIST_API = "https://api.opennicproject.org/geoip/?json&ipv=4&res=15"

# Second attempt if the API above doesn't return usable data: scrape
# OpenNIC's human-readable Tier 1 server list page for IPv4 addresses.
SERVER_LIST_PAGE = "https://servers.opennicproject.org/?tier=1"

# Last-resort fallback: known Tier 1 servers, in case BOTH of the above
# are ever unreachable (e.g. this environment's outbound HTTP is blocked,
# or OpenNIC's own services are briefly down). These are Tier 1 (the
# authoritative masters), which is what we want -- Tier 2 servers are
# public resolvers and some of them reject queries from unrecognised IPs.
# Update these if they ever stop responding -- check
# https://servers.opennicproject.org/ in a browser for current ones.
FALLBACK_SERVER_IPS = ["94.103.153.176", "144.76.103.143"]

DNS_TIMEOUT = 6  # seconds, for quick "is this server alive" checks
AXFR_TIMEOUT = 45  # seconds, zone transfers can be slow/large


def _make_resolver(server_ip):
    resolver = dns.resolver.Resolver(configure=False)
    resolver.nameservers = [server_ip]
    resolver.timeout = DNS_TIMEOUT
    resolver.lifetime = DNS_TIMEOUT
    return resolver


_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")



def _try_geoip_api():
    ips = []

    try:
        resp = requests.get(OPENNIC_SERVER_LIST_API, timeout=10)
        resp.raise_for_status()

        # The OpenNIC API may return valid JSON with a text/plain
        # content type. Parse the response body instead of relying
        # on the Content-Type header.
        data = resp.json()

        if not isinstance(data, list):
            print("[opennic_common] Unexpected GeoIP API response format")
            return ips

        for entry in data:
            if not isinstance(entry, dict):
                continue

            ip = entry.get("ip")

            if ip and ip not in ips:
                ips.append(ip)

        print(f"[opennic_common] GeoIP API returned {len(ips)} servers")

    except Exception as exc:
        print(f"[opennic_common] Could not use GeoIP API: {exc}")

    return ips



def _try_server_list_page():
    ips = []
    try:
        resp = requests.get(SERVER_LIST_PAGE, timeout=10)
        for ip in _IPV4_RE.findall(resp.text):
            if ip not in ips:
                ips.append(ip)
    except Exception as exc:
        print(f"[opennic_common] Could not reach the OpenNIC server-list page: {exc}")
    return ips


def _candidate_server_ips():
    """Return a list of IP addresses worth trying, best guess first."""
    ips = _try_geoip_api()

    if not ips:
        print("[opennic_common] geoip API gave nothing usable, trying the server-list page instead...")
        ips = _try_server_list_page()

    for ip in FALLBACK_SERVER_IPS:
        if ip not in ips:
            ips.append(ip)

    return ips


def find_opennic_server():
    """
    Try each candidate server until one actually answers a DNS query.
    Returns the IP address (a string) of a working server, or raises
    RuntimeError if none of them respond.
    """
    candidates = _candidate_server_ips()
    if not candidates:
        raise RuntimeError(
            "No candidate OpenNIC servers to try at all -- the geoip API call "
            "failed and FALLBACK_SERVER_IPS is empty. Add a known-good IP to "
            "FALLBACK_SERVER_IPS in scripts/opennic_common.py."
        )

    for ip in candidates:
        try:
            resolver = _make_resolver(ip)
            resolver.resolve("tlds.opennic.glue", "TXT")
            print(f"[opennic_common] Using OpenNIC server: {ip}")
            return ip
        except Exception as exc:
            print(f"[opennic_common] Server {ip} did not respond ({exc}), trying next...")

    raise RuntimeError(
        f"None of {len(candidates)} candidate OpenNIC servers responded. "
        "The network may be down, or outbound DNS (port 53) may be blocked "
        "in this environment."
    )


def query_txt(server_ip, name):
    """Return a list of strings from a TXT record, or [] if there is none."""
    resolver = _make_resolver(server_ip)
    try:
        answer = resolver.resolve(name, "TXT")
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    results = []
    for rdata in answer:
        for chunk in rdata.strings:
            results.append(chunk.decode("utf-8", "ignore"))
    return results


def query_a(server_ip, name):
    """Return the first IPv4 address for `name`, or None."""
    resolver = _make_resolver(server_ip)
    try:
        answer = resolver.resolve(name, "A")
        return str(answer[0])
    except Exception:
        return None


def do_axfr(master_ip, zone_name):
    """
    Perform a full zone transfer (AXFR) for `zone_name` against `master_ip`.
    Returns a dns.zone.Zone object, or raises an exception on failure.
    """
    z = dns.zone.from_xfr(
        dns.query.xfr(master_ip, zone_name, timeout=AXFR_TIMEOUT, lifetime=AXFR_TIMEOUT)
    )
    return z
