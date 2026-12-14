"""EV-10 / researcher answer A (2026-11-10): a (re)submit keeps the paper's own term spelling, never the registry's canonical
name, so an acronym and its expansion both stay raw paper terms and the registry keeps joining them (G7F W8 lost 6 pairs)."""
import unittest

from kbsys import concepts, db, evidence, structure

from . import test_core


class TermSpellingTests(unittest.TestCase):
    setUp, tearDown = test_core.Demo3Tests.setUp, test_core.Demo3Tests.tearDown  # temp store with one paper
    def submission(self):
        return {"paper_id": self.pid, "analyst": "test", "classification": "CORE", "classification_reason": "In scope.",
                "evidence_type": "primary_research", "topics": ["reactive oxygen species"],
                "units": [{"unit_type": "hypothesis", "statement": "Reactive oxygen species (ROS) may affect the test model.",
                           "sentence_ids": [f"{self.pid}:S0001"], "hedging": "hedged",
                           "terms": {"molecules": ["ROS", "Reactive oxygen species"]}}]}

    def paper_terms(self):
        return {r[0] for r in self.con.execute("SELECT term FROM paper_terms WHERE paper_id = ?", (self.pid,))}

    def test_resubmit_keeps_both_spellings_and_the_acronym_pair(self):
        structure.build(self.pid)  # structure.json abbreviations: ROS = Reactive oxygen species
        meta = db.read_json(self.folder / "metadata.json")
        db.write_json(self.folder / "metadata.json", {**meta, "note_name": "Test example 2026"})
        for round_ in (1, 2):  # the second submit sees a registry that already joins ROS and its expansion
            result = evidence.submit(self.con, self.pid, self.submission())
            self.con.commit()
            self.assertGreater(result["accepted_units"], 0, result["errors"])
            self.assertEqual(result["normalized_terms"], [], round_)
            self.assertTrue({"ROS", "Reactive oxygen species"} <= self.paper_terms(), (round_, self.paper_terms()))
            registry = concepts.build_registry(self.con)
            ros, full = registry.lookup("ROS"), registry.lookup("Reactive oxygen species")
            self.assertEqual(ros["concept_id"], full["concept_id"], round_)  # still one concept

    def test_type_still_follows_the_registry_spelling_does_not(self):
        registry = concepts.Registry([{"concept_id": "c1", "name": "Foo cell", "type": "cell_type", "synonyms": ["foo cells"]}])
        got = concepts.normalize_terms({"concepts": ["foo cells"]}, registry, keep_spelling=True)
        self.assertEqual((got["concepts"], got["cell_types"]), ([], ["Foo cells"]))
        self.assertEqual(concepts.normalize_terms({"concepts": ["foo cells"]}, registry)["cell_types"], ["Foo cell"])  # display
