#!/usr/bin/env python3
"""Run the existing catalogue and web services together in one container."""

import http.client
import os
import signal
import subprocess
import sys
import time

SHUTDOWN_GRACE_SECONDS = 25


def port_number(value):
    if not isinstance(value, str) or not value.isdecimal() or not 1 <= int(value) <= 65535:
        raise ValueError("invalid service port")
    return int(value)


def service_environment(environ):
    env = dict(environ)
    port = port_number(env.get("AVDANYU_PORT", "8090"))
    # These two services share a network namespace in the single image.
    env["AVDANYU_HOST"] = "127.0.0.1"
    env["AVDANYU_PORT"] = str(port)
    env["MIYABI_AVDANYU_URL"] = f"http://127.0.0.1:{port}"
    return env


def catalogue_identity(environ, effective_uid, effective_gid):
    default_uid = 65534 if effective_uid == 0 else effective_uid
    default_gid = 65534 if effective_uid == 0 else effective_gid
    uid, gid = environ.get("AVDANYU_UID", str(default_uid)), environ.get("AVDANYU_GID", str(default_gid))
    if not uid.isdecimal() or not gid.isdecimal():
        raise ValueError("AVDANYU_UID and AVDANYU_GID must be numeric")
    uid, gid = int(uid), int(gid)
    raw_groups = environ.get("AVDANYU_GROUPS", "").strip()
    group_values = [value.strip() for value in raw_groups.split(",")] if raw_groups else []
    if any(not value.isdecimal() for value in group_values):
        raise ValueError("AVDANYU_GROUPS must be comma-separated numeric group IDs")
    groups = list(dict.fromkeys(int(value) for value in group_values))
    if any(value > 2**32 - 2 for value in (uid, gid, *groups)):
        raise ValueError("AVDANYU UID or GID is out of range")
    if effective_uid != 0:
        if uid != effective_uid or gid != effective_gid:
            raise ValueError("non-root container user must match AVDANYU_UID and AVDANYU_GID")
        if not set(groups).issubset({effective_gid, *os.getgroups()}):
            raise ValueError("non-root container must already have AVDANYU_GROUPS via group_add")
        return {}
    return {"user": uid, "group": gid, "extra_groups": groups}


def http_status(host, port, path):
    connection = http.client.HTTPConnection(host, port, timeout=2)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def healthcheck(environ):
    try:
        listen = environ.get("MIYABI_LISTEN", ":8080").strip()
        host, raw_port = listen.rsplit(":", 1)
        host = host.strip("[]")
        if host in ("", "0.0.0.0", "::"):
            host = "127.0.0.1"
        web_port = port_number(raw_port)
        catalogue_port = port_number(environ.get("AVDANYU_PORT", "8090"))
        return (http_status(host, web_port, "/api/auth/config") == 200 and
                http_status("127.0.0.1", catalogue_port, "/") == 404)
    except (OSError, ValueError, http.client.HTTPException):
        return False


def stop_services(processes):
    deadline = time.monotonic() + SHUTDOWN_GRACE_SECONDS
    # Drain the web service first; its active requests can still need the catalogue.
    for index, process in enumerate(reversed(processes)):
        # The service may have exited while leaving descendants in its group.
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            remaining_services = len(processes) - index - 1
            process.wait(timeout=max(0, deadline - time.monotonic() - 2 * remaining_services))
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()


def run_services(catalogue_command=None, web_command=None):
    processes = []
    stopping = False
    previous_handlers = {}

    def request_stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    try:
        env = service_environment(os.environ)
        identity = catalogue_identity(env, os.geteuid(), os.getegid())
        for signum in (signal.SIGTERM, signal.SIGINT):
            previous_handlers[signum] = signal.signal(signum, request_stop)
        catalogue_command = catalogue_command or [sys.executable, "-u", "/app/catalogue/server.py"]
        web_command = web_command or ["/app/miyabi"]
        processes.append(subprocess.Popen(catalogue_command, env=env, start_new_session=True, **identity))
        processes.append(subprocess.Popen(web_command, env=env, start_new_session=True))
        print("[AV Atlas] services started", flush=True)
        while not stopping:
            for name, process in zip(("catalogue", "web"), processes):
                code = process.poll()
                if code is not None:
                    print(f"[AV Atlas] {name} service stopped (exit {code})", file=sys.stderr, flush=True)
                    return 1
            time.sleep(0.2)
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"[AV Atlas] startup failed: {error}", file=sys.stderr, flush=True)
        return 1
    finally:
        stop_services(processes)
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)


def main():
    if sys.argv[1:] == ["--healthcheck"]:
        return 0 if healthcheck(os.environ) else 1
    if sys.argv[1:]:
        print("usage: container_entry.py [--healthcheck]", file=sys.stderr)
        return 2
    return run_services()


if __name__ == "__main__":
    raise SystemExit(main())
