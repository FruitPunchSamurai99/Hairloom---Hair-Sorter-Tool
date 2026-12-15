r"""
bsa_reader.py v4 - pure-stdlib Skyrim SE/LE BSA reader for Hairloom.
=======================================================================

WHY v4
    v3 opened every archive but silently failed EVERY lookup. Root cause
    (confirmed against three references: UESP "Skyrim Mod:Archive File
    Format", the bethesda-structs/BAE parser, and nifskope's bsa.cpp):
    the v3 header was shifted by one field. The real header field 3 is
    folderRecordsOffset (= 36), which v3 read as archiveFlags - so every
    "flag" read was 0x24, the include-file-names bit was never set and
    every name lookup bailed out immediately. v3 also assumed 16-byte
    folder records, but Skyrim SE (v105) folder records are 24 bytes.

REAL v104/v105 layout (per the references above):

    Header (36 bytes = magic + 8 u32):
        'BSA\0', version u32 (0x69 SSE, 0x68 LE/FO3/FNV),
        folderRecordsOffset u32 (always 36 in practice), archiveFlags,
        folderCount, fileCount, totalFolderNameLength, totalFileNameLength,
        fileFlags (low 16 bits meaningful)
    Folder records (folderCount * N at folderRecordsOffset):
        v105: 24 bytes = nameHash u64, fileCount u32, pad u32,
              offset u64 (ignored - parsed sequentially, like nifskope)
        v104: 16 bytes = nameHash u64, fileCount u32, offset u32
    Then, per folder IN ORDER (the "directory blocks"):
        [u8 nameLength][folder name bytes incl. trailing NUL]  (if flag 0x1)
        followed by fileCount x 16-byte file records
        (nameHash u64, sizeFlags u32, dataOffset u32 - ABSOLUTE from
        file start)
    Then the file-name blob (totalFileNameLength bytes, NUL-terminated
    strings in the same order as the file records were read).
    Then the file data blocks. Compressed entries (sizeFlags bit
    0x40000000 XOR archiveFlags bit 0x4) = u32 original size + LZ4
    block stream (v105) or zlib stream (v104).

    Parsing is strictly validated: folder counts must add up to fileCount,
    the directory blocks must be consumed exactly, the name count must
    match, and every data offset must land after the index area and
    inside the file. If the primary record size (24/24) fails those
    checks the alternate size (16) is tried; a mislabelled archive is
    self-healed instead of producing silent garbage.

    Extracted bytes are magic-checked (NIF/DDS) so a wrong offset or a
    failed decode surfaces as a miss, never as corrupt geometry.

API (exactly what render_builtin.py / nif_renderer.py call):
    BsaIndex(staging_root)
    idx.count / idx.bad_count / idx.bad_reasons / idx.archives
    BsaIndex.internal_path_for(disk_path)      (staticmethod)
    idx.read(internal_path, mod_hint=None)     -> bytes | None
    arc.files        dict-like: internal key -> (offset, sizeFlags)
    arc.read(key)    -> bytes | None
    (plus find/has/lookup/get aliases, __contains__, __getitem__)
"""
import os
import struct
import sys
import zlib
from collections import OrderedDict

# ---- layout constants ------------------------------------------------------
HEADER_FMT = "<4s8I"          # magic + 8 x uint32 = 36 bytes
HEADER_SIZE = 36
FILE_REC_FMT = "<QII"         # hash, sizeFlags, offset - 16 bytes
FILE_REC_SIZE = 16

SUPPORTED_VERSIONS = (0x69, 0x68)   # SSE, LE/FO3/FNV

# archive flags
ARCH_DIR_NAMES   = 0x001      # include folder names
ARCH_FILE_NAMES  = 0x002      # include file names
ARCH_COMPRESSED  = 0x004      # files compressed by default
ARCH_EMBED_NAMES = 0x100      # file data blocks prefixed with bstring name

# file sizeFlags
FILE_COMPRESSED_BIT = 0x40000000   # inverts the archive default
FILE_SIZE_MASK      = 0x3FFFFFFF   # low 30 bits = stored size

DATA_CACHE_MAX_BYTES = 8 * 1024 * 1024     # extracted bytes kept per archive
DATA_CACHE_MAX_ENTRIES = 128


class BSAError(Exception):
    pass


# ---- magic validation ------------------------------------------------------
def _magic_checkable(name):
    low = name.lower()
    return low.endswith(".nif") or low.endswith(".dds")


def _looks_valid(name, data):
    """Validate extracted bytes by file magic so a wrong offset / bad decode
    is caught instead of returning garbage."""
    if not data:
        return False
    low = str(name).lower()
    head = data[:96]
    if low.endswith(".nif"):
        hl = head.lower()
        return (b"file format" in hl) or (b"netimmerse" in hl) \
            or (b"gamebryo" in hl)
    if low.endswith(".dds"):
        return data[:4] == b"DDS "
    return True   # unknown extension: accept


# ---- pure-Python LZ4 block decompression -----------------------------------
def lz4_block_decompress(src, expected_len=None):
    """Decode an LZ4 *block* (not frame) - the format SSE BSAs use.

    Sequence: token (high nibble = literal length, low nibble = match
    length - 4), literals..., then unless this is the last sequence:
    2-byte LE offset, optional match-length extension bytes, then the
    match. Length fields of 15 continue into 0xFF-chained extension bytes.
    The block ends with a literals-only sequence (no offset).
    """
    if not isinstance(src, (bytes, bytearray)):
        raise ValueError("lz4: src must be bytes")
    dst = bytearray()
    i, n = 0, len(src)
    while i < n:
        token = src[i]; i += 1
        lit_len = token >> 4
        if lit_len == 15:
            while True:
                b = src[i]; i += 1
                lit_len += b
                if b != 255:
                    break
        if lit_len:
            if i + lit_len > n:
                raise ValueError("lz4: literal overrun")
            dst += src[i:i + lit_len]
            i += lit_len
        if i >= n:
            break                      # last sequence: literals only
        if i + 2 > n:
            raise ValueError("lz4: truncated offset")
        offset = src[i] | (src[i + 1] << 8); i += 2
        if offset == 0:
            raise ValueError("lz4: zero offset")
        match_len = (token & 0x0F) + 4
        if (token & 0x0F) == 15:
            while True:
                b = src[i]; i += 1
                match_len += b
                if b != 255:
                    break
        start = len(dst) - offset
        if start < 0:
            raise ValueError("lz4: offset before start")
        if offset >= match_len:
            dst += dst[start:start + match_len]
        else:                          # overlapping match: byte-wise copy
            for k in range(match_len):
                dst.append(dst[start + k])
        if expected_len is not None and len(dst) > expected_len:
            raise ValueError("lz4: output overrun")
    if expected_len is not None and len(dst) != expected_len:
        raise ValueError("lz4: length mismatch %d != %d" % (len(dst),
                                                            expected_len))
    return bytes(dst)


def _robust_zlib(blob):
    """zlib stream, tolerating stray prefix bytes some tools write."""
    for skip in (0, 4, 2, 6):
        if skip >= len(blob):
            break
        try:
            out = zlib.decompressobj().decompress(blob[skip:])
            if out:
                return out
        except zlib.error:
            continue
    try:
        return zlib.decompress(blob)
    except zlib.error:
        return None


def _norm_key(path):
    """Archive-internal key: lowercase, backslash separators, no borders."""
    return str(path).replace("/", "\\").strip("\\").lower()


# ---- single-archive reader --------------------------------------------------
class BSAReader:
    """One .bsa archive.

    The index (folder/file records + names) is parsed eagerly - for mod
    archives that is a few KB to a few hundred KB and gives exact
    validation. File DATA is read and decompressed on demand and kept in
    a small LRU cache (shared textures repeat between hairs).
    """

    def __init__(self, path):
        self.path = path
        self._f = open(path, "rb")
        self._file_size = os.path.getsize(path)
        self._cache = OrderedDict()          # key -> bytes
        self._cache_bytes = 0
        self.version = 0
        self.archive_flags = 0
        self.folder_count = 0
        self.file_count = 0
        self.files = {}                      # key -> (dataOffset, sizeFlags)
        self._parse()

    # -- parse ----------------------------------------------------------------
    def _parse(self):
        f = self._f
        head = f.read(HEADER_SIZE)
        if len(head) < HEADER_SIZE or head[:4] != b"BSA\x00":
            raise BSAError("not a BSA (bad magic %r)" % head[:4])
        vals = struct.unpack(HEADER_FMT, head)
        (version, dir_off, aflags, folder_count, file_count,
         folder_names_len, file_names_len, file_flags) = vals[1:9]
        if version not in SUPPORTED_VERSIONS:
            raise BSAError("unsupported version 0x%x (supported: 0x69 SSE, "
                           "0x68 LE)" % version)
        if not (aflags & ARCH_FILE_NAMES):
            raise BSAError("archive stores no file names - cannot look up")
        self.version = version
        self.archive_flags = aflags
        self.folder_count = folder_count
        self.file_count = file_count
        if dir_off < HEADER_SIZE or dir_off > 4096:
            dir_off = HEADER_SIZE            # sanity; spec says 36

        primary = 24 if version == 0x69 else 16
        last_err = None
        for recsize in dict.fromkeys((primary, 24, 16)):
            try:
                files = self._parse_records(dir_off, recsize, aflags,
                                            folder_count, file_count,
                                            folder_names_len, file_names_len)
            except BSAError as e:
                last_err = e
                continue
            self.files = files
            self._recsize = recsize
            return
        raise last_err or BSAError("unparseable directory")

    def _parse_records(self, dir_off, recsize, aflags, folder_count,
                       file_count, folder_names_len, file_names_len):
        """Strict sequential parse of records + names. Raises BSAError on
        any inconsistency; returns {key: (offset, sizeFlags)}."""
        f = self._f
        f.seek(dir_off)
        recs = f.read(folder_count * recsize)
        if len(recs) < folder_count * recsize:
            raise BSAError("truncated folder records (recsize=%d)" % recsize)
        counts = [struct.unpack_from("<I", recs, i * recsize + 8)[0]
                  for i in range(folder_count)]
        if sum(counts) != file_count:
            raise BSAError("folder counts %d != fileCount %d "
                           "(recsize=%d)" % (sum(counts), file_count, recsize))

        # exact size of the directory-blocks section:
        # names incl. NULs + 1 length prefix per folder + 16 B per record
        block_len = folder_names_len + folder_count + file_count * FILE_REC_SIZE
        blocks = f.read(block_len)
        if len(blocks) < block_len:
            raise BSAError("truncated directory blocks (recsize=%d)" % recsize)

        names_pos = dir_off + folder_count * recsize + block_len
        f.seek(names_pos)
        names_blob = f.read(file_names_len)
        if len(names_blob) < file_names_len:
            raise BSAError("truncated file-name block")
        names = names_blob.split(b"\x00")
        if names and names[-1] == b"":
            names.pop()
        if len(names) != file_count:
            raise BSAError("name count %d != fileCount %d"
                           % (len(names), file_count))

        files = {}
        pos = 0
        n = 0
        include_dirs = bool(aflags & ARCH_DIR_NAMES)
        for cnt in counts:
            if include_dirs:
                if pos >= len(blocks):
                    raise BSAError("directory block overrun")
                name_len = blocks[pos]
                folder_name = blocks[pos + 1:pos + 1 + name_len]
                if len(folder_name) < name_len:
                    raise BSAError("truncated folder name")
                pos += 1 + name_len
                fkey = _norm_key(folder_name.rstrip(b"\x00")
                                 .decode("cp1252", "replace"))
            else:
                fkey = ""
            for _ in range(cnt):
                if pos + FILE_REC_SIZE > len(blocks):
                    raise BSAError("file record overrun")
                size_flags, offset = struct.unpack_from("<II", blocks,
                                                        pos + 8)
                pos += FILE_REC_SIZE
                nm = names[n].decode("cp1252", "replace") if n < len(names) \
                    else ""
                n += 1
                key = (fkey + "\\" + nm) if fkey else nm
                files[_norm_key(key)] = (offset, size_flags)
        if pos != len(blocks):
            raise BSAError("directory blocks not consumed exactly "
                           "(%d of %d, recsize=%d)" % (pos, len(blocks),
                                                       recsize))

        # data offsets are absolute and must land after the index area
        data_start = names_pos + file_names_len
        for off, sf in files.values():
            size = sf & FILE_SIZE_MASK
            if off < data_start:
                raise BSAError("data offset %d inside index area "
                               "(recsize=%d)" % (off, recsize))
            if off + size > self._file_size:
                raise BSAError("data extent past EOF (recsize=%d)" % recsize)
        return files

    # -- lookup ----------------------------------------------------------------
    def has(self, rel_path):
        return _norm_key(rel_path) in self.files

    def find(self, rel_path):
        """File bytes or None. Never raises. Transparently decompresses."""
        key = _norm_key(rel_path)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached
        rec = self.files.get(key)
        if rec is None:
            return None
        offset, size_flags = rec
        raw_size = size_flags & FILE_SIZE_MASK
        if raw_size == 0:
            return b""
        f = self._f
        f.seek(offset)
        raw = f.read(raw_size)
        if len(raw) != raw_size:
            return None
        # data blocks may carry an embedded bstring name (flag 0x100)
        if self.archive_flags & ARCH_EMBED_NAMES:
            if not raw:
                return None
            pos = 1 + raw[0]
            if pos > len(raw):
                return None
            raw = raw[pos:]
        compressed = bool(size_flags & FILE_COMPRESSED_BIT) \
            ^ bool(self.archive_flags & ARCH_COMPRESSED)
        data = self._resolve_compression(key, raw, compressed)
        if data is not None:
            self._cache[key] = data
            self._cache_bytes += len(data)
            while (self._cache_bytes > DATA_CACHE_MAX_BYTES or
                   len(self._cache) > DATA_CACHE_MAX_ENTRIES) and self._cache:
                _k, v = self._cache.popitem(last=False)
                self._cache_bytes -= len(v)
        return data

    read = find

    def which(self, rel_path):
        """self if this archive holds the path, else None."""
        return self if self.has(rel_path) else None

    # -- listing ------------------------------------------------------------------
    def list_files(self):
        return list(self.files.keys())

    def list_paths(self, suffix=None):
        if suffix:
            sfx = suffix.lower()
            return [k for k in self.files if k.endswith(sfx)]
        return self.list_files()

    def list_hair_nifs(self):
        return [k for k in self.files
                if k.endswith(".nif") and "\\hair\\" in k]

    files_dict = property(list_files)   # v3 compat name (list of keys)

    def __iter__(self):
        return iter(self.files)

    def __len__(self):
        return len(self.files)

    # -- internals ----------------------------------------------------------------
    def _resolve_compression(self, name, raw, want):
        """True file bytes from `raw`. Handles LZ4 with 4-byte original-size
        prefix (SSE), zlib (LE), prefixless streams and inverted flags -
        every candidate is validated by file magic so bad decodes surface
        as misses, never as silent garbage."""
        if not raw:
            return raw
        magic_known = _magic_checkable(name)
        plain_ok = _looks_valid(name, raw)
        if not want and plain_ok:
            return raw
        if len(raw) > 4:
            exp = struct.unpack_from("<I", raw, 0)[0]
            body = raw[4:]
            if 0 < exp <= 0x40000000 and len(body) <= exp + 64:
                if self.version == 0x69:                    # LZ4 (SSE)
                    try:
                        d = lz4_block_decompress(body, exp)
                        if (not magic_known or _looks_valid(name, d)):
                            return d
                    except Exception:
                        pass
                else:                                       # zlib (LE)
                    d = _robust_zlib(body)
                    if d is not None and len(d) == exp \
                            and (not magic_known or _looks_valid(name, d)):
                        return d
                # cross-try both codecs: some tools mix them
                try:
                    d = lz4_block_decompress(body, exp)
                    if (not magic_known or _looks_valid(name, d)):
                        return d
                except Exception:
                    pass
                d = _robust_zlib(body)
                if d is not None and (not magic_known or
                                      _looks_valid(name, d)):
                    return d
        if magic_known and not plain_ok:                    # prefixless
            try:
                d = lz4_block_decompress(raw, None)
                if _looks_valid(name, d):
                    return d
            except Exception:
                pass
            d = _robust_zlib(raw)
            if d is not None and _looks_valid(name, d):
                return d
        return None          # flagged compressed but nothing decoded: miss

    def close(self):
        try:
            self._f.close()
        except Exception:
            pass


# ---- multi-archive facade used by render_builtin.py --------------------------
class BsaIndex:
    """All .bsa files under a staging folder.

    render_builtin.py contract:
        idx.count / idx.bad_count / idx.bad_reasons / idx.archives
        idx.read(internal_path, mod_hint)   -> bytes | None
        BsaIndex.internal_path_for(disk_path) -> internal key | None
    """

    def __init__(self, root_or_paths, extra_roots=None, quiet=False):
        raw_paths = []
        if isinstance(root_or_paths, (str, os.PathLike)):
            if os.path.isdir(root_or_paths):
                raw_paths.extend(_scan_dir(root_or_paths))
        elif root_or_paths:
            for item in root_or_paths:
                if not item:
                    continue
                if os.path.isdir(item):
                    raw_paths.extend(_scan_dir(item))
                elif str(item).lower().endswith(".bsa") and os.path.isfile(item):
                    raw_paths.append(str(item))

        if extra_roots:
            for root in extra_roots:
                if root and os.path.isdir(root):
                    raw_paths.extend(_scan_dir(root))

        # Deduplicate BSAs (important for Vortex where staging BSAs are
        # hardlinked into Skyrim/Data — keep staging priority first, avoid
        # opening identical archives twice).
        paths = []
        seen_names = set()
        seen_real = set()
        for p in raw_paths:
            rp = os.path.realpath(p).lower()
            bn = os.path.basename(p).lower()
            if rp in seen_real:
                continue
            # If the same filename + same file size already exists in staging,
            # skip the deployed duplicate in Skyrim/Data.
            try:
                sig = (bn, os.path.getsize(p))
            except OSError:
                sig = (bn, -1)
            if sig in seen_names:
                continue
            seen_real.add(rp)
            seen_names.add(sig)
            paths.append(p)

        self.root = root_or_paths if isinstance(root_or_paths, str) else None
        self.readers = []
        self.failed = []
        for p in paths:
            try:
                self.readers.append(BSAReader(p))
            except Exception as e:
                self.failed.append((p, str(e)))
        self.count = len(self.readers)
        self.bad_count = len(self.failed)
        self.bad_reasons = ["%s: %s" % (os.path.basename(p), e)
                            for p, e in self.failed][:30]
        self._n_files = sum(len(r.files) for r in self.readers)
        # Fast O(1) lookup table: normalized internal path -> first BSAReader
        self._file_map = {}
        for r in self.readers:
            for k in r.files:
                self._file_map.setdefault(k, r)
        if not quiet:
            print("[BsaIndex] %d bsa(s) opened, %d failed, %d files"
                  % (self.count, self.bad_count, self._n_files))

    # -- attributes -----------------------------------------------------------
    @property
    def archives(self):
        return self.readers

    @property
    def good_count(self):
        return self.count

    ok_count = good_count

    @property
    def failed_count(self):
        return self.bad_count

    @property
    def total_count(self):
        return len(self.readers) + len(self.failed)

    bsa_count = total_count

    @property
    def file_count(self):
        return self._n_files

    def __len__(self):
        return len(self.readers)

    # -- lookup -----------------------------------------------------------------
    def _ordered(self, mod_hint):
        """Readers with BSAs inside the hinted mod folder first."""
        if not mod_hint:
            return self.readers
        hint = str(mod_hint).lower().replace("/", "\\").strip("\\")
        first, seen = [], set()
        for r in self.readers:
            if hint and hint in r.path.lower().replace("/", "\\"):
                first.append(r)
                seen.add(id(r))
        return first + [r for r in self.readers if id(r) not in seen]

    def read(self, rel_path, mod_hint=None):
        """File bytes or None. Never raises. mod_hint makes that mod's
        archives win when several hold the path; falls back to O(1) map."""
        key = _norm_key(rel_path)
        if mod_hint:
            hint = str(mod_hint).lower().replace("/", "\\").strip("\\")
            for r in self.readers:
                if hint and hint in r.path.lower().replace("/", "\\"):
                    if key in r.files:
                        data = r.read(key)
                        if data is not None:
                            return data
        r = self._file_map.get(key)
        if r is not None:
            data = r.read(key)
            if data is not None:
                return data
        # Fallback scan if first reader failed decode
        for r2 in self.readers:
            if r2 is r or key not in r2.files:
                continue
            data = r2.read(key)
            if data is not None:
                return data
        return None

    def find(self, rel_path):
        return self.read(rel_path)

    lookup = find
    get = find
    get_file = find
    find_file = find
    read_file = find
    extract = find
    extract_file = find

    def has(self, rel_path):
        return _norm_key(rel_path) in self._file_map

    def __contains__(self, rel_path):
        return self.has(rel_path)

    def __getitem__(self, rel_path):
        return self.find(rel_path)

    def which_bsa(self, rel_path):
        """The first BSAReader holding this path, or None (O(1))."""
        return self._file_map.get(_norm_key(rel_path))

    # -- listing -------------------------------------------------------------------
    def list_paths(self, suffix=None):
        out = []
        for r in self.readers:
            out.extend(r.list_paths(suffix))
        return out

    list_files = list_paths

    def nif_paths(self):
        return self.list_paths(".nif")

    @property
    def nif_count(self):
        return sum(1 for k in self.nif_paths())

    def stats(self):
        return {
            "bsas_total": self.total_count,
            "bsas_ok": self.count,
            "bsas_failed": self.bad_count,
            "files_total": self._n_files,
            "compressed_archives": sum(1 for r in self.readers
                                       if r.archive_flags & ARCH_COMPRESSED),
        }

    # -- helpers -----------------------------------------------------------------
    @staticmethod
    def internal_path_for(disk_path):
        """Full disk path -> BSA-internal key ('meshes\\...') or None."""
        if not disk_path:
            return None
        low = str(disk_path).replace("/", "\\").lower()
        for root in ("meshes\\", "textures\\", "scripts\\", "sound\\",
                     "interface\\", "grass\\", "music\\", "strings\\",
                     "shadersfx\\", "lodsettings\\", "dialogueviews\\"):
            k = low.rfind(root)
            if k >= 0:
                return low[k:]
        return None


# ---- diagnostic CLI ------------------------------------------------------------
def _scan_dir(root):
    out = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            if fn.lower().endswith(".bsa"):
                out.append(os.path.join(dirpath, fn))
    return out


def _diagnose(root):
    paths = _scan_dir(root)
    if not paths:
        print("no .bsa files under %s" % root)
        return
    print("found %d .bsa files under %s\n" % (len(paths), root))
    ok = comp = fail = hair_bsas = extracted = 0
    for p in paths:
        short = os.path.basename(p)
        try:
            b = BSAReader(p)
        except Exception as e:
            fail += 1
            print("[FAIL] %-48s %s" % (short, e))
            continue
        ok += 1
        if b.archive_flags & ARCH_COMPRESSED:
            comp += 1
        nifs = [k for k in b.files if k.endswith(".nif")]
        hair_nifs = [k for k in nifs if "\\hair\\" in k]
        if hair_nifs:
            hair_bsas += 1
        ext = ""
        if nifs:
            try:
                d = b.read(nifs[0])          # decompression happens here
                if d is None:
                    ext = "extract FAIL (no valid decode)"
                elif _looks_valid(nifs[0], d):
                    ext = "extract OK (%dB)" % len(d)
                    extracted += 1
                else:
                    ext = "extracted but BAD magic (%dB)" % len(d)
            except Exception as e:
                ext = "extract FAIL: %s" % e
        print("[OK]   %-48s v=0x%x rec=%dB fl=0x%x fold=%d files=%d "
              "nifs=%d hair=%s | %s"
              % (short, b.version, b._recsize, b.archive_flags,
                 b.folder_count, len(b.files), len(nifs),
                 "YES" if hair_nifs else "no", ext))
        for s in hair_nifs[:3]:
            print("         -", s)
        b.close()
    print("\nSUMMARY: %d ok, %d failed, %d compressed archives, %d contain "
          "hair meshes, %d first-nif extracts clean"
          % (ok, fail, comp, hair_bsas, extracted))


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if len(sys.argv) < 2:
        print("usage: python bsa_reader.py <mods-folder>")
        print('example: python bsa_reader.py "D:/Vortex Mods/skyrimse"')
        sys.exit(1)
    _diagnose(sys.argv[1])
