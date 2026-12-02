# Kiến trúc hệ thống — Voice Lab Studio

Tài liệu này mô tả chi tiết kiến trúc mức **component** và cách các phân hệ trong **Voice Lab Studio** kết nối, xác thực, xử lý âm thanh và lưu trữ dữ liệu trên toàn bộ hệ thống.

- **Sơ đồ triển khai Docker:** [architecture.svg](architecture.svg)
- **Sơ đồ component liên kết chi tiết:** [architecture-components.svg](architecture-components.svg)
- **Ghi chú chiến lược lưu trữ & mở rộng Cloud/R2:** [STORAGE.md](STORAGE.md)

---

## 1. Nguyên tắc thiết kế cốt lõi

1. **Tách biệt Control Plane và Inference Plane:**
   - `studio-backend` (FastAPI + SQLite) đảm nhận xác thực, phân quyền, kho giọng 3 tầng, quota, lịch sử, quản trị và hàng đợi job nền. Image của `studio-backend` và `voice-mcp` **không cài** `vieneu`, `onnxruntime`, `torch` hay `gradio`.
   - `tts-worker` chạy mô hình **VieNeu-TTS v3 Turbo** trong container/process riêng, cô lập hoàn toàn tải CPU/GPU để quá trình sinh giọng không bao giờ làm treo đăng nhập, lịch sử hay trang Admin.
2. **Tự phục hồi trạng thái Worker (Stateless Worker Recovery / Auto Re-enroll):**
   - Worker của SDK lưu embedding giọng clone trong RAM. `studio-backend` lưu bền vững file mẫu 3–8 giây trong `studio_data/voices/` với ID chống trùng (`vc-<hex>`). Nếu `tts-worker` restart và trả HTTP `400 unknown voice`, `VoiceSyncService` tự động đăng ký lại giọng rồi gọi lại tổng hợp mà người dùng không thấy lỗi.
3. **Một ranh giới xác thực & tracking thống nhất:**
   - Cả Web SPA (JWT HS256) và AI Agent qua MCP (`vlk_...` Personal API Key) đều đi qua `studio-backend`. Toàn bộ quyền truy cập giọng `Private`, quota ký tự/số giọng, Lịch sử (`source='web'|'mcp'`) và báo cáo Admin dùng chung một nguồn sự thật.
4. **Đầu ra WAV tìm tua chuẩn (Seekable PCM_16 WAV):**
   - Streaming WAV từ upstream worker ghi header độ dài `0xFFFFFFFF` khiến một số trình phát web không tua được. `studio-backend` luôn yêu cầu `response_format="pcm"` (raw s16le 48 kHz) rồi ghi lại thành file WAV PCM_16 có độ dài chính xác qua `soundfile`.
5. **Ports & Adapters cho lớp CLI/SDK:**
   - CLI (`voice-lab`) giữ nguyên giao diện `Synthesizer` Protocol (`ports.py` *(monorepo gốc)*), cho phép hoán đổi giữa chạy mô hình trực tiếp trong process (`vieneu_local.py`) hoặc gọi từ xa tới worker (`openai_http.py`).

---

## 2. Sơ đồ Kiến trúc Component liên kết

### 2.1. Sơ đồ tổng thể mức Component (SVG)

![Voice Lab Studio — Component Interaction Architecture](architecture-components.svg)

### 2.2. Biểu đồ phụ thuộc giữa các Component (Mermaid)

```mermaid
flowchart LR
    subgraph WEB["1. Frontend SPA & Edge (studio-web :3000)"]
        W_PAGES["Pages (Login, Studio, Voices, BatchSrt, History, ApiKeys, Admin)"]
        W_UI["UI & Audio (AppShell, VoicePicker, WaveformDock, MicRecorder, wav.ts)"]
        W_CTX["Contexts (AuthContext, PlayerContext, ThemeContext)"]
        W_API["Typed API Client (lib/api.ts)"]
        W_NGX["Nginx Reverse Proxy (web/nginx.conf)"]

        W_PAGES --> W_CTX
        W_UI --> W_API
        W_CTX --> W_API
        W_API --> W_NGX
    end

    subgraph MCP["2. MCP Server (voice-mcp :8090)"]
        M_CLIENTS["AI Agents (Antigravity, HyperFrames, Claude Code, Cursor)"]
        M_TRANS["Transports & _MCPAuthMiddleware (HTTP /mcp · Stdio)"]
        M_TOOLS["MCPServer Tools (6 tools)"]
        M_ADAPT["StudioMCPAdapter (Bearer vlk_ + X-Studio-Source: mcp)"]
        M_EXP["Export ffmpeg MP3 / Scene Merge / DirectWorkerMCPAdapter"]

        M_CLIENTS --> M_TRANS
        M_TRANS --> M_TOOLS
        M_TOOLS --> M_ADAPT
        M_TOOLS --> M_EXP
    end

    subgraph CLI["3. CLI & Ports/Adapters (Local)"]
        C_SVC["CLI & TTSService (cli.py · service.py)"]
        C_PORT["Synthesizer Protocol (ports.py)"]
        C_LOC["Local Adapter (vieneu_local.py · voices.py)"]
        C_REM["Remote Adapter (openai_http.py)"]

        C_SVC --> C_PORT
        C_PORT --> C_LOC
        C_PORT --> C_REM
    end

    subgraph STUDIO["4. Studio Control Plane (studio-backend :8080)"]
        S_AUTH["FastAPI App, Dual Auth & RBAC (app.py · deps.py · security.py)"]
        S_R_AUTH["routes/auth.py & api_keys.py"]
        S_R_VOICE["routes/voices.py"]
        S_R_TTS["routes/tts.py"]
        S_R_JOBS["routes/jobs.py"]
        S_R_HIST["routes/history.py"]
        S_R_ADMIN["routes/admin.py"]

        S_JM["JobManager + SRT Assembler (jobs.py · srt.py)"]
        S_VSYNC["VoiceSyncService (worker_client.py)"]
        S_AUDIO["Audio Utils (audio_utils.py)"]
        S_WCLI["HTTPWorkerClient (429 retry · worker_client.py)"]
        S_DB["StudioDB Persistence (db.py · SQLite WAL + RLock)"]

        S_AUTH --> S_R_AUTH
        S_AUTH --> S_R_VOICE
        S_AUTH --> S_R_TTS
        S_AUTH --> S_R_JOBS
        S_AUTH --> S_R_HIST
        S_AUTH --> S_R_ADMIN

        S_R_JOBS --> S_JM
        S_R_TTS --> S_VSYNC
        S_R_VOICE --> S_VSYNC
        S_R_ADMIN --> S_VSYNC

        S_JM --> S_VSYNC
        S_JM --> S_AUDIO
        S_VSYNC --> S_WCLI

        S_R_AUTH --> S_DB
        S_R_HIST --> S_DB
        S_R_ADMIN --> S_DB
        S_JM --> S_DB
        S_VSYNC --> S_DB
        S_AUDIO --> S_DB
    end

    subgraph WORKER["5. TTS Inference Plane (tts-worker :8000)"]
        T_BOOT["Bootstrap & ONNX Copy Fix (launch.py · hf_local.py)"]
        T_API["OpenAI Speech API (apps.openai_speech)"]
        T_GATE["BoundedSemaphore Admission Gate & soxr Resampler"]
        T_ENG["VieNeu-TTS v3 Turbo (sea-g2p · Denoiser · Encoder · MOSS 48 kHz)"]

        T_BOOT --> T_API
        T_API --> T_GATE
        T_GATE --> T_ENG
    end

    subgraph STORE["6. Persistent Storage & Volumes"]
        D_STUDIO["studio_data (/data/studio: studio.db, voices/, outputs/)"]
        D_MCP["./outputs/mcp (/data/mcp_outputs: wav/mp3, voice_manifest.json)"]
        D_MODELS["tts_models & tts_hf_cache (/data/models, /data/huggingface)"]
    end

    W_NGX -->|"/api/* + JWT"| S_AUTH
    M_ADAPT -->|"/api/* + Bearer vlk_"| S_AUTH
    S_WCLI -->|"/v1/* PCM + Worker Key"| T_API
    C_REM -->|"/v1/audio/speech"| T_API
    M_EXP -.->|"Fallback direct mode"| T_API

    S_DB -.->|"SQLite WAL + Files"| D_STUDIO
    M_EXP -.->|"Host Bind Mount"| D_MCP
    T_ENG -.->|"ONNX Graphs & Weights"| D_MODELS
```

---

## 3. Chi tiết từng Phân hệ & Trách nhiệm Component

### 3.1. Phân hệ 1 — Frontend SPA & Edge (`studio-web`)

Đóng gói bằng multi-stage build ([web/Dockerfile](../web/Dockerfile)): Node build Vite bundle tĩnh (`dist/`), sau đó phục vụ qua Nginx 1.27 ([web/nginx.conf](../web/nginx.conf)).

| Component | Tệp nguồn | Trách nhiệm & Kết nối |
| --- | --- | --- |
| **Pages** | [web/src/pages/](../web/src/pages/) (`LoginPage`, `StudioPage`, `VoicesPage`, `BatchSrtPage`, `HistoryPage`, `ApiKeysPage`, `AdminPage`) | Các màn hình chức năng chính: đăng nhập/đăng ký chờ duyệt, soạn kịch bản & tạo giọng, quản lý kho giọng 3 tầng, chạy Batch/SRT theo tiến độ, xem lịch sử (`web`/`mcp`), tự tạo API key cá nhân và trang quản trị Admin. |
| **UI & Audio Modules** | [AppShell.tsx](../web/src/components/AppShell.tsx), [VoicePicker.tsx](../web/src/components/VoicePicker.tsx), [WaveformDock.tsx](../web/src/components/WaveformDock.tsx), [MicRecorder.tsx](../web/src/components/MicRecorder.tsx), [wav.ts](../web/src/lib/wav.ts) | Layout điều hướng + đổi Dark/Light theme; bộ chọn giọng lọc theo vùng miền/giới tính/tầng; thanh phát sóng âm Canvas có tua & tốc độ `0.75x–1.5x`; trình ghi âm micro trình duyệt tự mã hoá WAV PCM 16-bit lossless client-side. |
| **Contexts** | [AuthContext.tsx](../web/src/context/AuthContext.tsx), [PlayerContext.tsx](../web/src/context/PlayerContext.tsx), [ThemeContext.tsx](../web/src/context/ThemeContext.tsx) | Giữ phiên JWT, hồ sơ user hiện tại, trạng thái bản ghi đang phát trên thanh Waveform Dock và chuyển kịch bản từ Lịch sử về Studio. |
| **Typed API Client** | [api.ts](../web/src/lib/api.ts), [types.ts](../web/src/lib/types.ts) | Gửi HTTP request kèm `Authorization: Bearer <jwt>`, tải binary Blob cho file `.wav`/`.zip` (không gắn token vào URL), chuẩn hoá lỗi HTTP. |
| **Nginx Edge Proxy** | [web/nginx.conf](../web/nginx.conf) | Phục vụ SPA fallback (`try_files ... /index.html`), cache immutable `/assets/` 30 ngày, bật gzip, reverse-proxy `/api/*` sang `http://studio-backend:8080` với `client_max_body_size 25M`, `proxy_read_timeout 300s`, `proxy_buffering off`. |

### 3.2. Phân hệ 2 — MCP Server (`voice-mcp`)

Chạy trên **MCP SDK v2 (`mcp>=2.0,<3`)** với `MCPServer` tại [mcp_server.py](../src/voice_lab_studio/mcp_server.py), đóng gói nhẹ trong [docker/Dockerfile.mcp](../docker/Dockerfile.mcp).

| Component | Thành phần trong `mcp_server.py` | Trách nhiệm & Kết nối |
| --- | --- | --- |
| **Transports** | Streamable HTTP (`/mcp`) & Stdio (`voice-lab-mcp`) | Hỗ trợ cả gọi qua HTTP trong Docker (`:8090/mcp`) lẫn chạy tiến trình con cục bộ qua Stdio để ghi audio thẳng vào thư mục dự án (ví dụ `assets/` của HyperFrames). |
| **Per-Request Auth Middleware** | `_MCPAuthMiddleware` + `ContextVar` | Trích xuất `vlk_...` từ `Authorization: Bearer vlk_...` hoặc query `?api_key=vlk_...` / `?token=vlk_...` trên mỗi HTTP request, lưu vào `ContextVar` theo từng ngữ cảnh gọi tool. Khi `VOICE_LAB_MCP_AUTH_REQUIRED=1`, mọi request không có key hợp lệ bị từ chối ở biên. |
| **6 MCP Tools** | `worker_health`, `list_voices`, `synthesize_speech`, `synthesize_scenes`, `synthesize_srt`, `clone_voice` | Phơi bày toàn bộ năng lực TTS, ghép phụ đề SRT, clone giọng và sinh voiceover nhiều cảnh (`synthesize_scenes` tự xuất từng file cảnh, `voice_manifest.json` chứa `duration_seconds` chính xác, và tuỳ chọn ghép master track). |
| **StudioMCPAdapter** | `StudioMCPAdapter` | Chế độ mặc định trong Docker Compose (`VOICE_LAB_MCP_STUDIO_URL=http://studio-backend:8080`). Chuyển tiếp request bằng `Bearer <caller_vlk_key>` + header `X-Studio-Source: mcp` để hưởng đầy đủ RBAC, quota, auto re-enroll và tracking `source='mcp'`. |
| **Export & Fallback** | `_convert_wav_to_mp3` (`ffmpeg`), `DirectWorkerMCPAdapter` | Chuyển đổi WAV sang MP3 nếu client yêu cầu, xuất tệp xuống `./outputs/mcp` (`/data/mcp_outputs`). Khi không cấu hình `VOICE_LAB_MCP_STUDIO_URL`, tự fallback sang `DirectWorkerMCPAdapter` gọi trực tiếp `tts-worker`. |

### 3.3. Phân hệ 3 — CLI & Ports / Adapters (Local)

Dành cho lập trình viên chạy trực tiếp bằng `uv run voice-lab ...` hoặc nhúng làm thư viện Python.

| Component | Tệp nguồn | Trách nhiệm & Kết nối |
| --- | --- | --- |
| **CLI & Service** | [cli.py](../src/voice_lab_studio/cli.py), `service.py`, [config.py](../src/voice_lab_studio/config.py) | Cung cấp các lệnh `say`, `stream`, `batch`, `bench`, `clone`, `forget`, `pull`, `doctor`, `web`, `serve`, `studio`, `mcp`. `TTSService` điều phối use case mà không phụ thuộc triển khai cụ thể. |
| **Synthesizer Protocol** | `ports.py` *(monorepo gốc)* | Định nghĩa interface `Synthesizer` (`voices()`, `synthesize()`, `stream()`, `register_voice()`, `forget_voice()`) cùng các DTO `SpeechRequest`, `Voice`. |
| **Local Adapter** | `vieneu_local.py`, [voices_local.py](../src/voice_lab_studio/voices_local.py), `hf_local.py` *(repo `voice-lab-worker`)* | Nạp trực tiếp SDK VieNeu trong process hiện tại, quản lý `VoiceRegistry` cục bộ trong thư mục `voices/` và vá lỗi symlink ONNX từ cache HuggingFace. |
| **Remote Adapter** | `openai_http.py` | Client dùng thư viện chuẩn Python gọi `/v1/audio/speech` và `/v1/voices` tới `tts-worker` chạy cục bộ hoặc từ xa. |

### 3.4. Phân hệ 4 — Studio Control Plane (`studio-backend`)

Ứng dụng FastAPI đóng gói nhẹ tại [docker/Dockerfile.studio](../docker/Dockerfile.studio), điểm vào [app.py](../src/voice_lab_studio/app.py).

#### Lớp nền tảng & Bảo mật

| Component | Tệp nguồn | Trách nhiệm |
| --- | --- | --- |
| **App Factory & Lifespan** | [app.py](../src/voice_lab_studio/app.py), [config.py](../src/voice_lab_studio/config.py) | Khởi tạo `StudioDB`, seed tài khoản Admin mặc định, đồng bộ 25 preset từ worker khi khởi động (non-blocking nếu worker đang warm-up), cấu hình CORS, gắn 7 router dưới tiền tố `/api` và cung cấp `/api/health`. |
| **Auth, Key & RBAC** | [deps.py](../src/voice_lab_studio/deps.py), [security.py](../src/voice_lab_studio/security.py) | Hash mật khẩu bằng `scrypt`, cấp & xác thực JWT HS256 (Web), xác thực Personal API Key `vlk_...` bằng SHA-256 (MCP, cập nhật `last_used_at`), kiểm tra `status == 'active'`, phân quyền `require_admin`, đọc `X-Studio-Source` (`web` hoặc `mcp`). |

#### Các API Routers (`src/voice_lab_studio/routes/`)

| Router | Prefix | Endpoints chính |
| --- | --- | --- |
| [auth.py](../src/voice_lab_studio/routes/auth.py) | `/api/auth` | `POST /register` (trạng thái `pending`), `POST /login`, `GET /me`, `POST /change-password` |
| [api_keys.py](../src/voice_lab_studio/routes/api_keys.py) | `/api/keys` | `GET ""`, `POST ""` (trả raw `vlk_...` duy nhất 1 lần), `DELETE /{key_id}` (revoke) |
| [voices.py](../src/voice_lab_studio/routes/voices.py) | `/api/voices` | `GET ""` (lọc 3 tầng theo quyền user), `POST /clone` (kiểm tra quota, lưu disk + enroll worker), `PATCH /{id}`, `DELETE /{id}`, `GET /{id}/sample` |
| [tts.py](../src/voice_lab_studio/routes/tts.py) | `/api/tts` | `POST /synthesize` (tạo giọng + auto re-enroll), `POST /temp-clone` (clone tạm 1 lần bằng ID `tmp-<hex>`), `POST /srt-sync` (đồng bộ cho MCP) |
| [jobs.py](../src/voice_lab_studio/routes/jobs.py) | `/api/jobs` | `POST /batch` (`202`), `POST /srt/parse`, `POST /srt` (`202`), `GET ""`, `GET /{id}`, `POST /{id}/cancel` |
| [history.py](../src/voice_lab_studio/routes/history.py) | `/api/history` | `GET ""` (hỗ trợ lọc `source=web|mcp`), `GET /{id}/audio`, `GET /{id}/zip`, `GET /{id}/items/{index}`, `DELETE /{id}` |
| [admin.py](../src/voice_lab_studio/routes/admin.py) | `/api/admin` | `GET /overview` (kèm health cụm workers & thống kê 7 ngày Web vs MCP theo user), CRUD/Test `/workers`, CRUD/Approve/Reset user, CRUD/Sync voices, `GET/DELETE /api-keys`, `GET /audit-logs` |

#### Các Domain Services & Persistence

| Component | Tệp nguồn | Trách nhiệm & Kết nối |
| --- | --- | --- |
| **JobManager** | [jobs.py](../src/voice_lab_studio/jobs.py) | Chạy Batch (từng dòng + đóng gói `.zip`) và SRT trên background daemon thread (tự song song hoá qua `ThreadPoolExecutor` khi cụm có nhiều worker), giữ `threading.Event` cho từng `job_id` để huỷ giữa chừng an toàn, cập nhật tiến độ vào bảng `jobs`. |
| **SRT Assembler** | [srt.py](../src/voice_lab_studio/srt.py) | `parse_srt` trích xuất cue và mốc thời gian; `lay_on_timeline` ghép audio từng cue vào đúng mốc giờ bắt đầu và tự đẩy nhẹ cue kế tiếp khi câu trước dài vượt mốc để không bao giờ bị chồng tiếng. |
| **VoiceSyncService** | [worker_client.py](../src/voice_lab_studio/worker_client.py) | Đồng bộ 25 preset cùng metadata giới tính/vùng miền (`Bắc`/`Trung`/`Nam`); theo dõi giọng clone `vc-<hex>` riêng trên từng worker node; tự động phát hiện lỗi `400 unknown voice` do worker restart để re-enroll lại đúng node đó; pin cả bước `enroll` + `synthesize` của `tmp-<hex>` trên cùng 1 worker. |
| **WorkerPoolClient & HTTPWorkerClient** | [worker_client.py](../src/voice_lab_studio/worker_client.py) | Quản lý cụm worker động đọc từ bảng `tts_workers` (seed từ `STUDIO_WORKER_URL`/`STUDIO_WORKER_URLS` lần đầu); chọn node ít bận nhất + round-robin, failover tức thì khi `429`/`503`, cooldown khi node lỗi liên tiếp và hỗ trợ kiểm tra kết nối + xác thực (`probe`). |
| **Audio Utils** | [audio_utils.py](../src/voice_lab_studio/audio_utils.py) | Chuyển raw `pcm16` sang float32, soft peak limiter, ghi WAV PCM_16 chuẩn qua `soundfile`, đo `duration_seconds`, phân tách vùng miền từ mô tả giọng. |
| **StudioDB** | [db.py](../src/voice_lab_studio/db.py) | SQLite chạy ở chế độ `WAL`, bật `PRAGMA foreign_keys = ON`, `busy_timeout = 5000`, bảo vệ đồng bộ đa luồng bằng `threading.RLock`, lưu các bảng `users`, `api_keys`, `voices`, `generations`, `jobs`, `audit_logs`, `tts_workers`. |

### 3.5. Phân hệ 5 — TTS Inference Plane (`tts-worker`)

Đóng gói trong `Dockerfile` *(repo `voice-lab-worker`)*, chạy lệnh `voice-lab serve` qua `launch.py` *(repo `voice-lab-worker`)*.

| Component | Chi tiết | Trách nhiệm |
| --- | --- | --- |
| **Bootstrap & ONNX Fix** | `launch.py` *(repo `voice-lab-worker`)*, `hf_local.py` *(repo `voice-lab-worker`)* | Vá tiến trình tải model HuggingFace để sao chép file ONNX thật vào `/data/models`, khắc phục lỗi `onnxruntime >= 1.24.1` từ chối đọc file external `.data` nằm sau symlink cache. |
| **OpenAI Speech API** | `apps.openai_speech` (`vieneu==3.8.3`) | Cung cấp `POST /v1/audio/speech`, `GET/POST /v1/voices`, `GET /v1/models`, `GET /health`, bảo vệ tuỳ chọn bằng `Bearer VIENEU_API_KEY`. |
| **Admission Gate & Resampler** | `BoundedSemaphore` + `soxr` | Giới hạn luồng suy luận đồng thời (`1` trên CPU `fp32`, `2` trên CPU `int8`, `16` trên GPU); khi hàng đợi đầy trả HTTP `429` + `Retry-After`. Resample trực tiếp từ 48 kHz sang 24/16/8 kHz theo từng chunk. |
| **VieNeu-TTS v3 Turbo Engine** | `sea-g2p`, ONNX Denoiser, Speaker Encoder, Backbone + MOSS Codec 48 kHz | Xử lý văn bản tiếng Việt trộn tiếng Anh, cue cảm xúc (`[cười]`, `[thở dài]`, ...), lọc nhiễu & trích xuất speaker embedding (lưu RAM), giải mã âm thanh 48 kHz trên ONNX Runtime (CPU/Apple Silicon) hoặc PyTorch (NVIDIA CUDA). |
| **Runtime Properties** | Single Uvicorn Worker | Chạy đúng 1 worker process (trạng thái model & giọng clone nằm trong RAM tiến trình), chạy warm-up pass lúc khởi động trước khi `/health` báo sẵn sàng. |

### 3.6. Phân hệ 6 — Persistent Storage & Docker Volumes

Chi tiết phân tầng nóng/lạnh, ước lượng chi phí và phương án chuyển sang Object Storage (Cloudflare R2, AWS S3, Backblaze B2...) được ghi đầy đủ trong [STORAGE.md](STORAGE.md).

| Volume / Path | Mount trong Container | Loại dữ liệu & Đặc tính |
| --- | --- | --- |
| `studio_data` | `studio-backend:/data/studio` | **Quan trọng nhất (cần backup định kỳ):** `studio.db` (SQLite WAL), `voices/<voice_id>.<ext>` (file mẫu giọng 3–8 s nhạy cảm, dùng để auto re-enroll), `outputs/<user_id>/<gen_id>.{wav,zip}` (tăng trưởng tuyến tính ~5,76 MB/phút WAV 48 kHz). |
| `./outputs/mcp` | `voice-mcp:/data/mcp_outputs` | **Host bind mount:** Audio `.wav`/`.mp3` và `voice_manifest.json` sinh qua MCP để agent hoặc ứng dụng trên máy host đọc trực tiếp. |
| `tts_models` & `tts_hf_cache` | `tts-worker:/data/models` & `/data/huggingface` | **Cache tĩnh (~2–3 GB):** Graph ONNX thật và trọng số model từ HuggingFace. Có thể tải lại hoàn toàn nếu mất, giữ persistent để tránh cold-start khi recreate container. |

---

## 4. Sơ đồ triển khai Docker & Ma trận giao tiếp

![Voice Lab Studio — System Deployment Topology](architecture.svg)

| Nguồn gọi | Đích đến | Giao thức / Đường dẫn | Xác thực | Giới hạn & Ghi chú |
| --- | --- | --- | --- | --- |
| Browser | `studio-web` (`:3000` → `:80`) | HTTP(S) `/`, `/assets/*`, `/api/*` | JWT trong `Authorization` header | Upload tối đa `25M`, read timeout `300s`, tắt buffering |
| `studio-web` (Nginx) | `studio-backend` (`:8080`) | HTTP/1.1 nội bộ `/api/*` | Chuyển tiếp header `Authorization` | Mạng Docker bridge nội bộ |
| AI Agent (Antigravity, HyperFrames, Cursor, Claude Code) | `voice-mcp` (`:8090`) | Streamable HTTP `/mcp` (hoặc Stdio local) | `Authorization: Bearer vlk_...` hoặc `?api_key=vlk_...` | Bắt buộc có key hợp lệ khi `VOICE_LAB_MCP_AUTH_REQUIRED=1` |
| `voice-mcp` | `studio-backend` (`:8080`) | HTTP nội bộ `/api/*` | `Bearer <caller_vlk_key>` + `X-Studio-Source: mcp` | Ghi nhận đúng user, quota, giọng `Private` và nguồn `mcp` |
| `studio-backend` | `tts-worker` (`:8000`) | HTTP nội bộ `/v1/*`, `/health` | `Bearer STUDIO_WORKER_API_KEY` | Luôn lấy `response_format=pcm`, tự retry HTTP `429` |
| CLI (`openai_http.py`) | `tts-worker` (`:8000`) | HTTP `/v1/audio/speech`, `/v1/voices` | `Bearer VOICE_LAB_API_KEY` (nếu đặt) | Bỏ qua tầng Studio khi dùng chế độ CLI/SDK trực tiếp |

---

## 5. Các luồng xử lý End-to-End

### 5.1. Web Studio TTS & Tự động Re-enroll khi Worker restart

```mermaid
sequenceDiagram
    autonumber
    participant Browser as Browser SPA (StudioPage)
    participant Nginx as studio-web (Nginx)
    participant API as studio-backend (routes/tts.py)
    participant Sync as VoiceSyncService & HTTPWorkerClient
    participant DB as StudioDB + studio_data Disk
    participant Worker as tts-worker (apps.openai_speech)

    Browser->>Nginx: POST /api/tts/synthesize (Bearer JWT)
    Nginx->>API: Proxy /api/tts/synthesize
    API->>DB: Verify JWT, active user, char quota & voice access
    API->>Sync: synthesize_with_reenroll(voice_row, text, params)
    Sync->>Worker: POST /v1/audio/speech (response_format="pcm")
    alt Worker restarted and lost RAM clone (HTTP 400 unknown voice)
        Worker-->>Sync: 400 unknown voice
        Sync->>DB: Read persisted clip studio_data/voices/vc-*.wav
        Sync->>Worker: POST /v1/voices (re-enroll vc-id)
        Worker-->>Sync: 200 OK
        Sync->>Worker: Retry POST /v1/audio/speech (pcm)
    end
    Note over Sync,Worker: If HTTP 429, sleep(Retry-After) and retry automatically
    Worker-->>Sync: Raw 48 kHz s16le PCM bytes
    API->>DB: Encode seekable WAV PCM_16 -> outputs/user/gen.wav
    API->>DB: INSERT generations (source='web') & audit_logs
    API-->>Nginx: JSON metadata (id, duration_seconds, rtf, audio_url)
    Nginx-->>Browser: 200 OK -> load into WaveformDock
```

### 5.2. AI Agent gọi MCP theo từng User (`synthesize_scenes` cho HyperFrames)

```mermaid
sequenceDiagram
    autonumber
    participant Agent as AI Agent (HyperFrames / Antigravity)
    participant MW as voice-mcp (_MCPAuthMiddleware)
    participant Tool as MCPServer (synthesize_scenes)
    participant Studio as studio-backend (/api/tts/synthesize)
    participant Worker as tts-worker
    participant Disk as ./outputs/mcp (Host Bind)

    Agent->>MW: POST /mcp (Bearer vlk_... or ?api_key=vlk_...)
    MW->>MW: Bind caller API key into ContextVar
    MW->>Tool: Dispatch synthesize_scenes(scenes, voice, format)
    loop Each scene in scenes
        Tool->>Studio: POST /api/tts/synthesize (Bearer vlk_..., X-Studio-Source: mcp)
        Studio->>Studio: Hash SHA-256 -> resolve user, update last_used_at, check Private voice & quota
        Studio->>Worker: POST /v1/audio/speech (pcm)
        Worker-->>Studio: PCM stream
        Studio->>Studio: Save WAV + log generations (source='mcp')
        Studio-->>Tool: Generation metadata + WAV bytes
        Tool->>Disk: Write scene_XX.wav (or ffmpeg -> .mp3)
    end
    Tool->>Disk: Write voice_manifest.json (+ optional merged master track)
    Tool-->>Agent: Structured JSON (file paths, exact duration_seconds per scene)
```

### 5.3. Async Job (Batch `.zip` & SRT `lay_on_timeline` + Huỷ giữa chừng)

```mermaid
sequenceDiagram
    autonumber
    participant UI as Browser SPA (BatchSrtPage)
    participant Router as routes/jobs.py
    participant JM as JobManager (Daemon Thread)
    participant Worker as tts-worker
    participant DB as StudioDB + studio_data

    UI->>Router: POST /api/jobs/batch or /api/jobs/srt
    Router->>DB: Validate user/voice/quota -> INSERT jobs (status='queued')
    Router->>JM: Submit job + register cancel Event
    Router-->>UI: 202 Accepted (job_id)

    par Background execution
        JM->>DB: UPDATE jobs SET status='running'
        loop Each line or SRT cue
            JM->>JM: Check cancel_event.is_set()
            JM->>Worker: Synthesize PCM (auto re-enroll + 429 retry)
            Worker-->>JM: PCM audio
            JM->>DB: UPDATE jobs SET completed_items = i
        end
        alt Batch job
            JM->>DB: Write per-line WAVs + bundle .zip
        else SRT job
            JM->>JM: srt.lay_on_timeline (overrun-safe alignment) -> single WAV
        end
        JM->>DB: INSERT generations + UPDATE jobs (status='completed', generation_id)
    and Client polling or cancellation
        UI->>Router: GET /api/jobs/{job_id} (poll progress)
        opt User clicks Cancel
            UI->>Router: POST /api/jobs/{job_id}/cancel
            Router->>JM: cancel_event.set() -> status='cancelled'
        end
    end
```

---

## 6. Mô hình dữ liệu SQLite WAL

Schema đầy đủ nằm tại [src/voice_lab_studio/db.py](../src/voice_lab_studio/db.py).

```mermaid
erDiagram
    users ||--o{ api_keys : "owns (CASCADE)"
    users ||--o{ voices : "clones (SET NULL)"
    users ||--o{ generations : "produces (CASCADE)"
    users ||--o{ jobs : "submits (CASCADE)"
    users ||--o{ audit_logs : "triggers (SET NULL)"
    users ||--o{ users : "approves (SET NULL)"
    voices ||--o{ generations : "used by (SET NULL)"
    generations ||--o| jobs : "result of (SET NULL)"

    users {
        text id PK
        text username UK
        text email UK
        text display_name
        text password_hash "scrypt"
        text role "admin | member"
        text status "pending | active | disabled"
        int max_cloned_voices
        int max_chars_per_request
        text approved_by FK
    }
    api_keys {
        text id PK
        text user_id FK
        text name
        text key_prefix "vlk_..."
        text key_hash UK "SHA-256"
        text last_used_at
        text revoked_at
    }
    voices {
        text id PK
        text worker_voice_id UK "preset name | vc-hex"
        text display_name
        text scope "preset | shared | private"
        text owner_user_id FK
        text audio_path
        text gender
        text region "Bac | Trung | Nam"
        int denoise
        int is_enabled
        int is_default
    }
    generations {
        text id PK
        text user_id FK
        text kind "tts | temp_clone | batch | srt"
        text source "web | mcp"
        text voice_id FK
        text voice_name_snapshot
        text audio_path
        text zip_path
        real duration_seconds
        real rtf
        int char_count
        int sample_rate
    }
    jobs {
        text id PK
        text user_id FK
        text kind "batch | srt"
        text status "queued | running | completed | cancelled | failed"
        int total_items
        int completed_items
        text current_label
        text generation_id FK
        text error_message
    }
    audit_logs {
        text id PK
        text user_id FK
        text username_snapshot
        text action
        text target_type
        text target_id
        text summary
        text created_at
    }
```

**Các quyết định thiết kế dữ liệu chính:**
- **SQLite `WAL` + `RLock` + `busy_timeout=5000`:** Đọc lịch sử/admin không bị khoá bởi ghi tiến độ từ `JobManager`, đồng thời vẫn triển khai không cần container database riêng cho quy mô đội nhóm nội bộ.
- **Bảo toàn lịch sử khi xoá giọng/user:** `generations.voice_id` dùng `ON DELETE SET NULL` kèm cột `voice_name_snapshot`; `audit_logs.user_id` giữ `username_snapshot` để nhật ký kiểm toán không bị mất ngữ cảnh.
- **API Key một chiều:** Raw token `vlk_...` chỉ hiển thị một lần lúc tạo; DB chỉ lưu `key_prefix` để nhận diện và `key_hash` (SHA-256) để đối chiếu, hỗ trợ thu hồi mềm (`revoked_at`).
- **Tách nguồn sử dụng (`generations.source`):** Phân biệt rõ lượt tạo từ giao diện `web` hay agent `mcp` để thống kê 7 ngày trong Admin và lọc nhanh trên trang Lịch sử.

---

## 7. Ranh giới bảo mật, cách ly & mở rộng Production

### 7.1. Ranh giới bảo mật & cách ly hiện có
- **Tài khoản chờ duyệt:** Người dùng tự đăng ký luôn mang `status='pending'` và không thể đăng nhập hoặc tạo API key cho tới khi Admin duyệt (`active`).
- **Cách ly giọng `Private` & file đầu ra:** Mọi truy vấn danh sách giọng, sinh TTS, tải file mẫu (`/api/voices/{id}/sample`) và tải lịch sử (`/api/history/{id}/audio|zip`) đều kiểm tra quyền sở hữu `owner_user_id == current_user.id` (hoặc `admin` ở các endpoint quản trị).
- **Cách ly `Temp Clone`:** Clone tạm 1 lần dùng mã ẩn `tmp-<hex>`, không ghi vào bảng `voices` và không xuất hiện ở danh sách giọng của người khác.
- **Hạn mức tài nguyên:** Chặn độ dài kịch bản theo `max_chars_per_request`, số lượng giọng clone theo `max_cloned_voices`, dung lượng file upload mẫu tối đa `20 MB` ở backend / `25 MB` ở Nginx.

### 7.2. Lưu ý khi đưa lên Production / Mở rộng
- **Bắt buộc HTTPS phía trước `studio-web`:** Trình duyệt chỉ cho phép API `navigator.mediaDevices.getUserMedia` (Micro ghi âm clone giọng) trên `localhost` hoặc HTTPS. Hãy đặt Caddy / Traefik / Cloudflare Tunnel / Nginx TLS phía trước.
- **Khoá cổng nội bộ:** Trên server triển khai chung, không mở public cổng `:8000` (`tts-worker`) và `:8080` (`studio-backend`); chỉ expose reverse proxy HTTPS (và nếu dùng MCP từ xa, định tuyến `/mcp` qua reverse proxy HTTPS có tắt buffering thay vì mở trần `:8090`). Lưu ý: [web/nginx.conf](../web/nginx.conf) mặc định chỉ proxy `/api/*`, chưa proxy `/mcp`.
- **Thiết lập secret bắt buộc:** Đặt `STUDIO_JWT_SECRET` ngẫu nhiên dài tối thiểu 32 byte, đổi `STUDIO_ADMIN_PASSWORD`, và đặt `VOICE_LAB_API_KEY` dùng chung giữa `studio-backend` và `tts-worker`.
- **Tách Inference sang máy GPU:** Vì `studio-backend` giao tiếp với `tts-worker` thuần qua HTTP (`STUDIO_WORKER_URL`), có thể giữ Web/Studio/MCP trên VPS CPU giá rẻ và trỏ `STUDIO_WORKER_URL` sang một node NVIDIA CUDA riêng qua mạng private (WireGuard / Tailscale / VPC) mà không đổi kiến trúc.
- **Mở rộng lưu trữ Audio:** Khi sản lượng audio vượt dung lượng ổ đĩa cục bộ, tách thư mục `outputs/` sang Object Storage tương thích S3 (khuyến nghị **Cloudflare R2** — xem phân tích chi phí và so sánh trong [STORAGE.md](STORAGE.md)) trong khi giữ `studio.db` trên ổ SSD có backup định kỳ.
