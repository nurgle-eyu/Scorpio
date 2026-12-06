"""Phase 2 tests: CCv2/CCv3 PNG/JSON/.charx import, Lorebook, creator, security limits, & CLI."""

from __future__ import annotations

import io
import json
import stat
import zipfile
from pathlib import Path

import pytest
from typer.testing import CliRunner

from companion_core.character.bundle_io import export_companion_bundle
from companion_core.character.card_importer import (
    CardImportError,
    build_minimal_png,
    build_png_with_card,
    import_character_card,
)
from companion_core.character.creator import ConversationalCharacterCreator
from companion_core.character.engine import Phase2CharacterEngine
from companion_core.cli import app as cli_app
from companion_core.config import AppConfig, ImportLimitsConfig
from companion_core.memory.bundle import SoulBundleManager


def _sample_ccv2_card() -> dict[str, object]:
    return {
        "spec": "chara_card_v2",
        "spec_version": "2.0",
        "data": {
            "name": "林晚晴",
            "description": "住在江南古镇书店二楼的插画师，喜欢下雨天煮桂花红茶。",
            "personality": "温和松弛、观察细腻、偶尔嘴硬心软",
            "scenario": "周末傍晚在书店阁楼聊天",
            "first_mes": "外头又下雨了，刚泡好桂花茶，进来歇会儿？",
            "mes_example": (
                "<START>\n"
                "{{user}}: 今天画稿又被打回来了。\n"
                "{{char}}: 别盯着屏幕发呆啦，先喝口热茶，等会儿我陪你一起看改哪儿。\n"
            ),
            "tags": ["陪伴", "书店"],
            "character_book": {
                "name": "古镇书店世界书",
                "entries": [
                    {
                        "id": 1,
                        "name": "常驻设定",
                        "keys": [],
                        "content": "书店名字叫「听雨阁」，阁楼养着一只叫阿橘的橘猫。",
                        "constant": True,
                        "enabled": True,
                        "priority": 200,
                        "insertion_order": 10,
                    },
                    {
                        "id": 2,
                        "name": "桂花茶秘密",
                        "keys": ["桂花茶", "红茶"],
                        "content": "柜台最上层的锡罐里藏着外婆留下的老桂花。",
                        "constant": False,
                        "enabled": True,
                        "priority": 150,
                        "insertion_order": 20,
                        "depth": 1,
                    },
                    {
                        "id": 3,
                        "name": "正则触发星际列车",
                        "keys": ["/星际.{0,4}列车/i"],
                        "content": "这是晚晴正在构思的绘本企划《星际夜行列车》。",
                        "use_regex": True,
                        "enabled": True,
                        "priority": 120,
                        "insertion_order": 30,
                        "depth": 2,
                    },
                    {
                        "id": 4,
                        "name": "选择性双关键词",
                        "keys": ["雨伞"],
                        "secondary_keys": ["借"],
                        "selective": True,
                        "content": "门口木桶里总备着一把青竹油纸伞专门借给熟客。",
                        "enabled": True,
                        "priority": 110,
                        "insertion_order": 40,
                    },
                ],
            },
        },
    }


def _sample_ccv3_card() -> dict[str, object]:
    card = _sample_ccv2_card()
    card["spec"] = "chara_card_v3"
    card["spec_version"] = "3.0"
    data = dict(card["data"])  # type: ignore[arg-type]
    data["name"] = "Seraphina"
    data["system_prompt"] = "保持简短口语风格。"
    card["data"] = data
    return card


def _make_charx(entries: dict[str, bytes], *, symlinks: list[str] = ()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
        for link_name in symlinks:
            info = zipfile.ZipInfo(link_name)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


def test_import_ccv2_and_ccv3_png_json_charx_and_lorebook(tmp_path: Path) -> None:
    cfg = AppConfig(data_dir=tmp_path / "companions", global_dir=tmp_path / "global")
    bundle = SoulBundleManager(cfg.data_dir, cfg.global_dir)
    engine = Phase2CharacterEngine(cfg, bundle)

    # 1. CCv2 PNG (`chara` tEXt chunk)
    ccv2_png = build_png_with_card(_sample_ccv2_card(), keyword="chara")
    res_v2 = engine.import_card(ccv2_png, "wanqing.png", companion_id="wanqing")
    assert res_v2.spec == "ccv2"
    assert res_v2.name == "林晚晴"
    assert res_v2.has_avatar is True
    assert res_v2.lore_entries_count == 4
    assert "听雨阁" in bundle.read_text("wanqing", "lorebook.json")
    assert "林晚晴" in bundle.read_soul("wanqing")
    assert "热茶" in bundle.read_voice_anchors("wanqing")
    assert (bundle.companion_root("wanqing") / "avatar.png").exists()

    # 2. CCv3 PNG (`ccv3` tEXt chunk)
    ccv3_png = build_png_with_card(_sample_ccv3_card(), keyword="ccv3")
    res_v3 = engine.import_card(ccv3_png, "seraphina.png", companion_id="seraphina")
    assert res_v3.spec == "ccv3"
    assert res_v3.name == "Seraphina"
    assert res_v3.has_avatar is True
    assert res_v3.lore_entries_count == 4

    # 3. CCv3 .charx ZIP archive
    charx_bytes = _make_charx(
        {
            "card.json": json.dumps(_sample_ccv3_card(), ensure_ascii=False).encode("utf-8"),
            "assets/icon/images/main.png": build_minimal_png(),
        }
    )
    res_charx = engine.import_card(charx_bytes, "seraphina.charx", companion_id="sera_charx")
    assert res_charx.spec == "ccv3"
    assert res_charx.has_avatar is True
    assert res_charx.lore_entries_count == 4

    # 4. Lorebook triggering: constant, keyword, regex, selective, budget, toggle
    constants = engine.get_constant_lore("wanqing")
    assert len(constants) == 1
    assert "听雨阁" in constants[0].content

    kw_hits = engine.match_lorebook("wanqing", "今晚想喝一杯桂花茶", token_budget=512)
    assert any("老桂花" in e.content for e in kw_hits)

    regex_hits = engine.match_lorebook("wanqing", "聊聊你的星际夜行列车吧", token_budget=512)
    assert any("星际夜行列车" in e.content for e in regex_hits)

    # Selective entry requires both "雨伞" and "借"
    sel_miss = engine.match_lorebook("wanqing", "外面下雨没带雨伞", token_budget=512)
    assert not any("青竹油纸伞" in e.content for e in sel_miss)
    sel_hit = engine.match_lorebook("wanqing", "能借一把雨伞吗", token_budget=512)
    assert any("青竹油纸伞" in e.content for e in sel_hit)

    # Tight budget limits triggered entries
    tight_hits = engine.match_lorebook(
        "wanqing", "喝桂花茶、看星际夜行列车、借雨伞", token_budget=30
    )
    assert len(tight_hits) <= 1

    # Feature toggle disables Lorebook cleanly
    cfg.features.character_lorebook = False
    engine.sync_config(cfg)
    assert engine.get_constant_lore("wanqing") == []
    assert engine.match_lorebook("wanqing", "桂花茶", token_budget=512) == []


def test_import_security_limits_traversal_symlinks_and_atomic_rollback(tmp_path: Path) -> None:
    data_dir = tmp_path / "companions"
    outside_sentinel = tmp_path / "outside_secret.txt"
    outside_sentinel.write_text("DO_NOT_MODIFY", encoding="utf-8")

    bundle = SoulBundleManager(data_dir, tmp_path / "global")
    bundle.init_companion("existing_luna", display_name="Existing Luna")
    original_soul = bundle.read_soul("existing_luna")
    original_mem = "# MEMORY\n- 珍贵记忆不能被失败导入破坏\n"
    bundle.write_memory_md("existing_luna", original_mem)

    strict_limits = ImportLimitsConfig(
        max_input_bytes=120_000,
        max_uncompressed_bytes=150_000,
        max_archive_entries=5,
        max_single_entry_bytes=80_000,
        max_lore_entries=3,
        max_compression_ratio=25.0,
    )

    # 1. Oversized input rejected
    oversized_json = b"{" + b" " * 130_000 + b"}"
    with pytest.raises(CardImportError, match="exceeds limit"):
        import_character_card(
            bundle, oversized_json, "big.json", companion_id="bad_big", limits=strict_limits
        )

    # 2. Zip bomb (high compression ratio / uncompressed size > limit) rejected
    bomb_charx = _make_charx(
        {
            "card.json": json.dumps(_sample_ccv3_card()).encode("utf-8"),
            "assets/bomb.txt": b"A" * 200_000,
        }
    )
    with pytest.raises(CardImportError):
        import_character_card(
            bundle, bomb_charx, "bomb.charx", companion_id="bad_bomb", limits=strict_limits
        )

    # 3. Too many archive entries rejected
    many_entries = {
        "card.json": json.dumps(_sample_ccv3_card()).encode("utf-8"),
        **{f"assets/f{i}.txt": b"x" for i in range(6)},
    }
    with pytest.raises(CardImportError, match="exceeding limit"):
        import_character_card(
            bundle,
            _make_charx(many_entries),
            "many.charx",
            companion_id="bad_many",
            limits=strict_limits,
        )

    # 4. Too many lore entries rejected
    too_many_lore = _sample_ccv3_card()  # has 4 entries > limit 3
    with pytest.raises(CardImportError, match="exceeding limit"):
        import_character_card(
            bundle,
            json.dumps(too_many_lore).encode("utf-8"),
            "lore.json",
            companion_id="bad_lore",
            limits=strict_limits,
        )

    # 5. Path traversal inside .charx rejected
    traversal_charx = _make_charx(
        {
            "card.json": json.dumps(_sample_ccv3_card()).encode("utf-8"),
            "../outside_secret.txt": b"PWNED",
        }
    )
    with pytest.raises(CardImportError, match="Path traversal"):
        import_character_card(
            bundle,
            traversal_charx,
            "trav.charx",
            companion_id="bad_trav",
            limits=ImportLimitsConfig(),
        )

    # 6. Symlink inside .charx rejected
    symlink_charx = _make_charx(
        {"card.json": json.dumps(_sample_ccv3_card()).encode("utf-8")},
        symlinks=["assets/evil_link"],
    )
    with pytest.raises(CardImportError, match="Symlink"):
        import_character_card(
            bundle,
            symlink_charx,
            "sym.charx",
            companion_id="bad_sym",
            limits=ImportLimitsConfig(),
        )

    # 7. Unsafe file:// asset URI rejected
    evil_uri_card = _sample_ccv3_card()
    evil_uri_card["data"]["assets"] = [{"type": "icon", "uri": "file:///etc/passwd"}]  # type: ignore[index]
    with pytest.raises(CardImportError, match="Unsafe asset URI"):
        import_character_card(
            bundle,
            json.dumps(evil_uri_card).encode("utf-8"),
            "uri.json",
            companion_id="bad_uri",
            limits=ImportLimitsConfig(),
        )

    # 8. Failed overwrite attempt must leave existing companion 100% intact
    with pytest.raises(CardImportError):
        import_character_card(
            bundle,
            json.dumps(evil_uri_card).encode("utf-8"),
            "uri.json",
            companion_id="existing_luna",
            limits=ImportLimitsConfig(),
            overwrite=True,
        )

    # Verify zero partial writes, no leftover staging dirs, external & existing files untouched
    assert outside_sentinel.read_text(encoding="utf-8") == "DO_NOT_MODIFY"
    assert bundle.read_soul("existing_luna") == original_soul
    assert bundle.read_memory_md("existing_luna") == original_mem
    dirs = [p.name for p in data_dir.iterdir()]
    assert dirs == ["existing_luna"]


def test_conversational_character_creator_flow(tmp_path: Path) -> None:
    bundle = SoulBundleManager(tmp_path / "companions", tmp_path / "global")
    creator = ConversationalCharacterCreator()
    sess = creator.start_session(companion_id="momo")
    assert sess.step == "identity"

    sess = creator.advance(sess.session_id, "小墨")
    assert sess.step == "personality"
    sess = creator.advance(sess.session_id, "毒舌但靠谱的熬夜写手搭档")
    assert sess.step == "voice_style"
    sess = creator.advance(sess.session_id, "短句直接、少废话、偶尔调侃")
    assert sess.step == "user_boundaries"
    sess = creator.advance(sess.session_id, "叫我阿川，讨厌说教")
    assert sess.step == "review"
    assert sess.draft is not None
    assert "小墨" in sess.draft.soul_md

    draft = creator.confirm_and_commit(sess.session_id, bundle)
    assert draft.companion_id == "momo"
    assert "毒舌但靠谱" in bundle.read_soul("momo")
    assert "讨厌说教" in bundle.read_user("momo")


def test_cli_import_init_from_card_and_export_strip_memory(tmp_path: Path) -> None:
    runner = CliRunner()
    data_dir = tmp_path / "companions"
    card_file = tmp_path / "wanqing.png"
    card_file.write_bytes(build_png_with_card(_sample_ccv2_card(), keyword="chara"))

    # companion import
    res_imp = runner.invoke(
        cli_app,
        ["import", str(card_file), "--id", "wanqing", "--data-dir", str(data_dir)],
    )
    assert res_imp.exit_code == 0, res_imp.output
    assert "Imported companion 'wanqing'" in res_imp.output

    # Populate private memories, journals, workspace, and traces
    bundle = SoulBundleManager(data_dir, tmp_path / "global")
    bundle.write_user("wanqing", "# USER\n- 真实姓名：私密用户\n")
    bundle.write_memory_md("wanqing", "# MEMORY\n- 银行卡密码提示（绝不可导出）\n")
    bundle.append_journal("wanqing", "2026-12-05", "- 私密日记内容")
    bundle.write_workspace_doc("wanqing", "novel_01", "ch01.md", "私密小说草稿")
    bundle.write_text("wanqing", "memory/traces.jsonl", '{"turn_id":"t1","secret":"trace"}\n')

    # companion export --strip-memory
    out_zip = tmp_path / "wanqing_template.zip"
    res_exp = runner.invoke(
        cli_app,
        [
            "export",
            "wanqing",
            "--output",
            str(out_zip),
            "--strip-memory",
            "--data-dir",
            str(data_dir),
        ],
    )
    assert res_exp.exit_code == 0, res_exp.output
    assert out_zip.exists()

    with zipfile.ZipFile(out_zip, "r") as zf:
        names = set(zf.namelist())
        assert "wanqing/SOUL.md" in names
        assert "wanqing/character.json" in names
        assert "wanqing/avatar.png" in names
        assert "wanqing/lorebook.json" in names
        assert not any("journal" in n for n in names)
        assert not any("archive" in n for n in names)
        assert not any("workspace" in n for n in names)
        assert not any("traces" in n for n in names)
        assert not any(n.endswith(".sqlite") for n in names)
        assert "私密用户" not in zf.read("wanqing/USER.md").decode("utf-8")
        assert "银行卡密码" not in zf.read("wanqing/memory/MEMORY.md").decode("utf-8")

    # Full export (without strip) still omits index.sqlite and traces.jsonl
    full_bytes = export_companion_bundle(bundle, "wanqing", strip_personal_memory=False)
    with zipfile.ZipFile(io.BytesIO(full_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "wanqing/memory/journal/2026-12-05.md" in names
        assert "wanqing/workspace/novel_01/ch01.md" in names
        assert not any("traces.jsonl" in n for n in names)
        assert not any(n.endswith(".sqlite") for n in names)

    # companion init --from-card
    res_init_card = runner.invoke(
        cli_app,
        ["init", "wanqing2", "--from-card", str(card_file), "--data-dir", str(data_dir)],
    )
    assert res_init_card.exit_code == 0, res_init_card.output
    assert (data_dir / "wanqing2" / "SOUL.md").exists()
