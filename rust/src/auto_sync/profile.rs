//! Full-profile opt-in. Reuse the private CAS journal for local authorship
//! and the installation journal for reviewed downloads. The two directions
//! never take ownership of one another's files.
use super::{
    call, check_hermes_hub, digest_valid, hex_string, managed_install, name_valid, open_directory,
    package, read_snapshot, same_stamp, valid_relative, Config, RemoteClient, Result, Revision,
    Sync, Version, DIRECTORY, MAX_HISTORY_RESPONSE, MAX_METADATA, MAX_REVISION,
};
use rustix::{
    fd::OwnedFd,
    fs::{self, AtFlags, FileType, Mode},
    io::Errno,
    process::geteuid,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, BTreeSet},
    path::Path,
    sync::LazyLock,
};

const MAX_ENTRIES: usize = 8192;
const MAX_SKILLS: usize = 1024;
const INVALID: &str = "invalid-registry-receipt";
const UNSAFE: &str = "unsafe-file";
const CHANGED: &str = "unstable-file";
const UNAVAILABLE: &str = "local-check-failed";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Policy {
    #[serde(default)]
    pub(super) backup: bool,
    #[serde(default)]
    catalog_updates: bool,
    #[serde(default)]
    groups: Vec<String>,
    #[serde(default = "default_request_timeout")]
    pub(super) request_timeout_secs: u64,
    #[serde(default, deserialize_with = "super::explicit_option")]
    include: Option<Vec<String>>,
    #[serde(default, deserialize_with = "super::explicit_option")]
    exclude: Option<Vec<String>>,
}

fn default_request_timeout() -> u64 {
    10
}

impl Policy {
    pub(super) fn valid(&self) -> bool {
        let distinct = |names: &[String]| {
            names.iter().all(|id| name_valid(id))
                && names.iter().collect::<BTreeSet<_>>().len() == names.len()
        };
        (self.backup || self.catalog_updates || !self.groups.is_empty())
            && (1..=60).contains(&self.request_timeout_secs)
            && self.groups.len() <= 16
            && distinct(&self.groups)
            && !(self.include.is_some() && self.exclude.is_some())
            && self
                .include
                .as_ref()
                .or(self.exclude.as_ref())
                .is_none_or(|names| (1..=128).contains(&names.len()) && distinct(names))
    }

    pub(super) fn selects(&self, name: &str) -> bool {
        if let Some(names) = &self.include {
            return names.iter().any(|item| item == name);
        }
        self.exclude
            .as_ref()
            .is_none_or(|names| !names.iter().any(|item| item == name))
    }
}

pub(super) fn check_backup(
    client: Option<&RemoteClient>,
    relative: &str,
    files: &package::Tree,
) -> Result<()> {
    static BEARER: LazyLock<regex::bytes::Regex> =
        LazyLock::new(|| regex::bytes::Regex::new(r"sks_[A-Za-z0-9_-]{32}").unwrap());
    let sensitive =
        |data: &[u8]| client.is_some_and(|c| c.contains_credential(data)) || BEARER.is_match(data);
    if sensitive(relative.as_bytes())
        || files.iter().any(|(path, file)| {
            sensitive(path.as_bytes())
                || sensitive(&file.content)
                || matches!(
                    path.rsplit('/')
                        .next()
                        .unwrap_or("")
                        .to_ascii_lowercase()
                        .as_str(),
                    "credentials.json" | "secrets.json" | "auth.json" | "id_rsa" | "id_ed25519"
                )
        })
    {
        return Err("sensitive-content");
    }
    Ok(())
}

pub(super) fn private_dir(path: &Path) -> rustix::io::Result<bool> {
    let meta = fs::fstat(open_directory(path)?)?;
    Ok(meta.st_uid == geteuid().as_raw() && meta.st_mode & 0o077 == 0)
}

pub(super) fn safe(meta: &fs::Stat, private: bool) -> bool {
    // Only allow a group-friendly umask under an owner-only directory.
    meta.st_uid == geteuid().as_raw() && meta.st_mode & (if private { 0o002 } else { 0o022 }) == 0
}

#[derive(Default)]
struct Inventory {
    private: bool,
    entries: usize,
    skipped: usize,
    paths: BTreeMap<String, Option<String>>,
    bundled: BTreeSet<String>,
}

impl Inventory {
    fn read(config: &Config) -> Result<Self> {
        let root = open_directory(&config.root).map_err(|_| UNSAFE)?;
        let meta = fs::fstat(&root).map_err(|_| UNSAFE)?;
        if !safe(
            &meta,
            private_dir(config.root.parent().unwrap()).map_err(|_| UNSAFE)?,
        ) {
            return Err(UNSAFE);
        }
        let mut inventory = Self {
            private: meta.st_mode & 0o077 == 0,
            ..Self::default()
        };
        let path = config.root.join("skills");
        let fd = match open_directory(&path) {
            Ok(dir) => dir,
            Err(Errno::NOENT) => return Ok(inventory),
            Err(_) => return Err(UNSAFE),
        };
        inventory.private |= fs::fstat(&fd).map_err(|_| UNSAFE)?.st_mode & 0o077 == 0;
        if config.scope == "hermes-profile" {
            if let Some(manifest) =
                read_snapshot(&fd, ".bundled_manifest".as_ref(), MAX_METADATA, false)?
            {
                for line in std::str::from_utf8(&manifest).map_err(|_| UNSAFE)?.lines() {
                    let name = line.split(':').next().unwrap_or("").trim();
                    if !name.is_empty() {
                        inventory.bundled.insert(name.to_owned());
                    }
                }
            }
        }
        inventory.walk(&fd, "")?;
        Ok(inventory)
    }

    fn record(&mut self, name: &str, relative: Option<String>) -> Result<()> {
        self.paths
            .entry(name.to_owned())
            .and_modify(|slot| *slot = None)
            .or_insert(relative);
        if self.paths.len() > MAX_SKILLS {
            return Err("inventory-limit");
        }
        Ok(())
    }

    fn walk(&mut self, directory: &OwnedFd, prefix: &str) -> Result<()> {
        let before = fs::fstat(directory).map_err(|_| UNSAFE)?;
        if !safe(&before, self.private) {
            return Err(UNSAFE);
        }
        for entry in fs::Dir::read_from(directory).map_err(|_| UNSAFE)? {
            let entry = entry.map_err(|_| CHANGED)?;
            let raw = entry.file_name();
            if matches!(raw.to_bytes(), b"." | b"..") {
                continue;
            }
            self.entries += 1;
            if self.entries > MAX_ENTRIES {
                return Err("inventory-limit");
            }
            let name = raw.to_str().map_err(|_| UNSAFE)?;
            if name.starts_with('.') || name == "__pycache__" {
                continue;
            }
            let info =
                fs::statat(directory, raw, AtFlags::SYMLINK_NOFOLLOW).map_err(|_| CHANGED)?;
            let kind = FileType::from_raw_mode(info.st_mode);
            if kind != FileType::Directory {
                if kind == FileType::Symlink {
                    if name_valid(name) {
                        self.record(name, None)?;
                    } else {
                        self.skipped += 1;
                    }
                }
                continue;
            }
            let relative = if prefix.is_empty() {
                name.to_string()
            } else {
                format!("{prefix}/{name}")
            };
            if !valid_relative(&relative, 8) {
                self.skipped += 1;
                continue;
            }
            let child = fs::openat(directory, raw, DIRECTORY, Mode::empty()).map_err(|_| UNSAFE)?;
            let opened = fs::fstat(&child).map_err(|_| UNSAFE)?;
            if !same_stamp(&info, &opened) {
                return Err(CHANGED);
            }
            match fs::statat(&child, "SKILL.md", AtFlags::SYMLINK_NOFOLLOW) {
                Ok(marker) if name_valid(name) => {
                    let safe = FileType::from_raw_mode(marker.st_mode) == FileType::RegularFile
                        && safe(&info, self.private);
                    self.record(name, safe.then_some(relative))?;
                }
                Ok(_) => self.skipped += 1,
                Err(Errno::NOENT) => self.walk(&child, &relative)?,
                Err(_) => return Err(UNSAFE),
            }
        }
        if !same_stamp(&before, &fs::fstat(directory).map_err(|_| UNSAFE)?) {
            return Err(CHANGED);
        }
        Ok(())
    }
}

pub(super) fn preview(config: &Config) -> Result<Value> {
    let mode = config
        .profile_sync
        .as_ref()
        .filter(|mode| mode.backup && config.resume.is_none())
        .ok_or("invalid-config")?;
    let inventory = Inventory::read(config)?;
    let root = config.root.join("skills");
    let inspect = |name: &str, relative: Option<&str>| -> Result<Value> {
        let relative = relative.ok_or("ambiguous-source")?;
        let path = super::check_source(&root, relative, config.scope == "hermes-profile")?;
        let files = super::capture(&path, config)?;
        check_backup(None, relative, &files)?;
        super::validate_snapshot(&files, name)?;
        let bytes: usize = files.values().map(|f| f.content.len()).sum();
        Ok(json!({"status":"eligible", "files": files.len(), "bytes":bytes}))
    };
    let mut skipped = inventory.skipped;
    let mut skills = BTreeMap::new();
    let mut eligible = 0;
    for (name, path) in &inventory.paths {
        if !mode.selects(name) || inventory.bundled.contains(name) {
            skipped += 1;
            continue;
        }
        let result = outcome(inspect(name, path.as_deref()));
        if result["status"] == "managed-install" {
            skipped += 1;
        } else {
            eligible += usize::from(result["status"] == "eligible");
            skills.insert(name, result);
        }
    }
    Ok(json!({"status":"preview", "skills":skills,
        "summary":{"eligible":eligible,"blocked":skills.len()-eligible,"skipped":skipped}}))
}

fn latest(sync: &Sync<'_>) -> Result<BTreeMap<String, Revision>> {
    // Fetch descriptions once per page. The write still pins expected_revision.
    let mut after = None::<String>;
    let mut result = BTreeMap::new();
    loop {
        let page: Vec<Revision> = call(
            &sync.registry,
            "tracked_list",
            json!({"owner":sync.config.owner, "after_name":after}),
            MAX_HISTORY_RESPONSE,
        )?;
        let done = page.len() < 200;
        if page.len() > 200 || result.len() + page.len() > 8192 {
            return Err(INVALID);
        }
        for row in page {
            if row.owner != sync.config.owner
                || !name_valid(&row.name)
                || after.as_ref().is_some_and(|key| key >= &row.name)
                || !(1..=MAX_REVISION).contains(&row.revision)
                || !digest_valid(&row.digest)
            {
                return Err(INVALID);
            }
            after = Some(row.name.clone());
            result.insert(row.name.clone(), row);
        }
        if done {
            return Ok(result);
        }
    }
}

pub(super) fn resume_path(config: &Config, name: &str) -> Result<String> {
    let mut inventory = Inventory::read(config)?;
    if inventory.bundled.contains(name) {
        return Err("resume-local-mismatch");
    }
    inventory
        .paths
        .remove(name)
        .flatten()
        .ok_or("resume-local-mismatch")
}

fn backup(
    sync: &mut Sync<'_>,
    name: &str,
    path: &str,
    previous: Option<&Revision>,
) -> Result<Value> {
    // A selected-directory baseline remains an explicit exclusion if a
    // profile switches modes. Never repurpose an unfinished review intent.
    if let Some(ledger) = &sync.state.discovery {
        if ledger
            .baseline
            .binary_search_by(|item| item.as_str().cmp(name))
            .is_ok()
        {
            return Err("discovery-baseline");
        }
        if ledger.enrolled(name) {
            if ledger.enrollment_path(name) != path {
                return Err("discovery-path-mismatch");
            }
            super::discovery::verify(&sync.config.root, None, ledger)?;
        }
    }
    let policy = super::Policy {
        expected_revision: sync
            .state
            .skills
            .get(name)
            .map(|state| state.initial_revision)
            .or_else(|| previous.map(|row| row.revision))
            .unwrap_or(0),
        review_prefix: None,
        review_version: None,
        path: Some(path.to_string()),
    };
    let was_known = sync.state.skills.contains_key(name);
    let result = sync.reconcile(
        name,
        &policy,
        false,
        Some(previous.map(std::slice::from_ref).unwrap_or_default()),
    );
    if !was_known
        && sync
            .state
            .skills
            .get(name)
            .is_some_and(|entry| entry.save.is_none() && entry.digest.is_none())
    {
        sync.state.skills.remove(name);
    }
    result
}

#[derive(Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Offer {
    group: String,
    publisher: String,
    generation: String,
    id: String,
    name: String,
    revision: u64,
    digest: String,
    version: String,
}

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields)]
struct Exchange {
    matched: Vec<String>,
    pending: usize,
    rejected: usize,
    offers: Vec<Offer>,
}

fn exchange(sync: &Sync<'_>, groups: &[String], heads: &BTreeMap<String, u64>) -> Result<Exchange> {
    if groups.is_empty() {
        return Ok(Exchange::default());
    }
    let result: Exchange = call(
        &sync.registry,
        "tracked_sync_exchange",
        json!({"owner":sync.config.owner, "groups":groups, "heads":heads}),
        MAX_METADATA,
    )?;
    if result.pending > groups.len() * 32
        || result.rejected > groups.len() * 32
        || result.offers.len() > groups.len() * 32
        || result.matched.iter().any(|id| !groups.contains(id))
        || result.matched.iter().collect::<BTreeSet<_>>().len() != result.matched.len()
    {
        return Err(INVALID);
    }
    let mut seen = BTreeSet::new();
    for offer in &result.offers {
        if !result.matched.contains(&offer.group)
            || !name_valid(&offer.name)
            || !seen.insert(&offer.name)
            || !digest_valid(&offer.digest)
            || !(1..=MAX_REVISION).contains(&offer.revision)
            || !offer
                .id
                .strip_prefix("selected-")
                .is_some_and(|id| hex_string(id, 32))
            || crate::tracked_schema::owner_id(&offer.publisher).is_err()
            || offer.publisher == sync.config.owner
            || !hex_string(&offer.generation, 32)
            || offer.version != format!("0.0.{}-sync.g{}", offer.revision, offer.generation)
        {
            return Err(INVALID);
        }
    }
    Ok(result)
}

fn previously_installed(receipt: &Value, version: &str, digest: &str) -> bool {
    receipt["history"].as_array().is_some_and(|history| {
        history.iter().any(|entry| {
            entry["receipt"]["version"] == version && entry["receipt"]["digest"] == digest
        })
    })
}

fn catalog_update(
    sync: &Sync<'_>,
    target: &Path,
    name: &str,
    previous: &Value,
    pinned: bool,
) -> Result<Value> {
    let latest: Value = call(
        &sync.registry,
        "release",
        json!({"name":name}),
        MAX_METADATA,
    )?;
    let version = latest["version"].as_str().ok_or(INVALID)?;
    let digest = latest["digest"].as_str().ok_or(INVALID)?;
    if latest["name"] != name
        || !digest_valid(digest)
        || latest["status"] != "reviewed"
        || latest["review"]["digest_reviewed"] != digest
        || version.len() > 128
    {
        return Err(INVALID);
    }
    let current = previous["version"]
        .as_str()
        .and_then(|s| Version::parse(s).ok())
        .ok_or(UNAVAILABLE)?;
    let candidate = Version::parse(version).map_err(|_| INVALID)?;
    if candidate == current && previous["digest"] != digest {
        return Err("remote-drift");
    }
    if candidate <= current {
        return Ok(json!({"status":"unchanged"}));
    }
    if previously_installed(previous, version, digest) {
        return Err("rollback-held");
    }
    if pinned {
        return Err("session-active");
    }
    let (receipt, files) = managed_install::reviewed_package(&sync.registry, name, Some(version))
        .map_err(|_| "update-unconfirmed")?;
    if receipt["digest"] != digest || receipt["provenance"]["type"] == "assignment" {
        return Err(INVALID);
    }
    managed_install::sync_install(target, name, &files, receipt, Some(previous))
        .map_err(|_| "install-conflict")?;
    Ok(json!({"status":"updated", "version":version}))
}

fn group_source(receipt: &Value) -> Result<(&str, u64)> {
    let origin = &receipt["provenance"];
    let publisher = origin["publisher"]
        .as_str()
        .filter(|name| crate::tracked_schema::owner_id(name).is_ok())
        .ok_or("assignment-source-unknown")?;
    let generation = origin["generation"]
        .as_str()
        .filter(|value| hex_string(value, 32))
        .ok_or("assignment-source-unknown")?;
    let revision = origin["revision"]
        .as_u64()
        .filter(|value| (1..=MAX_REVISION).contains(value))
        .ok_or("assignment-source-unknown")?;
    if receipt["version"] != format!("0.0.{revision}-sync.g{generation}") {
        return Err("assignment-source-unknown");
    }
    Ok((publisher, revision))
}

fn group_update(
    sync: &Sync<'_>,
    target: &Path,
    offer: &Offer,
    previous: Option<&Value>,
    pinned: bool,
) -> Result<Value> {
    if let Some(previous) = previous {
        let provenance = &previous["provenance"];
        if previous["store"] != sync.registry.location()
            || provenance["type"] != "assignment"
            || provenance["group"] != offer.group
            || provenance["recipient"] != sync.config.owner
        {
            return Err("install-conflict");
        }
        let (publisher, _) = group_source(previous)?;
        if provenance["generation"] == offer.generation && publisher != offer.publisher {
            return Err(INVALID);
        }
        if provenance["id"] == offer.id {
            if previous["version"] != offer.version
                || previous["digest"] != offer.digest
                || publisher != offer.publisher
                || provenance["generation"] != offer.generation
            {
                return Err(INVALID);
            }
            return Ok(json!({"status":"unchanged"}));
        }
        let history = previous["history"].as_array().ok_or(UNAVAILABLE)?;
        for record in std::iter::once(previous).chain(history.iter().map(|item| &item["receipt"])) {
            let source = &record["provenance"];
            if record["store"] != sync.registry.location()
                || source["type"] != "assignment"
                || source["group"] != offer.group
                || source["recipient"] != sync.config.owner
            {
                continue;
            }
            let (retained_publisher, revision) = group_source(record)?;
            if retained_publisher == offer.publisher
                && (offer.revision < revision
                    || (offer.revision == revision && record["digest"] != offer.digest))
            {
                return Err("rollback-held");
            }
        }
        if previously_installed(previous, &offer.version, &offer.digest) {
            return Err("rollback-held");
        }
    }
    if pinned {
        return Err("session-active");
    }
    let (mut receipt, files) =
        managed_install::assigned_package(&sync.registry, &offer.name, &offer.id)
            .map_err(|_| "update-unconfirmed")?;
    if receipt["digest"] != offer.digest || receipt["version"] != offer.version {
        return Err(INVALID);
    }
    // A group may have changed or been removed during the download.
    let current = exchange(sync, std::slice::from_ref(&offer.group), &BTreeMap::new())?;
    if !current.offers.contains(offer) {
        return Err("update-unconfirmed");
    }
    receipt["provenance"]["group"] = json!(offer.group);
    receipt["provenance"]["recipient"] = json!(sync.config.owner);
    receipt["provenance"]["revision"] = json!(offer.revision);
    receipt["provenance"]["publisher"] = json!(offer.publisher);
    receipt["provenance"]["generation"] = json!(offer.generation);
    managed_install::sync_install(target, &offer.name, &files, receipt, previous)
        .map_err(|_| "install-conflict")?;
    Ok(json!({"status":"updated", "group":offer.group, "version":offer.version}))
}

fn outcome(result: Result<Value>) -> Value {
    result.unwrap_or_else(|status| json!({"status":status}))
}

pub(super) fn run(sync: &mut Sync<'_>, mode: &Policy) -> Result<Value> {
    let owner = &sync.config.owner;
    let profile: Value = call(
        &sync.registry,
        "tracked_profile",
        json!({"owner":owner}),
        MAX_METADATA,
    )?;
    if profile["owner"] != *owner {
        return Err("permission-denied");
    }
    // Persist even an empty profile so a later identity change cannot silently
    // enroll the same root for another agent or registry.
    match fs::statat(sync.state_dir, super::STATE_FILE, AtFlags::SYMLINK_NOFOLLOW) {
        Ok(_) => (),
        Err(Errno::NOENT) => sync.save_state()?,
        Err(_) => return Err(UNSAFE),
    }
    let target = sync.config.root.join("skills");
    let inventory = Inventory::read(sync.config)?;
    let mut status = managed_install::status(&target, false).map_err(|_| UNAVAILABLE)?;
    let pinned = !status["sessions"]
        .as_object()
        .ok_or(UNAVAILABLE)?
        .is_empty();
    let removed = status["removed"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|record| record["name"].as_str().map(String::from))
        .collect::<BTreeSet<_>>();
    let mut installed = BTreeMap::new();
    let mut edited = BTreeSet::new();
    for value in status["installed"].as_array_mut().ok_or(UNAVAILABLE)? {
        let name = value["name"]
            .as_str()
            .filter(|s| name_valid(s))
            .ok_or(UNAVAILABLE)?
            .to_owned();
        let state = value
            .as_object_mut()
            .ok_or(UNAVAILABLE)?
            .remove("local")
            .ok_or(UNAVAILABLE)?;
        if state != "clean" {
            edited.insert(name.clone());
        }
        installed.insert(name, value.take());
    }
    let mut skills = BTreeMap::new();
    let mut heads = BTreeMap::new();
    let mut skipped = inventory.skipped;
    let mut filtered = BTreeSet::new();
    let mut excluded = |name: &str| {
        if mode.selects(name) {
            return false;
        }
        filtered.insert(name.to_string());
        true
    };
    if mode.backup {
        let remote = latest(sync)?;
        for (name, path) in &inventory.paths {
            if excluded(name) {
                continue;
            }
            if inventory.bundled.contains(name) || installed.contains_key(name) {
                skipped += 1;
                continue;
            }
            let Some(path) = path else {
                skills.insert(name.clone(), json!({"status":"ambiguous-source"}));
                continue;
            };
            let receipt = outcome(backup(sync, name, path, remote.get(name)));
            if let Some(reason) = sync.journal_error {
                return Err(reason);
            }
            if receipt["status"] == "managed-install" {
                skipped += 1;
                continue;
            }
            if let Some(revision) = receipt["revision"].as_u64() {
                heads.insert(name.clone(), revision);
            }
            skills.insert(name.clone(), receipt);
        }
    }
    if mode.catalog_updates {
        for (name, previous) in &installed {
            if previous["store"] != sync.registry.location()
                || previous["provenance"]["type"] == "assignment"
                || excluded(name)
            {
                continue;
            }
            let result = if edited.contains(name) {
                Err("local-edits")
            } else {
                catalog_update(sync, &target, name, previous, pinned)
            };
            skills.insert(name.clone(), outcome(result));
        }
    }
    let reply = exchange(sync, &mode.groups, &heads);
    let error = reply.as_ref().err().copied();
    let plan = reply.unwrap_or_default();
    let mut confirmed = Vec::new();
    for offer in &plan.offers {
        if excluded(&offer.name) {
            continue;
        }
        let previous = installed.get(&offer.name);
        let result = if edited.contains(&offer.name) {
            Err("local-edits")
        } else if removed.contains(&offer.name) {
            Err("uninstalled")
        } else if inventory.bundled.contains(&offer.name)
            || inventory
                .paths
                .get(&offer.name)
                .is_some_and(|entry| previous.is_none() || entry.as_ref() != Some(&offer.name))
            || (sync.config.scope == "hermes-profile"
                && check_hermes_hub(&target, &target.join(&offer.name)).is_err())
        {
            Err("install-conflict")
        } else {
            group_update(sync, &target, offer, previous, pinned)
        };
        let result = outcome(result);
        if result["status"] == "updated" || result["status"] == "unchanged" {
            confirmed.push(&offer.id);
        }
        // Preserve the backup outcome even when another group offers the same name.
        skills
            .entry(offer.name.clone())
            .and_modify(|entry| {
                entry["group_status"] = result["status"].clone();
            })
            .or_insert(result);
    }
    let count = |status: &str| {
        skills
            .values()
            .filter(|item| item["status"] == status)
            .count()
    };
    let saved = count("saved");
    let updated = count("updated");
    let unchanged = count("unchanged");
    // Never send filenames or host diagnostics to the registry.
    let mut issues: BTreeMap<&str, usize> = BTreeMap::new();
    for item in skills.values() {
        for status in ["status", "group_status"]
            .into_iter()
            .filter_map(|key| item[key].as_str())
        {
            if !matches!(status, "saved" | "updated" | "unchanged") {
                let code = if crate::tracked_sync::recognized_issue(status) {
                    status
                } else {
                    "other"
                };
                *issues.entry(code).or_default() += 1;
            }
        }
    }
    let unmatched = mode.groups.len() - plan.matched.len();
    if unmatched > 0 {
        let code = if error.is_some() {
            "group-unavailable"
        } else {
            "group-missing"
        };
        *issues.entry(code).or_default() += unmatched;
    }
    if plan.rejected > 0 {
        *issues.entry("group-rejected").or_default() += plan.rejected;
    }
    let blocked: usize = issues.values().sum();
    let mut summary = json!({"runtime":sync.config.scope,"backup":mode.backup,"catalog_updates":mode.catalog_updates,
        "groups":mode.groups,"saved":saved,"updated":updated,"unchanged":unchanged,"blocked":blocked,
        "pending":plan.pending});
    skipped += filtered.len();
    if mode.include.is_some() {
        summary["selection"] = json!("include");
    } else if mode.exclude.is_some() {
        summary["selection"] = json!("exclude");
    }
    if !issues.is_empty() {
        summary["issues"] = json!(issues);
    }
    if skipped > 0 {
        summary["skipped"] = json!(skipped);
    }
    let mut request = json!({"owner":owner, "summary":summary});
    if !confirmed.is_empty() {
        request["summary"]["confirmed"] = json!(confirmed);
    }
    let report = call::<Value>(&sync.registry, "tracked_sync_report", request, MAX_METADATA);
    Ok(
        json!({"skills":skills, "summary":summary, "skipped":skipped,
        "groups":{"matched":plan.matched,"rejected":plan.rejected,"status":error.unwrap_or("checked")},
        "reported":report.is_ok_and(|row| row["reported_at"].is_string())}),
    )
}
