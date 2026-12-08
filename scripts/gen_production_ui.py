# coding=utf-8
"""生成生产机器的原生容器界面（`endernet_rp/ui/endernet/production/`）。

四台同一套骨架：176 × 166 主面板、左上角标题页签、标题后网络状态栏，内容区 (7, 17) 起 162 × 54；
能量条、进度箭头 / 闪电 / 火焰的悬停说明由 `client/ui/shared/production_gauges.py` 按服务端快照写。

压印机：三个 18 × 18 图标按钮竖排切模式，原料三格竖排、主料（格 0）在中间正对箭头，当前模式用不到的
原料格压暗；箭头与成品格同充能器一条中轴，箭头下写当前模式名。

末影灌注器：固定末影粉燃料槽（带末影粉描边提示）+ 主料槽 + 辅料槽横排，无模式切换按钮、无能量条。

    py -3.11 scripts/gen_production_ui.py           生成
    py -3.11 scripts/gen_production_ui.py --check   只核对
"""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RP = ROOT / "endernet_rp"
SCRIPTS_ROOT = ROOT / "endernet_bp" / "endernet_scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from endernet.common.materials import MODE_LABELS  # noqa: E402

GAUGE = "textures/endernet/ui/production/skybluetech/"
TEXT_GREY = [0.298, 0.298, 0.298]

# Preserve the title/title_text artwork authored for resonance_charger.
MACHINE_TITLE = {'type': 'image',
 'anchor_from': 'top_left',
 'anchor_to': 'top_left',
 'size': [64, 16],
 'layer': 1,
 'texture': 'textures/endernet/ui/device_title_background',
 'controls': [{'title_text': {'type': 'label',
                              'anchor_from': 'top_left',
                              'anchor_to': 'top_left',
                              'offset': [3.0, 3.0],
                              'color': [0.3058823529411765, 0.2549019607843137, 0.3137254901960784],
                              'font_scale_factor': 1.2,
                              'font_type': 'default',
                              'text': 'tile.endernet:resonance_charger.name',
                              'text_alignment': 'center'}}]}
#: 标题页签宽度（介质封装机名字长）
TITLE_WIDTH = {
    "ender_infuser": 64, "resonance_charger": 64, "resonance_inscriber": 64,
    "resonance_medium_fabricator": 88, "resonance_hot_press": 64, "resonance_generator": 64,
}


# Adapted from SkyblueTech SkybluePanelLib/ThermalGeneratorUI/ChargerUI.
# Copyright (C) 2025 SuperScript@Doyen-Studio; MIT license preserved in
# third_party/skybluetech-ui-LICENSE.txt. These definitions are kept locally so
# regeneration does not require access to the upstream project.
SKYBLUE_COMMON = {'namespace': 'endernet_production_common',
 'machine_slot_background@endernet_container_common.container_item_slot_background_img': {
     'size': '$cell_image_size'},
 'hover_info@common.button': {'type': 'button',
                              '$control_alpha': 1.0,
                              '$default_texture': '',
                              '$hover_texture': '',
                              '$pressed_texture': '',
                              '$is_new_nine_slice': False,
                              '$label_color': [1, 1, 1],
                              '$label_font_scale_factor': 1.0,
                              '$label_font_size': 'normal',
                              '$label_layer': 3,
                              '$label_offset': [0, 0],
                              '$label_text': '',
                              '$nine_slice_buttom': 0,
                              '$nine_slice_left': 0,
                              '$nine_slice_right': 0,
                              '$nine_slice_top': 0,
                              '$nineslice_size': [0, 0, 0, 0],
                              '$pressed_button_name': 'button.no_action',
                              '$texture_layer': 2,
                              'size': ['100%', '100%'],
                              'layer': 2,
                              'button_mappings': [],
                              'default_control': 'default',
                              'hover_control': 'hover',
                              'pressed_control': 'pressed',
                              'is_handle_button_move_event': True,
                              'bindings': [{'binding_type': 'collection_details',
                                            'binding_collection_name': '',
                                            'binding_condition': 'always_when_visible'}],
                              'controls': [{'default': {'type': 'panel'}},
                                           {'hover': {'type': 'image',
                                                      'texture': 'textures/ui/white_background',
                                                      'alpha': 0.25,
                                                      'fill': True,
                                                      'layer': 1,
                                                      'controls': [{'hover_text@common.hover_text': {'layer': 29,
                                                                                                     'property_bag': {'#hover_text': ''}}}],
                                                      'keep_ratio': False}},
                                           {'pressed': {'type': 'image',
                                                        'texture': 'textures/ui/white_background',
                                                        'alpha': 0.25,
                                                        'fill': True,
                                                        'layer': 1,
                                                        'controls': [{'hover_text@common.hover_text': {'layer': 29,
                                                                                                       'property_bag': {'#hover_text': ''}}}],
                                                        'keep_ratio': False}}],
                              'sound_volume': 0.0},
 # 悬停区：一块面板里放一个 hover_info，脚本按 `<面板>/info/hover/hover_text` 写说明
 'hover_area': {'type': 'panel',
                'layer': 6,
                'controls': [{'info@endernet_production_common.hover_info': {}}]},
 'burn_flame': {'type': 'panel',
                'size': [13, 13],
                'layer': 1,
                'controls': [{'bg': {'type': 'image',
                                     'texture': GAUGE + 'flame_img',
                                     'layer': 1,
                                     'keep_ratio': False,
                                     'fill': True}},
                             {'mask': {'type': 'image',
                                       'texture': GAUGE + 'flame_mask',
                                       'clip_direction': 'down',
                                       'clip_ratio': 1.0,
                                       'clip_pixelperfect': True,
                                       'layer': 2,
                                       'keep_ratio': False,
                                       'fill': True}}]},
 'energy_meter': {'type': 'panel',
                  'size': [12, 54],
                  'layer': 1,
                  'controls': [{'bar': {'type': 'panel',
                                        'size': ['100%+-2px', '100%+-2px'],
                                        'layer': 1,
                                        'controls': [{'bg': {'type': 'image',
                                                             'texture': GAUGE + 'energy/classic_track',
                                                             'tiled': 'y',
                                                             'layer': 1,
                                                             'keep_ratio': False}},
                                                     {'mask': {'type': 'image',
                                                               'texture': GAUGE + 'energy/orig_fill_rose',
                                                               'color': [0.52, 0.68, 1.0],
                                                               'anchor_from': 'bottom_middle',
                                                               'anchor_to': 'bottom_middle',
                                                               'size': ['100%', '0%'],
                                                               'layer': 2,
                                                               'keep_ratio': False}}]}},
                               {'frame': {'type': 'image',
                                          'texture': GAUGE + 'frame_empty_slim',
                                          'nineslice_size': 1,
                                          'layer': 3,
                                          'keep_ratio': False,
                                          'fill': True}},
                               {'info@endernet_production_common.hover_info': {'layer': 6}}]},
 'progress_arrow': {'type': 'panel', 'size': [22, 15], 'layer': 1,
                    'controls': [
                        {'bg': {'type': 'image', 'layer': 1, 'keep_ratio': False, 'fill': True,
                                'texture': GAUGE + 'progress/arrow_bg'}},
                        {'mask': {'type': 'image', 'layer': 2, 'keep_ratio': False, 'fill': True,
                                  'texture': GAUGE + 'progress/arrow_fill',
                                  'clip_direction': 'left', 'clip_ratio': 1.0, 'clip_pixelperfect': True}}]},
 'progress_icon_bolt': {'type': 'panel',
                        'size': [9, 14],
                        'layer': 1,
                        'controls': [{'bg': {'type': 'image',
                                             'texture': GAUGE + 'progress/bolt_bg',
                                             'size': [9, 14],
                                             'layer': 1,
                                             'keep_ratio': False,
                                             'fill': True}},
                                     {'mask': {'type': 'image',
                                               'texture': GAUGE + 'progress/bolt_fill',
                                               'size': [9, 14],
                                               'layer': 2,
                                               'clip_direction': 'up',
                                               'clip_ratio': 1.0,
                                               'clip_pixelperfect': True,
                                               'keep_ratio': False,
                                               'fill': True}}]},
  # 模式按钮悬停态的两张底板（未选中 / 选中）：照共用按钮的底板，多一个悬停说明（$mode_tip）
 'mode_face_hover@endernet_ui_common.button_hover': {
     'controls': [{'wrapper': {'type': 'panel', 'offset': '$button_content_offset',
                               'controls': [{'button_content@$button_content_control': {}}]}},
                  {'hover_text@common.hover_text': {'layer': 29, 'property_bag': {'#hover_text': '$mode_tip'}}}]},
 'mode_face_selected_hover@endernet_ui_common.button_pressed': {
     'controls': [{'wrapper': {'type': 'panel', 'offset': '$button_content_offset',
                               'controls': [{'button_content@$button_content_control': {}}]}},
                  {'hover_text@common.hover_text': {'layer': 29, 'property_bag': {'#hover_text': '$mode_tip'}}}]},
 # 当前模式用不到的原料格：压一层半透明的暗紫
 'slot_lock': {'type': 'image',
               'texture': 'textures/ui/white_background',
               'color': [0.27, 0.26, 0.36],
               'alpha': 0.47,
               'size': [16, 16],
               'layer': 15,
               'keep_ratio': False,
               'fill': True}}

#: 压印机模式按钮：(模式, 图标)，按钮自上而下的顺序。图标取这个模式的产物
INSCRIBER_MODES = (
    ("grind", "textures/endernet/items/quartz_dust"),
    ("press", "textures/endernet/items/logic_circuit"),
    ("assemble", "textures/endernet/items/logic_chip"),
)
#: 压缩烧结机模式按钮：(模式, 图标)，竖排在左侧
COMPRESSOR_MODES = (
    ("sinter", "textures/endernet/items/ender_alloy_ingot"),
    ("compress", "textures/endernet/items/dense_mass_cube"),
)
#: 压印机原料格 → 坐标：主料（格 0）在中间、正对箭头，格 1、格 2 上、下
STACKED_INPUTS = ((0, 50, 35), (1, 50, 17), (2, 50, 53))
#: 槽位描边提示贴图
ENDER_DUST_HINT = "textures/endernet/ui/slot_hint_ender_dust"


def mode_tip(mode):
    """模式按钮的悬停说明：只显示模式名。"""
    return MODE_LABELS[mode]


def placed(x, y, **extra):
    control = {"anchor_from": "top_left", "anchor_to": "top_left", "offset": [x, y]}
    control.update(extra)
    return control


def common_control(name, template, x, y, size=None):
    extra = {} if size is None else {"size": size}
    return {name + "@endernet_production_common." + template: placed(x, y, **extra)}


def machine_title(kind):
    result = copy.deepcopy(MACHINE_TITLE)
    result["size"] = [TITLE_WIDTH[kind], 16]
    result["controls"][0]["title_text"]["text"] = "tile.endernet:" + kind + ".name"
    return {"title": result}


def stat_bar(kind):
    """标题页签后接网络状态栏，与其它网络设备同一个控件（2026-11-18 起生产机器接网）。"""
    return {"stat_bar@endernet_ui_common.device_stat_bar": {"offset": [TITLE_WIDTH[kind], 1]}}


def slot(index, x, y, hint_texture=None):
    extra = {"$container_slot_index": index}
    if hint_texture:
        extra["$cell_overlay_ref"] = "endernet_container_common.slot_hint_overlay"
        extra["$slot_hint_texture"] = hint_texture
    return {"slot_%d@endernet_container_common.indexed_container_slot" % index: placed(x, y, **extra)}


def output_slot(index, x, y):
    """26 × 26 的成品格（照充能器）。"""
    return {"slot_%d@endernet_container_common.indexed_container_slot" % index: placed(
        x, y, size=[26, 26], controls=[{"slot@endernet_container_common.container_grid_item": {
            "collection_index": "$container_slot_index",
            "size": [26, 26], "$cell_image_size": [26, 26],
        }}], **{"$container_slot_index": index})}


def binding(name, override):
    return {"binding_type": "global", "binding_condition": "always",
            "binding_name": name, "binding_name_override": override}


def mode_button(mode, icon, y):
    """18 × 18 图标按钮，三态照共用按钮：选中的用按下态，悬停仅提示模式名。"""
    selected = "#EnderNetProduction.%s_selected" % mode

    def state(face, normal, chosen):
        return {face: {"type": "panel", "controls": [
            {"normal@" + normal: {"bindings": [
                binding(selected, "#mode_selected"),
                {"binding_type": "view", "source_property_name": "(not #mode_selected)",
                 "target_property_name": "#visible"},
            ]}},
            {"selected@" + chosen: {"bindings": [binding(selected, "#visible")]}},
        ]}}

    return {"mode_" + mode + "@endernet_ui_common.endernet_button": placed(
        25, y, size=[18, 18], layer=5,
        controls=[
            state("default", "endernet_ui_common.button_default", "endernet_ui_common.button_pressed"),
            state("hover", "endernet_production_common.mode_face_hover",
                  "endernet_production_common.mode_face_selected_hover"),
            {"pressed@endernet_ui_common.button_pressed": {}},
        ],
        button_mappings=[
            {"from_button_id": "button.menu_select", "to_button_id": "$pressed_button_name", "mapping_type": "pressed"},
            {"from_button_id": "button.menu_ok", "to_button_id": "$pressed_button_name", "mapping_type": "focused"},
        ],
        **{"$pressed_button_name": "#EnderNetProduction." + mode,
           "$default_texture": "textures/endernet/ui/button_light_default",
           "$label_text": "",
           "$button_content_control": "endernet_ui_common.button_image_content",
           "$image_texture": icon,
           "$image_size": [16, 16],
           "$mode_tip": mode_tip(mode)})}


def mode_highlight(mode, y):
    """选中的模式按钮外面套一圈高亮框（按钮外的独立图片，不挡点击）。"""
    return {"mode_%s_highlight" % mode: placed(
        25, y, type="image", size=[18, 18], layer=7, keep_ratio=False, fill=True,
        texture="textures/endernet/ui/container_item_slot_frame_highlight",
        bindings=[binding("#EnderNetProduction.%s_selected" % mode, "#visible")])}


def slot_lock(index, x, y):
    return {"lock_%d@endernet_production_common.slot_lock" % index: placed(
        x + 1, y + 1, bindings=[binding("#EnderNetProduction.slot_%d_locked" % index, "#visible")])}


def mode_name():
    """箭头下的当前模式名，以箭头中线 x = 88 居中。"""
    return {"mode_name": placed(
        66, 55, type="label", size=[44, 10], text="#text", color=TEXT_GREY, layer=3,
        font_type="default", text_alignment="center",
        bindings=[binding("#EnderNetProduction.mode_name", "#text")])}


def charger_controls():
    return [
        common_control("power_bar", "energy_meter", 7, 17, [12, 54]),
        slot(0, 50, 35),
        common_control("progress", "progress_icon_bolt", 84, 38),
        common_control("progress_hover", "hover_area", 84, 38, [9, 14]),
        output_slot(1, 108, 31),
    ]


def generator_controls():
    return [
        common_control("flame", "burn_flame", 52, 20),
        common_control("progress_hover", "hover_area", 52, 20, [13, 13]),
        slot(0, 50, 37),
        common_control("power_bar", "energy_meter", 108, 17, [18, 54]),
    ]


def infuser_controls():
    """末影灌注器：固定末影粉燃料槽（带描边）+ 主料 + 辅料横排，无模式按钮、无能量条。"""
    return [
        slot(1, 27, 35, hint_texture=ENDER_DUST_HINT),
        slot(0, 49, 35),
        slot(2, 67, 35),
        common_control("progress", "progress_arrow", 93, 37),
        common_control("progress_hover", "hover_area", 93, 37, [22, 15]),
        output_slot(3, 123, 31),
    ]


def inscriber_controls():
    """谐振压印机：模式按钮竖排，原料三格竖排，箭头、模式名与成品格同充能器一条中轴。"""
    controls = [
        common_control("power_bar", "energy_meter", 7, 17, [12, 54]),
    ]
    controls += [mode_button(mode, icon, 17 + 18 * index) for index, (mode, icon) in enumerate(INSCRIBER_MODES)]
    controls += [mode_highlight(mode, 17 + 18 * index) for index, (mode, _icon) in enumerate(INSCRIBER_MODES)]
    controls += [slot(index, x, y) for index, x, y in STACKED_INPUTS]
    # 格 0 每个模式都用，只有格 1、格 2 可能压暗
    controls += [slot_lock(index, x, y) for index, x, y in STACKED_INPUTS if index]
    controls += [
        common_control("progress", "progress_arrow", 77, 37),
        common_control("progress_hover", "hover_area", 77, 37, [22, 15]),
        mode_name(),
        output_slot(3, 108, 31),
    ]
    return controls


def disk_assembler_controls():
    """硬盘装配机：左侧能量条 + 原料三格横排（外壳、核心、主控/催化）+ 进度箭头 + 成品盘格。"""
    return [
        common_control("power_bar", "energy_meter", 7, 17, [12, 54]),
        slot(0, 27, 35),
        slot(1, 45, 35),
        slot(2, 63, 35),
        common_control("progress", "progress_arrow", 87, 37),
        common_control("progress_hover", "hover_area", 87, 37, [22, 15]),
        output_slot(3, 117, 31),
    ]


def compressor_controls():
    """谐振压缩烧结机：双模式按钮竖排，原料三格竖排（压缩模式自动压暗第 3 格）。"""
    controls = [
        common_control("power_bar", "energy_meter", 7, 17, [12, 54]),
    ]
    controls += [mode_button(mode, icon, 26 + 18 * index) for index, (mode, icon) in enumerate(COMPRESSOR_MODES)]
    controls += [mode_highlight(mode, 26 + 18 * index) for index, (mode, _icon) in enumerate(COMPRESSOR_MODES)]
    controls += [slot(index, x, y) for index, x, y in STACKED_INPUTS]
    controls += [slot_lock(index, x, y) for index, x, y in STACKED_INPUTS if index]
    controls += [
        common_control("progress", "progress_arrow", 77, 37),
        common_control("progress_hover", "hover_area", 77, 37, [22, 15]),
        mode_name(),
        output_slot(3, 108, 31),
    ]
    return controls


CONTENT = {
    "ender_infuser": infuser_controls,
    "resonance_charger": charger_controls,
    "resonance_inscriber": inscriber_controls,
    "resonance_medium_fabricator": disk_assembler_controls,
    "resonance_hot_press": compressor_controls,
    "resonance_generator": generator_controls,
}


def build(kind):
    # Preserve the established native container helpers, cursor and inventory wiring.
    source = json.loads((RP / "ui/endernet/storage/transcriber.json").read_text(encoding="utf-8"))
    result = copy.deepcopy(source)
    namespace = "endernet_" + kind
    result["namespace"] = namespace
    result["main@common.inventory_screen_common"]["$window_content"] = namespace + ".content"
    content = result["content"]["controls"]
    content[:] = [entry for entry in content if not any(
        key.startswith("endernet_importer_overlay@") for key in entry)]
    root = next(entry["root_panel@common.root_panel"] for entry in content if "root_panel@common.root_panel" in entry)
    root["size"] = [176, 166]
    bg = root["controls"][0]["bg@common.dialog_background_opaque"]
    # 与装配仓同一套面板与槽位贴图
    bg["texture"] = "textures/endernet/ui/background_panel_opaque"
    bg["$background_images"] = "endernet_production_common.machine_slot_background"
    main = next(entry["main"] for entry in bg["controls"] if "main" in entry)
    main["controls"] = [machine_title(kind), stat_bar(kind)] + CONTENT[kind]()
    return result


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    failures = []
    files = []
    outputs = [("common", SKYBLUE_COMMON)] + [(kind, build(kind)) for kind in sorted(CONTENT)]
    for kind, document in outputs:
        relative = "ui/endernet/production/%s.json" % kind
        files.append(relative)
        path = RP / relative
        expected = json.dumps(document, ensure_ascii=False, indent=4) + "\n"
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != expected:
                failures.append(relative)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(expected, encoding="utf-8")
    defs_path = RP / "ui/_ui_defs.json"
    defs = json.loads(defs_path.read_text(encoding="utf-8"))
    defs_changed = False
    for relative in files:
        if relative not in defs["ui_defs"]:
            if args.check:
                failures.append(relative + " missing registration")
            else:
                defs["ui_defs"].append(relative)
                defs_changed = True
    if not args.check and defs_changed:
        defs_path.write_text(json.dumps(defs, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
    if failures:
        raise SystemExit("\n".join(failures))
    print("Production UI: %d screens and shared controls %s" % (len(CONTENT), "checked" if args.check else "generated"))


if __name__ == "__main__":
    main()
