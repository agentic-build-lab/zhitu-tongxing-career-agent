function formatTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString("zh-CN");
}

function setText(id, value) {
  document.getElementById(id).textContent = String(value);
}

function render(snapshot) {
  const hasSnapshot = Boolean(snapshot);
  const recognized = Boolean(snapshot?.jobs?.length || snapshot?.jobDetail || snapshot?.companyDetail);
  document.getElementById("status-dot").classList.toggle("active", hasSnapshot);
  setText(
    "status-text",
    !hasSnapshot
      ? "等待BOSS页面"
      : recognized
          ? "当前页面已识别"
          : "页面已连接，暂无结构化内容",
  );
  setText("page-type", snapshot?.pageType || "—");
  setText("unread-count", snapshot?.unreadCount ?? 0);
  setText("item-count-label", "本次搜索累计岗位");
  setText("job-count", snapshot?.jobs?.length ?? 0);
  setText("observed-at", formatTime(snapshot?.observedAt));

  const jobList = document.getElementById("job-list");
  jobList.replaceChildren();
  if (snapshot?.jobDetail) {
    setText("context-title", "岗位详情摘要");
    const card = document.createElement("article");
    const title = document.createElement("strong");
    const meta = document.createElement("p");
    const detail = document.createElement("p");
    title.textContent = snapshot.jobDetail.title || "岗位详情";
    meta.textContent = [snapshot.jobDetail.company, snapshot.jobDetail.city, snapshot.jobDetail.salary]
      .filter(Boolean)
      .join(" · ");
    detail.textContent = snapshot.jobDetail.jdText
      ? `已读取 ${snapshot.jobDetail.jdText.length} 字JD`
      : "尚未读取到JD正文";
    card.append(title, meta, detail);
    jobList.append(card);
    return;
  }
  if (snapshot?.companyDetail) {
    setText("context-title", "公司主页摘要");
    const card = document.createElement("article");
    const title = document.createElement("strong");
    const detail = document.createElement("p");
    title.textContent = snapshot.companyDetail.name || "公司主页";
    detail.textContent = snapshot.companyDetail.overview || "已识别公司页面，暂无简介正文";
    card.append(title, detail);
    jobList.append(card);
    return;
  }
  if (!snapshot?.jobs?.length) {
    setText("context-title", "当前页面摘要");
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = "页面连接正常，但当前界面没有岗位卡片、岗位详情或公司简介。";
    jobList.append(empty);
    return;
  }

  setText("context-title", "本次搜索累计岗位摘要");

  for (const job of snapshot.jobs.slice(0, 5)) {
    const card = document.createElement("article");
    const title = document.createElement("strong");
    const meta = document.createElement("p");
    title.textContent = job.title || "未命名岗位";
    meta.textContent = [job.company, job.city, job.salary].filter(Boolean).join(" · ");
    card.append(title, meta);
    jobList.append(card);
  }
}

function renderBridge(bridgeState, preflightResult) {
  setText("native-bridge", bridgeState?.connected ? "已连接" : "未连接");
  setText(
    "preflight-state",
    preflightResult
      ? preflightResult.ready
        ? "预检通过（未发送）"
        : "预检阻止"
      : "无任务",
  );
}

chrome.storage.local.get(
  { lastSnapshot: null, nativeBridgeState: null, lastPreflightResult: null },
  ({ lastSnapshot, nativeBridgeState, lastPreflightResult }) => {
    render(lastSnapshot);
    renderBridge(nativeBridgeState, lastPreflightResult);
  },
);

document.getElementById("clear-events").addEventListener("click", () => {
  chrome.storage.local.remove(
    [
      "lastSnapshot",
      "lastSnapshotByPlatform",
      "recentEvents",
      "recentEventsByPlatform",
      "jobDiscoverySessions",
      "lastPreflightResult",
    ],
    () => {
      render(null);
      renderBridge(null, null);
    },
  );
});
