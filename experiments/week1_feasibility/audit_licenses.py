"""Automated Commercial License & Dependency Graph Audit (Milestone 0.2 Gate).

Inspects:
1. Python dependencies via `pip-licenses --format=json` in avatar_poc and voice_bench.
2. Node dependencies via `npx license-checker --json` in avatar_poc/web_viewer.
3. HuggingFace Hub model-card licenses for IndicF5, Chatterbox, and wav2arkit_cpu.
4. Enforces strict rejection of NC / CC-BY-NC / InsightFace / FLAME <2023 / INRIA 3DGS / DECA / MICA.
"""

import json
from pathlib import Path
import re
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).parent

FORBIDDEN_PATTERNS = [
    r"\bcc-by-nc\b",
    r"\bnon-commercial\b",
    r"\bnc-sa\b",
    r"\binsightface\b",
    r"\bflame[-_ ]?(2017|2019|2020)\b",
    r"\bgaussianavatars\b",
    r"\bsplattingavatar\b",
    r"\bdeca\b",
    r"\bmica\b",
    r"\blam_human_model\b",
]

HF_MODELS_TO_VERIFY = [
    ("ai4bharat/IndicF5", "mit"),
    ("ResembleAI/chatterbox", "mit"),
    ("myned-ai/wav2arkit_cpu", "apache-2.0"),
]


def find_forbidden(text: str) -> list[str]:
    lowered = text.lower()
    return [pat for pat in FORBIDDEN_PATTERNS if re.search(pat, lowered)]


def audit_python_env(env_dir: Path) -> dict[str, object]:
    proc = subprocess.run(
        ["uv", "run", "pip-licenses", "--format=json"],
        cwd=env_dir,
        capture_output=True,
        text=True,
        check=True,
    )
    packages = json.loads(proc.stdout)
    violations = []
    for pkg in packages:
        blob = f"{pkg.get('Name', '')} {pkg.get('License', '')}"
        hits = find_forbidden(blob)
        if hits:
            violations.append({"package": pkg.get("Name"), "license": pkg.get("License"), "hits": hits})
    return {
        "env": env_dir.name,
        "package_count": len(packages),
        "violations": violations,
        "passed": len(violations) == 0,
    }


def audit_node_env(web_dir: Path) -> dict[str, object]:
    proc = subprocess.run(
        ["npx", "--no-install", "license-checker", "--json"],
        cwd=web_dir,
        capture_output=True,
        text=True,
        check=True,
    )
    packages = json.loads(proc.stdout)
    violations = []
    for name, info in packages.items():
        lic = str(info.get("licenses", ""))
        hits = find_forbidden(f"{name} {lic}")
        if hits:
            violations.append({"package": name, "license": lic, "hits": hits})
    return {
        "env": "avatar_poc/web_viewer",
        "package_count": len(packages),
        "violations": violations,
        "passed": len(violations) == 0,
    }


def audit_hf_models() -> dict[str, object]:
    results = []
    all_ok = True
    for model_id, expected_lic in HF_MODELS_TO_VERIFY:
        url = f"https://huggingface.co/api/models/{model_id}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "paw-license-audit/0.1"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            tags = [str(t).lower() for t in data.get("tags", [])]
            card_data = data.get("cardData") or {}
            declared = str(card_data.get("license", "")).lower()
            if not declared:
                for t in tags:
                    if t.startswith("license:"):
                        declared = t.split("license:", 1)[1]
                        break
            hits = find_forbidden(f"{declared} {' '.join(tags)}")
            passed = (expected_lic in declared or expected_lic in " ".join(tags)) and not hits
            if not passed:
                all_ok = False
            results.append(
                {
                    "model_id": model_id,
                    "expected": expected_lic,
                    "declared": declared or "unknown",
                    "violations": hits,
                    "passed": passed,
                }
            )
        except Exception as exc:
            all_ok = False
            results.append(
                {
                    "model_id": model_id,
                    "expected": expected_lic,
                    "error": str(exc),
                    "passed": False,
                }
            )
    return {"models": results, "passed": all_ok}


def main() -> None:
    avatar_res = audit_python_env(ROOT / "avatar_poc")
    voice_res = audit_python_env(ROOT / "voice_bench")
    node_res = audit_node_env(ROOT / "avatar_poc" / "web_viewer")
    hf_res = audit_hf_models()

    overall_passed = all(
        [avatar_res["passed"], voice_res["passed"], node_res["passed"], hf_res["passed"]]
    )

    report = {
        "overall_passed": overall_passed,
        "python_environments": [avatar_res, voice_res],
        "node_environments": [node_res],
        "huggingface_models": hf_res,
        "static_guards": {
            "flame": "FLAME 2023 Open (CC-BY-4.0) ONLY",
            "face_detection": "MediaPipe (Apache-2.0) — InsightFace excluded",
            "3dgs": "gsplat (Apache-2.0) / FlashAvatar (MIT) / Spark (MIT) / spz (MIT)",
        },
    }

    out_path = ROOT / "license_audit.json"
    out_path.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    if not overall_passed:
        sys.exit(1)


if __name__ == "__main__":
    main()
