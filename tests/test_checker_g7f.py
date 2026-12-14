"""G7F V3 (U1 rest) checker false positives, each a PASS/FAIL pair. Fictional papers and text only (no library leaks)."""
import json
import sqlite3
import unittest

from kbsys import answer, neural

CARDS = {"kelmorin2026_x": {"first_author": "Kelmorin", "year": 2026, "evidence_type": "primary_research", "title": "Warmed embryos"}}


def item(text, kind="unit", direction=None, **extra):
    return {"kind": kind, "id": "kelmorin2026_x:E0001", "paper_id": "kelmorin2026_x", "unit_type": "result", "text": text,
            "hedging": "none", "direction": direction, "review_paper": False, "species": "Mouse", "agent": None,
            "cited_refs": [], **extra}


def codes(text, items, nums):
    return answer.check_sentence({"text": text, "evidence": nums}, items, CARDS, part2=True)["problems"]


class A2Tests(unittest.TestCase):
    def test_a_digit_led_name_keeps_its_item_in_the_narrowing(self):
        items = [item("5mC fell by 30% after warming."), item("H3K9me3 rose by 12% after warming.")]
        self.assertNotIn("A2", codes("5mC giảm 30% và H3K9me3 tăng 12% [#1][#2].", items, [1, 2]))
        self.assertIn("A2", codes("5mC giảm 45% và H3K9me3 tăng 12% [#1][#2].", items, [1, 2]))  # a number no item holds

    def test_a_vietnamese_table_or_figure_label_is_no_number(self):
        items = [item("Survival was 80% after warming.")]
        self.assertNotIn("A2", codes("Tỷ lệ sống là 80% (Bảng 2) [#1].", items, [1]))
        self.assertNotIn("A2", codes("Tỷ lệ sống là 80% (Hình 3B và 4) [#1].", items, [1]))
        self.assertIn("A2", codes("Tỷ lệ sống là 85% (Bảng 2) [#1].", items, [1]))
        self.assertIn("A2", codes("Tỷ lệ sống là 80% sau 2 giờ [#1].", items, [1]))  # a plain number stays checked
        # review W13: a label never eats a real number after a comma, "%" or in "mô hình"
        for text in ("Theo Bảng 2, 30% phôi sống sót [#1].", "Hình 3 và 40% phôi sống [#1].", "Trong mô hình 3 nhóm, tỷ lệ sống là 80% [#1]."):
            self.assertIn("A2", codes(text, items, [1]), text)
        # review W14: a lower-case "hình" ends a compound ("điển hình", "tình hình"), never a label
        self.assertIn("A2", codes("Trường hợp điển hình 3 phôi, tỷ lệ sống 80% [#1].", items, [1]))


class NounUseTests(unittest.TestCase):
    def test_an_inhibitor_noun_is_no_decrease_in_a_not_found_row(self):
        self.assertEqual(answer._not_found_row({"text": "Ở người, tác dụng của chất ức chế HDAC chưa thấy trong kho."})["problems"], [])
        self.assertEqual(answer._not_found_row({"text": "Ở người, chất ức chế HDAC làm giảm tỷ lệ sống: chưa thấy trong kho."})
                         ["problems"], ["A3"])

    def test_an_inhibitor_noun_no_longer_hides_a_no_change_claim(self):
        items = [item("HDAC inhibitor exposure increased the blastocyst rate.", direction="increase")]
        self.assertNotIn("A6", codes("Chất ức chế HDAC làm tăng tỷ lệ phôi nang [#1].", items, [1]))
        self.assertIn("A6", codes("Với chất ức chế HDAC, tỷ lệ phôi nang tương đương nhóm chứng [#1].", items, [1]))

    def test_only_the_two_noun_words_are_freed(self):
        # review W13: "histone tăng", "dấu ấn giảm" are real directions (A6 and the not-found row check)
        items = [item("Histone acetylation decreased after warming.", direction="decrease")]
        for text in ("Mức acetyl hóa histone tăng sau rã đông [#1].", "Các dấu ấn tăng sau rã đông [#1].", "Các histone marks tăng [#1]."):
            self.assertIn("A6", codes(text, items, [1]), text)
        self.assertEqual(answer._not_found_row({"text": "Ở người, mức histone tăng: chưa thấy trong kho."})["problems"], ["A3"])
        # review W14: "hóa chất ức chế X" / "hợp chất kích thích X" can be "the chemical inhibits / stimulates X"
        self.assertIn("A6", codes("Hóa chất ức chế sự hình thành phôi nang [#1].", [item("Kelmorin increased the blastocyst rate.", direction="increase")], [1]))
        self.assertIn("A6", codes("Hợp chất kích thích sự hình thành phôi nang [#1].", items, [1]))


class SentenceItemDirectionTests(unittest.TestCase):
    def test_a_sentence_item_reads_the_one_direction_of_its_own_text(self):
        items = [item("The blastocyst rate decreased after warming.", kind="sentence")]
        self.assertNotIn("A6", codes("Tỷ lệ phôi nang giảm sau rã đông [#1].", items, [1]))
        self.assertIn("A6", codes("Tỷ lệ phôi nang tăng sau rã đông [#1].", items, [1]))

    def test_two_directions_or_none_give_no_check(self):
        both = [item("Cell number increased while the hatching rate decreased.", kind="sentence")]
        self.assertNotIn("A6", codes("Số tế bào tăng [#1].", both, [1]))
        self.assertNotIn("A6", codes("Số tế bào tăng [#1].", [item("Cell number was counted.", kind="sentence")], [1]))

    def test_a_negated_direction_gives_no_check(self):
        # review W14: evidence.directions reads "No decrease ..." / "was not reduced" as a decrease
        for text in ("No decrease in survival was seen after warming.", "Survival was not reduced after warming."):
            self.assertNotIn("A6", codes("Tỷ lệ sống không thay đổi sau rã đông [#1].", [item(text, kind="sentence")], [1]), text)

    def test_a_direction_with_its_own_non_significance_mark_also_allows_no_change(self):
        # G7F W16 (NC-01): "decreased ... (p > 0.05)" restated as a null result was struck A6; the opposite direction still is
        items = [item("The blastocyst rate decreased after warming (t-test, p > 0.05).", kind="sentence")]
        self.assertNotIn("A6", codes("Tỷ lệ phôi nang sau rã đông khác biệt không đáng kể [#1].", items, [1]))
        self.assertNotIn("A6", codes("Tỷ lệ phôi nang giảm sau rã đông [#1].", items, [1]))
        self.assertIn("A6", codes("Tỷ lệ phôi nang tăng sau rã đông [#1].", items, [1]))
        # without the mark the null-result restatement stays struck
        plain = [item("The blastocyst rate decreased after warming.", kind="sentence")]
        self.assertIn("A6", codes("Tỷ lệ phôi nang sau rã đông khác biệt không đáng kể [#1].", plain, [1]))

    def test_an_english_node_card_caution_over_such_a_sentence_passes(self):
        # the node_cards._check_statement call shape (scope "card", no [#n] markers)
        src = item("The blastocyst rate decreased after warming (t-test, p > 0.05).", kind="sentence", hedging="hedged", unit_type="background")
        card = "The source says the blastocyst rate decreased while quoting p > 0.05, an apparent inconsistency."
        out = answer.check_sentence({"text": card, "evidence": [1]}, [src], CARDS, text_markers=False, scope="card")
        self.assertNotIn("A6", out["problems"])

    def test_a_mark_of_another_finding_or_an_opposite_english_card_still_strikes(self):
        # review W16: the p > 0.05 of a second finding never lets a significant decrease be restated as a null result
        for src in ("Cell number decreased (P < 0.01), while apoptosis rose (P > 0.05).",
                    "Cell number decreased, whereas apoptosis rose (P > 0.05).",
                    "Cell number decreased (P < 0.01) and the hatching rate (P > 0.05) was recorded."):
            self.assertIn("A6", codes("Số tế bào thay đổi không đáng kể [#1].", [item(src, kind="sentence")], [1]), src)
        # an English card reads no VI_UP: its "increased (p > 0.05)" over a marked decrease is still the opposite
        src = item("The blastocyst rate decreased after warming (t-test, p > 0.05).", kind="sentence", hedging="hedged", unit_type="background")
        card = lambda text: answer.check_sentence({"text": text, "evidence": [1]}, [src], CARDS, text_markers=False, scope="card")["problems"]
        self.assertIn("A6", card("The blastocyst rate increased after warming (p > 0.05)."))
        self.assertNotIn("A6", card("The blastocyst rate was unchanged after warming (p > 0.05)."))

    def test_a_sentence_over_several_items_compares_conditions(self):
        items = [item("The blastocyst rate decreased after warming.", kind="sentence"), item("Cell number was counted.", kind="sentence")]
        self.assertNotIn("A6", codes("Ở bò tỷ lệ phôi nang tăng, ở chuột thì khác [#1][#2].", items, [1, 2]))


class ConfidenceTests(unittest.TestCase):
    def test_label_case_and_spacing_are_ignored_and_the_list_spelling_is_stored(self):
        label = answer.standard.param("AN-21", "confidence_labels")[1]
        got, _ = answer._layout_fields({"confidence": "  " + label.upper().replace(" ", "  ")}, [], (), [])
        self.assertEqual(got, label)
        with self.assertRaises(answer.LayoutError):
            answer._layout_fields({"confidence": "khá chắc"}, [], (), [])



def _sentence_item(text, **extra):
    return {"id": "p1:S0001", "paper_id": "p1", "kind": "sentence", "unit_type": None, "text": text,
            "review_paper": False, **extra}


class SentenceHedging(unittest.TestCase):
    """G7F U1 A7 (AN-07, EV-06), restored by the W13 review: a sentence item takes its unit's hedge flag only where the flag can be read on it."""

    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.execute("CREATE TABLE sentences (sentence_id TEXT, text TEXT)")
        self.con.executemany("INSERT INTO sentences VALUES (?, ?)", [
            ("p1:S0001", "Warming raised the zorvin signal in blastocysts (p < 0.001)."),
            ("p1:S0002", "This could reflect a stress response."),
            ("p1:S0003", "The zorvin signal showed no significant difference at day 2."),
            ("p1:S0004", "Kelmorin staining was measured at day 5.")])

    def hedging(self, sid, ids, flag="hedged"):
        unit = {"hedging": flag, "sentence_ids": json.dumps(ids)}
        text = self.con.execute("SELECT text FROM sentences WHERE sentence_id=?", (sid,)).fetchone()[0]
        return neural.sentence_hedging(self.con, unit, sid, text)

    def test_hedge_on_another_sentence_does_not_hedge_this_one(self):
        self.assertEqual(self.hedging("p1:S0001", ["p1:S0001", "p1:S0002"]), "none")

    def test_hedge_on_this_sentence_stays(self):
        self.assertEqual(self.hedging("p1:S0002", ["p1:S0001", "p1:S0002"]), "hedged")

    def test_flag_found_on_no_sentence_stays(self):
        self.assertEqual(self.hedging("p1:S0001", ["p1:S0001"]), "hedged")              # one-sentence unit
        self.assertEqual(self.hedging("p1:S0001", ["p1:S0001", "p1:S0004"]), "hedged")  # lexicon finds it nowhere

    def test_null_result_elsewhere_places_the_flag_there(self):
        # AN-07 fail: a firm p<0.05 struck because another measure of the same unit was not significant
        ids, firm = ["p1:S0001", "p1:S0003"], "Ở phôi nang, tín hiệu zorvin tăng sau làm ấm (p < 0.001) [#1]."
        self.assertEqual(self.hedging("p1:S0001", ids), "none")
        one = _sentence_item("Warming raised the zorvin signal in blastocysts (p < 0.001).", hedging=self.hedging("p1:S0001", ids))
        self.assertNotIn("A7", answer.check_sentence({"text": firm, "evidence": [1]}, [one], {}, part2=True)["problems"])
        # the null-result sentence itself still keeps its own wording (rule 4)
        null = _sentence_item("The zorvin signal showed no significant difference at day 2.", hedging=self.hedging("p1:S0003", ids))
        kept = "Tín hiệu zorvin ngày 2 khác biệt không có ý nghĩa thống kê [#1]."
        self.assertNotIn("A7", answer.check_sentence({"text": kept, "evidence": [1]}, [null], {}, part2=True)["problems"])
        dropped = "Tín hiệu zorvin ngày 2 khác biệt giữa hai nhóm [#1]."
        self.assertIn("A7", answer.check_sentence({"text": dropped, "evidence": [1]}, [null], {}, part2=True)["problems"])

    def test_unhedged_unit_unchanged(self):
        self.assertEqual(self.hedging("p1:S0001", ["p1:S0001", "p1:S0002"], flag="none"), "none")

    def test_checker_pair(self):
        firm = "Ở phôi nang, tín hiệu zorvin tăng sau làm ấm (p < 0.001) [#1]."
        text = "Warming raised the zorvin signal in blastocysts (p < 0.001)."
        ok = answer.check_sentence({"text": firm, "evidence": [1]}, [_sentence_item(text, hedging="none")], {}, part2=True)
        self.assertNotIn("A7", ok["problems"])
        struck = answer.check_sentence({"text": firm, "evidence": [1]}, [_sentence_item(text, hedging="hedged")], {}, part2=True)
        self.assertIn("A7", struck["problems"])   # a flag that cannot be localised still asks for the hedge (rule 4)
