"""Shared RPC contract for the Python and native registries."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier

import pytest

from skillstore import package
from skillstore.errors import Conflict, NotFound, PermissionDenied, UsageError
from skillstore.remote import RemoteStore
from skillstore.server import add_token, revoke_tokens
from skillstore.store import LocalStore


def archive(body, name='write-docs'):
    return base64.b64encode(package.pack({'SKILL.md': (
        f'---\nname: {name}\ndescription: Fixture.\n---\n\n{body}\n'.encode(), False)})).decode()


@pytest.fixture
def team(tmp_path, browser_server):
    root = tmp_path / 'registry'
    LocalStore.init(root, ['reviewer', 'admin'])
    tokens = {agent: add_token(root, agent, 'agent') for agent in ('hermes', 'openclaw', 'harness', 'other')}
    tokens['admin'] = add_token(root, 'admin', tracked_operator=True)
    tokens['reviewer'] = add_token(root, 'reviewer')
    add_token(root, 'hermes', 'agent')
    with browser_server(root) as url:
        yield root, {user: RemoteStore(url.rstrip('/'), token)._call for user, token in tokens.items()}


GROUP = dict(id='docs', publisher='hermes', agents=['openclaw', 'harness'], skills=['write-docs'])
REPORT = dict(runtime='hermes-profile', backup=True, catalog_updates=True, groups=['docs'],
              saved=1, updated=2, unchanged=3, blocked=0, pending=1)


def test_reports_and_dashboard_reads_during_multi_agent_sync(team):
    """Concurrent launches must not make the console ask for database recovery."""
    _, users = team
    agents = ['hermes', 'openclaw', 'harness', 'other']
    barrier = Barrier(len(agents) + 1, timeout=10)

    def run(owner):
        barrier.wait()
        for count in range(12):
            if owner == 'admin':
                entries = users[owner]('tracked_agents')
                assert {item['owner'] for item in entries} == set(agents)
            else:
                report = REPORT | dict(saved=count)
                users[owner]('tracked_sync_report', owner=owner, summary=report)
                assert users[owner]('tracked_sync_status')['summary'] == report

    with ThreadPoolExecutor(max_workers=5) as workers:
        list(workers.map(run, [*agents, 'admin']))
    assert all(row['summary']['saved'] == 11 for row in users['admin']('tracked_agents'))


def test_agent_directory_and_group_controls(team):
    root, users = team
    admin = users['admin']
    for user in ('reviewer', 'other', 'hermes'):
        for method, params in [('tracked_agents', {}), ('tracked_groups', {}), ('tracked_group_save', GROUP),
                               ('tracked_group_delete', {'id': 'docs', 'expected_generation': '0'*32})]:
            with pytest.raises(PermissionDenied):
                users[user](method, **params)
    agents = admin('tracked_agents')
    assert [agent['owner'] for agent in agents] == ['harness', 'hermes', 'openclaw', 'other']
    assert all(agent['registered'] and agent['skills'] == 0 and agent['summary'] is None for agent in agents)
    assert admin('tracked_agents', after_owner='hermes') == agents[2:]
    assert admin('tracked_groups') == []
    for invalid in (dict(publisher='unregistered'), dict(agents=['hermes']), dict(agents=['other', 'other']),
                    dict(agents=['wrong']), dict(agents=[]), dict(agents=['*']), dict(id='../outside'),
                    dict(skills=['x'] * 2), dict(skills=[]), dict(skills=['bad name']), dict(skills=['x'*65])):
        with pytest.raises(UsageError):
            admin('tracked_group_save', **(GROUP | invalid))
    first = admin('tracked_group_save', **GROUP)
    status = dict(id=first['id'], expected_generation=first['generation'])
    info = admin('tracked_group_status', **status)
    assert [m['owner'] for m in info['members']] == ['hermes', 'harness', 'openclaw']
    assert not any(m['enabled'] for m in info['members'])
    assert info['skills'] == [dict(name='write-docs', head=None, submitted=None, approved=None, status=None)]
    for user in ('other', 'reviewer'):
        with pytest.raises(PermissionDenied):
            users[user]('tracked_group_status', **status)
        with pytest.raises(PermissionDenied):
            users[user]('tracked_sync_status', owner='hermes')
    assert first['agents'] == ['harness', 'openclaw']
    assert admin('tracked_groups') == [first]
    assert admin('tracked_group_save', expected_generation=first['generation'], **GROUP) == first
    with pytest.raises(Conflict):
        admin('tracked_group_save', **GROUP)
    with pytest.raises(Conflict):
        admin('tracked_group_save', **(GROUP | dict(id='also-docs')))
    for actor in ('reviewer', 'admin', 'other'):
        with pytest.raises(PermissionDenied):
            users[actor]('tracked_sync_report', owner='hermes', summary=REPORT)
        with pytest.raises(PermissionDenied):
            users[actor]('tracked_sync_exchange', owner='hermes', groups=['docs'], heads={})
    for invalid in (dict(runtime='secret'), dict(path='/private'), dict(saved=-1), dict(groups=['docs', 'docs']),
                    dict(backup=1), dict(updated=True), dict(skipped=False), dict(skipped=1_000_001),
                    dict(issues={'local-edits': 0}), dict(issues={'secret': 1}, blocked=1),
                    dict(issues={'local-edits': True}, blocked=1), dict(issues={'local-edits': 1}, blocked=2),
                    dict(issues=['secret']), dict(issues={'remote-drift': -1}),
                    dict(confirmed=[None]), dict(confirmed=['private-name']), dict(confirmed='a'),
                    dict(confirmed=['selected-' + '0'*32])):
        with pytest.raises(UsageError):
            users['hermes']('tracked_sync_report', owner='hermes', summary=REPORT | invalid)
    reported = users['hermes']('tracked_sync_report', owner='hermes', summary=REPORT)
    assert users['hermes']('tracked_sync_status') == admin('tracked_sync_status', owner='hermes') == dict(
        owner='hermes', summary=REPORT, **reported)
    assert admin('tracked_group_status', **status)['members'][0]['enabled']
    revoke_tokens(root, 'hermes')
    row = admin('tracked_agents')[1]
    assert not row['registered'] and row['summary'] == REPORT and row['reported_at'] == reported['reported_at']
    assert 'sks_' not in json.dumps(row)
    assert admin('tracked_group_delete', id='docs', expected_generation=first['generation']) == {'deleted':'docs'}
    with pytest.raises(Conflict):
        admin('tracked_group_status', **status)
    with pytest.raises(Conflict):
        admin('tracked_group_delete', id='docs', expected_generation=first['generation'])


def test_private_distribution_approval_exact_audience_and_generation(team):
    _, users = team
    admin, author, recipient, reviewer = (users[name] for name in ['admin', 'hermes', 'harness', 'reviewer'])
    group = admin('tracked_group_save', **GROUP)

    def exchange(agent, heads=None):
        return users[agent]('tracked_sync_exchange', groups=['docs'], heads=heads or {}, owner=agent)

    assert exchange('other') == dict(matched=[], pending=0, rejected=0, offers=[])
    assert exchange('harness')['matched'] == ['docs']
    for revision in (1, 2, 3):
        first = author('tracked_save', expected_revision=revision-1, package_b64=archive(f'content {revision}'))
        if revision == 1:
            author('tracked_save', expected_revision=0, package_b64=archive('private', 'private-only'))
            assert exchange('hermes', {'private-only':1})['pending'] == 0
        else:
            with pytest.raises(Conflict):
                exchange('hermes', {'write-docs':revision-1})
        for _ in range(2):
            assert exchange('hermes', {'write-docs':revision})['pending'] == 1
        ticket, = reviewer('tracked_reviews')
        detail = admin('tracked_group_status', id='docs', expected_generation=group['generation'])
        assert detail['skills'][0] == dict(name='write-docs', head=revision, submitted=revision, status='pending',
                                            approved=revision-1 if revision > 1 else None)
        assert ticket['agents'] == group['agents'] and ticket['digest'] == first['digest']
        assert ticket['version'] == f"0.0.{revision}-sync.g{group['generation']}"
        if revision == 1:
            assert exchange('harness')['offers'] == []
            with pytest.raises(NotFound):
                recipient('tracked_assigned_package', id=ticket['id'])
            with pytest.raises(UsageError):
                reviewer('tracked_decide', id=ticket['id'], decision='approve')
            with pytest.raises(Conflict):
                reviewer('tracked_decide_selected', id=ticket['id'], agents=['harness'], decision='approve')
            with pytest.raises(PermissionDenied):
                author('tracked_decide_selected', id=ticket['id'], agents=group['agents'], decision='approve')
        reviewer('tracked_decide_selected', id=ticket['id'], decision='reject' if revision == 3 else 'approve',
                 agents=group['agents'], note='reviewer only')
        assert exchange('hermes', {'write-docs':revision})['pending'] == 0
        assert not reviewer('tracked_reviews')
        assert not author('list_skills', include_unreviewed=True)
        offer, = exchange('harness')['offers']
        assert set(offer) == {'group', 'id', 'name', 'version', 'digest', 'revision', 'publisher', 'generation'}
        assert offer['publisher'] == group['publisher'] and offer['generation'] == group['generation']
        assert offer['revision'] == min(2, revision)
        assert exchange('openclaw')['offers'] == [offer]
        confirmation = REPORT | dict(confirmed=[offer['id']])
        for agent, summary in [('other', confirmation), ('hermes', confirmation),
                               ('harness', confirmation | dict(groups=['other'])),
                               ('harness', confirmation | dict(updated=0, unchanged=0)),
                               ('harness', confirmation | dict(confirmed=[offer['id']] * 2))]:
            with pytest.raises(UsageError):
                users[agent]('tracked_sync_report', owner=agent, summary=summary)
        if revision == 3:
            with pytest.raises(UsageError):
                recipient('tracked_sync_report', owner='harness', summary=REPORT | dict(confirmed=[ticket['id']]))
        recipient('tracked_sync_report', owner='harness', summary=confirmation)
        assert recipient('tracked_sync_status')['summary'] == REPORT
        assert admin('tracked_agents')[0]['summary'] == REPORT
        detail = admin('tracked_group_status', id='docs', expected_generation=group['generation'])
        assert detail['members'][1]['confirmed'] == ['write-docs']
        assert detail['members'][2]['confirmed'] == []
        assert offer['id'] not in json.dumps(detail)
        assigned = recipient('tracked_assigned_package', id=offer['id'])
        assert set(assigned['assigned']) == {'id', 'name', 'version', 'digest', 'decided_at'}
        with pytest.raises(NotFound):
            users['other']('tracked_assigned_package', id=offer['id'])
        assert 'hermes' not in json.dumps(assigned)
        assert not recipient('tracked_list')
    assert admin('tracked_agents')[0]['assigned'] == 2
    second = admin('tracked_group_save', **(GROUP | dict(agents=['other', 'harness'])),
                   expected_generation=group['generation'])
    assert second['generation'] != group['generation']
    assert admin('tracked_group_status', id='docs', expected_generation=second['generation'])['members'][1]['confirmed'] == []
    with pytest.raises(UsageError):
        recipient('tracked_sync_report', owner='harness', summary=confirmation)
    assert exchange('openclaw')['matched'] == []
    assert exchange('harness')['offers'] == []
    assert exchange('other')['offers'] == []
    assert exchange('hermes', {'write-docs':3})['pending'] == 1
    with pytest.raises(Conflict):
        admin('tracked_group_delete', id='docs', expected_generation=group['generation'])
    admin('tracked_group_delete', id='docs', expected_generation=second['generation'])
    assert exchange('hermes')['matched'] == []


@pytest.mark.parametrize("operation", ["edit", "delete"])
def test_group_changes_close_only_pending_group_reviews(team, operation):
    _, users = team
    admin, author, reviewer = (users[name] for name in ('admin', 'hermes', 'reviewer'))
    group = admin('tracked_group_save', **GROUP)
    version = dict(id=group['id'], expected_generation=group['generation'])
    author('tracked_save', expected_revision=0, package_b64=archive('pending'))
    author('tracked_sync_exchange', owner='hermes', groups=['docs'], heads={'write-docs': 1})
    ticket, = reviewer('tracked_reviews')
    separate = author('tracked_submit_selected', name='write-docs', revision=1, agents=group['agents'],
                      version='3.2.1')
    admin('tracked_group_save', **(GROUP | version))
    with pytest.raises(Conflict):
        admin('tracked_group_delete', id='docs', expected_generation='0' * 32)
    assert {row['id'] for row in reviewer('tracked_reviews')} == {ticket['id'], separate['id']}
    if operation == 'edit':
        admin('tracked_group_save', **(GROUP | version | dict(agents=['other'])))
    else:
        admin('tracked_group_delete', **version)
    # A reviewer looking at a previous browser snapshot cannot grant the old audience.
    with pytest.raises(Conflict):
        reviewer('tracked_decide_selected', id=ticket['id'], decision='approve', agents=ticket['agents'])
    assert reviewer('tracked_reviews') == [separate]
    history = {row['id']: row for row in author('tracked_promotions')}
    inactive = history[ticket['id']]
    assert inactive['status'] == 'rejected' and inactive['reviewer'] is None and inactive['decided_at']
    assert 'Withdrawn automatically' in inactive['note']
    assert users['openclaw']('tracked_assigned') == []
    reviewer('tracked_decide_selected', id=separate['id'], decision='approve', agents=separate['agents'])
    assert users['openclaw']('tracked_assigned')[0]['id'] == separate['id']
