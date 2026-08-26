import {
  BookmarkPlus,
  Bot,
  CheckCircle2,
  CircleAlert,
  FileJson,
  History,
  PencilLine,
  RefreshCw,
  Save,
  Search,
  ShieldCheck,
  Sparkles,
  Trash2,
  Undo2,
  Upload,
} from "lucide-react";
import {
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  applyCandidatePreferenceDraft,
  CandidateApiError,
  createCandidatePreferencePreset,
  createCandidatePreferenceDraft,
  deleteCandidatePreferencePreset,
  loadCandidatePreferences,
  renameCandidatePreferencePreset,
  updateCandidatePreferencePreset,
} from "../api";
import {
  CANDIDATE_DIVISION_CATALOG,
  CANDIDATE_DIVISION_CATALOG_METADATA,
  candidateDivisionChildren,
  candidateDivisionEntry,
} from "../candidate_division_catalog";
import type {
  CandidatePreferenceApplyResult,
  CandidatePreferenceAudit,
  CandidatePreferenceDraft,
  CandidatePreferenceSnapshot,
  PreferenceDraftCreateSource,
  PreferenceDraftSource,
  SearchPreferences,
} from "../api";
import type { WorkspaceSnapshot } from "../types";

type Notify = (message: string, tone?: "success" | "error" | "info") => void;
type EditorTab = "edit" | "ai" | "history";

export type CandidatePreferenceField = keyof SearchPreferences;

interface PreferenceFormDraft {
  targetRoles: string;
  preferredCities: string;
  preferredIndustries: string;
  preferredWorkScenarios: string;
  excludedIndustries: string;
  preferredCompanyStages: string;
  preferredEmploymentTypes: string;
  preferredWorkModes: string;
  acceptableWorkSchedules: string;
  salaryFloorK: string;
  salaryCeilingK: string;
  salaryTargetMinK: string;
  salaryTargetMaxK: string;
  careerGoal: string;
  personalConstraints: string;
}

export interface CandidatePreferenceEditorProps {
  snapshot: WorkspaceSnapshot;
  live: boolean;
  surface: "dashboard" | "strategy";
  initialField?: CandidatePreferenceField;
  onSnapshot: (snapshot: WorkspaceSnapshot) => void;
  onRefresh: () => Promise<void>;
  notify: Notify;
  onApplied?: () => void;
  variant?: "page" | "drawer";
}

const PREFERENCE_FIELDS = [
  "targetRoles",
  "preferredCities",
  "preferredIndustries",
  "preferredWorkScenarios",
  "excludedIndustries",
  "preferredCompanyStages",
  "preferredEmploymentTypes",
  "preferredWorkModes",
  "acceptableWorkSchedules",
  "salaryFloorK",
  "salaryCeilingK",
  "salaryTargetMinK",
  "salaryTargetMaxK",
  "careerGoal",
  "personalConstraints",
] as const satisfies readonly CandidatePreferenceField[];

const LIST_FIELDS = new Set<CandidatePreferenceField>([
  "targetRoles",
  "preferredCities",
  "preferredIndustries",
  "preferredWorkScenarios",
  "excludedIndustries",
  "preferredCompanyStages",
  "preferredEmploymentTypes",
  "preferredWorkModes",
  "acceptableWorkSchedules",
]);

const NUMBER_FIELDS = new Set<CandidatePreferenceField>([
  "salaryFloorK",
  "salaryCeilingK",
  "salaryTargetMinK",
  "salaryTargetMaxK",
]);

const FIELD_LABELS: Record<CandidatePreferenceField, string> = {
  targetRoles: "目标岗位",
  preferredCities: "优先城市",
  preferredIndustries: "优先行业",
  preferredWorkScenarios: "优先工作场景",
  excludedIndustries: "排除行业",
  preferredCompanyStages: "优先公司阶段",
  preferredEmploymentTypes: "用工类型",
  preferredWorkModes: "工作方式",
  acceptableWorkSchedules: "可接受作息",
  salaryFloorK: "可接受下限",
  salaryCeilingK: "搜索参考上限",
  salaryTargetMinK: "核心目标下限",
  salaryTargetMaxK: "核心目标上限",
  careerGoal: "职业目标",
  personalConstraints: "个人限制",
};

const LEGACY_PATCH_FIELDS: Record<string, CandidatePreferenceField> = {
  target_roles: "targetRoles",
  preferred_cities: "preferredCities",
  preferred_industries: "preferredIndustries",
  preferred_work_scenarios: "preferredWorkScenarios",
  excluded_industries: "excludedIndustries",
  preferred_company_stages: "preferredCompanyStages",
  preferred_employment_types: "preferredEmploymentTypes",
  preferred_work_modes: "preferredWorkModes",
  acceptable_work_schedules: "acceptableWorkSchedules",
  salary_min_k: "salaryFloorK",
  salary_max_k: "salaryCeilingK",
  salary_target_min_k: "salaryTargetMinK",
  salary_target_max_k: "salaryTargetMaxK",
  career_goal: "careerGoal",
  personal_constraints: "personalConstraints",
};

const SOURCE_LABELS: Record<string, string> = {
  dashboard: "今日工作台",
  strategy: "求职策略页",
  ai_assistant: "智能助手提议",
  history_undo: "历史撤销",
  local_api: "本地界面",
  mcp: "智能助手提议",
};

const ACTOR_LABELS: Record<string, string> = {
  user: "本人",
  ai_assistant: "智能助手",
  other_ai: "智能助手",
  codex: "智能助手",
  system: "系统",
};

function parseList(value: string) {
  return Array.from(new Set(
    value
      .split(/[\n,，、;；]+/)
      .map((item) => item.trim())
      .filter(Boolean),
  ));
}

function listText(values: string[]) {
  return values.join("、");
}

const PREFERENCE_CHOICE_OPTIONS: Partial<Record<CandidatePreferenceField, string[]>> = {
  targetRoles: [
    "AI Agent工程师", "AI应用工程师", "大模型应用工程师", "企业智能化解决方案工程师",
    "AI产品工程师", "自动化平台工程师", "Python开发工程师", "后端开发工程师",
    "全栈开发工程师", "Web开发工程师", "测试开发工程师", "数据工程师",
    "AI训练与模型评测工程", "文档与知识库自动化", "资料研究与信息抽取自动化",
  ],
  preferredIndustries: [
    "企业服务", "人工智能", "智能软件", "制造业", "能源与电力", "金融科技",
    "医疗健康", "教育", "零售与消费", "餐饮与本地生活", "物流与供应链",
    "汽车与出行", "文化传媒", "政务数字化",
  ],
  preferredWorkScenarios: [
    "传统行业AI智能化转型", "垂直行业AI Agent落地", "企业内部流程自动化",
    "AI原生产品与平台", "远程数字化交付", "机器翻译与本地化流水线",
    "资料研究与内容批处理", "数据清洗与模型评测自动化", "测试与质量自动化",
    "文档与知识库自动化",
  ],
  preferredCompanyStages: ["初创期", "成长期", "成熟期", "上市公司", "国企 / 事业单位"],
  preferredEmploymentTypes: ["全职", "兼职", "实习", "项目制", "合同制", "自由职业"],
  preferredWorkModes: ["全远程", "远程", "居家办公", "线上办公", "混合办公", "坐班"],
  acceptableWorkSchedules: ["标准双休", "弹性工作", "早班", "晚班", "轮班", "短期集中交付"],
  excludedIndustries: ["保险销售", "房地产中介", "劳务派遣", "人力资源外包", "项目驻场外包", "猎头代招", "高风险金融", "博彩相关"],
};

const SALARY_K_OPTIONS = [
  0, 5, 8, 10, 12, 15, 18, 20, 22, 25, 28, 30, 32, 35, 38, 40, 45, 50,
  55, 60, 70, 80, 90, 100, 120, 150, 200,
];

const SALARY_PRESETS = [
  { label: "10–20K", floor: 10, ceiling: 20, targetMin: 12, targetMax: 18 },
  { label: "15–25K", floor: 15, ceiling: 25, targetMin: 18, targetMax: 23 },
  { label: "20–35K", floor: 20, ceiling: 35, targetMin: 25, targetMax: 30 },
  { label: "25–40K", floor: 25, ceiling: 40, targetMin: 30, targetMax: 35 },
  { label: "30–50K", floor: 30, ceiling: 50, targetMin: 35, targetMax: 45 },
];

function SalarySelect({ field, value, onChange }: {
  field: CandidatePreferenceField;
  value: string;
  onChange: (value: string) => void;
}) {
  const numericValue = Number(value || 0);
  const options = SALARY_K_OPTIONS.includes(numericValue)
    ? SALARY_K_OPTIONS
    : [...SALARY_K_OPTIONS, numericValue].sort((left, right) => left - right);
  return <select data-preference-field={field} value={numericValue} onChange={(event) => onChange(event.target.value)}>
    {options.map((option) => <option value={option} key={option}>{option === 0 ? "暂不设置" : `${option}K / 月`}</option>)}
  </select>;
}

function CandidatePreferenceChoiceField({
  field,
  label,
  value,
  onChange,
}: {
  field: CandidatePreferenceField;
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const [customValue, setCustomValue] = useState("");
  const selected = parseList(value);
  const options = PREFERENCE_CHOICE_OPTIONS[field] ?? [];
  const save = (items: string[]) => onChange(listText(Array.from(new Set(items))));
  const toggle = (item: string) => save(selected.includes(item)
    ? selected.filter((current) => current !== item)
    : [...selected, item]);
  const addCustom = () => {
    const item = customValue.trim();
    if (!item) return;
    save([...selected, item]);
    setCustomValue("");
  };
  return <details className="preference-choice-field" data-preference-field={field}>
    <summary><span>{label}</span><small>{selected.length ? `${selected.slice(0, 2).join("、")}${selected.length > 2 ? `等 ${selected.length} 项` : ""}` : "尚未设置"} · 点击展开修改</small></summary>
    <div className="preference-choice-body"><div className="preference-selected-chips" aria-label={`${label}已选项`}>
      {selected.length ? selected.map((item) => <button key={item} type="button" className="selected" aria-label={`移除${item}`} onClick={() => toggle(item)}>{item}<span>×</span></button>) : <em>尚未选择</em>}
    </div>
    <div className="preference-option-chips" aria-label={`${label}常用选项`}>
      {options.map((item) => <button key={item} type="button" className={selected.includes(item) ? "selected" : ""} aria-pressed={selected.includes(item)} onClick={() => toggle(item)}>{selected.includes(item) ? "✓ " : "+ "}{item}</button>)}
    </div>
    <div className="preference-custom-choice">
      <input value={customValue} onChange={(event) => setCustomValue(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); addCustom(); } }} placeholder={`补充其他${label}`} />
      <button className="secondary" type="button" onClick={addCustom}>添加</button>
    </div></div>
  </details>;
}

function CandidatePreferenceLocationField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const [provinceCatalogId, setProvinceCatalogId] = useState("province_11");
  const [cityCatalogId, setCityCatalogId] = useState("city_1101");
  const [areaCatalogId, setAreaCatalogId] = useState("");
  const [locationSearch, setLocationSearch] = useState("");
  const selected = parseList(value);
  const provinces = candidateDivisionChildren("country_cn");
  const provinceEntry = candidateDivisionEntry(provinceCatalogId) ?? provinces[0] ?? null;
  const cities = provinceEntry ? candidateDivisionChildren(provinceEntry.catalogId) : [];
  const cityEntry = cities.find((item) => item.catalogId === cityCatalogId) ?? null;
  const areas = cityEntry ? candidateDivisionChildren(cityEntry.catalogId) : [];
  const areaEntry = areas.find((item) => item.catalogId === areaCatalogId) ?? null;
  const save = (items: string[]) => onChange(listText(Array.from(new Set(items))));
  const addSelected = () => {
    if (!provinceEntry) return;
    const provinceLabel = provinceEntry.division.name;
    const cityLabel = cityEntry?.division.name.replace(/市$/, "") || "";
    const label = areaEntry
      ? `${cityLabel} · ${areaEntry.division.name}`
      : cityEntry
        ? cityLabel
        : provinceLabel;
    save([...selected, label]);
  };
  const searchMatches = useMemo(() => {
    const query = locationSearch.trim().toLocaleLowerCase("zh-CN");
    if (!query) return [];
    return CANDIDATE_DIVISION_CATALOG
      .filter((item) => item.level !== "country" && item.division.name.toLocaleLowerCase("zh-CN").includes(query))
      .slice(0, 8)
      .map((item) => {
        const city = item.level === "district" || item.level === "county"
          ? candidateDivisionEntry(item.parentCatalogId)
          : item.level === "city" ? item : null;
        const province = item.level === "province"
          ? item
          : candidateDivisionEntry(city?.parentCatalogId || item.parentCatalogId);
        return {
          item,
          city,
          province,
          label: [province?.division.name, city?.division.name, item.level === "district" || item.level === "county" ? item.division.name : ""]
            .filter(Boolean)
            .filter((entry, index, entries) => entries.indexOf(entry) === index)
            .join(" · "),
        };
      });
  }, [locationSearch]);
  return <details className="preference-choice-field preference-location-field" data-preference-field="preferredCities">
    <summary><span>优先地区</span><small>{selected.length ? `${selected.slice(0, 2).join("、")}${selected.length > 2 ? `等 ${selected.length} 项` : ""}` : "尚未设置"} · 按省、市、区县选择</small></summary>
    <div className="preference-choice-body"><div className="preference-selected-chips">
      {selected.length ? selected.map((item) => <button key={item} type="button" className="selected" aria-label={`移除${item}`} onClick={() => save(selected.filter((current) => current !== item))}>{item}<span>×</span></button>) : <em>尚未选择</em>}
    </div>
    <div className="preference-location-search"><Search size={16} /><input type="search" value={locationSearch} onChange={(event) => setLocationSearch(event.target.value)} placeholder="搜索省、市或区县" /></div>
    {searchMatches.length > 0 && <div className="preference-location-search-results">{searchMatches.map(({ item, city, province, label }) => <button type="button" key={item.catalogId} onClick={() => {
      const nextProvinceId = province?.catalogId || (item.level === "province" ? item.catalogId : "");
      const nextCityId = city?.catalogId || (item.level === "city" ? item.catalogId : candidateDivisionChildren(nextProvinceId)[0]?.catalogId || "");
      setProvinceCatalogId(nextProvinceId);
      setCityCatalogId(nextCityId);
      setAreaCatalogId(item.level === "district" || item.level === "county" ? item.catalogId : "");
      setLocationSearch("");
    }}>{label}</button>)}</div>}
    <div className="preference-location-selectors">
      <label><span>省级</span><select value={provinceEntry?.catalogId || ""} onChange={(event) => { const nextProvinceId = event.target.value; const nextCityId = candidateDivisionChildren(nextProvinceId)[0]?.catalogId || ""; setProvinceCatalogId(nextProvinceId); setCityCatalogId(nextCityId); setAreaCatalogId(""); }}>{provinces.map((item) => <option key={item.catalogId} value={item.catalogId}>{item.division.name}</option>)}</select></label>
      <label><span>市级</span><select value={cityEntry?.catalogId || ""} disabled={!cities.length} onChange={(event) => { setCityCatalogId(event.target.value); setAreaCatalogId(""); }}><option value="">{cities.length ? "全省级地区" : "尚未内置市级目录"}</option>{cities.map((item) => <option key={item.catalogId} value={item.catalogId}>{item.division.name}</option>)}</select></label>
      <label><span>区县</span><select value={areaEntry?.catalogId || ""} disabled={!areas.length} onChange={(event) => setAreaCatalogId(event.target.value)}><option value="">{areas.length ? "全市" : "尚未内置区县目录"}</option>{areas.map((item) => <option key={item.catalogId} value={item.catalogId}>{item.division.name}</option>)}</select></label>
      <button className="secondary" type="button" onClick={addSelected}>添加地区</button>
    </div>
    <small className="preference-location-note">{CANDIDATE_DIVISION_CATALOG_METADATA.coverage}。{CANDIDATE_DIVISION_CATALOG_METADATA.updateNotice}</small></div>
  </details>;
}

function preferencesFromWorkspace(
  profile: WorkspaceSnapshot["profile"],
): SearchPreferences {
  return {
    targetRoles: profile.targetRoles,
    preferredCities: profile.preferredCities,
    preferredIndustries: profile.preferredIndustries,
    preferredWorkScenarios: profile.preferredWorkScenarios,
    excludedIndustries: profile.excludedIndustries,
    preferredCompanyStages: profile.preferredCompanyStages ?? [],
    preferredEmploymentTypes: profile.preferredEmploymentTypes ?? [],
    preferredWorkModes: profile.preferredWorkModes ?? [],
    acceptableWorkSchedules: profile.acceptableWorkSchedules ?? [],
    salaryFloorK: profile.salaryFloorK,
    salaryCeilingK: profile.salaryCeilingK,
    salaryTargetMinK: profile.salaryTargetMinK,
    salaryTargetMaxK: profile.salaryTargetMaxK,
    careerGoal: profile.careerGoal,
    personalConstraints: profile.personalConstraints ?? "",
  };
}

function formFromPreferences(preferences: SearchPreferences): PreferenceFormDraft {
  return {
    targetRoles: listText(preferences.targetRoles),
    preferredCities: listText(preferences.preferredCities),
    preferredIndustries: listText(preferences.preferredIndustries),
    preferredWorkScenarios: listText(preferences.preferredWorkScenarios),
    excludedIndustries: listText(preferences.excludedIndustries),
    preferredCompanyStages: listText(preferences.preferredCompanyStages),
    preferredEmploymentTypes: listText(preferences.preferredEmploymentTypes),
    preferredWorkModes: listText(preferences.preferredWorkModes),
    acceptableWorkSchedules: listText(preferences.acceptableWorkSchedules),
    salaryFloorK: String(preferences.salaryFloorK || ""),
    salaryCeilingK: String(preferences.salaryCeilingK || ""),
    salaryTargetMinK: String(preferences.salaryTargetMinK || ""),
    salaryTargetMaxK: String(preferences.salaryTargetMaxK || ""),
    careerGoal: preferences.careerGoal,
    personalConstraints: preferences.personalConstraints,
  };
}

function preferencesFromForm(form: PreferenceFormDraft): SearchPreferences {
  const targetRoles = parseList(form.targetRoles);
  const salaryFloorK = Number(form.salaryFloorK);
  const salaryCeilingK = Number(form.salaryCeilingK);
  const salaryTargetMinK = Number(form.salaryTargetMinK);
  const salaryTargetMaxK = Number(form.salaryTargetMaxK);
  if (
    [salaryFloorK, salaryCeilingK, salaryTargetMinK, salaryTargetMaxK]
      .some((value) => !Number.isInteger(value) || value < 0 || value > 200)
  ) {
    throw new Error("薪资需要填写 0 到 200 的整数，单位为 K/月；0 或留空表示未设置。");
  }
  if (
    (salaryFloorK > 0 && salaryCeilingK > 0 && salaryFloorK > salaryCeilingK)
    || (salaryTargetMinK > 0 && salaryTargetMaxK > 0 && salaryTargetMinK > salaryTargetMaxK)
    || (salaryFloorK > 0 && salaryTargetMinK > 0 && salaryTargetMinK < salaryFloorK)
    || (salaryCeilingK > 0 && salaryTargetMaxK > 0 && salaryTargetMaxK > salaryCeilingK)
  ) {
    throw new Error("已设置的薪资上下限顺序无效，且核心目标必须落在可接受搜索范围内。");
  }
  if (form.careerGoal.trim().length > 2000 || form.personalConstraints.trim().length > 2000) {
    throw new Error("职业目标和个人限制均不能超过 2000 个字符。");
  }
  const preferences: SearchPreferences = {
    targetRoles,
    preferredCities: parseList(form.preferredCities),
    preferredIndustries: parseList(form.preferredIndustries),
    preferredWorkScenarios: parseList(form.preferredWorkScenarios),
    excludedIndustries: parseList(form.excludedIndustries),
    preferredCompanyStages: parseList(form.preferredCompanyStages),
    preferredEmploymentTypes: parseList(form.preferredEmploymentTypes),
    preferredWorkModes: parseList(form.preferredWorkModes),
    acceptableWorkSchedules: parseList(form.acceptableWorkSchedules),
    salaryFloorK,
    salaryCeilingK,
    salaryTargetMinK,
    salaryTargetMaxK,
    careerGoal: form.careerGoal.trim(),
    personalConstraints: form.personalConstraints.trim(),
  };
  for (const field of LIST_FIELDS) {
    const values = preferences[field] as string[];
    if (values.length > 50 || values.some((value) => value.length > 200)) {
      throw new Error(`${FIELD_LABELS[field]}最多填写 50 项，且每项不能超过 200 个字符。`);
    }
  }
  return preferences;
}

function equalPreferenceValue(left: unknown, right: unknown) {
  return JSON.stringify(left) === JSON.stringify(right);
}

function patchBetween(
  before: SearchPreferences,
  after: SearchPreferences,
): Partial<SearchPreferences> {
  const patch: Record<string, unknown> = {};
  for (const field of PREFERENCE_FIELDS) {
    if (!equalPreferenceValue(before[field], after[field])) patch[field] = after[field];
  }
  return patch as Partial<SearchPreferences>;
}

function workspaceWithPreferences(
  snapshot: WorkspaceSnapshot,
  preferences: SearchPreferences,
  preferenceFingerprint: string,
  preferenceVersion: number,
): WorkspaceSnapshot {
  return {
    ...snapshot,
    profile: {
      ...snapshot.profile,
      ...preferences,
      preferenceFingerprint,
      preferenceVersion,
    },
    dashboard: {
      ...snapshot.dashboard,
      target_roles: preferences.targetRoles,
    },
  };
}

function demoPreferenceSnapshot(snapshot: WorkspaceSnapshot): CandidatePreferenceSnapshot {
  const preferences = preferencesFromWorkspace(snapshot.profile);
  const version = snapshot.profile.preferenceVersion || 1;
  const preferenceFingerprint = snapshot.profile.preferenceFingerprint || "d".repeat(64);
  return {
    profileId: "primary",
    version,
    preferenceFingerprint,
    factFingerprint: snapshot.profile.factFingerprint,
    preferences,
    actor: "user",
    source: "dashboard",
    updatedAt: new Date().toISOString(),
    history: [{
      historyId: "demo_preference_history",
      version,
      previousVersion: Math.max(0, version - 1),
      preferenceFingerprint,
      preferences,
      actor: "user",
      source: "strategy",
      action: "patch",
      draftId: "demo_preference_draft",
      createdAt: new Date().toISOString(),
    }],
    undo: { available: false, targetVersion: 0 },
  };
}

function demoDraft(
  preferenceSnapshot: CandidatePreferenceSnapshot,
  patch: Partial<SearchPreferences>,
  source: PreferenceDraftSource,
  opportunityIds: string[],
): CandidatePreferenceDraft {
  const afterPreferences = preferencesFromForm(formFromPreferences({
    ...preferenceSnapshot.preferences,
    ...patch,
  }));
  const diff = PREFERENCE_FIELDS
    .filter((field) => !equalPreferenceValue(
      preferenceSnapshot.preferences[field],
      afterPreferences[field],
    ))
    .map((field) => ({
      field,
      before: preferenceSnapshot.preferences[field],
      after: afterPreferences[field],
    }));
  return {
    draftId: `demo_preference_draft_${Date.now()}`,
    profileId: preferenceSnapshot.profileId,
    status: "draft",
    action: "patch",
    basePreferenceFingerprint: preferenceSnapshot.preferenceFingerprint,
    patch,
    beforePreferences: preferenceSnapshot.preferences,
    afterPreferences,
    afterPreferenceFingerprint: "e".repeat(64),
    diff,
    impact: {
      affectedJobCount: opportunityIds.length,
      reassessmentScope: "current_opportunities",
      opportunityIds,
    },
    actor: source === "ai_assistant" ? "other_ai" : "user",
    source,
    authorization: {
      required: true,
      granted: false,
      authorizedBy: "",
      note: "",
      authorizedAt: "",
    },
    appliedVersion: null,
    createdAt: new Date().toISOString(),
    updatedAt: new Date().toISOString(),
    canApply: diff.length > 0,
  };
}

function normalizeImportedPatch(value: unknown): Partial<SearchPreferences> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("AI 提案必须是 JSON 对象。");
  }
  const envelope = value as Record<string, unknown>;
  const raw = envelope.patch && typeof envelope.patch === "object" && !Array.isArray(envelope.patch)
    ? envelope.patch as Record<string, unknown>
    : envelope;
  const normalized: Record<string, unknown> = {};
  for (const [rawField, fieldValue] of Object.entries(raw)) {
    if (rawField === "candidate_preference_update") continue;
    const field = PREFERENCE_FIELDS.includes(rawField as CandidatePreferenceField)
      ? rawField as CandidatePreferenceField
      : LEGACY_PATCH_FIELDS[rawField];
    if (!field) {
      throw new Error(`字段 ${rawField} 不在偏好白名单中，已拒绝整份 AI 提案。`);
    }
    if (LIST_FIELDS.has(field)) {
      if (!Array.isArray(fieldValue) || fieldValue.some((item) => typeof item !== "string")) {
        throw new Error(`${FIELD_LABELS[field]}必须是字符串列表。`);
      }
      const values = Array.from(new Set(fieldValue.map((item) => item.trim()).filter(Boolean)));
      if (values.length > 50 || values.some((item) => item.length > 200)) {
        throw new Error(`${FIELD_LABELS[field]}最多包含 50 项，且每项不能超过 200 个字符。`);
      }
      normalized[field] = values;
      continue;
    }
    if (NUMBER_FIELDS.has(field)) {
      if (!Number.isInteger(fieldValue) || Number(fieldValue) < 0 || Number(fieldValue) > 200) {
        throw new Error(`${FIELD_LABELS[field]}必须是 0 到 200 的整数。`);
      }
      normalized[field] = fieldValue;
      continue;
    }
    if (typeof fieldValue !== "string") {
      throw new Error(`${FIELD_LABELS[field]}必须是字符串。`);
    }
    const value = fieldValue.trim();
    if (value.length > 2000) throw new Error(`${FIELD_LABELS[field]}不能超过 2000 个字符。`);
    normalized[field] = value;
  }
  if (!Object.keys(normalized).length) throw new Error("AI 提案中没有可应用的偏好字段。");
  return normalized as Partial<SearchPreferences>;
}

function formatPreferenceValue(value: unknown) {
  if (Array.isArray(value)) return value.length ? value.join("、") : "未设置";
  if (value === "" || value == null) return "未设置";
  return String(value);
}

function formatTimestamp(value: string) {
  if (!value) return "时间未记录";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

function preferenceSourceLabel(source: string) {
  return SOURCE_LABELS[source] || source || "来源未记录";
}

function preferenceActorLabel(actor: string) {
  return ACTOR_LABELS[actor] || actor || "操作者未记录";
}

export function CandidatePreferenceEditor({
  snapshot,
  live,
  surface,
  initialField,
  onSnapshot,
  onRefresh,
  notify,
  onApplied,
  variant = "page",
}: CandidatePreferenceEditorProps) {
  const [activeTab, setActiveTab] = useState<EditorTab>("edit");
  const [preferenceSnapshot, setPreferenceSnapshot] = useState<CandidatePreferenceSnapshot | null>(null);
  const [form, setForm] = useState<PreferenceFormDraft>(() => formFromPreferences(preferencesFromWorkspace(snapshot.profile)));
  const [preview, setPreview] = useState<CandidatePreferenceDraft | null>(null);
  const [audit, setAudit] = useState<CandidatePreferenceAudit | null>(null);
  const [assessmentRefresh, setAssessmentRefresh] = useState<CandidatePreferenceApplyResult["assessmentRefresh"] | null>(null);
  const [authorizationNote, setAuthorizationNote] = useState("");
  const [aiPatchText, setAiPatchText] = useState(() => JSON.stringify({ patch: { preferredCities: snapshot.profile.preferredCities } }, null, 2));
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState("");
  const [presetName, setPresetName] = useState("");
  const [renamingPresetId, setRenamingPresetId] = useState("");
  const [renamingPresetName, setRenamingPresetName] = useState("");
  const [deletingPresetId, setDeletingPresetId] = useState("");
  const editorRef = useRef<HTMLDivElement>(null);
  const previewRef = useRef<HTMLElement>(null);
  const aiFileRef = useRef<HTMLInputElement>(null);
  const preferenceReloadKey = live
    ? snapshot.profile.preferenceFingerprint
    : "demo_preference_snapshot";

  const replaceSnapshot = (next: CandidatePreferenceSnapshot) => {
    setPreferenceSnapshot(next);
    setForm(formFromPreferences(next.preferences));
    setPreview(null);
    setConflict("");
  };

  const loadPreferences = async () => {
    setLoading(true);
    setError("");
    try {
      const next = live
        ? await loadCandidatePreferences()
        : demoPreferenceSnapshot(snapshot);
      replaceSnapshot(next);
    } catch (value) {
      setError(value instanceof Error ? value.message : "偏好加载失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadPreferences();
    // The preference fingerprint is the authoritative reloading boundary.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live, preferenceReloadKey]);

  useEffect(() => {
    if (loading || activeTab !== "edit" || !initialField) return;
    const timer = window.setTimeout(() => {
      const target = editorRef.current?.querySelector<HTMLElement>(
        `[data-preference-field="${initialField}"]`,
      );
      if (target instanceof HTMLDetailsElement) {
        target.open = true;
        target.querySelector<HTMLElement>("summary")?.focus();
      } else {
        target?.focus();
      }
    }, 0);
    return () => window.clearTimeout(timer);
  }, [activeTab, initialField, loading]);

  useEffect(() => {
    if (!preview) return;
    previewRef.current?.focus();
  }, [preview]);

  const handleConflict = async (value: CandidateApiError) => {
    const current = String(value.details.currentPreferenceFingerprint || "").slice(0, 10);
    const versionHint = current ? `（当前版本 ${current}…）` : "";
    setPreview(null);
    try {
      await onRefresh();
      replaceSnapshot(live ? await loadCandidatePreferences() : demoPreferenceSnapshot(snapshot));
      setConflict(`偏好已在其他入口更新${versionHint}。已刷新最新值，本次草稿没有覆盖任何内容。`);
    } catch (refreshError) {
      setError(refreshError instanceof Error ? refreshError.message : "最新偏好刷新失败");
      setConflict(`偏好已在其他入口更新${versionHint}。本次草稿没有覆盖任何内容，但自动刷新失败，请重新加载后再编辑。`);
    }
    notify("检测到偏好版本冲突，已刷新；请重新核对后再提交。", "error");
  };

  const handleOperationError = async (value: unknown, fallback: string) => {
    if (value instanceof CandidateApiError && (value.status === 409 || value.code === "preference_conflict")) {
      await handleConflict(value);
      return;
    }
    const message = value instanceof Error ? value.message : fallback;
    setError(message);
    notify(message, "error");
  };

  const createPreview = async (
    patch: Partial<SearchPreferences>,
    source: PreferenceDraftCreateSource,
  ) => {
    if (!preferenceSnapshot) return;
    if (!Object.keys(patch).length) {
      setError("没有检测到偏好变化，无需创建草稿。");
      return;
    }
    setBusy("draft");
    setError("");
    setAudit(null);
    setAssessmentRefresh(null);
    try {
      const next = live
        ? await createCandidatePreferenceDraft({
          expectedPreferenceFingerprint: preferenceSnapshot.preferenceFingerprint,
          patch,
          source,
        })
        : demoDraft(
          preferenceSnapshot,
          patch,
          source,
          snapshot.opportunities.filter((item) => item.active).map((item) => item.id),
        );
      setPreview(next);
      setAuthorizationNote("");
      notify("偏好草稿已生成；请核对精确差异和岗位影响后再应用。", "info");
    } catch (value) {
      await handleOperationError(value, "偏好草稿创建失败");
    } finally {
      setBusy("");
    }
  };

  const previewManualChanges = async () => {
    if (!preferenceSnapshot) return;
    try {
      const after = preferencesFromForm(form);
      await createPreview(
        patchBetween(preferenceSnapshot.preferences, after),
        surface,
      );
    } catch (value) {
      const message = value instanceof Error ? value.message : "偏好校验失败";
      setError(message);
      notify(message, "error");
    }
  };

  const previewAiPatch = async () => {
    try {
      const patch = normalizeImportedPatch(JSON.parse(aiPatchText));
      await createPreview(patch, "ai_assistant");
    } catch (value) {
      const message = value instanceof Error ? value.message : "AI 结构化提案读取失败";
      setError(message);
      notify(message, "error");
    }
  };

  const importAiPatch = async (file: File) => {
    try {
      const text = await file.text();
      normalizeImportedPatch(JSON.parse(text));
      setAiPatchText(text);
      setPreview(null);
      setActiveTab("ai");
      setError("");
      notify("AI 结构化提案已导入；请先生成服务端差异预览。", "info");
    } catch (value) {
      const message = value instanceof Error ? value.message : "AI 提案导入失败";
      setError(message);
      notify(message, "error");
    }
  };

  const applyPreview = async () => {
    if (!preview || !preferenceSnapshot || !preview.canApply) return;
    setBusy("apply");
    setError("");
    try {
      let result: CandidatePreferenceApplyResult;
      if (live) {
        result = await applyCandidatePreferenceDraft({
          draftId: preview.draftId,
          expectedPreferenceFingerprint: preferenceSnapshot.preferenceFingerprint,
          authorizationNote,
        });
        setAudit(result.audit);
        setAssessmentRefresh(result.assessmentRefresh);
        replaceSnapshot(result.preferences);
        try {
          await onRefresh();
          notify(`偏好已应用；已重新评估 ${result.assessmentRefresh.refreshedCount} 个岗位。`);
        } catch {
          setError("偏好已成功应用，但工作区自动刷新失败；请手动刷新查看最新岗位状态。");
          notify("偏好已成功应用，但工作区自动刷新失败；请手动刷新。", "error");
        }
      } else {
        const nextVersion = preferenceSnapshot.version + 1;
        const nextSnapshot: CandidatePreferenceSnapshot = {
          ...preferenceSnapshot,
          version: nextVersion,
          preferenceFingerprint: preview.afterPreferenceFingerprint,
          preferences: preview.afterPreferences,
          actor: "user",
          source: preview.source,
          updatedAt: new Date().toISOString(),
          history: [{
            historyId: `demo_history_${nextVersion}`,
            version: nextVersion,
            previousVersion: preferenceSnapshot.version,
            preferenceFingerprint: preview.afterPreferenceFingerprint,
            preferences: preview.afterPreferences,
            actor: "user",
            source: preview.source,
            action: "patch",
            draftId: preview.draftId,
            createdAt: new Date().toISOString(),
          }, ...preferenceSnapshot.history],
          undo: { available: true, targetVersion: preferenceSnapshot.version },
        };
        setAudit({
          auditId: `demo_audit_${Date.now()}`,
          eventType: "candidate_preferences_applied",
          actor: "user",
          source: preview.source,
          draftId: preview.draftId,
          profileId: preferenceSnapshot.profileId,
          details: { demo: true, affectedJobCount: preview.impact.affectedJobCount },
          createdAt: new Date().toISOString(),
        });
        setAssessmentRefresh({
          refreshedCount: preview.impact.affectedJobCount,
          failedCount: 0,
          assessments: [],
          errors: [],
        });
        replaceSnapshot(nextSnapshot);
        onSnapshot(workspaceWithPreferences(
          snapshot,
          preview.afterPreferences,
          preview.afterPreferenceFingerprint,
          nextVersion,
        ));
        notify(`演示模式：已在页面内应用偏好，并模拟重评估 ${preview.impact.affectedJobCount} 个岗位。`, "info");
      }
      onApplied?.();
    } catch (value) {
      await handleOperationError(value, "偏好应用失败");
    } finally {
      setBusy("");
    }
  };

  const undoPrevious = async () => {
    if (!preferenceSnapshot?.undo.available) return;
    setBusy("undo");
    setError("");
    try {
      if (live) {
        const result = await applyCandidatePreferenceDraft({
          draftId: "undo_previous",
          expectedPreferenceFingerprint: preferenceSnapshot.preferenceFingerprint,
          authorizationNote: `本人从偏好历史明确撤销至版本 ${preferenceSnapshot.undo.targetVersion ?? "上一版"}`,
        });
        setAudit(result.audit);
        setAssessmentRefresh(result.assessmentRefresh);
        replaceSnapshot(result.preferences);
        try {
          await onRefresh();
          notify(`已撤销至上一版；重新评估 ${result.assessmentRefresh.refreshedCount} 个岗位。`);
        } catch {
          setError("偏好已成功撤销，但工作区自动刷新失败；请手动刷新查看最新岗位状态。");
          notify("偏好已成功撤销，但工作区自动刷新失败；请手动刷新。", "error");
        }
      } else {
        const target = preferenceSnapshot.history.find(
          (item) => item.version === preferenceSnapshot.undo.targetVersion,
        );
        if (!target) throw new Error("演示历史中没有可撤销的目标版本。");
        const nextVersion = preferenceSnapshot.version + 1;
        const undoDraftId = `demo_undo_${nextVersion}`;
        const undoFingerprint = "f".repeat(64);
        const next = {
          ...preferenceSnapshot,
          version: nextVersion,
          preferenceFingerprint: undoFingerprint,
          preferences: target.preferences,
          actor: "user",
          source: "history_undo",
          updatedAt: new Date().toISOString(),
          history: [{
            historyId: `demo_history_${nextVersion}`,
            version: nextVersion,
            previousVersion: preferenceSnapshot.version,
            preferenceFingerprint: undoFingerprint,
            preferences: target.preferences,
            actor: "user",
            source: "history_undo",
            action: "undo",
            draftId: undoDraftId,
            createdAt: new Date().toISOString(),
          }, ...preferenceSnapshot.history],
          undo: { available: true, targetVersion: preferenceSnapshot.version },
        };
        const affectedJobCount = snapshot.opportunities.filter((item) => item.active).length;
        setAudit({
          auditId: `demo_audit_${Date.now()}`,
          eventType: "candidate_preferences_undone",
          actor: "user",
          source: "history_undo",
          draftId: undoDraftId,
          profileId: preferenceSnapshot.profileId,
          details: { demo: true, targetVersion: target.version, affectedJobCount },
          createdAt: new Date().toISOString(),
        });
        setAssessmentRefresh({
          refreshedCount: affectedJobCount,
          failedCount: 0,
          assessments: [],
          errors: [],
        });
        replaceSnapshot(next);
        onSnapshot(workspaceWithPreferences(
          snapshot,
          target.preferences,
          next.preferenceFingerprint,
          nextVersion,
        ));
        notify("演示模式：已在页面内撤销至上一版偏好。", "info");
      }
      onApplied?.();
    } catch (value) {
      await handleOperationError(value, "偏好撤销失败");
    } finally {
      setBusy("");
    }
  };

  const updateForm = (field: keyof PreferenceFormDraft, value: string) => {
    setForm((current) => ({ ...current, [field]: value }));
    setPreview(null);
    setError("");
  };

  const updateAiPatchText = (value: string) => {
    setAiPatchText(value);
    setPreview(null);
    setError("");
  };

  const applySalaryPreset = (preset: typeof SALARY_PRESETS[number]) => {
    setForm((current) => ({
      ...current,
      salaryFloorK: String(preset.floor),
      salaryCeilingK: String(preset.ceiling),
      salaryTargetMinK: String(preset.targetMin),
      salaryTargetMaxK: String(preset.targetMax),
    }));
    setPreview(null);
    setError("");
  };

  const refreshPresetSnapshot = async () => {
    if (!live) return;
    setPreferenceSnapshot(await loadCandidatePreferences());
  };

  const createPreset = async () => {
    if (!live) {
      notify("演示模式不会保存真实偏好方案。", "info");
      return;
    }
    const name = presetName.trim();
    if (!name) {
      setError("请先填写偏好方案名称。");
      return;
    }
    setBusy("preset-create");
    setError("");
    try {
      await createCandidatePreferencePreset(name, preferencesFromForm(form));
      setPresetName("");
      await refreshPresetSnapshot();
      notify("偏好方案已保存到 D 盘本机数据库。", "success");
    } catch (value) {
      await handleOperationError(value, "偏好方案保存失败");
    } finally {
      setBusy("");
    }
  };

  const renamePreset = async (presetId: string, expectedVersion: number) => {
    const name = renamingPresetName.trim();
    if (!name) {
      setError("方案名称不能为空。");
      return;
    }
    setBusy(`preset-rename-${presetId}`);
    try {
      await renameCandidatePreferencePreset(presetId, expectedVersion, name);
      setRenamingPresetId("");
      setRenamingPresetName("");
      await refreshPresetSnapshot();
      notify("偏好方案已重命名。", "success");
    } catch (value) {
      await handleOperationError(value, "偏好方案重命名失败");
    } finally {
      setBusy("");
    }
  };

  const updatePreset = async (presetId: string, expectedVersion: number) => {
    setBusy(`preset-update-${presetId}`);
    try {
      await updateCandidatePreferencePreset(presetId, expectedVersion, preferencesFromForm(form));
      await refreshPresetSnapshot();
      notify("已用当前编辑内容更新偏好方案。", "success");
    } catch (value) {
      await handleOperationError(value, "偏好方案更新失败");
    } finally {
      setBusy("");
    }
  };

  const deletePreset = async (presetId: string, expectedVersion: number) => {
    setBusy(`preset-delete-${presetId}`);
    try {
      await deleteCandidatePreferencePreset(presetId, expectedVersion);
      setDeletingPresetId("");
      await refreshPresetSnapshot();
      notify("偏好方案已删除；当前已应用偏好没有改变。", "success");
    } catch (value) {
      await handleOperationError(value, "偏好方案删除失败");
    } finally {
      setBusy("");
    }
  };

  const formPreview = useMemo(() => {
    try {
      return preferencesFromForm(form);
    } catch {
      return null;
    }
  }, [form]);

  if (loading) {
    return <section className={`preference-editor preference-editor-${variant} panel preference-editor-state`} role="status">
      <RefreshCw className="spin" size={22} /><strong>正在读取统一偏好版本…</strong><small>偏好与候选人事实使用独立指纹。</small>
    </section>;
  }

  if (!preferenceSnapshot) {
    return <section className={`preference-editor preference-editor-${variant} panel preference-editor-state`} role="alert">
      <CircleAlert size={22} /><strong>偏好暂时不可用</strong><p>{error || "没有读取到偏好快照。"}</p><button className="secondary" onClick={() => void loadPreferences()}>重新加载</button>
    </section>;
  }

  const salaryTarget = `${form.salaryTargetMinK || "?"}-${form.salaryTargetMaxK || "?"}K`;
  const searchSalary = `${form.salaryFloorK || "?"}-${form.salaryCeilingK || "?"}K`;
  const scenarioPreview = formPreview?.preferredWorkScenarios ?? [];
  const industryPreview = formPreview?.preferredIndustries ?? [];
  const conditionsPreview = formPreview
    ? [
      ...formPreview.preferredCompanyStages,
      ...formPreview.preferredEmploymentTypes,
      ...formPreview.preferredWorkModes,
      ...formPreview.acceptableWorkSchedules,
    ]
    : [];
  const structuredSalaryUnset = [form.salaryFloorK, form.salaryCeilingK, form.salaryTargetMinK, form.salaryTargetMaxK]
    .every((value) => !Number(value));
  const salaryOnlyInLongText = structuredSalaryUnset && /薪资|月薪|\d+\s*[–—-]\s*\d+\s*[kK]/.test(`${form.careerGoal} ${form.personalConstraints}`);
  const presets = preferenceSnapshot.presets ?? [];

  return <div className={`preference-editor preference-editor-${variant}`} ref={editorRef}>
    <section className="preference-version-strip" aria-label="当前偏好版本">
      <div><ShieldCheck size={17} /><span><strong>当前方案 · 第 {preferenceSnapshot.version} 版</strong><small>版本号用于防止其他修改覆盖你正在编辑的内容</small></span></div>
      <div><span>更新时间</span><strong>{formatTimestamp(preferenceSnapshot.updatedAt)}</strong></div>
      <details><summary>记录详情</summary><p>修改方式：{preferenceActorLabel(preferenceSnapshot.actor)}</p><p>进入方式：{preferenceSourceLabel(preferenceSnapshot.source)}</p><small>这些信息只用于撤销、防覆盖和审计，不影响岗位筛选。</small></details>
    </section>

    <details className="preference-preset-manager">
      <summary><span><BookmarkPlus size={17} /><span><strong>常用偏好方案</strong><small>点击载入后可继续修改；确认前不会改变当前版本</small></span></span><b>{presets.length} 个</b></summary>
      <div className="preference-preset-manager-body">
        <div className="preference-preset-create"><label><span>新方案名称</span><input value={presetName} maxLength={40} onChange={(event) => setPresetName(event.target.value)} placeholder="例如：济南优先、远程岗位、国企网申" /></label><button className="primary" type="button" disabled={Boolean(busy) || !live} onClick={() => void createPreset()}><BookmarkPlus size={15} />{busy === "preset-create" ? "保存中…" : "保存当前编辑内容"}</button></div>
        {presets.length ? <div className="preference-preset-list">{presets.map((preset) => <article key={preset.presetId}>
          <div><strong>{preset.name}</strong><small>更新于 {formatTimestamp(preset.updatedAt)} · 方案修订 {preset.version}</small></div>
          {renamingPresetId === preset.presetId ? <div className="preference-preset-rename"><input autoFocus maxLength={40} value={renamingPresetName} onChange={(event) => setRenamingPresetName(event.target.value)} /><button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => void renamePreset(preset.presetId, preset.version)}>保存名称</button><button type="button" onClick={() => setRenamingPresetId("")}>取消</button></div> : <div className="preference-preset-actions">
            <button type="button" className="primary" onClick={() => { setForm(formFromPreferences(preset.preferences)); setActiveTab("edit"); setPreview(null); setError(""); notify(`已载入“${preset.name}”，请核对后预览修改。`, "info"); }}>载入方案</button>
            <button type="button" disabled={Boolean(busy)} onClick={() => void updatePreset(preset.presetId, preset.version)}>用当前内容更新</button>
            <button type="button" aria-label={`重命名${preset.name}`} onClick={() => { setRenamingPresetId(preset.presetId); setRenamingPresetName(preset.name); }}><PencilLine size={14} />重命名</button>
            {deletingPresetId === preset.presetId ? <><button type="button" className="danger-outline" disabled={Boolean(busy)} onClick={() => void deletePreset(preset.presetId, preset.version)}>确认删除</button><button type="button" onClick={() => setDeletingPresetId("")}>取消</button></> : <button type="button" className="danger-outline" aria-label={`删除${preset.name}`} onClick={() => setDeletingPresetId(preset.presetId)}><Trash2 size={14} />删除</button>}
          </div>}
        </article>)}</div> : <div className="preference-preset-empty">还没有偏好方案。把当前编辑内容保存为方案后，下次可以一键载入并继续调整。</div>}
      </div>
    </details>

    {conflict && <section className="preference-conflict" role="alert">
      <CircleAlert size={18} /><div><strong>检测到并发修改</strong><p>{conflict}</p></div>
    </section>}
    {error && <section className="preference-operation-error" role="alert"><CircleAlert size={16} /><span>{error}</span></section>}

    <div className="preference-editor-tabs" role="tablist" aria-label="偏好编辑方式">
      {([ 
        ["edit", "直接编辑"],
        ["ai", "让智能助手修改"],
        ["history", `修改记录 ${preferenceSnapshot.history.length}`],
      ] as Array<[EditorTab, string]>).map(([tab, label]) => <button
        key={tab}
        role="tab"
        aria-selected={activeTab === tab}
        aria-controls={`preference-panel-${tab}`}
        className={activeTab === tab ? "active" : ""}
        onClick={() => {
          setActiveTab(tab);
          setPreview(null);
          setError("");
        }}
      >{tab === "ai" && <Sparkles size={15} />}{tab === "history" && <History size={15} />}{label}</button>)}
    </div>

    <section id="preference-panel-edit" role="tabpanel" hidden={activeTab !== "edit"}>
      <section className="strategy-summary preference-summary">
        <div><span>核心薪资目标</span><strong>{salaryTarget}</strong><small>用于优先匹配与沟通参考</small></div>
        <div><span>内部薪资搜索范围</span><strong>{searchSalary}</strong><small>用于扩大搜索，最低接受线不会直接告诉 HR</small></div>
        <div><span>优先场景</span><strong>{scenarioPreview[0] || "待设置"}</strong><small>作为排序加分，不是硬过滤</small></div>
      </section>
      <section className="strategy-layout preference-edit-layout">
        <article className="panel strategy-form">
          <div className="panel-title"><div><span>搜索与岗位偏好</span><small>修改先形成草稿，不会直接覆盖当前版本</small></div><Bot size={20} /></div>
          <div className="strategy-field-grid">
            <CandidatePreferenceChoiceField field="targetRoles" label="目标岗位" value={form.targetRoles} onChange={(value) => updateForm("targetRoles", value)} />
            <CandidatePreferenceLocationField value={form.preferredCities} onChange={(value) => updateForm("preferredCities", value)} />
            <CandidatePreferenceChoiceField field="preferredIndustries" label="优先行业" value={form.preferredIndustries} onChange={(value) => updateForm("preferredIndustries", value)} />
            <CandidatePreferenceChoiceField field="preferredWorkScenarios" label="优先工作场景" value={form.preferredWorkScenarios} onChange={(value) => updateForm("preferredWorkScenarios", value)} />
            <CandidatePreferenceChoiceField field="preferredCompanyStages" label="优先公司阶段" value={form.preferredCompanyStages} onChange={(value) => updateForm("preferredCompanyStages", value)} />
            <CandidatePreferenceChoiceField field="preferredEmploymentTypes" label="用工类型" value={form.preferredEmploymentTypes} onChange={(value) => updateForm("preferredEmploymentTypes", value)} />
            <CandidatePreferenceChoiceField field="preferredWorkModes" label="工作方式" value={form.preferredWorkModes} onChange={(value) => updateForm("preferredWorkModes", value)} />
            <CandidatePreferenceChoiceField field="acceptableWorkSchedules" label="可接受作息" value={form.acceptableWorkSchedules} onChange={(value) => updateForm("acceptableWorkSchedules", value)} />
            <CandidatePreferenceChoiceField field="excludedIndustries" label="排除行业或用工关系（可选）" value={form.excludedIndustries} onChange={(value) => updateForm("excludedIndustries", value)} />
          </div>
          <div className="salary-section">
          <div><strong>薪资策略</strong><small>先选常用区间，再按需微调；核心目标必须落在内部搜索范围内。</small></div>
            <div className="salary-preset-chips" aria-label="常用薪资区间">{SALARY_PRESETS.map((preset) => <button type="button" key={preset.label} onClick={() => applySalaryPreset(preset)}>{preset.label}</button>)}</div>
            {salaryOnlyInLongText && <p className="preference-salary-warning"><CircleAlert size={15} />长说明里提到了薪资，但四个结构化数值尚未设置；长说明中的数字不会参与筛选，请直接在下方填写。</p>}
            <div className="salary-field-grid">
              <label><span>可接受下限</span><SalarySelect field="salaryFloorK" value={form.salaryFloorK} onChange={(value) => updateForm("salaryFloorK", value)} /><small>只在内部作为底线</small></label>
              <label><span>搜索参考上限</span><SalarySelect field="salaryCeilingK" value={form.salaryCeilingK} onChange={(value) => updateForm("salaryCeilingK", value)} /><small>超过仍可保留</small></label>
              <label className="core"><span>核心目标下限</span><SalarySelect field="salaryTargetMinK" value={form.salaryTargetMinK} onChange={(value) => updateForm("salaryTargetMinK", value)} /><small>主要匹配区间</small></label>
              <label className="core"><span>核心目标上限</span><SalarySelect field="salaryTargetMaxK" value={form.salaryTargetMaxK} onChange={(value) => updateForm("salaryTargetMaxK", value)} /><small>沟通参考范围</small></label>
            </div>
          </div>
          <details className="preference-long-text-fields">
            <summary><span>职业目标与个人限制</span><small>内容较长，按需展开修改</small></summary>
            <div>
              <label className="wide"><span>职业目标</span><textarea data-preference-field="careerGoal" rows={5} value={form.careerGoal} onChange={(event) => updateForm("careerGoal", event.target.value)} /></label>
              <label className="wide"><span>个人限制与必须确认项（可选）</span><textarea data-preference-field="personalConstraints" rows={5} value={form.personalConstraints} onChange={(event) => updateForm("personalConstraints", event.target.value)} /></label>
            </div>
          </details>
          <footer className="strategy-form-footer preference-editor-footer">
            <span><ShieldCheck size={17} />只提交偏好白名单；身份、教育、技能、论文、项目和工作经历不会进入补丁。</span>
            <button className="primary" disabled={Boolean(busy)} onClick={() => void previewManualChanges()}><Save size={16} />{busy === "draft" ? "正在生成…" : "预览并确认修改"}</button>
          </footer>
        </article>
        <aside className="panel strategy-preview">
          <div className="panel-title"><div><span>当前表单预览</span><small>尚未应用前只在本页展示</small></div><Bot size={20} /></div>
          <section><span>优先寻找</span><h2>{scenarioPreview[0] || "传统与垂直行业的 AI 落地机会"}</h2><p>场景偏好增加排序权重，不会自动排除更优质的岗位。</p></section>
          <section><span>当前行业池</span><div className="strategy-tags">{industryPreview.length ? industryPreview.map((item) => <i key={item}>{item}</i>) : <i>待设置</i>}</div></section>
          <section><span>公司与工作条件</span><div className="strategy-tags">{conditionsPreview.length ? conditionsPreview.map((item, index) => <i key={`${item}-${index}`}>{item}</i>) : <i>待设置</i>}</div></section>
          <section><span>职业目标</span><h3>{form.careerGoal.trim() || "待设置"}</h3><p>{form.personalConstraints.trim() ? `个人限制：${form.personalConstraints.trim()}` : "个人限制尚未填写。"}</p></section>
          <section className="salary-message"><span>薪资沟通口径</span><strong>优先按 {salaryTarget} 沟通</strong><small>{searchSalary} 只用于内部搜索与判断</small></section>
        </aside>
      </section>
    </section>

    <section id="preference-panel-ai" className="panel preference-ai-panel" role="tabpanel" hidden={activeTab !== "ai"}>
      <div className="panel-title"><div><span>智能助手结构化偏好提议</span><small>智能助手只能提议允许修改的字段；本人确认前不会应用</small></div><Sparkles size={20} /></div>
      <div className="preference-ai-grid">
        <section>
          <h3>创建或导入偏好方案草稿</h3>
          <p>这里导入的是系统偏好方案文件，不是简历。简历、Word 或 PDF 请在“平台连接中心 → 网申资料”导入，那里不要求固定模板。</p>
          <input
            ref={aiFileRef}
            className="hidden-file-input"
            type="file"
            accept=".json,application/json"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void importAiPatch(file);
              event.target.value = "";
            }}
          />
          <button className="secondary" disabled={Boolean(busy)} onClick={() => aiFileRef.current?.click()}><Upload size={16} /> 导入结构化偏好方案</button>
        </section>
        <label><span>结构化偏好内容（高级）</span><textarea rows={14} value={aiPatchText} onChange={(event) => updateAiPatchText(event.target.value)} spellCheck={false} /></label>
      </div>
      <div className="preference-ai-policy"><ShieldCheck size={17} /><p><strong>严格修改范围</strong>未知字段会使整份提议被拒绝；智能助手不能修改身份、联系方式、学历、技能、论文、项目或工作经历。</p></div>
      <footer className="preference-ai-actions"><button className="primary" disabled={Boolean(busy)} onClick={() => void previewAiPatch()}><FileJson size={16} />{busy === "draft" ? "正在生成…" : "生成差异与影响预览"}</button></footer>
    </section>

    <section id="preference-panel-history" className="panel preference-history-panel" role="tabpanel" hidden={activeTab !== "history"}>
      <div className="panel-title"><div><span>偏好修改记录</span><small>保留版本、修改方式和撤销能力，避免误覆盖</small></div><History size={20} /></div>
      <div className="preference-history-actions">
        <span>当前第 {preferenceSnapshot.version} 版</span>
        <button className="secondary danger-outline" disabled={!preferenceSnapshot.undo.available || Boolean(busy)} onClick={() => void undoPrevious()}><Undo2 size={16} />{busy === "undo" ? "正在撤销…" : preferenceSnapshot.undo.available ? `一键撤销至第 ${preferenceSnapshot.undo.targetVersion} 版` : "暂无可撤销版本"}</button>
      </div>
      {preferenceSnapshot.history.length ? <ol className="preference-history-list">
        {preferenceSnapshot.history.map((item) => <li key={item.historyId}>
          <span>第 {item.version} 版</span><div><strong>{item.action === "undo" ? "撤销并恢复偏好" : "更新偏好"}</strong><small>{formatTimestamp(item.createdAt)} · {preferenceActorLabel(item.actor)} · {preferenceSourceLabel(item.source)}</small></div><details><summary>技术记录</summary><code>{item.preferenceFingerprint.slice(0, 10)}…</code></details>
        </li>)}
      </ol> : <div className="preference-empty"><History size={24} /><strong>尚无偏好历史</strong><p>首次应用后会在这里记录版本、来源和操作者。</p></div>}
    </section>

    {preview && <section className="panel preference-diff-panel" ref={previewRef} tabIndex={-1} aria-label="偏好草稿差异与影响">
      <div className="panel-title"><div><span>应用前确认</span><small>草稿 {preview.draftId} · {preferenceActorLabel(preview.actor)}提议 · {preferenceSourceLabel(preview.source)}</small></div><FileJson size={20} /></div>
      <div className="preference-impact-summary">
        <div><strong>{preview.diff.length}</strong><span>个字段变化</span></div>
        <div><strong>{preview.impact.affectedJobCount}</strong><span>个岗位受影响</span></div>
        <div><strong>{preview.impact.opportunityIds.length}</strong><span>个岗位进入当前重评估范围</span></div>
      </div>
      {preview.diff.length ? <div className="preference-diff-list">
        {preview.diff.map((item) => <article key={item.field}>
          <strong>{FIELD_LABELS[item.field]}</strong>
          <div><span>修改前</span><p>{formatPreferenceValue(item.before)}</p></div>
          <div><span>修改后</span><p>{formatPreferenceValue(item.after)}</p></div>
        </article>)}
      </div> : <div className="preference-empty"><CheckCircle2 size={24} /><strong>没有实际变化</strong><p>这份草稿不会产生新版本。</p></div>}
      <details className="preference-impact-details">
        <summary>查看重评估岗位范围</summary>
        <p>范围：当前工作区中的岗位</p>
        <ul>{preview.impact.opportunityIds.map((id) => <li key={id}>{id}</li>)}</ul>
      </details>
      <label className="preference-authorization-note"><span>本次授权说明（可选）</span><textarea rows={2} maxLength={1000} value={authorizationNote} onChange={(event) => setAuthorizationNote(event.target.value)} placeholder="例如：本人核对了城市、薪资和工作方式变化" /></label>
      <footer className="preference-apply-actions">
        <button className="secondary" disabled={Boolean(busy)} onClick={() => setPreview(null)}>返回修改</button>
        <button className="primary" disabled={!preview.canApply || Boolean(busy)} onClick={() => void applyPreview()}><CheckCircle2 size={16} />{busy === "apply" ? "正在应用并重评估…" : "本人确认并应用这份提案"}</button>
      </footer>
    </section>}

    {audit && <section className={`preference-audit-result ${assessmentRefresh?.failedCount ? "has-warning" : ""}`} role="status">
      <CheckCircle2 size={18} /><div><strong>偏好操作已写入审计</strong><p>{audit.auditId} · {preferenceActorLabel(audit.actor)} · {preferenceSourceLabel(audit.source)} · {formatTimestamp(audit.createdAt)}</p>{assessmentRefresh && <small>岗位重评估：成功 {assessmentRefresh.refreshedCount}，失败 {assessmentRefresh.failedCount}{assessmentRefresh.failedCount ? "；失败项保持待刷新，不伪装成最新结论" : ""}</small>}</div>
    </section>}
  </div>;
}
