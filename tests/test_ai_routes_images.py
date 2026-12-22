import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kbsys import analysis_transport, answer, config, mcp_server


class ImageRequestTests(unittest.TestCase):
    def _call(self, provider):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "c.png"
            img.write_bytes(b"\x89PNG-bytes")
            seen = {}

            def post(name, req, timeout):
                seen["body"] = json.loads(req.data.decode("utf-8"))
                seen["url"] = req.full_url
                return {"choices": [{"message": {"content": "{}"}}], "usage": {}}

            conf = {"base_url": "http://x/v1", "model": "m", "json_mode": False}
            settings = {"provider": provider, provider: conf, "timeout_seconds": 5}
            with patch.object(answer, "_post_json", post):
                text, _usage = analysis_transport.call(settings, "sys", "user", [img])
        self.assertEqual(text, "{}")
        self.assertTrue(seen["url"].endswith("/chat/completions"))
        parts = seen["body"]["messages"][1]["content"]
        self.assertEqual(parts[0], {"type": "text", "text": "user"})
        self.assertTrue(parts[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_openrouter_image(self):
        self._call("openrouter")

    def test_ollama_image(self):
        self._call("ollama")

    def test_command_cli_gets_the_image_as_a_file_in_its_working_folder(self):
        """NP.4: `claude -p` takes no image bytes on stdin; the crop is copied into the CLI's empty working
        folder and the prompt names it, so figure reading runs through the `command` provider."""
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "crop.png"
            img.write_bytes(b"\x89PNG-bytes")
            cli = Path(tmp) / "cli.py"
            cli.write_text("import json, os, sys\nprompt = sys.stdin.read()\n"
                           "print(json.dumps({'files': sorted(os.listdir('.')), 'tail': prompt[-300:],"
                           " 'bytes': open('image1.png', 'rb').read().hex()}))\n", encoding="utf-8")
            settings = {"provider": "command", "command": {"run": [sys.executable, str(cli)], "model": ""},
                        "timeout_seconds": 60}
            with patch.object(analysis_transport, "FILE_READING_CLIS", {Path(sys.executable).stem.lower()}):
                text, _usage = analysis_transport.call(settings, "sys", "user", [img])
        seen = json.loads(text)
        self.assertEqual((seen["files"], seen["bytes"]), (["image1.png"], b"\x89PNG-bytes".hex()))
        self.assertIn("image1.png", seen["tail"])
        self.assertIn("Reply with the JSON only.", seen["tail"])

    def test_command_cli_not_known_to_open_files_is_refused_for_images(self):
        """Review NP.4: a CLI that cannot open a file named in the prompt (`ollama run`) ignores the crop and
        may read the figure from the caption alone; only CLIs known to open image files get images."""
        self.assertEqual(analysis_transport.FILE_READING_CLIS, {"claude"})
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "crop.png"
            img.write_bytes(b"\x89PNG-bytes")
            for run in (["ollama", "run", "qwen3"], [sys.executable, "-c", "print('{}')"]):
                settings = {"provider": "command", "command": {"run": run}, "timeout_seconds": 60}
                with patch.object(answer, "_run_cli") as cli, \
                        self.assertRaisesRegex(analysis_transport.ImageInputUnsupported, "cannot open image files"):
                    analysis_transport.call(settings, "sys", "user", [img])
                cli.assert_not_called()
            with patch.object(answer, "_run_cli") as cli:   # no image: any CLI still answers text tasks
                cli.return_value.returncode, cli.return_value.stdout = 0, "{}"
                self.assertEqual(analysis_transport.call(
                    {"provider": "command", "command": {"run": [sys.executable]}, "timeout_seconds": 60},
                    "sys", "user")[0], "{}")

    def test_still_rejected_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "c.png"
            img.write_bytes(b"x")
            with self.assertRaises(analysis_transport.ImageInputUnsupported):
                analysis_transport.call({"provider": "deepseek"}, "s", "u", [img])


class RouteTests(unittest.TestCase):
    def _settings(self, yaml_text, task):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "ai.yaml").write_text(yaml_text, encoding="utf-8")
            with patch.object(config, "CONFIG_DIR", Path(tmp)):
                return answer.settings(task)["provider"]

    def test_fallback_and_own_route(self):
        yaml_text = "ai:\n  provider: none\n  tasks:\n    analysis: gemini\n"
        self.assertEqual(self._settings(yaml_text, "figure_reading"), "gemini")
        self.assertEqual(self._settings(yaml_text, "node_card"), "gemini")
        own = yaml_text + "    figure_reading: ollama\n"
        self.assertEqual(self._settings(own, "figure_reading"), "ollama")
        self.assertEqual(self._settings(own, "node_card"), "gemini")

    def test_task_route_may_carry_its_own_command_line(self):
        """NP.4: a task route dict passes every key to its provider block, so `command` can run another
        model for one task (the V13 verifier differs from the analyst)."""
        yaml_text = ("ai:\n  provider: command\n  command:\n    run: [claude, -p, --model, opus]\n    model: opus\n"
                     "  tasks:\n    crosscheck: {provider: command, model: sonnet, run: [claude, -p, --model, sonnet]}\n")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "ai.yaml").write_text(yaml_text, encoding="utf-8")
            with patch.object(config, "CONFIG_DIR", Path(tmp)):
                cross, analysis = answer.settings("crosscheck"), answer.settings("analysis")
        self.assertEqual(cross["command"], {"run": ["claude", "-p", "--model", "sonnet"], "model": "sonnet"})
        self.assertEqual(analysis["command"], {"run": ["claude", "-p", "--model", "opus"], "model": "opus"})

    COMMAND_YAML = ("ai:\n  provider: command\n  command:\n    run: [claude, -p, --model, opus]\n    model: opus\n"
                    "  tasks:\n    analysis: command\n"
                    "    node_card: {provider: command, run: [claude, -p]}\n"
                    "    enrichment: {provider: command, model: opus, run: [claude, -p, --model=haiku]}\n"
                    "    crosscheck: {provider: command, run: [claude, -p]}\n")

    def test_command_label_is_the_model_run_asks_for(self):
        """Review NP.4: a task route with `run` and no `model` kept the shared block's `opus` label, so the
        analyst and the V13 verifier id named a model that did not run. The label is the `--model` inside
        `run`; without one it is the neutral default."""
        from kbsys import crosscheck, figure_reading, node_cards
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "ai.yaml").write_text(self.COMMAND_YAML, encoding="utf-8")
            with patch.object(config, "CONFIG_DIR", Path(tmp)), patch.object(answer.shutil, "which", return_value="claude"):
                labels = {task: answer.model_of(answer.settings(task))
                          for task in ("analysis", "node_card", "enrichment", "crosscheck", "figure_reading")}
                verifier_id = crosscheck.verifier()[1]
                card_analyst = node_cards._analyst(answer.settings("node_card"))
                figure_analyst = figure_reading._analyst(answer.settings("figure_reading"))
                status = answer.provider_status(answer.settings("node_card"))
        self.assertEqual(labels, {"analysis": "opus", "node_card": "", "enrichment": "haiku", "crosscheck": "",
                                  "figure_reading": "opus"})
        self.assertEqual((verifier_id, card_analyst, figure_analyst), ("command:default", "command/default", "command/opus"))
        self.assertEqual(status.get("model"), "")

    def test_command_line_model_cannot_relabel_the_command_run(self):
        """Review NP.4: `--model` changed the recorded name but not `run`; for `command` it is refused unless it
        names the model `run` already asks for."""
        from kbsys import analysis_runner
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "ai.yaml").write_text(self.COMMAND_YAML, encoding="utf-8")
            with patch.object(config, "CONFIG_DIR", Path(tmp)):
                for override in (lambda m: analysis_transport.provider_settings(model=m, task="figure_reading"),
                                 lambda m: analysis_runner.override_settings(answer.settings("analysis"), model=m)):
                    with self.assertRaisesRegex(ValueError, "--model inside command.run"):
                        override("sonnet")
                    self.assertEqual(answer.model_of(override("opus")), "opus")
                with self.assertRaisesRegex(ValueError, "--model inside command.run"):
                    analysis_transport.provider_settings(model="opus", task="node_card")   # its run has no --model
                self.assertEqual(answer.model_of(analysis_transport.provider_settings(
                    provider="codex_cli", model="gpt-x", task="node_card")), "gpt-x")   # other providers unchanged

    def test_every_recorded_command_label_is_the_model_run_asks_for(self):
        """Review NP.4: the enrichment provenance, the synthesis state and the ai-check dedupe read the hand
        `model:` label of the command block directly; a route `run` with another `--model` was recorded wrong
        (and two CLIs with no `--model` shared one ai-check call)."""
        import json as _json
        from unittest.mock import MagicMock
        from kbsys import concept_notes, db, relations
        yaml_text = ("ai:\n  provider: command\n  command:\n    run: [claude, -p, --model, opus]\n    model: opus\n"
                     "  tasks:\n    enrichment: {provider: command, model: opus, run: [claude, -p, --model=haiku]}\n"
                     "    synthesis: {provider: command, model: opus, run: [claude, -p, --model, haiku]}\n"
                     "    answer: {provider: command, run: [gemini, -p]}\n    crosscheck: {provider: command, run: [claude, -p]}\n")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "ai.yaml").write_text(yaml_text, encoding="utf-8")
            paper = Path(tmp) / "paper"
            paper.mkdir()
            unit = {"unit_id": "p:E1", "unit_type": "result", "status": "ok", "outcome": {"direction": "increase"},
                    "quote": "q", "statement": "s", "sentence_ids": ["p:S1"]}
            db.write_jsonl(paper / "evidence.jsonl", [unit])
            reply = _json.dumps({"intervention": {"agent": "Xyz"}, "model": {}, "evidence_sentence_ids": ["p:S1"]})
            sentences = ({"p:S1": {"sentence_id": "p:S1", "text": "Xyz"}}, [{"sentence_id": "p:S1", "text": "Xyz"}])
            with patch.object(config, "CONFIG_DIR", Path(tmp)), patch.object(answer.shutil, "which", return_value="x"), \
                    patch.object(db, "paper_dir", return_value=paper), patch.object(db, "reload_paper"), \
                    patch.object(relations, "_read_sentences", return_value=sentences), \
                    patch.object(relations, "FIELDS", {"intervention": ("agent",), "model": ()}), \
                    patch.object(answer, "_chat", return_value=(reply, {})):
                relations.enrich(MagicMock(), "p")
                state = concept_notes._synthesis({"name": "n"}, [{"unit_id": "u"}])[3]
                checked = {r["task"]: r["call"] for r in answer.ai_check(call=True)
                           if r["task"] in ("answer", "crosscheck")}
            stored = next(db.read_jsonl(paper / "evidence.jsonl"))
        self.assertEqual(stored["field_provenance"]["intervention"]["agent"]["model"], "haiku")
        self.assertEqual(state["model"], "haiku")
        self.assertEqual(len(checked), 2)

    def test_np4_switch_leaves_concept_note_synthesis_on_its_old_route(self):
        """Review NP.4: with ai.provider `command` and no synthesis route, `kb.py ingest`/`concept-notes` would call
        the AI for every pending synthesis of the vault (1388 frozen U7 nodes) and the new provider label in the
        pending synthesis state rewrites all those notes on the next `steps connect`/`notes`."""
        self.assertIn(answer.settings("analysis")["provider"], ("command", "mcp_agent"))  # the shared copy ships mcp_agent
        self.assertEqual(answer.settings("synthesis")["provider"], "mcp_agent")


class McpFigureToolTests(unittest.TestCase):
    def test_tools_registered(self):
        names = {t["name"] for t in mcp_server.TOOLS}
        self.assertTrue({"get_figure_task", "submit_figure_reading", "list_pending_figures"} <= names)

    def test_image_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "c.png"
            img.write_bytes(b"abc")
            block = mcp_server._image_content(str(img))[0]
            self.assertEqual((block["type"], block["mimeType"]), ("image", "image/png"))
            self.assertEqual(mcp_server._image_content(str(img), limit=1), [])
            self.assertEqual(mcp_server._image_content(None), [])


if __name__ == "__main__":
    unittest.main()
