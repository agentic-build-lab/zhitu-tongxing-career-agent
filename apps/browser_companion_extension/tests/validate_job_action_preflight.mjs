import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const extensionRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const source = readFileSync(
  resolve(extensionRoot, "src/job_action_preflight.js"),
  "utf8",
);

for (const action of [
  "favorite_job",
  "follow_company",
  "submit_application",
  "contact_hr",
]) {
  if (!source.includes(action)) throw new Error(`缺少岗位动作预检：${action}`);
}
if (!source.includes("const LIVE_JOB_ACTION_BUILD_ENABLED = false")) {
  throw new Error("岗位动作真实执行锁未关闭");
}
if (!source.includes("domMutationPerformed: false")) {
  throw new Error("岗位动作预检未声明DOM零修改");
}
console.log("关注、收藏、投递和联系HR模拟预检检查通过");
