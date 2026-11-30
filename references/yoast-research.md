# Yoast research notes (Chrome, developer.yoast.com) — 2026-11-30

## Analysis overview (/features/analysis/overview/)
- YoastSEO.js: SEO + readability (+ inclusive language) checks, live in editor; snippet preview desktop+mobile; editable title/slug/meta desc.
- Advanced per-page controls: noindex, nofollow, advanced robots (noimageindex, nosnippet, noarchive), breadcrumb title, custom canonical.
- Schema controls: page type (WebPage subtype), article type.

## llms.txt (/features/llms-txt/functional-specification/)
- Generated file at root, regenerated WEEKLY by scheduled action.
- Content: 5 latest updated posts/pages/CPT (posts only if published in last 12 months), cornerstone prioritised first; manual page selection override; CPT only if indexable in search-appearance settings.
- 5 categories/tags with most posts attached.
- Never overwrites an existing physical llms.txt (warns). UTF-8 BOM prefix (filterable). Link description = custom excerpt when present, else bare link.
- Markdown special chars escaped.

## robots.txt
- Default: `User-agent: *` / `Disallow:` / `Sitemap: .../sitemap_index.xml`, inside `# START YOAST BLOCK`…`# END YOAST BLOCK`; block prefixed before existing rules. Editable.

## HTTP headers
- X-Robots-Tag `noindex, follow` on all XML sitemaps and xmlrpc.
- `x-redirected-by: Yoast SEO Premium` on redirects (debuggability).

## Schema spec
- Base @graph on every page: Organization|Person, WebSite (publisher→org, SearchAction), WebPage (isPartOf→WebSite, about→Org on homepage, breadcrumb, inLanguage, datePublished/Modified, primaryImageOfPage).
- Separate top-level nodes cross-referenced by @id — single stitched graph with the main entity central.
- Article: isPartOf + mainEntityOfPage→WebPage, author→Person @id, publisher→Org, image[], video[], articleSection, commentCount.
- Product page: WebPage+ItemPage, Product (offers.priceSpecification, availability, seller→Org, brand, aggregateRating/review only when real).
- Person-as-publisher hack: type [Person, Organization] to get logo.
- Rules: server-rendered JSON-LD, no tag-manager injection; images as ImageObject with @id reuse; `url` always uses the TRUE canonical of the page (not a user-overridden cross canonical).
- Validators: schema.org validator, Rich Results Test, Classy Schema (graph visualiser).
- Schema Aggregator (new): REST endpoint serving all site schema per post type as NDJSON-ish "JSON-L"; "schemamap" XML index (<schemalist><schema><loc>); filters out Action/Enumeration/Meta/WebsiteMeta contexts; cache TTL 24h/<100 posts, 12h/100–1000, 6h/>1000. Purpose: let search engines & AI agents fetch structured data without crawling every page.

## Canonical spec
- Only on 200 + indexable pages; OMIT canonical on noindex pages and on 4xx/5xx.
- Home: trailing slash always. Path sanitising: lowercase, encode non-ASCII, collapse //, strip arbitrary query params (category/page/2/?a=b → category/page/2), strip redundant appendages.
- Pagination: self-referencing paginated canonical (page/3), not pointing to page 1; not added for out-of-range pages.
- Multiple routes: ancestor preference Category > Date > Author > Tag > other taxonomy > raw query; multiple ancestors → primary category, else alphabetical first.
- Compound path order: taxonomy/date/pagination. Raw ?p= queries 301 to pretty permalinks.
- Trailing-slash rule: follow what the server enforces.
- User-specified canonical overrides everything (incl. cross-domain), with editor warnings.

## Meta description spec
- Prefer NO description over auto-generated (first paragraph is rarely good). User value > pattern template > omit.
- Admin-only HTML comment when missing.

## Meta robots spec
- Always output: `index, follow, max-snippet:-1, max-image-preview:large, max-video-preview:-1`.
- Non-public types → `noindex, follow`. No robots tag on 4xx/5xx.
- Conflict resolution: most restrictive wins (noindex>index, nofollow>follow, none>both); dedupe/reconcile redundant values (noimageindex redundant with noindex).

## Title spec (default templates)
- Home: `%%sitename%% %%page%% %%sep%% %%tagline%%`
- Single: `%%title%% %%page%% %%sep%% %%sitename%%`
- Taxonomy: `%%term_title%% archive %%page%% %%sep%% %%sitename%%`
- Date: `%%date%% %%page%% %%sep%% %%sitename%%`
- Search: `You searched for %%searchphrase%% ...`; 404: `Page not found %%sep%% %%sitename%%`
- %%page%% = "Page 2 of 8", omitted on page 1 (unique titles for paginated pages).

## XML sitemaps spec
- One sitemap per content type (posts, pages, CPT, taxonomies, authors with >=1 indexable post) + index at /sitemap_index.xml; /sitemap.xml 301 → index.
- EXCLUDE: noindex pages, pages with a manual canonical ≠ self, private/password, errors, search, paginated archive views (/page/2/), non-public taxonomies, everything if site discourages indexing. Empty sitemap is allowed. Missing sitemap → normal 404.
- Index entries: loc + lastmod (= newest lastmod inside). URL entries: loc (canonical), lastmod (archives: last time a member changed), image:image loc per image.
- 1,000 URLs per file (not 50k) → type-sitemap2.xml…; sitemap1/0 → 301 to unnumbered. XSL stylesheet for humans. X-Robots-Tag noindex,follow on sitemaps.
- Video sitemap (title, description fallback chain, player_loc, thumbnail_loc, duration, family_friendly, uploader…). News sitemap: only articles PUBLISHED within 48 h (publish date only — modified date is ignored; verified in wpseo-news 13.2); publication name/language, date, title.

## OpenGraph spec
- Always: og:locale (en_US→en fallback), og:type (website on home, profile on author, article elsewhere), og:title, og:url (canonical; series root for paginated), og:site_name.
- og:title chain: FB title → social template → SEO title → SEO template → default.
- og:description chain: FB desc → social template → meta desc → template → excerpt → auto excerpt / term description.
- og:image chain: social image → featured image → prominent in-content image (full-size original) → (Woo gallery) → type default → site default. og:image:width/height when known.
- article:publisher (FB page), article:author, article:published_time (posts), article:modified_time, meta name=author.
- Error pages: only locale, title, site_name. Deprecated & removed: fb:admins, fb:app_id, article:section, og:updated_time, og:image:secure_url, og:image:type.

## Abilities API (WordPress 6.9, for AI agents/MCP)
- Discovery /wp-json/wp-abilities/v1/abilities?category=yoast-seo, execution /run, permission checks, JSON input/output schemas.
- Read: SEO/readability/inclusive scores of recent posts; post/term SEO data; archive/special-page settings; author schema. Write: same + feature toggles (llms.txt, schema aggregation, schema, sitemap, OG, X cards), site representation (org name/logo/sameAs/person vs org). Premium: blocked bots (Google-Extended, GPTBot, CCBot) via robots.txt.
- Annotations per ability: readOnly / destructive (null = treat as destructive) / idempotent. Writes are idempotent field-sets.

## yoast.com product/features (Chrome)
- Feature timeline 2008→2026: AI Content Planner (May 2026), Schema Aggregation/schemamap (Mar 2026), Task List (Dec 2025, priority + time estimate), AI Brand Insights (Nov 2025), llms.txt (Jun 2025), Dashboard (Nov 2024), Bot Blocker (Oct 2023), AI Generate titles/meta (Aug 2023), Inclusive language (2022), Front-end SEO inspector (2022), Word complexity (Premium 2022), Crawl optimization (2022), SEO workouts (2021: cornerstone links, orphaned content), Estimated reading time, internal linking blocks, FAQ/HowTo blocks, Stale cornerstone finder (2019), function-words check, attachment URL redirect, orphaned content finder, redirect manager + CSV, internal linking suggestions (2016), readability analysis (2016), social previews, keyphrase density, previously-used keyphrase check.
- Premium: up to 5 keyphrases per page; synonyms + word forms (morphology) in 20+ languages; bulk AI metadata with human approval; redirects prompted on move/delete; orphaned content workout; Google Docs add-on.
- AI Brand Insights (AI+): weekly analysis, 5 brand questions, ChatGPT/Gemini/Claude/Perplexity; AI visibility index 0–100 blending mentions, ranking position, citations, sentiment; citation table (URL, root domain, category, impact, #questions); competitor ranking (mentions out of 5 + first-position); sentiment % with positive/negative keywords; trend.
- WooCommerce product analysis: GTIN/ISBN/SKU, image alt, short description, product sitemaps of valuable items only; AI alt text grounded in product data + photo.
- Cornerstone method: 4–5 cornerstones per topic; stricter analysis; all related posts link to cornerstone (tail→head) and back; stale cornerstone finder (not updated in 6 months); internal link suggestions use "prominent words" and rank cornerstones first; text link counter (incoming/outgoing per post).
- Internal linking guide (Nov 2025): hubs (pillar+cluster), descriptive anchor variants, taxonomy links, related/popular posts, link new posts from older related posts, breadcrumbs/related links/subpages/siblings blocks.

## Crawl optimization (source: src/integrations/admin/crawl-settings-integration.php)
- Remove: global feed, global comment feeds, post comment feeds, author feeds, post-type feeds, category/tag/custom-tax feeds, search feeds, Atom/RDF; shortlinks, REST API links, RSD/WLW, oEmbed links, generator tag, X-Pingback, X-Powered-By headers; emoji scripts.
- Clean: campaign tracking params (utm_* → redirect to clean URL), unregistered URL params (strip unknown query args via 301).
- Internal search: filter search terms (char limit 50), block emoji/special-char searches, spam patterns (full-width CJK punctuation; "TALK:"/"QQ:"), Disallow crawling site-search URLs, redirect pretty /search/x → ?s=x; Disallow /wp-json/; block AdsBot.
- Task List (src/task-list): tasks with priority (high/medium/low) and duration in minutes; parent/child tasks: improve content SEO, improve readability, improve default meta descriptions, set search-appearance templates, enable llms.txt, delete Hello World / Sample page, create new content, complete first-time configuration.

---

## Adoption plan for super-seo (prioritised)
Sources: this file (docs + product pages, read 2026-11-30) and `references/yoast-analysis-spec.md` (Yoast SEO source, packages/yoastseo, GPL — ideas and thresholds re-implemented, no code copied).

### P1 — content analysis (biggest gap)
1. `scripts/content_analysis.py` (new, stdlib): `--keyphrase "..." [--synonyms ...] [--cornerstone] [--mode post|product|taxonomy] [--lang en|ms|id]` over a URL or .md/.mdx/.html. Implements spec §4 (keyphrase in intro/title/slug/meta/subheadings, density with length factor, keyphrase length, function-word-only keyphrase, competing links, text length, links, images/alt family, single H1, title pixel width, meta description 121–156) and §5 (subheading distribution, paragraph, sentence length, transition words, passive voice, consecutive sentence beginnings) with Yoast's 0–100 SEO roll-up and 30/60/90 readability bands. Output = traffic lights + exact fixes; `--json` for CI.
2. Malay (`ms`) language pack — Yoast has none. Start from the Indonesian lists (function words, transition words, `di-` passive with exceptions, hyphen not a word boundary), adapted to Malaysian spelling. This is a differentiator vs Yoast for the BM market.
3. Cornerstone mode: stricter thresholds (spec §3 matrix) + stale-cornerstone flag (not updated in 6 months).

### P2 — crawl/index checks Yoast does by default that crawl_audit.py should verify
4. Robots meta default `max-snippet:-1, max-image-preview:large, max-video-preview:-1` on indexable pages (flag missing max-image-preview:large — affects Discover/large images).
5. Canonical must be absent on noindex and 4xx/5xx pages; paginated pages self-canonical (not page 1); canonical strips tracking/unregistered params.
6. Sitemap hygiene per Yoast spec: exclude noindex, non-self-canonical, paginated archives, search; X-Robots-Tag noindex on sitemap responses; /sitemap.xml → index redirect; image:image entries.
7. Crawl-waste checks (from Yoast crawl optimization): utm_* / unknown params not 301-cleaned, crawlable internal search URLs, spammy search pages indexable, feed/shortlink/oEmbed/RSD/generator/X-Powered-By/X-Pingback head bloat, /wp-json/ crawlable.
8. OG completeness per Yoast chain: og:image:width/height, og:locale, article:published/modified_time; deprecated tags (og:image:secure_url, fb:app_id, og:updated_time) → info.

### P3 — AI / GEO features to match or beat
9. Schema graph rules into `schema.md` + crawl checks: one stitched @graph, stable `#/schema/<Type>/<id>` @ids, WebPage.isPartOf→WebSite, WebSite.publisher→Org, Article.mainEntityOfPage, `url` = true canonical, Person+Organization publisher for personal sites.
10. `schemamap` / schema aggregation: optional generator for a site-wide JSON-LD feed + XML schemamap (Yoast, Mar 2026) — label as emerging, not a Google requirement.
11. llms.txt generator parity: cornerstone first, 5 latest updated (≤12 months), top taxonomies, excerpt as description, never overwrite an existing file, weekly regeneration.
12. AI visibility scoring parity with Yoast AI Brand Insights: add sentiment (positive/negative terms), first-position rate, citation table by root domain/category, and a 0–100 visibility index to `ai_visibility.py` (we already do mentions/citations/trend for free).
13. Task List style output: every finding gets priority + time estimate (minutes) in reports.

### P4 — WordPress support
14. Detect WordPress + Yoast/RankMath in `project_scan.py`/crawl; read Yoast REST `yoast_head_json`, `/wp-json/wp-abilities/v1/abilities?category=yoast-seo` (WP 6.9+) so the fixer agent can update titles/meta/canonical/noindex through Yoast Abilities instead of editing templates.
15. Internal linking: orphan + cornerstone-inbound-link report ("SEO workouts"), link suggestions by prominent words (needs Premium algorithm — not in the free source).

### Premium source — now documented in `yoast-addons-premium.md`
Studied Premium 28.9 + Local/News/Video/WooCommerce/WPML. Recoverable and documented: prominent-words linking, redirect rules, keyphrase distribution, word complexity rules, related keyphrases, text formality, workouts, IndexNow, Org/Person schema, bot blocker. NOT recoverable (server-side / downloaded): morphology + frequency lists, AI prompts, Content Planner.

Original list: Prominent-words internal linking algorithm, redirect manager rules, word complexity lists, keyphrase distribution and multi-keyphrase/synonym morphology, AI generate prompts/guardrails, Content Planner, bot blocker list.
