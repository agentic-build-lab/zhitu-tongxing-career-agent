import {
  AlertTriangle,
  CheckCircle2,
  Clock3,
  Database,
  Laptop,
  LoaderCircle,
  LockKeyhole,
  MapPin,
  Navigation,
  RefreshCw,
  Route,
  Save,
  Search,
  ShieldCheck,
} from "lucide-react";
import {
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  assessCandidateCommute,
  CandidateApiError,
  grantCandidateLocationStorageAuthorization,
  grantCandidateRouteAuthorization,
  loadCandidateLocationPreferences,
  revokeCandidateLocationStorageAuthorization,
  revokeCandidateRouteAuthorization,
  saveCandidateCommutePreference,
  saveCandidateLocationAnchor,
  saveCandidatePrivateLocationValue,
  saveCandidatePreferredRegion,
  saveCandidateRecruitmentProcessPreference,
} from "../api";
import type {
  AdministrativeDivisionRef,
  CandidateCommuteAssessment,
  CandidateInterviewMode,
  CandidateInterviewTimePeriod,
  CandidateLocationAnchorPublicInput,
  CandidateLocationPreferencesSnapshot,
  CandidateLocationPrecision,
  CandidateOnsiteTravelWillingness,
  CandidatePrivateLocationPrecision,
  CandidateTransportMode,
  CandidateWrittenTestType,
} from "../api";
import {
  CANDIDATE_DIVISION_CATALOG,
  candidateDivisionChildren,
  candidateDivisionEntry,
  CANDIDATE_DIVISION_CATALOG_METADATA,
} from "../candidate_division_catalog";
import {
  candidateLocationDemoSnapshot,
  candidateUnavailableCommuteDemo,
} from "../candidate_location_demo";
import type { Opportunity } from "../types";
import {
  CandidatePrivateLocationDrawer,
} from "./candidate_private_location_drawer";

type Notify = (message: string, tone?: "success" | "error" | "info") => void;
type EditorTab = "recruitment" | "location";
type LoadState = "loading" | "ready" | "error";

export interface CandidateRecruitmentLocationEditorProps {
  live: boolean;
  opportunities: Opportunity[];
  notify: Notify;
  loadSnapshot?: () => Promise<CandidateLocationPreferencesSnapshot>;
}

const INTERVIEW_MODE_OPTIONS: Array<{ value: CandidateInterviewMode; label: string; hint: string }> = [
  { value: "online", label: "线上", hint: "视频或电话面试" },
  { value: "onsite", label: "线下", hint: "到公司或指定地点" },
  { value: "hybrid", label: "混合", hint: "线上与线下组合" },
];

const WRITTEN_TEST_OPTIONS: Array<{ value: CandidateWrittenTestType; label: string }> = [
  { value: "coding", label: "在线编程" },
  { value: "take_home", label: "带回家作业" },
  { value: "aptitude", label: "能力测评" },
  { value: "case_study", label: "案例分析" },
  { value: "domain_knowledge", label: "领域知识" },
  { value: "other", label: "其他" },
];

const TRANSPORT_OPTIONS: Array<{ value: CandidateTransportMode; label: string }> = [
  { value: "public_transit", label: "公共交通" },
  { value: "walking", label: "步行" },
  { value: "bicycle", label: "骑行" },
  { value: "driving", label: "驾车" },
  { value: "ride_hailing", label: "网约车" },
];

const PRECISION_LABELS: Record<CandidateLocationPrecision, string> = {
  country: "国家",
  province: "省级",
  city: "市级",
  district: "区县",
  county: "区县",
  station: "地铁站",
  landmark: "地标",
  exact: "详细地址",
};

const REASON_LABELS: Record<string, string> = {
  provider_unavailable: "未配置可用路线提供方",
  address_insufficient: "岗位地址精度不足",
  route_authorization_required: "尚未授权路线提供方",
  route_authorization_revoked: "路线授权已撤销",
  provider_mismatch: "授权与当前提供方不匹配",
  precision_not_authorized: "当前位置精度未获授权",
  unsupported_transport_mode: "提供方不支持所选交通方式",
  provider_error: "路线提供方暂时不可用",
  administrative_only: "仅能进行行政区匹配",
  straight_line_only: "仅有直线距离，不能换算路程时间",
};

const PRECISION_RANK: Record<CandidateLocationPrecision, number> = {
  country: 0,
  province: 1,
  city: 2,
  district: 3,
  county: 3,
  station: 4,
  landmark: 4,
  exact: 5,
};

function toggleValue<T>(values: T[], value: T) {
  return values.includes(value)
    ? values.filter((item) => item !== value)
    : [...values, value];
}

function formatAuthorizationTime(value: string) {
  if (!value) return "未记录";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "未记录";
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

function regionSummary(refs: Array<AdministrativeDivisionRef | null>) {
  const names = refs.map((item) => item?.name.trim()).filter(Boolean);
  return Array.from(new Set(names)).join(" · ") || "未设置行政区";
}

function administrativeAssessment(
  opportunityId: string,
  reason: "address_insufficient" | "route_authorization_required",
  transportMode: CandidateTransportMode = "public_transit",
): CandidateCommuteAssessment {
  return {
    assessmentId: `demo_commute_${Date.now()}`,
    profileId: "primary",
    opportunityId,
    state: "administrative",
    transportMode,
    oneWayMinutesRange: null,
    straightLineKm: null,
    providerName: "",
    confidence: "unknown",
    meetsPreference: null,
    annualCommuteHoursRange: null,
    reasonCodes: [reason, "administrative_only"],
    createdAt: new Date().toISOString(),
  };
}

function CandidateCommuteResult({ assessment }: { assessment: CandidateCommuteAssessment | null }) {
  if (!assessment) {
    return <div className="candidate-commute-empty">
      <Navigation size={20} />
      <div><strong>还没有通勤评估</strong><p>选择岗位后可检查可用精度；没有可靠路线时只显示降级状态。</p></div>
    </div>;
  }
  const routeMinutes = assessment.state === "route" && assessment.oneWayMinutesRange
    ? `${assessment.oneWayMinutesRange.min}–${assessment.oneWayMinutesRange.max} 分钟`
    : null;
  const resultLabel = routeMinutes
    || (assessment.state === "straight_line" && assessment.straightLineKm !== null
      ? `${assessment.straightLineKm.toFixed(1)} 公里直线距离`
      : assessment.state === "administrative"
        ? "仅行政区级匹配，通勤时长未知"
        : "通勤未知");
  return <article className={`candidate-commute-result state-${assessment.state}`} aria-live="polite">
    <header><span>{routeMinutes ? <Clock3 size={17} /> : <AlertTriangle size={17} />}{resultLabel}</span><em>{assessment.confidence === "unknown" ? "未知置信度" : `${assessment.confidence} 置信度`}</em></header>
    {assessment.state === "straight_line" && <p>直线距离不是道路距离，系统不会据此推算分钟数。</p>}
    {assessment.state !== "route" && <p>当前结果未经过路线提供方计算，因此不会展示或承诺通勤分钟数。</p>}
    <ul>{assessment.reasonCodes.map((reason) => <li key={reason}>{REASON_LABELS[reason] || reason}</li>)}</ul>
  </article>;
}

export function CandidateRecruitmentLocationEditor({
  live,
  opportunities,
  notify,
  loadSnapshot,
}: CandidateRecruitmentLocationEditorProps) {
  const [activeTab, setActiveTab] = useState<EditorTab>("recruitment");
  const [loadState, setLoadState] = useState<LoadState>(live ? "loading" : "ready");
  const [loadError, setLoadError] = useState("");
  const [reloadToken, setReloadToken] = useState(0);
  const [snapshot, setSnapshot] = useState<CandidateLocationPreferencesSnapshot | null>(
    live ? null : candidateLocationDemoSnapshot,
  );
  const [interviewModes, setInterviewModes] = useState<CandidateInterviewMode[]>(
    candidateLocationDemoSnapshot.recruitmentProcessPreference?.interviewModes || [],
  );
  const [maxInterviewRounds, setMaxInterviewRounds] = useState(4);
  const [acceptsWrittenTest, setAcceptsWrittenTest] = useState<boolean | null>(null);
  const [writtenTestTypes, setWrittenTestTypes] = useState<CandidateWrittenTestType[]>(["coding", "take_home"]);
  const [takeHomeMaxMinutes, setTakeHomeMaxMinutes] = useState(180);
  const [onsiteTravelWillingness, setOnsiteTravelWillingness] = useState<CandidateOnsiteTravelWillingness>("unknown");
  const [interviewAutoSchedulingEnabled, setInterviewAutoSchedulingEnabled] = useState(false);
  const [interviewWeekdays, setInterviewWeekdays] = useState<number[]>([1, 2, 3, 4, 5]);
  const [interviewStartTime, setInterviewStartTime] = useState("08:00");
  const [interviewEndTime, setInterviewEndTime] = useState("22:00");
  const [interviewPreferredTimePeriods, setInterviewPreferredTimePeriods] = useState<CandidateInterviewTimePeriod[]>(["morning", "afternoon"]);
  const [interviewDefaultDurationMinutes, setInterviewDefaultDurationMinutes] = useState(60);
  const [interviewMinimumGapMinutes, setInterviewMinimumGapMinutes] = useState(120);
  const [interviewMaxPerDay, setInterviewMaxPerDay] = useState(1);
  const [separateOnsiteLocationsByDay, setSeparateOnsiteLocationsByDay] = useState(true);
  const [provinceCatalogId, setProvinceCatalogId] = useState("province_11");
  const [cityCatalogId, setCityCatalogId] = useState("city_1101");
  const [districtCatalogId, setDistrictCatalogId] = useState("district_beijing_haidian");
  const [regionSearch, setRegionSearch] = useState("");
  const [locationPrecision, setLocationPrecision] = useState<"district" | "county" | CandidatePrivateLocationPrecision>("district");
  const [acceptsRemote, setAcceptsRemote] = useState(true);
  const [storageGrantPrecision, setStorageGrantPrecision] = useState<CandidateLocationPrecision>("district");
  const [maxOneWayMinutes, setMaxOneWayMinutes] = useState(60);
  const [transportModes, setTransportModes] = useState<CandidateTransportMode[]>(["public_transit", "walking"]);
  const [maxTransfers, setMaxTransfers] = useState(2);
  const [onsiteDaysPerWeek, setOnsiteDaysPerWeek] = useState<number | null>(null);
  const [selectedOpportunityId, setSelectedOpportunityId] = useState(opportunities[0]?.id || "");
  const [selectedRouteTransport, setSelectedRouteTransport] = useState<CandidateTransportMode>("public_transit");
  const [routeOriginSelection, setRouteOriginSelection] = useState("one_time");
  const [assessment, setAssessment] = useState<CandidateCommuteAssessment | null>(null);
  const [drawer, setDrawer] = useState<{
    mode: "save" | "one_time";
    precision: CandidatePrivateLocationPrecision;
    providerName: string;
  } | null>(null);
  const [privateBusy, setPrivateBusy] = useState(false);
  const [savingAction, setSavingAction] = useState("");
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      if (!live) {
        setSnapshot(candidateLocationDemoSnapshot);
        setLoadState("ready");
        setLoadError("");
        return;
      }
      setLoadState("loading");
      setLoadError("");
      try {
        const nextSnapshot = await (loadSnapshot
          ? loadSnapshot()
          : loadCandidateLocationPreferences());
        if (cancelled) return;
        setSnapshot(nextSnapshot);
        setLoadState("ready");
      } catch {
        if (cancelled) return;
        setSnapshot(null);
        setLoadState("error");
        setLoadError("位置与招聘流程偏好加载失败。未读取精确地址，请检查本地服务后重试。");
      }
    };
    void load();
    return () => { cancelled = true; };
  }, [live, loadSnapshot, reloadToken]);

  useEffect(() => {
    const recruitment = snapshot?.recruitmentProcessPreference;
    if (recruitment) {
      setInterviewModes(recruitment.interviewModes);
      setMaxInterviewRounds(recruitment.maxInterviewRounds);
      setAcceptsWrittenTest(recruitment.acceptsWrittenTest);
      setWrittenTestTypes(recruitment.writtenTestTypes);
      setTakeHomeMaxMinutes(recruitment.takeHomeMaxMinutes);
      setOnsiteTravelWillingness(recruitment.onsiteTravelWillingness);
      setInterviewAutoSchedulingEnabled(recruitment.interviewAutoSchedulingEnabled);
      setInterviewWeekdays([...new Set(recruitment.interviewAvailabilityWindows.map((item) => item.weekday))]);
      setInterviewStartTime(recruitment.interviewAvailabilityWindows[0]?.startTime || "08:00");
      setInterviewEndTime(recruitment.interviewAvailabilityWindows[0]?.endTime || "22:00");
      setInterviewPreferredTimePeriods(recruitment.interviewPreferredTimePeriods);
      setInterviewDefaultDurationMinutes(recruitment.interviewDefaultDurationMinutes);
      setInterviewMinimumGapMinutes(recruitment.interviewMinimumGapMinutes);
      setInterviewMaxPerDay(recruitment.interviewMaxPerDay);
      setSeparateOnsiteLocationsByDay(recruitment.separateOnsiteLocationsByDay);
    }
    const commute = snapshot?.commutePreference;
    if (commute) {
      setMaxOneWayMinutes(commute.maxOneWayMinutes);
      setTransportModes(commute.transportModes);
      setMaxTransfers(commute.maxTransfers);
      setOnsiteDaysPerWeek(commute.onsiteDaysPerWeek);
    }
    const preferredRegion = snapshot?.preferredRegions[0];
    if (preferredRegion) setAcceptsRemote(preferredRegion.acceptsRemote);
  }, [snapshot]);

  const availableProviders = useMemo(
    () => snapshot?.providerCapabilities.filter((item) => item.available) || [],
    [snapshot],
  );
  const activeStorageAuthorization = useMemo(
    () => snapshot?.authorizations.locationStorage.find((item) => item.status === "granted") || null,
    [snapshot],
  );
  const activeRouteAuthorization = useMemo(
    () => snapshot?.authorizations.route.find((item) => item.status === "granted") || null,
    [snapshot],
  );
  const provinces = candidateDivisionChildren("country_cn");
  const cities = candidateDivisionChildren(provinceCatalogId);
  const districts = candidateDivisionChildren(cityCatalogId);
  const regionSearchMatches = useMemo(() => {
    const query = regionSearch.trim().toLocaleLowerCase("zh-CN");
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
            .filter((value, index, values) => values.indexOf(value) === index)
            .join(" · "),
        };
      });
  }, [regionSearch]);
  const selectedOpportunity = opportunities.find((item) => item.id === selectedOpportunityId) || null;
  const selectedSavedAnchorId = routeOriginSelection.startsWith("saved:")
    ? routeOriginSelection.slice("saved:".length)
    : "";
  const selectedSavedAnchor = snapshot?.candidateLocationAnchors.find(
    (item) => item.anchorId === selectedSavedAnchorId,
  ) || null;
  const writeDisabled = loadState !== "ready" || !snapshot || Boolean(savingAction);

  const liveMutation = async (
    actionLabel: string,
    operation: () => Promise<CandidateLocationPreferencesSnapshot>,
    successMessage: string,
  ) => {
    setSavingAction(actionLabel);
    try {
      const nextSnapshot = await operation();
      setSnapshot(nextSnapshot);
      notify(successMessage, "success");
      return nextSnapshot;
    } catch (error) {
      if (error instanceof CandidateApiError && error.status === 409) {
        notify("数据已在另一处更新，请重新加载后再保存。", "error");
      } else {
        notify(`${actionLabel}失败。未改变现有数据，请检查本地服务后重试。`, "error");
      }
      return null;
    } finally {
      setSavingAction("");
    }
  };

  const switchTab = (tab: EditorTab, index: number) => {
    setActiveTab(tab);
    tabRefs.current[index]?.focus();
  };

  const handleTabKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const nextIndex = event.key === "ArrowRight" ? (index + 1) % 2 : (index + 1) % 2;
    switchTab(nextIndex === 0 ? "recruitment" : "location", nextIndex);
  };

  const saveRecruitment = async () => {
    if (!snapshot || writeDisabled) return;
    if (!interviewModes.length) {
      notify("至少选择一种面试方式。", "error");
      return;
    }
    if (acceptsWrittenTest === true && !writtenTestTypes.length) {
      notify("接受笔试时，请至少选择一种笔试类型。", "error");
      return;
    }
    if (interviewAutoSchedulingEnabled && !interviewWeekdays.length) {
      notify("启用自动安排面试前，请至少选择一个可用工作日。", "error");
      return;
    }
    if (interviewAutoSchedulingEnabled && interviewStartTime >= interviewEndTime) {
      notify("面试可用时段的结束时间必须晚于开始时间。", "error");
      return;
    }
    const interviewAvailabilityWindows = interviewWeekdays
      .slice()
      .sort((left, right) => left - right)
      .map((weekday) => ({
        weekday,
        startTime: interviewStartTime,
        endTime: interviewEndTime,
      }));
    if (live) {
      await liveMutation(
        "保存招聘流程偏好",
        () => saveCandidateRecruitmentProcessPreference({
          expectedVersion: snapshot.recruitmentProcessPreference?.version || 0,
          expectedFingerprint: snapshot.fingerprints.recruitmentProcess,
          preference: {
            interviewModes,
            maxInterviewRounds,
            acceptsWrittenTest,
            writtenTestTypes: acceptsWrittenTest === true ? writtenTestTypes : [],
            takeHomeMaxMinutes: acceptsWrittenTest === true ? takeHomeMaxMinutes : 0,
            onsiteTravelWillingness,
            interviewAutoSchedulingEnabled,
            interviewTimezone: "Asia/Shanghai",
            interviewAvailabilityWindows,
            interviewPreferredTimePeriods,
            interviewDefaultDurationMinutes,
            interviewMinimumGapMinutes,
            interviewMaxPerDay,
            separateOnsiteLocationsByDay,
          },
        }),
        "招聘流程偏好已保存。",
      );
      return;
    }
    const now = new Date().toISOString();
    setSnapshot({
      ...snapshot,
      recruitmentProcessPreference: {
        profileId: snapshot.profileId,
        version: (snapshot.recruitmentProcessPreference?.version || 0) + 1,
        interviewModes,
        maxInterviewRounds,
        acceptsWrittenTest,
        writtenTestTypes: acceptsWrittenTest === true ? writtenTestTypes : [],
        takeHomeMaxMinutes: acceptsWrittenTest === true ? takeHomeMaxMinutes : 0,
        onsiteTravelWillingness,
        interviewAutoSchedulingEnabled,
        interviewTimezone: "Asia/Shanghai",
        interviewAvailabilityWindows,
        interviewPreferredTimePeriods,
        interviewDefaultDurationMinutes,
        interviewMinimumGapMinutes,
        interviewMaxPerDay,
        separateOnsiteLocationsByDay,
        actor: "user",
        source: "strategy",
        createdAt: now,
      },
    });
    notify("演示招聘流程偏好已在当前内存会话中更新。", "success");
  };

  const officialRegion = () => {
    const country = candidateDivisionEntry("country_cn")?.division || null;
    const province = candidateDivisionEntry(provinceCatalogId)?.division || null;
    const city = candidateDivisionEntry(cityCatalogId)?.division || null;
    const district = candidateDivisionEntry(districtCatalogId)?.division || null;
    return { country, province, city, district, county: null };
  };

  const publicAnchorInput = (): CandidateLocationAnchorPublicInput | null => {
    const refs = officialRegion();
    if (!refs || (!refs.district && !refs.county)) {
      notify("请选择省、市和区县；普通用户不需要填写行政代码。", "error");
      return null;
    }
    // The public administrative endpoint accepts at most county precision.
    // Station/landmark/exact precision is derived only after the dedicated
    // private endpoint succeeds; never leak that private intent into this DTO.
    const administrativePrecision = refs.county ? "county" : "district";
    return {
      label: "常用出发位置",
      ...refs,
      savedPrecision: locationPrecision === "district" || locationPrecision === "county"
        ? locationPrecision
        : administrativePrecision,
    };
  };

  const persistPublicAnchor = async (hasPrivateLocation?: boolean) => {
    if (!snapshot) return null;
    const anchorInput = publicAnchorInput();
    if (!anchorInput) return null;
    const existing = snapshot.candidateLocationAnchors[0];
    if (live) {
      return liveMutation(
        "保存公开位置档案",
        () => saveCandidateLocationAnchor({
          expectedFingerprint: snapshot.fingerprints.locationAnchors,
          expectedVersion: existing?.version,
          anchorId: existing?.anchorId,
          anchor: anchorInput,
        }),
        hasPrivateLocation ? "公开位置档案已准备。" : "行政区位置已保存。",
      );
    }
    const now = new Date().toISOString();
    const nextSnapshot: CandidateLocationPreferencesSnapshot = {
      ...snapshot,
      candidateLocationAnchors: [{
        anchorId: existing?.anchorId || "demo_location_anchor_primary",
        profileId: snapshot.profileId,
        version: (existing?.version || 0) + 1,
        label: "常用出发位置",
        country: anchorInput.country,
        province: anchorInput.province,
        city: anchorInput.city,
        district: anchorInput.district,
        county: anchorInput.county,
        savedPrecision: locationPrecision,
        hasPrivateLocation: hasPrivateLocation ?? existing?.hasPrivateLocation ?? false,
        actor: "user",
        source: "strategy",
        createdAt: now,
      }],
    };
    setSnapshot(nextSnapshot);
    return nextSnapshot;
  };

  const saveLocation = async () => {
    if (writeDisabled || !snapshot) return;
    if (locationPrecision === "station" || locationPrecision === "landmark" || locationPrecision === "exact") {
      if (!activeStorageAuthorization || PRECISION_RANK[activeStorageAuthorization.maxPrecision] < PRECISION_RANK[locationPrecision]) {
        notify(`请先明确授权本机保存${PRECISION_LABELS[locationPrecision]}精度。`, "error");
        return;
      }
      const refs = officialRegion();
      if (!refs || (!refs.district && !refs.county)) {
        notify("请先补全省、市、区县，再打开私密位置抽屉。", "error");
        return;
      }
      setDrawer({ mode: "save", precision: locationPrecision, providerName: "本机职业代理" });
      return;
    }
    const saved = await persistPublicAnchor();
    if (saved && !live) notify("演示行政区位置已在当前内存会话中更新。", "success");
  };

  const savePreferredRegion = async () => {
    if (writeDisabled || !snapshot) return;
    const refs = officialRegion();
    if (!refs || (!refs.district && !refs.county)) {
      notify("请先补全省、市、区县，再保存意向工作地区。", "error");
      return;
    }
    const existing = snapshot.preferredRegions[0];
    if (live) {
      await liveMutation(
        "保存意向工作地区",
        () => saveCandidatePreferredRegion({
          expectedFingerprint: snapshot.fingerprints.preferredRegions,
          expectedVersion: existing?.version,
          regionId: existing?.regionId,
          region: {
            ...refs,
            priority: existing?.priority || 1,
            acceptsRemote,
          },
        }),
        "意向工作地区已保存。",
      );
      return;
    }
    const now = new Date().toISOString();
    setSnapshot({
      ...snapshot,
      preferredRegions: [{
        regionId: existing?.regionId || "demo_preferred_region_primary",
        profileId: snapshot.profileId,
        version: (existing?.version || 0) + 1,
        ...refs,
        priority: existing?.priority || 1,
        acceptsRemote,
        actor: "user",
        source: "strategy",
        createdAt: now,
      }],
    });
    notify("演示意向工作地区已在当前内存会话中更新。", "success");
  };

  const grantStorageAuthorization = async () => {
    if (!snapshot || writeDisabled) return;
    if (live) {
      await liveMutation(
        "更新本地保存授权",
        () => grantCandidateLocationStorageAuthorization({
          maxPrecision: storageGrantPrecision,
          purpose: "仅在本机保存求职出发位置，用于岗位筛选与本人发起的通勤判断",
        }),
        "本地保存授权已更新。",
      );
      return;
    }
    const now = new Date().toISOString();
    const previous = snapshot.authorizations.locationStorage.map((item) => item.status === "granted"
      ? { ...item, status: "revoked" as const, revokedAt: now, purgedAt: now }
      : item);
    setSnapshot({
      ...snapshot,
      authorizations: {
        ...snapshot.authorizations,
        locationStorage: [...previous, {
          authorizationId: `demo_location_storage_${Date.now()}`,
          profileId: snapshot.profileId,
          maxPrecision: storageGrantPrecision,
          purpose: "仅在本机保存求职出发位置，用于岗位筛选与本人发起的通勤判断",
          status: "granted",
          grantedAt: now,
          revokedAt: "",
          purgedAt: "",
        }],
      },
    });
    notify("演示本地保存授权已更新；未写入浏览器持久化存储。", "success");
  };

  const revokeStorageAuthorization = async () => {
    if (!snapshot || !activeStorageAuthorization || writeDisabled) return;
    if (live) {
      await liveMutation(
        "撤销本地保存授权",
        () => revokeCandidateLocationStorageAuthorization(activeStorageAuthorization.authorizationId),
        "本地保存授权已撤销，私密位置清除已提交。",
      );
      return;
    }
    const now = new Date().toISOString();
    setSnapshot({
      ...snapshot,
      candidateLocationAnchors: snapshot.candidateLocationAnchors.map((item) => ({ ...item, hasPrivateLocation: false })),
      authorizations: {
        ...snapshot.authorizations,
        locationStorage: snapshot.authorizations.locationStorage.map((item) => item.authorizationId === activeStorageAuthorization.authorizationId
          ? { ...item, status: "revoked" as const, revokedAt: now, purgedAt: now }
          : item),
      },
    });
    notify("演示授权已撤销，并标记私密位置已清除。", "success");
  };

  const grantRouteAuthorization = async () => {
    if (!snapshot || writeDisabled) return;
    const provider = availableProviders[0];
    if (!provider) {
      notify("当前没有可授权的路线提供方。", "info");
      return;
    }
    if (live) {
      await liveMutation(
        "创建路线提供方授权",
        () => grantCandidateRouteAuthorization({
          providerName: provider.providerName,
          maxPrecision: provider.maxPrecision,
          purpose: "仅在本人发起时向指定提供方请求单次通勤路线",
        }),
        "路线提供方授权已创建。",
      );
      return;
    }
    const now = new Date().toISOString();
    setSnapshot({
      ...snapshot,
      authorizations: {
        ...snapshot.authorizations,
        route: [...snapshot.authorizations.route, {
          authorizationId: `demo_route_authorization_${Date.now()}`,
          profileId: snapshot.profileId,
          providerName: provider.providerName,
          maxPrecision: provider.maxPrecision,
          purpose: "仅在本人发起时向指定提供方请求单次通勤路线",
          singleUse: true,
          status: "granted",
          grantedAt: now,
          consumedAt: "",
          revokedAt: "",
        }],
      },
    });
    notify("演示路线授权已创建，仅限一次性路线请求。", "success");
  };

  const revokeRouteAuthorization = async () => {
    if (!snapshot || !activeRouteAuthorization || writeDisabled) return;
    if (live) {
      await liveMutation(
        "撤销路线提供方授权",
        () => revokeCandidateRouteAuthorization(activeRouteAuthorization.authorizationId),
        "路线提供方授权已撤销。",
      );
      return;
    }
    const now = new Date().toISOString();
    setSnapshot({
      ...snapshot,
      authorizations: {
        ...snapshot.authorizations,
        route: snapshot.authorizations.route.map((item) => item.authorizationId === activeRouteAuthorization.authorizationId
          ? { ...item, status: "revoked" as const, revokedAt: now }
          : item),
      },
    });
    notify("演示路线授权已撤销。", "success");
  };

  const saveCommute = async () => {
    if (!snapshot || writeDisabled) return;
    if (!transportModes.length) {
      notify("至少选择一种通勤方式。", "error");
      return;
    }
    if (live) {
      await liveMutation(
        "保存通勤偏好",
        () => saveCandidateCommutePreference({
          expectedVersion: snapshot.commutePreference?.version || 0,
          expectedFingerprint: snapshot.fingerprints.commute,
          preference: {
            nearbySearchEnabled: true,
            maxOneWayMinutes,
            transportModes,
            maxTransfers,
            onsiteDaysPerWeek,
            commuteWeight: Math.round(snapshot.commutePreference?.commuteWeight ?? 25),
          },
        }),
        "通勤偏好已保存。",
      );
      return;
    }
    const now = new Date().toISOString();
    setSnapshot({
      ...snapshot,
      commutePreference: {
        profileId: snapshot.profileId,
        version: (snapshot.commutePreference?.version || 0) + 1,
        nearbySearchEnabled: true,
        maxOneWayMinutes,
        transportModes,
        maxTransfers,
        onsiteDaysPerWeek,
        commuteWeight: Math.round(snapshot.commutePreference?.commuteWeight ?? 25),
        actor: "user",
        source: "strategy",
        createdAt: now,
      },
    });
    notify("演示通勤偏好已在当前内存会话中更新。", "success");
  };

  const assessCommute = async () => {
    if (!selectedOpportunity) {
      notify("请先选择一个岗位。", "error");
      return;
    }
    if (live) {
      if (availableProviders.length && activeRouteAuthorization && routeOriginSelection === "one_time") {
        setDrawer({
          mode: "one_time",
          precision: activeRouteAuthorization.maxPrecision,
          providerName: activeRouteAuthorization.providerName,
        });
        return;
      }
      setSavingAction("检查通勤");
      try {
        const nextAssessment = await assessCandidateCommute({
          opportunityId: selectedOpportunity.id,
          request: {
            transportMode: selectedRouteTransport,
            ...(activeRouteAuthorization
              ? {
                routeAuthorizationId: activeRouteAuthorization.authorizationId,
                ...(selectedSavedAnchor
                  ? { useSavedOrigin: true, anchorId: selectedSavedAnchor.anchorId }
                  : {}),
              }
              : {}),
          },
        });
        setAssessment(nextAssessment);
      } catch {
        notify("通勤检查失败。未发送新的精确位置，请稍后重试。", "error");
      } finally {
        setSavingAction("");
      }
      return;
    }
    if (!availableProviders.length) {
      setAssessment({
        ...candidateUnavailableCommuteDemo(selectedOpportunity.id),
        transportMode: selectedRouteTransport,
      });
      notify("没有路线提供方，已降级为行政区级结果；不展示虚假分钟数。", "info");
      return;
    }
    if (!activeRouteAuthorization) {
      setAssessment(administrativeAssessment(selectedOpportunity.id, "route_authorization_required", selectedRouteTransport));
      notify("尚未授权路线提供方，已降级为行政区级结果。", "info");
      return;
    }
    if (routeOriginSelection === "one_time") {
      setDrawer({
        mode: "one_time",
        precision: activeRouteAuthorization.maxPrecision,
        providerName: activeRouteAuthorization.providerName,
      });
      return;
    }
    if (!selectedSavedAnchor?.hasPrivateLocation) {
      setAssessment(administrativeAssessment(selectedOpportunity.id, "address_insufficient", selectedRouteTransport));
      notify("所选锚点只有行政区信息，通勤时长保持未知。", "info");
      return;
    }
    if (!selectedOpportunity.city.trim()) {
      setAssessment(administrativeAssessment(selectedOpportunity.id, "address_insufficient", selectedRouteTransport));
      notify("岗位地址精度不足，通勤时长保持未知。", "info");
      return;
    }
    setAssessment(administrativeAssessment(selectedOpportunity.id, "address_insufficient", selectedRouteTransport));
    notify("演示模式没有真实路线提供方结果，通勤时长保持未知。", "info");
  };

  const confirmPrivateLocation = async ({
    precision,
    privateText,
  }: {
    precision: CandidatePrivateLocationPrecision;
    privateText: string;
  }) => {
    if (!drawer || !snapshot) throw new Error("private_location_context_unavailable");
    setPrivateBusy(true);
    try {
      if (drawer.mode === "save") {
        if (live) {
          const anchorInput = publicAnchorInput();
          if (!anchorInput || !activeStorageAuthorization) {
            throw new Error("private_location_authorization_unavailable");
          }
          const existing = snapshot.candidateLocationAnchors[0];
          const publicSnapshot = await saveCandidateLocationAnchor({
            expectedFingerprint: snapshot.fingerprints.locationAnchors,
            expectedVersion: existing?.version,
            anchorId: existing?.anchorId,
            anchor: anchorInput,
          });
          setSnapshot(publicSnapshot);
          const savedAnchor = publicSnapshot.candidateLocationAnchors.find(
            (item) => item.anchorId === existing?.anchorId,
          ) || publicSnapshot.candidateLocationAnchors[0];
          const storageAuthorization = publicSnapshot.authorizations.locationStorage.find(
            (item) => item.authorizationId === activeStorageAuthorization.authorizationId && item.status === "granted",
          ) || publicSnapshot.authorizations.locationStorage.find((item) => item.status === "granted");
          if (!savedAnchor || !storageAuthorization) {
            throw new Error("private_location_context_unavailable");
          }
          const privateValue = precision === "station"
            ? { stationText: privateText }
            : precision === "landmark"
              ? { landmarkText: privateText }
              : { addressText: privateText };
          const privateSnapshot = await saveCandidatePrivateLocationValue({
            anchorId: savedAnchor.anchorId,
            value: {
              expectedAnchorVersion: savedAnchor.version,
              storageAuthorizationId: storageAuthorization.authorizationId,
              precision,
              ...privateValue,
            },
          });
          setSnapshot(privateSnapshot);
          notify("私密位置已保存到专用本机存储；页面不会回显原文。", "success");
        } else {
          const saved = await persistPublicAnchor(true);
          if (!saved) throw new Error("public_anchor_invalid");
          notify(`演示${PRECISION_LABELS[precision]}已标记为本机私密值；页面不保存或回显原文。`, "success");
        }
      } else {
        if (!selectedOpportunity) throw new Error("opportunity_missing");
        if (live) {
          if (!activeRouteAuthorization) throw new Error("route_authorization_unavailable");
          const oneTimeOrigin = precision === "station"
            ? { precision, stationText: privateText }
            : precision === "landmark"
              ? { precision, landmarkText: privateText }
              : { precision, addressText: privateText };
          const nextAssessment = await assessCandidateCommute({
            opportunityId: selectedOpportunity.id,
            request: {
              routeAuthorizationId: activeRouteAuthorization.authorizationId,
              transportMode: selectedRouteTransport,
              oneTimeOrigin,
            },
          });
          setAssessment(nextAssessment);
          const refreshedSnapshot = await loadCandidateLocationPreferences();
          setSnapshot(refreshedSnapshot);
          notify("一次性起点已用于本次路线请求并从前端内存释放。", "success");
        } else {
          setAssessment(administrativeAssessment(selectedOpportunity.id, "address_insufficient", selectedRouteTransport));
          if (activeRouteAuthorization) {
          setSnapshot({
            ...snapshot,
            authorizations: {
              ...snapshot.authorizations,
              route: snapshot.authorizations.route.map((item) => item.authorizationId === activeRouteAuthorization.authorizationId
                ? { ...item, status: "consumed" as const, consumedAt: new Date().toISOString() }
                : item),
            },
          });
          }
          notify("一次性起点已从内存释放；岗位地址不足，未生成通勤分钟数。", "info");
        }
      }
      setDrawer(null);
    } finally {
      setPrivateBusy(false);
    }
  };

  const anchor = snapshot?.candidateLocationAnchors[0] || null;

  return <section className="candidate-recruitment-location panel" aria-labelledby="candidate-recruitment-location-title">
    <header className="candidate-preference-section-header">
      <div className="candidate-section-icon"><ShieldCheck size={21} /></div>
      <div><span>招聘与通勤策略</span><h2 id="candidate-recruitment-location-title">招聘流程与位置策略</h2><p>常用设置直接选择，高级授权按需展开；精确地址不进入通用工作区。</p></div>
      <span className="candidate-contract-badge">本机隐私保护</span>
    </header>

    {live && <div className="candidate-live-boundary"><LockKeyhole size={17} /><span><strong>真实数据边界</strong>接口未联调时不回退到演示位置，也不会从通用 workspace 猜测精确地址。</span></div>}

    <div className="candidate-recruitment-tabs" role="tablist" aria-label="招聘与位置策略分区">
      {([
        ["recruitment", "招聘流程偏好", Laptop],
        ["location", "位置与通勤", MapPin],
      ] as const).map(([tab, label, Icon], index) => <button
        key={tab}
        ref={(node) => { tabRefs.current[index] = node; }}
        type="button"
        role="tab"
        id={`candidate-${tab}-tab`}
        aria-controls={`candidate-${tab}-panel`}
        aria-selected={activeTab === tab}
        tabIndex={activeTab === tab ? 0 : -1}
        className={activeTab === tab ? "active" : ""}
        onKeyDown={(event) => handleTabKeyDown(event, index)}
        onClick={() => setActiveTab(tab)}
      ><Icon size={17} />{label}</button>)}
    </div>

    {loadState === "loading" && <div className="candidate-subsystem-state" role="status"><LoaderCircle className="spin" size={24} /><strong>正在加载策略…</strong><p>精确地址不会通过此请求返回。</p></div>}
    {loadState === "error" && <div className="candidate-subsystem-state error" role="alert"><AlertTriangle size={24} /><strong>该分区暂不可编辑</strong><p>{loadError}</p><button className="secondary" type="button" onClick={() => setReloadToken((value) => value + 1)}><RefreshCw size={15} />重试</button></div>}

    {loadState === "ready" && snapshot && activeTab === "recruitment" && <div id="candidate-recruitment-panel" role="tabpanel" aria-labelledby="candidate-recruitment-tab" className="candidate-strategy-panel">
      <div className="candidate-form-section">
        <header><div><span>01</span><strong>面试形式</strong><small>至少保留一种可接受方式</small></div></header>
        <div className="candidate-choice-grid">{INTERVIEW_MODE_OPTIONS.map((option) => <label key={option.value} className={interviewModes.includes(option.value) ? "selected" : ""}><input type="checkbox" checked={interviewModes.includes(option.value)} onChange={() => setInterviewModes(toggleValue(interviewModes, option.value))} /><span><strong>{option.label}</strong><small>{option.hint}</small></span></label>)}</div>
      </div>
      <div className="candidate-form-section candidate-field-grid">
        <label><span>可接受面试轮数上限</span><input type="number" min={1} max={12} value={maxInterviewRounds} onChange={(event) => setMaxInterviewRounds(Math.max(1, Math.min(12, Number(event.target.value) || 1)))} /><small>不含 offer 沟通；用于衡量流程成本。</small></label>
        <label><span>现场面试出行范围</span><select value={onsiteTravelWillingness} onChange={(event) => setOnsiteTravelWillingness(event.target.value as CandidateOnsiteTravelWillingness)}><option value="unknown">尚未设置</option><option value="none">不接受专程现场面试</option><option value="local_only">仅本地</option><option value="regional">周边区域</option><option value="domestic">国内可出行</option></select><small>未知不会被当作拒绝；系统也不会自动替你承诺出行。</small></label>
      </div>
      <div className="candidate-form-section">
        <header><div><span>02</span><strong>笔试与作业预算</strong><small>把是否接受、类型与时间预算分开记录</small></div><label className="candidate-inline-select"><span>接受状态</span><select value={acceptsWrittenTest === null ? "unknown" : acceptsWrittenTest ? "yes" : "no"} onChange={(event) => setAcceptsWrittenTest(event.target.value === "unknown" ? null : event.target.value === "yes")}><option value="unknown">尚未设置</option><option value="yes">接受</option><option value="no">不接受</option></select></label></header>
        {acceptsWrittenTest === true ? <>
          <div className="candidate-chip-grid">{WRITTEN_TEST_OPTIONS.map((option) => <label key={option.value} className={writtenTestTypes.includes(option.value) ? "selected" : ""}><input type="checkbox" checked={writtenTestTypes.includes(option.value)} onChange={() => setWrittenTestTypes(toggleValue(writtenTestTypes, option.value))} /><span>{option.label}</span></label>)}</div>
          <label className="candidate-budget-field"><span>单次带回家作业时间预算</span><span><input type="number" min={0} max={2400} step={30} value={takeHomeMaxMinutes} onChange={(event) => setTakeHomeMaxMinutes(Math.max(0, Math.min(2400, Number(event.target.value) || 0)))} /> 分钟</span><small>0 表示未设置；系统不会把它解释为自动拒绝。</small></label>
        </> : <div className="candidate-inline-empty"><CheckCircle2 size={18} /><span>{acceptsWrittenTest === false ? "已明确记录为不接受笔试或作业；类型与预算不会随本次保存写入。" : "尚未设置是否接受笔试；系统不会把未知状态解释为拒绝。"}</span></div>}
      </div>
      <div className="candidate-form-section">
        <header><div><span>03</span><strong>面试时间自动安排</strong><small>只有本人保存的可用时间能授权系统确认具体时段</small></div><label className="candidate-inline-select"><span>自动安排</span><select value={interviewAutoSchedulingEnabled ? "yes" : "no"} onChange={(event) => setInterviewAutoSchedulingEnabled(event.target.value === "yes")}><option value="no">关闭，逐次询问</option><option value="yes">开启，按本策略错峰</option></select></label></header>
        {interviewAutoSchedulingEnabled ? <><div className="candidate-chip-grid">{([[1, "周一"], [2, "周二"], [3, "周三"], [4, "周四"], [5, "周五"], [6, "周六"], [7, "周日"]] as const).map(([weekday, label]) => <label key={weekday} className={interviewWeekdays.includes(weekday) ? "selected" : ""}><input type="checkbox" checked={interviewWeekdays.includes(weekday)} onChange={() => setInterviewWeekdays(toggleValue(interviewWeekdays, weekday))} /><span>{label}</span></label>)}</div>
        <div className="candidate-form-section candidate-field-grid">
          <label><span>每天开始时间</span><input type="time" value={interviewStartTime} onChange={(event) => setInterviewStartTime(event.target.value)} /><small>按北京时间记录。</small></label>
          <label><span>每天结束时间</span><input type="time" value={interviewEndTime} onChange={(event) => setInterviewEndTime(event.target.value)} /><small>系统不会自动扩大这个范围。</small></label>
          <label><span>单场默认时长</span><input type="number" min={15} max={480} step={15} value={interviewDefaultDurationMinutes} onChange={(event) => setInterviewDefaultDurationMinutes(Math.max(15, Math.min(480, Number(event.target.value) || 60)))} /><small>单位：分钟。</small></label>
          <label><span>两场最小间隔</span><input type="number" min={0} max={1440} step={15} value={interviewMinimumGapMinutes} onChange={(event) => setInterviewMinimumGapMinutes(Math.max(0, Math.min(1440, Number(event.target.value) || 0)))} /><small>现场面试还会叠加交通缓冲。</small></label>
          <label><span>每天最多安排</span><input type="number" min={1} max={8} value={interviewMaxPerDay} onChange={(event) => setInterviewMaxPerDay(Math.max(1, Math.min(8, Number(event.target.value) || 1)))} /><small>多个机会会按此上限分散到不同日期。</small></label>
        </div>
        <div className="candidate-chip-grid">{([['morning', '上午'], ['afternoon', '下午'], ['evening', '晚上']] as const).map(([period, label]) => <label key={period} className={interviewPreferredTimePeriods.includes(period) ? "selected" : ""}><input type="checkbox" checked={interviewPreferredTimePeriods.includes(period)} onChange={() => setInterviewPreferredTimePeriods(toggleValue(interviewPreferredTimePeriods, period))} /><span>优先{label}</span></label>)}</div>
        <label className="candidate-preferred-region-row"><input type="checkbox" checked={separateOnsiteLocationsByDay} onChange={(event) => setSeparateOnsiteLocationsByDay(event.target.checked)} /><span><strong>不同现场地点尽量分天</strong><small>缺少详细地址时不会自动确认现场面试。</small></span></label>
        </> : <div className="candidate-inline-empty"><CheckCircle2 size={18} /><span>已关闭自动安排。具体时间由本人逐次确认，高级时间设置已收起。</span></div>}
      </div>
      <footer className="candidate-editor-actions"><span>当前为{live ? "真实数据" : "演示内存"}模式</span><button className="primary" type="button" disabled={writeDisabled} onClick={saveRecruitment}><Save size={16} />保存招聘流程偏好</button></footer>
    </div>}

    {loadState === "ready" && snapshot && activeTab === "location" && <div id="candidate-location-panel" role="tabpanel" aria-labelledby="candidate-location-tab" className="candidate-strategy-panel">
      <div className="candidate-location-layout">
        <section className="candidate-form-section candidate-region-section">
          <header><div><span>01</span><strong>常用出发行政区</strong><small>公开档案仅保留结构化行政区与“是否有私密值”</small></div><em>{anchor ? regionSummary([anchor.province, anchor.city, anchor.district, anchor.county]) : "空：尚未保存位置"}</em></header>
          <div className="candidate-region-search"><Search size={17} /><input type="search" value={regionSearch} onChange={(event) => setRegionSearch(event.target.value)} placeholder="搜索省、市或区县，例如：海淀、济南" aria-label="搜索省市区县" /></div>
          {regionSearchMatches.length > 0 && <div className="candidate-region-search-results">{regionSearchMatches.map(({ item, city, province, label }) => <button type="button" key={item.catalogId} onClick={() => {
            const nextProvinceId = province?.catalogId || (item.level === "province" ? item.catalogId : "");
            const nextCityId = city?.catalogId || (item.level === "city" ? item.catalogId : candidateDivisionChildren(nextProvinceId)[0]?.catalogId || "");
            const nextDistrictId = item.level === "district" || item.level === "county" ? item.catalogId : candidateDivisionChildren(nextCityId)[0]?.catalogId || "";
            setProvinceCatalogId(nextProvinceId);
            setCityCatalogId(nextCityId);
            setDistrictCatalogId(nextDistrictId);
            setRegionSearch("");
          }}><MapPin size={14} />{label}</button>)}</div>}
          <div className="candidate-cascade-grid">
            <label><span>省级</span><select value={provinceCatalogId} onChange={(event) => { const next = event.target.value; setProvinceCatalogId(next); const nextCity = candidateDivisionChildren(next)[0]?.catalogId || ""; setCityCatalogId(nextCity); setDistrictCatalogId(candidateDivisionChildren(nextCity)[0]?.catalogId || ""); }}>{provinces.map((item) => <option key={item.catalogId} value={item.catalogId}>{item.division.name}</option>)}</select></label>
            <label><span>市级</span><select value={cityCatalogId} disabled={!cities.length} onChange={(event) => { setCityCatalogId(event.target.value); setDistrictCatalogId(candidateDivisionChildren(event.target.value)[0]?.catalogId || ""); }}>{!cities.length && <option value="">当前仅支持省级选择</option>}{cities.map((item) => <option key={item.catalogId} value={item.catalogId}>{item.division.name}</option>)}</select></label>
            <label><span>区县</span><select value={districtCatalogId} disabled={!districts.length} onChange={(event) => setDistrictCatalogId(event.target.value)}>{!districts.length && <option value="">当前仅支持省级或市级选择</option>}{districts.map((item) => <option key={item.catalogId} value={item.catalogId}>{item.division.name}</option>)}</select></label>
          </div>
          <details className="candidate-catalog-details"><summary>查看行政区目录说明</summary><div className="candidate-catalog-note"><Database size={16} /><span><strong>行政区目录</strong>已于 {CANDIDATE_DIVISION_CATALOG_METADATA.verifiedAt} 核验：{CANDIDATE_DIVISION_CATALOG_METADATA.coverage}。{CANDIDATE_DIVISION_CATALOG_METADATA.updateNotice}<a href={CANDIDATE_DIVISION_CATALOG_METADATA.nationalCodeStandardUrl} target="_blank" rel="noreferrer">国家标准</a><a href={CANDIDATE_DIVISION_CATALOG_METADATA.sourceUrl} target="_blank" rel="noreferrer">目录来源</a></span></div></details>
          <div className="candidate-location-precision">
            <strong>保存精度</strong>
            <div>{([[
              "district", "区县", "可进入公开位置档案",
            ], ["station", "地铁站", "原文只进私密位置表"], ["exact", "地址", "必须在隐私抽屉单独授权"]] as const).map(([value, label, hint]) => <label key={value} className={locationPrecision === value ? "selected" : ""}><input type="radio" name="candidate-location-precision" checked={locationPrecision === value} onChange={() => setLocationPrecision(value)} /><span><b>{label}</b><small>{hint}</small></span></label>)}</div>
          </div>
          <button className="secondary candidate-location-save" type="button" disabled={writeDisabled} onClick={saveLocation}><Save size={16} />{locationPrecision === "station" || locationPrecision === "exact" ? "打开隐私抽屉并保存" : "保存行政区位置"}</button>
          <div className="candidate-preferred-region-row">
            <div><strong>意向工作地区</strong><small>{snapshot.preferredRegions[0]
              ? regionSummary([snapshot.preferredRegions[0].province, snapshot.preferredRegions[0].city, snapshot.preferredRegions[0].district, snapshot.preferredRegions[0].county])
              : "空：尚未保存意向地区"}</small></div>
            <label><input type="checkbox" checked={acceptsRemote} onChange={(event) => setAcceptsRemote(event.target.checked)} />接受远程岗位</label>
            <button className="secondary" type="button" disabled={writeDisabled} onClick={savePreferredRegion}>将当前行政区保存为意向地区</button>
          </div>
        </section>

        <section className="candidate-form-section candidate-commute-section">
          <header><div><span>02</span><strong>通勤偏好</strong><small>时长上限只用于筛选，不代表实际路线结果</small></div></header>
          <div className="candidate-field-grid commute">
            <label><span>单程上限</span><select value={maxOneWayMinutes} onChange={(event) => setMaxOneWayMinutes(Number(event.target.value))}>{![30, 45, 60, 75, 90, 120].includes(maxOneWayMinutes) && <option value={maxOneWayMinutes}>{maxOneWayMinutes} 分钟</option>}{[30, 45, 60, 75, 90, 120].map((value) => <option key={value} value={value}>{value} 分钟</option>)}</select></label>
            <label><span>最多换乘</span><select value={maxTransfers} onChange={(event) => setMaxTransfers(Number(event.target.value))}>{![0, 1, 2, 3, 4].includes(maxTransfers) && <option value={maxTransfers}>{maxTransfers} 次</option>}{[0, 1, 2, 3, 4].map((value) => <option key={value} value={value}>{value === 4 ? "4 次及以上" : `${value} 次`}</option>)}</select></label>
            <label><span>每周到岗</span><select value={onsiteDaysPerWeek ?? ""} onChange={(event) => setOnsiteDaysPerWeek(event.target.value === "" ? null : Number(event.target.value))}><option value="">暂不确定</option><option value="0">全远程</option>{[1, 2, 3, 4, 5].map((value) => <option key={value} value={value}>每周 {value} 天</option>)}<option value="7">每日到岗</option></select><small>可随时修改，不会自动承诺到岗。</small></label>
          </div>
          <div className="candidate-transport-grid">{TRANSPORT_OPTIONS.map((option) => <label key={option.value} className={transportModes.includes(option.value) ? "selected" : ""}><input type="checkbox" checked={transportModes.includes(option.value)} onChange={() => setTransportModes(toggleValue(transportModes, option.value))} /><span>{option.label}</span></label>)}</div>
          <button className="secondary candidate-commute-save" type="button" disabled={writeDisabled} onClick={saveCommute}><Save size={16} />保存通勤偏好</button>
        </section>
      </div>

      <details className="candidate-location-advanced"><summary><span><ShieldCheck size={17} /><strong>高级隐私与路线设置</strong></span><small>精确位置授权、路线提供方和单次通勤检查</small></summary><div>
      <section className="candidate-authorization-section" aria-labelledby="candidate-authorization-title">
        <header><div><span>03</span><strong id="candidate-authorization-title">两张独立授权卡</strong><small>本地保存授权不等于路线提供方授权，任一授权都可撤销</small></div></header>
        <div className="candidate-authorization-grid">
          <article className="candidate-authorization-card">
            <header><span><Database size={18} />本地保存授权</span><em className={activeStorageAuthorization ? "granted" : "inactive"}>{activeStorageAuthorization ? "已授权" : "未授权"}</em></header>
            <dl><div><dt>提供方</dt><dd>本机职业代理（本地）</dd></div><div><dt>精度</dt><dd>{activeStorageAuthorization ? PRECISION_LABELS[activeStorageAuthorization.maxPrecision] : "未授权"}</dd></div><div><dt>用途</dt><dd>{activeStorageAuthorization?.purpose || "仅用于本人位置筛选"}</dd></div><div><dt>时间</dt><dd>{formatAuthorizationTime(activeStorageAuthorization?.grantedAt || "")}</dd></div></dl>
            <p><LockKeyhole size={15} />精确值不进入通用工作区数据、智能补丁、简历、招聘沟通或普通日志。</p>
            <footer>{activeStorageAuthorization ? <button className="danger-outline secondary" type="button" disabled={writeDisabled} onClick={revokeStorageAuthorization}>撤销并清除私密值</button> : <><select aria-label="本地保存授权精度" value={storageGrantPrecision} onChange={(event) => setStorageGrantPrecision(event.target.value as CandidateLocationPrecision)}><option value="district">区县</option><option value="station">地铁站</option><option value="exact">详细地址</option></select><button className="secondary" type="button" disabled={writeDisabled} onClick={grantStorageAuthorization}>明确授权</button></>}</footer>
          </article>

          <article className="candidate-authorization-card route-card">
            <header><span><Route size={18} />路线提供方授权</span><em className={activeRouteAuthorization ? "granted" : "inactive"}>{activeRouteAuthorization ? "已授权" : "未授权"}</em></header>
            <dl><div><dt>提供方</dt><dd>{activeRouteAuthorization?.providerName || availableProviders[0]?.providerName || "未配置"}</dd></div><div><dt>精度</dt><dd>{activeRouteAuthorization ? PRECISION_LABELS[activeRouteAuthorization.maxPrecision] : "未授权"}</dd></div><div><dt>用途</dt><dd>{activeRouteAuthorization?.purpose || "仅用于本人发起的单次路线"}</dd></div><div><dt>时间</dt><dd>{formatAuthorizationTime(activeRouteAuthorization?.grantedAt || "")}</dd></div></dl>
            <p><ShieldCheck size={15} />一次性起点不长期保存、不回显，不进入普通日志或 AI 上下文。</p>
            <footer>{activeRouteAuthorization ? <button className="danger-outline secondary" type="button" disabled={writeDisabled} onClick={revokeRouteAuthorization}>撤销路线授权</button> : <button className="secondary" type="button" disabled={writeDisabled || !availableProviders.length} onClick={grantRouteAuthorization}>{availableProviders.length ? "明确授权提供方" : "暂无可用提供方"}</button>}</footer>
          </article>
        </div>
      </section>

      <section className="candidate-route-check" aria-labelledby="candidate-route-check-title">
        <header><div><span>04</span><strong id="candidate-route-check-title">一次性通勤检查</strong><small>只有 provider 路线结果才展示分钟；其他情况显式降级</small></div></header>
        <div className="candidate-route-controls">
          <label><span>岗位</span><select value={selectedOpportunityId} onChange={(event) => { setSelectedOpportunityId(event.target.value); setAssessment(null); }}><option value="">选择岗位</option>{opportunities.map((item) => <option key={item.id} value={item.id}>{item.company} · {item.title} · {item.city || "地址未知"}</option>)}</select></label>
          <label><span>交通方式</span><select value={selectedRouteTransport} onChange={(event) => setSelectedRouteTransport(event.target.value as CandidateTransportMode)}>{TRANSPORT_OPTIONS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
          <label><span>起点方式</span><select value={routeOriginSelection} onChange={(event) => { setRouteOriginSelection(event.target.value); setAssessment(null); }}><option value="one_time">一次性起点（不长期保存）</option>{snapshot.candidateLocationAnchors.map((item) => <option key={item.anchorId} value={`saved:${item.anchorId}`}>{item.label} · {item.hasPrivateLocation ? "已有私密值" : "仅行政区"}</option>)}</select></label>
          <button className="primary" type="button" disabled={!selectedOpportunityId || Boolean(savingAction)} onClick={assessCommute}><Navigation size={16} />检查可用精度</button>
        </div>
        {!opportunities.length && <div className="candidate-inline-empty"><MapPin size={18} /><span>暂无岗位，添加岗位后才能进行一次性通勤检查。</span></div>}
        <CandidateCommuteResult assessment={assessment} />
      </section>
      </div></details>
    </div>}

    {drawer && <CandidatePrivateLocationDrawer
      mode={drawer.mode}
      precision={drawer.precision}
      providerName={drawer.providerName}
      busy={privateBusy}
      onClose={() => { if (!privateBusy) setDrawer(null); }}
      onConfirm={confirmPrivateLocation}
    />}
  </section>;
}
