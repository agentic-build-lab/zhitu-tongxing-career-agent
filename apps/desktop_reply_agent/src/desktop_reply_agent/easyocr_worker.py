from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="EasyOCR JSON-line worker")
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--gpu", choices=("auto", "on", "off"), default="auto")
    parser.add_argument("--image")
    parser.add_argument("--serve", action="store_true")
    return parser.parse_args()


def _make_reader(model_directory: str, gpu_mode: str) -> tuple[Any, Any, bool]:
    import easyocr
    import torch

    cuda_available = bool(torch.cuda.is_available())
    use_gpu = cuda_available if gpu_mode == "auto" else gpu_mode == "on"
    if use_gpu and not cuda_available:
        raise RuntimeError("requested_gpu_unavailable")
    model_path = Path(model_directory).expanduser().resolve()
    required_models = ("zh_sim_g2.pth", "craft_mlt_25k.pth")
    missing = [name for name in required_models if not (model_path / name).exists()]
    if missing:
        raise FileNotFoundError(f"missing_easyocr_models:{','.join(missing)}")
    reader = easyocr.Reader(
        ["ch_sim", "en"],
        gpu=use_gpu,
        model_storage_directory=str(model_path),
        user_network_directory=str(model_path),
        download_enabled=False,
        verbose=False,
    )
    return reader, easyocr, use_gpu


def _recognize(reader: Any, image_path: str) -> dict[str, Any]:
    import cv2

    resolved_path = Path(image_path).expanduser().resolve()
    image = cv2.imread(str(resolved_path))
    if image is None:
        raise RuntimeError("image_unreadable")
    height, width = image.shape[:2]
    results: list[dict[str, Any]] = []
    for points, text, confidence in reader.readtext(
        image,
        detail=1,
        paragraph=False,
    ):
        xs = [float(point[0]) for point in points]
        ys = [float(point[1]) for point in points]
        results.append(
            {
                "text": str(text).strip(),
                "confidence": round(float(confidence), 6),
                "bbox": {
                    "left": round(min(xs)),
                    "top": round(min(ys)),
                    "right": round(max(xs)),
                    "bottom": round(max(ys)),
                },
            }
        )
    return {
        "image_width": width,
        "image_height": height,
        "results": results,
    }


def _write(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def _serve(reader: Any, version: str, use_gpu: bool) -> int:
    _write(
        {
            "type": "ready",
            "engine": "easyocr",
            "version": version,
            "device": "cuda" if use_gpu else "cpu",
        }
    )
    for line in sys.stdin:
        request_id: str | int | None = None
        try:
            request = json.loads(line)
            request_id = request.get("id")
            if request.get("command") == "stop":
                _write({"id": request_id, "ok": True, "stopped": True})
                return 0
            payload = _recognize(reader, str(request["image_path"]))
            _write({"id": request_id, "ok": True, **payload})
        except Exception as exc:  # Worker boundary: return an actionable error.
            _write(
                {
                    "id": request_id,
                    "ok": False,
                    "error": f"{type(exc).__name__}:{exc}",
                }
            )
    return 0


def main() -> int:
    args = _parse_args()
    reader, easyocr, use_gpu = _make_reader(args.model_dir, args.gpu)
    if args.serve:
        return _serve(reader, easyocr.__version__, use_gpu)
    if not args.image:
        raise ValueError("--image is required unless --serve is used")
    _write(
        {
            "ok": True,
            "engine": "easyocr",
            "version": easyocr.__version__,
            "device": "cuda" if use_gpu else "cpu",
            **_recognize(reader, args.image),
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
