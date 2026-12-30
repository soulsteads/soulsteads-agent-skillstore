//! Export the exact same host adapters as the Python wheel. No SDK, registry
//! connection or existing host installation is needed.
use super::{open_directory, strict_path, DIRECTORY, DIR_MODE, FILE_MODE};
use crate::platform::rename_directory_noreplace;
use rustix::fs::{self, AtFlags, Mode, OFlags};
use serde_json::{json, Value};
use std::{
    fs::File,
    io::{self, Write},
    path::Path,
};

const HERMES: &[(&str, &[u8])] = &[
    (
        "__init__.py",
        include_bytes!("../../host_plugins/hermes/__init__.py"),
    ),
    (
        "plugin.yaml",
        include_bytes!("../../host_plugins/hermes/plugin.yaml"),
    ),
    (
        "sync.py",
        include_bytes!("../../host_plugins/hermes/sync.py"),
    ),
];
const OPENCLAW: &[(&str, &[u8])] = &[
    (
        "index.js",
        include_bytes!("../../host_plugins/openclaw/index.js"),
    ),
    (
        "openclaw.plugin.json",
        include_bytes!("../../host_plugins/openclaw/openclaw.plugin.json"),
    ),
    (
        "package.json",
        include_bytes!("../../host_plugins/openclaw/package.json"),
    ),
];

pub fn export_plugin(runtime: &str, destination: &Path) -> io::Result<Value> {
    let invalid = |message| io::Error::new(io::ErrorKind::InvalidInput, message);
    let files = match runtime {
        "hermes" => HERMES,
        "openclaw" => OPENCLAW,
        _ => return Err(invalid("choose hermes or openclaw")),
    };
    if !strict_path(destination) {
        return Err(invalid(
            "choose an absolute destination without dot segments",
        ));
    }
    let parent = open_directory(destination.parent().unwrap())?;
    let meta = fs::fstat(&parent)?;
    let ancestor = destination
        .parent()
        .unwrap()
        .parent()
        .unwrap_or(Path::new("/"));
    if !super::profile::safe(&meta, super::profile::private_dir(ancestor)?) {
        return Err(invalid(
            "choose an owned parent directory without shared write access",
        ));
    }
    let mut nonce = [0u8; 12];
    getrandom::fill(&mut nonce).map_err(|_| io::Error::other("cannot stage sync plugin"))?;
    let stage = format!(
        ".skillstore-plugin-{}",
        nonce.map(|byte| format!("{byte:02x}")).concat()
    );
    fs::mkdirat(&parent, stage.as_str(), DIR_MODE)?;
    let publish = || -> io::Result<()> {
        let dir = fs::openat(&parent, stage.as_str(), DIRECTORY, Mode::empty())?;
        let create =
            OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::NOFOLLOW | OFlags::CLOEXEC;
        let result = (|| -> io::Result<()> {
            for &(name, data) in files {
                let mut file = File::from(fs::openat(&dir, name, create, FILE_MODE)?);
                file.write_all(data)?;
                file.sync_all()?;
            }
            fs::fsync(&dir)?;
            rename_directory_noreplace(&parent, &stage, &parent, destination.file_name().unwrap())?;
            Ok(())
        })();
        if result.is_err() {
            for &(name, _) in files {
                let _ = fs::unlinkat(&dir, name, AtFlags::empty());
            }
        }
        result
    };
    if let Err(err) = publish() {
        let _ = fs::unlinkat(&parent, stage.as_str(), AtFlags::REMOVEDIR);
        return Err(err);
    }
    fs::fsync(&parent)?;
    let names: Vec<_> = files.iter().map(|(name, _)| *name).collect();
    Ok(json!({"runtime":runtime, "directory":destination, "files":names}))
}
