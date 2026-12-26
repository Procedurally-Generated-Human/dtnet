#!/usr/bin/env python3
"""
gaming_client.py  –  Cloud-gaming RTP receiver, Mininet-aware.

Usage:
    python3 gaming_client.py <server_ip> <rtp_port> <rtcp_in_port> <rtcp_out_port> <ts_map_path>

    server_ip      – IP of the Mininet host running gaming_server.py
    rtp_port       – local UDP port we receive RTP on
    rtcp_in_port   – local UDP port we receive RTCP SRs from server on
    rtcp_out_port  – UDP port on the server we send RTCP RRs to
    ts_map_path    – file written by gaming_server.py mapping rtp_ts -> wall_ns

One stats line is printed to stdout every second and redirected to a .log
file by the shell wrapper in helpers.start_gaming_traffic().
"""
import sys, gi, time, struct
gi.require_version('Gst', '1.0')
from gi.repository import Gst, GLib
Gst.init(None)

if len(sys.argv) != 6:
    print(
        "Usage: gaming_client.py "
        "<server_ip> <rtp_port> <rtcp_in_port> <rtcp_out_port> <ts_map_path>",
        file=sys.stderr,
    )
    sys.exit(1)

SERVER_IP     = sys.argv[1]
RTP_PORT      = int(sys.argv[2])   # local port we receive RTP on
RTCP_IN_PORT  = int(sys.argv[3])   # local port we receive RTCP SRs on
RTCP_OUT_PORT = int(sys.argv[4])   # server port we send RTCP RRs to
TS_MAP_PATH   = sys.argv[5]

# ── Pipeline ──────────────────────────────────────────────────────────────────
pipeline  = Gst.Pipeline.new('receiver')
rtp_src   = Gst.ElementFactory.make('udpsrc',        'rtpsrc')
rtcp_src  = Gst.ElementFactory.make('udpsrc',        'rtcpsrc')
rtpbin    = Gst.ElementFactory.make('rtpbin',        'rtpbin')
depay     = Gst.ElementFactory.make('rtph264depay',  'depay')
parse     = Gst.ElementFactory.make('h264parse',     'parse')
dec       = Gst.ElementFactory.make('avdec_h264',    'dec')
convert   = Gst.ElementFactory.make('videoconvert',  'convert')
sink      = Gst.ElementFactory.make('fakesink',      'sink')
rtcp_sink = Gst.ElementFactory.make('udpsink',       'rtcpsink')

rtp_src.set_property('port', RTP_PORT)
rtp_src.set_property('caps', Gst.Caps.from_string(
    'application/x-rtp,media=video,encoding-name=H264,payload=96,clock-rate=90000'))

rtcp_src.set_property('port', RTCP_IN_PORT)
rtcp_src.set_property('caps', Gst.Caps.from_string('application/x-rtcp'))

rtcp_sink.set_property('host', SERVER_IP)
rtcp_sink.set_property('port', RTCP_OUT_PORT)
rtcp_sink.set_property('sync',  False)
rtcp_sink.set_property('async', False)

sink.set_property('sync', False)

for el in [rtp_src, rtcp_src, rtpbin, depay, parse, dec, convert, sink, rtcp_sink]:
    pipeline.add(el)

# rtp_src -> rtpbin recv_rtp_sink_0
recv_rtp_sink = rtpbin.get_request_pad('recv_rtp_sink_0')
rtp_src.get_static_pad('src').link(recv_rtp_sink)

# rtcp_src -> rtpbin recv_rtcp_sink_0
recv_rtcp_sink = rtpbin.get_request_pad('recv_rtcp_sink_0')
rtcp_src.get_static_pad('src').link(recv_rtcp_sink)

# rtpbin send_rtcp_src_0 -> rtcp_sink (RRs back to server)
send_rtcp_src = rtpbin.get_request_pad('send_rtcp_src_0')
send_rtcp_src.link(rtcp_sink.get_static_pad('sink'))

def on_pad_added(rtpbin, pad):
    if pad.get_current_caps() is None:
        return
    caps_str = pad.get_current_caps().to_string()
    if 'video' not in caps_str and 'H264' not in caps_str:
        return
    pad.link(depay.get_static_pad('sink'))
    depay.link(parse)
    parse.link(dec)
    dec.link(convert)
    convert.link(sink)

rtpbin.connect('pad-added', on_pad_added)

# ── Stats ─────────────────────────────────────────────────────────────────────
stats = {
    'packets': 0, 'frames_decoded': 0, 'rtp_bytes': 0,
    'decode_times': [], 'e2e_latencies': [],
    'arrival_intervals': [], 'last_seq': None,
    'lost': 0, 'reordered': 0,
}
rtcp_stats = {
    'jitter_rtp_ticks': 0,
    'packets_lost': 0,
    'loss_fraction': 0,
    'sr_ntp_time': None,
}
decode_enter    = {}
last_arrival_ns = None
rtp_ts_cache    = {}
rtp_ts_file_pos = 0

def read_ts_map(path, pos, cache):
    """
    Read the send times the server has appended to `path` since byte `pos`
    into `cache` ({rtp timestamp: send time, ns}) and return the new position.

    Only whole lines are taken: a line the server is still writing is left for
    the next call. Before, a read that ended inside a line consumed the first
    half, and when the cut fell right before the comma the next read began
    with ",<send time>": int("") raised, the error was swallowed and the
    position never moved again, so the client knew no send time for the rest
    of the run and reported an end-to-end delay of 0 (seen in 2 of 273 gaming
    clients). A malformed line is skipped on its own for the same reason.
    """
    try:
        with open(path, 'rb') as f:
            f.seek(pos)
            data = f.read()
    except Exception:
        return pos
    end = data.rfind(b'\n')
    if end < 0:
        return pos
    for line in data[:end].split(b'\n'):
        a, sep, b = line.partition(b',')
        if sep:
            try:
                cache[int(a)] = int(b)
            except ValueError:
                pass
    return pos + end + 1


def refresh_rtp_ts_cache():
    global rtp_ts_file_pos
    rtp_ts_file_pos = read_ts_map(TS_MAP_PATH, rtp_ts_file_pos, rtp_ts_cache)

def on_rtp_packet(pad, info):
    global last_arrival_ns
    buf = info.get_buffer()
    if not buf:
        return Gst.PadProbeReturn.OK
    now_ns = time.monotonic_ns()
    stats['packets']   += 1
    stats['rtp_bytes'] += buf.get_size()
    if last_arrival_ns is not None:
        stats['arrival_intervals'].append((now_ns - last_arrival_ns) / 1e6)
    last_arrival_ns = now_ns
    ok, mapinfo = buf.map(Gst.MapFlags.READ)
    if ok:
        data = bytes(mapinfo.data)
        buf.unmap(mapinfo)
        if len(data) >= 8:
            seq    = struct.unpack_from('>H', data, 2)[0]
            rtp_ts = struct.unpack_from('>I', data, 4)[0]
            if stats['last_seq'] is not None:
                diff = (seq - stats['last_seq']) & 0xFFFF
                if 0 < diff < 1000:
                    stats['lost'] += diff - 1
                elif diff > 32000:
                    stats['reordered'] += 1
            stats['last_seq'] = seq
            refresh_rtp_ts_cache()
            send_ns = rtp_ts_cache.get(rtp_ts)
            if send_ns:
                e2e_ms = (now_ns - send_ns) / 1e6
                if 0 < e2e_ms < 5000:
                    stats['e2e_latencies'].append(e2e_ms)
    return Gst.PadProbeReturn.OK

def on_pre_decode(pad, info):
    buf = info.get_buffer()
    if buf and buf.pts != Gst.CLOCK_TIME_NONE:
        decode_enter[buf.pts] = time.monotonic_ns()
    return Gst.PadProbeReturn.OK

def on_post_decode(pad, info):
    buf = info.get_buffer()
    if not buf:
        return Gst.PadProbeReturn.OK
    stats['frames_decoded'] += 1
    enter = decode_enter.pop(buf.pts, None)
    if enter:
        stats['decode_times'].append((time.monotonic_ns() - enter) / 1e6)
    return Gst.PadProbeReturn.OK

def on_ssrc_active(rtpbin, session_id, ssrc):
    session = rtpbin.emit('get-internal-session', session_id)   # RTPSession object (has get-source-by-ssrc)
    if not session:
        return
    source = session.emit('get-source-by-ssrc', ssrc)
    if not source:
        return
    s = source.get_property('stats')
    if not s:
        return
    rtcp_stats['jitter_rtp_ticks'] = s.get_value('jitter')       or 0
    rtcp_stats['packets_lost']     = s.get_value('packets-lost')  or 0
    rtcp_stats['loss_fraction']    = s.get_value('fractionlost')  or 0
    rtcp_stats['sr_ntp_time']      = s.get_value('have-sr')       or False

rtpbin.connect('on-ssrc-active', on_ssrc_active)

def wire_probes_on_pad_added(rtpbin, pad):
    GLib.idle_add(attach_probes)

def attach_probes():
    depay.get_static_pad('sink').add_probe(Gst.PadProbeType.BUFFER, on_rtp_packet)
    dec.get_static_pad('sink').add_probe(Gst.PadProbeType.BUFFER,   on_pre_decode)
    dec.get_static_pad('src').add_probe(Gst.PadProbeType.BUFFER,    on_post_decode)
    return False  # run once

rtpbin.connect('pad-added', wire_probes_on_pad_added)

def print_stats():
    ts        = int(time.time() * 1000)
    bitrate   = stats['rtp_bytes'] * 8 / 1000
    dec_times = stats['decode_times']
    arrivals  = stats['arrival_intervals']
    e2e       = stats['e2e_latencies']
    dec_avg  = sum(dec_times) / len(dec_times) if dec_times else 0
    dec_max  = max(dec_times, default=0)
    if len(arrivals) > 1:
        mean_a     = sum(arrivals) / len(arrivals)
        net_jitter = (sum((x - mean_a) ** 2 for x in arrivals) / len(arrivals)) ** 0.5
    else:
        net_jitter = 0
    e2e_avg    = sum(e2e) / len(e2e) if e2e else 0
    e2e_max    = max(e2e, default=0)
    e2e_jitter = sum(abs(x - e2e_avg) for x in e2e) / len(e2e) if len(e2e) > 1 else 0
    jitter_ms  = rtcp_stats['jitter_rtp_ticks'] / 90.0
    loss_pct   = rtcp_stats['loss_fraction'] / 2.56
    print(
        f"[{ts}] "
        f"pkts={stats['packets']} lost={stats['lost']} reord={stats['reordered']} "
        f"bitrate={bitrate:.0f}kbps frames={stats['frames_decoded']} "
        f"decode_avg={dec_avg:.2f}ms decode_max={dec_max:.2f}ms "
        f"net_jitter={net_jitter:.2f}ms "
        f"e2e_avg={e2e_avg:.2f}ms e2e_max={e2e_max:.2f}ms e2e_jitter={e2e_jitter:.2f}ms "
        f"| RTCP: rfc3550_jitter={jitter_ms:.2f}ms "
        f"loss={loss_pct:.1f}% "
        f"cumulative_lost={rtcp_stats['packets_lost']} "
        f"got_sr={'yes' if rtcp_stats['sr_ntp_time'] else 'waiting...'}",
        flush=True,
    )
    stats.update({'packets': 0, 'rtp_bytes': 0, 'frames_decoded': 0,
                  'lost': 0, 'reordered': 0})
    stats['decode_times'].clear()
    stats['arrival_intervals'].clear()
    stats['e2e_latencies'].clear()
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