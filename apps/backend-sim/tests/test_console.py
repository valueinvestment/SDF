from agents.console import console_safe


def test_non_ascii_is_escaped_and_newlines_kept():
    out = console_safe("고장\nok")
    assert out.isascii()
    assert out.endswith("\nok")
    assert "\\uace0" in out


def test_ascii_passes_through():
    assert console_safe('{"a": 1}') == '{"a": 1}'
