"""Offline extraction preflight. A clean scan is not proof of perfect PDF recognition."""
import itertools
import sqlite3
import unicodedata

from . import config, db, extract, tier1

# CT v1.11 split gate of a NEW extraction (metadata.tier1.standard_version): the conform checks of these meaning clauses
# (rules in config/standard.yaml; standard.blocks says which block). CHR-05 has no check yet (enforced_by G3).
SPLIT_GATE = ("IN-05", "CHR-01", "CHR-06", "CHR-07", "CHR-08", "CH-03", "CH-06", "CH-07", "CH-09")


def suspicious_characters(text):
    return sorted({c for c in text if c == '\ufffd' or unicodedata.category(c) in {'Co', 'Cs'}
                   or (unicodedata.category(c) == 'Cc' and c not in '\n\r\t')})


def inspect(paper_id, scan_fonts=True, con=None):
    folder = db.paper_dir(paper_id)
    meta = db.read_json(folder / 'metadata.json')
    if not meta:
        raise ValueError(f'Unknown paper: {paper_id}')
    blockers, warnings = [], []
    count = 0
    for row in db.read_jsonl(folder / 'sentences.jsonl'):
        count += 1
        chars = suspicious_characters(row.get('text', ''))
        if chars:
            blockers.append({'code': 'text_encoding', 'sentence_id': row['sentence_id'],
                             'source': row.get('source', 'main'), 'page': row.get('page'),
                             'characters': [f'U+{ord(c):04X}' for c in chars]})
    if not count:
        blockers.append({'code': 'no_sentences'})
    else:  # SX.3 gate: no page text, printed figure/table caption or symbol lost (CH-12, CH-13, CHR-09; 20 shown per code)
        from . import conform, conform_chunk  # here: conform_chunk -> selftest -> evidence imports this module
        paper = conform.Paper(paper_id, folder)
        for code, check in (('text_lost', conform_chunk.page_text_is_in_sentences),
                            ('caption_without_object', conform_chunk.printed_labels_have_objects),
                            ('symbols_lost', conform_chunk.symbols_are_kept)):
            blockers.extend({'code': code, 'detail': detail} for detail in itertools.islice(check(paper), 20))
        if (meta.get('tier1') or {}).get('standard_version'):  # an old split is never re-gated
            blockers.extend(_split_gate(paper, con))
    if meta.get('text_quality') in ('no_text', 'needs_ocr'):
        blockers.append({'code': 'no_readable_text'})
    sources = [('main', tier1.main_pdf(meta))]
    sources.extend((s['supp_id'], tier1._supplement_path(meta, s)) for s in meta.get('supplements', [])
                   if s.get('kind') == 'pdf')
    for source, path in sources:
        if path is None:
            warnings.append({'code': 'source_unavailable', 'source': source})
        elif scan_fonts:
            try:
                unmapped = extract.scan_unmapped_advent_glyphs(path)
            except Exception as error:
                blockers.append({'code': 'font_scan_failed', 'source': source, 'detail': str(error)})
            else:
                if unmapped:
                    blockers.append({'code': 'unverified_font', 'source': source, 'fonts': unmapped})
    # A readable article can still contain an unreadable scanned page. Report each
    # attempt, including supplements; overall mean text volume cannot clear it.
    page_sources = [('main', folder / 'pages.jsonl')]
    page_sources.extend((supp['supp_id'], folder / 'supplements' / supp['supp_id'].rsplit(':', 1)[-1] / 'pages.jsonl')
                        for supp in meta.get('supplements', []) if supp.get('kind') == 'pdf')
    for source, pages_path in page_sources:
        for page in db.read_jsonl(pages_path):
            attempt = page.get('ocr_attempt') or {}
            status = attempt.get('status')
            if status and status != 'used':
                blockers.append({'code': 'ocr_' + status, 'source': source, 'page': page.get('page'),
                                 'embedded_chars': attempt.get('embedded_chars'),
                                 **({'detail': attempt['detail']} if attempt.get('detail') else {})})
    for table in db.read_jsonl(folder / 'tables.jsonl'):
        if table.get('quality') != 'ok':
            warnings.append({'code': 'table_layout_uncertain', 'object_id': table['table_id'],
                             'page': table.get('page'), 'crop': table.get('crop')})
    for page in meta.get('ocr_pages', []):
        warnings.append({'code': 'ocr_used', 'source': page.get('source', 'main'), 'page': page.get('page'),
                         'low_confidence_lines': page.get('low_confidence_lines', 0)})
        if page.get('low_confidence_lines', 0):
            blockers.append({'code': 'ocr_low_confidence', 'source': page.get('source', 'main'), 'page': page.get('page')})
    return {'paper_id': paper_id, 'sentences': count, 'ready_for_analysis': not blockers,
            'blockers': blockers, 'warnings': warnings,
            'scope': 'Known encoding/font/OCR checks, the no-loss checks CH-12, CH-13, CHR-09 (page text, printed '
                     'figure/table captions, symbols) and, for a split made under standard v1.11, the meaning clauses of '
                     'SPLIT_GATE; uncertain tables require source verification.'}


def _split_gate(paper, con=None):
    """One blocker {code: clause id, detail} per violation (at most 20 per clause) of each SPLIT_GATE clause that blocks,
    from its conform check run on this paper alone. Store checks read the caller's connection, else a read-only one."""
    from . import conform, conform_chunk, conform_intake, standard  # noqa: F401  importing the two registers their checks
    own = None
    if con is None:
        own = con = sqlite3.connect(f"{config.DB_PATH.as_uri()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
    try:
        store, out = conform.Store(con, paper_ids=[paper.id], vaults=[]), []
        for clause in filter(standard.blocks, SPLIT_GATE):
            scope, check, _ = conform.CHECKS[clause]
            found = check(paper) if scope == 'paper' else check(store) if scope == 'store' else check()
            out += [{'code': clause, 'detail': str(detail)} for detail in itertools.islice(found, 20)]
        return out
    finally:
        if own is not None:
            own.close()
