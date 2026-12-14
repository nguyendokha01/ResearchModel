"""NP.2 round 2, paper B task/guide/server lines (runtime/np/np3/opus_check.md, measures.md): one class per finding."""
import json
import unittest
from unittest.mock import patch

from . import test_core as core
from . import test_node_cards as cards
from kbsys import config, mcp_server


class NodeCardTaskFieldForms(unittest.TestCase):
    """B, thẻ node: full_name / chem_roles / concentrations_seen left empty, and no row form for concentration_rows and
    statements_map (cards.md "unclear")."""
    for _n in ("setUp", "tearDown", "task", "_sentence", "_write_paper"):  # the fixture of NodeCardTests, without its tests
        locals()[_n] = cards.NodeCardTests.__dict__[_n]

    def test_reply_schema_states_each_structured_field_form_and_the_fill_rule(self):
        description = self.task()["reply_schema"]["properties"]["fields"]["description"]
        for field in ("full_name", "chem_roles", "concentrations_seen", "subclass_fields"):
            self.assertIn(field, description)
        self.assertIn("{value, unit, sentence_ids}", description)    # concentration_rows
        self.assertIn("{<subclass name>: statement}", description)   # statements_map
        self.assertIn("Fill a structured field whenever a cited sentence", description)
        self.assertIn("only when no cited sentence gives it", description)


class GuideStatesV15AndRenumbering(unittest.TestCase):
    """B, hướng dẫn: V15 missing from the V1-V12 table; remove_units renumbers the draft and the guide did not say so."""

    def test_served_guide_has_a_v15_row_and_the_renumbering_sentence(self):
        guide = config.analyst_prompt()
        self.assertTrue(any(line.startswith("| V15 |") for line in guide.splitlines()))
        self.assertIn("renumbered", guide)
        self.assertIn("draft_status", guide[guide.index("renumbered"):][:300])


class McpWarnsWhenItRunsOldCode(unittest.TestCase):
    """B, MCP: the server of a session kept code 6 commits old; add_units checks ran on it without any notice."""
    setUp = core.Demo3Tests.setUp
    tearDown = core.Demo3Tests.tearDown

    def call(self):
        return mcp_server.handle(self.con, config.load(), {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                           "params": {"name": "list_pending_papers", "arguments": {}}})

    def test_changed_code_adds_a_second_text_item_and_keeps_the_first_unchanged(self):
        with patch.object(mcp_server, "START_CODE", {}):
            content = self.call()["result"]["content"]
        self.assertEqual(len(content), 2)
        self.assertIn("older code", content[1]["text"])
        self.assertIn(".py", content[1]["text"])               # names the newest changed file
        json.loads(content[0]["text"])                         # the JSON text item stays parseable

    def test_unchanged_code_adds_no_item(self):
        with patch.object(mcp_server, "START_CODE", mcp_server._code_stamp()):
            self.assertEqual(len(self.call()["result"]["content"]), 1)

if __name__ == "__main__":
    unittest.main()
