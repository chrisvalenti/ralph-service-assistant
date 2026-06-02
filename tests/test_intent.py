from ralph.intent import analyze_intent


def test_power_boot_intent_routes_fast_to_glean():
    intent = analyze_intent("Users windows system won't turn on or boot")

    assert intent.label == "endpoint_power_boot"
    assert intent.source_names == ("glean",)
    assert "startup repair" in intent.search_query


def test_explicit_sharepoint_intent_adds_sharepoint():
    intent = analyze_intent("SharePoint file says permission denied for the user")

    assert intent.label == "document_access"
    assert intent.source_names == ("glean", "sharepoint")


def test_explicit_confluence_intent_adds_rovo_and_confluence():
    intent = analyze_intent("Find the Confluence runbook for VPN errors")

    assert intent.label == "runbook_lookup"
    assert intent.source_names == ("glean", "rovo", "confluence")


def test_polo_system_health_routes_as_device_health():
    intent = analyze_intent(
        "System Health - NV-PF5NX157 Uptime: 14 days Microsoft Edge - 4 CVEs detected Compliance - All 11 Evaluated Policies Passing"
    )

    assert intent.label == "device_health"
    assert intent.source_names == ("fleetdm", "glean")
    assert "endpoint health" in intent.search_query


def test_hostname_reference_routes_as_device_health():
    intent = analyze_intent("check NV-PF5NX157")

    assert intent.label == "device_health"
    assert intent.source_names == ("fleetdm", "glean")


def test_serial_style_hostname_routes_as_device_health():
    intent = analyze_intent("what is my system health for C5GXMWVCK6")

    assert intent.label == "device_health"
    assert intent.source_names == ("fleetdm", "glean")


def test_slack_linked_hostname_routes_as_device_health():
    intent = analyze_intent("system health for <https://fleet.example/hosts/43|C5GXMWVCK6>")

    assert intent.label == "device_health"
    assert intent.source_names == ("fleetdm", "glean")


def test_hostname_with_boot_symptom_routes_as_boot_issue():
    intent = analyze_intent("NV-DYBT2Z3 won't boot")

    assert intent.label == "endpoint_power_boot"


def test_user_device_lookup_routes_to_fleetdm():
    intent = analyze_intent("how many systems does cvalenti have")

    assert intent.label == "device_lookup"
    assert intent.source_names == ("fleetdm",)
    assert "username or email" in intent.follow_up_prompt


def test_check_my_system_routes_to_fleetdm_device_lookup():
    intent = analyze_intent("Check my system")

    assert intent.label == "device_lookup"
    assert intent.source_names == ("fleetdm",)


def test_check_health_of_my_device_routes_to_fleetdm_device_lookup():
    intent = analyze_intent("Check the health of my device")

    assert intent.label == "device_lookup"
    assert intent.source_names == ("fleetdm",)


def test_named_user_followup_routes_to_fleetdm_device_lookup():
    intent = analyze_intent("The user is rudys")

    assert intent.label == "device_lookup"
    assert intent.source_names == ("fleetdm",)


def test_slack_user_mention_routes_to_fleetdm_device_lookup():
    intent = analyze_intent("<@U123ABC>")

    assert intent.label == "device_lookup"
    assert intent.source_names == ("fleetdm",)


def test_user_device_lookup_takes_precedence_over_simple_question():
    intent = analyze_intent("what devices does cvalenti have?")

    assert intent.label == "device_lookup"
    assert intent.source_names == ("fleetdm",)


def test_codex_health_routes_to_local_only_runtime_check():
    intent = analyze_intent("how is my Codex session and MCP server health?")

    assert intent.label == "codex_health"
    assert intent.source_names == ("codex_local",)
    assert "own local Codex" in intent.follow_up_prompt


def test_omnistation_routes_to_fleet_device_health():
    intent = analyze_intent("check my OmniStation health")

    assert intent.label == "device_health"
    assert intent.source_names == ("fleetdm", "glean")
    assert "omnistation" in intent.search_query.lower()


def test_ssh_issue_routes_to_codex_health():
    intent = analyze_intent("my SSH issues and MPC servers are failing")

    assert intent.label == "codex_health"


def test_codex_definition_stays_quick_answer():
    intent = analyze_intent("what is Codex?")

    assert intent.label == "simple_question"


def test_camera_issue_routes_as_endpoint_peripheral():
    intent = analyze_intent("My system's camera is not working with error 0xA00F429F")

    assert intent.label == "endpoint_peripheral"
    assert intent.source_names == ("fleetdm", "glean", "rovo", "confluence")
    assert "camera webcam" in intent.search_query


def test_flickering_black_screen_routes_as_endpoint_issue_not_quick_answer():
    intent = analyze_intent("Why am I experience a flickering black screen?")

    assert intent.label == "endpoint_peripheral"
    assert intent.source_names == ("fleetdm", "glean", "rovo", "confluence")


def test_fix_camera_request_stays_in_triage_not_quick_answer():
    intent = analyze_intent("how do I fix camera")

    assert intent.label == "endpoint_peripheral"


def test_audio_issue_routes_as_endpoint_peripheral():
    intent = analyze_intent("audio not working in Teams")

    assert intent.label == "endpoint_peripheral"


def test_performance_issue_routes_as_endpoint_performance():
    intent = analyze_intent("Mac laptop is running slow")

    assert intent.label == "endpoint_performance"
    assert intent.source_names == ("fleetdm", "glean", "rovo", "confluence")
    assert "performance cpu" in intent.search_query


def test_cpu_question_routes_as_endpoint_performance_not_quick_answer():
    intent = analyze_intent("why my laptop used a lot of CPU for the last 10 mins?")

    assert intent.label == "endpoint_performance"


def test_overheating_routes_as_endpoint_performance():
    intent = analyze_intent("My laptop is overheating")

    assert intent.label == "endpoint_performance"


def test_notification_sound_routes_as_app_notification():
    intent = analyze_intent("Outlook stopped producing sounds for notifications")

    assert intent.label == "app_notification"
    assert intent.source_names == ("fleetdm", "glean", "rovo", "confluence")


def test_local_network_question_routes_as_network_access_not_quick_answer():
    intent = analyze_intent("why can I not connect to other systems on my local network?")

    assert intent.label == "network_access"
    assert intent.source_names == ("fleetdm", "glean", "rovo", "confluence")


def test_wifi_setup_question_routes_as_network_access():
    intent = analyze_intent("How do i connect nvwrls2 and check my current internet")

    assert intent.label == "network_access"


def test_ambiguous_lost_access_routes_to_access_issue():
    intent = analyze_intent("Users Mac laptop lost access")

    assert intent.label == "access_issue"
    assert intent.source_names == ("fleetdm", "glean", "sharepoint", "rovo", "confluence")
    assert "What access is lost" in intent.follow_up_prompt


def test_simple_work_question_routes_to_quick_answer():
    intent = analyze_intent("what is ZTNA?")

    assert intent.label == "simple_question"
    assert intent.source_names == ("glean", "sharepoint", "rovo", "confluence")


def test_error_question_stays_in_triage_not_quick_answer():
    intent = analyze_intent("why is GlobalProtect failing with error 403?")

    assert intent.label != "simple_question"
