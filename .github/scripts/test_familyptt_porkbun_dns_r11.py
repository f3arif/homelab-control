#!/usr/bin/env python3
"""Offline unit tests for familyptt_porkbun_dns_r11.py (zero network calls)."""

import copy
import importlib.util
import pathlib
import unittest

SCRIPT_PATH = pathlib.Path(__file__).with_name("familyptt_porkbun_dns_r11.py")
SPEC = importlib.util.spec_from_file_location("familyptt_porkbun_dns_r11", SCRIPT_PATH)
MOD = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MOD)


class FakePorkbun:
    def __init__(self, records, *, sandbox=False, mutate_unrelated_on_edit=False):
        self.records = copy.deepcopy(records)
        self.sandbox = sandbox
        self.mutate_unrelated_on_edit = mutate_unrelated_on_edit
        self.calls = []

    def __call__(self, method, path, payload=None, idempotency_key=None):
        self.calls.append((method, path, payload, idempotency_key))
        if method == "GET" and path == "/dns/retrieve/afzeng.ca":
            return {
                "status": "SUCCESS",
                "sandbox": self.sandbox,
                "records": copy.deepcopy(self.records),
            }
        if method == "GET" and path.startswith("/dns/retrieveByNameType/afzeng.ca/A/"):
            sub = path.rsplit("/", 1)[-1]
            fqdn = f"{sub}.afzeng.ca"
            matched = [
                copy.deepcopy(r)
                for r in self.records
                if r.get("type") == "A" and r.get("name") == fqdn
            ]
            return {"status": "SUCCESS", "sandbox": self.sandbox, "records": matched}
        if method == "POST" and path.startswith("/dns/edit/afzeng.ca/"):
            rec_id = path.rsplit("/", 1)[-1]
            for r in self.records:
                if str(r.get("id")) == rec_id:
                    r["content"] = payload["content"]
                    r["ttl"] = str(payload["ttl"])
                    if "notes" in payload:
                        r["notes"] = payload["notes"]
                    break
            if self.mutate_unrelated_on_edit:
                for r in self.records:
                    if r.get("name") == "www.afzeng.ca":
                        r["content"] = "tampered.invalid"
            return {"status": "SUCCESS"}
        raise AssertionError(f"Unexpected Porkbun API call: {method} {path}")


def sample_zone(apex_ip="99.235.196.86", api_ip="99.235.196.86", lk_ip="99.235.196.86"):
    return [
        {"id": "100", "name": "afzeng.ca", "type": "A", "content": apex_ip, "ttl": "600"},
        {"id": "101", "name": "www.afzeng.ca", "type": "CNAME", "content": "afzeng.ca", "ttl": "600"},
        {"id": "201", "name": "ptt-api.afzeng.ca", "type": "A", "content": api_ip, "ttl": "600", "notes": "familyptt"},
        {"id": "202", "name": "ptt-livekit.afzeng.ca", "type": "A", "content": lk_ip, "ttl": "600"},
    ]


class FamilyPttPorkbunDdnsTests(unittest.TestCase):
    def test_apex_mode_unchanged_issues_zero_writes(self):
        fake = FakePorkbun(sample_zone())
        code, res = MOD.run_sync(api_key="k", secret="s", mode="apex", api_call=fake)
        self.assertEqual(code, 0)
        self.assertEqual(res["classification"], "PORKBUN_DNS_PROVISIONED_VERIFIED")
        self.assertEqual(res["targetIpv4"], "99.235.196.86")
        self.assertEqual([r["action"] for r in res["records"]], ["unchanged", "unchanged"])
        self.assertFalse(any(m == "POST" for m, *_ in fake.calls))

    def test_apex_mode_updates_drifted_subdomains_and_preserves_notes(self):
        fake = FakePorkbun(sample_zone(apex_ip="99.235.200.42", api_ip="99.235.196.86", lk_ip="99.235.196.86"))
        code, res = MOD.run_sync(api_key="k", secret="s", mode="apex", api_call=fake)
        self.assertEqual(code, 0)
        self.assertEqual(res["classification"], "PORKBUN_DNS_PROVISIONED_VERIFIED")
        self.assertEqual(res["targetIpv4"], "99.235.200.42")
        self.assertEqual([r["action"] for r in res["records"]], ["edited", "edited"])
        posts = [c for c in fake.calls if c[0] == "POST"]
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0][2]["notes"], "familyptt")
        self.assertNotIn("notes", posts[1][2])
        # Apex and www remain completely untouched.
        self.assertEqual(fake.records[0]["content"], "99.235.200.42")
        self.assertEqual(fake.records[1]["content"], "afzeng.ca")

    def test_egress_consensus_mode_edits_when_both_sources_agree(self):
        fake = FakePorkbun(sample_zone(apex_ip="99.235.196.86", api_ip="99.235.196.86", lk_ip="99.235.196.86"))
        answers = {
            "https://api.ipify.org": "99.235.210.77",
            "https://ipv4.icanhazip.com": "99.235.210.77",
        }
        code, res = MOD.run_sync(
            api_key="k",
            secret="s",
            mode="egress",
            api_call=fake,
            echo_fetcher=lambda url: answers[url],
        )
        self.assertEqual(code, 0)
        self.assertEqual(res["targetIpv4"], "99.235.210.77")
        self.assertEqual([r["action"] for r in res["records"]], ["edited", "edited"])
        # Apex record must NOT be mutated by FamilyPTT DDNS script.
        self.assertEqual(fake.records[0]["content"], "99.235.196.86")

    def test_egress_consensus_fails_closed_on_disagreement(self):
        fake = FakePorkbun(sample_zone())
        answers = {
            "https://api.ipify.org": "99.235.210.77",
            "https://ipv4.icanhazip.com": "99.235.210.78",
        }
        code, res = MOD.run_sync(
            api_key="k",
            secret="s",
            mode="egress",
            api_call=fake,
            echo_fetcher=lambda url: answers[url],
        )
        self.assertEqual(code, 1)
        self.assertIn("consensus failed", res["error"])
        self.assertFalse(any(m == "POST" for m, *_ in fake.calls))

    def test_rejects_non_global_ipv4_targets(self):
        for bad_ip in ("10.0.0.1", "192.168.50.68", "100.71.26.69", "127.0.0.1", "169.254.1.1", "not-an-ip"):
            fake = FakePorkbun(sample_zone())
            code, res = MOD.run_sync(
                api_key="k", secret="s", mode="explicit", target_ipv4=bad_ip, api_call=fake
            )
            self.assertEqual(code, 1, f"Expected failure for {bad_ip}")
            self.assertFalse(any(m == "POST" for m, *_ in fake.calls))

    def test_dry_run_reports_would_edit_without_writes(self):
        fake = FakePorkbun(sample_zone(apex_ip="99.235.200.42", api_ip="99.235.196.86", lk_ip="99.235.200.42"))
        code, res = MOD.run_sync(api_key="k", secret="s", mode="apex", dry_run=True, api_call=fake)
        self.assertEqual(code, 0)
        self.assertEqual(res["classification"], "PORKBUN_DNS_DRY_RUN_VERIFIED")
        self.assertEqual([r["action"] for r in res["records"]], ["would_edit", "unchanged"])
        self.assertFalse(any(m == "POST" for m, *_ in fake.calls))

    def test_rejects_sandbox_credentials(self):
        fake = FakePorkbun(sample_zone(), sandbox=True)
        code, res = MOD.run_sync(api_key="k", secret="s", mode="apex", api_call=fake)
        self.assertEqual(code, 1)
        self.assertIn("Sandbox", res["error"])

    def test_detects_unrelated_zone_mutation(self):
        fake = FakePorkbun(
            sample_zone(apex_ip="99.235.200.42", api_ip="99.235.196.86", lk_ip="99.235.196.86"),
            mutate_unrelated_on_edit=True,
        )
        code, res = MOD.run_sync(api_key="k", secret="s", mode="apex", api_call=fake)
        self.assertEqual(code, 1)
        self.assertIn("Unrelated zone records changed", res["error"])

    def test_missing_credentials_returns_code_20(self):
        code, res = MOD.run_sync(api_key="", secret="", mode="apex")
        self.assertEqual(code, 20)
        self.assertEqual(res["classification"], "PORKBUN_CREDENTIALS_REQUIRED")
        self.assertFalse(res["secretValuesLogged"])


if __name__ == "__main__":
    unittest.main()
