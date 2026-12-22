"""CT v1.11 display flags (plan NP, CT cluster b; scripts/kbsys/flags.py): a meaning failure on an old accepted item shows
its clause id and one English line next to the item (paper note, node note, answer); data and human text are never
rewritten; a shown flag makes `kb.py conform` count the violation as REPORTED, an unshown one stays FAIL; a form clause
never gets a flag."""
import hashlib
import unittest
from unittest.mock import patch

from kbsys import answer, concept_notes, config, conform, crosscheck, db, evidence, flags, notes, standard

from . import test_core
from .standard import cases_evidence as cases

ADDED = "The example protocol used 5 mg of Trehalose for 2 hours."  # EV-19: 'Trehalose' is in no cited sentence
LINE = "⚑ EV-19: 'Trehalose' is not in the cited sentences"
OTHERS = ("S0001", "S0002", "S0004", "S0005", "S0006")


class PaperFlagTests(unittest.TestCase):
    """One paper with an old accepted unit that fails EV-19 (accepted before the v1.11 submit gate)."""
    tearDown = test_core.Demo3Tests.tearDown

    def setUp(self):
        test_core.Demo3Tests.setUp(self)
        self.meta = {**db.read_json(self.folder / "metadata.json"), "note_name": "Test example 2026"}
        db.write_json(self.folder / "metadata.json", self.meta)
        submission = {"paper_id": self.pid, "analyst": "test", "classification": "CORE", "classification_reason": "In scope.",
                      "evidence_type": "primary_research",
                      "units": [{"unit_type": "method_detail", "statement": ADDED, "sentence_ids": [f"{self.pid}:S0003"],
                                 "hedging": "none", "terms": {"methods": ["example protocol"]}}],
                      "skipped": [{"sentence_id": s, "reason": "background"} for s in OTHERS]}
        with patch.object(evidence, "SUBMIT_GATE", ()):
            self.assertEqual(evidence.submit(self.con, self.pid, submission)["status"], "done")
        self.con.commit()
        self.note = config.vault_dir("one") / "Papers" / "Test example 2026.md"
        self.unit = next(db.read_jsonl(self.folder / "evidence.jsonl"))

    def write_note(self):
        notes.write_paper_note(self.meta, "one", con=self.con)
        return self.note.read_text(encoding="utf-8")

    def ev19(self):
        row = next(r for r in conform.run(self.con, stage="EV", paper=self.pid)["clauses"] if r["id"] == "EV-19")
        return row["status"], row["reported"]

    def test_a_shown_flag_turns_fail_into_reported(self):
        self.note.unlink(missing_ok=True)
        self.assertEqual(self.ev19(), ("FAIL", 0))  # no note yet: nothing is shown
        text = self.write_note()
        self.assertIn(f"{notes.unit_line(self.unit)}\n> {LINE}\n", text)  # right under the unit's row
        self.assertEqual(self.ev19(), ("REPORTED", 1))

    def test_a_flag_not_under_its_unit_stays_fail(self):
        text = self.write_note().replace(f"> {LINE}\n", "")
        self.note.write_text(text + f"\n> {LINE}\n", encoding="utf-8")  # the same words elsewhere in the note
        self.assertEqual(self.ev19(), ("FAIL", 0))

    def test_the_flagged_data_and_the_human_text_stay_byte_identical(self):
        def snapshot():
            return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(self.folder.rglob("*")) if p.is_file()}
        text = self.write_note()
        mine = "My own reading of this paper.\n"
        self.note.write_text(text.replace(notes.AUTO_END, notes.AUTO_END + "\n\n" + mine, 1), encoding="utf-8")
        data = snapshot()
        text = self.write_note()
        self.assertEqual(snapshot(), data)
        self.assertIn(notes.AUTO_END + "\n\n" + mine, text)
        self.assertEqual(text.count(LINE), 1)  # inside kb:auto only

    def test_an_answer_shows_the_same_line_under_a_unit_it_uses(self):
        self.write_note()
        hit = {"kind": "unit", "id": self.unit["unit_id"], "paper_id": self.pid, "unit_type": "method_detail",
               "statement": ADDED, "text": self.unit["quote"], "sentence_ids": self.unit["sentence_ids"],
               "sections": ["methods"], "pages": [1], "review_paper": False}
        self.assertIn(f"WARNING: {LINE}", answer._item_block(1, hit, {}))
        self.assertIn(LINE.replace("'", "&#x27;"), answer.render_html({"evidence": [{"item": 1, "quote": "q"}]}, [hit], "Q?"))
        self.assertNotIn("WARNING", answer._item_block(1, {**hit, "kind": "sentence"}, {}))

    def test_an_answer_for_one_vault_never_shows_another_vaults_note_lines(self):
        self.write_note()  # vault "one" has the note; "two" has none
        hit = {"kind": "unit", "paper_id": self.pid, "unit_type": "method_detail", "statement": ADDED}
        self.assertEqual(flags.unit_lines(hit, "one"), [LINE])
        self.assertEqual(flags.unit_lines(hit, "two"), [])


class FlagRuleTests(unittest.TestCase):
    def test_a_form_clause_never_gets_a_flag(self):
        fn = lambda target: ["x"]
        for cid, clause in standard.clauses().items():
            if clause["severity"] == "form":
                self.assertFalse(flags.flagged(cid), cid)
                self.assertIs(flags.reporting(cid, fn, None), fn)
        self.assertTrue(flags.flagged("EV-19") and flags.flagged("CH-07") and not flags.flagged("CH-12"))
        items = flags.paper_items(cases.plus(1, 1, statement="Survival increased to 91% in treated mouse embryos."))
        self.assertIn(("p:E0006", "EV-02"), {(key, cid) for key, cid, _ in items})
        self.assertTrue(all(standard.clauses()[cid]["severity"] == "meaning" for _, cid, _ in items))

    def test_a_kept_unit_still_uses_its_sentences(self):
        """EV-09: a stored unit the validator now rejects keeps S0001 used; its own clause (EV-02) reports it."""
        units = cases.good_units()
        units[0]["statement"] = "Survival increased to 91% in treated mouse embryos (P < 0.05) compared with controls."
        paper = cases.paper(units)
        self.assertEqual(conform.violations("EV-09", paper), [])
        self.assertTrue(any(v.startswith("p:E0001: V2 rejected") for v in conform.violations("EV-02", paper)))
        self.assertEqual(conform.violations("EV-09", cases.paper(cases.good_units()[1:])),
                         ["S0001: must-cover sentence neither cited nor skipped with a reason"])

    def test_each_unit_not_yet_cross_checked_is_a_violation(self):
        """EV-14 (the selftest V13 rows): an eligible unit without a current result, a V13 flag without a current result."""
        report = {"version": 1, "model": crosscheck.MODEL, "eligible_types": sorted(crosscheck.ELIGIBLE), "results": {}}
        units = cases.good_units()
        eligible = [u["unit_id"] for u in units if u["unit_type"] in crosscheck.ELIGIBLE]
        self.assertEqual(conform.violations("EV-14", conform.Paper("p", units=units, v13=report)),
                         [f"{u}: not yet cross-checked (V13)" for u in eligible])
        units[0]["flags"] = [{"code": "V13", "message": "partly"}]
        self.assertEqual(conform.violations("EV-14", conform.Paper("p", units=units, v13=None)),
                         ["p:E0001: prior V13 flag retained pending a current matching result"])

    def test_the_capper_never_drops_a_flagged_row(self):
        rows = [f"> **[Background]** Row {n} {'x' * 200}\n> > quote {n}\n" for n in range(10)]
        rows[-1] = rows[-1].replace("\n> > quote", "\n> ⚑ EV-06: hedged\n> > quote")
        block = notes.AUTO_START + "\n> [!note]- Background (10)\n" + "".join(rows) + notes.AUTO_END
        capped = notes.cap_auto_block(block, 1200, "paper")
        self.assertLessEqual(len(capped.encode()), 1200)
        self.assertIn("Row 9", capped)
        self.assertEqual(flags.after(capped, rows[-1].split("\n")[0]), ["⚑ EV-06: hedged"])
        self.assertNotIn("Row 8", capped)  # an unflagged row went instead

    def test_a_flag_counts_only_right_under_its_anchor(self):
        text = "> **[Result]** A\n> ⚑ EV-03: x\n> > quote\n> **[Result]** B\n> > quote\n⚑ EV-03: y\n"
        self.assertEqual(flags.after(text, "> **[Result]** A"), ["⚑ EV-03: x"])
        self.assertEqual(flags.after(text, "> **[Result]** B"), [])


class NodeFlagTests(unittest.TestCase):
    tearDown = test_core.Demo3Tests.tearDown

    def setUp(self):
        test_core.Demo3Tests.setUp(self)
        self.record = {"concept_id": "local:sam", "name": "SAM", "type": "concept"}
        db.write_json(config.STORE / "node_cards" / "one" / "local_sam.json",
                      {"status": "accepted", "card": {"concept_id": "local:sam", "fields": {"definition": {"text": "SAM is X."}}}})
        self.store = conform.Store(self.con, concepts=[self.record], vaults=[conform.Vault("one", config.vault_dir("one"))])

    def test_node_and_card_flags_are_reported_when_the_node_note_shows_them(self):
        found = ["pa: 7 sentences use 'SAMe', node local:sam links 5"]
        card = ["one/local_sam: hedge_dropped definition: A cited source is hedged; the statement must retain a hedge"]
        self.assertFalse(any(isinstance(v, conform.Reported) for v in flags._mark_store("ND-02", self.store, found)))
        path = concept_notes.note_path("one", self.record)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(flags.callout([f"⚑ ND-02: {found[0]}"]))
                        + "\n- SAM is X. (ref)\n  ⚑ NC-02: hedge_dropped definition: A cited source is hedged; the statement must retain a hedge\n",
                        encoding="utf-8")
        self.assertIsInstance(flags._mark_store("ND-02", self.store, found)[0], conform.Reported)
        self.assertIsInstance(flags._mark_store("NC-02", self.store, card)[0], conform.Reported)

    def test_a_card_flag_sits_under_its_statement(self):
        ref = {"paper_id": self.pid, "sentence_id": f"{self.pid}:S0001", "page": 1, "text": "SAM may be X."}
        profile = {"flags": {"statements": {"SAM is X.": ["⚑ NC-02: hedge_dropped definition: x"]}}}
        lines = concept_notes._render_card_statement({"text": "SAM is X.", "sentence_ids": [ref["sentence_id"]]}, profile, [ref])
        self.assertTrue(lines[0].startswith("- ") and "SAM is X." in lines[0])
        self.assertEqual(lines[1], "  ⚑ NC-02: hedge_dropped definition: x")
        self.assertEqual(flags._english("NC-02", "A7 definition: bỏ mất từ chỉ sự không chắc chắn"),
                         "A7 definition: " + standard.clauses()["NC-02"]["fail"])  # OD-11: English in notes


if __name__ == "__main__":
    unittest.main()
