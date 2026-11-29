"use strict";

const form = document.querySelector("#search");
const token = document.querySelector("#token");
const query = document.querySelector("#query");
const submit = document.querySelector("#submit");
const clear = document.querySelector("#clear");
const status = document.querySelector("#status");
const results = document.querySelector("#results");
let pending;

function reset() {
  pending?.abort();
  pending = undefined;
  form.reset();
  results.replaceChildren();
  status.textContent = "";
  submit.disabled = false;
}

function showSkills(skills) {
  results.replaceChildren(...skills.map((skill) => {
    const row = document.createElement("li");
    const name = document.createElement("h2");
    const description = document.createElement("p");
    name.textContent = skill.name;
    description.textContent = skill.description;
    row.append(name, description);
    return row;
  }));
  status.textContent = skills.length === 0 ? "No matching skills." :
    `${skills.length} ${skills.length === 1 ? "skill" : "skills"} found.`;
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!token.value.trim() || pending) return;
  const request = new AbortController();
  pending = request;
  submit.disabled = true;
  results.replaceChildren();
  status.textContent = "Searching…";
  try {
    const response = await fetch("/v1/rpc", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token.value.trim()}` },
      body: JSON.stringify({ method: "list_skills", params: { query: query.value.trim() } }),
      cache: "no-store",
      credentials: "omit",
      redirect: "error",
      signal: request.signal,
    });
    if (pending !== request) return;
    if (response.status === 401 || response.status === 403) {
      status.textContent = "Access denied. Check that your token has read access.";
      return;
    }
    if (!response.ok) throw new Error();
    const payload = await response.json();
    if (pending !== request) return;
    if (!payload.ok || !Array.isArray(payload.result)) throw new Error();
    showSkills(payload.result);
  } catch {
    if (pending === request) status.textContent = "Could not load the catalog. Try again.";
  } finally {
    if (pending === request) {
      pending = undefined;
      submit.disabled = false;
    }
  }
});

clear.addEventListener("click", () => {
  reset();
  token.focus();
});
window.addEventListener("pagehide", reset);
reset();
clear.disabled = false;
