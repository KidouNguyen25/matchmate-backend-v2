# MatchMate Backend

Muốn chơi cầu lông phải có sân, hợp giờ và đủ người hợp trình độ. MatchMate là REST API giúp người chơi giải bài toán đó:

- **Đã có kèo phù hợp:** tìm kèo theo quận, giờ, trình độ và mức phí, xin tham gia rồi chờ host duyệt.
- **Chưa có kèo phù hợp:** tự tạo kèo, hoặc gửi nhu cầu để nhận gợi ý nhóm 2 hoặc 4 người.

Phần khó là khi nhiều người thao tác cùng lúc: kèo không được nhận quá số chỗ, và một người không được giữ hai lịch trùng giờ. Hệ thống kiểm tra và ghi trong cùng một transaction để giữ đúng hai điều này.

Đây là Pha 2 của bài tập lớn INT3105 — Kiến trúc phần mềm (UET).

## Mục lục

- [Tính năng](#tính-năng)
- [Công nghệ](#công-nghệ)
- [Chạy nhanh](#chạy-nhanh)
- [API](#api)
- [Kiến trúc](#kiến-trúc)
- [Cấu hình](#cấu-hình)
- [Kiểm thử](#kiểm-thử)
- [Hiệu năng](#hiệu-năng)
- [CI/CD](#cicd)
- [Tài liệu](#tài-liệu)

## Tính năng

- **Tìm sân, tìm kèo** theo quận, sân, thời gian, trình độ, giới tính và mức phí.
- **Quản lý kèo:** tạo, hủy, xin tham gia, duyệt hoặc từ chối, rút lượt. Chặn vượt sức chứa và trùng lịch.
- **Gợi ý ghép nhóm** cho người chưa chọn được kèo. Chỉ gợi ý, không tự tạo kèo hay giữ chỗ.
- **Tài khoản:** đăng ký, đăng nhập bằng JWT, mật khẩu băm Argon2.
- **Chống lỗi và quá tải:** gửi lại `POST /sessions` với cùng `Idempotency-Key` không tạo kèo trùng, giới hạn tần suất theo IP và kích thước body, mọi lỗi trả về cùng một cấu trúc JSON.

## Công nghệ

Python 3.11+, FastAPI, Pydantic, SQLAlchemy 2, SQLite (WAL), Nginx, Docker Compose, GitHub Actions.

## Chạy nhanh

Cần Docker, Docker Compose và Python 3 (chỉ để tạo file cấu hình):

```bash
python3 -m scripts.init_env                          # tạo .env với JWT secret ngẫu nhiên
docker compose build
docker compose run --rm api python -m scripts.seed   # tạo bảng và 10 sân mẫu
docker compose up -d
```

Mở http://localhost:8000/docs để thử API bằng Swagger. Dừng bằng `docker compose down`, dữ liệu vẫn được giữ.

Cách chạy không dùng Docker nằm ở [docs/cai-dat-va-tai.md](docs/cai-dat-va-tai.md#python).

## API

| Endpoint | Chức năng | Quyền |
|---|---|---|
| `POST /auth/register` | Đăng ký | Công khai |
| `POST /auth/login` | Đăng nhập, nhận JWT | Công khai |
| `GET /venues` | Tìm sân | Công khai |
| `GET /sessions` | Tìm kèo (`host_me=true` cần JWT) | Công khai |
| `POST /sessions` | Tạo kèo | JWT |
| `GET /sessions/{session_id}` | Xem chi tiết kèo | JWT |
| `DELETE /sessions/{session_id}` | Hủy kèo | Host |
| `POST /participations` | Xin tham gia | JWT |
| `POST /participations/{participation_id}/decision` | Duyệt hoặc từ chối | Host |
| `DELETE /participations/{participation_id}` | Rút lượt của mình | Chủ lượt |
| `POST /matching/requests` | Gợi ý ghép nhóm | JWT |
| `GET /health`, `GET /health/live` | Kiểm tra tiến trình còn chạy | Công khai |
| `GET /health/ready` | Kiểm tra DB sẵn sàng | Công khai |

Quy tắc nghiệp vụ và mã lỗi của từng endpoint nằm ở [docs/dac-ta.md](docs/dac-ta.md). Đặc tả OpenAPI nằm ở [docs/openapi.json](docs/openapi.json).

## Kiến trúc

```mermaid
flowchart LR
    Client --> Nginx["Nginx<br/>giới hạn tần suất và body"]
    Nginx --> Router["Router<br/>FastAPI, JWT middleware"]
    Router --> Service["Service<br/>nghiệp vụ"]
    Service --> Repository["Repository<br/>SQLAlchemy"]
    Repository --> DB[("SQLite WAL")]
```

```text
app/
├── api/        xử lý lỗi, CORS, giới hạn body
├── db/         model, session, UnitOfWork, idempotency
├── domain/     enum, entity, luật thời gian (Python thuần)
└── features/   auth, discovery (tìm kiếm, ghép nhóm), sessions (kèo, lượt tham gia)
docs/           tài liệu
nginx/          cấu hình reverse proxy
scripts/        seed, demo, benchmark, đo tải
tests/          test theo module, tích hợp, tải
```

Service, domain và contracts không import FastAPI, Pydantic hay SQLAlchemy. `tests/test_architecture.py` kiểm luật này. Chi tiết về transaction, dữ liệu và luật phụ thuộc nằm ở [docs/kien-truc.md](docs/kien-truc.md).

## Cấu hình

`scripts.init_env` tạo sẵn `.env` đủ để chạy. Biến bắt buộc duy nhất là `JWT_SECRET_KEY` (ít nhất 32 byte). Nếu gọi API từ trình duyệt ở origin khác, đặt thêm `CORS_ALLOWED_ORIGINS`. Danh sách đầy đủ nằm ở [docs/cai-dat-va-tai.md](docs/cai-dat-va-tai.md#python).

## Kiểm thử

Cài môi trường Python theo [hướng dẫn](docs/cai-dat-va-tai.md#python), sau đó:

```bash
python -m ruff check .
python -m ruff format --check .
python -m pytest -q --cov=app   # kiểm thử kèm báo cáo độ phủ
python -m scripts.demo --step   # demo toàn luồng bằng HTTP thật
```

## Hiệu năng

So sánh bản Pha 1 với bản hiện tại trên Kaggle CPU (4 vCPU, một worker), trung vị của ba lần đo:

| Phép đo | Pha 1 | Pha 2 |
|---|---:|---:|
| Tải ghi 10 người, p95 | 270 ms | 58 ms |
| Tải ghi 50 người | Không hoàn tất (`503`) | 69,6 request/giây, 0 lỗi |
| Tải ghi 100 người | Không hoàn tất (`503`) | 68,5 request/giây, 0 lỗi |
| `GET /sessions` với 10.000 kèo, p50 | 25,8 ms | 20,2 ms |
| Ghép nhóm với 200 ứng viên, ca xấu | 4,2 giây | 0,17 ms |

Tải ghi bão hòa ở khoảng 70 request/giây. Cách đo, số liệu từng lượt và hướng tối ưu tiếp nằm ở [báo cáo Pha 2](docs/bao-cao-pha-2.md).

## CI/CD

Mỗi lần push hoặc mở pull request, GitHub Actions chạy Ruff, pytest, `pip-audit`, Trivy và smoke test bằng Docker Compose. Push lên `main` phát hành image lên GHCR. Deploy là bước tùy chọn, chỉ chạy khi repository đã khai báo secret. Chi tiết nằm ở [docs/ci-cd.md](docs/ci-cd.md).

## Tài liệu

| Tài liệu | Nội dung |
|---|---|
| [docs/cai-dat-va-tai.md](docs/cai-dat-va-tai.md) | Cài đặt, biến môi trường, demo, kiểm thử và đo tải |
| [docs/dac-ta.md](docs/dac-ta.md) | Quy tắc nghiệp vụ và lỗi từng endpoint |
| [docs/kien-truc.md](docs/kien-truc.md) | Cấu trúc code, transaction, dữ liệu |
| [docs/ci-cd.md](docs/ci-cd.md) | CI, phát hành image và deploy |
| [docs/bao-cao-pha-2.md](docs/bao-cao-pha-2.md) | Báo cáo Pha 2: việc đã làm, số đo và biểu đồ trước, sau |
| [docs/openapi.json](docs/openapi.json) | Đặc tả OpenAPI |
