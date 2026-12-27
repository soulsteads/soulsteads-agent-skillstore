from contextlib import contextmanager
import os
from pathlib import Path
import re
import selectors
import subprocess
import threading

import pytest


@pytest.fixture
def browser_server():
    """Start the selected loopback service for an existing test registry."""
    return _browser_server


@contextmanager
def _browser_server(root):
    candidate = os.getenv('SKILLSTORE_TEST_NATIVE')
    if not candidate:
        from skillstore.server import make_server

        with make_server(str(root), require_token_for_read=True, quiet=True) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                yield f'http://127.0.0.1:{server.server_port}/'
            finally:
                server.shutdown()
                worker.join()
        return

    binary = Path(candidate).resolve(strict=True)
    with subprocess.Popen(
        [str(binary), '--store', str(root.resolve()), 'serve', '--host', '127.0.0.1',
         '--port', '0', '--private-read'],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    ) as process:
        try:
            assert process.stderr is not None
            with selectors.DefaultSelector() as selector:
                selector.register(process.stderr, selectors.EVENT_READ)
                assert selector.select(10), 'native service did not announce its local address'
                line = process.stderr.readline().strip()
            address = re.fullmatch(r'Skillstore Rust listening on (http://127\.0\.0\.1:[0-9]+)', line)
            assert address, f'native service did not start: {line}'
            yield address.group(1) + '/'
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


@pytest.fixture
def reveal_sections():
    """Open the product's compact navigation the same way a visitor does."""
    def reveal(page):
        if page.evaluate("matchMedia('(max-width: 760px)').matches"):
            toggle = page.get_by_role('button', name='Sections', exact=True)
            toggle.wait_for(state='visible')
            if toggle.get_attribute('aria-expanded') == 'false':
                toggle.click()
            page.get_by_role('navigation', name='Registry sections').wait_for(state='visible')
    return reveal
