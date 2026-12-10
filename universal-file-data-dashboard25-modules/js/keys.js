import { apiKey, apiUrl, headers, validate } from "./api.js";

const $ = id => document.getElementById(id);
const createdKeys = new Map();
let availableDatasets = [];
let managedRecords = [];

function datasetName(id) {
  return availableDatasets.find(dataset => dataset.id === id)?.filename || id;
}

function buildDatasetPicker(container, initialIds = []) {
  const selected = new Set(initialIds);
  container.replaceChildren();
  container._selectedDatasetIds = selected;
  const trigger = document.createElement("button");
  trigger.type = "button";
  trigger.className = "dataset-toggle";
  trigger.setAttribute("aria-expanded", "false");
  const panel = document.createElement("div");
  panel.className = "dataset-dropdown-panel";
  panel.setAttribute("popover", "auto");
  const tools = document.createElement("div");
  tools.className = "dataset-picker-tools";
  const search = document.createElement("input");
  search.type = "text";
  search.placeholder = "Search datasets…";
  search.setAttribute("aria-label", "Search datasets");
  const selectAll = document.createElement("button");
  selectAll.type = "button";
  selectAll.textContent = "All";
  selectAll.title = "Select all available datasets";
  const clear = document.createElement("button");
  clear.type = "button";
  clear.textContent = "Clear";
  clear.title = "Clear dataset selection";
  tools.append(search, selectAll, clear);
  const list = document.createElement("div");
  list.className = "dataset-picker-list";
  list.setAttribute("role", "group");
  list.setAttribute("aria-label", "Available datasets");
  const summary = document.createElement("div");
  summary.className = "dataset-summary";

  function updateSummary() {
    trigger.textContent = selected.size ? "Dataset access · " + selected.size + " selected" : "Choose datasets";
    trigger.setAttribute("aria-expanded", panel.matches(":popover-open") ? "true" : "false");
    const names = [...selected].map(datasetName);
    summary.textContent = names.length ? names.join(", ") : "No datasets selected";
  }

  function draw() {
    list.replaceChildren();
    const query = search.value.trim().toLowerCase();
    const matches = availableDatasets.filter(dataset => ((dataset.filename || "") + " " + dataset.id).toLowerCase().includes(query));
    if (!matches.length) {
      const empty = document.createElement("div");
      empty.className = "dataset-empty";
      empty.textContent = availableDatasets.length ? "No matching datasets." : "Connect with an admin key and refresh to load datasets.";
      list.append(empty);
      return;
    }
    for (const dataset of matches) {
      const label = document.createElement("label");
      label.className = "dataset-choice";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = dataset.id;
      checkbox.checked = selected.has(dataset.id);
      checkbox.addEventListener("change", () => {
        checkbox.checked ? selected.add(dataset.id) : selected.delete(dataset.id);
        updateSummary();
      });
      const name = document.createElement("span");
      name.textContent = (dataset.filename || dataset.id) + "  ·  " + dataset.id;
      label.append(checkbox, name);
      list.append(label);
    }
  }

  search.addEventListener("input", draw);
  selectAll.addEventListener("click", () => { availableDatasets.forEach(dataset => selected.add(dataset.id)); draw(); updateSummary(); });
  clear.addEventListener("click", () => { selected.clear(); draw(); updateSummary(); });
  panel.append(tools, list, summary);
  trigger.addEventListener("click", () => {
    if (panel.matches(":popover-open")) panel.hidePopover();
    else {
      panel.showPopover();
      const anchor = trigger.getBoundingClientRect(), popup = panel.getBoundingClientRect();
      const left = Math.max(12, Math.min(anchor.left, window.innerWidth - popup.width - 12));
      const below = window.innerHeight - anchor.bottom - 12;
      const top = below >= popup.height || below >= 180 ? anchor.bottom + 5 : Math.max(12, anchor.top - popup.height - 5);
      panel.style.left = left + "px";
      panel.style.top = top + "px";
    }
    updateSummary();
  });
  panel.addEventListener("toggle", updateSummary);
  container.append(trigger, panel);
  draw();
  updateSummary();
  return selected;
}

function selectedDatasetIds(container) {
  return [...(container._selectedDatasetIds || [])];
}

function updateNewKeyPicker() {
  const picker = $("new-key-datasets");
  const selected = selectedDatasetIds(picker).filter(id => availableDatasets.some(dataset => dataset.id === id));
  buildDatasetPicker(picker, selected);
}

async function fetchAvailableDatasets() {
  let datasets = [], offset = 0;
  while (true) {
    const response = await fetch(apiUrl() + "/datasets?limit=1000&offset=" + offset, { headers: headers() });
    const body = await response.text();
    if (!response.ok) throw Error("HTTP " + response.status + " " + body);
    const page = JSON.parse(body);
    datasets.push(...(page.data || []));
    offset += (page.data || []).length;
    if (!page.data?.length || offset >= (page.count ?? offset)) break;
  }
  availableDatasets = datasets;
  updateNewKeyPicker();
}

function renderManagedKeys(records) {
  managedRecords = records;
  const body = $("managed-keys-body");
  body.replaceChildren();
  let unrecoverable = 0;
  for (const record of records) {
    const row = body.insertRow();
    for (const value of [record.name, record.id]) {
      const td = row.insertCell();
      td.textContent = value || "—";
    }
    const secretCell = row.insertCell();
    const secret = document.createElement("code");
    const keyValue = record.api_key || createdKeys.get(record.id);
    secret.textContent = keyValue || "Not recoverable — create a replacement key";
    if (!keyValue) unrecoverable++;
    secretCell.append(secret);
    if (keyValue) {
      const copy = document.createElement("button");
      copy.textContent = "Copy";
      copy.addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(keyValue); $("key-management-state").textContent = "API key copied."; }
        catch { $("key-management-state").textContent = "Clipboard unavailable; select and copy the key manually."; }
      });
      secretCell.append(document.createElement("br"), copy);
    }
    const scopes = record.scopes || [];
    const scopeCell = row.insertCell();
    scopeCell.textContent = scopes.join(", ") || "—";
    const access = row.insertCell();
    access.className = "dataset-access-cell";
    if (scopes.includes("admin")) access.textContent = "All datasets";
    else {
      const picker = document.createElement("div");
      picker.className = "dataset-picker";
      buildDatasetPicker(picker, record.dataset_ids || []);
      access.append(picker);
      const save = document.createElement("button");
      save.textContent = "Save access";
      save.className = "dataset-save";
      save.addEventListener("click", () => saveKeyDatasetAssignments(record.id, picker));
      access.append(save);
    }
    for (const value of [record.created_at, record.enabled ? "Enabled" : "Revoked"]) {
      const td = row.insertCell();
      td.textContent = value || "—";
    }
    const action = row.insertCell();
    const remove = document.createElement("button");
    remove.textContent = "Delete";
    remove.addEventListener("click", () => deleteDashboardKey(record.id, record.name));
    action.append(remove);
  }
  $("key-management-state").textContent = records.length + " key record(s)." + (unrecoverable
    ? " " + unrecoverable + " value(s) are missing. Restart FastAPI from the updated project folder, then refresh; old hash-only keys cannot be recovered."
    : " Actual key values are loaded from the protected backup file.");
}

export async function refreshDashboardKeys() {
  if (!validate()) return;
  const state = $("key-management-state");
  state.textContent = "Loading keys…";
  try {
    await fetchAvailableDatasets();
    const response = await fetch(apiUrl() + "/admin/keys", { headers: headers() });
    const body = await response.text();
    if (!response.ok) throw Error("HTTP " + response.status + " " + body);
    const records = JSON.parse(body);
    renderManagedKeys(Array.isArray(records) ? records : records.keys || []);
  } catch (error) { state.textContent = "Could not load keys: " + error; }
}

export async function createDashboardKey() {
  if (!validate()) return;
  const name = $("new-key-name").value.trim();
  const scope = $("new-key-scope").value;
  const state = $("key-management-state");
  if (!name) { state.textContent = "Enter a name for the new key."; return; }
  state.textContent = "Creating key…";
  try {
    const response = await fetch(apiUrl() + "/admin/keys", {
      method: "POST",
      headers: { ...headers(), "Content-Type": "application/json" },
      body: JSON.stringify({ name, scope, dataset_ids: scope === "read" ? selectedDatasetIds($("new-key-datasets")) : [] })
    });
    const body = await response.text();
    if (!response.ok) throw Error("HTTP " + response.status + " " + body);
    const created = JSON.parse(body);
    if (created.key && created.record?.id) createdKeys.set(created.record.id, created.key);
    state.textContent = "Created key " + (created.record?.id || "") + ". Actual key saved to the protected backup file.";
    $("new-key-name").value = "";
    buildDatasetPicker($("new-key-datasets"));
    await refreshDashboardKeys();
  } catch (error) { state.textContent = "Key creation failed: " + error; }
}

async function saveKeyDatasetAssignments(id, picker) {
  const state = $("key-management-state");
  state.textContent = "Saving dataset access…";
  try {
    const response = await fetch(apiUrl() + "/admin/keys/" + encodeURIComponent(id) + "/datasets", {
      method: "PUT",
      headers: { ...headers(), "Content-Type": "application/json" },
      body: JSON.stringify({ dataset_ids: selectedDatasetIds(picker) })
    });
    const body = await response.text();
    if (!response.ok) throw Error("HTTP " + response.status + " " + body);
    state.textContent = "Dataset access updated.";
    await refreshDashboardKeys();
  } catch (error) {
    state.textContent = error instanceof TypeError
      ? "Could not update dataset access: browser request failed. Restart the API with the updated main.py; confirm CORS_ORIGINS includes this dashboard's origin."
      : "Could not update dataset access: " + error;
  }
}

async function deleteDashboardKey(id, name) {
  if (!confirm("Permanently delete the key “" + name + "” (" + id + ") and its backup value?")) return;
  const state = $("key-management-state");
  state.textContent = "Deleting key…";
  try {
    const response = await fetch(apiUrl() + "/admin/keys/" + encodeURIComponent(id), { method: "DELETE", headers: headers() });
    if (!response.ok) throw Error("HTTP " + response.status + " " + await response.text());
    createdKeys.delete(id);
    state.textContent = "Key and its backup value permanently deleted.";
    await refreshDashboardKeys();
  } catch (error) { state.textContent = "Key deletion failed: " + error; }
}

export function initializeKeys() {
  buildDatasetPicker($("new-key-datasets"));
  $("new-key-scope").addEventListener("change", event => {
    $("new-key-datasets-field").hidden = event.target.value !== "read";
  });
  window.addEventListener("dashboard:datasets-updated", event => {
    availableDatasets = event.detail || [];
    updateNewKeyPicker();
    if (managedRecords.length) renderManagedKeys(managedRecords);
  });
}
