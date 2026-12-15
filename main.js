/* 德业荣的照片墙 · 交互
   1) 顶栏视图切换（作品集 / 关于我）
   2) 左上角方格按钮：排布方式切换（横幅 / 竖排 / 组图 / 详细信息）
   3) 横幅展开收起（点横幅或按钮 → 展开全部缩略图）
   4) 灯箱看大图（键盘 / 滑动 / 箭头）
   5) 图片防下载：禁拖拽、禁右键菜单
   6) 入场序列（IntersectionObserver，prefers-reduced-motion 下关闭）
*/
(function () {
  "use strict";

  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  document.documentElement.classList.add("booted");

  /* ---------- 1. 视图切换（作品集 / 关于我） ---------- */
  var tabs = [].slice.call(document.querySelectorAll(".tab"));
  var views = [].slice.call(document.querySelectorAll(".view"));

  function showView(name) {
    tabs.forEach(function (t) {
      var on = t.dataset.view === name;
      t.classList.toggle("is-on", on);
      t.setAttribute("aria-selected", on ? "true" : "false");
    });
    views.forEach(function (v) { v.classList.toggle("is-on", v.id === name); });
    window.scrollTo({ top: 0, behavior: reduced ? "auto" : "smooth" });
    observeAll();
  }

  tabs.forEach(function (tab) {
    tab.addEventListener("click", function () { showView(tab.dataset.view); });
  });

  /* ---------- 2. 排布方式：横幅 / 竖排 / 组图 / 详细信息 ---------- */
  var gridBtn = document.getElementById("gridBtn");
  var gridMenu = document.getElementById("gridMenu");
  var gmItems = [].slice.call(document.querySelectorAll(".gm-item"));

  function openMenu(open) {
    gridMenu.hidden = !open;
    gridBtn.setAttribute("aria-expanded", open ? "true" : "false");
  }

  gridBtn.addEventListener("click", function (e) {
    e.stopPropagation();
    openMenu(gridMenu.hidden);
  });

  document.addEventListener("click", function (e) {
    if (!gridMenu.hidden && !gridMenu.contains(e.target)) openMenu(false);
  });

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && !gridMenu.hidden) {
      openMenu(false);
      gridBtn.focus();
    }
  });

  var collections = [].slice.call(document.querySelectorAll(".collection"));

  /* 记住每张卡片的原始归属，便于切换排布时归位 */
  collections.forEach(function (col) {
    var list = col.querySelector(".cards");
    col._home = { list: list, cards: [].slice.call(list.children) };
  });

  /* 为每张卡片补上说明与元信息（只在缺失时补） */
  function decorate(col) {
    col._home.cards.forEach(function (card) {
      if (!card.querySelector(".card-desc")) {
        var d = document.createElement("p");
        d.className = "card-desc";
        d.textContent = card.dataset.desc || "";
        card.querySelector(".card-text").appendChild(d);
      }
      if (!card.querySelector(".card-meta")) {
        var dl = document.createElement("dl");
        dl.className = "card-meta";
        dl.innerHTML =
          "<div><dt>拍摄</dt><dd>" + (card.dataset.time || "") + "</dd></div>" +
          "<div><dt>器材</dt><dd>" + (card.dataset.device || "") + "</dd></div>" +
          "<div><dt>题材</dt><dd>" + (card.dataset.group || "") + "</dd></div>";
        card.appendChild(dl);
      }
    });
  }

  /* 竖排 / 详细信息：卡片按原顺序排在同一个列表里 */
  function layoutFlat(col) {
    var list = col._home.list;
    col._home.cards.forEach(function (card) { list.appendChild(card); });
    col.querySelectorAll(".group-block").forEach(function (b) { b.remove(); });
    list.style.display = "";
  }

  /* 组图：按题材分块 */
  function layoutGrouped(col) {
    layoutFlat(col);
    var list = col._home.list;
    var order = [];
    var buckets = {};

    col._home.cards.forEach(function (card) {
      var g = card.dataset.group || "其他";
      if (!buckets[g]) { buckets[g] = []; order.push(g); }
      buckets[g].push(card);
    });

    order.forEach(function (g) {
      var block = document.createElement("div");
      block.className = "group-block";

      var head = document.createElement("div");
      head.className = "group-head";
      head.innerHTML =
        "<h3 class=\"group-name\">" + g + "</h3>" +
        "<span class=\"group-count\">" + buckets[g].length + " 帧</span>";
      block.appendChild(head);

      var grid = document.createElement("ul");
      grid.className = "cards";
      buckets[g].forEach(function (card) { grid.appendChild(card); });
      block.appendChild(grid);

      list.parentNode.insertBefore(block, list);
    });

    list.style.display = "none";
  }

  function applyLayout(name) {
    document.body.dataset.layout = name;

    collections.forEach(function (col) {
      decorate(col);
      if (name === "group") layoutGrouped(col);
      else layoutFlat(col);

      /* 横幅模式下默认收起，其余排布直接展开 */
      var body = col.querySelector(".collection-body");
      if (name === "banner") {
        body.hidden = !col.querySelector(".banner").classList.contains("is-open");
      } else {
        body.hidden = false;
      }
    });

    observeAll();
  }

  gmItems.forEach(function (item) {
    item.addEventListener("click", function () {
      gmItems.forEach(function (i) {
        var on = i === item;
        i.classList.toggle("is-on", on);
        i.setAttribute("aria-checked", on ? "true" : "false");
      });
      applyLayout(item.dataset.layout);
      openMenu(false);
    });
  });

  /* ---------- 3. 横幅展开 / 收起 ---------- */
  collections.forEach(function (col) {
    var banner = col.querySelector(".banner");
    var body = col.querySelector(".collection-body");
    var cta = col.querySelector(".banner-cta");
    var ctaText = cta ? cta.querySelector(".banner-cta-text") : null;
    var total = col._home.cards.length;

    function toggle(force) {
      var open = force !== undefined ? force : !banner.classList.contains("is-open");
      banner.classList.toggle("is-open", open);
      banner.setAttribute("aria-expanded", open ? "true" : "false");
      if (document.body.dataset.layout === "banner") body.hidden = !open;
      if (ctaText) ctaText.textContent = open ? "收起" : "展开全部 " + total + " 张";
      if (open) observeAll();
    }

    banner.addEventListener("click", function (e) {
      if (e.target.closest(".banner-cta")) return;
      toggle();
    });

    banner.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); }
    });

    if (cta) cta.addEventListener("click", function (e) {
      e.stopPropagation();
      toggle();
    });

    if (ctaText) ctaText.textContent = "展开全部 " + total + " 张";
  });

  /* ---------- 4. 灯箱 ---------- */
  var box = document.getElementById("lightbox");
  var lbImg = document.getElementById("lbImg");
  var lbCap = document.getElementById("lbCap");
  var lbCount = document.getElementById("lbCount");
  var lbPrev = document.getElementById("lbPrev");
  var lbNext = document.getElementById("lbNext");
  var lbClose = document.getElementById("lbClose");
  var current = 0;
  var lastFocus = null;

  function activeCards() {
    var col = collections[0];
    return col ? col._home.cards : [];
  }

  function render(i) {
    var cards = activeCards();
    if (!cards.length) return;
    current = (i + cards.length) % cards.length;
    var el = cards[current];
    lbImg.src = el.dataset.src;
    lbImg.alt = el.dataset.title || "";
    lbCap.textContent = (el.dataset.title || "") + " · " + (el.dataset.time || "");
    lbCount.textContent = "第 " + (current + 1) + " 张 · 共 " + cards.length + " 张";
  }

  function open(i) {
    lastFocus = document.activeElement;
    render(i);
    box.hidden = false;
    document.body.style.overflow = "hidden";
    lbClose.focus();
  }

  function close() {
    box.hidden = true;
    document.body.style.overflow = "";
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }

  /* 卡片点击（事件委托，重排后依然有效） */
  document.addEventListener("click", function (e) {
    var card = e.target.closest ? e.target.closest(".card") : null;
    if (!card) return;
    var cards = activeCards();
    var idx = cards.indexOf(card);
    if (idx >= 0) open(idx);
  });

  [].slice.call(document.querySelectorAll(".card")).forEach(function (el) {
    el.setAttribute("tabindex", "0");
    el.setAttribute("role", "button");
    el.setAttribute("aria-label", "查看《" + (el.dataset.title || "") + "》大图");
  });

  lbPrev.addEventListener("click", function () { render(current - 1); });
  lbNext.addEventListener("click", function () { render(current + 1); });
  lbClose.addEventListener("click", close);
  box.addEventListener("click", function (e) {
    if (e.target === box || e.target.classList.contains("lb-figure")) close();
  });

  document.addEventListener("keydown", function (e) {
    if (!box.hidden) {
      if (e.key === "Escape") close();
      else if (e.key === "ArrowLeft") render(current - 1);
      else if (e.key === "ArrowRight") render(current + 1);
      return;
    }
    if (e.key === "Enter" || e.key === " ") {
      var card = document.activeElement;
      if (card && card.classList && card.classList.contains("card")) {
        e.preventDefault();
        var cards = activeCards();
        var idx = cards.indexOf(card);
        if (idx >= 0) open(idx);
      }
    }
  });

  /* 触摸左右滑动切换 */
  var touchX = null;
  box.addEventListener("touchstart", function (e) { touchX = e.changedTouches[0].clientX; }, { passive: true });
  box.addEventListener("touchend", function (e) {
    if (touchX === null) return;
    var dx = e.changedTouches[0].clientX - touchX;
    if (Math.abs(dx) > 45) render(current + (dx < 0 ? 1 : -1));
    touchX = null;
  }, { passive: true });

  /* ---------- 5. 图片防下载 ---------- */
  [].slice.call(document.images).forEach(function (img) { img.draggable = false; });

  document.addEventListener("dragstart", function (e) {
    var t = e.target;
    if (t && t.nodeName === "IMG") {
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.setData("text/plain", "");
    }
  });

  document.addEventListener("contextmenu", function (e) {
    var t = e.target;
    if (t && t.nodeName === "IMG") e.preventDefault();
  });

  /* ---------- 6. 入场序列 ---------- */
  var io = null;

  function observeAll() {
    var sel = ".view.is-on .page-title, .view.is-on .page-lede, .view.is-on .page-meta, " +
               ".view.is-on .banner-title, .view.is-on .banner-sub, .view.is-on .banner-strip, " +
               ".view.is-on .banner-cta, .view.is-on .card";
    if (!("IntersectionObserver" in window)) {
      [].slice.call(document.querySelectorAll(sel)).forEach(function (el) { el.classList.add("in"); });
      return;
    }
    var targets = [].slice.call(document.querySelectorAll(sel));
    targets.forEach(function (el, i) {
      el.classList.remove("in");
      el.style.transitionDelay = Math.min(8, i % 8) * 70 + "ms";
    });
    if (io) io.disconnect();
    io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting) {
          en.target.classList.add("in");
          io.unobserve(en.target);
        }
      });
    }, { threshold: 0.06, rootMargin: "0px 0px 120px 0px" });
    targets.forEach(function (el) { io.observe(el); });
  }

  /* ---------- 初始化 ---------- */
  applyLayout("banner");

  if (reduced) {
    [].slice.call(document.querySelectorAll(".page-title, .page-lede, .page-meta, .banner-title, .banner-sub, .banner-strip, .banner-cta, .card")).forEach(function (el) {
      el.classList.add("in");
    });
  } else {
    observeAll();
  }

  /* 直接带 hash 打开时切到对应视图 */
  var initial = (location.hash || "").replace("#", "");
  if (initial === "about") showView("about");
})();
