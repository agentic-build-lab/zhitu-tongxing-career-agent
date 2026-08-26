import { BarChart3, ChevronDown, ChevronUp } from "lucide-react";
import { useMemo, useState } from "react";
import type { RequirementMarketItem } from "../types";

type SortMode = "market" | "learning";

interface RequirementMarketChartProps {
  items: RequirementMarketItem[];
  activeSkill?: string;
  onSelect: (skill: string) => void;
  analyzedJobCount: number;
  formula?: string;
  learningFormula?: string;
}

const evidenceTone: Record<string, string> = {
  verifiable_result: "verified",
  demonstrated_project: "project",
  confirmed_claim: "confirmed",
  profile_mentioned: "declared",
  missing: "missing",
};

export function RequirementMarketChart({
  items,
  activeSkill,
  onSelect,
  analyzedJobCount,
  formula,
  learningFormula,
}: RequirementMarketChartProps) {
  const [sortMode, setSortMode] = useState<SortMode>("market");
  const [expanded, setExpanded] = useState(false);
  const sorted = useMemo(
    () => [...items].sort((left, right) => {
      const primary = sortMode === "market"
        ? right.marketImportanceScore - left.marketImportanceScore
        : right.personalLearningPriorityScore - left.personalLearningPriorityScore;
      return primary
        || right.jobCount - left.jobCount
        || left.skill.localeCompare(right.skill, "zh-CN");
    }),
    [items, sortMode],
  );
  const visible = expanded ? sorted : sorted.slice(0, 10);

  return <section className="panel requirement-market-chart">
    <header className="market-chart-header">
      <div>
        <span>岗位共性与个人准备度</span>
        <small>
          统计当前 {analyzedJobCount} 个有效岗位；技能要求可以重叠，因此不使用饼图。
        </small>
      </div>
      <div className="market-chart-actions" aria-label="统计图排序">
        <button
          className={sortMode === "market" ? "active" : ""}
          onClick={() => setSortMode("market")}
        >
          按市场重要度
        </button>
        <button
          className={sortMode === "learning" ? "active" : ""}
          onClick={() => setSortMode("learning")}
        >
          按个人优先级
        </button>
      </div>
    </header>
    <div className="market-chart-legend" aria-label="图例">
      <span><i className="frequency" />岗位频次</span>
      <span><i className="importance" />市场重要度</span>
      <span><i className="learning" />个人学习优先级</span>
      <small>
        市场：{formula || "综合岗位频次、公司频次与要求强度"}
        {"；"}个人：{learningFormula || "再结合个人缺口、证据成熟度与学习效率"}
      </small>
    </div>
    <div className="market-chart-axis" aria-hidden="true">
      <span>技能</span><span>0</span><span>25</span><span>50</span><span>75</span><span>100</span>
    </div>
    <div className="market-chart-rows">
      {visible.map((item) => <button
        key={item.skillId || item.skill}
        className={`market-chart-row ${activeSkill === item.skill ? "selected" : ""}`}
        onClick={() => onSelect(item.skill)}
        aria-label={`${item.skill}，${item.jobCount}/${analyzedJobCount}个岗位，市场重要度${item.marketImportanceScore}，个人学习优先级${item.personalLearningPriorityScore}，${item.evidenceLabel}`}
      >
        <span className="market-skill-label">
          <strong>{item.skill}</strong>
          <small>{item.jobCount}/{analyzedJobCount} 岗位 · {item.companyCount} 家公司</small>
        </span>
        <span className="market-bars">
          <i
            className="bar frequency"
            role="progressbar"
            aria-label={`${item.skill}岗位频次`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={item.jobFrequencyScore}
          ><b style={{ width: `${item.jobFrequencyScore}%` }} /></i>
          <i
            className="bar importance"
            role="progressbar"
            aria-label={`${item.skill}市场重要度`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={item.marketImportanceScore}
          ><b style={{ width: `${item.marketImportanceScore}%` }} /></i>
          <i
            className="bar learning"
            role="progressbar"
            aria-label={`${item.skill}个人学习优先级`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={item.personalLearningPriorityScore}
          ><b style={{ width: `${item.personalLearningPriorityScore}%` }} /></i>
        </span>
        <span className="market-values">
          <b>{item.jobFrequencyScore}%</b>
          <b>{item.marketImportanceScore}</b>
          <b>{item.personalLearningPriorityScore}</b>
        </span>
        <span className={`market-evidence-state ${evidenceTone[item.evidenceState] || "missing"}`}>
          <i style={{ width: `${item.evidenceMaturityScore}%` }} />
          <strong>{item.evidenceLabel}</strong>
          <small>证据成熟度 {item.evidenceMaturityScore}</small>
        </span>
      </button>)}
    </div>
    {!visible.length && <div className="market-chart-empty">
      <BarChart3 size={22} />
      <strong>尚无可统计的技能要求</strong>
      <small>同步完整岗位说明后，系统会自动生成岗位共性图。</small>
    </div>}
    {sorted.length > 10 && <button
      className="market-chart-expand"
      onClick={() => setExpanded((value) => !value)}
    >
      {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
      {expanded ? "收起次要技能" : `查看全部 ${sorted.length} 项技能`}
    </button>}
  </section>;
}
