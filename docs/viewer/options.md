---
description: "Everything the run viewer shows and does: the map, the timeline, faults, the charts of any element, the lists and comparison."
---

# Viewer options

This page explains everything the viewer shows and every control it has:
the map and the timeline, how faults appear, the charts you get by selecting
something, and how to compare several elements.

[![The run viewer with a 50-router run, the legend and the Faults tab open](../assets/viewer-map-annotated.png)](app/index.html#six-faults)

*A 50-router run, 24 seconds in, with several faults at once.*

[:lucide-play: Open this run](app/index.html#six-faults){ .md-button .md-button--primary .dt-big }

## The map

Routers are dark circles, servers are purple racks, and each client has the
icon and colour of its application. **Legend** shows them all.

Each link is drawn as two arrows, one for each direction. An arrow's width is
how busy that direction is, and its colour how full its queue is, from grey
when empty through amber to red when full.

Hover over anything to see its name and its main value at that moment.

| Control | What it does |
|---|---|
| **View** | `Network` is the map. `Tripartite` draws the [graph snapshot](../data/snapshots.md) instead, with its application, transport and interface nodes. |
| **Layout** | `By connections` arranges the network by its links. `By coordinates` uses the positions that come with the topology. |
| **Links** | One line per link, or one per direction. |
| **One-way host links** | Shows only the busier direction of each host's link. |
| Scroll, drag, double-click | Zoom, move, reset. Drag a node to move it, and **Reset layout** puts it back. |

## The timeline

The strip at the bottom shows how much traffic the whole network carried over
the run. The map shows the moment under the marker.

| To | Mouse | Keyboard |
|---|---|---|
| Play or pause | the play button | Space |
| Move | click or drag on the strip | Left and Right, Shift for ten steps |
| Change speed | the speed selector | |

## Faults

A fault is a red band on the timeline and on every chart, from the moment it
started to the moment it ended. Click a band to select the fault.
While a fault is active, the map marks it on its link or router, such as
`down` or `+169 ms`. The box at the top left of the map lists the faults active at that moment.

## Charts

Click anything on the map or in the lists, and the **Metrics** panel on the
left charts it over the whole run, with a line at the current moment. Escape
clears the selection.

| Select | The panel shows |
|---|---|
| Nothing | The whole run, with its topology, its size and how busy all router links were together. |
| A client | Its server, its application (for video: quality, buffer, stalls), its TCP connection, and the route of its data, hop by hop. |
| A server | Its clients and its link. |
| A router | Its hosts, the traffic, queue and drops of all its links together, and each link's rate. |
| A link direction | Its rate against its capacity, its delay, its queue and drops, and the clients whose data crosses it. |
| A fault | When it happened, its parameters, the clients it hit and whether their route changed, and the charts of its link or router. |

Names in the panel are buttons: click one to select it.

### Example: who did a fault affect?

In the [50-router run](app/index.html#six-faults), open the **Faults** tab and
click **Delay 5 ↔ 29**.

[![A delay fault selected: its settings, the clients on the link and the link's charts](../assets/viewer-fault-annotated.png)](app/index.html#six-faults)

The panel shows what the fault did and the 19 clients whose data crossed the
link, each marked with whether its route changed. Click one to see its
round-trip time and its video or download before, during and after the fault,
and its path on the map.

[![A video client selected: its path highlighted on the map, its bitrate, buffer and stalls charted](../assets/viewer-client-annotated.png)](app/index.html#first-run)

*A video client of the first run, and the path its video takes.*

## The lists

The right side lists the **Hosts**, the **Routers** with their links, and the
**Faults**. Hosts can be sorted by name or value, routers by how busy they
were or how many packets they dropped. Clicking a fault also moves the
timeline to its start. Press `/` to search by name.

## Compare

Press **Compare**, or Shift-click a second element, to put up to five on the
same charts, each in its own colour. **Done** ends the comparison.

[![Two interfaces of one router compared: one falls to zero during a link flap while the other rises](../assets/viewer-compare-annotated.png)](app/index.html#first-run)

*The two links out of router 3 in the first run. While the link to router 13
is down, the link to router 7 carries its traffic.*

The first run and the six-fault run count fewer drops than they should for links with a
CoDel or RED queue.

## Recorded runs

The **Recorded runs** menu opens three runs that come with dtnet, the 15-router
[first run](../get-started/first-run.md), a 50-router run with six faults, and a
15-router run with a congested link (`scenarios/congested_link.yaml`).
They are in `emulator/viewer/runs/`. To add your own, put its `.json.gz` there
and add it to `index.json` in the same folder.

The menu needs the page to come from a web server, as on this site. For your
copy, run `python3 -m http.server` in `emulator/viewer` and open
`http://localhost:8000`.

## Time in the viewer

The viewer's clock starts at the first snapshot, about 5 s before the run
starts. A fault the scenario starts at 12.9 s is at 17.9 s on the timeline.
The viewer shows what the snapshots cover, which is at most 100 s of a run
([Graph snapshots](../data/snapshots.md#build-the-snapshots)).
