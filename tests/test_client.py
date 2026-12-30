import json
import stat

import pytest

from labelproof.client import CallFailed, ClaudeCLI, LlamaServer, SpendRefused, spend_guard

KEY = "sk-not-a-real-key"


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY"):
        monkeypatch.delenv(k, raising=False)


def test_success_reports_usage_and_latency(stub, good):
    r = LlamaServer(stub.url).call("s", "u", {})
    assert json.loads(r.text) == good and r.stop_reason == "end_turn" and r.model == "stub"
    assert (r.input_tokens, r.cache_read_tokens, r.output_tokens) == (60, 40, 20) and r.latency_ms is not None


@pytest.mark.parametrize(("mode", "reason", "retryable", "status"), [
    ("429", "rate_limited", True, 429), ("500", "api_error", True, 500), ("400", "api_error", False, 400),
    ("context", "input_too_large", False, 400), ("broken_http", "api_error", True, None)])
def test_each_failure_gets_its_reason(stub, mode, reason, retryable, status):
    stub.mode = mode
    with pytest.raises(CallFailed) as e:
        LlamaServer(stub.url).call("s", "u", {})
    assert (e.value.reason, e.value.retryable, e.value.reply.http_status) == (reason, retryable, status)
    assert e.value.reply.latency_ms is not None


def test_a_timeout_is_retryable(stub):
    client, stub.delay = LlamaServer(stub.url, timeout=0.2), 1
    with pytest.raises(CallFailed) as e:
        client.call("s", "u", {})
    assert (e.value.reason, e.value.retryable) == ("api_error", True)


def test_a_cut_off_answer_is_reported_as_such(stub):
    stub.mode = "length"
    assert LlamaServer(stub.url).call("s", "u", {}).stop_reason == "max_tokens"


def test_input_over_the_window_is_refused_before_sending(stub):
    stub.context = 1_000
    with pytest.raises(CallFailed) as e:
        LlamaServer(stub.url, max_output=500).call("s", "x" * 2_100, {})
    assert e.value.reason == "input_too_large" and stub.requests == []


def test_only_a_server_on_this_computer_is_allowed():
    with pytest.raises(SpendRefused):
        LlamaServer("https://api.example.com")


def test_a_missing_server_is_named_with_what_to_do():
    with pytest.raises(OSError, match=r"no model server answers at http://127\.0\.0\.1:9\. Start llama-server with --port 9"):
        LlamaServer("http://127.0.0.1:9")


@pytest.mark.parametrize("name", ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY"])
def test_a_zero_budget_refuses_a_paid_key_without_printing_it(name):
    with pytest.raises(SpendRefused, match=name) as e:
        spend_guard(0, {name: KEY})
    assert KEY not in str(e.value)
    spend_guard(5, {name: KEY})
    spend_guard(0, {})


@pytest.fixture
def fake_claude(tmp_path):
    """A stand-in for the claude command that records how it was called and prints a canned result."""
    def make(result) -> str:
        (tmp_path / "result").write_text(result if isinstance(result, str) else json.dumps(result))
        exe = tmp_path / "claude"
        exe.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {tmp_path}/args\ncat > {tmp_path}/stdin\npwd > {tmp_path}/cwd\ncat {tmp_path}/result\n')
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        return str(exe)
    make.dir = tmp_path
    return make


def result(**kw):
    return {"type": "result", "subtype": "success", "is_error": False, "stop_reason": "end_turn", "session_id": "s1", "total_cost_usd": 0.03,
            "usage": {"input_tokens": 5, "output_tokens": 7, "cache_read_input_tokens": 11}, "modelUsage": {"m-1": {}}, **kw}


def test_claude_answer_is_read_and_the_label_goes_through_stdin(fake_claude, good):
    r = ClaudeCLI("m", binary=fake_claude(result(structured_output=good))).call("sys", "LABEL TEXT", {"a": 1})
    assert json.loads(r.text) == good and r.stop_reason == "end_turn" and r.model == "m-1"
    assert (r.input_tokens, r.cache_read_tokens, r.output_tokens, r.cost_usd) == (5, 11, 7, 0.0)
    d = fake_claude.dir
    assert (d / "stdin").read_text(encoding="utf-8") == "LABEL TEXT" and "LABEL TEXT" not in (d / "args").read_text(encoding="utf-8")
    args = (d / "args").read_text(encoding="utf-8").split("\n")
    assert args[args.index("--tools") + 1] == ""  # the model gets no tools


@pytest.mark.parametrize(("out", "reason"), [
    ({"is_error": True, "result": "usage limit reached"}, "rate_limited"),
    ({"is_error": True, "api_error_status": 500, "result": "x"}, "api_error"),
    ({"is_error": True, "subtype": "error_max_structured_output_retries"}, "schema_invalid")])
def test_claude_failures(fake_claude, out, reason):
    with pytest.raises(CallFailed) as e:
        ClaudeCLI("m", binary=fake_claude(result(**out))).call("s", "u", {})
    assert e.value.reason == reason


def test_claude_refusal_and_garbage(fake_claude):
    assert ClaudeCLI("m", binary=fake_claude(result(stop_reason="refusal", result="no"))).call("s", "u", {}).stop_reason == "refusal"
    with pytest.raises(CallFailed, match="api_error"):
        ClaudeCLI("m", binary=fake_claude("not json")).call("s", "u", {})


def test_claude_is_never_started_with_a_paid_key_on_a_zero_budget(fake_claude, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    exe = fake_claude(result())
    with pytest.raises(SpendRefused):
        ClaudeCLI("m", binary=exe)
    assert not (fake_claude.dir / "args").exists()
