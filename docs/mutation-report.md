# AC3 Mutation Testing Report

- Task: GridShift B4 energy dispatch large-scale migration and upgrade (pid 16857)
- Method: single non-equivalent source mutation applied to the reference implementation; full hidden grading suite re-run inside the task container
- Mutants defined: 14
- Mutants killed: 14
- Mutation score: 100.0%
- Machine-readable log: [docs/ac3-mutation.jsonl](ac3-mutation.jsonl)

| ID | File | Operator | Mutation | Killed | Exit | Failed tests | Examples |
| --- | --- | --- | --- | --- | --- | --- | --- |
| M01 | legacy.py | timezone-ignored | substation timestamps are interpreted as UTC instead of the IANA zone | yes | 1 | 12 | test_15min_zero_order_hold, test_all_constraints_clean, test_battery_power_and_soc |
| M02 | legacy.py | dst-gap-kept | the nonexistent spring-forward local hour is stored at naive UTC instead of dropped | yes | 1 | 1 | test_migrate_cli_and_report |
| M03 | legacy.py | dst-repeat-omitted | the missing second occurrence of the fall-back hour is not reconstructed | yes | 1 | 6 | test_all_constraints_clean, test_demand_balance, test_dst_fall_back_repeated_hour_reconstructed |
| M04 | legacy.py | scale-ignored | catalog unit scales are forced to 1.0 (kW/cents not converted) | yes | 1 | 9 | test_15min_zero_order_hold, test_blank_interpolation_matches_oracle, test_catalog_table |
| M05 | legacy.py | fill-zero | missing hourly values are filled with 0.0 instead of linear interpolation | yes | 1 | 4 | test_blank_interpolation_matches_oracle, test_history_backfill_matches_oracle, test_sampled_grid_values_match_oracle |
| M06 | db.py | expansion-interpolated | 15-minute steps add a ramp instead of holding the hourly value | yes | 1 | 8 | test_15min_zero_order_hold, test_all_constraints_clean, test_battery_power_and_soc |
| M07 | optimizer.py | soc-bounds-removed | battery SOC lower/upper bounds are removed from the LP | yes | 1 | 3 | test_all_constraints_clean, test_battery_power_and_soc, test_verify_cli |
| M08 | optimizer.py | terminal-soc-relaxed | end-of-horizon battery SOC is no longer required to return to its initial level | yes | 1 | 3 | test_all_constraints_clean, test_battery_power_and_soc, test_verify_cli |
| M09 | optimizer.py | battery-power-relaxed | battery charge/discharge power limits are multiplied by ten | yes | 1 | 3 | test_all_constraints_clean, test_battery_power_and_soc, test_verify_cli |
| M10 | optimizer.py | thermal-derate-ignored | thermal derate is ignored in the effective maximum output | yes | 1 | 3 | test_all_constraints_clean, test_thermal_limits_and_min_output, test_verify_cli |
| M11 | optimizer.py | merit-order-removed | thermal marginal cost is zeroed in the objective (merit order ignored) | yes | 1 | 1 | test_objective_within_oracle_budget |
| M12 | optimizer.py | balance-over-supply | demand balance is solved for 110% of the actual hourly load | yes | 1 | 4 | test_all_constraints_clean, test_demand_balance, test_objective_within_oracle_budget |
| M13 | optimizer.py | renewable-capacity-relaxed | wind/solar availability caps are multiplied by ten | yes | 1 | 3 | test_all_constraints_clean, test_renewable_bounds, test_verify_cli |
| M14 | migrate.py | history-skipped | history backfill table is never loaded | yes | 1 | 3 | test_history_backfill_matches_oracle, test_history_shape, test_migrate_is_idempotent |

Last run summary lines:

- M01: 12 failed, 16 passed, 3 warnings in 113.58s (0:01:53)
- M02: 1 failed, 27 passed, 3 warnings in 82.07s (0:01:22)
- M03: 6 failed, 22 passed, 3 warnings in 149.61s (0:02:29)
- M04: 9 failed, 6 passed, 3 warnings, 13 errors in 59.73s
- M05: 4 failed, 11 passed, 3 warnings, 13 errors in 65.26s (0:01:05)
- M06: 8 failed, 20 passed, 3 warnings in 94.24s (0:01:34)
- M07: 3 failed, 25 passed, 3 warnings in 72.77s (0:01:12)
- M08: 3 failed, 25 passed, 3 warnings in 83.76s (0:01:23)
- M09: 3 failed, 25 passed, 3 warnings in 72.97s (0:01:12)
- M10: 3 failed, 25 passed, 3 warnings in 70.76s (0:01:10)
- M11: 1 failed, 27 passed, 3 warnings in 70.20s (0:01:10)
- M12: 4 failed, 24 passed, 3 warnings in 61.24s (0:01:01)
- M13: 3 failed, 25 passed, 3 warnings in 66.91s (0:01:06)
- M14: 3 failed, 25 passed, 3 warnings in 69.00s (0:01:08)
