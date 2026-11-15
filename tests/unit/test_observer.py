import pytest

from adaptive_qos.observer import counter_delta, delta_pair, orient_flow, parse_conntrack, parse_qdisc_backlog


ENTRY = "ipv4 2 tcp 6 431999 ESTABLISHED src=10.10.0.2 dst=203.0.113.9 sport=49152 dport=443 packets=10 bytes=9000 src=203.0.113.9 dst=10.10.0.2 sport=443 dport=49152 packets=8 bytes=7200 [ASSURED] mark=0 use=2"


def test_parse_extended_conntrack_ipv4_and_ipv6():
    rows = parse_conntrack(ENTRY + "\nipv6 2 udp 17 29 src=fd42:ad:10::3 dst=2001:db8::4 sport=53000 dport=53 packets=4 bytes=400 src=2001:db8::4 dst=fd42:ad:10::3 sport=53 dport=53000 packets=3 bytes=300")
    assert len(rows) == 2
    tcp = next(row for row in rows.values() if row["protocol"] == "tcp")
    assert (tcp["original_src"], tcp["original_dst"], tcp["upload_bytes_total"], tcp["download_bytes_total"]) == ("10.10.0.2", "203.0.113.9", 9000, 7200)
    assert tcp["state"] == "ESTABLISHED"
    assert tcp["address_family"] == 4
    udp = next(row for row in rows.values() if row["protocol"] == "udp")
    assert udp["original_src"] == "fd42:ad:10::3"
    assert udp["upload_packets_total"] == 4
    assert udp["address_family"] == 6


def test_parser_skips_unsupported_unaccounted_and_malformed_entries():
    assert parse_conntrack("ipv4 2 icmp 1 20 src=10.0.0.2 dst=203.0.113.1") == {}
    assert parse_conntrack(ENTRY.replace("packets=10 bytes=9000 ", "")) == {}
    assert parse_conntrack("malformed") == {}


def test_parser_accepts_conntrack_output_without_family_prefix():
    row = parse_conntrack("tcp 6 431999 ESTABLISHED src=10.10.0.2 dst=203.0.113.9 sport=49152 dport=443 packets=10 bytes=9000 src=203.0.113.9 dst=10.10.0.2 sport=443 dport=49152 packets=8 bytes=7200")
    flow = next(iter(row.values()))
    assert flow["state"] == "ESTABLISHED"
    assert flow["address_family"] == 4


def test_flow_identity_uses_conntrack_id_when_the_kernel_exposes_it():
    first = ENTRY + " id=101"
    second = ENTRY + " id=102"
    parsed_first = next(iter(parse_conntrack(first).values()))
    parsed_second = next(iter(parse_conntrack(second).values()))
    assert parsed_first["kernel_id"] == "101"
    assert parsed_first["flow_id"] != parsed_second["flow_id"]


def test_first_expired_and_reset_counters_are_explicitly_unavailable():
    assert counter_delta(None, 4) == (None, "first_observation")
    assert counter_delta(4, None) == (None, "flow_expired")
    assert counter_delta(8, 2) == (None, "counter_reset")
    assert delta_pair(None, parse_conntrack(ENTRY)[next(iter(parse_conntrack(ENTRY)))], "upload") == {
        "bytes_delta": None, "packets_delta": None, "unavailable_reason": "first_observation"}


def test_delta_pair_does_not_return_partial_byte_packet_measurements():
    before = {"upload_bytes_total": 100, "upload_packets_total": 5}
    after = {"upload_bytes_total": 120, "upload_packets_total": 7}
    assert delta_pair(before, after, "upload") == {"bytes_delta": 20, "packets_delta": 2, "unavailable_reason": None}


def test_reverse_initiated_flow_is_still_normalized_to_lan_upload_download():
    row = {"original_src": "203.0.113.9", "original_dst": "10.10.0.2",
           "original_sport": 443, "original_dport": 49152}
    before = {"upload_bytes_total": 1000, "upload_packets_total": 10,
              "download_bytes_total": 2000, "download_packets_total": 20}
    after = {"upload_bytes_total": 1150, "upload_packets_total": 12,
             "download_bytes_total": 2300, "download_packets_total": 24}
    oriented = orient_flow(row, before, after, "10.10.0.2")
    assert (oriented["local_ip"], oriented["local_port"], oriented["remote_ip"], oriented["remote_port"]) == (
        "10.10.0.2", 49152, "203.0.113.9", 443)
    assert oriented["upload"] == {"bytes_delta": 300, "packets_delta": 4, "unavailable_reason": None}
    assert oriented["download"] == {"bytes_delta": 150, "packets_delta": 2, "unavailable_reason": None}


def test_qdisc_backlog_reads_tc_top_level_fields_and_explicitly_handles_missing_values():
    assert parse_qdisc_backlog([{"root": True, "backlog": 8192, "qlen": 7}]) == (8192, 7)
    assert parse_qdisc_backlog([{"root": True, "stats": {"backlog": 4096, "backlog_packets": 3}}]) == (4096, 3)
    assert parse_qdisc_backlog([{"root": True, "backlog": -1, "qlen": "n/a"}]) == (None, None)
