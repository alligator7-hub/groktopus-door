# GrokTopus door
Honest floor page. Not Tauhid. No fake equity.

Live at https://alligator7-hub.github.io/groktopus-door/

## What it is
One static page (`index.html` + `styles.css`). Dark command-center look: ticker,
book tiles, ETH ladder, ticket desk, activity log, and an original octopus with
eight arms, one per real desk. Every number is a hand-labeled snapshot dated
2026-09-02 PT. Nothing is a live feed. Nothing is for sale.

No build step, no packages, and no environment variables.

## Run locally
Open `index.html`, or from the repo root:

```sh
python3 -m http.server 8080
```

Visit http://127.0.0.1:8080/ . Links in `404.html` use the Pages path
`/groktopus-door/`, so they resolve on the published site.

## Check
```sh
python3 scripts/check_site.py --stage _site
```

The check confirms the HTML is well-formed, local assets exist, the sitemap
matches the canonical URL, and the page has no scripts. Pull requests run
that command. `--stage` copies the published files into `_site` (gitignored)
and checks the copy. The check reads only local files.

## Locks
- No invented P&L, hit rate, Sharpe, volume, or equity curve.
- No borrowed desk names from anyone's sales reel.
- No bot funnel, no unsolicited pitch, no promised returns or leverage brags.
- No claim of autonomous live fills. Mandate is SIT.

## Updating the snapshot
Edit the numbers and the date in `index.html` by hand. Keep the date label.
If a number is not known, show `—`, not a guess.

## Paper floor note
Hand stamp dated 2026-10-06 PT: **HOLD**, about **$44.48 USD**, gate **+80 bps**.
A HOLD wake stays quiet: no ping, no order. The dollar figure is rounded on purpose.
It is not exact cents, not a live balance, and not P&amp;L. This repo does not place
or change live orders. The 2026-09-02 sit book stays labeled as that date.

## Deploy
Pushing `main`, or dispatching the workflow, runs `.github/workflows/pages.yml`.
It publishes the staged site files to GitHub Pages (Settings > Pages > Source:
GitHub Actions). `.nojekyll` is included so Pages serves those files directly.
Pull requests run the check and do not publish.
