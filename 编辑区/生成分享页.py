# -*- coding: utf-8 -*-
"""生成「分享文件」页：输入密钥 + 姓名 → 目录菜单 → 页面内直接看 PDF。

设计要点
--------
1. 密钥门      —— 每个授权人一把密钥，PBKDF2(密钥, 盐) 校验，暴力破解成本高
2. 文件加密    —— PDF 用「密钥派生的 AES-GCM 密钥」加密后存进仓库。
                  仓库里只有密文，直接点 GitHub 原始文件也打不开。
                  前端解密后交给 PDF.js 渲染，全程不落地成可下载的文件。
3. 页面水印    —— 解密后的 canvas 上叠加「姓名 + 时间」水印，铺满整页
4. 无下载      —— 用 PDF.js 渲染到 canvas，右键与拖拽均禁用，
                  没有 <a download>，浏览器原生 PDF 阅读器不出现

配置：编辑区/分享配置.json（含密钥明文，已 gitignore）
产出：share/  —— 会被 Jekyll 发布，但不进 git（.gitignore）
"""
import base64
import hashlib
import json
import os
import re
import secrets
import string
import sys
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDIT = os.path.join(ROOT, "编辑区")
SITE = ROOT
SHARE = os.path.join(ROOT, "share", "files")   # PDF 分享；照片分发在 share/photos/
CONF = os.path.join(EDIT, "分享配置.json")
SRC_DIR = os.path.join(ROOT, "分享文件")        # 你把要分享的 PDF 放这里
WATERMARK_PY = os.path.join(EDIT, "PDF水印.py")

PBKDF2_ITER = 200000
DECRYPT_ITER = 1000        # 文件解密密钥的派生迭代数（前端必须一致）
KEY_LEN = 20
_ALPHABET = string.ascii_letters + string.digits


def log(m):
    print(m, flush=True)


def rand_secret(n=KEY_LEN):
    return "".join(secrets.choice(_ALPHABET) for _ in range(n))


def b64e(b):
    return base64.b64encode(b).decode("ascii")


def b64d(s):
    return base64.b64decode(s)


def pbkdf2(password, salt, iterations=PBKDF2_ITER, length=32):
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(), length=length, salt=salt, iterations=iterations
    )
    return kdf.derive(password.encode("utf-8"))


def read_json(path, default=None):
    if not os.path.isfile(path):
        return {} if default is None else default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def safe_stem(name):
    s = os.path.splitext(os.path.basename(name))[0]
    s = re.sub(r"[\\/:*?\"<>|]+", "_", s).strip(" ._")
    return s or "file"


# ------------------------------------------------------------------ 密钥导出

KEYFILE = os.path.join(EDIT, "密钥管理.txt")


def export_keys():
    """把密钥明文导出成一份可读的 txt（密钥管理器）。

    本地专用：已在 .gitignore 排除，绝不进仓库、绝不上线。
    每次构建或加人后自动重写，永远和 分享配置.json 同步。
    """
    conf = load_conf()
    people = conf.get("授权人", [])
    files = conf.get("文件", [])
    lines = [
        "密钥管理 · 分享文件（德业荣的照片墙）",
        "导出时间：%s" % time.strftime("%Y-%m-%d %H:%M"),
        "分享页  ：https://deyerong.github.io/share/files/",
        "对方使用：打开分享页 → 输入「密钥 + 姓名」→ 顶栏「文件列表」可搜索文件",
        "注意    ：本文件含密钥明文，仅限本机保存，不要发给任何人。",
        "",
        "================ 授权人（%d 人） ================" % len(people),
    ]
    for p in people:
        dev = p.get("设备码白名单") or []
        lines += [
            "",
            "姓名    ：%s" % p["姓名"],
            "密钥    ：%s" % p["密钥明文"],
            "备注    ：%s" % (p.get("备注") or "—"),
            "状态    ：%s" % ("启用" if p.get("启用", True) else "停用"),
            "创建时间：%s" % p.get("创建时间", "—"),
            "设备绑定：%s" % ("、".join(dev) if dev else "未开启（密钥在哪台电脑都能用）"),
        ]
    lines += ["", "================ 分享的文件（%d 份） ================" % len(files)]
    for f in files:
        lines.append("- %s（%.1f MB · 源：分享文件/%s）"
                     % (f.get("标题", f["id"]), f.get("大小", 0) / 1048576.0, f["源"]))
    with open(KEYFILE, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return KEYFILE


# ------------------------------------------------------------------ 配置

def load_conf():
    conf = read_json(CONF, {})
    conf.setdefault("授权人", [])
    conf.setdefault("文件", [])
    return conf


def save_conf(conf):
    write_json(CONF, conf)


def add_person(name, note=""):
    conf = load_conf()
    for p in conf["授权人"]:
        if p["姓名"] == name:
            return p, False
    salt = secrets.token_bytes(16)
    key = rand_secret()
    p = {
        "姓名": name,
        "备注": note,
        "密钥明文": key,
        "盐": b64e(salt),
        "迭代": PBKDF2_ITER,
        "设备码白名单": [],
        "启用": True,
        "创建时间": time.strftime("%Y-%m-%d %H:%M"),
    }
    conf["授权人"].append(p)
    save_conf(conf)
    return p, True


def add_file(src_name, title="", desc=""):
    """把 分享文件/ 里的一个文件登记进配置。支持 PDF 与 Markdown。"""
    conf = load_conf()
    path = os.path.join(SRC_DIR, src_name)
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    stem = safe_stem(src_name)
    for f in conf["文件"]:
        if f["源"] == src_name:
            return f, False
    f = {
        "id": stem,
        "源": src_name,
        "类型": "md" if src_name.lower().endswith(".md") else "pdf",
        "标题": title or stem,
        "说明": desc,
        "大小": os.path.getsize(path),
        "加入时间": time.strftime("%Y-%m-%d %H:%M"),
    }
    conf["文件"].append(f)
    save_conf(conf)
    return f, True


# ------------------------------------------------------------------ 加密

def encrypt_for(person, data):
    """用「个人密钥派生 + 文件盐」加密，输出 (密文字节, 元信息)。

    派生方式必须与前端 decryptBytes 完全一致：
        file_key = PBKDF2(密钥 + "|" + 姓名, 文件盐, DECRYPT_ITER)
    """
    salt = secrets.token_bytes(16)
    file_key = pbkdf2(person["密钥明文"] + "|" + person["姓名"], salt, DECRYPT_ITER)
    nonce = secrets.token_bytes(12)
    ct = AESGCM(file_key).encrypt(nonce, data, None)
    return salt + nonce + ct, {
        "salt": b64e(salt),
        "nonce": b64e(nonce),
        "len": len(ct),
    }


def decrypt_for(person, blob):
    salt, nonce, ct = blob[:16], blob[16:28], blob[28:]
    file_key = pbkdf2(person["密钥明文"] + "|" + person["姓名"], salt, DECRYPT_ITER)
    return AESGCM(file_key).decrypt(nonce, ct, None)


# ------------------------------------------------------------------ 生成

def build_share():
    """生成 share/ 目录：index.html + 加密后的文件 + 页面用到的元数据。"""
    conf = load_conf()
    people = [p for p in conf["授权人"] if p.get("启用", True)]
    files = conf["文件"]

    if not people:
        raise SystemExit("没有授权人。先运行 --add-person。")
    if not files:
        raise SystemExit("没有文件。先把 PDF 放进 分享文件/ 再运行 --add-file。")

    os.makedirs(SHARE, exist_ok=True)
    enc_dir = os.path.join(SHARE, "f")
    os.makedirs(enc_dir, exist_ok=True)

    # ---- 逐人逐文件加密 ----
    # 文件名用「文件id + 人的序号」，这样不同人的密文不同
    manifest = {}   # person_index -> [file entries]
    for pi, person in enumerate(people):
        entries = []
        for fi, f in enumerate(files):
            src = os.path.join(SRC_DIR, f["源"])
            if not os.path.isfile(src):
                log("  ! 源文件缺失，跳过：%s" % f["源"])
                continue
            with open(src, "rb") as fh:
                data = fh.read()
            blob, meta = encrypt_for(person, data)
            fname = "%s-%02d.bin" % (f["id"], pi)
            with open(os.path.join(enc_dir, fname), "wb") as fh:
                fh.write(blob)
            entries.append({
                "id": f["id"],
                "标题": f["标题"],
                "说明": f.get("说明", ""),
                "type": f.get("类型", "pdf"),
                "enc": "f/" + fname,
                "salt": meta["salt"],
                "nonce": meta["nonce"],
                "bytes": len(data),
            })
        manifest[str(pi)] = entries

    # ---- 清理不再使用的旧密文 ----
    # 配置里删掉的文件 / 删掉的人，对应的 .bin 必须删掉，
    # 否则仓库里会残留能用旧密钥解开的文件。
    used_bins = set()
    for entries in manifest.values():
        for e in entries:
            used_bins.add(os.path.basename(e["enc"]))
    removed = 0
    for fn in os.listdir(enc_dir):
        if fn.endswith(".bin") and fn not in used_bins:
            os.remove(os.path.join(enc_dir, fn))
            removed += 1
    if removed:
        log("  清理了 %d 个不再使用的旧密文" % removed)

    # ---- 授权人元数据（不含密钥明文，只含校验哈希）----
    auth = []
    for pi, person in enumerate(people):
        salt = b64d(person["盐"])
        digest = pbkdf2(person["密钥明文"], salt, person.get("迭代", PBKDF2_ITER))
        auth.append({
            "i": pi,
            "姓名": person["姓名"],
            "备注": person.get("备注", ""),
            "salt": person["盐"],
            "iter": person.get("迭代", PBKDF2_ITER),
            "hash": b64e(digest),
            "devices": [str(d).upper() for d in (person.get("设备码白名单") or [])],
        })

    # ---- 页面 ----
    html = render_page(auth, files, manifest)
    with open(os.path.join(SHARE, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)

    # ---- 分享入口按钮要用的链接 ----
    keyfile = export_keys()
    log("  密钥已导出 → %s" % os.path.relpath(keyfile, ROOT))
    return {
        "人": [p["姓名"] for p in people],
        "文件": [f["标题"] for f in files],
        "密文数": sum(len(v) for v in manifest.values()),
    }


# ------------------------------------------------------------------ 离线单文件包

LIB_DIR = os.path.join(EDIT, "离线库")          # pdf.js v3 legacy UMD（离线专用）
OFFLINE_OUT = os.path.join(SRC_DIR, "离线包")   # 输出目录（分享文件/ 已 gitignore）


def build_offline(name, out_path=None):
    """为一位授权人生成离线单文件 HTML：密钥门 + 全部密文内嵌 + 满页水印。

    与线上版的差别：
      - 库用 PDF.js v3 legacy UMD（经典脚本 + 主线程渲染），不依赖
        import/Worker/fetch —— file:// 和微信转发的 content:// 都能跑
      - 设备绑定剥掉（文件已在对方设备里，绑定没有意义）
      - 只内嵌该授权人自己的密文，其他人完全不存在于文件里
    """
    conf = load_conf()
    people = [p for p in conf["授权人"] if p.get("启用", True)]
    person = next((p for p in people if p["姓名"] == name), None)
    if not person:
        raise SystemExit("没有这个授权人：%s" % name)
    pi = people.index(person)

    files = [f for f in conf["文件"]
             if os.path.isfile(os.path.join(SRC_DIR, f["源"]))]
    if not files:
        raise SystemExit("没有可用文件。")

    entries, data_map = [], {}
    for f in files:
        src = os.path.join(SRC_DIR, f["源"])
        with open(src, "rb") as fh:
            plain = fh.read()
        fname = "%s-%02d.bin" % (f["id"], pi)
        bin_path = os.path.join(SHARE, "f", fname)
        blob = None
        if os.path.isfile(bin_path):
            with open(bin_path, "rb") as fh:
                cand = fh.read()
            # 复用线上密文前先验证它能被当前密钥解开（源文件可能已更新）
            try:
                if decrypt_for(person, cand) == plain:
                    blob = cand
            except Exception:
                blob = None
        if blob is None:
            blob, _ = encrypt_for(person, plain)
            log("  ! %s 线上密文缺失或过期，已重新加密（仅内嵌，不写线上）" % fname)
        data_map["f/" + fname] = b64e(blob)
        entries.append({
            "id": f["id"],
            "标题": f["标题"],
            "说明": f.get("说明", ""),
            "type": f.get("类型", "pdf"),
            "enc": "f/" + fname,
            "salt": b64e(blob[:16]),
            "nonce": b64e(blob[16:28]),
            "bytes": len(plain),
        })

    salt = b64d(person["盐"])
    auth = [{
        "i": 0,
        "姓名": person["姓名"],
        "备注": person.get("备注", ""),
        "salt": person["盐"],
        "iter": person.get("迭代", PBKDF2_ITER),
        "hash": b64e(pbkdf2(person["密钥明文"], salt, person.get("迭代", PBKDF2_ITER))),
        "devices": [],   # 离线包不绑设备
    }]

    libs = {}
    for key, path in [
        ("marked", os.path.join(SHARE, "vendor", "marked.min.js")),
        ("pdfLib", os.path.join(LIB_DIR, "pdf.min.js")),
        ("pdfWorker", os.path.join(LIB_DIR, "pdf.worker.min.js")),
    ]:
        if not os.path.isfile(path):
            raise SystemExit("缺少库文件：%s" % path)
        with open(path, "rb") as fh:
            libs[key] = b64e(fh.read())

    offline = {"libs": libs, "data": data_map}
    html = render_page(auth, conf["文件"], {"0": entries}, offline=offline)
    html = html.replace("<title>朋友的文件 · 德业荣的照片墙</title>",
                        "<title>分享文件 · 离线版（%s）</title>" % person["姓名"])

    os.makedirs(OFFLINE_OUT, exist_ok=True)
    if not out_path:
        out_path = os.path.join(OFFLINE_OUT, "离线题库_%s.html" % person["姓名"])
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return out_path, len(entries), os.path.getsize(out_path)


def render_page(auth, files, manifest, offline=None):
    """生成 share/index.html。offline 非 None 时生成离线单文件版。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("pw", WATERMARK_PY)
    pw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pw)

    if offline:
        boot = "window.__OFFLINE__ = " + json.dumps(offline, ensure_ascii=False) + ";"
    else:
        boot = "window.__OFFLINE__ = null;"

    page = PAGE_HTML
    page = page.replace("__OFFLINE_BOOT__", boot)
    page = page.replace("__AUTH__", json.dumps(auth, ensure_ascii=False))
    page = page.replace("__MANIFEST__", json.dumps(manifest, ensure_ascii=False))
    page = page.replace("__FILES__", json.dumps(
        [{"id": f["id"], "标题": f["标题"], "说明": f.get("说明", ""),
          "type": f.get("类型", "pdf")} for f in files],
        ensure_ascii=False))
    return page


# ------------------------------------------------------------------ 页面

PAGE_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>朋友的文件 · 德业荣的照片墙</title>
<meta name="robots" content="noindex, nofollow, noarchive, noimageindex">
<meta name="referrer" content="no-referrer">
<style>
:root{
  --bg:#0d0c0b; --panel:#151413; --panel2:#1c1b19; --line:#2c2a26;
  --text:#f2f2ef; --muted:#8d8a84; --accent:#e9e9e5; --warn:#e8b48b;
}
*{box-sizing:border-box;}
html,body{margin:0;height:100%;}
body{
  background:var(--bg); color:var(--text);
  font:15px/1.7 "PingFang SC","Microsoft YaHei","Helvetica Neue",sans-serif;
  -webkit-font-smoothing:antialiased;
}
body.locked{overflow:hidden;}

/* ---------- 登录 ---------- */
#gate{position:fixed;inset:0;z-index:100;display:flex;align-items:center;justify-content:center;
  background:radial-gradient(1200px 600px at 50% -10%,#1a1816,#0d0c0b);padding:24px;}
#gate.hide{display:none;}
.gate-card{width:min(440px,100%);background:var(--panel);border:1px solid var(--line);
  border-radius:16px;padding:36px 32px;box-shadow:0 30px 90px rgba(0,0,0,.75);}
.gate-logo{font-size:12px;letter-spacing:.24em;color:var(--muted);margin-bottom:16px;}
.gate-title{font-size:22px;font-weight:600;margin:0 0 8px;letter-spacing:.01em;}
.gate-sub{font-size:13px;color:var(--muted);margin:0 0 26px;line-height:1.8;}
.field{margin-bottom:16px;}
.field label{display:block;font-size:12px;color:var(--muted);margin-bottom:7px;letter-spacing:.06em;}
.field input{width:100%;background:#0e0d0c;border:1px solid #33302c;color:var(--text);
  border-radius:9px;padding:11px 13px;font-size:15px;font-family:inherit;outline:none;
  transition:border-color .15s;}
.field input:focus{border-color:#6b675f;}
.gate-btn{width:100%;margin-top:6px;background:var(--accent);color:#161514;border:0;
  border-radius:9px;padding:13px;font-size:15px;font-weight:600;cursor:pointer;font-family:inherit;}
.gate-btn:disabled{opacity:.55;cursor:default;}
.gate-err{display:none;margin-top:14px;font-size:13px;line-height:1.8;color:#e89a86;
  background:rgba(232,154,134,.09);border:1px solid rgba(232,154,134,.26);
  border-radius:9px;padding:10px 12px;}
.gate-dev{margin-top:20px;padding-top:18px;border-top:1px solid #262421;
  font-size:12px;line-height:1.9;color:#6f6c66;}
.gate-dev b{color:#c9c5bd;font-family:ui-monospace,Menlo,Consolas,monospace;
  font-size:15px;letter-spacing:.1em;}

/* ---------- 主界面 ---------- */
#app{display:none;height:100%;flex-direction:column;}
#app.on{display:flex;}
.bar{flex:none;display:flex;align-items:center;gap:16px;padding:12px 20px;
  background:rgba(21,20,19,.94);border-bottom:1px solid var(--line);
  position:sticky;top:0;z-index:20;backdrop-filter:blur(10px);}
.bar-title{font-size:15px;font-weight:600;}
.bar-title span{color:var(--muted);font-weight:400;font-size:13px;margin-left:8px;}
.bar-tools{margin-left:auto;display:flex;align-items:center;gap:6px;}
.bar-who{display:flex;align-items:center;gap:10px;font-size:13px;color:var(--muted);}
.bar-sep{width:1px;height:18px;background:var(--line);margin:0 4px;}
.page-jump{width:56px;background:#0e0d0c;border:1px solid var(--line);color:var(--text);
  border-radius:8px;padding:5px 8px;font-size:13px;font-family:inherit;outline:none;
  text-align:center;}
.page-jump:focus{border-color:#6b675f;}
.bar-btn.mini{padding:3px 9px;font-size:12px;}
.bar-who b{color:var(--text);font-weight:600;}
.bar-btn{background:transparent;border:1px solid var(--line);color:var(--muted);
  border-radius:8px;padding:6px 12px;font-size:13px;cursor:pointer;font-family:inherit;}
.bar-btn:hover{color:var(--text);border-color:#4a4640;}

.wrap{flex:1;display:flex;min-height:0;}
/* 菜单栏 */
.menu{flex:none;width:250px;background:var(--panel);border-right:1px solid var(--line);
  overflow-y:auto;padding:14px 0;}
.menu-label{font-size:11px;letter-spacing:.16em;color:#63605a;padding:0 18px 10px;}
.menu-item{display:block;width:100%;text-align:left;background:transparent;border:0;
  border-left:2px solid transparent;color:var(--muted);padding:11px 18px;cursor:pointer;
  font-family:inherit;font-size:14px;line-height:1.5;}
.menu-item:hover{background:var(--panel2);color:var(--text);}
.menu-item.on{border-left-color:var(--accent);color:var(--text);background:var(--panel2);}
.menu-item small{display:block;color:#63605a;font-size:12px;margin-top:3px;}

/* 阅读区 */
.reader{flex:1;overflow-y:auto;background:#141311;position:relative;
  -webkit-user-select:none;user-select:none;}
.reader::-webkit-scrollbar{width:11px;}
.reader::-webkit-scrollbar-thumb{background:#33302c;border-radius:6px;}
.pages{padding:26px 0 90px;display:flex;flex-direction:column;align-items:center;gap:22px;}
.page-wrap{position:relative;box-shadow:0 10px 40px rgba(0,0,0,.6);background:#fff;}
.page-wrap.placeholder{background:#1a1917;display:flex;align-items:center;justify-content:center;}
.ph-text{color:#5f5c56;font-size:13px;letter-spacing:.06em;}
.page-wrap canvas{display:block;max-width:100%;height:auto;}
/* 铺满页面的水印层 */
.wm{position:absolute;inset:0;pointer-events:none;overflow:hidden;z-index:5;
  background-repeat:repeat;}
.wm-lite{position:absolute;inset:0;pointer-events:none;z-index:6;}
.wm-lite i{position:absolute;right:12px;bottom:9px;font-style:normal;font-size:12px;
  color:rgba(0,0,0,.45);letter-spacing:.04em;
  background:rgba(255,255,255,.55);padding:2px 7px;border-radius:3px;}

/* ---------- Markdown 文档视图 ----------
   与 PDF 相似的形式：同一张白纸（.page-wrap）、同一层水印（.wm），
   区别只是内容为连续排版，没有分页。 */
.doc-md{width:min(860px, calc(100% - 32px));}
.doc-body{padding:46px 54px 58px;font-size:15.5px;line-height:1.9;color:#22211f;
  overflow-wrap:break-word;}
.doc-body h1,.doc-body h2,.doc-body h3,.doc-body h4{line-height:1.4;margin:1.5em 0 .6em;}
.doc-body h1{font-size:24px;margin-top:.2em;border-bottom:2px solid #e5e2db;padding-bottom:10px;}
.doc-body h2{font-size:20px;}
.doc-body h3{font-size:17px;}
.doc-body p{margin:.55em 0;}
.doc-body ul,.doc-body ol{margin:.55em 0;padding-left:1.6em;}
.doc-body li{margin:.25em 0;}
.doc-body strong{font-weight:700;}
.doc-body blockquote{border-left:3px solid #c9c5bd;margin:.8em 0;padding:2px 16px;
  color:#5c5952;background:#faf9f7;}
.doc-body hr{border:0;border-top:1px solid #e5e2db;margin:1.6em 0;}
.doc-body table{border-collapse:collapse;width:100%;margin:.9em 0;font-size:14px;display:block;
  overflow-x:auto;}
.doc-body th,.doc-body td{border:1px solid #d8d5cf;padding:6px 10px;text-align:left;}
.doc-body th{background:#f4f2ee;font-weight:600;white-space:nowrap;}
.doc-body tr:nth-child(2n) td{background:#fbfaf8;}
.doc-body code{background:#f1efe9;border:1px solid #e2dfd9;border-radius:4px;
  padding:1px 5px;font-size:13.5px;font-family:ui-monospace,Consolas,monospace;}
.doc-body pre{background:#f4f2ee;border:1px solid #e2dfd9;border-radius:8px;
  padding:12px 16px;overflow-x:auto;margin:.8em 0;}
.doc-body pre code{background:none;border:0;padding:0;}
.doc-body img{max-width:100%;}
/* md 视图没有页概念：隐藏页码跳转与缩放控件 */
body.md-view #zoomOut,body.md-view #zoomIn,body.md-view #zoomLabel,
body.md-view #pageJump,body.md-view #pageTotal,body.md-view .bar-sep{display:none;}
.reader-hint{position:absolute;left:0;right:0;bottom:0;padding:10px;text-align:center;
  font-size:12px;color:#5f5c56;pointer-events:none;}

/* 文件搜索弹层 */
.picker{position:fixed;inset:0;z-index:80;display:flex;align-items:flex-start;justify-content:center;
  background:rgba(8,7,6,.72);backdrop-filter:blur(4px);padding:14vh 20px 20px;}
.picker[hidden]{display:none;}
.picker-card{width:min(520px,100%);background:var(--panel);border:1px solid var(--line);
  border-radius:14px;padding:18px;box-shadow:0 30px 90px rgba(0,0,0,.75);}
.picker-card input{width:100%;background:#0e0d0c;border:1px solid #33302c;color:var(--text);
  border-radius:9px;padding:12px 14px;font-size:15px;font-family:inherit;outline:none;
  transition:border-color .15s;}
.picker-card input:focus{border-color:#6b675f;}
.picker-list{margin-top:12px;max-height:46vh;overflow-y:auto;}
.picker-item{display:flex;align-items:baseline;gap:10px;width:100%;text-align:left;
  background:transparent;border:0;border-radius:9px;padding:11px 12px;cursor:pointer;
  color:var(--text);font-family:inherit;font-size:14px;line-height:1.5;}
.picker-item:hover{background:var(--panel2);}
.picker-item small{color:#63605a;font-size:12px;margin-left:auto;flex:none;}
.picker-empty{color:#6f6c66;font-size:13px;padding:14px 4px;}

@media (max-width:760px){
  .wrap{flex-direction:column;}
  .menu{width:auto;height:auto;max-height:168px;border-right:0;border-bottom:1px solid var(--line);}
  .bar{padding:10px 14px;gap:10px;}
  .bar-title span{display:none;}
  .bar-who{display:none;}
}
</style>
</head>
<body class="locked">

<!-- ================= 登录 ================= -->
<div id="gate">
  <form class="gate-card" id="gateForm" autocomplete="off">
    <div class="gate-logo">DEYERONG · SHARED FILES</div>
    <h1 class="gate-title">分享文件</h1>
    <p class="gate-sub">输入作者发给你的密钥与姓名，就能查看分享给你的文件。</p>
    <div class="field">
      <label>密钥</label>
      <input id="fKey" type="password" placeholder="请输入密钥" spellcheck="false" autocomplete="off">
    </div>
    <div class="field">
      <label>姓名</label>
      <input id="fName" type="text" placeholder="请输入你的姓名" spellcheck="false" autocomplete="off">
    </div>
    <button class="gate-btn" id="fBtn" type="submit">查看文件</button>
    <div class="gate-err" id="fErr"></div>
    <div class="gate-dev">本机设备码：<b id="fDev">—</b><br>若提示设备未开通，把这个码发给作者即可。</div>
  </form>
</div>

<!-- ================= 主界面 ================= -->
<div id="app">
  <header class="bar">
    <div class="bar-title">分享文件<span id="fcount"></span></div>
    <div class="bar-tools">
      <button class="bar-btn" id="zoomOut" type="button" title="缩小">−</button>
      <span class="bar-btn" id="zoomLabel" style="cursor:default">100%</span>
      <button class="bar-btn" id="zoomIn" type="button" title="放大">+</button>
      <span class="bar-sep"></span>
      <input id="pageJump" class="page-jump" type="number" min="1" value="1" aria-label="跳到页码">
      <span class="bar-btn" id="pageTotal" style="cursor:default">/ —</span>
      <span class="bar-sep"></span>
      <button class="bar-btn" id="menuToggle" type="button">文件列表</button>
    </div>
    <div class="bar-who">
      <span>当前访问者</span><b id="who">—</b>
    </div>
  </header>
  <div class="wrap">
    <nav class="menu" id="menu">
      <div class="menu-label">文件</div>
      <div id="menuList"></div>
    </nav>
    <main class="reader" id="reader">
      <div class="pages" id="pages"></div>
      <div class="reader-hint">内容已加水印，仅限本人查看</div>
    </main>
  </div>
</div>

<!-- ================= 文件搜索弹层 ================= -->
<div id="filePicker" class="picker" hidden>
  <div class="picker-card">
    <input id="pickerSearch" type="text" placeholder="搜索文件名…" spellcheck="false" autocomplete="off">
    <div id="pickerList" class="picker-list"></div>
  </div>
</div>

<script>__OFFLINE_BOOT__</script>
<script src="vendor/marked.min.js"></script>
<script type="module">
const OFFLINE = window.__OFFLINE__;
if(!(window.crypto && window.crypto.subtle)){
  // 只有非安全上下文才会缺 WebCrypto（正常浏览器打开 file:// 不会走到这）
  document.body.innerHTML = '<div style="max-width:520px;margin:18vh auto;padding:0 24px;'
    +'font:15px/2 sans-serif;color:#eee;">此文件需要用标准浏览器打开：在微信里请点右上角「…」→'
    +'「用其他应用打开」→ 选择 Chrome / 系统浏览器。</div>';
  throw new Error('WebCrypto unavailable');
}
let pdfjsLib;
if (OFFLINE){
  // 离线包：三个库以 base64 内嵌，注入为经典脚本执行。
  // 不走 import / Worker / fetch —— file:// 和微信转发的 content:// 都能跑。
  // worker UMD 会挂 window.pdfjsWorker，PDF.js 检测到后自动走主线程渲染。
  for (const k of ['marked', 'pdfLib', 'pdfWorker']){
    const el = document.createElement('script');
    el.textContent = new TextDecoder().decode(b64ToBytes(OFFLINE.libs[k]));
    document.head.appendChild(el);
  }
  pdfjsLib = window.pdfjsLib;
} else {
  pdfjsLib = await import('./vendor/pdf.min.js');
  pdfjsLib.GlobalWorkerOptions.workerSrc = './vendor/pdf.worker.min.js';
}

const AUTH = __AUTH__;
const MANIFEST = __MANIFEST__;
const FILES = __FILES__;

const $ = s => document.querySelector(s);
const gate = $('#gate'), app = $('#app'), pagesEl = $('#pages'), menuList = $('#menuList');
let CURRENT = null;      // 当前授权人
let CURRENT_FILES = [];  // 当前授权人的文件列表
let currentKey = null;   // 派生出的解密材料
let renderedId = null;

// ---------- 设备指纹 ----------
function hashHex(str){
  let h1 = 0x811c9dc5, h2 = 0x01000193;
  for(let i=0;i<str.length;i++){ h1 ^= str.charCodeAt(i); h1 = (h1 + ((h1<<1)+(h1<<4)+(h1<<7)+(h1<<8)+(h1<<24)))>>>0; }
  for(let j=str.length-1;j>=0;j--){ h2 = (h2*33 + str.charCodeAt(j))>>>0; }
  return (h1.toString(16).padStart(8,'0') + h2.toString(16).padStart(8,'0')).toUpperCase();
}
function canvasFp(){
  try{
    const c = document.createElement('canvas'); c.width=240; c.height=60;
    const x = c.getContext('2d'); x.textBaseline='top'; x.font="14px 'Arial'";
    x.fillStyle='#f60'; x.fillRect(4,4,60,20);
    x.fillStyle='#069'; x.fillText('watermark-fp',8,6);
    x.fillStyle='rgba(102,204,0,.7)'; x.fillText('cwm',12,22);
    x.fillStyle='#fff'; x.fillText('本页面仅供授权查看',2,40);
    return c.toDataURL().slice(-180);
  }catch(e){ return 'nocanvas'; }
}
function deviceId(){
  return hashHex([
    navigator.userAgent, navigator.platform||'',
    navigator.language||(navigator.languages||[]).join(','),
    Intl.DateTimeFormat().resolvedOptions().timeZone||'',
    screen.width+'x'+screen.height+'x'+screen.colorDepth,
    navigator.hardwareConcurrency||0, navigator.maxTouchPoints||0, canvasFp()
  ].join('|'));
}
function deviceCode(){ const d = deviceId(); return d.slice(0,4)+'-'+d.slice(4,8); }

// ---------- 密钥派生 ----------
function b64ToBytes(s){
  const bin = atob(s); const arr = new Uint8Array(bin.length);
  for(let i=0;i<bin.length;i++) arr[i]=bin.charCodeAt(i);
  return arr;
}
function deriveBits(password, saltBytes, iter){
  const enc = new TextEncoder();
  return crypto.subtle.importKey('raw', enc.encode(password), 'PBKDF2', false, ['deriveBits'])
    .then(key => crypto.subtle.deriveBits(
      {name:'PBKDF2', salt:saltBytes, iterations:iter, hash:'SHA-256'}, key, 256))
    .then(b => Array.from(new Uint8Array(b)));
}
function toB64(bytes){
  let s=''; for(const b of bytes) s+=String.fromCharCode(b);
  return btoa(s);
}

// ---------- 登录 ----------
$('#fDev').textContent = deviceCode();

$('#gateForm').addEventListener('submit', async ev => {
  ev.preventDefault();
  const err = $('#fErr'); err.style.display='none';
  const key = $('#fKey').value.trim();
  const name = $('#fName').value.trim();
  const btn = $('#fBtn');
  if(!key){ err.textContent='请输入密钥'; err.style.display='block'; return; }
  if(!name){ err.textContent='请输入姓名'; err.style.display='block'; return; }
  btn.disabled=true; btn.textContent='校验中…';

  let hit = null;
  for(const p of AUTH){
    try{
      const bits = await deriveBits(key, b64ToBytes(p.salt), p.iter);
      if(toB64(bits) === p.hash){ hit = p; break; }
    }catch(e){}
  }
  btn.disabled=false; btn.textContent='查看文件';

  if(!hit){ err.textContent='密钥不正确'; err.style.display='block'; $('#fKey').select(); return; }
  if(hit.姓名 !== name){
    err.textContent = '姓名与该密钥不匹配（该密钥登记为「'+hit.姓名+'」）';
    err.style.display='block'; return;
  }
  if(hit.devices && hit.devices.length){
    const code = deviceCode().replace('-','');
    if(!hit.devices.includes(code)){
      err.textContent='此密钥已绑定在另一台设备上。请把设备码 '+deviceCode()+' 发给作者开通。';
      err.style.display='block'; return;
    }
  }
  enter(hit, key);
});

// ---------- 进入 ----------
function enter(person, key){
  CURRENT = person;
  CURRENT.__key = key;                 // 保留原始密钥，用于派生文件解密密钥
  CURRENT_FILES = MANIFEST[String(person.i)] || [];
  renderMenu();
  gate.classList.add('hide');
  app.classList.add('on');
  document.body.classList.remove('locked');
  $('#who').textContent = person.姓名;
  $('#fcount').textContent = CURRENT_FILES.length + ' 份';
  if(CURRENT_FILES.length) openFile(CURRENT_FILES[0].id);
}

function renderMenu(){
  menuList.innerHTML = CURRENT_FILES.map(f =>
    `<button class="menu-item" data-id="${f.id}">${f.标题}<small>${fmtSize(f.bytes)}</small></button>`
  ).join('');
  menuList.querySelectorAll('.menu-item').forEach(b => {
    b.onclick = () => openFile(b.dataset.id);
  });
}

// ---------- 打开文件 ----------
// 懒加载：先建占位（按页高），滚动到附近才渲染。
// 72 页一次性渲染会产生 3 万个 DOM 节点，滚动会卡死。
const BASE_SCALE = 1.5;   // 100% 档对应的渲染倍率
let RENDER = {doc:null, scale:BASE_SCALE, pending:new Set(), done:new Set()};

async function openFile(id){
  const entry = CURRENT_FILES.find(f => f.id === id);
  if(!entry) return;
  renderedId = id;
  menuList.querySelectorAll('.menu-item').forEach(b => b.classList.toggle('on', b.dataset.id===id));
  pagesEl.innerHTML = '<div style="color:#6f6c66;padding:60px;font-size:14px;">正在解密…</div>';

  try{
    // 离线包：密文 base64 内嵌在页面里；线上：现场 fetch 加密文件
    const buf = OFFLINE && OFFLINE.data[entry.enc]
      ? b64ToBytes(OFFLINE.data[entry.enc])
      : new Uint8Array(await fetch(entry.enc, {cache:'no-store'}).then(r=>r.arrayBuffer()));
    const plain = await decryptBytes(buf, entry);
    if(entry.type === 'md') return openMarkdown(entry, plain);

    const doc = await pdfjsLib.getDocument({data: plain}).promise;
    document.body.classList.remove('md-view');
    RENDER = {doc:doc, scale:BASE_SCALE, pending:new Set(), done:new Set()};

    // 先取第一页尺寸，其余按同尺寸估算占位
    const first = await doc.getPage(1);
    const vp0 = first.getViewport({scale:RENDER.scale});
    const ph = Math.round(vp0.height);
    const pw = Math.round(vp0.width);

    pagesEl.innerHTML = '';
    for(let i=1;i<=doc.numPages;i++){
      const wrap = document.createElement('div');
      wrap.className='page-wrap placeholder';
      wrap.style.width = pw+'px';
      wrap.style.height = ph+'px';
      wrap.dataset.page = i;
      const ph2 = document.createElement('div');
      ph2.className='ph-text';
      ph2.textContent = i + ' / ' + doc.numPages;
      wrap.appendChild(ph2);
      pagesEl.appendChild(wrap);
      RENDER.pending.add(i);
    }
    $('#pageTotal').textContent = '/ ' + doc.numPages;
    $('#pageJump').max = doc.numPages;
    $('#pageJump').value = 1;
    // 立即渲染可见的前几页
    renderVisible();
  }catch(e){
    pagesEl.innerHTML = '<div style="color:#e89a86;padding:60px;font-size:14px;">打开失败：'+e.message+'</div>';
  }
}

// ---------- Markdown 文档 ----------
// 与 PDF 同一张白纸、同一层满页水印；内容是连续排版，没有分页。
function fmtSize(n){
  return n >= 1048576 ? (n/1048576).toFixed(1) + ' MB'
                      : Math.max(1, Math.round(n/1024)) + ' KB';
}

function openMarkdown(entry, plain){
  RENDER = {doc:null, scale:BASE_SCALE, pending:new Set(), done:new Set()};
  document.body.classList.add('md-view');

  const text = new TextDecoder('utf-8').decode(plain);
  let html;
  try{
    html = marked.parse(text, {mangle:false, headerIds:false});
  }catch(e){
    html = '<pre>' + escXml(text) + '</pre>';
  }

  const wrap = document.createElement('div');
  wrap.className = 'page-wrap doc-md';
  const body = document.createElement('div');
  body.className = 'doc-body';
  body.innerHTML = html;
  wrap.appendChild(body);

  pagesEl.innerHTML = '';
  pagesEl.appendChild(wrap);
  $('#pageTotal').textContent = '';
  overlayWatermark(wrap, CURRENT.姓名);
}

// 渲染滚动视野附近的页
async function renderVisible(){
  const doc = RENDER.doc;
  if(!doc) return;
  const reader = document.getElementById('reader');
  const top = reader.scrollTop;
  const bottom = top + reader.clientHeight;
  const wraps = pagesEl.querySelectorAll('.page-wrap');

  const jobs = [];
  const LIMIT = 3;                 // 单次滚动最多渲染 3 页
  for(const wrap of wraps){
    const i = parseInt(wrap.dataset.page, 10);
    if(RENDER.done.has(i) || !RENDER.pending.has(i)) continue;
    const rt = wrap.offsetTop;
    const rb = rt + wrap.offsetHeight;
    // 上下各留半屏余量（范围太大会一次渲染十几页，阻塞滚动）
    const margin = reader.clientHeight * 0.5;
    if(rb < top - margin || rt > bottom + margin) continue;
    RENDER.pending.delete(i);
    jobs.push(renderOne(i, wrap));
    if(jobs.length >= LIMIT) break;
  }
  if(jobs.length) {
    await Promise.all(jobs);
    // 队列里还有就继续，但让出一帧，避免卡住滚动
    if(RENDER.pending.size) setTimeout(renderVisible, 60);
  }
}

async function renderOne(i, wrap){
  try{
    const page = await RENDER.doc.getPage(i);
    // 高分屏清晰渲染：canvas 按 devicePixelRatio 出图，CSS 尺寸保持布局尺寸
    const dpr = Math.max(1, window.devicePixelRatio || 1);
    const vp = page.getViewport({scale:RENDER.scale});
    const cv = document.createElement('canvas');
    cv.width = Math.floor(vp.width * dpr);
    cv.height = Math.floor(vp.height * dpr);
    cv.style.width = Math.floor(vp.width) + 'px';
    cv.style.height = Math.floor(vp.height) + 'px';
    wrap.innerHTML = '';
    wrap.appendChild(cv);
    await page.render({canvasContext: cv.getContext('2d'), viewport: vp,
      transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : null}).promise;
    wrap.style.width = Math.floor(vp.width)+'px';
    wrap.style.height = Math.floor(vp.height)+'px';
    overlayWatermark(wrap, CURRENT.姓名);
    RENDER.done.add(i);
  }catch(e){
    wrap.innerHTML = '<div class="ph-text">第 '+i+' 页渲染失败</div>';
  }
}

// ---------- 解密 ----------
async function decryptBytes(blob, entry){
  const salt = b64ToBytes(entry.salt);
  const nonce = b64ToBytes(entry.nonce);
  const ct = blob.slice(28);
  // 与服务端 encrypt_for 一致：PBKDF2(密钥|姓名, 文件盐, 1000)
  const enc = new TextEncoder();
  const pwBytes = enc.encode(CURRENT.__key + '|' + CURRENT.姓名);
  const base = await crypto.subtle.importKey('raw', pwBytes, 'PBKDF2', false, ['deriveBits']);
  const bits = await crypto.subtle.deriveBits(
    {name:'PBKDF2', salt:salt, iterations:1000, hash:'SHA-256'}, base, 256);
  const key = await crypto.subtle.importKey('raw', bits, 'AES-GCM', false, ['decrypt']);
  const plain = await crypto.subtle.decrypt({name:'AES-GCM', iv:nonce}, key, ct);
  return plain;
}

// ---------- 铺满水印 ----------
function overlayWatermark(wrap, who){
  const wm = document.createElement('div'); wm.className='wm';
  const now = new Date();
  const stamp = now.getFullYear()+'-'+String(now.getMonth()+1).padStart(2,'0')+'-'+String(now.getDate()).padStart(2,'0')
    +' '+String(now.getHours()).padStart(2,'0')+':'+String(now.getMinutes()).padStart(2,'0');
  const text = who + ' · ' + stamp;

  // 用一张小尺寸的 SVG 图平铺整页：background-repeat 平铺，
  // 一个 DOM 节点、零子节点 —— 比生成上百个 <text> 快得多。
  // 密度刻意放低：瓦片越大水印越稀疏，别盖过正文。
  const TW = 520, TH = 280;
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="'+TW+'" height="'+TH+'">'
    + '<text x="60" y="170" transform="rotate(-28 60 170)" font-family="sans-serif" '
    + 'font-size="16" fill="rgba(0,0,0,0.22)" letter-spacing="0.5">'
    + escXml(text) + '</text></svg>';
  const uri = 'url("data:image/svg+xml,' + encodeURIComponent(svg) + '")';
  wm.style.backgroundImage = uri;

  const lite = document.createElement('div'); lite.className='wm-lite';
  lite.innerHTML = '<i>'+escXml(who)+' · '+escXml(stamp)+'</i>';
  wrap.appendChild(wm); wrap.appendChild(lite);
}

function escXml(s){
  return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;')
    .replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

// ---------- 屏蔽下载 / 右键 ----------
document.addEventListener('contextmenu', e => { if(CURRENT) e.preventDefault(); });
document.addEventListener('dragstart', e => { if(CURRENT) e.preventDefault(); });
document.addEventListener('keydown', e => {
  if(CURRENT && (e.ctrlKey||e.metaKey) && ['s','p','S','P'].includes(e.key)) e.preventDefault();
});
// ---------- 缩放 ----------
function setScale(next){
  next = Math.max(0.6, Math.min(3, next));
  if(Math.abs(next - RENDER.scale) < 0.01) return;
  RENDER.scale = next;
  $('#zoomLabel').textContent = Math.round(next/BASE_SCALE*100) + '%';
  // 已渲染的页重画，未渲染的页按新比例重算占位高度
  const doc = RENDER.doc;
  if(!doc) return;
  RENDER.done.clear();
  RENDER.pending.clear();
  const wraps = [...pagesEl.querySelectorAll('.page-wrap')];
  // 先按第一页算新高度
  doc.getPage(1).then(p1 => {
    const vp = p1.getViewport({scale:next});
    const ph = Math.round(vp.height), pw = Math.round(vp.width);
    wraps.forEach(w => {
      w.style.width = pw+'px';
      w.style.height = ph+'px';
      w.classList.add('placeholder');
      w.innerHTML = '<div class="ph-text">'+w.dataset.page+'</div>';
      RENDER.pending.add(parseInt(w.dataset.page,10));
    });
    renderVisible();
  });
}

$('#zoomIn').onclick = () => setScale(RENDER.scale + 0.15);
$('#zoomOut').onclick = () => setScale(RENDER.scale - 0.15);

// ---------- 页码跳转 ----------
$('#pageJump').addEventListener('change', () => {
  const n = parseInt($('#pageJump').value, 10);
  const w = pagesEl.querySelector('.page-wrap[data-page="'+n+'"]');
  if(w) w.scrollIntoView({behavior:'smooth', block:'start'});
});

// 滚动时更新当前页码
function updateCurrentPage(){
  const reader = document.getElementById('reader');
  const mid = reader.scrollTop + reader.clientHeight*0.3;
  const wraps = [...pagesEl.querySelectorAll('.page-wrap')];
  let cur = 1;
  for(const w of wraps){
    if(w.offsetTop <= mid) cur = parseInt(w.dataset.page,10);
    else break;
  }
  if(document.activeElement !== $('#pageJump')) $('#pageJump').value = cur;
}

// 滚动时按需渲染
let scrollTick = false;
document.getElementById('reader').addEventListener('scroll', () => {
  if(scrollTick) return;
  scrollTick = true;
  requestAnimationFrame(() => { scrollTick = false; renderVisible(); updateCurrentPage(); });
}, {passive:true});

// ---------- 文件搜索弹层 ----------
// 点「文件列表」→ 屏幕中间弹搜索框，边打字边过滤，点文件直接打开
const picker = $('#filePicker'), pickerSearch = $('#pickerSearch'), pickerList = $('#pickerList');

function renderPickerList(q){
  const s = (q||'').trim().toLowerCase();
  const hits = CURRENT_FILES.filter(f => !s
    || (f.标题||'').toLowerCase().includes(s)
    || (f.说明||'').toLowerCase().includes(s)
    || (f.id||'').toLowerCase().includes(s));
  pickerList.innerHTML = hits.length ? hits.map(f =>
    `<button class="picker-item" data-id="${f.id}"><span>${f.标题}</span><small>${fmtSize(f.bytes)}</small></button>`
  ).join('') : '<div class="picker-empty">没有匹配的文件</div>';
  pickerList.querySelectorAll('.picker-item').forEach(b => {
    b.onclick = () => { closePicker(); openFile(b.dataset.id); };
  });
}
function openPicker(){
  pickerSearch.value = '';
  renderPickerList('');
  picker.hidden = false;
  pickerSearch.focus();
}
function closePicker(){ picker.hidden = true; }

$('#menuToggle').onclick = openPicker;
picker.addEventListener('click', e => { if(e.target === picker) closePicker(); });
pickerSearch.addEventListener('input', () => renderPickerList(pickerSearch.value));
document.addEventListener('keydown', e => {
  if(e.key === 'Escape' && !picker.hidden) closePicker();
});
</script>
</body>
</html>
"""


if __name__ == "__main__":
    args = sys.argv[1:]

    if "--add-person" in args:
        i = args.index("--add-person")
        name = args[i+1] if len(args) > i+1 else "未命名"
        role = args[i+2] if len(args) > i+2 else ""
        p, isnew = add_person(name, note=role)
        if isnew:
            print("已添加授权人：%s" % p["姓名"])
            print("密钥：%s" % p["密钥明文"])
            print("密钥已写入：%s" % export_keys())
        else:
            print("已存在：%s" % p["姓名"])

    elif "--add-file" in args:
        i = args.index("--add-file")
        src = args[i+1]
        f, isnew = add_file(src)
        print(("已登记：%s" % f["标题"]) if isnew else ("已存在：%s" % f["标题"]))

    elif "--offline" in args:
        i = args.index("--offline")
        name = args[i+1] if len(args) > i+1 else ""
        out = args[i+2] if len(args) > i+2 and not args[i+2].startswith("--") else None
        path, n, size = build_offline(name, out)
        print("离线包已生成：%s（%d 份文件，%.1f MB）" % (path, n, size / 1048576.0))
        print("发给对方：微信传文件 → 手机上「用浏览器打开」→ 输入密钥 + 姓名")

    else:
        r = build_share()
        print("生成完成：%d 位授权人 / %d 份文件 / %d 个密文" %
              (len(r["人"]), len(r["文件"]), r["密文数"]))
