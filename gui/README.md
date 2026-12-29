# Skillstore native desktop preview (Linux)

The ordinary native Rust build remains headless. The CLI, browser registry,
service, and MCP modes work without GTK or WebKit. Its `app` command prints the
local browser address without starting a listener or looking for another
executable. The published legacy Python CLI and the separate Rust-preview
channel retain their existing compatibility contracts.

For the same installed native executable with a window, use a Linux graphical
build host with Rust 1.100, Git, Python 3, C build tools, GTK 3, WebKitGTK 4.1
(WebKit 2.40+) and libsoup 3 development files. From a clean tracked checkout:

```bash
./build.sh --native-desktop --install-dir /absolute/bin
```

This installs only `soulsteads-skillstore`. Use the normal registry setup and
start its listener separately. Then run the installed executable's `app`
command. It opens the same local catalog and existing token sign-in without
starting the service, transferring credentials, or launching another process
as a product helper. A different installed executable is never overwritten.
To evaluate the ordinary headless CLI alongside it, choose a different bin
directory with `./build.sh --headless --install-dir /absolute/other/bin`.

The native desktop build uses a private staged product source copy, a reviewed
GUI-specific Cargo lock and the exact provisional Platform source
`b52cc5b819d23e0af8194ae15b901fdd048addef` and archive digest. The ordinary
Rust manifest and lock are unchanged; the source archive without a Platform
gitlink, wheel, and default release/build paths remain independent. Missing
GTK/WebKit prerequisites cause a clear refusal, never an implicit system
package installation.

The public root installer still selects the existing verified CLI releases; its
`--source` option builds headless. It does not download or choose a combined GUI release.

This is a source-build preview pending shared and product native qualification,
not a published GUI archive. Native macOS support and published GUI packages
remain separate gates. The former separately installed Linux helper remains
a compatibility path for earlier releases that actually require it.
