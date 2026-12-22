#!/usr/bin/env python3
"""抓取原價屋線上估價頁並解析成 docs/data.json。

只用 Python 3 標準函式庫。資料來源：
https://coolpc.com.tw/evaluate.php（Big5 編碼、30 個分類的下拉選單）

用法：
    python3 scripts/fetch_parse.py                 # 連網抓取並寫入 docs/data.json
    python3 scripts/fetch_parse.py --input page.html   # 離線解析本地 HTML（測試用）
    python3 scripts/fetch_parse.py --out /tmp/data.json --expect-categories 0

設計原則：
- 解析與驗證全部通過才寫檔；寫檔用暫存檔 + os.replace 原子取代。
- 抓取或解析嚴重失敗時 exit 非零，絕不覆寫舊資料（last-good 保底）。
- 報價內容（quote_date + categories）與現有 data.json 相同時不重寫，
  讓 GitHub Actions 能以「檔案有變才 commit」判斷，避免空 commit。
"""

from __future__ import annotations

import argparse
import codecs
import difflib
import gzip
import html as html_lib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SOURCE_URL = "https://coolpc.com.tw/evaluate.php"
USER_AGENT = (
    "lamepc/1.0 (+https://github.com/pukeygoddess/lamepc) "
    "personal quote-page snapshot; hourly"
)
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = REPO_ROOT / "docs" / "data.json"
TAIPEI = ZoneInfo("Asia/Taipei")


class FetchParseError(RuntimeError):
    """嚴重錯誤：不應覆寫舊資料。"""


# ---------------------------------------------------------------------------
# 抓取與解碼
# ---------------------------------------------------------------------------

_fallback_counts = {"hkscs": 0, "bad": 0}


def _big5_fallback(error: UnicodeDecodeError):
    """cp950 解不了的字（多半是香港增補字）逐字改用 big5hkscs 解。

    行為與瀏覽器 TextDecoder('big5') 一致；真的解不出來才換成 U+FFFD。
    """
    raw = error.object
    start = error.start
    try:
        text = raw[start:start + 2].decode("big5hkscs")
        _fallback_counts["hkscs"] += 1
        return text, start + 2
    except UnicodeDecodeError:
        _fallback_counts["bad"] += 1
        return "\ufffd", start + 1


codecs.register_error("lamepc_big5", _big5_fallback)


def decode_page(raw: bytes, content_type: str = "") -> str:
    match = re.search(r"charset=([\w-]+)", content_type, re.I)
    encoding = (match.group(1) if match else "big5").lower()
    if encoding in ("big5", "big-5", "big5-hkscs", "cp950"):
        encoding = "cp950"  # 台灣 Big5 實務上以 cp950 解，含微軟擴充字
    try:
        return raw.decode(encoding)
    except (UnicodeDecodeError, LookupError):
        pass
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    _fallback_counts.update(hkscs=0, bad=0)
    text = raw.decode("cp950", errors="lamepc_big5")
    if _fallback_counts["hkscs"] or _fallback_counts["bad"]:
        print(
            "注意: %d 個字改用 big5hkscs 解，%d 個位元組無法解碼換成 �"
            % (_fallback_counts["hkscs"], _fallback_counts["bad"]),
            file=sys.stderr,
        )
    return text


def fetch_page(url: str = SOURCE_URL, timeout: float = 30.0,
               attempts: int = 3) -> str:
    """下載估價頁（gzip + 重試退避），回傳解碼後的 HTML 文字。"""
    last_error: Exception | None = None
    for attempt in range(attempts):
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept-Encoding": "gzip",
                "Accept": "text/html",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
                if (response.headers.get("Content-Encoding", "")
                        .strip().lower() in ("gzip", "x-gzip")):
                    raw = gzip.decompress(raw)
                return decode_page(
                    raw, response.headers.get("Content-Type", ""))
        except (urllib.error.URLError, OSError, gzip.BadGzipFile) as exc:
            last_error = exc
            if attempt + 1 < attempts:
                delay = 2 ** (attempt + 1)  # 2s, 4s
                print("抓取失敗（第 %d 次）: %s，%d 秒後重試"
                      % (attempt + 1, exc, delay), file=sys.stderr)
                time.sleep(delay)
    raise FetchParseError("抓取 %s 失敗: %s" % (url, last_error))


# ---------------------------------------------------------------------------
# JS 陣列（cN 單價 / dN 折抵 / wN 耗電 / gN 圖片 key）
#
# 確切宣告語法未驗證，因此容錯搜尋多種形式：
#   c4 = [0, 5600, 4500];
#   var c4=[0,5600];
#   c4 = new Array(0, 5600);
#   c[4] = [0, 5600];
#   c4 = new Array(); c4[0]=0; c4[1]=5600;   （逐格賦值）
# 索引 = option value。找不到就回傳 None，解析器退回選項文字。
# ---------------------------------------------------------------------------

def _parse_number_list(text: str) -> list:
    values = []
    for part in text.split(","):
        part = part.strip().strip("'\"")
        if part == "":
            values.append(None)
            continue
        try:
            number = float(part)
        except ValueError:
            values.append(None)
            continue
        values.append(int(number) if number == int(number) else number)
    # 去掉尾端因 trailing comma 產生的 None
    while values and values[-1] is None:
        values.pop()
    return values


def find_js_array(page: str, letter: str, cat_id: int):
    """尋找某分類的 JS 陣列（例如 letter='c', cat_id=4 → c4）。找不到回 None。"""
    name = "%s%d" % (letter, cat_id)
    patterns = [
        # c4 = [ ... ]  /  var c4=[...]
        r"(?<![A-Za-z0-9_$])%s\s*=\s*\[([^\]]*)\]" % name,
        # c4 = new Array(...)  /  c4 = Array(...)
        r"(?<![A-Za-z0-9_$])%s\s*=\s*(?:new\s+)?Array\s*\(([^)]*)\)" % name,
        # c[4] = [ ... ]
        r"(?<![A-Za-z0-9_$])%s\s*\[\s*%d\s*\]\s*=\s*\[([^\]]*)\]"
        % (letter, cat_id),
        # c[4] = new Array(...)
        r"(?<![A-Za-z0-9_$])%s\s*\[\s*%d\s*\]\s*=\s*(?:new\s+)?Array\s*\(([^)]*)\)"
        % (letter, cat_id),
    ]
    result = None
    for pattern in patterns:
        match = re.search(pattern, page, re.S)
        if match:
            result = _parse_number_list(match.group(1))
            break

    # 逐格賦值：c4[1]=5600;（可與宣告式並存，後寫的覆蓋）
    assignments = re.findall(
        r"(?<![A-Za-z0-9_$])%s\s*\[\s*(\d+)\s*\]\s*=\s*(-?\d+(?:\.\d+)?)"
        % name, page)
    if assignments:
        if result is None:
            result = []
        for index_text, value_text in assignments:
            index = int(index_text)
            while len(result) <= index:
                result.append(None)
            number = float(value_text)
            result[index] = int(number) if number == int(number) else number

    return result


def _array_value(array, index):
    if array is None or index is None:
        return None
    if 0 <= index < len(array):
        return array[index]
    return None


# ---------------------------------------------------------------------------
# 選項文字解析
# ---------------------------------------------------------------------------

# 「品名, $價格[↘$下殺價|↗$漲後價] 尾巴」；錨定字串尾端，
# 避免品名中間出現的 $ 或逗號干擾。尾巴不含 $。
PRICE_RE = re.compile(r",\s*\$(\d+)(?:\s*([↘↗])\s*\$(\d+))?([^\$]*)$")
SELECT_RE = re.compile(
    r"<SELECT\b([^>]*)>(.*?)</SELECT\s*>", re.I | re.S)
OPTION_RE = re.compile(
    r"<(OPTGROUP|OPTION)\b([^>]*)>([^<]*)", re.I)
CATEGORY_NAME_RE = re.compile(
    r"<TD\b[^>]*class\s*=\s*[\"']?t[\"']?[^>]*>([^<]*)", re.I)
QUOTE_DATE_RE = re.compile(r"<font\b[^>]*id\s*=\s*[\"']?Mdy[\"']?[^>]*>([^<]+)",
                           re.I)
FTIME_RE = re.compile(r"(?<![A-Za-z0-9_$])ftime\s*=\s*(\d{9,})")
DECLARED_RE = re.compile(r"共有商品\s*(\d+)\s*樣")


def _attr(attrs: str, name: str):
    match = re.search(
        r"\b%s\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))" % name,
        attrs, re.I)
    if not match:
        return None
    for group in match.groups():
        if group is not None:
            return group
    return None


def parse_flags(name: str, tail: str, css_class: str, arrow) -> list:
    flags = []
    cls = (css_class or "").strip().lower()
    if cls in ("r", "b") or "熱賣" in tail:
        flags.append("熱賣")
    if cls in ("g", "b"):
        flags.append("價格異動")
    if arrow == "↘" or "下殺" in name:
        flags.append("下殺")
    if arrow == "↗":
        flags.append("漲價")
    # 只認「搭板」「搭主機板」；「任搭」是任搭折，不可誤判成搭板專案。
    if "搭板" in name or "搭主機板" in name:
        flags.append("搭板專案")
    for keyword in ("組裝價", "裝機價", "限搭機", "限組裝", "限購"):
        if keyword in name:
            flags.append(keyword)
    bundle = re.search(r"任搭\s*(\d+)", tail)
    if bundle:
        flags.append("任搭折%s" % bundle.group(1))
    coin = re.search(r"酷幣\s*(\d+)", tail)
    if coin:
        flags.append("酷幣%s" % coin.group(1))
    if "【訂】" in name or "訂購" in name:
        flags.append("訂購")
    return flags


def parse_page(page: str) -> dict:
    """解析整頁 HTML，回傳 {quote_date, categories, diagnostics}。"""
    date_match = QUOTE_DATE_RE.search(page)
    quote_date = date_match.group(1).strip() if date_match else ""
    ftime_match = FTIME_RE.search(page)

    categories = []
    cat_stats = []
    arrays_found = {"c": [], "d": [], "w": [], "g": []}
    mismatch_count = 0
    mismatch_examples = []
    skipped_total = 0
    warnings = []

    for select_match in SELECT_RE.finditer(page):
        attrs, body = select_match.group(1), select_match.group(2)
        select_name = _attr(attrs, "name") or ""
        name_match = re.fullmatch(r"n(\d+)", select_name.strip(), re.I)
        if not name_match:
            continue
        cat_id = int(name_match.group(1))

        # 分類名稱：在這個 SELECT 之前最近的 <TD class=t>名稱
        cat_name = ""
        for td_match in CATEGORY_NAME_RE.finditer(page, 0, select_match.start()):
            cat_name = html_lib.unescape(td_match.group(1)).strip()
        if not cat_name:
            cat_name = "分類 %d" % cat_id
            warnings.append("分類 %d 找不到名稱" % cat_id)

        arrays = {}
        for letter in ("c", "d", "w", "g"):
            arrays[letter] = find_js_array(page, letter, cat_id)
            if arrays[letter] is not None:
                arrays_found[letter].append(cat_id)

        groups = []
        group = None
        declared = None
        parsed_count = 0
        skipped_le1 = 0
        disabled_count = 0

        def ensure_group():
            nonlocal group
            if group is None:
                group = {"label": "", "items": []}
                groups.append(group)
            return group

        for tag, opt_attrs, raw_text in OPTION_RE.findall(body):
            text = html_lib.unescape(raw_text).strip()
            if tag.upper() == "OPTGROUP":
                label = _attr(opt_attrs, "label") or text
                group = {"label": html_lib.unescape(label).strip(),
                         "items": []}
                groups.append(group)
                continue

            value_text = _attr(opt_attrs, "value")
            try:
                value = int(value_text) if value_text is not None else None
            except ValueError:
                value = None

            if value == 0:
                declared_match = DECLARED_RE.search(text)
                if declared_match:
                    declared = int(declared_match.group(1))
                continue
            if "disabled" in opt_attrs.lower():
                disabled_count += 1
                continue

            price_match = PRICE_RE.search(text)
            if not price_match:
                continue
            list_price_raw = int(price_match.group(1))
            arrow = price_match.group(2)
            arrow_price = (int(price_match.group(3))
                           if price_match.group(3) else None)
            tail = price_match.group(4) or ""
            name = text[:price_match.start()].strip()

            if list_price_raw <= 1 and (arrow_price is None or arrow_price <= 1):
                # 活動說明 / 運送提醒寫成一般 OPTION、標價 $1
                skipped_le1 += 1
                continue

            # 有效價：有 ↘/↗ 都取後者
            price = arrow_price if arrow_price is not None else list_price_raw
            list_price = list_price_raw if arrow_price is not None else None

            css_class = _attr(opt_attrs, "class") or ""
            flags = parse_flags(name, tail, css_class, arrow)

            # 折抵：優先用 dN 陣列（任搭折+酷幣），缺失時用選項文字推算
            discount = _array_value(arrays["d"], value)
            if discount is None:
                discount = 0
                bundle = re.search(r"任搭\s*(\d+)", tail)
                if bundle:
                    discount += int(bundle.group(1))
                coin = re.search(r"酷幣\s*(\d+)", tail)
                if coin:
                    discount += int(coin.group(1))

            watt = _array_value(arrays["w"], value)
            if watt is None:
                watt = 0

            # 價格與 cN 交叉核對
            array_price = _array_value(arrays["c"], value)
            if array_price is not None and array_price != price:
                mismatch_count += 1
                if len(mismatch_examples) < 5:
                    mismatch_examples.append({
                        "cat_id": cat_id,
                        "value": value,
                        "name": name,
                        "text_price": price,
                        "array_price": array_price,
                    })

            ensure_group()["items"].append({
                "name": name,
                "price": price,
                "list_price": list_price,
                "discount": discount,
                "watt": watt,
                "flags": flags,
            })
            parsed_count += 1

        skipped_total += skipped_le1
        expected = (declared - skipped_le1) if declared is not None else None
        cat_stats.append({
            "id": cat_id,
            "name": cat_name,
            "declared": declared,
            "skipped_le1": skipped_le1,
            "disabled": disabled_count,
            "parsed": parsed_count,
            "expected": expected,
            "count_match": (expected == parsed_count
                            if expected is not None else None),
        })
        categories.append({"id": cat_id, "name": cat_name, "groups": groups})

    categories.sort(key=lambda c: c["id"])
    cat_stats.sort(key=lambda c: c["id"])
    for letter in arrays_found:
        arrays_found[letter].sort()

    if not quote_date:
        warnings.append("找不到報價日期 <font id=Mdy>")

    diagnostics = {
        "category_count": len(categories),
        "item_count": sum(s["parsed"] for s in cat_stats),
        "skipped_le1_total": skipped_total,
        "arrays_found": arrays_found,
        "price_mismatches": {
            "count": mismatch_count,
            "examples": mismatch_examples,
        },
        "ftime": int(ftime_match.group(1)) if ftime_match else None,
        "categories": cat_stats,
        "warnings": warnings,
    }
    return {
        "quote_date": quote_date,
        "categories": categories,
        "diagnostics": diagnostics,
    }


def validate(parsed: dict, expect_categories: int = 30) -> None:
    """嚴重錯誤檢查；不過就 raise，呼叫端不得寫檔。"""
    diagnostics = parsed["diagnostics"]
    if expect_categories and diagnostics["category_count"] != expect_categories:
        raise FetchParseError(
            "分類數不對：解析到 %d，預期 %d（頁面可能改版或被擋）"
            % (diagnostics["category_count"], expect_categories))
    if diagnostics["item_count"] == 0:
        raise FetchParseError("商品總數為 0，拒絕覆寫舊資料")


# ---------------------------------------------------------------------------
# 輸出
# ---------------------------------------------------------------------------

def build_output(parsed: dict, fetched_at: datetime | None = None) -> dict:
    if fetched_at is None:
        fetched_at = datetime.now(TAIPEI)
    return {
        "quote_date": parsed["quote_date"],
        "fetched_at": fetched_at.isoformat(timespec="seconds"),
        "source": SOURCE_URL,
        "categories": parsed["categories"],
        "diagnostics": parsed["diagnostics"],
    }


def flatten_items(data: dict) -> dict:
    """攤平快照成 {(分類id, 品名): 品項}；同分類同品名只留第一件。"""
    flat = {}
    for cat in data.get("categories") or []:
        for group in cat.get("groups") or []:
            for item in group.get("items") or []:
                key = (cat["id"], item["name"])
                if key not in flat:
                    flat[key] = {
                        "catId": cat["id"],
                        "catName": cat["name"],
                        "name": item["name"],
                        "price": item["price"],
                        "discount": item.get("discount") or 0,
                    }
    return flat


_PROMO_TAIL = re.compile(r"[▼▲].*$")
_PROMO_WORDS = re.compile(
    r"(下殺到|下殺|限時特價|特價到|促銷到|加送|贈送|現省\$?\d+|原價\$?\d+).*$")
_COND_PREFIX = re.compile(
    r"^(限搭機|限組裝|組裝價|裝機價|搭板專案|【主機搭購】|【搭購】)+")


def normalize_name(name: str) -> str:
    """比對用正規化：拿掉促銷尾巴（▼下殺到 12/24…）與條件前綴（限搭機…），
    統一全半形與空白。原價屋常只改這類內文就變成「新品項」，
    正規化後相同/高度相似的，視為同一品項改名。"""
    text = name.strip()
    text = _COND_PREFIX.sub("", text)
    text = _PROMO_TAIL.sub("", text)
    text = _PROMO_WORDS.sub("", text)
    text = text.translate(str.maketrans(
        "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
        "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ／（）",
        "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "abcdefghijklmnopqrstuvwxyz/()"))
    return re.sub(r"\s+", "", text).lower()


def _brace_title(name: str) -> str:
    match = re.search(r"｛([^｝]*)｝", name)
    return normalize_name(match.group(1)) if match else ""


def _numeric_tokens(text: str) -> list:
    return re.findall(r"\d+(?:\.\d+)?[a-z%]*", text)


def pair_renamed(added: list, removed: list):
    """把新增/刪除清單裡「其實是同一品項改名」的配成對。

    判定（同分類才配）：正規化後相同，或｛｝內品名相同且整體相似度夠高，
    或相似度極高；數字規格（容量/瓦數/型號數字）不同一律不配，
    避免把 650W/750W、不同顏色版本誤判成同一件。
    回傳 (pairs, remaining_added, remaining_removed)，
    pairs 是 [(removed_item, added_item), ...]。
    """
    candidates = []
    for ri, old_item in enumerate(removed):
        old_norm = normalize_name(old_item["name"])
        old_brace = _brace_title(old_item["name"])
        for ai, new_item in enumerate(added):
            if old_item["catId"] != new_item["catId"]:
                continue
            new_norm = normalize_name(new_item["name"])
            if _numeric_tokens(old_norm) != _numeric_tokens(new_norm):
                continue
            ratio = difflib.SequenceMatcher(None, old_norm, new_norm).ratio()
            new_brace = _brace_title(new_item["name"])
            same_brace = bool(old_brace) and old_brace == new_brace
            if old_norm == new_norm:
                score = 1.0
            elif same_brace and ratio >= 0.72:
                score = ratio
            elif not old_brace and not new_brace and ratio >= 0.92:
                score = ratio
            elif ratio >= 0.97:
                score = ratio
            else:
                continue
            candidates.append((score, ri, ai))
    candidates.sort(reverse=True)
    used_r, used_a, pairs = set(), set(), []
    for _score, ri, ai in candidates:
        if ri in used_r or ai in used_a:
            continue
        used_r.add(ri)
        used_a.add(ai)
        pairs.append((removed[ri], added[ai]))
    remaining_added = [a for i, a in enumerate(added) if i not in used_a]
    remaining_removed = [r for i, r in enumerate(removed) if i not in used_r]
    return pairs, remaining_added, remaining_removed


def diff_snapshots(old: dict, new: dict) -> dict:
    """比對前後兩份報價快照：新增、刪除、價格異動、折抵異動。"""
    old_flat = flatten_items(old)
    new_flat = flatten_items(new)
    added = [new_flat[k] for k in new_flat if k not in old_flat]
    removed = [old_flat[k] for k in old_flat if k not in new_flat]
    price_changed = []
    discount_changed = []
    for key in new_flat:
        if key not in old_flat:
            continue
        before, after = old_flat[key], new_flat[key]
        if before["price"] != after["price"]:
            diff = after["price"] - before["price"]
            price_changed.append({
                "catId": after["catId"],
                "catName": after["catName"],
                "name": after["name"],
                "old": before["price"],
                "new": after["price"],
                "diff": diff,
                "pct": round(diff / before["price"] * 100, 2)
                if before["price"] else None,
                "old_discount": before["discount"],
                "new_discount": after["discount"],
            })
        elif before["discount"] != after["discount"]:
            discount_changed.append({
                "catId": after["catId"],
                "catName": after["catName"],
                "name": after["name"],
                "price": after["price"],
                "old_discount": before["discount"],
                "new_discount": after["discount"],
            })
    # 同一品項只改內文（加▼下殺到…、拿掉限搭機前綴等）會同時出現在
    # 新增與刪除裡；配對成功就歸類成價格異動（有改價）或改名（同價），
    # 不要誤報成下架 + 新品。
    pairs, added, removed = pair_renamed(added, removed)
    renamed = []
    for before, after in pairs:
        if before["price"] != after["price"]:
            diff = after["price"] - before["price"]
            price_changed.append({
                "catId": after["catId"],
                "catName": after["catName"],
                "name": after["name"],
                "old_name": before["name"],
                "old": before["price"],
                "new": after["price"],
                "diff": diff,
                "pct": round(diff / before["price"] * 100, 2)
                if before["price"] else None,
                "old_discount": before["discount"],
                "new_discount": after["discount"],
            })
        else:
            renamed.append({
                "catId": after["catId"],
                "catName": after["catName"],
                "name": after["name"],
                "old_name": before["name"],
                "price": after["price"],
                "old_discount": before["discount"],
                "new_discount": after["discount"],
            })
    added.sort(key=lambda x: (x["catId"], x["name"]))
    removed.sort(key=lambda x: (x["catId"], x["name"]))
    price_changed.sort(key=lambda x: -abs(x["pct"] or 0))
    discount_changed.sort(key=lambda x: (x["catId"], x["name"]))
    renamed.sort(key=lambda x: (x["catId"], x["name"]))
    return {
        "quote_date": new.get("quote_date") or "",
        "prev_quote_date": old.get("quote_date") or "",
        "fetched_at": new.get("fetched_at") or "",
        "total_items": len(new_flat),
        "prev_total_items": len(old_flat),
        "added": added,
        "removed": removed,
        "price_changed": price_changed,
        "discount_changed": discount_changed,
        "renamed": renamed,
    }


def baseline_entry(data: dict) -> dict:
    """追蹤起點：只有總數、沒有異動的基準快照紀錄。"""
    return {
        "quote_date": data.get("quote_date") or "",
        "prev_quote_date": "",
        "fetched_at": data.get("fetched_at") or "",
        "total_items": len(flatten_items(data)),
        "prev_total_items": 0,
        "baseline": True,
        "added": [],
        "removed": [],
        "price_changed": [],
        "discount_changed": [],
        "renamed": [],
    }


def update_history(old: dict, new: dict, history_path: Path,
                   keep: int = 30) -> dict | None:
    """報價日期有變才把異動 append 進 history.json（最新在最前）。

    回傳新增的 entry；沒變或無舊快照可比時回傳 None（必要時先種基準）。
    """
    entries = []
    if history_path.exists():
        try:
            entries = json.loads(
                history_path.read_text(encoding="utf-8")).get("entries") or []
        except (ValueError, OSError):
            entries = []
    old_has = bool(old and old.get("categories"))
    entry = None
    if old_has and old.get("quote_date") != new.get("quote_date"):
        if not entries:
            entries = [baseline_entry(old)]
        entry = diff_snapshots(old, new)
        entries = [entry] + entries
    elif not entries:
        entries = [baseline_entry(new)]
        entry = entries[0]
    else:
        return None
    entries = entries[:keep]
    history_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = history_path.with_suffix(history_path.suffix + ".tmp")
    tmp_path.write_text(
        json.dumps({"entries": entries}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8")
    os.replace(tmp_path, history_path)
    return entry


def write_output(output: dict, out_path: Path, force: bool = False) -> bool:
    """原子寫入。內容（quote_date + categories）沒變且非 force 時不重寫。

    回傳是否真的寫了檔案。
    """
    if out_path.exists() and not force:
        try:
            old = json.loads(out_path.read_text(encoding="utf-8"))
            if (old.get("quote_date") == output["quote_date"]
                    and old.get("categories") == output["categories"]):
                return False
        except (ValueError, OSError):
            pass  # 舊檔壞掉就直接覆寫
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp_path.write_text(
        json.dumps(output, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8")
    os.replace(tmp_path, out_path)
    return True


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="抓取並解析原價屋估價頁")
    parser.add_argument("--input", help="離線解析本地 HTML 檔（不連網）")
    parser.add_argument("--out", default=str(DEFAULT_OUT),
                        help="輸出 JSON 路徑（預設 docs/data.json）")
    parser.add_argument("--expect-categories", type=int, default=30,
                        help="預期分類數，0 表示不檢查（測試 fixture 用）")
    parser.add_argument("--force", action="store_true",
                        help="內容沒變也重寫（更新 fetched_at）")
    args = parser.parse_args(argv)

    try:
        if args.input:
            raw = Path(args.input).read_bytes()
            # 本地檔可能是 Big5 原始檔或已轉 UTF-8，decode_page 都能處理
            page = decode_page(raw)
        else:
            page = fetch_page()
        if "共有商品" not in page:
            raise FetchParseError(
                "下載內容不像估價頁（找不到「共有商品」），可能被擋或改版")
        parsed = parse_page(page)
        validate(parsed, expect_categories=args.expect_categories)
    except FetchParseError as exc:
        print("錯誤: %s（未覆寫舊資料）" % exc, file=sys.stderr)
        return 1
    except OSError as exc:
        print("錯誤: %s（未覆寫舊資料）" % exc, file=sys.stderr)
        return 1

    output = build_output(parsed)
    out_path = Path(args.out)
    old = {}
    if out_path.exists():
        try:
            old = json.loads(out_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            old = {}
    written = write_output(output, out_path, force=args.force)
    diff_path = out_path.parent.parent / ".last_diff.json"
    diff_path.unlink(missing_ok=True)
    entry = update_history(old, output, out_path.parent / "history.json")
    if entry and not entry.get("baseline"):
        # 給 notify_telegram.py 判斷「這次 run 有新異動」用，不進版控
        diff_path.write_text(
            json.dumps(entry, ensure_ascii=False), encoding="utf-8")
    if entry and not entry.get("baseline"):
        print("異動追蹤: 新增 %d、刪除 %d、價格異動 %d、折抵異動 %d、改名 %d"
              % (len(entry["added"]), len(entry["removed"]),
                 len(entry["price_changed"]), len(entry["discount_changed"]),
                 len(entry.get("renamed") or [])))
    diag = parsed["diagnostics"]
    print("報價日期: %s" % (parsed["quote_date"] or "(無)"))
    print("分類 %d、商品 %d、略過 $1 說明列 %d"
          % (diag["category_count"], diag["item_count"],
             diag["skipped_le1_total"]))
    print("JS 陣列找到: %s" % {
        k: len(v) for k, v in diag["arrays_found"].items()})
    print("價格與 cN 不一致: %d" % diag["price_mismatches"]["count"])
    mismatched = [s for s in diag["categories"] if s["count_match"] is False]
    if mismatched:
        print("警告: %d 個分類商品數與統計列不符: %s"
              % (len(mismatched),
                 [(s["id"], s["parsed"], s["expected"]) for s in mismatched]),
              file=sys.stderr)
    print("已寫入 %s" % args.out if written else "內容未變，未重寫 %s" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
