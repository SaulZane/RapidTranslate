from types import SimpleNamespace

import pytest

from ocr_layout import flow, join_lines, link_columns, wrap
from translation_client import TranslationClient, retry_delay, translate_all


def test_breaks_and_real_compounds():
    assert join_lines(['Decem- ', 'ber pro-', 'posed a four-', 'hour-long, well‐', 'known ﬁlm.']) == (
        'December proposed a four-hour-long, well-known film.')
    assert join_lines(['non\u00ad', 'sense UK-', 'hosted 18-', 'year-old']) == 'nonsense UK-hosted 18-year-old'


def test_native_space_uses_neighbour_geometry():
    pytest.importorskip('numpy')
    from ocr_runner import native_text
    chars = [{'c': c, 'bbox': [x, 0, x + width, 10]} for c, x, width in
             [('ﬁ', 0, 5), (' ', 3, 2), ('r', 5, 3), ('e', 8, 4), (' ', 12, 2), ('i', 14, 2), ('s', 16, 3)]]
    text = native_text([dict(size=10, chars=chars[:3]), dict(size=10, chars=chars[3:])])
    assert join_lines([text]) == 'fire is'


def test_ocr_fragments_and_ragged_indents():
    pytest.importorskip('numpy')
    import ocr_runner as r
    def box(x, y, w, h):
        return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
    boxes = [box(0, 0, 23, 7.56), box(25, 1, 12, 5.4), box(39, .7, 33, 6),
             box(0, 6, 40, 6), box(5, 11, 58, 6), box(0, 16, 72, 6)]
    lines = r.to_lines(boxes, ['meetings', 'with', 'White House', 'employees.', 'Another', 'paragraph.'], 1)
    assert [[t for _, t in b] for b in r.to_blocks(lines)] == [
        ['meetings with White House', 'employees.'], ['Another', 'paragraph.']]


def column(x, y, *lines, width=72):
    return dict(size=5, rect=[x, y, x + width, y + len(lines) * 5 + 1],
                lines=[([x, y + i * 5, x + width, y + i * 5 + 6], text) for i, text in enumerate(lines)])


def test_turn_notice_and_caption_do_not_steal_the_next_article():
    blocks = [column(10, 350, 'The path used by', 'runners and cy-'),
              column(20, 360, 'SEE PARK ON AS', width=62),
              column(88, 330, 'clists are elsewhere.'),
              column(88, 470, 'But they had', 'to maximize their'),
              column(166, 300, '▲ Photo caption', 'from a different article'),
              column(166, 400, 'chances of survival.', width=43)]
    assert link_columns(blocks) == [[0], [1], [2], [3, 5], [4]]


def test_refine_ambiguous_page_number_not_by_guessing():
    pytest.importorskip('numpy')
    import ocr_runner as r
    result = SimpleNamespace(boxes=[[[0, 0], [65, 0], [65, 6], [0, 6]]],
                             txts=['SEE FLORIDA ON AS'], scores=[.98])
    with r.fitz.open() as doc:
        page = doc.new_page()
        for reading, expected in [('SEE FLORIDA ON A8', 'A8'), ('SEE OTHER ON A8', 'AS')]:
            def ocr(image, use_det):
                assert not use_det
                return SimpleNamespace(txts=[reading], scores=[.97])
            assert r.refine_lines(page, ocr, result, 1)[0][1] == 'SEE FLORIDA ON ' + expected


def test_chinese_flow_and_long_identifier_stay_inside_column():
    font = pytest.importorskip('pymupdf').Font('china-s')
    text = '报纸文章很长，不能吞字。' + 'ExtraLongIdentifier' * 3
    parts = flow(text, [column(10, 10, 'first'), column(88, 10, 'second')], font)
    lines = wrap(text, font, 8, 40)
    assert ''.join(parts) == ''.join(lines) == text
    assert all(font.text_length(line, fontsize=8) <= 40 for line in lines)
    assert not any(line.startswith('，') for line in lines)


def test_failed_batch_never_retranslates_accepted_half(monkeypatch):
    client = TranslationClient('test', workers=4, on_log=lambda _: None)
    calls = []
    def request(groups):
        calls.append(groups)
        if ['bad'] in groups:
            raise ValueError('bad')
        return [['译' + g[0]] for g in groups]
    monkeypatch.setattr(client, '_request', request)
    monkeypatch.setattr(client, 'alive', lambda: True)
    groups = [['first'], ['second'], ['third'], ['bad']]
    assert client.translate(groups) == [['译first'], ['译second'], ['译third'], ['bad']]
    assert sum(['first'] in call for call in calls) == 2
    assert client.progress.skipped == 1 and not client.progress.pending


def test_retry_after_and_sequential_context(monkeypatch):
    assert retry_delay({'Retry-After': '8'}, 1) == 8
    assert retry_delay({'Retry-After': 'invalid'}, 2) == 2
    client = TranslationClient('test', workers=8, on_log=lambda _: None)
    client.template = 'fiction'
    calls = []
    def answer(batch):
        calls.append(batch)
        return batch
    monkeypatch.setattr(client, 'translate', answer)
    batches = [[[str(n)]] for n in range(40)]
    assert translate_all(client, batches) == calls == batches


def test_unchanged_native_block_keeps_original_font(tmp_path):
    f = pytest.importorskip('pymupdf')
    from ocr_layout import typeset
    with f.open() as doc:
        page = doc.new_page()
        page.insert_text((10, 15), 'Original', fontname='cour', fontsize=5)
        page.insert_text((10, 35), 'Change', fontsize=5)
        doc.save(tmp_path / 'in.pdf')
    blocks = [column(10, 10, 'Original'), column(10, 30, 'Change')]
    for block in blocks:
        block.update(color=[0, 0, 0], free_below=0)
    client = SimpleNamespace(translate=lambda groups: [['Original'], ['译文']])
    output = typeset(tmp_path / 'in.pdf', [dict(index=0, native=True, blocks=blocks)], client,
                     None, tmp_path / 'out.pdf', lambda _: None)
    with f.open(output) as doc:
        assert '译文' in doc[0].get_text() and 'Change' not in doc[0].get_text()
        assert any(s['font'] == 'Courier' and s['text'] == 'Original' for b in doc[0].get_text('dict')['blocks']
                   for line in b['lines'] for s in line['spans'])


def test_spaced_dash_is_not_a_word_break():
    assert join_lines(['said the war -', 'the end']) == 'said the war - the end'
    assert link_columns([column(10, 50, 'said the war -'), column(88, 10, 'the end')]) == [[0], [1]]


def test_uninterrupted_photo_gap_but_not_across_caption():
    before = column(10, 50, 'They discussed', 'the situation in')
    after = column(10, 150, 'the city.')
    assert link_columns([before, after]) == [[0, 1]]
    assert link_columns([before, column(10, 140, '▲ Photo caption'), after]) == [[0], [1], [2]]


def test_reading_order_handles_coordinate_jitter():
    from ocr_layout import reading_order
    blocks = [column(35.9, 40, 'Second.'), column(36.1, 10, 'First.'), column(113, 10, 'Third.')]
    assert list(reading_order(blocks, [[0], [1], [2]])) == [1, 0, 2]


def test_loose_leading_vs_short_last_line_before_subhead():
    pytest.importorskip('numpy')
    from ocr_runner import fitz, to_blocks
    # Washington Post p. 2: short line before a subheading, not just loose leading.
    lines = [(fitz.Rect(243, 589, 313, 595), 'A sentence.'),
             (fitz.Rect(243, 598, 313, 604), 'Another sentence.'),
             (fitz.Rect(243, 607, 274, 613), 'replace them.'),
             (fitz.Rect(243, 616, 298, 622), 'Invest in buy-it-for-life')]
    assert [len(block) for block in to_blocks(lines)] == [3, 1]


def test_long_token_keeps_space_and_tiny_box_has_scale_floor():
    from ocr_layout import fit_scale
    font = SimpleNamespace(text_length=lambda text, fontsize: len(text) * fontsize)
    assert wrap('abcdefg xy', font, 1, 5) == ['abcde', 'fg xy']
    assert wrap('abcdefghij xy', font, 1, 5) == ['abcde', 'fghij', 'xy']
    tiny = dict(column(0, 0, 'label', width=10), free_below=-5.99)
    assert fit_scale(tiny, '很长的标签', font) == .35


def test_batch_outage_probes_before_splitting(monkeypatch):
    client = TranslationClient('test', on_log=lambda _: None)
    client.RECOVERY_WAITS = ()
    calls = []

    def offline(groups, probe=False):
        calls.append((len(groups), probe))
        raise RuntimeError('offline')

    monkeypatch.setattr(client, '_request', offline)
    groups = [[str(i)] for i in range(20)]
    assert client.translate(groups) == groups
    assert calls == [(20, False), (1, True)]
    assert client.progress.failed and not client.progress.pending


def test_malformed_xml_does_not_trigger_outage_probe(monkeypatch):
    import io
    client = TranslationClient('test', on_log=lambda _: None)
    client.RECOVERY_WAITS = ()
    monkeypatch.setattr('urllib.request.urlopen', lambda *a, **k: io.BytesIO(
        b'{"choices":[{"message":{"content":"bad xml"}}]}'))
    assert client.translate([['original']]) == [['original']]
    assert client.calls == 2 and not client.progress.failed
    assert client._alive_at > 0


def test_repeated_gateway_timeout_checks_health_before_further_splits(monkeypatch):
    import urllib.error
    client = TranslationClient('test', attempts=1, on_log=lambda _: None)
    client.RECOVERY_WAITS = ()
    calls = []

    def timeout(request, timeout):
        calls.append(request.data.count(b'<p id='))
        raise urllib.error.HTTPError(request.full_url, 504, 'timeout', {}, None)

    monkeypatch.setattr('urllib.request.urlopen', timeout)
    groups = [[str(i)] for i in range(20)]
    assert client.translate(groups) == groups
    assert calls == [20, 10, 1, 1] and client.progress.failed
