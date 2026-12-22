"""Display flags of standard v1.11 for old accepted items (NP plan CT.1 point 3, step CT cluster b).

A meaning clause that fails on an item shows `⚑ <clause id>: <one English line>` next to that item, as FG-03 shows a
figure warning; the stored data is never rewritten. One path for every clause:

    gather  `paper_items` runs the item clauses' own conform checks on one paper (never a copied rule) and maps each
            violation to its item by the ID it starts with: an evidence unit, a figure or table, else the paper;
            `node_lines` / `card_lines` do the same for the node checks (ND: the node, NC: the card statement);
    show    the note writers print these lines next to the item (paper note, EVD note, node note); an answer repeats
            the paper note's lines under a unit it uses (`unit_lines`);
    report  `kb.py conform` counts a violation as `conform.Reported` when its line is in the rendered note (`reporting`).
"""
import re

from . import config, conform, db, presentation, standard

MARK = "⚑"
# CT.1 table, cluster b: the meaning clauses whose failure sits on an item (a whole stage, or one IN / CHR / CH clause)
STAGES = ("EV", "SP", "FG", "NC", "ND", "RL")
CLAUSES = ("IN-06", "IN-07", "CHR-05", "CHR-08", "CH-03", "CH-06", "CH-07", "CH-09")
# Node checks run while node notes are written. ponytail: only the cheap ones (ND-01 walks every link, over 10 minutes;
# ND-03, ND-07 and NC-03 build probe worlds); a failure of another ND / NC clause has no flag and stays FAIL (strict).
NODE_CLAUSES = ("ND-02", "ND-04")
CARD_CLAUSES = ("NC-01", "NC-02")  # conform_profile._card_checker, run on one card (`Store(cards=...)`)


def flagged(cid):
    clause = standard.clauses().get(cid) or {}
    return clause.get("severity") == "meaning" and (clause.get("stage") in STAGES or cid in CLAUSES)


def _english(cid, text):
    """OD-11: machine text in a note is English; from the first part of the check text in Vietnamese (an answer-checker
    message) on, the clause's own `fail` line is shown instead."""
    from .evidence import VIETNAMESE
    parts = str(text).split(": ")
    for i, part in enumerate(parts):
        if VIETNAMESE.search(part):
            return ": ".join(parts[:i] + [standard.clauses()[cid]["fail"]])
    return str(text)


# ---------------------------------------------------------------- papers: units, figures and tables, the paper

def _item(paper, violation, keys):
    """(item key, text): the unit, figure or table ID the violation starts with (`<paper>:E0012: ...`, `F1: ...`) when
    the paper has that item, else 'paper' (a leading `paper: ` is dropped)."""
    text = str(violation)
    m = re.match(rf"(?:{re.escape(paper.id)}:)?(E\d+|[FT]S?\d+): (.*)", text, re.S)
    if m and f"{paper.id}:{m.group(1)}" in keys:
        return f"{paper.id}:{m.group(1)}", m.group(2)
    return "paper", text[len("paper: "):] if text.startswith("paper: ") else text


def _labels(paper):
    return {r.get("figure_id"): r.get("label") for r in paper.figures} | {r.get("table_id"): r.get("label") for r in paper.tables}


def _run(cid, *args):
    """The violations of one conform check; a crashing check gives none here (conform shows it as ERROR)."""
    try:
        return [v for v in conform.CHECKS[cid][1](*args) or () if not str(v).startswith("probe:")]
    except Exception:
        return []


def paper_items(paper):
    """[(item key, clause id, text)] of the flagged paper checks on one `conform.Paper`."""
    conform.load_checks()
    keys = {u.get("unit_id") for u in paper.units} | set(_labels(paper))
    return [(key, cid, text) for cid, (scope, _, _) in sorted(conform.CHECKS.items()) if scope == "paper" and flagged(cid)
            for key, text in (_item(paper, v, keys) for v in _run(cid, paper))]


def render(paper, key, cid, text):
    """The shown line: `⚑ <clause>: [<figure or table label>: ]<text>`, this paper's IDs as their citation (VN-03), a
    passage ID as its page."""
    if "_pages" not in paper._data:
        paper._data["_pages"] = ({p["passage_id"]: p.get("page") for p in paper.passages},
                                 {s["sentence_id"]: s for s in paper.sentences}, _labels(paper))
    pages, sentences, labels = paper._data["_pages"]
    meta = {**paper.meta, "paper_id": paper.id}
    text = re.sub(rf"\b{re.escape(paper.id)}:\d{{4}}\b", lambda m: f"p. {pages.get(m.group(0), '?')}" if m.group(0) in pages else m.group(0),
                  _english(cid, text))
    label = labels.get(key) if key != "paper" else None
    return f"{MARK} {cid}: " + (f"{label}: " if label else "") + presentation.cite_ids(text, meta, sentences, page_only=True)


_CACHE = {}


def _stored(paper_id):
    """(conform.Paper, paper_items) of one stored paper, computed once while its folder is unchanged."""
    folder = db.paper_dir(paper_id)
    # ponytail: the stamp is the folder's own entries; a change deeper down (a crop file) waits for a new process
    stamp = tuple(sorted((p.name, p.stat().st_mtime_ns) for p in folder.iterdir())) if folder.is_dir() else ()
    if _CACHE.get(str(folder), (None,))[0] != stamp:
        paper = conform.Paper(paper_id, folder)
        _CACHE[str(folder)] = (stamp, paper, paper_items(paper))
    return _CACHE[str(folder)][1:]


def keys(paper_id):
    """The items of a stored paper that have flags."""
    return list(dict.fromkeys(key for key, _, _ in _stored(paper_id)[1]))


def lines(paper_id, key):
    """The shown lines of one item of a stored paper (its IDs are registered for the note's Source IDs callout)."""
    paper, items = _stored(paper_id)
    return list(dict.fromkeys(render(paper, k, cid, text) for k, cid, text in items if k == key))


def callout(lines):
    """The paper's or node's own flags, one callout (nothing when there are none)."""
    return ["> [!warning] Checker flags (standard v1.11)", *(f"> {line}" for line in lines), ""] if lines else []


def after(text, anchor):
    """The flag lines printed right under `anchor` in a note (callout rows `> ⚑ …`), without the `> `."""
    out, at = [], text.find(anchor + "\n")
    while at >= 0:
        for row in text[at + len(anchor) + 1:].split("\n"):
            if not row.startswith(f"> {MARK} "):
                break
            out.append(row[2:])
        at = text.find(anchor + "\n", at + 1)
    return out


def _paper_notes(paper, con):
    if "_notes" not in paper._data:
        name = paper.meta.get("note_name")
        paths = [config.vault_dir(r[0]) / "Papers" / f"{name}.md"
                 for r in con.execute("SELECT vault FROM paper_vaults WHERE paper_id = ?", (paper.id,))] if name else []
        paper._data["_notes"] = [p.read_text(encoding="utf-8") if p.is_file() else "" for p in paths]
    return paper._data["_notes"]


def _mark_paper(cid, paper, found, con):
    from . import notes
    texts = _paper_notes(paper, con)
    units = {u.get("unit_id"): u for u in paper.units}
    keys = set(units) | set(_labels(paper))
    out = []
    for v in found:
        key, text = _item(paper, v, keys)
        line = render(paper, key, cid, text)
        anchor = notes.unit_line(units[key]) if key in units else None
        shown = texts and all(line in (after(t, anchor) if anchor else t) for t in texts)
        out.append(conform.Reported(v) if shown else v)
    return out


# ---------------------------------------------------------------- nodes: ND on the node note, NC next to the card statement

def _node(violation, known):
    """The concept ID an ND violation names (`node local:sam`, or the ID it starts with)."""
    m = re.search(r"\bnode (\S+:[^\s,]+)", str(violation)) or re.match(r"(\S+:\S+?)[ :]", str(violation))
    return m.group(1) if m and m.group(1) in known else None


def node_lines(store):
    """{concept ID: [shown line]} of the NODE_CLAUSES checks on the store."""
    conform.load_checks()
    known, out = {r["concept_id"] for r in store.concepts}, {}
    for cid in NODE_CLAUSES:
        for v in _run(cid, store):
            node = _node(v, known)
            if node:
                out.setdefault(node, []).append(f"{MARK} {cid}: {_english(cid, v)}")
    return out


def card_lines(store, vault, concept_id):
    """{statement text or None: [shown line]} of the CARD_CLAUSES checks on the accepted card of one node in one vault;
    None holds the lines of a problem that is not on a statement with text."""
    from . import node_cards
    path = store.root / "node_cards" / vault / node_cards._safe_card_path(vault, concept_id).name
    stored = db.read_json(path, None) if path.is_file() else None
    if not (isinstance(stored, dict) and stored.get("status") == "accepted" and isinstance(stored.get("card"), dict)):
        return {}
    conform.load_checks()
    one = conform.Store(store.con, store.root, cards=[(vault, path.name, stored)])
    texts = {p: str(s.get("text") or "").strip() for p, s in node_cards._iter_statements(stored["card"].get("fields") or {})}
    out = {}
    for cid in CARD_CLAUSES:
        for v in _run(cid, one):
            rest = str(v).split(": ", 1)[-1]
            m = re.match(r"\S+ (\S+): ", rest)
            out.setdefault(texts.get(m.group(1)) if m else None, []).append(f"{MARK} {cid}: {_english(cid, rest)}")
    return out


def _node_texts(store, record, vaults):
    from . import concept_notes
    paths = [concept_notes.note_path(v, record) for v in vaults]
    return [p.read_text(encoding="utf-8") for p in paths if p.is_file()]


def _mark_store(cid, store, found):
    records = {r["concept_id"]: r for r in store.concepts}
    names = [v.name for v in store.vaults]
    out = []
    for v in found:
        texts, line = [], None
        if cid in NODE_CLAUSES and _node(v, records):
            texts, line = _node_texts(store, records[_node(v, records)], names), f"{MARK} {cid}: {_english(cid, v)}"
        elif cid in CARD_CLAUSES:
            m = re.match(r"([\w-]+)/(\S+?): (.*)", str(v), re.S)
            stored = db.read_json(store.root / "node_cards" / m.group(1) / f"{m.group(2)}.json", None) if m else None
            record = records.get(((stored or {}).get("card") or {}).get("concept_id"))
            if record:
                texts, line = _node_texts(store, record, [m.group(1)]), f"{MARK} {cid}: {_english(cid, m.group(3))}"
        out.append(conform.Reported(v) if texts and all(line in t for t in texts) else v)
    return out


# ---------------------------------------------------------------- conform and answers

def reporting(cid, fn, con):
    """The check `fn` of a flagged clause, with every violation whose line is shown next to its item as
    `conform.Reported` (v1.11 "đã báo"); any other clause's check unchanged."""
    if not flagged(cid):
        return fn

    def run(*args):
        found, target = list(fn(*args) or ()), args[0] if args else None
        if found and isinstance(target, conform.Paper):
            return _mark_paper(cid, target, found, con)
        if found and isinstance(target, conform.Store) and cid in NODE_CLAUSES + CARD_CLAUSES:
            return _mark_store(cid, target, found)
        return found
    return run


_NOTES = {}


def unit_lines(unit, vault=None):
    """The flag lines the paper note shows under an evidence unit (`{paper_id, unit_type, statement}`), from the given
    vault, else the first that has the note; an answer repeats them under an item that uses the unit."""
    from . import notes
    if not unit.get("statement") or not unit.get("unit_type"):
        return []
    name = (db.read_json(db.paper_dir(unit.get("paper_id")) / "metadata.json", {}) or {}).get("note_name")
    folders = [config.vault_dir(vault)] if vault else sorted(p for p in config.VAULTS_DIR.iterdir() if p.is_dir()) if name and config.VAULTS_DIR.is_dir() else ()
    for path in (f / "Papers" / f"{name}.md" for f in folders):
        if path.is_file():
            stamp = path.stat().st_mtime_ns
            if _NOTES.get(str(path), (None,))[0] != stamp:
                _NOTES[str(path)] = (stamp, path.read_text(encoding="utf-8"))
            return after(_NOTES[str(path)][1], notes.unit_line(unit))
    return []
