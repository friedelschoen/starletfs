#!/usr/bin/env python3
"""MINI IPC v1 integration test over ironic PPC HLE (exclusive client).
Run with a freshly booted MINI/StarletFS in its IPC mainloop.
No firmware patches, IOS requests, or physical hardware writes required.
"""
import argparse
from collections import defaultdict, deque
from dataclasses import dataclass
import random
import statistics
import struct
import sys
import time

import ironic_test

PPCMSG, PPCCTRL, ARMMSG, ARMCTRL = range(0x0D000000, 0x0D000010, 4)
INFO_PTR = 0x13FFFFFC
FAST, SLOW = 0x01000000, 0
PING, GETVERS, READ32 = 0, 2, 0x103
ENTRY = 32


def require(condition, message):
    if not condition:
        raise AssertionError(message)


@dataclass(frozen=True)
class Request:
    code: int
    tag: int
    args: tuple = ()
    expected: int | None = None

    def pack(self):
        return struct.pack('>8I', self.code, self.tag,
                           *(self.args + (0,) * (6 - len(self.args))))


class Transport:
    def __init__(self, sock, timeout, poll):
        self.sock, self.timeout, self.poll = sock, timeout, poll
        self.sent = self.received = self.bells = 0
        self.in_wraps = self.out_wraps = 0
        self.next_tag = 0x10000000
        self.pending = {}
        self.order = defaultdict(deque)
        self.latencies = []
        ptr = struct.unpack('>I', self.memread(INFO_PTR, 4))[0]
        require(0x10000000 <= ptr <= 0x14000000 - 24, f'invalid IPC header: {ptr:#x}')
        self.ptr = ptr
        magic, version, boundary, self.inq, self.ni, self.outq, self.no = struct.unpack(
            '>3sB5I', self.memread(ptr, 24))
        require((magic, version) == (b'IPC', 1), 'not MINI IPC v1')
        require(0x10000000 <= boundary < 0x14000000, 'invalid MEM2 boundary')
        for base, n in [(self.inq, self.ni), (self.outq, self.no)]:
            require(2 <= n <= 1024 and n & (n-1) == 0, 'invalid ring size')
            require(base % ENTRY == 0 and boundary <= base and base + n*ENTRY <= 0x14000000,
                    'invalid queue address')
        require(self.inq+self.ni*ENTRY <= self.outq or self.outq+self.no*ENTRY <= self.inq,
                'queues overlap')
        for base, n in [(self.inq, self.ni), (self.outq, self.no)]:
            require(base+n*ENTRY <= ptr or ptr+24 <= base, 'queue overlaps header')
            require(base+n*ENTRY <= INFO_PTR or INFO_PTR+4 <= base, 'queue overlaps info pointer')
        p = self.r32(PPCMSG)
        self.it, self.oh = p & 0xffff, p >> 16
        self.initial_it, self.initial_oh = self.it, self.oh
        ih, ot = self.indices()
        require((ih, ot) == (self.it, self.oh), 'queues not empty: restart firmware; do not reset indices manually')
        require(self.r32(ARMCTRL) & 0x10, 'Starlet incoming IPC interrupt disabled')
        require(not self.r32(PPCCTRL) & 0x04, 'stale response doorbell: restart firmware')
        print(f'IPC v1 @ {ptr:#010x}; IN={self.inq:#010x}/{self.ni}, OUT={self.outq:#010x}/{self.no}', flush=True)

    def r32(self, addr):
        return struct.unpack('>I', self.sock.send_ppc_read32(addr))[0]

    def w32(self, addr, value):
        self.sock.send_ppc_write32(addr, value)

    def memread(self, addr, n):
        data = self.sock.send_guestread(addr, n)
        require(len(data) == n, f'short memory read at {addr:#x}')
        return data

    def indices(self):
        a = self.r32(ARMMSG)
        ih, ot = a >> 16, a & 0xffff
        require(0 <= self.it < self.ni and 0 <= self.oh < self.no and ih < self.ni and ot < self.no,
                f'indices outside ring: PPC={self.it:#x}/{self.oh:#x}, ARM={a:#010x}')
        return ih, ot

    def wait(self, pred, label):
        deadline = time.monotonic() + self.timeout
        while True:
            if pred():
                return
            if time.monotonic() >= deadline:
                raise TimeoutError(label)
            time.sleep(self.poll)

    def publish(self):
        self.w32(PPCMSG, self.oh << 16 | self.it)

    def bell(self):
        self.w32(PPCCTRL, 1)
        self.bells += 1

    def request(self, code, args=(), expected=None):
        tag = self.next_tag
        self.next_tag += 1
        require(tag <= 0xffffffff, 'tag exhausted')
        return Request(code, tag, tuple(args), expected)

    def ping(self, fast=True):
        return self.request((FAST if fast else SLOW) | PING)

    def submit(self, requests, notify=True):
        requests = list(requests)
        ih, _ = self.indices()
        free = (ih-self.it-1) % self.ni
        require(len(requests) <= free, f'input ring full: {free} free, {len(requests)} requested')
        # Never allow more outstanding work than both bounded firmware queues can handle.
        require(len(self.pending)+len(requests) <= min(self.ni, self.no), 'test window too large')
        now = time.monotonic()
        for req in requests:
            require(req.tag not in self.pending, 'duplicate outgoing tag')
            self.sock.send_guestwrite(self.inq+self.it*ENTRY, req.pack())
            self.pending[req.tag] = (req, now)
            self.order[bool(req.code & FAST)].append(req.tag)
            self.it = (self.it+1) % self.ni
            self.in_wraps += self.it == 0
            self.sent += 1
        if requests:
            self.publish()
            if notify:
                self.bell()

    def available(self):
        return (self.indices()[1]-self.oh) % self.no

    def consume(self, limit=None):
        count = self.available()
        if limit is not None:
            count = min(count, limit)
        result = []
        for _ in range(count):
            code, tag, *args = struct.unpack('>8I', self.memread(self.outq+self.oh*ENTRY, ENTRY))
            require(tag in self.pending, f'unexpected/duplicate response tag {tag:#x}')
            req, start = self.pending.pop(tag)
            require(code == req.code, f'tag {tag:#x}: code {code:#x} != {req.code:#x}')
            q = self.order[bool(code & FAST)]
            require(q and q[0] == tag, f'FIFO violation for tag {tag:#x}')
            q.popleft()
            if req.expected is not None:
                require(args[0] == req.expected, f'tag {tag:#x}: payload {args[0]:#x} != {req.expected:#x}')
            # MINI leaves unused response arguments untouched; do not assert zero padding.
            self.latencies.append(time.monotonic()-start)
            self.oh = (self.oh+1) % self.no
            self.out_wraps += self.oh == 0
            self.received += 1
            result.append((code, tag, args))
        if count:
            self.publish()  # release consumed slots, including while ARM is blocked in ipc_post
        return result

    def drain(self):
        results = []
        deadline = time.monotonic() + self.timeout
        while self.pending:
            batch = self.consume()
            if batch:
                results.extend(batch)
                deadline = time.monotonic() + self.timeout
            else:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f'no response; pending tags: {[hex(t) for t in self.pending]}')
                time.sleep(self.poll)
        self.quiesce()
        return results

    def quiesce(self):
        require(not self.pending, 'quiesce with pending requests')
        self.wait(lambda: self.indices()[0] == self.it and not (self.r32(ARMCTRL) & 4),
                  'ARM did not consume/acknowledge request doorbell')
        require(self.available() == 0, 'unexpected extra response')
        # Ack only when no legitimate responses are still in flight.
        self.w32(PPCCTRL, 4)
        self.wait(lambda: not (self.r32(PPCCTRL) & 4), 'response doorbell did not clear')
        require(self.available() == 0, 'unexpected response after acknowledgement')
        require(self.r32(ARMCTRL) & 0x10, 'ARM disabled incoming IPC interrupt')
        require(self.r32(PPCMSG) == (self.oh << 16 | self.it), 'PPC index mismatch')

    def exchange(self, requests):
        self.submit(requests)
        return self.drain()

    def diagnostic(self):
        return (f'sent={self.sent}, received={self.received}, pending={len(self.pending)}, '
                f'local in_tail={self.it}, out_head={self.oh}')


def run_tests(t, args):
    rng = random.Random(args.seed)
    cap = min(t.ni, t.no)-1
    require(cap >= 2, 'test requires at least three queue slots')

    def test(name, fn):
        start = time.monotonic()
        fn()
        print(f'PASS {name:<36} {time.monotonic()-start:8.3f}s', flush=True)

    def single(fast):
        t.submit([t.ping(fast)])
        t.wait(lambda: t.available() == 1, 'single response missing')
        require(t.r32(PPCCTRL) & 4, 'response published without Y1 doorbell')
        t.drain()

    def version():
        r = t.request(SLOW | GETVERS, expected=args.expect_version)
        result = t.exchange([r])[0][2][0]
        print(f'  reported MINI version: {result >> 16}.{result & 0xffff}', flush=True)

    def payload():
        # Known read-only address, previously read via the PPC HLE interface.
        t.exchange([t.request(FAST | READ32, (INFO_PTR,), t.ptr)])

    def deferred():
        # Publish one entry but do not notify. Idle IRQ traffic must not consume it.
        old = t.indices()
        t.submit([t.ping()], notify=False)
        end = time.monotonic() + args.hold
        while time.monotonic() < end:
            require(t.indices() == old, 'request processed without doorbell')
            time.sleep(t.poll)
        t.bell()
        t.drain()

    def burst(fast):
        t.submit([t.ping(fast) for _ in range(cap)])
        t.wait(lambda: t.available() == cap, 'burst response queue did not fill')
        t.wait(lambda: t.indices()[0] == t.it, 'burst input not consumed')
        require(t.r32(PPCCTRL) & 4, 'burst response doorbell missing')
        t.drain()

    def pressure():
        # Fill response queue to its true capacity; leave one more request outstanding.
        require(t.no <= t.ni, 'backpressure scenario assumes response ring <= request ring')
        t.submit([t.ping() for _ in range(t.no-1)])
        t.wait(lambda: t.available() == t.no-1, 'response ring did not fill')
        t.wait(lambda: t.indices()[0] == t.it, 'initial requests not consumed')
        t.submit([t.ping()])
        end = time.monotonic() + args.hold
        while time.monotonic() < end:
            require(t.available() == t.no-1, 'full response ring overwritten')
            time.sleep(t.poll)
        require(len(t.consume(1)) == 1, 'could not release one response slot')
        t.wait(lambda: t.indices()[0] == t.it and t.available() == t.no-1,
               'blocked producer did not resume after releasing a slot')
        t.drain()

    def repeat_bell():
        t.submit([t.ping() for _ in range(min(4, cap))])
        for _ in range(5):
            t.bell()
        t.drain()
        end = time.monotonic() + args.hold
        while time.monotonic() < end:
            require(t.available() == 0, 'duplicate response after repeated doorbells')
            time.sleep(t.poll)
        t.quiesce()

    def stress():
        # Bounded batches: keep slow queue below its 127-entry usable capacity.
        remaining = args.count
        while remaining:
            n = min(remaining, rng.randint(1, cap))
            t.submit([t.ping(bool(rng.getrandbits(1))) for _ in range(n)])
            # Drain in small chunks while the firmware may still be producing.
            deadline = time.monotonic() + t.timeout
            while t.pending:
                if t.consume(rng.randint(1, min(cap, 8))):
                    deadline = time.monotonic() + t.timeout
                else:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('stress test stalled')
                    time.sleep(t.poll)
            t.quiesce()
            remaining -= n

    def final_check():
        t.quiesce()
        require(t.sent == t.received and not t.pending, 'request/response count mismatch')
        require(not any(t.order.values()), 'unconsumed FIFO tags')
        require(t.it == (t.initial_it+t.sent) % t.ni, 'input wrap arithmetic incorrect')
        require(t.oh == (t.initial_oh+t.received) % t.no, 'output wrap arithmetic incorrect')
        require(t.in_wraps > 0 and t.out_wraps > 0, 'no wraparound exercised')

    test('FAST PING + doorbell', lambda: single(True))
    test('SLOW PING + doorbell', lambda: single(False))
    test('GETVERS (response argument)', version)
    test('READ32 (known memory payload)', payload)
    test('publish before doorbell', deferred)
    test('FAST maximum burst', lambda: burst(True))
    test('SLOW maximum burst', lambda: burst(False))
    test('response backpressure + recovery', pressure)
    test('repeated doorbells / no duplicates', repeat_bell)
    test(f'mixed stress ({args.count} requests)', stress)
    test('final invariants', final_check)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--socket', default='/tmp/ironic-ppc.sock')
    p.add_argument('--count', type=int, default=10000, help='mixed stress requests')
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--timeout', type=float, default=5.0, help='seconds without progress / socket timeout')
    p.add_argument('--poll', type=float, default=.001)
    p.add_argument('--hold', type=float, default=.1, help='seconds to observe idle/full state')
    p.add_argument('--expect-version', type=lambda v: int(v, 0), default=0x00010003,
                   help='expected packed MINI version (default 0x10003)')
    args = p.parse_args()
    if args.count < 1 or args.timeout <= 0 or args.poll <= 0 or args.hold <= 0:
        p.error('count and timing parameters must be positive')
    sock = t = None
    success = False
    try:
        sock = ironic_test.run()
        t = Transport(sock, args.timeout, args.poll)
        start = time.monotonic()
        run_tests(t, args)
        elapsed = time.monotonic()-start
        lat = sorted(t.latencies)
        print(f'\nPASS: {t.received}/{t.sent} responses; {t.in_wraps}/{t.out_wraps} IN/OUT wraps; '
              f'{t.bells} doorbells; {elapsed:.2f}s; {t.received/elapsed:.1f} responses/s')
        print(f'Host-observed batch submission-to-consumption latency: median={statistics.median(lat)*1000:.2f}ms; '
              f'p95={lat[min(len(lat)-1, int(.95*len(lat)))]*1000:.2f}ms; max={lat[-1]*1000:.2f}ms')
        success = True
    except (Exception, KeyboardInterrupt) as exc:
        print(f'FAIL: {type(exc).__name__}: {exc}', file=sys.stderr)
        if t:
            print(t.diagnostic(), file=sys.stderr)
        print('Restart ironic/firmware before retrying after failure; indices were not reset.', file=sys.stderr)
    finally:
        if sock:
            try:
                if success:
                    sock.close()
                else:
                    sock.socket.close()  # do not send commands on a potentially desynchronized stream
            except Exception as exc:
                print(f'FAIL: connection close: {exc}', file=sys.stderr)
                success = False
    return 0 if success else 1


if __name__ == '__main__':
    sys.exit(main())
