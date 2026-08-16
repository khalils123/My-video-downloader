#!/usr/bin/env bash
# =========================================================================
# Restore nginx after the peshawarpolice setup broke the video app.
#
#  - Rebuilds the EMPTY vidapp reverse-proxy vhost for fastvideosdownloader.com
#    (HTTP -> HTTPS redirect + 443 proxy to the gunicorn app on 127.0.0.1:8000)
#  - Re-enables the neaggov vhost (its config still exists) to restore
#    https://neaggov.ac.pk
#  - Removes the peshawarpolice vhost that was set as default_server and
#    hijacking traffic
#  - Tests config and reloads nginx (no downtime for the app itself)
#
# Run on the VPS:  curl -fsSL <raw url> | sudo bash
# =========================================================================
set -euo pipefail

echo "==> Rebuilding /etc/nginx/sites-available/vidapp"
cat > /etc/nginx/sites-available/vidapp <<'CONF'
# Reverse proxy for the video-downloader Flask app (gunicorn on 127.0.0.1:8000)
server {
    listen 80;
    listen [::]:80;
    server_name fastvideosdownloader.com www.fastvideosdownloader.com;

    location /.well-known/acme-challenge/ { root /var/www/html; }
    location / { return 301 https://$host$request_uri; }
}

server {
    listen 443 ssl;
    listen [::]:443 ssl;
    server_name fastvideosdownloader.com www.fastvideosdownloader.com;

    ssl_certificate     /etc/letsencrypt/live/fastvideosdownloader.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/fastvideosdownloader.com/privkey.pem;

    # Large uploads / long downloads for video processing
    client_max_body_size 4096M;
    proxy_read_timeout   1800s;
    proxy_send_timeout   1800s;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
CONF

echo "==> Ensuring vidapp is enabled"
ln -sf /etc/nginx/sites-available/vidapp /etc/nginx/sites-enabled/vidapp

echo "==> Re-enabling neaggov (restores https://neaggov.ac.pk)"
if [ -f /etc/nginx/sites-available/neaggov ]; then
  ln -sf /etc/nginx/sites-available/neaggov /etc/nginx/sites-enabled/neaggov
fi

echo "==> Removing peshawarpolice vhost (default_server hijack)"
rm -f /etc/nginx/sites-enabled/peshawarpolice

echo "==> Testing and reloading nginx"
nginx -t && systemctl reload nginx

echo ""
echo "Done. Restored:"
echo "  - https://fastvideosdownloader.com  (video app)"
echo "  - https://neaggov.ac.pk             (re-enabled)"
echo "  - peshawarpolice vhost removed"
