# Peshawar Police — Website

A static website for **Peshawar Police**, adapted from the public layout of the
Khyber Pakhtunkhwa Police portal, rebranded as Peshawar Police.

## Structure

```
.
├── index.html          # Single-page site (all sections)
├── css/styles.css      # Police theme (green / white / gold)
├── js/main.js          # Services list, animated stats, mobile nav, scroll-spy
├── assets/logo.svg     # Peshawar Police shield logo
└── deploy/             # nginx config + deploy scripts (see deploy/DEPLOY.md)
```

## Sections
Emergency helpline bar · sticky header · hero · statistics · IGP message ·
public services · initiatives (SOS Alert, IGP Helpline, Raabta, EHM) ·
mobile apps (Police Dost, Police Jawan, IGP Helpline, Raabta, EHM, SOS) ·
news · wings & branches · complaint against police · contact · footer.

## Running locally
Pure static site — no build step:

```bash
python3 -m http.server 8080   # then open http://localhost:8080
```

## Deploying
See **deploy/DEPLOY.md** for VPS setup (nginx, DNS, HTTPS). Quick deploy once
the nginx vhost is installed:

```bash
curl -fsSL https://raw.githubusercontent.com/khalils123/Peshawarpolice/main/deploy/deploy.sh | sudo bash
```

> This is a demonstration/template site, not an official government portal.
