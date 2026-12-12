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

# If the API above is ever unreachable, add one or two IP addresses you've
# confirmed work (e.g. by checking https://servers.opennicproject.org/ in
# a browser) here as a last-resort fallback so the script doesn't just die.
FALLBACK_SERVER_IPS = []

DNS_TIMEOUT = 6  # seconds, for quick "is this server alive" checks
AXFR_TIMEOUT = 45  # seconds, zone transfers can be slow/large


def _make_resolver(server_ip):
    resolver = dns.resolver.Resolver(configure=False)
    resolver.nameservers = [server_ip]
    resolver.timeout = DNS_TIMEOUT
    resolver.lifetime = DNS_TIMEOUT
    return resolver


def _candidate_server_ips():
    """Return a list of IP addresses worth trying, best guess first."""
    ips = []
    try:
        resp = requests.get(OPENNIC_SERVER_LIST_API, timeout=10)
        resp.raise_for_status()
        for entry in resp.json():
            ip = entry.get("ip")
            if ip and ip not in ips:
                ips.append(ip)
    except Exception as exc:
        print(f"[opennic_common] Could not reach the OpenNIC server-list API: {exc}")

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
