#!/usr/bin/env python3
"""
gaming_server.py  –  Cloud-gaming RTP sender, Mininet-aware.

Usage:
    python3 gaming_server.py <client_ip> <rtp_port> <rtcp_out_port> <rtcp_in_port> <ts_map_path>

    client_ip      – IP of the Mininet host running gaming_client.py
    rtp_port       – UDP port the client will receive RTP on
    rtcp_out_port  – UDP port on the client that receives our RTCP SRs
    rtcp_in_port   – local UDP port we listen on for RTCP RRs from client
    ts_map_path    – file we write rtp_timestamp,wall_ns pairs into
                     (read by gaming_client.py for end-to-end latency)

One stats line is printed to stdout every second and redirected to a .log
file by the shell wrapper in helpers.start_gaming_traffic().
"""
import sys, gi, time, struct
gi.require_version('Gst', '1.0')
from gi.repository import Gst, GLib
Gst.init(None)

if len(sys.argv) != 6:
    print(
        "Usage: gaming_server.py "
        "<client_ip> <rtp_port> <rtcp_out_port> <rtcp_in_port> <ts_map_path>",
        file=sys.stderr,
    )
    sys.exit(1)

CLIENT_IP     = sys.argv[1]
RTP_PORT      = int(sys.argv[2])
RTCP_OUT_PORT = int(sys.argv[3])   # we send RTCP SRs to client here
RTCP_IN_PORT  = int(sys.argv[4])   # we receive RTCP RRs from client here
TS_MAP_PATH   = sys.argv[5]

# ── Pipeline ──────────────────────────────────────────────────────────────────
pipeline  = Gst.Pipeline.new('sender')
src       = Gst.ElementFactory.make('videotestsrc', 'src')
capsf     = Gst.ElementFactory.make('capsfilter',   'capsf')
convert   = Gst.ElementFactory.make('videoconvert', 'convert')
enc       = Gst.ElementFactory.make('x264enc',      'enc')
capsf2    = Gst.ElementFactory.make('capsfilter',   'capsf2')
pay       = Gst.ElementFactory.make('rtph264pay',   'pay')
rtpbin    = Gst.ElementFactory.make('rtpbin',       'rtpbin')
rtp_sink  = Gst.ElementFactory.make('udpsink',      'rtpsink')
rtcp_sink = Gst.ElementFactory.make('udpsink',      'rtcpsink')
rtcp_src  = Gst.ElementFactory.make('udpsrc',       'rtcpsrc')

caps1 = Gst.Caps.from_string('video/x-raw,width=1280,height=720,framerate=60/1')
capsf.set_property('caps', caps1)
caps2 = Gst.Caps.from_string('video/x-h264,profile=baseline')
capsf2.set_property('caps', caps2)

src.set_property('is-live', True)
src.set_property('pattern', 18)        # ball pattern
enc.set_property('tune', 'zerolatency')
enc.set_property('bitrate', 5000)
enc.set_property('speed-preset', 1)   # ultrafast
enc.set_property('key-int-max', 60)

pay.set_property('config-interval', 1)
pay.set_property('pt', 96)

rtp_sink.set_property('host', CLIENT_IP)
rtp_sink.set_property('port', RTP_PORT)

rtcp_sink.set_property('host', CLIENT_IP)
rtcp_sink.set_property('port', RTCP_OUT_PORT)
rtcp_sink.set_property('sync',  False)
rtcp_sink.set_property('async', False)

rtcp_src.set_property('port', RTCP_IN_PORT)
rtcp_src.set_property('caps', Gst.Caps.from_string('application/x-rtcp'))

for el in [src, capsf, convert, enc, capsf2, pay, rtpbin,
           rtp_sink, rtcp_sink, rtcp_src]:
    pipeline.add(el)

src.link(capsf)
capsf.link(convert)
convert.link(enc)
enc.link(capsf2)
capsf2.link(pay)

send_rtp_sink = rtpbin.get_request_pad('send_rtp_sink_0')
pay.get_static_pad('src').link(send_rtp_sink)

rtpbin.get_static_pad('send_rtp_src_0').link(rtp_sink.get_static_pad('sink'))

send_rtcp_src = rtpbin.get_request_pad('send_rtcp_src_0')
send_rtcp_src.link(rtcp_sink.get_static_pad('sink'))

recv_rtcp_sink = rtpbin.get_request_pad('recv_rtcp_sink_0')
rtcp_src.get_static_pad('src').link(recv_rtcp_sink)

# ── Stats ─────────────────────────────────────────────────────────────────────
stats = {
    'frames': 0, 'keyframes': 0, 'packets': 0, 'rtp_bytes': 0,
    'encode_times': [], 'au_sizes': [], 'frame_intervals': [],
}
rtcp_stats = {
    'rtt_ms': None, 'loss_fraction': 0,
    'cumulative_lost': 0, 'remote_jitter': 0,
}
frame_counter   = 0
encode_enter    = {}
last_frame_wall = None

# Initialise the ts-map file for this session
open(TS_MAP_PATH, 'w').close()

def on_enc_sink(pad, info):
    global frame_counter
    buf = info.get_buffer()
    if buf:
        frame_counter += 1
        encode_enter[frame_counter] = time.monotonic_ns()
    return Gst.PadProbeReturn.OK

def on_enc_src(pad, info):
    global last_frame_wall
    buf = info.get_buffer()
    if not buf:
        return Gst.PadProbeReturn.OK
    now_ns = time.monotonic_ns()
    stats['frames'] += 1
    stats['au_sizes'].append(buf.get_size())
    if not buf.has_flags(Gst.BufferFlags.DELTA_UNIT):
        stats['keyframes'] += 1
    if last_frame_wall is not None:
        stats['frame_intervals'].append((now_ns - last_frame_wall) / 1e6)
    last_frame_wall = now_ns
    if encode_enter:
        k = min(encode_enter.keys())
        stats['encode_times'].append((now_ns - encode_enter.pop(k)) / 1e6)
    return Gst.PadProbeReturn.OK

def on_pay_src(pad, info):
    buf = info.get_buffer()
    if buf:
        stats['packets']   += 1
        stats['rtp_bytes'] += buf.get_size()
        ok, mapinfo = buf.map(Gst.MapFlags.READ)
        if ok:
            data = bytes(mapinfo.data)
            buf.unmap(mapinfo)
            if len(data) >= 8:
                rtp_ts  = struct.unpack_from('>I', data, 4)[0]
                wall_ns = time.monotonic_ns()
                try:
                    with open(TS_MAP_PATH, 'a') as f:
                        f.write(f"{rtp_ts},{wall_ns}\n")
                except Exception:
                    pass
    return Gst.PadProbeReturn.OK

def on_rtcp_stats(rtpbin, ssrc, *args):
    session = rtpbin.emit('get-internal-session', 0)
    if not session:
        return
    source = session.emit('get-source-by-ssrc', ssrc)
    if not source:
        return
    s = source.get_property('stats')
    if not s:
        return
    rtcp_stats['loss_fraction']   = s.get_value('rb-fractionlost') or 0
    rtcp_stats['cumulative_lost'] = s.get_value('rb-packetslost')  or 0
    rtcp_stats['remote_jitter']   = s.get_value('rb-jitter')       or 0
    rtt_ns = s.get_value('rb-round-trip') or 0
    rtcp_stats['rtt_ms'] = rtt_ns / 1e6 if rtt_ns else None

rtpbin.connect('on-ssrc-active', on_rtcp_stats)
enc.get_static_pad('sink').add_probe(Gst.PadProbeType.BUFFER, on_enc_sink)
enc.get_static_pad('src').add_probe(Gst.PadProbeType.BUFFER,  on_enc_src)
pay.get_static_pad('src').add_probe(Gst.PadProbeType.BUFFER,  on_pay_src)

def print_stats():
    ts        = int(time.time() * 1000)
    bitrate   = stats['rtp_bytes'] * 8 / 1000
    enc_times = stats['encode_times']
    intervals = stats['frame_intervals']
    au_sizes  = stats['au_sizes']
    enc_avg  = sum(enc_times) / len(enc_times) if enc_times else 0
    enc_max  = max(enc_times, default=0)
    au_avg   = sum(au_sizes)  / len(au_sizes)  if au_sizes  else 0
    if len(intervals) > 1:
        mean_i = sum(intervals) / len(intervals)
        jitter = (sum((x - mean_i) ** 2 for x in intervals) / len(intervals)) ** 0.5
    else:
        jitter = 0
    rtt_str  = f"{rtcp_stats['rtt_ms']:.3f}ms" if rtcp_stats['rtt_ms'] else "waiting..."
    loss_pct = rtcp_stats['loss_fraction'] / 2.56
    print(
        f"[{ts}] "
        f"frames={stats['frames']} kf={stats['keyframes']} "
        f"pkts={stats['packets']} bitrate={bitrate:.0f}kbps "
        f"encode_avg={enc_avg:.2f}ms encode_max={enc_max:.2f}ms "
        f"frame_jitter={jitter:.2f}ms "
        f"au_avg={au_avg:.0f}B "
        f"| RTCP: rtt={rtt_str} loss={loss_pct:.1f}% "
        f"remote_jitter={rtcp_stats['remote_jitter']} "
        f"cumulative_lost={rtcp_stats['cumulative_lost']}",
        flush=True,
    )
    stats.update({'frames': 0, 'keyframes': 0, 'packets': 0, 'rtp_bytes': 0})
    stats['encode_times'].clear()
    stats['au_sizes'].clear()
    stats['frame_intervals'].clear()
    return True  # keep GLib timer alive

pipeline.set_state(Gst.State.PLAYING)
GLib.timeout_add_seconds(1, print_stats)
loop = GLib.MainLoop()
try:
    loop.run()
except KeyboardInterrupt:
    pass
finally:
    pipeline.set_state(Gst.State.NULL)