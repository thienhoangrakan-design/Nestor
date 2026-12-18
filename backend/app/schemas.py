from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


# ---------------- Nestor Structured Output Schema ----------------

class RubricItem(BaseModel):
    criterion: str = Field(..., description="Tên tiêu chí theo Rubric")
    max_score: float = Field(..., description="Điểm tối đa của tiêu chí")
    score: float = Field(..., description="Điểm đề xuất cho tiêu chí")
    comment: str = Field(..., description="Nhận xét cụ thể cho tiêu chí này")


class CitationCheckItem(BaseModel):
    quote_or_claim: str = Field(..., description="Trích dẫn văn học, tên tác phẩm, hoặc quan điểm nhà lý luận được nêu")
    status: Literal["Chính xác", "Sai lệch / Nhầm lẫn", "Nghi vấn bịa đặt", "Không đủ cơ sở kiểm chứng"]
    explanation: str = Field(..., description="Giải thích kết quả kiểm chứng thực tế qua tìm kiếm hoặc tri thức văn học")


class FlaggedPassage(BaseModel):
    exact_quote: str = Field(..., description="Trích nguyên văn CHÍNH XÁC một đoạn/câu trong bài làm để bôi màu")
    risk_level: Literal["Trung bình", "Cao"]
    category: Literal[
        "Tư duy tự giải thích",
        "Thiếu chủ quan / Giọng điệu vô hồn",
        "Cú pháp rập khuôn / Văn dịch",
        "Sáo rỗng / Bịa chi tiết neo",
    ]
    reason: str = Field(..., description="Lý do ngắn gọn 1-2 câu vì sao đoạn này cần giảng viên xem lại")


class NestorGradingOutput(BaseModel):
    diem_de_xuat: float = Field(..., description="Tổng điểm đề xuất theo đúng thang điểm của đợt chấm")
    rubric_breakdown: list[RubricItem] = Field(default_factory=list)
    common_errors: list[str] = Field(default_factory=list, description="Danh sách 2-6 lỗi cố hữu hoặc điểm cần lưu ý")
    diem_manh: list[str] = Field(default_factory=list, description="2-4 điểm mạnh nổi bật về tư duy, cảm thụ hoặc dẫn chứng của bài văn")
    diem_can_cai_thien: list[str] = Field(default_factory=list, description="2-4 hạn chế cần khắc phục trong lập luận, diễn đạt hoặc trích dẫn")
    goi_y_sua_bai: list[str] = Field(default_factory=list, description="2-3 gợi ý cụ thể giúp sinh viên nâng chất lượng bài viết")
    nhan_xet_chi_tiet: str = Field(..., description="Nhận xét chuyên môn văn học sâu sắc cho giảng viên")
    nhan_xet_gui_sinh_vien: str = Field(
        default="",
        description="Đoạn nhận xét sư phạm hoàn chỉnh gửi thẳng cho sinh viên (tôn trọng, xây dựng, TUYỆT ĐỐI không nhắc đến nghi vấn AI)",
    )
    citation_checks: list[CitationCheckItem] = Field(default_factory=list)
    ai_risk_level: Literal["Thấp", "Trung bình", "Cao"]
    ai_summary: str = Field(..., description="Tóm tắt đánh giá phong cách viết và mức nghi vấn AI (chỉ để giảng viên tham khảo)")
    ai_flagged_passages: list[FlaggedPassage] = Field(default_factory=list)
    oral_questions: list[str] = Field(
        default_factory=list,
        description="2-3 câu hỏi kiểm tra miệng ngắn (CHỈ sinh khi ai_risk_level là Trung bình hoặc Cao; để rỗng nếu Thấp)",
    )


class NestorFeedbackOutput(BaseModel):
    diem_manh: list[str] = Field(default_factory=list, description="2-4 điểm mạnh nổi bật của bài văn")
    diem_can_cai_thien: list[str] = Field(default_factory=list, description="2-4 điểm cần cải thiện")
    goi_y_sua_bai: list[str] = Field(default_factory=list, description="2-3 gợi ý chỉnh sửa cụ thể")
    nhan_xet_gui_sinh_vien: str = Field(..., description="Đoạn nhận xét văn phong sư phạm hoàn chỉnh để gửi trực tiếp cho sinh viên")


class SectionFlaggedQuote(BaseModel):
    exact_quote: str = Field(..., description="Trích nguyên văn CHÍNH XÁC 1-2 câu trong phần này")
    risk_level: Literal["Trung bình", "Cao"]
    category: Literal[
        "Tư duy tự giải thích",
        "Thiếu chủ quan / Giọng điệu vô hồn",
        "Cú pháp rập khuôn / Văn dịch",
        "Sáo rỗng / Bịa chi tiết neo",
    ]
    reason: str = Field(..., description="Lý do ngắn gọn 1 câu vì sao đoạn này cần xem lại")


class SectionDigest(BaseModel):
    section_summary: str = Field(..., description="Tóm tắt luận điểm chính, chiều sâu văn học và chất lượng lập luận của phần này")
    strengths: list[str] = Field(default_factory=list, description="1-2 điểm mạnh nổi bật trong phần này")
    weaknesses: list[str] = Field(default_factory=list, description="1-2 hạn chế hoặc lỗi lập luận/diễn đạt trong phần này")
    citations_mentioned: list[str] = Field(default_factory=list, description="Tên tác phẩm, tác giả, năm hoặc nhà lý luận phê bình được dẫn trong phần này")
    style_notes: str = Field(default="", description="Nhận xét ngắn về giọng văn, độ mạch lạc hoặc dấu hiệu rập khuôn AI trong phần này")
    suspected_ai_quotes: list[SectionFlaggedQuote] = Field(default_factory=list, description="Tối đa 2 trích dẫn nguyên văn đáng ngờ AI (để rỗng nếu văn phong tự nhiên)")


# ---------------- API Request Schemas ----------------

class BrainSettingsUpdate(BaseModel):
    brain_mode: Optional[Literal["auto_online_first", "gemini", "openai_compat", "local_gguf"]] = None
    gemini_api_key: Optional[str] = None
    gemini_default_model: Optional[str] = None
    gemini_strong_model: Optional[str] = None
    openai_base_url: Optional[str] = None
    openai_api_key: Optional[str] = None
    openai_model: Optional[str] = None
    openai_strong_model: Optional[str] = None
    local_model_name: Optional[str] = None
    enable_web_grounding: Optional[bool] = None
    use_strong_for_cao_hoc: Optional[bool] = None
    use_strong_for_high_risk: Optional[bool] = None
    default_scale: Optional[float] = None
    default_rounding: Optional[float] = None
    max_concurrency: Optional[int] = None


class BrainTestRequest(BaseModel):
    brain_mode: Optional[Literal["gemini", "openai_compat", "local_gguf"]] = None
    gemini_api_key: Optional[str] = None
    gemini_model: Optional[str] = None
    openai_base_url: Optional[str] = None
    openai_api_key: Optional[str] = None
    openai_model: Optional[str] = None


class BrainDownloadRequest(BaseModel):
    model_key: str


class BrainSelectLocalRequest(BaseModel):
    filename: str


class AssignmentCreate(BaseModel):
    tieu_de: str
    cap_hoc: Literal["cu_nhan", "cao_hoc"] = "cu_nhan"
    lop_hoc: str = ""
    de_bai: str = ""
    yeu_cau_va_rubric: str = ""
    thang_diem: float = 10.0
    buoc_lam_tron: float = 0.25
    sample_ids: list[int] = Field(default_factory=list)


class AssignmentUpdate(BaseModel):
    tieu_de: Optional[str] = None
    cap_hoc: Optional[Literal["cu_nhan", "cao_hoc"]] = None
    lop_hoc: Optional[str] = None
    de_bai: Optional[str] = None
    yeu_cau_va_rubric: Optional[str] = None
    thang_diem: Optional[float] = None
    buoc_lam_tron: Optional[float] = None
    sample_ids: Optional[list[int]] = None


class GoogleDocsImportRequest(BaseModel):
    urls: list[str]


class BatchStartRequest(BaseModel):
    submission_ids: Optional[list[int]] = None
    force_strong: bool = False


class SubmissionGradeRequest(BaseModel):
    force_strong: bool = False


class SubmissionChatRequest(BaseModel):
    message: str


class GenerateFeedbackRequest(BaseModel):
    tone: Literal["hoc_thuat", "khich_le", "nghiem_khac"] = "hoc_thuat"


class GeminiModelsRequest(BaseModel):
    gemini_api_key: Optional[str] = None


class SubmissionPatch(BaseModel):
    extracted_ho_ten: Optional[str] = None
    extracted_msv: Optional[str] = None
    extracted_chuyen_nganh: Optional[str] = None
    extracted_dob: Optional[str] = None
    diem_so: Optional[float] = None
    marked: Optional[bool] = None
    marked_note: Optional[str] = None
    nhan_xet_chi_tiet: Optional[str] = None
    nhan_xet_gui_sinh_vien: Optional[str] = None
    diem_manh: Optional[list[str]] = None
    diem_can_cai_thien: Optional[list[str]] = None
    goi_y_sua_bai: Optional[list[str]] = None
    ghi_chu_bai_lam: Optional[str] = None
    student_muc_do_chu_y: Optional[Literal["binh_thuong", "can_theo_doi_ky"]] = None
    student_ghi_chu_giang_vien: Optional[str] = None


class StudentCreateOrUpdate(BaseModel):
    msv: Optional[str] = None
    ho_ten: Optional[str] = None
    chuyen_nganh: Optional[str] = None
    lop_hoc: Optional[str] = None
    dob: Optional[str] = None
    muc_do_chu_y: Optional[Literal["binh_thuong", "can_theo_doi_ky"]] = None
    ghi_chu_giang_vien: Optional[str] = None


class StudentClassCreate(BaseModel):
    ten_lop: str
    mo_ta: str = ""


class StudentClassUpdate(BaseModel):
    ten_lop: Optional[str] = None
    mo_ta: Optional[str] = None


class BulkAssignClassRequest(BaseModel):
    msvs: list[str]
    lop_hoc: str = ""


class SampleEssayCreate(BaseModel):
    tieu_de: str
    cap_hoc: Literal["cu_nhan", "cao_hoc"] = "cu_nhan"
    diem_so: float
    noi_dung: str
    nhan_xet_cua_giang_vien: str = ""


class SampleEssayUpdate(BaseModel):
    tieu_de: Optional[str] = None
    cap_hoc: Optional[Literal["cu_nhan", "cao_hoc"]] = None
    diem_so: Optional[float] = None
    noi_dung: Optional[str] = None
    nhan_xet_cua_giang_vien: Optional[str] = None


class MemoryRuleCreate(BaseModel):
    noi_dung: str
    nhom: str = "chung"


class MemoryRuleUpdate(BaseModel):
    noi_dung: Optional[str] = None
    nhom: Optional[str] = None
    is_active: Optional[bool] = None
