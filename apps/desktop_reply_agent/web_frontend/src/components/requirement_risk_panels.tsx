import {
  BriefcaseBusiness,
  Building2,
  ListTree,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { useMemo } from "react";
import type {
  HardConstraintItem,
  ResponsibilityThemeItem,
} from "../types";

interface ResponsibilityThemeChartProps {
  items: ResponsibilityThemeItem[];
  analyzedJobCount: number;
}

interface HardConstraintPanelProps {
  items: HardConstraintItem[];
}

const constraintCategoryLabels: Record<string, string> = {
  education: "学历",
  experience: "经验",
  work_condition: "工作条件",
};

function boundedScore(value: number) {
  return Math.max(0, Math.min(100, Math.round(value)));
}

function responsibilityFrequency(
  item: ResponsibilityThemeItem,
  analyzedJobCount: number,
) {
  if (typeof item.jobFrequencyScore === "number") {
    return boundedScore(item.jobFrequencyScore);
  }
  if (typeof item.jobCount === "number" && analyzedJobCount > 0) {
    return boundedScore(item.jobCount / analyzedJobCount * 100);
  }
  return 0;
}

function responsibilityImportance(
  item: ResponsibilityThemeItem,
  frequency: number,
) {
  return boundedScore(item.marketImportanceScore ?? frequency);
}

export function ResponsibilityThemeChart({
  items,
  analyzedJobCount,
}: ResponsibilityThemeChartProps) {
  const sorted = useMemo(
    () => [...items].sort((left, right) => {
      const leftFrequency = responsibilityFrequency(left, analyzedJobCount);
      const rightFrequency = responsibilityFrequency(right, analyzedJobCount);
      return (right.marketImportanceScore ?? rightFrequency)
        - (left.marketImportanceScore ?? leftFrequency)
        || (right.jobCount ?? 0) - (left.jobCount ?? 0)
        || right.companyCount - left.companyCount
        || left.theme.localeCompare(right.theme, "zh-CN");
    }),
    [analyzedJobCount, items],
  );
  const visible = sorted.slice(0, 8);

  return <section className="panel responsibility-theme-chart">
    <header className="requirement-insight-header">
      <span><ListTree size={18} /></span>
      <div>
        <strong>岗位职责共性主题</strong>
        <small>将相似职责归并为稳定主题，横向比较在目标岗位中的出现频率。</small>
      </div>
      <em>{items.length ? `${items.length} 个主题` : "等待数据"}</em>
    </header>
    {visible.length ? <div className="responsibility-theme-rows">
      {visible.map((item) => {
        const frequency = responsibilityFrequency(item, analyzedJobCount);
        const importance = responsibilityImportance(item, frequency);
        const evidence = item.evidence?.[0];
        return <article
          className="responsibility-theme-row"
          key={item.themeCode || item.theme}
          title={evidence || item.companies.join("、")}
        >
          <div className="responsibility-theme-label">
            <strong>{item.theme}</strong>
            <small>
              {typeof item.jobCount === "number"
                ? `${item.jobCount}/${Math.max(analyzedJobCount, item.jobCount)} 岗位`
                : "岗位数待补齐"}
              {" · "}{item.companyCount} 家公司
            </small>
          </div>
          <div className="responsibility-theme-bar">
            <i
              role="progressbar"
              aria-label={`${item.theme}岗位覆盖率`}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={frequency}
            >
              <b style={{ width: `${frequency}%` }} />
            </i>
          </div>
          <div className="responsibility-theme-values">
            <b>{frequency}%</b>
            <small>重要度 {importance}</small>
          </div>
          <div className="responsibility-theme-companies">
            <Building2 size={13} />
            <span>{item.companies.slice(0, 3).join("、") || "公司明细待补齐"}</span>
          </div>
        </article>;
      })}
    </div> : <div className="requirement-insight-empty">
      <ListTree size={22} />
      <strong>尚无可归并的岗位职责</strong>
      <small>同步完整岗位说明后，系统会自动把同类职责合并为可比较的主题。</small>
    </div>}
    {sorted.length > visible.length && <footer className="responsibility-theme-footer">
      图中展示重要度最高的 8 项，另有 {sorted.length - visible.length} 项保留在完整统计中。
    </footer>}
  </section>;
}

export function HardConstraintPanel({ items }: HardConstraintPanelProps) {
  return <section className="panel hard-constraint-panel">
    <header className="requirement-insight-header">
      <span><ShieldAlert size={18} /></span>
      <div>
        <strong>硬性约束</strong>
        <small>这些条件不参与平均分稀释，未满足时需要复核或直接排除。</small>
      </div>
      <em>{items.length ? `${items.length} 项` : "未发现"}</em>
    </header>
    {items.length ? <div className="hard-constraint-list">
      {items.slice(0, 8).map((item, index) => {
        const category = item.category || "other";
        return <article
          className={`hard-constraint-row constraint-${category}`}
          key={`${item.opportunityId || item.company}-${item.requirement}-${index}`}
        >
          <span className="hard-constraint-index">{index + 1}</span>
          <div>
            <span className="hard-constraint-meta">
              <b>{constraintCategoryLabels[category] || "其他约束"}</b>
              <small><BriefcaseBusiness size={12} />{item.company} · {item.jobTitle}</small>
            </span>
            <strong>{item.requirement}</strong>
          </div>
        </article>;
      })}
      {items.length > 8 && <p className="hard-constraint-overflow">
        另有 {items.length - 8} 项约束，请在岗位详情中逐项核实。
      </p>}
    </div> : <div className="requirement-insight-empty constraint-empty">
      <ShieldCheck size={22} />
      <strong>暂无识别到的硬性约束</strong>
      <small>这不代表岗位没有门槛；建议继续补全学历、年限和工作条件原文。</small>
    </div>}
    <footer className="hard-constraint-note">
      <ShieldAlert size={13} />
      <span>评分前先过单项门槛，避免高总分掩盖致命短板。</span>
    </footer>
  </section>;
}
