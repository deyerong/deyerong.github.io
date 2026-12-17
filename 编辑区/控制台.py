# -*- coding: utf-8 -*-
"""
德业荣的照片墙 · 可视化控制台
------------------------------------------------
本地启动一个网页面板，双击 打开控制台.bat 即可。
面板能做的：
  · 看站点状态（git 改动、线上是否已同步、当前帧数）
  · 可视化编辑每张照片的标题 / 题材 / 说明 / 时间 / 器材
  · 拖拽新照片进来，自动加入照片集
  · 一键预览 / 一键发布上线，实时看日志

用法： python 编辑区/控制台.py [--port 8890]
"""
import argparse
import hashlib
import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from urllib.parse import urlparse, parse_qs, unquote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDIT = os.path.join(ROOT, "编辑区")
SITE = ROOT                        # 站点根 = 仓库根
ASSETS = os.path.join(ROOT, "assets")   # 站点静态产物（主图/cards/thumbs/css/js）
CONFIG = os.path.join(EDIT, "站点配置.json")
PANEL = os.path.join(EDIT, "控制台.html")
LIVE = "https://deyerong.github.io/"

BUILD_SCRIPT = os.path.join(EDIT, "生成网页.py")

def fetch(url, timeout=8):
    """取回网页内容。失败返回空字符串（不抛异常，保证面板不会卡死）。

    注意：走系统默认的代理设置 —— 这台机器直连 GitHub 会 SSL 握手超时，
    必须经由 HTTP_PROXY 才能访问。
    """
    try:
        return urllib.request.urlopen(url, timeout=timeout).read().decode("utf-8", "ignore")
    except Exception:
        return ""


# ============================================================ 工具

def read_config():
    with open(CONFIG, encoding="utf-8") as f:
        return json.load(f)


def write_config(cfg):
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def run(cmd, cwd=None, timeout=120):
    """执行命令。cmd 可以是字符串（走 shell）或列表（不走 shell，更安全）。"""
    try:
        if isinstance(cmd, list):
            p = subprocess.run(cmd, cwd=cwd, capture_output=True,
                               text=True, encoding="utf-8", errors="replace",
                               timeout=timeout)
        else:
            p = subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True,
                               text=True, encoding="utf-8", errors="replace",
                               timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 1, "命令超时"


def git(*args):
    """跑 git 命令，返回输出（去掉错误输出）。"""
    rc, out = run(["git"] + list(args), SITE)
    return out.strip() if rc == 0 else ""


# ============================================================ 状态

def status():
    cfg = read_config()
    total = sum(len(c.get("照片", [])) for c in cfg.get("照片集", []))

    # git 状态
    branch = git("rev-parse", "--abbrev-ref", "HEAD") or "?"
    head = git("log", "-1", "--pretty=format:%h %s") or "?"
    changed = git("status", "--porcelain")
    n_changed = len([x for x in changed.splitlines() if x.strip()])

    # 线上同步状态
    live = {"ok": False, "version": None, "note": ""}
    html = fetch(LIVE, timeout=8)
    if html:
        m = re.search(r"style\.([0-9a-f]{8})\.css", html)
        live["ok"] = True
        live["version"] = m.group(1) if m else None
    else:
        live["note"] = "暂时连不上线上（不影响本地操作）"

    # 本地将要发布的版本
    css_path = None
    for f in os.listdir(SITE) if os.path.isdir(SITE) else []:
        if re.fullmatch(r"style\.[0-9a-f]{8}\.css", f):
            css_path = os.path.join(SITE, f)
    local_version = os.path.basename(css_path).split(".")[1] if css_path else None

    synced = bool(live["version"] and local_version == live["version"])

    return {
        "branch": branch,
        "head": head,
        "changed": n_changed,
        "total": total,
        "collections": [{"id": c.get("id"), "title": c.get("标题"), "n": len(c.get("照片", []))}
                        for c in cfg.get("照片集", [])],
        "live": live,
        "localVersion": local_version,
        "synced": synced,
        "site": SITE,
        "edit": EDIT,
    }


# ============================================================ 构建 / 发布

_job_lock = threading.Lock()
_job_state = {"running": False, "stage": "", "logs": [], "result": ""}


def _log(line):
    with _job_lock:
        _job_state["logs"].append(line)
        if len(_job_state["logs"]) > 400:
            del _job_state["logs"][:200]


def build_and_publish(publish=True):
    """跑生成脚本；publish=True 时再提交推送并等上线。"""
    with _job_lock:
        if _job_state["running"]:
            return {"ok": False, "msg": "已有任务在运行"}
        _job_state.update({"running": True, "stage": "构建中", "logs": [], "result": ""})

    try:
        args = [sys.executable, BUILD_SCRIPT, "--publish" if publish else "--preview"]
        _log("$ python 生成网页.py " + ("--publish" if publish else "--preview"))
        p = subprocess.Popen(args, cwd=ROOT, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace", bufsize=1)
        for line in p.stdout:
            line = line.rstrip()
            if line:
                _log(line)
                if "等待站点更新" in line:
                    with _job_lock:
                        _job_state["stage"] = "等待 GitHub Pages 更新"
                elif "[3/4]" in line:
                    with _job_lock:
                        _job_state["stage"] = "提交并推送"
        p.wait()

        ok = p.returncode == 0
        with _job_lock:
            _job_state["result"] = "完成" if ok else "失败（退出码 %s）" % p.returncode
            _job_state["stage"] = "完成" if ok else "出错"
        return {"ok": ok}
    except Exception as e:
        _log("异常：%s" % e)
        with _job_lock:
            _job_state["running"] = False
            _job_state["stage"] = "出错"
            _job_state["result"] = str(e)
        return {"ok": False, "msg": str(e)}
    finally:
        with _job_lock:
            _job_state["running"] = False


def job_state():
    with _job_lock:
        return dict(_job_state)


# ============================================================ 照片管理

def save_photo_meta(payload):
    """保存某张照片的元信息。"""
    cfg = read_config()
    cid = payload.get("collection")
    fname = payload.get("file")
    found = False
    for col in cfg.get("照片集", []):
        if col.get("id") != cid:
            continue
        for ph in col.get("照片", []):
            if ph.get("文件") != fname:
                continue
            for k in ("标题", "题材", "说明", "时间", "器材", "alt"):
                if k in payload:
                    ph[k] = payload[k]
            found = True
    if not found:
        return {"ok": False, "msg": "没找到这张照片"}
    write_config(cfg)
    return {"ok": True}


def add_photo(payload):
    """把一张新照片加入照片集（原图存 素材/<作品集名>/）。"""
    cfg = read_config()
    cid = payload.get("collection")
    src = payload.get("source")   # 相对于项目的路径

    if not src or not os.path.isfile(os.path.join(ROOT, src)):
        return {"ok": False, "msg": "找不到原图：%s" % src}

    base = os.path.splitext(os.path.basename(src))[0]
    safe = re.sub(r"[^\w\-一-鿿]", "_", base)
    fname = "%s.jpg" % safe
    i = 1
    while any(ph.get("文件") == fname
               for c in cfg.get("照片集", []) for ph in c.get("照片", [])):
        fname = "%s-%d.jpg" % (safe, i)
        i += 1

    target_col = None
    for col in cfg.get("照片集", []):
        if col.get("id") == cid:
            target_col = col
    if not target_col:
        return {"ok": False, "msg": "没找到照片集 %s" % cid}

    target_col.setdefault("照片", []).append({
        "文件": fname,
        "源": src.replace("\\", "/"),
        "裁切": payload.get("mode", "fit"),
        "比例": payload.get("ratio", "4:5"),
        "横": 0.5, "纵": 0.5,
        "主图宽": 1200, "卡片宽": 1200,
        "标题": payload.get("title") or base,
        "题材": payload.get("group") or "未分类",
        "说明": payload.get("desc") or "",
        "时间": "", "器材": "",
    })
    write_config(cfg)
    return {"ok": True, "file": fname}


def remove_photo(payload):
    cfg = read_config()
    cid = payload.get("collection")
    fname = payload.get("file")
    for col in cfg.get("照片集", []):
        if col.get("id") != cid:
            continue
        col["照片"] = [ph for ph in col.get("照片", []) if ph.get("文件") != fname]
    write_config(cfg)
    return {"ok": True}


# ============================================================ 作品集与上传

def safe_name(text, fallback="新作品集"):
    """把标题转成安全的文件夹名。"""
    t = re.sub(r"[\\/:*?\"<>|]+", "-", (text or "").strip())
    t = t.strip(". ")
    return t or fallback


def collection_dir(title):
    """作品集对应的素材文件夹：素材/<作品集名>/"""
    return os.path.join(ROOT, "素材", safe_name(title))


def new_collection(payload):
    """新建作品集：建文件夹 + 写进配置。"""
    cfg = read_config()
    title = (payload.get("标题") or payload.get("title") or "").strip()
    if not title:
        return {"ok": False, "msg": "请填写作品集名字"}

    cid = payload.get("id") or ("c%d" % (int(time.time()) % 100000))
    for c in cfg.get("照片集", []):
        if c.get("id") == cid or c.get("标题") == title:
            return {"ok": False, "msg": "同名作品集已存在"}

    folder = collection_dir(title)
    os.makedirs(folder, exist_ok=True)

    col = {
        "id": cid,
        "标题": title,
        "副标题": payload.get("副标题") or "",
        "年月": payload.get("年月") or "",
        "照片": [],
    }
    cfg.setdefault("照片集", []).append(col)
    write_config(cfg)
    return {"ok": True, "id": cid, "folder": os.path.relpath(folder, ROOT).replace("\\", "/")}


def upload_photos(collection_id, files, meta):
    """接收上传的图片：存进该作品集的文件夹，并加入配置。

    files: [(文件名, 二进制内容), ...]
    meta:  {"标题": ..., "题材": ..., "说明": ..., "裁切": ...}
    """
    cfg = read_config()
    target = None
    for c in cfg.get("照片集", []):
        if c.get("id") == collection_id:
            target = c
    if not target:
        return {"ok": False, "msg": "找不到照片集"}

    folder = collection_dir(target.get("标题", ""))
    os.makedirs(folder, exist_ok=True)

    added = []
    for fname, data in files:
        base = os.path.splitext(os.path.basename(fname))[0]
        ext = os.path.splitext(fname)[1].lower()
        if ext not in (".jpg", ".jpeg", ".png", ".webp"):
            continue
        safe = re.sub(r"[^\w\-一-鿿]", "_", base).strip("_") or "photo"

        # 原图文件名不重复
        stem, i = safe, 1
        while os.path.exists(os.path.join(folder, stem + ext)):
            stem = "%s-%d" % (safe, i)
            i += 1
        with open(os.path.join(folder, stem + ext), "wb") as f:
            f.write(data)

        # 网页上的文件名
        webname = stem + ".jpg"
        j = 1
        while any(ph.get("文件") == webname
                   for c in cfg.get("照片集", []) for ph in c.get("照片", [])):
            webname = "%s-%d.jpg" % (stem, j)
            j += 1

        rel = os.path.relpath(os.path.join(folder, stem + ext), ROOT).replace("\\", "/")
        target.setdefault("照片", []).append({
            "文件": webname,
            "源": rel,
            "裁切": meta.get("裁切") or "fit",
            "比例": meta.get("比例") or "4:5",
            "横": 0.5, "纵": 0.5,
            "主图宽": 1200, "卡片宽": 1200,
            "标题": meta.get("标题") or base,
            "题材": meta.get("题材") or "未分类",
            "说明": meta.get("说明") or "",
            "时间": "", "器材": "",
        })
        added.append(webname)

    write_config(cfg)
    return {"ok": True, "added": added, "folder": os.path.relpath(folder, ROOT).replace("\\", "/")}


# ============================================================ 分享照片（作品集）

PHOTO_CONF = os.path.join(EDIT, "分发配置.json")
PHOTO_SCRIPT = os.path.join(EDIT, "生成分发页.py")


def _photo_conf():
    if not os.path.isfile(PHOTO_CONF):
        return {"接收人": []}
    with open(PHOTO_CONF, "r", encoding="utf-8") as f:
        d = json.load(f)
    d.setdefault("接收人", [])
    return d


def _write_photo_conf(d):
    with open(PHOTO_CONF, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


def photo_state():
    """照片分发的当前状态。"""
    conf = _photo_conf()
    people = []
    for r in conf["接收人"]:
        people.append({
            "姓名": r.get("姓名", ""),
            "用途": r.get("用途", ""),
            "备注": r.get("备注", ""),
            "密钥": r.get("密钥明文", ""),
            "token": r.get("token", ""),
            "编号": r.get("编号", ""),
            "日期": r.get("日期", ""),
            "已停用": r.get("已停用", False),
            "设备码白名单": r.get("设备码白名单", []),
        })
    photos_dir = os.path.join(ROOT, "share", "photos")
    built = 0
    if os.path.isdir(photos_dir):
        for d in os.listdir(photos_dir):
            if os.path.isfile(os.path.join(photos_dir, d, "index.html")):
                built += 1
    return {
        "people": people,
        "built": built,
        "url": "https://deyerong.github.io/share/photos/",
        "pageExists": os.path.isfile(os.path.join(photos_dir, "index.html")),
    }


def photo_add_person(payload):
    """新增照片分发的接收人，返回密钥。"""
    name = (payload.get("姓名") or "").strip()
    use = (payload.get("用途") or "仅供本人查看").strip()
    if not name:
        return {"ok": False, "msg": "请填写姓名"}
    conf = _photo_conf()
    for r in conf["接收人"]:
        if r.get("姓名") == name:
            return {"ok": False, "msg": "该姓名已存在（密钥见列表）"}
    import importlib.util
    spec = importlib.util.spec_from_file_location("pd", PHOTO_SCRIPT)
    pd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pd)
    rec = pd.add_recipient(name, use, note=payload.get("备注", ""))
    return {"ok": True, "姓名": rec["姓名"], "密钥": rec["密钥明文"]}


def photo_toggle_person(payload):
    name = (payload.get("姓名") or "").strip()
    conf = _photo_conf()
    for r in conf["接收人"]:
        if r.get("姓名") == name:
            r["已停用"] = not r.get("已停用", False)
            _write_photo_conf(conf)
            return {"ok": True, "已停用": r["已停用"]}
    return {"ok": False, "msg": "找不到该接收人"}


def photo_bind_device(payload):
    """把设备码加入该接收人的白名单。"""
    name = (payload.get("姓名") or "").strip()
    code = (payload.get("设备码") or "").strip().upper().replace("-", "")
    if not code:
        return {"ok": False, "msg": "请填写设备码"}
    conf = _photo_conf()
    for r in conf["接收人"]:
        if r.get("姓名") == name:
            lst = r.setdefault("设备码白名单", [])
            if code not in lst:
                lst.append(code)
            _write_photo_conf(conf)
            return {"ok": True, "设备码白名单": lst}
    return {"ok": False, "msg": "找不到该接收人"}


def photo_build():
    """重新生成分发页（含水印图片）。"""
    if not os.path.isfile(PHOTO_SCRIPT):
        return {"ok": False, "msg": "找不到生成分发页脚本"}
    rc, out = run([sys.executable, PHOTO_SCRIPT], ROOT, timeout=900)
    ok = "生成分发页" in out
    return {"ok": ok, "msg": "已生成分发页" if ok else out.strip()[-500:]}


# ============================================================ 分享文件（PDF）

SHARE_CONF = os.path.join(EDIT, "分享配置.json")
SHARE_SRC = os.path.join(ROOT, "分享文件")
SHARE_SCRIPT = os.path.join(EDIT, "生成分享页.py")


def _share_conf():
    """读分享配置。密钥明文只存在这个本地文件里（已 gitignore）。"""
    if not os.path.isfile(SHARE_CONF):
        return {"授权人": [], "文件": []}
    with open(SHARE_CONF, "r", encoding="utf-8") as f:
        d = json.load(f)
    d.setdefault("授权人", [])
    d.setdefault("文件", [])
    return d


def _write_share_conf(d):
    with open(SHARE_CONF, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


def share_state():
    """分享页的当前状态：授权人、文件、密文是否已生成。"""
    conf = _share_conf()
    people = []
    for p in conf["授权人"]:
        people.append({
            "姓名": p.get("姓名", ""),
            "备注": p.get("备注", ""),
            "备注": p.get("备注", ""),
            "密钥": p.get("密钥明文", ""),
            "启用": p.get("启用", True),
            "设备码白名单": p.get("设备码白名单", []),
            "创建时间": p.get("创建时间", ""),
        })
    files = []
    for f in conf["文件"]:
        src = os.path.join(SHARE_SRC, f.get("源", ""))
        files.append({
            "id": f.get("id", ""),
            "标题": f.get("标题", ""),
            "说明": f.get("说明", ""),
            "源": f.get("源", ""),
            "大小": f.get("大小", 0),
            "存在": os.path.isfile(src),
        })
    enc_dir = os.path.join(ROOT, "share", "f")
    built = len(os.listdir(enc_dir)) if os.path.isdir(enc_dir) else 0
    return {
        "people": people,
        "files": files,
        "built": built,
        "shareUrl": "https://deyerong.github.io/share/",
        "pageExists": os.path.isfile(os.path.join(ROOT, "share", "index.html")),
    }


def share_add_person(payload):
    """新增授权人，返回生成的密钥（只在这里显示一次给用户抄走）。"""
    name = (payload.get("姓名") or "").strip()
    if not name:
        return {"ok": False, "msg": "请填写姓名"}
    conf = _share_conf()
    for p in conf["授权人"]:
        if p["姓名"] == name:
            return {"ok": False, "msg": "该姓名已存在（密钥见列表）"}
    import importlib.util
    spec = importlib.util.spec_from_file_location("sp", SHARE_SCRIPT)
    sp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sp)
    rec, _ = sp.add_person(name, note=payload.get("备注", ""))
    return {"ok": True, "姓名": rec["姓名"], "密钥": rec["密钥明文"]}


def share_toggle_person(payload):
    """启用/停用某个授权人。"""
    name = (payload.get("姓名") or "").strip()
    conf = _share_conf()
    for p in conf["授权人"]:
        if p["姓名"] == name:
            p["启用"] = not p.get("启用", True)
            _write_share_conf(conf)
            return {"ok": True, "启用": p["启用"]}
    return {"ok": False, "msg": "找不到该授权人"}


def share_reveal_key(payload):
    """重新显示某个人的密钥（作者本人用）。"""
    name = (payload.get("姓名") or "").strip()
    conf = _share_conf()
    for p in conf["授权人"]:
        if p["姓名"] == name:
            return {"ok": True, "密钥": p.get("密钥明文", "")}
    return {"ok": False, "msg": "找不到该授权人"}


def share_bind_device(payload):
    """把某个设备码加入白名单（作者给该人开通这台设备）。"""
    name = (payload.get("姓名") or "").strip()
    code = (payload.get("设备码") or "").strip().upper().replace("-", "")
    if not code:
        return {"ok": False, "msg": "请填写设备码"}
    conf = _share_conf()
    for p in conf["授权人"]:
        if p["姓名"] == name:
            lst = p.setdefault("设备码白名单", [])
            if code not in lst:
                lst.append(code)
            _write_share_conf(conf)
            return {"ok": True, "设备码白名单": lst}
    return {"ok": False, "msg": "找不到该授权人"}


def share_unbind_device(payload):
    """移除设备码（解除某台设备的绑定）。"""
    name = (payload.get("姓名") or "").strip()
    code = (payload.get("设备码") or "").strip().upper().replace("-", "")
    conf = _share_conf()
    for p in conf["授权人"]:
        if p["姓名"] == name:
            lst = p.setdefault("设备码白名单", [])
            if code in lst:
                lst.remove(code)
            _write_share_conf(conf)
            return {"ok": True, "设备码白名单": lst}
    return {"ok": False, "msg": "找不到该授权人"}


def share_add_file(payload):
    """把 分享文件/ 里的 PDF 登记进分享清单。"""
    src_name = (payload.get("源") or "").strip()
    if not src_name:
        return {"ok": False, "msg": "请选择文件"}
    full = os.path.join(SHARE_SRC, src_name)
    if not os.path.isfile(full):
        return {"ok": False, "msg": "文件不存在：%s" % src_name}
    conf = _share_conf()
    for f in conf["文件"]:
        if f.get("源") == src_name:
            return {"ok": False, "msg": "该文件已登记"}
    import importlib.util
    spec = importlib.util.spec_from_file_location("sp", SHARE_SCRIPT)
    sp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sp)
    rec, _ = sp.add_file(src_name, title=payload.get("标题", ""),
                          desc=payload.get("说明", ""))
    return {"ok": True, "标题": rec["标题"]}


def share_remove_file(payload):
    fid = (payload.get("id") or "").strip()
    conf = _share_conf()
    before = len(conf["文件"])
    conf["文件"] = [f for f in conf["文件"] if f.get("id") != fid]
    _write_share_conf(conf)
    return {"ok": len(conf["文件"]) < before}


def share_scan_files():
    """扫描 分享文件/ 目录里还没登记的 PDF。"""
    items = []
    if os.path.isdir(SHARE_SRC):
        conf = _share_conf()
        known = {f.get("源") for f in conf["文件"]}
        for fn in sorted(os.listdir(SHARE_SRC)):
            if fn.lower().endswith(".pdf"):
                items.append({"名称": fn, "已登记": fn in known,
                              "大小": os.path.getsize(os.path.join(SHARE_SRC, fn))})
    return items


def share_build():
    """重新生成 share/（加密 + 页面）。"""
    if not os.path.isfile(SHARE_SCRIPT):
        return {"ok": False, "msg": "找不到生成分享页脚本"}
    rc, out = run([sys.executable, SHARE_SCRIPT], ROOT, timeout=600)
    ok = "生成完成" in out
    return {"ok": ok, "msg": out.strip()[-600:] if not ok else "已生成",
            "out": out.strip()[-400:]}


def list_sources():
    """列出可添加的源文件（素材/ 下的图片）。

    已经在某个照片集里用过的源文件会被标为「已使用」但仍列出，
    这样用户能看懂哪个原图对应哪张照片。
    """
    cfg = read_config()
    used = {}
    for col in cfg.get("照片集", []):
        for ph in col.get("照片", []):
            src = ph.get("源")
            if src:
                used[src.replace("\\", "/")] = "%s / %s" % (col.get("标题", ""), ph.get("标题", ""))

    out = []
    for base, label in [(os.path.join(ROOT, "素材"), "素材")]:
        if not os.path.isdir(base):
            continue
        for dirpath, _, files in os.walk(base):
            for fn in sorted(files):
                if not fn.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                    continue
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, ROOT).replace("\\", "/")
                if rel.startswith("assets/"):
                    continue
                out.append({
                    "path": rel,
                    "label": label,
                    "name": os.path.splitext(fn)[0],
                    "used": used.get(rel, ""),
                })
    return out


def preview_assets():
    """给前端用的缩略图：返回 assets/cards 下现有图的文件名。"""
    cards = []
    cdir = os.path.join(ASSETS, "cards")
    if os.path.isdir(cdir):
        for fn in sorted(os.listdir(cdir)):
            if fn.lower().endswith(".jpg"):
                cards.append(fn)
    return cards


# ============================================================ HTTP

class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=EDIT, **kw)

    def log_message(self, *a):
        pass

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except Exception:
            self.close_connection = True

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            if self._serve_static():
                return
            self._route_get()
        except Exception as e:
            self._json({"ok": False, "error": str(e)}, 500)

    def _serve_static(self):
        """本地静态映射，供面板预览：
        /assets/* → 仓库根 assets/（站点产物缩略图）
        /site/*   → 仓库根（完整站点预览，index.html 里的相对路径会自然落到 /site/assets/*）
        返回 True 表示已处理本次请求。
        """
        p = unquote(urlparse(self.path).path)
        if p.startswith("/assets/"):
            base, rel = ASSETS, p[len("/assets/"):]
        elif p.startswith("/site/"):
            base, rel = ROOT, p[len("/site/"):]
        else:
            return False

        full = os.path.normpath(os.path.join(base, *rel.split("/")))
        if not full.startswith(os.path.normpath(base)) or not os.path.isfile(full):
            self._json({"ok": False, "error": "not found"}, 404)
            return True

        ctype = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                 ".webp": "image/webp", ".css": "text/css", ".js": "text/javascript",
                 ".html": "text/html; charset=utf-8", ".pdf": "application/pdf",
                 ".svg": "image/svg+xml", ".json": "application/json",
                 }.get(os.path.splitext(full)[1].lower(), "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(os.path.getsize(full)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with open(full, "rb") as f:
            self.wfile.write(f.read())
        return True

    def _route_get(self):
        u = urlparse(self.path)
        p = u.path

        if p == "/api/status":
            return self._json(status())

        if p == "/api/job":
            return self._json(job_state())

        if p == "/api/sources":
            return self._json({"items": list_sources()})

        if p == "/api/preview":
            return self._json({"cards": preview_assets()})

        if p == "/api/config":
            return self._json(read_config())

        # ---- 分享照片 ----
        if p == "/api/photo-state":
            return self._json(photo_state())

        # ---- 分享文件（PDF）----
        if p == "/api/share-state":
            return self._json(share_state())

        if p == "/api/share-scan":
            return self._json({"items": share_scan_files()})

        if p == "/" or p == "/index.html":
            if not os.path.isfile(PANEL):
                return self._json({"ok": False, "msg": "控制台页面缺失"}, 404)
            body = open(PANEL, "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return self.wfile.write(body)

        # 站点静态资源（预览用）：/cards/xxx.jpg /thumbs/xxx.jpg /01-共舞.jpg
        if p.startswith("/site/"):
            rel = unquote(p[len("/site/"):])
            full = os.path.normpath(os.path.join(SITE, *rel.split("/")))
            # 目录路径自动补 index.html（本地预览与线上行为一致）
            if full.startswith(SITE) and os.path.isdir(full):
                idx = os.path.join(full, "index.html")
                if os.path.isfile(idx):
                    full = idx
            if not full.startswith(SITE) or not os.path.isfile(full):
                return self._json({"ok": False}, 404)
            ext = os.path.splitext(full)[1].lower()
            types = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                     ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                     ".mjs": "text/javascript; charset=utf-8",
                     ".html": "text/html; charset=utf-8", ".svg": "image/svg+xml",
                     ".pdf": "application/pdf", ".json": "application/json; charset=utf-8",
                     ".bin": "application/octet-stream"}
            body = open(full, "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", types.get(ext, "application/octet-stream"))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return self.wfile.write(body)

        return super().do_GET()

    def _read_multipart(self):
        """解析 multipart/form-data，返回 (files, fields)。

        files: [(文件名, 内容), ...]
        fields: {名: 值}
        """
        ctype = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in ctype:
            return [], {}
        m = re.search(r'boundary=(?:"([^"]+)"|([^;]+))', ctype)
        if not m:
            return [], {}
        boundary = (m.group(1) or m.group(2)).strip().encode("utf-8")
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)

        files, fields = [], {}
        sep = b"--" + boundary
        for part in body.split(sep):
            if not part or part in (b"--", b"--\r\n", b"\r\n"):
                continue
            part = part.lstrip(b"\r\n")
            head, _, data = part.partition(b"\r\n\r\n")
            if not _:
                continue
            data = data.rstrip(b"\r\n")
            head_s = head.decode("utf-8", "ignore")
            nm = re.search(r'name="([^"]*)"', head_s)
            fm = re.search(r'filename="([^"]*)"', head_s)
            if fm:
                if fm.group(1):
                    files.append((fm.group(1), data))
            elif nm:
                fields[nm.group(1)] = data.decode("utf-8", "ignore")
        return files, fields

    def do_POST(self):
        try:
            self._route_post()
        except Exception as e:
            self._json({"ok": False, "error": str(e)}, 500)

    def _route_post(self):
        u = urlparse(self.path)
        ctype = self.headers.get("Content-Type", "")

        # multipart 必须先分流：body 只能读一次。
        # 若先按 JSON 读走，multipart 分支再读就会阻塞等数据（表现为请求卡死）。
        if "multipart/form-data" in ctype:
            files, fields = self._read_multipart()
            if u.path == "/api/upload":
                if not files:
                    return self._json({"ok": False, "msg": "没有收到图片"}, 400)
                cid = fields.get("collection")
                if not cid:
                    return self._json({"ok": False, "msg": "缺少照片集"}, 400)
                meta = {
                    "标题": fields.get("标题", ""),
                    "题材": fields.get("题材", ""),
                    "说明": fields.get("说明", ""),
                    "裁切": fields.get("裁切") or "fit",
                }
                return self._json(upload_photos(cid, files, meta))
            return self._json({"ok": False, "msg": "未知接口"}, 404)

        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            payload = {}

        if u.path == "/api/build":
            threading.Thread(target=build_and_publish, args=(False,), daemon=True).start()
            return self._json({"ok": True, "msg": "已开始构建"})

        if u.path == "/api/publish":
            threading.Thread(target=build_and_publish, args=(True,), daemon=True).start()
            return self._json({"ok": True, "msg": "已开始发布"})

        if u.path == "/api/save-meta":
            return self._json(save_photo_meta(payload))

        if u.path == "/api/add-photo":
            return self._json(add_photo(payload))

        if u.path == "/api/remove-photo":
            return self._json(remove_photo(payload))

        if u.path == "/api/new-collection":
            return self._json(new_collection(payload))

        # ---- 分享照片 ----
        if u.path == "/api/photo-add-person":
            return self._json(photo_add_person(payload))

        if u.path == "/api/photo-toggle-person":
            return self._json(photo_toggle_person(payload))

        if u.path == "/api/photo-bind-device":
            return self._json(photo_bind_device(payload))

        if u.path == "/api/photo-build":
            return self._json(photo_build())

        # ---- 分享文件（PDF）----
        if u.path == "/api/share-add-person":
            return self._json(share_add_person(payload))

        if u.path == "/api/share-toggle-person":
            return self._json(share_toggle_person(payload))

        if u.path == "/api/share-reveal-key":
            return self._json(share_reveal_key(payload))

        if u.path == "/api/share-bind-device":
            return self._json(share_bind_device(payload))

        if u.path == "/api/share-unbind-device":
            return self._json(share_unbind_device(payload))

        if u.path == "/api/share-scan":
            return self._json({"items": share_scan_files()})

        if u.path == "/api/share-add-file":
            return self._json(share_add_file(payload))

        if u.path == "/api/share-remove-file":
            return self._json(share_remove_file(payload))

        if u.path == "/api/share-build":
            return self._json(share_build())

        if u.path == "/api/open-site":
            webbrowser.open(LIVE)
            return self._json({"ok": True})

        return self._json({"ok": False, "msg": "未知接口"}, 404)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8890)
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args()

    if not os.path.isfile(PANEL):
        print("控制台页面缺失：%s" % PANEL)
        sys.exit(1)

    # 端口占用检查：Windows 允许多个进程绑同一端口（SO_REUSEADDR），
    # 结果是请求被随机分配给其中一个 —— 表现为「有的接口 404、有的空响应」。
    # 这里提前查一次，避免踩坑。
    import socket as _socket
    _probe = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
    try:
        _probe.settimeout(1)
        if _probe.connect_ex(("127.0.0.1", args.port)) == 0:
            _probe.close()
            print("")
            print("  [X] 端口 %d 已被占用（可能是控制台已经开着）" % args.port)
            print("      · 如果面板已经在浏览器里，直接用那个窗口即可")
            print("      · 想开新的，请换端口： python 控制台.py --port %d" % (args.port + 1))
            print("")
            sys.exit(1)
    finally:
        try:
            _probe.close()
        except Exception:
            pass

    # 多线程：单线程服务器在长任务时会卡死整个面板
    class ThreadedServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
        daemon_threads = True
        allow_reuse_address = True

    httpd = ThreadedServer(("127.0.0.1", args.port), Handler)
    url = "http://127.0.0.1:%d/" % args.port
    print("=" * 52)
    print("  德业荣的照片墙 · 控制台")
    print("=" * 52)
    print("  面板地址：%s" % url)
    print("  站点地址：%s" % LIVE)
    print("  关闭这个黑窗口就退出控制台")
    print("=" * 52)
    if not args.no_open:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n控制台已退出")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
