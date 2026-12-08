"""质检抽样只记不修（2026-11-06）：qc.sample 按方向类型抽一部分出图跑 P07（按任务号确定性抽，没抽中的标「未经质检」进选款）；
qc.observe_only 时抽中的只记模型结论（observed_decision、fail 项进选款卡「质检抽检」一行），不自动修复、不淘汰；
`podctl report qc` 汇总判定分布与 fail 最多的检查项；doctor 写清模式。"""

from __future__ import annotations

import pytest
from conftest import reopen, set_config
from podflow import cli, doctor, report, review
from podflow.stages import job as jobmod
from podflow.stages.common import ConfigError, qc_sample_rate, qc_sample_rates
from podflow.util import loads
from podflow.worker import Worker
from test_pipeline import bootstrap
from test_qc_rules import one_model


def test_sample_config_and_deterministic_draw(home) -> None:
    """没配 = 全部质检；配了的类型按比例抽、没配的类型不抽；同一个任务每次算都一样；写错报配置错。"""
    ctx = reopen(home)
    assert qc_sample_rates(ctx) is None and qc_sample_rate(ctx, "small") == 1.0
    assert jobmod.qc_sampled(ctx, "J1", "small") == (True, 1.0)
    set_config(home, "qc.sample", {"small": 0.3})
    ctx = reopen(home)
    assert qc_sample_rates(ctx) == {"small": 0.3}
    assert qc_sample_rate(ctx, "small") == 0.3 and qc_sample_rate(ctx, "big") == 0.0
    assert jobmod.qc_sampled(ctx, "J1", "big") == (False, 0.0)
    draws = {jobmod.qc_sampled(ctx, f"J{i}", "small")[0] for i in range(200)}
    assert draws == {True, False}
    hits = sum(jobmod.qc_sampled(ctx, f"J{i}", "small")[0] for i in range(1000))
    assert 220 <= hits <= 380
    assert all(
        jobmod.qc_sampled(ctx, "J7", "small") == jobmod.qc_sampled(ctx, "J7", "small") for _ in range(3)
    )
    for bad in ({"tiny": 0.5}, {"small": 1.5}, {"small": "x"}, ["small"]):
        set_config(home, "qc.sample", bad)
        with pytest.raises(ConfigError, match="qc.sample"):
            qc_sample_rates(reopen(home))
        check = doctor._qc_check(reopen(home))
        assert check["ok"] is False and "qc.sample" in check["detail"]
    set_config(home, "qc.sample", {"small": 0.3, "derived": 0})
    set_config(home, "qc.observe_only", True)
    detail = doctor._qc_check(reopen(home))["detail"]
    assert "抽样质检：小变化 30%" in detail and "只记不修" in detail and "二次大变化" not in detail
    set_config(home, "qc.sample", {})
    set_config(home, "qc.observe_only", False)
    detail = doctor._qc_check(reopen(home))["detail"]
    assert "全部出图都质检" in detail and "自动修复" in detail


def _sampling_home(home, *, rate: float, observe: bool = True):
    one_model(home)
    set_config(home, "qc.sample", {"small": rate, "big": rate})
    set_config(home, "qc.observe_only", observe)
    return reopen(home)


def test_unsampled_jobs_skip_qc_and_say_why(home, fake, seed_image) -> None:
    """抽样率 0：不调 P07，图标「质检抽样未抽中」进选款，卡片 / 待选项里看得到原因。"""
    ctx = _sampling_home(home, rate=0)
    bootstrap(ctx, seed_image, limit=1)
    Worker(ctx, max_minutes=5).run()
    assert fake.stage_counts["P07"] == 0
    assert ctx.db.scalar("SELECT status FROM assets") == "archived"
    qc = loads(ctx.db.scalar("SELECT qc_json FROM assets"))
    assert qc["decision"] == "unchecked" and qc["reason"].startswith("质检抽样未抽中（qc.sample.")
    item = review.list_reviews(ctx, types=["asset_selection"])[0]
    assert item["payload"]["qc_unchecked"].startswith("质检抽样未抽中")
    out = report.qc_report(ctx, 7)
    kind = next(iter(out["by_kind"].values()))
    assert kind["not_sampled"] == 1 and kind["sampled"] == 0


def test_observe_only_records_the_verdict_without_repairing(home, fake, seed_image) -> None:
    """抽中 + 只记不修：模型判修复，图照常进选款（不出修复图、不淘汰），qc_json 记 observed_decision，
    选款项带 qc_observed，卡片写「质检抽检：观察判定「需修复」」；报表按判定分布统计。"""
    ctx = _sampling_home(home, rate=1.0)
    bootstrap(ctx, seed_image, limit=1)
    fake.qc_queue = ["repair"]
    Worker(ctx, max_minutes=5).run()
    assert fake.stage_counts["P07"] == 1
    assets = ctx.db.q("SELECT status, qc_json, repair_depth FROM assets")
    assert [a["status"] for a in assets] == ["archived"] and assets[0]["repair_depth"] == 0
    qc = loads(assets[0]["qc_json"])
    assert qc["mode"] == "observe" and qc["observed_decision"] == "repair"
    assert qc["decision"] == "pass" and qc["model_decision"] == "repair"
    assert qc["observed_repair"] == ["修正右下多出的爪子"] and qc["flagged"] is True
    assert not [p for p in fake.image_payloads() if "images" in p["vendor_params"]]
    item = review.list_reviews(ctx, types=["asset_selection"])[0]
    assert item["payload"]["qc_observed"] == "repair" and not item["payload"]["qc_unchecked"]
    from podflow import ui

    card = str(ui.review_view(ctx, item))
    assert "质检抽检：观察判定「需修复」，未自动修复" in card
    out = report.qc_report(ctx, 7)
    assert out["observe_only"] is True and out["sample"] == {"small": 1.0, "big": 1.0}
    kind = next(iter(out["by_kind"].values()))
    assert kind["sampled"] == 1 and kind["decisions"] == {"repair": 1}
    assert kind["not_sampled"] == 0 and out["top_fail_checks"] == []
    # 命令行同一份报表
    assert cli.main(["report", "qc", "--days", "3"]) == 0


def test_observe_only_keeps_pass_as_pass_and_flags_fails(home, fake, seed_image) -> None:
    """只记不修：判通过的照旧；有 fail 项的判定（pass_with_fail → repair）把 fail 项写进存疑行，报表统计到 fail 项。"""
    ctx = _sampling_home(home, rate=1.0)
    bootstrap(ctx, seed_image, limit=1)
    fake.qc_queue = ["pass_with_fail"]
    Worker(ctx, max_minutes=5).run()
    qc = loads(ctx.db.scalar("SELECT qc_json FROM assets"))
    assert qc["observed_decision"] == "repair" and qc["decision"] == "pass"
    assert qc["flags"] == ["肢体结构：多一只爪"]
    item = review.list_reviews(ctx, types=["asset_selection"])[0]
    assert item["payload"]["qc_flags"] == ["肢体结构：多一只爪"] and item["payload"]["qc_observed"] == "repair"
    out = report.qc_report(ctx, 7)
    assert out["top_fail_checks"] == [{"criterion": "肢体结构", "count": 1}]


def test_sampled_without_observe_repairs_as_before(home, fake, seed_image) -> None:
    """抽中、没开只记不修：判修复的照旧自动修复（和没有抽样时一样）。"""
    ctx = _sampling_home(home, rate=1.0, observe=False)
    bootstrap(ctx, seed_image, limit=1)
    fake.qc_queue = ["repair", "pass"]
    Worker(ctx, max_minutes=5).run()
    statuses = [a["status"] for a in ctx.db.q("SELECT status FROM assets ORDER BY asset_id")]
    assert statuses == ["superseded", "archived"]
    assert fake.stage_counts["P07"] == 2
