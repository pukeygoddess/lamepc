"use strict";
/* lamepc 報價異動追蹤頁：讀 history.json，列出近幾次報價更新的
   品項新增 / 刪除 / 價格異動 / 折抵異動。 */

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

if (typeof module !== "undefined" && module.exports) {
  module.exports = { parseSearch: parseSearch, matchesSearch: matchesSearch };
}

if (typeof document !== "undefined") {
  (function () {
    var entries = [];
    var typeFilter = "all";
    var els = {};
    ["meta", "search", "status", "error", "empty", "entries"].forEach(function (id) {
      els[id] = document.getElementById(id);
    });

    function fmt(n) { return Number(n).toLocaleString("zh-Hant-TW"); }
    function signed(n) { return (n > 0 ? "+" : "") + fmt(n); }

    var SECTIONS = [
      { key: "added", label: "新增品項", cls: "added" },
      { key: "removed", label: "刪除品項", cls: "removed" },
      { key: "price_changed", label: "價格異動", cls: "changed" },
      { key: "discount_changed", label: "折抵異動（任搭/酷幣）", cls: "discount" },
      { key: "renamed", label: "改名（同品項、同價）", cls: "renamed" }
    ];
    var ROW_CAP = 500;

    function priceCell(section, item) {
      if (section.key === "added") return "$" + fmt(item.price);
      if (section.key === "removed") return "原 $" + fmt(item.price);
      if (section.key === "renamed") return "$" + fmt(item.price);
      if (section.key === "discount_changed") {
        return "$" + fmt(item.price) + "，折抵 " +
          fmt(item.old_discount) + " → " + fmt(item.new_discount);
      }
      var arrow = item.diff > 0 ? "▲" : "▼";
      var pct = item.pct == null ? "" :
        "（" + (item.pct > 0 ? "+" : "") + item.pct + "%）";
      var text = "$" + fmt(item.old) + " → $" + fmt(item.new) +
        "　" + arrow + " " + signed(item.diff) + pct;
      if (item.old_discount !== item.new_discount) {
        text += "，折抵 " + fmt(item.old_discount) + " → " + fmt(item.new_discount);
      }
      return text;
    }

    function renderSection(entry, section, groups, expanded) {
      if (typeFilter !== "all" && typeFilter !== section.key) return null;
      var items = (entry[section.key] || []).filter(function (item) {
        return matchesSearch(item.catId + " " + item.catName + " " + item.name, groups);
      });
      if (!items.length) return null;

      var wrap = document.createElement("div");
      wrap.className = "hist-section";
      var head = document.createElement("h3");
      head.innerHTML = "";
      var badge = document.createElement("span");
      badge.className = "hist-badge " + section.cls;
      badge.textContent = section.label;
      head.appendChild(badge);
      head.appendChild(document.createTextNode(
        " " + fmt(items.length) + " 件" +
        (groups.length && items.length !== (entry[section.key] || []).length
          ? "（共 " + fmt(entry[section.key].length) + " 件符合搜尋）" : "")));
      wrap.appendChild(head);

      var table = document.createElement("table");
      table.className = "hist-table";
      var tbody = document.createElement("tbody");
      var shown = expanded ? items : items.slice(0, ROW_CAP);
      shown.forEach(function (item) {
        var tr = document.createElement("tr");
        var tdCat = document.createElement("td");
        tdCat.className = "cat-name";
        tdCat.textContent = item.catId + ". " + item.catName;
        var tdName = document.createElement("td");
        if (item.old_name && item.old_name !== item.name) {
          var oldName = document.createElement("div");
          oldName.className = "old-name";
          oldName.textContent = item.old_name;
          tdName.appendChild(oldName);
          var newName = document.createElement("div");
          newName.textContent = "→ " + item.name;
          tdName.appendChild(newName);
        } else {
          tdName.textContent = item.name;
        }
        if (section.key === "removed") tdName.className = "removed-name";
        var tdPrice = document.createElement("td");
        tdPrice.className = "num hist-price";
        tdPrice.textContent = priceCell(section, item);
        if (section.key === "price_changed") {
          tdPrice.classList.add(item.diff > 0 ? "up" : "down");
        }
        tr.appendChild(tdCat);
        tr.appendChild(tdName);
        tr.appendChild(tdPrice);
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      wrap.appendChild(table);

      if (!expanded && items.length > ROW_CAP) {
        var more = document.createElement("button");
        more.type = "button";
        more.textContent = "顯示全部 " + fmt(items.length) + " 件";
        more.addEventListener("click", function () {
          var full = renderSection(entry, section, groups, true);
          wrap.replaceWith(full);
        });
        wrap.appendChild(more);
      }
      return wrap;
    }

    function render() {
      var groups = parseSearch(els["search"].value);
      var container = els["entries"];
      container.textContent = "";
      var visibleEntries = 0;

      entries.forEach(function (entry, index) {
        var details = document.createElement("details");
        details.className = "hist-entry";
        var summary = document.createElement("summary");
        if (entry.baseline) {
          summary.textContent = "基準快照　報價日期：" + entry.quote_date +
            "　共 " + fmt(entry.total_items) + " 件（去重後）";
        } else {
          summary.textContent =
            "報價日期：" + entry.quote_date +
            "（上一版 " + (entry.prev_quote_date || "—") + "）　" +
            "新增 " + fmt(entry.added.length) +
            "・刪除 " + fmt(entry.removed.length) +
            "・價格異動 " + fmt(entry.price_changed.length) +
            "・折抵異動 " + fmt(entry.discount_changed.length) +
            "・改名 " + fmt((entry.renamed || []).length) +
            "　共 " + fmt(entry.total_items) + " 件";
        }
        details.appendChild(summary);

        var body = document.createElement("div");
        body.className = "hist-body";
        var fetched = document.createElement("p");
        fetched.className = "meta";
        fetched.textContent = "抓取時間：" + (entry.fetched_at || "—") +
          (entry.baseline
            ? "。這是追蹤起點，下一次報價更新起會列出與這份快照的差異。"
            : "");
        body.appendChild(fetched);

        var anySection = false;
        SECTIONS.forEach(function (section) {
          var node = renderSection(entry, section, groups, false);
          if (node) { body.appendChild(node); anySection = true; }
        });
        if (!entry.baseline && !anySection) {
          if (groups.length || typeFilter !== "all") return; /* 篩選後無符合，整筆隱藏 */
          var none = document.createElement("p");
          none.className = "meta";
          none.textContent = "這次更新沒有品項或價格異動。";
          body.appendChild(none);
        }
        if (entry.baseline && (groups.length || typeFilter !== "all")) return;
        details.appendChild(body);
        if (index === 0 || groups.length) details.open = true;
        container.appendChild(details);
        visibleEntries++;
      });

      els["status"].textContent = (groups.length || typeFilter !== "all")
        ? "篩選後顯示 " + visibleEntries + " 次更新紀錄。"
        : "";
    }

    document.querySelectorAll(".chip").forEach(function (chip) {
      chip.addEventListener("click", function () {
        document.querySelectorAll(".chip").forEach(function (c) {
          c.classList.remove("active");
        });
        chip.classList.add("active");
        typeFilter = chip.getAttribute("data-type");
        render();
      });
    });
    els["search"].addEventListener("input", render);

    fetch("history.json", { cache: "no-cache" })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      })
      .then(function (json) {
        entries = json.entries || [];
        if (!entries.length) {
          els["meta"].textContent = "";
          els["empty"].hidden = false;
          return;
        }
        var latest = entries[0];
        els["meta"].textContent =
          "共保留近 " + entries.length + " 次報價更新紀錄，最新報價日期：" +
          latest.quote_date + "。每小時自動抓價，報價日期有變才比對記錄。";
        render();
      })
      .catch(function (err) {
        els["meta"].textContent = "";
        els["error"].hidden = false;
        els["error"].textContent =
          "異動紀錄載入失敗（" + err.message + "）。請稍後重新整理。";
      });
  })();
}
