# -*- coding: utf-8 -*-
"""
德业荣的照片墙 · 本地构建脚本
------------------------------------------------
读 编辑区/站点配置.json → 裁切压缩照片 → 站点产物统一写入 assets/（主图、cards、thumbs、哈希命名的 css/js）
并生成 index.html（自动绕开 GitHub Pages 的缓存窗口）

用法：
    python 编辑区/生成网页.py            只生成，不提交
    python 编辑区/生成网页.py --publish  生成 + 提交 + 推送 + 等上线
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

Image = None
try:
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
except Exception as e:  # pragma: no cover
    print("[!] 缺少 Pillow，请先运行：pip install pillow")
    sys.exit(1)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 项目根 = 仓库根 = 站点根
EDIT = os.path.join(ROOT, "编辑区")
SITE = ROOT                        # 站点根 = 仓库根（GitHub Pages 发布的就是这里）
ASSETS = os.path.join(SITE, "assets")   # 全部站点静态产物：主图 + cards + thumbs + css/js
CONFIG = os.path.join(EDIT, "站点配置.json")
LIVE = "https://deyerong.github.io/"

# 设备型号 → 展示名（用于 EXIF 自动填充）
DEVICE_LABEL = {
    "vivo X500": "vivo X500 | ZEISS",
    "vivo X200s": "vivo X200s",
}


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- 工具

def read_config():
    with open(CONFIG, encoding="utf-8") as f:
        return json.load(f)


def resolve_source(src):
    """把配置里的『源』解析成绝对路径。找不到返回 None。

    支持的写法（按顺序尝试）：
      1) 绝对路径
      2) 相对项目根目录（编辑区的上一级）
      3) 相对项目根的 素材/ 目录
      4) 相对编辑区目录（编辑区/…）
    """
    if not src:
        return None
    src = src.replace("\\", "/").strip()

    cands = []
    if os.path.isabs(src):
        cands.append(src)
    else:
        parts = src.split("/")
        cands.append(os.path.join(ROOT, *parts))
        cands.append(os.path.join(ROOT, "素材", *parts))
        cands.append(os.path.join(EDIT, *parts))

    for p in cands:
        p = os.path.normpath(p)
        if os.path.isfile(p):
            return p
    return None


def exif_info(path):
    """从 EXIF 读拍摄时间与机型，读不到返回 (None, None)。"""
    try:
        from PIL import ExifTags
        ex = Image.open(path).getexif()
        model = ex.get(272)
        dto = None
        try:
            dto = ex.get_ifd(0x8769).get(0x9003)
        except Exception:
            pass
        if not dto:
            for k, v in ex.items():
                if ExifTags.TAGS.get(k) == "DateTimeOriginal":
                    dto = v
                    break
        t = None
        if dto:
            # "2026:12:03 01:05:51" -> "2026.12.03 01:05"
            m = re.match(r"(\d{4}):(\d{2}):(\d{2})\s+(\d{2}):(\d{2})", str(dto))
            if m:
                t = "%s.%s.%s %s:%s" % m.groups()
        return t, model
    except Exception:
        return None, None


def crop_to(im, ratio, fx=0.5, fy=0.5):
    """按比例裁切，fx/fy 为焦点（0~1）。"""
    w, h = im.size
    tw, th = (w, int(w / ratio)) if w / h > ratio else (int(h * ratio), h)
    if tw > w:
        tw, th = w, int(w / ratio)
    if th > h:
        tw, th = int(h * ratio), h
    cx, cy = fx * w, fy * h
    x0 = max(0, min(w - tw, int(cx - tw / 2)))
    y0 = max(0, min(h - th, int(cy - th / 2)))
    return im.crop((x0, y0, x0 + tw, y0 + th))


def square_crop(im, fx=0.5, fy=0.42):
    """正方形裁切（相纸里的方形缩略图）。"""
    w, h = im.size
    s = min(w, h)
    x0 = int((w - s) * fx)
    y0 = int((h - s) * fy)
    return im.crop((x0, y0, x0 + s, y0 + s))


def save_jpg(im, path, maxw=None, quality=82):
    im = im.convert("RGB")
    if maxw and im.width > maxw:
        im = im.resize((maxw, int(im.height * maxw / im.width)), Image.LANCZOS)
    im.save(path, quality=quality, optimize=True, progressive=True)
    return os.path.getsize(path) // 1024


RATIOS = {"16:9": 16 / 9, "4:5": 4 / 5, "1:1": 1.0, "3:2": 1.5, "9:16": 9 / 16}


def build_photo(p):
    """处理一张照片：主图 + cards + thumbs 全部写入 assets/。返回主图绝对路径。

    模式由 p['裁切'] 决定：
      fill（默认）—— 按 比例 裁切，画面会被切掉一部分
      fit          —— 完整保留画面，不裁（适合成片作品，角标/署名不会被切掉）
    """
    src = resolve_source(p.get("源"))
    if not src:
        # 原图找不到就直接复用已有的成品图，不报错
        existing = os.path.join(ASSETS, p["文件"])
        if os.path.isfile(existing):
            log("    = %-16s (原图缺失，沿用已有成品)" % p["文件"])
        else:
            log("    ! %-16s 原图缺失且无成品，跳过" % p["文件"])
        return None

    ratio = RATIOS.get(p.get("比例", "4:5"), 4 / 5)
    fx = float(p.get("横", 0.5))
    fy = float(p.get("纵", 0.5))
    maxw = int(p.get("主图宽", 1200))
    mode = p.get("裁切", "fill")

    im = Image.open(src)
    if mode == "fit":
        # 完整保留画面：只等比缩放
        main = im.convert("RGB")
    else:
        main = crop_to(im, ratio, fx, fy)
    main_path = os.path.join(ASSETS, p["文件"])
    kb = save_jpg(main, main_path, maxw)

    # cards：卡片用的完整构图版本（相纸上完整显示，不裁）
    # thumbs：胶片条缩略图，同样保留完整构图（缩略图小，裁切会破坏画面）
    card_dir = os.path.join(ASSETS, "cards")
    thumb_dir = os.path.join(ASSETS, "thumbs")
    os.makedirs(card_dir, exist_ok=True)
    os.makedirs(thumb_dir, exist_ok=True)

    if mode == "fit":
        save_jpg(main, os.path.join(card_dir, p["文件"]), int(p.get("卡片宽", 1200)), 84)
        save_jpg(main, os.path.join(thumb_dir, p["文件"]), 220, 80)
    else:
        sfx = float(p.get("方图横", 0.5))
        sfy = float(p.get("方图纵", 0.42))
        save_jpg(main, os.path.join(card_dir, p["文件"]), int(p.get("卡片宽", 1200)), 84)
        save_jpg(square_crop(main, sfx, sfy), os.path.join(thumb_dir, p["文件"]), 180, 80)

    # 时间 / 器材留空则从 EXIF 补（补全结果由 main 统一写回配置）

    log("  · %-16s %4dKB  %s" % (p["文件"], kb, p.get("标题", "")))
    return main_path


# ---------------------------------------------------------------- HTML 生成

def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def collection_html(col, idx):
    cid = col["id"]
    photos = col.get("照片", [])
    n = len(photos)
    month = col.get("年月", "")

    # 胶片缩略条：重复两遍做无缝循环
    strip = "\n".join(
        '            <img src="assets/thumbs/%s" alt="" draggable="false">'
        % esc(p["文件"]) for p in photos)
    strip = strip + "\n" + strip

    cards = []
    for i, p in enumerate(photos):
        alt = p.get("alt") or (p.get("说明") or p.get("标题") or "").rstrip("。")
        ratio = p.get("比例", "4:5")
        cards.append(
            '          <li class="card" data-src="assets/%s" data-title="%s" data-group="%s" '
            'data-time="%s" data-device="%s" data-desc="%s" data-ratio="%s" style="--i:%d">\n'
            '            <figure class="card-fig"><img src="assets/cards/%s" alt="%s" width="1200" height="900"></figure>'
            '<div class="card-text"><p class="card-title">%s</p></div>\n'
            '          </li>' % (
                esc(p["文件"]), esc(p.get("标题", "")), esc(p.get("题材", "其他")),
                esc(p.get("时间", "")), esc(p.get("器材", "")), esc(p.get("说明", "")),
                esc(ratio), i, esc(p["文件"]), esc(alt), esc(p.get("标题", ""))))

    return """    <section class="collection" id="col-%(cid)s" data-collection="%(cid)s">
      <header class="banner" id="banner-%(cid)s" role="button" tabindex="0" aria-expanded="false" aria-controls="body-%(cid)s">
        <span class="banner-date banner-date-l">%(month)s</span>
        <div class="banner-core">
          <h2 class="banner-title">%(title)s</h2>
          <p class="banner-sub">%(sub)s</p>
        </div>
        <span class="banner-date banner-date-r">%(month)s</span>
        <div class="banner-strip" aria-hidden="true">
          <div class="banner-strip-track">
%(strip)s
          </div>
        </div>
        <button type="button" class="banner-cta">
          <span class="banner-cta-text">展开全部 %(n)d 张</span><span aria-hidden="true">↓</span>
        </button>
      </header>

      <div class="collection-body" id="body-%(cid)s" hidden>
        <ul class="cards" id="cards-%(cid)s">
%(cards)s
        </ul>
      </div>
    </section>
""" % dict(cid=cid, month=esc(month), title=esc(col.get("标题", "")),
           sub=esc(col.get("副标题", "")), strip=strip, n=n,
           cards="\n".join(cards))


def build_html(cfg, css_name, js_name):
    site = cfg["站点"]
    about = cfg["关于我"]
    cols = cfg.get("照片集", [])
    total = sum(len(c.get("照片", [])) for c in cols)

    meta = site.get("首屏信息", "").replace("{总帧数}", str(total))
    title_lines = site.get("首屏标题", ["德业荣的", "照片墙"])
    title_html = "<br>".join(esc(t) for t in title_lines)

    facts = "\n".join(
        '          <div class="afact"><dt>%s</dt><dd>%s</dd></div>' % (esc(k), esc(v))
        for k, v in about.get("信息", []))

    paras = "\n".join(
        '        <p class="about-text">%s</p>' % esc(t) for t in about.get("正文", []))

    cols_html = "\n".join(collection_html(c, i) for i, c in enumerate(cols))

    first_img = ""
    for c in cols:
        if c.get("照片"):
            first_img = c["照片"][0]["文件"]
            break

    return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>%(title)s · 摄影集</title>
<meta name="description" content="%(desc)s">
<meta property="og:title" content="%(title)s">
<meta property="og:description" content="%(ogdesc)s">
<meta property="og:image" content="https://deyerong.github.io/assets/%(firstimg)s">
<link rel="icon" href="data:image/svg+xml,%%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%%3E%%3Crect width='32' height='32' fill='%%230d0c0b'/%%3E%%3Crect x='7' y='7' width='8' height='8' fill='%%23e9e9e5'/%%3E%%3Crect x='17' y='7' width='8' height='8' fill='%%23e9e9e5'/%%3E%%3Crect x='7' y='17' width='8' height='8' fill='%%23e9e9e5'/%%3E%%3Crect x='17' y='17' width='8' height='8' fill='%%23e9e9e5'/%%3E%%3C/svg%%3E">
<link rel="preconnect" href="https://api.fontshare.com">
<link rel="preconnect" href="https://cdn.fontshare.com" crossorigin>
<link href="https://api.fontshare.com/v2/css?f[]=playfair-display@500,600&display=swap" rel="stylesheet">
<link rel="stylesheet" href="assets/%(css)s">
<script>document.documentElement.classList.add("js");</script>
<noscript><style>.view{display:block!important}.collection-body{display:block!important}</style></noscript>
</head>
<body>

<div class="atmosphere" aria-hidden="true"><span class="glow-1"></span><span class="glow-2"></span></div>
<div class="grain" aria-hidden="true"></div>

<!-- ============ 固定顶栏 ============ -->
<header class="topbar">
  <!-- 左上角四方小格子：视图切换 -->
  <button type="button" class="grid-btn" id="gridBtn" aria-haspopup="true" aria-expanded="false" aria-controls="gridMenu" aria-label="切换排布方式">
    <span class="grid-btn-cell"></span><span class="grid-btn-cell"></span><span class="grid-btn-cell"></span><span class="grid-btn-cell"></span>
  </button>

  <a class="brand" href="#work">%(brand)s<span>的照片墙</span></a>

  <nav class="tabs" aria-label="视图切换">
    <button type="button" class="tab is-on" data-view="work" aria-selected="true" aria-controls="work">作品集</button>
    <button type="button" class="tab" data-view="about" aria-selected="false" aria-controls="about">关于我</button>
  </nav>

  <a class="toplink" href="%(github)s" target="_blank" rel="noopener">GitHub<span aria-hidden="true">↗</span></a>
  <a class="toplink toplink-share" href="%(share_files)s">分享文件</a>
</header>

<!-- 视图切换菜单 -->
<div class="grid-menu" id="gridMenu" role="menu" aria-label="排布方式" hidden>
  <button type="button" class="gm-item is-on" role="menuitemradio" aria-checked="true" data-layout="banner">
    <span class="gm-name">横幅</span><span class="gm-desc">一排标题，缩略图藏在条里</span>
  </button>
  <button type="button" class="gm-item" role="menuitemradio" aria-checked="false" data-layout="vertical">
    <span class="gm-name">竖排</span><span class="gm-desc">一张一张往下读</span>
  </button>
  <button type="button" class="gm-item" role="menuitemradio" aria-checked="false" data-layout="group">
    <span class="gm-name">组图</span><span class="gm-desc">按题材分组陈列</span>
  </button>
  <button type="button" class="gm-item" role="menuitemradio" aria-checked="false" data-layout="detail">
    <span class="gm-name">详细信息</span><span class="gm-desc">时间、器材、说明全列</span>
  </button>
</div>

<main>

  <!-- ============ 作品集 ============ -->
  <section class="view view-work is-on" id="work" aria-label="作品集">

    <div class="page-head">
      <h1 class="page-title">%(title_html)s</h1>
      <p class="page-lede">%(lede)s</p>
      <p class="page-meta">%(meta)s</p>
    </div>

    <!--
      照片集组件：新增一个照片集就复制整个 <section class="collection"> 块。
      横幅左右是拍摄年月，中间是本集名字，条内嵌胶片缩略图；点横幅展开全部缩略图。
    -->
%(cols)s

    <p class="page-foot">%(foot)s</p>
  </section>

  <!-- ============ 关于我 ============ -->
  <section class="view view-about" id="about" aria-label="关于我">
    <div class="about-grid">
      <figure class="about-photo">
        <img src="%(aboutimg)s" alt="deyerong 站在蓝色的墙前面" width="1200" height="1500">
        <figcaption>%(aboutcap)s</figcaption>
      </figure>

      <div class="about-body">
        <h2 class="about-title">%(abouttitle)s</h2>
        <p class="about-lead">%(aboutlead)s</p>
%(paras)s

        <dl class="about-facts">
%(facts)s
        </dl>
      </div>
    </div>
  </section>

</main>

<!-- ============ 灯箱 ============ -->
<div class="lightbox" id="lightbox" role="dialog" aria-modal="true" aria-label="照片查看" hidden>
  <button type="button" class="lb-close" id="lbClose" aria-label="关闭">×</button>
  <button type="button" class="lb-nav lb-prev" id="lbPrev" aria-label="上一张">‹</button>
  <figure class="lb-figure">
    <img id="lbImg" alt="" draggable="false">
    <figcaption id="lbCap"></figcaption>
  </figure>
  <button type="button" class="lb-nav lb-next" id="lbNext" aria-label="下一张">›</button>
  <p class="lb-count" id="lbCount" aria-live="polite"></p>
</div>

<script src="assets/%(js)s"></script>
</body>
</html>
""" % dict(
        title=esc(site.get("标题", "照片墙")),
        desc=esc(site.get("描述") or site.get("首屏导语", "")),
        ogdesc=esc(site.get("分享描述") or site.get("描述") or site.get("首屏导语", "")),
        brand=esc(site.get("标题", "照片墙").replace("的照片墙", "")),
        lede=esc(site.get("首屏导语", "")),
        meta=esc(meta),
        title_html=title_html,
        foot=esc(site.get("页脚", "")),
        github=esc(site.get("GitHub链接", "https://github.com/deyerong")),
        share_files=esc(site.get("分享文件链接", "share/files/")),
        cols=cols_html,
        aboutimg=esc(("assets/" + about.get("照片", "")) if about.get("照片") else ""),
        aboutcap=esc(about.get("照片说明", "")),
        abouttitle=esc(about.get("标题", "关于我")),
        aboutlead=esc(about.get("引子", "")),
        paras=paras,
        facts=facts,
        firstimg=esc(first_img),
        css=css_name,
        js=js_name,
    )


# ---------------------------------------------------------------- 发布

def publish_assets():
    """把 style.css / main.js 以内容哈希命名写进 assets/，并清理旧版本。"""
    css_src = os.path.join(EDIT, "style.css")
    js_src = os.path.join(EDIT, "main.js")

    css_bytes = open(css_src, "rb").read()
    js_bytes = open(js_src, "rb").read()
    css_hash = hashlib.md5(css_bytes).hexdigest()[:8]
    js_hash = hashlib.md5(js_bytes).hexdigest()[:8]

    css_name = "style.%s.css" % css_hash
    js_name = "main.%s.js" % js_hash

    os.makedirs(ASSETS, exist_ok=True)
    with open(os.path.join(ASSETS, css_name), "wb") as f:
        f.write(css_bytes)
    with open(os.path.join(ASSETS, js_name), "wb") as f:
        f.write(js_bytes)

    # 清理旧版本文件（只留当前的）
    for f in os.listdir(ASSETS):
        if re.fullmatch(r"style\.[0-9a-f]{8}\.css", f) and f != css_name:
            os.remove(os.path.join(ASSETS, f))
        if re.fullmatch(r"main\.[0-9a-f]{8}\.js", f) and f != js_name:
            os.remove(os.path.join(ASSETS, f))

    log("  样式 → %s" % css_name)
    log("  脚本 → %s" % js_name)
    return css_name, js_name


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def git_publish(message):
    log("")
    log("[3/4] 提交并推送")
    rc, out = run("git add -A", SITE)
    if rc != 0:
        log("  ! git add 失败：\n" + out)
        return False

    rc, out = run('git diff --cached --quiet', SITE)
    if rc == 0:
        log("  · 没有改动，无需提交")
        return True

    rc, out = run('git commit -m "%s"' % message, SITE)
    if rc != 0:
        log("  ! git commit 失败：\n" + out)
        return False
    log("  · 已提交：" + message)

    rc, out = run("git push origin main", SITE)
    if rc != 0:
        log("  ! git push 失败：\n" + out)
        return False
    log("  · 已推送到 GitHub")
    return True


def wait_live(css_name, timeout=300):
    log("")
    log("[4/4] 等待站点更新（GitHub Pages 通常 1-2 分钟）")
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            # 用默认 opener（走系统代理）。直连 GitHub 会 SSL 握手超时。
            html = urllib.request.urlopen(LIVE, timeout=15).read().decode("utf-8", "ignore")
            if css_name in html:
                log("  ✓ 站点已更新：%s" % LIVE)
                return True
        except Exception:
            pass
        time.sleep(10)
    log("  ! 等待超时。稍后刷新 %s 看看" % LIVE)
    return False


def cleanup_outputs(cfg):
    """删除配置里已不存在的旧产物，避免仓库里堆积无用文件。

    注意：关于我的人像（about-*.jpg）不参与照片集，不生成 cards/thumbs 版本。
    """
    live = set()
    for col in cfg.get("照片集", []):
        for p in col.get("照片", []):
            live.add(p["文件"])

    removed = 0
    keep_root = set(live)
    ap = cfg.get("关于我照片源")
    if ap:
        keep_root.add(ap["文件"])

    if os.path.isdir(ASSETS):
        # assets 根：保留照片集用图 + 人像
        for fn in os.listdir(ASSETS):
            if not fn.lower().endswith(".jpg"):
                continue
            full = os.path.join(ASSETS, fn)
            if not os.path.isfile(full):
                continue
            if fn not in keep_root:
                os.remove(full)
                removed += 1

        # assets/cards、assets/thumbs：只保留照片集用图
        for sub in ("cards", "thumbs"):
            d = os.path.join(ASSETS, sub)
            if not os.path.isdir(d):
                continue
            for fn in os.listdir(d):
                if fn.lower().endswith(".jpg") and fn not in live:
                    os.remove(os.path.join(d, fn))
                    removed += 1

    if removed:
        log("  清理了 %d 个不再使用的旧产物" % removed)


def main():
    publish = "--publish" in sys.argv
    only_preview = "--preview" in sys.argv

    log("[1/4] 读取配置")
    cfg = read_config()
    os.makedirs(ASSETS, exist_ok=True)

    log("")
    log("[2/4] 处理照片与生成网页")

    # 先做一次 EXIF 补全：时间与器材留空的条目自动从原图读取
    filled = 0
    for col in cfg.get("照片集", []):
        for p in col.get("照片", []):
            src = resolve_source(p.get("源"))
            if not src:
                continue
            t, model = exif_info(src)
            if not p.get("时间") and t:
                p["时间"] = t
                filled += 1
            if not p.get("器材") and model:
                p["器材"] = DEVICE_LABEL.get(str(model).strip(), str(model).strip())
    if filled:
        with open(CONFIG, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        log("  已从 EXIF 补全 %d 张照片的时间/器材，并写回配置" % filled)

    for col in cfg.get("照片集", []):
        log("  照片集「%s」" % col.get("标题", col.get("id")))
        for p in col.get("照片", []):
            build_photo(p)

    ap = cfg.get("关于我照片源")
    if ap:
        build_photo(ap)

    cleanup_outputs(cfg)

    css_name, js_name = publish_assets()
    html = build_html(cfg, css_name, js_name)
    with open(os.path.join(SITE, "index.html"), "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    log("  页面 → index.html")

    if only_preview:
        log("\n完成。本地预览：双击 本地预览.bat")
        return

    if not publish:
        log("\n完成（未提交）。加 --publish 可一并推送上线。")
        return

    msg = "更新：%s" % cfg["站点"].get("标题", "照片墙")
    if not git_publish(msg):
        sys.exit(1)
    wait_live(css_name)


if __name__ == "__main__":
    main()
