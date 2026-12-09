"""Catalogs (catalog/sources.py, agentic.py, browser_server.py, robots.py): Gusset's built-in ones, the user's own
in their config folder (added and customized by the agent's tools), offline search, an agentic catalog's search
agent (the mock CLI) with its background browser on a local stand-in site, and McMaster-Carr's vendor catalog (its
own search through mcmaster-cli, the stand-in client here). Nothing here reaches McMaster."""

from __future__ import annotations

import json
import tomllib

import pytest

from gusset.catalog import agentic, sources, vendor_search
from gusset.catalog.robots import Robots
from tests.conftest import read_log


@pytest.fixture(autouse=True)
def _fresh_cache():
    agentic.clear_cache()
    vendor_search.clear_cache()
    yield
    agentic.clear_cache()
    vendor_search.clear_cache()


def test_builtin_catalogs_in_order():
    cats = sources.catalogs()
    assert [c.id for c in cats] == ["builtin", "library", "mcmaster"]
    assert [c.kind for c in cats] == ["builtin", "library", "vendor"]
    assert cats[0].name == "bd_warehouse" and all(c.source == "built-in" and c.enabled for c in cats)
    mc = cats[2]
    assert mc.vendor == "mcmaster" and mc.hosts() == ["mcmaster.com"] and mc.on_enter
    assert mc.setting("results") == 8 and mc.setting("cache_minutes") == 10
    assert "when the user presses Enter" in mc.summary()["runs"]


def test_user_catalog_lives_in_the_user_folder_and_is_merged_and_removed():
    path = sources.user_dir() / "shop_bin.toml"
    cat = sources.save("shop_bin", {"name": "Shop bin", "kind": "local", "vendor": "mcmaster", "part": [
        {"title": "608-2RS from the drawer", "part_number": "2349K744", "keywords": ["skate", "bearing"],
         "component": "deep_groove", "size": "608", "choices": {"seal": "2RS"}},
        {"title": "Bronze bushing, 8 mm", "url": "https://www.mcmaster.com/6391K123/", "part_number": "6391K123"},
    ]})
    assert cat.path == path and path.is_file() and cat.source == "user" and len(cat.parts) == 2
    doc = tomllib.loads(path.read_text(encoding="utf-8"))
    assert doc["name"] == "Shop bin" and doc["part"][0]["choices"] == {"seal": "2RS"}
    # a second save merges into the user's file; replace starts over
    assert sources.save("shop_bin", {"order": 5}).order == 5
    assert sources.get("shop_bin").name == "Shop bin" and [c.id for c in sources.catalogs()][0] == "shop_bin"
    with pytest.raises(sources.CatalogSourceError, match="kind must be one of"):
        sources.save("shop_bin", {"order": 5}, replace=True)
    assert sources.remove("shop_bin") == {"removed": "shop_bin", "now": "gone"} and not path.exists()


def test_user_changes_to_a_builtin_catalog_stay_apart_from_gusset_files():
    shipped = (sources.DATA / "mcmaster.toml").read_text(encoding="utf-8")
    sources.save("mcmaster", {"enabled": False})
    assert (sources.user_dir() / "mcmaster.toml").read_text(encoding="utf-8").count("=") == 1  # only the change
    assert "mcmaster" not in [c.id for c in sources.catalogs(include_disabled=False)]
    assert sources.get("mcmaster").source == "built-in + user"
    sources.save("mcmaster", {"enabled": True, "results": 5})
    mc = sources.get("mcmaster")
    assert mc.enabled and mc.setting("results") == 5 and mc.definition["vendor"] == "mcmaster"  # the rest is Gusset's
    with pytest.raises(sources.CatalogSourceError, match="unknown field"):
        sources.save("mcmaster", {"model": "haiku"})  # no agent searches it
    with pytest.raises(sources.CatalogSourceError, match="keeps its kind"):
        sources.save("mcmaster", {"kind": "local"})
    with pytest.raises(sources.CatalogSourceError, match="results is at most"):
        sources.save("mcmaster", {"results": 500})
    assert sources.remove("mcmaster")["now"].startswith("the built-in catalog")
    assert (sources.DATA / "mcmaster.toml").read_text(encoding="utf-8") == shipped


@pytest.mark.parametrize("cid,doc,msg", [
    ("Bad-Id", {"name": "x", "kind": "local"}, "invalid catalog id"),
    ("x", {"name": "x", "kind": "builtin"}, "kind must be one of local, agentic"),
    ("x", {"name": "x", "kind": "agentic", "hosts": ["example.com"], "start_url": "https://example.com/{query}"},
     "needs a prompt"),
    ("x", {"name": "x", "kind": "agentic", "prompt": "p", "start_url": "https://example.com/{query}"}, "needs hosts"),
    ("x", {"name": "x", "kind": "agentic", "prompt": "p", "hosts": ["example.com"]}, "needs a start_url"),
    ("x", {"name": "x", "kind": "agentic", "prompt": "p", "hosts": ["example.com"], "search": "ftp"}, "search is"),
    ("x", {"name": "x", "kind": "local", "part": [{"title": "t"}]}, "needs a component, a step file or a url"),
    ("x", {"name": "x", "kind": "local", "part": [{"title": "t", "component": "no_such/thing"}]}, "part 1"),
    ("x", {"name": "x", "kind": "local", "colour": "red"}, "unknown field"),
    ("x", {"name": "x", "kind": "local", "vendor": "acme"}, "unknown vendor"),
    ("x", {"name": "x", "kind": "vendor"}, "names a registered vendor with a search"),
    ("x", {"name": "x", "kind": "vendor", "vendor": "mcmaster", "results": 0}, "positive"),
])
def test_bad_catalogs_are_refused(cid, doc, msg):
    with pytest.raises(sources.CatalogSourceError, match=msg):
        sources.save(cid, doc)
    assert not (sources.user_dir() / f"{cid}.toml").exists()


def test_a_broken_user_file_never_hides_a_catalog(tmp_path):
    sources.user_dir().mkdir(parents=True, exist_ok=True)
    (sources.user_dir() / "mcmaster.toml").write_text("results = [", encoding="utf-8")
    (sources.user_dir() / "mine.toml").write_text('name = "Mine"\nkind = "local"\nwhat = 1\n', encoding="utf-8")
    cats = {c.id: c for c in sources.catalogs()}
    assert cats["mcmaster"].enabled and "_user_error" in cats["mcmaster"].definition
    assert cats["mine"].error and "unknown field" in cats["mine"].error and not cats["mine"].enabled


def test_offline_search_and_how_each_hit_drops_in(tmp_path, step_files):
    step = tmp_path / "bracket.step"
    step.write_bytes(step_files["bushing_mm"].read_bytes())
    cat = sources.save("bin", {"name": "Bin", "kind": "local", "part": [
        {"title": "Skate bearing 608-2RS", "component": "deep_groove", "size": "608", "keywords": ["bearing"]},
        {"title": "Angle bracket", "step": str(step), "part_number": "AB-1", "url": "https://example.com/ab-1"},
        {"title": "Mystery bearing", "url": "https://example.com/m"},
    ]})
    hits = sources.search_local(cat, "bearing")
    assert [h["title"] for h in hits] == ["Skate bearing 608-2RS", "Mystery bearing"]
    assert hits[0]["drop"] == {"entry": "deep_groove", "size": "608", "choices": {}} and "drop" not in hits[1]
    assert hits[1]["url"] == "https://example.com/m"  # opened, not dropped in
    bracket = sources.search_local(cat, "AB-1")[0]
    assert bracket["drop"] == {"step": str(step)} and bracket["url"] == "https://example.com/ab-1"
    assert sources.search_local(cat, "") == []
    built = sources.search_offline(sources.get("builtin"), "608 2RS")
    assert built[0]["catalog"] == "builtin" and built[0]["drop"]["entry"] == built[0]["id"]


def _mcmaster_web(**more) -> sources.Catalog:
    """A user's agentic catalog of McMaster's site (Gusset's own McMaster catalog is its vendor search): a web
    search of the site, or with ``search="browser"`` the background browser on the local stand-in."""
    return sources.save("mcweb", {"name": "McMaster by web search", "kind": "agentic", "vendor": "mcmaster",
                                  "prompt": "Find {query}", "search": "web",
                                  "start_url": "https://www.mcmaster.com/{query}/", **more})


def test_agentic_hits_keep_to_the_catalog_site():
    mc = _mcmaster_web()
    assert mc.hosts() == ["mcmaster.com"]  # the vendor's
    hit = sources.finish_agentic_hit(mc, {"title": "Ball bearing", "part_number": "2349k744"}, 0)
    assert hit["part_number"] == "2349K744" and hit["url"] == "https://www.mcmaster.com/2349K744/"
    assert hit["drop"] == {"vendor_cad": "mcmaster", "part_number": "2349K744"}  # McMaster's STEP download
    assert sources.finish_agentic_hit(mc, {"title": "x", "url": "https://example.com/2349K744/"}, 0) is None
    assert sources.finish_agentic_hit(mc, {"title": "", "part_number": "2349K744"}, 0) is None


def test_vendor_catalog_search_rows_families_and_the_cache(mcmaster_standin):
    from tests.fixtures import mcmaster_standin as standin

    mc = sources.get("mcmaster")
    progress = []
    out = vendor_search.VendorSearch(mc, "Flanged  Bushing", progress.append).run()
    assert [h["part_number"] for h in out["results"]] == ["12345A678", "12345A679"] and out["total"] == 2
    hit = out["results"][0]
    assert hit["title"] == "Flanged Sleeve Bearings" and hit["price"] == "$4.10 per pack of 2"
    assert hit["url"] == "https://www.mcmaster.com/12345A678/" and hit["vendor"] == "mcmaster"
    assert hit["drop"] == {"vendor_cad": "mcmaster", "part_number": "12345A678"} and "image" not in hit
    assert progress and progress[0].startswith("searching McMaster-Carr")
    again = vendor_search.VendorSearch(mc, "flanged bushing").run()
    assert again["cached"] and len(standin.calls(mcmaster_standin)) == 1  # from memory: no second search
    broad = vendor_search.VendorSearch(mc, "bushing").run()
    assert broad["results"] == [] and [f["title"] for f in broad["families"]][0] == "Sleeve Bearings"
    picked = vendor_search.VendorSearch(mc, "bushing", family="Flanged Sleeve Bearings").run()
    assert picked["picked_family"] == "Flanged Sleeve Bearings" and len(picked["results"]) == 2


def test_vendor_catalog_search_reports_the_vendor_error():
    """Without the stand-in (tests: no network), the search fails with McMaster-Carr's reason, not a traceback."""
    with pytest.raises(vendor_search.VendorSearchError, match="McMaster-Carr"):
        vendor_search.VendorSearch(sources.get("mcmaster"), "bushing").run()


ROBOTS_LIKE_MCMASTER = """
# content may not be used to train AI
User-agent: GPTBot
User-agent: ClaudeBot
Disallow: /

User-agent: *
Allow: /*.js
Disallow: /orders
Disallow: /*/pdf
Disallow: /?
Disallow: /_
Disallow: /%
"""


@pytest.mark.parametrize("url,ok", [
    ("https://www.mcmaster.com/608%20bearing/", True),  # urllib.robotparser reads "/?" as "/" and refuses this
    ("https://www.mcmaster.com/2349K744/", True),
    ("https://www.mcmaster.com/orders/123", False),
    ("https://www.mcmaster.com/?q=1", False),
    ("https://www.mcmaster.com/_next", False),
    ("https://www.mcmaster.com/x/pdf", False),
    ("https://www.mcmaster.com/%E2%80%A6", False),
    ("https://www.mcmaster.com/app.js", True),
])
def test_robots_rules_for_gussetbot(url, ok):
    assert Robots(ROBOTS_LIKE_MCMASTER, "GussetBot").allowed(url) is ok


def test_robots_groups_longest_match_and_end_anchor():
    assert not Robots(ROBOTS_LIKE_MCMASTER, "ClaudeBot").allowed("https://x.test/2349K744/")
    r = Robots("User-agent: *\nDisallow: /a\nAllow: /a/b\nDisallow: /*.pdf$\n", "GussetBot")
    assert r.allowed("https://x.test/a/b/c") and not r.allowed("https://x.test/a/c")
    assert not r.allowed("https://x.test/doc.pdf") and r.allowed("https://x.test/doc.pdf.html")
    assert Robots("User-agent: gussetbot\nDisallow: /private\n\nUser-agent: *\nDisallow: /\n", "GussetBot").allowed(
        "https://x.test/public")


def _browser_catalog() -> sources.Catalog:
    """McMaster's site searched with the background browser (the stand-in site serves its pages)."""
    return _mcmaster_web(search="browser", settle_s=0.2, page_timeout_s=20)


def test_agentic_browser_search_on_the_standin(fake_cli, standin_mcmaster):
    progress = []
    out = agentic.AgenticSearch(_browser_catalog(), "sleeve bearing", progress.append).run()
    assert [(h["part_number"], h["url"]) for h in out["results"]] == [("12345A678", "https://www.mcmaster.com/12345A678/")]
    assert out["results"][0]["vendor"] == "mcmaster"
    assert out["opened"] == ["https://www.mcmaster.com/sleeve%20bearing/"]
    assert any(p.startswith("reading https://www.mcmaster.com/") for p in progress)
    run = read_log(fake_cli)[-1]
    assert run["catalog"] and not run["anthropic_api_key_in_env"]
    assert run["tools"] == ["open_page", "page_text", "report_results"]
    argv = run["argv"]
    assert argv[argv.index("--tools") + 1] == "" and "mcp__catalog_browser" in argv and "--no-session-persistence" in argv
    assert "GussetBot" not in json.dumps(argv)  # the user agent goes to the browser, not the CLI
    paths = [p for p in standin_mcmaster.requests]
    assert "/robots.txt" in paths and any(p.startswith("/sleeve") for p in paths)
    # the same search again comes from memory: no agent turn
    again = agentic.AgenticSearch(sources.get("mcweb"), "Sleeve  Bearing").run()
    assert again["cached"] and len(read_log(fake_cli)) == 1


def test_agentic_browser_refuses_robots_and_reads_an_empty_page_at_once(fake_cli, standin_mcmaster, monkeypatch):
    cat = _browser_catalog()
    monkeypatch.setenv("FAKE_CLAUDE_CATALOG", "orders")
    out = agentic.AgenticSearch(cat, "orders").run()
    assert out["results"] == [] and "robots.txt does not allow" in out["problems"][0]
    assert not any(p.startswith("/orders") for p in standin_mcmaster.requests)
    monkeypatch.setenv("FAKE_CLAUDE_CATALOG", "blank")
    out = agentic.AgenticSearch(cat, "blank").run()
    assert out["results"] == [] and "empty page" in out["problems"][0] and out["seconds"] < 30


def test_agentic_web_search_reports_only_the_site(fake_cli):
    out = agentic.AgenticSearch(_mcmaster_web(), "sleeve bearing").run()
    assert [h["url"] for h in out["results"]] == ["https://www.mcmaster.com/12345A678/"]
    argv = read_log(fake_cli)[-1]["argv"]
    assert argv[argv.index("--tools") + 1] == "WebSearch"
    assert argv[argv.index("--allowedTools") + 1:argv.index("--allowedTools") + 3] == [
        "WebSearch", "mcp__catalog_browser__report_results"]
    system = argv[argv.index("--append-system-prompt") + 1]
    assert "never open the catalog's own pages" in system and "https://www.mcmaster.com/<part number>/" in system


def test_service_catalog_tools(plate_project, kernel, fake_cli, step_files, mcmaster_standin):
    from gusset.service import ProjectService, ServiceError

    service = ProjectService(plate_project, kernel)
    listed = service.catalogs()
    assert [c["id"] for c in listed["catalogs"]] == ["builtin", "library", "mcmaster"] and "kind" in listed["schema"]
    one = service.catalogs("mcmaster")
    assert one["definition"]["vendor"] == "mcmaster" and one["builtin_definition"]["kind"] == "vendor"
    saved = service.catalog_save("bin", {"name": "Bin", "kind": "local", "part": [
        {"title": "Skate bearing", "component": "deep_groove", "size": "608", "keywords": ["skate"]}]})
    assert saved["saved"].endswith("bin.toml") and saved["parts"] == 1
    found = service.catalog_search("skate bearing")
    rows = {r["catalog"]: r for r in found["catalogs"]}
    assert rows["bin"]["results"][0]["title"] == "Skate bearing" and "run" in rows["mcmaster"]
    one = service.catalog_search("flanged bushing", catalog="mcmaster")
    assert one["results"][0]["part_number"] == "12345A678" and "vendor_fetch_cad" in one["next"]
    with pytest.raises(ServiceError, match="no catalog"):
        service.catalog_search("x", catalog="nope")
    with pytest.raises(ServiceError, match="unknown field"):
        service.catalog_save("bin", {"colour": "red"})
    assert service.catalog_remove("bin")["removed"] == "bin"
    assert not (plate_project / "catalogs").exists()  # the user's, never the project's
