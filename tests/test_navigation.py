"""Build a standalone site with the default and overridden theme partials.

Browser smoke test on a page with two headings and a link to #toc:
follow the link and check focus on the summary. Expand it if closed, Tab
to the first item, press Enter, then check Back and Forward. Repeat without
JavaScript. With JavaScript enabled, listen for theme-changed on window
and verify one event per toggle with detail.theme matching data-theme.
"""
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote


THEME = Path(__file__).resolve().parents[1]


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.ids = []
        self.toggles = []
        self.links = []
        self.labels = []
        self.order = []
        self.in_toc = False
        self.feed(path.read_text())
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get('class', '').split()
        if 'id' in attrs:
            self.ids.append((tag, attrs['id']))
        if tag == 'details' and 'toc' in classes:
            self.in_toc = True
            self.toggles.append('open' in attrs)
            self.order.append('toc')
        if self.in_toc and tag == 'a':
            self.links.append(unquote(attrs['href']))
            self.labels.append(attrs.get('aria-label'))
        if 'post-content' in classes:
            self.order.append('body')
        if 'data-hook' in attrs:
            self.order.append(attrs['data-hook'])

    def handle_endtag(self, tag):
        if tag == 'details':
            self.in_toc = False


class NavigationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'hugo.toml').write_text('baseURL = "https://example.org/"\ntitle = "Field notes"\n')
        (self.root / 'content').mkdir()

    def page(self, name, body, options=''):
        (self.root / 'content' / (name + '.md')).write_text(
            f'+++\ntitle = "{name}"\n{options}\n+++\n{body}\n')

    def build(self):
        subprocess.run(['hugo', '--source', str(self.root), '--themesDir', str(THEME.parent),
                        '--theme', THEME.name, '--noBuildLock'], check=True, stdout=subprocess.PIPE)

    def html(self, name):
        return Page(self.root / 'public' / name / 'index.html')

    def test_toc_target(self):
        self.page('short', 'An observation.', 'showToc = true')
        self.page('disabled', '## Habitat')
        self.page('guide', '## Habitat', 'showToc = true')
        self.page('native', '## Habitat', 'showToc = true\ntocOpen = true\nuseHugoToc = true')
        self.page('filtered', '#### Habitat', 'showToc = true\nuseHugoToc = true')
        self.page('reserved', '## TOC', 'showToc = true')
        self.build()
        for name in ('short', 'disabled', 'filtered'):
            self.assertEqual(self.html(name).toggles, [])
        for name, opened in (('guide', False), ('native', True), ('reserved', False)):
            page = self.html(name)
            self.assertEqual(page.toggles, [opened])
            reserved = name == 'reserved'
            self.assertEqual([tag for tag, key in page.ids if key == 'toc'],
                             ['h2' if reserved else 'summary'])
            self.assertEqual(page.links, ['#toc' if reserved else '#habitat'])
            self.assertIn(('h2', page.links[0][1:]), page.ids)

    def test_html_targets(self):
        with (self.root / 'hugo.toml').open('a') as config:
            config.write('[markup.goldmark.renderer]\nunsafe = true\n')
        cases = {
            'upper': ('<div ID="toc"></div>', 'div'),
            'bare': ('<div id=toc></div>', 'div'),
            'attribute': ("<div title='Example id=\"toc\"'></div>", 'summary'),
            'comment': ('<!-- <div id="toc"></div> -->', 'summary'),
            'other': ('<div data-id="toc"></div>', 'summary'),
        }
        for name, (body, _) in cases.items():
            self.page(name, body + '\n\n## Habitat', 'showToc = true')
        self.page('empty', '<h2>Raw heading</h2>', 'showToc = true')
        self.page('mixed', "<h2 data-id='fake'>No ID</h2>\n<h2 id='real'>Real</h2>", 'showToc = true')
        self.build()
        for name, (_, expected) in cases.items():
            with self.subTest(name=name):
                self.assertEqual([t for t, key in self.html(name).ids if key == 'toc'], [expected])
        self.assertEqual(self.html('empty').toggles, [])
        self.assertEqual(self.html('mixed').links, ['#real'])

    def test_explicit_ids(self):
        with (self.root / 'hugo.toml').open('a') as config:
            config.write('[markup.goldmark.parser]\nautoHeadingID = false\n')
        for native in ('true', 'false'):
            options = 'showToc = true\nuseHugoToc = ' + native
            self.page('empty-' + native, '## No ID', options)
            self.page('mixed-' + native, '## No ID\n\n## Fish & Chips {#food}', options)
        self.build()
        for native in ('true', 'false'):
            self.assertEqual(self.html('empty-' + native).toggles, [])
            self.assertEqual(self.html('mixed-' + native).links, ['#food'])
        self.assertEqual(self.html('mixed-false').labels, ['Fish & Chips'])

    def test_extensions(self):
        self.page('garden', '## Spring blooms', 'showToc = true')
        self.page('orchard', 'Apple trees.')
        self.page('hidden', 'Winter garden.', 'hideFooter = true')
        self.build()
        self.assertIn('Powered by', (self.root / 'public/garden/index.html').read_text())
        partials = self.root / 'layouts' / '_partials'
        partials.mkdir(parents=True)
        for name, marker in [('extend_before_post_content', 'before-{{ .Title }}'),
                             ('extend_post_content', 'after-{{ .Title }}'),
                             ('footer_content', 'footer-{{ .Site.Title }}')]:
            (partials / (name + '.html')).write_text(f'<span data-hook="{marker}"></span>')
        self.build()
        for name in ('garden', 'orchard', 'hidden'):
            expected = ['toc'] if name == 'garden' else []
            expected.extend([f'before-{name}', 'body', f'after-{name}'])
            if name != 'hidden':
                expected.append('footer-Field notes')
            self.assertEqual(self.html(name).order, expected)
            self.assertNotIn('Powered by', (self.root / 'public' / name / 'index.html').read_text())
