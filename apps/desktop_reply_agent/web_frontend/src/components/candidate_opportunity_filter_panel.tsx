import {
  Bookmark,
  ChevronDown,
  Filter,
  LoaderCircle,
  RotateCcw,
  Save,
  Search,
  SlidersHorizontal,
  Trash2,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type {
  CandidateJobFilterPreset,
  CandidateJobQueryFilters,
  CandidateJobSortField,
  CandidateJobSortItem,
  CandidateUnknownPolicy,
} from "../api";

type ArrayFilterKey = Exclude<{
  [Key in keyof CandidateJobQueryFilters]: CandidateJobQueryFilters[Key] extends string[] | undefined ? Key : never;
}[keyof CandidateJobQueryFilters], undefined>;

type NumberFilterKey = Exclude<{
  [Key in keyof CandidateJobQueryFilters]: CandidateJobQueryFilters[Key] extends number | undefined ? Key : never;
}[keyof CandidateJobQueryFilters], undefined>;

interface ArrayFilterDefinition {
  field: ArrayFilterKey;
  label: string;
  placeholder: string;
  choices?: Array<{ value: string; label: string }>;
}

interface NumberFilterDefinition {
  field: NumberFilterKey;
  label: string;
  suffix?: string;
}

const FILTER_GROUPS: Array<{
  title: string;
  description: string;
  arrays: ArrayFilterDefinition[];
  numbers: NumberFilterDefinition[];
}> = [
  {
    title: "地点与通勤",
    description: "行政区代码按逗号分隔；通勤分钟只接受真实路线结果。",
    arrays: [
      { field: "provinceCodes", label: "省级代码", placeholder: "110000" },
      { field: "cityCodes", label: "城市代码", placeholder: "110100" },
      { field: "districtCodes", label: "区县代码", placeholder: "110105, 110108" },
      { field: "countyCodes", label: "县级代码", placeholder: "可留空" },
      { field: "commuteStates", label: "通勤状态", placeholder: "route, straight_line, unknown" },
    ],
    numbers: [
      { field: "nearbyRadiusKmMax", label: "附近半径上限", suffix: "km" },
      { field: "commuteMinutesMax", label: "单程通勤上限", suffix: "分钟" },
    ],
  },
  {
    title: "薪酬口径",
    description: "固定年现金与估算总年收入独立筛选，不在浏览器端反推。",
    arrays: [
      { field: "compensationComponentCodes", label: "薪酬组成代码", placeholder: "base_salary, performance_bonus" },
      { field: "compensationComponentStates", label: "组成项状态", placeholder: "known, range, unknown" },
    ],
    numbers: [
      { field: "monthlySalaryLowKMin", label: "月薪下界 ≥", suffix: "K" },
      { field: "monthlySalaryLowKMax", label: "月薪下界 ≤", suffix: "K" },
      { field: "salaryMonthsMin", label: "薪数 ≥", suffix: "薪" },
      { field: "salaryMonthsMax", label: "薪数 ≤", suffix: "薪" },
      { field: "fixedAnnualCashLowWanMin", label: "固定年现金下界 ≥", suffix: "万" },
      { field: "fixedAnnualCashLowWanMax", label: "固定年现金下界 ≤", suffix: "万" },
      { field: "estimatedTotalAnnualIncomeLowWanMin", label: "估算总收入下界 ≥", suffix: "万" },
      { field: "estimatedTotalAnnualIncomeLowWanMax", label: "估算总收入下界 ≤", suffix: "万" },
    ],
  },
  {
    title: "企业与工作方式",
    description: "支持行业、公司阶段、用工与现场条件的组合查询。",
    arrays: [
      { field: "industries", label: "行业", placeholder: "AI, 企业服务" },
      { field: "companyStages", label: "公司阶段", placeholder: "上市, B轮" },
      { field: "employmentTypes", label: "用工类型", placeholder: "full_time, contract" },
      {
        field: "hiringRelationshipTypes",
        label: "招聘与用工关系",
        placeholder: "点击选择",
        choices: [
          { value: "direct_hire", label: "企业直聘" },
          { value: "headhunter", label: "猎头代招" },
          { value: "staffing_outsourcing", label: "人力资源外包" },
          { value: "labor_dispatch", label: "劳务派遣" },
          { value: "project_outsourcing", label: "项目驻场外包" },
          { value: "unknown", label: "主体待确认" },
        ],
      },
      { field: "workModes", label: "办公方式", placeholder: "onsite, hybrid, remote" },
      { field: "workSchedules", label: "工作节奏", placeholder: "standard, flexible" },
      { field: "travelStates", label: "出差状态", placeholder: "none, occasional, frequent, unknown" },
    ],
    numbers: [],
  },
  {
    title: "招聘流程",
    description: "面试与笔试未知会显式保留，绝不默认视为接受。",
    arrays: [
      { field: "interviewFormats", label: "面试方式", placeholder: "online, onsite, hybrid, unknown" },
      { field: "writtenTestStates", label: "笔试状态", placeholder: "required, none, unknown" },
    ],
    numbers: [],
  },
  {
    title: "投递、研究与工作流阶段",
    description: "三类阶段互不覆盖，支持分别筛选。",
    arrays: [
      { field: "applicationStages", label: "投递阶段", placeholder: "ready, applied, interview" },
      { field: "researchStates", label: "研究状态", placeholder: "missing, partial, decision_ready" },
      { field: "workflowStages", label: "工作流阶段", placeholder: "review, drafting, waiting" },
      { field: "applicationLanes", label: "投递策略", placeholder: "primary, stretch, hold, excluded" },
      { field: "researchConfidenceStates", label: "研究置信度", placeholder: "high, medium, low, unknown" },
      { field: "riskStates", label: "风险状态", placeholder: "clear, review, blocked, unknown" },
    ],
    numbers: [],
  },
  {
    title: "要求与差距",
    description: "学历、专业、经验与关键技能差距均由服务端结构化字段判断。",
    arrays: [
      { field: "educationLevels", label: "学历", placeholder: "本科, 硕士" },
      { field: "majors", label: "专业", placeholder: "计算机, 统计" },
      { field: "keySkillGaps", label: "关键技能差距", placeholder: "Python, 行业研究" },
    ],
    numbers: [
      { field: "requiredExperienceYearsMin", label: "要求经验 ≥", suffix: "年" },
      { field: "requiredExperienceYearsMax", label: "要求经验 ≤", suffix: "年" },
    ],
  },
  {
    title: "信号、来源与新鲜度",
    description: "平台信号和数据新鲜度只是证据，不替代匹配门槛。",
    arrays: [
      { field: "hrActivityStates", label: "HR 活跃", placeholder: "today, within_7_days, unknown" },
      { field: "replyStates", label: "沟通状态", placeholder: "replied, awaiting_reply, unknown" },
      { field: "jdFreshnessStates", label: "岗位信息时效", placeholder: "最新、已过期、未知" },
      { field: "platforms", label: "平台", placeholder: "BOSS, 猎聘" },
      { field: "applicationChannels", label: "投递渠道", placeholder: "platform, referral, official" },
    ],
    numbers: [],
  },
];

const SCORE_FIELDS = [
  ["total", "总分"],
  ["fit", "匹配"],
  ["salary", "薪资"],
  ["company", "企业"],
  ["competition", "竞争"],
  ["longTerm", "长期价值"],
  ["commute", "通勤"],
] as const;

const SORT_FIELDS: Array<[CandidateJobSortField, string]> = [
  ["updatedAt", "更新时间"],
  ["totalScore", "总分"],
  ["fitScore", "匹配分"],
  ["salaryScore", "薪资分"],
  ["companyScore", "企业分"],
  ["competitionScore", "竞争分"],
  ["longTermScore", "长期价值分"],
  ["monthlySalaryLowK", "月薪下界"],
  ["salaryMonths", "薪数"],
  ["fixedAnnualCashLowWan", "固定年现金下界"],
  ["estimatedTotalAnnualIncomeLowWan", "估算总收入下界"],
  ["commuteMinutes", "通勤分钟"],
  ["nearbyRadiusKm", "附近半径"],
  ["researchConfidence", "研究置信度"],
  ["hrActivityScore", "HR 活跃分"],
  ["applicationStage", "投递阶段"],
  ["researchState", "研究状态"],
  ["workflowStage", "工作流阶段"],
];

function parseList(value: string) {
  return Array.from(new Set(value.split(/[,，、;；\n]+/).map((item) => item.trim()).filter(Boolean)));
}

function filterCount(filters: CandidateJobQueryFilters) {
  return Object.entries(filters).reduce((count, [key, value]) => {
    if (key === "unknownPolicy") return count;
    if (Array.isArray(value)) return count + (value.length ? 1 : 0);
    if (value && typeof value === "object") return count + (Object.keys(value).length ? 1 : 0);
    return count + (value !== undefined && value !== "" && value !== false ? 1 : 0);
  }, 0);
}

export function CandidateOpportunityFilterPanel({
  filters,
  sort,
  busy,
  matchedCount,
  totalCount,
  presets,
  selectedPresetId,
  presetBusy,
  onFiltersChange,
  onSortChange,
  onApply,
  onReset,
  onSelectPreset,
  onSavePreset,
  onDeletePreset,
}: {
  filters: CandidateJobQueryFilters;
  sort: CandidateJobSortItem[];
  busy: boolean;
  matchedCount: number;
  totalCount: number;
  presets: CandidateJobFilterPreset[];
  selectedPresetId: string;
  presetBusy: boolean;
  onFiltersChange: (value: CandidateJobQueryFilters) => void;
  onSortChange: (value: CandidateJobSortItem[]) => void;
  onApply: () => void;
  onReset: () => void;
  onSelectPreset: (presetId: string) => void;
  onSavePreset: (name: string) => void;
  onDeletePreset: () => void;
}) {
  const primarySort = sort[0] ?? { field: "totalScore", direction: "desc", unknowns: "last" };
  const selectedPreset = presets.find((preset) => preset.presetId === selectedPresetId);
  const [presetName, setPresetName] = useState(selectedPreset?.name ?? "");
  useEffect(() => { setPresetName(selectedPreset?.name ?? ""); }, [selectedPreset?.name]);
  const activeCount = useMemo(() => filterCount(filters), [filters]);

  const setArray = (field: ArrayFilterKey, raw: string) => {
    const values = parseList(raw);
    const next = { ...filters };
    if (values.length) next[field] = values as never;
    else delete next[field];
    onFiltersChange(next);
  };
  const setNumber = (field: NumberFilterKey, raw: string) => {
    const next = { ...filters };
    if (raw.trim() === "") delete next[field];
    else {
      const parsed = Number(raw);
      if (Number.isFinite(parsed)) next[field] = parsed as never;
    }
    onFiltersChange(next);
  };
  const toggleArrayChoice = (field: ArrayFilterKey, value: string) => {
    const current = new Set((filters[field] as string[] | undefined) || []);
    if (current.has(value)) current.delete(value);
    else current.add(value);
    const next = { ...filters };
    if (current.size) next[field] = Array.from(current) as never;
    else delete next[field];
    onFiltersChange(next);
  };
  const setScore = (field: typeof SCORE_FIELDS[number][0], raw: string) => {
    const scoreMinimums = { ...(filters.scoreMinimums || {}) };
    if (raw.trim() === "") delete scoreMinimums[field];
    else {
      const parsed = Number(raw);
      if (Number.isFinite(parsed)) scoreMinimums[field] = parsed;
    }
    const next = { ...filters };
    if (Object.keys(scoreMinimums).length) next.scoreMinimums = scoreMinimums;
    else delete next.scoreMinimums;
    onFiltersChange(next);
  };
  const setSort = (patch: Partial<CandidateJobSortItem>) => {
    onSortChange([{ ...primarySort, ...patch }]);
  };

  return <section className="panel opportunity-filter-panel" aria-label="岗位组合筛选与预设">
    <header className="opportunity-filter-heading">
      <div><span><SlidersHorizontal size={18} /></span><div><strong>组合筛选与排序</strong><small>当前 {activeCount} 个条件 · 未知值由策略显式处理</small></div></div>
      <strong>{matchedCount} / {totalCount}</strong>
    </header>
    <div className="opportunity-filter-primary">
      <label className="opportunity-query-field"><span>全文搜索</span><div><Search size={15} /><input value={filters.query || ""} onChange={(event) => onFiltersChange({ ...filters, query: event.target.value || undefined })} onKeyDown={(event) => { if (event.key === "Enter") onApply(); }} placeholder="公司、岗位、平台或研究证据" /></div></label>
      <label><span>未知值策略</span><select value={filters.unknownPolicy} onChange={(event) => onFiltersChange({ ...filters, unknownPolicy: event.target.value as CandidateUnknownPolicy })}><option value="exclude">排除未知</option><option value="include">包含未知</option><option value="only">只看未知</option></select></label>
      <label><span>排序字段</span><select value={primarySort.field} onChange={(event) => setSort({ field: event.target.value as CandidateJobSortField })}>{SORT_FIELDS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <label><span>方向</span><select value={primarySort.direction} onChange={(event) => setSort({ direction: event.target.value as "asc" | "desc" })}><option value="desc">从高到低</option><option value="asc">从低到高</option></select></label>
      <label><span>未知排序</span><select value={primarySort.unknowns} onChange={(event) => setSort({ unknowns: event.target.value as "first" | "last" })}><option value="last">未知在后</option><option value="first">未知在前</option></select></label>
      <label className="opportunity-archive-toggle"><input type="checkbox" checked={filters.includeArchived || false} onChange={(event) => onFiltersChange({ ...filters, includeArchived: event.target.checked || undefined })} /><span>包含归档</span></label>
      <button className="btn btn-primary" type="button" disabled={busy} onClick={onApply}>{busy ? <LoaderCircle className="spin" size={15} /> : <Filter size={15} />}应用筛选</button>
      <button className="btn btn-secondary" type="button" disabled={busy} onClick={onReset}><RotateCcw size={15} />重置</button>
    </div>

    <details className="opportunity-advanced-filter">
      <summary><span><ChevronDown size={16} />展开全部筛选字段</span><small>地点、薪酬、工作方式、流程、评分、要求与信号</small></summary>
      <div className="opportunity-filter-groups">
        {FILTER_GROUPS.map((group) => <fieldset key={group.title}><legend>{group.title}</legend><p>{group.description}</p><div>
          {group.arrays.map((definition) => definition.choices
            ? <div className="opportunity-choice-filter" key={definition.field}><span>{definition.label}</span><div>{definition.choices.map((choice) => {
              const selected = ((filters[definition.field] as string[] | undefined) || []).includes(choice.value);
              return <button key={choice.value} type="button" aria-pressed={selected} className={selected ? "selected" : ""} onClick={() => toggleArrayChoice(definition.field, choice.value)}>{choice.label}</button>;
            })}</div></div>
            : <label key={definition.field}><span>{definition.label}</span><input value={(filters[definition.field] as string[] | undefined)?.join(", ") || ""} onChange={(event) => setArray(definition.field, event.target.value)} placeholder={definition.placeholder} /></label>)}
          {group.numbers.map((definition) => <label key={definition.field}><span>{definition.label}</span><div className="number-suffix"><input type="number" min="0" step="0.1" value={(filters[definition.field] as number | undefined) ?? ""} onChange={(event) => setNumber(definition.field, event.target.value)} />{definition.suffix && <em>{definition.suffix}</em>}</div></label>)}
        </div></fieldset>)}
        <fieldset><legend>评分下限</legend><p>每一维都可独立设置；未知分数遵循顶部的未知值策略。</p><div>{SCORE_FIELDS.map(([field, label]) => <label key={field}><span>{label} ≥</span><input type="number" min="0" max="100" step="1" value={filters.scoreMinimums?.[field] ?? ""} onChange={(event) => setScore(field, event.target.value)} /></label>)}</div></fieldset>
      </div>
    </details>

    <div className="opportunity-preset-toolbar">
      <div className="preset-heading"><Bookmark size={16} /><span><strong>筛选预设</strong><small>服务端保存；演示模式只保存在本次页面内存</small></span></div>
      <select aria-label="选择筛选预设" value={selectedPresetId} onChange={(event) => onSelectPreset(event.target.value)}><option value="">新建预设</option>{presets.map((preset) => <option key={preset.presetId} value={preset.presetId}>{preset.name} · v{preset.version}</option>)}</select>
      <input aria-label="预设名称" value={presetName} onChange={(event) => setPresetName(event.target.value)} placeholder="例如：北京主投岗" maxLength={50} />
      <button className="btn btn-secondary" type="button" disabled={presetBusy || !presetName.trim()} onClick={() => onSavePreset(presetName.trim())}>{presetBusy ? <LoaderCircle className="spin" size={15} /> : <Save size={15} />}{selectedPreset ? "更新预设" : "保存预设"}</button>
      <button className="btn btn-ghost" type="button" disabled={presetBusy || !selectedPreset} onClick={onDeletePreset}><Trash2 size={15} />删除</button>
    </div>
  </section>;
}
