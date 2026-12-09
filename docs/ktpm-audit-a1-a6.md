# Báo cáo kiểm toán kiến trúc, API contract và bảo mật MatchMate Backend

Workstream A, KTPM-6 đến KTPM-11

| Mục | Giá trị |
|---|---|
| Mã tài liệu | KTPM-AUDIT-A-001, bản 2.1 |
| Ngày kiểm toán | 02/12/2026 |
| Đối tượng | MatchMate Pha 2 Backend, nhánh `audit/ktpm-a1-a6`, baseline `fe71760c6d1f7fcfc98ed21b0de540fa571f6b09` |
| Cấu trúc | Tham chiếu IEEE Std 1028-2008 [1] và IEEE Std 1016-2009 [2]; chưa xác nhận tuân thủ đầy đủ |
| Tình trạng mã | Chưa commit, push hay merge |

| Bản | Ngày | Nội dung |
|---|---|---|
| 1.0 | 02/12/2026 | Audit ban đầu A1 đến A6 |
| 2.0 | 02/12/2026 | Viết lại theo IEEE 1028, rà soát độc lập, thêm F-01 đến F-09, đánh giá khả năng áp dụng của các advisory phụ thuộc |
| 2.1 | 09/12/2026 | Sửa test `test_runtime_engine_uses_explicit_test_database`, chạy lại regression: 297 pass, 0 fail với `PYTHONUTF8=1` |

## Tóm tắt

Báo cáo này ghi lại kết quả kiểm toán kiến trúc phân tầng, xác thực và phân quyền JWT, error envelope, CORS, độ khớp của OpenAPI và nhãn phạm vi Pha 2. Trong lượt kiểm toán, sửa hai điểm thuộc phạm vi Workstream A: thời gian xử lý khi đăng nhập bằng tài khoản không tồn tại, và việc thiếu cấu hình CORS. Cả hai đều có regression test đi kèm. API nghiệp vụ, DB schema, state machine và frontend không đổi.

Kết quả chạy lại regression ngày 02/12: 296 pass, 1 fail, khớp với bản 1.0. Ngày 09/12 test đỏ đã được sửa và regression chạy lại cho kết quả 297 pass, 0 fail với `PYTHONUTF8=1` (mục 6). Bổ sung 9 mục F-01 đến F-09. Ba mục mức Trung bình là: `/auth/login` chưa giới hạn tần suất (F-01), dependency ghim đang có advisory (F-02), và danh sách tuyến cần đăng nhập được duy trì thủ công nên tuyến mới mặc định công khai (F-03). Chưa mục nào trong ba mục này được sửa trong mã. F-03 mới chỉ được giảm nhẹ bằng test.

| Mức | Số lượng | Mã |
|---|---|---|
| Trung bình | 3 | F-01, F-02, F-03 |
| Thấp | 4 | F-04, F-05, F-06, F-07 |
| Thông tin | 2 | F-08, F-09 |

Việc A6 chưa đóng được vì demo chưa dọn được file tạm trên Windows, regression vẫn cần `PYTHONUTF8=1` mới xanh hoàn toàn, và còn thiếu xác nhận của D5, reviewer chéo và frontend. Chi tiết ở mục 8.

## 1. Giới thiệu

### 1.1 Mục đích

Báo cáo ghi phạm vi, cách làm, bằng chứng, phát hiện và quyết định của Workstream A để reviewer chéo và QA có thể tự kiểm lại. Nó cũng là hồ sơ bàn giao theo DoD của KTPM-2: có bằng chứng test và log, có code review, có bàn giao, và không ghi PASS cho thứ chưa chạy.

### 1.2 Phạm vi

Trong phạm vi: kiến trúc các tầng, authentication, authorization, OpenAPI, contract freeze, error envelope, CORS và nhãn phạm vi.

Ngoài phạm vi: nghiệp vụ matching, DB schema, frontend, tải và hiệu năng, hạ tầng triển khai thật. Không thêm GPS, chat, payment hay booking thật.

### 1.3 Quy ước

- "Đã xác nhận": đã chạy lệnh hoặc đọc mã trong lượt kiểm toán này.
- "Chưa xác minh": chưa chạy hoặc chưa đọc. Không được hiểu là đạt.
- Mức nghiêm trọng là đánh giá của người kiểm toán, chưa tính điểm CVSS.

### 1.4 Thuật ngữ

| Thuật ngữ | Nghĩa |
|---|---|
| ADR | Architecture Decision Record, bản ghi quyết định kiến trúc |
| ASVS | Application Security Verification Standard của OWASP |
| CORS | Cross-Origin Resource Sharing |
| DAST | Dynamic Application Security Testing |
| DoD | Definition of Done |
| JWT | JSON Web Token |
| ReDoS | Regular expression Denial of Service |
| UoW | Unit of Work |

## 2. Tài liệu tham chiếu

[1] IEEE Std 1028-2008, *IEEE Standard for Software Reviews and Audits*.
[2] IEEE Std 1016-2009, *IEEE Standard for Information Technology: Systems Design: Software Design Descriptions*.
[3] OWASP, *Application Security Verification Standard 4.0.3*, 2021.
[4] OWASP, *API Security Top 10 2023*.
[5] MITRE, *Common Weakness Enumeration (CWE)*, https://cwe.mitre.org.
[6] M. Jones, J. Bradley, N. Sakimura, "JSON Web Token (JWT)," RFC 7519, 2015.
[7] Y. Sheffer, D. Hardt, M. Jones, "JSON Web Token Best Current Practices," RFC 8725, 2020.
[8] P. Grassi et al., *Digital Identity Guidelines: Authentication and Lifecycle Management*, NIST SP 800-63B.
[9] WHATWG, *Fetch Standard*, phần CORS protocol.
[10] Tài liệu dự án: `docs/dac-ta.md`, `docs/kien-truc.md`, `docs/openapi.json`, báo cáo Notion Pha 2.

## 3. Cách làm và môi trường

Các bước: kiểm kê kiến trúc và contract, dựng threat model, đọc mã các thành phần bảo mật, viết test tái hiện lỗi, sửa tối thiểu, chạy lint và regression, rồi rà soát lại độc lập và quét phụ thuộc.

| Hạng mục | Giá trị |
|---|---|
| Hệ điều hành | Windows 11 |
| Runtime | Python 3.12.10 (`requires-python >=3.11`; Dockerfile dùng 3.11-slim) |
| Thư viện chính | FastAPI 0.143.0, Starlette 0.52.1, SQLAlchemy 2.1.4, PyJWT 2.15.1, Ruff 0.17.0 |
| Cơ sở dữ liệu | SQLite tạm của test, không đụng DB người dùng |
| Quét phụ thuộc | pip-audit trên `constraints.txt`, với `--no-deps --disable-pip` |
| Không thực hiện | DAST, fuzzing, đo timing thống kê |

## 4. Kiến trúc

### 4.1 Các tầng

Router → Service → Contract/Port ← Repository → SQLite. Composition root và `dependencies` ghép các implementation vào.

| Thành phần | Vị trí | Trách nhiệm |
|---|---|---|
| Composition root | `app/main.py` (`create_app()`) | Ghép middleware, error handler, router và `/health` |
| HTTP/API | `app/features/*/router.py`, `session_router.py`, `participation_router.py` | Schema, HTTP, mapping, DI |
| Service, contract, domain | `app/features/*/*service.py`, `*contracts.py`, `app/domain/` | Luật nghiệp vụ và abstraction, không phụ thuộc framework hay ORM |
| Persistence | `app/features/*/*repository.py`, `app/db/` | SQLAlchemy, constraint, UnitOfWork |
| Kiểm tra import | `tests/test_architecture.py` | Chặn import web và DB trong module nghiệp vụ. Không kiểm toàn bộ đồ thị phụ thuộc |

Session router hiện tự ghép UoW và repository ngay trong router. Giữ nguyên vì chuyển tầng cần phê duyệt. Bản này tham chiếu theo tên file và hàm thay cho số dòng, vì số dòng đổi theo working tree.

### 4.2 Contract tĩnh tại baseline

| Method và path | Xác thực | Request | Response thành công | Status khai báo |
|---|---|---|---|---|
| POST /auth/register | Công khai | RegisterRequest | UserSelf | 201, 409, 422, 503 |
| POST /auth/login | Công khai | LoginRequest | TokenData | 200, 401, 422, 503 |
| GET /venues | Công khai | VenueQuery | PageResult_VenueView_ | 200, 422, 503 |
| GET /sessions | Tùy chọn; `host_me=true` cần JWT | SessionQuery | PageResult_SessionSummary_ | 200, 401, 422, 503 |
| POST /sessions | JWT | CreateSessionRequest | SessionDetail | 201, 401, 404, 409, 422, 503 |
| GET /sessions/{session_id} | JWT | Path ID | SessionDetail | 200, 401, 404, 422, 503 |
| DELETE /sessions/{session_id} | Host | Path ID | SessionDetail | 200, 401, 403, 404, 409, 422, 503 |
| POST /participations | JWT | JoinSessionRequest | ParticipationDetailResponse | 201, 401, 403, 404, 409, 422, 500, 503 |
| POST /participations/{id}/decision | Host | Path ID, DecisionRequest | ParticipationDetailResponse | 200, 401, 403, 404, 409, 422, 500, 503 |
| DELETE /participations/{id} | Chủ lượt | Path ID | ParticipationDetailResponse | 200, 401, 403, 404, 409, 422, 500, 503 |
| POST /matching/requests | JWT | CreateMatchingRequest | MatchingResult | 201, 401, 404, 409, 422, 503 |
| GET /health | Công khai | không | Object status | 200 |

Nguồn: `docs/openapi.json`, các router, `docs/dac-ta.md`. Cột status là status được khai báo, không phải mọi status có thể xảy ra lúc chạy.

## 5. Phát hiện

### 5.1 Tổng hợp

| ID | Mức | Phát hiện | Tham chiếu | Tình trạng |
|---|---|---|---|---|
| F-01 | Trung bình | Không giới hạn tần suất, không chống dò mật khẩu ở `/auth/login` và `/auth/register` | CWE-307, ASVS V2.2, API4:2023 | Mở |
| F-02 | Trung bình | Dependency ghim có advisory: 14 dòng, 8 ID duy nhất, 4 gói | CWE-1395, ASVS V14.2 | Mở. Đã đánh giá khả năng áp dụng, chưa thử khai thác |
| F-03 | Trung bình | Tuyến cần đăng nhập là danh sách thủ công, tuyến mới mặc định công khai | CWE-862, ASVS V4.1.3 | Giảm nhẹ bằng test, thiết kế chưa đổi |
| F-04 | Thấp | `LoginRequest.password` không có `max_length`, body không bị giới hạn kích thước | CWE-400, CWE-770 | Mở |
| F-05 | Thấp | JWT không có `iss`, `aud`, không thu hồi, không refresh; TTL mặc định 60 phút | RFC 8725, CWE-613 | Mở |
| F-06 | Thấp | Timing khi đăng nhập đã giảm nhưng chưa đo | CWE-208, CWE-204 | Giảm nhẹ (ADR-A2), còn rủi ro dư |
| F-07 | Thấp | Ứng dụng không đặt header bảo mật; TLS và HSTS chưa thuộc ứng dụng | ASVS V14.4 | Mở, xử lý ở proxy |
| F-08 | Thông tin | `load_settings()` đọc `.env` trên mỗi request có `Authorization` | Độ bền, hiệu năng | Quan sát |
| F-09 | Thông tin | Các kiểm soát đã xác nhận đạt (mục 5.3) | | Đóng |

### 5.2 Chi tiết

**F-01. Thiếu giới hạn tần suất.** Kiểm tra `app/` và không thấy rate limit, lockout hay độ trễ tăng dần. Một nguồn có thể thử mật khẩu vô hạn. Mỗi lượt đăng nhập tốn một lần băm Argon2, kể cả với tài khoản không tồn tại sau ADR-A2, nên kẻ tấn công vừa đoán được mật khẩu vừa đốt được CPU. Hướng xử lý: giới hạn theo IP và theo email đã chuẩn hóa, ở reverse proxy hoặc middleware, trả 429 kèm `Retry-After` trong error envelope hiện có. Thêm status 429 là thay đổi public API nên cần duyệt và cập nhật contract trước. Ứng dụng chạy `--workers 1` nên bộ đếm trong bộ nhớ dùng được, nhưng mất khi khởi động lại.

**F-02. Dependency có advisory.** pip-audit báo 14 dòng, trong đó có dòng lặp, tương ứng 8 ID duy nhất. Đọc mô tả advisory do pip-audit trả về, rồi đối chiếu với mã trong `app/` và `scripts/` để đánh giá khả năng áp dụng. Chưa có thử nghiệm khai thác thực tế.

| Gói (ghim) | ID | Nội dung rút gọn | Bản sửa | Khả năng áp dụng |
|---|---|---|---|---|
| starlette 0.52.1 | PYSEC-2026-248 (CVE-2026-54282) | Path request không được kiểm trước khi dựng lại `request.url`; path không bắt đầu bằng `/` làm sai host và path | 1.3.0 | Có thể liên quan. `requires_authentication` đọc `request.url.path` để quyết định tuyến nào cần JWT. Server ASGI thường loại path dạng này, nên chưa kết luận, cần test |
| starlette 0.52.1 | PYSEC-2026-161 (CVE-2026-48710) | Không kiểm header `Host` khi dựng lại URL | 1.0.1 | Cùng điểm đọc `request.url.path`. Mã không dùng `request.url` đầy đủ hay `url_for` |
| starlette 0.52.1 | PYSEC-2026-249 (CVE-2026-54283) | `request.form()` bỏ qua giới hạn với `application/x-www-form-urlencoded` | 1.3.1 | Thấp. `app/` không có `Form`, `UploadFile` hay `request.form()`, API chỉ nhận JSON |
| starlette 0.52.1 | PYSEC-2026-2281 (CVE-2026-48818) | `StaticFiles` trên Windows xử lý đường dẫn UNC | 1.1.0 | Không áp dụng, không dùng `StaticFiles` |
| starlette 0.52.1 | PYSEC-2026-2280 (CVE-2026-48817) | `HTTPEndpoint` chọn handler bằng `getattr` theo method | 1.1.0 | Không áp dụng, không dùng `HTTPEndpoint` |
| certifi 2026.7.22 | PYSEC-2026-4320 | Bộ CA chứa root `emSign ECC Root CA - G3` có intermediate bị lộ khóa | 2026.10.18 | Thấp. Chỉ do `httpx`, `requests`, `locust` kéo vào (công cụ dev và load test). Ứng dụng không gọi TLS ra ngoài. Cần xác nhận certifi không có trong image chạy thật |
| dnspython 2.9.0 | CVE-2026-128089 | Parser zone file với bản ghi WKS gây cạn bộ nhớ hoặc CPU | 2.9.2 | Thấp. Do `email-validator` kéo vào, ứng dụng không parse zone file. Chưa kiểm cấu hình `check_deliverability` |
| opentelemetry-api 1.45.1 | CVE-2026-126360 | ReDoS ở `TraceContextTextMapPropagator.extract()` với `traceparent` dị dạng | 1.45.2 | Thấp. `pip show` cho thấy `fastapi` kéo vào, `app/` không import `opentelemetry`. Chưa kiểm có instrumentation nào đang bật |

Starlette nằm trên mọi request, gồm cả `CORSMiddleware` và `BaseHTTPMiddleware`. Nâng nó qua nhiều phiên bản kéo theo nâng FastAPI cho tương thích, nên phải chạy lại regression và so lại OpenAPI. Chưa thực hiện trong lượt kiểm toán. Việc nên làm trước: thêm test gửi path dị dạng và header `Host` bất thường để chắc middleware JWT không bị vượt, và đưa `pip-audit` vào CI.

**F-03. Danh sách tuyến bảo vệ thủ công.** `requires_authentication` trong `app/features/auth/middleware.py` liệt kê các tuyến cần JWT. Tuyến nào không có trong danh sách thì công khai. Hiện `tests/integration/test_contract_security.py` kiểm thiếu JWT trên đủ 8 operation hoặc case có điều kiện và đối chiếu với OpenAPI, nên một tuyến mới bị quên sẽ lộ ra khi chạy test. Về lâu dài nên gắn `Depends(require_user)` vào từng route, hoặc đảo thành allowlist các tuyến công khai để tuyến mới mặc định bị chặn. Đây là đổi thiết kế, cần duyệt.

**F-04. Đăng nhập không giới hạn độ dài mật khẩu.** `RegisterRequest.password` có `max_length=128`, còn `LoginRequest.password` chỉ có `strict=True`. Ai đó có thể gửi mật khẩu rất dài vào bước băm Argon2. Thêm `max_length=128` cho login không ảnh hưởng người dùng hợp lệ vì đăng ký đã chặn ở 128. Nên giới hạn thêm kích thước body ở proxy. Sửa schema làm đổi OpenAPI, nên phải cập nhật `docs/openapi.json` và xin duyệt.

**F-05. Thiết kế JWT.** Đã xác nhận: ghim `HS256`, bắt buộc `sub`, `iat`, `exp`, kiểm kiểu và miền giá trị của `sub`, kiểm người dùng còn tồn tại, secret tối thiểu 32 byte. So với RFC 8725 [7], còn thiếu `iss` và `aud`, và chưa có cơ chế thu hồi hay đăng xuất. Token bị lộ vẫn dùng được đến hết TTL. Với Pha 2 có thể chấp nhận nếu nhóm ghi rõ, nhưng cần quyết định lại trước khi nhiều dịch vụ dùng chung secret.

**F-06. Timing khi đăng nhập.** Trước khi sửa, tài khoản không tồn tại trả 401 mà không băm mật khẩu, nên thời gian phản hồi khác hẳn tài khoản có thật. Sau khi sửa (ADR-A2), mọi lượt đăng nhập đều gọi `verify` một lần. Với tài khoản không tồn tại, mật khẩu được so với một hash Argon2 giả sinh một lần lúc import, và kết quả luôn là từ chối. `tests/auth/test_login_timing.py` kiểm số lần gọi `verify`, chứ không đo thời gian. Vẫn còn rủi ro dư: chênh lệch thời gian truy vấn DB, tham số Argon2 của hash cũ nếu chính sách từng đổi, và `POST /auth/register` vẫn trả 409 khi email đã tồn tại, đúng như contract. Chưa đủ bằng chứng khẳng định hai đường có thời gian bằng nhau. Muốn kết luận cần đo hai nhóm mẫu (email có và không có) với số mẫu đủ lớn.

**F-07. Header bảo mật và TLS.** Ứng dụng không đặt `X-Content-Type-Options`, `Cache-Control` cho phản hồi chứa token, hay HSTS, và uvicorn chạy HTTP thuần. `compose.yaml` chỉ mở `127.0.0.1:8000`, nên khi triển khai TLS và các header này phải do reverse proxy lo. Riêng phản hồi của `POST /auth/login` nên có `Cache-Control: no-store`.

**F-08. Đọc cấu hình theo từng request.** `JwtMiddleware.dispatch` gọi `load_settings()`, hàm này đọc `.env` bằng `load_dotenv`, với mỗi request có `Authorization`. Việc này tốn I/O không cần thiết, và lỗi cấu hình như secret quá ngắn chỉ lộ ra ở request đầu tiên thay vì lúc khởi động. Chưa kiểm chứng phản hồi cụ thể khi ngoại lệ đó xảy ra. Nên nạp và kiểm tra cấu hình một lần khi khởi động.

### 5.3 Kiểm soát đã xác nhận đạt

| Kiểm soát | Bằng chứng |
|---|---|
| Chuẩn hóa email, băm Argon2, không trả mật khẩu | `auth/service.py`, `auth/security.py`, `auth/schemas.py`; `tests/auth/` |
| JWT: chữ ký, thuật toán HS256, `exp`, `iat`, `sub`, người dùng còn tồn tại | `auth/tokens.py`, `auth/middleware.py`; `tests/auth/test_jwt_middleware.py` |
| 401 đến trước 422; tuyến công khai và có điều kiện | `auth/middleware.py`; `tests/sessions/test_api.py`, `tests/integration/test_main.py` |
| Phân quyền host và chủ lượt; người dùng khác nhận 403 | service phiên và lượt tham gia; `tests/sessions/test_api.py` |
| Error envelope, request ID, không echo đầu vào | `app/api/error_handlers.py`; `tests/foundation/test_error_handlers.py` |
| DB bận trả 503 kèm `Retry-After` | `error_handlers.py`, `middleware.py` |
| SQL injection | Truy vấn dùng SQLAlchemy có tham số. Chỗ duy nhất nội suy chuỗi là `PRAGMA busy_timeout` trong `app/db/session.py`, và giá trị đã bị ép thành `int` không âm (loại cả `bool`) |
| Bí mật | `.env` nằm trong `.gitignore` (kiểm bằng `git check-ignore`); `.env.example` để trống secret; compose bắt buộc có `JWT_SECRET_KEY` |
| Container | Dockerfile chạy bằng user không đặc quyền (uid 10001) |
| CORS | Opt-in, không wildcard, `allow_credentials=False`, kiểm tra origin chặt (ADR-A3) |

## 6. Kết quả kiểm chứng

| Kiểm tra | Kết quả | Nguồn |
|---|---|---|
| Ruff lint | Đạt | Chạy lại 09/12/2026 |
| Ruff format | Đạt, 104 file | Chạy lại 09/12/2026 |
| `pytest -q` baseline, trước thay đổi | 258 pass, 5 fail, 2 warning (56,10 s) | Bản 1.0 |
| Sau sửa test kiến trúc và thêm test contract, security | 15 pass | Bản 1.0 |
| Sau cấu hình CORS | 67 pass | Bản 1.0 |
| Tái hiện timing login trước khi sửa | 1 fail, 1 pass | Bản 1.0 |
| Sau sửa timing | 70 pass | Bản 1.0 |
| Regression với `PYTHONUTF8=1`, trước khi sửa test | 296 pass, 1 fail, 2 warning (39,20 s) | Chạy lại 02/12/2026, khớp bản 1.0 |
| Regression với `PYTHONUTF8=1`, trước khi sửa test | 296 pass, 1 fail, 2 warning (47,45 s) | Chạy lại 09/12/2026, cùng một test đỏ |
| **Regression cuối với `PYTHONUTF8=1`** | **297 pass, 0 fail, 2 warning (51,42 s)** | **Chạy lại 09/12/2026, sau khi sửa test** |
| Regression không đặt `PYTHONUTF8` | 294 pass, 3 fail, 2 warning (51,62 s) | Chạy 09/12/2026 |
| Demo HTTP với `PYTHONUTF8=1` | 9/9 bước nghiệp vụ đúng, thoát mã 1 do WinError 32 khi xóa DB tạm | Bản 1.0, chưa chạy lại |
| Quét phụ thuộc (pip-audit) | 14 dòng, 8 ID duy nhất, 4 gói | Chạy 02/12/2026 |

Lệnh (PowerShell):

```powershell
.venv/Scripts/python.exe -m ruff check .
.venv/Scripts/python.exe -m ruff format --check .
$env:PYTHONUTF8='1'; .venv/Scripts/python.exe -m pytest -q --tb=short
$env:PYTHONUTF8='1'; .venv/Scripts/python.exe -m scripts.demo
```

Test đỏ trước đây là `tests/foundation/test_session.py::test_runtime_engine_uses_explicit_test_database`. Nguyên nhân đã xác nhận ngày 09/12: SQLAlchemy 2.1 in `str(engine.url)` kèm percent-encode (`E%3A%5C...`), còn test so với chuỗi đường dẫn Windows thô. Kết nối và `busy_timeout` của engine runtime đúng. Đã sửa ngày 09/12: test in `engine.url.database` và so với `str(tmp_path / "environment.db")`. Phần kiểm `busy_timeout` và số assertion giữ nguyên. Không đổi mã trong `app/`.

Hai warning còn lại là cảnh báo deprecation của anyio (`BlockingPortal`) và `InsecureKeyLengthWarning` của PyJWT. Cảnh báo sau do test cố ý dùng khóa 36 byte để kiểm tra việc từ chối thuật toán khác. Không warning nào là lỗi nghiệp vụ.

Hai test seed và test ghi load report chỉ pass khi bật `PYTHONUTF8=1`. Đây là cách né lỗi môi trường Windows, chưa chứng minh I/O chạy được trên mọi nền tảng. Ngày 09/12, khi không đặt `PYTHONUTF8`, ba test đỏ là `tests/discovery/test_seed.py::test_demo_seed_is_idempotent`, `tests/discovery/test_seed.py::test_load_seed_is_idempotent_and_uses_real_auth_hash` và `tests/load/test_runner.py::test_runner_writes_summary_to_artifacts_not_docs`. Chưa chạy CI trên Linux.

## 7. Quyết định thiết kế (ADR)

| ADR | Quyết định | Ảnh hưởng |
|---|---|---|
| A1 | Giữ kiến trúc và import boundary. Sửa `tests/test_architecture.py` để đọc UTF-8, không giảm assertion | Test |
| A2 | Đăng nhập với tài khoản không tồn tại vẫn gọi `verify` một lần, với hash Argon2 giả, và luôn từ chối. Không đổi hash người dùng, JWT, mã lỗi hay schema công khai | `auth/security.py`, `auth/service.py`, `auth/contracts.py` |
| A3 | CORS bật theo `CORS_ALLOWED_ORIGINS`, mặc định tắt. Không wildcard, không credentials. Cho phép GET, POST, DELETE; header `Authorization`, `Content-Type`; expose `X-Request-ID`, `Retry-After`, `WWW-Authenticate`. Middleware CORS đăng ký sau JWT nên phản hồi 401 cũng có header CORS. Origin mẫu `localhost:5173` chỉ để test. Chưa chứng minh CORS có mặt trên lỗi 500 chưa được xử lý | `app/api/cors.py`, `app/main.py`, `.env.example`, `compose.yaml` |
| A4 | Thêm regression gate so OpenAPI runtime với file versioned; kiểm thiếu JWT trên 8 operation, claim sai định dạng, rút lượt tham gia của người khác, không echo mật khẩu | `tests/integration/test_contract_security.py` |
| A5 | Chuẩn hóa nhãn Pha 2 ở README, `pyproject.toml`, `app/main.py`, OpenAPI info, `docs/kien-truc.md`, tiêu đề kèo demo. Giữ version 0.0.1 | Tài liệu, metadata |

Tách `app/main.py` thành `create_app()` để test dựng được app theo cấu hình. `app = create_app()` giữ nguyên điểm vào cho uvicorn.

## 8. Việc còn mở và bàn giao

| # | Việc | Người phụ trách |
|---|---|---|
| 1 | Test `test_runtime_engine_uses_explicit_test_database` đã sửa ngày 09/12, regression 297 pass. Còn lại: ba test seed và ghi load report vẫn đỏ khi không đặt `PYTHONUTF8=1`, cần chỉ định `encoding="utf-8"` tường minh | B/D |
| 2 | Demo không dọn được SQLite tạm (WinError 32). Cần xử lý vòng đời file handle | D |
| 3 | Xác nhận origin thật của frontend cho `CORS_ALLOWED_ORIGINS` | Frontend |
| 4 | Quyết định cách xử lý F-01 và F-04, kể cả việc thêm 429 vào contract | Nhóm A, cần duyệt |
| 5 | Nâng dependency theo F-02, kèm regression và so OpenAPI | Nhóm A/D |
| 6 | Sign-off regression của D5 và reviewer chéo | D5, QA |

Không sửa phần nghiệp vụ hay kiểm thử thuộc B, C, D ngoài phạm vi đã được xác nhận.

## 9. Truy vết

| Việc | Mục tiêu | Thay đổi | Bằng chứng |
|---|---|---|---|
| A1 (KTPM-6) | Kiểm kê kiến trúc, API, import boundary | `tests/test_architecture.py` | Mục 4; test kiến trúc pass |
| A2 (KTPM-7) | Threat model, auth và authorization | `auth/security.py`, `auth/service.py`, `auth/contracts.py` | F-06, ADR-A2; `tests/auth/test_login_timing.py` |
| A3 (KTPM-8) | Tích hợp frontend, CORS, OpenAPI | `app/api/cors.py`, `app/main.py`, `.env.example`, `compose.yaml`, `docs/cai-dat-va-tai.md` | ADR-A3; `tests/integration/test_cors.py` |
| A4 (KTPM-9) | Test matrix bảo mật | `tests/integration/test_contract_security.py` | ADR-A4; F-03 |
| A5 (KTPM-10) | Nhãn Pha 2 | `README.md`, `pyproject.toml`, `app/main.py`, `docs/openapi.json`, `docs/kien-truc.md`, `scripts/demo.py` | ADR-A5 |
| A6 (KTPM-11) | Bàn giao và ADR | `docs/ktpm-audit-a1-a6.md` | Mục 6 đến 8 và 10 |

### Đối chiếu Plane ngày 03/12/2026 — hồ sơ bàn giao A6

Đã xác minh trực tiếp danh sách 29 work item trong dự án KTPM, workspace `nlp`. Ánh xạ KTPM-6 đến KTPM-11 với A1 đến A6 là chính xác. A1–A5 đang ở Done; A6 ở Backlog; KTPM-2 ở In Progress. Đây là trạng thái quản lý trên Plane, không thay thế kết quả kiểm thử.

| Điều kiện nghiệm thu A6 | Bằng chứng / trạng thái ngày 03/12 |
|---|---|
| ADR, sơ đồ tầng, auth threat model, API matrix, rủi ro | Hồ sơ hiện tại, mục 4–7 và 10; reviewer cần rà soát |
| Test output | Mục 6: lần chạy 02/12 là 296 pass / 1 fail; lần chạy 09/12 sau khi sửa test là 297 pass / 0 fail với `PYTHONUTF8=1`. Chưa có xác nhận của D5 |
| Diff link / commit | Nhánh `audit/ktpm-a1-a6` đang có thay đổi chưa commit; chưa có link PR hoặc commit nghiệm thu |
| D5 regression, negative auth, smoke load | KTPM-24 vẫn Backlog; phụ thuộc A6 chưa đạt |
| Reviewer chéo D | chưa có xác nhận review A6 |
| Giới hạn và rủi ro | Mục 8 và 10; cần xử lý/xác nhận trước sign-off |

A6 có hạn 17:00 ICT ngày 11/12/2026. Không đóng A6 hoặc KTPM-2 trước khi đủ bằng chứng theo acceptance criteria; không thay đổi trạng thái hoặc sửa phạm vi ticket của nhóm D. Bước tiếp theo: xác minh lại test đỏ, phối hợp D5 và reviewer, lưu commit/diff link khi được phê duyệt, rồi đối chiếu các tiêu chí trên.

## 10. Rủi ro

| Rủi ro | Khả năng | Tác động | Biện pháp | Phụ trách |
|---|---|---|---|---|
| Dò mật khẩu hoặc đốt CPU qua login (F-01, F-04) | Cao nếu mở ra Internet | Trung bình | Rate limit, `max_length`, giới hạn body | Nhóm A |
| Dependency có advisory (F-02) | Trung bình | Thấp đến trung bình | Nâng phiên bản, `pip-audit` trong CI | Nhóm A/D |
| Tuyến mới quên đăng ký bảo vệ (F-03) | Trung bình | Cao | Test đối chiếu route; về sau đổi sang chặn mặc định | Nhóm A |
| Token bị lộ dùng được đến hết TTL (F-05) | Thấp | Trung bình | Giảm TTL, thêm `jti` hoặc danh sách thu hồi nếu cần | Nhóm A |
| Cấu hình CORS lệch origin thật | Trung bình | Thấp | Frontend xác nhận origin | Frontend |
| Test phụ thuộc môi trường Windows và UTF-8 | Cao | Thấp | Chạy CI trên Linux, đặt encoding tường minh khi đọc ghi file | D |

## 11. Phụ lục

### Phụ lục A. Tệp thay đổi trong working tree

Sửa: `.env.example`, `README.md`, `app/features/auth/{contracts,security,service}.py`, `app/main.py`, `compose.yaml`, `docs/cai-dat-va-tai.md`, `docs/kien-truc.md`, `docs/openapi.json`, `pyproject.toml`, `scripts/demo.py`, `tests/test_architecture.py`, `tests/foundation/test_session.py`.

Thêm: `app/api/cors.py`, `docs/ktpm-audit-a1-a6.md`, `tests/auth/test_login_timing.py`, `tests/integration/test_contract_security.py`, `tests/integration/test_cors.py`.

### Phụ lục B. Những gì chưa làm

Chưa thực hiện: DAST, fuzzing, đo timing thống kê, kiểm thử tải trên bản đã sửa, CI trên Linux, chạy lại demo HTTP, quét bí mật trong lịch sử git, SAST bằng công cụ chuyên dụng. Kết luận chỉ đúng với working tree tại thời điểm kiểm toán.

### Phụ lục C. Phê duyệt

| Vai trò | Trạng thái xác nhận | Ngày | Bằng chứng |
|---|---|---|---|
| Workstream A | Chưa nghiệm thu | — | Chưa có commit/diff nghiệm thu |
| Review chéo (QA) | Chưa xác minh | — | Chưa có xác nhận review |
| D5 | Chưa nghiệm thu | — | KTPM-24 còn Backlog |

Đối chiếu nhật ký thực thi ngày 04/12/2026: regression toàn bộ ngày 03/12 kết thúc với mã thoát 1 (process `1796298696570231000-28532`, 54,108 giây); lần chạy tập trung `tests/foundation/test_session.py::test_runtime_engine_uses_explicit_test_database` cùng ngày cũng kết thúc mã 1 (process `1796305970399348000-28532`, 23,823 giây, gồm lint và format). Không truy xuất được stdout của tiến trình cũ (`unknown processId`); chưa xác nhận số lượng test hoặc nguyên nhân lỗi từ hai lần chạy này. Giữ số liệu ngày 02/12 tại mục 6 dưới dạng bằng chứng lịch sử. Kết quả hiện hành là lần chạy ngày 09/12: 297 pass, 0 fail với `PYTHONUTF8=1` (stdout đã xem trực tiếp).

## 12. Kết luận

Kiến trúc phân tầng và các kiểm soát xác thực, phân quyền, error envelope đã được kiểm lại bằng mã và test, kết quả khớp với bản 1.0. Hai thay đổi trong phạm vi (timing khi đăng nhập, CORS) đều có test đi kèm. Việc mở ra cho nhóm quyết định gồm giới hạn tần suất cho login (F-01), nâng dependency (F-02) và đổi cách khai báo tuyến bảo vệ (F-03).

Thứ tự xử lý đề xuất: F-02, F-01, F-04, F-03, F-05, F-07, F-08.