#!/usr/bin/env python3
"""Detect drift at home and authenticate the proposed endpoints before DNS sync."""

import argparse
import json
import os
import subprocess
import time

from familyptt_porkbun_dns_r11 import (
    DOMAIN, SUBDOMAINS, detect_egress_ipv4, fetch_text_url, validate_public_ipv4,
)

REPO = "f3arif/homelab-control"
WORKFLOW = "familyptt-dns-provision-r11.yml"
HOSTS = tuple(f"{name}.{DOMAIN}" for name in SUBDOMAINS)


def public_address(host):
    result = json.loads(fetch_text_url(f"https://dns.google/resolve?name={host}&type=A"))
    rows = result.get("Answer", [])
    if (result.get("Status") != 0 or result.get("TC") or len(rows) != 1
            or rows[0]["type"] != 1 or rows[0]["name"].rstrip(".").lower() != host):
        raise RuntimeError(f"Expected a single public A answer for {host}")
    return validate_public_ipv4(rows[0]["data"])


def verify_edge(ip):
    # Keep hostname and SNI intact while bypassing both stale DNS and HTTP proxies.
    for host in HOSTS:
        api = host == f"ptt-api.{DOMAIN}"
        path = "/app-update.json" if api else "/"
        response = subprocess.run(
            ["curl", "-q", "--ipv4", "--noproxy", "*", "--silent", "--show-error",
             "--fail", "--max-time", "12", "--max-filesize", "131072",
             "--resolve", f"{host}:443:{ip}", "--write-out", "\n%{http_code}",
             f"https://{host}{path}"],
            check=True, capture_output=True, text=True, timeout=15,
        )
        body, _, status = response.stdout.rpartition("\n")
        if status != "200":
            raise RuntimeError(f"Unexpected HTTP status for {host}")
        if api:
            if not json.loads(body).get("update", {}).get("versionCode"):
                raise RuntimeError("FamilyPTT update manifest missing")
        elif body.strip() != "OK":
            raise RuntimeError("Unexpected LiveKit response")


def validate_observation(ip, observed_at):
    if (not observed_at.isascii() or not observed_at.isdecimal()
            or not -60 <= time.time() - int(observed_at) <= 600):
        raise RuntimeError("Missing, stale or future home observation")
    address = validate_public_ipv4(ip)
    if address != ip:
        raise RuntimeError("Expected canonical IPv4")
    verify_edge(address)
    print("Fresh public IPv4 and both FamilyPTT HTTPS endpoints verified.")


def check_home(*, verify=False, dry_run=False):
    ip = detect_egress_ipv4()
    observed_at = str(int(time.time()))
    drift = [host for host in HOSTS if public_address(host) != ip]
    if not drift and not verify:
        print("Home IPv4 matches both public A records. No dispatch needed.")
        return
    verify_edge(ip)
    print("Drift detected for " + ", ".join(drift) if drift else "Checking provider state.",
          flush=True)
    if dry_run:
        print("Dry run completed without dispatch.")
        return
    subprocess.run(
        ["gh", "workflow", "run", WORKFLOW, "--repo", REPO, "--ref", "main",
         "-f", f"home_ipv4={ip}", "-f", f"observed_at={observed_at}"],
        check=True, timeout=40,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Check even when DNS matches")
    parser.add_argument("--dry-run", action="store_true", help="Do not dispatch")
    parser.add_argument("--validate", action="store_true", help="Runner preflight only")
    args = parser.parse_args()
    if args.validate:
        validate_observation(os.environ.get("HOME_IPV4", ""), os.environ.get("OBSERVED_AT", ""))
    else:
        check_home(verify=args.verify, dry_run=args.dry_run)
