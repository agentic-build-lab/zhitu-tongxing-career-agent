import type { AdministrativeDivisionRef } from "./api";
import chinaPca2023 from "./data/china_pca_2023.json";

export type AdministrativeDivisionLevel =
  | "country"
  | "province"
  | "city"
  | "district"
  | "county";

export interface AdministrativeDivisionCatalogEntry {
  catalogId: string;
  level: AdministrativeDivisionLevel;
  parentCatalogId: string;
  division: AdministrativeDivisionRef;
  sourceState: "official" | "manual_unknown";
}

interface ChinaPcaArea {
  code: string;
  name: string;
}

interface ChinaPcaCity extends ChinaPcaArea {
  children?: ChinaPcaArea[];
}

interface ChinaPcaProvince extends ChinaPcaArea {
  children?: ChinaPcaCity[];
}

export const CANDIDATE_DIVISION_CATALOG_METADATA = {
  version: "cn_pca_2023_with_special_regions_2026_08_19",
  asOf: "2023-06-30",
  verifiedAt: "2026-08-19",
  sourceName: "Administrative-divisions-of-China",
  sourceUrl: "https://github.com/modood/Administrative-divisions-of-China/blob/master/dist/pca-code.json",
  sourceLicense: "WTFPL-2.0",
  nationalCodeStandardName: "GB/T 2260-2007 中华人民共和国行政区划代码",
  nationalCodeStandardUrl: "https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=C9C488FD717AFDCD52157F41C3302C6D",
  nationalCodeStandardAsOf: "2023-12-28",
  coverage: "全国 34 个省级行政区；内地 342 个市级目录、3056 个区县级目录",
  updateNotice: "市、区县目录采用公开可复核的 2023 年末次完整数据；港澳台保留省级选择。行政区调整时允许用户自定义补充，不把旧代码伪装成实时数据。",
  statisticsCodeNotice: "国家统计局自 2024 年 10 月起不再公开具体统计用区划代码，因此系统明确显示目录日期，并保留用户自定义补充入口。",
  statisticsCodeNoticeUrl: "https://www.stats.gov.cn/hd/lyzx/zxgk/202509/t20250903_1960996.html",
} as const;

const builtinChinaDivision: AdministrativeDivisionRef = {
  code: "CN",
  name: "中国",
  catalogSource: "builtin_iso_3166_country_catalog",
  catalogAsOf: "2026-06-30",
};

function catalogDivision(code: string, name: string): AdministrativeDivisionRef {
  return {
    code,
    name,
    catalogSource: CANDIDATE_DIVISION_CATALOG_METADATA.sourceUrl,
    catalogAsOf: CANDIDATE_DIVISION_CATALOG_METADATA.asOf,
  };
}

function provinceCode(code: string) {
  return code.length === 2 ? `${code}0000` : code;
}

function cityCode(code: string) {
  return code.length === 4 ? `${code}00` : code;
}

function areaLevel(name: string): AdministrativeDivisionLevel {
  return /(?:县|旗|自治县|自治旗|林区)$/.test(name) ? "county" : "district";
}

const importedCatalog: AdministrativeDivisionCatalogEntry[] = [];

for (const province of chinaPca2023 as ChinaPcaProvince[]) {
  const provinceCatalogId = `province_${province.code}`;
  importedCatalog.push({
    catalogId: provinceCatalogId,
    level: "province",
    parentCatalogId: "country_cn",
    division: catalogDivision(provinceCode(province.code), province.name),
    sourceState: "official",
  });
  for (const city of province.children ?? []) {
    const cityCatalogId = `city_${city.code}`;
    const displayName = city.name === "市辖区" && province.name.endsWith("市")
      ? province.name
      : city.name;
    importedCatalog.push({
      catalogId: cityCatalogId,
      level: "city",
      parentCatalogId: provinceCatalogId,
      division: catalogDivision(cityCode(city.code), displayName),
      sourceState: "official",
    });
    for (const area of city.children ?? []) {
      const level = areaLevel(area.name);
      importedCatalog.push({
        catalogId: `${level}_${area.code}`,
        level,
        parentCatalogId: cityCatalogId,
        division: catalogDivision(area.code, area.name),
        sourceState: "official",
      });
    }
  }
}

const specialProvinceCatalog: AdministrativeDivisionCatalogEntry[] = [
  ["71", "710000", "台湾省"],
  ["81", "810000", "香港特别行政区"],
  ["82", "820000", "澳门特别行政区"],
].filter(([prefix]) => !importedCatalog.some((item) => item.catalogId === `province_${prefix}`))
  .map(([prefix, code, name]) => ({
    catalogId: `province_${prefix}`,
    level: "province" as const,
    parentCatalogId: "country_cn",
    division: catalogDivision(code, name),
    sourceState: "official" as const,
  }));

export const CANDIDATE_DIVISION_CATALOG: AdministrativeDivisionCatalogEntry[] = [
  {
    catalogId: "country_cn",
    level: "country",
    parentCatalogId: "",
    division: builtinChinaDivision,
    sourceState: "official",
  },
  ...importedCatalog,
  ...specialProvinceCatalog,
];

const catalogById = new Map(
  CANDIDATE_DIVISION_CATALOG.map((item) => [item.catalogId, item]),
);
const childrenByParent = new Map<string, AdministrativeDivisionCatalogEntry[]>();
for (const item of CANDIDATE_DIVISION_CATALOG) {
  const children = childrenByParent.get(item.parentCatalogId) ?? [];
  children.push(item);
  childrenByParent.set(item.parentCatalogId, children);
}

export function candidateDivisionEntry(catalogId: string) {
  return catalogById.get(catalogId) ?? null;
}

export function candidateDivisionChildren(parentCatalogId: string) {
  return childrenByParent.get(parentCatalogId) ?? [];
}
