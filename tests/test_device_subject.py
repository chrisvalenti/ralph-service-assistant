from ralph.device_subject import DeviceSubjectScope, classify_device_subject


def test_device_subject_detects_explicit_host_first():
    subject = classify_device_subject("My laptop NV-PF5NX157 is overheating", "cvalenti@nvidia.com")

    assert subject.scope == DeviceSubjectScope.EXPLICIT_HOST
    assert subject.target_host == "NV-PF5NX157"


def test_device_subject_detects_serial_style_hostname():
    subject = classify_device_subject("what is my system health for C5GXMWVCK6", "cvalenti@nvidia.com")

    assert subject.scope == DeviceSubjectScope.EXPLICIT_HOST
    assert subject.target_host == "C5GXMWVCK6"


def test_device_subject_detects_hostname_from_copied_device_block():
    subject = classify_device_subject(
        "C5GXMWVCK6\nPlatform: Apple\nModel: Mac15,12\nSerial: C5GXMWVCK6\nLast online: 2026-06-02T17:22:07Z",
        "cvalenti@nvidia.com",
    )

    assert subject.scope == DeviceSubjectScope.EXPLICIT_HOST
    assert subject.target_host == "C5GXMWVCK6"


def test_device_subject_detects_requester_current_device():
    subject = classify_device_subject("my laptop is overheating", "cvalenti@nvidia.com")

    assert subject.scope == DeviceSubjectScope.REQUESTER_CURRENT
    assert subject.target_user == "cvalenti@nvidia.com"


def test_device_subject_detects_requester_owned_devices():
    subject = classify_device_subject("how many systems do I have?", "cvalenti@nvidia.com")

    assert subject.scope == DeviceSubjectScope.REQUESTER_OWNED
    assert subject.target_user == "cvalenti@nvidia.com"


def test_device_subject_detects_requester_omnistation():
    subject = classify_device_subject("how is my OmniStation doing?", "cvalenti@nvidia.com")

    assert subject.scope == DeviceSubjectScope.REQUESTER_OMNISTATION
    assert subject.target_user == "cvalenti@nvidia.com"


def test_device_subject_detects_other_user_with_target():
    subject = classify_device_subject("cvalenti's laptop is overheating", "requester@nvidia.com")

    assert subject.scope == DeviceSubjectScope.OTHER_USER
    assert subject.target_user == "cvalenti"


def test_device_subject_detects_unknown_other_user():
    subject = classify_device_subject("the user's laptop will not connect to Wi-Fi", "requester@nvidia.com")

    assert subject.scope == DeviceSubjectScope.OTHER_USER_UNKNOWN
