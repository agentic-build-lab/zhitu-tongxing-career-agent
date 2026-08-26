(() => {
  let lastSnapshotText = "";
  let lastAdapterId = "";
  let pendingTimer = null;

  function currentAdapter() {
    return globalThis.CareerCompanionAdapters.resolve(location, document);
  }

  async function reportPreflight(action) {
    const adapterBeforeAck = currentAdapter();
    if (!adapterBeforeAck?.allowActions || adapterBeforeAck.id !== action?.platformId) return;
    const acknowledgement = await chrome.runtime.sendMessage({
      type: "career_companion.action_ack",
      payload: {
        actionId: action?.id,
        platformId: action?.platformId,
        actionType: action?.type === "job_action" ? action?.actionType : "send_message",
        dispatchToken: action?.dispatchToken,
        acknowledgedAt: new Date().toISOString(),
      },
    });
    if (acknowledgement?.accepted !== true) return;
    const adapterAfterAck = currentAdapter();
    if (!adapterAfterAck?.allowActions || adapterAfterAck.id !== action?.platformId) return;
    const result = action?.type === "job_action"
      ? globalThis.CareerCompanionJobActionPreflight.preflight(action)
      : globalThis.CareerCompanionActionPreflight.preflight(action);
    await chrome.runtime.sendMessage({
      type: "career_companion.preflight_result",
      payload: result,
    });
  }

  async function handleActions(response, expectedAdapterId) {
    const adapter = currentAdapter();
    if (!adapter?.allowActions || adapter.id !== expectedAdapterId) return;
    for (const action of response?.actions ?? []) {
      await reportPreflight(action);
    }
  }

  async function pollActions() {
    const adapter = currentAdapter();
    if (!adapter?.allowActions) return;
    try {
      const response = await chrome.runtime.sendMessage({
        type: "career_companion.poll_actions",
        payload: {
          platformId: adapter.id,
          pageUrl: `${location.origin}${location.pathname}`,
        },
      });
      await handleActions(response, adapter.id);
    } catch {
      // Local polling never reloads or sends a request to the recruitment platform.
    }
  }

  async function emitSnapshot() {
    pendingTimer = null;
    const adapter = currentAdapter();
    if (!adapter) {
      lastSnapshotText = "";
      lastAdapterId = "";
      return;
    }
    if (adapter.id !== lastAdapterId) {
      lastSnapshotText = "";
      lastAdapterId = adapter.id;
    }
    const snapshot = adapter.snapshot();
    if (!snapshot) return;
    const snapshotText = JSON.stringify(snapshot);
    if (snapshotText === lastSnapshotText) return;
    lastSnapshotText = snapshotText;
    try {
      const response = await chrome.runtime.sendMessage({
        type: "career_companion.page_snapshot",
        payload: {
          ...snapshot,
          observedAt: new Date().toISOString(),
        },
      });
      await handleActions(response, adapter.id);
    } catch {
      if (lastAdapterId === adapter.id && lastSnapshotText === snapshotText) {
        lastSnapshotText = "";
      }
      // The read-only observer continues even when the native host is unavailable.
    }
  }

  function scheduleSnapshot() {
    if (pendingTimer !== null) return;
    pendingTimer = setTimeout(() => void emitSnapshot(), 1500);
  }

  const observer = new MutationObserver(scheduleSnapshot);
  observer.observe(document.documentElement, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ["class", "aria-label"],
  });

  document.addEventListener("visibilitychange", scheduleSnapshot);
  window.addEventListener("pageshow", scheduleSnapshot);
  window.addEventListener("popstate", scheduleSnapshot);
  window.addEventListener("hashchange", scheduleSnapshot);
  void emitSnapshot();
  setInterval(scheduleSnapshot, 15_000);
  setInterval(() => void pollActions(), 30_000);
})();
