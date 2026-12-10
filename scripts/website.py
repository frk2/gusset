"""Gusset's website (website/), packaged as an EmptyOS static Thing.

The page's images are the README's: `images/...` on the site is `docs/images/...` in the repository, and
`icons/...` is `packaging/icons/...`, so a README screenshot update updates the site. Nothing is copied into
website/ itself.

    ./emptyos-package /abs/fresh/dir            # what emptyos-deploy runs (this script's `package`)
    python3 scripts/website.py package /abs/fresh/dir
    python3 -m http.server -d /abs/fresh/dir/public   # preview (EmptyOS's /_system/ files are missing locally)

The package: thing.yaml, icon.svg, README.md, an executable ./verify (POSIX sh: the page, its stylesheet and every
local file it references are there), and public/ with the page and the files it references. Standard library only.

The social preview card (the page's og:image, X's summary_large_image) is docs/images/social-card.png, rendered from
website/social-card.html with headless Chrome; render it again after changing the card, the tagline or the hero:

    python3 scripts/website.py card
"""

import os
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "website"
PAGE = SITE / "index.html"
# The site's public address: a preview card's image and page links must be absolute.
SITE_URL = "https://gusset.faraz.emptyos.app/"
CARD_SOURCE = SITE / "social-card.html"
CARD = ROOT / "docs" / "images" / "social-card.png"
CARD_SIZE = (1200, 630)
# A site path's prefix and the repository folder it comes from; anything else is in website/.
SOURCES = (("images/", ROOT / "docs" / "images"), ("icons/", ROOT / "packaging" / "icons"))

THING_YAML = """\
id: gusset
name: Gusset
description: Gusset's website. A DFM-first CAD harness for your coding agent.
type: static
directory: public
route: /gusset
visibility: private
"""

VERIFY = r"""#!/bin/sh
# Checks this package: the manifest, the page with its EmptyOS badge, and every local file the page references.
set -eu
cd "$(dirname "$0")"
fail() { echo "verify: $*" >&2; exit 1; }
[ -s thing.yaml ] || fail "no thing.yaml"
[ -s icon.svg ] || fail "no icon.svg"
[ -s public/index.html ] || fail "no public/index.html"
grep -q '<emptyos-badge></emptyos-badge>' public/index.html || fail "the page has no EmptyOS badge"
grep -q 'src="/_system/app/badge.js"' public/index.html || fail "the page does not load the badge script"
refs=$(grep -o -E '(src|href)="[^"]*"' public/index.html | sed -E 's/^(src|href)="//; s/"$//' \
  | grep -v -E '^(https?:|mailto:|#|/)' | sort -u)
[ -n "$refs" ] || fail "the page references no local files"
missing=0
for ref in $refs; do
  if [ ! -s "public/$ref" ]; then echo "verify: missing public/$ref" >&2; missing=1; fi
done
[ "$missing" -eq 0 ] || exit 1
# The social preview card: the page names its image at the site's address, and the package has it.
card=$(grep -o -E '<meta property="og:image" content="[^"]*"' public/index.html | sed -E 's/.*content="//; s/"$//')
[ -n "$card" ] || fail "the page has no og:image"
grep -q '<meta name="twitter:card" content="summary_large_image">' public/index.html || fail "the page has no twitter:card"
[ -s "public/${card#__SITE_URL__}" ] || fail "missing the preview card public/${card#__SITE_URL__}"
echo "verify: ok, the page and $(echo "$refs" | wc -l | tr -d ' ') local files"
"""


class _Refs(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.refs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if name in ("src", "href") and value:
                self.refs.append(value)
        a = dict(attrs)
        # A preview card's image is the site's own file at its absolute address.
        if tag == "meta" and {a.get("property"), a.get("name")} & {"og:image", "twitter:image"}:
            content = a.get("content") or ""
            if content.startswith(SITE_URL):
                self.refs.append(content.removeprefix(SITE_URL))


def is_local(ref: str) -> bool:
    """A file served from the package (not a link elsewhere, an anchor or EmptyOS's own /_system/ path)."""
    return not ref.startswith(("http://", "https://", "mailto:", "#", "/"))


def local_refs(html: str | None = None) -> list[str]:
    """The page's local files, each once, in the page's order."""
    parser = _Refs()
    parser.feed(PAGE.read_text(encoding="utf-8") if html is None else html)
    return list(dict.fromkeys(r for r in parser.refs if is_local(r)))


def source_of(ref: str) -> Path:
    """The repository file a site path is served from."""
    for prefix, folder in SOURCES:
        if ref.startswith(prefix):
            return folder / ref.removeprefix(prefix)
    return SITE / ref


def package(dest: Path) -> None:
    if not dest.is_absolute():
        raise SystemExit("emptyos-package: the directory must be absolute")
    if dest.exists():
        raise SystemExit(f"emptyos-package: {dest} already exists; give a fresh directory")
    files = {ref: source_of(ref) for ref in local_refs()}
    missing = [f"{ref} ({path.relative_to(ROOT)})" for ref, path in files.items() if not path.is_file()]
    if missing:
        raise SystemExit("emptyos-package: the page references missing files: " + ", ".join(missing))
    public = dest / "public"
    public.mkdir(parents=True)
    shutil.copyfile(PAGE, public / "index.html")
    for ref, path in files.items():
        (public / ref).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, public / ref)
    shutil.copyfile(SITE / "icon.svg", dest / "icon.svg")
    (dest / "thing.yaml").write_text(THING_YAML, encoding="utf-8")
    try:
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        revision = "unknown"
    (dest / "README.md").write_text(
        "# Gusset\n\nGusset's website as a static EmptyOS Thing, built by `./emptyos-package` from github.com/frk2/gusset "
        f"revision {revision}. The page's source is `website/` there, and its images are the README's "
        "(`docs/images/`). A pull request merged into main deploys it through emptyos-deploy. `./verify` checks "
        "the page and its files.\n",
        encoding="utf-8",
    )
    verify = dest / "verify"
    verify.write_text(VERIFY.replace("__SITE_URL__", SITE_URL), encoding="utf-8")
    verify.chmod(0o755)
    # On stderr: the deploy contract keeps stdout for the caller.
    subprocess.run([str(verify)], check=True, stdout=sys.stderr, env={**os.environ, "LC_ALL": "C"})


def png_size(path: Path) -> tuple[int, int]:
    """A PNG's width and height, from its header."""
    head = path.read_bytes()[:24]
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} is not a PNG")
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


def card() -> None:
    """Render the social preview card with headless Chrome (google-chrome or chromium on PATH)."""
    browser = next((b for b in ("google-chrome", "chromium", "chromium-browser") if shutil.which(b)), None)
    if browser is None:
        raise SystemExit("website card: needs google-chrome or chromium on PATH")
    width, height = CARD_SIZE
    subprocess.run([browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--window-size={width},{height}",
                    f"--screenshot={CARD}", CARD_SOURCE.as_uri()], check=True, capture_output=True)
    if png_size(CARD) != CARD_SIZE:
        raise SystemExit(f"website card: {CARD} is {png_size(CARD)}, not {CARD_SIZE}")
    print(f"website card: wrote {CARD.relative_to(ROOT)}")


def main(argv: list[str]) -> None:
    if len(argv) == 1 and argv[0] == "card":
        card()
    elif len(argv) == 2 and argv[0] == "package":
        package(Path(argv[1]))
    else:
        raise SystemExit("usage: scripts/website.py package <fresh-absolute-directory> | card")


if __name__ == "__main__":
    main(sys.argv[1:])
