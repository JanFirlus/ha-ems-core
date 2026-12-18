"""Beispiel-Antwort von GET /api/v1/integration/state (ems-stack, Format 1)."""
import copy

_STATE = {
    "version": 1,
    "generated_at": "2026-12-05T20:00:00+00:00",
    "permissions": {"role": "admin", "can_control": True, "reason": None},
    "features": ["octopus", "departures", "price_control", "heating"],
    "energy": {
        "power": {"pv_production_w": 1200.0, "grid_import_w": 300.0, "grid_export_w": 0.0,
                  "house_consumption_w": 1500.0, "consumer_w": None, "battery_power_w": None,
                  "battery_soc_percent": None},
        "meters": {"grid_import_kwh": 12345.6, "grid_export_kwh": None},
        "totals": {"since": "2026-11-30T10:00:00Z", "pv_kwh": 40.5, "grid_import_kwh": 250.25,
                   "grid_export_kwh": 3.0, "battery_charge_kwh": None, "battery_discharge_kwh": None,
                   "consumption_kwh": 287.75, "loadpoint_kwh": 120.0},
        "stale": False, "stale_sources": [],
    },
    "charging": {
        "points": [{
            "id": "wb1", "name": "Garage", "vendor": "goe", "priority": 1, "mode": "pv", "mode_label": "Nur PV",
            "effective_mode": "pv", "cheap_ready_by": "07:00", "cheap_max_ct": None, "min_amps": 6,
            "max_amps": 16, "power_w": 4200.0, "target_amps": 6, "phases": 3, "online": True,
            "vehicle_connected": True, "limited_by": "grid_limit", "state": "charging", "state_label": "Lädt",
            "state_detail": "Durch Hausanschluss-Limit begrenzt",
            "reason": "Nur PV: Überschuss erreicht die Schwelle", "limit": "Durch Hausanschluss-Limit begrenzt",
            "origin": {"pv_w": 3000.0, "battery_w": 0.0, "grid_w": 1200.0},
            "explanation": "Lädt · Nur PV: Überschuss erreicht die Schwelle · Durch Hausanschluss-Limit begrenzt",
            "departure": None, "plan_priority": None, "vehicle": None,
        }],
        "modes": [{"id": "manual", "label": "Manuell (EMS regelt nicht)", "needs_octopus": False},
                  {"id": "immediate", "label": "Sofort", "needs_octopus": False},
                  {"id": "pv", "label": "Nur PV", "needs_octopus": False},
                  {"id": "octopus", "label": "Stromanbieter steuert", "needs_octopus": True, "available": False},
                  {"id": "cheap", "label": "Günstig laden (Tibber)", "base_label": "Günstig laden",
                   "provider": "Tibber", "available": True, "needs_octopus": False}],
        "plan_priority": {"enabled": False, "scope": "limited", "release_delay_s": 600},
        "grid": {"enabled": True, "limit_w": 23150.0, "headroom_w": 9000.0, "free_w": 4800.0, "limiting": True},
        "age_s": 3.0,
    },
    "departures": {
        "vehicles": [
            {"vehicle_id": "elroq", "vehicle_name": "Elroq", "next_at": "2026-12-07T06:00:00+00:00",
             "next_departure_id": "d1", "next_target_soc": 80.0, "wallbox_id": "wb1"},
            {"vehicle_id": "buzz", "vehicle_name": "ID. Buzz", "next_at": None, "next_departure_id": None,
             "next_target_soc": None, "wallbox_id": None},
        ],
        "items": [{"id": "d1", "vehicle_id": "elroq", "kind": "weekly", "time": "07:00", "weekdays": [0, 1, 2, 3, 4],
                   "at": None, "target_soc": 80.0, "enabled": True, "label": None,
                   "next_at": "2026-12-07T06:00:00+00:00"}],
    },
    "vehicles": [
        {"id": "elroq", "name": "Elroq", "enabled": True, "battery_kwh": 77.0, "soc_percent": 62.0,
         "soc_source": "api", "range_km": 280.0, "odometer_km": 12345.0,
         "consumption_kwh_100km": 17.5, "km_per_kwh": 5.71, "consumption_source": "trip", "car_target_soc": 90,
         "car_target_soc_options": [50, 60, 70, 80, 90, 100], "car_charging_state": "Lädt",
         "car_plug_connected": True, "car_remaining_minutes": 95, "car_data_at": "2026-12-05T19:55:00+00:00",
         "car_error": None, "api_provider": "Škoda", "connected": True, "charge_point_id": "wb1",
         "charge_point_name": "Garage", "power_w": 4200.0, "mode": "pv", "mode_label": "Nur PV",
         "state": "charging", "state_label": "Lädt",
         "explanation": "Lädt · Nur PV: Überschuss erreicht die Schwelle", "paused": False,
         "next_departure": {"at": "2026-12-07T06:00:00+00:00", "target_soc": 80.0, "departure_id": "d1"},
         "plan": {"source": "departure", "via": "tariff", "phase": "hold", "phase_label": "wartet",
                  "target_soc": 80.0, "ready_by": "2026-12-07T06:00:00+00:00",
                  "latest_start": "2026-12-07T02:30:00+00:00", "need_kwh": 15.4, "duration_min": 120,
                  "power_kw": 11.0, "charge_now": False, "price_ct_kwh": 24.5, "pv_expected_kwh": None,
                  "windows": [{"start": "2026-12-07T01:00:00+00:00", "end": "2026-12-07T03:00:00+00:00"}],
                  "reason": "günstigste Stunden vor der Abfahrt", "label": None}},
        {"id": "buzz", "name": "ID. Buzz", "enabled": True, "battery_kwh": None, "soc_percent": None,
         "soc_source": None, "range_km": None, "odometer_km": None, "car_target_soc": None,
         "car_target_soc_options": [], "car_charging_state": None, "car_plug_connected": None,
         "car_remaining_minutes": None, "car_data_at": None, "car_error": None, "api_provider": None,
         "connected": False, "charge_point_id": None, "charge_point_name": None, "power_w": None, "mode": None,
         "mode_label": None, "state": None, "state_label": None, "explanation": None, "paused": False,
         "next_departure": None, "plan": None},
    ],
    "heatpumps": [{
        "device_id": "wp1", "name": "Vitocal", "role": "heatpump_power", "vendor": "viessmann", "online": True,
        "error": None, "power_w": 850.0, "thermal_w": 3400.0, "cop": 4.0, "energy_today_kwh": 6.5,
        "heat_today_kwh": 24.0, "work_factor_today": 3.69, "work_factor_7d": None, "operating_mode": "heating",
        "compressor_active": True, "defrosting": False, "demand": "Heizt",
        "price_control": {"method": "sg_ready", "enabled": True, "state": "3",
                          "state_label": "läuft verstärkt (SG-Ready 3)", "reason": "günstige Stunde"},
    }],
    "price": {"source": "tibber", "source_label": "Tibber", "dynamic": True, "current_ct_kwh": 24.5,
              "min_24h_ct_kwh": 18.0, "max_24h_ct_kwh": 35.0, "avg_24h_ct_kwh": 26.0,
              "cheapest": {"start": "2026-12-06T02:00:00+00:00", "end": "2026-12-06T03:00:00+00:00",
                           "price_ct_kwh": 18.0},
              "known_until": "2026-12-06T23:00:00+00:00",
              "slots": [{"start": "2026-12-05T20:00:00+00:00", "end": "2026-12-05T21:00:00+00:00",
                         "price_ct_kwh": 24.5}]},
    "price_rules": [
        {"device_id": "wp1", "name": "Vitocal", "method": "sg_ready", "method_label": "SG-Ready mit zwei Relais",
         "kind": "heat", "enabled": True, "applied": True, "error": None, "state": "3",
         "state_label": "läuft verstärkt (SG-Ready 3)", "reason": "günstige Stunde", "active": True,
         "windows": [], "target_soc": None, "once": None},
        {"device_id": "bat1", "name": "SENEC", "method": "battery_charge",
         "method_label": "Akku aus dem Netz laden (Notladung)", "kind": "battery", "enabled": False,
         "applied": False, "error": None, "state": "off", "state_label": "aus", "reason": "Regel aus",
         "active": False, "windows": [], "target_soc": 50.0, "once": True},
    ],
    "grid_14a": {"active": False, "signal_state": "inactive", "limit_w": None, "available_w": None,
                 "budget_w": None, "baseline_reserve_w": 600.0, "below_minimum": False},
}


def state(**changes):
    data = copy.deepcopy(_STATE)
    data.update(changes)
    return data


STATE = state()
