//! Headless native Skillstore app guidance; no separately installed executable.
use std::path::Path;

pub(super) const DESKTOP_MODE: &str = "headless";

pub(super) const APP_HELP: &str = "Use the local Skillstore browser catalog (headless build).
Usage: skillstore-rust app [--port PORT]

This build does not include a native desktop window. Start the local registry
and open the browser URL it prints. The app command uses the saved desktop
preference, installed user service port, or 8765 unless you pass --port.
On Linux an explicit --native-desktop source build includes the window.";

pub(super) fn launch(port: u16, setup: Option<&Path>) -> Result<(), super::Failure> {
    if setup.is_some_and(|path| {
        !path.is_absolute()
            || path
                .file_name()
                .is_none_or(|name| name != "open-setup.html")
    }) {
        return Err(super::Failure::usage(
            "Choose the absolute path to the private open-setup.html file.",
        ));
    }
    println!("Browser catalog: http://127.0.0.1:{port}/");
    println!("Start the registry listener first if it is not running. This command does not start a service.");
    if setup.is_some() {
        println!(
            "Use your existing private setup instructions in the browser. No setup was opened."
        );
    }
    Ok(())
}
