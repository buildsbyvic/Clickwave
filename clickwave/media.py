"""Reads OBS recordings (any format OBS writes) with the video libraries that come with OBS.

Clickwave doesn't ship a video decoder. Whoever needs this has OBS, and OBS
has FFmpeg in its program folder, so the sync test borrows it. Only a few
struct fields are read directly; their places haven't changed since FFmpeg 5.
Everything else goes through FFmpeg's own functions.

This runs in a separate process (see synctest.py), so a library that
misbehaves can never take the click engine down with it.
"""

import ctypes
import glob
import os
import re
import sys
from array import array

P, I = ctypes.c_void_p, ctypes.c_int
VIDEO, AUDIO = 0, 1
RGB24 = 2                        # AV_PIX_FMT_RGB24
SEEK_BACKWARD = 1
NOPTS = -(1 << 63)
U8, S16, S32, FLT, U8P, S16P, S32P, FLTP = 0, 1, 2, 3, 5, 6, 7, 8
TYPES = {S16: ("h", 32768.0), S16P: ("h", 32768.0), S32: ("i", 2147483648.0), S32P: ("i", 2147483648.0),
         FLT: ("f", 1.0), FLTP: ("f", 1.0)}


class MediaError(Exception):
    pass


def obs_folders():
    """Places OBS's program files can be, the running one first."""
    out = []
    try:
        from .obs import OBS_EXES, processes
        from .winutil import exe_of_pid
        procs = processes()
        out += [os.path.dirname(exe_of_pid(procs[x]) or "") for x in OBS_EXES if x in procs]
    except Exception:
        pass
    try:
        import winreg
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\OBS Studio", 0, winreg.KEY_READ | view) as k:
                    out.append(os.path.join(winreg.QueryValue(k, None), "bin", "64bit"))
            except OSError:
                pass
    except ImportError:
        pass
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432")):
        if base:
            out.append(os.path.join(base, "obs-studio", "bin", "64bit"))
    steam = os.environ.get("ProgramFiles(x86)")
    if steam:
        out.append(os.path.join(steam, "Steam", "steamapps", "common", "OBS Studio", "bin", "64bit"))
    return [p for i, p in enumerate(out) if p and p not in out[:i]]


def find_libs(folder):
    """{name: path} for the FFmpeg libraries in a folder, or None if any is missing."""
    found = {}
    for name in ("avutil", "swresample", "swscale", "avcodec", "avformat"):
        hits = [p for p in glob.glob(os.path.join(glob.escape(folder), name + "-*.dll"))
                if re.fullmatch(name + r"-[\w.-]+\.dll", os.path.basename(p), re.I)]
        if not hits:
            return None
        found[name] = max(hits, key=os.path.getmtime)
    return found


class FFmpeg:
    """The handful of FFmpeg functions we use."""

    def __init__(self, folder=None):
        if sys.platform == "win32":
            for place in ([folder] if folder else obs_folders()):
                libs = find_libs(place)
                if libs:
                    break
            else:
                raise MediaError("no OBS")
            os.add_dll_directory(place)
            lib = {k: ctypes.CDLL(p) for k, p in libs.items()}
        else:                                     # tests on Linux
            from ctypes.util import find_library
            lib = {k: ctypes.CDLL(find_library(k)) for k in ("avutil", "swscale", "avcodec", "avformat")}
        u, s, c, f = lib["avutil"], lib["swscale"], lib["avcodec"], lib["avformat"]
        self._keep = lib

        def fn(where, name, res, *args):
            g = getattr(where, name)
            g.restype, g.argtypes = res, args
            setattr(self, name, g)
        q = ctypes.c_int64
        fn(u, "av_frame_alloc", P)
        fn(u, "av_frame_unref", None, P)
        fn(u, "av_frame_free", None, ctypes.POINTER(P))
        fn(u, "av_log_set_level", None, I)
        fn(u, "av_opt_set", I, P, ctypes.c_char_p, ctypes.c_char_p, I)
        fn(u, "av_opt_get_int", I, P, ctypes.c_char_p, I, ctypes.POINTER(q))
        fn(f, "avformat_open_input", I, ctypes.POINTER(P), ctypes.c_char_p, P, P)
        fn(f, "avformat_find_stream_info", I, P, P)
        fn(f, "avformat_close_input", None, ctypes.POINTER(P))
        fn(f, "av_find_best_stream", I, P, I, I, I, ctypes.POINTER(P), I)
        fn(f, "av_read_frame", I, P, P)
        fn(f, "av_seek_frame", I, P, I, q, I)
        fn(c, "av_packet_alloc", P)
        fn(c, "av_packet_unref", None, P)
        fn(c, "av_packet_free", None, ctypes.POINTER(P))
        fn(c, "avcodec_alloc_context3", P, P)
        fn(c, "avcodec_free_context", None, ctypes.POINTER(P))
        fn(c, "avcodec_parameters_to_context", I, P, P)
        fn(c, "avcodec_open2", I, P, P, P)
        fn(c, "avcodec_send_packet", I, P, P)
        fn(c, "avcodec_receive_frame", I, P, P)
        fn(c, "avcodec_flush_buffers", None, P)
        fn(s, "sws_getContext", P, I, I, I, I, I, I, I, P, P, P)
        fn(s, "sws_scale", I, P, P, P, I, I, P, P)
        fn(s, "sws_freeContext", None, P)
        self.av_log_set_level(-8)


def _i32(addr, off):
    return ctypes.c_int32.from_address(addr + off).value


def _i64(addr, off):
    return ctypes.c_int64.from_address(addr + off).value


def _ptr(addr, off):
    return ctypes.c_void_p.from_address(addr + off).value


class Frame:
    """One decoded picture. Only valid until the next one."""

    def __init__(self, ff, addr, t):
        self.ff, self.addr, self.t = ff, addr, t           # t: ms
        self.w, self.h, self.format = _i32(addr, 104), _i32(addr, 108), _i32(addr, 116)
        self.stride = _i32(addr, 64)

    def luma(self, x, y, w, h, step):
        """Brightness of a box, every `step`-th pixel, 0..255."""
        deep = self.stride >= 2 * self.w                   # 10-bit video: two bytes per pixel, HDR recordings
        base, size = _ptr(self.addr, 0), 2 if deep else 1
        out = bytearray()
        for row in range(y, y + h, step):
            line = ctypes.string_at(base + row * self.stride + x * size, w * size)
            if deep:
                a = array("H")
                a.frombytes(line)
                top = 2 if max(a) < 1024 else 8            # yuv420p10 or p010
                line = bytes(min(255, v >> top) for v in a[::step])
                out += line
            else:
                out += line[::step]
        return bytes(out)

    def rgb(self, width):
        """(w, h, bytes) small picture for the window."""
        w = min(width, self.w) // 4 * 4
        h = max(2, round(self.h * w / self.w))
        ff = self.ff
        sws = ff.sws_getContext(self.w, self.h, self.format, w, h, RGB24, 4, None, None, None)
        if not sws:
            raise MediaError("picture format")
        buf = ctypes.create_string_buffer(w * 3 * h + 64)
        data, lines = (P * 4)(ctypes.addressof(buf)), (I * 4)(w * 3)
        ff.sws_scale(sws, self.addr, self.addr + 64, 0, self.h, data, lines)
        ff.sws_freeContext(sws)
        return w, h, buf.raw[:w * 3 * h]


class Clip:
    def __init__(self, path, ff):
        self.ff = ff
        self.ctx = P()
        if ff.avformat_open_input(ctypes.byref(self.ctx), os.fsencode(path) if sys.platform != "win32"
                                  else path.encode("utf-8"), None, None) < 0:
            raise MediaError("open")
        self._open = {}
        self.pkt = ff.av_packet_alloc()
        self.frame = ff.av_frame_alloc()
        if ff.avformat_find_stream_info(self.ctx, None) < 0:
            raise MediaError("open")
        n = _i32(self.ctx.value, 44)
        table = _ptr(self.ctx.value, 48)
        self.streams = [_ptr(table, 8 * i) for i in range(n)] if 0 < n < 100 else []
        self.video = self._add(VIDEO, -1)
        # OBS records up to six audio tracks and the clicks may be missing on some, so all are looked at.
        self.audio = [i for i in range(len(self.streams)) if i != self.video and self._add(AUDIO, i) is not None]
        if self.video is None:
            raise MediaError("no picture")
        if not self.audio:
            raise MediaError("no sound")

    def _add(self, kind, want):
        ff, dec = self.ff, P()
        i = ff.av_find_best_stream(self.ctx, kind, want, -1, ctypes.byref(dec), 0)
        if i < 0 or i >= len(self.streams) or not dec or (want >= 0 and i != want):
            return None
        s = self.streams[i]
        cc = P(ff.avcodec_alloc_context3(dec))
        ff.avcodec_parameters_to_context(cc, _ptr(s, 16))
        ff.av_opt_set(cc, b"threads", b"auto", 0)
        if ff.avcodec_open2(cc, dec, None) < 0:
            ff.avcodec_free_context(ctypes.byref(cc))
            return None
        num, den = _i32(s, 32), _i32(s, 36)
        self._open[i] = (cc, 1000.0 * num / den if num > 0 and den > 0 else 1.0)
        return i

    def close(self):
        ff = self.ff
        for cc, _ in self._open.values():
            ff.avcodec_free_context(ctypes.byref(cc))
        self._open = {}
        ff.av_frame_free(ctypes.byref(P(self.frame)))
        ff.av_packet_free(ctypes.byref(P(self.pkt)))
        ff.avformat_close_input(ctypes.byref(self.ctx))

    def seek(self, ms):
        self.ff.av_seek_frame(self.ctx, -1, int(max(0, ms) * 1000), SEEK_BACKWARD)
        for cc, _ in self._open.values():
            self.ff.avcodec_flush_buffers(cc)

    def length(self):
        """Where the clip ends, in ms: from its last packets, which every format has."""
        self.ff.av_seek_frame(self.ctx, -1, 1 << 52, SEEK_BACKWARD)
        end = 0.0
        while self.ff.av_read_frame(self.ctx, self.pkt) >= 0:
            i, pts = _i32(self.pkt, 36), _i64(self.pkt, 8)
            if i in self._open and pts != NOPTS:
                end = max(end, pts * self._open[i][1])
            self.ff.av_packet_unref(self.pkt)
        return end

    def read(self, wanted, start, stop):
        """Decode the given streams from start to stop (ms). Yields (stream, time in ms, frame address)."""
        ff, wanted, done = self.ff, set(wanted), set()
        self.seek(start)
        while not wanted <= done:
            ended = ff.av_read_frame(self.ctx, self.pkt) < 0
            i = None if ended else _i32(self.pkt, 36)
            if not ended and (i not in wanted or i in done):
                ff.av_packet_unref(self.pkt)
                continue
            for i in (wanted - done if ended else (i,)):
                cc, unit = self._open[i]
                ff.avcodec_send_packet(cc, None if ended else self.pkt)
                while i not in done and ff.avcodec_receive_frame(cc, self.frame) >= 0:
                    pts = _i64(self.frame, 136)
                    t = pts * unit
                    if pts != NOPTS and t > stop:
                        done.add(i)
                    elif pts != NOPTS and t >= start - 100:
                        yield i, t, self.frame
                    ff.av_frame_unref(self.frame)
            if ended:
                return
            ff.av_packet_unref(self.pkt)

    def frames(self, start, stop):
        for _, t, addr in self.read([self.video], start, stop):
            yield Frame(self.ff, addr, t)

    def envelopes(self, start, stop):
        """{audio stream: loudest sample of every millisecond from start to stop, 0..1}"""
        n = max(1, int(stop - start))
        out = {i: array("f", bytes(4 * n)) for i in self.audio}
        rates = {}
        for i in self.audio:
            rate = ctypes.c_int64()
            self.ff.av_opt_get_int(self._open[i][0], b"ar", 0, ctypes.byref(rate))
            rates[i] = rate.value or 48000
        for i, t, addr in self.read(self.audio, start, stop):
            kind = TYPES.get(_i32(addr, 116))
            count = _i32(addr, 112)
            if not kind or count <= 0:
                continue
            a = array(kind[0])
            a.frombytes(ctypes.string_at(_ptr(addr, 0), count * a.itemsize))
            env, per = out[i], rates[i] / 1000.0
            at = t - start
            for k in range(int(count / per) + 1):
                piece = a[int(k * per):int((k + 1) * per)]
                j = int(at + k)
                if piece and 0 <= j < n:
                    env[j] = max(env[j], max(piece) / kind[1], -min(piece) / kind[1])
        return out
