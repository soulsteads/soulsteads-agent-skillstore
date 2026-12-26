"""Deterministic regression for the actual cutover listener readiness helper."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

from qualify_cutover import listener_process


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
