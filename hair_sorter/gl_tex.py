"""
Hairloom GL texture loader — DDS to GPU, zero pip dependencies
================================================================

Loads .dds texture files and uploads them straight to OpenGL. Compressed
formats (BC1/DXT1, BC2/DXT3, BC3/DXT5, BC4, BC5, BC7/BPTC) are handed to
the GPU compressed when possible — the driver decodes them, so no CPU-side
decoding is needed for the common case.

CRITICAL WINDOWS DETAIL
-----------------------
opengl32.dll only statically exports the OpenGL 1.1 functions (glGenTextures,
glBindTexture, glTexParameteri, glTexImage2D). Every GL 1.2+ function —
including glCompressedTexImage2D (GL 1.3) and glUniform1f / glUniform1i
(GL 2.0) — must be obtained via wglGetProcAddress AFTER an OpenGL context
is current. We do this in init_context(), called by the renderer once it
has made its QOpenGLContext current.

If wglGetProcAddress fails to return a pointer (rare; only with software
renderers or truly ancient drivers), upload() falls back to CPU-side
decompression of BC1/BC2/BC3/BC4/BC5 (which covers ~95% of Skyrim hair
textures) and uploads the result as RGBA8 via glTexImage2D. BC7 has no CPU
fallback here — the caller (renderer) substitutes its solid white texture.
"""

import os
import struct
import ctypes

# GL constants
GL_TEXTURE_2D = 0x0DE1
GL_TEXTURE_MIN_FILTER = 0x2801
GL_TEXTURE_MAG_FILTER = 0x2800
GL_TEXTURE_WRAP_S = 0x2802
GL_TEXTURE_WRAP_T = 0x2803
GL_LINEAR = 0x2601
GL_REPEAT = 0x2901
GL_NEAREST = 0x2600
GL_FLOAT = 0x1406
GL_UNSIGNED_BYTE = 0x1401
GL_RGBA = 0x1908
GL_RGB = 0x1907
GL_COMPRESSED_RGB_S3TC_DXT1 = 0x83F0
GL_COMPRESSED_RGBA_S3TC_DXT3 = 0x83F2
GL_COMPRESSED_RGBA_S3TC_DXT5 = 0x83F3
GL_COMPRESSED_RED_RGTC1 = 0x8DBB      # BC4
GL_COMPRESSED_RG_RGTC2 = 0x8DBD       # BC5
GL_COMPRESSED_RGBA_BPTC_UNORM = 0x8E8C  # BC7

DDSD_PIXELFORMAT = 0x1000

# DXGI format ids (DX10 header) -> (gl format, bytes per 4x4 block) or None
_DXGI_FORMATS = {
    71:  (GL_COMPRESSED_RGB_S3TC_DXT1, 8),    # BC1_UNORM
    72:  (GL_COMPRESSED_RGB_S3TC_DXT1, 8),    # BC1_SRGB (close enough)
    74:  (GL_COMPRESSED_RGBA_S3TC_DXT3, 16),  # BC2_UNORM
    75:  (GL_COMPRESSED_RGBA_S3TC_DXT3, 16),
    77:  (GL_COMPRESSED_RGBA_S3TC_DXT5, 16),  # BC3_UNORM
    78:  (GL_COMPRESSED_RGBA_S3TC_DXT5, 16),
    80:  (GL_COMPRESSED_RED_RGTC1, 8),        # BC4_UNORM
    83:  (GL_COMPRESSED_RG_RGTC2, 16),        # BC5_UNORM
    84:  (GL_COMPRESSED_RG_RGTC2, 16),
    98:  (GL_COMPRESSED_RGBA_BPTC_UNORM, 16),  # BC7_UNORM
    99:  (GL_COMPRESSED_RGBA_BPTC_UNORM, 16),  # BC7_SRGB
}

# legacy fourCC -> (gl format, bytes per block)
_FOURCC = {
    b'DXT1': (GL_COMPRESSED_RGB_S3TC_DXT1, 8),
    b'DXT2': (GL_COMPRESSED_RGBA_S3TC_DXT3, 16),
    b'DXT3': (GL_COMPRESSED_RGBA_S3TC_DXT3, 16),
    b'DXT4': (GL_COMPRESSED_RGBA_S3TC_DXT5, 16),
    b'DXT5': (GL_COMPRESSED_RGBA_S3TC_DXT5, 16),
    b'ATI1': (GL_COMPRESSED_RED_RGTC1, 8),
    b'BC4U': (GL_COMPRESSED_RED_RGTC1, 8),
    b'ATI2': (GL_COMPRESSED_RG_RGTC2, 16),
    b'BC5U': (GL_COMPRESSED_RG_RGTC2, 16),
}

# Calling convention: Windows uses stdcall (WINFUNCTYPE) for opengl32 /
# gdi32; Linux uses cdecl (CFUNCTYPE).
_FUNCTYPE = getattr(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE)

# Function pointer types for GL 1.2+ entry points we need.
_PFN_glCompressedTexImage2D = _FUNCTYPE(
    None,
    ctypes.c_uint,   # target
    ctypes.c_int,    # level
    ctypes.c_int,    # internalformat
    ctypes.c_int,    # width
    ctypes.c_int,    # height
    ctypes.c_int,    # border
    ctypes.c_int,    # imageSize
    ctypes.c_void_p, # data
)
_PFN_glUniform1f = _FUNCTYPE(None, ctypes.c_int, ctypes.c_float)
_PFN_glUniform1i = _FUNCTYPE(None, ctypes.c_int, ctypes.c_int)
_PFN_glGenBuffers = _FUNCTYPE(None, ctypes.c_int,
                              ctypes.POINTER(ctypes.c_uint))
_PFN_glBindBuffer = _FUNCTYPE(None, ctypes.c_uint, ctypes.c_uint)
_PFN_glBufferData = _FUNCTYPE(None, ctypes.c_uint, ctypes.c_ssize_t,
                              ctypes.c_void_p, ctypes.c_uint)
_PFN_glDeleteBuffers = _FUNCTYPE(None, ctypes.c_int,
                                 ctypes.POINTER(ctypes.c_uint))
_PFN_glGenVertexArrays = _FUNCTYPE(None, ctypes.c_int,
                                   ctypes.POINTER(ctypes.c_uint))
_PFN_glBindVertexArray = _FUNCTYPE(None, ctypes.c_uint)
_PFN_glDeleteVertexArrays = _FUNCTYPE(None, ctypes.c_int,
                                      ctypes.POINTER(ctypes.c_uint))
_PFN_glEnableVertexAttribArray = _FUNCTYPE(None, ctypes.c_uint)
_PFN_glDisableVertexAttribArray = _FUNCTYPE(None, ctypes.c_uint)
_PFN_glVertexAttribPointer = _FUNCTYPE(
    None,
    ctypes.c_uint,   # index
    ctypes.c_int,    # size
    ctypes.c_uint,   # type
    ctypes.c_ubyte,  # normalized
    ctypes.c_int,    # stride
    ctypes.c_void_p, # pointer
)


class DdsTexture:
    """Parsed DDS: enough info to upload mip 0."""

    __slots__ = ('width', 'height', 'compressed', 'gl_format',
                 'block_bytes', 'data', 'pixel_bytes', 'swap_bgra')

    def __init__(self, width, height, compressed, gl_format, block_bytes,
                 data, pixel_bytes, swap_bgra=False):
        self.width = width
        self.height = height
        self.compressed = compressed
        self.gl_format = gl_format
        self.block_bytes = block_bytes
        self.data = data              # bytes of mip 0
        self.pixel_bytes = pixel_bytes
        self.swap_bgra = swap_bgra


def parse_dds(path, max_dim=None):
    """Parse a DDS file header. Returns a DdsTexture or None (unsupported
    or corrupt). `max_dim`: for compressed textures with a mip chain, use
    the largest mip whose dimensions fit instead of the full-size mip 0
    (thumbnails need far less than 2K/4K)."""
    try:
        with open(path, 'rb') as fh:
            blob = fh.read()
    except OSError:
        return None
    return parse_dds_blob(blob, max_dim)


def parse_dds_blob(blob, max_dim=None):
    """Parse DDS bytes (see parse_dds)."""
    if len(blob) < 128 or blob[:4] != b'DDS ':
        return None
    (hflags, height, width, pitch, _depth, mips) = struct.unpack_from(
        '<IIIIII', blob, 8)
    if not (hflags & DDSD_PIXELFORMAT) or height == 0 or width == 0:
        return None
    pf_size, pf_flags, fourcc, bit_count = struct.unpack_from(
        '<II4sI', blob, 76)
    r_mask, g_mask, b_mask, a_mask = struct.unpack_from('<IIII', blob, 92)

    data_off = 128
    if fourcc == b'DX10':
        if len(blob) < 148:
            return None
        dxgi = struct.unpack_from('<I', blob, 128)[0]
        info = _DXGI_FORMATS.get(dxgi)
        data_off = 148
    else:
        info = _FOURCC.get(fourcc)
        if info is None and (pf_flags & 0x40):          # DDPF_RGB
            info = _uncompressed_format(bit_count, r_mask, g_mask, b_mask,
                                         a_mask)

    if info is None:
        return None

    if len(info) == 2:                      # (gl_format, block_bytes)
        gl_format, block_bytes = info
        blocks_x = max(1, (width + 3) // 4)
        blocks_y = max(1, (height + 3) // 4)
        size = blocks_x * blocks_y * block_bytes
        if len(blob) < data_off + size:
            return None
        # Thumbnails: skip down the mip chain to a level that still has
        # enough texels for a 256px image. Cuts VRAM and upload 4-64x.
        if (max_dim is not None and mips >= 2 and
                (width > max_dim or height > max_dim)):
            picked = _pick_mip(blob, data_off, width, height, mips,
                               block_bytes, max_dim)
            if picked is not None:
                off, w, h, msize = picked
                return DdsTexture(w, h, True, gl_format, block_bytes,
                                  blob[off:off + msize], msize)
        return DdsTexture(width, height, True, gl_format, block_bytes,
                          blob[data_off:data_off + size], size)

    # len == 3: uncompressed (gl_format, bytes per pixel, swap_bgra)
    gl_format, bpp, swap = info
    size = width * height * bpp
    if len(blob) < data_off + size:
        return None
    return DdsTexture(width, height, False, gl_format, 0,
                      blob[data_off:data_off + size], size, swap)


def _pick_mip(blob, data_off, width, height, mips, block_bytes, max_dim):
    """Largest mip whose max dimension is <= max_dim (but never smaller
    than 8x8), for a BCn texture with a mip chain. Returns
    (offset, width, height, size) or None if the chain is truncated or no
    level fits — callers then keep mip 0."""
    off = data_off
    w, h = width, height
    for _level in range(mips):
        bw = max(1, (w + 3) // 4)
        bh = max(1, (h + 3) // 4)
        size = bw * bh * block_bytes
        if off + size > len(blob):
            return None
        if max(w, h) <= max_dim and w >= 8 and h >= 8:
            return (off, w, h, size)
        off += size
        w = max(1, w >> 1)
        h = max(1, h >> 1)
    return None


def _uncompressed_format(bit_count, r, g, b, a):
    """Map an uncompressed pixel format to (gl_format, bpp, swap_bgra)."""
    if bit_count == 32:
        if a and (r, g, b) == (0x00FF0000, 0x0000FF00, 0x000000FF):
            return (GL_RGBA, 4, True)          # BGRA byte order
        if a and (r, g, b) == (0xFF000000, 0x00FF0000, 0x00FF0000):
            return (GL_RGBA, 4, False)         # RGBA byte order
        return None
    if bit_count == 24:
        if (r, g, b) == (0xFF0000, 0xFF00, 0xFF):
            return (GL_RGB, 3, False)          # BGR byte order, GL reads BGR? no
    return None


# =====================================================================
# CPU-side BCn decompression (fallback when glCompressedTexImage2D is
# unavailable). Pure Python — no numpy / Pillow.
# =====================================================================

def _rgb565_to_rgb8(c):
    r5 = (c >> 11) & 0x1f
    g6 = (c >> 5) & 0x3f
    b5 = c & 0x1f
    return ((r5 << 3) | (r5 >> 2),
            (g6 << 2) | (g6 >> 4),
            (b5 << 3) | (b5 >> 2))


def _decode_bc1_color_block(block):
    """Decode an 8-byte BC1 color block -> 16 (r,g,b) tuples."""
    c0 = block[0] | (block[1] << 8)
    c1 = block[2] | (block[3] << 8)
    bits = (block[4] | (block[5] << 8) |
            (block[6] << 16) | (block[7] << 24))
    r0, g0, b0 = _rgb565_to_rgb8(c0)
    r1, g1, b1 = _rgb565_to_rgb8(c1)
    if c0 > c1:
        lut = [
            (r0, g0, b0),
            (r1, g1, b1),
            ((2 * r0 + r1) // 3, (2 * g0 + g1) // 3, (2 * b0 + b1) // 3),
            ((r0 + 2 * r1) // 3, (g0 + 2 * g1) // 3, (b0 + 2 * b1) // 3),
        ]
    else:
        lut = [
            (r0, g0, b0),
            (r1, g1, b1),
            ((r0 + r1) // 2, (g0 + g1) // 2, (b0 + b1) // 2),
            (0, 0, 0),
        ]
    return [lut[(bits >> (i * 2)) & 0x3] for i in range(16)]


def _decode_bc4_alpha_block(block):
    """Decode an 8-byte BC4-style alpha block -> 16 alpha values."""
    a0 = block[0]
    a1 = block[1]
    bits = (block[2] | (block[3] << 8) |
            (block[4] << 16) | (block[5] << 24) |
            (block[6] << 32) | (block[7] << 40))
    if a0 > a1:
        lut = [
            a0, a1,
            (6 * a0 + a1) // 7,
            (5 * a0 + 2 * a1) // 7,
            (4 * a0 + 3 * a1) // 7,
            (3 * a0 + 4 * a1) // 7,
            (2 * a0 + 5 * a1) // 7,
            (a0 + 6 * a1) // 7,
        ]
    else:
        lut = [
            a0, a1,
            (4 * a0 + a1) // 5,
            (3 * a0 + 2 * a1) // 5,
            (2 * a0 + 3 * a1) // 5,
            (a0 + 4 * a1) // 5,
            0, 255,
        ]
    return [lut[(bits >> (i * 3)) & 0x7] for i in range(16)]


def _decode_bc1(data, w, h):
    """Decode BC1/DXT1 compressed data -> RGBA8 bytes (alpha=255, except
    transparent black for the c0<=c1 + idx=3 case)."""
    blocks_x = (w + 3) // 4
    blocks_y = (h + 3) // 4
    rgba = bytearray(w * h * 4)
    for by in range(blocks_y):
        for bx in range(blocks_x):
            off = (by * blocks_x + bx) * 8
            block = data[off:off + 8]
            if len(block) < 8:
                continue
            c0 = block[0] | (block[1] << 8)
            c1 = block[2] | (block[3] << 8)
            transparent = (c0 <= c1)
            colors = _decode_bc1_color_block(block)
            for py in range(4):
                for px in range(4):
                    x = bx * 4 + px
                    y = by * 4 + py
                    if x >= w or y >= h:
                        continue
                    idx = py * 4 + px
                    r, g, b = colors[idx]
                    a = 0 if (transparent and idx == 3) else 255
                    i = (y * w + x) * 4
                    rgba[i] = r
                    rgba[i + 1] = g
                    rgba[i + 2] = b
                    rgba[i + 3] = a
    return bytes(rgba)


def _decode_bc2(data, w, h):
    """Decode BC2/DXT3 -> RGBA8 (4-bit explicit alpha + BC1 color)."""
    blocks_x = (w + 3) // 4
    blocks_y = (h + 3) // 4
    rgba = bytearray(w * h * 4)
    for by in range(blocks_y):
        for bx in range(blocks_x):
            off = (by * blocks_x + bx) * 16
            alpha_block = data[off:off + 8]
            color_block = data[off + 8:off + 16]
            if len(color_block) < 8:
                continue
            a_bits = 0
            for i in range(8):
                a_bits |= alpha_block[i] << (i * 8)
            colors = _decode_bc1_color_block(color_block)
            for py in range(4):
                for px in range(4):
                    x = bx * 4 + px
                    y = by * 4 + py
                    if x >= w or y >= h:
                        continue
                    idx = py * 4 + px
                    r, g, b = colors[idx]
                    a4 = (a_bits >> (idx * 4)) & 0xf
                    a = a4 * 17
                    i = (y * w + x) * 4
                    rgba[i] = r
                    rgba[i + 1] = g
                    rgba[i + 2] = b
                    rgba[i + 3] = a
    return bytes(rgba)


def _decode_bc3(data, w, h):
    """Decode BC3/DXT5 -> RGBA8 (BC4 alpha + BC1 color)."""
    blocks_x = (w + 3) // 4
    blocks_y = (h + 3) // 4
    rgba = bytearray(w * h * 4)
    for by in range(blocks_y):
        for bx in range(blocks_x):
            off = (by * blocks_x + bx) * 16
            alpha_block = data[off:off + 8]
            color_block = data[off + 8:off + 16]
            if len(color_block) < 8:
                continue
            alphas = _decode_bc4_alpha_block(alpha_block)
            colors = _decode_bc1_color_block(color_block)
            for py in range(4):
                for px in range(4):
                    x = bx * 4 + px
                    y = by * 4 + py
                    if x >= w or y >= h:
                        continue
                    idx = py * 4 + px
                    r, g, b = colors[idx]
                    a = alphas[idx]
                    i = (y * w + x) * 4
                    rgba[i] = r
                    rgba[i + 1] = g
                    rgba[i + 2] = b
                    rgba[i + 3] = a
    return bytes(rgba)


def _decode_bc4(data, w, h):
    """Decode BC4/ATI1 -> RGBA8 (red channel only)."""
    blocks_x = (w + 3) // 4
    blocks_y = (h + 3) // 4
    rgba = bytearray(w * h * 4)
    for by in range(blocks_y):
        for bx in range(blocks_x):
            off = (by * blocks_x + bx) * 8
            block = data[off:off + 8]
            if len(block) < 8:
                continue
            alphas = _decode_bc4_alpha_block(block)
            for py in range(4):
                for px in range(4):
                    x = bx * 4 + px
                    y = by * 4 + py
                    if x >= w or y >= h:
                        continue
                    v = alphas[py * 4 + px]
                    i = (y * w + x) * 4
                    rgba[i] = v
                    rgba[i + 1] = 0
                    rgba[i + 2] = 0
                    rgba[i + 3] = 255
    return bytes(rgba)


def _decode_bc5(data, w, h):
    """Decode BC5/ATI2 -> RGBA8 (red + green channels)."""
    blocks_x = (w + 3) // 4
    blocks_y = (h + 3) // 4
    rgba = bytearray(w * h * 4)
    for by in range(blocks_y):
        for bx in range(blocks_x):
            off = (by * blocks_x + bx) * 16
            red_block = data[off:off + 8]
            grn_block = data[off + 8:off + 16]
            if len(grn_block) < 8:
                continue
            reds = _decode_bc4_alpha_block(red_block)
            grns = _decode_bc4_alpha_block(grn_block)
            for py in range(4):
                for px in range(4):
                    x = bx * 4 + px
                    y = by * 4 + py
                    if x >= w or y >= h:
                        continue
                    idx = py * 4 + px
                    i = (y * w + x) * 4
                    rgba[i] = reds[idx]
                    rgba[i + 1] = grns[idx]
                    rgba[i + 2] = 255
                    rgba[i + 3] = 255
    return bytes(rgba)


def cpu_decompress_bc(dds):
    """Decode a compressed DdsTexture to RGBA8 bytes.

    Returns the decoded bytes on success, or None if the format has no
    CPU fallback (BC7 / BPTC)."""
    w, h = dds.width, dds.height
    data = dds.data
    fmt = dds.gl_format
    if fmt == GL_COMPRESSED_RGB_S3TC_DXT1:
        return _decode_bc1(data, w, h)
    if fmt == GL_COMPRESSED_RGBA_S3TC_DXT3:
        return _decode_bc2(data, w, h)
    if fmt == GL_COMPRESSED_RGBA_S3TC_DXT5:
        return _decode_bc3(data, w, h)
    if fmt == GL_COMPRESSED_RED_RGTC1:
        return _decode_bc4(data, w, h)
    if fmt == GL_COMPRESSED_RG_RGTC2:
        return _decode_bc5(data, w, h)
    return None      # BC7 / unknown — caller falls back to white


# =====================================================================
# GL function loading
# =====================================================================

class GLTextures:
    """ctypes binding for the texture + uniform functions of the system
    GL library.

    GL 1.1 functions (glGenTextures, glBindTexture, glTexParameteri,
    glTexImage2D) are statically exported by opengl32.dll on Windows and
    libGL.so.1 on Linux — safe to load in __init__.

    GL 1.2+ functions (glCompressedTexImage2D, glUniform1f, glUniform1i)
    are NOT statically exported on Windows — they must be fetched via
    wglGetProcAddress AFTER a context is current. Call init_context()
    once the QOpenGLContext is made current.
    """

    def __init__(self):
        if os.name == 'nt':
            # opengl32.dll statically exports the GL 1.1 functions AND
            # wglGetProcAddress (yes — despite being declared in wingdi.h,
            # wglGetProcAddress lives in opengl32.dll per the Win32 docs).
            self._lib = ctypes.WinDLL('opengl32.dll')
            self._wgl_get_proc = self._lib.wglGetProcAddress
            self._wgl_get_proc.restype = ctypes.c_void_p
            self._wgl_get_proc.argtypes = [ctypes.c_char_p]
        else:
            # On Linux, glXGetProcAddressARB is exported by libGL itself.
            self._lib = ctypes.CDLL('libGL.so.1')
            self._wgl_get_proc = self._lib.glXGetProcAddressARB
            self._wgl_get_proc.restype = ctypes.c_void_p
            self._wgl_get_proc.argtypes = [ctypes.c_char_p]
        # GL 1.1 static exports — safe to bind eagerly
        self.glGenTextures = self._load_static(
            'glGenTextures', None,
            [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)])
        self.glDeleteTextures = self._load_static(
            'glDeleteTextures', None,
            [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)])
        self.glBindTexture = self._load_static(
            'glBindTexture', None,
            [ctypes.c_uint, ctypes.c_uint])
        self.glTexParameteri = self._load_static(
            'glTexParameteri', None,
            [ctypes.c_uint, ctypes.c_uint, ctypes.c_int])
        self.glTexImage2D = self._load_static(
            'glTexImage2D', None,
            [ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_int,
             ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint,
             ctypes.c_void_p])
        # GL 1.0/1.1 state + draw entry points — also statically exported
        self.glEnable = self._load_static('glEnable', None, [ctypes.c_uint])
        self.glDisable = self._load_static('glDisable', None, [ctypes.c_uint])
        self.glDepthFunc = self._load_static('glDepthFunc', None,
                                             [ctypes.c_uint])
        self.glClear = self._load_static('glClear', None, [ctypes.c_uint])
        self.glClearColor = self._load_static(
            'glClearColor', None,
            [ctypes.c_float] * 4)
        self.glViewport = self._load_static(
            'glViewport', None, [ctypes.c_int] * 4)
        self.glDrawElements = self._load_static(
            'glDrawElements', None,
            [ctypes.c_uint, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p])
        self.glGetError = self._load_static('glGetError', ctypes.c_uint, [])
        self.glGetString = self._load_static('glGetString', ctypes.c_char_p,
                                             [ctypes.c_uint])
        # GL 1.2+ / 1.5 / 3.0 functions — loaded later in init_context()
        self.glCompressedTexImage2D = None
        self.glUniform1f = None
        self.glUniform1i = None
        self.glGenBuffers = None
        self.glBindBuffer = None
        self.glBufferData = None
        self.glDeleteBuffers = None
        self.glGenVertexArrays = None
        self.glBindVertexArray = None
        self.glDeleteVertexArrays = None
        self.glEnableVertexAttribArray = None
        self.glDisableVertexAttribArray = None
        self.glVertexAttribPointer = None
        self._ctx_inited = False

    def _load_static(self, name, restype, argtypes):
        """Bind a GL function that is statically exported by the system
        GL library (i.e., a GL 1.1 entry point)."""
        try:
            fn = getattr(self._lib, name)
        except AttributeError:
            raise RuntimeError(
                f'{name} is not exported by the GL library')
        fn.restype = restype
        fn.argtypes = argtypes
        return fn

    def _wgl_get(self, name):
        """Fetch a GL function pointer via wglGetProcAddress (Windows) or
        glXGetProcAddressARB (Linux). MUST be called with a current GL
        context. Returns a callable, or None if unavailable."""
        try:
            addr = self._wgl_get_proc(name.encode('ascii'))
        except Exception:
            return None
        if not addr:
            return None
        return addr

    def init_context(self):
        """Load GL 1.2+ function pointers. Call after the QOpenGLContext
        has been made current. Idempotent."""
        if self._ctx_inited:
            return
        for name, pfn in (
                ('glCompressedTexImage2D', _PFN_glCompressedTexImage2D),
                ('glUniform1f', _PFN_glUniform1f),
                ('glUniform1i', _PFN_glUniform1i),
                ('glGenBuffers', _PFN_glGenBuffers),
                ('glBindBuffer', _PFN_glBindBuffer),
                ('glBufferData', _PFN_glBufferData),
                ('glDeleteBuffers', _PFN_glDeleteBuffers),
                ('glGenVertexArrays', _PFN_glGenVertexArrays),
                ('glBindVertexArray', _PFN_glBindVertexArray),
                ('glDeleteVertexArrays', _PFN_glDeleteVertexArrays),
                ('glEnableVertexAttribArray', _PFN_glEnableVertexAttribArray),
                ('glDisableVertexAttribArray',
                 _PFN_glDisableVertexAttribArray),
                ('glVertexAttribPointer', _PFN_glVertexAttribPointer)):
            addr = self._wgl_get(name)
            if addr:
                setattr(self, name, pfn(addr))
        self._ctx_inited = True

    def has_compressed_upload(self):
        return self.glCompressedTexImage2D is not None

    def has_uniform_scalar(self):
        return self.glUniform1f is not None and self.glUniform1i is not None

    # -------------------------------------------------------------- helpers
    def new_texture(self):
        ids = (ctypes.c_uint * 1)()
        self.glGenTextures(1, ids)
        return ids[0]

    def delete(self, tid):
        if tid:
            ids = (ctypes.c_uint * 1)(tid)
            self.glDeleteTextures(1, ids)

    def upload(self, tid, dds):
        """Upload a parsed DdsTexture to tid. Returns True on success."""
        self.glBindTexture(GL_TEXTURE_2D, tid)
        try:
            if dds.compressed:
                ok = self._upload_compressed(dds)
                if not ok:
                    return False
            else:
                self._upload_uncompressed(dds)
            self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER,
                                  GL_LINEAR)
            self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER,
                                  GL_LINEAR)
            self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_REPEAT)
            self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_REPEAT)
            return True
        except Exception:
            return False

    def _upload_compressed(self, dds):
        """Upload a compressed DdsTexture. Prefers GPU-side compressed
        upload; falls back to CPU decompression of BC1/BC2/BC3/BC4/BC5
        when glCompressedTexImage2D is unavailable. Returns False for
        BC7 / BPTC with no CPU fallback."""
        if self.glCompressedTexImage2D is not None:
            if dds.width % 4 or dds.height % 4:
                return False       # compressed needs multiple-of-4
            payload = ctypes.create_string_buffer(dds.data, len(dds.data))
            self.glCompressedTexImage2D(
                GL_TEXTURE_2D, 0, dds.gl_format,
                dds.width, dds.height, 0, len(dds.data), payload)
            return True
        # Fallback: CPU-decode common BCn formats and upload as RGBA8.
        rgba = cpu_decompress_bc(dds)
        if rgba is None:
            return False           # BC7 etc. — caller substitutes white
        buf = ctypes.create_string_buffer(rgba, len(rgba))
        self.glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, dds.width, dds.height,
                          0, GL_RGBA, GL_UNSIGNED_BYTE, buf)
        return True

    def _upload_uncompressed(self, dds):
        if dds.swap_bgra:
            src = dds.data
            n = len(src) // 4
            buf = bytearray(n * 4)
            buf[0::4] = src[2::4]   # R <- B
            buf[1::4] = src[1::4]   # G
            buf[2::4] = src[0::4]   # B <- R
            if dds.pixel_bytes == n * 4:
                buf[3::4] = src[3::4]   # A
            payload_data = bytes(buf)
            fmt = GL_RGBA
        elif dds.gl_format == GL_RGB:
            # BGR -> RGB
            src = dds.data
            n = len(src) // 3
            buf = bytearray(n * 3)
            buf[0::3] = src[2::3]
            buf[1::3] = src[1::3]
            buf[2::3] = src[0::3]
            payload_data = bytes(buf)
            fmt = GL_RGB
        else:
            payload_data = dds.data
            fmt = dds.gl_format
        payload = ctypes.create_string_buffer(payload_data,
                                              len(payload_data))
        self.glTexImage2D(GL_TEXTURE_2D, 0, fmt, dds.width, dds.height, 0,
                          fmt, GL_UNSIGNED_BYTE, payload)
