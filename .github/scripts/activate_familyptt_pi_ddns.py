#!/usr/bin/env python3
"""Activate the existing FamilyPTT Pi cron after a read-only Porkbun check."""

import getpass
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
import tempfile
import time
import warnings

from familyptt_porkbun_dns_r11 import run_sync


def install_credentials(destination, api_key, secret_key):
    fd, pending = tempfile.mkstemp(prefix=".porkbun-", dir=destination.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(f"PORKBUN_API_KEY={shlex.quote(api_key)}\n")
            stream.write(f"PORKBUN_SECRET_API_KEY={shlex.quote(secret_key)}\n")
            stream.flush()
            os.fsync(stream.fileno())
        # An existing file, including one another operator just installed, wins.
        os.link(pending, destination)
    finally:
        os.unlink(pending)


def next_scheduled_result(result_path, started_ns):
    deadline = time.monotonic() + 420
    while time.monotonic() < deadline:
        try:
            with result_path.open(encoding="utf-8") as stream:
                finished_ns = os.fstat(stream.fileno()).st_mtime_ns
                if finished_ns >= started_ns:
                    result = json.load(stream)
                    if (isinstance(result, dict) and result.get("dryRun") is False
                            and result.get("mode") == "egress"
                            and result.get("status") == "SUCCESS"
                            and result.get("classification") == "PORKBUN_DNS_PROVISIONED_VERIFIED"):
                        return result, finished_ns
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        time.sleep(5)
    return None


def main():
    directory = Path(__file__).resolve().parent
    credentials = directory / "porkbun.env"
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        sys.exit("Open an interactive Pi terminal or connect with ssh -t.")

    if os.path.lexists(credentials):
        info = credentials.lstat()
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != os.getuid():
            sys.exit("The existing porkbun.env must be a regular file owned by you with permissions 0600.")
    else:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            api_key = getpass.getpass("Porkbun API key (hidden): ")
            secret_key = getpass.getpass("Porkbun secret key (hidden): ")
        if not (api_key and secret_key):
            sys.exit("Both values are required. The Pi is still inactive.")

        code, check = run_sync(api_key=api_key, secret=secret_key, mode="egress", dry_run=True)
        if code or check.get("classification") != "PORKBUN_DNS_DRY_RUN_VERIFIED":
            sys.exit("The read-only Porkbun check failed. Check both keys and DNS access for afzeng.ca.")
        install_credentials(credentials, api_key, secret_key)
        del api_key, secret_key
        print("Porkbun accepted the keys. The Pi credentials are active.", flush=True)

    print("Waiting up to seven minutes for the next five-minute cron run.", flush=True)
    started_ns = time.time_ns()
    observed = next_scheduled_result(directory / "last-result.json", started_ns)
    if observed is None:
        sys.exit("The credential file is present. A successful scheduled run is still unverified.")
    result, finished_ns = observed
    try:
        journal = subprocess.run(
            ["journalctl", "-u", "cron.service", "--no-pager", "-o", "cat",
             "--since", f"@{started_ns // 10**9}", "--until", f"@{finished_ns // 10**9 + 1}",
             "--grep", "AFZ_FAMILYPTT_PORKBUN_DDNS_V1"],
            capture_output=True, text=True, timeout=10,
        )
        cron_entry = f"CMD ({directory}/run-ddns.sh # AFZ_FAMILYPTT_PORKBUN_DDNS_V1)"
        cron_confirmed = journal.returncode == 0 and cron_entry in journal.stdout
    except (OSError, subprocess.TimeoutExpired):
        cron_confirmed = False
    print(f"FamilyPTT DDNS verified both records at {result['targetIpv4']}.")
    if not cron_confirmed:
        sys.exit("The cron journal could not confirm the scheduled invocation.")
    print("The cron journal confirms the scheduled invocation.")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError, getpass.GetPassWarning):
        sys.exit("Input or verification was interrupted.")
    except FileExistsError:
        sys.exit("A credential file was installed concurrently. Run the command again to verify cron.")
