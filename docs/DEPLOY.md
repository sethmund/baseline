# Going live on endemicity.org

The site is built and published by GitHub Actions to GitHub Pages, with Cloudflare handling DNS, HTTPS headers and (optionally) analytics. Allow about an hour, most of it waiting for DNS and certificates.

## 1. Register the domain

Buy `endemicity.org` at Cloudflare Registrar. Turn on 2FA for your Cloudflare account.

## 2. Turn on GitHub Pages

In the `sethmund/baseline` repository:

1. **Settings > Pages > Build and deployment > Source: GitHub Actions.**
2. **Settings > Secrets and variables > Actions > Variables > New variable:** `DEPLOY_ENABLED` = `true`.
3. Optional: **Secrets > New secret** `SOCRATA_APP_TOKEN` (free from data.cdc.gov; raises the rate limit).
4. **Actions > Deploy site > Run workflow.** The site appears at `https://sethmund.github.io/baseline/` until the domain is attached.

The repository must be public for free GitHub Pages.

## 3. Verify the domain with GitHub (do this before adding DNS)

**Your GitHub profile > Settings > Pages > Add a domain:** `endemicity.org`. GitHub gives you a TXT record; add it in Cloudflare DNS and click Verify. This prevents a domain takeover if Pages is ever switched off.

## 4. Point DNS at GitHub Pages

In Cloudflare > `endemicity.org` > DNS, add these with **Proxy status: DNS only (grey cloud)** for now:

| Type | Name | Content |
|---|---|---|
| A | @ | 185.199.108.153 |
| A | @ | 185.199.109.153 |
| A | @ | 185.199.110.153 |
| A | @ | 185.199.111.153 |
| AAAA | @ | 2606:50c0:8000::153 |
| AAAA | @ | 2606:50c0:8001::153 |
| AAAA | @ | 2606:50c0:8002::153 |
| AAAA | @ | 2606:50c0:8003::153 |
| CNAME | www | sethmund.github.io |

Then in the repo: **Settings > Pages > Custom domain:** `endemicity.org`, save, wait for the DNS check, and tick **Enforce HTTPS** once GitHub has issued the certificate (can take up to an hour).

The production build writes `CNAME` and uses `base_url` from `config/site.json`, so social cards and links point at endemicity.org.

## 5. Turn on the Cloudflare proxy and security headers

Once HTTPS works on GitHub:

1. Switch the A, AAAA and CNAME records to **Proxied (orange cloud)**.
2. **SSL/TLS > Overview: Full (strict).** **Edge Certificates: Always Use HTTPS on.**
3. **Rules > Transform Rules > Modify Response Header > Create rule**, applying to all requests, *Set static*:

| Header | Value |
|---|---|
| `Strict-Transport-Security` | `max-age=31536000` (add `; includeSubDomains; preload` only once you're sure) |
| `Content-Security-Policy` | `frame-ancestors 'none'` |
| `X-Frame-Options` | `DENY` |
| `X-Content-Type-Options` | `nosniff` |
| `Referrer-Policy` | `strict-origin-when-cross-origin` |
| `Permissions-Policy` | `camera=(), microphone=(), geolocation=(), payment=(), usb=()` |
| `Cross-Origin-Opener-Policy` | `same-origin` |

The main Content Security Policy is already inside each page. The header above only adds `frame-ancestors`, which browsers ignore in a `<meta>` tag; browsers combine the two.

Check the result at https://securityheaders.com and https://observatory.mozilla.org.

## 6. Analytics (optional)

Pick one; both are free for a site this size, cookieless, and need no consent banner.

- **Cloudflare Web Analytics** (simplest with the proxy on): Cloudflare > Analytics & Logs > Web Analytics > add `endemicity.org` with automatic setup. Nothing to change in the repo. To use the JS snippet instead, set `"provider": "cloudflare"` and `"cloudflare_token"` in `config/site.json`.
- **GoatCounter**: create a site at goatcounter.com, then set `"provider": "goatcounter"` and `"goatcounter_code": "<your code>"`.

Analytics only loads in production builds, never in local previews. The page's Content Security Policy is updated automatically to allow it.

## 7. Bluesky handle

The site's Bluesky account uses the handle `endemicity.org`. To set it up again: Settings > Account > Handle > I have my own domain. Add the `_atproto` TXT record it shows to Cloudflare DNS, then verify. Your personal @phealthy account stays as it is.

The social card image changes file name every week (`og/baseline-YYYY-wNN.png`), so each new Bluesky post of the homepage shows that week's chart.

## 8. Newsletter (optional)

The signup bar on the homepage posts to a Kit form. To use a different form, put its HTML-embed form URL in `config/site.json` under `subscribe.form_action` (and the email field name under `email_field_name`). Empty hides the email field; the Bluesky link stays.

## 9. Repository settings worth turning on

- **Settings > Branches:** protect `main`, require the CI check.
- **Settings > Code security:** Dependabot alerts, secret scanning, private vulnerability reporting.
- `config/site.json` > `security_contact`: an email (`mailto:`) to publish `/.well-known/security.txt`.

## Local preview vs production

| | `make site` + `make serve` | Deploy workflow |
|---|---|---|
| Base URL | `http://127.0.0.1:8000` | `https://endemicity.org` |
| Analytics | never | if configured |
| `CNAME` file | no | yes |
| Headers | sent by `scripts/serve.py` | sent by Cloudflare |
