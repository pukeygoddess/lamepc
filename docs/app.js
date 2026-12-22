"use strict";
/* lamepc 乾淨估價頁前端。純函式（computeTotals / installment / 搜尋）
   可被 node require 測試；DOM 邏輯只在瀏覽器執行。 */

var INSTALLMENT_RATES = { 3: 0.97, 6: 0.96, 12: 0.935, 24: 0.89 };

/* 分期每期金額：round(round(優惠價 / r) / 期數)，照原價屋官方公式。 */
function installment(amount, periods) {
  var r = INSTALLMENT_RATES[periods];
  if (!r || !amount) return 0;
  return Math.round(Math.round(amount / r) / periods);
}

/* selections: [{catId, price, discount, watt, qty}]
   含稅價 = Σ單價×數量
   省 = Σ折抵×數量；例外：整張單只有 1 件、且是主機板(5)或顯卡(12)時不折
   優惠價 = 含稅價 − 省；耗電 = Σwatt×數量（估算下限） */
function computeTotals(selections) {
  var tax = 0, save = 0, watt = 0, pieces = 0;
  selections.forEach(function (s) {
    tax += s.price * s.qty;
    save += (s.discount || 0) * s.qty;
    watt += (s.watt || 0) * s.qty;
    pieces += s.qty;
  });
  if (pieces === 1 && selections.length === 1 &&
      (selections[0].catId === 5 || selections[0].catId === 12)) {
    save = 0;
  }
  return { tax: tax, save: save, final: tax - save, watt: watt, pieces: pieces };
}

/* 搜尋語法：空白 = AND，| = OR。回傳 OR 群組陣列，每組是 AND 詞陣列。 */
function parseSearch(query) {
  return String(query || "")
    .split("|")
    .map(function (group) {
      return group.trim().toLowerCase().split(/\s+/).filter(Boolean);
    })
    .filter(function (group) { return group.length > 0; });
}

function matchesSearch(text, groups) {
  if (!groups.length) return true;
  var haystack = String(text).toLowerCase();
  return groups.some(function (group) {
    return group.every(function (term) { return haystack.indexOf(term) !== -1; });
  });
}

/* 全站搜尋結果（給搜尋 popup 用）：跨分類找符合品項，
   品名全符合排最前、部分符合其次、只符合分類/群組名最後；
   同分類同品名（特價區與品牌群組重複）只留一件。
   回傳 {total, results:[{catId, catName, group, item}]}，results 上限 limit。 */
function searchResults(data, query, limit) {
  var groups = parseSearch(query);
  if (!data || !groups.length) return { total: 0, results: [] };
  var terms = [];
  groups.forEach(function (g) { terms = terms.concat(g); });
  var seen = {};
  var scored = [];
  data.categories.forEach(function (cat) {
    cat.groups.forEach(function (group) {
      group.items.forEach(function (item) {
        if (!matchesSearch(cat.name + " " + group.label + " " + item.name, groups)) return;
        var key = cat.id + "\n" + item.name;
        if (seen[key]) return;
        seen[key] = true;
        var nameLower = item.name.toLowerCase();
        var inName = terms.filter(function (t) {
          return nameLower.indexOf(t) !== -1;
        }).length;
        var catLower = cat.name.toLowerCase();
        var inCat = terms.every(function (t) {
          return catLower.indexOf(t) !== -1;
        });
        /* 搜分類名（如 cpu）先給該分類；品名全符合其次。
           整機/筆電/套裝（分類 1-3）排在零件分類之後，
           免得搜型號先跳出一堆整機；同分時品名短的較像本體。 */
        var score = inCat ? -1 : (inName === terms.length ? 0 : (inName > 0 ? 1 : 2));
        scored.push({
          score: score, whole: cat.id <= 3 ? 1 : 0,
          nameLen: item.name.length, catId: cat.id, catName: cat.name,
          group: group.label || "", item: item
        });
      });
    });
  });
  scored.sort(function (a, b) {
    return a.score - b.score || a.whole - b.whole ||
      a.nameLen - b.nameLen || a.catId - b.catId;
  });
  return {
    total: scored.length,
    results: scored.slice(0, limit || 60).map(function (r) {
      return { catId: r.catId, catName: r.catName, group: r.group, item: r.item };
    })
  };
}

/* 分享連結：[[分類id, 品名, 數量], ...] → base64url(UTF-8 JSON) */
function encodeShare(rows) {
  var bytes = new TextEncoder().encode(JSON.stringify(rows));
  var binary = "";
  bytes.forEach(function (b) { binary += String.fromCharCode(b); });
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function decodeShare(text) {
  var base64 = String(text).replace(/-/g, "+").replace(/_/g, "/");
  while (base64.length % 4) base64 += "=";
  var binary = atob(base64);
  var bytes = new Uint8Array(binary.length);
  for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return JSON.parse(new TextDecoder().decode(bytes));
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    INSTALLMENT_RATES: INSTALLMENT_RATES,
    installment: installment,
    computeTotals: computeTotals,
    parseSearch: parseSearch,
    matchesSearch: matchesSearch,
    searchResults: searchResults,
    encodeShare: encodeShare,
    decodeShare: decodeShare
  };
}

/* ------------------------------------------------------------------ */
/* 以下為瀏覽器 DOM 邏輯                                                */
/* ------------------------------------------------------------------ */
if (typeof document !== "undefined") {
  (function () {
    var data = null;
    /* selections: Map catId -> {name, qty, item} */
    var selections = new Map();
    var els = {};
    ["meta", "stale", "search", "search-popup", "only-selected", "clear-all", "copy-link",
     "bring-to-coolpc", "status", "error", "empty", "quote-table", "rows",
     "totals", "total-tax", "total-save", "total-final", "total-watt",
     "installments"].forEach(function (id) {
      els[id] = document.getElementById(id);
    });

    function fmt(n) { return Number(n).toLocaleString("zh-Hant-TW"); }
    function setStatus(text) { els["status"].textContent = text || ""; }

    function findItem(cat, name) {
      for (var g = 0; g < cat.groups.length; g++) {
        var items = cat.groups[g].items;
        for (var i = 0; i < items.length; i++) {
          if (items[i].name === name) return items[i];
        }
      }
      return null;
    }

    function optionLabel(item) {
      var label = item.name + "，$" + fmt(item.price);
      if (item.list_price) label += "（原 $" + fmt(item.list_price) + "）";
      if (item.flags && item.flags.length) label += " 【" + item.flags.join(" ") + "】";
      return label;
    }

    function buildSelect(cat, groups) {
      var select = document.createElement("select");
      select.className = "item-select";
      select.setAttribute("aria-label", cat.name + " 品名");
      var placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = "— 未選 —";
      select.appendChild(placeholder);

      var selected = selections.get(cat.id);
      var selectedShown = false;
      cat.groups.forEach(function (group) {
        var matched = group.items.filter(function (item) {
          return matchesSearch(cat.name + " " + group.label + " " + item.name, groups);
        });
        if (!matched.length) return;
        var optgroup = document.createElement("optgroup");
        optgroup.label = group.label || cat.name;
        matched.forEach(function (item) {
          var option = document.createElement("option");
          option.value = item.name;
          option.textContent = optionLabel(item);
          if (selected && selected.name === item.name && !selectedShown) {
            option.selected = true;
            selectedShown = true;
          }
          optgroup.appendChild(option);
        });
        select.appendChild(optgroup);
      });
      /* 已選品項被搜尋過濾掉時，仍保留顯示，避免選取狀態消失 */
      if (selected && !selectedShown) {
        var keep = document.createElement("option");
        keep.value = selected.name;
        keep.textContent = optionLabel(selected.item) + "（不符合目前搜尋）";
        keep.selected = true;
        select.appendChild(keep);
      }
      select.addEventListener("change", function () {
        if (!select.value) {
          selections.delete(cat.id);
        } else {
          var item = findItem(cat, select.value);
          var prev = selections.get(cat.id);
          selections.set(cat.id, {
            name: select.value,
            qty: prev ? prev.qty : 1,
            item: item
          });
        }
        render();
      });
      return select;
    }

    function render() {
      if (!data) return;
      var groups = parseSearch(els["search"].value);
      var onlySelected = els["only-selected"].checked;
      var tbody = els["rows"];
      tbody.textContent = "";

      data.categories.forEach(function (cat) {
        var selected = selections.get(cat.id);
        if (onlySelected && !selected) return;
        var tr = document.createElement("tr");
        tr.id = "row-cat-" + cat.id;

        var tdCat = document.createElement("td");
        tdCat.className = "cat-name";
        tdCat.textContent = cat.id + ". " + cat.name;
        tr.appendChild(tdCat);

        var tdItem = document.createElement("td");
        tdItem.appendChild(buildSelect(cat, groups));
        if (selected && selected.item.flags && selected.item.flags.length) {
          var badges = document.createElement("div");
          badges.className = "badges";
          selected.item.flags.forEach(function (flag) {
            var badge = document.createElement("span");
            badge.className = "badge";
            badge.textContent = flag;
            badges.appendChild(badge);
          });
          tdItem.appendChild(badges);
        }
        tr.appendChild(tdItem);

        var tdQty = document.createElement("td");
        var qty = document.createElement("select");
        qty.setAttribute("aria-label", cat.name + " 數量");
        for (var q = 1; q <= 10; q++) {
          var qo = document.createElement("option");
          qo.value = String(q);
          qo.textContent = String(q);
          if (selected && selected.qty === q) qo.selected = true;
          qty.appendChild(qo);
        }
        qty.disabled = !selected;
        qty.addEventListener("change", function () {
          var sel = selections.get(cat.id);
          if (sel) sel.qty = parseInt(qty.value, 10);
          render();
        });
        tdQty.appendChild(qty);
        tr.appendChild(tdQty);

        var tdPrice = document.createElement("td");
        tdPrice.className = "num";
        tdPrice.textContent = selected ? fmt(selected.item.price) : "";
        tr.appendChild(tdPrice);

        var tdSubtotal = document.createElement("td");
        tdSubtotal.className = "num";
        tdSubtotal.textContent = selected
          ? fmt(selected.item.price * selected.qty) : "";
        tr.appendChild(tdSubtotal);

        var tdClear = document.createElement("td");
        if (selected) {
          var clear = document.createElement("button");
          clear.type = "button";
          clear.className = "clear-btn";
          clear.title = "清除" + cat.name;
          clear.setAttribute("aria-label", "清除" + cat.name);
          clear.innerHTML =
            '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" ' +
            'fill="none" stroke="currentColor" stroke-width="2" ' +
            'stroke-linecap="round" stroke-linejoin="round">' +
            '<path d="M3 6h18"/><path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"/>' +
            '<path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>' +
            '<path d="M10 11v6"/><path d="M14 11v6"/></svg>';
          clear.addEventListener("click", function () {
            selections.delete(cat.id);
            render();
          });
          tdClear.appendChild(clear);
        }
        tr.appendChild(tdClear);
        tbody.appendChild(tr);
      });

      var rows = [];
      selections.forEach(function (sel, catId) {
        rows.push({
          catId: catId,
          price: sel.item.price,
          discount: sel.item.discount || 0,
          watt: sel.item.watt || 0,
          qty: sel.qty
        });
      });
      var totals = computeTotals(rows);
      els["total-tax"].textContent = fmt(totals.tax);
      els["total-save"].textContent = fmt(totals.save);
      els["total-final"].textContent = fmt(totals.final);
      els["total-watt"].textContent = fmt(totals.watt);
      els["installments"].textContent = [3, 6, 12, 24].map(function (p) {
        return p + " 期每期 " + fmt(installment(totals.final, p)) + " 元";
      }).join("　");
    }

    function shareRows() {
      var rows = [];
      selections.forEach(function (sel, catId) {
        rows.push([catId, sel.name, sel.qty]);
      });
      rows.sort(function (a, b) { return a[0] - b[0]; });
      return rows;
    }

    function restoreFromHash() {
      if (!location.hash || location.hash.length < 2) return;
      try {
        var rows = decodeShare(location.hash.slice(1));
        var missing = [];
        rows.forEach(function (row) {
          var cat = data.categories.find(function (c) { return c.id === row[0]; });
          if (!cat) { missing.push(row[1]); return; }
          var item = findItem(cat, row[1]);
          if (!item) { missing.push(row[1]); return; }
          selections.set(cat.id, {
            name: row[1],
            qty: Math.min(10, Math.max(1, parseInt(row[2], 10) || 1)),
            item: item
          });
        });
        if (missing.length) {
          setStatus("分享連結中有 " + missing.length +
            " 件目前報價找不到（可能已下架），已略過：" + missing.join("、"));
        }
      } catch (err) {
        setStatus("分享連結格式無法解析，已忽略。");
      }
    }

    /* ---- 搜尋 popup：打字即列出符合品項，點了直接選入該分類 ---- */
    if (!els["search-popup"]) {
      /* 舊版 index.html 被快取、沒有 popup 容器時，自己補一個 */
      var popupEl = document.createElement("div");
      popupEl.id = "search-popup";
      popupEl.className = "search-popup";
      popupEl.setAttribute("role", "listbox");
      popupEl.hidden = true;
      els["search"].parentNode.appendChild(popupEl);
      els["search-popup"] = popupEl;
    }
    var popupResults = [];
    var popupActive = -1;

    function closePopup() {
      els["search-popup"].hidden = true;
      els["search"].setAttribute("aria-expanded", "false");
      popupResults = [];
      popupActive = -1;
    }

    function setPopupActive(index) {
      var items = els["search-popup"].querySelectorAll(".popup-item");
      if (!items.length) return;
      popupActive = (index + items.length) % items.length;
      items.forEach(function (el, i) {
        el.classList.toggle("active", i === popupActive);
        if (i === popupActive) el.scrollIntoView({ block: "nearest" });
      });
    }

    function pickResult(result) {
      var cat = data.categories.find(function (c) { return c.id === result.catId; });
      if (!cat) return;
      var prev = selections.get(cat.id);
      selections.set(cat.id, {
        name: result.item.name,
        qty: prev ? prev.qty : 1,
        item: result.item
      });
      closePopup();
      els["search"].value = "";
      render();
      setStatus("已選入 " + cat.id + ". " + cat.name + "：" +
        result.item.name + "，$" + fmt(result.item.price) +
        (prev && prev.name !== result.item.name ? "（取代原本選的品項）" : ""));
      var row = document.getElementById("row-cat-" + cat.id);
      if (row) {
        row.scrollIntoView({ behavior: "smooth", block: "center" });
        row.classList.add("flash");
        setTimeout(function () { row.classList.remove("flash"); }, 1600);
      }
    }

    function updatePopup() {
      var query = els["search"].value.trim();
      if (!data || !query) { closePopup(); return; }
      var found = searchResults(data, query, 60);
      popupResults = found.results;
      popupActive = -1;
      var popup = els["search-popup"];
      popup.textContent = "";
      var head = document.createElement("div");
      head.className = "popup-head";
      head.textContent = found.total
        ? "符合 " + fmt(found.total) + " 件" +
          (found.total > found.results.length
            ? "，先顯示前 " + found.results.length + " 件，可再加關鍵字縮小範圍"
            : "") + "。點品項直接選入，↑↓ + Enter 也可。"
        : "";
      if (found.total) popup.appendChild(head);
      if (!found.results.length) {
        var empty = document.createElement("div");
        empty.className = "popup-empty";
        empty.textContent = "沒有符合「" + query + "」的品項。";
        popup.appendChild(empty);
      }
      var lastCat = null;
      found.results.forEach(function (result, index) {
        if (result.catId !== lastCat) {
          lastCat = result.catId;
          var catHead = document.createElement("div");
          catHead.className = "popup-cat";
          catHead.textContent = result.catId + ". " + result.catName +
            (result.group ? " — " + result.group : "");
          popup.appendChild(catHead);
        }
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "popup-item";
        btn.setAttribute("role", "option");
        var name = document.createElement("span");
        name.className = "p-name";
        name.textContent = result.item.name;
        if (result.item.flags && result.item.flags.length) {
          var flags = document.createElement("span");
          flags.className = "p-flags";
          flags.textContent = " 【" + result.item.flags.join(" ") + "】";
          name.appendChild(flags);
        }
        var price = document.createElement("span");
        price.className = "p-price";
        price.textContent = "$" + fmt(result.item.price) +
          (result.item.list_price ? "（原 $" + fmt(result.item.list_price) + "）" : "");
        btn.appendChild(name);
        btn.appendChild(price);
        btn.addEventListener("mousedown", function (ev) {
          ev.preventDefault(); /* 避免搜尋框先 blur 把 popup 關掉 */
          pickResult(result);
        });
        btn.addEventListener("mouseenter", function () { setPopupActive(index); });
        popup.appendChild(btn);
      });
      popup.hidden = false;
      els["search"].setAttribute("aria-expanded", "true");
    }

    els["search"].addEventListener("input", function () {
      render();       /* 表格下拉同步過濾，方便對照 */
      updatePopup();  /* 同時跳出結果清單可直接點選 */
    });
    els["search"].addEventListener("focus", updatePopup);
    els["search"].addEventListener("keydown", function (ev) {
      if (els["search-popup"].hidden) return;
      if (ev.key === "ArrowDown") {
        ev.preventDefault(); setPopupActive(popupActive + 1);
      } else if (ev.key === "ArrowUp") {
        ev.preventDefault(); setPopupActive(popupActive - 1);
      } else if (ev.key === "Enter" && popupActive >= 0 && popupResults[popupActive]) {
        ev.preventDefault(); pickResult(popupResults[popupActive]);
      } else if (ev.key === "Escape") {
        closePopup();
      }
    });
    document.addEventListener("mousedown", function (ev) {
      if (!ev.target.closest || !ev.target.closest(".search-wrap")) closePopup();
    });
    els["only-selected"].addEventListener("change", render);
    els["clear-all"].addEventListener("click", function () {
      selections.clear();
      history.replaceState(null, "", location.pathname + location.search);
      setStatus("");
      render();
    });
    els["copy-link"].addEventListener("click", function () {
      var rows = shareRows();
      if (!rows.length) { setStatus("還沒選任何品項，先選幾件再複製連結。"); return; }
      var url = location.origin + location.pathname + "#" + encodeShare(rows);
      history.replaceState(null, "", url);
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(url).then(
          function () { setStatus("分享連結已複製。"); },
          function () { setStatus("複製失敗，連結已更新在網址列，可手動複製。"); });
      } else {
        setStatus("連結已更新在網址列，可手動複製。");
      }
    });
    els["bring-to-coolpc"].addEventListener("click", function () {
      var rows = shareRows();
      if (!rows.length) { setStatus("還沒選任何品項，先選幾件再帶到原價屋。"); return; }
      var form = document.createElement("form");
      form.method = "post";
      form.action = "https://www.coolpc.com.tw/evaluate.php";
      form.target = "_blank";
      form.acceptCharset = "big5";
      var iname = document.createElement("input");
      iname.type = "hidden";
      iname.name = "iname";
      iname.value = rows.map(function (r) { return "<>" + r[1]; }).join("");
      var icnt = document.createElement("input");
      icnt.type = "hidden";
      icnt.name = "icnt";
      icnt.value = rows.map(function (r) { return "<>" + r[2]; }).join("");
      form.appendChild(iname);
      form.appendChild(icnt);
      document.body.appendChild(form);
      form.submit();
      form.remove();
      setStatus("已在新分頁開啟原價屋估價頁（以官方現價計，不會直接下單）。");
    });

    fetch("data.json", { cache: "no-cache" })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      })
      .then(function (json) {
        data = json;
        if (!data.categories || !data.categories.length) {
          els["meta"].textContent = "尚無報價快照。";
          els["empty"].hidden = false;
          return;
        }
        var itemCount = 0;
        data.categories.forEach(function (cat) {
          cat.groups.forEach(function (g) { itemCount += g.items.length; });
        });
        els["meta"].textContent =
          "報價日期：" + (data.quote_date || "（未知）") +
          "　抓取時間：" + (data.fetched_at || "（未知）") +
          "　共 " + data.categories.length + " 分類、" + fmt(itemCount) + " 件商品";
        var fetched = Date.parse(data.fetched_at || "");
        if (!isNaN(fetched) && Date.now() - fetched > 24 * 60 * 60 * 1000) {
          els["stale"].hidden = false;
          els["stale"].textContent =
            "提醒：這份報價快照已超過 24 小時未更新，價格可能已變動，請以原價屋官方頁為準。";
        }
        els["quote-table"].hidden = false;
        els["totals"].hidden = false;
        restoreFromHash();
        render();
      })
      .catch(function (err) {
        els["meta"].textContent = "";
        els["error"].hidden = false;
        els["error"].textContent =
          "報價資料載入失敗（" + err.message + "）。請稍後重新整理，" +
          "或直接到原價屋官方估價頁查詢。";
      });
  })();
}
