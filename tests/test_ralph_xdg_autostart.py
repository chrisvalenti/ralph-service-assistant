import importlib.util
from pathlib import Path


def _load_installer_module():
    module_path = Path(__file__).resolve().parents[1] / "scripts" / "install_ralph_xdg_autostart.py"
    spec = importlib.util.spec_from_file_location("install_ralph_xdg_autostart", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_rendered_desktop_entry_starts_ralph_guardian_with_sub_minute_interval(tmp_path):
    installer = _load_installer_module()
    root = tmp_path / "Ralph Bot"
    root.mkdir()

    rendered = installer.render_desktop_entry(root)

    assert "Name=Ralph Guardian" in rendered
    assert 'Exec=/usr/bin/python3 "' in rendered
    assert 'scripts/ralph_guardian.py" start --interval 30 --settle-seconds 2' in rendered
    assert "Path=" in rendered
    assert "X-GNOME-Autostart-enabled=true" in rendered


def test_desktop_escape_escapes_percent_and_quotes(tmp_path):
    installer = _load_installer_module()
    path = tmp_path / 'Ralph "Pilot" 100%'

    escaped = installer.desktop_escape(path)

    assert '\\\"' in escaped
    assert "100%%" in escaped
