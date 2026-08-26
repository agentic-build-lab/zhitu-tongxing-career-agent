from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timezone
from enum import Enum
from hashlib import sha256
import json
import math
import re
from typing import Any
from urllib.parse import urlparse


LOCATION_CONTRACT_VERSION = "1.0"
COMMUTE_CALCULATION_POLICY_VERSION = "candidate_commute_v1"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def semantic_fingerprint(payload: Any) -> str:
    material = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def _clean_text(value: str, field_name: str, maximum_length: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name}必须是字符串")
    normalized = value.strip()
    if len(normalized) > maximum_length or any(
        character in normalized for character in "\r\n"
    ):
        raise ValueError(f"{field_name}过长或包含换行")
    return normalized


def _enum_value(value: str | Enum) -> str:
    return value.value if isinstance(value, Enum) else str(value)


def public_source_reference(value: str) -> str:
    """Hide local paths while allowing public URLs and opaque controlled IDs."""

    normalized = value.strip()
    parsed = urlparse(normalized)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return normalized
    if re.fullmatch(r"[a-z][a-z0-9_]{1,31}:[A-Za-z0-9._-]{1,256}", normalized):
        return normalized
    if normalized in {"manual", "unknown", "official", "legacy_compatibility"}:
        return normalized
    return ""


class LocationPrecision(str, Enum):
    UNKNOWN = "unknown"
    COUNTRY = "country"
    PROVINCE = "province"
    CITY = "city"
    DISTRICT = "district"
    COUNTY = "county"
    STATION = "station"
    LANDMARK = "landmark"
    EXACT = "exact"


LOCATION_PRECISION_RANK = {
    LocationPrecision.UNKNOWN.value: 0,
    LocationPrecision.COUNTRY.value: 1,
    LocationPrecision.PROVINCE.value: 2,
    LocationPrecision.CITY.value: 3,
    LocationPrecision.DISTRICT.value: 4,
    LocationPrecision.COUNTY.value: 4,
    LocationPrecision.STATION.value: 5,
    LocationPrecision.LANDMARK.value: 6,
    LocationPrecision.EXACT.value: 7,
}


class InterviewMode(str, Enum):
    ONLINE = "online"
    ONSITE = "onsite"
    HYBRID = "hybrid"


class WrittenTestType(str, Enum):
    CODING = "coding"
    TAKE_HOME = "take_home"
    APTITUDE = "aptitude"
    CASE_STUDY = "case_study"
    DOMAIN_KNOWLEDGE = "domain_knowledge"
    OTHER = "other"


class OnsiteTravelWillingness(str, Enum):
    UNKNOWN = "unknown"
    NONE = "none"
    LOCAL_ONLY = "local_only"
    REGIONAL = "regional"
    DOMESTIC = "domestic"


INTERVIEW_TIME_PERIODS = frozenset({"morning", "afternoon", "evening"})


def _clock_text(value: object, field_name: str) -> str:
    normalized = str(value or "").strip()
    try:
        parsed = time.fromisoformat(normalized)
    except ValueError as error:
        raise ValueError(f"{field_name}必须使用HH:MM格式") from error
    if parsed.second or parsed.microsecond:
        raise ValueError(f"{field_name}只能精确到分钟")
    return parsed.strftime("%H:%M")


def _normalize_interview_availability_windows(
    values: object,
) -> list[dict[str, object]]:
    if not isinstance(values, list) or len(values) > 28:
        raise ValueError("面试可用时间必须是最多28项的列表")
    normalized: list[dict[str, object]] = []
    for raw in values:
        if not isinstance(raw, dict):
            raise ValueError("面试可用时间项必须是对象")
        unknown = set(raw) - {
            "weekday",
            "start_time",
            "end_time",
            "startTime",
            "endTime",
        }
        if unknown:
            raise ValueError("面试可用时间项包含未知字段")
        weekday = raw.get("weekday")
        if type(weekday) is not int or not 1 <= weekday <= 7:
            raise ValueError("面试可用时间weekday必须在1到7之间")
        start = _clock_text(
            raw.get("start_time", raw.get("startTime", "")),
            "面试可用开始时间",
        )
        end = _clock_text(
            raw.get("end_time", raw.get("endTime", "")),
            "面试可用结束时间",
        )
        if time.fromisoformat(end) <= time.fromisoformat(start):
            raise ValueError("面试可用时间必须在同一天内且结束晚于开始")
        item = {"weekday": weekday, "start_time": start, "end_time": end}
        if item not in normalized:
            normalized.append(item)
    normalized.sort(
        key=lambda item: (
            int(item["weekday"]),
            str(item["start_time"]),
            str(item["end_time"]),
        )
    )
    return normalized


class TransportMode(str, Enum):
    WALKING = "walking"
    BICYCLE = "bicycle"
    PUBLIC_TRANSIT = "public_transit"
    DRIVING = "driving"
    RIDE_HAILING = "ride_hailing"


class AuthorizationStatus(str, Enum):
    GRANTED = "granted"
    REVOKED = "revoked"
    CONSUMED = "consumed"


class CommuteAssessmentState(str, Enum):
    ROUTE = "route"
    STRAIGHT_LINE = "straight_line"
    ADMINISTRATIVE = "administrative"
    UNKNOWN = "unknown"


class CommuteConfidence(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class AdministrativeDivisionRef:
    """Version-friendly administrative reference without a built-in catalog claim."""

    code: str = ""
    name: str = ""
    catalog_source: str = ""
    catalog_as_of: str = ""

    def validate(self) -> None:
        code = _clean_text(self.code, "行政区代码", 32)
        name = _clean_text(self.name, "行政区名称", 100)
        catalog_source = _clean_text(
            self.catalog_source, "行政区目录来源", 500
        )
        _clean_text(self.catalog_as_of, "行政区目录日期", 40)
        if not code and not name:
            raise ValueError("行政区代码和名称不能同时为空")
        if catalog_source and not public_source_reference(catalog_source):
            raise ValueError("行政区目录来源必须是HTTP(S)链接或受控来源标识")

    def to_public_dict(self) -> dict[str, str]:
        self.validate()
        return {
            "code": self.code.strip(),
            "name": self.name.strip(),
            "catalogSource": self.catalog_source.strip(),
            "catalogAsOf": self.catalog_as_of.strip(),
        }

    def to_storage_dict(self) -> dict[str, str]:
        self.validate()
        return {
            "code": self.code.strip(),
            "name": self.name.strip(),
            "catalog_source": self.catalog_source.strip(),
            "catalog_as_of": self.catalog_as_of.strip(),
        }

    @classmethod
    def from_dict(
        cls,
        payload: dict[str, Any] | None,
    ) -> AdministrativeDivisionRef | None:
        if payload is None:
            return None
        reference = cls(
            code=str(payload.get("code", "")),
            name=str(payload.get("name", "")),
            catalog_source=str(
                payload.get("catalog_source", payload.get("catalogSource", ""))
            ),
            catalog_as_of=str(
                payload.get("catalog_as_of", payload.get("catalogAsOf", ""))
            ),
        )
        reference.validate()
        return reference


def _division_payload(
    value: AdministrativeDivisionRef | None,
    *,
    public: bool,
) -> dict[str, str] | None:
    if value is None:
        return None
    return value.to_public_dict() if public else value.to_storage_dict()


def _validate_division_chain(
    values: tuple[AdministrativeDivisionRef | None, ...],
) -> None:
    for value in values:
        if value is not None:
            value.validate()
    country, province, city, district, county = values
    if district is not None and county is not None:
        raise ValueError("district与county是同级区县字段，不能同时提供")
    if any((province, city, district, county)) and country is None:
        raise ValueError("下级行政区存在时必须提供country")
    if any((city, district, county)) and province is None:
        raise ValueError("市或区县存在时必须提供province")
    if any((district, county)) and city is None:
        raise ValueError("区县存在时必须提供city")


@dataclass(slots=True)
class RecruitmentProcessPreference:
    profile_id: str = "primary"
    version: int = 0
    interview_modes: list[str] = field(default_factory=list)
    max_interview_rounds: int = 0
    accepts_written_test: bool | None = None
    written_test_types: list[str] = field(default_factory=list)
    take_home_max_minutes: int = 0
    onsite_travel_willingness: str = OnsiteTravelWillingness.UNKNOWN.value
    interview_auto_scheduling_enabled: bool = False
    interview_timezone: str = "Asia/Shanghai"
    interview_availability_windows: list[dict[str, object]] = field(
        default_factory=list
    )
    interview_preferred_time_periods: list[str] = field(
        default_factory=lambda: ["morning", "afternoon"]
    )
    interview_default_duration_minutes: int = 60
    interview_minimum_gap_minutes: int = 120
    interview_max_per_day: int = 1
    separate_onsite_locations_by_day: bool = True
    actor: str = ""
    source: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.profile_id = _clean_text(self.profile_id, "档案标识", 128) or "primary"
        actor = _clean_text(self.actor, "操作者", 50)
        if not 0 <= self.version:
            raise ValueError("招聘流程偏好版本不能为负数")
        normalized_modes = list(
            dict.fromkeys(_enum_value(value) for value in self.interview_modes)
        )
        if any(value not in {item.value for item in InterviewMode} for value in normalized_modes):
            raise ValueError("面试方式无效")
        if type(self.max_interview_rounds) is not int or not 0 <= self.max_interview_rounds <= 20:
            raise ValueError("可接受面试轮数必须在0到20之间")
        if self.accepts_written_test not in {True, False, None}:
            raise ValueError("笔试接受状态必须是布尔值或未知")
        normalized_tests = list(
            dict.fromkeys(_enum_value(value) for value in self.written_test_types)
        )
        if any(value not in {item.value for item in WrittenTestType} for value in normalized_tests):
            raise ValueError("笔试类型无效")
        if self.accepts_written_test is False and normalized_tests:
            raise ValueError("不接受笔试时不能配置笔试类型")
        if type(self.take_home_max_minutes) is not int or not 0 <= self.take_home_max_minutes <= 10_080:
            raise ValueError("作业型测试时间预算必须在0到10080分钟之间")
        if self.accepts_written_test is False and self.take_home_max_minutes:
            raise ValueError("不接受笔试时不能配置作业时间预算")
        willingness = _enum_value(self.onsite_travel_willingness)
        if willingness not in {item.value for item in OnsiteTravelWillingness}:
            raise ValueError("现场面试出行意愿无效")
        if type(self.interview_auto_scheduling_enabled) is not bool:
            raise ValueError("面试自动排期设置必须是布尔值")
        timezone_name = _clean_text(
            self.interview_timezone,
            "面试时区",
            100,
        )
        if not re.fullmatch(
            r"(?:UTC|Etc/[A-Za-z0-9_+.-]+|[A-Za-z][A-Za-z0-9_+.-]*/[A-Za-z0-9_+./-]+)",
            timezone_name,
        ):
            raise ValueError("面试时区必须是IANA时区名称")
        availability = _normalize_interview_availability_windows(
            self.interview_availability_windows
        )
        periods = list(
            dict.fromkeys(
                str(value).strip() for value in self.interview_preferred_time_periods
            )
        )
        if any(value not in INTERVIEW_TIME_PERIODS for value in periods):
            raise ValueError("面试偏好时段只能是morning、afternoon或evening")
        for field_name, value, minimum, maximum in (
            (
                "默认面试时长",
                self.interview_default_duration_minutes,
                15,
                480,
            ),
            ("面试最小间隔", self.interview_minimum_gap_minutes, 0, 1440),
            ("每日面试上限", self.interview_max_per_day, 1, 8),
        ):
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{field_name}必须在{minimum}到{maximum}之间")
        if type(self.separate_onsite_locations_by_day) is not bool:
            raise ValueError("异地现场面试分日设置必须是布尔值")
        if self.interview_auto_scheduling_enabled:
            if not availability:
                raise ValueError("开启面试自动排期前必须保存可用时间")
            if actor != "user":
                raise ValueError("面试自动排期授权只能由用户保存")
        self.interview_modes = normalized_modes
        self.written_test_types = normalized_tests
        self.onsite_travel_willingness = willingness
        self.interview_timezone = timezone_name
        self.interview_availability_windows = availability
        self.interview_preferred_time_periods = periods
        self.actor = actor
        self.source = _clean_text(self.source, "来源", 100)

    def semantic_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "interview_modes": list(self.interview_modes),
            "max_interview_rounds": self.max_interview_rounds,
            "accepts_written_test": self.accepts_written_test,
            "written_test_types": list(self.written_test_types),
            "take_home_max_minutes": self.take_home_max_minutes,
            "onsite_travel_willingness": self.onsite_travel_willingness,
            "interview_auto_scheduling_enabled": (
                self.interview_auto_scheduling_enabled
            ),
            "interview_timezone": self.interview_timezone,
            "interview_availability_windows": [
                dict(value) for value in self.interview_availability_windows
            ],
            "interview_preferred_time_periods": list(
                self.interview_preferred_time_periods
            ),
            "interview_default_duration_minutes": (
                self.interview_default_duration_minutes
            ),
            "interview_minimum_gap_minutes": self.interview_minimum_gap_minutes,
            "interview_max_per_day": self.interview_max_per_day,
            "separate_onsite_locations_by_day": (
                self.separate_onsite_locations_by_day
            ),
        }

    def fingerprint(self) -> str:
        return semantic_fingerprint(self.semantic_dict())

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "profileId": self.profile_id,
            "version": self.version,
            "interviewModes": list(self.interview_modes),
            "maxInterviewRounds": self.max_interview_rounds,
            "acceptsWrittenTest": self.accepts_written_test,
            "writtenTestTypes": list(self.written_test_types),
            "takeHomeMaxMinutes": self.take_home_max_minutes,
            "onsiteTravelWillingness": self.onsite_travel_willingness,
            "interviewAutoSchedulingEnabled": (
                self.interview_auto_scheduling_enabled
            ),
            "interviewTimezone": self.interview_timezone,
            "interviewAvailabilityWindows": [
                {
                    "weekday": value["weekday"],
                    "startTime": value["start_time"],
                    "endTime": value["end_time"],
                }
                for value in self.interview_availability_windows
            ],
            "interviewPreferredTimePeriods": list(
                self.interview_preferred_time_periods
            ),
            "interviewDefaultDurationMinutes": (
                self.interview_default_duration_minutes
            ),
            "interviewMinimumGapMinutes": self.interview_minimum_gap_minutes,
            "interviewMaxPerDay": self.interview_max_per_day,
            "separateOnsiteLocationsByDay": (
                self.separate_onsite_locations_by_day
            ),
            "actor": self.actor,
            "source": self.source,
            "createdAt": self.created_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> RecruitmentProcessPreference:
        item = cls(
            profile_id=str(payload.get("profile_id", "primary")),
            version=int(payload.get("version", 0)),
            interview_modes=list(payload.get("interview_modes", [])),
            max_interview_rounds=int(payload.get("max_interview_rounds", 0)),
            accepts_written_test=payload.get("accepts_written_test"),
            written_test_types=list(payload.get("written_test_types", [])),
            take_home_max_minutes=int(payload.get("take_home_max_minutes", 0)),
            onsite_travel_willingness=str(
                payload.get(
                    "onsite_travel_willingness",
                    OnsiteTravelWillingness.UNKNOWN.value,
                )
            ),
            interview_auto_scheduling_enabled=bool(
                payload.get("interview_auto_scheduling_enabled", False)
            ),
            interview_timezone=str(
                payload.get("interview_timezone", "Asia/Shanghai")
            ),
            interview_availability_windows=list(
                payload.get("interview_availability_windows", [])
            ),
            interview_preferred_time_periods=list(
                payload.get(
                    "interview_preferred_time_periods",
                    ["morning", "afternoon"],
                )
            ),
            interview_default_duration_minutes=int(
                payload.get("interview_default_duration_minutes", 60)
            ),
            interview_minimum_gap_minutes=int(
                payload.get("interview_minimum_gap_minutes", 120)
            ),
            interview_max_per_day=int(payload.get("interview_max_per_day", 1)),
            separate_onsite_locations_by_day=bool(
                payload.get("separate_onsite_locations_by_day", True)
            ),
            actor=str(payload.get("actor", "")),
            source=str(payload.get("source", "")),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(slots=True)
class CandidateLocationAnchor:
    """Public/admin-only candidate location. Exact values never enter this model."""

    anchor_id: str
    profile_id: str = "primary"
    version: int = 0
    label: str = ""
    country: AdministrativeDivisionRef | None = None
    province: AdministrativeDivisionRef | None = None
    city: AdministrativeDivisionRef | None = None
    district: AdministrativeDivisionRef | None = None
    county: AdministrativeDivisionRef | None = None
    saved_precision: str = LocationPrecision.CITY.value
    has_private_location: bool = False
    actor: str = ""
    source: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.anchor_id = _clean_text(self.anchor_id, "位置锚点标识", 128)
        self.profile_id = _clean_text(self.profile_id, "档案标识", 128) or "primary"
        self.label = _clean_text(self.label, "位置标签", 100)
        if not self.anchor_id:
            raise ValueError("位置锚点标识不能为空")
        if self.version < 0:
            raise ValueError("位置锚点版本不能为负数")
        _validate_division_chain(
            (self.country, self.province, self.city, self.district, self.county)
        )
        precision = _enum_value(self.saved_precision)
        if precision not in LOCATION_PRECISION_RANK:
            raise ValueError("位置保存精度无效")
        if not any((self.country, self.province, self.city, self.district, self.county)):
            raise ValueError("位置锚点至少需要一个行政区字段")
        self.saved_precision = precision
        self.has_private_location = bool(self.has_private_location)
        self.actor = _clean_text(self.actor, "操作者", 50)
        self.source = _clean_text(self.source, "来源", 100)

    def semantic_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "anchor_id": self.anchor_id,
            "label": self.label,
            "country": _division_payload(self.country, public=False),
            "province": _division_payload(self.province, public=False),
            "city": _division_payload(self.city, public=False),
            "district": _division_payload(self.district, public=False),
            "county": _division_payload(self.county, public=False),
            "saved_precision": self.saved_precision,
            "has_private_location": self.has_private_location,
        }

    def fingerprint(self) -> str:
        return semantic_fingerprint(self.semantic_dict())

    def to_public_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "anchorId": self.anchor_id,
            "profileId": self.profile_id,
            "version": self.version,
            "label": self.label,
            "country": _division_payload(self.country, public=True),
            "province": _division_payload(self.province, public=True),
            "city": _division_payload(self.city, public=True),
            "district": _division_payload(self.district, public=True),
            "county": _division_payload(self.county, public=True),
            "savedPrecision": self.saved_precision,
            "hasPrivateLocation": self.has_private_location,
            "actor": self.actor,
            "source": self.source,
            "createdAt": self.created_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CandidateLocationAnchor:
        item = cls(
            anchor_id=str(payload.get("anchor_id", "")),
            profile_id=str(payload.get("profile_id", "primary")),
            version=int(payload.get("version", 0)),
            label=str(payload.get("label", "")),
            country=AdministrativeDivisionRef.from_dict(payload.get("country")),
            province=AdministrativeDivisionRef.from_dict(payload.get("province")),
            city=AdministrativeDivisionRef.from_dict(payload.get("city")),
            district=AdministrativeDivisionRef.from_dict(payload.get("district")),
            county=AdministrativeDivisionRef.from_dict(payload.get("county")),
            saved_precision=str(payload.get("saved_precision", LocationPrecision.CITY.value)),
            has_private_location=bool(payload.get("has_private_location", False)),
            actor=str(payload.get("actor", "")),
            source=str(payload.get("source", "")),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(slots=True, repr=False)
class PrivateCandidateLocation:
    """Sensitive value with deliberately no public serializer or value repr."""

    precision: str
    address_text: str = ""
    station_text: str = ""
    landmark_text: str = ""
    latitude: float | None = None
    longitude: float | None = None

    def validate(self) -> None:
        precision = _enum_value(self.precision)
        if precision not in {
            LocationPrecision.STATION.value,
            LocationPrecision.LANDMARK.value,
            LocationPrecision.EXACT.value,
        }:
            raise ValueError("私有位置精度只能是station、landmark或exact")
        self.address_text = _clean_text(self.address_text, "精确地址", 1000)
        self.station_text = _clean_text(self.station_text, "附近站点", 300)
        self.landmark_text = _clean_text(self.landmark_text, "附近地标", 300)
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("经纬度必须同时提供")
        if self.latitude is not None:
            if (
                isinstance(self.latitude, bool)
                or isinstance(self.longitude, bool)
                or not math.isfinite(float(self.latitude))
                or not math.isfinite(float(self.longitude))
                or not -90 <= float(self.latitude) <= 90
                or not -180 <= float(self.longitude) <= 180
            ):
                raise ValueError("经纬度无效")
        if not any(
            (
                self.address_text,
                self.station_text,
                self.landmark_text,
                self.latitude is not None,
            )
        ):
            raise ValueError("私有位置至少需要地址、站点、地标或坐标")
        self.precision = precision

    @classmethod
    def from_storage_dict(cls, payload: dict[str, Any]) -> PrivateCandidateLocation:
        item = cls(
            precision=str(payload.get("precision", "")),
            address_text=str(payload.get("address_text", "")),
            station_text=str(payload.get("station_text", "")),
            landmark_text=str(payload.get("landmark_text", "")),
            latitude=payload.get("latitude"),
            longitude=payload.get("longitude"),
        )
        item.validate()
        return item


@dataclass(slots=True)
class PreferredRegion:
    region_id: str
    profile_id: str = "primary"
    version: int = 0
    country: AdministrativeDivisionRef | None = None
    province: AdministrativeDivisionRef | None = None
    city: AdministrativeDivisionRef | None = None
    district: AdministrativeDivisionRef | None = None
    county: AdministrativeDivisionRef | None = None
    priority: int = 50
    accepts_remote: bool = False
    actor: str = ""
    source: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.region_id = _clean_text(self.region_id, "偏好区域标识", 128)
        self.profile_id = _clean_text(self.profile_id, "档案标识", 128) or "primary"
        if not self.region_id or self.version < 0:
            raise ValueError("偏好区域标识或版本无效")
        _validate_division_chain(
            (self.country, self.province, self.city, self.district, self.county)
        )
        if not self.accepts_remote and not any(
            (self.country, self.province, self.city, self.district, self.county)
        ):
            raise ValueError("非纯远程偏好区域至少需要一个行政区字段")
        if type(self.priority) is not int or not 0 <= self.priority <= 100:
            raise ValueError("区域优先级必须在0到100之间")
        self.actor = _clean_text(self.actor, "操作者", 50)
        self.source = _clean_text(self.source, "来源", 100)

    def semantic_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "region_id": self.region_id,
            "country": _division_payload(self.country, public=False),
            "province": _division_payload(self.province, public=False),
            "city": _division_payload(self.city, public=False),
            "district": _division_payload(self.district, public=False),
            "county": _division_payload(self.county, public=False),
            "priority": self.priority,
            "accepts_remote": bool(self.accepts_remote),
        }

    def fingerprint(self) -> str:
        return semantic_fingerprint(self.semantic_dict())

    def to_public_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "regionId": self.region_id,
            "profileId": self.profile_id,
            "version": self.version,
            "country": _division_payload(self.country, public=True),
            "province": _division_payload(self.province, public=True),
            "city": _division_payload(self.city, public=True),
            "district": _division_payload(self.district, public=True),
            "county": _division_payload(self.county, public=True),
            "priority": self.priority,
            "acceptsRemote": bool(self.accepts_remote),
            "actor": self.actor,
            "source": self.source,
            "createdAt": self.created_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> PreferredRegion:
        item = cls(
            region_id=str(payload.get("region_id", "")),
            profile_id=str(payload.get("profile_id", "primary")),
            version=int(payload.get("version", 0)),
            country=AdministrativeDivisionRef.from_dict(payload.get("country")),
            province=AdministrativeDivisionRef.from_dict(payload.get("province")),
            city=AdministrativeDivisionRef.from_dict(payload.get("city")),
            district=AdministrativeDivisionRef.from_dict(payload.get("district")),
            county=AdministrativeDivisionRef.from_dict(payload.get("county")),
            priority=int(payload.get("priority", 50)),
            accepts_remote=bool(payload.get("accepts_remote", False)),
            actor=str(payload.get("actor", "")),
            source=str(payload.get("source", "")),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(slots=True)
class CommutePreference:
    profile_id: str = "primary"
    version: int = 0
    nearby_search_enabled: bool = False
    max_one_way_minutes: int = 0
    transport_modes: list[str] = field(default_factory=list)
    max_transfers: int = 0
    onsite_days_per_week: int | None = None
    commute_weight: int = 10
    actor: str = ""
    source: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.profile_id = _clean_text(self.profile_id, "档案标识", 128) or "primary"
        if self.version < 0:
            raise ValueError("通勤偏好版本不能为负数")
        if type(self.max_one_way_minutes) is not int or not 0 <= self.max_one_way_minutes <= 1_440:
            raise ValueError("单程时长必须在0到1440分钟之间")
        modes = list(dict.fromkeys(_enum_value(value) for value in self.transport_modes))
        if any(value not in {item.value for item in TransportMode} for value in modes):
            raise ValueError("交通方式无效")
        if type(self.max_transfers) is not int or not 0 <= self.max_transfers <= 20:
            raise ValueError("最大换乘次数必须在0到20之间")
        if self.onsite_days_per_week is not None and (
            type(self.onsite_days_per_week) is not int
            or not 0 <= self.onsite_days_per_week <= 7
        ):
            raise ValueError("每周到岗天数必须在0到7之间或未知")
        if type(self.commute_weight) is not int or not 0 <= self.commute_weight <= 100:
            raise ValueError("通勤权重必须在0到100之间")
        self.transport_modes = modes
        self.actor = _clean_text(self.actor, "操作者", 50)
        self.source = _clean_text(self.source, "来源", 100)

    def semantic_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "nearby_search_enabled": bool(self.nearby_search_enabled),
            "max_one_way_minutes": self.max_one_way_minutes,
            "transport_modes": list(self.transport_modes),
            "max_transfers": self.max_transfers,
            "onsite_days_per_week": self.onsite_days_per_week,
            "commute_weight": self.commute_weight,
        }

    def fingerprint(self) -> str:
        return semantic_fingerprint(self.semantic_dict())

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "profileId": self.profile_id,
            "version": self.version,
            "nearbySearchEnabled": bool(self.nearby_search_enabled),
            "maxOneWayMinutes": self.max_one_way_minutes,
            "transportModes": list(self.transport_modes),
            "maxTransfers": self.max_transfers,
            "onsiteDaysPerWeek": self.onsite_days_per_week,
            "commuteWeight": self.commute_weight,
            "actor": self.actor,
            "source": self.source,
            "createdAt": self.created_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CommutePreference:
        item = cls(
            profile_id=str(payload.get("profile_id", "primary")),
            version=int(payload.get("version", 0)),
            nearby_search_enabled=bool(payload.get("nearby_search_enabled", False)),
            max_one_way_minutes=int(payload.get("max_one_way_minutes", 0)),
            transport_modes=list(payload.get("transport_modes", [])),
            max_transfers=int(payload.get("max_transfers", 0)),
            onsite_days_per_week=payload.get("onsite_days_per_week"),
            commute_weight=int(payload.get("commute_weight", 10)),
            actor=str(payload.get("actor", "")),
            source=str(payload.get("source", "")),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(slots=True)
class OpportunityLocation:
    opportunity_id: str
    version: int = 0
    raw_text: str = ""
    source_type: str = ""
    source_reference: str = ""
    country: AdministrativeDivisionRef | None = None
    province: AdministrativeDivisionRef | None = None
    city: AdministrativeDivisionRef | None = None
    district: AdministrativeDivisionRef | None = None
    county: AdministrativeDivisionRef | None = None
    structured_precision: str = LocationPrecision.CITY.value
    address_sufficient_for_routing: bool = False
    latitude: float | None = None
    longitude: float | None = None
    actor: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.opportunity_id = _clean_text(self.opportunity_id, "岗位标识", 128)
        if not self.opportunity_id or self.version < 0:
            raise ValueError("岗位位置标识或版本无效")
        self.raw_text = _clean_text(self.raw_text, "岗位地址原文", 2000)
        self.source_type = _clean_text(self.source_type, "岗位地址来源类型", 100)
        self.source_reference = _clean_text(
            self.source_reference, "岗位地址来源引用", 2000
        )
        _validate_division_chain(
            (self.country, self.province, self.city, self.district, self.county)
        )
        precision = _enum_value(self.structured_precision)
        if precision not in LOCATION_PRECISION_RANK:
            raise ValueError("岗位地址结构化精度无效")
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("岗位经纬度必须同时提供")
        if self.latitude is not None and (
            isinstance(self.latitude, bool)
            or isinstance(self.longitude, bool)
            or not math.isfinite(float(self.latitude))
            or not math.isfinite(float(self.longitude))
            or not -90 <= float(self.latitude) <= 90
            or not -180 <= float(self.longitude) <= 180
        ):
            raise ValueError("岗位经纬度无效")
        if not self.raw_text and not any(
            (self.country, self.province, self.city, self.district, self.county)
        ):
            raise ValueError("岗位位置至少需要原文或一个行政区字段")
        self.structured_precision = precision
        self.actor = _clean_text(self.actor, "操作者", 50)

    def storage_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "raw_text": self.raw_text,
            "source_type": self.source_type,
            "source_reference": self.source_reference,
            "country": _division_payload(self.country, public=False),
            "province": _division_payload(self.province, public=False),
            "city": _division_payload(self.city, public=False),
            "district": _division_payload(self.district, public=False),
            "county": _division_payload(self.county, public=False),
            "structured_precision": self.structured_precision,
            "address_sufficient_for_routing": bool(
                self.address_sufficient_for_routing
            ),
            "latitude": self.latitude,
            "longitude": self.longitude,
        }

    def fingerprint(self) -> str:
        return semantic_fingerprint(self.storage_dict())

    def to_public_dict(self) -> dict[str, Any]:
        self.validate()
        safe_source_reference = public_source_reference(self.source_reference)
        return {
            "opportunityId": self.opportunity_id,
            "version": self.version,
            "rawText": self.raw_text,
            "sourceType": self.source_type,
            "sourceReference": safe_source_reference,
            "sourceReferenceRedacted": bool(
                self.source_reference and not safe_source_reference
            ),
            "country": _division_payload(self.country, public=True),
            "province": _division_payload(self.province, public=True),
            "city": _division_payload(self.city, public=True),
            "district": _division_payload(self.district, public=True),
            "county": _division_payload(self.county, public=True),
            "structuredPrecision": self.structured_precision,
            "addressSufficientForRouting": bool(
                self.address_sufficient_for_routing
            ),
            "createdAt": self.created_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> OpportunityLocation:
        item = cls(
            opportunity_id=str(payload.get("opportunity_id", "")),
            version=int(payload.get("version", 0)),
            raw_text=str(payload.get("raw_text", "")),
            source_type=str(payload.get("source_type", "")),
            source_reference=str(payload.get("source_reference", "")),
            country=AdministrativeDivisionRef.from_dict(payload.get("country")),
            province=AdministrativeDivisionRef.from_dict(payload.get("province")),
            city=AdministrativeDivisionRef.from_dict(payload.get("city")),
            district=AdministrativeDivisionRef.from_dict(payload.get("district")),
            county=AdministrativeDivisionRef.from_dict(payload.get("county")),
            structured_precision=str(
                payload.get("structured_precision", LocationPrecision.CITY.value)
            ),
            address_sufficient_for_routing=bool(
                payload.get("address_sufficient_for_routing", False)
            ),
            latitude=payload.get("latitude"),
            longitude=payload.get("longitude"),
            actor=str(payload.get("actor", "")),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(slots=True)
class LocationStorageAuthorization:
    authorization_id: str
    profile_id: str = "primary"
    max_precision: str = LocationPrecision.EXACT.value
    purpose: str = "candidate_location_storage"
    status: str = AuthorizationStatus.GRANTED.value
    granted_at: str = field(default_factory=utc_now_iso)
    revoked_at: str = ""
    purged_at: str = ""

    def validate(self) -> None:
        self.authorization_id = _clean_text(
            self.authorization_id, "本地位置授权标识", 128
        )
        self.profile_id = _clean_text(self.profile_id, "档案标识", 128) or "primary"
        self.purpose = _clean_text(self.purpose, "本地位置授权用途", 300)
        self.max_precision = _enum_value(self.max_precision)
        self.status = _enum_value(self.status)
        if not self.authorization_id or not self.purpose:
            raise ValueError("本地位置授权标识和用途不能为空")
        if self.max_precision not in LOCATION_PRECISION_RANK:
            raise ValueError("本地位置授权精度无效")
        if self.status not in {
            AuthorizationStatus.GRANTED.value,
            AuthorizationStatus.REVOKED.value,
        }:
            raise ValueError("本地位置授权状态无效")
        if self.status == AuthorizationStatus.REVOKED.value and not self.revoked_at:
            raise ValueError("已撤销本地位置授权必须记录撤销时间")

    def to_public_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "authorizationId": self.authorization_id,
            "profileId": self.profile_id,
            "maxPrecision": self.max_precision,
            "purpose": self.purpose,
            "status": self.status,
            "grantedAt": self.granted_at,
            "revokedAt": self.revoked_at,
            "purgedAt": self.purged_at,
        }


@dataclass(slots=True)
class RouteAuthorization:
    authorization_id: str
    profile_id: str = "primary"
    provider_name: str = ""
    max_precision: str = LocationPrecision.EXACT.value
    purpose: str = "commute_assessment"
    single_use: bool = False
    status: str = AuthorizationStatus.GRANTED.value
    granted_at: str = field(default_factory=utc_now_iso)
    consumed_at: str = ""
    revoked_at: str = ""

    def validate(self) -> None:
        self.authorization_id = _clean_text(
            self.authorization_id, "路线授权标识", 128
        )
        self.profile_id = _clean_text(self.profile_id, "档案标识", 128) or "primary"
        self.provider_name = _clean_text(self.provider_name, "路线提供方", 200)
        self.purpose = _clean_text(self.purpose, "路线授权用途", 300)
        self.max_precision = _enum_value(self.max_precision)
        self.status = _enum_value(self.status)
        if not self.authorization_id or not self.provider_name or not self.purpose:
            raise ValueError("路线授权标识、提供方和用途不能为空")
        if self.max_precision not in LOCATION_PRECISION_RANK:
            raise ValueError("路线授权精度无效")
        if self.status not in {item.value for item in AuthorizationStatus}:
            raise ValueError("路线授权状态无效")
        if self.status == AuthorizationStatus.REVOKED.value and not self.revoked_at:
            raise ValueError("已撤销路线授权必须记录撤销时间")
        if self.status == AuthorizationStatus.CONSUMED.value and not self.consumed_at:
            raise ValueError("已消费一次性路线授权必须记录消费时间")

    def to_public_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "authorizationId": self.authorization_id,
            "profileId": self.profile_id,
            "providerName": self.provider_name,
            "maxPrecision": self.max_precision,
            "purpose": self.purpose,
            "singleUse": bool(self.single_use),
            "status": self.status,
            "grantedAt": self.granted_at,
            "consumedAt": self.consumed_at,
            "revokedAt": self.revoked_at,
        }


@dataclass(frozen=True, slots=True)
class RouteResult:
    provider_name: str
    transport_mode: str
    one_way_minutes_min: int
    one_way_minutes_max: int
    confidence: str = CommuteConfidence.MEDIUM.value

    def validate(self) -> None:
        if not self.provider_name.strip():
            raise ValueError("路线结果缺少提供方")
        if _enum_value(self.transport_mode) not in {item.value for item in TransportMode}:
            raise ValueError("路线结果交通方式无效")
        if (
            type(self.one_way_minutes_min) is not int
            or type(self.one_way_minutes_max) is not int
            or self.one_way_minutes_min < 0
            or self.one_way_minutes_min > self.one_way_minutes_max
        ):
            raise ValueError("路线时间范围无效")
        if _enum_value(self.confidence) not in {item.value for item in CommuteConfidence}:
            raise ValueError("路线结果置信度无效")


@dataclass(slots=True, repr=False)
class RouteRequest:
    origin: PrivateCandidateLocation
    destination: OpportunityLocation
    transport_mode: str
    max_transfers: int | None = None
    purpose: str = "commute_assessment"


@dataclass(slots=True)
class CommuteAssessment:
    assessment_id: str
    profile_id: str
    opportunity_id: str
    state: str
    transport_mode: str = ""
    one_way_minutes_min: int | None = None
    one_way_minutes_max: int | None = None
    straight_line_km: float | None = None
    provider_name: str = ""
    confidence: str = CommuteConfidence.UNKNOWN.value
    meets_preference: bool | None = None
    annual_commute_hours_min: float | None = None
    annual_commute_hours_max: float | None = None
    reason_codes: list[str] = field(default_factory=list)
    input_fingerprint: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.assessment_id = _clean_text(self.assessment_id, "通勤评估标识", 128)
        self.profile_id = _clean_text(self.profile_id, "档案标识", 128) or "primary"
        self.opportunity_id = _clean_text(self.opportunity_id, "岗位标识", 128)
        state = _enum_value(self.state)
        if not self.assessment_id or not self.opportunity_id:
            raise ValueError("通勤评估标识和岗位标识不能为空")
        if state not in {item.value for item in CommuteAssessmentState}:
            raise ValueError("通勤评估状态无效")
        if self.transport_mode and self.transport_mode not in {
            item.value for item in TransportMode
        }:
            raise ValueError("通勤评估交通方式无效")
        minutes_present = (
            self.one_way_minutes_min is not None
            or self.one_way_minutes_max is not None
        )
        if state != CommuteAssessmentState.ROUTE.value and minutes_present:
            raise ValueError("只有路线提供方结果可以包含通勤分钟")
        if state == CommuteAssessmentState.ROUTE.value:
            if (
                self.one_way_minutes_min is None
                or self.one_way_minutes_max is None
                or self.one_way_minutes_min < 0
                or self.one_way_minutes_min > self.one_way_minutes_max
                or not self.provider_name.strip()
            ):
                raise ValueError("路线评估必须包含提供方和有效分钟范围")
        if self.straight_line_km is not None and (
            not math.isfinite(float(self.straight_line_km))
            or self.straight_line_km < 0
        ):
            raise ValueError("直线距离无效")
        confidence = _enum_value(self.confidence)
        if confidence not in {item.value for item in CommuteConfidence}:
            raise ValueError("通勤评估置信度无效")
        self.state = state
        self.confidence = confidence
        self.reason_codes = list(
            dict.fromkeys(_clean_text(value, "通勤原因代码", 100) for value in self.reason_codes)
        )

    def to_storage_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "transport_mode": self.transport_mode,
            "one_way_minutes_min": self.one_way_minutes_min,
            "one_way_minutes_max": self.one_way_minutes_max,
            "straight_line_km": self.straight_line_km,
            "provider_name": self.provider_name,
            "confidence": self.confidence,
            "meets_preference": self.meets_preference,
            "annual_commute_hours_min": self.annual_commute_hours_min,
            "annual_commute_hours_max": self.annual_commute_hours_max,
            "reason_codes": list(self.reason_codes),
            "calculation_policy_version": COMMUTE_CALCULATION_POLICY_VERSION,
        }

    def to_public_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "assessmentId": self.assessment_id,
            "profileId": self.profile_id,
            "opportunityId": self.opportunity_id,
            "state": self.state,
            "transportMode": self.transport_mode,
            "oneWayMinutesRange": (
                {
                    "min": self.one_way_minutes_min,
                    "max": self.one_way_minutes_max,
                }
                if self.one_way_minutes_min is not None
                else None
            ),
            "straightLineKm": self.straight_line_km,
            "providerName": self.provider_name,
            "confidence": self.confidence,
            "meetsPreference": self.meets_preference,
            "annualCommuteHoursRange": (
                {
                    "min": self.annual_commute_hours_min,
                    "max": self.annual_commute_hours_max,
                }
                if self.annual_commute_hours_min is not None
                else None
            ),
            "reasonCodes": list(self.reason_codes),
            "calculationPolicyVersion": COMMUTE_CALCULATION_POLICY_VERSION,
            "annualizationAssumptions": (
                {"workingWeeksPerYear": 52}
                if self.annual_commute_hours_min is not None
                else None
            ),
            "estimatedAt": self.created_at,
            "createdAt": self.created_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CommuteAssessment:
        item = cls(
            assessment_id=str(payload.get("assessment_id", "")),
            profile_id=str(payload.get("profile_id", "primary")),
            opportunity_id=str(payload.get("opportunity_id", "")),
            state=str(payload.get("state", CommuteAssessmentState.UNKNOWN.value)),
            transport_mode=str(payload.get("transport_mode", "")),
            one_way_minutes_min=payload.get("one_way_minutes_min"),
            one_way_minutes_max=payload.get("one_way_minutes_max"),
            straight_line_km=payload.get("straight_line_km"),
            provider_name=str(payload.get("provider_name", "")),
            confidence=str(payload.get("confidence", CommuteConfidence.UNKNOWN.value)),
            meets_preference=payload.get("meets_preference"),
            annual_commute_hours_min=payload.get("annual_commute_hours_min"),
            annual_commute_hours_max=payload.get("annual_commute_hours_max"),
            reason_codes=list(payload.get("reason_codes", [])),
            input_fingerprint=str(payload.get("input_fingerprint", "")),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item
