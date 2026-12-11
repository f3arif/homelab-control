# Automated Porkbun DDNS for FamilyPTT (`ptt-api.afzeng.ca`, `ptt-livekit.afzeng.ca`)

This runbook documents how `.github/scripts/familyptt_porkbun_dns_r11.py` keeps
`ptt-api.afzeng.ca` and `ptt-livekit.afzeng.ca` aligned with the current Rogers
home WAN IPv4 automatically after ISP IP changes, without touching `afzeng.ca`
apex or any unrelated DNS records.

## Safety Guards Built Into the Script

- **Exact scope:** Only updates existing single `A` records for `ptt-api.afzeng.ca`
  and `ptt-livekit.afzeng.ca`. Never creates records or modifies `afzeng.ca` apex,
  `www.afzeng.ca`, or any other host.
- **Public IPv4 validation:** Rejects private (`10/8`, `172.16/12`, `192.168/16`),
  CGNAT/Tailscale (`100.64/10`), loopback, link-local, multicast, and malformed IPs.
- **Two-source egress consensus (`--detect-egress-ip`):** Queries both
  `https://api.ipify.org` and `https://ipv4.icanhazip.com` and fails closed with
  zero DNS writes if the two responses disagree.
- **Idempotent no-op:** Issues zero Porkbun write calls when both records already
  match the target IP.
- **Zone integrity & sandbox guard:** Rejects Porkbun sandbox credentials and
  verifies before/after that zero unrelated records changed.
- **No secret logging:** Never prints or writes API keys or secrets.

---

## Path 1 (Recommended): 24/7 Autonomous Local DDNS on Raspberry Pi Edge (`192.168.50.68`)

Why Raspberry Pi (`192.168.50.68`)?
- Always on and already serves as the public HTTPS edge proxy for FamilyPTT.
- Egresses directly over Rogers WAN (no Surfshark VPN, unlike media containers).
- Completely independent of H3 quiet hours (1:00–8:00 AM America/Toronto) and
  independent of `afzeng.ca` apex updates.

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

### Rollback / Disable (Path 1)

```bash
sudo systemctl disable --now familyptt-porkbun-ddns.timer
sudo rm -f /etc/systemd/system/familyptt-porkbun-ddns.timer /etc/systemd/system/familyptt-porkbun-ddns.service /usr/local/bin/familyptt-porkbun-ddns.py
sudo rm -rf /etc/familyptt-ddns
sudo systemctl daemon-reload
```

---

## Path 2 (Zero LAN Secrets): Scheduled GitHub Actions Apex-Sync

If you prefer keeping Porkbun API keys exclusively in GitHub Actions secrets,
`.github/scripts/familyptt_porkbun_dns_r11.py` now defaults to `apex` mode: whenever
`.github/workflows/familyptt-dns-provision-r11.yml` runs on `ubuntu-latest`, it reads
the authoritative `afzeng.ca` apex `A` record and aligns `ptt-api.afzeng.ca` and
`ptt-livekit.afzeng.ca` to match (zero edits when already matched).

To run it automatically every 30 minutes (add directly via GitHub Web UI, since
agent tokens do not carry `workflow` scope), add a `schedule:` block under `on:` in
`.github/workflows/familyptt-dns-provision-r11.yml`:

```yaml
on:
  schedule:
    - cron: '*/30 * * * *'
  push:
    branches:
      - main
    paths:
      - '.github/workflows/familyptt-dns-provision-r11.yml'
      - '.github/scripts/familyptt_porkbun_dns_r11.py'
  workflow_dispatch: {}
```

*(Optional: to avoid commenting on issue #17 on every unchanged 30-minute tick, guard
the issue comment step so it posts only when any record's `action != 'unchanged'` or
`status != 'SUCCESS'`.)*
