"""Synthetic scans, native PDF pages and deterministic endpoint responses."""
import io
import json
from threading import Event
from types import SimpleNamespace
import urllib.error

import pymupdf as fitz
import pytest

import ai_review
import engine
import ocr_layout as layout
from translation_client import Progress, TranslationClient


def box(text, x=20, y=20, width=320, size=9):
    rect = [x, y, x + width, y + size + 1]
    return dict(lines=[[rect, text]], size=size, free_below=0, rect=rect, color=[0]*3, background=[1]*3)


def pdf(tmp_path, count):
    path = tmp_path / 'mix.pdf'
    with fitz.open() as doc:
        for i in range(count):
            doc.new_page(width=400+i, height=300)
        doc.save(path)
    return path


def test_48_page_pipeline_overlaps_review_and_translation_once(monkeypatch, tmp_path):
    path = pdf(tmp_path, 48)
    sources = [f'The city opened {i} schools in 2024.' for i in range(24, 72)]
    reviewed, second = Event(), Event()
    sent, logs, calls = [], [], []

    def extract(*args):
        ready = args[6]
        pages = [dict(index=i, blocks=[box(text)], native=bool(i % 2)) for i, text in enumerate(sources)]
        for i, page in enumerate(pages):
            ready(page)
            if i == 0:
                assert reviewed.wait(5), 'review was deferred until the end of OCR'
        return {'pages': pages}

    def translate(client, groups):
        sent.extend(group[0] for group in groups)
        if len(sent) == 2:
            second.set()
        return [['该市于2024年开设了99所学校。'] for _ in groups]

    def check(key, item, model):
        calls.append(item['source'])
        reviewed.set()
        if not second.wait(5):
            return {'action': 'keep'}
        return dict(action='fix', confidence='high', text='该市于2024年开设了24所学校。')

    monkeypatch.setattr(engine, 'ocr_pdf', extract)
    monkeypatch.setattr(TranslationClient, '_request', translate)
    monkeypatch.setattr(ai_review, 'request_review', check)
    review = ai_review.Review('fake', 'demo/translator:free', 1)
    result = engine.translate(path, 'model', '', tmp_path, ocr=True, layout=True, review=review,
                              workers=16, template='magazine', on_line=logs.append)
    assert sent == sources and calls == sources and review.sent == 48
    assert len(review.items) == 48 and '数字' in review.items[-1]['status']
    with fitz.open(result) as doc:
        assert len(doc) == 48
        assert '24所' in doc[0].get_text().replace(' ', '')
        assert '99所' in doc[-1].get_text().replace(' ', '')
    values = [float(line.split()[1]) for line in logs if line.startswith('@@PROGRESS')]
    assert values == sorted(values) and values[-1] == 100


def test_ocr_only_babeldoc_receives_only_native_pages(monkeypatch, tmp_path):
    path = pdf(tmp_path, 5)
    scans = [dict(index=i, blocks=[box('Scanned text.')]) for i in (0, 3, 4)]
    monkeypatch.setattr(engine, 'ocr_pdf', lambda *args: dict(pages=scans))
    monkeypatch.setattr(TranslationClient, '_request', lambda self, groups: [['扫描正文']])

    def babeldoc(source, *args):
        with fitz.open(source) as doc:
            assert [page.rect.width for page in doc] == [401, 402]
            for page in doc:
                page.insert_text((30, 30), 'Native')
            doc.save(tmp_path / 'native.pdf')
        return tmp_path / 'native.pdf'

    monkeypatch.setattr(engine, '_translate_pdf', babeldoc)
    with fitz.open(engine.translate(path, 'model', '', tmp_path, ocr=True)) as doc:
        assert [p.rect.width for p in doc] == list(range(400, 405))
        assert [p.get_text().strip() for p in doc] == ['扫描正文', 'Native', 'Native', '扫描正文', '扫描正文']


def test_resume_preserves_cached_and_fresh_page_order(monkeypatch, tmp_path):
    path = pdf(tmp_path, 3)
    cache = Progress(engine.progress_path(path))
    cache.store_scan(engine.scan_key(path, None), dict(index=1, blocks=[box('Cached text.')]))
    monkeypatch.setattr(engine, 'babeldoc_ready', lambda *args: 'python')
    monkeypatch.setattr(engine.subprocess, 'run', lambda *a, **k: SimpleNamespace(returncode=0))
    sent = []

    def stream(cmd, receive, *args):
        assert '--layout' in cmd
        receive('@@OCR_PAGE ' + json.dumps(dict(index=0, native=True, blocks=[box('Native text.')])))
        receive('@@OCR_CACHED 1')
        receive('@@OCR_PAGE ' + json.dumps(dict(index=2, blocks=[box('Last text.')])))
        return 0

    def translate(client, groups):
        sent.extend(groups)
        return [['译文']]

    monkeypatch.setattr(engine, 'stream', stream)
    monkeypatch.setattr(TranslationClient, '_request', translate)
    engine.translate(path, 'model', '', tmp_path, ocr=True, layout=True, template='fiction')
    assert sent == [['Native text.'], ['Cached text.'], ['Last text.']]


def test_long_paragraph_split_before_first_request_and_reassembled():
    text = ' '.join(f'The city approved plan number {n}.' for n in range(128)) + ' ' + 'x'*1250
    parts = list(layout.split_paragraph(text))
    assert ''.join(parts) == text and parts[0].endswith('. ')
    calls = []

    def translate(groups):
        calls.append(groups)
        return [['译' + g[0].strip()] for g in groups]

    client = SimpleNamespace(translate=translate, workers=4)
    plan, = layout.translate_pages([dict(blocks=[box(text)])], client, print, None)
    assert all(sum(len(g[0]) for g in call) <= layout.MAX_BATCH_CHARS for call in calls)
    assert plan[2] == [''.join('译' + part.strip() for part in parts)]


def test_tiny_labels_are_not_packed_into_one_large_xml_request():
    labels = [str(n) + ' label' for n in range(37)]
    calls = []
    client = SimpleNamespace(translate=lambda groups: calls.append(groups) or groups)
    layout.translate_tasks([[[], labels, labels.copy()]], [(0, i) for i in range(len(labels))], client, print, None, None)
    assert len(calls) == 7 and max(map(len, calls)) == 6


def test_cross_page_broken_word_sent_only_once():
    pages = [dict(index=0, blocks=[box('The origi-', 10, 100, 73, 5), box('Continued on Page A10', 25, 106, 40, 5)]),
             dict(index=9, blocks=[box('A10', 10, 10, 73, 5), box('From Page A1', 25, 140, 40, 5),
                                   box('nal print.', 10, 148, 73, 5)])]
    calls, held = [], set()
    client = SimpleNamespace(template='magazine', translate=lambda g, **kw: calls.extend(g) or [['原版印刷品。'] for _ in g])
    plans = layout.translate_pages(pages, client, print, None, deferred=held)
    joined = layout.join_turn_words(pages, plans, client, fitz.Font('china-s'), print, None, held)
    assert calls == [['The original print.']] and len(joined) == 2


def test_repeated_504_cuts_parallelism_and_bounds_single_retries(monkeypatch):
    client = TranslationClient('test', workers=6)
    calls = []

    def timeout(req, timeout):
        calls.append(req)
        raise urllib.error.HTTPError(req.full_url, 504, 'timeout', {}, io.BytesIO())

    monkeypatch.setattr('urllib.request.urlopen', timeout)
    monkeypatch.setattr(client, 'alive', lambda: True)
    assert client.translate([['Problem input']]) == [['Problem input']]
    assert len(calls) == client.timeouts == 2 and client.parallelism < 6
    assert client.progress.skipped == 1 and not client.progress.pending


def test_skipped_pdf_piece_can_resume_without_repeating_good_text(tmp_path, monkeypatch):
    path = pdf(tmp_path, 1)
    pages = [dict(index=0, blocks=[box('First phrase.'), box('Second phrase.', y=90)])]
    calls = []
    broken = True

    def translate(client, groups):
        calls.extend(groups)
        if broken and ['Second phrase.'] in groups:
            raise ValueError('invalid XML')
        return [['译文'] for _ in groups]

    monkeypatch.setattr(TranslationClient, '_request', translate)
    monkeypatch.setattr(engine, 'ocr_pdf', lambda *args: dict(pages=pages))
    result = engine.translate(path, 'model', '', tmp_path, layout=True)
    assert '未完成' in result.name and engine.resume_settings(path)['layout']
    calls.clear()
    broken = False
    engine.translate(path, 'model', '', tmp_path, layout=True)
    assert calls == [['Second phrase.']] and not engine.progress_path(path).exists()


def test_review_rate_limit_stays_in_force_across_pages(monkeypatch):
    calls = []

    def limited(*args):
        calls.append(1)
        raise urllib.error.HTTPError('https://invalid', 429, 'slow down', {}, io.BytesIO())

    monkeypatch.setattr(ai_review, 'request_review', limited)
    review = ai_review.Review('fake', 'demo/translator:free', 5)
    text = 'The city opened 24 schools in 2024.'
    for i in range(3):
        review.check_pages([dict(index=i, blocks=[box(text)])], [[[[0]], [text], ['该市于2024年开设了42所学校。']]],
                           fitz.Font('china-s'), set(), print, None)
    assert calls == [1] and '限流' in review.items[-1]['status']


def test_cancel_stops_queued_pages_and_keeps_scan(tmp_path, monkeypatch):
    path = pdf(tmp_path, 8)
    cancel = Event()
    sent = []

    def translate(client, groups):
        sent.extend(groups)
        cancel.set()
        engine.check_cancelled(cancel)

    pages = [dict(index=i, blocks=[box(f'Paragraph number {i}.')]) for i in range(8)]
    monkeypatch.setattr(TranslationClient, '_request', translate)
    monkeypatch.setattr(engine, 'ocr_pdf', lambda *args: dict(pages=pages))
    with pytest.raises(engine.TranslationCancelled):
        engine.translate(path, 'model', '', tmp_path, ocr=True, layout=True, cancel_event=cancel)
    assert len(sent) == 1 and Progress(engine.progress_path(path)).scans
    assert not list(tmp_path.glob('*_zh*.pdf'))


def test_native_pages_share_workers_without_review(tmp_path, monkeypatch):
    path = pdf(tmp_path, 2)
    pages = [dict(index=i, native=True, blocks=[box(f'Paragraph number {i}.')]) for i in range(2)]
    monkeypatch.setattr(engine, 'ocr_pdf', lambda *args: dict(pages=pages))
    second = Event()

    def translate(client, groups):
        if groups == [['Paragraph number 0.']]:
            assert second.wait(5)
        else:
            second.set()
        return [['译文']]

    monkeypatch.setattr(TranslationClient, '_request', translate)
    engine.translate(path, 'model', '', tmp_path, layout=True, workers=2)
    assert second.is_set()


def test_first_failure_without_success_still_saves_settings(tmp_path, monkeypatch):
    path = pdf(tmp_path, 1)
    pages = [dict(index=0, native=True, blocks=[box('A single paragraph.')])]
    monkeypatch.setattr(engine, 'ocr_pdf', lambda *args: dict(pages=pages))

    def malformed(client, groups):
        raise ValueError('bad XML')

    monkeypatch.setattr(TranslationClient, '_request', malformed)
    result = engine.translate(path, 'model', '', tmp_path, layout=True)
    assert '未完成' in result.name and engine.resume_settings(path)['layout']


def test_worker_error_is_not_mistaken_for_user_stop(tmp_path, monkeypatch):
    path = pdf(tmp_path, 2)

    def extract(*args):
        args[6](dict(index=0, blocks=[box('A scanned paragraph.')]))
        assert args[4].wait(5)
        engine.check_cancelled(args[4])

    def fail(client, groups):
        client.cancel_event.set()
        raise OSError('disk full')

    monkeypatch.setattr(engine, 'ocr_pdf', extract)
    monkeypatch.setattr(TranslationClient, 'translate', fail)
    with pytest.raises(OSError, match='disk full'):
        engine.translate(path, 'model', '', tmp_path, layout=True, ocr=True)


@pytest.mark.parametrize('bad_fragment', [False, True])
def test_join_failure_counts_only_untranslated_fragments(monkeypatch, tmp_path, bad_fragment):
    path = pdf(tmp_path, 2)
    pages = [dict(index=0, blocks=[box('The origi-', 10, 100, 73, 5), box('Continued on Page A2', 25, 106, 40, 5)]),
             dict(index=1, blocks=[box('A2', 10, 10, 73, 5), box('From Page A1', 25, 140, 40, 5),
                                   box('nal print.', 10, 148, 73, 5)])]
    calls = []

    def translate(client, groups):
        calls.extend(groups)
        if ['The original print.'] in groups or (bad_fragment and ['nal print.'] in groups):
            raise ValueError('bad XML')
        return [['原版'] for _ in groups]

    monkeypatch.setattr(TranslationClient, '_request', translate)
    monkeypatch.setattr(engine, 'ocr_pdf', lambda *args: dict(pages=pages))
    result = engine.translate(path, 'model', '', tmp_path, layout=True, ocr=True, template='magazine')
    assert calls.count(['The original print.']) == 1
    assert ['The origi-'] in calls and ['nal print.'] in calls
    assert ('未完成' in result.name) == bad_fragment
    assert engine.progress_path(path).exists() == bad_fragment


def test_staggered_timeouts_only_cut_once_per_wave(monkeypatch):
    client = TranslationClient('test', workers=6)
    first = client._pace()
    second = client._pace()
    client._gateway_timeout(first)
    assert client.parallelism == 3
    # The second old request times out after the pause has already expired.
    monkeypatch.setattr('translation_client.time.monotonic', lambda: client._paused_until + 5)
    client._gateway_timeout(second)
    assert client.parallelism == 3
    client._gateway_timeout(client._pace())
    assert client.parallelism == 1
