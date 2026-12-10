"""The website (website/) keeps the README's big picture and message (AGENTS.md, "Website"), uses the README's own
images, keeps EmptyOS's page rules, and packages as an EmptyOS static Thing (./emptyos-package)."""

import importlib.util
import os
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("website", REPO / "scripts/website.py")
website = importlib.util.module_from_spec(spec)
spec.loader.exec_module(website)

README = (REPO / "README.md").read_text(encoding="utf-8")
PAGE = website.PAGE.read_text(encoding="utf-8")
TAGLINE = ("A DFM-first CAD harness for your coding agent.",
           "Your agent designs parts that can be made. You point, mark up, review and approve.")


class Page(HTMLParser):
    """The page's text, its workflow steps (title, image), maker tiles (link, image, alt), images and scripts."""

    def __init__(self) -> None:
        super().__init__()
        self.text: list[str] = []
        self.steps: list[list[str]] = []  # [title, image]
        self.makers: list[tuple[str | None, str, str]] = []
        self.images: list[str] = []
        self.scripts: list[str] = []
        self.stylesheets: list[str] = []
        self.wrapped: list[str] = []  # paragraphs whose source spans lines
        self._in_step_title = False
        self._in_number = False
        self._in_makers = False
        self._link: str | None = None
        self._p: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if tag == "article" and "step" in classes:
            self.steps.append(["", ""])
        elif tag == "h3" and self.steps and not self.steps[-1][0]:
            self._in_step_title = True
        elif tag == "span" and "n" in classes:
            self._in_number = True
        elif tag == "ul" and "tiles" in classes:
            self._in_makers = True
        elif tag == "a":
            self._link = a.get("href")
        elif tag == "img":
            self.images.append(a["src"])
            if self._in_makers:
                self.makers.append((self._link, a["src"], a.get("alt", "")))
            elif self.steps and not self.steps[-1][1]:
                self.steps[-1][1] = a["src"]
        elif tag == "script":
            self.scripts.append(a.get("src", ""))
        elif tag == "link" and a.get("rel") == "stylesheet":
            self.stylesheets.append(a.get("href", ""))
        elif tag == "p":
            self._p = []

    def handle_endtag(self, tag):
        if tag == "h3":
            self._in_step_title = False
        elif tag == "span":
            self._in_number = False
        elif tag == "ul":
            self._in_makers = False
        elif tag == "a":
            self._link = None
        elif tag == "p" and self._p is not None:
            if "\n" in "".join(self._p):
                self.wrapped.append("".join(self._p))
            self._p = None

    def handle_data(self, data):
        self.text.append(data)
        if self._p is not None:
            self._p.append(data)
        if self._in_step_title and not self._in_number:
            self.steps[-1][0] += data

    def plain(self) -> str:
        return re.sub(r"\s+", " ", "".join(self.text))


@pytest.fixture(scope="module")
def page() -> Page:
    parsed = Page()
    parsed.feed(PAGE)
    for step in parsed.steps:
        step[0] = step[0].strip()
    return parsed


def readme_steps() -> list[tuple[str, str]]:
    """(title, image) of each numbered workflow step, in the README's order."""
    sections = re.split(r"^### ", README, flags=re.M)[1:]
    steps = []
    for section in sections:
        heading = re.match(r"(\d+)\. (.+)", section)
        if heading:
            image = re.search(r'<img src="docs/images/([^"]+)"', section)
            steps.append((heading.group(2).strip(), image.group(1) if image else ""))
    return steps


def readme_makers() -> list[tuple[str | None, str, str]]:
    makers = README.split("## Makers", 1)[1].split("\n## ", 1)[0]
    tiles = []
    for tile in re.finditer(r'(?:<a href="([^"]+)">)?<img src="docs/images/(makers/[^"]+)" alt="([^"]*)"', makers):
        tiles.append((tile.group(1), "images/" + tile.group(2), tile.group(3)))
    return tiles


def test_tagline_in_both(page):
    for line in TAGLINE:
        assert line in README
        assert line in page.plain()


def test_nine_steps_in_the_readmes_order_with_its_images(page):
    steps = readme_steps()
    assert len(steps) == 9
    assert [title for title, _ in steps] == [title for title, _ in page.steps]
    assert ["images/" + image for _, image in steps] == [image for _, image in page.steps]


def test_every_readme_screenshot_is_on_the_site_and_back(page):
    readme = {"images/" + p for p in re.findall(r'src="docs/images/([^"/]+\.png)"', README)}
    site = {src for src in page.images if src.startswith("images/") and "/makers/" not in src}
    assert readme == site


def test_makers_match_the_readme(page):
    assert readme_makers(), "the README lists no maker tiles"
    assert page.makers == readme_makers()
    assert "Logos are trademarks of their owners" in README
    assert "Logos are trademarks of their owners" in page.plain()


def test_no_comparison_with_other_cad(page):
    assert "compare" not in PAGE.lower()


def test_every_local_file_exists_in_the_repository():
    refs = website.local_refs()
    assert "site.css" in refs
    for ref in refs:
        assert website.source_of(ref).is_file(), ref
    # images come from the README's folder, never from copies under website/
    assert not list(website.SITE.rglob("*.png"))


def test_emptyos_page_rules(page):
    assert PAGE.count("<emptyos-badge></emptyos-badge>") == 1
    assert page.scripts == ["/_system/app/badge.js"]
    assert '<link rel="manifest" href="/_system/app/manifest.webmanifest" crossorigin="use-credentials">' in PAGE
    assert '<link rel="apple-touch-icon" href="/_system/app/icon-180.png">' in PAGE
    # nothing from a third party: images and stylesheets are the package's own
    assert all(website.is_local(src) for src in page.images)
    assert all(website.is_local(href) for href in page.stylesheets)
    assert "@import" not in (website.SITE / "site.css").read_text(encoding="utf-8")


def test_paragraphs_unwrapped_and_nothing_private(page):
    assert page.wrapped == []
    for path in website.SITE.iterdir():
        text = path.read_text(encoding="utf-8")
        for private in ("/home/", "/Users/", "C:\\Users", "T17"):
            assert private not in text, (path.name, private)


@pytest.mark.skipif(os.name == "nt", reason="the package's ./verify is a POSIX shell script for EmptyOS")
def test_emptyos_package(tmp_path):
    dest = tmp_path / "pkg"
    subprocess.run([str(REPO / "emptyos-package"), str(dest)], check=True, capture_output=True)
    thing = (dest / "thing.yaml").read_text(encoding="utf-8")
    for line in ("id: gusset", "name: Gusset", "type: static", "directory: public", "route: /gusset",
                 "visibility: private"):
        assert line in thing.splitlines()
    description = re.search(r"^description: (.+)$", thing, re.M).group(1)
    assert 0 < len(description) <= 200
    icon = (dest / "icon.svg").read_text(encoding="utf-8")
    assert 'xmlns="http://www.w3.org/2000/svg"' in icon and 'viewBox="0 0 24 24"' in icon
    assert 'stroke="currentColor"' in icon and "<text" not in icon
    assert os.access(dest / "verify", os.X_OK)
    assert (dest / "public" / "index.html").read_text(encoding="utf-8") == PAGE
    for ref in website.local_refs():
        assert (dest / "public" / ref).read_bytes() == website.source_of(ref).read_bytes()
    ok = subprocess.run([str(dest / "verify")], capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    # a missing image fails ./verify
    (dest / "public" / "images" / "bridge.png").unlink()
    broken = subprocess.run([str(dest / "verify")], capture_output=True, text=True)
    assert broken.returncode != 0 and "images/bridge.png" in broken.stderr
    # so does a missing preview card
    (dest / "public" / "images" / "bridge.png").write_bytes(website.source_of("images/bridge.png").read_bytes())
    (dest / "public" / "images" / "social-card.png").unlink()
    no_card = subprocess.run([str(dest / "verify")], capture_output=True, text=True)
    assert no_card.returncode != 0 and "social-card.png" in no_card.stderr
    # the deploy contract: a fresh absolute directory only
    again = subprocess.run([str(REPO / "emptyos-package"), str(dest)], capture_output=True, text=True)
    assert again.returncode != 0


def test_social_preview_card():
    """X's large card (and Open Graph's, for LinkedIn, Slack, Discord, iMessage): absolute links to the site's own
    1200 x 630 image, which the package serves."""
    meta = dict(re.findall(r'<meta (?:property|name)="((?:og|twitter):[^"]+)" content="([^"]*)">', PAGE))
    assert meta["twitter:card"] == "summary_large_image"
    assert meta["og:url"] == website.SITE_URL
    assert f'<link rel="canonical" href="{website.SITE_URL}">' in PAGE
    assert meta["og:title"] == re.search(r"<title>(.+)</title>", PAGE).group(1)
    assert meta["og:description"] == TAGLINE[1]
    assert meta["og:image:alt"]
    image = meta["og:image"]
    assert image == website.SITE_URL + "images/social-card.png"
    assert website.source_of(image.removeprefix(website.SITE_URL)) == website.CARD
    assert image.removeprefix(website.SITE_URL) in website.local_refs()
    assert website.png_size(website.CARD) == website.CARD_SIZE == (1200, 630)
    assert (int(meta["og:image:width"]), int(meta["og:image:height"])) == website.CARD_SIZE
    assert website.CARD.stat().st_size < 5 * 1024 * 1024  # X's limit
    # the card says what the site says
    card = website.CARD_SOURCE.read_text(encoding="utf-8")
    assert TAGLINE[0] in card and TAGLINE[1] in card
