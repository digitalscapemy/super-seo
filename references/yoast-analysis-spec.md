# Yoast SEO content analysis (YoastSEO.js): implementable spec

Source: sparse clone of `Yoast/wordpress-seo` (GPL), package `packages/yoastseo`. All paths below are relative to
`packages/yoastseo/src/` unless they start with `packages/` or `inc/`. Numbers come from the code. Where code and the
bundled scoring docs (`scoring/assessments/scoringDocumentation/*.md`) disagree, the code wins and the difference is noted.
This document describes the logic and the numbers. It does not reproduce Yoast code; write your own implementation.

---

## 0. Pipeline in one page

1. **Paper (input).** Fields used by the analysis: `text` (HTML body), `keyword` (focus keyphrase), `synonyms`
   (comma-separated, Premium), `title` (SEO title, after replacement variables), `titleWidth` (pixels, measured by
   the UI), `description` (meta description), `slug`, `permalink` (site URL, used to classify links), `locale`, `date`
   (shown in the snippet), `textTitle` (the post title, used by the Premium Title check), `isFrontPage`, `providedImages`
   (products). See `values/Paper.js`.
2. **Tree build** (`parse/build/`). The HTML is parsed into a tree of paragraphs, headings, sentences and tokens.
   Loose phrasing content is wrapped in *implicit paragraphs* (`combineIntoImplicitParagraphs.js`). **Always removed
   from analysis** (`parse/build/private/alwaysFilterElements.js`): `blockquote, code, pre, kbd, samp, var, q, cite,
   iframe, object, canvas, svg, math, script, style, noscript, template, textarea, input, form, meter, progress,
   title, meta, link, base, head, slot, portal, map, output, #comment`, plus elements with classes
   `yoast-table-of-contents`, `yoast-reading-time__wrapper`, `yoast-ai-summarize`, `#breadcrumbs` and many
   `elementor-*` widget classes. Quotes and code therefore never count toward word counts, keyphrase counts or readability.
3. **Researcher** (`languageProcessing/getResearcher.js`). Chosen by the language part of the locale. 22 languages have
   one: `ar ca cs de el en es fa fr he hu id it ja nb nl pl pt ru sk sv tr`. Everything else (including **Malay `ms`**)
   gets `languages/_default/Researcher.js`, which has **no function words, no transition words, no passive voice, no
   sentence beginnings, no Flesch and no function-words-in-keyphrase research**.
4. **Assessor.** Runs every applicable assessment. Each assessment returns a score (an integer, sometimes negative) and a
   feedback text, or an empty result, which is then hidden.
5. **Aggregation.** SEO uses a mean of scores on a 0-100 scale. Readability and inclusive language use penalty points that map to
   30/60/90. Section 2 has the details.

### 0.1 Tokenisation
- **Words** (`languageProcessing/helpers/word/getWords.js`): sanitize (strip tags), split on whitespace, strip
  punctuation from each piece, drop empties. Body word count = `wordCountInText` research: text with ignored HTML blocks
  and shortcodes removed, then counted (`researches/wordCountInText.js`). Density and related checks use
  `getAllWordsFromTree` (words of the filtered tree).
- **Sentences** (`helpers/sentence/SentenceTokenizer.js`). Split at `.` and at the delimiters `” 〞 〟 „ 』 › » ’ ‛ `
  " ? ! … ۔ ؟`. A full stop does not split after a known abbreviation (`languages/en/config/abbreviations.js`) or after a
  single-letter initial. A new sentence must start with a valid beginning (uppercase letter, digit, quote, and so on).
  Every block element (paragraph, heading, list item) holds its own sentences, so a sentence never crosses a block.
- **Word boundaries for matching** (`helpers/word/addWordboundary.js`): a match must be preceded by start-of-string or
  one of `space, nbsp, —, ۔ ؟ ، ؛, \n \r \t . , ( ) ” “ 〝 〞 〟 ‟ „ " + - ; ! ¡ ? ¿ : / » « ‹ › < >` or an apostrophe, and
  followed by the same set (or apostrophe + boundary). **Indonesian (`id`) removes `-` and `—` from the boundary set**, so
  `anak-anak` is one word. `id` also sets `areHyphensWordBoundaries: false` and has a custom token splitter that splits
  only on whitespace and en/em dashes.
- Matching is **case-insensitive** and also tries a **transliterated** form of the keyphrase (diacritics folded, for
  example `é→e`, plus the WordPress transliteration table) (`helpers/match/matchTextWithTransliteration.js`, `config/transliterations*.js`).
  Turkish dotted and dotless i variants are handled.

### 0.2 Keyphrase forms (the `morphology` research, `researches/getWordForms.js`, `helpers/morphology/buildTopicStems.js`)
- Lowercase and trim the keyphrase and each synonym (synonyms are split on commas).
- **Exact match request:** the keyphrase (or a synonym) is wrapped in double quotes of any kind (`isDoubleQuoted`). Then
  the whole quoted phrase is one "word", nothing is filtered and there are no forms. Matching then requires the
  tokens to be consecutive and in order (`matchWordFormsWithSentence.js` → `findExactMatchKeyphraseInSentence`).
- Otherwise split into words (hyphen is a boundary unless the language says otherwise). **Remove function words**
  (language list `config/functionWords.js`), but **only if at least one word remains**. A keyphrase made only of
  function words keeps all its words and triggers the "function words in keyphrase" check.
- Each remaining word becomes a *stem/original* pair. **Free:** stem = the word itself (`baseStemmer`), so the only form
  is the word as typed (normalised quotes). Arabic, Farsi and Hebrew also add basic prefix forms (`createBasicWordForms`).
  **Premium (morphology data):** a language stemmer runs over every word of the paper. Every paper word that has the same
  stem as a keyphrase word becomes an accepted form (that is, forms are collected *from the text*, not generated).
- Result: `keyphraseForms = [[forms of word1], [forms of word2], …]`, and `synonymsForms = [ [[…],[…]], … ]`.
  **Keyphrase length** = number of entries in `keyphraseForms` (content words; 1 for an exact-match phrase).

### 0.3 Match primitives
- **`findTopicFormsInString(topic, text, useSynonyms)`** (`helpers/match/findKeywordFormsInString.js`): for each
  keyphrase word, does any of its forms occur in `text` (word-boundary regex)? `percentWordMatches = round(found/total*100)`.
  If it is under 100 and synonyms are allowed, compute the same for each synonym and take the best one if it is strictly
  better. This is a bag-of-words test: order and proximity are ignored.
- **Per-sentence count** (`researches/keywordCount.js`): in each sentence, count the token matches of every keyphrase
  word (over all its forms). The sentence counts only if *every* word matched at least once, and then it contributes
  `min(count per word)` occurrences. The total is summed over sentences. Synonyms are **not** used here.

---

## 1. Score to colour (individual assessments)

`scoring/interpreters/scoreToRating.js`

| Score | Rating | Light |
|---|---|---|
| -1 | error | (error) |
| 0 | feedback | grey |
| ≤ 4 (includes all negatives) | bad | red |
| 5–7 | ok | orange |
| > 7 (8, 9) | good | green |

An assessment can return **no result**: no score and no text. Such results are dropped (`Assessor.isValidResult` needs
both a score and a text). This is how the "only flag problems" checks stay hidden when everything is fine.

## 2. Overall scores and traffic lights

### 2.1 SEO overall (0–100)
- `scoring/scoreAggregators/SEOScoreAggregator.js`, `ValidOnlyResultsScoreAggregator.js`, `scoring/assessors/assessor.js`.
- **overall = round( Σ scores × 100 / (n × 9) )**, over all results that have a score (`hasScore`). A grey `0`
  (function words only) **is included** and lowers the mean. Negative scores (−10, −20, −50, −999, −10000) are summed as they are,
  so a single one can push the result to 0 or below. `NaN` becomes 0.
- **Colour of the overall score** (`scoring/renderers/AssessorPresenter.js` divides by 10, then applies `scoreToRating`.
  The PHP side `inc/class-wpseo-rank.php` uses the same bands):

| Overall | Rank |
|---|---|
| 0 / no focus keyphrase | n/a (grey: "no focus keyphrase") |
| 1–40 | bad (red, "Needs improvement") |
| 41–70 | ok (orange) |
| 71–100 | good (green) |

### 2.2 Readability overall (30 / 60 / 90)
- Code paths: `scoring/assessors/contentAssessor.js` (legacy assessor) and `scoring/scoreAggregators/ReadabilityScoreAggregator.js` (worker).
- Each valid result has a rating. Penalty points: **bad = 3, ok = 2, good = 0** with *full support*, and **bad = 4, ok = 2,
  good = 0** with *partial support*. Grey (0) adds nothing.
- *Full support*: the legacy assessor treats a language as fully supported when **all** its readability assessments are
  applicable to that language. The aggregator uses a fixed list instead: `en, nl, de, it, ru, fr, es`.
- Total penalty → score:

| | Full support | Partial support |
|---|---|---|
| 30 (red) | penalty > 6 | penalty > 4 |
| 60 (orange) | penalty 5–6 | penalty 3–4 |
| 90 (green) | penalty ≤ 4 | penalty ≤ 2 |

- Edge cases: 0 valid results gives 30 in the assessor. Exactly 1 valid result gives 30 in the assessor, while the
  aggregator returns 0 ("not available") for ≤ 1 result.

### 2.3 Inclusive language overall (English only)
`scoring/assessments/inclusiveLanguage/configuration/scores.js`. Each flagged phrase is 3 (red, never inclusive) or 6
(orange, potentially non-inclusive). Overall: any 3 → 30, else any 6 → 60, else 90.

---

## 3. Which assessments run where (assessor matrix)

Files: `scoring/assessors/seoAssessor.js`, `cornerstone/seoAssessor.js`, `productPages/seoAssessor.js`,
`productPages/cornerstone/seoAssessor.js`, `collectionPages/seoAssessor.js` (+cornerstone), `storeBlog/seoAssessor.js`
(+cornerstone), `storePostsAndPages/seoAssessor.js`, `taxonomyAssessor.js`, `relatedKeywordAssessor.js`, `contentAssessor.js`,
`cornerstone/contentAssessor.js`, `productPages/contentAssessor.js` (+cornerstone), `bundledPlugins/previouslyUsedKeywords.js`.

Legend: ● = runs with default config, C = cornerstone override, P = product config, — = absent, Pr = added by Premium,
W/S = added by WooCommerce SEO or Shopify (not in this repo).

| Assessment (identifier) | Post/page | Cornerstone | Product | Collection | Store blog | Taxonomy | Related kp |
|---|---|---|---|---|---|---|---|
| Keyphrase in introduction `introductionKeyword` | ● | ● | ● | ● | — | ● | ● |
| Keyphrase length `keyphraseLength` | ● | ● | P (4–6) | ● | ● | ● | ● |
| Keyphrase density `keyphraseDensity` | ● | ● | ● | ● | — | ● | ● |
| Keyphrase in meta description `metaDescriptionKeyword` | ● | ● | ● | ● | ● | ● | ● |
| Meta description length `metaDescriptionLength` | ● | C (3/3) | ● (C in product cs) | ● | ● (C) | ● | — |
| Keyphrase in subheadings `subheadingsKeyword` | ● | C (250) | ● (C) | — | — | — | — |
| Competing links `textCompetingLinks` | ● | ● | ● | — | — | — | ● |
| Images `images` | ● | ● | P (≥4) | — | — | — | — |
| Alt text length `altTextLength` | ● | ● | ● | — | — | — | — |
| Duplicate alt text `duplicateAltText` | ● | ● | ● | — | — | — | — |
| Redundant phrase in alt `redundantPhraseInAltText` | ● | ● | ● | — | — | — | — |
| Non-descriptive alt `nonDescriptiveAltText` | ● | ● | ● | — | — | — | — |
| Keyphrase stuffing in alt `keyphraseStuffingInAltText` | ● | ● | ● | — | — | — | ● |
| Text length `textLength` | ● (300) | C (900) | P (200; cs 400) | taxonomy (30) | — | taxonomy (30) | — |
| Outbound links `externalLinks` | ● | ● | — | — | — | — | — |
| Internal links `internalLinks` | ● | ● | — | — | — | — | — |
| Keyphrase in SEO title `keyphraseInSEOTitle` | ● | ● | ● | ● | ● | ● | — |
| SEO title width `titleWidth` | ● | ● | ● | ● | ● | ● | — |
| Keyphrase in slug `slugKeyword` | ● | C (okay=3) | ● (C) | ● | ● (C) | ● | — |
| Function words in keyphrase `functionWordsInKeyphrase` | ● | ● | ● | ● | ● | ● | ● |
| Single H1 `singleH1` | ● | ● | ● | ● | — | ● | — |
| Previously used keyphrase (bundled plugin) | ● | ● | ● (not Shopify) | — | ? | ● | ● |
| Keyphrase distribution `keyphraseDistribution` | Pr | Pr | Pr / S | Pr / S | — | — | — |
| Title `textTitleAssessment` | Pr | Pr | Pr / S | Pr / S | — | — | — |
| Image alt attributes `imageAltTags` | — | — | W/S | — | — | — | — |
| Product identifier / SKU | — | — | W/S | — | — | — | — |

| Readability assessment | Post/page | Cornerstone | Product | Product cornerstone |
|---|---|---|---|---|
| Subheading distribution `subheadingsTooLong` | 300/350 | 250/300 | 300/350 | 250/300 |
| Paragraph length `textParagraphTooLong` | 150/200 | 150/200 | 70/100 | 70/100 |
| Sentence length `textSentenceLength` | 25%/30% | 20%/25% | 20%/25% | 15%/20% |
| Transition words `textTransitionWords` | ● | ● | ● | ● |
| Passive voice `passiveVoice` | ● | ● | ● | ● |
| Text presence `textPresence` | ● | ● | ● | ● |
| Consecutive sentences `sentenceBeginnings` | ● | ● | — | — |
| Word complexity `wordComplexity` | Pr | Pr (3) | Pr / S | Pr / S |
| Text alignment `textAlignment` | Pr | Pr | Pr | Pr |
| Lists `listsPresence` | — | — | W/S | W/S |

---

## 4. SEO assessments (detailed)

Score lines read "condition → score (colour)". *kp* = keyphrase. "Content words" = keyphrase words after function-word
filtering (0.2).

### 4.1 Keyphrase in introduction (`introductionKeyword`)
Files: `scoring/assessments/seo/IntroductionKeywordAssessment.js`, `languageProcessing/researches/findKeywordInFirstParagraph.js`. Uses synonyms: **yes**.
- **First paragraph** = the first `<p>` node of the tree (explicit or implicit), skipping (a) implicit paragraphs inside
  `<figcaption>` and (b) paragraphs whose first child starts with a `[caption]`, `[gallery]`, `[embed]` or `[playlist]` shortcode.
  Headings are not paragraphs, so an H1/H2 before the first paragraph is ignored.
- For each sentence of that paragraph, run `findTopicFormsInString` with synonyms. A sentence with 100 % matches sets
  `foundInOneSentence`. Otherwise test the whole paragraph text: 100 % sets `foundInParagraph`.

| Condition | Score |
|---|---|
| no kp or no text | 3 (red) |
| all content words (of kp or one synonym) in one sentence of paragraph 1 | 9 (green) |
| all content words in paragraph 1 but spread across sentences | 6 (orange) |
| otherwise | 3 (red) |

### 4.2 Keyphrase length (`keyphraseLength`)
Files: `seo/KeyphraseLengthAssessment.js`, `researches/keyphraseLength.js`. Synonyms: no. Length = number of content words
(0.2). An exact-match (quoted) kp counts as 1. Japanese counts **characters**.

Default (languages **with** a function-word list):

| Length | Score |
|---|---|
| 0 (no kp) | −999 (red, "set a focus keyphrase") |
| 1–4 | 9 |
| 5–8 | 6 |
| ≥ 9 | 3 |

Languages **without** a function-word list (default researcher, so this includes Malay): 1–6 → 9, 7–9 → 6, ≥10 → 3.

Product pages (`isProductPage=true`, recMin 4, recMax 6, acceptMin 2, acceptMax 8): 0 → −999; 4–6 → 9; ≤2 → 3;
3 → 6; 7–8 → 6; ≥9 → 3. **de/nl/sv product** (`languages/{de,nl,sv}/config/keyphraseLength.js`): 3–6 → 9; 1 → 3; 2 → 6;
7 → 6; ≥8 → 3. **ja**: default good 1–12 chars, ok 13–18, bad >18. ja product: good 8–12, bad ≤4 or >18, ok otherwise.

### 4.3 Keyphrase density (`keyphraseDensity`)
Files: `seo/KeywordDensityAssessment.js`, `researches/getKeywordDensity.js`, `researches/keywordCount.js`,
`scoring/helpers/assessments/recommendedKeywordCount.js`, `keyphraseLengthFactor.js`. Synonyms: **no**.
- `count` = per-sentence count (0.3). Every content word must appear in the same sentence. With n full sets in a sentence
  the sentence adds `min` over words. Exact match (quoted) = consecutive tokens.
- `W` = number of words in the tree. `density = count / W × 100`.
- **Length factor** `f(L) = 0.7 + L/3` (L = kp length). **Adjusted density** `kd = density × f(L)`.
- Boundaries: Free (no morphology data): min 0.5, max 3.0, overMax 4.0. With Premium word forms: min 0.5, **max 3.5**, overMax 4.0.
- Recommended counts (shown in the feedback): `raw = densityBound × W / (100 × f(L))`. The minimum is `ceil(raw)` and the
  maximum is `floor(raw)`, both floored at 2.

**W ≥ 100:**

| Condition (checked in this order) | Score |
|---|---|
| no kp or no text | −50 (red) |
| count = 0 | 4 (red, "focus on your keyphrase") |
| 0 ≤ kd < 0.5, **or count = 1** | 4 (red) |
| 0.5 ≤ kd ≤ max, **or (count = 2 and min recommended ≤ 2)** | 9 (green) |
| max < kd ≤ 4 | −10 (red, "don't overoptimize") |
| kd > 4 | −50 (red) |

**W < 100 (short text):** min = 1, max = 2 if W > 50 else 1. count 0 → 4; min ≤ count ≤ max → 9;
count = max+1 → −10; count > max+1 → −50.

Note: the docs say a step of 214 words per extra required occurrence for a 1-word kp. That follows from `ceil(0.5 × W / (100 × 1.033))`.

### 4.4 Keyphrase in meta description (`metaDescriptionKeyword`)
Files: `seo/MetaDescriptionKeywordAssessment.js`, `researches/metaDescriptionKeyword.js`. Synonyms: **yes**.
- Split the description into sentences. In each sentence, full kp matches = min over kp words of the number of matches of
  that word's forms. Remove the matched text, then do the same for each synonym. Sum over sentences and topics.

| Condition | Score |
|---|---|
| no kp or no description | 3 |
| total = 1 or 2 | 9 |
| total ≥ 3 | 3 ("over the advised maximum of 2") |
| total = 0 | 3 |

### 4.5 Meta description length (`metaDescriptionLength`)
Files: `seo/MetaDescriptionLengthAssessment.js`, `helpers/word/countMetaDescriptionLength.js`.
- Length = characters of the description. **If a date shows in the snippet and the description is not empty, add
  `len(date) + 3`** (for " - "). Taxonomies have no date.

| Length L | Default | Cornerstone (all cs assessors) |
|---|---|---|
| 0 | 1 (red) | 1 |
| 1–120 | 6 (orange, "too short") | 3 (red) |
| 121–156 | 9 | 9 |
| ≥ 157 | 6 (orange, "too long") | 3 (red) |

Japanese: short ≤ 60, good 61–80, long > 80 (`languages/ja/config/metaDescriptionLength.js`).

### 4.6 Keyphrase in subheadings (`subheadingsKeyword`)
Files: `seo/SubHeadingsKeywordAssessment.js`, `researches/matchKeywordInSubheadings.js`. Synonyms: **yes**.
- Count only **H2 and H3** nodes that contain at least one sentence (`n`).
- A heading *reflects the topic* when the share of matched kp content words in it (best of kp or a synonym, measured
  over the heading's sentences) is **> 50 %** for languages with function words, or **= 100 %** for languages without them. `m` = number of reflecting headings.
- `minH = ceil(0.3 n)`, `maxH = floor(0.75 n)`. Text length = words in tree (ja: characters).

| Condition (in order) | Score |
|---|---|
| no kp or no text | 1 |
| n = 0 and text ≥ 300 words (cs 250; ja 600/500 chars) | 2 (red) |
| n = 0 and shorter text | 9 (green, "text short enough") |
| 0 < m < minH | 3 |
| n > 1 and m > maxH | 3 ("over-optimised") |
| n = 1 and m = 1 | 9 |
| minH ≤ m ≤ maxH | 9 |
| otherwise (m = 0) | 3 |

Quirk: with n = 2 and m = 2, maxH = 1, so the result is 3 (too many).

### 4.7 Competing links (`textCompetingLinks`)
Files: `seo/TextCompetingLinksAssessment.js`, `researches/getAnchorsWithKeyphrase.js`. Synonyms: **yes**.
- Take every `<a>` in the tree. Drop links to the page itself (href equals the permalink, or a relative `#fragment`).
- Keep anchors whose text contains 100 % of the kp (or of a synonym) content words.
- Then keep only anchors whose **every** word, after removing function words when any content words remain, matches some
  form of the kp (or of one synonym). An exact-match kp needs every anchor word to be part of the quoted phrase.
  "cat and dog" matches "cat and dog" but not "cat" or "cat and dog food".

| Condition | Score |
|---|---|
| 0 such anchors (also when there is no kp) | 8 (green) |
| ≥ 1 | 2 (red) |

### 4.8 Keyphrase in SEO title (`keyphraseInSEOTitle`)
Files: `seo/KeyphraseInSEOTitleAssessment.js`, `researches/findKeyphraseInSEOTitle.js`. Synonyms: **no**.
- First try an **exact match**: the whole kp string (quotes removed when quoted) as a word-boundary, case-insensitive
  match in the title. Its position is the character index. If everything before that index consists only of function
  words, the position becomes 0 (so "The best X" counts as starting with X).
- Otherwise check that **all content words** occur (`findTopicFormsInString`, no synonyms). For Arabic and Hebrew,
  prefixed articles are also tried to find an exact match.

| Condition | Score |
|---|---|
| no kp or no title | 2 |
| exact match at position 0 | 9 |
| exact match elsewhere | 6 |
| all words present, not exact | 6 (ja: 9 if position 0) |
| quoted kp and not found exactly | 2 |
| otherwise | 2 |

### 4.9 SEO title width (`titleWidth`)
Files: `seo/PageTitleWidthAssessment.js`, `researches/pageTitleWidth.js`, `packages/js/src/helpers/measureTextWidth.js`.
- The width in **pixels** comes from the UI. It renders the title in a hidden div with **Arial/sans-serif, 20 px,
  weight 400** and reads `offsetWidth`. The separator and site-name variables are excluded. To approximate this in Python,
  sum per-character advance widths of Arial at 20 px (Arial units/2048 × 20).

| Width w (px) | Score |
|---|---|
| 0 (or exactly 1, a quirk) | 1 (red, "please create an SEO title") |
| 1 < w ≤ 400 | `widthTooShort`: default 6, but **every shipped assessor overrides it to 9** (short is fine) |
| 400 < w ≤ 600 | 9 |
| > 600 | 3 (red) |

### 4.10 Keyphrase in slug (`slugKeyword`)
Files: `seo/UrlKeywordAssessment.js`, `researches/keywordCountInUrl.js`, `helpers/url/parseSlug.js`. Synonyms: no.
- The slug's `-` and `_` become spaces. kp forms are built with hyphens treated as word boundaries.
  `percentWordMatches` via `findTopicFormsInString`.
- Not applicable on the front page, or when the language has no `keywordCountInSlug` research.

| Condition | Default | Cornerstone |
|---|---|---|
| no kp or no slug | 3 | 3 |
| kp length ≤ 2: 100 % of words | 9 | 9 |
| kp length ≤ 2: less | 6 | 3 |
| kp length ≥ 3: > 50 % | 9 | 9 |
| kp length ≥ 3: ≤ 50 % | 6 | 3 |

### 4.11 Text length (`textLength`)
Files: `seo/TextLengthAssessment.js`, `researches/wordCountInText.js`. Ranges are lower-inclusive and upper-exclusive.

| Profile | ≥ recMin → 9 | slightly below → 6 | below → 3 | far below → −10 | very far below → −20 |
|---|---|---|---|---|---|
| Default (post/page) | ≥300 | 250–299 | 200–249 | 100–199 | 0–99 |
| Cornerstone | ≥900 | 400–899 | 300–399 **→ −20** | <300 → −20 | <100 → −20 |
| Product | ≥200 | 150–199 | 100–149 | 50–99 | 0–49 |
| Product cornerstone | ≥400 | 300–399 | 200–299 **→ −20** | <200 → −20 | |
| Taxonomy / collection (+cs) | ≥30 → 9 | 10–29 → 6 | 1–9 → 3 | — | 0 → −20 |

Japanese (characters, `languages/ja/config/textLength.js`): default 600/500/400/200. Cornerstone 1800/800/600
(below → −20). Product 400/300/200/100. Product cs 800/600/400. Taxonomy/collection 60/20/1.

### 4.12 Outbound links (`externalLinks`) and internal links (`internalLinks`)
Files: `seo/OutboundLinksAssessment.js`, `seo/InternalLinksAssessment.js`, `researches/getLinkStatistics.js`,
`helpers/link/getLinkType.js`, `helpers/link/checkNofollow.js`, `helpers/url/url.js`.
- Anchors come from the text after removing ignored HTML blocks.
- **Type:** a non-http(s) protocol (mailto:, tel:, javascript:) or a relative `#fragment` → *other* (ignored). An href
  that starts with a single `/` → internal. Same hostname as the permalink → internal. Anything else → external.
- **Nofollow:** `rel` split on whitespace contains `nofollow`. `sponsored` and `ugc` do not count as nofollow.

| Condition | Outbound | Internal |
|---|---|---|
| none of that type | 3 (red) | 3 (red) |
| all of that type nofollow | 7 (orange) | 7 (orange) |
| mix of follow and nofollow | 8 (green) | 8 (green) |
| all followed | 9 | 9 |

Not present on product, collection, store-blog or taxonomy pages.

### 4.13 Images (`images`)
Files: `seo/ImageCountAssessment.js`, `researches/imageCount.js`. Counts the images in the text (or `providedImages`).
Products can also count videos.

| Count | Default | Product |
|---|---|---|
| 0 | 3 | 3 |
| 1–3 | 9 | 6 ("we recommend at least 4") |
| ≥ 4 | 9 | 9 |

### 4.14 Alt-text family (newer checks, flag-only: no green state, hidden when nothing is flagged)
Files: `seo/AltTextLengthAssessment.js`, `seo/DuplicateAltTextAssessment.js`, `seo/RedundantPhraseInAltTextAssessment.js`,
`seo/NonDescriptiveAltTextAssessment.js`, `seo/KeyphraseStuffingInAltTextAssessment.js`, researches with the same names.
Images without alt text are never flagged by these checks.

| Check | Flag condition | Score |
|---|---|---|
| Alt text length | alt ≤ 10 chars **or** ≥ 200 chars (ja: 5 / 100) | 6 |
| Duplicate alt | ≥ 2 different images (different `id`, else `src`) share an alt text after trim + lowercase | 6 |
| Redundant phrase | the **first sentence** of the alt matches the language regex ("image of", "picture showing", "this image depicts"…; ar, en, hu, id, ja, tr and others have lists) | 6 |
| Non-descriptive | the **whole** alt is a placeholder ("untitled", "n/a", "alt text"), only digits or punctuation, a file name (camera/phone/WhatsApp/screenshot patterns, `*.jpg`), the image's own file name (also its `-1024x576`-style resized names), or a generic default ("product image", "image 1"). The phrase lists are English-only; the file-name patterns apply to all languages | 3 |
| Keyphrase stuffing (only when there is a kp) | per alt, count kp **plus** synonym matches (all content words within one sentence; the tokens a topic used are not reused). count > 2, or > 1 for a quoted kp → *overused*; count = 2 → *twice* | any overused → 3; only twice → 6 |

### 4.15 Single H1 (`singleH1`)
Files: `seo/SingleH1Assessment.js`, `researches/h1s.js`. Counts `<h1>` nodes **in the body text** that have non-empty
text (the theme's post-title H1 is not part of `text`).

| Condition | Score |
|---|---|
| ≤ 1 H1 | 8 (green) |
| ≥ 2 H1 | 1 (red) |

### 4.16 Function words in keyphrase (`functionWordsInKeyphrase`)
Files: `seo/FunctionWordsInKeyphraseAssessment.js`, `researches/functionWordsInKeyphrase.js`. Applies only when there is a
kp and the language has the research. The default researcher (Malay) removes it.
- If the kp is not quoted and **every** word is a function word → score **0** (grey) with a feedback text. Otherwise no
  result. Note: the 0 still counts in the SEO mean (2.1).

### 4.17 Previously used keyphrase (Free, bundled plugin)
File: `bundledPlugins/previouslyUsedKeywords.js`. Needs a site index (in WordPress, an AJAX lookup of other posts with
the same focus kp, exact string).

| Condition | Score |
|---|---|
| no kp | 1 |
| used 0 times before | 9 |
| used once | 6 |
| used > 1 time | 1 |

### 4.18 Keyphrase distribution (**Premium**) (`keyphraseDistribution`)
Files: `seo/KeyphraseDistributionAssessment.js`, `researches/keyphraseDistribution.js`. Synonyms: **yes**.
- Use the tree sentences. Consecutive list-item "sentences" without terminal punctuation are merged.
- Each topic (kp and each synonym) is scored for every sentence. For languages with function words, a topic shorter
  than **4 content words** needs 100 % of its words in the sentence; a topic of 4 or more words needs ≥ 50 % (ja: topic length
  is measured in characters, threshold 7). Languages without function words always need 100 %. A matching sentence
  scores 9, otherwise 3. A sentence's score is the max over topics.
- If there are **≥ 15 sentences**, find the longest run of consecutive sentences without the topic, also counting the run
  before the first and after the last topic sentence. `distraction% = maxRun / N × 100`. With fewer than 15 sentences:
  10 if any sentence matches, else 100.

| Condition | Score |
|---|---|
| no kp, no text, or distraction = 100 (topic never found) | 1 |
| distraction > 50 % | 1 (red, "very uneven") |
| 30 % < distraction ≤ 50 % | 6 |
| distraction ≤ 30 % | 9 |

(The ja docs list 40/60; that comes from the Premium config.)

### 4.19 Title (**Premium**) (`textTitleAssessment`)
File: `seo/TextTitleAssessment.js`. The post title (`textTitle`), with whitespace unified and trimmed, is not empty → 9.
Empty → **−10000** (this sinks the overall score).

### 4.20 Product-only checks (Woo/Shopify; only partly in this repo)
- **Image alt attributes** (`seo/ImageAltTagsAssessment.js`): no images → 3. All, some or one image missing alt (whitespace-only
  counts as missing) → 3. All images have alt → 9.
- **Product identifier** (GTIN and similar) and **SKU** (`seo/ProductIdentifiersAssessment.js`, `seo/ProductSKUAssessment.js`):
  missing on a simple product, or on any variant → 6. Present on the product or all variants → 9.

---

## 5. Readability assessments (detailed)

### 5.1 Subheading distribution (`subheadingsTooLong`)
Files: `readability/SubheadingDistributionTooLongAssessment.js`, `researches/getSubheadingTextLengths.js`,
`helpers/html/getSubheadingTexts.js`.
- Remove ignored HTML blocks and shortcodes. Find **all `<h1>`–`<h6>`** headings with a regex. Each section is the text from one
  heading to the next one (of any level), counted in words (ja: characters). Text before the first heading is a
  section too (`subheading=""`).
- `T` = total words. Parameters: `recMax` 300, `slightly` 300, `far` 350 (cornerstone 250/250/300; ja 600/600/700, ja cs 500/500/600).
- `tooLong` = number of sections longer than `recMax`.

| Condition (in order) | Score |
|---|---|
| T ≤ recMax, with or without headings | 9 |
| T > recMax, no headings | 2 (red) |
| T > recMax: intro (text before the first heading) in (slightly, far] and tooLong < 2 | 6 ("beginning of your text is longer than…") |
| T > recMax: intro > far and tooLong < 2 | 3 |
| T > recMax: longest section ≤ slightly | 9 |
| T > recMax: longest section in (slightly, far] | 6 |
| T > recMax: longest section > far | 3 |

### 5.2 Paragraph length (`textParagraphTooLong`)
Files: `readability/ParagraphTooLongAssessment.js`, `researches/getParagraphLength.js`.
- Uses all `<p>` nodes, **including implicit paragraphs** (loose text). Length = number of word tokens in the paragraph's
  sentences (ja: characters). Paragraphs of length 0 are dropped. Only the **longest** paragraph decides the score. The
  feedback counts the paragraphs that are over `rec`.

| Profile | ≤ rec → 9 | (rec, max] → 6 | > max → 3 |
|---|---|---|---|
| Default / cornerstone | 150 | 150–200 | >200 |
| Product | 70 | 70–100 | >100 |
| ja default / product (chars) | 300 / 140 | 300–400 / 140–200 | >400 / >200 |

No paragraphs → 9.

### 5.3 Sentence length (`textSentenceLength`)
Files: `readability/SentenceLengthInTextAssessment.js`, `researches/countSentencesFromText.js`, `helpers/sentence/sentencesLength.js`.
- Tree sentences; length = word tokens (ja: characters). A sentence is *long* if its length > `recommendedLength`.
  `pct = long / total × 100`.
- `recommendedLength`: **20** by default; **25** for ca, es, fa, it, pt; **15** for he, ru, tr; **40 chars** for ja
  (`languages/*/config/sentenceLength.js`).

| Profile | ≤ slightly → 9 | (slightly, far] → 6 | > far → 3 |
|---|---|---|---|
| Default | 25 % | 25–30 % | > 30 % |
| Cornerstone | 20 % | 20–25 % | > 25 % |
| Product | 20 % | 20–25 % | > 25 % |
| Product cornerstone | 15 % | 15–20 % | > 20 % |
| Polish (default and cornerstone) | 15 % | 15–20 % | > 20 % |
| Turkish (default) | 20 % | 20–25 % | > 25 % |

Language-specific percentages are ignored on product pages.

### 5.4 Transition words (`textTransitionWords`)
Files: `readability/TransitionWordsAssessment.js`, `researches/findTransitionWords.js`, `languages/*/config/transitionWords.js`,
`twoPartTransitionWords.js`.
- A sentence qualifies if it contains a **two-part pair** (both parts anywhere in the sentence, for example "baik … maupun",
  "either … or") or any single or multi-word transition word, matched as **consecutive lowercase tokens**.
  `pct = qualifying / total sentences × 100`.
- `textLength` = words in the tree (ja: characters).

| Condition | Score |
|---|---|
| textLength < 200 words (ja 400 chars) | 9 (with or without transition words) |
| pct < 20 % (including 0) | 3 |
| 20 % ≤ pct < 30 % | 6 |
| pct ≥ 30 % | 9 |

Applies only if the language has the research. It has: ar, ca, cs, de, el, en, es, fa, fr, he, hu, id, it, ja, nb, nl, pl, pt,
ru, sk, sv, tr. **Not Malay.** The Indonesian list has ~273 entries (single and multi-word) plus ~30 two-part pairs. The English list has ~313.

### 5.5 Passive voice (`passiveVoice`)
Files: `readability/PassiveVoiceAssessment.js`, `researches/getPassiveVoiceResult.js`, `helpers/passiveVoice/*`, `languages/*/helpers/isPassiveSentence.js`.
- Sentence-level detection, chosen by `passiveConstructionType` in each `languages/*/Researcher.js`.
  **Periphrastic** languages (en, de, nl, fr, es, it, pt, pl, cs, sk, nb) split sentences into clauses at stop words and
  auxiliaries. A clause is passive when it has a passive auxiliary (for example be/get forms) plus a participle (regex or
  irregular list), with exceptions. **Morphological** languages (ar, fa, he, ru, sv, tr, **id**) look at the verb form
  itself. **Both** methods are used for el and hu. Passive voice is removed for ca, ja and the default researcher.
- **Indonesian rule** (`languages/id/helpers/isPassiveSentence.js`): a sentence is passive if any lowercase word **longer
  than 4 characters starts with `di`**, is not in the non-passive list (`config/internal/nonPassiveVerbsStartingDi.js`,
  for example *diskon, diskusi, digital, dinamis, diagnosis, distributor…*), and is **not directly preceded by "untuk"**.
- `pct = passive sentences / total × 100`.

| pct | Score |
|---|---|
| ≤ 10 % | 9 |
| 10 % < pct ≤ 15 % | 6 |
| > 15 % | 3 |

Not available for ja, ca or the default researcher (Malay).

### 5.6 Consecutive sentences (`sentenceBeginnings`)
Files: `readability/SentenceBeginningsAssessment.js`, `researches/getSentenceBeginnings.js`, `languages/*/config/firstWordExceptions.js`.
- Tree sentences, **excluding `ol`, `ul`, `table` and `.wp-block-table`**. The beginning is the first word, lowercased. If that word
  is in `firstWordExceptions` (articles, numerals 1–10, demonstratives; for id: *sebuah, seorang, sang, si, satu…sepuluh,
  sebelas, seratus, seribu, sejuta, semiliar, setriliun, ini, itu, hal, ia*), append the second word, and a third one if the
  second is in `secondWordExceptions`. Group runs of identical beginnings in consecutive sentences.

| Condition | Score |
|---|---|
| any run with count > 2 (that is, ≥ 3 in a row) | 3 |
| otherwise | 9 |

Absent on product pages and for the default researcher.

### 5.7 Text presence (`textPresence`)
File: `readability/TextPresenceAssessment.js`, `scoring/assessments/assessment.js`. After removing HTML blocks and shortcodes,
the sanitized text has < **50 characters** → 3 (red, "not enough content"). Otherwise no result (hidden).

### 5.8 Word complexity (**Premium**, languages en, es, de, fr) (`wordComplexity`)
Files: `readability/WordComplexityAssessment.js`, `researches/wordComplexity.js`, `languages/en/helpers/checkIfWordIsComplex.js`,
`languages/en/config/wordComplexity.js`, `helpers/getLanguagesWithWordComplexity.js`.
- Per sentence, drop words that match the kp forms and function words. English: a word is *complex* if its length is
  **> 7**, it does **not start with an uppercase letter**, and neither it nor its singular form is in the Premium frequency
  list. `pct = complex / all words × 100` (2 decimals).
- pct < 10 → 9. Otherwise 6 (Premium cornerstone: 3).

### 5.9 Text alignment (**Premium**) (`textAlignment`)
Files: `readability/TextAlignmentAssessment.js`, `researches/getLongCenterAlignedTexts.js`. Each `<p>` or `<h1-6>` with class
`has-text-align-center` (configurable `centerClasses`) and innerText > **50 chars** counts. Count ≥ 1 → **2** (red). Otherwise
no result.

### 5.10 Lists (product pages, Woo/Shopify) (`listsPresence`)
File: `readability/ListAssessment.js`. At least one `ul` or `ol` with an `li` that holds a paragraph node (that is, a non-empty
list) → 9. Otherwise 3.

### 5.11 Flesch reading ease (research only; no longer an assessment)
Files: `researches/getFleschReadingScore.js`, `languages/en/helpers/calculateFleschReadingScore.js`. **There is no Flesch
assessment in `scoring/assessments/`. It is not part of the readability score.** The research remains for the Insights panel.
- Applies to languages en, de, es, fr, it, nl, pt, ru (each has its own formula). Numbers are stripped first. It needs
  ≥ 1 sentence and **> 10 words**, otherwise −1.
- English: `206.835 − 1.015 × (words/sentences) − 84.6 × (syllables/words)`, clamped to 0–100. Syllables use the language
  syllable config (`config/syllables.js`, regex and exception based).
- Difficulty borders: ≥90 very easy, 80 easy, 70 fairly easy, 60 okay, 50 fairly difficult, 30 difficult, <30 very
  difficult. The legacy mapping was ≥60 → 9, 50–60 → 6, <50 → 3.

---

## 6. Inclusive language (brief)
Files: `scoring/assessments/inclusiveLanguage/InclusiveLanguageAssessment.js`, `configuration/*Assessments.js`
(age, appearance, culture, disability, gender, other, SES, sexual orientation). **English only.** It is a phrase list with
context rules (followed or preceded by exceptions, participles, standalone use). Each hit is 3 (always non-inclusive) or 6
(context-dependent). Overall per 2.3.

---

## 7. Language specifics

| Item | Default (no researcher, includes **ms**) | id (Indonesian) | ja (Japanese) |
|---|---|---|---|
| Function words | none, so kp length uses the 1–6/7–9 bands, subheadings need 100 %, distribution needs 100 % | yes (~15 categories, about 600 words) | yes |
| Hyphen in words | boundary (`kanak-kanak` = 2 words) | **not** a boundary | n/a |
| Transition words | no | yes | yes (threshold 400 chars) |
| Passive | no | yes ("di-" rule) | no |
| Sentence beginnings | no | yes | yes |
| Function-words-in-kp | no | yes | yes |
| Morphology (Premium) | no | yes (prefix/suffix stemmer: meN-/peN-/ber-/per-/ter-/ke-/di-, -kan/-an/-i, particles -lah/-kah/-pun, pronoun suffixes -ku/-mu/-nya; `languages/id/helpers/internal/stem.js`) | yes |
| Units | words | words | **characters** for text, sentence, paragraph and kp length |
| Redundant alt phrases | no | yes | yes (can be mid or end of the alt) |

**Malay:** there is no `ms` researcher and no Malay word lists anywhere in the package. A Malay page is analysed with the
default researcher, so the readability score loses transition words, passive voice and consecutive sentences. Penalty mode
becomes "partial" (bad = 4) and SEO matching is plain word-by-word, with no function-word filtering. For our tool, a Malay config can start
from the Indonesian lists (`languages/id/config/*.js`: function words, transition words, two-part transition words, first-word
exceptions, non-passive *di-* words, redundant alt phrases). The Malay spelling and lexical differences need curating: for example
*kerana / karena*, *bahawa / bahwa*, *walau bagaimanapun*, *oleh itu*, *tetapi*, *boleh*, *sahaja / saja*. Treat hyphenated
reduplication as one word, as id does. The *di-* passive heuristic transfers as is, but the "untuk" exception and the list of *di-* look-alike words
need a Malay review.

Other per-language overrides seen: sentence-length limits (5.3); keyphrase length for de/nl/sv product pages (4.2);
`prefixedFunctionWordsRegex` for ar/he (title exact match); Turkish i/İ matching.

---

## 8. Premium-only (determinable from this repo)
- Keyphrase **synonyms** (the field) and **related keyphrases** (extra keyphrases scored by `relatedKeywordAssessor.js`).
- **Word forms / morphology** (stemmers ship in the repo but need Premium data files).
- Assessments: **Keyphrase distribution**, **Title** (`TextTitleAssessment`), **Word complexity**, **Text alignment**.
  (`scoring/assessors/ASSESSORS OVERVIEW.md`, "Premium" sections. The docs mark each "only in Premium".)
- Free: everything else, including Previously used keyphrase (bundled plugin) and Inclusive language (en).
- WooCommerce SEO / Shopify add-ons: image alt attributes, lists, product identifier, SKU, and the product copy of distribution, title and word complexity.

---

## 9. Implementation notes for a Python stdlib port
- Parse HTML with `html.parser`. Drop the always-filtered elements (0, step 2) before counting anything. Wrap loose text in
  implicit paragraphs. Keep H1–H6, p, li, figcaption and their text.
- Sentence splitting: split on `.?!…` plus closing quotes when followed by whitespace and an uppercase letter, digit or quote.
  Do not split after known abbreviations or single-letter initials. Never cross a block element.
- Word matching: case-fold, compile `(^|[B'‘’‛`])word($|[B]|['‘’‛`][B])` where B is the boundary set in 0.1 (omit `-` for
  id/ms). Fold diacritics (`unicodedata.normalize('NFKD')` and drop combining marks) for the transliteration fallback.
- Keyphrase quoting: strip any of `" “ ” „ ‟ 〝 〞 〟 ＂` at both ends to switch to exact-sequence matching.
- Title width: ship an Arial advance-width table (20 px) for ASCII and Latin-1, with an average fallback width (~11 px) for other characters.
- Scoring: reproduce the exact boundary inclusivity in the tables. Many checks are `a < x ≤ b`, while text length and
  keyphrase length use `a ≤ x < b`.
- Aggregate with 2.1 / 2.2. Report both the per-check light and the overall 0–100 (SEO) and 30/60/90 (readability).
- Profiles: `default | cornerstone | product | product-cornerstone | taxonomy | collection | store-blog` select the
  matrix columns in section 3 and the parameters.

---

## 10. Gap analysis: `C:\Projects\Skill\super-seo\scripts\content_check.py`

`content_check.py` is a GEO/citability heuristic tool. It reports answer-first sections, question headings, stats with sources,
stock/AI phrases, dates, a byline hint and Flesch. It takes **no keyphrase input** and produces **no Yoast-style scores or aggregation**.

| Yoast check | content_check.py | Notes |
|---|---|---|
| Text length | partial: reports `words`, no 300/900/200/30 bands or scores | Yoast counts with quotes and code filtered out; ours counts everything |
| Subheading distribution | partial: flags a section > 300 words | No 350 band, no "long text with no headings", no intro-length rule. Sections split at H1–H4 only (Yoast: H1–H6) |
| Lists (product) | partial: `has_list`, page `lists` count | No product-page red/green |
| Flesch | yes (English syllable heuristic, ≥150 words) | Yoast no longer scores it. Its minimum is > 10 words; per-language formulas |
| Paragraph length | **missing** | |
| Sentence length % | **missing** | Easy to add: sentences are already split |
| Transition words | **missing** | Needs language lists (en + id/ms) |
| Passive voice | **missing** | en periphrastic + id/ms "di-" rule |
| Consecutive sentence beginnings | **missing** | |
| Text presence | **missing** | trivial |
| Word complexity / text alignment (Premium) | **missing** | the alignment check is trivial on HTML class |
| Keyphrase in introduction / density / length / meta description / subheadings / SEO title / slug / competing links / distribution / function-words-only | **all missing** | needs a `--keyphrase` (+ `--synonyms`) option, plus `--title`, `--description` and `--slug`, or extraction from HTML `<title>`, meta and URL |
| Meta description length (121–156 incl. date) | not in content_check. `crawl_audit.py` flags <70 / >160 chars | different bands, no cornerstone mode |
| SEO title width (px) | not in content_check. `crawl_audit.py` checks title **characters** (25–60) | Yoast uses pixel width, ≤ 600 px |
| Single H1 | not in content_check. `crawl_audit.py` flags missing, multiple or empty H1 | Yoast counts H1s in the *body* only |
| Internal / outbound links + nofollow | not in content_check. `crawl_audit.py` has an internal-link presence check | no outbound or nofollow scoring |
| Images count / alt family / keyphrase in alt | not in content_check. `image_audit.py` reports missing, empty and length of alt | no duplicate, non-descriptive, redundant-phrase or kp-stuffing checks |
| Previously used keyphrase | missing | would need a site index (for example, crawl output) |
| Overall SEO 0–100 and readability 30/60/90 lights; cornerstone/product profiles | **missing** | |
| Language support (id/ms lists, hyphen rule, char-count for ja) | **missing** | English-only regexes today |

**Top gaps, by priority:** (1) the keyphrase suite (intro, density with the `0.7+L/3` factor, kp length, meta description,
H2/H3, SEO title position, slug, competing links); (2) readability scoring (sentence-length %, paragraph length, transition
words, passive, consecutive beginnings, text presence) with the Yoast bands; (3) Yoast aggregation (mean × 100/9 and the
penalty → 30/60/90) with cornerstone and product profiles; (4) the snippet checks in Yoast form (title pixel width, meta
description 121–156 including the date); (5) in-content link stats (internal and outbound, follow vs nofollow) and the image
and alt family; (6) Malay/Indonesian language configuration.
