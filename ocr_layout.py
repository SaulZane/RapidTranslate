"""Translate OCR paragraph blocks and typeset the Chinese over the scanned page.

Each block is one paragraph, so the model sees whole sentences and the translation is set at one
uniform size per text style instead of BabelDOC's per-line rescaling of OCR fragments.
"""
import re
from statistics import median

from translation_client import check_cancelled, translate_all

# Conservative source budget for dense PDF pages, not an advertised API limit.
MAX_BATCH_CHARS = 480
MAX_BATCH_BLOCKS = 6
BREAKS = (re.compile(r"[.!?;][’”\"']?\s+|[。！？；]"), re.compile(r'\s+'))
LINE_HEIGHT = 1.3
MIN_SCALE = 0.6  # shared body style
LABEL_FLOOR = 0.35  # exceptional blocks only
NO_LINE_START = set('，。、；：？！）》」』”’,.;:?!)%')


# Preserve productive compounds, but undo typesetter's breaks like Decem- / ber.
HYPHEN = re.compile(r'([A-Za-z0-9]+)([-‐‑\u00ad])$')
LIGATURES = str.maketrans({'ﬁ': 'fi', 'ﬂ': 'fl', 'ﬀ': 'ff', 'ﬃ': 'ffi', 'ﬄ': 'ffl'})
COMPOUND = re.compile(r'(?:well|self|long|short|high|low|mid|non|anti|post|all|full|half|part|'
                      r'cross|state|real|gray|grey|one|two|three|four|five|six|seven|eight|nine|ten|\d+)$', re.I)


def join_lines(lines):
    text = ''
    for line in lines:
        line = line.strip().translate(LIGATURES)
        if not line:
            continue
        split = HYPHEN.search(text)
        if split and line[0].isalnum():
            left, mark = split.groups()
            keep = (mark == '‑' or line[0].isupper() or line[0].isdigit() or left.isupper()
                    or COMPOUND.fullmatch(left))
            text = text[:split.start()] + left + ('-' if keep and mark != '\u00ad' else '') + line
        else:
            text = f'{text} {line}' if text else line
    return text.replace('\u00ad', '')


def block_text(block):
    return join_lines(line for _, line in block['lines'])


def continues(block):
    """2: starts mid-sentence; 1: flush left; 0: a new paragraph."""
    lines = block['lines']
    if lines[0][1].lstrip()[:1].islower():
        return 2
    if len(lines) > 1 and lines[0][0][0] - min(line[0][0] for line in lines[1:]) < 0.3 * block['size']:
        return 1
    return 0


JUMP_LINE = re.compile(r'^(?:continued (?:on|from) |from page [a-z]?\d|pages? [a-z]?\d+(?:[-–]\d+)?\.?$'
                       r'|see\b.*\b(?:page|on\s+[a-z]\w*)\b)', re.I)
LABEL = re.compile(r'^(?:[▲▼◀▶]|(?:By|BY) [A-ZÀ-Þ.\-’\x27 ]+(?: and [A-ZÀ-Þ.\-’\x27 ]+)?$'
                   r'|PHOTOGRAPHS? (?:BY|FOR) |PHOTOGRAPH:|SEE |CONTINUED )')
CREDIT = re.compile(r'(?:/|, VIA | FOR )(?:REUTERS|GETTY IMAGES|ASSOCIATED PRESS|THE NEW YORK TIMES)'
                    r'|\b(?:contributed reporting|reported from)\b')


def link_columns(blocks):
    """Only link exposed column ends. Never jump past a paragraph, caption or turn notice."""
    texts = [block_text(block) for block in blocks]

    def shares_column(a, b):
        return min(a[2], b[2]) - max(a[0], b[0]) > 0.5 * min(a[2] - a[0], b[2] - b[0])

    prose = [bool(translatable(t) and not (LABEL.match(t) or JUMP_LINE.match(t) or CREDIT.search(t)
                 or re.search(r'\b\w+\.com/\S+$|(?:\d{2} [A-Z]{2,5} ){2}\d{2} [A-Z]{2,5}$', t) or b.get('rotate')))
             for b, t in zip(blocks, texts)]
    clues = [b['rect'] for b, t in zip(blocks, texts) if re.match(r'(?:ACROSS|DOWN)\b', t)]

    def clue_list(block, text):
        x, y, right, _ = block['rect']
        return (len(clues) >= 2 and right - x < 12 * block['size'] and re.search(r'\b\d+\s', text)
                and any(0 <= y - top and -block['size'] < x - left < 45 * block['size']
                        for left, top, _, _ in clues))

    # Resolve each column from the bottom up, starting on the right, so a
    # paragraph split by a pull quote keeps its own continuation.
    following, taken = {}, set()
    columns = {}
    left = float('-inf')
    for block in sorted(blocks, key=lambda b: b['rect'][0]):
        x = block['rect'][0]
        if x - left > 1.5 * block['size']:
            left = x
        columns[x] = left

    def priority(k):
        x, _, _, bottom = blocks[k]['rect']
        return columns[x], bottom

    for i in sorted(range(len(blocks)), key=priority, reverse=True):
        block, text = blocks[i], texts[i]
        hyphen = HYPHEN.search(text)
        if not prose[i] or re.search(r'\b[A-Z]\d{1,3}(?:[-–]\d{1,3})?$', text):
            continue
        honorific = re.search(r'\b(?:Mr|Mrs|Ms|Dr|Prof|Sen|Gov)\.$', text)
        if not (hyphen or honorific or re.search(r'[a-z0-9,;—–]$|\b[A-Z]{2,}$', text)):
            continue
        rect = x0, y0, x1, y1 = block['rect']
        size, width = block['size'], x1 - x0
        if width < 6 * size:
            continue
        same = [j for j, b in enumerate(blocks) if i != j and shares_column(rect, b['rect'])]
        below = [j for j in same if blocks[j]['rect'][1] >= y1 - .55 * size and translatable(texts[j])]
        # A narrow inset (portrait with side caption) can interrupt one full-width column.
        full = [j for j in below if blocks[j]['rect'][2] - blocks[j]['rect'][0] > width * .56
                or abs(blocks[j]['rect'][0] - x0) < size or not prose[j]]
        nearest = min(full, key=lambda j: blocks[j]['rect'][1], default=None)
        if any(JUMP_LINE.match(texts[j]) and blocks[j]['rect'][1] < y1 + 2 * size for j in below):
            continue
        # A one-column pull quote interrupts the prose but is not a new story.
        insets = set()
        for k in same:
            left, upper, right, lower = blocks[k]['rect']
            quote = texts[k][:1] in ("'", '“', '‘', '"') and texts[k][-1:] in ("'", '”', '’', '"')
            if ((1.25 * size < blocks[k]['size'] < 1.8 * size or (quote and upper - y1 > size))
                    and abs(left - x0) < 1.5 * size
                    and right - left < width * 1.2 and lower - upper < 9 * size
                    and any(0 < blocks[m]['rect'][1] - lower < 4 * size and continues(blocks[m]) == 2
                            and abs(blocks[m]['size'] - size) < .1 * size for m in same)):
                insets.add(k)
        if nearest in insets:
            nearest = min((k for k in full if k not in insets), key=lambda k: blocks[k]['rect'][1], default=None)
        # A drop cap or a two-line photo caption isn't a story boundary.
        heads = [blocks[j]['rect'] for j in same if blocks[j]['size'] > 1.25 * size
                 and j not in insets and blocks[j]['rect'][3] <= y0 + size and translatable(texts[j])
                 and not (len(blocks[j]['lines']) == 1 and texts[j][:1].islower() and texts[j].endswith('.'))
                 and not (blocks[j]['size'] < 1.45 * size and texts[j].endswith(('.', '-')))]
        top = max((head[1] for head in heads), default=0)
        # A vertical break between two stories also bounds the next column.
        above = (blocks[k]['rect'] for k in same
                 if prose[k] and blocks[k]['rect'][1] < y0 and abs(blocks[k]['size'] - size) < .18 * size
                 and abs(blocks[k]['rect'][0] - x0) < 1.3 * size
                 and blocks[k]['rect'][2] - blocks[k]['rect'][0] > width * .7)
        column_top = y0
        for row in sorted(above, key=lambda a: -a[3]):
            if column_top - row[3] > 1.6 * size:
                if not any(row[3] - .35 * size < blocks[k]['rect'][1] < column_top and (k in insets or
                           (prose[k] and (texts[k].istitle() or HYPHEN.search(texts[k]))
                            and blocks[k]['size'] < 1.4 * size)) for k in same):
                    top = max(top, row[3])
                    break
            column_top = min(column_top, row[1])
        best = None
        for j, other in enumerate(blocks):
            ox0, oy0, ox1, oy1 = other['rect']
            if j == i or j in taken or not prose[j]:
                continue
            adjacent = j == nearest and abs(oy0 - y1) < size * .6
            tolerance = (.25 if hyphen else .17) if adjacent else .1
            # Very short terminal lines often have oversized OCR boxes.
            tail = (adjacent and len(other['lines']) == 1 and continues(other) == 2
                    and abs(ox0 - x0) < size and ox1 < x1 and texts[j].endswith('.'))
            if abs(other['size'] - size) > (.6 if tail else tolerance) * size:
                continue
            if block.get('fonts') and other.get('fonts') and set(block['fonts']).isdisjoint(other['fonts']):
                continue
            start = continues(other)
            if adjacent and text.count('"') % 2 and '"' in texts[j]:
                start = 2  # a quoted title can straddle differently sized OCR boxes
            if (honorific and re.match(r'[A-Z][a-z]+', texts[j])) or re.match(r'\d{4} ', texts[j]):
                start = 2
            if not start or (start == 1 and (hyphen or (len(block['lines']) < 2 and not text[-1].isupper()))):
                continue
            if j == nearest and start == 2 and (tail or abs(x1 - ox1) < 2 * size) and y0 < oy0:
                if oy0 < y1 + 1.5 * size:
                    key = (0, oy0)  # change of indent
                elif abs(x0 - ox0) < 1.3 * size and (len(block['lines']) > 1 or hyphen or insets):
                    # Across a photo, require aligned edges and prefer a clear next column.
                    interrupted = any(y1 < blocks[k]['rect'][1] < oy0 and (k in insets or k not in full)
                                      for k in below)
                    key = (0 if interrupted else 2, oy0)
                else:
                    continue
            elif (0 < ox0 - x1 < 4 * size and top - 1.5 * size <= oy0 < y1
                  and (abs(ox1 - ox0 - width) < .3 * width or (start == 2 and len(other['lines']) == 1))):
                if start == 1 and any(b['size'] > 1.3 * size and abs(b['rect'][0] - ox0) < size
                                      and 0 <= oy0 - b['rect'][3] < size for b in blocks):
                    continue  # a new section under its own heading
                if not hyphen and (clue_list(block, text) or clue_list(other, texts[j])):
                    continue  # numbered clues should not continue into a different list
                if not hyphen and len(other['lines']) == 1 and ox1 - ox0 < width * .25:
                    continue
                if (nearest is not None and prose[nearest] and not hyphen
                        and blocks[nearest]['rect'][1] < y1 + .85 * size):
                    continue
                if any(head[2] > ox0 and oy0 < head[3] - size for head in heads):
                    continue
                # The first paragraph of a column may have a short last line; do not
                # skip a full paragraph above it to find a lowercase word further down.
                if any(k != j and prose[k] and abs(b['size'] - size) < .18 * size
                       and b['rect'][2] - b['rect'][0] < width * 1.4
                       and abs(b['rect'][0] - ox0) < 1.25 * size and 0 < oy0 - b['rect'][1]
                       and oy0 - b['rect'][3] < size for k, b in enumerate(blocks)):
                    continue
                # Prefer a mid-sentence start to an unindented new paragraph.
                if start == 1 and (len(texts[j]) < 30 or '@' in texts[j] or ox1 - ox0 < .9 * width
                                   or re.match(r'^[A-Z]{3,}—[A-Z][a-z]+\. ', texts[j])):
                    continue
                # A second photo midway down a running column can have a caption
                # and a continuation of its own. Prefer a start above that photo.
                caption = any(CREDIT.search(texts[k]) and 0 <= oy0 - b['rect'][3] < 6 * size
                              and shares_column(other['rect'], b['rect']) and any(
                                  prose[m] and top < prev['rect'][1] < b['rect'][1]
                                  and abs(prev['rect'][0] - ox0) < size and len(prev['lines']) >= 3
                                  for m, prev in enumerate(blocks)) for k, b in enumerate(blocks))
                key = (1, caption, -start, -oy0)
            else:
                continue
            if best is None or key < best[0]:
                best = (key, j)
        if best:
            following[i] = best[1]
            taken.add(best[1])
    chains = []
    for i in range(len(blocks)):
        if i not in taken:
            chain = [i]
            while chain[-1] in following and following[chain[-1]] not in chain:
                chain.append(following[chain[-1]])
            chains.append(chain)
    return chains


def translatable(text):
    return bool(re.search(r'[A-Za-z]{2,}', text))


def reading_order(blocks, chains):
    """Group nearby left edges, allowing an em of indentation within a column."""
    starts = [blocks[chain[0]] for chain in chains]
    columns = []
    for i in sorted(range(len(starts)), key=lambda k: starts[k]['rect'][0]):
        block = starts[i]
        if columns:
            first = starts[columns[-1][0]]
            if block['rect'][0] - first['rect'][0] <= min(first['size'], block['size']):
                columns[-1].append(i)
                continue
        columns.append([i])
    for column in columns:
        yield from sorted(column, key=lambda k: starts[k]['rect'][1])


PAGE_NOTE = re.compile(r'(Continued on Page|Continued from Page|From Page|PAGES?) ([A-Z]\d{1,3}(?:[-–]\d{1,3})?)\.?$',
                       re.I)


def page_note(text):
    match = PAGE_NOTE.fullmatch(text)
    if not match:
        return None
    label, number = match.groups()
    prefix = '下转' if ' on ' in label.lower() else '上接' if 'from' in label.lower() else ''
    return f'{prefix}{number.upper()}版'


def newspaper_blocks(blocks):
    """Leave photographic lettering and dense identifier tables in the scan."""
    serial = re.compile(r'\b(?=[A-Z0-9]*[A-Z])(?=[A-Z0-9]*\d)[A-Z0-9]{14,}\b', re.I)
    texts = [block_text(b) for b in blocks]
    if not blocks:
        return
    logo_size = max(8, 1.6 * median(b['size'] for b in blocks))
    paper = median(max(b.get('background', (1,))) for b in blocks)
    identifiers = {i: blocks[i]['rect'] for i, text in enumerate(texts) if serial.search(text)}
    abbreviations = {i for i, text in enumerate(texts) if re.fullmatch(r'[A-Z]{2,5}\.', text)}
    # Keep the rows of temperatures, forecast codes and city names aligned.
    pair = re.compile(r'\b\d{1,3}\s*/\s*-?\d{1,3}\b')
    forecasts = [b['rect'] for b, t in zip(blocks, texts) if len(pair.findall(t)) >= 3]
    bands = [b['rect'] for b, t in zip(blocks, texts) if re.fullmatch(r'-?\d{0,2}0s', t)]
    for i, block in enumerate(blocks):
        x, y, right, bottom = block['rect']
        size, text = block['size'], texts[i]
        width = right - x
        # Short lettering on products and signs can be quite sharp on a flat background.
        if block.get('photo') or (size >= logo_size and width < 6.3 * size
                                  and max(block.get('background', (1,))) < paper - .09
                                  and not text.lower().startswith('by ')
                                  and re.fullmatch(r'[A-Za-z ]{2,22}', text)):
            continue
        if len(abbreviations) >= 8 and i in abbreviations and width < 4 * size:
            continue
        if len(forecasts) >= 6:
            if width < 10 * size and any(max(x - r, l - right) < 6 * size and min(bottom, d) > max(y, t)
                                         for l, t, r, d in forecasts):
                continue
            # Temperature bands (40s, 50s...) are often misread as ages or decades.
            if width < 12 * size and len(text) <= 55:
                if pair.search(text):
                    continue
                if len(bands) >= 6 and any(size <= 2 * (d - t) and max(x - r, l - right, y - d, t - bottom)
                                           < 8 * min(size, d - t) for l, t, r, d in bands):
                    continue
        if len(identifiers) >= 4:
            reach = 10 * block['size']
            codes = width < reach and re.fullmatch(r'[A-Z0-9 /-]+', text)
            if i in identifiers or (codes and any(max(x - r, l - right, y - d, t - bottom) < reach
                                                  for l, t, r, d in identifiers.values())):
                continue
        yield i


def split_paragraph(text):
    """Keep every character; prefer a complete sentence, then a word, then a hard cut."""
    start = 0
    while len(text) - start > MAX_BATCH_CHARS:
        end = start + MAX_BATCH_CHARS
        for boundary in BREAKS:
            cuts = [m.end() for m in boundary.finditer(text, start, end)
                    if m.end() >= start + MAX_BATCH_CHARS // 2]
            if cuts:
                end = cuts[-1]
                break
        yield text[start:end]
        start = end
    yield text[start:]


def translate_tasks(plans, todo, client, on_line, cancel_event, progress):
    # One slot per piece, even if workers finish in reverse order. Layout still
    # sees one paragraph per chain, never a separate box for each piece.
    batches, current, size = [], [], 0
    pieces = {}
    split_count = 0
    for page, i in todo:
        parts = list(split_paragraph(plans[page][1][i]))
        pieces[page, i] = parts
        split_count += len(parts) > 1
        for j, part in enumerate(parts):
            if not part.strip():
                continue
            if current and (current[-1][0] != page or size + len(part) > MAX_BATCH_CHARS
                            or len(current) >= MAX_BATCH_BLOCKS):
                batches.append(current)
                current, size = [], 0
            current.append((page, i, j))
            size += len(part)
    if current:
        batches.append(current)
    if split_count:
        on_line(f'   预拆分 {split_count} 个长段（每批正文 ≤ {MAX_BATCH_CHARS} 字符）')
    on_line(f'▶ 按段落翻译文字（{len(todo)} 段，{len(batches)} 批）')
    results = translate_all(client, [[[pieces[p, i][j]] for p, i, j in batch] for batch in batches],
                            cancel_event, on_line, progress)
    for batch, translated in zip(batches, results, strict=True):
        for (page, i, j), (text,) in zip(batch, translated, strict=True):
            parts = pieces[page, i]
            if text.strip() and text != parts[j]:
                parts[j] = text.strip()
    for (page, i), parts in pieces.items():
        plans[page][2][i] = ''.join(parts).strip()


def translate_pages(pages, client, on_line, cancel_event, progress=(10, 90), deferred=None):
    """Per page [chains, source texts, translated texts], one text per chain of link_columns.

    Pages supplied together share a batch queue. OCR can also supply one page at a time."""
    plans, todo = [], []
    for number, page in enumerate(pages):
        check_cancelled(cancel_event)
        blocks = page['blocks']
        if getattr(client, 'template', None) == 'magazine':
            keep = list(newspaper_blocks(blocks))
            chains = [[keep[i] for i in chain] for chain in link_columns([blocks[i] for i in keep])]
        else:
            chains = link_columns(blocks)
        texts = [join_lines(line for i in chain for _, line in page['blocks'][i]['lines']) for chain in chains]
        translated = [page_note(text) or text for text in texts]
        plans.append([chains, texts, translated])
        # Wait for the matching printed page before sending broken word pairs.
        held = set()
        if deferred is not None:
            for note in texts:
                if not re.fullmatch(r'(?:Continued on|From) Page [A-Z]\d+', note):
                    continue
                left = note.startswith('Continued')
                k = turn_fragments(page, plans[-1], note, left)
                if k is not None and (HYPHEN.search(texts[k]) if left else texts[k][:1].islower()):
                    if translatable(texts[k]) and not page_note(texts[k]):
                        held.add(k)
                        deferred.add((page['index'], k))
        # Keep neighbouring paragraphs of a column together in the model's context.
        todo += [(number, i) for i in reading_order(page['blocks'], chains)
                 if i not in held and translated[i] == texts[i] and translatable(texts[i])]
    linked = sum(len(chain) > 1 for chains, _, _ in plans for chain in chains)
    if linked:
        on_line(f'   已接续 {linked} 处跨栏断开的段落，按段处理')
    translate_tasks(plans, todo, client, on_line, cancel_event, progress)
    return plans


def tokens(text):
    """Keep Latin words, numbers and closing punctuation together when possible."""
    units = []
    for unit in re.findall(r"[A-Za-z0-9][A-Za-z0-9.,'’%$:/@&+\-]*|.", text):
        if units and (unit in NO_LINE_START or unit.isspace() or units[-1][-1] in '（《「『“‘('):
            units[-1] += unit
        else:
            units.append(unit)
    return units


def wrap(text, font, size, width):
    lines, line, used = [], '', 0.0
    for token in tokens(text):
        length = font.text_length(token, fontsize=size)
        if line and used + length > width:
            lines.append(line.rstrip())
            line, used = '', 0.0
        if length > width:  # an unbreakable URL or identifier in a narrow column
            for char in token:
                advance = font.text_length(char, fontsize=size)
                if line and used + advance > width:
                    lines.append(line.rstrip())
                    line, used = '', 0.0
                if not line and char.isspace():
                    continue
                line, used = line + char, used + advance
        else:
            line, used = line + token, used + length
    if line.strip():
        lines.append(line.rstrip())
    return lines


def flow(text, blocks, font):
    """Divide at token boundaries in proportion to original ink widths, without rejoining wrapped lines."""
    if len(blocks) == 1:
        return [text]
    units = tokens(text)
    advances = [font.text_length(unit, fontsize=1) for unit in units]
    widths = [sum(rect[2] - rect[0] for rect, line in b['lines'] if line) for b in blocks]
    ratio = sum(advances) / max(1, sum(widths))
    parts, start, end = [], 0, 0
    target = used = 0
    for i, width in enumerate(widths[:-1]):
        target += width * ratio
        limit = max(start + 1, len(units) - (len(blocks) - i - 1))
        while end < min(limit, len(units)) and (end == start or used + advances[end] / 2 <= target):
            used += advances[end]
            end += 1
        parts.append(''.join(units[start:end]).strip())
        start = end
    return parts + [''.join(units[start:]).strip()]


def fit_scale(block, text, font):
    """Largest scale (<=1) at which the translation fits the block plus the free space below it."""
    x0, y0, x1, y1 = block['rect']
    height = y1 - y0 + block['free_below']
    if height <= 0 or x1 <= x0 or not text:
        return 1.
    scale = 1.0
    if len(block['lines']) == 1 and block['lines'][0][1].startswith(('BY ', 'By ')):
        length = font.text_length(text, fontsize=block['size'])
        scale = max(MIN_SCALE, min(1., (x1 - x0) / max(length, 1)))
    while scale > LABEL_FLOOR:
        size = block['size'] * scale
        lines = wrap(text, font, size, x1 - x0)
        if size <= x1 - x0 and (len(lines) * LINE_HEIGHT - (LINE_HEIGHT - 1)) * size <= height:
            return scale
        scale = round(scale - .05, 2)
    return LABEL_FLOOR


def uniform_scales(blocks, texts, font):
    """Blocks of one style share the scale most of them need, so body text keeps one size."""
    need = [fit_scale(block, text, font) for block, text in zip(blocks, texts)]
    shared = {}
    for block, scale in zip(blocks, need):
        shared.setdefault(block['size'], []).append(scale)
    common = {size: sorted(values)[len(values) // 4] for size, values in shared.items()}  # 25th percentile
    return [min(scale, max(MIN_SCALE, common[block['size']])) for block, scale in zip(blocks, need)]


def layout_box(block, blocks):
    """OCR boxes include padding; the next paragraph can start inside that padding."""
    x0, y0, x1, y1 = block['rect']
    bottom = y1 + block['free_below']
    for other in blocks:
        left, top, right, _ = other['rect']
        if top > y0 + block['size'] * .5 and min(right, x1) - max(left, x0) > .25 * (x1 - x0):
            bottom = min(bottom, top - .08 * block['size'])
    return dict(block, free_below=bottom - y1)


def cover_scan(page, blocks):
    # Finish all masks before drawing any Chinese: adjacent OCR boxes often overlap.
    masks = page.new_shape()
    for block in blocks:
        for (x0, y0, x1, y1), _ in block['lines']:
            pad = min(.4, (y1 - y0) * .06)
            masks.draw_rect((x0 - pad, y0 - pad, x1 + pad, y1 + pad))
        masks.finish(color=None, fill=block['background'])
    masks.commit()


def draw(page, block, text, scale, font_name, font):
    x0, y0, x1, y1 = block['rect']
    size = block['size'] * scale
    lines = wrap(text, font, size, x1 - x0)
    # Short blocks (headlines, labels) stay vertically centred on the original text.
    total = len(lines) * size * LINE_HEIGHT - size * (LINE_HEIGHT - 1)
    top = y0 + max(0.0, (y1 + min(0, block['free_below']) - y0 - total) / 2) if len(block['lines']) == 1 else y0
    for number, line in enumerate(lines):
        baseline = top + size * 0.88 + number * size * LINE_HEIGHT
        x = x0
        if len(block['lines']) == 1 and (size >= 16 or block['lines'][0][1].startswith(('BY ', 'By '))):
            x += max(0, (x1 - x0 - font.text_length(line, fontsize=size)) / 2)
        angle = block.get('rotate', 0)
        if angle == 180:
            x, baseline = x0 + x1 - x, y0 + y1 - baseline
        page.insert_text((x, baseline), line, fontsize=size, fontname=font_name, color=block['color'], rotate=angle)


def turn_fragments(page, plan, marker, before):
    """The single prose block immediately above/below a unique printed turn notice."""
    chains, texts, _ = plan
    notices = [j for j, text in enumerate(texts) if text.lower() == marker.lower()]
    if len(notices) != 1:
        return None
    blocks = page['blocks']
    x, y, right, bottom = blocks[chains[notices[0]][0]]['rect']
    for j, chain in enumerate(chains):
        block = blocks[chain[-1 if before else 0]]
        x0, y0, x1, y1 = block['rect']
        gap = y - y1 if before else y0 - bottom
        if x0 < (x + right) / 2 < x1 and -.35 * block['size'] < gap < 1.5 * block['size']:
            return j
    return None


def join_turn_words(pages, plans, client, font, on_line, cancel_event, deferred=None):
    """A broken word and reciprocal printed references are required; never infer a story by proximity alone."""
    joined = set()
    by_index = {p['index']: i for i, p in enumerate(pages)}
    for target, (page, plan) in enumerate(zip(pages, plans)):
        for note in plan[1]:
            match = re.fullmatch(r'From Page ([A-Z])(\d+)', note)
            if not match:
                continue
            section, number = match.groups()
            ids = [t for chain, t in zip(plan[0], plan[1]) if re.fullmatch(section + r'\d+', t)
                   and page['blocks'][chain[0]]['rect'][1] < 30]
            if len(ids) != 1:
                continue
            distance = int(ids[0][1:]) - int(number)
            source = by_index.get(page['index'] - distance)
            if source is None or distance <= 0:
                continue
            left = plans[source]
            a = turn_fragments(pages[source], left, 'Continued on Page ' + ids[0], True)
            b = turn_fragments(page, plan, note, False)
            if a is None or b is None or not HYPHEN.search(left[1][a]) or not plan[1][b][:1].islower():
                continue
            pair = {(pages[source]['index'], a), (page['index'], b)}
            if deferred is not None:
                if not pair <= deferred or joined & pair:
                    continue
            elif left[1][a] == left[2][a] or plan[1][b] == plan[2][b]:
                continue
            check_cancelled(cancel_event)
            text = join_lines([left[1][a], plan[1][b]])
            if len(text) > MAX_BATCH_CHARS:
                continue
            translated = client.translate([[text]], optional=True)[0][0]
            if translated and translated != text:
                blocks = [dict(lines=[line for k in chain for line in p['blocks'][k]['lines']])
                          for p, chain in ((pages[source], left[0][a]), (page, plan[0][b]))]
                parts = flow(translated, blocks, font)
                if all(parts):
                    left[2][a], plan[2][b] = parts
                    joined.update(pair)
                    on_line(f'   已接续转版断词：{section}{number} → {ids[0]}')
    if deferred and deferred - joined:
        todo = [(by_index[p], i) for p, i in sorted(deferred - joined)]
        on_line('▶ 未匹配的转版片段，按原段翻译')
        translate_tasks(plans, todo, client, on_line, cancel_event, None)
    return joined


def typeset(pdf_path, ocr_pages, client, font_path, destination, on_line, cancel_event=None,
            progress=(10, 95), prepared=None, review=None, deferred=None):
    import pymupdf as fitz
    font = fitz.Font(fontfile=str(font_path)) if font_path else fitz.Font('china-s')
    low, high = progress
    translated_at = low
    prepared = dict(prepared or {})
    remaining = [page for page in ocr_pages if page['index'] not in prepared]
    if remaining:
        translated_at = low + (high - low) * .9
        pending = translate_pages(remaining, client, on_line, cancel_event, (low, translated_at),
                                  deferred if getattr(client, 'template', None) == 'magazine' else None)
        prepared.update((page['index'], plan) for page, plan in zip(remaining, pending))
    plans = [prepared[page['index']] for page in ocr_pages]
    joined = set()
    if getattr(client, 'template', None) == 'magazine':
        joined = join_turn_words(ocr_pages, plans, client, font, on_line, cancel_event, deferred)
    if review is not None:
        if getattr(getattr(client, 'progress', None), 'failed', False):
            on_line('⚠ 主翻译未完成，暂不提交 AI 复核')
        else:
            review.run(ocr_pages, plans, font, joined, on_line, cancel_event)
    untouched = sum(source == translated for _, source, translated in plans if source)
    if untouched and getattr(getattr(client, 'progress', None), 'failed', False):
        on_line(f'⚠ {untouched} 页未翻译，保留原页面')
    with fitz.open(pdf_path) as doc:  # closed even on failure, so Windows can remove the work folder
        for page_number, (page_data, (chains, source, translated)) in enumerate(zip(ocr_pages, plans), 1):
            check_cancelled(cancel_event)
            on_line(f'@@PROGRESS {translated_at + (high - translated_at) * page_number / len(ocr_pages):.1f}')
            if source == translated:
                continue  # nothing was translated here: the page stays as it is
            blocks = page_data['blocks']
            label = f"第 {page_data['index'] + 1}/{len(doc)} 页 · "
            replacements = {}
            for chain, original, text in zip(chains, source, translated):
                if text == original:
                    continue  # preserve the actual source on a partial failure or unchanged label
                for i, part in zip(chain, flow(text, [blocks[i] for i in chain], font)):
                    replacements[i] = part
            blocks = [layout_box(blocks[i], blocks) for i in replacements]
            texts = list(replacements.values())
            on_line(f'▶ {label}正在排版')
            page = doc[page_data['index']]
            if page_data.get('native'):
                for block in blocks:
                    for (x0, y0, x1, y1), _ in block['lines']:
                        middle, half = (y0 + y1) / 2, (y1 - y0) / 4  # the middle band: never touches neighbours
                        page.add_redact_annot((x0, middle - half, x1, middle + half), fill=False)
                page.apply_redactions(images=0, graphics=0)
            else:
                cover_scan(page, blocks)
            font_name = 'china-s'
            if font_path:
                font_name = 'ocrzh'
                page.insert_font(fontname=font_name, fontfile=str(font_path))
            layer = page.new_shape()
            for block, text, scale in zip(blocks, texts, uniform_scales(blocks, texts, font)):
                draw(layer, block, text, scale, font_name, font)
            layer.commit()
        check_cancelled(cancel_event)
        on_line('▶ 正在嵌入字体并保存 PDF')
        doc.subset_fonts()
        doc.save(destination, garbage=3, deflate=True)
    return destination
