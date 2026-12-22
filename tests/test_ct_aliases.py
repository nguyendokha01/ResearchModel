"""CT.c (plan NP, CT cluster c): ND-02 paper aliases behind ND-02 `paper_aliases`, EV-19 registry aliases, and
`concepts.dry_run` (what link-concepts would merge or drop, written nowhere)."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kbsys import concepts, db, evidence, standard

KEY = concepts._key
ON = {"paper_aliases": True, "drop_reagent_fragments": True}


class LooseExpansionTests(unittest.TestCase):
    DEFS = [("IVF", "in vitro fertilization"), ("IVF", "in vitro fertilized"),
            ("CPA", "cryoprotective agent"), ("CPA", "cyclophosphamide")]
    KNOWN = {KEY(t) for pair in DEFS for t in pair}

    def test_word_endings_agree_only_with_paper_aliases(self):
        self.assertNotIn((KEY("IVF"), KEY("in vitro fertilization")), concepts.abbreviation_pairs(self.KNOWN, False, self.DEFS))
        loose = concepts.abbreviation_pairs(self.KNOWN, True, self.DEFS)
        self.assertIn((KEY("IVF"), KEY("in vitro fertilization")), loose)
        self.assertFalse([p for p in loose if p[0] == KEY("CPA")])  # two meanings stay apart

    def test_an_acronym_with_a_closing_small_letter_is_not_the_english_word(self):
        with patch.dict(standard._params()["ND-02"], paper_aliases=True):
            self.assertTrue(concepts._case_sensitive("SAMe"))
        self.assertIsNone(concepts._regex("SAMe", True).search("on the same day"))
        self.assertTrue(concepts._regex("SAMe", True).search("the donor SAMe was added"))


class ReviewFixCtTests(unittest.TestCase):
    def test_closing_small_letter_acronyms_stay_as_they_were_with_the_switch_off(self):
        for name in ("RNAi", "PBMCs"):
            self.assertFalse(concepts._case_sensitive(name))

    def test_reagent_host_of_an_antibody_leaves_no_species(self):
        from kbsys import evidence_fill
        self.assertEqual(evidence_fill._species("Cells were stained with goat anti-mouse Alexa Fluor 488 secondary."), set())
        self.assertEqual(evidence_fill._species("Donkey anti-rabbit Cy3 was applied to human cells."), {"human"})

    def test_missing_reagent_phrases_is_an_error(self):
        import importlib
        from kbsys import presentation
        self.addCleanup(importlib.reload, presentation)
        with patch.object(presentation.config, "_read_yaml", return_value={}), self.assertRaises(RuntimeError):
            importlib.reload(presentation)


class StoreWorld(unittest.TestCase):
    """A temp store: concepts.jsonl, structure.json definitions, an in-memory library with terms and sentences."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.con = sqlite3.connect(":memory:")
        self.con.row_factory = sqlite3.Row
        self.con.execute("CREATE TABLE paper_terms (term_type TEXT, term TEXT)")
        self.con.execute("CREATE TABLE sentences (text TEXT, section TEXT)")
        patches = (patch.object(concepts.config, "STORE", self.root), patch.object(concepts.config, "PAPERS_DIR", self.root / "papers"),
                   patch.object(concepts.config, "load", return_value={"synonyms": [], "concept_parents": {}}),
                   patch.object(concepts.mesh, "available", return_value=False))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def world(self, terms, sentences, definitions):
        self.con.executemany("INSERT INTO paper_terms VALUES (?, ?)", terms)
        self.con.executemany("INSERT INTO sentences VALUES (?, 'results')", [(t,) for t in sentences])
        for n, defs in enumerate(definitions):
            db.write_json(self.root / "papers" / f"p{n}" / "structure.json",
                          {"abbreviations": [{"short": s, "definitions": [{"text": t}]} for s, t in defs]})
        old = concepts.build_registry(self.con, {"paper_aliases": False, "drop_reagent_fragments": False})
        db.write_jsonl(self.root / "concepts.jsonl", old.records)
        return old


class PaperAliasTests(StoreWorld):
    def test_the_paper_spellings_of_a_merged_pair_become_variants_only_when_on(self):
        old = self.world([("molecules", "SAM-e"), ("molecules", "S-adenosylmethionine")], [],
                         [[("SAMe", "s-adenosyl methionine")]])
        node = lambda reg: reg.lookup("SAMe")
        self.assertIs(node(old), old.lookup("S-adenosylmethionine"))  # one node already (the keys merge)
        self.assertNotIn("SAMe", node(old)["synonyms"])
        new = concepts.build_registry(self.con, ON)
        self.assertTrue({"SAMe", "s-adenosyl methionine"} <= set(node(new)["synonyms"]), node(new))


class DryRunTests(StoreWorld):
    def test_lists_merges_and_drops_and_writes_nothing(self):
        self.world([("methods", "IVF"), ("methods", "In vitro fertilization"), ("species", "Horse"), ("molecules", "Horse serum")],
                   ["Sections were blocked in 10% horse serum."],
                   [[("IVF", "in vitro fertilization")], [("IVF", "in vitro fertilized")]])
        before = (self.root / "concepts.jsonl").read_bytes()
        got = concepts.dry_run(self.con)
        self.assertEqual(len(got["merged"]), 1, got)
        self.assertIn("(IVF, method)", got["merged"][0])
        self.assertIn("(In vitro fertilization, method)", got["merged"][0])
        self.assertEqual([d.split(" ")[0] for d in got["dropped"]], ["local:horse"])
        self.assertEqual((self.root / "concepts.jsonl").read_bytes(), before)
        off = concepts.dry_run(self.con, {"paper_aliases": False, "drop_reagent_fragments": False})
        self.assertEqual((off["merged"], off["dropped"]), ([], []))  # the rules are what changes it


class EvidenceAliasTests(unittest.TestCase):
    def test_a_name_whose_registry_alias_is_in_the_cited_sentence_is_held(self):
        rows = [{"text": "Glutathione peroxidase activity rose in group A.", "citations": []}]
        added = lambda aliases: evidence.added_entities("GSH-Px activity rose in group A.", rows, {}, set(), set(), (), (), aliases)
        self.assertEqual(added(None), ["GSH", "Px"])
        node = ["GSH-Px", "Glutathione peroxidase"]
        self.assertEqual(added({v.lower(): node for v in node}), [])
        self.assertEqual(added({"gsh-px": ["GSH-Px", "Catalase"]}), ["GSH", "Px"])  # an alias not in the sentence holds nothing


class FoldVariantTests(StoreWorld):
    """CT step 3 (researcher 2026-12-15): ND-03 `fold_variants` joins a possessive 's and the chi square spellings to their plain
    form (config/registry_folds.yaml) in the registry build; the merge key itself is unchanged."""

    def setUp(self):
        super().setUp()
        folds = concepts.config._read_yaml("registry_folds.yaml")
        patcher = patch.object(concepts.config, "load", return_value={"synonyms": [], "concept_parents": {}, "registry_folds": folds})
        patcher.start()
        self.addCleanup(patcher.stop)

    def registries(self, *terms):
        self.con.executemany("INSERT INTO paper_terms VALUES ('methods', ?)", [(t,) for t in terms])
        return concepts.build_registry(self.con, {"fold_variants": False}), concepts.build_registry(self.con, {"fold_variants": True})

    def test_a_possessive_joins_its_plain_form_only_when_on(self):
        off, on = self.registries("Tukey post-hoc test", "Tukey\u2019s post-hoc test", "Tukey's HSD", "Tukey HSD")
        self.assertEqual((len(off.records), len(on.records)), (4, 2))
        self.assertIs(on.lookup("Tukey\u2019s post-hoc test"), on.lookup("Tukey post-hoc test"))
        self.assertIs(on.lookup("Tukey's HSD"), on.lookup("Tukey HSD"))
        self.assertIsNot(on.lookup("Tukey HSD"), on.lookup("Tukey post-hoc test"))
        self.assertIsNot(off.lookup("Tukey's HSD"), off.lookup("Tukey HSD"))

    def test_a_possessive_without_a_plain_form_keeps_its_node_and_id(self):
        off, on = self.registries("Fisher's exact test", "Dunn test")
        self.assertEqual([(r["concept_id"], r["name"]) for r in on.records], [(r["concept_id"], r["name"]) for r in off.records])

    def test_the_key_is_unchanged_so_an_apostrophe_less_spelling_stays_joined(self):
        off, on = self.registries("Student's t-test", "Students t test", "Student t test")
        self.assertEqual((len(off.records), len(on.records)), (2, 1))  # off: Student t test apart; either way no split of the first two
        self.assertEqual(concepts._key("Tukey's test"), concepts._key("Tukeys test"))
        self.assertNotEqual(concepts._key("Tukey's test"), concepts._key("Tukey test"))

    def test_chi_square_spellings_join_one_node_only_when_on(self):
        off, on = self.registries("Chi-squared test", "Chi-square test", "\u03c7\u00b2 test", "\u03c72 test", "\u03c7^2 test")
        self.assertEqual(len(on.records), 1, [r["name"] for r in on.records])
        self.assertEqual(len(off.records), 4)  # the key already joins the chi- spellings, never the Greek ones
        self.assertIs(on.lookup("\u03c7\u00b2 test"), on.lookup("chi squared test"))

    def test_the_default_dry_run_lists_the_possessive_pair_besides_the_acronym_pair(self):
        self.world([("methods", "IVF"), ("methods", "In vitro fertilization"), ("methods", "Tukey post-hoc test"),
                    ("methods", "Tukey\u2019s post-hoc test")], [], [[("IVF", "in vitro fertilization")], [("IVF", "in vitro fertilized")]])
        got = concepts.dry_run(self.con)
        self.assertEqual(len(got["merged"]), 2, got["merged"])
        self.assertTrue(any("Tukey post-hoc test" in m and "Tukey\u2019s post-hoc test" in m for m in got["merged"]), got["merged"])
        self.assertIs(got["rules"]["fold_variants"], True)
        self.assertEqual(concepts.dry_run(self.con, {"paper_aliases": False, "fold_variants": False, "drop_reagent_fragments": False})["merged"], [])


class SharedSynonymTests(StoreWorld):
    """CT step 3 (researcher 2026-12-15): no paper defines GSH-Px, so config/synonyms.yaml joins GSH-Px = GPx = glutathione peroxidase."""

    def registry(self, overrides):
        real = concepts.config._read_yaml
        cfg = {"synonyms": real("synonyms.yaml"), "concept_parents": {}, "registry_folds": real("registry_folds.yaml")}  # the committed config
        self.con.executemany("INSERT INTO paper_terms VALUES ('molecules', ?)", [(t,) for t in ("GSH-Px", "GPx", "Glutathione peroxidase", "GPx4")])
        with patch.object(concepts.config, "load", return_value=cfg):
            concepts._REGISTRY_CACHE.clear()
            return concepts.build_registry(self.con, overrides)

    def test_the_group_waits_for_the_paper_aliases_switch(self):
        off = self.registry({})  # switches off: no merge, so no accepted card is orphaned
        self.assertIsNot(off.lookup("GPx"), off.lookup("GSH-Px"))
        self.assertIsNot(off.lookup("GPx"), off.lookup("glutathione peroxidase"))

    def test_the_three_names_are_one_node_and_ev19_holds_one_by_another(self):
        if True:
            registry = self.registry({"paper_aliases": True})
            node = registry.lookup("GSH-Px")
            self.assertIs(registry.lookup("GPx"), node)
            self.assertIs(registry.lookup("glutathione peroxidase"), node)
            self.assertIsNot(registry.lookup("GPx4"), node)  # an isoform is a child, not a synonym
            aliases = evidence._canonical_terms(None, registry)["_groups"]  # what the submit check passes as ctx.canonical
            held = lambda statement, cited, groups=aliases: evidence.added_entities(statement, [{"text": cited, "citations": []}], {}, set(), set(),
                                                                                    evidence.synonym_groups(), (), groups)
            for statement, cited in (("GSH-Px activity rose in group A.", "Glutathione peroxidase activity rose in group A."),
                                     ("GPx activity rose in group A.", "Glutathione peroxidase activity rose in group A."),
                                     ("Glutathione peroxidase activity rose in group A.", "GSH-Px activity rose in group A.")):
                with self.subTest(statement):
                    self.assertEqual(held(statement, cited), [])
            self.assertTrue(held("GPx4 activity rose in group A.", "Glutathione peroxidase activity rose in group A."))  # an isoform is not held
            self.assertEqual(held("GSH-Px activity rose in group A.", "Glutathione peroxidase activity rose in group A.", None), ["GSH", "Px"])  # control: no aliases


if __name__ == "__main__":
    unittest.main()
