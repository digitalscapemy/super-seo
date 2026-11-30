# `/super-seo` full audit + improvement (multi-agent playbook)

The orchestrator (the main Claude session running this skill) coordinates a team of specialist agents installed with
the skill (`super-seo-*` in the Claude Code agents folder), merges their findings, then implements the fixes.

## Team
Seven **core** agents run in every full audit; six **on-call** agents join when their trigger matches; `launch` and
`integrations` run from their own commands; `fixer` runs in the improvement phase.

| Agent | When | Owns | Main tools |
|---|---|---|---|
| `super-seo-code` | Every full audit | Codebase SEO plumbing, drafted code fixes | project_scan, source reading |
| `super-seo-technical` | Every full audit | Crawl & index health, redirects, sitemap, hreflang, drift between releases | crawl_audit, hreflang_check, drift, transport_check, google `inspect` |
| `super-seo-geo` | Every full audit | AI crawler access, WAF, llms.txt, citability, sources AI answers use, AI-answer gaps | ai_access, content_check, ai_visibility, WebSearch |
| `super-seo-content` | Every full audit | Page inventory, on-page quality, metadata rewrites, keyphrase/readability scoring, internal links | crawl JSON, content_check, content_analysis, link_suggest, saas-pages spec |
| `super-seo-schema` | Every full audit | JSON-LD validation and ready-to-paste markup | crawl JSON, schema_rules, source, schema templates |
| `super-seo-performance` | Every full audit (needs a URL) | CWV field/lab, Lighthouse, rendering diff, screenshots, content images, agent-UX | google/lighthouse/browser extensions, image_audit |
| `super-seo-competitors` | Every full audit | Competitors, SERP clusters, page opportunities, link/mention prospect lists | gsc_report, WebSearch |
| `super-seo-analytics` | On call: an analytics extension is active, GSC exports exist, or the user reports a traffic drop | Organic and AI-referral traffic, landing pages, brand split, drop diagnosis | google `gsc`/`ga4`, posthog/matomo/umami/plausible, gsc_report, google_updates |
| `super-seo-ecommerce` | On call: a store is detected (commerce code/routes, Product schema in the crawl, Shopify) | Product/category pages, Product/Offer schema, merchant listings, facets, stock handling | crawl JSON, image_audit, shopify extension, ecommerce.md |
| `super-seo-local` | On call: a local business is detected (customer-facing address, LocalBusiness schema, location pages, service areas) | GBP, NAP, citations, reviews, LocalBusiness schema, location pages | local_check, programmatic_check, WebSearch, local-seo.md |
| `super-seo-authority` | On call: a public domain exists | Backlinks, unlinked mentions, digital PR, domain history, off-site entity | backlink_verify, bing `links`, entity_check, domain_history, WebSearch |
| `super-seo-media` | On call: a public URL exists (OG checks) or a YouTube channel is in the project context | OG/social card images, video and YouTube presence | crawl JSON, curl, youtube extension, og-images.md |
| `super-seo-wordpress` | On call: WordPress detected (generator meta, `/wp-json/` link, `wp-content/` paths, Yoast/Rank Math markers) | Plugin detection, REST `yoast_head_json` data, Abilities API listing, findings mapped to Yoast/Rank Math settings, redirect imports, WooCommerce rules (read-only) | crawl JSON, WebFetch, content_analysis, link_suggest, redirect_check |
| `super-seo-launch` | `/super-seo launch` | Pre-launch gate, launch-day setup, post-launch baseline and monitoring | audit, project_scan, robots_rfc, transport_check, ai_access, indexnow/google/bing extensions |
| `super-seo-integrations` | `/super-seo integrations` | Design + drafted code and file plan for super-admin SEO integrations (no edits) | admin-integrations.md, templates/integrations, project_scan |
| `super-seo-fixer` | Fix phase | Implements approved fixes (one instance per non-overlapping file set) | Edit, build/lint, project_scan |

If the agents are not installed (e.g. the skill was copied without `agents/`), run the same specialist instructions with
general-purpose agents by pasting the matching `agents/super-seo-*.md` body into each prompt.

## Phase 0 — Prepare (orchestrator, ~2 min)
1. Locate the project root and `SKILL_DIR` (the folder containing this skill's SKILL.md). Read or create
   `.seo/project.md` (Step 0 in SKILL.md); ask at most ONE question for facts that cannot be inferred.
2. `python "<SKILL_DIR>/scripts/extensions.py" --json` → note active extensions; check your own tool list for MCP
   prefixes listed in manifests.
3. Pick the URL: a production build on localhost if the project can be built (`npm run build && npm run start`,
   `vite build && vite preview`, `php artisan serve`; run it in the background), plus the live domain from
   project.md for access/field-data checks. If neither is possible, run code-only and say so.
4. Baseline: `python "<SKILL_DIR>/scripts/audit.py" --path <PROJECT> --url <URL> [--psi if public]`. Keep the JSON
   paths; every agent reuses them instead of re-crawling.

## Phase 1 — Specialists in parallel
Spawn the 7 core agents **plus every on-call agent whose trigger matches** (see the When column) in **one message**
so they all run concurrently: `super-seo-code`, `super-seo-technical`, `super-seo-geo`, `super-seo-content`,
`super-seo-schema`, `super-seo-performance`, `super-seo-competitors`, and as applicable `super-seo-analytics`,
`super-seo-ecommerce`, `super-seo-local`, `super-seo-authority`, `super-seo-media`, `super-seo-wordpress`. Decide the on-call set from
Phase 0 evidence (active extensions, `<SEO_DIR>/gsc/` exports, project scan, baseline crawl schema types, project.md).
Skip agents that clearly don't apply (performance when there is no URL; authority and media with no public domain;
local for an online-only business; ecommerce when nothing is sold) and say in the report which were skipped and why.
Prompt template for each:
```
SKILL_DIR: <abs path>      PROJECT: <abs path>      SEO_DIR: <abs path>/.seo
URL: <audited url>         LIVE: <production domain or none>
Baseline: <SEO_DIR>/audits/<crawl json>, <ai-access json>, <project-scan json>
Active extensions: <names>  MCP available: <prefixes>
Project context: <5-10 lines from .seo/project.md: product, audience, market/language, competitors, key pages, crawler policy>
Scope: follow your agent instructions. Write your findings file early. Return findings in the standard line format.
```
Large sites: split `super-seo-technical` and `super-seo-content` by section (e.g. /blog vs product pages) into two
instances each. Never give two agents the same write target.

## Phase 2 — Synthesise (orchestrator)
1. Merge all findings; de-duplicate by (code, URL/file). When agents disagree, re-check the evidence yourself.
2. Verify every critical/high item (open the file, fetch the URL). Drop anything unverified or mark it "unconfirmed".
3. Prioritise: **access/indexing blockers first**, then impact × confidence ÷ effort. Bounded fixes to demonstrated
   problems beat speculative big projects.
4. Each top recommendation carries: evidence, the fix, effort, how we will know it worked (the metric or check that
   should change), and what would prove it wrong.
5. Write `.seo/reports/super-seo-<YYYY-MM-DD>.md` per `reporting.md` (verdict → top fixes → scorecard → backlog →
   what else we checked → how this was made) and show the user the verdict + top fixes + the plan below.

## Phase 3 — Improve
Split the backlog into:
- **Auto-apply** (safe, mechanical, reversible): metadata/canonical/OG wiring, sitemap and robots code, environment-aware
  indexing, JSON-LD with confirmed facts, image attributes, `lang`, real 404s, internal links between existing pages,
  llms.txt from routes. Apply these without asking again (the user asked for improvement by running `/super-seo`).
- **Confirm first** (content and business decisions): new pages, copy rewrites, title/description rewrites on ranking
  pages, AI training-crawler policy, removing or merging pages, architecture changes (SSR migration, marketing/app split).
  Present them as a short numbered list and apply the ones the user approves.
Group auto-apply items by file ownership and spawn one `super-seo-fixer` per group in parallel (no shared files); small
change sets can be done directly by the orchestrator.

## Phase 4 — Verify & close
1. Rebuild and restart the local server; re-run `audit.py` with the same arguments; run `drift.py --latest` between the
   baseline and the new crawl.
2. Report before → after: readiness score, critical/high counts, fixed vs remaining items, any regressions (fix them).
3. Update `.seo/project.md` (durable facts only) and `.seo/research-log.md`; leave the AI-visibility collection
   checklist for the user if a tracker was created.
4. Do not commit unless the user asks; when they do, follow the repository's own commit conventions.

## Argument shortcuts
| Command | Runs |
|---|---|
| `/super-seo` | Phases 0–4 (full audit + improvement) |
| `/super-seo audit` | Phases 0–2 only (no code changes) |
| `/super-seo fix` | Phase 3–4 using the latest report's backlog |
| `/super-seo geo` | Phase 0 + `super-seo-geo` (+ `super-seo-content` for citability fixes) |
| `/super-seo page <path or url>` | Workflow C for one page |
| `/super-seo launch` | Phase 0 + `super-seo-launch` (launch-monitoring.md); critical gate failures go to `super-seo-fixer` |
| `/super-seo integrations` | Workflow H: `super-seo-integrations` (design + file plan), then `super-seo-fixer` per file set after approval |
| `/super-seo extensions` | Show extension status and setup steps |
| `/super-seo quick <url>` | Baseline `audit.py` only, summarised in chat |
