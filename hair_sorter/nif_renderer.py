"""
Hairloom 2.1 NIF Thumbnail Renderer
=====================================

Renders front & back studio thumbnails using ONLY PySide6 and OpenGL 3.3+.

Key v2.1 fixes & upgrades:
  - FIXED vertex shader transform: now applies `u_mvp * u_model * vec4(a_pos, 1.0)`
    (previously omitted `u_model`, causing multi-node / offset hair meshes & Extra
    Parts to render misaligned or floating off-center!)
  - Real Skyrim head bust (`femalehead.nif` / `malehead.nif` loaded from
    `Skyrim - Meshes0.bsa` via HeadBustCache) aligned 1:1 in native Skyrim
    character skeleton space — replaces the broken procedural spheres!
  - Proper NiAlphaProperty pass separation:
      * Opaque meshes: Pass 1 solid (depth write ON)
      * Alpha-tested hair cards: Pass 1 crisp core + Pass 2 soft wispy fringe
      * Pure alpha-blended hairlines (alpha_blend without alpha_test): Pass 2
        ONLY so translucent hairlines blend cleanly onto the head instead of
        forming opaque dark helmets!
  - TXST (`diffuse_override`) + `Skyrim/Data/Textures` + `Skyrim/Data/*.bsa`
    texture resolution so vanilla / High Poly Head / recolor textures always load!
"""

import os
import math
import struct
import ctypes
from array import array
from collections import OrderedDict

from PySide6.QtCore import QSize
from PySide6.QtGui import (QSurfaceFormat, QOffscreenSurface,
                           QOpenGLContext, QVector3D, QVector4D, QMatrix4x4)
from PySide6.QtOpenGL import (QOpenGLShaderProgram, QOpenGLShader,
                              QOpenGLFramebufferObject,
                              QOpenGLFramebufferObjectFormat)

from . import nif_parser
from .head_bust import HeadBustCache
from .gl_tex import (GLTextures, parse_dds, parse_dds_blob, GL_TEXTURE_2D)

try:
    import numpy as _np
except ImportError:
    _np = None

CLAY_COLOR = (0.78, 0.68, 0.56)
BUST_COLOR = (0.28, 0.29, 0.33)
BACKGROUND = (0.11, 0.12, 0.14)

MAX_TEX_DIM = 512
TEX_CACHE_MAX_BYTES = 128 * 1024 * 1024
TEX_CACHE_MAX_ENTRIES = 320

# Camera view directions (Skyrim character space: +Z up, -Y or +Y face)
VIEW_FRONT_34 = (0.52, 0.78, 0.24)
VIEW_BACK_34  = (-0.52, -0.78, 0.22)
MARGIN = 1.12
OUTLIER_FACTOR = 4.0

GL_DEPTH_TEST = 0x0B71
GL_LEQUAL = 0x0203
GL_CULL_FACE = 0x0B44
GL_BLEND = 0x0BE2
GL_SRC_ALPHA = 0x0302
GL_ONE_MINUS_SRC_ALPHA = 0x0303
GL_ARRAY_BUFFER = 0x8892
GL_ELEMENT_ARRAY_BUFFER = 0x8893
GL_DYNAMIC_DRAW = 0x88E8
GL_TRIANGLES = 0x0004
GL_UNSIGNED_SHORT = 0x1403
GL_FLOAT = 0x1406
GL_COLOR_BUFFER_BIT = 0x4000
GL_DEPTH_BUFFER_BIT = 0x0100


# =====================================================================
# Texture index (Staging + Skyrim Data loose + Multi-root BSA fallback)
# =====================================================================

class TextureIndex:
    """Index of loose .dds files across staging (MO2 priority-ordered if MO2)
    AND Skyrim/Data/Textures, plus O(1) lazy BSA lookups (including base game BSAs)."""

    def __init__(self, staging_root, bsa_index=None, data_folder=None,
                 manager=None, mo2_profile=None):
        self.by_rel = {}
        self.by_name = {}
        self.bsa_index = bsa_index
        self._bsa_by_name = None
        self.n_bsa_textures = 0
        n = 0

        walk_dirs = []
        if staging_root and os.path.isdir(staging_root):
            used_modlist = False
            if manager == 'mo2':
                try:
                    from . import dependencies
                    ov = dependencies.mo2_overwrite_dir(staging_root)
                    if ov:
                        walk_dirs.append(ov)
                    enabled = dependencies.read_mo2_modlist(
                        staging_root, preferred_profile=mo2_profile
                    )
                    if enabled is not None:
                        used_modlist = True
                        for m in enabled:
                            walk_dirs.append(os.path.join(staging_root, m))
                except Exception:
                    used_modlist = False
            if not used_modlist:
                walk_dirs.append(staging_root)

        if data_folder and os.path.isdir(data_folder):
            for sub in ('Textures', 'textures'):
                dt = os.path.join(data_folder, sub)
                if os.path.isdir(dt):
                    walk_dirs.append(dt)
                    break

        for root_dir in walk_dirs:
            if not os.path.isdir(root_dir):
                continue
            for dirpath, _dirnames, filenames in os.walk(root_dir):
                for f in filenames:
                    if not f.lower().endswith('.dds'):
                        continue
                    full = os.path.join(dirpath, f)
                    low = full.replace('\\', '/').lower()
                    k = low.rfind('/textures/')
                    if k >= 0:
                        self.by_rel.setdefault(low[k + 1:], ('file', full))
                    self.by_name.setdefault(f.lower(), ('file', full))
                    n += 1
        self.count = n

    def resolve(self, texture_path):
        """('file', path) | ('bsa', archive, internal) | None"""
        if not texture_path:
            return None
        low = texture_path.replace('\\', '/').lstrip('/').lower()
        if not low.endswith('.dds'):
            low += '.dds'
        k = low.rfind('textures/')
        key = low[k:] if k >= 0 else ('textures/' + low)

        hit = self.by_rel.get(key)
        if hit is not None:
            return hit
        hit = self._bsa_lookup_rel(key)
        if hit is not None:
            return hit

        base = os.path.basename(low)
        hit = self.by_name.get(base)
        if hit is not None:
            return hit
        self._ensure_bsa_by_name()
        return self._bsa_by_name.get(base)

    def _bsa_lookup_rel(self, key):
        if self.bsa_index is None:
            return None
        internal = key.replace('/', '\\')
        arc = self.bsa_index.which_bsa(internal)
        if arc is not None:
            return ('bsa', arc, internal)
        return None

    def _ensure_bsa_by_name(self):
        if self._bsa_by_name is not None:
            return
        self._bsa_by_name = {}
        if self.bsa_index is not None:
            for arc in self.bsa_index.archives:
                try:
                    for key in arc.files:
                        if not key.lower().endswith('.dds'):
                            continue
                        base = key.rsplit('\\', 1)[-1].lower()
                        self._bsa_by_name.setdefault(base, ('bsa', arc, key))
                        self.n_bsa_textures += 1
                except Exception:
                    continue


# =====================================================================
# Camera math
# =====================================================================

def _vnorm(v):
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _vnormed(v):
    n = _vnorm(v)
    if n < 1e-12:
        return (0.0, 0.0, 1.0)
    return (v[0] / n, v[1] / n, v[2] / n)


def _vcross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _vdot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def trim_outliers(pts):
    """Drop stray vertices far from the bulk of the mesh."""
    n = len(pts)
    if n < 8:
        return pts
    sx = sorted(p[0] for p in pts)
    sy = sorted(p[1] for p in pts)
    sz = sorted(p[2] for p in pts)
    mx, my, mz = sx[n // 2], sy[n // 2], sz[n // 2]
    dists = [math.sqrt((p[0] - mx) ** 2 + (p[1] - my) ** 2 + (p[2] - mz) ** 2)
             for p in pts]
    sd = sorted(dists)
    p90 = sd[int(0.9 * (n - 1))]
    if p90 <= 1e-6:
        return pts
    limit = p90 * OUTLIER_FACTOR
    kept = [p for p, dist in zip(pts, dists) if dist <= limit]
    if len(kept) < n * 0.5:
        return pts
    return kept


def compute_camera(pts, view_dir=VIEW_FRONT_34):
    """Orthographic camera for the given world-space points."""
    pts = trim_outliers(pts)
    if not pts:
        return None
    mn = [min(p[i] for p in pts) for i in range(3)]
    mx = [max(p[i] for p in pts) for i in range(3)]
    center = tuple((mn[i] + mx[i]) / 2.0 for i in range(3))
    radius = _vnorm(tuple(mx[i] - mn[i] for i in range(3))) / 2.0
    if radius <= 1e-6:
        return None

    d = _vnormed(view_dir)
    hint = (0.0, 0.0, 1.0)
    if abs(_vdot(d, hint)) > 0.999:
        hint = (0.0, 1.0, 0.0)
    right = _vnormed(_vcross(d, hint))
    up = _vcross(right, d)

    cx0, cy0, cz0 = center
    rx, ry, rz = right
    ux, uy, uz = up
    xs = [(p[0] - cx0) * rx + (p[1] - cy0) * ry + (p[2] - cz0) * rz for p in pts]
    ys = [(p[0] - cx0) * ux + (p[1] - cy0) * uy + (p[2] - cz0) * uz for p in pts]
    cx = (min(xs) + max(xs)) / 2.0
    cy = (min(ys) + max(ys)) / 2.0
    center = (cx0 + rx * cx + ux * cy,
              cy0 + ry * cx + uy * cy,
              cz0 + rz * cx + uz * cy)
    half = max((max(xs) - min(xs)) / 2.0, (max(ys) - min(ys)) / 2.0)
    if half <= 1e-6:
        return None
    return right, up, d, center, half * MARGIN


# =====================================================================
# Matrix helpers
# =====================================================================

def shape_model_matrix(matrix):
    m = QMatrix4x4()
    if matrix is None:
        m.setToIdentity()
        return m
    rows, t = matrix
    m.setColumn(0, QVector4D(rows[0][0], rows[0][1], rows[0][2], 0.0))
    m.setColumn(1, QVector4D(rows[1][0], rows[1][1], rows[1][2], 0.0))
    m.setColumn(2, QVector4D(rows[2][0], rows[2][1], rows[2][2], 0.0))
    m.setColumn(3, QVector4D(t[0], t[1], t[2], 1.0))
    return m


def _mat_mul(a, b):
    ad = a.data()
    bd = b.data()
    out = [0.0] * 16
    for c in range(4):
        for r in range(4):
            s = 0.0
            for k in range(4):
                s += ad[r + 4 * k] * bd[k + 4 * c]
            out[r + 4 * c] = s
    rm = [out[0], out[4], out[8], out[12],
          out[1], out[5], out[9], out[13],
          out[2], out[6], out[10], out[14],
          out[3], out[7], out[11], out[15]]
    return QMatrix4x4(*rm)


# =====================================================================
# Shaders (FIXED: u_mvp * u_model * a_pos + clean alpha pass modes)
# =====================================================================

_VERT = """
#version 330
in vec3 a_pos;
in vec2 a_uv;
in vec3 a_normal;
uniform mat4 u_mvp;
uniform mat4 u_model;
out vec2 v_uv;
out vec3 v_normal;
void main() {
    v_uv = a_uv;
    v_normal = mat3(u_model) * a_normal;
    gl_Position = u_mvp * u_model * vec4(a_pos, 1.0);
}
"""

_FRAG = """
#version 330
in vec2 v_uv;
in vec3 v_normal;
uniform sampler2D u_diffuse;
uniform bool u_has_texture;
uniform bool u_is_bust;
uniform vec3 u_clay;
uniform vec3 u_view_dir;
uniform vec3 u_key_light;
uniform vec3 u_fill_light;
uniform float u_alpha_ref;
// 0 = solid opaque (bust or opaque shape)
// 1 = alpha-tested core (discard < u_alpha_ref, write depth)
// 2 = soft edge fringe of alpha-tested+blended card (0.06 <= a < u_alpha_ref)
// 3 = pure alpha-blended hairline/fade (draw full alpha softly, no depth write)
uniform int u_alpha_pass;
out vec4 frag;

void main() {
    vec3 n = normalize(v_normal);
    if (!gl_FrontFacing) n = -n;
    vec3 v = normalize(u_view_dir);

    if (u_is_bust) {
        float key = max(0.0, dot(n, normalize(u_key_light)));
        float fill = max(0.0, dot(n, normalize(u_fill_light)));
        float rim = pow(1.0 - max(0.0, dot(n, v)), 2.8);
        vec3 col = u_clay * (0.32 + 0.56 * key + 0.16 * fill) + vec3(0.09, 0.10, 0.12) * rim;
        frag = vec4(col, 1.0);
        return;
    }

    vec4 texel = u_has_texture ? texture(u_diffuse, v_uv) : vec4(u_clay, 1.0);

    float out_a = 1.0;
    if (u_alpha_pass == 1) {
        if (texel.a < u_alpha_ref) discard;
    } else if (u_alpha_pass == 2) {
        if (texel.a >= u_alpha_ref || texel.a < 0.06) discard;
        out_a = clamp(texel.a / max(u_alpha_ref, 0.05), 0.0, 1.0);
    } else if (u_alpha_pass == 3) {
        if (texel.a < 0.03) discard;
        out_a = texel.a;
    }

    vec3 albedo = mix(texel.rgb, pow(max(texel.rgb, vec3(0.001)), vec3(0.90)), 0.45);
    vec3 lk = normalize(u_key_light);
    vec3 lf = normalize(u_fill_light);
    float ndl_key = abs(dot(n, lk));
    float ndl_fill = abs(dot(n, lf));

    // Subtle hair sheen + rim separation for dark hairs
    vec3 h = normalize(lk + v);
    vec3 tangent = normalize(cross(n, vec3(0.0, 0.0, 1.0)) + vec3(0.001, 0.0, 0.0));
    float tdh = dot(tangent, h);
    float sheen = pow(sqrt(max(0.0, 1.0 - tdh * tdh)), 20.0) * 0.18 * (0.35 + 0.65 * ndl_key);
    float rim = pow(1.0 - abs(dot(n, v)), 3.0) * 0.28;

    vec3 lit = albedo * (0.30 + 0.60 * ndl_key + 0.20 * ndl_fill)
             + (albedo * 0.4 + vec3(0.6)) * sheen
             + vec3(0.76, 0.80, 0.88) * rim;

    frag = vec4(clamp(lit, 0.0, 1.0), out_a);
}
"""


# =====================================================================
# The renderer
# =====================================================================

class NifThumbnailRenderer:
    """Renders NIF files to studio-lit PNG thumbnails with zero external deps."""

    def __init__(self, size=320, staging_root=None, data_folder=None,
                 shared=None, bsa_index=None, manager=None, mo2_profile=None,
                 show_head_bust=True, msaa_samples=4):
        self.size = size
        self.staging_root = staging_root
        self.data_folder = data_folder
        self.bsa_index = bsa_index
        self.show_head_bust = show_head_bust
        self.msaa_samples = msaa_samples
        self.tex_index = TextureIndex(
            staging_root, bsa_index, data_folder=data_folder,
            manager=manager, mo2_profile=mo2_profile,
        ) if (staging_root or data_folder or bsa_index) else None
        self.head_busts = HeadBustCache(
            staging_root=staging_root,
            data_folder=data_folder,
            bsa_index=bsa_index,
        )
        self._tex_cache = OrderedDict()
        self._tex_bytes = 0
        self._gl = GLTextures()
        self._white_tid = None
        self._ctx = None
        self._surface = None
        self._fbo = None
        self._prog = None
        self._u1f = None
        self._u1i = None
        self._gl_depth_mask = None
        self._gl_blend_func = None
        self._vao = None
        self._vbo = None
        self._ibo = None
        self._locs = {}
        if shared is None:
            self._acquire_context()

    # -------------------------------------------------------- GL context
    def _acquire_context(self):
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.CoreProfile)
        fmt.setDepthBufferSize(24)
        fmt.setStencilBufferSize(0)
        QSurfaceFormat.setDefaultFormat(fmt)

        self._surface = QOffscreenSurface()
        self._surface.create()
        self._ctx = QOpenGLContext()
        self._ctx.setFormat(fmt)
        if not self._ctx.create():
            fmt.setProfile(QSurfaceFormat.CompatibilityProfile)
            self._ctx.setFormat(fmt)
            if not self._ctx.create():
                raise RuntimeError('Could not create an OpenGL 3.3 context.')
        self._ctx.makeCurrent(self._surface)

        self._gl.init_context()
        gl = self._gl
        for fn in ('glGenBuffers', 'glBindBuffer', 'glBufferData',
                   'glDeleteBuffers', 'glGenVertexArrays',
                   'glBindVertexArray', 'glDeleteVertexArrays',
                   'glEnableVertexAttribArray', 'glVertexAttribPointer'):
            if getattr(gl, fn) is None:
                raise RuntimeError(f'{fn} unavailable from the GL driver')

        try:
            self._gl_depth_mask = gl._lib.glDepthMask
            self._gl_depth_mask.argtypes = [ctypes.c_ubyte]
            self._gl_depth_mask.restype = None
            self._gl_blend_func = gl._lib.glBlendFunc
            self._gl_blend_func.argtypes = [ctypes.c_uint, ctypes.c_uint]
            self._gl_blend_func.restype = None
        except Exception:
            self._gl_depth_mask = None
            self._gl_blend_func = None

        self._u1f = gl.glUniform1f or (lambda loc, val: self._prog.setUniformValue(loc, float(val)))
        self._u1i = gl.glUniform1i or (lambda loc, val: self._prog.setUniformValue(loc, int(val)))

        gl.glEnable(GL_DEPTH_TEST)
        gl.glDepthFunc(GL_LEQUAL)
        gl.glDisable(GL_CULL_FACE)

        self._fbo = None
        for samples in (self.msaa_samples, 0):
            fbo_fmt = QOpenGLFramebufferObjectFormat()
            fbo_fmt.setAttachment(QOpenGLFramebufferObject.Depth)
            if samples > 0:
                fbo_fmt.setSamples(samples)
            cand = QOpenGLFramebufferObject(QSize(self.size, self.size), fbo_fmt)
            if cand.isValid():
                self._fbo = cand
                break
        if self._fbo is None:
            raise RuntimeError('offscreen framebuffer could not be created')

        self._prog = QOpenGLShaderProgram()
        ok1 = self._prog.addShaderFromSourceCode(QOpenGLShader.Vertex, _VERT)
        ok2 = self._prog.addShaderFromSourceCode(QOpenGLShader.Fragment, _FRAG)
        if not (ok1 and ok2 and self._prog.link()):
            raise RuntimeError('shader compile failed: ' + self._prog.log())

        p = self._prog
        self._locs = {
            'a_pos': p.attributeLocation('a_pos'),
            'a_uv': p.attributeLocation('a_uv'),
            'a_normal': p.attributeLocation('a_normal'),
            'u_mvp': p.uniformLocation('u_mvp'),
            'u_model': p.uniformLocation('u_model'),
            'u_diffuse': p.uniformLocation('u_diffuse'),
            'u_has_texture': p.uniformLocation('u_has_texture'),
            'u_is_bust': p.uniformLocation('u_is_bust'),
            'u_clay': p.uniformLocation('u_clay'),
            'u_view_dir': p.uniformLocation('u_view_dir'),
            'u_key_light': p.uniformLocation('u_key_light'),
            'u_fill_light': p.uniformLocation('u_fill_light'),
            'u_alpha_ref': p.uniformLocation('u_alpha_ref'),
            'u_alpha_pass': p.uniformLocation('u_alpha_pass'),
        }

        vao = (ctypes.c_uint * 1)()
        gl.glGenVertexArrays(1, vao)
        self._vao = vao[0]
        gl.glBindVertexArray(self._vao)

        bufs = (ctypes.c_uint * 2)()
        gl.glGenBuffers(2, bufs)
        self._vbo, self._ibo = bufs[0], bufs[1]
        gl.glBindBuffer(GL_ARRAY_BUFFER, self._vbo)
        gl.glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self._ibo)

        gl.glEnableVertexAttribArray(self._locs['a_pos'])
        gl.glVertexAttribPointer(self._locs['a_pos'], 3, GL_FLOAT, 0, 32, ctypes.c_void_p(0))
        gl.glEnableVertexAttribArray(self._locs['a_uv'])
        gl.glVertexAttribPointer(self._locs['a_uv'], 2, GL_FLOAT, 0, 32, ctypes.c_void_p(12))
        gl.glEnableVertexAttribArray(self._locs['a_normal'])
        gl.glVertexAttribPointer(self._locs['a_normal'], 3, GL_FLOAT, 0, 32, ctypes.c_void_p(20))
        gl.glBindVertexArray(0)

        self._white_tid = self._gl.new_texture()
        white = parse_dds_blob(_white_dds())
        self._gl.upload(self._white_tid, white)

    def release(self):
        gl = self._gl
        for tid, _n in self._tex_cache.values():
            if tid:
                gl.delete(tid)
        self._tex_cache = OrderedDict()
        self._tex_bytes = 0
        if self._white_tid:
            gl.delete(self._white_tid)
            self._white_tid = None
        if self._vbo or self._ibo:
            gl.glDeleteBuffers(2, (ctypes.c_uint * 2)(self._vbo or 0, self._ibo or 0))
            self._vbo = self._ibo = None
        if self._vao:
            gl.glDeleteVertexArrays(1, (ctypes.c_uint * 1)(self._vao))
            self._vao = None
        self._fbo = None
        if self._ctx:
            self._ctx.doneCurrent()
            self._ctx.deleteLater()
        if self._surface:
            self._surface.deleteLater()

    # -------------------------------------------------------- textures
    def _get_texture(self, tex_path):
        if not self.tex_index or not tex_path:
            return None
        resolved = self.tex_index.resolve(tex_path)
        if resolved is None:
            return None
        if resolved in self._tex_cache:
            self._tex_cache.move_to_end(resolved)
            return self._tex_cache[resolved][0]
        tid = None
        nbytes = 0
        if resolved[0] == 'file':
            dds = parse_dds(resolved[1], max_dim=MAX_TEX_DIM)
        else:
            blob = resolved[1].read(resolved[2])
            dds = parse_dds_blob(blob, max_dim=MAX_TEX_DIM) if blob else None
        if dds is not None:
            tid = self._gl.new_texture()
            if not self._gl.upload(tid, dds):
                self._gl.delete(tid)
                tid = None
            nbytes = dds.pixel_bytes or 0
        self._tex_cache[resolved] = (tid, nbytes)
        if tid:
            self._tex_bytes += nbytes
            self._evict_textures()
        return tid

    def _evict_textures(self):
        while (len(self._tex_cache) > 1 and
               (self._tex_bytes > TEX_CACHE_MAX_BYTES or
                len(self._tex_cache) > TEX_CACHE_MAX_ENTRIES)):
            _k, (tid, nbytes) = self._tex_cache.popitem(last=False)
            if tid:
                self._gl.delete(tid)
                self._tex_bytes -= nbytes

    # -------------------------------------------------------- geometry
    @staticmethod
    def _compute_normals(verts, tris):
        n = len(verts) // 3
        if _np is not None:
            v = _np.asarray(verts, dtype=_np.float32).reshape((n, 3))
            t = _np.asarray(tris, dtype=_np.int32).reshape((-1, 3))
            v0 = v[t[:, 0]]
            fn = _np.cross(v[t[:, 1]] - v0, v[t[:, 2]] - v0)
            acc = _np.zeros_like(v)
            _np.add.at(acc, t[:, 0], fn)
            _np.add.at(acc, t[:, 1], fn)
            _np.add.at(acc, t[:, 2], fn)
            ln = _np.linalg.norm(acc, axis=1, keepdims=True)
            ln = _np.where(ln < 1e-12, 1.0, ln)
            return (acc / ln).ravel().tolist()

        acc = [0.0] * (3 * n)
        for i in range(0, len(tris), 3):
            a, b, c = tris[i] * 3, tris[i + 1] * 3, tris[i + 2] * 3
            ax, ay, az = verts[a], verts[a + 1], verts[a + 2]
            e1x, e1y, e1z = verts[b] - ax, verts[b + 1] - ay, verts[b + 2] - az
            e2x, e2y, e2z = verts[c] - ax, verts[c + 1] - ay, verts[c + 2] - az
            fx = e1y * e2z - e1z * e2y
            fy = e1z * e2x - e1x * e2z
            fz = e1x * e2y - e1y * e2x
            for vi in (a, b, c):
                acc[vi] += fx
                acc[vi + 1] += fy
                acc[vi + 2] += fz
        out = [0.0] * (3 * n)
        for i in range(n):
            j = 3 * i
            ln = math.sqrt(acc[j] * acc[j] + acc[j + 1] * acc[j + 1]
                           + acc[j + 2] * acc[j + 2]) or 1.0
            out[j] = acc[j] / ln
            out[j + 1] = acc[j + 1] / ln
            out[j + 2] = acc[j + 2] / ln
        return out

    def _world_points(self, shape):
        verts = shape['verts']
        m = shape['matrix']
        if m is None:
            return [(verts[i], verts[i + 1], verts[i + 2])
                    for i in range(0, len(verts), 3)]
        rows, t = m
        r0, r1, r2 = rows
        tx, ty, tz = t
        return [
            (verts[i] * r0[0] + verts[i + 1] * r1[0] + verts[i + 2] * r2[0] + tx,
             verts[i] * r0[1] + verts[i + 1] * r1[1] + verts[i + 2] * r2[1] + ty,
             verts[i] * r0[2] + verts[i + 1] * r1[2] + verts[i + 2] * r2[2] + tz)
            for i in range(0, len(verts), 3)
        ]

    # -------------------------------------------------------- rendering
    def render_nifs(self, nif_paths, out_png_path, back_png_path=None,
                    gender=None, diffuse_override=None):
        """Parse NIF(s), render front 3/4 (and optional back 3/4) thumbnails.
        Returns (True, {'vert_count': int}) or (False, reason_str)."""
        shapes = []
        warnings = []
        block_hist = {}

        for item in nif_paths:
            if isinstance(item, tuple):
                name, blob = item
            else:
                name = item
                if not os.path.isfile(item):
                    continue
                try:
                    with open(item, 'rb') as fh:
                        blob = fh.read()
                except OSError as e:
                    warnings.append(f'{os.path.basename(name)}: {e}')
                    continue
            try:
                doc = nif_parser.parse_nif_bytes(blob, name)
            except Exception as e:
                warnings.append(f'{os.path.basename(name)}: {e}')
                continue
            warnings.extend(doc.warnings[:4])
            for b in doc.blocks:
                block_hist[b.type] = block_hist.get(b.type, 0) + 1
            for s in doc.shapes():
                if diffuse_override and not s.get('diffuse'):
                    s['diffuse'] = diffuse_override
                elif diffuse_override:
                    # TXST on HDPT overrides the NIF's default diffuse texture
                    s['diffuse'] = diffuse_override
                shapes.append(s)

        if not shapes:
            reason = 'no geometry found'
            if block_hist:
                hist = ', '.join(f'{t}x{n}' for t, n in
                                 sorted(block_hist.items(),
                                        key=lambda kv: -kv[1])[:8])
                reason += f' [{hist}]'
            if warnings:
                reason += ' -- ' + '; '.join(warnings[:2])
            return False, reason

        return self.render_geometry(
            shapes, out_png_path, back_png_path=back_png_path, gender=gender
        )

    def render_geometry(self, shapes, out_png_path, back_png_path=None, gender=None):
        hair_pts = []
        for s in shapes:
            hair_pts.extend(self._world_points(s))
        if not hair_pts:
            return False, 'degenerate geometry'

        trimmed_hair = trim_outliers(hair_pts)
        frame_pts = list(trimmed_hair)
        prepared = []

        if self.show_head_bust:
            bust_shapes, bust_pts = self.head_busts.get_bust_for_hair(
                trimmed_hair, gender=gender
            )
            if bust_shapes:
                for bs in bust_shapes:
                    p = self._prepare_shape(bs)
                    if p is not None:
                        prepared.append(p)
                if bust_pts:
                    frame_pts.extend(bust_pts)

        for s in shapes:
            p = self._prepare_shape(s)
            if p is not None:
                prepared.append(p)

        if not any(not p['is_bust'] for p in prepared):
            return False, 'nothing drawable'

        ok_front = self._render_view(frame_pts, prepared, VIEW_FRONT_34, out_png_path)
        if not ok_front:
            return False, f'could not render/write {out_png_path}'

        if back_png_path:
            self._render_view(frame_pts, prepared, VIEW_BACK_34, back_png_path)

        return True, {'vert_count': len(hair_pts)}

    def _prepare_shape(self, s):
        verts = s['verts']
        tris = s['tris']
        n = len(verts) // 3
        if n == 0 or not tris or max(tris) >= n:
            return None
        uvs = s['uvs'] if s['uvs'] is not None and len(s['uvs']) == 2 * n \
            else [0.0] * (2 * n)
        normals = s['normals'] if s['normals'] is not None \
            and len(s['normals']) == 3 * n \
            else self._compute_normals(verts, tris)

        inter = array_interleave(verts, uvs, normals, n)
        idx = idx_bytes(tris)
        tid = None if s.get('is_bust') else self._get_texture(s.get('diffuse'))

        alpha_test = bool(s.get('alpha_test'))
        alpha_blend = bool(s.get('alpha_blend'))
        if alpha_test:
            ref = max(0.05, min(0.95, (s.get('alpha_threshold', 128)) / 255.0))
        else:
            ref = 0.28

        return {
            'inter_buf': ctypes.create_string_buffer(inter, len(inter)),
            'inter_len': len(inter),
            'idx_buf': ctypes.create_string_buffer(idx, len(idx)),
            'idx_len': len(idx),
            'n_idx': len(tris),
            'model': shape_model_matrix(s.get('matrix')),
            'tid': tid,
            'alpha_test': alpha_test,
            'alpha_blend': alpha_blend,
            'alpha_ref': ref,
            'is_bust': bool(s.get('is_bust')),
        }

    def _render_view(self, pts, prepared, view_dir, out_png_path):
        gl = self._gl
        prog = self._prog
        locs = self._locs

        cam = compute_camera(pts, view_dir=view_dir)
        if cam is None:
            return False
        right, up, forward, center, half = cam

        eye = (center[0] + forward[0] * half * 4.0,
               center[1] + forward[1] * half * 4.0,
               center[2] + forward[2] * half * 4.0)
        view = QMatrix4x4()
        view.lookAt(QVector3D(*eye), QVector3D(*center), QVector3D(*up))
        proj = QMatrix4x4()
        proj.ortho(-half, half, -half, half, -half * 10.0, half * 10.0)
        mvp = _mat_mul(proj, view)

        key_light = _vnormed((
            forward[0] * 0.72 + right[0] * 0.48 + up[0] * 0.50,
            forward[1] * 0.72 + right[1] * 0.48 + up[1] * 0.50,
            forward[2] * 0.72 + right[2] * 0.48 + up[2] * 0.50,
        ))
        fill_light = _vnormed((
            forward[0] * 0.45 - right[0] * 0.75 + up[0] * 0.25,
            forward[1] * 0.45 - right[1] * 0.75 + up[1] * 0.25,
            forward[2] * 0.45 - right[2] * 0.75 + up[2] * 0.25,
        ))

        gl.glViewport(0, 0, self.size, self.size)
        self._fbo.bind()
        gl.glClearColor(*BACKGROUND, 1.0)
        gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)

        prog.bind()
        prog.setUniformValue(locs['u_mvp'], mvp)
        prog.setUniformValue(locs['u_view_dir'], QVector3D(*forward))
        prog.setUniformValue(locs['u_key_light'], QVector3D(*key_light))
        prog.setUniformValue(locs['u_fill_light'], QVector3D(*fill_light))
        self._u1i(locs['u_diffuse'], 0)

        gl.glBindVertexArray(self._vao)

        # Pass 1: Solid bust + opaque / alpha-tested hair cores (depth write ON)
        gl.glDisable(GL_BLEND)
        if self._gl_depth_mask:
            self._gl_depth_mask(1)
        for p in prepared:
            if p['is_bust']:
                self._draw_prepared(p, alpha_pass=0)
            elif p['alpha_blend'] and not p['alpha_test'] and p['tid']:
                # Pure alpha-blended hairline/fade: skip opaque pass!
                continue
            else:
                self._draw_prepared(p, alpha_pass=1 if p['tid'] else 0)

        # Pass 2: Soft alpha-blended hairlines & wispy card edges (depth write OFF)
        if self._gl_depth_mask and self._gl_blend_func:
            gl.glEnable(GL_BLEND)
            self._gl_blend_func(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
            self._gl_depth_mask(0)
            for p in prepared:
                if p['is_bust'] or not p['tid']:
                    continue
                if p['alpha_blend'] and not p['alpha_test']:
                    self._draw_prepared(p, alpha_pass=3)
                elif p['alpha_blend'] and p['alpha_test']:
                    self._draw_prepared(p, alpha_pass=2)
            self._gl_depth_mask(1)
            gl.glDisable(GL_BLEND)

        gl.glBindVertexArray(0)
        img = self._fbo.toImage()
        self._fbo.release()
        return img.save(out_png_path, 'PNG')

    def _draw_prepared(self, p, alpha_pass):
        gl = self._gl
        prog = self._prog
        locs = self._locs

        gl.glBindBuffer(GL_ARRAY_BUFFER, self._vbo)
        gl.glBufferData(GL_ARRAY_BUFFER, p['inter_len'], p['inter_buf'], GL_DYNAMIC_DRAW)
        gl.glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self._ibo)
        gl.glBufferData(GL_ELEMENT_ARRAY_BUFFER, p['idx_len'], p['idx_buf'], GL_DYNAMIC_DRAW)

        prog.setUniformValue(locs['u_model'], p['model'])
        if p['is_bust']:
            self._u1i(locs['u_is_bust'], 1)
            self._u1i(locs['u_has_texture'], 0)
            prog.setUniformValue(locs['u_clay'], QVector3D(*BUST_COLOR))
            gl.glBindTexture(GL_TEXTURE_2D, self._white_tid)
        else:
            self._u1i(locs['u_is_bust'], 0)
            prog.setUniformValue(locs['u_clay'], QVector3D(*CLAY_COLOR))
            if p['tid']:
                gl.glBindTexture(GL_TEXTURE_2D, p['tid'])
                self._u1i(locs['u_has_texture'], 1)
            else:
                gl.glBindTexture(GL_TEXTURE_2D, self._white_tid)
                self._u1i(locs['u_has_texture'], 0)

        self._u1f(locs['u_alpha_ref'], p['alpha_ref'])
        self._u1i(locs['u_alpha_pass'], alpha_pass)
        gl.glDrawElements(GL_TRIANGLES, p['n_idx'], GL_UNSIGNED_SHORT, ctypes.c_void_p(0))


# =====================================================================
# Fast buffer packing helpers
# =====================================================================

def array_interleave(verts, uvs, normals, n):
    if _np is not None:
        out = _np.empty((n, 8), dtype='<f4')
        out[:, 0:3] = _np.asarray(verts, dtype='<f4').reshape((n, 3))
        out[:, 3:5] = _np.asarray(uvs, dtype='<f4').reshape((n, 2))
        out[:, 5:8] = _np.asarray(normals, dtype='<f4').reshape((n, 3))
        return out.tobytes()

    buf = bytearray(32 * n)
    mv = memoryview(buf)
    pack = struct.pack_into
    off = 0
    for i in range(n):
        j3 = 3 * i
        j2 = 2 * i
        pack('<8f', mv, off,
             verts[j3], verts[j3 + 1], verts[j3 + 2],
             uvs[j2], uvs[j2 + 1],
             normals[j3], normals[j3 + 1], normals[j3 + 2])
        off += 32
    return bytes(buf)


def idx_bytes(idx):
    if _np is not None:
        return _np.asarray(idx, dtype='<u2').tobytes()
    a = array('H', idx)
    if struct.pack('<H', 1) != array('H', [1]).tobytes():
        a.byteswap()
    return a.tobytes()


def _white_dds():
    hdr = bytearray(128)
    hdr[0:4] = b'DDS '
    struct.pack_into('<I', hdr, 4, 124)
    struct.pack_into('<I', hdr, 8, 0x1000 | 0x2 | 0x80000)
    struct.pack_into('<I', hdr, 12, 8)
    struct.pack_into('<I', hdr, 16, 8)
    struct.pack_into('<I', hdr, 76, 32)
    struct.pack_into('<I', hdr, 80, 0x41)
    struct.pack_into('<4s', hdr, 84, b'\x00\x00\x00\x00')
    struct.pack_into('<I', hdr, 88, 32)
    struct.pack_into('<IIII', hdr, 92,
                     0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    return bytes(hdr) + bytes([255, 255, 255, 255] * 64)
