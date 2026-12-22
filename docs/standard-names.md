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
| `generator__power` | out | MW | new | `channel_water__power` | `generators_t.p` | Each generator's dispatch, by hour; the wrapper's load-shedding generators are left out; NaN at a CO2 bus |
| `generator_carbon-dioxide__mass_flow_rate` | out | kg s-1 | new | `channel_water__mass_flow_rate` | `generators_t.p` x 1000 / 3600 | CO2 a generator at a CO2 bus gives its bus (process emissions), by hour; NaN at other generators; returned only where a generator sits at a CO2 bus |
| `bus_load~unserved__power` | out | MW | new | | `generators_t.p` of the wrapper's generator `<bus> load shedding` | Load at the bus that no supply met, by hour; NaN at a CO2 bus |
| `bus_load~unserved_carbon-dioxide__mass_flow_rate` | out | kg s-1 | new | `channel_water__mass_flow_rate` | `generators_t.p` of the wrapper's generator `<bus> load shedding` x 1000 / 3600 | CO2 load at a CO2 bus that no supply met, by hour; NaN at other buses; returned only where a load sits at a CO2 bus |
| `bus_load__power` | out | MW | new | | `loads_t.p`, summed by bus | Load at the bus, the network's own and the added, by hour; at a gas bus it is gas load; NaN at a CO2 bus |
| `bus_load_carbon-dioxide__mass_flow_rate` | out | kg s-1 | new | `channel_water__mass_flow_rate` | `loads_t.p`, summed by bus, x 1000 / 3600 | CO2 load at a CO2 bus, by hour (negative where the load emits into the bus, as PyPSA-Eur's emissions loads do); NaN at other buses; returned only where a load sits at a CO2 bus |
| `bus__marginal_price` | out | currency MWh-1 | new | `automobile__new_price` | `buses_t.marginal_price` | Marginal price at the bus, by hour; NaN in a mixed-integer window (unit commitment) and at a CO2 bus |
| `bus_carbon-dioxide__marginal_price` | out | currency kg-1 | new | `automobile__new_price` | `buses_t.marginal_price` / 1000 | Marginal price of CO2 at a CO2 bus, by hour, per kg (PyPSA's is per t); NaN at other buses and in a mixed-integer window |
| `line__active_power` | out | MW | new | | `lines_t.p0` | Power into the line at `bus0`, by hour |
| `link_bus0__power` | out | MW | new | | `links_t.p0` | What the link takes in at `bus0`, by hour (MW of electricity or gas); NaN where `bus0` is a CO2 bus |
| `link_bus1__power` | out | MW | new | | `links_t.p1` | The link's flow at `bus1`, by hour, negative where it delivers; NaN where `bus1` is a CO2 bus |
| `link_bus2__power` | out | MW | new | | `links_t.p2` | The link's flow at `bus2`, by hour, negative where it delivers; 0 for a link with no `bus2`, NaN where it is a CO2 bus; returned only where some link has a `bus2` |
| `link_bus0_carbon-dioxide__mass_flow_rate` | out | kg s-1 | new | `channel_water__mass_flow_rate` | `links_t.p0` x 1000 / 3600 | CO2 the link takes in at `bus0` where that is a CO2 bus (a sequestration link), by hour; NaN elsewhere |
| `link_bus1_carbon-dioxide__mass_flow_rate` | out | kg s-1 | new | `channel_water__mass_flow_rate` | `links_t.p1` x 1000 / 3600 | CO2 at `bus1` where that is a CO2 bus, by hour, negative where the link delivers; NaN elsewhere |
| `link_bus2_carbon-dioxide__mass_flow_rate` | out | kg s-1 | new | `channel_water__mass_flow_rate` | `links_t.p2` x 1000 / 3600 | CO2 at `bus2` where that is a CO2 bus (a gas plant's emissions), by hour, negative where the link delivers; NaN elsewhere; returned only where some link has a `bus2` |
| `storage-unit__power` | out | MW | new | | `storage_units_t.p` | Each storage unit's power, by hour, positive discharging; NaN at a CO2 bus |
| `storage-unit__energy` | out | MWh | new | | `storage_units_t.state_of_charge` | Energy held in the storage unit at the end of each hour; NaN at a CO2 bus |
| `store__power` | out | MW | new | | `stores_t.p` | Each store's power, by hour, positive giving to its bus; NaN at a CO2 bus |
| `store__energy` | out | MWh | new | | `stores_t.e` | Energy held in the store at the end of each hour; NaN at a CO2 bus |
| `store_carbon-dioxide__mass_flow_rate` | out | kg s-1 | new | `channel_water__mass_flow_rate` | `stores_t.p` x 1000 / 3600 | CO2 a store at a CO2 bus gives its bus, by hour (negative taking it in); NaN at other stores |
| `store_carbon-dioxide__mass` | out | kg | new | `automobile__mass` | `stores_t.e` x 1000 | CO2 held in a store at a CO2 bus at the end of each hour; NaN at other stores |
| `network__power_loss` | out | MW | new | | `p0 + p1 (+ p2 ...)` of every line, transformer and link, summed | Network-wide losses, by hour; with multi-carrier links it includes each conversion; ports at CO2 buses are left out |
| `bus__nominal_voltage` | out | kV | new | `battery__voltage` | `buses.v_nom` | Each bus's nominal voltage |
| `generator__nominal_power` | out | MW | new | `automobile_engine__max_of_output_power` | `generators.p_nom` | Each generator's rated power; NaN at a CO2 bus |
| `generator_carbon-dioxide__nominal_mass_flow_rate` | out | kg s-1 | new | `channel_water__mass_flow_rate` | `generators.p_nom` x 1000 / 3600 | Rated CO2 flow of a generator at a CO2 bus; NaN at other generators; returned only where a generator sits at a CO2 bus |
| `line__nominal_apparent_power` | out | MVA | new | | `lines.s_nom` | Each line's rated apparent power |
| `link__nominal_power` | out | MW | new | | `links.p_nom` | Each link's rated power, at `bus0`; NaN where `bus0` is a CO2 bus |
| `link_carbon-dioxide__nominal_mass_flow_rate` | out | kg s-1 | new | `channel_water__mass_flow_rate` | `links.p_nom` x 1000 / 3600 | Each link's rated CO2 flow, at `bus0`, where `bus0` is a CO2 bus (a sequestration link); NaN elsewhere; returned only where some link's `bus0` is a CO2 bus |
| `storage-unit__nominal_power` | out | MW | new | | `storage_units.p_nom` | Each storage unit's rated power; NaN at a CO2 bus |
| `storage-unit__energy_capacity` | out | MWh | new | | `storage_units.p_nom * storage_units.max_hours` | Each storage unit's energy capacity; NaN at a CO2 bus |
| `store__energy_capacity` | out | MWh | new | | `stores.e_nom` | Each store's energy capacity; NaN at a CO2 bus |
| `store_carbon-dioxide__mass_capacity` | out | kg | new | | `stores.e_nom` x 1000 | CO2 capacity of a store at a CO2 bus; NaN at other stores |

36 names: 0 in the registry, 36 new. `storage-unit` is PyPSA's StorageUnit and `store` its Store. The model variables
are PyPSA's, on the network `n` (`n.generators_t.p`). The currency in the price's units is the config's `currency`
(USD by default).

A network with links of more than three ports adds `link_bus3__power` and on, from `links_t.p3` and on,
in the same form as `link_bus2__power` (and `link_bus3_carbon-dioxide__mass_flow_rate` and on, where it has a CO2
bus). The test checks their names against the grammar too.

**CO2.** PyPSA counts CO2 at a CO2 bus in t and t/h, where everything else is MW and MWh. BMI gives one units string
per variable, so CO2 has its own variables, in kg, kg s-1 and currency kg-1, holding values only at CO2 buses and
NaN elsewhere; the power and energy variables are NaN at CO2 buses. A CO2 bus is one whose carrier is `co2` or
starts with `co2 ` (`co2 stored`, `co2 sequestered`, as PyPSA-USA and PyPSA-Eur name them), in any case. The
carbon-dioxide variables are returned only where the network has a CO2 bus (and the store ones only where it has
stores). The load, unserved load, generator and link-rating ones are returned only where the network has a load, a
generator or a link's `bus0` at a CO2 bus, so emissions that reach a CO2 bus without a link (PyPSA-Eur's process
and oil emissions) show in kg s-1 too.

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
