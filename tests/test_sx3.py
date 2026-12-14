"""SX.3 gate: `steps quality` / `structure` of a new paper wait when text, a figure/table or a formula is lost
(docs/plan/NP-new-paper.md box SX.3; clauses CH-12, CH-13, CHR-09, FG-06)."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kbsys import config, db, pipeline, quality

PID = "paper"
BODY = "Cells were frozen in a closed device and thawed in warm buffer."


class GateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.paths = patch.multiple(config, ROOT=self.root, STORE=self.root / "store",
                                    PAPERS_DIR=self.root / "store/papers", LOGS_DIR=self.root / "logs")
        self.paths.start()
        self.folder = db.paper_dir(PID)
        self.folder.mkdir(parents=True)
        db.write_json(self.folder / "metadata.json", {"paper_id": PID, "title": "Fixture", "source_files": []})
        db.write_jsonl(self.folder / "figures.jsonl", [])
        db.write_jsonl(self.folder / "tables.jsonl", [])

    def tearDown(self):
        self.paths.stop()
        self.temp.cleanup()

    def store(self, page_text, *sentences):
        db.write_jsonl(self.folder / "pages.jsonl", [{"page": 1, "text": page_text}])
        db.write_jsonl(self.folder / "sentences.jsonl", [
            {"sentence_id": f"{PID}:S{n:04d}", "seq": n, "passage_id": f"{PID}:0001", "page": 1, "section": "results",
             "kind": "text", "text": text, "source": "main"} for n, text in enumerate(sentences, 1)])
        return pipeline._quality(quality, PID, self.folder)

    def codes(self, report):
        return {b["code"] for b in report["blockers"]}

    def test_quality_is_done_when_nothing_is_lost(self):
        report = self.store(f"{BODY}\nSurvival was 45 ± 2 % at 37 °C.", BODY, "Survival was 45 ± 2 % at 37 °C.")
        self.assertFalse(report.get("waiting"), report["blockers"])

    def test_quality_waits_when_page_text_is_lost(self):
        report = self.store(f"{BODY}\nMitochondria swelled dramatically after warming.", BODY)
        self.assertTrue(report.get("waiting"))
        self.assertIn("text_lost", self.codes(report))

    def test_quality_waits_when_a_printed_caption_has_no_object(self):
        report = self.store(f"{BODY}\nTable 2. Survival rates by group.", BODY, "Table 2. Survival rates by group.")
        self.assertTrue(report.get("waiting"))
        self.assertIn("caption_without_object", self.codes(report))

    def test_quality_waits_when_a_symbol_is_lost(self):
        report = self.store("Survival was 45 ± 2 % at 37 °C.", "Survival was 45 2 % at 37 °C.")
        self.assertTrue(report.get("waiting"))
        self.assertIn("symbols_lost", self.codes(report))

    def test_structure_waits_when_a_figure_or_formula_has_no_verified_crop(self):
        db.write_jsonl(self.folder / "figures.jsonl", [{"figure_id": f"{PID}:F1", "label": "Figure 1", "page": 1}])
        (self.folder / "crops").mkdir()
        (self.folder / "crops" / "m.png").write_bytes(b"png")
        manifest = {"status": "partial", "cache_hit": False, "bundles": [
            {"object_id": f"{PID}:F1", "kind": "figure", "crop": {"path": None, "sha256": None, "status": "unavailable"}},
            {"object_id": f"{PID}:M1", "kind": "formula", "crop": {"path": "crops/m.png", "sha256": "0" * 64}}]}
        db.write_json(self.folder / "media_manifest.json", manifest)
        with patch("kbsys.structure.build", return_value={}), patch.object(pipeline, "build_media", return_value=manifest):
            result = pipeline._structure_inventory(PID)
        self.assertTrue(result.get("waiting"), result)
        self.assertEqual(len(result["crops_missing"]), 2, result["crops_missing"])

    def test_a_supplement_sentence_does_not_make_up_for_a_symbol_lost_in_the_main_text(self):
        # review SX.3: CHR-09 counted supplement sentences against the main PDF's page text
        db.write_jsonl(self.folder / "pages.jsonl", [{"page": 1, "text": "Survival was 45 ± 2 % at 37 °C."}])
        db.write_jsonl(self.folder / "sentences.jsonl", [
            {"sentence_id": f"{PID}:S0001", "seq": 1, "passage_id": f"{PID}:0001", "page": 1, "section": "results",
             "kind": "text", "text": "Survival was 45 2 % at 37 °C.", "source": "main"},
            {"sentence_id": f"{PID}:S0002", "seq": 2, "passage_id": f"{PID}:0002", "page": 1, "section": "supplementary",
             "kind": "text", "text": "Rates were 3 ± 1 °C.", "source": f"{PID}:SUPP1"}])
        self.assertIn("symbols_lost", self.codes(pipeline._quality(quality, PID, self.folder)))

    def test_a_crop_the_manifest_marks_corrupt_is_no_verified_crop(self):
        # review SX.3: FG-06 passed a fallback crop that media.build stored as corrupt (its SHA-256 is the file's own)
        from kbsys import conform, conform_chunk
        (self.folder / "crops").mkdir()
        (self.folder / "crops" / "f.png").write_bytes(b"not an image")
        sha = hashlib.sha256(b"not an image").hexdigest()
        bundle = {"object_id": f"{PID}:F1", "kind": "figure", "crop": {"path": "crops/f.png", "sha256": sha, "status": "corrupt"}}
        paper = conform.Paper(PID, self.folder, figures=[{"figure_id": f"{PID}:F1", "label": "Figure 1"}], tables=[],
                              manifest={"bundles": [bundle]})
        self.assertEqual(len(list(conform_chunk.objects_have_verified_crops(paper))), 1)
        bundle["crop"]["status"] = "available"
        self.assertEqual(list(conform_chunk.objects_have_verified_crops(paper)), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
