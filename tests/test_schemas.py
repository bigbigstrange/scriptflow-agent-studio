import pytest
from pydantic import ValidationError

from dev_bridge.schemas import (
    CodexExecutionReport,
    PlannerResponse,
    PlanStep,
    PostReviewVerdict,
    TaskPlan,
    to_openai_strict_schema,
)


def test_modify_file_requires_anchor() -> None:
    with pytest.raises(ValidationError, match="anchor"):
        PlanStep(
            step_no=1,
            action="modify_file",
            target="app/demo.py",
            anchor=None,
            instruction="修改 demo 函数返回值",
            verification="uv run pytest",
            fail_condition="测试失败则停机",
        )


def test_step_numbers_must_be_contiguous() -> None:
    with pytest.raises(ValidationError, match="连续递增"):
        TaskPlan(
            task_id="TASK-001",
            overall_goal="验证步骤编号校验",
            steps=[
                PlanStep(
                    step_no=2,
                    action="create_file",
                    target="app/a.py",
                    instruction="创建模块 a.py 并导出 foo()",
                    verification="uv run python -c 'import app.a'",
                    fail_condition="导入失败则停机",
                )
            ],
            definition_of_done="模块可导入",
        )


def test_need_more_context_requires_files_or_questions() -> None:
    with pytest.raises(ValidationError):
        PlannerResponse(status="need_more_context", rationale="缺少上下文")

    valid = PlannerResponse(
        status="need_more_context",
        requested_files=["app/config.py"],
        rationale="需要查看配置字段定义",
    )
    assert valid.requested_files == ["app/config.py"]


def test_openai_strict_schema_sets_additional_properties_false() -> None:
    schema = to_openai_strict_schema(CodexExecutionReport)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"].keys())
    for def_schema in schema.get("$defs", {}).values():
        if def_schema.get("type") == "object":
            assert def_schema["additionalProperties"] is False
            assert set(def_schema["required"]) == set(def_schema["properties"].keys())


def test_replan_delta_requires_delta_plan() -> None:
    with pytest.raises(ValidationError, match="delta_plan"):
        PostReviewVerdict(
            verdict="REPLAN_DELTA",
            alignment_score=60,
            deviations=["缺少字段"],
            next_action_summary="需补丁修复",
        )
