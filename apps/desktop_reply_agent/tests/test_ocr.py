from __future__ import annotations

import pytest

from desktop_reply_agent.config import OcrSettings
from desktop_reply_agent.ocr import (
    ExternalEasyOcrEngine,
    OcrConfigurationError,
    TesseractOcrEngine,
    create_ocr_engine,
    tokens_from_easyocr_payload,
)


def test_tokens_from_easyocr_payload_filters_and_sorts_results() -> None:
    payload = {
        "id": "request-1",
        "ok": True,
        "results": [
            {
                "text": " second ",
                "confidence": 0.91,
                "bbox": {"left": 100, "top": 80, "right": 180, "bottom": 105},
            },
            {
                "text": "first-right",
                "confidence": "0.95",
                "bbox": {"left": 120, "top": 20, "right": 230, "bottom": 45},
            },
            {
                "text": "first-left",
                "confidence": 0.80,
                "bbox": {"left": 10, "top": 20, "right": 90, "bottom": 45},
            },
            {
                "text": "low confidence",
                "confidence": 0.49,
                "bbox": {"left": 1, "top": 1, "right": 2, "bottom": 2},
            },
            {
                "text": "   ",
                "confidence": 0.99,
                "bbox": {"left": 1, "top": 1, "right": 2, "bottom": 2},
            },
            "worker diagnostic line",
        ],
    }

    tokens = tokens_from_easyocr_payload(payload, minimum_confidence=0.50)

    assert [token.text for token in tokens] == [
        "first-left",
        "first-right",
        "second",
    ]
    assert tokens[0].confidence == 0.80
    assert (tokens[0].left, tokens[0].top, tokens[0].right, tokens[0].bottom) == (
        10,
        20,
        90,
        45,
    )


def test_tokens_from_easyocr_payload_rejects_non_list_results() -> None:
    with pytest.raises(ValueError):
        tokens_from_easyocr_payload({"results": {"text": "not a list"}}, 0.5)


def test_create_ocr_engine_is_data_driven_and_does_not_start_worker() -> None:
    easyocr_engine = create_ocr_engine(OcrSettings(engine="easyocr_external"))
    tesseract_engine = create_ocr_engine(OcrSettings(engine="tesseract"))

    assert isinstance(easyocr_engine, ExternalEasyOcrEngine)
    assert easyocr_engine._process is None
    assert isinstance(tesseract_engine, TesseractOcrEngine)


def test_create_ocr_engine_rejects_unknown_engine() -> None:
    with pytest.raises(OcrConfigurationError):
        create_ocr_engine(OcrSettings(engine="unknown"))

