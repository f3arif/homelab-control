#!/usr/bin/env python3
import json
import os
import sys
import urllib.error
import urllib.request

BASE = "https://api.porkbun.com/api/json/v3"
DOMAIN = "afzeng.ca"
PREVIOUS_TARGET = "99.234.194.100"
TARGET = "99.235.196.86"
SUBDOMAINS = ("ptt-api", "ptt-livekit")
RESULT_PATH = "familyptt-dns-r11-result.json"

API_KEY = os.environ.get("PORKBUN_API_KEY", "")
SECRET = os.environ.get("PORKBUN_SECRET_API_KEY", "")

result = {
    "status": "ERROR",
    "classification": "PORKBUN_DNS_PROVISION_FAILED",
    "domain": DOMAIN,
    "targetIpv4": TARGET,
    "records": [],
    "secretValuesLogged": False,
    "scope": list(SUBDOMAINS),
}


def save_result():
    with open(RESULT_PATH, "w", encoding="utf-8") as handle:
        json.dump(result, handle, separators=(",", ":"))


def api_call(method, path, payload=None, idempotency_key=None):
    headers = {
        "Accept": "application/json",
        "X-API-Key": API_KEY,
        "X-Secret-API-Key": SECRET,
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key

    request = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw)
            code = body.get("code") or f"HTTP_{exc.code}"
        except Exception:
            code = f"HTTP_{exc.code}"
        raise RuntimeError(f"Porkbun API error: {code}") from None


def require_success(response, operation):
    if response.get("status") != "SUCCESS":
        raise RuntimeError(f"{operation} failed: {response.get('code', 'UNKNOWN')}")
    if response.get("wouldSucceed") is False:
        raise RuntimeError(f"{operation} dry-run rejected")


def read_zone():
    response = api_call("GET", f"/dns/retrieve/{DOMAIN}")
    require_success(response, "read AFZ zone")
    if response.get("sandbox"):
        raise RuntimeError("Sandbox credentials cannot verify the production zone")
    records = response.get("records")
    if not isinstance(records, list) or not records:
        raise RuntimeError("The production zone did not contain a record list")
    return sorted(records, key=lambda row: str(row.get("id", "")))


def provision_record(subdomain):
    lookup_path = f"/dns/retrieveByNameType/{DOMAIN}/A/{subdomain}"
    current = api_call("GET", lookup_path)
    require_success(current, f"retrieve {subdomain}")
    if current.get("sandbox"):
        raise RuntimeError("Sandbox credentials cannot verify the production zone")
    records = current.get("records") or []

    if len(records) != 1:
        raise RuntimeError(f"Expected exactly one A record for {subdomain}")

    rec = records[0]
    if rec.get("content") not in (PREVIOUS_TARGET, TARGET):
        raise RuntimeError(
            f"Unexpected existing A record for {subdomain}: {rec.get('content')}"
        )

    action = "unchanged"
    record_id = str(rec.get("id", ""))
    if not record_id.isdigit():
        raise RuntimeError(f"Invalid record id for {subdomain}")
    ttl = int(rec.get("ttl", 600)) or 600

    if rec.get("content") == TARGET:
        pass
    else:
        live_payload = {
            "name": subdomain,
            "type": "A",
            "content": TARGET,
            "ttl": ttl,
        }
        if isinstance(rec.get("notes"), str):
            live_payload["notes"] = rec["notes"]
        changed = api_call(
            "POST",
            f"/dns/edit/{DOMAIN}/{record_id}",
            live_payload,
            f"familyptt-dns-recovery-20261210-{subdomain}-{TARGET}",
        )
        require_success(changed, f"edit {subdomain}")
        action = "edited"

    verified = api_call("GET", lookup_path)
    require_success(verified, f"verify {subdomain}")
    verified_records = verified.get("records") or []
    if len(verified_records) != 1 or verified_records[0].get("content") != TARGET:
        raise RuntimeError(f"Authoritative verification failed for {subdomain}")

    result["records"].append(
        {
            "host": f"{subdomain}.{DOMAIN}",
            "record_id": record_id,
            "type": "A",
            "before": rec.get("content"),
            "content": TARGET,
            "ttl": ttl,
            "action": action,
            "verified": True,
        }
    )


def main():
    if not API_KEY or not SECRET:
        result["classification"] = "PORKBUN_CREDENTIALS_REQUIRED"
        result["error"] = "Required Porkbun GitHub secrets are not configured"
        save_result()
        return 20

    try:
        before_zone = read_zone()
        apex = [
            row
            for row in before_zone
            if row.get("type") == "A"
            and row.get("name", "").rstrip(".").lower() == DOMAIN
        ]
        if len(apex) != 1 or apex[0].get("content") != TARGET:
            raise RuntimeError("Apex afzeng.ca A record does not match target IP")

        target_fqdns = {f"{sub}.{DOMAIN}" for sub in SUBDOMAINS}
        for subdomain in SUBDOMAINS:
            provision_record(subdomain)

        after_zone = read_zone()
        other_before = [
            row
            for row in before_zone
            if row.get("name", "").rstrip(".").lower() not in target_fqdns
        ]
        other_after = [
            row
            for row in after_zone
            if row.get("name", "").rstrip(".").lower() not in target_fqdns
        ]
        if other_after != other_before:
            raise RuntimeError("Unrelated zone records changed during FamilyPTT DNS recovery")

        result["status"] = "SUCCESS"
        result["classification"] = "PORKBUN_DNS_PROVISIONED_VERIFIED"
        save_result()
        return 0
    except Exception as exc:
        result["error"] = str(exc)[:300]
        save_result()
        return 1


if __name__ == "__main__":
    sys.exit(main())
