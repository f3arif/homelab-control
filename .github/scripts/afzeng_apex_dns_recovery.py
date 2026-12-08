#!/usr/bin/env python3
"""Repair the single AFZ Engineering apex A record through existing Porkbun access."""

import argparse
import json
import os
from pathlib import Path

from familyptt_porkbun_dns_r11 import api_call, require_success

DOMAIN = "afzeng.ca"
PREVIOUS_ADDRESS = "99.234.194.100"
CURRENT_ADDRESS = "99.235.197.19"
RESULT_PATH = Path("afzeng-apex-dns-20261208-result.json")


def read_zone():
    response = api_call("GET", f"/dns/retrieve/{DOMAIN}")
    require_success(response, "read AFZ zone")
    if response.get("sandbox"):
        raise RuntimeError("Sandbox credentials cannot verify the production zone")
    records = response.get("records")
    if not isinstance(records, list) or not records:
        raise RuntimeError("The production zone did not contain a record list")
    return sorted(records, key=lambda row: str(row.get("id", "")))


def recover(apply=False):
    before = read_zone()
    apex = [
        row for row in before
        if row.get("type") == "A" and row.get("name", "").rstrip(".").lower() == DOMAIN
    ]
    aliases = [
        row for row in before
        if row.get("type") == "CNAME"
        and row.get("name", "").rstrip(".").lower() == f"www.{DOMAIN}"
    ]
    if len(apex) != 1:
        raise RuntimeError("Expected exactly one apex A record")
    if len(aliases) != 1 or aliases[0].get("content", "").rstrip(".").lower() != DOMAIN:
        raise RuntimeError("The www alias requires review")

    record = apex[0]
    if record.get("content") not in (PREVIOUS_ADDRESS, CURRENT_ADDRESS):
        raise RuntimeError("The apex address changed since the owner's recovery request")
    record_id = str(record.get("id", ""))
    if not record_id.isdigit():
        raise RuntimeError("The apex record identifier is invalid")
    ttl = int(record.get("ttl", 0))
    if ttl <= 0:
        raise RuntimeError("The apex TTL is invalid")

    result = {
        "domain": DOMAIN,
        "record_id": record_id,
        "before": record["content"],
        "after": CURRENT_ADDRESS,
        "ttl": ttl,
        "www": f"www.{DOMAIN}",
        "action": "unchanged",
        "verified": False,
    }
    if record["content"] == CURRENT_ADDRESS:
        result["verified"] = True
        return result
    result["action"] = "planned"
    if not apply:
        return result

    if read_zone() != before:
        raise RuntimeError("The zone changed before the guarded edit")
    payload = {"name": "", "type": "A", "content": CURRENT_ADDRESS, "ttl": ttl}
    if isinstance(record.get("notes"), str):
        payload["notes"] = record["notes"]
    response = api_call(
        "POST",
        f"/dns/edit/{DOMAIN}/{record_id}",
        payload,
        f"afzeng-apex-recovery-20261208-{CURRENT_ADDRESS}",
    )
    require_success(response, "edit AFZ apex")
    after = read_zone()
    updated = [row for row in after if str(row.get("id", "")) == record_id]
    if (
        len(updated) != 1
        or updated[0].get("type") != "A"
        or updated[0].get("name", "").rstrip(".").lower() != DOMAIN
        or updated[0].get("content") != CURRENT_ADDRESS
        or int(updated[0].get("ttl", 0)) != ttl
    ):
        raise RuntimeError("The apex edit requires independent verification")
    other_before = [row for row in before if str(row.get("id", "")) != record_id]
    other_after = [row for row in after if str(row.get("id", "")) != record_id]
    if other_after != other_before:
        raise RuntimeError("Other zone records changed during recovery")
    result.update(action="edited", verified=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    result = {"status": "ERROR", "verified": False}
    try:
        if not os.environ.get("PORKBUN_API_KEY") or not os.environ.get("PORKBUN_SECRET_API_KEY"):
            raise RuntimeError("Required existing Porkbun credentials are unavailable")
        result = {"status": "SUCCESS", **recover(apply=args.apply)}
    except RuntimeError as exc:
        result["error"] = str(exc)[:300]
    except Exception as exc:
        result["error"] = f"Recovery stopped with {type(exc).__name__}"
    RESULT_PATH.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "SUCCESS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
