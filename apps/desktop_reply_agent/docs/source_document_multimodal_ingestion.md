# Source document multimodal ingestion (T-008)

## Scope

This module is the isolated backend foundation for candidate-side source-document ingestion. It does not change the application schema version, Candidate Web, recruiter automation, customer-service code, or any external delivery path. The later integration migration may install the additive draft v16 tables after T-007 is stable.

The implementation is local-first:

- it performs no network request and never downloads an OCR model;
- OCR, PDF rasterization, and legacy `.doc` conversion accept only injected providers that explicitly declare `local_only=True`;
- an external visual analyzer is not called unless the repository contains an active authorization for the exact document and analyzer;
- parsed text, OCR spans, and visual interpretations are all persisted as `draft_only`, and visual output is always `pending` with claim type `model_inference_draft`.

## Modules and contract

- `source_document_multimodal_ingestion.py`: content detection, safety limits, format parsing, provider boundaries, fingerprint construction, and orchestration.
- `source_document_multimodal_models.py`: immutable run, positioned segment, OCR span, visual draft, bounding-box, authorization, and bundle contracts.
- `source_document_multimodal_repository.py`: atomic/idempotent persistence, authorization lifecycle, read-back fingerprint verification, and minimal audit events.
- `source_document_multimodal_schema.py`: additive v16 draft tables and an explicit data-loss rollback. It intentionally does not update `PRAGMA user_version`.

`input_fingerprint` covers the document ID, file hash, detected MIME, suffix, extractor version, bounded public provider contracts, authorization fingerprint, selected options, and safety-limit fingerprint. A repeat request returns the existing bundle before any OCR, rasterizer, converter, or visual-provider call. `artifact_fingerprint` covers every structured segment, OCR span, and visual draft. Persisted payload fingerprints are verified when read back.

No file path, source bytes, image bytes, provider credential, provider exception message, or candidate fact is written to the multimodal audit log. Failed runs record only the bounded exception class and contract fingerprint; provider failure leaves no partial ingestion run or artifacts.

## Supported formats

| Format | Extraction and locator behavior | Safety behavior |
| --- | --- | --- |
| PNG, JPEG, WebP, BMP | One image unit, OCR position includes page, image index, bounding box, rotation, engine/version, confidence, and review state | Magic-byte MIME check, decoder-format cross-check, corruption handling, per-frame and total pixel limits |
| TIFF | Every frame is a separately bounded page/image unit | Frame-count, per-frame pixel, total-pixel, corruption, and rotation checks |
| PDF | Existing text is segmented by page; blank/scanned pages may be rasterized by an injected local provider and passed to local OCR | Encryption and page limits; no bundled renderer, download, or network fallback |
| DOCX | Paragraphs and table cells retain structure; embedded image OCR is off unless explicitly selected | ZIP path, encryption, entry, expanded-size and ratio limits; macros, ActiveX and embedded OLE rejected; external relationships never opened |
| CSV | Non-empty cells retain row/cell coordinates | UTF-8 and control-character checks; formula-like values remain inert text |
| XLSX | Cached values retain sheet/cell/row/column; formula presence is recorded | Formula expressions are never evaluated or exposed as an executed result; macros/OLE rejected; external relationships ignored |
| PPTX | Text retains slide/shape/paragraph; tables retain slide/table/row/cell | Macros/OLE rejected; external relationships ignored |
| HTML | Headings, paragraphs, lists, table cells, and similar regions retain structural locators | Scripts, frames, objects, embeds, templates, and styles are ignored; no link is fetched |
| RTF | Plain paragraphs retain paragraph indexes | Embedded object/OLE payloads rejected; fields and non-text destinations ignored |
| ODT | Blocks and table cells retain structure | ZIP limits apply; scripts, macros and embedded objects rejected; external content is not fetched |
| legacy `.doc` | Only output from an explicitly selected injected local converter is accepted, then revalidated as safe DOCX | Default is unsupported; the converter receives bytes rather than an arbitrary path |

Raw archives and arbitrary binaries are never accepted as documents. The detector uses file content before comparing it with the lowercase suffix. For inherently signature-less text formats, UTF-8 decoding and structural parsing are required; HTML markers take precedence so renamed HTML is not accepted as CSV.

## Provider interfaces

The service accepts four optional interfaces:

1. `LocalOcrProvider.recognize(image, context)` returns bounded `OcrRecognition` values. Its bounding box must exactly match the normalized image dimensions.
2. `LocalPdfRasterizer.rasterize(pdf_bytes, page_indices, max_pixels_per_page)` returns every requested page exactly once as `RasterizedPage`.
3. `VisualAnalyzer.analyze(image, context)` returns `VisualRecognition` drafts. When `external=True`, the exact active authorization is mandatory before the first call. A non-external analyzer must explicitly declare `local_only=True`.
4. `LocalLegacyDocConverter.convert_to_docx(bytes)` returns bytes that must independently pass DOCX MIME and container validation.

Provider IDs and versions are bounded safe identifiers and are part of the input fingerprint. The service records actual call counts in `MultimodalIngestionResult`; cache hits report zero calls.

## Review and fact boundary

- Every OCR result starts in `pending`; confidence below the selected threshold is also labeled `low_confidence`.
- Every visual interpretation remains `pending` and `draft_only` regardless of confidence.
- Database checks reject any parsed/OCR/visual artifact whose `fact_status` is not `draft_only`.
- These tables are not a confirmed-fact store. A later user-confirmation workflow must create candidate evidence/facts through the existing evidence boundary; direct promotion is intentionally absent here.

## Verification

Offline fake-provider tests cover all supported image types, TIFF frames, JPEG EXIF rotation, scanned PDF rasterization, optional DOCX image OCR, bounding boxes, confidence and review state, external visual authorization/revocation, local visual drafts, deterministic cache behavior, audit records, payload tamper detection, non-local provider rejection, MIME mismatch, corruption, pixel/frame limits, path traversal, ZIP bombs, macro/OLE rejection, CSV/XLSX/PPTX/HTML/RTF/ODT locators, formulas/scripts not executing, raw archive rejection, and the explicit legacy `.doc` converter gate.
