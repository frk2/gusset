"""Images of the parts in the Components panel's results (catalog/images.py, thumbnail.py): a local catalog's
``image`` field, the one guarded image download (the catalog's hosts only, robots.txt, GussetBot, size-capped, a
real image, never McMaster), a browser-mode agentic catalog's images on a local stand-in site (the mock CLI), and the
kernel's render of a built-in entry. Nothing here reaches McMaster or any site but the local stand-ins."""

from __future__ import annotations

import struct

import pytest

from gusset.catalog import agentic, images, sources
from gusset.catalog.browser_server import SiteRules
from tests.conftest import read_log
from tests.fixtures.standin_site import PART_IMAGE

SHOP = "https://shop.example.test"
UA = "GussetBot/test (+https://github.com/frk2/gusset)"


@pytest.fixture(autouse=True)
def _fresh():
    agentic.clear_cache()
    images.forget_all()
    yield
    agentic.clear_cache()
    images.forget_all()


# ---------------------------------------------------------------------- the schema
def test_local_catalog_part_image_is_a_file_next_to_the_catalog_or_an_https_url():
    cat = sources.save("drawer", {"name": "Drawer", "kind": "local", "part": [
        {"title": "Skate bearing", "component": "deep_groove", "size": "608", "keywords": ["bearing"],
         "image": "photos/608.png"},
        {"title": "Sleeve bearing", "url": "https://example.com/sleeve", "keywords": ["bearing"],
         "image": "https://example.com/sleeve.jpg"},
        {"title": "Plain bearing", "url": "https://example.com/plain", "keywords": ["bearing"]}]})
    hits = {h["title"]: h for h in sources.search_local(cat, "bearing")}
    assert hits["Skate bearing"]["image"] == str(cat.path.parent / "photos" / "608.png")
    assert hits["Sleeve bearing"]["image"] == "https://example.com/sleeve.jpg"
    assert "image" not in hits["Plain bearing"]
    assert "image (optional" in sources.SCHEMA


@pytest.mark.parametrize("image, msg", [
    ("http://example.com/a.png", "an image URL is https"),
    ("ftp://example.com/a.png", "an image URL is https"),
    ("photo.bmp", "PNG, JPEG, GIF or WebP file"),
    (42, "file path or an https URL"),
    ("https://www.mcmaster.com/img/91290A115.png", "McMaster-Carr's images are never fetched"),
])
def test_bad_part_images_are_refused(image, msg):
    with pytest.raises(sources.CatalogSourceError, match=msg):
        sources.save("drawer", {"name": "Drawer", "kind": "local", "part": [
            {"title": "x", "url": "https://example.com/x", "image": image}]})


def test_agentic_hit_image_keeps_to_the_catalog_site():
    shop = sources.save("shop", {"name": "Shop", "kind": "agentic", "prompt": "find {query}", "hosts": ["shop.example.test"],
                                 "start_url": SHOP + "/{query}/"})
    raw = {"title": "Sleeve", "url": SHOP + "/12345A678/"}
    assert sources.finish_agentic_hit(shop, raw | {"image": SHOP + "/img/a.png"}, 0)["image"] == SHOP + "/img/a.png"
    assert "image" not in sources.finish_agentic_hit(shop, raw | {"image": "https://elsewhere.example/a.png"}, 0)
    mc = sources.save("mcweb", {"name": "McMaster by web search", "kind": "agentic", "vendor": "mcmaster",
                                "prompt": "Find {query}", "search": "web"})  # McMaster: never an image, even its own
    hit = sources.finish_agentic_hit(mc, {"title": "Ball bearing", "part_number": "2349K744",
                                          "image": "https://www.mcmaster.com/img/2349K744.png"}, 0)
    assert hit is not None and "image" not in hit
    assert not agentic.images_allowed(mc) and not agentic.images_allowed(
        sources.save("mcweb", {"search": "browser", "start_url": "https://www.mcmaster.com/{query}/"}))
    assert agentic.images_allowed(shop)
    assert not agentic.images_allowed(sources.save("shop", {"search": "web"}))


# ---------------------------------------------------------------------- the guarded download
def test_fetch_takes_a_real_image_from_the_catalog_site_as_gussetbot(standin_shop):
    data, kind = images.fetch(SHOP + "/img/12345A678.png", ["shop.example.test"], UA, 768 * 1024)
    assert (data, kind) == (PART_IMAGE, "png")
    assert standin_shop.agents["/img/12345A678.png"] == UA


@pytest.mark.parametrize("path, msg", [
    ("/img/big.png", "larger than|the most Gusset takes"),
    ("/img/fake.png", "not a PNG, JPEG, GIF or WebP image"),
    ("/img/away.png", "images come only from the catalog's site"),
    ("/img/missing.png", "HTTP 404|not a PNG"),
])
def test_fetch_refuses_oversized_fake_and_off_site_images(standin_shop, path, msg):
    with pytest.raises(images.ImageError, match=msg):
        images.fetch(SHOP + path, ["shop.example.test"], UA, 768 * 1024)


def test_fetch_never_leaves_the_site_and_keeps_to_robots(standin_shop, standin_mcmaster):
    before = list(standin_shop.requests)
    with pytest.raises(images.ImageError, match="only from the catalog's site"):
        images.fetch("https://elsewhere.example/photo.png", ["shop.example.test"], UA, 768 * 1024)
    with pytest.raises(images.ImageError, match="robots.txt does not allow"):
        images.fetch(SHOP + "/orders/photo.png", ["shop.example.test"], UA, 768 * 1024, allowed=SiteRules(UA).allowed)
    assert [p for p in standin_shop.requests if p not in before] == ["/robots.txt"]  # never the photo itself
    with pytest.raises(images.ImageError, match="McMaster-Carr's images are never fetched"):
        images.fetch("https://www.mcmaster.com/img/12345A678.png", ["mcmaster.com"], UA, 768 * 1024)
    assert standin_mcmaster.requests == []  # not even its stand-in


def test_fetch_reaches_only_the_loopback_without_network(monkeypatch):
    monkeypatch.delenv("GUSSET_BROWSER_REWRITE", raising=False)
    monkeypatch.setenv("GUSSET_NO_NETWORK", "1")
    with pytest.raises(images.ImageError, match="network access is off"):
        images.fetch(SHOP + "/img/12345A678.png", ["shop.example.test"], UA, 768 * 1024)


def test_sniff_and_memory():
    assert images.sniff(PART_IMAGE) == "png" and images.sniff(b"\xff\xd8\xff\xe0....") == "jpg"
    assert images.sniff(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "webp" and images.sniff(b"<html>") is None
    images.remember("k", b"x")
    assert images.recall("k") == b"x"
    for i in range(images.MEMORY_LIMIT):
        images.remember(f"n{i}", b"y")
    assert images.recall("k") is None  # the oldest goes first


# ---------------------------------------------------------------------- an agentic catalog's images
def _shop() -> sources.Catalog:
    return sources.save("shop", {"name": "Stand-in shop", "kind": "agentic", "prompt": "Find {query}",
                                 "hosts": ["shop.example.test"], "start_url": SHOP + "/{query}/",
                                 "settle_s": 0.2, "page_timeout_s": 20})


def test_browser_catalog_reports_the_parts_images_fetched_once_into_memory(fake_cli, standin_shop):
    out = agentic.AgenticSearch(_shop(), "sleeve bearing").run()
    hit = out["results"][0]
    assert (hit["part_number"], hit["url"]) == ("12345A678", SHOP + "/12345A678/")
    assert hit["image"] == SHOP + "/img/12345A678.png"
    assert images.recall(hit["image"]) == PART_IMAGE  # in memory, never on disk
    assert standin_shop.agents["/img/12345A678.png"].startswith("GussetBot/")
    assert sum(1 for p in standin_shop.requests if p == "/img/12345A678.png") == 2  # the page's render, the fetch
    argv = read_log(fake_cli)[-1]["argv"]
    assert "the URL of its picture" in argv[argv.index("--append-system-prompt") + 1]


def test_browser_mode_mcmaster_gets_no_images(fake_cli, standin_mcmaster):
    cat = sources.save("mcweb", {"name": "McMaster's site", "kind": "agentic", "vendor": "mcmaster", "prompt": "Find {query}",
                                 "start_url": "https://www.mcmaster.com/{query}/", "settle_s": 0.2, "page_timeout_s": 20})
    out = agentic.AgenticSearch(cat, "sleeve bearing").run()
    assert out["results"] and all("image" not in h for h in out["results"])
    assert images.recall("https://www.mcmaster.com/img/12345A678.png") is None
    argv = read_log(fake_cli)[-1]["argv"]
    assert "picture" not in argv[argv.index("--append-system-prompt") + 1]  # never asked for one


# ---------------------------------------------------------------------- built-in renders
def test_builtin_entry_renders_in_the_kernel_and_is_cached_per_model(kernel, tmp_path):
    path = images.thumbnail_path("deep_groove/608", {"seal": "2RS"})
    assert path.parent == images.cache_dir() / "thumbnails"
    assert path == images.thumbnail_path("deep_groove/608", {"seal": "2RS"})
    assert path != images.thumbnail_path("deep_groove/608", {"seal": "open"})  # Gusset's bearings draw their seals
    assert images.thumbnail_path("shcs/M4-0.7", {"length": 12}) != images.thumbnail_path("shcs/M4-0.7", {"length": 20})
    info = kernel.catalog_thumbnail("deep_groove/608", {"seal": "2RS"}, path)
    data = path.read_bytes()
    assert images.sniff(data) == "png" and struct.unpack(">II", data[16:24]) == (112, 112)
    assert info["px"] == 112 and 0.3 < info["coverage"] < 0.8 and info["triangles"] > 100
    long_rail = kernel.catalog_thumbnail("t_slot/2020", {"length": 1000}, tmp_path / "rail.png")
    assert long_rail["coverage"] > 0.15  # drawn as a stub, not a sliver
