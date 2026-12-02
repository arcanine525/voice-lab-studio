# Ghi chú Lưu trữ (Storage Notes) — Voice Lab Studio

> Tài liệu tổng hợp các phương án lưu trữ, tối ưu dung lượng và so sánh các dịch vụ Object Storage (Cloudflare R2 và các lựa chọn thay thế) cho hệ thống **Voice Lab Studio** (cập nhật 2026-12-02).

---

## 1. Phân loại 4 nhóm dữ liệu trong hệ thống

Không nên áp dụng chung một chính sách lưu trữ cho toàn bộ dữ liệu vì 4 nhóm có đặc thù hoàn toàn khác nhau:

| Nhóm dữ liệu | Vị trí hiện tại | Tốc độ tăng dung lượng | Độ quan trọng & Bảo mật | Chính sách khuyến nghị |
|---|---|---|---|---|
| **1. Metadata DB** (`users`, `api_keys`, `voices`, `generations`, `jobs`, `audit_logs`) | `studio_data/studio.db` (SQLite WAL) | Rất nhỏ (vài MB – vài chục MB) | **Rất cao** (mất là mất tài khoản, API key, phân quyền, nhật ký) | **Backup bắt buộc** (Litestream liên tục hoặc `sqlite3 .backup` hàng ngày) |
| **2. Clip mẫu giọng clone** (3–8 giây) | `studio_data/voices/` | Nhỏ–vừa (100 giọng ≈ 100–300 MB) | **Rất cao + Nhạy cảm** (giọng nói người thật; mất sẽ không re-enroll được khi worker restart) | **Private bucket + Mã hoá (SSE) + Versioning**, không đưa vào rule tự xoá |
| **3. Audio đầu ra** (History, Batch `.zip`, MCP) | `studio_data/outputs/`, `outputs/mcp/` | **Phình rất nhanh** — WAV 48 kHz ≈ **5.76 MB/phút** (~345 MB/giờ) | Trung bình–Thấp (có thể tạo lại từ `input_text` + giọng đã lưu) | Nén FLAC/Opus + **Lifecycle TTL tự xoá sau 30 ngày** (giữ lại `audit_logs`) |
| **4. Model AI cache** (ONNX + HF) | `tts_models`, `tts_hf_cache` | Cố định (~2–3 GB) | Thấp (tải lại được từ Hugging Face) | **Không cần backup**, giữ trên ổ local NVMe/EBS nhanh |

---

## 2. 3 kiến trúc lưu trữ theo quy mô

### Tầng 1 — Local Volume + Backup tự động ra R2 / B2 / S3 *(Khuyến nghị cho 1 server, < 50 user)*
- Giữ nguyên **SQLite WAL** + ổ đĩa local NVMe/EBS (độ trễ ~0.1 ms, đơn giản nhất).
- **Backup DB:** dùng **Litestream** (replicate SQLite gần như realtime lên R2/S3, RPO ~1 giây) hoặc cron `sqlite3 .backup` hàng ngày.
- **Backup giọng clone:** dùng `rclone sync` (bật mã hoá) đẩy `studio_data/voices/` lên bucket private.
- **Dọn đĩa:** cron tự xoá `outputs/` quá 30 ngày và `outputs/mcp/` quá 24–72 giờ (giữ nguyên thống kê & `audit_logs`).
- **Chi phí:** ~$0–$2/tháng.

### Tầng 2 — Hybrid: Object Storage (S3-compatible) cho Audio + SQLite/Postgres *(Khuyến nghị khi History lớn hoặc container ephemeral)*
- Thêm lớp trừu tượng `StorageBackend` (`local` | `s3`) trong `studio-backend`:
  - `voices/` → **Private bucket** (bật encryption + versioning; tải về cache tạm khi cần re-enroll lên `tts-worker`).
  - `outputs/` → **Private bucket** bật sẵn **Lifecycle Rule tự xoá sau 30–90 ngày**; trình duyệt nghe/tải qua **Presigned URL ngắn hạn (15 phút)** để giảm băng thông đi qua `studio-backend`.
- **Database:** giữ SQLite + Litestream nếu chạy 1 container `studio-backend`, hoặc dùng PostgreSQL nếu tách DB.

### Tầng 3 — Full HA / Multi-Replica (AWS RDS + Private S3 KMS + Redis Queue)
- Chỉ cần khi chạy `>= 2` replica `studio-backend` (zero-downtime deploy trên ECS/EKS) + nhiều GPU `tts-worker`:
  1. SQLite → **PostgreSQL (RDS)**.
  2. Local disk → **Private S3 (SSE-KMS)** cho `voices/` & `outputs/`.
  3. In-process thread (`src/voice_lab/studio/jobs.py`) → **Redis + ARQ/Celery** hoặc **SQS** để Batch/SRT job không bị ngắt khi redeploy.

---

## 3. Chi tiết Cloudflare R2 (Giá & Free Tier)

### Gói Free Tier (vĩnh viễn hàng tháng — chỉ áp dụng cho lớp Standard)

| Hạng mục | Miễn phí / tháng | Ghi chú |
|---|---|---|
| **Storage (Standard)** | **10 GB-month** | Không áp dụng cho Infrequent Access |
| **Class A Operations** *(ghi / upload / list)* | **1.000.000 lượt** | `PutObject`, `ListObjects`, `CopyObject`, multipart |
| **Class B Operations** *(đọc / tải / nghe)* | **10.000.000 lượt** | `GetObject`, `HeadObject` |
| **Delete Operations** *(xoá / Lifecycle)* | **Miễn phí không giới hạn** | Không tính vào Class A hay B |
| **Egress (băng thông tải ra)** | **$0 (Miễn phí hoàn toàn)** | Lợi thế lớn nhất so với AWS S3 (~$0.09/GB) |

> **Lưu ý:** Cloudflare yêu cầu **gắn thẻ thanh toán (Visa/Mastercard)** để kích hoạt R2 (vượt free tier sẽ tự tính phí phần vượt thay vì chặn cứng). Dùng trong hạn mức trên thì hoá đơn là **$0/tháng**.

### Giá vượt Free Tier

| Lớp lưu trữ | Lưu trữ | Class A (Ghi/List) | Class B (Đọc/Nghe) | Egress & Retrieval |
|---|---|---|---|---|
| **Standard** *(khuyến nghị)* | **$0.015 / GB-tháng** | $4.50 / 1M lượt | $0.36 / 1M lượt | **$0** |
| **Infrequent Access** *(tối thiểu 30 ngày, không có Free Tier)* | $0.01 / GB-tháng | $9.00 / 1M lượt | $0.90 / 1M lượt | $0.01/GB retrieval · $0 egress |

### Quy đổi thực tế cho Voice Lab Studio
- **10 GB Free Tier chứa được:**
  - Clip mẫu giọng clone (`voices/`, ~0.5 MB/clip) + backup DB: ~**1.000 giọng** chỉ tốn ~0.5 GB.
  - History **WAV 48 kHz** (~5.76 MB/phút): **~29 giờ audio**.
  - History **FLAC 48 kHz lossless** (~2.8 MB/phút): **~60 giờ audio**.
  - History **MP3/Opus 128–192 kbps** (~1 MB/phút): **~170 giờ audio**.
- **Ví dụ lưu 100 GB (vượt 90 GB):** `90 × $0.015` = **$1.35/tháng** (~35.000 đ/tháng), băng thông tải nghe lại **$0**.

---

## 4. So sánh các dịch vụ lưu trữ khác thay thế R2

Hầu hết đều tương thích **chuẩn API S3**, nên chỉ cần viết 1 adapter S3 duy nhất là có thể chuyển đổi nhà cung cấp qua biến `.env` mà không bị vendor lock-in.

### A. Nhóm Cloud có gói Free Tier vĩnh viễn

| Dịch vụ | Free Tier / tháng | Giá lưu trữ vượt mức | Phí Egress | Đánh giá cho Voice Lab Studio |
|---|---|---|---|---|
| **Cloudflare R2** | **10 GB** · 1M ghi · 10M đọc | $0.015 / GB | **$0** | Tốt nhất cho audio nghe lại nhiều |
| **Backblaze B2** | **10 GB** · API cơ bản miễn phí | **$0.00695 / GB** (~$6.95/TB) | Free tới **3× dung lượng lưu** (vượt: $0.01/GB); **$0** qua CDN đối tác (Cloudflare/Bunny) | Rẻ hơn R2 > 2 lần khi lưu lớn (hàng trăm GB – TB); cực hợp cho backup + media |
| **Tigris** | ~5–10 GB (dev tier, không cần thẻ lúc đầu) | ~$0.015–$0.02 / GB | **$0** | Multi-region tự động, tương thích S3 |
| **Oracle Cloud (OCI)** | **20 GB Always Free** | ~$0.0255 / GB | **10 TB/tháng miễn phí** | Free tier lớn nhất, có region Singapore gần VN; đăng ký tài khoản Oracle hơi khó |
| **Supabase Storage** | **1 GB** · 5 GB egress | Pro $25/tháng (100 GB) | $0.09 / GB vượt mức | Free quá nhỏ (~3 giờ WAV) và bị pause sau 7 ngày idle; chỉ hợp nếu đã dùng Supabase |

### B. Nhóm Cloud trả phí phẳng / Enterprise

| Dịch vụ | Gói khởi điểm | Giá lưu trữ | Phí Egress | Ghi chú |
|---|---|---|---|---|
| **DigitalOcean Spaces** | **$5/tháng** (250 GiB + 1 TiB egress + CDN) | $0.02 / GiB | $0.01 / GiB sau 1 TiB | Có region **Singapore (SGP1)** latency thấp từ VN |
| **Hetzner Object Storage** | **€6.49/tháng** (1 TB + 1 TB egress) | ~€8.86 / TB | ~€1.20 / TB (nội bộ free) | Rất rẻ theo gói 1 TB nếu VPS đặt tại Hetzner |
| **Wasabi** | ~$7.99/tháng (tối thiểu 1 TB) | $7.99 / TB | **$0** (fair-use) | ⚠️ Tính phí lưu tối thiểu **90 ngày** — **không hợp** cho History xoá ngắn hạn (7–30 ngày) |
| **AWS S3 / GCS** | Trả theo thực dùng | ~$0.023 / GB (S3 Standard) | **~$0.09 / GB** | Chuẩn doanh nghiệp (IAM, SSE-KMS); tốn egress nếu tải WAV nhiều |
| **S3 Việt Nam** *(VNG vStorage, Viettel Cloud, Bizfly)* | Trả theo thực dùng (~500–800 đ/GB) | Rất thấp, thanh toán VND | Phí băng thông thấp | Độ trễ cực thấp tại VN, dễ xuất hoá đơn doanh nghiệp |

### C. Nhóm Tự host (Self-hosted S3-compatible — chạy bằng Docker)
- **MinIO:** phổ biến nhất, giao diện quản trị đầy đủ, chuẩn S3 100%.
- **Garage:** viết bằng Rust, rất nhẹ (tốn ít RAM), cực hợp VPS đơn hoặc cụm nhỏ.
- **SeaweedFS:** mạnh cho lượng file nhỏ/vừa lớn.
- *Lưu ý:* Tự host thì cần tự chịu trách nhiệm backup ổ đĩa vật lý.

---

## 5. Gợi ý tối ưu dung lượng & thiết kế mở rộng

1. **Nén định dạng lưu History (giảm 50–80% dung lượng):**
   - **FLAC 48 kHz** (lossless 100%, `soundfile` ghi sẵn không cần `ffmpeg`): giảm ~45–55% dung lượng so với WAV.
   - **Opus / MP3 128–192 kbps**: giảm ~80% dung lượng cho phát lại trên web.
2. **Thiết kế `StorageBackend` chuẩn S3 (không phụ thuộc 1 hãng):**
   - Dùng bộ biến môi trường chung: `STUDIO_STORAGE_BACKEND=local|s3`, `STUDIO_S3_ENDPOINT`, `STUDIO_S3_BUCKET`, `STUDIO_S3_REGION`, `STUDIO_S3_ACCESS_KEY`, `STUDIO_S3_SECRET_KEY`, `STUDIO_OUTPUT_RETENTION_DAYS=30`.
   - Khi cần đổi giữa **Cloudflare R2 ↔ Backblaze B2 ↔ AWS S3 ↔ DigitalOcean Spaces ↔ MinIO**, chỉ đổi cấu hình `.env`.
3. **Khuyến nghị chọn nhanh:**
   - **Bắt đầu $0 / team nhỏ:** **Cloudflare R2** (10 GB free, $0 egress) hoặc **Backblaze B2** (10 GB free, lưu vượt mức rẻ nhất ~$0.007/GB).
   - **Lưu nhiều + gần VN:** **DigitalOcean Spaces (Singapore)** ($5/tháng cho 250 GiB) hoặc **R2 / B2**.
   - **Hệ sinh thái AWS sẵn có:** **AWS S3** (bật SSE-KMS cho `voices/`, Lifecycle 30 ngày cho `outputs/`, nén FLAC/Opus để giảm phí egress).
