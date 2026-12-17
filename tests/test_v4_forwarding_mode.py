import pytest
from pathlib import Path

from forwarding.mode import ForwardingMode, get_forwarding_mode


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ForwardingMode.DISABLED),
        ("", ForwardingMode.DISABLED),
        ("active", ForwardingMode.ACTIVE),
        (" ACTIVE ", ForwardingMode.ACTIVE),
        ("canary", ForwardingMode.CANARY),
        ("disabled", ForwardingMode.DISABLED),
    ],
)
def test_forwarding_mode_parses_supported_values(raw, expected):
    assert get_forwarding_mode(raw) is expected


def test_forwarding_mode_rejects_unknown_values():
    with pytest.raises(ValueError, match="FORWARDING_MODE"):
        get_forwarding_mode("shadow")


def test_disabled_mode_never_connects_to_telegram():
    mode = ForwardingMode.DISABLED

    assert mode.connect_telegram is False
    assert mode.capture_events is False
    assert mode.deliver_messages is False


def test_canary_mode_captures_without_delivery_side_effects():
    mode = ForwardingMode.CANARY

    assert mode.connect_telegram is True
    assert mode.capture_events is True
    assert mode.deliver_messages is False


def test_active_mode_enables_the_complete_forwarding_runtime():
    mode = ForwardingMode.ACTIVE

    assert mode.connect_telegram is True
    assert mode.capture_events is True
    assert mode.deliver_messages is True


def test_web_state_exposes_mode_and_allows_disabled_dashboard():
    source = (ROOT / "web/app/core/app_state.py").read_text(encoding="utf-8")

    assert 'mode is ForwardingMode.DISABLED' in source
    assert '"forwarding_mode": mode.value' in source
    assert '"delivery_enabled": mode.deliver_messages' in source


def test_dashboard_makes_non_active_modes_visible_and_disables_delivery_actions():
    source = (ROOT / "web/app/templates/dashboard.html").read_text(encoding="utf-8")

    assert "data.mode === 'disabled'" in source
    assert "data.mode === 'canary'" in source
    assert "data.delivery_enabled" in source
    assert "sendTestBtn.disabled" in source


def test_send_test_api_is_active_mode_only():
    source = (ROOT / "web/app/routes/bot_control.py").read_text(encoding="utf-8")

    assert "ForwardingMode.ACTIVE" in source
    assert "仅 active 模式允许发送测试消息" in source
