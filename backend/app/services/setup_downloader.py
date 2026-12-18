from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Coroutine

import httpx

from app.config import GGUF_MODELS_DIR, LLAMA_SERVER_BIN

MODEL_CATALOG: dict[str, dict[str, str]] = {
    "qwen2.5-3b": {
        "key": "qwen2.5-3b",
        "title": "Qwen2.5-3B (Nhanh & Nhẹ — ~1.96 GB)",
        "desc": "Phù hợp mọi máy văn phòng (RAM 8–16 GB, CPU hoặc GPU 4 GB).",
        "tier": "Nhẹ",
        "filename": "qwen2.5-3b-instruct-q4_k_m.gguf",
        "url": "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf",
    },
    "qwen2.5-7b": {
        "key": "qwen2.5-7b",
        "title": "Qwen2.5-7B (Cân bằng & Tiếng Việt chuẩn — ~4.36 GB)",
        "desc": "Khuyên dùng cho chấm bài Cử nhân cục bộ (RAM 16 GB, GPU 4–8 GB VRAM).",
        "tier": "Khuyên dùng",
        "filename": "Qwen2.5-7B-Instruct-Q4_K_M.gguf",
        "url": "https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q4_K_M.gguf",
    },
    "gemma-2-9b": {
        "key": "gemma-2-9b",
        "title": "Gemma-2-9B-It (Văn chương & Cảm thụ — ~5.76 GB)",
        "desc": "Diễn đạt phê bình văn học mượt mà, tinh tế (GPU 6–8 GB+ hoặc RAM 16–24 GB).",
        "tier": "Văn chương",
        "filename": "gemma-2-9b-it-Q4_K_M.gguf",
        "url": "https://huggingface.co/bartowski/gemma-2-9b-it-GGUF/resolve/main/gemma-2-9b-it-Q4_K_M.gguf",
    },
    "qwen2.5-14b": {
        "key": "qwen2.5-14b",
        "title": "Qwen2.5-14B (Phân tích sâu Cao học — ~8.99 GB)",
        "desc": "Rất mạnh về lập luận học thuật & check AI cục bộ (GPU 8–12 GB+ hoặc RAM 24–32 GB).",
        "tier": "Máy mạnh",
        "filename": "Qwen2.5-14B-Instruct-Q4_K_M.gguf",
        "url": "https://huggingface.co/bartowski/Qwen2.5-14B-Instruct-GGUF/resolve/main/Qwen2.5-14B-Instruct-Q4_K_M.gguf",
    },
    "qwen2.5-32b": {
        "key": "qwen2.5-32b",
        "title": "Qwen2.5-32B (Đỉnh cao máy trạm — ~19.8 GB)",
        "desc": "Dành cho PC cấu hình khủng (GPU 16–24 GB VRAM hoặc RAM 32–64 GB).",
        "tier": "Siêu cấp",
        "filename": "Qwen2.5-32B-Instruct-Q4_K_M.gguf",
        "url": "https://huggingface.co/bartowski/Qwen2.5-32B-Instruct-GGUF/resolve/main/Qwen2.5-32B-Instruct-Q4_K_M.gguf",
    },
    "gemma-4-e4b": {
        "key": "gemma-4-e4b",
        "title": "Gemma 4 E4B (Thế hệ mới gọn nhẹ — ~4.64 GB)",
        "desc": "Gemma 4 mới nhất của Google, đọc văn học & đa ngôn ngữ mượt (GPU 6–8 GB hoặc RAM 16 GB).",
        "tier": "Mới 2026",
        "filename": "gemma-4-E4B-it-Q4_K_M.gguf",
        "url": "https://huggingface.co/unsloth/gemma-4-E4B-it-GGUF/resolve/main/gemma-4-E4B-it-Q4_K_M.gguf",
    },
    "gemma-4-12b": {
        "key": "gemma-4-12b",
        "title": "Gemma 4 12B (Cảm thụ văn học sắc nét — ~6.63 GB)",
        "desc": "Gemma 4 cỡ trung, phân tích & nhận xét văn học sâu sắc (GPU 8–12 GB hoặc RAM 16–24 GB).",
        "tier": "Văn chương",
        "filename": "gemma-4-12b-it-Q4_K_M.gguf",
        "url": "https://huggingface.co/unsloth/gemma-4-12b-it-GGUF/resolve/main/gemma-4-12b-it-Q4_K_M.gguf",
    },
    "qwen3.8-27b": {
        "key": "qwen3.8-27b",
        "title": "Qwen 3.8 27B (Suy luận học thuật Cao học — ~15.43 GB)",
        "desc": "Qwen 3.8 mới nhất (Dynamic Q4_K_M), lập luận & check AI cực mạnh (GPU 16–24 GB hoặc RAM 32 GB+).",
        "tier": "Cao cấp",
        "filename": "Qwen3.8-27B-UD-Q4_K_M.gguf",
        "url": "https://huggingface.co/unsloth/Qwen3.8-27B-GGUF/resolve/main/Qwen3.8-27B-UD-Q4_K_M.gguf",
    },
}


@dataclass
class DownloadState:
    downloading: bool = False
    model_key: str = ""
    filename: str = ""
    downloaded_bytes: int = 0
    total_bytes: int = 0
    speed_bps: float = 0.0
    status_text: str = ""
    error: str | None = None
    completed: bool = False


def get_installed_ggufs() -> list[str]:
    GGUF_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    return sorted(p.name for p in GGUF_MODELS_DIR.glob("*.gguf"))


def get_active_local_model() -> str:
    installed = get_installed_ggufs()
    if not installed:
        return ""
    hint = GGUF_MODELS_DIR / ".active_model"
    if hint.exists():
        chosen = hint.read_text(encoding="utf-8", errors="ignore").strip()
        if chosen in installed:
            return chosen
    for pat in ("32b", "27b", "14b", "12b", "9b", "7b", "e4b"):
        for name in installed:
            if pat in name.lower():
                return name
    return installed[0]


def set_active_local_model(filename: str) -> str:
    installed = get_installed_ggufs()
    if filename not in installed:
        raise ValueError(f"Không tìm thấy model cục bộ '{filename}' trong {GGUF_MODELS_DIR}")
    (GGUF_MODELS_DIR / ".active_model").write_text(filename, encoding="utf-8")
    return filename


class ModelSetupManager:
    def __init__(self) -> None:
        self.state = DownloadState()
        self._task: asyncio.Task[Any] | None = None

    def get_status(self) -> dict[str, Any]:
        installed = get_installed_ggufs()
        pct = 0.0
        if self.state.total_bytes > 0:
            pct = min(100.0, round(self.state.downloaded_bytes * 100.0 / self.state.total_bytes, 1))
        return {
            "has_model": len(installed) > 0,
            "llama_binary_present": LLAMA_SERVER_BIN.exists(),
            "installed_models": installed,
            "active_local_model": get_active_local_model(),
            "catalog": list(MODEL_CATALOG.values()),
            "downloading": self.state.downloading,
            "model_key": self.state.model_key,
            "filename": self.state.filename,
            "progress_pct": pct,
            "downloaded_mb": round(self.state.downloaded_bytes / (1024 * 1024), 1),
            "total_mb": round(self.state.total_bytes / (1024 * 1024), 1),
            "speed_mbs": round(self.state.speed_bps / (1024 * 1024), 2),
            "status_text": self.state.status_text,
            "error": self.state.error,
            "completed": self.state.completed,
        }

    def start_download(
        self,
        model_key: str,
        on_complete_cb: Callable[[str], Coroutine[Any, Any, None]] | None = None,
    ) -> dict[str, Any]:
        if model_key not in MODEL_CATALOG:
            raise ValueError("Model không hợp lệ.")
        if self.state.downloading and self._task and not self._task.done():
            return self.get_status()

        spec = MODEL_CATALOG[model_key]
        self.state = DownloadState(
            downloading=True,
            model_key=model_key,
            filename=spec["filename"],
            status_text=f"Đang kết nối HuggingFace để tải {spec['title']}...",
        )
        self._task = asyncio.create_task(self._download_worker(spec, on_complete_cb))
        return self.get_status()

    async def _download_worker(
        self,
        spec: dict[str, str],
        on_complete_cb: Callable[[str], Coroutine[Any, Any, None]] | None = None,
    ) -> None:
        GGUF_MODELS_DIR.mkdir(parents=True, exist_ok=True)
        final_path = GGUF_MODELS_DIR / spec["filename"]
        part_path = GGUF_MODELS_DIR / f"{spec['filename']}.part"

        if final_path.exists() and final_path.stat().st_size > 100_000_000:
            set_active_local_model(spec["filename"])
            self.state.downloading = False
            self.state.completed = True
            self.state.downloaded_bytes = final_path.stat().st_size
            self.state.total_bytes = final_path.stat().st_size
            self.state.status_text = "Model đã có sẵn trên máy!"
            if on_complete_cb:
                await on_complete_cb(spec["filename"])
            return

        resume_pos = part_path.stat().st_size if part_path.exists() else 0
        headers = {"User-Agent": "NestorBrainSetup/1.0"}
        if resume_pos > 0:
            headers["Range"] = f"bytes={resume_pos}-"

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=60.0), follow_redirects=True) as client:
                async with client.stream("GET", spec["url"], headers=headers) as resp:
                    if resp.status_code not in (200, 206):
                        raise RuntimeError(f"Máy chủ trả lỗi HTTP {resp.status_code}")

                    if resp.status_code == 200:
                        resume_pos = 0
                        mode = "wb"
                        total = int(resp.headers.get("content-length") or 0)
                    else:
                        mode = "ab"
                        content_range = resp.headers.get("content-range", "")
                        if "/" in content_range:
                            total = int(content_range.split("/")[-1])
                        else:
                            total = resume_pos + int(resp.headers.get("content-length") or 0)

                    self.state.downloaded_bytes = resume_pos
                    self.state.total_bytes = total
                    self.state.status_text = f"Đang tải {spec['filename']}..."

                    t_start = time.time()
                    session_bytes = 0
                    with open(part_path, mode) as f:
                        async for chunk in resp.aiter_bytes(chunk_size=262144):
                            if not chunk:
                                continue
                            f.write(chunk)
                            n = len(chunk)
                            self.state.downloaded_bytes += n
                            session_bytes += n
                            dt = max(0.2, time.time() - t_start)
                            self.state.speed_bps = session_bytes / dt

            part_path.replace(final_path)
            set_active_local_model(spec["filename"])
            self.state.downloading = False
            self.state.completed = True
            self.state.status_text = f"Đã tải xong {spec['filename']}!"
            if on_complete_cb:
                await on_complete_cb(spec["filename"])
        except Exception as exc:
            self.state.downloading = False
            self.state.error = f"Tải bị gián đoạn ({exc}). Bấm tải lại để tiếp tục từ chỗ đang dở."
            self.state.status_text = "Tạm dừng tải"


model_setup_manager = ModelSetupManager()
