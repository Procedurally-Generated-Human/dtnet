---
description: "The three kinds of traffic dtnet runs, what each one records, and how to set them: bulk downloads, adaptive video, gaming and TCP congestion control."
---

# Traffic

dtnet runs three kinds of traffic between its hosts, all with real applications. They are bulk downloads, adaptive video with two kinds of client, and gaming, which is real-time video that mimics cloud gaming. This page explains what each one does, what
it records, and the settings you can change. In every application the server
sends the data and the client receives it.

| Client type | Application | Software | Protocol |
|---|---|---|---|
| `iperf` | Bulk downloads | [iperf 2](https://iperf2.sourceforge.io) | TCP |
| `vod` | Video on demand | [goDASH](https://github.com/uccmisl/godash) player, [Caddy](https://caddyserver.com) web server | HTTP/2 over TLS |
| `lll` | Low-latency live video | the same as `vod` | the same as `vod` |
| `gaming` | Real-time video (gaming) | [GStreamer](https://gstreamer.freedesktop.org) | RTP over UDP |

How many clients of each type a run has is set on the [Hosts](hosts.md) page.
To see each application at work, open the
[first run in the viewer](../viewer/app/index.html#first-run) and click a
client. What each one logs is explained in
[The run folder](../data/run-folder.md#applications).

## Bulk downloads

A bulk client downloads, pauses, and downloads again for the whole run. Each
download is a new TCP connection that sends as fast as TCP allows. This is
the background traffic that fills the links.

Each bulk client logs the rate it received every 0.1 s and when each download
started and stopped ([log](../data/run-folder.md#bulk-downloads)).

Each download and each pause lasts a random time, drawn from a range you set
in the scenario file:

```yaml
applications:
  iperf:
    on_s:  [10, 30]           # a download lasts 10 to 30 s
    off_s: [2, 5]             # then the client pauses 2 to 5 s
```

| Setting under `applications.iperf` | Default | Meaning |
|---|---|---|
| `on_s` | `[5, 15]` | How long a download lasts, in whole seconds |
| `off_s` | `[1, 2]` | How long a pause lasts, in whole seconds |
| `start_jitter_s` | `2` | Clients start one after another, each 0 to this many seconds after the last |
| `port` | `5001` | The port the clients listen on. Not 5201 if the run can have a congestion fault |

## Video

A video client is a headless player: it plays one video from its server the
way a streaming app does, without a screen. It downloads the video in segments of a few seconds and picks the quality of
each segment from how fast the last ones arrived. The algorithm that picks it
is the ABR (adaptive bitrate) algorithm. `vod` (video on demand) clients play
4 s segments with a buffer of up to 60 s. `lll` (low-latency live) clients
play 2 s segments with a buffer of only 6 s, so they stall far more easily.
Both play pre-encoded video.

The player logs one row per segment, with its download time, the quality it
chose, any stall and the buffer level ([log](../data/run-folder.md#video)).

```yaml
applications:
  video:
    vod: {abr: [conventional, bba], max_buffer_s: 30}
    lll: {abr: arbiter}
```

| Setting under `applications.video.vod` or `.lll` | `vod` | `lll` | Meaning |
|---|---|---|---|
| `abr` | `conventional` | `conventional` | The ABR algorithm: `conventional`, `elastic`, `progressive`, `logistic`, `arbiter`, `bba` or `lol` |
| `max_buffer_s` | `60` | `6` | The largest buffer, in seconds |
| `content` | `tos` | `bbb` | The video: `tos` is Tears of Steel, in 4 s segments, `bbb` Big Buck Bunny, in 2 s segments |
| `stream_duration_s` | `200` | `200` | Seconds of video to play. Longer than the default run, so the video lasts the whole run |

`abr` and `max_buffer_s` can be one value, a list to pick from for each
client, `random`, or a value per client, such as
`{default: conventional, h_7_1: arbiter}`. The videos come from the
[UCC MISL 4K DASH dataset](http://cs1dev.ucc.ie/misl/4K_non_copyright_dataset/), without sound, played at up to 1080p: from 236 kbit/s to
4283 kbit/s for Tears of Steel.

## Gaming

Gaming traffic is real-time video that mimics the downlink of cloud gaming.
The server encodes a 720p test pattern of a moving ball at 60 frames per
second with x264 and sends it over RTP and UDP, at about 0.5 Mbit/s. The
client has no buffer to absorb a disturbance, and the sender does not adapt
its rate, so loss and delay in the network show up directly at the client.

The client logs the packets, losses, bitrate and delay of each second, and
the server its side of the stream ([log](../data/run-folder.md#gaming)).

The only setting is `applications.gaming.base_port`, by default `5100`. Each
session uses three ports from there, the next one ten higher.

## TCP congestion control

Each host gets a TCP congestion control algorithm:

```yaml
transport:
  cc: random                  # cubic, bbr or reno, per host (the default)
  # cc: bbr                   # every host
  # cc: [cubic, bbr]          # one of the two, per host
  # cc: {default: cubic, h_4_1: bbr}    # per host
```

What counts is the algorithm of the side that sends, and that is the server.
For bulk downloads, the server uses the client's algorithm for each
connection, so the client's value decides. For video, the server's value
decides and the client's has no effect. Gaming uses UDP, so none applies.

The server's TCP log, `clean/transport/<server>.csv`, shows the algorithm of
each connection. Here two bulk clients drew `cubic` and `bbr`:

```text
timestamp_ms,local_ip,remote_ip,remote_port,cc
1797135125749,10.0.10.2,10.0.4.2,5001,cubic
1797135127820,10.0.10.2,10.0.32.2,5001,bbr
```

To compare two algorithms for video, use two video servers with different
algorithms and assign the clients between them. Here four clients stream
with `cubic` and four with `bbr`:

```yaml
topology: gabriel/15/0
hosts:
  servers: {iperf: 1, video: [2, 9], gaming: 0}    # video servers h_2_1 and h_9_1
  clients: {iperf: 4, vod: [0, 4, 6, 11, 13, 14, 7, 10], lll: 0, gaming: 0}
  server_of:
    h_0_1: h_2_1
    h_4_1: h_2_1
    h_6_1: h_2_1
    h_11_1: h_2_1
    vod: h_9_1                                     # the other four
transport:
  cc: {default: cubic, h_9_1: bbr}
```

The servers and clients are placed by hand so the file can name them
([Hosts](hosts.md#fixed-random-or-placed-by-hand)).

## When traffic starts

Traffic starts before the run does: a client can begin its first download
several seconds before the `run_start` event. Clients start one after
another, so with many clients the last one starts well after the first. Keep
the rows between `run_start` and `run_end` in `clean/events.csv`.
