from types import SimpleNamespace

import pytest

import engine
import ocr_layout as layout
from translation_client import Progress


def column(x, y, *text, width=73, size=5):
    return dict(rect=(x, y, x + width, y + len(text) * size + 1), size=size,
                lines=[((x, y + n * size, x + width, y + (n + 1) * size), t) for n, t in enumerate(text)])


def test_pull_quote_and_column_break_are_not_confused():
    blocks = [column(89, 675, 'A truce began', 'to unravel amid the'),
              column(89, 699, 'A standalone', 'pull quote.', size=7.75),
              column(89, 729, 'broader dispute.'),
              column(89, 735, 'Officials said', 'on Sat-'),
              column(165, 585, 'urday that they', 'were ready.')]
    assert layout.link_columns(blocks) == [[0, 2], [1], [3, 4]]


def test_portrait_with_side_caption_and_credit_do_not_steal_body_text():
    blocks = [column(12, 200, 'They spoke to', 'the police,'),
              column(49, 225, 'Prime Minister', 'and his team.', width=35),
              column(12, 280, 'who confirmed it.'), column(89, 85, 'a new report.'),
              column(160, 285, 'PHOTO/ASSOCIATED PRESS'), column(160, 295, 'said the mayor.')]
    assert layout.link_columns(blocks) == [[0, 2], [1], [3], [4], [5]]


def test_photo_credit_inside_gutter_and_double_byline():
    pytest.importorskip('numpy')
    import ocr_runner as r
    boxes = [[[318, y], [391, y], [391, y + 6], [318, y + 6]] for y in range(10, 40, 5)]
    boxes.append([[279, 9], [314, 9], [314, 14], [279, 14]])
    lines = r.to_lines(boxes, ['the next line'] * 6 + ['ABC, VIA GETTY IMAGES'], 1)
    assert len(lines) == 7
    texts = ['By BILL SMITH', 'and JANE DOE', 'The newspaper', 'reported the news.', 'Continued on Page A8']
    lines = [(r.fitz.Rect(10, 5 * n, 80, 5 * n + 6), t) for n, t in enumerate(texts)]
    assert [len(block) for block in r.to_blocks(lines)] == [2, 2, 1]


def test_turn_notices_use_printed_page_ids_not_model_output():
    blocks = [column(10, 10, 'From Page A1'), column(90, 10, 'Continued on Page A15'),
              column(170, 10, 'PAGES D4-5')]
    client = SimpleNamespace(translate=lambda _: pytest.fail('must not send a page id to the model'))
    plan, = layout.translate_pages([dict(blocks=blocks)], client, lambda _: None, None)
    assert plan[2] == ['上接A1版', '下转A15版', 'D4-5版']
    assert layout.page_note('From Page A1 he walked away.') is None


def test_upside_down_quiz_answer_order_and_pdf_orientation(tmp_path):
    pytest.importorskip('numpy')
    import ocr_runner as r
    boxes = [[[10, y], [180, y], [180, y + 18], [10, y + 18]] for y in [40, 55]]
    found = SimpleNamespace(boxes=boxes, txts=['r ndm s', 'ls ee s'], scores=[.65, .61])
    readings = iter([('bad', .5), ('the answer.', .99), ('bad', .55), ('This is', .98)])

    def recognize(crop, use_det):
        assert not use_det
        text, score = next(readings)
        return SimpleNamespace(txts=[text], scores=[score])

    with r.fitz.open() as doc:
        page = doc.new_page(width=200, height=100)
        data = r.scan_page(page, recognize, found)
        doc.save(tmp_path / 'input.pdf')
    block, = data['blocks']
    assert layout.block_text(block) == 'This is the answer.' and block['rotate'] == 180
    client = SimpleNamespace(translate=lambda _: [['答案。']])
    dest = layout.typeset(tmp_path / 'input.pdf', [data], client, None, tmp_path / 'result.pdf', lambda _: None)
    with r.fitz.open(dest) as doc:
        assert doc[0].get_text('dict')['blocks'][0]['lines'][0]['dir'] == (-1., 0.)


def test_scan_resume_survives_partial_utf8_and_invalidates_changed_input(tmp_path):
    path = tmp_path / 'progress.jsonl'
    source = tmp_path / 'paper.pdf'
    source.write_bytes(b'first pdf')
    key = engine.scan_key(source, '2')
    item = {'index': 0, 'blocks': []}
    progress = Progress(path, {'pages': '2'})
    progress.store_scan(key, item)
    with path.open('ab') as f:
        f.write(b'{"k":"incomplete","v":"\xe4')
    resumed = Progress(path)
    assert not resumed.done and resumed.scans[key][0] == item
    resumed.store('next', ['续译'])
    assert Progress(path).done['next'] == ['续译']
    assert key != engine.scan_key(source, '1')
    source.write_bytes(b'second pdf')
    assert key != engine.scan_key(source, '2')


def test_streamed_ocr_starts_translation_before_last_page(monkeypatch, tmp_path):
    import threading
    fitz = pytest.importorskip('pymupdf')
    source = tmp_path / 'scan.pdf'
    with fitz.open() as pdf:
        pdf.new_page()
        pdf.new_page()
        pdf.save(source)
    started = threading.Event()
    sent = []

    def translate(client, groups):
        sent.extend(groups)
        started.set()
        return [['中文'] for group in groups]

    def ocr(pdf, destination, log, holder, cancel, cached, ready):
        pages = []
        for i in range(2):
            b = dict(column(25, 30, f'Paragraph {i}.'), color=[0, 0, 0], background=[1, 1, 1], free_below=0)
            pages.append(dict(index=i, blocks=[b]))
            ready(pages[-1])
            assert started.wait(3)
        return {'pages': pages}

    monkeypatch.setattr(engine, 'ocr_pdf', ocr)
    monkeypatch.setattr(engine.TranslationClient, 'translate', translate)
    result = engine.translate(source, 'model', '', tmp_path, on_line=lambda _: None, ocr=True)
    assert sent == [['Paragraph 0.'], ['Paragraph 1.']]
    with fitz.open(result) as doc:
        assert all('中文' in p.get_text() for p in doc)
    assert not engine.progress_path(source, tmp_path).exists()


def test_turn_word_requires_both_references_and_rejects_ambiguous_stories():
    font = pytest.importorskip('pymupdf').Font('china-s')
    first = [column(10, 100, 'The origi-'), column(25, 106, 'Continued on Page A10', width=40)]
    last = [column(10, 10, 'A10'), column(25, 140, 'From Page A1', width=40), column(10, 148, 'nal print.')]
    pages = [dict(index=0, blocks=first), dict(index=9, blocks=last)]
    calls = []

    def translate(groups, *, optional=False):
        calls.extend(groups)
        return [['原版印刷品。'] for _ in groups]

    client = SimpleNamespace(translate=translate)
    for duplicate in [False, True]:
        if duplicate:
            last.append(column(110, 150, 'From Page A1'))
        plans = layout.translate_pages(pages, client, lambda _: None, None)
        calls.clear()
        layout.join_turn_words(pages, plans, client, font, lambda _: None, None)
        assert calls == ([] if duplicate else [['The original print.']])


def test_continuation_beats_end_of_column_mailbox_and_caption():
    start = column(10, 800, 'This does not mean', 'going back to the')
    continuation = column(88, 600, 'office is an option.')
    footer = column(88, 800, 'Every week we answer', 'your questions. Send', 'mail to a@example.org.')
    caption = column(88, 700, 'The company recently', 'took over a refinery.', width=62)
    assert layout.link_columns([start, continuation, footer]) == [[0, 1], [2]]
    assert layout.link_columns([start, caption]) == [[0], [1]]


def test_pull_quote_in_next_column_cannot_steal_a_continuation():
    blocks = [column(10, 820, 'He was a senior'), column(88, 240, 'counsel for the group.'),
              column(88, 470, 'The court has until'), column(88, 488, 'A longer quote.', size=7.5),
              column(88, 507, 'the end of the day.')]
    assert layout.link_columns(blocks) == [[0, 1], [2, 4], [3]]


def test_year_and_hyphen_in_adjacent_columns():
    blocks = [column(10, 680, 'They applied in'), column(88, 600, '2018 to join.', width=49),
              column(88, 642, 'The company', 'eventually re-', size=6.5), column(88, 655, 'turned to work.')]
    assert layout.link_columns(blocks) == [[0, 1], [2, 3]]


def test_neighbouring_headlines_have_a_gutter_even_with_large_type():
    pytest.importorskip('numpy')
    import ocr_runner as r
    def box(x, y, w, h):
        return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
    boxes = [box(12, 28, 144, 17), box(163, 28, 300, 20)] + [box(165, y, 72, 6) for y in range(60, 120, 6)]
    lines = r.to_lines(boxes, ['First story', 'Second story'] + ['text'] * 10, 1)
    assert len(lines) == len(boxes)


def test_opinion_drop_cap_returns_to_its_word_and_mask():
    pytest.importorskip('numpy')
    import ocr_runner as r
    cap = column(10, 140, 'L', size=16, width=13)
    body = column(23, 142, 'AST week,', 'I saw a', 'red shirt.', 'It read:')
    blocks = [cap, body]
    r.join_drop_caps(blocks)
    assert blocks == [body] and layout.block_text(body) == 'LAST week, I saw a red shirt. It read:'
    assert body['lines'][-1][0] == cap['rect']


def test_magazine_protects_photo_sign_but_translates_its_caption():
    np = pytest.importorskip('numpy')
    import ocr_runner as r
    sign = column(12, 20, 'STORE')
    sign['background'] = [.5] * 3
    image = np.full((120, 120, 3), 128, np.uint8)
    assert not r.photo_label(sign, image, 1)
    image[::2] = 0
    sign['photo'] = r.photo_label(sign, image, 1)
    calls = []
    client = SimpleNamespace(template='magazine', translate=lambda g: calls.extend(g) or [['图注']])
    plan, = layout.translate_pages([dict(blocks=[sign, column(12, 75, 'The caption.')])], client, print, None)
    assert calls == [['The caption.']] and plan[0] == [[1]]


def test_classifieds_preserve_dense_vehicle_ids_not_distant_headlines():
    blocks = [column(60, y, 'ABCD1234567890123', width=30) for y in range(10, 30, 5)]
    blocks += [column(40, 20, '19 FORD', width=14), column(200, 190, 'SPORTS', width=25),
               column(40, 3, 'Notice of sale')]
    assert list(layout.newspaper_blocks(blocks)) == [5, 6]


def test_article_and_body_sized_pull_quote_split_different_words():
    blocks = [column(10, 370, 'Critics are often per-'), column(88, 105, 'ceived as powerful.'),
              column(88, 220, 'Such author-'), column(88, 240, "'An observation.'"),
              column(88, 262, 'ity was never the point.')]
    assert layout.link_columns(blocks) == [[0, 1], [2, 4], [3]]


def test_adjacent_small_tail_cannot_steal_hyphen_in_next_column():
    blocks = [column(10, 350, 'otherwise impossible to'), column(10, 354, 'get into.', width=24, size=7.75),
              column(14, 363, 'Gatherings are get-', width=65), column(88, 330, 'ting larger.')]
    assert layout.link_columns(blocks) == [[0, 1], [2, 3]]


def test_dense_weather_rows_keep_city_alignment_but_body_stays_translatable():
    blocks = [column(80, 650, '55/ 41 PC', '65/ 42 Sh', '60/ 48 S', width=22) for _ in range(6)]
    blocks += [column(55, 650, 'Boston', 'Chicago', 'Denver', width=22),
               column(20, 10, 'A skating champion'), column(210, 650, 'Rain is expected.')]
    assert list(layout.newspaper_blocks(blocks)) == [7, 8]


def test_dense_page_late_reference_has_priority_and_keeps_digit():
    pytest.importorskip('numpy')
    import ocr_runner as r
    boxes = [[[10, y], [64, y], [64, y + 6], [10, y + 6]] for y in range(10, 270, 10)]
    result = SimpleNamespace(boxes=boxes, txts=['uncertain'] * 25 + ['PAGE Cl'], scores=[.8] * 25 + [.99])
    calls = []
    def recognize(crop, use_det):
        calls.append(True)
        return SimpleNamespace(txts=['PAGE C1'], scores=[.99])
    with r.fitz.open() as doc:
        lines = r.refine_lines(doc.new_page(), recognize, result, 1)
    assert len(calls) <= 24 and lines[-1][1] == 'PAGE C1'


def test_dateline_without_space_and_puzzle_beside_story():
    blocks = [column(8, 10, 'ACROSS 1 Something'), column(8, 60, 'DOWN 1 Else'),
              column(120, 450, 'WASHINGTON—The court', 'gave a deadline of'),
              column(198, 300, 'three weeks.')]
    assert layout.link_columns(blocks) == [[0], [1], [2, 3]]


def test_quoted_title_stays_in_its_own_column():
    blocks = [column(10, 410, 'The match drew fans.', 'In overtime, where'),
              column(88, 195, 'Megan Keller scored', 'the winning goal.'),
              column(88, 210, 'Keller landed on "Saturday', size=6),
              column(88, 217, 'Night Live" alongside', 'her captain.')]
    assert layout.link_columns(blocks) == [[0, 1], [2, 3]]


def test_weather_map_preserves_short_labels_near_temperature_bands_only():
    rows = [column(80, 650, '55/41 PC', '65/42 Sh', '60/48 S', width=22) for _ in range(6)]
    bands = [column(16 * i, 325, f'{i}0s', width=8) for i in range(6)]
    labels = [column(40, 340, '70Sn Diego', width=21), column(80, 328, 'Des Moines 40s', width=27),
              column(230, 325, 'Record highs', width=25), column(10, 340, 'Rain is expected.'),
              column(20, 300, 'Weather Report', size=15, width=100)]
    assert list(layout.newspaper_blocks(rows + bands + labels)) == [14, 15, 16]
    assert len(list(layout.newspaper_blocks(bands + labels))) == 11


def test_map_abbreviations_and_stacked_logo_not_a_heading():
    states = [column(10 * i, 100, t, width=12) for i, t in enumerate('LA. PA. MINN. GA. KY. FLA. VA. ORE.'.split())]
    logo = dict(column(20, 200, 'the', 'Eimes', size=12, width=25), background=[.88] * 3)
    title = column(20, 400, 'New York', size=12, width=50)
    assert list(layout.newspaper_blocks(states + [logo, title])) == [9]
    assert list(layout.newspaper_blocks(states[:1])) == [0]


def test_tinted_newsprint_and_byline_are_not_logos():
    blocks = [dict(column(30, y, 'The article', size=9), background=[.91] * 3) for y in range(80, 140, 10)]
    blocks += [dict(column(20, 5, 'World News', width=67, size=16), background=[.91] * 3),
               dict(column(20, 25, 'Sports', width=36, size=12), background=[.2] * 3),
               dict(column(20, 45, 'By John Smith', width=90, size=16), background=[.5] * 3)]
    assert list(layout.newspaper_blocks(blocks)) == list(range(len(blocks)))
