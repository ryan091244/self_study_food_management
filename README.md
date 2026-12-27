# 食光庫

[Render 網頁](https://ryan-food-pantry.onrender.com) 使用帳號 food。Render 的 FOOD_PASSWORD_SHA256 是隨機高強度密碼的 SHA-256 十六進位摘要。請勿提交密碼或連線字串。設定 MONGODB_URI 後讀寫 management.food。有效日期以 UTC+8 判斷。舊 Drive 照片保留原連結，刪除紀錄不會刪除 Drive 檔案。新照片存入 MongoDB，整體請求上限 3 MiB。

Render 使用 main 分支，建置 pip install -r requirements.txt，啟動 gunicorn food_backend:app。cron-job.org 使用 GET https://ryan-food-pantry.onrender.com/uptime 每五分鐘一次（*/5 * * * *）。此路徑只檢查服務回應，不查資料庫。

## Gemini CLI 與其他 stdio MCP 客戶端

本機 Python 虛擬環境安裝 pip install -r requirements-mcp.txt。設定環境變數 FOOD_PASSWORD 或在儲存庫上層建立 pantry-password.txt。將以下設定合併至客戶端設定，替換為本機絕對路徑。工具為 list_food、add_food、update_food、delete_food。僅限信任的客戶端，建議逐次批准寫入。

~~~json
{"mcpServers":{"pantry":{"command":"C:/path/food/.venv/Scripts/python.exe","args":["C:/path/food/pantry_mcp.py"]}}}
~~~

測試需額外安裝 mongomock 和網頁依賴，執行 python -m unittest test_pantry。
