# Security

## Reporting a problem

Please don't open a public issue. Use GitHub's private vulnerability reporting (Security tab > Report a vulnerability), or the contact in `/.well-known/security.txt` on the live site.

## How the site is protected

The site is static files on GitHub Pages behind Cloudflare. There is no login, database, server code, or user data to steal, so the realistic risks are: someone injecting content into the page, someone hijacking the domain, or someone tampering with the repository or its automation.

**Content injection**
- Headlines from outside feeds and all of your content files are inserted with `textContent`, never as HTML (`web/assets/js/app.js`).
- Every link is checked for `http(s)` before it is published (pipeline) and again before it is rendered (browser), so `javascript:` links can't get through.
- A Content Security Policy in every page allows only the site's own scripts, styles, fonts and data (`default-src 'none'`, no inline scripts or styles; enforced by a test). Analytics and the newsletter form are added to the policy only when you turn them on in `config/site.json`.
- Feed XML is parsed with `defusedxml`. Downloads are HTTPS-only and capped at 20 MB.

**Privacy**
- Fonts are self-hosted, so visitors' browsers don't contact Google.
- No cookies. Analytics is off by default; the supported options (Cloudflare Web Analytics, GoatCounter) are cookieless.

**Domain**
- Verify `endemicity.org` in your GitHub account (Settings > Pages > Verified domains). This stops anyone else's GitHub Pages site from claiming your domain if Pages is ever turned off.
- Turn on Cloudflare registrar lock and 2FA on Cloudflare and GitHub.

**Repository and automation**
- Workflows request the least permission they need: CI is read-only, only the data job can push, and only the deploy job can publish.
- Deployment is off until the `DEPLOY_ENABLED` variable is set.
- Dependabot keeps GitHub Actions and Python packages updated.
- No secrets are required. The optional `SOCRATA_APP_TOKEN` only raises CDC's rate limit.
- Recommended: protect `main` (require the CI check) and turn on secret scanning and Dependabot alerts.

**Security headers** (set at Cloudflare; see docs/DEPLOY.md): HSTS, `frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`. `scripts/serve.py` sends the same headers locally.
