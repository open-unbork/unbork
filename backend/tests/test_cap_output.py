"""``cap_output`` keeps a long playbook output's start and end."""

from app.ansible_runtime.runner import MAX_OUTPUT_BYTES, cap_output


def test_short_output_is_unchanged():
    assert cap_output("ok\n") == "ok\n"
    text = "x" * MAX_OUTPUT_BYTES
    assert cap_output(text) == text


def test_long_output_keeps_the_error_at_the_end():
    # On omv a kernel changelog filled the first megabyte and the dpkg error
    # that failed the run came after it.
    text = "PLAY [all]\n" + "changelog line\n" * 200_000 + "E: dpkg returned an error code (1)\n"
    out = cap_output(text, 10_000)
    assert len(out.encode()) <= 10_000
    assert out.startswith("PLAY [all]\n")
    assert out.endswith("E: dpkg returned an error code (1)\n")
    assert "the middle is left out" in out


def test_multibyte_text_stays_within_the_limit():
    text = "å" * 50_000
    out = cap_output(text, 1_000)
    assert len(out.encode()) <= 1_000
    assert out.endswith("å")
