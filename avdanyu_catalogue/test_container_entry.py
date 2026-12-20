import os
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

import container_entry


class ContainerEntryTest(unittest.TestCase):
    def test_internal_services_use_loopback_and_the_same_port(self):
        env = container_entry.service_environment({
            "AVDANYU_PORT": "9191",
            "AVDANYU_HOST": "0.0.0.0",
            "MIYABI_AVDANYU_URL": "http://avdanyu:8090",
            "MIYABI_ACCESS_PASSWORD": "fixture-password",
        })
        self.assertEqual(env["AVDANYU_HOST"], "127.0.0.1")
        self.assertEqual(env["MIYABI_AVDANYU_URL"], "http://127.0.0.1:9191")
        self.assertEqual(env["MIYABI_ACCESS_PASSWORD"], "fixture-password")

    def test_invalid_catalogue_port_fails_before_launch(self):
        for value in ("", "invalid", "0", "65536"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                container_entry.service_environment({"AVDANYU_PORT": value})

    def test_catalogue_identity_preserves_previous_default_and_override(self):
        self.assertEqual(container_entry.catalogue_identity({}, 0, 0), {"user": 65534, "group": 65534, "extra_groups": []})
        self.assertEqual(container_entry.catalogue_identity({"AVDANYU_UID": "1026", "AVDANYU_GID": "100"}, 0, 0),
                         {"user": 1026, "group": 100, "extra_groups": []})
        self.assertEqual(container_entry.catalogue_identity({"AVDANYU_GROUPS": "100, 200,100"}, 0, 0),
                         {"user": 65534, "group": 65534, "extra_groups": [100, 200]})
        self.assertEqual(container_entry.catalogue_identity({}, 1001, 100), {})
        with patch("container_entry.os.getgroups", return_value=[200]):
            self.assertEqual(container_entry.catalogue_identity({"AVDANYU_GROUPS": "100,200"}, 1001, 100), {})
            with self.assertRaises(ValueError):
                container_entry.catalogue_identity({"AVDANYU_GROUPS": "300"}, 1001, 100)
        with self.assertRaises(ValueError):
            container_entry.catalogue_identity({"AVDANYU_UID": "1026"}, 1001, 100)
        with self.assertRaises(ValueError):
            container_entry.catalogue_identity({"AVDANYU_UID": "invalid"}, 0, 0)
        with self.assertRaises(ValueError):
            container_entry.catalogue_identity({"AVDANYU_GROUPS": "100,invalid"}, 0, 0)

    def test_health_requires_both_http_services(self):
        created = []
        def connection(host, port, timeout):
            response = Mock(status=200 if port == 8080 else 404)
            result = Mock()
            result.getresponse.return_value = response
            created.append((host, port, result))
            return result
        with patch("container_entry.http.client.HTTPConnection", side_effect=connection):
            self.assertTrue(container_entry.healthcheck({"MIYABI_LISTEN": ":8080", "AVDANYU_PORT": "8090"}))
        self.assertEqual([(host, port) for host, port, _ in created], [("127.0.0.1", 8080), ("127.0.0.1", 8090)])
        self.assertEqual(created[0][2].request.call_args.args, ("GET", "/api/auth/config"))
        self.assertEqual(created[1][2].request.call_args.args, ("GET", "/"))
        with patch("container_entry.http.client.HTTPConnection", side_effect=OSError("offline")):
            self.assertFalse(container_entry.healthcheck({}))

    def start_supervisor(self, catalogue_code, app_code):
        script = (
            "import sys; from container_entry import run_services; "
            "raise SystemExit(run_services([sys.executable, '-c', %r], [sys.executable, '-c', %r]))"
            % (catalogue_code, app_code)
        )
        env = dict(os.environ)
        # Test children can write their own temporary fixtures even when the
        # test runner happens to run as root; UID dropping is tested separately.
        env["AVDANYU_UID"] = str(os.geteuid())
        env["AVDANYU_GID"] = str(os.getegid())
        env.pop("AVDANYU_GROUPS", None)
        env["PYTHONPATH"] = str(Path(__file__).parent.resolve())
        return subprocess.Popen([sys.executable, "-u", "-c", script], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)

    def test_one_failed_child_stops_supervisor_with_failure(self):
        process = self.start_supervisor("import time; time.sleep(30)", "raise SystemExit(7)")
        try:
            output, _ = process.communicate(timeout=10)
            self.assertNotEqual(process.returncode, 0, output)
            self.assertIn("stopped", output)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)

    def test_sigterm_stops_both_services_cleanly(self):
        process = self.start_supervisor("import time; time.sleep(30)", "import time; time.sleep(30)")
        try:
            ready, _, _ = select.select([process.stdout], [], [], 10)
            self.assertTrue(ready, "supervisor did not start")
            first = process.stdout.readline()
            self.assertIn("services started", first)
            process.send_signal(signal.SIGTERM)
            output, _ = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, first + output)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)

    def test_web_drains_before_catalogue_stops(self):
        directory = Path(tempfile.mkdtemp(prefix="atlas-shutdown-test-"))
        cat_ready, web_ready = directory / "catalogue-ready", directory / "web-ready"
        cat_stopped, drained = directory / "catalogue-stopped", directory / "web-drained"
        catalogue_code = (
            "import signal,time; from pathlib import Path\n"
            "def stop(*_): Path(%r).write_text('stopped'); raise SystemExit(0)\n"
            "signal.signal(signal.SIGTERM,stop); Path(%r).write_text('ready')\n"
            "while True: time.sleep(0.1)\n"
        ) % (str(cat_stopped), str(cat_ready))
        web_code = (
            "import signal,time; from pathlib import Path\n"
            "def stop(*_):\n"
            " time.sleep(0.5)\n"
            " Path(%r).write_text('gone' if Path(%r).exists() else 'alive')\n"
            " raise SystemExit(0)\n"
            "signal.signal(signal.SIGTERM,stop); Path(%r).write_text('ready')\n"
            "while True: time.sleep(0.1)\n"
        ) % (str(drained), str(cat_stopped), str(web_ready))
        process = self.start_supervisor(catalogue_code, web_code)
        try:
            deadline = time.monotonic() + 8
            while not (cat_ready.exists() and web_ready.exists()) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(cat_ready.exists() and web_ready.exists(), "test services did not start")
            process.send_signal(signal.SIGTERM)
            output, _ = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, output)
            self.assertEqual(drained.read_text(), "alive")
            self.assertTrue(cat_stopped.exists())
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)

    def test_shutdown_budget_exceeds_web_shutdown_timeout(self):
        catalogue, web = Mock(pid=101), Mock(pid=102)
        with patch("container_entry.os.killpg") as killpg, patch("container_entry.time.monotonic", return_value=100):
            container_entry.stop_services([catalogue, web])
        self.assertEqual(killpg.call_args_list, [call(102, signal.SIGTERM), call(101, signal.SIGTERM)])
        self.assertGreaterEqual(web.wait.call_args.kwargs["timeout"], 20)


if __name__ == "__main__":
    unittest.main()
