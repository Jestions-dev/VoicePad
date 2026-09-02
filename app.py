"""VoicePad 通用录音台：解析基础稿（可选）+ 用户自定义文本段落，逐段录音/覆盖/重听/打包。

运行：python app.py 或双击 start.bat
访问：http://127.0.0.1:8767

自定义段落规则：一次上传一句话（≤20 字），可无限添加，持久化在 custom_segments.json。
"""
import io
import json
import os
import re
import zipfile

from flask import Flask, jsonify, render_template, request, send_file

BASE = os.path.dirname(os.path.abspath(__file__))
REC_DIR = os.path.join(BASE, "recordings")
SCRIPT_FILE = os.path.join(BASE, "基础稿.txt")
CUSTOM_FILE = os.path.join(BASE, "custom_segments.json")
MAX_TEXT_LEN = 20  # 自定义段落单条上限（字）

app = Flask(__name__)
os.makedirs(REC_DIR, exist_ok=True)

GROUP_RE = re.compile(r"^([一二三四五六七八九十]+)、(.+)$")
SEG_RE = re.compile(r"^(\d+)\.(.*)$")


def parse_base_segments():
    """解析基础稿.txt（存在才解析）。规则同原版：`一、` 开区块，`数字.` 是段落，折行并入。"""
    if not os.path.exists(SCRIPT_FILE):
        return []
    with open(SCRIPT_FILE, encoding="utf-8") as f:
        lines = [line.rstrip("\n") for line in f]

    segments = []
    group = None
    for i, line in enumerate(lines):
        s = line.strip()
        m = GROUP_RE.match(s)
        if m:
            group = m.group(2)
            continue
        m = SEG_RE.match(s)
        if not m or group is None:
            continue
        text = m.group(2).strip()
        j = i + 1
        while j < len(lines):
            nxt = lines[j].strip()
            if SEG_RE.match(nxt) or GROUP_RE.match(nxt) or nxt.startswith("==="):
                break
            if nxt:
                text += nxt
            j += 1
        num = int(m.group(1))
        segments.append({"id": f"seg_{num:02d}", "num": num, "group": group, "text": text, "type": "base"})
    return segments


def load_custom():
    """自定义段：custom_segments.json，{"counter": n, "items": [{id, text}]}"""
    if not os.path.exists(CUSTOM_FILE):
        return {"counter": 0, "items": []}
    try:
        with open(CUSTOM_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, KeyError):
        return {"counter": 0, "items": []}


def save_custom(data):
    with open(CUSTOM_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def parse_custom_segments(custom):
    """自定义段转列表格式，group 标记「我的段落」以便前端分组。"""
    items = []
    for it in custom["items"]:
        items.append({
            "id": it["id"],
            "num": None,  # 展示序号由前端按顺序给
            "group": "我的段落",
            "text": it["text"],
            "type": "custom",
        })
    return items


def all_segments():
    base = parse_base_segments()
    custom = parse_custom_segments(load_custom())
    return base, custom


def seg_path(seg_id):
    return os.path.join(REC_DIR, f"{seg_id}.wav")


def all_ids():
    base, custom = all_segments()
    return {s["id"] for s in base + custom}


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/segments")
def api_segments():
    """基础稿段落 + 自定义段落，均带是否已录制。"""
    base, custom = all_segments()
    segs = base + custom
    for i, s in enumerate(segs):
        s["recorded"] = os.path.exists(seg_path(s["id"]))
    return jsonify(segs)


@app.route("/api/segments/custom", methods=["POST"])
def api_add_custom():
    """添加自定义段落：{text}，≤20 字，条数不限。"""
    data = request.get_json(silent=True) or {}
    text = str(data.get("text", "")).strip()
    if not text:
        return jsonify({"error": "文本不能为空"}), 400
    if len(text) > MAX_TEXT_LEN:
        return jsonify({"error": f"单条不能超过 {MAX_TEXT_LEN} 字（当前 {len(text)} 字）"}), 400
    store = load_custom()
    store["counter"] += 1
    item = {"id": f"custom_{store['counter']}", "text": text}
    store["items"].append(item)
    save_custom(store)
    return jsonify({"ok": True, "id": item["id"]})


@app.route("/api/segments/custom/<seg_id>", methods=["DELETE"])
def api_del_custom(seg_id):
    """删除自定义段落（连同已录的音频）。基础稿段落不可删。"""
    store = load_custom()
    before = len(store["items"])
    store["items"] = [it for it in store["items"] if it["id"] != seg_id]
    if len(store["items"]) == before:
        return jsonify({"error": "段落不存在"}), 404
    save_custom(store)
    p = seg_path(seg_id)
    if os.path.exists(p):
        os.remove(p)
    return jsonify({"ok": True})


@app.route("/api/record/<seg_id>", methods=["POST"])
def api_record(seg_id):
    """保存一段录音（重复录制直接覆盖）。请求体为 WAV 原始字节。"""
    if seg_id not in all_ids():
        return jsonify({"error": "unknown segment"}), 404
    data = request.get_data()
    if not data:
        return jsonify({"error": "empty body"}), 400
    with open(seg_path(seg_id), "wb") as f:
        f.write(data)
    return jsonify({"ok": True, "size": len(data)})


@app.route("/audio/<seg_id>")
def audio(seg_id):
    """重听：返回已保存的录音。no-cache 防止浏览器播放旧缓存。"""
    p = seg_path(seg_id)
    if not os.path.exists(p):
        return "not recorded", 404
    resp = send_file(p, mimetype="audio/wav")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/api/download_all")
def download_all():
    """打包所有已录音频为 zip。文件名带序号，方便按序切片。"""
    base, custom = all_segments()
    segs = base + custom
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        seq = 0
        for s in segs:
            p = seg_path(s["id"])
            if os.path.exists(p):
                seq += 1
                z.write(p, arcname=f"{seq:02d}_{s['id']}.wav")
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name="recordings.zip")


if __name__ == "__main__":
    print("VoicePad 通用录音台已启动: http://127.0.0.1:8767")
    app.run(host="127.0.0.1", port=8767, debug=False)
