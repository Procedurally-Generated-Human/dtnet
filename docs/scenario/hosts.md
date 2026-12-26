---
description: "Set the servers and clients of a run: how many of each type, which routers they attach to, and which server each client uses."
---

# Hosts

Hosts are the servers and clients of the network. Each one is attached to a
router by its own link. This page shows how to set how many hosts of each
type a run has, where they go in the network, and which server each client
talks to. What the hosts run is on the [Traffic](traffic.md) page.

## Servers and clients

There are four types of client and three types of server:

| Client | What it does | Its server |
|---|---|---|
| `iperf` | Bulk downloads | `iperf` |
| `vod` | Watches video on demand | `video` |
| `lll` | Watches low-latency live video | `video` |
| `gaming` | Receives real-time video that mimics cloud gaming | `gaming` |

Say we want one bulk server, two video servers and one gaming server, with
mostly bulk clients:

```yaml
hosts:
  servers: {iperf: 1, video: 2, gaming: 1}
  clients:
    iperf:  20
    vod:    5
    lll:    5
    gaming: 3
```

The four servers go on four different routers. Each client goes on a random
router, so one router can have several clients and another none. Each client
then gets a random server of its type. A run can have at most 500 hosts.

!!! note "Leaving a type out does not turn it off"
    A client type you leave out keeps its default. With only `iperf: 20`, the
    run still has clients of the other three types. To turn a type off, set
    it to `0`.

## Host names

A host is named after its router. For example, `h_14_2` is the second host on router 14.
Servers and clients share the numbering, so the name tells you where a host
is, not what it does. Above, router 14 has the video server `h_14_1` and two
bulk clients, `h_14_2` and `h_14_3`.

The files of a host in the run folder carry its name: `clean/interfaces/<host>-eth0.csv`
is its link, and `clean/transport/<host>.csv` its TCP connections.

## Fixed, random or placed by hand

A host count can be a number, a range, a list of routers, or a share of a
total. Here is each form:

```yaml
topology: gabriel/40/1
hosts:
  servers:
    iperf:  {range: [1, 3]}     # 1, 2 or 3 servers, chosen per run
    video:  [12, 30]            # one on router 12, one on router 30
    gaming: [h_12_2]            # this exact host: the second one on router 12
  clients:
    total:  60
    iperf:  {weight: [8, 12]}   # a share of what is left of the 60
    vod:    {range: [3, 8]}
    lll:    [3, 3, 7]           # two on router 3, one on router 7
    gaming: 0
```

| Form | Example | Gives |
|---|---|---|
| Number | `20` | 20 hosts on random routers. |
| Range | `{range: [3, 8]}` | A random number from 3 to 8, new for each run. |
| List | `[3, 3, 7]` or `[h_3_2]` | One host on each router listed, or that exact host. |
| Weight | `{weight: [8, 12]}` | Clients only: a share of `clients.total`. |

With `seed: 1`, `--check` prints:

```text
Hosts      : 64 on 25 routers
  iperf_servers   h_25_1
  video_servers   h_12_1 h_30_1
  gaming_servers  h_12_2
  iperf_clients   h_28_1 h_21_1 h_25_2 h_37_1 ...
  vod_clients     h_37_6 h_25_5 h_17_6 h_37_7
  lll_clients     h_3_1 h_3_2 h_7_1
  gaming_clients  -
```

This run got one bulk server and four vod clients. The 60 clients, less
3 lll and 4 vod, leave 53 for bulk downloads.

**A list places hosts by hand.** Their names stay the same in every run: the
video servers are always `h_12_1` and `h_30_1`. Only these hosts can be named
elsewhere in the file, for example to give one of them its own congestion
control. A listed router must exist in every topology the file can pick, so
use one fixed `topology` when you place hosts by hand.

**Weights split what is left.** `clients.total` counts the clients of all
types. Types given as a number, range or list take theirs first, and the
weighted types share the rest, at least one client each.

## Which server a client uses

By default each client uses a random server of its type. `server_of` chooses
it instead:

```yaml
topology: gabriel/40/1
hosts:
  servers:
    video: [12, 30]             # h_12_1 and h_30_1
  clients:
    vod: [3, 3]                 # h_3_1 and h_3_2
  server_of:
    h_3_1: h_12_1               # this client
    lll: h_30_1                 # every lll client
    default: random             # everyone else
```

A key is one client, a client type or `default`. A value is a server, a list
of servers to pick from, or `random`. A client's own entry wins over its
type's, and its type's over `default`. With `seed: 1`, `--check` prints:

```text
  h_12_1 serves 1 vod, 0 lll
  h_30_1 serves 1 vod, 8 lll
```

`h_3_1` uses `h_12_1` as set, all eight lll clients use `h_30_1`, and
`h_3_2` drew `h_30_1` at random.

## Where hosts go

```yaml
hosts:
  placement: {servers: edge, clients: edge, servers_on_dead_ends: true}   # the default
```

`placement` decides which routers are likely to get a host:

- `edge` favours routers at the rim of the network, the ones few paths cross.
  About 70 % of the hosts land on the third of routers least in the way. With
  as many clients as routers, about half the routers get none. This is the
  default.
- `core` does the opposite and favours the busiest routers.
- `uniform` treats all routers alike.

One value, as in `placement: uniform`, applies to servers and clients. The
[recorded 50-router run](../viewer/app/index.html#six-faults) shows the
default.

A dead-end router has only one link to the rest of the network, so all the
traffic of a server there squeezes through that link. In one run with the
bulk server on a dead end, its connections had a median round-trip time of
1.8 s, against 339 ms with the server moved to a better-connected router. To
keep servers off dead ends, set `servers_on_dead_ends: false`.

## Server links

Each server has a 100 Mbit/s link by default, while every other link has 10
to 20 Mbit/s unless [`links`](topology.md#link-capacity-and-delay) says
otherwise. Servers send the data in every application, so on an ordinary
link a server would be the bottleneck for all its clients. Set the capacity
with `server_link_mbps`, from 1 to 1000, or `same` to give server links a
capacity from `links.capacity_mbps` like the others.
