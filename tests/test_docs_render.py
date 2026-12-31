"""Tests for the dependency-free Markdown -> styled HTML guide renderer."""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import docs_render  # noqa: E402


class MarkdownRenderTests(unittest.TestCase):
    def test_inline_formatting_escaping_and_links(self):
        md = ('Text **bold** and `a < b && c` plus *em* and '
              '[Guide](customer-frequency-plan-guide.md) and '
              '[web](https://example.com/a?x=1&y=2) '
              'with raw <script>alert(1)</script>.')
        html, toc = docs_render.markdown_to_html(md)
        self.assertIn('<strong>bold</strong>', html)
        self.assertIn('<code>a &lt; b &amp;&amp; c</code>', html)
        self.assertIn('<em>em</em>', html)
        self.assertIn('href="customer-frequency-plan-guide.html"', html)
        self.assertIn('href="https://example.com/a?x=1&amp;y=2"', html)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html)
        self.assertNotIn('<script>', html)
        self.assertEqual(toc, [])

    def test_headings_toc_tables_lists_quotes_and_code(self):
        md = '''# Guide Title

Intro paragraph
wrapped over two lines.

## 1. Section One

| Field | Value | Note |
|---|---:|---|
| `phy_odt` | **7** | ok |
| `otd_ck` | 1 | *note* |

> **Warning**: quote line
> - item A
> - item B

### 1.1 Sub Section

1. first
2. second
   - nested one
   - nested two

```c
int zq = 5; // code stays raw
```

---

## 2. Section Two

- top item
  continuing text
  - child item
'''
        html, toc = docs_render.markdown_to_html(md)
        self.assertIn('<h1 id="sec-1">Guide Title</h1>', html)
        self.assertIn('<h2 id="sec-2">1. Section One</h2>', html)
        self.assertIn('<h3 id="sec-3">1.1 Sub Section</h3>', html)
        self.assertEqual([t[2] for t in toc],
                         ['1. Section One', '1.1 Sub Section', '2. Section Two'])
        self.assertIn('<div class="table-wrap"><table>', html)
        self.assertIn('<th style="text-align:right">Value</th>', html)
        self.assertIn('<td style="text-align:right"><strong>7</strong></td>', html)
        self.assertIn('<blockquote>', html)
        self.assertIn('<li>item A</li>', html)
        self.assertIn('<ol>', html)
        self.assertIn('<ul>', html)
        self.assertIn('<li>nested one</li>', html)
        self.assertIn('<pre><code class="language-c">int zq = 5; // code stays raw</code></pre>', html)
        self.assertIn('<hr>', html)
        self.assertIn('continuing text', html)
        self.assertIn('<li>top item continuing text<ul><li>child item</li></ul></li>', html)

    def test_inline_style_does_not_corrupt_code_blocks(self):
        md = '```text\n**not bold** | not a table |\n```\n'
        html, _ = docs_render.markdown_to_html(md)
        self.assertIn('**not bold** | not a table |', html)
        self.assertNotIn('<strong>', html)
        self.assertNotIn('<table>', html)

    def test_all_customer_guides_render_styled_html(self):
        docs_dir = os.path.join(ROOT, 'docs')
        for name in docs_render.guide_names():
            html = docs_render.render_guide_file(name, docs_dir)
            self.assertIn('<!DOCTYPE html>', html)
            self.assertIn('<meta name="viewport"', html)
            self.assertIn('<style>', html)
            self.assertIn('font-size: 16px', html)
            self.assertIn('--primary:', html)
            self.assertIn('class="doc-hero"', html)
            self.assertIn('class="doc-content"', html)
            self.assertIn('href="../index.html"', html)
            for other in docs_render.guide_names():
                self.assertIn('./%s.html' % other, html)
            # Raw table separator lines / fenced blocks must not leak as text.
            self.assertNotIn('|---', html)
            self.assertNotIn('```', html)
            self.assertRegex(html, r'<h2 id="sec-\d+">')


if __name__ == '__main__':
    unittest.main(verbosity=2)
