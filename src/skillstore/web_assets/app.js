"use strict";
const $ = (id) => document.getElementById(id);
const tabs = [...$('tabs').querySelectorAll('button')];
let session, section, revision = 0, detail = 0;

function el(tag, text, cls) {
  const n = document.createElement(tag);
  if (text != null) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
function button(text, handler) {
  const b = el('button', text);
  b.type = 'button';
  b.addEventListener('click', handler);
  return b;
}
function field(form, title, type, required = false) {
  const label = el('label', title);
  const input = el(type === 'textarea' ? 'textarea' : 'input');
  if (type !== 'textarea') input.type = type;
  input.required = required;
  label.append(input);
  form.append(label);
  return input;
}
function pre(value) {
  return el('pre', typeof value === 'string' ? value : JSON.stringify(value, null, 2));
}
async function rpc(active, method, params = {}) {
  if (session !== active) throw new Error('Disconnected.');
  const res = await fetch('/v1/rpc', {
    method: 'POST', credentials: 'omit', cache: 'no-store', redirect: 'error',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${active.token}` },
    body: JSON.stringify({ method, params }), signal: active.controller.signal,
  });
  if (res.status === 401 || res.status === 403) throw new Error('Access denied. Check your token and role.');
  const data = await res.json();
  if (!res.ok || !data.ok) throw new Error(data.message || `Request failed (${res.status}).`);
  return data.result;
}
function reset() {
  session?.controller.abort();
  session = undefined;
  revision++; detail++;
  $('view').replaceChildren();
  $('detail').close();
  $('detail-content').replaceChildren();
  $('status').textContent = '';
  $('connect').reset();
  $('submit').disabled = false;
  $('connect-panel').hidden = false;
  $('tabs').hidden = $('disconnect').hidden = true;
}
$('connect').addEventListener('submit', async (e) => {
  e.preventDefault();
  const token = $('token').value.trim();
  if (!token || session) return;
  if (!/^[\x21-\x7e]+$/.test(token)) { $('status').textContent = 'Enter a valid access token.'; return; }
  const active = { token, controller: new AbortController() };
  session = active;
  $('token').value = '';
  $('submit').disabled = true;
  $('status').textContent = 'Connecting…';
  try {
    active.info = await rpc(active, 'info');
    if (session !== active) return;
    $('connect-panel').hidden = true;
    $('tabs').hidden = $('disconnect').hidden = false;
    await navigate('catalog');
  } catch (error) {
    if (session === active) { reset(); $('status').textContent = error.message; }
  }
});
$('disconnect').addEventListener('click', () => { reset(); $('token').focus(); });
$('close').addEventListener('click', () => $('detail').close());
$('detail').addEventListener('close', () => {
  if (!$('detail').open) { detail++; $('detail-content').replaceChildren(); $('detail-status').textContent = ''; }
});
window.addEventListener('pagehide', reset);
for (const tab of tabs) tab.addEventListener('click', () => navigate(tab.dataset.section));

async function navigate(next) {
  section = next;
  const active = session, version = ++revision;
  const current = () => session === active && version === revision;
  const view = $('view'), status = $('status');
  view.replaceChildren(el('h2', { catalog: 'Skill catalog', proposals: 'Proposal queue', activity: 'Activity', registry: 'Registry' }[next]));
  status.textContent = '';
  for (const tab of tabs) tab.setAttribute('aria-pressed', String(tab.dataset.section === next));
  if (next === 'catalog' || next === 'proposals') {
    const catalog = next === 'catalog';
    const form = el('form', null, 'toolbar panel'), grid = el('div', null, 'grid');
    const query = field(form, catalog ? 'Name or description' : 'Skill name', 'search');
    const filter = field(form, catalog ? 'Include unreviewed' : 'Open only', 'checkbox');
    filter.checked = !catalog;
    const submit = el('button', 'Apply filters');
    form.append(submit); view.append(form, grid);
    const load = async () => {
      submit.disabled = true;
      status.textContent = 'Loading…'; grid.replaceChildren();
      try {
        const q = query.value.trim();
        const items = catalog ? await rpc(active, 'list_skills', { query: q, include_unreviewed: filter.checked }) :
          await rpc(active, 'list_proposals', { ...(q && { skill: q }), ...(filter.checked && { status: 'open' }) });
        if (!current()) return;
        status.textContent = `${items.length} ${catalog ? 'skills' : 'proposals'} found.`;
        for (const item of items) {
          const card = el('article', null, 'panel card');
          card.append(el('h3', catalog ? item.name : item.skill || item.id),
            el('p', catalog ? item.description : `${item.status} · ${item.id}`));
          if (catalog && item.latest_reviewed) card.append(el('small', `Reviewed: ${item.latest_reviewed}`));
          card.append(button(catalog ? 'View skill' : 'Review proposal', () => openDetail(catalog, item)));
          grid.append(card);
        }
      } catch (error) { if (current()) status.textContent = error.message; }
      finally { if (current()) submit.disabled = false; }
    };
    form.addEventListener('submit', (e) => { e.preventDefault(); if (!submit.disabled) load(); });
    await load();
  } else if (next === 'activity') {
    try { const data = await rpc(active, 'audit', { limit: 50 }); if (current()) view.append(pre(data)); }
    catch (error) { if (current()) status.textContent = error.message; }
  } else {
    view.append(pre(active.info), el('p', 'Use the Skillstore CLI to submit packages and proposals or manage access tokens.'));
    const output = el('div');
    view.append(button('Verify registry', async (e) => {
      const control = e.currentTarget;
      control.disabled = true;
      try { const result = await rpc(active, 'verify'); if (current()) output.replaceChildren(pre(result)); }
      catch (error) { if (current()) output.replaceChildren(el('p', error.message)); }
      finally { control.disabled = false; }
    }), output);
  }
}

function action(parent, label, fields, execute) {
  const details = el('details'), form = el('form', null, 'action');
  details.append(el('summary', label), form);
  const inputs = fields.map(([name, type, required]) => field(form, name, type, required));
  const confirm = field(form, 'Confirm this registry change', 'checkbox', true);
  const submit = el('button', label, 'danger');
  form.append(submit); parent.append(details);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!confirm.checked || submit.disabled || !form.reportValidity()) return;
    submit.disabled = true;
    try { await execute(inputs.map((input) => input.value.trim())); }
    finally { confirm.checked = false; submit.disabled = false; }
  });
}

async function openDetail(catalog, item) {
  const active = session, version = ++detail;
  const dialog = $('detail'), view = $('detail-content'), status = $('detail-status');
  const current = () => session === active && version === detail && dialog.open;
  const name = item.name, id = item.id;
  $('detail-title').textContent = catalog ? name : `Proposal ${id}`;
  $('status').textContent = '';
  view.replaceChildren(); status.textContent = 'Loading…';
  if (!dialog.open) dialog.showModal();
  const inspect = async (method, params, output) => {
    try { const data = await rpc(active, method, params); if (current()) output.replaceChildren(pre(data?.diff ?? data)); }
    catch (error) { if (current()) output.replaceChildren(el('p', error.message)); }
  };
  const change = async (method, params) => {
    if (!current() || active.writing) return;
    active.writing = true;
    status.textContent = 'Applying change…';
    $('close').disabled = true;
    try {
      await rpc(active, method, params);
      if (current()) { dialog.close(); await navigate(section); if (session === active) $('status').textContent = 'Registry updated.'; }
    } catch (error) { if (current()) status.textContent = error.message; }
    finally { active.writing = false; $('close').disabled = false; }
  };
  try {
    if (!catalog) {
      const p = await rpc(active, 'proposal', { proposal_id: id });
      if (!current()) return;
      const output = el('div');
      view.append(pre(p), button('Show proposed changes', () => inspect('proposal_diff', { proposal_id: id }, output)), output);
      if (p.status === 'open') {
        action(view, 'Accept and publish proposal', [['Release version', 'text', true], ['Changelog', 'textarea'], ['Review note', 'textarea']],
          ([version, changelog, note]) => change('decide_proposal', { proposal_id: id, decision: 'accept', version, changelog, note }));
        action(view, 'Reject proposal', [['Review note', 'textarea']],
          ([note]) => change('decide_proposal', { proposal_id: id, decision: 'reject', note }));
      }
    } else {
      const skill = await rpc(active, 'skill_info', { name });
      if (!current()) return;
      view.append(el('p', skill.description), el('h3', 'Releases'));
      for (const release of skill.versions) {
        const { version, status } = release;
        const row = el('section', null, 'panel release'), output = el('div');
        row.append(el('h4', `${version} · ${status}`), button('Release details', () => inspect('release', { name, version }, output)));
        if (skill.latest_reviewed && version !== skill.latest_reviewed) row.append(button('Compare to latest reviewed', () =>
          inspect('diff', { name, from_version: skill.latest_reviewed, to_version: version }, output)));
        row.append(output);
        if (status === 'pending') for (const decision of ['approve', 'reject']) {
          action(row, decision === 'approve' ? 'Approve release' : 'Reject release', [['Review note', 'textarea']],
            ([note]) => change('review', { name, version, decision, note }));
        }
        if (status === 'reviewed') action(row, 'Withdraw release', [['Reason', 'textarea', true]],
          ([reason]) => change('withdraw', { name, version, reason }));
        view.append(row);
      }
    }
    status.textContent = '';
  } catch (error) { if (current()) status.textContent = error.message; }
}
$('detail').addEventListener('cancel', (e) => { if (session?.writing) e.preventDefault(); });
reset();
