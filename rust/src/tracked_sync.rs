//! Private sync policy and receipts. Every operation is authorized by RPC
//! dispatch. A group defines automatic delivery of individually reviewed,
//! immutable packages. It does not grant access to any source library.

use crate::{
    access_tokens::registered_agents,
    rpc_dispatch::RpcError,
    submission::timestamp,
    tracked_schema::{
        owner_id, revision_number, selected_exists, skill_name, ticket, Audience, TrackedLibrary,
        TrackedReadError, MAX_ROWS_PER_PAGE,
    },
    tracked_write::{new_ticket, open_writer, submit_in_transaction, transaction, SubmitRequest},
    validation::MAX_NAME,
};
use rusqlite::{params, Connection, OptionalExtension, Transaction};
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use serde_json::{json, Map, Value};
use std::{collections::BTreeMap, path::Path, sync::LazyLock};

const SCHEMA: &str = include_str!("../sync_sql/schema.sql");
const DIRECTORY: &str = include_str!("../sync_sql/directory.sql");
const OFFERS: &str = include_str!("../sync_sql/offers.sql");
const PROGRESS: &str = include_str!("../sync_sql/progress.sql");
const CONFIRMATIONS: &str = include_str!("../sync_sql/confirmations.sql");
const WITHDRAW: &str = include_str!("../sync_sql/withdraw.sql");
const STALE: &str = "group changed, reload groups and try again";
type Result<T> = std::result::Result<T, RpcError>;
type Params = Map<String, Value>;

impl From<rusqlite::Error> for RpcError {
    fn from(err: rusqlite::Error) -> Self {
        TrackedReadError::Sql(err).into()
    }
}

fn parse<T: DeserializeOwned>(params: &Params) -> Result<T> {
    serde_json::from_value(Value::Object(params.clone()))
        .map_err(|_| RpcError::usage("invalid agent sync parameters"))
}

fn encoded<T: Serialize>(value: &T) -> Result<String> {
    serde_json::to_string(value).map_err(|_| RpcError::internal())
}

fn tables(db: &Connection, create: bool) -> Result<bool> {
    let mut count = 0;
    let definitions = SCHEMA.trim().trim_end_matches(';').split(";\n");
    for sql in definitions.clone() {
        let name = sql.split_ascii_whitespace().nth(2).unwrap();
        let found: Option<String> = db
            .query_row("SELECT sql FROM sqlite_schema WHERE name=?1", [name], |r| {
                r.get(0)
            })
            .optional()?;
        if let Some(schema) = found {
            if !schema
                .split_ascii_whitespace()
                .eq(sql.split_ascii_whitespace())
            {
                return Err(TrackedReadError::Schema.into());
            }
            count += 1;
        }
    }
    if count == definitions.count() {
        return Ok(true);
    }
    if count != 0 {
        return Err(TrackedReadError::Schema.into());
    }
    if create {
        db.execute_batch(SCHEMA)?;
    }
    Ok(create)
}

fn slug(value: &str) -> Result<()> {
    skill_name(value)?;
    if value.len() > MAX_NAME {
        return Err(RpcError::usage(
            "group and skill names must be at most 64 characters",
        ));
    }
    Ok(())
}

fn names(items: &mut [String], min: usize, max: usize) -> Result<()> {
    if !(min..=max).contains(&items.len()) {
        return Err(RpcError::usage("invalid number of group or skill names"));
    }
    for item in items.iter() {
        slug(item)?;
    }
    items.sort();
    if items.windows(2).any(|pair| pair[0] == pair[1]) {
        return Err(RpcError::usage("duplicate group or skill name"));
    }
    Ok(())
}

pub(crate) fn recognized_issue(code: &str) -> bool {
    static REASONS: LazyLock<BTreeMap<String, Value>> = LazyLock::new(|| {
        serde_json::from_str(include_str!("../web_assets/sync-issues.json"))
            .expect("valid embedded sync issue vocabulary")
    });
    REASONS.contains_key(code)
}

fn zero(value: &u32) -> bool {
    *value == 0
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Report {
    runtime: String,
    backup: bool,
    catalog_updates: bool,
    groups: Vec<String>,
    saved: u32,
    updated: u32,
    unchanged: u32,
    blocked: u32,
    pending: u32,
    #[serde(default, skip_serializing_if = "zero")]
    skipped: u32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    selection: Option<String>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    issues: BTreeMap<String, u32>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    confirmed: Vec<String>,
}

impl Report {
    fn validate(&mut self) -> Result<()> {
        if !matches!(
            self.runtime.as_str(),
            "hermes-profile" | "openclaw-profile" | "openclaw-workspace" | "harness-profile"
        ) || !matches!(
            self.selection.as_deref(),
            None | Some("include" | "exclude")
        ) || [
            self.saved,
            self.updated,
            self.unchanged,
            self.blocked,
            self.pending,
            self.skipped,
        ]
        .iter()
        .any(|n| *n > 1_000_000)
        {
            return Err(RpcError::usage("invalid sync summary"));
        }
        if !self.issues.is_empty()
            && (self
                .issues
                .iter()
                .any(|(code, count)| !recognized_issue(code) || *count == 0)
                || self
                    .issues
                    .values()
                    .map(|&value| u64::from(value))
                    .sum::<u64>()
                    != u64::from(self.blocked))
        {
            return Err(RpcError::usage("invalid sync issue counts"));
        }
        names(&mut self.groups, 0, 16)?;
        self.confirmed.sort();
        if self.confirmed.len() > 32 * self.groups.len()
            || self.confirmed.len() > (self.updated + self.unchanged) as usize
            || self.confirmed.windows(2).any(|pair| pair[0] == pair[1])
            || self.confirmed.iter().any(|id| {
                !id.strip_prefix("selected-")
                    .is_some_and(|value| ticket(value).is_ok())
            })
        {
            return Err(RpcError::usage("invalid sync confirmations"));
        }
        Ok(())
    }

    // Match approved tickets only for group status. Neither the directory
    // nor the individual profile needs to return these IDs.
    fn public(mut self) -> Self {
        self.confirmed.clear();
        self
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct DirectoryRequest {
    after_owner: Option<String>,
}

fn directory(root: &Path, request: DirectoryRequest) -> Result<Value> {
    let after = request
        .after_owner
        .as_deref()
        .map(owner_id)
        .transpose()?
        .unwrap_or("");
    let registered = registered_agents(root).map_err(|_| RpcError::internal())?;
    let Some(db) = TrackedLibrary::open(root)?.db else {
        let agents: Vec<_> = registered
            .into_iter()
            .filter(|owner| owner.as_str() > after)
            .take(MAX_ROWS_PER_PAGE as usize)
            .map(|owner| {
                json!({"owner": owner, "registered":true, "skills":0, "revisions":0,
                "last_saved":null, "assigned":0, "reported_at":null, "summary":null})
            })
            .collect();
        return Ok(Value::Array(agents));
    };
    let assigned = if selected_exists(&db)? {
        "SELECT j.value AS owner, COUNT(*) AS assignments FROM selected_submissions s,
            json_each(s.agents) j WHERE s.status='reviewed' GROUP BY j.value"
    } else {
        "SELECT NULL AS owner, 0 AS assignments WHERE 0"
    };
    let reports = if tables(&db, false)? {
        "SELECT * FROM sync_reports"
    } else {
        "SELECT NULL AS owner, NULL AS reported_at, NULL AS summary WHERE 0"
    };
    let sql = DIRECTORY
        .replace("{assigned}", assigned)
        .replace("{reports}", reports);
    let mut query = db.prepare(&sql)?;
    let mut rows = query.query(params![
        encoded(&registered)?,
        after,
        after,
        MAX_ROWS_PER_PAGE
    ])?;
    let mut output = Vec::new();
    while let Some(row) = rows.next()? {
        let summary = row
            .get::<_, Option<String>>(7)?
            .map(|raw| {
                let mut report: Report =
                    serde_json::from_str(&raw).map_err(|_| TrackedReadError::InvalidRow)?;
                report.validate()?;
                Ok::<_, RpcError>(report.public())
            })
            .transpose()?;
        output.push(
            json!({"owner": row.get::<_,String>(0)?, "registered":row.get::<_,bool>(1)?,
            "skills":row.get::<_,i64>(2)?, "revisions":row.get::<_,i64>(3)?,
            "last_saved":row.get::<_,Option<String>>(4)?, "assigned":row.get::<_,i64>(5)?,
            "reported_at":row.get::<_,Option<String>>(6)?, "summary":summary}),
        );
    }
    Ok(Value::Array(output))
}

#[derive(Serialize)]
struct Group {
    id: String,
    publisher: String,
    agents: Vec<String>,
    skills: Vec<String>,
    generation: String,
    updated_at: String,
    updated_by: String,
}

fn groups(db: &Connection) -> Result<Vec<Group>> {
    if !tables(db, false)? {
        return Ok(vec![]);
    }
    let mut query = db.prepare("SELECT * FROM sync_groups ORDER BY id LIMIT 129")?;
    let mut rows = query.query([])?;
    let mut output = Vec::new();
    while let Some(row) = rows.next()? {
        let agents: String = row.get(2)?;
        let skills: String = row.get(3)?;
        let mut group = Group {
            id: row.get(0)?,
            publisher: row.get(1)?,
            agents: serde_json::from_str(&agents).map_err(|_| TrackedReadError::InvalidRow)?,
            skills: serde_json::from_str(&skills).map_err(|_| TrackedReadError::InvalidRow)?,
            generation: row.get(4)?,
            updated_at: row.get(5)?,
            updated_by: row.get(6)?,
        };
        slug(&group.id)?;
        owner_id(&group.publisher)?;
        ticket(&group.generation)?;
        names(&mut group.skills, 1, 32)?;
        if Audience::new(group.agents.clone())?.encoded() != agents
            || encoded(&group.skills)? != skills
            || group.agents.contains(&group.publisher)
            || output.len() >= 128
        {
            return Err(TrackedReadError::InvalidRow.into());
        }
        output.push(group);
    }
    Ok(output)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SaveGroup {
    id: String,
    publisher: String,
    agents: Vec<String>,
    skills: Vec<String>,
    expected_generation: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct GroupVersion {
    id: String,
    expected_generation: String,
}

fn save(root: &Path, operator: &str, mut edit: SaveGroup) -> Result<Value> {
    slug(&edit.id)?;
    owner_id(operator)?;
    owner_id(&edit.publisher)?;
    names(&mut edit.skills, 1, 32)?;
    edit.agents.sort();
    let audience = Audience::new(edit.agents.clone())?;
    let registered = registered_agents(root).map_err(|_| RpcError::internal())?;
    if edit.agents.contains(&edit.publisher)
        || !registered.contains(&edit.publisher)
        || edit.agents.iter().any(|a| !registered.contains(a))
    {
        return Err(RpcError::usage(
            "select a registered publisher and distinct registered recipients",
        ));
    }
    let mut db = open_writer(root)?;
    let tx = transaction(&mut db)?;
    tables(&tx, true)?;
    let existing = groups(&tx)?;
    let current = existing.iter().find(|item| item.id == edit.id);
    if current.map(|item| &item.generation) != edit.expected_generation.as_ref() {
        return Err(RpcError::conflict(STALE));
    }
    if current.is_none() && existing.len() >= 128 {
        return Err(RpcError::conflict("group limit reached"));
    }
    for group in &existing {
        if group.id == edit.id {
            if group.publisher == edit.publisher
                && group.agents == edit.agents
                && group.skills == edit.skills
            {
                return Ok(json!(group));
            }
        } else if group.agents.iter().any(|a| edit.agents.contains(a))
            && group.skills.iter().any(|name| edit.skills.contains(name))
        {
            return Err(RpcError::conflict(
                "a recipient already receives this skill from another group",
            ));
        }
    }
    let updated = Group {
        id: edit.id,
        publisher: edit.publisher,
        agents: edit.agents,
        skills: edit.skills,
        generation: new_ticket()?,
        updated_at: timestamp(),
        updated_by: operator.into(),
    };
    if let Some(group) = current {
        if selected_exists(&tx)? {
            tx.execute(WITHDRAW, params![updated.updated_at, group.generation])?;
        }
    }
    tx.execute(
        "INSERT OR REPLACE INTO sync_groups VALUES (?1,?2,?3,?4,?5,?6,?7)",
        params![
            updated.id,
            updated.publisher,
            audience.encoded(),
            encoded(&updated.skills)?,
            updated.generation,
            updated.updated_at,
            updated.updated_by
        ],
    )?;
    tx.commit()?;
    Ok(json!(updated))
}

fn report(db: &Connection, owner: &str) -> Result<Option<(String, Report)>> {
    let row: Option<(String, String)> = db
        .query_row(
            "SELECT reported_at,summary FROM sync_reports WHERE owner=?1",
            [owner],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    row.map(|(time, raw)| {
        let mut summary: Report =
            serde_json::from_str(&raw).map_err(|_| TrackedReadError::InvalidRow)?;
        summary.validate()?;
        Ok((time, summary))
    })
    .transpose()
}

pub(crate) fn status(root: &Path, owner: &str) -> Result<Value> {
    owner_id(owner)?;
    if let Some(db) = TrackedLibrary::open(root)?.db {
        if tables(&db, false)? {
            if let Some((at, summary)) = report(&db, owner)? {
                return Ok(json!({"owner":owner,"reported_at":at,"summary":summary.public()}));
            }
        }
    }
    Ok(json!({"owner":owner,"reported_at":null,"summary":null}))
}

fn group_status(root: &Path, version: GroupVersion) -> Result<Value> {
    slug(&version.id)?;
    let registered = registered_agents(root).map_err(|_| RpcError::internal())?;
    let db = TrackedLibrary::open(root)?
        .db
        .ok_or_else(|| RpcError::conflict(STALE))?;
    let group = groups(&db)?
        .into_iter()
        .find(|g| g.id == version.id && g.generation == version.expected_generation)
        .ok_or_else(|| RpcError::conflict(STALE))?;
    let mut approved = BTreeMap::new();
    let mut progress = BTreeMap::new();
    if selected_exists(&db)? {
        let mut statement = db.prepare(PROGRESS)?;
        let mut rows = statement.query(params![
            group.generation,
            group.publisher,
            encoded(&group.agents)?
        ])?;
        while let Some(row) = rows.next()? {
            let name = row.get::<_, String>(0)?;
            if let Some(id) = row.get::<_, Option<String>>(4)? {
                approved.insert(name.clone(), id);
            }
            progress.insert(
                name,
                json!({"submitted":row.get::<_,i64>(1)?,
                "status":row.get::<_,String>(2)?, "approved":row.get::<_,Option<i64>>(3)?}),
            );
        }
    }
    let mut members = Vec::new();
    for owner in std::iter::once(&group.publisher).chain(&group.agents) {
        let row = report(&db, owner)?;
        let enabled = row.as_ref().is_some_and(|(_, summary)| {
            summary.groups.contains(&group.id) && (owner != &group.publisher || summary.backup)
        });
        let mut member = json!({"owner":owner,"registered":registered.contains(owner),
            "reported_at":row.as_ref().map(|(at,_)| at),"enabled":enabled});
        if owner != &group.publisher {
            let confirmed: Vec<_> = group
                .skills
                .iter()
                .filter(|name| {
                    enabled
                        && approved.get(*name).is_some_and(|id| {
                            row.as_ref().is_some_and(|(_, summary)| {
                                summary.confirmed.binary_search(id).is_ok()
                            })
                        })
                })
                .collect();
            member["confirmed"] = json!(confirmed);
        }
        members.push(member);
    }
    let mut skills = Vec::new();
    let mut heads = db.prepare("SELECT MAX(revision) FROM revisions WHERE owner=?1 AND name=?2")?;
    for name in &group.skills {
        let mut item = progress
            .remove(name)
            .unwrap_or_else(|| json!({"submitted":null,"status":null,"approved":null}));
        let head: Option<i64> =
            heads.query_row(params![group.publisher, name], |row| row.get(0))?;
        item["name"] = json!(name);
        item["head"] = json!(head);
        skills.push(item);
    }
    Ok(json!({"id":group.id,"generation":group.generation,"members":members,"skills":skills}))
}

pub(crate) fn manage(root: &Path, operator: &str, method: &str, params: &Params) -> Result<Value> {
    match method {
        "tracked_agents" => directory(root, parse(params)?),
        "tracked_group_status" => group_status(root, parse(params)?),
        "tracked_groups" if params.is_empty() => {
            let Some(db) = TrackedLibrary::open(root)?.db else {
                return Ok(json!([]));
            };
            Ok(json!(groups(&db)?))
        }
        "tracked_group_save" => save(root, operator, parse(params)?),
        "tracked_group_delete" => {
            let edit: GroupVersion = parse(params)?;
            slug(&edit.id)?;
            let mut db = open_writer(root)?;
            let tx = transaction(&mut db)?;
            if !tables(&tx, false)?
                || tx.execute(
                    "DELETE FROM sync_groups WHERE id=?1 AND generation=?2",
                    params![edit.id, edit.expected_generation],
                )? != 1
            {
                return Err(RpcError::conflict(STALE));
            }
            if selected_exists(&tx)? {
                tx.execute(WITHDRAW, params![timestamp(), edit.expected_generation])?;
            }
            tx.commit()?;
            Ok(json!({"deleted": edit.id}))
        }
        _ => Err(RpcError::usage("unexpected group parameters")),
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Exchange {
    owner: String,
    groups: Vec<String>,
    heads: BTreeMap<String, i64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ReportRequest {
    owner: String,
    summary: Report,
}

fn exchange(tx: &Transaction<'_>, mut request: Exchange) -> Result<Value> {
    names(&mut request.groups, 1, 16)?;
    if request.heads.len() > 1024 {
        return Err(RpcError::usage("invalid revision heads"));
    }
    for (name, rev) in &request.heads {
        slug(name)?;
        revision_number(*rev)?;
    }
    let mut pending = 0;
    let mut rejected = 0;
    let mut offers = Vec::new();
    let mut matched = Vec::new();
    let now = timestamp();
    for group in groups(tx)? {
        if !request.groups.contains(&group.id) {
            continue;
        }
        if request.owner == group.publisher {
            for name in &group.skills {
                let Some(&rev) = request.heads.get(name) else {
                    continue;
                };
                let latest: Option<i64> = tx.query_row(
                    "SELECT MAX(revision) FROM revisions WHERE owner=?1 AND name=?2",
                    params![request.owner, name],
                    |r| r.get(0),
                )?;
                if latest != Some(rev) {
                    return Err(RpcError::conflict("publisher revision changed, sync again"));
                }
                let row = submit_in_transaction(
                    tx,
                    SubmitRequest {
                        owner: &request.owner,
                        actor: &request.owner,
                        actor_kind: "agent",
                        name,
                        revision: rev,
                        version: &format!("0.0.{rev}-sync.g{}", group.generation),
                        guard_version: false,
                        now: &now,
                    },
                    Some(Audience::new(group.agents.clone())?),
                )?;
                tx.execute(
                    "INSERT OR IGNORE INTO sync_shares VALUES (?1,?2,?3,?4)",
                    params![group.generation, name, rev, row.id],
                )?;
                match row.status.as_str() {
                    "pending" => pending += 1,
                    "rejected" => rejected += 1,
                    _ => {}
                }
            }
        } else if group.agents.contains(&request.owner) {
            if selected_exists(tx)? {
                let mut statement = tx.prepare(OFFERS)?;
                let mut rows = statement.query(params![
                    group.generation,
                    group.publisher,
                    encoded(&group.agents)?,
                    encoded(&group.skills)?
                ])?;
                while let Some(row) = rows.next()? {
                    offers.push(json!({
                        "group":group.id, "id":row.get::<_,String>(0)?, "name":row.get::<_,String>(1)?,
                        "version":row.get::<_,String>(2)?, "digest":row.get::<_,String>(3)?,
                        "revision":row.get::<_,i64>(4)?,
                        "publisher":group.publisher, "generation":group.generation,
                    }));
                }
            }
        } else {
            continue;
        }
        matched.push(group.id);
    }
    Ok(json!({"matched":matched,"pending":pending,"rejected":rejected,"offers":offers}))
}

pub(crate) fn sync(root: &Path, owner: &str, method: &str, params: &Params) -> Result<Value> {
    owner_id(owner)?;
    let mut db = open_writer(root)?;
    let tx = transaction(&mut db)?;
    let result = match method {
        "tracked_sync_report" => {
            let mut report: ReportRequest = parse(params)?;
            if report.owner != owner {
                return Err(RpcError::forbidden(
                    "sync requires the matching agent token",
                ));
            }
            report.summary.validate()?;
            tables(&tx, true)?;
            let confirmed = &report.summary.confirmed;
            if !confirmed.is_empty()
                && (!selected_exists(&tx)?
                    || tx.query_row(
                        CONFIRMATIONS,
                        params![encoded(confirmed)?, encoded(&report.summary.groups)?, owner],
                        |row| row.get::<_, i64>(0),
                    )? != confirmed.len() as i64)
            {
                return Err(RpcError::usage("invalid sync confirmations"));
            }
            let now = timestamp();
            tx.execute(
                "INSERT OR REPLACE INTO sync_reports VALUES (?1,?2,?3)",
                params![owner, now, encoded(&report.summary)?],
            )?;
            json!({"reported_at":now})
        }
        "tracked_sync_exchange" => {
            let request: Exchange = parse(params)?;
            if request.owner != owner {
                return Err(RpcError::forbidden(
                    "sync requires the matching agent token",
                ));
            }
            exchange(&tx, request)?
        }
        _ => return Err(RpcError::usage("unexpected sync request")),
    };
    tx.commit()?;
    Ok(result)
}
