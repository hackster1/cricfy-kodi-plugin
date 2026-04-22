from __future__ import annotations

from patching.adapters.base import UpdateCandidate
from patching.impact import ImpactPredictor, RiskLevel
from patching.runbook import parse_runbook


def _runbook(packages):
    return parse_runbook(
        {
            "name": "rb",
            "steps": [
                {
                    "name": "upd",
                    "type": "update",
                    "target_os": ["linux"],
                    "packages": packages,
                }
            ],
        }
    )


def test_low_risk_for_few_regular_packages(fake_adapter, platform_linux):
    fake_adapter.updates = [
        UpdateCandidate("curl", "7.0", "7.1"),
        UpdateCandidate("jq", "1.5", "1.6"),
    ]
    report = ImpactPredictor(fake_adapter, platform_linux).predict(
        _runbook(["curl", "jq"])
    )
    assert report.risk == RiskLevel.LOW
    assert report.total_packages == 2
    assert not report.reboot_required


def test_medium_risk_for_security_update(fake_adapter, platform_linux):
    fake_adapter.updates = [UpdateCandidate("nginx", "1.24", "1.25", security=True)]
    report = ImpactPredictor(fake_adapter, platform_linux).predict(_runbook(["nginx"]))
    assert report.risk == RiskLevel.MEDIUM
    assert report.steps[0].has_security


def test_high_risk_for_kernel(fake_adapter, platform_linux):
    fake_adapter.updates = [UpdateCandidate("linux-image-generic", "6.1", "6.2")]
    report = ImpactPredictor(fake_adapter, platform_linux).predict(
        _runbook(["linux-image-generic"])
    )
    assert report.risk == RiskLevel.HIGH
    assert report.reboot_required  # critical pkg triggers reboot flag


def test_high_risk_for_reboot_required_candidate(fake_adapter, platform_linux):
    fake_adapter.updates = [
        UpdateCandidate("app", "1.0", "1.1", requires_reboot=True),
    ]
    report = ImpactPredictor(fake_adapter, platform_linux).predict(_runbook(["app"]))
    assert report.risk == RiskLevel.HIGH
    assert report.reboot_required


def test_high_risk_when_many_packages(fake_adapter, platform_linux):
    names = [f"pkg{i}" for i in range(60)]
    fake_adapter.updates = [UpdateCandidate(n, "1", "2") for n in names]
    report = ImpactPredictor(fake_adapter, platform_linux).predict(_runbook(names))
    assert report.risk == RiskLevel.HIGH


def test_predict_skips_steps_for_other_os(fake_adapter, platform_linux):
    rb = parse_runbook(
        {
            "name": "rb",
            "steps": [
                {
                    "name": "lin",
                    "type": "update",
                    "target_os": ["linux"],
                    "packages": ["curl"],
                },
                {
                    "name": "win",
                    "type": "update",
                    "target_os": ["windows"],
                    "packages": ["KB5000001"],
                },
            ],
        }
    )
    fake_adapter.updates = [UpdateCandidate("curl", "7.0", "7.1")]
    report = ImpactPredictor(fake_adapter, platform_linux).predict(rb)
    assert [s.step_name for s in report.steps] == ["lin"]


def test_format_is_stable_and_contains_key_fields(fake_adapter, platform_linux):
    fake_adapter.updates = [UpdateCandidate("curl", "7.0", "7.1")]
    report = ImpactPredictor(fake_adapter, platform_linux).predict(_runbook(["curl"]))
    text = report.format()
    assert "Runbook: rb" in text
    assert "Risk: LOW" in text
    assert "curl: 7.0 -> 7.1" in text
