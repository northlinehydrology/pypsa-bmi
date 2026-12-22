# Standard names

The BMI variable names follow the [CSDMS Standard Names](https://csdms.colorado.edu/wiki/CSDMS_Standard_Names)
(CSN) rules: an object part, `__`, then a quantity part. `_` joins words, `-` bundles a multi-word term and `~` adds
an adjective after a noun. Units are never in the name.

The CSN registry ([csdms/standard_names_registry](https://github.com/csdms/standard_names_registry), `names.txt`)
was last changed on 2016-08-03 (commit `7f971e5`) and has almost no power-system names. Every name here is new,
built by the CSN rules. A copy of the registry at that commit is in `tests/data/csdms_names.txt`.

`tests/test_standard_names.py` holds this table to the wrapper: every name passes the CSN grammar, the table lists
exactly the names the BMI returns on the test networks, and each row's status matches the pinned registry.

Status is `registry` for a name in the registry and `new` for one that isn't. The closest registry name is given
where one shares the quantity's form; blank where none is close. Variables of a kind with no objects in the network
(no storage units, say) are not returned.

| BMI name | In/out | Units | Status | Closest registry name | Model variable | Meaning |
|---|---|---|---|---|---|---|
| `bus_load~added__power` | in | MW | new | | `p_set` of the wrapper's load `<bus> added load` | Load added at the bus on top of the network's own, by hour (a campus) |
| `generator__available_capacity_fraction` | in | 1 | new | | multiplies the network's own `generators_t.p_max_pu` | Share of the generator's available capacity that stays available, by hour (a derating); 1 until set |
| `line__capacity_fraction` | in | 1 | new | | multiplies the network's own `lines_t.s_max_pu` | Share of the line's capacity that stays available, by hour; 1 until set |
| `link__capacity_fraction` | in | 1 | new | | multiplies the network's own `links_t.p_max_pu` and `links_t.p_min_pu` | Share of the link's capacity that stays available, by hour (a pipeline or a gas field losing output); 1 until set |
| `generator__power` | out | MW | new | `channel_water__power` | `generators_t.p` | Each generator's dispatch, by hour; the wrapper's load-shedding generators are left out |
| `bus_load~unserved__power` | out | MW | new | | `generators_t.p` of the wrapper's generator `<bus> load shedding` | Load at the bus that no supply met, by hour |
| `bus_load__power` | out | MW | new | | `loads_t.p`, summed by bus | Load at the bus, the network's own and the added, by hour; at a gas bus it is gas load |
| `bus__marginal_price` | out | currency MWh-1 | new | `automobile__new_price` | `buses_t.marginal_price` | Marginal price at the bus, by hour; NaN in a mixed-integer window (unit commitment) |
| `line__active_power` | out | MW | new | | `lines_t.p0` | Power into the line at `bus0`, by hour |
| `link_bus0__power` | out | MW | new | | `links_t.p0` | What the link takes in at `bus0`, by hour, in the carrier's units (MW of electricity or gas) |
| `link_bus1__power` | out | MW | new | | `links_t.p1` | The link's flow at `bus1`, by hour, negative where it delivers |
| `link_bus2__power` | out | MW | new | | `links_t.p2` | The link's flow at `bus2`, by hour, negative where it delivers; t/h at a CO2 bus; returned only where some link has a `bus2` |
| `storage-unit__power` | out | MW | new | | `storage_units_t.p` | Each storage unit's power, by hour, positive discharging |
| `storage-unit__energy` | out | MWh | new | | `storage_units_t.state_of_charge` | Energy held in the storage unit at the end of each hour |
| `store__power` | out | MW | new | | `stores_t.p` | Each store's power, by hour, positive giving to its bus; t/h at a CO2 store |
| `store__energy` | out | MWh | new | | `stores_t.e` | Energy (or CO2) held in the store at the end of each hour |
| `network__power_loss` | out | MW | new | | `p0 + p1 (+ p2 ...)` of every line, transformer and link, summed | Network-wide losses, by hour; with multi-carrier links it includes each conversion |
| `bus__nominal_voltage` | out | kV | new | `battery__voltage` | `buses.v_nom` | Each bus's nominal voltage |
| `generator__nominal_power` | out | MW | new | `automobile_engine__max_of_output_power` | `generators.p_nom` | Each generator's rated power |
| `line__nominal_apparent_power` | out | MVA | new | | `lines.s_nom` | Each line's rated apparent power |
| `link__nominal_power` | out | MW | new | | `links.p_nom` | Each link's rated power, at `bus0` |
| `storage-unit__nominal_power` | out | MW | new | | `storage_units.p_nom` | Each storage unit's rated power |
| `storage-unit__energy_capacity` | out | MWh | new | | `storage_units.p_nom * storage_units.max_hours` | Each storage unit's energy capacity |
| `store__energy_capacity` | out | MWh | new | | `stores.e_nom` | Each store's energy capacity |

24 names: 0 in the registry, 24 new. `storage-unit` is PyPSA's StorageUnit and `store` its Store. The model variables
are PyPSA's, on the network `n` (`n.generators_t.p`). The currency in the price's units is the config's `currency`
(USD by default).

A network with links of more than three ports adds `link_bus3__power` and on, from `links_t.p3` and on,
in the same form as `link_bus2__power`. The test checks their names against the grammar too.

## Renamed in 0.3.0

0.3.0 renamed 13 of the 24 names to follow CSN and to fix three that said the wrong thing: `electric` is dropped
(a gas bus's load and a gas supply are not electric), `storage__state_of_charge` held MWh, not a fraction, so it is
`storage-unit__energy`; the network's losses include each conversion in a multi-carrier link, so they are
`network__power_loss`; and links carry DC, gas and CO2, so their ports are `link_bus0__power`, `link_bus1__power`
and on, not active power. There are no aliases.

| 0.2 name | 0.3 name |
|---|---|
| `bus_electric_load__added_power` | `bus_load~added__power` |
| `generator__electric_power` | `generator__power` |
| `bus__unserved_power` | `bus_load~unserved__power` |
| `bus_electric_load__power` | `bus_load__power` |
| `line__active_power_flow` | `line__active_power` |
| `link__active_power_flow` | `link_bus0__power` |
| `link_bus1__active_power_flow` | `link_bus1__power` |
| `link_bus2__active_power_flow` | `link_bus2__power` |
| `storage__electric_power` | `storage-unit__power` |
| `storage__state_of_charge` | `storage-unit__energy` |
| `network__transmission_power_loss` | `network__power_loss` |
| `storage__nominal_power` | `storage-unit__nominal_power` |
| `storage__energy_capacity` | `storage-unit__energy_capacity` |
