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
