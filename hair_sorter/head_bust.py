"""
Hairloom 2.1 Real Skyrim Head Bust Loader
==========================================

Loads Skyrim's ACTUAL anatomical head meshes (`femalehead.nif` / `malehead.nif`)
directly from your game files (`Skyrim - Meshes0.bsa` or loose override in
staging / Skyrim Data) instead of procedural shapes.

Because Skyrim hair meshes are authored in the exact same character skeleton
coordinate space as `femalehead.nif` / `malehead.nif`, the real head bust
aligns anatomically with skull, ears, forehead, and jawline!

If a hair has exotic/non-standard scale or the game head mesh isn't found,
returns None cleanly (never draws fake spheres).
"""

import os
from . import nif_parser

FEMALE_HEAD_REL = r'meshes\actors\character\character assets\femalehead.nif'
MALE_HEAD_REL   = r'meshes\actors\character\character assets\malehead.nif'


def _transform_points(verts, matrix):
    if matrix is None:
        return [(verts[i], verts[i + 1], verts[i + 2]) for i in range(0, len(verts), 3)]
    rows, t = matrix
    r0, r1, r2 = rows
    tx, ty, tz = t
    return [
        (verts[i] * r0[0] + verts[i + 1] * r1[0] + verts[i + 2] * r2[0] + tx,
         verts[i] * r0[1] + verts[i + 1] * r1[1] + verts[i + 2] * r2[1] + ty,
         verts[i] * r0[2] + verts[i + 1] * r1[2] + verts[i + 2] * r2[2] + tz)
        for i in range(0, len(verts), 3)
    ]


class HeadBustCache:
    """Loads and caches Skyrim's real female/male head NIFs once per session."""

    def __init__(self, staging_root=None, data_folder=None, bsa_index=None):
        self.staging_root = staging_root
        self.data_folder = data_folder
        self.bsa_index = bsa_index
        self._cache = {}  # 'female' | 'male' -> dict | None

    def _find_head_bytes(self, rel_path):
        rel_slash = rel_path.replace('\\', '/')
        # 1. Loose file in Skyrim Data
        if self.data_folder and os.path.isdir(self.data_folder):
            cand = os.path.join(self.data_folder, rel_slash)
            if os.path.isfile(cand):
                try:
                    with open(cand, 'rb') as f:
                        return f.read()
                except OSError:
                    pass
        # 2. BSA archive (Skyrim - Meshes0.bsa or High Poly Head / mod BSA)
        if self.bsa_index is not None:
            blob = self.bsa_index.read(rel_path)
            if blob:
                return blob
            # Some BSAs omit leading 'meshes\'
            if rel_path.lower().startswith('meshes\\'):
                blob = self.bsa_index.read(rel_path[7:])
                if blob:
                    return blob
        return None

    def _load(self, kind):
        if kind in self._cache:
            return self._cache[kind]
        rel = MALE_HEAD_REL if kind == 'male' else FEMALE_HEAD_REL
        blob = self._find_head_bytes(rel)
        if not blob and kind == 'male':
            blob = self._find_head_bytes(FEMALE_HEAD_REL)
        if not blob:
            self._cache[kind] = None
            return None

        try:
            doc = nif_parser.parse_nif_bytes(blob, rel)
            shapes = doc.shapes()
        except Exception:
            self._cache[kind] = None
            return None

        if not shapes:
            self._cache[kind] = None
            return None

        # Bake head shapes into world space with a tiny 0.985 inward shrink
        # around head centroid so tight hairlines never Z-fight the scalp.
        raw_pts = []
        baked_shapes = []
        for s in shapes:
            pts = _transform_points(s['verts'], s.get('matrix'))
            raw_pts.extend(pts)
            baked_shapes.append((s, pts))

        if not raw_pts:
            self._cache[kind] = None
            return None

        mn = [min(p[i] for p in raw_pts) for i in range(3)]
        mx = [max(p[i] for p in raw_pts) for i in range(3)]
        center = [(mn[i] + mx[i]) * 0.5 for i in range(3)]

        out_shapes = []
        out_pts = []
        shrink = 0.985
        cx, cy, cz = center
        for s, pts in baked_shapes:
            flat_v = []
            for x, y, z in pts:
                sx = cx + (x - cx) * shrink
                sy = cy + (y - cy) * shrink
                sz = cz + (z - cz) * shrink
                flat_v.extend((sx, sy, sz))
                out_pts.append((sx, sy, sz))
            # Transform normals if present
            nrms = s.get('normals')
            m = s.get('matrix')
            if nrms is not None and m is not None and len(nrms) == len(flat_v):
                rows, _t = m
                r0, r1, r2 = rows
                wn = []
                for i in range(0, len(nrms), 3):
                    nx, ny, nz = nrms[i], nrms[i + 1], nrms[i + 2]
                    wn.extend((
                        nx * r0[0] + ny * r1[0] + nz * r2[0],
                        nx * r0[1] + ny * r1[1] + nz * r2[1],
                        nx * r0[2] + ny * r1[2] + nz * r2[2],
                    ))
                nrms = wn

            out_shapes.append({
                'verts': flat_v,
                'tris': s['tris'],
                'uvs': None,
                'normals': nrms,
                'matrix': None,
                'diffuse': None,
                'alpha_test': False,
                'alpha_blend': False,
                'is_bust': True,
            })

        entry = {
            'shapes': out_shapes,
            'pts': out_pts,
            'mn': mn,
            'mx': mx,
            'center': center,
        }
        self._cache[kind] = entry
        return entry

    def get_bust_for_hair(self, hair_pts, gender=None):
        """Return (bust_shapes, bust_pts) aligned to `hair_pts`, or (None, None)
        if no real Skyrim head mesh is available or hair scale is incompatible."""
        if not hair_pts:
            return None, None
        kind = 'male' if (gender and str(gender).lower() == 'male') else 'female'
        head = self._load(kind)
        if head is None:
            return None, None

        h_mn, h_mx, h_c = head['mn'], head['mx'], head['center']
        m_xs = [p[0] for p in hair_pts]
        m_ys = [p[1] for p in hair_pts]
        m_zs = [p[2] for p in hair_pts]
        m_mn = (min(m_xs), min(m_ys), min(m_zs))
        m_mx = (max(m_xs), max(m_ys), max(m_zs))
        m_w = m_mx[0] - m_mn[0]
        m_cx = (m_mn[0] + m_mx[0]) * 0.5
        m_cy = (m_mn[1] + m_mx[1]) * 0.5

        # Sanity-check scale: standard Skyrim head width is ~15-17 units.
        # Reject wildly scaled meshes (e.g. 0.1x or 10x scale) so bust never breaks framing.
        if m_w < 3.5 or m_w > 65.0:
            return None, None

        # Case A (standard Skyrim skeleton space): hair Z overlaps head Z
        # and XY is centered near the Skyrim head axis -> exact 1:1 native fit!
        if (m_mx[2] >= h_mn[2] - 8.0 and m_mn[2] <= h_mx[2] + 15.0
                and abs(m_cx - h_c[0]) <= 16.0 and abs(m_cy - h_c[1]) <= 18.0):
            return head['shapes'], head['pts']

        # Case B (head-local origin NIF, Z near 0): translate real head mesh
        # purely by offset (never stretches/distorts the head!).
        if 7.0 <= m_w <= 36.0 and abs(m_mx[2]) < 45.0:
            # Estimate crown top via 95th percentile Z to ignore stray antenna spikes
            sz = sorted(m_zs)
            crown_z = sz[int(0.95 * (len(sz) - 1))]
            dx = m_cx - h_c[0]
            dy = m_cy - h_c[1]
            dz = (crown_z - 1.2) - h_mx[2]
            shifted_shapes = []
            shifted_pts = []
            for s in head['shapes']:
                v = s['verts']
                sv = []
                for i in range(0, len(v), 3):
                    nx, ny, nz = v[i] + dx, v[i + 1] + dy, v[i + 2] + dz
                    sv.extend((nx, ny, nz))
                    shifted_pts.append((nx, ny, nz))
                ns = dict(s)
                ns['verts'] = sv
                shifted_shapes.append(ns)
            return shifted_shapes, shifted_pts

        # Otherwise skip bust rather than misaligning
        return None, None
