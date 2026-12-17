"""Run Linux PR probes in one pytest process, replacing it only if a probe gets stuck or crashes.

A Python timer in pytest can't interrupt OCCT holding the GIL. The parent watches setup through teardown,
collects diagnostics out of process and resumes at the next node. Only this worker gets a new process group.
"""

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

LIMIT = 45  # seconds per probe, including fixtures


def _tail(path: Path) -> bytes:
    try:
        if not path.is_file():
            return b""
        with path.open("rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 16384))
            return f.read()
    except OSError:
        return b""


def _is_xvfb(display: str) -> bool:
    """Never take a picture of a user's desktop."""
    match = re.fullmatch(r":(\d+)(?:\.\d+)?", display)
    if not match:
        return False
    try:
        pid = int(Path(f"/tmp/.X{match[1]}-lock").read_text())
        return Path(f"/proc/{pid}/comm").read_text().strip() == "Xvfb"
    except (OSError, ValueError):
        return False


def _diagnose(pid: int, log: Path, stack: Path, dest: Path, env: dict[str, str]) -> None:
    """Best effort, with bounded external calls even when GL or the display has stopped responding."""
    def collect(command: list[str], output: str) -> None:
        with (dest / output).open("wb") as f:
            try:
                subprocess.run(command, env=dict(env, DEBUGINFOD_URLS=""), stdout=f, stderr=subprocess.STDOUT,
                               timeout=5, check=True)
            except (OSError, subprocess.SubprocessError) as e:
                f.write(str(e).encode())

    os.killpg(pid, signal.SIGSTOP)
    # Pytest (including capfd) redirects the worker's fds to unlinked temporary files.
    paths = [log, *(Path(f"/proc/{pid}/fd/{fd}") for fd in (1, 2))]
    (dest / "output.log").write_bytes(b"\n".join(map(_tail, paths)))
    if stack.is_file():
        shutil.copyfile(stack, dest / "python.log")
    if _is_xvfb(env.get("DISPLAY", "")):
        collect([sys.executable, "-c", "import os,sys; from PIL import ImageGrab; "
                 "ImageGrab.grab(xdisplay=os.environ['DISPLAY']).save(sys.argv[1])", str(dest / "screen.png")],
                "screen.log")
    collect(["eu-stack", "-p", str(pid)] if shutil.which("eu-stack") else
            ["gdb", "-nx", "-batch", "-p", str(pid), "-ex", "thread apply all bt"], "native.log")


def _case(node: str) -> ET.Element:
    address, bracket, params = node.partition("[")
    path, *classes, name = address.split("::")
    module = path.removesuffix(".py").replace("/", ".")
    return ET.Element("testcase", classname=".".join([module, *classes]), name=name + bracket + params)


def _watch(proc: subprocess.Popen, events: Path, log: Path, env: dict[str, str]) -> tuple[ET.Element | None, list[str]]:
    """Keep just enough information to recover the partial JUnit suite if pytest cannot write it."""
    suite = ET.Element("testsuite", name="interrupted")
    limit = LIMIT
    nodes = []
    active = None
    started = time.monotonic()
    with events.open("rb") as stream:
        while True:
            try:
                proc.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                pass
            while line := stream.readline():
                if not line.endswith(b"\n"):
                    stream.seek(-len(line), 1)
                    break
                event = json.loads(line)
                if "nodes" in event:
                    nodes = event["nodes"]
                elif "start" in event:
                    started = event["time"]
                    limit = event["limit"]
                    active = event["start"]
                    case = _case(active)
                    suite.append(case)
                elif "finish" in event:
                    duration = event["finish"] - started
                    case.set("time", f"{duration:.3f}")
                    if duration >= 10:
                        print(f"slow: {active} ({duration:.1f}s)", flush=True)
                    active = None
                    started = time.monotonic()
                elif active:
                    tag = "failure" if event["outcome"] == "failed" else "skipped"
                    message = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", event["message"])
                    ET.SubElement(case, tag, message=message)
            elapsed = time.monotonic() - started
            if proc.returncode is not None or elapsed >= (limit if active else LIMIT):
                break

    if proc.returncode is not None and active is None:
        return None, []
    reason = f"worker exited {proc.returncode}" if proc.returncode is not None else f"timed out after {elapsed:.1f}s"
    dest = Path(tempfile.mkdtemp(dir=log.parent, prefix="stall-"))
    node = active or "pytest session"
    text = f"{node} {reason} (see {dest})"
    print(text, flush=True)
    (dest / "reason.txt").write_text(text)
    if proc.returncode is None:
        try:
            _diagnose(proc.pid, log, events.with_suffix(".stack"), dest, env)
        except (OSError, ValueError) as e:
            print(f"could not collect diagnostics: {e}", flush=True)
    if not active:
        case = ET.SubElement(suite, "testcase", classname="pytest", name="session")
        ET.SubElement(case, "error", message=text)
        return suite, []
    case.set("time", f"{elapsed:.3f}")
    ET.SubElement(case, "error", message=text)
    return suite, nodes[nodes.index(active) + 1:]


def _terminate(signum, frame):
    # The worker has a separate session, so cancellation of the runner's
    # process group must unwind through the worker cleanup below.
    raise SystemExit(128 + signum)


def run_probes(args: list[str], targets: list[str], root: Path, env: dict[str, str], xml: Path, log: Path,
               limit: float = LIMIT) -> int:
    """Run all selected probes once. On a normal run leave pytest's own JUnit file untouched."""
    results = ET.Element("testsuites")
    with tempfile.TemporaryDirectory() as tmp, log.open("wb") as output:
        events = Path(tmp) / "events"
        env = dict(env, GUSSET_PROBE_EVENTS=str(events), GUSSET_PROBE_LIMIT=str(limit),
                   GUSSET_PROBE_SUPERVISOR=str(os.getpid()), PYTHONUNBUFFERED="1")
        while targets:
            events.write_bytes(b"")
            events.with_suffix(".stack").write_bytes(b"")
            xml.unlink(missing_ok=True)
            cmd = [sys.executable, "-m", "pytest", f"--rootdir={root}", "-p", "gusset.verify.probe_events", *args, f"--junitxml={xml}", *targets]
            proc = subprocess.Popen(cmd, cwd=root, env=env, start_new_session=True, stdout=output, stderr=subprocess.STDOUT)
            previous = signal.signal(signal.SIGTERM, _terminate)
            try:
                suite, targets = _watch(proc, events, log, env)
            finally:
                signal.signal(signal.SIGTERM, previous)
                if proc.returncode is None or proc.returncode < 0:
                    # A crashing worker can leave kernel and WebEngine children behind too.
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
                if proc.returncode is None:
                    proc.wait(timeout=5)
            if suite is None:
                if not len(results):
                    return proc.returncode
                if xml.exists():
                    results.extend(ET.parse(xml).getroot())
                break
            suite.set("tests", str(len(suite)))
            for key, tag in (("errors", "error"), ("failures", "failure"), ("skipped", "skipped")):
                suite.set(key, str(len(suite.findall(f"testcase/{tag}"))))
            results.append(suite)
    ET.ElementTree(results).write(xml, encoding="utf-8")
    return 1


def main() -> int:
    """Branch tests and --failed from scripts/pr_checks.py."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--junitxml", type=Path, required=True)
    parser.add_argument("targets", nargs="+")
    args = parser.parse_args()
    xml = args.junitxml.resolve()
    log = xml.with_suffix(".log")
    rc = run_probes(["-q", "-p", "no:cacheprovider"], args.targets, Path.cwd(), dict(os.environ), xml, log)
    print(log.read_text(encoding="utf-8", errors="replace"))
    return rc


if __name__ == "__main__":
    sys.exit(main())
