"""G7 P2 (AN-21): the research-friend layout fields of an evidence4 reply (short_answer, confidence, chain, para / seq,
for / against), the warning A13, the chat-ready markdown, the answer page with anchors, and the plan §1 checker table as
regression tests. A reply without the new fields keeps the four-part answer exactly as before."""
import html
import re
import unicodedata
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from . import test_brainstorm_u10 as u10
from kbsys import agent_tasks, answer, config, neural, standard

# Synthetic stand-ins (invented papers, ids, text and citations) for items #1 #3 #4 #5 #9 of the answer the plan §1 table was
# run on. They keep what the checker reads: unit type, hedging, review flag, cited refs, numbers and identifiers.
REVIEW, PRIMARY = "kelmorin2026_hdac_primer_a1b2", "dovrask2025_warmed_blastocysts_e5f6"


def _review_item(unit_id, text, refs, hedging="none"):
    return {"kind": "unit", "id": f"{REVIEW}:{unit_id}", "paper_id": REVIEW, "unit_type": "cited_statement", "text": text,
            "hedging": hedging, "direction": None, "review_paper": True, "species": None, "agent": None,
            "cited_refs": [{"ref_id": f"{REVIEW}:R{num:03d}", "num": num, "first_author": author, "year": year, "title": title,
                            "resolved_paper_id": None} for num, author, year, title in refs]}


HDACI_ITEMS = [
    _review_item("E0165", "In porcine embryos made by SCNT, a short scriptaid exposure raised the blastocyst yield, brought acetyl "
                 "marks closer to the IVF pattern and lifted cloning output overall [83, 84].",
                 [(83, "Varnel", 2008, "A deacetylase blocker in reconstructed calf embryos"),
                  (84, "Ostrik", 2018, "Scriptaid timing and imprinted genes in cattle embryos made in vitro")]),
    _review_item("E0178", "Scriptaid given to ovine SCNT embryos markedly raised blastocyst yield and developmental competence "
                 "through stronger histone acetylation and more efficient reprogramming [88].",
                 [(88, "Haldor", 2014, "Scriptaid and the competence of cloned sheep embryos")]),
    _review_item("E0164", "Across several mammalian species, TSA and scriptaid raised histone acetylation in SCNT and IVF "
                 "embryos alike, loosening chromatin and letting early embryonic genes be transcribed [82].",
                 [(82, "Pellack", 2010, "Epigenetic control in pig embryos and cloning")]),
    _review_item("E0150", "Raising histone acetylation with TSA can transiently help nuclear reprogramming, as mouse SCNT work "
                 "showed, by wiping somatic chromatin memory and lifting blastocyst yield [76].",
                 [(76, "Morreth", 2010, "Better mouse cloning with a deacetylase blocker")], hedging="hedged"),
    {"kind": "unit", "id": f"{PRIMARY}:E0036", "paper_id": PRIMARY, "unit_type": "result",
     "text": "Unexpectedly, warmed and fresh blastocysts showed no significant difference in H3K9me3 (Supplementary file 1: "
             "Figure S4). In contrast, warmed blastocysts carried more H3K4me2 (p < 0.01) (Fig. 5A, E) and more H3K4me3 "
             "(p < 0.05) (Fig. 5B, F). Staining for H4K12ac and H4K16ac was also brighter after vitrification than in fresh "
             "controls (Fig. 5C, D, G, H; p < 0.05), so vitrification induced a rise in H4K12ac and H4K16ac.",
     "hedging": "hedged", "direction": "mixed", "review_paper": False, "species": "Mouse", "agent": None, "cited_refs": []}]
HDACI_CARDS = {PRIMARY: {"first_author": "Dovrask", "year": 2025, "evidence_type": "primary_research",
                         "title": "Histone marks and DNA repair signals in warmed mouse blastocysts after vitrification"},
               REVIEW: {"first_author": "Kelmorin", "year": 2026, "evidence_type": "review",
                        "title": "Histone deacetylases across the reproductive cycle: an epigenetic primer"}}


def hdaci():
    """The five items at their original numbers 1, 3, 4, 5, 9 (the other numbers are filler items nothing cites)."""
    filler = {"kind": "unit", "id": "x:E0000", "paper_id": "x", "unit_type": "result", "text": "Unrelated.", "hedging": "none"}
    items = [dict(filler, id=f"x:E{n:04d}") for n in range(1, 10)]
    for n, item in zip((1, 3, 4, 5, 9), HDACI_ITEMS):
        items[n - 1] = item
    return items


LABELS = standard.param("AN-21", "confidence_labels")


def unit(n, text, paper="p1", **extra):
    return {"id": f"{paper}:E{n:04d}", "paper_id": paper, "kind": "unit", "unit_type": "result", "text": text, "pages": [n],
            "sections": ["results"], "sentence_ids": [f"{paper}:S{n:04d}"], "review_paper": False, "hedging": "none", **extra}


ITEMS = [unit(1, "Cells were counted after warming."), unit(2, "Cells were washed after warming."),
         unit(3, "Cells were stained after warming."), unit(4, "Cells were imaged after warming.")]
CARDS = {"p1": {"first_author": "Smith", "year": 2024, "title": "Cells after warming"}}


def layout(**extra):
    reply = {"short_answer": [{"text": "Cells were counted after warming [#1].", "evidence": [1]}],
             "confidence": LABELS[1],
             "chain": {"text": "Warming comes before counting, so the count follows warming.", "basis": [1, 2]},
             "answer": [{"text": "Cells were counted after warming [#1].", "evidence": [1], "para": 1},
                        {"text": "Cells were stained after warming [#3].", "evidence": [3], "para": 2},
                        {"text": "Cells were washed after warming [#2].", "evidence": [2], "para": 1}],
             "reasoning": [{"text": "Counting and washing both follow warming.", "basis": [1, 2], "para": 1}],
             "for": {"1": [1, 2]}, "against": {"1": [3]}, "missing": ["No item reports the cell count itself."]}
    reply.update(extra)
    return reply


class PlanTableTests(unittest.TestCase):
    """Plan §1 'Chạy thử thật trên bộ kiểm': each sentence gives the result the plan recorded (regression)."""
    ROWS = [   # (sentence, evidence row or reasoning row, items, check, problems)
        ("Thủy tinh hóa dẫn đến tăng H4K12ac và H4K16ac (Dovrask 2025) [#9].", "e", [9], "struck:A3", ["A3"]),
        ("Thủy tinh hóa có thể làm tăng H4K12ac và H4K16ac (Dovrask 2025) [#9].", "e", [9], "ok", []),
        ("Thủy tinh hóa có thể làm tăng H4K12ac và H4K16ac, nên HDACi sau rã có thể đẩy acetyl hóa lên thêm.", "r", [9], "ok", []),
        ("Do đó HDACi sau rã sẽ đẩy acetyl hóa lên thêm.", "r", [9], "struck:A3", ["A3", "A7"]),
        ("Ở phôi SCNT lợn, scriptaid làm tăng tỷ lệ phôi nang (tổng quan Kelmorin 2026 trích Varnel 2008 và Ostrik 2018) [#1].",
         "e", [1], "ok", []),
        ("Ở phôi SCNT lợn, scriptaid làm tăng tỷ lệ phôi nang [#1].", "e", [1], "struck:A4", ["A4"]),
        # the plan elides the end of the next two; written without "theo ..." they also strike A4
        ("Trong kho, 3 trong 4 mục đã đọc cho thấy HDACi làm tăng acetyl hóa histone [#1][#3][#4][#5].", "e", [1, 3, 4, 5],
         "struck:A2", ["A2", "A7", "A4"]),
        ("Đa số các mục đã đọc cho thấy HDACi làm tăng acetyl hóa histone [#1][#3][#4][#5].", "e", [1, 3, 4, 5],
         "struck:A7", ["A7", "A4"]),
        ("Khác biệt giữa phôi SCNT (tổng quan Kelmorin 2026) và phôi thủy tinh hóa (Dovrask 2025) có thể do hai loại phôi khác "
         "nhau về trạng thái acetyl hóa ban đầu.", "r", [1, 9], "ok", []),
        ("Độ chắc: thấp.", "e", [1], "struck:A4", ["A4"]),
    ]

    def test_each_plan_sentence_keeps_its_recorded_result(self):
        items = hdaci()
        # like the original item 9, the synthetic one words its finding causally ("induced"): the A3 rows on #9 then
        # strike only through the hedged-source branch, not through "no cited source is definitive"
        self.assertTrue(answer.DEFINITIVE.search(items[8]["text"]))
        for text, kind, nums, check, problems in self.ROWS:
            with self.subTest(text[:50]):
                row = (answer.check_sentence({"text": text, "evidence": nums}, items, HDACI_CARDS, part2=True) if kind == "e"
                       else answer.check_reasoning({"text": text, "basis": nums}, items, HDACI_CARDS))
                self.assertEqual((row["check"], row["problems"]), (check, problems))

    def test_the_same_sentences_as_short_answer_chain_and_paragraph_rows_get_the_same_result(self):
        items = hdaci()
        for text, kind, nums, check, problems in self.ROWS:
            row = {"text": text, "evidence": nums} if kind == "e" else {"text": text, "basis": nums}
            reply = {"short_answer": [row], "chain": {"text": text, "basis": nums},
                     "answer": [dict(row, para=1)] if kind == "e" else [], "reasoning": [dict(row, para=1)] if kind == "r" else []}
            with self.subTest(text[:50]):
                checked = answer.check_parts(reply, items, HDACI_CARDS)
                got = checked["short_answer"][0]
                self.assertEqual((got["check"], got["problems"]), (check, problems))
                para = (checked["answer"] + checked["reasoning"])[0]
                self.assertEqual((para["check"], para["problems"]), (check, problems))
                alone = answer.check_reasoning({"text": text, "basis": nums}, items, HDACI_CARDS)
                self.assertEqual((checked["chain"]["check"], checked["chain"]["problems"]), (alone["check"], alone["problems"]))

    def test_most_in_a_layout_sentence_warns_a13_without_a_new_strike(self):
        items = hdaci()
        text, _, nums, check, problems = self.ROWS[7]
        checked = answer.check_parts({"answer": [{"text": text, "evidence": nums, "para": 1}]}, items, HDACI_CARDS)
        row = checked["answer"][0]
        self.assertEqual((row["check"], row["problems"]), (check, problems))
        self.assertIn("A13", row["warnings"])


class FieldTests(unittest.TestCase):
    def test_short_answer_and_chain_are_checked_like_ordinary_rows(self):
        checked = answer.check_parts(layout(short_answer=[{"text": "Cells were counted 7 times [#1].", "evidence": [1]}],
                                            chain={"text": "Counting proves warming works [#1].", "basis": []}), ITEMS, CARDS)
        self.assertEqual(checked["short_answer"][0]["check"], "struck:A2")
        self.assertEqual(checked["chain"]["check"], "struck:A3")
        self.assertEqual(checked["chain"]["basis_kind"], "items")   # the [#1] in its text is its basis

    def test_confidence_must_be_one_of_the_params_labels(self):
        for bad in ("cao", "Kho cho thấy khá rõ!", 3, ["kho chỉ gợi ý"]):
            with self.subTest(bad), self.assertRaises(answer.LayoutError):
                answer.check_parts(layout(confidence=bad), ITEMS, CARDS)
        nfd = unicodedata.normalize("NFD", LABELS[0])
        self.assertEqual(answer.check_parts(layout(confidence=nfd), ITEMS, CARDS)["confidence"], LABELS[0])

    def test_for_against_may_list_only_items_read(self):
        with self.assertRaises(answer.LayoutError):
            answer.check_parts(layout(**{"for": {"1": [9]}}), ITEMS, CARDS)            # no item 9
        with self.assertRaises(answer.LayoutError):
            answer.check_parts(layout(), ITEMS, CARDS, unopened={3})                    # item 3 never received in full
        with self.assertRaises(answer.LayoutError):
            answer.check_parts(layout(**{"for": {"5": [1]}}), ITEMS, CARDS)             # no row has para 5
        with self.assertRaises(answer.LayoutError):
            answer.check_parts(layout(**{"against": {"1": [1]}}), ITEMS, CARDS)         # both sides
        for bad in ({"para": 0}, {"para": "1"}, {"seq": True}):
            with self.subTest(bad), self.assertRaises(answer.LayoutError):
                answer.check_parts(layout(answer=[dict({"text": "Cells were counted [#1].", "evidence": [1]}, **bad)]), ITEMS, CARDS)
        with self.assertRaises(answer.LayoutError):
            answer.check_parts(layout(short_answer=[{"text": "Phần A: chưa thấy trong kho [#1].", "not_found": True}]), ITEMS, CARDS)
        with self.assertRaises(answer.LayoutError):   # an alias key of the answer rows is the same shape (review 2026-11-04)
            answer.check_parts({"sentences": [{"text": "Cells were counted [#1].", "evidence": [1], "para": "x"}]}, ITEMS, CARDS)


class AmendmentA1Tests(unittest.TestCase):
    """Amendment A1 (researcher 2026-11-04 17:52): a complete short answer with no cap, an optional outline line in any form."""

    def test_five_short_answer_sentences_pass(self):
        rows = [{"text": f"Cells were {verb} after warming [#{n}].", "evidence": [n]}
                for n, verb in ((1, "counted"), (2, "washed"), (3, "stained"), (4, "imaged"), (1, "counted"))]
        checked = answer.check_parts(layout(short_answer=rows), ITEMS, CARDS)
        self.assertEqual([r["check"] for r in checked["short_answer"]], ["ok"] * 5)

    def test_an_answer_without_the_outline_line_passes(self):
        reply = layout()
        del reply["chain"]
        checked = answer.check_parts(reply, ITEMS, CARDS)
        self.assertIsNone(checked["chain"])
        self.assertNotIn("**Dàn ý:**", answer.render_markdown(checked, ITEMS))
        self.assertNotIn('id="chain"', answer.render_html(checked, ITEMS, "q", None, CARDS))

    def test_a_list_outline_is_checked_as_a_reasoning_sentence(self):
        items = hdaci()
        listed = {"text": "Liệt kê: thủy tinh hóa dẫn đến tăng H4K12ac và H4K16ac (Dovrask 2025).", "basis": [9]}
        checked = answer.check_parts({"short_answer": [{"text": "x", "not_found": True}], "chain": listed}, items, HDACI_CARDS)
        self.assertEqual(checked["chain"]["check"], "struck:A3")   # "dẫn đến" on a "may" source
        self.assertIn("**Dàn ý:** ~~", answer.render_markdown(checked, items))

    def test_a_not_found_sentence_in_the_short_answer_is_accepted(self):
        checked = answer.check_parts(layout(short_answer=[
            {"text": "Cells were counted after warming [#1].", "evidence": [1]},
            {"text": "Dữ liệu ở phôi người: chưa thấy trong kho.", "not_found": True}]), ITEMS, CARDS)
        row = checked["short_answer"][1]
        self.assertEqual((row["check"], row["not_found"]), ("ok", True))
        self.assertIn("Dữ liệu ở phôi người: chưa thấy trong kho.", answer.render_markdown(checked, ITEMS))
        q1 = "Tỷ lệ sống của phôi 2–4 tế bào sau thủy tinh hóa: chưa thấy trong kho."   # P0 Q1: the number names the part asked
        asked = answer.check_parts({"short_answer": [{"text": q1, "not_found": True}]}, ITEMS, CARDS,
                                   question="Phôi 2-4 tế bào sống sót sau thủy tinh hóa thế nào?")
        self.assertEqual(asked["short_answer"][0]["check"], "ok")
        for text, code in (("Dữ liệu ở phôi người.", "A1"), ("Phôi người: chưa thấy trong kho 3 bài.", "A2"), (q1, "A2")):
            with self.subTest(text):
                bad = answer.check_parts(layout(short_answer=[{"text": text, "not_found": True}]), ITEMS, CARDS)["short_answer"][0]
                self.assertIn(code, bad["problems"])
                self.assertNotEqual(bad["check"], "ok")

    def test_a_not_found_row_cannot_carry_a_claim(self):   # review 2026-11-04: an uncited claim rode along as "ok"
        for text in ("Scriptaid làm tăng tỷ lệ phôi nang ở lợn; ở người chưa thấy trong kho.",
                     "HDACi improves blastocyst rate in pigs; human data not found.",
                     "Chưa thấy trong kho. Thủy tinh hóa gây tổn thương DNA."):
            with self.subTest(text):
                row = answer.check_parts({"short_answer": [{"text": text, "not_found": True}]}, ITEMS, CARDS)["short_answer"][0]
                self.assertNotEqual(row["check"], "ok")

    def test_count_line_is_printed_by_code_with_the_right_numbers(self):
        checked = answer.check_parts(layout(), ITEMS, CARDS, unopened={4}, read_known=True)
        self.assertEqual(answer.count_line(checked["paragraphs"][0], checked),
                         "Ủng hộ: 2 mục [#1] [#2] · Bác: 1 mục [#3] (AI xếp, code đếm trên 3 mục đã đọc).")
        plain = answer.check_parts(layout(), ITEMS, CARDS)
        self.assertIn("code đếm trên 4 mục của lượt hỏi", answer.render_markdown(plain, ITEMS))
        self.assertEqual(answer.count_line(plain["paragraphs"][1], plain), "")   # paragraph 2: the AI listed none

    def test_a13_matches_whole_words_and_skips_the_listed_compounds(self):
        hits = {"Đa số tế bào sống [#1].": ["đa số"], "Phôi thường gặp ở nhóm này.": ["thường"],
                "Most cells lived.": ["most"], "Phôi bình thường và phôi bất thường.": [], "Nhóm thường [#1].": [],
                "Almost all cells lived.": [], "At most two cells lived.": [], "Tỷ lệ cao hơn nhóm chứng.": [],
                unicodedata.normalize("NFD", "Đa số"): ["đa số"]}
        for text, words in hits.items():
            with self.subTest(text):
                self.assertEqual(answer.frequency_words(text), words)

    def test_a13_only_in_the_new_shape(self):
        old = answer.check_parts({"answer": [{"text": "Đa số tế bào được đếm [#1].", "evidence": [1]}]}, ITEMS, CARDS)
        self.assertNotIn("A13", old["answer"][0]["warnings"])
        self.assertNotIn("layout", old)
        new = answer.check_parts(layout(reasoning=[{"text": "Đa số tế bào được đếm.", "basis": [1], "para": 1}]), ITEMS, CARDS)
        self.assertEqual(new["reasoning"][0]["warnings"], ["A13"])
        self.assertEqual(new["reasoning"][0]["check"], "ok")

    def test_rows_follow_para_then_seq_then_cited_before_reasoning(self):
        reply = layout(answer=[{"text": "A [#1].", "evidence": [1], "para": 2}, {"text": "B [#2].", "evidence": [2], "para": 1},
                               {"text": "C [#3].", "evidence": [3]}],
                       reasoning=[{"text": "R1.", "basis": [1], "para": 1, "seq": 1}, {"text": "R2.", "basis": [2], "para": 1}],
                       **{"for": {"2": [1]}, "against": {}})
        got = [(n, [r["text"] for r in rows]) for n, rows, _ in answer.paragraphs(answer.check_parts(reply, ITEMS, CARDS))]
        self.assertEqual(got, [(1, ["R1.", "B [#2].", "R2."]), (2, ["A [#1]."]), (3, ["C [#3]."])])

    def test_uncertainty_notes_are_merged_into_one_line(self):
        items = [unit(1, "Cells may be counted after warming."), unit(2, "Cells might be washed after warming.")]
        new = answer.check_parts(layout(**{"against": {}, "for": {}}, answer=[
            {"text": "Cells may be counted after warming [#1].", "evidence": [1], "para": 1},
            {"text": "Cells might be washed after warming [#2].", "evidence": [2], "para": 1}], reasoning=[]), items, CARDS)
        notes = [m for m in new["missing"] if "không chắc chắn" in m]
        self.assertEqual(notes, ["Các mục [#1] (p1:E0001), [#2] (p1:E0002) có dấu hiệu không chắc chắn trong trích dẫn."])


class RenderTests(unittest.TestCase):
    def checked(self, **extra):
        return answer.check_parts(layout(**extra), ITEMS, CARDS)

    def test_chat_markdown_has_the_layout_and_no_quote(self):
        checked = self.checked()
        text = answer.render_markdown(checked, ITEMS)
        order = ["**Trả lời ngắn.**", f"*Độ chắc (AI tự đánh giá): {LABELS[1]}.*", "**Dàn ý:**", "**1.**", "*Ủng hộ:", "**2.**",
                 "**Chưa chắc / chưa có:**"]
        self.assertEqual([text.index(s) for s in order], sorted(text.index(s) for s in order))
        self.assertNotIn("## Bằng chứng từ tài liệu", text)
        self.assertNotIn('"Cells were counted after warming."', text)   # no Part 1 quote line
        self.assertNotIn("p1:E0001", text)   # chunk ids are on the page, the chat keeps [#n]
        self.assertIn("(suy luận từ [#1], [#2])", text)

    def test_every_row_renders_once_and_struck_rows_stay_struck(self):
        checked = self.checked(reasoning=[{"text": "Counting proves warming works [#1].", "basis": [1], "para": 1},
                                          {"text": "Cells are often round.", "basis": ["ai_knowledge"], "para": 2}])
        text = answer.render_markdown(checked, ITEMS)
        page = answer.render_html(checked, ITEMS, "q", None, CARDS)
        for row in checked["short_answer"] + [checked["chain"]] + checked["answer"] + checked["reasoning"]:
            with self.subTest(row["text"]):
                body = text.split("**Chưa chắc")[0]
                self.assertEqual(body.count(row["text"]), 1 + (row["text"] in checked["short_answer"][0]["text"]))
        self.assertIn("~~Counting proves warming works [#1].~~ [bị gạch:", text)
        self.assertIn("<del>Counting proves warming works <a", page)
        self.assertIn(f"Cells are often round. — {answer.AI_KNOWLEDGE_LABEL}", text)   # AN-15 label inside a paragraph
        self.assertIn(html.escape(answer.AI_KNOWLEDGE_LABEL), page.split('id="p2"')[1].split("</section>")[0])

    def test_page_ids_are_unique_and_each_item_has_an_anchor(self):
        checked = self.checked()
        page = answer.render_html(checked, ITEMS, "q", None, CARDS)
        ids = re.findall(r'\sid="([^"]+)"', page)
        self.assertEqual([i for i, c in Counter(ids).items() if c > 1], [])
        for anchor in ("short", "chain", "p1", "p2", "n1", "n2", "n3", "p1-n1", "p1-n3", "p2-n3"):
            self.assertIn(anchor, ids)
        for target in re.findall(r'href="#([^"]+)"', page):
            self.assertIn(target, ids)

    def test_a_quote_appears_once_per_block_and_for_against_items_are_quoted_in_their_paragraph(self):
        checked = self.checked(answer=[{"text": "Cells were counted after warming [#1].", "evidence": [1], "para": 1},
                                       {"text": "Again, cells were counted after warming [#1].", "evidence": [1], "para": 1}],
                               reasoning=[], **{"for": {"1": [1]}, "against": {"1": [3]}})
        page = answer.render_html(checked, ITEMS, "q", None, CARDS)
        p1 = page.split('<section id="p1">')[1].split("</section>")[0]
        self.assertEqual(p1.count("<blockquote"), 2)   # item 1 once (cited twice) + item 3 (listed against, not cited)
        self.assertIn('id="p1-n3"', p1)
        sources = page.split("<h2>Nguồn</h2>")[1]
        self.assertNotIn("<blockquote", sources)   # quoted in the blocks, linked from the source rows

    def test_old_shape_renders_as_before(self):
        reply = {"answer": [{"text": "Cells were counted after warming [#1].", "evidence": [1]}],
                 "reasoning": [{"text": "Counting follows warming.", "basis": [1]}], "missing": ["x"]}
        checked = answer.check_parts(reply, ITEMS, CARDS)
        self.assertFalse(answer.is_layout(reply))
        self.assertTrue(answer.render_markdown(checked, ITEMS).startswith("## Bằng chứng từ tài liệu"))
        self.assertIn("<h2>Trả lời dựa trên bằng chứng</h2>", answer.render_html(checked, ITEMS, "q", None, CARDS))
        self.assertEqual(set(checked), {"evidence", "answer", "sentences", "reasoning", "missing", "scope_note"})


def bs(**extra):
    """A BS reply (NP step BS, docs/plan/NP-new-paper.md): grouped short bullets, per-bullet analysis, AI brainstorm."""
    reply = {"short_answer": [{"group": "Counting", "text": "Cells were counted after warming [#1].", "evidence": [1]},
                              {"group": "Counting", "text": "Cells were washed after warming [#2].", "evidence": [2], "key": True},
                              {"group": "Humans", "text": "Phần ở người: chưa thấy trong kho.", "not_found": True, "key": True}],
             "confidence": LABELS[1], "confidence_why": "Both items come from one paper [#1].",
             "analysis": [{"bullet": 1, "role": "method", "text": "Cells were stained after warming [#3].", "evidence": [3]},
                          {"bullet": 1, "role": "evaluation", "text": "Staining and counting both follow warming.", "basis": [1, 3]},
                          {"bullet": 2, "role": "comparison", "text": "Cells were imaged after warming [#4].", "evidence": [4]}],
             "brainstorm": [{"role": "link", "text": "Washing may come before counting.", "basis": [1, 2]},
                            {"role": "watch", "text": "Cells are often round.", "basis": ["ai_knowledge"]}],
             "missing": ["No item reports human cells."]}
    reply.update(extra)
    return reply


class BSTests(unittest.TestCase):
    """Step BS: the BS layout is checked row by row with the AN-21 checks and rendered short bullets → analysis →
    brainstorm → not found; an old AN-21 reply renders byte for byte as before."""

    def test_bs_reply_checked(self):
        checked = answer.check_parts(bs(), ITEMS, CARDS)
        self.assertEqual(checked["layout"], "BS")
        rows = checked["short_answer"] + checked["analysis"] + checked["brainstorm"] + [checked["confidence_why"]]
        self.assertEqual([r["check"] for r in rows], ["ok"] * len(rows), [r.get("reasons") for r in rows])
        quotes = {e["item"]: e["quote"] for e in checked["evidence"]}
        for row in checked["short_answer"] + checked["analysis"]:
            for n in [] if "basis_kind" in row else row["evidence"]:
                self.assertEqual(quotes[n], ITEMS[n - 1]["text"])   # copied by code from the item, never typed
        self.assertEqual([r.get("group") for r in checked["short_answer"]], ["Counting", "Counting", "Humans"])
        self.assertEqual([bool(r.get("key")) for r in checked["short_answer"]], [False, True, True])
        self.assertEqual([(r["bullet"], r["role"]) for r in checked["analysis"]], [(1, "method"), (1, "evaluation"), (2, "comparison")])
        labels = [r["basis_label"] for r in checked["brainstorm"]]
        self.assertTrue(labels[0].startswith("suy luận từ"), labels)
        self.assertEqual(labels[1], answer.AI_KNOWLEDGE_LABEL)

    def test_bs_brainstorm_refuses_evidence(self):
        with self.assertRaisesRegex(answer.LayoutError, "brainstorm"):
            answer.check_parts(bs(brainstorm=[{"role": "link", "text": "Cells were counted after warming [#1].", "evidence": [1]}]),
                               ITEMS, CARDS)

    def test_bs_not_found_refuses_item(self):
        self.assertEqual(answer.check_parts(bs(), ITEMS, CARDS)["layout"], "BS")   # the same reply without the item passes
        short = bs()["short_answer"]
        short[2] = {**short[2], "evidence": [1]}
        with self.assertRaisesRegex(answer.LayoutError, "not_found"):
            answer.check_parts(bs(short_answer=short), ITEMS, CARDS)

    def test_bs_bullet_out_of_range(self):
        self.assertEqual(answer.check_parts(bs(), ITEMS, CARDS)["layout"], "BS")
        for bullet in (4, 0, "1", True, None):
            with self.subTest(bullet), self.assertRaisesRegex(answer.LayoutError, "bullet"):
                answer.check_parts(bs(analysis=[{"bullet": bullet, "role": "method", "text": "Cells were stained after warming [#3].",
                                                 "evidence": [3]}]), ITEMS, CARDS)

    def test_bs_markdown_order(self):
        text = answer.render_markdown(answer.check_parts(bs(), ITEMS, CARDS), ITEMS)
        heads = ["## Trả lời ngắn", "**Counting:**", "**Humans:**", f"*Độ chắc (AI tự đánh giá): {LABELS[1]}.*", "## Phân tích",
                 "**Ý 1.**", "**Ý 2.**", "## Brainstorm (AI, không phải bằng chứng)", "## Chưa thấy trong kho", answer.SCOPE_NOTE]
        self.assertEqual([text.index(h) for h in heads], sorted(text.index(h) for h in heads))
        self.assertIn("1. Cells were counted after warming [#1].", text)
        self.assertIn("2. ➢ **Cells were washed after warming [#2].**", text)
        self.assertIn("3. ➢ **Phần ở người: chưa thấy trong kho.**", text)
        self.assertIn("- Bài làm gì: Cells were stained after warming [#3].", text)
        self.assertIn("- Nối ý: Washing may come before counting. (suy luận từ [#1], [#2])", text)
        self.assertIn(f"- Hướng cần để ý: Cells are often round. — {answer.AI_KNOWLEDGE_LABEL}", text)
        for item in ITEMS:
            self.assertNotIn(item["text"], text)   # no verbatim quote in the chat
            self.assertNotIn(item["id"], text)

    def test_bs_old_fields_are_refused(self):   # a row the BS page would not show is never accepted silently
        for extra in ({"chain": {"text": "A link.", "basis": [1]}}, {"for": {"1": [1]}},
                      {"answer": [{"text": "Cells were counted after warming [#1].", "evidence": [1]}]}):
            with self.subTest(extra), self.assertRaisesRegex(answer.LayoutError, "BS"):
                answer.check_parts(bs(**extra), ITEMS, CARDS)
        with self.assertRaisesRegex(answer.LayoutError, "role"):
            answer.check_parts(bs(brainstorm=[{"role": "idea", "text": "x", "basis": ["ai_knowledge"]}]), ITEMS, CARDS)

    def test_bs_arrows_are_read_as_directions(self):   # A6 reads the ↑ / ↓ / "không đổi" of a BS bullet like tăng / giảm
        items = [unit(1, "Cells fell after warming.", direction="decrease")]
        for text, check in (("↑ tế bào sau rã [#1].", "struck:A6"), ("↓ tế bào sau rã [#1].", "ok"),
                            ("Số tế bào không đổi sau rã [#1].", "struck:A6")):
            with self.subTest(text):
                self.assertEqual(answer.check_sentence({"text": text, "evidence": [1]}, items, {}, part2=True)["check"], check)

    def test_old_an21_reply_unchanged(self):
        """sha256[:16] of markdown and page before step BS (an intended change of the old layouts updates these values)."""
        sha = lambda s: __import__("hashlib").sha256(s.encode("utf-8")).hexdigest()[:16]
        old = {"answer": [{"text": "Cells were counted after warming [#1].", "evidence": [1]}],
               "reasoning": [{"text": "Counting follows warming.", "basis": [1]}], "missing": ["x"]}
        for reply, md, page in ((layout(), "5489ca0b8a7b8e28", "f39aada2121445d5"), (old, "8b4eb6e2e31878be", "61df9efa23fe8afd")):
            checked = answer.check_parts(reply, ITEMS, CARDS)
            self.assertEqual((sha(answer.render_markdown(checked, ITEMS)), sha(answer.render_html(checked, ITEMS, "q", None, CARDS))),
                             (md, page))
        self.assertEqual(answer.check_parts(layout(), ITEMS, CARDS)["layout"], "AN-21")

    def test_bs_reason_of_an_answer_that_cites_nothing(self):   # review: it was always struck A11 (no basis to rest on)
        nf = lambda why: bs(short_answer=[{"group": "G", "text": "Phần ở người: chưa thấy trong kho.", "not_found": True}],
                            confidence=LABELS[2], confidence_why=why, analysis=[], brainstorm=[])
        for why, check in (("Chưa thấy mục nào trong kho về phôi người.", "ok"), ("Phôi người tăng ROS.", "struck:A1"),
                           ("Chưa thấy mục nào, nhưng ROS tăng ở người.", "struck:A3")):
            with self.subTest(why):
                row = answer.check_parts(nf(why), ITEMS, CARDS)["confidence_why"]
                self.assertEqual(row["check"], check, row["problems"])

    def test_bs_refuses_what_it_could_not_show(self):   # review: TypeError on a list role; an unlinked [#n]; a hidden reason
        cases = ((bs(brainstorm=[{"role": ["link"], "text": "x", "basis": [1]}]), "role"),
                 (bs(analysis=[{"bullet": 1, "role": {"method": 1}, "text": "x", "evidence": [1]}]), "role"),
                 (bs(short_answer=[{"group": "ROS [#2]", "text": "Cells were counted after warming [#1].", "evidence": [1]}],
                     analysis=[]), "group"),
                 ({k: v for k, v in bs().items() if k != "confidence"}, "confidence"))
        for reply, word in cases:
            with self.subTest(word), self.assertRaisesRegex(answer.LayoutError, word):
                answer.check_parts(reply, ITEMS, CARDS)


class BSCheckerDoubtTests(unittest.TestCase):
    """CT.d: the BS checker doubts of the 2026-12-07 review (docs/STATUS.md Known open items), each red first."""

    def test_a_confidence_reason_naming_no_item_is_struck_only_against_every_item(self):   # (a) over-strike
        items = [unit(1, "Cells rose after warming.", direction="increase"), unit(2, "Cells fell after cooling.", direction="decrease"),
                 unit(3, "Cells may rise after thawing.", hedging="hedged", direction="increase")]
        short = [{"group": "Cells", "text": "Cells rose after warming [#1].", "evidence": [1]},
                 {"group": "Cells", "text": "Cells fell after cooling [#2].", "evidence": [2]},
                 {"group": "Cells", "text": "Cells may rise after thawing [#3].", "evidence": [3]}]
        why = lambda text: answer.check_parts(bs(short_answer=short, confidence_why=text, analysis=[], brainstorm=[]),
                                              items, CARDS)["confidence_why"]
        self.assertEqual(why("Hai bài cho thấy tế bào tăng.")["check"], "ok")   # was A6 by item 2, A7 by item 3
        self.assertEqual(why("Tế bào không đổi ở cả ba bài.")["check"], "struck:A6")   # it contradicts every item
        self.assertEqual(why("Tế bào giảm sau rã [#1].")["check"], "struck:A6")   # an item it names: checked as any row

    def test_a6_a_decrease_beside_a_no_change_still_contradicts_an_increase(self):   # (b) leak
        items = [unit(1, "Cell number increased after warming.", direction="increase")]
        for text, check in (("Nhiệt độ giữ không đổi, số tế bào giảm [#1].", "struck:A6"),
                            ("Nhiệt độ giữ không đổi, số tế bào tăng [#1].", "ok")):
            with self.subTest(text):
                self.assertEqual(answer.check_sentence({"text": text, "evidence": [1]}, items, CARDS, part2=True)["check"], check)

    def test_a6_the_non_significance_of_another_clause_does_not_widen_a_change(self):   # (b) leak, G7F W16
        sentence = lambda text: [{"id": "p1:S0001", "paper_id": "p1", "kind": "sentence", "text": text, "pages": [1],
                                  "review_paper": False, "hedging": "none"}]
        claim = {"text": "X không đổi, không có ý nghĩa thống kê [#1].", "evidence": [1]}
        for source, check in (("X decreased significantly and Y rose (P > 0.05).", "struck:A6"),
                              ("X decreased in warmed embryos (P > 0.05).", "ok")):   # its own mark: the widening stays
            with self.subTest(source):
                self.assertEqual(answer.check_sentence(claim, sentence(source), CARDS, part2=True)["check"], check)

    def test_bs_a_group_title_states_no_finding(self):   # (b) titles were not checked
        question = ["Vì sao số tế bào tăng sau rã?"]
        reply = lambda title: bs(short_answer=[{"group": title, "text": "Cells were counted after warming [#1].", "evidence": [1]}],
                                 analysis=[])
        for title in ("Số tế bào", "Vì sao số tế bào tăng"):   # the question's own words may be repeated
            with self.subTest(title):
                self.assertEqual(answer.check_parts(reply(title), ITEMS, CARDS, question=question)["short_answer"][0]["group"], title)
        for title in ("Số tế bào giảm", "Số tế bào ↓", "Số tế bào 42 %", "Rã đông gây ra mất tế bào"):
            with self.subTest(title), self.assertRaisesRegex(answer.LayoutError, "group title"):
                answer.check_parts(reply(title), ITEMS, CARDS, question=question)

    def test_bs_a_missing_line_states_no_finding_and_cites_no_item(self):   # (b) missing lines were not checked
        for line in ("Chưa thấy dữ liệu ở người.", "No item reports human cells."):
            with self.subTest(line):
                self.assertIn(line, answer.check_parts(bs(missing=[line]), ITEMS, CARDS)["missing"])
        for line in ("Ở chuột số tế bào giảm sau rã.", "Chưa thấy ở người, xem [#1].", "Warming caused cell loss in mice."):
            with self.subTest(line), self.assertRaisesRegex(answer.LayoutError, "missing"):
                answer.check_parts(bs(missing=[line]), ITEMS, CARDS)


class PathTests(u10.BrainstormBase):
    """The refusal reaches an MCP client; the web path keeps its four-part answer; the MCP reply is chat-ready."""

    def setUp(self):
        super().setUp()
        patcher = patch.object(answer, "OUTPUT_DIR", self.root / "out_answers")
        patcher.start()
        self.addCleanup(patcher.stop)

    def new_reply(self, **extra):
        reply = self.reply((0, 1), (1, 2))
        reply["answer"][0]["para"], reply["answer"][1]["para"] = 1, 1
        reply.update({"short_answer": [dict(reply["answer"][0])], "confidence": LABELS[2], **extra})
        return reply

    def test_ask_check_refuses_a_bad_label_and_the_web_path_keeps_four_parts(self):
        args = dict(question="ROS", queries=["ROS"], view="evidence4", vault="one", speed="fast")
        self.call("ask_prepare", **args)
        with self.assertRaisesRegex(ValueError, "confidence must be one of"):
            self.call("ask_check", reply=self.new_reply(confidence="cao"), **args)
        text = __import__("json").dumps(self.new_reply(confidence="cao"))
        with agent_tasks.acting_as_provider("answer", "web-test", None, replies=lambda s, u: text):
            out = answer.answer(self.con, config.load(), "ROS", view="evidence4", vault="one", queries=["ROS"])
        self.assertTrue(any(e.startswith("AN-21: confidence") for e in out["errors"]))
        self.assertNotIn("layout", out["answer"])
        self.assertTrue(out["markdown"].startswith("## Bằng chứng từ tài liệu"))

    def test_session_refusal_for_an_unopened_item(self):
        sid = self.ask(range(6), session="new", index=True)["session"]
        neural.open_session(sid, [1, 2])
        with self.assertRaisesRegex(ValueError, "only items that were read"):
            neural.check(self.con, sid, self.new_reply(**{"for": {"1": [5]}}))
        checked = neural.check(self.con, sid, self.new_reply(**{"for": {"1": [1, 2]}}))
        self.assertTrue(checked["read_known"])
        self.assertIn("code đếm trên 2 mục đã đọc", checked["markdown"])

    def test_a_reply_with_only_not_found_short_rows_is_checked_on_both_paths(self):
        reply = {"short_answer": [{"text": "Dữ liệu ở phôi người: chưa thấy trong kho.", "not_found": True}],
                 "confidence": LABELS[2], "missing": ["Không có mục về phôi người."]}
        sid = self.ask(range(6), session="new")["session"]
        checked = neural.check(self.con, sid, reply)
        self.assertEqual(checked["short_answer"][0]["check"], "ok")
        args = dict(question="ROS", queries=["ROS"], view="evidence4", vault="one", speed="fast")
        self.call("ask_prepare", **args)
        out = self.call("ask_check", reply=reply, **args)
        self.assertEqual(out["answer"]["short_answer"][0]["check"], "ok")
        self.assertFalse(any("sai định dạng" in e for e in out["errors"]))
        self.assertTrue(list((self.root / "answers").glob("*.json")))   # the answer cache keeps it (review 2026-11-04)

    def test_the_default_short_form_is_checked_and_shown_without_outline_or_paragraphs(self):   # B3, standard 1.8
        reply = {"short_answer": [dict(self.reply((0, 1))["answer"][0])], "confidence": LABELS[2],
                 "missing": ["Không có mục về phôi người."]}
        sid = self.ask(range(6), session="new")["session"]
        out = self.call("neural_check", session=sid, reply=reply)
        self.assertIn("**Trả lời ngắn.**", out["markdown"])
        self.assertNotIn("**Dàn ý:**", out["markdown"])
        self.assertNotIn("**1.**", out["markdown"])
        page = Path(out["html_path"]).read_text(encoding="utf-8")
        self.assertIn("<blockquote", page)   # the short answer's cited item is quoted on the page
        self.assertNotIn('id="p1"', page)
        args = dict(question="ROS", queries=["ROS"], view="evidence4", vault="one", speed="fast")
        self.call("ask_prepare", **args)
        self.assertEqual(self.call("ask_check", reply=reply, **args)["answer"]["short_answer"][0]["check"], "ok")

    def test_an_alias_reasoning_row_citing_an_unknown_note_is_refused(self):
        sid = self.ask(range(6), session="new")["session"]
        with self.assertRaisesRegex(ValueError, "Unknown neural note reference"):
            neural.check(self.con, sid, {"answer": [], "suy_luan": [{"text": "A link.", "basis": ["Nope.md"]}]})

    def test_a_chain_citing_an_unknown_note_is_refused_like_a_reasoning_row(self):
        sid = self.ask(range(6), session="new")["session"]
        with self.assertRaisesRegex(ValueError, "Unknown neural note reference"):
            neural.check(self.con, sid, self.new_reply(chain={"text": "A link.", "basis": ["Nope.md"]}))

    def test_mcp_reply_of_the_new_shape_drops_the_quotes_and_old_shape_keeps_them(self):
        sid = self.ask(range(6), session="new")["session"]
        new = self.call("neural_check", session=sid, reply=self.new_reply())
        self.assertNotIn("evidence", new)
        self.assertNotIn("sentences", new)
        self.assertTrue(Path(new["html_path"]).is_file())
        self.assertIn("**Trả lời ngắn.**", new["markdown"])
        self.assertIn("<blockquote", Path(new["html_path"]).read_text(encoding="utf-8"))
        old = self.call("neural_check", session=sid, reply=self.reply((0, 1)))
        self.assertIn("evidence", old)
        asked = self.call("ask_check", question="ROS", queries=["ROS"], reply=self.new_reply(), view="evidence4", vault="one",
                          session=sid)
        self.assertNotIn("evidence", asked["answer"])
        stored = __import__("json").loads((config.CACHE_DIR / "neural_sessions" / f"session-{sid}.checked.json").read_text(encoding="utf-8"))
        self.assertTrue(stored["evidence"])   # the stored check keeps the quotes

    def test_bs_reply_on_both_mcp_paths(self):
        rows = self.reply((0, 1), (1, 2))["answer"]
        reply = {"short_answer": [{"group": "ROS", **rows[0]}], "confidence": LABELS[2],
                 "analysis": [{"bullet": 1, "role": "method", **rows[1]}],
                 "brainstorm": [{"role": "opinion", "text": "Both items speak of one paper.", "basis": [1, 2]}], "missing": []}
        sid = self.ask(range(6), session="new")["session"]
        out = self.call("neural_check", session=sid, reply=reply)
        self.assertEqual(out["layout"], "BS")
        self.assertNotIn("evidence", out)   # chat-ready: the quotes are on the page
        self.assertIn("## Phân tích", out["markdown"])
        self.assertIn('id="a1-n2"', Path(out["html_path"]).read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ValueError, "Unknown neural note reference"):   # a BS basis row cites notes like a reasoning row
            neural.check(self.con, sid, {**reply, "brainstorm": [{"role": "link", "text": "A link.", "basis": ["Nope.md"]}]})
        args = dict(question="ROS", queries=["ROS"], view="evidence4", vault="one", speed="fast")
        self.call("ask_prepare", **args)
        asked = self.call("ask_check", reply=reply, **args)
        self.assertEqual(asked["answer"]["layout"], "BS")
        self.assertEqual([r["check"] for r in asked["answer"]["analysis"]], ["ok"])
        self.assertNotIn("evidence", asked["answer"])
        self.assertFalse(any("sai định dạng" in e for e in asked["errors"]))

    def test_a_failed_page_keeps_the_quotes_in_the_reply(self):
        sid = self.ask(range(6), session="new")["session"]
        with patch.object(answer, "write_html", side_effect=OSError("disk full")):
            out = self.call("neural_check", session=sid, reply=self.new_reply())
        self.assertIn("evidence", out)
        self.assertEqual(out["html_error"], "disk full")


if __name__ == "__main__":
    unittest.main()
