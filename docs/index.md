---
description: "dtnet emulates an IP network with real applications and scheduled faults, and logs the network, transport and application layers, time-aligned: labelled cross-layer data for analysis and machine learning, with a browser viewer for every run."
---

# dtnet

dtnet emulates a network of routers on one machine, runs real applications over
it, injects faults at scheduled times, and logs the queues, the TCP
connections and the applications. The output is labelled cross-layer data for
analysis and model training. dtnet comes with its own run viewer, a web page
that plays a run back as an animation of the network, so you can see what
happened where and when.

<div class="dt-hero" markdown>

[![The run viewer showing an emulated network of 50 routers with six faults in place](assets/viewer-map.png)](viewer/app/index.html#six-faults)

<div class="dt-hero__text" markdown>

See what dtnet can do
{ .dt-hero__title }

Watch a recorded run right here in your browser.

[:lucide-play: Watch a run](viewer/app/index.html#six-faults){ .md-button .md-button--primary .dt-big }

</div>
</div>

## The parts

<div class="grid cards" markdown>

-   :lucide-file-text: **Scenario builder**

    One YAML file describes a run or a whole batch: the topology, the hosts,
    the traffic, the faults. Any value can be fixed or left random.

    [The scenario file](scenario/overview.md)

-   :lucide-network: **Emulator**

    A Docker container with everything already installed. It builds the
    network, runs real applications over it, injects the faults, and logs
    every interface, TCP connection, route and application while the run
    lasts.

    [Install it](get-started/install.md)

-   :lucide-folder-open: **Raw data and data cleaner**

    Turns the raw network, routing and application logs into clean,
    time-aligned CSV files, and can convert a run into temporal graphs ready
    for training ML models.

    [The run folder](data/run-folder.md)

-   :lucide-monitor-play: **Run viewer**

    A network visualiser that comes with dtnet. It plays back any run on the
    network map, with a timeline of events and charts for any router, host,
    link or fault.

    [Try it](viewer/app/index.html) · [How to use it](viewer/options.md)

</div>

## Example

A run is described by one YAML file, its scenario. The scenario below runs
a 15-router topology (`gabriel/15/0` from [TopoHub](https://www.topohub.org))
for 40 s, with these hosts and faults.

- **3 servers:** one for bulk downloads, one for video, one for gaming.
- **14 clients:** 8 bulk download, 2 video on demand (`vod`), 2 low-latency
  live (`lll`, short segments and a 6 s buffer) and 2 gaming (real-time video
  that mimics cloud gaming).
  They are spread over the network, mostly on routers at its edge.
- **2 faults:** a link flap on the busiest link from second 10 (down 2 s, up
  3 s, for 12 s), and a random router failing at second 25 for 8 s.

```yaml
--8<-- "emulator/testbed/scenarios/first_run.yaml"
```

Running it produces a run folder with three folders. `setup/` describes the
run, `clean/` holds the measurements as CSV files, and `raw/` keeps the logs
they were made from.

| In `clean/` | What it holds |
|---|---|
| `interfaces/` | Every router and host interface: queue length, bytes sent and drops, from `tc`. |
| `transport/` | Every TCP connection: round-trip time, congestion window, delivery rate, from `ss`. |
| `paths/` | The route of each client's traffic, hop by hop, from traceroute. |
| `applications/` | Bulk downloads, video players and gaming streams: throughput, video quality and stalls, packet loss and delay. |
| `events.csv` | When each fault started and ended, and everything else that happened in the run. |

All rows carry a timestamp in milliseconds, so the files join on time.
[Your first run](get-started/first-run.md) runs this example step by step.

## Why dtnet

Machine learning is fast becoming the way researchers approach network
forecasting and fault diagnosis. These models need training data: measurements
from every layer, across the whole network, with labelled faults. Operational
networks rarely provide all three, and most emulators stop at packets and
logs. dtnet produces data an ML model can be trained on.

- **Cross-layer data.** Queues, TCP connections, routes and applications are
  logged together for every client. Models that use several layers have
  reduced forecasting error by up to 26% compared with single-layer
  models, on a single bottleneck link
  ([Toopchinezhad et al., 2026](#related-work)).
- **Fault injection.** Link cut, router down, packet loss, delay, link flap
  and congestion, at the times and places you choose or at random. Every fault
  is logged with its kind, target, start and end, which gives ground-truth
  labels for training fault diagnosis models.
- **Real protocol stack and applications.** Unlike a network simulator, dtnet
  runs the real software: Linux TCP (cubic, bbr, reno), FRR OSPF that
  reconverges after a failure, DASH video players and a real-time video stream over RTP.
  Hosts are ordinary Linux processes, so other applications can be added
  without modelling them.
- **ML-ready output.** The data cleaner turns each run into time-aligned
  tables, and into [temporal graphs](data/snapshots.md) that link each
  client's application and TCP state to the queues on its route. A batch of
  randomised runs makes a dataset, and two [ready-made datasets](datasets.md)
  come with dtnet: one of normal traffic and one with labelled faults.
- **Run viewer.** [Watch any run](get-started/view-run.md) play back on the network
  map: link load, queues, faults and each client's experience, all in your
  browser.

## Capabilities

| Area | Capabilities |
|---|---|
| **Network** | <ul><li>Any [TopoHub](https://www.topohub.org) topology, by default a Gabriel graph of 15 to 50 routers</li><li>Link capacity and delay set per scenario, by default 10 to 20 Mbit/s and 1 to 5 ms</li><li>OSPF routing with FRR</li><li>A queue discipline on each router interface: tail drop, RED or CoDel</li></ul> |
| **Hosts** | <ul><li>Any number of servers and clients on each router</li><li>Placed on routers you choose, or at random</li></ul> |
| **Traffic** | <ul><li>Bulk TCP downloads (iperf)</li><li>Video on demand and low-latency live video (goDASH players and a Caddy server)</li><li>Gaming, real-time video that mimics cloud gaming (H.264 over RTP/UDP)</li><li>A TCP congestion control for each host: cubic, bbr or reno</li></ul> |
| **Faults** | <ul><li>Six kinds: link cut, router down, packet loss, delay, link flap and congestion</li><li>On a link or router you choose, the busiest link, or a random one</li><li>Several per run, each with its own start and duration</li></ul> |
| **Measurements** | <ul><li>The queue length, bytes sent and drops of every interface (`tc`)</li><li>The round-trip time, congestion window and delivery rate of every TCP connection (`ss`)</li><li>The route of every client's data (`traceroute`)</li><li>The log of every application</li></ul> |

## Getting started

1. [Install dtnet](get-started/install.md).
2. [Run your first scenario](get-started/first-run.md), the example above.
3. [Visualise your run in the browser](get-started/view-run.md).

To look around first, the [viewer](viewer/app/index.html) has three recorded
runs. To train a model straight away, start from the
[datasets](datasets.md).

For language models and coding agents: [`llms.txt`](llms.txt) lists the pages,
and [`llms-full.txt`](llms-full.txt) holds the whole documentation in one file.

## Author and citation

dtnet is built and maintained by
[Mohammad Parsa Toopchinezhad](https://procedurally-generated-human.github.io/).
If you use dtnet or its datasets in your research, or find them helpful,
please cite:

!!! warning "Not published yet"
    The two papers below are placeholders. Their details will be added once
    they are accepted.

**The dtnet demo paper**

```bibtex
@inproceedings{dtnet-demo,
  title     = {TBD},
  author    = {Toopchinezhad, Mohammad Parsa and TBD},
  booktitle = {TBD},
  year      = {TBD}
}
```

**The dtnet software paper**

```bibtex
@inproceedings{dtnet-software,
  title     = {TBD},
  author    = {Toopchinezhad, Mohammad Parsa and TBD},
  booktitle = {TBD},
  year      = {TBD}
}
```

### Related work

The study of cross-layer forecasting that dtnet grew out of:

```bibtex
@article{toopchinezhad2026seeing,
  title   = {Seeing Through the Stack: Cross-Layer Observability and Forecasting in Video Streaming},
  author  = {Toopchinezhad, Mohammad Parsa and Sidhu, Jashanjot Singh and Bentaleb, Abdelhak},
  journal = {Proceedings of the ACM on Measurement and Analysis of Computing Systems},
  volume  = {10},
  number  = {3},
  year    = {2026},
  doi     = {10.1145/3857380}
}
```
