"""BYO 本地题包导入、删除、模板下载与原创合规演示卷（雅思 / 托福）。"""
from __future__ import annotations

import io
import json
import re
import shutil
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse

from .. import db
from ..common import SECTION_ORDER, get_root

router = APIRouter()

_PAPER_KEY_RE = re.compile(r"^(?:ielts|toefl)-[a-z0-9][a-z0-9_-]{1,62}$")
_VALID_SECTIONS = set(SECTION_ORDER)
_VALID_QTYPES = {"mcq", "blank", "match", "tfng", "ynng", "fill", "map_match", "essay", "translation"}
_ALLOWED_AUDIO_EXT = {".mp3", ".m4a", ".wav", ".ogg", ".aac"}
_ALLOWED_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"}
_MAX_ZIP_BYTES = 200 * 1024 * 1024
_MAX_JSON_BYTES = 10 * 1024 * 1024

_DEMO_MAP_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 560 300" width="100%" height="auto" role="img" aria-label="Greenfield Campus Library Floor Plan">
  <rect x="8" y="8" width="544" height="284" rx="12" fill="#f8fafc" stroke="#94a3b8" stroke-width="2"/>
  <rect x="28" y="28" width="150" height="90" rx="8" fill="#dbeafe" stroke="#3b82f6" stroke-width="1.5"/>
  <text x="103" y="68" text-anchor="middle" font-size="14" font-weight="700" fill="#1e3a8a">Zone A</text>
  <text x="103" y="88" text-anchor="middle" font-size="11" fill="#475569">North-West Wing</text>
  <rect x="205" y="28" width="150" height="90" rx="8" fill="#dcfce7" stroke="#16a34a" stroke-width="1.5"/>
  <text x="280" y="68" text-anchor="middle" font-size="14" font-weight="700" fill="#14532d">Zone B</text>
  <text x="280" y="88" text-anchor="middle" font-size="11" fill="#475569">Central Atrium</text>
  <rect x="382" y="28" width="150" height="90" rx="8" fill="#fef3c7" stroke="#d97706" stroke-width="1.5"/>
  <text x="457" y="68" text-anchor="middle" font-size="14" font-weight="700" fill="#78350f">Zone C</text>
  <text x="457" y="88" text-anchor="middle" font-size="11" fill="#475569">East Terrace</text>
  <rect x="28" y="182" width="150" height="86" rx="8" fill="#f3e8ff" stroke="#9333ea" stroke-width="1.5"/>
  <text x="103" y="220" text-anchor="middle" font-size="14" font-weight="700" fill="#581c87">Zone D</text>
  <text x="103" y="240" text-anchor="middle" font-size="11" fill="#475569">South-West Corner</text>
  <rect x="382" y="182" width="150" height="86" rx="8" fill="#ffe4e6" stroke="#e11d48" stroke-width="1.5"/>
  <text x="457" y="220" text-anchor="middle" font-size="14" font-weight="700" fill="#881337">Zone E</text>
  <text x="457" y="240" text-anchor="middle" font-size="11" fill="#475569">South-East Annex</text>
  <rect x="220" y="232" width="120" height="44" rx="6" fill="#e2e8f0" stroke="#64748b" stroke-width="1.5"/>
  <text x="280" y="259" text-anchor="middle" font-size="12" font-weight="600" fill="#0f172a">Main Entrance</text>
  <text x="280" y="158" text-anchor="middle" font-size="12" fill="#64748b">Main Corridor (East ↔ West)</text>
</svg>"""


def _safe_rel_member(name: str) -> PurePosixPath | None:
    norm = name.replace("\\", "/").lstrip("/")
    if not norm or norm.endswith("/"):
        return None
    p = PurePosixPath(norm)
    if p.is_absolute() or ".." in p.parts or any(part.startswith("__MACOSX") for part in p.parts):
        return None
    return p


def _validate_and_import_pack(
    manifest: dict[str, Any],
    *,
    media_files: dict[str, bytes] | None = None,
) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        raise HTTPException(400, "题包 JSON 顶层必须是对象")

    exam_type = str(manifest.get("exam_type") or "").strip().lower()
    if exam_type not in ("ielts", "toefl"):
        raise HTTPException(400, "exam_type 仅支持 'ielts' 或 'toefl'")

    raw_key = str(manifest.get("paper_key") or "").strip().lower()
    if not raw_key.startswith(f"{exam_type}-"):
        raw_key = f"{exam_type}-{raw_key}" if raw_key else ""
    if not _PAPER_KEY_RE.match(raw_key):
        raise HTTPException(
            400,
            f"paper_key 无效（需以 '{exam_type}-' 开头，仅允许小写字母、数字、'-'、'_'，长度 4-64）",
        )

    title = str(manifest.get("title") or raw_key).strip()[:120]
    try:
        year = int(manifest.get("year") or 2026)
        month = int(manifest.get("month") or 1)
        set_no = int(manifest.get("set_no") or 1)
    except (TypeError, ValueError):
        raise HTTPException(400, "year / month / set_no 必须是整数")

    materials_in = manifest.get("materials") or []
    questions_in = manifest.get("questions") or []
    if not isinstance(materials_in, list) or not isinstance(questions_in, list) or not questions_in:
        raise HTTPException(400, "题包必须包含非空的 questions 列表")

    pack_dir = get_root() / "packs" / raw_key
    saved_audio_rel: str | None = None
    saved_media_map: dict[str, str] = {}

    if media_files:
        pack_dir.mkdir(parents=True, exist_ok=True)
        audio_target = str(manifest.get("audio_file") or "").replace("\\", "/").lstrip("/")
        for rel_str, blob in media_files.items():
            rel = _safe_rel_member(rel_str)
            if rel is None:
                continue
            ext = rel.suffix.lower()
            if ext not in _ALLOWED_AUDIO_EXT and ext not in _ALLOWED_IMAGE_EXT:
                continue
            dest = (pack_dir / rel.name).resolve()
            if not dest.is_relative_to(pack_dir.resolve()):
                continue
            dest.write_bytes(blob)
            saved_media_map[rel.as_posix()] = rel.name
            saved_media_map[rel.name] = rel.name
            if ext in _ALLOWED_AUDIO_EXT and (not audio_target or rel.as_posix() == audio_target or rel.name == audio_target):
                saved_audio_rel = f"packs/{raw_key}/{rel.name}"

    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT id, exam_type FROM papers WHERE paper_key=?", (raw_key,)).fetchone()
        if existing and existing["exam_type"] not in ("ielts", "toefl"):
            raise HTTPException(400, "不能覆盖四六级或考研内置真题")

        sections_present: set[str] = set()
        parsed_questions: list[dict[str, Any]] = []
        for idx, q in enumerate(questions_in):
            if not isinstance(q, dict):
                raise HTTPException(400, f"第 {idx + 1} 题格式必须是对象")
            sec = str(q.get("section") or "").strip().lower()
            if sec not in _VALID_SECTIONS:
                raise HTTPException(400, f"第 {idx + 1} 题 section 无效：{sec}")
            qtype = str(q.get("qtype") or "mcq").strip().lower()
            if qtype not in _VALID_QTYPES:
                raise HTTPException(400, f"第 {idx + 1} 题 qtype 无效：{qtype}")
            q_no = int(q.get("q_no") or (idx + 1))
            sections_present.add(sec)
            options = q.get("options") if isinstance(q.get("options"), list) else []
            ans = q.get("answer")
            if ans is not None:
                ans = str(ans).strip()
                if qtype in ("mcq", "blank", "match", "tfng", "ynng", "map_match"):
                    ans = ans.upper()
            analysis_obj = q.get("analysis_json") if isinstance(q.get("analysis_json"), dict) else {}
            if q.get("word_limit"):
                analysis_obj = {**analysis_obj, "word_limit": str(q["word_limit"]).strip()}
            parsed_questions.append({
                "uid": f"{raw_key}:{sec}:{q_no}",
                "section": sec,
                "section_order": SECTION_ORDER.index(sec) + 1,
                "q_no": q_no,
                "q_index": idx,
                "qtype": qtype,
                "group_key": str(q.get("group_key") or "main"),
                "stem": q.get("stem"),
                "options_json": json.dumps(options, ensure_ascii=False),
                "answer": ans if ans else None,
                "answer_source": str(q.get("answer_source") or "本地题包"),
                "analysis_json": json.dumps(analysis_obj, ensure_ascii=False) if analysis_obj else None,
                "analysis_text": q.get("analysis_text"),
            })

        if existing:
            paper_id = existing["id"]
            conn.execute("DELETE FROM questions WHERE paper_id=?", (paper_id,))
            conn.execute("DELETE FROM section_materials WHERE paper_id=?", (paper_id,))
            conn.execute(
                "UPDATE papers SET title=?, year=?, month=?, set_no=?, exam_type=?, "
                "has_listening=?, has_cloze=?, has_matching=?, has_reading1=?, has_reading2=?, "
                "has_writing=?, has_translation=?, audio_path=COALESCE(?, audio_path), import_version=? "
                "WHERE id=?",
                (
                    title, year, month, set_no, exam_type,
                    int("listening" in sections_present),
                    int("cloze" in sections_present),
                    int("matching" in sections_present),
                    int("reading1" in sections_present),
                    int("reading2" in sections_present),
                    int("writing" in sections_present),
                    int("translation" in sections_present),
                    saved_audio_rel,
                    "byo-pack-v1",
                    paper_id,
                ),
            )
        else:
            cur = conn.execute(
                "INSERT INTO papers(paper_key, title, year, month, set_no, exam_type, "
                "has_listening, has_cloze, has_matching, has_reading1, has_reading2, "
                "has_writing, has_translation, audio_path, import_version) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    raw_key, title, year, month, set_no, exam_type,
                    int("listening" in sections_present),
                    int("cloze" in sections_present),
                    int("matching" in sections_present),
                    int("reading1" in sections_present),
                    int("reading2" in sections_present),
                    int("writing" in sections_present),
                    int("translation" in sections_present),
                    saved_audio_rel,
                    "byo-pack-v1",
                ),
            )
            paper_id = cur.lastrowid

        for mat in materials_in:
            if not isinstance(mat, dict):
                continue
            sec = str(mat.get("section") or "").strip().lower()
            if sec not in _VALID_SECTIONS:
                continue
            group_key = str(mat.get("group_key") or "main")
            content = mat.get("content") if isinstance(mat.get("content"), dict) else {}
            content = dict(content)
            # Rewrite local diagram_file reference to safe /api/pack-media URL
            if isinstance(content.get("diagram_file"), str):
                df = content["diagram_file"].replace("\\", "/").lstrip("/")
                mapped = saved_media_map.get(df) or saved_media_map.get(PurePosixPath(df).name)
                if mapped:
                    content["diagram_url"] = f"/api/pack-media/{raw_key}/{mapped}"
            translation = mat.get("translation") if isinstance(mat.get("translation"), dict) else {}
            conn.execute(
                "INSERT INTO section_materials(paper_id, section, group_key, directions, content_json, translation_json, analysis_text, status) "
                "VALUES(?,?,?,?,?,?,?,'ok')",
                (
                    paper_id,
                    sec,
                    group_key,
                    mat.get("directions"),
                    json.dumps(content, ensure_ascii=False),
                    json.dumps(translation, ensure_ascii=False) if translation else None,
                    mat.get("analysis_text"),
                ),
            )

        for q in parsed_questions:
            conn.execute(
                "INSERT INTO questions(uid, paper_id, paper_key, section, section_order, q_no, q_index, qtype, "
                "group_key, stem, options_json, answer, answer_source, analysis_json, analysis_text, status, import_version) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'ok','byo-pack-v1')",
                (
                    q["uid"], paper_id, raw_key, q["section"], q["section_order"],
                    q["q_no"], q["q_index"], q["qtype"], q["group_key"], q["stem"],
                    q["options_json"], q["answer"], q["answer_source"],
                    q["analysis_json"], q["analysis_text"],
                ),
            )

        conn.commit()
        return {
            "ok": True,
            "paper_key": raw_key,
            "exam_type": exam_type,
            "title": title,
            "question_count": len(parsed_questions),
            "has_audio": bool(saved_audio_rel),
        }
    finally:
        conn.close()


@router.post("/api/packs/import")
async def import_pack(file: UploadFile = File(...)):
    """导入本地雅思/托福标准题包（.zip 或 .json）。"""
    filename = (file.filename or "").lower()
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "上传的文件为空")

    if filename.endswith(".json"):
        if len(raw) > _MAX_JSON_BYTES:
            raise HTTPException(400, "JSON 题包大小不能超过 10 MB")
        try:
            manifest = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(400, f"JSON 解析失败：{exc}") from exc
        return _validate_and_import_pack(manifest)

    if filename.endswith(".zip"):
        if len(raw) > _MAX_ZIP_BYTES:
            raise HTTPException(400, "ZIP 题包大小不能超过 200 MB")
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile as exc:
            raise HTTPException(400, "无效的 ZIP 压缩包") from exc

        manifest: dict[str, Any] | None = None
        media_files: dict[str, bytes] = {}
        with zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                rel = _safe_rel_member(info.filename)
                if rel is None:
                    continue
                if rel.name.lower() == "manifest.json" and manifest is None:
                    try:
                        manifest = json.loads(zf.read(info).decode("utf-8"))
                    except Exception as exc:
                        raise HTTPException(400, f"manifest.json 解析失败：{exc}") from exc
                elif rel.suffix.lower() in (_ALLOWED_AUDIO_EXT | _ALLOWED_IMAGE_EXT):
                    media_files[rel.as_posix()] = zf.read(info)
        if manifest is None:
            raise HTTPException(400, "ZIP 压缩包内缺少 manifest.json")
        return _validate_and_import_pack(manifest, media_files=media_files)

    raise HTTPException(400, "仅支持上传 .zip 或 .json 格式的本地题包")


@router.delete("/api/packs/{paper_key}")
def delete_pack(paper_key: str):
    """删除用户本地导入的雅思/托福题包。"""
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT id, exam_type FROM papers WHERE paper_key=?", (paper_key,)).fetchone()
        if not row:
            raise HTTPException(404, f"未找到题包 {paper_key}")
        if row["exam_type"] not in ("ielts", "toefl"):
            raise HTTPException(403, "仅允许删除用户导入的雅思/托福本地题包")
        pid = row["id"]
        conn.execute("DELETE FROM sessions WHERE paper_id=?", (pid,))
        conn.execute("DELETE FROM questions WHERE paper_id=?", (pid,))
        conn.execute("DELETE FROM section_materials WHERE paper_id=?", (pid,))
        conn.execute("DELETE FROM materials WHERE paper_id=?", (pid,))
        conn.execute("DELETE FROM papers WHERE id=?", (pid,))
        conn.commit()
    finally:
        conn.close()

    pack_dir = (get_root() / "packs" / paper_key).resolve()
    packs_root = (get_root() / "packs").resolve()
    if pack_dir.is_dir() and pack_dir.is_relative_to(packs_root):
        shutil.rmtree(pack_dir, ignore_errors=True)
    return {"ok": True, "deleted": paper_key}


def _demo_ielts_pack() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "exam_type": "ielts",
        "paper_key": "ielts-demo-academic-1",
        "title": "IELTS Academic 体验卷 · 全题型演示（原创）",
        "year": 2026,
        "month": 1,
        "set_no": 1,
        "materials": [
            {
                "section": "listening",
                "group_key": "main",
                "directions": "Original demonstration audio script covering IELTS Gap-Fill and Campus Map Labelling. Use the transcript dictation mode after submitting to practice intensive listening.",
                "content": {
                    "diagram_title": "Greenfield Campus Library Floor Plan",
                    "diagram_svg": _DEMO_MAP_SVG,
                    "map_labels": ["A", "B", "C", "D", "E"],
                    "groups": [
                        {
                            "key": "part1",
                            "title": "Part 1 · Library Orientation & Floor Plan",
                            "from": 1,
                            "to": 4,
                            "transcript": [
                                {"speaker": "Guide", "en": "Welcome to Greenfield Campus Library. Registration is free, and your reader card lets you borrow up to twelve books at once.", "cn": "欢迎来到格林菲尔德校园图书馆。注册免费，借阅证一次最多可借 12 本书。"},
                                {"speaker": "Guide", "en": "Our quiet reading hall was recently repainted in a soft grey colour to reduce eye strain during long study sessions.", "cn": "我们的安静阅览厅最近重新粉刷成了柔和的灰色，以减轻长时间学习时的视觉疲劳。"},
                                {"speaker": "Guide", "en": "Now let's look at the floor plan. Once you walk through the Main Entrance, go straight ahead into the Central Atrium, which is Zone B, where the self-service printing kiosks are located.", "cn": "现在看平面图。穿过主入口后直走进入中央中庭即 B 区，自助打印亭就在那里。"},
                                {"speaker": "Guide", "en": "If you need group discussion pods, turn right along the main corridor and head toward the East Terrace in Zone C, right beside the sunlit courtyard.", "cn": "如果需要小组讨论间，沿主走廊右转前往 C 区的东露台，紧邻阳光庭院。"},
                            ],
                        }
                    ],
                },
            },
            {
                "section": "reading1",
                "group_key": "main",
                "directions": "Read the original passage below and answer Questions 5–10 (TRUE/FALSE/NOT GIVEN, YES/NO/NOT GIVEN, and Gap-Fill).",
                "content": {
                    "title": "Urban Microclimates and Vertical Gardens",
                    "passage": (
                        "As cities expand vertically, concrete facades and dark asphalt streets absorb solar radiation throughout the day and release it slowly after sunset. "
                        "This phenomenon, widely known as the urban heat island effect, can raise night-time temperatures in dense districts by three to five degrees Celsius compared with surrounding rural areas.\n\n"
                        "Over the past decade, architects in Singapore, Milan, and Toronto have experimented with vertical gardens—exterior walls covered in layered soil panels and drought-tolerant native plants. "
                        "Field measurements show that vegetated facades lower exterior wall temperatures by up to twelve degrees during peak summer afternoons, reducing indoor cooling demand by nearly twenty percent.\n\n"
                        "However, urban ecologists caution that vertical greenery is not an effortless remedy. Irrigation pumps, lightweight mineral substrates, and seasonal pruning increase maintenance budgets, and poorly chosen species may fail during winter frosts. "
                        "Even so, most planners argue that combining shaded street canopies with targeted green walls remains one of the most practical strategies for resilient cities."
                    ),
                },
                "translation": {
                    "paragraphs": [
                        "随着城市向高空扩展，混凝土立面和深色沥青道路在白天吸收太阳辐射，并在日落后缓慢释放。这种被称为“城市热岛效应”的现象会使高密度城区的夜间气温比周边农村地区高出 3 至 5 摄氏度。",
                        "过去十年间，新加坡、米兰和多伦多的建筑师尝试建造垂直花园——即覆盖分层土壤板和耐旱本土植物的外墙。实地测量表明，植被立面可在盛夏午后将外墙温度降低多达 12 摄氏度，从而减少近 20% 的室内制冷需求。",
                        "然而，城市生态学家提醒，垂直绿化并非一劳永逸的方案。灌溉泵、轻质矿物基质和季节性修剪会推高维护预算，选种不当还可能在冬季霜冻中枯萎。尽管如此，多数规划师仍认为，将林荫树冠与有针对性的绿墙相结合，依然是建设韧性城市最务实的策略之一。",
                    ]
                },
            },
            {
                "section": "writing",
                "group_key": "main",
                "directions": "IELTS Academic Writing Task 2 (Original Demo Prompt). Write at least 250 words.",
                "content": {
                    "prompt": "Some urban planners believe governments should invest primarily in public parks and vertical greenery, while others argue that upgrading public transit is a more urgent priority for reducing city heat and emissions. Discuss both views and give your own opinion.",
                },
            },
        ],
        "questions": [
            {
                "section": "listening",
                "q_no": 1,
                "qtype": "fill",
                "word_limit": "ONE WORD AND/OR A NUMBER",
                "stem": "A campus reader card allows each student to borrow up to ________ books at a time.",
                "answer": "12 / twelve",
                "analysis_text": "原文提及：borrow up to twelve books at once。支持阿拉伯数字 12 或英文 twelve 容错判分。",
            },
            {
                "section": "listening",
                "q_no": 2,
                "qtype": "fill",
                "word_limit": "NO MORE THAN TWO WORDS",
                "stem": "The quiet reading hall was repainted in a soft ________ to ease eye strain.",
                "answer": "grey (colour) / gray (color)",
                "analysis_text": "原文为 soft grey colour。本填空引擎支持英美拼写（grey/gray、colour/color）以及括号内可选词自动容错。",
            },
            {
                "section": "listening",
                "q_no": 3,
                "qtype": "map_match",
                "stem": "Where are the self-service printing kiosks located on the floor plan?",
                "options": [{"key": k, "text": f"Zone {k}"} for k in ("A", "B", "C", "D", "E")],
                "answer": "B",
                "analysis_text": "原文定位：straight ahead into the Central Atrium, which is Zone B, where the self-service printing kiosks are located.",
            },
            {
                "section": "listening",
                "q_no": 4,
                "qtype": "map_match",
                "stem": "Which zone houses the group discussion pods?",
                "options": [{"key": k, "text": f"Zone {k}"} for k in ("A", "B", "C", "D", "E")],
                "answer": "C",
                "analysis_text": "原文定位：head toward the East Terrace in Zone C.",
            },
            {
                "section": "reading1",
                "q_no": 5,
                "qtype": "tfng",
                "stem": "Dense urban districts can remain several degrees warmer at night than nearby rural areas.",
                "answer": "TRUE",
                "analysis_text": "第一段明确提到：raise night-time temperatures in dense districts by three to five degrees Celsius compared with surrounding rural areas。",
            },
            {
                "section": "reading1",
                "q_no": 6,
                "qtype": "tfng",
                "stem": "Vertical gardens completely eliminate the need for indoor air conditioning in Singapore.",
                "answer": "FALSE",
                "analysis_text": "第二段指出仅减少约 20% 的室内制冷需求（reducing indoor cooling demand by nearly twenty percent），并非完全消除。",
            },
            {
                "section": "reading1",
                "q_no": 7,
                "qtype": "tfng",
                "stem": "Toronto has passed a law requiring all new office towers to install vertical gardens.",
                "answer": "NOT GIVEN",
                "analysis_text": "文章只提到多伦多建筑师开展过实验，并未提及当地是否出台强制法规。",
            },
            {
                "section": "reading1",
                "q_no": 8,
                "qtype": "ynng",
                "stem": "Most urban planners consider combining shaded street canopies with green walls to be a practical approach.",
                "answer": "YES",
                "analysis_text": "第三段末句明确表达了多数规划师的观点（most planners argue that... remains one of the most practical strategies）。",
            },
            {
                "section": "reading1",
                "q_no": 9,
                "qtype": "fill",
                "word_limit": "NO MORE THAN TWO WORDS",
                "stem": "Vertical gardens use layered soil panels together with drought-tolerant ________.",
                "answer": "native plants",
                "analysis_text": "定位第二段：covered in layered soil panels and drought-tolerant native plants。",
            },
            {
                "section": "reading1",
                "q_no": 10,
                "qtype": "fill",
                "word_limit": "ONE WORD ONLY",
                "stem": "Irrigation pumps and seasonal pruning can raise ________ budgets.",
                "answer": "maintenance",
                "analysis_text": "定位第三段：increase maintenance budgets。",
            },
            {
                "section": "writing",
                "q_no": 11,
                "qtype": "essay",
                "stem": "Write an IELTS Academic Task 2 essay (at least 250 words).",
                "analysis_text": "建议结构：引言表明立场 → 主体段一分析城市绿化的降温与生态价值 → 主体段二分析公共交通对减排的结构性作用 → 结论权衡两者协同推进。",
            },
        ],
    }


def _demo_toefl_pack() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "exam_type": "toefl",
        "paper_key": "toefl-demo-2026-1",
        "title": "TOEFL iBT 2026 体验卷 · 规范演示（原创）",
        "year": 2026,
        "month": 1,
        "set_no": 1,
        "materials": [
            {
                "section": "reading1",
                "group_key": "main",
                "directions": "Original TOEFL-style academic reading passage. Answer the multiple-choice questions that follow.",
                "content": {
                    "title": "Bioluminescence in Deep-Sea Ecosystems",
                    "passage": (
                        "Below two hundred meters in the open ocean, sunlight fades rapidly until the surrounding water enters permanent twilight and darkness. "
                        "Yet this seemingly barren zone hosts a remarkable array of organisms capable of producing their own light through bioluminescence—a chemical reaction in which a light-emitting molecule called luciferin reacts with oxygen under the control of an enzyme named luciferase.\n\n"
                        "Marine biologists have documented that deep-sea light serves several distinct ecological functions. "
                        "Certain lanternfish emit a faint downward glow that matches the dim light filtering from above, concealing their silhouettes from predators swimming below—a defense known as counter-illumination. "
                        "Other species, such as anglerfish, use luminous lures to attract curious prey, while brittle stars flash sudden bursts of blue-green light to startle attackers."
                    ),
                },
                "translation": {
                    "paragraphs": [
                        "在远洋海面以下 200 米处，阳光迅速衰减，周围海水进入永恒的微光与黑暗。然而，这片看似荒芜的水域栖息着大量能够通过生物发光自产光线的生物——这是一种名为荧光素的发光分子在荧光素酶调控下与氧气反应的化学过程。",
                        "海洋生物学家记录到，深海发光具有多种不同的生态功能。某些灯笼鱼向下发出微弱光芒，与上方透下的微光相匹配，从而向下方游弋的捕食者隐藏自身轮廓——这种防御机制被称为反照明。另一些物种（如鮟鱇鱼）利用发光诱饵吸引好奇的猎物，而蛇尾则会突然闪出蓝绿光来惊吓攻击者。",
                    ]
                },
            },
            {
                "section": "listening",
                "group_key": "main",
                "directions": "Original campus lecture excerpt. Read or practice dictation after submitting.",
                "content": {
                    "groups": [
                        {
                            "key": "lec1",
                            "title": "Lecture · Astronomy: Tidal Heating on Icy Moons",
                            "from": 4,
                            "to": 5,
                            "transcript": [
                                {"speaker": "Professor", "en": "You might assume that moons orbiting far from the Sun must be frozen solid from crust to core. Europa, one of Jupiter's largest moons, proves otherwise.", "cn": "你可能会以为远离太阳运行的卫星必定从外壳到核心都冻得严严实实。木星最大的卫星之一木卫二证明事实并非如此。"},
                                {"speaker": "Professor", "en": "Because Europa's orbit is slightly elliptical, Jupiter's immense gravity stretches and compresses the moon's interior on every orbit, generating enough tidal friction to sustain a liquid ocean beneath its icy shell.", "cn": "由于木卫二的轨道略呈椭圆形，木星巨大的引力在每次公转中都会拉伸和压缩其内部，产生足够的潮汐摩擦热，在其冰壳下维持液态海洋。"},
                            ],
                        }
                    ]
                },
            },
            {
                "section": "writing",
                "group_key": "main",
                "directions": "TOEFL iBT Writing for an Academic Discussion (Original Demo). Write at least 100 words.",
                "content": {
                    "prompt": "Professor: Many universities are replacing printed textbooks with open-access digital courseware. Do you think open digital materials improve undergraduate learning more than traditional printed textbooks? Explain why or why not.",
                },
            },
        ],
        "questions": [
            {
                "section": "reading1",
                "q_no": 1,
                "qtype": "mcq",
                "stem": "According to paragraph 1, what role does luciferase play in bioluminescence?",
                "options": [
                    {"key": "A", "text": "It absorbs residual sunlight below 200 meters."},
                    {"key": "B", "text": "It acts as an enzyme regulating the reaction between luciferin and oxygen."},
                    {"key": "C", "text": "It converts saltwater into chemical energy for lanternfish."},
                    {"key": "D", "text": "It reflects blue-green light from the ocean surface."},
                ],
                "answer": "B",
                "analysis_text": "第一段末句说明：luciferin reacts with oxygen under the control of an enzyme named luciferase。",
            },
            {
                "section": "reading1",
                "q_no": 2,
                "qtype": "mcq",
                "stem": "Why does the author mention counter-illumination in paragraph 2?",
                "options": [
                    {"key": "A", "text": "To illustrate how deep-sea fish hide their outline from predators below."},
                    {"key": "B", "text": "To explain why anglerfish hunt near the ocean surface."},
                    {"key": "C", "text": "To show how brittle stars communicate during migration."},
                    {"key": "D", "text": "To argue that deep-sea light is brighter than sunlight."},
                ],
                "answer": "A",
                "analysis_text": "第二段明确说明 lanternfish 向下发光是为了向下方捕食者隐藏轮廓（concealing their silhouettes from predators swimming below）。",
            },
            {
                "section": "reading1",
                "q_no": 3,
                "qtype": "mcq",
                "stem": "Which of the following is NOT mentioned as a function of deep-sea bioluminescence?",
                "options": [
                    {"key": "A", "text": "Camouflaging against dim overhead light"},
                    {"key": "B", "text": "Luring potential prey"},
                    {"key": "C", "text": "Startling approaching predators"},
                    {"key": "D", "text": "Warming surrounding deep-sea water"},
                ],
                "answer": "D",
                "analysis_text": "文章提到了伪装（A）、诱捕猎物（B）和惊吓捕食者（C），未提及加热海水（D）。",
            },
            {
                "section": "listening",
                "q_no": 4,
                "qtype": "mcq",
                "stem": "What is the main reason Europa can maintain a liquid subsurface ocean?",
                "options": [
                    {"key": "A", "text": "Direct solar radiation heating its icy crust"},
                    {"key": "B", "text": "Tidal friction caused by Jupiter's gravity along an elliptical orbit"},
                    {"key": "C", "text": "Volcanic ash trapped in its outer atmosphere"},
                    {"key": "D", "text": "Frequent asteroid impacts melting the surface"},
                ],
                "answer": "B",
                "analysis_text": "讲座指出木卫二轨道略呈椭圆，木星引力反复拉伸压缩其内部产生潮汐摩擦热。",
            },
            {
                "section": "listening",
                "q_no": 5,
                "qtype": "mcq",
                "stem": "Why does the professor mention that moons far from the Sun are often assumed to be frozen solid?",
                "options": [
                    {"key": "A", "text": "To introduce a surprising exception that leads into the topic of tidal heating"},
                    {"key": "B", "text": "To criticize earlier planetary missions for inaccurate data"},
                    {"key": "C", "text": "To confirm that Europa has no internal geological activity"},
                    {"key": "D", "text": "To compare Europa with Earth's moon"},
                ],
                "answer": "A",
                "analysis_text": "教授先提出常见直觉假设，再用 Europa 作为反例引出潮汐加热机制。",
            },
            {
                "section": "writing",
                "q_no": 6,
                "qtype": "essay",
                "stem": "Write your response to the professor's academic discussion question (at least 100 words).",
                "analysis_text": "建议先明确观点，再用 1–2 个具体课堂场景（如检索效率、更新及时性、护眼或批注习惯）展开论证。",
            },
        ],
    }


@router.get("/api/packs/template")
def download_pack_template(exam: Literal["ielts", "toefl"] = Query("ielts")):
    """下载标准 BYO 本地题包 JSON 模板（可用于转换自己的本地剑雅/TPO）。"""
    tpl = _demo_ielts_pack() if exam == "ielts" else _demo_toefl_pack()
    tpl = dict(tpl)
    tpl["paper_key"] = f"{exam}-my-custom-test-1"
    tpl["title"] = "我的本地雅思自定义套卷 1" if exam == "ielts" else "我的本地托福自定义套卷 1"
    return JSONResponse(
        content=tpl,
        headers={
            "Content-Disposition": f'attachment; filename="{exam}-pack-template.json"',
        },
    )


@router.post("/api/packs/seed-demo")
def seed_demo_packs(exam: Literal["ielts", "toefl", "all"] = Query("all")):
    """一键写入原创合规的雅思/托福演示体验卷（不含任何第三方版权真题）。"""
    imported = []
    if exam in ("ielts", "all"):
        imported.append(_validate_and_import_pack(_demo_ielts_pack()))
    if exam in ("toefl", "all"):
        imported.append(_validate_and_import_pack(_demo_toefl_pack()))
    return {"ok": True, "imported": imported}
