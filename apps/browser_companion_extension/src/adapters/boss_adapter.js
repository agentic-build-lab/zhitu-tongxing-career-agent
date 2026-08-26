(() => {
  const JOB_CARD_SELECTORS = [
    ".job-card-wrapper",
    ".job-list-box > li",
    ".sub-ul-box > li",
    ".company-job-item",
  ];

  const UNREAD_SELECTORS = [
    ".chat-list [class*='unread']",
    ".chat-list [class*='badge']",
    ".user-list [class*='unread']",
    ".user-list [class*='badge']",
    "[class*='conversation'] [class*='unread']",
  ];

  function isVisible(element) {
    return Boolean(element && (element.offsetWidth || element.offsetHeight));
  }

  function firstText(root, selectors) {
    for (const selector of selectors) {
      const value = root.querySelector(selector)?.textContent?.trim();
      if (value) return value.replace(/\s+/g, " ").slice(0, 240);
    }
    return "";
  }

  function firstLongText(root, selectors, maximumLength = 12000) {
    for (const selector of selectors) {
      const value = root.querySelector(selector)?.textContent?.trim();
      if (value) return value.replace(/\s+/g, " ").slice(0, maximumLength);
    }
    return "";
  }

  function recruiterActivityText(root) {
    const explicit = firstText(root, [
      ".boss-info-attr [class*='active']",
      ".job-boss-info [class*='active']",
      "[class*='recruiter'] [class*='active']",
      "[class*='boss-info'] [class*='active']",
      "[class*='active-time']",
    ]);
    const visible = explicit || String(root?.textContent ?? "").replace(/\s+/g, " ");
    const match = visible.match(
      /(?:刚刚|今日|今天|本日)活跃|(?:[123]|一|二|三)日内活跃|近(?:[123]|一|二|三)日活跃|(?:一周|本周|7日|七日|近7日)内?活跃|(?:一个月|30日|三十日|近30日|本月)内?活跃|(?:超过30日|很久未|近期未)活跃|(?:刚刚|当前|现在)?在线/i,
    );
    return match?.[0]?.slice(0, 80) ?? "";
  }

  function cleanLongText(value, maximumLength = 12000) {
    if (!value) return "";
    const container = document.createElement("div");
    container.innerHTML = String(value);
    return (container.textContent ?? "").replace(/\s+/g, " ").trim().slice(0, maximumLength);
  }

  function metaContent(selectors, maximumLength = 12000) {
    for (const selector of selectors) {
      const value = document.querySelector(selector)?.getAttribute("content")?.trim();
      if (value) return cleanLongText(value, maximumLength);
    }
    return "";
  }

  function jobPostingFromStructuredData() {
    function findPosting(value) {
      if (Array.isArray(value)) {
        for (const item of value) {
          const found = findPosting(item);
          if (found) return found;
        }
        return null;
      }
      if (!value || typeof value !== "object") return null;
      const type = value["@type"];
      if (type === "JobPosting" || (Array.isArray(type) && type.includes("JobPosting"))) {
        return value;
      }
      return findPosting(value["@graph"]);
    }
    for (const script of document.querySelectorAll("script[type='application/ld+json']")) {
      try {
        const posting = findPosting(JSON.parse(script.textContent ?? ""));
        if (posting) return posting;
      } catch {
        // Invalid structured data should not stop passive DOM observation.
      }
    }
    return null;
  }

  function canonicalUrl(value) {
    try {
      const parsed = new URL(value, location.origin);
      if (parsed.hostname !== "www.zhipin.com") return "";
      return `${parsed.origin}${parsed.pathname}`;
    } catch {
      return "";
    }
  }

  function canonicalCompanyUrl(value) {
    const canonical = canonicalUrl(value);
    if (!canonical) return "";
    try {
      const path = new URL(canonical).pathname.toLowerCase();
      return ["/gongsi/", "/companys/", "/company/"].some((prefix) => path.includes(prefix))
        ? canonical
        : "";
    } catch {
      return "";
    }
  }

  function companyHomepageUrl(root) {
    const anchor = root.querySelector([
      "a[href*='/gongsi/']",
      "a[href*='/companys/']",
      "a[href*='/company/']",
    ].join(","));
    return canonicalCompanyUrl(anchor?.href ?? "");
  }

  function structuredOrganization(posting) {
    const value = posting?.hiringOrganization;
    if (Array.isArray(value)) {
      return value.find((item) => item && typeof item === "object") ?? null;
    }
    return value && typeof value === "object" ? value : null;
  }

  function structuredCompanyUrl(organization) {
    const candidates = Array.isArray(organization?.url)
      ? organization.url
      : [organization?.url];
    for (const candidate of candidates) {
      const url = canonicalCompanyUrl(candidate);
      if (url) return url;
    }
    return "";
  }

  function pageType() {
    const path = location.pathname.toLowerCase();
    if (path.includes("/job_detail/")) return "岗位详情";
    if (path.includes("/web/geek/jobs")) return "岗位列表";
    if (path.includes("/web/geek/chat")) return "沟通列表";
    if (path.includes("/gongsi/") || path.includes("/companys/") || path.includes("/company/")) {
      return "公司主页";
    }
    if (path.includes("/job-recommend")) return "岗位推荐";
    return "BOSS页面";
  }

  function unreadCount() {
    const nodes = document.querySelectorAll(UNREAD_SELECTORS.join(","));
    return [...nodes].filter(isVisible).length;
  }

  function searchContext() {
    if (pageType() !== "岗位列表") return null;
    const parameters = new URLSearchParams(location.search);
    return {
      query: (parameters.get("query") ?? "").trim().slice(0, 120),
      city: (parameters.get("city") ?? "").replace(/\D/g, "").slice(0, 20),
      industry: (parameters.get("industry") ?? "").replace(/[^\d,]/g, "").slice(0, 80),
      position: (parameters.get("position") ?? "").replace(/[^\d,]/g, "").slice(0, 80),
    };
  }

  function jobCards() {
    const candidates = [];
    const seen = new Set();
    for (const card of document.querySelectorAll(JOB_CARD_SELECTORS.join(","))) {
      if (!isVisible(card)) continue;
      const detailAnchor = card.querySelector("a[href*='/job_detail/']");
      const detailUrl = canonicalUrl(detailAnchor?.href ?? "");
      const title = firstText(card, [
        ".job-name",
        ".job-info .sub-li-top .name",
        ".job-info-top .name",
        "h3",
        "h4",
      ]);
      if (!title || !detailUrl || seen.has(detailUrl)) continue;
      seen.add(detailUrl);
      const activityText = recruiterActivityText(card);
      candidates.push({
        title,
        company: firstText(card, [
          ".company-name",
          ".user-info .name",
          "[class*='company-name']",
        ]),
        city: firstText(card, [
          ".job-area",
          ".sub-li-bottom-commany-place .name",
          ".sub-li-bottom-company-place .name",
        ]),
        salary: firstText(card, [".salary", "[class*='salary']"]),
        employmentType: firstText(card, [
          ".tag-list",
          ".job-card-footer",
          "[class*='job-tag']",
        ]),
        recruiterName: firstText(card, [
          ".boss-info-attr .name",
          ".job-boss-info .name",
          ".boss-name",
          "[class*='recruiter-name']",
          "[class*='boss-info'] [class*='name']",
        ]),
        recruiterActivityText: activityText,
        recruiterActivityObservedAt: activityText ? new Date().toISOString() : "",
        companyUrl: companyHomepageUrl(card),
        detailUrl,
      });
      if (candidates.length >= 100) break;
    }
    return candidates;
  }

  function jobDetail() {
    if (pageType() !== "岗位详情") return null;
    const structured = jobPostingFromStructuredData();
    const organization = structuredOrganization(structured);
    const structuredCompany = organization?.name ?? "";
    const structuredLocation = structured?.jobLocation?.address;
    const title = firstText(document, [
      ".job-banner .name h1",
      ".job-primary .name h1",
      ".job-name",
      "h1",
    ]) || cleanLongText(structured?.title, 240) || metaContent([
      "meta[property='og:title']",
      "meta[name='title']",
    ], 240);
    const jdText = firstLongText(document, [
      ".job-detail-section .job-sec-text",
      ".job-detail-box .job-sec-text",
      ".job-sec-text",
      "[class*='job-sec-text']",
      "[class*='job-description']",
      "[class*='job-detail-body']",
      "[class*='job-detail'] [class*='text']",
    ]) || cleanLongText(structured?.description) || metaContent([
      "meta[name='description']",
      "meta[property='og:description']",
    ]);
    if (!title && !jdText) return null;
    const activityText = recruiterActivityText(document);
    return {
      title,
      company: firstText(document, [
        ".company-info .company-name",
        ".job-detail-company .company-name",
        ".company-name",
      ]) || cleanLongText(structuredCompany, 240),
      city: firstText(document, [
        ".job-address .location-address",
        ".job-address",
        ".job-location",
      ]) || cleanLongText(
        structuredLocation?.addressLocality ?? structuredLocation?.addressRegion,
        80,
      ),
      salary: firstText(document, [
        ".job-banner .salary",
        ".job-primary .salary",
        ".salary",
      ]),
      employmentType: cleanLongText(structured?.employmentType, 80) || firstText(document, [
        ".job-tags",
        ".job-banner .tag-list",
        "[class*='job-tag']",
      ]),
      recruiterName: firstText(document, [
        ".boss-info-attr .name",
        ".job-boss-info .name",
        ".boss-name",
        "[class*='recruiter-name']",
        "[class*='boss-info'] [class*='name']",
      ]),
      recruiterActivityText: activityText,
      recruiterActivityObservedAt: activityText ? new Date().toISOString() : "",
      companyUrl: companyHomepageUrl(document) || structuredCompanyUrl(organization),
      detailUrl: canonicalUrl(location.href),
      jdText,
    };
  }

  function companyDetail() {
    if (pageType() !== "公司主页") return null;
    const name = firstText(document, [
      ".company-banner-name",
      ".company-name",
      ".company-header h1",
      "h1",
    ]) || metaContent(["meta[property='og:title']", "meta[name='title']"], 240);
    const overview = firstLongText(document, [
      ".company-intro",
      ".company-profile",
      ".company-info-box",
      "[class*='company-intro']",
      "[class*='company-profile']",
    ], 5000) || metaContent([
      "meta[name='description']",
      "meta[property='og:description']",
    ], 5000);
    if (!name && !overview) return null;
    return {
      name,
      overview,
      companyUrl: canonicalCompanyUrl(location.href),
    };
  }

  const CONVERSATION_SELECTORS = [
    "[data-conversation-id]",
    "[data-chat-id]",
    ".chat-list li",
    ".user-list li",
    "[class*='conversation-item']",
    "[class*='chat-item']",
  ];

  const MESSAGE_SELECTORS = [
    "[data-message-id]",
    "[class*='message-item']",
    "[class*='chat-message']",
    "[class*='message-content']",
  ];

  function stableAttribute(element, names) {
    for (const name of names) {
      const value = (element?.getAttribute(name) ?? "").trim();
      if (/^[A-Za-z0-9_:/.-]{3,500}$/.test(value)) return value;
    }
    return "";
  }

  function candidateMessage(element) {
    const text = firstLongText(element, [
      "[class*='message-text']",
      "[class*='text']",
      "[class*='content']",
    ], 2000) || cleanLongText(element?.textContent ?? "", 2000);
    if (!text) return null;
    const classes = String(element?.className ?? "").toLocaleLowerCase();
    const explicit = (element?.getAttribute("data-direction") ?? "").toLocaleLowerCase();
    const direction = ["candidate", "self", "mine", "geek"].includes(explicit)
      || classes.includes("self")
      || classes.includes("mine")
      || classes.includes("geek")
      ? "candidate"
      : ["recruiter", "boss", "other"].includes(explicit)
        || classes.includes("recruiter")
        || classes.includes("boss")
        || classes.includes("other")
        ? "recruiter"
        : "unknown";
    return {
      direction,
      text,
      timeText: firstText(element, ["time", "[class*='time']"]),
      externalMessageId: stableAttribute(element, [
        "data-message-id",
        "data-msg-id",
        "data-id",
      ]),
      messageFingerprint: "",
    };
  }

  function conversationFact(element, includeMessages = false) {
    if (!element || !isVisible(element)) return null;
    const conversationId = stableAttribute(element, [
      "data-conversation-id",
      "data-chat-id",
      "data-user-id",
      "data-id",
    ]);
    if (!conversationId) return null;
    const unreadText = firstText(element, [
      "[class*='unread']",
      "[class*='badge']",
    ]);
    const lastMessageElement = element.querySelector(
      "[class*='last-message'],[class*='preview']",
    );
    const result = {
      conversationId,
      recruiterName: firstText(element, [
        "[class*='name']",
        "[class*='recruiter']",
        "[class*='boss-name']",
      ]),
      companyName: firstText(element, [
        "[class*='company']",
        "[class*='brand']",
      ]),
      jobTitle: firstText(element, [
        "[class*='job']",
        "[class*='position']",
      ]),
      unreadCount: Number.parseInt(unreadText.replace(/\D/g, ""), 10)
        || (unreadText ? 1 : 0),
      lastMessage: candidateMessage(lastMessageElement),
    };
    if (includeMessages) {
      result.messages = [...document.querySelectorAll(MESSAGE_SELECTORS.join(","))]
        .filter(isVisible)
        .slice(-100)
        .map(candidateMessage)
        .filter(Boolean);
    }
    return result;
  }

  function candidateInbox() {
    if (pageType() !== "沟通列表") return null;
    const conversations = [];
    const seen = new Set();
    let activeConversation = null;
    for (const element of document.querySelectorAll(CONVERSATION_SELECTORS.join(","))) {
      const value = conversationFact(element);
      if (!value || seen.has(value.conversationId)) continue;
      seen.add(value.conversationId);
      conversations.push(value);
      if (
        element.matches(".active,[aria-selected='true']")
        || element.classList.contains("selected")
      ) {
        activeConversation = conversationFact(element, true);
      }
      if (conversations.length >= 200) break;
    }
    return { conversations, activeConversation };
  }

  globalThis.CareerCompanionAdapters.register({
    id: "boss_jobs",
    displayName: "BOSS直聘",
    allowActions: true,

    supports(locationValue) {
      return locationValue.hostname === "www.zhipin.com";
    },

    match({ location: locationValue }) {
      if (locationValue.hostname !== "www.zhipin.com") return 0;
      const path = locationValue.pathname.toLowerCase();
      if (
        path === "/web/boss"
        || path.startsWith("/web/boss/")
        || path.includes("/boss/verify")
        || path.includes("/verify")
        || path.includes("/login")
      ) return 0;
      if (
        path.startsWith("/web/geek/")
        || path.includes("/job_detail/")
        || path.includes("/gongsi/")
        || path.includes("/companys/")
        || path.includes("/company/")
      ) return 80;
      return 10;
    },

    snapshot() {
      return {
        platformId: this.id,
        platformName: this.displayName,
        pageType: pageType(),
        pageUrl: `${location.origin}${location.pathname}`,
        unreadCount: unreadCount(),
        searchContext: searchContext(),
        jobs: jobCards(),
        jobDetail: jobDetail(),
        companyDetail: companyDetail(),
        candidateInbox: candidateInbox(),
      };
    },
  });
})();
