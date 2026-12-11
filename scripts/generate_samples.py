from __future__ import annotations

from pathlib import Path
import docx
from docx.shared import Pt


BASE_DIR = Path(__file__).resolve().parent.parent
SAMPLE_DIR = BASE_DIR / "sample_data"


def _add_styled_paragraph(doc: docx.Document, text: str, font_name: str = "Times New Roman", size_pt: float = 13.0) -> None:
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.font.name = font_name
    run.font.size = Pt(size_pt)


def create_natural_student_docx(path: Path) -> None:
    doc = docx.Document()
    headers = [
        "Họ và tên: Nguyễn Minh Anh",
        "MSV: 2156010042",
        "Chuyên ngành: Ngữ văn Việt Nam",
        "Ngày sinh: 14/05/2003",
        "Đề tài: Tiếng kêu thương thân và ánh nhìn nhân đạo trong Truyện Kiều của Nguyễn Du",
    ]
    for h in headers:
        _add_styled_paragraph(doc, h, "Times New Roman", 13.0)

    paragraphs = [
        "Đọc lại Truyện Kiều lần thứ ba ở giảng đường đại học, tôi vẫn bị ám ảnh bởi những khoảng lặng sau tiếng đàn bạc mệnh. Người ta hay nói Nguyễn Du thương Kiều bằng tấm lòng đại từ bi. Đúng, nhưng chưa đủ. Cái tài, cái tình của Tố Như nằm ở chỗ ông không đứng trên cao để ban phát lòng trắc ẩn, mà tự đặt mình ngang hàng với kiếp đoạn trường.",
        "Hãy thử đọc lại hai câu thơ quen thuộc: \"Đau đớn thay phận đàn bà / Lời rằng bạc mệnh cũng là lời chung\". Nhịp thơ chùng xuống đột ngột. Không một lời giải thích dài dòng nào chen vào giữa nỗi đau riêng của Đạm Tiên và số phận chung của cả một giới tính bị chà đạp trong xã hội phong kiến. Chính sự nhảy cóc từ một nấm mồ vô danh sang định mệnh phổ quát làm câu thơ bật lên như tiếng thở dài.",
        "Có ý kiến cho rằng Thúy Kiều quá nhu nhược khi bán mình chuộc cha. Tôi không đồng tình với cách nhìn hiện đại hóa thô bạo ấy! Đặt Kiều vào không gian chữ Hiếu Nho giáo thế kỷ XVIII, quyết định ấy là sự tự hủy có ý thức chứ chẳng phải sự đầu hàng hèn nhát. Khi nàng trao duyên cho Thúy Vân, từng chữ như rỉ máu qua kẽ tay: \"Cậy em em có chịu lời / Ngồi lên cho chị lạy rồi sẽ thưa\". Hai chữ \"cậy\" và \"lạy\" đặt ngược trật tự chị em ruột thịt, đủ sức xé toạc mọi giáo điều khô cứng.",
        "Thế nhưng Nguyễn Du cũng rất tỉnh táo. Ông thương Kiều nhưng không tô hồng nàng thành thánh nữ bất khả xâm phạm. Khoảnh khắc Kiều báo ân báo oán hay lúc nàng bâng khuâng trước lời xúi giục của Hồ Tôn Hiến đều cho thấy một con người bằng xương bằng thịt, biết sợ hãi, biết lưỡng lự và có lúc sai lầm. Vì thế Truyện Kiều sống mãi với người đọc Việt.",
    ]
    for para in paragraphs:
        _add_styled_paragraph(doc, para, "Times New Roman", 13.0)

    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))


def create_ai_suspect_docx(path: Path) -> None:
    doc = docx.Document()
    headers = [
        "Họ và tên: Trần Quốc Bảo",
        "MSV: 2156010089",
        "Chuyên ngành: Ngữ văn Việt Nam",
        "Ngày sinh: 22/09/2003",
        "Đề tài: Bi kịch tha hóa và khát vọng hoàn lương của nhân vật Chí Phèo trong tác phẩm cùng tên của Nam Cao",
    ]
    for h in headers:
        _add_styled_paragraph(doc, h, "Times New Roman", 13.0)

    para1 = (
        "Trong nền văn học hiện thực phê phán Việt Nam giai đoạn 1930–1945, Nam Cao đóng vai trò như một cây bút xuất sắc với cái nhìn sâu sắc về số phận người nông dân. "
        "Tác phẩm Chí Phèo không chỉ phản ánh nỗi khổ vật chất của người lao động mà còn khắc họa bi kịch tinh thần bị cự tuyệt quyền làm người. "
        "Từ đó cho thấy ngòi bút nhân đạo của nhà văn luôn hướng tới việc khám phá bản chất lương thiện ẩn sâu bên trong những con người bị xã hội vùi dập — một giá trị nhân văn sâu sắc vượt thời đại."
    )
    para2 = (
        "Sự tha hóa của Chí Phèo được thể hiện rõ nét qua ba phương diện cốt lõi là ngoại hình dị dạng, hành vi mất nhân tính và tiếng chửi cô độc giữa làng Vũ Đại. "
        "Vết sẹo trên khuôn mặt cùng những cơn say triền miên không phải là bản chất bẩm sinh mà là sản phẩm tất yếu của nhà tù thực dân và thế lực cường hào. "
        "Điều này cho thấy bi kịch của nhân vật bắt nguồn từ cơ chế áp bức tàn bạo — qua đó khẳng định sức tố cáo mạnh mẽ của tác phẩm đối với xã hội đương thời.\u200b"
    )
    para3 = (
        "Theo nhận định nổi tiếng của nhà phê bình Hoài Thanh trong cuốn Thi nhân Việt Nam xuất bản năm 1945: "
        "\"Chí Phèo là tiếng thét xé lòng của cả một thế hệ nông dân mất đất dưới ách thống trị thực dân\". "
        "Nhiều nhà nghiên cứu cho rằng bát cháo hành của Thị Nở đã vẽ nên một bức tranh sống động về sức mạnh cảm hóa của tình người, dệt nên những cung bậc cảm xúc khó quên — minh chứng hùng hồn cho niềm tin vào phần người không bao giờ tắt.\u200b"
    )
    para4 = (
        "Tóm lại, hình tượng Chí Phèo tổng hòa các yếu tố hiện thực sắc sảo, tâm lý tinh tế và tinh thần nhân văn cao cả trong nghệ thuật tự sự. "
        "Qua câu chuyện đau thương ở làng Vũ Đại, người đọc nhận ra rằng sự vô cảm của cộng đồng có thể đẩy con người vào ngõ cụt không lối thoát. "
        "Chính vì vậy, tác phẩm vẫn giữ nguyên tầm vóc vượt thời đại trong bối cảnh hiện nay và mãi chạm đến trái tim nhiều thế hệ độc giả."
    )

    _add_styled_paragraph(doc, para1, "Times New Roman", 13.0)
    _add_styled_paragraph(doc, para2, "Times New Roman", 13.0)
    _add_styled_paragraph(doc, para3, "Arial", 11.0)
    _add_styled_paragraph(doc, para4, "Arial", 11.0)

    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))


def main() -> None:
    p1 = SAMPLE_DIR / "2156010042_NguyenMinhAnh_TruyenKieu.docx"
    p2 = SAMPLE_DIR / "2156010089_TranQuocBao_ChiPheo_AI_Suspect.docx"
    create_natural_student_docx(p1)
    create_ai_suspect_docx(p2)
    print(f"Created sample 1: {p1}")
    print(f"Created sample 2: {p2}")


if __name__ == "__main__":
    main()
