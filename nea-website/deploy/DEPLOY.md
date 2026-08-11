# Deploying the NEA website to your VPS

The site is **pure static HTML/CSS/JS** — no Python, database, or build step.
It only needs a web server pointing at the files. These steps use **nginx**
(the most common choice); notes for other servers are at the bottom.

Assumptions: an Ubuntu/Debian VPS with root/sudo access, and the domain
`neaggov.ac.pk` (optional — you can test with the server IP first).

---

## Option A — Automated (recommended)

Run these once on the VPS:

```bash
# 1. Install nginx + git + rsync
sudo apt update && sudo apt install -y nginx git rsync

# 2. Install the nginx config
sudo curl -fsSL \
  https://raw.githubusercontent.com/khalils123/My-video-downloader/claude/nea-website-clone-o4lbh9/nea-website/deploy/nginx.conf \
  -o /etc/nginx/sites-available/neaggov
sudo ln -sf /etc/nginx/sites-available/neaggov /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default   # optional: drop the welcome page

# 3. Pull the site and publish it (repeat this any time you update the site)
curl -fsSL \
  https://raw.githubusercontent.com/khalils123/My-video-downloader/claude/nea-website-clone-o4lbh9/nea-website/deploy/deploy.sh \
  | sudo bash
```

Visit `http://YOUR_SERVER_IP/` (or `http://neaggov.ac.pk/` once DNS is set).

To redeploy after any change, just re-run step 3.

---

## Option B — Manual

```bash
sudo apt update && sudo apt install -y nginx git

# Clone the repo
sudo git clone --depth 1 --branch claude/nea-website-clone-o4lbh9 \
  https://github.com/khalils123/My-video-downloader.git /opt/neaggov-src

# Copy the site to the web root
sudo mkdir -p /var/www/neaggov
sudo cp -r /opt/neaggov-src/nea-website/index.html \
           /opt/neaggov-src/nea-website/css \
           /opt/neaggov-src/nea-website/js \
           /opt/neaggov-src/nea-website/assets \
           /var/www/neaggov/
sudo chown -R www-data:www-data /var/www/neaggov

# Install the nginx config
sudo cp /opt/neaggov-src/nea-website/deploy/nginx.conf \
        /etc/nginx/sites-available/neaggov
sudo ln -sf /etc/nginx/sites-available/neaggov /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
```

---

## DNS

Point the domain at your VPS in your registrar's DNS panel:

| Type | Name | Value            |
|------|------|------------------|
| A    | `@`  | `YOUR_SERVER_IP` |
| A    | `www`| `YOUR_SERVER_IP` |

DNS can take up to a few hours to propagate.

## HTTPS (after DNS resolves)

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d neaggov.ac.pk -d www.neaggov.ac.pk
```

Certbot installs a free Let's Encrypt certificate and sets up auto-renewal.

---

## Quick test without a web server

If you just want to preview it on the VPS without nginx:

```bash
cd /opt/neaggov-src/nea-website
python3 -m http.server 8080
# then browse http://YOUR_SERVER_IP:8080
```

## Using Apache instead of nginx

Copy the same files to `/var/www/neaggov`, then create an Apache vhost with
`DocumentRoot /var/www/neaggov` and `DirectoryIndex index.html`. No other
config is needed for a static site.
