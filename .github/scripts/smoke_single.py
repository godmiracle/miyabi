#!/usr/bin/env python3
"""Exercise a single image with synthetic databases and a synthetic media mount."""

import http.cookiejar
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "avdanyu_catalogue"))
from test_server import CatalogueTest  # noqa: E402


def docker(*args, check=True):
    return subprocess.run(["docker", *args], check=check, text=True, capture_output=True, timeout=90)


def request_json(opener, base, path, payload=None):
    body = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(base + path, data=body, headers={"Content-Type": "application/json"})
    with opener.open(request, timeout=10) as response:
        return json.load(response)


def wait_for(predicate, description, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            value = predicate()
            if value:
                return value
        except (OSError, ValueError, urllib.error.URLError):
            pass
        time.sleep(0.5)
    raise RuntimeError(f"timed out waiting for {description}")


def container_port(name):
    output = docker("port", name, "8080/tcp").stdout.strip().splitlines()[0]
    return int(output.rsplit(":", 1)[1])


def start(name, image, data, media, state):
    docker("run", "-d", "--name", name,
           "-p", "127.0.0.1::8080",
           "-e", "MIYABI_ACCESS_PASSWORD=fixture-password",
           "-e", "MIYABI_AVDANYU_MEDIA_DIR=/mnt/media",
           "-e", "AVDANYU_GROUPS=12345",
           "-v", f"{data}:/data:ro", "-v", f"{media}:/mnt/media:ro",
           "-v", f"{state}:/app/data", image)
    return f"http://127.0.0.1:{container_port(name)}"


def signed_in(base):
    cookies = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(cookies))
    config = wait_for(lambda: request_json(opener, base, "/api/auth/config"), "web service")
    if not config.get("enabled") or config.get("authenticated"):
        raise AssertionError("the access gate was not enabled")
    result = request_json(opener, base, "/api/auth/login", {"password": "fixture-password"})
    if not result.get("success"):
        raise AssertionError("fixture login failed")
    return opener, cookies


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main(image):
    root = Path(os.environ["RUNNER_TEMP"]) / "av-atlas-single-smoke"
    data, media, state = (root / name for name in ("data", "media", "state"))
    for directory in (root, data, media, state):
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(0o755)
    CatalogueTest.setUpClass()
    for name in ("avdanyu.db", "avdanyu-index.db", "translations.json"):
        shutil.copyfile(CatalogueTest.data_dir / name, data / name)
        (data / name).chmod(0o644)
    work_dir = media / "ABC-001"
    trailer_dir = work_dir / "trailers"
    trailer_dir.mkdir(parents=True, exist_ok=True)
    work_dir.chmod(0o755)
    trailer_dir.chmod(0o755)
    (work_dir / "ABC-001.strm").write_text("https://media.invalid/example.mp4\n", encoding="utf-8")
    (trailer_dir / "trailer.mp4").write_bytes(b"0123456789")
    for path in (work_dir / "ABC-001.strm", trailer_dir / "trailer.mp4"):
        path.chmod(0o644)

    # The published example needs a writable data mount for manual updates.
    compose_env = {**os.environ, "AVDANYU_DATA_DIR": str(data), "MIYABI_ACCESS_PASSWORD": "fixture-password", "MIYABI_IMAGE_TAG": "single"}
    config = subprocess.run(["docker", "compose", "-f", str(ROOT / "compose.ghcr.yml"), "config", "--format", "json"],
                            env=compose_env, check=True, text=True, capture_output=True, timeout=30)
    services = json.loads(config.stdout)["services"]
    if (list(services) != ["miyabi"] or not services["miyabi"].get("image", "").endswith(":single") or
            not any(v.get("target") == "/data" and not v.get("read_only", False) for v in services["miyabi"]["volumes"]) or
            not any(v.get("target") == "/app/data" for v in services["miyabi"]["volumes"])):
        raise AssertionError("single-container Compose does not have a writable data mount")

    names = ["av-atlas-single-smoke", "av-atlas-single-restart", "av-atlas-single-missing-data"]
    try:
        base = start(names[0], image, data, media, state)
        opener, cookies = signed_in(base)
        page = wait_for(lambda: request_json(opener, base, "/api/avdanyu/works?include_local=0"), "catalogue")
        if page.get("total") != 2:
            raise AssertionError("single container failed to read the fixture databases")
        for endpoint in ("/api/avdanyu/update/month", "/api/avdanyu/update/community"):
            if "running" not in request_json(opener, base, endpoint):
                raise AssertionError("update status is unavailable in read-only browsing mode")
        try:
            request_json(opener, base, "/api/avdanyu/update/month", {"month": "invalid"})
        except urllib.error.HTTPError as error:
            if error.code != 400:
                raise
        else:
            raise AssertionError("invalid month was not rejected")
        docker("exec", names[0], "python", "/app/container_entry.py", "--healthcheck")
        uid_code = (
            "import os; from pathlib import Path\n"
            "for name in os.listdir('/proc'):\n"
            " if name.isdigit():\n"
            "  try:\n"
            "   args=Path('/proc',name,'cmdline').read_bytes().split(b'\\0')\n"
            "   if b'/app/catalogue/server.py' in args:\n"
            "    status=Path('/proc',name,'status').read_text()\n"
            "    uid=next(line for line in status.splitlines() if line.startswith('Uid:')).split()[2]\n"
            "    groups=next(line for line in status.splitlines() if line.startswith('Groups:')).split()[1:]\n"
            "    print(uid, int('12345' in groups)); break\n"
            "  except (OSError,PermissionError): pass\n"
        )
        if docker("exec", names[0], "python", "-c", uid_code).stdout.strip() != "65534 1":
            raise AssertionError("catalogue service UID or supplementary group is incorrect")
        cannot_write = docker("exec", names[0], "python", "-c", "open('/data/should-not-be-created','w')", check=False)
        if cannot_write.returncode == 0:
            raise AssertionError("database mount is writable")

        request_json(opener, base, "/api/avdanyu/local-scan", {})
        wait_for(lambda: (status if (status := request_json(opener, base, "/api/avdanyu/local-status")).get("state") == "ready" else None), "local scan")
        local = request_json(opener, base, "/api/avdanyu/works?only_local=1")
        if local.get("total") != 1 or local["items"][0].get("code") != "ABC-001":
            raise AssertionError("existing local-media mount did not match the catalogue")
        work_id = local["items"][0]["id"]
        files = request_json(opener, base, f"/api/avdanyu/works/{work_id}/files")
        if len(files.get("items", [])) != 1 or len(files.get("trailers", [])) != 1:
            raise AssertionError("local STRM and trailer were not both found")
        media_id, trailer_id = files["items"][0]["id"], files["trailers"][0]["id"]
        if request_json(opener, base, f"/api/avdanyu/local-play/{media_id}/info").get("kind") != "video":
            raise AssertionError("STRM playback information was not available")
        no_redirect = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(cookies), NoRedirect())
        try:
            no_redirect.open(base + f"/api/avdanyu/local-play/{media_id}", timeout=10)
        except urllib.error.HTTPError as response:
            if response.code != 302 or response.headers.get("Location") != "https://media.invalid/example.mp4":
                raise AssertionError("STRM did not preserve its 302 playback redirect") from response
        else:
            raise AssertionError("STRM did not return a redirect")
        request = urllib.request.Request(base + f"/api/avdanyu/local-play/{trailer_id}", headers={"Range": "bytes=2-5"})
        with opener.open(request, timeout=10) as response:
            if response.status != 206 or response.read() != b"2345":
                raise AssertionError("local trailer range playback failed")
        wait_for(lambda: (state / "av-atlas-local-snapshot.json").is_file(), "persistent scan snapshot")

        # An unexpectedly stopped child must take down the container rather than
        # leaving the web process apparently healthy with a dead data service.
        stop_catalogue = (
            "import os,signal; from pathlib import Path\n"
            "for name in os.listdir('/proc'):\n"
            " if name.isdigit():\n"
            "  try:\n"
            "   args=Path('/proc',name,'cmdline').read_bytes().split(b'\\0')\n"
            "   if b'/app/catalogue/server.py' in args:\n"
            "    os.kill(int(name),signal.SIGTERM); break\n"
            "  except (OSError,PermissionError): pass\n"
            "else: raise SystemExit('catalogue process not found')\n"
        )
        docker("exec", names[0], "python", "-c", stop_catalogue)
        if docker("wait", names[0]).stdout.strip() == "0":
            raise AssertionError("container did not report its child failure")

        base = start(names[1], image, data, media, state)
        opener, _ = signed_in(base)
        restored = request_json(opener, base, "/api/avdanyu/local-status")
        if restored.get("state") != "ready" or restored.get("files") != 1:
            raise AssertionError("existing app-data snapshot was not preserved after restart")
        docker("stop", "-t", "30", names[1])
        if docker("inspect", "-f", "{{.State.ExitCode}}", names[1]).stdout.strip() != "0":
            raise AssertionError("container did not stop cleanly")
        missing = root / "missing-data"
        missing.mkdir(exist_ok=True)
        missing.chmod(0o755)
        docker("run", "-d", "--name", names[2], "-v", f"{missing}:/data:ro", image)
        if docker("wait", names[2]).stdout.strip() == "0":
            raise AssertionError("container started successfully without its catalogue databases")
        print("Single-container smoke test passed: authentication, databases, local STRM/trailer, UID, health, missing data, failure and restart.")
    except Exception:
        for name in names:
            logs = docker("logs", "--tail", "80", name, check=False)
            if logs.returncode == 0:
                print(f"--- {name} logs ---\n{logs.stdout}{logs.stderr}", file=sys.stderr)
        raise
    finally:
        for name in names:
            docker("stop", "-t", "30", name, check=False)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: smoke_single.py IMAGE")
    main(sys.argv[1])
