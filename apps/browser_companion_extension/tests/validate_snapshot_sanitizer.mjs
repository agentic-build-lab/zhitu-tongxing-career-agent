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

const detail = context.sanitizeSnapshot({
  platformId: "boss_jobs",
  pageType: "岗位详情",
  pageUrl: "https://www.zhipin.com/job_detail/example.html?query=removed",
  jobs: [],
  jobDetail: {
    title: "AI工程师",
    company: "未来智能",
    city: "北京",
    salary: "20-30K",
    recruiterName: "王女士",
    recruiterActivityText: "今日活跃",
    recruiterActivityObservedAt: "2026-07-12T09:30:00Z",
    companyUrl: "https://www.zhipin.com/gongsi/future.html?tracking=removed",
    detailUrl: "https://www.zhipin.com/job_detail/example.html",
    jdText: "Python和PyTorch岗位要求",
  },
});
if (detail?.jobDetail?.jdText !== "Python和PyTorch岗位要求") {
  throw new Error("服务工作线程丢失岗位详情或JD");
}
if (detail?.jobDetail?.companyUrl !== "https://www.zhipin.com/gongsi/future.html") {
  throw new Error("服务工作线程没有清洗并保留岗位详情公司主页URL");
}
if (detail?.jobDetail?.recruiterActivityObservedAt !== "2026-07-12T09:30:00Z") {
  throw new Error("服务工作线程丢失了岗位详情的逐岗位活跃观察时间");
}

const cards = context.sanitizeSnapshot({
  platformId: "boss_jobs",
  pageType: "岗位列表",
  pageUrl: "https://www.zhipin.com/web/geek/jobs",
  jobs: [{
    title: "AI工程师",
    company: "未来智能",
    recruiterName: "王女士",
    recruiterActivityText: "",
    recruiterActivityObservedAt: "2026-07-12T10:00:00Z",
    companyUrl: "https://www.zhipin.com/companys/future.html?from=card",
    detailUrl: "https://www.zhipin.com/job_detail/example.html",
  }],
});
if (cards?.jobs?.[0]?.companyUrl !== "https://www.zhipin.com/companys/future.html") {
  throw new Error("服务工作线程没有清洗并保留岗位卡片公司主页URL");
}
if (cards?.jobs?.[0]?.recruiterActivityObservedAt !== "") {
  throw new Error("没有读到活跃标签的岗位卡片不应保留观察时间");
}

const rejected = context.sanitizeSnapshot({
  platformId: "boss_jobs",
  pageType: "岗位详情",
  pageUrl: "https://www.zhipin.com/job_detail/example.html",
  jobDetail: {
    title: "AI工程师",
    companyUrl: "https://tracker.example/company/future",
  },
});
if (rejected?.jobDetail?.companyUrl !== "") {
  throw new Error("服务工作线程接受了站外伪造公司主页URL");
}

const company = context.sanitizeSnapshot({
  platformId: "boss_jobs",
  pageType: "公司主页",
  pageUrl: "https://www.zhipin.com/gongsi/example.html",
  companyDetail: {
    name: "未来智能",
    overview: "公司简介",
    companyUrl: "https://www.zhipin.com/gongsi/example.html",
  },
});
if (company?.companyDetail?.name !== "未来智能") {
  throw new Error("服务工作线程丢失公司主页摘要");
}

console.log("岗位详情和公司主页快照清洗检查通过");
