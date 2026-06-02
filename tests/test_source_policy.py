from ralph.models import Source
from ralph.source_policy import is_trusted_external_source, official_vendor_rank, order_sources_internal_first


def test_source_policy_trusts_official_device_vendor_support_hosts():
    lenovo = Source("lenovo", "Lenovo Support", "https://pcsupport.lenovo.com/us/en/", "", authority="web")
    dell = Source("dell", "Dell Support", "https://www.dell.com/support/home/en-us", "", authority="web")
    random_blog = Source("blog", "Display blog", "https://groovypost.com/howto/display", "", authority="web")

    assert is_trusted_external_source(lenovo)
    assert is_trusted_external_source(dell)
    assert not is_trusted_external_source(random_blog)
    assert official_vendor_rank(lenovo, "lenovo") == 0
    assert official_vendor_rank(dell, "dell") == 0


def test_source_policy_keeps_internal_sources_before_vendor_sources():
    internal = Source("internal", "Internal Display Runbook", "https://confluence.nvidia.com/display", "", authority="confluence")
    lenovo = Source("lenovo", "Lenovo Support", "https://pcsupport.lenovo.com/us/en/", "", authority="web")
    microsoft = Source("ms", "Microsoft Support", "https://support.microsoft.com/windows", "", authority="web")

    ordered = order_sources_internal_first((lenovo, microsoft, internal), platform_hint="windows")

    assert ordered[0].id == "internal"
    assert {source.id for source in ordered[1:]} == {"lenovo", "ms"}
