import { MapPinned, Route, ShieldCheck, XCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { CandidatePrivateLocationPrecision } from "../api";

export interface CandidatePrivateLocationInput {
  precision: CandidatePrivateLocationPrecision;
  privateText: string;
}

export function CandidatePrivateLocationDrawer({
  mode,
  precision,
  providerName,
  busy,
  onClose,
  onConfirm,
}: {
  mode: "save" | "one_time";
  precision: CandidatePrivateLocationPrecision;
  providerName: string;
  busy: boolean;
  onClose: () => void;
  onConfirm: (value: CandidatePrivateLocationInput) => Promise<void>;
}) {
  const dialogRef = useRef<HTMLElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const busyRef = useRef(busy);
  const [privateText, setPrivateText] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState("");
  const isOneTime = mode === "one_time";
  const privateLabel = precision === "station"
    ? "地铁站名称"
    : precision === "landmark"
      ? "地标名称"
      : "详细地址";

  useEffect(() => {
    busyRef.current = busy;
  }, [busy]);

  useEffect(() => {
    const previouslyFocused = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
    const previousBodyOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    inputRef.current?.focus();
    const dialog = dialogRef.current;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busyRef.current) {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== "Tab" || !dialog) return;
      const focusable = Array.from(dialog.querySelectorAll<HTMLElement>(
        'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])',
      )).filter((element) => element.offsetParent !== null);
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      document.body.style.overflow = previousBodyOverflow;
      previouslyFocused?.focus();
    };
  }, [onClose]);

  const submit = async () => {
    if (busy) return;
    const value = privateText.trim();
    if (!value) {
      setError(`请填写${privateLabel}。`);
      inputRef.current?.focus();
      return;
    }
    if (!confirmed) {
      setError("请先确认本次私密位置的用途和保存边界。");
      return;
    }
    setError("");
    try {
      await onConfirm({ precision, privateText: value });
      setPrivateText("");
      setConfirmed(false);
    } catch {
      // Never interpolate the private value or an upstream error into UI/logs.
      // Keeping the in-memory field intact lets the user retry without persisting it.
      setError("本次私密位置操作未完成。请检查授权或连接后重试。");
    }
  };

  return <div className="private-location-backdrop" onMouseDown={(event) => {
    if (event.target === event.currentTarget && !busy) onClose();
  }}>
    <section
      ref={dialogRef}
      className="private-location-drawer"
      role="dialog"
      aria-modal="true"
      aria-labelledby="private-location-title"
    >
      <header>
        <div className="private-location-icon">{isOneTime ? <Route size={22} /> : <MapPinned size={22} />}</div>
        <div><span>私密位置</span><h2 id="private-location-title">{isOneTime ? "一次性路线起点" : "保存私密位置"}</h2><p>{isOneTime ? "本次值不长期保存，也不会写入位置档案。" : "公开位置档案只记录“已有私密值”，不会回显内容。"}</p></div>
        <button className="drawer-close" aria-label="关闭私密位置抽屉" disabled={busy} onClick={onClose}><XCircle size={20} /></button>
      </header>
      <div className="private-location-body">
        <section className="private-boundary-card">
          <ShieldCheck size={18} />
          <div><strong>{isOneTime ? "仅用于这一次路线请求" : "仅保存在本机私密位置表"}</strong><p>{isOneTime
            ? `只会在本人确认后发送给 ${providerName || "选定的路线提供方"}；不落库、不回显、不进入普通请求日志或 AI 上下文。`
            : "不进入通用 workspace、偏好 AI 补丁、简历、HR 消息或普通日志；系统不会通过公开 GET 回读原文。"}</p></div>
        </section>
        <label className="private-location-field">
          <span>{privateLabel}</span>
          <input
            ref={inputRef}
            data-sensitive-location-input="true"
            autoComplete="off"
            spellCheck={false}
            maxLength={500}
            value={privateText}
            onChange={(event) => {
              setPrivateText(event.target.value);
              setError("");
            }}
            placeholder={precision === "station" ? "例如：某地铁站（不会显示在公开档案）" : "仅在本抽屉填写，不会显示在策略页"}
          />
        </label>
        <label className="private-location-confirm">
          <input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
          <span>我已核对提供方、精度与用途，并明确授权本次操作。</span>
        </label>
        {error && <p className="private-location-error" role="alert">{error}</p>}
      </div>
      <footer>
        <button className="secondary" disabled={busy} onClick={onClose}>取消</button>
        <button className="primary" disabled={busy || !confirmed || !privateText.trim()} onClick={() => void submit()}>{busy ? "正在处理…" : isOneTime ? "仅本次发送并计算" : "保存到本机私密位置"}</button>
      </footer>
    </section>
  </div>;
}
