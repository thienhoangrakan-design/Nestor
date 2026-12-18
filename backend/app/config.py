from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

_DEFAULT_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = Path(os.environ.get("NESTOR_ROOT", str(_DEFAULT_ROOT))).resolve()

DATA_DIR = PROJECT_ROOT / "data"
DB_DIR = DATA_DIR / "db"
DEFAULT_DB_PATH = DB_DIR / "nestor.db"

MODELS_DIR = PROJECT_ROOT / "models"
GGUF_MODELS_DIR = MODELS_DIR / "gguf"
TOOLS_DIR = PROJECT_ROOT / "tools"
LLAMA_SERVER_BIN = TOOLS_DIR / "llama" / "llama-server.exe"

load_dotenv(PROJECT_ROOT / ".env", override=False)

HOST = "127.0.0.1"
PORT = int(os.environ.get("NESTOR_PORT", "8775"))
LLAMA_BASE_URL = os.environ.get("NESTOR_LLAMA_URL", "http://127.0.0.1:11436")
OLLAMA_BASE_URL = os.environ.get("NESTOR_OLLAMA_URL", "http://127.0.0.1:11434")
AUTH_TOKEN = os.environ.get("NESTOR_AUTH_TOKEN", "")


def get_default_settings() -> dict[str, str]:
    return {
        "brain_mode": "auto_online_first",
        "gemini_api_key": os.getenv("GEMINI_API_KEY", ""),
        "gemini_default_model": os.getenv("NESTOR_GEMINI_DEFAULT", "gemini-3.5-flash-lite"),
        "gemini_strong_model": os.getenv("NESTOR_GEMINI_STRONG", "gemini-3.5-flash"),
        "openai_base_url": os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        "openai_api_key": os.getenv("OPENAI_API_KEY", ""),
        "openai_model": "gpt-4o-mini",
        "openai_strong_model": "gpt-4o",
        "local_model_name": "",
        "enable_web_grounding": "true",
        "use_strong_for_cao_hoc": "true",
        "use_strong_for_high_risk": "true",
        "default_scale": "10.0",
        "default_rounding": "0.25",
        "max_concurrency": "2",
    }
