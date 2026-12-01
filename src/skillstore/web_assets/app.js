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
function field(form, title, type, required = false, choices = [], selected) {
  const label = el('label', title);
  const input = el(['textarea', 'select'].includes(type) ? type : 'input');
  if (type === 'select') {
    for (const [value, text] of choices) {
      const option = el('option', text);
      option.value = value;
      input.append(option);
    }
    input.value = selected;
  } else if (type !== 'textarea') input.type = type;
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
    active.tracked = await rpc(active, 'tracked_access');
    if (session !== active) return;
    document.querySelector('[data-section="tracked"]').hidden = !active.tracked.own && !active.tracked.operate;
    document.querySelector('[data-section="tracked-review"]').hidden = !active.tracked.review;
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
  view.replaceChildren(el('h2', { catalog: 'Global skill catalog', proposals: 'Proposal queue', activity: 'Activity',
    registry: 'Registry', tracked: 'Agent skills', 'tracked-review': 'Submitted skill versions' }[next]));
  status.textContent = '';
  for (const tab of tabs) tab.setAttribute('aria-pressed', String(tab.dataset.section === next));
  if (next === 'tracked') {
    await trackedLibrary(view, status, active, current);
  } else if (next === 'tracked-review') {
    await trackedReview(view, status, active, current);
  } else if (next === 'catalog' || next === 'proposals') {
    const catalog = next === 'catalog';
    if (catalog) releaseUpload(view, active, current, status, () => revision);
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
    view.append(pre(active.info), el('p', 'Use the Skillstore CLI on the registry host to manage access tokens and reviewer policy.'));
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

async function encodePackage(file) {
  if (!file?.size) throw new Error('Choose a non-empty skill package.');
  if (file.size > 24 * 1024 * 1024) throw new Error('Package too large (24 MiB maximum).');
  const bytes = new Uint8Array(await file.arrayBuffer());
  const chunks = [];
  // Multiple of three so interior chunks do not have Base64 padding.
  for (let i = 0; i < bytes.length; i += 12288) chunks.push(btoa(String.fromCharCode(...bytes.subarray(i, i + 12288))));
  return chunks.join('');
}

const packageField = ['Skill package (.tar.gz)', 'file', true];
const provenanceFields = [['Source URI', 'text'], ['Source revision', 'text']];
function provenance(uri, revision) {
  return uri || revision ? { source: { ...(uri && { uri }), ...(revision && { revision }) } } : {};
}

function releaseUpload(view, active, current, status, revisionCounter) {
  action(view, 'Submit release candidate', [packageField, ['Release version', 'text', true],
    ...provenanceFields, ['Changelog', 'textarea']], async ([file, version, uri, revision, changelog]) => {
    if (!current() || active.writing) return;
    active.writing = true;
    status.textContent = 'Submitting package…';
    try {
      const package_b64 = await encodePackage(file);
      if (!current()) return;
      const result = await rpc(active, 'submit', { package_b64, version, changelog, ...provenance(uri, revision) });
      if (current()) {
        const refresh = navigate('catalog');
        const nextView = revisionCounter();
        await refresh;
        if (session === active && nextView === revisionCounter()) {
          status.textContent = `${result.name} ${result.version} submitted for review. Select Include unreviewed to find it.`;
        }
      }
    } catch (error) { if (current()) status.textContent = error.message; }
    finally { active.writing = false; }
  });
}

async function downloadBundle(active, current, method, params, filename, status) {
  try {
    const bundle = await rpc(active, method, params);
    if (!current()) return;
    const bytes = Uint8Array.from(atob(bundle.package_b64), c => c.charCodeAt(0));
    const url = URL.createObjectURL(new Blob([bytes], { type: 'application/gzip' }));
    const link = el('a');
    link.href = url; link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) { if (current()) status.textContent = error.message; }
}

// Tracked collection RPCs return up to 200 rows; a full page can be continued.
const TRACKED_PAGE_SIZE = 200;
async function trackedPages({ active, current, target, status, method, params = {}, cursor,
  label, empty, render }) {
  let next;
  const more = button(label, () => load());
  async function load() {
    if (!current() || more.disabled) return;
    more.disabled = true;
    try {
      const items = await rpc(active, method, { ...params, ...next });
      if (!current()) return;
      const page = document.createDocumentFragment();
      if (!items.length && !next) page.append(el('p', empty));
      for (const item of items) page.append(render(item));
      target.insertBefore(page, more.parentNode === target ? more : null);
      status.textContent = '';
      if (items.length === TRACKED_PAGE_SIZE) {
        next = cursor(items.at(-1));
        if (!more.parentNode) target.append(more);
      } else {
        more.remove();
      }
    } catch (error) {
      if (current()) {
        status.textContent = error.message;
        if (!more.parentNode) target.append(more);
      }
    } finally {
      more.disabled = false;
    }
  }
  await load();
}

async function trackedLibrary(view, status, active, current) {
  let owner = active.owner, generation = 0;
  if (active.tracked.operate) {
    const select = el('form', null, 'toolbar panel');
    const target = field(select, 'Agent ID', 'text', true);
    target.maxLength = 128;
    target.value = owner || '';
    view.append(select);
    select.append(el('button', 'Open agent library'));
    select.addEventListener('submit', e => {
      e.preventDefault();
      if (active.writing) return;
      active.owner = target.value.trim();
      navigate('tracked');
    });
    try {
      const owners = await rpc(active, 'tracked_owners');
      if (!current()) return;
      const options = el('datalist'); options.id = 'tracked-agent-ids';
      for (const id of owners) { const o = el('option'); o.value = id; options.append(o); }
      target.setAttribute('list', options.id);
      select.append(options);
    } catch (error) { if (current()) status.textContent = error.message; }
    if (!owner || !current()) return;
  }
  const scope = owner ? { owner } : {};
  const editor = el('form', null, 'panel action');
  const archive = field(editor, 'Skill package (.tar.gz)', 'file', true);
  archive.accept = '.tar.gz,.tgz';
  const expected = field(editor, 'Current revision (0 for a new skill)', 'number', true);
  expected.min = '0'; expected.value = '0';
  const save = el('button', 'Save private revision');
  const list = el('div', null, 'grid');
  view.append(el('p', 'Save a new version without publishing it. Submit an exact revision for global review.'), editor, list);
  editor.append(save);
  const load = async () => {
    const version = ++generation;
    const owns = () => current() && version === generation;
    list.replaceChildren();
    await trackedPages({ active, current: owns, target: list, status, method: 'tracked_list', params: scope,
      cursor: item => ({ after_name: item.name }), label: 'Load more skills', empty: 'No tracked skills yet.',
      render: item => {
        const card = el('article', null, 'panel card'), history = el('div');
        let historyVersion = 0;
        card.append(el('h3', item.name), el('p', item.description), el('p', `Revision ${item.revision}`),
          button('Use current revision for update', () => { expected.value = item.revision; archive.focus(); }),
          button('Show revisions', async () => {
            const version = ++historyVersion;
            const visible = () => owns() && version === historyVersion;
            history.replaceChildren();
            await trackedPages({ active, current: visible, target: history, status, method: 'tracked_history',
              params: { ...scope, name: item.name }, cursor: row => ({ before_revision: row.revision }),
              label: 'Load older revisions', empty: 'No revisions found.', render: r => {
                const spec = { ...scope, name: r.name, revision: r.revision }, row = el('section', null, 'panel release');
                row.append(el('h4', `Revision ${r.revision}`), el('p', `Saved by ${r.saved_by} · ${r.saved_at}`),
                  button('Download revision', () => downloadBundle(active, visible, 'tracked_package', spec,
                    `${r.name}-r${r.revision}.tar.gz`, status)));
                action(row, 'Submit for global review', [['Global version', 'text', true]], async ([version]) => {
                  if (!visible() || active.writing) return;
                  active.writing = true;
                  try {
                    const result = await rpc(active, 'tracked_submit', { ...spec, version });
                    if (visible()) status.textContent = `${r.name} ${version}: ${result.status}.`;
                  } catch (error) { if (visible()) status.textContent = error.message; }
                  finally { active.writing = false; }
                });
                if (r.revision < item.revision) {
                  action(row, `Restore revision ${r.revision} as new saved revision`, [], async () => {
                    if (!visible() || active.writing) return;
                    active.writing = true;
                    try {
                      const bundle = await rpc(active, 'tracked_package', spec);
                      if (!visible()) return;
                      const result = await rpc(active, 'tracked_save', {
                        ...scope, package_b64: bundle.package_b64, expected_revision: item.revision,
                      });
                      if (!owns()) return;
                      const readback = load();
                      const readbackGeneration = generation;
                      await readback;
                      if (current() && generation === readbackGeneration) {
                        status.textContent = result.revision === item.revision
                          ? `Revision ${r.revision} already matches current library content; no new revision was created.`
                          : `Restored revision ${r.revision} as revision ${result.revision}.`;
                      }
                    } catch (error) { if (visible()) status.textContent = error.message; }
                    finally { active.writing = false; }
                  });
                }
                return row;
              },
            });
          }), history);
        return card;
      },
    });
  };
  editor.addEventListener('submit', async e => {
    e.preventDefault();
    const file = archive.files[0], base = expected.valueAsNumber;
    if (!file || active.writing || !Number.isSafeInteger(base) || base < 0) return;
    save.disabled = active.writing = true;
    try {
      const package_b64 = await encodePackage(file);
      if (!current()) return;
      const result = await rpc(active, 'tracked_save', { ...scope, package_b64, expected_revision: base });
      if (current()) {
        editor.reset();
        await load();
        if (current()) status.textContent = `Saved ${result.name}, revision ${result.revision}.`;
      }
    } catch (error) { if (current()) status.textContent = error.message; }
    finally { save.disabled = active.writing = false; }
  });
  await load();
}

async function trackedReview(view, status, active, current) {
  await trackedPages({ active, current, target: view, status, method: 'tracked_reviews',
    cursor: item => ({ after_id: item.id }), label: 'Load more submissions', empty: 'No agent revisions awaiting review.',
    render: item => {
      const row = el('article', null, 'panel card'), ref = { id: item.id };
      row.append(el('h3', `${item.name} ${item.version}`),
        el('p', `${item.owner} · revision ${item.revision} · submitted by ${item.submitted_by}`),
        el('p', `Digest: ${item.digest}`),
        button('Download submitted version', () => downloadBundle(active, current, 'tracked_review_package', ref,
          `${item.name}-${item.version}.tar.gz`, status)));
      for (const decision of ['approve', 'reject']) {
        action(row, decision === 'approve' ? 'Approve and publish globally' : 'Reject submitted version',
          [['Review note', 'textarea']], async ([note]) => {
            if (!current() || active.writing) return;
            active.writing = true;
            try {
              await rpc(active, 'tracked_decide', { ...ref, decision, note });
              if (current()) await navigate('tracked-review');
            } catch (error) { if (current()) status.textContent = error.message; }
            finally { active.writing = false; }
          });
      }
      return row;
    },
  });
}

function action(parent, label, fields, execute) {
  const details = el('details'), form = el('form', null, 'action');
  details.append(el('summary', label), form);
  const inputs = fields.map(spec => field(form, ...spec));
  for (const input of inputs) if (input.type === 'file') input.accept = '.tar.gz,.tgz';
  const confirm = field(form, 'Confirm this registry change', 'checkbox', true);
  const submit = el('button', label, 'danger');
  form.append(submit); parent.append(details);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!confirm.checked || submit.disabled || !form.reportValidity()) return;
    submit.disabled = true;
    try { await execute(inputs.map((input) => input.type === 'file' ? input.files[0] : input.value.trim())); }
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
  const change = async (method, params, success = () => 'Registry updated.') => {
    if (!current() || active.writing) return;
    active.writing = true;
    status.textContent = 'Applying change…';
    $('close').disabled = true;
    try {
      const input = typeof params === 'function' ? await params() : params;
      if (!current()) return;
      const result = await rpc(active, method, input);
      if (current()) {
        dialog.close();
        const refresh = navigate(section);
        const nextView = revision;
        await refresh;
        if (session === active && nextView === revision) $('status').textContent = success(result);
      }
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
      const bases = skill.versions.filter(release => ['reviewed', 'withdrawn'].includes(release.status));
      if (bases.length) {
        const reviewed = skill.latest_reviewed || bases[0].version;
        action(view, 'Propose an improvement', [
          ['Base release', 'select', true, bases.map(base => [base.version, `${base.version} · ${base.status}`]), reviewed],
          packageField, ['Rationale', 'textarea', true], ...provenanceFields,
        ], ([base_version, file, rationale, uri, sourceRevision]) => change('propose', async () => ({
          skill: name, package_b64: await encodePackage(file), rationale,
          base_version, ...provenance(uri, sourceRevision),
        }), proposal => `Proposal ${proposal.id} submitted for review. Open Proposals to follow it.`));
      }
      for (const release of skill.versions) {
        const { version, status } = release;
        const row = el('section', null, 'panel release'), output = el('div');
        row.append(el('h4', `${version} · ${status}`), button('Release details', () => inspect('release', { name, version }, output)));
        row.append(button('Download release', () => downloadBundle(active, current, 'package', { name, version },
          `${name}-${version}.tar.gz`, $('detail-status'))));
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
