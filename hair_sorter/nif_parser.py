"""
Hairloom NIF Parser — pure Python, zero dependencies
======================================================

Parses Skyrim LE/SE mesh NIFs (Gamebryo 20.2.0.7) using nothing but the
standard library. The layout follows the authoritative sources used by
BodySlide / Outfit Studio / PyNifly (the nifly C++ library) and the
NifTools nif.xml specification:

    - Header: "Gamebryo File Format, Version 20.2.0.7\\n", uint32 version,
      endian byte, user version, numBlocks, BS stream version (34=FO3,
      83=Skyrim LE, 100=Skyrim SE, 130=FO4), creator/export strings,
      block type table (uint16 count), type indices, block sizes,
      string table, group sizes.
    - Blocks are read sequentially; unknown block types are skipped using
      the header's block size table, so one odd block can never break the
      stream position.
    - Every parsed block is cross-checked: bytes consumed must equal the
      declared block size. A mismatch is logged and the stream is
      re-aligned, so later blocks still parse.

Supported block types (what hair meshes use):
    NiNode (+ NiNode-derived)     transforms + children
    NiTriShape / NiTriStrips      geometry objects
    NiTriShapeData/NiTriStripsData vertices, triangles, UVs, normals
    BSTriShape / BSDynamicTriShape  SSE tri-shapes: inline vertex blob,
                  skin partition geometry, or positions in the dynamic
                  data (SMP hairs) -- all merged automatically
    NiSkinInstance / BSDismemberSkinInstance, NiSkinPartition
    BSLightingShaderProperty      shader + texture set link
    BSEffectShaderProperty        effect shader (direct texture string)
    BSShaderTextureSet            texture path list (slot 0 = diffuse)
    NiAlphaProperty               alpha test flag + threshold
"""

import os
import struct


def _flatten3(pts):
    """list of (x,y,z) -> flat tuple of floats."""
    out = []
    for p in pts:
        out.append(p[0]); out.append(p[1]); out.append(p[2])
    return tuple(out)


def _flatten2(pts):
    out = []
    for p in pts:
        out.append(p[0]); out.append(p[1])
    return tuple(out)


class NifParseError(Exception):
    pass


# ---------------------------------------------------------------- reader

class Reader:
    """Little-endian binary reader over a bytes object."""

    def __init__(self, data, pos=0, end=None):
        self.data = data
        self.pos = pos
        self.end = len(data) if end is None else end

    def remaining(self):
        return self.end - self.pos

    def u1(self):
        v = self.data[self.pos]
        self.pos += 1
        return v

    def i1(self):
        v = struct.unpack_from('<b', self.data, self.pos)[0]
        self.pos += 1
        return v

    def u2(self):
        v = struct.unpack_from('<H', self.data, self.pos)[0]
        self.pos += 2
        return v

    def i2(self):
        v = struct.unpack_from('<h', self.data, self.pos)[0]
        self.pos += 2
        return v

    def u4(self):
        v = struct.unpack_from('<I', self.data, self.pos)[0]
        self.pos += 4
        return v

    def i4(self):
        v = struct.unpack_from('<i', self.data, self.pos)[0]
        self.pos += 4
        return v

    def f4(self):
        v = struct.unpack_from('<f', self.data, self.pos)[0]
        self.pos += 4
        return v

    def raw(self, n):
        b = self.data[self.pos:self.pos + n]
        self.pos += n
        return b

    def skip(self, n):
        self.pos += n

    def vec3(self):
        x, y, z = struct.unpack_from('<fff', self.data, self.pos)
        self.pos += 12
        return (x, y, z)

    def vec3s(self, n):
        out = struct.unpack_from('<%df' % (3 * n), self.data, self.pos)
        self.pos += 12 * n
        return out

    def vec2s(self, n):
        out = struct.unpack_from('<%df' % (2 * n), self.data, self.pos)
        self.pos += 8 * n
        return out

    def tri_list(self, n):
        """n triangles, each 3 ushorts -> flat tuple of ushorts."""
        out = struct.unpack_from('<%dH' % (3 * n), self.data, self.pos)
        self.pos += 6 * n
        return out

    def sized_string4(self):
        n = self.u4()
        s = self.raw(n)
        return s.decode('utf-8', 'replace')

    def sized_string1(self):
        n = self.u1()
        s = self.raw(n)
        return s.decode('utf-8', 'replace')

    def check(self, name):
        """Return a struct-packed checker for debugging."""
        return (name, self.pos)


# ---------------------------------------------------------------- header

# NIF version constants (uint32)
V3_1 = 0x03010000
V3_3_0_13 = 0x0330000D
V4_2_2_0 = 0x04020200
V5_0_0_1 = 0x05000001
V5_0_0_6 = 0x05000006
V10_0_1_0 = 0x0A000100
V10_0_1_8 = 0x0A000108
V10_1_0_0 = 0x0A010000
V10_1_0_114 = 0x0A010072
V20_0_0_3 = 0x14000003
V20_0_0_4 = 0x14000004
V20_1_0_1 = 0x14010001
V20_2_0_5 = 0x14020005
V20_2_0_7 = 0x14020007


class NifHeader:
    def __init__(self):
        self.version = 0
        self.user = 0
        self.stream = 0            # BS version: 34 FO3, 83 LE, 100 SE, 130 FO4
        self.num_blocks = 0
        self.block_types = []      # [str]
        self.type_indices = []     # [int]
        self.block_sizes = []      # [int]
        self.strings = []          # [str]
        self.num_groups = 0
        self.header_string = ''
        self.creator = ''
        self.export_info = ''
        self.num_roots = 0
        self.root_refs = []

    # -- version predicates -------------------------------------------
    def is_bethesda(self):
        # nifly: (file == 20.2.0.7 and user >= 11) or OB
        if self.version == V20_2_0_7 and self.user >= 11:
            return True
        return (self.version == 0x14000005 and self.user == 11)  # OB

    def game(self):
        v, u, s = self.version, self.user, self.stream
        if v == V20_2_0_7 and u >= 11:
            if s == 83:
                return 'Skyrim LE'
            if s == 100:
                return 'Skyrim SE'
            if 130 <= s <= 139:
                return 'Fallout 4'
            if s == 155:
                return 'Fallout 76'
            if 11 < s < 83:
                return 'Fallout 3 / NV'
        if v == 0x14000005 and u == 11:
            return 'Oblivion'
        return 'Unknown (%d.%d.%d.%d user=%d stream=%d)' % (
            (v >> 24) & 255, (v >> 16) & 255, (v >> 8) & 255, v & 255, u, s)

    # -- parse ----------------------------------------------------------
    def parse(self, r):
        # 1. header line, terminated by \n
        nl = r.data.find(b'\n', r.pos)
        if nl < 0:
            raise NifParseError('no header line found')
        line = r.data[r.pos:nl].decode('utf-8', 'replace').rstrip('\r')
        r.pos = nl + 1
        self.header_string = line
        if 'NetImmerse' not in line and 'Gamebryo' not in line:
            raise NifParseError('not a NIF file (header: %r)' % line[:60])

        # version numbers may be embedded in the line
        file_ver = 0
        k = line.find(', Version ')
        if k >= 0:
            nums = []
            for part in line[k + 10:].split('.'):
                try:
                    nums.append(int(part.strip()))
                except ValueError:
                    break
            while len(nums) < 4:
                nums.append(0)
            if len(nums) > 4:
                nums = nums[:4]
            file_ver = (nums[0] << 24) | (nums[1] << 16) | (nums[2] << 8) | nums[3]

        # 2. binary version (authoritative)
        if file_ver > 0x03010000:
            v = r.u4()
            if v:
                file_ver = v
        self.version = file_ver
        if self.version < V5_0_0_1:
            raise NifParseError('NIF too old (version 0x%08X)' % self.version)

        # 3. endian
        if self.version >= V20_0_0_3:
            endian = r.u1()
            if endian != 1:
                raise NifParseError('big-endian NIF not supported')

        # 4. user version
        if self.version >= V10_0_1_8:
            self.user = r.u4()

        # 5. num blocks
        self.num_blocks = r.u4()
        if self.num_blocks > 65535 * 8:
            raise NifParseError('implausible block count %d' % self.num_blocks)

        # 6. Bethesda stream version + strings
        if self.is_bethesda():
            self.stream = r.u4()
            self.creator = r.sized_string1()
            if self.stream > 130:
                r.u4()                    # unk int
            e1 = r.sized_string1()
            e2 = r.sized_string1()
            self.export_info = (e1 + ' ' + e2).strip()
            if self.stream == 130:
                r.sized_string1()         # export info 3

        # 7. block type table
        if self.version >= V5_0_0_1:
            ntypes = r.u2()
            self.block_types = [r.sized_string4() for _ in range(ntypes)]
            self.type_indices = [r.u2() for _ in range(self.num_blocks)]

        # 8. block sizes
        if self.version >= V20_2_0_5:
            self.block_sizes = [r.u4() for _ in range(self.num_blocks)]

        # 9. string table
        if self.version >= V20_1_0_1:
            nstrings = r.u4()
            _maxlen = r.u4()
            if nstrings > 100000:
                raise NifParseError('implausible string count')
            self.strings = [r.sized_string4() for _ in range(nstrings)]

        # 10. groups
        if self.version >= V5_0_0_6:
            self.num_groups = r.u4()
            for _ in range(self.num_groups):
                r.u4()

    def block_type(self, i):
        if 0 <= i < len(self.type_indices):
            t = self.type_indices[i]
            if 0 <= t < len(self.block_types):
                return self.block_types[t]
        return None

    def string(self, idx):
        if idx is None:
            return ''
        if 0 <= idx < len(self.strings):
            return self.strings[idx]
        return ''

    def parse_footer(self, r):
        if self.version >= V3_3_0_13:
            self.num_roots = r.u4()
            self.root_refs = [r.u4() for _ in range(self.num_roots)]


# ---------------------------------------------------------------- blocks

# NiNode-derived types we parse as plain NiNode. Their extra fields come
# AFTER the children/effects lists, so reading just the NiNode part is
# always safe. Derived types may legally consume less than the declared
# block size (trailing subclass fields).
DERIVED_NODE_TYPES = {
    'BSMultiBoundNode', 'BSTreeNode', 'BSFadeNode', 'NiSwitchNode',
    'NiLODNode', 'NiSortNode', 'NiBillboardNode', 'BSValueNode',
    'BSOrderedNode', 'BSLeafAnimNode', 'BSDebrisNode', 'BSDamageStage',
    'NiClodNode', 'BSMasterParticleSystem', 'Ni3DAlphaRenderLoopNode',
    'NiBSParentColorNode',
}
NODE_TYPES = DERIVED_NODE_TYPES | {'NiNode'}
GEOM_TYPES = {'NiTriShape', 'NiTriStrips', 'BSTriShape', 'BSDynamicTriShape'}
DATA_TYPES = {'NiTriShapeData', 'NiTriStripsData'}


class Block:
    __slots__ = ('index', 'type', 'start', 'size', 'fields')

    def __init__(self, index, type_name, start, size):
        self.index = index
        self.type = type_name
        self.start = start
        self.size = size
        self.fields = {}


class NifDocument:
    """A parsed NIF file."""

    def __init__(self, path, data=None):
        self.path = path or '<bytes>'
        self._data = data            # optional pre-loaded bytes (BSA)
        self.header = NifHeader()
        self.blocks = []
        self.warnings = []
        self.parents = {}          # block index -> parent index
        self._by_index = {}

    # ------------------------------------------------------------ parse
    def parse(self):
        data = self._data
        if data is None:
            with open(self.path, 'rb') as f:
                data = f.read()
        r = Reader(data)
        self.header.parse(r)

        if self.header.stream >= 130:
            self.warnings.append(
                'FO4+ NIF (stream %d) -- only classic blocks are supported; '
                'unsupported blocks are skipped.' % self.header.stream)

        for i in range(self.header.num_blocks):
            tname = self.header.block_type(i)
            size = self.header.block_sizes[i] if self.header.block_sizes else None
            start = r.pos
            block = Block(i, tname, start, size)
            try:
                if tname in NODE_TYPES:
                    self._read_node(r, block)
                elif tname in GEOM_TYPES:
                    self._read_geometry(r, block)
                elif tname in DATA_TYPES:
                    self._read_geom_data(r, block)
                elif tname == 'BSLightingShaderProperty':
                    self._read_lighting_shader(r, block)
                elif tname == 'BSEffectShaderProperty':
                    self._read_effect_shader(r, block)
                elif tname == 'BSShaderTextureSet':
                    self._read_texture_set(r, block)
                elif tname == 'NiAlphaProperty':
                    self._read_alpha(r, block)
                elif tname in ('BSDismemberSkinInstance', 'NiSkinInstance'):
                    self._read_skin_instance(r, block)
                elif tname == 'NiSkinPartition':
                    self._read_skin_partition(r, block)
                else:
                    if size:
                        r.skip(size)
                    block.fields['skipped'] = True
            except (struct.error, IndexError) as e:
                self.warnings.append(
                    'block %d (%s): parse error at +%d: %s'
                    % (i, tname, r.pos - start, e))

            # cross-check against the declared size
            if size is not None and not block.fields.get('skipped'):
                consumed = r.pos - start
                if consumed != size:
                    # derived nodes legally have trailing subclass fields
                    if tname in DERIVED_NODE_TYPES and consumed < size:
                        pass
                    else:
                        self.warnings.append(
                            'block %d (%s): consumed %d bytes, header says %d'
                            % (i, tname, consumed, size))
            if size is not None:
                r.pos = start + size          # always re-align

            self.blocks.append(block)
            self._by_index[i] = block

        self.header.parse_footer(r)
        self._link_children()
        return self

    # ------------------------------------------------------------ readers
    def _string(self, r, block, key):
        """'string' field: header string table index for 20.2.0.7,
        inline sized string for older files."""
        if self.header.version >= V20_1_0_1:
            idx = r.u4()
            block.fields[key] = self.header.string(idx)
            block.fields[key + '_idx'] = idx
        else:
            block.fields[key] = r.sized_string4()

    def _read_objectnet(self, r, block, leading_shader_type=False):
        """NiObjectNET part. Returns bslsp shader type (or None)."""
        st = None
        if leading_shader_type:
            # BSLightingShaderProperty, user >= 12 & stream <= 139
            st = r.u4()
        self._string(r, block, 'name')
        n = r.u4()
        extras = [r.u4() for _ in range(n)]
        controller = r.u4()
        block.fields['extras'] = [e for e in extras if e != 0xFFFFFFFF]
        block.fields['controller'] = controller
        return st

    def _read_avobject(self, r, block):
        """NiAVObject part (after NiObjectNET)."""
        if self.header.stream > 26 or self.header.stream == 0:
            block.fields['flags'] = r.u4()
        else:
            block.fields['flags'] = r.u2()
        block.fields['translation'] = r.vec3()
        rot = struct.unpack_from('<9f', r.data, r.pos)
        r.pos += 36
        block.fields['rotation'] = rot          # 9 floats, row-major rows
        block.fields['scale'] = r.f4()
        if self.header.version <= V4_2_2_0:
            r.vec3()                            # velocity
        if self.header.stream <= 34 and self.header.stream > 0:
            n = r.u4()
            block.fields['properties'] = [r.u4() for _ in range(n)]
        if self.header.version <= V4_2_2_0:
            if r.u1():
                r.skip(30)                      # bounding volume
        if self.header.version >= V10_0_1_0:
            block.fields['collision'] = r.u4()

    def _read_node(self, r, block):
        self._read_objectnet(r, block)
        self._read_avobject(r, block)
        n = r.u4()
        children = [r.u4() for _ in range(n)]
        block.fields['children'] = children
        if self.header.user <= 12 and self.header.stream < 130:
            ne = r.u4()
            block.fields['effects'] = [r.u4() for _ in range(ne)]
        block.fields['is_node'] = True

    def _read_geometry(self, r, block):
        f = block.fields
        self._read_objectnet(r, block)
        if block.type in ('BSTriShape', 'BSDynamicTriShape'):
            self._read_bstrishape(r, block)
            if block.type == 'BSDynamicTriShape':
                self._read_dynamic_tail(r, block)
            return
        self._read_avobject(r, block)
        # NiGeometry part
        block.fields['data'] = r.u4()
        block.fields['skin'] = r.u4()
        if self.header.version >= V20_2_0_5:
            num_mat = r.u4()
            if num_mat:
                for _ in range(num_mat):
                    r.u4()                      # material name (string idx)
                r.skip(4 * num_mat)             # material extra data
            r.i4()                              # active material
        if self.header.version >= V20_2_0_7:
            r.u1()                              # defaultMatNeedsUpdateFlag
        if self.header.stream > 34 or self.header.stream == 0:
            block.fields['shader_prop'] = r.u4()
            block.fields['alpha_prop'] = r.u4()
        block.fields['is_geom'] = True

    def _read_bstrishape(self, r, block):
        """FO4-style shape that also appears in Skyrim SE meshes written
        by Outfit Studio / nifly. Geometry lives in the block itself;
        skinned SE shapes keep it in their NiSkinPartition instead."""
        f = block.fields
        # NiAVObject part in BSTriShape order (no properties list)
        if self.header.stream > 26 or self.header.stream == 0:
            f['flags'] = r.u4()
        else:
            f['flags'] = r.u2()
        f['translation'] = r.vec3()
        rot = struct.unpack_from('<9f', r.data, r.pos)
        r.pos += 36
        f['rotation'] = rot
        f['scale'] = r.f4()
        f['collision'] = r.u4()
        r.vec3()                                 # bound center
        r.f4()                                   # bound radius
        if self.header.stream > 139:
            r.skip(24)                           # bound min/max
        f['skin'] = r.u4()
        f['shader_prop'] = r.u4()
        f['alpha_prop'] = r.u4()

        vertex_desc = struct.unpack_from('<Q', r.data, r.pos)[0]
        r.pos += 8
        f['vertex_desc'] = vertex_desc

        # triangles
        if self.header.user >= 12 and self.header.stream < 130:
            num_tris = r.u2()
        else:
            num_tris = r.u4()
        f['num_tris'] = num_tris

        num_verts = r.u2()
        f['num_verts'] = num_verts
        data_size = r.u4()
        f['data_size'] = data_size

        if data_size > 0 and num_verts:
            # SE (stream 100) always stores full-precision positions;
            # dataSize/numVerts is the authoritative stride
            self._read_bs_vertex_data(
                r, vertex_desc, num_verts, f,
                force_fullprec=(self.header.stream == 100),
                stride=(data_size // num_verts) if num_verts else None)
            if num_tris:
                f['tris'] = r.tri_list(num_tris)

        # particle data (SE only)
        if self.header.user == 12 and self.header.stream == 100:
            psize = r.u4()
            if psize > 0:
                r.skip(6 * num_verts + 6 * num_verts + 6 * num_tris)
        f['is_geom'] = True

    def _read_dynamic_tail(self, r, block):
        """BSDynamicTriShape tail (nif.xml "Skyrim SE"): u32 dynamicDataSize
        followed by Vector4 elements (16 bytes each: x, y, z = position,
        w = bitangentX). Spec files carry numVertices * 16 bytes; nifly /
        Outfit Studio may store the vertex COUNT in dynamicDataSize instead
        of the byte size, so we accept either and pick the candidate that
        fits the declared block size.

        These Vector4 positions ARE the mesh's vertex data when the shape
        has no inline vertex blob (Outfit Studio writes skinned dynamic
        hairs with dataSize=0 and keeps only UVs/normals/triangles in the
        NiSkinPartition), so the x/y/z part is captured for rendering."""
        f = block.fields
        try:
            remaining = None
            if block.size:
                remaining = (block.start + block.size) - r.pos
            if remaining is not None and remaining < 4:
                return
            dyn_size = r.u4()
            if remaining is not None:
                remaining -= 4

            num_verts = f.get('num_verts') or 0
            candidates = []
            if dyn_size and dyn_size % 16 == 0:
                candidates.append(dyn_size // 16)
            if num_verts:
                candidates.append(num_verts)

            best = None
            for c in candidates:
                if c <= 0 or (remaining is not None and 16 * c > remaining):
                    continue
                if remaining is not None and 16 * c == remaining:
                    best = c
                    break
                if best is None or c > best:
                    best = c
            if not best:
                return

            vals = struct.unpack_from('<%df' % (4 * best), r.data, r.pos)
            r.pos += 16 * best
            out = []
            for i in range(best):
                j = 4 * i
                out.append(vals[j])
                out.append(vals[j + 1])
                out.append(vals[j + 2])
            f['dynamic_verts'] = tuple(out)
        except (struct.error, IndexError):
            pass

    @staticmethod
    def _flag_stride(vflags, main_size, full_prec):
        """Bytes per vertex implied by the VF flags."""
        s = 0
        if vflags & 0x001:                     # VF_VERTEX
            if main_size <= 16:
                s += 16 if full_prec else 8
            else:
                s += main_size
        if vflags & 0x002:                     # VF_UV
            s += 4
        if vflags & 0x008:                     # VF_NORMAL
            s += 4
            if vflags & 0x010:                 # VF_TANGENT
                s += 4
        if vflags & 0x020:                     # VF_COLORS
            s += 4
        if vflags & 0x040:                     # VF_SKINNED
            s += 12
        if vflags & 0x100:                     # VF_EYEDATA
            s += 4
        return s

    def _read_bs_vertex_data(self, r, vertex_desc, num_verts, f,
                             force_fullprec=False, stride=None):
        """Shared per-vertex reader for BSTriShape and NiSkinPartition
        (SE/FO4 vertex blob). VF flags live at bits 44+ of the desc.

        `stride` is the authoritative per-vertex size from the file
        (vertexSize in partitions, dataSize/numVerts in shapes). Some
        files store full-precision positions without setting VF_FULLPREC —
        the stride tells us which it really is."""
        vflags = (vertex_desc >> 44) & 0xFFFF
        main_size = ((vertex_desc >> 8) & 0xFF) * 4
        full_prec = bool(vflags & 0x400) or force_fullprec

        if stride:
            half = self._flag_stride(vflags, main_size, False)
            full = self._flag_stride(vflags, main_size, True)
            if half != stride and full == stride:
                full_prec = True

        has_v = bool(vflags & 0x001)
        has_uv = bool(vflags & 0x002)
        has_n = bool(vflags & 0x008)
        has_t = bool(vflags & 0x010)
        has_c = bool(vflags & 0x020)
        has_sk = bool(vflags & 0x040)
        has_eye = bool(vflags & 0x100)

        verts, uvs, normals = [], [], []
        for i in range(num_verts):
            if has_v:
                if main_size <= 16:
                    if full_prec:
                        x, y, z, _btgx = struct.unpack_from('<4f', r.data, r.pos)
                        r.pos += 16
                        verts.append((x, y, z))
                    else:
                        x, y, z, _btgx = struct.unpack_from('<4e', r.data, r.pos)
                        r.pos += 8
                        verts.append((x, y, z))
                else:
                    x, y, z = struct.unpack_from('<3f', r.data, r.pos)
                    r.pos += 12
                    n_extra = (main_size - 16) // 4
                    if n_extra:
                        r.skip(4 * n_extra)
                    r.f4()                   # bitangentX
                    verts.append((x, y, z))
            if has_uv:
                u, v = struct.unpack_from('<2e', r.data, r.pos)
                r.pos += 4
                uvs.append((u, v))
            if has_n:
                nx, ny, nz = r.raw(3)
                r.u1()                       # bitangentY
                normals.append(((nx - 128) / 127.0,
                                (ny - 128) / 127.0,
                                (nz - 128) / 127.0))
                if has_t:
                    r.skip(4)                # tangent + bitangentZ
            if has_c:
                r.skip(4)
            if has_sk:
                r.skip(8)                    # 4 half-float weights
                r.skip(4)                    # 4 bone indices
            if has_eye:
                r.f4()
        if verts:
            f['verts'] = _flatten3(verts)
            f['num_verts_read'] = len(verts)
        if uvs:
            f['uvs'] = _flatten2(uvs)
        if normals:
            f['normals'] = _flatten3(normals)

    def _read_skin_instance(self, r, block):
        """BSDismemberSkinInstance / NiSkinInstance — we only need the
        skin partition link (SE skinned BSTriShape keeps geometry there)."""
        f = block.fields
        f['skin_data'] = r.u4()
        f['skin_partition'] = r.u4()
        f['skeleton_root'] = r.u4()
        nbones = r.u4()
        r.skip(4 * nbones)
        if block.type == 'BSDismemberSkinInstance':
            nparts = r.u4()
            r.skip(4 * nparts)               # body part lists
        f['is_skin'] = True

    def _read_skin_partition(self, r, block):
        """NiSkinPartition. For SE skinned BSTriShape this carries the
        actual vertex data + triangles."""
        f = block.fields
        nparts = r.u4()
        f['num_partitions'] = nparts
        f['partitions'] = []

        # SE: vertex blob up front
        if self.header.user == 12 and self.header.stream == 100:
            data_size = r.u4()
            vertex_size = r.u4()
            vertex_desc = struct.unpack_from('<Q', r.data, r.pos)[0]
            r.pos += 8
            f['vertex_desc'] = vertex_desc
            if data_size > 0 and vertex_size:
                num_verts = data_size // vertex_size
                if num_verts:
                    self._read_bs_vertex_data(r, vertex_desc, num_verts, f,
                                              stride=vertex_size)

        for p in range(nparts):
            pf = {}
            pf['num_vertices'] = r.u2()
            pf['num_triangles'] = r.u2()
            n_bones = r.u2()
            n_strips = r.u2()
            n_wpv = r.u2()                       # weights per vertex
            r.skip(2 * n_bones)               # bones
            if r.u1():                        # has vertex map
                r.skip(2 * pf['num_vertices'])
            if r.u1():                        # has vertex weights
                # nif.xml: float[numVertices][numWeightsPerVertex]
                r.skip(4 * n_wpv * pf['num_vertices'])
            strip_lens = [r.u2() for _ in range(n_strips)]
            has_faces = r.u1()
            if has_faces:
                for ln in strip_lens:
                    r.skip(2 * ln)            # strips
                if n_strips == 0:
                    pf['triangles'] = r.tri_list(pf['num_triangles'])
            if r.u1():                        # has bone indices
                # nif.xml: byte[numVertices][numWeightsPerVertex]
                r.skip(n_wpv * pf['num_vertices'])
            if self.header.user >= 12:
                r.u1()                        # lod level
                r.u1()                        # global vb
            if self.header.user >= 12 and self.header.stream == 100:
                r.skip(8)                     # partition vertex desc
                if pf['num_triangles']:
                    pf['true_triangles'] = r.tri_list(pf['num_triangles'])
            f['partitions'].append(pf)
        f['is_skinpart'] = True

    def _read_geom_data(self, r, block):
        f = block.fields
        if self.header.version >= V10_1_0_114:
            r.i4()                              # group id
        nverts = r.u2()
        f['num_verts'] = nverts
        r.u1()                                   # keep flags
        r.u1()                                   # compress flags
        has_verts = r.u1()
        if has_verts and nverts:
            f['verts'] = r.vec3s(nverts)
        data_flags = r.u2()
        f['data_flags'] = data_flags
        if self.header.version == V20_2_0_7 and self.header.stream > 34:
            r.u4()                               # material CRC
        has_normals = r.u1()
        if has_normals and nverts:
            f['normals'] = r.vec3s(nverts)
            if data_flags & 0xF000:              # NBT method -> tangents
                r.vec3s(nverts)                  # tangents
                r.vec3s(nverts)                  # bitangents
        r.vec3()                                 # bound center
        r.f4()                                   # bound radius
        if r.u1() and nverts:                   # vertex colors
            r.skip(16 * nverts)
        num_uv = data_flags & 0x1 if self.header.stream >= 34 else (data_flags & 0x3F)
        if num_uv and nverts:
            f['uvs'] = r.vec2s(nverts)
        r.u2()                                   # consistency flags
        r.u4()                                   # additional data ref

        # NiTriBasedGeomData part
        ntris = r.u2()
        f['num_tris'] = ntris

        if block.type == 'NiTriShapeData':
            r.u4()                               # num triangle points
            has_tris = r.u1()
            if has_tris and ntris:
                f['tris'] = r.tri_list(ntris)
            nmg = r.u2()
            for _ in range(nmg):
                cnt = r.u2()
                r.skip(2 * cnt)
        else:  # NiTriStripsData
            nstrips = r.u2()
            lens = [r.u2() for _ in range(nstrips)]
            has_points = r.u1()
            if has_points:
                strips = []
                for ln in lens:
                    pts = struct.unpack_from('<%dH' % ln, r.data, r.pos)
                    r.pos += 2 * ln
                    strips.append(pts)
                f['strips'] = strips
        f['is_data'] = True

    def _read_lighting_shader(self, r, block):
        f = block.fields
        st = self._read_objectnet(r, block, leading_shader_type=True)
        f['shader_type'] = st
        # BSShaderProperty part (user >= 12, stream < 132)
        f['shader_flags1'] = r.u4()
        f['shader_flags2'] = r.u4()
        f['uv_offset'] = (r.f4(), r.f4())
        f['uv_scale'] = (r.f4(), r.f4())
        # BSLightingShaderProperty part
        f['texture_set'] = r.u4()
        r.f4(); r.f4(); r.f4()                   # emissive color
        r.f4()                                   # emissive multiple
        if self.header.stream >= 130:
            r.sized_string4()                    # root material
        r.u4()                                   # texture clamp mode
        r.f4()                                   # alpha
        r.f4()                                   # refraction strength
        r.f4()                                   # glossiness
        r.f4(); r.f4(); r.f4()                   # specular color
        r.f4()                                   # specular strength
        if self.header.user <= 12 and self.header.stream < 130:
            r.f4()                               # softlighting
            r.f4()                               # rimlight power
        if 130 <= self.header.stream <= 139:     # FO4
            r.f4(); r.f4()                       # subsurface rolloff, rimlight
        if self.header.stream >= 130:
            for _ in range(7):                   # wetness etc.
                r.f4()
        # shader-type specific tail
        if st == 1:
            r.f4()                               # env map scale
        elif st == 5:
            r.f4(); r.f4(); r.f4()               # skin tint color
            if self.header.stream >= 130:
                r.f4()
        elif st == 6:
            r.f4(); r.f4(); r.f4()               # hair tint color
        elif st == 7:
            r.f4(); r.f4()                       # max passes, scale
        elif st == 11:
            r.f4(); r.f4(); r.f4(); r.f4(); r.f4()
        elif st == 14:
            r.skip(16)                           # sparkle params
        elif st == 16:
            r.f4(); r.vec3(); r.vec3()
        f['is_shader'] = True

    def _read_effect_shader(self, r, block):
        f = block.fields
        self._read_objectnet(r, block)
        # BSShaderProperty part
        f['shader_flags1'] = r.u4()
        f['shader_flags2'] = r.u4()
        f['uv_offset'] = (r.f4(), r.f4())
        f['uv_scale'] = (r.f4(), r.f4())
        # BSEffectShaderProperty part
        f['source_texture'] = r.sized_string4()
        r.u1()                                   # clamp mode
        r.u1()                                   # lighting influence
        r.u1()                                   # env map min LOD
        r.u1()                                   # unused
        r.f4(); r.f4(); r.f4(); r.f4()           # falloff angles/opacities
        r.skip(16)                               # base color
        r.f4()                                   # base color scale
        r.f4()                                   # soft falloff depth
        f['greyscale_texture'] = r.sized_string4()
        if self.header.stream >= 130:
            r.sized_string4(); r.sized_string4(); r.sized_string4()
            r.f4()
        f['is_shader'] = True
        f['shader_type'] = 100                   # "effect"

    def _read_texture_set(self, r, block):
        n = r.u4()
        block.fields['textures'] = [r.sized_string4() for _ in range(n)]
        block.fields['is_texset'] = True

    def _read_alpha(self, r, block):
        self._read_objectnet(r, block)
        flags = r.u2()
        block.fields['alpha_flags'] = flags
        block.fields['alpha_threshold'] = r.u1()
        block.fields['alpha_blend'] = bool(flags & 0x0001)
        block.fields['alpha_test'] = bool(flags & 0x0200)
        block.fields['is_alpha'] = True

    # ------------------------------------------------------------ linking
    def _link_children(self):
        for b in self.blocks:
            if b.fields.get('is_node'):
                for c in b.fields.get('children', []):
                    if c != 0xFFFFFFFF and c not in self.parents:
                        self.parents[c] = b.index

    def block(self, idx):
        if idx is None or idx == 0xFFFFFFFF:
            return None
        return self._by_index.get(idx)

    # ------------------------------------------------------------ output
    def _world_matrix(self, idx):
        """Compose the world transform of a block from its parent chain.
        Returns (rows, translation) with rows = 3 basis rows * scale, or
        None for identity."""
        chain = []
        cur = idx
        seen = set()
        while cur is not None and cur not in seen:
            seen.add(cur)
            b = self.block(cur)
            if b is None or not (b.fields.get('is_node') or b.fields.get('is_geom')):
                break
            chain.append(b)
            cur = self.parents.get(cur)
        rows = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        t = (0.0, 0.0, 0.0)
        for b in reversed(chain):               # root first
            f = b.fields
            s = f.get('scale', 1.0)
            rot = f.get('rotation', (1, 0, 0, 0, 1, 0, 0, 0, 1))
            # local rows = rotation rows * scale
            r0 = (rot[0] * s, rot[1] * s, rot[2] * s)
            r1 = (rot[3] * s, rot[4] * s, rot[5] * s)
            r2 = (rot[6] * s, rot[7] * s, rot[8] * s)
            lt = f.get('translation', (0.0, 0.0, 0.0))
            # Compose child into parent (row-vector convention):
            # v_world = (v_child @ R_child + t_child) @ R_parent + t_parent
            #         = v_child @ (R_child @ R_parent) + (t_child @ R_parent + t_parent)
            n0 = (r0[0] * rows[0][0] + r0[1] * rows[1][0] + r0[2] * rows[2][0],
                  r0[0] * rows[0][1] + r0[1] * rows[1][1] + r0[2] * rows[2][1],
                  r0[0] * rows[0][2] + r0[1] * rows[1][2] + r0[2] * rows[2][2])
            n1 = (r1[0] * rows[0][0] + r1[1] * rows[1][0] + r1[2] * rows[2][0],
                  r1[0] * rows[0][1] + r1[1] * rows[1][1] + r1[2] * rows[2][1],
                  r1[0] * rows[0][2] + r1[1] * rows[1][2] + r1[2] * rows[2][2])
            n2 = (r2[0] * rows[0][0] + r2[1] * rows[1][0] + r2[2] * rows[2][0],
                  r2[0] * rows[0][1] + r2[1] * rows[1][1] + r2[2] * rows[2][1],
                  r2[0] * rows[0][2] + r2[1] * rows[1][2] + r2[2] * rows[2][2])
            nt = (lt[0] * rows[0][0] + lt[1] * rows[1][0] + lt[2] * rows[2][0] + t[0],
                  lt[0] * rows[0][1] + lt[1] * rows[1][1] + lt[2] * rows[2][1] + t[1],
                  lt[0] * rows[0][2] + lt[1] * rows[1][2] + lt[2] * rows[2][2] + t[2])
            rows, t = (n0, n1, n2), nt
        is_identity = (rows == ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
                        and t == (0.0, 0.0, 0.0))
        return None if is_identity else (rows, t)

    def _partition_geometry(self, shape_fields):
        """SE skinned BSTriShape: the NiSkinPartition carries UVs,
        normals and the "true triangles" -- and for plain skinned shapes
        also the positions. SMP dynamic hairs keep positions in the
        shape's dynamic data instead. Returns a partial fields dict
        (verts/uvs/normals/tris, any of which may be None)."""
        skin = self.block(shape_fields.get('skin'))
        if skin is None or not skin.fields.get('is_skin'):
            return None
        part = self.block(skin.fields.get('skin_partition'))
        if part is None or not part.fields.get('is_skinpart'):
            return None
        pf = part.fields
        if not (pf.get('verts') or pf.get('uvs') or pf.get('normals')):
            return None
        tris = []
        for p in pf.get('partitions', []):
            tt = p.get('true_triangles')
            if not tt and p.get('triangles'):
                tt = p['triangles']
            if tt:
                tris.extend(tt)
        return {
            'verts': pf.get('verts'),
            'uvs': pf.get('uvs'),
            'normals': pf.get('normals'),
            'tris': tuple(tris) if tris else None,
        }

    def shapes(self):
        """Assemble renderable shapes: geometry + data + shader + alpha."""
        out = []
        for b in self.blocks:
            if not b.fields.get('is_geom'):
                continue
            f = b.fields
            if b.type in ('BSTriShape', 'BSDynamicTriShape'):
                # SSE tri-shapes: geometry may live in the block itself
                # (dataSize > 0), in the skin partition (skinned shapes
                # converted by Outfit Studio), or be split: positions in
                # the dynamic data, UVs/normals/triangles in the
                # partition (SMP dynamic hairs).
                df = f
                if not (df.get('verts') and df.get('tris')):
                    pd = self._partition_geometry(f)
                    dyn = f.get('dynamic_verts')
                    if pd or dyn:
                        df = dict(f)         # merged view, never None
                        if pd:
                            for k in ('uvs', 'normals', 'tris'):
                                if not df.get(k) and pd.get(k):
                                    df[k] = pd[k]
                            if not df.get('verts') and pd.get('verts'):
                                df['verts'] = pd['verts']
                        if not df.get('verts') and dyn:
                            df['verts'] = dyn
                if not (df.get('verts') and df.get('tris')):
                    continue
            else:
                data = self.block(f.get('data'))
                if data is None or not data.fields.get('is_data'):
                    continue
                df = data.fields
                if not df.get('verts'):
                    continue
            verts = df.get('verts')
            tris = df.get('tris')
            if not tris and df.get('strips'):
                # triangulate strips
                tris = []
                for pts in df['strips']:
                    n = len(pts)
                    for i in range(2, n):
                        if i & 1:
                            tris += (pts[i], pts[i - 1], pts[i - 2])
                        else:
                            tris += (pts[i - 2], pts[i - 1], pts[i])
            if not tris:
                continue

            # merged sources can disagree on vertex count: drop any
            # triangle that indexes past the vertex array instead of
            # losing the whole shape
            nverts = len(verts) // 3
            if nverts and max(tris) >= nverts:
                keep = []
                for i in range(0, len(tris), 3):
                    if tris[i] < nverts and tris[i + 1] < nverts \
                            and tris[i + 2] < nverts:
                        keep += (tris[i], tris[i + 1], tris[i + 2])
                tris = keep
                if not tris:
                    continue

            # texture: via shader property -> texture set
            diffuse = None
            shader = self.block(f.get('shader_prop'))
            if shader is not None and shader.fields.get('is_shader'):
                if 'texture_set' in shader.fields:
                    ts = self.block(shader.fields['texture_set'])
                    if ts is not None and ts.fields.get('is_texset'):
                        tex = ts.fields.get('textures') or []
                        if tex:
                            diffuse = tex[0]
                elif shader.fields.get('source_texture'):
                    diffuse = shader.fields['source_texture']

            alpha_test, alpha_blend, threshold = False, False, 128
            ap = self.block(f.get('alpha_prop'))
            if ap is not None and ap.fields.get('is_alpha'):
                alpha_test = ap.fields.get('alpha_test', False)
                alpha_blend = ap.fields.get('alpha_blend', False)
                threshold = ap.fields.get('alpha_threshold', 128)

            out.append({
                'name': f.get('name') or b.type,
                'block': b.index,
                'verts': verts,
                'tris': tris,
                'uvs': df.get('uvs'),
                'normals': df.get('normals'),
                'matrix': self._world_matrix(b.index),
                'diffuse': diffuse,
                'alpha_test': alpha_test,
                'alpha_blend': alpha_blend,
                'alpha_threshold': threshold,
            })
        return out

    def summary(self):
        n_shapes = sum(1 for b in self.blocks if b.fields.get('is_geom'))
        n_data = sum(1 for b in self.blocks if b.fields.get('is_data'))
        n_tex = sum(1 for b in self.blocks if b.fields.get('is_texset'))
        skipped = sum(1 for b in self.blocks if b.fields.get('skipped'))
        return ('%s: %d blocks (%d shapes, %d data, %d texsets, %d skipped)'
                % (self.header.game(), len(self.blocks), n_shapes, n_data,
                   n_tex, skipped))


def parse_nif(path):
    return NifDocument(path).parse()


def parse_nif_bytes(data, name='<bytes>'):
    """Parse NIF bytes (e.g. extracted from a BSA)."""
    return NifDocument(name, data).parse()
