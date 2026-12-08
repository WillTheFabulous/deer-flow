"""S05 批次裂变规划：程序从这张图的可变单元与可变字段里随机挑改动组成槽位，P05 给每个槽位写一个候选方向，
由人挑选后才建任务出图（开着方向自动确认时程序全部确认）。

- 小变化（plan.small_count 个）：改两处，一处 = 一个可变单元（画面档案里会一起改的一组对象）上的一个小变化字段，
  整体配色、排列密度这类整幅字段挂在「整幅」上（subjects.py）；整体构图不动，不改绘制技法；
- 大变化（plan.big_count 个）：要么改主题叙事 / 整体构图 / 绘制技法（换画法大类）/ 动态字段（动作姿态、朝向视线、
  距离互动、承托依附、陪衬角色，可以连带调整布局）中的一个字段（单字段大改，plan.big_single_count 个），要么改三处
  （三处组合，补足剩下的）：三处组合另外能用绘制技法（同一画法大类内调整）和构图不动时改不了的小变化字段
  （layout_change，可以连带调整布局）。
- 大变化的配额（2026-10-27）：单字段大改、三处组合、二次大变化里动态字段与换画法各占几成（plan.big_single_quota /
  plan.combo_quota / plan.derived.quota）；换画法的槽位由程序从画法大类里各分一种不重复的（technique_to）。
- 这张图还没有可变单元清单、或 plan.unit 设成 fields 时按字段策划：一处就是一个小变化字段，改到画面里的同类元素。
- 小变化按 plan.small_swap_ratio 分两组（2026-10-27）：换主体组每组至少一处是换主体（D09），其余组不换主体；
  一组凑不够由另一组补。要换主体时先调一次 P14 给每个要换的单元一份互不相同的新主体清单，按槽位分下去（swap_to）。
- 单字段大改里同一个大字段一轮最多 plan.big_single_repeat 次（2026-10-27，缺省 1）。
- 二次大变化（plan_derived，2026-10-27）：一批小变化出完后，以换了主体的小变化出的图为底图，各改一个大字段；
  只做一层，触发与幂等见 derive.py。
- 既有角色单元（2026-11-04，S02K / stages/known.py 认出来的，plan.known_characters）：这些单元（和与它们成员重叠的
  单元）上的改动不进组合池；小变化、单字段大改、三处组合的每个槽位另带它们的换主体（slot["forced"]，不算在
  FIELDS_PER_KIND 里），P14 给每个单元 plan.known_cast_count 套原创主体、槽位轮流用；方向里记 originalize，
  P06 / P07 照它写指令、查图。二次大变化的底图已经换过，方向照抄父方向的 originalize。
- 节日锁与中文字（2026-11-25，S02H / stages/locks.py 认出来的，plan.fission_locks）：节日图每一组 plan_group 带
  holiday_lock（所有方向守住同一个节日；主题叙事三个字段的大改换成字段字典的 holiday_change），P18 复核带 holiday；
  印花里的中文字每一组带 chinese_text 规则，对得上文字单元的每个槽位另带它的强制改写（slot["forced"]，理由
  chinese_text，D49 改成英文），方向记 no_chinese_text 给 P06。没识别过 / 不是节日 / 没有中文字时 plan_group 逐字不变。
- 2026-11-05：配额分七类（动态 / 换画法 / 配色 / 布局 / 主题季节 / 加元素 / 删元素），小变化另有 plan.small_quota
  （加 / 删）；plan.focus_weights 让动态、换画法、配色、布局在随机挑选里机会更大；plan.palette 开着时整体配色也进
  单字段大改与二次大变化，整批改配色的处各分一种不重复的色彩基调（palette_to）。plan.elements 开着时增删元素字段
  （D61 加元素 / D62 加背景 / D63 删元素）进池，按画面丰富度开（subjects.richness）；plan.richness 开着时数量与配额
  按档位用 plan.by_richness 覆盖（level_ctx），主体少的图二次大变化的底图另收加了元素的小变化。

程序负责：建字段池（系列变化域里可变、没锁定的字段）与「单元 × 字段」组合池、按批次号做种子随机挑（少被改过的
优先、尽量不同维度、同一批不重复、做过的组合靠后）、按类型分块并发调 P05（单次调用有时限）、按槽位核对每个方向、
规范化计划指纹去重（换措辞不算新计划）、按「单元 + 字段 + 改成的样子」认出换了说法的同一个方向、分配 ID、
开「裂变方向」待审。某组调用失败只丢这一组，槽位没出方向记进覆盖缺口，不凑数；一个方向都没有时把系列标为 exhausted。
任务和出图槽位在确认方向时才建（directions.confirm）。
"""

from __future__ import annotations

import dataclasses
import itertools
import math
import random
import re
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from .. import bg, dna as dnamod, fields, llm, subjects
from ..config import ConfigError
from ..context import Ctx
from ..db import log_event, next_id, open_review
from ..util import (
    canonical_json,
    clip,
    dumps,
    loads,
    normalize_phrase,
    now_iso,
    plain,
    sha256_text,
)
from . import known as knownmod
from . import locks as locksmod
from .common import (
    EDIT_SUFFIX,
    StageError,
    asset_bytes,
    fanout_models,
    get_family,
    get_seed,
    seed_bytes,
    vision_image,
)
from .profile import describe_enabled, reference_profile
from .profile import palette_theme as profile_palette_theme
from .profile import unit_lines as profile_unit_lines

SMALL, BIG, COMBO = fields.SMALL, fields.BIG, fields.COMBO
# 二次大变化：以一个换了主体的小变化出的图为底图改一个大字段，只出现在二次批次里（plan_derived）
DERIVED = "derived"
# Pattern DNA：mooya 编译提示词、跳过 P05/P06，每档×链路各 1 张
DNA = dnamod.DNA
# 一轮以原图为底的策划里的槽位类型（--kinds 只能取这几个；DNA 另加，不经 --kinds）
PLAN_KINDS = (SMALL, BIG, COMBO)
# 单字段大改、三处组合和二次大变化都算大变化；这里是策划槽位的类型名（键名不变，--kinds / cancel --kind 用它）
KIND_LABELS = {
    SMALL: "小变化",
    BIG: "单字段大改",
    COMBO: "三处组合",
    DERIVED: "二次大变化",
    DNA: dnamod.DNA_LABEL,
}
# 每类方向一次改几处、槽位编号前缀：小变化两处，单字段大改一个大字段，三处组合三处，二次大变化一个大字段
FIELDS_PER_KIND = {SMALL: 2, BIG: 1, COMBO: 3, DERIVED: 1, DNA: 1}
SLOT_PREFIX = {SMALL: "S", BIG: "B", COMBO: "T", DERIVED: "D", DNA: dnamod.SLOT_PREFIX}
SWAP_FIELD = fields.SWAP_FIELD
# 作品关联文字（S02K 认出来的文字单元）强制整段改写的字段：文字内容
REWRITE_FIELD = "D49"
BIG_RULE = (
    "只改槽位里这一个字段（主题叙事、整体构图、绘制技法，或动作姿态、朝向视线、距离互动、承托依附、陪衬角色这类动态字段，"
    "或整体配色、加元素、加背景），可以大改；主题、叙事情节、季节场景按各自的 big_change 改：换成另一种主题、另一件事、"
    "另一个季节或地点，场景、符号、道具、文字整组跟着换，可以跳出参考图原来的主题范围（主题叙事字段的 options 只是示例，"
    "系列规则里「新增主题须送审 / 超出已批准范围」这类旧写法不挡它；locked_fields 锁了的照锁，保留项与排除项照守），"
    "只改文字、只加一件小物、同一主题里换个子主题的说法都不算；槽位带 theme_bound 时，里面的单元和配色本身绑定着原来的"
    "主题（theme_tie），新主题和它冲突就把它换成新主题里对应的东西（同一大类，位置、大小、姿态、数量和画法不变，写进 "
    "coupled_changes），没有合适的对应物就改选和它兼容的主题，每一项都在 theme_fit 里写一条（converted 写换成什么 / "
    "compatible 写为什么兼容），不把原主题的标志物原样留在新主题里；动态字段、加元素、加背景按它的 big_change 改，可以连带调整"
    "位置、大小和布局；被它带动的主体、配角、装饰、文字写进 coupled_changes；绘制技法要换成另一种画法大类（带 technique_to "
    "的照它换）；整体配色整套换成另一种色彩基调（带 palette_to 的照它换），构图和画法不变；同一组里改同一个字段的几个方向"
    "要改成明显不同的样子。写完自查：缩成 200 像素宽的缩略图能不能一眼看出换了主题 / 情节 / 季节 / 构图 / 画法 / 配色，"
    "看不出就改大"
)
DERIVED_RULE = (
    "每个槽位的底图是 base：同一张参考图的一个小变化出的图，已经按 base.changes 改过（换了主体，或加了元素、背景，"
    "以及其余单元的覆盖改动）。在底图上只改槽位里这一个字段（主题叙事、整体构图、绘制技法、整体配色、动态字段或加元素、"
    "加背景），可以大改，改法同单字段大改（主题叙事按 big_change 换成另一种主题 / 另一件事 / 另一个季节或地点，可以跳出"
    "原来的主题范围）；新主体保持底图里的样子（物种或物件、标志性特征），preserve 和 keep 只写新主体（含底图里加进来的"
    "元素或背景）和系列规则的保留项，配角、其余文字、装饰和配色随这次大改重画或协调，不把底图里没改到的部分逐条列成保留项；"
    "base.changes 里不是换主体的那处（配饰、配色、纹样、加进来的元素）可以沿用也可以调整；底图里和这次大改冲突的残留"
    "（指向旧主题的文字、装饰和带主题的物件）换成新设定里对应的东西或改掉，不列进保留项；底图里文字和分量最大的主体指向"
    "不同题材时（文字写一类东西、画面主体是另一类），按主体把文字改成一致，或把主体换成文字说的那类，不把这种不一致当保留项；"
    "槽位带 theme_bound 时同单字段大改，每一项都在 theme_fit 里写一条；被改动带动的配角、装饰、背景、"
    "文字写进 coupled_changes；绘制技法要换成另一种画法大类（带 technique_to 的照它换），整体配色整套换成另一种色彩基调"
    "（带 palette_to 的照它换）"
)
COMBO_RULE = (
    "同时改槽位里这三处锚点（每处是一个单元上的一个小变化字段，unit_id 为 canvas 的那处改整幅；没有 unit 的槽位每处就是"
    "一个小变化字段、改到画面里的同类元素），每处都改到单元里的全部成员、一眼看得出；槽位给了 coverage 时其余看得见的"
    "单元也各改至少一处（见 coverage_rule）；全部改动相互配合、主题统一；可以为配合改动调整布局和其余部分；加元素、加背景"
    "往画面里加东西，删元素把这个单元整个去掉"
)
# 槽位带 coverage（这张图其余看得见的单元和各自能改的字段）时追加给 P05 的规则：小变化与三处组合都用
COVERAGE_RULE = (
    "fields 里的几处是锚点，照常改；coverage 列出的是这张图其余看得见的单元和各自能改的小变化字段：每个单元至少改一处"
    "（从它的 fields 里挑一个字段，照 small_change 改到这个单元的全部成员，一眼看得出），全部改动围绕同一个清楚的构思"
    "（concept 一句话：改成什么样的一组）相互配合，文字内容随构思改写（照 text_bank 的风格），改完整幅像换了一套皮，"
    "但构图锁照旧：位置、大小、留白、排列、画法不动，配色只在点名改整体配色 / 单元配色的那处变。文字只写画面上真画了的"
    "东西：画面里分量最大的单元还是原来的题材时，文字也守着这个题材，构思不能只靠改文字、换一两个小物就把题材带走；"
    "带 theme_tie 的单元换皮时也守着它的主题。和新构思仍然相符、"
    "确实不用改的单元写进 unchanged（unit_id + 一句原因），槽位 coverage.max_unchanged 是上限；coverage 以外的单元不动。"
    "覆盖改动也写进 changed_fields（unit_id、field_id、from、to 一样写全，to 写清改成什么样，可以比锚点短、一两句到位），"
    "被改到的单元不足槽位 coverage.need 个（plan_group.coverage.min_ratio）的方向会被退回重写"
)
SMALL_KEEP = "其余照原图"
# 既有角色单元的强制换主体：槽位里 forced 的处、方向里 changed_fields 的 forced 都记这个值
FORCED_KNOWN = "known"
FORCED_RULE = (
    "fields 里带 forced 的几处是去掉既有角色和作品关联文字的强制改动：换主体（D09）那处照 swap_to 把这个单元整个换成"
    "原创主体（没有 swap_to 时自己换成同题材、同一大类、不同物种或类别的原创主体：人换人、动物换动物、拟人物件换拟人物件，"
    "避开 swap_avoid），位置、大小、姿态和配色照原图，"
    "原角色的标志性特征一个都不留；文字内容（D49）那处把这段文字整段改写成原创文字（和新主体、主题相配，可以照 text_bank"
    "的风格写），行数、长短和排版位置相近，原台词、角色名、作品名里的词一个都不留，to 里把新文字原样写全并加英文引号；"
    "这几处不算在 fields_per_slot 里，槽位里其余几处照常改；preserve 和 keep 里不写这些角色原来的身份、长相、服饰和原文字"
)
# 参考图里的中文字（S02H，2026-11-25）：对得上文字单元的每个槽位都带它的强制改写（D49），理由记这个值
FORCED_CHINESE = locksmod.CHINESE
# 中文字没改成英文（强制改写漏写，或退回重写一次后 to 的引号里仍是汉字）的丢弃原因
CHINESE_TEXT_LEFT = "chinese_text_left"
CHINESE_RULE = (
    "参考图印花里有中文字（chinese_text.texts 列出原文和位置）：这一组每个方向的成品都不能有汉字。对得上文字单元的那几处在"
    "槽位 fields 里带 forced 和 chinese_text（字段是文字内容 D49，unit_id 照抄）：把这段中文整段换成意思相近、自然的英文"
    "（节日祝福换成这个节日对应的英文祝福，单个装饰字也换成意思相近的英文短词，可以从 text_bank 挑同类的），长短、行数、"
    "排版位置和字体风格照原来的；to 里把新英文原样写全并加英文引号，引号里不写汉字、不写拼音；这几处不算在 fields_per_slot "
    "里，槽位里其余几处照常改。没对上单元的中文字，在 coupled_changes 里同样写清换成什么英文。preserve、keep 和 unchanged "
    "里不写保留中文字；漏写或引号里还是汉字的方向会被退回重写，仍不合格就丢掉"
)
# 节日锁（S02H，2026-11-25）：这张图是某个公共节日的主题图时，这一组每个方向都守住这个节日
HOLIDAY_RULE = (
    "这张参考图是 holiday_lock 写的节日（name / name_en）的主题图：这一组每个方向的成品都要一眼还是这个节日的图，不换成"
    "别的节日，也不把画面带到和这个节日冲突的季节或场合。主题（D05）、叙事情节（D06）、季节场景（D07）的大改照字段的 "
    "big_change（已换成节日版）在同一个节日里换：换成这个节日里另一种场景或玩法、这个节日里的另一件事、这个节日里的另一个"
    "地点或时段，节日标志物可以换成这个节日里别的标志物，文字写这个节日的祝福；在同一个节日里换场景，缩略图一眼看得出不同"
    "就算大改。小变化、三处组合、单字段大改和二次大变化的构思、换主体、换配色、加元素和覆盖改动也守着这个节日：换上来的主体、"
    "配饰、道具、背景和文字仍属于这个节日，整体配色可以换，但节日的标志物要留得住。这条优先于 rule、big_change、options、"
    "text_bank 和系列规则里「换成别的节日 / 季节」「可以跳出原来的主题范围」的说法；只有 user_direction_request 明确点名要"
    "换成别的节日时照人的要求。theme_bound 里属于这个节日的单元放在同一个节日的新场景里多半成立，theme_fit 写 compatible 并"
    "写清理由"
)
# 覆盖改动（plan.coverage，2026-11-06）：小变化 / 三处组合的槽位另带 coverage——这张图其余看得见的单元和各自能改的
# 小变化字段，P05 每个单元至少改一处（锚点之外的「换皮」）。被改到的单元不足 min_ratio 的方向先退回重写一次，仍不够丢掉。
COVERAGE_KINDS = (SMALL, COMBO)
COVERAGE_MIN_RATIO = 0.7
COVERAGE_SALIENCE = ("large", "medium")
# 带 coverage 的槽位每次 P05 调用写几个（每个方向要写十几处，比不带的少）
COVERAGE_PER_CALL = 2
# 覆盖改动不够的丢弃原因
LOW_COVERAGE = "low_coverage"
# 二次大变化 base.changes 里每处覆盖改动截到多少字（锚点照 CURRENT_CHARS）
COVER_CHANGE_CHARS = 240
# 随机挑字段组合的权重：同一组里有同维度的字段、和做过的组合一样的往后排；挑中一组后其中的字段权重减半
SAME_DIMENSION_WEIGHT = 0.15
DONE_COMBO_WEIGHT = 0.2
PICKED_FIELD_DECAY = 0.5

# 素材名字里方向短语最多多少字；短语里要去掉的字符（文件名不能有的）
LABEL_PHRASE_CHARS = 24
_LABEL_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
# 挑选卡上的截断长度（字）：提示词里要求的更短，这里只防超长
TITLE_CHARS = 16
BRIEF_CHARS = 24
KEEP_CHARS = 40
# 人对这一轮的要求（方向记录卡的输入框、plan --hint）最多多少字
HINT_CHARS = 100
# 给 P05 的做过的方向：每条目标值截到多少字、每个字段最多列几条（新的在后）
HISTORY_TO_CHARS = 40
HISTORY_PER_FIELD = 12
# 给 P05 的槽位现状（拆解里这个字段的完整取值）最多多少字：要放得下每个主体各自的描述
CURRENT_CHARS = 400
NO_REQUEST = "没有额外要求"


def field_based(spec: dict[str, Any] | None) -> bool:
    """系列规则是不是按梳理后的字段字典拆的（有可变字段判断，能按字段裂变）。"""
    return bool((spec or {}).get("field_schema"))


def legacy_reason(seed_id: str | None) -> str:
    seed = seed_id or "这张参考图"
    return (
        f"这个系列是按旧字段字典拆的，没有可变字段判断：先按新字段重新拆解"
        f"（POD 对话里说「{seed} 按新字段重新拆解」）"
    )


def field_aspects(field_ids: list[Any]) -> list[str]:
    """改动落在哪些维度（方位），按字典的维度顺序、去掉编号；停用字段按并入的字段算。"""
    present = set()
    for fid in field_ids:
        dim = fields.dimension(fields.canonical(fid) or fid)
        if dim:
            present.add(dim)
    return [fields.dimension_name(d) for d in fields.dimensions() if d in present]


def _on_unit(cf: dict[str, Any]) -> bool:
    """这处改动是不是落在一个可变单元上（整幅和按字段策划的不算）。"""
    return bool(cf.get("unit_id")) and cf.get("unit_id") != subjects.CANVAS


def change_aspect(cf: dict[str, Any]) -> str:
    """一处改动给人看的名字：「高地牛·表情」；整幅与按字段策划的只写字段短名。"""
    label = fields.label(cf.get("field_id"))
    return f"{cf.get('unit_name') or cf['unit_id']}·{label}" if _on_unit(cf) else label


def axis_text(field_ids: list[Any], unit_names: list[str | None] | None = None) -> str:
    """变化轴：「配色结构·整体配色」，改了几处就用 + 连接几段；落在单元上的那处写「高地牛·表情」。"""
    names = unit_names or [None] * len(field_ids)
    return "+".join(
        f"{name}·{fields.label(f)}"
        if name
        else f"{fields.dimension_name(fields.dimension(f))}·{fields.label(f)}"
        for f, name in zip(field_ids, names)
    )


def base_variant(task: dict[str, Any]) -> str | None:
    """二次大变化的底图来自哪个方向（父方向编号）；以原图为底的方向为 None。"""
    base = task.get("base")
    return (
        str(base["variant_id"])
        if isinstance(base, dict) and base.get("variant_id")
        else None
    )


def anchor_changes(items: Any) -> list[dict[str, Any]]:
    """方向里的锚点改动（程序挑的那几处 + 强制换主体）：去掉标了 coverage 的覆盖改动。指纹、去重、历史、简述都只看锚点。"""
    return [
        cf for cf in items or [] if isinstance(cf, dict) and not cf.get("coverage")
    ]


def cover_changes(items: Any) -> list[dict[str, Any]]:
    """方向里的覆盖改动（槽位 coverage 里其余单元上的改动）。"""
    return [cf for cf in items or [] if isinstance(cf, dict) and cf.get("coverage")]


def plan_hash(family_id: str, task: dict[str, Any]) -> str:
    """计划指纹：锚点字段 + 改成的样子（规范化后）；落在单元上的另带单元键，二次大变化另带底图的方向编号。
    没有单元、没有底图时与 2026-10-23 前的算法一致；覆盖改动不进指纹。"""
    changed = sorted(
        (
            (
                str(cf["unit_key"]),
                str(cf.get("field_id")),
                normalize_phrase(cf.get("to")),
            )
            if cf.get("unit_key")
            else (str(cf.get("field_id")), normalize_phrase(cf.get("to")))
        )
        for cf in anchor_changes(task.get("changed_fields", []))
    )
    payload: dict[str, Any] = {"family": family_id, "changed": changed}
    base = base_variant(task)
    if base:
        payload["base"] = base
    if task.get("kind") == DNA:
        # DNA 方向的改动只写档位 / 链路，每一轮都一样：带上编好的提示词，下一轮（继续裂变、补批）才不和上一轮撞指纹
        payload["dna"] = sha256_text(str((task.get("dna") or {}).get("prompt") or ""))[:24]
    return sha256_text(canonical_json(payload))[:24]


def _change_key(item: dict[str, Any]) -> tuple[str, Any]:
    return (str(item.get("unit_id") or ""), item.get("field_id"))


def reconcile_brief(task: dict[str, Any]) -> dict[str, Any]:
    """给人看的简述与改动对齐：每处改动一条（按单元 + 字段），缺的用改动的目标值补上，没有改动支撑的丢掉。

    简述没写 unit_id、而这个字段只改了一处时按字段对上。按字段策划的方向与 2026-10-23 前完全一样。
    覆盖改动不逐条进简述：有覆盖改动时最后补一行「其余：照原图 → 另 n 处随构思换（…）」。
    """
    changed = anchor_changes(task.get("changed_fields"))
    covered = cover_changes(task.get("changed_fields"))
    keys = [_change_key(cf) for cf in changed]
    fids = [cf.get("field_id") for cf in changed]
    given: dict[tuple[str, Any], dict[str, Any]] = {}
    dropped: list[str] = []
    for item in task.get("brief") or []:
        if not isinstance(item, dict):
            continue
        key = _change_key(item)
        if key not in keys and not item.get("unit_id") and fids.count(key[1]) == 1:
            key = keys[fids.index(key[1])]
        if key in keys and key not in given and clip(item.get("to"), BRIEF_CHARS):
            given[key] = item
        else:
            dropped.append(str(item.get("field_id") or item.get("aspect")))
    lines, filled = [], []
    for cf, key in zip(changed, keys):
        src = given.get(key)
        if src is None:
            src = cf
            filled.append(str(cf.get("field_id")))
        lines.append(
            {
                "field_id": cf.get("field_id"),
                **({"unit_id": cf["unit_id"]} if cf.get("unit_id") else {}),
                "aspect": change_aspect(cf),
                "from": clip(src.get("from"), BRIEF_CHARS),
                "to": clip(src.get("to"), BRIEF_CHARS),
            }
        )
    if covered:
        lines.append(cover_brief(covered))
    title = clip(task.get("title"), TITLE_CHARS) or clip(
        "、".join(change_aspect(cf) for cf in changed) + "变化", TITLE_CHARS
    )
    return {
        "title": title,
        "brief": lines,
        "keep": clip(task.get("keep"), KEEP_CHARS),
        "aspects": field_aspects(fids),
        "brief_filled": filled,
        "brief_dropped": dropped,
    }


COVER_ASPECT = "其余"
COVER_FROM = "照原图"


def cover_brief(covered: list[dict[str, Any]]) -> dict[str, Any]:
    """覆盖改动在简述里的汇总行：「其余：照原图 → 另 6 处随构思换（表情、配饰、文字…）」；没有 field_id，
    按（单元, 字段）查简述的函数会跳过它。"""
    labels = list(dict.fromkeys(fields.label(cf.get("field_id")) for cf in covered))
    shown = "、".join(labels[:4]) + ("…" if len(labels) > 4 else "")
    return {
        "aspect": COVER_ASPECT,
        "from": COVER_FROM,
        "to": clip(f"另 {len(covered)} 处随构思换（{shown}）", BRIEF_CHARS * 2),
        "coverage": True,
    }


def planning_family(ctx: Ctx, family_id: str) -> dict[str, Any]:
    """裂变用的系列版本：最新的已批准或待认可版本（待认可的在确认方向时一并认可）。"""
    row = ctx.db.q1(
        "SELECT * FROM families WHERE family_id = ? AND status IN ('approved', 'pending')"
        " ORDER BY family_version DESC LIMIT 1",
        (family_id,),
    )
    if not row:
        latest = ctx.db.q1(
            "SELECT status FROM families WHERE family_id = ? ORDER BY family_version DESC LIMIT 1",
            (family_id,),
        )
        if not latest:
            raise StageError(f"没有系列 {family_id}")
        if latest["status"] == "exhausted":
            raise StageError(
                f"系列 {family_id} 已耗尽：给新参考图，或在 POD 对话里修订系列、扩大变化域"
            )
        raise StageError(
            f"系列 {family_id} 没有可以裂变的版本（当前 {latest['status']}）"
        )
    fam = dict(row)
    fam["spec"] = loads(fam["spec_json"], {})
    return fam


def proposed_batches(ctx: Ctx, family_id: str | None = None) -> list[dict[str, Any]]:
    """待挑选的批次（策划好、还没人确认）。"""
    sql = "SELECT * FROM batches WHERE status = 'proposed'"
    params: tuple = ()
    if family_id:
        sql += " AND family_id = ?"
        params = (family_id,)
    return [dict(r) for r in ctx.db.q(sql + " ORDER BY batch_id", params)]


def _latest_specs(
    ctx: Ctx, statuses: list[str]
) -> list[tuple[str, str, dict[str, Any]]]:
    """各系列最新版本（状态在 statuses 里的）：(family_id, seed_id, spec)。"""
    marks = ",".join("?" for _ in statuses)
    rows = ctx.db.q(
        f"SELECT f.family_id, f.seed_id, f.spec_json FROM families f WHERE f.status IN ({marks})"
        " AND f.family_version = (SELECT MAX(f2.family_version) FROM families f2 WHERE f2.family_id = f.family_id)"
        " ORDER BY f.family_id",
        tuple(statuses),
    )
    return [
        (r["family_id"], r["seed_id"], loads(r["spec_json"], {}) or {}) for r in rows
    ]


def _archived_families(ctx: Ctx) -> set[str]:
    from .. import shelf  # 归档模块依赖任务视图（任务视图又依赖本模块），放到用时再导入

    return shelf.archived_families(ctx)


def plannable_families(ctx: Ctx) -> list[str]:
    """可以再策划一轮的系列：最新版本已批准（开着拆解后自动策划时，待认可也算）、按新字段拆过，
    没有未完成的任务，也没有待挑选的批次；已归档的任务不算（要接着裂变先调出，或在历史任务里点「继续裂变」）。"""
    archived = _archived_families(ctx)
    statuses = ["approved"]
    if ctx.setting("batch.auto_plan_after_analyze", True):
        statuses.append("pending")
    marks = ",".join("?" for _ in statuses)
    rows = ctx.db.q(
        f"SELECT f.family_id, f.spec_json FROM families f WHERE f.status IN ({marks}) AND f.family_version = ("
        " SELECT MAX(f2.family_version) FROM families f2 WHERE f2.family_id = f.family_id)"
        " AND NOT EXISTS (SELECT 1 FROM batches b JOIN jobs j ON j.batch_id = b.batch_id"
        "   WHERE b.family_id = f.family_id AND j.status NOT IN ('complete', 'failed'))"
        " AND NOT EXISTS (SELECT 1 FROM batches b WHERE b.family_id = f.family_id AND b.status = 'proposed')"
        " ORDER BY f.family_id",
        tuple(statuses),
    )
    return [
        r["family_id"]
        for r in rows
        if r["family_id"] not in archived
        and field_based(loads(r["spec_json"], {}) or {})
    ]


def legacy_families(ctx: Ctx) -> list[dict[str, str]]:
    """按旧字段字典拆的系列（最新版本可用、没有可变字段判断）：要先重新拆解才能按字段裂变。已归档的不提。"""
    archived = _archived_families(ctx)
    return [
        {"family_id": fid, "seed_id": seed_id}
        for fid, seed_id, spec in _latest_specs(
            ctx, ["approved", "pending", "exhausted"]
        )
        if not field_based(spec) and fid not in archived
    ]


def _analysis_result(ctx: Ctx, analysis_id: str | None) -> dict[str, Any]:
    if not analysis_id:
        return {}
    row = ctx.db.q1(
        "SELECT result_json FROM analyses WHERE analysis_id = ?", (analysis_id,)
    )
    return (loads(row["result_json"], {}) or {}) if row else {}


def _judged_fields(result: dict[str, Any]) -> set[str]:
    """拆解里判断过的在用字段（停用编号按并入的字段算）。"""
    return {
        fields.canonical(f.get("field_id"))
        for f in result.get("fields") or []
        if isinstance(f, dict)
    } - {None}


def _analysis_values(result: dict[str, Any]) -> dict[str, str]:
    """拆解里每个可以裂变的字段的当前取值，给 P05 当「原来的样子」。

    取拆解的完整取值（截到 CURRENT_CHARS）：可变清单里的值只留了几十个字，几个主体的描述会被截掉；
    旧拆解里停用并入的字段（绘制技法 D42–D44）拼到并入的字段（D41）后面；完整取值没有时退回可变清单里的值。
    """
    raw = {
        f.get("field_id"): f.get("value")
        for f in result.get("fields") or []
        if isinstance(f, dict) and f.get("field_id")
    }
    out: dict[str, str] = {}
    for fid in fields.variation_field_ids():
        parts = [
            plain(raw.get(src))
            for src in [fid, *fields.merged_sources(fid)]
            if plain(raw.get(src))
        ]
        if parts:
            out[fid] = clip("；".join(parts), CURRENT_CHARS * len(parts))
    for v in (result.get("variation") or {}).get("variable", []):
        fid = fields.canonical(v.get("field_id")) or v.get("field_id")
        if fid and not out.get(fid):
            out[fid] = v.get("value") or ""
    return out


def combo_layout_fields(ctx: Ctx) -> bool:
    """plan.combo_layout_fields（缺省 true）：大变化也用拆解判成构图不动时改不了的小变化字段（三处组合全收，
    单字段大改与二次大变化只收动态字段），大变化里可以连带调整布局。"""
    return bool(ctx.setting("plan.combo_layout_fields", True))


def elements_enabled(ctx: Ctx) -> bool:
    """plan.elements.enabled（缺省 false）：增删元素字段（D61 加元素 / D62 加背景 / D63 删元素）进字段池，
    按画面丰富度开（fields.richness_levels）。关着时这三个字段一处都不出。"""
    return bool(ctx.setting("plan.elements.enabled", False))


def palette_enabled(ctx: Ctx) -> bool:
    """plan.palette.enabled（缺省 false）：整体配色也进单字段大改与二次大变化（整套换一种色彩基调），整批改整体配色
    的处各分一种不重复的基调（配色基调清单）。关着时整体配色照旧只进小变化与三处组合、不分清单。"""
    return bool(ctx.setting("plan.palette.enabled", False))


def field_pools(ctx: Ctx, fam: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """这张图可以拿来裂变的字段：小变化池、大字段池（主题叙事 / 整体构图 / 绘制技法 / 动态字段）与三处组合池。

    系列变化域里可变、没锁定的字段才进池；旧系列变化域里停用的字段（D42–D44）并到它并入的字段（D41），选项合并。
    0.5 新加的字段（单元配色、表面纹样）在之前拆的图上没判断过，按可变处理（选项留空）。字段按 fields.slot_kinds
    进池（绘制技法不进小变化，动态字段三类都进）；拆解判成不可变的小变化字段（以前按「构图不动时改不了」判的）
    另进三处组合池，其中的动态字段也进大字段池，带 layout_change（大变化里可以连带调整布局），小变化池不收：
    被门控关掉的维度、系列锁定的不收，plan.combo_layout_fields 关掉时不收；增删元素字段被判不能变就是不能变，不放开。
    整体配色只在 plan.palette 开着时进大字段池。增删元素字段按开关与画面丰富度的门控在 unit_pools 里做。
    """
    spec = fam["spec"]
    if not field_based(spec):
        raise StageError(legacy_reason(fam.get("seed_id")))
    result = _analysis_result(ctx, spec.get("analysis_id") or fam.get("analysis_id"))
    current = _analysis_values(result)
    judged = _judged_fields(result)
    variation = spec.get("variation") or {}
    gated = set(variation.get("gated_off") or {})
    locked = set()
    for item in spec.get("locked_fields") or []:
        fid = item.get("field_id") if isinstance(item, dict) else item
        locked.add(fields.canonical(fid) or fid)
    domains: dict[str, dict[str, list[Any]]] = {}
    for d in spec.get("variable_domains") or []:
        if not isinstance(d, dict):
            continue
        fid = fields.canonical(d.get("field_id"))
        if not fid or fid in locked or not fields.kinds(fid):
            continue
        merged = domains.setdefault(fid, {"options": [], "compatibility": []})
        for key in ("options", "compatibility"):
            for item in d.get(key) or []:
                if item not in merged[key]:
                    merged[key].append(item)

    def open_field(fid: str | None) -> bool:
        return bool(
            fid
            and fid not in domains
            and fid not in locked
            and fields.dimension(fid) not in gated
        )

    for fid in fields.variation_field_ids():
        if fields.since(fid) and fid not in judged and open_field(fid):
            domains[fid] = {"options": [], "compatibility": []}
    relaxed: set[str] = set()
    if combo_layout_fields(ctx):
        for item in variation.get("not_variable") or []:
            fid = (
                fields.canonical(item.get("field_id"))
                if isinstance(item, dict)
                else None
            )
            if (
                open_field(fid)
                and SMALL in fields.slot_kinds(fid)
                and not fields.op(fid)
            ):
                domains[fid] = {"options": [], "compatibility": []}
                relaxed.add(fid)
    big_palette = palette_enabled(ctx)
    order = {fid: i for i, fid in enumerate(fields.variation_field_ids())}
    infos = [
        {
            "field_id": fid,
            "field": fields.field_name(fid),
            "label": fields.label(fid),
            "dimension": fields.dimension(fid),
            "current": current.get(fid, ""),
            **domains[fid],
            **({"layout_change": True} if fid in relaxed else {}),
        }
        for fid in sorted(domains, key=lambda f: order.get(f, 999))
    ]
    def fits(info: dict[str, Any], kind: str) -> bool:
        fid = info["field_id"]
        if kind not in fields.slot_kinds(fid):
            return False
        if info.get("layout_change"):
            # 放开的字段：三处组合全收，单字段大改只收动态字段，小变化不收
            return kind == COMBO or (kind == BIG and fields.is_dynamic(fid))
        return kind != BIG or fid != fields.PALETTE_FIELD or big_palette

    return {kind: [i for i in infos if fits(i, kind)] for kind in (SMALL, BIG, COMBO)}


def _count_setting(ctx: Ctx, key: str, default: int) -> int:
    try:
        return max(0, int(ctx.setting(key, default)))
    except (TypeError, ValueError):
        return default


NO_SWAP_REASON = "这张图没有能换的主体（没有角色 / 物件单元，或换主体被系列锁定、被单元否决、主体太小）：小变化照旧随机挑"


def swap_ratio(ctx: Ctx) -> float:
    """plan.small_swap_ratio：小变化里换主体组占几成（0–1，缺省 0 = 不分组，照旧随机挑）。"""
    raw = ctx.setting("plan.small_swap_ratio", 0)
    try:
        value = float(raw or 0)
    except (TypeError, ValueError) as exc:
        raise ConfigError(
            f"plan.small_swap_ratio 要是 0 到 1 之间的数，现在是 {raw!r}"
        ) from exc
    if not 0 <= value <= 1:
        raise ConfigError(f"plan.small_swap_ratio 要是 0 到 1 之间的数，现在是 {raw!r}")
    return value


def big_repeat(ctx: Ctx) -> int:
    """plan.big_single_repeat：单字段大改里同一个大字段一轮最多几次（缺省 1）。"""
    return max(1, _count_setting(ctx, "plan.big_single_repeat", 1))


def _is_swap(item: dict[str, Any]) -> bool:
    """这一处是不是换主体（D09）：组合池的 pair 与字段池的 info 都带 field_id。"""
    return item.get("field_id") == SWAP_FIELD


# 大变化的配额（plan.big_single_quota / plan.combo_quota / plan.derived.quota）：每类各占几成。类别按字段认：
# 动态字段、绘制技法、配色（10 配色结构）、布局（08 整体构图 + 09 排列重复）、主题季节（02 主题叙事）、加元素、删元素
QUOTA_KINDS = ("dynamic", "technique", "color", "layout", "story", "add", "remove")
QUOTA_REST = "rest"
QUOTA_LABELS = {
    "dynamic": "动态",
    "technique": "换画法",
    "color": "配色",
    "layout": "布局",
    "story": "主题季节",
    "add": "加元素",
    "remove": "删元素",
    QUOTA_REST: "其余",
}
# 三处组合里的绘制技法是同一画法大类内的整幅调整
COMBO_QUOTA_LABELS = {
    "dynamic": "含动态",
    "technique": "含技法调整",
    "color": "含配色",
    "layout": "含布局",
    "story": "含主题季节",
    "add": "含加元素",
    "remove": "含删元素",
    QUOTA_REST: "其余",
}
# 小变化的分组（plan.small_swap_ratio 与 plan.small_quota）：换主体组、加元素组、删元素组，其余组在最后
SMALL_QUOTA_KINDS = ("swap", "add", "remove")
SMALL_QUOTA_LABELS = {
    "swap": "换主体",
    "add": "加元素",
    "remove": "删元素",
    QUOTA_REST: "其余",
}
# 有清单的类：每个槽位各分一种不重复的（换画法清单 / 配色基调清单），单字段大改里同一个字段可以出到组里的个数
ROSTER_KINDS = ("technique", "color")
# 删元素只出现在它自己的配额组里（偏少）：池里有删元素的处时，别的组一律不收，配额为 0 就一个都不出
RESTRICTED_KINDS = ("remove",)
COLOR_DIMENSIONS = ("10 配色结构",)
LAYOUT_DIMENSIONS = ("08 整体构图", "09 排列重复")
STORY_DIMENSIONS = ("02 主题叙事",)


def _is_dynamic(item: dict[str, Any]) -> bool:
    return fields.is_dynamic(item.get("field_id"))


def _is_technique(item: dict[str, Any]) -> bool:
    return fields.canonical(item.get("field_id")) == fields.TECHNIQUE_FIELD


def _is_palette(item: dict[str, Any]) -> bool:
    return fields.canonical(item.get("field_id")) == fields.PALETTE_FIELD


def _in_dimensions(item: dict[str, Any], dims: tuple[str, ...]) -> bool:
    fid = fields.canonical(item.get("field_id"))
    return bool(fid) and not fields.op(fid) and fields.dimension(fid) in dims


def _is_color(item: dict[str, Any]) -> bool:
    return _in_dimensions(item, COLOR_DIMENSIONS)


def _is_layout(item: dict[str, Any]) -> bool:
    return _in_dimensions(item, LAYOUT_DIMENSIONS)


def _is_story(item: dict[str, Any]) -> bool:
    return _in_dimensions(item, STORY_DIMENSIONS)


def _is_add(item: dict[str, Any]) -> bool:
    return fields.is_add(item.get("field_id"))


def _is_remove(item: dict[str, Any]) -> bool:
    return fields.is_remove(item.get("field_id"))


QUOTA_TESTS: dict[str, subjects.PairTest] = {
    "dynamic": _is_dynamic,
    "technique": _is_technique,
    "color": _is_color,
    "layout": _is_layout,
    "story": _is_story,
    "add": _is_add,
    "remove": _is_remove,
}
SMALL_QUOTA_TESTS: dict[str, subjects.PairTest] = {
    "swap": _is_swap,
    "add": _is_add,
    "remove": _is_remove,
}


def quota_kind(item: dict[str, Any]) -> str | None:
    """这一处属于哪一类（QUOTA_KINDS 顺序第一个对上的）；都不是时为 None。"""
    for name in QUOTA_KINDS:
        if QUOTA_TESTS[name](item):
            return name
    return None


def quota_ratios(
    ctx: Ctx, key: str, kinds: tuple[str, ...] = QUOTA_KINDS
) -> dict[str, float]:
    """{类: 占几成}：kinds 里的类（大变化：动态 / 换画法 / 配色 / 布局 / 主题季节 / 加元素 / 删元素；小变化的
    plan.small_quota 只认加元素 / 删元素），各 0–1、合计不超过 1；没写或写 0 的类不列。"""
    raw = ctx.setting(key) or {}
    if not isinstance(raw, dict):
        raise ConfigError(
            f"{key} 要写成 {{dynamic: 0.3, technique: 0.3}}，现在是 {raw!r}"
        )
    unknown = sorted(set(raw) - set(kinds))
    if unknown:
        raise ConfigError(f"{key} 只认 {list(kinds)}，不认识 {unknown}")
    out: dict[str, float] = {}
    for name in kinds:
        value = raw.get(name)
        try:
            ratio = float(value or 0)
        except (TypeError, ValueError) as exc:
            raise ConfigError(
                f"{key}.{name} 要是 0 到 1 之间的数，现在是 {value!r}"
            ) from exc
        if not 0 <= ratio <= 1:
            raise ConfigError(f"{key}.{name} 要是 0 到 1 之间的数，现在是 {value!r}")
        if ratio:
            out[name] = ratio
    if sum(out.values()) > 1 + 1e-9:
        raise ConfigError(f"{key} 各项合计不能超过 1，现在是 {sum(out.values()):.2f}")
    return out


def _any_of(tests: list[subjects.PairTest]) -> subjects.PairTest:
    return lambda item: any(test(item) for test in tests)


def quota_split(
    want: int,
    ratios: dict[str, float],
    cap: Callable[[dict[str, Any], str, int], int],
    *,
    kinds: tuple[str, ...] = QUOTA_KINDS,
    tests: dict[str, subjects.PairTest] | None = None,
    restricted: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """want 个槽位按配额分成互不重叠的几组：[{quota, limits, want, cap, count}]，kinds 顺序，其余组在最后。

    第 i 个配额组 must 这一类、forbid 排在它前面的几类；其余组 forbid 全部配额类，同一个组合不会落进两组。
    restricted 里的类（删元素）只能落进它自己的组：别的组都 forbid 它，没配它的配额时一个都不出。
    每组不超过 cap(limits, 组名, 目标数)；一组凑不够由别的组补（先补其余组，再按顺序补配额组），总数不凑数。
    没有配额时只有一个不限定的其余组（和不分组一样）。"""
    tests = QUOTA_TESTS if tests is None else tests
    names = [n for n in kinds if ratios.get(n)]
    targets = {n: round(ratios[n] * want) for n in names}
    excess = sum(targets.values()) - want
    for name in reversed(names):
        cut = min(max(excess, 0), targets[name])
        targets[name] -= cut
        excess -= cut
    targets[QUOTA_REST] = want - sum(targets[n] for n in names)

    def forbid_of(blocked: list[str]) -> dict[str, Any]:
        blocked = list(dict.fromkeys(blocked))
        return {"forbid": _any_of([tests[n] for n in blocked])} if blocked else {}

    specs: list[tuple[str, dict[str, Any]]] = []
    for i, name in enumerate(names):
        limits: dict[str, Any] = {"must": tests[name]}
        limits.update(
            forbid_of(names[:i] + [r for r in restricted if r != name])
        )
        specs.append((name, limits))
    specs.append((QUOTA_REST, forbid_of(names + list(restricted))))
    groups = []
    for name, limits in specs:
        limit = max(0, cap(limits, name, targets[name]))
        groups.append(
            {
                "quota": name,
                "limits": limits,
                "want": targets[name],
                "cap": limit,
                "count": min(targets[name], limit),
            }
        )
    spare = want - sum(g["count"] for g in groups)
    for group in [groups[-1], *groups[:-1]]:
        add = min(spare, group["cap"] - group["count"])
        if add > 0:
            group["count"] += add
            spare -= add
    return groups


def quota_counts(groups: list[dict[str, Any]]) -> dict[str, int] | None:
    """计数 / 批次里记下的配额分组：{dynamic, technique, …, rest: 个数}；没有配额（只有其余组）时为 None。"""
    if len(groups) < 2:
        return None
    return {g["quota"]: g["count"] for g in groups}


def quota_text(counts: dict[str, int] | None, labels: dict[str, str]) -> str:
    """「动态 4 · 换画法 4 · 其余 4」；没有配额时为空串。"""
    if not counts:
        return ""
    return " · ".join(f"{labels[k]} {n}" for k, n in counts.items() if k in labels)


def _passes(item: dict[str, Any], limits: dict[str, Any]) -> bool:
    return _set_ok([item], limits.get("must"), limits.get("forbid"))


# 随机挑选的倍数上限（plan.focus_weights）
FOCUS_MAX = 10.0


def focus_weights(ctx: Ctx) -> dict[str, float]:
    """plan.focus_weights：{类: 倍数}（类同配额，0 < 倍数 ≤ 10，没写的类按 1）：随机挑选时这几类被挑中的机会乘这个倍数
    （小变化里换主体之外的另一处、各配额组内部、二次大变化选字段），个数不受影响。写 1 的类不列。"""
    raw = ctx.setting("plan.focus_weights") or {}
    if not isinstance(raw, dict):
        raise ConfigError(
            f"plan.focus_weights 要写成 {{dynamic: 2, color: 2}}，现在是 {raw!r}"
        )
    unknown = sorted(set(raw) - set(QUOTA_KINDS))
    if unknown:
        raise ConfigError(f"plan.focus_weights 只认 {list(QUOTA_KINDS)}，不认识 {unknown}")
    out: dict[str, float] = {}
    for name in QUOTA_KINDS:
        if name not in raw:
            continue
        value = raw[name]
        try:
            weight = float(value)
        except (TypeError, ValueError) as exc:
            raise ConfigError(
                f"plan.focus_weights.{name} 要是大于 0、不超过 {FOCUS_MAX:g} 的数，现在是 {value!r}"
            ) from exc
        if isinstance(value, bool) or not 0 < weight <= FOCUS_MAX:
            raise ConfigError(
                f"plan.focus_weights.{name} 要是大于 0、不超过 {FOCUS_MAX:g} 的数，现在是 {value!r}"
            )
        if weight != 1:
            out[name] = weight
    return out


def focus_boost(ctx: Ctx) -> Callable[[dict[str, Any]], float] | None:
    """每处的倍数（按它属于哪一类）；plan.focus_weights 没写时为 None（权重照旧）。"""
    weights = focus_weights(ctx)
    if not weights:
        return None

    def boost(item: dict[str, Any]) -> float:
        return weights.get(quota_kind(item) or "", 1.0)

    return boost


def roster_cap(ctx: Ctx, ratios: dict[str, float], name: str) -> int:
    """换画法 / 换配色组的上限（每个槽位各分一种不重复的，同一个字段可以出不止一次）：按 plan.big_single_count 算的
    目标数，至少也是 plan.big_single_repeat 次。不随这一次的 want 变。"""
    return max(
        round(ratios.get(name, 0) * _count_setting(ctx, "plan.big_single_count", 4)),
        big_repeat(ctx),
    )


def _restricted(pool: list[dict[str, Any]]) -> tuple[str, ...]:
    """池里有删元素的处时，删元素只能落进它自己的配额组。"""
    return tuple(
        name for name in RESTRICTED_KINDS if any(QUOTA_TESTS[name](p) for p in pool)
    )


def big_split(ctx: Ctx, pool: list[dict[str, Any]], want: int) -> list[dict[str, Any]]:
    """单字段大改按 plan.big_single_quota 分组：每个字段一轮最多 plan.big_single_repeat 次；换画法组里绘制技法、
    换配色组里整体配色能出到按 plan.big_single_count 算的目标数（每个分一种不同的画法大类 / 色彩基调，见清单），
    至少也是 big_single_repeat 次。

    上限不随这一次的 want 变：统计个数（pool_counts）和挑槽位（plan_slots）用不同的 want 调它，分出来的总数要一致。"""
    repeat = big_repeat(ctx)
    ratios = quota_ratios(ctx, "plan.big_single_quota")
    caps = {name: roster_cap(ctx, ratios, name) for name in ROSTER_KINDS}

    def cap(limits: dict[str, Any], name: str, target: int) -> int:
        n = sum(1 for f in pool if _passes(f, limits))
        if name in caps:
            return caps[name] if n else 0
        return n * repeat

    return quota_split(want, ratios, cap, restricted=_restricted(pool))


def combo_split(
    ctx: Ctx, pool: list[dict[str, Any]], want: int, *, by_unit: bool
) -> list[dict[str, Any]]:
    """三处组合按 plan.combo_quota 分组（含动态字段的 / 含绘制技法的 / 含配色的 / … / 其余）；每组的上限是它的合法
    组合数（按单元时看 subjects.count_valid，按字段时去掉互斥的字段组合）。"""

    def cap(limits: dict[str, Any], name: str, target: int) -> int:
        if by_unit:
            return subjects.count_valid(pool, 3, want, **limits)
        return _set_count(pool, 3, want, **limits)

    return quota_split(
        want,
        quota_ratios(ctx, "plan.combo_quota"),
        cap,
        restricted=_restricted(pool),
    )


def small_ratios(ctx: Ctx) -> dict[str, float]:
    """小变化各组的比例：换主体（plan.small_swap_ratio）与 plan.small_quota 的加元素 / 删元素，合计不超过 1。"""
    ratios = {
        "swap": swap_ratio(ctx),
        **quota_ratios(ctx, "plan.small_quota", ("add", "remove")),
    }
    ratios = {k: v for k, v in ratios.items() if v}
    if sum(ratios.values()) > 1 + 1e-9:
        raise ConfigError(
            "plan.small_swap_ratio 与 plan.small_quota 合计不能超过 1，"
            f"现在是 {sum(ratios.values()):.2f}"
        )
    return ratios


def small_split(
    ctx: Ctx, pool: list[dict[str, Any]], *, by_unit: bool
) -> dict[str, Any]:
    """小变化怎么分组：{mode, ratio, swap, other, add, remove, groups, reason}，pool 是小变化的组合池（按单元）或
    字段池（按字段）。

    plan.small_swap_ratio 为 0 时 mode 为 None（不分换主体组）。分组按 quota_split：换主体组 round(比例 × 个数) 个
    （每组至少一处换主体），plan.small_quota 配了加元素 / 删元素时各有一组，其余组补足；各组不超过合法组合数，一组凑不够
    由别的组补，总数不凑数。删元素只出现在它的组里。groups 是挑槽位用的分组（[{quota, limits, count}]），other 是
    不在换主体组的个数。这张图一个换主体的组合都没有时 reason 写原因。"""
    want = _count_setting(ctx, "plan.small_count", 12)
    ratios = small_ratios(ctx)

    def cap(limits: dict[str, Any], name: str, target: int) -> int:
        if by_unit:
            return subjects.count_valid(pool, 2, want, **limits)
        return _set_count(pool, 2, want, **limits)

    groups = quota_split(
        want,
        ratios,
        cap,
        kinds=SMALL_QUOTA_KINDS,
        tests=SMALL_QUOTA_TESTS,
        restricted=_restricted(pool),
    )
    counts = {g["quota"]: g["count"] for g in groups}
    swap = counts.get("swap", 0)
    ratio = ratios.get("swap", 0.0)
    reason = None
    if ratio and not next(g for g in groups if g["quota"] == "swap")["cap"]:
        reason = NO_SWAP_REASON
    return {
        "mode": "swap" if ratio else None,
        "ratio": ratio,
        "swap": swap,
        "other": sum(counts.values()) - swap,
        "add": counts.get("add", 0),
        "remove": counts.get("remove", 0),
        "groups": groups,
        "reason": reason,
    }


def planning_units(
    ctx: Ctx, fam: dict[str, Any]
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """(可变单元, 按字段策划的原因)：plan.unit 设成 fields、或这张图还没有可变单元清单时单元为 None。

    画面描述关着时不写原因（按字段是预期的，doctor 另有提示）。"""
    if subjects.unit_mode(ctx) == subjects.FIELD_MODE:
        return None, "plan.unit 设成了 fields：这一轮按字段策划"
    units = subjects.inventory(
        ctx, fam["spec"].get("analysis_id") or fam.get("analysis_id")
    )
    if units is None:
        if not describe_enabled(ctx):
            return None, None
        seed = fam.get("seed_id") or "这张参考图"
        return None, (
            f"{seed} 还没有可变单元清单（画面描述没写成或是旧版）：这一轮按字段策划；"
            f"podctl seed describe {seed} --force 补上"
        )
    return units, None


def known_units(units: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """要强制换掉的既有角色单元（subjects.inventory 标了 known 的）：组和它的成员都标了时只换组。"""
    flagged = [u for u in units or [] if u.get("known")]
    out = []
    for i, u in enumerate(flagged):
        objs = set(u["object_ids"])
        covered = any(
            j != i
            and objs <= set(v["object_ids"])
            and (objs != set(v["object_ids"]) or j < i)
            for j, v in enumerate(flagged)
        )
        if not covered:
            out.append(u)
    return out


def chinese_units(
    units: list[dict[str, Any]] | None, known: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """要强制改成英文的中文文字单元（subjects.inventory 标了 chinese_text 的）：已经按既有角色强制改写的不再算。"""
    taken = [set(k["object_ids"]) for k in known or []]
    return [
        u
        for u in units or []
        if u.get("chinese_text") and not any(set(u["object_ids"]) <= t for t in taken)
    ]


def forced_field(unit: dict[str, Any]) -> str:
    """既有角色单元强制改哪个字段：文字单元整段改写（D49 文字内容），角色 / 物件整个换主体（D09）。"""
    return REWRITE_FIELD if unit.get("kind") == knownmod.TEXT_KIND else SWAP_FIELD


def _forced_info(
    ctx: Ctx, fam: dict[str, Any], pools: dict[str, list[dict[str, Any]]], fid: str
) -> dict[str, Any]:
    """强制改的字段（换主体 D09 / 文字内容 D49）给 P05 的样子：池里有就用池里的（现状、选项、兼容条件）；
    系列锁了或不在变化域时按拆解现补。既有角色和关联文字必须改掉，不受系列锁定、门控和单元否决限制。"""
    for kind in (SMALL, COMBO, BIG):
        for info in pools.get(kind) or []:
            if info["field_id"] == fid:
                return {k: v for k, v in info.items() if k != "layout_change"}
    result = _analysis_result(ctx, fam["spec"].get("analysis_id") or fam.get("analysis_id"))
    return {
        "field_id": fid,
        "field": fields.field_name(fid),
        "label": fields.label(fid),
        "dimension": fields.dimension(fid),
        "current": _analysis_values(result).get(fid, ""),
        "options": [],
        "compatibility": [],
    }


def big_applicable(
    pool: list[dict[str, Any]], units: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """大字段池里的动态字段要在可变单元里找得到能挂的单元（类型对得上、依赖满足、单元没否决、不是小档，口径同
    组合池）：只有一个角色的图不出距离互动，没有承托物的不出承托依附。其余大字段不受单元影响。"""
    return [
        info
        for info in pool
        if not fields.is_dynamic(info["field_id"]) or subjects.pair_pool(units, [info])
    ]


def unit_pools(
    ctx: Ctx,
    fam: dict[str, Any],
    pools: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """这一轮按什么策划：{mode, units, pairs, reason, pools, forced}；pairs 按槽位类型分（{small, combo}：小变化池与
    三处组合池各自的「单元 × 字段」组合）。按字段策划时 units / pairs 为 None、reason 写原因。
    有单元清单时大字段池里的动态字段要找得到能挂的单元（big_applicable）。
    forced 是既有角色单元的换主体（每个槽位都要带上）：这些单元和与它们成员重叠的单元上的组合从池里拿掉。
    richness 是画面丰富度（subjects.richness）：增删元素字段只在 plan.elements 开着、且这一档开着它时留在池里
    （加元素、加背景：主体少与适中；删元素：丰富）。"""
    pools = pools if pools is not None else field_pools(ctx, fam)
    units, reason = planning_units(ctx, fam)
    richness = subjects.richness(ctx, units)
    pools = gate_elements(ctx, pools, richness["level"])
    if units is not None:
        pools = {**pools, BIG: big_applicable(pools[BIG], units)}
    pairs = (
        None
        if units is None
        else {kind: subjects.pair_pool(units, pools[kind]) for kind in (SMALL, COMBO)}
    )
    forced: list[dict[str, Any]] = []
    known = known_units(units)
    chinese = chinese_units(units, known)
    if (known or chinese) and pairs is not None:
        taken = {o for u in known + chinese for o in u["object_ids"]}
        pairs = {
            kind: [p for p in pool if not (p["objects"] & taken)]
            for kind, pool in pairs.items()
        }
        infos = {
            fid: _forced_info(ctx, fam, pools, fid)
            for fid in dict.fromkeys(
                [forced_field(u) for u in known] + ([REWRITE_FIELD] if chinese else [])
            )
        }
        forced = [
            subjects.forced_pair(u, infos[forced_field(u)], FORCED_KNOWN) for u in known
        ] + [
            subjects.forced_pair(u, infos[REWRITE_FIELD], FORCED_CHINESE)
            for u in chinese
        ]
    return {
        "mode": subjects.FIELD_MODE if units is None else subjects.UNIT_MODE,
        "units": units,
        "pairs": pairs,
        "reason": reason,
        "pools": pools,
        "forced": forced,
        "richness": richness,
    }


def gate_elements(
    ctx: Ctx, pools: dict[str, list[dict[str, Any]]], level: str
) -> dict[str, list[dict[str, Any]]]:
    """增删元素字段的门控：plan.elements 关着时一个都不留；开着时只留这一档画面丰富度开着的（fields.richness_levels）。"""
    on = elements_enabled(ctx)

    def keep(info: dict[str, Any]) -> bool:
        fid = info["field_id"]
        if not fields.op(fid):
            return True
        return on and level in fields.richness_levels(fid)

    return {kind: [i for i in pool if keep(i)] for kind, pool in pools.items()}


# 按画面丰富度覆盖的配置（plan.by_richness.<档>）：只认这几档，写在里面的键覆盖 plan.* 的同名键（字典逐层合并）
def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def richness_overrides(ctx: Ctx, level: str) -> dict[str, Any]:
    """这一档在 plan.by_richness 里写的覆盖项（适中、开关关着、没写时为空）。档位只认 sparse / normal / rich。"""
    raw = ctx.setting("plan.by_richness") or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"plan.by_richness 要写成 {{sparse: {{…}}, rich: {{…}}}}，现在是 {raw!r}")
    unknown = sorted(set(raw) - set(fields.RICHNESS_LEVELS))
    if unknown:
        raise ConfigError(
            f"plan.by_richness 只认 {list(fields.RICHNESS_LEVELS)}，不认识 {unknown}"
        )
    if not subjects.richness_enabled(ctx):
        return {}
    over = raw.get(level) or {}
    if not isinstance(over, dict):
        raise ConfigError(f"plan.by_richness.{level} 要写成字典，现在是 {over!r}")
    if "by_richness" in over or "richness" in over:
        raise ConfigError(f"plan.by_richness.{level} 里不能再写 by_richness / richness")
    return over


def level_ctx(ctx: Ctx, level: str | None) -> Ctx:
    """按这一档画面丰富度覆盖了 plan.* 的上下文（共用同一个库连接）；没有覆盖项时就是 ctx 本身。"""
    over = richness_overrides(ctx, level or fields.NORMAL)
    if not over:
        return ctx
    plan = _merge(ctx.cfg.get("plan") or {}, over)
    return dataclasses.replace(ctx, cfg={**ctx.cfg, "plan": plan})


def planning_inputs(ctx: Ctx, fam: dict[str, Any]) -> tuple[Ctx, dict[str, Any]]:
    """(这一档的上下文, unit_pools 的结果)：数量、配额、二次大变化的个数都从前者读。"""
    inputs = unit_pools(ctx, fam)
    return level_ctx(ctx, inputs["richness"]["level"]), inputs


def level_settings(ctx: Ctx, level: str) -> dict[str, Any]:
    """这一档合并 plan.by_richness 之后的数量与配额（doctor 用，开关关着也照写的算）；写错抛 ConfigError。"""
    richness_overrides(ctx, level)
    over = (ctx.setting("plan.by_richness") or {}).get(level) or {}
    if not isinstance(over, dict):
        raise ConfigError(f"plan.by_richness.{level} 要写成字典，现在是 {over!r}")
    lctx = (
        dataclasses.replace(
            ctx, cfg={**ctx.cfg, "plan": _merge(ctx.cfg.get("plan") or {}, over)}
        )
        if over
        else ctx
    )
    big_count = _count_setting(lctx, "plan.big_count", 8)
    return {
        "small_count": _count_setting(lctx, "plan.small_count", 12),
        "small": small_ratios(lctx),
        "big_count": big_count,
        "big_single_count": min(
            _count_setting(lctx, "plan.big_single_count", 4), big_count
        ),
        "big_single_quota": quota_ratios(lctx, "plan.big_single_quota"),
        "combo_quota": quota_ratios(lctx, "plan.combo_quota"),
        "derived": derived_settings(lctx),
        "derived_quota": quota_ratios(lctx, "plan.derived.quota"),
        "focus_weights": focus_weights(lctx),
        "overridden": sorted(over),
    }


def pool_counts(
    ctx: Ctx,
    pools: dict[str, list[dict[str, Any]]],
    pairs: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, int]:
    """这一轮每类出几个：小变化 plan.small_count 个；大变化 plan.big_count 个，其中单字段大改 plan.big_single_count 个，
    其余是三处组合。池不够时少出（不凑数）：大字段不够就多出三处组合，凑不成三处组合就多出单字段大改。

    小变化 / 三处组合的上限是各自合法的组合数：按单元策划（给了 pairs）时看 subjects.count_valid，按字段时去掉
    互斥的字段组合；小变化分组（small_split）时另给 small_swap / small_other，配了 plan.small_quota 时另给
    small_quota（不换主体的那些里 {add, remove, rest: 个数}）。单字段大改的上限是大字段数 × plan.big_single_repeat
    （换画法、换配色组另算，见 big_split）。单字段大改 / 三处组合配了配额时另给
    big_quota / combo_quota（{dynamic, technique, …, rest: 个数}）。"""
    big_total = _count_setting(ctx, "plan.big_count", 8)
    single_want = min(_count_setting(ctx, "plan.big_single_count", 4), big_total)
    big_groups = big_split(ctx, pools[BIG], single_want)
    single = sum(g["count"] for g in big_groups)
    split = small_split(
        ctx,
        pools[SMALL] if pairs is None else pairs[SMALL],
        by_unit=pairs is not None,
    )
    small = sum(g["count"] for g in split["groups"])
    combo_pool = pools[COMBO] if pairs is None else pairs[COMBO]
    if pairs is None:
        combo = _set_count(combo_pool, 3, big_total - single)
    else:
        combo = subjects.count_valid(combo_pool, 3, big_total - single)
    if single + combo < big_total:
        # 凑不成三处组合时多出单字段大改
        single = max(
            single,
            sum(g["count"] for g in big_split(ctx, pools[BIG], big_total - combo)),
        )
    # 记下的分组按最终个数重算，和 plan_slots 挑槽位时一致
    big_groups = big_split(ctx, pools[BIG], single)
    combo_groups = combo_split(ctx, combo_pool, combo, by_unit=pairs is not None)
    out = {SMALL: small, BIG: single, COMBO: combo, "total": small + single + combo}
    if split["mode"]:
        out["small_swap"] = split["swap"]
        out["small_other"] = split["other"]
    small_record = quota_counts(
        [g for g in split["groups"] if g["quota"] != "swap"]
    )
    if small_record and set(small_record) - {QUOTA_REST}:
        out["small_quota"] = small_record
    for key, groups in (("big_quota", big_groups), ("combo_quota", combo_groups)):
        record = quota_counts(groups)
        if record:
            out[key] = record
    return out


def _clash(fids: list[str]) -> bool:
    """按字段挑时互斥的字段不同组（换物种和轮廓 / 头身、整体配色和单元配色）。"""
    return any(b in fields.conflicts(a) for a, b in itertools.permutations(fids, 2))


def _set_ok(
    items: list[dict[str, Any]],
    must: subjects.PairTest | None,
    forbid: subjects.PairTest | None,
) -> bool:
    """按字段挑的一组：forbid 一个都不能命中，must 至少命中一个。"""
    if forbid and any(forbid(f) for f in items):
        return False
    return not must or any(must(f) for f in items)


def _set_count(
    pool: list[dict[str, Any]],
    size: int,
    cap: int,
    *,
    must: subjects.PairTest | None = None,
    forbid: subjects.PairTest | None = None,
) -> int:
    """字段池里能组成几组（去掉互斥的，数到 cap 就停）；must / forbid 同 _pick_sets。"""
    if cap <= 0 or len(pool) < size:
        return 0
    n = 0
    for combo in itertools.combinations(pool, size):
        if _set_ok(list(combo), must, forbid) and not _clash(
            [f["field_id"] for f in combo]
        ):
            n += 1
            if n >= cap:
                break
    return n


def _pick_sets(
    pool: list[dict[str, Any]],
    size: int,
    count: int,
    rng: random.Random,
    used: dict[str, int],
    done: set[frozenset],
    *,
    must: subjects.PairTest | None = None,
    forbid: subjects.PairTest | None = None,
    repeat: int = 1,
    boost: Callable[[dict[str, Any]], float] | None = None,
) -> list[list[dict[str, Any]]]:
    """从字段池里随机挑 count 组、每组 size 个字段：同一批里一组最多挑 repeat 次（缺省 1，不重复）。

    权重：少被改过的字段优先（used：这个系列每个字段被改过几次）；一组里有同维度的字段、和做过的组合（done）一样的
    往后排；挑中一组后，其中的字段这一批里再被挑中的权重减半，让字段分散开。互斥的字段不同组。
    must：每组至少一个字段满足；forbid：每组一个都不能满足（小变化的换主体组 / 其余组）。
    boost：每个字段的权重再乘的倍数（plan.focus_weights）。
    """
    if count <= 0 or len(pool) < size:
        return []
    weights: dict[tuple[int, ...], float] = {}
    for combo in itertools.combinations(range(len(pool)), size):
        items = [pool[i] for i in combo]
        fids = [f["field_id"] for f in items]
        if not _set_ok(items, must, forbid) or _clash(fids):
            continue
        weight = math.prod(1.0 / (1 + used.get(f, 0)) for f in fids)
        if boost is not None:
            weight *= math.prod(boost(f) for f in items)
        if len({pool[i]["dimension"] for i in combo}) < size:
            weight *= SAME_DIMENSION_WEIGHT
        if frozenset(fids) in done:
            weight *= DONE_COMBO_WEIGHT
        weights[combo] = weight
    picked: list[list[dict[str, Any]]] = []
    hits: Counter[int] = Counter()
    taken: Counter[tuple[int, ...]] = Counter()
    while len(picked) < count and weights:
        candidates = list(weights)
        chosen = rng.choices(
            candidates,
            weights=[
                weights[c] * PICKED_FIELD_DECAY ** sum(hits[i] for i in c)
                for c in candidates
            ],
        )[0]
        taken[chosen] += 1
        if taken[chosen] >= max(1, repeat):
            del weights[chosen]
        hits.update(chosen)
        picked.append([pool[i] for i in chosen])
    return picked


# ---------------------------------------------------------------- 覆盖改动（coverage）


def coverage_settings(ctx: Ctx) -> dict[str, Any] | None:
    """plan.coverage：{kinds, min_ratio, salience, per_call}；enabled 为 false（缺省）时 None——槽位不带 coverage，
    和没有覆盖机制时一样。kinds 只能是 small / combo；min_ratio 在 (0, 1]；salience 只能是 large / medium / small。"""
    raw = ctx.setting("plan.coverage") or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"plan.coverage 要写成字典，现在是 {raw!r}")
    if not raw.get("enabled", False):
        return None
    kinds = raw.get("kinds", list(COVERAGE_KINDS))
    if not isinstance(kinds, list) or not kinds or any(k not in COVERAGE_KINDS for k in kinds):
        raise ConfigError(f"plan.coverage.kinds 只能是 {list(COVERAGE_KINDS)} 的子集，现在是 {kinds!r}")
    ratio = raw.get("min_ratio", COVERAGE_MIN_RATIO)
    if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not 0 < ratio <= 1:
        raise ConfigError(f"plan.coverage.min_ratio 要在 (0, 1]，现在是 {ratio!r}")
    salience = raw.get("salience", list(COVERAGE_SALIENCE))
    if (
        not isinstance(salience, list)
        or not salience
        or any(s not in fields.SALIENCE for s in salience)
    ):
        raise ConfigError(
            f"plan.coverage.salience 只能是 {list(fields.SALIENCE)} 的子集，现在是 {salience!r}"
        )
    per_call = raw.get("per_call", COVERAGE_PER_CALL)
    if isinstance(per_call, bool) or not isinstance(per_call, int) or per_call < 1:
        raise ConfigError(f"plan.coverage.per_call 要是不小于 1 的整数，现在是 {per_call!r}")
    return {
        "kinds": tuple(k for k in COVERAGE_KINDS if k in kinds),
        "min_ratio": float(ratio),
        "salience": tuple(s for s in fields.SALIENCE if s in salience),
        "per_call": per_call,
    }


def coverage_need(count: int, min_ratio: float) -> int:
    """n 个覆盖单元至少要改到几个：⌈n × min_ratio⌉。"""
    return math.ceil(count * min_ratio - 1e-9) if count > 0 else 0


def _occupied(anchor: dict[str, Any], unit: dict[str, Any]) -> bool:
    """这个单元是不是被锚点（或强制改动）占住：同一个单元，或成员重叠（组与它的成员互相算占住）。"""
    return anchor["unit_id"] == unit["unit_id"] or bool(
        set(anchor.get("objects") or ()) & set(unit["object_ids"])
    )


def _cover_field(pair: dict[str, Any]) -> bool:
    """覆盖池里能用的字段：不换主体（谁换主体由锚点和换主体清单定）、不增删元素、不是整幅。"""
    fid = pair["field_id"]
    return pair["unit_id"] != subjects.CANVAS and not _is_swap(pair) and not fields.op(fid)


def slot_coverage(
    anchors: list[dict[str, Any]],
    pool: list[dict[str, Any]],
    units: list[dict[str, Any]],
    settings: dict[str, Any],
) -> dict[str, Any] | None:
    """一个槽位的覆盖池：这张图其余看得见（显著度在 settings.salience）的单元，去掉被锚点 / 强制改动占住的，
    每个单元带它在这个池里能改的字段（_cover_field）；没有能改字段的单元不进；组单元进了它的成员不再单独进
    （组一起改就是成员一起改）。一个单元都没有时为 None（槽位不带 coverage）。"""
    covers: list[dict[str, Any]] = []
    by_unit: dict[str, list[dict[str, Any]]] = {}
    for pair in pool:
        if _cover_field(pair):
            by_unit.setdefault(pair["unit_id"], []).append(pair)
    grouped: set[str] = set()
    for unit in units:
        if unit["salience"] not in settings["salience"]:
            continue
        if any(_occupied(a, unit) for a in anchors):
            continue
        if unit.get("parent") in grouped:
            continue
        pairs = by_unit.get(unit["unit_id"]) or []
        if not pairs:
            continue
        covers.append(
            {
                "unit_id": unit["unit_id"],
                "unit_key": unit["key"],
                "unit_name": unit["name"],
                "unit_kind": unit["kind"],
                "unit_en": unit["en"],
                "salience": unit["salience"],
                "members": unit["members"],
                "objects": sorted(unit["object_ids"]),
                "category": unit.get("category") or "",
                "theme_tie": list(unit.get("theme_tie") or []),
                "fields": {p["field_id"]: p for p in pairs},
            }
        )
        grouped.add(unit["unit_id"])
    if not covers:
        return None
    need = coverage_need(len(covers), settings["min_ratio"])
    return {
        "units": covers,
        "min_ratio": settings["min_ratio"],
        "need": need,
        "max_unchanged": len(covers) - need,
    }


def coverage_hits(task: dict[str, Any], cover: dict[str, Any]) -> set[str]:
    """方向里改到了覆盖池里的哪些单元（按 unit_id + 字段对上，停用字段按并入的算）。"""
    allowed = {
        (c["unit_id"], fid) for c in cover["units"] for fid in c["fields"]
    }
    hits: set[str] = set()
    for cf in task.get("changed_fields") or []:
        if not isinstance(cf, dict) or not cf.get("unit_id"):
            continue
        fid = fields.canonical(cf.get("field_id")) or cf.get("field_id")
        if (str(cf["unit_id"]), fid) in allowed:
            hits.add(str(cf["unit_id"]))
    return hits


def coverage_shortfall(task: dict[str, Any], cover: dict[str, Any]) -> str | None:
    """覆盖改动不够时给 P05 的说明；够了为 None。"""
    hits = coverage_hits(task, cover)
    if len(hits) >= cover["need"]:
        return None
    missing = [c["unit_name"] for c in cover["units"] if c["unit_id"] not in hits]
    return (
        f"coverage 里 {len(cover['units'])} 个单元只改到 {len(hits)} 个，至少要改到 {cover['need']} 个"
        f"（每个单元至少一处、写进 changed_fields；确实不用改的最多 {cover['max_unchanged']} 个，写进 unchanged）；"
        f"没改到：{'、'.join(missing[:8])}{'…' if len(missing) > 8 else ''}"
    )


# 方向里引号中的新文字：英文直引号或弯引号（「」是引用原文用的，不算）
_QUOTED_TEXT = re.compile(r'"([^"\n]+)"|“([^”\n]+)”')


def _quoted_texts(value: Any) -> list[str]:
    return [a or b for a, b in _QUOTED_TEXT.findall(plain(value))]


def chinese_shortfall(task: dict[str, Any], slot: dict[str, Any]) -> str | None:
    """槽位带中文字的强制改写时（forced 里带 chinese_text 的那几处）：每处都要写成 D49 文字内容，to 里引号中的新文字
    是英文、没有汉字；不合格返回给 P05 的说明，合格为 None。"""
    spots = [p for p in slot.get("forced") or [] if p.get("chinese_text")]
    if not spots:
        return None
    changes = [
        cf
        for cf in task.get("changed_fields") or []
        if isinstance(cf, dict)
        and (fields.canonical(cf.get("field_id")) or cf.get("field_id"))
        == REWRITE_FIELD
    ]
    problems = []
    for p in spots:
        mine = [
            cf for cf in changes if str(cf.get("unit_id") or "") == p["unit_id"]
        ] or [cf for cf in changes if not cf.get("unit_id")]
        if not mine:
            problems.append(
                f"{p['unit_name']}（{'、'.join(p['chinese_text'])}）没写换成什么英文"
            )
            continue
        quoted = [q for cf in mine for q in _quoted_texts(cf.get("to"))]
        if (
            not quoted
            or any(locksmod.has_han(q) for q in quoted)
            or not any(re.search(r"[A-Za-z]", q) for q in quoted)
        ):
            problems.append(
                f"{p['unit_name']} 的 to 里引号中要写换成的英文原文，不写汉字和拼音"
            )
    if not problems:
        return None
    return (
        "中文字要整段换成意思相近的英文："
        + "；".join(problems)
        + "（字段 D49、unit_id 照抄，to 里把新英文原样写全并加英文引号）"
    )


class GroupCheck:
    """一组 P05 的 extra_validate：覆盖改动不够（coverage_shortfall）、theme_fit 没写全（theme_shortfall）、中文字没改成
    英文（chinese_shortfall）、合理性复核（review，P18）不过的方向，第一次一起退回重写一次（带说明）；第二次照单全收——
    覆盖 / 主题 / 中文字不合格的在 _collect_tasks 里丢掉（low_coverage / theme_conflict / chinese_text_left），复核不过的
    按最后一次复核的结论丢掉（coherence_rejected）。

    review(tasks) 返回 {槽位: {verdict: pass|rewrite|drop, issues: [..], fix}}；每次通过校验的输出都复核一次（第一次的
    结论用来退回，最后一次的结论 verdicts 用来丢弃）。一组里没有带 coverage / theme_bound / 中文字强制改写的槽位、
    也不复核时不用它。"""

    def __init__(
        self,
        group: dict[str, Any],
        review: Callable[[list[dict[str, Any]]], dict[str, dict[str, Any]]]
        | None = None,
    ) -> None:
        slots = {s["slot_id"]: s for s in group.get("slots") or [] if s.get("slot_id")}
        self.cover = {sid: s for sid, s in slots.items() if s.get("coverage")}
        self.theme = {sid: s for sid, s in slots.items() if s.get("theme_bound")}
        self.chinese = {
            sid: s
            for sid, s in slots.items()
            if any(p.get("chinese_text") for p in s.get("forced") or [])
        }
        self.review = review
        self.asked = False
        # 最后一次复核的结论（_collect_tasks 按它丢）与第一次退回时各槽位的原因（批次记录用）
        self.verdicts: dict[str, dict[str, Any]] = {}
        self.flagged: dict[str, list[str]] = {}

    @property
    def active(self) -> bool:
        return bool(self.cover or self.theme or self.chinese or self.review)

    def __call__(self, result: dict[str, Any]) -> list[str]:
        tasks = [t for t in result.get("tasks") or [] if isinstance(t, dict)]
        reasons: dict[str, list[str]] = {}
        if not self.asked:
            for task in tasks:
                sid = str(task.get("slot_id") or "").strip()
                short = []
                if sid in self.cover:
                    short.append(coverage_shortfall(task, self.cover[sid]["coverage"]))
                if sid in self.theme:
                    short.append(theme_shortfall(task, self.theme[sid]))
                if sid in self.chinese:
                    short.append(chinese_shortfall(task, self.chinese[sid]))
                if any(short):
                    reasons[sid] = [s for s in short if s]
        if self.review is not None:
            self.verdicts = self.review(tasks)
            if not self.asked:
                for sid, verdict in self.verdicts.items():
                    if verdict.get("verdict") != REVIEW_PASS:
                        reasons.setdefault(sid, []).append(review_feedback(verdict))
        if self.asked or not reasons:
            return []
        self.asked = True
        self.flagged = reasons
        return [
            f"$.result.tasks[slot_id={sid}] {text}"
            for sid, texts in reasons.items()
            for text in texts
        ]


def group_check(
    group: dict[str, Any],
    review: Callable[[list[dict[str, Any]]], dict[str, dict[str, Any]]] | None = None,
) -> GroupCheck | None:
    """这一组的 GroupCheck；没有要核对的（没有 coverage / theme_bound 槽位、也不复核）时为 None。"""
    check = GroupCheck(group, review)
    return check if check.active else None


def _cover_field_for_prompt(pair: dict[str, Any]) -> dict[str, Any]:
    """覆盖池里一个字段给 P05 的写法：只要字段号、短名、怎么改（现状、选项在 reference_profile 和锚点里已经有）。"""
    out = {"field_id": pair["field_id"], "label": pair.get("label") or fields.label(pair["field_id"])}
    if fields.small_change(pair["field_id"]):
        out["small_change"] = fields.small_change(pair["field_id"])
    if pair.get("layout_change"):
        out["layout_change"] = True
    return out


def coverage_for_prompt(cover: dict[str, Any]) -> dict[str, Any]:
    """槽位的 coverage 给 P05：每个单元的名字、类型、显著度、成员、大类、主题绑定和能改的字段，以及至少改几个。"""
    return {
        "need": cover["need"],
        "max_unchanged": cover["max_unchanged"],
        "units": [
            {
                "unit_id": c["unit_id"],
                "unit": {
                    "name": c["unit_name"],
                    "kind": c["unit_kind"],
                    "salience": c["salience"],
                    "object_ids": c["objects"],
                    "members": c["members"],
                    **({"category": c["category"]} if c.get("category") else {}),
                    **(
                        {"theme_tie": list(c["theme_tie"])}
                        if c.get("theme_tie")
                        else {}
                    ),
                },
                "fields": [_cover_field_for_prompt(p) for p in c["fields"].values()],
            }
            for c in cover["units"]
        ],
    }


def coverage_record(cover: dict[str, Any] | None) -> dict[str, Any] | None:
    """批次 plan_json 里记槽位的覆盖池：{单元: [字段]} 与至少改几个。"""
    if not cover:
        return None
    return {
        "need": cover["need"],
        "units": {c["unit_id"]: sorted(c["fields"]) for c in cover["units"]},
    }


def _coverage_batch_record(
    slots: dict[str, Any],
    accepted: list[tuple[str, dict[str, Any]]],
    dropped: list[dict[str, Any]],
) -> dict[str, Any]:
    """批次 plan_json 里的覆盖改动记录：开着时 {coverage: {min_ratio, slots: {槽位: 覆盖池}, changed: {槽位: 改到几个 / 几个},
    low_coverage: 丢掉的个数}}；没开或没有带 coverage 的槽位时为空。"""
    covered = {
        s["slot_id"]: coverage_record(s["coverage"])
        for s in slots["slots"]
        if s.get("coverage")
    }
    if not covered:
        return {}
    settings = slots.get("coverage") or {}
    return {
        "coverage": {
            "min_ratio": settings.get("min_ratio", COVERAGE_MIN_RATIO),
            "slots": covered,
            "changed": {
                task["slot_id"]: f"{task['coverage']['changed']}/{task['coverage']['units']}"
                for _, task in accepted
                if task.get("coverage")
            },
            "low_coverage": sum(1 for d in dropped if d.get("reason") == LOW_COVERAGE),
        }
    }


# 主题绑定（2026-11-19）：改主题叙事（主题 / 叙事情节 / 季节场景）的单字段大改与二次大变化槽位带 theme_bound——画面档案里
# 本身绑定了主题、季节、节日或题材的单元（theme_tie）与配色。P05 每一项都在 theme_fit 里写 converted（换成新主题里对应的
# 东西）或 compatible（为什么放进新主题仍然成立）；漏写、写不清的方向退回重写一次，仍不合格丢掉（theme_conflict）。
THEME_KINDS = (BIG, DERIVED)
PALETTE_TARGET = "palette"
THEME_VERDICTS = ("converted", "compatible")
THEME_CONFLICT = "theme_conflict"
THEME_FIT_CHARS = 160
THEME_RULE = (
    "theme_bound 列出的单元本身绑定着 theme_tie 写的主题、季节、节日或题材，palette 是这张图配色绑定的主题。新主题、新季节"
    "或新情节和它冲突时，优先把这个单元整个换成新设定里对应的东西：同一大类（category）、同样的角色和分量，位置、大小、姿态、"
    "数量和画法不变，换成的样子写进 coupled_changes；新设定里实在没有合适的对应物（换了就丢掉 core_appeal 的卖点）时，改选一个"
    "和它兼容的主题、季节或情节。theme_bound 里每个单元、以及带 palette 时的配色（unit_id 写 palette），都在 theme_fit 里写一条："
    "converted 写 to（换成什么），compatible 写 reason（为什么放在新设定里仍然成立）；配色 converted 是作为联动随新主题换，"
    "不算另改一个字段。不把带主题的单元原样留在冲突的新主题里，也不用「童话设定」「装饰用」这类说法把矛盾圆过去；"
    "少写一项或写得不清的方向会被退回重写，仍不合格就丢掉"
)


def theme_slot(slot: dict[str, Any]) -> bool:
    """改主题叙事字段（主题 / 叙事情节 / 季节场景）的单字段大改与二次大变化槽位。"""
    return slot.get("kind") in THEME_KINDS and any(
        _is_story(f) for f in slot.get("fields") or []
    )


def _base_swaps(plan: dict[str, Any]) -> tuple[list[str], bool]:
    """父方向（小变化）换掉了主体的单元（换主体那几处的 unit_id）与改没改整体配色：二次大变化里这些单元已是新主体、
    配色已换过，原来的主题绑定不再算数。"""
    swapped: list[str] = []
    recolored = False
    for cf in plan.get("changed_fields") or []:
        if not isinstance(cf, dict):
            continue
        fid = fields.canonical(cf.get("field_id"))
        if fid == SWAP_FIELD and cf.get("unit_id"):
            swapped.append(str(cf["unit_id"]))
        elif fid == fields.PALETTE_FIELD:
            recolored = True
    return swapped, recolored


def theme_bound_for(
    slot: dict[str, Any],
    units: list[dict[str, Any]] | None,
    palette_tie: list[str] | None,
) -> dict[str, Any] | None:
    """一个槽位的 theme_bound：{units: [{unit_id, name, kind, theme_tie[, category]}], palette?: [主题]}；
    不是主题叙事槽位、或这张图没有绑定主题的单元和配色时为 None。

    组和成员都绑定时只列组（组换掉就是成员一起换）；二次大变化去掉底图已经换掉主体的单元（与它成员相交的都算），
    底图改过整体配色时不列配色。"""
    if not theme_slot(slot):
        return None
    base = slot.get("base") or {}
    by_id = {u["unit_id"]: u for u in units or []}
    gone: set[str] = set()
    for uid in base.get("swapped_units") or []:
        gone |= set((by_id.get(uid) or {}).get("object_ids") or [])
    tied = [
        u
        for u in units or []
        if u.get("theme_tie") and not (set(u.get("object_ids") or []) & gone)
    ]
    tied_ids = {u["unit_id"] for u in tied}
    listed = [u for u in tied if not (u.get("parent") and u["parent"] in tied_ids)]
    palette = [] if base.get("recolored") else list(palette_tie or [])
    if not listed and not palette:
        return None
    out: dict[str, Any] = {
        "units": [
            {
                "unit_id": u["unit_id"],
                "name": u["name"],
                "kind": u["kind"],
                "theme_tie": list(u["theme_tie"]),
                **({"category": u["category"]} if u.get("category") else {}),
            }
            for u in listed
        ]
    }
    if palette:
        out["palette"] = palette
    return out


def attach_theme_bound(
    slot_list: list[dict[str, Any]],
    units: list[dict[str, Any]] | None,
    profile: dict[str, Any] | None,
) -> dict[str, list[str]]:
    """给主题叙事槽位写上 theme_bound（见 theme_bound_for），返回 {槽位: [绑定的单元名（配色写「配色」）]} 给批次记录与预览。"""
    palette_tie = profile_palette_theme(profile)
    out: dict[str, list[str]] = {}
    for slot in slot_list:
        bound = theme_bound_for(slot, units, palette_tie)
        if bound is None:
            slot.pop("theme_bound", None)
            continue
        slot["theme_bound"] = bound
        out[slot["slot_id"]] = [u["name"] for u in bound["units"]] + (
            ["配色"] if bound.get("palette") else []
        )
    return out


def _text(value: Any) -> str:
    """一句话去掉多余空白（只写了空白算没写）。"""
    return " ".join(plain(value).split())


def _fit_entries(task: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """方向的 theme_fit 按 unit_id 收（同一个写了几条取第一条）。"""
    out: dict[str, dict[str, Any]] = {}
    for item in task.get("theme_fit") or []:
        if isinstance(item, dict) and item.get("unit_id"):
            out.setdefault(str(item["unit_id"]).strip(), item)
    return out


def _fit_ok(item: dict[str, Any] | None) -> bool:
    if not item:
        return False
    verdict = str(item.get("verdict") or "").strip()
    if verdict == "converted":
        return bool(_text(item.get("to")))
    if verdict == "compatible":
        return bool(_text(item.get("reason")))
    return False


def theme_shortfall(task: dict[str, Any], slot: dict[str, Any]) -> str | None:
    """槽位带 theme_bound 时：每个绑定单元（和带主题的配色）都要在 theme_fit 里有一条写清的（converted 带 to /
    compatible 带 reason）；不够时返回给 P05 的说明，够了为 None。"""
    bound = slot.get("theme_bound")
    if not bound:
        return None
    entries = _fit_entries(task)
    missing = [
        u["name"] for u in bound["units"] if not _fit_ok(entries.get(u["unit_id"]))
    ]
    if bound.get("palette") and not _fit_ok(entries.get(PALETTE_TARGET)):
        missing.append("配色")
    if not missing:
        return None
    return (
        f"theme_bound 里这些没在 theme_fit 里写清：{'、'.join(missing)}（每项一条：unit_id 照抄、配色写 palette；"
        "新主题和它冲突就换成新主题里对应的东西，写 verdict converted 和 to；放进新主题仍然成立写 compatible 和 reason）"
    )


# 合理性复核（P18，2026-11-19）：P05 每组写完、过了覆盖 / 主题核对后，另一个模型带着底图看这组方向有没有语义冲突
REVIEW_PROMPT = "P18"
REVIEW_PASS, REVIEW_REWRITE, REVIEW_DROP = "pass", "rewrite", "drop"
REVIEW_VERDICTS = (REVIEW_PASS, REVIEW_REWRITE, REVIEW_DROP)
COHERENCE_REJECTED = "coherence_rejected"
REVIEW_KINDS = (SMALL, BIG, COMBO, DERIVED)
REVIEW_TEXT_CHARS = 200


def review_feedback(verdict: dict[str, Any]) -> str:
    """复核结论写成退回给 P05 的一句话。"""
    issues = (
        "；".join(plain(i) for i in verdict.get("issues") or [] if plain(i))
        or "没写原因"
    )
    fix = plain(verdict.get("fix"))
    if verdict.get("verdict") == REVIEW_DROP:
        return (
            f"合理性复核：这个方向不成立——{issues}"
            + (f"；{fix}" if fix else "")
            + "。换一个成立的构思重写这个槽位，实在出不了写进 skipped"
        )
    return f"合理性复核：有冲突要改——{issues}" + (f"；改法：{fix}" if fix else "")


def clean_theme_fit(task: dict[str, Any], slot: dict[str, Any]) -> None:
    """收下的方向只留 theme_bound 里有的 theme_fit 条目（规范化、截短）；槽位没有 theme_bound 时去掉这个字段。"""
    bound = slot.get("theme_bound")
    if not bound:
        task.pop("theme_fit", None)
        return
    names = {u["unit_id"]: u["name"] for u in bound["units"]}
    if bound.get("palette"):
        names[PALETTE_TARGET] = "配色"
    entries = _fit_entries(task)
    task["theme_fit"] = [
        {
            "unit_id": uid,
            "unit_name": name,
            "verdict": str(entries[uid].get("verdict")).strip(),
            **(
                {"to": clip(entries[uid].get("to"), THEME_FIT_CHARS)}
                if _text(entries[uid].get("to"))
                else {}
            ),
            **(
                {"reason": clip(entries[uid].get("reason"), THEME_FIT_CHARS)}
                if _text(entries[uid].get("reason"))
                else {}
            ),
        }
        for uid, name in names.items()
        if uid in entries
    ]


def plan_slots(
    ctx: Ctx,
    fam: dict[str, Any],
    *,
    rng: random.Random | None = None,
    used: dict[str, int] | None = None,
    done: set[frozenset] | None = None,
    pools: dict[str, list[dict[str, Any]]] | None = None,
    units: dict[str, Any] | None = None,
    history: tuple[Counter, Counter, set, set] | None = None,
) -> dict[str, Any]:
    """这一轮的槽位：小变化 S1…（两处）、单字段大改 B1…（一个大字段）、三处组合 T1…（三处），
    由 rng 随机挑（策划时用「系列:批次」做种子，同一批能复现）。

    units 是 unit_pools 的结果（不给就现查）。按单元策划时小变化与三处组合各从自己池里的「单元 × 字段」组合挑
    （history = subjects.history(方向记录)），槽位另带 pairs / unit_ids；按字段策划时从各自的字段池挑（used / done
    按字段）。单字段大改两种模式都按字段挑。单字段大改 / 三处组合按配额分组挑（big_split / combo_split），
    配额组里的槽位带 quota（dynamic / technique）。有既有角色单元时每个槽位另带 forced（它们的换主体，见 unit_pools）。
    配额组里的槽位带 quota（小变化只标加元素 / 删元素组）；plan.focus_weights 让几类在随机挑选里机会更大。
    数量与配额从 ctx 读：按画面丰富度那一档挑时传 level_ctx 的结果（planning_inputs）。
    返回 {slots, counts, mode, units, reason, swap, forced, richness}；主体少 / 丰富的图 counts 另带 richness。"""
    inputs = units if units is not None else unit_pools(ctx, fam, pools)
    pools, pairs = inputs["pools"], inputs["pairs"]
    counts = pool_counts(ctx, pools, pairs)
    if inputs.get("richness") and inputs["richness"]["level"] != fields.NORMAL:
        counts["richness"] = inputs["richness"]["level"]
    split = small_split(
        ctx,
        pools[SMALL] if pairs is None else pairs[SMALL],
        by_unit=pairs is not None,
    )
    rng = rng or random.Random(0)
    p_used, p_legacy_used, p_done, p_legacy_done = history or (
        Counter(),
        Counter(),
        set(),
        set(),
    )
    repeat = big_repeat(ctx)
    boost = focus_boost(ctx)
    # 小变化分组时：换主体组（每组至少一处 D09）、加元素 / 删元素组与其余组各挑各的；不分组时只有一组、不限定。
    # 单字段大改 / 三处组合按配额分组（没配额时只有一组、不限定）
    groups: dict[str, list[dict[str, Any]]] = {
        SMALL: split["groups"],
        BIG: big_split(ctx, pools[BIG], counts[BIG]),
        COMBO: combo_split(
            ctx,
            pools[COMBO] if pairs is None else pairs[COMBO],
            counts[COMBO],
            by_unit=pairs is not None,
        ),
    }
    slots: list[dict[str, Any]] = []

    def slot_quota(kind: str, group: dict[str, Any]) -> str | None:
        # 小变化只标加元素 / 删元素组（换主体看 swap）；大变化分了组才标
        quota = group.get("quota")
        if kind == SMALL:
            return quota if quota in ("add", "remove") else None
        return quota if len(groups[kind]) > 1 else None

    for kind in (SMALL, BIG, COMBO):
        size = FIELDS_PER_KIND[kind]
        if kind != BIG and pairs is not None:
            sets: list[tuple[list[dict[str, Any]], str | None]] = []
            for group in groups[kind]:
                picked_sets = subjects.pick_pair_sets(
                    pairs[kind],
                    size,
                    group["count"],
                    rng,
                    used=p_used,
                    legacy_used=p_legacy_used,
                    done=p_done,
                    legacy_done=p_legacy_done,
                    boost=boost,
                    **group["limits"],
                )
                quota = slot_quota(kind, group)
                sets += [(s, quota) for s in picked_sets]
            # 每组里的几处已按组合池的顺序（单元顺序、字段字典顺序）；挑选卡上同一单元的方向挨在一起
            pos = {p["pair_id"]: i for i, p in enumerate(pairs[kind])}
            sets.sort(key=lambda item: [pos[p["pair_id"]] for p in item[0]])
            for i, (picked, quota) in enumerate(sets, 1):
                slots.append(
                    {
                        "slot_id": f"{SLOT_PREFIX[kind]}{i}",
                        "kind": kind,
                        "field_ids": [p["field_id"] for p in picked],
                        "fields": picked,
                        "pairs": picked,
                        "unit_ids": [p["unit_id"] for p in picked],
                        "swap": any(_is_swap(p) for p in picked),
                        **({"quota": quota} if quota and quota != QUOTA_REST else {}),
                    }
                )
            continue
        pool = pools[kind]
        sets = []
        for group in groups[kind]:
            if kind == BIG:
                # 换画法 / 换配色组里绘制技法、整体配色可以出到组里的个数（每个分一种不同的画法大类 / 色彩基调）
                times = (
                    max(group["count"], repeat)
                    if group.get("quota") in ROSTER_KINDS
                    else repeat
                )
            else:
                times = 1
            picked_sets = _pick_sets(
                pool,
                size,
                group["count"],
                rng,
                used or {},
                done or set(),
                repeat=times,
                boost=boost,
                **group["limits"],
            )
            quota = slot_quota(kind, group)
            sets += [(s, quota) for s in picked_sets]
        # 随机只决定挑哪几组；挑中的按字段字典顺序排，挑选卡上同一字段的方向挨在一起
        pos = {f["field_id"]: i for i, f in enumerate(pool)}
        sets.sort(key=lambda item: [pos[f["field_id"]] for f in item[0]])
        for i, (picked, quota) in enumerate(sets, 1):
            slots.append(
                {
                    "slot_id": f"{SLOT_PREFIX[kind]}{i}",
                    "kind": kind,
                    "field_ids": [f["field_id"] for f in picked],
                    "fields": picked,
                    "swap": any(_is_swap(f) for f in picked),
                    **({"quota": quota} if quota and quota != QUOTA_REST else {}),
                }
            )
    forced = inputs.get("forced") or []
    for slot in slots if forced else []:
        slot["forced"] = [dict(p) for p in forced]
        if any(p.get("forced") == FORCED_KNOWN for p in forced):
            slot["swap"] = True
    # 覆盖改动：按单元策划、开着 plan.coverage 时，小变化 / 三处组合的槽位带上其余看得见的单元（锚点与强制改动之外）
    cover_settings = coverage_settings(ctx)
    if cover_settings and pairs is not None:
        for slot in slots:
            if slot["kind"] not in cover_settings["kinds"]:
                continue
            cover = slot_coverage(
                list(slot["pairs"]) + list(slot.get("forced") or []),
                pairs[slot["kind"]],
                inputs["units"],
                cover_settings,
            )
            if cover:
                slot["coverage"] = cover
    return {
        "slots": slots,
        "counts": counts,
        "mode": inputs["mode"],
        "units": inputs["units"],
        "reason": inputs["reason"],
        "swap": split,
        "forced": forced,
        "richness": inputs.get("richness"),
        "coverage": cover_settings,
    }


def slot_counts(ctx: Ctx, family_id: str) -> dict[str, int] | None:
    """策划按钮上写的数量（小变化 / 单字段大改 / 三处组合，按这张图的画面丰富度那一档）；系列不能按字段策划时返回 None。"""
    try:
        pctx, inputs = planning_inputs(ctx, planning_family(ctx, family_id))
        counts = pool_counts(pctx, inputs["pools"], inputs["pairs"])
    except (StageError, ConfigError):
        return None
    if inputs["richness"]["level"] != fields.NORMAL:
        counts["richness"] = inputs["richness"]["level"]
    return counts


def _forced_label(pair: dict[str, Any]) -> str:
    if pair.get("forced") == FORCED_CHINESE:
        return "改成英文"
    return "改写成原创" if pair["field_id"] == REWRITE_FIELD else "换成原创"


def slot_changes(slot: dict[str, Any]) -> list[str]:
    """槽位里的几处给人看：「高地牛·表情」「整体配色」；按字段策划的写字段短名；强制换掉的既有角色、
    强制改成英文的中文字写在最后。"""
    if slot.get("pairs"):
        out = [subjects.pair_label(p) for p in slot["pairs"]]
    else:
        out = [f["label"] for f in slot["fields"]]
    return out + [
        f"{p['unit_name']}·{_forced_label(p)}" for p in slot.get("forced") or []
    ]


def counts_text(counts: dict[str, int] | None) -> str:
    """「小变化 12 · 大变化 8（单字段大改 4 + 三处组合 4）」；没有三处组合时只写「大变化 n」；主体少 / 画面丰富的图
    前面写档位（「主体少 · 小变化 8 …」）；有 Pattern DNA 时另写「Pattern DNA n」。"""
    if not counts:
        return ""
    small, single, combo = (counts.get(k, 0) for k in (SMALL, BIG, COMBO))
    parts = (
        [fields.RICHNESS_LABELS[counts["richness"]]]
        if counts.get("richness") in fields.RICHNESS_LABELS
        else []
    )
    if counts.get(DNA):
        parts.append(f"{KIND_LABELS[DNA]} {counts[DNA]}")
    if small:
        swap = counts.get("small_swap")
        parts.append(
            f"小变化 {small}" + (f"（换主体 {swap}）" if swap is not None else "")
        )
    if single or combo:
        detail = " + ".join(
            f"{KIND_LABELS[k]} {n}" for k, n in ((BIG, single), (COMBO, combo)) if n
        )
        parts.append(f"大变化 {single + combo}" + (f"（{detail}）" if combo else ""))
    if counts.get(DERIVED):
        parts.append(f"{KIND_LABELS[DERIVED]} {counts[DERIVED]}")
    return " · ".join(parts)


def plan_button_label(
    counts: dict[str, int] | None, *, again: bool = False, auto: bool = False
) -> str:
    """「策划 20 个方向」；数不出来时「按可变字段策划」。auto（方向自动确认开着）时补「并出图」：点了就花出图的钱。"""
    tail = "并出图" if auto else ""
    if counts and counts.get("total"):
        return f"{'再' if again else ''}策划 {counts['total']} 个方向{tail}"
    return ("按可变字段再策划一轮" if again else "按可变字段策划") + tail


def _groups(
    slots: dict[str, Any],
    limit: int | None,
    kinds: set[str] | None = None,
    per_call: int = 4,
    cover_per_call: int | None = None,
) -> list[dict[str, Any]]:
    """按类型分块（每块 per_call 个槽位，一块一次 P05 调用）；kinds 只取这几类槽位，limit 只取前 n 个。
    带 coverage 的那类槽位每块最多 cover_per_call 个（每个方向要写十几处，一次少写几个）。"""
    seq = list(slots["slots"])
    if kinds:
        seq = [s for s in seq if s["kind"] in kinds]
    if limit:
        seq = seq[:limit]
    per_call = max(1, per_call)
    groups = []
    for kind in KIND_LABELS:
        mine = [s for s in seq if s["kind"] == kind]
        size = per_call
        if cover_per_call and any(s.get("coverage") for s in mine):
            size = max(1, min(per_call, cover_per_call))
        for n, start in enumerate(range(0, len(mine), size), 1):
            groups.append(
                {
                    "key": f"{kind}:{n}",
                    "kind": kind,
                    "slots": mine[start : start + size],
                }
            )
    return groups


# 方向记录的状态归类（方向记录卡的统计、P05 的状态说明共用）
STATE_LABELS = {
    "done": "已出完",
    "running": "出图中",
    "waiting": "待出图",
    "failed": "没出成",
    "unpicked": "没选",
    "cancelled": "已停掉",
    "pending": "待挑选",
}


def _direction_state(selection: str | None, job_status: str | None, images: int) -> str:
    if selection == "rejected":
        return "unpicked"
    if selection == "cancelled":
        return "cancelled"
    if job_status is None:
        return "pending" if selection == "pending" else "unpicked"
    if job_status == "complete":
        return "done" if images else "failed"
    if job_status == "failed":
        return "failed"
    return "running" if job_status == "running" else "waiting"


def _brief_to(record: dict[str, Any]) -> dict[tuple[str, Any], Any]:
    """简述里每处改动的短句：按（单元, 字段）查；旧方向的简述没有单元。"""
    return {
        _change_key(b): b.get("to")
        for b in record.get("brief") or []
        if isinstance(b, dict) and b.get("field_id")
    }


def direction_signature(record: dict[str, Any]) -> frozenset:
    """方向的「字段 + 改成的样子」（规范化后），认出换了说法的同一个方向；停用字段归到并入的字段。

    落在单元上的改动另带单元键（「单元键, 字段, 样子」）；改成的样子优先取简述里的短句，没有简述的旧方向取改动的目标值。
    """
    briefs = _brief_to(record)
    sig = set()
    for cf in anchor_changes(record.get("changed_fields")):
        fid = cf.get("field_id")
        to = briefs.get(_change_key(cf)) or cf.get("to")
        item = (fields.canonical(fid) or str(fid), normalize_phrase(to))
        sig.add((str(cf["unit_key"]), *item) if cf.get("unit_key") else item)
    base = base_variant(record)
    if sig and base:
        # 二次大变化：同一个大改落在不同底图上不算同一个方向
        sig.add(("base", base, ""))
    return frozenset(sig)


def unitless_signature(signature: frozenset) -> frozenset:
    """去掉单元键只看「字段 + 样子」：新方向换个单元说法、和没有单元的旧方向一样时也算重复。"""
    return frozenset(tuple(item[-2:]) for item in signature)


def brief_line(item: dict[str, Any]) -> str:
    """一处改动：「底色：暖白 → 雾蓝」，没写原来的样子时「底色：改成 雾蓝」。"""
    if item.get("from"):
        return f"{item['aspect']}：{item['from']} → {item['to']}"
    return f"{item['aspect']}：改成 {item['to']}"


def direction_tag(
    task_type: str | None, aspects: list[str], kind: str | None = None
) -> str:
    """「小变化 · 表情动作 + 配色结构」「大变化 · 主题叙事」「大变化 · 配色结构 + 服饰道具 + 元素角色」；
    二次大变化是「二次大变化 · 主题叙事」；Pattern DNA 记成「大变化 · Pattern DNA · …」（候选表类型列只认小/大变化）；
    梳理前的变体是「组合 · 改 n 处」或「对照 · 只改某处」（没有类型的，只改一处算对照）。"""
    if not aspects:
        return ""
    if kind == DNA or task_type == DNA:
        return "大变化 · " + " + ".join(aspects)
    if kind == DERIVED:
        return f"{KIND_LABELS[DERIVED]} · " + " + ".join(aspects)
    if task_type == SMALL:
        return "小变化 · " + " + ".join(aspects)
    if task_type == BIG:
        return "大变化 · " + " + ".join(aspects)
    if task_type == "control" or (task_type is None and len(aspects) == 1):
        return f"对照 · 只改{aspects[0]}"
    return f"组合 · 改 {len(aspects)} 处"


def direction_summary(plan: dict[str, Any], axis: str | None) -> dict[str, Any]:
    """给人看的方向：标题、类型、方位、简述、不变（方向记录与选款共用）。

    改版前的变体没有简述：标题用变化轴，简述按改动字段补出来。
    """
    legacy = not plan.get("brief")
    info = reconcile_brief(plan) if legacy else plan
    keep = plan.get("keep") or ""
    if plan.get("task_type") == SMALL and not keep:
        keep = SMALL_KEEP
    return {
        "title": (axis if legacy and axis else None) or info.get("title") or "",
        "task_type": plan.get("task_type"),
        "kind": plan.get("kind"),
        "aspects": info.get("aspects") or [],
        "brief": info.get("brief") or [],
        "keep": keep,
    }


def asset_label(asset_id: str, plan: dict[str, Any] | None, axis: str | None) -> str:
    """素材对外的名字「IMG00123_三伙伴开怀大笑」：编号 + 方向短语（「方向」列去掉 V 编号的那句）。

    选款表 / 候选表的「素材」列、缩略图附件名、下载原图与发原图的文件名、套图里的设计图都用它；
    短语里的空白换成下划线，去掉文件名不能有的字符；没有短语时只有编号。
    """
    if not plan and not axis:
        return asset_id
    title = direction_summary(plan or {}, axis)["title"]
    phrase = _LABEL_UNSAFE.sub("", "_".join(str(title or "").split()))
    phrase = re.sub(r"_{2,}", "_", phrase)[:LABEL_PHRASE_CHARS].strip("_.")
    return f"{asset_id}_{phrase}" if phrase else asset_id


def asset_label_of(ctx: Ctx, asset_id: str) -> str:
    """按编号查方向再拼名字；素材或方向找不到时只有编号。"""
    row = ctx.db.q1(
        "SELECT v.plan_json, v.axis FROM assets a"
        " LEFT JOIN variants v ON v.variant_id = a.variant_id WHERE a.asset_id = ?",
        (asset_id,),
    )
    if not row:
        return asset_id
    return asset_label(asset_id, loads(row["plan_json"], {}) or {}, row["axis"])


def direction_records(ctx: Ctx, family_id: str) -> list[dict[str, Any]]:
    """这个系列做过和提过的全部方向（各版本、各批次），按编号排序。"""
    rows = ctx.db.q(
        "SELECT v.*, j.status AS job_status FROM variants v"
        " LEFT JOIN jobs j ON j.variant_id = v.variant_id"
        " WHERE v.family_id = ? ORDER BY v.variant_id",
        (family_id,),
    )
    records = []
    for row in rows:
        plan = loads(row["plan_json"], {}) or {}
        assets = ctx.db.q(
            "SELECT status, human_decision FROM assets WHERE variant_id = ? AND status != 'superseded'",
            (row["variant_id"],),
        )
        images = sum(1 for a in assets if a["status"] not in ("failed", "rejected"))
        approved = sum(1 for a in assets if a["human_decision"] == "approved")
        summary = direction_summary(plan, row["axis"])
        selection = (plan.get("selection") or {}).get("status")
        state = _direction_state(selection, row["job_status"], images)
        text = STATE_LABELS[state]
        if state == "done":
            text += f" · {images} 张" + (f" · 选中 {approved}" if approved else "")
        records.append(
            {
                "variant_id": row["variant_id"],
                "batch_id": row["batch_id"],
                "family_version": row["family_version"],
                "created_at": row["created_at"],
                "title": summary["title"] or row["variant_id"],
                "axis": row["axis"],
                "task_type": summary["task_type"],
                "kind": summary["kind"],
                "aspects": summary["aspects"],
                "brief": summary["brief"],
                "keep": summary["keep"],
                "selection": selection,
                "job_status": row["job_status"],
                "state": state,
                "state_text": text,
                "images": images,
                "approved": approved,
                "asset_statuses": dict(Counter(a["status"] for a in assets)),
                # 历史只算锚点：覆盖改动不进「做过的方向」、字段使用次数与换主体清单的避开项
                "changed_fields": anchor_changes(plan.get("changed_fields")),
                "coverage": plan.get("coverage"),
                "plan_hash": row["plan_hash"],
                "base": plan.get("base"),
                "parent_variant_id": row["parent_variant_id"],
                # 换画法的方向换成了哪种画法大类（换画法清单避开做过的）
                "technique": plan.get("technique"),
                # 改整体配色的方向换成了哪种色彩基调（配色基调清单避开做过的）
                "palette": plan.get("palette"),
            }
        )
    return records


def field_history(records: list[dict[str, Any]]) -> dict[str, list[dict[str, str]]]:
    """按字段汇总做过和提过的目标值：{字段: [{to, kind, status}]}；停用字段归到并入的字段，每个字段只留最近几条。

    kind 是方向类型（小变化 / 大变化 / 三处组合，2026-10-21 之前的组合叫两轴组合，梳理前的为「旧方向」）：
    绘制技法同一个字段上既有同一画法内的调整，也有换画法大类。落在单元上的改动另带 unit（单元名）。
    """
    out: dict[str, list[dict[str, str]]] = {}
    for record in records:
        briefs = _brief_to(record)
        kind = KIND_LABELS.get(record.get("kind") or "", "旧方向")
        if record.get("kind") == COMBO and len(record["changed_fields"]) == 2:
            kind = "两轴组合"
        for cf in record["changed_fields"]:
            if not isinstance(cf, dict):
                continue
            fid = fields.canonical(cf.get("field_id"))
            if not fid:
                continue
            short = briefs.get(_change_key(cf)) or cf.get("to")
            item = {
                "to": clip(short, HISTORY_TO_CHARS),
                "kind": kind,
                "status": record["state_text"],
            }
            if _on_unit(cf):
                item["unit"] = cf.get("unit_name") or cf["unit_id"]
            out.setdefault(fid, []).append(item)
    return {fid: items[-HISTORY_PER_FIELD:] for fid, items in out.items()}


def _change_spots(record: dict[str, Any]) -> list[tuple[str, str]]:
    """一个方向改了哪几处：（单元键, 字段），旧方向的单元键为空；停用字段归到并入的字段。"""
    spots = []
    for cf in record["changed_fields"]:
        if not isinstance(cf, dict):
            continue
        fid = fields.canonical(cf.get("field_id"))
        if fid and (str(cf.get("unit_key") or ""), fid) not in spots:
            spots.append((str(cf.get("unit_key") or ""), fid))
    return spots


def multi_history(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """改了不止一处的方向（小变化、三处组合、以前的两轴组合与组合变形）：标题 + 简述，多处方向用来避开。"""
    out = []
    for record in records:
        spots = _change_spots(record)
        if len(spots) < 2:
            continue
        out.append(
            {
                "title": record["title"],
                "fields": [b["aspect"] for b in record["brief"] if isinstance(b, dict)][
                    :4
                ]
                if any(key for key, _ in spots)
                else [fields.label(f) for f in sorted({f for _, f in spots})],
                "brief": [brief_line(b) for b in record["brief"]][:4],
                "status": record["state_text"],
            }
        )
    return out


def _history(
    ctx: Ctx, family_id: str
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    """(方向记录, 覆盖统计, 排除项)：方向记录是做过和提过的全部方向，P05 不能重复其中任何一个。"""
    records = direction_records(ctx, family_id)
    rejected = []
    kinds: Counter[str] = Counter()
    by_field: Counter[str] = Counter()
    by_dim: Counter[str] = Counter()
    by_pair: Counter[str] = Counter()
    for record in records:
        kinds[record["kind"] or record["task_type"] or "legacy"] += 1
        for cf in record["changed_fields"]:
            if not isinstance(cf, dict):
                continue
            fid = fields.canonical(cf.get("field_id")) or str(cf.get("field_id"))
            by_field[fid] += 1
            if _on_unit(cf):
                by_pair[change_aspect({**cf, "field_id": fid})] += 1
            dim = fields.dimension(fid)
            if dim:
                by_dim[fields.dimension_name(dim)] += 1
        statuses = record["asset_statuses"]
        if record["selection"] == "rejected":
            rejected.append(
                {
                    "variant_id": record["variant_id"],
                    "title": record["title"],
                    "brief": record["brief"],
                    "reason": "人工挑选时没选",
                }
            )
        elif statuses and set(statuses) <= {"rejected", "duplicate", "failed"}:
            rejected.append(
                {
                    "variant_id": record["variant_id"],
                    "title": record["title"],
                    "brief": record["brief"],
                    "asset_statuses": statuses,
                }
            )
    coverage = {
        "total_variants": len(records),
        "count_by_kind": dict(kinds),
        "count_by_field": dict(by_field),
        "count_by_dimension": dict(by_dim),
        # 落在单元上的改动按「单元·字段」计（按字段策划与整幅的不在里面）
        "count_by_pair": dict(by_pair),
        "unexplored_fields": [
            fid for fid in fields.variation_field_ids() if fid not in by_field
        ],
    }
    return records, coverage, rejected


def _spec_for_prompt(spec: dict[str, Any]) -> dict[str, Any]:
    out = dict(spec)
    variation = dict(out.get("variation") or {})
    variation.pop("notes", None)
    if variation:
        out["variation"] = variation
    # 主题叙事字段的变化域：去掉把主题锁在原主题内的旧条目（见 theme_scope_free）
    domains = out.get("variable_domains")
    if isinstance(domains, list):
        out["variable_domains"] = [
            {**d, "compatibility": theme_scope_free(d.get("field_id"), d.get("compatibility"))}
            if isinstance(d, dict) and "compatibility" in d
            else d
            for d in domains
        ]
    return out


def _kind_rule(kind: str) -> str:
    if kind == BIG:
        return BIG_RULE
    if kind == COMBO:
        return COMBO_RULE
    if kind == DERIVED:
        return DERIVED_RULE
    return fields.tier_rule(SMALL)


# 系列规则把主题锁在原主题内的旧写法（2026-11-06 前 P04 写的「新增主题应生成新 family_version 并送审」）：
# 主题叙事字段的 compatibility 里含这些词的条目不给 P05，主题大改可以跳出原主题；locked_fields 锁了的字段本来就不进池
THEME_SCOPE_WORDS = ("family_version", "送审", "批准范围", "已批准", "新增主题")


def theme_scope_free(fid: Any, compatibility: Any) -> list[Any]:
    """主题叙事字段的兼容条件里去掉「须送审 / 不得超出已批准范围」这类旧条目；其余字段原样返回。"""
    items = list(compatibility or [])
    if not _is_story({"field_id": fid}):
        return items
    return [c for c in items if not any(w in str(c) for w in THEME_SCOPE_WORDS)]


def _field_for_prompt(
    info: dict[str, Any], kind: str, holiday: bool = False
) -> dict[str, Any]:
    """一处字段给 P05 的样子；holiday（节日图）时主题叙事字段的 big_change 换成同一节日里换的 holiday_change。"""
    out = {
        k: info[k]
        for k in (
            "field_id",
            "field",
            "label",
            "dimension",
            "current",
            "options",
            "compatibility",
            "layout_change",
        )
        if k in info
    }
    fid = info["field_id"]
    if "compatibility" in out:
        out["compatibility"] = theme_scope_free(fid, out["compatibility"])
    # 小变化、三处组合里的字段：怎么改才一眼看得出；单字段大改与二次大变化：怎么大改（绘制技法换画法大类）
    if kind in (SMALL, COMBO) and fields.small_change(fid):
        out["small_change"] = fields.small_change(fid)
    if kind in (BIG, DERIVED) and fields.big_change(fid):
        out["big_change"] = (
            holiday and fields.holiday_change(fid)
        ) or fields.big_change(fid)
    if fields.change_forms(fid):
        out["change_forms"] = fields.change_forms(fid)
    return out


def _spot_key(item: dict[str, Any]) -> str:
    """槽位里一处的键：按单元策划的是 pair_id（「U01:D09」），按字段策划的是字段号。"""
    return str(item.get("pair_id") or item["field_id"])


def _slot_for_prompt(slot: dict[str, Any], holiday: bool = False) -> dict[str, Any]:
    """槽位给 P05：fields 每项是一处；按单元策划的另带 unit_id 与单元信息（unit_id 为 canvas 的改整幅）。

    换主体那处另带 swap_to（P14 清单分给这一处的新主体）或 swap_avoid（清单不够时要避开的主体）；
    换画法那处（单字段大改 / 二次大变化里的绘制技法）另带 technique_to（换画法清单分给它的画法大类）与
    technique_spare（没分出去的备选）；改整体配色那处另带 palette_to（配色基调清单分给它的色彩基调）与 palette_spare；
    二次大变化的槽位另带 base（底图是哪个小变化、改了什么）。
    既有角色单元的强制换主体接在 fields 最后，带 forced 与 drop_traits（原角色的标志性特征，新主体都不能带）；
    中文文字单元的强制改写（改成英文）同样接在最后，带 forced 与 chinese_text（原文）。
    holiday（节日图）时主题叙事字段的 big_change 是同一节日里换的 holiday_change。"""
    swaps = slot.get("swaps") or {}
    technique = slot.get("technique") or {}
    palette = slot.get("palette") or {}

    def spot(item: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        extra = dict(swaps.get(_spot_key(item), {}))
        if technique and _is_technique(item):
            extra.update(technique)
        if palette and _is_palette(item):
            extra.update(palette)
        return {**body, **extra}

    forced = [
        spot(
            p,
            {
                "unit_id": p["unit_id"],
                "unit": subjects.unit_for_prompt(p),
                **_field_for_prompt(p, slot["kind"], holiday),
                "forced": True,
                **(
                    {"drop_traits": p["known"]["evidence"]}
                    if (p.get("known") or {}).get("evidence")
                    else {}
                ),
                **(
                    {"chinese_text": p["chinese_text"]} if p.get("chinese_text") else {}
                ),
            },
        )
        for p in slot.get("forced") or []
    ]

    if slot.get("pairs"):
        out = {
            "slot_id": slot["slot_id"],
            "fields": [
                spot(
                    p,
                    {
                        "unit_id": p["unit_id"],
                        "unit": subjects.unit_for_prompt(p),
                        **_field_for_prompt(p, slot["kind"], holiday),
                    },
                )
                for p in slot["pairs"]
            ]
            + forced,
        }
    else:
        out = {
            "slot_id": slot["slot_id"],
            "fields": [
                spot(f, _field_for_prompt(f, slot["kind"], holiday))
                for f in slot["fields"]
            ]
            + forced,
        }
    if slot.get("base"):
        out["base"] = base_for_prompt(slot["base"])
    if slot.get("coverage"):
        out["coverage"] = coverage_for_prompt(slot["coverage"])
    if slot.get("theme_bound"):
        out["theme_bound"] = slot["theme_bound"]
    return out


def richness_for_prompt(richness: dict[str, Any] | None) -> dict[str, Any] | None:
    """给 P05 的画面丰富度（plan.richness 开着、按单元策划时才有）：档位、看得见的单元个数。"""
    if not richness or richness.get("count") is None:
        return None
    return {
        "level": richness["level"],
        "label": richness["label"],
        "visible_units": richness["count"],
    }


def _group_input(
    group: dict[str, Any],
    by_field: dict[str, list[dict[str, str]]],
    multi: list[dict[str, Any]],
    richness: dict[str, Any] | None = None,
    locks: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(plan_group, completed_plan_index)：这一组的槽位（每个槽位要改的字段）与规则，以及这些字段上做过的方向；
    给了画面丰富度时 plan_group 另带 richness（主体少的图加东西要撑起画面，丰富的图删元素让主次更清楚）。
    locks（S02H，locks.for_analysis）：节日图另带 holiday_lock，有中文字另带 chinese_text；都没有时逐字不变。"""
    kind = group["kind"]
    holiday = (locks or {}).get(locksmod.HOLIDAY)
    chinese = (locks or {}).get(locksmod.CHINESE) or []
    plan_group: dict[str, Any] = {
        "kind": kind,
        "kind_label": KIND_LABELS[kind],
        "fields_per_slot": FIELDS_PER_KIND[kind],
        "rule": _kind_rule(kind),
        "slots": [_slot_for_prompt(s, bool(holiday)) for s in group["slots"]],
    }
    picture = richness_for_prompt(richness)
    if picture:
        plan_group["richness"] = picture
    if kind == SMALL:
        plan_group["composition_lock"] = fields.COMPOSITION_LOCK
    covered = [s["coverage"] for s in group["slots"] if s.get("coverage")]
    if covered:
        plan_group["coverage_rule"] = COVERAGE_RULE
        plan_group["coverage"] = {"min_ratio": covered[0]["min_ratio"]}
    if any(
        p.get("forced") == FORCED_KNOWN
        for s in group["slots"]
        for p in s.get("forced") or []
    ):
        plan_group["forced_rule"] = FORCED_RULE
    if any(s.get("theme_bound") for s in group["slots"]):
        plan_group["theme_rule"] = THEME_RULE
    if holiday:
        plan_group["holiday_lock"] = {
            "name": holiday["name"],
            "name_en": holiday["name_en"],
            "rule": HOLIDAY_RULE,
        }
    if chinese:
        plan_group["chinese_text"] = {
            "texts": [
                {"text": t["text"], "where": t.get("where") or ""} for t in chinese
            ],
            "rule": CHINESE_RULE,
        }
    # 强制改写的文字（D49）也算：要带文案库；覆盖池里的字段只算进文案库，不进 fields_done（锚点才要避开做过的）
    fids = dict.fromkeys(
        f
        for s in group["slots"]
        for f in [*s["field_ids"], *(p["field_id"] for p in s.get("forced") or [])]
    )
    cover_fids = dict.fromkeys(
        fid
        for s in group["slots"]
        for c in (s.get("coverage") or {}).get("units") or []
        for fid in c["fields"]
    )
    # 有中文字的图：中文换成英文要照文案库写，没对上单元（没有强制 D49）时也带上
    bank_fids = {**fids, **cover_fids, **({REWRITE_FIELD: None} if chinese else {})}
    bank = fields.text_bank_for_prompt(bank_fids)
    if bank:
        plan_group["text_bank"] = bank
    index: dict[str, Any] = {"fields_done": {f: by_field.get(f, []) for f in fids}}
    if kind not in (BIG, DERIVED):
        index["combos_done"] = multi
    return plan_group, index


def _fit_task(task: dict[str, Any], slot: dict[str, Any]) -> str | None:
    """按槽位核对改动；不合格返回丢弃原因。

    槽位里的每处都要改（缺一处就丢弃，slot_mismatch），写成停用字段的按并入的字段算；多写的改动：小变化丢掉，
    单字段大改和三处组合改记为联动改动。按单元策划的槽位每处按（unit_id, 字段）核对：没写 unit_id、而这个字段在
    槽位里只有一处时按字段对上；对上的改动补上单元信息（unit_id / unit_key / unit_name / unit_en），槽位里标了
    layout_change 的那处也带上（出图与质检知道这处可以调整布局）。
    槽位带 forced（既有角色单元、中文文字单元）时先把这几处强制改动挑出来，少一处就丢弃（既有角色少了是
    known_not_swapped，只少了中文字那处是 chinese_text_left），对上的接在 changed_fields 最后（标 forced），
    另写 originalize 给 P06 / P07（中文字那几处带 reason chinese_text）。
    """
    forced = slot.get("forced") or []
    taken: list[dict[str, Any]] = []
    if forced:
        rest, found = _take_forced(task, slot, forced)
        if found is None:
            missing = _forced_missing(task, slot, forced)
            if all(p.get("forced") == FORCED_CHINESE for p in missing):
                return CHINESE_TEXT_LEFT
            return "known_not_swapped"
        taken = found
        task["changed_fields"] = rest
    reason = _fit_spots(task, slot)
    if reason:
        # 丢弃记录里照旧看得到这个方向写了什么
        task["changed_fields"] = list(task.get("changed_fields") or []) + taken
        return reason
    if taken:
        task["changed_fields"] += taken
        task["originalize"] = [
            {
                "unit_id": cf["unit_id"],
                "unit_name": cf["unit_name"],
                # character / object 换主体，text 整段改写文字
                "kind": p["unit_kind"],
                "field_id": p["field_id"],
                **({"unit_en": cf["unit_en"]} if cf.get("unit_en") else {}),
                "to": clip(plain(cf.get("to")), CURRENT_CHARS),
                **(
                    {"drop_traits": p["known"]["evidence"]}
                    if (p.get("known") or {}).get("evidence")
                    else {}
                ),
                # 中文字改英文（S02H）：P06 照它把那段中文整段换成 to 写的英文，提示词里不写原来的汉字
                **(
                    {"reason": p["forced"]} if p.get("forced") == FORCED_CHINESE else {}
                ),
            }
            for cf, p in zip(taken, forced)
        ]
    return None


def _forced_missing(
    task: dict[str, Any], slot: dict[str, Any], forced: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """强制改动里方向没写的那几处（_take_forced 对不上时用来分丢弃原因）。"""
    missing = []
    for p in forced:
        _, found = _take_forced(task, slot, [p])
        if found is None:
            missing.append(p)
    return missing or list(forced)


def _take_forced(
    task: dict[str, Any], slot: dict[str, Any], forced: list[dict[str, Any]]
) -> tuple[list[Any], list[dict[str, Any]] | None]:
    """(剩下的改动, 按 forced 顺序对上的强制改动)；有一处没写时第二项为 None。

    按 unit_id + 字段对；没写 unit_id 的那处：这个字段只有一处强制、槽位里其余几处又没有这个字段时算它的。"""
    want = {p["unit_id"]: p for p in forced}
    regular = [f for f, _ in _slot_spots(slot)]
    forced_fields = [p["field_id"] for p in forced]
    loose = {
        f: next(p for p in forced if p["field_id"] == f)
        for f in forced_fields
        if forced_fields.count(f) == 1 and f not in regular
    }
    got: dict[str, dict[str, Any]] = {}
    rest: list[Any] = []
    for cf in task.get("changed_fields") or []:
        fid = (
            fields.canonical(cf.get("field_id")) or cf.get("field_id")
            if isinstance(cf, dict)
            else None
        )
        uid = str(cf.get("unit_id") or "") if isinstance(cf, dict) else ""
        target = want.get(uid)
        if target is not None and fid == target["field_id"] and uid not in got:
            got[uid] = cf
        elif not uid and fid in loose and loose[fid]["unit_id"] not in got:
            got[loose[fid]["unit_id"]] = cf
        else:
            rest.append(cf)
    if len(got) < len(forced):
        return rest, None
    taken = []
    for p in forced:
        cf = got[p["unit_id"]]
        item = {
            **cf,
            "field_id": p["field_id"],
            "unit_id": p["unit_id"],
            "unit_key": p["unit_key"],
            "unit_name": p["unit_name"],
            "forced": p["forced"],
        }
        if p["unit_en"]:
            item["unit_en"] = p["unit_en"]
        taken.append(item)
    return rest, taken


def _slot_spots(slot: dict[str, Any]) -> list[tuple[str, str]]:
    """槽位里挑出来的几处（不含 forced）：[(字段, unit_id)]，按字段策划的 unit_id 为空。"""
    if slot.get("pairs"):
        return [(p["field_id"], p["unit_id"]) for p in slot["pairs"]]
    return [(f, "") for f in slot["field_ids"]]


def _fit_spots(task: dict[str, Any], slot: dict[str, Any]) -> str | None:
    """_fit_task 里核对槽位挑出来的几处（见 _fit_task）。"""
    if slot.get("pairs"):
        wanted = [(p["unit_id"], p["field_id"]) for p in slot["pairs"]]
        by_key = dict(zip(wanted, slot["pairs"]))
        layout = {k for k, p in by_key.items() if p.get("layout_change")}
    else:
        wanted = [("", f) for f in slot["field_ids"]]
        by_key = {}
        layout = {
            ("", f["field_id"])
            for f in slot.get("fields") or []
            if f.get("layout_change")
        }
    slot_fids = [f for _, f in wanted]
    picked: dict[tuple[str, str], dict[str, Any]] = {}
    extra: list[dict[str, Any]] = []
    for cf in task.get("changed_fields") or []:
        if not isinstance(cf, dict) or not cf.get("field_id"):
            continue
        fid = fields.canonical(cf["field_id"]) or cf["field_id"]
        key = (str(cf.get("unit_id") or "") if by_key else "", fid)
        if key not in wanted and not cf.get("unit_id") and slot_fids.count(fid) == 1:
            key = wanted[slot_fids.index(fid)]
        if key in wanted and key not in picked:
            picked[key] = {**cf, "field_id": fid}
        else:
            extra.append(cf)
    if len(picked) < len(wanted):
        return "slot_mismatch"
    task["changed_fields"] = []
    for key in wanted:
        cf = picked[key]
        pair = by_key.get(key)
        if pair is not None:
            cf = {
                **cf,
                "unit_id": pair["unit_id"],
                "unit_key": pair["unit_key"],
                "unit_name": pair["unit_name"],
            }
            if pair["unit_en"]:
                cf["unit_en"] = pair["unit_en"]
        if key in layout:
            cf["layout_change"] = True
        task["changed_fields"].append(cf)
    cover = slot.get("coverage")
    if cover:
        extra, reason = _fit_coverage(task, cover, extra)
        if reason:
            return reason
    else:
        task.pop("unchanged", None)
    if extra:
        task["extra_fields_dropped"] = [cf.get("field_id") for cf in extra]
        if slot["kind"] != SMALL:
            task["coupled_changes"] = list(task.get("coupled_changes") or []) + [
                f"{fields.label(cf.get('field_id'))}随之改成：{plain(cf.get('to'))}"
                for cf in extra
            ]
    return None


def _fit_coverage(
    task: dict[str, Any], cover: dict[str, Any], extra: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], str | None]:
    """锚点之外的改动里落在覆盖池上的（unit_id + 字段对得上）收下、标 coverage 并补单元信息，接在锚点后面；
    同一个单元同一个字段只收第一条。unchanged 只留覆盖池里没改到的单元。被改到的单元不足 need 时返回 low_coverage。
    返回 (剩下的改动, 丢弃原因)。"""
    allowed = {
        (c["unit_id"], fid): (c, pair)
        for c in cover["units"]
        for fid, pair in c["fields"].items()
    }
    rest: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    covered: list[dict[str, Any]] = []
    for cf in extra:
        fid = fields.canonical(cf.get("field_id")) or cf.get("field_id")
        key = (str(cf.get("unit_id") or ""), fid)
        hit = allowed.get(key)
        if hit is None or key in seen:
            rest.append(cf)
            continue
        seen.add(key)
        unit, pair = hit
        item = {
            **cf,
            "field_id": fid,
            "unit_id": unit["unit_id"],
            "unit_key": unit["unit_key"],
            "unit_name": unit["unit_name"],
            "coverage": True,
        }
        if unit["unit_en"]:
            item["unit_en"] = unit["unit_en"]
        if pair.get("layout_change"):
            item["layout_change"] = True
        covered.append(item)
    changed_units = {cf["unit_id"] for cf in covered}
    names = {c["unit_id"]: c["unit_name"] for c in cover["units"]}
    unchanged: list[dict[str, Any]] = []
    for item in task.get("unchanged") or []:
        if not isinstance(item, dict):
            continue
        uid = str(item.get("unit_id") or "")
        if uid in names and uid not in changed_units and uid not in {u["unit_id"] for u in unchanged}:
            unchanged.append(
                {
                    "unit_id": uid,
                    "unit_name": names[uid],
                    "reason": clip(plain(item.get("reason")), KEEP_CHARS * 2),
                }
            )
    task["changed_fields"] = list(task["changed_fields"]) + covered
    task["unchanged"] = unchanged
    task["coverage"] = {
        "units": len(cover["units"]),
        "changed": len(changed_units),
        "need": cover["need"],
        "unchanged": len(unchanged),
    }
    if len(changed_units) < cover["need"]:
        return rest, LOW_COVERAGE
    return rest, None


def clean_hint(hint: str | None) -> str | None:
    """人对这一轮的要求：去掉首尾空白，空的当没有；超长报错。"""
    text = " ".join((hint or "").split())
    if len(text) > HINT_CHARS:
        raise StageError(f"这一轮的要求最多 {HINT_CHARS} 个字，现在 {len(text)} 个")
    return text or None


def _retire_stale_batches(conn, family_id: str, family_version: int) -> list[str]:
    """系列有了新版本：旧版本上还没人挑的候选作废（没出过图，直接删掉，不占计划指纹）。"""
    stale = [
        r["batch_id"]
        for r in conn.execute(
            "SELECT batch_id FROM batches WHERE family_id = ? AND status = 'proposed' AND family_version != ?",
            (family_id, family_version),
        ).fetchall()
    ]
    for batch_id in stale:
        conn.execute("DELETE FROM variants WHERE batch_id = ?", (batch_id,))
        conn.execute(
            "UPDATE batches SET status = 'superseded', updated_at = ? WHERE batch_id = ?",
            (now_iso(), batch_id),
        )
        conn.execute(
            "UPDATE reviews SET status = 'dismissed', note = '系列有了新版本，这批候选作废'"
            " WHERE subject_type = 'plan_selection' AND subject_id = ? AND status = 'open'",
            (batch_id,),
        )
        log_event(conn, batch_id, "batch_superseded", {"family_id": family_id})
    return stale


def _group_name(group: dict[str, Any]) -> str:
    """「小变化 S5–S8」：这一组是哪类、哪几个槽位（策划没出来时卡片上写）。"""
    ids = [s["slot_id"] for s in group["slots"]]
    span = ids[0] if len(ids) == 1 else f"{ids[0]}–{ids[-1]}"
    return f"{KIND_LABELS[group['kind']]} {span}"


def _field_usage(
    records: list[dict[str, Any]],
) -> tuple[Counter[str], set[frozenset]]:
    """按字段算的历史（按字段策划与单字段大改用）：每个字段改过几次、做过的字段组合。"""
    used: Counter[str] = Counter()
    done: set[frozenset] = set()
    for record in records:
        fids = {
            fields.canonical(cf.get("field_id"))
            for cf in record["changed_fields"]
            if isinstance(cf, dict)
        } - {None}
        used.update(fids)
        if fids:
            done.add(frozenset(fids))
    return used, done


def _unit_record(slots: dict[str, Any]) -> dict[str, Any]:
    """批次 plan_json 里记下这一轮按什么策划：按单元时带挑中的「单元:字段」与当时的单元清单，按字段时带原因。"""
    if slots["mode"] != subjects.UNIT_MODE:
        return {"plan_unit": slots["mode"], "unit_reason": slots["reason"]}
    return {
        "plan_unit": slots["mode"],
        "slot_pairs": {
            s["slot_id"]: [p["pair_id"] for p in s["pairs"]]
            for s in slots["slots"]
            if s.get("pairs")
        },
        "units": subjects.unit_overview(slots["units"]),
    }


# ---------------------------------------------------------------- 换主体清单（P14）

SWAP_PROMPT = "P14"
# 旧画面档案（2026-11-06 前的 P13）没标单元大类时给 P14 的占位：按现状与画面判断
CATEGORY_UNKNOWN = "未标注：按 current 和 reference_profile 里这个单元的样子判断它是人物、动物、拟人物件还是哪类物件"
# 每个单元比要换的次数多要几个，去掉和历史重复的之后还够分
SWAP_SPARE = 3
SWAP_NAME_CHARS = 24
SWAP_TEXT_CHARS = 120
# 组单元的新主体按成员一一列：每多一个成员，名字多 6 字、英文与特征多 40 字（12 个角色的群像截短了 P05 对不上成员）
SWAP_NAME_PER_MEMBER = 6
SWAP_TEXT_PER_MEMBER = 40


def swap_limits(item: dict[str, Any]) -> tuple[int, int]:
    """换主体清单里一个候选的（名字, 英文 / 特征）字数上限，按这个单元的成员数放宽。"""
    extra = max(0, len(item.get("members") or []) - 1)
    return (
        SWAP_NAME_CHARS + SWAP_NAME_PER_MEMBER * extra,
        SWAP_TEXT_CHARS + SWAP_TEXT_PER_MEMBER * extra,
    )


def swap_spots(slot_list: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """这一轮要换主体的单元：{单元键: {item: 第一处的组合 / 字段, spots: [(槽位, 处的键)]}}，按槽位顺序
    （小变化在前、三处组合在后，清单先分给小变化）；按字段策划（没有单元）时只有一个键 D09（全部主体一起换）。
    既有角色单元的强制换主体（slot["forced"] 里的 D09，三类槽位都有）另记一项，item 带 forced；
    强制改写的文字（D49）不要 P14 清单，由 P05 照 text_bank 写。"""
    out: dict[str, dict[str, Any]] = {}
    for slot in slot_list:
        items = (
            [i for i in slot.get("pairs") or slot["fields"] if _is_swap(i)]
            if slot["kind"] in (SMALL, COMBO)
            else []
        )
        forced = [p for p in slot.get("forced") or [] if _is_swap(p)]
        for item in items + forced:
            key = str(item.get("unit_key") or SWAP_FIELD)
            entry = out.setdefault(key, {"item": item, "spots": []})
            entry["spots"].append((slot, _spot_key(item)))
    return out


def known_cast_count(ctx: Ctx) -> int:
    """plan.known_cast_count：每个既有角色单元一轮要几套原创主体（缺省 6），方向之间轮流用。"""
    return max(1, _count_setting(ctx, "plan.known_cast_count", 6))


def swaps_done(records: list[dict[str, Any]]) -> dict[str, list[dict[str, str]]]:
    """系列做过和提过的换主体：{单元键: [{to, status}]}；没有单元的旧方向记在 D09 下，对每个单元都要避开。"""
    out: dict[str, list[dict[str, str]]] = {}
    for record in records:
        briefs = _brief_to(record)
        for cf in record["changed_fields"]:
            if not isinstance(cf, dict):
                continue
            if fields.canonical(cf.get("field_id")) != SWAP_FIELD:
                continue
            to = briefs.get(_change_key(cf)) or cf.get("to")
            if not plain(to):
                continue
            out.setdefault(str(cf.get("unit_key") or SWAP_FIELD), []).append(
                {"to": clip(to, HISTORY_TO_CHARS), "status": record["state_text"]}
            )
    return out


def _past_swaps(
    key: str, done: dict[str, list[dict[str, str]]]
) -> list[dict[str, str]]:
    past = list(done.get(key, []))
    if key != SWAP_FIELD:
        past += done.get(SWAP_FIELD, [])
    return past[-HISTORY_PER_FIELD * 2 :]


def _swap_unit_input(
    key: str,
    entry: dict[str, Any],
    done: dict[str, list[dict[str, str]]],
    casts: int,
) -> dict[str, Any]:
    """给 P14 的一个单元。既有角色单元只要 casts 套（方向之间轮流用），另带 known_character（出处与标志性特征）。"""
    item = entry["item"]
    known = item.get("known") if item.get("forced") else None
    spots = len(entry["spots"])
    return {
        "unit_id": str(item.get("unit_id") or SWAP_FIELD),
        "name": item.get("unit_name") or "画面里的全部主体",
        "kind": item.get("unit_kind") or "character",
        # 大类：候选只在同一大类里换；旧画面档案没标注时让 P14 按现状和画面自己判断
        "category": item.get("category") or CATEGORY_UNKNOWN,
        # 主题绑定：这个单元本身属于某个主题 / 季节 / 节日 / 题材时，候选也要是这个主题里的东西
        **({"theme_tie": list(item["theme_tie"])} if item.get("theme_tie") else {}),
        "members": item.get("members") or [],
        "current": clip(item.get("current"), CURRENT_CHARS),
        "need": (min(spots, casts) if item.get("forced") else spots) + SWAP_SPARE,
        "done": _past_swaps(key, done),
        **({"known_character": dict(known)} if known else {}),
    }


def _validate_p14(unit_ids: list[str]) -> Callable[[dict[str, Any]], list[str]]:
    def check(result: dict[str, Any]) -> list[str]:
        got = {
            str(u.get("unit_id"))
            for u in result.get("units") or []
            if isinstance(u, dict) and u.get("candidates")
        }
        missing = [u for u in unit_ids if u not in got]
        if missing:
            return [
                f"$.result.units 缺单元 {missing}：每个要换的单元都要给一份不为空的清单"
            ]
        return []

    return check


def _taken(name: str, avoid: set[str]) -> bool:
    """新主体和要避开的重复：规范化后相同，或被做过的换法整个包含（做过「三只北极熊」就不再给「北极熊」）。"""
    return any(name == a or (len(name) >= 2 and name in a) for a in avoid if a)


def assign_swaps(
    ctx: Ctx,
    fam: dict[str, Any],
    batch_id: str,
    slot_list: list[dict[str, Any]],
    records: list[dict[str, Any]],
    profile: dict[str, Any],
    hint: str | None,
) -> dict[str, Any]:
    """调一次 P14，给每个要换主体的单元一份互不相同、没做过的新主体，按槽位顺序分到每个换主体的处
    （写进槽位的 swaps：{处的键: {swap_to}}）；清单不够的处写 swap_avoid（本批已分出去的和做过的），由 P05 自己换。
    既有角色单元的强制换主体只要 plan.known_cast_count 套，按槽位顺序轮流分（一轮里同一套会用在几个方向上）。

    返回 {roster: {单元键: [名字]}, assigned, short, error}；P14 失败只记 error，P05 照常写（同批去重兜底）。"""
    spots = swap_spots(slot_list)
    if not spots:
        return {}
    done = swaps_done(records)
    casts = known_cast_count(ctx)
    units = [
        _swap_unit_input(key, entry, done, casts) for key, entry in spots.items()
    ]
    spec = fam["spec"]
    candidates: dict[str, list[dict[str, Any]]] = {}
    error = None
    try:
        out = llm.run_stage(
            ctx,
            SWAP_PROMPT,
            scope_id=f"plan:{batch_id}:swap",
            job_id=f"batch:{batch_id}",
            variables={
                "swap_units": units,
                "reference_profile": profile,
                "family_rules": {
                    k: spec.get(k)
                    for k in ("positioning", "preserve", "exclude")
                    if spec.get(k)
                },
                "user_direction_request": hint or NO_REQUEST,
            },
            extra_validate=_validate_p14([u["unit_id"] for u in units]),
        )
        for unit in out.result.get("units") or []:
            if isinstance(unit, dict):
                candidates[str(unit.get("unit_id"))] = [
                    c for c in unit.get("candidates") or [] if isinstance(c, dict)
                ]
    except (StageError, llm.LLMError, ConfigError) as exc:
        error = f"{type(exc).__name__}：{exc}"[:300]
    roster: dict[str, list[str]] = {}
    assigned = short = 0
    for (key, entry), unit in zip(spots.items(), units):
        avoid = {normalize_phrase(p["to"]) for p in unit["done"]}
        picked: list[dict[str, Any]] = []
        name_chars, text_chars = swap_limits(entry["item"])
        for cand in candidates.get(unit["unit_id"], []):
            name = clip(plain(cand.get("name")), name_chars)
            norm = normalize_phrase(name)
            if not norm or _taken(norm, avoid):
                continue
            avoid.add(norm)
            picked.append(
                {
                    "name": name,
                    "en": clip(plain(cand.get("en")), text_chars),
                    "features": clip(plain(cand.get("features")), text_chars),
                }
            )
        rotate = bool(entry["item"].get("forced"))
        if rotate:
            # 备用的只拿来和做过的去重：轮流用的只有 casts 套
            picked = picked[:casts]
        roster[key] = [p["name"] for p in picked]
        avoid_names = roster[key] + [p["to"] for p in unit["done"]]
        for i, (slot, spot) in enumerate(entry["spots"]):
            swaps = slot.setdefault("swaps", {})
            if picked and (rotate or i < len(picked)):
                swaps[spot] = {"swap_to": picked[i % len(picked)]}
                assigned += 1
            else:
                swaps[spot] = {"swap_avoid": avoid_names[: HISTORY_PER_FIELD * 2]}
                short += 1
    return {"roster": roster, "assigned": assigned, "short": short, "error": error}


def _swap_key(task: dict[str, Any], slot: dict[str, Any]) -> list[tuple[str, str]]:
    """一个方向里换主体换成了谁：[(单元键, 规范化的新主体)]；照清单换的按清单名字算，没照的按简述算。

    既有角色单元的强制换主体不算：几套原创主体本来就在方向之间轮流用。"""
    briefs = _brief_to(task)
    swaps = slot.get("swaps") or {}
    out = []
    for cf in task.get("changed_fields") or []:
        if not isinstance(cf, dict) or cf.get("field_id") != SWAP_FIELD:
            continue
        if cf.get("forced"):
            continue
        spot = f"{cf['unit_id']}:{SWAP_FIELD}" if cf.get("unit_id") else SWAP_FIELD
        to = normalize_phrase(briefs.get(_change_key(cf)) or cf.get("to"))
        target = (swaps.get(spot) or {}).get("swap_to") or {}
        name = normalize_phrase(target.get("name"))
        if name and name in normalize_phrase(cf.get("to")) + to:
            to = name
        out.append((str(cf.get("unit_key") or SWAP_FIELD), to))
    return out


def _off_roster(task: dict[str, Any], slot: dict[str, Any]) -> list[str]:
    """没照清单换的处：清单分给它的名字在改成的样子里找不到。"""
    swaps = slot.get("swaps") or {}
    out = []
    for cf in task.get("changed_fields") or []:
        if not isinstance(cf, dict) or cf.get("field_id") != SWAP_FIELD:
            continue
        spot = f"{cf['unit_id']}:{SWAP_FIELD}" if cf.get("unit_id") else SWAP_FIELD
        target = (swaps.get(spot) or {}).get("swap_to") or {}
        name = normalize_phrase(target.get("name"))
        text = normalize_phrase(cf.get("to")) + normalize_phrase(
            _brief_to(task).get(_change_key(cf))
        )
        if name and name not in text:
            out.append(target.get("name"))
    return out


# ---------------------------------------------------------------- 换画法清单（绘制技法的画法大类）

# 每个换画法的槽位另给几种没分出去的画法当备选：分到的和原图同类、或明显不配这张图的题材时从里面挑
TECHNIQUE_SPARE = 6


def _family_keys(name: Any) -> list[str]:
    """画法大类的关键词：括号前的部分按「/」拆开再规范化（「丝网印刷 / 孔版（Risograph）」→ 丝网印刷、孔版）。"""
    head = re.split(r"[（(]", plain(name))[0]
    return [k for k in (normalize_phrase(p) for p in head.split("/")) if k]


def families_in(text: Any, families: list[str]) -> list[str]:
    """文字里提到的画法大类（按关键词认，families 顺序）。"""
    norm = normalize_phrase(plain(text))
    if not norm:
        return []
    return [f for f in families if any(k in norm for k in _family_keys(f))]


def techniques_done(records: list[dict[str, Any]]) -> Counter[str]:
    """系列做过和提过的换画法：{画法大类: 次数}。单字段大改 / 二次大变化里的绘制技法：记了 technique 的按它，
    以前的按简述认、认不出再按改成的样子认（三处组合里是同一画法大类内的调整，不算）。"""
    families = fields.technique_families()
    done: Counter[str] = Counter()
    for record in records:
        if record.get("kind") == COMBO or record.get("task_type") == SMALL:
            continue
        if record.get("technique") in families:
            done[record["technique"]] += 1
            continue
        briefs = _brief_to(record)
        for cf in record["changed_fields"]:
            if not isinstance(cf, dict) or not _is_technique(cf):
                continue
            hits = families_in(briefs.get(_change_key(cf)), families) or families_in(
                cf.get("to"), families
            )
            done.update(set(hits))
    return done


def _reference_families(
    profile: dict[str, Any] | None, families: list[str]
) -> set[str]:
    """原图同类的画法大类：画面档案 style 里写到的画法，不分给换画法的槽位。"""
    style = (profile or {}).get("style")
    if isinstance(style, dict):
        text = " ".join(plain(v) for v in style.values())
    else:
        text = plain(style)
    return set(families_in(text, families))


def assign_techniques(
    slot_list: list[dict[str, Any]],
    records: list[dict[str, Any]],
    profile: dict[str, Any] | None,
    seed: str,
) -> dict[str, Any]:
    """给换画法的槽位（单字段大改 / 二次大变化里只改绘制技法的）各分一种互不相同的画法大类，写进槽位的
    technique：{technique_to, technique_spare}。原图同类的不分；没做过的先分（按种子打乱），做过的按次数少的
    排在后面；槽位比画法多时多出来的不分（P05 自己挑、同批去重兜底）。

    返回 {assigned: {槽位: 画法}, spare, reference}；没有这类槽位时返回 {}。"""
    targets = [
        s
        for s in slot_list
        if s["kind"] in (BIG, DERIVED)
        and len(s["fields"]) == 1
        and _is_technique(s["fields"][0])
    ]
    families = fields.technique_families()
    if not targets or not families:
        return {}
    reference = _reference_families(profile, families)
    done = techniques_done(records)
    fresh = [f for f in families if f not in reference and not done[f]]
    random.Random(seed).shuffle(fresh)
    tried = sorted(
        (f for f in families if f not in reference and done[f]), key=lambda f: done[f]
    )
    order = fresh + tried
    assigned = {s["slot_id"]: f for s, f in zip(targets, order)}
    taken = set(assigned.values())
    spare = [f for f in order if f not in taken][:TECHNIQUE_SPARE]
    for slot in targets:
        info: dict[str, Any] = {"technique_spare": spare}
        if slot["slot_id"] in assigned:
            info = {"technique_to": assigned[slot["slot_id"]], **info}
        slot["technique"] = info
    return {"assigned": assigned, "spare": spare, "reference": sorted(reference)}


def chosen_technique(task: dict[str, Any], slot: dict[str, Any]) -> str | None:
    """这个方向换成了哪种画法大类：提到了清单分给它的就算它，否则按简述、再按改成的样子认；认不出为 None。"""
    families = fields.technique_families()
    target = (slot.get("technique") or {}).get("technique_to")
    briefs = _brief_to(task)
    for cf in task.get("changed_fields") or []:
        if not isinstance(cf, dict) or not _is_technique(cf):
            continue
        texts = [briefs.get(_change_key(cf)), cf.get("to")]
        if target and any(families_in(t, [target]) for t in texts):
            return target
        for text in texts:
            hits = families_in(text, families)
            if hits:
                return hits[0]
    return None


def technique_guard() -> tuple[
    Callable[[dict[str, Any], dict[str, Any]], str | None], list[dict[str, Any]]
]:
    """同一批换画法去重：返回 (check, off_roster)。check(task, slot) 只看单字段大改与二次大变化，认出画法后记进
    task.technique；和本批已收下的同一种时返回 duplicate_technique（后出来的丢掉）；没照清单换的记进 off_roster。"""
    seen: set[str] = set()
    off_roster: list[dict[str, Any]] = []

    def check(task: dict[str, Any], slot: dict[str, Any]) -> str | None:
        if slot["kind"] not in (BIG, DERIVED):
            return None
        name = chosen_technique(task, slot)
        if not name:
            return None
        if name in seen:
            return "duplicate_technique"
        seen.add(name)
        task["technique"] = name
        target = (slot.get("technique") or {}).get("technique_to")
        if target and name != target:
            off_roster.append(
                {"slot_id": slot["slot_id"], "technique_to": target, "chosen": name}
            )
        return None

    return check, off_roster


def _technique_record(
    info: dict[str, Any], off_roster: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """批次里记下的换画法清单：分给了谁、备选、原图同类的、没照清单换的；这一批没有换画法的槽位时为 None。"""
    if not info:
        return None
    return {**info, "off_roster": off_roster}


# ---------------------------------------------------------------- 配色基调清单（整体配色的色彩基调）

# 每处改整体配色的另给几种没分出去的基调当备选：分到的和原图同基调、或明显不配这个方向的构思时从里面挑
PALETTE_SPARE = 6


def palettes_done(records: list[dict[str, Any]]) -> Counter[str]:
    """系列做过和提过的色彩基调：{基调: 次数}。记了 palette 的按它，以前的按简述、认不出再按改成的样子认。"""
    tones = fields.palette_families()
    done: Counter[str] = Counter()
    for record in records:
        if record.get("palette") in tones:
            done[record["palette"]] += 1
            continue
        briefs = _brief_to(record)
        for cf in record["changed_fields"]:
            if not isinstance(cf, dict) or not _is_palette(cf):
                continue
            hits = families_in(briefs.get(_change_key(cf)), tones) or families_in(
                cf.get("to"), tones
            )
            done.update(set(hits))
    return done


def _reference_palettes(profile: dict[str, Any] | None, tones: list[str]) -> set[str]:
    """原图同基调的：画面档案 palette 里写到的基调，不分给改整体配色的处。"""
    palette = (profile or {}).get("palette")
    if isinstance(palette, dict):
        text = " ".join(plain(v) for v in palette.values())
    else:
        text = plain(palette)
    return set(families_in(text, tones))


def _palette_slots(slot_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """改整体配色的槽位：单字段大改与二次大变化（整套换基调）排在前面先分，其次三处组合、小变化。"""
    rank = {BIG: 0, DERIVED: 0, COMBO: 1, SMALL: 2}
    targets = [
        s for s in slot_list if any(_is_palette(f) for f in s.get("fields") or [])
    ]
    return sorted(targets, key=lambda s: rank.get(s["kind"], 3))


def assign_palettes(
    slot_list: list[dict[str, Any]],
    records: list[dict[str, Any]],
    profile: dict[str, Any] | None,
    seed: str,
) -> dict[str, Any]:
    """给整批改整体配色的槽位各分一种互不相同的色彩基调，写进槽位的 palette：{palette_to, palette_spare}。原图
    同基调的不分；没做过的先分（按种子打乱），做过的按次数少的排在后面；槽位比基调多时多出来的不分（P05 自己挑）。

    返回 {assigned: {槽位: 基调}, spare, reference}；没有这类槽位时返回 {}。"""
    targets = _palette_slots(slot_list)
    tones = fields.palette_families()
    if not targets or not tones:
        return {}
    reference = _reference_palettes(profile, tones)
    done = palettes_done(records)
    fresh = [t for t in tones if t not in reference and not done[t]]
    random.Random(seed).shuffle(fresh)
    tried = sorted(
        (t for t in tones if t not in reference and done[t]), key=lambda t: done[t]
    )
    order = fresh + tried
    assigned = {s["slot_id"]: t for s, t in zip(targets, order)}
    taken = set(assigned.values())
    spare = [t for t in order if t not in taken][:PALETTE_SPARE]
    for slot in targets:
        info: dict[str, Any] = {"palette_spare": spare}
        if slot["slot_id"] in assigned:
            info = {"palette_to": assigned[slot["slot_id"]], **info}
        slot["palette"] = info
    return {"assigned": assigned, "spare": spare, "reference": sorted(reference)}


def chosen_palette(task: dict[str, Any], slot: dict[str, Any]) -> str | None:
    """这个方向的整体配色换成了哪种色彩基调：提到了清单分给它的就算它，否则按简述、再按改成的样子认；认不出为 None。"""
    tones = fields.palette_families()
    target = (slot.get("palette") or {}).get("palette_to")
    briefs = _brief_to(task)
    for cf in task.get("changed_fields") or []:
        if not isinstance(cf, dict) or not _is_palette(cf):
            continue
        texts = [briefs.get(_change_key(cf)), cf.get("to")]
        if target and any(families_in(t, [target]) for t in texts):
            return target
        for text in texts:
            hits = families_in(text, tones)
            if hits:
                return hits[0]
    return None


def palette_guard() -> tuple[
    Callable[[dict[str, Any], dict[str, Any]], str | None], list[dict[str, Any]]
]:
    """同一批换配色去重：返回 (check, off_roster)。check(task, slot) 认出基调后记进 task.palette；单字段大改与
    二次大变化里和本批已收下的同一种时返回 duplicate_palette（后出来的丢掉），小变化和三处组合只记不丢；
    没照清单换的记进 off_roster。"""
    seen: set[str] = set()
    off_roster: list[dict[str, Any]] = []

    def check(task: dict[str, Any], slot: dict[str, Any]) -> str | None:
        name = chosen_palette(task, slot)
        if not name:
            return None
        if slot["kind"] in (BIG, DERIVED):
            if name in seen:
                return "duplicate_palette"
            seen.add(name)
        task["palette"] = name
        target = (slot.get("palette") or {}).get("palette_to")
        if target and name != target:
            off_roster.append(
                {"slot_id": slot["slot_id"], "palette_to": target, "chosen": name}
            )
        return None

    return check, off_roster


# ---------------------------------------------------------------- 策划的公共步骤（以原图为底 / 二次大变化）


P05_IMAGE_VAR = "reference_image"


def p05_image_enabled(ctx: Ctx) -> bool:
    """plan.p05_image（缺省 true）：策划时把底图附给 P05（以原图为底是参考图，二次大变化是各槽位的底图），
    让它看图核对元素关系与图文对应；关掉就只按画面档案写。"""
    return bool(ctx.setting("plan.p05_image", True))


def seed_plan_image(
    ctx: Ctx, fam: dict[str, Any]
) -> tuple[list[Any], str | None]:
    """以原图为底的策划给 P05 的附图：参考图（提取过平面图案就是图案）。读不到不挡策划：返回 ([], 原因)。"""
    if not p05_image_enabled(ctx):
        return [], None
    try:
        seed = get_seed(ctx, fam["seed_id"])
        label = f"{seed['seed_id']} 底图（参考图）：这一组方向都以它为底"
        return [vision_image(ctx, seed_bytes(ctx, seed), label)], None
    except Exception as exc:  # noqa: BLE001 — 附图只是帮 P05 看清画面，读不到照常策划
        return [], f"{type(exc).__name__}：{exc}"[:200]


def derived_plan_images(
    ctx: Ctx, group: dict[str, Any], errors: dict[str, str]
) -> list[Any]:
    """二次大变化一组槽位给 P05 的附图：每个槽位各自的底图（标签写槽位号）；读不到的记进 errors、不附。"""
    if not p05_image_enabled(ctx):
        return []
    out = []
    for slot in group["slots"]:
        base = slot.get("base") or {}
        if not base.get("asset_id"):
            continue
        try:
            out.append(
                vision_image(
                    ctx,
                    asset_bytes(ctx, base["asset_id"]),
                    f"槽位 {slot['slot_id']} 的底图：{base['asset_id']}（{base.get('title') or ''}）",
                )
            )
        except Exception as exc:  # noqa: BLE001 — 同上
            errors[slot["slot_id"]] = f"{type(exc).__name__}：{exc}"[:200]
    return out


def coherence_settings(ctx: Ctx) -> dict[str, Any] | None:
    """plan.coherence_review：{enabled（缺省 false）, kinds（缺省小变化 / 单字段大改 / 三处组合 / 二次大变化都复核）}；
    关着为 None，写错抛 ConfigError。复核用的模型走 llm.stage_models.P18（没写用 llm.default_model）。"""
    raw = ctx.setting("plan.coherence_review")
    if raw in (None, False, {}):
        return None
    if raw is True:
        raw = {"enabled": True}
    if not isinstance(raw, dict):
        raise ConfigError(
            f"plan.coherence_review 要写成 {{enabled: true}} 这样的字典，现在是 {raw!r}"
        )
    if not raw.get("enabled"):
        return None
    kinds = raw.get("kinds") or list(REVIEW_KINDS)
    if not isinstance(kinds, list) or any(k not in REVIEW_KINDS for k in kinds):
        raise ConfigError(
            f"plan.coherence_review.kinds 只能取 {list(REVIEW_KINDS)}，现在是 {kinds!r}"
        )
    return {"enabled": True, "kinds": list(dict.fromkeys(kinds))}


def _clip_deep(value: Any, limit: int) -> Any:
    """给复核看的方向内容：字符串截到 limit，列表 / 字典逐层截（不改原对象）。"""
    if isinstance(value, str):
        return clip(value, limit)
    if isinstance(value, list):
        return [_clip_deep(v, limit) for v in value]
    if isinstance(value, dict):
        return {k: _clip_deep(v, limit) for k, v in value.items()}
    return value


REVIEW_KEYS = (
    "title",
    "concept",
    "coupled_changes",
    "preserve",
    "keep",
    "unchanged",
    "coherence_checks",
    "theme_fit",
)


def _review_direction(task: dict[str, Any]) -> dict[str, Any]:
    """一个方向给 P18：槽位号、构思、每处改动（单元、字段短名、from → to）、联动、保留项、自查与 theme_fit。"""
    out: dict[str, Any] = {"slot_id": str(task.get("slot_id") or "").strip()}
    for key in REVIEW_KEYS:
        if task.get(key) not in (None, "", []):
            out[key] = _clip_deep(task[key], CURRENT_CHARS)
    out["changed_fields"] = [
        {
            **({"unit_id": str(cf["unit_id"])} if cf.get("unit_id") else {}),
            "field_id": cf.get("field_id"),
            "label": fields.label(cf.get("field_id")),
            "from": clip(cf.get("from"), CURRENT_CHARS),
            "to": clip(cf.get("to"), CURRENT_CHARS),
        }
        for cf in task.get("changed_fields") or []
        if isinstance(cf, dict)
    ]
    return out


def _review_slot(slot: dict[str, Any]) -> dict[str, Any]:
    """一个槽位给 P18：改哪几处、带主题的单元，二次大变化另有底图改成了什么。"""
    out: dict[str, Any] = {"slot_id": slot["slot_id"], "changes": slot_changes(slot)}
    if slot.get("theme_bound"):
        out["theme_bound"] = slot["theme_bound"]
    base = slot.get("base")
    if base:
        out["base"] = {
            "asset_id": base.get("asset_id"),
            "title": base.get("title"),
            "changes": [
                {
                    "aspect": c.get("aspect"),
                    "to": clip(c.get("to"), COVER_CHANGE_CHARS),
                }
                for c in base.get("changes") or []
                if isinstance(c, dict)
            ],
        }
    return out


def _validate_p18(slot_ids: list[str]) -> Callable[[dict[str, Any]], list[str]]:
    """每个方向恰好一条结论；不是 pass 的要写清冲突。"""

    def check(result: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        seen: list[str] = []
        for item in result.get("reviews") or []:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("slot_id") or "").strip()
            if sid not in slot_ids:
                errors.append(
                    f"$.result.reviews 里的 slot_id {sid!r} 不在 directions 里"
                )
                continue
            if sid in seen:
                errors.append(f"$.result.reviews 里 {sid} 写了不止一条：每个方向一条")
                continue
            seen.append(sid)
            if item.get("verdict") != REVIEW_PASS and not [
                i for i in item.get("issues") or [] if _text(i)
            ]:
                errors.append(
                    f"$.result.reviews[slot_id={sid}] 判了 {item.get('verdict')}：issues 里要逐条写清冲突"
                )
        missing = [s for s in slot_ids if s not in seen]
        if missing:
            errors.append(
                f"$.result.reviews 缺 {missing}：directions 里每个方向都要给结论"
            )
        return errors

    return check


class CoherenceReviewer:
    """一组方向的合理性复核（P18，交给 GroupCheck 当 review）：每次 P05 的输出通过校验就复核一次，返回 {槽位: 结论}。

    复核调用本身失败（模型、网络、输出几次都不合格）时放行：这一次不给结论、记 errors 与事件 coherence_review_failed，
    不挡出图。call_ids / rounds / errors 给批次记录。"""

    def __init__(
        self,
        ctx: Ctx,
        batch_id: str,
        group: dict[str, Any],
        *,
        profile: dict[str, Any],
        images: Callable[[], list[Any]],
        holiday: dict[str, Any] | None = None,
        hint: str | None = None,
    ) -> None:
        self.ctx = ctx
        self.batch_id = batch_id
        self.group = group
        self.profile = profile
        self.images = images
        # 节日图（S02H）：复核把「换了节日」当冲突；人这一轮的要求明确点名换节日时不算
        self.holiday = holiday
        self.hint = hint
        self.slots = {s["slot_id"]: s for s in group.get("slots") or []}
        self.call_ids: list[str] = []
        self.errors: list[str] = []
        self.rounds = 0

    def __call__(self, tasks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        directions: list[dict[str, Any]] = []
        for task in tasks:
            sid = str(task.get("slot_id") or "").strip()
            # 同一个槽位写了两个方向时只复核第一个（第二个在 _collect_tasks 里按 duplicate_slot 丢）
            if sid in self.slots and sid not in {d["slot_id"] for d in directions}:
                directions.append(_review_direction(task))
        if not directions:
            return {}
        self.rounds += 1
        slot_ids = [d["slot_id"] for d in directions]
        key = self.group.get("key")
        try:
            out = llm.run_stage(
                self.ctx,
                REVIEW_PROMPT,
                scope_id=f"plan:{self.batch_id}:{key}:review",
                job_id=f"batch:{self.batch_id}",
                variables={
                    "review_group": {
                        "kind": self.group.get("kind"),
                        "kind_label": KIND_LABELS.get(self.group.get("kind"), ""),
                        "slots": [_review_slot(self.slots[s]) for s in slot_ids],
                        **(
                            {
                                "holiday": {
                                    "name": self.holiday["name"],
                                    "name_en": self.holiday["name_en"],
                                },
                                "user_direction_request": self.hint or NO_REQUEST,
                            }
                            if self.holiday
                            else {}
                        ),
                    },
                    "directions": directions,
                    "reference_profile": self.profile,
                },
                images={P05_IMAGE_VAR: list(self.images())},
                extra_validate=_validate_p18(slot_ids),
            )
        except Exception as exc:  # noqa: BLE001 — 复核失败不挡出图：这一次放行，记下原因
            error = f"{type(exc).__name__}：{exc}"[:300]
            self.errors.append(error)
            with self.ctx.db.tx() as conn:
                log_event(
                    conn,
                    self.batch_id,
                    "coherence_review_failed",
                    {"group": key, "round": self.rounds, "error": error},
                )
            return {}
        self.call_ids += out.call_ids
        verdicts: dict[str, dict[str, Any]] = {}
        for item in out.result.get("reviews") or []:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("slot_id") or "").strip()
            if sid not in slot_ids or sid in verdicts:
                continue
            verdict = (
                item.get("verdict")
                if item.get("verdict") in REVIEW_VERDICTS
                else REVIEW_PASS
            )
            verdicts[sid] = {
                "verdict": verdict,
                "issues": [
                    clip(i, REVIEW_TEXT_CHARS)
                    for i in item.get("issues") or []
                    if _text(i)
                ],
                "fix": clip(item.get("fix"), REVIEW_TEXT_CHARS),
            }
        with self.ctx.db.tx() as conn:
            log_event(
                conn,
                self.batch_id,
                "coherence_reviewed",
                {
                    "group": key,
                    "round": self.rounds,
                    "verdicts": {sid: v["verdict"] for sid, v in verdicts.items()},
                    "call_ids": out.call_ids,
                },
            )
        return verdicts


def _coherence_record(
    checks: dict[str, GroupCheck | None], dropped: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """批次 plan_json.coherence：第一次退回重写的槽位与原因、theme_conflict / coherence_rejected 各丢了几个，
    开着复核时另有 review {groups, calls, rounds, errors}；一组都没核对时为 None。"""
    live = [c for c in checks.values() if c is not None]
    if not live:
        return None
    out: dict[str, Any] = {
        "flagged": {
            sid: [clip(t, REVIEW_TEXT_CHARS) for t in texts]
            for c in live
            for sid, texts in c.flagged.items()
        },
        "theme_conflict": sum(1 for d in dropped if d.get("reason") == THEME_CONFLICT),
        "rejected": sum(1 for d in dropped if d.get("reason") == COHERENCE_REJECTED),
    }
    left = sum(1 for d in dropped if d.get("reason") == CHINESE_TEXT_LEFT)
    if left:
        out["chinese_text_left"] = left
    reviewers = [c.review for c in live if isinstance(c.review, CoherenceReviewer)]
    if reviewers:
        out["review"] = {
            "groups": len(reviewers),
            "rounds": sum(r.rounds for r in reviewers),
            "calls": sum(len(r.call_ids) for r in reviewers),
            "errors": [e for r in reviewers for e in r.errors][:10],
        }
    return out


def _run_groups(
    ctx: Ctx,
    batch_id: str,
    groups: list[dict[str, Any]],
    label: str,
    variables_for: Callable[[dict[str, Any]], dict[str, Any]],
    failure_record: dict[str, Any],
    *,
    images_for: Callable[[dict[str, Any]], list[Any]] | None = None,
    review_for: Callable[[dict[str, Any]], Any] | None = None,
    checks: dict[str, GroupCheck | None] | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """按块并发调 P05（plan.concurrency）：一块失败只丢这一块；全部失败时批次记 failed 并抛 StageError。

    images_for(group) 给这一组的底图（P05 看图策划；没给或开关关着时不附图）。每组的 extra_validate 是 GroupCheck：
    覆盖改动不够、theme_fit 没写全、合理性复核不过的方向退回重写一次；review_for(group) 给这一组的复核（P18，
    None = 不复核）。传了 checks 时把每组最后用的 GroupCheck 记进去（_collect_tasks 按它丢复核不过的方向）。"""
    bg.step(ctx, f"{label}：0/{len(groups)} 组")

    def run(group: dict[str, Any]):
        check = group_check(group, review_for(group) if review_for else None)
        if checks is not None:
            checks[group["key"]] = check
        try:
            return llm.run_stage(
                ctx,
                "P05",
                scope_id=f"plan:{batch_id}:{group['key']}",
                job_id=f"batch:{batch_id}",
                variables=variables_for(group),
                images={P05_IMAGE_VAR: list(images_for(group) if images_for else [])},
                extra_validate=check,
            )
        finally:
            # 线程池的线程各用各的连接：一组做完就放下，不留着等下一组
            ctx.db.release()

    outputs: dict[str, Any] = {}
    failures: dict[str, str] = {}
    errors: dict[str, BaseException] = {}
    workers = max(1, min(int(ctx.setting("plan.concurrency", 4) or 1), len(groups)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run, g): g for g in groups}
        # 主线程等这几路 P05 要几分钟：等的时候不占数据库连接
        ctx.db.release()
        for done, future in enumerate(as_completed(futures), 1):
            group = futures[future]
            try:
                outputs[group["key"]] = future.result()
            except Exception as exc:  # noqa: BLE001 — 一组失败只丢这一组
                failures[group["key"]] = f"{type(exc).__name__}：{exc}"[:300]
                errors[group["key"]] = exc
            bg.step(ctx, f"{label}：{done}/{len(groups)} 组")
            ctx.db.release()
    # 连不上库、上游一时出错丢掉的组，并发跑完后一组一组再试一次（输出校验没过的 run_stage 里已经重答过，不再试）
    retry = [g for g in groups if g["key"] in errors and not isinstance(errors[g["key"]], llm.StageOutputInvalid)]
    recovered: list[str] = []
    for i, group in enumerate(retry, 1):
        bg.step(ctx, f"{label}：重试失败的组 {i}/{len(retry)}")
        try:
            outputs[group["key"]] = run(group)
        except Exception as exc:  # noqa: BLE001 — 再失败就丢这一组
            failures[group["key"]] = f"{type(exc).__name__}：{exc}"[:300]
            continue
        failures.pop(group["key"], None)
        recovered.append(group["key"])
    if retry:
        with ctx.db.tx() as conn:
            log_event(
                conn,
                batch_id,
                "plan_groups_retried",
                {"retried": [g["key"] for g in retry], "recovered": recovered},
            )
    if not outputs:
        with ctx.db.tx() as conn:
            conn.execute(
                "UPDATE batches SET status = 'failed', plan_json = ?, updated_at = ? WHERE batch_id = ?",
                (
                    dumps({**failure_record, "failed_groups": failures}),
                    now_iso(),
                    batch_id,
                ),
            )
        raise StageError(
            "裂变策划失败："
            + "；".join(f"{k} {v}" for k, v in list(failures.items())[:3])
        )
    return outputs, failures


def _collect_tasks(
    family_id: str,
    groups: list[dict[str, Any]],
    outputs: dict[str, Any],
    failures: dict[str, str],
    records: list[dict[str, Any]],
    slot_list: list[dict[str, Any]],
    *,
    prepare: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
    finish: Callable[[dict[str, Any], dict[str, Any]], str | None] | None = None,
    checks: dict[str, GroupCheck | None] | None = None,
) -> dict[str, Any]:
    """按槽位核对 P05 的方向：丢掉槽位不对、改得不全、带主题的单元没处理（theme_conflict）、合理性复核不过
    （coherence_rejected，checks 里这一组最后一次复核的结论）、和做过的方向重复的，返回收下的（按槽位顺序）与丢弃 / 缺口。

    prepare(task, slot) 在算计划指纹之前补字段（二次大变化的 base）；finish(task, slot) 在收下之前再看一次，
    返回丢弃原因（同批换成了同一个主体）或 None。"""
    existing_hashes = {r["plan_hash"] for r in records}
    existing_signatures = {direction_signature(r) for r in records} - {frozenset()}
    # 没有单元的旧方向：新方向去掉单元后和它一样也算重复（换个单元说法不算新方向）
    legacy_signatures = {
        s for s in existing_signatures if all(len(item) == 2 for item in s)
    }
    accepted: list[tuple[str, dict[str, Any]]] = []
    dropped: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    failed_groups: list[dict[str, str]] = []
    seen_hashes: set[str] = set()
    seen_signatures: set[frozenset] = set()
    model = prompt_version = None
    call_ids: list[str] = []
    for group in groups:
        out = outputs.get(group["key"])
        if out is None:
            failed_groups.append(
                {"group": _group_name(group), "error": failures.get(group["key"], "")}
            )
            gaps.extend(
                {"slot_id": s["slot_id"], "kind": s["kind"], "reason": "这一组策划失败"}
                for s in group["slots"]
            )
            continue
        model, prompt_version = out.model, out.prompt_version
        call_ids += out.call_ids
        result = out.result
        skipped = {
            str(s.get("slot_id")): s.get("reason") or ""
            for s in result.get("skipped") or []
            if isinstance(s, dict)
        }
        check = (checks or {}).get(group["key"])
        verdicts = check.verdicts if check is not None else {}
        by_slot = {s["slot_id"]: s for s in group["slots"]}
        filled: set[str] = set()
        for task in result.get("tasks", []):
            sid = str(task.get("slot_id") or "").strip()
            slot = by_slot.get(sid)
            if slot is None or sid in filled:
                dropped.append(
                    {
                        "reason": "duplicate_slot" if slot else "unknown_slot",
                        "slot_id": sid,
                        "title": task.get("title"),
                    }
                )
                continue
            reason = _fit_task(task, slot)
            if reason:
                dropped.append(
                    {
                        "reason": reason,
                        "slot_id": sid,
                        "changed_fields": task.get("changed_fields"),
                        **(
                            {"coverage": task["coverage"]}
                            if reason == LOW_COVERAGE and task.get("coverage")
                            else {}
                        ),
                    }
                )
                continue
            # 主题叙事槽位：带主题的单元 / 配色没在 theme_fit 里写清（退回重写过一次仍不全）
            short = theme_shortfall(task, slot)
            if short:
                dropped.append(
                    {
                        "reason": THEME_CONFLICT,
                        "slot_id": sid,
                        "title": task.get("title"),
                        "detail": short,
                        "changed_fields": task.get("changed_fields"),
                    }
                )
                continue
            # 中文字强制改写：退回重写过一次后 to 的引号里仍是汉字、或没写英文
            short = chinese_shortfall(task, slot)
            if short:
                dropped.append(
                    {
                        "reason": CHINESE_TEXT_LEFT,
                        "slot_id": sid,
                        "title": task.get("title"),
                        "detail": short,
                        "changed_fields": task.get("changed_fields"),
                    }
                )
                continue
            # 合理性复核（P18）最后一次仍判不成立的方向
            verdict = verdicts.get(sid)
            if verdict and verdict.get("verdict") != REVIEW_PASS:
                dropped.append(
                    {
                        "reason": COHERENCE_REJECTED,
                        "slot_id": sid,
                        "title": task.get("title"),
                        "verdict": verdict.get("verdict"),
                        "issues": verdict.get("issues") or [],
                        **({"fix": verdict["fix"]} if verdict.get("fix") else {}),
                        "changed_fields": task.get("changed_fields"),
                    }
                )
                continue
            clean_theme_fit(task, slot)
            if prepare:
                prepare(task, slot)
            h = plan_hash(family_id, task)
            if h in existing_hashes or h in seen_hashes:
                dropped.append(
                    {
                        "reason": "duplicate_plan",
                        "slot_id": sid,
                        "plan_hash": h,
                        "changed_fields": task.get("changed_fields"),
                    }
                )
                continue
            anchors = anchor_changes(task["changed_fields"])
            fids = [cf.get("field_id") for cf in anchors]
            task["slot_id"] = sid
            task["kind"] = slot["kind"]
            task["task_type"] = SMALL if slot["kind"] == SMALL else BIG
            task["axis"] = axis_text(
                fids,
                [cf.get("unit_name") if _on_unit(cf) else None for cf in anchors],
            )
            task.update(reconcile_brief(task))
            signature = direction_signature(task)
            if signature and (
                signature in existing_signatures
                or signature in seen_signatures
                or unitless_signature(signature) in legacy_signatures
            ):
                dropped.append(
                    {
                        "reason": "duplicate_direction",
                        "slot_id": sid,
                        "title": task["title"],
                        "changed_fields": task.get("changed_fields"),
                    }
                )
                continue
            extra = finish(task, slot) if finish else None
            if extra:
                dropped.append(
                    {
                        "reason": extra,
                        "slot_id": sid,
                        "title": task["title"],
                        "changed_fields": task.get("changed_fields"),
                    }
                )
                continue
            seen_hashes.add(h)
            seen_signatures.add(signature)
            filled.add(sid)
            task["selection"] = {"status": "pending"}
            accepted.append((h, task))
        for slot in group["slots"]:
            if slot["slot_id"] not in filled:
                gaps.append(
                    {
                        "slot_id": slot["slot_id"],
                        "kind": slot["kind"],
                        "label": " + ".join(slot_changes(slot)),
                        "reason": skipped.get(slot["slot_id"])
                        or "没出方向，或出的方向被丢掉了",
                    }
                )
    # 挑选卡按 小变化 → 单字段大改 → 三处组合、槽位顺序排（并发返回的先后不影响编号）
    slot_order = {(s["kind"], s["slot_id"]): i for i, s in enumerate(slot_list)}
    accepted.sort(
        key=lambda item: slot_order.get((item[1]["kind"], item[1]["slot_id"]), 999)
    )
    return {
        "accepted": accepted,
        "dropped": dropped,
        "gaps": gaps,
        "failed_groups": failed_groups,
        "model": model,
        "prompt_version": prompt_version,
        "call_ids": call_ids,
    }


def _insert_variants(
    conn,
    family_id: str,
    family_version: int,
    batch_id: str,
    accepted: list[tuple[str, dict[str, Any]]],
) -> list[dict[str, Any]]:
    """把收下的方向写进 variants（候选，不建任务）；二次大变化记父方向与第 2 代。返回给卡片与命令输出的摘要。"""
    created = []
    for h, task in accepted:
        variant_id = next_id(conn, "variant")
        task["variant_id"] = variant_id
        task.pop("parent_variant_id", None)
        parent = base_variant(task)
        conn.execute(
            "INSERT INTO variants(variant_id, family_id, family_version, batch_id, plan_hash, parent_variant_id,"
            " generation_depth, axis, plan_json, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                variant_id,
                family_id,
                family_version,
                batch_id,
                h,
                parent,
                2 if parent else 1,
                task.get("axis"),
                dumps(task),
                now_iso(),
            ),
        )
        item = {
            "index": len(created) + 1,
            "variant_id": variant_id,
            "slot_id": task["slot_id"],
            "title": task["title"],
            "kind": task["kind"],
            "task_type": task["task_type"],
            "aspects": task["aspects"],
            "brief": task["brief"],
            "keep": task["keep"],
            "axis": task.get("axis"),
            "changed_fields": task.get("changed_fields"),
            **{k: task[k] for k in ("concept", "coverage") if task.get(k)},
        }
        if parent:
            item["base"] = task["base"]
        created.append(item)
    return created


def preview_slots(ctx: Ctx, family_id: str) -> dict[str, Any]:
    """只看这一轮会挑出哪些改动（不调模型、不建批次）：种子「系列:preview」，历史与正式策划同口径。"""
    fam = planning_family(ctx, family_id)
    ctx, inputs = planning_inputs(ctx, fam)
    records, _, _ = _history(ctx, family_id)
    used, done = _field_usage(records)
    slots = plan_slots(
        ctx,
        fam,
        rng=random.Random(f"{family_id}:preview"),
        used=used,
        done=done,
        units=inputs,
        history=subjects.history(records) if inputs["pairs"] is not None else None,
    )
    profile = reference_profile(
        ctx, fam["spec"].get("analysis_id") or fam.get("analysis_id")
    )
    techniques = assign_techniques(
        slots["slots"], records, profile, f"{family_id}:preview:technique"
    )
    palettes = (
        assign_palettes(slots["slots"], records, profile, f"{family_id}:preview:palette")
        if palette_enabled(ctx)
        else {}
    )
    theme_bound = attach_theme_bound(slots["slots"], inputs["units"], profile)
    preview_locks = _locks_record(
        locksmod.for_analysis(
            ctx, fam["spec"].get("analysis_id") or fam.get("analysis_id")
        ),
        None,
    )
    return {
        "family_id": family_id,
        "family_version": fam["family_version"],
        "plan_unit": slots["mode"],
        # 主题叙事槽位要处理的带主题单元（画面档案 theme_tie）：槽位 → 单元名（配色写「配色」）
        **({"theme_bound": theme_bound} if theme_bound else {}),
        "unit_reason": slots["reason"],
        # 画面丰富度（plan.richness）：主体少 / 适中 / 丰富与看得见的单元个数，数量与配额按这一档
        "richness": inputs["richness"],
        "units": profile_unit_lines(slots["units"] or []),
        "pairs": {k: len(v) for k, v in (inputs["pairs"] or {}).items()},
        # 大变化里可以连带调整布局的字段（以前按构图不动时改不了判的）：三处组合全收，单字段大改只收动态字段
        "layout_fields": [
            f["label"] for f in inputs["pools"][COMBO] if f.get("layout_change")
        ],
        "dynamic_fields": [
            f["label"] for f in inputs["pools"][BIG] if fields.is_dynamic(f["field_id"])
        ],
        "counts": slots["counts"],
        "counts_text": counts_text(slots["counts"]),
        # 大变化的配额（plan.big_single_quota / plan.combo_quota）：动态 / 换画法 / 配色 / … / 其余各几个
        "big_quota": quota_text(slots["counts"].get("big_quota"), QUOTA_LABELS),
        "combo_quota": quota_text(
            slots["counts"].get("combo_quota"), COMBO_QUOTA_LABELS
        ),
        # 小变化里不换主体的那些（plan.small_quota）：加元素 / 删元素 / 其余各几个
        "small_quota": quota_text(
            slots["counts"].get("small_quota"), SMALL_QUOTA_LABELS
        ),
        # 增删元素字段（plan.elements，按画面丰富度开）：这一轮池里有哪些
        "element_fields": [
            f["label"]
            for f in dict(
                (i["field_id"], i) for p in inputs["pools"].values() for i in p
            ).values()
            if fields.op(f["field_id"])
        ],
        # 换画法清单（正式策划时同样按系列历史与原图画风分）：槽位 → 画法大类
        "techniques": techniques.get("assigned") or {},
        # 配色基调清单（plan.palette 开着时）：槽位 → 色彩基调
        "palettes": palettes.get("assigned") or {},
        # 小变化分组（plan.small_swap_ratio）：换主体组 / 其余组各几个，没有能换的主体时写原因
        "swap": _swap_record(slots),
        # 要换主体的单元各要换几次（正式策划时 P14 按这个数多要几个）
        "swap_units": {
            entry["item"].get("unit_name") or "全部主体": len(entry["spots"])
            for entry in swap_spots(slots["slots"]).values()
        },
        # 既有角色单元（S02K）：每个方向都强制换成原创主体；预览不补做识别
        "known_units": [
            {
                "unit_id": p["unit_id"],
                "unit_name": p["unit_name"],
                "source": (p.get("known") or {}).get("source"),
            }
            for p in slots.get("forced") or []
            if p.get("forced") == FORCED_KNOWN
        ],
        # 节日锁与中文字（S02H，已识别过的才有；预览不补做识别）：守住的节日、每个方向都改成英文的中文字
        **({"locks": preview_locks} if preview_locks else {}),
        # 单字段大改里一轮出了不止一次的字段（plan.big_single_repeat）
        "repeated_big_fields": sorted(
            fields.label(fid)
            for fid, n in Counter(
                s["field_ids"][0] for s in slots["slots"] if s["kind"] == BIG
            ).items()
            if n > 1
        ),
        # 覆盖改动（plan.coverage）：开着时写阈值与每个带 coverage 的槽位「其余 n 个单元至少改 k 个」
        **(
            {
                "coverage": {
                    "min_ratio": slots["coverage"]["min_ratio"],
                    "kinds": [KIND_LABELS[k] for k in slots["coverage"]["kinds"]],
                    "slots": {
                        s["slot_id"]: f"其余 {len(s['coverage']['units'])} 个单元至少改 {s['coverage']['need']} 个"
                        for s in slots["slots"]
                        if s.get("coverage")
                    },
                }
            }
            if slots.get("coverage")
            else {}
        ),
        "slots": [
            {
                "slot_id": s["slot_id"],
                "kind": KIND_LABELS[s["kind"]],
                "changes": slot_changes(s),
                **({"swap": True} if s.get("swap") else {}),
                **({"quota": s["quota"]} if s.get("quota") else {}),
                **(
                    {"coverage": [c["unit_name"] for c in s["coverage"]["units"]]}
                    if s.get("coverage")
                    else {}
                ),
            }
            for s in slots["slots"]
        ],
    }


# 试策划（plan --dry-run）的批次号前缀：不进 batches 表，只出现在调用账本与事件的 scope 里
DRY_PREFIX = "DRY"


def dry_batch_id() -> str:
    return DRY_PREFIX + re.sub(r"\D", "", now_iso())[:14]


def _keep_fields(inputs: dict[str, Any], only: list[str]) -> dict[str, Any]:
    """试策划只看这几个字段：字段池与组合池都只留它们（覆盖改动也只在这几个字段里挑）。"""
    keep = {fields.canonical(f) or f for f in only}

    def kept(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [i for i in items if fields.canonical(i["field_id"]) in keep]

    out = dict(inputs)
    out["pools"] = {k: kept(v) for k, v in inputs["pools"].items()}
    if inputs.get("pairs") is not None:
        out["pairs"] = {k: kept(v) for k, v in inputs["pairs"].items()}
    return out


def dry_run_result(
    fam: dict[str, Any],
    batch_id: str,
    slot_list: list[dict[str, Any]],
    collected: dict[str, Any],
    coherence: dict[str, Any] | None,
) -> dict[str, Any]:
    """试策划的输出：每个槽位改哪几处、带主题的单元，收下的方向（构思、改动、联动、保留项、theme_fit、自查）与丢弃原因。"""
    return {
        "dry_run": True,
        "batch_id": batch_id,
        "family_id": fam["family_id"],
        "family_version": fam["family_version"],
        "slots": [
            {
                "slot_id": s["slot_id"],
                "kind": KIND_LABELS[s["kind"]],
                "changes": slot_changes(s),
                **({"theme_bound": s["theme_bound"]} if s.get("theme_bound") else {}),
                **({"base": s["base"].get("label")} if s.get("base") else {}),
            }
            for s in slot_list
        ],
        "accepted": [
            {
                "slot_id": task["slot_id"],
                "kind": KIND_LABELS[task["kind"]],
                **{
                    k: task[k]
                    for k in (
                        "title",
                        "concept",
                        "changed_fields",
                        "coupled_changes",
                        "preserve",
                        "keep",
                        "theme_fit",
                        "coherence_checks",
                    )
                    if task.get(k)
                },
            }
            for _, task in collected["accepted"]
        ],
        "dropped": collected["dropped"],
        "coverage_gaps": collected["gaps"],
        "failed_groups": collected["failed_groups"],
        "coherence": coherence,
        "call_ids": collected["call_ids"],
    }


def _swap_record(slots: dict[str, Any]) -> dict[str, Any] | None:
    """批次 / 预览里记下的小变化分组：不分组时为 None。"""
    split = slots.get("swap") or {}
    if not split.get("mode"):
        return None
    return {k: split.get(k) for k in ("ratio", "swap", "other", "reason")}


def plan_batch(
    ctx: Ctx,
    family_id: str,
    *,
    limit: int | None = None,
    step: str | None = None,
    hint: str | None = None,
    kinds: list[str] | None = None,
    dry_run: bool = False,
    only_fields: list[str] | None = None,
) -> dict[str, Any]:
    """以原图为底策划一轮方向（只出候选、开「裂变方向」待审）。

    dry_run（`plan --dry-run`）：试策划——照常挑槽位、调 P14 / P05 / 合理性复核，返回方向与丢弃原因（dry_run_result），
    不建批次、不写方向、不编 Pattern DNA、不作废旧候选；only_fields 只在试策划里用：字段池只留这几个字段。"""
    fam = planning_family(ctx, family_id)
    spec = fam["spec"]
    # 这份拆解还没做既有角色识别（拆解时没识别成、或开关打开前拆的）：先补一次，认出来的这一轮就强制换
    known_check = knownmod.ensure(ctx, fam)
    # 节日与中文字识别（S02H）同样补一次：节日图这一轮就守住节日，中文字这一轮就改成英文
    locks_check = locksmod.ensure(ctx, fam)
    locks = locksmod.for_analysis(
        ctx, fam["spec"].get("analysis_id") or fam.get("analysis_id")
    )
    # 数量、配额按这张图的画面丰富度那一档（plan.by_richness）读
    ctx, inputs = planning_inputs(ctx, fam)
    if only_fields:
        inputs = _keep_fields(inputs, only_fields)
    if limit is not None and limit < 1:
        raise StageError("limit 至少是 1")
    wanted = set(kinds or [])
    if wanted - set(PLAN_KINDS):
        raise StageError(
            f"kinds 只能取 {list(PLAN_KINDS)}，不认识 {sorted(wanted - set(PLAN_KINDS))}"
        )
    counts_planned = pool_counts(ctx, inputs["pools"], inputs["pairs"])
    if not any(counts_planned[k] for k in wanted or PLAN_KINDS):
        raise StageError(
            f"{family_id} 没有可以裂变的字段：拆解判定都不能变，或系列把它们都锁定了；"
            "在 POD 对话里修订系列"
        )
    hint = clean_hint(hint)
    waiting = [
        b["batch_id"]
        for b in proposed_batches(ctx, family_id)
        if b["family_version"] == fam["family_version"]
    ]
    if waiting and not dry_run:
        raise StageError(
            f"{family_id} 还有一批方向待挑选（{waiting[0]}）：先挑完，或点「都不满意，换一批」"
        )
    if dry_run:
        superseded: list[str] = []
        batch_id = dry_batch_id()
    else:
        with ctx.db.tx() as conn:
            superseded = _retire_stale_batches(conn, family_id, fam["family_version"])
            batch_id = next_id(conn, "batch")
            conn.execute(
                "INSERT INTO batches(batch_id, family_id, family_version, status, size, created_at, updated_at)"
                " VALUES(?, ?, ?, 'planning', 0, ?, ?)",
                (batch_id, family_id, fam["family_version"], now_iso(), now_iso()),
            )
    # Pattern DNA：开工就把 mooya 编译放到后台线程，和下面的换主体清单、P05 同时跑；P05 跑完再取结果
    dna_pending: dnamod.PendingCompile | None = None
    dna_failure: str | None = None
    if dnamod.dna_settings(ctx) is not None and not wanted and not dry_run:
        try:
            dna_pending = dnamod.start_compile(
                ctx, fam["seed_id"], idempotency_key=f"dna:{family_id}:{batch_id}"
            )
        except Exception as exc:  # noqa: BLE001 — 读不到参考图也只缺 DNA，普通方向照常策划
            dna_failure = dnamod.error_text(exc)
    records, _, _ = _history(ctx, family_id)
    by_field = field_history(records)
    multi = multi_history(records)
    used, done = _field_usage(records)
    slots = plan_slots(
        ctx,
        fam,
        rng=random.Random(f"{family_id}:{batch_id}"),
        used=used,
        done=done,
        units=inputs,
        history=subjects.history(records) if inputs["pairs"] is not None else None,
    )
    groups = _groups(
        slots,
        limit,
        wanted or None,
        per_call=_count_setting(ctx, "plan.slots_per_call", 4) or 1,
        cover_per_call=(slots.get("coverage") or {}).get("per_call"),
    )
    prompt_spec = _spec_for_prompt(spec)
    profile = reference_profile(ctx, spec.get("analysis_id") or fam.get("analysis_id"))
    label = step or "策划裂变方向"
    planned = [s for g in groups for s in g["slots"]]
    # 主题叙事槽位带上这张图里绑定了主题的单元与配色（P05 每一项都写 theme_fit）
    theme_record = attach_theme_bound(planned, inputs["units"], profile)
    plan_images, image_error = seed_plan_image(ctx, fam)
    swap_info: dict[str, Any] = {}
    if slots["swap"]["mode"] or any(s.get("forced") for s in planned):
        bg.step(ctx, f"{label}：换主体清单")
        swap_info = assign_swaps(
            ctx,
            fam,
            batch_id,
            planned,
            records,
            profile,
            hint,
        )
    technique_info = assign_techniques(
        planned, records, profile, f"{family_id}:{batch_id}:technique"
    )
    palette_info = (
        assign_palettes(planned, records, profile, f"{family_id}:{batch_id}:palette")
        if palette_enabled(ctx)
        else {}
    )

    def variables_for(group: dict[str, Any]) -> dict[str, Any]:
        plan_group, index = _group_input(
            group, by_field, multi, inputs["richness"], locks
        )
        return {
            "approved_family_spec": prompt_spec,
            "reference_profile": profile,
            "plan_group": plan_group,
            "completed_plan_index": index,
            "rejected_patterns": {
                "family_exclude": spec.get("exclude", []),
                "note": "completed_plan_index 里状态是「没选」的方向是人挑选时没选的，不要换个说法再提",
            },
            "user_direction_request": hint or NO_REQUEST,
        }

    review_settings = coherence_settings(ctx)
    checks: dict[str, GroupCheck | None] = {}

    def review_for(group: dict[str, Any]) -> CoherenceReviewer | None:
        if review_settings is None or group["kind"] not in review_settings["kinds"]:
            return None
        return CoherenceReviewer(
            ctx,
            batch_id,
            group,
            profile=profile,
            images=lambda: plan_images,
            holiday=locks[locksmod.HOLIDAY],
            hint=hint,
        )

    outputs, failures = _run_groups(
        ctx,
        batch_id,
        groups,
        label,
        variables_for,
        {"hint": hint},
        images_for=lambda group: plan_images,
        review_for=review_for,
        checks=checks,
    )
    seen_swaps: set[tuple[str, str]] = set()
    off_roster: list[dict[str, Any]] = []
    check_technique, off_technique = technique_guard()
    check_palette, off_palette = palette_guard()

    def finish(task: dict[str, Any], slot: dict[str, Any]) -> str | None:
        if slots["swap"]["mode"]:
            # 同一批里同一个单元换成了同一个主体：后出来的丢掉（照清单换的不会撞，没照清单的才会）
            keys = [k for k in _swap_key(task, slot) if k[1]]
            if any(k in seen_swaps for k in keys):
                return "duplicate_swap"
            seen_swaps.update(keys)
        if slots["swap"]["mode"] or slot.get("forced"):
            missed = _off_roster(task, slot)
            if missed:
                off_roster.append({"slot_id": slot["slot_id"], "swap_to": missed})
        # 同一批里换成了同一种画法大类：后出来的丢掉
        dropped = check_technique(task, slot)
        if dropped or not palette_info:
            return dropped
        # 单字段大改里换成了同一种色彩基调：后出来的丢掉
        return check_palette(task, slot)

    collected = _collect_tasks(
        family_id,
        groups,
        outputs,
        failures,
        records,
        slots["slots"],
        finish=finish,
        checks=checks,
    )
    accepted = collected["accepted"]
    mark_locks(accepted, locks)
    locks_record = _locks_record(locks, locks_check)
    dropped, gaps = collected["dropped"], collected["gaps"]
    coherence_record = _coherence_record(checks, dropped)
    if dry_run:
        return {
            **dry_run_result(fam, batch_id, planned, collected, coherence_record),
            **({"locks": locks_record} if locks_record else {}),
        }
    failed_groups = collected["failed_groups"]
    model, prompt_version = collected["model"], collected["prompt_version"]
    call_ids = collected["call_ids"]
    swap_record = _swap_record(slots)
    if swap_record is not None:
        swap_record.update(
            {k: swap_info.get(k) for k in ("roster", "assigned", "short", "error")}
        )
        swap_record["off_roster"] = off_roster
    known_record = _known_record(slots, swap_info, known_check, off_roster)
    technique_record = _technique_record(technique_info, off_technique)
    palette_record = _technique_record(palette_info, off_palette)
    richness_record = (
        inputs["richness"] if inputs["richness"]["count"] is not None else None
    )
    # Pattern DNA：等后台编译（从开工算最多 plan.dna.timeout_seconds），和本批原方向同一批落库。
    # 没做成：普通方向照常落库出图，DNA 记一行 dna_backfills，由巡检拉起的 `plan --dna-due` 单独补一批
    dna_record: dict[str, Any] | None = None
    if dna_pending is not None:
        bg.step(ctx, f"{label}：等 Pattern DNA 编译")
        try:
            compiled = dna_pending.wait()
            dna_tasks = dnamod.build_dna_tasks(compiled)
        except Exception as exc:  # noqa: BLE001 — mooya / 网络 / 编译结果不全，都只缺这一批的 DNA
            dna_failure = dnamod.error_text(exc)
        else:
            for task in dna_tasks:
                accepted.append((plan_hash(family_id, task), task))
            dna_record = dnamod.batch_record(compiled, dna_tasks)
    # 有普通方向才补 DNA；一个方向都没出时整批 empty，带着 dna_error 交给 auto_retry 重策划
    backfill = (
        dna_failure is not None
        and bool(accepted)
        and dnamod.backfill_settings(ctx)["enabled"]
    )
    if dna_failure is not None:
        settings = dnamod.dna_settings(ctx) or {}
        dna_record = {
            "count": 0,
            "expected": settings.get("count", 0),
            "error": dna_failure,
            "backfill": "pending" if backfill else None,
        }
    # 每方向单 mode：小变化固定 i2i；DNA 已带 gen_mode；其余按 plan.mode_ratio 抽签（没写就不抽，照旧双开）
    ratio = dnamod.mode_ratio(ctx)
    seed_row = get_seed(ctx, fam["seed_id"])
    mode_record = dnamod.assign_gen_modes(
        [task for _, task in accepted],
        ratio_i2i=ratio[0] if ratio else None,
        ratio_t2i=ratio[1] if ratio else None,
        rights_restricted=seed_row.get("rights_status") == "restricted",
        rng=random.Random(f"{family_id}:{batch_id}:mode"),
    )
    # 待补的 DNA 也算进这一轮
    dnamod.assert_round_cap(
        ctx,
        len(accepted) + (dna_record or {}).get("expected", 0) * backfill,
        where=f"{family_id} 本批策划",
    )
    pending_family = fam["status"] == "pending"
    # 待认可的系列耗尽时不改状态：它还在等人看，交给人修订或换母版；
    # 带了要求、或只策划部分类型的这一轮没出方向，只说明这几类做不出来，不算整个系列耗尽
    exhausted = not accepted and not pending_family and not hint and not wanted
    counts = Counter(task["kind"] for _, task in accepted)
    review_id = None
    with ctx.db.tx() as conn:
        created = _insert_variants(
            conn, family_id, fam["family_version"], batch_id, accepted
        )
        conn.execute(
            "UPDATE batches SET status = ?, size = ?, plan_json = ?, updated_at = ? WHERE batch_id = ?",
            (
                "proposed" if accepted else "empty",
                len(accepted),
                dumps(
                    {
                        "hint": hint,
                        "kinds": sorted(wanted) or None,
                        "slots": slots["counts"],
                        # 这一批随机挑中的字段组合（同一批号能复现）
                        "slot_fields": {
                            s["slot_id"]: s["field_ids"] for s in slots["slots"]
                        },
                        **_unit_record(slots),
                        # 按换主体规则策划的批次（小变化分组开着）：小变化出完后可以自动接二次大变化
                        **(
                            {"small_swap": True, "swap": swap_record}
                            if swap_record is not None
                            else {}
                        ),
                        # 换画法清单：每个换画法的槽位分到的画法大类
                        **(
                            {"technique": technique_record}
                            if technique_record is not None
                            else {}
                        ),
                        # 配色基调清单：每处改整体配色分到的色彩基调
                        **(
                            {"palette": palette_record}
                            if palette_record is not None
                            else {}
                        ),
                        # 画面丰富度（plan.richness）：二次大变化按这一档读个数、收底图
                        **(
                            {"richness": richness_record}
                            if richness_record is not None
                            else {}
                        ),
                        # 既有角色单元：每个方向都强制换掉了哪些、分到的几套原创主体
                        **({"known": known_record} if known_record else {}),
                        # 节日锁与中文字（S02H）：这一轮守住的节日、要改成英文的中文字、策划前补做的识别
                        **({"locks": locks_record} if locks_record else {}),
                        # Pattern DNA 与出图方式抽签；DNA 没编成时 dna_error 记原因（整批 empty 时 auto_retry 看它）
                        **({"dna": dna_record} if dna_record else {}),
                        **({"dna_error": dna_failure} if dna_failure else {}),
                        "gen_modes": mode_record,
                        # 覆盖改动（plan.coverage）：每个槽位的覆盖池与至少改几个；P05 附图读不到时记原因
                        **_coverage_batch_record(slots, accepted, dropped),
                        **({"p05_image_error": image_error} if image_error else {}),
                        # 主题绑定：哪些主题叙事槽位带了 theme_bound（槽位 → 绑定的单元名）
                        **({"theme_bound": theme_record} if theme_record else {}),
                        # 合理性核对：退回重写过的槽位与原因、theme_conflict / coherence_rejected 丢了几个、复核调用
                        **({"coherence": coherence_record} if coherence_record else {}),
                        "counts": dict(counts),
                        "coverage_gaps": gaps,
                        "failed_groups": failed_groups,
                        "dropped": dropped,
                        "picked": [],
                        "model": model,
                        "prompt_version": prompt_version,
                        "call_ids": call_ids,
                    }
                ),
                now_iso(),
                batch_id,
            ),
        )
        if accepted:
            review_id = open_review(
                conn,
                "plan_selection",
                batch_id,
                f"{family_id} 的 {len(accepted)} 个裂变方向待挑选：选中的才出图",
                {
                    "family_id": family_id,
                    "family_version": fam["family_version"],
                    "seed_id": fam["seed_id"],
                    "candidates": len(accepted),
                    "counts": dict(counts),
                },
                batch_id=batch_id,
            )
            if pending_family:
                # 只审一次：系列规则随方向一起认可，不再单独等「批准系列」
                conn.execute(
                    "UPDATE reviews SET status = 'dismissed', note = '并入裂变方向挑选：确认方向时一并认可'"
                    " WHERE subject_type = 'family' AND subject_id = ? AND status = 'open'",
                    (f"{family_id}@v{fam['family_version']}",),
                )
        if backfill:
            dnamod.queue_backfill(
                conn, ctx, source_batch_id=batch_id, family_id=family_id, error=dna_failure
            )
        if exhausted:
            reason = "本轮每个槽位都没出不重复、又成立的新方向"
            conn.execute(
                "UPDATE families SET status = 'exhausted', exhaustion_reason = ?, updated_at = ?"
                " WHERE family_id = ? AND family_version = ?",
                (reason, now_iso(), family_id, fam["family_version"]),
            )
            open_review(
                conn,
                "family_exhausted",
                family_id,
                f"{reason}：需要人工批准新的探索方向或扩大系列范围（不靠换随机种子凑数）",
                {"coverage_gaps": gaps[:20], "dropped": dropped[:10]},
            )
        log_event(
            conn,
            batch_id,
            "batch_planned",
            {
                "family_id": family_id,
                "accepted": len(accepted),
                "counts": dict(counts),
                "dropped": len(dropped),
                "failed_groups": len(failed_groups),
                "candidates": True,
                "hint": hint,
                "plan_unit": slots["mode"],
            },
        )
    return {
        "batch_id": batch_id,
        "family_id": family_id,
        "family_version": fam["family_version"],
        "family_status": fam["status"],
        "hint": hint,
        "status": "proposed" if accepted else "empty",
        "review_id": review_id,
        "accepted": created,
        "counts": dict(counts),
        "slots": slots["counts"],
        "plan_unit": slots["mode"],
        "unit_reason": slots["reason"],
        "swap": swap_record,
        "technique": technique_record,
        "palette": palette_record,
        "richness": richness_record,
        "known": known_record,
        "locks": locks_record,
        "dropped": dropped,
        "coverage_gaps": gaps,
        "failed_groups": failed_groups,
        "exhausted": exhausted,
        "superseded_batches": superseded,
        "dna": dna_record,
        "coherence": coherence_record,
    }


def plan_dna_backfill(
    ctx: Ctx, source_batch_id: str, compiled: dict[str, Any]
) -> dict[str, Any]:
    """原批次策划时 Pattern DNA 没编成：拿补编好的结果单独落一批，只有 DNA 方向（dna_backfill 调）。

    跟原批次同一个系列版本；方向的出图方式照 build_dna_tasks（dna_plus 图生图、dna_only 文生图，参考图授权受限的
    改文生图）。落库后和普通策划一样待挑选，开着方向自动确认时由调用方 directions.auto_confirm。
    """
    src = ctx.db.q1("SELECT * FROM batches WHERE batch_id = ?", (source_batch_id,))
    if src is None:
        raise StageError(f"没有批次 {source_batch_id}")
    family_id = src["family_id"]
    fam = get_family(ctx, family_id, src["family_version"])
    dna_tasks = dnamod.build_dna_tasks(compiled)
    accepted = [(plan_hash(family_id, task), task) for task in dna_tasks]
    restricted = get_seed(ctx, fam["seed_id"]).get("rights_status") == "restricted"
    # 原批次落库时已把这几条 DNA 算进这一轮
    dnamod.assert_round_cap(
        ctx, int(src["size"] or 0) + len(accepted), where=f"{family_id} 补 Pattern DNA"
    )
    counts = Counter(task["kind"] for _, task in accepted)
    dna_record = dnamod.batch_record(compiled, dna_tasks)
    with ctx.db.tx() as conn:
        batch_id = next_id(conn, "batch")
        mode_record = dnamod.assign_gen_modes(
            [task for _, task in accepted],
            ratio_i2i=None,
            ratio_t2i=None,
            rights_restricted=restricted,
            rng=random.Random(f"{family_id}:{batch_id}:mode"),
        )
        conn.execute(
            "INSERT INTO batches(batch_id, family_id, family_version, status, size, created_at, updated_at)"
            " VALUES(?, ?, ?, 'planning', 0, ?, ?)",
            (batch_id, family_id, src["family_version"], now_iso(), now_iso()),
        )
        created = _insert_variants(conn, family_id, src["family_version"], batch_id, accepted)
        conn.execute(
            "UPDATE batches SET status = 'proposed', size = ?, plan_json = ?, updated_at = ? WHERE batch_id = ?",
            (
                len(accepted),
                dumps(
                    {
                        "hint": None,
                        "kinds": None,
                        # 补的是哪个原批次的 DNA（auto_retry 不把这种批次当「最近一个原图批次」）
                        "dna_backfill_of": source_batch_id,
                        "dna": dna_record,
                        "gen_modes": mode_record,
                        "counts": dict(counts),
                        "failed_groups": [],
                        "dropped": [],
                        "picked": [],
                        "model": None,
                        "prompt_version": "pattern-dna",
                        "call_ids": [],
                    }
                ),
                now_iso(),
                batch_id,
            ),
        )
        review_id = open_review(
            conn,
            "plan_selection",
            batch_id,
            f"{family_id} 补出 {len(accepted)} 个 Pattern DNA 方向待挑选：选中的才出图",
            {
                "family_id": family_id,
                "family_version": src["family_version"],
                "seed_id": fam["seed_id"],
                "candidates": len(accepted),
                "counts": dict(counts),
                "dna_backfill_of": source_batch_id,
            },
            batch_id=batch_id,
        )
        log_event(
            conn,
            batch_id,
            "batch_planned",
            {
                "family_id": family_id,
                "accepted": len(accepted),
                "counts": dict(counts),
                "candidates": True,
                "dna_backfill_of": source_batch_id,
            },
        )
    return {
        "batch_id": batch_id,
        "family_id": family_id,
        "family_version": src["family_version"],
        "family_status": fam["status"],
        "hint": None,
        "status": "proposed",
        "review_id": review_id,
        "accepted": created,
        "counts": dict(counts),
        "dna": dna_record,
        "dna_backfill_of": source_batch_id,
    }


def _known_record(
    slots: dict[str, Any],
    swap_info: dict[str, Any],
    check: dict[str, Any] | None,
    off_roster: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """批次里记下的既有角色单元：强制换掉了哪些、各分到的几套原创主体、这一轮前补做的识别；都没有时为 None。
    中文字的强制改写不算（记在 locks）。"""
    forced = [p for p in slots.get("forced") or [] if p.get("forced") == FORCED_KNOWN]
    if not forced and not check:
        return None
    roster = swap_info.get("roster") or {}
    forced_slots = {
        s["slot_id"]
        for s in slots["slots"]
        if any(p.get("forced") == FORCED_KNOWN for p in s.get("forced") or [])
    }
    return {
        "units": [
            {
                "unit_id": p["unit_id"],
                "unit_name": p["unit_name"],
                "source": (p.get("known") or {}).get("source"),
                "casts": roster.get(p["unit_key"], []),
            }
            for p in forced
        ],
        "off_roster": [o for o in off_roster if o["slot_id"] in forced_slots],
        **({"error": swap_info["error"]} if swap_info.get("error") else {}),
        **({"check": check} if check else {}),
    }


def mark_locks(
    accepted: list[tuple[str, dict[str, Any]]], locks: dict[str, Any]
) -> None:
    """有中文字的图：收下的方向都记 no_chinese_text（P06 照它把中文字换成英文、避免项加上汉字）。"""
    if not locks.get(locksmod.CHINESE):
        return
    for _, task in accepted:
        task["no_chinese_text"] = True


def _locks_record(
    locks: dict[str, Any], check: dict[str, Any] | None
) -> dict[str, Any] | None:
    """批次里记下的节日锁与中文字（S02H）：守住的节日、要改成英文的中文字、这一轮前补做的识别；都没有时为 None。"""
    holiday = locks.get(locksmod.HOLIDAY)
    texts = [t["text"] for t in locks.get(locksmod.CHINESE) or []]
    if not holiday and not texts and not check:
        return None
    return {
        **({"holiday": holiday["name"]} if holiday else {}),
        **({"chinese_text": texts} if texts else {}),
        **({"check": check} if check else {}),
    }


# ---------------------------------------------------------------- 二次大变化

# 能当底图的图：出好了的（质检通过 / 预览就绪 / 已入库），被人判了「不要」的不用
BASE_STATUSES = ("qc_pass", "preview_ready", "archived")


def derived_settings(ctx: Ctx) -> dict[str, Any]:
    """plan.derived：{enabled（缺省 false）, count（每个原批次最多几个，缺省 8）, per_parent（每个小变化最多当几次底图，缺省 1）}。"""
    return {
        "enabled": bool(ctx.setting("plan.derived.enabled", False)),
        "count": _count_setting(ctx, "plan.derived.count", 8),
        "per_parent": max(1, _count_setting(ctx, "plan.derived.per_parent", 1)),
    }


def base_for_prompt(base: dict[str, Any]) -> dict[str, Any]:
    """给 P05 / P06 的底图：哪个小变化、标题、它改了什么（换主体在前，每处原来 → 改成写全）。"""
    return {
        "variant_id": base.get("variant_id"),
        "asset_id": base.get("asset_id"),
        "title": base.get("title"),
        "changes": base.get("changes") or [],
    }


def _base_changes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """父方向（小变化）的改动：锚点在前（换主体那处最前）、覆盖改动（标 coverage，截短）在后；
    每处 {field_id, aspect, from, to[, unit_name, unit_en, coverage]}，锚点的 to 写全。"""
    out = []
    for cf in plan.get("changed_fields") or []:
        if not isinstance(cf, dict):
            continue
        covered = bool(cf.get("coverage"))
        limit = COVER_CHANGE_CHARS if covered else CURRENT_CHARS
        item = {
            "field_id": fields.canonical(cf.get("field_id")) or cf.get("field_id"),
            "aspect": change_aspect(cf),
            "from": clip(plain(cf.get("from")), limit),
            "to": clip(plain(cf.get("to")), limit),
        }
        for key in ("unit_name", "unit_en"):
            if cf.get(key):
                item[key] = cf[key]
        if covered:
            item["coverage"] = True
        out.append(item)
    out.sort(key=lambda c: (bool(c.get("coverage")), c["field_id"] != SWAP_FIELD))
    return out


def _base_model_rank(ctx: Ctx) -> dict[str, int]:
    return {m: i for i, m in enumerate(fanout_models(ctx))}


def choose_base_asset(ctx: Ctx, variant_id: str) -> dict[str, Any] | None:
    """父方向出的图里挑一张当底图：出好了、没被判「不要」；按 fanout 顺序（只开一个模型时就是它），同一个模型取最新的。"""
    rank = _base_model_rank(ctx)
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT asset_id, model, status, human_decision, path, created_at FROM assets"
            " WHERE variant_id = ? ORDER BY created_at DESC, asset_id DESC",
            (variant_id,),
        )
        if r["status"] in BASE_STATUSES and r["human_decision"] != "rejected"
    ]
    rows.sort(
        key=lambda r: rank.get(str(r["model"]).removesuffix(EDIT_SUFFIX), len(rank))
    )
    return rows[0] if rows else None


# 二次大变化底图的合理性检查（P19，2026-11-19，plan.derived.base_check）：小变化图自己就有矛盾（文字和主体不是一类、
# 季节或节日的标志物放错了地方）时不当底图，免得二次大变化把矛盾带下去。结论按图记在 base_checks，不重复花钱
BASE_CHECK_PROMPT = "P19"
BASE_CHECK_OFF, BASE_CHECK_CACHED, BASE_CHECK_RUN = "off", "cached", "run"
BASE_PASS, BASE_FAIL = "pass", "fail"


def base_check_enabled(ctx: Ctx) -> bool:
    """plan.derived.base_check（缺省 false）：二次大变化的底图先过合理性检查（P19），不过的不当底图。"""
    return bool(ctx.setting("plan.derived.base_check", False))


def base_checks(ctx: Ctx, asset_ids: list[str]) -> dict[str, dict[str, Any]]:
    """已记下的底图检查结论：{图: {verdict, reason, issues}}。"""
    if not asset_ids:
        return {}
    marks = ",".join("?" for _ in asset_ids)
    return {
        r["asset_id"]: {
            "verdict": r["verdict"],
            "reason": r["reason"] or "",
            "issues": loads(r["issues_json"], []) or [],
        }
        for r in ctx.db.q(
            f"SELECT asset_id, verdict, reason, issues_json FROM base_checks WHERE asset_id IN ({marks})",
            tuple(asset_ids),
        )
    }


def _reference_summary(
    profile: dict[str, Any] | None, locks: dict[str, Any] | None = None
) -> dict[str, Any]:
    """给 P19 的原参考图摘要：总述、印花里的文字、卖点；节日图另带 holiday（底图换了节日判 fail），
    有中文字另带 no_chinese_text（底图上还留着汉字判 fail）。"""
    out = {
        k: (profile or {})[k]
        for k in ("summary", "text_elements", "core_appeal")
        if (profile or {}).get(k)
    }
    holiday = (locks or {}).get(locksmod.HOLIDAY)
    if holiday:
        out["holiday"] = {"name": holiday["name"], "name_en": holiday["name_en"]}
    if (locks or {}).get(locksmod.CHINESE):
        out["no_chinese_text"] = True
    return out


def check_base(
    ctx: Ctx, pick: dict[str, Any], summary: dict[str, Any]
) -> dict[str, Any] | None:
    """一张候选底图过 P19，结论记进 base_checks（事件 base_checked）；检查调用本身失败返回 None：放行、不记，下次再查
    （事件 base_check_failed）。"""
    plan, asset = pick["plan"], pick["asset"]
    asset_id = asset["asset_id"]
    title = direction_summary(plan, pick["axis"])["title"]
    try:
        image = vision_image(ctx, asset_bytes(ctx, asset_id), f"{asset_id}（{title}）")
        out = llm.run_stage(
            ctx,
            BASE_CHECK_PROMPT,
            scope_id=f"base:{asset_id}",
            job_id=f"base:{asset_id}",
            variables={
                "base_direction": {
                    "title": title,
                    "concept": plan.get("concept") or "",
                    "changes": [
                        {"aspect": c.get("aspect"), "to": c.get("to")}
                        for c in _base_changes(plan)
                    ],
                },
                "reference_summary": summary,
            },
            images={"candidate_image": [image]},
        )
    except Exception as exc:  # noqa: BLE001 — 检查失败不挡二次大变化：这张照常能当底图
        with ctx.db.tx() as conn:
            log_event(
                conn,
                asset_id,
                "base_check_failed",
                {
                    "variant_id": pick["variant_id"],
                    "error": f"{type(exc).__name__}：{exc}"[:300],
                },
            )
        return None
    result = out.result
    verdict = (
        result.get("verdict")
        if result.get("verdict") in (BASE_PASS, BASE_FAIL)
        else BASE_PASS
    )
    issues = [
        clip(i, REVIEW_TEXT_CHARS) for i in result.get("issues") or [] if _text(i)
    ]
    reason = (
        clip(result.get("reason"), REVIEW_TEXT_CHARS)
        or "；".join(issues)[:REVIEW_TEXT_CHARS]
    )
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO base_checks(asset_id, variant_id, verdict, reason, issues_json, model, prompt_version,"
            " call_ids_json, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(asset_id) DO UPDATE SET verdict = excluded.verdict, reason = excluded.reason,"
            " issues_json = excluded.issues_json, model = excluded.model, prompt_version = excluded.prompt_version,"
            " call_ids_json = excluded.call_ids_json, created_at = excluded.created_at",
            (
                asset_id,
                pick["variant_id"],
                verdict,
                reason,
                dumps(issues),
                out.model,
                out.prompt_version,
                dumps(out.call_ids),
                now_iso(),
            ),
        )
        log_event(
            conn,
            asset_id,
            "base_checked",
            {"variant_id": pick["variant_id"], "verdict": verdict, "reason": reason},
        )
    return {"verdict": verdict, "reason": reason, "issues": issues}


def gate_bases(
    ctx: Ctx,
    eligible: list[dict[str, Any]],
    fam: dict[str, Any] | None,
    *,
    run: bool,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """候选底图里去掉合理性检查不过的：返回 (留下的, {方向: 原因})。run 时没查过的现查（几张同时查，plan.concurrency），
    否则只看记下的结论（预览不调模型）；检查失败的照常留下。"""
    ids = [e["asset"]["asset_id"] for e in eligible]
    known = base_checks(ctx, ids)
    todo = [e for e in eligible if e["asset"]["asset_id"] not in known]
    if run and todo:
        analysis_id = (fam or {}).get("spec", {}).get("analysis_id") or (fam or {}).get(
            "analysis_id"
        )
        profile = reference_profile(ctx, analysis_id)
        summary = _reference_summary(profile, locksmod.for_analysis(ctx, analysis_id))
        bg.step(ctx, f"二次大变化底图检查：{len(todo)} 张")

        def run_one(pick: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
            try:
                return pick["asset"]["asset_id"], check_base(ctx, pick, summary)
            finally:
                ctx.db.release()

        workers = max(1, min(int(ctx.setting("plan.concurrency", 4) or 1), len(todo)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(run_one, pick) for pick in todo]
            ctx.db.release()
            for future in futures:
                asset_id, found = future.result()
                if found is not None:
                    known[asset_id] = found
    kept: list[dict[str, Any]] = []
    excluded: dict[str, str] = {}
    for e in eligible:
        found = known.get(e["asset"]["asset_id"])
        if found and found["verdict"] == BASE_FAIL:
            excluded[e["variant_id"]] = (
                f"底图合理性不过：{found['reason'] or '；'.join(found['issues'])}"
            )
        else:
            kept.append(e)
    return kept, excluded


def _swap_target(plan: dict[str, Any]) -> str:
    """小变化里换主体换成了什么（规范化），挑父方向时按它轮流挑，不同主体优先。"""
    briefs = _brief_to(plan)
    for cf in plan.get("changed_fields") or []:
        if isinstance(cf, dict) and fields.canonical(cf.get("field_id")) == SWAP_FIELD:
            return normalize_phrase(briefs.get(_change_key(cf)) or cf.get("to"))
    return ""


def _add_target(plan: dict[str, Any]) -> str:
    """小变化里加元素 / 加背景加了什么（规范化，前面带「加」）；没有这一处时为空串。"""
    briefs = _brief_to(plan)
    for cf in plan.get("changed_fields") or []:
        if isinstance(cf, dict) and fields.is_add(cf.get("field_id")):
            text = normalize_phrase(briefs.get(_change_key(cf)) or cf.get("to"))
            return f"加:{text}" if text else ""
    return ""


def _base_target(plan: dict[str, Any], with_adds: bool) -> str:
    """当底图时按什么轮流挑：换成的主体；主体少的图（with_adds）没换主体时按加了什么。"""
    return _swap_target(plan) or (_add_target(plan) if with_adds else "")


def derived_parents(
    ctx: Ctx,
    batch_id: str,
    *,
    parents: list[str] | None = None,
    count: int | None = None,
    level: str | None = None,
    check: str = BASE_CHECK_OFF,
    fam: dict[str, Any] | None = None,
    excluded: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """原批次里能当底图的小变化：改了换主体（D09）、任务出完了、有一张能用的图。主体少的图（level 为 sparse）
    加了元素 / 背景的小变化也能当底图。

    给了 parents（V 编号）只在这些里挑，不能当底图的报错；最多 count 个（缺省 plan.derived.count），按换成的主体
    （或加了什么）轮流挑（不同主体优先，组内顺序按批次号打乱、能复现），每个最多当 plan.derived.per_parent 次底图。
    开着 plan.derived.base_check、没指定 parents 时，候选先过底图合理性检查（gate_bases：check 为 run 时没查过的现查，
    cached 只看记下的结论，off 不查），不过的不挑；传了 excluded 时把它们和原因记进去。"""
    settings = derived_settings(ctx)
    limit = settings["count"] if count is None else max(0, int(count))
    with_adds = level == fields.SPARSE
    eligible: list[dict[str, Any]] = []
    reasons: dict[str, str] = {}
    for row in ctx.db.q(
        "SELECT v.variant_id, v.plan_json, v.axis, j.status AS job_status FROM variants v"
        " LEFT JOIN jobs j ON j.variant_id = v.variant_id WHERE v.batch_id = ? ORDER BY v.variant_id",
        (batch_id,),
    ):
        vid = row["variant_id"]
        plan = loads(row["plan_json"], {}) or {}
        if plan.get("kind") != SMALL:
            reasons[vid] = "不是小变化"
        elif not _base_target(plan, with_adds):
            reasons[vid] = "没有换主体或加元素" if with_adds else "没有换主体"
        elif row["job_status"] != "complete":
            reasons[vid] = "还没出完"
        else:
            asset = choose_base_asset(ctx, vid)
            if asset is None:
                reasons[vid] = "没有能当底图的图"
            else:
                eligible.append(
                    {
                        "variant_id": vid,
                        "plan": plan,
                        "axis": row["axis"],
                        "asset": asset,
                    }
                )
    if parents:
        ok = {e["variant_id"] for e in eligible}
        bad = [p for p in parents if p not in ok]
        if bad:
            raise StageError(
                "这些方向不能当底图："
                + "；".join(
                    f"{p}（{reasons.get(p, f'不在 {batch_id} 里')}）" for p in bad
                )
            )
        eligible = [e for e in eligible if e["variant_id"] in parents]
    elif check != BASE_CHECK_OFF and eligible and base_check_enabled(ctx):
        eligible, gated = gate_bases(ctx, eligible, fam, run=check == BASE_CHECK_RUN)
        if excluded is not None:
            excluded.update(gated)
    rng = random.Random(f"{batch_id}:derive")
    groups: dict[str, list[dict[str, Any]]] = {}
    for e in eligible:
        groups.setdefault(_base_target(e["plan"], with_adds), []).append(e)
    for members in groups.values():
        rng.shuffle(members)
    order = sorted(groups)
    rng.shuffle(order)
    queue = [
        groups[key][i]
        for i in range(max((len(g) for g in groups.values()), default=0))
        for key in order
        if i < len(groups[key])
    ]
    picks: list[dict[str, Any]] = []
    for _ in range(settings["per_parent"]):
        for e in queue:
            if len(picks) >= limit:
                break
            picks.append(e)
    return picks


def _base_info(pick: dict[str, Any]) -> dict[str, Any]:
    plan, asset = pick["plan"], pick["asset"]
    summary = direction_summary(plan, pick["axis"])
    swapped, recolored = _base_swaps(plan)
    return {
        "variant_id": pick["variant_id"],
        "asset_id": asset["asset_id"],
        "model": asset["model"],
        "title": summary["title"],
        "label": asset_label(asset["asset_id"], plan, pick["axis"]),
        "changes": _base_changes(plan),
        # 主题绑定（theme_bound_for）用：底图已经换掉主体的单元、改没改整体配色（不写进方向）
        "swapped_units": swapped,
        "recolored": recolored,
        # 父方向强制换掉的既有角色：底图里已经是原创主体，二次大变化照抄（P06 不改回原角色）
        "originalize": [dict(o) for o in plan.get("originalize") or []],
        # 挑选卡 / 候选表「改了什么」最前面那一行：底图的主体换成了什么、加了什么
        "brief": [
            {**b, "aspect": f"底图·{b.get('aspect')}", "inherited": True}
            for b in summary["brief"]
            if isinstance(b, dict)
            and (
                fields.canonical(b.get("field_id")) == SWAP_FIELD
                or fields.is_add(b.get("field_id"))
            )
        ],
    }


def derived_slots(
    ctx: Ctx,
    fam: dict[str, Any],
    picks: list[dict[str, Any]],
    rng: random.Random,
    used: dict[str, int],
    only_fields: list[str] | None = None,
) -> list[dict[str, Any]]:
    """二次大变化的槽位 D1…：每个底图配一个大字段（主题叙事 / 整体构图 / 绘制技法 / 动态字段里可变、没锁定、
    找得到单元的）。按 plan.derived.quota 先定好动态 / 换画法各几个（这一类没有字段时由其余补），打乱后逐个挑：
    少改过的优先、同一批里分散开；同一个底图出不止一次时不重复字段。only_fields（试策划）只在这几个字段里挑。"""
    pool = unit_pools(ctx, fam)["pools"][BIG]
    if only_fields:
        keep = {fields.canonical(f) or f for f in only_fields}
        pool = [f for f in pool if fields.canonical(f["field_id"]) in keep]
    if not pool:
        raise StageError(
            f"{fam['family_id']} 没有能大改的字段（主题叙事 / 整体构图 / 绘制技法 / 动态字段都不能变或被锁定）："
            "二次大变化做不了"
        )
    n = len(picks)
    groups = quota_split(
        n,
        quota_ratios(ctx, "plan.derived.quota"),
        lambda limits, name, target: n if any(_passes(f, limits) for f in pool) else 0,
    )
    plan = [g for g in groups for _ in range(g["count"])]
    if len(groups) > 1:
        rng.shuffle(plan)
    boost = focus_boost(ctx)
    hits: Counter[str] = Counter()
    by_parent: dict[str, set[str]] = {}
    slots = []
    for i, (pick, group) in enumerate(zip(picks, plan), 1):
        taken = by_parent.setdefault(pick["variant_id"], set())
        allowed = [f for f in pool if _passes(f, group["limits"])] or pool
        options = [f for f in allowed if f["field_id"] not in taken] or allowed
        weights = [
            PICKED_FIELD_DECAY ** hits[f["field_id"]] / (1 + used.get(f["field_id"], 0))
            for f in options
        ]
        if boost is not None:
            weights = [w * boost(f) for w, f in zip(weights, options)]
        info = rng.choices(options, weights=weights)[0]
        hits[info["field_id"]] += 1
        taken.add(info["field_id"])
        quota = group["quota"] if len(groups) > 1 else QUOTA_REST
        slots.append(
            {
                "slot_id": f"{SLOT_PREFIX[DERIVED]}{i}",
                "kind": DERIVED,
                "field_ids": [info["field_id"]],
                "fields": [info],
                "base": _base_info(pick),
                **({"quota": quota} if quota != QUOTA_REST else {}),
            }
        )
    return slots


def _derived_family(
    ctx: Ctx, source_batch_id: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(原批次, 它的系列版本)：原批次要存在、不是二次批次，系列版本要已批准或待认可、按新字段拆过。"""
    row = ctx.db.q1("SELECT * FROM batches WHERE batch_id = ?", (source_batch_id,))
    if not row:
        raise StageError(f"没有批次 {source_batch_id}")
    src = dict(row)
    src["plan"] = loads(src["plan_json"], {}) or {}
    if src["plan"].get("derived_from"):
        raise StageError(
            f"{source_batch_id} 本身是二次大变化批次：只做一层，不再往下派生"
        )
    fam = get_family(ctx, src["family_id"], src["family_version"])
    if fam["status"] not in ("approved", "pending"):
        raise StageError(
            f"{source_batch_id} 基于 {fam['family_id']} v{fam['family_version']}，这个版本已经「{fam['status']}」："
            "二次大变化用不了"
        )
    if not field_based(fam["spec"]):
        raise StageError(legacy_reason(fam.get("seed_id")))
    return src, fam


def source_level(ctx: Ctx, src: dict[str, Any], fam: dict[str, Any]) -> str:
    """原批次策划时的画面丰富度（批次 plan_json.richness）；没记的（之前策划的、开关关着时）按现在的单元清单算。"""
    level = (src["plan"].get("richness") or {}).get("level")
    if level in fields.RICHNESS_LEVELS:
        return level
    return unit_pools(ctx, fam)["richness"]["level"]


def preview_derived(
    ctx: Ctx,
    source_batch_id: str,
    *,
    parents: list[str] | None = None,
    count: int | None = None,
) -> dict[str, Any]:
    """只看二次大变化会挑哪些底图、各配哪个大字段（不调模型、不建批次）。"""
    src, fam = _derived_family(ctx, source_batch_id)
    level = source_level(ctx, src, fam)
    ctx = level_ctx(ctx, level)
    records, _, _ = _history(ctx, fam["family_id"])
    used, _ = _field_usage(records)
    excluded: dict[str, str] = {}
    picks = derived_parents(
        ctx,
        source_batch_id,
        parents=parents,
        count=count,
        level=level,
        check=BASE_CHECK_CACHED,
        fam=fam,
        excluded=excluded,
    )
    slot_list = (
        derived_slots(
            ctx, fam, picks, random.Random(f"{fam['family_id']}:preview-derived"), used
        )
        if picks
        else []
    )
    profile = reference_profile(
        ctx, fam["spec"].get("analysis_id") or fam.get("analysis_id")
    )
    assign_techniques(
        slot_list, records, profile, f"{fam['family_id']}:preview-derived:technique"
    )
    if palette_enabled(ctx):
        assign_palettes(
            slot_list, records, profile, f"{fam['family_id']}:preview-derived:palette"
        )
    theme_bound = attach_theme_bound(slot_list, planning_units(ctx, fam)[0], profile)
    return {
        "source_batch_id": source_batch_id,
        "family_id": fam["family_id"],
        "family_version": fam["family_version"],
        "richness": level,
        **({"theme_bound": theme_bound} if theme_bound else {}),
        # 底图合理性检查（P19）已记下不过的小变化（预览不现查，没查过的照常算候选）
        **({"base_check_excluded": excluded} if excluded else {}),
        "slots": [
            {
                "slot_id": s["slot_id"],
                "field": fields.label(s["field_ids"][0]),
                "base": s["base"]["variant_id"],
                "base_title": s["base"]["title"],
                "base_asset": s["base"]["asset_id"],
                **({"quota": s["quota"]} if s.get("quota") else {}),
                **(
                    {"technique_to": s["technique"]["technique_to"]}
                    if (s.get("technique") or {}).get("technique_to")
                    else {}
                ),
                **(
                    {"palette_to": s["palette"]["palette_to"]}
                    if (s.get("palette") or {}).get("palette_to")
                    else {}
                ),
            }
            for s in slot_list
        ],
    }


def plan_derived(
    ctx: Ctx,
    source_batch_id: str,
    *,
    parents: list[str] | None = None,
    count: int | None = None,
    step: str | None = None,
    dry_run: bool = False,
    only_fields: list[str] | None = None,
) -> dict[str, Any]:
    """二次大变化：以原批次里换了主体的小变化出的图为底图，各策划一个单字段大改（P05 组类型 derived）。

    方向写进新批次（plan_json.derived_from = 原批次），变体记父方向与第 2 代、plan_json.base；计划指纹与方向签名带
    底图，同一个大改落在不同底图上不算重复。和以原图为底的策划一样只出候选、开「裂变方向」待审，不标系列耗尽。
    dry_run（试策划）：照常挑底图（含底图检查）、调 P05 与复核，返回方向与丢弃原因，不建批次、不写方向；
    only_fields 只在这几个大字段里挑。"""
    src, fam = _derived_family(ctx, source_batch_id)
    family_id = fam["family_id"]
    # 节日与中文字识别（S02H）：原批次之前没识别成的这里补一次（底图检查和策划都要用）
    locks_check = locksmod.ensure(ctx, fam)
    locks = locksmod.for_analysis(
        ctx, fam["spec"].get("analysis_id") or fam.get("analysis_id")
    )
    waiting = [
        b["batch_id"]
        for b in proposed_batches(ctx, family_id)
        if b["family_version"] == fam["family_version"]
    ]
    if waiting and not dry_run:
        raise StageError(
            f"{family_id} 还有一批方向待挑选（{waiting[0]}）：先挑完，或点「都不满意，换一批」"
        )
    # 个数、每个底图几次、配额按原批次那张图的画面丰富度那一档读
    level = source_level(ctx, src, fam)
    ctx = level_ctx(ctx, level)
    records, _, _ = _history(ctx, family_id)
    used, _ = _field_usage(records)
    excluded: dict[str, str] = {}
    picks = derived_parents(
        ctx,
        source_batch_id,
        parents=parents,
        count=count,
        level=level,
        check=BASE_CHECK_RUN,
        fam=fam,
        excluded=excluded,
    )
    if not picks:
        raise StageError(
            f"{source_batch_id} 里没有能当底图的小变化：要改了换主体（主体少的图也可以是加了元素）、"
            "已经出完、有一张没被判「不要」的图"
            + (f"；另有 {len(excluded)} 张没过底图合理性检查" if excluded else "")
        )
    if dry_run:
        batch_id = dry_batch_id()
    else:
        with ctx.db.tx() as conn:
            batch_id = next_id(conn, "batch")
            conn.execute(
                "INSERT INTO batches(batch_id, family_id, family_version, status, size, created_at, updated_at)"
                " VALUES(?, ?, ?, 'planning', 0, ?, ?)",
                (batch_id, family_id, fam["family_version"], now_iso(), now_iso()),
            )
    slot_list = derived_slots(
        ctx,
        fam,
        picks,
        random.Random(f"{family_id}:{batch_id}"),
        used,
        only_fields=only_fields,
    )
    groups = _groups(
        {"slots": slot_list},
        None,
        None,
        per_call=_count_setting(ctx, "plan.slots_per_call", 4) or 1,
    )
    spec = fam["spec"]
    prompt_spec = _spec_for_prompt(spec)
    profile = reference_profile(ctx, spec.get("analysis_id") or fam.get("analysis_id"))
    technique_info = assign_techniques(
        slot_list, records, profile, f"{family_id}:{batch_id}:technique"
    )
    palette_info = (
        assign_palettes(slot_list, records, profile, f"{family_id}:{batch_id}:palette")
        if palette_enabled(ctx)
        else {}
    )
    by_field = field_history(records)
    record = {"derived_from": source_batch_id, "kinds": [DERIVED]}
    if level != fields.NORMAL:
        record["richness"] = level
    if excluded:
        # 底图合理性检查（P19）不过、这一轮没拿来当底图的小变化：方向 → 原因
        record["base_check"] = {"excluded": excluded}
    theme_record = attach_theme_bound(slot_list, planning_units(ctx, fam)[0], profile)
    if theme_record:
        record["theme_bound"] = theme_record
    locks_record = _locks_record(locks, locks_check)
    if locks_record:
        record["locks"] = locks_record

    def variables_for(group: dict[str, Any]) -> dict[str, Any]:
        plan_group, index = _group_input(group, by_field, [], None, locks)
        return {
            "approved_family_spec": prompt_spec,
            "reference_profile": profile,
            "plan_group": plan_group,
            "completed_plan_index": index,
            "rejected_patterns": {
                "family_exclude": spec.get("exclude", []),
                "note": "completed_plan_index 里状态是「没选」的方向是人挑选时没选的，不要换个说法再提",
            },
            "user_direction_request": NO_REQUEST,
        }

    image_errors: dict[str, str] = {}
    image_cache: dict[str, list[Any]] = {}

    def group_images(group: dict[str, Any]) -> list[Any]:
        # 同一组的底图 P05 与复核共用，只读一次
        if group["key"] not in image_cache:
            image_cache[group["key"]] = derived_plan_images(ctx, group, image_errors)
        return image_cache[group["key"]]

    review_settings = coherence_settings(ctx)
    checks: dict[str, GroupCheck | None] = {}

    def review_for(group: dict[str, Any]) -> CoherenceReviewer | None:
        if review_settings is None or DERIVED not in review_settings["kinds"]:
            return None
        return CoherenceReviewer(
            ctx,
            batch_id,
            group,
            profile=profile,
            images=lambda: group_images(group),
            holiday=locks[locksmod.HOLIDAY],
        )

    outputs, failures = _run_groups(
        ctx,
        batch_id,
        groups,
        step or "策划二次大变化",
        variables_for,
        record,
        images_for=group_images,
        review_for=review_for,
        checks=checks,
    )
    if image_errors:
        record["p05_image_error"] = image_errors

    def prepare(task: dict[str, Any], slot: dict[str, Any]) -> None:
        task["base"] = {
            k: v
            for k, v in slot["base"].items()
            if k not in ("brief", "originalize", "swapped_units", "recolored")
        }
        if slot["base"].get("originalize"):
            task["originalize"] = [
                {**o, "in_base": True} for o in slot["base"]["originalize"]
            ]

    check_technique, off_technique = technique_guard()
    check_palette, off_palette = palette_guard()

    def finish(task: dict[str, Any], slot: dict[str, Any]) -> str | None:
        # 同一批里换成了同一种画法大类 / 色彩基调：后出来的丢掉
        dropped = check_technique(task, slot) or (
            check_palette(task, slot) if palette_info else None
        )
        if dropped:
            return dropped
        # 简述最前面补上底图的换主体 / 加了什么：挑选卡、候选表「改了什么」一眼看出是在哪张底图上做的大改
        task["brief"] = list(slot["base"]["brief"]) + list(task.get("brief") or [])
        return None

    collected = _collect_tasks(
        family_id,
        groups,
        outputs,
        failures,
        records,
        slot_list,
        prepare=prepare,
        finish=finish,
        checks=checks,
    )
    accepted = collected["accepted"]
    mark_locks(accepted, locks)
    coherence_record = _coherence_record(checks, collected["dropped"])
    if dry_run:
        return {
            **dry_run_result(fam, batch_id, slot_list, collected, coherence_record),
            "derived_from": source_batch_id,
            **({"base_check_excluded": excluded} if excluded else {}),
            **({"locks": locks_record} if locks_record else {}),
        }
    if coherence_record:
        record["coherence"] = coherence_record
    ratio = dnamod.mode_ratio(ctx)
    seed_row = get_seed(ctx, fam["seed_id"])
    mode_record = dnamod.assign_gen_modes(
        [task for _, task in accepted],
        ratio_i2i=ratio[0] if ratio else None,
        ratio_t2i=ratio[1] if ratio else None,
        rights_restricted=seed_row.get("rights_status") == "restricted",
        rng=random.Random(f"{family_id}:{batch_id}:mode"),
    )
    counts = Counter(task["kind"] for _, task in accepted)
    technique_record = _technique_record(technique_info, off_technique)
    palette_record = _technique_record(palette_info, off_palette)
    quotas = Counter(s["quota"] for s in slot_list if s.get("quota"))
    review_id = None
    with ctx.db.tx() as conn:
        created = _insert_variants(
            conn, family_id, fam["family_version"], batch_id, accepted
        )
        conn.execute(
            "UPDATE batches SET status = ?, size = ?, plan_json = ?, updated_at = ? WHERE batch_id = ?",
            (
                "proposed" if accepted else "empty",
                len(accepted),
                dumps(
                    {
                        **record,
                        **(
                            {"technique": technique_record}
                            if technique_record is not None
                            else {}
                        ),
                        **(
                            {"palette": palette_record}
                            if palette_record is not None
                            else {}
                        ),
                        **({"derived_quota": dict(quotas)} if quotas else {}),
                        "gen_modes": mode_record,
                        "hint": None,
                        "slots": {DERIVED: len(slot_list), "total": len(slot_list)},
                        "slot_fields": {
                            s["slot_id"]: s["field_ids"] for s in slot_list
                        },
                        "slot_bases": {
                            s["slot_id"]: s["base"]["variant_id"] for s in slot_list
                        },
                        "bases": {
                            s["base"]["variant_id"]: s["base"]["asset_id"]
                            for s in slot_list
                        },
                        "counts": dict(counts),
                        "coverage_gaps": collected["gaps"],
                        "failed_groups": collected["failed_groups"],
                        "dropped": collected["dropped"],
                        "picked": [],
                        "model": collected["model"],
                        "prompt_version": collected["prompt_version"],
                        "call_ids": collected["call_ids"],
                    }
                ),
                now_iso(),
                batch_id,
            ),
        )
        if accepted:
            review_id = open_review(
                conn,
                "plan_selection",
                batch_id,
                f"{family_id} 的 {len(accepted)} 个二次大变化方向待挑选：选中的才出图",
                {
                    "family_id": family_id,
                    "family_version": fam["family_version"],
                    "seed_id": fam["seed_id"],
                    "candidates": len(accepted),
                    "counts": dict(counts),
                    "derived_from": source_batch_id,
                },
                batch_id=batch_id,
            )
        log_event(
            conn,
            batch_id,
            "batch_planned",
            {
                "family_id": family_id,
                "accepted": len(accepted),
                "counts": dict(counts),
                "dropped": len(collected["dropped"]),
                "failed_groups": len(collected["failed_groups"]),
                "candidates": True,
                "derived_from": source_batch_id,
            },
        )
    return {
        "batch_id": batch_id,
        "family_id": family_id,
        "family_version": fam["family_version"],
        "family_status": fam["status"],
        "hint": None,
        "status": "proposed" if accepted else "empty",
        "review_id": review_id,
        "accepted": created,
        "counts": dict(counts),
        "slots": {DERIVED: len(slot_list), "total": len(slot_list)},
        "derived_from": source_batch_id,
        "parents": list(dict.fromkeys(p["variant_id"] for p in picks)),
        "richness": level,
        "technique": technique_record,
        "palette": palette_record,
        "dropped": collected["dropped"],
        "coverage_gaps": collected["gaps"],
        "failed_groups": collected["failed_groups"],
        "exhausted": False,
        "superseded_batches": [],
    }
