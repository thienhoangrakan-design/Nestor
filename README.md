# Nestor — Trợ lý AI Chấm bài, Check AI & Phê bình Văn học

**Nestor** là ứng dụng chạy **cục bộ độc lập trên máy tính** (tham khảo kiến trúc đóng gói của Krishna nhưng tinh gọn, chuyên sâu 100% cho công việc **chấm bài, check AI 2 lớp, kiểm chứng trích dẫn và nhận xét bài tiểu luận/nghiên cứu Văn học** bậc Cử nhân & Cao học).

Khác với trợ lý thuần offline, **Nestor ưu tiên kết nối Internet** để đạt độ chính xác cao nhất khi tra cứu và kiểm chứng trích dẫn văn học, đồng thời có **tùy chọn "Chọn Não"** giúp người dùng mang sang bất kỳ máy tính nào cũng có thể chọn bộ não phù hợp (Gemini, OpenAI-compatible Cloud API, hoặc 5 mức Não Cục bộ GGUF).

---

## 1. Kiến trúc Đa Bộ Não ("Chọn Não")

Bấm nút **Chọn Não** ở góc trên giao diện (hoặc vào tab **Bộ Não & Cài đặt**) để chọn chế độ phù hợp với máy tính hiện tại:

1. **Tự động — Ưu tiên Internet (`auto_online_first`, mặc định):**
   - **Tầng 1:** Dùng **Google Gemini** (`gemini-2.5-flash` / `gemini-2.5-pro`) bật **Google Search Grounding** nếu có API Key và mạng Internet.
   - **Tầng 2:** Nếu không có Gemini Key, dùng **Cloud API chuẩn OpenAI** (OpenAI, OpenRouter, DeepSeek, Groq...) kết hợp **Web Literature Fact-Check** (Wikipedia VI + DuckDuckGo).
   - **Tầng 3 (Dự phòng Cục bộ):** Tự động chuyển sang **Não Cục bộ GGUF** (`llama-server.exe` Vulkan GPU / CPU hoặc Ollama) kết hợp tra cứu Web (khi có mạng) hoặc chạy **100% Offline** (khi mất mạng).
2. **Kho 5 Não Cục bộ GGUF tải ngay trong app:**
   - `Qwen2.5-3B` (~1.96 GB): Nhẹ, chạy tốt trên laptop văn phòng 8–16 GB RAM.
   - `Qwen2.5-7B` (~4.36 GB): Cân bằng tốc độ và tiếng Việt chuẩn.
   - `Gemma-2-9B-It` (~5.76 GB): Văn chương, diễn đạt phê bình & cảm thụ mượt.
   - `Qwen2.5-14B` (~8.99 GB): Phân tích chuyên sâu bậc Cao học.
   - `Qwen2.5-32B` (~19.8 GB): Dành cho máy trạm GPU VRAM lớn.

---

## 2. Chức năng chuyên môn Văn học

- **CSDL SQLite bền vững (`data/db/nestor.db`):** Lưu hồ sơ sinh viên, đợt chấm bài, lịch sử bài nộp, kho bài mẫu chuẩn (few-shot), **Trí nhớ Giảng viên**, và lịch sử hỏi-đáp với Nestor trên từng bài (`nestor_chats`).
- **Cảnh báo nhảy vọt phong độ:** Tự đối chiếu bài mới với lịch sử điểm số, mức độ chú ý và độ biến thiên câu (`Burstiness`) của chính sinh viên đó ở các kỳ trước.
- **Check AI 2 lớp chuyên biệt Văn học:**
  - *Lớp 1 (Code Python thuần):* Tách câu tiếng Việt, đo Burstiness, phát hiện `—`, ký tự ẩn zero-width, lẫn ngoặc kép, nhảy font/cỡ chữ trong `.docx`/`.pdf` và mật độ sáo ngữ AI.
  - *Lớp 2 (Nestor AI + Kiểm chứng Web):* Phân biệt tư duy "AI tự giải thích" vs "nhảy cóc tư duy" của sinh viên; đánh giá tính chủ quan/cảm thụ; phân biệt *văn mẫu truyền thống* với *văn AI*; kiểm chứng trích dẫn thơ/văn/nhà lý luận bịa đặt; bôi màu nguyên văn (`exact_quote`) và gợi ý 2–3 câu hỏi kiểm tra miệng (khi mức Trung bình/Cao).
- **Hỏi Nestor trực tiếp trên từng bài:** Khung **Hỏi Nestor về bài văn này** ngay trong màn hình duyệt bài 2 cột.
- **Nhập hàng loạt & Xuất Excel:** Kéo-thả nhiều `.docx`/`.pdf`, dán link Google Docs công khai, chấm bất đồng bộ có tạm dừng/chạy tiếp/cô lập lỗi, xuất `.xlsx` chuẩn (tùy chọn cột `Marked`, Wrap Text, tự giãn cột, Freeze Panes `A2`).

---

## 3. Cách khởi chạy

- **Mở ứng dụng (Windows):** Nháy đúp `Start-Nestor.bat` (ưu tiên mở cửa sổ Desktop Electron nếu đã cài, hoặc tự mở trình duyệt tại `http://localhost:8775`).
- **Cài đặt runtime cục bộ (`llama-server` + model GGUF) trên máy mới:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\Setup-Local-Brain.ps1 -Model qwen2.5-7b
  ```
- **Tạo dữ liệu mẫu & chạy kiểm thử tự động:**
  ```powershell
  .\backend\.venv\Scripts\python.exe .\scripts\generate_samples.py
  .\backend\.venv\Scripts\python.exe -m pytest .\backend\tests\test_nestor.py -v
  ```
