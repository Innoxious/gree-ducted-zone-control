"""Recovery, read-only action isolation, deadlines and serialization tests."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import voluptuous as vol
from gree_hass_import import load_protocol_modules

protocol, exceptions = load_protocol_modules()


def make_coordinator(module, *, key=None, zones=2):
    client = protocol.GreeDuctedClient(
        "127.0.0.1", 7000, "001122334455", timeout=1, encryption_key=key
    )
    coordinator = module.GreeDuctedCoordinator(SimpleNamespace(), client)
    for zone in range(zones):
        coordinator.register_zone(module.ZoneConfig(zone, zone == 0, 3))
    return coordinator


@pytest.mark.parametrize(
    "failure", [exceptions.GreeTimeoutError, exceptions.GreeEncryptionError]
)
def test_stale_learned_key_recovers_without_commands(
    runtime_modules, monkeypatch, failure
):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "POLL_GAP_SECONDS", 0)
    coordinator = make_coordinator(module)
    client = coordinator.client
    client._key = b"1111111111111111"
    packets = []

    async def request(inner, **kwargs):
        packets.append(inner)
        if inner["t"] == "bind":
            return {"t": "bindok", "key": "2222222222222222"}
        if client._key == b"1111111111111111":
            raise failure("simulated stale key")
        status = {"Pow": 0, "Mod": 4, "WdSpd": 1, "Quier": 0, "StTem": 4}
        columns = [column for column in inner["cols"] if column in status]
        return {"cols": columns, "dat": [status[column] for column in columns]}

    client._async_request = request

    async def run():
        for index in range(3):
            coordinator.data = await coordinator._async_update_data()
            assert client.is_bound == (index < 2)
        assert not any(p["t"] == "bind" for p in packets)
        coordinator.data = await coordinator._async_update_data()
        assert coordinator.zone_available(0) and coordinator.zone_available(1)
        assert client._key == b"2222222222222222"
        assert sum(p["t"] == "bind" for p in packets) == 1
        assert not any(p["t"] == "cmd" for p in packets)

    asyncio.run(run())


@pytest.mark.parametrize(
    "case", ["static_key", "one_zone", "protocol_error", "success_resets"]
)
def test_recovery_does_not_clear_keys_for_unrelated_failures(
    runtime_modules, monkeypatch, case
):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "POLL_GAP_SECONDS", 0)
    coordinator = make_coordinator(
        module, key="1111111111111111" if case == "static_key" else None
    )
    client = coordinator.client
    client._key = b"1111111111111111"
    poll = 0

    async def status(zone, columns):
        if case == "one_zone" and zone == 1 or case == "success_resets" and poll == 2:
            return {"Pow": 0, "Mod": 4, "WdSpd": 1, "Quier": 0, "StTem": 4}
        if case == "protocol_error":
            raise exceptions.GreeProtocolError("missing required fields")
        raise exceptions.GreeTimeoutError("simulated failure")

    client.async_get_status = status

    async def run():
        nonlocal poll
        for poll in range(4):
            coordinator.data = await coordinator._async_update_data()
        assert client._key == b"1111111111111111"
        if case == "success_resets":
            assert coordinator._controller_failure_polls == 1

    asyncio.run(run())


def test_command_failure_is_not_replayed(runtime_modules):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    coordinator.client.async_get_status = AsyncMock(
        return_value={"Pow": 0, "Mod": 4, "WdSpd": 1, "Quier": 0}
    )
    coordinator.client.async_set_options = AsyncMock(
        side_effect=exceptions.GreeTimeoutError("uncertain command result")
    )
    with pytest.raises(exceptions.GreeTimeoutError):
        asyncio.run(coordinator.async_set_zone_options(0, {"Pow": 1}))
    assert coordinator.client.async_set_options.await_count == 1
    assert coordinator._controller_failure_polls == 0


def test_query_distinguishes_missing_zero_errors_and_does_not_publish(
    runtime_modules, monkeypatch
):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "POLL_GAP_SECONDS", 0)
    coordinator = make_coordinator(module)
    coordinator.data = {0: module.ZoneSnapshot({"Pow": 0}, consecutive_failures=2)}
    original = coordinator.data
    calls = []

    async def status(zone, columns):
        calls.append((zone, columns))
        if "Bad" in columns:
            raise exceptions.GreeEncryptionError("private details")
        return {"Pow": 0, **({"AllErr": 0} if "AllErr" in columns else {})}

    coordinator.client.async_get_status = status
    result = asyncio.run(
        coordinator.async_query_properties(0, ["Pow", "AllErr", "Unknown", "Bad"])
    )
    assert result == {
        "zone_id": 0,
        "states": {"Pow": 0, "AllErr": 0},
        "missing": ["Unknown"],
        "errors": {"Bad": "GreeEncryptionError"},
        "skipped": [],
    }
    assert coordinator.data is original
    assert all(
        zone == 0 and len(columns) <= 2 and "Pow" in columns for zone, columns in calls
    )


def test_empty_reply_is_a_query_error_not_missing(runtime_modules, monkeypatch):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "POLL_GAP_SECONDS", 0)
    coordinator = make_coordinator(module)
    coordinator.client.async_get_status = AsyncMock(return_value={})
    result = asyncio.run(coordinator.async_query_properties(0, ["Unknown"]))
    assert result["missing"] == []
    assert result["errors"] == {"Unknown": "GreeProtocolError"}


def test_query_stops_after_five_failures(runtime_modules, monkeypatch):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "POLL_GAP_SECONDS", 0)
    coordinator = make_coordinator(module)
    coordinator.client.async_get_status = AsyncMock(
        side_effect=exceptions.GreeTimeoutError("offline")
    )
    props = ["Unknown" + str(i) for i in range(10)]
    result = asyncio.run(coordinator.async_query_properties(0, props))
    assert coordinator.client.async_get_status.await_count == 5
    assert list(result["errors"]) == props[:5]
    assert result["skipped"] == props[5:]


@pytest.mark.parametrize("deadline", ["request", "total", "lock"])
def test_query_timeouts_release_lock_and_classify_unfinished_reads(
    runtime_modules, monkeypatch, deadline
):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "POLL_GAP_SECONDS", 0)
    monkeypatch.setattr(
        module, "QUERY_REQUEST_TIMEOUT", 0.001 if deadline == "request" else 1
    )
    monkeypatch.setattr(module, "QUERY_TOTAL_TIMEOUT", 0.01)
    coordinator = make_coordinator(module)

    async def stalled(*args):
        await asyncio.Event().wait()

    coordinator.client.async_get_status = stalled

    async def run():
        if deadline == "lock":
            await coordinator._request_lock.acquire()
        result = await coordinator.async_query_properties(0, ["Unknown", "Another"])
        if deadline == "lock":
            assert result["errors"] == {} and result["skipped"] == [
                "Unknown",
                "Another",
            ]
            coordinator._request_lock.release()
        elif deadline == "total":
            assert result["errors"] == {"Unknown": "GreeTimeoutError"}
            assert result["skipped"] == ["Another"]
        else:
            assert len(result["errors"]) == 2 and not result["skipped"]
        assert not coordinator._request_lock.locked()

    asyncio.run(run())


def test_query_yields_shared_lock_to_control_and_polling(runtime_modules, monkeypatch):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "POLL_GAP_SECONDS", 0)
    coordinator = make_coordinator(module)
    order = []

    async def status(zone, columns):
        assert coordinator._request_lock.locked()
        order.append(columns[-1])
        return {"Pow": 0}

    coordinator.client.async_get_status = status

    async def run():
        async def control():
            async with coordinator._request_lock:
                order.append("control")

        query = asyncio.create_task(
            coordinator.async_query_properties(0, ["First", "Second"])
        )
        command = asyncio.create_task(control())
        await asyncio.gather(query, command)
        assert order == ["First", "control", "Second"]

    asyncio.run(run())


def test_overlapping_refresh_is_skipped(runtime_modules):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def refresh():
            entered.set()
            await release.wait()
            return {}

        coordinator._async_update_data = AsyncMock(side_effect=refresh)
        first = asyncio.create_task(coordinator._async_interval_refresh(None))
        await entered.wait()
        await coordinator._async_interval_refresh(None)
        release.set()
        await first
        assert coordinator._async_update_data.await_count == 1
        assert not coordinator._refresh_running

    asyncio.run(run())


def test_action_targets_loaded_entity_and_requires_response(runtime_modules):
    module, services, validation_error = runtime_modules
    coordinator = make_coordinator(module)
    coordinator.async_query_properties = AsyncMock(return_value={"states": {"Pow": 0}})
    registered = []
    hass = SimpleNamespace(
        data={"gree": {"query_targets": {"climate.master": (coordinator, 0)}}},
        services=SimpleNamespace(
            async_register=lambda *args, **kwargs: registered.append((args, kwargs))
        ),
    )
    services.async_setup_services(hass)
    args, kwargs = registered[0]
    assert (
        args[:2] == ("gree", "get_prop_values")
        and kwargs["supports_response"] == "only"
    )
    call = SimpleNamespace(
        data=kwargs["schema"]({"entity_id": "climate.master", "prop_list": ["Pow"]})
    )
    assert asyncio.run(args[2](call)) == {"states": {"Pow": 0}}
    coordinator.async_query_properties.assert_awaited_once_with(0, ["Pow"])
    call.data["entity_id"] = "climate.other"
    with pytest.raises(validation_error):
        asyncio.run(args[2](call))


@pytest.mark.parametrize("props", [[], ["Pow"] * 33, ["A" * 65], ["cmd\n"], [""], [42]])
def test_action_schema_rejects_unbounded_or_invalid_names(runtime_modules, props):
    _, services, _ = runtime_modules
    with pytest.raises(vol.Invalid):
        services.QUERY_SCHEMA({"entity_id": "climate.master", "prop_list": props})


def test_duplicate_properties_rejected_before_network(runtime_modules):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    coordinator.client.async_get_status = AsyncMock()
    with pytest.raises(exceptions.GreeProtocolError):
        asyncio.run(coordinator.async_query_properties(0, ["Pow", "Pow"]))
    coordinator.client.async_get_status.assert_not_called()
