import base64
import contextlib
import email.message
import importlib.machinery
import io
from unittest import mock
import importlib.util
import os
from pathlib import Path
import re
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib

REPO = Path(__file__).resolve().parent.parent
PATH = REPO / "skills" / "belbook" / "belbook"
loader = importlib.machinery.SourceFileLoader("belbook", str(PATH))
spec = importlib.util.spec_from_loader("belbook", loader)
belbook = importlib.util.module_from_spec(spec)
loader.exec_module(belbook)

BOOK = {
    "title": "Маё мястэчка Моталь",
    "original_title": "עיירתי מוטילי",
    "original_lang": "he",
    "author": {"name": "חיים צ׳מרינסקי", "be": "Хаім Чамярынскі", "file_as": "Tshemerinsky, Hayim"},
    "model": "GPT-6.2 Sol",
}

EPUB3 = """<package version="3.0" xmlns="http://www.idpf.org/2007/opf">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title id="epub-title-1">Маё мястэчка Моталь</dc:title>
    <dc:creator id="epub-creator-1">Хаім Чамярынскі</dc:creator>
    <meta refines="#epub-creator-1" property="role" scheme="marc:relators">aut</meta>
    <dc:language>be</dc:language>
  </metadata>
</package>"""

EPUB2 = """<package version="2.0" xmlns="http://www.idpf.org/2007/opf">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>Маё мястэчка Моталь</dc:title>
    <dc:creator opf:role="aut">Хаім Чамярынскі</dc:creator>
  </metadata>
</package>"""


class EditionMetadata(unittest.TestCase):
    def test_title_page_in_belarusian_file_properties_in_the_original(self):
        metadata = belbook.edition_metadata(BOOK)
        self.assertEqual(metadata["title"], "Маё мястэчка Моталь")
        self.assertEqual(metadata["author"], "Хаім Чамярынскі")
        self.assertEqual(metadata["author-meta"], "חיים צ׳מרינסקי")

    def test_author_must_be_given_in_the_original_and_in_belarusian(self):
        with self.assertRaises(ValueError):
            belbook.edition_metadata(BOOK | {"author": "Хаім Чамярынскі"})


class DescribeOpf(unittest.TestCase):
    def test_epub3_names_the_author_in_the_original_with_the_belarusian_form(self):
        opf = belbook.describe_opf(EPUB3, BOOK)
        self.assertIn('<dc:creator id="epub-creator-1">חיים צ׳מרינסקי</dc:creator>', opf)
        self.assertIn('<meta refines="#epub-creator-1" property="alternate-script" xml:lang="be">'
                      'Хаім Чамярынскі</meta>', opf)
        self.assertIn('<meta refines="#epub-creator-1" property="file-as">Tshemerinsky, Hayim</meta>', opf)
        self.assertIn('<meta refines="#epub-title-1" property="alternate-script" xml:lang="he">'
                      'עיירתי מוטילי</meta>', opf)
        self.assertNotIn(">Хаім Чамярынскі</dc:creator>", opf)

    def test_epub2_names_the_author_in_the_original(self):
        opf = belbook.describe_opf(EPUB2, BOOK)
        self.assertIn('<dc:creator opf:role="aut" opf:file-as="Tshemerinsky, Hayim">חיים צ׳מרינסקי</dc:creator>',
                      opf)

    def test_an_apostrophe_pandoc_makes_round_is_the_same_name(self):
        book = BOOK | {"author": {"name": "Daria T", "be": "Дар'я Т", "file_as": "T, Daria"}}
        opf = belbook.describe_opf(EPUB3.replace("Хаім Чамярынскі", "Дар’я Т"), book)
        self.assertIn(">Daria T</dc:creator>", opf)

    def test_text_is_escaped(self):
        book = BOOK | {"original_title": "A & B"}
        self.assertIn(">A &amp; B</meta>", belbook.describe_opf(EPUB3, book))


class CheckWithoutOriginal(unittest.TestCase):
    def test_checks_the_translation_without_the_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ch01.be.md").write_text("<!-- p01 -->\n\nТэкст[^a].\n\n<!-- p02 -->\n\nЯшчэ[^b].\n\n[^a]: Зноска.\n",
                                             encoding="utf-8")
            chapter = {"id": "ch01", "source": "source/ch01.he.md", "translation": "ch01.be.md",
                       "pdf_pages": [1, 2]}
            count, errors, warnings = belbook.check_chapter(root, BOOK, chapter, [])
        self.assertEqual(count, 2)
        self.assertEqual(errors, ["Няпоўная зноска: b."])
        self.assertEqual(warnings, [])


@unittest.skipUnless(shutil.which("pandoc"), "pandoc is not installed")
class ImageDescriptions(unittest.TestCase):
    """The alt text describes the image for a reader without it; no edition prints it as a caption."""

    def test_an_image_alone_in_a_paragraph_gets_no_caption(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "book.md"
            source.write_text("Text.\n\n![A swallow flies to a round window](swallow.png)\n\nMore text.\n",
                              encoding="utf-8")
            html = subprocess.run([*belbook.pandoc_base(Path(tmp), source), "--to=html"],
                                  check=True, capture_output=True, text=True, encoding="utf-8").stdout
        self.assertNotIn("figcaption", html)
        self.assertIn('alt="A swallow flies to a round window"', html)


@unittest.skipUnless(shutil.which("pandoc"), "pandoc is not installed")
class EpubNotes(unittest.TestCase):
    """In an EPUB every note goes to one section at the end, marked so a reader opens it in a pop-up."""

    def build(self, markdown):
        with tempfile.TemporaryDirectory() as tmp:
            source, epub = Path(tmp) / "book.md", Path(tmp) / "book.epub"
            source.write_text(markdown, encoding="utf-8")
            subprocess.run(["pandoc", "--from=markdown", "--to=epub3", "--split-level=2",
                            f"--data-dir={PATH.parent / 'pandoc'}", "--lua-filter=endnotes.lua",
                            "--metadata=title:T", "--metadata=lang:be",
                            f"--metadata=author:{BOOK['author']['be']}", str(source), "-o", str(epub)],
                           check=True)
            belbook.describe_epub(epub, BOOK)
            with zipfile.ZipFile(epub) as archive:
                return {name: archive.read(name).decode("utf-8") for name in archive.namelist()
                        if name.endswith(".xhtml")}

    def test_the_reader_menu_names_its_landmarks_in_belarusian(self):
        nav = next(text for name, text in self.build("# Глава 1\n\nТэкст.\n").items() if name.endswith("nav.xhtml"))
        landmarks = nav[nav.index('epub:type="landmarks"'):]
        self.assertNotIn("Title Page", landmarks)
        self.assertNotIn("Table of Contents", landmarks)
        self.assertIn("Тытульная старонка", landmarks)

    def test_notes_of_every_chapter_are_numbered_through_in_one_section_at_the_end(self):
        # belbook gives every label its chapter id before the chapters meet in one document.
        files = self.build("# Частка\n\n## Глава 1\n\nТэкст[^ch01-a].\n\n[^ch01-a]: Зноска А.\n\n"
                           "## Глава 2\n\nЯшчэ[^ch02-a].\n\n[^ch02-a]: Зноска Б.\n")
        notes = [text for text in files.values() if 'epub:type="endnotes"' in text]
        self.assertEqual(len(notes), 1)
        notes = notes[0]
        self.assertIn('epub:type="backmatter"', notes)
        self.assertRegex(notes, r'<section id="notes"[^>]*role="doc-endnotes"')
        self.assertIn("<h1>Зноскі</h1>", notes)
        for number, text in ((1, "Зноска А."), (2, "Зноска Б.")):
            # A list of endnotes: a reader finds an <li> by id; an <aside epub:type="footnote"> some lose.
            self.assertRegex(notes, rf'<li id="n{number}" epub:type="endnote">'
                                    rf'\s*<p><a href="[^"]*#r{number}"'
                                    rf'[^>]*role="doc-backlink"[^>]*>{number}</a>\. {text}</p>\s*</li>')
        self.assertEqual(notes.count('<ol class="notes"'), 1)
        self.assertNotIn("<aside", notes)
        text = "".join(files.values())
        self.assertRegex(text, r'<sup><a href="[^"]*#n2" id="r2"[^>]*epub:type="noteref"[^>]*>2</a></sup>')
        self.assertNotIn('class="footnotes', text)


def make_book(root, chapters=("ch01",), source=False, **fields):
    """A small book folder: one block and one image per chapter, an original only when asked."""
    book = BOOK | {"id": "test-book", "model": "Claude", "chapters": []} | fields
    (root / "chapters").mkdir()
    (root / "source").mkdir()
    for number, name in enumerate(chapters, 1):
        (root / "chapters" / f"{name}.be.md").write_text(
            f"<!-- p01 -->\n\n# Глава {number}\n\nТэкст главы.\n", encoding="utf-8")
        if source:
            (root / "source" / f"{name}.he.md").write_text("<!-- p01: 1 -->\n\nטקסט\n", encoding="utf-8")
        book["chapters"].append({"id": name, "title": f"Глава {number}", "pdf_pages": [1, 1],
                                 "source": f"source/{name}.he.md", "translation": f"chapters/{name}.be.md"})
    (root / "glossary.json").write_text("[]", encoding="utf-8")
    belbook.write_json(root / "book.json", book)
    return book


class Args:
    def __init__(self, **values):
        self.__dict__.update(values)


class CheckSaysOnceTheOriginalIsMissing(unittest.TestCase):
    def test_one_line_for_the_book_not_one_per_chapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book = make_book(root, chapters=("ch01", "ch02", "ch03"))
            stderr = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
                self.assertEqual(belbook.check(root, book, book["chapters"]), 0)
        self.assertEqual(stderr.getvalue().count("Арыгінала няма"), 1)


class CheckABookHalfTranslated(unittest.TestCase):
    """Mid-book, `check` reads the chapters that are translated; one not yet translated is no error."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.book = make_book(self.root, chapters=("ch01", "ch02"))
        (self.root / "chapters" / "ch02.be.md").unlink()

    def tearDown(self):
        self.tmp.cleanup()

    def run_check(self, chapters, **options):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = belbook.check(self.root, self.book, chapters, **options)
        return code, stdout.getvalue() + stderr.getvalue()

    def test_the_whole_book_checks_what_is_translated(self):
        code, said = self.run_check(self.book["chapters"], only_translated=True)
        self.assertEqual(code, 0)
        self.assertIn("ch01: блокаў 1", said)
        self.assertIn("Яшчэ не перакладзеныя: ch02.", said)

    def test_a_chapter_asked_for_and_missing_is_an_error_not_a_crash(self):
        code, said = self.run_check([self.book["chapters"][1]])
        self.assertEqual(code, 1)
        self.assertIn("ch02", said)


class LookupOffline(unittest.TestCase):
    def test_no_network_is_an_answer_not_a_failure(self):
        def offline(*args, **kwargs):
            raise belbook.URLError("no network")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book = make_book(root)
            stderr = io.StringIO()
            with mock.patch.object(belbook, "fetch_articles", offline), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
                code = belbook.lookup(root, book, Args(terms=["מוטלה"], lang=None, offline=False, refresh=False))
        self.assertEqual(code, 0)
        self.assertIn("Сеткі няма", stderr.getvalue())


class WikipediaRateLimit(unittest.TestCase):
    """Wikimedia answers 429 with Retry-After on a shared IP; the client waits as told, the agent never has to."""

    def setUp(self):
        patcher = mock.patch.object(belbook, "API_WAITED", [0])
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def too_many(retry_after):
        headers = email.message.Message()
        if retry_after is not None:
            headers["Retry-After"] = retry_after
        return belbook.HTTPError("https://en.wikipedia.org/w/api.php", 429, "Too Many Requests", headers, None)

    def test_waits_as_told_and_answers(self):
        answers = [self.too_many("2"), io.BytesIO(b'{"query": {}}')]

        def fake_urlopen(request, timeout):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        waits = []
        with mock.patch.object(belbook, "urlopen", fake_urlopen), mock.patch.object(belbook.time, "sleep", waits.append):
            self.assertEqual(belbook.api("en.wikipedia.org", action="query"), {"query": {}})
        self.assertEqual(waits, [2])

    def test_gives_up_within_the_budget(self):
        def fake_urlopen(request, timeout):
            raise self.too_many("600")

        waits = []
        with mock.patch.object(belbook, "urlopen", fake_urlopen), mock.patch.object(belbook.time, "sleep", waits.append):
            with self.assertRaises(belbook.HTTPError):
                belbook.api("en.wikipedia.org", action="query")
        self.assertLessEqual(sum(waits), belbook.API_WAIT_BUDGET)

    def test_names_itself_with_a_contact(self):
        seen = []

        def fake_urlopen(request, timeout):
            seen.append(request.get_header("User-agent"))
            return io.BytesIO(b"{}")

        with mock.patch.object(belbook, "urlopen", fake_urlopen):
            belbook.api("en.wikipedia.org", action="query")
        self.assertIn("github.com/krz42/belbook", seen[0])


class Neuraltranslation(unittest.TestCase):
    def test_every_edition_names_the_model(self):
        metadata = belbook.edition_metadata(BOOK)
        self.assertIn("Нейрапераклад: GPT-6.2 Sol", metadata["subtitle"])
        self.assertIn({"text": "GPT-6.2 Sol", "role": "trl"}, metadata["contributor"])

    def test_a_book_without_a_model_does_not_build(self):
        with self.assertRaises(ValueError):
            belbook.edition_metadata({key: value for key, value in BOOK.items() if key != "model"})


class AltText(unittest.TestCase):
    def test_an_image_needs_a_description_a_reader_can_read_instead(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book = make_book(root)
            path = root / "chapters" / "ch01.be.md"
            path.write_text(path.read_text(encoding="utf-8") + "\n![Партрэт аўтара](a.png)\n\n"
                            "![Партрэт: мужчына гадоў шасцідзесяці з сівой барадой, у чорнай ярмолцы і "
                            "сурдуце, глядзіць проста ў аб'ектыў](b.png)\n", encoding="utf-8")
            _, _, warnings = belbook.check_chapter(root, book, book["chapters"][0], [])
        self.assertEqual([line for line in warnings if "выявы" in line],
                         ["Радок 7: апісанне выявы карацейшае за 8 слоў (a.png)."])


class Environment(unittest.TestCase):
    def test_says_in_one_line_what_the_person_will_get(self):
        env = {"pandoc": "3.1.11", "xelatex": False, "font": None,
               "network": {"github.com": True, "wikipedia.org": True, "pypi.org": True}}
        self.assertEqual(belbook.formats_available(env), ["md", "epub"])
        line = belbook.describe_environment(env)
        self.assertIn("MD, EPUB і стан кнігі", line)
        self.assertIn("XeLaTeX", line)

    def test_says_when_names_are_checked_only_by_the_glossary(self):
        env = {"pandoc": "3.1.11", "xelatex": True, "font": True,
               "network": {"github.com": False, "wikipedia.org": False, "pypi.org": False}}
        self.assertEqual(belbook.formats_available(env), ["md", "epub", "pdf"])
        self.assertIn("гласары", belbook.describe_environment(env))


@unittest.skipUnless(shutil.which("pandoc"), "pandoc is not installed")
class FormatsOnTheirOwn(unittest.TestCase):
    def test_without_xelatex_the_other_formats_still_come(self):
        real = shutil.which

        def no_xelatex(name, *args, **kwargs):
            return None if name == "xelatex" else real(name, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book = make_book(root)
            stderr = io.StringIO()
            with mock.patch.object(belbook.shutil, "which", no_xelatex), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
                code = belbook.build(root, book, Args(chapter=None, through=None, output=None,
                                                      formats="md,epub,pdf"))
            built = sorted(path.suffix for path in (root / "dist").iterdir())
        self.assertEqual(code, 0)
        self.assertEqual(built, [".epub", ".md"])
        self.assertEqual(stderr.getvalue().count("XeLaTeX"), 1)

    def test_builds_only_what_was_asked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book = make_book(root)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                belbook.build(root, book, Args(chapter=None, through=None, output=None, formats="epub"))
            built = sorted(path.suffix for path in (root / "dist").iterdir())
        self.assertEqual(built, [".epub"])


def tall_png(path, width=300, height=1200):
    """A grey PNG taller than an A5 page is wide, from the standard library alone."""
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\x00" + b"\x80" * width for _ in range(height))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


@unittest.skipUnless(shutil.which("pdftotext"), "Poppler is not installed")
class PdfText(unittest.TestCase):
    """A PDF's text is read whole, Cyrillic included, whatever pdftotext writes by default on this system."""

    def test_the_example_reads_in_belarusian(self):
        example = next((REPO / "translated-books" / "tshemerinsky-motele").glob("*.pdf"))
        cover, title = belbook.pdf_text(example, first=1, last=2)
        self.assertEqual(cover.strip(), "")
        self.assertIn("Нейрапераклад", title)
        self.assertIn("Хаім Чамярынскі", title)


@unittest.skipUnless(shutil.which("xelatex") and shutil.which("pdftotext"), "XeLaTeX or Poppler is not installed")
class PdfPages(unittest.TestCase):
    def build(self, front, **fields):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        book = make_book(root, chapters=("front", "ch01"), **fields)
        (root / "chapters" / "front.be.md").write_text(front, encoding="utf-8")
        (root / "assets").mkdir()
        tall_png(root / "assets" / "tall.png")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            belbook.build(root, book, Args(chapter=None, through=None, output=None, formats="pdf"))
        pdf = next((root / "dist").glob("*.pdf"))
        return belbook.pdf_text(pdf)

    def tearDown(self):
        self.tmp.cleanup()

    def test_pages_before_the_first_chapter_carry_no_contents_head(self):
        for fields in ({}, {"pdf_running_font": "Noto Serif"}):
            pages = self.build("<!-- p01 -->\n\nТытульная старонка.\n", **fields)
            front = next(page for page in pages if "Тытульная старонка" in page)
            self.assertNotIn("ЗМЕСТ", front.upper(), fields)

    def test_a_page_tall_image_under_a_chapter_heading_leaves_no_empty_page(self):
        pages = self.build("<!-- p01 -->\n\n# Казка\n\n![Высокая шэрая выява на ўсю старонку кнігі, без подпісу]"
                           "(assets/tall.png)\n\nТэкст казкі.\n")
        pdf = next((Path(self.tmp.name) / "dist").glob("*.pdf"))
        listed = subprocess.run(["pdfimages", "-list", pdf.name], cwd=pdf.parent, check=True,
                                capture_output=True, text=True, encoding="utf-8").stdout.splitlines()[2:]
        with_images = {int(line.split()[0]) for line in listed}
        # A page with neither an image nor words beyond its number is a page the reader turns for nothing.
        empty = [number for number, page in enumerate(pages, 1)
                 if number not in with_images and not re.sub(r"[\sivx\d]", "", page)]
        self.assertEqual(empty, [])


@unittest.skipUnless(shutil.which("xelatex") and shutil.which("pdftoppm") and shutil.which("pandoc"),
                     "XeLaTeX, Poppler or Pandoc is not installed")
class Cover(unittest.TestCase):
    """The book so far has a cover from the first chapter on: the one in book.json, else a cover of words."""

    def build(self, formats="epub,pdf", **fields):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        book = make_book(self.root, chapters=("ch01", "ch02"), **fields)
        (self.root / "assets").mkdir()
        tall_png(self.root / "assets" / "wide.png", width=1200, height=300)
        stderr = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            code = belbook.build(self.root, book, Args(chapter=None, through="ch01", output=None, formats=formats))
        self.assertEqual(code, 0, stderr.getvalue())
        return stderr.getvalue()

    def tearDown(self):
        self.tmp.cleanup()

    def built(self, suffix):
        return next((self.root / "dist").glob(f"*{suffix}"))

    def epub_cover(self):
        with zipfile.ZipFile(self.built(".epub")) as epub:
            opf = next(epub.read(name).decode() for name in epub.namelist() if name.endswith(".opf"))
            item = re.search(r'<item [^>]*properties="cover-image"[^>]*>', opf)
            return item and re.search(r'href="([^"]+)"', item[0])[1]

    def pdf_images(self):
        pdf = self.built(".pdf")
        listed = subprocess.run(["pdfimages", "-list", pdf.name], cwd=pdf.parent, check=True,
                                capture_output=True, text=True, encoding="utf-8").stdout.splitlines()[2:]
        return [line.split() for line in listed]

    def first_page(self):
        return belbook.pdf_text(self.built(".pdf"), first=1, last=1, layout=False)[0]

    def test_the_cover_in_book_json_is_in_the_files_after_a_chapter(self):
        self.build(release={"filename": "Kniha", "cover": "assets/wide.png"})
        self.assertTrue(self.epub_cover())
        self.assertEqual(self.pdf_images()[0][0], "1")

    def test_a_cover_of_another_shape_fills_the_page_unstretched(self):
        self.build(release={"filename": "Kniha", "cover": "assets/wide.png"})
        page, *_, x_ppi, y_ppi, _size, _ratio = self.pdf_images()[0]
        # A stretched image has a different resolution across and down.
        self.assertEqual(x_ppi, y_ppi)
        # The image is 300 px high; filling the 210 mm of an A5 page takes it to at most this resolution.
        self.assertLessEqual(int(y_ppi), round(300 / (210 / 25.4)))

    def test_a_cover_file_gone_gives_the_cover_of_words_not_a_lost_edition(self):
        said = self.build(release={"filename": "Kniha", "cover": "assets/gone.png"})
        self.assertIn("assets/gone.png", said)
        self.assertTrue(self.epub_cover())
        self.assertIn("Нейрапераклад: Claude", self.first_page())

    def test_the_cover_can_change_after_any_chapter(self):
        self.build(formats="pdf", release={"filename": "Kniha"})
        self.assertEqual(self.pdf_images(), [])
        book = belbook.read_json(self.root / "book.json")
        book["release"]["cover"] = "assets/wide.png"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            belbook.build(self.root, book, Args(chapter=None, through="ch02", output=None, formats="pdf"))
        self.assertEqual(self.pdf_images()[0][0], "1")
        self.assertNotIn("Нейрапераклад", self.first_page())

    def test_without_a_cover_the_book_gets_one_of_words(self):
        self.build(release={"filename": "Kniha"})
        self.assertTrue(self.epub_cover())
        first = self.first_page()
        self.assertIn("Хаім Чамярынскі", first)
        self.assertIn("Нейрапераклад: Claude", first)
        self.assertIn("Маё мястэчка", first)

    def test_without_xelatex_the_epub_comes_without_a_cover_and_one_line_says_why(self):
        real = shutil.which

        def no_xelatex(name, *args, **kwargs):
            return None if name == "xelatex" else real(name, *args, **kwargs)

        with mock.patch.object(belbook.shutil, "which", no_xelatex):
            said = self.build(release={"filename": "Kniha"})
        self.assertIsNone(self.epub_cover())
        self.assertEqual(said.count("XeLaTeX"), 1)
        self.assertIn("вокладк", said)

    def test_a_long_title_stays_whole_on_the_cover(self):
        title = " ".join(["Казкі, апавяданні і лісты, напісаныя ў розныя гады"] * 6)
        self.build(formats="pdf", title=title, release={"filename": "Kniha"})
        first = " ".join(self.first_page().split())
        self.assertIn(title, first)
        self.assertIn("Нейрапераклад: Claude", first)

    def test_a_cover_of_words_survives_a_title_tex_would_misread(self):
        self.build(formats="pdf", title="Сто % & $5 #1 — {кніга}_", release={"filename": "Kniha"})
        self.assertIn("Сто % & $5 #1 — {кніга}_", " ".join(self.first_page().split()))


TEXTS = {
    "be": "Вецер гнаў па возеры дробную хвалю, і рыбакі, што выйшлі да сонца, ужо вярталіся дадому з уловам.",
    "be, 1919": "Вось і прычакала шчасьця, гадавала, вырас, бывай маці здарова, сабраўся і гайда ў сьвет, да людзёй чужых.",
    "be, łacinka": "Viecier hnaŭ pa voziery drobnuju chvalu, i rybaki, što vyjšli da sonca, užo viartalisia dadomu z ułovam.",
    "ru": "Ветер гнал по озеру мелкую волну, и рыбаки, вышедшие до солнца, уже возвращались домой с уловом.",
    "uk": "Вітер гнав по озеру дрібну хвилю, і рибалки, що вийшли до сонця, вже поверталися додому з її уловом.",
    "pl": "Wiatr gnał po jeziorze drobną falę, a rybacy, którzy wyszli przed słońcem, wracali już do domu z połowem.",
    "en": "The wind drove small waves over the lake, and the fishermen who had gone out before dawn were on the way home.",
}


class LanguageOfTheText(unittest.TestCase):
    """The language is read from the text itself; a file's tag is often missing or wrong."""

    def test_languages_with_letters_of_their_own_are_not_taken_for_russian(self):
        self.assertIsNone(belbook.text_language("Бардык адамдар өз беделинде жана укуктарында эркин жана тең укуктуу"))

    def test_belarusian_in_any_spelling_and_its_neighbours(self):
        for name, text in TEXTS.items():
            with self.subTest(name):
                self.assertEqual(belbook.text_language(text), name.split(",")[0])

    def test_a_language_it_does_not_know_is_no_answer(self):
        for text in ("Вятърът гонеше дребни вълни по езерото и рибарите вече се връщаха у дома със своя улов.",
                     "Der Wind trieb kleine Wellen über den See, und die Fischer kehrten schon nach Hause zurück.",
                     "La vento pelis ondetojn sur la lago, kaj la fiŝistoj jam revenis hejmen; ankaŭ ĉiuj infanoj.",
                     "Көл бетінде жел ұсақ толқындарды қуып, таңға дейін шыққан балықшылар үйге қайтып келе жатты.",
                     "הרוח נשבה על פני האגם", "12", ""):
            with self.subTest(text):
                self.assertIsNone(belbook.text_language(text))


class OnlyBuild(unittest.TestCase):
    """A text already in the language wanted is built as it is: no model, no label, no talk of translation."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def new(self, name, text, **options):
        (self.root / name).write_text(text, encoding="utf-8")
        said = io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            folder = belbook.new_book(str(self.root / name), self.root / "books", force=True, **options)
        return folder, belbook.read_json(folder / "book.json")

    def build(self, folder, formats="md", **scope):
        said = io.StringIO()
        args = Args(**({"chapter": None, "through": None, "output": None, "formats": formats} | scope))
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            code = belbook.build(folder, belbook.read_json(folder / "book.json"), args)
        return code, said.getvalue()

    def edition(self, folder):
        return next((folder / "dist").glob("*.md")).read_text(encoding="utf-8")

    def status(self, folder):
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            belbook.show_status(folder, belbook.read_json(folder / "book.json"), False)
        return said.getvalue()

    def test_the_text_decides_the_work_whatever_the_file_says(self):
        for tag, name, work in (("en", "be", "build"), ("bel", "be, łacinka", "build"), ("be", "en", "translate"),
                                ("", "be, 1919", "build"), ("be-BY", "uk", "translate")):
            with self.subTest(name):
                _, book = self.new("k.html", f'<html lang="{tag}"><h1>K</h1><p>{TEXTS[name]}</p></html>')
                self.assertEqual((book["original_lang"], book["work"]), (name.split(",")[0], work))

    def test_a_named_language_wins_over_the_text(self):
        _, book = self.new("k.txt", TEXTS["ru"], lang="bel")
        self.assertEqual((book["original_lang"], book["work"]), ("be", "build"))

    def test_a_belarusian_book_builds_at_once(self):
        folder, _ = self.new("k.md", f"# Возера\n\n{TEXTS['be']}\n")
        code, said = self.build(folder)
        self.assertEqual(code, 0, said)
        edition = self.edition(folder)
        self.assertIn(TEXTS["be"], edition)
        self.assertIn('lang: "be"', edition)
        for word in ("ерапераклад", "ранслат", "trl", "<!--"):
            self.assertNotIn(word, edition)
        self.assertNotIn("ераклад", said + self.status(folder))
        self.assertIn('title: "Возера"', edition)
        self.assertNotIn("model", self.status(folder))
        self.assertNotIn("author.be", self.status(folder))

    def test_do_not_translate_keeps_the_language_of_the_book(self):
        folder, book = self.new("k.md", f"# Lake\n\n{TEXTS['en']}\n", work="build")
        self.assertEqual(book["work"], "build")
        self.assertEqual(self.build(folder)[0], 0)
        self.assertIn('lang: "en"', self.edition(folder))
        self.assertNotRegex(self.edition(folder), "[а-яўі]")

    def test_a_belarusian_text_is_not_translated_into_belarusian(self):
        with self.assertRaisesRegex(ValueError, "ўжо па-беларуску"):
            self.new("k.md", TEXTS["be"], work="translate")
        self.assertFalse((self.root / "books" / "k").exists())

    def test_a_change_of_mind_is_one_field(self):
        folder, book = self.new("k.md", f"# Lake\n\n{TEXTS['en']}\n", work="build")
        belbook.write_json(folder / "book.json", book | {"work": "translate"})
        self.assertIn("перакладзена 0", self.status(folder))
        for work in ("translate", "build"):  # the signs of a plain text are safe whichever came first
            folder, book = self.new("k.txt", TEXTS["en"] + "\n\n1918. A year of $x$.\n", work=work)
            belbook.write_json(folder / "book.json", book | {"work": "build"})
            self.assertEqual(self.build(folder)[0], 0)
            self.assertIn("1918\\. A year of \\$x\\$.", self.edition(folder))

    def test_a_state_from_before_the_field_is_a_translation(self):
        book = make_book(self.root)
        self.assertNotIn("work", book)
        self.assertIn("перакладзена", self.status(self.root))
        self.assertIn("Нейрапераклад", belbook.edition_metadata(BOOK)["subtitle"])

    def test_plain_text_is_not_read_as_markdown(self):
        lines = ["- Дзе ты быў?", "1918. Вільня ў снезе.", "II. Другі раздзел", "зорка * і [дужкі] і _рыса_",
                 "5 < 6 і 100 $ і 200 $", "> знак", "\\ рыска"]
        folder, _ = self.new("k.txt", TEXTS["be"] + "\n\n" + "\n\n".join(lines) + "\n\n* * *\n\nКанец.\n")
        self.assertEqual(self.build(folder)[0], 0)
        if not shutil.which("pandoc"):
            self.skipTest("pandoc is not installed")
        source = next((folder / "dist").glob("*.md"))
        plain = subprocess.run([*belbook.pandoc_base(folder, source), "--to=html", "--wrap=none"], check=True,
                               capture_output=True, text=True, encoding="utf-8").stdout
        for line in lines:
            with self.subTest(line):
                self.assertIn(f"<p>{line.replace('<', '&lt;').replace('>', '&gt;')}</p>", plain)
        self.assertIn("<hr", plain)

    def test_a_page_not_yet_read_holds_the_edition(self):
        folder, book = self.new("k.md", f"# Возера\n\n{TEXTS['be']}\n")
        source = folder / book["chapters"][0]["source"]
        read = source.read_text(encoding="utf-8")
        source.write_text(read + "\n<!-- p09 -->\n\n<!-- read-page: source/pages/pdf-0009.png -->\n", encoding="utf-8")
        self.assertIn("Наступная: ch01", self.status(folder))
        with self.assertRaisesRegex(ValueError, "ch01"):
            self.build(folder)
        self.assertEqual(self.build(folder, through="ch01")[0], 1)
        source.write_text(read, encoding="utf-8")
        self.assertIn("Гатова ўсё", self.status(folder))

    def test_part_of_a_book_does_not_speak_of_translation(self):
        folder, _ = self.new("k.md", "".join(f"# Глава {n}\n\n{TEXTS['be']}\n\n" for n in (1, 2)))
        self.assertEqual(self.build(folder, through="ch01")[0], 0)
        self.assertIn("Да главы «Глава 1» уключна", self.edition(folder))
        self.assertNotIn("ераклад", self.edition(folder))

    @unittest.skipUnless(shutil.which("pandoc"), "pandoc is not installed")
    def test_the_epub_names_only_what_is_known(self):
        folder, book = self.new("k.md", f"# Lake\n\n{TEXTS['en']}[^1]\n\n[^1]: A note.\n", work="build")
        for author in ("", "Jane Doe"):
            book["author"]["name"] = author
            belbook.write_json(folder / "book.json", book)
            code, said = self.build(folder, formats="epub")
            self.assertEqual(code, 0, said)
            with zipfile.ZipFile(next((folder / "dist").glob("*.epub"))) as epub:
                files = {name: epub.read(name).decode("utf-8") for name in epub.namelist()
                         if name.endswith((".opf", ".xhtml"))}
            opf = next(text for name, text in files.items() if name.endswith(".opf"))
            self.assertIn("<dc:language>en</dc:language>", opf)
            self.assertEqual("<dc:creator" in opf, bool(author))
            self.assertNotIn('role="marc:relators">trl', opf)
            self.assertNotRegex("".join(files.values()), "[а-яўі]")


class FullEdition(unittest.TestCase):
    """A full edition is built when status finds nothing left to translate; no field says so by hand."""

    def test_built_when_everything_is_translated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book = make_book(root, chapters=("ch01", "ch02"))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = belbook.build(root, book, Args(chapter=None, through=None, output=None, formats="md"))
        self.assertEqual(code, 0)

    def test_refused_while_a_chapter_is_left(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book = make_book(root, chapters=("ch01", "ch02"))
            (root / "chapters" / "ch02.be.md").unlink()
            with self.assertRaisesRegex(ValueError, "ch02"):
                belbook.build(root, book, Args(chapter=None, through=None, output=None, formats="md"))


class EditionFiles(unittest.TestCase):
    """What the person gets after a chapter is named and built like the edition."""

    def build(self, asked=None, **fields):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book = make_book(root, chapters=("ch01", "ch02"), **fields)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                belbook.build(root, book, Args(chapter=None, through="ch01", output=None, formats=asked))
            return sorted(path.name for path in (root / "dist").iterdir())

    def test_the_book_so_far_carries_the_edition_name(self):
        self.assertEqual(self.build("md", release={"filename": "Miastečka — Aŭtar"}), ["Miastečka — Aŭtar.md"])

    def test_formats_asked_once_hold_for_every_build(self):
        self.assertEqual(self.build(formats=["md"], release={"filename": "Kniha"}), ["Kniha.md"])

    def pdf_division(self, book):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(belbook.subprocess, "run") as run:
            (Path(tmp) / "b.md").write_text("# Глава\n", encoding="utf-8")
            belbook.build_pdf(Path(tmp), book, {}, Args(chapter=None), Path(tmp) / "b.md", Path(tmp) / "b.pdf")
        return [arg for arg in run.call_args[0][0] if arg.startswith("--top-level-division")]

    def test_a_top_heading_is_a_chapter_unless_the_book_has_parts(self):
        self.assertEqual(self.pdf_division(BOOK), ["--top-level-division=chapter"])
        self.assertEqual(self.pdf_division(BOOK | {"parts": True}), ["--top-level-division=part"])

    def test_status_asks_for_the_edition_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book = make_book(root)
            self.assertIn("release.filename", belbook.book_status(root, book)["missing"])
            book["release"] = {"filename": "Kniha"}
            self.assertNotIn("release.filename", belbook.book_status(root, book)["missing"])


PARAGRAPH = "The little town stood by the lake, and every morning the fishermen went out before dawn. "


def minimal_pdf(path, pages, scale=1):
    """A PDF whose pages carry the given text; an empty string makes a page with no text layer."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None,
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        lines = "".join(f"({line}) Tj T* " for line in text.splitlines())
        stream = f"BT /F1 10 Tf 14 TL 40 780 Td {lines}ET" if text else "0 0 1 rg 100 100 200 200 re f"
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {595 * scale} {842 * scale}] "
                       f"/Resources << /Font << /F1 3 0 R >> >> /Contents {len(objects)} 0 R >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offset:010} 00000 n \n" for offset in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(out)


def gutenberg_epub(path):
    """As Project Gutenberg makes them: its licence before and after the text, big images on pages of their own."""
    minimal_epub(path, extra=True)


def minimal_epub(path, extra=False):
    with zipfile.ZipFile(path, "w") as epub:
        epub.writestr("mimetype", "application/epub+zip")
        epub.writestr("META-INF/container.xml",
                      '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                      '<rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
        pages = ["nav", "c1", "c2"] + (["footer", "big1"] if extra else [])
        epub.writestr("OEBPS/content.opf",
                      '<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata '
                      'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>The Town</dc:title>'
                      '<dc:creator>Jane Doe</dc:creator><dc:language>en</dc:language></metadata><manifest>'
                      '<item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>'
                      + "".join(f'<item id="{page}" href="{page}.xhtml" media-type="application/xhtml+xml"/>'
                                for page in pages[1:]) + '</manifest><spine>'
                      + "".join(f'<itemref idref="{page}"/>' for page in pages) + '</spine></package>')
        epub.writestr("OEBPS/nav.xhtml", "<html><body><nav><ol><li>Contents</li></ol></nav></body></html>")
        licence = '<header class="pg-boilerplate pgheader" id="pg-header"><h2>The Project Gutenberg eBook of ' \
                  'The Town</h2><div><p>This eBook is for the use of anyone anywhere.</p></div></header>'
        if extra:
            epub.writestr("OEBPS/footer.xhtml", '<html><body><footer class="pg-boilerplate pgheader" '
                          'id="pg-footer"><div>*** END OF THE PROJECT GUTENBERG EBOOK ***</div>'
                          '<div>Updated editions will replace the previous one.</div></footer></body></html>')
            epub.writestr("OEBPS/big1.xhtml", '<html><body><div><img src="img/boat1-big.png" alt=""/><br/>'
                          '<a href="c1.xhtml#boat" title="back">back</a></div></body></html>')
            epub.writestr("OEBPS/img/boat1-big.png", b"png")
        for number in (1, 2):
            epub.writestr(f"OEBPS/c{number}.xhtml",
                          f"<html><body>{licence if extra and number == 1 else ''}"
                          f"<h1>Chapter {number}</h1><p>{PARAGRAPH}</p>"
                          f"<p>Second <em>paragraph</em>.</p><script>x()</script>"
                          f'<p><img src="img/boat{number}.png" alt="A boat"/></p></body></html>')
            epub.writestr(f"OEBPS/img/boat{number}.png", b"png")


def minimal_docx(path):
    paragraph = lambda style, text: (f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else "<w:p>") + \
        f"<w:r><w:t>{text}</w:t></w:r></w:p>"
    body = "".join(paragraph("Heading1", f"Chapter {n}") + paragraph(None, PARAGRAPH) for n in (1, 2))
    with zipfile.ZipFile(path, "w") as docx:
        docx.writestr("word/document.xml",
                      '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                      f"<w:body>{body}</w:body></w:document>")
        docx.writestr("docProps/core.xml",
                      '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/'
                      'core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>The Town</dc:title>'
                      "<dc:creator>Jane Doe</dc:creator></cp:coreProperties>")


class NewBook(unittest.TestCase):
    """`belbook new` makes the same book folder from any input."""

    def new(self, name, write, **options):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        source = root / name
        write(source)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            folder = belbook.new_book(str(source), root / "books", **({"lang": "en"} | options))
        return folder, belbook.read_json(folder / "book.json")

    def tearDown(self):
        self.tmp.cleanup()

    def assertTwoChapters(self, folder, book):
        self.assertEqual([chapter["id"] for chapter in book["chapters"]], ["ch01", "ch02"])
        self.assertEqual([chapter["original_title"] for chapter in book["chapters"]], ["Chapter 1", "Chapter 2"])
        source = (folder / book["chapters"][0]["source"]).read_text(encoding="utf-8")
        self.assertRegex(source, r"<!-- p01 -->\n\n# Chapter 1")
        self.assertIn("The little town stood by the lake", source)
        for name in ("glossary.json", "STYLE.md"):
            self.assertTrue((folder / name).exists(), name)

    def test_markdown(self):
        text = "".join(f"# Chapter {n}\n\n{PARAGRAPH}\n\n" for n in (1, 2))
        folder, book = self.new("town.md", lambda p: p.write_text(text, encoding="utf-8"))
        self.assertTwoChapters(folder, book)

    def test_plain_text_finds_chapter_lines(self):
        text = "The Town\n\n" + "".join(f"Chapter {n}\n\n{PARAGRAPH}\n\n" for n in (1, 2))
        folder, book = self.new("town.txt", lambda p: p.write_text(text, encoding="utf-8"))
        self.assertTwoChapters(folder, book)

    def test_epub_from_gutenberg_is_the_book_without_its_licence_and_image_pages(self):
        folder, book = self.new("town.epub", gutenberg_epub, lang=None)
        self.assertTwoChapters(folder, book)
        sources = "".join((folder / chapter["source"]).read_text(encoding="utf-8") for chapter in book["chapters"])
        self.assertNotIn("Gutenberg", sources)
        self.assertNotIn("back", sources)
        self.assertFalse((folder / "assets" / "boat1-big.png").exists())

    def test_epub_takes_its_metadata_and_skips_the_contents_page(self):
        folder, book = self.new("town.epub", minimal_epub, lang=None)
        self.assertTwoChapters(folder, book)
        self.assertEqual((book["original_title"], book["author"]["name"], book["original_lang"]),
                         ("The Town", "Jane Doe", "en"))
        source = (folder / book["chapters"][0]["source"]).read_text(encoding="utf-8")
        self.assertIn("Second *paragraph*.", source)
        self.assertNotIn("x()", source)
        # The image comes with the book; the translator turns its alt into a description.
        self.assertIn("![A boat](assets/boat1.png)", source)
        self.assertTrue((folder / "assets" / "boat1.png").exists())
        self.assertIn("assets/boat1.png", book["assets"])

    def test_docx(self):
        folder, book = self.new("town.docx", minimal_docx)
        self.assertTwoChapters(folder, book)
        self.assertEqual(book["original_title"], "The Town")

    def test_html_link_saved_and_read(self):
        page = "<html><head><title>The Town</title></head><body>" + "".join(
            f"<h2>Chapter {n}</h2><p>{PARAGRAPH}</p>" for n in (1, 2)) + "</body></html>"
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)

        def fake(url, destination):
            path = destination / "town.html"
            path.write_text(page, encoding="utf-8")
            return path

        with mock.patch.object(belbook, "download", fake), contextlib.redirect_stdout(io.StringIO()):
            folder = belbook.new_book("https://example.org/town.html", root / "books", lang="en")
        self.assertTwoChapters(folder, belbook.read_json(folder / "book.json"))

    def test_html_says_its_language(self):
        page = '<html lang="en-GB"><body>' + "".join(f"<h2>Chapter {n}</h2><p>{PARAGRAPH}</p>" for n in (1, 2))
        folder, book = self.new("town.html", lambda p: p.write_text(page, encoding="utf-8"), lang=None)
        self.assertTwoChapters(folder, book)
        self.assertEqual(book["original_lang"], "en")

    def test_a_long_chapter_comes_in_parts(self):
        text = "# Chapter 1\n\n" + f"{PARAGRAPH * 8}\n\n" * 80
        folder, book = self.new("town.md", lambda p: p.write_text(text, encoding="utf-8"))
        parts = book["chapters"]
        self.assertGreater(len(parts), 1)
        self.assertEqual({part["part_of"] for part in parts}, {"ch01"})
        self.assertTrue(all(len((folder / part["source"]).read_text(encoding="utf-8")) <= belbook.PART_CHARS * 1.1
                            for part in parts))

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdftoppm"), "Poppler is not installed")
    def test_pdf_text_layer_and_a_page_to_read_from_its_image(self):
        pages = [f"Chapter 1\n{PARAGRAPH}", "", f"Chapter 2\n{PARAGRAPH}"]
        folder, book = self.new("town.pdf", lambda p: minimal_pdf(p, pages), chapters="1-2,3")
        self.assertEqual([c["pdf_pages"] for c in book["chapters"]], [[1, 2], [3, 3]])
        source = (folder / book["chapters"][0]["source"]).read_text(encoding="utf-8")
        self.assertRegex(source, r"<!-- p01: 1 -->\n\nChapter 1")
        self.assertIn("<!-- read-page: source/pages/pdf-0002.jpg -->", source)
        self.assertTrue((folder / "source" / "pages" / "pdf-0002.jpg").exists())

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdftoppm"), "Poppler is not installed")
    def test_pages_to_read_come_back_from_the_original_in_a_new_chat(self):
        # The state never carries page images; the original attached again gives them back.
        pages = [f"Chapter 1\n{PARAGRAPH}", ""]
        folder, book = self.new("town.pdf", lambda p: minimal_pdf(p, pages))
        shutil.rmtree(folder / "source" / "pages")
        with contextlib.redirect_stdout(io.StringIO()):
            belbook.restore_pages(folder, folder / book["pdf"])
        self.assertTrue((folder / "source" / "pages" / "pdf-0002.jpg").exists())


PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0c"
       b"IDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82")
LONG = " ".join([TEXTS["be"]] * 4)


def write_epub(path, pages, files=()):
    """An EPUB of the given pages, (name, body) each, in reading order."""
    with zipfile.ZipFile(path, "w") as epub:
        epub.writestr("META-INF/container.xml", '<container><rootfile full-path="content.opf"/></container>')
        items = "".join(f'<item id="i{n}" href="{name}" media-type="application/xhtml+xml"/>'
                        for n, (name, _) in enumerate(pages))
        spine = "".join(f'<itemref idref="i{n}"/>' for n in range(len(pages)))
        epub.writestr("content.opf", '<package xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata>'
                      "<dc:title>Возера</dc:title><dc:language>bel</dc:language></metadata>"
                      f"<manifest>{items}</manifest><spine>{spine}</spine></package>")
        for name, body in pages:
            epub.writestr(name, f'<html xml:lang="en"><head><title>x</title></head><body>{body}</body></html>')
        for name, data in files:
            epub.writestr(name, data)


class AnyInput(unittest.TestCase):
    """Ugly EPUBs, web pages, archives and scans give the text of the book and nothing else."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def new(self, location, **options):
        self.said = io.StringIO()
        with contextlib.redirect_stdout(self.said), contextlib.redirect_stderr(self.said):
            self.folder = belbook.new_book(str(location), self.root / "books", force=True, **options)
        self.book = belbook.read_json(self.folder / "book.json")
        return "\n".join((self.folder / chapter["source"]).read_text(encoding="utf-8")
                         for chapter in self.book["chapters"])

    def epub(self, *pages, files=(), **options):
        write_epub(self.root / "k.epub", [(f"c{n}.xhtml", body) for n, body in enumerate(pages, 1)], files)
        return self.new(self.root / "k.epub", **options)

    def checked(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return belbook.check(self.folder, self.book, self.book["chapters"])

    # Notes

    def test_a_superscript_link_becomes_a_note(self):
        text = self.epub(f'<h3>Дзея першая</h3><p>{LONG}</p><p>Паспяшым, Куліна<sup><a href="#f1">1</a></sup>.</p>'
                         f'<p>{LONG}</p><hr/><p><sup><a id="f1">1</a></sup> &nbsp;&nbsp;Песня са зборніка.</p>')
        self.assertIn("Куліна[^n1].", text)
        self.assertIn("\n[^n1]: Песня са зборніка.", text)
        self.assertEqual(self.checked(), 0)

    def test_notes_on_a_page_of_their_own(self):
        text = self.epub(f'<h1>Глава 1</h1><p>{LONG} Моталь<a id="r1" href="c3.xhtml#n1">[1]</a> і Пінск*.</p>',
                         f'<h1>Глава 2</h1><p>{LONG} Кобрын<a id="r2" href="c3.xhtml#n2"><sup>2</sup></a>.</p>',
                         '<h2>Заўвагі</h2><ol><li id="n1"><p>Мястэчка. <a href="c1.xhtml#r1">↩</a></p></li>'
                         '<li id="n2"><p>Горад.</p><p>Другі абзац. <a href="c2.xhtml#r2">↩</a></p></li></ol>')
        self.assertEqual([c["original_title"] for c in self.book["chapters"]], ["Глава 1", "Глава 2"])
        self.assertIn("[^n1]: Мястэчка.\n", text)
        self.assertIn("[^n2]: Горад.\n\n    Другі абзац.\n", text)
        self.assertNotIn("↩", text)
        self.assertEqual(self.checked(), 0)

    def test_a_note_stays_with_its_text_when_the_chapter_is_cut_in_parts(self):
        self.epub("<h1>Глава</h1>" + f"<p>{LONG}</p>" * 60 + '<p>Моталь<sup><a href="#f">1</a></sup>.</p>'
                  + f"<p>{LONG}</p>" * 60 + '<p><a id="f">1</a> Мястэчка.</p>')
        self.assertGreater(len(self.book["chapters"]), 1)
        self.assertEqual(self.checked(), 0)

    def test_links_that_are_not_notes_stay_text(self):
        text = self.epub(f'<p><a href="#c1">1</a></p><p>Гл. <a href="#c1">2</a></p><h2 id="c1">1</h2><p>{LONG}</p>')
        self.assertNotIn("[^", text)

    def test_no_word_is_lost_or_moved_by_links_between_paragraphs(self):
        cases = {
            "the way back leads to the paragraph": f'<p id="r1">ЦЕЛА {LONG}<a href="#f1">1</a></p><p>{LONG}</p>'
                                                   '<p id="f1">1. ЗНОСКА <a href="#r1">↩</a></p>',
            "the way back leads to the chapter": f'<div id="t"><p>ЦЕЛА {LONG}<a href="#f1">1</a></p><p>{LONG}</p></div>'
                                                 '<p id="f1">1. ЗНОСКА <a href="#t">↑</a></p>',
            "a note opens the paragraph": f'<p><a id="r1" href="#f1">*</a> ЦЕЛА {LONG}</p>'
                                          '<p id="f1">ЗНОСКА <a href="#r1">*</a></p>',
            "both kinds of brackets": f'<p>ЦЕЛА [<a href="#f1">1</a>] і (<a href="#f2">2</a>) {LONG}</p>'
                                      '<p id="f1">1. ЗНОСКА</p><p id="f2">2. Другая</p>',
        }
        for name, body in cases.items():
            with self.subTest(name):
                text = self.epub("<h1>Глава</h1>" + body)
                self.assertEqual((text.count("ЦЕЛА"), text.count("ЗНОСКА")), (1, 1))
                self.assertIn("[^n1]: ЗНОСКА", text)
                self.assertEqual(self.checked(), 0)

    def test_a_mention_of_a_numbered_paragraph_is_no_note(self):
        text = self.epub(f'<h1>Г</h1><p id="p5">5. ПЯТЫ {LONG} гл. <a href="#p7">7</a> далей</p><p>6. ШОСТЫ</p>'
                         '<p id="p7">7. СЁМЫ, гл. <a href="#p5">5</a></p>')
        self.assertNotIn("[^", text)
        self.assertEqual(sorted(re.findall("ПЯТЫ|ШОСТЫ|СЁМЫ", text)), ["ПЯТЫ", "СЁМЫ", "ШОСТЫ"])

    def test_a_note_that_mentions_another_note(self):
        text = self.epub(f'<h1>Г</h1><p>{LONG}<sup><a href="#f1">1</a></sup></p>'
                         '<p id="f1">1. Гл.<a href="#f2">2</a></p><p id="f2">2. ЗНОСКАДВА</p>')
        self.assertIn("ЗНОСКАДВА", text)

    def test_every_word_of_a_random_page_is_in_the_book(self):
        chance = random.Random(14)
        for _ in range(120):
            words = [f"сл{n}ў" for n in range(200)]
            left = iter(words)

            def piece(depth):
                kind = chance.choice(["p", "p", "p", "div", "dd", "li", "center", "blockquote", "link", "pre", "open"])
                if kind in ("div", "blockquote") and depth < 4:
                    return f"<{kind}>" + "".join(piece(depth + 1) for _ in range(chance.randint(1, 4))) + f"</{kind}>"
                some = " ".join(word for word, _ in zip(left, range(chance.randint(1, 6))))
                if kind == "open":
                    return f'<p><a href="x.html">{some}</p>'
                if kind == "link":
                    return f'<p id="i{chance.randint(1, 9)}">{some}<a href="#i{chance.randint(1, 9)}">{chance.randint(1, 9)}</a>'
                return f"<{kind}>{some}" + (f"</{kind}>" if chance.random() < 0.7 else "")

            body = "".join(piece(0) for _ in range(40))
            parser = belbook.parse_html(f"<title>T</title><body>{body}")
            belbook.attach_notes([("", parser)])
            found = re.findall(r"сл\d+ў", "\n".join(parser.paragraphs))
            self.assertEqual(set(found), set(re.findall(r"сл\d+ў", body)), body)

    # The look of the text

    def test_signs_that_carry_meaning(self):
        text = self.epub(f"<h1>Мова C #</h1><p>{LONG} 10<sup>5</sup> м<sup>2</sup> <b><strong>тлуста</strong></b> "
                         "<i><em>курсіў</em></i></p><center>Янка Купала</center><center>Паўлінка</center>")
        for words in ("# Мова C \\#\n", "10⁵ м²", " **тлуста** *курсіў*", "Янка Купала\n\nПаўлінка"):
            self.assertIn(words, text)

    def test_text_typed_line_by_line(self):
        text = self.epub(f"<h1>Г</h1><pre>Мой родны кут,\nяк ты мне мілы!\n\n{TEXTS['be']}\n{TEXTS['be']}\n    Новы абзац</pre>")
        self.assertIn("Мой родны кут,\\\nяк ты мне мілы!\n\n", text)
        self.assertIn(f"{TEXTS['be']} {TEXTS['be']}\n\nНовы абзац", text)

    def test_italics_verse_and_line_breaks(self):
        text = self.epub(f"<h1>Верш<br/>першы</h1><p>{LONG} <i>Ціха. </i>Стала <b><i></i></b>так.</p>"
                         f"<p>Мой родны кут,<br/>як ты мне мілы!</p><p>{LONG}<br/>{LONG}</p>")
        self.assertIn("# Верш першы\n", text)
        self.assertIn("*Ціха.* Стала так.", text)
        self.assertIn("Мой родны кут,\\\nяк ты мне мілы!", text)
        self.assertIn(f"{TEXTS['be']}\n\n{TEXTS['be']}", text)

    def test_images_with_one_name_or_odd_names_or_none(self):
        text = self.epub(f'<h1>Глава</h1><p>{LONG}</p><img src="a/1.png" alt="A"/><img src="b/1.png" alt="B"/>'
                         '<img src="my%20pic(2).png" alt="[C]"/><img src="gone.png"/>',
                         files=[("a/1.png", PNG), ("b/1.png", PNG + b" "), ("my pic(2).png", PNG + b"  ")])
        linked = belbook.IMAGE.findall(text)
        self.assertEqual(len({path for _, path in linked}), 3)
        self.assertTrue(all((self.folder / path).is_file() for _, path in linked))
        self.assertNotIn("gone", text)

    # Web pages

    def page(self, body, encoding="utf-8", head='<meta charset="utf-8">'):
        menu = "".join(f'<li><a href="/{n}">Раздзел {n}</a></li>' for n in range(30))
        html = (f"<html><head>{head}<title>Возера</title></head><body><div class='top'><ul>{menu}</ul>"
                f"<h2>Новы нумар</h2><p>Анонс новага нумара.</p></div>{body}<div><h2>Чытайце таксама</h2>"
                f"<h3>Аўтар</h3><p>Паэт.</p></div><footer><p>Сувязь</p></footer></body></html>")
        return html.encode(encoding)

    def link(self, url, files, **options):
        """`belbook new <url>` with a site that serves the given files."""
        asked = []

        def fake(request, timeout=0):
            asked.append(request.full_url)
            if request.full_url not in files:
                raise belbook.URLError("404")
            kind, data = files[request.full_url]
            response = mock.MagicMock()
            response.__enter__.return_value = response
            response.read.return_value = data
            response.headers = email.message.Message()
            response.headers["Content-Type"] = kind
            response.geturl.return_value = request.full_url
            return response

        with mock.patch.object(belbook, "urlopen", fake):
            text = self.new(url, **options)
        self.asked = asked
        return text

    def test_a_link_gives_the_article_without_the_site(self):
        article = (f'<div id="m"><h1>Вампір</h1><div class="t"><p>{LONG}</p><img src="../i/a.png">'
                   f'<img src="lost.png"><p>{LONG}</p><p>{LONG}</p></div></div>')
        text = self.link("https://example.org/t/v", {
            "https://example.org/t/v": ("text/html", self.page(article)),
            "https://example.org/i/a.png": ("image/png", PNG)})
        self.assertEqual([c["original_title"] for c in self.book["chapters"]], ["Вампір"])
        for other in ("Раздзел", "Анонс", "таксама", "Сувязь", "lost"):
            self.assertNotIn(other, text)
        self.assertEqual(text.count(TEXTS["be"]), 12)
        self.assertIn("](assets/a.png)", text)
        self.assertEqual((self.book["work"], self.book["original_title"]), ("build", "Вампір"))
        self.assertIn("Па-за тэкстам", self.said.getvalue())

    def test_a_page_whose_chapters_lie_side_by_side_loses_none(self):
        body = "".join(f"<div><h2>Глава {n}</h2>" + f"<p>{LONG}</p>" * (30 if n == 1 else 8) + "</div>" for n in (1, 2))
        self.new_page = self.root / "k.html"
        self.new_page.write_text(f"<html><body>{body}</body></html>", encoding="utf-8")
        self.new(self.new_page)
        self.assertEqual([c["original_title"] for c in self.book["chapters"]
                          if c.get("part", [1])[0] == 1], ["Глава 1", "Глава 2"])

    def test_a_letter_keeps_its_greeting_and_signature_and_a_book_its_preface(self):
        (self.root / "k.html").write_text(f"<body><div><h1>Ліст</h1><p>Дарагі дружа!</p><p>{LONG * 9}</p>"
                                          "<p>Твой Янка, Вільня, 1919.</p></div></body>", encoding="utf-8")
        text = self.new(self.root / "k.html")
        self.assertIn("Дарагі дружа!", text)
        self.assertIn("Твой Янка", text)
        (self.root / "k.html").write_text(f"<body><div><h2>Прадмова</h2><p>{LONG * 4}</p></div><div><h2>Глава 1</h2>"
                                          + f"<p>{LONG}</p>" * 40 + "</div></body>", encoding="utf-8")
        self.assertIn("Прадмова", self.new(self.root / "k.html"))

    def test_html_that_leaves_its_tags_open(self):
        for body in ("<dl>" + "".join(f"<dd>АБЗАЦ{n}. {LONG}" for n in range(20)) + "</dl>",
                     "".join(f"<div class=ch><h2>Глава {n}</h2><p>АБЗАЦ{n}. {LONG}{LONG}" for n in range(20)),
                     "".join(f'<p>АБЗАЦ{n}. {LONG}' + '<a href="x.html">гл.</p>' * (n == 1) for n in range(20))):
            (self.root / "k.html").write_text(f"<html><head><title>T</title><body><h1>Н</h1>{body}", encoding="utf-8")
            text = self.new(self.root / "k.html")
            self.assertEqual(len(set(re.findall(r"АБЗАЦ\d+", text))), 20)

    def test_what_is_left_out_is_shown(self):
        (self.root / "k.html").write_text(f"<body><div><img src=a.png><p>Прысвячаю сваёй любай маці.</p></div><div><h1>Н</h1>"
                                          f"<p>{LONG}{LONG}</p><p>{LONG}{LONG}</p></div></body>", encoding="utf-8")
        text = self.new(self.root / "k.html") + self.said.getvalue()
        self.assertIn("Прысвячаю сваёй любай маці.", text)
        self.assertIn("Выяў па-за тэкстам: 1", text)
        (self.root / "k.txt").write_text(f"Прысвячаю маці\n\nРаздзел 1\n\n{LONG}", encoding="utf-8")
        self.assertIn("Прысвячаю маці", self.new(self.root / "k.txt") + self.said.getvalue())

    def test_the_type_of_a_link_is_the_servers(self):
        page = self.page(f"<div><h1>Кніга</h1><p>{LONG}</p></div>", "iso-8859-5", "")
        self.link("https://example.org/wiki/File:Kniha.pdf",
                  {"https://example.org/wiki/File:Kniha.pdf": ("text/html; charset=iso-8859-5", page)})
        self.assertEqual(self.book["input"], "original/File-Kniha.pdf.html")
        self.assertEqual(self.book["original_lang"], "be")

    def test_a_cyrillic_address(self):
        self.link("https://be.example.org/wiki/Моталь?a=1", {
            "https://be.example.org/wiki/%D0%9C%D0%BE%D1%82%D0%B0%D0%BB%D1%8C?a=1":
                ("text/html", self.page(f"<div><h1>Моталь</h1><p>{LONG}</p></div>"))})
        self.assertEqual(self.book["chapters"][0]["original_title"], "Моталь")

    def test_an_old_page_in_a_windows_encoding(self):
        for head in ('<meta http-equiv="Content-Type" content="text/html; charset=windows-1251">', ""):
            (self.root / "k.html").write_bytes(self.page(f"<div><h1>Воўк</h1><p>{LONG}</p></div>", "cp1251", head))
            self.assertIn(TEXTS["be"], self.new(self.root / "k.html"))
        (self.root / "k.txt").write_bytes(LONG.encode("cp1251"))
        self.assertIn(TEXTS["be"], self.new(self.root / "k.txt"))

    def test_one_broken_byte_does_not_change_the_encoding(self):
        (self.root / "k.txt").write_bytes(LONG.encode("utf-8") + b"\xd0 " + LONG.encode("utf-8"))
        self.assertIn(TEXTS["be"], self.new(self.root / "k.txt"))

    def test_the_language_given_settles_an_old_encoding(self):
        (self.root / "k.txt").write_bytes(("Zażółć gęślą jaźń. " * 20).encode("cp1250"))
        self.assertIn("Zażółć gęślą jaźń", self.new(self.root / "k.txt", lang="pl"))
        (self.root / "k.html").write_bytes(('<?xml version="1.0" encoding="iso-8859-2"?><html><body><h1>Rozdział</h1><p>'
                                            + "Zażółć gęślą jaźń. " * 20 + "</p></body></html>").encode("iso-8859-2"))
        self.assertIn("Zażółć gęślą jaźń", self.new(self.root / "k.html"))
        self.assertEqual(self.book["original_lang"], "pl")

    def test_windows_line_ends_and_control_signs(self):
        (self.root / "k.txt").write_bytes(LONG.encode() + "\r\nдругі радок\x01\r\n\r\nНовы абзац".encode())
        text = self.new(self.root / "k.txt")
        self.assertIn(f"{LONG}\nдругі радок\n\nНовы абзац", text)

    # Markdown

    def test_markdown_keeps_its_head_notes_images_and_first_line(self):
        (self.root / "p.png").write_bytes(PNG)
        dot = "data:image/png;base64," + base64.b64encode(PNG).decode()
        (self.root / "k.md").write_text(
            f"---\ntitle: \"Возера\"\nauthor: Янка\n---\n\n# Кніга\nПЕРШЫ РАДОК {LONG}\n\n## Адзін\n\n"
            f"Тэкст ![а](p.png) далей[^1].\n\n[^1]: Зноска.\n\n    Яе другі абзац.\n\n## Два\n\n{LONG} ![б]({dot})\n",
            encoding="utf-8")
        text = self.new(self.root / "k.md")
        self.assertIn("ПЕРШЫ РАДОК", text)
        self.assertIn("Тэкст ![а](assets/p.png) далей", text)
        self.assertIn("[^1]: Зноска.\n\n    Яе другі абзац.", text)
        self.assertNotIn("title:", text)
        self.assertEqual((self.book["original_title"], self.book["author"]["name"]), ("Кніга", "Янка"))
        self.assertEqual(self.checked(), 0)

    def test_a_sentence_is_no_chapter(self):
        (self.root / "k.txt").write_text(f"Глава 1. Дом.\n\n{LONG}\n\nЧастка людзей пайшла дадому.\n\n{LONG}",
                                         encoding="utf-8")
        self.new(self.root / "k.txt")
        self.assertEqual([c["original_title"] for c in self.book["chapters"]], ["Глава 1. Дом."])

    # EPUB files made by hand

    def test_an_epub_written_in_another_manner(self):
        with zipfile.ZipFile(self.root / "k.epub", "w") as epub:
            epub.writestr("META-INF/container.xml", "<container><rootfile full-path='c.opf'/></container>")
            epub.writestr("c.opf", "<opf:package><opf:manifest><opf:item href='a&amp;b.xhtml' id='a'/>"
                          "<opf:item id='x' href='gone.xhtml'/><opf:item id='p' href='p.xhtml'/>"
                          "<opf:item id='i' href='i.xhtml'/></opf:manifest><opf:spine><opf:itemref idref='a'/>"
                          "<opf:itemref idref='x'/><opf:itemref idref='p'/><opf:itemref idref='i'/></opf:spine></opf:package>")
            epub.writestr("a&b.xhtml", f"<body><h1>Адзін</h1><p>{LONG}</p></body>")
            epub.writestr("p.xhtml", '<body><h1><a href="toc.xhtml">ЧАСТКА ДРУГАЯ</a></h1></body>')
            epub.writestr("i.xhtml", '<body><img src="t.png" alt="Партрэт"/></body>')
            epub.writestr("t.png", PNG)
        text = self.new(self.root / "k.epub")
        self.assertIn("ЧАСТКА ДРУГАЯ", text)
        self.assertIn("![Партрэт](assets/t.png)", text)
        self.assertIn("gone.xhtml", self.said.getvalue())

    # Archives

    def test_a_page_in_a_zip_keeps_its_pictures(self):
        with zipfile.ZipFile(self.root / "k.zip", "w") as archive:
            archive.writestr("a/k.html", f"<body><div><h1>Г</h1><p>{LONG}</p><img src='i/p.png'><p>{LONG}</p></div></body>")
            archive.writestr("a/i/p.png", PNG)
            archive.writestr("../../out.png", PNG)
        self.assertIn("](assets/p.png)", self.new(self.root / "k.zip"))
        self.assertFalse(list(self.root.rglob("out.png")))

    def test_again_from_the_original_inside_the_book(self):
        (self.root / "k.txt").write_text(LONG, encoding="utf-8")
        self.new(self.root / "k.txt")
        self.assertIn(TEXTS["be"], self.new(self.folder / "original" / "k.txt", book_id="k"))
        self.assertTrue((self.folder / "original" / "k.txt").is_file())

    def zip(self, *names):
        with zipfile.ZipFile(self.root / "k.zip", "w") as archive:
            for name in names:
                archive.writestr(name, LONG)
        return self.root / "k.zip"

    def test_a_book_inside_a_zip(self):
        self.assertIn(TEXTS["be"], self.new(self.zip("папка/kniha.txt", "__MACOSX/._kniha.txt", "cover.jpg")))
        self.assertEqual(self.book["input"], "original/kniha.txt")

    def test_a_zip_with_several_books_or_none_is_told_apart(self):
        with self.assertRaisesRegex(ValueError, "a.txt.*b.txt"):
            self.new(self.zip("a.txt", "b.txt"))
        with self.assertRaisesRegex(ValueError, "няма кнігі"):
            self.new(self.zip("a.exe"))

    # Scans

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdftoppm"), "Poppler is not installed")
    def test_page_images_have_one_size_whatever_the_pdf_says(self):
        for scale in (1, 4):
            minimal_pdf(self.root / "k.pdf", ["", ""], scale)
            text = self.new(self.root / "k.pdf", lang="be")
            names = belbook.READ_PAGE.findall(text)
            self.assertEqual(len(names), 2)
            for name in names:
                self.assertEqual(max(jpeg_size((self.folder / name).read_bytes())), belbook.PAGE_PIXELS)

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdftoppm"), "Poppler is not installed")
    def test_a_bad_text_layer_can_be_read_from_images(self):
        minimal_pdf(self.root / "k.pdf", ["Jlaciiaya kHira", "Jpyraia"])
        text = self.new(self.root / "k.pdf", lang="be", from_images=True)
        self.assertEqual(len(belbook.READ_PAGE.findall(text)), 2)
        self.assertNotIn("kHira", text)

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdftoppm"), "Poppler is not installed")
    def test_a_state_from_1_3_gets_its_png_pages_back(self):
        minimal_pdf(self.root / "k.pdf", [""])
        self.new(self.root / "k.pdf", lang="be")
        source = self.folder / self.book["chapters"][0]["source"]
        source.write_text("<!-- p01: 1 -->\n\n<!-- read-page: source/pages/pdf-0001.png -->\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            belbook.restore_pages(self.folder, self.root / "k.pdf")
        self.assertTrue((self.folder / "source/pages/pdf-0001.png").read_bytes().startswith(b"\x89PNG"))

    def djvu(self, text=""):
        """One page made by DjVuLibre: a black square, with a text layer when given."""
        (self.root / "k.pbm").write_text("P1\n800 1200\n" + ("0 " * 800 + "\n") * 300 + ("1 " * 800 + "\n") * 900)
        subprocess.run(["cjb2", "k.pbm", "k.djvu"], cwd=self.root, check=True)
        if text:
            (self.root / "t.txt").write_text(f'(page 0 0 800 1200 "{text}")', encoding="utf-8")
            subprocess.run(["djvused", "k.djvu", "-e", "select 1; set-txt t.txt; save"], cwd=self.root, check=True)
        return self.root / "k.djvu"

    @unittest.skipUnless(shutil.which("cjb2") and shutil.which("pdftoppm"), "DjVuLibre is not installed")
    def test_djvu_gives_its_text_or_its_pages(self):
        self.assertIn(TEXTS["be"], self.new(self.djvu(TEXTS["be"])))
        self.assertEqual(self.book["work"], "build")
        text = self.new(self.djvu(), lang="be")
        name, = belbook.READ_PAGE.findall(text)
        self.assertEqual(max(jpeg_size((self.folder / name).read_bytes())), belbook.PAGE_PIXELS)

    def test_the_paragraphs_of_a_djvu(self):
        def run(command, **_):
            return b"1" if command[0] == "djvused" else (LONG + "\n\x1fНовы абзац\n\x1d\x0b\f").encode()

        (self.root / "k.djvu").write_bytes(b"AT&T")
        with mock.patch.object(belbook.shutil, "which", return_value="x"), \
                mock.patch.object(belbook.subprocess, "check_output", run):
            text = self.new(self.root / "k.djvu")
        self.assertIn("\n\nНовы абзац\n", text)
        self.assertNotRegex(text, "[\x0b-\x1f]")

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdftoppm"), "Poppler is not installed")
    def test_a_scan_asks_its_language_before_it_draws_pages(self):
        minimal_pdf(self.root / "k.pdf", [""])
        with mock.patch.object(belbook, "page_images") as draw, self.assertRaisesRegex(ValueError, "--lang"):
            self.new(self.root / "k.pdf")
        draw.assert_not_called()

    def test_djvu_without_its_program_says_what_is_missing(self):
        (self.root / "k.djvu").write_bytes(b"AT&TFORM")
        with mock.patch.object(belbook.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "DjVuLibre"):
                self.new(self.root / "k.djvu", lang="be")

    def test_headings_skip_no_level(self):
        text = self.epub(f"<h3>Дзея</h3><h5>Карціна</h5><p>{LONG}</p>", f"<h3>Дзея</h3><h6>Выхад</h6><p>{LONG}</p>")
        self.assertIn("\n## Карціна\n", text)
        self.assertIn("\n### Выхад\n", text)

    # Images XeLaTeX cannot print

    # 3×2 pixels: red, green, blue / blue, transparent, red; made with Pillow, LZW as in any GIF.
    GIF = base64.b64decode("R0lGODlhAwACAIEAAP8AAAD/AAAA/wkJCSH5BAEAAAMALAAAAAADAAIAAAgJAAEEECBgAICAADs=")

    def test_a_gif_is_read_pixel_by_pixel(self):
        png = belbook.gif_to_png(self.GIF)
        size = png.index(b"IHDR") + 4
        self.assertEqual((int.from_bytes(png[size:size + 4]), int.from_bytes(png[size + 4:size + 8])), (3, 2))
        start = png.index(b"IDAT")
        rows = zlib.decompress(png[start + 4:start + 4 + int.from_bytes(png[start - 4:start])])
        red, green, blue, white = b"\xff\0\0", b"\0\xff\0", b"\0\0\xff", b"\xff\xff\xff"
        self.assertEqual(rows, b"\0" + red + green + blue + b"\0" + blue + white + red)

    @unittest.skipUnless(shutil.which("pandoc") and shutil.which("xelatex") and shutil.which("pdfimages"),
                         "XeLaTeX or Poppler is not installed")
    def test_the_pdf_shows_a_gif_and_loses_only_a_broken_image(self):
        self.epub(f'<h1>Глава</h1><p>{LONG}</p><img src="a.gif" alt="A"/><img src="b.gif" alt="B"/><p>{LONG}</p>',
                  files=[("a.gif", self.GIF), ("b.gif", b"GIF89a")])
        said = io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            code = belbook.build(self.folder, self.book, Args(chapter=None, through=None, output=None, formats="pdf"))
        self.assertEqual(code, 0, said.getvalue())
        self.assertRegex(said.getvalue(), r"не друкуе: b\.gif\.")
        pdf = next((self.folder / "dist").glob("*.pdf"))
        listed = subprocess.run(["pdfimages", "-list", str(pdf)], capture_output=True, text=True).stdout
        self.assertRegex(listed, r"image +3 +2 ")
        # One chapter needs no contents page.
        self.assertNotIn("Змест", "".join(belbook.pdf_text(pdf)))


def jpeg_size(data):
    """Width and height from a JPEG's frame header."""
    assert data[:2] == b"\xff\xd8", "not a JPEG"
    at = 2
    while data[at + 1] not in (0xC0, 0xC1, 0xC2):
        at += 2 + int.from_bytes(data[at + 2:at + 4])
    return int.from_bytes(data[at + 7:at + 9]), int.from_bytes(data[at + 5:at + 7])


class BrokenPictures(unittest.TestCase):
    def test_a_broken_gif_is_an_error_the_pdf_survives(self):
        data = b"GIF89a\x01\0\x01\0\x80\0\0" + b"\0" * 6 + b",\0\0\0\0\x01\0\x01\0\0\x02\x02\x77\x77\0;"
        with self.assertRaises((ValueError, IndexError)):
            belbook.gif_to_png(data)


class SkillsInstall(unittest.TestCase):
    """`npx skills add` copies each skill's folder and nothing else, and skips one whose front matter is not YAML."""

    def test_every_skill_has_a_front_matter_yaml_reads(self):
        skills = sorted((REPO / "skills").glob("*/SKILL.md"))
        self.assertEqual(len(skills), 9)
        for skill in skills:
            with self.subTest(skill.parent.name):
                _, front, _ = skill.read_text(encoding="utf-8").split("---\n", 2)
                fields = dict(line.split(": ", 1) for line in front.strip().splitlines())
                self.assertEqual(fields["name"], skill.parent.name)
                # An unquoted YAML value may hold no «: » and no « #».
                self.assertNotRegex(fields["description"], r": | #|:$|^[\"'\[{>|*&!%@`]")

    def test_the_command_runs_from_the_skill_folder_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(PATH.parent, Path(tmp) / "belbook")
            (Path(tmp) / "k.md").write_text(f"# Возера\n\n{TEXTS['be']}\n", encoding="utf-8")
            for command in (["new", "k.md"], ["--book", "translated-books/k", "build", "--formats", "md"]):
                done = subprocess.run([sys.executable, str(Path(tmp) / "belbook" / "belbook"), *command], cwd=tmp,
                                      capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(done.returncode, 0, done.stderr)


class StatusAndState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        text = "".join(f"# Chapter {n}\n\n{PARAGRAPH}\n\n" for n in (1, 2))
        (self.root / "town.md").write_text(text, encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.folder = belbook.new_book(str(self.root / "town.md"), self.root / "books", lang="en")

    def tearDown(self):
        self.tmp.cleanup()

    def translate(self, chapter):
        (self.folder / "chapters" / f"{chapter}.be.md").write_text(
            "<!-- p01 -->\n\n# Глава\n\nМястэчка стаяла каля возера.\n", encoding="utf-8")

    def status(self):
        book = belbook.read_json(self.folder / "book.json")
        return belbook.book_status(self.folder, book)

    def test_next_is_the_first_chapter_not_translated(self):
        self.assertEqual(self.status()["next"], "ch01")
        self.translate("ch01")
        self.assertEqual(self.status()["next"], "ch02")

    def test_a_changed_original_block_shows_up(self):
        self.translate("ch01")
        book = belbook.read_json(self.folder / "book.json")
        belbook.record_hashes(self.folder, book, book["chapters"][:1])
        belbook.write_json(self.folder / "book.json", book)
        source = self.folder / "source" / "ch01.en.md"
        source.write_text(source.read_text(encoding="utf-8").replace("lake", "river"), encoding="utf-8")
        self.assertEqual(self.status()["changed"], ["ch01/p01"])

    def test_pack_and_unpack_give_the_same_next_chapter_and_leave_the_original_out(self):
        self.translate("ch01")
        (self.folder / "original").mkdir(exist_ok=True)
        (self.folder / "original" / "scan.pdf").write_bytes(b"%PDF")
        (self.folder / "source" / "pages").mkdir()
        (self.folder / "source" / "pages" / "pdf-0001.png").write_bytes(b"png")
        with contextlib.redirect_stdout(io.StringIO()):
            archive = belbook.pack(self.folder, self.root / "out")
        self.assertTrue(archive.name.endswith(".belbook.zip"))
        with zipfile.ZipFile(archive) as state:
            names = state.namelist()
        self.assertFalse([name for name in names if "/original/" in name or name.endswith(".png")])
        with contextlib.redirect_stdout(io.StringIO()):
            folder = belbook.unpack(archive, self.root / "elsewhere")
        book = belbook.read_json(folder / "book.json")
        self.assertEqual(belbook.book_status(folder, book)["next"], "ch02")

    def test_a_state_from_1_3_goes_on(self):
        book = belbook.read_json(self.folder / "book.json")
        del book["work"]
        book |= {"title": "Мястэчка", "model": "Claude", "author": {"name": "J", "be": "Дж", "file_as": "J"}}
        belbook.write_json(self.folder / "book.json", book)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            folder = belbook.unpack(belbook.pack(self.folder, self.root), self.root / "again")
            for chapter in book["chapters"]:
                (folder / chapter["translation"]).write_text("<!-- p01 -->\n\n# Глава\n\nТэкст.\n", encoding="utf-8")
            code = belbook.build(folder, belbook.read_json(folder / "book.json"),
                                 Args(chapter=None, through=None, output=None, formats="md"))
        self.assertEqual(code, 0)
        self.assertIn("Нейрапераклад: Claude", next((folder / "dist").glob("*.md")).read_text(encoding="utf-8"))

    def test_unpack_refuses_a_path_outside_the_book(self):
        archive = self.root / "bad.belbook.zip"
        with zipfile.ZipFile(archive, "w") as state:
            state.writestr("book/book.json", "{}")
            state.writestr("../evil.txt", "x")
        with self.assertRaises(ValueError):
            belbook.unpack(archive, self.root / "elsewhere")


class ErrorsInBelarusian(unittest.TestCase):
    """What goes wrong outside belbook reaches the person in Belarusian, never as Python's English or a traceback."""

    def run_cli(self, *argv):
        result = subprocess.run([sys.executable, str(PATH), *argv], capture_output=True)
        return result.returncode, result.stderr.decode("utf-8")

    def assert_belarusian(self, stderr, folder):
        self.assertTrue(stderr.startswith("belbook: "), stderr)
        self.assertNotIn("Traceback", stderr)
        # A path is the person's own, in whatever words it has (macOS gives /private/var/… for /var/…).
        for path in (str(Path(folder).resolve()), str(folder)):
            stderr = stderr.replace(path, "")
        words = stderr.replace("belbook", "").replace("book.json", "")
        self.assertIsNone(re.search(r"[a-z]{4,}", words), stderr)  # English words; EPUB, ZIP are names

    def test_a_file_that_is_not_a_zip(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "x.belbook.zip"
            archive.write_text("not a zip", encoding="utf-8")
            code, stderr = self.run_cli("unpack", str(archive), "--into", str(Path(folder) / "out"))
        self.assertEqual(code, 1)
        self.assert_belarusian(stderr, folder)

    def test_a_broken_book_json(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "book.json").write_text("{\n,", encoding="utf-8")
            code, stderr = self.run_cli("--book", folder, "status")
        self.assertEqual(code, 1)
        self.assert_belarusian(stderr, folder)
        self.assertIn("радок 2", stderr)

    def test_a_folder_where_a_file_should_be(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "book.json").mkdir()
            code, stderr = self.run_cli("--book", folder, "status")
        self.assertEqual(code, 1)
        self.assert_belarusian(stderr, folder)

    def test_no_network(self):
        error = belbook.URLError(OSError("Tunnel connection failed: 502 Bad Gateway"))
        self.assertIsNone(re.search(r"[a-z]{4,}", belbook.explain(error)), belbook.explain(error))

    def test_an_unknown_command(self):
        code, stderr = self.run_cli("foo")
        self.assertEqual(code, 2)
        self.assertNotIn("'", stderr.splitlines()[-1])


class Console(unittest.TestCase):
    def test_writes_belarusian_whatever_the_console_encoding(self):
        env = {key: value for key, value in os.environ.items() if key not in ("PYTHONIOENCODING", "PYTHONUTF8")}
        env["PYTHONIOENCODING"] = "cp1252"
        result = subprocess.run([sys.executable, str(PATH), "check", "--chapter", "ch01"],
                                capture_output=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        self.assertIn("памылак 0", result.stdout.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
