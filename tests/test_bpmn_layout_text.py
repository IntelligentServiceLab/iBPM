"""Shared sizing regression without changing DOT conversion semantics."""
import pytest

from app.services.bpmn_layout_text import activity_size, task_label_lines


@pytest.mark.parametrize("label", ["", "Review application", "a" * 100,
    "创建内容设计视觉素材选择推广渠道" * 3, "CRM审批与CustomerFollowup" * 3])
def test_names_are_retained_and_sizing_does_not_assert(label):
    assert "".join(task_label_lines(label)).replace(" ", "") == label.replace(" ", "")
    for scale in (1.0, 1.5):
        width, height = activity_size(label, text_scale=scale)
        assert width >= 180 and height >= 80


def test_existing_repository_dimensions_are_unchanged():
    assert task_label_lines("Review application") == ("Review application",)
    assert activity_size("Review application") == (180.0, 80.0)
    assert task_label_lines("Receive and review the customer application") == (
        "Receive and review the", "customer application")
