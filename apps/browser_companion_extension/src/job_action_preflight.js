(() => {
  const LIVE_JOB_ACTION_BUILD_ENABLED = false;
  const ACTION_SELECTORS = {
    favorite_job: [
      "button[aria-label*='收藏']",
      "button[class*='collect']",
      "[class*='job'] button[class*='favorite']",
    ],
    follow_company: [
      "button[aria-label*='关注']",
      "button[class*='follow']",
      "[class*='company'] button[class*='attention']",
    ],
    submit_application: [
      "button[class*='apply']",
      "a[class*='apply']",
      "button[class*='deliver']",
    ],
    contact_hr: [
      "button[class*='chat']",
      "a[class*='chat']",
      "button[class*='communicate']",
    ],
  };
  const ACTION_LABELS = {
    favorite_job: ["收藏", "已收藏"],
    follow_company: ["关注", "已关注"],
    submit_application: ["投递", "申请", "立即沟通"],
    contact_hr: ["沟通", "联系", "继续沟通", "立即沟通"],
  };

  function normalized(value) {
    return typeof value === "string" ? value.replace(/\s+/g, " ").trim() : "";
  }

  function visibleMatches(selectors) {
    const matches = [];
    const seen = new Set();
    for (const selector of selectors ?? []) {
      for (const element of document.querySelectorAll(selector)) {
        if (seen.has(element) || !(element.offsetWidth || element.offsetHeight)) continue;
        seen.add(element);
        matches.push(element);
      }
    }
    return matches;
  }

  function preflight(action) {
    const actionType = normalized(action?.actionType);
    const reasons = [];
    const dispatchToken = normalized(action?.dispatchToken);
    const targetUrl = normalized(action?.targetUrl);
    const expectedLabel = normalized(action?.expectedLabel);
    const currentUrl = `${location.origin}${location.pathname}`;
    const visiblePageText = normalized(document.body?.innerText);
    let matches = [];
    if (!/^[A-Za-z0-9_-]{32,128}$/.test(dispatchToken)) {
      reasons.push("派发令牌缺失或格式无效");
    }
    if (action?.type !== "job_action") reasons.push("动作类型不是job_action");
    if (action?.mode !== "dry_run") reasons.push("当前仅允许dry_run");
    if (!targetUrl || currentUrl !== targetUrl) {
      reasons.push("当前页面不是目标岗位URL");
    }
    const expectedParts = expectedLabel.split("｜").map(normalized).filter(Boolean);
    if (expectedParts.length && !expectedParts.every((part) => visiblePageText.includes(part))) {
      reasons.push("当前页面未同时出现预期公司和岗位名称");
    }
    if (actionType === "open_job") {
      // Opening is navigation and remains disabled; this only confirms the page identity.
    } else if (ACTION_SELECTORS[actionType]) {
      matches = visibleMatches(ACTION_SELECTORS[actionType]);
      if (matches.length !== 1) reasons.push(`目标动作按钮数量为${matches.length}`);
      if (matches.length === 1) {
        const label = normalized(matches[0].textContent || matches[0].getAttribute("aria-label"));
        if (!(ACTION_LABELS[actionType] ?? []).some((term) => label.includes(term))) {
          reasons.push("唯一按钮的文字与动作不匹配");
        }
      }
    } else {
      reasons.push("不支持的岗位动作");
    }
    return {
      actionId: normalized(action?.id),
      actionType,
      dispatchToken,
      platformId: "boss_jobs",
      mode: normalized(action?.mode),
      targetUrl,
      expectedLabel,
      currentUrl,
      matchedElementCount: matches.length,
      observedLabel: matches.length === 1 ? normalized(matches[0].textContent) : "",
      ready: reasons.length === 0,
      reasons,
      domMutationPerformed: false,
      liveExecutionEnabled: false,
      checkedAt: new Date().toISOString(),
    };
  }

  function execute(action) {
    const result = preflight(action);
    return {
      ...result,
      ready: false,
      reasons: [...result.reasons, "当前构建已锁定关注、收藏、投递和联系HR"],
    };
  }

  globalThis.CareerCompanionJobActionPreflight = {
    liveJobActionBuildEnabled: LIVE_JOB_ACTION_BUILD_ENABLED,
    preflight,
    execute,
  };
})();
