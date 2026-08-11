# National Enforcement Agency — Website

A static website for the **National Enforcement Agency (NEA)**, adapted from the
public layout of a government policing portal. All organisation names, branding
and content have been changed to the National Enforcement Agency.

## Structure

```
nea-website/
├── index.html          # Single-page site (all sections)
├── css/styles.css      # Government institutional theme (navy / white / gold)
├── js/main.js          # Services list, animated stats, mobile nav, scroll-spy
└── assets/logo.svg     # NEA shield logo
```

## Sections

- Emergency helpline top bar (15 / 1815 / 1715 / 1915)
- Sticky header with logo and navigation
- Hero — "24/7 Digital Security for the Nation"
- Key statistics with animated counters
- About Us — mission, vision, values
- Citizen Services (15+ online services)
- Initiatives strip
- News & Updates
- Mobile apps
- Divisions
- Our Heroes
- Contact & location
- Footer with quick links, services, helplines and social

## Running

It is a pure static site — no build step. Open `index.html` directly, or serve it:

```bash
cd nea-website
python3 -m http.server 8080
# visit http://localhost:8080
```

The site is fully responsive and self-contained (no external CDN dependencies).
