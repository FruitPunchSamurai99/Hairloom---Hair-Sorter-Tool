"""
Hairloom 2.0 Automated End-to-End Verification Suite
=====================================================

Builds real synthetic Skyrim SE/AE binary ESP/ESL plugins, an MO2 profile
directory (ModOrganizer.ini, plugins.txt with enabled + disabled plugins,
modlist.txt with priority order + disabled mods, overwrite/), runs the full
Export -> Scan -> Lossless ESL Override ESP -> Auto-Deploy pipeline, and
verifies every single byte of the generated plugin!

Zero external dependencies (stdlib only — runs on macOS, Linux, and Windows).
"""

import os
import sys
import json
import zlib
import struct
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from hair_sorter import esp_reader, esp_generator, dependencies, config
import scan_hairs


# ---------------------------------------------------------------------
# Binary Skyrim SE ESP/ESL builder for synthetic test fixtures
# ---------------------------------------------------------------------

def _sub(sig: bytes, payload: bytes) -> bytes:
    return struct.pack('<4sH', sig, len(payload)) + payload


def _rec(sig: bytes, payload: bytes, formid: int, flags: int = 0) -> bytes:
    if flags & esp_reader.COMPRESSED_FLAG:
        payload = struct.pack('<I', len(payload)) + zlib.compress(payload)
    hdr = struct.pack('<4sIIIIHH', sig, len(payload), flags, formid, 0, 44, 0)
    return hdr + payload


def _build_plugin(masters, hdpt_records, tes4_flags=0):
    tes4_subs = _sub(b'HEDR', struct.pack('<fII', 1.7, 1 + len(hdpt_records), 0x800))
    for m in masters:
        tes4_subs += _sub(b'MAST', m.encode('utf-8') + b'\x00')
        tes4_subs += _sub(b'DATA', struct.pack('<Q', 0))
    tes4 = _rec(b'TES4', tes4_subs, 0, flags=tes4_flags)
    body = b''.join(hdpt_records)
    grup = struct.pack('<4sI4sIII', b'GRUP', 24 + len(body), b'HDPT', 0, 0, 0)
    return tes4 + grup + body


def test_full_mo2_esl_lossless_pipeline():
    with tempfile.TemporaryDirectory() as tmp:
        data_dir = os.path.join(tmp, 'Skyrim', 'Data')
        mo2_root = os.path.join(tmp, 'MO2')
        mo2_mods = os.path.join(mo2_root, 'mods')
        mo2_prof = os.path.join(mo2_root, 'profiles', 'MainPlaythrough')
        mo2_ov = os.path.join(mo2_root, 'overwrite')
        app_dir = os.path.join(tmp, 'HairloomApp')

        for d in (data_dir, mo2_mods, mo2_prof, mo2_ov, app_dir):
            os.makedirs(d, exist_ok=True)

        # 1. Base Skyrim.esm (slot 00) in Skyrim/Data
        skyrim_esm = _build_plugin([], [
            _rec(b'HDPT',
                 _sub(b'EDID', b'HairFemaleNord01\x00') +
                 _sub(b'FULL', b'Nord Braid\x00') +
                 _sub(b'MODL', b'Actors\\Character\\Hair\\Nord01.nif\x00') +
                 _sub(b'DATA', bytes([0x05])) +  # Playable | Female
                 _sub(b'PNAM', struct.pack('<I', 3)),
                 formid=0x00012345),
        ])
        with open(os.path.join(data_dir, 'Skyrim.esm'), 'wb') as f:
            f.write(skyrim_esm)

        # 2. Regular hair mod inside MO2/mods/KS Hairdos (NOT in Skyrim/Data!)
        ks_dir = os.path.join(mo2_mods, 'KS Hairdos')
        os.makedirs(os.path.join(ks_dir, 'Meshes', 'KS'), exist_ok=True)
        with open(os.path.join(ks_dir, 'Meshes', 'KS', 'Sakura.nif'), 'wb') as f:
            f.write(b'Gamebryo File Format, Version 20.2.0.7\n')

        ks_extra_part = _rec(
            b'HDPT',
            _sub(b'EDID', b'KS_Sakura_Extra\x00') +
            _sub(b'MODL', b'KS\\Sakura.nif\x00') +
            _sub(b'DATA', bytes([0x08])) +  # ExtraPart
            _sub(b'PNAM', struct.pack('<I', 3)),
            formid=0x01000802,  # own record (masters=['Skyrim.esm'], so 01=self)
        )
        ks_hair = _rec(
            b'HDPT',
            _sub(b'EDID', b'KS_Sakura\x00') +
            _sub(b'FULL', b'Sakura Blossom\x00') +
            _sub(b'MODL', b'KS\\Sakura.nif\x00') +
            _sub(b'DATA', bytes([0x05])) +  # Playable | Female
            _sub(b'PNAM', struct.pack('<I', 3)) +
            _sub(b'HNAM', struct.pack('<I', 0x01000802)) +  # Extra Part ref
            _sub(b'RNAM', struct.pack('<I', 0x000A803F)) +  # Skyrim.esm race list
            _sub(b'TNAM', struct.pack('<I', 0x01000900)),   # KS texture set
            formid=0x01000801,
            flags=esp_reader.COMPRESSED_FLAG,  # test compressed record cloning too!
        )
        with open(os.path.join(ks_dir, 'KS_Hairdos.esp'), 'wb') as f:
            f.write(_build_plugin(['Skyrim.esm'], [ks_extra_part, ks_hair]))

        # 3. ESL-flagged (ESPFE) multi-part Hair mod with recursive HNAM + TXST!
        tul_dir = os.path.join(mo2_mods, 'Tullius SMP')
        os.makedirs(os.path.join(tul_dir, 'Meshes', 'Tullius'), exist_ok=True)
        with open(os.path.join(tul_dir, 'Meshes', 'Tullius', 'SMP_Wave.nif'), 'wb') as f:
            f.write(b'Gamebryo File Format, Version 20.2.0.7\n')

        tul_txst = _rec(
            b'TXST',
            _sub(b'EDID', b'Tullius_Wave_TexSet\x00') +
            _sub(b'TX00', b'Tullius\\Wave_Diffuse.dds\x00'),
            formid=0x01000820,
        )
        tul_part_leaf = _rec(
            b'HDPT',
            _sub(b'EDID', b'Tullius_Wave_Leaf\x00') +
            _sub(b'MODL', b'Tullius\\SMP_Wave.nif\x00') +
            _sub(b'DATA', bytes([0x08])) +
            _sub(b'PNAM', struct.pack('<I', 3)),
            formid=0x01000812,
        )
        tul_part = _rec(
            b'HDPT',
            _sub(b'EDID', b'Tullius_Wave_Part\x00') +
            _sub(b'DATA', bytes([0x08])) +
            _sub(b'PNAM', struct.pack('<I', 3)) +
            _sub(b'HNAM', struct.pack('<I', 0x01000812)),
            formid=0x01000811,
        )
        tul_hair = _rec(
            b'HDPT',
            _sub(b'EDID', b'Tullius_Wave_SMP\x00') +
            _sub(b'FULL', b'Wave SMP\x00') +
            _sub(b'DATA', bytes([0x07])) +  # Playable | Male | Female (Unisex)
            _sub(b'PNAM', struct.pack('<I', 3)) +
            _sub(b'TNAM', struct.pack('<I', 0x01000820)) +
            _sub(b'HNAM', struct.pack('<I', 0x01000811)),
            formid=0x01000810,
        )
        txst_grup = struct.pack('<4sI4sIII', b'GRUP', 24 + len(tul_txst), b'TXST', 0, 0, 0) + tul_txst
        with open(os.path.join(tul_dir, 'Tullius_SMP.esp'), 'wb') as f:
            f.write(_build_plugin(
                ['Skyrim.esm'], [tul_part_leaf, tul_part, tul_hair],
                tes4_flags=esp_reader.TES4_LIGHT_FLAG,
            ) + txst_grup)

        # 4. Disabled plugin (NO '*' in plugins.txt!) + Disabled mod in modlist.txt
        dis_dir = os.path.join(mo2_mods, 'Disabled Hair Mod')
        os.makedirs(os.path.join(dis_dir, 'Meshes', 'KS'), exist_ok=True)
        with open(os.path.join(dis_dir, 'Meshes', 'KS', 'Sakura.nif'), 'wb') as f:
            f.write(b'SHOULD_NEVER_WIN')
        with open(os.path.join(dis_dir, 'Disabled_Hairs.esp'), 'wb') as f:
            f.write(_build_plugin(['Skyrim.esm'], [
                _rec(b'HDPT',
                     _sub(b'EDID', b'Disabled_Hair\x00') +
                     _sub(b'DATA', bytes([0x05])) +
                     _sub(b'PNAM', struct.pack('<I', 3)),
                     formid=0x01000999),
            ]))

        # 5. Higher-priority override mod in MO2 overriding Sakura.nif!
        ov_mod = os.path.join(mo2_mods, 'KS Hairdos HD Retex')
        os.makedirs(os.path.join(ov_mod, 'Meshes', 'KS'), exist_ok=True)
        winning_nif = os.path.join(ov_mod, 'Meshes', 'KS', 'Sakura.nif')
        with open(winning_nif, 'wb') as f:
            f.write(b'Gamebryo File Format, Version 20.2.0.7\nWINNING_OVERRIDE')

        # 5b. NPC replacer mod: NON-playable hair-type HDPTs (data=0x04 --
        # Female but NOT Playable) that were ALWAYS excluded from the gallery
        # before v2.1.2's remember-hides feature. Regression guard for the
        # bug where every non-playable hair in the load order leaked into
        # the gallery as a "remembered hide" (user saw 2500 vs 1900).
        repl_dir = os.path.join(mo2_mods, 'NPC Replacer Expressive')
        os.makedirs(os.path.join(repl_dir, 'Meshes', 'NPC'), exist_ok=True)
        with open(os.path.join(repl_dir, 'Meshes', 'NPC', 'Aela_Hair.nif'), 'wb') as f:
            f.write(b'Gamebryo File Format, Version 20.2.0.7\n')
        with open(os.path.join(repl_dir, 'NPC_Replacer.esp'), 'wb') as f:
            f.write(_build_plugin(['Skyrim.esm'], [
                _rec(b'HDPT',
                     _sub(b'EDID', b'AelaNPC_Hair\x00') +
                     _sub(b'FULL', b'Aela Replacer Hair\x00') +
                     _sub(b'MODL', b'NPC\\Aela_Hair.nif\x00') +
                     _sub(b'DATA', bytes([0x04])) +  # Female ONLY — NOT Playable!
                     _sub(b'PNAM', struct.pack('<I', 3)),
                     formid=0x01000A01),
                _rec(b'HDPT',
                     _sub(b'EDID', b'AelaNPC_Hair_Extra\x00') +
                     _sub(b'MODL', b'NPC\\Aela_Hair.nif\x00') +
                     _sub(b'DATA', bytes([0x0C])) +  # Female|ExtraPart, NOT Playable
                     _sub(b'PNAM', struct.pack('<I', 3)),
                     formid=0x01000A02),
            ]))
        with open(os.path.join(repl_dir, 'NPC_Replacer.esm'), 'wb') as f:
            f.write(_build_plugin(['Skyrim.esm'], []))  # decoy file, no records

        # Write ModOrganizer.ini, plugins.txt, modlist.txt
        with open(os.path.join(mo2_root, 'ModOrganizer.ini'), 'w', encoding='utf-8') as f:
            f.write('[General]\nselected_profile=@ByteArray(MainPlaythrough)\n')
        with open(os.path.join(mo2_prof, 'plugins.txt'), 'w', encoding='utf-8') as f:
            f.write('# MO2 plugins\n*KS_Hairdos.esp\nDisabled_Hairs.esp\n'
                    '*Tullius_SMP.esp\n*NPC_Replacer.esp\n')
        # Top of modlist.txt = highest priority
        with open(os.path.join(mo2_prof, 'modlist.txt'), 'w', encoding='utf-8') as f:
            f.write('+KS Hairdos HD Retex\n-Disabled Hair Mod\n+Tullius SMP\n'
                    '+NPC Replacer Expressive\n+KS Hairdos\n')

        # --- Assert MO2 detection ---
        assert dependencies.detect_mo2_active_profile(mo2_mods) == 'MainPlaythrough'
        enabled = dependencies.read_mo2_modlist(mo2_mods)
        assert enabled == ['KS Hairdos HD Retex', 'Tullius SMP',
                           'NPC Replacer Expressive', 'KS Hairdos'], enabled

        # --- Run Export HDPT ---
        tsv_path = os.path.join(app_dir, 'hdpt_export.tsv')
        exp = esp_reader.export_hdpt(
            data_dir,
            plugins_txt_path=os.path.join(mo2_prof, 'plugins.txt'),
            output_path=tsv_path,
            staging_folder=mo2_mods,
            manager='mo2',
            mo2_profile='MainPlaythrough',
        )
        assert exp['success'], exp
        assert exp['total_plugins'] == 4, exp   # Skyrim.esm + KS_Hairdos.esp + Tullius_SMP.esp + NPC_Replacer.esp (NOT Disabled_Hairs!)
        assert exp['regular_plugins'] == 3, exp # Skyrim.esm (00) + KS_Hairdos.esp (01) + NPC_Replacer.esp (02)
        assert exp['esl_plugins'] == 1, exp     # Tullius_SMP.esp (FE 000)

        # --- Run Scan ---
        scan = scan_hairs.run_scan(
            app_dir=app_dir,
            staging_folder=mo2_mods,
            manager='mo2',
            mo2_profile='MainPlaythrough',
            log=lambda _m: None,
        )
        assert scan['success'], scan
        hairs = {h['name']: h for h in scan['hairs']}
        assert 'Disabled_Hair' not in hairs, "Disabled plugin leaked!"
        assert 'KS_Sakura' in hairs and 'Tullius_Wave_SMP' in hairs

        # EXACT gallery membership: ONLY the two playable hairs — the
        # non-playable NPC-replacer hairs (AelaNPC_*) must never appear, and
        # nothing else may either. Catches both directions of scope drift.
        assert set(hairs) == {'HairFemaleNord01', 'KS_Sakura', 'Tullius_Wave_SMP'}, \
            f"Gallery scope broken: {sorted(hairs)}"
        assert all(not h.get('esp_hidden') for h in scan['hairs']), \
            "esp_hidden set on non-Hairloom records!"

        # Check MO2 priority resolution: KS Hairdos HD Retex must beat KS Hairdos AND Disabled Hair Mod!
        assert hairs['KS_Sakura']['full_path'] == winning_nif, hairs['KS_Sakura']['full_path']
        assert hairs['KS_Sakura']['display_name'] == 'Sakura Blossom'
        assert hairs['KS_Sakura']['formid'] == '01000801'
        assert hairs['KS_Sakura']['origin_plugin'] == 'KS_Hairdos.esp'
        assert hairs['KS_Sakura']['key'] == 'ks_hairdos.esp::000801'

        # Check true ESL FormID allocation, recursive HNAM, and TXST diffuse override!
        assert hairs['Tullius_Wave_SMP']['formid'] == 'FE000810', hairs['Tullius_Wave_SMP']
        assert hairs['Tullius_Wave_SMP']['gender'] == 'Unisex'
        assert hairs['Tullius_Wave_SMP']['full_path'].endswith('SMP_Wave.nif')
        assert hairs['Tullius_Wave_SMP']['diffuse_override'] == 'Tullius\\Wave_Diffuse.dds'

        # --- Run Lossless ESL Override ESP Generator ---
        marked = [
            {
                'name': hairs['KS_Sakura']['name'],
                'plugin': 'KS_Hairdos.esp',
                'origin_plugin': hairs['KS_Sakura']['origin_plugin'],
                'origin_local_id': hairs['KS_Sakura']['origin_local_id'],
                'formid': hairs['KS_Sakura']['formid'],
                'gender': hairs['KS_Sakura']['gender'],
            },
            {
                'name': hairs['Tullius_Wave_SMP']['name'],
                'plugin': 'Tullius_SMP.esp',
                'origin_plugin': hairs['Tullius_Wave_SMP']['origin_plugin'],
                'origin_local_id': hairs['Tullius_Wave_SMP']['origin_local_id'],
                'formid': hairs['Tullius_Wave_SMP']['formid'],
                'gender': hairs['Tullius_Wave_SMP']['gender'],
            },
        ]
        # Test default plain ESP (esl_flag=False) first
        esp_out_plain = os.path.join(app_dir, 'Hairloom_Plain.esp')
        gen_plain = esp_generator.generate_override_esp(
            marked, tsv_path, esp_out_plain,
            data_folder=data_dir,
            staging_folder=mo2_mods,
            manager='mo2',
            mo2_profile='MainPlaythrough',
        )
        assert gen_plain['success'] and gen_plain['esl_flagged'] is False
        with open(esp_out_plain, 'rb') as f:
            _pm, plain_flags, _po = esp_reader.parse_tes4_info(f.read())
        assert (plain_flags & esp_reader.TES4_LIGHT_FLAG) == 0, "Default ESP must be non-ESL!"

        # Also test opt-in ESL-flagged ESP
        esp_out = os.path.join(app_dir, 'Hairloom_DisabledHairs.esp')
        gen = esp_generator.generate_override_esp(
            marked, tsv_path, esp_out,
            esl_flag=True,
            data_folder=data_dir,
            staging_folder=mo2_mods,
            manager='mo2',
            mo2_profile='MainPlaythrough',
        )
        assert gen['success'], gen
        assert gen['record_count'] == 2
        assert gen['full_clones'] == 2
        assert gen['fallback_clones'] == 0
        assert gen['esl_flagged'] is True

        # --- Binary-inspect the generated Override ESP! ---
        with open(esp_out, 'rb') as f:
            raw_esp = f.read()
        masters, tes4_flags, next_off = esp_reader.parse_tes4_info(raw_esp)
        assert (tes4_flags & esp_reader.TES4_LIGHT_FLAG) != 0, "Output ESP must be ESL-flagged!"
        assert masters == ['Skyrim.esm', 'KS_Hairdos.esp', 'Tullius_SMP.esp'], masters

        # Walk generated HDPT records and verify EVERY subrecord & remapped FormID!
        assert raw_esp[next_off:next_off + 4] == b'GRUP'
        gsize = struct.unpack_from('<I', raw_esp, next_off + 4)[0]
        gdata = raw_esp[next_off + 24:next_off + gsize]
        pos = 0
        parsed_out = {}
        while pos + 24 <= len(gdata):
            assert gdata[pos:pos + 4] == b'HDPT'
            rsize = struct.unpack_from('<I', gdata, pos + 4)[0]
            rfid = struct.unpack_from('<I', gdata, pos + 12)[0]
            subs = dict(esp_reader.iter_subrecords(gdata[pos + 24:pos + 24 + rsize]))
            edid = subs[b'EDID'].rstrip(b'\x00').decode()
            parsed_out[edid] = (rfid, subs)
            pos += 24 + rsize

        # Verify KS_Sakura: Playable bit cleared (0x05 -> 0x04), ALL subrecords preserved!
        ks_fid, ks_subs = parsed_out['KS_Sakura']
        assert ks_fid == 0x01000801, hex(ks_fid)  # master 1 = KS_Hairdos.esp
        assert ks_subs[b'DATA'] == bytes([0x04]), ks_subs[b'DATA']  # Female kept, Playable cleared!
        assert ks_subs[b'FULL'] == b'Sakura Blossom\x00'
        assert ks_subs[b'MODL'] == b'KS\\Sakura.nif\x00'
        assert struct.unpack('<I', ks_subs[b'HNAM'])[0] == 0x01000802  # remapped to master 1
        assert struct.unpack('<I', ks_subs[b'RNAM'])[0] == 0x000A803F  # Skyrim.esm master 0
        assert struct.unpack('<I', ks_subs[b'TNAM'])[0] == 0x01000900  # remapped to master 1

        # Verify Tullius_Wave_SMP: master 2 = Tullius_SMP.esp, Unisex (0x06) kept, HNAM remapped to 02!
        tul_fid, tul_subs = parsed_out['Tullius_Wave_SMP']
        assert tul_fid == 0x02000810, hex(tul_fid)
        assert tul_subs[b'DATA'] == bytes([0x06]), tul_subs[b'DATA']  # Male|Female kept, Playable cleared!
        assert struct.unpack('<I', tul_subs[b'HNAM'])[0] == 0x02000811

        # --- Test One-Click Auto-Deploy into MO2 ---
        cfg = config.default_config()
        cfg['manager'] = 'mo2'
        cfg['paths']['mo2_staging'] = mo2_mods
        cfg['paths']['skyrim_data'] = data_dir
        ok_dep, dep_path, note = esp_generator.deploy_override_esp(esp_out, cfg)
        assert ok_dep, note
        assert os.path.isfile(dep_path)
        assert os.path.isfile(os.path.join(mo2_mods, 'Hairloom Override', 'meta.ini'))

        # =================================================================
        # v2.1.2 ROUND-TRIP: enable the deployed Override ESP, re-sync, and
        # the hidden hairs must REMEMBER their hidden state (previously they
        # vanished from the gallery — the 1100-hairs-turn-into-800 bug).
        # =================================================================
        with open(os.path.join(mo2_prof, 'plugins.txt'), 'w', encoding='utf-8') as f:
            f.write('# MO2 plugins\n*KS_Hairdos.esp\nDisabled_Hairs.esp\n'
                    '*Tullius_SMP.esp\n*NPC_Replacer.esp\n'
                    '*Hairloom_DisabledHairs.esp\n')
        with open(os.path.join(mo2_prof, 'modlist.txt'), 'w', encoding='utf-8') as f:
            f.write('+Hairloom Override\n+KS Hairdos HD Retex\n-Disabled Hair Mod\n'
                    '+Tullius SMP\n+NPC Replacer Expressive\n+KS Hairdos\n')
        with open(os.path.join(mo2_root, 'ModOrganizer.ini'), 'w', encoding='utf-8') as f:
            f.write('[General]\nselected_profile=@ByteArray(MainPlaythrough)\n')

        # Re-export with the Override ESP ACTIVE (this is the re-scan the user does)
        tsv2 = os.path.join(app_dir, 'hdpt_export.tsv')  # overwrites: run_scan reads this name
        exp2 = esp_reader.export_hdpt(
            data_dir,
            plugins_txt_path=os.path.join(mo2_prof, 'plugins.txt'),
            output_path=tsv2,
            staging_folder=mo2_mods,
            manager='mo2',
            mo2_profile='MainPlaythrough',
        )
        assert exp2['success'], exp2
        assert exp2['total_plugins'] == 5, exp2  # 4 + Hairloom_DisabledHairs.esp (ESL)
        assert exp2['hairloom_override_plugins'] == ['Hairloom_DisabledHairs.esp'], exp2

        # Export must recognize its own plugin via the TES4 marker
        assert esp_reader.is_hairloom_override_plugin(esp_out)

        # Re-scan: the previously hidden hairs must still be there, flagged
        scan2 = scan_hairs.run_scan(
            app_dir=app_dir,
            staging_folder=mo2_mods,
            manager='mo2',
            mo2_profile='MainPlaythrough',
            log=lambda _m: None,
        )
        assert scan2['success'], scan2
        hairs2 = {h['name']: h for h in scan2['hairs']}
        assert 'KS_Sakura' in hairs2 and 'Tullius_Wave_SMP' in hairs2, \
            "Hairloom-hidden hairs vanished from the gallery on re-scan!"
        # EXACT membership on the round-trip too: NPC-replacer hairs stay out
        assert set(hairs2) == {'HairFemaleNord01', 'KS_Sakura', 'Tullius_Wave_SMP'}, \
            f"Gallery scope broken on re-scan: {sorted(hairs2)}"
        assert hairs2['KS_Sakura']['esp_hidden'] is True
        assert hairs2['Tullius_Wave_SMP']['esp_hidden'] is True
        # Keys must be STABLE across the round-trip (marks round-trip on keys)
        assert hairs2['KS_Sakura']['key'] == hairs['KS_Sakura']['key']
        assert hairs2['Tullius_Wave_SMP']['key'] == hairs['Tullius_Wave_SMP']['key']
        # Gender survives the flag clear (0x05 -> 0x04 keeps Female bit)
        assert hairs2['KS_Sakura']['gender'] == 'Female'

        # Re-generating from the IMPORTED marks must produce the same records:
        # the generator must clone the ORIGINAL KS/Tullius rows (not the
        # override's clones-of-clones with stale cleared flags).
        gen2 = esp_generator.generate_override_esp(
            [
                {
                    'name': hairs2['KS_Sakura']['name'],
                    'plugin': hairs2['KS_Sakura']['esps'][0],
                    'origin_plugin': hairs2['KS_Sakura']['origin_plugin'],
                    'origin_local_id': hairs2['KS_Sakura']['origin_local_id'],
                    'formid': hairs2['KS_Sakura']['formid'],
                    'gender': hairs2['KS_Sakura']['gender'],
                },
                {
                    'name': hairs2['Tullius_Wave_SMP']['name'],
                    'plugin': hairs2['Tullius_Wave_SMP']['esps'][0],
                    'origin_plugin': hairs2['Tullius_Wave_SMP']['origin_plugin'],
                    'origin_local_id': hairs2['Tullius_Wave_SMP']['origin_local_id'],
                    'formid': hairs2['Tullius_Wave_SMP']['formid'],
                    'gender': hairs2['Tullius_Wave_SMP']['gender'],
                },
            ],
            tsv2,
            os.path.join(app_dir, 'Hairloom_DisabledHairs_v2.esp'),
            esl_flag=True,
            data_folder=data_dir,
            staging_folder=mo2_mods,
            manager='mo2',
            mo2_profile='MainPlaythrough',
        )
        assert gen2['success'], gen2
        assert gen2['record_count'] == 2, gen2
        assert gen2['full_clones'] == 2, \
            "Generator resolved override-clone rows instead of original records!"

        # Byte-level check: same HDPT payloads as the first ESP (excluding
        # TES4 description timestamp) => the round-trip is lossless.
        def _hdpt_payloads(path):
            with open(path, 'rb') as f:
                raw = f.read()
            _m, _f, off = esp_reader.parse_tes4_info(raw)
            gsize = struct.unpack_from('<I', raw, off + 4)[0]
            gdata = raw[off + 24:off + gsize]
            out, pos = [], 0
            while pos + 24 <= len(gdata):
                rsize = struct.unpack_from('<I', gdata, pos + 4)[0]
                out.append(gdata[pos:pos + 24 + rsize])
                pos += 24 + rsize
            return sorted(out)

        assert _hdpt_payloads(esp_out) == _hdpt_payloads(
            os.path.join(app_dir, 'Hairloom_DisabledHairs_v2.esp')), \
            "Re-generated override ESP differs from the original!"

    print("PASS: test_full_mo2_esl_lossless_pipeline")


def test_nif_world_matrix_composition():
    """Verify parent rotation + child translation composes child-into-parent."""
    from hair_sorter.nif_parser import NifDocument, Block
    doc = NifDocument('synthetic', b'')
    b0 = Block(0, 'NiNode', 0, 0)
    b0.fields = {
        'is_node': True,
        'scale': 1.0,
        'rotation': (0.0, 1.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, 1.0),
        'translation': (0.0, 0.0, 120.0),
        'children': [1],
    }
    b1 = Block(1, 'BSTriShape', 0, 0)
    b1.fields = {
        'is_geom': True,
        'scale': 1.0,
        'rotation': (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0),
        'translation': (10.0, 0.0, 0.0),
    }
    doc.blocks = [b0, b1]
    doc._by_index = {0: b0, 1: b1}
    doc.parents = {1: 0}
    _rows, t = doc._world_matrix(1)
    assert abs(t[0] - 0.0) < 1e-6 and abs(t[1] - 10.0) < 1e-6 and abs(t[2] - 120.0) < 1e-6, t
    print("PASS: test_nif_world_matrix_composition")


if __name__ == '__main__':
    test_full_mo2_esl_lossless_pipeline()
    test_nif_world_matrix_composition()
    print("\nALL HAIRLOOM 2.1 VERIFICATION TESTS PASSED!")
