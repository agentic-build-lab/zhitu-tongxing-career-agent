import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const extensionRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const observerSource = readFileSync(
  resolve(extensionRoot, "src/content_observer.js"),
  "utf8",
);
for (const required of [
  "new MutationObserver(scheduleSnapshot)",
  "setInterval(scheduleSnapshot, 15_000)",
  "visibilitychange",
]) {
  if (!observerSource.includes(required)) {
    throw new Error(`求职端低干扰入站唤醒缺少：${required}`);
  }
}
if (/(location\.reload|chrome\.tabs\.(?:update|create)|window\.open|\bfetch\s*\()/.test(observerSource)) {
  throw new Error("求职端入站观察器不得刷新、导航、开页或请求招聘平台");
}
const adapterSource = readFileSync(
  resolve(extensionRoot, "src/adapters/boss_adapter.js"),
  "utf8",
);
for (const required of [
  "function candidateInbox()",
  "function candidateMessage(element)",
  "candidateInbox: candidateInbox()",
  'pageType() !== "沟通列表"',
  "data-conversation-id",
  "data-message-id",
]) {
  if (!adapterSource.includes(required)) {
    throw new Error(`BOSS求职端会话快照缺少：${required}`);
  }
}
if (/\b(fetch|XMLHttpRequest|WebSocket)\b/.test(adapterSource)) {
  throw new Error("BOSS求职端会话快照不得主动发起网络请求");
}

const workerSource = readFileSync(
  resolve(extensionRoot, "src/service_worker.js"),
  "utf8",
);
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
vm.runInContext(workerSource, context);

const snapshot = context.sanitizeSnapshot({
  platformId: "boss_jobs",
  pageType: "沟通列表",
  pageUrl: "https://www.zhipin.com/web/geek/chat?tracking=removed",
  candidateInbox: {
    conversations: [{
      conversationId: "conversation_123",
      recruiterName: "王女士",
      companyName: "未来智能",
      jobTitle: "AI工程师",
      unreadCount: 2,
      lastMessage: {
        direction: "recruiter",
        text: "您好，有兴趣了解吗",
        externalMessageId: "message_123",
      },
    }],
    activeConversation: {
      conversationId: "conversation_123",
      messages: [{
        direction: "candidate",
        text: "您好",
        externalMessageId: "message_122",
      }],
    },
  },
});

if (snapshot?.candidateInbox?.conversations?.length !== 1) {
  throw new Error("服务工作线程丢失求职端会话列表");
}
if (snapshot.candidateInbox.conversations[0].lastMessage.text !== "您好，有兴趣了解吗") {
  throw new Error("服务工作线程丢失求职端最新HR消息");
}
if (snapshot.candidateInbox.activeConversation.messages[0].direction !== "candidate") {
  throw new Error("服务工作线程丢失求职端消息方向");
}

const rejected = context.sanitizeSnapshot({
  platformId: "boss_jobs",
  candidateInbox: {
    conversations: [{
      conversationId: "../../invalid id",
      lastMessage: { direction: "recruiter", text: "不应保留" },
    }],
  },
});
if (rejected?.candidateInbox?.conversations?.length !== 0) {
  throw new Error("服务工作线程接受了不稳定的求职端会话标识");
}

console.log("BOSS求职端会话快照、清洗和只读边界检查通过");
