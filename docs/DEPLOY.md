# Deploying online-ad-bandit

The static site (game page, stats page, ads) goes on GitHub Pages. The backend (Django, the worker, the bot runner, Postgres, Redis and Caddy for HTTPS) runs with Docker Compose on one small Azure VM, paid for by the Azure for Students credit.

```
 visitor's browser
   │  https://gokul-rajaraman.github.io/online-ad-bandit/   (GitHub Pages: HTML, JS, ad SVGs)
   │
   └─► https://API_HOST/api/...      Azure VM, ports 80 and 443 only (plus 22 for SSH)
                 │
              Caddy ── HTTPS certificate, renewed by itself
                 │
              api (gunicorn) ──► Redis (posterior, click windows)
                 │                 ▲
                 └──► Postgres ◄── worker (closes windows, snapshots, guardrail)
                                   bots (only while an admin run is on)
```

## Staying within the credit

- **Azure for Students** needs no card for full-time university students. It comes with $100 of credit for 12 months, plus 12 months of free hours on small B-series VMs. With no card on file, nothing can be charged beyond the credit: when the credit or the year runs out, resources are switched off.
- The subscription may only create resources in a few regions. To see which ones, open Cloud Shell (Bash) in the portal and run `az policy assignment list --query "[].parameters" -o json`.
- What it costs, roughly per month: the VM about $7 (or nothing if the student free hours cover it), the 64 GB Premium SSD about $10 (or nothing if the free disk allowance covers it), and the public IP about $3.60. **Cost Management > Cost analysis** in the portal shows the real numbers after a day or two.
- **Stop** in the portal (status "Stopped (deallocated)") ends the VM charge. The disk and IP keep costing the same. Shutting down from inside the VM does not end the charge.

## 1. Create the VM

In the portal: **Virtual machines > Create**.

| Setting | Value |
|---|---|
| Region | an allowed region that offers B-series sizes (North Central US worked) |
| Availability options | No infrastructure redundancy required (a pinned zone hides many sizes) |
| Image | Ubuntu Server 24.04 LTS, x64 Gen2 |
| Size | Standard_B2ats_v2 (2 vCPU, 1 GB). If it isn't offered, B2pts_v2 (ARM) or B1s |
| Azure Spot discount | off (spot VMs can be switched off at any time) |
| Authentication | SSH public key, username `azureuser`. "Generate new key pair" downloads a `.pem` file once only |
| Inbound ports | SSH (22), HTTP (80), HTTPS (443) |
| OS disk | Premium SSD, 64 GiB |
| Load balancing | none (it costs extra and isn't needed for one VM) |
| Delete public IP and NIC when VM is deleted | on |

Check the price on **Review + create** before pressing Create. Note the public IP address on the VM's overview page.

Azure's Ubuntu image has no firewall rules inside the VM, so opening the ports in the portal is enough.

## 2. Log in

On Windows, the key file must be readable only by you, or `ssh` refuses to use it:

```powershell
$key = "$HOME\.ssh\online-thompson-ads_key.pem"
icacls $key /inheritance:r
icacls $key /grant:r "$($env:USERNAME):R"
ssh -i $key azureuser@<public-ip>
```

## 3. A name for the API

Caddy needs a domain name to get an HTTPS certificate. A free [DuckDNS](https://www.duckdns.org) subdomain works. Sign in, create one (for example `adbandit-api`), and set its IP to the VM's public IP. Your `API_HOST` is then `adbandit-api.duckdns.org`. The public IP stays the same when the VM is stopped and started.

## 4. Swap, Docker and the backend

The VM has 1 GB of RAM. The whole stack needs about 450–600 MB, and the first build needs more, so add 2 GB of swap first:

```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker azureuser && exit       # log out and SSH back in
```

Then:

```bash
git clone https://github.com/Gokul-Rajaraman/online-ad-bandit.git
cd online-ad-bandit
cp .env.example .env
for k in DJANGO_SECRET_KEY ADMIN_KEY BOT_KEY POSTGRES_PASSWORD; do
  sed -i "s|^$k=.*|$k=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')|" .env
done
grep ADMIN_KEY .env                             # save this in your password manager
docker compose -f compose.prod.yml up -d --build
```

The loop fills the four secrets with random values. Check that `API_HOST` in `.env` is your DuckDNS name (`nano .env` to change it). Keep `ADMIN_KEY` safe, since it's what unlocks the stats page's admin panel. The API refuses to start if any secret is left at its development value.

The first build takes several minutes. Then check:

```bash
docker compose -f compose.prod.yml ps          # every service "Up", api "healthy"
curl https://adbandit-api.duckdns.org/api/health
docker stats --no-stream                        # memory per container
```

If memory is tight, add `GUNICORN_WORKERS=1` to `.env` and run the `up` command again.

## 5. Publish the site

1. **Settings > Pages > Source: GitHub Actions.**
2. **Settings > Secrets and variables > Actions > Variables > New repository variable:** `API_URL` = `https://adbandit-api.duckdns.org`.
3. Run the **Pages** workflow (Actions tab), or push any change under `web/`.

The site is at `https://gokul-rajaraman.github.io/online-ad-bandit/`. Open `stats.html`, press **Admin**, enter `ADMIN_KEY`, and create the first experiment.

## Day to day

| Task | Command (in `online-ad-bandit` on the VM) |
|---|---|
| Update after a push | `git pull && docker compose -f compose.prod.yml up -d --build` |
| Logs | `docker compose -f compose.prod.yml logs -f api worker` |
| Restart everything | `docker compose -f compose.prod.yml restart` |
| Back up the database | `docker compose -f compose.prod.yml exec postgres pg_dump -U adbandit adbandit > backup.sql` |
| Django admin user | `docker compose -f compose.prod.yml exec api python manage.py createsuperuser`, then `https://API_HOST/admin/` |

Every service restarts by itself after a crash or a VM reboot, so after **Start** in the portal the API is back within a minute or two. While the VM is stopped, the site still works: the ad slots say the demo server is offline, and the stats page shows the saved run.

## Tested locally

`compose.prod.yml` was run on a laptop with `API_HOST=localhost`, so Caddy used its own local certificate. A browser test then loaded a copy of the site assembled exactly as the Pages workflow does, served under a non-localhost name. It checked that ads are served through Caddy over HTTPS, that a click lands on the demo ad and counts, that the admin key works across origins, that the stats page shows live data, and that an unknown origin gets no CORS header. `/api/slots` took 4 ms at the median and 12 ms at p99 under gunicorn.
