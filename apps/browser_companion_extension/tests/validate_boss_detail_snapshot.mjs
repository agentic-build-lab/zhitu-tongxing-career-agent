import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const extensionRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const source = readFileSync(
  resolve(extensionRoot, "src/adapters/boss_adapter.js"),
  "utf8",
);

for (const required of [
  "function jobDetail()",
  "function companyHomepageUrl(root)",
  "function structuredCompanyUrl(organization)",
  "organization?.url",
  "companyUrl: companyHomepageUrl(card)",
  "companyUrl: companyHomepageUrl(document) || structuredCompanyUrl(organization)",
  'recruiterActivityObservedAt: activityText ? new Date().toISOString() : ""',
  'pageType() !== "岗位详情"',
  '".job-detail-section .job-sec-text"',
  "jobDetail: jobDetail()",
  "detailUrl: canonicalUrl(location.href)",
]) {
  if (!source.includes(required)) {
    throw new Error(`BOSS详情页被动快照缺少：${required}`);
  }
}

if (/\b(fetch|XMLHttpRequest|WebSocket)\b/.test(source)) {
  throw new Error("BOSS详情页适配器不应主动发起网络请求");
}

console.log("BOSS岗位详情被动快照检查通过");
