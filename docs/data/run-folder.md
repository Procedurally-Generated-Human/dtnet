---
description: "What each file of a run folder holds and how to read it."
---

# The run folder

Everything dtnet records about a run is stored in one folder. This page
explains which file answers which question, and how to read each one. The excerpts come from a run with 50 routers, 50 clients and six faults, which you can also [play back in the viewer](../viewer/app/index.html#six-faults).

## At a glance

A run folder holds three folders.

| Folder | What it holds |
|---|---|
| `setup/` | What the run was. The scenario, the network, and which host sends to which. |
| `clean/` | Everything measured during the run, as CSV files with named columns. This is the folder to analyse. |
| `raw/` | The output of each measuring tool, exactly as it printed it. `clean/` is made from it at the end of the run, and can be made again. |

A fourth file, `error.txt`, appears only when the run failed. It names the
stage that failed and the error.

```text
network_data/2026-12-08-18-52-23/
├── setup/
│   ├── scenario_given.yaml       the scenario file, as given
│   ├── scenario_resolved.yaml    the same with every random value filled in, plus the record of the run
│   ├── topology.txt              routers, hosts, links and faults, to read
│   ├── interfaces.txt            interface names and addresses
│   ├── queue_disciplines.csv     the queue discipline of each router interface
│   └── flows.csv                 each client, its server, and which side sends
├── clean/
│   ├── events.csv                the start and end of the run, and every fault
│   ├── interfaces/               one file per interface: its queue
│   ├── transport/                one file per host: its TCP connections
│   ├── paths/                    one file per client: the route of its data
│   └── applications/
│       ├── bulk/                 one file per bulk download client
│       ├── video/                one file per video client
│       └── gaming/               two files per gaming stream: client and server
└── raw/
    ├── interfaces/  transport/  paths/  applications/
    │                             the tool output behind each folder of clean/
    ├── congestion/               the extra traffic of congestion faults
    └── pids/                     process ids of the loggers
```

## Time

Every row in every log carries a timestamp in milliseconds since the Unix
epoch, so rows from different files line up directly. The column is
`timestamp_ms` in every CSV file, except `ts_ms` in `events.csv`.

The logs start before the traffic and stop after it, while the network is
built and taken down. Keep the rows between the `run_start` and `run_end`
events. In this run the interface logs begin 46 s before `run_start` and end
26 s after `run_end`.

The same moment appears in three forms. For the first link cut of this run:

| Where | Counted from | The first cut |
|---|---|---|
| The logs | the Unix epoch, in ms | 1796756002819 |
| The scenario files | `run_start`, in s | 12.9 |
| The viewer and the [graph snapshots](snapshots.md) | the first snapshot, about 5 s before `run_start` | 17.9 |

## setup/: what the run was

### The network

`setup/topology.txt` describes the network in plain text. It lists every router and host with its role, every link with its capacity in Mbit/s and its delay in ms, and every fault as planned. Routers are numbers, and hosts are named after their router
([Hosts](../scenario/hosts.md#host-names)).

`setup/interfaces.txt` names the interfaces. It gives the address of each
(`5-eth0: 10.0.25.1`) and which interface each link connects
(`5-eth4<->29-eth0`). It also lets you turn a traceroute hop back into an
interface (`10.0.25.1 -> 5-eth0`).

`setup/scenario_resolved.yaml` holds the same and more, for scripts. Its first part
is the scenario with every random value filled in, and running it reproduces
the run. Under the
`manifest:` key are the facts of the run. They say whether it finished, the route of each flow when the traffic started, and when each fault was planned and when it really happened.

### Who sends to whom

`setup/flows.csv` has one row per client, with the application, its server, the addresses and which side sends the data.

```text
client,app,server,client_ip,server_ip,sender,receiver,receiver_ip,proto,port
h_2_1,iperf,h_5_1,10.0.12.2,10.0.25.2,h_5_1,h_2_1,10.0.12.2,tcp,5001
...
h_44_2,gaming,h_13_1,10.0.148.2,10.0.61.2,h_13_1,h_44_2,10.0.148.2,udp,5100
```

The server always sends and the client receives. `sender` and `receiver` say so
explicitly, and `receiver_ip` is the address the data goes to.

## clean/: the measurements

### Links and queues

`clean/interfaces/` has one file per interface of every router and host,
named after the interface. Each row is one reading of the queue that sends out of it.

```text
timestamp_ms,aqm,delay_ms,rate_mbps,sent_bytes,sent_packets,dropped_packets,overlimits,requeues,backlog_bytes,backlog_packets
1796756017904,red,120.0,18.0,131994146,90315,2897,51255,0,570008,326
```

Each row gives the queue discipline, the link's delay and rate, how many
packets and bytes wait in the queue (`backlog_packets`, `backlog_bytes`), and
running totals of what was sent and dropped. The totals keep adding up over
the run, so subtract two rows to get the traffic between them. `delay_ms`
rises during a delay fault. A link has two files, one for each direction,
named after the interface at the sending end.

### TCP connections

`clean/transport/` has one file per host, with one row per open TCP
connection at each reading, with what the kernel knows about it, such as the round-trip time, congestion window, delivery rate and bytes acknowledged.

```text
timestamp_ms,state,local_ip,local_port,remote_ip,remote_port,cc,rtt_ms,cwnd,delivery_rate,bytes_acked
1796756000028,ESTAB,10.0.25.2,60482,10.0.12.2,5001,bbr,225.363,20,0.599,14481
```

A connection is its two addresses and ports. Each row gives its congestion
control (`cc`), round-trip time in ms, congestion window in packets, delivery
rate in Mbit/s and the bytes acknowledged so far. These are 11 of the 39
columns.

The state of a flow is on the side that sends, so look in the server's file.
A bulk client opens a new connection for every download. A host that never
had a TCP connection has no file.
[Analyse a run in Python](analysis.md#one-table-across-the-layers) picks out the rows of
one client.

### Applications

#### Bulk downloads

`clean/applications/bulk/<client>_client.csv` has what a bulk client received.

```text
timestamp_ms,interval_start_s,interval_end_s,transfer_bytes,bandwidth_mbps,event,server_ip
1796755954243,,,,,ON,10.0.25.2
1796755954322,0.0,0.1,59400.0,4.87,data,10.0.25.2
```

`ON` and `OFF` mark where a download starts and stops. Between them, a
`data` row every 0.1 s gives the bytes received and the rate in Mbit/s.
`server_ip` is the server the download came from.

#### Video

`clean/applications/video/<client>.csv` has one row per video segment, as
the [goDASH](https://github.com/uccmisl/godash) player logged it.

```text
Seg_#,timestamp_ms,Del_Time,Stall_Dur,Rep_Level,Del_Rate,Act_Rate,Byte_Size,Buff_Level,Algorithm,Seg_Dur,Codec,Width,Height,FPS,Play_Pos,RTT,Seg_Repl
8,1796755995570,2263,0,1779,3521,1992,996099,20688,conventional,4000,h264,736,414,24,28000,37.814,no
```

Each row gives how long the segment took to download (`Del_Time`, ms), how
long playback stalled (`Stall_Dur`, ms), the quality chosen (`Rep_Level`,
kbit/s, and its `Width` and `Height`) and how much video was left in the
buffer (`Buff_Level`, ms). The player's own log, with a few more columns, is
in `raw/applications/video/godash_logs/`, and the server's log of every
request in `raw/applications/video/<server>_caddy_access.log`.

#### Gaming

`clean/applications/gaming/<client>_client.csv` has one row per second,
measured where the stream is received.

```text
timestamp_ms,packets,lost,reordered,bitrate_kbps,frames_decoded,decode_avg_ms,decode_max_ms,net_jitter_ms,e2e_avg_ms,e2e_max_ms,e2e_jitter_ms,rtcp_jitter_ms,rtcp_loss_pct,rtcp_cumulative_lost,rtcp_got_sr
1796756007689,725,0,0,506.0,59,1.74,8.48,3.4,149.25,157.58,4.63,13.21,0.0,10,yes
```

Each row counts the packets received in that second, how many were lost or
arrived out of order, the bitrate, the frames decoded, and how long a packet
took on average to get from the server to the client (`e2e_avg_ms`). The
server's side of the stream is in `<server>_to_<client>_server.csv`.

### Routes

`clean/paths/<client>_path.csv` has one row per traceroute, from the server to
the client, the way the data travels. A new trace starts every few seconds.

```text
timestamp_ms,path,num_hops,trace_from,trace_to
1796756002357,10.0.25.1 -> 10.0.30.1 -> 10.0.69.1 -> 10.0.68.2 -> 10.0.16.1 -> 10.0.12.2,6,h_5_1,h_2_1
```

`path` lists the address that answered at each hop, and the last address is
the client. `setup/interfaces.txt` turns each address back into an interface.
When a router does
not answer, its hop is left out, so a path one hop shorter than the ones
around it is usually a lost probe, not a new route.
[Analyse a run in Python](analysis.md#one-table-across-the-layers) turns these
addresses into routers and links.

### Faults

`clean/events.csv` has one row for each thing that happened to the run, from its start and end to every step of every fault.

```text
ts_ms,event_type,details
1796755989904,run_start,duration_s=60;faults=6
...
1796756002819,link_cut_done,34<->36;downed=34:34-eth2;36:36-eth4
...
1796756016955,link_restore_done,intfs=34:34-eth2;36:36-eth4
```

Each row has a time, an event type and its details, separated by `;`. A
fault takes several rows, such as one when it is applied and one when it is
removed. To get each fault as one row with its start and end, read
`manifest.faults` in `setup/scenario_resolved.yaml`.

## raw/: what the tools printed

`raw/` has the same folders as `clean/`, holding the logs the tools wrote. They come from `tc` for the interfaces,
`ss` for the TCP connections, `traceroute` for the paths, and iperf, goDASH
and the gaming programs for the applications. The
video folder also keeps the web server's logs and the configuration of each
player. Two folders have no clean counterpart. `congestion/` holds the logs of
the extra traffic that congestion faults start, and `pids/` the process ids
dtnet used to stop the loggers.

You need `raw/` only to check a value at its source or to rebuild `clean/`
with `reconvert_logs.py`.
