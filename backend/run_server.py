from __future__ import annotations

import argparse
import threading
import time
import webbrowser

import uvicorn

from app.config import HOST, PORT


def _open_browser_later(url: str) -> None:
    time.sleep(1.2)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Khởi chạy máy chủ Nestor")
    parser.add_argument("--open-browser", action="store_true", help="Tự mở trình duyệt web")
    parser.add_argument("--host", default=HOST, help="Host lắng nghe (mặc định 127.0.0.1)")
    parser.add_argument("--port", type=int, default=PORT, help="Cổng lắng nghe (mặc định 8775)")
    args = parser.parse_args()

    url = f"http://localhost:{args.port}"
    if args.open_browser:
        threading.Thread(target=_open_browser_later, args=(url,), daemon=True).start()

    print(f"Nestor Backend dang chay tai {url}")
    uvicorn.run("app.main:app", host=args.host, port=args.port, reload=False, log_level="info")


if __name__ == "__main__":
    main()
