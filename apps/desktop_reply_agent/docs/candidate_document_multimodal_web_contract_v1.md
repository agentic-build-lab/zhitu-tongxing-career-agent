# Candidate Document Multimodal Web Contract v1

状态：`FROZEN`  
版本：`candidate_document_multimodal_web_v1`  
日期：`2026-08-01`

本文冻结 Candidate Web 与后端之间的 T008 REST 契约。字段使用 `camelCase`；数据库与 Python 模型可以继续使用 `snake_case`，但 Web 投影必须严格按本文返回。响应不得包含本地绝对路径、保险箱路径、临时路径或原始文件系统名称。

## 1. 安全与通用约定

- 所有路由只接受同源本地会话。所有 `POST` 必须校验 `X-CSRF-Token`，并拒绝非预期 `Content-Type`、未知字段和超出限制的 body。
- `GET` 响应使用 `Cache-Control: no-store`。导入、核对、授权、撤销和视觉分析写入审计记录。
- 导入时 `X-Enable-Visual-Analysis` 必须为字符串 `false`；导入响应中的 `externalVisualAnalysisEnabled` 和 `externalCallsPerformed` 也必须为 `false`。
- 外部视觉分析必须同时满足：当前文档处于 active 状态、授权属于该文档与当前本人、授权未撤销且未过期、分析器一致、请求显式指定页码/图片序号/坐标区域。
- OCR 与视觉结果始终先处于 `draft_only`。核对通过只能生成证据草稿；`candidateFactCreated`、`resumeEligible`、`recruiterChatEligible` 必须保持 `false`，直到另一个证据确认流程由本人再次确认。
- `.doc` 只有在安全本地转换器已配置时可处理。宏、公式脚本、嵌入对象、归档包和任意二进制不得执行或解包。
- 统一错误 envelope：

```json
{
  "error": {
    "code": "stable_machine_code",
    "message": "可直接展示的中文说明",
    "details": {}
  },
  "meta": { "requestId": "request_id" }
}
```

建议状态码：`400` 参数/MIME/文件损坏，`401` 会话失效，`403` CSRF 或授权不满足，`404` 文档/结果不存在，`409` 指纹或 review fingerprint 冲突，`413` 字节/像素/页数/解压资源超限，`415` 格式不支持，`422` OCR/转换器/安全解析失败，`503` 所需本地 provider 未配置。

## 2. 冻结 DTO

以下字段均为必填，除非显式写为 `| null` 或 `?`。

```ts
type BoundingBox = {
  x: number;
  y: number;
  width: number;
  height: number;
  imageWidth: number;
  imageHeight: number;
};

type MultimodalRun = {
  runId: string;
  documentId: string;
  status: "completed" | "partial" | "ocr_required";
  detectedMime: string;
  fileSuffix: string;
  extractorVersion: string;
  warnings: string[];
  structureSegmentCount: number;
  ocrSpanCount: number;
  visualDraftCount: number;
  createdAt: string;
};

type OcrReviewItem = {
  itemType: "ocr_span";
  spanId: string;
  fingerprint: string;
  text: string;
  pageIndex: number;
  imageIndex: number;
  boundingBox: BoundingBox;
  engine: string;
  engineVersion: string;
  confidence: number;
  lowConfidenceThreshold: number;
  lowConfidence: boolean;
  rotationDegrees: 0 | 90 | 180 | 270;
  reviewState: "pending" | "accepted" | "rejected";
  factStatus: "draft_only";
  resumeEligible: false;
  recruiterChatEligible: false;
};

type VisualReviewItem = {
  itemType: "visual_inference";
  draftId: string;
  fingerprint: string;
  summary: string;
  pageIndex: number;
  imageIndex: number;
  boundingBox: BoundingBox | null;
  analyzer: string;
  analyzerVersion: string;
  confidence: number;
  lowConfidenceThreshold: number;
  lowConfidence: boolean;
  externalAnalyzer: boolean;
  authorizationId: string;
  reviewState: "pending";
  factStatus: "draft_only";
  resumeEligible: false;
  recruiterChatEligible: false;
};

type ExternalVisualAuthorization = {
  authorizationId: string;
  documentId: string;
  analyzer: string;
  purpose: string;
  status: "granted" | "revoked";
  expiresAt: string;
  createdAt: string;
  externalCallPerformed: false;
};

type MultimodalSummary = {
  documentId: string;
  run: MultimodalRun;
  pendingOcrCount: number;
  pendingVisualCount: number;
  lowConfidenceCount: number;
  externalVisualAuthorizationCount: number;
  reviewFingerprint: string;
};

type MultimodalCapabilities = {
  supportedExtensions: {
    p0: string[];
    p1: string[];
    conditional: string[];
  };
  blockedExtensions: string[];
  legacyDocRequiresSafeLocalConverter: true;
  legacyDocConverterAvailable: boolean;
  maxBytes: number;
  maxPixels: number;
  maxPages: number;
  docxEmbeddedImageOcrOptIn: true;
  externalVisualDefaultEnabled: false;
  externalVisualAuthorizationRequired: true;
  externalVisualAnalyzers: string[];
};

type MultimodalWorkspace = {
  contractVersion: "candidate_document_multimodal_web_v1";
  summary: {
    documentCount: number;
    pendingOcrCount: number;
    pendingVisualCount: number;
    lowConfidenceCount: number;
    externalVisualAuthorizationCount: number;
  };
  capabilities: MultimodalCapabilities;
  documents: MultimodalSummary[];
  safety: {
    macrosExecuted: false;
    formulaScriptsExecuted: false;
    archiveExtractionAllowed: false;
    externalVisualDefaultEnabled: false;
    unconfirmedResumeUseAllowed: false;
    unconfirmedRecruiterChatUseAllowed: false;
  };
  externalCallsPerformed: false;
};

type MultimodalReviewWorkspace = {
  contractVersion: "candidate_document_multimodal_web_v1";
  documentId: string;
  reviewFingerprint: string;
  run: MultimodalRun;
  pendingReview: {
    ocrSpanCount: number;
    visualDraftCount: number;
    lowConfidenceCount: number;
  };
  ocrSpans: OcrReviewItem[];
  visualDrafts: VisualReviewItem[];
  externalVisualAnalysis: {
    defaultEnabled: false;
    authorizationRequired: true;
    activeAuthorization: ExternalVisualAuthorization | null;
    availableAnalyzers: string[];
  };
  safety: {
    reviewRequiredBeforeEvidenceDraft: true;
    evidenceDraftRequiresSeparateFactConfirmation: true;
    unconfirmedResumeUseAllowed: false;
    unconfirmedRecruiterChatUseAllowed: false;
  };
  externalCallsPerformed: false;
};
```

`pageIndex` 为非负整数：`0` 表示独立图片，PDF/DOCX/PPTX 等分页内容从 `1` 开始。`imageIndex` 从 `1` 开始。坐标以校正后的原图像素为单位，必须同时返回 `imageWidth` 与 `imageHeight`。`lowConfidence` 必须由服务端依据同一条目返回的 `lowConfidenceThreshold` 计算，不能由浏览器自行猜测。

## 3. 路由

### 3.1 导入多模态文档

`POST /api/documents/multimodal-import`

请求：

- `Content-Type: application/octet-stream`
- body：原始文件 bytes
- `X-File-Name: encodeURIComponent(file.name)`
- `X-Enable-OCR: true|false`
- `X-DOCX-Embedded-Image-OCR: true|false`
- `X-Enable-Legacy-DOC-Conversion: true|false`
- `X-Enable-Visual-Analysis: false`（其他值必须拒绝）

支持范围：P0 为 PNG/JPG/JPEG/WebP/BMP/TIF/TIFF、图片型或扫描 PDF、DOCX（内嵌图片 OCR 可选）；P1 为 CSV/XLSX/PPTX/HTML/HTM/RTF/ODT；DOC 为条件格式，仅安全本地转换器可用且 header 明确为 `true` 时处理。

响应：

```ts
{
  data: {
    contractVersion: "candidate_document_multimodal_web_v1";
    created: boolean;
    document: CandidateDocument;
    pendingReview: {
      ocrSpanCount: number;
      visualDraftCount: number;
      lowConfidenceCount: number;
    };
    providerCalls: {
      ocr: number;
      pdfRasterizer: number;
      visual: 0;
      legacyDocConverter: number;
    };
    externalVisualAnalysisEnabled: false;
    externalCallsPerformed: false;
  };
  workspace: WorkspaceSnapshot;
  documentWorkspace: CandidateDocumentLifecycleWorkspace;
  multimodalWorkspace: MultimodalWorkspace;
}
```

导入成功并不等于内容已确认。OCR/视觉待核对结果不得直接桥接为 confirmed fact，也不得进入简历或 HR 草稿。

### 3.2 读取多模态总览

`GET /api/documents/multimodal-workspace`

响应：`{ data: MultimodalWorkspace }`。

无真实后端数据时应返回真实空态；不得返回演示样例。仅统计 active/可见文档及仍待核对的项目。

### 3.3 读取单文档待核对内容

`GET /api/documents/{documentId}/multimodal-review`

响应：`{ data: MultimodalReviewWorkspace }`。列表必须包含页码、图片序号、坐标、引擎/分析器及版本、置信度和低置信阈值。路径字段一律禁止。

### 3.4 核对 OCR 或视觉条目

`POST /api/documents/{documentId}/multimodal-review/items/{itemId}`

请求 body：

```ts
{
  itemType: "ocr_span" | "visual_inference";
  expectedFingerprint: string;
  expectedReviewFingerprint: string;
  decision: "accept_as_evidence_draft" | "reject";
  correctedText?: string;
}
```

约束：`accept_as_evidence_draft` 必须带非空 `correctedText`；`reject` 不得带无关字段。两个 fingerprint 不匹配返回 `409`。低置信条目必须保留明确人工核对审计，不能由批处理自动接受。

响应：

```ts
{
  data: {
    itemId: string;
    decision: "accept_as_evidence_draft" | "reject";
    evidenceDraftId: string; // reject 时返回空字符串
    candidateFactCreated: false;
    resumeEligible: false;
    recruiterChatEligible: false;
  };
  workspace: WorkspaceSnapshot;
  multimodalWorkspace: MultimodalWorkspace;
  reviewWorkspace: MultimodalReviewWorkspace;
}
```

### 3.5 为指定文档授予外部视觉权限

`POST /api/documents/{documentId}/external-visual-authorizations`

请求 body：

```ts
{
  expectedDocumentFingerprint: string;
  analyzer: string;
  purpose: string;
  expiresAt: string; // ISO-8601，必须是未来有限时间
  confirmed: true;
}
```

响应：

```ts
{
  data: ExternalVisualAuthorization;
  multimodalWorkspace: MultimodalWorkspace;
  reviewWorkspace: MultimodalReviewWorkspace;
}
```

授予权限本身不得发送图片，故 `data.externalCallPerformed` 必须为 `false`。

### 3.6 撤销外部视觉权限

`POST /api/documents/{documentId}/external-visual-authorizations/{authorizationId}/revoke`

请求 body：`{ "confirmed": true }`。

响应字段与授权路由相同，其中 `data.status` 必须为 `revoked`，`data.externalCallPerformed` 仍为 `false`。操作必须幂等；重复撤销可返回同一已撤销投影。

### 3.7 对显式区域运行外部视觉分析

`POST /api/documents/{documentId}/external-visual-analysis`

请求 body：

```ts
{
  expectedDocumentFingerprint: string;
  authorizationId: string;
  selections: Array<{
    pageIndex: number;
    imageIndex: number;
    boundingBox: BoundingBox;
  }>;
}
```

`selections` 必须非空、有限长度、无重复区域，坐标必须位于对应图片边界内。后端不得扩大为整份文档或未选择图片。

响应：

```ts
{
  data: {
    selectedRegionCount: number;
    externalCallPerformed: true;
    candidateFactCreated: false;
    resumeEligible: false;
    recruiterChatEligible: false;
  };
  multimodalWorkspace: MultimodalWorkspace;
  reviewWorkspace: MultimodalReviewWorkspace;
}
```

外部视觉返回值只能成为 `VisualReviewItem`，并继续处于 `pending` / `draft_only`。

## 4. 兼容与冻结规则

- v1 内不得重命名、删除字段或改变 literal false/true 的安全语义。新增可选字段需先更新本文、前端静态契约测试和后端契约测试。
- 计数必须与 `documents` / review 列表一致。任何写操作都返回最新 `multimodalWorkspace` 与 `reviewWorkspace`，避免前端自行推算安全状态。
- 前端只把折叠偏好保存在 `localStorage`；OCR、视觉、授权、核对决定和证据草稿必须以服务端/SQLite 为唯一事实来源。
- 生产 UI 不得在接口失败时回退到 demo 数据。演示模式必须明确标注且不产生网络写入。
