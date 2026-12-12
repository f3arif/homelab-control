#!/usr/bin/env python3
"""Guarded Porkbun DNS/DDNS sync for FamilyPTT (ptt-api, ptt-livekit).

Target resolution modes:
  - apex (default): syncs ptt-api.afzeng.ca and ptt-livekit.afzeng.ca to match
    the single authoritative afzeng.ca apex A record. Local CLI fallback only.
  - egress (--detect-egress-ip / FAMILYPTT_DDNS_MODE=egress): queries two
    independent HTTPS IPv4 echo services from a home LAN host (e.g. Raspberry
    Pi edge proxy), requires exact consensus on a globally routable IPv4, and
    updates ptt-api and ptt-livekit if drifted.
  - explicit (--target-ip / FAMILYPTT_TARGET_IPV4): syncs to a specific
    validated globally routable IPv4 address. Used by the R11 workflow.

Safety invariants:
  - Never touches afzeng.ca apex or any record outside SUBDOMAINS.
  - Rejects sandbox Porkbun credentials and non-global IPv4 targets.
  - Requires exactly one existing A record per managed subdomain.
  - Verifies authoritative post-write state and full-zone non-interference.
  - Never prints or writes API key or secret values.
"""

import argparse
import ipaddress
import json
import os
import sys
import urllib.error
import urllib.request

BASE = "https://api.porkbun.com/api/json/v3"
DOMAIN = "afzeng.ca"
SUBDOMAINS = ("ptt-api", "ptt-livekit")
DEFAULT_RESULT_PATH = "familyptt-dns-r11-result.json"
DEFAULT_EGRESS_ECHO_URLS = (
    "https://api.ipify.org",
    "https://ipv4.icanhazip.com",
)
CGNAT_NETWORK = ipaddress.IPv4Network("100.64.0.0/10")


def validate_public_ipv4(value):
    text = str(value or "").strip()
    try:
        addr = ipaddress.IPv4Address(text)
    except ValueError:
        raise RuntimeError(f"Target is not a valid IPv4 address: {text!r}") from None

    if (
        not addr.is_global
        or addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or addr in CGNAT_NETWORK
    ):
        raise RuntimeError(f"Target IPv4 is not globally routable: {text}")
    return str(addr)


def fetch_text_url(url, timeout=10):
    if not str(url).startswith("https://"):
        raise RuntimeError(f"Egress echo endpoint must use HTTPS: {url}")
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "text/plain",
            "User-Agent": "AFZ-FamilyPTT-DDNS/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", "replace").strip()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Egress echo HTTP error ({url}): HTTP_{exc.code}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Egress echo unreachable ({url}): {exc.reason}") from None


def detect_egress_ipv4(echo_urls=None, fetcher=fetch_text_url):
    urls = tuple(echo_urls or DEFAULT_EGRESS_ECHO_URLS)
    if len(urls) < 2:
        raise RuntimeError("At least two independent HTTPS IPv4 echo endpoints are required")

    observed = []
    for url in urls:
        ip = validate_public_ipv4(fetcher(url))
        observed.append((url, ip))

    unique_ips = {ip for _, ip in observed}
    if len(unique_ips) != 1:
        summary = ", ".join(f"{url}={ip}" for url, ip in observed)
        raise RuntimeError(f"Egress IPv4 consensus failed across sources: {summary}")
    return next(iter(unique_ips))


def make_porkbun_api_caller(api_key, secret, base_url=BASE, timeout=20):
    def api_call(method, path, payload=None, idempotency_key=None):
        headers = {
            "Accept": "application/json",
            "X-API-Key": api_key,
            "X-Secret-API-Key": secret,
        }
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        request = urllib.request.Request(
            base_url + path, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                body = json.loads(raw)
                code = body.get("code") or f"HTTP_{exc.code}"
            except Exception:
                code = f"HTTP_{exc.code}"
            raise RuntimeError(f"Porkbun API error: {code}") from None

    return api_call


def require_success(response, operation):
    if response.get("status") != "SUCCESS":
        raise RuntimeError(f"{operation} failed: {response.get('code', 'UNKNOWN')}")
    if response.get("wouldSucceed") is False:
        raise RuntimeError(f"{operation} dry-run rejected")


def read_zone(api_call, domain=DOMAIN):
    response = api_call("GET", f"/dns/retrieve/{domain}")
    require_success(response, "read AFZ zone")
    if response.get("sandbox"):
        raise RuntimeError("Sandbox credentials cannot verify the production zone")
    records = response.get("records")
    if not isinstance(records, list) or not records:
        raise RuntimeError("The production zone did not contain a record list")
    return sorted(records, key=lambda row: str(row.get("id", "")))


def resolve_apex_ipv4(zone_records, domain=DOMAIN):
    apex = [
        row
        for row in zone_records
        if row.get("type") == "A"
        and str(row.get("name", "")).rstrip(".").lower() == domain.lower()
    ]
    if len(apex) != 1:
        raise RuntimeError(
            f"Expected exactly one apex A record for {domain}; found {len(apex)}"
        )
    return validate_public_ipv4(apex[0].get("content"))


def validate_record(record, hostname):
    if (record.get("type") != "A"
            or str(record.get("name", "")).rstrip(".").lower() != hostname.lower()
            or not str(record.get("id", "")).isdigit()):
        raise RuntimeError(f"Unexpected A record identity for {hostname}")
    validate_public_ipv4(record.get("content"))
    return str(record["id"])


def provision_record(api_call, subdomain, target_ipv4, expected_id, domain=DOMAIN, dry_run=False):
    lookup_path = f"/dns/retrieveByNameType/{domain}/A/{subdomain}"
    current = api_call("GET", lookup_path)
    require_success(current, f"retrieve {subdomain}")
    if current.get("sandbox"):
        raise RuntimeError("Sandbox credentials cannot verify the production zone")
    records = current.get("records") or []

    if len(records) != 1:
        raise RuntimeError(f"Expected exactly one A record for {subdomain}")

    rec = records[0]
    before_ip = validate_public_ipv4(rec.get("content"))
    record_id = validate_record(rec, f"{subdomain}.{domain}")
    if record_id != expected_id:
        raise RuntimeError(f"Record identity changed for {subdomain}")
    ttl = int(rec.get("ttl", 600)) or 600

    if before_ip == target_ipv4:
        action = "unchanged"
    elif dry_run:
        action = "would_edit"
    else:
        live_payload = {
            "name": subdomain,
            "type": "A",
            "content": target_ipv4,
            "ttl": ttl,
        }
        if isinstance(rec.get("notes"), str):
            live_payload["notes"] = rec["notes"]
        changed = api_call(
            "POST",
            f"/dns/edit/{domain}/{record_id}",
            live_payload,
            f"familyptt-ddns-sync-{subdomain}-{target_ipv4}",
        )
        require_success(changed, f"edit {subdomain}")
        action = "edited"

    verified_ip = target_ipv4
    if not dry_run:
        verified = api_call("GET", lookup_path)
        require_success(verified, f"verify {subdomain}")
        if verified.get("sandbox"):
            raise RuntimeError("Sandbox credentials cannot verify the production zone")
        verified_records = verified.get("records") or []
        if (
            len(verified_records) != 1
            or validate_record(verified_records[0], f"{subdomain}.{domain}") != expected_id
            or verified_records[0].get("content") != target_ipv4
        ):
            raise RuntimeError(f"Authoritative verification failed for {subdomain}")
        verified_ip = verified_records[0].get("content")

    return {
        "host": f"{subdomain}.{domain}",
        "record_id": record_id,
        "type": "A",
        "before": before_ip,
        "content": verified_ip if not dry_run else target_ipv4,
        "ttl": ttl,
        "action": action,
        "verified": not dry_run,
    }


def run_sync(
    *,
    api_key,
    secret,
    mode="apex",
    target_ipv4=None,
    dry_run=False,
    domain=DOMAIN,
    subdomains=SUBDOMAINS,
    echo_urls=None,
    api_call=None,
    echo_fetcher=fetch_text_url,
):
    result = {
        "status": "ERROR",
        "classification": "PORKBUN_DNS_PROVISION_FAILED",
        "domain": domain,
        "mode": mode,
        "targetIpv4": None,
        "dryRun": bool(dry_run),
        "records": [],
        "secretValuesLogged": False,
        "scope": list(subdomains),
    }

    if api_call is None:
        if not api_key or not secret:
            result["classification"] = "PORKBUN_CREDENTIALS_REQUIRED"
            result["error"] = "Required Porkbun credentials are not configured"
            return 20, result
        api_call = make_porkbun_api_caller(api_key, secret)

    try:
        before_zone = read_zone(api_call, domain=domain)

        if mode == "egress":
            resolved_target = detect_egress_ipv4(
                echo_urls=echo_urls, fetcher=echo_fetcher
            )
        elif mode == "explicit":
            resolved_target = validate_public_ipv4(target_ipv4)
        elif mode == "apex":
            resolved_target = resolve_apex_ipv4(before_zone, domain=domain)
        else:
            raise RuntimeError(f"Unsupported DDNS sync mode: {mode}")

        result["targetIpv4"] = resolved_target
        target_fqdns = {f"{sub}.{domain}".lower() for sub in subdomains}

        # Check the complete pair before permitting even the first edit.
        ids = {}
        for host in target_fqdns:
            matches = [row for row in before_zone if row.get("type") == "A"
                       and str(row.get("name", "")).rstrip(".").lower() == host]
            if len(matches) != 1:
                raise RuntimeError(f"Expected exactly one A record for {host}")
            ids[host] = validate_record(matches[0], host)
        if len(set(ids.values())) != len(target_fqdns):
            raise RuntimeError("Managed DNS record IDs are not distinct")

        for subdomain in subdomains:
            record_result = provision_record(
                api_call,
                subdomain,
                resolved_target,
                expected_id=ids[f"{subdomain}.{domain}".lower()],
                domain=domain,
                dry_run=dry_run,
            )
            result["records"].append(record_result)

        if not dry_run:
            after_zone = read_zone(api_call, domain=domain)
            other_before = [
                row
                for row in before_zone
                if row.get("type") != "A" or str(row.get("name", "")).rstrip(".").lower() not in target_fqdns
            ]
            other_after = [
                row
                for row in after_zone
                if row.get("type") != "A" or str(row.get("name", "")).rstrip(".").lower() not in target_fqdns
            ]
            if other_after != other_before:
                raise RuntimeError(
                    "Unrelated zone records changed during FamilyPTT DNS sync"
                )

        result["status"] = "SUCCESS"
        result["classification"] = (
            "PORKBUN_DNS_DRY_RUN_VERIFIED"
            if dry_run
            else "PORKBUN_DNS_PROVISIONED_VERIFIED"
        )
        return 0, result
    except Exception as exc:
        result["error"] = str(exc)[:300]
        return 1, result


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Guarded Porkbun DNS/DDNS sync for FamilyPTT subdomains."
    )
    parser.add_argument(
        "--detect-egress-ip",
        action="store_true",
        help="Discover current home public IPv4 via two-source HTTPS echo consensus.",
    )
    parser.add_argument(
        "--target-ip",
        default=None,
        help="Explicit globally routable target IPv4 (overrides apex lookup).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read and validate target/records without editing Porkbun DNS.",
    )
    parser.add_argument(
        "--result-path",
        default=os.environ.get("FAMILYPTT_DNS_RESULT_PATH", DEFAULT_RESULT_PATH),
        help="Path to write sanitized JSON result (use '-' to skip writing a file).",
    )
    parser.add_argument(
        "--print-result",
        action="store_true",
        help="Print the sanitized JSON result to stdout.",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    env_mode = os.environ.get("FAMILYPTT_DDNS_MODE", "").strip().lower()
    env_target = os.environ.get("FAMILYPTT_TARGET_IPV4", "").strip()
    env_echo_urls = [
        u.strip()
        for u in os.environ.get("FAMILYPTT_EGRESS_ECHO_URLS", "").split(",")
        if u.strip()
    ]

    if args.detect_egress_ip or env_mode == "egress":
        mode = "egress"
        target_ipv4 = None
    elif args.target_ip or env_target:
        mode = "explicit"
        target_ipv4 = args.target_ip or env_target
    else:
        mode = "apex"
        target_ipv4 = None

    code, result = run_sync(
        api_key=os.environ.get("PORKBUN_API_KEY", ""),
        secret=os.environ.get("PORKBUN_SECRET_API_KEY", ""),
        mode=mode,
        target_ipv4=target_ipv4,
        dry_run=args.dry_run,
        echo_urls=env_echo_urls or None,
    )

    if args.result_path and args.result_path != "-":
        with open(args.result_path, "w", encoding="utf-8") as handle:
            json.dump(result, handle, separators=(",", ":"))
    if args.print_result:
        print(json.dumps(result, separators=(",", ":")))
    return code


if __name__ == "__main__":
    sys.exit(main())
