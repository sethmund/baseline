# Monday email and Bluesky posts

## Monday email (Kit)

Every Monday at about 4:15 am Central, the "Weekly email draft" workflow builds last week's recap and saves it in
Kit as a **draft**. Nothing goes out until you open it in Kit and send it.

The recap has the week's note, the baseline (diseases above and below), In focus, and the previous Monday to
Sunday's top stories, US first. It reads them from the repo, so it needs no site build.

Setup, once:
1. Kit > Settings > Developer > create a v4 API key.
2. GitHub > the repo > Settings > Secrets and variables > Actions > New repository secret: `KIT_API_KEY`.
3. To try it, run the workflow by hand from the Actions tab and check Kit's Broadcasts for the draft.

Local preview: `python -m pipeline email --dry-run` writes `site/email-preview.html`.

## Bluesky

After each deploy (so links are live), the deploy workflow's `bluesky` job posts whatever is due:

- **weekly**: once per MMWR week, when CDC's new week lands: how many diseases are above baseline and the
  highest and lowest, with the week's card.
- **focus**: a disease or state newly in In focus, linking its disease page, with that disease's chart. At most
  two per run.
- **story**: once a day, after about 7 am Central, the highest-scored US story from the last 24 hours.

It keeps no state file: before posting it reads the account's recent posts and skips any link already posted.

Setup, once:
1. Bluesky > Settings > Privacy and security > App passwords > add one (not your main password).
2. Repository secrets: `BLUESKY_HANDLE` (`endemicity.org`) and `BLUESKY_APP_PASSWORD`.
3. Repository variable: `BLUESKY_ENABLED` = `true`. Set it to anything else to pause posting.

The first run posts the current week, measles and any state surges in In focus, then settles into the pattern
above. To see what would post: `python -m pipeline bluesky --dry-run`.
