# IGS Partners

Live site: **https://ingyu-song.github.io/igs-partners/**

A KRW 100B (1,000억) model private equity platform focused on hospitality and leisure across Korea (70%) and APAC (30%): spa & wellness, golf courses & memberships, hotels & private villas, F&B chains, and opportunistic infrastructure. Structures span buyout, growth equity / VC, PIPE, and co-invest.

## Structure

| Path | Description |
|---|---|
| `index.html` | Public dashboard build served via GitHub Pages (Front Showcase + 1-click Operations Workspace, KO / EN / ZH) |
| `dashboard/template.html` | Source template (Imperial Burgundy + Black & White monochrome design system) |
| `dashboard/assets/` | Bespoke IGS Partners vector logo and monochrome architectural skyline photography |
| `scraper/dealflow.py` | Korean (Naver News API) + APAC (Google News RSS) deal scraper → rule filter → Gemini screen → `data/dealflow.json` |
| `data/dealflow.json` | Screened public deal flow with trilingual (KO / EN / ZH) summaries and verified company websites |
| `data/websites.json` | Verified official websites for tracked targets |
| `scripts/build.py` | Builds clean public `index.html` (and local `dashboard/index.html`) from `dashboard/template.html` and `data/` |

## Rebuild Locally

```bash
python3 scripts/build.py
```

To refresh public deal news (requires `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`, and optional `GEMINI_API_KEY`):

```bash
python3 scraper/dealflow.py && python3 scripts/build.py
```

*Model portfolio and research platform only. Nothing in this repository is an offer or investment advice.*
