#!/usr/bin/env python3
"""Render customer-facing Markdown guides as styled standalone HTML pages.

The project intentionally depends only on the Python standard library, so this
module implements the small Markdown subset used by the docs/ customer guides
(headings, paragraphs, ordered/unordered lists, tables, blockquotes, fenced
code blocks, inline code, emphasis and links) and wraps the result in a
readable, responsive HTML template with proper font sizes and colours.

The same renderer is used by:
  * gui.py (local / public HTTP server: /docs/<name>.html)
  * deploy/build_pages.py (GitHub Pages static build: docs/<name>.html)
"""
import html
import re

GUIDE_TITLES = {
    'customer-frequency-plan-guide': {
        'title': '客户频率修改参考',
        'subtitle': 'Main Frequency (MT/s/Gbps) / Periods / DFS Levels',
    },
    'firmware-timing-replace-guide': {
        'title': '固件类型识别与 Timing Table 替换说明',
        'subtitle': 'SoC FIP / FWU_FIP / FWPK 与 GPU mode 完整 flash',
    },
    'training-odt-constraints': {
        'title': 'Training / ODT / MR 约束与字段定义',
        'subtitle': 'Training gate、PHY ODT、ODT/MR 寄存器映射与默认值',
    },
}

_GUIDE_ORDER = (
    'customer-frequency-plan-guide',
    'firmware-timing-replace-guide',
    'training-odt-constraints',
)


def guide_names():
    return tuple(_GUIDE_ORDER)


def _rewrite_href(url):
    """Turn local .md links into the rendered .html pages."""
    url = url.strip()
    if url.endswith('.md') and not re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:', url):
        return url[:-3] + '.html'
    return url


class _Renderer:
    def __init__(self, collect_toc=True):
        self.toc = []
        self._heading_seq = 0
        self._collect_toc = collect_toc

    # ---------- inline ----------
    def inline(self, text):
        tokens = []

        def stash(value):
            tokens.append(value)
            return '\x02%d\x03' % (len(tokens) - 1)

        text = text or ''
        # Inline code spans first so their content is never parsed as markup.
        text = re.sub(
            r'`([^`\n]+)`',
            lambda m: stash('<code>%s</code>' % html.escape(m.group(1))),
            text)

        def link_repl(m):
            label = html.escape(m.group(1))
            label = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', label)
            href = html.escape(_rewrite_href(m.group(2)), quote=True)
            return stash('<a href="%s" target="_blank" rel="noopener">%s</a>'
                         % (href, label))

        text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', link_repl, text)
        text = html.escape(text, quote=False)
        text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', text)
        text = re.sub(r'(?<!\*)\*([^*\n]+)\*(?!\*)', r'<em>\1</em>', text)
        for idx, value in enumerate(tokens):
            text = text.replace('\x02%d\x03' % idx, value)
        return text

    # ---------- block helpers ----------
    @staticmethod
    def _split_table_row(row):
        row = row.strip()
        if row.startswith('|'):
            row = row[1:]
        if row.endswith('|') and not row.endswith('\\|'):
            row = row[:-1]
        cells = re.split(r'(?<!\\)\|', row)
        return [c.replace('\\|', '|').strip() for c in cells]

    @staticmethod
    def _is_table_sep(line):
        cells = _Renderer._split_table_row(line)
        if not cells:
            return False
        return all(re.match(r'^:?-{3,}:?$', c.replace(' ', '')) for c in cells)

    @staticmethod
    def _is_block_start(lines, i):
        line = lines[i]
        stripped = line.lstrip()
        if not stripped:
            return True
        if stripped.startswith('```'):
            return True
        if re.match(r'^#{1,6}\s+', stripped):
            return True
        if re.match(r'^>\s?', stripped):
            return True
        if re.match(r'^([-+*]|\d+\.)\s+', stripped):
            return True
        if re.match(r'^(---+|\*\*\*+|___+)\s*$', stripped):
            return True
        if '|' in line and i + 1 < len(lines) and _Renderer._is_table_sep(lines[i + 1]):
            return True
        return False

    def _render_table(self, lines, i):
        header = self._split_table_row(lines[i])
        sep = self._split_table_row(lines[i + 1])
        aligns = []
        for cell in sep:
            cell = cell.replace(' ', '')
            if cell.startswith(':') and cell.endswith(':'):
                aligns.append('center')
            elif cell.endswith(':'):
                aligns.append('right')
            else:
                aligns.append('left')
        while len(aligns) < len(header):
            aligns.append('left')

        def cells_html(cells, tag):
            out = []
            for idx, cell in enumerate(cells):
                align = aligns[idx] if idx < len(aligns) else 'left'
                out.append('<%s style="text-align:%s">%s</%s>'
                           % (tag, align, self.inline(cell), tag))
            return ''.join(out)

        i += 2
        body_rows = []
        while i < len(lines) and lines[i].strip() and '|' in lines[i]:
            cells = self._split_table_row(lines[i])
            body_rows.append('<tr>%s</tr>' % cells_html(cells, 'td'))
            i += 1
        return (
            '<div class="table-wrap"><table>'
            '<thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>'
            % (cells_html(header, 'th'), ''.join(body_rows))
        ), i

    def _render_list(self, lines, i, item_indent=None):
        first = re.match(r'^(\s*)([-+*]|\d+\.)\s+(.*)$', lines[i])
        indent = len(first.group(1))
        ordered = bool(re.match(r'^\d+\.$', first.group(2)))
        tag = 'ol' if ordered else 'ul'
        items = []
        while i < len(lines):
            m = re.match(r'^(\s*)([-+*]|\d+\.)\s+(.*)$', lines[i])
            if not m or len(m.group(1)) != indent:
                break
            is_ordered = bool(re.match(r'^\d+\.$', m.group(2)))
            if is_ordered != ordered:
                break
            first_text = m.group(3)
            i += 1
            child_lines = []
            while i < len(lines):
                line = lines[i]
                if not line.strip():
                    j = i + 1
                    while j < len(lines) and not lines[j].strip():
                        j += 1
                    if j >= len(lines):
                        i = j
                        break
                    nxt = lines[j]
                    nm = re.match(r'^(\s*)([-+*]|\d+\.)\s+(.*)$', nxt)
                    if nm and len(nm.group(1)) == indent:
                        i = j
                        break
                    next_indent = len(nxt) - len(nxt.lstrip())
                    if next_indent > indent:
                        child_lines.append('')
                        i += 1
                        continue
                    i = j
                    break
                nm = re.match(r'^(\s*)([-+*]|\d+\.)\s+(.*)$', line)
                if nm:
                    ni = len(nm.group(1))
                    if ni <= indent:
                        break
                    child_lines.append(line)
                    i += 1
                    continue
                lindent = len(line) - len(line.lstrip())
                if lindent > indent:
                    child_lines.append(line)
                    i += 1
                    continue
                if not self._is_block_start(lines, i):
                    child_lines.append(line)
                    i += 1
                    continue
                break

            # Dedent continuation/nested blocks relative to the item content.
            nonblank = [l for l in child_lines if l.strip()]
            min_indent = min(
                (len(l) - len(l.lstrip()) for l in nonblank), default=0)
            dedented = [l[min_indent:] if l.strip() else '' for l in child_lines]

            first_parts = [first_text]
            rest = []
            for idx, line in enumerate(dedented):
                stripped = line.strip()
                is_special = (
                    not stripped or
                    re.match(r'^([-+*]|\d+\.)\s+', stripped) or
                    stripped.startswith('```') or
                    stripped.startswith('>') or
                    re.match(r'^#{1,6}\s+', stripped) or
                    re.match(r'^(---+|\*\*\*+|___+)\s*$', stripped) or
                    ('|' in line and idx + 1 < len(dedented) and
                     self._is_table_sep(dedented[idx + 1]))
                )
                if is_special:
                    rest = dedented[idx:]
                    break
                first_parts.append(stripped)
            first_html = self.inline(' '.join(first_parts))
            rest_html = ''
            if rest:
                rest_html, _ = self.render_blocks(rest, collect_toc=False)
                # A continued paragraph right after the first line reads better
                # without its own paragraph margin.
                if rest_html.startswith('<p>'):
                    rest_html = rest_html[3:]
                    if rest_html.endswith('</p>'):
                        rest_html = rest_html[:-4]
            items.append('<li>%s%s</li>' % (first_html, rest_html))
        return '<%s>%s</%s>' % (tag, ''.join(items), tag), i

    def _render_blockquote(self, lines, i):
        quoted = []
        while i < len(lines):
            line = lines[i]
            if not re.match(r'^\s*>', line):
                break
            stripped = line.lstrip()
            stripped = stripped[1:]
            if stripped.startswith(' '):
                stripped = stripped[1:]
            quoted.append(stripped)
            i += 1
        body, _ = self.render_blocks(quoted, collect_toc=False)
        return '<blockquote>%s</blockquote>' % body, i

    def render_blocks(self, lines, collect_toc=True):
        out = []
        i = 0
        total = len(lines)
        while i < total:
            line = lines[i]
            if not line.strip():
                i += 1
                continue
            stripped = line.lstrip()
            # Fenced code block
            fence = re.match(r'^```\s*([\w+-]*)\s*$', stripped)
            if fence:
                lang = fence.group(1)
                code_lines = []
                i += 1
                while i < total and not lines[i].lstrip().startswith('```'):
                    code_lines.append(lines[i])
                    i += 1
                if i < total:
                    i += 1
                cls = ' class="language-%s"' % html.escape(lang) if lang else ''
                out.append('<pre><code%s>%s</code></pre>'
                           % (cls, html.escape('\n'.join(code_lines))))
                continue
            # Heading
            hm = re.match(r'^(#{1,6})\s+(.*?)\s*#*\s*$', stripped)
            if hm:
                level = len(hm.group(1))
                raw_title = hm.group(2).strip()
                self._heading_seq += 1
                anchor = 'sec-%d' % self._heading_seq
                title_html = self.inline(raw_title)
                out.append('<h%d id="%s">%s</h%d>'
                           % (level, anchor, title_html, level))
                if collect_toc and self._collect_toc and level in (2, 3):
                    plain = re.sub(r'`([^`]*)`', r'\1', raw_title)
                    plain = re.sub(r'\*+([^*]+)\*+', r'\1', plain)
                    self.toc.append((level, anchor, plain))
                i += 1
                continue
            # Horizontal rule
            if re.match(r'^(---+|\*\*\*+|___+)\s*$', stripped):
                out.append('<hr>')
                i += 1
                continue
            # Table
            if ('|' in line and i + 1 < total and
                    self._is_table_sep(lines[i + 1])):
                table_html, i = self._render_table(lines, i)
                out.append(table_html)
                continue
            # Blockquote
            if re.match(r'^\s*>', line):
                quote_html, i = self._render_blockquote(lines, i)
                out.append(quote_html)
                continue
            # List
            if re.match(r'^\s*([-+*]|\d+\.)\s+', line):
                list_html, i = self._render_list(lines, i)
                out.append(list_html)
                continue
            # Paragraph: gather until blank or next block start.
            para = [line.strip()]
            i += 1
            while i < total and lines[i].strip():
                if self._is_block_start(lines, i):
                    break
                para.append(lines[i].strip())
                i += 1
            out.append('<p>%s</p>' % self.inline(' '.join(para)))
        return '\n'.join(out), i


def markdown_to_html(text):
    renderer = _Renderer(collect_toc=True)
    body, _ = renderer.render_blocks(text.replace('\r\n', '\n').split('\n'))
    return body, renderer.toc


_DOC_CSS = """
:root {
  --bg: #eef3fa;
  --surface: #ffffff;
  --text: #1f2937;
  --muted: #5b6474;
  --primary: #1d4ed8;
  --primary-dark: #0f3d6e;
  --accent: #0f766e;
  --border: #dbe4f0;
  --code-bg: #eef2ff;
  --code-text: #9d174d;
  --pre-bg: #0f172a;
  --pre-text: #e2e8f0;
  --table-head: #163a6b;
  --table-zebra: #f6f9ff;
  --quote-bg: #eff6ff;
  --quote-border: #3b82f6;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  background: linear-gradient(180deg, #e8f0fb 0, var(--bg) 280px);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans SC",
               "PingFang SC", "Microsoft YaHei", "Helvetica Neue", Arial, sans-serif;
  font-size: 16px;
  line-height: 1.82;
}
a { color: var(--primary); text-decoration: none; }
a:hover { color: #be123c; text-decoration: underline; }
.doc-hero {
  background: linear-gradient(120deg, #0f2f57 0%, #155e9c 55%, #0f766e 100%);
  color: #fff;
  padding: 30px 20px 34px;
  box-shadow: 0 4px 18px rgba(15, 47, 87, 0.18);
}
.doc-hero-inner {
  max-width: 1180px;
  margin: 0 auto;
}
.doc-hero .eyebrow {
  margin: 0 0 8px;
  font-size: 13px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: #bfdbfe;
}
.doc-hero h1 {
  margin: 0 0 8px;
  padding: 0;
  border: 0;
  background: none;
  color: #fff;
  font-size: 30px;
  line-height: 1.3;
  font-weight: 700;
  text-shadow: 0 1px 2px rgba(0,0,0,0.18);
}
.doc-hero .subtitle {
  margin: 0;
  color: #dbeafe;
  font-size: 15px;
}
.doc-nav {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 10px;
  margin-top: 20px;
  font-size: 14px;
}
.doc-nav a {
  display: inline-block;
  padding: 6px 12px;
  border-radius: 999px;
  background: rgba(255,255,255,0.14);
  border: 1px solid rgba(255,255,255,0.35);
  color: #fff;
}
.doc-nav a:hover { background: rgba(255,255,255,0.26); text-decoration: none; }
.doc-nav a.active { background: #fff; color: var(--primary-dark); font-weight: 600; }
.doc-layout {
  max-width: 1180px;
  margin: 28px auto 48px;
  padding: 0 20px;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 24px;
  align-items: start;
}
.doc-layout.has-toc { grid-template-columns: 250px minmax(0, 1fr); }
.doc-toc {
  position: sticky;
  top: 18px;
  max-height: calc(100vh - 36px);
  overflow: auto;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 14px;
  font-size: 14px;
  box-shadow: 0 2px 10px rgba(15, 47, 87, 0.06);
}
.doc-toc h2 {
  margin: 0 0 10px;
  padding: 0;
  border: 0;
  background: none;
  font-size: 15px;
  color: var(--primary-dark);
}
.doc-toc ul { list-style: none; margin: 0; padding: 0; }
.doc-toc li { margin: 0; }
.doc-toc li a {
  display: block;
  padding: 5px 8px;
  border-left: 2px solid transparent;
  border-radius: 4px;
  color: #334155;
  line-height: 1.45;
}
.doc-toc li a:hover { background: #eff6ff; color: var(--primary); text-decoration: none; }
.doc-toc li.toc-h3 a { padding-left: 20px; font-size: 13px; color: var(--muted); }
.doc-content {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 38px 42px 40px;
  box-shadow: 0 6px 24px rgba(15, 47, 87, 0.08);
  min-width: 0;
}
.doc-content > :first-child { margin-top: 0; }
.doc-content h1 {
  display: none;
}
.doc-content h2 {
  margin: 34px 0 14px;
  padding: 6px 0 6px 13px;
  border-left: 5px solid var(--primary);
  background: linear-gradient(90deg, #eff6ff, #ffffff);
  color: var(--primary-dark);
  font-size: 23px;
  line-height: 1.4;
  font-weight: 700;
  border-radius: 0 6px 6px 0;
}
.doc-content h3 {
  margin: 26px 0 10px;
  color: var(--accent);
  font-size: 19px;
  line-height: 1.45;
  font-weight: 700;
}
.doc-content h4 {
  margin: 20px 0 8px;
  color: #334155;
  font-size: 17px;
}
.doc-content p { margin: 12px 0; }
.doc-content strong { color: #0f172a; font-weight: 700; }
.doc-content em { color: #7c2d12; }
.doc-content ul, .doc-content ol { margin: 10px 0 14px; padding-left: 26px; }
.doc-content li { margin: 6px 0; }
.doc-content li > ul, .doc-content li > ol { margin: 6px 0 4px; }
.doc-content code {
  background: var(--code-bg);
  color: var(--code-text);
  border: 1px solid #dbe3ff;
  border-radius: 4px;
  padding: 1px 5px;
  font-family: "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace;
  font-size: 0.89em;
  overflow-wrap: anywhere;
}
.doc-content pre {
  margin: 14px 0 18px;
  padding: 16px 18px;
  background: var(--pre-bg);
  color: var(--pre-text);
  border-radius: 9px;
  overflow-x: auto;
  line-height: 1.6;
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.06);
}
.doc-content pre code {
  background: transparent;
  color: inherit;
  border: 0;
  padding: 0;
  font-size: 13.5px;
  white-space: pre;
  overflow-wrap: normal;
}
.doc-content blockquote {
  margin: 14px 0 18px;
  padding: 10px 16px;
  background: var(--quote-bg);
  border-left: 4px solid var(--quote-border);
  border-radius: 0 8px 8px 0;
  color: #334155;
}
.doc-content blockquote p { margin: 7px 0; }
.doc-content blockquote ul, .doc-content blockquote ol { margin: 6px 0; }
.doc-content hr {
  border: 0;
  height: 1px;
  margin: 28px 0;
  background: linear-gradient(90deg, var(--border), transparent);
}
.doc-content .table-wrap {
  margin: 14px 0 20px;
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: 10px;
}
.doc-content table {
  width: 100%;
  border-collapse: collapse;
  font-size: 14.5px;
  line-height: 1.65;
}
.doc-content thead th {
  background: var(--table-head);
  color: #fff;
  font-weight: 600;
  text-align: left;
  padding: 10px 12px;
  white-space: nowrap;
  border-bottom: 2px solid #0f2f57;
}
.doc-content tbody td {
  padding: 10px 12px;
  vertical-align: top;
  border-top: 1px solid var(--border);
}
.doc-content tbody tr:nth-child(even) { background: var(--table-zebra); }
.doc-content tbody tr:hover { background: #eef6ff; }
.doc-content td code { white-space: normal; }
.doc-footer {
  max-width: 1180px;
  margin: 0 auto 36px;
  padding: 0 20px;
  color: var(--muted);
  font-size: 13px;
  text-align: center;
}
@media (max-width: 900px) {
  .doc-layout.has-toc { grid-template-columns: minmax(0, 1fr); }
  .doc-toc { position: static; max-height: none; }
  .doc-content { padding: 26px 20px 28px; }
  .doc-hero h1 { font-size: 24px; }
  .doc-content h2 { font-size: 21px; }
  .doc-content h3 { font-size: 18px; }
}
@media print {
  body { background: #fff; }
  .doc-hero { background: #fff; color: #000; box-shadow: none; padding: 0 0 12px; }
  .doc-hero h1 { color: #000; text-shadow: none; }
  .doc-hero .eyebrow, .doc-hero .subtitle { color: #333; }
  .doc-nav, .doc-toc { display: none; }
  .doc-layout, .doc-layout.has-toc { display: block; margin: 0; padding: 0; }
  .doc-content { border: 0; box-shadow: none; padding: 0; }
  .doc-content .table-wrap { overflow: visible; }
}
"""


def render_document(doc_name, markdown_text):
    """Return a complete styled HTML document for a customer guide."""
    info = GUIDE_TITLES.get(doc_name, {
        'title': doc_name,
        'subtitle': 'DDR Timing Table Generator documentation',
    })
    body, toc = markdown_to_html(markdown_text)
    nav_links = []
    for name in _GUIDE_ORDER:
        title = GUIDE_TITLES[name]['title']
        active = ' class="active"' if name == doc_name else ''
        nav_links.append('<a%s href="./%s.html">%s</a>'
                         % (active, html.escape(name), html.escape(title)))
    nav_links.append('<a href="../index.html">&larr; 返回工具 / Back to Tool</a>')

    toc_html = ''
    layout_class = 'doc-layout'
    if len(toc) >= 3:
        layout_class += ' has-toc'
        toc_items = []
        for level, anchor, title in toc:
            cls = ' class="toc-h3"' if level == 3 else ''
            toc_items.append('<li%s><a href="#%s">%s</a></li>'
                             % (cls, anchor, html.escape(title)))
        toc_html = ('<aside class="doc-toc"><h2>目录</h2><ul>%s</ul></aside>'
                    % ''.join(toc_items))

    return ''.join((
        '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n',
        '<meta charset="utf-8">\n',
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n',
        '<title>%s - DDR Timing Table Generator</title>\n' % html.escape(info['title']),
        '<style>%s</style>\n' % _DOC_CSS,
        '</head>\n<body>\n',
        '<header class="doc-hero"><div class="doc-hero-inner">',
        '<p class="eyebrow">DDR Timing Table Generator · Customer Documentation</p>',
        '<h1>%s</h1>' % html.escape(info['title']),
        '<p class="subtitle">%s</p>' % html.escape(info['subtitle']),
        '<nav class="doc-nav">%s</nav>' % ''.join(nav_links),
        '</div></header>\n',
        '<div class="%s">' % layout_class,
        toc_html,
        '<main class="doc-content">%s</main>' % body,
        '</div>\n',
        '<footer class="doc-footer">DDR Timing Table Generator · '
        'rendered from docs/%s.md</footer>\n' % html.escape(doc_name),
        '</body>\n</html>\n',
    ))


def render_guide_file(doc_name, docs_dir):
    """Read docs/<doc_name>.md and return the styled HTML document."""
    import os
    path = os.path.join(docs_dir, doc_name + '.md')
    with open(path, 'r', encoding='utf-8') as f:
        return render_document(doc_name, f.read())
