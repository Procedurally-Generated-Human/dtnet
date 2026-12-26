#!/usr/bin/env python3
"""
Checks for the data-direction handling: log converters and the mapping of a
traceroute to interfaces. Plain asserts, no Mininet.

    ./run.sh python3 -B tests/test_directions.py          (in the container: converter tests)
    python3 -B tests/test_directions.py                   (on a host with torch: also trim_snapshots)
"""
import csv
import importlib.util
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))


def load_helpers():
    """helpers.py without importing ipmininet (not needed for the converters)."""
    spec = importlib.util.spec_from_file_location("helpers", os.path.join(os.path.dirname(HERE), "helpers.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


helpers = load_helpers()
results = []


def case(fn):
    try:
        fn()
        results.append((fn.__name__, None))
    except AssertionError as e:
        results.append((fn.__name__, str(e) or "assertion failed"))
    return fn


def convert(fn, text):
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = os.path.join(tmp, "in.log"), os.path.join(tmp, "out", "out.csv")
        os.makedirs(os.path.dirname(dst))
        with open(src, "w") as f:
            f.write(text)
        n = fn(src, dst)
        if not n:
            return [], []
        with open(dst, newline="") as f:
            rd = csv.DictReader(f)
            return rd.fieldnames, list(rd)


# ── iperf: the client receives (current runs) ───────────────────────────────
RECEIVER_LOG = """\
1796692405.004104 ------------------------------------------------------------
1796692405.004200 Server listening on TCP port 5001 with pid 22786
[CLIENT h_3] 1796692422569 ON srv=192.168.25.1 t=7
1796692424.246362 [  4] local 192.168.12.1 port 5001 connected with 192.168.25.1 port 41208
1796692424.346994 [ ID] Interval            Transfer    Bandwidth       Reads   Dist(bin=16.0K)
1796692424.347094 [  4] 0.0000-0.1000 sec  14.1 KBytes  1.16 Mbits/sec  10    10:0:0:0:0:0:0:0
1796692424.470583 [  4] 0.1000-0.2000 sec  0.00 Bytes  0.00 bits/sec  0    0:0:0:0:0:0:0:0
1796692424.551018 [  4] 0.2000-0.3000 sec  4.24 KBytes   348 Kbits/sec  3    3:0:0:0:0:0:0:0
[CLIENT h_3] 1796692424600 OFF t=1
1796692424.651684 [  4] 0.3000-0.4000 sec  5.66 KBytes   463 Kbits/sec  4    4:0:0:0:0:0:0:0
1796692424.660000 [  4] 0.0000-0.4100 sec   430 KBytes   607 Kbits/sec  284    284:0:0:0:0:0:0:0
[CLIENT h_3] 1796692430601 ON srv=192.168.25.1 t=5
1796692431.900500 [  4] local 192.168.12.1 port 5001 connected with 192.168.25.1 port 49064
1796692432.001000 [  4] 0.0000-0.1000 sec   141 KBytes  11.6 Mbits/sec  50    50:0:0:0:0:0:0:0
"""


@case
def receiver_log_uses_the_connection_stamp():
    _, rows = convert(helpers.convert_iperf_client_log_to_csv, RECEIVER_LOG)
    data = [r for r in rows if r["event"] == "data"]
    # first connection was announced 1.677 s after the ON mark: reports count from the announcement
    assert data[0]["timestamp_ms"] == "1796692424246", data[0]
    assert data[1]["timestamp_ms"] == "1796692424346", data[1]
    assert float(data[0]["bandwidth_mbps"]) == 1.16 and float(data[2]["bandwidth_mbps"]) == 0.348, data[:3]


@case
def receiver_log_drops_the_connection_summary():
    _, rows = convert(helpers.convert_iperf_client_log_to_csv, RECEIVER_LOG)
    data = [r for r in rows if r["event"] == "data"]
    assert len(data) == 5, [(r["interval_start_s"], r["interval_end_s"]) for r in data]
    assert all(float(r["interval_end_s"]) - float(r["interval_start_s"]) < 0.11 for r in data)


@case
def receiver_log_report_after_off_keeps_its_connection():
    _, rows = convert(helpers.convert_iperf_client_log_to_csv, RECEIVER_LOG)
    late = [r for r in rows if r["event"] == "data" and r["interval_start_s"] == "0.3"]
    assert len(late) == 1 and late[0]["timestamp_ms"] == "1796692424546", late


@case
def receiver_log_second_connection_reuses_the_id():
    _, rows = convert(helpers.convert_iperf_client_log_to_csv, RECEIVER_LOG)
    last = [r for r in rows if r["event"] == "data"][-1]
    assert last["timestamp_ms"] == "1796692431900" and last["interval_start_s"] == "0.0", last
    marks = [(r["event"], r["timestamp_ms"]) for r in rows if r["event"] != "data"]
    assert marks == [("ON", "1796692422569"), ("OFF", "1796692424600"), ("ON", "1796692430601")], marks
    assert all(r["server_ip"] == "192.168.25.1" for r in rows)


# A connection that starts while an earlier one is still open on the receiver (lines taken from a real log): iperf
# puts it on the earlier connection's clock, fills in the intervals "before" it in one go, and adds [SUM] lines.
GROUP_LOG = """\
[CLIENT h_35] 1796692773361 ON srv=192.168.122.2 t=5
1796692776.301580 [  4] local 192.168.113.1 port 5001 connected with 192.168.122.2 port 38800
1796692776.403515 [  4] 0.0000-0.1000 sec  14.1 KBytes  1.16 Mbits/sec  5    5:0:0:0:0:0:0:0
[CLIENT h_35] 1796692778379 OFF t=1
[CLIENT h_35] 1796692779380 ON srv=192.168.122.2 t=5
1796692782.209787 [  4] 5.8000-5.9000 sec  0.00 Bytes  0.00 bits/sec  0    0:0:0:0:0:0:0:0
1796692782.270834 [  5] local 192.168.113.1 port 5001 connected with 192.168.122.2 port 49550
1796692782.270880 [  5] 0.0000-0.1000 sec  2.83 KBytes   232 Kbits/sec  1    1:0:0:0:0:0:0:0
1796692782.271115 [  5] 0.1000-0.2000 sec  0.00 Bytes  0.00 bits/sec  0    0:0:0:0:0:0:0:0
1796692782.271133 [  5] 0.2000-0.3000 sec  0.00 Bytes  0.00 bits/sec  0    0:0:0:0:0:0:0:0
1796692784.114748 [  4] 7.7000-7.8000 sec  0.00 Bytes  0.00 bits/sec  0    0:0:0:0:0:0:0:0
1796692784.114777 [  5] 7.7000-7.8000 sec  28.3 KBytes  2.32 Mbits/sec  9    9:0:0:0:0:0:0:0
1796692784.114793 [SUM] 7.7000-7.8000 sec  28.3 KBytes  2.32 Mbits/sec  9    9:0:0:0:0:0:0:0
"""


@case
def connection_counted_on_another_ones_clock_is_dated_by_its_stamps():
    _, rows = convert(helpers.convert_iperf_client_log_to_csv, GROUP_LOG)
    data = [(r["timestamp_ms"], float(r["transfer_bytes"])) for r in rows if r["event"] == "data"]
    assert ("1796692776301", 14100.0) in data                     # first connection, on its own clock
    assert ("1796692782101", 0.0) in data, data                   # its 5.8-5.9 report: 776.301 + 5.8
    assert ("1796692782170", 2830.0) in data, data                # the new connection's first bytes: when they were printed
    assert ("1796692784014", 28300.0) in data, data               # its later report: stamp minus 100 ms, not 782.27 + 7.7
    # not rows: the two filled-in empty intervals, [SUM], and the empty report of the connection that was superseded
    assert len(data) == 4, data
    assert max(int(t) for t, _ in data) < 1796692785000


# ── iperf: the client sends (runs before the direction was reversed) ────────
SENDER_LOG = """\
[CLIENT h_3] 1796238777557 ON srv=192.168.25.1 t=7
------------------------------------------------------------
Client connecting to 192.168.25.1, TCP port 5001 with pid 180626
------------------------------------------------------------
[  3] local 192.168.12.1 port 48318 connected with 192.168.25.1 port 5001 (ct=108.42 ms)
[ ID] Interval            Transfer    Bandwidth       Write/Err  Rtry     Cwnd/RTT        NetPwr
[  3] 0.0000-0.1000 sec   212 KBytes  17.4 Mbits/sec  2/0          0       14K/108392 us  20.04
[  3] 0.1000-0.2000 sec  31.1 KBytes  2.55 Mbits/sec  1/1          2       25K/95122 us  3.35
[CLIENT h_3] 1796238784577 OFF t=1
[CLIENT h_3] 1796238785580 ON srv=192.168.25.1 t=12
[  3] local 192.168.12.1 port 48332 connected with 192.168.25.1 port 5001 (ct=163.96 ms)
[  3] 0.0000-0.1000 sec   100 KBytes  8.00 Mbits/sec  2/0          0       14K/108392 us  20.04
[  3] 0.0000-1.5878 sec   264 KBytes  1.36 Mbits/sec  2/0          0       14K/108392 us  20.04
"""


@case
def old_sender_log_still_counts_from_the_on_mark():
    _, rows = convert(helpers.convert_iperf_client_log_to_csv, SENDER_LOG)
    data = [r for r in rows if r["event"] == "data"]
    assert [r["timestamp_ms"] for r in data] == ["1796238777557", "1796238777657", "1796238785580"], data
    assert float(data[0]["bandwidth_mbps"]) == 17.4 and float(data[0]["transfer_bytes"]) == 212000.0


# ── traceroute logs ─────────────────────────────────────────────────────────
PATH_LOG_NEW = """\
TIMESTAMP:1796692118877
TRACE:h_7->h_3
traceroute to 192.168.12.1 (192.168.12.1), 15 hops max, 60 byte packets
 1  192.168.25.2  342.616 ms  326.642 ms  346.573 ms
 2  * 192.168.28.2  338.583 ms *
 3  192.168.13.1  289.140 ms  285.570 ms  273.987 ms
 4  192.168.12.1  279.800 ms  272.902 ms  284.215 ms
END_SNAPSHOT
TIMESTAMP:1796692122272
TRACE:h_7->h_3
traceroute to 192.168.12.1 (192.168.12.1), 15 hops max, 60 byte packets
 1  192.168.25.2  769.346 ms  783.083 ms  794.375 ms
"""
PATH_LOG_OLD = PATH_LOG_NEW.replace("TRACE:h_7->h_3\n", "")
PATH_LOG_ABORTED = """\
TIMESTAMP:1796692804177
TRACE:h_38->h_48
traceroute to 192.168.134.2 (192.168.134.2), 15 hops max, 60 byte packets
 1  192.168.122.1  1577.368 ms
send probe: No buffer space available
END_SNAPSHOT
TIMESTAMP:1796692807756
TRACE:h_38->h_48
traceroute to 192.168.134.2 (192.168.134.2), 15 hops max, 60 byte packets
 1  192.168.122.1  1.3 ms  1.2 ms  1.1 ms
 2  192.168.134.2  2.3 ms  2.2 ms  2.1 ms
END_SNAPSHOT
"""


@case
def trace_that_traceroute_gave_up_on_is_not_a_path():
    _, rows = convert(helpers.convert_path_log_to_csv, PATH_LOG_ABORTED)
    assert [r["timestamp_ms"] for r in rows] == ["1796692807756"], rows
    assert rows[0]["num_hops"] == "2"


@case
def path_log_with_trace_ends_gets_the_two_columns():
    fields, rows = convert(helpers.convert_path_log_to_csv, PATH_LOG_NEW)
    assert fields == ["timestamp_ms", "path", "num_hops", "trace_from", "trace_to"], fields
    assert len(rows) == 1, rows                     # the trace cut off by the end of the run is dropped
    assert rows[0]["path"] == "192.168.25.2 -> 192.168.28.2 -> 192.168.13.1 -> 192.168.12.1"
    assert (rows[0]["trace_from"], rows[0]["trace_to"]) == ("h_7", "h_3")


@case
def path_log_without_trace_ends_keeps_three_columns():
    fields, rows = convert(helpers.convert_path_log_to_csv, PATH_LOG_OLD)
    assert fields == ["timestamp_ms", "path", "num_hops"], fields
    assert len(rows) == 1 and rows[0]["num_hops"] == "4"


# ── tc log: one sample of a router interface with CoDel, one of a host interface (from real logs) ──
TC_CODEL_LOG = """\
1797360478795
qdisc htb 5: root refcnt 21 r2q 10 default 0x1 direct_packets_stat 0 ver 3.17 direct_qlen 1000
 Sent 47350224 bytes 51861 pkt (dropped 1429, overlimits 30063 requeues 0)
 backlog 111535b 70p requeues 0
qdisc netem 30: parent 5:2 limit 100 delay 2.0ms
 Sent 48344 bytes 528 pkt (dropped 7, overlimits 0 requeues 0)
 backlog 0b 0p requeues 0
qdisc netem 10: parent 5:1 limit 1000 delay 2.0ms
 Sent 47266028 bytes 51135 pkt (dropped 1429, overlimits 0 requeues 0)
 backlog 111535b 70p requeues 0
qdisc codel 20: parent 10:1 limit 1000p target 5.0ms interval 100.0ms
 Sent 47266028 bytes 51135 pkt (dropped 1429, overlimits 0 requeues 0)
 backlog 108441b 68p requeues 0
  count 60 lastcount 15 ldelay 78.8ms dropping drop_next 10.1ms
  maxpacket 3028 ecn_mark 0 drop_overlimit 0
class htb 5:1 root leaf 10: prio 0 quantum 125000 rate 10Mbit ceil 10Mbit linklayer ethernet burst 15Kb/1 mpu 0b cburst 1600b/1 mpu 0b level 0
 Sent 47301880 bytes 51333 pkt (dropped 0, overlimits 30063 requeues 0)
 backlog 111535b 70p requeues 0
 lended: 36263 borrowed: 0 giants: 0
 tokens: 134157 ctokens: -37843

class htb 5:2 root leaf 30: prio 0 quantum 6400 rate 512Kbit ceil 10Mbit linklayer ethernet burst 1600b/1 mpu 0b cburst 1600b/1 mpu 0b level 0
 Sent 48344 bytes 528 pkt (dropped 7, overlimits 0 requeues 0)
 backlog 0b 0p requeues 0
"""

TC_HOST_LOG = """\
1797360478973
qdisc htb 5: root refcnt 21 r2q 10 default 0x1 direct_packets_stat 0 ver 3.17 direct_qlen 1000
 Sent 556789 bytes 7962 pkt (dropped 12, overlimits 0 requeues 0)
 backlog 0b 0p requeues 0
qdisc netem 10: parent 5:1 limit 1000 delay 3.0ms
 Sent 556789 bytes 7962 pkt (dropped 12, overlimits 0 requeues 0)
 backlog 0b 0p requeues 0
class htb 5:1 root leaf 10: prio 0 quantum 200000 rate 20Mbit ceil 20Mbit linklayer ethernet burst 15Kb/1 mpu 0b cburst 1600b/1 mpu 0b level 0
 Sent 556789 bytes 7962 pkt (dropped 12, overlimits 0 requeues 0)
 backlog 0b 0p requeues 0
"""


@case
def tc_log_counts_the_drops_of_the_aqm():
    # CoDel dropped 1429; the htb class saw none of them, and the OSPF class dropped 7 of its own
    _, rows = convert(helpers.convert_tc_log_to_csv, TC_CODEL_LOG)
    assert len(rows) == 1 and rows[0]["dropped_packets"] == "1429", rows
    assert rows[0]["sent_packets"] == "51333" and rows[0]["backlog_packets"] == "70", rows
    assert rows[0]["aqm"] == "codel" and float(rows[0]["rate_mbps"]) == 10.0, rows


@case
def tc_log_of_a_host_interface_keeps_its_drops():
    _, rows = convert(helpers.convert_tc_log_to_csv, TC_HOST_LOG)
    assert len(rows) == 1 and rows[0]["dropped_packets"] == "12" and rows[0]["sent_packets"] == "7962", rows


# ── trim_snapshots: a trace -> the egress interfaces along it ───────────────
try:
    import trim_snapshots as T
except Exception as e:                              # no torch in the emulator image
    T = None
    print(f"(trim_snapshots not importable here: {type(e).__name__}; its tests are skipped)")

if T is not None:
    # h_7 - 7 - 17 - 3 - h_3, and 7 - 11 - 3 as a second way round
    PAIRS = [("h_7-eth0", "7-eth0"), ("7-eth1", "17-eth0"), ("17-eth1", "3-eth1"), ("3-eth0", "h_3-eth0"),
             ("7-eth2", "11-eth0"), ("11-eth1", "3-eth2")]
    CP = {}
    for a, b in PAIRS:
        CP[a], CP[b] = b, a
    IP = {"192.168.25.1": "h_7-eth0", "192.168.25.2": "7-eth0", "192.168.28.1": "7-eth1", "192.168.28.2": "17-eth0",
          "192.168.13.2": "17-eth1", "192.168.13.1": "3-eth1", "192.168.12.2": "3-eth0", "192.168.12.1": "h_3-eth0",
          "192.168.30.1": "7-eth2", "192.168.30.2": "11-eth0", "192.168.31.1": "11-eth1", "192.168.31.2": "3-eth2"}
    EG = T.egress_table(CP)

    @case
    def trace_from_the_server_gives_the_egress_queues_in_order():
        got = T.trace_to_interfaces(["192.168.25.2", "192.168.28.2", "192.168.13.1", "192.168.12.1"], "h_7", IP, EG)
        assert got == ["h_7-eth0", "7-eth1", "17-eth1", "3-eth0"], got

    @case
    def hop_address_on_another_link_of_the_router_changes_nothing():
        # router 3 answers from its interface towards 11 (its own route back to the server), not from the one
        # the probe came in on: the hop still only says "router 3"
        got = T.trace_to_interfaces(["192.168.25.2", "192.168.28.2", "192.168.31.2", "192.168.12.1"], "h_7", IP, EG)
        assert got == ["h_7-eth0", "7-eth1", "17-eth1", "3-eth0"], got

    @case
    def unanswered_hop_leaves_a_gap_not_a_wrong_link():
        got = T.trace_to_interfaces(["192.168.25.2", "192.168.13.1", "192.168.12.1"], "h_7", IP, EG)   # router 17 missing
        assert got == ["h_7-eth0", "3-eth0"], got

    @case
    def unknown_address_is_skipped():
        got = T.trace_to_interfaces(["192.168.25.2", "10.9.9.9", "192.168.13.1", "192.168.12.1"], "h_7", IP, EG)
        assert got == ["h_7-eth0", "3-eth0"], got

    @case
    def trace_from_a_client_resolves_the_same_way():
        got = T.trace_to_interfaces(["192.168.12.2", "192.168.13.2", "192.168.28.1", "192.168.25.1"], "h_3", IP, EG)
        assert got == ["h_3-eth0", "3-eth1", "17-eth0", "7-eth0"], got


if __name__ == "__main__":
    for name, err in results:
        print(f"  {'ok  ' if err is None else 'FAIL'} {name}" + (f"\n       {err}" if err else ""))
    bad = sum(1 for _, e in results if e)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    sys.exit(1 if bad else 0)
