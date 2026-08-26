import { existsSync, readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const extensionRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const manifest = JSON.parse(readFileSync(resolve(extensionRoot, "manifest.json"), "utf8"));
if (manifest.version !== "0.4.0") {
  throw new Error("扩展版本必须与 0.4.0 求职者独立工作区契约一致");
}
const declaredFiles = [
  manifest.background.service_worker,
  manifest.action.default_popup,
  ...manifest.content_scripts.flatMap((entry) => entry.js),
  "popup/popup.js",
  "popup/popup.css",
];

if (manifest.manifest_version !== 3) throw new Error("扩展必须使用Manifest V3");
if (!manifest.permissions.includes("nativeMessaging")) {
  throw new Error("扩展缺少Native Messaging权限");
}
if (manifest.permissions.some((value) => ["debugger", "cookies", "webRequest"].includes(value))) {
  throw new Error("只读扩展声明了高风险权限");
}

const publicKey = Buffer.from(manifest.key, "base64");
const digest = createHash("sha256").update(publicKey).digest().subarray(0, 16);
const extensionId = [...digest]
  .map((value) => String.fromCharCode(97 + (value >> 4), 97 + (value & 15)))
  .join("");
if (extensionId !== "japcaioacdpmcmnaigfbgejdlgdhnece") {
  throw new Error(`扩展固定ID不匹配：${extensionId}`);
}
for (const relativePath of declaredFiles) {
  if (!existsSync(resolve(extensionRoot, relativePath))) {
    throw new Error(`扩展文件不存在：${relativePath}`);
  }
}

const sourceFiles = declaredFiles.filter((value) => value.endsWith(".js"));
for (const relativePath of sourceFiles) {
  const source = readFileSync(resolve(extensionRoot, relativePath), "utf8");
  if (/\b(fetch|XMLHttpRequest|WebSocket)\b/.test(source)) {
    throw new Error(`只读扩展不应主动发起网络请求：${relativePath}`);
  }
}

console.log("扩展结构、权限和无主动网络请求检查通过");
