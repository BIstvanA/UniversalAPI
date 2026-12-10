# Dashboard 25 modules

Keep this folder next to `universal-file-data-dashboard25.html` and serve the HTML over HTTP (for example with VS Code Live Server). ES modules do not load correctly when opening the HTML directly as a `file://` URL.

- `dashboard25.css` contains the dashboard styles.
- `js/app.js` initializes the page and connects UI actions to modules.
- `js/api.js` handles the API connection, credentials, uploads, deletes, and shared responses.
- `js/keys.js` contains API key creation, display, deletion, and dataset assignments.
- `js/datasets.js` contains the catalog, dataset inspection, queries, paging, downloads, and exports.
