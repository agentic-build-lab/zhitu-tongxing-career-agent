import { readFileSync } from "node:fs";
import vm from "node:vm";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const extensionRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const source = readFileSync(resolve(extensionRoot, "src/action_preflight.js"), "utf8");

function visibleElement(textContent = "") {
  return { offsetWidth: 100, offsetHeight: 20, textContent };
}

const recipient = visibleElement("测试HR");
const input = visibleElement();
const sendButton = visibleElement("发送");
const sandbox = {
  console,
  Date,
  globalThis: null,
  document: {
    querySelectorAll(selector) {
      if (selector.includes("header")) return [recipient];
      if (selector.includes("textarea") || selector.includes("contenteditable")) return [input];
      if (selector.includes("button")) return [sendButton];
      return [];
    },
  },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(source, sandbox, { filename: "action_preflight.js" });

const api = sandbox.CareerCompanionActionPreflight;
if (api.liveSendBuildEnabled !== false) throw new Error("真实发送构建锁必须关闭");
const result = api.preflight({
  id: "dry-run-action",
  type: "send_message",
  mode: "dry_run",
  dispatchToken: "d".repeat(43),
  recipient: "测试HR",
  messageText: "您好，我想进一步了解这个岗位。",
});
if (!result.ready) throw new Error(`模拟发送预检失败：${result.reasons.join("；")}`);
if (result.domMutationPerformed !== false) throw new Error("模拟发送不允许修改DOM");

const executeResult = api.execute({
  id: "execute-action",
  type: "send_message",
  mode: "execute",
  dispatchToken: "e".repeat(43),
  recipient: "测试HR",
  messageText: "这条消息绝不能发送",
  authorizationToken: "a".repeat(64),
});
if (executeResult.domMutationPerformed !== false) throw new Error("锁定构建执行了DOM修改");
if (!executeResult.reasons.includes("当前构建已锁定真实发送")) {
  throw new Error("锁定构建没有阻止真实发送");
}

const flippedSandbox = {
  ...sandbox,
  globalThis: null,
};
flippedSandbox.globalThis = flippedSandbox;
vm.runInNewContext(
  source.replace("const LIVE_SEND_BUILD_ENABLED = false;", "const LIVE_SEND_BUILD_ENABLED = true;"),
  flippedSandbox,
  { filename: "action_preflight_live_constant_flipped.js" },
);
const legacyTokenResult = flippedSandbox.CareerCompanionActionPreflight.execute({
  id: "legacy-token-action",
  type: "send_message",
  mode: "execute",
  platformId: "boss_jobs",
  conversationId: "test-conversation",
  dispatchToken: "f".repeat(43),
  recipient: "测试HR",
  messageText: "这条消息绝不能发送。",
  authorizationToken: "a".repeat(64),
});
if (legacyTokenResult.domMutationPerformed !== false) {
  throw new Error("仅翻转构建常量后，旧式64位令牌绕过了失败关闭门");
}
if (!legacyTokenResult.reasons.includes("旧式授权令牌不受支持")) {
  throw new Error("旧式64位令牌未被明确拒绝");
}
const structuredGrantResult = flippedSandbox.CareerCompanionActionPreflight.execute({
  id: "structured-grant-action",
  type: "send_message",
  mode: "execute",
  platformId: "boss_jobs",
  draftId: "draft-1",
  opportunityId: "job-1",
  conversationId: "test-conversation",
  dispatchToken: "g".repeat(43),
  recipient: "测试HR",
  messageText: "仍然不能发送。",
  executionGrant: {
    version: "career_action_grant_v1",
    actionId: "structured-grant-action",
    platformId: "boss_jobs",
    actionType: "send_message",
    draftId: "draft-1",
    opportunityId: "job-1",
    conversationId: "test-conversation",
    recipient: "测试HR",
    messageSha256: "b".repeat(64),
    expiresAt: "2999-01-01T00:00:00Z",
    nonce: "n".repeat(43),
    signature: "not-yet-verifiable",
  },
});
if (!structuredGrantResult.reasons.includes("宿主执行授权账本校验尚未实现")) {
  throw new Error("未实现账本核验时，结构化授权没有失败关闭");
}

console.log("模拟发送预检通过，真实发送构建锁验证通过");
