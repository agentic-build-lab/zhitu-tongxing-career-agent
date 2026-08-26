const PAGE_SNAPSHOT_TYPE = "career_companion.page_snapshot";
const PREFLIGHT_RESULT_TYPE = "career_companion.preflight_result";
const ACTION_ACK_TYPE = "career_companion.action_ack";
const POLL_ACTIONS_TYPE = "career_companion.poll_actions";
const NATIVE_HOST_NAME = "com.ai_career_agent.browser_companion";
const MAX_RECENT_EVENTS = 12;
const MAX_JOBS_PER_SEARCH = 300;
const MAX_SEARCH_SESSIONS = 12;

function cleanText(value, maximumLength = 240) {
  return typeof value === "string" ? value.trim().slice(0, maximumLength) : "";
}

function cleanJobDetail(value) {
  if (!value || typeof value !== "object") return null;
  const recruiterActivityText = cleanText(value.recruiterActivityText, 80);
  const detail = {
    title: cleanText(value.title),
    company: cleanText(value.company),
    city: cleanText(value.city, 80),
    salary: cleanText(value.salary, 80),
    employmentType: cleanText(value.employmentType, 80),
    recruiterName: cleanText(value.recruiterName, 200),
    recruiterActivityText,
    recruiterActivityObservedAt: recruiterActivityText
      ? cleanText(value.recruiterActivityObservedAt, 40)
      : "",
    companyUrl: cleanCompanyUrl(value.companyUrl),
    detailUrl: cleanBossUrl(value.detailUrl),
    jdText: cleanText(value.jdText, 12000),
  };
  return detail.title || detail.jdText ? detail : null;
}

function cleanCompanyDetail(value) {
  if (!value || typeof value !== "object") return null;
  const detail = {
    name: cleanText(value.name),
    overview: cleanText(value.overview, 5000),
    companyUrl: cleanCompanyUrl(value.companyUrl),
  };
  return detail.name || detail.overview ? detail : null;
}

function cleanCount(value, maximumValue) {
  const parsed = Number.parseInt(value, 10);
  if (!Number.isFinite(parsed)) return 0;
  return Math.max(0, Math.min(parsed, maximumValue));
}

function cleanBossUrl(value) {
  try {
    const parsed = new URL(value);
    if (parsed.protocol !== "https:" || parsed.hostname !== "www.zhipin.com") return "";
    return `${parsed.origin}${parsed.pathname}`;
  } catch {
    return "";
  }
}

function cleanCompanyUrl(value) {
  const canonical = cleanBossUrl(value);
  if (!canonical) return "";
  const path = new URL(canonical).pathname.toLowerCase();
  return ["/gongsi/", "/companys/", "/company/"].some((prefix) => path.includes(prefix))
    ? canonical
    : "";
}

function cleanSearchContext(value) {
  if (!value || typeof value !== "object") return null;
  return {
    query: cleanText(value.query, 120),
    city: cleanText(value.city, 20).replace(/\D/g, ""),
    industry: cleanText(value.industry, 80).replace(/[^\d,]/g, ""),
    position: cleanText(value.position, 80).replace(/[^\d,]/g, ""),
  };
}

function cleanStableId(value, maximumLength = 500) {
  const normalized = cleanText(value, maximumLength);
  return /^[A-Za-z0-9_:/.-]{3,500}$/.test(normalized) ? normalized : "";
}

function cleanCandidateMessage(value) {
  if (!value || typeof value !== "object") return null;
  const text = cleanText(value.text, 2000).replace(/\s+/g, " ").trim();
  if (!text) return null;
  const direction = cleanText(value.direction, 20).toLocaleLowerCase();
  return {
    direction: ["candidate", "recruiter", "unknown"].includes(direction)
      ? direction
      : "unknown",
    text,
    timeText: cleanText(value.timeText, 80),
    externalMessageId: cleanStableId(value.externalMessageId),
    messageFingerprint: /^[A-Fa-f0-9]{64}$/.test(value.messageFingerprint ?? "")
      ? value.messageFingerprint.toLocaleLowerCase()
      : "",
  };
}

function cleanCandidateConversation(value, includeMessages = false) {
  if (!value || typeof value !== "object") return null;
  const conversationId = cleanStableId(value.conversationId);
  if (!conversationId) return null;
  const result = {
    conversationId,
    recruiterName: cleanText(value.recruiterName, 200),
    companyName: cleanText(value.companyName, 200),
    jobTitle: cleanText(value.jobTitle, 200),
    unreadCount: cleanCount(value.unreadCount, 999),
    lastMessage: cleanCandidateMessage(value.lastMessage),
  };
  if (includeMessages) {
    result.messages = Array.isArray(value.messages)
      ? value.messages.slice(-100).map(cleanCandidateMessage).filter(Boolean)
      : [];
  }
  return result;
}

function cleanCandidateInbox(value) {
  if (!value || typeof value !== "object") return null;
  return {
    conversations: Array.isArray(value.conversations)
      ? value.conversations
        .slice(0, 200)
        .map((item) => cleanCandidateConversation(item))
        .filter(Boolean)
      : [],
    activeConversation: cleanCandidateConversation(value.activeConversation, true),
  };
}

function sanitizeSnapshot(payload) {
  if (!payload || payload.platformId !== "boss_jobs") return null;
  return {
    platformId: "boss_jobs",
    platformName: "BOSS直聘",
    pageType: cleanText(payload.pageType, 40),
    pageUrl: cleanBossUrl(payload.pageUrl),
    unreadCount: cleanCount(payload.unreadCount, 999),
    searchContext: cleanSearchContext(payload.searchContext),
    jobs: Array.isArray(payload.jobs)
      ? payload.jobs.slice(0, 100).map((job) => {
        const recruiterActivityText = cleanText(job?.recruiterActivityText, 80);
        return {
          title: cleanText(job?.title),
          company: cleanText(job?.company),
          city: cleanText(job?.city, 80),
          salary: cleanText(job?.salary, 80),
          employmentType: cleanText(job?.employmentType, 80),
          recruiterName: cleanText(job?.recruiterName, 200),
          recruiterActivityText,
          recruiterActivityObservedAt: recruiterActivityText
            ? cleanText(job?.recruiterActivityObservedAt, 40)
            : "",
          companyUrl: cleanCompanyUrl(job?.companyUrl),
          detailUrl: cleanBossUrl(job?.detailUrl),
        };
      })
      : [],
    jobDetail: cleanJobDetail(payload.jobDetail),
    companyDetail: cleanCompanyDetail(payload.companyDetail),
    candidateInbox: cleanCandidateInbox(payload.candidateInbox),
    observedAt: cleanText(payload.observedAt, 40),
  };
}

function searchSessionKey(snapshot) {
  if (!snapshot || snapshot.pageType !== "岗位列表" || !snapshot.searchContext) return "";
  const context = snapshot.searchContext;
  return [
    snapshot.platformId,
    snapshot.pageUrl,
    context.query.toLocaleLowerCase(),
    context.city,
    context.industry,
    context.position,
  ].join("|");
}

function jobKey(job) {
  return job.detailUrl || [job.company, job.title, job.city].join("|").toLocaleLowerCase();
}

function mergeJobs(existingJobs, currentJobs) {
  const merged = new Map();
  for (const job of [...existingJobs, ...currentJobs]) {
    const key = jobKey(job);
    if (!key) continue;
    const previous = merged.get(key) ?? {};
    const recruiterActivityText = job.recruiterActivityText
      || previous.recruiterActivityText
      || "";
    merged.set(key, {
      ...previous,
      ...job,
      companyUrl: job.companyUrl || previous.companyUrl || "",
      recruiterName: job.recruiterName || previous.recruiterName || "",
      recruiterActivityText,
      recruiterActivityObservedAt: job.recruiterActivityText
        ? job.recruiterActivityObservedAt
          || previous.recruiterActivityObservedAt
          || ""
        : previous.recruiterActivityObservedAt || "",
    });
    if (merged.size >= MAX_JOBS_PER_SEARCH) break;
  }
  return [...merged.values()];
}

function accumulateSnapshot(snapshot, storedSessions) {
  const sessionKey = searchSessionKey(snapshot);
  if (!sessionKey) return { snapshot, sessions: storedSessions ?? {} };
  const sessions = { ...(storedSessions ?? {}) };
  const previous = sessions[sessionKey] ?? { jobs: [] };
  const accumulated = {
    ...snapshot,
    jobs: mergeJobs(Array.isArray(previous.jobs) ? previous.jobs : [], snapshot.jobs),
    searchSessionKey: sessionKey,
  };
  sessions[sessionKey] = {
    jobs: accumulated.jobs,
    updatedAt: snapshot.observedAt || new Date().toISOString(),
  };
  const ordered = Object.entries(sessions).sort(
    (left, right) => String(right[1]?.updatedAt ?? "").localeCompare(String(left[1]?.updatedAt ?? "")),
  );
  return {
    snapshot: accumulated,
    sessions: Object.fromEntries(ordered.slice(0, MAX_SEARCH_SESSIONS)),
  };
}

function sanitizePreflight(payload) {
  if (!payload || payload.platformId !== "boss_jobs") return null;
  return {
    actionId: cleanText(payload.actionId, 80),
    actionType: cleanText(payload.actionType, 40),
    dispatchToken: cleanText(payload.dispatchToken, 128),
    mode: cleanText(payload.mode, 20),
    platformId: "boss_jobs",
    expectedRecipient: cleanText(payload.expectedRecipient, 120),
    observedRecipient: cleanText(payload.observedRecipient, 120),
    messageLength: cleanCount(payload.messageLength, 500),
    inputCount: cleanCount(payload.inputCount, 20),
    sendButtonCount: cleanCount(payload.sendButtonCount, 20),
    ready: payload.ready === true,
    reasons: Array.isArray(payload.reasons)
      ? payload.reasons.slice(0, 12).map((value) => cleanText(value, 160))
      : [],
    domMutationPerformed: payload.domMutationPerformed === true,
    checkedAt: cleanText(payload.checkedAt, 40),
  };
}

function sanitizeActionBinding(payload) {
  if (!payload || payload.platformId !== "boss_jobs") return null;
  const binding = {
    actionId: cleanText(payload.actionId, 80),
    platformId: "boss_jobs",
    actionType: cleanText(payload.actionType, 40),
    dispatchToken: cleanText(payload.dispatchToken, 128),
    acknowledgedAt: cleanText(payload.acknowledgedAt, 40),
  };
  if (!binding.actionId || !binding.actionType) return null;
  if (!/^[A-Za-z0-9_-]{32,128}$/.test(binding.dispatchToken)) return null;
  return binding;
}

function sanitizeDispatchedActions(actions) {
  if (!Array.isArray(actions)) return [];
  return actions.filter((action) => {
    if (!action || action.mode !== "dry_run" || action.platformId !== "boss_jobs") return false;
    if (!cleanText(action.id, 80)) return false;
    if (!/^[A-Za-z0-9_-]{32,128}$/.test(cleanText(action.dispatchToken, 128))) return false;
    if (action.type === "send_message") return true;
    return action.type === "job_action" && cleanText(action.actionType, 40).length > 0;
  }).slice(0, 3);
}

async function sendNative(message) {
  try {
    const response = await chrome.runtime.sendNativeMessage(NATIVE_HOST_NAME, message);
    await chrome.storage.local.set({
      nativeBridgeState: { connected: true, checkedAt: new Date().toISOString(), error: "" },
    });
    return response ?? {};
  } catch (error) {
    await chrome.storage.local.set({
      nativeBridgeState: {
        connected: false,
        checkedAt: new Date().toISOString(),
        error: cleanText(error?.message ?? "本机宿主尚未注册", 200),
      },
    });
    return { actions: [] };
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!sender.tab || !sender.url?.startsWith("https://www.zhipin.com/")) return false;

  if (message?.type === PAGE_SNAPSHOT_TYPE) {
    const snapshot = sanitizeSnapshot(message.payload);
    if (!snapshot) return false;

    chrome.storage.local.get(
      {
        recentEvents: [],
        jobDiscoverySessions: {},
        lastSnapshotByPlatform: {},
        recentEventsByPlatform: {},
      },
      ({
        recentEvents,
        jobDiscoverySessions,
        lastSnapshotByPlatform,
        recentEventsByPlatform,
      }) => {
        const accumulated = accumulateSnapshot(snapshot, jobDiscoverySessions);
        const platformEvents = [
          accumulated.snapshot,
          ...(recentEventsByPlatform?.[snapshot.platformId] ?? []),
        ].slice(0, MAX_RECENT_EVENTS);
        const events = [accumulated.snapshot, ...recentEvents].slice(0, MAX_RECENT_EVENTS);
        chrome.storage.local.set({
          lastSnapshot: accumulated.snapshot,
          lastSnapshotByPlatform: {
            ...(lastSnapshotByPlatform ?? {}),
            [snapshot.platformId]: accumulated.snapshot,
          },
          recentEvents: events,
          recentEventsByPlatform: {
            ...(recentEventsByPlatform ?? {}),
            [snapshot.platformId]: platformEvents,
          },
          jobDiscoverySessions: accumulated.sessions,
        });
        chrome.action.setBadgeText({
          text: snapshot.unreadCount > 0 ? String(snapshot.unreadCount) : "",
        });
        chrome.action.setBadgeBackgroundColor({ color: "#ef4444" });

        void sendNative({
          type: "page_snapshot",
          payload: accumulated.snapshot,
        })
          .then((response) => {
            const actions = sanitizeDispatchedActions(response?.actions);
            sendResponse({ actions });
          })
          .catch(() => sendResponse({ actions: [] }));
      },
    );
    return true;
  }

  if (message?.type === PREFLIGHT_RESULT_TYPE) {
    const result = sanitizePreflight(message.payload);
    if (!result) return false;
    const storedResult = { ...result };
    delete storedResult.dispatchToken;
    chrome.storage.local.set({ lastPreflightResult: storedResult });
    void sendNative({ type: "preflight_result", payload: result }).then((response) => {
      sendResponse({ accepted: response?.ok === true });
    });
    return true;
  }

  if (message?.type === ACTION_ACK_TYPE) {
    const binding = sanitizeActionBinding(message.payload);
    if (!binding) return false;
    void sendNative({ type: "action_ack", payload: binding }).then((response) => {
      sendResponse({ accepted: response?.ok === true });
    });
    return true;
  }

  if (message?.type === POLL_ACTIONS_TYPE) {
    const platformId = cleanText(message.payload?.platformId, 40);
    const pageUrl = cleanBossUrl(message.payload?.pageUrl);
    if (platformId !== "boss_jobs" || !pageUrl) return false;
    void sendNative({
      type: "poll_actions",
      payload: { platformId, pageUrl },
    }).then((response) => {
      const actions = sanitizeDispatchedActions(response?.actions);
      sendResponse({ actions });
    });
    return true;
  }
  return false;
});
