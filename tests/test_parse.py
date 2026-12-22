#!/usr/bin/env python3
"""lamepc 解析器與計算邏輯測試。

fixture 是自己寫的合成 HTML，不連網、不抓原價屋。
折抵例外與分期公式的邏輯在 docs/app.js，這裡用 node 直接測那份純函式
（node 不存在時跳過），確保測的是實際上線的程式碼而非鏡像。
"""

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "fetch_parse", ROOT / "scripts" / "fetch_parse.py")
fetch_parse = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch_parse)

# 合成 fixture：
# - 分類 4 CPU：c4 用 [ ] 宣告、d4 用 new Array()、w4 用 var 宣告
# - 分類 5 主機板：沒有 c5/d5 陣列（折抵退回選項文字），w5 用逐格賦值
# - 分類 12 顯卡：c12 用 new Array()，沒有 w12（耗電記 0）
FIXTURE = """
<html><head>
<script>
c4=[0,4500,5600,4450,4590];
d4 = new Array(0,0,0,200,0);
var w4 = [0,0,65,65,65];
w5 = new Array();
w5[1]=125;
c12=new Array(0,22990,18990);
d12=[0,0,0];
ftime=1791256391;
</script>
</head><body>
<font id=Mdy>2026/12/21 19:34</font>
<table>
<tr><TD class=w>4<TD class=t>處理器 CPU</TD><td>
<SELECT name=n4>
<OPTION value=0>共有商品 5 樣，熱賣 2，圖片 4，討論 3，價格異動 1</OPTION>
<OPTGROUP label='Intel Core Ultra 200S系列'>
<OPTION value=1 class=b>｛Intel Core Ultra 5 225F｝【10核】3.3G/無內顯【代理盒裝】, $4880↘$4500 ◆ ★</OPTION>
<OPTION value=2 class=r>｛Intel Core Ultra 5 225｝【10核】3.3G/帶內顯【代理盒裝】, $5600 ◆ ★</OPTION>
</OPTGROUP>
<OPTGROUP label='AMD AM5'>
<OPTION value=3 class=g>｛AMD R5 8400F｝代理盒裝【6核/12緒】4.2G/無內顯, $4450 ◆ ★ ↓酷幣200↓</OPTION>
<OPTION value=4>搭板專案｛AMD R5 7500F｝代理散裝含風扇【6核/12緒】~任搭價~, $4590 ◆ ★ 熱賣</OPTION>
</OPTGROUP>
<OPTION value=5 disabled>&#10084; 凡購買指定 CPU 即可兌換遊戲，1/31止</OPTION>
<OPTION value=6>活動說明：本分類商品運送提醒, $1</OPTION>
</SELECT></td></tr>
<tr><TD class=w>5<TD class=t>主機板 MB</TD><td>
<SELECT name=n5>
<OPTION value=0>共有商品 2 樣，熱賣 0，圖片 2，討論 2，價格異動 0</OPTION>
<OPTGROUP label="Intel B860">
<OPTION value=1>｛微星 PRO B860M-E｝M-ATX/註四年, $3490 ◆ ★ ↓任搭100↓</OPTION>
<OPTION value=2>｛華碩 PRIME H610M-K-CSM｝M-ATX/註四年, $2290 ◆ ★ ↓任搭90↓</OPTION>
</OPTGROUP>
</SELECT></td></tr>
<tr><TD class=w>12<TD class=t>顯示卡VGA</TD><td>
<SELECT name=n12>
<OPTION value=0>共有商品 2 樣，熱賣 1，圖片 2，討論 1，價格異動 1</OPTION>
<OPTION value=1>｛微星 RTX5070 12G｝三風扇/註冊五年保, $21990↗$22990 ◆ ★</OPTION>
<OPTION value=2>組裝價｛技嘉 RTX5060 8G｝雙風扇, $18990 ◆ ★</OPTION>
</SELECT></td></tr>
</table>
</body></html>
"""


def item_by_name(parsed, cat_id, fragment):
    for cat in parsed["categories"]:
        if cat["id"] != cat_id:
            continue
        for group in cat["groups"]:
            for item in group["items"]:
                if fragment in item["name"]:
                    return item
    raise AssertionError("找不到商品: cat=%s %s" % (cat_id, fragment))


class ParseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parsed = fetch_parse.parse_page(FIXTURE)

    def test_quote_date_and_ftime(self):
        self.assertEqual(self.parsed["quote_date"], "2026/12/21 19:34")
        self.assertEqual(self.parsed["diagnostics"]["ftime"], 1791256391)

    def test_categories_and_counts(self):
        diag = self.parsed["diagnostics"]
        self.assertEqual(diag["category_count"], 3)
        self.assertEqual(diag["item_count"], 8)
        stats = {s["id"]: s for s in diag["categories"]}
        # CPU: 統計列 5 樣，略過 $1 說明列 1，解析 4，吻合
        self.assertEqual(stats[4]["declared"], 5)
        self.assertEqual(stats[4]["skipped_le1"], 1)
        self.assertEqual(stats[4]["disabled"], 1)
        self.assertEqual(stats[4]["parsed"], 4)
        self.assertTrue(stats[4]["count_match"])
        self.assertTrue(stats[5]["count_match"])
        self.assertTrue(stats[12]["count_match"])

    def test_sale_price_takes_lower(self):
        item = item_by_name(self.parsed, 4, "225F")
        self.assertEqual(item["price"], 4500)
        self.assertEqual(item["list_price"], 4880)
        self.assertIn("下殺", item["flags"])
        # class=b → 熱賣 + 價格異動
        self.assertIn("熱賣", item["flags"])
        self.assertIn("價格異動", item["flags"])

    def test_class_flags(self):
        hot = item_by_name(self.parsed, 4, "Ultra 5 225｝")
        self.assertIn("熱賣", hot["flags"])
        self.assertNotIn("價格異動", hot["flags"])
        changed = item_by_name(self.parsed, 4, "8400F")
        self.assertIn("價格異動", changed["flags"])
        self.assertNotIn("熱賣", changed["flags"])

    def test_coin_discount_from_d_array(self):
        item = item_by_name(self.parsed, 4, "8400F")
        self.assertIn("酷幣200", item["flags"])
        self.assertEqual(item["discount"], 200)  # 來自 d4 陣列
        self.assertEqual(item["watt"], 65)       # 來自 w4 陣列

    def test_bundle_cpu_not_misclassified(self):
        item = item_by_name(self.parsed, 4, "7500F")
        self.assertIn("搭板專案", item["flags"])
        self.assertIn("熱賣", item["flags"])  # 尾巴「熱賣」
        # 「~任搭價~」沒有金額，不可產生任搭折 flag
        self.assertFalse(any(f.startswith("任搭折") for f in item["flags"]))

    def test_discount_fallback_without_d_array(self):
        # 主機板沒有 d5 陣列，折抵退回選項文字 ↓任搭100↓
        board = item_by_name(self.parsed, 5, "B860M-E")
        self.assertEqual(board["discount"], 100)
        self.assertIn("任搭折100", board["flags"])
        self.assertNotIn("搭板專案", board["flags"])  # 任搭不可誤判
        self.assertEqual(board["watt"], 125)  # w5 逐格賦值
        other = item_by_name(self.parsed, 5, "H610M-K")
        self.assertEqual(other["discount"], 90)
        self.assertEqual(other["watt"], 0)

    def test_price_rise_takes_higher(self):
        item = item_by_name(self.parsed, 12, "RTX5070")
        self.assertEqual(item["price"], 22990)
        self.assertEqual(item["list_price"], 21990)
        self.assertIn("漲價", item["flags"])
        self.assertEqual(item["watt"], 0)  # 沒有 w12 陣列

    def test_assembly_price_flag(self):
        item = item_by_name(self.parsed, 12, "RTX5060")
        self.assertIn("組裝價", item["flags"])

    def test_arrays_found_diagnostics(self):
        found = self.parsed["diagnostics"]["arrays_found"]
        self.assertEqual(found["c"], [4, 12])
        self.assertEqual(found["d"], [4, 12])
        self.assertEqual(found["w"], [4, 5])
        self.assertEqual(found["g"], [])

    def test_price_cross_check_clean(self):
        mismatches = self.parsed["diagnostics"]["price_mismatches"]
        self.assertEqual(mismatches["count"], 0)

    def test_price_cross_check_detects_mismatch(self):
        broken = FIXTURE.replace("c4=[0,4500,", "c4=[0,9999,")
        parsed = fetch_parse.parse_page(broken)
        mismatches = parsed["diagnostics"]["price_mismatches"]
        self.assertEqual(mismatches["count"], 1)
        example = mismatches["examples"][0]
        self.assertEqual(example["text_price"], 4500)
        self.assertEqual(example["array_price"], 9999)

    def test_groups_preserved(self):
        cpu = [c for c in self.parsed["categories"] if c["id"] == 4][0]
        labels = [g["label"] for g in cpu["groups"]]
        self.assertEqual(labels, ["Intel Core Ultra 200S系列", "AMD AM5"])

    def test_validate(self):
        fetch_parse.validate(self.parsed, expect_categories=3)
        fetch_parse.validate(self.parsed, expect_categories=0)
        with self.assertRaises(fetch_parse.FetchParseError):
            fetch_parse.validate(self.parsed, expect_categories=30)
        empty = fetch_parse.parse_page("<html><body>共有商品</body></html>")
        with self.assertRaises(fetch_parse.FetchParseError):
            fetch_parse.validate(empty, expect_categories=0)

    def test_big5_decode(self):
        raw = "處理器 CPU 共有商品".encode("cp950")
        self.assertEqual(fetch_parse.decode_page(raw), "處理器 CPU 共有商品")

    def test_write_output_unchanged_and_atomic(self):
        output = fetch_parse.build_output(self.parsed)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "data.json"
            self.assertTrue(fetch_parse.write_output(output, out))
            first = out.read_text(encoding="utf-8")
            # 內容相同 → 不重寫（fetched_at 不同也不算變）
            output2 = fetch_parse.build_output(self.parsed)
            self.assertFalse(fetch_parse.write_output(output2, out))
            self.assertEqual(out.read_text(encoding="utf-8"), first)
            self.assertTrue(fetch_parse.write_output(output2, out, force=True))
            self.assertFalse((Path(tmp) / "data.json.tmp").exists())
            json.loads(out.read_text(encoding="utf-8"))  # 合法 JSON


@unittest.skipUnless(shutil.which("node"), "需要 node 測 app.js 純函式")
class JsLogicTest(unittest.TestCase):
    def run_js(self, expression):
        script = (
            "const m = require(%s);"
            "console.log(JSON.stringify(%s));"
            % (json.dumps(str(ROOT / "docs" / "app.js")), expression))
        result = subprocess.run(
            ["node", "-e", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_installment_matches_official_examples(self):
        # 官方頁實測：優惠價 7890 → 3/6/12/24 期 2711/1370/703/369
        values = self.run_js(
            "[3,6,12,24].map(p => m.installment(7890, p))")
        self.assertEqual(values, [2711, 1370, 703, 369])
        # 官方頁實測：3490 → 1199/606/311/163
        values = self.run_js(
            "[3,6,12,24].map(p => m.installment(3490, p))")
        self.assertEqual(values, [1199, 606, 311, 163])

    def test_discount_exception_single_board_or_gpu(self):
        # 單件主機板：任搭折不成立
        totals = self.run_js(
            "m.computeTotals([{catId:5, price:3490, discount:100, watt:125, qty:1}])")
        self.assertEqual(totals, {"tax": 3490, "save": 0, "final": 3490,
                                  "watt": 125, "pieces": 1})
        # 單件顯卡：同樣不折
        totals = self.run_js(
            "m.computeTotals([{catId:12, price:22990, discount:300, watt:250, qty:1}])")
        self.assertEqual(totals["save"], 0)
        # 單件 CPU 的酷幣折抵照扣
        totals = self.run_js(
            "m.computeTotals([{catId:4, price:4450, discount:200, watt:65, qty:1}])")
        self.assertEqual(totals["save"], 200)
        self.assertEqual(totals["final"], 4250)
        # CPU + 主機板（任搭100）：折抵成立（官方實測 7990/省100/7890）
        totals = self.run_js(
            "m.computeTotals(["
            "{catId:4, price:4500, discount:0, watt:0, qty:1},"
            "{catId:5, price:3490, discount:100, watt:125, qty:1}])")
        self.assertEqual(totals["tax"], 7990)
        self.assertEqual(totals["save"], 100)
        self.assertEqual(totals["final"], 7890)
        # 數量 ×2
        totals = self.run_js(
            "m.computeTotals([{catId:4, price:5600, discount:0, watt:65, qty:2}])")
        self.assertEqual(totals["tax"], 11200)
        self.assertEqual(totals["watt"], 130)

    def test_search_syntax(self):
        result = self.run_js(
            "[m.matchesSearch('微星 RTX5060 16G', m.parseSearch('rtx5060 16g')),"
            " m.matchesSearch('微星 RTX5060 8G', m.parseSearch('rtx5060 16g')),"
            " m.matchesSearch('技嘉 RTX5070', m.parseSearch('5060|5070')),"
            " m.matchesSearch('技嘉 RTX5070', m.parseSearch(''))]")
        self.assertEqual(result, [True, False, True, True])

    def test_share_roundtrip(self):
        rows = self.run_js(
            "m.decodeShare(m.encodeShare([[4,'｛AMD R5 7500F｝代理散裝',1],[6,'記憶體 32G',2]]))")
        self.assertEqual(rows, [[4, "｛AMD R5 7500F｝代理散裝", 1],
                                [6, "記憶體 32G", 2]])


def _snapshot(quote_date, items):
    return {
        "quote_date": quote_date,
        "fetched_at": "2026-12-22T10:00:00+08:00",
        "categories": [{
            "id": 4, "name": "處理器 CPU",
            "groups": [{"label": "g", "items": items}],
        }],
    }


class DiffHistoryTest(unittest.TestCase):
    def test_diff_added_removed_price_discount(self):
        old = _snapshot("2026/12/21 19:34", [
            {"name": "A", "price": 4500, "discount": 0},
            {"name": "B", "price": 5600, "discount": 100},
            {"name": "C", "price": 1000, "discount": 0},
            {"name": "D", "price": 2000, "discount": 0},
        ])
        new = _snapshot("2026/12/22 19:34", [
            {"name": "A", "price": 4200, "discount": 0},
            {"name": "B", "price": 5600, "discount": 200},
            {"name": "D", "price": 2000, "discount": 0},
            {"name": "E", "price": 3000, "discount": 0},
        ])
        entry = fetch_parse.diff_snapshots(old, new)
        self.assertEqual([i["name"] for i in entry["added"]], ["E"])
        self.assertEqual([i["name"] for i in entry["removed"]], ["C"])
        self.assertEqual(len(entry["price_changed"]), 1)
        change = entry["price_changed"][0]
        self.assertEqual((change["name"], change["old"], change["new"],
                          change["diff"]), ("A", 4500, 4200, -300))
        self.assertAlmostEqual(change["pct"], -6.67, places=2)
        self.assertEqual([i["name"] for i in entry["discount_changed"]], ["B"])

    def test_renamed_promo_suffix_is_price_change(self):
        # 原價屋常只在品名尾巴加「▼下殺到…」並降價，要判成同一品項改價
        old = _snapshot("2026/12/22 10:45", [
            {"name": "｛Seagate Expansion 24TB｝Type-A / 3.5吋硬碟 / 3年保",
             "price": 27490, "discount": 0}])
        new = _snapshot("2026/12/22 12:04", [
            {"name": "｛Seagate Expansion 24TB｝Type-A / 3.5吋硬碟 / 3年保"
                     "▼下殺到 12/24 23:59",
             "price": 20479, "discount": 0}])
        entry = fetch_parse.diff_snapshots(old, new)
        self.assertEqual(entry["added"], [])
        self.assertEqual(entry["removed"], [])
        self.assertEqual(len(entry["price_changed"]), 1)
        change = entry["price_changed"][0]
        self.assertEqual((change["old"], change["new"]), (27490, 20479))
        self.assertIn("下殺到", change["name"])
        self.assertNotIn("下殺到", change["old_name"])

    def test_renamed_condition_prefix_same_price(self):
        old = _snapshot("a", [
            {"name": "限搭機｛微星 RTX5080 16G GAMING TRIO OC｝2715MHz/34cm",
             "price": 63990, "discount": 0}])
        new = _snapshot("b", [
            {"name": "｛微星 RTX5080 16G GAMING TRIO OC｝2715MHz/34cm",
             "price": 63990, "discount": 0}])
        entry = fetch_parse.diff_snapshots(old, new)
        self.assertEqual(entry["added"], [])
        self.assertEqual(entry["removed"], [])
        self.assertEqual(len(entry["renamed"]), 1)

    def test_no_pairing_across_capacity_or_color(self):
        # 數字規格不同（650W vs 750W）不配對；顏色版本不同也不配對
        old = _snapshot("a", [
            {"name": "｛海韻 CORE GX-650 ATX3(650W) 白色版｝金牌/全模組",
             "price": 3090, "discount": 0},
            {"name": "｛Seagate One Touch 4T冰川藍｝Type-A / 3年保",
             "price": 6088, "discount": 0}])
        new = _snapshot("b", [
            {"name": "｛海韻 CORE GX-750 ATX3(750W) 白色版｝金牌/全模組",
             "price": 3390, "discount": 0},
            {"name": "｛Seagate One Touch 4T太空灰｝Type-A / 3年保▼下殺到 12/24",
             "price": 4889, "discount": 0}])
        entry = fetch_parse.diff_snapshots(old, new)
        self.assertEqual(len(entry["added"]), 2)
        self.assertEqual(len(entry["removed"]), 2)
        self.assertEqual(entry["price_changed"], [])
        self.assertEqual(entry["renamed"], [])

    def test_update_history_baseline_then_diff_and_noop(self):
        old = _snapshot("2026/12/21 19:34",
                        [{"name": "A", "price": 4500, "discount": 0}])
        new = _snapshot("2026/12/22 19:34",
                        [{"name": "A", "price": 4200, "discount": 0}])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.json"
            base = fetch_parse.update_history({}, old, path)
            self.assertTrue(base["baseline"])
            entry = fetch_parse.update_history(old, new, path)
            self.assertEqual(len(entry["price_changed"]), 1)
            # 同一份報價再跑一次不重複記錄
            self.assertIsNone(fetch_parse.update_history(new, new, path))
            entries = json.loads(path.read_text(encoding="utf-8"))["entries"]
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0]["quote_date"], "2026/12/22 19:34")
            self.assertTrue(entries[1]["baseline"])


spec_notify = importlib.util.spec_from_file_location(
    "notify_telegram", ROOT / "scripts" / "notify_telegram.py")
notify_telegram = importlib.util.module_from_spec(spec_notify)
spec_notify.loader.exec_module(notify_telegram)


class NotifyTelegramTest(unittest.TestCase):
    def test_build_message_summary(self):
        entry = {
            "quote_date": "2026/12/22 12:04",
            "prev_quote_date": "2026/12/22 10:45",
            "added": [{"name": "新品", "price": 1000}],
            "removed": [],
            "price_changed": [
                {"name": "｛Seagate Expansion 24TB｝", "old": 27490,
                 "new": 20479, "diff": -7011, "pct": -25.5},
                {"name": "漲價品", "old": 1000, "new": 1100,
                 "diff": 100, "pct": 10.0},
            ],
            "discount_changed": [],
            "renamed": [{"name": "改名品", "price": 500}],
        }
        message = notify_telegram.build_message(entry)
        self.assertIn("新增 <b>1</b>", message)
        self.assertIn("價格異動 <b>2</b>", message)
        self.assertIn("<s>$27,490</s> → <b>$20,479</b>（-25.5%）", message)
        self.assertIn("🔴 <b>漲價重點</b>", message)
        self.assertIn("history.html", message)

    def test_build_message_none_for_baseline_or_empty(self):
        self.assertIsNone(notify_telegram.build_message({"baseline": True}))
        self.assertIsNone(notify_telegram.build_message({
            "added": [], "removed": [], "price_changed": [],
            "discount_changed": [], "renamed": []}))


if __name__ == "__main__":
    unittest.main()
