#![cfg(any(target_os = "linux", target_os = "macos"))]

use serde_json::{json, Value};
use std::{
    fs,
    os::unix::fs::{symlink, MetadataExt, PermissionsExt},
    path::{Path, PathBuf},
    process::{Command, Output},
};

const SKILL: &str = "target-check";
const VERSION: &str = "1.0.0";
const BODY: &str =
    "---\nname: target-check\ndescription: Named project fixture.\n---\nFixture body.\n";

struct Fixture {
    _temp: tempfile::TempDir,
    root: PathBuf,
    project: PathBuf,
}

impl Fixture {
    fn new() -> Self {
        let temp = tempfile::tempdir().unwrap();
        let root = temp.path().canonicalize().unwrap();
        let project = root.join("project");
        fs::create_dir(&project).unwrap();
        Self {
            _temp: temp,
            root,
            project,
        }
    }

    fn cli(&self, args: &[&str]) -> Output {
        self.command(args).output().unwrap()
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_skillstore-rust"));
        cmd.current_dir(&self.root)
            .env_clear()
            .env("HOME", &self.root)
            .env("USER", "fixture")
            .arg("--store")
            .arg(self.root.join("registry"))
            .args(args);
        cmd
    }

    fn named(&self, args: &[&str]) -> Output {
        self.command(args)
            .args(["--harness", "codex", "--scope", "project", "--root"])
            .arg(&self.project)
            .output()
            .unwrap()
    }

    fn reviewed_release(&self) {
        success(self.cli(&["init", "registry", "--reviewer", "reviewer"]));
        let source = self.root.join("source");
        fs::create_dir(&source).unwrap();
        fs::write(source.join("SKILL.md"), BODY).unwrap();
        success(self.cli(&[
            "--actor",
            "author",
            "submit",
            "source",
            VERSION,
            "--source",
            "https://example.invalid/skill",
            "--revision",
            "fixture",
        ]));
        success(self.cli(&[
            "--actor", "reviewer", "review", SKILL, VERSION, "approve", "--note", "Fixture",
        ]));
    }

    fn target(&self) -> PathBuf {
        self.project.join(".agents/skills")
    }
}

fn success(output: Output) -> Value {
    assert!(
        output.status.success(),
        "{}: {}",
        output.status,
        String::from_utf8_lossy(&output.stderr)
    );
    serde_json::from_slice(&output.stdout).unwrap()
}

fn refusal(output: Output, message: &str) {
    assert!(!output.status.success(), "unexpected success: {output:?}");
    let error = String::from_utf8_lossy(&output.stderr);
    assert!(error.contains(message), "{error}");
}

fn entries(path: &Path) -> Vec<String> {
    let mut names = fs::read_dir(path)
        .unwrap()
        .map(|entry| entry.unwrap().file_name().into_string().unwrap())
        .collect::<Vec<_>>();
    names.sort();
    names
}

#[test]
fn fresh_named_project_status_is_read_only() {
    let f = Fixture::new();
    for args in [&["status"][..], &["status", "--no-recover"][..]] {
        assert_eq!(
            success(f.named(args)),
            json!({"target": f.target(), "installed": [], "sessions": {}})
        );
        assert!(entries(&f.project).is_empty());
        assert!(!f.root.join("registry").exists());
    }
}

#[test]
fn fresh_named_project_preview_is_read_only() {
    let f = Fixture::new();
    f.reviewed_release();
    for args in [
        &["preview", SKILL][..],
        &["preview", SKILL, "--no-recover"][..],
    ] {
        let preview = success(f.named(args));
        assert_eq!(preview["current"], Value::Null);
        assert_eq!(preview["release"]["version"], VERSION);
        assert!(entries(&f.project).is_empty());
    }
}

#[test]
fn fresh_named_project_install_creates_exact_target_and_private_sibling() {
    let f = Fixture::new();
    f.reviewed_release();
    assert_eq!(success(f.named(&["install", SKILL]))["version"], VERSION);
    let target = f.target();
    let installed = target.join(SKILL).join("SKILL.md");
    assert_eq!(fs::read_to_string(installed).unwrap(), BODY);
    assert_eq!(entries(&target), [SKILL]);
    assert_eq!(entries(&f.project), [".agents"]);
    let parent = f.project.join(".agents");
    assert_eq!(entries(&parent), [".skillstore-skills", "skills"]);
    let meta = parent.join(".skillstore-skills");
    let project = fs::metadata(&f.project).unwrap();
    // Project was mkdir(0777) under the same umask; public dirs are mkdir(0755).
    let public_mode = project.mode() & 0o755;
    for (path, mode) in [
        (&parent, public_mode),
        (&target, public_mode),
        (&meta, 0o700),
        (&meta.join("lock"), 0o600),
    ] {
        let info = fs::symlink_metadata(path).unwrap();
        assert_eq!(info.uid(), project.uid(), "{}", path.display());
        assert_eq!(
            info.permissions().mode() & 0o7777,
            mode,
            "{}",
            path.display()
        );
    }
    let status = success(f.named(&["status", "--no-recover"]));
    assert_eq!(status["target"], json!(target));
    assert_eq!(status["installed"][0]["version"], VERSION);
    assert_eq!(status["installed"][0]["local"], "clean");
    assert_eq!(
        success(f.cli(&[
            "status",
            "--no-recover",
            "--target",
            target.to_str().unwrap()
        ])),
        status
    );
}

#[test]
fn symlinked_named_parent_target_and_metadata_leave_outside_untouched() {
    let f = Fixture::new();
    f.reviewed_release();
    let outside = f.root.join("outside");
    fs::create_dir(&outside).unwrap();
    let sentinel = outside.join("sentinel");
    fs::write(&sentinel, b"outside sentinel").unwrap();
    let parent = f.project.join(".agents");
    for link in [&parent, &f.target(), &parent.join(".skillstore-skills")] {
        symlink(&outside, link).unwrap();
        for args in [
            &["status"][..],
            &["preview", SKILL][..],
            &["install", SKILL][..],
        ] {
            refusal(f.named(args), "cannot contain symlinks or non-directories");
            assert_eq!(fs::read_link(link).unwrap(), outside);
            assert_eq!(fs::read(&sentinel).unwrap(), b"outside sentinel");
            assert_eq!(entries(&outside), ["sentinel"]);
        }
        fs::remove_file(link).unwrap();
        if link == &parent {
            assert!(entries(&f.project).is_empty());
            fs::create_dir(&parent).unwrap();
        }
        assert!(entries(&parent).is_empty());
    }
}

#[test]
fn first_install_refuses_a_writable_project_without_creating_anything() {
    let f = Fixture::new();
    f.reviewed_release();
    fs::set_permissions(&f.project, fs::Permissions::from_mode(0o777)).unwrap();
    refusal(
        f.named(&["install", SKILL]),
        "caller-owned parent not writable by other users",
    );
    assert!(entries(&f.project).is_empty());
    assert_eq!(success(f.named(&["status"]))["installed"], json!([]));
    assert_eq!(
        success(f.named(&["preview", SKILL]))["current"],
        Value::Null
    );
    assert!(entries(&f.project).is_empty());
}
