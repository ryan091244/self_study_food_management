# 食光庫

[Render 網頁](https://ryan-food-pantry.onrender.com) 使用帳號 food。Render 的 FOOD_PASSWORD_SHA256 是隨機高強度密碼的 SHA-256 十六進位摘要。請勿提交密碼或連線字串。設定 MONGODB_URI 後讀寫 management.food。有效日期以 UTC+8 判斷。舊 Drive 照片保留原連結，刪除紀錄不會刪除 Drive 檔案。舊 MongoDB 內嵌照片仍可顯示，不會自動搬移。

Render 使用 main 分支，建置 pip install -r requirements.txt，啟動 gunicorn food_backend:app。cron-job.org 使用 GET https://ryan-food-pantry.onrender.com/uptime 每五分鐘一次（*/5 * * * *）。此路徑只檢查服務回應，不查資料庫。

## Gemini CLI 與其他 stdio MCP 客戶端

本機 Python 虛擬環境安裝 pip install -r requirements-mcp.txt。設定環境變數 FOOD_PASSWORD 或在儲存庫上層建立 pantry-password.txt。將以下設定合併至客戶端設定，替換為本機絕對路徑。工具為 list_food、add_food、update_food、delete_food。僅限信任的客戶端，建議逐次批准寫入。

~~~json
{"mcpServers":{"pantry":{"command":"C:/path/food/.venv/Scripts/python.exe","args":["C:/path/food/pantry_mcp.py"]}}}
~~~

測試需額外安裝 mongomock 和網頁依賴，執行 python -m unittest test_pantry test_photos。


## v1.1.0 圖片儲存

在 Render 服務 Environment 新增以下三個變數並儲存重新部署。從 Cloudinary Console 的 API Keys 頁取得同一環境的值，不要把密鑰提交至 GitHub 或放在前端。

| 變數 | 值 |
| --- | --- |
| CLOUDINARY_CLOUD_NAME | Cloud name |
| CLOUDINARY_API_KEY | API Key |
| CLOUDINARY_API_SECRET | API Secret |

保留 MONGODB_URI 和 FOOD_PASSWORD_SHA256。沒有 Cloudinary 設定時仍能管理無照片的食物。上傳支援 JPEG、PNG、WebP 靜態圖片，請求上限 12 MiB、圖片上限 2,000 萬像素。伺服器依 EXIF 校正方向、縮到長邊最多 1600 像素、以品質 80 編碼為 WebP，不上傳原檔。Cloudinary 使用隨機公開網址，持有網址者可以直接查看照片。

網頁與 MCP 刪除食物時會先刪除對應的 Cloudinary 圖片並要求 CDN 清除快取。清除快取可能需要時間。若刪圖失敗，請重新整理後重試刪除。換圖先儲存新照片，舊圖清除失敗時會記錄待刪 ID，下次儲存或刪除同一筆食物時重試。請保持同一個 Cloudinary 環境，避免舊圖無法清理。
