"""Operator-controlled distribution of approved private revisions."""
from __future__ import annotations

import json
import secrets
from pathlib import Path

from .agent_library import (
    AgentLibrary, actor_id, _OWNER, _TICKET, _MAX_ROWS, _name, _audience, _selected, _encoded, _revision,
)
from .errors import Conflict, IntegrityError, PermissionDenied, UsageError
from .package import MAX_NAME
from .store import now

_SQL = Path(__file__).with_name("sync_sql")
_SCHEMA = (_SQL / 'schema.sql').read_text().strip().rstrip(';').split(';\n')
_DIRECTORY = (_SQL / 'directory.sql').read_text()
_OFFERS = (_SQL / 'offers.sql').read_text()
_CONFIRMATIONS = (_SQL / 'confirmations.sql').read_text()
_PROGRESS = (_SQL / 'progress.sql').read_text()
_WITHDRAW = (_SQL / 'withdraw.sql').read_text()
_RUNTIMES = {'hermes-profile', 'openclaw-profile', 'openclaw-workspace', 'harness-profile'}
_COUNTS = {'saved', 'updated', 'unchanged', 'blocked', 'pending'}
ISSUES = frozenset(json.loads((Path(__file__).with_name('web_assets') / 'sync-issues.json').read_bytes()))


def _tables(db, create=False):
    if not db:
        return False
    found = 0
    for sql in _SCHEMA:
        name = sql.split()[2]
        row = db.execute("SELECT sql FROM sqlite_schema WHERE name=?", (name,)).fetchone()
        if row:
            if not row[0] or row[0].split() != sql.split():
                raise IntegrityError('unrecognized agent sync table')
            found += 1
    if found == len(_SCHEMA):
        return True
    if found:
        raise IntegrityError('incomplete agent sync schema')
    if create:
        for sql in _SCHEMA:
            db.execute(sql)
    return create


def _slug(value):
    if len(_name(value)) > MAX_NAME:
        raise UsageError('group and skill names must be at most 64 characters')
    return value


def _names(items, minimum, maximum):
    if not isinstance(items, list) or not minimum <= len(items) <= maximum:
        raise UsageError('invalid number of group or skill names')
    names = [_slug(item) for item in items]
    if len(set(names)) != len(names):
        raise UsageError('duplicate group or skill name')
    return sorted(names)


def _report(summary, *, internal=False):
    if (not isinstance(summary, dict)
            or set(summary) - {'skipped', 'issues', 'selection', 'confirmed'} != _COUNTS | {'runtime', 'backup', 'catalog_updates', 'groups'}
            or not isinstance(summary['runtime'], str) or summary['runtime'] not in _RUNTIMES
            or summary.get('selection') not in (None, 'include', 'exclude')
            or type(summary['backup']) is not bool or type(summary['catalog_updates']) is not bool
            or any(type(summary.get(key, 0)) is not int or not 0 <= summary.get(key, 0) <= 1000000
                   for key in _COUNTS | {'skipped'})):
        raise UsageError('invalid sync summary')
    issues = summary.get('issues', {})
    if (not isinstance(issues, dict) or not issues.keys() <= ISSUES
            or any(type(count) is not int or count < 1 for count in issues.values())
            or (issues and sum(issues.values()) != summary['blocked'])):
        raise UsageError('invalid sync issue counts')
    result = dict(summary, groups=_names(summary['groups'], 0, 16))
    # These IDs are just for matching the current approved revision in
    # group status. Keep them out of directory and profile responses.
    confirmed = result.pop('confirmed', [])
    if (not isinstance(confirmed, list)
            or len(confirmed) > min(32 * len(result['groups']), result['updated'] + result['unchanged'])
            or any(not isinstance(item, str) or not item.startswith('selected-') or not _TICKET.fullmatch(item)
                   for item in confirmed) or len(set(confirmed)) != len(confirmed)):
        raise UsageError('invalid sync confirmations')
    if internal and confirmed:
        result['confirmed'] = sorted(confirmed)
    for key in ('issues', 'skipped', 'selection'):
        if not result.get(key):
            result.pop(key, None)
    return result


def _groups(db):
    if not _tables(db):
        return []
    groups = []
    for row in db.execute('SELECT * FROM sync_groups ORDER BY id'):
        agents = _audience(json.loads(row['agents']))
        skills = _names(json.loads(row['skills']), 1, 32)
        if (_encoded(agents) != row['agents'] or _encoded(skills) != row['skills']
                or actor_id(row['publisher']) in agents):
            raise IntegrityError('invalid group definition')
        groups.append(dict(row, agents=agents, skills=skills))
    return groups


def _status(db, owner, *, internal=False):
    row = db.execute("SELECT * FROM sync_reports WHERE owner=?", (owner,)).fetchone()
    return (dict(row, summary=_report(json.loads(row['summary']), internal=internal)) if row else
            dict(owner=owner, reported_at=None, summary=None))


class SyncRegistry(AgentLibrary):
    def _operator(self):
        if not self.operator:
            raise PermissionDenied('only the designated operator can manage agent sync')

    def _registered(self):
        from .server import load_tokens
        return sorted({token['actor'] for token in load_tokens(self.store.root).values()
                       if token.get('kind') == 'agent' and _OWNER.fullmatch(token['actor'])})

    def tracked_agents(self, after_owner=None):
        self._operator()
        after = '' if after_owner is None else actor_id(after_owner)
        registered = self._registered()
        with self._db() as db:
            if not db:
                return [dict(owner=owner, registered=True, skills=0, revisions=0, last_saved=None,
                             assigned=0, reported_at=None, summary=None)
                        for owner in registered if owner > after][:_MAX_ROWS]
            assigned = """SELECT j.value AS owner, COUNT(*) AS assignments
                FROM selected_submissions s, json_each(s.agents) j WHERE s.status='reviewed'
                GROUP BY j.value""" if _selected(db) else 'SELECT NULL AS owner, 0 AS assignments WHERE 0'
            reports = ('SELECT * FROM sync_reports' if _tables(db)
                       else 'SELECT NULL AS owner, NULL AS reported_at, NULL AS summary WHERE 0')
            rows = db.execute(_DIRECTORY.format(assigned=assigned, reports=reports),
                              (_encoded(registered), after, after, _MAX_ROWS))
            return [dict(row, registered=bool(row['registered']),
                         summary=_report(json.loads(row['summary'])) if row['summary'] else None) for row in rows]

    def tracked_groups(self):
        self._operator()
        with self._db() as db:
            return _groups(db)

    def tracked_sync_status(self, owner=None):
        owner = self._owner(owner)
        with self._db() as db:
            if not _tables(db):
                return dict(owner=owner, reported_at=None, summary=None)
            return _status(db, owner)

    def tracked_group_status(self, id, expected_generation):
        self._operator()
        _slug(id)
        registered = set(self._registered())
        with self._db() as db:
            group = next((item for item in _groups(db) if item['id'] == id), None)
            if not group or group['generation'] != expected_generation:
                raise Conflict('group changed, reload groups and try again')
            publisher = group['publisher']
            members, confirmations = [], {}
            for name in [publisher, *group['agents']]:
                report = _status(db, name, internal=True)
                summary = report['summary']
                enabled = bool(summary and id in summary['groups'] and (name != publisher or summary['backup']))
                member = dict(owner=name, reported_at=report['reported_at'], enabled=enabled,
                              registered=name in registered)
                if name != publisher:
                    member['confirmed'] = []
                    if enabled:
                        for ticket in summary.get('confirmed', []):
                            confirmations.setdefault(ticket, []).append(member)
                members.append(member)
            shares = {}
            if _selected(db):
                shares = {row['name']: dict(row) for row in db.execute(
                    _PROGRESS, (expected_generation, publisher, _encoded(group['agents'])))}
            skills = []
            for name in group['skills']:
                head = db.execute("SELECT MAX(revision) FROM revisions WHERE owner=? AND name=?",
                                  (publisher, name)).fetchone()[0]
                item = shares.get(name, dict(name=name, status=None, submitted=None, approved=None))
                for member in confirmations.get(item.pop('approved_id', None), ()):
                    member['confirmed'].append(name)
                skills.append(dict(item, head=head))
            return dict(id=id, generation=expected_generation, members=members, skills=skills)

    def tracked_group_save(self, id, publisher, agents, skills, expected_generation=None):
        self._operator()
        group, publisher = _slug(id), actor_id(publisher)
        agents, skills = _audience(agents), _names(skills, 1, 32)
        if publisher in agents or not {publisher, *agents}.issubset(self._registered()):
            raise UsageError('select a registered publisher and distinct registered recipients')
        with self._db(write=True) as db:
            _tables(db, True)
            groups = _groups(db)
            current = next((item for item in groups if item['id'] == group), None)
            if (current and current['generation'] != expected_generation) or (not current and expected_generation is not None):
                raise Conflict('group changed, reload groups and try again')
            if not current and len(groups) >= 128:
                raise Conflict('group limit reached')
            for item in groups:
                if item == current:
                    if (item['publisher'], item['agents'], item['skills']) == (publisher, agents, skills):
                        return item
                elif set(agents).intersection(item['agents']) and set(skills).intersection(item['skills']):
                    raise Conflict('a recipient already receives this skill from another group')
            values = (group, publisher, _encoded(agents), _encoded(skills), secrets.token_hex(16),
                      now(), actor_id(self.actor['actor']))
            if current and _selected(db):
                db.execute(_WITHDRAW, (values[5], current['generation']))
            db.execute('INSERT OR REPLACE INTO sync_groups VALUES (?, ?, ?, ?, ?, ?, ?)', values)
            return next(item for item in _groups(db) if item['id'] == group)

    def tracked_group_delete(self, id, expected_generation):
        self._operator()
        group = _slug(id)
        with self._db(write=True) as db:
            if (not isinstance(expected_generation, str) or not _tables(db)
                    or not db.execute('DELETE FROM sync_groups WHERE id=? AND generation=?',
                                      (group, expected_generation)).rowcount):
                raise Conflict('group changed, reload groups and try again')
            if _selected(db):
                db.execute(_WITHDRAW, (now(), expected_generation))
            return {'deleted': group}

    def _agent(self, owner):
        if self.actor['kind'] != 'agent' or owner is None:
            raise PermissionDenied('sync requires the matching agent token')
        return self._owner(owner)

    def tracked_sync_report(self, owner, summary):
        owner, summary = self._agent(owner), _report(summary, internal=True)
        recorded = now()
        with self._db(write=True) as db:
            _tables(db, True)
            confirmed = summary.get('confirmed')
            if confirmed and (not _selected(db) or db.execute(
                    _CONFIRMATIONS, (_encoded(confirmed), _encoded(summary['groups']), owner)
            ).fetchone()[0] != len(confirmed)):
                raise UsageError('invalid sync confirmations')
            db.execute('INSERT OR REPLACE INTO sync_reports VALUES (?, ?, ?)', (owner, recorded, _encoded(summary)))
        return {'reported_at': recorded}

    def tracked_sync_exchange(self, owner, groups, heads):
        owner = self._agent(owner)
        groups = _names(groups, 1, 16)
        if not isinstance(heads, dict) or len(heads) > 1024:
            raise UsageError('invalid revision heads')
        heads = {_slug(name): _revision(revision) for name, revision in heads.items()}
        result = dict(matched=[], pending=0, rejected=0, offers=[])
        with self._db(write=True) as db:
            for group in _groups(db):
                if group['id'] not in groups:
                    continue
                generation = group['generation']
                if owner == group['publisher']:
                    for name in group['skills']:
                        if name not in heads:
                            continue
                        revision = heads[name]
                        latest = db.execute('SELECT MAX(revision) FROM revisions WHERE owner=? AND name=?',
                                            (owner, name)).fetchone()[0]
                        if latest != revision:
                            raise Conflict('publisher revision changed, sync again')
                        ticket = self._submit_selected(db, owner, name, revision,
                                                       f'0.0.{revision}-sync.g{generation}', group['agents'])
                        db.execute('INSERT OR IGNORE INTO sync_shares VALUES (?,?,?,?)',
                                   (generation, name, revision, ticket['id']))
                        if ticket['status'] in ('pending', 'rejected'):
                            result[ticket['status']] += 1
                elif owner in group['agents']:
                    if _selected(db):
                        rows = db.execute(_OFFERS, (generation, group['publisher'], _encoded(group['agents']),
                                                    _encoded(group['skills'])))
                        result['offers'].extend(dict(row, group=group['id'], publisher=group['publisher'],
                                                    generation=generation) for row in rows)
                else:
                    continue
                result['matched'].append(group['id'])
        return result
