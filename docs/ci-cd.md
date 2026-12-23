# Quy trình CI/CD — MatchMate Backend

Tài liệu mô tả luồng Continuous Integration (CI) và Continuous Delivery/Deployment (CD) trên GitHub Actions cho `matchmate-backend-v2`.

## Tổng quan kiến trúc pipeline

```mermaid
flowchart LR
    PR["Push / Pull Request"] --> CI1["CI: Lint, Format, Pytest + Coverage"]
    PR --> CI2["CI: pip-audit Security Scan"]
    CI1 --> CI3["CI: Docker Build + Trivy + Compose Smoke Test"]
    MAIN["Push main / Tag v*.*.* / Manual"] --> CD1["CD: Verify (Ruff + Pytest)"]
    CD1 --> CD2["CD: Build & Push Image -> GHCR"]
    CD2 --> CD3["CD: GitHub Release (khi gắn tag v*.*.*)"]
    CD2 --> CD4["CD: Deploy (Webhook hoặc SSH)"]
```

## 1. Continuous Integration (`.github/workflows/ci.yml`)

Kích hoạt tự động khi:
- `push` vào `main`, `feature/**`, `fix/**`, `ci/**`
- `pull_request` vào `main`
- Chạy thủ công qua `workflow_dispatch`

Gồm 3 job chính:

| Job | Nhiệm vụ | Kết quả đầu ra |
|---|---|---|
| `lint-and-test` | Chạy `ruff check`, `ruff format --check`, `pytest` kèm `--cov=app` (ngưỡng tối thiểu 80%) | Bảng tóm tắt + coverage trên GitHub Actions Summary, artifact `backend-test-reports` (`coverage.xml`, `junit.xml`) |
| `security-audit` | Quét lỗ hổng phụ thuộc Python bằng `pip-audit` trên `requirements.txt` | Bảng advisory trên Summary + artifact `backend-pip-audit-report` |
| `docker-smoke-and-scan` | Build Docker image với Buildx cache, quét container bằng Trivy (`CRITICAL`, `HIGH`), chạy `scripts.seed` và kiểm thử luồng HTTP thật qua Compose (`/health`, `/openapi.json`, `/venues`, `/auth/register`, `/auth/login`, `POST/GET/DELETE /sessions`) | Báo cáo Trivy (`backend-trivy-report`) + kiểm chứng container hoạt động |

### Chế độ chặn bảo mật nghiêm ngặt

Mặc định `pip-audit` và Trivy xuất báo cáo + cảnh báo (`::warning::`) để không làm nghẽn PR trong khi `constraints.txt` còn giữ phiên bản cố định. Khi nhóm muốn bật chế độ chặn cứng (fail CI nếu còn lỗ hổng), cấu hình Repository Variable:

- `STRICT_SECURITY_AUDIT` = `true`

## 2. Continuous Delivery & Deployment (`.github/workflows/cd.yml`)

Kích hoạt khi:
- `push` lên `main` (đóng gói và đẩy image tag `main`, `sha-<commit>`, `latest`)
- `push` tag dạng `v*.*.*` (ví dụ `v1.0.0` — đẩy image semver + tự động tạo **GitHub Release**)
- `workflow_dispatch` (chọn môi trường `production` hoặc `staging`)

### Đẩy Docker Image lên GHCR

Workflow sử dụng sẵn `GITHUB_TOKEN` (quyền `packages: write`), không cần tạo tài khoản registry ngoài. Image được xuất bản tại:

```text
ghcr.io/<owner>/matchmate-backend-v2:latest
ghcr.io/<owner>/matchmate-backend-v2:v1.0.0
```

Chạy lại bằng image đã xuất bản:

```bash
python3 -m scripts.init_env
BACKEND_IMAGE=ghcr.io/kidounguyen25/matchmate-backend-v2:latest docker compose pull api
BACKEND_IMAGE=ghcr.io/kidounguyen25/matchmate-backend-v2:latest docker compose run --rm api python -m scripts.seed
BACKEND_IMAGE=ghcr.io/kidounguyen25/matchmate-backend-v2:latest docker compose up -d --no-build
```

### Phát hành phiên bản (Release)

```bash
git tag -a v1.0.0 -m "Release v1.0.0"
git push origin v1.0.0
```

CD sẽ tự chạy kiểm thử, build & push image `v1.0.0`, gắn digest bất biến và tạo GitHub Release kèm ghi chú thay đổi tự động.

### Kích hoạt Deploy tự động (tùy chọn)

Nếu chưa khai báo secret triển khai, job `deploy` sẽ ghi nhận hoàn tất Continuous Delivery lên GHCR và kết thúc xanh. Để bật tự động deploy, cấu hình một trong hai phương án trong **GitHub Settings → Environments (`production` / `staging`)**:

1. **Qua Deploy Webhook** (Render, Railway, Coolify, Portainer...):
   - Secret `DEPLOY_WEBHOOK_URL`: URL webhook nhận `POST`
   - Secret `DEPLOY_WEBHOOK_TOKEN` (tùy chọn): Bearer token
2. **Qua SSH + Docker Compose** (VPS/Server):
   - Secret `DEPLOY_SSH_HOST`: địa chỉ IP hoặc tên miền server
   - Secret `DEPLOY_SSH_USER`: tài khoản SSH
   - Secret `DEPLOY_SSH_KEY`: private key SSH
   - Secret `DEPLOY_SSH_PORT` (tùy chọn, mặc định `22`)
   - Secret `DEPLOY_SSH_KNOWN_HOSTS` (khuyến nghị cho production)
   - Variable `DEPLOY_APP_DIR` (tùy chọn, mặc định `~/matchmate-backend`)
   - Nếu đặt thêm proxy HTTPS (ví dụ Caddy) trên cùng máy: giữ `API_BIND_HOST=127.0.0.1` và để proxy gửi `X-Forwarded-For`, `X-Forwarded-Proto`. Nginx tin hai header này từ mạng Docker `172.16.0.0/12` để giới hạn tần suất theo đúng IP client
3. **Kiểm tra sau deploy (tùy chọn)**:
   - Variable `DEPLOY_HEALTHCHECK_URL`: ví dụ `https://api.example.com/health`

## 3. Tự động cập nhật phụ thuộc (`.github/dependabot.yml`)

Dependabot tự kiểm tra và tạo PR cập nhật hàng tuần vào thứ Hai cho `pip`, `Dockerfile`, và `github-actions`.

## 4. Kiểm tra cục bộ trước khi đẩy code

```bash
python -m ruff check .
python -m ruff format --check .
python -m pytest -q --cov=app --cov-report=term-missing
python -m pip_audit -r requirements.txt --desc off
```
