from datetime import date

from ralph.system_standards import (
    driver_update_guidance,
    manufacturer_for_model,
    standard_model_for,
    standards_kb_health,
    vendor_support_path,
)


def test_system_standards_identifies_supported_model_families():
    assert manufacturer_for_model("ThinkPad X1 Carbon Gen 13", "windows") == "Lenovo"
    assert manufacturer_for_model("Alienware Aurora R15", "windows") == "Dell"
    assert manufacturer_for_model("Mac16,1", "darwin") == "Apple"
    assert standard_model_for("Precision 5690", "windows").manufacturer == "Dell"


def test_system_standards_returns_official_vendor_driver_paths():
    lenovo = vendor_support_path("ThinkPad X1 Carbon Gen 13", "windows")
    dell = vendor_support_path("Precision 7875", "windows")
    apple = vendor_support_path("MacBookPro16,1", "darwin")

    assert lenovo and lenovo.url == "https://pcsupport.lenovo.com/"
    assert dell and dell.url.startswith("https://www.dell.com/support")
    assert apple and apple.url == "https://support.apple.com/"
    assert "Lenovo Commercial Vantage" in driver_update_guidance("ThinkPad X1 Carbon Gen 13", "windows")
    assert "Dell Command | Update" in driver_update_guidance("Precision 7875", "windows")
    assert "Software Update" in driver_update_guidance("Mac16,1", "darwin")


def test_system_standards_kb_health_flags_stale_service_now_standard():
    health = standards_kb_health(today=date(2026, 5, 21))

    assert health["number"] == "KB0021722"
    assert health["is_current"] is False
    assert "needs owner review" in str(health["detail"])
