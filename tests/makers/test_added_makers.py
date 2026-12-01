"""Makers the user asks the agent to add (gusset.makers.added): validated, staged in a task, saved for the user
(every project) on Approve, used by DFM and compare_makers like a built-in, removed in Settings; and maker_page,
the agent's read of a maker's public page."""

import http.server
import threading

import pytest

from gusset.makers import added, registry
from gusset.makers.base import MakerError
from gusset.processes import data
from gusset.service import ProjectService, ServiceError
from gusset.tasks import TaskManager, is_mutating

BAY = {
    "name": "Bay Area Laser",
    "homepage": "https://bayarealaser.example/",
    "location": "Oakland, CA, US",
    "ships_to": ["us"],
    "processes": ["sheet_metal"],
    "quote": "upload",
    "upload_url": "https://bayarealaser.example/quote",
    "upload_files": {"sheet_metal": ["step", "dxf"]},
    "lead_time": "5-7 business days",
    "sources": ["https://bayarealaser.example/capabilities"],
    "limits": {"max_blank": [1200, 600]},
    "material": {"5052-H32": {"sheet": [
        {"t": 1.6, "radius": 1.6, "k": 0.42, "flange": 6.0, "bend": True},
        {"t": 3.175, "radius": 3.2, "k": 0.44, "flange": 12.0, "bend": True},
    ]}},
}


@pytest.fixture
def clean_added():
    """Added makers live in the session's scratch maker data folder (the kernel worker reads it too): every test
    starts and ends without any."""
    data.added_path().unlink(missing_ok=True)
    data.clear_caches()
    yield
    data.added_path().unlink(missing_ok=True)
    data.clear_caches()


@pytest.fixture
def service(kernel, demo_project, clean_added):
    s = ProjectService(demo_project, kernel)
    s.regen()
    return s


@pytest.mark.parametrize("change, error", [
    ({"_id": "oshcut"}, "one of Gusset's makers"),
    ({"_id": "Bay Laser"}, "the id is"),
    ({"sources": []}, "sources must list"),
    ({"quote": "live"}, "live quotes are OSH Cut's"),
    ({"homepage": "bayarealaser.example"}, "homepage must be an http(s) URL"),
    ({"processes": ["welding"]}, "processes must name"),
    ({"material": {"unobtainium": {"sheet": [{"t": 1.0}]}}}, "not a Gusset material"),
    ({"material": {}}, "list the sheet stock it cuts"),
    ({"api_url": "https://x.example"}, "unknown keys api_url"),
    ({"kind": "homegrown"}, "an added maker is a vendor"),
    ({"material": {"5052-H32": {"sheet": [{"radius": 1.0}]}}}, "needs t"),
])
def test_validate_refuses_what_a_maker_cannot_be(clean_added, change, error):
    table = {**BAY, **{k: v for k, v in change.items() if k != "_id"}}
    with pytest.raises(MakerError, match=error.replace("(", r"\(").replace(")", r"\)")):
        added.validate(change.get("_id", "baylaser"), table)


def test_validate_normalizes():
    t = added.validate("baylaser", BAY)
    assert t["kind"] == "vendor" and t["ships_to"] == ["US"] and t["added"]
    assert t["material"]["5052-H32"]["sheet"][0]["t"] == 1.6


def test_saved_maker_is_a_maker_with_its_stock(clean_added):
    assert registry.get("baylaser") is None
    added.save({"baylaser": BAY})
    m = registry.get("baylaser")
    assert m is not None and m.origin == "added" and m.strict and m.offers("sheet_metal") and not m.runtime
    d = m.to_dict()
    assert d["origin"] == "added" and d["sources"] == BAY["sources"] and d["data"]["state"] == "added"
    lim = data.sheet_limits("5052-H32", 1.6, maker="baylaser")
    assert lim["gauge"]["radius"] == 1.6 and lim["min_flange"] == 6.0 and lim["max_blank"] == (1200.0, 600.0)
    assert lim["gauges"] == [1.6, 3.175]
    assert "baylaser" in data.material("5052-H32")[1]["makers"]
    # the built-ins keep their own stock
    assert all(r["maker"] != "baylaser" for r in data.sheet_limits("5052-H32", 1.6, maker="oshcut")["gauge_rows"])
    assert added.remove("baylaser") and registry.get("baylaser") is None
    assert data.sheet_limits("5052-H32", 1.6, maker="baylaser")["gauge"] is None


def test_a_part_builds_at_an_added_maker(service):
    added.save({"baylaser": BAY})
    rows = {r["maker"]: r for r in service.compare_makers("bracket")["makers"]}
    assert rows["baylaser"]["verdict"] in ("ok", "check") and rows["baylaser"]["dfm"]["errors"] == 0, rows["baylaser"]
    out = service.set_maker("bracket", "baylaser")
    assert out["changed"] and service.results["bracket"]["ok"]
    assert service.results["bracket"]["provenance"]["maker"] == "baylaser"
    # removed in Settings: the part no longer builds until it names another maker
    gone = service.remove_added_maker("baylaser")
    assert gone["removed"] and gone["parts"] == ["bracket"] and not service.results["bracket"]["ok"]


def test_add_maker_in_a_task_is_saved_for_the_user_on_approve(service):
    assert is_mutating("add_maker") and not is_mutating("maker_page")
    tasks = TaskManager(service)
    sb = tasks.ensure_open()
    out = sb.add_maker("baylaser", BAY)
    assert "staged in this task" in out["where"] and out["maker"]["name"] == "Bay Area Laser"
    assert registry.get("baylaser") is None and not data.added_path().exists()  # nothing saved yet
    with pytest.raises(ServiceError, match="added in this task"):
        sb.set_maker("bracket", "baylaser")
    report = tasks.propose(title="Add Bay Area Laser", summary="A local laser shop.",
                           changes=[{"part": "project", "what": "Bay Area Laser: sheet 5052"}])
    assert report["files"] == [] and report["makers"][0]["id"] == "baylaser"
    assert report["makers"][0]["materials"] == {"5052-H32": {"sheet": 2}}
    assert report["makers"][0]["row_fields"]["sheet"] == ["bend", "flange", "k", "radius", "t"]
    applied = tasks.apply(report["task"])
    assert applied["makers"] == ["baylaser"] and applied["step"] is None and applied["files"] == []
    assert registry.get("baylaser").origin == "added" and "baylaser" in added.added()
    assert not (tasks.sandbox_root(report["task"])).exists()


def test_rejected_task_saves_no_maker(service):
    tasks = TaskManager(service)
    tasks.ensure_open().add_maker("baylaser", BAY)
    tid = tasks.propose(title="Add Bay Area Laser")["task"]
    tasks.reject(tid)
    assert registry.get("baylaser") is None and not data.added_path().exists()


def test_task_with_only_a_staged_maker_is_proposed_at_turn_end(service):
    tasks = TaskManager(service)
    tasks.turn_active = True
    tasks.ensure_open().add_maker("baylaser", BAY)
    task = tasks.end_turn()
    assert task["status"] == "proposed" and task["revisions"][-1]["makers"][0]["id"] == "baylaser"


def test_add_maker_without_the_app_saves_at_once(service):
    out = service.add_maker("baylaser", BAY)
    assert "saved for the user" in out["where"] and registry.get("baylaser") is not None


# ------------------------------------------------------------------ maker_page

class _Site(http.server.BaseHTTPRequestHandler):
    PAGES = {
        "/robots.txt": "User-agent: *\nDisallow: /private\n",
        "/capabilities": "<html><head><title>Capabilities</title><style>p{}</style></head><body><h1>Laser cutting"
                         "</h1><p>Aluminum 5052: 0.063&quot; and 0.125&quot;</p><table><tr><td>Max sheet</td><td>"
                         "48 x 24 in</td></tr></table><script>track()</script><a href='/quote'>Get a quote</a>"
                         "</body></html>",
    }

    def do_GET(self):  # noqa: N802
        body = self.PAGES.get(self.path)
        self.send_response(200 if body else 404)
        self.end_headers()
        if body:
            self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_maker_page_reads_text_and_links(site):
    out = added.read_page(f"{site}/capabilities")
    assert out["title"] == "Capabilities"
    assert "Aluminum 5052: 0.063\" and 0.125\"" in out["text"] and "Max sheet | 48 x 24 in" in out["text"]
    assert "track()" not in out["text"] and "p{}" not in out["text"]
    assert {"text": "Get a quote", "url": f"{site}/quote"} in out["links"]


def test_maker_page_honours_robots_and_refuses_vendors(site):
    with pytest.raises(MakerError, match="robots.txt"):
        added.read_page(f"{site}/private/prices")
    with pytest.raises(MakerError, match="vendor's site"):
        added.read_page("https://www.mcmaster.com/91290A115/")
    with pytest.raises(MakerError, match="http"):
        added.read_page("file:///etc/passwd")
    with pytest.raises(MakerError, match="network access is off"):
        added.read_page("https://bayarealaser.example/capabilities")  # GUSSET_NO_NETWORK in tests
