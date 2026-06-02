from ralph.polo import parse_polo_observation


def test_parse_polo_system_health_output():
    observation = parse_polo_observation(
        """
        System Health - NV-PF5NX157
        Uptime: 14 days
        Microsoft Edge - 4 CVEs detected
        CVE-2026-40416 Open
        CVE-2026-41107 Open
        Compliance - All 11 Evaluated Policies Passing
        Reporting on NV-PF5NX157 - ThinkPad X1 Carbon Gen 13
        """
    )

    assert observation.is_polo_like
    assert observation.device_name == "NV-PF5NX157"
    assert observation.device_model == "ThinkPad X1 Carbon Gen 13"
    assert observation.uptime_days == 14
    assert "CVE-2026-40416" in observation.cves
    assert "edge cve vulnerability browser update" in observation.search_terms()
