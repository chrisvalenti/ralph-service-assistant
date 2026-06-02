import httpx
import json
import pytest

from ralph.fleetdm import (
    FleetDMReadOnlyGuardError,
    FleetDMRetriever,
    _assert_read_only_fleet_request,
    extract_host_identifiers,
    extract_user_lookup_queries,
)


def test_extract_host_identifiers_from_polo_output():
    identifiers = extract_host_identifiers(
        "System Health - NV-PF5NX157 Reporting on NV-PF5NX157 - ThinkPad X1 Carbon Gen 13 CVE-2026-40416"
    )

    assert identifiers == ("NV-PF5NX157",)


def test_extract_host_identifiers_from_fleet_host_url():
    identifiers = extract_host_identifiers("https://fleet.example.com/hosts/13379")

    assert identifiers == ("fleet_host_id:13379",)


def test_extract_user_lookup_queries_supports_username_email_and_my_devices():
    assert extract_user_lookup_queries("systems for cvalenti")[:2] == ("cvalenti@nvidia.com", "cvalenti")
    assert extract_user_lookup_queries("devices for chris.valenti@nvidia.com") == ("chris.valenti@nvidia.com",)
    assert extract_user_lookup_queries("my devices", "cvalenti@nvidia.com") == ("cvalenti@nvidia.com",)
    assert extract_user_lookup_queries("my laptop is overheating", "cvalenti@nvidia.com") == ("cvalenti@nvidia.com",)
    assert extract_user_lookup_queries("cvalenti's laptop is overheating", "requester@nvidia.com")[:2] == ("cvalenti@nvidia.com", "cvalenti")
    assert extract_user_lookup_queries("check my system", "rudys@nvidia.com") == ("rudys@nvidia.com",)
    assert extract_user_lookup_queries("The user is rudys", "requester@nvidia.com")[:2] == ("rudys@nvidia.com", "rudys")
    assert extract_user_lookup_queries("@Rudy Soto", "requester@nvidia.com") == ("Rudy Soto",)
    assert extract_user_lookup_queries("check Rudy Soto's system", "requester@nvidia.com") == ("Rudy Soto",)


@pytest.mark.asyncio
async def test_fleetdm_retriever_uses_read_only_host_and_health_endpoints():
    requested_paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append((request.method, request.url.path))
        if request.url.path == "/api/v1/fleet/hosts/identifier/NV-PF5NX157" or request.url.path == "/api/v1/fleet/hosts/13379":
            return httpx.Response(
                200,
                json={
                    "host": {
                        "id": 42,
                        "hostname": "NV-PF5NX157",
                        "status": "online",
                        "platform": "windows",
                        "os_version": "Windows 11",
                        "hardware_model": "ThinkPad X1 Carbon Gen 13",
                        "percent_disk_space_available": 90.5,
                        "team_name": "Endpoint",
                    }
                },
            )
        if request.url.path == "/api/v1/fleet/hosts/42/health":
            return httpx.Response(
                200,
                json={
                    "health": {
                        "updated_at": "2026-05-13T00:00:00Z",
                        "failing_policies_count": 1,
                        "failing_policies": [
                            {"name": "Edge is up to date", "resolution": "Update Microsoft Edge from Help > About."}
                        ],
                        "vulnerable_software": [{"name": "Microsoft Edge", "version": "148.0"}],
                    }
                },
            )
        return httpx.Response(404, json={})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    retriever = FleetDMRetriever("https://fleet.example", "token", client=client)

    sources = await retriever.search("System Health - NV-PF5NX157", "user@example.com")
    await client.aclose()

    assert sources[0].title == "Fleet device health - NV-PF5NX157"
    assert sources[0].authority == "FleetDM"
    assert "failing policies: 1" in sources[0].snippet
    assert "Update Microsoft Edge" in sources[0].snippet
    assert requested_paths == [
        ("GET", "/api/v1/fleet/hosts/identifier/NV-PF5NX157"),
        ("GET", "/api/v1/fleet/hosts/42/health"),
    ]


def test_fleetdm_read_only_guard_allows_only_approved_get_paths():
    _assert_read_only_fleet_request("GET", "https://fleet.example/api/v1/fleet/hosts/identifier/NV-PF5NX157")
    _assert_read_only_fleet_request("GET", "https://fleet.example/api/v1/fleet/hosts/13379")
    _assert_read_only_fleet_request("GET", "https://fleet.example/api/v1/fleet/hosts/42/health")
    _assert_read_only_fleet_request("GET", "https://fleet.example/api/v1/fleet/hosts?query=cvalenti%40nvidia.com&per_page=10")
    _assert_read_only_fleet_request("GET", "https://fleet.example/api/v1/fleet/me")

    blocked = (
        ("POST", "https://fleet.example/api/v1/fleet/scripts/run"),
        ("PATCH", "https://fleet.example/api/v1/fleet/hosts/42"),
        ("DELETE", "https://fleet.example/api/v1/fleet/hosts/42"),
        ("GET", "https://fleet.example/api/v1/fleet/queries/run"),
        ("GET", "https://fleet.example/api/v1/fleet/hosts/42/files"),
        ("GET", "https://fleet.example/api/v1/fleet/hosts/42/software"),
        ("GET", "https://fleet.example/api/v1/fleet/scripts"),
        ("GET", "https://fleet.example/api/v1/fleet/hosts"),
        ("GET", "https://fleet.example/api/v1/fleet/hosts?query=cvalenti%40nvidia.com&per_page=500"),
        ("GET", "https://fleet.example/api/v1/fleet/hosts?query=cvalenti%40nvidia.com&include_secrets=true"),
    )
    for method, url in blocked:
        with pytest.raises(FleetDMReadOnlyGuardError):
            _assert_read_only_fleet_request(method, url)


@pytest.mark.asyncio
async def test_fleetdm_retriever_lists_user_devices_with_read_only_hosts_query():
    requested = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append((request.method, request.url.path, str(request.url.params)))
        assert request.method == "GET"
        if request.url.path == "/api/v1/fleet/hosts":
            return httpx.Response(
                200,
                json={
                    "hosts": [
                        {
                            "id": 42,
                            "hostname": "NV-PF5NX157",
                            "status": "online",
                            "platform": "windows",
                            "os_version": "Windows 11",
                            "hardware_model": "ThinkPad X1 Carbon Gen 13",
                            "hardware_serial": "PF5NX157",
                            "seen_time": "2026-05-13T23:43:48Z",
                            "device_mapping": [{"email": "cvalenti@nvidia.com"}],
                        },
                        {
                            "id": 43,
                            "hostname": "C5GXMWVCK6",
                            "status": "offline",
                            "platform": "darwin",
                            "os_version": "macOS 15",
                            "hardware_model": "Mac15,12",
                            "hardware_serial": "C5GXMWVCK6",
                            "seen_time": "2026-05-13T23:40:00Z",
                            "device_mapping": [{"email": "cvalenti@nvidia.com"}],
                        },
                    ]
                },
            )
        return httpx.Response(404, json={})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    retriever = FleetDMRetriever("https://fleet.example", "token", client=client)

    sources = await retriever.search("systems for cvalenti", "requester@nvidia.com")
    await client.aclose()

    assert sources[0].title == "Fleet devices for cvalenti@nvidia.com"
    assert sources[0].authority == "FleetDMUserDevices"
    payload = json.loads(sources[0].snippet)
    assert payload["count"] == 2
    assert payload["devices"][0]["hostname"] == "NV-PF5NX157"
    assert requested[0][0] == "GET"
    assert requested[0][1] == "/api/v1/fleet/hosts"
    assert "query=cvalenti%40nvidia.com" in requested[0][2]


@pytest.mark.asyncio
async def test_fleetdm_retriever_uses_read_only_host_id_from_fleet_url():
    requested_paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append((request.method, request.url.path))
        if request.url.path == "/api/v1/fleet/hosts/13379":
            return httpx.Response(
                200,
                json={
                    "host": {
                        "id": 13379,
                        "hostname": "X4LPJQ6DRX",
                        "status": "offline",
                        "platform": "darwin",
                        "os_version": "macOS",
                        "hardware_model": "MacBookPro18,1",
                    }
                },
            )
        if request.url.path == "/api/v1/fleet/hosts/13379/health":
            return httpx.Response(200, json={"health": {"failing_policies_count": 0}})
        return httpx.Response(404, json={})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    retriever = FleetDMRetriever("https://fleet.example", "token", client=client)

    sources = await retriever.search("https://fleet.example.com/hosts/13379", "rudys@nvidia.com")
    await client.aclose()

    assert sources[0].title == "Fleet device health - X4LPJQ6DRX"
    assert requested_paths == [
        ("GET", "/api/v1/fleet/hosts/13379"),
        ("GET", "/api/v1/fleet/hosts/13379/health"),
    ]
