# Assumptions

## Study area and ambulance-route selection

The study area is the merged Whitefield SUMO network at
`backend/network/whitefield/whitefield_v3.net.xml`. The original v2 network
is retained unchanged. Route times use free-flow edge speeds only; they are
not observed ambulance trip times and include neither signal delay nor
traffic congestion.

The route search is reproducible with:

```sh
source .venv/bin/activate
export SUMO_HOME=/usr/share/sumo
export PYTHONPATH="$SUMO_HOME/tools:$PYTHONPATH"
python backend/src/search_ambulance_routes.py
```

Candidate destinations are the nine requested OSM hospital objects:
Manipal Hospitals Whitefield, Aster Whitefield Hospital, Aster Women and
Children Hospital, Cloud Nine Hospital, Vydehi Institute, Sri Sathya Sai
Institute, Brookefield Hospital, Amrik Hospital, and Svastha Hospital.
Hospital ways use the average of their OSM node coordinates; the Vydehi
relation uses the average of its member-way node coordinates. Each hospital
point is snapped to the nearest non-internal edge that allows the SUMO
`emergency` vehicle class.

Origins are midpoints of emergency-allowed edges with highway type
`motorway`, `trunk`, `primary`, `secondary`, `tertiary`, `unclassified`,
`residential`, or `living_street`. Each origin is at least 150 m from agent
junction coordinates in `agents.json`. For every reachable origin/hospital
pair whose snapped-point straight-line separation is 2.5-7 km, the search
computes a fastest free-flow path using edge length divided by edge speed.
Routes are ranked by distinct controlled agents descending, then free-flow
travel time ascending. Signal TLS IDs are mapped through `agents.json`; each
agent is counted once, in first-encounter order. Passive and excluded TLS
are ignored. The printed top-ten alternatives have origin points at least
500 m apart.

On v3, the search found 9 snapped hospitals, 9,565 eligible origin edges,
and 41,634 reachable pairs in the distance range. The highest route count
remains **four distinct agents**. The selected routes are:

| ID | Hospital | Origin edge (lat, lon) | Length | Free-flow time | Ordered agents |
| --- | --- | --- | ---: | ---: | --- |
| route_1 | Svastha Hospital | `83711460#7` (12.9918740, 77.7140417) | 5.062 km | 405.8 s | A04, A05, A07, A08 |
| route_2 | Amrik Hospital | `1286770492#1` (12.9601836, 77.7470780) | 2.387 km | 204.2 s | A03, A08, A07 |
| route_3 | Cloud Nine Hospital | `1286770492#1` (12.9601836, 77.7470780) | 4.946 km | 410.1 s | A03, A08, A07 |

These are routes to three different hospitals; route_1 is the best
four-agent result, and routes 2 and 3 each cross three distinct agents. Route
length is adjusted for the origin midpoint and destination snap position.
The full route edge sequences and destination coordinates are in
`backend/network/whitefield/ambulance_routes.json`.

## Urban speed assumptions and v3 network

The original v2 network had 127.724 lane-km of road lanes above 60 km/h
(rail excluded): 114.211 lane-km (89.42%) came from SUMO road-class/default
speeds, and 13.513 lane-km (10.58%) corresponded to explicit OSM `maxspeed`
tags. The latter were mapped as 60.012 km/h in v2, a conversion/rounding
artifact from an OSM 60 km/h value. The largest affected OSM highway classes
were tertiary (68.893 lane-km), primary (44.469 lane-km), and secondary
(13.970 lane-km). Across the whole network, 195.145 lane-km were above
60 km/h when rail is included; 67.421 lane-km of this was rail (40.116 rail,
27.305 subway), which was intentionally left unchanged. Examples included:

| Edge | OSM road name/type | v2 speed |
| --- | --- | ---: |
| `83711460#0` | Whitefield Road / primary | 27.78 m/s (100.01 km/h) |
| `1092317053` | Hoodi Main Road Flyover / secondary | 27.78 m/s (100.01 km/h) |
| `1510898754#18` | Hagadur Road / tertiary | 22.22 m/s (79.99 km/h) |
| `138982361#0` | 8th Road / secondary, OSM `maxspeed=60` | 16.67 m/s (60.01 km/h) |

`backend/src/patch_whitefield_speeds.py` creates v3 as a speed-only patch of
v2, preserving the existing geometry, junctions, connections, and signal
programs. It lowers each road lane to the minimum of its existing speed,
urban class cap, and a parseable explicit OSM `maxspeed`. The chosen nominal
urban caps are primary/primary-link 45 km/h (within the 50 km/h
arterial/primary/trunk maximum, and chosen to keep route averages near the
requested range), trunk/trunk-link 50 km/h, secondary/secondary-link 40 km/h,
and tertiary/tertiary-link/residential/unclassified 30 km/h. Living streets
are capped at 20 km/h. A motorway, or a segment clearly identified as a named
bridge flyover/expressway in OSM, is allowed up to 60 km/h; this is a cap, not
an imposed minimum. Lower existing speeds and lower numeric OSM limits remain
in effect. No network reconstruction or geometry change was made.

To reproduce the speed patch, agent regeneration, and route search:

```sh
source .venv/bin/activate
export SUMO_HOME=/usr/share/sumo
export PYTHONPATH="$SUMO_HOME/tools:$PYTHONPATH"
python backend/src/patch_whitefield_speeds.py --force
python backend/src/build_whitefield_agents.py
python backend/src/search_ambulance_routes.py
```

The command changed 10,307 lanes covering 543.136 lane-km. Identified
flyover/expressway lanes account for 0.907 lane-km of changes and are capped
at 60 km/h. The resulting main-road, length-weighted lane-speed histogram is:

| Speed | Lane-km | Share |
| ---: | ---: | ---: |
| 10 km/h | 4.011 | 0.72% |
| 15 km/h | 0.349 | 0.06% |
| 20 km/h | 5.832 | 1.05% |
| 30 km/h | 481.243 | 86.49% |
| 40 km/h | 19.263 | 3.46% |
| 45 km/h | 44.841 | 8.06% |
| 60 km/h | 0.907 | 0.16% |

The histogram covers 10,556 main-road lanes and 556.446 lane-km. The
length-weighted mode is 30 km/h. No main-road lane remains above 60 km/h.
Rail lane speeds are not part of this road histogram or patch.

After speed changes, the regenerated agent data still has eight controlled
agents (A01-A08), one passive TLS, and 17 excluded TLS. Agent IDs and TLS
memberships are unchanged. Neighbour records and paths are unchanged; the
neighbour degrees remain A01=2, A02=0, A03=3, A04=3, A05=3, A06=6, A07=4,
A08=3. A02 still reports A04 as its nearest agent outside the 3,000 m
neighbour threshold.

Route free-flow speeds on v3 (distance divided by the recomputed free-flow
time) are:

| Route | Length | Free-flow time | Average speed |
| --- | ---: | ---: | ---: |
| route_1 | 5.062 km | 405.83 s | 44.91 km/h |
| route_2 | 2.387 km | 204.21 s | 42.09 km/h |
| route_3 | 4.946 km | 410.10 s | 43.42 km/h |

Both `build_whitefield_agents.py`, `inspect_network.py`, `find_route.py`, and
`search_ambulance_routes.py` default to v3. `ambulance_route.json` and the v2
network are retained as the earlier data; the current fastest-route results
are in `ambulance_routes.json`.

## Simulation core, demand and fixed-time baseline

The simulation runner is `backend/src/runner.py`; it loads
`whitefield_v3.net.xml`, route 1 by default, and uses the existing static SUMO
signal programs for `--controller fixed`. It never calls a TraCI signal phase
setter. `backend/src/config.py` defines a 300 s warm-up, 1,800 s of demand,
3,300 s of drain (5,400 s total), a 1 s step, and a 300 s
`--time-to-teleport` limit. The setting is written to each run's
`events.jsonl` and `summary.json`. The ambulance departs at 900 s by default
(300 s warm-up plus a configurable 600 s base delay) plus a seeded uniform
offset in [0, 120] s. For seed 1 the offset is 74.974503 s: planned departure
974.974503 s, actual SUMO insertion 975.000 s, with 0.025 s pending-insertion
delay (tripinfo rounds its `departDelay` to 0.03 s). The CLI accepts
`--ambulance-departure` to override the seeded default for timing sweeps;
route ID is configurable.
The ambulance uses SUMO vClass `emergency`, `speedFactor=1`, `speedDev=0`,
and `maxSpeed=16.67 m/s`. The runner does not set `speedMode`, change its
speed, or grant signal priority: SUMO's default signal-obeying behavior is
retained. Junction-entry events record the signal state in the run log.

The fixed program inventory below was extracted from the `tlLogic` elements
in the v3 network and grouped by agent ownership in `agents.json`. Durations
are seconds in phase order. Each listed program is `programID=0`,
`type=static`, with a 90 s cycle and offset 0 s. The state strings in the net
file distinguish green, yellow and red; a phase duration is not assumed to be
green time for every movement.

| Agent | TLS ID | Type | Cycle (s) | Phase durations (s, in order) |
| --- | --- | --- | ---: | --- |
| A01 | `1259491784` | static | 90 | 79, 6, 5 |
| A01 | `6906325826` | static | 90 | 80, 5, 5 |
| A01 | `6906325836` | static | 90 | 80, 5, 5 |
| A01 | `9932318844` | static | 90 | 79, 6, 5 |
| A01 | `9951192662` | static | 90 | 79, 6, 5 |
| A01 | `9951192663` | static | 90 | 79, 6, 5 |
| A01 | `9951192668` | static | 90 | 80, 5, 5 |
| A02 | `12961531816` | static | 90 | 80, 5, 5 |
| A03 | `251105283` | static | 90 | 79, 6, 5 |
| A03 | `3314362622` | static | 90 | 79, 6, 5 |
| A03 | `cluster_13655652424_13655652433` | static | 90 | 80, 5, 5 |
| A04 | `cluster_10271628739_10678693502_10774850543_11421623809_#3more` | static | 90 | 24, 6, 24, 6, 24, 6 |
| A05 | `cluster_10581118163_11665667049_11983604804_11983604806_#10more` | static | 90 | 18, 6, 6, 6, 2, 20, 6, 20, 6 |
| A06 | `joinedS_10695052518_10731023449_1523569756_1585678352_#1more` | static | 90 | 9, 6, 9, 6, 9, 6, 9, 6, 9, 6, 9, 6 |
| A07 | `joinedS_1104241030_1104243944_1368829017_251105190_#1more` | static | 90 | 6, 6, 7, 6, 7, 6, 7, 6, 7, 6, 7, 6, 7, 6 |
| A08 | `joinedS_11150090936_11150090939_cluster_1104250513_12961529553` | static | 90 | 39, 6, 39, 6 |

The inventory contains all 16 controlled TLS programs; all are static and no
actuated program was found. No signal program was converted or changed. These
are the network's generated programs, not a coordinated timing plan.
In particular, A05 has a 2 s all-red phase and short multi-movement phases;
A06 splits green movements into 9 s intervals; A07 has 6-7 s movement
intervals with 6 s transitions. A01/A03 use simple 79-80 s green, 5-6 s
yellow and 5 s all-red plans. Although cycle length and offset are identical,
green splits and movement sequences differ, so equal offsets do not establish
progression between junctions. No signal program was changed. A follow-up
fixed-time plan should first audit each movement and pedestrian clearance,
then use measured approach demand to choose minimum greens and splits, preserve
the network's required yellow/all-red intergreens, and coordinate offsets
along the major corridors. It should replace these programs only after
approval and safety review.

The demand generator writes seeded route files under
`backend/network/whitefield/demand/`. Each vehicle class gets 24 routable
origin-destination paths sampled across the network's 5-by-5 spatial grid
(96 class-specific OD paths total), rather than using only the ambulance
corridor. Each path is emergency-independent and restricted to edges allowed
for its own SUMO class. Vehicle departures are seeded exponential arrivals
between 300 s and 2,100 s; the files are sorted by departure time. Cars use
`passenger`, two-wheelers use `motorcycle`, buses use `bus`, and auto-rickshaws
are represented as small `taxi`-class vehicles (length 2.8 m). All types have
zero speed deviation and speed factor 1 for repeatability.

The rates below are network-wide vehicles per hour, apportioned evenly over
each class's 24 OD paths. The OD paths are identical across scenarios for a
given seed and vehicle class. These rates are explicit modeling levels, not
observed Whitefield detector counts; no calibrated turning-count dataset is
present in the network inputs.

To ensure scenarios affect the ambulance corridor, each scenario also adds
a dedicated flow on route 1's exact edge sequence. This adds 10% of each
class's network-wide rate: offpeak 60/40/5/15, peak 100/60/10/20, and
congested 130/70/10/30 vehicles/hour (cars/motorcycles/buses/auto-rickshaws).
These corridor flows are included whether or not an ambulance is enabled.
They are a controlled modeling assumption, not measured traffic counts. The
route pools therefore contain 100 paths: 24 for each of four classes plus
one dedicated corridor path per class. Offpeak is the lowest load, peak is
1.58 times offpeak's base rate, and congested is 1.26 times peak's base rate.

| Scenario | Base rates: car / motorcycle / bus / auto | Corridor rates: car / motorcycle / bus / auto | Effective total |
| --- | --- | --- | ---: |
| offpeak | 600 / 400 / 50 / 150 | 60 / 40 / 5 / 15 | 1,320 veh/h |
| peak | 1,000 / 600 / 100 / 200 | 100 / 60 / 10 / 20 | 2,090 veh/h |
| congested | 1,300 / 700 / 100 / 300 | 130 / 70 / 10 / 30 | 2,640 veh/h |

Each run writes `tripinfo.xml`, `events.jsonl`, `sumo.log`, and a compact
machine-readable `summary.json` in `results/simulations/<run-id>/`. Large raw
XML, log, and JSONL outputs are ignored by Git; the summaries are retained.
Completed vehicles alone contribute to mean time loss; inserted, completed,
unfinished, not-inserted and teleported vehicles are reported separately,
including the teleport percentage of inserted vehicles. `--record-replay`
also writes FCD and five-second agent/ambulance snapshots. For example:

```sh
source .venv/bin/activate
export SUMO_HOME=/usr/share/sumo
export PYTHONPATH="$SUMO_HOME/tools:$PYTHONPATH"
python -m backend.src.runner --scenario peak --seed 1 --controller fixed
python -m backend.src.runner --scenario offpeak --seed 1 \
  --controller signals_off --no-ambulance
```

## Experiment matrix and evaluation analysis

`backend/experiments/config.yaml` defines the scenario list, tuning seeds
1-5, evaluation seeds 6-15, and ambulance routes 1-3. Only the fixed-time
controller is enabled: adaptive and full controllers remain disabled until
their implementations exist. Every experiment run includes an ambulance;
civilian metrics exclude it. The ambulance keeps SUMO's default signal
behavior.

Run the evaluation matrix and produce the report with:

```sh
python -m pip install -r backend/experiments/requirements.txt
python -m backend.experiments.run_matrix --seed-set evaluation
python analysis/analyze.py
```

The runner uses at most `max(1, CPU count - 2)` worker processes, assigns a
distinct local TraCI port to each worker, and records successful and failed
runs in `results/runs.csv` and one-row-per-run `results/runs.jsonl`.
Successful runs already in the CSV are skipped on resume; failed runs are
retried. Progress is appended to `results/run_matrix.log`.

Per-run queue lengths sum halting vehicles on each agent's incoming
approaches, sampled at 10-second simulation-time intervals. The analysis
reports means, sample standard deviations, and two-sided 95% Student t
intervals; paired effects match scenario, seed, and route against the fixed
baseline. Only successful runs with evaluation seeds are included in
`results/summary.json` and `results/summary.md`.

For a small offpeak fixed-controller smoke batch:

```sh
python -m backend.experiments.run_matrix \
  --scenarios offpeak --seeds 6 7 --controllers fixed --routes 1
python analysis/analyze.py
```

### Seed 1 fixed-time run results

These are the six full-duration headless SUMO 1.25.0 runs with
`--controller fixed`, route 1, and seed 1. Mean time loss is over completed
tripinfo records. Stops count ambulance transitions from moving to stopped;
the junction-entry/red-entry fields come from the event log.

| Scenario | Ambulance | Inserted | Completed | Unfinished | Teleports (% inserted) | Mean time loss (s) | Ambulance travel time (s) | Stops | Agent entries / red |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| offpeak | no | 648 | 648 | 0 | 0 (0.000%) | 144.136 | — | — | — |
| offpeak | yes | 649 | 649 | 0 | 0 (0.000%) | 144.127 | 624 | 2 | 4 / 0 |
| peak | no | 1,007 | 1,007 | 0 | 0 (0.000%) | 218.651 | — | — | — |
| peak | yes | 1,008 | 1,008 | 0 | 0 (0.000%) | 218.764 | 714 | 3 | 4 / 0 |
| congested | no | 1,285 | 1,262 | 23 | 9 (0.700%) | 386.177 | — | — | — |
| congested | yes | 1,286 | 1,263 | 23 | 9 (0.700%) | 388.404 | 721 | 3 | 4 / 0 |

All planned vehicles were inserted. Offpeak completed every vehicle without
teleports. Peak mean time loss is 51.7% above offpeak; congested is 76.6%
above peak. The congested rate remains under the 2% teleport threshold in both
variants. Route 1 entries are deduplicated by controlled agent, in order
A04, A05, A07, A08; no entry was recorded on red. Ambulance travel time is
measured from actual SUMO insertion to tripinfo arrival, excluding pending
insertion delay.

The generated demand XMLs and run summaries are seed-specific. The
determinism test reruns the same scenario and seed and compares the returned
metrics; the ambulance safety test reads logged junction-entry events and
asserts that none has a red signal state.

### Ambulance departure and junction-timeline diagnosis

The default departure is 900 s plus a seeded uniform offset in [0, 120] s.
For seed 1 it is planned at 974.974503 s, inserted at 975.000 s, with 0.025 s
pending-insertion delay (tripinfo rounds this to 0.03 s). The six-run table
reports travel from actual insertion: 624 s offpeak, 714 s peak, and 721 s
congested. The corridor-specific demand therefore changes the ambulance
experience; this is no longer the identical 699 s result from the earlier
model run before dedicated corridor flows were added.

The five requested departure overrides (seconds after simulation start) were
also run in offpeak and peak with seed 1. Each duration is measured from
actual insertion to arrival. These values vary with both the departure's
position in the fixed signal cycles and scenario traffic:

| Planned / actual departure (s) | Offpeak trip (s) | Peak trip (s) | Stops offpeak / peak | Agent entries / red |
| ---: | ---: | ---: | ---: | ---: |
| 700 | 634 | 629 | 3 / 3 | 4 / 0 |
| 900 | 699 | 705 | 3 / 3 | 4 / 0 |
| 1,100 | 679 | 693 | 3 / 3 | 4 / 0 |
| 1,300 | 668 | 769 | 3 / 6 | 4 / 0 |
| 1,500 | 649 | 735 | 3 / 5 | 4 / 0 |

The travel-time ranges are 634-699 s offpeak and 629-769 s peak. The route
is unchanged and all ten runs recorded four distinct agent entries, with no
red entry. At the forced 900 s offpeak departure, actual insertion was 900 s
and arrival was 1,599 s (699 s travel). Its observed timeline was:

| Agent | Approach arrival (s) | Signal on approach | Stop-line arrival (s/state) | Stopped on approach (s) | Junction entry (s/state) |
| --- | ---: | --- | --- | ---: | --- |
| A04 | 914 | G | not observed before entry | 0 | 917 / G |
| A05 | 1,000 | G | 1,016 / r | 63 | 1,081 / G |
| A07 | 1,416 | r | 1,425 / r | 66 | 1,492 / G |
| A08 | 1,559 | G | not observed before entry | 0 | 1,561 / G |

The measured stopped time on these incoming approaches is 129 s; tripinfo
reports 181 s total waiting for the ambulance, so 52 s of stopped time was
elsewhere. The A08 approach was observed on the preceding incoming lane; its
controlled internal-lane transition was logged at 1,561 s. The sensor logs
the first entry per agent, avoiding duplicate observations when a merged TLS
has multiple controlled links.

### Offpeak trip-loss and signal-plan comparison

For the seed-1 offpeak run without the ambulance, mean trip length was
7,000.912 m and mean duration 839.863 s (648 completed trips). `timeLoss -
waitingTime` is a derived residual, not a direct measurement of slow-speed
cause: SUMO tripinfo does not identify which stopped seconds were signal
delays. Departure delay is separately reported and is outside trip duration.

| Vehicle type | Trips | Mean length (m) | Mean duration (s) | Fixed timeLoss (s) | Fixed waitingTime (s) | Fixed residual (s) | Signals-off timeLoss / wait (s) | Fixed departDelay (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| auto | 82 | 7,460.843 | 935.951 | 179.409 | 107.183 | 72.226 | 66.370 / 3.622 | 0.506 |
| bus | 22 | 7,128.015 | 902.682 | 182.030 | 101.318 | 80.712 | 78.154 / 7.409 | 0.665 |
| car | 329 | 7,197.363 | 846.960 | 130.663 | 67.271 | 63.392 | 58.267 / 2.918 | 0.484 |
| motorcycle | 215 | 6,511.875 | 785.926 | 147.424 | 92.102 | 55.322 | 49.873 / 3.247 | 0.560 |

Weighted means from the completed trips are 144.136 s time loss and about
81.716 s waiting in the fixed run, with about 62.420 s residual and 0.518 s
departure delay. With the same seed, route file and demand, `--tls.all-off`
(no ambulance) yielded 57.182 s mean time loss, 3.269 s waiting, 7,000.719 m
mean length, and 752.789 s mean duration. Thus time loss fell 86.954 s
(60.33%) and waiting fell about 78.447 s. The fixed-versus-signals-off
time-loss differences by type were auto 113.039 s, bus 103.876 s, car
72.396 s, and motorcycle 97.551 s. This comparison estimates the network-wide
effect of the signal plans, including changed traffic interactions; it is not
an exact causal partition of each trip's delay. Mean lengths were nearly
identical. Departure delays were about half a second on average and do not
explain the much larger time loss.
