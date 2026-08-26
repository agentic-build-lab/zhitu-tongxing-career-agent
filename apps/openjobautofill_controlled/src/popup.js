const RESUME_STORAGE_KEY = "candidateDefaultResume";
const MAX_RESUME_BYTES = 10 * 1024 * 1024;

const els = {
  status: document.getElementById("status"),
  openOptions: document.getElementById("openOptions"),
  startAutofillBtn: document.getElementById("startAutofillBtn"),
  showProfilePanelBtn: document.getElementById("showProfilePanelBtn"),
  clearMarksBtn: document.getElementById("clearMarksBtn"),
  pageSupport: document.getElementById("pageSupport"),
  supportTitle: document.getElementById("supportTitle"),
  supportDetail: document.getElementById("supportDetail"),
  profileTitle: document.getElementById("profileTitle"),
  profileDetail: document.getElementById("profileDetail"),
  resumeTitle: document.getElementById("resumeTitle"),
  resumeDetail: document.getElementById("resumeDetail"),
  resumeFile: document.getElementById("resumeFile"),
  clearResumeBtn: document.getElementById("clearResumeBtn")
};

let activePageAllowed = true;
let hasProfileData = false;
let hasResume = false;
const DEFAULT_START_LABEL = els.startAutofillBtn.querySelector("span")?.textContent || "扫描并预填当前页";

els.openOptions.addEventListener("click", () => chrome.runtime.openOptionsPage());
els.startAutofillBtn.addEventListener("click", () => void startAutofill());
els.showProfilePanelBtn.addEventListener("click", () => void showProfilePanel());
els.clearMarksBtn.addEventListener("click", () => void clearMarks());
els.resumeFile.addEventListener("change", (event) => void saveDefaultResume(event));
els.clearResumeBtn.addEventListener("click", () => void clearDefaultResume());

void initialize();

async function initialize() {
  try {
    await Promise.all([syncPageSupport(), syncProfileState(), syncResumeState()]);
    updateStartAvailability();
    await syncRuntimeState();
  } catch (error) {
    setStatus(`读取扩展状态失败：${error.message}`, true);
  }
}

async function syncPageSupport() {
  const [tab] = await queryTabs({ active: true, currentWindow: true });
  const url = String(tab?.url || "");
  els.pageSupport.classList.remove("blocked", "unsupported");

  if (isBlockedCandidatePlatformUrl(url)) {
    activePageAllowed = false;
    els.pageSupport.classList.add("blocked");
    els.supportTitle.textContent = "当前页面由专用连接器处理";
    els.supportDetail.textContent = "BOSS 与智联继续使用求职者系统原有流程，本助手不会接管。";
    return;
  }

  if (!isOrdinaryWebUrl(url)) {
    activePageAllowed = false;
    els.pageSupport.classList.add("unsupported");
    els.supportTitle.textContent = "当前页面不能预填";
    els.supportDetail.textContent = "请先打开企业官网或招聘系统中的网申表单。";
    return;
  }

  activePageAllowed = true;
  els.supportTitle.textContent = "当前页面可以扫描";
  els.supportDetail.textContent = "只处理本页可识别字段，进入下一页后需要再次点击。";
}

async function syncProfileState() {
  const settings = await sendRuntimeMessage({ type: "OJAF_GET_SETTINGS" });
  const summary = countProfileData(settings?.profileV2);
  hasProfileData = summary.fields > 0;
  els.profileTitle.textContent = hasProfileData ? "网申资料已就绪" : "尚未导入网申资料";
  els.profileDetail.textContent = hasProfileData
    ? `已保存 ${summary.sections} 个板块、${summary.fields} 项字段；具体值已隐藏`
    : "请在资料设置中导入求职者系统生成的资料";
}

function countProfileData(profile) {
  let sections = 0;
  let fields = 0;
  for (const section of Object.values(profile?.sections || {})) {
    let sectionFields = countNonEmptyValues(section?.values) + countCustomValues(section?.custom);
    for (const item of section?.items || []) {
      sectionFields += countNonEmptyValues(item?.values) + countCustomValues(item?.custom);
    }
    if (sectionFields > 0) sections += 1;
    fields += sectionFields;
  }
  return { sections, fields };
}

function countNonEmptyValues(values) {
  return Object.values(values || {}).filter((value) => String(value || "").trim()).length;
}

function countCustomValues(items) {
  return (items || []).filter((item) => String(item?.label || "").trim() && String(item?.value || "").trim()).length;
}

async function syncResumeState() {
  const values = await chrome.storage.local.get({ [RESUME_STORAGE_KEY]: null });
  renderResumeState(values[RESUME_STORAGE_KEY]);
}

function renderResumeState(resume) {
  hasResume = Boolean(resume?.dataUrl && resume?.size);
  els.resumeTitle.textContent = hasResume ? "默认简历已保存在本机" : "尚未保存默认简历";
  els.resumeDetail.textContent = hasResume
    ? `${formatMegabytes(resume.size)} MB；只会装入明确标注为简历的附件框`
    : "支持 PDF、DOCX，最大 10 MB";
  els.clearResumeBtn.disabled = !hasResume;
  updateStartAvailability();
}

async function saveDefaultResume(event) {
  const file = event.target.files?.[0];
  if (!file) return;
  try {
    const suffix = String(file.name || "").toLowerCase().split(".").pop();
    if (!new Set(["pdf", "docx"]).has(suffix)) {
      throw new Error("默认简历只支持 PDF 或 DOCX");
    }
    if (file.size < 1 || file.size > MAX_RESUME_BYTES) {
      throw new Error("默认简历必须大于 0 且不超过 10 MB");
    }
    const resume = {
      name: suffix === "pdf" ? "网申简历.pdf" : "网申简历.docx",
      size: file.size,
      type: file.type || (suffix === "pdf"
        ? "application/pdf"
        : "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
      dataUrl: await readDataUrl(file),
      savedAt: new Date().toISOString()
    };
    await chrome.storage.local.set({ [RESUME_STORAGE_KEY]: resume });
    renderResumeState(resume);
    setStatus("默认简历已保存到本机。原文件名不会显示或带入网申页面。 ");
  } catch (error) {
    setStatus(error.message || "默认简历保存失败", true);
  } finally {
    event.target.value = "";
  }
}

async function clearDefaultResume() {
  await chrome.storage.local.remove(RESUME_STORAGE_KEY);
  renderResumeState(null);
  setStatus("默认简历附件已从扩展中移除。 ");
}

function readDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("默认简历读取失败"));
    reader.readAsDataURL(file);
  });
}

function formatMegabytes(bytes) {
  return (Number(bytes || 0) / 1024 / 1024).toFixed(2);
}

function updateStartAvailability() {
  els.startAutofillBtn.disabled = !activePageAllowed || (!hasProfileData && !hasResume);
}

async function syncRuntimeState(options = {}) {
  if (!activePageAllowed) return;
  try {
    const response = await sendToActiveTab({ type: "OJAF_GET_RUNTIME_STATE" });
    applyRuntimeState(response?.data || {}, options);
  } catch {
    updateStartAvailability();
    setStartLabel(DEFAULT_START_LABEL);
  }
}

function applyRuntimeState(state = {}, options = {}) {
  const busy = Boolean(state.autofillInProgress);
  els.startAutofillBtn.disabled = busy || !activePageAllowed || (!hasProfileData && !hasResume);
  setStartLabel(busy ? "正在扫描当前页…" : DEFAULT_START_LABEL);
  if (options.updateStatus === false) return;

  if (busy) {
    const progress = state.autofillProgress || {};
    setStatus(`${progress.stepLabel || progress.stage || "正在处理当前页面"}，请勿重复点击。`);
  } else if (state.autofillSummary) {
    const summary = state.autofillSummary;
    setStatus(`上次处理：已填写 ${summary.filled || 0} 项，待确认 ${getPendingCount(summary)} 项。`);
  }
}

function setStartLabel(value) {
  const label = els.startAutofillBtn.querySelector("span");
  if (label) label.textContent = value;
}

async function showProfilePanel() {
  try {
    await sendToActiveTab({ type: "OJAF_SHOW_PROFILE_PANEL" });
    setStatus("已在当前页面打开待处理资料面板。 ");
  } catch (error) {
    setStatus(`打开失败：${error.message}`, true);
  }
}

async function startAutofill() {
  try {
    els.startAutofillBtn.disabled = true;
    setStartLabel("正在扫描当前页…");
    setStatus("正在识别字段并装入能确定的本机资料。 ");
    const response = await sendToActiveTab({ type: "OJAF_START_AUTOFILL" });
    const data = response?.data || {};
    const uploaded = Number(data.fileUploaded || 0);
    const attachmentNote = uploaded ? `，已装入简历附件 ${uploaded} 处` : "";
    if (data.ok) {
      setStatus(`本页处理完成：已填写 ${data.filled || 0} 项${attachmentNote}，待确认 ${getPendingCount(data)} 项。请逐项复核。`);
    } else if (data.reason === "no candidates") {
      setStatus(`没有找到可直接填写的字段${attachmentNote}；橙色标记需要本人处理。`);
    } else if (data.reason === "busy") {
      setStatus("当前已有扫描任务在运行，请稍候。", true);
    } else {
      setStatus(`本页处理未完成：${data.reason || "请查看页面标记"}`, true);
    }
  } catch (error) {
    setStatus(`预填失败：${error.message}`, true);
  } finally {
    await syncRuntimeState({ updateStatus: false });
  }
}

async function clearMarks() {
  try {
    await sendToActiveTab({ type: "OJAF_CLEAR_MARKS" });
    setStatus("已清除颜色标记，不会改动表单内容。 ");
  } catch (error) {
    setStatus(`清除失败：${error.message}`, true);
  }
}

function getPendingCount(summary = {}) {
  return Number(summary.pending ?? Number(summary.skipped || 0) + Number(summary.failed || 0));
}

function setStatus(message, isError = false) {
  els.status.textContent = message;
  els.status.classList.toggle("error", isError);
}

async function sendToActiveTab(message) {
  const [tab] = await queryTabs({ active: true, currentWindow: true });
  if (!tab?.id) throw new Error("没有可处理的当前页面");
  if (isBlockedCandidatePlatformUrl(tab.url || "")) {
    throw new Error("BOSS 与智联必须使用求职者系统已有的专用连接器");
  }
  if (!isOrdinaryWebUrl(tab.url || "")) throw new Error("当前页面不是普通网申网页");

  await executeScript(tab.id, "src/content.js");
  try {
    return await sendTabMessage(tab.id, message);
  } catch (firstError) {
    await executeScript(tab.id, "src/content.js");
    try {
      return await sendTabMessage(tab.id, message);
    } catch {
      throw firstError;
    }
  }
}

function isBlockedCandidatePlatformUrl(value) {
  try {
    const hostname = new URL(value).hostname.toLowerCase();
    return hostname === "zhipin.com" || hostname.endsWith(".zhipin.com")
      || hostname === "zhaopin.com" || hostname.endsWith(".zhaopin.com");
  } catch {
    return false;
  }
}

function isOrdinaryWebUrl(value) {
  try {
    return ["http:", "https:"].includes(new URL(value).protocol);
  } catch {
    return false;
  }
}

function queryTabs(query) {
  return new Promise((resolve) => chrome.tabs.query(query, resolve));
}

function executeScript(tabId, file) {
  return new Promise((resolve, reject) => {
    chrome.scripting.executeScript({ target: { tabId }, files: [file] }, () => {
      const error = chrome.runtime.lastError;
      error ? reject(new Error(error.message)) : resolve();
    });
  });
}

function sendTabMessage(tabId, message) {
  return new Promise((resolve, reject) => {
    chrome.tabs.sendMessage(tabId, message, (response) => {
      const error = chrome.runtime.lastError;
      if (error) return reject(new Error(error.message));
      if (!response?.ok) return reject(new Error(response?.error || "页面没有返回处理结果"));
      resolve(response);
    });
  });
}

function sendRuntimeMessage(message) {
  return new Promise((resolve, reject) => {
    chrome.runtime.sendMessage(message, (response) => {
      const error = chrome.runtime.lastError;
      if (error) return reject(new Error(error.message));
      if (!response?.ok) return reject(new Error(response?.error || "扩展服务没有返回结果"));
      resolve(response.data);
    });
  });
}
