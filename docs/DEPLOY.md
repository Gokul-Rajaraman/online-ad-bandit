# Deploying online-ad-bandit

The static site (game page, stats page, ads) goes on GitHub Pages. The backend (Django, the worker, the bot runner, Postgres, Redis and Caddy for HTTPS) runs with Docker Compose on one Oracle Cloud Always Free VM. Both cost nothing if you stay on Always Free resources.

```
 visitor's browser
   │  https://gokul-rajaraman.github.io/online-ad-bandit/   (GitHub Pages: HTML, JS, ad SVGs)
   │
   └─► https://API_HOST/api/...      Oracle VM, ports 80 and 443 only
                 │
              Caddy ── HTTPS certificate, renewed by itself
                 │
              api (gunicorn) ──► Redis (posterior, click windows)
                 │                 ▲
                 └──► Postgres ◄── worker (closes windows, snapshots, guardrail)
                                   bots (only while an admin run is on)
```

## Staying free

- Sign up for the **Free Tier** and never press **Upgrade to Pay As You Go**. Without that upgrade, Oracle can't bill you even if you create something that isn't free. It refuses to create it instead.
- The card is only used to check your identity. Oracle may place a small temporary hold that's released again.
- Only create resources labeled **Always Free-eligible**. This guide uses one Ampere A1 VM (1 OCPU and 6 GB of RAM out of the free 4 OCPU and 24 GB) and its default boot volume (out of the free 200 GB).
- Under **Billing & Cost Management > Budgets**, create a budget of 1 (in your currency) with an alert at 1%. If anything ever starts costing money, you get an email.
- Your **home region** is fixed at sign-up, and Always Free A1 VMs only run there. Pick one near you, such as India South (Hyderabad) or India West (Mumbai).

## 1. Create the VM

1. **Compute > Instances > Create instance.**
2. Image: **Canonical Ubuntu 24.04**. Shape: **Ampere > VM.Standard.A1.Flex**, 1 OCPU, 6 GB memory. Check that it says "Always Free-eligible".
3. Networking: keep the default new virtual cloud network and **assign a public IPv4 address**.
4. SSH keys: upload your public key (on Windows, `ssh-keygen -t ed25519` creates `~/.ssh/id_ed25519.pub`).
5. Create it. If you get **"Out of capacity"**, try another availability domain in the same form, or try again later. Free A1 capacity comes and goes.

Note the public IP address on the instance page.

## 2. Open ports 80 and 443

Two firewalls need opening.

**Oracle's network.** Open the instance's subnet, then its **security list**, and add two ingress rules: source `0.0.0.0/0`, TCP, destination port `80`, and the same for `443`.

**The VM's own firewall.** Oracle's Ubuntu images ship with iptables rules that block everything except SSH. SSH in (`ssh ubuntu@<public-ip>`) and run:

```bash
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save
```

## 3. A name for the API

Caddy needs a domain name to get an HTTPS certificate. A free [DuckDNS](https://www.duckdns.org) subdomain works. Sign in, create one (for example `adbandit-api`), and set its IP to the VM's public IP. Your `API_HOST` is then `adbandit-api.duckdns.org`.

## 4. Install Docker and start the backend

On the VM:

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu && exit        # log out and SSH back in

git clone https://github.com/Gokul-Rajaraman/online-ad-bandit.git
cd online-ad-bandit
cp .env.example .env
nano .env                                      # fill in every value (below)
docker compose -f compose.prod.yml up -d --build
```

In `.env`, set `API_HOST` to your DuckDNS name and make each secret with:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

You need four: `DJANGO_SECRET_KEY`, `ADMIN_KEY`, `BOT_KEY` and `POSTGRES_PASSWORD`. Keep `ADMIN_KEY` in your password manager, since it's what unlocks the stats page's admin panel. The API refuses to start if any of the four is left at its development value.

The first build takes a few minutes. Then check:

```bash
docker compose -f compose.prod.yml ps          # every service "Up", api "healthy"
curl https://adbandit-api.duckdns.org/api/health
```

## 5. Publish the site

1. Push the repository to GitHub.
2. **Settings > Pages > Source: GitHub Actions.**
3. **Settings > Secrets and variables > Actions > Variables > New repository variable:** `API_URL` = `https://adbandit-api.duckdns.org`.
4. Run the **Pages** workflow (Actions tab), or push any change under `web/`.

The site is at `https://gokul-rajaraman.github.io/online-ad-bandit/`. Open `stats.html`, press **Admin**, enter `ADMIN_KEY`, and create the first experiment.

## Day to day

| Task | Command (in `online-ad-bandit` on the VM) |
|---|---|
| Update after a push | `git pull && docker compose -f compose.prod.yml up -d --build` |
| Logs | `docker compose -f compose.prod.yml logs -f api worker` |
| Restart everything | `docker compose -f compose.prod.yml restart` |
| Back up the database | `docker compose -f compose.prod.yml exec postgres pg_dump -U adbandit adbandit > backup.sql` |
| Django admin user | `docker compose -f compose.prod.yml exec api python manage.py createsuperuser`, then `https://API_HOST/admin/` |

Every service restarts by itself after a crash or a VM reboot.

**If the VM is stopped.** Oracle may stop Always Free VMs that stay almost idle for a week (check the current terms). This demo is idle most of the time, so it can happen. If it does, start the instance again from the console. The data is on the boot volume and the containers come back by themselves. While the API is down, the site still works: the ad slots say the demo server is offline, and the stats page shows the saved run.

## Tested locally

`compose.prod.yml` was run on a laptop with `API_HOST=localhost`, so Caddy used its own local certificate. A browser test then loaded a copy of the site assembled exactly as the Pages workflow does, served under a non-localhost name. It checked that ads are served through Caddy over HTTPS, that a click lands on the demo ad and counts, that the admin key works across origins, that the stats page shows live data, and that an unknown origin gets no CORS header. `/api/slots` took 4 ms at the median and 12 ms at p99 under gunicorn.
