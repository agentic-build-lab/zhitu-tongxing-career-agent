import { useEffect, useMemo, useState } from "react";

import {
  cancelCandidateFollowUpPlan,
  createCandidateFollowUpPlan,
  loadCandidateFollowUpWorkspace,
  type CandidateFollowUpWorkspace,
} from "../candidate_communication_api";


function distinctLines(value: string) {
  return Array.from(new Set(
    value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean),
  ));
}

export function CandidateFollowUpPlanner() {
  const [workspace, setWorkspace] = useState<CandidateFollowUpWorkspace | null>(null);
  const [selectedConversation, setSelectedConversation] = useState("");
  const [messageText, setMessageText] = useState("");
  const [newSignalSummary, setNewSignalSummary] = useState("");
  const [evidenceRefs, setEvidenceRefs] = useState("");
  const [notBeforeAt, setNotBeforeAt] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    void loadCandidateFollowUpWorkspace()
      .then(setWorkspace)
      .catch((caught) => setError(
        caught instanceof Error ? caught.message : "主动跟进工作区加载失败",
      ));
  }, []);

  const eligible = useMemo(() => (
    workspace?.conversations.filter((item) => (
      item.nextActionType === "follow_up_1" || item.nextActionType === "follow_up_2"
    )) ?? []
  ), [workspace]);
  const selected = eligible.find((item) => item.conversationId === selectedConversation)
    ?? eligible[0]
    ?? null;

  async function createPlan() {
    if (!selected) return;
    setBusy("create");
    setError("");
    try {
      const next = await createCandidateFollowUpPlan({
        conversationId: selected.conversationId,
        opportunityId: selected.opportunityId,
        sequenceNumber: selected.nextActionType === "follow_up_1" ? 1 : 2,
        messageText: messageText.trim(),
        newSignalSummary: newSignalSummary.trim(),
        evidenceRefs: distinctLines(evidenceRefs),
        notBeforeAt: notBeforeAt ? new Date(notBeforeAt).toISOString() : undefined,
      });
      setWorkspace(next);
      setMessageText("");
      setNewSignalSummary("");
      setEvidenceRefs("");
      setNotBeforeAt("");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "本地跟进计划保存失败");
    } finally {
      setBusy("");
    }
  }

  async function cancelPlan(followUpId: string) {
    setBusy(followUpId);
    setError("");
    try {
      setWorkspace(await cancelCandidateFollowUpPlan(followUpId));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "本地跟进计划取消失败");
    } finally {
      setBusy("");
    }
  }

  return (
    <section className="candidate-follow-up-planner" aria-labelledby="follow-up-planner-title">
      <header>
        <div>
          <h3 id="follow-up-planner-title">无回复主动跟进</h3>
          <p>首聊、第一次跟进、第二次跟进和招聘者回复各自使用独立动作语义；招聘者一旦回复，主动序列立即停止。</p>
        </div>
        <span>仅本地规划 · 不入队 · 不占额度 · 不发送</span>
      </header>

      {error && <p className="candidate-follow-up-error" role="alert">{error}</p>}

      {workspace && (
        <div className="candidate-follow-up-status-grid">
          {workspace.conversations.map((item) => (
            <article key={item.conversationId}>
              <strong>{item.companyName} · {item.jobTitle}</strong>
              <span>{item.recruiterName || "招聘者待核对"}</span>
              <small>{item.reason}</small>
              <code>{item.nextActionType || item.state}</code>
            </article>
          ))}
          {workspace.conversations.length === 0 && <p>尚无已同步的真实候选人会话。</p>}
        </div>
      )}

      {eligible.length > 0 && (
        <form onSubmit={(event) => { event.preventDefault(); void createPlan(); }}>
          <label>
            <span>精确会话与下一动作</span>
            <select
              value={selected?.conversationId ?? ""}
              onChange={(event) => setSelectedConversation(event.target.value)}
            >
              {eligible.map((item) => (
                <option key={item.conversationId} value={item.conversationId}>
                  {item.companyName} · {item.jobTitle} · {item.nextActionType}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span>最早可处理时间（可选）</span>
            <input
              type="datetime-local"
              value={notBeforeAt}
              onChange={(event) => setNotBeforeAt(event.target.value)}
            />
          </label>
          <label className="wide">
            <span>新增信号说明</span>
            <textarea
              required
              value={newSignalSummary}
              onChange={(event) => setNewSignalSummary(event.target.value)}
              placeholder="说明这次新增了什么可复核演示、测试、证据或岗位相关进展"
            />
          </label>
          <label className="wide">
            <span>新增证据引用（每行一个）</span>
            <textarea
              required
              value={evidenceRefs}
              onChange={(event) => setEvidenceRefs(event.target.value)}
              placeholder="本地源码/测试/报告路径，或可核验来源标识"
            />
          </label>
          <label className="wide">
            <span>本次跟进草稿</span>
            <textarea
              required
              value={messageText}
              onChange={(event) => setMessageText(event.target.value)}
              placeholder="不能复制任何既有候选人消息，也不能把待核验事实写成已完成成果"
            />
          </label>
          <button type="submit" disabled={Boolean(busy)}>
            {busy === "create" ? "保存中…" : "保存独立本地跟进计划"}
          </button>
        </form>
      )}

      {workspace && workspace.plans.length > 0 && (
        <div className="candidate-follow-up-plan-list">
          {workspace.plans.map((item) => (
            <article key={item.followUpId} className={item.status}>
              <header>
                <strong>{item.actionType}</strong>
                <span>{item.status === "local_draft" ? "本地草稿" : "已取消"}</span>
              </header>
              <p>{item.messageText}</p>
              <small>新增信号：{item.newSignalSummary}</small>
              <small>证据：{item.evidenceRefs.join("；")}</small>
              {item.status === "local_draft" && (
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => void cancelPlan(item.followUpId)}
                >
                  {busy === item.followUpId ? "取消中…" : "取消本地计划"}
                </button>
              )}
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
