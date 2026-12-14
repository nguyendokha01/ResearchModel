"""NP.2 round 2, paper B "hình" lines (runtime/np/np3/ai_figures.md, measures.md): the figure/table path, one class per
finding. Pure functions and small synthetic pages; no library text."""
import unittest
from unittest.mock import patch

import pymupdf

from kbsys import figure_reading, media, objects
from tests import test_figure_reading

LONG = "The data were shown as mean and error of the mean for each group in this synthetic fixture text. " * 2


def cap(rect, text):
    return {"page": 1, "bbox": list(rect), "text": text}


class FigureBoxStopsAtPreviousCaption(unittest.TestCase):
    """B, hình F4: the stored box of Fig 4 started at the top of page 10 and held Fig 3 and its caption."""

    def test_second_figure_box_starts_below_the_caption_of_the_first(self):
        with pymupdf.open() as doc:
            page = doc.new_page(width=400, height=600)
            pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40))
            pix.clear_with(180)
            page.insert_image(pymupdf.Rect(40, 60, 360, 160), pixmap=pix)    # figure 3
            page.insert_image(pymupdf.Rect(40, 260, 360, 400), pixmap=pix)   # figure 4
            c3 = cap((40, 165, 360, 195), "Fig 3. First legend.")
            c4 = cap((40, 410, 360, 440), "Fig 4. Second legend.")
            both = [c3, c4]
            self.assertEqual(objects._figure_rect(page, c3, both).y1, 160)
            rect = objects._figure_rect(page, c4, both)
            self.assertGreaterEqual(rect.y0, 195 - 5)
            self.assertAlmostEqual(rect.y1, 400, delta=1)

    def test_single_figure_page_is_unchanged(self):
        with pymupdf.open() as doc:
            page = doc.new_page(width=400, height=600)
            pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40))
            page.insert_image(pymupdf.Rect(40, 60, 360, 160), pixmap=pix)
            c = cap((40, 165, 360, 195), "Fig 1. Only legend.")
            self.assertEqual(tuple(objects._figure_rect(page, c, [c])), (40, 60, 360, 160))


class TableFootnoteInCrop(unittest.TestCase):
    """B, hình T3: the crop dropped the two footnote lines under the table (a/b legend) and showed a DOI line."""

    def rect(self, below):
        with pymupdf.open() as doc:
            page = doc.new_page(width=400, height=500)
            page.insert_text((40, 40), "Table 1. Group outcomes.", fontsize=8)
            for y, cells in ((60, ("Group", "n", "Rate")), (72, ("Control", "12", "45")), (84, ("Treated", "11", "60"))):
                for x, text in zip((40, 150, 250), cells):
                    page.insert_text((x, y), text, fontsize=8)
            below(page)
            lines = media._page_lines(page)
            head = [ln for ln in lines if ln["text"].startswith("Table 1")]
            return media._table_text_rect(lines, head, "main", page)

    def test_footnote_lines_directly_under_the_table_join_the_box_but_not_the_doi_or_next_paragraph(self):
        def below(page):
            page.insert_textbox(pymupdf.Rect(40, 91, 360, 118), "a Values with different letters differ (P < 0.05). "
                                "Rates are per embryo cultured.", fontsize=8)
            page.insert_text((40, 135), "https://doi.org/10.0000/fixture.t001", fontsize=8)
            page.insert_textbox(pymupdf.Rect(40, 150, 360, 260), LONG + " (P < 0.05)", fontsize=10)
        rect = self.rect(below)
        self.assertGreaterEqual(rect.y1, 100)   # the footnote line
        self.assertLess(rect.y1, 125)           # not the DOI line, not the paragraph

    def test_paragraph_right_under_the_table_is_not_a_footnote(self):
        def below(page):
            page.insert_textbox(pymupdf.Rect(40, 96, 360, 200), "Values rose in all groups. " + LONG + " (P < 0.05)",
                                fontsize=10)
        self.assertLess(self.rect(below).y1, 92)


class LabelKindOfMentions(unittest.TestCase):
    """B, hình F1/T1 and F2/T2 share first_sentence_seq: a sentence on Table 1 counted as a mention of Figure 1."""

    def rows(self):
        return [{"sentence_id": "P:S0001", "seq": 1, "kind": "text", "text": "Primers are in (Table 1)."},
                {"sentence_id": "P:S0002", "seq": 2, "kind": "text", "text": "As shown in Fig 1, the rate rose."}]

    def test_a_table_sentence_is_not_a_figure_mention_and_the_reverse(self):
        fig = {"object_id": "P:F1", "label": "Figure 1", "mentions": []}
        tab = {"object_id": "P:T1", "label": "Table 1", "mentions": []}
        self.assertEqual([r["sentence_id"] for r in figure_reading._mention_rows(fig, self.rows())], ["P:S0002"])
        self.assertEqual([r["sentence_id"] for r in figure_reading._mention_rows(tab, self.rows())], ["P:S0001"])


class NoteNumbersAreNotNames(unittest.TestCase):
    """B, hình "Invented number in caption_consistency note" read the digits of Tel1/2, ZAR1 and XM_004018968.4."""

    def payload(self, text="Primers for Tel1/2 and ZAR1 (XM 004018968.4 _) were used, n = 5."):
        return {"allowed_sentence_ids": ["P:S0001"], "table_data_sentences": [], "mention_sentences": [],
                "caption_sentences": [{"sentence_id": "P:S0001", "text": text}]}

    def reply(self, note, summary="One panel."):
        return {"panels": [], "summary": {"text": summary, "panel_refs": []},
                "caption_consistency": [{"claim_sentence_id": "P:S0001", "status": "consistent", "note": note}]}

    def test_gene_symbols_and_accessions_are_names_in_notes_and_summary(self):
        note = "Tel1/2 and ZAR1 primers; reference XM_004018968.4 and XM 004018968.4 and NM_001009.2 are named."
        reply = self.reply(note, summary="Tel1/2 vs ZAR1 (NM_001009.2)")
        self.assertIs(figure_reading._validate_reply(reply, self.payload()), reply)

    def test_a_real_invented_number_is_still_refused_and_the_item_is_named(self):
        with self.assertRaisesRegex(ValueError, r"99 .*caption_consistency\[1\].*P:S0001") as ctx:
            figure_reading._validate_reply(
                {**self.reply("Tel1/2 fine."), "caption_consistency": [
                    self.reply("n = 5")["caption_consistency"][0],
                    self.reply("Tel1/2 rose 99 fold.")["caption_consistency"][0]]}, self.payload())
        self.assertIn("Invented number", str(ctx.exception))
        with self.assertRaisesRegex(ValueError, "Invented number in summary"):
            figure_reading._validate_reply(self.reply("n = 5", summary="Tel1/2 rose 99 fold"), self.payload())


class FoldAndHoursAreNumbersTests(unittest.TestCase):
    """Review NP.2 round 2: notes now share the summary's name rule, whose locant part ("5,6-dihydro") also erased
    "5-fold" and "24-hour", so an invented fold or duration passed the note check; conform FG-05 kept its own copy."""
    payload, reply = NoteNumbersAreNotNames.payload, NoteNumbersAreNotNames.reply
    def test_an_invented_fold_or_duration_is_refused_but_a_locant_is_a_name(self):
        for note in ("Tel1/2 rose 7-fold.", "Measured after 48-hour culture."):
            with self.assertRaisesRegex(ValueError, "Invented number in caption_consistency note"):
                figure_reading._validate_reply(self.reply(note), self.payload())
        with self.assertRaisesRegex(ValueError, "Invented number in summary"):
            figure_reading._validate_reply(self.reply("n = 5", summary="ZAR1 rose 7-fold"), self.payload())
        reply = self.reply("5,6-dihydro and 2-mercaptoethanol are named.", summary="5,6-dihydro named")
        self.assertIs(figure_reading._validate_reply(reply, self.payload()), reply)

    def test_conform_reads_summary_numbers_with_the_same_rule(self):
        from kbsys import conform_profile
        rows = [{"sentence_id": "P:S0001", "text": "Primers for Tel1/2 and ZAR1 (XM 004018968.4 _), n = 5."}]
        paper = type("P", (), {"sentences": rows})()
        reading = {"provenance": {"caption_sentence_ids": ["P:S0001"]}, "caption_consistency": [], "panels": [],
                   "summary": {"text": "Tel1/2 (XM 004018968.4 _) and NM 001009123.2 named; 7-fold rise."}}
        self.assertEqual(conform_profile._summary_numbers(paper, reading), {"7"})


class TaskSendsEachSentenceOnce(test_figure_reading.FigureReadingTests):
    """B, hình get_figure_task: the same sentence came 2-3 times (aliases caption/text_sentences/mentions, and a
    sentence that is both a caption and a mention)."""

    def sentence_ids(self, value, found):
        if isinstance(value, dict):
            if "sentence_id" in value and "text" in value:
                found.append(value["sentence_id"])
            for v in value.values():
                self.sentence_ids(v, found)
        elif isinstance(value, list):
            for v in value:
                self.sentence_ids(v, found)
        return found

    def test_every_sentence_is_in_one_group_only(self):
        _, object_id, _ = self.add_paper("paper")
        original = figure_reading._bundle

        def overlapping(paper_id, oid):  # the mention sentence is also listed as a caption sentence
            bundle = dict(original(paper_id, oid))
            bundle["caption"] = list(bundle["caption"]) + list(bundle["mentions"])
            return bundle
        for patched in (original, overlapping):
            with patch.object(figure_reading, "_bundle", patched):
                task = figure_reading.task("paper", object_id)
            found = self.sentence_ids(task, [])
            self.assertEqual(sorted(found), sorted(set(found)), found)
            self.assertEqual(set(found), set(task["allowed_sentence_ids"]))
        # the reading check still finds a cited mention sentence
        reply = self.reply("paper:S0002")
        with patch.object(figure_reading, "_bundle", overlapping):
            figure_reading.submit("paper", object_id, reply, "sonnet")


for _name in [n for n in dir(test_figure_reading.FigureReadingTests) if n.startswith("test_")]:
    setattr(TaskSendsEachSentenceOnce, _name, None)  # do not re-run the inherited tests here

if __name__ == "__main__":
    unittest.main(verbosity=2)
