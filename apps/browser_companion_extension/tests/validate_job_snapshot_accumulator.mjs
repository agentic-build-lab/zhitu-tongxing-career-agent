import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const extensionRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const source = readFileSync(resolve(extensionRoot, "src/service_worker.js"), "utf8");
const context = {
  URL,
  console,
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

function snapshot(query, start, count, includeCompanyUrl = true) {
  return context.sanitizeSnapshot({
    platformId: "boss_jobs",
    pageType: "岗位列表",
    pageUrl: "https://www.zhipin.com/web/geek/jobs",
    searchContext: { query, city: "101010100" },
    observedAt: `2026-07-12T10:${String(start).padStart(2, "0")}:00Z`,
    jobs: Array.from({ length: count }, (_, offset) => {
      const index = start + offset;
      return {
        title: `自动化工程师${index}`,
        company: `公司${index}`,
        city: "北京",
        salary: "10-20K",
        recruiterName: includeCompanyUrl && index === 15 ? "王女士" : "",
        recruiterActivityText: includeCompanyUrl && index === 15 ? "今日活跃" : "",
        recruiterActivityObservedAt: includeCompanyUrl && index === 15
          ? "2026-07-12T09:00:00Z"
          : "",
        companyUrl: includeCompanyUrl && index === 15
          ? "https://www.zhipin.com/gongsi/company15.html"
          : "",
        detailUrl: `https://www.zhipin.com/job_detail/job${index}.html?tracking=removed`,
      };
    }),
  });
}

const first = context.accumulateSnapshot(snapshot("自动化工程师", 0, 20), {});
const second = context.accumulateSnapshot(
  snapshot("自动化工程师", 15, 20, false),
  first.sessions,
);
if (second.snapshot.jobs.length !== 35) {
  throw new Error(`滚动快照没有正确累计去重：${second.snapshot.jobs.length}`);
}
if (second.snapshot.jobs.find((job) => job.detailUrl.endsWith("job15.html"))?.companyUrl
    !== "https://www.zhipin.com/gongsi/company15.html") {
  throw new Error("后续快照用空值覆盖了已经采集到的稳定公司主页URL");
}
const preservedRecruiter = second.snapshot.jobs.find(
  (job) => job.detailUrl.endsWith("job15.html"),
);
if (preservedRecruiter?.recruiterName !== "王女士"
    || preservedRecruiter?.recruiterActivityText !== "今日活跃"
    || preservedRecruiter?.recruiterActivityObservedAt !== "2026-07-12T09:00:00Z") {
  throw new Error("后续空招聘者信号覆盖了逐岗位姓名、活跃标签或观察时间");
}
if (preservedRecruiter.recruiterActivityObservedAt === second.snapshot.observedAt) {
  throw new Error("旧累计岗位被当前快照observedAt错误续鲜");
}

const refreshed = context.accumulateSnapshot(
  context.sanitizeSnapshot({
    platformId: "boss_jobs",
    pageType: "岗位列表",
    pageUrl: "https://www.zhipin.com/web/geek/jobs",
    searchContext: { query: "自动化工程师", city: "101010100" },
    observedAt: "2026-07-12T11:00:00Z",
    jobs: [{
      title: "自动化工程师15",
      company: "公司15",
      recruiterName: "",
      recruiterActivityText: "3日内活跃",
      recruiterActivityObservedAt: "2026-07-12T11:00:00Z",
      detailUrl: "https://www.zhipin.com/job_detail/job15.html",
    }],
  }),
  second.sessions,
);
const updatedRecruiter = refreshed.snapshot.jobs.find(
  (job) => job.detailUrl.endsWith("job15.html"),
);
if (updatedRecruiter?.recruiterName !== "王女士"
    || updatedRecruiter?.recruiterActivityText !== "3日内活跃"
    || updatedRecruiter?.recruiterActivityObservedAt !== "2026-07-12T11:00:00Z") {
  throw new Error("真实的新活跃观察没有更新时间，或空姓名擦除了旧值");
}

const otherQuery = context.accumulateSnapshot(
  snapshot("控制算法工程师", 0, 20),
  refreshed.sessions,
);
if (otherQuery.snapshot.jobs.length !== 20) {
  throw new Error("不同关键词的搜索结果被错误混合");
}
if (Object.keys(otherQuery.sessions).length !== 2) {
  throw new Error("不同搜索条件没有建立独立会话");
}

const manyJobs = context.sanitizeSnapshot({
  platformId: "boss_jobs",
  pageType: "岗位列表",
  pageUrl: "https://www.zhipin.com/web/geek/jobs",
  searchContext: { query: "自动化", city: "101010100" },
  jobs: Array.from({ length: 140 }, (_, index) => ({
    title: `岗位${index}`,
    company: `公司${index}`,
    detailUrl: `https://www.zhipin.com/job_detail/many${index}.html`,
  })),
});
if (manyJobs.jobs.length !== 100) {
  throw new Error(`单次快照清洗上限不是100：${manyJobs.jobs.length}`);
}

console.log("BOSS滚动岗位快照累计、去重和搜索会话隔离检查通过");
