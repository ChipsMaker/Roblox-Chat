import os
import tempfile
import shutil
import time
import threading
import socket
import requests
import zstandard as zstd
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from requests.adapters import HTTPAdapter
from urllib3 import PoolManager, ProxyManager
from urllib3.connection import HTTPSConnection as _Urllib3HTTPSConnection
from urllib3.connectionpool import HTTPSConnectionPool
from urllib3.poolmanager import pool_classes_by_scheme as _urllib3_pool_classes_by_scheme
from .config import VERSION, MAX_FILE_BYTES


class UploadCancelled(Exception):
    pass




class _TrackedHTTPSConnection(_Urllib3HTTPSConnection):
    def connect(self):
        super().connect()
        owner = getattr(self, "_upload_owner", None)
        if owner is not None:
            owner._register_socket(self.sock)

    def send(self, data):
        owner = getattr(self, "_upload_owner", None)
        if owner is not None and owner.cancel_event.is_set():
            raise UploadCancelled("Upload cancelled by user")
        return super().send(data)

    def close(self):
        owner = getattr(self, "_upload_owner", None)
        sock = getattr(self, "sock", None)
        if owner is not None and sock is not None:
            owner._unregister_socket(sock)
        return super().close()


class _TrackedHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = _TrackedHTTPSConnection


    def __init__(self, *args, **kwargs):
        self.upload_owner = None
        super().__init__(*args, **kwargs)

    def _new_conn(self):
        connection = super()._new_conn()
        connection._upload_owner = self.upload_owner
        return connection


class _TrackedPoolManager(PoolManager):
    def __init__(self, owner, *args, **kwargs):
        self.upload_owner = owner
        super().__init__(*args, **kwargs)
        self.pool_classes_by_scheme = dict(_urllib3_pool_classes_by_scheme)
        self.pool_classes_by_scheme["https"] = _TrackedHTTPSConnectionPool

    def _new_pool(self, scheme, host, port, request_context=None):
        pool = super()._new_pool(scheme, host, port, request_context=request_context)
        if isinstance(pool, _TrackedHTTPSConnectionPool):
            pool.upload_owner = self.upload_owner
        return pool


class _TrackedProxyManager(ProxyManager):
    def __init__(self, proxy_url, owner, *args, **kwargs):
        self.upload_owner = owner
        super().__init__(proxy_url, *args, **kwargs)
        self.pool_classes_by_scheme = dict(_urllib3_pool_classes_by_scheme)
        self.pool_classes_by_scheme["https"] = _TrackedHTTPSConnectionPool

    def _new_pool(self, scheme, host, port, request_context=None):
        pool = super()._new_pool(scheme, host, port, request_context=request_context)
        if isinstance(pool, _TrackedHTTPSConnectionPool):
            pool.upload_owner = self.upload_owner
        return pool


class _LargeBlocksizeAdapter(HTTPAdapter):
    def __init__(self, owner, blocksize, *args, **kwargs):
        self.owner = owner
        self.blocksize = int(blocksize)
        super().__init__(*args, **kwargs)

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        self._pool_connections = connections
        self._pool_maxsize = maxsize
        self._pool_block = block
        pool_kwargs["blocksize"] = self.blocksize
        self.poolmanager = _TrackedPoolManager(
            self.owner, num_pools=connections, maxsize=maxsize, block=block, **pool_kwargs
        )

    def proxy_manager_for(self, proxy, **proxy_kwargs):
        if proxy in self.proxy_manager:
            return self.proxy_manager[proxy]
        if proxy.lower().startswith("socks"):
            manager = super().proxy_manager_for(proxy, **proxy_kwargs)
            manager.connection_pool_kw["blocksize"] = self.blocksize
        else:
            manager = _TrackedProxyManager(
                proxy, self.owner,
                proxy_headers=self.proxy_headers(proxy),
                num_pools=self._pool_connections,
                maxsize=self._pool_maxsize,
                block=self._pool_block,
                blocksize=self.blocksize,
                **proxy_kwargs,
            )
            self.proxy_manager[proxy] = manager
        return manager


def _resource_snapshot():
    cpu_count = max(1, os.cpu_count() or 1)
    available = 512 * 1024 * 1024
    cpu_load = 0.0
    hottest_temp = None
    try:
        import psutil
        available = int(psutil.virtual_memory().available)
        cpu_load = float(psutil.cpu_percent(interval=None))
        try:
            sensors = psutil.sensors_temperatures() or {}
            temps = [float(item.current) for values in sensors.values() for item in values
                     if item.current is not None and float(item.current) > 0]
            hottest_temp = max(temps) if temps else None
        except Exception:
            pass
    except Exception:
        try:
            available = int(os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))
        except (AttributeError, OSError, ValueError):
            pass
    return available, cpu_count, cpu_load, hottest_temp


def optimal_io_chunk_size():
    available, cpu_count, cpu_load, hottest_temp = _resource_snapshot()
    thermal_pressure = hottest_temp is not None and hottest_temp >= 80.0
    if cpu_load >= 88.0 or thermal_pressure:
        return 1024 * 1024
    if cpu_load >= 72.0 or (hottest_temp is not None and hottest_temp >= 75.0):
        return 2 * 1024 * 1024
    if available >= 2 * 1024**3 and cpu_count >= 8:
        return 8 * 1024 * 1024
    if available >= 768 * 1024**2 and cpu_count >= 4:
        return 4 * 1024 * 1024
    if available >= 256 * 1024**2:
        return 2 * 1024 * 1024
    return 1024 * 1024


def optimal_zstd_threads():
    available, cpu_count, cpu_load, hottest_temp = _resource_snapshot()
    if available < 2 * 1024**3 or cpu_count < 6 or cpu_load >= 70.0:
        return 0
    if hottest_temp is not None and hottest_temp >= 75.0:
        return 0
    return min(4, max(1, cpu_count - 2))


class _GCMEncryptingWriter:
    def __init__(self, target, encryptor, cancel_event=None):
        self.target = target
        self.encryptor = encryptor
        self.cancel_event = cancel_event

    def write(self, data):
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise UploadCancelled("Upload cancelled while preparing the file")
        encrypted = self.encryptor.update(data)
        if encrypted:
            self.target.write(encrypted)
        return len(data)

    def flush(self):
        self.target.flush()

    def writable(self):
        return True


class _ProgressReader:
    def __init__(self, source, total, cancel_event, callback, blocksize):
        self.source = source
        self.len = int(total)
        self.bytes_read = 0
        self.cancel_event = cancel_event
        self.callback = callback
        self.blocksize = int(blocksize)

    def __len__(self):
        return self.len

    def tell(self):
        return self.bytes_read

    def read(self, size=-1):
        if self.cancel_event.is_set():
            raise UploadCancelled("Upload cancelled by user")
        if size is None or size < 0:
            size = self.blocksize
        size = min(max(1, int(size)), self.blocksize)
        data = self.source.read(size)
        if data:
            self.bytes_read += len(data)
            if self.callback:
                self.callback(self)
            if self.cancel_event.is_set():
                raise UploadCancelled("Upload cancelled by user")
        return data


class AcerumSmartUploader:
    def __init__(self, server_url, file_path, crypto_tool=None, room_code=None, user_uuid=None,
                 device_token=None, cancel_event=None, stage_callback=None):
        self.server_url = server_url.rstrip("/")
        self.file_path = file_path
        self.crypto = crypto_tool
        self.room_code = room_code
        self.user_uuid = user_uuid
        self.device_token = device_token
        self.cancel_event = cancel_event or threading.Event()
        self.stage_callback = stage_callback
        self.chunk_size = optimal_io_chunk_size()
        self.http_block_size = min(self.chunk_size, 2 * 1024 * 1024)
        self._socket_lock = threading.Lock()
        self._active_socket = None

    def _register_socket(self, sock):
        with self._socket_lock:
            self._active_socket = sock

    def _unregister_socket(self, sock):
        with self._socket_lock:
            if self._active_socket is sock:
                self._active_socket = None

    def abort(self):
        self.cancel_event.set()
        with self._socket_lock:
            sock = self._active_socket
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def _check_cancelled(self):
        if self.cancel_event.is_set():
            raise UploadCancelled("Upload cancelled by user")

    def _stage(self, value):
        if self.stage_callback:
            self.stage_callback(value)

    def _prepare_payload(self, output_path):
        self._check_cancelled()
        file_size = os.path.getsize(self.file_path)
        if not self.crypto:
            self._stage("Подготовка файла")
            return self.file_path, False

        self._stage("Чтение с диска")
        nonce = os.urandom(12)
        encryptor = Cipher(algorithms.AES(self.crypto.key), modes.GCM(nonce)).encryptor()
        with open(output_path, "wb", buffering=self.chunk_size) as encrypted_out:
            encrypted_out.write(nonce)
            sink = _GCMEncryptingWriter(encrypted_out, encryptor, self.cancel_event)
            if file_size > 1024 * 1024:
                self._stage("Сжатие и шифрование")
                compressor = zstd.ZstdCompressor(level=1, threads=optimal_zstd_threads())
                with open(self.file_path, "rb", buffering=self.chunk_size) as source:
                    with compressor.stream_writer(sink, closefd=False) as compressed:
                        while True:
                            self._check_cancelled()
                            chunk = source.read(self.chunk_size)
                            if not chunk:
                                break
                            compressed.write(chunk)
            else:
                with open(self.file_path, "rb", buffering=self.chunk_size) as source:
                    while True:
                        self._check_cancelled()
                        chunk = source.read(self.chunk_size)
                        if not chunk:
                            break
                        sink.write(chunk)
            self._check_cancelled()
            tail = encryptor.finalize()
            if tail:
                encrypted_out.write(tail)
            encrypted_out.write(encryptor.tag)
            encrypted_out.flush()
            os.fsync(encrypted_out.fileno())
        return output_path, True

    def upload(self, progress_callback=None):
        self._check_cancelled()
        original_size = os.path.getsize(self.file_path)
        if original_size > MAX_FILE_BYTES:
            raise ValueError("Файл слишком большой (максимум 1 ГБ).")

        source_dir = os.path.dirname(os.path.abspath(self.file_path))
        candidates = list(dict.fromkeys((source_dir, tempfile.gettempdir())))
        required_space = (max(32 * 1024 * 1024, original_size + 16 * 1024 * 1024)
                          if self.crypto else 1024 * 1024)
        usable = []
        for candidate in candidates:
            try:
                if os.path.isdir(candidate) and os.access(candidate, os.W_OK):
                    free = shutil.disk_usage(candidate).free
                    if free >= required_space:
                        usable.append((free, candidate))
            except OSError:
                continue
        if not usable:
            raise OSError("Недостаточно свободного места для безопасной потоковой подготовки файла")
        temp_parent = max(usable, key=lambda item: item[0])[1]

        with tempfile.TemporaryDirectory(prefix="robloxchat-upload-", dir=temp_parent) as temp_dir:
            self._check_cancelled()
            payload_path, _encrypted = self._prepare_payload(os.path.join(temp_dir, "payload.bin"))
            self._check_cancelled()
            payload_size = os.path.getsize(payload_path)
            if payload_size > MAX_FILE_BYTES + 16 * 1024 * 1024:
                raise ValueError("Подготовленный файл превышает допустимый размер передачи")
            self._stage("Отправка на сервер")
            with open(payload_path, "rb", buffering=self.chunk_size) as payload_file:
                body = _ProgressReader(
                    payload_file, payload_size, self.cancel_event, progress_callback, self.http_block_size
                )
                headers = {
                    "User-Agent": f"RobloxChat/{VERSION}",
                    "X-Client-Version": str(VERSION),
                    "X-Device-Token": self.device_token or "",
                    "X-Room-Code": self.room_code or "",
                    "X-User-UUID": self.user_uuid or "",
                    "X-Original-Size": str(original_size),
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(payload_size),
                }
                session = requests.Session()
                session.mount("https://", _LargeBlocksizeAdapter(
                    self, self.http_block_size, pool_connections=2, pool_maxsize=4, max_retries=0
                ))
                try:
                    response = session.post(
                        f"{self.server_url}/acerum/upload_stream",
                        data=body,
                        headers=headers,
                        timeout=(15, 120),
                        allow_redirects=False,
                    )
                    if 300 <= response.status_code < 400:
                        response.close()
                        raise RuntimeError("Upload redirect refused to prevent device-token disclosure")
                    response.raise_for_status()
                    self._check_cancelled()
                    self._stage("Завершение передачи")
                    return response.json()
                finally:
                    session.close()

