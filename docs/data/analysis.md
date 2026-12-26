---
description: "Load a run into pandas and plot it: the faults, a flooded link, a video client that stalls, and one table that joins all the layers."
---

# Analyse a run in Python

This page shows how to load a run into Python and follow one fault through the layers. It finds when the fault happened, then what it did to a link and to a video, and ends with one table that holds every layer of a client, the shape a model trains on. [The run folder](run-folder.md) explains the files.

The examples use pandas, matplotlib and PyYAML. Start Python in the folder
that holds `network_data/`, and run these lines first:

```python
import pandas as pd
import matplotlib.pyplot as plt
import yaml

run = "network_data/2026-12-08-18-52-23"
events = pd.read_csv(f"{run}/clean/events.csv")
t0 = events.ts_ms[events.event_type == "run_start"].iloc[0]   # ms
```

The first three examples use a run with 50 routers and six faults. One of
them floods the link between routers 20 and 23 with extra traffic. You can
[watch the run in the viewer](../viewer/app/index.html#six-faults) to find
what is worth plotting.

## Fault windows

When did each fault start and end? `scenario_resolved.yaml` has the times,
in the same time as the logs.
This function reads them, and `shade` greys them out on a plot.

```python
def fault_windows(run):
    """One row per fault of a run: kind, target, start_ms, end_ms."""
    manifest = yaml.safe_load(open(f"{run}/setup/scenario_resolved.yaml"))["manifest"]
    return pd.DataFrame([{"kind": f["kind"], "target": f["target"],
                          "start_ms": f["timeline"]["applied_at_ms"],
                          "end_ms": f["timeline"]["reverted_at_ms"]} for f in manifest["faults"]])

def shade(ax, faults, t0):
    for f in faults.itertuples():
        ax.axvspan((f.start_ms - t0) / 1000, (f.end_ms - t0) / 1000, color="grey", alpha=0.3)

faults = fault_windows(run)
print(faults)
```

```text
         kind   target       start_ms         end_ms
0        link  34<->36  1796756002805  1796756016955
1       delay  34<->41  1796756007505  1796756035010
2       delay   5<->29  1796756003106  1796756018211
3        link  11<->23  1796756005211  1796756015253
4  congestion  20<->23  1796756005413  1796756019111
5      router       22  1796756008116  1796756027641
```

A link flap is one window here. Its separate cuts are in
`clean/events.csv`.

Now both directions of the flooded link, with the fault greyed out. The send
rate is computed from the `sent_bytes` counter over about one second, ten
samples:

```python
congestion = faults[faults.kind == "congestion"]
fig, axes = plt.subplots(2, 1, figsize=(9, 5), sharex=True)
for intf, label in [("23-eth5", "23-eth5, router 23 to 20"), ("20-eth4", "20-eth4, router 20 to 23")]:
    d = pd.read_csv(f"{run}/clean/interfaces/{intf}.csv")
    t = (d.timestamp_ms - t0) / 1000
    axes[0].plot(t, d.sent_bytes.diff(10) * 8 / d.timestamp_ms.diff(10) / 1000, label=label)
    axes[1].plot(t, d.backlog_packets, label=label)
for ax in axes:
    shade(ax, congestion, t0)
axes[0].set_ylabel("send rate (Mbit/s)")
axes[0].legend()
axes[1].set_ylabel("backlog (packets)")
axes[1].set_xlabel("time since run_start (s)")
axes[1].set_xlim(0, 45)
fig.savefig("analysis-fault.png", dpi=100)
```

![Send rate and backlog of both directions of link 20-23, with the congestion fault shaded](../assets/analysis-fault.png)

Both directions fill up during the fault. The queues stay full for half a
second after it ends, and `23-eth5` only gets back to its earlier load at
about 40 s.

## A video client

What did the flooded link do to a video? `h_20_2` is a video client on
router 20, and its video crosses that link. This plots the quality and the
buffer of each segment, and prints the stalls.

```python
v = pd.read_csv(f"{run}/clean/applications/video/h_20_2.csv")
t = (v.timestamp_ms - t0) / 1000                 # one row per segment, at its arrival

fig, (top, bottom) = plt.subplots(2, 1, figsize=(9, 5), sharex=True)
top.plot(t, v.Rep_Level, "o", markersize=4)
top.set_ylabel("quality (kbit/s)")
bottom.plot(t, v.Buff_Level / 1000, "o", markersize=4)
bottom.set_ylabel("buffer (s)")
bottom.set_xlabel("time since run_start (s)")
shade(top, congestion, t0)
shade(bottom, congestion, t0)
fig.savefig("analysis-video.png", dpi=100)
print(v.loc[v.Stall_Dur > 0, ["Seg_#", "Del_Time", "Stall_Dur"]].to_string(index=False))
```

```text
 Seg_#  Del_Time  Stall_Dur
    11     23875       1108
    12      4886        886
```

![Quality and buffer level of video client h_20_2, one point per segment, with the congestion fault shaded](../assets/analysis-video.png)

Segment 11 takes 23.9 s to download, but the client only has 22.8 s of video
buffered, so playback stops for 1.1 s, and for 0.9 s more on the next
segment. The quality does not drop.

## One table across the layers

This puts everything about one client in one table, one row every 100 ms. Each row has its video, its TCP connection, the queues on its route and the fault going on at the time. It uses [your first run](../get-started/first-run.md), where the link between routers 3 and 13 flaps from 10 s, and router 5 is down from 25 s to
33 s. `h_3_2` is a video client whose data crosses both. To follow along, use
your own first run. The network and the faults are the same, and the numbers differ a little.

First the TCP connection that carries the video. It is in the TCP log of the
server, which sends the data, and `flows.csv` says which server that is:

```python
run = "network_data/2026-12-13-04-11-53"
events = pd.read_csv(f"{run}/clean/events.csv")
t0 = events.ts_ms[events.event_type == "run_start"].iloc[0]
t1 = events.ts_ms[events.event_type == "run_end"].iloc[0]
faults = fault_windows(run)

flow = pd.read_csv(f"{run}/setup/flows.csv").set_index("client").loc["h_3_2"]
tcp = pd.read_csv(f"{run}/clean/transport/{flow.sender}.csv")
conn = tcp[(tcp.remote_ip == f"[::ffff:{flow.receiver_ip}]") & (tcp.local_port == "https")]
```

The video server writes addresses as `[::ffff:10.0.11.2]` and the port as
`https`. A bulk client opens a new connection for each download instead:
select it with `(tcp.remote_ip == flow.receiver_ip) & (tcp.remote_port == flow.port)`.

Then the queues on its route. The route log lists addresses.
`setup/interfaces.txt` turns each address into a router, and each pair of
routers into the interface that sends from one to the next:

```python
node_of, egress = {}, {}
for line in open(f"{run}/setup/interfaces.txt"):
    if " -> " in line:                           # 10.0.13.2 -> 3-eth3
        address, interface = line.split(" -> ")
        node_of[address] = interface.strip().rsplit("-eth", 1)[0]
    elif "<->" in line:                          # 3-eth3<->13-eth1
        a, b = line.strip().split("<->")
        egress[a.rsplit("-eth", 1)[0], b.rsplit("-eth", 1)[0]] = a
        egress[b.rsplit("-eth", 1)[0], a.rsplit("-eth", 1)[0]] = b

p = pd.read_csv(f"{run}/clean/paths/h_3_2_path.csv")
p["nodes"] = [[sender] + [node_of[hop] for hop in path.split(" -> ")]
              for sender, path in zip(p.trace_from, p.path)]
p["queues"] = [[egress[a, b] for a, b in zip(nodes, nodes[1:])] for nodes in p.nodes]
```

When a router does not answer a trace, it is
[missing from the route](run-folder.md#routes) and the lookup fails.

Now the table. Each column takes the last value logged at or before the row's
time:

```python
table = pd.DataFrame({"timestamp_ms": range(t0, t1, 100)})

v = pd.read_csv(f"{run}/clean/applications/video/h_3_2.csv")[["timestamp_ms", "Rep_Level", "Buff_Level"]]
table = pd.merge_asof(table, v, on="timestamp_ms")                      # last segment that arrived
table = pd.merge_asof(table, conn[["timestamp_ms", "rtt_ms", "cwnd"]], on="timestamp_ms")
table = pd.merge_asof(table, p[["timestamp_ms", "queues"]], on="timestamp_ms")   # last trace

backlog = {}
for interface in set(p.queues.sum()):
    d = pd.read_csv(f"{run}/clean/interfaces/{interface}.csv")[["timestamp_ms", "backlog_packets"]]
    backlog[interface] = pd.merge_asof(table[["timestamp_ms"]], d, on="timestamp_ms").backlog_packets
table["path_backlog"] = [sum(backlog[i][row] for i in queues) for row, queues in enumerate(table.queues)]

table["fault"] = "none"
for f in faults.itertuples():
    table.loc[table.timestamp_ms.between(f.start_ms, f.end_ms), "fault"] = f.kind

table["t_s"] = (table.timestamp_ms - t0) / 1000
print(table.loc[[50, 150, 240, 300], ["t_s", "Rep_Level", "Buff_Level", "rtt_ms", "cwnd", "path_backlog", "fault"]].to_string(index=False))
```

```text
 t_s  Rep_Level  Buff_Level  rtt_ms  cwnd  path_backlog  fault
 5.0      236.0      4000.0 824.388    19             5   none
15.0      749.0     20057.0 202.017   154            10   flap
24.0     1779.0     24849.0 606.883    58             8   none
30.0     1779.0     24745.0  34.202    52            12 router
```

`path_backlog` is the number of packets waiting on the route. At 5 s only 5
packets wait, yet the round trip takes 824 ms: the delay is on the way back,
which the logs do not trace. `Buff_Level` is the buffer when the last segment
arrived, so the first rows, before any segment, are empty. `fault` is the
fault going on anywhere in the network, on this client's route or not.

To build a dataset, do the same for every run of a [batch](../run/batches.md).
