// Run the real adapter and CLI against the isolated registry from test_profile_sync.py.
import assert from "node:assert/strict";
import childProcess from "node:child_process";
import {EventEmitter} from "node:events";
import {appendFileSync, readFileSync} from "node:fs";
import {syncBuiltinESMExports} from "node:module";
import {PassThrough} from "node:stream";
import {join} from "node:path";
import {setTimeout as delay} from "node:timers/promises";
import plugin from "../integrations/openclaw/skillstore-sync/index.js";

const {agents, bindings, profile} = JSON.parse(readFileSync(0, "utf8"));
function register(pluginConfig, list = agents, registrationMode = "full") {
  const hooks = {};
  const warnings = [], options = {};
  plugin.register({
    registrationMode, pluginConfig, config:{agents:{list}},
    runtime:{state:{resolveStateDir: () => profile}},
    logger:{warn: message => warnings.push(message)},
    on: (event, callback, opts) => { hooks[event] = callback; options[event] = opts; },
  });
  return {hooks, warnings, options};
}

assert.deepEqual(register({bindings}, agents, "discovery").hooks, {});
const [writer, assistant] = bindings;
for (const invalid of [
  register({bindings:[{...writer, timeout_secs:0}]}),
  register({bindings:[{...writer, interval_minutes:1441}]}),
  register({bindings:[writer, {...assistant, owner:writer.owner}]}),
  register({bindings:[writer, {...assistant, agent:writer.agent}]}),
  register({bindings}, [agents[0], {...agents[1], workspace:agents[0].workspace}]),
  register({bindings:[{...writer, token_file:join(agents[0].workspace, "skills", "credentials")}]}),
]) {
  assert.deepEqual(invalid.hooks, {});
  assert.equal(invalid.warnings.length, 1);
}

const {hooks, warnings, options} = register({bindings:[writer, {...assistant, timeout_secs:45, interval_minutes:15}]});
assert.equal(options.session_start.timeoutMs, 45500);
assert.equal(options.after_tool_call.timeoutMs, 45500);
const context = {agentId:writer.agent};
const file = join(agents[0].workspace, "skills", "writer", "SKILL.md");
const event = {toolName:"edit", params:{path:file}, result:{details:{}}};
const journal = owner => JSON.parse(readFileSync(join(profile, "skillstore-sync", owner, "state.json"), "utf8"));
await hooks.session_start({}, context);
assert.equal(journal(writer.owner).skills.writer.revision, 1);
appendFileSync(file, "Settled edit\n");
await hooks.after_tool_call(event, {agentId:assistant.agent});
await hooks.after_tool_call({...event, error:"failed"}, context);
await hooks.session_start({resumedFrom:"previous"}, context);
assert.equal(journal(writer.owner).skills.writer.revision, 1);
await hooks.after_tool_call(event, context);
assert.equal(journal(writer.owner).skills.writer.revision, 2);

try {
  hooks.gateway_start();
  appendFileSync(file, "Changed by workshop\n");
  for (let i = 0; i < 3; i++) {
    hooks.after_tool_call({toolName:"skill_workshop", result:{details:{status:"applied", skillPath:file}}}, context);
  }
  const end = Date.now() + 12000;
  for (;;) {
    try {
      if (journal(writer.owner).skills.writer.revision === 3 &&
          journal(assistant.owner).skills.assistant?.revision === 1) break;
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
    }
    assert.ok(Date.now() < end, "gateway did not finish both profile passes");
    await delay(50);
  }
  // Wait for the final report after the journal becomes durable.
  await delay(200);
} finally {
  hooks.gateway_stop();
}
assert.deepEqual(warnings, []);

// Hold helpers at the process boundary to exercise a full gateway without
// racing real processes or having to provision 32 registry credentials.
const fleet = Array.from({length:32}, (_, i) => ({id:"agent-" + i, workspace:join(profile, "team-" + i)}));
const config = {bindings:fleet.map(({id}) => ({...writer, owner:id, agent:id}))};
const waiting = new Map();
const started = [];
const spawn = childProcess.spawn;
childProcess.spawn = (_command, _args, {signal}) => {
  const child = Object.assign(new EventEmitter(), {stdin:new PassThrough(), stdout:new PassThrough()});
  child.stdin.on("data", input => {
    const {owner} = JSON.parse(input);
    started.push(owner);
    const finish = () => {
      waiting.delete(owner);
      child.stdout.end('{"reported":true,"summary":{"blocked":0},"skills":{}}');
      child.emit("close", 0);
      signal.removeEventListener("abort", finish);
    };
    signal.addEventListener("abort", finish, {once:true});
    waiting.set(owner, finish);
  });
  return child;
};
syncBuiltinESMExports();
const gateway = register(config, fleet);
try {
  gateway.hooks.gateway_start();
  await delay(550);
  assert.equal(started.length, 4);
  // A session can use its own pending pass now. No second pass on dequeue.
  const session = gateway.hooks.session_start({}, {agentId:"agent-31"});
  assert.equal(waiting.size, 5);
  let ready = false;
  const joined = gateway.hooks.session_start({}, {agentId:"agent-31"}).then(() => { ready = true; });
  await delay(0);
  assert.equal(ready, false);
  waiting.get("agent-31")();
  await Promise.all([session, joined]);
  assert.equal(ready, true);
  while (waiting.size) {
    assert.ok(waiting.size <= 4);
    for (const finish of [...waiting.values()]) finish();
    await delay(0);
  }
  assert.deepEqual([...started].sort(), fleet.map(row => row.id).sort());
  // Shutting down while the queue is full must not start any more helpers.
  for (const {id} of fleet) gateway.hooks.after_tool_call({toolName:"apply_patch",result:{}}, {agentId:id});
  await delay(550);
  assert.equal(waiting.size, 4);
  gateway.hooks.gateway_stop();
  await delay(0);
  assert.equal(waiting.size, 0);
  assert.equal(started.length, 36);
  assert.deepEqual(gateway.warnings, []);
} finally {
  gateway.hooks.gateway_stop();
  childProcess.spawn = spawn;
  syncBuiltinESMExports();
}
