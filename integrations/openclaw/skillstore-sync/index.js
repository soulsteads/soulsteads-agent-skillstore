import { spawn } from "node:child_process";
import path from "node:path";

const DEBOUNCE_MS = 400;
const MAX_COALESCE_MS = 2_000;
const PREPARE_MS = 1_500;
const MAX_BACKGROUND_PASSES = 4;
const MUTATIONS = new Set(["write", "edit", "fs_write", "fs_edit"]);
const WARN = new Set([
  "baseline-changed", "conflict", "invalid-credential", "invalid-registry-receipt",
  "invalid-registry-request", "invalid-skill", "local-check-failed", "permission-denied",
  "registry-unavailable", "remote-drift", "revision-limit", "save-candidates-limit", "state-limit", "unsafe-file",
  "unstable-file", "validation-rejected", "review-candidates-limit", "review-version-conflict",
  "review-guard-unsupported",
  "discovery-directory-changed", "discovery-directory-unavailable", "discovery-directory-limit",
  "discovery-skill-limit", "discovery-path-mismatch", "ambiguous-source", "sensitive-content",
  "session-active", "install-conflict", "update-unconfirmed", "local-edits", "rollback-held", "uninstalled", "assignment-source-unknown",
]);

function options(api, config, multiple) {
  const command = config.reconcile_command ?? [config.executable, "auto-sync"];
  const timeout = config.timeout_secs ?? 25;
  const interval = config.interval_minutes ?? 1;
  if (!Number.isInteger(timeout) || timeout < 1 || timeout > 300 ||
      !Number.isInteger(interval) || interval < 1 || interval > 1440) {
    throw new Error("Invalid sync timeout or interval.");
  }
  if (!["workspace", "profile"].includes(config.scope) || !Array.isArray(command) ||
      !path.isAbsolute(command[0]) || !/^[a-zA-Z0-9][a-zA-Z0-9._:@-]{0,127}$/.test(config.owner || "")) {
    throw new Error("Skillstore sync requires an absolute helper and a valid owner.");
  }
  if (config.profile_sync && (Object.keys(config.skills ?? {}).length || config.discovery ||
      command.length !== 2 || command[1] !== "auto-sync" || command[0] !== config.executable)) {
    throw new Error("Profile sync requires the installed Skillstore executable.");
  }
  const agents = api.config.agents;
  const listed = agents?.list?.find((entry) => entry.id === config.agent);
  if (!listed && (config.agent !== "main" || (agents?.list?.length ?? 0) > 0)) {
    throw new Error("Skillstore sync requires a configured OpenClaw agent.");
  }
  const profile = api.runtime.state.resolveStateDir();
  const workspace = listed?.workspace ?? agents?.defaults?.workspace;
  const root = config.scope === "workspace" ? workspace : profile;
  if (typeof root !== "string" || !path.isAbsolute(root) || !path.isAbsolute(profile)) {
    throw new Error("Skillstore sync requires an explicitly rooted profile or workspace.");
  }
  const { registry, owner, token_file, executable, skills = {}, discovery, profile_sync } = config;
  const scoped = config.scope === "workspace" && (multiple || profile_sync);
  const state_dir = path.join(profile, "skillstore-sync", ...(scoped ? [owner] : []));
  return {
    agent: config.agent,
    timeoutMs: timeout * 1000,
    intervalMs: interval * 60_000,
    workspace,
    command,
    request: {
      schema: 1, profile, root, scope: `openclaw-${config.scope}`,
      state_dir, registry, owner, token_file, executable, skills, discovery, profile_sync,
    },
  };
}

function relevantMutation(event, context, settings, prepare = false) {
  if (context.agentId !== settings.agent || (!prepare &&
      (event.error || !event.result || event.result.isError === true || event.result.details?.error))) {
    return false;
  }
  const details = event.result?.details;
  let written;
  if (MUTATIONS.has(event.toolName)) {
    written = event.params?.path ?? event.params?.file_path;
  } else if (event.toolName === "skill_workshop" && settings.request.scope === "openclaw-workspace") {
    if (prepare) {
      return true;
    }
    if (details?.status === "applied" || details?.status === "written") {
      written = details.skillPath ?? details.filePath;
    }
  } else if (event.toolName === "apply_patch") {
    // Tool completion confirms the patch result. The helper independently scopes the tree.
    return true;
  }
  if (typeof written !== "string" || (!path.isAbsolute(written) && !settings.workspace)) {
    return false;
  }
  const target = path.resolve(settings.workspace ?? settings.request.root, written);
  const skillsRoot = path.join(settings.request.root, "skills");
  function beneath(directory, depth) {
    const relative = path.relative(directory, target);
    return relative !== "" && relative !== ".." && !relative.startsWith(`..${path.sep}`) &&
      !path.isAbsolute(relative) && relative.split(path.sep).length >= depth;
  }
  return (settings.request.profile_sync && beneath(skillsRoot, 2)) ||
    (settings.request.discovery && beneath(path.join(skillsRoot, settings.request.discovery.directory), 2)) ||
    Object.entries(settings.request.skills).some(([name, policy]) => beneath(path.join(skillsRoot, policy.path ?? name), 1));
}

function run(settings, logger, signal, prepare = false) {
  return new Promise((resolve) => {
    const [command, ...args] = settings.command;
    const env = {};
    for (const key of ["PATH", "HOME", "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR"]) {
      if (process.env[key] !== undefined) {
        env[key] = process.env[key];
      }
    }
    const child = spawn(command, args, { env, signal, stdio: ["pipe", "pipe", "ignore"] });
    let response = "";
    const timeout = setTimeout(() => child.kill("SIGKILL"), prepare ? PREPARE_MS : settings.timeoutMs);
    child.stdin.on("error", () => {});
    child.stdout.setEncoding("utf8").on("data", (part) => {
      response += part;
      if (response.length > (settings.request.profile_sync ? 512 : 64) * 1024) {
        child.kill("SIGKILL");
      }
    });
    child.on("error", () => {});
    child.on("close", (code) => {
      clearTimeout(timeout);
      let ready = false;
      try {
        if (code !== 0) {
          throw new Error("helper failed");
        }
        const receipt = JSON.parse(response);
        if (receipt.status !== "busy") {
          if (settings.request.profile_sync && receipt.reported !== true) {
            logger.warn("Skillstore could not confirm sync status. Check registry connectivity.");
          }
          if (settings.request.profile_sync && receipt.summary?.blocked !== 0) {
            logger.warn("Skillstore sync needs attention. Check Agent skills and the configured group memberships.");
          }
          const discovery = receipt.discovery?.status;
          ready = discovery === "ready";
          if (WARN.has(discovery)) {
            logger.warn(`Skillstore discovery: ${discovery}.`);
          }
          for (const [name, outcome] of Object.entries(prepare ? {} : receipt.skills)) {
            if (/^[a-z0-9-]{1,64}$/.test(name) && WARN.has(outcome.status)) {
              if (outcome.status === "review-version-conflict") {
                logger.warn(`Skillstore sync for ${name}: this review version is already bound. Choose an unused version.`);
              } else if (outcome.status === "review-guard-unsupported") {
                logger.warn(`Skillstore sync for ${name}: upgrade the registry and sync helper to resume automatic review.`);
              } else {
                logger.warn(`Skillstore sync for ${name}: ${outcome.status}.`);
              }
            }
          }
        }
      } catch {
        if (!signal.aborted) {
          logger.warn("Skillstore sync could not finish. Check the profile configuration and registry.");
        }
      }
      resolve(ready);
    });
    child.stdin.end(JSON.stringify(prepare ? { ...settings.request, prepare: true } : settings.request));
  });
}

// Many agents can start together or share an idle interval. Limit the
// background helpers contending for the same registry and give each binding
// one place in the queue. A fresh session can take its pending pass directly.
function backgroundQueue() {
  const pending = new Set();
  let running = 0;
  function drain() {
    while (running < MAX_BACKGROUND_PASSES && pending.size) {
      const [pass] = pending;
      pending.delete(pass);
      running++;
      void pass().finally(() => {
        running--;
        drain();
      });
    }
  }
  return {
    enqueue(pass) { pending.add(pass); drain(); },
    cancel(pass) { pending.delete(pass); },
    has(pass) { return pending.has(pass); },
  };
}

function binding(settings, logger, queue) {
  const controller = new AbortController();
  let timer;
  let idle;
  let active;
  let queued = false;
  let queuedAt;
  let gateway = false;
  let prepared = false;
  let preparation;

  async function reconcile() {
    if (controller.signal.aborted) return;
    if (active) {
      await active;
      return;
    }
    clearTimeout(timer);
    queue.cancel(reconcile);
    queued = false;
    queuedAt = undefined;
    active = run(settings, logger, controller.signal).catch(() => {
      if (!controller.signal.aborted) logger.warn("Skillstore could not launch the sync helper.");
      return false;
    });
    try {
      if (await active) {
        prepared = true;
      }
    } finally {
      active = undefined;
    }
    if (queued && !controller.signal.aborted) {
      if (gateway) {
        schedule();
      } else {
        await reconcile();
      }
    }
  }

  function schedule() {
    // Keep one bounded debounce timer and a single queued pass during in-flight work.
    queued = true;
    const now = Date.now();
    queuedAt ??= now;
    if (!active && !controller.signal.aborted && !queue.has(reconcile)) {
      clearTimeout(timer);
      const delay = Math.max(0, Math.min(DEBOUNCE_MS, MAX_COALESCE_MS - (now - queuedAt)));
      timer = setTimeout(() => {
        timer = undefined;
        queue.enqueue(reconcile);
      }, delay);
    }
  }

  return {
    async before(event, context) {
      if (!settings.request.discovery || prepared || !relevantMutation(event, context, settings, true)) return;
      preparation ??= run(settings, logger, controller.signal, true);
      try {
        prepared ||= await preparation;
      } finally {
        preparation = undefined;
      }
    },
    after(event, context) {
      if (!relevantMutation(event, context, settings)) return;
      if (gateway) schedule();
      else {
        // The one-shot CLI can exit as soon as the native tool loop ends.
        queued = true;
        return reconcile();
      }
    },
    session(event) {
      if (settings.request.profile_sync && !event.resumedFrom) return reconcile();
    },
    start() {
      if (gateway || controller.signal.aborted) return;
      gateway = true;
      schedule();
      idle = setInterval(schedule, settings.intervalMs);
      idle.unref();
    },
    stop() {
      clearTimeout(timer);
      clearInterval(idle);
      queue.cancel(reconcile);
      controller.abort();
    },
  };
}

function inside(parent, child) {
  const relative = path.relative(parent, child);
  return relative === "" || (relative !== ".." && !relative.startsWith(".." + path.sep) && !path.isAbsolute(relative));
}

function bindings(api) {
  const multiple = Array.isArray(api.pluginConfig.bindings);
  const configs = multiple ? api.pluginConfig.bindings : [api.pluginConfig];
  if (!configs.length || configs.length > 32 || (multiple && Object.keys(api.pluginConfig).length !== 1)) {
    throw new Error("Expected a list of agent bindings or one agent configuration.");
  }
  const settings = configs.map(config => options(api, config, multiple));
  const owners = new Set();
  const agents = new Map();
  const queue = backgroundQueue();
  for (const item of settings) {
    const skills = path.join(item.request.root, "skills");
    if (owners.has(item.request.owner) || agents.has(item.agent) || settings.some(other =>
        (item !== other && inside(skills, path.join(other.request.root, "skills"))) ||
        [other.command[0], other.request.executable, other.request.token_file, other.request.state_dir].some(
          value => !path.isAbsolute(value) || inside(skills, value)))) {
      throw new Error("Skillstore bindings need independent agents, owners and skill roots.");
    }
    owners.add(item.request.owner);
    agents.set(item.agent, binding(item, api.logger, queue));
  }
  const timeoutMs = Math.max(...settings.map(item => item.timeoutMs)) + 500;
  return {agents, timeoutMs, discovery: settings.some(item => item.request.discovery)};
}

export default {
  id: "skillstore-sync",
  name: "Skillstore Sync",
  register(api) {
    if (api.registrationMode !== "full") return;
    let registered;
    try {
      registered = bindings(api);
    } catch {
      api.logger.warn("Check Skillstore bindings. Choose distinct agents, owners and absolute skill roots, and valid sync intervals.");
      return;
    }
    const {agents, discovery, timeoutMs} = registered;
    if (discovery) {
      api.on("before_tool_call", (event, context) => agents.get(context.agentId)?.before(event, context),
        { priority: -10, timeoutMs: PREPARE_MS + 250 });
    }
    api.on("after_tool_call", (event, context) => agents.get(context.agentId)?.after(event, context), { timeoutMs });
    api.on("session_start", (event, context) => agents.get(context.agentId)?.session(event), { timeoutMs });
    api.on("gateway_start", () => { for (const item of agents.values()) item.start(); });
    api.on("gateway_stop", () => { for (const item of agents.values()) item.stop(); });
  },
};
