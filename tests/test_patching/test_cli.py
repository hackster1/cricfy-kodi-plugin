from __future__ import annotations

import json
from unittest.mock import patch

from patching.__main__ import main
from patching.platform_info import PlatformInfo


def test_detect_prints_os(capsys):
    with patch("patching.__main__.detect_platform") as det:
        det.return_value = PlatformInfo("linux", "6.1", "apt")
        rc = main(["detect"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "os:              linux" in out
    assert "package_manager: apt" in out


def test_predict_json_output(tmp_path, capsys):
    runbook = tmp_path / "rb.json"
    runbook.write_text(
        json.dumps(
            {
                "name": "rb",
                "steps": [
                    {
                        "name": "s",
                        "type": "update",
                        "target_os": ["linux"],
                        "packages": ["curl"],
                    }
                ],
            }
        )
    )
    from patching.impact import ImpactReport, RiskLevel

    fake_report = ImpactReport(
        runbook="rb",
        platform="linux",
        package_manager="apt",
        steps=(),
        risk=RiskLevel.LOW,
        reboot_required=False,
        total_packages=0,
        total_download_bytes=0,
    )
    with patch("patching.__main__.detect_platform") as det, patch(
        "patching.__main__.get_adapter"
    ) as ga, patch("patching.runner.Runner.predict", return_value=fake_report):
        det.return_value = PlatformInfo("linux", "6.1", "apt")
        ga.return_value = object()  # not used
        rc = main(["predict", str(runbook), "--json"])
    out = capsys.readouterr().out
    assert rc == 0
    data = json.loads(out)
    assert data["risk"] == "low"
    assert data["runbook"] == "rb"
