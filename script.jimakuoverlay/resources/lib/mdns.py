"""Minimal mDNS responder so the phone can reach the companion at
http://jimaku-companion.local:8080/ instead of a raw IP address.

Answers A queries for the hostname and advertises an _http._tcp
service. This is a responder only: it does not probe for conflicts
or browse. If another device already claims the name, answers may
race; the IP address from the addon menu still works.
"""
import socket
import struct
import threading

GROUP = "224.0.0.251"
PORT = 5353
HOSTNAME = "jimaku-companion.local"
SERVICE = "_http._tcp.local"
INSTANCE = "Jimaku Companion._http._tcp.local"

TYPE_A, TYPE_PTR, TYPE_TXT, TYPE_SRV, TYPE_ANY = 1, 12, 16, 33, 255
CLASS_IN = 1
TTL = 120


def encode_name(name):
    out = b""
    for label in name.rstrip(".").split("."):
        raw = label.encode("utf-8")
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def decode_name(data, offset):
    labels = []
    jumped = False
    end = offset
    while True:
        if offset >= len(data):
            raise ValueError("name overruns packet")
        length = data[offset]
        if length == 0:
            offset += 1
            break
        if length & 0xC0 == 0xC0:
            pointer = struct.unpack(">H", data[offset:offset + 2])[0] & 0x3FFF
            if not jumped:
                end = offset + 2
            jumped = True
            offset = pointer
            continue
        offset += 1
        labels.append(data[offset:offset + length].decode("utf-8", "replace"))
        offset += length
    return ".".join(labels), (end if jumped else offset)


def parse_questions(data):
    if len(data) < 12:
        return []
    _tid, flags, qdcount = struct.unpack(">HHH", data[:6])
    if flags & 0x8000:  # a response, not a query
        return []
    questions = []
    offset = 12
    try:
        for _ in range(qdcount):
            name, offset = decode_name(data, offset)
            qtype, qclass = struct.unpack(">HH", data[offset:offset + 4])
            offset += 4
            questions.append((name.lower(), qtype, qclass))
    except Exception:
        return []
    return questions


def _record(name, rtype, rdata, cache_flush=True):
    rclass = CLASS_IN | (0x8000 if cache_flush else 0)
    return (encode_name(name) +
            struct.pack(">HHIH", rtype, rclass, TTL, len(rdata)) + rdata)


def build_response(questions, ip, port):
    answers = []
    additionals = []
    try:
        ip_bytes = socket.inet_aton(ip)
    except OSError:
        return None
    a_record = _record(HOSTNAME, TYPE_A, ip_bytes)
    srv_record = _record(
        INSTANCE, TYPE_SRV,
        struct.pack(">HHH", 0, 0, port) + encode_name(HOSTNAME))
    txt_record = _record(INSTANCE, TYPE_TXT, b"\x06path=/")
    ptr_record = _record(SERVICE, TYPE_PTR, encode_name(INSTANCE),
                         cache_flush=False)
    for name, qtype, _qclass in questions:
        if name == HOSTNAME and qtype in (TYPE_A, TYPE_ANY):
            answers.append(a_record)
        elif name == SERVICE and qtype in (TYPE_PTR, TYPE_ANY):
            answers.append(ptr_record)
            additionals += [srv_record, txt_record, a_record]
        elif name == INSTANCE.lower() and qtype in (TYPE_SRV, TYPE_TXT, TYPE_ANY):
            if qtype in (TYPE_SRV, TYPE_ANY):
                answers.append(srv_record)
                additionals.append(a_record)
            if qtype in (TYPE_TXT, TYPE_ANY):
                answers.append(txt_record)
    if not answers:
        return None
    # Deduplicate while keeping order.
    answers = list(dict.fromkeys(answers))
    additionals = [r for r in dict.fromkeys(additionals) if r not in answers]
    header = struct.pack(">HHHHHH", 0, 0x8400, 0, len(answers), 0,
                         len(additionals))
    return header + b"".join(answers + additionals)


class Responder:
    def __init__(self, ip_getter, port, log):
        self.ip_getter = ip_getter
        self.port = port
        self.log = log
        self.sock = None
        self.thread = None
        self._stop = threading.Event()

    def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except (AttributeError, OSError):
            pass
        sock.bind(("", PORT))
        membership = struct.pack(
            "4s4s", socket.inet_aton(GROUP), socket.inet_aton("0.0.0.0"))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
        sock.settimeout(1.0)
        self.sock = sock
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.log("mDNS responder up for %s" % HOSTNAME)
        self._announce()

    def _announce(self):
        packet = build_response(
            [(HOSTNAME, TYPE_A, CLASS_IN), (SERVICE, TYPE_PTR, CLASS_IN)],
            self.ip_getter(), self.port)
        if packet:
            try:
                self.sock.sendto(packet, (GROUP, PORT))
            except OSError:
                pass

    def _run(self):
        while not self._stop.is_set():
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            questions = parse_questions(data)
            if not questions:
                continue
            packet = build_response(questions, self.ip_getter(), self.port)
            if not packet:
                continue
            # QU bit (top bit of qclass) asks for a unicast reply.
            unicast = any(qclass & 0x8000 for _n, _t, qclass in questions)
            try:
                self.sock.sendto(packet, addr if unicast else (GROUP, PORT))
            except OSError:
                pass

    def stop(self):
        self._stop.set()
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        self.log("mDNS responder stopped")
