"""Offline checks for the ZBook and its GitHub workflow. No real DNS calls."""

import json
import unittest
from unittest.mock import patch

import familyptt_home_ddns as home
import familyptt_porkbun_dns_r11 as dns
from test_familyptt_porkbun_dns_r11 import FakePorkbun, sample_zone

OLD = "99.235.196.86"
NEW = "99.235.210.77"


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.wan = self.mock("detect_egress_ipv4", return_value=NEW)
        self.lookup = self.mock("public_address", return_value=NEW)
        self.verify = self.mock("verify_edge")
        self.run = self.mock("subprocess.run")
        self.mock("time.time", return_value=1800000000)

    def mock(self, name, **kwargs):
        p = patch("familyptt_home_ddns." + name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def test_unchanged_skips_dispatch(self):
        home.check_home()
        self.assertEqual(self.lookup.call_count, 2)
        self.run.assert_not_called()

    def test_one_drift_dispatches_exact_target_once(self):
        self.lookup.side_effect = [NEW, OLD]
        home.check_home()
        self.verify.assert_called_once_with(NEW)
        self.run.assert_called_once_with(
            ["gh", "workflow", "run", home.WORKFLOW, "--repo", "f3arif/homelab-control",
             "--ref", "main", "-f", f"home_ipv4={NEW}", "-f", "observed_at=1800000000"],
            check=True, timeout=40,
        )

    def test_dry_run_never_dispatches(self):
        self.lookup.return_value = OLD
        home.check_home(verify=True, dry_run=True)
        self.verify.assert_called_once_with(NEW)
        self.run.assert_not_called()

    def test_failed_consensus_dns_or_https_never_dispatches(self):
        for dependency in (self.wan, self.lookup, self.verify):
            dependency.side_effect = RuntimeError("unavailable")
            with self.assertRaises(RuntimeError):
                home.check_home(verify=True)
            dependency.side_effect = None
        self.run.assert_not_called()

    def test_reject_untrusted_observation_before_network(self):
        for ip, timestamp in [(NEW, ""), (NEW, "1799999399"), (NEW, "1800000061"),
                              (NEW, "0.1"), ("100.64.0.2", "1800000000"),
                              ("", "1800000000"), (NEW + "\n", "1800000000")]:
            with self.assertRaises(RuntimeError):
                home.validate_observation(ip, timestamp)
        self.verify.assert_not_called()
        home.validate_observation(NEW, "1799999900")
        self.verify.assert_called_once_with(NEW)


class SafetyTests(unittest.TestCase):
    @patch.object(home, "fetch_text_url")
    def test_exact_single_dns_answer_required(self, fetch):
        host = home.HOSTS[0]
        a = {"type": 1, "name": host + ".", "data": NEW}
        for rows in ([], [a, a], [dict(a, type=5)], [dict(a, name="other.example")]):
            fetch.return_value = json.dumps({"Status": 0, "Answer": rows})
            with self.assertRaises(RuntimeError):
                home.public_address(host)
        fetch.return_value = json.dumps({"Status": 0, "Answer": [a]})
        self.assertEqual(home.public_address(host), NEW)

    @patch.object(home.subprocess, "run")
    def test_verify_real_hostnames_at_candidate_address(self, run):
        run.return_value.stdout = '{"update":{"versionCode":27}}\n200'
        with self.assertRaises(RuntimeError):
            home.verify_edge(NEW)  # A manifest is not a LiveKit health response.
        for host, call in zip(home.HOSTS, run.call_args_list, strict=True):
            cmd = call.args[0]
            self.assertIn(f"{host}:443:{NEW}", cmd)
            self.assertTrue(cmd[-1].startswith(f"https://{host}/"))
            self.assertNotIn("--insecure", cmd)

    def test_changed_home_ip_then_repeated_run(self):
        fake = FakePorkbun(sample_zone(apex_ip=OLD, api_ip=OLD, lk_ip=NEW))
        before = sample_zone(apex_ip=OLD)[:2]
        for expected in (["edited", "unchanged"], ["unchanged", "unchanged"]):
            code, result = dns.run_sync(api_key="", secret="", mode="explicit",
                                        target_ipv4=NEW, api_call=fake)
            self.assertEqual(code, 0)
            self.assertEqual([r["action"] for r in result["records"]], expected)
        self.assertEqual(fake.records[:2], before)
        writes = [path for method, path, *_ in fake.calls if method == "POST"]
        self.assertEqual(writes, ["/dns/edit/afzeng.ca/201"])

    def test_wrong_lookup_id_rejected_before_edit(self):
        fake = FakePorkbun(sample_zone())

        def incorrect_lookup(method, path, *args):
            result = fake(method, path, *args)
            if path.endswith("/A/ptt-api"):
                result["records"][0]["id"] = "100"
            return result

        code, _ = dns.run_sync(api_key="", secret="", mode="explicit",
                               target_ipv4=NEW, api_call=incorrect_lookup)
        self.assertEqual(code, 1)
        self.assertFalse(any(method == "POST" for method, *_ in fake.calls))

    def test_missing_or_duplicate_second_record_stops_before_first_edit(self):
        for zone in (sample_zone()[:-1], sample_zone() + sample_zone()[-1:]):
            fake = FakePorkbun(zone)
            code, _ = dns.run_sync(api_key="", secret="", mode="explicit",
                                   target_ipv4=NEW, api_call=fake)
            self.assertEqual(code, 1)
            self.assertFalse(any(method == "POST" for method, *_ in fake.calls))


if __name__ == "__main__":
    unittest.main()
