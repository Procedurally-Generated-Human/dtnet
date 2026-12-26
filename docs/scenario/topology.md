---
description: "The topologies dtnet can emulate, the capacity, delay and queue of links, and routing, addressing and start-up."
---

# Topology and links

dtnet builds the network from a published router-level graph: every node becomes a Linux router running OSPF, and every link a rate-limited connection with a capacity, a delay and a queue. The scenario sets the graph, the capacity and delay of the links, and the queue disciplines.

```yaml
topology: gabriel/15/0        # 15 routers, 25 links

links:
  capacity_mbps: {range: [10, 20]}   # every link gets a random capacity in this range
  delay_ms: 2                        # every link gets 2 ms of delay

hosts:
  server_link_mbps: 100       # capacity of each server's own link

routers:
  aqm: {default: pfifo, "3:13": codel, "13:3": codel}
  ospf_priority: true
```

Servers and clients attach to routers, each on a separate link: see [Hosts](hosts.md).

## Choose a topology

`topology` takes the key of a topology on [TopoHub](https://www.topohub.org), a repository of reference topologies for networking research. The version in dtnet's image (1.5.1) has 707 topologies in five collections:

| Collection | Topologies | What they are |
|---|---|---|
| Gabriel graphs | 360 | Synthetic networks with realistic geography, 5 to 500 routers, ten of each size. Key: `gabriel/<routers>/<0 to 9>`. |
| Internet Topology Zoo | 203 | Real research and commercial networks, such as Abilene and AARNet. |
| CAIDA | 98 | Router-level maps of real autonomous systems. |
| SNDlib | 26 | Reference networks from network design research, such as `sndlib/polska`. |
| Backbone | 20 | Synthetic continental and world backbones. |

## Link capacity and delay

`links` sets the capacity and the one-way delay of every link, router to router and host to router. A link has the same values in both directions.

```yaml
links:
  capacity_mbps: {range: [10, 20]}   # Mbit/s, 1 to 1000
  delay_ms:      {range: [1, 5]}     # ms, 0 to 500, in steps of 0.1
```

These are the defaults. Each key takes a value in one of three forms:

| Value | Each link gets |
|---|---|
| `capacity_mbps: 50` | 50 Mbit/s. |
| `capacity_mbps: [10, 100]` | 10 or 100 Mbit/s, chosen at random per link. |
| `capacity_mbps: {range: [10, 20]}` | A random capacity from 10 to 20 Mbit/s. |

A range between two whole numbers gives whole numbers. Otherwise, as in `{range: [2.5, 8]}`, a capacity has two decimals and a delay one.

Server links are the exception: `hosts.server_link_mbps` sets their capacity, 100 Mbit/s by default (see [Hosts](hosts.md#server-links)). The values derive from the run's seed and are listed in `setup/topology.txt` in the run folder.

Two other settings do not follow the capacity. The queue holds [`routers.queue_packets`](#queue-size) packets whatever the link's speed, and RED's thresholds are in bytes. A [congestion fault](faults.md#congestion) needs a client whose own link is faster than the link it floods, so with one capacity for every link no link qualifies.

### Tested values

These values were each tested in a 40 s run on 15 routers with 17 hosts. Larger networks at high capacities are untested.

| On every link | Result |
|---|---|
| 5, 20, 50, 100, 200, 500 or 1000 Mbit/s | A full link sent 1.000 times its capacity at the median, and 0.99 to 1.01 in any one second. The logs kept their usual period. |
| 0, 20 or 100 ms | Where a connection met an empty queue, its smallest round-trip time was within 0.05 ms of twice the delays on its route. |
| 1000 ms | The network started, but no download finished within the run. The limit is now 500 ms. |

## Capacity and queue in the kernel

Each end of a link shapes what it sends with `tc`. An HTB class sets the
capacity, and a netem qdisc under it adds the delay and holds the queue, at
most 1000 packets ([`routers.queue_packets`](#queue-size)). The queue
discipline, CoDel or RED, sits under netem. A second HTB class carries OSPF
([below](#routing)).

The columns of `clean/interfaces/<interface>.csv` are the counters of the data
class, so `backlog_packets` counts netem and CoDel or RED together.
`dropped_packets` comes from netem and includes the packets CoDel or RED drop.

## Queue discipline of router interfaces

`routers.aqm` covers every router interface, towards a neighbouring router or towards a host. Host interfaces have HTB and netem only.

| Value | Each router interface gets |
|---|---|
| `aqm: codel` | CoDel. |
| `aqm: [pfifo, codel]` | One of the two, chosen at random per interface. |
| `aqm: random` (the default) | `pfifo`, `red` or `codel`, chosen at random per interface. |
| `aqm: {default: pfifo, "3:13": codel}` | The discipline mapped to it. |

A map key is `router:neighbor`: `"3:13"` is router 3's interface towards router 13, the queue for packets going from 3 to 13. `"13:3"` is the other direction. `"3:h_3_1"` is router 3's interface towards host `h_3_1`, which must be a host the file [pins](hosts.md). Interfaces the map leaves out take `default`, or a random discipline when there is no `default`.

!!! note "Quote the interface keys"
    YAML reads a bare `3:13` as the base-60 number 193, and the file is rejected.

`pfifo` adds no qdisc: the netem queue tail-drops at its limit. `red` (with `adaptive`) and `codel` are added under netem. `routers.aqm_params` changes their parameters for every interface that runs the discipline. The defaults are in [`scenarios/default.yaml`](overview.md#defaults).

```yaml
routers:
  aqm: codel
  aqm_params:
    codel: {target_ms: 10, interval_ms: 200}
```

## Queue size

```yaml
routers:
  queue_packets: 200
```

`routers.queue_packets` is how many packets the data queue of a router interface holds, 1000 by default. It is the limit of the netem qdisc and counts the packets in CoDel or RED under it. A packet that arrives at a full queue is dropped. Host interfaces keep 1000.

A full queue of 1000 packets of 1500 bytes is 1.2 s of delay at 10 Mbit/s and 0.6 s at 20 Mbit/s. With 200 packets it is 240 ms and 120 ms.

The limits in `routers.aqm_params` do not follow `queue_packets`. RED's default thresholds start at 450,000 bytes, 300 packets, so RED never acts on a queue of 200. Scale them with the queue:

```yaml
routers:
  queue_packets: 200
  aqm_params:
    red: {limit: 300000, min: 90000, max: 270000, burst: 100}
```

## Routing

Every router runs the OSPF daemon of FRR, all in area 0. No link has a cost set, so routes are shortest paths in hops. Where next hops tie, a router picks one by hashing the packet's addresses, so the two directions of a flow can use different links. When a fault takes a link or a router down, OSPF reconverges.

OSPF runs with 200 ms hellos and a 1 s dead interval. Behind a full data queue, hellos are delayed or dropped and the adjacency is lost, so a congested link is withdrawn from the routing and re-added every few seconds. `routers.ospf_priority: true` (the default) prevents that: on every router-to-router interface, OSPF packets get a separate HTB class with 512 kbit/s guaranteed and a 100-packet queue. It is unrelated to the OSPF router priority. Set it to `false` to keep OSPF in the data queue.

At start-up dtnet waits for OSPF, and starts traffic only when every client answers a ping from its server.

## Addresses and interface names

The network uses 10.0.0.0/8 with a /24 per link. On a host link the router has `.1` and the host `.2`. Interfaces are named `<node>-eth<n>`. `setup/interfaces.txt` in the run folder gives each interface's address (`3-eth3: 10.0.13.2`) and the interface it faces (`3-eth3<->13-eth1`).

The run folder records everything on this page, in `setup/topology.txt`, `setup/interfaces.txt`, `setup/queue_disciplines.csv`, and `scenario_resolved.yaml` with every random value resolved. [The run folder](../data/run-folder.md#the-network) shows them.
