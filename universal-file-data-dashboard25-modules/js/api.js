const API_KEY_STORAGE = "universal-file-data-dashboard.savedConnection";
const output = document.getElementById("out");
const consoleState = document.getElementById("console-state");
const apiKeyInput = document.getElementById("api-key");
let refreshCatalogCallback = () => {};

export const apiUrl = () => document.getElementById("api-url").value.trim().replace(/\/+$/, "");
export const apiKey = () => apiKeyInput.value.trim();
export const headers = () => ({ "X-API-Key": apiKey() });

export function setRefreshCatalog(callback) {
  refreshCatalogCallback = callback;
}

export function setOutput(message, kind = "neutral", state = "READY") {
  output.textContent = message;
  output.dataset.kind = kind;
  consoleState.textContent = state;
}

export function validate() {
  if (!apiUrl()) {
    setOutput("Enter the API address, for example http://127.0.0.1:8000.", "error", "INPUT REQUIRED");
    return false;
  }
  if (!apiKey()) {
    setOutput("Enter an API key.", "error", "INPUT REQUIRED");
    return false;
  }
  try {
    if (!/^https?:$/.test(new URL(apiUrl()).protocol)) throw Error();
  } catch {
    setOutput("Enter a valid API address, including http:// or https://.", "error", "INVALID ADDRESS");
    return false;
  }
  return true;
}

export async function request(path, options = {}) {
  if (!validate()) throw Error("API address and key required");
  const response = await fetch(apiUrl() + path, {
    ...options,
    headers: { ...headers(), ...(options.headers || {}) }
  });
  if (!response.ok) throw Error("HTTP " + response.status + " " + await response.text());
  return response;
}

export async function get(path) {
  return (await request(path)).json();
}

export function fail(error) {
  setOutput(String(error) + "\nIf connection fails, serve this HTML on localhost:5500 and start API on port 8000; configure CORS_ORIGINS for other origins.", "error", "FAILED");
  const resultState = document.getElementById("result-state");
  if (resultState) resultState.textContent = String(error);
}

export function restoreConnection() {
  try {
    const saved = JSON.parse(localStorage.getItem(API_KEY_STORAGE) || "null");
    if (!saved) return;
    apiKeyInput.value = saved.key || "";
    document.getElementById("api-url").value = saved.url || apiUrl();
  } catch {}
}

export function saveConnection() {
  if (!validate()) return;
  try {
    localStorage.setItem(API_KEY_STORAGE, JSON.stringify({ key: apiKey(), url: apiUrl() }));
    setOutput("Connection saved in this browser. It will be restored on reload.", "success", "SAVED");
  } catch (error) {
    setOutput("Could not save connection: " + error, "error", "SAVE FAILED");
  }
}

export async function checkApi() {
  if (!validate()) return;
  setOutput("Checking API connection…", "loading", "CONNECTING");
  try {
    const response = await fetch(apiUrl() + "/health", { headers: headers() });
    const body = await response.text();
    setOutput("API response — HTTP " + response.status + "\n\n" + body, response.ok ? "success" : "error", response.ok ? "CONNECTED" : "HTTP ERROR");
  } catch (error) {
    setOutput("Could not reach " + apiUrl() + ".\n\nStart the API with `uv run fastapi run --host 0.0.0.0`, then check the address and browser access.\n\n" + error, "error", "CONNECTION FAILED");
  }
}

export async function upload() {
  if (!validate()) return;
  const file = document.getElementById("f").files[0];
  if (!file) {
    setOutput("Select a file first.", "error", "FILE REQUIRED");
    return;
  }
  setOutput("Uploading " + file.name + " (" + file.size + " bytes)…", "loading", "UPLOADING");
  const form = new FormData();
  form.append("file", file);
  try {
    const response = await fetch(apiUrl() + "/upload", { method: "POST", headers: headers(), body: form });
    const body = await response.text();
    let result;
    try { result = JSON.parse(body); } catch { result = body; }
    setOutput("Upload response — HTTP " + response.status + "\n\n" + (typeof result === "string" ? result : JSON.stringify(result, null, 2)), response.ok ? "success" : "error", response.ok ? "UPLOAD COMPLETE" : "UPLOAD FAILED");
    if (response.ok) refreshCatalogCallback();
  } catch (error) {
    setOutput("Upload failed: " + error + "\n\n" + apiUrl() + " is unreachable. Start the API and check the API address above.", "error", "UPLOAD FAILED");
  }
}

export async function deleteDataset() {
  if (!validate()) return;
  const id = document.getElementById("dataset-id").value.trim();
  if (!id) {
    setOutput("Enter a dataset ID first.", "error", "ID REQUIRED");
    return;
  }
  if (!confirm("Delete dataset " + id + " and its stored original file? This action cannot be undone.")) return;
  setOutput("Deleting dataset " + id + "…", "loading", "DELETING");
  try {
    const response = await fetch(apiUrl() + "/datasets/" + encodeURIComponent(id), { method: "DELETE", headers: headers() });
    if (response.status === 204) {
      refreshCatalogCallback();
      setOutput("Dataset deleted successfully.", "success", "DELETED");
      return;
    }
    const body = await response.text();
    let result;
    try { result = JSON.parse(body); } catch { result = body; }
    setOutput("Delete response — HTTP " + response.status + "\n\n" + (typeof result === "string" ? result : JSON.stringify(result, null, 2)), response.ok ? "success" : "error", response.ok ? "DELETE COMPLETE" : "DELETE FAILED");
  } catch (error) {
    setOutput("Delete failed: " + error + "\n\n" + apiUrl() + " is unreachable. Start the API and check the API address above.", "error", "DELETE FAILED");
  }
}
