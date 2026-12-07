# 台股法人籌碼 V1.0 測試版
1. GitHub 建立公開 repository，將本 ZIP 解壓後的所有檔案（含 .github 隱藏資料夾）上傳至 main。
2. Settings → Pages → Deploy from a branch → main / root。
3. Actions → Update market data → Run workflow。若沒有寫入權限，Settings → Actions → General → Workflow permissions 檢查設定。
4. 開啟 Pages 網址。排程為台灣時間平日 19:17（GitHub 可能延遲）。
注意：使用 GITHUB_TOKEN 推送的 commit 可能不會觸發 Pages branch build；若資料未更新，可手動重新部署 Pages。此版未實測外部 API、未串接 00406A 持倉、不含真實成本及回測。API 失敗保留舊資料並顯示錯誤。未平倉分布不是價格預測。資料來源：TAIFEX、TWSE OpenAPI。
