import contextlib
import errno
import io
import json
import os
import shutil
import tarfile
import threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import pytest

from skillstore import package as pkg
from skillstore.errors import Conflict, IntegrityError, NotReviewed, PermissionDenied, ValidationFailed
from skillstore.install import Installation
from skillstore.remote import RemoteStore
from skillstore.server import add_token, make_server, revoke_tokens
from skillstore.store import LocalStore, make_actor


def tree(text="Reply with SKILL_VERSION_ONE."):
    return {"SKILL.md": (f"---\nname: receipt-check\ndescription: A harmless receipt check for qualification.\n---\n{text}\n".encode(), False)}


@pytest.fixture
def store(tmp_path):
    return LocalStore.init(tmp_path / "registry", ["reviewer"])


def release(store, version="1.0.0", text="Reply with SKILL_VERSION_ONE."):
    store.submit(pkg.pack(tree(text)), version, make_actor("author"), {"uri":"https://example.org/skills.git","revision":"test-revision"})
    return store.review("receipt-check",version,"approve",make_actor("reviewer"),"Reviewed test fixture")


def test_review_install_update_local_edits_rollback(store,tmp_path):
    release(store)
    dest=Installation(tmp_path/"skills")
    installed=dest.install(store,"receipt-check","1.0.0")
    assert installed["provenance"]["source"]["revision"]=="test-revision"
    release(store,"2.0.0","Reply with SKILL_VERSION_TWO.")
    assert "SKILL_VERSION_TWO" in dest.preview(store,"receipt-check","2.0.0")["diff"]
    (tmp_path/"skills/receipt-check/local.txt").write_text("preserve me")
    with pytest.raises(Conflict): dest.install(store,"receipt-check","2.0.0")
    assert (tmp_path/"skills/receipt-check/local.txt").read_text()=="preserve me"
    (tmp_path/"skills/receipt-check/local.txt").unlink()
    dest.install(store,"receipt-check","2.0.0")
    dest.rollback("receipt-check","1.0.0")
    assert "SKILL_VERSION_ONE" in (tmp_path/"skills/receipt-check/SKILL.md").read_text()
    assert store.verify()["ok"]
    assert len(dest.status()["installed"][0]["history"])==2


def test_unreviewed_self_agent_and_withdrawal_guards(store,tmp_path):
    store.submit(pkg.pack(tree()),"1.0.0",make_actor("author"))
    with pytest.raises(NotReviewed): Installation(tmp_path/"skills").install(store,"receipt-check","1.0.0")
    for actor in (make_actor("author"),make_actor("reviewer","agent")):
        with pytest.raises(PermissionDenied): store.review("receipt-check","1.0.0","approve",actor)
    store.review("receipt-check","1.0.0","approve",make_actor("reviewer"))
    store.withdraw("receipt-check","1.0.0",make_actor("reviewer"),"bad instructions")
    with pytest.raises(NotReviewed): Installation(tmp_path/"skills").install(store,"receipt-check","1.0.0")


def test_preview_refuses_withdrawn_release_like_install(store, tmp_path):
    release(store)
    target = Installation(tmp_path / "skills")
    store.withdraw("receipt-check", "1.0.0", make_actor("reviewer"), "withdrawn fixture")

    with pytest.raises(NotReviewed, match="reviewed"):
        target.preview(store, "receipt-check", "1.0.0")
    with pytest.raises(NotReviewed, match="reviewed"):
        target.install(store, "receipt-check", "1.0.0")
    assert not (tmp_path / "skills" / "receipt-check").exists()


def test_identical_release_provenance_replacement_and_rollback(store, tmp_path):
    files = tree()
    store.submit(pkg.pack(files), "1.0.0", make_actor("author-a"),
                 {"uri": "https://example.org/a.git", "revision": "revision-a"})
    receipt_a = store.review("receipt-check", "1.0.0", "approve", make_actor("reviewer"), "Review A")
    store_b = LocalStore.init(tmp_path / "registry-b", ["reviewer-b"])
    store_b.submit(pkg.pack(files), "1.0.0", make_actor("author-b"),
                   {"uri": "https://example.org/b.git", "revision": "revision-b"})
    receipt_b = store_b.review("receipt-check", "1.0.0", "approve", make_actor("reviewer-b"), "Review B")
    assert receipt_a["digest"] == receipt_b["digest"]
    assert receipt_a["provenance"] != receipt_b["provenance"]
    assert receipt_a["review"] != receipt_b["review"]

    target = Installation(tmp_path / "skills")
    installed_a = target.install(store, "receipt-check", "1.0.0")
    installed_b = target.install(store_b, "receipt-check", "1.0.0")
    assert installed_b["store"] == store_b.location
    assert installed_b["provenance"] == receipt_b["provenance"]
    assert installed_b["review"] == receipt_b["review"]
    after_b = target.status()["installed"][0]
    assert after_b["history"][0]["receipt"]["provenance"] == installed_a["provenance"]
    assert target.install(store_b, "receipt-check", "1.0.0") == {k: v for k, v in after_b.items() if k != "local"}
    assert target.status()["installed"][0]["history"] == after_b["history"]

    restored = target.rollback("receipt-check", "1.0.0")
    assert restored["store"] == store.location
    assert restored["provenance"] == installed_a["provenance"]
    assert restored["review"] == installed_a["review"]
    status = Installation(tmp_path / "skills").status()["installed"][0]
    assert status["store"] == store.location
    assert status["provenance"] == installed_a["provenance"]
    assert [entry["receipt"]["store"] for entry in status["history"]] == [store.location, store_b.location]


def test_proposal_needs_independent_review(store):
    release(store)
    proposal=store.propose(pkg.pack(tree("Reply with PROPOSED.")),"receipt-check",make_actor("worker","agent"),"Clearer response","1.0.0")
    assert store.release("receipt-check")["version"]=="1.0.0"
    with pytest.raises(PermissionDenied): store.decide_proposal(proposal["id"],"accept",make_actor("worker","agent"),version="2.0.0")
    result=store.decide_proposal(proposal["id"],"accept",make_actor("reviewer"),version="2.0.0",note="Reviewed diff")
    assert result["release"]["provenance"]["origin"]["proposal_id"]==proposal["id"]
    assert store.verify()["ok"]


def test_registered_sessions_block_mutation(store,tmp_path):
    release(store);release(store,"2.0.0","New instructions")
    target=Installation(tmp_path/"skills");target.install(store,"receipt-check","1.0.0")
    session=target.session_begin("active harness")
    with pytest.raises(Conflict):target.install(store,"receipt-check","2.0.0")
    reloaded=Installation(tmp_path/"skills")
    assert session["session"] in reloaded.status()["sessions"]
    reloaded.session_end(session["session"])
    reloaded.install(store,"receipt-check","2.0.0")


def test_submit_recovers_after_audit_publication_failure(store, monkeypatch):
    from errno import EIO

    author = make_actor("fixture-author")
    source = {"type": "fixture", "revision": "submitted-revision"}
    release_path = store.root / "skills/receipt-check/versions/1.0.0"
    replace = os.replace

    def fail_audit_publish(src, dst, *args, **kwargs):
        if Path(dst) == store.root / "audit.jsonl":
            raise OSError(EIO, "injected audit publication failure")
        return replace(src, dst, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_audit_publish)
        with pytest.raises(OSError, match="injected audit publication failure"):
            store.submit(pkg.pack(tree()), "1.0.0", author, source, "Original changelog")
    assert not release_path.exists()
    assert (store.root / ".transaction.json").is_file()
    assert not store.audit(subject="receipt-check@1.0.0")

    reopened = LocalStore(store.root)
    release = reopened.release("receipt-check", "1.0.0")
    assert release["status"] == "pending"
    assert release["provenance"]["submitted_by"] == author
    assert release["provenance"]["source"] == source
    assert release["changelog"] == "Original changelog"
    assert reopened.verify()["ok"]
    assert not (store.root / ".transaction.json").exists()
    events = LocalStore(store.root).audit(subject="receipt-check@1.0.0")
    assert [(event["action"], event["details"]) for event in events] == [
        ("version.submitted", {"digest": release["digest"], "source": source}),
    ]
    with pytest.raises(Conflict):
        reopened.submit(pkg.pack(tree("Unrelated replacement.")), "1.0.0", author)


def test_submit_stops_replay_until_visible_audit_is_dirsynced(store, monkeypatch):
    author = make_actor("audit-fsync-author")
    release_path = store.root / "skills/receipt-check/versions/1.0.0"

    def fail_audit_sync(*args):
        raise OSError("injected audit directory fsync failure")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_sync_audit_directory", fail_audit_sync)
        with pytest.raises(OSError, match="audit directory fsync failure"):
            store.submit(pkg.pack(tree()), "1.0.0", author)
    journal = store.root / ".transaction.json"
    assert journal.is_file()
    assert not release_path.exists()
    assert [event["action"] for event in store.audit(subject="receipt-check@1.0.0")] == ["version.submitted"]

    with monkeypatch.context() as patch:
        patch.setattr(LocalStore, "_sync_audit_directory", fail_audit_sync)
        with pytest.raises(OSError, match="audit directory fsync failure"):
            LocalStore(store.root)
    assert journal.is_file()
    assert not release_path.exists()

    reopened = LocalStore(store.root)
    assert reopened.release("receipt-check", "1.0.0")["status"] == "pending"
    assert not journal.exists()
    assert len(reopened.audit(subject="receipt-check@1.0.0")) == 1


def test_submit_replays_visible_journal_only_after_dirsync(store, monkeypatch):
    author = make_actor("journal-fsync-author")

    def fail_journal_sync(phase):
        if phase in ("journal", "journal-replay"):
            raise OSError("injected submission journal directory fsync failure")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_sync_submission_root", fail_journal_sync)
        with pytest.raises(OSError, match="submission journal directory fsync failure"):
            store.submit(pkg.pack(tree()), "1.0.0", author)
    journal_path = store.root / ".transaction.json"
    journal = json.loads(journal_path.read_text())
    assert "events" not in journal and "records" not in journal
    assert (store.root / journal["stage"]).is_dir()
    assert not (store.root / "skills/receipt-check/versions/1.0.0").exists()
    assert not store.audit(subject="receipt-check@1.0.0")

    with monkeypatch.context() as patch:
        patch.setattr(LocalStore, "_sync_submission_root", lambda self, phase: fail_journal_sync(phase))
        with pytest.raises(OSError, match="submission journal directory fsync failure"):
            LocalStore(store.root)
    assert journal_path.is_file()
    assert not store.audit(subject="receipt-check@1.0.0")

    reopened = LocalStore(store.root)
    assert reopened.release("receipt-check", "1.0.0")["status"] == "pending"
    assert not journal_path.exists()
    assert len(reopened.audit(subject="receipt-check@1.0.0")) == 1


def test_submit_recovers_after_rename_before_parent_durability(store, monkeypatch):
    author = make_actor("rename-fsync-author")
    release_path = store.root / "skills/receipt-check/versions/1.0.0"
    real_sync = store._sync_submission_root

    def fail_post_rename(phase):
        if phase == "publish-source":
            raise OSError("injected post-rename source directory fsync failure")
        return real_sync(phase)

    with monkeypatch.context() as patch:
        patch.setattr(store, "_sync_submission_root", fail_post_rename)
        with pytest.raises(OSError, match="post-rename source directory fsync failure"):
            store.submit(pkg.pack(tree()), "1.0.0", author)
    assert release_path.is_dir()
    assert (store.root / ".transaction.json").is_file()
    assert len(store.audit(subject="receipt-check@1.0.0")) == 1

    reopened = LocalStore(store.root)
    assert reopened.release("receipt-check", "1.0.0")["status"] == "pending"
    assert not (store.root / ".transaction.json").exists()
    assert len(reopened.audit(subject="receipt-check@1.0.0")) == 1
    assert reopened.verify()["ok"]


def test_submit_dangling_destination_collision_preserves_intent_and_stage(store, monkeypatch):
    import skillstore.store as store_module

    author = make_actor("collision-author")
    journal_path = store.root / ".transaction.json"
    real_rename = store_module.rename_noreplace

    def collide_with_dangling_symlink(src_fd, src, dst_fd, dst):
        if dst == "1.0.0":
            os.symlink("/nonexistent/skillstore-collision", dst, dir_fd=dst_fd)
        return real_rename(src_fd, src, dst_fd, dst)

    with monkeypatch.context() as patch:
        patch.setattr(store_module, "rename_noreplace", collide_with_dangling_symlink)
        with pytest.raises(Conflict):
            store.submit(pkg.pack(tree()), "1.0.0", author)
    journal = json.loads(journal_path.read_text())
    release_path = store.root / "skills/receipt-check/versions/1.0.0"
    assert release_path.is_symlink()
    assert os.readlink(release_path) == "/nonexistent/skillstore-collision"
    assert (store.root / journal["stage"]).is_dir()
    assert journal_path.is_file()
    assert len(store.audit(subject="receipt-check@1.0.0")) == 1
    with pytest.raises((Conflict, IntegrityError)):
        LocalStore(store.root)
    assert release_path.is_symlink()
    assert (store.root / journal["stage"]).is_dir()


def test_recovery_refuses_identical_release_with_different_directory_identity(store, monkeypatch):
    import skillstore.store as store_module

    real_rename = store_module.rename_noreplace
    release_path = store.root / "skills/receipt-check/versions/1.0.0"
    journal_path = store.root / ".transaction.json"
    parked = store.root / ".fixture-original"

    def install_identical_collision(src_fd, src, dst_fd, dst):
        if dst == "1.0.0":
            stage = store.root / src.rstrip("/")
            shutil.copytree(stage, release_path)
            stage.rename(parked)
            raise FileExistsError(errno.EEXIST, "fixture destination collision")
        return real_rename(src_fd, src, dst_fd, dst)

    with monkeypatch.context() as patch:
        patch.setattr(store_module, "rename_noreplace", install_identical_collision)
        with pytest.raises(Conflict):
            store.submit(pkg.pack(tree()), "1.0.0", make_actor("fixture-author"))

    intent = journal_path.read_bytes()
    audit = (store.root / "audit.jsonl").read_bytes()
    assert (parked / "release.json").read_bytes() == (release_path / "release.json").read_bytes()
    assert parked.stat().st_ino != release_path.stat().st_ino
    with pytest.raises(IntegrityError, match="directory identity"):
        LocalStore(store.root)
    assert journal_path.read_bytes() == intent
    assert (store.root / "audit.jsonl").read_bytes() == audit
    assert parked.is_dir() and release_path.is_dir()


def test_submit_does_not_publish_source_symlink_swapped_at_rename(store, monkeypatch):
    import skillstore.store as store_module

    real_rename = store_module.rename_noreplace
    release_path = store.root / "skills/receipt-check/versions/1.0.0"
    journal_path = store.root / ".transaction.json"
    parked = store.root / ".fixture-original"

    def substitute_stage(src_fd, src, dst_fd, dst):
        if dst == "1.0.0":
            stage = store.root / src.rstrip("/")
            stage.rename(parked)
            stage.symlink_to(parked, target_is_directory=True)
        return real_rename(src_fd, src, dst_fd, dst)

    with monkeypatch.context() as patch:
        patch.setattr(store_module, "rename_noreplace", substitute_stage)
        with pytest.raises((IntegrityError, OSError)):
            store.submit(pkg.pack(tree()), "1.0.0", make_actor("fixture-author"))

    assert not os.path.lexists(release_path)
    intent = journal_path.read_bytes()
    stage = store.root / json.loads(intent)["stage"]
    assert stage.is_symlink() and parked.is_dir()
    with pytest.raises(IntegrityError):
        LocalStore(store.root)
    assert journal_path.read_bytes() == intent
    assert not os.path.lexists(release_path)


def test_submit_stage_drift_preserves_closed_intent(store, monkeypatch):
    author = make_actor("drift-author")
    real_replace = os.replace

    def fail_audit_publish(src, dst, *args, **kwargs):
        if Path(dst) == store.root / "audit.jsonl":
            raise OSError("injected audit publication failure")
        return real_replace(src, dst, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_audit_publish)
        with pytest.raises(OSError, match="audit publication failure"):
            store.submit(pkg.pack(tree()), "1.0.0", author)
    journal_path = store.root / ".transaction.json"
    journal = json.loads(journal_path.read_text())
    unexpected = store.root / journal["stage"] / "package" / "unexpected-empty"
    unexpected.mkdir()

    with pytest.raises(IntegrityError, match="unexpected entry"):
        LocalStore(store.root)
    assert journal_path.is_file()
    assert unexpected.is_dir()
    assert not (store.root / "skills/receipt-check/versions/1.0.0").exists()
    assert not store.audit(subject="receipt-check@1.0.0")


def _large_manifest_tree():
    files = tree()
    prefix = "/".join(["references"] + ["x" * 180] * 12)
    files.update({f"{prefix}/file-{index:03d}.txt": (b"x", False) for index in range(pkg.MAX_FILES - 1)})
    return files


def test_submit_recovers_valid_package_with_large_metadata(store, monkeypatch):
    files = _large_manifest_tree()
    author = make_actor("fixture-author")
    changelog = "a" * (1024 * 1024)
    replace = os.replace

    def fail_audit(src, dst, *args, **kwargs):
        if Path(dst) == store.root / "audit.jsonl":
            raise OSError("fixture audit interruption")
        return replace(src, dst, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_audit)
        with pytest.raises(OSError, match="fixture audit interruption"):
            store.submit(pkg.pack(files), "1.0.0", author, changelog=changelog)
    journal_path = store.root / ".transaction.json"
    raw = journal_path.read_bytes()
    assert len(raw) < 1024
    stage = store.root / json.loads(raw)["stage"]
    assert (stage / "release.json").stat().st_size > 1024 * 1024
    assert not (store.root / "skills/receipt-check/versions/1.0.0").exists()
    recovered = LocalStore(store.root)
    assert recovered.release("receipt-check", "1.0.0")["changelog"] == changelog
    assert pkg.unpack(recovered.package("receipt-check", "1.0.0")) == files
    assert recovered.verify()["ok"]
    assert not journal_path.exists()
    assert len(recovered.audit(subject="receipt-check@1.0.0")) == 1


def test_replays_large_legacy_review_journal(store, monkeypatch):
    files = _large_manifest_tree()
    author = make_actor("fixture-author")
    # The original submission writer is still used by other publication
    # paths. Use its exact release record to model the predecessor registry.
    release = store._write_release("receipt-check", "1.0.0", files, pkg.require_valid(files),
                                   author, None, "", origin={"type": "submission"})
    store._audit(author, "version.submitted", "receipt-check@1.0.0", {
        "digest": release["digest"], "source": release["provenance"]["source"],
    })

    def stop_audit(*args, **kwargs):
        raise OSError("fixture review interruption")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_audit", stop_audit)
        with pytest.raises(OSError, match="fixture review interruption"):
            store.review("receipt-check", "1.0.0", "approve", make_actor("reviewer"))
    journal = store.root / ".transaction.json"
    assert journal.stat().st_size > 1024 * 1024
    assert set(json.loads(journal.read_bytes())) == {"events", "records"}
    reopened = LocalStore(store.root)
    assert reopened.release("receipt-check", "1.0.0")["status"] == "reviewed"
    assert reopened.verify()["ok"]
    assert not journal.exists()


def test_submit_accepts_deep_valid_package_paths(store):
    files = tree()
    files["references/" + "d/" * 65 + "note.txt"] = (b"fixture", False)
    release = store.submit(pkg.pack(files), "1.0.0", make_actor("fixture-author"))
    assert store.verify()["ok"]
    assert release["files"] == pkg.manifest(files)


@pytest.mark.parametrize("change", ["metadata-bytes", "journal-version", "journal-duplicate-key"])
def test_submit_refuses_mismatched_recovery_authority(store, monkeypatch, change):
    replace = os.replace

    def stop_audit(src, dst, *args, **kwargs):
        if Path(dst) == store.root / "audit.jsonl":
            raise OSError("fixture audit interruption")
        return replace(src, dst, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", stop_audit)
        with pytest.raises(OSError, match="fixture audit interruption"):
            store.submit(pkg.pack(tree()), "1.0.0", make_actor("fixture-author"))
    journal_path = store.root / ".transaction.json"
    raw = journal_path.read_bytes()
    journal = json.loads(raw)
    metadata_path = store.root / journal["stage"] / "release.json"
    if change == "metadata-bytes":
        # The serialized metadata must match, even if JSON decoding would
        # yield exactly the same record.
        metadata = metadata_path.read_bytes()
        assert metadata.endswith(b"\n")
        metadata_path.write_bytes(metadata[:-1] + b" ")
    elif change == "journal-version":
        journal["journal_version"] += 1
        journal_path.write_text(json.dumps(journal))
    else:
        journal_path.write_bytes(raw.replace(b"{", b'{"journal_version": 1,', 1))
    before = (journal_path.read_bytes(), metadata_path.read_bytes(), (store.root / "audit.jsonl").read_bytes())
    with pytest.raises(IntegrityError):
        LocalStore(store.root)
    assert (journal_path.read_bytes(), metadata_path.read_bytes(), (store.root / "audit.jsonl").read_bytes()) == before
    assert not (store.root / "skills/receipt-check/versions/1.0.0").exists()


def test_ordinary_submit_leaves_no_pending_intent_or_stage(store):
    release = store.submit(pkg.pack(tree()), "1.0.0", make_actor("ordinary-author"))
    assert release["status"] == "pending"
    assert not (store.root / ".transaction.json").exists()
    assert not list(store.root.glob(".submit-*"))
    assert [event["action"] for event in store.audit(subject="receipt-check@1.0.0")] == ["version.submitted"]


def test_audit_failure_cannot_publish_reviewed_state(store,monkeypatch):
    store.submit(pkg.pack(tree()),"1.0.0",make_actor("author"))
    def fail(*args,**kwargs): raise OSError("fault: audit unavailable")
    monkeypatch.setattr(store,"_audit",fail)
    with pytest.raises(OSError):store.review("receipt-check","1.0.0","approve",make_actor("reviewer"))
    assert store.release("receipt-check","1.0.0")["status"]=="pending"
    recovered=LocalStore(store.root)
    assert recovered.release("receipt-check","1.0.0")["status"]=="reviewed"
    assert recovered.verify()["ok"]
    assert sum(e["action"]=="version.approved" for e in recovered.audit())==1


@pytest.mark.parametrize("failed_barrier", ["audit", "registry"])
def test_review_replay_sync_failure_preserves_pending_release_and_journal(store, monkeypatch, failed_barrier):
    store.submit(pkg.pack(tree()), "1.0.0", make_actor("author"))
    audit = store.root / "audit.jsonl"
    pending = store.root / "skills/receipt-check/versions/1.0.0/release.json"
    journal = store.root / ".transaction.json"
    pending_bytes = pending.read_bytes()
    prior_audit = audit.read_bytes()
    real_fsync = os.fsync

    def fail_sync(path, call, *, after_audit_publish=False):
        target = path.stat()

        def fsync(fd):
            current = os.fstat(fd)
            if os.path.samestat(current, target) and (not after_audit_publish or audit.read_bytes() != prior_audit):
                raise OSError(errno.EIO, "injected sync failure")
            return real_fsync(fd)

        with monkeypatch.context() as patch:
            patch.setattr(os, "fsync", fsync)
            with pytest.raises(OSError, match="injected sync failure"):
                call()

    fail_sync(store.root, lambda: store.review("receipt-check", "1.0.0", "approve", make_actor("reviewer")),
              after_audit_publish=True)
    journal_bytes = journal.read_bytes()
    audit_bytes = audit.read_bytes()
    assert pending.read_bytes() == pending_bytes
    assert audit_bytes.startswith(prior_audit)
    assert sum(e["action"] == "version.approved" for e in store.audit()) == 1

    fail_sync(audit if failed_barrier == "audit" else store.root, lambda: LocalStore(store.root))
    assert pending.read_bytes() == pending_bytes
    assert journal.read_bytes() == journal_bytes
    assert audit.read_bytes() == audit_bytes

    recovered = LocalStore(store.root)
    assert recovered.release("receipt-check", "1.0.0")["status"] == "reviewed"
    assert recovered.verify()["ok"]
    assert not journal.exists()
    assert audit.read_bytes() == audit_bytes
    assert LocalStore(store.root).verify()["ok"]
    assert audit.read_bytes() == audit_bytes


def test_install_recovery_after_old_tree_renamed(store,tmp_path,monkeypatch):
    import skillstore.install as install
    release(store); release(store,"2.0.0","Updated instructions")
    target=Installation(tmp_path/"skills");target.install(store,"receipt-check","1.0.0")
    real_replace=install.os.replace
    def fail(source,dest):
        if str(source).split('/')[-1].startswith("stage-"):
            raise OSError("fault: power loss before new tree publish")
        return real_replace(source,dest)
    with monkeypatch.context() as m:
        m.setattr(install.os,"replace",fail)
        with pytest.raises(OSError):target.install(store,"receipt-check","2.0.0")
    recovered=Installation(tmp_path/"skills")
    assert recovered.status()["installed"][0]["version"]=="2.0.0"
    recovered.rollback("receipt-check","1.0.0")
    assert recovered.status()["installed"][0]["local"]=="clean"


def test_unowned_and_symlink_targets_preserved(store,tmp_path):
    release(store)
    target=tmp_path/"skills";target.mkdir()
    (target/"receipt-check").mkdir();(target/"receipt-check/owned.txt").write_text("mine")
    with pytest.raises(Conflict):Installation(target).install(store,"receipt-check","1.0.0")
    link=tmp_path/"linked";link.symlink_to(target,target_is_directory=True)
    with pytest.raises(Conflict):Installation(link)


def test_concurrent_version_submission_has_one_winner(store):
    def submit(_):
        try:LocalStore(store.root).submit(pkg.pack(tree()),"1.0.0",make_actor("author"));return "created"
        except Conflict:return "conflict"
    with ThreadPoolExecutor(max_workers=4) as pool: results=list(pool.map(submit,range(4)))
    assert results.count("created")==1
    assert store.verify()["ok"]


def test_http_identity_revocation_and_spoofing(store):
    writer=add_token(store.root,"worker","agent")
    reviewer=add_token(store.root,"reviewer")
    httpd=make_server(str(store.root),port=int(os.environ.get("SKILLSTORE_TEST_PORT","0")),require_token_for_read=True,quiet=True)
    thread=threading.Thread(target=httpd.serve_forever,daemon=True);thread.start()
    try:
        url=f"http://127.0.0.1:{httpd.server_port}"
        with pytest.raises(PermissionDenied):RemoteStore(url).info()
        client=RemoteStore(url,writer)
        client.submit(pkg.pack(tree()),"1.0.0")
        with pytest.raises(PermissionDenied):client.review("receipt-check","1.0.0","approve")
        with pytest.raises(Exception):client._call("review",name="receipt-check",version="1.0.0",decision="approve",actor="reviewer")
        r=RemoteStore(url,reviewer).review("receipt-check","1.0.0","approve")
        assert r["review"]["authenticated"] is True
        revoke_tokens(store.root,"worker")
        with pytest.raises(PermissionDenied):client.info()
    finally:httpd.shutdown();httpd.server_close();thread.join()


@pytest.mark.parametrize("path",["../escape","/absolute","a//b","a/./b","a\\b","a\nb"])
def test_noncanonical_archive_paths_rejected(path):
    with pytest.raises(ValidationFailed):pkg._check_relpath(path)


def test_archive_duplicates_and_symlinks_rejected():
    for kind in ("duplicate","symlink"):
        data=io.BytesIO()
        with tarfile.open(fileobj=data,mode="w:gz") as tar:
            for _ in range(2 if kind=="duplicate" else 1):
                entry=tarfile.TarInfo("SKILL.md")
                if kind=="symlink":entry.type=tarfile.SYMTYPE;entry.linkname="/etc/passwd"
                else:entry.size=1
                tar.addfile(entry,io.BytesIO(b"x"))
        with pytest.raises(ValidationFailed):pkg.unpack(data.getvalue())


def test_payload_and_rename_are_durable_before_receipt(store,tmp_path,monkeypatch):
    import skillstore.install as module
    release(store);release(store,"2.0.0","New instructions")
    target=Installation(tmp_path/"skills");target.install(store,"receipt-check","1.0.0")
    events=[]
    real_sync=pkg.sync_directory;real_replace=module.os.replace;real_write=module.write_json
    def sync(path):events.append(("sync",str(path)));real_sync(path)
    def rename(source,dest):events.append(("rename",str(source),str(dest)));real_replace(source,dest)
    def metadata(path,data):events.append(("metadata",str(path)));real_write(path,data)
    monkeypatch.setattr(pkg,"sync_directory",sync)
    monkeypatch.setattr(module.os,"replace",rename)
    monkeypatch.setattr(module,"write_json",metadata)
    target.install(store,"receipt-check","2.0.0")
    journal=next(i for i,e in enumerate(events) if e==("metadata",str(target.meta/"transaction.json")))
    assert any(e[0]=="sync" and Path(e[1]).name.startswith("stage-") for e in events[:journal])
    new_tree=next(i for i,e in enumerate(events) if e[0]=="rename" and Path(e[1]).name.startswith("stage-"))
    receipt=next(i for i,e in enumerate(events) if e==("metadata",str(target.meta/"state.json")))
    assert ("sync",str(target.meta)) in events[new_tree+1:receipt]
    assert ("sync",str(target.root)) in events[new_tree+1:receipt]


def test_mcp_safety_hints_describe_effects():
    from skillstore.mcp import TOOLS
    hints={t["name"]:t["annotations"] for t in TOOLS}
    assert hints["skillstore_install"]["destructiveHint"]
    assert hints["skillstore_rollback"]["destructiveHint"]
    assert hints["skillstore_search"]["openWorldHint"]
    assert not hints["skillstore_status"]["readOnlyHint"]


def test_first_skill_and_nested_store_ancestors_are_durable(tmp_path,monkeypatch):
    synced=[]
    real=pkg.sync_directory
    def sync(path):synced.append(Path(path));real(path)
    monkeypatch.setattr(pkg,"sync_directory",sync)
    root=tmp_path/"new-parent/deeper/registry"
    store=LocalStore.init(root,["reviewer"])
    release(store)
    for expected in [tmp_path,tmp_path/"new-parent",tmp_path/"new-parent/deeper",root,root/"skills",root/"skills/receipt-check",root/"skills/receipt-check/versions"]:
        assert expected in synced,expected
    assert store.verify()["ok"]
