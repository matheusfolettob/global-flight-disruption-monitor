# Running on AWS (B18)

The same `docker-compose.yml` as on the Mac, on one small EC2 machine that runs 24/7. Nothing
in the app changes: only where the keys come from and a password-protected HTTPS door in
front of the dashboard.

```mermaid
flowchart LR
    subgraph AWS["AWS account (us-east-2)"]
        PS[(Parameter Store<br/>/gfdm/* keys, SecureString)]
        subgraph EC2["EC2 t4g.small · Ubuntu 24.04 · role gfdm-ec2"]
            SVC[systemd gfdm<br/>scripts/cloud-start.sh] --> C[docker compose<br/>db · migrate · worker · web]
            CAD[caddy<br/>HTTPS + password] --> C
        end
        SG{{Security group gfdm-web<br/>only 80 and 443 in}}
    end
    PS -- IAM role reads at start --> SVC
    U[Browser, anywhere] -- https://IP.sslip.io --> SG --> CAD
    C -- APIs --> X[FR24 · Wingbits]
```

| Piece | AWS service | Why |
| --- | --- | --- |
| Machine | EC2 `t4g.small` (2 vCPU ARM, 2 GB) + 20 GB gp3 disk | The whole compose stack; Postgres data on the disk |
| Keys | Systems Manager Parameter Store, SecureString, `/gfdm/NAME` | The cloud "Keychain": encrypted, free (standard parameters), never in a file |
| Permission to read the keys | IAM role `gfdm-ec2` attached to the machine | No access key on the machine; it can read only `/gfdm/*` (`deploy/aws/iam-policy.json`) |
| Shell on the machine | Systems Manager Session Manager | A terminal in the browser; no SSH port, no key pair |
| Firewall | Security group `gfdm-web` | Only 80 (certificate) and 443 (dashboard) are open |
| Public address | `<ip-with-dashes>.sslip.io` | Free DNS name that points to the IP, so Caddy gets a real HTTPS certificate |

## Cost (us-east-2, on demand)

| Item | US$/month |
| --- | --- |
| EC2 t4g.small, 24/7 | ~12.30 |
| 20 GB gp3 disk | ~1.60 |
| Public IPv4 | ~3.65 |
| Parameter Store (standard), IAM, Session Manager | 0 |
| **Total** | **~17.50** |

A new AWS account gets US$ 100 in Free Tier credits at sign-up (up to 200 with the console
activities), which cover the first months. Stopped machine: only the disk is charged.
Terminated: nothing.

## One-time setup (console)

1. **Account safety.** MFA on the root user. Billing → Budgets → create a monthly budget of
   US$ 20 with an e-mail alert.
2. **Region: `us-east-2` (Ohio).** A Free plan account is locked to the region its project was
   given (a service control policy denies the others; activating advanced features to lift it
   ends the Free plan). Same t4g.small price as us-east-1. Everything below in that region;
   the scripts read the region from the instance, so nothing in the code names it.
3. **Keys.** Systems Manager → Parameter Store → Create parameter, once per name, type
   `SecureString`, default KMS key:
   `/gfdm/FR24_API_TOKEN`, `/gfdm/WINGBITS_API_KEY` and `/gfdm/DASHBOARD_PASSWORD` (the
   dashboard password). Parameters of sources no longer used (`/gfdm/OPENSKY_*`,
   `/gfdm/AEROAPI_KEY`) can stay; nothing reads them. Optional: `/gfdm/DASHBOARD_USER` (default `gfdm`), `/gfdm/GFDM_DOMAIN` (your own
   domain instead of sslip.io).
4. **Role.** IAM → Roles → Create role → AWS service, EC2 → add `AmazonSSMManagedInstanceCore`
   (Session Manager) → name `gfdm-ec2` → create. Open it → Add permissions → Create inline
   policy → JSON → paste `deploy/aws/iam-policy.json` → name `read-gfdm-parameters`.
5. **Machine.** EC2 → Launch instance:
   - name `gfdm`; AMI Ubuntu Server 24.04 LTS, architecture **64-bit (Arm)**; type `t4g.small`;
   - key pair: *Proceed without a key pair*;
   - network: auto-assign public IP **enabled**; create security group `gfdm-web` with HTTP
     (80) and HTTPS (443) from anywhere, **no SSH**;
   - storage 20 GiB gp3;
   - Advanced details: IAM instance profile `gfdm-ec2`; User data: paste
     `deploy/aws/user-data.sh`.
6. **Open it.** After ~5 minutes: the instance's public IPv4, say `3.91.10.20`, gives
   `https://3-91-10-20.sslip.io`; user `gfdm`, the password from step 3.
7. **Stop the Mac** (`scripts/stop.sh`). Two monitors would spend FR24 and Wingbits twice.

The cloud database starts empty; the Mac's data stays on the Mac. The first listing goes 3 h
back (B19), and the first full UTC day is the first one closed (B21).

Why AWS works now: the OpenSky baseline (2026-11-29) could not run here, because OpenSky does
not answer AWS addresses. Wingbits answered from this machine on 2026-11-29. FR24 has not been
called from AWS yet: after the first start, the footer's FR24 line and the first listing in
`scripts/logs.sh` show whether it answers.

## Alert e-mails (B29)

The worker sends three e-mails, each once per alert: **possible diversion** (trajectory
only), **alert: holding** near the destination, **confirmed diversion** (FR24 or the aircraft
seen on the ground elsewhere). Each has a button to the flight on Flightradar24 and one to
the alert in the dashboard. Amazon SES sends them with the machine's role (no key); a few
e-mails a day cost practically nothing.

1. **Verify the addresses.** Amazon SES (in `us-east-2`) → Configuration → Identities →
   Create identity → Email address → the sender, then the same for each recipient (open the
   link SES mails to each). A new account is in the SES *sandbox*: it can only send to
   verified addresses, which is enough for personal use. To send to anyone: Account
   dashboard → Request production access.
2. **Allow the role to send.** IAM → Roles → `gfdm-ec2` → the inline policy
   `read-gfdm-parameters` → Edit → JSON → paste `deploy/aws/iam-policy.json` again (it now
   has `SendAlertEmails`, `ses:SendEmail`) → Save.
3. **Let the containers use the role.** EC2 → instance `gfdm` → Actions → Instance settings →
   Modify instance metadata options → Metadata response hop limit **2** → Save. The worker runs
   inside a container, one network hop further than the machine; with hop limit 1 it gets no
   credentials (`Unable to locate credentials`).
4. **Addresses.** Parameter Store → Create parameter, type `String`:
   `/gfdm/ALERT_EMAIL_FROM` (the verified sender) and `/gfdm/ALERT_EMAIL_TO` (one or more
   verified recipients, comma separated).
5. **Restart and test.** Session Manager, `sudo -i`, `cd /opt/gfdm`, `systemctl restart gfdm`
   (the start says "Alert e-mails on"), then
   `docker compose exec worker python -m app.notify --test`: three e-mails marked `[TEST]`
   arrive, one of each kind. A failure prints SES's reason. In real use a failed e-mail is in
   the run's errors (`email:<kind>`, report and `runs`).

To stop the e-mails: delete `/gfdm/ALERT_EMAIL_TO` and `systemctl restart gfdm`.

## Every day

Shell: EC2 → instance `gfdm` → Connect → Session Manager → Connect, then `sudo -i`,
`cd /opt/gfdm`.

| What | Command on the machine |
| --- | --- |
| Follow the worker | `scripts/logs.sh` |
| Pull a merged PR, rebuild, restart | `systemctl restart gfdm` |
| What the last start said | `journalctl -u gfdm -n 50` |
| Status of the services | `docker compose ps` |
| Close one day now (asks before spending) | `docker compose exec worker python -m app.pipeline.closure --day 2026-12-02` |
| Change a setting | edit `/opt/gfdm/.env`, then `systemctl restart gfdm` |
| Change a key | Parameter Store, then `systemctl restart gfdm` |
| Send the three test e-mails | `docker compose exec worker python -m app.notify --test` |

The closure skips the first, partly watched, UTC day on its own (it starts with the first day
that began after the worker's first listing). A `CROSSCHECK_FIRST_DAY` line left in `.env` by
the previous version is ignored.

Stopping and starting the instance gives it a new public IP, so a new sslip.io address
(`journalctl -u gfdm` prints it). For a fixed address: EC2 → Elastic IPs → allocate and
associate (same price as the public IPv4 while attached), then `systemctl restart gfdm`.
