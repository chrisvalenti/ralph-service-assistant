import importlib.util
from pathlib import Path


def _load_installer_module():
    module_path = Path(__file__).resolve().parents[1] / "scripts" / "install_ralph_user_service.py"
    spec = importlib.util.spec_from_file_location("install_ralph_user_service", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_systemd_template_uses_placeholders_not_machine_specific_path():
    template = Path(__file__).resolve().parents[1] / "ops" / "systemd" / "ralph-supervisor.service"
    text = template.read_text(encoding="utf-8")

    assert "{{RALPH_ROOT_SYSTEMD}}" in text
    assert "scripts/ralph_guardian.py supervise --interval 30 --max-supervisor-age 90" in text
    assert "Restart=always" in text
    assert "RestartSec=10" in text


def test_rendered_unit_escapes_spaces_and_removes_placeholders(tmp_path, monkeypatch):
    installer = _load_installer_module()
    fake_root = tmp_path / "Ralph Bot"
    fake_root.mkdir()
    template = tmp_path / "ralph-supervisor.service"
    template.write_text(
        "WorkingDirectory={{RALPH_ROOT_SYSTEMD}}\nDocumentation=file:{{RALPH_ROOT_URL}}/docs/runbook.md\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(installer, "TEMPLATE", template)

    rendered = installer.render_unit(fake_root)

    assert "{{" not in rendered
    assert r"Ralph\x20Bot" in rendered
    assert "Ralph%20Bot" in rendered


def test_default_rendered_unit_runs_guardian_with_sub_minute_interval():
    installer = _load_installer_module()

    rendered = installer.render_unit(installer.ROOT)

    assert "ExecStart=/usr/bin/python3 scripts/ralph_guardian.py supervise --interval 30 --max-supervisor-age 90" in rendered
    assert "Restart=always" in rendered
    assert "{{RALPH_ROOT_SYSTEMD}}" not in rendered



def test_running_pid_from_file_accepts_live_pid(tmp_path, monkeypatch):
    installer = _load_installer_module()
    pid_file = tmp_path / ".ralph_supervisor.pid"
    pid_file.write_text("12345", encoding="utf-8")
    monkeypatch.setattr(installer.os, "kill", lambda pid, sig: None)

    assert installer.running_pid_from_file(pid_file) == 12345


def test_running_pid_from_file_rejects_dead_pid(tmp_path, monkeypatch):
    installer = _load_installer_module()
    pid_file = tmp_path / ".ralph_supervisor.pid"
    pid_file.write_text("12345", encoding="utf-8")

    def fake_kill(pid, sig):
        raise OSError("dead")

    monkeypatch.setattr(installer.os, "kill", fake_kill)

    assert installer.running_pid_from_file(pid_file) is None
