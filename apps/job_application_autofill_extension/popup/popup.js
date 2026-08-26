const PROFILE_KEY = "candidateApplicationProfile";
const RESUME_KEY = "candidateDefaultResume";
const MAX_RESUME_BYTES = 10 * 1024 * 1024;
const BLOCKED_HOSTS = ["zhipin.com", "zhaopin.com"];

function setProfileStatus(profile) {
  const status = document.getElementById("profile-status");
  const title = status.querySelector("strong");
  const detail = status.querySelector("p");
  const sections = profile?.sections && typeof profile.sections === "object"
    ? Object.keys(profile.sections).length
    : 0;
  status.classList.toggle("ready", sections > 0);
  title.textContent = sections ? "网申资料已就绪" : "尚未导入资料";
  detail.textContent = sections
    ? `已保存 ${sections} 个资料板块；具体值不在弹窗中展示。`
    : "先从求职系统“网申资料”页导出 JSON，再在这里导入。";
  document.getElementById("fill-page").disabled = !sections;
}

function setResumeStatus(resume) {
  document.getElementById("resume-status").textContent = resume?.name
    ? `默认简历已保存：${resume.name} · ${(resume.size / 1024 / 1024).toFixed(2)} MB`
    : "尚未保存默认简历；文件上传字段会留待本人处理。";
}

function validProfile(value) {
  return Boolean(
    value
    && value.format === "CandidateLocalApplicationProfile"
    && value.version === 1
    && value.sections
    && typeof value.sections === "object"
    && value.safety?.localOnly === true
    && value.safety?.finalSubmitEnabled === false,
  );
}

function readDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("默认简历读取失败"));
    reader.readAsDataURL(file);
  });
}

function renderResult(result) {
  const target = document.getElementById("result");
  target.hidden = false;
  target.replaceChildren();
  const title = document.createElement("strong");
  title.textContent = result.error || "当前页预填完成，请逐项复核";
  target.append(title);
  if (result.error) return;
  const labels = [
    ["已填", result.summary.filled],
    ["待确认", result.summary.reviewRequired],
    ["缺资料", result.summary.missing],
    ["未匹配", result.summary.unmatched],
  ];
  const list = document.createElement("dl");
  for (const [label, value] of labels) {
    const item = document.createElement("div");
    const term = document.createElement("dt");
    const count = document.createElement("dd");
    term.textContent = label;
    count.textContent = String(value);
    item.append(term, count);
    list.append(item);
  }
  target.append(list);
  const note = document.createElement("p");
  note.textContent = "绿色字段已写入；橙色字段需要本人选择或确认。扩展没有点击提交。";
  target.append(note);
}

chrome.storage.local.get({ [PROFILE_KEY]: null, [RESUME_KEY]: null }, (items) => {
  setProfileStatus(items[PROFILE_KEY]);
  setResumeStatus(items[RESUME_KEY]);
});

document.getElementById("profile-file").addEventListener("change", async (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  try {
    const profile = JSON.parse(await file.text());
    if (!validProfile(profile)) throw new Error("文件不是求职系统导出的网申助手资料");
    await chrome.storage.local.set({ [PROFILE_KEY]: profile });
    setProfileStatus(profile);
    renderResult({ error: "网申资料已保存到本机扩展。" });
  } catch (error) {
    renderResult({ error: error instanceof Error ? error.message : "网申资料导入失败" });
  } finally {
    event.target.value = "";
  }
});

document.getElementById("resume-file").addEventListener("change", async (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  try {
    const suffix = file.name.toLowerCase().split(".").pop();
    if (!["pdf", "docx"].includes(suffix || "")) throw new Error("默认简历仅支持 PDF 或 DOCX");
    if (file.size < 1 || file.size > MAX_RESUME_BYTES) throw new Error("默认简历必须大于 0 且不超过 10MB");
    const resume = {
      name: file.name,
      size: file.size,
      type: file.type || (suffix === "pdf" ? "application/pdf" : "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
      dataUrl: await readDataUrl(file),
      savedAt: new Date().toISOString(),
    };
    await chrome.storage.local.set({ [RESUME_KEY]: resume });
    setResumeStatus(resume);
    renderResult({ error: "默认简历已保存在本机扩展中。" });
  } catch (error) {
    renderResult({ error: error instanceof Error ? error.message : "默认简历保存失败" });
  } finally {
    event.target.value = "";
  }
});

document.getElementById("fill-page").addEventListener("click", async () => {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab?.id || !tab.url) throw new Error("没有可处理的当前网页");
    const url = new URL(tab.url);
    if (!["http:", "https:"].includes(url.protocol)) throw new Error("当前页面不是普通网页");
    if (BLOCKED_HOSTS.some((host) => url.hostname === host || url.hostname.endsWith(`.${host}`))) {
      throw new Error("BOSS 与智联必须使用求职系统原有受控连接器");
    }
    const items = await chrome.storage.local.get({ [PROFILE_KEY]: null, [RESUME_KEY]: null });
    if (!validProfile(items[PROFILE_KEY])) throw new Error("请先导入网申资料");
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["src/autofill.js"] });
    const result = await chrome.tabs.sendMessage(tab.id, {
      type: "candidate_application_autofill.preview_and_fill",
      profile: items[PROFILE_KEY],
      resume: items[RESUME_KEY],
    });
    renderResult(result || { error: "当前页面没有返回预填结果" });
  } catch (error) {
    renderResult({ error: error instanceof Error ? error.message : "当前页预填失败" });
  }
});

document.getElementById("clear-local").addEventListener("click", async () => {
  await chrome.storage.local.remove([PROFILE_KEY, RESUME_KEY]);
  setProfileStatus(null);
  setResumeStatus(null);
  renderResult({ error: "扩展中的本机资料副本已清空。" });
});
