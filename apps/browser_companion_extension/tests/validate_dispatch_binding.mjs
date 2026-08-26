import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const extensionRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const source = readFileSync(resolve(extensionRoot, "src/service_worker.js"), "utf8");
const context = {
  URL,
  chrome: {
    runtime: {
      onMessage: { addListener() {} },
      sendNativeMessage: async () => ({}),
    },
    storage: { local: { get() {}, set() {} } },
    action: { setBadgeText() {}, setBadgeBackgroundColor() {} },
  },
};
vm.createContext(context);
vm.runInContext(source, context);

const dispatchToken = "a".repeat(43);
const validAction = {
  id: "action-1",
  type: "send_message",
  platformId: "boss_jobs",
  mode: "dry_run",
  dispatchToken,
};
if (context.sanitizeDispatchedActions([validAction]).length !== 1) {
  throw new Error("带有效派发令牌的模拟动作被错误拒绝");
}
for (const invalidAction of [
  { ...validAction, dispatchToken: "" },
  { ...validAction, platformId: "other_platform" },
  { ...validAction, mode: "execute" },
]) {
  if (context.sanitizeDispatchedActions([invalidAction]).length !== 0) {
    throw new Error("无效派发绑定未被扩展拒绝");
  }
}

const binding = context.sanitizeActionBinding({
  actionId: "action-1",
  platformId: "boss_jobs",
  actionType: "send_message",
  dispatchToken,
});
if (!binding || binding.dispatchToken !== dispatchToken) {
  throw new Error("动作ACK没有保留完整四元绑定");
}
if (context.sanitizeActionBinding({ ...binding, dispatchToken: "stale" }) !== null) {
  throw new Error("格式错误的派发令牌未被ACK入口拒绝");
}

const preflight = context.sanitizePreflight({
  actionId: "action-1",
  platformId: "boss_jobs",
  actionType: "send_message",
  dispatchToken,
  mode: "dry_run",
  ready: true,
  domMutationPerformed: true,
});
if (preflight?.actionType !== "send_message" || preflight?.dispatchToken !== dispatchToken) {
  throw new Error("预检结果没有保留严格派发绑定");
}
if (preflight?.domMutationPerformed !== true) {
  throw new Error("DOM修改安全违规被清洗器错误隐藏");
}

console.log("浏览器动作派发绑定与ACK清洗检查通过");
