//! Substituted only in the explicitly staged Linux GUI source; same CLI.
use std::path::Path;

pub(super) const DESKTOP_MODE: &str = "integrated";

pub(super) const APP_HELP: &str = "Open the native Linux Skillstore window in this executable.
Usage: skillstore-rust app [--port PORT]

Start the local registry and sign in with your reviewer or agent token.
Unless you override the port, app uses your saved desktop preference,
the installed user service port, or 8765. No service is started.";

pub(super) fn launch(port: u16, setup: Option<&Path>) -> Result<(), super::Failure> {
    soulsteads_platform_desktop_preview::run_product_app("skillstore", Some(port), setup)
        .map_err(|_| super::Failure::io("Could not open native Skillstore. Check your graphical session and running registry."))
}
