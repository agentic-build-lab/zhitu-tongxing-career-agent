import {
  BookOpenCheck,
  Building2,
  Cable,
  CircleGauge,
  Files,
  FileUser,
  GraduationCap,
  MessagesSquare,
  Send,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import type { ComponentType } from "react";
import type { PageId } from "./types";

interface SidebarProps {
  active: PageId;
  pendingReplies: number;
  onNavigate: (page: PageId) => void;
}

const groups: Array<{ label: string; items: Array<{ id: PageId; label: string; icon: ComponentType<{ size?: number }> }> }> = [
  { label: "工作台", items: [
    { id: "dashboard", label: "今日工作台", icon: CircleGauge },
    { id: "strategy", label: "求职策略", icon: SlidersHorizontal },
    { id: "opportunities", label: "岗位与企业", icon: Building2 },
    { id: "pipeline", label: "投递进度", icon: Send },
  ] },
  { label: "求职资产", items: [
    { id: "evidence", label: "资料与证据", icon: Files },
    { id: "requirements", label: "企业要求情报", icon: BookOpenCheck },
    { id: "resumes", label: "简历工作室", icon: FileUser },
    { id: "communications", label: "HR 沟通中心", icon: MessagesSquare },
  ] },
  { label: "准备与执行", items: [
    { id: "interview", label: "面试与学习", icon: GraduationCap },
    { id: "platforms", label: "平台连接中心", icon: Cable },
  ] },
];

export function Sidebar({ active, pendingReplies, onNavigate }: SidebarProps) {
  return <aside className="sidebar">
    <div className="brand">
      <img className="brand-mark" src="/brand/zhitu-tongxing-app-icon.png" alt="" />
      <div><strong>职途同行</strong><small>好机会 · 更合适</small></div>
    </div>
    <div className="product-card">
      <span><Sparkles size={18} /></span>
      <div><small>当前产品</small><strong>AI 求职全流程助手</strong></div>
    </div>
    <nav>
      {groups.map((group) => <section className="nav-group" key={group.label}>
        <p>{group.label}</p>
        {group.items.map((item) => {
          const Icon = item.icon;
          return <button key={item.id} className={active === item.id ? "active" : ""} onClick={() => onNavigate(item.id)}>
            <Icon size={18} /><span>{item.label}</span>
            {item.id === "communications" && pendingReplies > 0 && <em>{pendingReplies}</em>}
          </button>;
        })}
      </section>)}
    </nav>
    <div className="sidebar-footer">
      <div className="candidate-avatar">我</div>
      <div><strong>我的求职工作区</strong><small>姓名默认隐藏</small></div>
      <span className="online-dot" />
    </div>
  </aside>;
}
