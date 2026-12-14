// Where the page finds the API and the ad creatives.
//
// Locally, serve the repository root on port 8080 (`python -m http.server 8080`) and run the API on
// port 8000. On GitHub Pages the creatives are copied next to the page and the API runs on the VM.

const local = ["localhost", "127.0.0.1"].includes(location.hostname);

export const API_BASE = local ? `http://${location.hostname}:8000` : "https://API_HOST_SET_AT_DEPLOY";
export const CREATIVE_BASE = local ? "../ads/" : "./";
