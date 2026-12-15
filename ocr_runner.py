"""Runs inside BabelDOC's Python: OCR scanned PDF pages with RapidOCR (PP-OCRv6) into paragraph blocks (JSON).

ocr_layout.py translates and typesets the blocks; this file only reads the page."""
from bisect import bisect_left, bisect_right
import json
import re
import sys

import numpy as np
import pymupdf as fitz

DPI = 200
NATIVE_TEXT_CHARS = 50  # Pages that already have this much real text keep their own text layer.
MIN_SCORE = 0.6  # Lower-confidence lines are usually photo texture; they stay as image.
MATH = re.compile(r'[=+×÷∫∑√<>^±≤≥]')


def engine():
    from rapidocr import RapidOCR
    from rapidocr.utils.typings import LangRec, ModelType, OCRVersion
    # Medium detector separates words in dense newspaper columns; the small English recognizer is accurate and fast.
    return RapidOCR(params={
        'Det.max_candidates': 4096,  # dense weather pages can exceed the default 1000 boxes
        'Det.ocr_version': OCRVersion.PPOCRV6, 'Det.model_type': ModelType.MEDIUM,
        'Rec.ocr_version': OCRVersion.PPOCRV6, 'Rec.model_type': ModelType.SMALL,
        'Rec.lang_type': LangRec.EN, 'Global.use_cls': False,
        'Global.max_side_len': 4000, 'Global.log_level': 'warning'})


def is_formula(text):
    """Equations stay as the original image: OCR cannot read math symbols reliably and they need no translation."""
    words = re.findall(r'[A-Za-z]{3,}', text)
    return bool(MATH.search(text)) and len(words) < 2


def median(values):
    values = sorted(values)
    return values[len(values) // 2]


def gutters(rects, tolerance=1.2, minimum=4):
    """Repeated column edges, not isolated word boundaries in a justified line."""
    def popular(values):
        values = sorted(values)
        return {round(x, 1) for x in values if bisect_right(values, x + tolerance)
                - bisect_left(values, x - tolerance) >= minimum}
    rights, lefts = popular([r.x1 for r in rects]), popular([r.x0 for r in rects])
    return sorted({round((r + l) / 2, 1) for r in rights for l in lefts if 1.5 <= l - r <= 14})


def to_lines(boxes, texts, scale, scores=None):
    """OCR boxes -> [(rect, text)], merging fragments the detector split from one printed line,
    but never across a column gutter."""
    items = []
    for quad, text, score in zip(boxes, texts, scores if scores is not None else [1] * len(texts)):
        text = text.strip()
        if text and score >= MIN_SCORE and not is_formula(text):
            xs, ys = [p[0] * scale for p in quad], [p[1] * scale for p in quad]
            items.append([fitz.Rect(min(xs), min(ys), max(xs), max(ys)), text])
    columns = gutters([rect for rect, _ in items])
    body = median(r.height for r, _ in items) if items else 0
    lefts = sorted(rect.x0 for rect, _ in items)
    items.sort(key=lambda item: (item[0].x0, item[0].y0))
    lines = []
    for rect, text in items:
        for line in lines:
            other = line[0]
            overlap = min(rect.y1, other.y1) - max(rect.y0, other.y0)
            gap = rect.x0 - other.x1
            height = min(rect.height, other.height)
            if not (overlap > .6 * height and -.5 * height <= gap < 1.06 * height
                    and max(rect.height, other.height) <= 1.45 * height):
                continue
            # Side-by-side headlines have a full column gutter but very large type.
            if (height > 1.6 * body and min(rect.width, other.width) > 5 * height and gap > .65 * body
                    and bisect_right(lefts, rect.x0 + .5 * body) - bisect_left(lefts, rect.x0 - .5 * body) >= 5):
                continue
            # A short photo credit may end inside the gutter, but a repeated
            # left edge still marks the start of the neighbouring body column.
            if (gap > .48 * height and bisect_right(lefts, rect.x0 + 1)
                    - bisect_left(lefts, rect.x0 - 1) >= 5):
                continue
            # Only count gutters inside the gap; OCR box edges jitter by a pixel or two.
            if (gap < .22 * height or bisect_left(columns, other.x1 + gap * .2)
                    == bisect_right(columns, rect.x0 - gap * .2)):
                line[0], line[1] = other | rect, line[1] + ' ' + text
                break
        else:
            lines.append([rect, text])
    return lines


def same_style(a, b):
    """(size, fonts) of two lines: bylines, captions and "Continued on Page" differ from body text."""
    return abs(a[0] - b[0]) <= 0.04 * max(a[0], b[0]) and bool(a[2] & b[2])


TURN = re.compile(r'^(?:SEE .+ ON |(?:CONTINUED (?:ON|FROM)|FROM) (?:PAGE )?|PAGE )[A-Z]?\d{1,3}\.?$', re.I)
BYLINE = re.compile(r'^(?:BY|By|AND|and) [A-ZÀ-Þ][A-ZÀ-Þ.\-’\x27]+(?: [A-ZÀ-Þ.\-’\x27]+)+$')


def to_blocks(lines, styles=None):
    """Group lines into paragraphs: same column, consecutive, similar height; an indented line starts a new one.

    OCR boxes can overlap vertically, and a short paragraph end need not reach the right margin.
    """
    blocks = []
    body_height = median(r.height for r, _ in lines) if lines else 0
    for rect, text in sorted(lines, key=lambda line: (line[0].y0, line[0].x0)):
        for block in reversed(blocks):
            last = block[-1][0]
            if rect.y0 - last.y1 > last.height:
                continue
            height = median(r.height for r, _ in block)
            left = min(r.x0 for r, _ in block)
            overlap = min(rect.x1, last.x1) - max(rect.x0, last.x0)
            if (overlap > 0.5 * min(rect.width, last.width) and -0.4 * height < rect.y0 - last.y1 < 0.6 * height
                    and 0.75 * height < rect.height < 1.4 * height
                    and (abs(rect.x0 - left) < 2 * height or abs(rect.x0 + rect.x1 - last.x0 - last.x1) < height)
                    and (styles is None or same_style(styles[tuple(rect)], styles[tuple(last)]))):
                previous = block[-1][1]
                # Reject a wide photo caption above several narrow columns. A short last
                # line, however, still belongs to the paragraph above it.
                width = max(r.width for r, _ in block)
                gap = rect.y0 - last.y1
                subhead = (len(block) == 1 and previous.istitle() and 2 <= len(previous.split()) <= 7
                           and not previous.endswith(('.', ',', '-')) and last.width < .86 * rect.width
                           and text[:1].isupper() and rect.height < 1.1 * height)
                separate = (styles is None and (
                    subhead
                    or (width > 18 * height and rect.width < width * .55 and gap > .15 * height)
                    or (gap > .32 * height and last.width < .8 * width and previous.endswith(('.', '!', '?')))
                    or TURN.match(text) or TURN.match(previous)
                    or (BYLINE.match(text) and not (BYLINE.match(previous) and text.lower().startswith('and ')))
                    or (BYLINE.match(previous) and not BYLINE.match(text))
                    or (text.isupper() and len(text) > 4 and re.search(r'\b[A-Z]\d+$', previous))
                    or (previous.isupper() and not BYLINE.match(previous) and len(previous) > 4 and not text.isupper()
                        and not previous.endswith('-') and not text[:1].islower())))
                indented = (rect.x0 - left > .45 * height and last.x0 - left < .35 * height
                            and abs(rect.x0 + rect.x1 - last.x0 - last.x1) > .4 * height
                            and not (height >= 1.6 * body_height and abs(rect.width - last.width) < .15 * width)
                            and not previous.endswith(('-', '‐', '­'))
                            and (width > 5 * height or rect.width > 5 * height))
                if not (indented or separate):
                    block.append((rect, text))
                    break
                blocks.append([(rect, text)])
                break
        else:
            blocks.append([(rect, text)])
    return blocks


def block_sizes(blocks):
    """Font size per block, snapped to the page's common sizes so body text is one uniform size."""
    raw = [round(median(r.height for r, _ in block) * 0.8 * 4) / 4 for block in blocks]  # boxes include padding
    weight = {}
    for size, block in zip(raw, blocks):
        weight[size] = weight.get(size, 0) + len(block)
    common = sorted(weight, key=weight.get, reverse=True)
    return [next(c for c in common if abs(c - size) <= 0.15 * size or c == size) for size in raw]


def describe(block, size, image, scale):
    """Block geometry plus the colours and free space below it, measured on the page image."""
    rect = fitz.Rect()
    for line, _ in block:
        rect |= line
    x0, y0 = max(int(rect.x0 / scale), 0), max(int(rect.y0 / scale), 0)
    x1, y1 = int(rect.x1 / scale) + 1, int(rect.y1 / scale) + 1
    region = image[y0:y1, x0:x1].reshape(-1, 3)
    background = np.median(region, axis=0)
    if background.min() >= 248:
        background[:] = 255  # avoid a patchwork of grey boxes on scanned white newsprint
    dark = background.mean() < 110
    # Rows below the block that contain no ink can take overflowing translation.
    below = image[y1:y1 + int(4 * size / scale), x0:x1].astype(int)
    ink = (np.abs(below - background).max(axis=2) > 60).mean(axis=1) > 0.01
    free = int(np.argmax(ink)) if ink.any() else len(ink)
    return {'rect': [round(v, 2) for v in rect], 'size': size,
            'lines': [[[round(v, 2) for v in line], text] for line, text in block],
            'background': [round(float(c) / 255, 3) for c in background],
            'color': [1, 1, 1] if dark else [0, 0, 0], 'free_below': round(free * scale, 2)}


def native_text(spans):
    """Ignore zero-advance spaces (e.g. after fi ligatures), including at style changes."""
    out = []
    last = None
    for span in spans:
        boundary = True
        for char in span['chars']:
            value = char['c']
            if value.isspace() or ord(value[0]) < 32 or '\ue000' <= value <= '\uf8ff':
                boundary = True
                continue
            # Compare the ink neighbours, not the space bbox: some PDFs backtrack
            # over the preceding letter before painting a spurious space.
            if boundary and last is not None and char['bbox'][0] - last > span['size'] * .055:
                out.append(' ')
            boundary = False
            out.append(value)
            last = char['bbox'][2]
    return ''.join(out)


def native_pages(source, image_source=None):
    """Paragraph blocks from the PDF's own text geometry (no OCR). image_source is the unprotected
    original, so free space below a block never runs into restored code."""
    flags = fitz.TEXTFLAGS_RAWDICT & ~(fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_PRESERVE_IMAGES)
    result = []
    with fitz.open(source) as doc, fitz.open(image_source or source) as pictures:
        for index, page in enumerate(doc):
            lines, styles = [], {}
            for block in page.get_text('rawdict', flags=flags)['blocks']:
                printed = []  # justified lines arrive as word fragments on one baseline: rejoin them
                for line in block.get('lines', []):
                    if tuple(line['dir']) != (1.0, 0.0):
                        continue  # rotated labels keep the original
                    spans = [s for s in line['spans'] if native_text([s])]
                    if not spans:
                        continue
                    rect = fitz.Rect(spans[0]['bbox'])
                    for span in spans[1:]:
                        rect |= fitz.Rect(span['bbox'])
                    if rect.is_empty:
                        continue
                    last = printed[-1] if printed else None
                    if (last and -1 <= rect.x0 - last[0].x1 < min(rect.height, last[0].height) * .75
                            and spans[0]['font'] == last[1][-1]['font']
                            and abs(spans[0]['size'] - last[1][-1]['size']) < 0.1
                            and min(rect.y1, last[0].y1) - max(rect.y0, last[0].y0)
                            > 0.6 * min(rect.height, last[0].height)):
                        last[0] |= rect
                        last[1].extend(spans)
                    else:
                        printed.append([rect, spans])
                for rect, spans in printed:
                    text = native_text(spans)
                    if is_formula(text):
                        continue  # equations keep the original
                    biggest = max(spans, key=lambda span: len(span['chars']))
                    styles[tuple(rect)] = (biggest['size'], fitz.sRGB_to_pdf(biggest['color']),
                                           {span['font'] for span in spans if span['chars']})
                    lines.append((rect, text))
            if not lines:
                result.append({'index': index, 'native': True, 'blocks': []})
                print(f'   第 {index + 1} 页无原生正文，跳过文字层处理', flush=True)
                continue
            blocks = to_blocks(lines, styles)
            pix = pictures[index].get_pixmap(dpi=DPI, colorspace=fitz.csRGB, alpha=False)
            image = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
            described = []
            for block in blocks:
                size = round(median(styles[tuple(r)][0] for r, _ in block) * 4) / 4
                item = describe(block, size, image, 72 / DPI)
                item['fonts'] = sorted({font for r, _ in block for font in styles[tuple(r)][2]})
                item['color'] = list(styles[tuple(block[0][0])][1])
                described.append(item)
            result.append({'index': index, 'native': True, 'blocks': described})
            print(f'@@PROGRESS {100 * (index + 1) / len(doc):.1f}', flush=True)
            print(f'▶ 整理文字段落：第 {index + 1}/{len(doc)} 页，{len(blocks)} 段', flush=True)
    return result


def refine_lines(page, ocr, found, scale, inverted=None):
    """Re-read only uncertain lines and ambiguous page references at source resolution."""
    boxes = found.boxes if found.boxes is not None else []
    texts, scores = list(found.txts or ()), list(found.scores or ())
    retries = 0
    # Give page references priority even if the detector returned a table first.
    order = sorted(range(min(len(boxes), len(texts), len(scores))),
                   key=lambda i: not texts[i].startswith(('SEE ', 'PAGE ', 'Page ', 'From Page ', 'Continued ')))
    for i in order:
        box, text, score = boxes[i], texts[i], scores[i]
        # The serif digit 1 is frequently reported as lowercase l even at 99% confidence.
        if re.fullmatch(r'(?:From Page |Continued (?:on|from) Page )[A-Z]l', text):
            texts[i] = text[:-1] + '1'
            continue
        jump = re.fullmatch(r'((?:SEE .+ ON |(?:PAGE|Page) )[A-Z])[A-Za-z]+', text)
        if not jump and (not .35 <= score < .9 or len(text) < 5):
            continue
        x0, y0 = np.min(box, axis=0) * scale
        x1, y1 = np.max(box, axis=0) * scale
        if not 2 < y1 - y0 < 16 or x1 - x0 < 2 * (y1 - y0):
            continue
        pad = .5 if jump and text.startswith(('PAGE ', 'Page ')) else 0
        clip = fitz.Rect(x0 - pad, y0 - pad, x1 + pad, y1 + pad)
        pix = page.get_pixmap(dpi=300, clip=clip, colorspace=fitz.csRGB, alpha=False)
        crop = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
        retry = ocr(crop, use_det=False)
        if inverted is not None and score < .78 and (not retry.txts or retry.scores[0] < .85):
            # Quiz answers can be printed upside down. Only flip convincing prose.
            flipped = ocr(crop[::-1, ::-1].copy(), use_det=False)
            if flipped.txts and flipped.scores[0] > .94 and len(re.findall(r'[A-Za-z]{2,}', flipped.txts[0])) >= 2:
                inverted.append((fitz.Rect(x0, y0, x1, y1), flipped.txts[0].strip()))
                scores[i] = 0
        if retry.txts and scores[i]:
            new, confidence = retry.txts[0].strip(), retry.scores[0]
            if jump:
                accept = confidence > .9 and re.fullmatch(re.escape(jump[1]) + r'\d{1,3}', new)
            else:
                accept = confidence > max(.85, score + .03) and .8 <= len(new) / len(text) <= 1.2
            if accept:
                texts[i], scores[i] = new, confidence
        retries += 1
        if retries >= 22:
            break  # reserve two crops for missing short words
    lines = to_lines(boxes, texts, scale, scores)
    if retries < 24:
        recover_gaps(page, ocr, lines, 24 - retries)
    return lines


def recover_gaps(page, ocr, lines, budget):
    """A missed short word can leave two boxes where adjacent rows span one column."""
    rows = sorted(lines, key=lambda row: row[0].y0)
    for pos, (left, first) in enumerate(lines):
        if len(first) < 3 or left.height > 12:
            continue
        for idx in range(pos + 1, len(lines)):
            right, last = lines[idx]
            if right.x0 - left.x1 > 2 * left.height:
                break  # to_lines outputs left-to-right
            if (right.x0 - left.x1 < .8 * left.height or abs(right.y0 - left.y0) > .25 * left.height
                    or abs(right.y1 - left.y1) > .25 * left.height or len(last) < 3):
                continue
            box = left | right
            if not any(.6 * box.height < abs(row.y0 - box.y0) < 1.4 * box.height
                       and abs(row.x0 - box.x0) < box.height and abs(row.x1 - box.x1) < .4 * box.height
                       for row, _ in rows):
                continue
            pix = page.get_pixmap(dpi=300, clip=box, colorspace=fitz.csRGB, alpha=False)
            crop = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
            read = ocr(crop, use_det=False)
            if read.txts and read.scores[0] > .94:
                new = read.txts[0].strip()
                if new.startswith(first[:3]) and new.endswith(last[-3:]) and len(new) >= len(first) + len(last):
                    lines[pos] = [box, new]
                    del lines[idx]
            budget -= 1
            if not budget:
                return
            break


def join_drop_caps(blocks):
    """Reconnect an oversized initial to prose wrapping around it, retaining its mask."""
    for cap in blocks[:]:
        if len(cap['lines']) != 1 or not re.fullmatch('[A-Z]', cap['lines'][0][1]):
            continue
        x, y, right, bottom = cap['rect']
        for block in blocks:
            lines, size = block['lines'], block['size']
            if len(lines) < 3 or cap['size'] < 2 * size:
                continue
            first, text = lines[0]
            if (abs(first[1] - y) < size and abs(first[0] - right) < size and re.match('[A-Z]', text)
                    and abs(lines[1][0][0] - right) < size and bottom <= block['rect'][3] + size):
                lines[0] = [first, cap['lines'][0][1] + text]
                lines.append([cap['rect'], ''])
                left, top, u, v = block['rect']
                block['rect'] = [min(x, left), min(y, top), u, max(v, bottom)]
                blocks.remove(cap)
                break


def photo_label(block, image, scale):
    """A short sign surrounded by texture: a solid mask would paint over the photo."""
    if min(block['background']) > .92 or sum(len(s) for _, s in block['lines']) > 55:
        return False
    x, y, u, v = (int(q / scale) for q in block['rect'])
    pad = round(8 / scale)
    edges = [image[max(0, y - pad):y, x:u], image[v:v + pad, x:u],
             image[y:v, max(0, x - pad):x], image[y:v, u:u + pad]]
    # Scattered ink on otherwise uniform yellow paper isn't photo texture.
    return sum(1 for edge in edges if edge.size and np.median(np.abs(
        edge - np.median(edge, axis=(0, 1)))) > 12) >= 3


def scan_page(page, ocr, found=None):
    scale = 72 / DPI
    pix = page.get_pixmap(dpi=DPI, colorspace=fitz.csRGB, alpha=False)
    image = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    if found is None:
        found = ocr(image, use_det=True)  # recognition-only retries change this setting
    inverted = []
    lines = refine_lines(page, ocr, found, scale, inverted)
    blocks = to_blocks(lines)
    result = [describe(block, size, image, scale) for block, size in zip(blocks, block_sizes(blocks))]
    join_drop_caps(result)
    for block in result:
        if photo_label(block, image, scale):
            block['photo'] = True
    if inverted:
        flip = fitz.Matrix(-1, 0, 0, -1, page.rect.width, page.rect.height)
        answers = to_blocks([(rect * flip, text) for rect, text in inverted])
        for answer, size in zip(answers, block_sizes(answers)):
            item = describe([(rect * flip, text) for rect, text in answer], size, image, scale)
            item.update(rotate=180, free_below=0)
            result.append(item)
    return {'index': page.number, 'blocks': result}


def main(source, destination, stream=False):
    cached = set()
    if stream:
        with open(destination, encoding='utf-8') as file:
            cached.update(json.load(file))
    result = []
    with fitz.open(source) as doc:
        pages = [i for i, page in enumerate(doc) if len(page.get_text().strip()) < NATIVE_TEXT_CHARS]
        if len(pages) < len(doc):
            print(f'   {len(doc) - len(pages)} 页已有文字层，保留原文字', flush=True)
        pending = [i for i in pages if i not in cached]
        if pending:
            print('▶ OCR 识别文字（RapidOCR · PP-OCRv6，首次使用会下载模型）', flush=True)
            ocr = engine()
            for number, index in enumerate(pending, 1):
                record = scan_page(doc[index], ocr)
                if stream:
                    print('@@OCR_PAGE ' + json.dumps(record, ensure_ascii=False), flush=True)
                else:
                    result.append(record)
                blocks = record['blocks']
                count = sum(len(b['lines']) for b in blocks)
                print(f'@@PROGRESS {100 * number / len(pending):.1f}', flush=True)
                print(f'▶ OCR 识别：第 {number}/{len(pending)} 页（原第 {index + 1} 页），'
                      f'{count} 行文字，{len(blocks)} 个段落块', flush=True)
            print('✔ OCR 识别完成', flush=True)
    if not stream:
        with open(destination, 'w', encoding='utf-8') as file:
            json.dump({'pages': result}, file, ensure_ascii=False)


if __name__ == '__main__':
    if '--native' in sys.argv:
        with open(sys.argv[2], 'w', encoding='utf-8') as file:
            pages = native_pages(sys.argv[1], sys.argv[4] if len(sys.argv) > 4 else None)
            json.dump({'pages': pages}, file, ensure_ascii=False)
    else:
        main(sys.argv[1], sys.argv[2], '--stream' in sys.argv[3:])
