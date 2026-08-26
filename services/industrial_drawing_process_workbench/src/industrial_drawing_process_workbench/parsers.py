from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
import re

from pypdf import PdfReader

from .models import (
    Dimension,
    DrawingConflictError,
    DrawingDocument,
    Feature,
    SourceReference,
    fingerprint,
)


_DIMENSION = re.compile(r"^DIMENSION\|([^|]+)\|([0-9.]+)\|([0-9.]+)$")
_FEATURE = re.compile(r"^FEATURE\|([^|]+)\|(.+)$")


def _build_document(tagged: list[tuple[str, SourceReference]], source_path: str) -> DrawingDocument:
    metadata: dict[str, str] = {}
    dimensions: list[Dimension] = []
    features: list[Feature] = []
    for text, reference in tagged:
        if text.startswith("DRAWING_ID="):
            metadata["drawing_id"] = text.split("=", 1)[1].strip()
        elif text.startswith("REVISION="):
            metadata["revision"] = text.split("=", 1)[1].strip()
        elif text.startswith("MATERIAL="):
            metadata["material"] = text.split("=", 1)[1].strip()
        elif match := _DIMENSION.match(text):
            dimensions.append(
                Dimension(match.group(1), float(match.group(2)), float(match.group(3)), reference)
            )
        elif match := _FEATURE.match(text):
            features.append(Feature(match.group(1), match.group(2), reference))
    missing = [name for name in ("drawing_id", "revision", "material") if not metadata.get(name)]
    if missing:
        raise ValueError(f"missing required drawing metadata: {', '.join(missing)}")
    if not dimensions:
        raise ValueError("drawing must contain at least one dimension")
    source_payload = {
        "metadata": metadata,
        "dimensions": [asdict(item) for item in dimensions],
        "features": [asdict(item) for item in features],
    }
    return DrawingDocument(
        drawing_id=metadata["drawing_id"],
        revision=metadata["revision"],
        material=metadata["material"],
        dimensions=tuple(dimensions),
        features=tuple(features),
        source_paths=(source_path,),
        source_fingerprint=fingerprint(source_payload),
    )


class DxfParser:
    """Parses a deliberately bounded ASCII DXF TEXT subset used by the synthetic fixture."""

    def parse(self, path: str | Path) -> DrawingDocument:
        source = Path(path)
        lines = source.read_text(encoding="ascii").splitlines()
        while lines and not lines[-1].strip():
            lines.pop()
        if len(lines) % 2:
            raise ValueError("invalid DXF group-code pairing")
        pairs = [(lines[index].strip(), lines[index + 1].strip()) for index in range(0, len(lines), 2)]
        entities: list[dict[str, list[str]]] = []
        current: dict[str, list[str]] | None = None
        for code, value in pairs:
            if code == "0":
                if current:
                    entities.append(current)
                current = defaultdict(list)
                current["type"].append(value)
            elif current is not None:
                current[code].append(value)
        if current:
            entities.append(current)
        tagged: list[tuple[str, SourceReference]] = []
        for index, entity in enumerate(entities, start=1):
            if entity.get("type", [""])[0] not in {"TEXT", "MTEXT"}:
                continue
            handle = entity.get("5", [f"entity-{index}"])[0]
            for text in entity.get("1", []):
                tagged.append((text, SourceReference(source.as_posix(), "dxf_text", f"handle:{handle}")))
        return _build_document(tagged, source.as_posix())


class PdfDrawingParser:
    """Extracts the tagged title-block contract from each page of the synthetic PDF."""

    def parse(self, path: str | Path) -> DrawingDocument:
        source = Path(path)
        reader = PdfReader(str(source))
        tagged: list[tuple[str, SourceReference]] = []
        for page_number, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            for line_number, line in enumerate(text.splitlines(), start=1):
                value = line.strip()
                if value:
                    tagged.append(
                        (
                            value,
                            SourceReference(source.as_posix(), "pdf_text", f"page:{page_number}:line:{line_number}"),
                        )
                    )
        return _build_document(tagged, source.as_posix())


def merge_documents(*documents: DrawingDocument) -> DrawingDocument:
    if not documents:
        raise ValueError("at least one drawing document is required")
    first = documents[0]
    for document in documents[1:]:
        for field in ("drawing_id", "revision", "material"):
            if getattr(document, field) != getattr(first, field):
                raise DrawingConflictError(f"drawing {field} conflict")
    dimensions: dict[str, Dimension] = {}
    features: dict[str, Feature] = {}
    for document in documents:
        for item in document.dimensions:
            existing = dimensions.get(item.name)
            if existing and (existing.nominal_mm, existing.tolerance_mm) != (
                item.nominal_mm,
                item.tolerance_mm,
            ):
                raise DrawingConflictError(f"dimension conflict: {item.name}")
            dimensions.setdefault(item.name, item)
        for item in document.features:
            existing = features.get(item.name)
            if existing and existing.value != item.value:
                raise DrawingConflictError(f"feature conflict: {item.name}")
            features.setdefault(item.name, item)
    sources = tuple(dict.fromkeys(path for document in documents for path in document.source_paths))
    payload = {
        "drawing_id": first.drawing_id,
        "revision": first.revision,
        "material": first.material,
        "dimensions": [asdict(dimensions[name]) for name in sorted(dimensions)],
        "features": [asdict(features[name]) for name in sorted(features)],
        "sources": sources,
    }
    return DrawingDocument(
        drawing_id=first.drawing_id,
        revision=first.revision,
        material=first.material,
        dimensions=tuple(dimensions[name] for name in sorted(dimensions)),
        features=tuple(features[name] for name in sorted(features)),
        source_paths=sources,
        source_fingerprint=fingerprint(payload),
    )
