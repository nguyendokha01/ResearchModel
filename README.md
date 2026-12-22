# Biomedical Knowledge System

A local, evidence-first knowledge base for biomedical papers. PDF → sentence-level full text with IDs → evidence units
proposed by any AI and **checked by code** (verbatim quotes are copied by code, never typed by the AI) → Obsidian vaults
per research topic, a local search page with checked AI answers, a knowledge graph, concept/node notes that keep
contradictions side by side, and an MCP server so any AI app can do the analysis work.

- Windows, Python 3.11+ (3.13 tested). Built for a biomedical researcher who is not a programmer; 8 GB RAM, 1 000-5 000 papers.
- Runs only on the local machine: the web page binds `127.0.0.1`; the MCP process runs on stdio, started by an AI app on demand.
- Code checks do not certify scientific interpretation. Only the researcher accepts science.

## Quick start

Double-click (details in `HUONG_DAN.md`, in Vietnamese):

| File | Purpose |
|---|---|
| `1 - Mo trang chinh.bat` | first run installs itself (needs **Python 3.11+**; **Obsidian** is recommended for reading and writing notes, the software runs without it; creates `.venv`, installs `requirements.txt`); then the local web page: Library (import, analyse), Search, Neural (vault notes), Graph |
| `2 - Ket noi AI (MCP).bat` | connect Claude Desktop / Codex / Gemini CLI / Cursor to the knowledge base |

Command line, from the root:
`.venv\Scripts\python.exe scripts\kb.py <command>` (`-h` lists commands). Unit tests:
`.venv\Scripts\python.exe -m unittest discover -s tests -t .`.

## Layout

Five groups. For daily use you only need group 1.

```
1. DAILY USE
   1 - Mo trang chinh.bat         double-click: the local web page
   2 - Ket noi AI (MCP).bat       double-click: connect an AI app
   HUONG_DAN.md                   user guide (Vietnamese)
   vaults/                        Obsidian notes: vaults/<topic>/; your own notes are in Mine/            - not in git
   output/                        generated answer pages and reports                                      - not in git

2. CODE
   scripts/                       kb.py (commands), web.py (web page), kbsys/ (the library; module map: docs/ARCHITECTURE.md)
   tests/                         unit tests (offline, synthetic data, temporary stores)
   config/                        settings and rules: ai.yaml, standard.yaml, synonyms.yaml ... (secrets.yaml is git-ignored)
   tools/                         small helpers: backup and check around live changes, web reader, web clipper template
   requirements.txt               Python packages

3. BUILDING THE PROJECT (rules and design)
   AGENTS.md                      the rules every AI session follows (CLAUDE.md, where present, only points to it)
   docs/                          ARCHITECTURE (design), CONTRACTS (formats), AGENT_TOOLS (commands), AI_ANALYSIS_GUIDE, STANDARD
   .claude/                       skills for Claude sessions
   CHANGELOG.md                   version history (Vietnamese)

4. RESEARCH DATA (change it only through the software)
   sources/                       inbox/ (new files), active/ (original PDFs, never changed), archive/    - not in git
   knowledge_store/               machine data: papers/<id>/ (truth), library.db, vectors, caches         - not in git
   review/                        items waiting for a human decision                                      - not in git
   projects/                      vault_registry.json: the list of research vaults (not in a shared copy)

5. OLD AND TEMPORARY (not needed to use or change the software)
   runtime/                       logs, backups, measurements; runtime/retired/ = finished work           - not in git
```

Git excludes the folders marked "not in git": back up `sources/`, `knowledge_store/`, `vaults/`, `review/` separately.

## Where to read next

| You are | Read |
|---|---|
| the researcher | `HUONG_DAN.md` |
| an AI querying or analysing papers | `AGENTS.md` (rules), `docs/AGENT_TOOLS.md`, `docs/AI_ANALYSIS_GUIDE.md` |
| changing code or data formats | `docs/ARCHITECTURE.md` -> `docs/CONTRACTS.md` (single source of truth for formats, IDs, validator codes, MCP tools) |
