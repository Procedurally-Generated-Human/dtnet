---
description: "The six kinds of fault dtnet can inject into a run, how to choose where and when they happen, and where the run records them."
---

# Faults

A fault is something that goes wrong in the network while traffic runs, such as a link being cut, a router failing or a link losing packets. dtnet injects
faults on a schedule and records exactly when and where each one happened, so
they can serve as labels for training models. This page shows the six kinds of fault and their parameters.

Here is one fault, written in the `faults` list of a scenario:

```yaml
duration_s: 60
topology: gabriel/15/0
faults:
  - kind: link
    link: [2, 7]
    start_s: 20
    duration_s: 10
```

Twenty seconds into the run, the link between routers 2 and 7 goes down, and
ten seconds later it comes back. Only `kind` is needed: anything left out is
chosen at random for each run. A link can also be `busiest`, the link that carries the most flows. A file without a `faults` list gets one fault
of a random kind, and `faults: none` turns faults off.

To watch faults happen, open the
[recorded run with six faults](../viewer/app/index.html#six-faults) in the
viewer and go through its **Faults** tab.

## The six kinds

| `kind` | What happens | Parameters |
|---|---|---|
| `link` | The link goes down, then comes back. | |
| `router` | Every link of one router goes down. | `include_hosts` |
| `loss` | The link loses packets in bursts. | `loss_pct`, `burst_len`, `direction` |
| `delay` | The delay of the link goes up. | `extra_delay_ms`, `jitter_ms`, `ramp_s`, `queue_limit`, `direction` |
| `flap` | The link goes down and up, again and again. | `down_s`, `up_s`, `jitter`, `seed` |
| `congestion` | Extra traffic floods the link. | `overload`, `n_flows`, `proto`, `direction`, `surge_hosts` |

`kind: random` picks one of the six, and a list such as `kind: [loss, delay]`
picks from the list. A parameter you leave out takes its default, drawn at
random for each run from the range shown.

### Link cut

The interfaces at both ends of the link go down, as if the cable were pulled.
OSPF notices and routes traffic around the link where another path exists.
When the fault ends, the interfaces come back up.

**Parameters.** None besides where and when the fault happens.

**Example.** The link between routers 34 and 36 goes down 12.9 s into the run,
for 14.1 s.

```yaml
- {kind: link, link: [34, 36], start_s: 12.9, duration_s: 14.1}
```

### Router down

Every link of the router goes down at both ends, as if the router lost power.
Traffic through it is routed around it, and its own hosts are cut off. A
router with a server on it is never a target.

**Parameters.**

| Parameter | Default | Meaning |
|---|---|---|
| `include_hosts` | `true` | Also take down the links to the router's own hosts |

**Example.** Router 5 goes down 25 s into the run, for 8 s.

```yaml
- {kind: router, router: 5, start_s: 25, duration_s: 8}
```

### Packet loss

The link drops packets in bursts, as a noisy or faulty link does, in one
direction or both. The link stays up and routing does not change, so the
flows on it see the loss directly. A loss fault lasts 30 to 50 s by default,
and at least 30 s: in a shorter one there are too few bursts to reach
`loss_pct`.

**Parameters.**

| Parameter | Default | Meaning |
|---|---|---|
| `loss_pct` | 1 to 5 | Share of packets lost, in % |
| `burst_len` | 4 to 16 | Average number of packets lost in a row |
| `direction` | `random` | `both`, or one way such as `2->7` |

**Example.** From 15 s to 45 s, the link from router 2 to router 7 loses 5 %
of its packets, in bursts of about 4. The other direction is not affected.

```yaml
- {kind: loss, link: [2, 7], start_s: 15, duration_s: 30, loss_pct: 5.0, burst_len: 4, direction: 2->7}
```

### Delay

The link takes longer to cross, in one direction or both. The delay can vary
from packet to packet (jitter) and can climb gradually instead of jumping. The
link stays up and routing does not change. When the fault ends, the delay
drops back to the link's own.

**Parameters.**

| Parameter | Default | Meaning |
|---|---|---|
| `extra_delay_ms` | 50 to 200 | Delay added to the link, in ms |
| `jitter_ms` | 0 to 20 % of `extra_delay_ms` | Random variation of the delay, in ms |
| `ramp_s` | `0` or `5` | Seconds over which the delay climbs; `0` jumps at once |
| `queue_limit` | the link's own | Queue length in packets while the fault lasts |
| `direction` | `random` | `both`, or one way such as `34->41` |

**Example.** From 17.6 s, the delay from router 34 to router 41 climbs over 5 s
to 169 ms more than usual, give or take 8 ms, and stays there until the fault
ends 27.5 s after it started.

```yaml
- {kind: delay, link: [34, 41], start_s: 17.6, duration_s: 27.5, extra_delay_ms: 169, jitter_ms: 8, ramp_s: 5, direction: 34->41}
```

### Link flap

The link goes down and comes back, again and again, for as long as the fault
lasts. Each time, OSPF has to route around it and then back. The length of
each down and up period varies at random. The link is always up when the
fault ends.

**Parameters.**

| Parameter | Default | Meaning |
|---|---|---|
| `down_s` | 1 to 3 | Seconds the link stays down each time |
| `up_s` | 3 to 8 | Seconds the link stays up between |
| `jitter` | `0.3` | Each period varies at random by up to this share |
| `seed` | `random` | Seed of that variation |

**Example.** From 10 s to 22 s, the busiest link goes down for about 2 s, up
for about 3 s, and so on.

```yaml
- {kind: flap, link: busiest, start_s: 10, duration_s: 12, down_s: 2, up_s: 3}
```

### Congestion

Two hosts, one at each end of the link, send extra traffic to each other
across it, more than the link can carry. Its queue fills, and every flow on
the link sees more delay and loss. Routing does not change.

The extra traffic needs a client host at each end whose own link is faster
than the target link. With one [capacity](topology.md#link-capacity-and-delay)
for every link, none is. With the default hosts few links qualify, and in about
5 % of runs none does: `kind: random` then becomes another kind, and
`kind: congestion` fails the run.

**Parameters.**

| Parameter | Default | Meaning |
|---|---|---|
| `overload` | 1.3 to 2.0 | Traffic sent, as a multiple of the link's capacity (UDP only) |
| `n_flows` | 2 to 6 | Number of flows the traffic is split into |
| `proto` | `udp` (75 %) or `tcp` | `tcp` sends as fast as TCP allows |
| `direction` | `random` | `both`, or one way such as `20->23` |
| `surge_hosts` | chosen by dtnet | The two hosts that send. Naming them needs a fixed `link` and hosts [placed by hand](hosts.md#fixed-random-or-placed-by-hand) |

**Example.** From 15.5 s, for 13.6 s, both ends of the link between routers 20
and 23 send 1.97 times its capacity across it, in three UDP flows.

```yaml
- {kind: congestion, link: [20, 23], start_s: 15.5, duration_s: 13.6, overload: 1.97, n_flows: 3, proto: udp, direction: both}
```
