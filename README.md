# lamepc — 乾淨估價頁（非官方）

把[原價屋線上估價頁](https://coolpc.com.tw/evaluate.php)的含稅報價，用一個乾淨的頁面呈現：
只有 30 個分類的表格、搜尋、數量與總和，**沒有廣告、沒有彈窗、沒有預設菜單、沒有店家模式**。

> 這是非官方個人工具，與原價屋無關。價格資料來自原價屋公開估價頁的快照，
> 僅供參考，實際售價、庫存與優惠條件以原價屋官方頁面與門市為準。

發布頁面：<https://pukeygoddess.github.io/lamepc/>

## 資料怎麼來的

```
GitHub Actions（每小時第 17 分）
  └─ scripts/fetch_parse.py 抓 evaluate.php（Big5 → UTF-8）
       ├─ 解析 30 分類 → 群組 → 商品（品名、有效價、原價、折抵、耗電、條件標籤）
       ├─ 同時解析頁面內的 JS 陣列 cN/dN/wN/gN 交叉核對價格
       ├─ 驗證分類數與各分類商品數；失敗就讓 job 失敗，不覆寫舊資料
       └─ 內容有變才 commit docs/data.json
  └─ GitHub Pages 發布 docs/（index.html + app.js + style.css + data.json）
```

- 抓取只用 Python 3 標準函式庫，誠實標明 User-Agent（`lamepc/1.0` + 本 repo 網址），每小時一次。
- 解析容錯：下殺價 `↘` 與漲價 `↗` 都取後者為有效價；`disabled` 說明列與標價 ≤ $1 的說明列略過；
  折抵優先用頁面 `dN` 陣列（任搭折 + 酷幣），找不到陣列時退回選項文字推算，耗電同理。
- 驗證結果（各分類商品數 vs 統計列、價格與 `cN` 不一致數量、找到哪些陣列）寫在 `data.json` 的 `diagnostics`。
- 報價沒變就不 commit；GitHub 排程可能延後或跳過，頁面會標示報價日期與抓取時間，
  快照超過 24 小時會顯示過期提示。

## 計算公式（照原價屋官方頁）

- 小計 = 有效單價 × 數量（下殺/漲價都以箭頭後價格計，差額不進「省」）
- 含稅價 = Σ 小計
- 省 = Σ（每件折抵 × 數量），折抵 = 任搭折 + 酷幣；
  例外：整張單只有 1 件、且是主機板或顯示卡時不折（任搭要搭別的東西）
- 優惠價 = 含稅價 − 省
- 耗電 = Σ（每件瓦數 × 數量）；原價屋的瓦數資料不完整，這是估算下限
- 分期每期 = `round(round(優惠價 / r) / 期數)`，r：3 期 0.97、6 期 0.96、12 期 0.935、24 期 0.89

條件價標籤（搭板專案、組裝價、裝機價、限搭機、限組裝、限購、任搭折、酷幣、訂購、熱賣、價格異動）
直接顯示在品名旁，不會偷偷改價；適不適用請自行確認條件。

## 功能

- 全域搜尋：空白 = 同時符合，`|` = 擇一（例：`RTX5060 16G|5070`）
- 只顯示已選、全部清空、每列清除
- 分享連結：已選品項（分類 + 品名 + 數量）編碼進網址 `#`，打開即還原；
  品名對不到的品項（已下架）會提示並略過
- 「帶到原價屋估價頁」：以 POST 品名清單開啟官方估價頁並預選（以官方現價計，不會直接下單）
- Telegram 推送：每次報價更新有異動時，把總結（新增/刪除件數、降價/漲價重點、
  新增/刪除品項）推送到 Telegram。需在 repo Settings → Secrets 設定
  `TELEGRAM_BOT_TOKEN`（BotFather 建的 bot）與 `TELEGRAM_CHAT_ID`；
  未設定時自動略過，推送失敗不擋報價更新
- 報價異動追蹤（`history.html`）：每次報價日期更新時與上一份快照比對，
  記錄品項新增、刪除、價格異動（漲跌金額與 %）與折抵異動，保留近 30 次；
  同一品項只改內文（加「▼下殺到…」、拿掉「限搭機」前綴等）會判成改價/改名，
  不誤報成下架 + 新品（數字規格不同或顏色版本不同不配對）；
  可搜尋品名、依異動類型篩選

## 架構備註

- 本 repo 由維護者的 deploy key（僅限本 repo 寫入）推送程式碼；
  每小時的報價更新由 GitHub Actions 以 `GITHUB_TOKEN`（`permissions: contents: write`）commit。
- 網頁是純靜態頁（GitHub Pages），選品與計算都在瀏覽器端，沒有後端、沒有追蹤。

## 本機測試

```bash
python3 -m unittest discover -s tests -v   # 解析器 + JS 計算邏輯（需 node）
node --check docs/app.js
python3 scripts/fetch_parse.py --input <本地 evaluate.php> --expect-categories 0
python3 -m http.server 8765 --directory docs   # 本機預覽
```
