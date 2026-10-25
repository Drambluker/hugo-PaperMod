"""Run with Hugo Extended 0.168.0: python3 -m unittest discover -s tests -v."""
import json
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin


THEME = Path(__file__).resolve().parents[1]


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.canonical = []
        self.og_url = []
        self.entries = []
        self.navigation = {}
        self.feed(path.read_text())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'link' and attrs.get('rel') == 'canonical':
            self.canonical.append(attrs['href'])
        if tag == 'meta' and attrs.get('property') == 'og:url':
            self.og_url.append(attrs['content'])
        if tag == 'a':
            if attrs.get('class') == 'entry-link':
                self.entries.append(attrs['href'])
            if attrs.get('class') in ('prev', 'next'):
                self.navigation[attrs['class']] = attrs['href']


class PaginationTest(unittest.TestCase):
    def build(self, base='https://example.org/', profile=False, canonical=False, alternate=False):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        config = {
            'baseURL': base, 'title': 'Pagination test', 'locale': 'en-US',
            'pagination': {'pagerSize': 2},
            'params': {'mainSections': ['posts'], 'env': 'production',
                       'profileMode': {'enabled': profile, 'title': 'Profile'}},
            'outputs': {'home': ['HTML', 'RSS', 'JSON']},
        }
        if alternate:
            config['outputs']['home'].append('print')
            config['outputFormats'] = {'print': {'mediaType': 'text/html',
                                                'baseName': 'print', 'isHTML': True}}
        (root / 'hugo.json').write_text(json.dumps(config))

        def write(path, metadata, body='Test body.'):
            file = root / 'content' / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text('+++\n' + metadata + '\n+++\n' + body)

        for number in range(1, 7):
            write(f'posts/post-{number}.md',
                  f'title = "Post {number}"\ndate = "2026-01-{number:02d}"\n'
                  'categories = ["Topic"]\ntags = ["Topic"]\n'
                  + ('hiddenInHomeList = true' if number == 6 else ''))
        write('notes/note.md', 'title = "Note"')
        write('about.md', 'title = "About"')
        write('external.md', 'title = "External"\ncanonicalURL = " https://other.example/article/ "')
        write('search.md', 'title = "Search"\nlayout = "search"')
        write('archives.md', 'title = "Archives"\nlayout = "archives"')
        write('plain/_index.md', 'title = "Plain"\nlayout = "plain"')
        custom = root / 'layouts' / 'plain.html'
        custom.parent.mkdir(parents=True)
        custom.write_text('{{ define "main" }}Plain section{{ end }}')
        if alternate:
            (root / 'layouts' / 'home.print.html').write_text(
                '{{ define "main" }}Print all{{ end }}')
        if canonical:
            write('categories/topic/_index.md',
                  'title = "Topic"\ncanonicalURL = " https://other.example/topic/ "')
        result = subprocess.run(
            ['hugo', '--source', str(root), '--theme', THEME.name,
             '--themesDir', str(THEME.parent), '--minify', '--noBuildLock'],
            text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('WARN', result.stdout + result.stderr)
        return root / 'public'

    def check_urls(self, output, base, profile=False, canonical=False):
        count = 0
        for file in output.rglob('*.html'):
            relative = file.relative_to(output).as_posix()
            page = Page(file)
            # Alias pages intentionally point to the first page.
            if 'http-equiv=refresh' in file.read_text().lower().replace('"', ''):
                continue
            route = relative[:-10] if relative.endswith('index.html') else relative
            expected = urljoin(base, route)
            expected_canonical = expected
            if route == 'external/':
                expected_canonical = 'https://other.example/article/'
            if canonical and route.startswith('categories/topic/'):
                expected_canonical = 'https://other.example/topic/'
            with self.subTest(route=route):
                self.assertEqual(page.canonical, [expected_canonical])
                self.assertEqual(page.og_url, [expected])
            count += 1
        self.assertGreater(count, 15)
        for route in ('about', 'search', 'archives', 'plain', 'categories', 'tags'):
            self.assertFalse((output / route / 'page').exists(), route)
        if profile:
            self.assertFalse((output / 'page').exists())
        return count

    def test_self_urls_and_collections(self):
        base = 'https://example.org/'
        output = self.build(base)
        self.check_urls(output, base)
        for prefix in ('', 'posts/', 'categories/topic/', 'tags/topic/'):
            for number in (1, 2, 3):
                route = prefix if number == 1 else f'{prefix}page/{number}/'
                page = Page(output / route / 'index.html')
                start = 5 if prefix == '' else 6
                expected = list(range(start - (number - 1) * 2,
                                      max(0, start - number * 2), -1))
                self.assertEqual(page.entries,
                                 [f'{base}posts/post-{n}/' for n in expected])
                navigation = {}
                if number > 1:
                    prev = prefix if number == 2 else f'{prefix}page/{number - 1}/'
                    navigation['prev'] = base + prev
                if number < 3:
                    navigation['next'] = f'{base}{prefix}page/{number + 1}/'
                self.assertEqual(page.navigation, navigation)
            alias = output / prefix / 'page/1/index.html'
            self.assertEqual(Page(alias).canonical, [base + prefix])

    def test_non_paginating_alternate_html_output(self):
        output = self.build(alternate=True)
        self.assertEqual(sorted(p.relative_to(output).as_posix()
                                for p in output.rglob('print.html')), ['print.html'])
        page = Page(output / 'print.html')
        # PaperMod also links the primary HTML format with rel=canonical.
        self.assertEqual(page.canonical, ['https://example.org/'] * 2)
        self.assertEqual(page.og_url, ['https://example.org/'])

    def test_base_url_subpath(self):
        base = 'https://example.org/blog/'
        self.check_urls(self.build(base), base)

    def test_explicit_list_canonical(self):
        base = 'https://example.org/'
        self.check_urls(self.build(base, canonical=True), base, canonical=True)

    def test_profile_mode_does_not_paginate_home(self):
        base = 'https://example.org/'
        self.check_urls(self.build(base, profile=True), base, profile=True)


if __name__ == '__main__':
    unittest.main()
