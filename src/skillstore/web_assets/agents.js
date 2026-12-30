"use strict";

const runtimes = {
  'hermes-profile': 'Hermes',
  'openclaw-workspace': 'OpenClaw workspace',
  'openclaw-profile': 'OpenClaw profile',
  'harness-profile': 'Soulsteads Agent Harness',
};
const validOwner = value => /^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}$/.test(value);
const validSlug = value => value.length <= 64 && /^[a-z0-9]+(-[a-z0-9]+)*$/.test(value);
const splitIds = text => text.trim() ? text.split(',').map(value => value.trim()) : [];

function openAgentDialog(active, title) {
  const dialog = $('detail'), view = $('detail-content'), status = $('detail-status');
  const generation = ++detail;
  const current = () => session === active && generation === detail && dialog.open;
  hasProposalDraft = undefined;
  view.inert = false;
  view.replaceChildren();
  status.replaceChildren();
  delete status.dataset.tone;
  $('detail-title').textContent = title;
  dialog.showModal();
  dialog.scrollTop = 0;
  return {dialog, view, status, current};
}
function focusSection(next) {
  const task = navigate(next);
  const title = $('view').querySelector('h2');
  if (title) {
    title.tabIndex = -1;
    title.focus({preventScroll: true});
    title.scrollIntoView({block: 'start'});
  }
  return task;
}
function selectOwner(active, owner) {
  if (session !== active || active.writing) return;
  active.owner = owner;
  return focusSection('tracked');
}
function agentBadge(row) {
  if (row.registered === false) return pill('No agent token', 'danger');
  if (!row.summary) return pill('No sync report');
  if (row.summary.blocked) return pill(`${row.summary.blocked} blocked`, 'warning');
  if (row.summary.pending) return pill(`${row.summary.pending} awaiting review at last sync`, 'warning');
  return pill('Last pass clear', 'success');
}
function oldReport(row) {
  return row.reported_at && Date.now() - Date.parse(row.reported_at) >= 24 * 60 * 60 * 1000;
}

let issueGuide;
function blockedReasons(issues) {
  const details = el('details', null, 'sync-reasons');
  const list = el('dl');
  const fallback = el('p', 'Run a manual pass on the agent host to see the affected skills.', 'hint');
  details.append(el('summary', 'Why sync was blocked'), list, fallback);
  details.addEventListener('toggle', async () => {
    if (!details.open || list.childElementCount) return;
    try {
      issueGuide ??= fetch('/ui/sync-issues.json', {credentials: 'omit', cache: 'no-store', redirect: 'error'})
        .then(response => response.ok ? response.json() : Promise.reject());
      const guide = await issueGuide;
      if (list.childElementCount) return;
      for (const [code, count] of Object.entries(issues).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))) {
        const entry = Object.hasOwn(guide, code) ? guide[code] : guide.other;
        const term = el('dt', entry.title);
        term.append(pill(String(count), 'warning'));
        list.append(term, el('dd', entry.help));
      }
      fallback.textContent = 'Run a manual pass on the agent host to see the affected skills.';
    } catch {
      issueGuide = undefined;
      fallback.textContent = 'Could not load guidance. Run a manual pass on the agent host for details.';
    }
  });
  return details;
}

function agentReport(row) {
  const block = el('section', null, 'sync-report');
  const heading = el('div', null, 'actions');
  const summary = row?.summary;
  if (!summary) {
    block.append(el('p', 'No sync report yet. Check that this profile has the sync plugin enabled and can reach the registry.', 'hint'));
    return block;
  }
  heading.append(el('strong', runtimes[summary.runtime]), agentBadge(row), localTime(row.reported_at));
  if (oldReport(row)) heading.append(pill('Over 24 hours old', 'warning'));
  const stats = el('div', null, 'card-info');
  const modes = [summary.backup && 'Private backup', summary.catalog_updates && 'Catalog updates',
    summary.groups.length && `Groups · ${summary.groups.join(', ')}`,
    summary.selection === 'include' && 'Selected skills only', summary.selection === 'exclude' && 'Local exclusions'].filter(Boolean);
  for (const key of ['saved', 'updated', 'unchanged', 'blocked', 'pending']) {
    stats.append(pill(`${summary[key]} ${key}`, summary[key] && ['blocked','pending'].includes(key) ? 'warning' : 'neutral'));
  }
  if (summary.skipped) stats.append(pill(`${summary.skipped} skipped`));
  block.append(heading, el('p', modes.join('  /  '), 'hint'), stats);
  if (summary.issues && Object.keys(summary.issues).length) block.append(blockedReasons(summary.issues));
  else if (summary.blocked) block.append(el('p', 'Run a manual pass on the agent host for details about blocked updates.', 'hint'));
  if (summary.skipped) block.append(el('p', 'Skipped entries can include filtered names, bundled skills, managed installs and unsupported folders.', 'hint'));
  return block;
}

// Keep exact ID entry available while the operator loads a bounded page of agents.
async function agentDirectory(view, status, active, current) {
  const selected = active.owner;
  const form = el('form', null, 'toolbar panel search-bar');
  const target = field(form, 'Agent ID', 'search', true);
  target.placeholder = selected ? 'Enter an exact ID' : 'Search ID, runtime or group';
  target.maxLength = 128;
  target.value = selected || '';
  const options = el('datalist');
  options.id = 'tracked-agent-ids';
  target.setAttribute('list', options.id);
  form.append(options, el('button', 'Open agent library', selected ? '' : 'primary'));
  form.addEventListener('submit', event => {
    event.preventDefault();
    const owner = target.value.trim();
    if (validOwner(owner)) selectOwner(active, owner);
    else { status.textContent = 'Enter a valid agent ID.'; target.focus(); }
  });
  view.append(form);
  const rows = [];
  const state = active.browse.agents ??= {query: '', filter: '', order: 'name', page: 0};
  let legacy = false, after;
  const toolbar = el('div', null, 'result-tools directory-filters');
  if (!selected) target.value = state.query;
  const filter = field(toolbar, 'Sync status', 'select', false, [['', 'All agents'], ['blocked', 'Blocked'],
    ['pending', 'Awaiting review'], ['missing', 'No report'], ['old', 'Report over 24 hours old'], ['inactive', 'No agent token']], state.filter);
  const order = field(toolbar, 'Order agents', 'select', false, [['name','Name A–Z'], ['recent','Latest report'],
    ['saved','Last backup'], ['skills', 'Most skills']], state.order);
  const summary = el('div', null, 'registry-facts directory-facts');
  const list = el('div', null, 'agent-list');
  const pages = el('div', null, 'pager');
  const count = el('p', null, 'hint');
  count.setAttribute('role', 'status');
  const more = button('Load more agent IDs', () => load());
  const actions = el('div', null, 'actions');
  const refresh = button('Refresh directory', () => focusSection('tracked'));
  more.hidden = true;
  if (selected) {
    form.append(button('All agents', () => selectOwner(active, undefined)), more);
  } else {
    actions.append(button('Set up an agent', () => syncSetup(active), 'primary'),
      button('Manage sync groups', () => focusSection('groups')), refresh);
    view.insertBefore(actions, form);
    view.insertBefore(summary, form);
    form.classList.add('directory-search');
    form.insertBefore(toolbar, form.lastElementChild);
    view.append(count, list, pages, more);
  }
  const render = () => {
    if (!current() || selected) return;
    const labels = [
      ['Agents loaded', rows.length], ['Private skills', rows.reduce((n, r) => n + (r.skills || 0), 0)],
      ['Sync reports', rows.filter(r => r.summary).length], ['Blocked agents', rows.filter(r => r.summary?.blocked).length],
    ];
    summary.replaceChildren(...labels.map(([label, value]) => {
      const fact = el('dl', null, 'panel registry-fact');
      fact.append(el('dt', label), el('dd', String(value)));
      return fact;
    }));
    summary.hidden = legacy;
    const matches = rows.filter(row => {
      if (!matchesTerms([row.owner, runtimes[row.summary?.runtime] || '', ...(row.summary?.groups || [])].join(' '), state.query)) return false;
      if (!state.filter) return true;
      if (state.filter === 'inactive') return row.registered === false;
      if (state.filter === 'missing') return !row.summary;
      if (state.filter === 'old') return oldReport(row);
      return row.summary?.[state.filter] > 0;
    });
    matches.sort((a, b) => {
      if (state.order === 'skills' && a.skills !== b.skills) return b.skills - a.skills;
      const timestamp = state.order === 'recent' ? 'reported_at' : state.order === 'saved' ? 'last_saved' : null;
      if (timestamp && a[timestamp] !== b[timestamp]) return (b[timestamp] || '').localeCompare(a[timestamp] || '');
      return a.owner.localeCompare(b.owner);
    });
    count.textContent = `${matches.length} of ${quantity(rows.length, 'loaded agent')}. ` +
      (!more.hidden ? 'Load more IDs to extend the results. ' : '') +
      (legacy ? 'This registry only lists libraries with saved skills.' : 'Sync reports describe the most recent pass.');
    const page = pager(pages, state, matches, render, form);
    list.replaceChildren();
    for (const row of page) {
      const card = el('article', null, 'panel agent-row');
      const name = el('div', null, 'card-heading'), icon = el('span', null, 'tile');
      icon.append(glyph('agent'));
      const description = el('div');
      description.append(el('h3', row.owner), el('span', runtimes[row.summary?.runtime] || 'Agent library', 'hint'));
      name.append(icon, description);
      const facts = el('div', null, 'agent-stats');
      const health = el('div', null, 'agent-stats');
      if (!legacy) {
        facts.append(el('strong', `${quantity(row.skills, 'skill')} · ${quantity(row.revisions, 'revision')}`),
          el('span', quantity(row.assigned, 'approved assignment'), 'hint'));
        health.append(agentBadge(row), localTime(row.reported_at, 'Awaiting first pass'));
      }
      const open = button('Open library', () => selectOwner(active, row.owner), 'text-action');
      open.append(glyph('arrow'));
      card.append(name, facts, health, open);
      list.append(card);
    }
    if (!page.length) {
      const empty = el('div', null, 'panel card empty');
      empty.append(el('h3', rows.length ? 'No matching agents' : 'Connect your first agent'),
        el('p', rows.length ? 'Change the search or sync status to see other agents.' :
          'Create a dedicated agent token, then configure Hermes, OpenClaw or Agent Harness to back up skills.'));
      list.append(empty);
    }
  };
  if (!selected) form.addEventListener('input', () => {
    Object.assign(state, {page: 0, query: target.value, filter: filter.value, order: order.value});
    render();
  });
  if (!selected) active.applyDisplay = render;
  async function load() {
    if (!current() || more.disabled) return;
    const hadFocus = document.activeElement === more;
    more.disabled = true;
    status.textContent = 'Loading agents…';
    delete status.dataset.tone;
    try {
      const params = after ? {after_owner: after} : {};
      let batch;
      if (!legacy) {
        try { batch = await rpc(active, 'tracked_agents', params); }
        catch (error) {
          if (after || !(error instanceof RegistryRejection && error.code === 'usage_error' && error.message.includes('unknown method'))) throw error;
          legacy = true;
        }
      }
      if (legacy) batch = (await rpc(active, 'tracked_owners', params)).map(owner => ({owner}));
      if (!current()) return;
      for (const row of batch) {
        options.append(new Option(row.owner, row.owner));
        rows.push(row);
      }
      after = batch.at(-1)?.owner || after;
      more.hidden = batch.length < TRACKED_PAGE_SIZE;
      status.textContent = '';
      render();
      if (hadFocus && more.hidden) target.focus();
    } catch (error) {
      if (!current()) return;
      status.textContent = error.message;
      status.dataset.tone = 'error';
      more.hidden = false;
    } finally { more.disabled = false; }
  }
  await load();
  return rows.find(r => r.owner === selected);
}

async function syncGroups(view, status, active, current) {
  const header = el('div', null, 'actions');
  let groups = [];
  const create = button('Create sync group', () => groupDialog(active), 'primary');
  header.append(create, button('Refresh groups', () => focusSection('groups')),
    button('Set up an agent', () => syncSetup(active)));
  const info = el('details', null, 'help');
  info.append(el('summary', 'How group delivery works'),
    el('p', 'Add the group ID to the sync settings on both ends. Enable private backup on the publisher.'),
    el('p', 'A change to a listed skill opens a review for the selected recipients. Their next pass can install it after approval. Local edits block replacement.'),
    el('p', 'Editing or deleting a group closes pending group reviews. Changes require fresh approvals. Earlier approved grants and local files remain.'));
  const search = field(view, 'Filter groups', 'search');
  search.placeholder = 'Group, publisher, recipient or skill';
  const list = el('div', null, 'group-list');
  view.insertBefore(header, search.parentElement);
  view.insertBefore(info, search.parentElement);
  view.append(list);
  function render() {
    const matches = groups.filter(g => matchesTerms([g.id, g.publisher, ...g.agents, ...g.skills].join(' '), search.value));
    list.replaceChildren();
    status.textContent = search.value ? `${matches.length} of ${quantity(groups.length, 'group')}.` :
      `${quantity(groups.length, 'sync group')}.`;
    for (const group of matches) {
      const card = el('article', null, 'panel group-card');
      const title = el('div', null, 'card-heading'), icon = el('span', null, 'tile');
      icon.append(glyph('group'));
      title.append(icon, el('h3', group.id));
      const changed = el('p', `Updated by ${group.updated_by} · `, 'hint');
      changed.append(localTime(group.updated_at));
      const flow = el('div', null, 'flow');
      const members = el('div', null, 'card-info');
      const publisher = button(group.publisher, () => selectOwner(active, group.publisher), 'text-action');
      for (const agent of group.agents) members.append(button(agent, () => selectOwner(active, agent), 'text-action'));
      const skills = el('div', null, 'card-info');
      for (const skill of group.skills) skills.append(pill(skill, 'success'));
      flow.append(el('span', 'Publisher', 'hint'), publisher, el('span', 'Recipients', 'hint'), members, el('span', 'Skills', 'hint'), skills);
      const actions = el('div', null, 'actions');
      actions.append(button('Edit group', () => groupDialog(active, group)),
        button('Setup instructions', () => syncSetup(active, group.publisher, null, group)),
        button('Delete group', () => groupDialog(active, group, true), 'danger'));
      card.append(title, changed, flow, deliveryDetails(active, group, current), actions);
      list.append(card);
    }
    if (!matches.length) {
      const empty = el('div', null, 'panel card empty');
      empty.append(el('h3', groups.length ? 'No matching groups' : 'No sync groups yet'),
        el('p', groups.length ? 'Try an agent ID or a skill name.' :
          'Start with a registered publisher, at least one other agent and the names of the skills to share.'));
      list.append(empty);
    }
  }
  create.disabled = search.disabled = true;
  status.textContent = 'Loading sync groups…';
  try {
    groups = await rpc(active, 'tracked_groups');
    if (!current()) return;
    render();
    search.addEventListener('input', render);
    create.disabled = search.disabled = false;
  } catch (error) {
    if (current()) { status.textContent = error.message; status.dataset.tone = 'error'; }
  }
}

function groupDialog(active, group, remove = false) {
  const title = remove ? 'Delete group' : group ? 'Edit group' : 'Create sync group';
  const {dialog, view, current} = openAgentDialog(active, title);
  const form = el('form', null, 'group-form');
  view.append(form);
  const id = field(form, 'Group ID', 'text', true);
  id.value = group?.id || '';
  id.readOnly = Boolean(group);
  id.maxLength = 64;
  id.placeholder = 'writing-team';
  const publisher = field(form, 'Publisher', 'text', true);
  publisher.placeholder = 'Registered agent ID';
  publisher.value = group?.publisher || '';
  const registered = el('datalist');
  registered.id = 'group-agents';
  publisher.setAttribute('list', registered.id);
  form.append(registered);
  const recipients = field(form, 'Recipient IDs, separated by commas', 'text', true);
  recipients.placeholder = 'editor, assistant';
  recipients.value = group?.agents.join(', ') || '';
  const members = el('details', null, 'chooser');
  members.append(el('summary', 'Choose registered recipients'));
  form.append(members);
  const skills = field(form, 'Skill names, separated by commas', 'text', true);
  skills.value = group?.skills.join(', ') || '';
  skills.placeholder = 'release-notes, meeting-brief';
  const chooseSkills = el('details', null, 'chooser');
  chooseSkills.append(el('summary', 'Choose from the publisher’s library'));
  form.append(chooseSkills);
  function chooser(target, source, agentList) {
    const chips = el('div', null, 'card-info');
    const feedback = el('p', '', 'hint');
    feedback.setAttribute('role', 'status');
    let cursor, generation = 0, loaded = false;
    const options = [];
    const invalidate = () => {
      generation++;
      loaded = more.disabled = more.hidden = false;
      feedback.textContent = '';
      cursor = undefined;
      target.open = false;
      chips.replaceChildren();
      options.length = 0;
    };
    const sync = () => {
      const selected = splitIds(source.value);
      for (const [name, control] of options) {
        control.setAttribute('aria-pressed', String(selected.includes(name)));
        control.hidden = agentList && name === publisher.value.trim();
      }
    };
    source.addEventListener('input', sync);
    publisher.addEventListener('input', agentList ? sync : invalidate);
    const more = button(agentList ? 'Load registered agents' : 'Load publisher skills', async () => {
      if (more.disabled) return;
      const owner = publisher.value.trim();
      if (!agentList && !validOwner(owner)) {
        feedback.textContent = 'Choose a publisher first.';
        return;
      }
      const version = ++generation;
      more.disabled = true;
      try {
        const rows = agentList ? await rpc(active, 'tracked_agents', cursor ? {after_owner: cursor} : {}) :
          await rpc(active, 'tracked_list', {owner, ...(cursor && {after_name: cursor})});
        if (!current() || version !== generation) return;
        loaded = true;
        for (const row of rows) {
          if (agentList && !row.registered) continue;
          const name = agentList ? row.owner : row.name;
          if (agentList) registered.append(new Option(name, name));
          const control = button(name, () => {
            const names = new Set(splitIds(source.value).filter(Boolean));
            if (names.has(name)) names.delete(name);
            else names.add(name);
            source.value = [...names].join(', ');
            source.dispatchEvent(new Event('input', {bubbles: true}));
          });
          chips.append(control);
          options.push([name, control]);
        }
        sync();
        cursor = agentList ? rows.at(-1)?.owner : rows.at(-1)?.name;
        more.hidden = rows.length < TRACKED_PAGE_SIZE;
        more.textContent = 'Load more choices';
        feedback.textContent = options.length ? 'Select names to add or remove them.' :
          agentList ? 'No registered agents found.' : 'No saved skills yet. You can enter future skill names above.';
      } catch (error) {
        if (current() && version === generation) feedback.textContent = error.message;
      } finally { if (version === generation) more.disabled = false; }
    });
    target.append(feedback, chips, more);
    target.addEventListener('toggle', () => { if (target.open && !loaded) more.click(); });
    if (agentList) more.click();
  }
  if (remove) {
    publisher.readOnly = recipients.readOnly = skills.readOnly = true;
    members.hidden = chooseSkills.hidden = true;
  } else {
    chooser(members, recipients, true);
    chooser(chooseSkills, skills, false);
    form.append(el('p', 'Use lowercase words, digits and single hyphens for the group and skill names. Select 1–64 recipients and 1–32 skills.', 'hint'));
  }
  const notice = remove ? 'Deletion stops future automatic delivery and closes pending group reviews. Installed files and earlier approved grants remain.'
    : group ? 'Changing the publisher, recipients or skills closes pending group reviews and requires fresh approvals. Earlier approved grants remain.'
    : 'Enable this group on the publisher and recipients. A reviewer must approve each release before delivery.';
  const preview = el('p', null, 'hint');
  form.append(el('p', notice), preview);
  const confirm = field(form, remove ? 'Confirm group deletion' : 'Confirm publisher, recipients and skills', 'checkbox', true);
  const submit = el('button', title, remove ? 'danger' : 'primary');
  const feedback = el('p', null, 'field-error');
  feedback.setAttribute('role', 'alert');
  form.append(feedback, submit);
  const refresh = event => {
    if (event?.target !== confirm) confirm.checked = false;
    const agents = splitIds(recipients.value), names = splitIds(skills.value);
    preview.textContent = `${quantity(names.length, 'skill')} · ${quantity(agents.length, 'recipient')}`;
    feedback.textContent = '';
  };
  form.addEventListener('input', refresh);
  refresh();
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (active.writing || !current() || !confirm.checked) return;
    const payload = {id: id.value.trim(), ...(group && {expected_generation: group.generation})};
    if (!remove) {
      const agents = splitIds(recipients.value), names = splitIds(skills.value), owner = publisher.value.trim();
      if (!validSlug(payload.id) || !names.length || names.length > 32 || !names.every(validSlug) || new Set(names).size !== names.length) {
        feedback.textContent = 'Enter a valid group ID and up to 32 unique skill names, each at most 64 characters.';
        return;
      }
      if (!validOwner(owner) || !agents.length || agents.length > 64 || !agents.every(validOwner) ||
          agents.includes(owner) || new Set(agents).size !== agents.length) {
        feedback.textContent = 'Choose a publisher and up to 64 different recipient IDs. The publisher cannot be a recipient.';
        return;
      }
      Object.assign(payload, {publisher: owner, agents, skills: names});
    }
    active.writing = form.inert = $('close').disabled = true;
    try {
      await rpc(active, remove ? 'tracked_group_delete' : 'tracked_group_save', payload);
      if (!current()) return;
      dialog.close();
      const refresh = focusSection('groups'), page = revision;
      await refresh;
      if (session === active && page === revision) {
        const message = `Group ${payload.id} ${remove ? 'deleted' : 'saved'}.`;
        $('status').textContent = message + ($('status').dataset.tone === 'error' ? ' Refresh failed. ' + $('status').textContent : '');
      }
    } catch (error) {
      if (!current()) return;
      feedback.textContent = error instanceof RegistryRejection ? error.message :
        'Could not confirm this change. Close the editor and refresh the groups before trying again.';
      confirm.checked = false;
    } finally {
      active.writing = form.inert = $('close').disabled = false;
    }
  });
  (group ? remove ? confirm : publisher : id).focus();
}

// Generate a merge example locally. The browser cannot read the token file or
// change runtime settings, and the command contains validated, quoted IDs only.
function syncSetup(active, owner = '', last = null, group = null, resume = null) {
  const {view, current} = openAgentDialog(active, resume ? 'Resume a restored skill' : 'Set up automatic sync');
  const form = el('form', null, 'setup-form');
  const fields = el('div', null, 'form-grid');
  const runtime = field(fields, 'Agent runtime', 'select', true, Object.entries(runtimes), last?.runtime || 'hermes-profile');
  const output = resume ? null : field(fields, 'Generate for', 'select', true,
    [['host', 'Automatic sync on an agent'], ['preview', 'Offline backup preview'], ['pass', 'One manual sync pass']], 'host');
  const manual = () => Boolean(resume) || output.value !== 'host';
  const preview = () => output?.value === 'preview';
  const agent = field(fields, 'Registry agent ID', 'text', true);
  agent.maxLength = 128;
  agent.placeholder = 'my-agent';
  agent.value = owner;
  agent.readOnly = Boolean(owner && !group);
  if (group) {
    const agents = el('datalist');
    agents.id = 'group-setup-agents';
    agent.setAttribute('list', agents.id);
    for (const name of [group.publisher, ...group.agents]) agents.append(new Option(name, name));
    fields.append(agents);
  }
  const registry = field(fields, 'Registry URL', 'url', true);
  registry.value = location.origin;
  const executable = field(fields, 'Skillstore executable', 'text', true);
  executable.placeholder = '/home/you/.soulsteads/bin/soulsteads-skillstore';
  const token = field(fields, 'Private token file path', 'text', true);
  token.placeholder = '/home/you/.soulsteads/skillstore/agent.token';
  const groups = field(fields, 'Group IDs, separated by commas', 'text');
  groups.placeholder = 'Optional';
  groups.value = group?.id || last?.groups.join(', ') || '';
  const profile = field(fields, 'Harness skills directory', 'text', true);
  profile.value = '/srv/agent/skills';
  const home = field(fields, 'Agent profile directory', 'text', true);
  const workspace = field(fields, 'OpenClaw workspace directory', 'text', true);
  workspace.placeholder = '/srv/agents/atlas';
  const launch = field(fields, 'Harness startup policy', 'select', true, [
    ['continue', 'Sync and warn on errors'], ['required', 'Require a successful sync'], ['manual', 'Manual sync only'],
  ], 'continue');
  const timeout = field(fields, 'Sync timeout in seconds', 'number', true);
  timeout.min = '1';
  timeout.max = '300';
  timeout.value = '25';
  const requestTimeout = field(fields, 'Registry request timeout in seconds', 'number', true);
  requestTimeout.min = '1';
  requestTimeout.max = '60';
  requestTimeout.value = '10';
  const interval = field(fields, 'Idle check interval in minutes', 'number', true);
  interval.max = '1440';
  const selection = field(fields, 'Apply sync to', 'select', true, [
    ['all', 'All eligible skills'], ['include', 'Only selected skills'], ['exclude', 'All except selected skills'],
  ], last?.selection || 'all');
  const names = field(fields, 'Skill names, separated by commas', 'text', true);
  names.placeholder = 'review-docs, release-checklist';
  const clawId = field(fields, 'OpenClaw agent', 'text', true);
  clawId.value = 'main';
  const loadPath = field(fields, 'OpenClaw plugin directory', 'text', true);
  loadPath.value = '/srv/agent/plugins/skillstore-sync';
  const modes = el('div', null, 'setup-modes');
  const backup = field(modes, 'Back up new and changed private skills', 'checkbox');
  backup.checked = last?.backup ?? true;
  const updates = field(modes, 'Update clean catalog installs to newer reviewed releases', 'checkbox');
  updates.checked = last?.catalog_updates ?? true;
  const note = el('p', null, 'hint');
  const feedback = el('p', null, 'field-error');
  feedback.setAttribute('role', 'alert');
  const result = el('div', null, 'setup-result');
  const submit = el('button', '', 'primary');
  const setMode = () => {
    const claw = runtime.value.startsWith('openclaw');
    const local = manual();
    const entry = (control, visible) => { control.disabled = control.parentElement.hidden = !visible; };
    for (const control of [loadPath, clawId]) entry(control, claw && !local);
    for (const control of [profile, launch]) entry(control, runtime.value === 'harness-profile' && !local);
    entry(timeout, !local);
    entry(requestTimeout, !preview());
    entry(interval, runtime.value !== 'harness-profile' && !local);
    if (interval.min !== (claw ? '1' : '60')) {
      interval.min = claw ? '1' : '60';
      interval.value = interval.min;
    }
    entry(selection, !resume);
    entry(names, !resume && selection.value !== 'all');
    entry(home, local);
    entry(workspace, local && runtime.value === 'openclaw-workspace');
    home.placeholder = claw ? '/srv/agent/.openclaw' : runtime.value === 'hermes-profile' ? '/srv/agent/.hermes' : '/srv/agent';
    entry(groups, !resume && !preview());
    modes.hidden = Boolean(resume) || preview();
    submit.textContent = resume ? 'Generate resume request' : preview() ? 'Generate preview request'
      : local ? 'Generate sync request' : 'Generate configuration';
    interval.title = claw ? 'Every 1 to 1440 minutes while the gateway runs' : 'Every 60 to 1440 minutes when Hermes is idle';
    note.textContent = local ? (claw ? 'Use the OpenClaw state directory as the profile.' :
      'Use the agent profile directory that contains skills and skillstore-sync.') +
      (preview() ? ' Preview checks local backup candidates only. The registry address and token path are validated but unused. No credentials are read and nothing is uploaded or installed.'
        : ' Run the request on that host with its dedicated agent token.') : (claw ? runtime.value.endsWith('workspace')
      ? 'Choose an agent with an absolute workspace path. Give each agent a separate workspace and token.'
      : 'This scope uses the shared OpenClaw profile skills directory. Use workspace scope to isolate individual agents.'
      : runtime.value === 'hermes-profile' ? 'The plugin uses the skills directory inside the selected Hermes profile.'
        : 'Use the Harness agent ID as the registry ID. Select a private directory ending in /skills.') +
      ' Use HTTPS outside loopback. The sync timeout limits the whole pass, including all registry requests.';
  };
  selection.addEventListener('change', setMode);
  runtime.addEventListener('change', setMode);
  output?.addEventListener('change', setMode);
  setMode();
  view.append(el('p', 'Generate a configuration for the agent host. Enter paths only. No tokens or files are read here.'));
  view.append(el('p', 'Enter the actual absolute executable path on the agent host (ordinary installations use ~/.soulsteads/bin) and an agent-owned private token file. Use that host’s home, not the registry host or browser location.', 'hint'));
  if (group) view.append(el('p', `Set up ${group.publisher} as publisher and ${group.agents.join(', ')} as ${group.agents.length === 1 ? 'recipient' : 'recipients'}. Generate one example per agent.`));
  form.append(fields, note);
  if (!resume && last?.selection) form.append(el('p', 'The last pass used a local skill list. Re-enter the names from the agent configuration to keep that restriction.', 'hint'));
  form.append(modes, el('p', resume
    ? `Resume only ${resume.name} at revision ${resume.revision}. Stage the exact restored files first. No updates or uploads run during resume.`
    : 'Private backup includes eligible skill instructions and supporting files. Check for sensitive content first. Group sync also allows approved first installs.', 'hint'),
    feedback, submit);
  view.append(form, result);
  form.addEventListener('input', () => { result.replaceChildren(); feedback.textContent = ''; });
  const snippet = (label, help, value) => {
    const block = el('section', null, 'snippet');
    const code = pre(value);
    code.tabIndex = 0;
    const copy = button('Copy ' + label.toLowerCase(), async () => {
      try {
        await navigator.clipboard.writeText(value);
        if (current()) copy.textContent = 'Copied';
      } catch {
        if (!current()) return;
        const range = document.createRange();
        range.selectNodeContents(code);
        window.getSelection().removeAllRanges();
        window.getSelection().addRange(range);
        code.focus();
        copy.textContent = 'Selected for manual copy';
      }
    });
    block.append(el('h3', label), el('p', help), code, copy);
    result.append(block);
  };
  form.addEventListener('submit', event => {
    event.preventDefault();
    const id = agent.value.trim(), allowed = groups.disabled ? [] : splitIds(groups.value);
    const problem = message => { feedback.textContent = message; };
    if (!validOwner(id) || (group && ![group.publisher, ...group.agents].includes(id))) {
      return problem('Choose a valid registry agent ID for this profile.');
    }
    const harness = runtime.value === 'harness-profile';
    if (harness && !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(id)) return problem('Harness IDs use lowercase letters, digits, hyphens and underscores, up to 64 characters.');
    if (!resume && !preview() && !backup.checked && !updates.checked && !allowed.length) return problem('Enable backup, catalog updates or at least one group.');
    if (group && !preview() && id === group.publisher && !backup.checked) return problem('The publisher needs private backup enabled.');
    if (allowed.length > 16 || !allowed.every(validSlug) || new Set(allowed).size !== allowed.length) {
      return problem('Enter up to 16 unique group IDs using lowercase words, digits and single hyphens.');
    }
    let address;
    try { address = new URL(registry.value); } catch { return problem('Enter the complete registry URL.'); }
    if (address.username || address.password || /[?#\\\s]/.test(registry.value) ||
        (address.protocol !== 'https:' && !(address.protocol === 'http:' &&
          (/^127\./.test(address.hostname) && /^\d+(\.\d+){3}$/.test(address.hostname) || ['localhost', '[::1]'].includes(address.hostname))))) {
      return problem('Use HTTPS or local loopback HTTP. Remove credentials, query parameters and fragments.');
    }
    for (const input of [token, executable, profile, loadPath, home, workspace]) {
      if (input.disabled) continue;
      const path = input.value;
      if (!path.startsWith('/') || path.slice(1).split('/').some(part => ['', '.', '..'].includes(part)) || /[\x00-\x1f\x7f]/.test(path)) {
        input.focus();
        return problem('Use absolute file paths without dot segments or trailing slashes.');
      }
    }
    if (harness && !manual()) {
      const protectedPaths = [profile.value, profile.value.replace(/\/skills$/, '/skillstore-sync')];
      if (profile.value === '/skills' || !profile.value.endsWith('/skills') ||
          [token, executable].some(c => protectedPaths.some(p => c.value === p || c.value.startsWith(p + '/')))) {
        return problem('Choose a private profile ending in /skills. Keep the token and executable outside skills and skillstore-sync.');
      }
    }
    const profile_sync = preview() || resume ? {backup: true} :
      {backup: backup.checked, catalog_updates: updates.checked, groups: allowed};
    if (!requestTimeout.disabled) profile_sync.request_timeout_secs = Number(requestTimeout.value);
    if (!names.disabled) {
      const values = splitIds(names.value);
      if (!values.length || values.length > 128 || !values.every(validSlug) || new Set(values).size !== values.length) {
        return problem('Enter 1 to 128 distinct skill names using lowercase words, digits and single hyphens.');
      }
      profile_sync[selection.value] = values;
    }
    const settings = {owner: id, registry: address.href.replace(/\/+$/, ''), executable: executable.value, token_file: token.value, profile_sync};
    const quote = JSON.stringify;
    const shell = value => "'" + value.replaceAll("'", "'\\''") + "'";
    const program = shell(executable.value);
    result.replaceChildren();
    if (manual()) {
      const root = workspace.disabled ? home.value : workspace.value;
      const state_dir = home.value + '/skillstore-sync' + (workspace.disabled ? '' : '/' + id);
      const inside = (path, parent) => path === parent || path.startsWith(parent + '/');
      if (inside(state_dir, root + '/skills') || inside(root + '/skills', state_dir) ||
          [token, executable].some(c => inside(c.value, root + '/skills') || inside(c.value, state_dir))) {
        return problem('Keep the skills tree, sync journal, token and executable separate.');
      }
      const request = {schema: 1, profile: home.value, scope: runtime.value, root, state_dir, ...settings};
      if (resume) request.resume = resume;
      if (preview()) request.preview = true;
      snippet(resume ? 'Resume request' : preview() ? 'Preview request' : 'Sync request',
        'Keep this file private. Save the JSON as request.json on the agent host and run the configured Skillstore executable with the command below.',
        JSON.stringify(request, null, 2));
      result.append(pre(program + (preview() ? ' auto-sync --preview' : ' auto-sync') + ' < ./request.json'));
      if (preview()) result.append(el('p', 'Review the eligible skills, file counts and byte totals. Resolve blocked items or exclude them before enabling backup. Registry history and update availability are checked only during a real pass.', 'hint'));
      result.querySelector('pre').focus();
      return;
    }
    if (!harness) Object.assign(settings, {timeout_secs: Number(timeout.value), interval_minutes: Number(interval.value)});
    if (runtime.value.startsWith('openclaw') && !clawId.value.trim()) return problem('Enter the configured OpenClaw agent name.');
    if (active.tracked.operate) snippet('Token command',
      'For a new agent, run this on the registry host with your registry directory and an unused file in a private folder. Transfer the file securely to the configured path with mode 0600. Reuse an existing dedicated token if available.',
      `soulsteads-skillstore --store ./registry --kind agent token '${id}' --token-file './${id}.token'`);
    if (!harness) {
      const hermes = runtime.value === 'hermes-profile';
      const destination = hermes ? '"${HERMES_HOME:-$HOME/.hermes}/plugins/skillstore-sync"' : shell(loadPath.value);
      snippet('Plugin command', 'For a new installation, run on the agent host as the profile owner. Create the parent directory first. This command refuses to replace an existing plugin.',
        program + ' sync-plugin ' + (hermes ? 'hermes ' : 'openclaw ') + destination);
    }
    if (runtime.value === 'hermes-profile') {
      const config = [
        'plugins:', '  enabled:', '    - skillstore-sync', '  entries:', '    skillstore-sync:', '      settings:', '        auto_sync: true',
        ...Object.entries(settings).map(([key, value]) => `        ${key}: ${quote(value)}`),
      ].join('\n');
      snippet('Hermes configuration', 'Merge these entries into the selected profile’s config.yaml and start a fresh session. The first pass runs at registration.', config);
    } else if (harness) {
      const data = ['[agent]', 'id = ' + quote(id), '', '[skills]', 'roots = ' + quote([profile.value]),
        '', '[skills.sync]', 'root_index = 0', ...Object.entries({registry: settings.registry, executable: settings.executable,
          token_file: settings.token_file, on_start: launch.value !== 'manual', required: launch.value === 'required',
          timeout_secs: Number(timeout.value), ...profile_sync}).map(([key, value]) => `${key} = ${quote(value)}`)];
      snippet('Harness configuration', 'Merge these keys into your trusted agent.toml. Keep existing roots and point root_index at the selected root, starting at zero. Run soulsteads-harness --config agent.toml skill-sync --check locally. Remove --check to sync now.', data.join('\n'));
    } else {
      const config = {agent: clawId.value.trim(), scope: runtime.value.endsWith('workspace') ? 'workspace' : 'profile', ...settings};
      snippet('OpenClaw configuration', 'Merge into openclaw.json, keeping existing allowlist and load paths. Append one binding per agent and reload the gateway.',
        JSON.stringify({plugins: {allow: ['skillstore-sync'], load: {paths: [loadPath.value]},
          entries: {'skillstore-sync': {enabled: true, config: {bindings: [config]}}}}}, null, 2));
    }
    result.append(el('p', 'After the first pass, check the agent library for a new revision. Inspect the runtime logs if no report appears.', 'hint'));
    const heading = result.querySelector('h3');
    heading.tabIndex = -1;
    heading.focus();
  });
  (owner ? runtime : agent).focus();
}

function deliveryDetails(active, group, current) {
  const details = el('details', null, 'delivery');
  const content = el('div');
  const status = el('p', null, 'hint');
  status.setAttribute('role', 'status');
  let request = 0;
  const load = async () => {
    const version = ++request;
    if (!details.open || !current()) return;
    const visible = () => current() && version === request && details.open;
    status.textContent = 'Checking group membership and approvals…';
    content.replaceChildren();
    try {
      const progress = await rpc(active, 'tracked_group_status', {id: group.id, expected_generation: group.generation});
      if (!visible()) return;
      if (progress.id !== group.id || progress.generation !== group.generation) throw new Error('Group changed. Refresh the group list.');
      status.textContent = 'Each recipient confirms clean installs on its last sync. A missing confirmation can mean an older report, a filter or a blocked update.';
      content.append(el('h4', 'Last reported settings'));
      for (const member of progress.members) {
        const row = el('div', null, 'delivery-row');
        row.append(el('strong', member.owner), !member.registered ? pill('No agent token', 'danger') :
          member.enabled ? pill('Group enabled', 'success') : member.reported_at ? pill('Setup needed', 'warning') : pill('Waiting for report'),
          localTime(member.reported_at, 'No report yet'));
        if (oldReport(member)) row.append(pill('Over 24 hours old', 'warning'));
        content.append(row);
      }
      content.append(el('h4', 'Publisher revisions'));
      for (const skill of progress.skills) {
        const row = el('div', null, 'delivery-row');
        const state = !skill.head ? 'No backup' : skill.head !== skill.submitted ? 'Waiting for publisher'
          : `Revision ${skill.submitted} · ${skill.status}`;
        row.append(el('strong', skill.name),
          pill(state, skill.head && skill.head === skill.submitted && skill.status === 'reviewed' ? 'success' : 'warning'),
          el('span', skill.approved ? `Revision ${skill.approved} available` : 'No approved release', 'hint'));
        if (skill.approved) {
          const recipients = progress.members.filter(member => member.owner !== group.publisher);
          const count = recipients.filter(member => member.confirmed?.includes(skill.name)).length;
          const receipts = el('details', null, 'confirmations');
          const title = el('summary', `${count} of ${recipients.length} confirmed revision ${skill.approved}`);
          receipts.append(title);
          for (const member of recipients) {
            const entry = el('div', null, 'delivery-row');
            const confirmed = member.confirmed?.includes(skill.name);
            entry.append(button(member.owner, () => selectOwner(active, member.owner), 'text-action'),
              confirmed ? pill('Confirmed', 'success') : pill('Unconfirmed'),
              localTime(member.reported_at, 'No report yet'));
            if (oldReport(member)) entry.append(pill('Over 24 hours old', 'warning'));
            receipts.append(entry);
          }
          row.append(receipts);
        }
        content.append(row);
      }
      if (active.tracked.review) content.append(button('Go to revision review', () => focusSection('tracked-review')));
    } catch (error) { if (visible()) status.textContent = error.message; }
  };
  details.append(el('summary', 'Check setup and approvals'), button('Refresh delivery status', load, 'text-action'), status, content);
  details.addEventListener('toggle', load);
  return details;
}
