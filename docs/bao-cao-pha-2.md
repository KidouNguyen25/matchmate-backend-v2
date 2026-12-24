# Báo cáo Pha 2 — MatchMate Backend

So sánh bản Pha 1 (`fe71760`) với `main` hiện tại (`2fe9b94`). Số đo lấy trên Kaggle CPU ngày 23/12/2026.

## 1. Tóm tắt

| Vấn đề ở Pha 1 | Kết quả hiện tại |
|---|---|
| Tải ghi 50 và 100 người không chạy nổi, `POST /sessions` trả `503` | Chạy xong 6/6 lượt, không có lỗi. Khoảng 70 request/giây |
| Tải ghi 10 người: p95 270 ms, p99 810 ms | p95 58 ms, p99 77 ms |
| `GET /sessions` với 10.000 kèo: p50 25,8 ms | p50 20,2 ms, thông lượng bão hòa tăng 13–18% |
| Ghép nhóm với 200 ứng viên, ca xấu: 4,2 giây | 0,17 ms, cùng kết quả |
| Không giới hạn tần suất, `pip-audit` báo 12 lỗ hổng | Có giới hạn ở Nginx và API, `pip-audit` không còn cảnh báo |

Phần chưa đạt: 100 người đăng nhập dồn dập vẫn vượt sức băm mật khẩu của máy 4 vCPU (mục 4.3). Tải ghi bị chặn trên ở khoảng 70 request/giây vì SQLite chỉ có một writer và mỗi commit phải chờ đĩa (mục 5).

## 2. Kiến trúc trước và sau

Trước (Pha 1):

```mermaid
flowchart LR
    Client --> API["FastAPI, 1 worker"]
    API --> DB[("SQLite<br/>cấu hình mặc định")]
```

Sau (Pha 2):

```mermaid
flowchart LR
    Client --> Nginx["Nginx<br/>giới hạn tần suất, body 64k"]
    Nginx --> API["FastAPI, 1 worker"]
    API --> Auth["Đăng nhập<br/>giới hạn số lượt băm cùng lúc"]
    API --> Queue["Hàng đợi ghi<br/>trong tiến trình"]
    API --> DB[("SQLite WAL<br/>pool, index")]
    Queue --> DB
```

## 3. Những việc đã làm

### Hiệu năng và chịu tải

- **Đường ghi** (PR #7): mở transaction ngay trong thread xử lý request. Trước đó transaction mở ở dependency, nên request đang giữ khóa phải chờ thêm một thread và kẹt khi thread pool đầy. Các thao tác ghi giờ xếp hàng trong tiến trình trước khi lấy connection.
- **SQLite** (nhánh `feat/db-health-idempotency`): bật WAL, cấu hình connection pool, thêm ba index cho bảng `sessions`.
- **`GET /sessions`** (PR #2): câu đếm bỏ `JOIN users` và subquery thừa, câu lấy dữ liệu chỉ đọc 4 cột của host.
- **Ghép nhóm** (PR #2): thay vét cạn tổ hợp bằng quy hoạch động, có test đối chiếu với cách vét cạn.
- **Cấu hình** (PR #4): đọc `.env` một lần thay vì đọc lại ở mỗi request.

### Bảo mật

- Tách băm Argon2 khỏi transaction. Giới hạn số lượt đăng nhập cùng lúc, quá mức thì trả `503 AUTH_OVERLOADED` (PR #4).
- Nginx giới hạn tần suất và kích thước body. API giới hạn đăng nhập và đăng ký theo IP (PR #4, #7).
- Giới hạn tần suất dùng đúng IP client khi có thêm proxy phía trước (`1043f90`).
- Đăng nhập tài khoản không tồn tại vẫn băm mật khẩu, để thời gian trả lời không lộ email có trong hệ thống hay không (PR #5).
- CORS mặc định tắt, chỉ mở cho origin khai báo. Nâng thư viện có lỗ hổng (PR #5).

### Độ tin cậy và vận hành

- `Idempotency-Key` cho `POST /sessions`: gửi lại sau timeout không tạo kèo trùng.
- `/health/live` và `/health/ready` tách kiểm tra tiến trình với kiểm tra DB.
- Hết connection hoặc chờ khóa quá lâu trả `503 DATABASE_BUSY` kèm `Retry-After`.
- Mọi lỗi, kể cả lỗi do framework và Nginx trả, dùng chung một cấu trúc JSON (`9ed114a`, `1043f90`).
- CI chạy lint, 418 test, quét lỗ hổng và smoke test bằng Docker Compose. CD phát hành image lên GHCR.

## 4. Kết quả đo

### 4.1. Cách đo

- Ba notebook Kaggle CPU độc lập (4 vCPU; hai máy Intel Xeon 2.20GHz, một máy AMD EPYC 7B12). Mỗi notebook đo **cả hai bản trên cùng máy**, đổi thứ tự chạy trước và sau giữa các lượt.
- Hai bản dùng chung bộ đo và kịch bản Locust lấy từ `2fe9b94`. Code ứng dụng và phiên bản thư viện giữ đúng theo từng commit. Python 3.11, một worker.
- Mỗi lượt tạo DB mới, đăng nhập xong, làm nóng 15 giây rồi đo 60 giây. Nếu có lỗi trong lúc làm nóng, lượt đó bị dừng và tính là không hoàn tất.
- Đo thẳng vào Uvicorn, không qua Nginx, và tắt giới hạn đăng nhập theo IP vì mọi người dùng ảo chung một IP.
- Số trong bảng là trung vị của ba lần đo, trừ chỗ ghi khác. Sau mọi lượt, bốn kiểm tra dữ liệu (vượt sức chứa, trùng lịch, lượt còn hiệu lực trong kèo đã hủy, kèo mở thiếu host) đều bằng 0.

### 4.2. Tải đọc và tải ghi

![Biểu đồ p95 tải đọc của Pha 1 và Pha 2 ở 10, 50 và 100 người](images/tai-doc.svg)

Tải đọc (`read`), latency tính bằng ms:

| Người dùng | Bản | Hoàn tất | RPS | p50 | p95 | p99 |
|---:|---|---|---:|---:|---:|---:|
| 10 | Pha 1 | 3/3 | 6,7 | 12 | 16 | 20 |
| 10 | Pha 2 | 3/3 | 6,6 | 10 | 14 | 18 |
| 50 | Pha 1 | 3/3 | 33,0 | 13 | 35 | 54 |
| 50 | Pha 2 | 3/3 | 32,9 | 11 | 27 | 39 |
| 100 | Pha 1 | 2/3 | 64,8 và 66,1 | 22 và 16 | 110 và 57 | 180 và 110 |
| 100 | Pha 2 | 3/3 | 65,7 | 18 | 85 | 140 |

RPS hai bản bằng nhau vì mỗi người dùng ảo nghỉ 1–2 giây giữa hai request, server chưa bị đẩy tới giới hạn. Ở 100 người, so trên cùng máy thì p95 giảm từ 110 xuống 87 ms và từ 57 xuống 42 ms. Riêng p99 không giảm đều: một máy giảm từ 110 xuống 73 ms, máy kia là 180 và 190 ms. Lượt Pha 1 không hoàn tất do một kết nối bị ngắt lúc làm nóng, chưa rõ nguyên nhân, nên không tính là lỗi của bản Pha 1.

![Biểu đồ tải ghi: request/giây ở 10, 50, 100 người và độ trễ ở 10 người của Pha 1 và Pha 2](images/tai-ghi.svg)

Tải ghi (`lifecycle-prelogin`: tạo kèo, xin tham gia, duyệt, xem, rút hoặc hủy):

| Người dùng | Bản | Hoàn tất | RPS | p50 | p95 | p99 | Lỗi |
|---:|---|---|---:|---:|---:|---:|---|
| 10 | Pha 1 | 3/3 | 26,1 | 41 | 270 | 810 | 0 |
| 10 | Pha 2 | 3/3 | **31,2** | **18** | **58** | **77** | 0 |
| 50 | Pha 1 | **0/3** | – | – | – | – | 26–27 lỗi `503` mỗi lượt |
| 50 | Pha 2 | **3/3** | 69,6 | 500 | 600 | 670 | 0 |
| 100 | Pha 1 | **0/3** | – | – | – | – | 28 lỗi `503` mỗi lượt |
| 100 | Pha 2 | **3/3** | 68,5 | 1200 | 1700 | 1800 | 0 |

Lúc bản Pha 1 trả `503`, tiến trình chỉ dùng 3–9% một nhân CPU. Server không quá tải mà đang kẹt chờ thread và khóa, khớp với lỗi đã sửa ở PR #7.

Bản Pha 2 hết lỗi nhưng đã bão hòa: tăng từ 50 lên 100 người, RPS không tăng, latency tăng hơn gấp đôi.

### 4.3. Tải ghi kèm đăng nhập đồng thời, 100 người

| Bản | Hoàn tất | Diễn biến |
|---|---|---|
| Pha 1 | 0/3 | Hai lượt nghẽn ở đăng nhập, chỉ 24 và 31 người vào được. Lượt còn lại đăng nhập xong rồi lỗi `503` khi ghi |
| Pha 2 | 1/3 | Lượt trên máy AMD chạy xong (68,4 RPS). Hai lượt trên máy Intel có 1 và 5 lượt đăng nhập bị từ chối `503`, kịch bản đo không thử lại nên dừng |

Kịch bản thêm 10 người mỗi giây, mỗi người đăng nhập hai tài khoản, trong khi Locust và server cùng chia 4 vCPU. Bản Pha 2 từ chối sớm kèm `Retry-After` thay vì để client chờ tới timeout, nhưng năng lực đăng nhập vẫn có hạn.

### 4.4. `GET /sessions` với 10.000 kèo

Một client gọi tuần tự 200 lần mỗi kịch bản, dữ liệu hai bản giống nhau, số kết quả trả về trùng khớp:

![Biểu đồ p50 của GET /sessions theo năm kịch bản, Pha 1 và Pha 2](images/get-sessions.svg)

| Kịch bản | p50 Pha 1 | p50 Pha 2 | Thay đổi | p95 Pha 1 | p95 Pha 2 |
|---|---:|---:|---:|---:|---:|
| Mặc định (còn chỗ) | 25,8 | 20,2 | −22% | 27,7 | 22,3 |
| Cả kèo đã đầy | 17,5 | 14,0 | −20% | 18,7 | 15,3 |
| Theo sân | 16,0 | 10,5 | −34% | 17,7 | 11,7 |
| Quận, trình độ, phí, loại kèo | 18,1 | 17,3 | −5% | 19,8 | 18,5 |
| Kèo của tôi (`host_me`) | 14,2 | 10,5 | −26% | 15,7 | 12,0 |

Khi 16 client gọi liên tục kịch bản mặc định, thông lượng tăng từ 40,9 lên 48,0 request/giây. Tính theo từng máy là tăng 18%, 15% và 13%.

### 4.5. Ghép nhóm

Thời gian p50 của riêng hàm `find_group` (ms), kịch bản nhóm hợp lệ nằm cuối danh sách:

![Biểu đồ thời gian ghép nhóm theo số ứng viên, vét cạn và quy hoạch động](images/ghep-nhom.svg)

| Số ứng viên | Vét cạn | Quy hoạch động |
|---:|---:|---:|
| 10 | 0,46 | 0,03 |
| 50 | 63 | 0,06 |
| 100 | 521 | 0,10 |
| 200 | 4209 | 0,17 |

Hai cách trả cùng nhóm ở mọi ca đo. Với dữ liệu ngẫu nhiên 200 ứng viên, thời gian giảm từ 100 ms xuống 0,14 ms.

## 5. Nghẽn còn lại và hướng tối ưu

Đo thêm bản Pha 2 ở tải ghi 50 người, thay đổi một yếu tố mỗi lần:

![Biểu đồ request/giây và p50 trên ba máy với synchronous=FULL, synchronous=NORMAL và DB trên RAM](images/ghi-dia.svg)

| Cấu hình | RPS (3 máy) | p50 (3 máy) | CPU server |
|---|---|---|---|
| Hiện tại (`synchronous=FULL`) | 68,3 / 69,6 / 75,2 | 510 / 500 / 440 | 85–92% một nhân |
| Thử `synchronous=NORMAL` | 82,9 / 86,4 / 91,7 | 350 / 320 / 280 | 109–112% |
| DB đặt trên RAM | 72,3 / 88,5 / 91,1 | 440 / 300 / 290 | 109–113% |

- Ghi đồng bộ một khối 4 KB lên đĩa Kaggle mất 6,5–7,7 ms, và các commit phải lần lượt chờ nhau. Lấy mẫu trong lúc tải cho thấy 71–76% số thread đang đứng chờ khóa ghi.
- Bỏ được chi phí đĩa thì CPU của một tiến trình Python thành giới hạn kế tiếp. Vì vậy đặt DB trên RAM cũng không nhanh hơn `NORMAL`.

| Hướng tối ưu | Lợi ích | Đánh đổi |
|---|---|---|
| `synchronous=NORMAL` | Đã đo: RPS tăng 21–24%, p50 giảm 31–36% | Mất điện hoặc sập hệ điều hành có thể mất vài commit cuối. DB không hỏng. **Chưa áp dụng**, cần nhóm quyết định |
| Giảm số câu SQL trong transaction ghi | Chưa đo. Giảm thời gian giữ khóa và CPU | Phải sửa service và repository |
| Client thử lại đăng nhập theo `Retry-After` | Xử lý được đợt đăng nhập dồn dập | Cần frontend phối hợp |
| PostgreSQL và nhiều worker | Chưa đo. Bỏ giới hạn một writer và một tiến trình | Thêm dịch vụ phải vận hành. Giới hạn tần suất phải chuyển sang kho dùng chung |

## 6. Lý do chọn và đánh đổi

| Quyết định | Lý do | Đánh đổi |
|---|---|---|
| SQLite WAL và hàng đợi ghi trong tiến trình | Hết lỗi `503` khi ghi mà vẫn chỉ cần một container | Chỉ đúng với một worker |
| Nginx trước API | Chặn request quá nhiều hoặc quá lớn trước khi tới Python | Người dùng chung IP (ký túc xá, văn phòng) dùng chung hạn mức |
| Giới hạn số lượt băm mật khẩu cùng lúc | Đăng nhập dồn dập không chiếm hết thread của API | Một số lượt bị từ chối và phải thử lại |
| `Idempotency-Key` hết hạn sau 24 giờ | Client thử lại an toàn | Thêm một bảng và việc dọn key hết hạn |
| Quy hoạch động cho ghép nhóm | Không còn bùng nổ tổ hợp | Code khó đọc hơn, phải giữ test đối chiếu |

## 7. Giới hạn của kết quả

- Kaggle là máy ảo dùng chung nên số tuyệt đối dao động giữa các máy. Nên so hai bản trên cùng máy.
- Chưa đo qua Nginx và chưa đo trên server triển khai thật.
- CD qua SSH chưa chạy lần nào vì repository chưa có secret deploy.

## Phụ lục: số đo từng lượt

Mỗi ô ghi `RPS; p50/p95/p99`. Máy 1 và 2 là Intel, máy 3 là AMD.

| Kịch bản | Bản | Máy 1 | Máy 2 | Máy 3 |
|---|---|---|---|---|
| `read` 10 | Pha 1 | 6,5; 12/20/57 | 6,7; 12/16/20 | 6,7; 10/15/20 |
| `read` 10 | Pha 2 | 6,6; 11/15/19 | 6,6; 10/13/18 | 6,6; 9/14/18 |
| `read` 50 | Pha 1 | 33,1; 13/36/68 | 33,0; 13/35/54 | 32,8; 11/27/50 |
| `read` 50 | Pha 2 | 32,9; 11/27/40 | 32,9; 11/27/39 | 32,9; 10/23/38 |
| `read` 100 | Pha 1 | không hoàn tất | 64,8; 22/110/180 | 66,1; 16/57/110 |
| `read` 100 | Pha 2 | 65,5; 18/85/140 | 65,7; 18/87/190 | 66,0; 11/42/73 |
| `lifecycle-prelogin` 10 | Pha 1 | 26,0; 41/270/810 | 27,4; 35/180/490 | 26,1; 41/280/810 |
| `lifecycle-prelogin` 10 | Pha 2 | 30,6; 21/58/82 | 31,2; 18/59/77 | 31,6; 18/47/72 |
| `lifecycle-prelogin` 50 | Pha 1 | không hoàn tất | không hoàn tất | không hoàn tất |
| `lifecycle-prelogin` 50 | Pha 2 | 68,3; 510/640/770 | 69,6; 500/600/670 | 75,2; 440/530/600 |
| `lifecycle-prelogin` 100 | Pha 1 | không hoàn tất | không hoàn tất | không hoàn tất |
| `lifecycle-prelogin` 100 | Pha 2 | 61,4; 1400/2000/2200 | 68,5; 1200/1700/1800 | 70,4; 1200/1600/1700 |
| `lifecycle` 100 | Pha 1 | không hoàn tất | không hoàn tất | không hoàn tất |
| `lifecycle` 100 | Pha 2 | không hoàn tất | không hoàn tất | 68,4; 1200/1700/1800 |
