/* 这一帧哈尔滨 · 交互
   1) 顶栏视图切换（作品集 / 关于我）
   2) 相纸 → 灯箱看大图（键盘 / 滑动 / 箭头）
   3) 入场序列（IntersectionObserver，prefers-reduced-motion 下关闭）
*/
(function () {
  "use strict";

  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------- 1. 视图切换 ---------- */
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
    if (history.replaceState) history.replaceState(null, "", "#" + name);
    observeAll();
  }

  tabs.forEach(function (tab) {
    tab.addEventListener("click", function () { showView(tab.dataset.view); });
  });

  /* ---------- 2. 灯箱 ---------- */
  var shots = [].slice.call(document.querySelectorAll(".polaroid"));
  var box = document.getElementById("lightbox");
  var lbImg = document.getElementById("lbImg");
  var lbCap = document.getElementById("lbCap");
  var lbCount = document.getElementById("lbCount");
  var lbPrev = document.getElementById("lbPrev");
  var lbNext = document.getElementById("lbNext");
  var lbClose = document.getElementById("lbClose");
  var current = 0;
  var lastFocus = null;

  function render(i) {
    current = (i + shots.length) % shots.length;
    var el = shots[current];
    var img = el.querySelector("img");
    lbImg.src = el.dataset.src || img.src;
    lbImg.alt = img.alt;
    lbCap.textContent = el.dataset.cap || "";
    lbCount.textContent = "第 " + (current + 1) + " 张 · 共 " + shots.length + " 张";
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

  shots.forEach(function (el, i) {
    el.setAttribute("tabindex", "0");
    el.setAttribute("role", "button");
    el.setAttribute("aria-label", "查看《" + (el.dataset.cap || "") + "》大图");
    el.addEventListener("click", function () { open(i); });
    el.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(i); }
    });
  });

  lbPrev.addEventListener("click", function () { render(current - 1); });
  lbNext.addEventListener("click", function () { render(current + 1); });
  lbClose.addEventListener("click", close);
  box.addEventListener("click", function (e) {
    if (e.target === box || e.target.classList.contains("lb-figure")) close();
  });

  document.addEventListener("keydown", function (e) {
    if (box.hidden) return;
    if (e.key === "Escape") close();
    else if (e.key === "ArrowLeft") render(current - 1);
    else if (e.key === "ArrowRight") render(current + 1);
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

  /* ---------- 3. 入场序列 ---------- */
  var io = null;

  function observeAll() {
    if (!("IntersectionObserver" in window)) {
      [].slice.call(document.querySelectorAll(".masthead-title, .lede, .fact, .polaroid")).forEach(function (el) {
        el.classList.add("in");
      });
      return;
    }
    var targets = [].slice.call(document.querySelectorAll(".view.is-on .masthead-title, .view.is-on .lede, .view.is-on .fact, .view.is-on .polaroid"));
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
    }, { threshold: 0.08, rootMargin: "0px 0px 120px 0px" });
    targets.forEach(function (el) { io.observe(el); });
  }

  if (reduced) {
    [].slice.call(document.querySelectorAll(".masthead-title, .lede, .fact, .polaroid")).forEach(function (el) {
      el.classList.add("in");
    });
  } else {
    observeAll();
  }

  /* 直接带 hash 打开时切到对应视图 */
  var initial = (location.hash || "").replace("#", "");
  if (initial === "about") showView("about");
})();
