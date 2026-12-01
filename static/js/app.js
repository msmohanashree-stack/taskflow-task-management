/* TaskFlow front-end: auth, CRUD, filters, real-time updates (SSE with polling fallback). */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const state = { user: null, tasks: [], stats: null, authMode: "login", editingId: null, es: null, pollTimer: null };
const STATUS_LABEL = { todo: "To Do", in_progress: "In Progress", done: "Done" };

/* ------------------------------------------------------------------ API */
async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || "Request failed");
    err.status = res.status;
    err.details = data.details || {};
    throw err;
  }
  return data;
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("show"), 2400);
}

function showFieldErrors(form, details) {
  $$(".field-error", form).forEach((el) => (el.textContent = details[el.dataset.for] || ""));
}

/* ----------------------------------------------------------------- Auth */
function setAuthMode(mode) {
  state.authMode = mode;
  $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.mode === mode));
  $("#auth-submit").textContent = mode === "login" ? "Login" : "Create account";
  $("#auth-password").autocomplete = mode === "login" ? "current-password" : "new-password";
  $("#auth-error").textContent = "";
  showFieldErrors($("#auth-form"), {});
}

$$(".tab").forEach((t) => t.addEventListener("click", () => setAuthMode(t.dataset.mode)));

$("#auth-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  $("#auth-error").textContent = "";
  showFieldErrors(form, {});
  try {
    const user = await api(`/api/auth/${state.authMode}`, {
      method: "POST",
      body: { username: $("#auth-username").value, password: $("#auth-password").value },
    });
    form.reset();
    await enterApp(user);
  } catch (err) {
    showFieldErrors(form, err.details);
    if (!Object.keys(err.details).length) $("#auth-error").textContent = err.message;
  }
});

$("#logout-btn").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" }).catch(() => {});
  leaveApp();
});

async function enterApp(user) {
  state.user = user;
  $("#user-label").textContent = `${user.username}${user.role === "admin" ? " (admin)" : ""}`;
  $("#scope-wrap").hidden = user.role !== "admin";
  $("#auth-view").hidden = true;
  $("#app-view").hidden = false;
  await refresh();
  connectRealtime();
}

function leaveApp() {
  disconnectRealtime();
  state.user = null;
  state.tasks = [];
  $("#app-view").hidden = true;
  $("#auth-view").hidden = false;
  setAuthMode("login");
}

/* ---------------------------------------------------------------- Tasks */
function queryString() {
  const p = new URLSearchParams();
  const q = $("#search").value.trim();
  if (q) p.set("q", q);
  if ($("#filter-priority").value) p.set("priority", $("#filter-priority").value);
  if (state.user && state.user.role === "admin" && $("#scope-all").checked) p.set("scope", "all");
  const s = p.toString();
  return s ? `?${s}` : "";
}

async function refresh() {
  try {
    const [tasks, stats] = await Promise.all([api(`/api/tasks${queryString()}`), api("/api/stats")]);
    state.tasks = tasks;
    state.stats = stats;
    render();
  } catch (err) {
    if (err.status === 401) return leaveApp();
    toast(err.message);
  }
}

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  Object.entries(props).forEach(([k, v]) => {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  });
  children.forEach((c) => node.append(c));
  return node; // text is always inserted via textContent/append => XSS safe
}

function isOverdue(t) {
  return t.due_date && t.status !== "done" && t.due_date < new Date().toISOString().slice(0, 10);
}

function taskCard(t) {
  const meta = el("div", { class: "meta" },
    el("span", { class: "badge" }, `${t.priority} priority`));
  if (t.due_date) meta.append(el("span", { class: `badge${isOverdue(t) ? " overdue" : ""}` },
    `${isOverdue(t) ? "Overdue: " : "Due: "}${t.due_date}`));
  if (t.owner && $("#scope-all").checked) meta.append(el("span", { class: "badge" }, `@${t.owner}`));

  const select = el("select", { "aria-label": "Change status",
    onchange: (e) => patchTask(t.id, { status: e.target.value }) });
  Object.entries(STATUS_LABEL).forEach(([v, label]) => {
    const o = el("option", { value: v }, label);
    if (v === t.status) o.selected = true;
    select.append(o);
  });

  return el("article", { class: `card task ${t.priority} ${t.status}` },
    el("div", { class: "task-title" }, t.title),
    t.description ? el("div", { class: "task-desc" }, t.description) : "",
    meta,
    el("div", { class: "task-actions" }, select,
      el("button", { class: "btn ghost small", type: "button", onclick: () => openDialog(t) }, "Edit"),
      el("button", { class: "btn ghost small danger", type: "button", onclick: () => removeTask(t) }, "Delete")));
}

function render() {
  const s = state.stats || { total: 0, todo: 0, in_progress: 0, done: 0 };
  const stats = $("#stats");
  stats.replaceChildren(...[["Total", s.total], ["To Do", s.todo], ["In Progress", s.in_progress], ["Done", s.done]]
    .map(([label, n]) => el("div", { class: "card stat" }, el("b", {}, String(n)), el("span", {}, label))));

  Object.keys(STATUS_LABEL).forEach((status) => {
    const items = state.tasks.filter((t) => t.status === status);
    $(`#count-${status}`).textContent = items.length;
    $(`#list-${status}`).replaceChildren(
      ...(items.length ? items.map(taskCard) : [el("div", { class: "empty" }, "No tasks")]));
  });
}

async function patchTask(id, body) {
  try { await api(`/api/tasks/${id}`, { method: "PATCH", body }); await refresh(); }
  catch (err) { toast(err.message); refresh(); }
}

async function removeTask(t) {
  if (!confirm(`Delete "${t.title}"?`)) return;
  try { await api(`/api/tasks/${t.id}`, { method: "DELETE" }); toast("Task deleted"); await refresh(); }
  catch (err) { toast(err.message); }
}

/* --------------------------------------------------------------- Dialog */
const dialog = $("#task-dialog");

function openDialog(task = null) {
  state.editingId = task ? task.id : null;
  $("#dialog-title").textContent = task ? "Edit Task" : "New Task";
  $("#f-title").value = task ? task.title : "";
  $("#f-description").value = task ? task.description : "";
  $("#f-status").value = task ? task.status : "todo";
  $("#f-priority").value = task ? task.priority : "medium";
  $("#f-due").value = task && task.due_date ? task.due_date : "";
  $("#task-error").textContent = "";
  showFieldErrors($("#task-form"), {});
  dialog.showModal();
  $("#f-title").focus();
}

$("#new-task-btn").addEventListener("click", () => openDialog());
$("#cancel-btn").addEventListener("click", () => dialog.close());

$("#task-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = {
    title: $("#f-title").value,
    description: $("#f-description").value,
    status: $("#f-status").value,
    priority: $("#f-priority").value,
    due_date: $("#f-due").value || null,
  };
  try {
    if (state.editingId) await api(`/api/tasks/${state.editingId}`, { method: "PUT", body });
    else await api("/api/tasks", { method: "POST", body });
    dialog.close();
    toast(state.editingId ? "Task updated" : "Task created");
    await refresh();
  } catch (err) {
    showFieldErrors($("#task-form"), err.details);
    if (!Object.keys(err.details).length) $("#task-error").textContent = err.message;
  }
});

/* ------------------------------------------------------------- Filters */
let searchTimer;
$("#search").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(refresh, 250); });
$("#filter-priority").addEventListener("change", refresh);
$("#scope-all").addEventListener("change", refresh);

/* ------------------------------------------------------------ Real-time */
function setLive(on) {
  const dot = $("#live-dot");
  dot.classList.toggle("on", on);
  dot.textContent = on ? "Live" : "Offline";
}

function connectRealtime() {
  disconnectRealtime();
  if (!("EventSource" in window)) return startPolling();
  const es = new EventSource("/api/stream");
  let debounce;
  es.addEventListener("ready", () => { setLive(true); stopPolling(); });
  es.addEventListener("task", () => { clearTimeout(debounce); debounce = setTimeout(refresh, 100); });
  es.onerror = () => { setLive(false); startPolling(); }; // browser auto-reconnects
  state.es = es;
}

function disconnectRealtime() {
  if (state.es) { state.es.close(); state.es = null; }
  stopPolling();
  setLive(false);
}

function startPolling() { if (!state.pollTimer) state.pollTimer = setInterval(refresh, 10000); }
function stopPolling() { clearInterval(state.pollTimer); state.pollTimer = null; }

/* ----------------------------------------------------------------- Boot */
(async function init() {
  try { await enterApp(await api("/api/auth/me")); }
  catch { $("#auth-view").hidden = false; setAuthMode("login"); }
})();
