import { checkApi, deleteDataset, restoreConnection, saveConnection, setRefreshCatalog, upload } from "./api.js";
import { autoCatalog, downloadOriginal, exportResults, info, initializeDatasets, inspectDataset, refreshCatalog, runQuery } from "./datasets.js";
import { createDashboardKey, initializeKeys, refreshDashboardKeys } from "./keys.js";

restoreConnection();
initializeDatasets();
initializeKeys();
setRefreshCatalog(refreshCatalog);

document.querySelectorAll("[data-action]").forEach(button => {
  button.addEventListener("click", () => {
    switch (button.dataset.action) {
      case "create-key": createDashboardKey(); break;
      case "refresh-keys": refreshDashboardKeys(); break;
      case "check-api": checkApi(); break;
      case "save-connection": saveConnection(); break;
      case "refresh-catalog": refreshCatalog(); break;
      case "inspect-dataset": inspectDataset(); break;
      case "download-original": downloadOriginal(); break;
      case "info": info(button.dataset.path); break;
      case "run-query": runQuery(); break;
      case "export-results": exportResults(); break;
      case "upload": upload(); break;
      case "delete-dataset": deleteDataset(); break;
    }
  });
});

document.getElementById("api-key").addEventListener("input", autoCatalog);
document.getElementById("api-url").addEventListener("input", autoCatalog);
autoCatalog();
