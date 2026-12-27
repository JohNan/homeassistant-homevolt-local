"""Tests for Homevolt Local sensor platform."""

from __future__ import annotations

import json
import string
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from syrupy.assertion import SnapshotAssertion

from custom_components.homevolt_local.const import DOMAIN
from custom_components.homevolt_local.models import HomevoltData
from custom_components.homevolt_local.sensor import (
    _get_aggregated_soc,
    _normalize_energy_val,
)

from .conftest import setup_integration


async def test_sensor_entities_created(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> None:
    """Test sensor entities are created correctly."""
    await setup_integration(hass, mock_config_entry)

    # Check that sensors are created via state machine
    # Entity IDs now use device name + entity name pattern (e.g., sensor.system_status)
    state = hass.states.get("sensor.system_status")
    assert state is not None
    # State may be "unknown" if coordinator doesn't have data
    # but entity should exist


async def test_sensor_power_entity_exists(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> None:
    """Test power sensor entity exists."""
    await setup_integration(hass, mock_config_entry)

    state = hass.states.get("sensor.system_power")
    assert state is not None
    assert state.attributes.get("device_class") == "power"
    assert state.attributes.get("unit_of_measurement") == "W"


async def test_sensor_soc_entity_exists(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> None:
    """Test state of charge sensor entity exists."""
    await setup_integration(hass, mock_config_entry)

    # Entity name is derived from device_class BATTERY -> "Battery"
    state = hass.states.get("sensor.system_battery")
    assert state is not None
    assert state.attributes.get("device_class") == "battery"
    assert state.attributes.get("unit_of_measurement") == "%"


async def test_sensor_energy_exported_entity_exists(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test energy exported sensor entity exists but is disabled by default."""
    await setup_integration(hass, mock_config_entry)

    # This sensor is disabled by default, so check entity registry instead of state
    entry = entity_registry.async_get("sensor.system_energy_exported")
    assert entry is not None
    assert entry.disabled_by == er.RegistryEntryDisabler.INTEGRATION
    assert entry.original_device_class == "energy"
    assert entry.unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR


async def test_sensor_entity_registry(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test sensors are registered in entity registry."""
    await setup_integration(hass, mock_config_entry)

    # Check that main sensors are in the registry
    entry = entity_registry.async_get("sensor.system_status")
    assert entry is not None
    assert entry.unique_id == "homevolt_local_ems_test_ecu_123"

    entry = entity_registry.async_get("sensor.system_power")
    assert entry is not None
    assert entry.unique_id == "homevolt_local_power_test_ecu_123"


async def test_schedule_sensor_exists(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_api_client: MagicMock,
) -> None:
    """Test schedule sensor entity exists."""
    await setup_integration(hass, mock_config_entry)

    state = hass.states.get("sensor.system_current_schedule")
    assert state is not None


async def test_sensor_states_snapshot(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_api_client: MagicMock,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test sensor states match snapshot."""
    await setup_integration(hass, mock_config_entry)

    # Get all entity IDs for this integration
    entries = er.async_entries_for_config_entry(
        entity_registry, mock_config_entry.entry_id
    )

    # Create a dict of entity_id -> state for snapshot comparison
    states = {}
    for entry in entries:
        if entry.domain != "sensor":
            continue
        state = hass.states.get(entry.entity_id)
        if state:
            states[entry.entity_id] = {
                "state": state.state,
                "attributes": {str(k): v for k, v in state.attributes.items()},
            }

    assert states == snapshot


async def test_inverter_energy_charged_discharged_mapping() -> None:
    """Test inverter energy charged and discharged sensors map correctly to ems_aggregate."""
    raw_data = {
        "aggregated": {
            "ems_data": {"state_str": "idle", "power": 0},
            "ems_aggregate": {"imported_kwh": 100.0, "exported_kwh": 200.0},
        },
        "ems": [
            {
                "ecu_id": "test_ecu_123",
                "ems_data": {"state_str": "idle", "power": 0},
                "ems_aggregate": {"imported_kwh": 350.5, "exported_kwh": 780.2},
                "inv_info": {"serial_number": "INV001"},
            }
        ],
        "sensors": [],
    }
    data = HomevoltData.from_dict(raw_data)

    # Inverter charged sensor should use exported_kwh (energy exported into battery)
    assert _normalize_energy_val(data.ems[0].ems_aggregate.exported_kwh) == 780.2

    # Inverter discharged sensor should use imported_kwh (energy imported from battery)
    assert _normalize_energy_val(data.ems[0].ems_aggregate.imported_kwh) == 350.5


async def test_live_stacked_ems_payload_sensors(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_schedule_response: str,
) -> None:
    """Test live 2-EMS payload with no aggregated.bms_data and function-keyed sensors."""
    live_payload = {
        "$type": "ems_data",
        "ts": 1798210799,
        "ems": [
            {
                "ecu_id": "48ca43b8d934",
                "ecu_host": "",
                "ecu_version": "",
                "error": 0,
                "error_str": "No error",
                "op_state": 1,
                "op_state_str": "idle",
                "ems_info": {
                    "protocol_version": 5,
                    "fw_version": "v31.4",
                    "rated_capacity": 13304,
                    "rated_power": 6000,
                    "rated_pv_power": 0,
                    "model": "B6",
                },
                "bms_info": [
                    {
                        "fw_version": "v4-44-g1413a7d",
                        "serial_number": "80000274099924480542",
                        "rated_cap": 6652,
                        "id": 0,
                        "battery_type": 1,
                        "battery_type_str": "NMC 210 10A",
                    },
                    {
                        "fw_version": "v4-44-g1413a7d",
                        "serial_number": "80000274109724520787",
                        "rated_cap": 6652,
                        "id": 1,
                        "battery_type": 1,
                        "battery_type_str": "NMC 210 10A",
                    },
                ],
                "inv_info": {
                    "fw_version": "V1.10-97.0",
                    "serial_number": "80000296089924470035",
                },
                "ems_data": {
                    "timestamp_ms": 1798210799000,
                    "state": 3,
                    "state_str": "Running",
                    "power": -9,
                    "energy_produced": 5306131,
                    "energy_consumed": 5814902,
                    "sys_temp": 131,
                    "soc_avg": 3588,
                },
                "bms_data": [
                    {
                        "energy_avail": 2175,
                        "cycle_count": 442,
                        "soc": 3556,
                        "state": 5,
                        "state_str": "Connected",
                        "alarm": 0,
                        "alarm_str": [],
                        "tmin": 74,
                        "tmax": 96,
                    },
                    {
                        "energy_avail": 2227,
                        "cycle_count": 366,
                        "soc": 3641,
                        "state": 5,
                        "state_str": "Connected",
                        "alarm": 0,
                        "alarm_str": [],
                        "tmin": 73,
                        "tmax": 89,
                    },
                ],
                "ems_aggregate": {"imported_kwh": 5339.19, "exported_kwh": 5914.22},
                "error_cnt": 0,
            },
            {
                "ecu_id": "68b6b34f37f0",
                "ecu_host": "[FE80::6AB6:B3FF:FE4F:37F0%st4]:5259",
                "ecu_version": "",
                "error": 0,
                "error_str": "No error",
                "op_state": 1,
                "op_state_str": "idle",
                "ems_info": {
                    "protocol_version": 5,
                    "fw_version": "v31.4",
                    "rated_capacity": 13304,
                    "rated_power": 6000,
                    "rated_pv_power": 0,
                    "model": "B6",
                },
                "bms_info": [
                    {
                        "fw_version": "v4-44-g1413a7d",
                        "serial_number": "80000274109724481890",
                        "rated_cap": 6652,
                        "id": 0,
                        "battery_type": 1,
                        "battery_type_str": "NMC 210 10A",
                    },
                    {
                        "fw_version": "v4-44-g1413a7d",
                        "serial_number": "80000274109724521018",
                        "rated_cap": 6652,
                        "id": 1,
                        "battery_type": 1,
                        "battery_type_str": "NMC 210 10A",
                    },
                ],
                "inv_info": {
                    "fw_version": "V1.10-97.0",
                    "serial_number": "80000296119725043457",
                },
                "ems_data": {
                    "timestamp_ms": 1798210799000,
                    "state": 3,
                    "state_str": "Running",
                    "power": -8,
                    "energy_produced": 4479275,
                    "energy_consumed": 4957898,
                    "sys_temp": 143,
                    "soc_avg": 3524,
                },
                "bms_data": [
                    {
                        "energy_avail": 2180,
                        "cycle_count": 362,
                        "soc": 3565,
                        "state": 5,
                        "state_str": "Connected",
                        "alarm": 0,
                        "alarm_str": [],
                        "tmin": 74,
                        "tmax": 92,
                    },
                    {
                        "energy_avail": 2149,
                        "cycle_count": 332,
                        "soc": 3514,
                        "state": 5,
                        "state_str": "Connected",
                        "alarm": 0,
                        "alarm_str": [],
                        "tmin": 73,
                        "tmax": 95,
                    },
                ],
                "ems_aggregate": {"imported_kwh": 4496.35, "exported_kwh": 5023.95},
                "error_cnt": 0,
            },
        ],
        "aggregated": {
            "error": 0,
            "error_str": "No error",
            "op_state": 1,
            "op_state_str": "idle",
            "ems_data": {
                "timestamp_ms": 1798210799000,
                "state": 3,
                "state_str": "Running",
                "power": -17,
                "energy_produced": 9785406,
                "energy_consumed": 10772800,
                "sys_temp": 137,
                "soc_avg": 3556,
            },
        },
        "sensors": [
            {
                "function": "battery",
                "sensor_type": "ems",
                "euid": "000048ca43b8d934",
                "interface": 0,
                "available": True,
                "rssi": 0.00,
                "average_rssi": 0.00,
                "pdr": 0.00,
                "phase": [
                    {"voltage": 235.20, "amp": 0.00, "pf": -0.00, "power": -0.00},
                    {"voltage": 235.20, "amp": 0.00, "pf": -0.00, "power": -0.00},
                    {"voltage": 235.30, "amp": 0.00, "pf": -0.00, "power": -0.00},
                ],
                "frequency": 50.05,
                "total_power": -9,
                "energy_imported": 5339.19,
                "energy_exported": 5914.22,
                "timestamp": 1798210799000,
            },
            {
                "function": "grid",
                "sensor_type": "pulse_ct",
                "node_id": 2,
                "euid": "a46dd4fffea25015",
                "interface": 7,
                "available": True,
                "rssi": -47.00,
                "average_rssi": -47.25,
                "pdr": 100.00,
                "phase": [
                    {"voltage": 235.20, "amp": 1.26, "pf": 0.09, "power": 26.54},
                    {"voltage": 234.90, "amp": 5.98, "pf": 0.72, "power": 1018.66},
                    {"voltage": 235.30, "amp": 5.29, "pf": 1.00, "power": 1243.68},
                ],
                "frequency": 49.95,
                "total_power": 2288,
                "energy_imported": 31719.96,
                "energy_exported": 10556.53,
                "timestamp": 1798210797950,
            },
            {
                "function": "load",
                "sensor_type": "virtual",
                "euid": "0000000000000000",
                "interface": 0,
                "available": True,
                "rssi": 0.00,
                "average_rssi": 0.00,
                "pdr": 0.00,
                "phase": [
                    {"voltage": 235.20, "amp": 1.26, "pf": -1.00, "power": -297.28},
                    {"voltage": 234.90, "amp": 5.98, "pf": -1.00, "power": -1405.17},
                    {"voltage": 235.30, "amp": 5.29, "pf": -1.00, "power": -1245.11},
                ],
                "frequency": 49.95,
                "total_power": -2271,
                "energy_imported": 2251.24,
                "energy_exported": 37642.79,
                "timestamp": 1798210799000,
            },
            {
                "function": "battery",
                "sensor_type": "ems",
                "euid": "000068b6b34f37f0",
                "interface": 0,
                "available": True,
                "rssi": 0.00,
                "average_rssi": 0.00,
                "pdr": 0.00,
                "phase": [
                    {"voltage": 235.60, "amp": 0.00, "pf": -0.00, "power": -0.00},
                    {"voltage": 235.60, "amp": 0.00, "pf": -0.00, "power": -0.00},
                    {"voltage": 235.40, "amp": 0.00, "pf": -0.00, "power": -0.00},
                ],
                "frequency": 50.05,
                "total_power": -8,
                "energy_imported": 4496.35,
                "energy_exported": 5023.95,
                "timestamp": 1798210799000,
            },
            {
                "function": "solar",
                "sensor_type": "pulse_ct",
                "node_id": 3,
                "euid": "a46dd4fffea2561b",
                "interface": 7,
                "available": True,
                "rssi": -78.00,
                "average_rssi": -78.11,
                "pdr": 100.00,
                "phase": [
                    {"voltage": 235.10, "amp": None, "pf": None, "power": None},
                    {"voltage": 235.10, "amp": None, "pf": None, "power": None},
                    {"voltage": 235.20, "amp": None, "pf": None, "power": None},
                ],
                "frequency": 49.95,
                "total_power": 0,
                "energy_imported": 15390.33,
                "energy_exported": 11.07,
                "timestamp": 1798210795951,
            },
        ],
    }

    mock_session = MagicMock()
    mock_get_response = AsyncMock()
    mock_get_response.status = 200
    mock_get_response.json = AsyncMock(return_value=live_payload)
    mock_get_response.__aenter__ = AsyncMock(return_value=mock_get_response)
    mock_get_response.__aexit__ = AsyncMock(return_value=None)
    mock_session.get = MagicMock(return_value=mock_get_response)

    mock_post_response = AsyncMock()
    mock_post_response.status = 200
    mock_post_response.text = AsyncMock(return_value=mock_schedule_response)
    mock_post_response.__aenter__ = AsyncMock(return_value=mock_post_response)
    mock_post_response.__aexit__ = AsyncMock(return_value=None)
    mock_session.post = MagicMock(return_value=mock_post_response)

    with patch(
        "custom_components.homevolt_local.coordinator.async_get_clientsession",
        return_value=mock_session,
    ):
        await setup_integration(hass, mock_config_entry)
        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    system_battery = hass.states.get("sensor.system_battery")
    assert system_battery is not None
    assert system_battery.state == "35.56"
    assert system_battery.attributes.get("icon") == "mdi:battery-40"

    inv1_battery = hass.states.get("sensor.inverter_1_battery")
    assert inv1_battery is not None
    assert inv1_battery.state == "35.88"

    inv2_battery = hass.states.get("sensor.inverter_2_battery")
    assert inv2_battery is not None
    assert inv2_battery.state == "35.24"

    grid_power = hass.states.get("sensor.grid_power")
    assert grid_power is not None
    assert grid_power.state == "2288"

    load_power = hass.states.get("sensor.load_power")
    assert load_power is not None
    assert load_power.state == "-2271"

    solar_power = hass.states.get("sensor.solar_power")
    assert solar_power is not None
    assert solar_power.state == "0"


def test_get_aggregated_soc_zero() -> None:
    """Test explicit soc_avg of 0 returns 0.0 instead of falling back."""
    data = HomevoltData.from_dict(
        {
            "aggregated": {"ems_data": {"soc_avg": 0}},
            "ems": [{"ecu_id": "a", "ems_data": {"soc_avg": 5000}}],
            "sensors": [],
        }
    )
    assert _get_aggregated_soc(data) == 0.0


def test_get_aggregated_soc_legacy_bms_fallback() -> None:
    """Test fallback to legacy aggregated.bms_data[1].soc when soc_avg is absent."""
    data = HomevoltData.from_dict(
        {
            "aggregated": {
                "ems_data": {},
                "bms_data": [{"soc": 1000}, {"soc": 4250}],
            },
            "ems": [{"ecu_id": "a", "ems_data": {"soc_avg": 5000}}],
            "sensors": [],
        }
    )
    assert _get_aggregated_soc(data) == 42.5


def test_get_aggregated_soc_ems_average_fallback() -> None:
    """Test fallback to averaging data.ems soc_avg when aggregated has neither."""
    data = HomevoltData.from_dict(
        {
            "aggregated": {"ems_data": {}, "bms_data": []},
            "ems": [
                {"ecu_id": "a", "ems_data": {"soc_avg": 3588}},
                {"ecu_id": "b", "ems_data": {"soc_avg": 3524}},
            ],
            "sensors": [],
        }
    )
    assert _get_aggregated_soc(data) == 35.56


def test_get_aggregated_soc_empty() -> None:
    """Test empty data returns None."""
    data = HomevoltData.from_dict({"aggregated": {}, "ems": [], "sensors": []})
    assert _get_aggregated_soc(data) is None


async def test_swedish_translations_device_and_entity_names(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_schedule_response: str,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test Swedish device and entity names are distinct and properly translated."""
    live_payload = {
        "$type": "ems_data",
        "ts": 1798210799,
        "ems": [
            {
                "ecu_id": "48ca43b8d934",
                "error_str": "No error",
                "op_state_str": "idle",
                "ems_info": {"fw_version": "v31.4", "rated_capacity": 13304},
                "bms_info": [
                    {
                        "fw_version": "v4",
                        "serial_number": "BMS_1_0",
                        "rated_cap": 6652,
                        "id": 0,
                    },
                    {
                        "fw_version": "v4",
                        "serial_number": "BMS_1_1",
                        "rated_cap": 6652,
                        "id": 1,
                    },
                ],
                "inv_info": {"serial_number": "INV_1"},
                "ems_data": {"state_str": "Running", "sys_temp": 131, "soc_avg": 3588},
                "bms_data": [
                    {"soc": 3556, "tmin": 74, "tmax": 96},
                    {"soc": 3641, "tmin": 73, "tmax": 89},
                ],
                "ems_aggregate": {"imported_kwh": 1.0, "exported_kwh": 2.0},
            },
            {
                "ecu_id": "68b6b34f37f0",
                "error_str": "No error",
                "op_state_str": "idle",
                "ems_info": {"fw_version": "v31.4", "rated_capacity": 13304},
                "bms_info": [
                    {
                        "fw_version": "v4",
                        "serial_number": "BMS_2_0",
                        "rated_cap": 6652,
                        "id": 0,
                    },
                    {
                        "fw_version": "v4",
                        "serial_number": "BMS_2_1",
                        "rated_cap": 6652,
                        "id": 1,
                    },
                ],
                "inv_info": {"serial_number": "INV_2"},
                "ems_data": {"state_str": "Running", "sys_temp": 143, "soc_avg": 3524},
                "bms_data": [
                    {"soc": 3565, "tmin": 74, "tmax": 92},
                    {"soc": 3514, "tmin": 73, "tmax": 95},
                ],
                "ems_aggregate": {"imported_kwh": 1.0, "exported_kwh": 2.0},
            },
        ],
        "aggregated": {
            "error_str": "No error",
            "op_state_str": "idle",
            "ems_data": {"state_str": "Running", "power": -17, "soc_avg": 3556},
        },
        "sensors": [
            {
                "function": "grid",
                "euid": "grid_euid",
                "node_id": 2,
                "available": True,
                "total_power": 2288,
            },
            {
                "function": "load",
                "euid": "0000000000000000",
                "node_id": 0,
                "available": True,
                "total_power": -2271,
            },
            {
                "function": "solar",
                "euid": "solar_euid",
                "node_id": 3,
                "available": True,
                "total_power": 0,
            },
        ],
    }

    mock_session = MagicMock()
    mock_get_response = AsyncMock()
    mock_get_response.status = 200
    mock_get_response.json = AsyncMock(return_value=live_payload)
    mock_get_response.__aenter__ = AsyncMock(return_value=mock_get_response)
    mock_get_response.__aexit__ = AsyncMock(return_value=None)
    mock_session.get = MagicMock(return_value=mock_get_response)

    mock_post_response = AsyncMock()
    mock_post_response.status = 200
    mock_post_response.text = AsyncMock(return_value=mock_schedule_response)
    mock_post_response.__aenter__ = AsyncMock(return_value=mock_post_response)
    mock_post_response.__aexit__ = AsyncMock(return_value=None)
    mock_session.post = MagicMock(return_value=mock_post_response)

    hass.config.language = "sv"
    with patch(
        "custom_components.homevolt_local.coordinator.async_get_clientsession",
        return_value=mock_session,
    ):
        await setup_integration(hass, mock_config_entry)

    devices = dr.async_entries_for_config_entry(
        device_registry, mock_config_entry.entry_id
    )
    device_names = {d.name for d in devices}
    assert device_names == {
        "System",
        "Växelriktare 1",
        "Växelriktare 2",
        "Växelriktare 1 Batteri 1",
        "Växelriktare 1 Batteri 2",
        "Växelriktare 2 Batteri 1",
        "Växelriktare 2 Batteri 2",
        "Elnät",
        "Solceller",
        "Förbrukning",
    }

    system_device = next(d for d in devices if d.name == "System")
    inv1_device = next(d for d in devices if d.name == "Växelriktare 1")
    bms1_device = next(d for d in devices if d.name == "Växelriktare 1 Batteri 1")
    grid_device = next(d for d in devices if d.name == "Elnät")
    assert inv1_device.via_device_id == system_device.id
    assert bms1_device.via_device_id == inv1_device.id
    assert grid_device.via_device_id == system_device.id

    entries = er.async_entries_for_config_entry(
        entity_registry, mock_config_entry.entry_id
    )
    system_names = {e.original_name for e in entries if e.device_id == system_device.id}
    assert {
        "Status",
        "Aktuellt schema",
        "Fel",
        "Laddningsstatus",
        "Lokalt läge",
    }.issubset(system_names)


def _flatten_translations(data: dict, prefix: str = "") -> dict[str, str]:
    """Flatten nested translation dicts to dotted keys."""
    result: dict[str, str] = {}
    for key, value in data.items():
        full_key = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            result.update(_flatten_translations(value, full_key))
        else:
            result[full_key] = value
    return result


def _placeholders(text: str) -> set[str]:
    """Extract format placeholders from a translation string."""
    return {
        field_name
        for _, field_name, _, _ in string.Formatter().parse(text)
        if field_name is not None
    }


def test_translation_files_consistent() -> None:
    """Test strings.json, en.json, and sv.json share identical keys and placeholders."""
    base = Path(__file__).parent.parent / "custom_components" / "homevolt_local"
    strings = _flatten_translations(
        json.loads((base / "strings.json").read_text(encoding="utf-8"))
    )
    en = _flatten_translations(
        json.loads((base / "translations" / "en.json").read_text(encoding="utf-8"))
    )
    sv = _flatten_translations(
        json.loads((base / "translations" / "sv.json").read_text(encoding="utf-8"))
    )

    assert set(en.keys()) == set(strings.keys())
    assert set(sv.keys()) == set(strings.keys())
    assert en == strings
    for key, value in strings.items():
        assert _placeholders(en[key]) == _placeholders(value), key
        assert _placeholders(sv[key]) == _placeholders(value), key
