"""Isolated ironic test sessions on Linux, using the existing pyronic API."""
import atexit
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from pyronic.socket import IronicSocket


class Session:
    def __init__(self):
        self.client = None
        self.process = None
        self.directory = None
        self.closed = False

    def __getattr__(self, name):
        if self.client is None:
            raise AttributeError(name)
        return getattr(self.client, name)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close(show_log=exc_type is not None)
        return False

    def check_alive(self):
        if self.process.poll() is not None:
            raise RuntimeError(f'ironic exited: {self.process.returncode}')

    def close(self, *, show_log=False):
        if self.closed:
            return
        self.closed = True
        atexit.unregister(self.close)
        try:
            if self.client is not None:
                # No protocol-level close/rebind required: emulator is stopping.
                self.client.socket.close()
        finally:
            try:
                if self.process is not None and self.process.poll() is None:
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
                        self.process.wait()
            finally:
                if self.directory is not None:
                    log = self.directory / 'ironic.log'
                    if show_log and log.exists():
                        with log.open('rb') as f:
                            f.seek(max(0, log.stat().st_size - 16384))
                            print(f'--- ironic log (tail) ---\n{f.read().decode(errors="replace")}', file=sys.stderr)
                    if os.environ.get('IRONIC_KEEP_WORK') == '1':
                        print(f'ironic work directory: {self.directory}', file=sys.stderr)
                    else:
                        shutil.rmtree(self.directory)

    def wait_ready(self, path, *, address, value, timeout, io_timeout):
        deadline = time.monotonic() + timeout
        last = 'waiting for socket'

        def remaining():
            self.check_alive()
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f'ironic readiness timed out: {last}')
            return left

        while True:
            remaining()
            try:
                self.client = IronicSocket(str(path))
                break
            except (FileNotFoundError, ConnectionRefusedError) as exc:
                last = f'{path}: {exc}'
                time.sleep(min(.02, remaining()))

        last = f'connected to {path}; reading {address:#010x}'
        while True:
            self.client.socket.settimeout(remaining())
            try:
                data = self.client.send_guestread(address, 4)
            except TimeoutError as exc:
                raise TimeoutError(f'ironic readiness timed out: {last}') from exc
            if len(data) != 4:
                raise RuntimeError(f'invalid readiness response: {data!r}')
            actual = int.from_bytes(data, 'big')
            if actual == value:
                self.client.socket.settimeout(io_timeout)
                self.check_alive()
                return
            last = f'[{address:#010x}] = {actual:#010x}, expected {value:#010x}'
            time.sleep(min(.02, remaining()))


def run():
    """Start a fresh emulator; return a pyronic-compatible context manager.

    KERNEL_ELF is required. All other configuration comes from IRONIC_* env.
    Call close() explicitly or use with; normal interpreter exit is a fallback.
    """
    executable = shutil.which(os.environ.get('IRONIC_EXEC', 'ironic-tui'))
    if executable is None:
        raise FileNotFoundError('IRONIC_EXEC not found on PATH')
    kernel = Path(os.environ['KERNEL_ELF']).resolve(strict=True)
    address = int(os.environ.get('IRONIC_READY_ADDR', '0x13fffff8'), 0)
    value = int(os.environ.get('IRONIC_READY_VALUE', '0x53544653'), 0)
    timeout = float(os.environ.get('IRONIC_STARTUP_TIMEOUT', '15'))
    io_timeout = float(os.environ.get('IRONIC_IO_TIMEOUT', '5'))
    if not (0 <= address <= 0xfffffffc and address % 4 == 0 and 0 <= value <= 0xffffffff and timeout > 0 and io_timeout > 0):
        raise ValueError('invalid ironic readiness configuration')
    session = Session()
    try:
        session.directory = directory = Path(tempfile.mkdtemp(prefix='starlet-', dir='/tmp'))
        atexit.register(session.close)
        for name, size in [('nand.bin', 528 << 20), ('otp.bin', 128), ('seeprom.bin', 256)]:
            with (directory / name).open('wb') as image:
                image.truncate(size)
        cmd = [str(Path(executable).resolve()), '--custom-kernel', str(kernel),
               '--nand', 'nand.bin', '--otp', 'otp.bin', '--seeprom', 'seeprom.bin',
               '--ppc-hle', '--logging', 'info']
        if sd := os.environ.get('IRONIC_SD'):
            shutil.copyfile(Path(sd).resolve(strict=True), directory / 'sd.img')
            cmd += ['--sd', 'sd.img']
        with (directory / 'ironic.log').open('wb') as output:
            session.process = subprocess.Popen(cmd, cwd=directory,
                env=dict(os.environ, TMPDIR=str(directory)), stdin=subprocess.DEVNULL,
                stdout=output, stderr=subprocess.STDOUT)
        session.wait_ready(directory / 'ironic-ppc.sock', address=address,
                           value=value, timeout=timeout, io_timeout=io_timeout)
        return session
    except BaseException:
        session.close(show_log=True)
        raise
