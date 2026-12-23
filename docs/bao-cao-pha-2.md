# Báo cáo Pha 2 — MatchMate Backend (`matchmate-backend-v2`)

> **Trạng thái tài liệu:** Hoàn chỉnh với số đo **Kaggle CPU chính thức** (`4 vCPU`, `environment="kaggle"`, notebook `notebook0baf03cf0d`, thời gian chạy `1009.905s`).

---

## 1. Phạm vi và bối cảnh

- **Repo chính thức Pha 2:** `KidouNguyen25/matchmate-backend-v2`
- **Commit baseline:** `fe71760` *(Pha 1)*
- **Commit sau tích hợp:** `3c7d4b8` *(`main`, đã merge PR #2, #3, #4, #5, #6, #7)*
- **Kiểm chứng tự động trên `main` (`3c7d4b8`):**
  - CI run `51038323899`: **success** *(Lint, Format, Tests & Coverage — 408 pytest passed; `pip-audit`; Docker Build, Trivy Scan & API Smoke Test)*
  - CD run `51038323897`: **success**
  - `pip-audit`: giảm từ **12 cảnh báo → 0 cảnh báo** *(nâng `dnspython==2.9.2`, `opentelemetry-api==1.45.2`, `starlette==1.3.1`)*

---

## 2. Sơ đồ kiến trúc trước và sau

### Trước (Pha 1 — `fe71760`)

```mermaid
flowchart LR
    Client["Client / Load Test"] --> API["FastAPI / Uvicorn (1 worker)"]
    API --> Env[".env đọc lại theo request"]
    API --> Auth["Argon2 + DB chung transaction"]
    API --> DB["SQLite (mặc định, chưa WAL/pool tường minh)"]
```

### Sau (Pha 2 — `main` `3c7d4b8`)

```mermaid
flowchart LR
    Client["Client"] --> Nginx["Nginx Reverse Proxy\n(rate limit 429, body 64k 413,\nsecurity headers)"]
    Nginx -- "X-Forwarded-For / X-Real-IP\n(FORWARDED_ALLOW_IPS)" --> API["FastAPI / Uvicorn\n(/health/live, /health/ready,\nCORS, body limit)"]
    API --> Auth["Auth Bulkhead\n(max_length=128, tách băm Argon2,\n503 AUTH_OVERLOADED)"]
    API --> WriteQ["In-process write queueing\n+ Idempotency-Key (24h TTL)"]
    API --> Opt["GET /sessions tối ưu\n+ Matching DP"]
    WriteQ --> DB["SQLite WAL + QueuePool\n+ Composite Indexes\n(503 DATABASE_BUSY)"]
    Opt --> DB
```

---

## 3. Tóm tắt thay đổi theo nhóm

| Nhóm | PR / Phạm vi chính | Thay đổi nổi bật |
| :--- | :--- | :--- |
| **A — Bảo mật & đăng nhập** | PR #4, #5, #7 | Đọc `.env` một lần; giới hạn mật khẩu đăng nhập `128` ký tự; tách băm Argon2 khỏi giao dịch DB; giới hạn lượt đăng nhập đồng thời (`503 AUTH_OVERLOADED`); cấu hình Nginx `429`/`413` và header bảo mật; CORS & log `request_id` không ghi email; từ chối ký tự NUL (`422`). |
| **B — Database, Health & Idempotency** | `v2/main` (`2d94633`), PR #7 | Bật SQLite WAL; cấu hình connection pool tường minh (`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`); trả `503 DATABASE_BUSY` khi hết kết nối; thêm `/health/live` & `/health/ready` (kiểm tra schema); bảng `idempotency_keys` (TTL 24h) + `Idempotency-Key` cho `POST /sessions`; composite index trên bảng `sessions`. |
| **C — Truy vấn & Matching** | PR #2 | Tối ưu truy vấn `GET /sessions` + test đối chiếu cũ/mới; bộ kiểm tra oracle độc lập cho `find_group`; chuyển thuật toán matching sang quy hoạch động (DP). |
| **D — Đo đạc, Docker/CI & Báo cáo** | PR #3, #6 | Sửa lỗi UTF-8/URL SQLite trên Windows; sửa `WinError 32` trong `scripts/demo.py` (`engine.dispose()` + retry cleanup); thêm profile `lifecycle-prelogin` tách đo pha đăng nhập và pha ghi; gắn Nginx vào `compose.yaml` (`--proxy-headers` / `FORWARDED_ALLOW_IPS`); cập nhật `docs/openapi.json`; thêm smoke test `/health/live`, `/health/ready`, `Idempotency-Key` replay, Nginx `413`/`429` vào `ci.yml`; đồng bộ `compose.yaml` & `nginx/default.conf` qua SCP + `nginx -t` + reload Nginx trong `cd.yml`; nâng 3 gói sửa 12 cảnh báo `pip-audit`; tắt rate limit riêng cho server đo tải trực tiếp trong `run_kaggle_load_test.py`. |

---

## 4. Kết quả đo đạc (Trước và Sau — Kaggle CPU, `4 vCPU`)

> Nguồn dữ liệu: `results_kaggle.zip` từ Kaggle Notebook `https://www.kaggle.com/code/mikuchann/notebook0baf03cf0d/edit` (`nproc=4`, `environment="kaggle"` trong toàn bộ 12 file `*-metadata.json`).
> Toàn bộ 12/12 lượt giữ vững invariant: `{'over_capacity': 0, 'accepted_overlap': 0, 'active_in_cancelled': 0, 'open_without_host': 0}`.

### 4.1. Profile `read` (10 / 50 / 100 users)

| Users | Giai đoạn | Đủ 60s | RPS | p50 (ms) | p95 (ms) | p99 (ms) | 5xx | BUSY | 429 | Invariant |
| ---: | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| 10 | Trước (`fe71760`) | True | 6.65 | 10 | 14 | 18 | 0 | 0 | 0 | OK (0) |
| 10 | Sau (`3c7d4b8`) | True | 6.61 | 9 | 12 | 17 | 0 | 0 | 0 | OK (0) |
| 50 | Trước (`fe71760`) | True | 33.09 | 11 | 25 | 39 | 0 | 0 | 0 | OK (0) |
| 50 | Sau (`3c7d4b8`) | True | 33.28 | 10 | **21** (-16%) | 36 | 0 | 0 | 0 | OK (0) |
| 100 | Trước (`fe71760`) | True | 65.68 | 17 | 69 | 110 | 0 | 0 | 0 | OK (0) |
| 100 | Sau (`3c7d4b8`) | True | 65.83 | **13** (-23.5%) | **50** (-27.5%) | **87** (-20.9%) | 0 | 0 | 0 | OK (0) |

### 4.2. Profile `lifecycle` vs `lifecycle-prelogin` (10 / 50 / 100 users)

| Users | Profile / Giai đoạn | Pha login (s) | Lỗi login | Đủ 60s | RPS (ghi) | p50 (ms) | p95 (ms) | p99 (ms) | 5xx | BUSY | 409 | 429 | Invariant |
| ---: | :--- | ---: | ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| 10 | `lifecycle` — Trước | n/a | n/a | True | 28.56 | 28 | 140 | 380 | 0 | 0 | 0 | 0 | OK (0) |
| 10 | `lifecycle-prelogin` — Sau | 2.047 | 0 | True | **31.32** | **15** (-46.4%) | **35** (-75.0%) | **47** (-87.6%) | 0 | 0 | 0 | 0 | OK (0) |
| 50 | `lifecycle` — Trước | n/a | n/a | **False** | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | OK (0) |
| 50 | `lifecycle-prelogin` — Sau | 9.825 | 0 | **True** | **85.93** | 340 | 410 | 440 | 0 | 0 | 0 | 0 | OK (0) |
| 100 | `lifecycle` — Trước | n/a | n/a | **False** | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | OK (0) |
| 100 | `lifecycle-prelogin` — Sau | 19.691 | 0 | **True** | **80.93** | 1000 | 1400 | 1500 | 0 | 0 | 0 | 0 | OK (0) |

**Nhận xét chính:**
- **Tách `AUTH_RATE_LIMIT_PER_MINUTE=0` (`KTPM-135`):** Toàn bộ 6/6 lượt `read` và `lifecycle-prelogin` (10 / 50 / 100 users) đều có `login_errors: {}`, `errors: {}`, **0 lỗi `429`**, `0` lỗi `5xx`/`BUSY`.
- **Cải thiện rõ nhất ở tải ghi:** Bản baseline `fe71760` **không hoàn tất được cửa sổ đo 60s** ở 50 và 100 users (`measurement_complete=False`). Sau khi tối ưu (`3c7d4b8`), hệ thống hoàn tất **100%** ở 50 users (`5,077` req, `85.93 RPS`) và 100 users (`4,781` req, `80.93 RPS`) với **0 lỗi**.
- **Độ trễ `lifecycle` 10 users:** p95 giảm từ **140 ms → 35 ms (-75.0%)**, p99 giảm từ **380 ms → 47 ms (-87.6%)**.
- **Độ trễ `read` 100 users:** p50 giảm từ **17 → 13 ms (-23.5%)**, p95 giảm từ **69 → 50 ms (-27.5%)**, p99 giảm từ **110 → 87 ms (-20.9%)**.

### 4.3. Benchmark Docker Compose + Nginx cục bộ *(tham chiếu từ PR #7, 100 request đồng thời)*

| Endpoint | Trước | Sau |
| :--- | :--- | :--- |
| `POST /sessions` | 87 lỗi `503` | **0 lỗi** (8 đợt) |
| `GET /sessions/{id}` | 40 lỗi `503` | **0 lỗi** (2 đợt) |

### 4.4. Benchmark `GET /sessions` (10.000 kèo) và `matching`

| Bài đo | Trước | Sau | Ghi chú |
| :--- | :--- | :--- | :--- |
| `GET /sessions` (10.000 kèo) | N/A | N/A | Chạy riêng theo script Nhóm C (`KTPM-118`, đã `Done`) |
| `matching` (`combinations` → DP) | N/A | N/A | Chờ Nhóm C chốt script (`KTPM-119`, đang `In Progress`) |

---

## 5. Lý do chọn mẫu và đánh đổi kỹ thuật

| Quyết định thiết kế | Lý do chọn | Đánh đổi |
| :--- | :--- | :--- |
| **SQLite WAL + QueuePool + xếp hàng ghi trong tiến trình** | Giảm lỗi `database is locked` / `503 DATABASE_BUSY`, giữ chi phí triển khai đơn giản (1 container API). | Chỉ tối ưu cho kiến trúc 1 worker / 1 node; nếu scale ngang nhiều replica cần chuyển sang PostgreSQL. |
| **Nginx đứng trước API + `FORWARDED_ALLOW_IPS`** | Chặn sớm request quá tần suất (`429`) và quá lớn (`413`) trước khi chạm Python/Argon2; giữ đúng IP client qua proxy header. | Người dùng dùng chung 1 IP (NAT ký túc xá / văn phòng) sẽ dùng chung hạn mức rate limit; phải cấu hình đúng `FORWARDED_ALLOW_IPS` khi triển khai thật. |
| **Tách `AUTH_RATE_LIMIT_PER_MINUTE=0` cho benchmark runner** | Cho phép đo năng lực thật ở 50/100 users từ 1 IP loopback mà không làm yếu cấu hình bảo mật mặc định (`20/phút`). | Gateway rate limit cần được đo bằng bài kiểm thử riêng thay vì trộn vào benchmark API. |
| **Profile `lifecycle-prelogin`** | Tách chi phí CPU nặng của Argon2 (pha đăng nhập) khỏi thông lượng/độ trễ của pha ghi nghiệp vụ. | Cần theo dõi song song cả `login_phase_seconds` và chỉ số pha ghi để đánh giá toàn diện. |
| **`Idempotency-Key` (TTL 24h)** | Tránh tạo trùng kèo khi client retry sau timeout hoặc mất mạng. | Tốn thêm bảng `idempotency_keys` và chi phí dọn key hết hạn. |
| **Quy hoạch động (DP) cho `find_group`** | Loại bỏ bùng nổ tổ hợp của `combinations` khi số ứng viên lớn. | Code phức tạp hơn brute-force nên bắt buộc giữ bộ kiểm tra oracle độc lập. |

---

## 6. Giới hạn hiện tại và hướng cải tiến tiếp

- **Triển khai CD qua SSH:** pipeline đã đồng bộ `compose.yaml`, `nginx/default.conf`, kiểm tra `nginx -t` và reload Nginx, nhưng chưa chạy trên host thật do repo chưa cấu hình secret deploy.
- **Tái xác nhận `pip-audit` định kỳ:** đã xử lý 12/12 cảnh báo hiện tại; khuyến nghị bật biến repo `STRICT_SECURITY_AUDIT=true` khi nhóm sẵn sàng chặn merge nếu phát sinh CVE mới.
- **Mở rộng quy mô:** khi cần chạy nhiều worker/container song song, cần chuyển DB sang PostgreSQL và đưa rate limit + idempotency sang kho dùng chung (Redis / Postgres).
