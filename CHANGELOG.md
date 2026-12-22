# Nhật ký thay đổi

Số phiên bản: lớn.nhỏ.sửa. Bản mới nhất ở trên.

## 3.1.0 (2026-12-22)

Bản sửa lỗi đã ghi, thêm một bộ tiêu chuẩn chung: lỗi làm sai nghĩa thì chặn hoặc hiện cờ, lỗi hình thức thì chỉ đếm.

Tiêu chuẩn chung (chuẩn phân tích 1.11)
- Mỗi luật kiểm có nhãn: "ý nghĩa/dữ liệu" hoặc "hình thức". Lỗi hình thức không bao giờ chặn bài.
- Bài mới: các luật ý nghĩa/dữ liệu có cổng kiểm chặn ngay khi tách bài hoặc khi AI nộp kết quả. Bằng chứng bị loại thì các câu của nó quay lại danh sách cần đọc. Luật mà máy chỉ đoán thì hiện cờ, không chặn.
- Bài cũ: dữ liệu đã nhận không bị viết lại. Mục nào chưa đạt thì ghi chú và câu trả lời hiện một dòng cờ `⚑` kèm lý do.

Khái niệm và loài
- Tên loài trong cụm kháng thể hay hóa chất (như "goat anti-rabbit", "horse serum") không còn bị tính là loài được nghiên cứu.
- Bài không làm trên sinh vật ghi được loài là "không áp dụng". Ở bài mới, khi câu trích, tên bài và tóm tắt đều không nêu loài thì máy lấy loài từ phần Methods, nếu phần đó chỉ nêu một loài.

Hỏi và trả lời
- Mỗi phần của câu hỏi được xét riêng. Phần nào kho không đủ bằng chứng thì câu trả lời ghi rõ "không tìm thấy trong vault hiện tại".
- Bộ kiểm câu trả lời ngắn chặt hơn: tiêu đề nhóm và dòng "chưa thấy trong kho" không được nêu kết quả; chữ "không đổi" không còn che một câu ngược chiều.

Việc chờ của AI
- Danh sách việc chờ không còn hiện mục mà lần nộp sẽ bị từ chối (đã được nhận, hoặc đã hết lượt sửa).
- Bài đã xong không còn được giao việc AI mới. Lệnh `--structured-ai` phải nêu mã bài.
- Khi một bài chỉ còn hồ sơ đã bị từ chối, lời nhắn nói rõ điều đó. Muốn làm lại thì bạn dùng `--redo`.

Bộ kiểm tra
- Bộ kiểm đọc đúng hơn ở ba chỗ: cặp số tham khảo in nhỏ phía trên (như ^145,148), câu rào ("did not show significant differences", "implicated,"), chữ chỉ lượng viết thường (như "day-7").
- Cổng kiểm trích xuất CH-12/CH-13 không còn dừng nhầm bài mới.
- Phép kiểm FG-03 chỉ nhận đúng câu cảnh báo hình. Một câu khác có cùng chữ không còn qua được.

Ghi chú vault
- Trong ghi chú khái niệm, câu do AI viết giữ đủ nguồn đã trích, kể cả khi bài được trích không còn nối với khái niệm đó. Trước đây nguồn đó bị bỏ, và câu chỉ có nguồn đó thì bị ẩn.
- Mã câu và mã đơn vị trong chữ của AI và của bộ kiểm (lời đọc hình, cảnh báo hình lệch chú thích, cờ kiểm nguồn) nay hiện thành trích dẫn dễ đọc, như `Smith 2026, p. 4`. Mã gốc vẫn nằm trong khối Source IDs.
- Số catalogue hóa chất đứng cạnh một mã câu thật (như `Sigma E1234`) giữ nguyên, không bị đổi nhầm thành trích dẫn.
- Bạn đã đồng ý dựng lại ghi chú của một vault (2026-12-15). Đã dựng lại xong: không còn ghi chú nào lộ mã máy. Thư mục `Mine/` không đổi.

An toàn
- Lớp bảo vệ chặn thêm nhiều cách xóa hay đổi tên file trong thư mục cấm.
- Một test không còn chép nguyên văn câu của một bài trong thư viện.

Mẫu cấu hình AI
- Lệnh mẫu `claude -p` trong `config/ai.yaml` ghi tên model đầy đủ (`claude-opus-5-6`), nên kết quả của cách gọi này mang đúng tên model đã chạy. Bản chia sẻ vẫn không tự gọi AI nào.

Tài liệu
- README (mục "Layout") và hướng dẫn sử dụng (mục "Thư mục nào là gì") xếp các thư mục thành năm nhóm.
- Hai kỹ năng đi kèm (brainstorm, obsidian-markdown) có phần đầu file sai định dạng; đã sửa.

Còn lại, đã biết
- Gộp các tên khác nhau của cùng một khái niệm (như "GSH-Px" và "GPx") đang tắt: gộp sẽ làm ẩn thẻ khái niệm đã nhận.
- Tìm kiếm chưa lấy đủ mọi ý của các câu hỏi mẫu. Mức hiện tại được giữ làm mức sàn, thấp hơn là báo lỗi.
- Lần chạy đủ `kb.py conform` không còn luật nào trượt. 14 luật có mục cũ chưa đạt, các mục đó đã hiện cờ; 5 luật hình thức chỉ đếm; 13 luật chưa có hàm kiểm.

## 3.0.0 (2026-12-14)

Bài báo mới vào vault
- Một bài báo mới đi từ PDF tới vault chỉ bằng các lệnh chung, không cần thao tác tay riêng cho từng bài.
- Mọi bước AI của bài mới chạy được qua lệnh `claude -p` (nhà cung cấp kiểu lệnh). Có chặn khi gõ sai mã bài, ghi đúng tên model đã chạy, báo khi lệnh AI không đọc được hình.
- Lệnh mới `kb.py remove-paper`: đưa một bài ra khỏi thư viện, làm lại được (cất vào `knowledge_store/removed/`). Từ chối khi trang Library đang chạy việc.

Trả lời câu hỏi
- Bố cục trả lời mới: ý ngắn theo nhóm, rồi phân tích từng ý, rồi gợi ý của AI (brainstorm), cuối cùng là điều không tìm thấy. Code kiểm tra từng dòng.
- Câu trả lời ngắn là mặc định; dạng dài chỉ khi bạn hỏi. `ask_prepare` không gửi lại cả bộ luật mỗi lần.
- Bộ kiểm tra câu trả lời ít báo sai hơn (thuật ngữ tiếng Việt, "Bảng/Hình N", câu nói "không có ý nghĩa thống kê").

Trích xuất PDF
- Chuẩn trích xuất chung: 0 chữ, hình, công thức bị mất, ngoài các ngoại lệ đã chấp nhận. Trình trích xuất ghi lại những dòng nó bỏ ra.
- Điều khoản mới chống mất chữ (CH-12, CH-13, CHR-09, FG-06) và cổng chất lượng trong `kb.py conform`.
- Khung hình dừng ở chú thích của hình khác; khung bảng giữ chú thích chân bảng.
- `kb.py reextract --undo <mã bài>`: trả một bài về bản trích xuất trước đó. Khi Windows khóa thư mục, reextract thử lại.

Kết quả AI nộp vào
- Mọi lần nộp của AI (bằng chứng, đọc hình, hồ sơ, việc AI, thẻ nút) có điểm dừng: được chấp nhận là xong, tối đa một vòng sửa.
- Nộp lại giữ nguồn gốc phần AI làm giàu, gắn lại cờ V13 cho đơn vị không đổi, giữ đúng cách viết thuật ngữ của bài.

MCP và tốc độ
- `workflow_status` không còn trả về 5,9 MB; `list_ai_tasks` trả lời trong vài giây; trả lời MCP gọn hơn.
- `2 - Ket noi AI (MCP).bat` mở được từ mọi thư mục (đã sửa lỗi dấu ")"); có bộ 17 công cụ cho chat nhẹ hơn.
- `mcp-config --install` tìm đúng file cấu hình của Claude Desktop (cả bản Store) và mục cũ của Codex.

Công cụ đi kèm
- Defuddle và `web_read` đã ghim phiên bản, mẫu Web Clipper, và 4 kỹ năng cho AI: brainstorm, obsidian-markdown, obsidian-bases, json-canvas.

## 2.0.0 (2026-11-04)
- Thêm run-all, init/ai-check, ai-bench, xuất docx, canvas, hồ sơ theo lĩnh vực, một nhật ký dùng AI chung.

## 1.0.0 (2026-11-02)
- Bản phát hành đầu tiên.
