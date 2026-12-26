"""Deterministic regression for the actual cutover listener readiness helper."""
import os
import socket
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest

from qualify_cutover import (PUBLISHED_LOOPBACK_SITE, listener_process,
                             published_listener_environment)


class CutoverListenerTests(unittest.TestCase):
    def command(self, code):
        return [sys.executable, "-B", "-c", code]

    def test_delayed_banner_after_diagnostics_and_cleanup(self):
        # Split across writes with an unrelated complete diagnostic line first.
        command = self.command("import sys,time; print('starting', file=sys.stderr, flush=True); "
                               "time.sleep(.15); sys.stderr.write('Skillstore Rust listening on '); "
                               "sys.stderr.flush(); time.sleep(.05); "
                               "print('http://127.0.0.1:49152', file=sys.stderr, flush=True); "
                               "time.sleep(30)")
        with listener_process(command, dict(os.environ), "native fixture", timeout=5) as (child, port):
            self.assertEqual(port, 49152)
            self.assertIsNone(child.poll())
        self.assertIsNotNone(child.poll())

    def test_early_exit_reports_runtime_and_status_without_diagnostic_contents(self):
        command = self.command("import sys; print('private fixture text', file=sys.stderr); sys.exit(7)")
        with self.assertRaisesRegex(AssertionError, r"Python fixture listener exited before readiness \(status 7; \d+ stderr bytes\)") as error:
            with listener_process(command, dict(os.environ), "Python fixture", timeout=5):
                self.fail("a failed child must not yield a port")
        self.assertNotIn("private fixture text", str(error.exception))

    def test_literal_loopback_name_lookup_is_fixture_only(self):
        # Exercise real HTTPServer binding. A deterministic slow resolver on
        # the bound literal address produces the same running/zero-byte
        # readiness failure as a stalled name service before the banner.
        code = """import socket, sys, time, os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
original = socket.gethostbyaddr
def delayed(address):
    if address == '127.0.0.1':
        Path(sys.argv[1]).write_text(str(os.getpid()))
        time.sleep(30)
    return original(address)
socket.gethostbyaddr = delayed
with ThreadingHTTPServer(('127.0.0.1', 0), BaseHTTPRequestHandler) as server:
    print(f'skillstore serving /fixture on http://127.0.0.1:{server.server_address[1]}',
          file=sys.stderr, flush=True)
    server.serve_forever()
"""
        environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
        environment["PYTHONNOUSERSITE"] = "1"
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "resolver-entered"
            command = [*self.command(code), str(marker)]
            with self.assertRaisesRegex(AssertionError, r"still running; 0 stderr bytes"):
                with listener_process(command, environment, "slow resolver", timeout=1):
                    self.fail("a blocked reverse resolver must not yield readiness")
            pid = int(marker.read_text())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
            marker.unlink()
            isolated = published_listener_environment(environment)
            self.assertNotIn("PYTHONPATH", environment)
            with listener_process(command, isolated, "literal loopback", timeout=5) as (child, port):
                self.assertIsNone(child.poll())
                with socket.create_connection(("127.0.0.1", port), timeout=2):
                    pass
                self.assertFalse(marker.exists())
            self.assertIsNotNone(child.poll())

    def test_fixture_delegates_every_other_name_and_refuses_source_path(self):
        code = """import runpy, socket, sys
seen = []
def original(name=''):
    seen.append(name)
    return 'delegated'
socket.getfqdn = original
runpy.run_path(sys.argv[1])
assert socket.getfqdn('127.0.0.1') == '127.0.0.1'
assert socket.getfqdn('localhost') == 'delegated'
assert socket.getfqdn('::1') == 'delegated'
assert socket.getfqdn() == 'delegated'
assert seen == ['localhost', '::1', '']
"""
        environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
        environment["PYTHONNOUSERSITE"] = "1"
        subprocess.run([*self.command(code), str(PUBLISHED_LOOPBACK_SITE / "sitecustomize.py")],
                       env=environment, timeout=5, check=True)
        with self.assertRaisesRegex(AssertionError, "must not import candidate source"):
            published_listener_environment({"PYTHONPATH": "/candidate/source"})

    def test_live_timeout_refuses_non_loopback_and_cleans_child(self):
        with tempfile.TemporaryDirectory() as folder:
            pid_file = Path(folder) / "pid"
            command = [*self.command("import os,sys,time; from pathlib import Path; "
                                     "Path(sys.argv[1]).write_text(str(os.getpid())); "
                                     "print('skillstore serving /fixture on http://0.0.0.0:49152', file=sys.stderr, flush=True); "
                                     "time.sleep(30)"), str(pid_file)]
            with self.assertRaisesRegex(AssertionError, "Python fixture listener did not announce a loopback port"):
                with listener_process(command, dict(os.environ), "Python fixture", timeout=1):
                    self.fail("a non-loopback banner must not yield a port")
            pid = int(pid_file.read_text())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)


if __name__ == "__main__":
    unittest.main()
