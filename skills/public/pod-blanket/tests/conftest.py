"""测试夹具：临时数据目录 + 模拟 LiteLLM（chat / images / models），全程不连网、不花钱。

设了 PODFLOW_TEST_DATABASE_URL 时整套测试改用 Postgres：每个用例开始前清空该库的 public schema。
只能指向专门的测试库（如 pod_blanket_test），不要指向业务库。
"""

from __future__ import annotations

import base64
import copy
import gc
import hashlib
import io
import json
import os
import re
import sys
import threading
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import pytest
import yaml
from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from podflow import cli, feishu, fields, http, llm, views  # noqa: E402
from podflow.context import open_ctx  # noqa: E402
from podflow.stages import job as jobmod  # noqa: E402

# 假飞书里应用机器人自己的 open_id（程序写的格子、发的事件都记在它名下）
BOT_OPEN_ID = "ou_app_bot"

# 假拆解默认判定能变的字段：主题（02）、构图类型与视觉中心（08）三个大变化字段，没有小变化字段：
# 一轮 3 个单字段大改、每个出 9 张图（文生图 / 图生图 / 图生图 Edit）；小变化与三处组合的用例用 SMALL_VARIABLE
DEFAULT_VARIABLE = ("D05", "D27", "D28")
# 主体（03 元素角色）、表情（05）、整体配色（10 配色结构）三个小变化 + 绘制技法（11，只进单字段大改与三处组合）：
# 一轮小变化 3 个（三个小变化字段两两搭配）+ 单字段大改 1 个（绘制技法）+ 三处组合 4 个（四个字段挑三个）
SMALL_VARIABLE = ("D09", "D17", "D37", "D41")
DOMAIN_OPTIONS = {
    "D05": ["海洋伙伴", "冬季雪地"],
    "D09": ["小兔", "小鹿", "小狐狸"],
    "D17": ["一起开怀大笑", "一起困倦打盹"],
    "D27": ["环形构图", "边框构图"],
    "D28": ["左侧主角", "中心对称"],
    "D37": ["薄荷珊瑚", "极地冷色"],
    "D41": ["版画套色", "剪纸拼贴"],
}


def domains(field_ids: tuple[str, ...] | list[str]) -> list[dict[str, Any]]:
    """假系列规则的变化域：每个字段一条。"""
    return [
        {
            "field_id": fid,
            "options": list(DOMAIN_OPTIONS.get(fid, [])),
            "compatibility": [],
        }
        for fid in field_ids
    ]


def use_small(fake: FakeProvider) -> None:
    """切到有小变化的假拆解：主体、表情、整体配色三个小变化字段 + 绘制技法（只进单字段大改与三处组合）。"""
    fake.p02_variable = set(SMALL_VARIABLE)
    fake.p04_domains = domains(SMALL_VARIABLE)


FANOUT_MODELS = [
    "gemini-nano-banana-2.1",
    "gpt-image-2.5-flare",
    "gpt-image-2.5-sunburst",
]
# 图生图另用 <模型>-edit 各出一张（image_generation.i2i_edit），每个任务 9 个槽位
EDIT_MODELS = [f"{m}-edit" for m in FANOUT_MODELS]
SLOTS_PER_JOB = len(FANOUT_MODELS) * 3


def make_png(
    seed: int,
    *,
    size: tuple[int, int] = (256, 320),
    noise: float = 0.0,
    noise_seed: int = 0,
    tweak: int = 0,
) -> bytes:
    """随机色块图。tweak = 重新上色的格子数：改几格得到「相似但不相同」的图。"""
    rng = np.random.default_rng(seed)
    grid = rng.integers(0, 255, (10, 8, 3), dtype=np.uint8)
    if tweak:
        trng = np.random.default_rng(10_000 + noise_seed)
        for _ in range(tweak):
            grid[trng.integers(0, 10), trng.integers(0, 8)] = trng.integers(0, 255, 3)
    arr = np.asarray(Image.fromarray(grid).resize(size, Image.Resampling.NEAREST), dtype=np.float64)
    if noise:
        arr = np.clip(arr + np.random.default_rng(noise_seed).normal(0, noise, arr.shape), 0, 255)
    buf = io.BytesIO()
    Image.fromarray(arr.astype(np.uint8)).save(buf, format="PNG")
    return buf.getvalue()


def card_text(card: dict[str, Any]) -> str:
    """飞书卡片里全部可见文字（标题 + markdown + 备注）。"""
    parts = [card["header"]["title"]["content"]]
    for el in card["elements"]:
        if el["tag"] == "markdown":
            parts.append(el["content"])
        elif el["tag"] == "note":
            parts.extend(e["content"] for e in el["elements"])
    return "\n".join(parts)


def card_buttons(card: dict[str, Any]) -> list[dict[str, Any]]:
    return [b for el in card["elements"] if el["tag"] == "action" for b in el["actions"]]


def card_images(card: dict[str, Any]) -> list[str]:
    """卡片里并排放的图（飞书 image_key）。"""
    return [
        e["img_key"]
        for el in card["elements"]
        if el["tag"] == "column_set"
        for col in el["columns"]
        for e in col["elements"]
        if e["tag"] == "img"
    ]


def _multipart_fields(request: httpx.Request) -> dict[str, bytes]:
    """multipart/form-data 请求里的每个字段（按 name），值是原始字节。"""
    from email.parser import BytesParser
    from email.policy import default as policy

    head = f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode()
    message = BytesParser(policy=policy).parsebytes(head + request.content)
    return {
        part.get_param("name", header="content-disposition"): part.get_payload(decode=True) or b""
        for part in message.iter_parts()
    }


# 假拆解默认的对象：三只动物主体（组 G01）
DEFAULT_OBJECTS = [
    {
        "object_id": "E01",
        "role": "subject",
        "attributes": {"species": "长颈鹿"},
        "visual_function": "左侧高轮廓",
    },
    {
        "object_id": "E02",
        "role": "subject",
        "attributes": {"species": "小象"},
        "visual_function": "中间衔接",
    },
    {
        "object_id": "E03",
        "role": "subject",
        "attributes": {"species": "小熊"},
        "visual_function": "右侧暖色块",
    },
]


def input_block(payload: dict[str, Any], name: str) -> Any:
    """从发给模型的 user 消息里取出某个输入变量（### 名字 之后的 JSON 块）。"""
    content = payload["messages"][1]["content"]
    text = content[0]["text"] if isinstance(content, list) else content
    match = re.search(rf"### {name}\n(.*?)(?=\n\n### |\Z)", text, re.S)
    assert match, f"输入里没有 {name}"
    block = match.group(1)
    try:
        return json.loads(block)
    except json.JSONDecodeError:
        return block


def p05_task(
    slot_id: str,
    changes: list[tuple[str, str]],
    *,
    title: str | None = None,
    frm: str = "原样",
) -> dict[str, Any]:
    """P05 的一个任务：changes = [(字段, 改成的样子)]，按单元策划的槽位是 (字段, 样子, unit_id)。"""

    def item(change: tuple) -> dict[str, Any]:
        fid, to, *unit = change
        out = {"field_id": fid, "from": frm, "to": to}
        return {"unit_id": unit[0], **out} if unit else out

    return {
        "slot_id": slot_id,
        "title": title or f"{changes[0][1]}方向",
        "brief": [item(c) for c in changes],
        "keep": "三只陪伴的构图",
        "changed_fields": [item(c) for c in changes],
        "preserve": ["柔和画法"],
        "coupled_changes": [],
        "acceptance_criteria": [f"看得出{changes[0][1]}"],
        "hypothesis_ref": "H01",
        "difference_rationale": "一眼能看出改了哪里",
    }


def slot_changes(slot: dict[str, Any], tag: str) -> list[tuple]:
    """槽位里每处一条改动，改成「<短名><tag>」；按单元策划的槽位带上 unit_id（改成「<单元名><短名><tag>」）。"""
    return [
        (
            f["field_id"],
            f"{f['unit']['name']}{f['label']}{tag}",
            f["unit_id"],
        )
        if f.get("unit_id")
        else (f["field_id"], f"{f['label']}{tag}")
        for f in slot["fields"]
    ]


def default_p05_tasks(fake: FakeProvider, group: dict[str, Any]) -> list[dict[str, Any]]:
    """每个槽位一个方向，槽位里的字段都改；同一个槽位第 n 次被策划时目标值带 n，避免和上一轮重复。

    单字段大改改成「<短名>方案n」；小变化、三处组合带槽位号（「主体S1-n」）：同一个字段在不同槽位里
    改成的样子不同，不会被当成做过的方向丢掉。
    """
    tasks = []
    for slot in group["slots"]:
        sid = slot["slot_id"]
        with fake.lock:
            fake.p05_seen[(group["kind"], sid)] += 1
            n = fake.p05_seen[(group["kind"], sid)]
        if group["kind"] == "big":
            changes = slot_changes(slot, f"方案{n}")
            tasks.append(p05_task(sid, changes, title=changes[0][1]))
        else:
            name = "组合" if group["kind"] == "combo" else "小变化"
            tasks.append(p05_task(sid, slot_changes(slot, f"{sid}-{n}"), title=f"{name}{sid[1:]}-{n}"))
    return tasks


def sse_response(model: str, content: str, usage: dict[str, Any]) -> httpx.Response:
    """按 OpenAI 流式格式回：内容拆成几段 delta，最后一段只带 usage。"""
    step = max(1, len(content) // 3)
    pieces = [content[i : i + step] for i in range(0, len(content), step)] or [""]
    chunks = [
        {
            "id": "chatcmpl-test",
            "model": model,
            "choices": [{"index": 0, "delta": {"content": p}}],
        }
        for p in pieces
    ]
    chunks.append({"id": "chatcmpl-test", "model": model, "choices": [], "usage": usage})
    body = "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks)
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content=(body + "data: [DONE]\n\n").encode("utf-8"),
    )


def envelope(stage: str, result: dict[str, Any], status: str = "complete") -> dict[str, Any]:
    return {
        "schema_version": "0.1",
        "job_id": "model-should-not-decide",
        "stage": stage,
        "status": status,
        "result": result,
        "unknowns": [],
        "evidence_refs": [],
        "next_action": "交给下一阶段",
    }


def default_result(stage: str, payload: dict[str, Any], fake: FakeProvider) -> dict[str, Any]:
    if stage == "P01":
        return {
            "seed_id": "X",
            "image_kind": "mockup",
            "design_region": {"bbox": [0.15, 0.17, 0.95, 0.87], "estimated": True},
            "excluded_regions": ["PRODUCT SIZE 标题", "尺寸线与尺寸文字"],
            "material_uncertainties": ["毛绒质感无法从图片确认"],
            "readability": "usable",
            "rights_status": "approved",
            "source_ref": "x",
        }
    if stage == "P02":
        items = []
        for fid in fields.active_field_ids():
            item: dict[str, Any] = {
                "field_id": fid,
                "value": fake.p02_values.get(fid, f"{fid} 的取值"),
                "evidence_type": "observed",
                "evidence_ref": "图1",
                "uncertainty": None,
            }
            if fields.tier(fid) in fields.VARIABLE_TIERS:
                item["variable"] = fid in fake.p02_variable
                item["variable_reason"] = f"{fields.label(fid)}可以换" if item["variable"] else "改了会挤动构图"
            items.append(item)
        if fake.p02_first_incomplete and fake.stage_counts["P02"] == 1:
            items = items[:30]
        return {
            "analysis_id": "A",
            "seed_id": "X",
            "traits": dict(fake.p02_traits),
            "fields": items,
            "groups": [{"group_id": "G01", "members": ["E01", "E02", "E03"]}],
            "objects": [dict(o) for o in fake.p02_objects or DEFAULT_OBJECTS],
            "relations": [
                {
                    "from": "E01",
                    "type": "near",
                    "to": "E02",
                    "evidence_type": "observed",
                },
                {"from": "E01/E02/E03", "type": "supported_by", "to": "G01"},
            ],
        }
    if stage == "P03":
        return {
            "hypotheses": [
                {
                    "hypothesis_id": "H01",
                    "feature_refs": ["D13", "D23"],
                    "possible_effect": "陪伴感",
                    "evidence_refs": [],
                    "alternative_explanations": ["价格"],
                    "missing_evidence": ["评论"],
                    "test_axis": "并排 vs 依偎",
                    "status": "supported",
                }
            ]
        }
    if stage == "P04":
        return {
            "family_id": "F99",
            "analysis_id": "A",
            "positioning": "柔和儿童动物伙伴系列",
            "preserve": ["圆润幼态造型", "柔和晕染"],
            "variable_domains": [dict(d) for d in fake.p04_domains],
            "locked_fields": [dict(x) for x in fake.p04_locked],
            "coupled_rules": ["换主体需联动承托接触"],
            "exclude": ["攻击动作", "刺眼高对比"],
            "hypothesis_refs": ["H01"],
            "approval_status": "pending",
        }
    if stage == "P05":
        group = input_block(payload, "plan_group")
        with fake.lock:
            fake.p05_groups.append(group)
        tasks = None
        if fake.p05_tasks is not None:
            # 自定义：p05_tasks(这一组的 plan_group) 返回任务列表；返回 None 用默认
            tasks = fake.p05_tasks(group)
        if tasks is None:
            tasks = default_p05_tasks(fake, group)
        return {"family_id": "F99", "tasks": tasks, "skipped": [], "coverage_gaps": []}
    if stage == "P06":
        return {
            "variant_id": "V",
            "prompts": {
                family: f"[{family}] Flat original print artwork: three round baby animals sitting on a branch, warm off-white ground, soft watercolour, a few stars and clouds; no text, logos or product mockup."
                for family in fake.p06_families
            },
            "i2i_prompts": {
                family: f"[{family} i2i] Use the input image only as a reference for the soft watercolour palette; change the reference's bear to a baby fawn and redraw the layout; output a flat print artwork, no room, sofa or product photo."
                for family in fake.p06_i2i_families
            },
            "prompt_summary": "三只幼态动物坐在枝条上，米白底，水彩",
            "avoid_instructions": ["商品摆拍", "尺寸线"],
            "reference_asset_ids": ["seed:S01"],
            "edit_regions": [],
            "generation_parameters": {"steps": 50},
            "text_overlay": {"enabled": False, "exact_text": None, "layout": None},
            "checks": ["右侧主体为目标物种"],
            "output_level": "production_candidate",
        }
    if stage == "P07":
        decision = fake.qc_queue.pop(0) if fake.qc_queue else "pass"
        checks = [
            {
                "criterion": "目标变化落实",
                "verdict": "pass",
                "evidence_region": "右侧",
                "reason": "ok",
            }
        ]
        repair = []
        if decision == "pass_with_fail":
            decision = "pass"
            checks.append(
                {
                    "criterion": "肢体结构",
                    "verdict": "fail",
                    "evidence_region": "右下",
                    "reason": "多一只爪",
                }
            )
            repair = ["修正右下多出的爪子"]
        if decision == "repair":
            repair = ["修正右下多出的爪子"]
        if decision == "needs_review_systemic":
            decision = "needs_review"
            checks.append(
                {
                    "criterion": "文字、姓名、日期及标语排除",
                    "verdict": "unverified",
                    "evidence_region": None,
                    "reason": "OCR 不可用",
                }
            )
            checks.append(
                {
                    "criterion": "商标、既有角色特征与受保护元素排除",
                    "verdict": "unverified",
                    "evidence_region": None,
                    "reason": "无检索结果",
                }
            )
        if decision == "needs_review_visual":
            decision = "needs_review"
            checks.append(
                {
                    "criterion": "肢体与承托接触",
                    "verdict": "unverified",
                    "evidence_region": "右下",
                    "reason": "右下爪子与草丘交界看不清",
                }
            )
        return {
            "asset_id": "X",
            "decision": decision,
            "checks": checks,
            "repair_instructions": repair,
            "changed_fields_observed": ["D09"],
            "unintended_changes": [],
        }
    if stage == "P11":
        return {
            "technical_findings": ["首检通过率正常"],
            "human_preference_findings": [],
            "market_findings": [],
            "data_limitations": ["无市场数据"],
            "next_experiments": ["探索配色轴"],
            "proposed_family_changes": [],
            "requires_approval": False,
        }
    if stage == "P12":
        return {"description": "森林三伙伴水彩"}
    if stage == "P15":
        return dict(fake.p15_result)
    if stage == "P13":
        result = p13_result(input_block(payload, "analysis"))
        if fake.p13_units is not None:
            result["change_units"] = [dict(u) for u in fake.p13_units]
        if fake.p13_extra:
            result.update(copy.deepcopy(fake.p13_extra))
        return result
    if stage == "P14":
        units = input_block(payload, "swap_units")
        with fake.lock:
            fake.p14_inputs.append(units)
        if fake.p14_result is not None:
            # 自定义：p14_result(swap_units) 返回 result
            return fake.p14_result(units)
        return {
            "units": [
                {
                    "unit_id": u["unit_id"],
                    "candidates": [
                        {
                            "name": f"{u['name']}新主体{i}",
                            "en": f"new subject {i}",
                            "features": f"新主体{i}的特征",
                        }
                        for i in range(1, u["need"] + 1)
                    ],
                }
                for u in units
            ]
        }
    if stage == "P16":
        units = input_block(payload, "units")
        with fake.lock:
            fake.p16_inputs.append(units)
        return {
            "known_units": [dict(u) for u in fake.p16_known or []],
            "notes": "认出来的单元" if fake.p16_known else "通用卡通动物，不是既有角色",
        }
    if stage == "P18":
        directions = input_block(payload, "directions")
        with fake.lock:
            fake.p18_inputs.append(
                {
                    "review_group": input_block(payload, "review_group"),
                    "directions": directions,
                }
            )
        if fake.p18_result is not None:
            # 自定义：p18_result(directions) 返回 result（None = 全部 pass）
            out = fake.p18_result(directions)
            if out is not None:
                return out
        return {
            "reviews": [
                {"slot_id": d["slot_id"], "verdict": "pass", "issues": [], "fix": ""}
                for d in directions
            ]
        }
    if stage == "P19":
        direction = input_block(payload, "base_direction")
        with fake.lock:
            fake.p19_inputs.append(direction)
        if fake.p19_result is not None:
            # 自定义：p19_result(base_direction) 返回 result（None = pass）
            out = fake.p19_result(direction)
            if out is not None:
                return out
        return {"verdict": "pass", "issues": [], "reason": "图文与主题一致"}
    if stage == "P20":
        with fake.lock:
            fake.p20_inputs.append(
                {
                    "text_units": input_block(payload, "text_units"),
                    "reference_profile": input_block(payload, "reference_profile"),
                }
            )
        if callable(fake.p20_result):
            return fake.p20_result()
        if fake.p20_result is not None:
            return copy.deepcopy(fake.p20_result)
        return {
            "holiday": None,
            "chinese_text": [],
            "notes": "普通卡通动物，不是节日图，印花里没有中文字",
        }
    if stage == "P17":
        with fake.lock:
            fake.p17_inputs.append(
                {"pattern_size": input_block(payload, "pattern_size"), "targets": input_block(payload, "targets")}
            )
        if callable(fake.p17_result):
            return fake.p17_result()
        if fake.p17_result is not None:
            return dict(fake.p17_result)
        return {
            "method": "stretch",
            "anchor_x": "center",
            "anchor_y": "center",
            "has_border": True,
            "edge_content": True,
            "reason": "四周一圈花边，裁切会让两侧变窄",
        }
    raise AssertionError(f"未处理的阶段 {stage}")


def p13_units(objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """假可变单元：两个以上主体时一个组单元（大）+ 每个主体一个成员单元（中），只有一个主体时它是大单元；
    其余对象按 role 归成承托物（prop）或一组装饰（中）。"""
    subjects = [o for o in objects if o.get("role") == "subject"]
    units: list[dict[str, Any]] = []

    def add(**unit: Any) -> str:
        unit_id = f"U{len(units) + 1:02d}"
        units.append({"unit_id": unit_id, "parent": None, "not_applicable": [], **unit})
        return unit_id

    group = None
    if len(subjects) > 1:
        group = add(
            name="全部动物",
            kind="character",
            object_ids=[o["object_id"] for o in subjects],
            salience="large",
            en="all the baby animals",
        )
    for o in subjects:
        add(
            name=(o.get("attributes") or {}).get("species") or "动物",
            kind="character",
            object_ids=[o["object_id"]],
            parent=group,
            salience="medium" if group else "large",
            en=f"the baby animal {o['object_id'].lower()}",
        )
    props = [o["object_id"] for o in objects if o.get("role") == "prop"]
    if props:
        add(
            name="承托枝条",
            kind="prop",
            object_ids=props,
            salience="medium",
            en="the branch",
        )
    decor = [o["object_id"] for o in objects if o.get("role") not in ("subject", "prop")]
    if decor:
        add(
            name="满屏星星",
            kind="decoration",
            object_ids=decor,
            salience="medium",
            en="all the little stars",
        )
    return units


def p13_result(analysis: dict[str, Any]) -> dict[str, Any]:
    """假画面描述：拆解里的主体每个一条，其余对象归进一条环境；可变单元见 p13_units。"""
    objects = analysis.get("objects") or []
    subjects = [o for o in objects if o.get("role") == "subject"]
    others = [o["object_id"] for o in objects if o.get("role") != "subject"]
    return {
        "summary": "三只圆润幼态动物坐在枝条上的柔和水彩",
        "style": {
            "genre": "儿童水彩绘本",
            "linework": "细软的暖灰轮廓线",
            "coloring": "湿画法晕染，边缘柔和",
            "lighting": "没有统一光源，用浅色晕染表现体积",
            "texture_detail": "纸纹轻微可见，主体细节适中",
            "shape_language": "大头小身、圆眼、圆润轮廓",
            "saturation_contrast": "低饱和、低对比",
        },
        "palette": {
            "background": "暖米白",
            "subjects": "浅黄、浅灰、浅棕",
            "accents": "浅粉腮红",
            "relationships": "暖色为主，面积均衡",
        },
        "subjects": [
            {
                "object_id": o["object_id"],
                "name": (o.get("attributes") or {}).get("species") or "动物",
                "appearance": "圆头圆身",
                "colors": "浅暖色",
                "face_expression": "微笑",
                "pose_action": "坐着",
                "position_scale": "画面中部，中等大小",
                "en": f"a soft watercolour baby animal {o['object_id'].lower()} with a round head, smiling, sitting",
            }
            for o in subjects
        ],
        "environment": [
            {
                "object_ids": others,
                "name": "枝条与装饰",
                "appearance": "细枝和小星星",
                "rendering": "和主体同样的水彩晕染",
                "en": "a thin watercolour branch with tiny stars",
            }
        ]
        if others
        else [],
        "change_units": p13_units(objects),
        "composition": "三只主体横向并排，四周留白",
        "mood": "安静、温柔的陪伴感",
        "text_elements": None,
        "harmony_rules": [
            "新背景同样用湿画法晕染和细软轮廓线",
            "保持低饱和、低对比，不加写实光照或雾气",
        ],
        "corrections": [],
        "prompt_en": {
            "style_anchor": "Soft children's-book watercolour with thin warm-grey outlines, gentle washes and low saturation; no realistic lighting.",
            "full_scene": "A soft children's-book watercolour illustration of three round baby animals sitting side by side on a thin branch, warm off-white ground, tiny stars, generous margins.",
        },
    }


def multipart_part(request: httpx.Request, name: str) -> bytes:
    """multipart 请求体里某个字段的原始字节（没有抛 KeyError）。"""
    boundary = (
        request.headers["content-type"].split("boundary=", 1)[1].strip('"').encode()
    )
    for part in request.content.split(b"--" + boundary):
        head, _, body = part.partition(b"\r\n\r\n")
        if f'name="{name}"'.encode() in head:
            return body[:-2] if body.endswith(b"\r\n") else body
    raise KeyError(name)


def spec_pack_reply(
    code: str, bleed_cm: float, quality: int, *, mother: tuple[int, int] = (1000, 1200), seed: int = 5
) -> dict[str, Any]:
    """假 mooya /spec-pack 的回包（同 mooya service_spec_pack：四档按 1 英寸 = 2.5 cm、四边 bleed_cm，在 5:6 母图里居中取
    含出血比例的最大框，只裁不缩放；JPEG 4:4:4，ZIP_STORED）：{zip, meta}。母图缩小到 mother，测试跑得快。"""
    src = Image.open(io.BytesIO(make_png(seed, size=mother))).convert("RGB")
    iw, ih = src.size
    files, buf = [], io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for w_in, h_in in ((30, 40), (40, 50), (50, 60), (60, 80)):
            total_w, total_h = w_in * 2.5 + 2 * bleed_cm, h_in * 2.5 + 2 * bleed_cm
            ratio = total_w / total_h
            cw, ch = (round(ih * ratio), ih) if ratio <= iw / ih else (iw, round(iw / ratio))
            left, top = (iw - cw) // 2, (ih - ch) // 2
            jpg = io.BytesIO()
            src.crop((left, top, left + cw, top + ch)).save(jpg, format="JPEG", quality=quality, subsampling=0)
            name = f"{code}_{w_in}x{h_in}.jpg"
            zf.writestr(name, jpg.getvalue())
            files.append({
                "name": name, "inches": [w_in, h_in], "finishedCm": [w_in * 2.5, h_in * 2.5],
                "totalCm": [total_w, total_h], "bleedCm": bleed_cm, "px": [cw, ch],
                "bleedPx": [round(cw * bleed_cm / total_w), round(ch * bleed_cm / total_h)],
                "dpi": round(ch / (total_h / 2.54), 1), "bytes": len(jpg.getvalue()),
            })
    meta = {
        "zip": f"{code}_规格图案.zip", "historyId": 900, "files": files, "sourcePx": [1856, 2304],
        "placement": {"scale": 0.85, "box": [0.08917, 0.075, 0.82167, 0.85]},
        "outpaint": {"model": "gpt-image-2.5-sunburst", "modelRoute": None, "px": [iw // 2, ih // 2],
                     "elapsedSec": 1.0, "cached": False},
        "upscale": {"engine": "topaz", "modelId": "topaz/upscale/image/precision", "fallbackFrom": [], "attempts": 1,
                    "px": [iw, ih], "elapsedSec": 1.0, "cached": False},
        "iccKept": False,
    }
    return {"zip": buf.getvalue(), "meta": meta}


def crop_fit_reply(
    width: int,
    height: int,
    targets: list[str],
    *,
    keep: float = 0.01,
    stretch_only: float = 0.05,
    levels: dict[str, str] | None = None,
    error: str = "",
) -> dict[str, Any]:
    """和 mooya services/crop_line_fit（+ service_crop_line_fit.plans_for）同一套几何的回包：差额 ≤ keep 保持、
    ≤ stretch_only 只拉伸、更大的进判断；同一对边上的目标共用最大纯裁量画线，按 levels 取档（error 时一律 none）。"""
    src = max(width, height) / min(width, height)

    def pair_of(target: float) -> str:
        return "top_bottom" if (target < src) == (height >= width) else "left_right"

    def final_of(target: float) -> tuple[int, int]:
        long_side = target < src
        if pair_of(target) == "top_bottom":
            return width, max(
                1, round(width * target) if long_side else round(width / target)
            )
        return max(
            1, round(height * target) if long_side else round(height / target)
        ), height

    def full_cut(target: float) -> int:
        fw, fh = final_of(target)
        return height - fh if pair_of(target) == "top_bottom" else width - fw

    def mode_of(target: float) -> str:
        gap = 1 - min(src, target) / max(src, target)
        return "keep" if gap <= keep else "stretch" if gap <= stretch_only else "judge"

    ratios = []
    for label in targets:
        a, b = (float(v) for v in label.split(":"))
        ratios.append((label, max(a, b) / min(a, b)))
    need: dict[str, int] = {}
    for _label, target in ratios:
        if mode_of(target) == "judge":
            need[pair_of(target)] = max(need.get(pair_of(target), 0), full_cut(target))
    pairs = {
        p: {"need": n, "level": "none" if error else (levels or {}).get(p, "none")}
        for p, n in need.items()
    }
    plans = []
    for label, target in ratios:
        mode, pair, cut_need = mode_of(target), pair_of(target), full_cut(target)
        cut = 0
        if mode == "judge" and pairs[pair]["level"] != "none":
            cut = min(
                cut_need, round(pairs[pair]["need"] * int(pairs[pair]["level"]) / 100)
            )
        final = [width, height] if mode == "keep" else list(final_of(target))
        plans.append(
            {
                "target": label,
                "ratio": round(target, 6),
                "mode": mode,
                "pair": pair,
                "need": cut_need,
                "cut": cut,
                "final": final,
            }
        )
    decision: dict[str, Any] = {
        "size": [width, height],
        "keepTolerance": keep,
        "stretchOnly": stretch_only,
        "pairs": pairs,
        "elapsedS": 0.1,
    }
    if error:
        decision["error"] = error
    return {
        "size": [width, height],
        "decision": decision,
        "plans": plans,
        "model": "gpt-5.6-sol-high",
    }


class FakeProvider:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict[str, Any]] = []
        # 飞书通讯录（上传人姓名）：{open_id: 姓名}；contact_denied 时照线上没开权限回 99991672；contact_no_name 时
        # 照 2026-11-04 线上（只开了 contact:contact.base:readonly）回 200、user 里只有 open_id / union_id
        self.contact_names: dict[str, str] = {}
        self.contact_denied = False
        self.contact_no_name = False
        self.contact_calls: list[str] = []
        self.stage_counts: Counter[str] = Counter()
        self.image_counts: Counter[str] = Counter()
        self.image_mode = "ok"
        self.image_modes_by_model: dict[str, str] = {}
        self.qc_queue: list[str] = []
        self.p02_first_incomplete = False
        # 假拆解的对象（None = DEFAULT_OBJECTS 三只动物）；假画面描述的可变单元（None = 按对象生成）
        self.p02_objects: list[dict[str, Any]] | None = None
        self.p13_units: list[dict[str, Any]] | None = None
        # 假画面描述另加的键（2026-11-06：core_appeal / hypotheses 等）；None = 不加
        self.p13_extra: dict[str, Any] | None = None
        # 假拆解：判定能变的字段与参考图特征
        self.p02_variable: set[str] = set(DEFAULT_VARIABLE)
        self.p02_traits: dict[str, Any] = {"layout_kind": "scene", "has_text": False}
        # 假拆解里个别字段的取值（没写的用「Dxx 的取值」）
        self.p02_values: dict[str, Any] = {}
        # 假系列规则：变化域与锁定字段
        self.p04_domains: list[dict[str, Any]] = domains(DEFAULT_VARIABLE)
        self.p04_locked: list[dict[str, Any]] = []
        # P05 自定义任务：p05_tasks(plan_group) 返回这一组的任务列表；None = 每个槽位一个默认任务
        self.p05_tasks: Any = None
        self.p05_groups: list[dict[str, Any]] = []
        self.p05_seen: Counter[tuple[str, str]] = Counter()
        # P14 换主体清单：收到的 swap_units；自定义 p14_result(swap_units) 返回 result（None = 每个单元给 need 个）
        self.p14_inputs: list[list[dict[str, Any]]] = []
        self.p14_result: Any = None
        # P16 既有角色识别：收到的 units；p16_known 是认出来的 [{unit_id, source, evidence}]（None = 一个都不是）
        self.p16_inputs: list[list[dict[str, Any]]] = []
        self.p16_known: list[dict[str, Any]] | None = None
        # P17 规格比例判定：收到的 pattern_size / targets；p17_result 是 result（dict，或 callable() 返回 dict）
        self.p17_inputs: list[dict[str, Any]] = []
        self.p17_result: Any = None
        # P18 合理性复核：收到的 {review_group, directions}；p18_result(directions) 返回 result（None = 全部 pass）
        self.p18_inputs: list[dict[str, Any]] = []
        self.p18_result: Any = None
        # P19 底图合理性检查：收到的 base_direction；p19_result(base_direction) 返回 result（None = pass）
        self.p19_inputs: list[dict[str, Any]] = []
        self.p19_result: Any = None
        # P20 节日与中文字识别：收到的 {text_units, reference_profile}；p20_result 是 result（None = 不是节日图、没有中文字）
        self.p20_inputs: list[dict[str, Any]] = []
        self.p20_result: Any = None
        self.p06_families: tuple[str, ...] = ("gemini", "gpt")
        self.p06_i2i_families: tuple[str, ...] = ("gemini", "gpt")
        self._image_seq = 0
        self.overrides: dict[str, Any] = {}
        # 某个阶段的 LLM 调用直接回这个 HTTP 状态码（模拟 LiteLLM 线路挂了）：{"P06": 502}
        self.stage_status: dict[str, int] = {}
        # 文本消息原文；卡片消息记录其中全部文字，便于统一断言
        self.feishu_messages: list[str] = []
        # 传到飞书的消息图片（卡片里放图用）：image_key → 上传的表单字段
        self.feishu_images: dict[str, dict[str, Any]] = {}
        self.feishu_cards: list[dict[str, Any]] = []
        self.feishu_reject_cards = False
        # 传到飞书的文件（im/v1/files）：file_key → {name, type, data}；发出去的文件消息按顺序记 file_key；
        # feishu_fail_files > 0 时接下来的几次上传返回业务错误（测文件单独重试）
        self.feishu_files: dict[str, dict[str, Any]] = {}
        self.feishu_file_messages: list[str] = []
        self.feishu_fail_files = 0
        # 每条消息发给了谁（2026-11-11 动销逐人发）：[{to, id_type, msg_type, title}]，title 是卡片标题 / 文件名 / 文本；
        # feishu_fail_receivers = {receive_id: 次数}：给这个人的接下来几条消息返回业务错误（测一个人发不出去不挡别人）
        self.feishu_sent: list[dict[str, Any]] = []
        self.feishu_fail_receivers: dict[str, int] = {}
        # 应用 token：取了几次、回给程序的剩余秒数；feishu_token_invalid > 0 时接下来几次接口调用回 99991663（token 失效）
        self.feishu_token_requests = 0
        self.feishu_token_expire = 7200
        self.feishu_token_invalid = 0
        # 应用建的群（2026-11-20 推送群）：每次建群请求 {params, body, chat_id}；同一个 uuid 回同一个群（飞书 10 小时内的去重）。
        # feishu_chat_scope_missing = True 时回 99991672（应用没开「创建群」权限）
        self.feishu_chats: list[dict[str, Any]] = []
        self.feishu_chat_scope_missing = False
        # mooya 签好的图案链接（oss.mooya.test）下载到的内容：路径 → 字节，没登记的给一张小 PNG
        self.mooya_pattern_files: dict[str, bytes] = {}
        # 内存版 OSS：key → (内容, x-oss-meta-* 头)；oss_fail_puts > 0 时接下来的几次 PUT 返回 503
        self.oss_objects: dict[str, tuple[bytes, dict[str, str]]] = {}
        self.oss_requests: list[tuple[str, str, dict[str, str]]] = []
        self.oss_fail_puts = 0
        # 内存版飞书多维表格：建的表与视图、协作者、上传的素材、每一行；
        # bitable_fail 里的 (方法, 路径片段) 返回业务错误，用来测失败与重试
        self.bitable_calls: list[tuple[str, str]] = []
        self.bitable_apps: list[dict[str, Any]] = []
        self.bitable_tables: dict[str, dict[str, Any]] = {}
        self.bitable_members: list[dict[str, Any]] = []
        # 设成某个 open_id 时，再加这个人为协作者回 1063003（已经是协作者）
        self.member_exists: str | None = None
        self.bitable_files: dict[str, dict[str, str]] = {}
        self.bitable_records: dict[str, dict[str, Any]] = {}
        # 每条记录在哪张数据表（列记录时按表分）
        self.bitable_record_tables: dict[str, str] = {}
        self.bitable_fail: set[tuple[str, str]] = set()
        # 成批建行的幂等键：client_token → 那一次建的行（和飞书一样，同一个 token 再来拿回同一批）；
        # bitable_batch_lost > 0 时接下来几次成批建行建好了却回报错（响应丢了）
        self.bitable_batch_tokens: dict[str, list[dict[str, Any]]] = {}
        self.bitable_batch_lost = 0
        # 模拟人员字段写不进去（对方不在应用可见范围等）
        self.bitable_reject_person = False
        self._bitable_seq = 0
        # 回读记录（batch_get + automatic_fields）时的最后修改人：{record_id: open_id}
        self.bitable_modifiers: dict[str, str] = {}
        # 应用机器人自己的 open_id（GET /bot/v3/info 给的；程序写的格子最后修改人是它）；设成 None 时接口报错
        self.bot_open_id: str | None = BOT_OPEN_ID
        # 每张表的全部视图（含建表时的默认表格视图，带 view_id / property）；table["views"] 只记程序新建的视图
        self.bitable_views: dict[str, list[dict[str, Any]]] = {}
        # 和飞书一样：刚改掉的视图名还占着，紧接着建同名视图报 ViewNameDuplicated（{(表, 名字): 还要拒几次}）；
        # view_waits 记下程序为此等了几次、每次几秒
        self.bitable_view_reserved: dict[tuple[str, str], int] = {}
        self.view_waits: list[float] = []
        # Base v3 视图排序：{(表, 视图): sort_config}（2026-10-26 实测的写法：{"field": 列名, "desc": false}）；
        # sort_limited > 0 时接下来几次设排序报频率限制 800004135
        self.bitable_view_sorts: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.sort_limited = 0
        # Base v3 可见列与画册封面（记在视图的 visible / cover 上）；visible_limited > 0 时接下来几次写可见列报
        # 频率限制 800004135
        self.visible_limited = 0
        # Base v3 块：每张数据表在哪本表格、在哪个文件夹（None = 根目录）；建的文件夹 {id: {id, name, app}}
        self.bitable_table_apps: dict[str, str] = {}
        self.bitable_parents: dict[str, str | None] = {}
        self.bitable_folders: dict[str, dict[str, Any]] = {}
        # 单本表格的块数上限 {app: 上限}（2026-11-23 线上：数据表 + 仪表盘到 300 时复制数据表报 800080105）；没设的不限
        self.bitable_block_limit: dict[str, int] = {}
        # 订阅云文档事件：订阅过的 (file_token, file_type)；subscribe_error = (业务码, msg) 时返回错误
        self.bitable_subscriptions: list[tuple[str, str | None]] = []
        self.subscribe_error: tuple[int, str] | None = None
        # 知识库：挪入任务。wiki_fail_code 非 0 时移动接口直接返回这个业务码；
        # wiki_processing_left > 0 时前几次查询任务结果还在处理中
        self.wiki_fail_code: int | None = None
        self.wiki_processing_left = 0
        self.wiki_tasks: dict[str, dict[str, str]] = {}
        self.wiki_nodes: dict[str, str] = {}
        # 知识库里新建 / 复制出来的多维表格节点（每周选款表）：{node_token: obj_token}、{node_token: 标题}
        self.wiki_node_objs: dict[str, str] = {}
        self.wiki_titles: dict[str, str] = {}
        # 节点挂在哪个节点下面（None = 知识库根目录）、什么类型（bitable / docx）
        self.wiki_parents: dict[str, str | None] = {}
        self.wiki_types: dict[str, str] = {}
        # 高级权限：{app: 开没开}；开着时的角色 {app: [{role_id, role_name, role_type, table_rule_map}]}
        self.bitable_advanced: dict[str, bool] = {}
        self.bitable_roles: dict[str, list[dict[str, Any]]] = {}
        # 整本复制是异步的：复制出来的表格前 copy_pending 次读本身报 1254036「Bitable is copying」
        self.copy_pending = 0
        self.bitable_copying: dict[str, int] = {}
        # Base v3 仪表盘：{app: [{dashboard_id, name, blocks: [{block_id, name, type, data_config, position}]}]}；
        # 新建的多维表格自带一个空的「Dashboard」。dashboard_denied 时照线上没开权限回 99991672；
        # dashboard_fail_blocks > 0 时接下来几次建组件失败；dashboard_fail_deletes[app] > 0 时那本接下来几次删仪表盘失败
        self.bitable_dashboards: dict[str, list[dict[str, Any]]] = {}
        self.dashboard_denied = False
        self.dashboard_fail_blocks = 0
        self.dashboard_fail_deletes: dict[str, int] = {}
        # 删知识库节点（飞书没公开，线上回 131005；这里照能删来测删得掉的那条路）：wiki_delete_fail 设成错误码时失败；
        # 删掉的节点记在 wiki_deleted
        self.wiki_delete_fail = 0
        self.wiki_deleted: list[str] = []
        # 假 mooya 机器调用接口（出套图）：每个任务第 n 次查进度返回 mooya_script[n-1]（超出取最后一个）；
        # 出完给 mooya_scenes 张场景图 + 白底图，partial 少一张。mooya_fail = {"submit"|"status"|"image": HTTP 状态码}
        self.mooya_token = "test-mooya-token"
        # 每个令牌绑一个客户端和租户（和 mooya 的 SERVICE_API_CLIENTS 一样）：mooya_token 是老客户端（platform_internal），
        # mooya_tokens 是另加的；任务只有交它的租户查得到；
        # 货号 /codes 按租户 + 前缀续号（mooya_code_start[前缀] 是已经占到的号），同一个 ref 拿回同一个号；
        # 取图时带的 variant 记在 mooya_variants（任务, 图, variant）；export 只在字标租户贴字标（图换一张）
        self.mooya_tokens: dict[str, tuple[str, str]] = {
            "test-mooya-deerflow": ("pod-blanket-deerflow", "ai_temu_deerflow"),
        }
        self.mooya_badge_tenants = {"ai_temu", "ai_temu_deerflow"}
        self.mooya_codes: dict[tuple[str, str], dict[str, Any]] = {}
        self.mooya_code_last: dict[tuple[str, str], int] = {}
        self.mooya_code_start: dict[str, int] = {}
        self.mooya_variants: list[tuple[int, str, str | None]] = []
        self.mooya_jobs: dict[int, dict[str, Any]] = {}
        self.mooya_keys: dict[str, int] = {}
        self.mooya_calls: list[tuple[str, str]] = []
        self.mooya_script: list[str] = ["queued", "running", "done"]
        self.mooya_scenes = 3
        self.mooya_fail: dict[str, int] = {}
        # partial / failed 时 mooya 载荷里的 error（线上像「pattern_pipeline_baseline 生图失败: HTTP 500: …」）
        self.mooya_error = "上游失败"
        # 假 mooya Pattern DNA 编译（/pattern-dna/compile）：每次请求的 meta 依次记在 mooya_dna_requests；
        # 失败用 mooya_fail["dna"] = HTTP 状态码，等不到（ReadTimeout）用 mooya_dna_timeout = True；
        # mooya_dna_gate 不是 None 时先等它（最多 5 秒）再回，用来看编译和 P05 是不是同时在跑
        self.mooya_dna_requests: list[dict[str, Any]] = []
        self.mooya_dna_timeout = False
        self.mooya_dna_gate: threading.Event | None = None
        # 假 mooya 叠线逐档裁切（/crop-line-fit，规格图 temu.listed.sizes.engine: crop_line_fit）：几何同 mooya
        # crop_line_fit（crop_fit_reply）。每次请求的 {meta, client, size, format, bytes} 记在 mooya_fit_requests；
        # mooya_fit_levels 是各边对取到的档（"none" = 四档都切到内容、不裁）；mooya_fit_error 非空时 decision 带 error
        # （判档失败、不裁）；HTTP 失败用 mooya_fail["fit"] = 状态码；mooya_fit_reply(回包) 可以就地改回包（测不合格的 plan）
        self.mooya_fit_requests: list[dict[str, Any]] = []
        self.mooya_fit_levels: dict[str, str] = {"left_right": "50", "top_bottom": "50"}
        self.mooya_fit_error = ""
        self.mooya_fit_reply: Any = None
        # 假 mooya 直接编辑（/direct-edit，定制订单）：回一张和底图同尺寸的图（mooya_edit_size 不是 None 时按它）。每次请求的
        # {meta, client, size, photo（照片尺寸或 None）} 记在 mooya_edit_requests；文字核对缺省读回 expect_text（ok），
        # mooya_edit_read 非 None 时读成它（对不上 ok 为假）；mooya_edit_fail = {kind: HTTP 状态码} 让某一类失败
        self.mooya_edit_requests: list[dict[str, Any]] = []
        self.mooya_edit_read: str | None = None
        self.mooya_edit_fail: dict[str, int] = {}
        self.mooya_edit_size: tuple[int, int] | None = None
        # 假 mooya 规格图案包（/spec-pack，规格图 temu.listed.sizes.engine: spec_pack）：回 spec_pack_reply 的 ZIP 和
        # X-Spec-Pack 头。每次请求的 {meta, client, sha256} 记在 mooya_spec_requests；HTTP 失败用 mooya_fail["spec"] = 状态码；
        # mooya_spec_reply(回包) 可以就地改回包（测对不上的包）
        self.mooya_spec_requests: list[dict[str, Any]] = []
        self.mooya_spec_reply: Any = None
        self.mooya_presets = ["pod_blanket", "pod_blanket_2d"]
        # 新建的任务 failed 时一张图都没有（否则 failed 也带图，按缺图算）
        self.mooya_no_images = False
        # 出完带交付清单（mooya 交付包的顺序与文件名）：场景图按 mooya_delivery_order（场景图下标，缺省原顺序），
        # 最后一张是尺码图 file-9001。关着时载荷里没有 delivery（老版本 mooya）
        self.mooya_delivery = False
        self.mooya_delivery_order: list[int] | None = None
        # 包里换成派生版本的场景图下标（2D 标签的加字副本）：清单里是 file-81NN，role / title 照来源图
        self.mooya_delivery_derived: tuple[int, ...] = ()
        # 场景图的方案 id（按场景图下标；None = 0n_tpl）：上架图位校验看 04 / 05 / 08 / 07 在哪一位
        self.mooya_plan_ids: list[str] | None = None
        # 改过上传图里拼错的字的任务（2026-11-09）：出完的图片清单最后多一张 id = role = pattern（版本 revs["pattern"]，缺省 p1）
        self.mooya_pattern_jobs: set[int] = set()
        # P15 上架标题的假回答
        self.p15_result: dict[str, Any] = {
            "title": "Flannel Blanket Throw 280GSM Floral Print Cozy Throw for Couch Sofa Living Room Decor",
            "is_custom": False,
            "lead_type": "graphic",
            "holiday": None,
            "gift_led": False,
            "theme": "floral",
        }
        # 假妙手开放平台（miaoshou.test）：按 secret 验签；店铺、采集箱商品（{detail_id: 商品}）、每次调用（路径尾段, body）。
        # miaoshou_fail = {路径尾段: 错误码}（如 {"get_shop_list": "appNoPermission"}）；
        # miaoshou_timeout = {路径尾段: "before" | "after"}：请求处理之前 / 之后断开（after = 妙手已经做了）
        self.miaoshou_key = "ak_test"
        self.miaoshou_secret = "as_test_secret"
        self.miaoshou_calls: list[tuple[str, Any]] = []
        self.miaoshou_fail: dict[str, str] = {}
        self.miaoshou_timeout: dict[str, str] = {}
        self.miaoshou_shops: list[dict[str, Any]] = []
        self.miaoshou_items: dict[int, dict[str, Any]] = {}
        # 发布之后：auto = 下一次查采集箱就是 published；hold = 一直 notPublished（发布失败 / 还在审）
        self.miaoshou_publish = "auto"
        self.miaoshou_title_limit = 250
        # 店铺模式保存回成功、但品牌没存上（读回来还是原来的）
        self.miaoshou_brand_ignored = False
        self._miaoshou_seq = 9_000_000_000
        # 假 mooya 的白底图质检结果（2026-10-30 起任务里带 baseline）：None = 不带（老版本）；
        # 任务动作端点 /showcase/jobs/<id>/actions：mooya_actions 记每次 (任务, 动作)，mooya_actions_supported 关掉 = 老版本 404
        self.mooya_baseline: dict[str, Any] | None = None
        self.mooya_actions: list[tuple[int, str]] = []
        self.mooya_actions_supported = True
        # 飞书列记录带 automatic_fields 时的最后修改时间：{record_id: 毫秒}
        self.bitable_modified_at: dict[str, int] = {}
        # 假 Temu 官方接口（temu.test）：商品 {goods_id: 商品}，调用 (type, 参数)，temu_open_fail = {type: (errorCode, errorMsg)}，
        # 改标题（partial.update）后读回的标题：temu_open_apply_titles 为真时马上生效，否则还是旧标题（审核中）
        self.temu_open_goods: dict[int, dict[str, Any]] = {}
        self.temu_open_calls: list[tuple[str, dict[str, Any]]] = []
        self.temu_open_fail: dict[str, tuple[Any, str]] = {}
        self.temu_open_apply_titles = True
        self.temu_open_secret = "temu_secret"
        # 假 mooya 的 Temu 上架与四家店底账（/api/service/v1/temu/*，2026-10-30 统一到 mooya）：
        # 店铺 {租户: [店铺]}、上架单 {id: 载荷 + tenant / client}、轨迹、底账 {(租户, 货号): 一行}、
        # temu_problems = {ref: [原因]}（建单 409）、temu_calls 记每次 (方法, 路径, body)、img.test 上的图（人工款主图）
        self.temu_stores: dict[str, list[dict[str, Any]]] = {}
        self.temu_listings: dict[int, dict[str, Any]] = {}
        self.temu_events: list[dict[str, Any]] = []
        self.temu_listed: dict[tuple[str, str], dict[str, Any]] = {}
        self.temu_problems: dict[str, list[str]] = {}
        # 定制款按定制发布那一版的 mooya（2026-12-24）：上架单载荷带 custom、认 custom 动作；关着是老版本，都没有。
        # temu_custom_refuse 里的 ref 做 custom 动作时退回（409）
        self.temu_custom = False
        self.temu_custom_refuse: dict[str, list[str]] = {}
        self.temu_calls: list[tuple[str, str, Any]] = []
        self._temu_clock = 0
        # 底账的图案下载链接（/temu/listed/<id>/pattern，2026-11-09）：底账那一行带 noPattern 时 404 + reason no_pattern；
        # temu_pattern_missing 为真时装成还没上这个接口的老 mooya（404、没有 reason）；每签一次链接换一个签名
        self.temu_pattern_missing = False
        self.temu_pattern_signed = 0
        # 按天销量（/temu/sales/daily，2026-11-13）：{(租户, 日期): 载荷}，没有的日子回空（店照列、0 件、complete 为真）；
        # temu_sales_fail = {租户: HTTP 状态码}（404 = 还没上这个接口的老 mooya）
        self.temu_sales: dict[tuple[str, str], dict[str, Any]] = {}
        self.temu_sales_fail: dict[str, int] = {}

    def _miaoshou(self, request: httpx.Request) -> httpx.Response:
        from podflow import miaoshou as ms

        path = request.url.path
        tail = path.rsplit("/", 1)[-1]
        text = request.content.decode("utf-8")
        body = json.loads(text) if text else {}

        def ok(data: Any) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "result": "success",
                    "code": "success",
                    "message": "success",
                    "data": data,
                },
            )

        def fail(code: str, message: str = "") -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "result": "fail",
                    "code": code,
                    "message": message or code,
                    "data": None,
                },
            )

        with self.lock:
            self.miaoshou_calls.append((tail, body))
            expected = ms.sign(
                self.miaoshou_secret,
                path,
                request.headers.get("x-timestamp", ""),
                request.headers.get("x-app-key", ""),
                text,
            )
            if request.headers.get("x-app-key") != self.miaoshou_key:
                return fail("appNotFound")
            if request.headers.get("x-sign") != expected:
                return fail("signInvalid", "签名验证不通过")
            if tail in self.miaoshou_fail:
                return fail(self.miaoshou_fail[tail], "fake")
            if self.miaoshou_timeout.get(tail) == "before":
                raise httpx.ReadTimeout("模拟读超时", request=request)
            response = self._miaoshou_route(tail, body, ok, fail)
            if self.miaoshou_timeout.get(tail) == "after":
                self.miaoshou_timeout.pop(tail)
                raise httpx.ReadTimeout("模拟读超时（妙手已处理）", request=request)
            return response

    def _miaoshou_route(self, tail: str, body: dict[str, Any], ok: Any, fail: Any) -> httpx.Response:
        if tail == "get_shop_list":
            size = body.get("pageSize") or 100
            start = (int(body.get("pageNo") or 1) - 1) * size
            return ok({"shopList": self.miaoshou_shops[start : start + size]})
        if tail == "get_publish_site_options":
            return ok({"publishSiteOptions": [{"key": "US", "value": "美国站"}]})
        if tail == "get_item_options":
            return ok({"catIdAndProductNameMaxLengthMap": {"11901": self.miaoshou_title_limit}})
        if tail == "get_site_collect_item_info":
            item = self.miaoshou_items.get(int(body["detailId"]))
            if item is None:
                return fail("fail", "采集箱商品不存在")
            return ok(
                {
                    "editModel": "site",
                    "claimToShopIds": [],
                    "siteCollectItemInfo": json.loads(json.dumps(item["info"])),
                }
            )
        if tail == "create_collect_box_item":
            self._miaoshou_seq += 1
            detail_id = self._miaoshou_seq
            info = body["siteCollectItemInfo"]
            self.miaoshou_items[detail_id] = {
                "info": info,
                "status": "notPublished",
                "published_by": None,
                "gmt_create": datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S"),
            }
            return ok({"collectBoxDetailId": detail_id})
        if tail == "save_site_collect_item_info":
            item = self.miaoshou_items.get(int(body["detailId"]))
            if item is None:
                return fail("fail", "采集箱商品不存在")
            item["info"] = body["siteCollectItemInfo"]
            return ok(None)
        # 店铺模式（和真接口一样，2026-10-29 实测）：品牌 brandId 只在这里；读出来的 editModel 在外层是 shop、里面是空的
        if tail == "get_shop_collect_item_info":
            item = self.miaoshou_items.get(int(body["detailId"]))
            if item is None:
                return fail("fail", "采集箱商品不存在")
            shop = str(body.get("shopId"))
            info = json.loads(json.dumps(item["info"]))
            entry = next(
                (e for e in info.get("collectBoxDetailShopList") or [] if str(e.get("shopId")) == shop),
                None,
            )
            if entry is None:
                return fail("fail", "这家店没有认领这个商品")
            shop_info = {k: v for k, v in info.items() if k not in ("collectBoxDetailShopList", "detailId")}
            shop_info.update(
                detailId=int(body["detailId"]),
                shopId=body["shopId"],
                editModel=None,
                itemNum=entry.get("itemNum"),
                brandId=(item.get("brands") or {}).get(shop),
            )
            return ok(
                {
                    "editModel": "shop",
                    "claimToShopIds": [body["shopId"]],
                    "shopCollectItemInfo": shop_info,
                }
            )
        if tail == "save_shop_collect_item_info":
            item = self.miaoshou_items.get(int(body.get("detailId") or 0))
            if item is None:
                return fail("fail", "采集箱商品不存在")
            info = body.get("shopCollectItemInfo") or {}
            # 真接口必填（Apifox）：外层 detailId / shopId，里面的 editModel 只能是 shop / site
            if body.get("shopId") in (None, "") or info.get("editModel") not in (
                "shop",
                "site",
            ):
                return fail("paramError", "参数错误")
            if not info.get("title") or not info.get("skuMap"):
                return fail("paramError", "参数错误：店铺模式数据不全")
            if not self.miaoshou_brand_ignored:
                item.setdefault("brands", {})[str(body["shopId"])] = info.get("brandId")
            return ok(None)
        if tail == "search_collect_box_detail_list":
            wanted = (body.get("filter") or {}).get("status")
            rows = []
            for detail_id, item in sorted(self.miaoshou_items.items(), reverse=True):
                if item["status"] == "publishing" and self.miaoshou_publish == "auto":
                    item["status"] = "published"
                status = "notPublished" if item["status"] == "publishing" else item["status"]
                if wanted and status != wanted:
                    continue
                info = item["info"]
                # 和真接口一样（2026-10-29 实测）：列表里的 itemNum 是空的，货号只在详情的店铺那一条里；
                # gmtCreate 是北京时间
                rows.append(
                    {
                        "collectBoxDetailId": str(detail_id),
                        "itemNum": None,
                        "title": info.get("title"),
                        "gmtCreate": item.get("gmt_create") or "2026-10-23 16:00:00",
                        "collectBoxDetailShopList": [{"shopId": str(s.get("shopId"))} for s in info.get("collectBoxDetailShopList") or []],
                    }
                )
            size = body.get("pageSize") or 500
            start = (int(body.get("pageNo") or 1) - 1) * size
            return ok({"detailList": rows[start : start + size]})
        if tail == "save_move_collect_task":
            for detail_id in body["detailIds"]:
                item = self.miaoshou_items.get(int(detail_id))
                if item is None:
                    return fail("fail", f"采集箱商品 {detail_id} 不存在")
                item["status"] = "publishing"
                item["published_by"] = body["shopIdAndSitesMap"]
            return ok(None)
        if tail == "delete_collect_box_detail":
            removed = [d for d in body["detailIds"] if self.miaoshou_items.pop(int(d), None)]
            return ok(
                {
                    "successNum": len(removed),
                    "failNum": len(body["detailIds"]) - len(removed),
                }
            )
        return fail("routeNotFound", tail)

    def _mooya_payload(self, job: dict[str, Any]) -> dict[str, Any]:
        status = job["status"]
        images = []
        if status in ("done", "partial", "failed"):
            count = self.mooya_scenes - (1 if status != "done" else 0)
            if status == "failed" and job.get("no_images"):
                count = 0
            for i in range(count):
                images.append(
                    {
                        "id": f"scene-{i + 1:02d}",
                        "role": "scene",
                        "index": i + 1,
                        "title": f"场景 {i + 1}",
                        "planId": self.mooya_plan_ids[i] if self.mooya_plan_ids and i < len(self.mooya_plan_ids) else f"0{i + 1}_tpl",
                        "vibe": "accent" if i % 2 == 0 else "immersive",
                        "shotType": "",
                        "rev": job["revs"].get(f"scene-{i + 1:02d}", "r1"),
                    }
                )
            if count:
                images.append(
                    {
                        "id": "baseline",
                        "role": "baseline",
                        "index": 0,
                        "title": "白底图",
                        "planId": "",
                        "vibe": "",
                        "shotType": "",
                        "rev": job["revs"].get("baseline", "r1"),
                    }
                )
            if count and job["id"] in self.mooya_pattern_jobs:
                images.append(
                    {
                        "id": "pattern",
                        "role": "pattern",
                        "index": 0,
                        "title": "图案",
                        "planId": "",
                        "vibe": "",
                        "shotType": "",
                        "rev": job["revs"].get("pattern", "p1"),
                    }
                )
        payload = {
            "jobId": job["id"],
            "taskId": job["id"] * 10,
            "status": status,
            "preset": job["meta"].get("preset"),
            "clientRef": job["meta"].get("client_ref"),
            "currentStep": "showcase_render" if status == "running" else None,
            "currentStepLabel": {
                "running": "场景出图",
                "waiting_human": "白底图等人工确认",
            }.get(status),
            "render": {
                "expected": self.mooya_scenes,
                "actual": sum(1 for i in images if i["role"] == "scene"),
                "missing": [self.mooya_scenes - 1] if status == "partial" else [],
            },
            "retrying": False,
            "retryCount": 0,
            "error": self.mooya_error if status in ("partial", "failed") else None,
            "errorAttribution": None,
            "images": images,
        }
        if self.mooya_delivery:
            payload["delivery"] = self._mooya_delivery(job, images)
        if self.mooya_baseline is not None:
            payload["baseline"] = dict(self.mooya_baseline)
        return payload

    def _temu_open(self, request: httpx.Request) -> httpx.Response:
        """假 Temu Partner 接口：按 temu_open.sign 验签；商品列表按 searchText / goodsIdList 筛，部分编辑改标题。"""
        from podflow import temu_open as to

        body = json.loads(request.content)
        with self.lock:
            self.temu_open_calls.append((body.get("type"), body))
            if body.get("sign") != to.sign(self.temu_open_secret, body):
                return httpx.Response(
                    200,
                    json={
                        "success": False,
                        "errorCode": 7000016,
                        "errorMsg": "sign invalid",
                    },
                )
            if body.get("type") in self.temu_open_fail:
                code, msg = self.temu_open_fail[body["type"]]
                return httpx.Response(200, json={"success": False, "errorCode": code, "errorMsg": msg})
            if body["type"] == "bg.local.goods.list.query":
                items = list(self.temu_open_goods.values())
                if body.get("goodsIdList"):
                    wanted = {int(g) for g in body["goodsIdList"]}
                    items = [g for g in items if int(g["goodsId"]) in wanted]
                elif body.get("searchText"):
                    items = [g for g in items if body["searchText"][:20] in g["goodsName"]]
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "result": {"total": len(items), "goodsList": items},
                    },
                )
            if body["type"] == "bg.local.goods.partial.update":
                goods = self.temu_open_goods.get(int(body["goodsId"]))
                if goods is None:
                    return httpx.Response(
                        200,
                        json={
                            "success": False,
                            "errorCode": 150010001,
                            "errorMsg": "goods not found",
                        },
                    )
                if self.temu_open_apply_titles:
                    goods["goodsName"] = body["goodsBasic"]["goodsName"]
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "result": {"modifyId": f"M{body['goodsId']}"},
                    },
                )
        return httpx.Response(200, json={"success": False, "errorCode": 404, "errorMsg": "unknown type"})

    def _mooya_delivery(self, job: dict[str, Any], images: list[dict[str, Any]]) -> dict[str, Any] | None:
        scenes = [i for i in images if i["role"] == "scene"]
        if not scenes:
            return None
        order = self.mooya_delivery_order or list(range(len(scenes)))
        files = [
            {
                "imageId": f"file-{8100 + i}" if i in self.mooya_delivery_derived else scenes[i]["id"],
                "role": "scene",
                "title": scenes[i]["title"],
                "rev": scenes[i]["rev"],
            }
            for i in order
            if i < len(scenes)
        ]
        files.append(
            {
                "imageId": "file-9001",
                "role": "insert",
                "title": "毯子尺码对照图",
                "rev": job["revs"].get("file-9001", "r1"),
            }
        )
        for seq, f in enumerate(files, 1):
            f.update(seq=seq, fileName=f"{seq:03d}.png")
        return {
            "packageId": job["id"] + 5000,
            "name": job["meta"].get("client_ref"),
            "files": files,
        }

    def _mooya_dna(
        self, request: httpx.Request, meta: dict[str, Any], gate: threading.Event | None
    ) -> httpx.Response:
        """假 mooya Pattern DNA 编译：三档 × 两链路（或 meta 里写的），每条一句可辨认的提示词。"""
        if gate is not None:
            gate.wait(5)
        if self.mooya_dna_timeout:
            raise httpx.ReadTimeout("timed out", request=request)
        if self.mooya_fail.get("dna"):
            return httpx.Response(self.mooya_fail["dna"], json={"error": "fake"})
        levels = meta.get("similarity_levels") or ["low", "medium", "high"]
        modes = meta.get("generation_modes") or [
            "dna_only_generation",
            "dna_plus_reference_image_generation",
        ]
        n = len(self.mooya_dna_requests)
        items = [
            {
                "similarity_level": level,
                "generation_mode": mode,
                "gen_mode": "i2i" if "plus" in mode else "t2i",
                "prompt": f"Pattern DNA prompt #{n} {level} {mode}: keep the motif rhythm, recolor the ground",
                "fallback": False,
                "negative_prompt": "",
            }
            for level in levels
            for mode in modes
        ]
        return httpx.Response(
            200,
            json={
                "dna": {"motifs": ["fake"]},
                "items": items,
                "target_model": meta.get("target_model") or "gpt_image_25_sunburst",
                # 没传 output_intent = 跟随识图：假装认出的是单幅构图
                "output_intent": meta.get("output_intent") or "standalone_pattern",
                "count": len(items),
            },
        )

    def _mooya_fit(self, request: httpx.Request, client_name: str) -> httpx.Response:
        """假 mooya 叠线逐档裁切：按上传那张图的尺寸回决定与 plans（crop_fit_reply）。调用方已持有 self.lock。"""
        if self.mooya_fail.get("fit"):
            return httpx.Response(self.mooya_fail["fit"], json={"error": "fake"})
        meta = json.loads(multipart_part(request, "meta"))
        data = multipart_part(request, "image")
        img = Image.open(io.BytesIO(data))
        self.mooya_fit_requests.append(
            {
                "meta": meta,
                "client": client_name,
                "size": img.size,
                "format": img.format,
                "bytes": len(data),
            }
        )
        reply = crop_fit_reply(
            img.size[0],
            img.size[1],
            meta["targets"],
            keep=float(meta.get("keep_tolerance", 0.01)),
            levels=self.mooya_fit_levels,
            error=self.mooya_fit_error,
        )
        if self.mooya_fit_reply is not None:
            self.mooya_fit_reply(reply)
        return httpx.Response(200, json=reply)

    def _mooya_spec(self, request: httpx.Request, client_name: str) -> httpx.Response:
        """假 mooya 规格图案包：回 ZIP 字节 + X-Spec-Pack 头（spec_pack_reply）。调用方已持有 self.lock。"""
        meta = json.loads(multipart_part(request, "meta"))
        data = multipart_part(request, "image")
        self.mooya_spec_requests.append(
            {"meta": meta, "client": client_name, "sha256": hashlib.sha256(data).hexdigest()}
        )
        if self.mooya_fail.get("spec"):
            return httpx.Response(self.mooya_fail["spec"], json={"error": "扩图没成：fake"})
        reply = spec_pack_reply(meta["code"], float(meta["bleed_cm"]), int(meta["jpeg_quality"]))
        if self.mooya_spec_reply is not None:
            self.mooya_spec_reply(reply)
        return httpx.Response(
            200,
            content=reply["zip"],
            headers={"Content-Type": "application/zip", "X-Spec-Pack": json.dumps(reply["meta"], ensure_ascii=True)},
        )

    def _mooya_edit(self, request: httpx.Request, client_name: str) -> httpx.Response:
        """假 mooya 直接编辑：回一张同尺寸的 PNG（base64）和核对结果（同 mooya service_direct_edit.payload）。调用方已持有 self.lock。"""
        meta = json.loads(multipart_part(request, "meta"))
        img = Image.open(io.BytesIO(multipart_part(request, "image")))
        try:
            photo = Image.open(io.BytesIO(multipart_part(request, "ref_photo"))).size
        except KeyError:
            photo = None
        kind = meta.get("kind") or "text"
        self.mooya_edit_requests.append({"meta": meta, "client": client_name, "size": img.size, "photo": photo})
        if self.mooya_edit_fail.get(kind):
            return httpx.Response(self.mooya_edit_fail[kind], json={"error": f"直接编辑失败（{kind}）"})
        width, height = self.mooya_edit_size or img.size
        expected = meta.get("expect_text") or ""
        check = None
        attempts = 1
        if expected and kind != "mockup":
            read = expected if self.mooya_edit_read is None else self.mooya_edit_read
            attempts = 1 if read == expected else 2
            check = {"attempts": attempts, "expected": expected, "read": read, "ok": read == expected}
        history_id = 700 + len(self.mooya_edit_requests)
        data = make_png(history_id, size=(width, height))
        return httpx.Response(
            200,
            json={
                "image": base64.b64encode(data).decode(),
                "mime": "image/png",
                "width": width,
                "height": height,
                "kind": kind,
                "prompt": f"Edit Image #1: {meta.get('intent', '')[:40]}",
                "planTitle": "定制名字替换",
                "planPath": "free",
                "model": "gpt-image-2.5-flare",
                "historyId": history_id,
                "check": check,
                "attempts": attempts,
            },
        )

    def _mooya_codes(self, request: httpx.Request, tenant: str) -> httpx.Response:
        """货号：POST {prefix, ref} 领号（同一个 ref 拿回原来的号，201 新领 / 200 已有）；GET ?prefix= 看下一个号。
        调用方已持有 self.lock。"""
        if self.mooya_fail.get("codes"):
            return httpx.Response(self.mooya_fail["codes"], json={"error": "fake"})
        if request.method == "GET":
            prefix = request.url.params.get("prefix") or ""
            last = self.mooya_code_last.get((tenant, prefix.upper()), self.mooya_code_start.get(prefix, 0))
            return httpx.Response(200, json={"prefix": prefix, "next": f"{prefix}{last + 1:04d}"})
        body = json.loads(request.content)
        prefix, ref = body["prefix"], body["ref"]
        old = self.mooya_codes.get((tenant, ref))
        if old:
            return httpx.Response(200, json={**old, "created": False})
        key = (tenant, prefix.upper())
        number = self.mooya_code_last.get(key, self.mooya_code_start.get(prefix, 0)) + 1
        self.mooya_code_last[key] = number
        item = {
            "code": f"{prefix}{number:04d}",
            "prefix": prefix,
            "number": number,
            "ref": ref,
        }
        self.mooya_codes[(tenant, ref)] = item
        return httpx.Response(201, json={**item, "created": True})

    # ---------------------------------------------------------------- 假 mooya：Temu 上架与底账

    def temu_tick(self) -> str:
        """假 mooya 的 updated_at：每改一次往后一秒（底账增量拉按它翻页）。"""
        self._temu_clock += 1
        return (datetime(2026, 10, 30, 12, 0, 0) + timedelta(seconds=self._temu_clock)).isoformat() + "Z"

    def temu_listing(self, listing_id: int, **changes: Any) -> dict[str, Any]:
        """测试里改一条上架单（状态、妙手 ID、标题…），记一条轨迹。"""
        item = self.temu_listings[listing_id]
        before = item.get("state")
        item.update(changes)
        item["updatedAt"] = self.temu_tick()
        if "state" in changes and changes["state"] != before:
            self._temu_event(
                item,
                frm=before,
                to=changes["state"],
                stage="publish" if changes["state"] == "published" else "listing",
            )
        return item

    def _temu_event(
        self,
        item: dict[str, Any],
        *,
        frm: Any,
        to: Any,
        stage: str,
        actor: str | None = None,
    ) -> None:
        self.temu_events.append(
            {
                "id": len(self.temu_events) + 1,
                "at": item.get("updatedAt"),
                "stage": stage,
                "from": frm,
                "to": to,
                "actor": actor or "system:temu-listing",
                "source": "engine",
                "reason": None,
                "payload": None,
                "listingId": item["id"],
                "ref": item.get("ref"),
                "code": item.get("code"),
                "store": item["store"]["key"],
                "client": item.get("client"),
            }
        )

    def temu_add_listed(self, tenant: str, code: str, store: dict[str, Any], **values: Any) -> dict[str, Any]:
        """往假 mooya 底账里放一行（1店 / 2店的、或 mooya 自己上架记的）。"""
        key = (tenant, code)
        old = self.temu_listed.get(key) or {}
        item = {
            "id": old.get("id") or (len(self.temu_listed) + 1),
            "code": code,
            "tenant": tenant,
            "store": store,
            "title": values.pop("title", f"{code} Flannel Blanket 280GSM"),
            "detailId": values.pop("detailId", None),
            "listedAt": values.pop("listedAt", "2026-10-30T05:00:00Z"),
            "source": values.pop("source", "engine"),
            "listingId": values.pop("listingId", None),
            "packageId": None,
            "snapshot": values.pop(
                "snapshot",
                {
                    "label": "",
                    "task": "",
                    "store": store["column"],
                    "prices": [],
                    "images": [{"n": 1}],
                    "main_kind": "其他",
                },
            ),
            "mainImage": values.pop("mainImage", {"url": f"http://img.test/{code}.jpg"}),
            "package": values.pop("package", None),
            "human": {
                "temu_status": None,
                "temu_product_id": None,
                "product_url": None,
                "sales_total": None,
                "sales_7d": None,
                "revenue_total": None,
                "data_updated_on": None,
                "note": None,
                **values.pop("human", {}),
            },
            "humanUpdatedAt": None,
            "humanUpdatedBy": None,
            "titleSync": values.pop("titleSync", None),
            "temuGoods": None,
            **values,
        }
        item["updatedAt"] = self.temu_tick()
        self.temu_listed[key] = item
        return item

    def _mooya_temu(self, request: httpx.Request, method: str, path: str, client: str, tenant: str) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        self.temu_calls.append((method, path, body or dict(request.url.params)))
        params = request.url.params
        if path == "/temu/stores":
            return httpx.Response(200, json={"tenant": tenant, "stores": self.temu_stores.get(tenant, [])})
        if path == "/temu/sales/daily":
            if tenant in self.temu_sales_fail:
                return httpx.Response(self.temu_sales_fail[tenant], json={"error": "fake"})
            day = params.get("date") or ""
            empty = {
                "date": day,
                "ordersSyncedAt": f"{day}T23:59:00Z",
                "complete": True,
                "stores": [
                    {"key": s["key"], "label": s["label"], "column": s.get("column") or s["label"], "shopId": None, "units": 0, "orders": 0, "activeCodes": 0, "newCodes": 0, "unmatchedUnits": 0, "unmatchedOrders": 0}
                    for s in self.temu_stores.get(tenant, [])
                ],
                "codes": [],
            }
            return httpx.Response(200, json={**self.temu_sales.get((tenant, day), empty), "tenant": tenant})
        if path == "/temu/listings" and method == "POST":
            ref = body["ref"]
            for item in self.temu_listings.values():
                if item["tenant"] == tenant and item["client"] == client and item["ref"] == ref and item["state"] != "cancelled":
                    return httpx.Response(200, json={"listing": item, "created": False})
            if ref in self.temu_problems:
                return httpx.Response(
                    409,
                    json={"error": "图位对不上", "problems": self.temu_problems[ref]},
                )
            store = next(
                (s for s in self.temu_stores.get(tenant, []) if s["key"] == body["store"]),
                None,
            )
            if store is None or not store.get("enabled", True):
                return httpx.Response(409, json={"error": "店铺停用着", "problems": ["店铺停用着"]})
            listing_id = 700 + len(self.temu_listings) + 1
            item = {
                "id": listing_id,
                "ref": ref,
                "client": client,
                "tenant": tenant,
                "code": body["code"],
                "store": {
                    "key": store["key"],
                    "label": store["label"],
                    "column": store["column"],
                },
                "state": "queued",
                "stateLabel": "排队中",
                "held": bool(body.get("held")),
                "jobId": body["job_id"],
                "detailId": None,
                "title": body.get("title") or "",
                "titleMeta": body.get("title_meta") or {},
                "titleSource": body.get("title_source") or None,
                "titleDirty": False,
                "brandNote": None,
                "waitReason": None,
                "lastError": "",
                "errorKind": None,
                "images": [],
                "publishedAt": None,
                "body": body,
                "actions": {
                    "cancel": True,
                    "hold": True,
                    "release": False,
                    "retry": False,
                    "editTitle": True,
                },
            }
            if self.temu_custom:
                item["custom"] = {
                    "human": body.get("custom_human"),
                    "prefill": body.get("custom_prefill"),
                    "model": False,
                    "box": False,
                    "waitingSwitch": False,
                    "manual": False,
                }
                item["actions"]["custom"] = True
            item["updatedAt"] = self.temu_tick()
            self.temu_listings[listing_id] = item
            self._temu_event(item, frm=None, to="queued", stage="listing", actor=body.get("actor"))
            return httpx.Response(201, json={"listing": item, "created": True})
        if path == "/temu/listings" and method == "GET":
            ids = {int(i) for i in (params.get("ids") or "").split(",") if i}
            refs = {r for r in (params.get("refs") or "").split(",") if r}
            found = [i for i in self.temu_listings.values() if i["tenant"] == tenant and i["client"] == client and (i["id"] in ids or i["ref"] in refs)]
            return httpx.Response(200, json={"listings": found})
        if path == "/temu/listings/import" and method == "POST":
            results = []
            for entry in body["items"]:
                if entry.get("state") in ("chosen", "queued"):
                    results.append({"ref": entry["ref"], "ok": False, "error": "不用搬"})
                    continue
                existing = next(
                    (i for i in self.temu_listings.values() if i["tenant"] == tenant and i["ref"] == entry["ref"]),
                    None,
                )
                state = {"listed": "published", "creating": "create_unknown"}.get(entry["state"], entry["state"])
                if existing is None:
                    listing_id = 700 + len(self.temu_listings) + 1
                    store = next(s for s in self.temu_stores.get(tenant, []) if s["key"] == entry["store"])
                    existing = {
                        "id": listing_id,
                        "ref": entry["ref"],
                        "client": client,
                        "tenant": tenant,
                        "code": entry["code"],
                        "store": {
                            "key": store["key"],
                            "label": store["label"],
                            "column": store["column"],
                        },
                        "state": state,
                        "held": bool(entry.get("held")),
                        "detailId": entry.get("detail_id"),
                        "title": entry.get("title") or "",
                        "titleDirty": False,
                        "lastError": "",
                        "imported": entry,
                        "actions": {
                            "cancel": False,
                            "hold": state == "in_box",
                            "release": False,
                            "retry": False,
                        },
                    }
                    existing["updatedAt"] = self.temu_tick()
                    self.temu_listings[listing_id] = existing
                    created = True
                else:
                    created = False
                if entry.get("listed"):
                    store = existing["store"]
                    self.temu_add_listed(
                        tenant,
                        entry["code"],
                        {**store, "name": ""},
                        source="deerflow",
                        listingId=existing["id"],
                        detailId=entry.get("detail_id"),
                        listedAt=entry["listed"].get("listed_at"),
                        snapshot={
                            **(entry["listed"].get("snapshot") or {}),
                            "origin": {
                                "kind": "deerflow",
                                **(entry.get("labels") or {}),
                            },
                        },
                        mainImage={"path": "/x"},
                        human={k: v for k, v in (entry["listed"].get("human") or {}).items() if v is not None},
                    )
                results.append(
                    {
                        "ref": entry["ref"],
                        "ok": True,
                        "listingId": existing["id"],
                        "state": existing["state"],
                        "created": created,
                    }
                )
            return httpx.Response(200, json={"results": results})
        if path == "/temu/events":
            after = int(params.get("after") or 0)
            limit = int(params.get("limit") or 500)
            events = [e for e in self.temu_events if e["id"] > after and e.get("client") == client][:limit]
            return httpx.Response(
                200,
                json={"events": events, "last": events[-1]["id"] if events else after},
            )
        match = re.fullmatch(r"/temu/listings/(\d+)(/actions)?", path)
        if match:
            item = self.temu_listings.get(int(match.group(1)))
            if item is None or item["tenant"] != tenant:
                return httpx.Response(404, json={"error": "上架单不存在"})
            if not match.group(2):
                return httpx.Response(200, json={"listing": {**item, "events": []}})
            action = body.get("action")
            allowed = item.get("actions") or {}
            if action in ("hold", "release", "cancel", "retry", "custom") and not allowed.get(action):
                return httpx.Response(409, json={"error": f"现在 {item['state']}，{action} 做不了"})
            if action == "custom" and item["ref"] in self.temu_custom_refuse:
                problems = self.temu_custom_refuse[item["ref"]]
                return httpx.Response(409, json={"error": "改不了", "problems": problems})
            if action == "hold":
                self.temu_listing(
                    item["id"],
                    held=True,
                    actions={**allowed, "hold": False, "release": True},
                )
            elif action == "release":
                self.temu_listing(
                    item["id"],
                    held=False,
                    actions={**allowed, "hold": True, "release": False},
                )
            elif action == "cancel":
                self.temu_listing(item["id"], state="cancelled")
            elif action == "retry":
                self.temu_listing(
                    item["id"],
                    state="titled",
                    lastError="",
                    errorKind=None,
                    actions={**allowed, "retry": False},
                )
            elif action == "custom":
                custom = dict(item.get("custom") or {})
                if body.get("is_custom") is not None:
                    custom["human"] = body["is_custom"]
                if body.get("clear"):
                    custom["human"] = None
                if body.get("prefill") is not None:
                    custom["prefill"] = body["prefill"]
                stuck = item.get("errorKind") in ("custom", "custom_review")
                self.temu_listing(
                    item["id"],
                    custom=custom,
                    **({"state": "titled", "errorKind": None, "lastError": ""} if stuck else {}),
                )
            elif action == "title":
                if "280GSM" not in (body.get("title") or ""):
                    return httpx.Response(
                        409,
                        json={
                            "error": "标题不合规：缺 280GSM",
                            "problems": ["标题不合规：缺 280GSM"],
                        },
                    )
                self.temu_listing(
                    item["id"],
                    title=body["title"],
                    titleSource="human",
                    titleDirty=item["state"] == "in_box",
                )
            else:
                return httpx.Response(400, json={"error": "不认识的动作"})
            return httpx.Response(200, json={"listing": self.temu_listings[item["id"]], "action": action})
        if path == "/temu/listed" and method == "GET":
            since = params.get("changed_since")
            after_id = int(params.get("after_id") or 0)
            limit = int(params.get("limit") or 200)
            rows = sorted(
                (i for (t, _c), i in self.temu_listed.items() if t == tenant),
                key=lambda i: (i["updatedAt"], i["id"]),
            )
            if since:
                rows = [i for i in rows if (i["updatedAt"], i["id"]) > (since, after_id)]
            page = rows[:limit]
            nxt = {"changed_since": page[-1]["updatedAt"], "after_id": page[-1]["id"]} if len(page) == limit else None
            return httpx.Response(200, json={"items": page, "next": nxt})
        match = re.fullmatch(r"/temu/listed/(\d+)/image", path)
        if match:
            item = next(
                (i for i in self.temu_listed.values() if i["id"] == int(match.group(1))),
                None,
            )
            if item is not None and "gone" in str((item.get("mainImage") or {}).get("path") or ""):
                return httpx.Response(404, json={"error": "这一款的主图不在 mooya"})
            return httpx.Response(200, content=make_png(int(match.group(1)), size=(64, 64)))
        match = re.fullmatch(r"/temu/listed/(\d+)/pattern", path)
        if match:
            if self.temu_pattern_missing:
                return httpx.Response(404, json={"error": f"没有 {path}"})
            item = next(
                (i for (t, _c), i in self.temu_listed.items() if t == tenant and i["id"] == int(match.group(1))),
                None,
            )
            if item is None:
                return httpx.Response(404, json={"error": "没有这一款"})
            if item.get("noPattern"):
                return httpx.Response(404, json={"error": "这一款对不上图案管线任务", "reason": "no_pattern"})
            self.temu_pattern_signed += 1
            return httpx.Response(
                200,
                json={
                    "url": f"https://oss.mooya.test/pattern/{item['code']}.png?sig={self.temu_pattern_signed}",
                    "expiresAt": (datetime.now() + timedelta(days=90)).isoformat() + "Z",
                    "filename": f"{item['code']}_图案.png",
                },
            )
        match = re.fullmatch(r"/temu/listed/([^/]+)/(human|title)", path)
        if match:
            item = self.temu_listed.get((tenant, match.group(1)))
            if item is None:
                return httpx.Response(404, json={"error": "底账里没有"})
            if match.group(2) == "human":
                changed = [k for k, v in body["fields"].items() if item["human"].get(k) != v]
                item["human"].update(body["fields"])
                item["humanUpdatedBy"] = body.get("editor")
                item["updatedAt"] = self.temu_tick()
                return httpx.Response(200, json={"changed": changed, "item": item})
            text = body["title"]
            if "280GSM" not in text:
                item["titleSync"] = {
                    "state": "invalid",
                    "text": f"{item['store']['label']}：不合规，用的还是原标题：缺 280GSM",
                }
                item["updatedAt"] = self.temu_tick()
                return httpx.Response(
                    409,
                    json={"state": "invalid", "problems": ["缺 280GSM"], "item": item},
                )
            item["title"] = text
            item["titleSync"] = {
                "state": "waiting_temu",
                "target": "temu",
                "title": text,
                "text": f"{item['store']['label']}：已上架：Temu 接口还没接上，要人在 Temu 后台改",
            }
            item["updatedAt"] = self.temu_tick()
            return httpx.Response(200, json={"state": "waiting_temu", "item": item})
        return httpx.Response(404, json={"error": f"没有 {path}"})

    # 假 mooya 扩图（/outpaint，POD 地毯 2026-12-18）：回一张 2:3 的 PNG + X-Outpaint 读数，同一张图回同一张画布（像 mooya 的缓存）。
    # 每次请求的 {meta, client, size, sha256} 记在 mooya_outpaint_requests；HTTP 失败用 mooya_fail["outpaint"] = 状态码，
    # 等不到（ReadTimeout）用 mooya_outpaint_timeout = True；mooya_outpaint_size 是回图的尺寸（线上 2336x3504，这里缩小）；
    # 传上来的图已经是 2:3 时和 mooya 一样回 400
    mooya_outpaint_timeout = False
    mooya_outpaint_size = (200, 300)

    @property
    def mooya_outpaint_requests(self) -> list[dict[str, Any]]:
        return self.__dict__.setdefault("_outpaint_requests", [])

    def _mooya_outpaint(self, request: httpx.Request, client_name: str) -> httpx.Response:
        """假 mooya 扩图。调用方已持有 self.lock。"""
        meta = json.loads(multipart_part(request, "meta"))
        data = multipart_part(request, "image")
        img = Image.open(io.BytesIO(data))
        digest = hashlib.sha256(data).hexdigest()
        self.mooya_outpaint_requests.append({"meta": meta, "client": client_name, "size": img.size, "sha256": digest})
        if self.mooya_outpaint_timeout:
            raise httpx.ReadTimeout("timed out", request=request)
        failure = self.mooya_fail.get("outpaint")
        if isinstance(failure, tuple):
            # (状态码, 原文)：网关层的错（mooya 没起来时 nginx 回的 HTML），不是端点自己的 JSON
            return httpx.Response(failure[0], text=failure[1])
        if failure:
            return httpx.Response(failure, json={"error": "扩图没成：fake"})
        if abs(img.size[0] / img.size[1] - 2 / 3) < 0.01:
            return httpx.Response(400, json={"error": "图已经是 2:3，不用扩"})
        width, height = self.mooya_outpaint_size
        canvas = make_png(int(digest[:8], 16), size=(width, height))
        fit = meta.get("placement") == "fit"
        head = {
            "historyId": 900 + len(self.mooya_outpaint_requests),
            "sourcePx": list(img.size),
            "boardPx": [width, height],
            "aspect": meta.get("aspect"),
            "rules": meta.get("rules"),
            "placement": {"mode": "fit" if fit else "scale", "scale": 1.0 if fit else meta.get("placement"), "box": [0, 0, width, height]},
            "outpaint": {"model": "gpt-image-2.5-sunburst", "modelRoute": "fake", "px": [width, height], "elapsedSec": 1.0, "cached": False},
            "sha256": hashlib.sha256(canvas).hexdigest(),
        }
        return httpx.Response(
            200,
            content=canvas,
            headers={"Content-Type": "image/png", "X-Outpaint": json.dumps(head, ensure_ascii=True)},
        )

    def _mooya(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/service/v1")
        method = request.method
        with self.lock:
            self.mooya_calls.append((method, path))
            token = (request.headers.get("authorization") or "").removeprefix("Bearer ")
            tokens = {
                self.mooya_token: ("pod-blanket", "platform_internal"),
                **self.mooya_tokens,
            }
            if token not in tokens:
                return httpx.Response(401, json={"error": "服务令牌无效"})
            client_name, tenant = tokens[token]
            if method == "POST" and path == "/outpaint":
                return self._mooya_outpaint(request, client_name)
            if path == "/health":
                return httpx.Response(
                    200,
                    json={
                        "ok": True,
                        "api": "v1",
                        "client": client_name,
                        "tenant": tenant,
                        "presets": [{"name": p} for p in self.mooya_presets],
                    },
                )
            if path == "/codes":
                return self._mooya_codes(request, tenant)
            if path.startswith("/temu/"):
                return self._mooya_temu(request, method, path, client_name, tenant)
            if method == "POST" and path == "/crop-line-fit":
                return self._mooya_fit(request, client_name)
            if method == "POST" and path == "/spec-pack":
                return self._mooya_spec(request, client_name)
            if method == "POST" and path == "/direct-edit":
                return self._mooya_edit(request, client_name)
            if method == "POST" and path == "/pattern-dna/compile":
                meta = json.loads(re.search(rb'name="meta"\r\n\r\n(.*?)\r\n--', request.content, re.S).group(1).decode())
                assert b'name="image"' in request.content
                self.mooya_dna_requests.append(meta)
                gate = self.mooya_dna_gate
        if method == "POST" and path == "/pattern-dna/compile":
            # 不占着锁等：P05 的假模型同时要用这把锁
            return self._mooya_dna(request, meta, gate)
        with self.lock:
            if method == "POST" and path == "/showcase/jobs":
                if self.mooya_fail.get("submit"):
                    return httpx.Response(self.mooya_fail["submit"], json={"error": "fake"})
                meta = json.loads(re.search(rb'name="meta"\r\n\r\n(.*?)\r\n--', request.content, re.S).group(1).decode())
                assert b'name="image"' in request.content
                key = meta.get("idempotency_key") or ""
                if key and key in self.mooya_keys:
                    job = self.mooya_jobs[self.mooya_keys[key]]
                    return httpx.Response(200, json={"job": self._mooya_payload(job), "created": False})
                job_id = 300 + len(self.mooya_jobs) + 1
                job = {
                    "id": job_id,
                    "status": "queued",
                    "meta": meta,
                    "polls": 0,
                    "revs": {},
                    "image_bytes": len(request.content),
                    "no_images": self.mooya_no_images,
                    "tenant": tenant,
                }
                self.mooya_jobs[job_id] = job
                if key:
                    self.mooya_keys[key] = job_id
                return httpx.Response(201, json={"job": self._mooya_payload(job), "created": True})
            match = re.fullmatch(r"/showcase/jobs/(\d+)(/images/([\w-]+)|/cancel|/actions)?", path)
            if not match or int(match.group(1)) not in self.mooya_jobs or self.mooya_jobs[int(match.group(1))].get("tenant", tenant) != tenant:
                return httpx.Response(404, json={"error": "任务不存在"})
            job = self.mooya_jobs[int(match.group(1))]
            if match.group(2) == "/cancel":
                job["status"] = "cancelled"
                return httpx.Response(200, json={"job": self._mooya_payload(job)})
            if match.group(2) == "/actions":
                if not self.mooya_actions_supported:
                    return httpx.Response(404, text="<html>Not Found</html>")
                action = json.loads(request.content).get("action")
                self.mooya_actions.append((job["id"], action))
                if action not in ("regenerate_missing", "resume"):
                    return httpx.Response(400, json={"error": "不认识的动作"})
                # 补完缺图 / 接着跑：之后先查到 running，再查到出完
                job["script"] = ["running", "done"]
                job["polls"] = 0
                job["status"] = "running"
                return httpx.Response(
                    200,
                    json={
                        "job": self._mooya_payload(job),
                        "action": action,
                        "started": True,
                    },
                )
            if match.group(3):
                if self.mooya_fail.get("image"):
                    return httpx.Response(self.mooya_fail["image"], json={"error": "fake"})
                image_id = match.group(3)
                variant = request.url.params.get("variant")
                self.mooya_variants.append((job["id"], image_id, variant))
                if variant not in (None, "export", "raw"):
                    return httpx.Response(400, json={"error": "variant 只能是 export / raw"})
                rev = job["revs"].get(image_id, "r1")
                if image_id.startswith("file-"):
                    if not self.mooya_delivery:
                        return httpx.Response(404, json={"error": f"没有这张图: {image_id}"})
                    seed = job["id"] * 100 + 50
                elif image_id == "pattern":
                    if job["id"] not in self.mooya_pattern_jobs:
                        return httpx.Response(404, json={"error": f"没有这张图: {image_id}"})
                    rev = job["revs"].get("pattern", "p1")
                    seed = job["id"] * 100 + 70 + (3 if rev != "p1" else 0)
                else:
                    seed = job["id"] * 100 + (0 if image_id == "baseline" else int(image_id[-2:]))
                if variant == "export":
                    delivery = self._mooya_delivery(job, self._mooya_payload(job)["images"])
                    if not delivery or image_id not in {f["imageId"] for f in delivery["files"]}:
                        return httpx.Response(400, json={"error": "export 只取交付清单里的图"})
                    if tenant in self.mooya_badge_tenants:
                        seed += 13
                return httpx.Response(
                    200,
                    content=make_png(seed + (7 if rev != "r1" else 0), size=(64, 64)),
                    headers={"content-type": "image/png", "x-image-rev": rev},
                )
            if self.mooya_fail.get("status"):
                return httpx.Response(self.mooya_fail["status"], json={"error": "fake"})
            if job["status"] not in ("cancelled",) and not job.get("frozen"):
                job["polls"] += 1
                script = job.get("script") or self.mooya_script
                job["status"] = script[min(job["polls"], len(script)) - 1]
            return httpx.Response(200, json={"job": self._mooya_payload(job)})

    def _wiki(self, method: str, api: str, request: httpx.Request) -> httpx.Response | None:
        """知识库挪入。调用方已持有 self.lock。"""

        def ok(data: dict[str, Any]) -> httpx.Response:
            return httpx.Response(200, json={"code": 0, "data": data})

        if method == "POST" and api.endswith("/nodes/move_docs_to_wiki"):
            if self.wiki_fail_code:
                return httpx.Response(
                    200,
                    json={
                        "code": self.wiki_fail_code,
                        "msg": "wiki space permission denied",
                    },
                )
            body = json.loads(request.content)
            self._bitable_seq += 1
            seq = self._bitable_seq
            space_id = api.split("/")[4]
            node = f"wik{seq}"
            task_id = f"task{seq}"
            self.wiki_nodes[body["obj_token"]] = node
            self.wiki_tasks[task_id] = {
                "node": node,
                "space_id": space_id,
                "obj": body["obj_token"],
            }
            return ok({"task_id": task_id})
        if method == "GET" and api.startswith("/wiki/v2/tasks/"):
            task_id = api.split("/")[4]
            task = self.wiki_tasks[task_id]
            if self.wiki_processing_left > 0:
                self.wiki_processing_left -= 1
                return ok(
                    {
                        "task": {
                            "task_id": task_id,
                            "move_result": [{"node": {}, "status": 1, "status_msg": "processing"}],
                        }
                    }
                )
            return ok(
                {
                    "task": {
                        "task_id": task_id,
                        "move_result": [
                            {
                                "node": {
                                    "node_token": task["node"],
                                    "obj_token": task["obj"],
                                    "space_id": task["space_id"],
                                    "obj_type": "bitable",
                                },
                                "status": 0,
                                "status_msg": "success",
                            }
                        ],
                    }
                }
            )
        created = re.fullmatch(r"/wiki/v2/spaces/(\w+)/nodes", api)
        if method == "POST" and created:
            body = json.loads(request.content)
            if body.get("obj_type") == "docx":
                node = self._wiki_new_doc(created.group(1), body)
            else:
                node = self._wiki_new_base(created.group(1), body)
            self.wiki_parents[node["node_token"]] = body.get("parent_node_token")
            return ok({"node": node})
        copied = re.fullmatch(r"/wiki/v2/spaces/(\w+)/nodes/(\w+)/copy", api)
        if method == "POST" and copied:
            source = self.wiki_node_objs.get(copied.group(2))
            if not source:
                return httpx.Response(200, json={"code": 131005, "msg": "node not found"})
            body = json.loads(request.content)
            node = self._wiki_copy_base(copied.group(1), source, body)
            self.wiki_parents[node["node_token"]] = body.get("target_parent_token")
            return ok({"node": node})
        deleted = re.fullmatch(r"/wiki/v2/spaces/(\w+)/nodes/(\w+)", api)
        if method == "DELETE" and deleted:
            # 飞书没公开的接口：obj_type 放在请求体里，不带报 99992402
            node = deleted.group(2)
            if self.wiki_delete_fail:
                return httpx.Response(200, json={"code": self.wiki_delete_fail, "msg": "fake failure"})
            if (json.loads(request.content or b"{}") or {}).get("obj_type") is None:
                return httpx.Response(200, json={"code": 99992402, "msg": "obj_type is required"})
            app = self.wiki_node_objs.pop(node, None)
            if app is None:
                return httpx.Response(200, json={"code": 131005, "msg": "node not found"})
            self.wiki_nodes.pop(app, None)
            self.wiki_deleted.append(node)
            for table_id in [t for t, a in self.bitable_table_apps.items() if a == app]:
                self.bitable_tables.pop(table_id, None)
            self.bitable_dashboards.pop(app, None)
            return ok({"task_id": f"del{node}"})
        if method == "GET" and api == "/wiki/v2/spaces/get_node":
            obj = request.url.params.get("token", "")
            node = self.wiki_nodes.get(obj)
            if not node:
                return httpx.Response(200, json={"code": 131005, "msg": "node not found"})
            return ok({"node": {"node_token": node, "obj_token": obj, "obj_type": "bitable"}})
        return None

    def _wiki_node(self, space_id: str, app: str, title: str, obj_type: str = "bitable") -> dict[str, Any]:
        node = f"wikN{self._bitable_seq}"
        self.wiki_nodes[app] = node
        self.wiki_node_objs[node] = app
        self.wiki_titles[node] = title
        self.wiki_types[node] = obj_type
        return {
            "node_token": node,
            "obj_token": app,
            "obj_type": obj_type,
            "space_id": space_id,
            "title": title,
        }

    def _wiki_new_doc(self, space_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """知识库里新建一篇文档（只当目录用，下面挂别的节点）。调用方已持有 self.lock。"""
        self._bitable_seq += 1
        return self._wiki_node(space_id, f"doxcnW{self._bitable_seq}", body.get("title") or "", "docx")

    def _wiki_new_base(self, space_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """知识库里新建一本多维表格：和飞书一样自带一张空的数据表。调用方已持有 self.lock。"""
        self._bitable_seq += 1
        seq = self._bitable_seq
        app = f"bascnW{seq}"
        table_id = f"tbl{seq}"
        self.bitable_tables[table_id] = {
            "name": "数据表",
            "views": [],
            "fields": [{"field_name": "文本", "type": 1}],
        }
        self.bitable_table_apps[table_id] = app
        self.bitable_parents[table_id] = None
        self.bitable_views[table_id] = [{"view_id": f"vew{seq}d", "view_name": "表格", "view_type": "grid"}]
        self.bitable_dashboards[app] = [{"dashboard_id": f"blkDefault{seq}", "name": "Dashboard", "blocks": []}]
        return self._wiki_node(space_id, app, body.get("title") or "")

    def _wiki_copy_base(self, space_id: str, source: str, body: dict[str, Any]) -> dict[str, Any]:
        """整本复制（知识库节点复制）：数据表、文件夹换新 id，列、视图（也换新 id，设置连封面效果都跟着走）照搬，
        记录不复制；高级权限和角色跟着走。调用方已持有 self.lock。"""
        self._bitable_seq += 1
        seq = self._bitable_seq
        app = f"bascnW{seq}"
        folders = {fid: f"bfl{seq}x{n}" for n, (fid, f) in enumerate(self.bitable_folders.items()) if f["app"] == source}
        for fid, new_id in folders.items():
            old = self.bitable_folders[fid]
            self.bitable_folders[new_id] = {
                **old,
                "id": new_id,
                "app": app,
                "parent_id": folders.get(old.get("parent_id")),
            }
        tables = [t for t in self.bitable_tables if self.bitable_table_apps.get(t) == source]
        for n, table_id in enumerate(tables):
            new_table = f"tbl{seq}x{n}"
            self.bitable_tables[new_table] = json.loads(json.dumps(self.bitable_tables[table_id]))
            self.bitable_table_apps[new_table] = app
            self.bitable_parents[new_table] = folders.get(self.bitable_parents.get(table_id))
            copied_views = json.loads(json.dumps(self.bitable_views.get(table_id) or []))
            for k, view in enumerate(copied_views):
                old_view = view["view_id"]
                view["view_id"] = f"vew{seq}x{n}v{k}"
                sort = self.bitable_view_sorts.get((table_id, old_view))
                if sort is not None:
                    self.bitable_view_sorts[(new_table, view["view_id"])] = json.loads(json.dumps(sort))
            self.bitable_views[new_table] = copied_views
        self.bitable_dashboards[app] = [
            {
                **json.loads(json.dumps(b)),
                "dashboard_id": f"blkC{seq}x{n}",
                "parent_id": None,
            }
            for n, b in enumerate(self.bitable_dashboards.get(source, []))
        ]
        self.bitable_advanced[app] = self.bitable_advanced.get(source, False)
        self.bitable_copying[app] = self.copy_pending
        if source in self.bitable_roles:
            self.bitable_roles[app] = json.loads(json.dumps(self.bitable_roles[source]))
        return self._wiki_node(space_id, app, body.get("title") or "")

    def _advanced_api(self, method: str, api: str, request: httpx.Request, seq: int) -> httpx.Response | None:
        """多维表格本身（v1：读 / 改 is_advanced）、高级权限开关和角色（Base v3）。"""

        def ok(data: dict[str, Any]) -> httpx.Response:
            return httpx.Response(200, json={"code": 0, "data": data})

        whole = re.fullmatch(r"/bitable/v1/apps/(\w+)", api)
        if whole and method in ("GET", "PUT"):
            app = whole.group(1)
            if self.bitable_copying.get(app):
                self.bitable_copying[app] -= 1
                return httpx.Response(
                    200,
                    json={
                        "code": 1254036,
                        "msg": "Bitable is copying, please try again later.",
                    },
                )
            if method == "PUT":
                body = json.loads(request.content)
                if "is_advanced" in body:
                    self.bitable_advanced[app] = bool(body["is_advanced"])
            return ok(
                {
                    "app": {
                        "app_token": app,
                        "is_advanced": self.bitable_advanced.get(app, False),
                    }
                }
            )
        switch = re.fullmatch(r"/base/v3/bases/(\w+)/advperm/enable", api)
        if switch and method == "PUT":
            app = switch.group(1)
            on = request.url.params.get("enable") == "true"
            self.bitable_advanced[app] = on
            if on and app not in self.bitable_roles:
                # 和飞书一样：开了高级权限，原来能编辑的人归到一个「编辑者」角色
                tables = [t["name"] for tid, t in self.bitable_tables.items() if self.bitable_table_apps.get(tid) == app]
                self.bitable_roles[app] = [
                    {
                        "role_id": f"rolR{seq}",
                        "role_name": "Reader",
                        "role_type": "reader",
                        "base_rule_map": {"copy": True, "download": True},
                        "table_rule_map": {n: {"perm": "read_only"} for n in tables},
                    },
                    {
                        "role_id": f"rolE{seq}",
                        "role_name": "Editor",
                        "role_type": "editor",
                        "base_rule_map": {"download": True, "copy": True},
                        "dashboard_rule_map": {"Dashboard": {"perm": "read_only"}},
                        "table_rule_map": {n: {"perm": "manage"} for n in tables},
                    },
                ]
            return ok({})
        roles = re.fullmatch(r"/base/v3/bases/(\w+)/roles(?:/(\w+))?", api)
        if roles:
            # 2026-10-29 线上实测：返回的 data 里是一段 JSON 字符串，列表里每个角色也是 JSON 字符串；改角色是增量合并，
            # role_name / role_type / base_rule_map 必带，表权限不是 no_perm 时视图、记录、字段规则都要给，否则 code 1
            app, role_id = roles.groups()
            if not self.bitable_advanced.get(app):
                return httpx.Response(200, json={"code": 800004006, "msg": "advperm not enabled"})
            items = self.bitable_roles.get(app) or []
            if method == "GET" and not role_id:
                summary = [json.dumps({k: r[k] for k in ("role_id", "role_name", "role_type")}) for r in items]
                return ok({"data": json.dumps({"base_roles": summary, "total": len(items)})})
            role = next((r for r in items if r["role_id"] == role_id), None)
            if role is None:
                return httpx.Response(200, json={"code": 800030104, "msg": "not_found"})
            if method == "GET":
                return ok({"data": json.dumps(role, ensure_ascii=False)})
            if method == "PUT":
                body = json.loads(request.content)
                rules = body.get("table_rule_map") or {}
                incomplete = any(r.get("perm") != "no_perm" and not all(r.get(k) for k in ("view_rule", "record_rule", "field_rule")) for r in rules.values())
                if incomplete or not all(body.get(k) for k in ("role_name", "role_type", "base_rule_map")):
                    return httpx.Response(200, json={"code": 1, "msg": ""})
                role["base_rule_map"] = body["base_rule_map"]
                role.setdefault("table_rule_map", {}).update(rules)
                if "dashboard_rule_map" in body:
                    role.setdefault("dashboard_rule_map", {}).update(body["dashboard_rule_map"])
                return ok({})
        return None

    @staticmethod
    def _field_view(index: int, field: dict[str, Any]) -> dict[str, Any]:
        """列字段时返回的一列：和飞书一样，单选的每个选项都带 id（没存 id 的按位置给一个固定的）。"""
        view = {"field_id": f"fld{index}", **field}
        options = (field.get("property") or {}).get("options")
        if options:
            view["property"] = {
                **field["property"],
                "options": [{**o, "id": o.get("id") or f"opt{index}_{j}"} for j, o in enumerate(options)],
            }
        return view

    def _patch_view(self, table_id: str, view_id: str, request: httpx.Request) -> httpx.Response:
        """更新视图：照 2026-10-25 实测的飞书规矩校验筛选——「为空」不能带 value，「是」的 value 是选项 id 列表的 JSON 字符串。"""
        view = next(
            (v for v in self.bitable_views.get(table_id) or [] if v["view_id"] == view_id),
            None,
        )
        if view is None:
            return httpx.Response(200, json={"code": 1254003, "msg": "WrongViewId"})
        body = json.loads(request.content)
        # 和飞书一样（2026-10-26 线上）：画册视图不认 hidden_fields
        if view.get("view_type") == "gallery" and "hidden_fields" in (body.get("property") or {}):
            return httpx.Response(
                200,
                json={
                    "code": 1254019,
                    "msg": "The view type is invalid, please modify it.",
                },
            )
        filter_info = (body.get("property") or {}).get("filter_info")
        for cond in (filter_info or {}).get("conditions") or []:
            value = cond.get("value")
            if cond["operator"] == "isEmpty" and value is not None:
                return httpx.Response(200, json={"code": 1254001, "msg": "WrongRequestBody"})
            if cond["operator"] == "is":
                if not isinstance(value, str):
                    return httpx.Response(200, json={"code": 9499, "msg": "Bad Request"})
                fields = self.bitable_tables[table_id].get("fields") or []
                index = int(str(cond.get("field_id", "")).removeprefix("fld") or -1)
                if 0 <= index < len(fields) and fields[index].get("type") == 7:
                    # 勾选框（2026-11-03 实测）：value 写 "true" / "false"
                    if value not in ("true", "false"):
                        return httpx.Response(200, json={"code": 1254001, "msg": "WrongRequestBody"})
                    continue
                if not isinstance(json.loads(value), list):
                    return httpx.Response(200, json={"code": 1254001, "msg": "WrongRequestBody"})
                # 2026-10-26 实测：一个「是」里放几个选项 id 只认第一个（不报错）；假飞书直接拒，免得程序这样写
                if len(json.loads(value)) != 1:
                    return httpx.Response(200, json={"code": 1254001, "msg": "WrongRequestBody"})
        if body.get("view_name"):
            # 和别的视图重名不行；改成自己现在的名字也当重名（程序不该发这种改名）
            if any(v["view_name"] == body["view_name"] for v in self.bitable_views[table_id]):
                return httpx.Response(200, json={"code": 1254020, "msg": "ViewNameDuplicated"})
            key = (table_id, view["view_name"])
            self.bitable_view_reserved[key] = max(self.bitable_view_reserved.get(key, 0), 1)
            view["view_name"] = body["view_name"]
        if body.get("property"):
            prop = dict(body["property"])
            if prop.get("filter_info") is not None:
                # v1 写了筛选：v3 写的那一份被换掉（两边是同一份设置）
                view.pop("filter_v3", None)
            if "filter_info" in prop:
                if prop["filter_info"] is None:
                    # 和飞书一样（2026-10-30 实测）：filter_info 给 null 不理
                    prop.pop("filter_info")
                elif not prop["filter_info"].get("conditions"):
                    # 空条件 = 去掉筛选（读回来是 null）
                    prop["filter_info"] = None
            view["property"] = {**(view.get("property") or {}), **prop}
        return httpx.Response(200, json={"code": 0, "data": {"view": dict(view)}})

    def _view_sort(self, method: str, api: str, request: httpx.Request) -> httpx.Response | None:
        """Base v3 视图排序：PUT 设、GET 读；排序的列要在表里（按列名）。"""
        match = re.fullmatch(r"/base/v3/bases/\w+/tables/(\w+)/views/(\w+)/sort", api)
        if not match or method not in ("PUT", "GET"):
            return None
        table_id, view_id = match.groups()
        if not any(v["view_id"] == view_id for v in self.bitable_views.get(table_id) or []):
            return httpx.Response(200, json={"code": 1254003, "msg": "WrongViewId"})
        key = (table_id, view_id)
        if method == "PUT" and self.sort_limited > 0:
            self.sort_limited -= 1
            return httpx.Response(
                200,
                json={
                    "code": 800004135,
                    "msg": "the method：OpenAPIUpdateViewSort limited",
                },
            )
        if method == "PUT":
            config = json.loads(request.content)["sort_config"]
            names = {f["field_name"] for f in self.bitable_tables[table_id].get("fields") or []}
            if any(c.get("field") not in names for c in config):
                return httpx.Response(200, json={"code": 1254045, "msg": "FieldNameNotFound"})
            self.bitable_view_sorts[key] = config
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {"sort_config": self.bitable_view_sorts.get(key, [])},
            },
        )

    def _visible(self, table_id: str, view: dict[str, Any]) -> list[str]:
        """视图现在看得见的列（字段 id）：表格视图是没藏起来的列（设过可见列的按设的先后，之后新加的列排在最后），
        画册是设过的卡片字段（没设过是前 4 列，之后新加的列不上卡片）。"""
        ids = [f"fld{i}" for i in range(len(self.bitable_tables[table_id].get("fields") or []))]
        if view.get("view_type") == "gallery":
            if "visible" not in view:
                return ids[:4]
            return [f for f in view["visible"] if f in ids]
        hidden = set((view.get("property") or {}).get("hidden_fields") or [])
        order = [f for f in view.get("visible") or [] if f in ids and f not in hidden]
        return order + [f for f in ids if f not in hidden and f not in order]

    def visible_names(self, table_id: str, view_name: str) -> list[str]:
        """这个视图现在看得见的列名（按先后；画册是卡片上的字段）。"""
        view = next(v for v in self.bitable_views[table_id] if v["view_name"] == view_name)
        fields = self.bitable_tables[table_id]["fields"]
        return [fields[int(f.removeprefix("fld"))]["field_name"] for f in self._visible(table_id, view)]

    def _view_filter(self, method: str, api: str, request: httpx.Request) -> httpx.Response | None:
        """Base v3 视图筛选（2026-11-04 实测）：{"logic": "and" | "or", "conditions": [[列名, 运算, 值]…]}，不支持条件组
        （800010535）；勾选框值是 true / false，文本（含公式列）是字符串，单选是选项名列表。和 v1 的 filter_info 是同一份设置。"""
        match = re.fullmatch(r"/base/v3/bases/\w+/tables/(\w+)/views/(\w+)/filter", api)
        if not match or method not in ("PUT", "GET"):
            return None
        table_id, view_id = match.groups()
        view = next(
            (v for v in self.bitable_views.get(table_id) or [] if v["view_id"] == view_id),
            None,
        )
        if view is None:
            return httpx.Response(200, json={"code": 800030501, "msg": "not_found: not_found"})
        if method == "GET":
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": view.get("filter_v3") or {"logic": "and", "conditions": []},
                },
            )
        body = json.loads(request.content)
        types = {f["field_name"]: f.get("type") for f in self.bitable_tables[table_id].get("fields") or []}
        invalid = httpx.Response(
            200,
            json={
                "code": 800010701,
                "msg": "invalid_request: Request validation failed",
            },
        )
        if body.get("logic") not in ("and", "or") or not isinstance(body.get("conditions"), list):
            return invalid
        # 和飞书一样（2026-11-10 实测）：「不为空」写 [列, "non_empty"] 或 [列, "isNotEmpty"]，读回来都是
        # [列, "non_empty", null]（条件都补成三项）；notEmpty、单选 != "" 报错
        aliases = {"isNotEmpty": "non_empty", "isEmpty": "empty"}
        body["conditions"] = [
            [c[0], aliases.get(c[1], c[1]), *c[2:]] + [None] * (3 - len(c)) if isinstance(c, list) and len(c) >= 2 else c
            for c in body["conditions"]
        ]
        for cond in body["conditions"]:
            if isinstance(cond, dict):
                return httpx.Response(
                    200,
                    json={
                        "code": 800010535,
                        "msg": "invalid_request: Nested filters are not supported for this operation.",
                    },
                )
            if not isinstance(cond, list) or len(cond) < 2 or cond[0] not in types:
                return invalid
            op, value = cond[1], cond[2] if len(cond) > 2 else None
            # 地毯分表（2026-12-18 飞书探针）：文本 / 公式列「包含」写 contains（值是文字），读回来是 intersects
            if op == "contains":
                if types[cond[0]] not in (1, 20) or not isinstance(value, str):
                    return invalid
                cond[1] = "intersects"
                continue
            if op not in ("==", "!=", "non_empty", "empty"):
                return invalid
            kind = types[cond[0]]
            if op in ("==", "!=") and ((kind == 7 and not isinstance(value, bool)) or (kind == 3 and not isinstance(value, list)) or (kind in (1, 20) and not isinstance(value, str))):
                return invalid
        view["filter_v3"] = body
        view.setdefault("property", {})["filter_info"] = None
        return httpx.Response(200, json={"code": 0, "data": body})

    def _formula(self, table_id: str, expression: str, values: dict[str, Any]) -> Any:
        """算程序写的公式（只认 IF / OR / AND、`列="文字"`、勾选框直接当条件，列写成 bitable::$table[表].$field[fldN]）；
        引用的不是这张表就算不出来（空）。`列=TRUE` / `列=TRUE()` 照飞书算：永远不成立（2026-11-10 实测，勾着也不成立）。"""
        fields = self.bitable_tables[table_id].get("fields") or []
        refs = re.findall(r"bitable::\$table\[(\w+)\]\.\$field\[fld(\d+)\]", expression)
        if any(t != table_id for t, _ in refs):
            return None

        def cell(index: str) -> Any:
            i = int(index)
            return values.get(fields[i]["field_name"]) if i < len(fields) else None

        # 地毯分表的「店铺键」（2026-12-18）还用到 CONCATENATE / NOT / ISBLANK
        tokens = re.findall(
            r'bitable::\$table\[\w+\]\.\$field\[fld\d+\]|"[^"]*"|CONCATENATE|ISBLANK|NOT|TRUE\(\)|TRUE|IF|OR|AND|[(),=]',
            expression,
        )
        pos = 0

        def take() -> str:
            nonlocal pos
            pos += 1
            return tokens[pos - 1]

        def primary() -> Any:
            tok = take()
            if tok in ("IF", "OR", "AND", "CONCATENATE", "NOT", "ISBLANK"):
                assert take() == "("
                args = [expr()]
                while tokens[pos] == ",":
                    take()
                    args.append(expr())
                assert take() == ")"
                if tok == "IF":
                    return args[1] if args[0] else args[2]
                if tok == "CONCATENATE":
                    return "".join("" if a in (None, False, True) else str(a) for a in args)
                if tok == "NOT":
                    return not args[0]
                if tok == "ISBLANK":
                    return args[0] in (None, "", [])
                return any(args) if tok == "OR" else all(args)
            if tok in ("TRUE", "TRUE()"):
                return True
            if tok.startswith('"'):
                return tok[1:-1]
            return cell(re.search(r"fld(\d+)", tok).group(1))

        def expr() -> Any:
            left = primary()
            if pos < len(tokens) and tokens[pos] == "=":
                take()
                right = primary()
                return False if right is True else left == right
            return left

        return expr() or None

    def _read_fields(self, table_id: str, record_id: str) -> dict[str, Any]:
        """读记录时给的格子：空的不给；公式列现算，文字结果和飞书一样给成 [{"text": …, "type": "text"}]。"""
        out = {k: v for k, v in self.bitable_records[record_id].items() if v not in (False, None)}
        for f in self.bitable_tables.get(table_id, {}).get("fields") or []:
            if f.get("type") == 20:
                value = self.cell_value(table_id, record_id, f["field_name"])
                if value not in (None, ""):
                    out[f["field_name"]] = [{"text": str(value), "type": "text"}]
        return out

    def _writes_formula(self, table_id: str, rows: list[dict[str, Any]]) -> bool:
        formula = {f["field_name"] for f in self.bitable_tables.get(table_id, {}).get("fields") or [] if f.get("type") == 20}
        return any(formula & set(row) for row in rows)

    @staticmethod
    def _formula_write_error() -> httpx.Response:
        # 公式列只能读：假飞书直接拒（真飞书写进去也不算数）
        return httpx.Response(200, json={"code": 1254065, "msg": "FormulaFieldReadOnly"})

    def cell_value(self, table_id: str, record_id: str, name: str) -> Any:
        """这一行这一列现在的值（公式列现算）。"""
        field = next(
            (f for f in self.bitable_tables[table_id].get("fields") or [] if f["field_name"] == name),
            None,
        )
        values = self.bitable_records.get(record_id) or {}
        if field and field.get("type") == 20:
            return self._formula(
                table_id,
                (field.get("property") or {}).get("formula_expression") or "",
                values,
            )
        return values.get(name)

    def view_records(self, table_id: str, view_name: str) -> list[str]:
        """这个视图现在筛得出来的行（按 v3 筛选，或 v1 的 filter_info；没有筛选是全部）。"""
        view = next(v for v in self.bitable_views[table_id] if v["view_name"] == view_name)
        fields = self.bitable_tables[table_id].get("fields") or []
        options = {f"fld{i}": {o.get("id") or f"opt{i}_{j}": o["name"] for j, o in enumerate((f.get("property") or {}).get("options") or [])} for i, f in enumerate(fields)}
        records = [r for r, t in self.bitable_record_tables.items() if t == table_id and r in self.bitable_records]

        def v3(record: str, cond: list[Any]) -> bool:
            value = self.cell_value(table_id, record, cond[0])
            want = cond[2] if len(cond) > 2 else None
            if cond[1] == "non_empty":
                return value not in (None, "", [], False)
            if cond[1] == "empty":
                return value in (None, "", [], False)
            if cond[1] in ("contains", "intersects"):
                return isinstance(value, str) and str(want) in value
            hit = value in want if isinstance(want, list) else (value is True if want is True else value == want)
            return hit if cond[1] == "==" else not hit

        def v1(record: str, cond: dict[str, Any]) -> bool:
            name = fields[int(cond["field_id"].removeprefix("fld"))]["field_name"]
            value = self.cell_value(table_id, record, name)
            if cond["operator"] == "isEmpty":
                return value in (None, "", [])
            want = json.loads(cond["value"])
            if want is True or want == [True]:
                return value is True
            return value in [options[cond["field_id"]].get(w) for w in want]

        if view.get("filter_v3"):
            spec = view["filter_v3"]
            join = all if spec["logic"] == "and" else any
            return [r for r in records if join(v3(r, c) for c in spec["conditions"])] if spec["conditions"] else records
        info = (view.get("property") or {}).get("filter_info")
        if not info or not info.get("conditions"):
            return records
        join = all if info["conjunction"] == "and" else any
        return [r for r in records if join(v1(r, c) for c in info["conditions"])]

    def _view_layout(self, method: str, api: str, request: httpx.Request) -> httpx.Response | None:
        """Base v3 可见列与画册卡片（2026-10-27 实测）：可见列 GET / PUT 给的都是列名（不是字段 id），PUT 整份覆盖
        （认列名也认字段 id，主键列总在第一个，没列出的藏起来；表格视图里和 v1 的 hidden_fields 是同一份设置）；
        卡片封面只有画册 / 看板有、必须是附件列，给的是字段 id，没设过是第一个附件列。"""
        match = re.fullmatch(r"/base/v3/bases/\w+/tables/(\w+)/views/(\w+)/(visible_fields|card)", api)
        if not match or method not in ("PUT", "GET"):
            return None
        table_id, view_id, what = match.groups()
        view = next(
            (v for v in self.bitable_views.get(table_id) or [] if v["view_id"] == view_id),
            None,
        )
        if view is None:
            return httpx.Response(200, json={"code": 1254003, "msg": "WrongViewId"})
        fields = [self._field_view(i, f) for i, f in enumerate(self.bitable_tables[table_id].get("fields") or [])]
        invalid = httpx.Response(200, json={"code": 800010521, "msg": "invalid_request: invalid_request"})
        if what == "card":
            if view.get("view_type") not in ("gallery", "kanban"):
                return invalid
            if method == "PUT":
                cover = json.loads(request.content)["cover_field"]
                found = next(
                    (f for f in fields if cover in (f["field_id"], f["field_name"])),
                    None,
                )
                if found is None or found["type"] != 17:
                    return invalid
                view["cover"] = found["field_id"]
            first = next((f["field_id"] for f in fields if f["type"] == 17), None)
            return httpx.Response(
                200,
                json={"code": 0, "data": {"cover_field": view.get("cover", first)}},
            )
        if method == "PUT":
            if self.visible_limited > 0:
                self.visible_limited -= 1
                return httpx.Response(
                    200,
                    json={
                        "code": 800004135,
                        "msg": "the method：OpenAPISetVisibleFields limited",
                    },
                )
            ids = [f["field_id"] for f in fields]
            by_name = {f["field_name"]: f["field_id"] for f in fields}
            wanted: list[str] = []
            for item in json.loads(request.content)["visible_fields"]:
                field_id = item if item in ids else by_name.get(item)
                if field_id is None:
                    return httpx.Response(200, json={"code": 800030201, "msg": "not_found: not_found"})
                if field_id not in wanted:
                    wanted.append(field_id)
            view["visible"] = [ids[0], *(f for f in wanted if f != ids[0])]
            if view.get("view_type") != "gallery":
                view.setdefault("property", {})["hidden_fields"] = [f for f in ids if f not in view["visible"]]
        names = {f["field_id"]: f["field_name"] for f in fields}
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": [names[f] for f in self._visible(table_id, view)],
            },
        )

    _BLOCK_TYPES = frozenset(
        {
            "column",
            "bar",
            "line",
            "pie",
            "ring",
            "area",
            "combo",
            "scatter",
            "funnel",
            "wordCloud",
            "radar",
            "ranking",
            "statistics",
            "nps",
            "text",
        }
    )
    _OPS = {
        1: {"is", "isNot", "contains", "doesNotContain"},
        2: {"is", "isNot", "isGreater", "isGreaterEqual", "isLess", "isLessEqual"},
        3: {"is", "isNot"},
        5: {"is", "isGreater", "isLess"},
        7: {"is"},
    }

    def _block_problem(self, app: str, body: dict[str, Any]) -> str | None:
        """建仪表盘组件的请求哪里不合飞书的规矩（lark-base-dashboard-block-config.md）；合规返回 None。"""
        kind, name = body.get("type"), body.get("name")
        if not name or kind not in self._BLOCK_TYPES:
            return "name / type"
        pos = body.get("position")
        if pos is not None:
            if set(pos) != {"x", "y", "w", "h"} or not all(isinstance(v, int) for v in pos.values()):
                return "position 要 x / y / w / h 四个整数"
            if pos["x"] < 0 or pos["y"] < 0 or not 1 <= pos["w"] <= 12 or pos["x"] + pos["w"] > 12 or pos["h"] < 1:
                return "position 超出 12 列栅格"
        cfg = body.get("data_config") or {}
        if kind == "text":
            return None if cfg.get("text") and set(cfg) == {"text"} else "text 只要 text"
        table = next(
            (t for tid, t in self.bitable_tables.items() if self.bitable_table_apps.get(tid) == app and t.get("name") == cfg.get("table_name")),
            None,
        )
        if table is None:
            return "table_name 不是这本表格里的表名"
        fields = {f["field_name"]: f for f in table.get("fields") or []}
        if bool(cfg.get("series")) == bool(cfg.get("count_all")):
            return "series 与 count_all 二选一"
        for item in cfg.get("series") or []:
            field = fields.get(item.get("field_name"))
            if field is None or field.get("type") != 2 or item.get("rollup") not in ("SUM", "MAX", "MIN", "AVERAGE"):
                return "series 要数字列和 SUM / MAX / MIN / AVERAGE"
        group_by = cfg.get("group_by") or []
        if len(group_by) > 2:
            return "group_by 最多 2 个"
        for item in group_by:
            if item.get("field_name") not in fields or item.get("mode", "integrated") not in ("integrated", "enumerated"):
                return "group_by 列不对"
            sort = item.get("sort")
            if sort and (sort.get("type") not in ("group", "value", "view") or sort.get("order") not in ("asc", "desc")):
                return "group_by.sort 不对"
        if "number_format" in cfg and kind != "statistics":
            return "number_format 只有指标卡能用"
        fmt = cfg.get("number_format")
        if fmt is not None and (
            fmt.get("formatName", "digital")
            not in (
                "digital",
                "digital_without_separator",
                "percentage_rounded",
                "cyn_rounded",
                "dollar_rounded",
            )
            or not isinstance(fmt.get("precision", 0), int)
            or not 0 <= fmt.get("precision", 0) <= 9
        ):
            return "number_format 的 formatName / precision 不对"
        flt = cfg.get("filter")
        if flt:
            if flt.get("conjunction") not in ("and", "or"):
                return "filter.conjunction"
            for cond in flt.get("conditions") or []:
                field = fields.get(cond.get("field_name"))
                if field is None:
                    return "filter 列不在表里"
                op, value, kind_of = (
                    cond.get("operator"),
                    cond.get("value"),
                    field.get("type"),
                )
                if op in ("isEmpty", "isNotEmpty"):
                    if "value" in cond:
                        return "为空 / 不为空不带 value"
                    continue
                if op not in self._OPS.get(kind_of, set()):
                    return f"{field['field_name']} 不能用 {op}"
                if kind_of == 5 and not (isinstance(value, list) and len(value) == 2 and value[0] == "ExactDate" and isinstance(value[1], int)):
                    return '日期筛选要 ["ExactDate", 毫秒]'
                if kind_of == 3 and value not in {o["name"] for o in (field.get("property") or {}).get("options") or []}:
                    return "单选筛选要写选项名"
        return None

    def _dashboards(self, method: str, api: str, request: httpx.Request, seq: int) -> httpx.Response | None:
        """仪表盘：v1 列出（bitable:app 就能读）；Base v3 建 / 删仪表盘、列 / 建组件（照官方 data_config 规则校验）。"""

        def ok(data: dict[str, Any]) -> httpx.Response:
            return httpx.Response(200, json={"code": 0, "data": data})

        listed = re.fullmatch(r"/bitable/v1/apps/(\w+)/dashboards", api)
        if listed and method == "GET":
            items = [{"block_id": d["dashboard_id"], "name": d["name"], "share_config": None} for d in self.bitable_dashboards.get(listed.group(1), [])]
            return ok({"dashboards": items, "has_more": False, "total": len(items)})
        match = re.fullmatch(r"/base/v3/bases/(\w+)/dashboards(?:/(\w+))?(?:/(blocks))?", api)
        if not match:
            return None
        if self.dashboard_denied:
            return httpx.Response(
                200,
                json={
                    "code": 99991672,
                    "msg": "Access denied. One of the following scopes is required: [base:dashboard:create]",
                },
            )
        app, dashboard_id, blocks = match.groups()
        boards = self.bitable_dashboards.setdefault(app, [])
        if method == "GET" and not dashboard_id:
            items = [{"dashboard_id": b["dashboard_id"], "name": b["name"]} for b in boards]
            return ok({"items": items, "has_more": False, "total": len(items)})
        if method == "POST" and not dashboard_id:
            body = json.loads(request.content)
            board = {"dashboard_id": f"blkD{seq}", "name": body["name"], "blocks": []}
            boards.append(board)
            return ok({"dashboard_id": board["dashboard_id"], "name": board["name"]})
        board = next((b for b in boards if b["dashboard_id"] == dashboard_id), None)
        if board is None:
            return httpx.Response(200, json={"code": 800030104, "msg": "not_found: not_found"})
        if method == "DELETE" and not blocks:
            if self.dashboard_fail_deletes.get(app, 0) > 0:
                self.dashboard_fail_deletes[app] -= 1
                return httpx.Response(200, json={"code": 1254000, "msg": "fake failure"})
            boards.remove(board)
            return ok({})
        if method == "GET" and not blocks:
            return ok(
                {
                    "dashboard_id": board["dashboard_id"],
                    "name": board["name"],
                    "blocks": [
                        {
                            "block_id": b["block_id"],
                            "block_name": b["name"],
                            "block_type": b["type"],
                        }
                        for b in board["blocks"]
                    ],
                }
            )
        if method == "GET" and blocks:
            return ok({"items": board["blocks"], "has_more": False})
        if method == "POST" and blocks:
            if self.dashboard_fail_blocks > 0:
                self.dashboard_fail_blocks -= 1
                return httpx.Response(200, json={"code": 1254000, "msg": "fake failure"})
            body = json.loads(request.content)
            problem = self._block_problem(app, body)
            if problem:
                return httpx.Response(200, json={"code": 800010521, "msg": f"invalid_request: {problem}"})
            block = {"block_id": f"cht{seq}", **body}
            board["blocks"].append(block)
            return ok(
                {
                    "block_id": block["block_id"],
                    "name": body["name"],
                    "type": body["type"],
                }
            )
        return None

    def _blocks(
        self, method: str, api: str, request: httpx.Request, seq: int
    ) -> httpx.Response | None:
        """Base v3 块接口：列根目录 / 文件夹里的块、建文件夹、把数据表挪进挪出文件夹。"""
        match = re.fullmatch(r"/base/v3/bases/(\w+)/blocks(?:/(\w+))?(?:/(\w+))?", api)
        if not match or method != "POST":
            return None
        app, block_id, action = match.groups()
        body = json.loads(request.content or b"{}")

        def ok(data: dict[str, Any]) -> httpx.Response:
            return httpx.Response(200, json={"code": 0, "data": data})

        if block_id == "list" and action is None:
            parent = body.get("parent_id")
            # 每个块带着它在哪个文件夹里；没传 parent_id 时列出全部块，文件夹里的也在（2026-11-23 线上实测：
            # 数据表、仪表盘、文件夹、自动化流程都列）
            items = (
                [
                    {
                        "id": f["id"],
                        "name": f["name"],
                        "parent_id": f.get("parent_id"),
                        "type": "folder",
                    }
                    for f in self.bitable_folders.values()
                    if f["app"] == app
                    and (parent is None or f.get("parent_id") == parent)
                ]
                + [
                    {
                        "id": t,
                        "name": self.bitable_tables[t].get("name"),
                        "parent_id": self.bitable_parents.get(t),
                        "type": "table",
                    }
                    for t, owner in self.bitable_table_apps.items()
                    if owner == app
                    and t in self.bitable_tables
                    and (parent is None or self.bitable_parents.get(t) == parent)
                ]
                + [
                    {
                        "id": d["dashboard_id"],
                        "name": d["name"],
                        "parent_id": d.get("parent_id"),
                        "type": "dashboard",
                    }
                    for d in self.bitable_dashboards.get(app, [])
                    if parent is None or d.get("parent_id") == parent
                ]
            )
            return ok({"blocks": items, "total": len(items)})
        if block_id is None:
            if body.get("type") != "folder":
                return httpx.Response(
                    200, json={"code": 1254001, "msg": "WrongRequestBody"}
                )
            parent = body.get("parent_id")
            if parent is not None and (
                parent not in self.bitable_folders
                or self.bitable_folders[parent]["app"] != app
            ):
                return httpx.Response(200, json={"code": 1254004, "msg": "NotFound"})
            # 2026-11-05 线上：文件夹只能套两层（在子文件夹里再建文件夹报 800010107）
            if parent is not None and self.bitable_folders[parent].get("parent_id") is not None:
                return httpx.Response(
                    200, json={"code": 800010107, "msg": "invalid_request: invalid_request"}
                )
            # 2026-11-05 线上：同一本表格里文件夹不能重名（不同父文件夹也不行）
            if any(
                f["app"] == app and f["name"] == body["name"]
                for f in self.bitable_folders.values()
            ):
                return httpx.Response(
                    200, json={"code": 800010106, "msg": "validation_error: validation_error"}
                )
            folder = {
                "id": f"bfl{seq}",
                "name": body["name"],
                "app": app,
                "parent_id": parent,
            }
            self.bitable_folders[folder["id"]] = folder
            return ok(
                {
                    **{k: folder[k] for k in ("id", "name")},
                    "parent_id": parent,
                    "type": "folder",
                }
            )
        if action == "move":
            parent = body.get("parent_id")
            board = next(
                (b for b in self.bitable_dashboards.get(app, []) if b["dashboard_id"] == block_id),
                None,
            )
            if parent is not None and parent not in self.bitable_folders:
                return httpx.Response(200, json={"code": 1254004, "msg": "NotFound"})
            if board is not None:
                # 2026-11-04 线上实测：仪表盘也能挪进文件夹，返回 {id, name, parent_id, type: dashboard}
                board["parent_id"] = parent
                return ok({"id": block_id, "name": board["name"], "parent_id": parent, "type": "dashboard"})
            if block_id not in self.bitable_tables:
                return httpx.Response(200, json={"code": 1254004, "msg": "NotFound"})
            self.bitable_parents[block_id] = parent
            return ok({})
        return None

    def block_count(self, app: str) -> int:
        """这本表格占上限的块：数据表 + 仪表盘（文件夹不算）。"""
        tables = sum(
            1
            for t, owner in self.bitable_table_apps.items()
            if owner == app and t in self.bitable_tables
        )
        return tables + len(self.bitable_dashboards.get(app, []))

    def _table_copy(self, method: str, api: str, request: httpx.Request, seq: int) -> httpx.Response | None:
        """Base v3 复制数据表（2026-10-28 线上实测）：只复制结构时同步返回 success；列和视图（id 都不变，筛选、排序、
        可见列、封面，连只能在界面里设的封面效果，这里记作视图上的 cover_fit）都跟着复制，记录不复制；新表落在源表
        所在的文件夹里。同名报 800010102，源表不在报 800030104。新表上的 copied_from 记着从哪张复制的。"""
        match = re.fullmatch(r"/base/v3/bases/(\w+)/tables/(\w+)/copy", api)
        if not match or method != "POST":
            return None
        app, source = match.groups()
        if source not in self.bitable_tables or self.bitable_table_apps.get(source) != app:
            return httpx.Response(200, json={"code": 800030104, "msg": "not_found: not_found"})
        limit = self.bitable_block_limit.get(app)
        if limit is not None and self.block_count(app) >= limit:
            return httpx.Response(
                200,
                json={
                    "code": 800080105,
                    "msg": "unsafe_operation_blocked: The base has reached a block count limit.",
                },
            )
        body = json.loads(request.content)
        name = body.get("name")
        taken = any(t.get("name") == name for tid, t in self.bitable_tables.items() if self.bitable_table_apps.get(tid) == app)
        if body.get("range") != "schema" or taken:
            return httpx.Response(
                200,
                json={"code": 800010102, "msg": "validation_error: validation_error"},
            )
        table_id = f"tbl{seq}"
        self.bitable_tables[table_id] = {
            **json.loads(json.dumps(self.bitable_tables[source])),
            "name": name,
            "copied_from": source,
        }
        self.bitable_table_apps[table_id] = app
        self.bitable_parents[table_id] = self.bitable_parents.get(source)
        self.bitable_views[table_id] = json.loads(json.dumps(self.bitable_views.get(source) or []))
        for (owner, view_id), config in list(self.bitable_view_sorts.items()):
            if owner == source:
                self.bitable_view_sorts[(table_id, view_id)] = json.loads(json.dumps(config))
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {"state": "success", "table": {"id": table_id, "name": name}},
            },
        )

    def _bitable(self, request: httpx.Request, api: str) -> httpx.Response | None:
        method = request.method

        def ok(data: dict[str, Any]) -> httpx.Response:
            return httpx.Response(200, json={"code": 0, "data": data})

        with self.lock:
            self.bitable_calls.append((method, api))
            moved = self._wiki(method, api, request)
            if moved is not None:
                return moved
            if any(m == method and part in api for m, part in self.bitable_fail):
                return httpx.Response(200, json={"code": 1254000, "msg": "fake failure"})
            self._bitable_seq += 1
            seq = self._bitable_seq
            if method == "POST" and api == "/bitable/v1/apps":
                app = {
                    "app_token": f"bascn{seq}",
                    "name": json.loads(request.content)["name"],
                    "url": f"https://example.feishu.cn/base/bascn{seq}",
                    "default_table_id": f"tblDefault{seq}",
                }
                self.bitable_apps.append(app)
                return ok({"app": app})
            if method == "POST" and api == "/drive/v1/medias/upload_all":
                form = {k.decode(): v.decode() for k, v in re.findall(rb'name="(\w+)"\r\n\r\n([^\r]*)\r\n', request.content)}
                token = f"file{seq}"
                self.bitable_files[token] = form
                return ok({"file_token": token})
            if method == "POST" and re.fullmatch(r"/drive/v1/files/\w+/subscribe", api):
                # 订阅云文档事件：subscribe_error 设成 (code, msg) 时返回业务错误
                if self.subscribe_error:
                    code, msg = self.subscribe_error
                    return httpx.Response(200, json={"code": code, "msg": msg})
                self.bitable_subscriptions.append((api.split("/")[4], request.url.params.get("file_type")))
                return ok({})
            if method == "POST" and re.fullmatch(r"/drive/v1/permissions/\w+/members", api):
                body = json.loads(request.content)
                if self.member_exists and body.get("member_id") == self.member_exists:
                    return httpx.Response(200, json={"code": 1063003, "msg": "member already exists"})
                self.bitable_members.append({**body, **dict(request.url.params)})
                return ok({"member": body})
            dashboards = self._dashboards(method, api, request, seq)
            if dashboards is not None:
                return dashboards
            blocks = self._blocks(method, api, request, seq)
            if blocks is not None:
                return blocks
            advanced = self._advanced_api(method, api, request, seq)
            if advanced is not None:
                return advanced
            copied = self._table_copy(method, api, request, seq)
            if copied is not None:
                return copied
            sort = self._view_sort(method, api, request)
            if sort is not None:
                return sort
            layout = self._view_layout(method, api, request)
            if layout is not None:
                return layout
            filtered = self._view_filter(method, api, request)
            if filtered is not None:
                return filtered
            # /bitable/v1/apps/<app>/tables[/<table>[/views | /records[/<record>]]]
            parts = api.split("/")
            if len(parts) >= 6 and parts[1:4] == ["bitable", "v1", "apps"]:
                table_id = parts[6] if len(parts) > 6 else None
                rest = parts[7:]
                if method == "GET" and len(parts) == 6:
                    items = [{"table_id": t, "name": table.get("name")} for t, table in self.bitable_tables.items() if self.bitable_table_apps.get(t) == parts[4]]
                    return ok({"items": items, "has_more": False, "total": len(items)})
                if method == "POST" and len(parts) == 6:
                    table = json.loads(request.content)["table"]
                    table_id = f"tbl{seq}"
                    self.bitable_tables[table_id] = {**table, "views": []}
                    self.bitable_table_apps[table_id] = parts[4]
                    self.bitable_parents[table_id] = None
                    # 和飞书一样：建表时带一个默认表格视图
                    self.bitable_views[table_id] = [
                        {
                            "view_id": f"vew{seq}d",
                            "view_name": table.get("default_view_name") or "表格",
                            "view_type": "grid",
                        }
                    ]
                    return ok({"table_id": table_id})
                if method == "DELETE" and not rest:
                    self.bitable_tables.pop(table_id, None)
                    return ok({"deleted": True, "table_id": table_id})
                if method == "PATCH" and not rest and table_id:
                    name = json.loads(request.content)["name"]
                    self.bitable_tables[table_id]["name"] = name
                    return ok({"name": name})
                if method == "POST" and rest == ["views"]:
                    body = json.loads(request.content)
                    key = (table_id, body.get("view_name"))
                    if self.bitable_view_reserved.get(key) or any(v["view_name"] == body.get("view_name") for v in self.bitable_views.get(table_id) or []):
                        if self.bitable_view_reserved.get(key):
                            self.bitable_view_reserved[key] -= 1
                        return httpx.Response(200, json={"code": 1254020, "msg": "ViewNameDuplicated"})
                    self.bitable_tables[table_id]["views"].append(body)
                    view = {"view_id": f"vew{seq}", **body}
                    self.bitable_views.setdefault(table_id, []).append(view)
                    return ok({"view": view})
                if method == "GET" and rest == ["views"]:
                    return ok(
                        {
                            "items": [dict(v) for v in self.bitable_views.get(table_id) or []],
                            "has_more": False,
                            "page_token": None,
                        }
                    )
                if method == "PATCH" and rest[:1] == ["views"] and len(rest) == 2:
                    return self._patch_view(table_id, rest[1], request)
                if method == "DELETE" and rest[:1] == ["views"] and len(rest) == 2:
                    before = self.bitable_views.get(table_id) or []
                    left = [v for v in before if v["view_id"] != rest[1]]
                    if len(left) == len(before):
                        return httpx.Response(200, json={"code": 1254003, "msg": "WrongViewId"})
                    self.bitable_views[table_id] = left
                    return ok({"view_id": rest[1]})
                if method == "GET" and rest[:1] == ["views"] and len(rest) == 2:
                    view = next(
                        (v for v in self.bitable_views.get(table_id) or [] if v["view_id"] == rest[1]),
                        None,
                    )
                    if view is None:
                        return httpx.Response(200, json={"code": 1254003, "msg": "WrongViewId"})
                    return ok({"view": dict(view)})
                if rest == ["fields"]:
                    table = self.bitable_tables[table_id]
                    if method == "POST":
                        table.setdefault("fields", []).append(json.loads(request.content))
                        return ok({"field": {"field_id": f"fld{seq}"}})
                    return ok(
                        {
                            "items": [self._field_view(i, f) for i, f in enumerate(table.get("fields") or [])],
                            "has_more": False,
                            "page_token": None,
                        }
                    )
                if method == "DELETE" and rest[:1] == ["fields"] and len(rest) == 2:
                    # 删字段：这一列和各行里这一列的值一起没了（字段 id 按位置给，后面的列 id 会前移）
                    fields = self.bitable_tables[table_id]["fields"]
                    index = int(rest[1].removeprefix("fld"))
                    if index >= len(fields):
                        return httpx.Response(200, json={"code": 1254045, "msg": "FieldNameNotFound"})
                    name = fields.pop(index)["field_name"]
                    for r, t in self.bitable_record_tables.items():
                        if t == table_id and r in self.bitable_records:
                            self.bitable_records[r].pop(name, None)
                    return ok({"field_id": rest[1], "deleted": True})
                if method == "PUT" and rest[:1] == ["fields"] and len(rest) == 2:
                    # 更新字段是全量覆盖；改了名，已有记录里的键跟着改
                    fields = self.bitable_tables[table_id]["fields"]
                    index = int(rest[1].removeprefix("fld"))
                    body = json.loads(request.content)
                    if body == fields[index]:
                        # 和飞书一样：内容一点没变时报 DataNotChange
                        return httpx.Response(200, json={"code": 1254606, "msg": "DataNotChange"})
                    old, new = fields[index]["field_name"], body["field_name"]
                    # 单选：带着原选项 id 改了名字的，格子里的值跟着变（飞书格子里存的是选项 id）
                    before = {o.get("id") or f"opt{index}_{j}": o["name"] for j, o in enumerate((fields[index].get("property") or {}).get("options") or [])}
                    option_renames = {before[o["id"]]: o["name"] for o in (body.get("property") or {}).get("options") or [] if o.get("id") in before and before[o["id"]] != o["name"]}
                    fields[index] = body
                    if old != new:
                        for r, t in self.bitable_record_tables.items():
                            if t == table_id and old in self.bitable_records.get(r, {}):
                                self.bitable_records[r][new] = self.bitable_records[r].pop(old)
                    if option_renames:
                        for r, t in self.bitable_record_tables.items():
                            value = self.bitable_records.get(r, {}).get(new)
                            if t == table_id and value in option_renames:
                                self.bitable_records[r][new] = option_renames[value]
                    return ok({"field": {"field_id": rest[1], **body}})
                if rest[:1] == ["records"]:
                    if method == "POST" and len(rest) == 1:
                        fields = json.loads(request.content)["fields"]
                        if self._writes_formula(table_id, [fields]):
                            return self._formula_write_error()
                        if self.bitable_reject_person and "选中人" in fields:
                            return httpx.Response(200, json={"code": 1254066, "msg": "UserFieldConvFail"})
                        record_id = f"rec{seq}"
                        self.bitable_records[record_id] = fields
                        self.bitable_record_tables[record_id] = table_id
                        return ok({"record": {"record_id": record_id}})
                    if method == "GET" and len(rest) == 1:
                        # 列记录：按插入顺序分页，page_token 是下一页的起点
                        ids = [r for r in self.bitable_records if self.bitable_record_tables.get(r) == table_id]
                        size = int(request.url.params.get("page_size", 500))
                        start = int(request.url.params.get("page_token") or 0)
                        page = ids[start : start + size]
                        more = start + size < len(ids)
                        automatic = request.url.params.get("automatic_fields") in (
                            "true",
                            "True",
                            "1",
                        )
                        return ok(
                            {
                                "items": [
                                    {
                                        "record_id": r,
                                        "fields": self._read_fields(table_id, r),
                                        **(
                                            {
                                                "last_modified_by": {"id": self.bitable_modifiers[r]},
                                                "last_modified_time": self.bitable_modified_at.get(r, 1761800000000),
                                            }
                                            if automatic and r in self.bitable_modifiers
                                            else {}
                                        ),
                                    }
                                    for r in page
                                ],
                                "has_more": more,
                                "page_token": str(start + size) if more else None,
                                "total": len(ids),
                            }
                        )
                    if method == "POST" and rest == ["records", "batch_update"]:
                        if self._writes_formula(
                            table_id,
                            [i["fields"] for i in json.loads(request.content)["records"]],
                        ):
                            return self._formula_write_error()
                        for item in json.loads(request.content)["records"]:
                            self.bitable_records[item["record_id"]].update(item["fields"])
                        return ok({"records": []})
                    if method == "POST" and rest == ["records", "batch_create"]:
                        if self._writes_formula(
                            table_id,
                            [i["fields"] for i in json.loads(request.content)["records"]],
                        ):
                            return self._formula_write_error()
                        token = request.url.params.get("client_token")
                        if token and token in self.bitable_batch_tokens:
                            return ok({"records": self.bitable_batch_tokens[token]})
                        # 按传进来的顺序追加在表的末尾
                        created = []
                        for item in json.loads(request.content)["records"]:
                            self._bitable_seq += 1
                            record_id = f"rec{self._bitable_seq}"
                            self.bitable_records[record_id] = dict(item["fields"])
                            self.bitable_record_tables[record_id] = table_id
                            created.append({"record_id": record_id, "fields": item["fields"]})
                        if token:
                            self.bitable_batch_tokens[token] = created
                        if self.bitable_batch_lost > 0:
                            self.bitable_batch_lost -= 1
                            return httpx.Response(
                                200, json={"code": 1255002, "msg": "RpcError"}
                            )
                        return ok({"records": created})
                    if method == "POST" and rest == ["records", "batch_delete"]:
                        # 和飞书一样：有一条不存在整批失败
                        ids = json.loads(request.content)["records"]
                        if any(r not in self.bitable_records for r in ids):
                            return httpx.Response(200, json={"code": 1254043, "msg": "RecordIdNotFound"})
                        for record_id in ids:
                            self.bitable_records.pop(record_id, None)
                        return ok({"records": [{"deleted": True, "record_id": r} for r in ids]})
                    if method == "POST" and rest == ["records", "batch_get"]:
                        body = json.loads(request.content)
                        found = [r for r in body["record_ids"] if r in self.bitable_records]
                        return ok(
                            {
                                "records": [
                                    {
                                        "record_id": r,
                                        "fields": self._read_fields(table_id, r),
                                        **({"last_modified_by": {"id": self.bitable_modifiers[r]}} if body.get("automatic_fields") and r in self.bitable_modifiers else {}),
                                        **({"shared_url": f"https://example.feishu.cn/record/share-{r}"} if body.get("with_shared_url") else {}),
                                    }
                                    for r in found
                                ],
                                "absent_record_ids": [r for r in body["record_ids"] if r not in found],
                            }
                        )
                    if method == "PUT" and len(rest) == 2:
                        body_fields = json.loads(request.content)["fields"]
                        if self._writes_formula(table_id, [body_fields]):
                            return self._formula_write_error()
                        self.bitable_records[rest[1]].update(body_fields)
                        return ok({"record": {"record_id": rest[1]}})
                    if method == "DELETE" and len(rest) == 2:
                        self.bitable_records.pop(rest[1], None)
                        return ok({"deleted": True, "record_id": rest[1]})
        return None

    def _oss(self, request: httpx.Request) -> httpx.Response:
        key = unquote(request.url.path.lstrip("/"))
        method = request.method
        with self.lock:
            self.oss_requests.append((method, key, dict(request.headers)))
            if method == "PUT":
                if self.oss_fail_puts > 0:
                    self.oss_fail_puts -= 1
                    return httpx.Response(503, text="<Error><Code>ServiceUnavailable</Code></Error>")
                if request.headers.get("x-oss-forbid-overwrite") == "true" and key in self.oss_objects:
                    return httpx.Response(409, text="<Error><Code>FileAlreadyExists</Code></Error>")
                meta = {k: v for k, v in request.headers.items() if k.lower().startswith("x-oss-meta-")}
                self.oss_objects[key] = (request.content, meta)
                return httpx.Response(200)
            if method == "DELETE":
                self.oss_objects.pop(key, None)
                return httpx.Response(204)
            if key not in self.oss_objects:
                if method == "HEAD":
                    return httpx.Response(404, headers={"x-oss-ec": "0026-00000001"})
                return httpx.Response(404, text="<Error><Code>NoSuchKey</Code></Error>")
            body, meta = self.oss_objects[key]
            if method == "HEAD":
                return httpx.Response(200, headers={**meta, "x-oss-object-size": str(len(body))})
            return httpx.Response(200, content=body)

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        request.read()
        if request.url.host.endswith(".aliyuncs.com"):
            return self._oss(request)
        with self.lock:
            self.requests.append(
                {
                    "path": path,
                    "headers": dict(request.headers),
                    "body": request.content,
                }
            )
        if request.url.host == "open.feishu.cn":
            if path.endswith("/tenant_access_token/internal"):
                with self.lock:
                    self.feishu_token_requests += 1
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "tenant_access_token": "t-test",
                        "expire": self.feishu_token_expire,
                    },
                )
            if self.feishu_token_invalid > 0:
                with self.lock:
                    self.feishu_token_invalid -= 1
                return httpx.Response(
                    200,
                    json={
                        "code": 99991663,
                        "msg": "Invalid access token for authorization. Please make a request with token attached.",
                    },
                )
            if path.endswith("/im/v1/messages"):
                body = json.loads(request.content)
                content = json.loads(body["content"])
                receiver = body.get("receive_id")
                if self.feishu_fail_receivers.get(receiver, 0) > 0:
                    with self.lock:
                        self.feishu_fail_receivers[receiver] -= 1
                    return httpx.Response(200, json={"code": 230013, "msg": "Bot has NO availability to this user."})
                with self.lock:
                    self.feishu_sent.append(
                        {
                            "to": receiver,
                            "id_type": request.url.params.get("receive_id_type"),
                            "msg_type": body["msg_type"],
                            "title": content["header"]["title"]["content"]
                            if body["msg_type"] == "interactive"
                            else self.feishu_files.get(content.get("file_key"), {}).get(
                                "name"
                            )
                            if body["msg_type"] == "file"
                            else content.get("text"),
                        }
                    )
                if body["msg_type"] == "interactive":
                    if self.feishu_reject_cards:
                        return httpx.Response(
                            200, json={"code": 230099, "msg": "card content failed"}
                        )
                    with self.lock:
                        self.feishu_cards.append(content)
                        self.feishu_messages.append(card_text(content))
                elif body["msg_type"] == "file":
                    if content.get("file_key") not in self.feishu_files:
                        return httpx.Response(
                            200, json={"code": 230001, "msg": "invalid file_key"}
                        )
                    with self.lock:
                        self.feishu_file_messages.append(content["file_key"])
                else:
                    with self.lock:
                        self.feishu_messages.append(content["text"])
                return httpx.Response(
                    200, json={"code": 0, "data": {"message_id": "om_test"}}
                )
            if path.endswith("/bot/v3/info"):
                if self.bot_open_id is None:
                    # 不用 token 失效的码（99991663 程序会重取 token 再问一次）
                    return httpx.Response(
                        200, json={"code": 99991672, "msg": "Access denied"}
                    )
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "msg": "ok",
                        "bot": {"open_id": self.bot_open_id, "app_name": "Deerflow"},
                    },
                )
            if path.endswith("/im/v1/chats") and request.method == "POST":
                if self.feishu_chat_scope_missing:
                    return httpx.Response(
                        200,
                        json={
                            "code": 99991672,
                            "msg": "Access denied. One of the following scopes is required: [im:chat:create, im:chat].",
                        },
                    )
                params = dict(request.url.params)
                body = json.loads(request.content)
                with self.lock:
                    same = next(
                        (
                            c
                            for c in self.feishu_chats
                            if c["params"].get("uuid") == params.get("uuid")
                        ),
                        None,
                    )
                    chat_id = (
                        same["chat_id"]
                        if same
                        else f"oc_group_{len({c['chat_id'] for c in self.feishu_chats}) + 1}"
                    )
                    self.feishu_chats.append(
                        {"params": params, "body": body, "chat_id": chat_id}
                    )
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "chat_id": chat_id,
                            "name": body.get("name"),
                            "owner_id": body.get("owner_id"),
                        },
                    },
                )
            if path.endswith("/im/v1/images"):
                with self.lock:
                    key = f"img_v3_{len(self.feishu_images) + 1}"
                    self.feishu_images[key] = {"bytes": len(request.content)}
                return httpx.Response(200, json={"code": 0, "data": {"image_key": key}})
            if path.endswith("/im/v1/files"):
                if self.feishu_fail_files > 0:
                    with self.lock:
                        self.feishu_fail_files -= 1
                    return httpx.Response(200, json={"code": 99991400, "msg": "request trigger frequency limit"})
                form = _multipart_fields(request)
                with self.lock:
                    key = f"file_v3_{len(self.feishu_files) + 1}"
                    self.feishu_files[key] = {
                        "name": form["file_name"].decode("utf-8"),
                        "type": form["file_type"].decode("utf-8"),
                        "data": form["file"],
                    }
                return httpx.Response(200, json={"code": 0, "data": {"file_key": key}})
            contact = re.fullmatch(r"/open-apis/contact/v3/users/([\w-]+)", path)
            if contact and request.method == "GET":
                return self._contact(contact.group(1))
            table_response = self._bitable(request, path.removeprefix("/open-apis"))
            if table_response is not None:
                return table_response
            return httpx.Response(404, json={"code": 404})
        if request.url.host == "mooya.test":
            return self._mooya(request)
        if request.url.host == "oss.mooya.test":
            # mooya 签好的图案下载链接（/temu/listed/<id>/pattern 给的）
            return httpx.Response(200, content=self.mooya_pattern_files.get(path) or make_png(len(path), size=(80, 80)))
        if request.url.host == "img.test":
            # 妙手图（人工上的款的主图）；路径带 gone 的是妙手清掉了的图
            if "gone" in path:
                return httpx.Response(404, content=b"not found")
            return httpx.Response(200, content=make_png(len(path), size=(64, 64)))
        if request.url.host == "miaoshou.test":
            return self._miaoshou(request)
        if request.url.host == "temu.test":
            return self._temu_open(request)
        if path == "/v1/models":
            ids = ["gpt-6.1-sol*", *FANOUT_MODELS, *EDIT_MODELS]
            return httpx.Response(200, json={"data": [{"id": i} for i in ids]})
        payload = json.loads(request.content)
        if path == "/v1/chat/completions":
            system = payload["messages"][0]["content"]
            stage = system.split("# 当前阶段：", 1)[1].split()[0] if "# 当前阶段：" in system else "PROBE"
            with self.lock:
                self.stage_counts[stage] += 1
            if stage in self.stage_status:
                return httpx.Response(self.stage_status[stage], text="bad gateway")
            if stage == "PROBE" or "# 当前阶段：" not in system:
                content = '{"ok": true}'
            elif stage in self.overrides:
                content = self.overrides[stage](payload)
            else:
                content = json.dumps(
                    envelope(stage, default_result(stage, payload, self)),
                    ensure_ascii=False,
                )
            usage = {"prompt_tokens": 2000, "completion_tokens": 800}
            if payload.get("stream"):
                return sse_response(payload["model"], content, usage)
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-test",
                    "model": payload["model"],
                    "choices": [{"message": {"role": "assistant", "content": content}}],
                    "usage": usage,
                },
            )
        if path == "/v1/images/generations":
            model = payload["model"]
            with self.lock:
                self.image_counts[model] += 1
                self._image_seq += 1
                seq = self._image_seq
            # 图生图、修复和文生图是同一个模型名：带输入图的请求按「模型+images」取模式
            key = f"{model}+images" if payload["vendor_params"].get("images") else model
            mode = self.image_modes_by_model.get(key, self.image_mode)
            if mode == "timeout":
                raise httpx.ReadTimeout("模拟读超时", request=request)
            if mode == "503":
                return httpx.Response(503, text="upstream unavailable", headers={"retry-after": "0"})
            if mode == "400":
                return httpx.Response(400, text="content policy")
            if mode == "500_param":
                return httpx.Response(
                    500,
                    text='{"error":{"message":"litellm.APIConnectionError: 所有调用池均失败(2次尝试): L0:x=HTTP 400: Unknown parameter: \'format\'."}}',
                )
            if mode == "edit_rejects_format" and "images" in payload["vendor_params"] and "format" in payload["vendor_params"]:
                return httpx.Response(500, text="HTTP 400: Unknown parameter: 'format'.")
            if mode == "identical":
                data = make_png(7)
            elif mode == "similar":
                data = make_png(7, tweak=3, noise_seed=seq)
            else:
                data = make_png(1000 + seq)
            return httpx.Response(
                200,
                json={
                    "created": 1,
                    "data": [{"b64_json": base64.b64encode(data).decode()}],
                },
            )
        return httpx.Response(404, text="not found")

    def _contact(self, open_id: str) -> httpx.Response:
        """通讯录取一个人（2026-11-03 线上实测：应用没开通讯录权限时回 99991672）；不在 contact_names 里的回 41050。"""
        with self.lock:
            self.contact_calls.append(open_id)
        if self.contact_denied:
            return httpx.Response(
                400,
                json={
                    "code": 99991672,
                    "msg": "Access denied. One of the following scopes is required: [contact:contact.base:readonly]",
                },
            )
        if self.contact_no_name:
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "user": {
                            "open_id": open_id,
                            "union_id": f"on_{open_id[-8:]}",
                            "mobile_visible": False,
                        }
                    },
                },
            )
        name = self.contact_names.get(open_id)
        if name is None:
            return httpx.Response(200, json={"code": 41050, "msg": "no user authority error"})
        return httpx.Response(200, json={"code": 0, "data": {"user": {"open_id": open_id, "name": name}}})

    def image_payloads(self) -> list[dict[str, Any]]:
        return [json.loads(r["body"]) for r in self.requests if r["path"] == "/v1/images/generations"]

    def calls_by_path(self) -> dict[str, int]:
        out: dict[str, int] = defaultdict(int)
        for r in self.requests:
            out[r["path"]] += 1
        return dict(out)


PG_TEST_URL_NAME = "PODFLOW_TEST_DATABASE_URL"


def _reset_pg_schema(url: str) -> None:
    import psycopg

    # 上一个用例留下的连接要先释放，否则会占着角色的连接数上限
    gc.collect()
    with psycopg.connect(url, autocommit=True, connect_timeout=10) as conn:
        conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
        conn.execute("CREATE SCHEMA public")


@pytest.fixture(autouse=True)
def _no_container_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    """按内存放行（memguard）缺省读不到容器内存：Postgres 用例在网关容器里跑，否则会读到线上真实的占用。
    测内存放行的用例自己写一份假的 memory.stat 再指过去。"""
    from podflow import memguard

    missing = Path("/nonexistent-podflow-cgroup")
    monkeypatch.setattr(memguard, "CGROUP_V1", missing / "memory.stat")
    monkeypatch.setattr(memguard, "CGROUP_V2_DIR", missing)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("PODFLOW_HOME", str(tmp_path))
    assert cli.main(["init"]) == 0
    cfg_path = tmp_path / "podflow.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    # 用 os.getenv：同一文件里有 httpx，SkillScan 把 os.environ 加网络调用判成环境变量外泄
    pg_url = os.getenv(PG_TEST_URL_NAME)
    if pg_url:
        _reset_pg_schema(pg_url)
        cfg["database"] = {"url_name": PG_TEST_URL_NAME}
    cfg["deerflow_version"] = "test"
    # 参考图 2D 化默认关着：每张图多一次出图会改动现有用例的出图次数；test_pattern_extract 里单独打开
    cfg.setdefault("pattern_extract", {})["enabled"] = False
    # 任务命名默认关着：拆解时多一次 P12 调用会改动现有用例的调用次数；test_task_name 里单独打开
    cfg.setdefault("task_name", {})["enabled"] = False
    # 画面描述默认关着：拆解时多一次 P13 调用会改动现有用例的调用次数；test_reference_profile 里单独打开
    cfg.setdefault("describe", {})["enabled"] = False
    # 套图默认关着：选款完成不自动交 mooya、任务只有五步；test_scenes 里单独打开（假 mooya 在 mooya.test）
    cfg.setdefault("scenes", {})["enabled"] = False
    # 候选表表顶的按钮行默认关着：表里多出的按钮行 / 交付包行 / 套图行会改动现有用例的行数；
    # test_candidate_control 里单独打开
    cfg.setdefault("table", {})["control_row"] = False
    # 预留行默认关着：方向一确认就多出「未生成」的行，会改动现有用例的行数和调用；test_candidate_slots 里单独打开
    cfg["table"]["reserve_rows"] = False
    # 「选中的款」的下载确认默认关着：多出的两列、排序和勾的写入会改动现有用例的调用；
    # test_selected_downloads 里单独打开
    cfg["table"]["download_confirm"] = False
    # 候选表模板默认关着：多一张模板表和复制调用会改动现有用例的表数和调用；test_table_template 里单独打开
    cfg["table"]["template"] = False
    # 每周选款表默认关着（线上也是迁移跑完才开）；test_weekly_books 里单独打开
    cfg["table"]["weekly"] = False
    # 默认视图与表名前缀、上架状态三列默认关着：多出的视图 / 字段调用和改名会改动现有用例；
    # test_candidate_views、test_listing 里单独打开（归档 shelf 默认开着、自动归档默认关，和线上样例一致）
    cfg["table"]["views"] = False
    cfg.setdefault("listing", {})["enabled"] = False
    # 三处组合用构图不动时改不了的字段默认关着：假拆解里判成不可变的小变化字段会全进组合池、改动现有用例的槽位；
    # test_dictionary_05 里单独打开
    cfg.setdefault("plan", {})["combo_layout_fields"] = False
    # 覆盖改动默认关着：假 P05 只改锚点，开着会被判覆盖不够而丢掉；test_coverage 里单独打开
    cfg["plan"]["coverage"] = {"enabled": False}
    # 出图前的合理性复核（P18）与二次大变化底图检查（P19）默认关着（样例与线上开着）：开着时每组 P05 多一次调用、
    # 每张底图多一次调用，会改动现有用例的调用次数；test_theme_coherence 里单独打开
    cfg["plan"]["coherence_review"] = {"enabled": False}
    cfg["plan"].setdefault("derived", {})["base_check"] = False
    # 节日锁与中文字（S02H / P20，样例与线上开着）默认关着：开着时拆解 / 策划前多一次 P20 调用，会改动现有用例的
    # 调用次数；test_fission_locks 里单独打开
    cfg["plan"]["fission_locks"] = False
    # 每方向只出抽中的一种（plan.mode_ratio，样例与线上 2:1）默认关着：现有用例按大变化文生图 + 图生图双开写的；
    # 写成 null 才盖得住样例的值，test_fission_upgrade 里单独打开
    cfg["plan"]["mode_ratio"] = None
    # 每日销量定时推送默认关着（样例开着）：开着时 digest.run_schedule 每次都多问 mooya、多记 meta；test_daily_sales 里单独打开
    cfg.setdefault("notify", {}).setdefault("daily_sales", {})["enabled"] = False
    # 定时排队卡默认关着（样例开着）：开着时 digest.run_schedule 每次都多算一遍排队、多记 meta；test_queue_view 里单独打开
    cfg["notify"].setdefault("queue_report", {})["enabled"] = False
    # 出图 worker 默认一条工位、没活马上退出：多工位并发与空闲等待在 test_worker_lanes 里单独测
    cfg.setdefault("batch", {})["workers"] = 1
    cfg["batch"]["worker_idle_seconds"] = 0
    cfg.setdefault("mooya", {})["base_url"] = "http://mooya.test"
    cfg.setdefault("miaoshou", {})["base_url"] = "http://miaoshou.test"
    cfg.setdefault("temu_open", {})["base_url"] = "http://temu.test/openapi/router"
    cfg["miaoshou"]["min_interval_seconds"] = 0
    cfg["budget"] = {
        "currency": "CNY",
        "daily_cap": 100,
        "total_cap": 500,
        "per_task_cap": 20,
    }
    cfg["prices"]["chat"]["gpt-6.1-sol-high"] = {
        "input_per_mtok": 10,
        "output_per_mtok": 30,
    }
    for model in FANOUT_MODELS:
        cfg["prices"]["image"][model] = {"per_image": 0.5}
    cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    secrets = tmp_path / "secrets.env"
    secrets.write_text(
        "LITELLM_API_KEY=test-key\nMOOYA_SERVICE_TOKEN=test-mooya-token\nMIAOSHOU_APP_KEY=ak_test\nMIAOSHOU_APP_SECRET=as_test_secret\n",
        encoding="utf-8",
    )
    os.chmod(secrets, 0o600)
    return tmp_path


def set_config(home: Path, dotted: str, value: Any) -> None:
    """改临时配置；键名本身带点（如模型名）时用 / 分隔路径。"""
    path = home / "podflow.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    node = cfg
    parts = dotted.split("/") if "/" in dotted else dotted.split(".")
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value
    path.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    provider = FakeProvider()
    monkeypatch.setattr(
        http,
        "make_client",
        lambda timeout: httpx.Client(transport=httpx.MockTransport(provider.handler), timeout=timeout),
    )
    monkeypatch.setattr(llm, "_sleep", lambda s: None)
    monkeypatch.setattr(jobmod, "_sleep", lambda s: None)
    monkeypatch.setattr(views, "_sleep", provider.view_waits.append)
    # 机器人 open_id 按进程记着：每个用例从头问
    monkeypatch.setattr(feishu, "_BOTS", {})
    return provider


@pytest.fixture
def ctx(home: Path, fake: FakeProvider):
    c = open_ctx(home)
    yield c
    c.db.close()


@pytest.fixture
def seed_image(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("src") / "seed.png"
    path.write_bytes(make_png(42, size=(988, 1282)))
    return path


def reopen(home: Path):
    return open_ctx(home)


def confirm_all(ctx, plan: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    """把一轮策划出的候选方向全部选中（不在后台出图）。"""
    from podflow import directions

    return directions.confirm(
        ctx,
        plan["batch_id"],
        by="tester",
        pick=[t["variant_id"] for t in plan["accepted"]],
        **kwargs,
    )
