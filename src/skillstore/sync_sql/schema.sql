CREATE TABLE sync_groups (
    id TEXT PRIMARY KEY, publisher TEXT NOT NULL, agents TEXT NOT NULL, skills TEXT NOT NULL,
    generation TEXT NOT NULL UNIQUE, updated_at TEXT NOT NULL, updated_by TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE sync_shares (
    generation TEXT NOT NULL, name TEXT NOT NULL, revision INTEGER NOT NULL,
    ticket TEXT NOT NULL UNIQUE REFERENCES selected_submissions(id),
    PRIMARY KEY (generation, name, revision)
) WITHOUT ROWID;
CREATE TABLE sync_reports (
    owner TEXT PRIMARY KEY, reported_at TEXT NOT NULL, summary TEXT NOT NULL
) WITHOUT ROWID;
