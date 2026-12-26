# Scenario files

A scenario file describes one experiment run end to end: topology, hosts
(servers and clients), TCP congestion control, router AQMs, application
settings, faults and logging rate. `run_exps.py` reads it, validates it, resolves every random
choice from the run seed and writes the result next to the logs.

```
./run.sh python3 run_exps.py scenarios/two_faults.yaml             # run it (runs: from the file)
./run.sh python3 run_exps.py scenarios/two_faults.yaml --runs 100  # 100 runs, seeds seed .. seed+99
./run.sh python3 run_exps.py a.yaml b.yaml --seed 1000             # several files back to back
./run.sh python3 run_exps.py scenarios/two_faults.yaml --check     # validate + show the plan, no Mininet
./run.sh python3 run_exps.py                                       # no file = scenarios/default.yaml behaviour
```

Files here:

| file | purpose |
|---|---|
| `default.yaml` | every key with its default value and a comment; start from this |
| `two_faults.yaml` | pinned topology, servers of each type pinned to routers, two clients on one router, two faults in sequence |
| `first_run.yaml` | 40 s on 15 routers, all four applications, a link flap and a router failure |
| `congested_link.yaml` | 60 s on 15 routers, one congested link on the route of a live video client |
| `fault_dataset.yaml` | 200 runs of 90 s, each on a new network with one fault |
| `bad_example.yaml` | deliberately broken; run it with `--check` to see the error report |

## Values: pinned or drawn

Most fields accept four forms:

```yaml
topology: gabriel/30/4                      # literal
topology: [gabriel/30/4, gabriel/40/1]      # choose one per run
start_s: {range: [30, 50]}                  # uniform draw
start_s: random                             # draw from fault_defaults
```

Anything you leave out takes the value in `default.yaml`.

## Hosts

Routers come from the topology. Hosts are yours to place: any number of
servers of each type, any number of clients of each type, and any number of
hosts on one router.

```yaml
hosts:
  servers: {iperf: 1, video: 2, gaming: 1}   # per type, on different routers
  clients:
    iperf:  20                    # 20 bulk-transfer clients
    vod:    5
    lll:    5
    gaming: 3
```

**Servers have a type.** An iperf server sends the bulk data, a video server
serves the vod and lll clients, a gaming server runs the gaming sessions. A
client only ever uses a server of its kind. The default is one of each. A
type you leave out keeps its default; `0` is allowed when that type has no
clients.

**Host names say where a host is:** `h_<router>_<k>` is the k-th host on that
router, so `h_12_1` and `h_12_2` both hang off router 12, each on its own
link. Servers and clients share the numbering of a router.

Every value has more than one form:

```yaml
hosts:
  servers:
    iperf:  {range: [1, 3]}       # a number drawn per run
    video:  [12, 30]              # one video server on router 12, one on router 30
    gaming: ["h_12_2"]            # by host name
  clients:
    total: 60                     # see below; default: routers
    iperf:  {weight: [8, 12]}     # a share of the total
    vod:    {range: [3, 8]}       # a number drawn per run
    lll:    [3, 3, 7]             # two on router 3, one on router 7
    gaming: 0                     # disables the type
  server_of: {h_3_1: h_12_1, lll: h_30_1, default: random}
```

- **Counts** (`20`, `{range: [...]}`): each client goes on a router picked at
  random, with replacement, so a router can get several clients or none.
  Servers given as a count go on different routers, whatever their type (every
  router gets one server before any gets two). Which routers are likely is
  set by `placement`, below.
- **Lists** pin hosts. An entry is a router (`3`: the host gets the lowest
  free number there) or a host name (`h_3_2`). Pinned hosts are named in a
  fixed order (iperf, video and gaming servers, then iperf, vod, lll and
  gaming clients), so their names do not depend on the seed.
- **Weights** share `clients.total` after the types given as counts or lists
  have taken theirs; each weighted type gets at least one client.
  `total: routers` (the default) means as many clients as the topology has
  routers, so the default scenario keeps one client per router on average at
  any topology size. `total` is not used when no type is weighted.
- **`server_of`** says which server each client uses. `random` picks, for
  each client, one of the servers of its kind from the run seed. A map pins
  some or all: its keys are a client (`h_3_1`), a client type (`vod`) or
  `default`; a value is a server, a list of servers to pick from, or `random`.
  A client's own entry wins over its type's, and a type's over the default. A
  client cannot be given a server of another type.

### Where hosts go

```yaml
hosts:
  placement: {servers: edge, clients: edge, servers_on_dead_ends: true}    # the default
  placement: uniform                               # one word: servers and clients alike
```

`placement` decides how likely each router is to get a host that is given as
a count. Pinned hosts sit where the file says.

- `uniform`: every router is as likely as any other.
- `edge`: mostly routers at the rim of the network. Routers are ranked from
  the most central to the least, and the chance of getting a host grows with
  the square of the rank: the most central third of the routers gets about
  4 % of the hosts, the middle third 26 % and the outer third 70 %. With as
  many clients as routers, about half the routers get no client at all.
- `core`: the same ranking the other way round.

A router is central when traffic between other routers passes through it:
the ranking is by the share of shortest paths between two other routers that
cross the router (betweenness centrality on hop counts, which is how OSPF
routes here; `scenario.Topology.centre_to_rim`). Dead ends carry none and
come last; among routers with the same share, the one farther from
everything else is the more outlying. The number of links alone ranks worse:
most routers of a gabriel topology have 3 or 4 links, and some 4-link routers
sit on the rim. `--check` prints the placement in use and how many routers
got how many clients.

**Servers on dead-end routers.** A dead-end router has a single link to the
rest of the network. A server placed there has to send everything through
that one link, which is a network that exists, so it is allowed; with `edge`
placement about 6 % of the servers land on one. In a run where the bulk
server did (gabriel/20/1, nine of its clients behind one 10 Mbit/s link),
the round trip of the bulk connections was 1.8 s at the median, connections
took up to 7 s to open and one transfer period passed without a connection
at all. The logs suffer a little in such a run: one of 69 bulk connections
was recorded while a stale one was open (see "Known limits"), and 8 % of the
path traces had gaps. With only that server moved to a router with five
links the round trip was 339 ms and every check on the run passed. To leave
these runs out:

```yaml
hosts:
  placement: {servers_on_dead_ends: false}
```

A server given as a count then goes on a dead-end router only when every
other router already has a server. Clients are not affected, and a pinned
server sits where the file says.

Where the servers sit decides where the congestion is, and no placement
keeps it away from gaming. In 15 runs (five topologies of 15 to 50 routers,
the same clients, servers placed `edge`, `uniform` and `core`), 5, 10 and 6
of the 20 gaming clients had a median delay above 100 ms; the rest stayed
between 5 and 94 ms. A gaming stream that crosses a link the bulk transfers
fill waits in that link's queue, whichever server it comes from. Bulk
throughput (56, 53 and 63 Mbit/s in total on average) and video quality did
not separate the three either, so the default follows the picture of a
network with its hosts at the rim.

### Shared servers

```yaml
hosts:
  servers: 3                      # or {range: [2, 5]}, [4, 12, 15], ["h_4_1"]
```

Written as one count or list, the servers have no type: each one runs the
bulk sender, the video web server and the gaming sender, and serves whichever
clients are assigned to it (`server_of: random` then means any server). They
are separate processes on different ports of one host, so they share that
host's link (`server_link_mbps`, 100 Mbit/s by default) and its router.

**What sharing a server costs.** Everything a server sends leaves through its
router, so its gaming and video streams wait in the same queues as its bulk
transfers, starting at the first hop. On gabriel/20/1 with three shared
servers and as many clients as routers placed uniformly, the three gaming
clients had a median end-to-end delay of 356 to 1051 ms and lost 7 to 32 % of
their packets; the same network with each traffic type on a server of its
own gave 16 to 26 ms and at most 0.1 %. Video went the other way (median
quality 3616 against 1140 kbit/s, since the video clients then all sit behind
one server's links), and so did bulk throughput (50 against 42 Mbit/s in
total). Every packet dropped on a router in the shared run was dropped on one
of the three servers' routers. How strong the effect is depends on the AQM
drawn there: the worst queue was a pfifo holding 814 ms of data. Two runs on
other topologies were milder (gaming 14 to 412 ms, at most 3 % loss). That is
why servers per type are the default.

Only pinned hosts can be named elsewhere in the file (`transport.cc`,
`routers.aqm`, the per-client video maps, `server_of`, a fault's
`surge_hosts`): a host placed at random gets its name at run time. Validation
says so when a name is not pinned.

`scenario_resolved.yaml` lists every host by name and every client's server,
so a re-run places everything exactly as before.

A run may have at most 500 hosts (`scenario.MAX_HOSTS`). Every host adds
three loggers that run ten times a second, so the logging cadence degrades
long before that; 250 hosts on 50 routers start without problems.

## Links

```yaml
links:
  capacity_mbps: {range: [10, 20]}   # Mbit/s, 1 to 1000: 50 | [10, 100] | {range: [low, high]}
  delay_ms:      {range: [1, 5]}     # one-way, ms, 0 to 500, in steps of 0.1
```

Every link, router to router and host to router, gets a value per link from
the run's seed: the number itself, one of a list, or a uniform draw from a
range (whole numbers when both ends are whole). The defaults draw exactly
what runs drew before the key existed, so an old seed gives the same links.
`hosts.server_link_mbps` overrides the capacity of server links. The queue
size and RED's thresholds do not follow the capacity. Measured on 2026-12-23
(gabriel/15/0, 17 hosts, 40 s): full links sent 1.000 times their capacity
from 5 to 1000 Mbit/s, and a connection's smallest round-trip time was
within 0.05 ms of twice the delays on its route at 0, 20 and 100 ms per link.

## Transport and routers

```yaml
transport:
  cc: {default: cubic, h_2_1: bbr}          # or cubic | [cubic, bbr] | random
routers:
  aqm: {default: pfifo, "2:7": codel}       # key = router:neighbor (that router's interface
                                            # towards the neighbor); "2:h_2_1" is its interface towards that host
  ospf_priority: true                       # OSPF in its own queue (see Faults below)
applications:
  video:
    vod: {abr: {default: conventional, h_7_1: arbiter}, max_buffer_s: 60}   # per-client map,
    lll: {abr: [bba, lol]}                                                  # list = drawn per client
```

When a list gives different clients different ABRs, `scenario_resolved.yaml`
pins the result as a per-client map, so the replayable scenario says exactly
who ran what (also listed under `manifest.video`).

## Faults

```yaml
faults: random        # one fault of a random kind (default)
faults: none          # clean run
faults:
  - kind: loss                     # link | router | loss | delay | flap | congestion | random
    link: ["2", "7"]               # or busiest (most client flows) or random
    start_s: 20
    duration_s: 30                 # loss faults last >= 30 s (see below)
    loss_pct: 3.0                  # kind-specific parameters; omitted ones are drawn
    burst_len: 8
    direction: both                # both | 2->7 | 7->2 | random
  - kind: router
    router: "5"                    # or random (never a router with a server on it)
    start_s: 60
    duration_s: 10
```

Parameters per kind:

| kind | parameters |
|---|---|
| link | none |
| router | include_hosts |
| loss | loss_pct, burst_len, direction |
| delay | extra_delay_ms, jitter_ms, ramp_s, queue_limit, direction |
| flap | down_s, up_s, jitter, seed |
| congestion | overload, n_flows, proto, direction, surge_hosts |

Two faults may not overlap in time on the same link. For explicit targets
that is a validation error; random targets avoid links that are occupied at
that time. A router fault occupies every link of that router.

A congestion fault floods a link from two hosts, one on each end. It uses,
on each end, the host with the fastest uplink that is not a server, and that
uplink must be more than 1.1 times the link's capacity (otherwise the host's
own link would fill up instead). A link without such a host on both ends
cannot be congested: a random or `busiest` target only considers links that
can, and an explicit one is refused before the network starts, with the
reason. `surge_hosts: [h_2_1, h_7_3]` names the two hosts yourself (needs an
explicit `link`). Few links qualify: with the default hosts, 7 % of the
router links (12 % with `placement: uniform`, because clients at the rim
leave the routers in the middle without a host), and in about 5 % of the
runs none does. A fault of a random kind then becomes another kind; an
explicit `kind: congestion` fails the run at the fault stage. Pin a client
on each end of the link you want (`iperf: [2, 7, ...]`) if the fault
matters.

Loss faults must last at least 30 s (`scenario.LOSS_MIN_DURATION_S`). The
loss is Gilbert-Elliott: with 1-5 % loss in 4-16 packet bursts, a 10 s window
on a lightly loaded direction sees about one burst, so the realised loss would
be 0 % or 20 % while the label says 3 %. Random loss durations are drawn from
`fault_defaults.loss.duration_s` (30-50 s) instead of the general
`duration_s` range.

OSPF hellos travel in their own HTB class (5:2) on router-router interfaces
(`routers.ospf_priority: true`). Without it a saturated link drops the
adjacency (ipmininet: 1 s dead interval), so a congestion fault turned into a
route oscillation every few seconds. Set it to false to get the old behaviour.

## Which way the data flows

Every traffic type sends its data from the server to the client: bulk transfer
(iperf), video and gaming. Everything that depends on a direction follows from
that.

- **Bulk transfer.** The server host runs the sending iperf (`iperf -c <client>`),
  one per client, on that client's on/off schedule; the client host runs the
  receiving one (`iperf -s`). The roles are swapped because iperf 2.0.13, the
  version in the image, has no working `--reverse`.
  `raw/applications/bulk/<client>_client.log` holds the schedule's ON/OFF marks and the rate
  the client received every 100 ms (each iperf line carries the time it was
  printed); `raw/applications/bulk/<client>_sender.log` is the sender's own output. At the
  end of each ON period the connection is destroyed at both ends (on the
  client from inside its network namespace), so the client never keeps a
  dead connection when the sender's reset is lost on a full link.
- **Congestion control.** For an iperf client, `transport.cc` is the algorithm
  of the connection that carries its data: the sender sets it per connection
  (`iperf -Z`). For every other host it is the host's default, as before.
- **Paths.** Each traceroute runs on the host that sends the flow's data and
  targets the receiver. Routes are not the same in both directions (where a
  router has several equal-cost next hops, each direction is decided on its
  own), so a trace from the receiving end can show links the data never uses.
  `clean/paths/<client>_path.csv` names the two ends in `trace_from` and
  `trace_to`. Routers answer every probe: the kernel's limit of about one ICMP
  error per second per destination is lifted on them, because one server traces
  to all its clients at once. A probe dropped in a busy queue leaves a `*`; a
  hop where all three probes were dropped is a gap, and `trim_snapshots.py`
  then leaves out the two links around it for that trace instead of guessing.
- **`setup/flows.csv`** lists every flow: client, application, server, both
  addresses, which host sends, protocol and port. `trim_snapshots.py` reads it;
  a run folder without it is treated as a run from before this change (clients
  send bulk data, traces start at the client).
- **Snapshots.** `trim_snapshots.py` connects a client to every egress queue
  its data crosses, from the server's own interface to the last router's
  interface towards the client, and marks its output `path_direction: data`.
  For an iperf client the transport features (window, delivery rate, algorithm)
  are those of the server's connection to it, which is the sending end.
- **Server links.** `hosts.server_link_mbps` (default 100) is the capacity of
  each server's own link. Every other link takes `links.capacity_mbps`
  (default: drawn from 10-20 Mbit/s). A
  server on such a link would be the bottleneck for all of its clients, with
  the queue on the server host itself, which has no AQM; at 100 the
  contention sits on router interfaces, where `routers.aqm` applies.
  `same` draws server links like every other link. Everything a server
  sends leaves through this one link.
- `applications.iperf.port` is now a port on the client hosts. It cannot be
  5201 in a scenario that can draw a congestion fault: the fault's surge
  traffic listens on that port on the same hosts.

## Addresses and start-up

The emulated network uses 10.0.0.0/8, one /24 per link (the IPMininet default,
192.168.0.0/16, has room for 256 links, which 50 routers with 150 hosts
exceed). Routing needs about 11 s after the network starts before every host
reaches every other. `run_exps.py` waits as before and then pings every
client from its server; traffic starts only when all answer, and a run where
some client stays unreachable for 60 s fails at stage `convergence`
(`manifest.convergence_wait_s` records the wait).

## Known limits

- `logging.ss_interval_s` below 0.1 is accepted but not achieved: an `ss -ti`
  sweep takes about 100 ms, so the realised cadence stays near 100 ms while
  `tc_interval_s` 0.05 is honoured. Measured 2026-12-02 (gabriel/25/0, 40 s run:
  670 ss timestamps vs 1323 tc rows).
- A bulk client can end up with two connections open at once when packets are
  held back for seconds, longer than the pause between two transfers: the
  handshake of a transfer that was already given up arrives late and the
  client accepts it. Usually the sender's reset follows and closes it again
  within milliseconds, before the current transfer starts (seen once, during
  the start-up of a 50-router run); the data is then unaffected. If the reset
  is lost too, both stay open and iperf reports them on one clock; the
  converter dates such lines by the time they were printed. That happened
  with a delay fault of 5000 ms (jitter 4000 ms) on the client's path; the
  default delay faults (50-200 ms) are far from it. It also happened without
  any fault, once, with the bulk server on a dead-end router: all its
  connections waited 1.8 s in one queue.
  `placement: {servers_on_dead_ends: false}` keeps servers off such routers
  (see "Where hosts go").
- Hosts cost logging accuracy before anything else. With 94 hosts on 50
  routers (20-core machine, load average 55) the interface log came every
  129 ms at the median instead of 100 (1 % of gaps above 286 ms) and the
  socket log every 207 ms; with 43 hosts on 40 routers both were as regular
  as before (103 and 119 ms).
- `traceroute_interval_s` is the pause *after* each trace; a trace itself takes
  2-4 s, so the real period is interval + trace time (about 4 s for 2.0).

## What a run writes

Besides the logs in `raw/` and the CSV files in `clean/`, each run folder's
`setup/` holds:

- `scenario_given.yaml` — the file exactly as given.
- `scenario_resolved.yaml` — the same schema with every draw pinned (topology,
  every host by name, each client's server, cc per host, aqm per interface,
  fault targets and parameters, a congestion fault's surge hosts). Feed it back to `run_exps.py` to reproduce the run. Its
  `manifest:` section holds run facts: status, timestamps, planned vs actual
  fault timing, link table, the links that carry traffic (`traffic_links`) and
  each flow's forwarding path from its sender at the start of the run
  (`traffic_paths`), image tag and git commit.
- `flows.csv` — one row per client: who sends its data, to whom, on which port.
- `queue_disciplines.csv`, `topology.txt`, `interfaces.txt` — the queue
  discipline per interface, the topology and the interface addresses.

When the run failed, `error.txt` at the top of the run folder holds the stage
and the traceback.

`network_data/batch_summary.csv` gets one row per run (scenario, seed, folder,
topology, faults, status, error). A failed run is logged and the batch
continues; `--stop-on-error` stops instead. Exit code is 2 when a file is
rejected by validation (nothing runs), 1 when any run failed, 0 otherwise.

## Validation

`--check` and every real invocation validate all files before anything
starts, and report every problem at once with the path in the file, the
value given and what is allowed:

```
scenarios/bad_example.yaml: 13 errors
  hosts.servers.video = 0
      vod and lll clients need at least one video server (set the client counts to 0 to turn them off)
  hosts.clients.vod = 'h_99_1'
      no router 99 in gabriel/15/0. Routers in gabriel/15/0: 0 .. 14 (15).
  faults[1].link = ['2', '17']
      17 is not a router in gabriel/15/0. Routers: 0, 1, ..., 14.
  faults[3]
      overlaps faults[2] on link 2<->7: ...
```
