import { apiKey, get, request, fail, setOutput } from "./api.js";

const $ = id => document.getElementById(id);
let datasets = [];
let tables = {};
let result = null;
let visible = null;
let generation = 0;
let catalogTimer;

function selected() {
  return datasets.find(dataset => dataset.id === $("query-id").value);
}

function datasetPath() {
  if (!selected()) throw Error("Select a dataset");
  return "/datasets/" + encodeURIComponent(selected().id);
}

function cell(row, value) {
  const td = row.insertCell();
  td.textContent = value ?? "—";
  return td;
}

function renderCatalog() {
  const query = $("catalog-search").value.toLowerCase();
  const body = $("catalog-body");
  body.replaceChildren();
  for (const dataset of datasets.filter(item => (item.filename + " " + item.id).toLowerCase().includes(query))) {
    const row = body.insertRow();
    cell(row, dataset.filename);
    cell(row, dataset.id);
    cell(row, dataset.format + " / " + dataset.kind);
    cell(row, dataset.record_count);
    const button = document.createElement("button");
    button.textContent = "Select";
    button.addEventListener("click", () => {
      $("query-id").value = dataset.id;
      selectDataset();
      $("query-id").focus();
    });
    row.insertCell().append(button);
  }
}

function loadCatalog(items) {
  const oldId = $("query-id").value;
  datasets = items;
  $("query-id").replaceChildren();
  for (const dataset of datasets) $("query-id").add(new Option(dataset.filename + " — " + dataset.id, dataset.id));
  if (datasets.some(dataset => dataset.id === oldId)) $("query-id").value = oldId;
  renderCatalog();
  selectDataset();
}

function setTables(value) {
  tables = value;
  $("query-table").replaceChildren();
  for (const name of Object.keys(tables)) $("query-table").add(new Option(name, name));
  renderSchema();
}

function renderSchema() {
  const table = tables[$("query-table").value];
  $("schema").textContent = table ? "Columns: " + (table.columns || []).join(", ") + " | Rows: " + (table.record_count ?? "unknown") : "";
}

function selectDataset() {
  generation++;
  result = null;
  visible = null;
  $("results").replaceChildren();
  $("result-state").textContent = "No query executed.";
  $("request-path").textContent = "";
  const dataset = selected();
  $("dataset-id").value = dataset?.id || "";
  setTables(Object.fromEntries((dataset?.table_names || []).map(name => [name, {
    columns: dataset.metadata?.sheets?.[name]?.columns || dataset.metadata?.columns || [],
    record_count: dataset.metadata?.sheets?.[name]?.rows ?? dataset.record_count
  }])));
  $("query-table").disabled = dataset?.kind === "document";
}

export async function refreshCatalog() {
  try {
    let all = [], offset = 0;
    while (true) {
      const page = await get("/datasets?limit=1000&offset=" + offset);
      all.push(...page.data);
      offset += page.data.length;
      if (offset >= page.count || !page.data.length) break;
    }
    loadCatalog(all);
    $("catalog-state").textContent = "Live API catalog — " + all.length + " datasets available to this key";
    window.dispatchEvent(new CustomEvent("dashboard:datasets-updated", { detail: all }));
    setOutput("Catalog refreshed.", "success", "CONNECTED");
  } catch (error) {
    $("catalog-state").textContent = "Could not load the live catalog for this API key.";
    loadCatalog([]);
    fail(error);
  }
}

export function autoCatalog() {
  clearTimeout(catalogTimer);
  $("catalog-state").textContent = "Loading datasets available to this API key…";
  loadCatalog([]);
  window.dispatchEvent(new CustomEvent("dashboard:datasets-updated", { detail: [] }));
  catalogTimer = setTimeout(() => {
    if (apiKey()) refreshCatalog();
    else $("catalog-state").textContent = "Connect with an API key and refresh the live catalog to see datasets available to that key.";
  }, 500);
}

export function initializeDatasets() {
  $("catalog-search").addEventListener("input", renderCatalog);
  $("query-id").addEventListener("change", selectDataset);
  $("query-table").addEventListener("change", () => {
    generation++;
    result = null;
    visible = null;
    $("results").replaceChildren();
    $("result-state").textContent = "Run query for selected table.";
    renderSchema();
  });
  $("row-search").addEventListener("input", renderResults);
  loadCatalog([]);
}

export async function inspectDataset() {
  const token = ++generation;
  try {
    const path = datasetPath();
    const dataset = await get(path);
    const tableList = await get(path + "/tables");
    if (token !== generation) return;
    setTables(tableList);
    setOutput(JSON.stringify({ dataset, tables: tableList }, null, 2), "success", "METADATA");
  } catch (error) { fail(error); }
}

export async function runQuery() {
  const token = ++generation;
  result = null;
  visible = null;
  $("results").replaceChildren();
  $("result-state").textContent = "Loading…";
  try {
    const dataset = selected(), path = datasetPath();
    let endpoint;
    if (dataset.kind === "document") endpoint = path + "/text";
    else {
      const table = $("query-table").value;
      endpoint = table ? path + "/records?" + new URLSearchParams({ table }) : path + "/records";
    }
    $("request-path").textContent = "GET " + endpoint;
    const response = await get(endpoint);
    if (token !== generation) return;
    result = response;
    renderResults();
    setOutput("Query successful: " + endpoint, "success", "QUERY COMPLETE");
  } catch (error) { if (token === generation) fail(error); }
}

function renderResults() {
  if (!result) return;
  const box = $("results"), query = $("row-search").value.toLowerCase();
  box.replaceChildren();
  if (typeof result.text === "string") {
    visible = result.text.split("\n").filter(line => line.toLowerCase().includes(query)).join("\n");
    const pre = document.createElement("pre"); pre.textContent = visible; box.append(pre);
    $("result-state").textContent = result.characters + " characters in document";
    return;
  }
  const rows = result.data.filter(row => JSON.stringify(row).toLowerCase().includes(query));
  visible = rows;
  const columns = [...new Set([...Object.keys(result.data[0] || {}), ...rows.flatMap(Object.keys)])];
  const table = document.createElement("table"), head = table.createTHead().insertRow();
  for (const column of columns) { const th = document.createElement("th"); th.textContent = column; head.append(th); }
  const body = table.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    for (const column of columns) cell(tr, typeof row[column] === "object" ? JSON.stringify(row[column]) : row[column]);
  }
  box.append(table);
  $("result-state").textContent = `${rows.length} visible / ${result.data.length} rows returned | ${result.count} total rows`;
}


function save(blob, name) {
  const url = URL.createObjectURL(blob), anchor = document.createElement("a");
  anchor.href = url; anchor.download = name; anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function exportResults() {
  if (visible === null) return;
  save(new Blob([JSON.stringify(visible, null, 2)], { type: "application/json" }), (selected()?.filename || "results") + ".query.json");
}

export async function downloadOriginal() {
  try {
    const dataset = selected(), response = await request(datasetPath() + "/file");
    save(await response.blob(), dataset.filename);
  } catch (error) { fail(error); }
}

export async function info(path) {
  try { setOutput(JSON.stringify(await get(path), null, 2), "success", "API INFO"); }
  catch (error) { fail(error); }
}
