"""Independent HTTPS reviews with isolated, host-scored synthetic test rounds."""

import http.client
import json
import os
import re
import subprocess
from pathlib import Path

from . import dynamic
from .qualification import AuditError, digest, encode, now

PROMPT = Path(__file__).with_name("prompt.md")
CATEGORIES = {"statistics", "privacy", "code_safety", "robustness", "reproducibility", "applicability"}
# Provider, endpoint, key variable and API identity are controlled by the runner.
PROVIDERS = {
    "claude": ("anthropic", "api.anthropic.com", "ANTHROPIC_API_KEY", "messages/2023-06-01"),
    "gpt": ("openai", "api.openai.com", "OPENAI_API_KEY", "responses/v1"),
    "gemini": ("google", "generativelanguage.googleapis.com", "GEMINI_API_KEY", "generateContent/v1beta"),
}


def select(implementation, models):
    if (not implementation or len(set(implementation)) != len(implementation)
            or (implementation != ["human"] and not set(implementation) <= PROVIDERS.keys())):
        raise AuditError("declare all implementation model families, or human alone")
    if len(models) != 2:
        raise AuditError("exactly two reviewers required")
    used = set(implementation)
    reviewers = []
    for model in models:
        family = model.partition("-")[0]
        if (family not in PROVIDERS or not re.fullmatch(r"[a-z]+-[a-zA-Z0-9][a-zA-Z0-9._-]{0,100}", model)
                or model.endswith("-latest")):
            raise AuditError("use an exact claude-, gpt- or gemini- model ID")
        if family in used:
            raise AuditError("reviewers must be independent of each other and implementation")
        used.add(family)
        provider, _, _, tool = PROVIDERS[family]
        reviewers.append({"provider": provider, "family": family, "tool": tool,
                          "tool_version": "airlock-review-v2", "requested_model": model})
    return reviewers


def check_credentials(reviewers):
    for reviewer in reviewers:
        variable = PROVIDERS[reviewer["family"]][2]
        if not os.environ.get(variable):
            raise AuditError(f"missing {variable}")


def distinct(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise AuditError("duplicate JSON key")
    return value


def post(host, path, headers, body):
    # Fixed TLS hosts. No redirects or inherited base URLs. Never log the request or error body.
    conn = http.client.HTTPSConnection(host, timeout=180)
    try:
        conn.request("POST", path, encode(body), {"Content-Type": "application/json", **headers})
        response = conn.getresponse()
        if response.status != 200:
            raise AuditError(f"HTTP {response.status}")
        content = response.read(1_000_001)
        if len(content) > 1_000_000:
            raise AuditError("response too large")
        return json.loads(content, object_pairs_hook=distinct)
    finally:
        conn.close()


def request(reviewer, prompt, evidence):
    family = reviewer["family"]
    model = reviewer["requested_model"]
    _, host, credential, _ = PROVIDERS[family]
    key = os.environ[credential]
    if family == "claude":
        data = post(host, "/v1/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"},
                    {"model": model, "system": prompt, "max_tokens": 6000,
                     "messages": [{"role": "user", "content": evidence}]})
        if data["stop_reason"] != "end_turn" or any(b["type"] != "text" for b in data["content"]):
            raise AuditError("incomplete Claude review")
        return data["model"], "".join(b["text"] for b in data["content"])
    if family == "gpt":
        data = post(host, "/v1/responses", {"Authorization": "Bearer " + key},
                    {"model": model, "instructions": prompt, "input": evidence, "store": False,
                     "tools": [], "max_output_tokens": 12000})
        messages = [b for b in data["output"] if b["type"] != "reasoning"]
        if (data["status"] != "completed" or len(messages) != 1 or messages[0]["type"] != "message"
                or any(b["type"] != "output_text" for b in messages[0]["content"])):
            raise AuditError("incomplete OpenAI review")
        return data["model"], "".join(b["text"] for b in messages[0]["content"])
    data = post(host, f"/v1beta/models/{model}:generateContent", {"x-goog-api-key": key},
                {"systemInstruction": {"parts": [{"text": prompt}]},
                 "contents": [{"role": "user", "parts": [{"text": evidence}]}],
                 "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 12000}})
    candidate, = data["candidates"]
    if candidate["finishReason"] != "STOP":
        raise AuditError("incomplete Google review")
    return data["modelVersion"], "".join(b["text"] for b in candidate["content"]["parts"] if not b.get("thought"))


def validate(text, revision):
    review = json.loads(text, object_pairs_hook=distinct)
    fields = {"revision", "verdict", "assessments", "findings", "limitations"}
    if not isinstance(review, dict) or set(review) != fields or review["revision"] != revision:
        raise AuditError("wrong review schema or revision")
    sections = review["assessments"]
    if not isinstance(sections, dict) or set(sections) != CATEGORIES:
        raise AuditError("missing review categories")
    for entry in sections.values():
        if (not isinstance(entry, dict) or set(entry) != {"verdict", "evidence"}
                or entry["verdict"] not in ("pass", "fail")
                or not isinstance(entry["evidence"], str) or not entry["evidence"].strip()):
            raise AuditError("incomplete assessment")
    for key in ("findings", "limitations"):
        if not isinstance(review[key], list) or not all(isinstance(v, str) and v.strip() for v in review[key]):
            raise AuditError("invalid findings or limitations")
    if review["verdict"] not in ("pass", "fail"):
        raise AuditError("invalid verdict")
    if review["verdict"] == "pass" and (review["findings"] or any(
            e["verdict"] != "pass" for e in sections.values())):
        raise AuditError("inconsistent verdict")
    return review


def ask(reviewer, entry, phase, prompt, payload, save):
    evidence = encode(payload)
    if len(evidence) > 256_000:
        raise AuditError("review input too large")
    call = {"phase": phase, "started_at": now(), "payload_sha256": digest(evidence),
            "prompt_sha256": digest(prompt.encode())}
    entry["calls"].append(call)
    save()
    try:
        actual, text = request(reviewer, prompt, evidence.decode())
        if isinstance(actual, str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", actual):
            call["model"] = actual
        call["response_sha256"] = digest(text.encode())
        if call.get("model") != reviewer["requested_model"]:
            raise AuditError("unexpected provider model ID")
        entry["model"] = actual
        return json.loads(text, object_pairs_hook=distinct)
    finally:
        call["finished_at"] = now()
        save()


def review_one(report, files, reviewer, entry, payload, harness, prompts, save, attempt):
    revision = report["revision"]
    proposal = ask(reviewer, entry, "design", prompts["challenge"], payload, save)
    for number in (1, 2):
        challenge = dynamic.plan(proposal, revision)
        code = challenge["code"].encode()
        challenge["code_sha256"] = digest(code)
        if any(old["code_sha256"] == challenge["code_sha256"] for old in entry["challenges"]):
            raise AuditError("repeated challenge")
        challenge["file"] = f"{reviewer['family']}-round-{number}.R"
        with (attempt / challenge["file"]).open("xb") as source:
            source.write(code)
        entry["challenges"].append(challenge)
        dynamic.execute(report, files, challenge, harness, save)

        # A fresh request contains only the common evidence and this reviewer's own work.
        execution = digest(encode(entry["challenges"]))
        evidence = {**payload, "challenges": entry["challenges"], "execution_sha256": execution,
                    "follow_up_allowed": number == 1, "challenge_instructions": prompts["challenge"]}
        result = ask(reviewer, entry, "evaluate", prompts["prompt"], evidence, save)
        if (not isinstance(result, dict) or result.get("revision") != revision
                or result.get("execution_sha256") != execution):
            raise AuditError("verdict does not match executed challenges")
        if set(result) == {"revision", "execution_sha256", "follow_up"}:
            if number == 2:
                raise AuditError("follow-up limit reached")
            proposal = result["follow_up"]
            continue
        interpretation = result.pop("interpretation", None)
        if (not isinstance(interpretation, str) or not interpretation.strip() or
                not all(any(c["label"] in interpretation for c in test["checks"])
                        for test in entry["challenges"])):
            raise AuditError("missing interpretation of executed probes")
        entry["execution_sha256"] = result.pop("execution_sha256")
        entry["interpretation"] = interpretation
        entry["review"] = validate(encode(result), revision)
        if any(test["status"] != "pass" for test in entry["challenges"]):
            entry.update(status="fail", error="dynamic assertion failed")
        else:
            entry["status"] = entry["review"]["verdict"]
        return


def run(report, files, reviewers, save, attempt):
    prompts = {name: PROMPT.with_name(name + ".md").read_text() for name in ("challenge", "prompt")}
    harness = {name: PROMPT.with_name(name).read_bytes() for name in ("generate.R", "evaluate.R")}
    fields = ("method", "profile", "protocol", "revision", "image", "draft_tests", "statistics")
    payload = {k: report[k] for k in fields}
    payload["source"] = {name: data.decode("utf-8") for name, data in files.items()}
    payload["source"]["score.py"] = Path(__file__).with_name("score.py").read_text()
    if len(encode(payload)) > 128_000:
        raise AuditError("review input too large")
    report["review_protocol"] = {
        "version": 2, "payload_sha256": digest(encode(payload)),
        "harness": {name: digest(data) for name, data in harness.items()},
        "prompts": {name: digest(text.encode()) for name, text in prompts.items()},
        "adapter_sha256": digest(Path(__file__).read_bytes()),
        "dynamic_sha256": digest(Path(dynamic.__file__).read_bytes())}
    for reviewer in reviewers:
        entry = {**reviewer, "revision": report["revision"], "started_at": now(), "status": "incomplete",
                 "calls": [], "challenges": []}
        report["reviews"].append(entry)
        save()
        try:
            review_one(report, files, reviewer, entry, payload, harness, prompts, save, attempt)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, OSError, ArithmeticError,
                http.client.HTTPException, subprocess.SubprocessError, RecursionError) as exc:
            entry.update(status="error", error=str(exc) if isinstance(exc, AuditError) else type(exc).__name__)
        finally:
            entry["finished_at"] = now()
            save()
        print(f"{reviewer['family']}: {entry['status']}", flush=True)
    if len(report["reviews"]) != 2 or any(r["status"] != "pass" for r in report["reviews"]):
        raise AuditError("two independent passes required")
