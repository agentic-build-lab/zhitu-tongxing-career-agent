import { ClipboardPaste, FileSearch, ShieldCheck } from "lucide-react";
import { FormEvent, useState } from "react";

import { importPassiveJob } from "../passive_job_intake_api";
import type {
  PassiveJobImportRequest,
  PassiveJobImportResult,
  PassiveJobOrigin,
} from "../passive_job_intake_api";
import "./passive_job_intake_panel.css";


const EMPTY_REQUEST: PassiveJobImportRequest = {
  originKind: "user_pasted_jd",
  companyName: "",
  jobTitle: "",
  city: "",
  salaryText: "",
  employmentType: "",
  sourceUrl: "",
  sourceTitle: "",
  jdText: "",
};

export function PassiveJobIntakePanel({
  notify,
}: {
  notify?: (message: string, tone?: "success" | "error" | "info") => void;
}) {
  const [request, setRequest] = useState<PassiveJobImportRequest>(EMPTY_REQUEST);
  const [result, setResult] = useState<PassiveJobImportResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const update = <K extends keyof PassiveJobImportRequest>(
    key: K,
    value: PassiveJobImportRequest[K],
  ) => setRequest((current) => ({ ...current, [key]: value }));

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      const next = await importPassiveJob(request);
      setResult(next);
      notify?.("岗位证据已在本地导入；没有访问或刷新 BOSS", "success");
    } catch (value) {
      notify?.(value instanceof Error ? value.message : "岗位证据导入失败", "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="passive-job-intake" aria-labelledby="passive-job-intake-title">
      <header>
        <FileSearch size={20} />
        <div>
          <strong id="passive-job-intake-title">被动岗位证据入口</strong>
          <p>粘贴链接、截图识别文本或岗位说明；链接只保存为证据，不会被服务端打开。</p>
        </div>
        <button type="button" onClick={() => setExpanded((value) => !value)}>
          <ClipboardPaste size={16} />{expanded ? "收起导入" : "导入岗位证据"}
        </button>
      </header>

      {expanded && (
        <form onSubmit={(event) => void submit(event)}>
          <label>
            证据来源
            <select
              value={request.originKind}
              onChange={(event) => update("originKind", event.target.value as PassiveJobOrigin)}
            >
              <option value="user_pasted_jd">粘贴的岗位说明</option>
              <option value="screenshot_ocr">截图 OCR 文本</option>
              <option value="public_url">公开岗位链接（仅保存）</option>
            </select>
          </label>
          <label>公司名称<input required maxLength={200} value={request.companyName} onChange={(event) => update("companyName", event.target.value)} /></label>
          <label>岗位名称<input required maxLength={200} value={request.jobTitle} onChange={(event) => update("jobTitle", event.target.value)} /></label>
          <label>城市<input maxLength={120} value={request.city} onChange={(event) => update("city", event.target.value)} /></label>
          <label>薪资<input maxLength={120} value={request.salaryText} onChange={(event) => update("salaryText", event.target.value)} /></label>
          <label className="is-wide">来源链接（可选；公开链接模式必填）<input type="url" maxLength={2048} value={request.sourceUrl} onChange={(event) => update("sourceUrl", event.target.value)} placeholder="只保存，不发起请求" /></label>
          <label className="is-wide">来源标题<input maxLength={300} value={request.sourceTitle} onChange={(event) => update("sourceTitle", event.target.value)} /></label>
          <label className="is-wide">岗位说明 / 截图识别文本（至少 80 字）<textarea required minLength={80} maxLength={100000} rows={8} value={request.jdText} onChange={(event) => update("jdText", event.target.value)} /></label>
          <div className="passive-job-submit">
            <ShieldCheck size={18} />
            <span>仅写入本地数据库；不访问 BOSS、不投递、不发消息。</span>
            <button type="submit" disabled={busy}>{busy ? "正在本地导入…" : "确认本地导入"}</button>
          </div>
        </form>
      )}

      {result && (
        <div className="passive-pipeline-result" aria-live="polite">
          <strong>{result.pipeline.companyName} · {result.pipeline.jobTitle}</strong>
          <small>{result.pipeline.opportunityId} · {result.pipeline.dataQualityState}</small>
          <ol>{result.pipeline.stages.map((stage) => (
            <li key={stage.key} data-state={stage.state}>
              <span>{stage.label}</span><b>{stage.count}</b><small>{stage.nextAction}</small>
            </li>
          ))}</ol>
          <p>外部写入：否 · 网络访问：否 · BOSS 导航：否</p>
        </div>
      )}
    </section>
  );
}
