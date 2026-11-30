# Yoast SEO Premium + add-ons — rules studied (2026-12-01)

Source studied (clean-room; rules and thresholds only, no code copied): Yoast SEO 28.9, Premium 28.9, Local 15.9, News 13.2, Video 15.3, WooCommerce 17.1, WPML SEO 5.4.0, Admin Columns Yoast add-on. Free-plugin analysis thresholds live in `yoast-analysis-spec.md`; docs/spec notes in `yoast-research.md`.

How super-seo uses this: `content_analysis.py` (assessments), `link_suggest.py` (prominent words + cosine), `redirect_check.py` (validators + exports), `schema_rules.py` (Product/Offer/LocalBusiness/VideoObject/NewsArticle/Organization), `sitemap_gen.py` (news/video/image/hreflang), `local_check.py` / `local_schema_gen.py`, `video_check.py`, `hreflang_check.py`. Where Yoast has a bug we do the correct thing and say so.

Not recoverable from the plugins: morphology/stemming data and word-frequency lists (downloaded from Yoast's server for licensed sites), AI prompts (server side), Content Planner.


### Local + Admin Columns
- Graph: main Org gets `@type ["Organization","Place",<type>]`; branch `canonical#local-branch-organization` with `parentOrganization → site#organization`; ids `#local-place`, `#local-main-place-address`, `#list`; PostalAddress needs street+postalCode+country or omitted.
- Hours: identical days grouped; closed = 00:00/00:00; 24h = 00:00/23:59; Yoast drops split-hour break (bug) → we emit 2 specs.
- Local assessments: city in SEO title (fallback H1/H2), city slug (accent-folded, spaces→-), address block present. 9 pass / 4 fail.
- KML (Placemark, coords long,lat,0); geo sitemap + Google ping deprecated.
- Store locator haversine; geo.* meta (geo.region should be ISO 3166-2).
- 219 business types (tree has errors).
- AC addon per-URL fields: keyphrase count title/content, inlinks/outlinks, index state (implicit/noindex/index), primary term, OG/Twitter fields.
### WooCommerce + News
- Product page WebPage = [WebPage, ItemPage] + BuyAction; CheckoutPage; Offer price only in priceSpecification (UnitPriceSpecification; sale: regular spec priceType ListPrice + sale spec validThrough); seller→#organization; valueAddedTaxIncluded only if tax enabled; backorder→PreOrder; ProductGroup/hasVariant/variesBy; ISBN→[Book,Product]; single-valued color/size/material/pattern; sku removed if empty; image:false fix; merchantReturnLink on Organization.
- Yoast bugs NOT to copy: variant offers w/o availability, date_i18n validThrough, www.schema.org in variesBy, variant inherits parent GTIN.
- OG: og:type product, product:price:amount/currency, product:availability, og:availability (Pinterest), retailer_item_id, condition, brand.
- Sitemap: exclude product_variation, coupons, hidden products, cart/checkout/my-account; gallery images in image:image; out-of-stock kept.
- Product assessments: short description 20–50 words green (1–19 / >50 = 5, 0 = 1; ja 40–100); lists present 9/3; all images alt 9 else 3; SKU / GTIN present 9 else 6; image count ≥4 = 9, 1–3 = 6, 0 = 3; alt 10–200 chars; product text length 200/150/100/50 (cornerstone 400/300/200).
- Meta desc fallback: short desc, else long desc cut 156 chars.
- News sitemap: news ns, publication name/language(2-char), publication_date, CDATA title, stock_tickers (≤5, EXCHANGE:TICKER); publish date ≤48h (not modified — fix yoast-research.md:63), LIMIT 1000, newest first; exclude noindex + Googlebot-News noindex; hourly cache clear; no keywords/genres. NewsArticle subtypes (6) + copyrightYear/copyrightHolder.
- super-seo gaps: no news / image sitemap (sitemap_gen.py NS:46, parse_sitemap 307-333); no store path exclusions (crawl_audit APP_PATH_HINT:63, robots_gen DEFAULT_PRIVATE:41); REQUIRED_PROPS Product only name+offers (crawl_audit:59) — no Offer/GTIN/ProductGroup validation; og parse only 5 tags (crawl_audit:569); no googlebot-news meta (crawl_audit:468); no duplicate Product/Breadcrumb graph check.

### Video + WPML
- Video detection: iframe/embed hosts (youtube, youtu.be, nocookie, vimeo, wistia/wi.st, dailymotion/dai.ly, vidyard, brightcove), `<video src|source>` + poster, wistia_async_ markers; ext list mpg|mp4|m4v|mov|ogv|webm...; one video/page in Yoast.
- Video sitemap: video ns; thumbnail_loc, title, description (CDATA), content_loc|player_loc, duration, publication_date, family_friendly yes/no, rating 0–5, ≤32 tags, uploader info=; exclude noindex / missing thumb / no player+content; 1000/file; use whitelist (Yoast leaks width/height). Google limits: duration 1–28800, desc ≤2048.
- VideoObject: `#video` @id, isPartOf WebPage/Article, Article.video ref, name, description, thumbnailUrl, uploadDate, embedUrl, contentUrl, duration ISO (Yoast >/>= bug), isFamilyFriendly, inLanguage, width/height.
- OG video: og:video, og:video:type text/html, duration, width/height; ya:ovs:*; thumb as og:image only if none.
- Lite YouTube facade: picture maxres(≥801px)/hq, naturalWidth<150 fallback, role=button, iframe autoplay on click.
- Video assessments: "video" in title (9/6); body ≤150 → 6, 151–399 → 9, ≥400 → 6.
- YouTube API: embeddable=false → no player; thumbnail chain maxres→standard→high→medium→default; refetch 30 days; Vimeo/YouTube oEmbed keyless.
- Verified bot: reverse DNS googlebot.com / search.msn.com + forward confirm.
- WPML: hreflang moved to sitemap xhtml:link when sitemap on (avoid duplicates); self-ref included; missing translations omitted; noindex excluded; x-default = default-lang URL only if exists; canonical/og:url per language; duplicate translation → canonical to original; robots copied to translations; inLanguage from locale `_`→`-`; directory mode = one combined sitemap, secondary-language sitemap 404; domain mode = per-domain sitemap.
- Gaps: hreflang_check skips other-host sitemaps (264-269); no canonical-cross-language check, x-default membership, og:locale/inLanguage consistency, partial coverage; sitemap_gen no xhtml:link/video; schema.md VideoObject minimal; crawl_audit:312 only counts iframes; no og:video; youtube ext lacks embeddable/privacy/oEmbed/emit-schema.

### Premium PHP
- Prominent words (JS module 81571 in free analysis.js): ≥100 words; body w/o headings + attributes (keyphrase, synonyms, title, meta desc, subheadings) ×3; drop function words; 2–4-letter ALLCAPS = abbreviation; stem+merge; min occ 4 (stemmer) / 2 (no stemmer); top 100 → sent top 20 (30 if no function words).
- Link suggestions: tfidf = weight/df (not log), cosine over full vectors, batch 1000, limit 5, round 2 dp; cornerstone listed first (ordering only); exclude self; workouts exclude pages already linking to target.
- Redirects: 301/302/307/410/451, plain + regex; validators: control chars (err), relative origin (warn), self (err), unique origin (err), target present except 410/451 (err), wp-json (warn), HEAD target non-200/301 (warn), endpoint loop (err) / chain (warn → direct). Match exact → no trailing slash → with slash; plain before regex. Redirected origins removed from sitemap. Auto 301 on slug change; delete → offer 301/410. Exports: CSV `Origin,Target,Type,Format`; Apache `Redirect 301 "/old" "/new"` / RedirectMatch; .htaccess block; nginx `location … return 301` + X-Redirect-By.
- IndexNow: key 100 chars [a-zA-Z0-9-] at /yoast-index-now-{key}.txt; api.indexnow.org; ping on publish/unpublish, production only, +home URL for posts, throttle 120s/post.
- Workouts: cornerstone (all cornerstones + top 20 most-linked); orphaned = inlinks <3 (null), published, not noindex, oldest first, limit 10, minimumLinks 2; actions noindex / trash+301 / cornerstone / suggestions. Stale cornerstone = modified > 6 months.
- Org schema: description ≤2000, email, telephone, legalName, foundingDate YYYY-MM-DD, numberOfEmployees QuantitativeValue for ranges, vatID, taxID, iso6523Code, duns, leiCode, naics. Publishing principles (7): publishingPrinciples, ownershipFundingInfo, actionableFeedbackPolicy, correctionsPolicy, ethicsPolicy, diversityPolicy, diversityStaffingReport (published non-password pages only). Person: honorificPrefix/Suffix, birthDate, gender, award, knowsAbout, knowsLanguage, jobTitle, worksFor (string — we use @id). Mastodon sameAs + rel=me.
- Bot blocker: only Google-Extended, GPTBot, CCBot (we already exceed).
- AI: server-side (no prompts); fixable assessments: keyphrase intro/density/distribution/subheadings, sentence length, paragraph length; bulk titles/meta (≤20, content truncated 300 tokens); minimal content ≤300 chars.
- Task list premium: workouts 30 min, org schema 20 min, social templates 10 min high, social images 5 min/child (modified last 2 months).
- Gaps: no link suggestion engine, no redirect map validator/exporter, no sitemap-redirect check (partial), no slug-change redirect from drift, no under-linked (<3) report, Org/Person/publishing fields, IndexNow change ping/throttle, social coverage tasks.

### Premium JS
- Assessment logic lives in free analysis.js; spec §4.18/4.19/5.8/5.9 confirmed.
- Distribution: max gap between sentences scoring >3 (sentinels −1,N) as % ; ≤30 good 9, ≤50 ok 6, else 1; not found → 100%.
- Word complexity: en/es/de/fr only; en len>7 not capitalised not in freq list (singularised); de >10 strip en|e|s; es >7 strip plural; fr >9 strip elision; % over all words; <10% → 9 else 6 (cornerstone 3). No freq list → nothing complex.
- Related keyphrases: up to 4 + focus; each own score via 7 assessments (introduction, length, density, meta desc, competing links, function words in keyphrase, alt stuffing); not merged into main score.
- Morphology data downloaded from my.yoast.com (not shipped) → no stemmer without it (identity).
- Text formality tree (en, case-sensitive pronoun lists, ≥50 chars): features cps, wps, inf, fml — thresholds inf 0.01806/0.04157/0.06275, cps 90.87/73.80/86.60/172.26, fml 0.05697/0.000704, wps 24.83 Tree: `if inf<=0.01805790513753891: (if cps<=90.87325286865234: informal if cps<=73.79549026489258 else (formal if cps<=86.5999984741211 else informal)) else (formal if cps<=172.26373291015625 and fml<=0.05696944147348404 else informal); elif inf<=0.04157066158950329: (informal if wps<=24.832167625427246 else (formal if fml<=0.0007042253273539245 else informal)); elif inf<=0.06274875998497009: (informal if inf<=0.06258514896035194 else formal); else informal`. inf words: I you me my mine your yours myself yourself yourselves; fml words: we they their theirs themselves us our ours ourselves it its itself. cps = chars/sentence, wps = words/sentence.
- Prominent words insights: body only, min 5, top 20.
- AI fixes: 6 assessments, token est len/4, ≤2000, prompts server-side (not recoverable).
- Bundles in this folder were patched (licence-check branch) — keep out of git.

### super-seo gaps found (local)
- `local_check.py:32-35` LOCAL_TYPES only 22 types (bug: Bakery/Plumber not detected); no per-node value validation (E.164, geo range, ISO country/currency, empty telephone[]); no @id graph checks; no hours validator / visible-vs-schema; no city-in-title/slug/address-visible; no hub ItemList check; no generator; inlinks computed in crawl_audit.py:754-773 but not stored per page.
