(() => {
  const LIVE_SEND_BUILD_ENABLED = false;
  const MAX_MESSAGE_LENGTH = 500;

  const RECIPIENT_SELECTORS = [
    ".chat-conversation-header .name",
    ".chat-header .name",
    "[class*='conversation-header'] [class*='name']",
  ];
  const INPUT_SELECTORS = [
    ".chat-input textarea",
    "textarea[placeholder*='消息']",
    "textarea[placeholder*='回复']",
    ".chat-input [contenteditable='true']",
    "[contenteditable='true'][data-placeholder*='消息']",
  ];
  const SEND_BUTTON_SELECTORS = [
    ".chat-input button[class*='send']",
    "button[class*='send']",
    "button[type='submit']",
  ];

  function normalizedText(value) {
    return typeof value === "string" ? value.replace(/\s+/g, " ").trim() : "";
  }

  function visibleMatches(selectors) {
    const matches = [];
    const seen = new Set();
    for (const selector of selectors) {
      for (const element of document.querySelectorAll(selector)) {
        if (seen.has(element)) continue;
        if (!(element.offsetWidth || element.offsetHeight)) continue;
        seen.add(element);
        matches.push(element);
      }
    }
    return matches;
  }

  function preflight(action) {
    const reasons = [];
    if (!action || action.type !== "send_message") reasons.push("动作类型不是send_message");
    if (action?.mode !== "dry_run") {
      reasons.push("动作模式无效");
    }

    const dispatchToken = normalizedText(action?.dispatchToken);
    if (!/^[A-Za-z0-9_-]{32,128}$/.test(dispatchToken)) {
      reasons.push("派发令牌缺失或格式无效");
    }

    const expectedRecipient = normalizedText(action?.recipient);
    const messageText = normalizedText(action?.messageText);
    if (!expectedRecipient) reasons.push("缺少目标联系人");
    if (!messageText) reasons.push("消息为空");
    if (messageText.length > MAX_MESSAGE_LENGTH) reasons.push("消息超过500字");

    const recipients = visibleMatches(RECIPIENT_SELECTORS);
    const inputs = visibleMatches(INPUT_SELECTORS);
    const sendButtons = visibleMatches(SEND_BUTTON_SELECTORS);
    const observedRecipient = recipients.length === 1
      ? normalizedText(recipients[0].textContent)
      : "";

    if (recipients.length !== 1) reasons.push(`目标联系人标题数量为${recipients.length}`);
    if (inputs.length !== 1) reasons.push(`消息输入框数量为${inputs.length}`);
    if (sendButtons.length !== 1) reasons.push(`发送按钮数量为${sendButtons.length}`);
    if (observedRecipient && observedRecipient !== expectedRecipient) {
      reasons.push("当前联系人与计划联系人不一致");
    }

    return {
      actionId: normalizedText(action?.id),
      actionType: "send_message",
      dispatchToken,
      mode: normalizedText(action?.mode),
      platformId: "boss_jobs",
      expectedRecipient,
      observedRecipient,
      messageLength: messageText.length,
      inputCount: inputs.length,
      sendButtonCount: sendButtons.length,
      ready: reasons.length === 0,
      reasons,
      domMutationPerformed: false,
      checkedAt: new Date().toISOString(),
    };
  }

  function setInputValue(element, value) {
    if (element instanceof HTMLTextAreaElement || element instanceof HTMLInputElement) {
      const prototype = Object.getPrototypeOf(element);
      const setter = Object.getOwnPropertyDescriptor(prototype, "value")?.set;
      if (!setter) throw new Error("输入框不支持安全赋值");
      setter.call(element, value);
    } else if (element instanceof HTMLElement && element.isContentEditable) {
      element.textContent = value;
    } else {
      throw new Error("不支持的输入框类型");
    }
    element.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: value }));
    element.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function validateExecutionGrant(action) {
    const grant = action?.executionGrant;
    const reasons = [];
    if (typeof action?.authorizationToken === "string") {
      reasons.push("旧式授权令牌不受支持");
    }
    if (!grant || typeof grant !== "object") {
      reasons.push("缺少宿主签发的结构化执行授权");
      return reasons;
    }
    const requiredBindings = {
      version: "career_action_grant_v1",
      actionId: normalizedText(action?.id),
      platformId: "boss_jobs",
      actionType: "send_message",
      draftId: normalizedText(action?.draftId),
      opportunityId: normalizedText(action?.opportunityId),
      conversationId: normalizedText(action?.conversationId),
      recipient: normalizedText(action?.recipient),
    };
    for (const [field, expected] of Object.entries(requiredBindings)) {
      if (!expected || normalizedText(grant[field]) !== expected) {
        reasons.push(`执行授权未正确绑定${field}`);
      }
    }
    if (!/^[A-Za-z0-9_-]{32,128}$/.test(normalizedText(grant.nonce))) {
      reasons.push("执行授权nonce无效");
    }
    if (!/^[a-f0-9]{64}$/.test(normalizedText(grant.messageSha256))) {
      reasons.push("执行授权缺少消息摘要");
    }
    const expiresAt = Date.parse(normalizedText(grant.expiresAt));
    if (!Number.isFinite(expiresAt) || expiresAt <= Date.now()) {
      reasons.push("执行授权已过期或期限无效");
    }
    if (!normalizedText(grant.signature)) reasons.push("执行授权缺少签名");

    // 尚未接入宿主授权账本和签名校验。此处必须保持失败关闭；
    // 仅翻转真实发送构建常量，或提供任意64位十六进制串，都不能越过该门。
    reasons.push("宿主执行授权账本校验尚未实现");
    return reasons;
  }

  function execute(action) {
    const result = preflight(action);
    if (!LIVE_SEND_BUILD_ENABLED) {
      return { ...result, ready: false, reasons: [...result.reasons, "当前构建已锁定真实发送"] };
    }
    if (action.mode !== "execute") {
      return { ...result, ready: false, reasons: [...result.reasons, "只有execute模式可以发送"] };
    }
    const grantReasons = validateExecutionGrant(action);
    if (grantReasons.length > 0) {
      return { ...result, ready: false, reasons: [...result.reasons, ...grantReasons] };
    }
    if (!result.ready) return result;

    const input = visibleMatches(INPUT_SELECTORS)[0];
    const sendButton = visibleMatches(SEND_BUTTON_SELECTORS)[0];
    setInputValue(input, action.messageText);
    sendButton.click();
    return { ...result, domMutationPerformed: true, sentAt: new Date().toISOString() };
  }

  globalThis.CareerCompanionActionPreflight = {
    liveSendBuildEnabled: LIVE_SEND_BUILD_ENABLED,
    preflight,
    execute,
  };
})();
