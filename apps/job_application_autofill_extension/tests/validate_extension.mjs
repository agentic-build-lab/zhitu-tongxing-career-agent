import fs from "node:fs";
import path from "node:path";
import process from "node:process";

const root = path.resolve(process.cwd(), "apps/job_application_autofill_extension");
const manifest = JSON.parse(fs.readFileSync(path.join(root, "manifest.json"), "utf8"));
const popup = fs.readFileSync(path.join(root, "popup/popup.js"), "utf8");
const autofill = fs.readFileSync(path.join(root, "src/autofill.js"), "utf8");
const extensionCode = `${popup}\n${autofill}`;

if (manifest.manifest_version !== 3) throw new Error("Manifest V3 required");
if (manifest.host_permissions) throw new Error("Persistent host permissions are forbidden");
if (!manifest.permissions.includes("activeTab") || !manifest.permissions.includes("scripting")) {
  throw new Error("User-invoked current-tab permissions are required");
}
for (const forbidden of ["fetch(", "XMLHttpRequest", "WebSocket", ".click()", "submit()", "requestSubmit("]) {
  if (extensionCode.includes(forbidden)) throw new Error(`Forbidden extension behavior: ${forbidden}`);
}
if (!popup.includes("zhipin.com") || !popup.includes("zhaopin.com")) {
  throw new Error("Existing controlled platform domains must stay blocked");
}
if (!autofill.includes("finalSubmitClicked: false")) throw new Error("Submit boundary missing");
if (!autofill.includes("actualValuesIncluded: false")) throw new Error("Result redaction boundary missing");
console.log("job application autofill extension contract: ok");
