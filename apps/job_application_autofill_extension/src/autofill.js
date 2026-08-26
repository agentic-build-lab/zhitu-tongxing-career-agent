(() => {
  if (globalThis.__candidateApplicationAutofillLoaded) return;
  globalThis.__candidateApplicationAutofillLoaded = true;

  const HIGH_RISK = /证件|身份证|出生|生日|性别|民族|政治面貌|婚姻|健康|疾病|犯罪|不良记录|亲属|家庭|紧急联系人|证明人|背景调查|声明|持股|兼职|永久居留|identity|idnumber|birth|gender|marital|health|family|emergency|backgroundcheck/i;
  const RESUME_FIELD = /简历|个人履历|resume|curriculumvitae|\bcv\b/i;
  const SKIPPED_TYPES = new Set(["hidden", "submit", "button", "reset", "image", "password"]);

  const aliases = {
    "姓名": ["姓名", "全名", "候选人姓名", "name", "full name", "legal name"],
    "电话": ["电话", "联系电话", "手机号", "手机号码", "phone", "mobile", "telephone"],
    "联系电话": ["电话", "联系电话", "手机号", "手机号码", "phone", "mobile", "telephone"],
    "邮箱": ["邮箱", "电子邮箱", "电子邮件", "email", "e-mail"],
    "现居城市": ["现居城市", "当前城市", "居住城市", "current city", "city"],
    "GitHub": ["github", "github地址", "github主页"],
    "作品集网址": ["作品集", "作品集网址", "个人主页", "portfolio", "website"],
    "最高学历": ["最高学历", "学历", "学位", "education", "degree", "qualification"],
    "学校": ["学校", "院校", "毕业院校", "school", "university", "college"],
    "专业": ["专业", "所学专业", "major", "field of study"],
    "毕业年份": ["毕业年份", "毕业时间", "graduation year", "graduation date"],
    "意向岗位": ["意向岗位", "期望岗位", "目标岗位", "target role", "target position"],
    "期望工作城市": ["期望工作城市", "意向城市", "target city", "preferred location"],
    "核心目标薪资": ["核心目标薪资", "期望薪资", "expected salary", "salary expectation"],
    "专业技能": ["专业技能", "技能", "技能特长", "skills", "technical skills"],
    "项目经历": ["项目经历", "项目经验", "projects", "project experience"],
    "工作经历": ["工作经历", "工作经验", "employment history", "work experience"],
    "证书资质": ["证书", "资质证书", "证书资质", "certificates", "certifications"],
  };

  function normalize(value) {
    return String(value || "").toLowerCase().replace(/[^0-9a-z\u4e00-\u9fff]+/g, "");
  }

  function fieldAliases(label) {
    const key = normalize(label);
    for (const [canonical, values] of Object.entries(aliases)) {
      if ([canonical, ...values].some((value) => normalize(value) === key)) return [...new Set([canonical, ...values, label])];
    }
    return [label];
  }

  function flattenProfile(profile) {
    const result = [];
    for (const [sectionKey, section] of Object.entries(profile?.sections || {})) {
      for (const [itemIndex, item] of (section?.items || []).entries()) {
        for (const [label, rawValue] of Object.entries(item?.values || {})) {
          const value = Array.isArray(rawValue) ? rawValue.filter(Boolean).join("、") : String(rawValue || "").trim();
          if (!label || !value) continue;
          for (const alias of fieldAliases(label)) result.push({ alias: normalize(alias), label, sectionKey, itemIndex, value });
        }
      }
    }
    return result;
  }

  function isVisible(element) {
    const style = getComputedStyle(element);
    const rect = element.getBoundingClientRect();
    return style.display !== "none" && style.visibility !== "hidden" && rect.width > 0 && rect.height > 0;
  }

  function labelText(element) {
    const parts = [];
    if (element.labels) parts.push(...Array.from(element.labels).map((label) => label.textContent));
    parts.push(element.getAttribute("aria-label"), element.getAttribute("placeholder"), element.getAttribute("name"), element.id);
    const container = element.closest("label, .form-item, .form-group, .ant-form-item, .el-form-item, [class*='form-item'], [class*='field']");
    if (container) {
      const explicit = container.querySelector("label, .label, [class*='label']");
      parts.push(explicit?.textContent, container.getAttribute("aria-label"));
    }
    return parts.filter(Boolean).join(" ").replace(/\s+/g, " ").trim().slice(0, 500);
  }

  function setNativeValue(element, value) {
    const prototype = element instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(prototype, "value")?.set;
    setter ? setter.call(element, value) : (element.value = value);
    element.dispatchEvent(new Event("input", { bubbles: true }));
    element.dispatchEvent(new Event("change", { bubbles: true }));
    element.dispatchEvent(new Event("blur", { bubbles: true }));
  }

  function mark(element, status, note) {
    element.dataset.candidateAutofillState = status;
    element.style.outline = status === "filled" ? "2px solid #2d9b70" : "2px solid #e39a25";
    element.style.outlineOffset = "2px";
    element.title = note;
  }

  function bestMatch(identity, catalog) {
    const normalized = normalize(identity);
    let best = null;
    for (const item of catalog) {
      if (!normalized || !item.alias) continue;
      const confidence = item.alias === normalized
        ? .98
        : item.alias.length >= 2 && (normalized.includes(item.alias) || item.alias.includes(normalized))
          ? .9
          : 0;
      if (confidence && (!best || confidence > best.confidence)) best = { ...item, confidence };
    }
    return best;
  }

  function optionFor(select, value) {
    const target = normalize(value);
    return Array.from(select.options).find((option) => {
      const optionValue = normalize(`${option.textContent} ${option.value}`);
      return optionValue === target || (target.length >= 2 && (optionValue.includes(target) || target.includes(optionValue)));
    });
  }

  function dataUrlFile(resume) {
    if (!resume?.dataUrl || !resume?.name) return null;
    const [header, encoded] = resume.dataUrl.split(",", 2);
    if (!encoded) return null;
    const binary = atob(encoded);
    const bytes = new Uint8Array(binary.length);
    for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
    const type = /data:([^;]+)/.exec(header)?.[1] || resume.type || "application/octet-stream";
    return new File([bytes], resume.name, { type, lastModified: Date.now() });
  }

  function uploadResume(element, resume, identity) {
    if (!RESUME_FIELD.test(identity)) return false;
    const file = dataUrlFile(resume);
    if (!file) return false;
    try {
      const transfer = new DataTransfer();
      transfer.items.add(file);
      element.files = transfer.files;
      element.dispatchEvent(new Event("input", { bubbles: true }));
      element.dispatchEvent(new Event("change", { bubbles: true }));
      return element.files?.length === 1;
    } catch {
      return false;
    }
  }

  function fillPage(profile, resume) {
    const catalog = flattenProfile(profile);
    const elements = Array.from(document.querySelectorAll("input, select, textarea")).filter((element) => {
      const type = String(element.type || "").toLowerCase();
      return !SKIPPED_TYPES.has(type) && !element.disabled && !element.readOnly && isVisible(element);
    });
    const summary = { total: elements.length, filled: 0, reviewRequired: 0, missing: 0, unmatched: 0, fileUploaded: 0 };
    const fields = [];
    for (const element of elements) {
      const identity = labelText(element);
      const highRisk = HIGH_RISK.test(normalize(identity));
      const required = element.required || element.getAttribute("aria-required") === "true";
      if (element instanceof HTMLInputElement && element.type === "file") {
        const uploaded = uploadResume(element, resume, identity);
        uploaded ? (summary.filled += 1, summary.fileUploaded += 1) : summary.reviewRequired += 1;
        mark(element, uploaded ? "filled" : "review", uploaded ? "已装入本机默认简历，请复核" : "请本人选择要上传的文件");
        fields.push({ label: identity || "文件上传", status: uploaded ? "filled" : "review_required", sourceLabel: "默认简历", confidence: uploaded ? .98 : 0 });
        continue;
      }
      const match = bestMatch(identity, catalog);
      if (!match) {
        required ? summary.missing += 1 : summary.unmatched += 1;
        if (required) mark(element, "review", "必填字段缺少可靠本机资料");
        fields.push({ label: identity || "未命名字段", status: required ? "missing" : "unmatched", sourceLabel: "", confidence: 0 });
        continue;
      }
      if (highRisk) {
        summary.reviewRequired += 1;
        mark(element, "review", `高风险字段待本人确认；建议资料：${match.label}`);
        fields.push({ label: identity || "未命名字段", status: "review_required", sourceLabel: match.label, confidence: match.confidence });
        continue;
      }
      let filled = false;
      if (element instanceof HTMLSelectElement) {
        const option = optionFor(element, match.value);
        if (option) {
          element.value = option.value;
          element.dispatchEvent(new Event("change", { bubbles: true }));
          filled = true;
        }
      } else if (element instanceof HTMLInputElement && ["checkbox", "radio"].includes(element.type)) {
        const optionIdentity = normalize(`${identity} ${element.value} ${element.closest("label")?.textContent || ""}`);
        const target = normalize(match.value);
        if (element.type === "radio") filled = target.length >= 1 && (optionIdentity.includes(target) || target.includes(normalize(element.value)));
        else if (/^(是|yes|true|1)$/.test(target)) filled = true;
        else if (/^(否|no|false|0)$/.test(target)) filled = false;
        else filled = false;
        if (filled) {
          element.checked = true;
          element.dispatchEvent(new Event("change", { bubbles: true }));
        }
      } else {
        setNativeValue(element, match.value);
        filled = element.value === match.value;
      }
      if (filled) {
        summary.filled += 1;
        mark(element, "filled", `来自本机资料：${match.label}；请复核`);
      } else {
        summary.reviewRequired += 1;
        mark(element, "review", `已匹配 ${match.label}，控件需要本人选择`);
      }
      fields.push({ label: identity || "未命名字段", status: filled ? "filled" : "review_required", sourceLabel: match.label, confidence: match.confidence });
    }
    return { summary, fields, actualValuesIncluded: false, finalSubmitClicked: false, externalNetworkRequested: false };
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (message?.type !== "candidate_application_autofill.preview_and_fill") return false;
    try {
      sendResponse(fillPage(message.profile, message.resume));
    } catch (error) {
      sendResponse({ error: error instanceof Error ? error.message : "当前页预填失败" });
    }
    return false;
  });
})();
