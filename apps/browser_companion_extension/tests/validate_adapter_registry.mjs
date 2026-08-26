import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const extensionRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const registrySource = readFileSync(
  resolve(extensionRoot, "src/platform_adapter_registry.js"),
  "utf8",
);

function newContext(extra = {}) {
  const context = { URL, ...extra };
  vm.createContext(context);
  vm.runInContext(registrySource, context);
  return context;
}

const generic = newContext({ document: {} });
generic.CareerCompanionAdapters.register({
  id: "fallback",
  supports: () => true,
  snapshot: () => ({}),
});
generic.CareerCompanionAdapters.register({
  id: "specific",
  match: () => 50,
  snapshot: () => ({}),
});
if (generic.CareerCompanionAdapters.resolve(new URL("https://example.test/"))?.id !== "specific") {
  throw new Error("适配器注册表没有选择最高匹配分数");
}
generic.CareerCompanionAdapters.register({
  id: "specific_tie",
  match: () => 50,
  snapshot: () => ({}),
});
if (generic.CareerCompanionAdapters.resolve(new URL("https://example.test/")) !== null) {
  throw new Error("相同最高分的适配器没有故障关闭");
}
let duplicateRejected = false;
try {
  generic.CareerCompanionAdapters.register({
    id: "fallback",
    supports: () => true,
    snapshot: () => ({}),
  });
} catch {
  duplicateRejected = true;
}
if (!duplicateRejected) throw new Error("重复适配器标识未被拒绝");

const documentValue = {
  querySelector(selector) {
    return selector.includes("captcha") ? { nodeType: 1 } : null;
  },
};
const routing = newContext({ document: documentValue });
for (const relativePath of [
  "src/adapters/boss_adapter.js",
]) {
  vm.runInContext(readFileSync(resolve(extensionRoot, relativePath), "utf8"), routing);
}

const cases = [
  ["https://www.zhipin.com/web/geek/jobs", "boss_jobs"],
  ["https://www.zhipin.com/job_detail/example.html", "boss_jobs"],
];
for (const [url, expected] of cases) {
  const resolved = routing.CareerCompanionAdapters.resolve(new URL(url), documentValue);
  if (resolved?.id !== expected) throw new Error(`${url}错误路由到${resolved?.id ?? "空"}`);
}
const noEvidenceDocument = { querySelector() { return null; } };
if (routing.CareerCompanionAdapters.resolve(
  new URL("https://www.zhipin.com/security/verify"),
  noEvidenceDocument,
) !== null) {
  throw new Error("无角色证据的验证页不应猜测平台角色");
}

console.log("适配器评分优先级、冲突关闭和BOSS求职者端路由检查通过");
