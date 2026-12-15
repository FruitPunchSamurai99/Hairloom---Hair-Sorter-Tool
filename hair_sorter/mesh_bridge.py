"""
Hairloom 2.1 Interactive 3D Mesh Bridge
========================================

Extracts a hair's 3D geometry (NIF + Extra Parts + real Skyrim head bust)
and diffuse texture (with TXST override + Skyrim Data BSA support) for the
Gallery's real-time 360° WebGL 3D Inspector.
"""

import base64
import struct
from array import array

from . import nif_parser
from . import gl_tex
from . import nif_renderer


def _dds_blob_to_png_data_url(blob, max_dim=256):
    dds = gl_tex.parse_dds_blob(blob, max_dim=max_dim)
    if dds is None:
        return None
    w, h = dds.width, dds.height
    rgba = None
    if dds.compressed:
        fmt = dds.gl_format
        if fmt == gl_tex.GL_COMPRESSED_RGB_S3TC_DXT1:
            rgba = gl_tex._decode_bc1(dds.data, w, h)
        elif fmt == gl_tex.GL_COMPRESSED_RGBA_S3TC_DXT3:
            rgba = gl_tex._decode_bc2(dds.data, w, h)
        elif fmt == gl_tex.GL_COMPRESSED_RGBA_S3TC_DXT5:
            rgba = gl_tex._decode_bc3(dds.data, w, h)
    else:
        if dds.gl_format == gl_tex.GL_RGBA and len(dds.data) >= w * h * 4:
            if dds.swap_bgra:
                b = bytearray(dds.data[:w * h * 4])
                b[0::4], b[2::4] = b[2::4], b[0::4]
                rgba = bytes(b)
            else:
                rgba = dds.data[:w * h * 4]
    if rgba is None:
        return None

    try:
        from PySide6.QtGui import QImage
        from PySide6.QtCore import QBuffer, QIODevice
        img = QImage(rgba, w, h, w * 4, QImage.Format_RGBA8888)
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        img.save(buf, 'PNG')
        b64 = base64.b64encode(bytes(buf.data())).decode('ascii')
        return f'data:image/png;base64,{b64}'
    except Exception:
        return None


def _pack_f32_b64(vals):
    a = array('f', vals)
    if struct.pack('<f', 1.0) != array('f', [1.0]).tobytes():
        a.byteswap()
    return base64.b64encode(a.tobytes()).decode('ascii')


def _pack_u16_b64(vals):
    a = array('H', vals)
    if struct.pack('<H', 1) != array('H', [1]).tobytes():
        a.byteswap()
    return base64.b64encode(a.tobytes()).decode('ascii')


def extract_hair_mesh_payload(hair, staging, bsa_index=None, tex_index=None,
                              head_busts=None):
    """Build a compact JSON-serializable 3D scene payload for WebGL preview."""
    import render_builtin

    loose, blobs = render_builtin.gather_mesh_sources(hair, staging, bsa_index)
    if not loose and not blobs:
        return {'ok': False, 'error': 'No .nif mesh found on disk or in BSA'}

    diffuse_override = hair.get('diffuse_override')
    raw_shapes = []
    for item in loose + blobs:
        if isinstance(item, tuple):
            name, blob = item
        else:
            name = item
            try:
                with open(item, 'rb') as f:
                    blob = f.read()
            except OSError:
                continue
        try:
            doc = nif_parser.parse_nif_bytes(blob, name)
            for s in doc.shapes():
                if diffuse_override:
                    s['diffuse'] = diffuse_override
                raw_shapes.append(s)
        except Exception:
            continue

    if not raw_shapes:
        return {'ok': False, 'error': 'NIF contained no renderable geometry'}

    all_pts = []
    out_shapes = []
    tex_url_cache = {}

    for s in raw_shapes:
        verts = s['verts']
        tris = s['tris']
        n = len(verts) // 3
        if n == 0 or not tris or max(tris) >= n:
            continue
        m = s.get('matrix')
        if m is not None:
            rows, t = m
            r0, r1, r2 = rows
            tx, ty, tz = t
            wverts = []
            for i in range(0, len(verts), 3):
                x, y, z = verts[i], verts[i + 1], verts[i + 2]
                wx = x * r0[0] + y * r1[0] + z * r2[0] + tx
                wy = x * r0[1] + y * r1[1] + z * r2[1] + ty
                wz = x * r0[2] + y * r1[2] + z * r2[2] + tz
                wverts.extend((wx, wy, wz))
                all_pts.append((wx, wy, wz))
        else:
            wverts = list(verts)
            for i in range(0, len(verts), 3):
                all_pts.append((verts[i], verts[i + 1], verts[i + 2]))

        if s['normals'] is not None and len(s['normals']) == 3 * n:
            if m is not None:
                rows, _t = m
                r0, r1, r2 = rows
                wnorms = []
                sn = s['normals']
                for i in range(0, len(sn), 3):
                    nx, ny, nz = sn[i], sn[i + 1], sn[i + 2]
                    wnorms.extend((
                        nx * r0[0] + ny * r1[0] + nz * r2[0],
                        nx * r0[1] + ny * r1[1] + nz * r2[1],
                        nx * r0[2] + ny * r1[2] + nz * r2[2],
                    ))
                normals = wnorms
            else:
                normals = s['normals']
        else:
            normals = nif_renderer.NifThumbnailRenderer._compute_normals(wverts, tris)

        uvs = s['uvs'] if s['uvs'] is not None and len(s['uvs']) == 2 * n \
            else [0.0] * (2 * n)

        tex_url = None
        diff = s.get('diffuse')
        if diff and tex_index is not None:
            if diff in tex_url_cache:
                tex_url = tex_url_cache[diff]
            else:
                res = tex_index.resolve(diff)
                if res is not None:
                    blob = None
                    if res[0] == 'file':
                        try:
                            with open(res[1], 'rb') as f:
                                blob = f.read()
                        except OSError:
                            blob = None
                    else:
                        blob = res[1].read(res[2])
                    if blob:
                        tex_url = _dds_blob_to_png_data_url(blob, max_dim=256)
                tex_url_cache[diff] = tex_url

        alpha_test = bool(s.get('alpha_test'))
        alpha_blend = bool(s.get('alpha_blend'))
        alpha_ref = max(0.05, min(0.95, s.get('alpha_threshold', 128) / 255.0)) \
            if alpha_test else 0.28

        out_shapes.append({
            'pos_b64': _pack_f32_b64(wverts),
            'nrm_b64': _pack_f32_b64(normals),
            'uv_b64': _pack_f32_b64(uvs),
            'idx_b64': _pack_u16_b64(tris),
            'n_idx': len(tris),
            'tex_url': tex_url,
            'alpha_test': alpha_test,
            'alpha_blend': alpha_blend,
            'alpha_ref': alpha_ref,
        })

    if not out_shapes or not all_pts:
        return {'ok': False, 'error': 'Degenerate geometry'}

    trimmed = nif_renderer.trim_outliers(all_pts)
    frame_pts = list(trimmed)

    bust_list = []
    if head_busts is not None:
        bust_shapes, bust_pts = head_busts.get_bust_for_hair(
            trimmed, gender=hair.get('gender')
        )
        if bust_shapes:
            for bs in bust_shapes:
                n = len(bs['verts']) // 3
                bn = bs['normals'] if bs['normals'] and len(bs['normals']) == 3 * n \
                    else nif_renderer.NifThumbnailRenderer._compute_normals(bs['verts'], bs['tris'])
                bust_list.append({
                    'pos_b64': _pack_f32_b64(bs['verts']),
                    'nrm_b64': _pack_f32_b64(bn),
                    'idx_b64': _pack_u16_b64(bs['tris']),
                    'n_idx': len(bs['tris']),
                })
            if bust_pts:
                frame_pts.extend(bust_pts)

    mn = [min(p[i] for p in frame_pts) for i in range(3)]
    mx = [max(p[i] for p in frame_pts) for i in range(3)]
    center = [(mn[i] + mx[i]) * 0.5 for i in range(3)]
    radius = max(
        ((mx[0] - mn[0]) ** 2 + (mx[1] - mn[1]) ** 2 + (mx[2] - mn[2]) ** 2) ** 0.5 * 0.5,
        1.0,
    )

    return {
        'ok': True,
        'center': center,
        'radius': radius,
        'busts': bust_list,
        'shapes': out_shapes,
    }
