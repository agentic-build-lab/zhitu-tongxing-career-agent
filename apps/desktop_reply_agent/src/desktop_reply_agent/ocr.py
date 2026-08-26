from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
from typing import Protocol
import uuid

from PIL import Image

from .config import OcrSettings, app_data_directory
from .models import OcrToken


class OcrEngine(Protocol):
    def recognize(self, image: Image.Image) -> list[OcrToken]: ...

    def close(self) -> None: ...


class OcrConfigurationError(RuntimeError):
    pass


def tokens_from_easyocr_payload(
    payload: dict[str, object],
    minimum_confidence: float,
) -> list[OcrToken]:
    tokens: list[OcrToken] = []
    raw_results = payload.get("results", [])
    if not isinstance(raw_results, list):
        raise ValueError("EasyOCR 返回的 results 不是列表")
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text", "")).strip()
        confidence = float(item.get("confidence", 0.0))
        bbox = item.get("bbox", {})
        if not text or confidence < minimum_confidence or not isinstance(bbox, dict):
            continue
        tokens.append(
            OcrToken(
                text=text,
                confidence=confidence,
                left=int(bbox.get("left", 0)),
                top=int(bbox.get("top", 0)),
                right=int(bbox.get("right", 0)),
                bottom=int(bbox.get("bottom", 0)),
            )
        )
    return sorted(tokens, key=lambda token: (token.top, token.left))


class ExternalEasyOcrEngine:
    """Runs EasyOCR in the existing GPU environment without copying its models."""

    def __init__(self, settings: OcrSettings) -> None:
        self.settings = settings
        self._process: subprocess.Popen[str] | None = None
        self._responses: queue.Queue[str] = queue.Queue()
        self._stderr_tail: deque[str] = deque(maxlen=20)
        self._lock = threading.Lock()
        self._request_number = 0

    def _validate(self) -> tuple[Path, Path, Path]:
        python_path = Path(self.settings.easyocr_python).expanduser()
        model_path = Path(self.settings.easyocr_model_directory).expanduser()
        worker_path = Path(__file__).with_name("easyocr_worker.py")
        if not python_path.is_file():
            raise OcrConfigurationError(
                "找不到 EasyOCR Python 环境，请在设置中选择 .venv_gpu\\Scripts\\python.exe"
            )
        if not model_path.is_dir():
            raise OcrConfigurationError("找不到 EasyOCR 模型目录")
        missing = [
            name
            for name in ("zh_sim_g2.pth", "craft_mlt_25k.pth")
            if not (model_path / name).is_file()
        ]
        if missing:
            raise OcrConfigurationError(
                f"EasyOCR 模型不完整，缺少：{', '.join(missing)}"
            )
        return python_path.resolve(), model_path.resolve(), worker_path.resolve()

    def _collect_stream(self, stream: object, target: queue.Queue[str] | deque[str]) -> None:
        if stream is None:
            return
        for line in stream:  # type: ignore[union-attr]
            normalized = line.rstrip("\r\n")
            if isinstance(target, queue.Queue):
                target.put(normalized)
            else:
                target.append(normalized)

    def _start(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        python_path, model_path, worker_path = self._validate()
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        environment = os.environ.copy()
        environment["PYTHONUTF8"] = "1"
        self._process = subprocess.Popen(
            [
                str(python_path),
                str(worker_path),
                "--model-dir",
                str(model_path),
                "--gpu",
                self.settings.easyocr_gpu,
                "--serve",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creation_flags,
            env=environment,
        )
        threading.Thread(
            target=self._collect_stream,
            args=(self._process.stdout, self._responses),
            daemon=True,
        ).start()
        threading.Thread(
            target=self._collect_stream,
            args=(self._process.stderr, self._stderr_tail),
            daemon=True,
        ).start()
        ready = self._read_json(self.settings.easyocr_timeout_seconds)
        if ready.get("type") != "ready":
            self.close()
            raise RuntimeError(f"EasyOCR 工作进程启动失败：{ready}")

    def _read_json(self, timeout: float) -> dict[str, object]:
        deadline = time.monotonic() + timeout
        line = ""
        while time.monotonic() < deadline:
            try:
                line = self._responses.get(timeout=min(0.25, max(0.01, deadline - time.monotonic())))
                break
            except queue.Empty:
                if self._process is not None and self._process.poll() is not None:
                    details = " | ".join(self._stderr_tail)
                    raise RuntimeError(
                        f"EasyOCR 工作进程已退出（code={self._process.returncode}）。{details}"
                    )
        if not line:
            details = " | ".join(self._stderr_tail)
            raise TimeoutError(f"EasyOCR 响应超时。{details}".strip())
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"EasyOCR 返回了无效 JSON：{line[:200]}") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("EasyOCR 返回的根对象不是 JSON object")
        return payload

    def recognize(self, image: Image.Image) -> list[OcrToken]:
        with self._lock:
            self._start()
            assert self._process is not None and self._process.stdin is not None
            temp_directory = app_data_directory() / "runtime_temp"
            temp_directory.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                suffix=".png",
                prefix="chat_capture_",
                dir=temp_directory,
                delete=False,
            ) as temporary_file:
                image_path = Path(temporary_file.name)
            try:
                image.save(image_path, format="PNG")
                self._request_number += 1
                request_id = f"{self._request_number}-{uuid.uuid4().hex[:8]}"
                self._process.stdin.write(
                    json.dumps(
                        {"id": request_id, "image_path": str(image_path)},
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                self._process.stdin.flush()
                response = self._read_json(self.settings.easyocr_timeout_seconds)
                if response.get("id") != request_id:
                    raise RuntimeError("EasyOCR 响应与请求不匹配")
                if response.get("ok") is not True:
                    raise RuntimeError(f"EasyOCR 识别失败：{response.get('error', '未知错误')}")
                return tokens_from_easyocr_payload(
                    response,
                    self.settings.minimum_confidence,
                )
            finally:
                try:
                    image_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def close(self) -> None:
        process, self._process = self._process, None
        if process is None or process.poll() is not None:
            return
        try:
            if process.stdin is not None:
                process.stdin.write('{"id":"shutdown","command":"stop"}\n')
                process.stdin.flush()
            process.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()


class TesseractOcrEngine:
    def __init__(self, settings: OcrSettings) -> None:
        self.settings = settings

    def recognize(self, image: Image.Image) -> list[OcrToken]:
        import pytesseract
        from pytesseract import Output

        executable = self.settings.tesseract_executable.strip()
        if executable:
            pytesseract.pytesseract.tesseract_cmd = executable
        data = pytesseract.image_to_data(
            image,
            lang=self.settings.tesseract_language,
            output_type=Output.DICT,
        )
        tokens: list[OcrToken] = []
        for index, raw_text in enumerate(data["text"]):
            text = str(raw_text).strip()
            try:
                confidence = float(data["conf"][index]) / 100.0
            except (TypeError, ValueError):
                confidence = 0.0
            if not text or confidence < self.settings.minimum_confidence:
                continue
            left = int(data["left"][index])
            top = int(data["top"][index])
            width = int(data["width"][index])
            height = int(data["height"][index])
            tokens.append(
                OcrToken(
                    text=text,
                    confidence=confidence,
                    left=left,
                    top=top,
                    right=left + width,
                    bottom=top + height,
                )
            )
        return sorted(tokens, key=lambda token: (token.top, token.left))

    def close(self) -> None:
        return


def create_ocr_engine(settings: OcrSettings) -> OcrEngine:
    if settings.engine == "easyocr_external":
        return ExternalEasyOcrEngine(settings)
    if settings.engine == "tesseract":
        return TesseractOcrEngine(settings)
    raise OcrConfigurationError(f"不支持的 OCR 引擎：{settings.engine}")
