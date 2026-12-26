---
description: "Turn a run into a series of graphs, one every 100 ms, linking each client to the queues its data crosses, for graph machine learning."
---

# Graph snapshots

A run can be turned into a series of graphs, one every 100 ms, ready for
graph machine learning. Each graph links every client to the queues its data
waits in at that moment, so clients that share a queue are connected, and a
model can learn how one affects the other. This page explains what a graph
holds, how to build them, and how to read and label them.

## What a snapshot holds

Each client has two nodes. One is its application, such as a video player, and the other its transport, its TCP connection or UDP stream. The transport node is connected
to every queue on the route of the client's data. Here is a video client in one snapshot, whose video passes through four
queues on its way from the server.

```mermaid
flowchart LR
    A["app_&lt;client&gt;<br>application"] --- T["trans_&lt;client&gt;<br>transport"]
  T --- I1["&lt;server&gt;-eth0<br>the server's interface"]
  T --- I2["41-eth4<br>a router's interface"]
  T --- I3["18-eth1<br>a router's interface"]
  T --- I4["1-eth1<br>the last router, towards the client"]
```

| Node | One per | Named | Holds |
|---|---|---|---|
| Application | client | `app_<client>` | How the application is doing, such as video quality. |
| Transport | client | `trans_<client>` | Its TCP connection, or its UDP stream for gaming. |
| Interface | queue on some client's route | the interface, like `41-eth4` | How busy and full the queue is. |

A queue is a node only while some client's data crosses it, so the number of
nodes changes from one snapshot to the next. To see the graphs, open a
[recorded run](../viewer/app/index.html#first-run) in the viewer and set
**View** to **Tripartite**.

The routes come from the traceroutes. When a router does not answer, the two
links around it are left out. A client with no trace in the last 5 s has no
queues in that snapshot.

## Build the snapshots

`trim_snapshots.py` builds the snapshots of every run folder. It runs outside
the container and needs `numpy`, `pandas`, `torch` and `torch_geometric`.
From `dtnet/emulator`:

```bash
python3 testbed/trim_snapshots.py                           # runs in testbed/network_data/
DTNET_DATA_DIR=/mnt/big python3 testbed/trim_snapshots.py   # runs stored with ./run.sh --data /mnt/big
```

For each run it writes two files to `snapshots_trimmed/`, next to `network_data/`. They are `<run>_graph_snapshots.json` and the same as PyTorch, `<run>_graph_snapshots.pt`. Runs that already have their `.pt` file are
skipped, so delete it to build again. Unfinished runs are skipped too.
Making a [viewer file](../get-started/view-run.md#1-make-the-viewer-file) builds the
snapshots of that one run.

The snapshots cover at most 100 s, starting about 5 s before the run does.
Anything later is cut off, so keep `duration_s` at 95 or less for runs you
want as graphs.

## Read a snapshot file

This opens the 50-router run and looks at one snapshot, 30 s in. It counts the nodes of each kind, then prints the values of one client and the queues its video crosses.

```python
import json

with open("snapshots_trimmed/2026-12-08-18-52-23_graph_snapshots.json") as f:
    d = json.load(f)

graphs = d["graphs"]
print(len(graphs), "snapshots,", d["bin_ms"], "ms apart")

g = graphs[300]                                   # 30 s into the window
kinds = [d["node_types"][str(t)] for t in g["node_type"]]
print({k: kinds.count(k) for k in ("app", "transport", "interface")})

c = d["clients"]
i = (c["iperf"] + c["vod"] + c["lll"] + c["gaming"]).index("h_1_2")
print({n: round(v, 1) for n, v in zip(d["video_app_features"], g["x_app"][i])})
print({n: round(v, 1) for n, v in zip(d["tcp_transport_features"], g["x_transport"][i])})

t = g["active_nodes"].index("trans_h_1_2")        # the queues its data crosses
src, dst = g["edge_index"]
print([g["active_nodes"][b] for a, b, e in zip(src, dst, g["edge_attr"]) if a == t and e == 1])
```

```text
918 snapshots, 100 ms apart
{'app': 50, 'transport': 50, 'interface': 123}
{'Rep_Level': 749.0, 'Buff_Level': 7028.0, 'Stall_Dur': 0.0, 'Del_Rate': 360.0, 'RTT': 593.1}
{'rtt_ms': 890.1, 'cwnd': 20.0, 'delivery_rate': 1.1, 'cc': 2.0}
['h_41_1-eth0', '41-eth4', '18-eth1', '1-eth1']
```

918 snapshots, 100 ms apart. At this moment, 50 clients and 123 queues. The
client watches at 749 kbit/s with 7 s of video buffered, and its video
crosses the four queues of the drawing above.

| Field of a snapshot | Holds |
|---|---|
| `timestamp_ms` | Start of the step, Unix time in ms. |
| `active_nodes` | Node names. A node's position in this list is its id: all application nodes, then all transport nodes, then the interfaces. |
| `node_type`, `node_subtype` | Per node: 0 application, 1 transport, 2 interface, and the client's application: 0 `iperf`, 1 `vod`, 2 `lll`, 3 `gaming`, -1 for an interface. |
| `x_app`, `x_transport` | One feature vector per client, in the order `iperf`, `vod`, `lll`, `gaming` of `clients`. Their length depends on the application. |
| `intf_nodes_active`, `x_intf` | The interface nodes of this step, and one row of six features for each. |
| `edge_index`, `edge_attr` | Two lists of node ids (from, to) and each edge's kind: 0 application to transport, 1 transport to interface. Every edge is listed in both directions. |

Next to `graphs`, the file names the features and what the number codes mean.

The `.pt` file holds the same snapshots as PyTorch Geometric `Data` objects.
Load it with `torch.load(path, weights_only=False)`. There, the interface list
is called `intf_nodes`, and the code tables (`node_types`, `node_subtypes`,
`edge_types`) are left out.

## The values of each node

| Node | Features, in order | Read from |
|---|---|---|
| Interface | `rate_mbps`, `actual_send_rate_mbps`, `aqm`, `delay_ms`, `backlog_bytes`, `dropped_packets` | `clean/interfaces/<interface>.csv` |
| Transport, bulk transfer and video | `rtt_ms`, `cwnd`, `delivery_rate`, `cc` | `clean/transport/<host>.csv` |
| Transport, gaming | `packets`, `net_jitter_ms` | `clean/applications/gaming/<client>_client.csv` |
| Application, bulk transfer | `bandwidth_mbps` | `clean/applications/bulk/<client>_client.csv` |
| Application, video | `Rep_Level`, `Buff_Level`, `Stall_Dur`, `Del_Rate`, `RTT` | `clean/applications/video/<client>.csv` |
| Application, gaming | `e2e_avg_ms`, `bitrate_kbps`, `frames_decoded`, `decode_avg_ms` | `clean/applications/gaming/<client>_client.csv` |

Each value is the column of the same name in the run folder
([The run folder](run-folder.md)), except:

- `actual_send_rate_mbps` is what the queue really sent since the last sample,
  in Mbit/s. `rate_mbps` is the capacity.
- `aqm` and `cc` are numbers. The file lists what each number stands for.
- For a video client, the TCP values come from the client's side of the
  connection, which receives the video. Its `cwnd` and `delivery_rate` say
  little about how the video is sent. The sending side is in the server's
  log ([Analyse a run in Python](analysis.md#one-table-across-the-layers)).

Each snapshot takes the sample nearest in time, which can be a little later
than the snapshot. When there is no
sample close enough, the values are zero, the same as a measured zero.

## Label the snapshots

The snapshots do not say which fault was going on. To label them, compare
each snapshot's time with the fault times in the run's
`scenario_resolved.yaml`. For the [first run](../get-started/first-run.md):

```python
import json
import yaml

run = "2026-12-13-04-11-53"
with open(f"snapshots_trimmed/{run}_graph_snapshots.json") as f:
    graphs = json.load(f)["graphs"]
faults = yaml.safe_load(open(f"network_data/{run}/setup/scenario_resolved.yaml"))["manifest"]["faults"]

labels = []
for g in graphs:
    active = [f["kind"] for f in faults
              if f["timeline"]["applied_at_ms"] <= g["timestamp_ms"] < f["timeline"]["reverted_at_ms"]]
    labels.append(active[0] if active else "none")

print(len(graphs), "snapshots:", {kind: labels.count(kind) for kind in dict.fromkeys(labels)})
```

```text
483 snapshots: {'none': 282, 'flap': 120, 'router': 81}
```

To label only the clients a fault hit, compare `f["target"]`, the link
or router, with each client's queues.

## Not in the snapshots

A snapshot holds only the queues that some client's data crosses. The queues
on the way back, which carry the acknowledgements, and the clients' own links
are left out, since clients only receive.
