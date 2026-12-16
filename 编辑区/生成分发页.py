# -*- coding: utf-8 -*-
"""生成「专属分发页」：给指定接收人一份带密钥锁 + 设备绑定 + 像素水印的静态页面。

产出目录：<项目根>/share/<token>/
  index.html      —— 复用主页外观，但图片换成烧好水印的版本，前面加一道密钥门
  *.jpg           —— 烧好水印的主图
  cards/ thumbs/  —— 烧好水印的方图与小图

安全模型（纯静态，零后端）：
  1. 密钥校验    —— 页面里只存 PBKDF2(密钥, 盐, 200000) 的哈希，暴力破解成本极高
  2. 设备绑定    —— 首次访问时页面算出「设备码」，需由作者把它加进白名单；
                    之后换一台设备，即使有密钥也会被拒（设备码不在白名单里）
  3. 溯源水印    —— 接收人姓名 / 用途 / 日期 / 专属编号烧进像素，截图也带着

密钥明文只存在本地 配置/分发配置.json（已 gitignore），不会上传到 GitHub。
"""
import base64
import hashlib
import json
import os
import re
import secrets
import string
import sys

from PIL import Image, ImageDraw, ImageFont

Image.MAX_IMAGE_PIXELS = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDIT = os.path.join(ROOT, "编辑区")
SITE = ROOT
OUT = os.path.join(ROOT, "share", "photos")   # 照片分发页；PDF 分享入口在 share/index.html
CONF = os.path.join(EDIT, "分发配置.json")
SITE_CONF = os.path.join(EDIT, "站点配置.json")

PBKDF2_ITER = 200000
TOKEN_LEN = 16
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 去掉容易混淆的 I O 0 1


# ------------------------------------------------------------------ 工具

def log(msg):
    print(msg, flush=True)


def esc(s):
    """HTML 转义。"""
    return (str(s if s is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def rand_token(n=TOKEN_LEN):
    """生成人类可抄的随机 token（Base32 变体，无混淆字符）。"""
    return "".join(secrets.choice(_ALPHABET) for _ in range(n))


def rand_secret(n=20):
    """生成密钥明文。"""
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(n))


def pbkdf2_hex(password, salt_hex, iterations=PBKDF2_ITER):
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), iterations
    ).hex()


def read_json(path, default=None):
    if not os.path.isfile(path):
        return default if default is not None else {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def font_path():
    """找一个能显示中文的字体。"""
    for name in ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc"):
        p = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", name)
        if os.path.isfile(p):
            return p
    return None


def load_font(size):
    p = font_path()
    if p:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            pass
    return ImageFont.load_default()


# ------------------------------------------------------------------ 水印

def watermark_text_lines(rec):
    """生成水印文字（可多行）。"""
    who = rec.get("姓名") or "专用"
    use = rec.get("用途") or "仅供本人查看"
    code = rec.get("编号") or rec.get("id") or ""
    date = rec.get("日期") or ""
    line1 = "%s · %s" % (who, use)
    line2 = "%s · %s" % (date, ("编号 " + code) if code else "")
    return [line1, line2]


def burn_watermark(src, dst, rec, maxw=None, quality=82, scale=1.0):
    """把水印烧进像素。

    做法：单独画一层半透明文字 → 旋转 30° → 中心裁回原尺寸 → alpha 合成。
    文字放在左下与右下两处，避开右上/右下角的作品角标。
    """
    im = Image.open(src)
    if im.mode != "RGB":
        im = im.convert("RGB")
    if maxw and im.width > maxw:
        h = int(im.height * maxw / im.width)
        im = im.resize((maxw, h), Image.LANCZOS)

    W, H = im.size
    base = max(13, int(min(W, H) * 0.032 * scale))
    font = load_font(base)
    small = load_font(int(base * 0.8))

    lines = watermark_text_lines(rec)
    # 水印层画在比原图更大的画布上，旋转后仍能覆盖四角
    pad = int(max(W, H) * 0.55)
    layer = Image.new("RGBA", (W + pad, H + pad), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    # 铺满整张画布：多行文字按斜向网格排布
    step_x = int(base * 32)
    step_y = int(base * 13)
    lh = int(base * 2.4)
    y = int(pad * 0.15)
    while y < H + pad:
        x = int(-pad * 0.4)
        while x < W + pad:
            for i, ln in enumerate(lines):
                alpha = 62 if i == 0 else 46
                d.text((x, y + i * lh), ln, font=font if i == 0 else small,
                       fill=(255, 255, 255, alpha))
                d.text((x + 1, y + i * lh + 1), ln, font=font if i == 0 else small,
                       fill=(0, 0, 0, alpha + 40))
            x += step_x
        y += step_y

    layer = layer.rotate(-30, resample=Image.BICUBIC, expand=False)
    layer = layer.crop((pad, pad, pad + W, pad + H))

    out = Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")

    # 右下角一个更清晰的实心标记（比平铺水印更容易在截图里辨认）
    tag = " · ".join([x for x in [rec.get("姓名"), rec.get("编号")] if x])
    if tag:
        tf = load_font(max(14, int(base * 1.15)))
        tb = ImageDraw.Draw(out)
        bbox = tb.textbbox((0, 0), tag, font=tf)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        px, py = W - tw - int(base * 1.6), H - th - int(base * 2.6)
        tb.rectangle([px - int(base * 0.6), py - int(base * 0.4),
                      px + tw + int(base * 0.6), py + th + int(base * 0.9)],
                     fill=(0, 0, 0, 108))
        tb.text((px, py), tag, font=tf, fill=(255, 255, 255, 225))

    os.makedirs(os.path.dirname(dst), exist_ok=True)
    out.save(dst, "JPEG", quality=quality, optimize=True, progressive=True)
    return out.size


# ------------------------------------------------------------------ 门禁脚本

GATE_JS = r"""
(function () {
  var G = window.__GATE__;
  var overlay = document.getElementById('gate');
  var form = document.getElementById('gateForm');
  var inp = document.getElementById('gateKey');
  var err = document.getElementById('gateErr');
  var hint = document.getElementById('gateHint');
  var devEl = document.getElementById('gateDev');

  if (!G) { return; }

  // ---- 设备指纹（浏览器的近似身份）----
  function hashHex(str) {
    var h = 0x811c9dc5;
    for (var i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = (h + ((h << 1) + (h << 4) + (h << 7) + (h << 8) + (h << 24))) >>> 0;
    }
    var h2 = 0x01000193;
    for (var j = str.length - 1; j >= 0; j--) {
      h2 = (h2 * 33 + str.charCodeAt(j)) >>> 0;
    }
    return (h.toString(16).padStart(8, '0') + h2.toString(16).padStart(8, '0')).toUpperCase();
  }

  function canvasFingerprint() {
    try {
      var c = document.createElement('canvas');
      c.width = 240; c.height = 60;
      var x = c.getContext('2d');
      x.textBaseline = 'top';
      x.font = "14px 'Arial'";
      x.fillStyle = '#f60'; x.fillRect(4, 4, 60, 20);
      x.fillStyle = '#069'; x.fillText('watermark-fp', 8, 6);
      x.fillStyle = 'rgba(102,204,0,0.7)'; x.fillText('cwm', 12, 22);
      x.fillStyle = '#fff'; x.fillText('本页面仅供授权查看', 2, 40);
      return c.toDataURL().slice(-180);
    } catch (e) { return 'nocanvas'; }
  }

  function deviceId() {
    var s = [
      navigator.userAgent,
      navigator.platform || '',
      navigator.language || (navigator.languages || []).join(','),
      Intl.DateTimeFormat().resolvedOptions().timeZone || '',
      screen.width + 'x' + screen.height + 'x' + screen.colorDepth,
      navigator.hardwareConcurrency || 0,
      navigator.maxTouchPoints || 0,
      canvasFingerprint()
    ].join('|');
    return hashHex(s);
  }

  function deviceCode() {
    // 设备码 = 指纹前 8 位，分两段便于口头/微信抄写
    var d = deviceId();
    return d.slice(0, 4) + '-' + d.slice(4, 8);
  }

  // ---- 密钥校验（PBKDF2，与生成端一致）----
  function derive(password, saltHex, iter) {
    var enc = new TextEncoder();
    var salt = new Uint8Array(saltHex.match(/.{2}/g).map(function (h) { return parseInt(h, 16); }));
    return crypto.subtle.importKey('raw', enc.encode(password), 'PBKDF2', false, ['deriveBits'])
      .then(function (key) {
        return crypto.subtle.deriveBits(
          { name: 'PBKDF2', salt: salt, iterations: iter, hash: 'SHA-256' },
          key, 256);
      })
      .then(function (bits) {
        return Array.prototype.map.call(new Uint8Array(bits), function (b) {
          return b.toString(16).padStart(2, '0');
        }).join('');
      });
  }

  function unlock() {
    overlay.style.display = 'none';
    document.body.classList.add('gate-open');
  }

  function fail(msg) {
    err.textContent = msg;
    err.style.display = 'block';
    inp.select();
  }

  var code = deviceCode();
  devEl.textContent = code;

  var allowed = (G.devices || []).map(function (s) {
    return String(s).toUpperCase().replace('-', '');
  });

  // 本机记忆：上次在这台设备解锁过就自动放行
  var memKey = 'share_gate_' + G.token;
  try {
    if (localStorage.getItem(memKey) === G.tokenHash) {
      if (!allowed.length) { unlock(); }
      else if (allowed.indexOf(code.replace('-', '')) >= 0) { unlock(); }
      else { hint.textContent = '此密钥已绑定在另一台设备上。'; }
    }
  } catch (e) {}

  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    err.style.display = 'none';
    var v = inp.value.trim();
    if (!v) { fail('请输入密钥'); return; }
    btn.disabled = true;
    btn.textContent = '校验中…';
    derive(v, G.salt, G.iter).then(function (h) {
      btn.disabled = false;
      btn.textContent = '进入';
      if (h !== G.hash) { fail('密钥不正确'); return; }
      if (allowed.length && allowed.indexOf(code.replace('-', '')) < 0) {
        fail('此密钥已绑定在另一台设备上。请把设备码 ' + code + ' 发给作者开通。');
        return;
      }
      try { localStorage.setItem(memKey, G.tokenHash); } catch (e) {}
      unlock();
    }).catch(function (e) {
      btn.disabled = false;
      btn.textContent = '进入';
      fail('校验出错：' + e.message);
    });
  });

  var btn = form.querySelector('button');
  inp.focus();
})();
"""

GATE_CSS = """
/* ---- 密钥门 ---- */
#gate{position:fixed;inset:0;z-index:99999;display:flex;align-items:center;
  justify-content:center;background:rgba(8,8,9,.97);backdrop-filter:blur(14px);
  padding:24px;}
#gate.off{display:none;}
.gate-card{width:min(430px,100%);background:#151413;border:1px solid #2a2825;
  border-radius:16px;padding:34px 30px;box-shadow:0 30px 80px rgba(0,0,0,.7);}
.gate-title{font-size:19px;letter-spacing:.02em;color:#f2f2ef;margin:0 0 6px;font-weight:600;}
.gate-sub{font-size:13px;line-height:1.7;color:#8d8a84;margin:0 0 22px;}
.gate-row{display:flex;gap:10px;}
.gate-row input{flex:1;min-width:0;background:#0e0d0c;border:1px solid #33302c;
  color:#f2f2ef;border-radius:9px;padding:11px 13px;font-size:15px;letter-spacing:.06em;
  font-family:inherit;outline:none;}
.gate-row input:focus{border-color:#6b675f;}
.gate-row button{background:#e9e9e5;color:#161514;border:0;border-radius:9px;
  padding:11px 22px;font-size:14px;font-weight:600;cursor:pointer;font-family:inherit;}
.gate-row button:disabled{opacity:.6;cursor:default;}
.gate-err{display:none;margin-top:14px;font-size:13px;line-height:1.7;color:#e88b7a;
  background:rgba(232,139,122,.09);border:1px solid rgba(232,139,122,.28);
  border-radius:9px;padding:10px 12px;}
.gate-dev{margin-top:20px;padding-top:18px;border-top:1px solid #262421;
  font-size:12px;line-height:1.8;color:#6f6c66;}
.gate-dev b{color:#c9c5bd;font-family:ui-monospace,Menlo,Consolas,monospace;
  font-size:15px;letter-spacing:.1em;}
body:not(.gate-open) .topbar,body:not(.gate-open) main,
body:not(.gate-open) .atmosphere,body:not(.gate-open) .grain{visibility:hidden;}
"""


# ------------------------------------------------------------------ 生成

def build_share(rec):
    """为一个接收人生成专属分发页。返回 {token, dir, url, key}。"""
    token = rec.get("token") or rand_token()
    rec["token"] = token

    salt = rec.get("盐") or secrets.token_hex(16)
    rec["盐"] = salt
    key = rec.get("密钥明文") or rand_secret()
    rec["密钥明文"] = key
    iter_n = int(rec.get("迭代") or PBKDF2_ITER)
    rec["迭代"] = iter_n
    hash_hex = rec.get("密钥哈希") or pbkdf2_hex(key, salt, iter_n)
    rec["密钥哈希"] = hash_hex
    rec.setdefault("设备码白名单", [])
    rec.setdefault("绑定设备", False)
    rec.setdefault("编号", token[:6])

    site_cfg = read_json(SITE_CONF, {})
    photos = []
    for col in site_cfg.get("照片集", []):
        for ph in col.get("照片", []):
            photos.append(ph)

    out_dir = os.path.join(OUT, token)
    os.makedirs(out_dir, exist_ok=True)

    # ---- 烧水印 ----
    burned = 0
    for ph in photos:
        src = os.path.join(SITE, ph["文件"])
        if not os.path.isfile(src):
            continue
        burn_watermark(src, os.path.join(out_dir, ph["文件"]), rec,
                       maxw=int(ph.get("主图宽", 1200)), quality=82)
        csrc = os.path.join(SITE, "cards", ph["文件"])
        if os.path.isfile(csrc):
            burn_watermark(csrc, os.path.join(out_dir, "cards", ph["文件"]), rec,
                           maxw=int(ph.get("卡片宽", 1200)), quality=82, scale=0.9)
        tsrc = os.path.join(SITE, "thumbs", ph["文件"])
        if os.path.isfile(tsrc):
            burn_watermark(tsrc, os.path.join(out_dir, "thumbs", ph["文件"]), rec,
                           maxw=220, quality=80, scale=0.8)
        burned += 1

    # ---- 页面 ----
    src_html = os.path.join(SITE, "index.html")
    html = open(src_html, "r", encoding="utf-8").read()

    # 样式与脚本在仓库根。分发页在 share/photos/<token>/，是三级目录 → ../../../ 回到根。
    # 只改路径前缀，保留原文件名（含内容哈希）。
    depth = "../../../"
    html = re.sub(r'(href=")style(\.[0-9a-f]{8}\.css")',
                  lambda m: m.group(1) + depth + "style" + m.group(2), html)
    html = re.sub(r'(src=")main(\.[0-9a-f]{8}\.js")',
                  lambda m: m.group(1) + depth + "main" + m.group(2), html)

    # 页面标题与分享图
    html = html.replace("<title>德业荣的照片墙 · 摄影集</title>",
                        "<title>德业荣的照片墙 · %s 专用</title>" % (rec.get("姓名") or "授权"))
    html = re.sub(r'<meta property="og:image"[^>]*>', "", html)

    # 禁止索引
    html = html.replace("<head>",
                        "<head>\n<meta name=\"robots\" content=\"noindex, nofollow, noarchive\">")

    gate_cfg = {
        "token": token,
        "salt": salt,
        "iter": iter_n,
        "hash": hash_hex,
        "devices": list(rec.get("设备码白名单") or []),
    }
    gate_html = (
        '\n<!-- ===== 密钥门 ===== -->\n'
        '<div id="gate">\n'
        '  <form class="gate-card" id="gateForm">\n'
        '    <h1 class="gate-title">这是 %s 的专属页面</h1>\n'
        '    <p class="gate-sub">%s<br>请输入作者提供的密钥进入。</p>\n'
        '    <div class="gate-row">\n'
        '      <input id="gateKey" type="password" autocomplete="off" '
        'placeholder="密钥" spellcheck="false" aria-label="密钥">\n'
        '      <button type="submit">进入</button>\n'
        '    </div>\n'
        '    <div class="gate-err" id="gateErr"></div>\n'
        '    <div class="gate-dev">本机设备码：<b id="gateDev">—</b><br>'
        '若提示设备未开通，把这个码发给作者即可。</div>\n'
        '  </form>\n'
        '</div>\n'
        '<script>window.__GATE__=%s;</script>\n'
        '<script>%s</script>\n'
    ) % (
        rec.get("姓名") or "授权用户",
        (rec.get("用途") or "本页面仅供授权查看，不得转发或转载") + "。",
        json.dumps(gate_cfg, ensure_ascii=False),
        GATE_JS,
    )

    # 门禁 CSS 插进 <head>
    html = html.replace("</head>", "<style>%s</style>\n</head>" % GATE_CSS)

    # 门禁 HTML 插在 </body> 前
    html = html.replace("</body>", gate_html + "</body>")

    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)

    return {
        "token": token,
        "dir": os.path.relpath(out_dir, ROOT).replace("\\", "/"),
        "url": "https://deyerong.github.io/share/photos/%s/" % token,
        "key": key,
        "device": rec.get("设备码白名单") or [],
        "bound": bool(rec.get("绑定设备")),
        "photos": burned,
    }


def build_index(built):
    """生成 share/photos/index.html —— 照片分发的入口索引。

    列出每位接收人的专属页链接。点进去仍需各自的密钥。
    """
    conf = read_json(CONF, {})
    items = []
    for r in built:
        rec = next((x for x in conf.get("接收人", []) if x.get("token") == r["token"]), {})
        items.append({
            "token": r["token"],
            "姓名": rec.get("姓名", ""),
            "用途": rec.get("用途", ""),
            "日期": rec.get("日期", ""),
            "张数": r["photos"],
        })

    rows = "\n".join(
        '        <a class="row" href="%s/">\n'
        '          <span class="nm">%s</span>\n'
        '          <span class="use">%s</span>\n'
        '          <span class="dt">%s · %d 张</span>\n'
        '        </a>' % (
            esc(i["token"]),
            esc(i["姓名"]),
            esc(i["用途"]),
            esc(i["日期"] or "—"),
            i["张数"],
        )
        for i in items
    ) or '        <p class="empty">还没有分发对象。</p>'

    html = PHOTO_INDEX_HTML.replace("__ROWS__", rows)
    with open(os.path.join(OUT, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    return os.path.join(OUT, "index.html")


PHOTO_INDEX_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>分享照片 · 德业荣的照片墙</title>
<meta name="robots" content="noindex, nofollow, noarchive">
<style>
:root{--bg:#0d0c0b;--panel:#151413;--line:#2c2a26;--text:#f2f2ef;--muted:#8d8a84;--accent:#e9e9e5;}
*{box-sizing:border-box;}
body{margin:0;min-height:100vh;background:var(--bg);color:var(--text);
  font:15px/1.7 "PingFang SC","Microsoft YaHei",sans-serif;-webkit-font-smoothing:antialiased;
  display:flex;align-items:center;justify-content:center;padding:30px 20px;}
.box{width:min(560px,100%);}
.logo{font-size:11px;letter-spacing:.24em;color:var(--muted);margin-bottom:14px;}
h1{font-size:24px;font-weight:600;margin:0 0 8px;}
.sub{font-size:13px;color:var(--muted);margin:0 0 28px;line-height:1.9;}
.list{border:1px solid var(--line);border-radius:14px;overflow:hidden;background:var(--panel);}
.row{display:flex;align-items:center;gap:14px;padding:15px 18px;
  border-bottom:1px solid var(--line);text-decoration:none;color:var(--text);
  transition:background .15s;}
.row:last-child{border-bottom:0;}
.row:hover{background:#1c1b19;}
.nm{font-size:15px;font-weight:600;}
.use{font-size:13px;color:var(--muted);}
.dt{margin-left:auto;font-size:12px;color:var(--muted);}
.empty{padding:24px 18px;color:var(--muted);font-size:14px;margin:0;}
.note{margin-top:22px;font-size:12px;color:#63605a;line-height:1.9;}
</style>
</head>
<body>
  <div class="box">
    <div class="logo">DEYERONG · SHARED PHOTOS</div>
    <h1>分享照片</h1>
    <p class="sub">这是你的专属照片页。进入后仍需输入对应的密钥。<br>
       所有照片均已加入你的姓名水印，截图也会带着。</p>
    <div class="list">
__ROWS__
    </div>
    <p class="note">照片已按接收人分别生成并加水印，链接与页面一一对应。<br>
       如果打不开，联系作者确认你的密钥。</p>
  </div>
</body>
</html>
"""


def build_all():
    conf = read_json(CONF, {})
    recs = conf.get("接收人", [])
    if not recs:
        log("分发配置里还没有接收人。")
        return []
    out = []
    for rec in recs:
        if rec.get("已停用"):
            continue
        r = build_share(rec)
        out.append(r)
        log("  ✓ %-16s %-10s %d 张图 → %s" % (r["token"], rec.get("姓名", ""),
                                                r["photos"], r["url"]))
    write_json(CONF, conf)
    build_index(out)
    log("  → 索引页 share/photos/index.html")
    return out


def add_recipient(name, use, note=""):
    conf = read_json(CONF, {})
    conf.setdefault("接收人", [])
    rec = {
        "id": "r%d" % (len(conf["接收人"]) + 1),
        "姓名": name,
        "用途": use,
        "备注": note,
        "密钥明文": rand_secret(),
        "盐": secrets.token_hex(16),
        "迭代": PBKDF2_ITER,
        "设备码白名单": [],
        "绑定设备": False,
        "日期": "",
    }
    conf["接收人"].append(rec)
    write_json(CONF, conf)
    return rec


if __name__ == "__main__":
    if "--add" in sys.argv:
        i = sys.argv.index("--add")
        name = sys.argv[i + 1] if len(sys.argv) > i + 1 else "未命名"
        use = sys.argv[i + 2] if len(sys.argv) > i + 2 else "仅供本人查看"
        r = add_recipient(name, use)
        log("已添加接收人：%s" % r["姓名"])
        log("密钥：%s" % r["密钥明文"])
        log("（下一步：运行 本脚本 无参数 生成分发页）")
    else:
        log("生成分发页…")
        res = build_all()
        log("共 %d 位接收人。" % len(res))
