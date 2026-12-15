/* 这一帧哈尔滨 — 交互层
   1) 首屏胶片过片（滚动驱动）
   2) 作品相纸自动轮换 + 点击过片
   3) 各区入场序列
   全部尊重 prefers-reduced-motion
*/
(function () {
  "use strict";

  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var phone = window.matchMedia("(max-width: 760px)");

  /* ---------- 1. 首屏胶片：滚动过片 ---------- */
  var run = document.getElementById("heroRun");
  var track = document.getElementById("reelTrack");
  var clip = track ? track.parentElement : null;
  var FRAMES = 4;

  var frameH = 0, spacing = 0, cur = -1;

  function measure() {
    if (!clip) return;
    var w = clip.clientWidth;
    frameH = w * 9 / 16;
    var sliver = phone.matches ? 28 : 60;
    /* 让相邻帧在视口上下边缘各露出 sliver 像素 */
    spacing = clip.clientHeight / 2 - sliver + frameH / 2;
  }

  function goTo(step) {
    if (step === cur) return;
    cur = step;
    var imgs = track.children;
    for (var i = 0; i < imgs.length; i++) {
      var off = (i - step) * spacing;
      imgs[i].style.transform = "translateY(calc(-50% + " + off.toFixed(1) + "px))";
    }
  }

  function onScroll() {
    if (!run || !track) return;
    var rect = run.getBoundingClientRect();
    var total = rect.height - window.innerHeight;
    var p = total > 0 ? Math.min(1, Math.max(0, -rect.top / total)) : 0;
    var step = Math.min(FRAMES - 1, Math.floor(p * (FRAMES - 1) * 1.0001 + 0.0001));
    goTo(step);
  }

  if (run && track) {
    measure();
    goTo(0);
    var ticking = false;
    window.addEventListener("scroll", function () {
      if (ticking) return;
      ticking = true;
      requestAnimationFrame(function () { onScroll(); ticking = false; });
    }, { passive: true });
    window.addEventListener("resize", function () { measure(); onScroll(); });
  }

  /* ---------- 2. 作品相纸：自动轮换 + 点击过片 ---------- */
  var cf = document.getElementById("crossfade");
  var cfFrame = document.getElementById("cfFrame");
  if (cf && cfFrame) {
    var imgs = [].slice.call(cfFrame.querySelectorAll("img"));
    var caps = [].slice.call(cf.querySelectorAll(".cf-captions span"));
    var idx = 0, timer = null, HOLD = 3000;

    function show(n) {
      idx = (n + imgs.length) % imgs.length;
      imgs.forEach(function (im, i) { im.classList.toggle("on", i === idx); });
      caps.forEach(function (c, i) { c.classList.toggle("on", i === idx); });
    }

    function play() {
      if (reduced || timer) return;
      timer = setInterval(function () {
        if (!document.hidden) show(idx + 1);
      }, HOLD);
    }

    cfFrame.addEventListener("click", function () { show(idx + 1); resetTimer(); });
    cfFrame.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); show(idx + 1); resetTimer(); }
    });

    function resetTimer() {
      if (timer) { clearInterval(timer); timer = null; play(); }
    }

    play();
  }

  /* ---------- 3. 入场序列 ---------- */
  var revealSelectors = [
    ".gallery h2", ".gallery-note", ".cf",
    ".portrait", ".contact-lead", ".contact-handle", ".contact-meta"
  ];
  var targets = [];
  revealSelectors.forEach(function (sel) {
    [].slice.call(document.querySelectorAll(sel)).forEach(function (el) { targets.push(el); });
  });

  if (reduced || !("IntersectionObserver" in window)) {
    targets.forEach(function (el) { el.classList.add("in"); });
  } else {
    targets.forEach(function (el, i) {
      el.classList.add("reveal");
      el.style.transitionDelay = ((i % 3) * 80) + "ms";
    });
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting) {
          en.target.classList.add("in");
          io.unobserve(en.target);
        }
      });
    }, { threshold: 0, rootMargin: "0px 0px 300px 0px" });
    targets.forEach(function (el) { io.observe(el); });
    /* 兜底：任何情况下内容都不能被入口动画藏住 */
    setTimeout(function () {
      targets.forEach(function (el) { el.classList.add("in"); });
    }, 1800);
  }
})();
