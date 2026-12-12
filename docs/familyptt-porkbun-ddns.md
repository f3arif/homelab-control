# FamilyPTT dynamic DNS

The ZBook checks the home IPv4 and both public FamilyPTT A records every five
minutes. When either record differs, the ZBook sends the observed IPv4 and
observation time to the R11 GitHub Actions workflow on main. Only that workflow
uses the existing Porkbun Actions secrets. No extra provider key is needed.

## How it works

1. The ZBook must get the same public IPv4 from ipify and icanhazip. Google DNS
   over HTTPS must return one direct A answer for each managed host.
2. If the answers match, the check ends locally. On drift, the checker connects
   to the proposed IPv4 over HTTPS with each original hostname and certificate
   validation. It expects the app update manifest and a healthy LiveKit response.
3. GitHub independently repeats both HTTPS checks from outside the LAN. It rejects
   observations older than ten minutes or more than one minute in the future.
   The address must be a public IPv4. Only a dispatch against main can run the
   provider step. A PR or push runs offline tests only.
4. The provider helper checks both existing records before editing, preserves
   record IDs, TTLs and notes, then verifies the DNS provider state. Only
   `ptt-api.afzeng.ca` and `ptt-livekit.afzeng.ca` A records are managed. Apex
   and www are independent. The Actions summary replaces recurring comments on
   the closed provisioning issue. The standalone CLI still supports apex mode.

## Install or restore the ZBook timer

Run as the normal user from a reviewed checkout of main. The host requires
Python 3.10+, curl, and an authenticated GitHub CLI allowed to dispatch this
workflow. Its user systemd manager must run after logout and reboot. Check
`loginctl show-user "$USER" -p Linger`. Only one DNS updater should be active.

```bash
set -e
destination="$HOME/.local/share/afz-familyptt-ddns"
units="$HOME/.config/systemd/user"
mkdir -p "$destination" "$units"
install -m 0644 .github/scripts/familyptt_home_ddns.py .github/scripts/familyptt_porkbun_dns_r11.py "$destination/"
install -m 0644 ops/familyptt-ddns/afz-familyptt-ddns.{service,timer} "$units/"
python3 -B -m unittest discover -s .github/scripts -p 'test_familyptt_*dns*.py'
python3 -B "$destination/familyptt_home_ddns.py" --verify --dry-run
systemctl --user daemon-reload
systemctl --user enable --now afz-familyptt-ddns.timer
```

## Verify or pause

```bash
systemctl --user list-timers afz-familyptt-ddns.timer
journalctl --user -u afz-familyptt-ddns.service -n 15 --no-pager
gh run list --repo f3arif/homelab-control --workflow familyptt-dns-provision-r11.yml --event workflow_dispatch --limit 5
```

To request live provider reconciliation even when public answers match, run
`python3 -B ~/.local/share/afz-familyptt-ddns/familyptt_home_ddns.py --verify`
on the home host. Check the returned run URL for the verified actions. Include
`--dry-run` to test locally without dispatch. The timer retries outstanding
drift on the next check, including after a failed workflow. Cached DNS may
trigger another check until the TTL expires. If the address sources disagree,
DNS is ambiguous or either HTTPS service fails, restore connectivity first.
Check the host clock, GH CLI authorization and Actions logs if dispatch fails.
Never print the provider credentials.

Pause with `systemctl --user disable --now afz-familyptt-ddns.timer` and
check for an in-flight run before switching updaters. Disabling the timer
leaves the last verified DNS values in place.

## Inactive Pi fallback

Leave the Pi credential file absent while using the ZBook timer. The Pi
wrapper safely does nothing without it. Only use the following alternatives
after stopping the ZBook timer and deliberately choosing a local provider key.

### Deployed Non-Root Cron Layout on Raspberry Pi (`coolyo`, No `sudo` Required)

Because `coolyo` on Raspberry Pi runs `cron` (matching `/home/coolyo/afz-familyptt-edge/renew-familyptt-cert.sh`) without passwordless `sudo`, the runner can live directly under `/home/coolyo/afz-familyptt-ddns/`:

- Script: `/home/coolyo/afz-familyptt-ddns/familyptt_porkbun_dns_r11.py` (`0755`)
- Wrapper: `/home/coolyo/afz-familyptt-ddns/run-ddns.sh` (`0755`, uses `flock`, safely no-ops until `porkbun.env` exists and has real credentials)
- Credentials (owner-created, `0600`): `/home/coolyo/afz-familyptt-ddns/porkbun.env`
- Cron entry (`# AFZ_FAMILYPTT_PORKBUN_DDNS_V1`): `*/5 * * * * /home/coolyo/afz-familyptt-ddns/run-ddns.sh`

To activate once staged, place your Porkbun API key and secret into `/home/coolyo/afz-familyptt-ddns/porkbun.env` (`chmod 600`) and run one dry-run check:

```bash
chmod 600 /home/coolyo/afz-familyptt-ddns/porkbun.env
/home/coolyo/afz-familyptt-ddns/run-ddns.sh --dry-run
```

### Alternative: Root Systemd Timer Setup on Raspberry Pi

1. Copy `.github/scripts/familyptt_porkbun_dns_r11.py` to `/usr/local/bin/familyptt-porkbun-ddns.py`:

```bash
sudo install -m 0755 familyptt_porkbun_dns_r11.py /usr/local/bin/familyptt-porkbun-ddns.py
```

2. Create a root-only environment file `/etc/familyptt-ddns/porkbun.env` containing the
   Porkbun API credentials (never commit this file):

```bash
sudo install -d -m 0700 /etc/familyptt-ddns
sudo tee /etc/familyptt-ddns/porkbun.env >/dev/null <<'EOF'
PORKBUN_API_KEY=<replace-with-porkbun-api-key>
PORKBUN_SECRET_API_KEY=<replace-with-porkbun-secret-key>
EOF
sudo chmod 0600 /etc/familyptt-ddns/porkbun.env
```

3. Dry-run once to verify two-source egress detection and Porkbun auth (zero writes):

```bash
sudo bash -c 'set -a; source /etc/familyptt-ddns/porkbun.env; set +a; /usr/bin/python3 /usr/local/bin/familyptt-porkbun-ddns.py --detect-egress-ip --dry-run --result-path - --print-result'
```

Expected output contains `"status":"SUCCESS"`, `"classification":"PORKBUN_DNS_DRY_RUN_VERIFIED"`,
and `"secretValuesLogged":false`.

4. Install the systemd service and 5-minute timer:

```bash
sudo tee /etc/systemd/system/familyptt-porkbun-ddns.service >/dev/null <<'EOF'
[Unit]
Description=FamilyPTT Porkbun DDNS Sync (ptt-api, ptt-livekit)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
EnvironmentFile=/etc/familyptt-ddns/porkbun.env
ExecStart=/usr/bin/python3 /usr/local/bin/familyptt-porkbun-ddns.py --detect-egress-ip --result-path /run/familyptt-porkbun-ddns.json --print-result
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=/run
EOF

sudo tee /etc/systemd/system/familyptt-porkbun-ddns.timer >/dev/null <<'EOF'
[Unit]
Description=Run FamilyPTT Porkbun DDNS Sync every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
RandomizedDelaySec=20s
Persistent=true

[Install]
WantedBy=timers.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now familyptt-porkbun-ddns.timer
sudo systemctl start familyptt-porkbun-ddns.service
sudo journalctl -u familyptt-porkbun-ddns.service -n 20 --no-pager
```

To stop the optional root timer, use
`sudo systemctl disable --now familyptt-porkbun-ddns.timer`. If using the Pi
cron wrapper, disable only its marked job before returning to the ZBook.
