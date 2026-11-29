from pathlib import Path

ROOT = Path(__file__).with_name('web_assets')
ASSETS = {
    '/': ('index.html', 'text/html'),
    '/ui/app.js': ('app.js', 'text/javascript'),
    '/ui/app.css': ('app.css', 'text/css'),
}
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
