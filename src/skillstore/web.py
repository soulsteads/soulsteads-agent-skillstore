from pathlib import Path

ROOT = Path(__file__).with_name('web_assets')
ASSETS = {
    '/': ('index.html', 'text/html'),
    '/ui/app.js': ('app.js', 'text/javascript'),
    '/ui/library.js': ('library.js', 'text/javascript'),
    '/ui/agents.js': ('agents.js', 'text/javascript'),
    '/ui/sync-issues.json': ('sync-issues.json', 'application/json'),
    '/ui/app.css': ('app.css', 'text/css'),
    '/ui/favicon.svg': ('favicon.svg', 'image/svg+xml'),
}
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)

def asset_bytes(filename):
    """Read a preselected fixed asset; the existing CSS route combines local files."""
    body = (ROOT / filename).read_bytes()
    if filename == 'app.css':
        return (ROOT / 'platform-ui/theme.css').read_bytes() + b'\n' + body
    return body
