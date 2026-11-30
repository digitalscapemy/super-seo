"""Offline tests for scripts/content_analysis.py (Yoast-style scoring, en/ms/id)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import content_analysis as ca  # noqa: E402

FX = Path(__file__).resolve().parent / "fixtures" / "yoast"


def paper(html, lang=None, url="https://acme.test/blog/x", **ov):
    if lang:
        ov["lang"] = lang
    return ca.Paper(html, lang, url, ov)


def body(text, lang="en", title="T", desc=""):
    return f'<html lang="{lang}"><head><title>{title}</title><meta name="description" content="{desc}"></head><body><article>{text}</article></body></html>'


def by_id(res, key="seo"):
    return {r["id"]: r for r in res[key]["results"]}


class Primitives(unittest.TestCase):
    def test_rating_bands(self):
        self.assertEqual([ca.rating(s) for s in (-50, 0, 4, 5, 7, 8, 9)], ["bad", "feedback", "bad", "ok", "ok", "good", "good"])

    def test_seo_overall_formula(self):
        rs = [{"score": 9}, {"score": 6}, {"score": 3}]
        self.assertEqual(ca.seo_overall(rs), round(18 * 100 / 27))

    def test_readability_penalty(self):
        mk = lambda r: {"score": {"bad": 3, "ok": 6, "good": 9}[r], "rating": r}
        self.assertEqual(ca.readability_overall([mk("good")] * 5), 90)
        self.assertEqual(ca.readability_overall([mk("bad"), mk("ok")] + [mk("good")] * 3), 60)
        self.assertEqual(ca.readability_overall([mk("bad")] * 3), 30)

    def test_title_width(self):
        self.assertAlmostEqual(ca.title_width_px("iiii"), 4 * 455 / 2048 * 20, places=0)
        self.assertGreater(ca.title_width_px("W" * 40), 600)

    def test_malay_hyphen_is_one_token(self):
        self.assertEqual(ca.tokens("Kanak-kanak bermain", ca.load_lang("ms")), ["kanak-kanak", "bermain"])
        self.assertEqual(ca.tokens("e-invoice tools", ca.load_lang("en")), ["e", "invoice", "tools"])

    def test_malay_stemmer(self):
        L = ca.load_lang("ms")
        for w, s in (("perniagaan", "niaga"), ("dihantar", "hantar"), ("menulis", "tulis"), ("mengirim", "kirim"),
                     ("pendaftaran", "daftar"), ("buku-buku", "buku")):
            self.assertEqual(ca.stem(w, L), s, w)

    def test_sentences_respect_abbreviations(self):
        s = ca.sentences("Dr. Smith wrote it. Then he left.", ca.load_lang("en"))
        self.assertEqual(len(s), 2)


class Formality(unittest.TestCase):
    def test_tree_branches(self):
        short_informal = ["I think you will like my plan a lot."] * 3
        self.assertEqual(ca.text_formality(short_informal), "informal")
        formal = ["The committee reviewed the annual financial statements and approved the proposed budget allocation for the next fiscal period."] * 3
        self.assertEqual(ca.text_formality(formal), "formal")
        self.assertIsNone(ca.text_formality(["Too short."]))


class Density(unittest.TestCase):
    def test_density_bands(self):
        filler = " ".join(["Lorem ipsum dolor sit amet consectetur adipiscing elit sed do."] * 30)  # 300 words
        p = paper(body(f"<p>Running shoes matter. {filler} Running shoes again. Running shoes once more.</p>"))
        kp = ca.make_topic("running shoes", p.lang, p.all_tokens, True)
        r = ca.a_density(p, kp, True)
        self.assertEqual(r["count"], 3)
        self.assertEqual(r["score"], 9)
        self.assertAlmostEqual(r["adjusted_density"], 3 / r["words"] * 100 * (0.7 + 2 / 3), places=2)

    def test_density_single_occurrence_red(self):
        filler = " ".join(["word"] * 200)
        p = paper(body(f"<p>Running shoes. {filler}</p>"))
        kp = ca.make_topic("running shoes", p.lang, p.all_tokens, True)
        self.assertEqual(ca.a_density(p, kp, True)["score"], 4)

    def test_density_stuffing(self):
        p = paper(body("<p>" + "Running shoes are great. " * 30 + "</p>"))
        kp = ca.make_topic("running shoes", p.lang, p.all_tokens, True)
        self.assertEqual(ca.a_density(p, kp, True)["score"], -50)


class Assessments(unittest.TestCase):
    def test_distribution_max_gap(self):
        sents = ["Shoes for running are here."] + ["Filler sentence number one is here."] * 19 + ["Running shoes end."]
        p = paper(body("<p>" + " ".join(sents) + "</p>"))
        kp = ca.make_topic("running shoes", p.lang, p.all_tokens, True)
        r = ca.a_distribution(p, [kp])
        self.assertEqual(r["sentences"], 21)
        self.assertAlmostEqual(r["distraction_pct"], round(19 / 21 * 100, 1))
        self.assertEqual(r["score"], 1)

    def test_competing_links(self):
        p = paper(body('<p>See <a href="/other">running shoes</a> and <a href="/x">best running shoes for kids</a>.</p>'))
        kp = ca.make_topic("running shoes", p.lang, p.all_tokens, True)
        r = ca.a_competing_links(p, [kp])
        self.assertEqual(r["score"], 2)
        self.assertEqual(r["links"], ["/other"])

    def test_kp_in_title_position(self):
        p = paper(body("<p>x</p>", title="The Running Shoes Guide"))
        kp = ca.make_topic("running shoes", p.lang, p.all_tokens, True)
        self.assertEqual(ca.a_kp_in_title(p, kp)["score"], 9)  # only function words before it
        p2 = paper(body("<p>x</p>", title="Guide to running shoes"))
        self.assertEqual(ca.a_kp_in_title(p2, kp)["score"], 6)

    def test_meta_length_bands(self):
        for n, s in ((0, 1), (100, 6), (140, 9), (170, 6)):
            p = paper(body("<p>x</p>", desc="a" * n))
            self.assertEqual(ca.a_meta_len(p, False)["score"], s, n)
        p = paper(body("<p>x</p>", desc="a" * 100))
        self.assertEqual(ca.a_meta_len(p, True)["score"], 3)

    def test_alt_family(self):
        p = paper(body('<p>x</p><img src="/a/IMG_1234.jpg" alt="IMG_1234"><img src="/b.png" alt="Image of a red shoe on a table">'
                       '<img src="/c.png" alt="Image of a red shoe on a table">'))
        ids = {r["id"] for r in ca.a_alt_family(p, [])}
        self.assertTrue({"nonDescriptiveAltText", "duplicateAltText", "redundantPhraseInAltText", "altTextLength"} <= ids)

    def test_function_words_only(self):
        L = ca.load_lang("en")
        kp = ca.make_topic("how to", L, [], True)
        self.assertEqual(ca.a_function_words(kp)["score"], 0)

    def test_subheading_distribution_no_headings(self):
        p = paper(body("<p>" + "word " * 400 + "</p>"))
        self.assertEqual(ca.r_subheading_distribution(p, False)["score"], 2)

    def test_passive_en_and_ms(self):
        en = ca.load_lang("en")
        self.assertTrue(ca.is_passive("The invoice was sent yesterday.", en))
        self.assertFalse(ca.is_passive("We sent the invoice yesterday.", en))
        self.assertFalse(ca.is_passive("She is interested in it.", en))
        ms = ca.load_lang("ms")
        self.assertTrue(ca.is_passive("Invois itu dihantar semalam.", ms))
        self.assertFalse(ca.is_passive("Kami beri diskaun digital.", ms))
        idl = ca.load_lang("id")
        self.assertFalse(ca.is_passive("Alat untuk dikirim.", idl))  # 'untuk' blocks in id

    def test_transition_two_part(self):
        ms = ca.load_lang("ms")
        self.assertTrue(ca._has_transition(ca.tokens("Baik pelanggan mahupun penjual untung.", ms), ms))
        self.assertTrue(ca._has_transition(ca.tokens("Oleh itu kami setuju.", ms), ms))

    def test_sentence_beginnings(self):
        p = paper(body("<p>The cat sat. The cat ran. The cat slept. A dog barked.</p>"))
        r = ca.r_sentence_beginnings(p)
        self.assertEqual(r["score"], 3)
        self.assertEqual(r["word"], "the cat")


class EndToEnd(unittest.TestCase):
    def test_english_fixture(self):
        html = (FX / "en-post.html").read_text(encoding="utf-8")
        p = ca.Paper(html, None, "https://acme.test/blog/invoice-software", {})
        self.assertNotIn("Footer text", p.plain)  # outside <article>
        self.assertNotIn("Pricing Home", p.plain)
        res = ca.analyze(p, "invoice software")
        ids = by_id(res)
        self.assertEqual(ids["introductionKeyword"]["score"], 9)
        self.assertEqual(ids["keyphraseInSEOTitle"]["score"], 9)
        self.assertEqual(ids["slugKeyword"]["score"], 9)
        self.assertEqual(ids["textCompetingLinks"]["score"], 2)
        self.assertEqual(ids["externalLinks"]["score"], 7)  # only nofollow outbound
        self.assertIn("nonDescriptiveAltText", ids)
        self.assertIsInstance(res["seo"]["score"], int)
        self.assertIn("flesch_reading_ease", res["insights"])

    def test_malay_markdown_fixture(self):
        html, _, fm = ca.load_source(str(FX / "ms-post.md"))
        p = ca.Paper(html, fm["lang"], "", {"title": fm["title"], "description": fm["description"], "slug": fm["slug"],
                                            "lang": "ms", "post_title": fm["title"]})
        res = ca.analyze(p, "e-invois")
        self.assertEqual(res["lang"], "ms")
        ids = by_id(res)
        self.assertEqual(ids["slugKeyword"]["score"], 9)
        self.assertEqual(ids["introductionKeyword"]["score"], 9)
        self.assertNotIn("flesch_reading_ease", res["insights"])
        rids = by_id(res, "readability")
        self.assertEqual(rids["passiveVoice"]["score"], 3)  # disahkan, disimpan, dihantar
        self.assertTrue(res["notes"])

    def test_no_keyphrase_gives_na(self):
        res = ca.analyze(paper(body("<p>Some text here for testing purposes only.</p>")), "")
        self.assertIsNone(res["seo"]["score"])

    def test_related_keyphrases_scored_separately(self):
        html = (FX / "en-post.html").read_text(encoding="utf-8")
        p = ca.Paper(html, None, "https://acme.test/blog/invoice-software", {})
        res = ca.analyze(p, "invoice software", related=["e-invoicing", "late payments"])
        self.assertEqual(len(res["related_keyphrases"]), 2)
        self.assertEqual({r["id"] for r in res["related_keyphrases"][0]["results"]} - {"keyphraseStuffingInAltText", "functionWordsInKeyphrase"},
                         {"introductionKeyword", "keyphraseLength", "keyphraseDensity", "metaDescriptionKeyword", "textCompetingLinks"})

    def test_product_mode(self):
        html = body('<h1>Trail shoe</h1><p>Light trail running shoe.</p><img src="/1.jpg" alt="Trail shoe side view">'
                    '<script type="application/ld+json">{"@type":"Product","name":"Trail shoe","sku":"TS1",'
                    '"description":"A light trail running shoe with a grippy sole and breathable mesh upper for long runs on rocky ground and muddy forest paths every weekend."}</script>')
        res = ca.analyze(paper(html), "trail shoe", mode="product")
        ids = by_id(res)
        self.assertEqual(ids["images"]["score"], 6)
        self.assertEqual(ids["productSKU"]["score"], 9)
        self.assertEqual(ids["productIdentifier"]["score"], 6)
        self.assertEqual(ids["productDescription"]["score"], 9)
        self.assertIn("listsPresence", by_id(res, "readability"))

    def test_location_mode(self):
        html = body('<h1>Dentist</h1><p>Visit us at Jalan Ampang 10, 50450.</p>'
                    '<script type="application/ld+json">{"@type":"Dentist","address":{"@type":"PostalAddress",'
                    '"streetAddress":"Jalan Ampang 10","postalCode":"50450","addressLocality":"Kuala Lumpur"}}</script>',
                    title="Dentist in Kuala Lumpur")
        res = ca.analyze(paper(html, url="https://d.test/locations/kuala-lumpur"), "dentist", mode="location")
        ids = by_id(res)
        self.assertEqual(ids["localTitle"]["score"], 9)
        self.assertEqual(ids["localSlug"]["score"], 9)
        self.assertEqual(ids["localAddress"]["score"], 9)


if __name__ == "__main__":
    unittest.main()
