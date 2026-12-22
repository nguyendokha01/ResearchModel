---
name: brainstorm
description: "Q&A and brainstorming with the researcher's own library - research-friend answers (by default the BS layout: short bullets grouped by the question's parts + confidence label, an analysis per bullet, the AI's brainstorm labelled as not evidence, what was not found; the older AN-21 forms when asked), quotes on a local HTML page, a full session notebook so the reasoning survives a chat switch, the four-step rule for \"sai rồi\", small per-project memory. Use when the researcher asks a research question, says \"brainstorm\", \"động não\", \"hỏi đáp\", \"tìm trong kho\", \"sai rồi\", or resumes a topic (\"tiếp tục chủ đề ...\")."
---

# Brainstorm (correct first, then the thread, then tokens)

Evidence rules: AGENTS.md rules 1-4 (only the vault is evidence; quotes are copied by code). Clauses: AN-15, AN-17,
AN-19, AN-20, AN-21, NW-10, NW-11. Priority (researcher 2026-11-04): (1) correct and evidenced, never invented;
(2) keep the reasoning and discussion thread; (3) only then save tokens. Tokens are cut only where they are waste:
repeated quotes, whole reads of raw dumps and scratch files, PubMed dumps in the chat, writing work in a Q&A chat.
Reading the paper text the reasoning needs is never capped. How to write the answer: `config/answer_protocol.md`
(returned by `get_answer_rules`); this skill only says how to run the loop.

## Calls: always the bridge, never your own wrapper, never a full payload in the chat
`.venv/Scripts/python.exe scripts/kb.py tool NAME --args - <<'EOF'` + JSON + `EOF` (PYTHONIOENCODING=utf-8).
It prints at most ~4 KB; the full JSON is in `runtime/brainstorm/last_NAME.json`: read only the part you need (raw
dumps and scratch files by range; paper text the argument needs in full).

## Loop (default, short: researcher 2026-12-07, step BS; target <= 5 min, search + read <= 3)
0. `get_answer_rules {"vault": V}` once per chat; Read `runtime/brainstorm/last_get_answer_rules.json` once (protocol +
   memory). Resuming a topic in a new chat: Read the whole notebook `runtime/brainstorm/<V>/notebooks/<session>.md`
   first, show a short summary of what was agreed and what is open, never the old answer again (protocol §3).
1. Locate (code, no model): `ask_prepare {"question": Q, "queries": [...], "vault": V, "index": true}` with 1-4 English
   queries you wrote yourself (use the memory's search words); page with `offset` when `has_more`.
2. Read: pick the items that answer every part of the question (often 3-6; more when it needs more, this is not a cap)
   and fetch them in full with `ask_prepare` + `"numbers"`; `get_context` when the argument needs the paragraph or
   section. Cite as evidence only items fetched in full (A12). Drop an off-topic item with a one-line reason.
3. Answer: write the BS JSON once, exactly as protocol §2 "How to write it" says (short bullets by group, confidence +
   reason, analysis per bullet, brainstorm, missing; fields and roles: clause AN-21, `grep -n "id: AN-21"
   config/standard.yaml`; this skill does not repeat them). `ask_check` with the same question/queries/view. A refused
   field comes back as an error: fix and resubmit. Fix struck sentences once; a sentence struck again stays struck.
4. Show: the check reply's `markdown` word for word (checked rows, [#n], no quotes), then 1-3 next questions; send the
   page `html_path` (SendUserFile [html_path], display "render" in the desktop app, else `html_url`; no page -> report
   `html_error`). Never retype quotes (they are on the page).

Only when the researcher asks: a multi-round session (`neural_prepare {"vault": V, "question": Q in English, "session":
"new" | ID, "index": true}`, then `open_session` numbers and `neural_check`; a new session when one stops at
`max_rounds`, link written in the notebook; `list_sessions` to resume one), the older AN-21 short or long form, a wide
fan-out (ONE sub-agent `Agent(subagent_type: "general-purpose", model: "sonnet")`, brief "run these kb.py tool / PubMed
searches; return <= 30 lines `n | paper | page | why relevant` and the queries that found nothing; never answer the
question"; its output never enters this chat) or PubMed.
Notebook (protocol §3): `runtime/brainstorm/<V>/notebooks/<session>.md`, written with your file tool only at a stop point
or before a chat switch, with the contents protocol §3 lists; never shortened, never cited, never saved to the vault.

5. Learn (AN-20): `remember {"vault": V, "scope": "topic", "by": "ai", "text": ...}` for search lessons (words that
   found or did not find, a dated "not found"); `"scope": "profile", "by": "researcher"` only for what the researcher said
   about themselves, their experiment or how they want answers. Say in one line what you remembered. A remembered
   "not found" is searched again before use. Memory is context, shown only with the label it carries
   (`label_researcher` / `label_ai`), never evidence, never in Parts 1-2. A full file is refused: tell the researcher to tidy it (they edit the file; you never rewrite lines).
6. Save only when the researcher says "lưu" or "chốt" (`save_discussion`, protocol §5).

## "Sai rồi" (AN-19, protocol §4)
Follow the four steps of protocol §4; never apologise and switch. Run the check on the reply once, fix once, then stop:
no extra rework rounds.

## Keep the thread, drop the waste
- One topic per chat. At about AN-21 `params.chat_switch_offer_turns` turns or when the topic changes, update the
  notebook and offer: "Mở chat mới và gõ: tiếp tục chủ đề <topic> (phiên <id>)". The researcher decides.
- Writing work (docx, pptx, rewriting a text) goes to its own chat (skill `writing-review` where installed); never re-read slide images.
- Nothing over ~4 KB of raw output goes into the chat: payloads, prompts, item lists, PubMed metadata.

## Never
- Store anything about the researcher outside `runtime/brainstorm/` (no ~/.claude files, no auto-memory, no app memory).
- Present memory, the notebook, AI knowledge or "not found in this vault" as a literature fact ("không tìm thấy trong
  kho hiện tại").
