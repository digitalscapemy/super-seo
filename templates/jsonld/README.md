# JSON-LD templates

Fill every `[REPLACE ...]` (crawl_audit.py flags leftovers as `jsonld_placeholder`). Delete properties you cannot fill
truthfully. Validate with `python scripts/schema_rules.py <file-or-url>` and Google's Rich Results Test.

| File | Use |
|---|---|
| `saas-graph.json` | SaaS site: Organization, WebSite, SoftwareApplication, WebPage |
| `publisher-organization.json` | Organization with legal IDs, QuantitativeValue employees, publishing-principles / trust URLs (Yoast Premium fields + news-publisher extras), and an author Person with E-E-A-T fields (`worksFor` as an @id, not a string) |
| `news-article.json` | NewsArticle subtype graph: WebPage, article, primary image, VideoObject linked through `video`, `copyrightYear` / `copyrightHolder` (Yoast News) |
| `product-group.json` | Store product with variants: `ItemPage` + `BuyAction`, ProductGroup / hasVariant / variesBy (canonical https://schema.org URLs), per-variant GTIN and availability, sale vs strikethrough price, shipping and return policy by @id |

Differences from Yoast's own output (deliberate): every variant offer has `availability`; `validThrough` is ISO 8601;
`variesBy` uses `https://schema.org/...` (no www); variants never inherit the parent GTIN; split opening hours become two
specs (see `scripts/local_schema_gen.py`).
