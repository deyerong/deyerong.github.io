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


# ------------------------------------------------------------------ 配置

def load_conf():
    conf = read_json(CONF, {})
    conf.setdefault("授权人", [])
    conf.setdefault("文件", [])
    return conf


def save_conf(conf):
    write_json(CONF, conf)


def add_person(name, note="", role=""):
    conf = load_conf()
    for p in conf["授权人"]:
        if p["姓名"] == name:
            return p, False
    salt = secrets.token_bytes(16)
    key = rand_secret()
    p = {
        "姓名": name,
        "备注": note,
        "身份": role,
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
    """把 分享文件/ 里的一个 PDF 登记进配置。"""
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
                "enc": "f/" + fname,
                "salt": meta["salt"],
                "nonce": meta["nonce"],
                "bytes": len(data),
            })
        manifest[str(pi)] = entries

    # ---- 授权人元数据（不含密钥明文，只含校验哈希）----
    auth = []
    for pi, person in enumerate(people):
        salt = b64d(person["盐"])
        digest = pbkdf2(person["密钥明文"], salt, person.get("迭代", PBKDF2_ITER))
        auth.append({
            "i": pi,
            "姓名": person["姓名"],
            "身份": person.get("身份", ""),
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
    return {
        "人": [p["姓名"] for p in people],
        "文件": [f["标题"] for f in files],
        "密文数": sum(len(v) for v in manifest.values()),
    }


def render_page(auth, files, manifest):
    """生成 share/index.html。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("pw", WATERMARK_PY)
    pw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pw)

    page = PAGE_HTML
    page = page.replace("__AUTH__", json.dumps(auth, ensure_ascii=False))
    page = page.replace("__MANIFEST__", json.dumps(manifest, ensure_ascii=False))
    page = page.replace("__FILES__", json.dumps(
        [{"id": f["id"], "标题": f["标题"], "说明": f.get("说明", "")} for f in files],
        ensure_ascii=False))
    return page


# ------------------------------------------------------------------ 页面

PAGE_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>分享文件 · 德业荣的照片墙</title>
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
.bar-who{margin-left:auto;display:flex;align-items:center;gap:10px;font-size:13px;color:var(--muted);}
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
.page-wrap canvas{display:block;max-width:100%;height:auto;}
/* 铺满页面的水印层 */
.wm{position:absolute;inset:0;pointer-events:none;overflow:hidden;z-index:5;}
/* 单个 SVG 平铺层，比上百个 span 省内存得多 */
.wm svg{position:absolute;left:0;top:0;width:100%;height:100%;}
.wm-lite{position:absolute;inset:0;pointer-events:none;z-index:6;}
.wm-lite i{position:absolute;right:12px;bottom:9px;font-style:normal;font-size:12px;
  color:rgba(0,0,0,.45);letter-spacing:.04em;
  background:rgba(255,255,255,.55);padding:2px 7px;border-radius:3px;}
.reader-hint{position:absolute;left:0;right:0;bottom:0;padding:10px;text-align:center;
  font-size:12px;color:#5f5c56;pointer-events:none;}

@media (max-width:760px){
  .wrap{flex-direction:column;}
  .menu{width:auto;height:auto;max-height:168px;border-right:0;border-bottom:1px solid var(--line);}
  .bar{padding:10px 14px;}
  .bar-title span{display:none;}
}
</style>
</head>
<body class="locked">

<!-- ================= 登录 ================= -->
<div id="gate">
  <form class="gate-card" id="gateForm" autocomplete="off">
    <div class="gate-logo">DEYERONG · SHARED FILES</div>
    <h1 class="gate-title">分享文件</h1>
    <p class="gate-sub">输入作者提供的密钥与姓名，即可查看分享给你的文件。<br>页面全程加水印，请勿转发或外传。</p>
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
    <div class="bar-who">
      <span>当前访问者</span><b id="who">—</b>
      <button class="bar-btn" id="menuToggle" type="button">文件列表</button>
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

<script type="module">
import * as pdfjsLib from './vendor/pdf.min.js';
pdfjsLib.GlobalWorkerOptions.workerSrc = './vendor/pdf.worker.min.js';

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
  $('#who').textContent = person.姓名 + (person.身份 ? '（'+person.身份+'）' : '');
  $('#fcount').textContent = CURRENT_FILES.length + ' 份';
  if(CURRENT_FILES.length) openFile(CURRENT_FILES[0].id);
}

function renderMenu(){
  menuList.innerHTML = CURRENT_FILES.map(f =>
    `<button class="menu-item" data-id="${f.id}">${f.标题}<small>${(f.bytes/1048576).toFixed(1)} MB</small></button>`
  ).join('');
  menuList.querySelectorAll('.menu-item').forEach(b => {
    b.onclick = () => openFile(b.dataset.id);
  });
}

// ---------- 打开文件 ----------
async function openFile(id){
  const entry = CURRENT_FILES.find(f => f.id === id);
  if(!entry) return;
  renderedId = id;
  menuList.querySelectorAll('.menu-item').forEach(b => b.classList.toggle('on', b.dataset.id===id));
  pagesEl.innerHTML = '<div style="color:#6f6c66;padding:60px;font-size:14px;">正在解密并渲染…</div>';

  try{
    const buf = await fetch(entry.enc, {cache:'no-store'}).then(r=>r.arrayBuffer());
    const plain = await decryptBytes(new Uint8Array(buf), entry);
    const doc = await pdfjsLib.getDocument({data: plain}).promise;
    pagesEl.innerHTML = '';
    for(let i=1;i<=doc.numPages;i++){
      const page = await doc.getPage(i);
      const vp = page.getViewport({scale: 1.35});
      const wrap = document.createElement('div'); wrap.className='page-wrap';
      const cv = document.createElement('canvas');
      cv.width = vp.width; cv.height = vp.height;
      wrap.appendChild(cv);
      pagesEl.appendChild(wrap);
      await page.render({canvasContext: cv.getContext('2d'), viewport: vp}).promise;
      overlayWatermark(wrap, CURRENT.姓名);
    }
  }catch(e){
    pagesEl.innerHTML = '<div style="color:#e89a86;padding:60px;font-size:14px;">打开失败：'+e.message+'</div>';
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
  const text = who + ' · 授权查看 · ' + stamp;
  const w = wrap.offsetWidth || 800, h = wrap.offsetHeight || 1100;

  // 用一个 SVG 平铺整页：一个节点代替上百个 span
  const stepX = 210, stepY = 105;
  const lines = [];
  for(let y=-h; y<h*2; y+=stepY){
    for(let x=-w; x<w*2; x+=stepX){
      lines.push('<text x="'+x+'" y="'+y+'" transform="rotate(-28 '+x+' '+y+')"'
        + ' font-size="14" fill="rgba(0,0,0,0.26)" letter-spacing="0.5">'
        + escXml(text) + '</text>');
    }
  }
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="'+w+'" height="'+h+'">'
    + lines.join('') + '</svg>';
  wm.innerHTML = svg;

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
$('#menuToggle').onclick = () => {
  document.querySelector('.wrap').classList.toggle('menu-open');
  $('#menu').scrollIntoView({behavior:'smooth'});
};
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
        p, isnew = add_person(name, role=role)
        if isnew:
            print("已添加授权人：%s" % p["姓名"])
            print("密钥：%s" % p["密钥明文"])
        else:
            print("已存在：%s" % p["姓名"])

    elif "--add-file" in args:
        i = args.index("--add-file")
        src = args[i+1]
        f, isnew = add_file(src)
        print(("已登记：%s" % f["标题"]) if isnew else ("已存在：%s" % f["标题"]))

    else:
        r = build_share()
        print("生成完成：%d 位授权人 / %d 份文件 / %d 个密文" %
              (len(r["人"]), len(r["文件"]), r["密文数"]))
