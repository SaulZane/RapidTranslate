import io
import json
from threading import Event
import urllib.error

import pytest
import pymupdf as fitz

import ai_review as ai
import book_translate
import engine


MODEL = 'demo/translator-1:free'
SOURCE = 'The city opened 24 schools in 2024.'
BEFORE = '该市于2024年开设了42所学校。'
AFTER = '该市于2024年开设了24所学校。'


def box(text=SOURCE, y=20):
    rect = [20, y, 300, y + 16]
    return dict(lines=[[rect, text]], size=9, free_below=0, rect=rect, color=[0]*3, background=[1]*3)


def fix(text=AFTER):
    return dict(action='fix', confidence='high', text=text)


def run(monkeypatch, response, count=1, limit=1, event=None):
    calls, logs = [], []
    def respond(key, item, model):
        assert model == MODEL
        calls.append(item['source'])
        if isinstance(response, Exception):
            raise response
        return response
    monkeypatch.setattr(ai, 'request_review', respond)
    pages = [dict(index=0, blocks=[box(y=20+30*i) for i in range(count)])]
    translations = [BEFORE]*count
    plans = [[[[i] for i in range(count)], [SOURCE]*count, translations]]
    review = ai.Review('fake-secret', MODEL, limit)
    review.run(pages, plans, fitz.Font('china-s'), set(), logs.append, event)
    assert 'fake-secret' not in str(logs) and BEFORE not in str(logs)
    return review.items, calls, translations


def test_selective_budget(monkeypatch):
    items, calls, values = run(monkeypatch, fix(), 2)
    assert calls == [SOURCE] and values == [AFTER, BEFORE]
    assert items[0]['before'] == BEFORE and items[0]['after'] == AFTER and '上限' in items[1]['status']


@pytest.mark.parametrize('bad', [None, [], 'invalid', {}, {'action': 'keep'}, dict(fix(), confidence='low'),
                                fix(''), fix('乱写24或2024。'), fix(BEFORE), fix(AFTER + 'http://example.org'),
                                fix(AFTER.replace('24所', '25所')), fix(AFTER.replace('24所', '24万所')),
                                fix(AFTER.replace('于', '\n于')), TimeoutError('fake-secret')])
def test_never_replace_on_failure_or_unsafe_reply(monkeypatch, bad):
    items, _, values = run(monkeypatch, bad)
    assert values == [BEFORE] and 'after' not in items[0]


def test_limit_is_per_page(monkeypatch):
    calls = []
    monkeypatch.setattr(ai, 'request_review', lambda key, item, model: calls.append(item['paragraph']) or dict(action='keep'))
    review = ai.Review('fake-secret', MODEL, 2)
    font = fitz.Font('china-s')
    for page in range(3):
        blocks = [box(y=20+30*i) for i in range(3)]
        plans = [[[[i] for i in range(3)], [SOURCE]*3, [BEFORE]*3]]
        review.check_pages([dict(index=page, blocks=blocks)], plans, font, set(), lambda _: None, None)
    assert len(calls) == 6 and review.sent == 6
    assert [i['status'] for i in review.items].count('超出本页上限') == 3


def test_limit_range():
    for bad in (0, 6):
        with pytest.raises(ValueError):
            ai.Review('fake-secret', MODEL, bad)


def test_limit_stops_following_requests(monkeypatch):
    error = urllib.error.HTTPError(ai.ENDPOINT, 429, 'fake-secret', {}, io.BytesIO())
    items, calls, values = run(monkeypatch, error, 3, 3)
    assert len(calls) == 1 and values == [BEFORE]*3 and '限流' in items[2]['status']


def test_cancelled(monkeypatch):
    event = Event()
    event.set()
    with pytest.raises(engine.TranslationCancelled):
        run(monkeypatch, fix(), event=event)


def test_flags_and_exclusions():
    assert not ai.issues('In the 1980s he arrived.', '他于20世纪80年代到达。', 1)
    assert not ai.issues('Group of 20 summit', '二十国集团峰会', 1)
    assert not ai.issues('The 2026-27 season', '2026-27赛季', 1)
    assert '可能漏译否定' in ai.issues('He did not leave.', '他离开了。', 1)
    assert '排版过挤' in ai.issues(SOURCE, AFTER, .45)
    assert '译文重复' in ai.issues('The new paper.', '今天的报纸今天的报纸', 1)
    assert ai.numbers('2,678.5 percent') == ai.numbers('2678.5％')
    blocks = [box(y=20+30*i) for i in range(4)]
    blocks[0]['photo'] = True
    plans = [[[[0], [1], [2], [3]], [SOURCE, SOURCE, 'See https://example.org 24', SOURCE],
              [BEFORE, BEFORE, BEFORE, AFTER]]]
    assert not list(ai.candidates([dict(index=0, blocks=blocks)], plans, fitz.Font('china-s'), {(0, 1)}, None))


def test_request_has_only_suspect_text_and_uses_free_model(monkeypatch):
    class Opener:
        def open(self, request, timeout):
            assert request.full_url == 'https://openrouter.ai/api/v1/chat/completions'
            body = json.loads(request.data)
            assert body['model'] == MODEL and 'secret' not in str(body)
            data = json.loads(body['messages'][1]['content'])
            assert set(data) == {'source', 'before', 'flags'}
            choice = dict(finish_reason='stop', message=dict(content='```json\n{"action":"keep"}\n```'))
            return io.BytesIO(json.dumps(dict(choices=[choice])).encode())
    monkeypatch.setattr(ai.urllib.request, 'build_opener', lambda handler: Opener())
    result = ai.request_review('secret', dict(source=SOURCE, before=BEFORE, flags=['数字不符'], page=7), MODEL)
    assert result == {'action': 'keep'}


def test_pdf_saved_with_review_and_no_key_in_progress(tmp_path, monkeypatch):
    pdf = tmp_path / 'paper.pdf'
    with fitz.open() as doc:
        doc.new_page()
        doc.new_page()
        doc.save(pdf)
    monkeypatch.setattr(engine, 'ocr_pdf', lambda *args: dict(pages=[dict(index=0, blocks=[box()])]))
    monkeypatch.setattr(engine.TranslationClient, 'translate', lambda self, groups: [[BEFORE]])
    def answer(key, item, model):
        assert model == MODEL
        assert key == 'fake-secret'
        assert key not in str(engine.resume_settings(pdf))
        return fix()
    monkeypatch.setattr(ai, 'request_review', answer)
    for enabled in (False, True):
        result = engine.translate(pdf, 'model', '', tmp_path, pages='2', ocr=True,
                                  review=ai.Review('fake-secret', MODEL) if enabled else None)
        path = result.with_suffix('.AI复核.json')
        assert path.exists() == enabled
        with fitz.open(result) as doc:
            text = doc[0].get_text().replace(' ', '')
            assert ('24所' if enabled else '42所') in text
    raw = path.read_text(encoding='utf-8')
    assert json.loads(raw)['model'] == MODEL
    item, = json.loads(raw)['items']
    assert item['original_page'] == 2 and item['page'] == 1 and item['after'] == AFTER
    assert 'fake-secret' not in raw


def test_cli_requires_explicit_opt_in_and_key(monkeypatch, tmp_path):
    monkeypatch.delenv('OPENROUTER_API_KEY', raising=False)
    with pytest.raises(SystemExit):
        book_translate.main(['a.pdf', '--layout', '--ai-review', '--review-model', MODEL])
    monkeypatch.setenv('OPENROUTER_API_KEY', 'fake-secret')
    calls = []
    monkeypatch.setattr(engine, 'translate', lambda *a, **k: calls.append(k['review']) or 'out.pdf')
    args = ['a.pdf', '--layout', '-o', str(tmp_path)]
    book_translate.main(args)
    monkeypatch.setattr(ai, 'list_models', lambda key: {MODEL: 'Translation'})
    with pytest.raises(SystemExit):
        book_translate.main(args + ['--ai-review', '--review-model', 'other/removed:free'])
    assert book_translate.main(['--list-review-models']) == 0
    book_translate.main(args + ['--ai-review', '--review-model', MODEL, '--review-limit', '3'])
    assert calls[1].model == MODEL
    assert calls[0] is None and calls[1].limit == 3


def test_missing_negation_fixed_but_no_unrelated_rewrite():
    font = fitz.Font('china-s')
    item = dict(source='They did not open the school.', before='他们开办了这所学校。',
                flags=['可能漏译否定'], scale=1)
    assert ai.validate(item, fix('他们没有开办这所学校。'), [box()], font) == '已修正'
    item = dict(source='The local school did not open.', before='当地学校没有开放。',
                flags=['排版过挤'], scale=.45)
    assert '否定' in ai.validate(item, fix('当地学校开放。'), [box()], font)


def test_fit_refuses_overflow_and_accepts_shorter_byline():
    font = fitz.Font('china-s')
    block = box('By Nina Smith')
    block['rect'][2:] = [65, 30]
    before = '作者：妮娜·史密斯（记者）'
    scale = ai.fit([block], before, font)
    item = dict(source='By Nina Smith', before=before, flags=ai.issues('By Nina Smith', before, scale), scale=scale)
    assert '排版过挤' in item['flags']
    assert ai.validate(item, fix('作者：妮娜·史密斯'), [block], font) == '已修正'
    block['rect'][2] = 21
    assert ai.fit([block], '作者：妮娜·史密斯', font) == 0


def test_catalog_filters_and_uses_account(monkeypatch):
    base = dict(id=MODEL, name='Demo', pricing=dict(prompt='0', completion='0'),
                architecture=dict(input_modalities=['text', 'image'], output_modalities=['text']))
    rows = [base, dict(base, id='another/unit:free', name='Another'), dict(base, id='openrouter/free'),
            dict(base, id='another/paid'), dict(base, id='~another/latest:free'),
            dict(base, id='demo/no-output:free', architecture={'input_modalities': ['text']}),
            dict(base, id='demo/unknown:free', pricing={}),
            dict(base, id='demo/paid:free', pricing=dict(prompt='0', completion='0', request='0.1'))]

    class Opener:
        def open(self, request, timeout):
            assert request.full_url.startswith('https://openrouter.ai/api/v1/models/user?')
            assert request.get_header('Authorization') == 'Bearer test-secret'
            assert not request.data and 'test-secret' not in request.full_url
            return io.BytesIO(json.dumps(dict(data=rows)).encode())
    monkeypatch.setattr(ai.urllib.request, 'build_opener', lambda handler: Opener())
    assert list(ai.list_models('test-secret')) == ['another/unit:free', MODEL]
    for model in ('openrouter/free', 'demo/paid', '~another/latest:free', ''):
        with pytest.raises(ValueError):
            ai.Review('fake-secret', model)


def test_model_auth_failure_no_secret_or_public_fallback(monkeypatch):
    class Opener:
        def open(self, request, timeout):
            raise urllib.error.HTTPError(request.full_url, 401, 'secret', {}, io.BytesIO())
    monkeypatch.setattr(ai.urllib.request, 'build_opener', lambda handler: Opener())
    with pytest.raises(ValueError, match='401') as exc:
        ai.list_models('secret')
    assert 'secret' not in str(exc.value)


@pytest.mark.parametrize('source, text', [
    ('Tesco holds 28 per cent and shares dipped 0.84 per cent to 540p.', '特易购占28%，股价下跌0.84%，报540便士。'),
    ('Gunshots were heard at 5.25am on July 16.', '7月16日凌晨5点25分听到枪声。'),
    ('Another 1 per cent of GDP and 5 per cent yields.', '另外1%的GDP，收益率5%。'),
])
def test_correct_translations_are_not_number_suspects(source, text):
    assert not ai.suspect_numbers(source, text)
    assert '数字不符' not in ai.issues(source, text, 1)
