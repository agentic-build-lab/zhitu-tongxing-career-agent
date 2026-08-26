import {
  CheckCircle2,
  CircleAlert,
  Download,
  FileUp,
  LockKeyhole,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  applyCandidateApplicationProfileImport,
  importCandidateApplicationProfile,
  loadCandidateApplicationProfileWorkspace,
  writeOpenJobAutofillProfileExport,
} from "../candidate_application_profile_api";
import type { CandidateApplicationProfileWorkspace } from "../candidate_application_profile_api";
import "./candidate_application_profile_center.css";

export interface CandidateApplicationProfileCenterProps {
  live: boolean;
  notify?: (message: string, tone?: "success" | "error" | "info") => void;
}

function timeLabel(value: string) {
  if (!value) return "尚未确认导入";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString("zh-CN");
}

export function CandidateApplicationProfileCenter({
  live,
  notify,
}: CandidateApplicationProfileCenterProps) {
  const [workspace, setWorkspace] = useState<CandidateApplicationProfileWorkspace | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [exportPath, setExportPath] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async (signal?: AbortSignal) => {
    if (!live) return;
    setBusy("load");
    setError("");
    try {
      setWorkspace(await loadCandidateApplicationProfileWorkspace(signal));
    } catch (value) {
      if (signal?.aborted) return;
      const message = value instanceof Error ? value.message : "网申资料读取失败";
      setError(message);
      notify?.(message, "error");
    } finally {
      if (!signal?.aborted) setBusy("");
    }
  }, [live, notify]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const importFile = async (file: File) => {
    setBusy("import");
    setError("");
    try {
      setWorkspace(await importCandidateApplicationProfile(file));
      notify?.("资料已提取为待确认草稿，没有直接覆盖现有资料。", "success");
    } catch (value) {
      const message = value instanceof Error ? value.message : "网申资料导入失败";
      setError(message);
      notify?.(message, "error");
    } finally {
      setBusy("");
      if (inputRef.current) inputRef.current.value = "";
    }
  };

  const applyImport = async () => {
    if (!workspace?.pendingImport) return;
    setBusy("apply");
    setError("");
    try {
      setWorkspace(await applyCandidateApplicationProfileImport(workspace.pendingImport.draftId));
      notify?.("网申资料已保存到本机资料库。", "success");
    } catch (value) {
      const message = value instanceof Error ? value.message : "网申资料确认失败";
      setError(message);
      notify?.(message, "error");
    } finally {
      setBusy("");
    }
  };

  const exportOpenSourceProfile = async () => {
    setBusy("export-open-source");
    try {
      const result = await writeOpenJobAutofillProfileExport();
      setExportPath(result.localPath);
      notify?.("网申助手资料已生成到 D 盘。", "success");
    } catch (value) {
      const message = value instanceof Error ? value.message : "网申助手资料导出失败";
      setError(message);
      notify?.(message, "error");
    } finally {
      setBusy("");
    }
  };

  if (!live) {
    return <section className="candidate-application-profile-empty">演示模式不构造个人网申资料。</section>;
  }

  return <section className="candidate-application-profile" aria-labelledby="candidate-application-profile-title">
    <header className="candidate-application-profile-header">
      <div>
        <span>本机网申资料库</span>
        <h2 id="candidate-application-profile-title">上传一次，复用常见网申字段</h2>
        <p>不要求固定简历模板：可从文字版 PDF、Word、文本或兼容 JSON 中提取资料；先生成草稿、本人确认后保存。</p>
      </div>
      <div className="candidate-application-profile-actions">
        <input ref={inputRef} type="file" accept=".pdf,.docx,.txt,.md,.json" hidden onChange={(event) => { const file = event.target.files?.[0]; if (file) void importFile(file); }} />
        <button type="button" disabled={Boolean(busy)} onClick={() => inputRef.current?.click()}><FileUp size={16} />{busy === "import" ? "正在提取…" : "导入简历或资料"}</button>
        <button type="button" disabled={Boolean(busy) || !workspace} onClick={() => void exportOpenSourceProfile()}><Download size={16} />{busy === "export-open-source" ? "正在生成…" : "生成网申助手资料"}</button>
        <button type="button" aria-label="刷新网申资料" disabled={Boolean(busy)} onClick={() => void load()}><RefreshCw size={16} className={busy === "load" ? "is-spinning" : ""} /></button>
      </div>
    </header>

    <div className="candidate-application-profile-policy">
      <ShieldCheck size={20} />
      <div><strong>资料值只保存在 D 盘本机库</strong><p>页面不展示姓名或其他具体值。本地解析会自动识别常见字段，但不会假装百分之百正确；扫描版 PDF、复杂表格和声明类问题必须复核。</p></div>
    </div>

    <details className="candidate-application-helper-guide">
      <summary>第一次使用：安装求职者系统网申助手</summary>
      <ol>
        <li>在 Chrome 或 Edge 的扩展管理页开启“开发者模式”，选择“加载已解压的扩展程序”。</li>
        <li>选择 <code>D:\ChatGPT\求职者系统\apps\openjobautofill_controlled</code>。这是求职者系统自己的长表网申助手，字段兼容内核已经过开源审计。</li>
        <li>先在本页确认并生成网申助手资料，再把 <code>网申助手资料.json</code> 导入扩展；打开企业官网或招聘系统的网申页后，由本人点击扫描和预填。</li>
      </ol>
      <p>网申助手明确阻止 BOSS 与智联，也不会点击下一步或最终提交；日常使用只需安装这一套助手。</p>
    </details>

    {exportPath && <div className="candidate-application-export-path" role="status"><CheckCircle2 size={18} /><div><strong>助手资料已生成</strong><code>{exportPath}</code><p>在扩展中选择这个文件导入；文件始终保留在 D 盘。</p></div></div>}

    {error && <div className="candidate-application-profile-error" role="alert"><CircleAlert size={18} />{error}</div>}
    {busy === "load" && !workspace && <div className="candidate-application-profile-empty">正在读取本机网申资料…</div>}

    {workspace && <>
      <div className="candidate-application-profile-summary">
        <div><small>资料完整度</small><strong>{workspace.completionPercent}%</strong></div>
        <div><small>已就绪字段</small><strong>{workspace.readyFieldCount}</strong></div>
        <div><small>资料板块</small><strong>{workspace.sectionCount}</strong></div>
        <div><small>简历附件</small><strong>{workspace.attachmentCount}</strong></div>
      </div>

      {workspace.pendingImport && <article className="candidate-application-import-review">
        <header><div><strong>待确认导入</strong><p>{workspace.pendingImport.sourceFilename} · {timeLabel(workspace.pendingImport.createdAt)}</p></div><span>{workspace.pendingImport.detectedLabels.length} 个字段</span></header>
        <div className="candidate-application-import-method"><span>无需固定模板</span><span>本地文字与规则识别</span><span>本人确认后保存</span></div>
        <p>提取结果尚未覆盖本机资料。确认后只补充空缺的候选人事实，并把完整网申字段目录保存到本地；已有内容不会被静默覆盖。</p>
        {workspace.pendingImport.warnings.length ? workspace.pendingImport.warnings.map((warning) => <small key={warning}>{warning}</small>) : <small>未发现阻断性警告；仍建议展开字段名称快速核对。</small>}
        <details><summary>查看识别到的字段名称</summary><div>{workspace.pendingImport.detectedLabels.map((label) => <span key={label}>{label}</span>)}</div></details>
        <button type="button" disabled={Boolean(busy)} onClick={() => void applyImport()}><CheckCircle2 size={16} />{busy === "apply" ? "正在保存…" : "确认并保存到本机"}</button>
      </article>}

      <div className="candidate-application-profile-grid">
        <section className="candidate-application-missing">
          <header><strong>仍需补充</strong><span>{workspace.missingRequired.length}</span></header>
          {workspace.missingRequired.length ? <div>{workspace.missingRequired.map((item) => <span key={item.key}>{item.label}</span>)}</div> : <p><CheckCircle2 size={16} />常见网申核心资料已齐全。</p>}
        </section>
        <section className="candidate-application-sections">
          <header><strong>已提取的资料板块</strong><small>默认折叠，避免页面过长</small></header>
          {workspace.sections.map((section) => <details key={section.key}>
            <summary><span>{section.label}<small>{section.itemCount} 组 · {section.fieldCount} 个字段</small></span><b>{section.fieldCount}</b></summary>
            <div>{section.fields.map((field, index) => <span key={`${field.label}-${field.itemIndex}-${index}`}><em>{field.label}</em><small>{field.sensitive && <LockKeyhole size={12} />}{field.valuePreview}</small></span>)}</div>
          </details>)}
        </section>
      </div>
      <p className="candidate-application-profile-footnote"><LockKeyhole size={14} />版本 {workspace.version || "未确认"} · 外部写入关闭 · 最终提交关闭 · 工作台不包含具体资料值</p>
    </>}
  </section>;
}
