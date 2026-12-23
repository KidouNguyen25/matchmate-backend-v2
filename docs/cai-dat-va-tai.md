# Cài đặt, kiểm thử và kiểm thử tải

## Docker

Cần Docker, Docker Compose và Python 3 (chỉ để tạo file cấu hình). Tại thư mục gốc:

```bash
python3 -m scripts.init_env
docker compose build
docker compose run --rm api python -m scripts.seed
docker compose up -d
```

`init_env` tạo `.env` với JWT secret ngẫu nhiên và không ghi đè file có sẵn. Compose chạy một worker, lưu DB trong volume `matchmate_data`. Swagger ở http://localhost:8000/docs.

| Việc | Lệnh |
|---|---|
| Xem log | `docker compose logs -f api` |
| Build lại sau khi sửa code | `docker compose up --build -d` |
| Dừng, giữ dữ liệu | `docker compose down` |
| Dừng và xóa dữ liệu | `docker compose down -v` |

Seed tạo bảng và 10 sân mẫu, không reset DB. Với bảng đã có, seed chỉ thêm index còn thiếu, không đổi cột hay ràng buộc.

## Python

Cần Python 3.11 trở lên:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m scripts.init_env
python -m scripts.seed
python -m uvicorn app.main:app --reload --no-access-log
```

| Biến môi trường | Mặc định | Ý nghĩa |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./app.db` | Đường dẫn DB. Seed và app phải dùng cùng giá trị, đặt qua biến môi trường |
| `JWT_SECRET_KEY` | không có | Bắt buộc, ít nhất 32 byte |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | 60 | Thời hạn token |
| `SQLITE_BUSY_TIMEOUT_MS` | 5000 | Thời gian chờ khóa ghi |
| `DB_POOL_SIZE` | 10 | Số connection giữ sẵn trong pool |
| `DB_MAX_OVERFLOW` | 20 | Số connection mở thêm tối đa khi vượt `DB_POOL_SIZE` |
| `DB_POOL_TIMEOUT` | 10 | Thời gian tối đa (giây) chờ lấy connection từ pool |
| `AUTH_RATE_LIMIT_PER_MINUTE` | 20 | Số lượt đăng nhập, và riêng số lượt đăng ký, mỗi phút của một IP. `0` là tắt |
| `AUTH_MAX_CONCURRENT` | 4 | Số lượt đăng nhập, đăng ký xử lý cùng lúc |
| `AUTH_MAX_WAITING` | 32 | Số lượt được xếp hàng; vượt quá trả `503 AUTH_OVERLOADED` |
| `AUTH_QUEUE_TIMEOUT_SECONDS` | 2 | Thời gian xếp hàng tối đa (giây) |
| `CORS_ALLOWED_ORIGINS` | Rỗng (tắt CORS) | Danh sách origin HTTP(S) chính xác, phân cách bằng dấu phẩy |

### Kết nối frontend qua trình duyệt

Đặt `CORS_ALLOWED_ORIGINS` trong `.env` hoặc biến môi trường của tiến trình, ví dụ `http://localhost:5173` cho frontend local; chỉ dùng ví dụ này nếu frontend thực sự chạy ở origin đó. Docker Compose chuyển biến này vào container. Khi triển khai, thay bằng origin HTTPS chính thức do nhóm frontend xác nhận. Không dùng `*`, URL có path/query/fragment hoặc dấu `/` cuối. Khởi động lại API sau khi đổi cấu hình.

Frontend gửi `Authorization: Bearer <token>`, `Content-Type: application/json` và có thể gửi `Idempotency-Key`; CORS cho phép GET/POST/DELETE và các header trên, không bật cookie credentials. Các header `X-Request-ID`, `Retry-After`, `WWW-Authenticate` được expose cho browser. CORS không thay thế kiểm tra JWT/ownership. Không cấu hình origin đồng nghĩa không cấp quyền đọc API từ trình duyệt cross-origin.

## Demo

```bash
python -m scripts.demo --step
```

Script tự mở server với DB tạm rồi đi qua 9 bước: đăng ký, đăng nhập hai tài khoản, tạo kèo, xin tham gia, duyệt, rút lượt, hủy kèo. Nhấn Enter để sang bước tiếp theo, bỏ `--step` để chạy một mạch. Hai bước nhập lịch sai (422) và xin vào kèo đã đầy (409) là cố ý.

## Kiểm thử

```bash
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
```

CI chạy ba lệnh này trên Python 3.11, đã cài cả `requirements-load.txt` nên test tải cũng chạy. Một job riêng build Docker image, seed và chạy thử API bằng Compose. Thư mục `tests/` chia theo module: `auth/`, `discovery/`, `sessions/` (gồm test hai yêu cầu chạy đồng thời), `foundation/` (DB, UnitOfWork, thời gian, xử lý lỗi), `integration/`, `load/`, và `test_architecture.py`. Muốn chạy test tải ở máy mình, cài thêm `requirements-load.txt`.

## Kiểm thử tải trên Kaggle CPU

Kết quả so sánh Pha 1 và Pha 2 nằm ở [báo cáo Pha 2](bao-cao-pha-2.md). Dữ liệu thô của lần đo Pha 1 đầu tiên nằm ở [commit `5b9be9f`](https://github.com/datdooo/matchmate-backend/tree/5b9be9fb939de41965eb1f6b290be2b60ea4d28c/docs/load/kaggle-2026-10-29).

Chạy lại (cần Internet):

```bash
python -m pip install -r requirements-load.txt
bash scripts/run_kaggle_load_test.sh --profile read
bash scripts/run_kaggle_load_test.sh --profile lifecycle-prelogin
```

`lifecycle-prelogin` đăng nhập sẵn trước khi đo tải ghi. `lifecycle` để người dùng ảo tự đăng nhập, nên ở 100 người có thể dừng vì đăng nhập quá tải. `full` chạy `read` và `lifecycle`.

Kết quả từng lượt được ghi vào `artifacts/` (Git bỏ qua).
