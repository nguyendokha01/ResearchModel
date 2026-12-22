"""CT v1.11 gates (plan NP, CT cluster a): a meaning clause of level fail blocks a NEW split (quality.inspect) or a NEW
submit; a form or warn-level finding never blocks; an old split or an accepted analysis is never re-gated; rejected
evidence puts its sentences back on the paper's to-read list."""
import unittest
from unittest.mock import patch

from kbsys import conform_profile, db, evidence, figure_reading, quality, standard, tier1

from . import test_core

GOOD = "The example protocol used 5 mg for 2 hours."
ADDED = "The example protocol used 5 mg of Trehalose for 2 hours."  # EV-19: 'Trehalose' is in no cited sentence
OTHERS = ("S0001", "S0002", "S0004", "S0005", "S0006")


class SplitGateTests(unittest.TestCase):
    setUp, tearDown = test_core.Demo3Tests.setUp, test_core.Demo3Tests.tearDown  # temp store with one paper

    def inspect_body_in_main_text(self, new):
        """The whole body in main_text with no printed sub-heading: a CH-07 failure (meaning, level fail)."""
        db.write_jsonl(self.folder / "sentences.jsonl", [dict(r, section="main_text", subsection=None) for r in self.rows])
        meta = db.read_json(self.folder / "metadata.json")
        if new:
            meta["tier1"] = {"standard_version": standard.load()["version"]}
        db.write_json(self.folder / "metadata.json", meta)
        report = quality.inspect(self.pid, con=self.con)
        return report, {b["code"] for b in report["blockers"]}

    def test_a_new_split_with_a_meaning_failure_waits(self):
        report, codes = self.inspect_body_in_main_text(new=True)
        self.assertIn("CH-07", codes)
        self.assertFalse(report["ready_for_analysis"])

    def test_an_old_split_is_never_re_gated(self):
        report, codes = self.inspect_body_in_main_text(new=False)
        self.assertNotIn("CH-07", codes)
        self.assertTrue(report["ready_for_analysis"], report["blockers"])

    def test_a_form_or_warn_level_finding_never_blocks(self):
        for change in ({"severity": "form"}, {"level": "warn"}):
            with self.subTest(change), patch.dict(standard.clauses()["CH-07"], change):
                report, codes = self.inspect_body_in_main_text(new=True)
                self.assertNotIn("CH-07", codes)
                self.assertTrue(report["ready_for_analysis"], report["blockers"])

    def test_tier1_stamps_the_standard_version_of_a_new_split(self):
        tier1.build(self.con, self.pid)  # no PDF: sentences from the stored passages, still a new split
        self.assertEqual(db.read_json(self.folder / "metadata.json")["tier1"]["standard_version"], standard.load()["version"])


class SubmitGateTests(unittest.TestCase):
    tearDown = test_core.Demo3Tests.tearDown

    def setUp(self):
        test_core.Demo3Tests.setUp(self)
        db.write_json(self.folder / "metadata.json", {**db.read_json(self.folder / "metadata.json"), "note_name": "Test example 2026"})

    def fields(self):
        return {"analyst": "test", "classification": "CORE", "classification_reason": "In scope.",
                "evidence_type": "primary_research"}

    def unit(self, statement):
        return {"unit_type": "method_detail", "statement": statement, "sentence_ids": [f"{self.pid}:S0003"],
                "hedging": "none", "terms": {"methods": ["example protocol"]}}

    def submission(self, statement):
        return {"paper_id": self.pid, **self.fields(), "units": [self.unit(statement)],
                "skipped": [{"sentence_id": s, "reason": "background"} for s in OTHERS]}

    def test_a_clean_unit_is_accepted(self):
        result = evidence.submit(self.con, self.pid, self.submission(GOOD))
        self.assertEqual((result["status"], result["accepted_units"]), ("done", 1), result["errors"])

    def test_a_unit_failing_a_meaning_clause_is_not_accepted_and_its_sentence_returns(self):
        result = evidence.submit(self.con, self.pid, self.submission(ADDED))
        self.assertEqual((result["status"], result["accepted_units"], result["rejected_units"]), ("needs_fix", 0, 1))
        self.assertEqual({e["code"] for e in result["errors"]}, {"EV-19"})
        self.assertEqual(result["coverage_missing"], ["S0003"])  # back on the to-read list, not counted as covered

    def test_a_paper_level_meaning_failure_keeps_the_paper_open(self):
        rows = self.rows + [{**self.rows[0], "sentence_id": f"{self.pid}:S0007", "seq": 7, "passage_id": f"{self.pid}:0007",
                             "section": "results", "subsection": None, "text": "Survival increased to 45% in the treated group.",
                             "end": 48}]
        db.write_jsonl(self.folder / "sentences.jsonl", rows)
        db.load_paper(self.con, self.pid)
        submission = self.submission(GOOD)
        submission["units"].append({"unit_type": "result", "statement": "Survival increased to 45% in the treated group.",
                                    "sentence_ids": [f"{self.pid}:S0007"], "hedging": "none",
                                    "outcome": {"measure": "survival", "direction": "increase", "values": ["45%"]},
                                    "terms": {"concepts": ["Survival"]}})
        result = evidence.submit(self.con, self.pid, submission)
        self.assertEqual(result["status"], "needs_fix")
        self.assertEqual([(e["code"], e["unit_index"]) for e in result["errors"]], [("EV-17", 0)])  # no species: 1 of 1 results
        self.assertEqual(result["accepted_units"], 0)  # a paper-level gate failure stores nothing; the paper stays open

    def result_unit(self, statement, sid, species=None):
        return {"unit_type": "result", "statement": statement, "sentence_ids": [f"{self.pid}:{sid}"], "hedging": "none",
                "outcome": {"measure": "effect", "direction": "increase"}, "model": {"species": species} if species else {},
                "terms": {"concepts": ["Effect"]}}

    def add_results(self, *texts):
        rows = self.rows + [{**self.rows[0], "sentence_id": f"{self.pid}:S{n:04d}", "seq": n, "passage_id": f"{self.pid}:{n:04d}",
                             "section": "results", "subsection": None, "text": t, "end": len(t)} for n, t in enumerate(texts, 7)]
        db.write_jsonl(self.folder / "sentences.jsonl", rows)
        db.load_paper(self.con, self.pid)
        return [{"sentence_id": r["sentence_id"], "reason": "background"} for r in self.rows]

    def test_a_paper_level_meaning_failure_on_the_last_attempt_stores_nothing(self):
        skipped = self.add_results("Survival increased to 45% in the treated group.")
        submission = self.submission(GOOD)  # one result unit with no species: EV-17 at paper level
        submission["units"] = [self.result_unit("Survival increased to 45% in the treated group.", "S0007")]
        submission["skipped"] = skipped
        result = evidence.submit(self.con, self.pid, submission, max_attempts=1)
        self.assertEqual([(e["code"], e["unit_index"]) for e in result["errors"]], [("EV-17", 0)])
        self.assertFalse(list(db.read_jsonl(self.folder / "evidence.jsonl")))  # no unit stored under a failing paper

    def test_a_share_clause_is_measured_again_after_its_units_are_dropped(self):
        submission = self.submission(GOOD)
        submission["units"] = [self.result_unit("Survival increased in the treated group with Trehalose.", "S0007", species="not applicable"),
                               self.result_unit("Survival increased to 45% in the second group.", "S0008")]  # 1st: EV-19 drops it
        submission["skipped"] = self.add_results("Survival increased in the treated group.", "Survival increased to 45% in the second group.")
        with patch.dict(standard._params()["EV-17"], max_empty_species_share=0.5):  # 1 of 2 empty before, 1 of 1 after
            errors = evidence.validate(self.con, self.pid, submission, gate=True)[0]["errors"]
        self.assertIn(("EV-17", 0), [(e["code"], e["unit_index"]) for e in errors])

    def test_a_share_error_from_the_first_pass_is_withdrawn_when_the_dropped_unit_caused_it(self):
        submission = self.submission(GOOD)
        submission["units"] = [self.result_unit("Survival increased in the treated group with Trehalose.", "S0007"),  # no species, EV-19 drops it
                               self.result_unit("Survival increased to 45% in the second group.", "S0008", species="mouse")]
        submission["skipped"] = self.add_results("Survival increased in the treated group.", "Survival increased to 45% in the second group.")
        with patch.dict(standard._params()["EV-17"], max_empty_species_share=0.4):  # 1 of 2 empty before, 0 of 1 after
            result = evidence.submit(self.con, self.pid, submission, max_attempts=1)
        self.assertEqual([(e["code"], e["unit_index"]) for e in result["errors"]], [("EV-19", 1)])
        self.assertEqual(result["accepted_units"], 1)

    def test_finish_tells_the_new_draft_numbers_of_the_units_that_stay(self):
        self.assertTrue(evidence.add_units(self.con, self.pid, [self.unit(ADDED), self.unit(GOOD)])["results"][0]["kept"])
        evidence.skip_sentences(self.con, self.pid, [{"sentence_id": s, "reason": "background"} for s in OTHERS])
        result = evidence.finish(self.con, self.pid, self.fields())
        self.assertEqual((result["removed_from_draft"], result["renumbered"]), ([1], {2: 1}))

    def test_only_a_new_submission_takes_the_species_from_methods(self):  # CT.c
        extra = [("methods", "Animals", "Female mice were superovulated."),
                 ("results", None, "Survival increased to 45% in the treated group.")]
        rows = self.rows + [{**self.rows[0], "sentence_id": f"{self.pid}:S{n:04d}", "seq": n, "passage_id": f"{self.pid}:{n:04d}",
                             "section": section, "subsection": sub, "text": text, "end": len(text)}
                            for n, (section, sub, text) in enumerate(extra, 7)]
        db.write_jsonl(self.folder / "sentences.jsonl", rows)
        db.load_paper(self.con, self.pid)
        submission = self.submission(GOOD)
        submission["units"].append({"unit_type": "result", "statement": "Survival increased to 45% in the treated group.",
                                    "sentence_ids": [f"{self.pid}:S0008"], "hedging": "none",
                                    "outcome": {"measure": "survival", "values": ["45%"]}, "terms": {"concepts": ["Survival"]}})
        new = evidence.validate(self.con, self.pid, submission, gate=True)[1][-1]
        self.assertEqual((new["model"]["species"], new["filled_by"]["species"]), ("mouse", {"by": "rule", "source": "paper:methods"}))
        old = evidence.validate(self.con, self.pid, submission)[1][-1]  # recheck-analysis: stored units are never refilled
        self.assertFalse((old.get("model") or {}).get("species"))

    def test_a_unit_rejected_at_finish_leaves_the_draft(self):
        self.assertTrue(evidence.add_units(self.con, self.pid, [self.unit(ADDED)])["results"][0]["kept"])  # V15 only warns here
        evidence.skip_sentences(self.con, self.pid, [{"sentence_id": s, "reason": "background"} for s in OTHERS])
        self.assertNotIn("S0003", evidence.draft_status(self.con, self.pid)["next_uncovered"])
        result = evidence.finish(self.con, self.pid, self.fields())
        self.assertEqual((result["status"], result["removed_from_draft"]), ("needs_fix", [1]))
        after = evidence.draft_status(self.con, self.pid)
        self.assertEqual(after["draft_units"], 0)
        self.assertIn("S0003", after["next_uncovered"])

    def test_an_accepted_analysis_is_never_re_gated(self):
        with patch.object(evidence, "SUBMIT_GATE", ()):  # accepted before v1.11: only the V15 flag
            self.assertEqual(evidence.submit(self.con, self.pid, self.submission(ADDED))["status"], "done")
        self.con.commit()
        stored = list(db.read_jsonl(self.folder / "evidence.jsonl"))
        self.assertEqual(evidence.submit(self.con, self.pid, self.submission(ADDED))["errors"][0]["code"], "accepted_final")
        result = evidence.recheck(self.con, self.pid)  # the researcher's recheck applies the validator, not the v1.11 gate
        self.assertEqual((result["status"], result["rejected_units"]), ("done", 0), result["errors"])
        self.assertEqual([u["statement"] for u in db.read_jsonl(self.folder / "evidence.jsonl")], [u["statement"] for u in stored])


class FigureGateTests(unittest.TestCase):
    def test_a_reading_carrying_source_text_is_not_stored(self):
        with conform_profile._figure_world() as (pid, _):
            with self.assertRaisesRegex(ValueError, "FG-05"):
                figure_reading.submit(pid, "F1", conform_profile._good_reading(caption="Figure 1. Cells."), "test")
            self.assertIsNone(figure_reading.load(pid, "F1"))
            self.assertTrue(figure_reading.submit(pid, "F1", conform_profile._good_reading(), "test")["ok"])  # the fix round


if __name__ == "__main__":
    unittest.main()


class MeaningClauseCoverageTests(unittest.TestCase):
    # CT.1 "—" row (the command blocks itself, code, probe, safety), the "not found" thresholds (d) and the answer-time clauses
    NO_ITEM = set("""IN-01 IN-02 IN-03 IN-08 IN-09 IN-10 CHR-02 CHR-09 CH-11 CH-12 CH-13 VN-01 VN-04 VN-05 VN-07 VN-10
        RT-01 RT-02 RT-05 RT-06 RT-07 RT-10 RT-12 AN-01 AN-02 AN-03 AN-04 AN-06 AN-07 AN-08 AN-10 AN-11 AN-12 AN-13 AN-14
        AN-15 AN-17 AN-18 AN-20 NW-02 NW-03 NW-05 NW-06 NW-09 NW-10 NW-11 NW-12 RQ-03 RQ-04 RQ-05 RQ-07
        SF-01 SF-02 SF-03 SF-04 SF-05 SF-06 SF-07""".split())

    def test_every_checked_meaning_fail_clause_is_gated_flagged_or_listed_as_no_item(self):
        from kbsys import flags
        loose = [i for i, c in standard.clauses().items() if c.get("severity") == "meaning" and c.get("level") == "fail"
                 and c.get("enforced_by") and i not in quality.SPLIT_GATE and i not in evidence.SUBMIT_GATE
                 and not flags.flagged(i) and i not in self.NO_ITEM]
        self.assertEqual(loose, [], "a new meaning/fail clause needs a gate, a flag, or a NO_ITEM entry (CT.1)")
