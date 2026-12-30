"use strict";
// Only enumerated presentation choices cross a session boundary. Filters, pins,
// agent IDs, configuration examples and fetched records stay in memory.
const displayKey = 'soulsteads.skillstore.display.v1';
const systemTheme = matchMedia('(prefers-color-scheme: dark)');
const displayChoices = {
  theme: ['Appearance', [['light', 'Light'], ['dark', 'Dark'], ['system', 'Use device setting']]],
  density: ['Spacing', [['regular', 'Comfortable'], ['compact', 'Compact']]],
  layout: ['Library layout', [['grid', 'Cards'], ['list', 'List']]],
  order: ['Catalog order', [['asc', 'Name A–Z'], ['desc', 'Name Z–A'], ['versions', 'Most releases']]],
  size: ['Results per page', [['12', '12'], ['24', '24'], ['48', '48'], ['96', '96']]],
  start: ['Start page', [['catalog', 'Global catalog'], ['tracked', 'Agent skills'], ['groups', 'Sync groups'],
    ['administration', 'Catalog release review'], ['tracked-review', 'Agent revision review'],
    ['proposals', 'Proposals'], ['activity', 'Activity'], ['registry', 'Registry']]],
};
function checkedDisplayOptions(source = {}) {
  return Object.fromEntries(Object.entries(displayChoices).map(([key, [, choices]]) =>
    [key, choices.find(([value]) => value === source?.[key])?.[0] ?? choices[0][0]]));
}
let displayOptions = checkedDisplayOptions();

function initDisplay() {
  $('connect-origin').textContent = location.origin;
  $('registry-origin').textContent = location.host;
  const update = () => {
    document.documentElement.dataset.theme = displayOptions.theme === 'system'
      ? systemTheme.matches ? 'dark' : 'light' : displayOptions.theme;
    document.documentElement.dataset.density = displayOptions.density;
  };
  try { displayOptions = checkedDisplayOptions(JSON.parse(localStorage.getItem(displayKey))); } catch {}
  update();
  systemTheme.addEventListener('change', update);
  const dialog = $('display'), form = $('display-form');
  const options = el('div', null, 'form-grid');
  const inputs = Object.entries(displayChoices).map(([key, [label, choices]]) =>
    [key, field(options, label, 'select', true, choices, displayOptions[key])]);
  const setFields = defaults => inputs.forEach(([key, input]) => { input.value = defaults[key]; });
  const actions = el('div', null, 'actions');
  actions.append(el('button', 'Save preferences', 'primary'), button('Restore defaults', () => setFields(checkedDisplayOptions())));
  const feedback = el('p', null, 'field-error');
  feedback.setAttribute('role', 'alert');
  form.append(options, el('p', 'If your role cannot open the start page, the catalog opens instead.', 'hint'), actions, feedback);
  $('preferences').addEventListener('click', () => {
    setFields(displayOptions);
    feedback.textContent = '';
    dialog.showModal();
  });
  $('display-close').addEventListener('click', () => dialog.close());
  form.addEventListener('submit', event => {
    event.preventDefault();
    const before = displayOptions;
    displayOptions = checkedDisplayOptions(Object.fromEntries(inputs.map(([key, input]) => [key, input.value])));
    update();
    // Apply in place so open upload forms and private drafts survive the change.
    if (session?.browse) {
      for (const [page, state] of Object.entries(session.browse)) {
        if (before.layout !== displayOptions.layout) state.layout = displayOptions.layout;
        if (page === 'catalog' && before.order !== displayOptions.order) state.order = displayOptions.order;
        if (before.size !== displayOptions.size || state.order !== before.order) state.page = 0;
      }
      session.applyDisplay?.();
    }
    try {
      localStorage.setItem(displayKey, JSON.stringify(displayOptions));
      dialog.close();
    } catch {
      feedback.textContent = 'Changes applied for now. This browser did not allow saving preferences.';
    }
  });
  document.addEventListener('keydown', event => {
    if (!session || event.ctrlKey || event.metaKey || event.altKey || event.defaultPrevented ||
        document.querySelector('dialog[open]') || event.target.closest?.('input, textarea, select, [contenteditable]')) return;
    const input = $('view').querySelector('input[type=search]');
    if (event.key === '/' && input?.getClientRects().length) {
      event.preventDefault();
      input.focus();
      input.select();
    }
  });
}

function accessLabel(active) {
  return [active.tracked.operate && 'Operator', active.tracked.own && 'Agent',
    active.tracked.review && 'Reviewer'].filter(Boolean).join(' · ') || 'Catalog access';
}
function pill(text, tone = 'neutral') {
  return el('span', text, `pill ${tone}`);
}
function localTime(timestamp, empty = 'No report') {
  if (!timestamp) return el('span', empty, 'hint');
  const date = new Date(timestamp);
  if (!Number.isFinite(date.getTime())) return el('span', timestamp);
  const time = el('time', date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }));
  time.dateTime = date.toISOString();
  time.title = timestamp;
  return time;
}
function matchesTerms(text, query) {
  const lower = text.toLowerCase();
  return query.trim().toLowerCase().split(/\s+/).every(term => lower.includes(term));
}
function glyph(name) {
  const paths = {
    bookmark: 'M6 3H18V21L12 17L6 21Z',
    grid: 'M3 3H10V10H3ZM14 3H21V10H14ZM3 14H10V21H3ZM14 14H21V21H14Z',
    list: 'M3 5H5M9 5H21M3 12H5M9 12H21M3 19H5M9 19H21',
    package: 'M3 7L12 2L21 7V17L12 22L3 17ZM3 7L12 12L21 7M12 12V22M7.5 4.5L16.5 9.5',
    proposal: 'M4 16L16 4L20 8L8 20L3 21ZM14 6L18 10',
    arrow: 'M4 12H20M14 6L20 12L14 18',
    agent: 'M5 7H19Q21 7 21 9V18Q21 20 19 20H5Q3 20 3 18V9Q3 7 5 7M12 3V7M8 12V14M16 12V14',
    group: 'M9 3H15V9H9ZM2 16H8V22H2ZM16 16H22V22H16ZM5 16V12H19V16M12 9V12',
  };
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  for (const [key, value] of Object.entries({'aria-hidden': 'true', viewBox: '0 0 24 24', fill: 'none',
    width: 18, height: 18, stroke: 'currentColor', 'stroke-width': '1.8', 'stroke-linecap': 'round', 'stroke-linejoin': 'round'})) {
    svg.setAttribute(key, value);
  }
  const path = document.createElementNS(svg.namespaceURI, 'path');
  path.setAttribute('d', paths[name]);
  svg.append(path);
  return svg;
}
function iconButton(icon, label, handler) {
  const control = button(null, handler, 'icon-control');
  control.append(glyph(icon));
  control.title = label;
  control.setAttribute('aria-label', label);
  return control;
}
function pager(target, state, rows, render, anchor) {
  const size = Number(displayOptions.size);
  const pages = Math.ceil(rows.length / size);
  state.page = Math.min(Math.max(0, pages - 1), state.page);
  target.hidden = pages <= 1;
  target.replaceChildren();
  if (pages > 1) {
    const move = delta => {
      state.page += delta;
      render();
      anchor.tabIndex = -1;
      anchor.focus({preventScroll: true});
      anchor.scrollIntoView({block: 'start'});
    };
    const prev = button('Previous', () => move(-1)), next = button('Next', () => move(1));
    prev.disabled = !state.page;
    next.disabled = state.page + 1 === pages;
    target.append(prev, el('span', `Page ${state.page + 1} of ${pages}`), next);
  }
  return rows.slice(state.page * size, (state.page + 1) * size);
}

async function browseLibrary(view, status, active, current, catalog, focusProposal) {
  const type = catalog ? 'catalog' : 'proposals';
  const state = active.browse[type] ??= {
    page: 0, layout: displayOptions.layout, order: catalog ? displayOptions.order : 'newest', facet: 'all',
  };
  const form = el('form', null, 'toolbar panel search-bar');
  const query = field(form, catalog ? 'Name or description' : 'Skill name', 'search');
  query.placeholder = catalog ? 'Search the catalog' : 'Exact skill name';
  const filter = field(form, catalog ? 'Include unreviewed' : 'Open only', 'checkbox');
  query.value = catalog ? active.catalogFilters.query : active.proposalFilters.query;
  filter.checked = catalog ? active.catalogFilters.include_unreviewed : active.proposalFilters.openOnly;
  const submit = el('button', 'Apply filters', 'primary');
  form.append(submit);
  const controls = el('div', null, 'result-tools');
  const facet = field(controls, catalog ? 'Release state' : 'Proposal state', 'select', false,
    catalog ? [['all', 'All skills'], ['pins', 'Bookmarks'], ['reviewed', 'Reviewed'], ['pending', 'Pending review'],
      ['withdrawn', 'Withdrawn'], ['rejected', 'Rejected']] :
      [['all', 'All results'], ['open', 'Open'], ['accepted', 'Accepted'], ['rejected', 'Rejected']], state.facet);
  const order = field(controls, 'Sort by', 'select', false, catalog ? displayChoices.order[1] :
    [['newest', 'Newest first'], ['oldest', 'Oldest first'], ['asc', 'Name A–Z'], ['desc', 'Name Z–A']], state.order);
  const layouts = el('div', null, 'segments');
  const grid = el('div', null, 'grid library-results');
  const pages = el('div', null, 'pager');
  const reset = button('Reset search', () => clear(), 'text-action');
  const modes = ['grid','list'].map(mode => {
    const control = iconButton(mode, mode === 'list' ? 'List view' : 'Card view', () => {
      state.layout = mode;
      render();
    });
    layouts.append(control);
    return control;
  });
  const results = el('div', null, 'result-header');
  controls.append(layouts);
  results.append(status, reset, controls);
  view.append(form, results, grid, pages);
  let items = [], ready = false;
  const clear = () => {
    query.value = '';
    filter.checked = !catalog;
    state.facet = facet.value = 'all';
    query.focus();
    form.requestSubmit(submit);
  };
  const cardFor = item => {
    const card = el('article', null, 'panel card library-card');
    const header = el('div', null, 'card-heading'), icon = el('span', null, 'tile');
    icon.append(glyph(catalog ? 'package' : 'proposal'));
    header.append(icon, el('h3', catalog ? item.name : item.skill || item.id));
    if (catalog) {
      const pin = iconButton('bookmark', `Bookmark ${item.name} for this session`, () => {
        if (active.pins.has(item.name)) active.pins.delete(item.name);
        else active.pins.add(item.name);
        pin.setAttribute('aria-pressed', String(active.pins.has(item.name)));
        if (state.facet === 'pins') { render(); facet.focus(); }
      });
      pin.setAttribute('aria-pressed', String(active.pins.has(item.name)));
      header.append(pin);
    }
    const info = el('div', null, 'card-info');
    const action = button(catalog ? 'View skill' : active.tracked.review ? 'Review proposal' : 'View proposal',
      () => openDetail(catalog, item), 'text-action');
    action.append(glyph('arrow'));
    if (catalog) {
      if (item.latest_reviewed) info.append(el('small', `Reviewed: ${item.latest_reviewed}`, 'pill success reviewed-version'));
      if (item.versions.some(v => v.status === 'pending')) info.append(pill('Pending', 'warning'));
      if (!info.childNodes.length) info.append(pill('No reviewed release'));
      info.append(el('span', `${item.versions.length} ${item.versions.length === 1 ? 'release' : 'releases'}`, 'hint'));
    } else {
      action.dataset.proposalId = item.id;
      info.append(pill(item.status, item.status === 'open' ? 'warning' : item.status === 'accepted' ? 'success' : 'neutral'),
        el('span', `Base ${item.base_version} · ${item.submitted_by.actor}`, 'hint'));
    }
    const footer = el('div', null, 'card-footer');
    footer.append(info, action);
    const description = el('p', catalog ? item.description : item.rationale, 'description');
    card.append(header, description, footer);
    return card;
  };
  function render() {
    if (!current() || !ready) return;
    modes.forEach((control, i) => control.setAttribute('aria-pressed', String(state.layout === (i ? 'list' : 'grid'))));
    grid.dataset.layout = state.layout;
    order.value = state.order;
    const selected = state.facet;
    const data = items.filter(item => selected === 'all' || (catalog
      ? selected === 'pins' ? active.pins.has(item.name) : item.versions.some(v => v.status === selected)
      : item.status === selected));
    const name = x => catalog ? x.name : x.skill;
    data.sort((a, b) => {
      if (state.order === 'versions' && a.versions.length !== b.versions.length) return b.versions.length - a.versions.length;
      if (['newest', 'oldest'].includes(state.order)) return a.submitted_at.localeCompare(b.submitted_at) * (state.order === 'newest' ? -1 : 1);
      return name(a).localeCompare(name(b)) * (state.order === 'desc' ? -1 : 1);
    });
    const filtered = selected !== 'all' || (catalog ? Boolean(active.catalogFilters.query || active.catalogFilters.include_unreviewed)
      : Boolean(active.proposalFilters.query || !active.proposalFilters.openOnly));
    reset.hidden = !filtered || !data.length;
    status.textContent = `${quantity(data.length, catalog ? 'skill' : 'proposal')} found.`;
    if (focusProposal) {
      const index = data.findIndex(p => p.id === focusProposal);
      if (index >= 0) state.page = Math.floor(index / Number(displayOptions.size));
    }
    const page = pager(pages, state, data, render, results);
    grid.replaceChildren(...page.map(cardFor));
    if (!data.length) {
      const empty = el('div', null, 'panel card empty');
      if (filtered) {
        empty.append(el('h3', catalog ? 'No matching skills' : 'No matching proposals'),
          el('p', selected === 'pins' ? 'Use the bookmark icon on a skill to keep it here until you disconnect or reload.'
            : 'Try another search or clear your filters.'), button('Clear filters', clear, 'primary'));
      } else if (catalog) {
        empty.append(el('h3', 'No reviewed skills yet'),
          el('p', 'Submit a skill package, have a reviewer approve the catalog release, then install the reviewed version into an agent home.'));
      } else {
        empty.append(el('h3', 'No open proposals'), el('p', 'There are no proposals waiting for a decision.'));
      }
      grid.append(empty);
    }
  }
  const load = async () => {
    if (!current() || submit.disabled) return;
    const fromSubmit = document.activeElement === submit;
    submit.disabled = facet.disabled = reset.disabled = true;
    ready = false;
    status.textContent = 'Loading…';
    delete status.dataset.tone;
    pages.hidden = true;
    grid.replaceChildren();
    try {
      const q = query.value.trim();
      if (catalog) active.catalogFilters = { query: q, include_unreviewed: filter.checked };
      else active.proposalFilters = { query: q, openOnly: filter.checked };
      items = catalog ? await rpc(active, 'list_skills', active.catalogFilters) :
        await rpc(active, 'list_proposals', { ...(q && { skill: q }), ...(filter.checked && { status: 'open' }) });
      ready = true;
      render();
    } catch (error) {
      if (current()) { status.textContent = error.message; status.dataset.tone = 'error'; }
    } finally {
      if (current()) {
        submit.disabled = facet.disabled = reset.disabled = false;
        if (fromSubmit && document.activeElement === document.body) submit.focus();
      }
    }
  };
  const needsAll = () => ['pending', 'rejected', 'withdrawn', 'accepted'].includes(state.facet);
  facet.addEventListener('change', () => {
    state.facet = facet.value;
    state.page = 0;
    if (needsAll() && (catalog ? !active.catalogFilters.include_unreviewed : active.proposalFilters.openOnly)) {
      filter.checked = catalog;
      load();
    } else render();
  });
  order.addEventListener('change', () => { state.order = order.value; state.page = 0; render(); });
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (needsAll() && filter.checked !== catalog) state.facet = facet.value = 'all';
    state.page = 0;
    load();
  });
  active.applyDisplay = render;
  await load();
  if (focusProposal && current() && document.activeElement === document.body) {
    const result = [...grid.querySelectorAll('[data-proposal-id]')].find(control => control.dataset.proposalId === focusProposal);
    const heading = view.querySelector('h2');
    heading.tabIndex = -1;
    (result ?? heading).focus();
  }
  focusProposal = undefined;
}

async function activitySearch(view, status, active, current) {
  const form = el('form', null, 'toolbar panel search-bar');
  const subject = field(form, 'Subject or skill prefix', 'search');
  const limit = field(form, 'Recent entries', 'select', true, [['25', '25'], ['50', '50'], ['100', '100']], '50');
  const submit = el('button', 'Load events', 'primary');
  form.append(submit);
  const tools = el('div', null, 'result-tools feed-tools');
  const search = field(tools, 'Find in events', 'search'), action = field(tools, 'Event type', 'select');
  const empty = el('p', 'No loaded events match these filters.', 'queue-empty');
  empty.hidden = tools.hidden = true;
  view.append(form, tools, empty);
  function filter() {
    const rows = [...view.querySelectorAll('.activity-entry')];
    for (const row of rows) row.hidden = Boolean(action.value && row.dataset.action !== action.value) ||
      !matchesTerms(row.textContent, search.value);
    const count = rows.filter(row => !row.hidden).length;
    empty.hidden = count > 0 || !rows.length;
    status.textContent = count === rows.length ? `${quantity(count, 'recent event')} (newest first).`
      : `${count} of ${quantity(rows.length, 'loaded event')}.`;
  }
  search.addEventListener('input', filter);
  action.addEventListener('change', filter);
  async function load() {
    if (submit.disabled || !current()) return;
    submit.disabled = true;
    status.textContent = 'Loading events…';
    delete status.dataset.tone;
    while (empty.nextSibling) empty.nextSibling.remove();
    empty.hidden = tools.hidden = true;
    try {
      const key = subject.value.trim();
      const entries = await rpc(active, 'audit', {limit: Number(limit.value), ...(key && {subject: key})});
      if (!current()) return;
      renderActivity(view, entries, status);
      const previous = action.value;
      action.replaceChildren(new Option('All types', ''));
      for (const value of [...new Set(entries.map(e => e.action))].sort()) action.append(new Option(value, value));
      if ([...action.options].some(o => o.value === previous)) action.value = previous;
      tools.hidden = !entries.length;
      filter();
    } catch (error) {
      if (current()) { status.textContent = error.message; status.dataset.tone = 'error'; }
    } finally { submit.disabled = false; }
  }
  form.addEventListener('submit', event => { event.preventDefault(); load(); });
  await load();
}

function registryAccess(active) {
  const box = el('section', null, 'panel access-panel');
  const levels = el('div', null, 'actions');
  levels.append(pill(accessLabel(active), 'success'));
  if (active.tracked.operate || active.tracked.own) levels.append(button('Agent libraries', () => navigate('tracked')));
  if (active.tracked.operate) levels.append(button('Manage groups', () => navigate('groups')));
  if (active.tracked.review) levels.append(button('Review queue', () => navigate('administration')));
  box.append(el('h3', 'Session access'), levels, el('p',
    'Manage tokens and reviewer policy on the registry host with the Skillstore CLI. Reconnect after changing roles.', 'hint'));
  return box;
}
function integritySummary(result) {
  const box = el('section', null, 'panel access-panel');
  box.setAttribute('role', 'status');
  box.append(pill(result.ok ? 'Integrity verified' : 'Review required', result.ok ? 'success' : 'danger'),
    el('p', `${quantity(result.checked, 'stored record')} · ${quantity(result.audit_entries, 'audit entry', 'audit entries')} · ${quantity(result.problems?.length || 0, 'problem')}`));
  if (result.problems?.length) box.append(pre(result.problems));
  box.append(rawRecord('View integrity report', result));
  return box;
}

function showInspection(output, method, result) {
  if (!['diff', 'proposal_diff'].includes(method) || typeof result?.diff !== 'string') {
    if (method === 'release' && result?.provenance) {
      const author = result.provenance.submitted_by;
      output.replaceChildren(metadata([['Submitted by', author?.actor || 'Unknown'], ['Submitted', result.provenance.submitted_at],
        ['Package digest', result.digest], ['Changelog', result.changelog || 'None']]), pre(result));
    } else output.replaceChildren(pre(result));
    return;
  }
  const summary = el('div', null, 'card-info');
  for (const [key, tone] of [['added', 'success'], ['modified', 'warning'], ['removed', 'danger']]) {
    if (Array.isArray(result[key])) summary.append(pill(`${result[key].length} ${key}`, tone));
  }
  const body = el('pre', null, 'diff');
  if (!result.diff.length) body.textContent = 'No text differences.';
  else if (result.diff.length > 256 * 1024) body.textContent = result.diff;
  else {
    // Untrusted package content stays literal, including in the colored diff.
    const lines = result.diff.split('\n');
    lines.forEach((line, i) => {
      const tone = /^(---|\+\+\+|@@)/.test(line) ? 'file' : line.startsWith('+') ? 'plus' : line.startsWith('-') ? 'minus' : '';
      body.append(el('span', line + (i + 1 === lines.length ? '' : '\n'), tone));
    });
  }
  output.replaceChildren(summary, body);
}
function versionComparison(skill, inspect) {
  const panel = el('details', null, 'comparison'), form = el('form', null, 'toolbar');
  const versions = skill.versions.map(v => [v.version, `${v.version} · ${v.status}`]);
  const from = field(form, 'Compare from', 'select', true, versions, versions.at(-2)[0]);
  const to = field(form, 'Compare to', 'select', true, versions, versions.at(-1)[0]);
  const submit = el('button', 'Compare versions');
  const output = el('div');
  output.setAttribute('aria-live', 'polite');
  let generation = 0;
  const invalidate = () => {
    generation++;
    output.replaceChildren();
    submit.disabled = from.value === to.value;
    if (submit.disabled) output.append(el('p', 'Choose two different releases.', 'hint'));
  };
  form.addEventListener('change', invalidate);
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (submit.disabled) return;
    const check = ++generation;
    output.replaceChildren(el('p', 'Comparing packages…'));
    inspect('diff', {name: skill.name, from_version: from.value, to_version: to.value}, output, () => generation === check);
  });
  form.append(submit);
  panel.append(el('summary', 'Compare any two releases'), form, output);
  return panel;
}
