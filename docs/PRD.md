# Atta — PRD (v0)

> あった！— 找到了。
>
> 一個本地優先的 AI 圖像資產搜尋工具。按熱鍵、打幾個字（繁中或英文）、圖跳出來。

- **版本**：v0 / 2026-06-11
- **Owner**：Calvin（spec 層）；實作交給 Claude Code
- **定位**：個人法器，不是要 ship 的產品。唯一成功標準：Calvin 三個月後還在用。

---

## 1. 問題與核心理念

圖存得到、找不回來。檔名無意義、資料夾分類僵硬、Spotlight 看不懂圖的內容，而真正的查詢長這樣：「那個黑貓日曆 logo 的參考圖」。

已定的理念（不重新辯論）：

1. **Wedge 是 retrieval，不是 ingestion。** 神奇時刻是搜尋那三秒。
2. **零儀式感。** v0 不問使用者任何問題、不要求任何整理動作。AI 全自動標註必須在零使用者輸入下就比 Spotlight 好用。
3. **Collection-level 意義與 image-level 同等重要。** 400 張圖的資料夾，意義在資料夾層級。
4. **可拋棄性。** 整個 index 是一顆 SQLite 檔，壞了砍掉重建。原始檔案永遠不被移動、改名或修改。
5. **全本地。** 不上傳任何圖、不依賴任何雲端 API。

## 2. 神奇時刻（驗收的最終語意）

- **M1**：按熱鍵，輸入「黑貓日曆 logo」，p50 < 500ms 出現正確結果——查詢是繁中，caption 是英文。
- **M2**：丟入一個 400 張圖的資料夾，背景跑完後系統已知「這是 JRPG 角色設定參考包」，使用者一個字都沒打。
- **M3**：搜尋結果可直接 Quick Look 預覽、Reveal in Finder、拖進其他 app。

## 3. 範圍

### 3.1 v0 做

| # | 功能 | 說明 |
|---|------|------|
| F1 | Daemon 式 indexer | watch 指定資料夾（如 `~/Pictures`、`~/Downloads`），新圖自動進 pipeline |
| F2 | Image-level 處理 | caption（英文）+ OCR + 文字 embedding + 圖像 embedding，寫入 SQLite |
| F3 | Collection-level summary | 每個資料夾自動生成摘要與 tags（餵該資料夾的 caption 集合給 LLM 摘要一次） |
| F4 | Hybrid search | FTS5 + 向量檢索融合排序，回 image-level 與 collection-level 兩種結果 |
| F5 | 繁中查詢 | 繁體中文自然語言查詢必須能命中英文 caption 的圖 |
| F6 | 熱鍵入口 | Raycast extension（首選）或 CLI + Quick Look；不蓋 GUI 殼 |
| F7 | 結果動作 | 預覽（Quick Look）、開啟、Reveal in Finder、複製檔案路徑 |

### 3.2 v0 明確不做

- 匯入時的 AI 提問流程 / user context capture（→ v2）
- Tauri / Electron / SwiftUI GUI
- 雲端同步、多人協作、tag 管理 UI、任何編輯功能
- 去重 / perceptual hash 相似搜尋（→ v0.x 之後）
- 影片、PDF、非圖像檔
- 任何「完整 DAM」方向功能

## 4. 系統架構

```
┌─────────────────────────────────────────────────┐
│  atta daemon (Python, launchd agent)             │
│                                                  │
│  FSEvents watcher ──▶ work queue (SQLite table)  │
│         │                                        │
│         ▼                                        │
│  processing pipeline (序列化，單 worker 起步)        │
│   1. hash + metadata 抽取                         │
│   2. caption  (mlx-vlm)                          │
│   3. OCR      (Apple Vision framework)           │
│   4. embed    (text + image)                     │
│   5. 寫入 SQLite                                  │
│         │                                        │
│         ▼                                        │
│  collection summarizer（資料夾層級，debounced）      │
└─────────────────────────────────────────────────┘
                      │
                      ▼
        ┌──────────────────────────┐
        │  atta.db (單一 SQLite 檔)  │
        │  FTS5 + sqlite-vec        │
        └──────────────────────────┘
                      ▲
                      │ 查詢（同進程 library call 或 local socket）
        ┌──────────────────────────┐
        │  入口層                    │
        │  - atta CLI               │
        │  - Raycast extension      │
        └──────────────────────────┘
```

設計約束：

- **語言**：pipeline 與 search 用 Python（MLX 生態原生）。Raycast extension 用 TypeScript，透過呼叫 `atta` CLI 的 JSON 輸出模式取得結果。
- **單一真相**：所有狀態（包含 work queue、處理進度、錯誤記錄）都在 `atta.db`，沒有第二個狀態檔。
- **冪等**：以 `file_hash` 判斷是否處理過。重跑 indexer 不會重複工作；`atta reindex --force` 可全量重建。
- **降級**：模型載入失敗或單張圖處理失敗時記錄錯誤、跳過、繼續，daemon 不可整個掛掉。

## 5. 資料模型（SQLite DDL）

```sql
PRAGMA journal_mode = WAL;

CREATE TABLE assets (
  id            INTEGER PRIMARY KEY,
  file_path     TEXT NOT NULL UNIQUE,
  file_hash     TEXT NOT NULL,            -- BLAKE3 of file bytes
  mime_type     TEXT NOT NULL,
  width         INTEGER,
  height        INTEGER,
  file_size     INTEGER,
  created_at    TEXT,                     -- 檔案系統 birthtime（ISO 8601）
  modified_at   TEXT,
  indexed_at    TEXT NOT NULL,

  caption       TEXT,                     -- 英文，由 VLM 生成
  ocr_text      TEXT,                     -- Apple Vision，保留原語言
  tags          TEXT,                     -- JSON array，由 VLM 生成

  collection_id INTEGER REFERENCES collections(id),
  status        TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','processing','done','error')),
  error_msg     TEXT
);
CREATE INDEX idx_assets_hash ON assets(file_hash);
CREATE INDEX idx_assets_status ON assets(status);

CREATE TABLE collections (
  id            INTEGER PRIMARY KEY,
  folder_path   TEXT NOT NULL UNIQUE,
  title         TEXT,                     -- AI 生成
  summary       TEXT,                     -- AI 生成
  tags          TEXT,                     -- JSON array
  asset_count   INTEGER NOT NULL DEFAULT 0,
  summarized_at TEXT
);

-- 全文檢索：caption / ocr / tags / 檔名 / 資料夾摘要
CREATE VIRTUAL TABLE assets_fts USING fts5(
  caption, ocr_text, tags, file_name,
  content='', tokenize='unicode61'
);
CREATE VIRTUAL TABLE collections_fts USING fts5(
  title, summary, tags, folder_path,
  content='', tokenize='unicode61'
);

-- 向量檢索（sqlite-vec 0.1.9，vec0 virtual table）
-- 維度以最終選定的 embedding 模型為準，以下為佔位
CREATE VIRTUAL TABLE asset_text_vec USING vec0(
  asset_id INTEGER PRIMARY KEY,
  embedding FLOAT[1024]                  -- caption(+OCR) 的文字 embedding
);
CREATE VIRTUAL TABLE asset_image_vec USING vec0(
  asset_id INTEGER PRIMARY KEY,
  embedding FLOAT[1152]                  -- SigLIP 2 圖像 embedding
);
CREATE VIRTUAL TABLE collection_vec USING vec0(
  collection_id INTEGER PRIMARY KEY,
  embedding FLOAT[1024]                  -- summary 的文字 embedding
);
```

註記：

- OCR 文字可能含中文，`unicode61` 對中文是逐字切分，FTS 命中率有限——可接受，因為中文內容的語意命中主要靠向量路。若實測不夠，再評估 `trigram` tokenizer。
- 規模假設：1–10 萬張圖。sqlite-vec 0.1.9 的 brute-force KNN 在這個量級毫無壓力，**不使用** 0.1.10-alpha 的 ANN index（API 不穩定，且我們用不到）。

## 6. Indexing Pipeline 規格

### 6.1 觸發

- daemon 啟動時：全量掃描 watch 清單下的圖（副檔名白名單：jpg/jpeg/png/gif/webp/heic/tiff/bmp），與 DB 比對 hash，補處理新增與變更。
- 執行中：FSEvents 監看新增/修改/刪除/移動。刪除 → 標記移除；移動 → 更新 `file_path`（hash 不變即視為移動）。

### 6.2 每張圖的處理步驟

1. **Hash + metadata**：BLAKE3、尺寸、EXIF 時間。
2. **Caption**：mlx-vlm 生成英文 caption。Prompt 固定要求輸出：一句 caption（聚焦可搜尋的具體名詞與風格詞）+ 5–10 個 tags（JSON 格式）。skip 條件：圖太小（< 64px）。
3. **OCR**：Apple Vision framework（`VNRecognizeTextRequest`，經 pyobjc 呼叫），語言含 zh-Hant + en。截圖類圖像的檢索命中大宗來自 OCR。
4. **Embedding**：
   - 文字側：`caption + "\n" + tags + "\n" + ocr_text(截斷)` → 多語言文字 embedding。
   - 圖像側：SigLIP 2 image encoder。
5. **寫入**：assets + FTS + vec 三處，單一 transaction。

### 6.3 Collection summarizer

- 觸發：某資料夾新完成的 asset 數量 ≥ 10 或佔比 ≥ 20%，且距上次 summarize > 10 分鐘（debounce）。
- 輸入：該資料夾全部（上限 200 筆，超過則取樣）caption + tags + 資料夾名。
- 輸出：title、2–3 句 summary、5–10 個 tags，以本地 LLM（mlx-lm，與 caption 模型共用或更小的文字模型）生成。
- summary 寫入 collections + collections_fts + collection_vec。

### 6.4 效能與資源預算

- Caption 是瓶頸：預算每張 ≤ 3s（7B 級 VLM、4-bit、M 系列）。10,000 張初次索引 ≈ 8 小時，可接受（夜間跑）。
- daemon 閒置時不得佔用 GPU/RAM：模型 lazy load，閒置 5 分鐘後卸載。
- 處理中不得讓前台卡頓：單 worker、低 QoS。

## 7. Search Pipeline 規格

### 7.1 查詢流程

```
query（繁中或英文）
  │
  ├─ Route A: FTS5 ── assets_fts + collections_fts（BM25）
  ├─ Route B: 文字向量 ── query embed → asset_text_vec / collection_vec
  └─ Route C: 圖像向量 ── query 經 SigLIP 2 text encoder → asset_image_vec
  │
  ▼
RRF 融合（k=60，起手版）→ image-level 與 collection-level 分組
  │
  ▼
回傳 top 20 images + top 3 collections（JSON）
```

### 7.2 已定與開放

- **已定**：hybrid 三路 + RRF 起手。RRF 不需調權重、對異質分數穩健，先用它把端到端跑通；加權融合留待 benchmark 有數據後再評估。
- **已定**：collection 結果獨立呈現，不與 image 結果混排。
- **開放（O2，最高優先 benchmark 題）**：繁中 query 的路徑——
  - 路徑甲：多語言 embedding 直接對齊（BGE-M3 / multilingual-e5 對英文 caption；SigLIP 2 多語言 text tower 對圖像向量）。
  - 路徑乙：本地小模型先把繁中 query 翻成英文，再走全英文檢索（FTS 也能吃到）。
  - 兩者可並存：路徑乙等於多一路 FTS 召回。先實作甲，benchmark 後決定要不要加乙。
- **延遲預算**：query embed + 三路檢索 + 融合，p50 < 500ms、p95 < 1s（模型常駐於 daemon，入口層走 socket 查詢以免每次冷啟動）。

### 7.3 CLI 介面（同時是 Raycast 的 API）

```
atta init                          # 建 DB、寫入預設設定
atta watch add ~/Pictures          # 加入監看資料夾
atta daemon start|stop|status      # launchd agent 管理
atta index [--force]               # 手動觸發掃描 / 全量重建
atta search "黑貓日曆 logo" [--json] [--limit 20]
atta show <asset_id>               # 單筆詳情（caption/tags/OCR/路徑）
atta stats                         # 索引量、queue 深度、錯誤數
```

`--json` 輸出 schema（Raycast 消費）：

```json
{
  "images": [{ "id": 1, "path": "...", "caption": "...", "score": 0.87,
               "collection": { "id": 3, "title": "..." } }],
  "collections": [{ "id": 3, "title": "...", "summary": "...", "path": "...", "score": 0.91 }]
}
```

## 8. 技術選型（釘選）

| 元件 | 選擇 | 備註 |
|------|------|------|
| 推論框架 | MLX（mlx-vlm / mlx-lm / mlx-embeddings） | 全本地，Apple Silicon |
| Caption 模型 | 基準：Qwen2.5-VL-7B-Instruct 4-bit（mlx-community） | Qwen3-VL 系列已釋出，列入 benchmark 候選；以「caption 對檢索的貢獻」決勝，不看 MMMU 分數 |
| 文字 embedding | 候選：BGE-M3 / multilingual-e5-large | 以繁中→英文 caption 的對齊品質 benchmark 決定（O2） |
| 圖像 embedding | SigLIP 2 | 多語言 text tower 是選它的核心理由 |
| OCR | Apple Vision framework | 免費、快、zh-Hant 品質好 |
| DB | SQLite + FTS5 + sqlite-vec **0.1.9**（釘版本） | 0.1.10-alpha 有 breaking changes，不用；brute-force KNN 足夠 |
| Daemon | Python + launchd agent | |
| 入口 | Raycast extension（TS，呼叫 CLI） | CLI 本身是 fallback 入口 |
| Hash | BLAKE3 | |

## 9. Milestones

| 里程碑 | 內容 | 驗收 |
|--------|------|------|
| **M0 — Pipeline 骨架** | CLI + SQLite schema + 單張圖全 pipeline（hash→caption→OCR→embed→寫入）+ `atta search` 三路 RRF | 對一個 ~500 張的測試資料夾，`atta search` 英文查詢能命中 |
| **M1 — 繁中查詢** | 多語言 embedding 路徑接通 + mini benchmark（見 §10） | 繁中查詢 M1 神奇時刻達標；benchmark 數據產出 |
| **M2 — Daemon 化** | FSEvents watcher + launchd + 增量索引 + collection summarizer | 新圖落地 → 自動可搜；資料夾自動有摘要 |
| **M3 — Raycast 入口** | extension：搜尋、縮圖、Quick Look、Reveal in Finder、複製路徑 | 端到端體驗達成三個神奇時刻 |

順序刻意：**先驗證檢索品質（M0/M1），再做 daemon 與入口**。如果 M1 的繁中檢索品質不行，後面都不用蓋。

## 10. Benchmark 計畫（M1 內建，亦是內容素材）

- **資料**：Calvin 自己的真實圖庫抽 500–1000 張，人工建 30–50 組「繁中 query → 正解圖（可多張）」的 golden set。真實查詢、真實圖，不用公開資料集。
- **指標**：Recall@10、MRR；分查詢類型統計（物件描述 / 風格描述 / 截圖文字 / 資料夾級查詢）。
- **對照組**：
  1. 路徑甲（多語言 embedding 直連）
  2. 路徑乙（query 翻譯 → 英文檢索）
  3. 甲 + 乙並行多一路召回
  4. Baseline：Spotlight（手動記錄能不能找到）
- **變因隔離**：固定 caption 模型先比 embedding；再固定 embedding 比 caption 模型（Qwen2.5-VL vs Qwen3-VL vs 更小模型），衡量 caption 品質對 Recall 的邊際貢獻。
- **產出**：benchmark script 進 repo（`atta bench`），結果可直接寫成繁中多模態檢索實測文。

## 11. 風險

| 風險 | 對策 |
|------|------|
| 繁中↔英文 caption 對齊品質不足 | M1 提前驗證；路徑乙當 fallback；最壞情況 caption 直接生成雙語 |
| 7B VLM caption 太慢或太泛 | benchmark 含小模型對照；caption prompt 強制具體名詞；OCR 路補截圖類命中 |
| sqlite-vec alpha 生態不穩 | 釘 0.1.9；向量表可隨時從 assets 重建（可拋棄性） |
| daemon 資源佔用引發反感 | lazy load + 閒置卸載 + 低 QoS，M2 驗收項 |
| 做太多 | 本 PRD 的 §3.2 是護欄；任何新想法先進 backlog 不進 v0 |

## 12. v0 之後（backlog，不討論）

相似圖搜尋 / 去重、user context capture（v2 核心）、以圖搜圖、Tauri GUI、tag 清理、export。

---

*變更紀錄：2026-06-11 v0 初版（由 project 討論收斂）。*
